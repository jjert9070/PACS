"""Hold resolution, audit log query, and role administration endpoints."""

from __future__ import annotations

from dataclasses import asdict
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Query

from api.config import ApiSettings
from api.deps import http_from_error
from api.schemas import HoldResolveRequest, HoldRetryRequest, RoleChangeRequest
from src.pacs.domains.audit.audit_log import VALID_ROLES, change_user_role, get_user_role, list_role_assignments, query_audit_events
from src.pacs.domains.dicom.dicom_storage_flow import list_pending, retry_pending
from src.pacs.infra.firebase_client import Session
from src.pacs.domains.report.hold_resolution import list_hold_resolutions, resolve_held_dicom
from src.pacs.shared.patient_study_identity import PatientIdentity, StudyIdentity


def build_router(cfg: ApiSettings, require_session: Callable[..., Session]) -> APIRouter:
    router = APIRouter()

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

    @router.post("/api/v1/holds/resolve")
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
            raise http_from_error(error) from None

    @router.get("/api/v1/holds")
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
            raise http_from_error(error) from None

    @router.get("/api/v1/holds/pending")
    def api_list_pending_holds(
        sop_uid: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        session: Session = Depends(require_session),
    ) -> dict:
        try:
            return {"pending_holds": _serialize_pending_holds(session, sop_uid=sop_uid, limit=limit)}
        except Exception as error:
            raise http_from_error(error) from None

    @router.post("/api/v1/holds/retry")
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
            raise http_from_error(error) from None

    @router.get("/api/v1/audit/events")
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
            raise http_from_error(error) from None

    @router.get("/api/v1/admin/roles")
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
            raise http_from_error(error) from None

    @router.post("/api/v1/admin/roles")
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
            raise http_from_error(error) from None

    return router
