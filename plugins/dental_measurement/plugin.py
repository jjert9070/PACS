"""Plan 1 plugin surface (#82): turn expert, manual or predicted boxes into checked findings and measurements."""

import hashlib
import json
from typing import Any, Sequence

from src.pacs.domains.imaging.mpr_volume import Volume
from plugins.contracts import (
    ContractError,
    OrientedBox,
    SpatialFinding,
    placement,
    require_same_source,
    volume_snapshot_id,
)
from plugins.dental_measurement.calibration import Calibration, calibrate
from plugins.dental_measurement.detector import is_mock
from plugins.dental_measurement.measurement import measure
from plugins.dental_measurement.roi_json import read_slicer_rois

PLUGIN_ID = "dental-measurement"
API_VERSION = 1
MAX_FINDINGS = 64
_BOX_KEYS = {"center_mm", "size_mm", "axes_lps"}


def _finding(volume: Volume, box: OrientedBox, source: str) -> SpatialFinding:
    text = json.dumps([source, box.center_mm, box.size_mm, box.axes_lps], separators=(",", ":"))
    name = source + "-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]
    return SpatialFinding(name, volume.series_uid, volume.frame_of_reference_uid, volume_snapshot_id(volume),
                          box.center_mm, box.size_mm, box.axes_lps, source)


def _limit(count: int) -> None:
    if not 1 <= count <= MAX_FINDINGS:
        raise ContractError("invalid_value", f"박스는 1~{MAX_FINDINGS}개여야 합니다.")


def expert_findings(volume: Volume, text: str, *, assume_mm: bool) -> list[SpatialFinding]:
    boxes = read_slicer_rois(text, assume_mm=assume_mm)
    _limit(len(boxes))
    return [_finding(volume, box, "expert_label") for box in boxes]


def manual_findings(volume: Volume, boxes: Any) -> list[SpatialFinding]:
    if not isinstance(boxes, list):
        raise ContractError("invalid_type", "boxes는 목록이어야 합니다.")
    _limit(len(boxes))
    found = []
    for item in boxes:
        if not isinstance(item, dict) or set(item) != _BOX_KEYS:
            raise ContractError("invalid_fields", "박스에는 center_mm, size_mm, axes_lps만 필요합니다.")
        found.append(_finding(volume, OrientedBox(**item), "manual"))
    return found


def describe(volume: Volume, findings: Sequence[SpatialFinding], calibration: Calibration | None = None,
             preprocessing_version: str | None = None) -> list[dict]:
    """One card per finding. `simulated` marks stand-in predictions; a score is never an error range.

    An error range is attached only when `calibration` truly applies to the finding (#105 B3.1).
    """
    if len({f.finding_id for f in findings}) != len(findings):
        raise ContractError("invalid_value", "같은 박스가 두 번 있습니다.")
    cards = []
    for item in findings:
        require_same_source(item, volume)
        measured = calibrate(measure(item), item, calibration, preprocessing_version)
        cards.append({"finding": item.to_dict(), "measurement": measured.to_dict(),
                      "placement": placement(item.box, volume), "simulated": is_mock(item),
                      "corners_lps": item.box.corners().tolist()})
    return cards
