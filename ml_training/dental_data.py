"""Detector-independent data steps for the missing-tooth experiments (#81). NumPy only; no training library.

patient split -> ROI to per-slice labels -> (any 2D detector) -> slice detections to LPS boxes -> 3D scores.
Slice rectangles are (row0, col0, row1, col1) in voxel index units, where a voxel spans index +- 0.5.
"""

from dataclasses import dataclass
import hashlib
import math
from typing import Mapping, Sequence

import numpy as np

from mpr_volume import Volume
from plugins.contracts import ContractError, OrientedBox, SpatialFinding, volume_snapshot_id
from plugins.dental_measurement.measurement import compare

SPLITS = ("train", "validation", "calibration", "test")
MERGE_VERSION = "slice_merge_v1"
Rect = tuple[float, float, float, float]


def split_patients(groups: Mapping[str, str], fractions: Sequence[float] = (0.6, 0.15, 0.1, 0.15),
                   seed: str = "dental-v1") -> dict[str, str]:
    """patient id -> split, stratified by group (scanner). Stable under input order; whole patients only.

    Every file of a patient must be looked up by patient id, so slices of one person cannot be divided.
    """
    if len(fractions) != len(SPLITS) or min(fractions) < 0 or not math.isclose(sum(fractions), 1):
        raise ValueError("fractions must be four non-negative numbers that add up to 1.")
    result: dict[str, str] = {}
    for group in sorted(set(groups.values())):
        members = sorted((p for p, g in groups.items() if g == group),
                         key=lambda p: hashlib.sha256(f"{seed}/{p}".encode()).hexdigest())
        edges = [round(len(members) * sum(fractions[:n + 1])) for n in range(len(SPLITS))]
        start = 0
        for name, end in zip(SPLITS, edges, strict=True):
            result.update(dict.fromkeys(members[start:end], name))
            start = max(start, end)
    return result


def leaked_patients(files: Mapping[str, Sequence[str]]) -> list[str]:
    """Patients that appear in more than one split. `files` maps split -> patient id of each file."""
    seen: dict[str, set[str]] = {}
    for split, patients in files.items():
        for patient in patients:
            seen.setdefault(patient, set()).add(split)
    return sorted(p for p, splits in seen.items() if len(splits) > 1)


def slice_labels(box: OrientedBox, volume: Volume) -> dict[int, Rect]:
    """Where a (tilted) box cuts each slice centre plane, as rectangles clipped to the image."""
    points = np.column_stack((box.corners(), np.ones(8)))
    index = (points @ np.linalg.inv(volume.affine()).T)[:, :3]
    slices, rows, columns = volume.voxels.shape
    labels: dict[int, Rect] = {}
    for k in range(max(0, math.ceil(index[:, 0].min() - 1e-9)), min(slices - 1, math.floor(index[:, 0].max() + 1e-9)) + 1):
        hits = []
        for a in range(8):
            for bit in (1, 2, 4):
                if a & bit:
                    continue
                p, q = index[a], index[a | bit]
                low, high = sorted((p[0], q[0]))
                if not low - 1e-9 <= k <= high + 1e-9:
                    continue
                if high - low < 1e-9:
                    hits += [p[1:], q[1:]]
                else:
                    hits.append((p + (k - p[0]) / (q[0] - p[0]) * (q - p))[1:])
        if not hits:
            continue
        (r0, c0), (r1, c1) = np.min(hits, axis=0), np.max(hits, axis=0)
        r0, c0 = max(r0, -0.5), max(c0, -0.5)
        r1, c1 = min(r1, rows - 0.5), min(c1, columns - 0.5)
        if r1 > r0 and c1 > c0:
            labels[k] = (float(r0), float(c0), float(r1), float(c1))
    return labels


def rect_iou(a: Rect, b: Rect) -> float:
    height = min(a[2], b[2]) - max(a[0], b[0])
    width = min(a[3], b[3]) - max(a[1], b[1])
    if height <= 0 or width <= 0:
        return 0.0
    both = height * width
    return both / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both)


@dataclass(frozen=True)
class SliceDetection:
    k: int
    rect: Rect
    score: float


def merge_slices(detections: Sequence[SliceDetection], volume: Volume, model_version: str, *,
                 min_iou: float = 0.3, max_gap: int = 2, min_slices: int = 3) -> list[SpatialFinding]:
    """Link detections through the stack and turn each chain into one LPS box.

    The box is aligned with the volume axes because 2D rectangles carry no tilt, so a tilted space is
    over-estimated in-plane. A chain shorter than min_slices is dropped.
    """
    slices, rows, columns = volume.voxels.shape
    for d in detections:
        if (not 0 <= d.k < slices or not np.isfinite(d.rect).all() or d.rect[2] <= d.rect[0]
                or d.rect[3] <= d.rect[1] or not 0 <= d.score <= 1):
            raise ContractError("invalid_value", "슬라이스 검출값이 올바르지 않습니다.")
    chains: list[list[SliceDetection]] = []
    for d in sorted(detections, key=lambda d: (d.k, -d.score, d.rect)):
        options = [c for c in chains if 0 < d.k - c[-1].k <= max_gap + 1 and rect_iou(c[-1].rect, d.rect) >= min_iou]
        if options:
            max(options, key=lambda c: rect_iou(c[-1].rect, d.rect)).append(d)
        elif not any(c[-1].k == d.k and rect_iou(c[-1].rect, d.rect) >= min_iou for c in chains):
            chains.append([d])          # a lower-scored duplicate on the same slice is ignored
    affine, snapshot = volume.affine(), volume_snapshot_id(volume)
    dk, di, dj = volume.spacing_mm
    found = []
    for chain in chains:
        if len(chain) < min_slices:
            continue
        rects = np.array([d.rect for d in chain])
        weights = np.array([d.score for d in chain]) + 1e-9
        r0, c0, r1, c1 = np.average(rects, axis=0, weights=weights)
        r0, c0, r1, c1 = max(r0, -0.5), max(c0, -0.5), min(r1, rows - 0.5), min(c1, columns - 0.5)
        middle = np.array([(chain[0].k + chain[-1].k) / 2, (r0 + r1) / 2, (c0 + c1) / 2])
        x, y, z = (float(v) for v in affine[:3, :3] @ middle + affine[:3, 3])
        size = (float((c1 - c0) * dj), float((r1 - r0) * di), float((chain[-1].k - chain[0].k + 1) * dk))
        name = hashlib.sha256(f"{MERGE_VERSION}{model_version}{snapshot}{(x, y, z)}{size}".encode()).hexdigest()[:24]
        found.append(SpatialFinding(
            "ai-" + name, volume.series_uid, volume.frame_of_reference_uid, snapshot, (x, y, z), size,
            (volume.row_direction, volume.column_direction, volume.normal), "ai_prediction", None, model_version,
            float(np.mean([d.score for d in chain]))))
    return sorted(found, key=lambda f: -(f.detector_score or 0))


def box_iou(a: OrientedBox, b: OrientedBox, samples: int = 40) -> float:
    """3D IoU of two oriented boxes by a regular grid in `a` (error falls with the grid, about 1/samples)."""
    ticks = (np.arange(samples) + 0.5) / samples - 0.5
    grid = np.stack(np.meshgrid(ticks, ticks, ticks, indexing="ij"), -1).reshape(-1, 3) * a.size_mm
    points = grid @ np.array(a.axes_lps) + np.array(a.center_mm)
    local = np.abs((points - np.array(b.center_mm)) @ np.array(b.axes_lps).T)
    inside = float((local <= np.array(b.size_mm) / 2).all(1).mean())
    both = min(inside * math.prod(a.size_mm), math.prod(b.size_mm))     # the grid can overshoot a small `b`
    return both / (math.prod(a.size_mm) + math.prod(b.size_mm) - both)


@dataclass(frozen=True)
class CaseScore:
    true_positive: int
    false_positive: int
    false_negative: int
    ious: tuple[float, ...]
    axis_errors_mm: tuple[float, ...]       # |predicted - expert| of matched pairs, all axes
    axes_not_comparable: int


def score_case(predicted: Sequence[SpatialFinding], expert: Sequence[SpatialFinding], min_iou: float = 0.25) -> CaseScore:
    """One patient. Highest score first, each expert box used once. Predictions on unlabelled spaces count as FP,
    so this is only meaningful for a patient whose labels were checked to be complete."""
    left = list(expert)
    ious: list[float] = []
    errors: list[float] = []
    skipped = 0
    for item in sorted(predicted, key=lambda f: -(f.detector_score or 0)):
        best = max(left, key=lambda e: box_iou(item.box, e.box), default=None)
        value = box_iou(item.box, best.box) if best is not None else 0.0
        if best is None or value < min_iou:
            continue
        left.remove(best)
        ious.append(value)
        try:
            errors += [abs(v) for v in compare(item, best).axis_error_mm]
        except ContractError as error:
            if error.code != "axes_not_comparable":
                raise
            skipped += 1
    return CaseScore(len(ious), len(predicted) - len(ious), len(left), tuple(ious), tuple(errors), skipped)


def summarize(cases: Sequence[CaseScore]) -> dict:
    """Pooled counts over patients. No error range is derived here; that needs its own calibration patients."""
    tp, fp, fn = (sum(getattr(c, n) for c in cases) for n in ("true_positive", "false_positive", "false_negative"))
    errors = [e for c in cases for e in c.axis_errors_mm]
    ious = [v for c in cases for v in c.ious]
    return {"patients": len(cases), "true_positive": tp, "false_positive": fp, "false_negative": fn,
            "precision": tp / (tp + fp) if tp + fp else None, "recall": tp / (tp + fn) if tp + fn else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None,
            "mean_iou": float(np.mean(ious)) if ious else None,
            "size_mae_mm": float(np.mean(errors)) if errors else None,
            "axes_not_comparable": sum(c.axes_not_comparable for c in cases), "reliability": "not_computed"}
