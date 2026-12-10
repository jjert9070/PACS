"""Clinical review save and load endpoints."""

from __future__ import annotations

import base64
from copy import deepcopy
from dataclasses import asdict
from io import BytesIO
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException

from api.config import ApiSettings
from api.deps import execute_b_algorithm, http_from_error
from api.schemas import ReviewLoadRequest, ReviewSaveRequest
from src.pacs.domains.study.case_records import ProcessingRecord
from src.pacs.infra.firebase_client import Session
from src.pacs.domains.imaging.processing_compat import CURRENT_VERSIONS, check_compatibility, processing_environment
from src.pacs.domains.review.review_sources import open_review_context
from src.pacs.domains.review.review_store import load_review, save_review


def build_router(cfg: ApiSettings, require_session: Callable[..., Session]) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/reviews")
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
                result_img = execute_b_algorithm(source.image, alg_id, params)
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
                raise http_from_error(error) from None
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

    @router.post("/api/v1/reviews/{review_id}/load")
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

    return router
