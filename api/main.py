"""FastAPI REST API wrapping verified B and C pure Python PACS modules."""

from __future__ import annotations

import base64
from collections import OrderedDict, deque
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
from io import BytesIO
import os
import threading
import time
from typing import Callable

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from anonymize_export import export_anonymized_dicom
from api.auth import verify_firebase_id_token
from api.config import ApiSettings, load_settings
from api.plugins_router import build_router as build_plugins_router
from api.schemas import (
    AnonymizeExportRequest,
    HoldResolveRequest,
    HoldRetryRequest,
    LineProfileRequest,
    LoginRequest,
    MeasureEvaluateRequest,
    MprFallbackRequest,
    OverlayLoadRequest,
    OverlaySaveRequest,
    PatientCreateRequest,
    ReportListRequest,
    ReportLoadRequest,
    ReportSaveRequest,
    ReviewLoadRequest,
    ReviewSaveRequest,
    RoiEvaluateRequest,
    RoleChangeRequest,
    SeriesCreateRequest,
    StudyCreateRequest,
    VtkBundleRequest,
)
from viewer_overlay_store import load_viewer_overlays, save_viewer_overlays
from audit_log import VALID_ROLES, change_user_role, get_user_role, list_role_assignments, query_audit_events
from case_records import ProcessingRecord
from dicom_input import DicomReadError, read_dicom_frame, storage_metadata_multiframe
from dicom_instance_store import DicomInputError, DicomInstanceConflict, list_series_instances, open_dicom_original
from dicom_storage_flow import DicomOpenError, list_pending, open_dicom_display, register_dicom_file, retry_pending
from dicom_window import apply_auto_window, apply_dicom_window, apply_window_preset
from dicomweb_client import DicomWebClient, DicomWebError
from firebase_client import FirebaseRequestError, Session, sign_in
from hold_resolution import list_hold_resolutions, resolve_held_dicom
from image_processing import (
    GAMMA_ALGORITHM_ID,
    GAUSSIAN_ALGORITHM_ID,
    THRESHOLD_ALGORITHM_ID,
    gamma_correction,
    gaussian_blur,
    threshold_segmentation,
)
from line_profile import line_profile
from local_storage import LocalStorageError
from measurement_tools import MeasurementInputError, calibration_from_metadata, measure_annotation
from mpr_volume import maximum_intensity_projection, oblique_slice, orthogonal_slice
from patient_study_identity import PatientIdentity, StudyIdentity, StudyPatientConflict
from patient_study_store import list_patients, list_studies, save_patient, save_study
from processing_compat import CURRENT_VERSIONS, check_compatibility, processing_environment
from report_store import export_report_pdf, list_reports, load_report, save_report
from review_sources import ReviewSourceError, open_review_context
from review_store import load_review, save_review
from roi import COORDINATE_SYSTEM, compare_roi, validate_roi
from series_store import Series, list_study_series, save_series
from src.pacs.shared.viewer_core import MAX_FILE_BYTES
from vtk_handoff import (
    load_series_volume_with_meta,
    load_series_vtk_bundle,
    slice_to_2d_fallback,
)


def _execute_b_algorithm(image, algorithm_id: str, parameters: dict):
    if algorithm_id == GAUSSIAN_ALGORITHM_ID:
        return gaussian_blur(image, radius=parameters["radius"])
    if algorithm_id == GAMMA_ALGORITHM_ID:
        return gamma_correction(image, gamma=parameters["gamma"])
    if algorithm_id == THRESHOLD_ALGORITHM_ID:
        return threshold_segmentation(image, threshold=parameters["threshold"])
    raise ValueError(f"지원하지 않는 알고리즘입니다: {algorithm_id!r}")



def _http_from_error(error: Exception) -> HTTPException:
    if isinstance(error, HTTPException):
        return error
    if isinstance(error, FirebaseRequestError):
        status = {None: 502, 401: 401, 403: 403, 404: 404, 409: 409}.get(error.status, 502)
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

    rate_write_limit = max(0, int(os.environ.get("PACS_RATE_LIMIT_WRITE_PER_MIN", "120")))
    rate_read_limit = max(0, int(os.environ.get("PACS_RATE_LIMIT_READ_PER_MIN", "600")))
    rate_buckets: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
    rate_lock = threading.Lock()
    rate_window_sec = 60.0
    rate_max_keys = 2048

    @application.middleware("http")
    async def rate_limit_middleware(request: Request, call_next):
        if request.method == "OPTIONS" or request.url.path == "/api/v1/health":
            return await call_next(request)
        bucket_kind = "read" if request.method in ("GET", "HEAD") else "write"
        limit = rate_read_limit if bucket_kind == "read" else rate_write_limit
        if limit <= 0:
            return await call_next(request)
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        client_ip = forwarded or (request.client.host if request.client else "unknown")
        key = (client_ip, bucket_kind)
        now = time.monotonic()
        with rate_lock:
            timestamps = rate_buckets.get(key)
            if timestamps is None:
                if len(rate_buckets) >= rate_max_keys:
                    rate_buckets.popitem(last=False)
                timestamps = deque()
                rate_buckets[key] = timestamps
            else:
                rate_buckets.move_to_end(key)
            cutoff = now - rate_window_sec
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            if len(timestamps) >= limit:
                retry_after = max(1, int(rate_window_sec - (now - timestamps[0])) + 1)
                return JSONResponse(
                    status_code=429,
                    content={"detail": "요청이 너무 빠르게 반복되고 있습니다. 잠시 후 다시 시도하세요."},
                    headers={"Retry-After": str(retry_after)},
                )
            timestamps.append(now)
        return await call_next(request)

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
        role = get_user_role(
            cfg.local_storage_dir, session, session.uid,
            admin_uids=cfg.admin_uids, admin_emails=cfg.admin_emails,
        )
        return {"uid": session.uid, "email": session.email, "role": role}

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
                headers={
                    "Content-Disposition": f'inline; filename="{sop_uid}.dcm"',
                    "X-PACS-Source-SHA256": sha256(raw).hexdigest(),
                },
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

    @application.get("/api/v1/studies/{study_id}/series/{series_uid}/instances/{sop_uid}/frames/{frame_index}/context")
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
            raise _http_from_error(error) from None

    # --- Measurements, Line Profile & ROI Statistics / Processing ---

    @application.post("/api/v1/roi/evaluate")
    def api_roi_evaluate(
        body: RoiEvaluateRequest,
        session: Session = Depends(require_session),
    ) -> dict:
        """Evaluate canonical B ROI statistics and optional image processing for /reviews drafts."""
        try:
            source, mapping, _ = open_review_context(
                cfg.firebase_project_id, session, cfg.local_storage_dir, body.source_ref,
            )
            result_img = None
            env = None
            alg_version = None
            if body.algorithm_id is not None:
                alg_version = body.algorithm_version or CURRENT_VERSIONS.get(body.algorithm_id, "")
                params = body.parameters or {}
                env = processing_environment(body.algorithm_id)
                compat = check_compatibility(body.algorithm_id, alg_version, params, env)
                if compat.status != "supported":
                    raise ValueError(" ".join(compat.reasons) or "지원하지 않는 처리 설정입니다.")
                result_img = _execute_b_algorithm(source.image, body.algorithm_id, params)

            bounds = None
            roi_stats = None
            if body.roi is not None:
                bounds = list(validate_roi(body.roi, source.image.size))
                roi_stats = compare_roi(source.image, result_img, bounds)
                roi_stats["source_id"] = source.source_id

            processing_payload = None
            result_b64 = None
            if result_img is not None:
                buf = BytesIO()
                result_img.save(buf, format="PNG")
                result_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                processing_payload = {
                    "source_id": source.source_id,
                    "algorithm_id": body.algorithm_id,
                    "algorithm_version": alg_version,
                    "parameters": body.parameters or {},
                    "roi": bounds,
                    "statistics": roi_stats if bounds is not None else {},
                    "coordinate_space": COORDINATE_SYSTEM,
                    "environment": env,
                }
            return {
                "source_ref": body.source_ref,
                "display_mapping": mapping,
                "roi": bounds,
                "roi_statistics": roi_stats,
                "processing": processing_payload,
                "result_png_base64": result_b64,
            }
        except Exception as error:
            raise _http_from_error(error) from None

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
            vol, _, z_meta = load_series_volume_with_meta(
                cfg.firebase_project_id, session, cfg.local_storage_dir, selected, series_uid,
            )
            if body.mode == "orthogonal":
                sl = orthogonal_slice(vol, body.plane, body.index)
            elif body.mode == "mip":
                sl = maximum_intensity_projection(vol, body.plane)
            else:
                if None in (body.center_mm, body.normal, body.up, body.size, body.step_mm):
                    raise ValueError("사선 단면(oblique)에는 center_mm, normal, up, size, step_mm가 필요합니다.")
                sl = oblique_slice(vol, body.center_mm, body.normal, body.up, body.size, body.step_mm)
            payload = slice_to_2d_fallback(
                sl, center=body.window_center, width=body.window_width, inverted=body.inverted,
            )
            payload["derivation"].update(z_meta)
            return payload
        except Exception as error:
            raise _http_from_error(error) from None

    # --- Reviews & Reports ---

    @application.post("/api/v1/reviews")
    def api_save_review(body: ReviewSaveRequest, session: Session = Depends(require_session)) -> dict:
        draft = deepcopy(body.draft)
        proc = draft.get("processing") if isinstance(draft, dict) else None
        if isinstance(proc, dict):
            try:
                source, _, _ = open_review_context(
                    cfg.firebase_project_id, session, cfg.local_storage_dir, draft.get("source_ref"),
                )
                alg_id = proc.get("algorithm_id", "")
                alg_ver = proc.get("algorithm_version") or CURRENT_VERSIONS.get(alg_id, "")
                params = proc.get("parameters", {})
                env = proc.get("environment") or processing_environment(alg_id)
                compat = check_compatibility(alg_id, alg_ver, params, env)
                if compat.status != "supported":
                    raise ValueError("지원하지 않는 처리 설정입니다.")
                result_img = _execute_b_algorithm(source.image, alg_id, params)
                roi_bounds = draft.get("roi")
                stats = draft.get("roi_statistics") if roi_bounds is not None else {}
                draft["processing"] = ProcessingRecord(
                    source_id=source.source_id,
                    algorithm_id=alg_id,
                    algorithm_version=alg_ver,
                    parameters=params,
                    result=result_img,
                    roi=tuple(roi_bounds) if isinstance(roi_bounds, (list, tuple)) else None,
                    statistics=stats if isinstance(stats, dict) else {},
                    environment=env,
                )
            except Exception as error:
                raise _http_from_error(error) from None
        result = save_review(
            cfg.firebase_project_id, session, cfg.local_storage_dir,
            draft, body.expected_version, body.operation_id,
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
        proc_rec = result["processing_record"]
        processing_result = None
        if proc_rec is not None:
            buf = BytesIO()
            proc_rec.result.save(buf, format="PNG")
            compat = check_compatibility(
                proc_rec.algorithm_id, proc_rec.algorithm_version, proc_rec.parameters, proc_rec.environment,
            )
            processing_result = {
                "source_id": proc_rec.source_id,
                "algorithm_id": proc_rec.algorithm_id,
                "algorithm_version": proc_rec.algorithm_version,
                "parameters": proc_rec.parameters,
                "roi": list(proc_rec.roi) if proc_rec.roi is not None else None,
                "statistics": proc_rec.statistics,
                "environment": proc_rec.environment,
                "compatibility": asdict(compat),
                "result_png_base64": base64.b64encode(buf.getvalue()).decode("ascii"),
            }
        return {
            "status": result["status"],
            "code": result["code"],
            "snapshot": result["snapshot"],
            "source_id": result["source"].source_id,
            "has_processing": proc_rec is not None,
            "processing_result": processing_result,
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
                if not body.after_study_id or not body.after_issuer or not body.after_patient_id:
                    raise ValueError("reassign에는 after_study_id, after_issuer, after_patient_id가 필요합니다.")
                after_study = StudyIdentity(
                    body.after_study_id, PatientIdentity(body.after_issuer, body.after_patient_id),
                )
            normalized_status = "on_hold" if body.before_status == "held" else body.before_status
            res = resolve_held_dicom(
                cfg.local_storage_dir, session, body.sop_uid, body.action, body.reason,
                before_study, body.original_key,
                before_status=normalized_status, after_study=after_study, resolution_id=body.resolution_id,
            )
            return asdict(res)
        except Exception as error:
            raise _http_from_error(error) from None

    def _serialize_pending_holds(session: Session, sop_uid: str | None = None, limit: int = 100) -> list[dict]:
        pending_items = list_pending(cfg.firebase_project_id, session, cfg.local_storage_dir)
        resolved_uids = {
            item.sop_uid for item in list_hold_resolutions(cfg.local_storage_dir, session, sop_uid=sop_uid, limit=500)
        }
        rows = []
        for p in pending_items:
            if sop_uid is not None and p.sop_uid != sop_uid:
                continue
            if p.sop_uid in resolved_uids:
                continue
            rows.append({
                "sop_uid": p.sop_uid,
                "study_id": p.selected.study_id,
                "issuer": p.selected.patient.issuer,
                "patient_id": p.selected.patient.patient_id,
                "series_uid": p.series_uid,
                "original_key": p.original_key,
                "state": p.state,
                "before_status": "conflict" if p.state == "conflict" else "on_hold",
            })
        return rows[:limit]

    @application.get("/api/v1/holds")
    def api_list_holds(
        sop_uid: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            items = list_hold_resolutions(cfg.local_storage_dir, session, sop_uid=sop_uid, limit=limit)
            pending_holds = _serialize_pending_holds(session, sop_uid=sop_uid, limit=limit)
            return {
                "pending_holds": pending_holds,
                "resolutions": [asdict(item) for item in items],
            }
        except Exception as error:
            raise _http_from_error(error) from None

    @application.get("/api/v1/holds/pending")
    def api_list_pending_holds(
        sop_uid: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            return {"pending_holds": _serialize_pending_holds(session, sop_uid=sop_uid, limit=limit)}
        except Exception as error:
            raise _http_from_error(error) from None

    @application.post("/api/v1/holds/retry")
    def api_retry_pending_hold(
        body: HoldRetryRequest,
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            result = retry_pending(cfg.firebase_project_id, session, cfg.local_storage_dir, body.sop_uid)
            return {
                "sop_uid": result.sop_uid,
                "status": result.status,
                "stage": result.stage,
                "message": result.message,
                "error_code": result.error_code,
                "original_key": result.original_key,
                "completed": result.completed,
            }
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

    @application.get("/api/v1/admin/roles")
    def api_list_roles(
        target_uid: str | None = None,
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            caller_role = get_user_role(
                cfg.local_storage_dir, session, session.uid,
                admin_uids=cfg.admin_uids, admin_emails=cfg.admin_emails,
            )
            target_role = (
                get_user_role(
                    cfg.local_storage_dir, session, target_uid,
                    admin_uids=cfg.admin_uids, admin_emails=cfg.admin_emails,
                )
                if target_uid is not None
                else caller_role
            )
            roles = list_role_assignments(
                cfg.local_storage_dir, session,
                admin_uids=cfg.admin_uids, admin_emails=cfg.admin_emails,
            )
            return {
                "caller_uid": session.uid,
                "caller_role": caller_role,
                "target_uid": target_uid or session.uid,
                "target_role": target_role,
                "roles": roles,
                "valid_roles": sorted(VALID_ROLES),
            }
        except Exception as error:
            raise _http_from_error(error) from None

    @application.post("/api/v1/admin/roles")
    def api_change_role(body: RoleChangeRequest, session: Session = Depends(require_session)) -> dict:
        try:
            # Always resolve caller_role from trusted server storage / bootstrap config, never from request body.
            server_caller_role = get_user_role(
                cfg.local_storage_dir, session, session.uid,
                admin_uids=cfg.admin_uids, admin_emails=cfg.admin_emails,
            )
            return change_user_role(
                cfg.local_storage_dir, session,
                server_caller_role, body.target_uid, body.new_role, body.reason,
            )
        except PermissionError as error:
            raise HTTPException(status_code=403, detail=str(error)) from None
        except Exception as error:
            raise _http_from_error(error) from None

    # --- Viewer Overlays (Firestore Sync) ---

    @application.post("/api/v1/overlays/load")
    def api_load_overlays(
        body: OverlayLoadRequest,
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            return load_viewer_overlays(cfg.firebase_project_id, session, body.source_ref)
        except PermissionError as error:
            raise HTTPException(status_code=403, detail=str(error)) from None
        except Exception as error:
            raise _http_from_error(error) from None

    @application.post("/api/v1/overlays/save")
    def api_save_overlays(
        body: OverlaySaveRequest,
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            result = save_viewer_overlays(
                cfg.firebase_project_id,
                session,
                body.source_ref,
                body.drawings,
                key_image=body.key_image,
                expected_version=body.expected_version,
                operation_id=body.operation_id,
            )
            if result.get("status") == "conflict":
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": result.get("code", "stale_version"),
                        "current_version": result.get("current_version"),
                    },
                )
            return result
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

    application.include_router(build_plugins_router(cfg, require_session, _http_from_error))
    return application


app = create_app()
