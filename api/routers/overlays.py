"""2D viewer overlay load and versioned save endpoints."""

from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Depends, HTTPException

from api.config import ApiSettings
from api.deps import http_from_error
from api.schemas import OverlayLoadRequest, OverlaySaveRequest
from src.pacs.infra.firebase_client import Session
from src.pacs.domains.overlay.viewer_overlay_store import load_viewer_overlays, save_viewer_overlays


def build_router(cfg: ApiSettings, require_session: Callable[..., Session]) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/overlays/load")
    def api_load_overlays(
        body: OverlayLoadRequest,
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            return load_viewer_overlays(cfg.firebase_project_id, session, body.source_ref)
        except PermissionError as error:
            raise HTTPException(status_code=403, detail=str(error)) from None
        except Exception as error:
            raise http_from_error(error) from None

    @router.post("/api/v1/overlays/save")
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
            raise http_from_error(error) from None

    return router
