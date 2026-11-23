"""Local QA entry ONLY. Run on A+B+C checkout; never use real credentials here."""

from pathlib import Path
import sys
from copy import deepcopy
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import streamlit as st
from verification.comparison_fixture import ComparisonFixture


@st.cache_resource
def fixture():
    env = ComparisonFixture(ROOT.parent / "a-r2-preview-data")
    env.__enter__()
    return env


env = fixture()
env.cloud.reviews.error = 503 if st.session_state.get("qa_save_failure") else None
if "qa_comparison_started" not in st.session_state:
    st.session_state["qa_comparison_started"] = True
    st.session_state["pacs_session"] = env.session
    st.session_state["case_owner"] = env.session.uid
    st.session_state["cmp_owner"] = ("p", env.session.uid)
    st.session_state["cmp_state"] = env.panes()
    st.session_state["pacs_screen_mode"] = "두 검사 비교"

import app
app.main()
st.caption("로컬 QA: 실제 B/C 코드 · 합성 CT/MR · 인증/Firestore 모의 · 외부 요청 차단")
with st.expander("검증 제어 · 로컬 모의 저장소 전용"):
    st.checkbox("기록 저장 503 모의", key="qa_save_failure")
    pane = st.session_state.get("cmp_state", {}).get("left")
    if pane:
        if st.button("다른 세션의 새 버전 저장 모의"):
            from comparison_state import draft
            from review_store import save_review
            remote = deepcopy(draft(pane))
            if remote["annotations"]:
                remote["annotations"][0]["label"] = "QA other writer"
            result = save_review("p", env.session, env.root, remote, pane["expected_version"], uuid4().hex)
            st.write("모의 다른 세션 저장: " + result["status"])
        if st.button("현재 합성 CT 원본 누락 모의"):
            original = next(env.root.rglob(pane["ref"]["source_id"] + ".dcm"))
            original.rename(original.with_suffix(".missing"))
            st.write("테스트 원본을 같은 폴더에 임시 격리했습니다.")
        if st.button("합성 CT 원본 복원"):
            missing = next(env.root.rglob(pane["ref"]["source_id"] + ".missing"), None)
            if missing:
                missing.rename(missing.with_suffix(".dcm"))
                st.write("테스트 원본을 복원했습니다.")
