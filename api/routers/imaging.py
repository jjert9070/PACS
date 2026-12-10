"""ROI evaluation, measurements, line profile, VTK bundle, and MPR fallback endpoints."""

from __future__ import annotations

import base64
from io import BytesIO
from threading import BoundedSemaphore
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from api.config import ApiSettings
from api.deps import execute_b_algorithm, http_from_error
from api.schemas import (
    LineProfileRequest,
    MeasureEvaluateRequest,
    MprFallbackRequest,
    RoiEvaluateRequest,
    VtkBundleRequest,
)
from src.pacs.domains.dicom.dicom_input import read_dicom_frame
from src.pacs.infra.firebase_client import Session
from src.pacs.domains.imaging.line_profile import line_profile
from src.pacs.domains.imaging.measurement_tools import calibration_from_metadata, measure_annotation
from src.pacs.domains.imaging.mpr_volume import maximum_intensity_projection, oblique_slice, orthogonal_slice
from src.pacs.shared.patient_study_identity import PatientIdentity, StudyIdentity
from src.pacs.domains.imaging.processing_compat import CURRENT_VERSIONS, check_compatibility, processing_environment
from src.pacs.domains.review.review_sources import open_review_context
from src.pacs.domains.imaging.roi import COORDINATE_SYSTEM, compare_roi, validate_roi
from src.pacs.domains.imaging.vtk_handoff import (
    load_native_stack_order, load_series_volume_with_meta, load_series_vtk_bundle,
    gzip_volume_stream, slice_to_2d_fallback, vtk_volume_stream,
)


def build_router(cfg: ApiSettings, require_session: Callable[..., Session]) -> APIRouter:
    router = APIRouter()
    original_volume_slot = BoundedSemaphore(1)

    def reserve_original_volume(body: VtkBundleRequest, _session: Session = Depends(require_session)):
        if not body.original_resolution:
            yield
            return
        if not body.stream or not body.include_scalars or body.dtype != "float32" or body.allow_reduced:
            raise HTTPException(422, "원본 해상도는 축소 없이 float32 스트리밍으로 요청해야 합니다.")
        if body.threshold is not None:
            raise HTTPException(422, "원본 해상도 볼륨에서는 표면 점 생성을 지원하지 않습니다.")
        if not original_volume_slot.acquire(blocking=False):
            raise HTTPException(429, {"code": "original_volume_busy"}, headers={"Retry-After": "5"})
        try:
            yield
        finally:
            original_volume_slot.release()

    @router.post("/api/v1/roi/evaluate")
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
                result_img = execute_b_algorithm(source.image, body.algorithm_id, params)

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
            raise http_from_error(error) from None

    @router.post("/api/v1/measurements/evaluate")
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
            raise http_from_error(error) from None

    @router.post("/api/v1/measurements/line-profile")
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
            raise http_from_error(error) from None

    @router.get("/api/v1/studies/{study_id}/series/{series_uid}/stack-order")
    def api_stack_order(
        study_id: str, series_uid: str, issuer: str = Query(...), patient_id: str = Query(...),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            selected = StudyIdentity(study_id, PatientIdentity(issuer, patient_id))
            ordered = load_native_stack_order(cfg.firebase_project_id, session, cfg.local_storage_dir, selected, series_uid)
            return {"instances": [
                {key: getattr(inst.metadata, key) for key in (
                    "sop_uid", "sop_class_uid", "frame_count", "modality", "body_region",
                )} | {"original_key": inst.original_key} for inst in ordered
            ]}
        except Exception as error:
            raise http_from_error(error) from None

    @router.post(
        "/api/v1/studies/{study_id}/series/{series_uid}/vtk-bundle", response_model=None,
        dependencies=[Depends(reserve_original_volume)],
    )
    def api_vtk_bundle(
        study_id: str,
        series_uid: str,
        body: VtkBundleRequest,
        session: Session = Depends(require_session),
    ) -> dict | StreamingResponse:
        try:
            selected = StudyIdentity(study_id, PatientIdentity(body.issuer, body.patient_id))
            if body.stream:
                if not body.include_scalars or body.dtype != "float32":
                    raise ValueError("스트리밍에는 float32 스칼라가 필요합니다.")
                bundle, volume = load_series_vtk_bundle(
                    cfg.firebase_project_id, session, cfg.local_storage_dir, selected, series_uid,
                    threshold=body.threshold, include_scalars=False, return_volume=True,
                    allow_reduced=body.allow_reduced,
                    original_resolution=body.original_resolution,
                )
                preview = body.preview
                target = (preview.sop_uid, preview.frame, preview.pixel) if preview else None
                stream = vtk_volume_stream(bundle, volume, target)
                headers = {"X-Accel-Buffering": "no", "Cache-Control": "no-store"}
                if body.gzip_stream:
                    stream = gzip_volume_stream(stream)
                    headers["Content-Encoding"] = "gzip"
                return StreamingResponse(stream, media_type="application/octet-stream", headers=headers)
            return load_series_vtk_bundle(
                cfg.firebase_project_id, session, cfg.local_storage_dir,
                selected, series_uid,
                threshold=body.threshold, dtype=body.dtype, include_scalars=body.include_scalars,
                allow_reduced=body.allow_reduced,
            )
        except Exception as error:
            raise http_from_error(error) from None

    @router.post("/api/v1/studies/{study_id}/series/{series_uid}/mpr-fallback")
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
                allow_reduced=body.allow_reduced,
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
            raise http_from_error(error) from None

    return router
