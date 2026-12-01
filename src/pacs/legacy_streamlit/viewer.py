"""PNG/JPEG viewer UI and a small, explicit processing integration point."""

from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw
import streamlit as st

from src.pacs.legacy_streamlit.session_helpers import register_clear_hook
from src.pacs.shared.viewer_core import (
    CLOCKWISE_ROTATION as CLOCKWISE_ROTATION,
    MAX_FILE_BYTES as MAX_FILE_BYTES,
    MAX_PIXELS as MAX_PIXELS,
    ProcessingPending as ProcessingPending,
    TONE_DEFAULT as TONE_DEFAULT,
    TONE_MAX as TONE_MAX,
    TONE_MIN as TONE_MIN,
    VIEW_DEFAULTS as VIEW_DEFAULTS,
    ViewTransform as ViewTransform,
    ViewerInputError as ViewerInputError,
    ViewerSource as ViewerSource,
    adjust_display_tone as adjust_display_tone,
    load_image as _load_image_core,
    sample_image_bytes as sample_image_bytes,
    viewport_box as viewport_box,
)


def load_image(name: str, data: bytes) -> ViewerSource:
    return _load_image_core(name, data, max_file_bytes=MAX_FILE_BYTES, max_pixels=MAX_PIXELS)


def load_viewer_source(name: str, data: bytes) -> ViewerSource:
    """Display entry point; the PNG/JPEG storage validator stays format-specific."""
    if Path(name).suffix.lower() != ".dcm":
        return load_image(name, data)
    try:
        from src.pacs.domains.dicom.dicom_input import load_dicom_source
    except ModuleNotFoundError as error:
        if error.name not in {"dicom_input", "pydicom"}:
            raise
        raise ViewerInputError("DICOM 표시 기능에 연결할 수 없습니다. 서비스 연결 상태를 확인하세요.") from None
    return load_dicom_source(name, data)


def reset_view() -> None:
    st.session_state.update(VIEW_DEFAULTS)


def rotate_view() -> None:
    st.session_state.viewer_turns = (st.session_state.viewer_turns + 1) % 4


def clear_viewer() -> None:
    """Drop image and uploader state on logout or session expiry."""
    for key in list(st.session_state):
        if isinstance(key, str) and key.startswith("viewer_"):
            del st.session_state[key]


register_clear_hook(clear_viewer)


def render_viewer(
    processor: Callable[[Image.Image], Image.Image] | None = None,
    *,
    stored_source: ViewerSource | None = None,
    stored_result: Image.Image | None = None,
    stored_result_source_id: str | None = None,
    processing_controls: Callable[[ViewerSource], None] | None = None,
    roi_controls: Callable[[ViewerSource], tuple[int, int, int, int] | None] | None = None,
    roi_summary: Callable | None = None,
    processing_record=None,
    stored_processing=None,
    selected_source: ViewerSource | None = None,
    selected_context: dict | None = None,
    allow_source_change: Callable[[], bool] | None = None,
) -> ViewerSource | None:
    """Processor receives a COPY of the RGB source and must return the same size.

    This view does not write storage; the app submits its displayed record explicitly.
    The callback is run against the current image on each Streamlit rerun.
    """
    st.session_state.pop("viewer_displayed_processing", None)
    st.session_state.pop("viewer_displayed_result", None)
    st.session_state.pop("viewer_processing_contract_error", None)
    st.subheader("PACS 뷰어", anchor="pacs-viewer")
    st.caption("교육용 영상 검토 · 원본을 보존하고 같은 위치의 처리 결과를 비교합니다.")
    context_slot = st.container()
    selection, canvas, details = st.columns([1.15, 3.3, 1.15], gap="medium")
    with selection:
        st.markdown("#### 영상 선택")
        st.caption("PNG · JPEG · DICOM / 20 MB · 2,000만 픽셀 이하")
        mode = st.radio("영상 가져오기", ["파일 가져오기", "합성 예시", "로컬 저장 영상", "검사 선택 영상"], key="viewer_mode")
    source = None
    input_failed = False
    try:
        if mode == "합성 예시":
            source = load_image("synthetic-sample.png", sample_image_bytes())
            with selection:
                st.caption("명암과 사각형으로 만든 합성 예시입니다. 의료영상이 아닙니다.")
        elif mode in {"로컬 저장 영상", "검사 선택 영상"}:
            candidate = selected_source if mode == "검사 선택 영상" else stored_source
            if candidate is not None:
                source = load_viewer_source(candidate.name, candidate.original_bytes)
                if source.source_id != candidate.source_id:
                    raise ViewerInputError("저장 원본의 참조와 파일 해시가 일치하지 않습니다.")
                if mode == "검사 선택 영상" and (selected_context is None or selected_context.get("source_id") != source.source_id):
                    raise ViewerInputError("현재 검사 선택 정보와 영상의 원본 참조가 일치하지 않습니다. 목록에서 다시 여세요.")
            with selection:
                st.caption("위 환자·검사 목록에서 영상을 열어 주세요." if mode == "검사 선택 영상" else
                           "아래 개발용 로컬 원본 저장과 재열기 영역에서 저장한 원본을 선택하세요.")
        else:
            with selection:
                uploaded = st.file_uploader("PNG/JPEG/DICOM 영상 열기", type=["png", "jpg", "jpeg", "dcm"],
                                            max_upload_size=20, key="viewer_upload")
                st.caption("공개 또는 합성 영상을 사용하세요.")
                st.caption("DICOM: 비압축 Little Endian, JPEG 2000과 RLE Lossless의 단일 프레임 흑백 영상을 지원합니다. 다른 압축 형식과 다중 프레임, 컬러는 지원하지 않습니다.")
            if uploaded is not None:
                source = load_viewer_source(uploaded.name, uploaded.getvalue())
    except ViewerInputError as error:
        source = None
        input_failed = True
        with canvas:
            st.error(str(error))

    identity = source.source_id if source else None
    previous = st.session_state.get("viewer_active_source")
    if (identity != st.session_state.get("viewer_identity") and previous is not None
            and not input_failed and allow_source_change is not None and not allow_source_change()):
        source = previous
        identity = source.source_id
        mode = st.session_state.get("viewer_active_mode", mode)
        with canvas:
            st.warning("저장하지 않은 변경이 있습니다. 케이스 내용을 저장하거나 C의 폐기 확인을 선택한 뒤 영상을 전환하세요.")
    st.session_state["viewer_active_source"] = source
    st.session_state["viewer_active_mode"] = mode
    if st.session_state.get("viewer_identity") != identity:
        reset_view()
        for key in list(st.session_state):
            if isinstance(key, str) and key.startswith(("viewer_processing_", "viewer_roi_")):
                del st.session_state[key]
        st.session_state.pop("viewer_current_processing", None)
        processing_record = None
        st.session_state["viewer_identity"] = identity
    if source is None:
        with canvas:
            st.info("영상을 선택하면 원본을 표시합니다. 파일 없이 확인하려면 합성 예시를 선택하세요.")
        with details:
            st.markdown("#### 영상 정보")
            st.caption("선택된 영상이 없습니다.")
        return None

    with context_slot:
        if mode == "검사 선택 영상" and selected_context is not None:
            st.markdown("#### 현재 선택한 환자와 검사")
            st.text(f"환자 {selected_context['patient_id']} / 발급 주체 {selected_context['issuer']}")
            st.caption(f"촬영일 {selected_context['acquired_on']} · 영상 종류 {selected_context['modality']} · 프레임 1/{selected_context['frame_count']}")
            with st.expander("선택 검사와 영상의 전체 식별 정보"):
                st.text(f"검사 {selected_context['study_id']} / 촬영일 {selected_context['acquired_on']}")
                st.caption(f"시리즈 {selected_context['series_id']} / 영상 종류 {selected_context['modality']}")
                st.caption(f"영상 {selected_context['object_id']} / 프레임 1/{selected_context['frame_count']} · 내부 프레임 번호 0")
            st.caption("좌표: 표시 RGB 원본의 좌상단 원점, 정수 픽셀, ROI 오른쪽·아래 끝 제외. 실제 길이 측정 미지원.")
        if source.file_format == "DICOM":
            st.caption("DICOM 처리와 ROI 통계는 표시 변환으로 만든 0~255 표시값 기준입니다. "
                       "CT HU 등 원본 저장값이나 물리 단위가 아니며, 원본 DICOM 바이트는 보존합니다.")

    from case_processing import validate_processing, show_processing

    record = processing_record
    saved = record is None and mode == "로컬 저장 영상"
    if saved:
        record = stored_processing
    if record is not None:
        try:
            record = validate_processing(source, record)
        except ValueError as error:
            message = str(error)
            st.session_state["viewer_processing_contract_error"] = message
            with canvas:
                st.error(message)
            record = None
            stored_result = None
    width, height = source.image.size
    if processing_controls is not None:
        with selection:
            processing_controls(source)
    roi_bounds = None
    if roi_controls is not None:
        with selection:
            roi_bounds = roi_controls(source)
    with details:
        st.markdown("#### 영상 정보")
        with st.expander("파일 이름과 원본 해시"):
            st.text(source.name)
            st.code(source.source_id, language=None)
        st.caption(f"{source.file_format} · {width} × {height} px")
        st.caption(f"파일 크기: {source.byte_count:,} bytes")
        st.caption(f"영상 ID: {source.source_id[:12]}")
        st.divider()
        st.markdown("#### 표시 상태")
        st.success("영상 표시 준비 완료")
        st.caption("파일 저장 여부는 아래 저장 영역에서 확인하세요.")
        st.caption("픽셀 단위 표시 · 실제 길이 측정 미지원")
    with canvas:
        st.button("보기 초기화", key="viewer_reset", on_click=reset_view)
        controls = st.columns(3)
    with controls[0]:
        zoom = st.slider("확대 배율", 1.0, 4.0, value=None, step=0.25, key="viewer_zoom", format="%.2fx")
    with controls[1]:
        x = st.slider("가로 위치", 0, 100, value=None, key="viewer_x", disabled=zoom == 1)
    with controls[2]:
        y = st.slider("세로 위치", 0, 100, value=None, key="viewer_y", disabled=zoom == 1)
    box = viewport_box(source.image.size, zoom, x, y)
    with canvas:
        rotate, horizontal, vertical = st.columns(3)
        with rotate:
            st.button("시계 방향 90° 회전", key="viewer_rotate", on_click=rotate_view)
        with horizontal:
            flip_horizontal = st.toggle("좌우 반전", key="viewer_flip_horizontal")
        with vertical:
            flip_vertical = st.toggle("상하 반전", key="viewer_flip_vertical")
        turns = st.session_state.viewer_turns
        transform = ViewTransform(box, turns, flip_horizontal, flip_vertical)
        st.caption(f"표시 밝기·대비 · 기본 {TONE_DEFAULT}% · 범위 {TONE_MIN}~{TONE_MAX}%")
        brightness_column, contrast_column = st.columns(2)
        with brightness_column:
            brightness = st.slider("표시 밝기", TONE_MIN, TONE_MAX, value=None, step=5,
                                   key="viewer_brightness", format="%d%%")
        with contrast_column:
            contrast = st.slider("표시 대비", TONE_MIN, TONE_MAX, value=None, step=5,
                                 key="viewer_contrast", format="%d%%")
        st.caption(f"원본 표시 영역: x=[{box[0]}, {box[2]}), y=[{box[1]}, {box[3]}) px")
        horizontal_status = "켜짐" if flip_horizontal else "꺼짐"
        vertical_status = "켜짐" if flip_vertical else "꺼짐"
        st.caption(f"두 창 공통 보기 · 회전 {turns * 90}° · 좌우 반전 {horizontal_status} · 상하 반전 {vertical_status}")
        original, processed = st.columns(2)
    active_bounds = roi_bounds if roi_controls is not None else (record.roi if record else None)
    if active_bounds is not None:
        from src.pacs.domains.imaging.roi import validate_roi
        try:
            active_bounds = validate_roi(active_bounds, source.image.size)
        except (TypeError, ValueError) as error:
            with canvas:
                st.error(str(error))
            active_bounds = None
            roi_bounds = None
    # Limit only the display raster, never the processor's original-size input.
    def display(image: Image.Image) -> None:
        bounds = active_bounds
        marked = image
        if bounds is not None:
            # PIL endpoints are inclusive; stored and active ROI ends are exclusive.
            left, top, right, bottom = bounds
            marked = image.copy()
            ImageDraw.Draw(marked).rectangle(
                (left, top, right - 1, bottom - 1), outline=(255, 210, 0), width=1,
            )
        preview = transform.apply(marked)
        preview.thumbnail((900, 900))
        st.image(adjust_display_tone(preview, brightness, contrast), width="stretch")

    displayed_result = None
    with original:
        st.markdown("**원본 영상**")
        display(source.image)
    with processed:
        st.markdown("**처리 결과**")
        # Reserve the image slot first: processor captions/notices then render
        # below the result, so both images start at the same height.
        image_slot = st.container()
        if st.session_state.get("viewer_processing_contract_error"):
            st.info("현재 원본과 일치하는 처리 결과가 없습니다.")
        elif record is not None and (processor is None or processing_record is not None):
            with image_slot:
                display(record.result)
            displayed_result = record.result
            show_processing(record, saved=saved)
            st.session_state["viewer_displayed_processing"] = record
        elif processor is None:
            if (mode == "로컬 저장 영상" and stored_result is not None
                    and stored_result_source_id == source.source_id
                    and stored_result.size == source.image.size):
                with image_slot:
                    display(stored_result)
                displayed_result = stored_result
                st.caption("이 케이스에 저장된 처리 결과입니다.")
            else:
                st.info("처리 결과가 없습니다. 영상처리 기능을 연결하면 같은 영상의 결과를 여기에 표시합니다.")
        else:
            try:
                result = processor(source.image.copy())
                applied = st.session_state.get("viewer_processing_applied")
                if applied is not None and applied.get("source_id") != source.source_id:
                    raise ValueError("처리 결과가 현재 원본을 참조하지 않습니다.")
                if not isinstance(result, Image.Image) or result.size != source.image.size:
                    raise ValueError("처리 결과는 원본과 같은 크기의 PIL 이미지여야 합니다.")
                with image_slot:
                    display(result)
                displayed_result = result
            except ProcessingPending as pending:
                if record is not None:
                    with image_slot:
                        display(record.result)
                    displayed_result = record.result
                    show_processing(record, saved=saved)
                    st.session_state["viewer_displayed_processing"] = record
                elif (mode == "로컬 저장 영상" and stored_result is not None
                      and stored_result_source_id == source.source_id
                      and stored_result.size == source.image.size):
                    with image_slot:
                        display(stored_result)
                    displayed_result = stored_result
                    st.caption("이 케이스에 저장된 처리 결과입니다. 새로 적용한 처리 결과와 구분하세요.")
                st.info(str(pending))
            except Exception:
                message = "영상 처리에 실패했습니다. 원본은 유지됩니다. 처리 입력과 결과 크기를 확인하세요."
                st.session_state["viewer_processing_contract_error"] = message
                st.error(message)
    if active_bounds is not None:
        left, top, right, bottom = active_bounds
        if right <= box[0] or bottom <= box[1] or left >= box[2] or top >= box[3]:
            with canvas:
                st.info("선택한 ROI는 현재 보기에 표시되지 않음 · 원본 좌표의 선택은 유지됩니다.")
    if roi_summary is not None:
        with canvas:
            roi_summary(source, displayed_result, roi_bounds)
    st.session_state["viewer_displayed_result"] = displayed_result
    st.caption("현재 보기는 세션 상태입니다. 원본 파일 저장과 케이스 연결 상태는 아래에서 별도로 확인합니다.")
    return source
