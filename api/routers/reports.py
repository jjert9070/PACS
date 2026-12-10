"""Diagnostic report save, list, load, and PDF export endpoints."""

from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Response

from api.config import ApiSettings
from api.schemas import ReportListRequest, ReportLoadRequest, ReportSaveRequest
from src.pacs.infra.firebase_client import Session
from src.pacs.domains.report.report_store import export_report_pdf, list_reports, load_report, save_report


def build_router(cfg: ApiSettings, require_session: Callable[..., Session]) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/reports")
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

    @router.post("/api/v1/reports/list")
    def api_list_reports(body: ReportListRequest, session: Session = Depends(require_session)) -> dict:
        result = list_reports(cfg.firebase_project_id, session, body.source_ref, page_token=body.page_token)
        if result["status"] != "ok":
            status = {"session_expired": 401, "permission_denied": 403, "source_mismatch": 403}.get(result["code"], 422)
            raise HTTPException(status_code=status, detail=result)
        return result

    @router.post("/api/v1/reports/{report_id}/load")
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

    @router.post("/api/v1/reports/{report_id}/pdf")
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

    return router
