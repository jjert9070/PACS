"""Curved planar reconstruction along a hand-drawn dental arch (#81). Pure: no AI, storage, API or UI.

Geometry (DICOM LPS mm). The control points lie in one plane across `up`. A centripetal Catmull-Rom
curve passes through every point and is resampled at equal arc length. Panorama sample:

    point(row, col, depth) = curve(col) + (rows_above - row) * step * up + depth * outward(col)

outward = tangent x up. Drawn from the patient's right to left with up = superior, outward is buccal
and the patient's right is on the left of the image. A thick-slab pixel covers many depths, so a pixel
alone is never turned into a 3D point: the depth that was used is always part of the answer.
"""

from dataclasses import dataclass, field
import hashlib
import json
import math
from typing import Any

import numpy as np

from src.pacs.domains.imaging.mpr_volume import Volume, _trilinear   # same checked trilinear sampling as oblique_slice
from plugins.contracts import ContractError, Vector3, vector3, volume_snapshot_id

METHOD_VERSION = "cpr_v1"
MODES = ("single", "mean", "max")
MIN_POINTS, MAX_POINTS = 3, 64
MIN_POINT_GAP_MM = 1.0
PLANE_TOLERANCE_MM = 0.01
UNIT_TOLERANCE = 1e-4
MAX_SIDE, MAX_DEPTHS, MAX_SAMPLES = 4096, 257, 30_000_000
MAX_PROJECT_DEPTH_MM = 10.0
END_TOLERANCE_MM = 1e-6
COLUMNS_PER_CHUNK = 64


def _number(value: Any, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractError("invalid_type", f"{name}은(는) 숫자여야 합니다.")
    if not low <= value <= high:
        raise ContractError("invalid_value", f"{name}은(는) {low:g}~{high:g} 범위여야 합니다.")
    return float(value)


@dataclass(frozen=True)
class ArchSpec:
    """Everything needed to rebuild the same panorama from the same originals."""

    control_points: tuple[Vector3, ...]
    above_mm: float
    below_mm: float
    up: Vector3 = (0.0, 0.0, 1.0)
    step_mm: float = 0.3
    thickness_mm: float = 0.0
    mode: str = "single"

    def __post_init__(self):
        points = self.control_points
        if not isinstance(points, (list, tuple)) or not MIN_POINTS <= len(points) <= MAX_POINTS:
            raise ContractError("invalid_curve", f"제어점은 {MIN_POINTS}~{MAX_POINTS}개여야 합니다.")
        points = tuple(vector3(p, f"control_points[{n}]") for n, p in enumerate(points))
        object.__setattr__(self, "control_points", points)
        up = np.array(vector3(self.up, "up"))
        if abs(np.linalg.norm(up) - 1) > UNIT_TOLERANCE:
            raise ContractError("invalid_axes", "up은 단위 벡터여야 합니다.")
        up = up / np.linalg.norm(up)
        object.__setattr__(self, "up", tuple(float(v) for v in up))
        for name, low, high in (("above_mm", 0.0, 200.0), ("below_mm", 0.0, 200.0), ("step_mm", 0.05, 2.0),
                                ("thickness_mm", 0.0, 50.0)):
            object.__setattr__(self, name, _number(getattr(self, name), name, low, high))
        if self.mode not in MODES:
            raise ContractError("invalid_value", f"mode는 {', '.join(MODES)} 중 하나여야 합니다.")
        if (self.mode == "single") != (self.thickness_mm == 0):
            raise ContractError("invalid_value", "single은 두께 0, mean과 max는 0보다 큰 두께가 필요합니다.")
        if self.mode != "single" and self.thickness_mm < 2 * self.step_mm:
            raise ContractError("invalid_value", "두께는 step_mm의 2배 이상이어야 합니다.")
        if min(math.dist(a, b) for a, b in zip(points, points[1:])) < MIN_POINT_GAP_MM:
            raise ContractError("invalid_curve", f"이웃한 제어점은 {MIN_POINT_GAP_MM:g}mm 이상 떨어져야 합니다.")
        heights = np.array(points) @ up
        if np.ptp(heights) > PLANE_TOLERANCE_MM:
            raise ContractError("invalid_curve", "제어점은 up에 수직인 한 평면 위에 있어야 합니다.")

    def to_dict(self) -> dict:
        return {"method": METHOD_VERSION, "control_points": [list(p) for p in self.control_points],
                "above_mm": self.above_mm, "below_mm": self.below_mm, "up": list(self.up), "step_mm": self.step_mm,
                "thickness_mm": self.thickness_mm, "mode": self.mode}


def _catmull_rom(points: np.ndarray, spacing: float) -> np.ndarray:
    """Dense centripetal Catmull-Rom curve through every point (no cusps inside a segment)."""
    ends = np.vstack((2 * points[0] - points[1], points, 2 * points[-1] - points[-2]))
    pieces = []
    for n in range(len(points) - 1):
        p = ends[n:n + 4]
        t = np.concatenate(([0.0], np.cumsum(np.sqrt(np.linalg.norm(np.diff(p, axis=0), axis=1)))))
        count = max(32, math.ceil(float(np.linalg.norm(p[2] - p[1])) / spacing))
        x = np.linspace(t[1], t[2], count + 1)[:-1, None]

        def blend(a, b, ta, tb):
            return ((tb - x) * a + (x - ta) * b) / (tb - ta)

        a1, a2, a3 = (blend(p[m], p[m + 1], t[m], t[m + 1]) for m in range(3))
        b1, b2 = blend(a1, a2, t[0], t[2]), blend(a2, a3, t[1], t[3])
        pieces.append(blend(b1, b2, t[1], t[2]))
    return np.vstack((*pieces, points[-1:]))


def _crosses_itself(curve: np.ndarray, up: np.ndarray) -> bool:
    u = curve[min(1, len(curve) - 1)] - curve[0]
    u = u / np.linalg.norm(u)
    flat = np.column_stack((curve @ u, curve @ np.cross(up, u)))
    flat = flat[np.unique(np.linspace(0, len(flat) - 1, min(len(flat), 400)).astype(int))]
    a, b = flat[:-1], flat[1:]

    def side(p, q, r):
        return (q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1]) - (q[..., 1] - p[..., 1]) * (r[..., 0] - p[..., 0])

    a1, b1, a2, b2 = a[:, None], b[:, None], a[None], b[None]
    hit = (side(a1, b1, a2) * side(a1, b1, b2) < 0) & (side(a2, b2, a1) * side(a2, b2, b1) < 0)
    n = len(a)
    apart = np.abs(np.arange(n)[:, None] - np.arange(n)[None]) > 1
    return bool((hit & apart).any())


@dataclass(frozen=True)
class Location:
    """A panorama position together with the depth that makes it one 3D point."""

    row: float
    col: float
    depth_mm: float
    point_lps: Vector3
    depth_source: str       # "given", "curve" or "max_sample"
    in_slab: bool


@dataclass(frozen=True)
class Panorama:
    pixels: np.ndarray = field(repr=False)      # float64, NaN where mask is False
    mask: np.ndarray = field(repr=False)        # True only when every depth sample was inside the volume
    depth_map_mm: np.ndarray = field(repr=False)  # depth of the brightest sample for "max", else 0
    curve: np.ndarray = field(repr=False)       # (columns, 3)
    outward: np.ndarray = field(repr=False)     # (columns, 3)
    rows_above: int
    half_thickness_mm: float                    # actually sampled
    spec: ArchSpec
    sampling_id: str
    derivation: dict = field(repr=False)

    def _frame(self, col: float) -> tuple[np.ndarray, np.ndarray]:
        n = min(int(col), len(self.curve) - 2)
        f = col - n
        outward = (1 - f) * self.outward[n] + f * self.outward[n + 1]
        return (1 - f) * self.curve[n] + f * self.curve[n + 1], outward / np.linalg.norm(outward)

    def locate(self, row: float, col: float, depth_mm: float | None = None) -> Location:
        """Panorama position -> 3D. Without depth_mm the pixel's representative depth is used and named."""
        rows, cols = self.pixels.shape
        row, col = _number(row, "row", 0, rows - 1), _number(col, "col", 0, cols - 1)
        if depth_mm is not None:
            depth, source = _number(depth_mm, "depth_mm", -MAX_PROJECT_DEPTH_MM, MAX_PROJECT_DEPTH_MM), "given"
        else:
            nearest = (int(row + 0.5), int(col + 0.5))
            if not self.mask[nearest]:
                raise ContractError("outside_volume", "볼륨 밖이라 값이 없는 파노라마 위치입니다.")
            depth = float(self.depth_map_mm[nearest])
            source = "max_sample" if self.spec.mode == "max" else "curve"
        base, outward = self._frame(col)
        x, y, z = base + (self.rows_above - row) * self.spec.step_mm * np.array(self.spec.up) + depth * outward
        return Location(row, col, depth, (float(x), float(y), float(z)), source, abs(depth) <= self.half_thickness_mm + 1e-9)

    def project(self, point_lps: Any) -> Location:
        """3D point -> panorama position. Rejects points off the image or with two equally valid places."""
        point = np.array(vector3(point_lps, "point_lps"))
        up = np.array(self.spec.up)
        along = np.einsum("ij,ij->i", point - self.curve, np.cross(up, self.outward))
        along[np.abs(along) < END_TOLERANCE_MM] = 0.0       # rounding must not lose a point on an end column
        candidates = [float(n) for n in np.flatnonzero(along == 0)]
        for n in np.flatnonzero(along[:-1] * along[1:] < 0):
            low, high = float(n), float(n + 1)
            for _ in range(60):
                middle = (low + high) / 2
                base, outward = self._frame(middle)
                if ((point - base) @ np.cross(up, outward) > 0) == (along[n] > 0):
                    low = middle
                else:
                    high = middle
            candidates.append((low + high) / 2)
        found = []
        for col in candidates:
            base, outward = self._frame(col)
            depth = float((point - base) @ outward)
            if abs(depth) <= MAX_PROJECT_DEPTH_MM + END_TOLERANCE_MM:
                found.append((col, depth, float((point - base) @ up)))
        if not found:
            raise ContractError("outside_panorama", "파노라마 범위 밖의 점입니다.")
        if len(found) > 1:
            raise ContractError("ambiguous_position", "곡선의 여러 위치에 대응하는 점입니다.")
        col, depth, height = found[0]
        row = self.rows_above - height / self.spec.step_mm
        if not -0.5 <= row <= self.pixels.shape[0] - 0.5:
            raise ContractError("outside_panorama", "파노라마 범위 밖의 점입니다.")
        x, y, z = (float(v) for v in point)
        return Location(row, col, depth, (x, y, z), "given", abs(depth) <= self.half_thickness_mm + 1e-9)

    def cross_section(self, row: float, col: float) -> dict:
        """Arguments for Core's mpr_volume.oblique_slice: the slice across the arch at this column."""
        location = self.locate(row, col, 0.0)
        _, outward = self._frame(location.col)
        tangent = np.cross(np.array(self.spec.up), outward)
        return {"center_mm": list(location.point_lps), "normal": tangent.tolist(), "up": list(self.spec.up)}


def build_panorama(volume: Volume, spec: ArchSpec) -> Panorama:
    up, step = np.array(spec.up), spec.step_mm
    points = np.array(spec.control_points)
    heights = points @ up
    points = points + (heights.mean() - heights)[:, None] * up       # exactly one plane
    dense = _catmull_rom(points, step / 8)
    if _crosses_itself(dense, up):
        raise ContractError("invalid_curve", "곡선이 자기 자신과 교차합니다.")
    length = np.concatenate(([0.0], np.cumsum(np.linalg.norm(np.diff(dense, axis=0), axis=1))))
    cols = int(length[-1] / step + 1e-9) + 1

    def at(s):
        return np.column_stack([np.interp(s, length, dense[:, n]) for n in range(3)])

    s = np.arange(cols) * step
    curve = at(s)
    tangent = at(np.minimum(s + step / 2, length[-1])) - at(np.maximum(s - step / 2, 0))
    speed = np.linalg.norm(tangent, axis=1)
    if (speed < 0.25 * step).any():         # the curve folds back on itself within one column
        raise ContractError("invalid_curve", "곡선이 한 점에서 되돌아옵니다.")
    tangent /= speed[:, None]
    outward = np.cross(tangent, up)

    rows_above, rows_below = int(spec.above_mm / step + 1e-9), int(spec.below_mm / step + 1e-9)
    rows = rows_above + rows_below + 1
    half = int(spec.thickness_mm / 2 / step + 1e-9)
    depths = np.arange(-half, half + 1) * step
    if max(rows, cols) > MAX_SIDE or len(depths) > MAX_DEPTHS or rows * cols * len(depths) > MAX_SAMPLES:
        raise ContractError("too_large", "파노라마가 너무 큽니다. 간격을 키우거나 범위를 줄이세요.")
    turn = np.arccos(np.clip(np.einsum("ij,ij->i", tangent[:-1], tangent[1:]), -1, 1))
    if (turn / step * half * step >= 1).any():
        raise ContractError("invalid_curve", "곡선이 두께에 비해 너무 급하게 꺾여 단면이 겹칩니다.")

    inverse = np.linalg.inv(volume.affine())
    last = np.array(volume.voxels.shape) - 1
    offsets = (rows_above - np.arange(rows))[:, None] * step * up
    pixels = np.full((rows, cols), np.nan)
    depth_map = np.zeros((rows, cols))
    mask = np.zeros((rows, cols), bool)
    for start in range(0, cols, COLUMNS_PER_CHUNK):
        part = slice(start, min(start + COLUMNS_PER_CHUNK, cols))
        sheet = curve[part][:, None] + depths[None, :, None] * outward[part][:, None]          # col, depth, 3
        where = (offsets[:, None, None] + sheet[None]) @ inverse[:3, :3].T + inverse[:3, 3]    # row, col, depth, kij
        inside = ((where >= -1e-9) & (where <= last + 1e-9)).all(-1)
        good = inside.all(-1)
        mask[:, part] = good
        if not good.any():
            continue
        index = np.clip(where[good], 0, last)
        values = np.asarray(_trilinear(volume.voxels, index[..., 0], index[..., 1], index[..., 2]))  # pixel, depth
        block, deep = pixels[:, part], depth_map[:, part]
        block[good] = values.max(1) if spec.mode == "max" else values.mean(1)
        if spec.mode == "max":
            deep[good] = depths[values.argmax(1)]
    if not mask.any():
        raise ContractError("outside_volume", "곡선이 볼륨 밖에 있습니다.")

    snapshot = volume_snapshot_id(volume)
    record = {"source_snapshot_id": snapshot, "spec": spec.to_dict(), "shape": [rows, cols]}
    text = json.dumps(record, sort_keys=True, separators=(",", ":"))
    derivation = volume.derivation(plane="curved", interpolation="trilinear", curve="centripetal_catmull_rom",
                                   sampled_thickness_mm=2 * half * step, **record)
    for array in (pixels, mask, depth_map, curve, outward):
        array.setflags(write=False)
    return Panorama(pixels, mask, depth_map, curve, outward, rows_above, half * step, spec,
                    "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest(), derivation)
