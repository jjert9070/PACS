"""DICOM registration, raw bytes, frame display, context, and anonymized export endpoints."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from typing import Annotated, Callable

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from src.pacs.domains.dicom.anonymize_export import export_anonymized_dicom
from api.config import ApiSettings
from api.deps import http_from_error
from api.schemas import AnonymizeExportRequest
from src.pacs.domains.dicom.dicom_input import storage_metadata_multiframe
from src.pacs.domains.dicom.dicom_instance_store import DicomInstanceConflict, _uid, list_series_instances, open_dicom_original
from src.pacs.domains.dicom.dicom_storage_flow import open_dicom_display, register_dicom_file
from src.pacs.domains.dicom.dicom_window import apply_auto_window, apply_dicom_window, apply_window_preset
from src.pacs.domains.study.patient_study_store import get_study
from src.pacs.infra.dicom_import_manifest import ImportManifestConflict, MAX_IMPORT_FILES, import_manifest
from src.pacs.infra.firebase_client import FirebaseRequestError, Session
from src.pacs.domains.imaging.measurement_tools import calibration_from_metadata
from src.pacs.shared.patient_study_identity import PatientIdentity, StudyIdentity, validate_study_patient
from src.pacs.domains.imaging.roi import COORDINATE_SYSTEM
from src.pacs.shared.viewer_core import MAX_FILE_BYTES


class ImportManifestRequest(BaseModel):
    issuer: str = Field(min_length=1, max_length=128)
    patient_id: str = Field(min_length=1, max_length=128)
    files: dict[str, Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]] = Field(min_length=1, max_length=MAX_IMPORT_FILES)


def build_router(cfg: ApiSettings, require_session: Callable[..., Session]) -> APIRouter:
    router = APIRouter()
    manifest_path = "/api/v1/studies/{study_id}/series/{series_uid}/import-manifest"

    def manifest_status(study_id: str, series_uid: str, issuer: str, patient_id: str,
                        session: Session, files: dict[str, str] | None = None) -> dict | None:
        selected = StudyIdentity(_uid(study_id), PatientIdentity(issuer, patient_id))
        scope = (cfg.firebase_project_id, session.uid, study_id, _uid(series_uid),
                 selected.patient.issuer, selected.patient.patient_id)
        expected = import_manifest(cfg.local_storage_dir, scope)
        if files is None and not expected:
            return None
        validate_study_patient(get_study(cfg.firebase_project_id, session, study_id), selected)
        stored = {}
        page = ""
        seen_pages = set()
        while True:
            try:
                instances, page = list_series_instances(cfg.firebase_project_id, session, study_id, series_uid,
                                                        page_token=page)
            except FirebaseRequestError as error:
                if error.status != 404 or page:
                    raise
                break  # The first original creates the series record.
            if any(item.metadata.patient != selected.patient for item in instances):
                raise DicomInstanceConflict("선택한 환자의 원본과 등록 상태가 일치하지 않습니다.")
            stored.update((item.metadata.sop_uid, item.original_key) for item in instances)
            if not page:
                break
            if page in seen_pages:
                raise FirebaseRequestError()
            seen_pages.add(page)
        if files is not None:
            for uid, digest in files.items():
                _uid(uid)
                if uid in stored and stored[uid] != f"{digest}.dcm":
                    raise DicomInstanceConflict("이미 저장된 SOP UID와 선택한 원본이 일치하지 않습니다.")
            expected = import_manifest(cfg.local_storage_dir, scope, files)
        received = [uid for uid, digest in expected.items() if stored.get(uid) == f"{digest}.dcm"]
        return {"total": len(expected), "received": received}

    @router.post(manifest_path)
    def api_begin_dicom_import(study_id: str, series_uid: str, body: ImportManifestRequest,
                               session: Session = Depends(require_session)) -> dict:
        try:
            return manifest_status(study_id, series_uid, body.issuer, body.patient_id, session, body.files)
        except ImportManifestConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except Exception as error:
            raise http_from_error(error) from None

    @router.get(manifest_path)
    def api_get_dicom_import(study_id: str, series_uid: str, issuer: str = Query(...),
                             patient_id: str = Query(...), session: Session = Depends(require_session)) -> dict | None:
        try:
            return manifest_status(study_id, series_uid, issuer, patient_id, session)
        except Exception as error:
            raise http_from_error(error) from None

    @router.post("/api/v1/studies/{study_id}/series/{series_uid}/instances")
    def api_register_dicom(
        study_id: str,
        series_uid: str,
        issuer: str = Form(...),
        patient_id: str = Form(...),
        allow_multiframe: bool = Form(True),
        file: UploadFile = File(...),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            data = file.file.read(MAX_FILE_BYTES + 1)
            if len(data) > MAX_FILE_BYTES:
                raise HTTPException(status_code=413, detail="업로드 파일 크기가 20 MB 제한을 초과했습니다.")
            selected = StudyIdentity(study_id, PatientIdentity(issuer, patient_id))
            result = register_dicom_file(
                cfg.firebase_project_id, session, cfg.local_storage_dir,
                selected, series_uid, file.filename or "upload.dcm", data,
                allow_multiframe=allow_multiframe,
            )
            payload = {
                "file_name": result.file_name,
                "status": result.status,
                "stage": result.stage,
                "message": result.message,
                "error_code": result.error_code,
                "sop_uid": result.sop_uid,
                "original_key": result.original_key,
                "retry_recorded": result.retry_recorded,
                "completed": result.completed,
            }
            if result.instance is not None:
                payload["frame_count"] = result.instance.metadata.frame_count
                payload["modality"] = result.instance.metadata.modality
            return payload
        except Exception as error:
            raise http_from_error(error) from None

    @router.get("/api/v1/studies/{study_id}/series/{series_uid}/instances")
    def api_list_instances(
        study_id: str,
        series_uid: str,
        page_token: str = "",
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            items, next_token = list_series_instances(
                cfg.firebase_project_id, session, study_id, series_uid, page_token=page_token,
            )
            return {
                "instances": [
                    {
                        "sop_uid": inst.metadata.sop_uid,
                        "sop_class_uid": inst.metadata.sop_class_uid,
                        "frame_count": inst.metadata.frame_count,
                        "modality": inst.metadata.modality,
                        "body_region": inst.metadata.body_region,
                        "original_key": inst.original_key,
                    }
                    for inst in items
                ],
                "next_page_token": next_token,
            }
        except Exception as error:
            raise http_from_error(error) from None

    @router.get("/api/v1/studies/{study_id}/series/{series_uid}/instances/{sop_uid}/raw")
    def api_get_raw_dicom(
        study_id: str,
        series_uid: str,
        sop_uid: str,
        issuer: str = Query(...),
        patient_id: str = Query(...),
        session: Session = Depends(require_session),
    ) -> Response:
        """Serve verified immutable raw DICOM bytes for Cornerstone3D/WADO consumers."""
        try:
            selected = StudyIdentity(study_id, PatientIdentity(issuer, patient_id))
            raw = open_dicom_original(
                cfg.firebase_project_id, session, cfg.local_storage_dir,
                selected, series_uid, sop_uid, storage_metadata_multiframe,
            )
            return Response(
                content=raw,
                media_type="application/dicom",
                headers={
                    "Content-Disposition": f'inline; filename="{sop_uid}.dcm"',
                    "X-PACS-Source-SHA256": sha256(raw).hexdigest(),
                },
            )
        except Exception as error:
            raise http_from_error(error) from None

    @router.get("/api/v1/studies/{study_id}/series/{series_uid}/instances/{sop_uid}/frames/{frame_index}")
    def api_get_frame_display(
        study_id: str,
        series_uid: str,
        sop_uid: str,
        frame_index: int,
        issuer: str = Query(...),
        patient_id: str = Query(...),
        preset: str | None = Query(default=None),
        center: float | None = Query(default=None),
        width: float | None = Query(default=None),
        auto: bool = Query(default=False),
        inverted: bool = Query(default=False),
        session: Session = Depends(require_session),
    ) -> Response:
        try:
            selected = StudyIdentity(study_id, PatientIdentity(issuer, patient_id))
            opened = open_dicom_display(
                cfg.firebase_project_id, session, cfg.local_storage_dir,
                selected, series_uid, sop_uid, frame_index=frame_index,
            )
            imported = opened.imported
            if preset is not None:
                imported = apply_window_preset(imported, preset, inverted=inverted)
            elif auto:
                imported = apply_auto_window(imported, inverted=inverted)
            elif center is not None or width is not None:
                if center is None or width is None:
                    raise ValueError("수동 윈도우 조절에는 center와 width가 모두 필요합니다.")
                imported = apply_dicom_window(imported, center, width, inverted=inverted)
            stream = BytesIO()
            imported.display_image.save(stream, format="PNG")
            return Response(
                content=stream.getvalue(),
                media_type="image/png",
                headers={
                    "X-PACS-Frame-Count": str(imported.frame_count),
                    "X-PACS-Frame-Index": str(imported.frame_index),
                },
            )
        except Exception as error:
            raise http_from_error(error) from None

    @router.get("/api/v1/studies/{study_id}/series/{series_uid}/instances/{sop_uid}/frames/{frame_index}/context")
    def api_get_frame_context(
        study_id: str,
        series_uid: str,
        sop_uid: str,
        frame_index: int,
        issuer: str = Query(...),
        patient_id: str = Query(...),
        session: Session = Depends(require_session),
    ) -> dict:
        """Return canonical B/C source_ref, display_mapping (provenance), and calibration for /reviews and /reports."""
        try:
            selected = StudyIdentity(study_id, PatientIdentity(issuer, patient_id))
            opened = open_dicom_display(
                cfg.firebase_project_id, session, cfg.local_storage_dir,
                selected, series_uid, sop_uid, frame_index=frame_index,
            )
            imported = opened.imported
            width, height = opened.source.image.size
            source_ref = {
                "schema": "pacs_source_ref_v1",
                "owner_uid": session.uid,
                "project_id": cfg.firebase_project_id,
                "patient_issuer": issuer,
                "patient_id": patient_id,
                "study_id": study_id,
                "series_id": series_uid,
                "object_id": sop_uid,
                "source_id": opened.source.source_id,
                "file_format": "DICOM",
                "frame_index": imported.frame_index,
                "width": width,
                "height": height,
                "coordinate_space": COORDINATE_SYSTEM,
            }
            display_mapping = imported.provenance()
            geometry = getattr(imported, "pixel_geometry", None)
            calibration = calibration_from_metadata(source_ref, geometry)
            return {
                "source_ref": source_ref,
                "display_mapping": display_mapping,
                "calibration": calibration,
                "frame_count": opened.object_frame_count,
                "frame_index": imported.frame_index,
                "window_center": imported.display.center,
                "window_width": imported.display.width,
                "modality": imported.modality,
            }
        except Exception as error:
            raise http_from_error(error) from None

    @router.post("/api/v1/export/anonymize")
    def api_anonymize_export(
        body: AnonymizeExportRequest,
        session: Session = Depends(require_session),
    ) -> Response:
        try:
            salt = bytes.fromhex(body.salt_hex) if body.salt_hex is not None else None
            exported = export_anonymized_dicom(
                cfg.firebase_project_id, session, cfg.local_storage_dir,
                body.source_ref, body.original_key,
                destination_label=body.destination_label,
                pseudonym=body.pseudonym,
                salt=salt,
                issuer=body.issuer,
            )
            return Response(
                content=exported.exported_bytes,
                media_type="application/dicom",
                headers={
                    "Content-Disposition": f'attachment; filename="deid_{exported.exported_sha256[:12]}.dcm"',
                    "X-PACS-Requires-Visual-Review": str(exported.requires_visual_review).lower(),
                    "X-PACS-Burned-In-Annotation": exported.burned_in_annotation,
                    "X-PACS-Audit-Event-Id": exported.audit_event_id,
                    "X-PACS-Exported-SHA256": exported.exported_sha256,
                },
            )
        except Exception as error:
            raise http_from_error(error) from None

    return router
