"""FastAPI application factory and router composition root."""

from __future__ import annotations

from typing import Callable

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.auth import verify_firebase_id_token
from api.config import ApiSettings, load_settings
from api.deps import (
    build_dicomweb_provider,
    build_session_dependency,
    execute_b_algorithm as _execute_b_algorithm,
    http_from_error as _http_from_error,
    install_rate_limiter,
)
from api.plugins_router import build_router as build_plugins_router
from api.routers import admin, auth, dicom, imaging, orthanc, overlays, patients, reports, reviews
from src.pacs.infra.dicomweb_client import DicomWebClient
from src.pacs.infra.firebase_client import Session

__all__ = ["app", "create_app", "_execute_b_algorithm", "_http_from_error"]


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
    install_rate_limiter(application)

    require_session = build_session_dependency(cfg, verifier)
    require_dicomweb = build_dicomweb_provider(cfg, dicomweb_client_factory)

    application.include_router(auth.build_router(cfg, require_session))
    application.include_router(patients.build_router(cfg, require_session))
    application.include_router(dicom.build_router(cfg, require_session))
    application.include_router(imaging.build_router(cfg, require_session))
    application.include_router(reviews.build_router(cfg, require_session))
    application.include_router(reports.build_router(cfg, require_session))
    application.include_router(overlays.build_router(cfg, require_session))
    application.include_router(admin.build_router(cfg, require_session))
    application.include_router(orthanc.build_router(cfg, require_session, require_dicomweb))
    application.include_router(build_plugins_router(cfg, require_session, _http_from_error))
    return application


app = create_app()
