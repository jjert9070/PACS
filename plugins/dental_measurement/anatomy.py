"""Anatomical names for box axes (#105 B2.2), only when the directions are known.

The box axes are named mesiodistal, buccolingual and height only when a reference direction for the dental arch
at that place (its tangent) and for the tooth height is given and every box axis lies within MAX_ANGLE_DEG of one
of them. Who supplies the references (for example A's arch curve) is decided at integration; nothing here imports
the panorama plugin. Without references, or with a tilted box, the generic names stay.
"""

import math
from typing import Sequence

import numpy as np

from plugins.contracts import ContractError, SpatialFinding

MAX_ANGLE_DEG = 20.0
GENERIC = ("축1", "축2", "축3")


def _unit(vector: Sequence[float]) -> np.ndarray:
    value = np.asarray(vector, float)
    if value.shape != (3,) or not np.all(np.isfinite(value)) or np.linalg.norm(value) < 1e-9:
        raise ContractError("invalid_value", "방향 벡터가 올바르지 않습니다.")
    return value / np.linalg.norm(value)


def axis_names(finding: SpatialFinding, arch_tangent: Sequence[float] | None = None,
               height: Sequence[float] | None = None) -> tuple[tuple[str, str, str], bool]:
    """(names in box-axis order, anatomical?). Directions are LPS; their sign does not matter."""
    if arch_tangent is None or height is None:
        return GENERIC, False
    tangent, up = _unit(arch_tangent), _unit(height)
    if abs(float(tangent @ up)) > math.sin(math.radians(MAX_ANGLE_DEG)):
        raise ContractError("invalid_value", "치열 방향과 높이 방향이 서로 수직이 아닙니다.")
    up = up - (up @ tangent) * tangent
    up /= np.linalg.norm(up)
    references = {"근원심": tangent, "높이": up, "협설": np.cross(tangent, up)}
    limit = math.cos(math.radians(MAX_ANGLE_DEG))
    names = []
    for axis in np.asarray(finding.axes_lps, float):
        name, cosine = max(((n, abs(float(axis @ r))) for n, r in references.items()), key=lambda p: p[1])
        if cosine < limit or name in names:
            return GENERIC, False
        names.append(name)
    return (names[0], names[1], names[2]), True
