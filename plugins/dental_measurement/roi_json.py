"""Read 3D Slicer ROI markups (.mrk.json) into LPS boxes (#81).

Convention (docs/dental/a-dataset-review.md, #80): `orientation` is a row-major 3x3 matrix whose COLUMNS
are the ROI axes, and `size` is the full edge length. RAS -> LPS negates x and y of the centre and of
every axis; lengths do not change. Parent transforms are not stored in the file, so they cannot be
detected here and must be checked in Slicer.
"""

import json
from typing import Any

from plugins.contracts import ContractError, OrientedBox, vector3

_FLIP = {"LPS": (1.0, 1.0, 1.0), "RAS": (-1.0, -1.0, 1.0)}


def _is_mm(units: Any) -> bool:
    return units == "mm" or (isinstance(units, list) and units[:1] == ["mm"])


def _box(markup: Any, assume_mm: bool) -> OrientedBox:
    if not isinstance(markup, dict) or markup.get("type") != "ROI":
        raise ContractError("not_roi", "ROI가 아닌 markup은 읽지 않습니다.")
    if markup.get("roiType", "Box") != "Box":
        raise ContractError("not_roi", "Box 형식의 ROI만 지원합니다.")
    flip = _FLIP.get(str(markup.get("coordinateSystem")))
    if flip is None:
        raise ContractError("unsupported_coordinates", "coordinateSystem이 RAS 또는 LPS로 적혀 있어야 합니다.")
    if "coordinateUnits" in markup:
        if not _is_mm(markup["coordinateUnits"]):
            raise ContractError("unsupported_units", "mm 단위의 ROI만 지원합니다.")
    elif not assume_mm:
        raise ContractError("unsupported_units", "coordinateUnits가 없습니다. 단위를 확인한 뒤 assume_mm을 지정하세요.")
    center = vector3(markup.get("center"), "center")
    size = vector3(markup.get("size"), "size")
    orientation = markup.get("orientation")
    if not isinstance(orientation, list) or len(orientation) != 9:
        raise ContractError("invalid_type", "orientation은 값 9개여야 합니다.")
    rows = [vector3(orientation[n:n + 3], "orientation") for n in (0, 3, 6)]
    axes = tuple((flip[0] * rows[0][c], flip[1] * rows[1][c], flip[2] * rows[2][c]) for c in range(3))
    return OrientedBox((flip[0] * center[0], flip[1] * center[1], flip[2] * center[2]), size,
                       (axes[0], axes[1], axes[2]))


def read_slicer_rois(text: str | bytes, *, assume_mm: bool = False) -> list[OrientedBox]:
    """Every ROI of one file, in file order. One bad markup rejects the whole file.

    assume_mm only fills in a MISSING unit, after a person confirmed it; a stated non-mm unit is
    always rejected.
    """
    try:
        data = json.loads(text)
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise ContractError("invalid_json", "올바른 JSON 파일이 아닙니다.") from error
    markups = data.get("markups") if isinstance(data, dict) else None
    if not isinstance(markups, list) or not markups:
        raise ContractError("not_roi", "markups 목록이 비어 있거나 없습니다.")
    return [_box(markup, assume_mm) for markup in markups]
