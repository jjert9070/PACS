"""FastAPI REST API wrapping verified B and C pure Python PACS modules."""

from __future__ import annotations

from dataclasses import asdict
from io import BytesIO
from typing import Callable

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from anonymize_export import export_anonymized_dicom
from api.auth import verify_firebase_id_token
from api.config import ApiSettings, load_settings
from api.schemas import (
    AnonymizeExportRequest,
    HoldResolveRequest,
    LineProfileRequest,
    LoginRequest,
    MeasureEvaluateRequest,
    MprFallbackRequest,
    PatientCreateRequest,
    ReportListRequest,
    ReportLoadRequest,
    ReportSaveRequest,
    ReviewLoadRequest,
    ReviewSaveRequest,
    RoleChangeRequest,
    SeriesCreateRequest,
    StudyCreateRequest,
    VtkBundleRequest,
)
from audit_log import change_user_role, query_audit_events
from dicom_input import DicomReadError, read_dicom, read_dicom_frame, storage_metadata, storage_metadata_multiframe
from dicom_instance_store import DicomInputError, DicomInstanceConflict, list_series_instances, open_dicom_original
from dicom_storage_flow import DicomOpenError, open_dicom_display, register_dicom_file
from dicom_window import apply_auto_window, apply_dicom_window, apply_window_preset
from dicomweb_client import DicomWebClient, DicomWebError
from firebase_client import FirebaseRequestError, Session, sign_in
from hold_resolution import list_hold_resolutions, resolve_held_dicom
from line_profile import line_profile
from local_storage import LocalStorageError
from measurement_tools import MeasurementInputError, calibration_from_metadata, measure_annotation
from mpr_volume import build_volume, maximum_intensity_projection, oblique_slice, orthogonal_slice
from patient_study_identity import PatientIdentity, StudyIdentity, StudyPatientConflict
from patient_study_store import list_patients, list_studies, save_patient, save_study
from report_store import export_report_pdf, list_reports, load_report, save_report
from review_sources import ReviewSourceError, open_review_context
from review_store import load_review, save_review
from series_store import Series, list_study_series, save_series
from vtk_handoff import load_series_vtk_bundle, slice_to_2d_fallback


def _http_from_error(error: Exception) -> HTTPException:
    if isinstance(error, HTTPException):
        return error
    if isinstance(error, FirebaseRequestError):
        status = {401: 401, 403: 403, 404: 404, 409: 409}.get(error.status, 502)
        return HTTPException(status_code=status, detail=str(error))
    if isinstance(error, ReviewSourceError):
        status = {
            "session_expired": 401,
            "permission_denied": 403,
            "original_unavailable": 404,
            "source_mismatch": 403,
            "unsupported_frame": 422,
            "invalid_input": 400,
        }.get(error.code, 400)
        return HTTPException(status_code=status, detail={"code": error.code, "message": str(error)})
    if isinstance(error, DicomOpenError):
        status = {
            "session_expired": 401,
            "permission_denied": 403,
            "not_found": 404,
            "original_unavailable": 404,
            "link_mismatch": 409,
            "unsupported_frame": 422,
        }.get(error.code, 400)
        return HTTPException(status_code=status, detail={"code": error.code, "message": str(error)})
    if isinstance(error, (DicomInstanceConflict, StudyPatientConflict)):
        return HTTPException(status_code=409, detail=str(error))
    if isinstance(error, LocalStorageError):
        return HTTPException(status_code=404, detail=str(error))
    if isinstance(error, (DicomReadError, DicomInputError, MeasurementInputError, ValueError, TypeError)):
        return HTTPException(status_code=422, detail=str(error))
    if isinstance(error, DicomWebError):
        status = error.status if error.status in (400, 401, 403, 404, 409) else 502
        return HTTPException(status_code=status, detail={"stage": error.stage, "message": str(error)})
    return HTTPException(status_code=500, detail="내부 서버 오류가 발생했습니다.")


def create_app(
    *,
    settings: ApiSettings | None = None,
    token_verifier: Callable[[str, str], Session] | None = None,
    dicomweb_client_factory: Callable[[ApiSettings], DicomWebClient] | None = None,
) -> FastAPI:
    cfg = settings if settings is not None else load_settings()
    verifier = token_verifier if token_verifier is not None else verify_firebase_id_token

    application = FastAPI(
        title="PACS Commercial Web API",
        version="0.1.0",
        description="FastAPI backend wrapping verified B/C DICOM, MPR/VTK, review, report, and audit modules.",
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "X-PACS-Requires-Visual-Review",
            "X-PACS-Burned-In-Annotation",
            "X-PACS-Audit-Event-Id",
            "X-PACS-Exported-SHA256",
            "X-PACS-Frame-Count",
            "X-PACS-Frame-Index",
            "X-PACS-Source-SHA256",
        ],
    )

    def _require_dicomweb() -> DicomWebClient:
        if dicomweb_client_factory is not None:
            return dicomweb_client_factory(cfg)
        if not cfg.orthanc_dicomweb_url:
            raise HTTPException(status_code=503, detail="Orthanc DICOMweb 서버(PACS_ORTHANC_DICOMWEB_URL)가 설정되지 않았습니다.")
        return DicomWebClient(
            cfg.orthanc_dicomweb_url,
            username=cfg.orthanc_username or None,
            password=cfg.orthanc_password or None,
        )

    def require_session(authorization: str | None = Header(default=None)) -> Session:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Bearer 인증 토큰이 필요합니다.")
        token = authorization[len("Bearer "):].strip()
        if not token:
            raise HTTPException(status_code=401, detail="Bearer 인증 토큰이 비어 있습니다.")
        try:
            return verifier(cfg.firebase_api_key, token)
        except Exception as error:
            raise _http_from_error(error) from None

    @application.get("/api/v1/health")
    def health() -> dict:
        return {
            "status": "ok",
            "service": "pacs-api",
            "version": "0.1.0",
            "firebase_configured": bool(cfg.firebase_project_id and cfg.firebase_api_key),
            "orthanc_configured": bool(cfg.orthanc_dicomweb_url),
        }

    @application.post("/api/v1/auth/login")
    def auth_login(body: LoginRequest) -> dict:
        if not cfg.firebase_api_key:
            raise HTTPException(status_code=503, detail="Firebase API 키가 설정되지 않았습니다.")
        try:
            session = sign_in(cfg.firebase_api_key, body.email, body.password)
        except Exception as error:
            raise _http_from_error(error) from None
        return {
            "uid": session.uid,
            "email": session.email,
            "id_token": session.id_token,
        }

    @application.get("/api/v1/auth/me")
    def auth_me(session: Session = Depends(require_session)) -> dict:
        return {"uid": session.uid, "email": session.email}

    # --- Patients, Studies, Series ---

    @application.get("/api/v1/patients")
    def api_list_patients(
        query: str = "",
        issuer: str = "",
        page_token: str = "",
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            items, next_token = list_patients(
                cfg.firebase_project_id, session, page_token=page_token, query=query, issuer=issuer,
            )
            return {
                "patients": [{"issuer": p.issuer, "patient_id": p.patient_id} for p in items],
                "next_page_token": next_token,
            }
        except Exception as error:
            raise _http_from_error(error) from None

    @application.post("/api/v1/patients", status_code=201)
    def api_create_patient(body: PatientCreateRequest, session: Session = Depends(require_session)) -> dict:
        try:
            patient = PatientIdentity(body.issuer, body.patient_id)
            save_patient(cfg.firebase_project_id, session, patient)
            return {"issuer": patient.issuer, "patient_id": patient.patient_id}
        except Exception as error:
            raise _http_from_error(error) from None

    @application.get("/api/v1/studies")
    def api_list_studies(
        query: str = "",
        issuer: str = "",
        patient_id: str = "",
        study_id: str = "",
        page_token: str = "",
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            items, next_token = list_studies(
                cfg.firebase_project_id, session, page_token=page_token,
                query=query, issuer=issuer, patient_id=patient_id, study_id=study_id,
            )
            return {
                "studies": [
                    {"study_id": s.study_id, "issuer": s.patient.issuer, "patient_id": s.patient.patient_id}
                    for s in items
                ],
                "next_page_token": next_token,
            }
        except Exception as error:
            raise _http_from_error(error) from None

    @application.post("/api/v1/studies", status_code=201)
    def api_create_study(body: StudyCreateRequest, session: Session = Depends(require_session)) -> dict:
        try:
            study = StudyIdentity(body.study_id, PatientIdentity(body.issuer, body.patient_id))
            save_study(cfg.firebase_project_id, session, study)
            return {"study_id": study.study_id, "issuer": study.patient.issuer, "patient_id": study.patient.patient_id}
        except Exception as error:
            raise _http_from_error(error) from None

    @application.get("/api/v1/studies/{study_id}/series")
    def api_list_series(
        study_id: str,
        page_token: str = "",
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            items, next_token = list_study_series(cfg.firebase_project_id, session, study_id, page_token)
            return {
                "series": [
                    {
                        "study_id": s.study_id,
                        "series_id": s.series_id,
                        "modality": s.modality,
                        "body_region": s.body_region,
                    }
                    for s in items
                ],
                "next_page_token": next_token,
            }
        except Exception as error:
            raise _http_from_error(error) from None

    @application.post("/api/v1/studies/{study_id}/series", status_code=201)
    def api_create_series(
        study_id: str,
        body: SeriesCreateRequest,
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            series = Series(study_id, body.series_id, body.modality, body.body_region)
            save_series(cfg.firebase_project_id, session, series)
            return {
                "study_id": series.study_id,
                "series_id": series.series_id,
                "modality": series.modality,
                "body_region": series.body_region,
            }
        except Exception as error:
            raise _http_from_error(error) from None

    # --- DICOM Registration, Raw Bytes, Frame Display & Windowing ---

    @application.post("/api/v1/studies/{study_id}/series/{series_uid}/instances")
    async def api_register_dicom(
        study_id: str,
        series_uid: str,
        issuer: str = Form(...),
        patient_id: str = Form(...),
        allow_multiframe: bool = Form(True),
        file: UploadFile = File(...),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            data = await file.read()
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
            raise _http_from_error(error) from None

    @application.get("/api/v1/studies/{study_id}/series/{series_uid}/instances")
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
            raise _http_from_error(error) from None

    @application.get("/api/v1/studies/{study_id}/series/{series_uid}/instances/{sop_uid}/raw")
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
                headers={"Content-Disposition": f'inline; filename="{sop_uid}.dcm"'},
            )
        except Exception as error:
            raise _http_from_error(error) from None

    @application.get("/api/v1/studies/{study_id}/series/{series_uid}/instances/{sop_uid}/frames/{frame_index}")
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
            raise _http_from_error(error) from None

    # --- Measurements & Line Profile ---

    @application.post("/api/v1/measurements/evaluate")
    def api_measure_evaluate(
        body: MeasureEvaluateRequest,
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            _, _, geometry = open_review_context(
                cfg.firebase_project_id, session, cfg.local_storage_dir, body.source_ref,
            )
            calibration = calibration_from_metadata(body.source_ref, geometry)
            frame_count = geometry.get("frame_count") if isinstance(geometry, dict) else None
            measurement = measure_annotation(
                body.source_ref, body.geometry, calibration, frame_count=frame_count,
            )
            return {"calibration": calibration, "measurement": measurement}
        except Exception as error:
            raise _http_from_error(error) from None

    @application.post("/api/v1/measurements/line-profile")
    def api_line_profile(
        body: LineProfileRequest,
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            source, _, geometry = open_review_context(
                cfg.firebase_project_id, session, cfg.local_storage_dir, body.source_ref,
            )
            frame_count = geometry.get("frame_count") if isinstance(geometry, dict) else None
            if body.source_ref.get("file_format") == "DICOM":
                profile_data = read_dicom_frame(
                    source.name, source.original_bytes, body.source_ref["frame_index"],
                )
            else:
                profile_data = source.image
            return line_profile(body.source_ref, body.geometry, profile_data, frame_count=frame_count)
        except Exception as error:
            raise _http_from_error(error) from None

    # --- 3D / MPR & VTK.js Handoff ---

    @application.post("/api/v1/studies/{study_id}/series/{series_uid}/vtk-bundle")
    def api_vtk_bundle(
        study_id: str,
        series_uid: str,
        body: VtkBundleRequest,
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            selected = StudyIdentity(study_id, PatientIdentity(body.issuer, body.patient_id))
            return load_series_vtk_bundle(
                cfg.firebase_project_id, session, cfg.local_storage_dir,
                selected, series_uid,
                threshold=body.threshold, dtype=body.dtype, include_scalars=body.include_scalars,
            )
        except Exception as error:
            raise _http_from_error(error) from None

    @application.post("/api/v1/studies/{study_id}/series/{series_uid}/mpr-fallback")
    def api_mpr_fallback(
        study_id: str,
        series_uid: str,
        body: MprFallbackRequest,
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            selected = StudyIdentity(study_id, PatientIdentity(body.issuer, body.patient_id))
            instances, _ = list_series_instances(cfg.firebase_project_id, session, study_id, series_uid)
            slices = [
                read_dicom(
                    inst.metadata.sop_uid + ".dcm",
                    open_dicom_original(
                        cfg.firebase_project_id, session, cfg.local_storage_dir,
                        selected, series_uid, inst.metadata.sop_uid, storage_metadata,
                    ),
                )
                for inst in instances
            ]
            vol = build_volume(slices)
            if body.mode == "orthogonal":
                sl = orthogonal_slice(vol, body.plane, body.index)
            elif body.mode == "mip":
                sl = maximum_intensity_projection(vol, body.plane)
            else:
                if None in (body.center_mm, body.normal, body.up, body.size, body.step_mm):
                    raise ValueError("사선 단면(oblique)에는 center_mm, normal, up, size, step_mm가 필요합니다.")
                sl = oblique_slice(vol, body.center_mm, body.normal, body.up, body.size, body.step_mm)
            return slice_to_2d_fallback(
                sl, center=body.window_center, width=body.window_width, inverted=body.inverted,
            )
        except Exception as error:
            raise _http_from_error(error) from None

    # --- Reviews & Reports ---

    @application.post("/api/v1/reviews")
    def api_save_review(body: ReviewSaveRequest, session: Session = Depends(require_session)) -> dict:
        result = save_review(
            cfg.firebase_project_id, session, cfg.local_storage_dir,
            body.draft, body.expected_version, body.operation_id,
        )
        if result["status"] == "conflict":
            raise HTTPException(status_code=409, detail=result)
        if result["status"] == "rejected":
            raise HTTPException(status_code=422, detail=result)
        if result["status"] == "failed":
            status = {"session_expired": 401, "permission_denied": 403}.get(result["code"], 502)
            raise HTTPException(status_code=status, detail=result)
        return result

    @application.post("/api/v1/reviews/{review_id}/load")
    def api_load_review(
        review_id: str,
        body: ReviewLoadRequest,
        session: Session = Depends(require_session),
    ) -> dict:
        result = load_review(
            cfg.firebase_project_id, session, cfg.local_storage_dir,
            body.source_ref, review_id, revision=body.revision,
        )
        if result["status"] == "not_found":
            raise HTTPException(status_code=404, detail=result)
        if result["status"] != "ok":
            status = {"session_expired": 401, "permission_denied": 403, "source_mismatch": 403}.get(result["code"], 422)
            raise HTTPException(status_code=status, detail=result)
        return {
            "status": result["status"],
            "code": result["code"],
            "snapshot": result["snapshot"],
            "source_id": result["source"].source_id,
            "has_processing": result["processing_record"] is not None,
        }

    @application.post("/api/v1/reports")
    def api_save_report(body: ReportSaveRequest, session: Session = Depends(require_session)) -> dict:
        result = save_report(
            cfg.firebase_project_id, session, cfg.local_storage_dir,
            body.draft, body.expected_version, body.operation_id,
        )
        if result["status"] == "conflict":
            raise HTTPException(status_code=409, detail=result)
        if result["status"] == "rejected":
            raise HTTPException(status_code=422, detail=result)
        if result["status"] == "failed":
            status = {"session_expired": 401, "permission_denied": 403}.get(result["code"], 502)
            raise HTTPException(status_code=status, detail=result)
        return result

    @application.post("/api/v1/reports/list")
    def api_list_reports(body: ReportListRequest, session: Session = Depends(require_session)) -> dict:
        result = list_reports(cfg.firebase_project_id, session, body.source_ref, page_token=body.page_token)
        if result["status"] != "ok":
            status = {"session_expired": 401, "permission_denied": 403, "source_mismatch": 403}.get(result["code"], 422)
            raise HTTPException(status_code=status, detail=result)
        return result

    @application.post("/api/v1/reports/{report_id}/load")
    def api_load_report(
        report_id: str,
        body: ReportLoadRequest,
        session: Session = Depends(require_session),
    ) -> dict:
        result = load_report(
            cfg.firebase_project_id, session, cfg.local_storage_dir,
            body.source_ref, report_id, revision=body.revision,
        )
        if result["status"] == "not_found":
            raise HTTPException(status_code=404, detail=result)
        if result["status"] != "ok":
            status = {"session_expired": 401, "permission_denied": 403, "source_mismatch": 403}.get(result["code"], 422)
            raise HTTPException(status_code=status, detail=result)
        return {
            "status": result["status"],
            "code": result["code"],
            "snapshot": result["snapshot"],
            "source_id": result["source"].source_id,
        }

    @application.post("/api/v1/reports/{report_id}/pdf")
    def api_export_report_pdf(
        report_id: str,
        body: ReportLoadRequest,
        session: Session = Depends(require_session),
    ) -> Response:
        result = export_report_pdf(
            cfg.firebase_project_id, session, cfg.local_storage_dir,
            body.source_ref, report_id, revision=body.revision,
        )
        if result["status"] == "not_found":
            raise HTTPException(status_code=404, detail=result)
        if result["status"] != "ok":
            status = {"session_expired": 401, "permission_denied": 403, "source_mismatch": 403}.get(result["code"], 422)
            raise HTTPException(status_code=status, detail=result)
        return Response(
            content=result["pdf_bytes"],
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="report_{report_id}.pdf"'},
        )

    # --- Anonymized Export, Hold Resolution, Audit Log & Roles ---

    @application.post("/api/v1/export/anonymize")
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
            raise _http_from_error(error) from None

    @application.post("/api/v1/holds/resolve")
    def api_resolve_hold(body: HoldResolveRequest, session: Session = Depends(require_session)) -> dict:
        try:
            before_study = StudyIdentity(
                body.before_study_id, PatientIdentity(body.before_issuer, body.before_patient_id),
            )
            after_study = None
            if body.action == "reassign":
                if not all((body.after_study_id, body.after_issuer, body.after_patient_id)):
                    raise ValueError("reassign에는 after_study_id, after_issuer, after_patient_id가 필요합니다.")
                after_study = StudyIdentity(
                    body.after_study_id, PatientIdentity(body.after_issuer, body.after_patient_id),
                )
            res = resolve_held_dicom(
                cfg.local_storage_dir, session, body.sop_uid, body.action, body.reason,
                before_study, body.original_key,
                before_status=body.before_status, after_study=after_study, resolution_id=body.resolution_id,
            )
            return asdict(res)
        except Exception as error:
            raise _http_from_error(error) from None

    @application.get("/api/v1/holds")
    def api_list_holds(
        sop_uid: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            items = list_hold_resolutions(cfg.local_storage_dir, session, sop_uid=sop_uid, limit=limit)
            return {"resolutions": [asdict(item) for item in items]}
        except Exception as error:
            raise _http_from_error(error) from None

    @application.get("/api/v1/audit/events")
    def api_query_audit(
        actor_uid: str | None = None,
        action: str | None = None,
        target_id: str | None = None,
        start_at: str | None = None,
        end_at: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            events = query_audit_events(
                cfg.local_storage_dir, session,
                actor_uid=actor_uid, action=action, target_id=target_id,
                start_at=start_at, end_at=end_at, limit=limit,
            )
            return {"events": [asdict(ev) for ev in events]}
        except Exception as error:
            raise _http_from_error(error) from None

    @application.post("/api/v1/admin/roles")
    def api_change_role(body: RoleChangeRequest, session: Session = Depends(require_session)) -> dict:
        try:
            return change_user_role(
                cfg.local_storage_dir, session,
                body.actor_role, body.target_uid, body.new_role, body.reason,
            )
        except PermissionError as error:
            raise HTTPException(status_code=403, detail=str(error)) from None
        except Exception as error:
            raise _http_from_error(error) from None

    # --- Phase 2: Orthanc DICOMweb Bridge (QIDO-RS, WADO-RS, STOW-RS) ---

    @application.get("/api/v1/dicomweb/status")
    def api_dicomweb_status(session: Session = Depends(require_session)) -> dict:
        try:
            client = _require_dicomweb()
            tcp = client.probe_tcp()
            service = client.probe_service() if tcp.ok else None
            return {
                "configured": True,
                "tcp": asdict(tcp),
                "service": asdict(service) if service is not None else None,
                "ready": bool(tcp.ok and service is not None and service.ok),
            }
        except Exception as error:
            raise _http_from_error(error) from None

    @application.get("/api/v1/dicomweb/studies")
    def api_dicomweb_studies(
        patient_id: str = "",
        study_uid: str = "",
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            client = _require_dicomweb()
            rows = client.qido_studies(patient_id=patient_id, study_uid=study_uid, limit=limit, offset=offset)
            return {"studies": rows}
        except Exception as error:
            raise _http_from_error(error) from None

    @application.get("/api/v1/dicomweb/studies/{study_uid}/series")
    def api_dicomweb_series(
        study_uid: str,
        limit: int = Query(default=100, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            client = _require_dicomweb()
            return {"series": client.qido_series(study_uid, limit=limit, offset=offset)}
        except Exception as error:
            raise _http_from_error(error) from None

    @application.get("/api/v1/dicomweb/studies/{study_uid}/series/{series_uid}/instances")
    def api_dicomweb_instances(
        study_uid: str,
        series_uid: str,
        limit: int = Query(default=200, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            client = _require_dicomweb()
            return {"instances": client.qido_instances(study_uid, series_uid, limit=limit, offset=offset)}
        except Exception as error:
            raise _http_from_error(error) from None

    @application.get("/api/v1/dicomweb/studies/{study_uid}/series/{series_uid}/instances/{sop_uid}/raw")
    def api_dicomweb_raw(
        study_uid: str,
        series_uid: str,
        sop_uid: str,
        session: Session = Depends(require_session),
    ) -> Response:
        try:
            client = _require_dicomweb()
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
            raise _http_from_error(error) from None

    @application.post("/api/v1/dicomweb/studies")
    async def api_dicomweb_stow(
        file: UploadFile = File(...),
        session: Session = Depends(require_session),
    ) -> dict:
        """Validate uploaded DICOM with B before forwarding to Orthanc via STOW-RS."""
        try:
            data = await file.read()
            imported = read_dicom_frame(file.filename or "stow.dcm", data, 0)
            client = _require_dicomweb()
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
            raise _http_from_error(error) from None

    @application.post("/api/v1/dicomweb/studies/{study_uid}/series/{series_uid}/instances/{sop_uid}/import")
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
            client = _require_dicomweb()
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
            raise _http_from_error(error) from None

    return application


app = create_app()
