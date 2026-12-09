"""Pure BC-to-A handoff serializers and storage loader for VTK.js (vtkImageData & vtkPolyData).

Converts validated mpr_volume.Volume, surface_points, and 2D MPR/MIP slice outputs
into compact, JSON-ready payloads matching VTK.js WebGL2 conventions:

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
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import BytesIO
import math
import json
from itertools import chain
from pathlib import Path
from struct import pack
from typing import TypeGuard
import zlib

import numpy as np
from PIL import Image

from src.pacs.domains.imaging import mpr_volume
from src.pacs.domains.imaging.mpr_volume import Volume, VolumeSlice

VTK_IMAGE_DATA_SCHEMA = "pacs_vtk_image_data_v1"
VTK_SURFACE_POINTS_SCHEMA = "pacs_vtk_surface_points_v1"
VTK_FALLBACK_SLICE_SCHEMA = "pacs_vtk_fallback_slice_v1"
COORDINATE_SYSTEM_LPS = "DICOM_LPS_MM"
MAX_SERIES_SLICES = 512
_DTYPES = {
    "float32": np.dtype("<f4"),
    "int16": np.dtype("<i2"),
}


def _is_finite_real(value) -> TypeGuard[int | float | np.integer | np.floating]:
    try:
        return (isinstance(value, (int, float, np.integer, np.floating))
                and not isinstance(value, (bool, np.bool_))
                and math.isfinite(float(value)))
    except OverflowError:
        return False


def volume_to_vtk_image_data(
    volume: Volume,
    *,
    dtype: str = "float32",
    include_scalars: bool = True,
) -> dict:
    """Serialize a validated mpr_volume.Volume into a VTK.js vtkImageData handoff dict."""
    if not isinstance(volume, Volume):
        raise TypeError("mpr_volume.build_volume이 반환한 Volume 객체가 필요합니다.")
    if not isinstance(dtype, str) or dtype not in _DTYPES:
        raise ValueError("dtype은 'float32' 또는 'int16'이어야 합니다.")
    if type(include_scalars) is not bool:
        raise ValueError("include_scalars는 bool이어야 합니다.")
    if volume.voxels.ndim != 3 or volume.voxels.size == 0:
        raise ValueError("비어 있거나 3차원이 아닌 볼륨은 직렬화할 수 없습니다.")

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
    if not all(math.isfinite(v) for v in (dz, dr, dc, *volume.origin_mm, *direction)):
        raise ValueError("볼륨 공간 메타데이터에 유한하지 않은 값이 있습니다.")

    vmin = float(volume.voxels.min())
    vmax = float(volume.voxels.max())
    if not (math.isfinite(vmin) and math.isfinite(vmax)):
        raise ValueError("볼륨 값 범위가 유한하지 않습니다.")

    np_dtype = _DTYPES[dtype]
    if dtype == "int16":
        if vmin < -32768.0 or vmax > 32767.0:
            raise ValueError("볼륨 값이 int16 범위(-32768..32767)를 벗어납니다. float32를 사용하세요.")
    else:
        float32_max = float(np.finfo(np_dtype).max)
        if vmin < -float32_max or vmax > float32_max:
            raise ValueError("볼륨 값이 float32 범위를 벗어납니다. 3D 대신 서버 2D 단면을 사용하세요.")
    scalars_b64 = None
    if include_scalars:
        values = np.rint(volume.voxels) if dtype == "int16" else volume.voxels
        contiguous = np.ascontiguousarray(values, dtype=np_dtype)
        scalars_b64 = base64.b64encode(contiguous.tobytes()).decode("ascii")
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
        "scalars_length": int(volume.voxels.size),
        "scalars_b64": scalars_b64,
        "derivation": volume.derivation(handoff="vtk_image_data", scalars_dtype=dtype),
    }


def vtk_index_to_world(payload: dict, i_vtk: float, j_vtk: float, k_vtk: float) -> tuple[float, float, float]:
    """Reference VTK.js vtkImageData.indexToWorld([i_vtk, j_vtk, k_vtk]) using column-major direction."""
    if not isinstance(payload, dict) or payload.get("schema") != VTK_IMAGE_DATA_SCHEMA:
        raise ValueError("유효한 pacs_vtk_image_data_v1 payload가 필요합니다.")
    if not all(_is_finite_real(v) for v in (i_vtk, j_vtk, k_vtk)):
        raise ValueError("VTK 인덱스는 유한한 실수여야 합니다.")
    origin, spacing, d = payload.get("origin"), payload.get("spacing"), payload.get("direction")
    if (not isinstance(origin, list) or len(origin) != 3
            or not isinstance(spacing, list) or len(spacing) != 3
            or not isinstance(d, list) or len(d) != 9
            or not all(_is_finite_real(v) for v in (*origin, *spacing, *d))):
        raise ValueError("VTK 공간 정보(origin, spacing, direction) 형식이 올바르지 않습니다.")
    ox, oy, oz = origin
    sx, sy, sz = spacing
    wx = ox + i_vtk * sx * d[0] + j_vtk * sy * d[3] + k_vtk * sz * d[6]
    wy = oy + i_vtk * sx * d[1] + j_vtk * sy * d[4] + k_vtk * sz * d[7]
    wz = oz + i_vtk * sx * d[2] + j_vtk * sy * d[5] + k_vtk * sz * d[8]
    return (float(wx), float(wy), float(wz))


def surface_points_to_vtk_polydata(surface: dict) -> dict:
    """Serialize mpr_volume.surface_points output into a VTK.js vtkPolyData points handoff dict."""
    if (not isinstance(surface, dict) or "points_mm" not in surface
            or "derivation" not in surface or not _is_finite_real(surface.get("threshold"))):
        raise ValueError("mpr_volume.surface_points의 반환 사전을 전달해야 합니다.")
    points = np.asarray(surface["points_mm"], dtype=np.dtype("<f4"))
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError("points_mm는 유한한 (N, 3) 실수 배열이어야 합니다.")
    count = int(points.shape[0])
    if "count" in surface and (type(surface["count"]) is not int or surface["count"] != count):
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


def slice_to_2d_fallback(
    slice_result: dict,
    *,
    center: float | None = None,
    width: float | None = None,
    inverted: bool = False,
) -> dict:
    """Convert an mpr_volume 2D slice (orthogonal, oblique, or MIP) to PNG bytes for WebGL fallback."""
    from src.pacs.domains.dicom.dicom_input import display_values

    if not isinstance(slice_result, dict) or "pixels" not in slice_result or "derivation" not in slice_result:
        raise ValueError("mpr_volume 단면 반환 사전이 필요합니다.")
    pixels = np.asarray(slice_result["pixels"], dtype=np.float64)
    if pixels.ndim != 2 or pixels.size == 0:
        raise ValueError("2차원 단면 픽셀 배열이 필요합니다.")
    finite_mask = np.isfinite(pixels)
    if not finite_mask.any():
        raise ValueError("표시할 유한 픽셀이 없는 단면입니다.")
    fill = float(pixels[finite_mask].min())
    safe_pixels = np.where(finite_mask, pixels, fill)
    display_u8, mapping = display_values(safe_pixels, center, width, bool(inverted))
    # Outside-volume oblique samples stay black (0) so they never look like tissue.
    display_u8 = np.where(finite_mask, display_u8, 0).astype(np.uint8)
    rgb = np.stack([display_u8] * 3, axis=-1)
    stream = BytesIO()
    Image.fromarray(rgb, mode="RGB").save(stream, format="PNG")
    return {
        "schema": VTK_FALLBACK_SLICE_SCHEMA,
        "width": int(pixels.shape[1]),
        "height": int(pixels.shape[0]),
        "row_spacing_mm": float(slice_result["row_spacing_mm"]),
        "column_spacing_mm": float(slice_result["column_spacing_mm"]),
        "png_b64": base64.b64encode(stream.getvalue()).decode("ascii"),
        "display_mapping": {
            "method": mapping.method,
            "center": mapping.center,
            "width": mapping.width,
            "inverted": mapping.inverted,
            "version": mapping.version,
        },
        "derivation": deepcopy(slice_result["derivation"]),
    }


def _finite_real_list(value, expected_len: int) -> list[float] | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes)):
        return None
    try:
        items = list(value)
    except TypeError:
        return None
    if len(items) != expected_len:
        return None
    result: list[float] = []
    for item in items:
        try:
            fval = float(item)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(fval):
            return None
        result.append(fval)
    return result


def _extract_enhanced_multiframe_geometry(raw: bytes, frame_count: int) -> dict:
    """Extract Enhanced DICOM Per-Frame / Shared Functional Groups geometry when present."""
    import pydicom

    info: dict = {
        "per_frame_positions": None,
        "per_frame_orientations": None,
        "per_frame_pixel_spacings": None,
        "per_frame_error": None,
        "shared_orientation": None,
        "shared_pixel_spacing": None,
        "shared_spacing_between_slices": None,
        "shared_slice_thickness": None,
    }
    try:
        ds = pydicom.dcmread(BytesIO(raw), stop_before_pixels=True)
    except Exception:
        return info

    per_frame = getattr(ds, "PerFrameFunctionalGroupsSequence", None)
    if per_frame is not None:
        if len(per_frame) != frame_count:
            info["per_frame_error"] = "PerFrameFunctionalGroupsSequence 항목 수가 프레임 수와 일치하지 않습니다."
        else:
            positions: list[list[float]] = []
            orientations: list[list[float] | None] = []
            pixel_spacings: list[list[float] | None] = []
            for fg in per_frame:
                plane_pos_seq = getattr(fg, "PlanePositionSequence", None)
                if not plane_pos_seq:
                    info["per_frame_error"] = (
                        "PerFrameFunctionalGroupsSequence의 일부 프레임에 PlanePositionSequence가 누락되었습니다."
                    )
                    positions = []
                    break
                ipp = _finite_real_list(getattr(plane_pos_seq[0], "ImagePositionPatient", None), 3)
                if ipp is None:
                    info["per_frame_error"] = (
                        "PerFrameFunctionalGroupsSequence의 일부 프레임에 유효한 ImagePositionPatient가 없습니다."
                    )
                    positions = []
                    break
                positions.append(ipp)

                ori_seq = getattr(fg, "PlaneOrientationSequence", None)
                if ori_seq:
                    fg_ori = _finite_real_list(getattr(ori_seq[0], "ImageOrientationPatient", None), 6)
                    if fg_ori is None:
                        info["per_frame_error"] = (
                            "PerFrameFunctionalGroupsSequence의 PlaneOrientationSequence 형식이 잘못되었습니다."
                        )
                        positions = []
                        break
                    orientations.append(fg_ori)
                else:
                    orientations.append(None)

                pm_seq = getattr(fg, "PixelMeasuresSequence", None)
                if pm_seq and getattr(pm_seq[0], "PixelSpacing", None) is not None:
                    fg_ps = _finite_real_list(getattr(pm_seq[0], "PixelSpacing", None), 2)
                    if fg_ps is None:
                        info["per_frame_error"] = (
                            "PerFrameFunctionalGroupsSequence의 PixelMeasuresSequence(PixelSpacing) 형식이 잘못되었습니다."
                        )
                        positions = []
                        break
                    pixel_spacings.append(fg_ps)
                else:
                    pixel_spacings.append(None)

            if not info["per_frame_error"] and len(positions) == frame_count:
                info["per_frame_positions"] = positions
                info["per_frame_orientations"] = orientations
                info["per_frame_pixel_spacings"] = pixel_spacings

    shared = getattr(ds, "SharedFunctionalGroupsSequence", None)
    if shared:
        s0 = shared[0]
        ori_seq = getattr(s0, "PlaneOrientationSequence", None)
        if ori_seq:
            info["shared_orientation"] = _finite_real_list(
                getattr(ori_seq[0], "ImageOrientationPatient", None), 6,
            )
        pm_seq = getattr(s0, "PixelMeasuresSequence", None)
        if pm_seq:
            pm = pm_seq[0]
            info["shared_pixel_spacing"] = _finite_real_list(getattr(pm, "PixelSpacing", None), 2)
            sbs = getattr(pm, "SpacingBetweenSlices", None)
            if sbs is not None:
                try:
                    fval = float(sbs)
                    if math.isfinite(fval):
                        info["shared_spacing_between_slices"] = fval
                except (TypeError, ValueError):
                    pass
            st = getattr(pm, "SliceThickness", None)
            if st is not None:
                try:
                    fval = float(st)
                    if math.isfinite(fval):
                        info["shared_slice_thickness"] = fval
                except (TypeError, ValueError):
                    pass

    return info


def _display_grid(first, count, allow_reduced, *, original_resolution=False):
    rows, cols = first.rows, first.columns
    shape = (rows, cols)
    if allow_reduced and not original_resolution:
        factor = 1
        while count * math.prod(shape) > mpr_volume.MAX_VOLUME_VOXELS:
            factor += 1
            shape = tuple(max(min(2, size), math.ceil(size / factor)) for size in (rows, cols))
            if shape == tuple(min(2, size) for size in (rows, cols)):
                break
    mpr_volume.validate_volume_size(count, *shape, original_resolution=original_resolution)
    if shape == (rows, cols):
        return None, {}
    step = tuple((size - 1) / (target - 1) if target > 1 else 1.0
                 for size, target in zip((rows, cols), shape))
    return shape, {"source_pixel_step": [step[1], step[0]], "source_dimensions": [cols, rows, count]}


def _resize_plane(item, shape, first_shape):
    from src.pacs.domains.dicom.dicom_input import DicomInvalidValueError, DicomUnsupportedError

    if (item.rows, item.columns) != first_shape:
        raise DicomInvalidValueError("슬라이스 크기가 서로 다릅니다.")
    if item.stored_pixels.ndim != 2:
        raise DicomUnsupportedError("컬러 영상으로는 볼륨을 만들지 않습니다.")
    pixels = item.stored_pixels
    steps = []
    # Include both pixel-center endpoints, so changing view resolution preserves the LPS extent.
    for axis, (size, target) in enumerate(zip(first_shape, shape)):
        steps.append((size - 1) / (target - 1) if target > 1 else 1.0)
        if target != size:
            at = np.linspace(0, size - 1, target)
            lo = at.astype(int)
            fraction = (at - lo).reshape((-1, 1) if axis == 0 else (1, -1))
            start = np.take(pixels, lo, axis=axis)
            end = np.take(pixels, np.minimum(lo + 1, size - 1), axis=axis)
            pixels = start * (1 - fraction) + end * fraction
    geom = dict(item.plane_geometry or {})
    if geom.get("pixel_spacing") is not None:
        geom["pixel_spacing"] = [value * step for value, step in zip(geom["pixel_spacing"], steps)]
    return VolumeSlice(pixels.astype(np.float32, copy=False), *shape,
                       item.series_uid, item.sop_class_uid, item.sop_uid, item.frame_index,
                       item.source_id, item.rescale_slope, item.rescale_intercept, geom)


def _volume_slice(item, geometry):
    return VolumeSlice(item.stored_pixels, item.rows, item.columns, item.series_uid,
                       item.sop_class_uid, item.sop_uid, item.frame_index, item.source_id,
                       item.rescale_slope, item.rescale_intercept, geometry)


def _expand_multiframe_slices(
    name: str, raw: bytes, frame_count: int, max_slices: int, *,
    allow_reduced=False, original_resolution=False,
) -> tuple[list, dict]:
    from src.pacs.domains.dicom.dicom_input import DicomInvalidValueError, read_dicom_frames
    from src.pacs.domains.imaging.mpr_volume import ORIENTATION_TOLERANCE

    if frame_count > max_slices:
        raise ValueError(f"시리즈 슬라이스 수가 상한({max_slices}장)을 초과합니다.")
    decoded = read_dicom_frames(name, raw, frame_count)
    first = next(decoded)
    shape, sampling = _display_grid(first, frame_count, allow_reduced, original_resolution=original_resolution)
    frames = chain((first,), decoded)
    enhanced = _extract_enhanced_multiframe_geometry(raw, frame_count)
    if enhanced["per_frame_error"]:
        raise DicomInvalidValueError(enhanced["per_frame_error"])

    base_geom = first.plane_geometry or {}

    def place_frame(item, geom):
        located = _volume_slice(item, geom)
        return _resize_plane(located, shape, (first.rows, first.columns)) if shape else located
    top_ori = base_geom.get("image_orientation_patient")
    shared_ori = enhanced["shared_orientation"]
    if top_ori is not None and shared_ori is not None:
        if not np.allclose(top_ori, shared_ori, atol=ORIENTATION_TOLERANCE, rtol=0):
            raise DicomInvalidValueError(
                "최상위 ImageOrientationPatient와 SharedFunctionalGroupsSequence 방향이 일치하지 않습니다."
            )
    ori = top_ori or shared_ori

    top_ps = base_geom.get("pixel_spacing")
    shared_ps = enhanced["shared_pixel_spacing"]
    if top_ps is not None and shared_ps is not None:
        if not np.allclose(top_ps, shared_ps, atol=1e-6, rtol=0):
            raise DicomInvalidValueError(
                "최상위 PixelSpacing과 SharedFunctionalGroupsSequence 간격이 일치하지 않습니다."
            )
    pixel_spacing = top_ps or shared_ps

    per_frame_positions = enhanced["per_frame_positions"]
    if per_frame_positions is not None:
        pf_oris = enhanced["per_frame_orientations"] or [None] * frame_count
        pf_pss = enhanced["per_frame_pixel_spacings"] or [None] * frame_count
        expanded = []
        for k, item in enumerate(frames):
            geom = deepcopy(item.plane_geometry or {})
            geom["image_position_patient"] = per_frame_positions[k]
            per_frame_ori = pf_oris[k]
            frame_ori = per_frame_ori or ori
            if frame_ori is None:
                raise DicomInvalidValueError(
                    "다중 프레임 볼륨 재구성에 필요한 방향(ImageOrientationPatient)이 없습니다."
                )
            if top_ori is not None and per_frame_ori is not None:
                if not np.allclose(top_ori, per_frame_ori, atol=ORIENTATION_TOLERANCE, rtol=0):
                    raise DicomInvalidValueError(
                        "프레임별 ImageOrientationPatient가 최상위 방향과 일치하지 않습니다."
                    )
            geom["image_orientation_patient"] = list(frame_ori)
            per_frame_ps = pf_pss[k]
            frame_ps = per_frame_ps or pixel_spacing
            if top_ps is not None and per_frame_ps is not None:
                if not np.allclose(top_ps, per_frame_ps, atol=1e-6, rtol=0):
                    raise DicomInvalidValueError(
                        "프레임별 PixelSpacing이 최상위 간격과 일치하지 않습니다."
                    )
            if frame_ps is not None:
                geom["pixel_spacing"] = list(frame_ps)
            expanded.append(place_frame(item, geom))
        return expanded, {"z_spacing_source": "per_frame_position", "z_spacing_verified": True, **sampling}

    pos = base_geom.get("image_position_patient")
    sbs = base_geom.get("spacing_between_slices")
    if not (_is_finite_real(sbs) and float(sbs) > 0):
        sbs = enhanced["shared_spacing_between_slices"]
    st = base_geom.get("slice_thickness")
    if not (_is_finite_real(st) and float(st) > 0):
        st = enhanced["shared_slice_thickness"]

    if _is_finite_real(sbs) and float(sbs) > 0:
        dz = float(sbs)
        z_meta = {
            "z_spacing_source": "spacing_between_slices_assumed_normal",
            "z_spacing_verified": False,
        }
    elif _is_finite_real(st) and float(st) > 0:
        dz = float(st)
        z_meta = {"z_spacing_source": "slice_thickness_fallback", "z_spacing_verified": False}
    else:
        dz = None
        z_meta = {}

    if pos is None or ori is None or dz is None:
        raise DicomInvalidValueError(
            "다중 프레임 볼륨 재구성에 필요한 위치/방향 또는 슬라이스 간격(PerFrameFunctionalGroups/SpacingBetweenSlices/SliceThickness)이 없습니다."
        )
    row_dir = np.asarray(ori[:3], dtype=np.float64)
    col_dir = np.asarray(ori[3:], dtype=np.float64)
    normal = np.cross(row_dir, col_dir)
    base_pos = np.asarray(pos, dtype=np.float64)
    expanded = []
    for k, item in enumerate(frames):
        geom = deepcopy(item.plane_geometry or {})
        geom["image_position_patient"] = [float(v) for v in (base_pos + k * dz * normal)]
        if geom.get("image_orientation_patient") is None:
            geom["image_orientation_patient"] = list(ori)
        if geom.get("pixel_spacing") is None and pixel_spacing is not None:
            geom["pixel_spacing"] = list(pixel_spacing)
        expanded.append(place_frame(item, geom))
    return expanded, z_meta | sampling


def _verified_series_instances(project_id, session, selected, series_uid, max_slices):
    from src.pacs.domains.dicom.dicom_instance_store import DicomInstanceConflict, list_series_instances
    from src.pacs.domains.study.patient_study_store import get_study
    from src.pacs.shared.patient_study_identity import validate_study_patient

    if type(max_slices) is not int or not 2 <= max_slices <= MAX_SERIES_SLICES:
        raise ValueError(f"max_slices는 2 이상 {MAX_SERIES_SLICES} 이하의 정수여야 합니다.")

    validate_study_patient(get_study(project_id, session, selected.study_id), selected)
    instances = []
    token = ""
    seen_tokens: set[str] = set()
    while True:
        page, next_token = list_series_instances(project_id, session, selected.study_id, series_uid, page_token=token)
        instances.extend(page)
        if len(instances) > max_slices:
            raise ValueError(f"시리즈 슬라이스 수가 상한({max_slices}장)을 초과합니다.")
        if not next_token:
            break
        if next_token in seen_tokens:
            raise ValueError("시리즈 목록 페이지 토큰이 반복됐습니다.")
        seen_tokens.add(next_token)
        token = next_token

    if any(
        (item.metadata.patient, item.metadata.study_uid, item.metadata.series_uid)
        != (selected.patient, selected.study_id, series_uid)
        for item in instances
    ):
        raise DicomInstanceConflict("선택한 환자와 검사, 시리즈가 원본과 일치하지 않습니다.")
    return instances


def load_native_stack_order(project_id, session, root, selected, series_uid):
    from src.pacs.domains.dicom.dicom_input import storage_stack_plane
    from src.pacs.domains.dicom.dicom_instance_store import read_registered_dicom_original
    from src.pacs.domains.imaging.mpr_volume import order_volume_planes

    instances = _verified_series_instances(project_id, session, selected, series_uid, MAX_SERIES_SLICES)
    if len(instances) < 2 or any(item.metadata.frame_count != 1 for item in instances):
        return []
    if len({item.metadata.sop_class_uid for item in instances}) != 1:
        return []

    def geometry(inst):
        plane = None

        def read_metadata(raw):
            nonlocal plane
            metadata, plane = storage_stack_plane(raw)
            return metadata

        read_registered_dicom_original(root, session, inst, read_metadata)
        return plane

    with ThreadPoolExecutor(max_workers=min(8, len(instances))) as pool:
        planes = list(pool.map(geometry, instances))
    order, *_ = order_volume_planes(planes, require_uniform_spacing=False)
    return [instances[index] for index in order]


def load_series_volume_with_meta(
    project_id: str, session, root: Path, selected, series_uid: str, *, max_slices: int = MAX_SERIES_SLICES,
    allow_reduced: bool = False, original_resolution: bool = False,
) -> tuple[Volume, int, dict]:
    """Reopen an owner-verified series and reconstruct a checked volume."""
    from src.pacs.domains.dicom.dicom_input import (
        DicomInvalidValueError, read_dicom, storage_metadata_multiframe,
    )
    from src.pacs.domains.dicom.dicom_instance_store import DicomMetadata, read_registered_dicom_original
    from src.pacs.shared.patient_study_identity import PatientIdentity
    from src.pacs.domains.imaging.mpr_volume import build_volume

    instances = _verified_series_instances(project_id, session, selected, series_uid, max_slices)

    if len(instances) == 1 and getattr(instances[0].metadata, "frame_count", 1) >= 2:
        inst = instances[0]
        if inst.metadata.frame_count > max_slices:
            raise ValueError(f"시리즈 슬라이스 수가 상한({max_slices}장)을 초과합니다.")
        raw = read_registered_dicom_original(root, session, inst, storage_metadata_multiframe)
        slices, z_meta = _expand_multiframe_slices(
            inst.metadata.sop_uid + ".dcm",
            raw,
            int(inst.metadata.frame_count),
            max_slices,
            allow_reduced=allow_reduced,
            original_resolution=original_resolution,
        )
        return build_volume(slices, original_resolution=original_resolution), len(slices), z_meta

    def _load_one(inst):
        item = None

        def decode(raw):
            nonlocal item
            item = read_dicom(inst.metadata.sop_uid + ".dcm", raw)
            return DicomMetadata(PatientIdentity(item.patient_issuer, item.patient_id), item.study_uid,
                                 item.series_uid, item.sop_uid, item.sop_class_uid, item.frame_count,
                                 item.modality, item.body_region)

        read_registered_dicom_original(root, session, inst, decode)
        return _volume_slice(item, item.plane_geometry or {})

    if len(instances) < 2:
        raise DicomInvalidValueError("볼륨은 같은 시리즈의 슬라이스 2장 이상으로 만듭니다.")
    first = _load_one(instances[0])
    shape, sampling = _display_grid(first, len(instances), allow_reduced, original_resolution=original_resolution)
    first_shape = (first.rows, first.columns)

    def _load_matching(inst):
        item = _load_one(inst)
        if shape:
            return _resize_plane(item, shape, first_shape)
        if (item.rows, item.columns) != first_shape:
            raise DicomInvalidValueError("슬라이스 크기가 서로 다릅니다.")
        return item

    with ThreadPoolExecutor(max_workers=min(12, len(instances) - 1)) as pool:
        slices = [_resize_plane(first, shape, first_shape) if shape else first,
                  *pool.map(_load_matching, instances[1:])]

    return (build_volume(slices, original_resolution=original_resolution), len(slices),
            {"z_spacing_source": "slice_positions", "z_spacing_verified": True, **sampling})


_load_series_volume_with_meta = load_series_volume_with_meta


def load_series_volume(
    project_id: str,
    session,
    root: Path,
    selected,
    series_uid: str,
    *,
    max_slices: int = MAX_SERIES_SLICES,
) -> tuple[Volume, int]:
    """Reopen every page of an owner-verified DICOM series and build a validated mpr_volume.Volume."""
    volume, slice_count, _ = load_series_volume_with_meta(
        project_id, session, root, selected, series_uid, max_slices=max_slices,
    )
    return volume, slice_count


def load_series_vtk_bundle(
    project_id: str,
    session,
    root: Path,
    selected,
    series_uid: str,
    *,
    threshold: float | None = None,
    dtype: str = "float32",
    include_scalars: bool = True,
    max_slices: int = MAX_SERIES_SLICES,
    return_volume: bool = False,
    allow_reduced: bool = False,
    original_resolution: bool = False,
) -> dict | tuple[dict, Volume]:
    """Reopen an owner-verified DICOM series through C storage and return a VTK.js handoff bundle."""
    from src.pacs.domains.imaging.mpr_volume import surface_points

    if threshold is not None and not _is_finite_real(threshold):
        raise ValueError("threshold는 유한한 실수 또는 None이어야 합니다.")

    volume, slice_count, z_meta = load_series_volume_with_meta(
        project_id, session, root, selected, series_uid, max_slices=max_slices,
        allow_reduced=allow_reduced, original_resolution=original_resolution,
    )
    image_data = volume_to_vtk_image_data(volume, dtype=dtype, include_scalars=include_scalars)
    image_data["derivation"].update(z_meta)
    surface_payload = None
    if threshold is not None:
        surface_payload = surface_points_to_vtk_polydata(surface_points(volume, float(threshold)))
        surface_payload["derivation"].update(z_meta)
    bundle = {
        "series_uid": volume.series_uid,
        "slice_count": slice_count,
        "source_frames": volume.source_frames if z_meta["z_spacing_verified"] else (),
        **({"source_pixel_step": z_meta["source_pixel_step"]} if "source_pixel_step" in z_meta else {}),
        "vtk_image_data": image_data,
        "vtk_surface_points": surface_payload,
    }
    return (bundle, volume) if return_volume else bundle


def _volume_preview(volume: Volume, preview_at: tuple | None, pixel_step=(1.0, 1.0)) -> list[dict]:
    from src.pacs.domains.dicom.dicom_input import DicomUnsupportedError
    from src.pacs.domains.imaging.mpr_volume import orthogonal_slice

    shape = volume.voxels.shape
    selected = [(size - 1) // 2 for size in shape]
    if preview_at is not None:
        uid, frame, pixel = preview_at
        if (uid, frame) not in volume.source_frames:
            return []
        selected[0] = volume.source_frames.index((uid, frame))
        if pixel is not None:
            selected[1] = max(0, min(shape[1] - 1, round(pixel[1] / pixel_step[1])))
            selected[2] = max(0, min(shape[2] - 1, round(pixel[0] / pixel_step[0])))
    point = volume.affine()[:3] @ [*selected, 1]
    previews = []
    directions = np.asarray([volume.normal, volume.column_direction, volume.row_direction])
    for axis, plane in enumerate(("sagittal", "coronal", "axial")):
        native_axis = int(np.argmax(np.abs(directions[:, axis])))
        index = selected[native_axis]
        if directions[native_axis, axis] < 0:
            index = shape[native_axis] - 1 - index
        try:
            section = orthogonal_slice(volume, plane, index)
            stride = math.ceil(max(section["pixels"].shape) / 1024)
            section["pixels"] = section["pixels"][::stride, ::stride]
            section["row_spacing_mm"] *= stride
            section["column_spacing_mm"] *= stride
            part = slice_to_2d_fallback(section)
        except DicomUnsupportedError:
            return []
        previews.append({key: part[key] for key in ("png_b64", "width", "height", "row_spacing_mm", "column_spacing_mm")}
                        | {"plane": plane, "position_mm": float(point[axis])})
    return previews


def vtk_volume_stream(bundle: dict, volume: Volume, preview_at: tuple | None):
    """Send the checked preview before the x-fastest little-endian scalar bytes."""
    preview = _volume_preview(volume, preview_at, bundle.get("source_pixel_step", (1.0, 1.0))) if bundle["source_frames"] else []
    header = json.dumps({"bundle": bundle, "preview": preview}, allow_nan=False).encode("utf-8")
    first_chunk = pack("<I", len(header)) + header

    def chunks():
        yield first_chunk
        voxels = volume.voxels.reshape(-1)
        for offset in range(0, len(voxels), 262_144):
            yield voxels[offset:offset + 262_144].astype(_DTYPES["float32"]).tobytes()
    return chunks()


def gzip_volume_stream(chunks):
    """Flush the section preview independently, then compress the scalar stream without buffering the volume."""
    compressor = zlib.compressobj(level=1, wbits=31)
    yield compressor.compress(next(chunks)) + compressor.flush(zlib.Z_SYNC_FLUSH)
    for chunk in chunks:
        compressed = compressor.compress(chunk)
        if compressed:
            yield compressed
    yield compressor.flush()
