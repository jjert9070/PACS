"""Dataset case -> in-memory Volume for experiments (#81). Originals are only read; nothing is written back.

The dataset has no PatientID, some vendors have no FrameOfReferenceUID or rescale values, and full volumes
exceed Core's 64M voxel limit, so PACS itself cannot register them. Here the geometry is checked the same
way and voxels are block-averaged. Generated values are reported in `notes` and never written to DICOM.
"""

from dataclasses import dataclass
import hashlib
from io import BytesIO

import numpy as np
from pydicom import dcmread

from ml_training.archive import Archive
from mpr_volume import Volume

POSITION_TOLERANCE_MM = 1e-3
AXIS_TOLERANCE = 1e-5


@dataclass(frozen=True)
class Case:
    volume: Volume
    full_affine: np.ndarray         # original (k, i, j, 1) -> LPS mm
    full_shape: tuple[int, int, int]
    factor: int
    notes: tuple[str, ...]


def _header(ds, name: str, size: int) -> np.ndarray:
    values = np.array(getattr(ds, name), dtype=float)
    if values.shape != (size,) or not np.isfinite(values).all():
        raise ValueError(f"bad {name}")
    return values


def load_case(archive: Archive, case: str, factor: int = 2) -> Case:
    slices = []
    notes: set[str] = set()
    shared: dict = {}
    for _, raw in archive.members(case):
        ds = dcmread(BytesIO(raw))
        row = {"series": str(ds.SeriesInstanceUID), "frame": str(getattr(ds, "FrameOfReferenceUID", "") or ""),
               "shape": (int(ds.Rows), int(ds.Columns)), "orientation": _header(ds, "ImageOrientationPatient", 6),
               "spacing": _header(ds, "PixelSpacing", 2)}
        if not shared:
            shared = row
        elif (any(row[k] != shared[k] for k in ("series", "frame", "shape"))
              or np.abs(row["orientation"] - shared["orientation"]).max() > AXIS_TOLERANCE
              or np.abs(row["spacing"] - shared["spacing"]).max() > 1e-6):
            raise ValueError("mixed series")
        if ds.PhotometricInterpretation != "MONOCHROME2" or int(getattr(ds, "NumberOfFrames", 1) or 1) != 1:
            raise ValueError("unsupported image")
        slope, intercept = getattr(ds, "RescaleSlope", None), getattr(ds, "RescaleIntercept", None)
        if slope is None or intercept is None:
            notes.add("no_rescale_values")
        pixels = ds.pixel_array.astype(np.float32) * float(1 if slope is None else slope) + float(intercept or 0)
        slices.append((_header(ds, "ImagePositionPatient", 3), pixels.astype(np.float32), hashlib.sha256(raw).hexdigest()))
    across, down = shared["orientation"][:3], shared["orientation"][3:]
    normal = np.cross(across, down)
    basis = np.array([across, down, normal])
    if len(slices) < 2 or np.abs(basis @ basis.T - np.eye(3)).max() > AXIS_TOLERANCE:
        raise ValueError("bad orientation")
    slices.sort(key=lambda s: float(s[0] @ normal))
    positions = np.array([s[0] for s in slices])
    # Decimal positions are rounded, so the step comes from the whole extent and every slice is checked against it.
    step = float((positions[-1] - positions[0]) @ normal / (len(slices) - 1))
    expected = positions[0] + np.arange(len(slices))[:, None] * step * normal
    if step <= 0 or np.abs(positions - expected).max() > POSITION_TOLERANCE_MM:
        raise ValueError("irregular slice positions")
    row_mm, column_mm = shared["spacing"]
    affine = np.eye(4)
    affine[:3, :3] = np.column_stack((normal * step, down * row_mm, across * column_mm))
    affine[:3, 3] = positions[0]
    shape = (len(slices), *shared["shape"])
    f = factor
    k, i, j = (n // f for n in shape)
    if min(k, i, j) < 2:
        raise ValueError("factor too large")
    voxels = np.empty((k, i, j), dtype=np.float64)
    for n in range(k):
        block = np.mean([s[1][:i * f, :j * f] for s in slices[n * f:(n + 1) * f]], axis=0, dtype=np.float64)
        voxels[n] = block.reshape(i, f, j, f).mean(axis=(1, 3))
    voxels.setflags(write=False)
    frame = shared["frame"]
    if not frame:
        notes.add("no_frame_of_reference_uid")
        frame = "2.25." + str(int(hashlib.sha256(("frame" + shared["series"]).encode()).hexdigest()[:30], 16))
    ids = tuple(hashlib.sha256("".join(s[2] for s in slices[n * f:(n + 1) * f]).encode()).hexdigest() for n in range(k))
    origin = affine[:3, :3] @ np.full(3, (f - 1) / 2) + affine[:3, 3]

    def triple(v):
        return float(v[0]), float(v[1]), float(v[2])

    volume = Volume(voxels, (step * f, float(row_mm) * f, float(column_mm) * f), triple(origin), triple(across),
                    triple(down), triple(normal), ids, shared["series"], frame)
    return Case(volume, affine, shape, f, tuple(sorted(notes)))
