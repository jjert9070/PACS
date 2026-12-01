"""Validate annotations against the checked original and trusted B calculations."""

from copy import deepcopy
import inspect
import json
import re

from src.pacs.domains.imaging.roi import validate_roi


def _measure_with_frame_count(measure_annotation, source_ref, geometry, calibration, metadata):
    frame_count = metadata.get("frame_count") if isinstance(metadata, dict) else None
    if type(frame_count) is int and frame_count >= 1:
        try:
            params = inspect.signature(measure_annotation).parameters
            if "frame_count" in params:
                return measure_annotation(source_ref, geometry, calibration, frame_count=frame_count)
        except (TypeError, ValueError):
            pass
    return measure_annotation(source_ref, geometry, calibration)


def _json_equal(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return float(a) == float(b)
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    return a == b


def validate_annotations(source_ref, annotations, calibration_from_metadata, measure_annotation, metadata):
    """Validate a whole snapshot; callbacks must be trusted B functions, never UI input."""
    if not isinstance(annotations, list):
        raise ValueError("주석 목록이 필요합니다.")
    if not callable(calibration_from_metadata) or not callable(measure_annotation):
        raise ValueError("신뢰할 수 있는 측정 검증 기능이 필요합니다.")
    checked = deepcopy(annotations)
    ids = set()
    for item in checked:
        common = {"schema", "annotation_id", "source_ref", "kind", "label", "calibration", "measurement"}
        if not isinstance(item, dict) or item.get("kind") not in ("line", "rectangle"):
            raise ValueError("지원하는 주석 형식이 아닙니다.")
        geometry_key = "points" if item["kind"] == "line" else "bounds"
        if set(item) != common | {geometry_key} or item["schema"] != "pacs_annotation_v1":
            raise ValueError("주석 필드가 올바르지 않습니다.")
        identifier = item["annotation_id"]
        if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{32}", identifier) or identifier in ids:
            raise ValueError("주석 ID가 올바르지 않거나 중복됐습니다.")
        ids.add(identifier)
        try:
            same_source = json.dumps(item["source_ref"], sort_keys=True, allow_nan=False) == json.dumps(source_ref, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            same_source = False
        if (not same_source or not isinstance(item["label"], str) or len(item["label"]) > 500):
            raise ValueError("주석 원본 또는 이름이 올바르지 않습니다.")
        geometry = item[geometry_key]
        if geometry_key == "points":
            if (not isinstance(geometry, list) or len(geometry) != 2
                    or any(not isinstance(point, list) or len(point) != 2 for point in geometry)
                    or any(type(value) is not int for point in geometry for value in point)
                    or any(not (0 <= point[0] < source_ref["width"] and 0 <= point[1] < source_ref["height"])
                           for point in geometry) or geometry[0] == geometry[1]):
                raise ValueError("선 주석의 좌표가 올바르지 않습니다.")
        else:
            if (not isinstance(geometry, list) or len(geometry) != 4
                    or any(type(value) is not int for value in geometry)):
                raise ValueError("사각형 주석 좌표는 정수 경계 네 개여야 합니다.")
            validate_roi(geometry, (source_ref["width"], source_ref["height"]))
        calibration = calibration_from_metadata(deepcopy(source_ref), deepcopy(metadata))
        measurement = _measure_with_frame_count(
            measure_annotation, deepcopy(source_ref),
            {"kind": item["kind"], geometry_key: deepcopy(geometry)},
            deepcopy(calibration), metadata,
        )
        try:
            json.dumps([item["calibration"], item["measurement"]], sort_keys=True, allow_nan=False)
            json.dumps([calibration, measurement], sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            raise ValueError("측정 기록은 유한한 JSON 값이어야 합니다.") from None
        if not _json_equal([item["calibration"], item["measurement"]], [calibration, measurement]):
            raise ValueError("주석 보정 또는 측정 결과가 실제 원본의 계산 결과와 다릅니다.")
    return checked
