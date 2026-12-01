"""Box measurement in mm (#81). Lengths come from the box, never from voxel spacing."""

from dataclasses import asdict, dataclass
from itertools import permutations
import math

import numpy as np

from plugins.contracts import ContractError, SpatialFinding, Vector3

METHOD_VERSION = "box_measure_v1"
MAX_MATCH_ANGLE_DEG = 30.0


@dataclass(frozen=True)
class MeasurementResult:
    """Axis lengths in box-axis order. Anatomical names need a confirmed direction, so none are given.

    The error fields stay empty until an independent calibration set exists; a detector score is not
    a measurement error and is not copied here.
    """

    finding_id: str
    source: str
    axis_lengths_mm: Vector3
    volume_mm3: float
    method_version: str = METHOD_VERSION
    error_mm: Vector3 | None = None
    calibration_version: str | None = None
    calibration_samples: int | None = None
    reliability: str = "not_computed"

    def to_dict(self) -> dict:
        return {**asdict(self), "axis_lengths_mm": list(self.axis_lengths_mm)}


def measure(finding: SpatialFinding) -> MeasurementResult:
    return MeasurementResult(finding.finding_id, finding.source, finding.size_mm, math.prod(finding.size_mm))


@dataclass(frozen=True)
class BoxComparison:
    """Differences in the reference's axis order."""

    center_distance_mm: float
    axis_error_mm: Vector3          # measured - reference, signed
    max_axis_angle_deg: float


def compare(measured: SpatialFinding, reference: SpatialFinding) -> BoxComparison:
    """Compare two boxes of the same original, e.g. manual against expert label.

    Box axes may be listed in another order or direction, so they are matched by direction first.
    When the best match is still tilted more than MAX_MATCH_ANGLE_DEG, lengths along "the same axis"
    would not mean the same thing and the comparison is rejected.
    """
    for name in ("series_uid", "frame_of_reference_uid", "source_snapshot_id"):
        if getattr(measured, name) != getattr(reference, name):
            raise ContractError("source_mismatch", f"두 결과의 {name}이(가) 다릅니다.")
    cosines = np.abs(np.array(reference.axes_lps) @ np.array(measured.axes_lps).T)
    order = max(permutations(range(3)), key=lambda p: sum(cosines[n, p[n]] for n in range(3)))
    matched = [min(1.0, float(cosines[n, order[n]])) for n in range(3)]
    angle = max(math.degrees(math.acos(c)) for c in matched)
    if angle > MAX_MATCH_ANGLE_DEG:
        raise ContractError("axes_not_comparable", f"두 박스의 축이 {angle:.1f}도 어긋나 길이를 비교할 수 없습니다.")
    errors = [measured.size_mm[order[n]] - reference.size_mm[n] for n in range(3)]
    distance = math.dist(measured.center_mm, reference.center_mm)
    return BoxComparison(distance, (errors[0], errors[1], errors[2]), angle)
