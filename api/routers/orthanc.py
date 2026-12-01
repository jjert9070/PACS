"""Orthanc DICOMweb bridge endpoints (QIDO-RS, WADO-RS, STOW-RS)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Callable

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile

from api.config import ApiSettings
from api.deps import http_from_error
from src.pacs.domains.dicom.dicom_input import read_dicom_frame
from src.pacs.domains.dicom.dicom_storage_flow import register_dicom_file
from src.pacs.infra.dicomweb_client import DicomWebClient
from src.pacs.infra.firebase_client import Session
from src.pacs.shared.patient_study_identity import PatientIdentity, StudyIdentity
from src.pacs.shared.viewer_core import MAX_FILE_BYTES


def build_router(
    cfg: ApiSettings,
    require_session: Callable[..., Session],
    require_dicomweb: Callable[[], DicomWebClient],
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/dicomweb/status")
    def api_dicomweb_status(session: Session = Depends(require_session)) -> dict:
        try:
            client = require_dicomweb()
            tcp = client.probe_tcp()
            service = client.probe_service() if tcp.ok else None
            return {
                "configured": True,
                "tcp": asdict(tcp),
                "service": asdict(service) if service is not None else None,
                "ready": bool(tcp.ok and service is not None and service.ok),
            }
        except Exception as error:
            raise http_from_error(error) from None

    @router.get("/api/v1/dicomweb/studies")
    def api_dicomweb_studies(
        patient_id: str = "",
        study_uid: str = "",
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            client = require_dicomweb()
            rows = client.qido_studies(patient_id=patient_id, study_uid=study_uid, limit=limit, offset=offset)
            return {"studies": rows}
        except Exception as error:
            raise http_from_error(error) from None

    @router.get("/api/v1/dicomweb/studies/{study_uid}/series")
    def api_dicomweb_series(
        study_uid: str,
        limit: int = Query(default=100, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            client = require_dicomweb()
            return {"series": client.qido_series(study_uid, limit=limit, offset=offset)}
        except Exception as error:
            raise http_from_error(error) from None

    @router.get("/api/v1/dicomweb/studies/{study_uid}/series/{series_uid}/instances")
    def api_dicomweb_instances(
        study_uid: str,
        series_uid: str,
        limit: int = Query(default=200, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            client = require_dicomweb()
            return {"instances": client.qido_instances(study_uid, series_uid, limit=limit, offset=offset)}
        except Exception as error:
            raise http_from_error(error) from None

    @router.get("/api/v1/dicomweb/studies/{study_uid}/series/{series_uid}/instances/{sop_uid}/raw")
    def api_dicomweb_raw(
        study_uid: str,
        series_uid: str,
        sop_uid: str,
        session: Session = Depends(require_session),
    ) -> Response:
        try:
            client = require_dicomweb()
            obj = client.wado_retrieve_instance(study_uid, series_uid, sop_uid)
            return Response(
                content=obj.raw_bytes,
                media_type="application/dicom",
                headers={
                    "Content-Disposition": f'inline; filename="{sop_uid}.dcm"',
                    "X-PACS-Source-SHA256": obj.sha256_hex,
                },
            )
        except Exception as error:
            raise http_from_error(error) from None

    @router.post("/api/v1/dicomweb/studies")
    def api_dicomweb_stow(
        file: UploadFile = File(...),
        session: Session = Depends(require_session),
    ) -> dict:
        """Validate uploaded DICOM with B before forwarding to Orthanc via STOW-RS."""
        try:
            data = file.file.read(MAX_FILE_BYTES + 1)
            if len(data) > MAX_FILE_BYTES:
                raise HTTPException(status_code=413, detail="STOW-RS 업로드 크기가 20 MB 제한을 초과했습니다.")
            imported = read_dicom_frame(file.filename or "stow.dcm", data, 0)
            client = require_dicomweb()
            stored = client.stow_store_instance(data, study_uid=imported.study_uid)
            return {
                "status": stored["status"],
                "study_uid": imported.study_uid,
                "series_uid": imported.series_uid,
                "sop_uid": imported.sop_uid,
                "sha256": stored["sha256"],
                "frame_count": imported.frame_count,
            }
        except Exception as error:
            raise http_from_error(error) from None

    @router.post("/api/v1/dicomweb/studies/{study_uid}/series/{series_uid}/instances/{sop_uid}/import")
    def api_dicomweb_import_to_storage(
        study_uid: str,
        series_uid: str,
        sop_uid: str,
        issuer: str = Query(...),
        patient_id: str = Query(...),
        session: Session = Depends(require_session),
    ) -> dict:
        """Retrieve verified DICOM from Orthanc (WADO-RS) and register into owner-scoped C storage."""
        try:
            client = require_dicomweb()
            obj = client.wado_retrieve_instance(study_uid, series_uid, sop_uid)
            selected = StudyIdentity(study_uid, PatientIdentity(issuer, patient_id))
            result = register_dicom_file(
                cfg.firebase_project_id, session, cfg.local_storage_dir,
                selected, series_uid, f"{sop_uid}.dcm", obj.raw_bytes,
                allow_multiframe=True,
            )
            return {
                "status": result.status,
                "completed": result.completed,
                "sop_uid": result.sop_uid,
                "original_key": result.original_key,
                "sha256": obj.sha256_hex,
                "message": result.message,
            }
        except Exception as error:
            raise http_from_error(error) from None

    return router
