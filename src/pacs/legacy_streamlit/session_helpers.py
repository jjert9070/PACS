"""Shared Streamlit session cleanup and error formatting helpers.

Breaks circular dependencies among `app`, `patient_study_ui`, `case_records_ui`,
and `comparison_ui`.
"""

import logging
from typing import Callable

import streamlit as st

from src.pacs.infra.firebase_client import FirebaseRequestError

log = logging.getLogger(__name__)

ERRORS = {
    "permission_denied": "접근 권한이 거절됐습니다 (403).",
    "session_expired": "로그인이 만료됐습니다. 다시 로그인하세요.",
    "not_found": "등록 정보를 찾을 수 없습니다 (404).",
    "original_unavailable": "원본 파일을 읽거나 해시를 확인하지 못했습니다.",
    "link_mismatch": "선택한 환자·검사와 원본 연결이 일치하지 않습니다.",
    "conflict": "기존 식별 정보와 충돌해 보류했습니다.",
    "identity_conflict": "기존 식별 정보와 충돌해 보류했습니다.",
    "invalid_input": "입력과 식별 근거를 확인하세요.",
    "local_storage_failure": "개발용 원본 저장소에 접근하지 못했습니다.",
    "unsupported": "현재 지원하지 않는 영상 형식입니다.",
    "corrupt": "손상된 영상 파일입니다.",
    "missing_tag": "필수 DICOM 정보가 없습니다.",
    "invalid_value": "DICOM 정보가 올바르지 않습니다.",
}

_CLEAR_HOOKS: list[Callable[[], None]] = []


def register_clear_hook(hook: Callable[[], None]) -> None:
    if hook not in _CLEAR_HOOKS:
        _CLEAR_HOOKS.append(hook)


def clear_session() -> None:
    st.session_state.pop("pacs_session", None)
    for hook in list(_CLEAR_HOOKS):
        hook()


def end_session() -> None:
    clear_session()
    st.rerun()


def format_ui_error(error: Exception) -> tuple[str, str]:
    code = getattr(error, "code", "")
    if isinstance(error, FirebaseRequestError):
        code = {
            None: "request_failed",
            401: "session_expired",
            403: "permission_denied",
            404: "not_found",
        }.get(error.status, "request_failed")
    elif "Conflict" in type(error).__name__:
        code = "conflict"
    elif isinstance(error, FileNotFoundError) or type(error).__name__ == "LocalStorageError":
        code = "original_unavailable"
    elif isinstance(error, ValueError) and not code:
        code = "invalid_input"
    if code == "session_expired":
        end_session()
    log.warning("patient_study_request_failed code=%s type=%s", code or "request_failed", type(error).__name__)
    return code or "request_failed", ERRORS.get(code, "조회 또는 저장 요청에 실패했습니다. 다시 시도하세요.")
