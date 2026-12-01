"""Axial slab MIP drawing guide and head-direction validation for dental panorama."""

from typing import Any

import numpy as np

from src.pacs.domains.imaging.mpr_volume import Volume
from plugins.contracts import ContractError

MIN_AXIAL_COSINE = 0.9
MAX_GUIDE_SLAB_MM = 30.0


def head_direction(volume: Volume) -> np.ndarray:
    """`up` across the slices. Only axial acquisitions have a defined drawing plane."""
    normal = np.array(volume.normal)
    if abs(normal[2]) < MIN_AXIAL_COSINE:
        raise ContractError("unsupported_orientation", "축상으로 촬영된 시리즈에서만 치열 곡선을 그릴 수 있습니다.")
    return normal if normal[2] > 0 else -normal


def guide(volume: Volume, index: Any, slab_mm: Any) -> dict:
    """Axial maximum projection to draw on, plus the pixel -> LPS mapping of its centre slice."""
    up = head_direction(volume)
    last = volume.voxels.shape[0] - 1
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index <= last:
        raise ContractError("invalid_value", f"index는 0~{last} 정수여야 합니다.")
    if isinstance(slab_mm, bool) or not isinstance(slab_mm, (int, float)) or not 0 <= slab_mm <= MAX_GUIDE_SLAB_MM:
        raise ContractError("invalid_value", f"slab_mm은 0~{MAX_GUIDE_SLAB_MM:g} 범위여야 합니다.")
    half = int(slab_mm / 2 / volume.spacing_mm[0] + 1e-9)
    low, high = max(0, index - half), min(last, index + half)
    affine = volume.affine()
    return {
        "pixels": volume.voxels[low:high + 1].max(axis=0),
        "row_spacing_mm": volume.spacing_mm[1],
        "column_spacing_mm": volume.spacing_mm[2],
        "derivation": volume.derivation(
            plane="axial",
            projection="maximum",
            interpolation="none",
            slice_index=index,
            slab_slices=[low, high],
        ),
        "index": index,
        "slice_count": last + 1,
        "origin_lps": (affine[:3, 0] * index + affine[:3, 3]).tolist(),
        "row_step_lps": affine[:3, 1].tolist(),
        "column_step_lps": affine[:3, 2].tolist(),
        "up": up.tolist(),
    }
