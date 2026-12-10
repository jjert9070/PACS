"""Line profile on original pixel coordinates (#49 B-D09).

Samples the pixels a line passes through, from the first point to the second, and returns the values
with their minimum, maximum and mean. Pure function: no Streamlit, Firebase or storage imports.

Values:
- grayscale DICOM: modality values (stored value x Rescale Slope + Intercept; HU for CT with a
  rescale to HU), so the profile does not depend on the current display window;
- color DICOM and PNG/JPEG: display brightness, Pillow "L" (the same definition as ROI statistics).
"""

import math

import numpy as np
from PIL import Image

from src.pacs.domains.dicom.dicom_input import ENHANCED_CT_SOP_CLASS, DicomImport
from src.pacs.domains.imaging.measurement_tools import MeasurementInputError, _validate_geometry, validate_source_ref

PROFILE_METHOD_VERSION = "line_profile_v1"
CT_IMAGE_STORAGE = "1.2.840.10008.5.1.4.1.1.2"


def line_samples(x1: int, y1: int, x2: int, y2: int) -> list[tuple[int, int]]:
    """Integer pixels on the segment: one sample per step of the longer axis, both ends included.

    Position k is the rounded point (x1 + k*dx/n, y1 + k*dy/n), n = max(|dx|, |dy|). Samples are always
    computed from the lexicographically smaller end, so a reversed line visits the same pixels in
    reverse order even when a position falls exactly halfway between two pixels.
    """
    if (x1, y1) > (x2, y2):
        return line_samples(x2, y2, x1, y1)[::-1]
    dx, dy = x2 - x1, y2 - y1
    steps = max(abs(dx), abs(dy))
    if steps == 0:
        return [(x1, y1)]
    points = []
    for k in range(steps + 1):
        # Exact rational position; integer arithmetic avoids float rounding at .5 boundaries.
        points.append((x1 + _round_div(k * dx, steps), y1 + _round_div(k * dy, steps)))
    return points


def _round_div(numerator: int, denominator: int) -> int:
    """numerator / denominator rounded half away from zero, in integers."""
    sign = -1 if (numerator < 0) != (denominator < 0) else 1
    numerator, denominator = abs(numerator), abs(denominator)
    return sign * ((2 * numerator + denominator) // (2 * denominator))


class _Rescaled:
    """Stored pixels read through Rescale Slope/Intercept one sample at a time."""

    def __init__(self, imported: DicomImport):
        self.pixels, self.slope, self.intercept = imported.stored_pixels, imported.rescale_slope, imported.rescale_intercept

    def sample(self, points) -> np.ndarray:
        ys = np.fromiter((y for _, y in points), dtype=np.intp, count=len(points))
        xs = np.fromiter((x for x, _ in points), dtype=np.intp, count=len(points))
        with np.errstate(over="ignore", invalid="ignore"):
            return self.pixels[ys, xs].astype(np.float64) * self.slope + self.intercept


def _values(source_ref: dict, data):
    if isinstance(data, DicomImport):
        if source_ref["file_format"] != "DICOM" or data.source_id != source_ref["source_id"]:
            raise MeasurementInputError("source_mismatch", "프로파일을 계산할 원본이 원본 참조와 다릅니다.")
        if (data.columns, data.rows) != (source_ref["width"], source_ref["height"]):
            raise MeasurementInputError("source_mismatch", "원본 크기가 원본 참조와 다릅니다.")
        if data.frame_index != source_ref["frame_index"]:
            raise MeasurementInputError("source_mismatch", "읽은 프레임이 원본 참조의 프레임과 다릅니다.")
        if data.stored_pixels.ndim == 2:
            # Only the sampled pixels are rescaled later (no full-image float copy; #49 B-T03 memory check).
            is_hu = (data.sop_class_uid == ENHANCED_CT_SOP_CLASS
                     or (data.sop_class_uid == CT_IMAGE_STORAGE and data.rescale_intercept != 0))
            unit = "HU" if is_hu else "modality_value"
            return _Rescaled(data), unit, "dicom_modality_value"
        return np.asarray(data.display_image.convert("L"), dtype=np.float64), "display_L", "pillow_L"
    if isinstance(data, Image.Image):
        if source_ref["file_format"] not in ("PNG", "JPEG"):
            raise MeasurementInputError("source_mismatch", "DICOM 원본은 B가 읽은 DicomImport로 계산하세요.")
        if data.mode != "RGB" or data.size != (source_ref["width"], source_ref["height"]):
            raise MeasurementInputError("source_mismatch", "방향 보정된 RGB 원본의 크기가 원본 참조와 다릅니다.")
        return np.asarray(data.convert("L"), dtype=np.float64), "display_L", "pillow_L"
    raise TypeError("data는 dicom_input.DicomImport 또는 PIL RGB 이미지여야 합니다.")


def line_profile(source_ref, geometry, data, *, frame_count=None) -> dict:
    """Profile along a line geometry ({"kind": "line", "points": [[x1, y1], [x2, y2]]}) on original pixels."""
    source_ref = validate_source_ref(source_ref, frame_count)
    kind, coordinates = _validate_geometry(source_ref, geometry)
    if kind != "line":
        raise MeasurementInputError("invalid_geometry", "프로파일은 선(line)에서만 계산합니다.")
    values, unit, value_source = _values(source_ref, data)
    points = line_samples(*coordinates)
    samples = values.sample(points) if isinstance(values, _Rescaled) else \
        np.array([values[y, x] for x, y in points], dtype=np.float64)
    if not np.isfinite(samples).all():
        raise MeasurementInputError("source_mismatch", "프로파일 값이 유한하지 않습니다.")
    x1, y1, x2, y2 = coordinates
    return {
        "points": [[x, y] for x, y in points],
        "values": [float(value) for value in samples],
        "minimum": float(samples.min()),
        "maximum": float(samples.max()),
        "mean": float(samples.mean()),
        "sample_count": len(points),
        "length_px": math.hypot(x2 - x1, y2 - y1),
        "unit": unit,
        "value_source": value_source,
        "method_version": PROFILE_METHOD_VERSION,
    }
