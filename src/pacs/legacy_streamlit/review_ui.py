"""Review save/load presentation using C's API; no substitute production backend."""

import streamlit as st

from src.pacs.domains.study.comparison_state import accept_load, accept_save, dirty, freeze_request
from src.pacs.infra.firebase_client import FirebaseRequestError
from src.pacs.infra.local_storage import storage_root

MESSAGES = {
    "permission_denied": "접근 권한이 거절됐습니다. 프로젝트와 C의 보안 규칙을 확인하세요.",
    "session_expired": "로그인이 만료됐습니다.",
    "original_unavailable": "등록된 원본이 없거나 원본 해시를 확인할 수 없습니다.",
    "result_unavailable": "저장된 처리 결과 파일을 확인할 수 없습니다.",
    "source_mismatch": "현재 환자·검사·영상 참조와 저장 기록이 다릅니다.",
    "not_found": "이 원본의 저장 기록을 찾을 수 없습니다.",
    "remote_failure": "기록 저장소 요청에 실패했습니다.",
    "local_storage_failure": "원본 또는 결과 파일 저장소에 접근하지 못했습니다.",
    "invalid_input": "검토 ID와 원본 참조 및 초안 형식을 확인하세요.",
    "stale_version": "다른 저장이 먼저 반영됐습니다. 초안과 기준 버전을 유지했습니다.",
    "operation_payload_mismatch": "같은 작업 ID의 다른 내용이 확인됐습니다. 자동 덮어쓰기를 하지 않았습니다.",
    "unsupported_frame": "현재는 단일 프레임만 지원합니다.",
}


def get_review_api():
    try:
        import src.pacs.domains.review.review_store as review_store
        return review_store
    except ModuleNotFoundError as error:
        if error.name != "review_store":
            raise
        return None


def _message(result):
    code = result.get("code", "remote_failure")
    if code == "session_expired":
        from src.pacs.legacy_streamlit.session_helpers import clear_session
        clear_session()
        st.rerun()
    return MESSAGES.get(code, "요청을 완료하지 못했습니다.") + " · " + code


def submit(pane, api, project_id, session, retry=False):
    request = pane["pending"] if retry else freeze_request(pane)
    if request is None:
        raise ValueError("재시도할 고정 요청이 없습니다.")
    result = api.save_review(project_id, session, storage_root(), request["draft"],
                             request["expected_version"], request["operation_id"])
    accept_save(pane, result, request)
    return result


def render_save_status(pane_id, pane, project_id, session):
    api = get_review_api()
    cols = st.columns([1, 1, 4])
    if cols[0].button("활성 창 저장", key="cmp_save", disabled=api is None or pane["pending"] is not None):
        submit(pane, api, project_id, session)
        st.rerun()
    if cols[1].button("원래 요청 재시도", key="cmp_retry", disabled=api is None or pane["pending"] is None):
        submit(pane, api, project_id, session, retry=True)
        st.rerun()
    if api is None:
        cols[2].info("C 검토 저장 API에 연결되지 않았습니다. 현재 작업은 세션 초안입니다.")
    result = pane["save_result"]
    if result:
        if result["status"] in {"saved", "reused"}:
            st.success(f"기록 저장 확인 · 버전 {result['snapshot']['revision']}")
            if dirty(pane):
                st.info("고정했던 요청의 저장을 확인했습니다. 그 이후 편집한 현재 초안은 아직 미저장입니다.")
        elif result["status"] == "conflict":
            st.warning(_message(result))
        else:
            st.error(_message(result))
        if result["file_saved"]:
            st.caption("결과 파일 보관 확인" + (" · 기록 저장 확인" if result["status"] in {"saved", "reused"}
                                                  else " · 기록 저장은 미완료입니다."))
        elif result["status"] not in {"saved", "reused"}:
            st.caption("결과 파일 보관 미확인 · 기록 저장 미완료")
        if result["status"] not in {"saved", "reused"}:
            st.caption("실패 단계: " + result["stage"])
    if pane["pending"]:
        st.caption("재시도는 최초 요청과 같은 작업 ID를 사용합니다. 이후 편집 내용은 별도 저장해야 합니다.")


def _load(pane, api, project_id, session, review_id, revision=None, compare=False):
    result = api.load_review(project_id, session, storage_root(), pane["ref"], review_id, revision)
    if compare:
        pane["latest"] = result
    else:
        accept_load(pane, result)
        if result["status"] == "ok":
            # Widget keys may have been removed while this pane was inactive.
            for key in list(st.session_state):
                if isinstance(key, str) and key.startswith("cmp_") and "_label_" in key:
                    del st.session_state[key]
    return result


def render_review_history(pane_id, pane, project_id, session):
    api = get_review_api()
    if api is None:
        st.info("검토 기록 서비스에 연결할 수 없습니다. 현재 초안은 유지됩니다.")
        return
    with st.expander("활성 창 저장본·버전과 재시작 복구"):
        st.caption("검토 ID를 보관하면 앱을 다시 시작한 뒤 같은 원본을 선택하고 저장본을 열 수 있습니다.")
        st.code(pane["review_id"], language=None)
        if pane["pending"]:
            st.caption("고정 요청 작업 ID (재시작 후 재시도용)")
            st.code(pane["pending"]["operation_id"], language=None)
        key = "cmp_" + pane_id + "_history_id"
        if key not in st.session_state:
            st.session_state[key] = pane.get("history_id", pane["review_id"])
        def remember_id():
            pane["history_id"] = st.session_state[key]
            pane["versions"] = None
            pane["latest"] = None
        review_id = st.text_input("다시 열 검토 ID", key=key, on_change=remember_id).strip()
        if pane["load_error"]:
            st.error(_message({"code": pane["load_error"]}))
        discard = st.checkbox("저장본을 적용할 때 현재 초안과 보류 요청 폐기", key="cmp_" + pane_id + "_load_discard")
        cols = st.columns(3)
        if cols[0].button("저장본 다시 열기", key="cmp_load", disabled=api is None):
            if dirty(pane) and not discard:
                st.warning("미저장 변경이 있습니다. 저장하거나 폐기를 확인한 뒤 다시 여세요.")
            else:
                result = _load(pane, api, project_id, session, review_id)
                if result["status"] != "ok":
                    _message(result)  # Session expiry must clear both panes first.
                st.rerun()  # Hide a failed pane immediately, including in this action.
        if cols[1].button("최신 저장값 비교", key="cmp_compare_latest", disabled=api is None):
            _load(pane, api, project_id, session, review_id, compare=True)
        if cols[2].button("버전 조회 / 재시도", key="cmp_versions", disabled=api is None):
            pane["versions"] = api.list_review_versions(project_id, session, pane["ref"], review_id)
        latest = pane["latest"]
        if latest:
            if latest["status"] != "ok":
                st.error(_message(latest))
            else:
                saved = latest["snapshot"]
                st.write(f"현재 초안: 주석 {len(pane['annotations'])}개 / 최신 저장값: 버전 {saved['revision']}, "
                         f"주석 {len(saved['annotations'])}개")
                st.caption("최신 저장값을 확인해도 현재 초안과 기준 버전은 바꾸지 않습니다.")
                st.json({"latest_annotations": saved["annotations"], "latest_roi": saved["roi"],
                         "latest_processing": saved["processing"]}, expanded=False)
                if saved["review_id"] == pane["review_id"]:
                    confirm = st.checkbox("최신 버전을 기준으로 현재 초안 전체를 새 버전으로 저장", key="cmp_rebase_confirm")
                    if st.button("현재 초안을 새 작업으로 저장", key="cmp_rebase_save", disabled=not confirm):
                        pane["expected_version"] = saved["version_token"]
                        pane["saved_revision"] = saved["revision"]
                        pane["pending"] = None
                        submit(pane, api, project_id, session)
                        st.rerun()
        versions = pane["versions"]
        if versions:
            if versions["status"] != "ok":
                st.error(_message(versions))
            elif not versions["versions"]:
                st.info("조회된 저장 버전이 없습니다.")
            else:
                for saved in versions["versions"]:
                    revision = saved["revision"]
                    if st.button(f"버전 {revision} 열기 · {saved['saved_at']}", key=f"cmp_version_{pane_id}_{revision}"):
                        if dirty(pane) and not discard:
                            st.warning("미저장 변경 폐기를 확인한 뒤 버전을 여세요.")
                        else:
                            result = _load(pane, api, project_id, session, review_id, revision)
                            if result["status"] != "ok":
                                _message(result)
                            st.rerun()
                if versions["next_page_token"] and st.button("저장 버전 다음 페이지", key="cmp_next_version"):
                    following = api.list_review_versions(project_id, session, pane["ref"], review_id,
                                                          versions["next_page_token"])
                    if following["status"] == "ok":
                        following["versions"] = versions["versions"] + following["versions"]
                    pane["versions"] = following
                    st.rerun()
        retry_key = "cmp_" + pane_id + "_restart_operation"
        operation = st.text_input("재시작 전에 보관한 작업 ID", key=retry_key).strip()
        if st.button("디스크의 원래 작업 재시도", key="cmp_restart_retry", disabled=api is None or not operation):
            try:
                from src.pacs.domains.review.review_pending import get_pending_review
                pending = get_pending_review(storage_root(), project_id, session, operation)
                if pending.snapshot["source_ref"] != pane["ref"]:
                    raise ValueError("현재 선택 원본과 복구할 작업의 원본이 다릅니다.")
                outcome = api.retry_review(storage_root(), project_id, session, operation)
            except (ValueError, OSError, FirebaseRequestError):
                st.error("원래 작업을 복구하지 못했습니다. 작업 ID, 현재 원본과 저장소 접근을 확인하세요.")
            else:
                if outcome.status in {"saved", "reused"} and outcome.snapshot is not None:
                    st.success("디스크의 원래 작업 저장을 확인했습니다. 해당 검토 ID로 저장본을 다시 여세요.")
                    st.code(outcome.snapshot["review_id"], language=None)
                else:
                    st.warning("원래 작업을 완료하지 못했습니다. 현재 초안은 유지했습니다. · " + outcome.code)
