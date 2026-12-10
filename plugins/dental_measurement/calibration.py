"""Error ranges from a separate calibration file (#105 B2.4, B3.1). Proposal: the file format needs team approval.

A range is attached only when the file was made for the same model, preprocessing and measuring method, the
finding falls inside one condition group, and that group has enough patients. Otherwise the measurement stays
`not_computed` with no range. A detector score is only used to pick the group; it is never turned into a range.
Files whose version starts with "mock-" exist for building the screen and are refused unless asked for.
"""

from dataclasses import dataclass, replace
import math
from typing import Any, Mapping

from plugins.contracts import ContractError, SpatialFinding
from plugins.dental_measurement.measurement import METHOD_VERSION, MeasurementResult

CALIBRATION_SCHEMA = "dental_calibration_v1"
MOCK_PREFIX = "mock-"
_KEYS = {"schema", "calibration_version", "model_version", "preprocessing_version", "method_version",
         "min_samples", "groups"}
_GROUP_KEYS = {"name", "score_min", "score_max", "samples", "abs_error_q90_mm", "low_reliability"}


@dataclass(frozen=True)
class Group:
    name: str
    score_min: float
    score_max: float
    samples: int
    abs_error_q90_mm: tuple[float, float, float]
    low_reliability: bool


@dataclass(frozen=True)
class Calibration:
    version: str
    model_version: str
    preprocessing_version: str
    method_version: str
    min_samples: int
    groups: tuple[Group, ...]

    @property
    def is_mock(self) -> bool:
        return self.version.startswith(MOCK_PREFIX)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def read_calibration(data: Any, *, allow_mock: bool = False) -> Calibration:
    def bad(message: str) -> ContractError:
        return ContractError("invalid_calibration", message)

    if not isinstance(data, dict) or set(data) != _KEYS or data["schema"] != CALIBRATION_SCHEMA:
        raise bad("보정 파일 형식이 다릅니다.")
    names = ("calibration_version", "model_version", "preprocessing_version", "method_version")
    if not all(isinstance(data[k], str) and data[k] for k in names):
        raise bad("보정 파일의 버전 값이 비어 있습니다.")
    if data["calibration_version"].startswith(MOCK_PREFIX) and not allow_mock:
        raise bad("모의 보정 파일은 실제 결과에 쓸 수 없습니다.")
    if not isinstance(data["min_samples"], int) or isinstance(data["min_samples"], bool) or data["min_samples"] < 1:
        raise bad("min_samples는 1 이상의 정수여야 합니다.")
    if not isinstance(data["groups"], list) or not 1 <= len(data["groups"]) <= 32:
        raise bad("groups는 1~32개여야 합니다.")
    groups = []
    for item in data["groups"]:
        if not isinstance(item, dict) or set(item) != _GROUP_KEYS:
            raise bad("보정 그룹의 항목이 다릅니다.")
        errors = item["abs_error_q90_mm"]
        if not (isinstance(item["name"], str) and item["name"] and _number(item["score_min"])
                and _number(item["score_max"]) and 0 <= item["score_min"] < item["score_max"] <= 1
                and isinstance(item["samples"], int) and not isinstance(item["samples"], bool) and item["samples"] >= 0
                and isinstance(errors, list) and len(errors) == 3 and all(_number(v) and v >= 0 for v in errors)
                and isinstance(item["low_reliability"], bool)):
            raise bad("보정 그룹의 값이 올바르지 않습니다.")
        groups.append(Group(item["name"], float(item["score_min"]), float(item["score_max"]), item["samples"],
                            (float(errors[0]), float(errors[1]), float(errors[2])), item["low_reliability"]))
    ordered = sorted(groups, key=lambda g: g.score_min)
    if any(a.score_max > b.score_min for a, b in zip(ordered, ordered[1:])):
        raise bad("보정 그룹의 점수 범위가 겹칩니다.")
    return Calibration(data["calibration_version"], data["model_version"], data["preprocessing_version"],
                       data["method_version"], data["min_samples"], tuple(groups))


def calibrate(result: MeasurementResult, finding: SpatialFinding, calibration: Calibration | None,
              preprocessing_version: str | None) -> MeasurementResult:
    """The measurement with an error range when the file truly applies, otherwise unchanged (not_computed)."""
    if calibration is None or finding.source != "ai_prediction" or finding.detector_score is None:
        return result
    if (finding.model_version != calibration.model_version or preprocessing_version != calibration.preprocessing_version
            or result.method_version != calibration.method_version or calibration.method_version != METHOD_VERSION):
        return result
    score = finding.detector_score
    group = next((g for g in calibration.groups
                  if g.score_min <= score < g.score_max or (score == 1.0 and g.score_max == 1.0)), None)
    if group is None or group.samples < calibration.min_samples:
        return result
    reliability = "mock" if calibration.is_mock else "low" if group.low_reliability else "calibrated"
    return replace(result, error_mm=group.abs_error_q90_mm, calibration_version=calibration.version,
                   calibration_samples=group.samples, reliability=reliability)


def review_order(cards: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Low-reliability cards first, then the rest in their original order. Uncalibrated cards are not 'low'."""
    return sorted(cards, key=lambda card: card["measurement"]["reliability"] != "low")
