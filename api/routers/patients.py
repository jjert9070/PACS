"""Patient, study, and series worklist endpoints."""

from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Depends

from api.config import ApiSettings
from api.deps import http_from_error
from api.schemas import PatientCreateRequest, SeriesCreateRequest, StudyCreateRequest
from src.pacs.infra.firebase_client import Session
from src.pacs.shared.patient_study_identity import PatientIdentity, StudyIdentity
from src.pacs.domains.study.patient_study_store import list_patients, list_studies, save_patient, save_study
from src.pacs.domains.dicom.series_store import Series, list_study_series, save_series


def build_router(cfg: ApiSettings, require_session: Callable[..., Session]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/patients")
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
            raise http_from_error(error) from None

    @router.post("/api/v1/patients", status_code=201)
    def api_create_patient(body: PatientCreateRequest, session: Session = Depends(require_session)) -> dict:
        try:
            patient = PatientIdentity(body.issuer, body.patient_id)
            save_patient(cfg.firebase_project_id, session, patient)
            return {"issuer": patient.issuer, "patient_id": patient.patient_id}
        except Exception as error:
            raise http_from_error(error) from None

    @router.get("/api/v1/studies")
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
            raise http_from_error(error) from None

    @router.post("/api/v1/studies", status_code=201)
    def api_create_study(body: StudyCreateRequest, session: Session = Depends(require_session)) -> dict:
        try:
            study = StudyIdentity(body.study_id, PatientIdentity(body.issuer, body.patient_id))
            save_study(cfg.firebase_project_id, session, study)
            return {"study_id": study.study_id, "issuer": study.patient.issuer, "patient_id": study.patient.patient_id}
        except Exception as error:
            raise http_from_error(error) from None

    @router.get("/api/v1/studies/{study_id}/series")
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
            raise http_from_error(error) from None

    @router.post("/api/v1/studies/{study_id}/series", status_code=201)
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
            raise http_from_error(error) from None

    return router
