"""MIP-based automatic dental arch candidate extraction (#78 Phase 4).

Pure NumPy implementation with no AI library dependency. Extracts an ordered
patient right-to-left arch curve on an axial slab MIP plane and falls back
cleanly to manual drawing when the image lacks a valid arch structure.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np

from src.pacs.domains.imaging.mpr_volume import Volume
from plugins.contracts import ContractError, Vector3
from plugins.dental_panorama.cpr import ArchSpec, _catmull_rom, _crosses_itself
from plugins.dental_panorama.guide import guide

METHOD_VERSION = "mip_polar_v1"
MIN_NUM_POINTS = 5
MAX_NUM_POINTS = 21
MIN_SIGNAL_RANGE = 1e-3
MIN_FOREGROUND_PIXELS = 40
MIN_ANGULAR_SPAN_DEG = 50.0
MIN_BIN_COVERAGE = 0.55
MIN_ARCH_LENGTH_MM = 20.0
MIN_ARCH_WIDTH_MM = 12.0
NUM_ANGULAR_BINS = 25
CURVE_SUPPORT_RADIUS_MM = 3.0
MAX_UNSUPPORTED_SPAN_MM = 12.0
MIN_COUNTED_SPAN_MM = 4.0
MAX_TOTAL_UNSUPPORTED_MM = 16.0


class AutoArchUnavailable(ContractError):
    """Raised when an automatic arch candidate cannot be reliably extracted."""


@dataclass(frozen=True)
class AutoArchCandidate:
    control_points: tuple[Vector3, ...]
    pixel_points: tuple[tuple[float, float], ...]
    method: str
    bin_coverage: float
    arch_length_mm: float
    angular_span_deg: float
    foreground_pixels: int


def _plane_basis(up: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Orthonormal basis in the axial plane: e_x points patient left (+X), e_y points posterior (+Y)."""
    e_x = np.array([1.0, 0.0, 0.0], dtype=float)
    e_x = e_x - np.dot(e_x, up) * up
    norm_x = float(np.linalg.norm(e_x))
    if norm_x < 1e-6:
        raise AutoArchUnavailable("unsupported_orientation", "축상 평면의 좌우 축을 구할 수 없습니다.")
    e_x /= norm_x
    e_y = np.cross(up, e_x)
    e_y /= float(np.linalg.norm(e_y))
    if e_y[1] < 0:
        e_y = -e_y
    return e_x, e_y


def _weighted_quantile(values: np.ndarray, weights: np.ndarray, q: float) -> float:
    order = np.argsort(values)
    v = values[order]
    w = weights[order]
    cdf = np.cumsum(w)
    if cdf[-1] <= 0:
        return float(np.quantile(v, q))
    cdf = cdf / cdf[-1]
    return float(np.interp(q, cdf, v))


def _otsu_threshold(values: np.ndarray) -> float:
    hist, edges = np.histogram(values, bins=128)
    hist = hist.astype(float)
    total = hist.sum()
    if total <= 0:
        return float(values.max())
    centers = 0.5 * (edges[:-1] + edges[1:])
    weight1 = np.cumsum(hist)
    weight2 = total - weight1
    valid = (weight1 > 0) & (weight2 > 0)
    if not valid.any():
        return float(np.percentile(values, 85))
    mean1 = np.cumsum(hist * centers) / np.where(weight1 > 0, weight1, 1.0)
    mean2 = (np.cumsum((hist * centers)[::-1])[::-1] - hist * centers) / np.where(weight2 > 0, weight2, 1.0)
    variance = weight1 * weight2 * (mean1 - mean2) ** 2
    idx = int(np.argmax(np.where(valid, variance, -1.0)))
    return float(centers[idx])


def _extract_foreground(pixels: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    finite = np.isfinite(pixels)
    if not finite.any():
        raise AutoArchUnavailable("empty_image", "유효한 픽셀이 없어 자동 곡선을 추출할 수 없습니다. 수동으로 점을 찍어 주세요.")
    vals = pixels[finite].astype(float)
    lo = float(np.percentile(vals, 5))
    hi = float(np.percentile(vals, 99.5))
    if hi - lo < MIN_SIGNAL_RANGE:
        raise AutoArchUnavailable("empty_image", "영상 대비가 부족해 치열을 찾을 수 없습니다. 수동으로 점을 찍어 주세요.")

    # Combine Otsu and upper-tail threshold so bright teeth/bone stand out from background noise.
    otsu = _otsu_threshold(np.clip(vals, lo, hi))
    high_tail = float(np.percentile(vals, 88))
    threshold = max(otsu, lo + 0.35 * (hi - lo))
    if (vals >= high_tail).sum() >= MIN_FOREGROUND_PIXELS:
        threshold = max(threshold, min(high_tail, lo + 0.55 * (hi - lo)))

    mask = finite & (pixels >= threshold)
    # Reject images where almost everything is bright (uniform bright block or pure noise).
    if mask.mean() > 0.25:
        threshold = max(threshold, float(np.percentile(vals, 92)))
        mask = finite & (pixels >= threshold)
    if mask.mean() > 0.25 or int(mask.sum()) < MIN_FOREGROUND_PIXELS:
        raise AutoArchUnavailable("insufficient_arch", "치열 후보 영역을 찾지 못했습니다. 수동으로 점을 찍어 주세요.")

    # Spatial cohesion filter: a real dental arch is a connected ribbon, whereas random noise is scattered specks.
    padded = np.pad(mask.astype(np.int8), 1, mode="constant", constant_values=0)
    neighbors = (
        padded[:-2, :-2] + padded[:-2, 1:-1] + padded[:-2, 2:]
        + padded[1:-1, :-2] + padded[1:-1, 2:]
        + padded[2:, :-2] + padded[2:, 1:-1] + padded[2:, 2:]
    )
    cohesive = mask & (neighbors >= 3)
    if int(cohesive.sum()) < MIN_FOREGROUND_PIXELS or float(cohesive.sum()) / float(mask.sum()) < 0.50:
        raise AutoArchUnavailable("insufficient_arch", "배경 잡음이 커서 치열 윤곽을 분리할 수 없습니다. 수동으로 점을 찍어 주세요.")

    rows, cols = np.nonzero(cohesive)
    weights = np.clip(pixels[rows, cols].astype(float) - threshold, 0.0, hi - threshold) + 1e-6
    return rows.astype(float), cols.astype(float), weights


def _smooth_polar_radii(thetas: np.ndarray, radii: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Interpolate across missing-tooth gaps and lightly smooth radii along angle."""
    valid_idx = np.flatnonzero(valid)
    interp = np.interp(thetas, thetas[valid_idx], radii[valid_idx])
    # Fit a low-degree polynomial (degree 2 or 3 depending on bin count) blended with local Gaussian smoothing.
    deg = min(4, max(2, len(valid_idx) // 4))
    span = max(1e-6, float(thetas[-1] - thetas[0]))
    norm_t = (thetas - 0.5 * (thetas[0] + thetas[-1])) / (0.5 * span)
    coeffs = np.polyfit(norm_t[valid_idx], radii[valid_idx], deg=deg)
    poly_r = np.polyval(coeffs, norm_t)
    # Blend: preserve local arch shape where data exists, rely on smooth polynomial inside gaps.
    kernel = np.array([0.15, 0.2, 0.3, 0.2, 0.15])
    padded = np.pad(interp, 2, mode="edge")
    local = np.convolve(padded, kernel, mode="valid")
    return np.where(valid, 0.65 * local + 0.35 * poly_r, poly_r)


def _unsupported_spans_mm(
    curve: np.ndarray, foreground: np.ndarray, origin: np.ndarray, row_step: np.ndarray, col_step: np.ndarray,
) -> np.ndarray:
    """Measure contiguous curve runs more than the support radius from cohesive foreground."""
    row_mm, col_mm = float(np.linalg.norm(row_step)), float(np.linalg.norm(col_step))
    relative = curve - origin
    rows = relative @ row_step / row_mm**2
    cols = relative @ col_step / col_mm**2
    row_radius, col_radius = CURVE_SUPPORT_RADIUS_MM / row_mm, CURVE_SUPPORT_RADIUS_MM / col_mm
    height, width = foreground.shape
    supported = np.zeros(len(curve), dtype=bool)
    for index, (row, col) in enumerate(zip(rows, cols)):
        top, bottom = max(0, math.ceil(row - row_radius)), min(height, math.floor(row + row_radius) + 1)
        left, right = max(0, math.ceil(col - col_radius)), min(width, math.floor(col + col_radius) + 1)
        if top >= bottom or left >= right:
            continue
        dy = (np.arange(top, bottom) - row) * row_mm
        dx = (np.arange(left, right) - col) * col_mm
        nearby = dy[:, None] ** 2 + dx[None, :] ** 2 <= CURVE_SUPPORT_RADIUS_MM**2
        supported[index] = np.any(foreground[top:bottom, left:right] & nearby)

    distance = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(curve, axis=0), axis=1))]
    transitions = np.flatnonzero(np.diff(np.r_[False, ~supported, False]))
    return distance[transitions[1::2] - 1] - distance[transitions[::2]]


def extract_arch_from_guide(guide_data: dict[str, Any], num_points: int = 9) -> AutoArchCandidate:
    """Extract a right-to-left dental arch candidate from a `plugin.guide` dict."""
    if isinstance(num_points, bool) or not isinstance(num_points, int) or not MIN_NUM_POINTS <= num_points <= MAX_NUM_POINTS:
        raise ContractError("invalid_value", f"num_points는 {MIN_NUM_POINTS}~{MAX_NUM_POINTS} 정수여야 합니다.")

    pixels = np.asarray(guide_data["pixels"], dtype=float)
    origin = np.asarray(guide_data["origin_lps"], dtype=float)
    row_step = np.asarray(guide_data["row_step_lps"], dtype=float)
    col_step = np.asarray(guide_data["column_step_lps"], dtype=float)
    up = np.asarray(guide_data["up"], dtype=float)
    up = up / float(np.linalg.norm(up))
    e_x, e_y = _plane_basis(up)

    rows, cols, weights = _extract_foreground(pixels)
    # Map foreground pixels to 3D LPS on the guide plane, then 2D plane coordinates (x: right->left, y: ant->post).
    pts_3d = origin[None, :] + rows[:, None] * row_step[None, :] + cols[:, None] * col_step[None, :]
    rel = pts_3d - origin[None, :]
    xs = rel @ e_x
    ys = rel @ e_y

    # Filter extreme spatial outliers (e.g. isolated corner artifacts).
    x_lo, x_hi = _weighted_quantile(xs, weights, 0.02), _weighted_quantile(xs, weights, 0.98)
    y_lo, y_hi = _weighted_quantile(ys, weights, 0.02), _weighted_quantile(ys, weights, 0.98)
    in_box = (xs >= x_lo - 5.0) & (xs <= x_hi + 5.0) & (ys >= y_lo - 5.0) & (ys <= y_hi + 5.0)
    xs, ys, weights = xs[in_box], ys[in_box], weights[in_box]
    if len(xs) < MIN_FOREGROUND_PIXELS:
        raise AutoArchUnavailable("insufficient_arch", "치열 영역이 너무 작아 자동 추출에 실패했습니다. 수동으로 점을 찍어 주세요.")

    width_mm = float(np.percentile(xs, 95) - np.percentile(xs, 5))
    if width_mm < MIN_ARCH_WIDTH_MM:
        raise AutoArchUnavailable("insufficient_arch", "치열 폭이 너무 좁아 자동 추출에 실패했습니다. 수동으로 점을 찍어 주세요.")

    # Place polar origin posteriorly along the arch midline so theta=0 points anteriorly (-e_y).
    cx = _weighted_quantile(xs, weights, 0.5)
    y_ant = float(np.percentile(ys, 5))
    y_post = float(np.percentile(ys, 95))
    cy_post = y_post + 0.15 * max(5.0, y_post - y_ant)

    dx = xs - cx
    dy = cy_post - ys   # positive toward anterior
    thetas = np.arctan2(dx, dy)
    radii = np.hypot(dx, dy)

    t_low = _weighted_quantile(thetas, weights, 0.03)
    t_high = _weighted_quantile(thetas, weights, 0.97)
    span_deg = math.degrees(t_high - t_low)
    if span_deg < MIN_ANGULAR_SPAN_DEG:
        raise AutoArchUnavailable("insufficient_arch", "치열 각도 범위가 충분하지 않아 자동 추출에 실패했습니다. 수동으로 점을 찍어 주세요.")

    edges = np.linspace(t_low, t_high, NUM_ANGULAR_BINS + 1)
    bin_centers = 0.5 * (edges[:-1] + edges[1:])
    bin_radii = np.full(NUM_ANGULAR_BINS, np.nan)
    valid_bins = np.zeros(NUM_ANGULAR_BINS, dtype=bool)
    bin_spreads: list[float] = []

    for b in range(NUM_ANGULAR_BINS):
        in_bin = (thetas >= edges[b]) & (thetas <= edges[b + 1] if b == NUM_ANGULAR_BINS - 1 else thetas < edges[b + 1])
        if int(in_bin.sum()) < 2:
            continue
        r_bin = radii[in_bin]
        w_bin = weights[in_bin]
        r_med = _weighted_quantile(r_bin, w_bin, 0.5)
        # Trim radial outliers inside the bin (e.g., stray metal streak or spine pixel).
        mad = float(np.median(np.abs(r_bin - r_med)))
        keep = np.abs(r_bin - r_med) <= max(4.0, 2.5 * mad)
        r_kept, w_kept = r_bin[keep], w_bin[keep]
        bin_radii[b] = float(np.average(r_kept, weights=w_kept))
        valid_bins[b] = True
        if len(r_kept) >= 3:
            bin_spreads.append(float(np.std(r_kept)))

    coverage = float(valid_bins.mean())
    if coverage < MIN_BIN_COVERAGE or int(valid_bins.sum()) < 5:
        raise AutoArchUnavailable("insufficient_arch", "치열 윤곽이 불연속해 자동 추출에 실패했습니다. 수동으로 점을 찍어 주세요.")

    # Reject diffuse blobs / noise clouds whose radial scatter is comparable to the arch radius.
    median_radius = float(np.nanmedian(bin_radii[valid_bins]))
    if bin_spreads and float(np.median(bin_spreads)) > 0.35 * max(1.0, median_radius):
        raise AutoArchUnavailable("insufficient_arch", "배경 잡음이 커서 치열을 분리할 수 없습니다. 수동으로 점을 찍어 주세요.")

    smooth_r = _smooth_polar_radii(bin_centers, bin_radii, valid_bins)
    if not np.isfinite(smooth_r).all() or (smooth_r <= 2.0).any():
        raise AutoArchUnavailable("invalid_candidate", "추출된 곡선이 유효하지 않습니다. 수동으로 점을 찍어 주세요.")

    # Sample `num_points` evenly by arc length along the smoothed polar curve (right -> left).
    curve_x = cx + smooth_r * np.sin(bin_centers)
    curve_y = cy_post - smooth_r * np.cos(bin_centers)
    poly_2d = np.column_stack((curve_x, curve_y))
    seg_len = np.linalg.norm(np.diff(poly_2d, axis=0), axis=1)
    arc_s = np.concatenate(([0.0], np.cumsum(seg_len)))
    total_len = float(arc_s[-1])
    if total_len < MIN_ARCH_LENGTH_MM:
        raise AutoArchUnavailable("insufficient_arch", "추출된 치열 길이가 너무 짧습니다. 수동으로 점을 찍어 주세요.")

    sample_s = np.linspace(0.0, total_len, num_points)
    sx = np.interp(sample_s, arc_s, curve_x)
    sy = np.interp(sample_s, arc_s, curve_y)

    # Convert 2D plane coordinates back to 3D LPS and guide pixel coordinates.
    pts_lps = origin[None, :] + sx[:, None] * e_x[None, :] + sy[:, None] * e_y[None, :]
    # Ensure patient right-to-left order (-X to +X).
    if pts_lps[0, 0] > pts_lps[-1, 0]:
        pts_lps = pts_lps[::-1]

    row_norm2 = float(np.dot(row_step, row_step))
    col_norm2 = float(np.dot(col_step, col_step))
    height_px, width_px = pixels.shape
    pixel_pts: list[tuple[float, float]] = []
    for p in pts_lps:
        d = p - origin
        r_px = float(np.dot(d, row_step) / row_norm2)
        c_px = float(np.dot(d, col_step) / col_norm2)
        if not (-0.5 <= r_px <= height_px - 0.5 and -0.5 <= c_px <= width_px - 0.5):
            raise AutoArchUnavailable("invalid_candidate", "추출된 곡선이 영상 범위를 벗어납니다. 수동으로 점을 찍어 주세요.")
        pixel_pts.append((r_px, c_px))

    control_points = tuple((float(p[0]), float(p[1]), float(p[2])) for p in pts_lps)
    # Validate candidate against ArchSpec and self-intersection rules before returning.
    try:
        spec = ArchSpec(
            control_points=control_points,
            above_mm=10.0,
            below_mm=10.0,
            up=(float(up[0]), float(up[1]), float(up[2])),
            step_mm=0.5,
            thickness_mm=0.0,
            mode="single",
        )
        dense = _catmull_rom(np.array(spec.control_points), 0.25)
        if _crosses_itself(dense, up):
            raise AutoArchUnavailable("invalid_candidate", "추출된 곡선이 교차합니다. 수동으로 점을 찍어 주세요.")
        foreground = np.zeros(pixels.shape, dtype=bool)
        foreground[rows.astype(int), cols.astype(int)] = True
        unsupported = _unsupported_spans_mm(dense, foreground, origin, row_step, col_step)
        if np.any(unsupported > MAX_UNSUPPORTED_SPAN_MM) or (
            unsupported[unsupported >= MIN_COUNTED_SPAN_MM].sum() > MAX_TOTAL_UNSUPPORTED_MM
        ):
            raise AutoArchUnavailable(
                "invalid_candidate", "밝은 구조와 떨어진 곡선 구간이 길어 자동 추출을 사용할 수 없습니다. 수동으로 점을 찍어 주세요.",
            )
    except AutoArchUnavailable:
        raise
    except ContractError as err:
        raise AutoArchUnavailable("invalid_candidate", f"추출된 곡선이 유효하지 않습니다({err.code}). 수동으로 점을 찍어 주세요.") from None

    return AutoArchCandidate(
        control_points=control_points,
        pixel_points=tuple(pixel_pts),
        method=METHOD_VERSION,
        bin_coverage=coverage,
        arch_length_mm=total_len,
        angular_span_deg=span_deg,
        foreground_pixels=int(len(xs)),
    )


def extract_arch_curve(volume: Volume, index: Any, slab_mm: Any, num_points: int = 9) -> AutoArchCandidate:
    """Convenience entry point: compute axial slab MIP guide and extract candidate arch curve."""
    return extract_arch_from_guide(guide(volume, index, slab_mm), num_points=num_points)
