"""Shared FastAPI dependencies, error translation, middleware, and algorithm dispatch."""

from __future__ import annotations

from collections import OrderedDict, deque
import os
import threading
import time
from typing import Callable

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from api.config import ApiSettings
from src.pacs.domains.dicom.dicom_input import DicomReadError
from src.pacs.domains.dicom.dicom_instance_store import DicomInputError, DicomInstanceConflict
from src.pacs.domains.dicom.dicom_storage_flow import DicomOpenError
from src.pacs.infra.dicomweb_client import DicomWebClient, DicomWebError
from src.pacs.infra.firebase_client import FirebaseRequestError, Session
from src.pacs.domains.imaging.image_processing import (
    GAMMA_ALGORITHM_ID,
    GAUSSIAN_ALGORITHM_ID,
    THRESHOLD_ALGORITHM_ID,
    gamma_correction,
    gaussian_blur,
    threshold_segmentation,
)
from src.pacs.infra.local_storage import LocalStorageError
from src.pacs.domains.imaging.measurement_tools import MeasurementInputError
from src.pacs.shared.patient_study_identity import StudyPatientConflict
from src.pacs.domains.review.review_sources import ReviewSourceError


def execute_b_algorithm(image, algorithm_id: str, parameters: dict):
    if algorithm_id == GAUSSIAN_ALGORITHM_ID:
        return gaussian_blur(image, radius=parameters["radius"])
    if algorithm_id == GAMMA_ALGORITHM_ID:
        return gamma_correction(image, gamma=parameters["gamma"])
    if algorithm_id == THRESHOLD_ALGORITHM_ID:
        return threshold_segmentation(image, threshold=parameters["threshold"])
    raise ValueError(f"지원하지 않는 알고리즘입니다: {algorithm_id!r}")


def http_from_error(error: Exception) -> HTTPException:
    if isinstance(error, HTTPException):
        return error
    if isinstance(error, FirebaseRequestError):
        if error.status == 429 or error.reason == "RESOURCE_EXHAUSTED":
            return HTTPException(status_code=429, detail={
                "code": "firestore_quota_exceeded",
                "message": "Firestore 사용 한도를 초과했습니다. 잠시 후 다시 시도하세요.",
            })
        if (error.status or 0) >= 500 or error.reason == "network":
            return HTTPException(status_code=503, detail={
                "code": "firestore_unavailable",
                "message": "Firestore에 연결할 수 없습니다. 잠시 후 다시 시도하세요.",
            })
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


def build_session_dependency(
    cfg: ApiSettings,
    verifier: Callable[[str, str], Session],
) -> Callable[..., Session]:
    def require_session(authorization: str | None = Header(default=None)) -> Session:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Bearer 인증 토큰이 필요합니다.")
        token = authorization[len("Bearer "):].strip()
        if not token:
            raise HTTPException(status_code=401, detail="Bearer 인증 토큰이 비어 있습니다.")
        try:
            return verifier(cfg.firebase_api_key, token)
        except Exception as error:
            raise http_from_error(error) from None

    return require_session


def build_dicomweb_provider(
    cfg: ApiSettings,
    factory: Callable[[ApiSettings], DicomWebClient] | None,
) -> Callable[[], DicomWebClient]:
    def require_dicomweb() -> DicomWebClient:
        if factory is not None:
            return factory(cfg)
        if not cfg.orthanc_dicomweb_url:
            raise HTTPException(
                status_code=503,
                detail="Orthanc DICOMweb 서버(PACS_ORTHANC_DICOMWEB_URL)가 설정되지 않았습니다.",
            )
        return DicomWebClient(
            cfg.orthanc_dicomweb_url,
            username=cfg.orthanc_username or None,
            password=cfg.orthanc_password or None,
        )

    return require_dicomweb


def install_rate_limiter(application: FastAPI) -> None:
    rate_write_limit = max(0, int(os.environ.get("PACS_RATE_LIMIT_WRITE_PER_MIN", "120")))
    rate_read_limit = max(0, int(os.environ.get("PACS_RATE_LIMIT_READ_PER_MIN", "2400")))
    rate_buckets: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
    rate_lock = threading.Lock()
    rate_window_sec = 60.0
    rate_max_keys = 2048

    @application.middleware("http")
    async def rate_limit_middleware(request: Request, call_next):
        if request.method == "OPTIONS" or request.url.path == "/api/v1/health":
            return await call_next(request)
        read_only_post_paths = {"/api/v1/overlays/load"}
        bucket_kind = (
            "read"
            if request.method in ("GET", "HEAD") or request.url.path in read_only_post_paths
            else "write"
        )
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
