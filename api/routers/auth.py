"""Health and authentication endpoints."""

from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Depends, HTTPException

from api.config import ApiSettings
from api.deps import http_from_error
from api.schemas import LoginRequest
from src.pacs.domains.audit.audit_log import get_user_role
from src.pacs.infra.firebase_client import Session, sign_in


def build_router(cfg: ApiSettings, require_session: Callable[..., Session]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/health")
    def health() -> dict:
        return {
            "status": "ok",
            "service": "pacs-api",
            "version": "0.1.0",
            "firebase_configured": bool(cfg.firebase_project_id and cfg.firebase_api_key),
            "orthanc_configured": bool(cfg.orthanc_dicomweb_url),
        }

    @router.post("/api/v1/auth/login")
    def auth_login(body: LoginRequest) -> dict:
        if not cfg.firebase_api_key:
            raise HTTPException(status_code=503, detail="Firebase API 키가 설정되지 않았습니다.")
        try:
            session = sign_in(cfg.firebase_api_key, body.email, body.password)
        except Exception as error:
            raise http_from_error(error) from None
        return {
            "uid": session.uid,
            "email": session.email,
            "id_token": session.id_token,
        }

    @router.get("/api/v1/auth/me")
    def auth_me(session: Session = Depends(require_session)) -> dict:
        role = get_user_role(
            cfg.local_storage_dir, session, session.uid,
            admin_uids=cfg.admin_uids, admin_emails=cfg.admin_emails,
        )
        return {"uid": session.uid, "email": session.email, "role": role}

    return router
