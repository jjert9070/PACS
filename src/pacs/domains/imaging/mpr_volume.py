"""Volume reconstruction, MPR, oblique slices and 3D data from one DICOM series (#49 B-D08).

Pure functions on DicomImport slices read by dicom_input. Patient coordinates follow DICOM LPS
(x toward the patient's Left, y toward Posterior, z toward Superior), in millimetres.

Volume checks never interpolate a gap: mixed series, orientations, sizes or spacings, a missing or
duplicated slice, or slices off one line are rejected. Interpolation happens only inside a checked
volume (oblique slices, trilinear) and is recorded in the derivation.

Display convention of orthogonal slices (radiological):
- axial:    rows anterior -> posterior (+y), columns patient right -> left (+x)
- coronal:  rows superior -> inferior (-z), columns patient right -> left (+x)
- sagittal: rows superior -> inferior (-z), columns anterior -> posterior (+y)
"""

from dataclasses import dataclass, field
import math

import numpy as np

from src.pacs.domains.dicom.dicom_input import DicomImport, DicomInvalidValueError, DicomUnsupportedError

MPR_METHOD_VERSION = "mpr_v1"
MAX_VOLUME_VOXELS = 64_000_000
MAX_ORIGINAL_VOLUME_VOXELS = 128 * 1024 * 1024
ORIENTATION_TOLERANCE = 1e-4
POSITION_TOLERANCE_MM = 1e-3
AXIS_TOLERANCE = 1e-3
PLANES = ("axial", "coronal", "sagittal")


@dataclass(frozen=True)
class VolumeSlice:
    stored_pixels: np.ndarray
    rows: int
    columns: int
    series_uid: str
    sop_class_uid: str
    sop_uid: str
    frame_index: int
    source_id: str
    rescale_slope: float
    rescale_intercept: float
    plane_geometry: dict


@dataclass(frozen=True)
class Volume:
    """Checked voxels (slice, row, column) and their mapping to patient millimetres."""

    voxels: np.ndarray = field(repr=False)     # float64 modality values, read-only, shape (k, i, j)
    spacing_mm: tuple[float, float, float]     # (between slices, between rows, between columns)
    origin_mm: tuple[float, float, float]      # ImagePositionPatient of the first sorted slice
    row_direction: tuple[float, float, float]  # patient direction of increasing column index j
    column_direction: tuple[float, float, float]  # patient direction of increasing row index i
    normal: tuple[float, float, float]         # row_direction x column_direction (increasing k)
    source_ids: tuple[str, ...]                # in sorted slice order
    series_uid: str
    frame_of_reference_uid: str
    source_frames: tuple[tuple[str, int], ...] = ()

    def affine(self) -> np.ndarray:
        """4x4 matrix: (k, i, j, 1) -> (x, y, z, 1) in patient mm."""
        dz, dr, dc = self.spacing_mm
        matrix = np.eye(4)
        matrix[:3, 0] = np.array(self.normal) * dz
        matrix[:3, 1] = np.array(self.column_direction) * dr
        matrix[:3, 2] = np.array(self.row_direction) * dc
        matrix[:3, 3] = self.origin_mm
        return matrix

    def derivation(self, **extra) -> dict:
        return {"method": MPR_METHOD_VERSION, "series_uid": self.series_uid,
                "frame_of_reference_uid": self.frame_of_reference_uid, "source_ids": list(self.source_ids),
                "spacing_mm": list(self.spacing_mm), "shape": list(self.voxels.shape), **extra}


def _unit(vector, name) -> np.ndarray:
    v = np.asarray(vector, dtype=np.float64)
    if abs(np.linalg.norm(v) - 1.0) > ORIENTATION_TOLERANCE:
        raise DicomInvalidValueError(f"{name}이 단위 벡터가 아닙니다.")
    return v


def validate_volume_size(slice_count: int, rows: int, columns: int, *, original_resolution: bool = False) -> None:
    limit = MAX_ORIGINAL_VOLUME_VOXELS if original_resolution else MAX_VOLUME_VOXELS
    if slice_count * rows * columns > limit:
        raise DicomUnsupportedError(f"볼륨 복셀 수가 {limit:,}개를 넘습니다.")


def build_volume(slices, *, original_resolution: bool = False) -> Volume:
    """Sort and check one series into a volume. Never fills gaps or reorders ambiguous positions."""
    if not isinstance(slices, (list, tuple)) or len(slices) < 2:
        raise DicomInvalidValueError("볼륨은 같은 시리즈의 슬라이스 2장 이상으로 만듭니다.")
    if not all(isinstance(item, (DicomImport, VolumeSlice)) for item in slices):
        raise TypeError("슬라이스는 dicom_input.read_dicom 또는 read_dicom_frame의 결과여야 합니다.")
    first = slices[0]
    for item in slices:
        if item.stored_pixels.ndim != 2:
            raise DicomUnsupportedError("컬러 영상으로는 볼륨을 만들지 않습니다.")
        if (item.series_uid, item.sop_class_uid) != (first.series_uid, first.sop_class_uid):
            raise DicomInvalidValueError("다른 시리즈나 다른 SOP Class의 슬라이스가 섞여 있습니다.")
        if (item.rows, item.columns) != (first.rows, first.columns):
            raise DicomInvalidValueError("슬라이스 크기가 서로 다릅니다.")
    geometry = [item.plane_geometry or {} for item in slices]
    order, spacing, origin, row_dir, col_dir, normal = order_volume_planes(geometry, require_uniform_spacing=True)
    validate_volume_size(len(slices), first.rows, first.columns, original_resolution=original_resolution)

    voxels = np.empty((len(slices), first.rows, first.columns), dtype=np.float64)
    for target, index in enumerate(order):
        item = slices[index]
        voxels[target] = item.stored_pixels.astype(np.float64) * item.rescale_slope + item.rescale_intercept
    if not np.isfinite(voxels).all():
        raise DicomInvalidValueError("볼륨 값이 유한하지 않습니다.")
    voxels.setflags(write=False)
    return Volume(voxels, spacing, origin, row_dir, col_dir, normal, tuple(slices[i].source_id for i in order),
                  first.series_uid, geometry[0]["frame_of_reference_uid"],
                  tuple((slices[i].sop_uid, slices[i].frame_index) for i in order))


def order_volume_planes(geometries, *, require_uniform_spacing: bool):
    """Sort verified planes in patient coordinates, with a uniform grid required for volume reconstruction."""
    for geometry in geometries:
        for key in ("image_position_patient", "image_orientation_patient", "pixel_spacing"):
            if geometry.get(key) is None:
                raise DicomInvalidValueError(f"볼륨에 필요한 정보가 없거나 형식이 틀렸습니다: {key}")
        if not geometry.get("frame_of_reference_uid"):
            raise DicomInvalidValueError("FrameOfReferenceUID가 없어 슬라이스 좌표계를 확인할 수 없습니다.")
    reference = geometries[0]
    if any(g["frame_of_reference_uid"] != reference["frame_of_reference_uid"] for g in geometries):
        raise DicomInvalidValueError("FrameOfReferenceUID가 서로 다릅니다.")
    if any(not np.allclose(g["image_orientation_patient"], reference["image_orientation_patient"],
                           atol=ORIENTATION_TOLERANCE, rtol=0) for g in geometries):
        raise DicomInvalidValueError("슬라이스 방향(ImageOrientationPatient)이 서로 다릅니다.")
    if any(not np.allclose(g["pixel_spacing"], reference["pixel_spacing"], atol=1e-6, rtol=0) for g in geometries):
        raise DicomInvalidValueError("PixelSpacing이 슬라이스마다 다릅니다.")
    row_spacing, column_spacing = reference["pixel_spacing"]
    if not (row_spacing > 0 and column_spacing > 0):
        raise DicomInvalidValueError("PixelSpacing은 양수여야 합니다.")
    row_dir = _unit(reference["image_orientation_patient"][:3], "행 방향")
    col_dir = _unit(reference["image_orientation_patient"][3:], "열 방향")
    if abs(float(row_dir @ col_dir)) > ORIENTATION_TOLERANCE:
        raise DicomInvalidValueError("ImageOrientationPatient의 두 방향이 직교하지 않습니다.")
    normal = np.cross(row_dir, col_dir)

    positions = np.array([g["image_position_patient"] for g in geometries], dtype=np.float64)
    distances = positions @ normal
    in_plane = positions - np.outer(distances, normal)
    if np.abs(in_plane - in_plane[0]).max() > POSITION_TOLERANCE_MM:
        raise DicomInvalidValueError("슬라이스 위치가 한 직선 위에 있지 않습니다 (기울어진 스택은 지원하지 않음).")
    order = np.argsort(distances, kind="stable")
    sorted_distances = distances[order]
    steps = np.diff(sorted_distances)
    if (steps <= POSITION_TOLERANCE_MM).any():
        raise DicomInvalidValueError("같은 위치의 슬라이스가 중복됩니다.")
    step = float(np.median(steps))
    if require_uniform_spacing and np.abs(steps - step).max() > max(POSITION_TOLERANCE_MM, 1e-3 * step):
        raise DicomInvalidValueError("슬라이스 간격이 일정하지 않습니다. 누락된 슬라이스를 보간하지 않습니다.")
    return (order, (step, float(row_spacing), float(column_spacing)), tuple(positions[order[0]]),
            tuple(row_dir), tuple(col_dir), tuple(normal))


def _lps_array(volume: Volume) -> tuple[np.ndarray, tuple[float, float, float]]:
    """Voxels reordered to (z, y, x) with increasing patient coordinates; axis-aligned volumes only."""
    axes = (volume.normal, volume.column_direction, volume.row_direction)   # volume axes 0, 1, 2
    mapping = {}                                                            # patient axis -> (volume axis, sign)
    for volume_axis, direction in enumerate(axes):
        direction = np.asarray(direction)
        patient_axis = int(np.argmax(np.abs(direction)))
        if abs(abs(direction[patient_axis]) - 1.0) > AXIS_TOLERANCE or patient_axis in mapping:
            raise DicomUnsupportedError("환자 축에 정렬되지 않은 볼륨입니다. 사선 단면(oblique_slice)을 사용하세요.")
        mapping[patient_axis] = (volume_axis, 1 if direction[patient_axis] > 0 else -1)
    order = [mapping[2][0], mapping[1][0], mapping[0][0]]                   # z, y, x
    array = np.transpose(volume.voxels, order)
    for target, patient_axis in enumerate((2, 1, 0)):
        if mapping[patient_axis][1] < 0:
            array = np.flip(array, axis=target)
    spacing = tuple(volume.spacing_mm[mapping[axis][0]] for axis in (2, 1, 0))
    return array, spacing


def orthogonal_slice(volume: Volume, plane: str, index: int) -> dict:
    """Axial, coronal or sagittal slice. `index` counts along the plane normal in increasing z, y or x."""
    if plane not in PLANES:
        raise DicomInvalidValueError(f"plane은 {', '.join(PLANES)} 중 하나여야 합니다.")
    array, (sz, sy, sx) = _lps_array(volume)
    limit = {"axial": array.shape[0], "coronal": array.shape[1], "sagittal": array.shape[2]}[plane]
    if isinstance(index, (bool, np.bool_)) or not isinstance(index, (int, np.integer)) or not 0 <= index < limit:
        raise DicomInvalidValueError(f"{plane} index는 0 이상 {limit} 미만의 정수여야 합니다.")
    if plane == "axial":
        pixels, row_mm, column_mm = array[index, :, :], sy, sx
    elif plane == "coronal":
        pixels, row_mm, column_mm = array[::-1, index, :], sz, sx
    else:
        pixels, row_mm, column_mm = array[::-1, :, index], sz, sy
    return {"plane": plane, "index": int(index), "pixels": np.array(pixels, copy=True),
            "row_spacing_mm": float(row_mm), "column_spacing_mm": float(column_mm),
            "derivation": volume.derivation(plane=plane, index=int(index), interpolation="none")}


def maximum_intensity_projection(volume: Volume, plane: str) -> dict:
    """MIP through the whole volume, shown with the same orientation as orthogonal_slice."""
    if plane not in PLANES:
        raise DicomInvalidValueError(f"plane은 {', '.join(PLANES)} 중 하나여야 합니다.")
    array, (sz, sy, sx) = _lps_array(volume)
    if plane == "axial":
        pixels, row_mm, column_mm = array.max(axis=0), sy, sx
    elif plane == "coronal":
        pixels, row_mm, column_mm = array.max(axis=1)[::-1, :], sz, sx
    else:
        pixels, row_mm, column_mm = array.max(axis=2)[::-1, :], sz, sy
    return {"plane": plane, "pixels": np.array(pixels, copy=True), "row_spacing_mm": float(row_mm),
            "column_spacing_mm": float(column_mm),
            "derivation": volume.derivation(plane=plane, projection="maximum", interpolation="none")}


def _vector(value, name) -> np.ndarray:
    v = np.asarray(value, dtype=np.float64)
    if v.shape != (3,) or not np.isfinite(v).all():
        raise DicomInvalidValueError(f"{name}은 유한한 실수 3개여야 합니다.")
    return v


def oblique_slice(volume: Volume, center_mm, normal, up, size, step_mm) -> dict:
    """Arbitrary plane through center_mm. Rows run opposite to `up`, columns along (down x normal).

    Shifting center_mm moves the reference line; rotating normal/up gives any angle. Samples use
    trilinear interpolation inside the volume; points outside are NaN and marked in `inside`.
    """
    center, normal_v, up_v = _vector(center_mm, "center_mm"), _vector(normal, "normal"), _vector(up, "up")
    if np.linalg.norm(normal_v) == 0:
        raise DicomInvalidValueError("normal은 0 벡터일 수 없습니다.")
    normal_v = normal_v / np.linalg.norm(normal_v)
    up_v = up_v - (up_v @ normal_v) * normal_v
    if np.linalg.norm(up_v) < 1e-6:
        raise DicomInvalidValueError("up은 normal과 평행하지 않아야 합니다.")
    up_v = up_v / np.linalg.norm(up_v)
    down, right = -up_v, np.cross(-up_v, normal_v)
    if (not isinstance(size, (tuple, list)) or len(size) != 2
            or not all(isinstance(n, (int, np.integer)) and not isinstance(n, bool) and 1 <= n <= 4096 for n in size)):
        raise DicomInvalidValueError("size는 1~4096 범위 정수 (행, 열)이어야 합니다.")
    if isinstance(step_mm, bool) or not isinstance(step_mm, (int, float)) or not (math.isfinite(step_mm) and step_mm > 0):
        raise DicomInvalidValueError("step_mm는 유한한 양수여야 합니다.")
    rows, columns = int(size[0]), int(size[1])
    u = (np.arange(rows) - (rows - 1) / 2) * step_mm
    v = (np.arange(columns) - (columns - 1) / 2) * step_mm
    points = center + u[:, None, None] * down + v[None, :, None] * right          # (rows, columns, 3)
    inverse = np.linalg.inv(volume.affine())
    homogeneous = np.concatenate([points, np.ones(points.shape[:2] + (1,))], axis=-1)
    index = homogeneous @ inverse.T                                                  # (k, i, j, 1)
    k, i, j = index[..., 0], index[..., 1], index[..., 2]
    shape = volume.voxels.shape
    epsilon = 1e-9
    inside = ((k >= -epsilon) & (k <= shape[0] - 1 + epsilon) & (i >= -epsilon) & (i <= shape[1] - 1 + epsilon)
              & (j >= -epsilon) & (j <= shape[2] - 1 + epsilon))
    pixels = np.full((rows, columns), np.nan)
    if inside.any():
        pixels[inside] = _trilinear(volume.voxels, np.clip(k[inside], 0, shape[0] - 1),
                                    np.clip(i[inside], 0, shape[1] - 1), np.clip(j[inside], 0, shape[2] - 1))
    return {"pixels": pixels, "inside": inside, "row_spacing_mm": float(step_mm), "column_spacing_mm": float(step_mm),
            "center_mm": center.tolist(), "row_direction": down.tolist(), "column_direction": right.tolist(),
            "derivation": volume.derivation(plane="oblique", center_mm=center.tolist(), normal=normal_v.tolist(),
                                            up=up_v.tolist(), size=[rows, columns], step_mm=float(step_mm),
                                            interpolation="trilinear")}


def _trilinear(voxels, k, i, j):
    k0, i0, j0 = (np.floor(a).astype(int) for a in (k, i, j))
    k1, i1, j1 = (np.minimum(a0 + 1, n - 1) for a0, n in zip((k0, i0, j0), voxels.shape))
    dk, di, dj = k - k0, i - i0, j - j0
    result = 0.0
    for kk, wk in ((k0, 1 - dk), (k1, dk)):
        for ii, wi in ((i0, 1 - di), (i1, di)):
            for jj, wj in ((j0, 1 - dj), (j1, dj)):
                result = result + voxels[kk, ii, jj] * (wk * wi * wj)
    return result


def surface_points(volume: Volume, threshold: float, max_points: int = 200_000) -> dict:
    """3D surface data: centres (patient mm) of voxels >= threshold that touch a voxel below it or the edge."""
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not math.isfinite(threshold):
        raise DicomInvalidValueError("threshold는 유한한 실수여야 합니다.")
    solid = volume.voxels >= threshold
    padded = np.pad(solid, 1, constant_values=False)
    interior = solid.copy()
    for axis in range(3):
        for shift in (-1, 1):
            interior &= np.roll(padded, shift, axis=axis)[1:-1, 1:-1, 1:-1]
    boundary = solid & ~interior
    count = int(boundary.sum())
    if count > max_points:
        raise DicomUnsupportedError(f"표면 점이 {count:,}개로 상한 {max_points:,}개를 넘습니다. 임의로 줄이지 않습니다.")
    indices = np.argwhere(boundary).astype(np.float64)
    points = (np.concatenate([indices, np.ones((count, 1))], axis=1) @ volume.affine().T)[:, :3]
    return {"points_mm": points, "count": count, "threshold": float(threshold),
            "derivation": volume.derivation(surface="boundary_voxel_centres", threshold=float(threshold),
                                            interpolation="none")}
