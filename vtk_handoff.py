"""Pure BC-to-A handoff serializers for VTK.js (vtkImageData and vtkPolyData).

Converts validated mpr_volume.Volume and surface_points outputs into compact,
JSON-ready payloads matching VTK.js WebGL conventions without Streamlit or UI
dependencies:

- Volume.voxels has NumPy C-order shape (k, i, j) = (slices, rows, columns),
  so j (column) varies fastest.
- VTK.js vtkImageData flat scalar layout has VTK axis I varying fastest:
  flat_index = i_vtk + nx * (j_vtk + ny * k_vtk).
- Therefore mapping (i_vtk, j_vtk, k_vtk) = (j, i, k) preserves memory layout
  with zero transposition:
    dimensions = [columns, rows, slices]
    spacing    = [column_spacing_mm, row_spacing_mm, slice_spacing_mm]
    origin     = [origin_x, origin_y, origin_z]
    direction  = [*row_direction, *column_direction, *normal]  (column-major 3x3)
"""

from __future__ import annotations

import base64
from copy import deepcopy
import math

import numpy as np

from mpr_volume import Volume

VTK_IMAGE_DATA_SCHEMA = "pacs_vtk_image_data_v1"
VTK_SURFACE_POINTS_SCHEMA = "pacs_vtk_surface_points_v1"
COORDINATE_SYSTEM_LPS = "DICOM_LPS_MM"
_DTYPES = {
    "float32": np.dtype("<f4"),
    "int16": np.dtype("<i2"),
}


def volume_to_vtk_image_data(
    volume: Volume,
    *,
    dtype: str = "float32",
    include_scalars: bool = True,
) -> dict:
    """Serialize a validated mpr_volume.Volume into a VTK.js vtkImageData handoff dict."""
    if not isinstance(volume, Volume):
        raise TypeError("mpr_volume.build_volume이 반환한 Volume 객체가 필요합니다.")
    if dtype not in _DTYPES:
        raise ValueError("dtype은 'float32' 또는 'int16'이어야 합니다.")

    slices, rows, columns = (int(n) for n in volume.voxels.shape)
    dz, dr, dc = (float(s) for s in volume.spacing_mm)
    # VTK.js vtkImageData.setDirection expects a 9-element column-major matrix:
    # col 0 = I axis (column index j -> row_direction)
    # col 1 = J axis (row index i -> column_direction)
    # col 2 = K axis (slice index k -> normal)
    direction = [
        *(float(v) for v in volume.row_direction),
        *(float(v) for v in volume.column_direction),
        *(float(v) for v in volume.normal),
    ]
    vmin = float(volume.voxels.min())
    vmax = float(volume.voxels.max())
    if not (math.isfinite(vmin) and math.isfinite(vmax)):
        raise ValueError("볼륨 값 범위가 유한하지 않습니다.")

    np_dtype = _DTYPES[dtype]
    if dtype == "int16":
        if vmin < -32768.0 or vmax > 32767.0:
            raise ValueError("볼륨 값이 int16 범위(-32768..32767)를 벗어납니다. float32를 사용하세요.")
        cast = np.rint(volume.voxels).astype(np_dtype, copy=False)
    else:
        cast = volume.voxels.astype(np_dtype, copy=False)

    contiguous = np.ascontiguousarray(cast, dtype=np_dtype)
    scalars_b64 = base64.b64encode(contiguous.tobytes(order="C")).decode("ascii") if include_scalars else None
    return {
        "schema": VTK_IMAGE_DATA_SCHEMA,
        "coordinate_system": COORDINATE_SYSTEM_LPS,
        "dimensions": [columns, rows, slices],
        "spacing": [dc, dr, dz],
        "origin": [float(v) for v in volume.origin_mm],
        "direction": direction,
        "data_range": [vmin, vmax],
        "scalars_dtype": dtype,
        "scalars_endianness": "little",
        "scalars_length": int(contiguous.size),
        "scalars_b64": scalars_b64,
        "derivation": volume.derivation(handoff="vtk_image_data", scalars_dtype=dtype),
    }


def vtk_index_to_world(payload: dict, i_vtk: float, j_vtk: float, k_vtk: float) -> tuple[float, float, float]:
    """Reference VTK.js vtkImageData.indexToWorld([i_vtk, j_vtk, k_vtk]) using column-major direction."""
    if not isinstance(payload, dict) or payload.get("schema") != VTK_IMAGE_DATA_SCHEMA:
        raise ValueError("유효한 pacs_vtk_image_data_v1 payload가 필요합니다.")
    ox, oy, oz = payload["origin"]
    sx, sy, sz = payload["spacing"]
    d = payload["direction"]
    wx = ox + i_vtk * sx * d[0] + j_vtk * sy * d[3] + k_vtk * sz * d[6]
    wy = oy + i_vtk * sx * d[1] + j_vtk * sy * d[4] + k_vtk * sz * d[7]
    wz = oz + i_vtk * sx * d[2] + j_vtk * sy * d[5] + k_vtk * sz * d[8]
    return (float(wx), float(wy), float(wz))


def surface_points_to_vtk_polydata(surface: dict) -> dict:
    """Serialize mpr_volume.surface_points output into a VTK.js vtkPolyData points handoff dict."""
    if not isinstance(surface, dict) or "points_mm" not in surface or "derivation" not in surface:
        raise ValueError("mpr_volume.surface_points의 반환 사전을 전달해야 합니다.")
    points = np.asarray(surface["points_mm"], dtype=np.dtype("<f4"))
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError("points_mm는 유한한 (N, 3) 실수 배열이어야 합니다.")
    count = int(points.shape[0])
    if "count" in surface and int(surface["count"]) != count:
        raise ValueError("surface.count가 points_mm 행 개수와 다릅니다.")
    contiguous = np.ascontiguousarray(points, dtype=np.dtype("<f4"))
    if count > 0:
        mins = contiguous.min(axis=0)
        maxs = contiguous.max(axis=0)
        bounds_mm = [
            float(mins[0]), float(maxs[0]),
            float(mins[1]), float(maxs[1]),
            float(mins[2]), float(maxs[2]),
        ]
    else:
        bounds_mm = None
    return {
        "schema": VTK_SURFACE_POINTS_SCHEMA,
        "coordinate_system": COORDINATE_SYSTEM_LPS,
        "count": count,
        "threshold": float(surface["threshold"]),
        "points_dtype": "float32",
        "points_endianness": "little",
        "points_b64": base64.b64encode(contiguous.tobytes(order="C")).decode("ascii"),
        "bounds_mm": bounds_mm,
        "derivation": deepcopy(surface["derivation"]),
    }
