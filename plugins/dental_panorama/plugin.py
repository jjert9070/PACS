"""Plan 4 plugin surface (#82): drawing guide, curve input and finding overlay around the CPR core."""

from dataclasses import fields
from typing import Any, Sequence

import numpy as np

from src.pacs.domains.imaging.mpr_volume import Volume
from plugins.contracts import ContractError, SpatialFinding, vector3
from plugins.dental_panorama.auto_arch import extract_arch_from_guide
from plugins.dental_panorama.cpr import ArchSpec, Panorama, build_panorama
from plugins.dental_panorama.guide import (
    MAX_GUIDE_SLAB_MM as MAX_GUIDE_SLAB_MM,
    MIN_AXIAL_COSINE as MIN_AXIAL_COSINE,
    guide as guide,
    head_direction as head_direction,
)

PLUGIN_ID = "dental-panorama"
API_VERSION = 1
_SPEC_KEYS = {f.name for f in fields(ArchSpec)}


def read_spec(volume: Volume, data: Any) -> ArchSpec:
    """Strict JSON -> ArchSpec. Points are put in patient right-to-left order so outward means buccal."""
    if not isinstance(data, dict) or not {"control_points", "above_mm", "below_mm"} <= set(data) <= _SPEC_KEYS:
        raise ContractError("invalid_fields", "곡선에 빠졌거나 모르는 항목이 있습니다.")
    points = data["control_points"]
    if not isinstance(points, list):
        raise ContractError("invalid_curve", "control_points는 목록이어야 합니다.")
    points = [vector3(p, f"control_points[{n}]") for n, p in enumerate(points)]
    if points and points[0][0] > points[-1][0]:
        points.reverse()
    expected = head_direction(volume)
    up = np.array(vector3(data["up"], "up")) if "up" in data else expected
    if not np.allclose(up, expected, atol=1e-4):
        raise ContractError("invalid_axes", "up이 이 시리즈의 머리 방향과 다릅니다.")
    return ArchSpec(**{**data, "control_points": tuple(points), "up": tuple(float(v) for v in expected)})


def reconstruct(volume: Volume, data: Any) -> Panorama:
    return build_panorama(volume, read_spec(volume, data))


def auto_curve(volume: Volume, index: Any, slab_mm: Any, num_points: int = 9) -> dict:
    """Extract a candidate arch curve from the axial slab MIP, or raise AutoArchUnavailable."""
    view = guide(volume, index, slab_mm)
    candidate = extract_arch_from_guide(view, num_points=num_points)
    return {
        "method": candidate.method,
        "index": view["index"],
        "control_points": [list(p) for p in candidate.control_points],
        "pixel_points": [[float(r), float(c)] for r, c in candidate.pixel_points],
        "metrics": {
            "bin_coverage": round(candidate.bin_coverage, 4),
            "arch_length_mm": round(candidate.arch_length_mm, 3),
            "angular_span_deg": round(candidate.angular_span_deg, 2),
            "foreground_pixels": candidate.foreground_pixels,
        },
    }


def locate(panorama: Panorama, row: Any, col: Any, depth_mm: Any) -> dict:
    """A click is answered together with the depth that was used and the matching cross-section plane."""
    place = panorama.locate(row, col, depth_mm)
    return {"point_lps": list(place.point_lps), "row": place.row, "col": place.col, "depth_mm": place.depth_mm,
            "depth_source": place.depth_source, "in_slab": place.in_slab,
            "cross_section": panorama.cross_section(place.row, place.col)}


def overlay(panorama: Panorama, findings: Sequence[SpatialFinding]) -> list[dict]:
    """Box outlines on the panorama. A box with any corner off the image is reported, not clipped."""
    marks: list[dict] = []
    for item in findings:
        try:
            centre = panorama.project(item.center_mm)
            corners = [panorama.project(p) for p in item.box.corners().tolist()]
        except ContractError as error:
            marks.append({"finding_id": item.finding_id, "visible": False, "reason": error.code})
            continue
        rows, cols = [p.row for p in corners], [p.col for p in corners]
        marks.append({"finding_id": item.finding_id, "visible": True, "center": [centre.row, centre.col],
                      "depth_mm": centre.depth_mm, "in_slab": centre.in_slab,
                      "bounds": [min(rows), min(cols), max(rows), max(cols)]})
    return marks
