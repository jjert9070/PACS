"""A's original-coordinate annotations and a small dependency-free mouse component."""

import base64
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from PIL import ImageDraw
import streamlit as st
import streamlit.components.v1 as components

from src.pacs.domains.study.comparison_state import set_roi, transform
from src.pacs.shared.view_coordinates import gesture_geometry
from viewer import adjust_display_tone

_canvas = components.declare_component("pacs_annotation_canvas", path=str(Path(__file__).parent / "annotation_component"))


def get_measurement_api():
    try:
        import src.pacs.domains.imaging.measurement_tools as measurement_tools
        return measurement_tools
    except ModuleNotFoundError as error:
        if error.name != "measurement_tools":
            raise
        return None


def add_geometry(pane, geometry, api):
    if api is None:
        raise ValueError("측정 기능에 연결할 수 없습니다. 주석을 완료 처리하지 않았습니다.")
    calibration = api.calibration_from_metadata(pane["ref"], pane["metadata"])
    measurement = api.measure_annotation(pane["ref"], geometry, calibration)
    annotation = dict(schema="pacs_annotation_v1", annotation_id=uuid4().hex, source_ref=dict(pane["ref"]),
                      label="", calibration=calibration, measurement=measurement, **geometry)
    pane["annotations"].append(annotation)
    pane["selected_annotation"] = annotation["annotation_id"]
    return annotation


def consume_event(pane_id, pane, event, api):
    if not isinstance(event, dict) or not isinstance(event.get("event_id"), str):
        return False
    if event["event_id"] == pane.get("event_id"):
        return False
    pane["event_id"] = event["event_id"]
    if (event.get("pane_id") != pane_id or event.get("source_id") != pane["ref"]["source_id"]
            or type(event.get("view_revision")) is not int or event["view_revision"] != pane["view_revision"]
            or event.get("tool") != pane["tool"]):
        raise ValueError("원본이나 보기가 바뀐 오래된 조작을 취소했습니다.")
    try:
        geometry = gesture_geometry(event, transform(pane))
    except (KeyError, TypeError):
        raise ValueError("마우스 좌표 형식을 확인할 수 없어 조작을 취소했습니다.") from None
    if pane["tool"] == "roi":
        set_roi(pane, geometry["bounds"])
    elif geometry["kind"] != "select":
        add_geometry(pane, geometry, api)
    else:
        x, y = geometry["point"]
        selected = None
        for item in reversed(pane["annotations"]):
            if item["kind"] == "rectangle":
                left, top, right, bottom = item["bounds"]
                hit = left <= x < right and top <= y < bottom
            else:
                (x1, y1), (x2, y2) = item["points"]
                dx, dy = x2 - x1, y2 - y1
                t = max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
                hit = (x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2 <= 9
            if hit:
                selected = item["annotation_id"]
                break
        pane["selected_annotation"] = selected
    return True


def preview(pane):
    record = pane["processing"]
    result = pane["presentation"] == "처리 결과"
    if result and record is None:
        return None
    image = (record.result if result else pane["source"].image).copy()
    drawing = ImageDraw.Draw(image)
    if pane["roi"] is not None:
        left, top, right, bottom = pane["roi"]
        drawing.rectangle((left, top, right - 1, bottom - 1), outline=(255, 210, 0), width=1)
    for item in pane["annotations"]:
        if item["source_ref"] != pane["ref"]:
            raise ValueError("다른 원본의 주석을 숨겼습니다. 저장 기록의 원본을 확인하세요.")
        color = (0, 230, 255) if item["annotation_id"] == pane["selected_annotation"] else (255, 160, 40)
        if item["kind"] == "line":
            drawing.line([tuple(point) for point in item["points"]], fill=color, width=2)
        else:
            left, top, right, bottom = item["bounds"]
            drawing.rectangle((left, top, right - 1, bottom - 1), outline=color, width=2)
    image = transform(pane).apply(image)
    image.thumbnail((1000, 1000))
    return adjust_display_tone(image, pane["view"]["brightness"], pane["view"]["contrast"])


def render_canvas(pane_id, pane, active):
    image = preview(pane)
    if image is None:
        st.info("이 창에는 적용된 처리 결과가 없습니다. 원본을 선택하거나 처리를 적용하세요.")
        return None
    stream = BytesIO()
    image.save(stream, format="PNG")
    return _canvas(image="data:image/png;base64," + base64.b64encode(stream.getvalue()).decode(),
                   pane_id=pane_id, source_id=pane["ref"]["source_id"], view_revision=pane["view_revision"],
                   tool=pane["tool"], enabled=active, default=None, key="cmp_" + pane_id + "_canvas")


def measurement_text(annotation):
    value = annotation["measurement"]
    units = {"px": "px", "px2": "px²", "mm": "mm", "mm2": "mm²"}
    text = f"{value['pixel_value']:.6g} {units[value['pixel_unit']]}"
    if value["physical_value"] is not None:
        text += f" / {value['physical_value']:.6g} {units[value['physical_unit']]}"
    else:
        text += " / 실제 단위 미확인 · " + value["calibration_reason"]
    return text
