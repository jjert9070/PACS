"""A's two-study workspace; B calculates and C validates/persists reviews."""


import streamlit as st

from annotation_ui import consume_event, get_measurement_api, measurement_text, render_canvas
from src.pacs.domains.study.comparison_state import (VIEW, change_view, dirty, make_source_ref, new_pane,
                              processing_record, same_patient, set_roi)
from src.pacs.infra.firebase_client import FirebaseRequestError
from gaussian_ui import (ALGORITHM_IDS, GAMMA, GAUSSIAN, THRESHOLD, _run,
                         check_compatibility, processing_environment)
from src.pacs.domains.imaging.image_processing import MAX_GAMMA, MAX_GAUSSIAN_RADIUS, MIN_GAMMA
from src.pacs.infra.local_storage import storage_root

LABELS = {"left": "왼쪽", "right": "오른쪽"}
TOOLS = {"선택": "select", "선": "line", "사각형": "rectangle", "ROI": "roi"}


from src.pacs.legacy_streamlit.session_helpers import register_clear_hook


def clear_comparison():
    for key in list(st.session_state):
        if isinstance(key, str) and key.startswith("cmp_"):
            del st.session_state[key]


register_clear_hook(clear_comparison)


def workspace(project_id, session):
    owner = (project_id, session.uid)
    if st.session_state.get("cmp_owner") != owner:
        clear_comparison()
        st.session_state["cmp_owner"] = owner
    return st.session_state.setdefault("cmp_state", {"left": None, "right": None})


def has_unsaved_changes():
    return any(dirty(pane) for pane in st.session_state.get("cmp_state", {}).values())


def allow_patient_change(patient, clear=True):
    panes = st.session_state.get("cmp_state", {})
    changed = any(pane and (pane["ref"]["patient_issuer"], pane["ref"]["patient_id"])
                  != (patient.issuer, patient.patient_id) for pane in panes.values())
    if not changed:
        return True
    if has_unsaved_changes() and not st.session_state.get("case_record_discard", False):
        return False
    if clear:
        clear_comparison()
    return True


def _current(project_id, session):
    actual = st.session_state.get("pacs_session")
    return (actual is not None and actual.uid == session.uid and not actual.is_expired()
            and st.session_state.get("cmp_owner") == (project_id, session.uid))


def _assign(pane_id, project_id, session):
    if not _current(project_id, session):
        return
    panes = st.session_state["cmp_state"]
    source, context = st.session_state.get("patient_ui_source"), st.session_state.get("patient_ui_context")
    try:
        if source is None:
            raise ValueError("위 선택 영역에서 검사에 연결된 원본을 먼저 여세요.")
        ref = make_source_ref(project_id, session, source, context)
        other = panes["right" if pane_id == "left" else "left"]
        if other and not same_patient(ref, other["ref"]):
            raise ValueError("같은 환자 ID와 발급 주체의 검사만 비교할 수 있습니다.")
        if other and ref["study_id"] == other["ref"]["study_id"]:
            raise ValueError("다른 검사를 선택하세요. 한 원본의 원본/결과 비교는 단일 영상 모드에 있습니다.")
        previous = panes[pane_id]
        if previous and previous["ref"] == ref and not previous.get("load_error"):
            return
        if dirty(previous) and not st.session_state.get("cmp_" + pane_id + "_discard", False):
            raise ValueError("이 창의 미저장 변경이 있습니다. 저장하거나 창 교체 폐기를 확인하세요.")
        mapping = st.session_state.get("patient_ui_mapping")
        metadata = st.session_state.get("patient_ui_geometry")
        # C's source checker verifies the registered links, file bytes and B metadata.
        try:
            from src.pacs.domains.review.review_sources import open_review_context
        except ModuleNotFoundError as error:
            if error.name != "review_sources":
                raise
        else:
            source, mapping, metadata = open_review_context(project_id, session, storage_root(), ref)
        # Remove stale widget values only after the target replacement was validated.
        for key in list(st.session_state):
            if isinstance(key, str) and key.startswith("cmp_" + pane_id + "_"):
                del st.session_state[key]
        panes[pane_id] = new_pane(source, ref, context, mapping, metadata)
        panes[pane_id]["view_revision"] = previous["view_revision"] + 1 if previous else 0
        st.session_state.pop("cmp_" + pane_id + "_assignment_error", None)
    except (ValueError, OSError, FirebaseRequestError) as error:
        from src.pacs.legacy_streamlit.session_helpers import format_ui_error
        code, message = format_ui_error(error)
        if isinstance(error, ValueError) and not getattr(error, "code", None):
            message = str(error)
        st.session_state["cmp_" + pane_id + "_assignment_error"] = (code, message)


def _view_changed(pane_id, name):
    pane = st.session_state["cmp_state"][pane_id]
    change_view(pane, **{name: st.session_state["cmp_" + pane_id + "_view_" + name]})


def _reset(pane_id):
    pane = st.session_state["cmp_state"][pane_id]
    change_view(pane, **VIEW)
    for name, value in VIEW.items():
        st.session_state["cmp_" + pane_id + "_view_" + name] = value


def _view_controls(pane_id, pane):
    prefix = "cmp_" + pane_id + "_view_"
    for name, value in pane["view"].items():
        if prefix + name not in st.session_state:
            st.session_state[prefix + name] = value
    cols = st.columns([2, 2, 2, 2])
    with cols[0]:
        st.slider("확대", 1.0, 8.0, step=0.25, key=prefix + "zoom", on_change=_view_changed, args=(pane_id, "zoom"))
        st.button("보기 초기화", key="cmp_reset", on_click=_reset, args=(pane_id,))
    with cols[1]:
        st.slider("가로 위치", 0, 100, key=prefix + "x", on_change=_view_changed, args=(pane_id, "x"))
        st.slider("세로 위치", 0, 100, key=prefix + "y", on_change=_view_changed, args=(pane_id, "y"))
    with cols[2]:
        st.selectbox("시계 방향 회전", [0, 1, 2, 3], format_func=lambda value: str(value * 90) + "°",
                     key=prefix + "turns", on_change=_view_changed, args=(pane_id, "turns"))
        flips = st.columns(2)
        for col, name, label in ((flips[0], "flip_horizontal", "좌우 반전"), (flips[1], "flip_vertical", "상하 반전")):
            with col:
                st.checkbox(label, key=prefix + name, on_change=_view_changed, args=(pane_id, name))
    with cols[3]:
        st.slider("밝기", 50, 150, key=prefix + "brightness", on_change=_view_changed, args=(pane_id, "brightness"))
        st.slider("대비", 50, 150, key=prefix + "contrast", on_change=_view_changed, args=(pane_id, "contrast"))


def _tool_changed(pane_id):
    st.session_state["cmp_state"][pane_id]["tool"] = TOOLS[st.session_state["cmp_" + pane_id + "_tool"]]


def _input_changed(pane_id, name):
    pane = st.session_state["cmp_state"][pane_id]
    pane["processing_input"][name] = st.session_state["cmp_" + pane_id + "_process_" + name]


def _processing_controls(pane_id, pane):
    prefix = "cmp_" + pane_id + "_process_"
    values = pane["processing_input"]
    for name, default in (("algorithm", GAUSSIAN), ("radius", 1.0), ("gamma", 1.0), ("threshold", 128)):
        if prefix + name not in st.session_state:
            st.session_state[prefix + name] = values.get(name, default)
    with st.expander("활성 창 처리와 ROI"):
        algorithm = st.selectbox("활성 창 처리 알고리즘", list(ALGORITHM_IDS), key=prefix + "algorithm",
                                 on_change=_input_changed, args=(pane_id, "algorithm"))
        name, lower, upper, step = {GAUSSIAN: ("radius", 0.0, MAX_GAUSSIAN_RADIUS, 0.5), GAMMA: ("gamma", MIN_GAMMA, MAX_GAMMA, 0.1),
                                    THRESHOLD: ("threshold", 0, 255, 1)}[algorithm]
        value = st.number_input({"radius": "강도 σ (원본 px)", "gamma": "감마 γ", "threshold": "임계값"}[name],
                                lower, upper, step=step, key=prefix + name,
                                on_change=_input_changed, args=(pane_id, name))
        if st.button("활성 창에 처리 적용", key="cmp_apply_processing"):
            algorithm_id = ALGORITHM_IDS[algorithm]
            request = dict(algorithm_id=algorithm_id, parameters={name: value})
            try:
                result, version = _run(pane["source"].image, request)
                environment = processing_environment(algorithm_id) if processing_environment else None
                processing_record(pane, algorithm_id, version, request["parameters"], result, environment)
            except ValueError:
                st.error("처리를 적용하지 못했습니다. 기존 적용 결과는 유지했습니다.")
            else:
                pane["presentation"] = "처리 결과"
                pane["sync_presentation"] = True
                pane["view_revision"] += 1
                st.rerun()
        if pane["roi"]:
            st.caption("원본 ROI (오른쪽·아래 제외): " + str(pane["roi"]))
            if st.button("활성 창 ROI 해제", key="cmp_clear_roi"):
                set_roi(pane, None)
                st.rerun()
            st.json(pane["roi_statistics"])
        record = pane["processing"]
        if record:
            st.caption(f"실제 적용: {record.algorithm_id} · {record.algorithm_version} · {record.parameters}")
            if check_compatibility:
                check = check_compatibility(record.algorithm_id, record.algorithm_version, record.parameters,
                                             getattr(record, "environment", None))
                st.write(f"설정 복원 {'가능' if check.can_restore_settings else '불가'} · "
                         f"재실행 {'가능' if check.can_rerun else '불가'} · 환경 {check.environment_status}")
                for reason in (*check.reasons, *check.environment_notes):
                    st.caption(reason)
            else:
                st.info("B의 처리 호환성 판단에 연결되지 않았습니다. 저장된 결과를 자동 재실행하지 않습니다.")
        st.caption("보기 초기화는 주석·ROI·실제 적용 설정을 지우지 않습니다.")


def _annotations(pane_id, pane):
    with st.expander("활성 창 주석 목록과 편집", expanded=bool(pane["annotations"])):
        if not pane["annotations"]:
            st.caption("활성 창의 영상 안에서 선 또는 사각형을 드래그하세요.")
        for item in pane["annotations"]:
            cols = st.columns([2, 6, 1])
            if cols[0].button("선택 " + ("선" if item["kind"] == "line" else "사각형"),
                              key="cmp_" + pane_id + "_select_" + item["annotation_id"]):
                pane["selected_annotation"] = item["annotation_id"]
                st.rerun()
            cols[1].write(measurement_text(item))
            if cols[2].button("삭제", key="cmp_" + pane_id + "_delete_" + item["annotation_id"]):
                pane["annotations"].remove(item)
                pane["selected_annotation"] = None
                st.rerun()
        selected = next((a for a in pane["annotations"] if a["annotation_id"] == pane["selected_annotation"]), None)
        if selected:
            key = "cmp_" + pane_id + "_label_" + selected["annotation_id"]
            if key not in st.session_state:
                st.session_state[key] = selected["label"]
            def edit_label():
                selected["label"] = st.session_state[key]
            st.text_input("선택 주석 메모", max_chars=500, key=key, on_change=edit_label)


def _active_changed():
    for pane in st.session_state["cmp_state"].values():
        if pane:
            pane["view_revision"] += 1


def render_comparison(project_id, session):
    st.markdown("""<style>
    @media (max-width: 1100px) {
      .st-key-cmp_workspace [data-testid="stHorizontalBlock"] {flex-wrap: wrap;}
      .st-key-cmp_workspace [data-testid="stColumn"] {flex: 1 1 260px; min-width: min(100%, 260px);}
    }
    .st-key-cmp_workspace button p {word-break: keep-all;}
    .st-key-cmp_workspace [data-testid="stVerticalBlock"] {gap: .5rem;}
    .st-key-cmp_workspace iframe {width: 100%; max-width: 100%;}
    </style>""", unsafe_allow_html=True)
    with st.container(key="cmp_workspace"):
        _render_comparison(project_id, session)


def _render_comparison(project_id, session):
    panes = workspace(project_id, session)
    st.markdown('<span id="pacs-viewer"></span>', unsafe_allow_html=True)
    st.subheader("두 검사 비교")
    with st.expander("검사 원본 배치와 교체", expanded=not all(panes.values())):
        st.caption("위 선택 영역에서 원본을 연 뒤 원하는 창에 배치하세요. 같은 환자의 서로 다른 검사만 비교합니다.")
        cols = st.columns(2)
        for pane_id, col in zip(LABELS, cols):
            with col:
                st.button("선택 원본을 " + LABELS[pane_id] + "에", key="cmp_assign_" + pane_id,
                          on_click=_assign, args=(pane_id, project_id, session))
                if dirty(panes[pane_id]):
                    st.checkbox(LABELS[pane_id] + " 창 교체 시 미저장 변경 폐기", key="cmp_" + pane_id + "_discard")
                if st.session_state.get("cmp_" + pane_id + "_assignment_error"):
                    code, message = st.session_state["cmp_" + pane_id + "_assignment_error"]
                    st.error(message + " · " + code)
                    st.caption("선택 원본 배치 실패 · 기존 창의 작업은 유지했습니다. 원인을 해결한 뒤 같은 버튼으로 재시도하세요.")
    selector, tools = st.columns([1, 3])
    with selector:
        active = st.radio("활성 창", list(LABELS), format_func=LABELS.get, horizontal=True, key="cmp_active", on_change=_active_changed)
    pane = panes[active]
    if pane:
        status = ("미완료 저장 요청 있음" if pane["pending"] else "미저장 변경 있음" if dirty(pane)
                  else "저장 기준과 동일" if pane["saved_revision"] else "새 검토 · 아직 저장 안 함")
        st.caption("활성 창 상태: " + status
                   + f" · 저장 버전 {pane['saved_revision']}")
        key = "cmp_" + active + "_tool"
        if key not in st.session_state:
            st.session_state[key] = next(label for label, tool in TOOLS.items() if tool == pane["tool"])
        with tools:
            st.radio("주석 도구", list(TOOLS), key=key, horizontal=True, on_change=_tool_changed, args=(active,))
        _view_controls(active, pane)
        from review_ui import render_save_status
        render_save_status(active, pane, project_id, session)
    elif not any(panes.values()):
        st.info("아직 비교할 검사를 선택하지 않았습니다. 조회 결과 0건을 뜻하지 않습니다.")
    for pane_id, col in zip(LABELS, st.columns(2)):
        with col:
            current = panes[pane_id]
            st.markdown("#### " + LABELS[pane_id] + (" · 활성" if pane_id == active else ""))
            if current is None:
                st.info("검사 원본을 배치하세요.")
                continue
            ref, context = current["ref"], current["context"]
            st.write(f"환자 {ref['patient_id']} · {ref['patient_issuer']}")
            st.caption(f"촬영일 {context.get('acquired_on') or '미상'} · {context.get('modality') or '미상'} · "
                       f"{ref['width']} × {ref['height']} · 프레임 1/1")
            st.caption(f"검사 …{ref['study_id'][-16:]} · 시리즈 …{ref['series_id'][-12:]}")
            if current["load_error"]:
                st.error("저장본 재열기 실패 · " + current["load_error"])
                st.caption("이 창을 정상 저장 영상으로 표시하지 않습니다. 저장본 다시 열기를 재시도하세요.")
                continue
            key = "cmp_" + pane_id + "_presentation"
            if key not in st.session_state or current.pop("sync_presentation", False):
                st.session_state[key] = current["presentation"]
            def presentation_changed(pane_id=pane_id, key=key):
                target = st.session_state["cmp_state"][pane_id]
                target["presentation"] = st.session_state[key]
                target["view_revision"] += 1
            st.radio(LABELS[pane_id] + " 표시", ["원본", "처리 결과"], key=key, horizontal=True,
                     on_change=presentation_changed)
            event = render_canvas(pane_id, current, pane_id == active)
            if pane_id == active:
                try:
                    if consume_event(pane_id, current, event, get_measurement_api()):
                        st.rerun()
                except ValueError as error:
                    st.warning(str(error))
            with st.expander(LABELS[pane_id] + " 원본과 처리 상세"):
                st.json(ref)
                st.caption("보기 설정: " + str(current["view"]))
                if current["processing"]:
                    st.json({"algorithm": current["processing"].algorithm_id,
                             "version": current["processing"].algorithm_version,
                             "parameters": current["processing"].parameters,
                             "environment": getattr(current["processing"], "environment", None)})
    if pane:
        if get_measurement_api() is None:
            st.info("B 측정 모듈에 연결되지 않았습니다. 보기와 ROI는 사용 가능하며 측정 성공값을 만들지 않습니다.")
        _annotations(active, pane)
        _processing_controls(active, pane)
        from review_ui import render_review_history
        render_review_history(active, pane, project_id, session)
