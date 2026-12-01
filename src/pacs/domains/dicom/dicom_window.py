"""DICOM window presets, manual window and auto window/level (#49 B-3: B-D04, B-D07).

Pure functions on a DicomImport from dicom_input. They recompute the display RGB image from the
stored pixels with the same VOI LUT LINEAR mapping as the reader (dicom_input.display_values,
checked by verification/lean/BRules.lean), and return a new DicomImport whose provenance()
records the window that was used. The original bytes, stored pixels and source_id never change.

Windowing changes the display only. ROI statistics and processing computed on the new display
image are display values, not HU or physical units.
"""

from dataclasses import replace
import math

import numpy as np
from PIL import Image

from src.pacs.domains.dicom.dicom_input import (
    ENHANCED_CT_SOP_CLASS, DicomImport, DicomInvalidValueError, DicomUnsupportedError, DisplayMapping, display_values,
)

# Common CT presets in Hounsfield units (center, width). Teaching defaults, not a clinical protocol.
WINDOW_PRESETS = {
    "brain": (40.0, 80.0),
    "soft_tissue": (40.0, 400.0),
    "mediastinum": (50.0, 350.0),
    "abdomen": (60.0, 400.0),
    "lung": (-600.0, 1500.0),
    "bone": (400.0, 1800.0),
}
PRESET_LABELS = {
    "brain": "뇌", "soft_tissue": "연부조직", "mediastinum": "종격동",
    "abdomen": "복부", "lung": "폐", "bone": "뼈",
}
CT_IMAGE_STORAGE = "1.2.840.10008.5.1.4.1.1.2"
DEFAULT_AUTO_PERCENTILES = (1.0, 99.0)


def _real(value, name: str) -> float:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise DicomInvalidValueError(f"{name}는 실수여야 합니다.")
    value = float(value)
    if not math.isfinite(value):
        raise DicomInvalidValueError(f"{name}는 유한한 값이어야 합니다.")
    return value


def _inverted(imported: DicomImport, inverted) -> bool:
    """None keeps the reader's rule (MONOCHROME1 is shown inverted); otherwise an explicit bool."""
    if not isinstance(imported, DicomImport):
        raise TypeError("dicom_input.read_dicom 또는 read_dicom_frame의 결과가 필요합니다.")
    if imported.stored_pixels.ndim != 2:
        raise DicomUnsupportedError("컬러 DICOM에는 VOI 윈도우를 적용하지 않습니다. 흑백 영상에만 사용하세요.")
    if inverted is None:
        return imported.photometric == "MONOCHROME1"
    if not isinstance(inverted, (bool, np.bool_)):
        raise DicomInvalidValueError("inverted는 True, False 또는 None이어야 합니다.")
    return bool(inverted)


def modality_values(imported: DicomImport) -> np.ndarray:
    """Stored pixels after Rescale Slope/Intercept (HU for CT), as the reader computed them."""
    if not isinstance(imported, DicomImport):
        raise TypeError("dicom_input.read_dicom 또는 read_dicom_frame의 결과가 필요합니다.")
    if imported.stored_pixels.ndim != 2:
        raise DicomUnsupportedError("컬러 DICOM에는 VOI 윈도우를 적용하지 않습니다. 흑백 영상에만 사용하세요.")
    with np.errstate(over="ignore", invalid="ignore"):
        values = imported.stored_pixels.astype(np.float64) * imported.rescale_slope + imported.rescale_intercept
    if not np.isfinite(values).all():
        raise DicomInvalidValueError("Rescale 계산 결과가 유한한 숫자가 아닙니다.")
    return values


def _rewindowed(imported: DicomImport, center: float, width: float, inverted: bool, method: str,
                preset: str = "", auto_percentiles=None) -> DicomImport:
    display, _ = display_values(modality_values(imported), center, width, inverted)
    mapping = DisplayMapping(method, float(center), float(width), inverted,
                             preset=preset, auto_percentiles=auto_percentiles)
    return replace(imported, display=mapping, display_image=Image.fromarray(np.stack([display] * 3, axis=-1)))


def apply_dicom_window(imported: DicomImport, center, width, inverted=None) -> DicomImport:
    """Manual window: LINEAR with the given center and width (width >= 1, both finite)."""
    center, width = _real(center, "Window Center"), _real(width, "Window Width")
    if width < 1:
        raise DicomInvalidValueError("Window Width는 1 이상이어야 합니다 (DICOM LINEAR).")
    return _rewindowed(imported, center, width, _inverted(imported, inverted), "manual_window")


def apply_window_preset(imported: DicomImport, preset: str, inverted=None) -> DicomImport:
    """A named HU preset for classic CT or Enhanced CT with a validated HU transform."""
    if preset not in WINDOW_PRESETS:
        raise DicomInvalidValueError(f"알 수 없는 윈도우 프리셋입니다: {preset!r}. 지원: {', '.join(WINDOW_PRESETS)}")
    if imported.sop_class_uid not in (CT_IMAGE_STORAGE, ENHANCED_CT_SOP_CLASS):
        raise DicomUnsupportedError("윈도우 프리셋은 HU 기준이라 CT 영상에만 적용합니다. 수동 윈도우나 자동 맞춤을 사용하세요.")
    center, width = WINDOW_PRESETS[preset]
    return _rewindowed(imported, center, width, _inverted(imported, inverted), "preset_window", preset=preset)


def auto_window_values(imported: DicomImport, percentiles=DEFAULT_AUTO_PERCENTILES) -> tuple[float, float]:
    """Histogram-based window: the low/high percentiles of the modality values become the window edges."""
    if not isinstance(percentiles, (tuple, list)) or len(percentiles) != 2:
        raise DicomInvalidValueError("percentiles는 (하한, 상한) 두 값이어야 합니다.")
    low, high = (_real(value, "percentile") for value in percentiles)
    if not 0.0 <= low < high <= 100.0:
        raise DicomInvalidValueError("percentiles는 0 ≤ 하한 < 상한 ≤ 100이어야 합니다.")
    values = modality_values(imported)
    lowest, highest = (float(v) for v in np.percentile(values, [low, high]))
    width = max(highest - lowest, 1.0)
    center = lowest + (highest - lowest) / 2
    if not (math.isfinite(center) and math.isfinite(width)):
        raise DicomInvalidValueError("자동 윈도우 값이 유한하지 않습니다.")
    return center, width


def apply_auto_window(imported: DicomImport, percentiles=DEFAULT_AUTO_PERCENTILES, inverted=None) -> DicomImport:
    """Auto window/level: deterministic, recorded with the percentiles that produced it."""
    center, width = auto_window_values(imported, percentiles)
    low, high = (float(value) for value in percentiles)
    return _rewindowed(imported, center, width, _inverted(imported, inverted), "auto_window",
                       auto_percentiles=(low, high))


def reset_window(imported: DicomImport) -> DicomImport:
    """Back to the file's own window by re-reading the same original bytes and frame."""
    from src.pacs.domains.dicom.dicom_input import read_dicom_frame

    return read_dicom_frame(imported.file_name, imported.original_bytes, imported.frame_index)
