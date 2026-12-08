"""B: read supported DICOM originals and hand display images and metadata to A and C.

Scope of this stage (Issue #23). Anything else is rejected with a reason; nothing
is silently converted:

- DICOM Part 10 files (128-byte preamble + "DICM") up to 20 MB, as for PNG/JPEG.
- Transfer syntax: uncompressed Little Endian, JPEG 2000 and RLE Lossless.
- SOP Class: CT, MR, CR, DX (for presentation) and Secondary Capture image storage.
- One frame, one sample per pixel, MONOCHROME1 or MONOCHROME2, 8 or 16 bits allocated.

The original bytes are never modified: the SHA-256 of the input is the source ID,
and the stored pixel values are kept in their original dtype (read-only). The
8-bit image given to the viewer is a *display* image made by an explicit, recorded
mapping (DICOM VOI LUT LINEAR window, or min–max when the file has no window).
Statistics on that image are display values, not CT HU or other physical units.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from io import BytesIO
import math
import re
import threading

import numpy as np
from PIL import Image
from pydicom import __version__ as pydicom_version
from pydicom import dcmread
from pydicom.dataset import Dataset
from pydicom.errors import InvalidDicomError
from pydicom.encaps import generate_frames
from pydicom.multival import MultiValue
from pydicom.pixels.decoders.base import get_decoder
from pydicom.pixels.utils import pixel_array
from pydicom.sequence import Sequence
from pydicom.uid import (
    CTImageStorage,
    ComputedRadiographyImageStorage,
    DigitalXRayImageStorageForPresentation,
    EnhancedCTImageStorage,
    EnhancedMRImageStorage,
    ExplicitVRLittleEndian,
    ImplicitVRLittleEndian,
    JPEG2000,
    JPEG2000Lossless,
    JPEGBaseline8Bit,
    JPEGLSLossless,
    JPEGLSNearLossless,
    MRImageStorage,
    RLELossless,
    SecondaryCaptureImageStorage,
)

from src.pacs.shared.viewer_core import MAX_FILE_BYTES, MAX_PIXELS, ViewerInputError, ViewerSource

DISPLAY_MAPPING_VERSION = "1.1.1"
# Multi-frame limits (#49 B-D05). One frame is decoded at a time, but the declared size is
# checked first so a huge NumberOfFrames cannot drive allocation or a long decode loop.
MAX_FRAMES = 1000
MAX_TOTAL_PIXELS = 200_000_000
SUPPORTED_TRANSFER_SYNTAXES = {
    str(ImplicitVRLittleEndian): "Implicit VR Little Endian",
    str(ExplicitVRLittleEndian): "Explicit VR Little Endian",
    str(JPEG2000Lossless): "JPEG 2000 Lossless",
    str(JPEG2000): "JPEG 2000",
    str(RLELossless): "RLE Lossless",
    str(JPEGBaseline8Bit): "JPEG Baseline (Process 1)",
    str(JPEGLSLossless): "JPEG-LS Lossless",
    str(JPEGLSNearLossless): "JPEG-LS Near-Lossless",
}
COMPRESSED_PLUGINS = {
    str(JPEG2000Lossless): "pylibjpeg",
    str(JPEG2000): "pylibjpeg",
    str(RLELossless): "pydicom",
    str(JPEGBaseline8Bit): "pillow",
    str(JPEGLSLossless): "pyjpegls",
    str(JPEGLSNearLossless): "pyjpegls",
}
# Transfer syntaxes whose encoding can change pixel values (#49 B-D03). JPEG 2000 (.91) may be
# lossless or lossy, so it is recorded as possibly lossy; only .90 is guaranteed lossless.
LOSSY_TRANSFER_SYNTAXES = {str(JPEGBaseline8Bit), str(JPEGLSNearLossless), str(JPEG2000)}
COLOR_PHOTOMETRICS = ("RGB", "YBR_FULL", "YBR_FULL_422")
# Display mapping of color images: stored RGB (after YBR conversion) shown as is, no VOI window.
COLOR_DISPLAY_METHOD = "color_direct"
ENHANCED_CT_SOP_CLASS = str(EnhancedCTImageStorage)
ENHANCED_SOP_CLASSES = {ENHANCED_CT_SOP_CLASS, str(EnhancedMRImageStorage)}
SUPPORTED_SOP_CLASSES = {
    str(CTImageStorage): "CT Image Storage",
    ENHANCED_CT_SOP_CLASS: "Enhanced CT Image Storage",
    str(MRImageStorage): "MR Image Storage",
    str(EnhancedMRImageStorage): "Enhanced MR Image Storage",
    str(ComputedRadiographyImageStorage): "Computed Radiography Image Storage",
    str(DigitalXRayImageStorageForPresentation): "Digital X-Ray Image Storage - For Presentation",
    str(SecondaryCaptureImageStorage): "Secondary Capture Image Storage",
}
_UID = re.compile(r"(?:0|[1-9][0-9]*)(?:[.](?:0|[1-9][0-9]*))+")


class DicomReadError(ViewerInputError):
    """Why a file was not accepted. Messages never contain patient identifiers.

    Subclassing the viewer's input error lets A's existing error path show it as a
    failed input (never as an image); it is still a ValueError for C's importer.
    """

    code = "invalid"

    def __init__(self, message: str):
        super().__init__(message)


class DicomCorruptError(DicomReadError):
    code = "corrupt"


class DicomMissingTagError(DicomReadError):
    code = "missing_tag"


class DicomInvalidValueError(DicomReadError):
    code = "invalid_value"


class DicomUnsupportedError(DicomReadError):
    code = "unsupported"


@dataclass(frozen=True)
class DisplayMapping:
    """How stored values became 0..255 display values (recorded with the import)."""

    method: str            # "dicom_window" | "min_max" | "manual_window" | "preset_window" | "auto_window"
    center: float
    width: float
    inverted: bool         # MONOCHROME1
    version: str = DISPLAY_MAPPING_VERSION
    # #49 B-D04/B-D07: which preset or which percentiles produced a viewer-chosen window.
    # Empty for the file's own window, so 2nd-round records keep their exact shape.
    preset: str = ""
    auto_percentiles: tuple[float, float] | None = None


@dataclass(frozen=True)
class DicomImport:
    """Everything A (display) and C (identification and storage) need from one file."""

    source_id: str                 # SHA-256 of the original bytes
    file_name: str
    byte_count: int
    transfer_syntax_uid: str
    sop_class_uid: str
    sop_uid: str
    study_uid: str
    series_uid: str
    patient_issuer: str
    patient_id: str
    modality: str
    body_region: str
    study_date: str                # YYYY-MM-DD or "" when absent/invalid
    frame_count: int
    rows: int
    columns: int
    bits_allocated: int
    bits_stored: int
    pixel_representation: int
    photometric: str
    rescale_slope: float
    rescale_intercept: float
    display: DisplayMapping
    stored_pixels: np.ndarray = field(repr=False, compare=False)   # original dtype, read-only
    display_image: Image.Image = field(repr=False, compare=False)  # RGB 8-bit for the viewer
    original_bytes: bytes = field(repr=False, compare=False)
    # Facts for measurement calibration (#38 B09). Raw tag facts only; whether a physical
    # unit may be used is decided by measurement_tools.calibration_from_metadata.
    pixel_geometry: dict | None = field(default=None, repr=False, compare=False)
    # Which frame stored_pixels and display_image hold (#49 B-D01). Always 0 for read_dicom.
    frame_index: int = 0
    # #49 B-D03: present for compressed files or when LossyImageCompression is recorded; None for
    # uncompressed files without the tag, so their provenance keeps the 2nd-round shape.
    compression: dict | None = field(default=None, compare=False)
    # #49 B-D08: raw slice position facts for MPR volume checks (mpr_volume.build_volume decides).
    plane_geometry: dict | None = field(default=None, repr=False, compare=False)

    def provenance(self) -> dict:
        """JSON-ready record of the reading and display conversion (no patient IDs).

        Single-frame records keep the exact 2nd-round shape. A multi-frame record adds
        "frame_index" so a stored display mapping names the frame it came from.
        """
        record = {
            "source_id": self.source_id,
            "format": "DICOM",
            "transfer_syntax_uid": self.transfer_syntax_uid,
            "sop_class_uid": self.sop_class_uid,
            "frame_count": self.frame_count,
            "pixel": {"rows": self.rows, "columns": self.columns, "bits_allocated": self.bits_allocated,
                      "bits_stored": self.bits_stored, "pixel_representation": self.pixel_representation,
                      "photometric": self.photometric, "rescale_slope": self.rescale_slope,
                      "rescale_intercept": self.rescale_intercept},
            "display_mapping": {"method": self.display.method, "center": self.display.center,
                                "width": self.display.width, "inverted": self.display.inverted,
                                "version": self.display.version},
            "reader": {"pydicom": pydicom_version},
        }
        if self.display.preset:
            record["display_mapping"]["preset"] = self.display.preset
        if self.display.auto_percentiles is not None:
            record["display_mapping"]["auto_percentiles"] = list(self.display.auto_percentiles)
        if self.frame_count > 1:
            record["frame_index"] = self.frame_index
        if self.compression is not None:
            record["compression"] = dict(self.compression)
        return record


def _text(ds, keyword: str, *, required: bool) -> str:
    value = ds.get(keyword)
    text = "" if value is None else str(value).strip()
    if required and not text:
        raise DicomMissingTagError(f"필수 정보가 없습니다: {keyword}")
    if any(ord(char) < 32 for char in text) or len(text) > 128:
        raise DicomInvalidValueError(f"{keyword} 값에 제어문자가 있거나 128자를 넘습니다.")
    return text


def _uid(ds, keyword: str) -> str:
    value = _text(ds, keyword, required=True)
    if len(value) > 64 or not _UID.fullmatch(value):
        raise DicomInvalidValueError(f"{keyword}가 DICOM UID 형식(PS3.5 9.1)이 아닙니다.")
    return value


def _integer(ds, keyword: str) -> int:
    value = ds.get(keyword)
    if value is None or str(value).strip() == "":
        raise DicomMissingTagError(f"필수 정보가 없습니다: {keyword}")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise DicomInvalidValueError(f"{keyword}가 정수가 아닙니다.") from None


def _number(ds, keyword: str, default: float) -> float:
    value = ds.get(keyword)
    if value is None or str(value).strip() == "":
        return default
    if isinstance(value, (list, tuple, MultiValue)):
        if not value:
            raise DicomInvalidValueError(f"{keyword}에 숫자 값이 없습니다.")
        value = value[0]          # multi-valued window: use the first (recorded)
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise DicomInvalidValueError(f"{keyword}가 숫자가 아닙니다.") from None
    if not math.isfinite(number):
        raise DicomInvalidValueError(f"{keyword}가 유한한 숫자가 아닙니다.")
    return number


def _date(ds) -> str:
    value = str(ds.get("StudyDate", "") or "").strip()
    if not re.fullmatch(r"[0-9]{8}", value):
        return ""
    try:
        return date(int(value[:4]), int(value[4:6]), int(value[6:])).isoformat()
    except ValueError:
        return ""


def _validate_window(center: float | None, width: float | None) -> None:
    if center is None and width is None:
        return
    if (center is None or width is None
            or not math.isfinite(center) or not math.isfinite(width) or width < 1):
        raise DicomInvalidValueError("Window Center와 Width가 함께 필요하며 LINEAR 폭은 1 이상이어야 합니다.")


def _window(ds, frame_voi=None) -> tuple[float | None, float | None]:
    voi = ds if frame_voi is None else frame_voi
    if ds.get("VOILUTSequence") or voi.get("VOILUTSequence"):
        raise DicomUnsupportedError("VOI LUT Sequence는 이번 단계에서 지원하지 않습니다. LINEAR Window Center/Width만 지원합니다.")
    presentation_lut_shape = _text(ds, "PresentationLUTShape", required=False)
    if presentation_lut_shape and presentation_lut_shape != "IDENTITY":
        raise DicomUnsupportedError("지원하지 않는 Presentation LUT Shape입니다. 이번 단계는 IDENTITY만 지원합니다.")
    function = _text(voi, "VOILUTFunction", required=False) or "LINEAR"
    if function != "LINEAR":
        raise DicomUnsupportedError("지원하지 않는 VOI LUT Function입니다. 이번 단계는 LINEAR만 지원합니다.")
    center = _number(voi, "WindowCenter", math.nan) if "WindowCenter" in voi else None
    width = _number(voi, "WindowWidth", math.nan) if "WindowWidth" in voi else None
    _validate_window(center, width)
    return center, width


def _sequence(ds, keyword: str, count: int):
    if ds is None or keyword not in ds:
        return None
    sequence = ds.get(keyword)
    if not isinstance(sequence, Sequence) or len(sequence) != count:
        raise DicomInvalidValueError(f"{keyword} 항목 수가 {count}개여야 합니다.")
    return sequence


def _frame_macro(shared, frame, keyword: str):
    shared_items = _sequence(shared, keyword, 1)
    frame_items = _sequence(frame, keyword, 1)
    if shared_items is not None and frame_items is not None:
        raise DicomInvalidValueError(f"{keyword}가 공유 그룹과 프레임별 그룹에 중복되어 있습니다.")
    items = frame_items if frame_items is not None else shared_items
    return None if items is None else items[0]


def _frame_display_settings(ds, shared, frame, *, enhanced_ct: bool):
    transform = _frame_macro(shared, frame, "PixelValueTransformationSequence")
    if enhanced_ct and transform is None:
        raise DicomInvalidValueError("Enhanced CT에 PixelValueTransformationSequence가 없습니다.")
    if transform is None:
        slope = _number(ds, "RescaleSlope", 1.0)
        intercept = _number(ds, "RescaleIntercept", 0.0)
    else:
        for keyword in ("RescaleSlope", "RescaleIntercept"):
            if isinstance(transform.get(keyword), MultiValue):
                raise DicomInvalidValueError(f"{keyword}는 프레임당 하나의 값이어야 합니다.")
        slope = _number(transform, "RescaleSlope", math.nan)
        intercept = _number(transform, "RescaleIntercept", math.nan)
        if not math.isfinite(slope) or not math.isfinite(intercept):
            raise DicomInvalidValueError("PixelValueTransformationSequence에 RescaleSlope와 RescaleIntercept가 필요합니다.")
        if enhanced_ct and _text(transform, "RescaleType", required=True) != "HU":
            raise DicomUnsupportedError("Enhanced CT는 HU 변환이 명시된 프레임만 지원합니다.")
    if slope == 0:
        raise DicomInvalidValueError("RescaleSlope가 0입니다.")
    return slope, intercept, _window(ds, _frame_macro(shared, frame, "FrameVOILUTSequence"))


def display_values(modality_values: np.ndarray, center: float | None, width: float | None,
                   inverted: bool) -> tuple[np.ndarray, DisplayMapping]:
    """Apply LINEAR, or min-max only when both window settings are absent."""
    values = modality_values.astype(np.float64)
    if not values.size or not np.isfinite(values).all():
        raise DicomInvalidValueError("표시할 픽셀 값이 유한한 숫자가 아닙니다.")
    _validate_window(center, width)
    if center is not None and width is not None:
        if width == 1:
            threshold = center - 0.5
            # A rounded-up boundary must not classify a value above the exact threshold as black.
            if math.fsum((center, -0.5, -threshold)) < 0:
                threshold = math.nextafter(threshold, -math.inf)
            mapped = np.where(values <= threshold, 0.0, 255.0)
        else:
            # Subtract the center before adding half a unit; c - 0.5 can round back to c.
            with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
                scaled = ((values - center) + 0.5) / (width - 1) + 0.5
                mapped = np.clip(scaled, 0.0, 1.0) * 255.0
        mapping = DisplayMapping("dicom_window", float(center), float(width), inverted)
    else:
        lowest, highest = float(values.min()), float(values.max())
        span = highest - lowest
        if not math.isfinite(span):
            raise DicomInvalidValueError("표시할 픽셀 값의 범위가 너무 큽니다.")
        mapped = np.zeros_like(values) if span == 0 else (values - lowest) / span * 255.0
        mapping = DisplayMapping("min_max", lowest + span / 2, span, inverted)
    if not np.isfinite(mapped).all():
        raise DicomInvalidValueError("표시 변환 결과가 유한한 숫자가 아닙니다.")
    result = np.clip(np.rint(mapped), 0, 255).astype(np.uint8)
    if inverted:
        result = 255 - result
    return result, mapping


_JPEG_SOF_MARKERS = {0xC0: "baseline", 0xC1: "extended", 0xF7: "jpeg-ls"}


def _jpeg_frame_header(frame: bytes) -> tuple[int, int, int, int]:
    """(precision, rows, columns, components) from the first SOF segment of a JPEG or JPEG-LS frame.

    Only the marker structure is read; no pixel is decoded. A missing or truncated header is corrupt.
    """
    data = bytes(frame)
    if data[:2] != b"\xff\xd8":
        raise DicomCorruptError("JPEG 프레임이 SOI 표지로 시작하지 않습니다.")
    position = 2
    while position + 4 <= len(data):
        if data[position] != 0xFF:
            raise DicomCorruptError("JPEG 프레임의 표지 구조가 올바르지 않습니다.")
        marker = data[position + 1]
        if marker == 0xFF:              # fill byte
            position += 1
            continue
        length = int.from_bytes(data[position + 2:position + 4], "big")
        if length < 2 or position + 2 + length > len(data):
            raise DicomCorruptError("JPEG 프레임의 세그먼트 길이가 올바르지 않습니다.")
        if marker in _JPEG_SOF_MARKERS:
            if length < 8:
                raise DicomCorruptError("JPEG 프레임 헤더가 잘렸습니다.")
            segment = data[position + 4:position + 2 + length]
            precision = segment[0]
            rows, columns = int.from_bytes(segment[1:3], "big"), int.from_bytes(segment[3:5], "big")
            return precision, rows, columns, segment[5]
        if marker in (0xD9, 0xDA):      # EOI or start of scan before any frame header
            break
        position += 2 + length
    raise DicomCorruptError("JPEG 프레임 헤더(SOF)를 찾지 못했습니다.")


def _compressed_pixels(ds, frame_count: int = 1, frame_index: int | None = None,
                       frames: list[bytes] | None = None) -> np.ndarray:
    """Decode one encapsulated frame. With frame_index None the original single-frame rules apply."""
    syntax = str(ds.file_meta.TransferSyntaxUID)
    plugin = COMPRESSED_PLUGINS[syntax]
    if plugin not in get_decoder(syntax).available_plugins:
        raise DicomUnsupportedError("압축 DICOM 디코더가 설치되지 않았습니다. 잠금 파일의 의존성을 설치하세요.")
    try:
        if frames is None:
            frames = list(generate_frames(ds.PixelData, number_of_frames=frame_count))
        if len(frames) != frame_count:
            raise DicomUnsupportedError("압축 원본에도 프레임이 정확히 1개 있어야 합니다." if frame_index is None
                                        else f"압축 프레임 수({len(frames)})가 NumberOfFrames({frame_count})와 다릅니다.")
        selected = 0 if frame_index is None else frame_index
        samples = int(ds.SamplesPerPixel)
        if plugin == "pylibjpeg":
            from openjpeg.utils import get_parameters

            # Check the codestream dimensions before allocating its decoded pixels.
            header = get_parameters(frames[selected])
            if (header["rows"] != ds.Rows or header["columns"] != ds.Columns
                    or header["samples_per_pixel"] != samples or header["precision"] != ds.BitsStored
                    or header["is_signed"] != bool(ds.PixelRepresentation)):
                raise DicomInvalidValueError("JPEG 2000 헤더와 DICOM의 크기, 채널 또는 픽셀 형식이 다릅니다.")
        elif plugin in ("pillow", "pyjpegls"):
            # JPEG Baseline (SOF0) and JPEG-LS (SOF55) frame headers, read before decoding.
            precision, rows, columns, components = _jpeg_frame_header(frames[selected])
            if (rows, columns, components) != (ds.Rows, ds.Columns, samples) or precision != ds.BitsStored:
                raise DicomInvalidValueError("JPEG 헤더와 DICOM의 크기, 채널 또는 비트 수가 다릅니다.")
        if frame_index is None:
            return pixel_array(ds, raw=True, decoding_plugin=plugin)
        return pixel_array(ds, index=frame_index, raw=True, decoding_plugin=plugin)
    except DicomReadError:
        raise
    except Exception as error:
        raise DicomCorruptError("압축 픽셀 데이터를 해석하지 못했습니다. 파일 손상과 압축 형식을 확인하세요.") from error


def _check_frame_request(frames: int, frame_index) -> None:
    """Multi-frame limits (#49 B-D01, B-D05): a valid index and a bounded frame count."""
    if isinstance(frame_index, (bool, np.bool_)) or not isinstance(frame_index, (int, np.integer)):
        raise DicomInvalidValueError("frame_index는 0 이상의 정수여야 합니다.")
    if frames < 1:
        raise DicomInvalidValueError(f"NumberOfFrames가 {frames}입니다. 1 이상이어야 합니다.")
    if frames > MAX_FRAMES:
        raise DicomUnsupportedError(f"프레임이 {frames}개입니다. 한 파일에 {MAX_FRAMES}개 이하만 지원합니다.")
    if not 0 <= int(frame_index) < frames:
        raise DicomUnsupportedError(f"요청한 프레임 {int(frame_index)}은 범위 밖입니다 (0 ≤ frame_index < {frames}).")


def _read_dataset(data: bytes, *, headers_only: bool = False) -> tuple[Dataset, str]:
    if not isinstance(data, bytes):
        raise TypeError("DICOM 원본은 bytes여야 합니다.")
    if not data:
        raise DicomCorruptError("비어 있는 파일입니다.")
    if len(data) > MAX_FILE_BYTES:
        raise DicomUnsupportedError("파일 크기가 20 MB를 초과했습니다. 이번 단계의 지원 범위가 아닙니다.")
    if len(data) < 132 or data[128:132] != b"DICM":
        raise DicomCorruptError("DICOM Part 10 파일 표지(128바이트 머리말 뒤 'DICM')가 없습니다. "
                                "손상됐거나 DICOM 파일이 아닙니다.")
    digest_before = sha256(data).hexdigest()
    try:
        return dcmread(BytesIO(data), force=False, stop_before_pixels=headers_only), digest_before
    except (InvalidDicomError, EOFError, ValueError, KeyError, OSError, TypeError) as error:
        raise DicomCorruptError("DICOM 구조를 읽지 못했습니다. 파일이 손상됐는지 확인하세요.") from error


def _inspect_dicom(data: bytes, frame_index: int | None = None, *, validate_all_frames: bool = False,
                   parsed: tuple[Dataset, str] | None = None, compressed_frames: list[bytes] | None = None):
    """Check the original metadata and decode the requested frame without allocating a display image."""
    ds, digest_before = parsed if parsed is not None else _read_dataset(data)
    meta = getattr(ds, "file_meta", None)
    if not meta:
        raise DicomCorruptError("DICOM File Meta 정보를 읽지 못했습니다. 파일이 손상됐는지 확인하세요.")
    transfer_syntax = str(getattr(meta, "TransferSyntaxUID", "") or "").strip()
    if not transfer_syntax:
        raise DicomMissingTagError("필수 정보가 없습니다: TransferSyntaxUID (File Meta)")
    if transfer_syntax not in SUPPORTED_TRANSFER_SYNTAXES:
        raise DicomUnsupportedError(f"지원하지 않는 전송 구문입니다: {transfer_syntax}. "
                                    "비압축 Little Endian, JPEG Baseline, JPEG-LS, JPEG 2000과 RLE Lossless만 "
                                    "지원합니다.")

    sop_class = _uid(ds, "SOPClassUID")
    if sop_class not in SUPPORTED_SOP_CLASSES:
        raise DicomUnsupportedError(f"지원하지 않는 SOP Class입니다: {sop_class}. "
                                    "이번 단계는 CT, MR, CR, DX, Secondary Capture 영상만 지원합니다.")
    if _uid(meta, "MediaStorageSOPClassUID") != sop_class:
        raise DicomInvalidValueError("File Meta와 데이터셋의 SOP Class UID가 다릅니다.")
    identifiers = {keyword: _uid(ds, keyword)
                   for keyword in ("StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID")}
    if _uid(meta, "MediaStorageSOPInstanceUID") != identifiers["SOPInstanceUID"]:
        raise DicomInvalidValueError("File Meta와 데이터셋의 SOP Instance UID가 다릅니다.")
    if len({sop_class, *identifiers.values()}) != 4:
        raise DicomInvalidValueError("검사, 시리즈, 객체와 SOP Class UID는 서로 달라야 합니다.")
    _text(ds, "PatientID", required=True)
    _text(ds, "IssuerOfPatientID", required=True)

    frames = _integer(ds, "NumberOfFrames") if "NumberOfFrames" in ds else 1
    if frame_index is None:
        if frames != 1:
            raise DicomUnsupportedError(f"프레임이 {frames}개인 영상입니다. 이번 단계는 단일 프레임만 지원합니다.")
    else:
        _check_frame_request(frames, frame_index)
        frame_index = int(frame_index)
    for keyword in ("Rows", "Columns", "BitsAllocated", "BitsStored", "HighBit", "PixelRepresentation",
                    "SamplesPerPixel", "PhotometricInterpretation", "PixelData"):
        if keyword not in ds:
            raise DicomMissingTagError(f"필수 정보가 없습니다: {keyword}")
    samples = _integer(ds, "SamplesPerPixel")
    photometric = _text(ds, "PhotometricInterpretation", required=True)
    color = samples == 3 and photometric in COLOR_PHOTOMETRICS
    if not color and (samples != 1 or photometric not in ("MONOCHROME1", "MONOCHROME2")):
        raise DicomUnsupportedError(f"지원하지 않는 채널 구성입니다 (현재 {photometric}, 채널 {samples}개). "
                                    "흑백(MONOCHROME1/2)과 컬러 RGB·YBR_FULL·YBR_FULL_422만 지원합니다.")
    rows, columns = _integer(ds, "Rows"), _integer(ds, "Columns")
    allocated, stored = _integer(ds, "BitsAllocated"), _integer(ds, "BitsStored")
    high_bit = _integer(ds, "HighBit")
    representation = _integer(ds, "PixelRepresentation")
    if color:
        if sop_class in ENHANCED_SOP_CLASSES:
            raise DicomUnsupportedError("Enhanced CT/MR은 흑백 영상만 지원합니다.")
        # #49 B-D03: 8-bit unsigned color only; no Rescale or VOI window applies to color pixels.
        if (allocated, stored, representation) != (8, 8, 0):
            raise DicomUnsupportedError(f"컬러 DICOM은 8비트 부호 없는 값만 지원합니다 (할당 {allocated}비트, "
                                        f"저장 {stored}비트, 부호 {representation}).")
        if _integer(ds, "PlanarConfiguration") not in (0, 1):
            raise DicomInvalidValueError("PlanarConfiguration은 0 또는 1이어야 합니다.")
        if _number(ds, "RescaleSlope", 1.0) != 1.0 or _number(ds, "RescaleIntercept", 0.0) != 0.0:
            raise DicomUnsupportedError("컬러 DICOM의 Rescale 변환은 지원하지 않습니다.")
        if photometric == "YBR_FULL_422" and transfer_syntax not in COMPRESSED_PLUGINS:
            raise DicomUnsupportedError("비압축 YBR_FULL_422는 지원하지 않습니다. 압축 JPEG의 YBR_FULL_422만 받습니다.")
    if transfer_syntax == str(JPEGBaseline8Bit) and (allocated, stored) != (8, 8):
        raise DicomUnsupportedError(f"JPEG Baseline({transfer_syntax})은 8비트 영상만 담을 수 있습니다 "
                                    f"(현재 할당 {allocated}비트, 저장 {stored}비트).")
    if allocated not in (8, 16) or not 1 <= stored <= allocated or representation not in (0, 1):
        raise DicomUnsupportedError(f"지원하지 않는 픽셀 형식입니다 (할당 {allocated}비트, 저장 {stored}비트, "
                                    f"부호 {representation}). 8 또는 16비트 정수만 지원합니다.")
    if not stored - 1 <= high_bit < allocated:
        raise DicomInvalidValueError(f"HighBit 값({high_bit})이 저장 비트({stored})와 할당 비트({allocated}) 범위에 맞지 않습니다.")
    if high_bit != stored - 1:
        raise DicomUnsupportedError(f"지원하지 않는 비트 정렬입니다 (저장 {stored}비트, HighBit {high_bit}). "
                                    "하위 비트 정렬(HighBit = BitsStored - 1)만 지원합니다.")
    if rows < 1 or columns < 1 or rows * columns > MAX_PIXELS:
        raise DicomUnsupportedError("영상 크기는 1픽셀 이상, 2,000만 픽셀 이하여야 합니다.")
    expected = rows * columns * samples * allocated // 8 * frames
    if rows * columns * frames > MAX_TOTAL_PIXELS:
        raise DicomUnsupportedError(f"전체 프레임의 픽셀 수가 {MAX_TOTAL_PIXELS:,}개를 넘습니다. 메모리 보호를 위해 거절합니다.")
    pixel_bytes = ds.PixelData
    compressed = transfer_syntax in COMPRESSED_PLUGINS
    if not isinstance(pixel_bytes, (bytes, bytearray)) or (not compressed and len(pixel_bytes) < expected):
        raise DicomCorruptError(f"픽셀 데이터가 부족합니다 (필요 {expected}바이트). 파일이 잘렸는지 확인하세요.")
    try:
        if frame_index is None:
            # Color is decoded raw (no YBR->RGB here) so every path converts exactly once in _color_display.
            decoded = (_compressed_pixels(ds) if compressed
                       else pixel_array(ds, raw=True) if color else ds.pixel_array)
        else:
            # Only the requested frame is decoded; other frames are never allocated.
            decoded = (_compressed_pixels(ds, frames, frame_index, compressed_frames) if compressed
                       else pixel_array(ds, index=frame_index, raw=True))
        stored_pixels = np.array(decoded, copy=True)
    except DicomReadError:
        raise
    except Exception as error:  # pydicom raises several types for broken pixel data
        raise DicomCorruptError("픽셀 데이터를 해석하지 못했습니다.") from error
    if stored_pixels.shape != ((rows, columns, 3) if color else (rows, columns)):
        raise DicomCorruptError("픽셀 배열 크기가 Rows/Columns(와 채널 수)와 다릅니다.")
    stored_pixels.setflags(write=False)

    if "ModalityLUTSequence" in ds and ds.get("ModalityLUTSequence"):
        raise DicomUnsupportedError("Modality LUT Sequence는 이번 단계에서 지원하지 않습니다. 선형 Rescale Slope/Intercept만 지원합니다.")
    if color:
        slope, intercept, window = 1.0, 0.0, (None, None)
    elif sop_class in ENHANCED_SOP_CLASSES:
        shared_items = _sequence(ds, "SharedFunctionalGroupsSequence", 1)
        per_frame = _sequence(ds, "PerFrameFunctionalGroupsSequence", frames)
        shared = shared_items[0] if shared_items is not None else None
        index = frame_index if frame_index is not None else 0
        enhanced_ct = sop_class == ENHANCED_CT_SOP_CLASS
        frame = per_frame[index] if per_frame is not None else None
        slope, intercept, window = _frame_display_settings(ds, shared, frame, enhanced_ct=enhanced_ct)
        if validate_all_frames and per_frame is not None:
            for k, other_frame in enumerate(per_frame):
                if k != index:
                    _frame_display_settings(ds, shared, other_frame, enhanced_ct=enhanced_ct)
    else:
        slope, intercept, window = _frame_display_settings(ds, None, None, enhanced_ct=False)
    with np.errstate(over="ignore", invalid="ignore"):
        modality_values = stored_pixels.astype(np.float64) * slope + intercept
    if not np.isfinite(modality_values).all():
        raise DicomInvalidValueError("Rescale 계산 결과가 유한한 숫자가 아닙니다.")
    if parsed is None and sha256(data).hexdigest() != digest_before:
        raise DicomCorruptError("읽는 중 원본 바이트가 바뀌었습니다.")
    return ds, stored_pixels, modality_values, digest_before, slope, intercept, window


PIXEL_GEOMETRY_SCHEMA = "b_dicom_pixel_geometry_v1"


def _spacing(ds, keyword: str) -> dict:
    """Read a two-value spacing tag without rejecting the file; malformed values stay visible as invalid."""
    value = ds[keyword].value if keyword in ds else None
    if value is None or value == "":
        return {"status": "absent", "values_mm": None, "raw": None}
    items = list(value) if isinstance(value, MultiValue) else [value]
    raw = [str(item) for item in items]
    try:
        values = [float(item) for item in items]
    except (TypeError, ValueError):
        return {"status": "invalid", "values_mm": None, "raw": raw}
    if len(values) != 2 or not all(math.isfinite(value) for value in values):
        return {"status": "invalid", "values_mm": None, "raw": raw}
    return {"status": "present", "values_mm": values, "raw": raw}


def _real_list(ds, keyword: str, count: int) -> list[float] | None:
    """Exactly `count` finite numbers, or None when absent or malformed (never guessed)."""
    value = ds[keyword].value if keyword in ds else None
    if value is None or value == "":
        return None
    items = list(value) if isinstance(value, MultiValue) else [value]
    try:
        numbers = [float(item) for item in items]
    except (TypeError, ValueError):
        return None
    return numbers if len(numbers) == count and all(math.isfinite(n) for n in numbers) else None


def _plane_geometry(ds) -> dict:
    """JSON-ready slice position facts for MPR (#49 B-D08). Missing or malformed values are None."""
    spacing = _real_list(ds, "PixelSpacing", 2)
    thickness = _real_list(ds, "SliceThickness", 1)
    between = _real_list(ds, "SpacingBetweenSlices", 1)
    return {
        "image_position_patient": _real_list(ds, "ImagePositionPatient", 3),
        "image_orientation_patient": _real_list(ds, "ImageOrientationPatient", 6),
        "pixel_spacing": spacing,
        "slice_thickness": thickness[0] if thickness else None,
        "spacing_between_slices": between[0] if between else None,
        "frame_of_reference_uid": _text(ds, "FrameOfReferenceUID", required=False),
    }


def _pixel_geometry(ds, source_id: str, frame_index: int = 0) -> dict:
    """JSON-ready raw facts needed to decide a measurement calibration (no patient identifiers)."""
    geometry = {
        "schema": PIXEL_GEOMETRY_SCHEMA,
        "source_id": source_id,
        "file_format": "DICOM",
        "sop_class_uid": str(ds.SOPClassUID),
        "modality": _text(ds, "Modality", required=False),
        "frame_count": int(ds.get("NumberOfFrames", 1)),
        "rows": int(ds.Rows),
        "columns": int(ds.Columns),
        "pixel_spacing": _spacing(ds, "PixelSpacing"),
        "imager_pixel_spacing": _spacing(ds, "ImagerPixelSpacing"),
        "pixel_spacing_calibration_type": _text(ds, "PixelSpacingCalibrationType", required=False),
        # #49 B-T03: independent CT check of PixelSpacing (columns x spacing should match it).
        "reconstruction_diameter_mm": (_real_list(ds, "ReconstructionDiameter", 1) or [None])[0],
    }
    if geometry["frame_count"] > 1:
        geometry["frame_index"] = frame_index
    return geometry


def read_dicom(name: str, data: bytes) -> DicomImport:
    """Validate one single-frame DICOM file and return its identifiers, stored pixels and display image.

    Multi-frame files are rejected here exactly as before; use read_dicom_frame for them.
    """
    return _build_import(name, data, None)


_PARSED_MULTIFRAME_LOCK = threading.Lock()
_PARSED_MULTIFRAME_CACHE: OrderedDict[str, tuple[tuple[Dataset, bytes], list[bytes] | None]] = OrderedDict()
_MAX_PARSED_MULTIFRAME_CACHE = 2


def read_dicom_frame(
    name: str,
    data: bytes,
    frame_index: int = 0,
    *,
    cache_key: str | None = None,
) -> DicomImport:
    """Read one frame of a single- or multi-frame DICOM (#49 B-D01).

    Only the requested frame is decoded. Requires 0 <= frame_index < NumberOfFrames; an
    out-of-range, boolean or non-integer index is rejected. For a single-frame file
    read_dicom_frame(name, data, 0) returns the same record as read_dicom(name, data).
    The original bytes and their SHA-256 are those of the whole file, never of one frame.
    When `cache_key` (the verified immutable original SHA-256 key) is provided for a
    multi-frame DICOM, the parsed dataset and encapsulated frame table are cached in a
    bounded 2-entry LRU so subsequent frames skip re-parsing the entire file.
    """
    if not cache_key:
        return _build_import(name, data, frame_index)

    with _PARSED_MULTIFRAME_LOCK:
        cached = _PARSED_MULTIFRAME_CACHE.get(cache_key)
        if cached is not None:
            _PARSED_MULTIFRAME_CACHE.move_to_end(cache_key)
    if cached is not None:
        parsed, frames = cached
        return _build_import(name, data, frame_index, parsed=parsed, compressed_frames=frames)

    parsed = _read_dataset(data)
    ds, _ = parsed
    raw_count = ds.get("NumberOfFrames")
    try:
        num_frames = int(raw_count) if raw_count is not None else 1
    except (TypeError, ValueError):
        num_frames = 1

    frames: list[bytes] | None = None
    if num_frames > 1 and str(ds.file_meta.TransferSyntaxUID) in COMPRESSED_PLUGINS:
        try:
            frames = list(generate_frames(ds.PixelData, number_of_frames=num_frames))
        except Exception as error:
            raise DicomCorruptError("압축 픽셀 데이터를 해석하지 못했습니다. 파일 손상과 압축 형식을 확인하세요.") from error

    result = _build_import(name, data, frame_index, parsed=parsed, compressed_frames=frames)
    if num_frames > 1:
        with _PARSED_MULTIFRAME_LOCK:
            _PARSED_MULTIFRAME_CACHE[cache_key] = (parsed, frames)
            _PARSED_MULTIFRAME_CACHE.move_to_end(cache_key)
            while len(_PARSED_MULTIFRAME_CACHE) > _MAX_PARSED_MULTIFRAME_CACHE:
                _PARSED_MULTIFRAME_CACHE.popitem(last=False)
    return result


def read_dicom_frames(name: str, data: bytes, frame_count: int) -> Iterator[DicomImport]:
    """Decode frames from one immutable original, parsing the dataset and encapsulation once."""
    parsed = _read_dataset(data)
    ds, _ = parsed
    yield _build_import(name, data, 0, parsed=parsed)
    frames = None
    if str(ds.file_meta.TransferSyntaxUID) in COMPRESSED_PLUGINS:
        try:
            frames = list(generate_frames(ds.PixelData, number_of_frames=int(ds.NumberOfFrames)))
        except Exception as error:
            raise DicomCorruptError("압축 픽셀 데이터를 해석하지 못했습니다. 파일 손상과 압축 형식을 확인하세요.") from error
    for k in range(1, frame_count):
        yield _build_import(name, data, k, parsed=parsed, compressed_frames=frames)


def _compression_record(ds) -> dict | None:
    """Explicit lossy-compression facts (#49 B-D03). None for uncompressed files without the tag."""
    syntax = str(ds.file_meta.TransferSyntaxUID)
    tag = _text(ds, "LossyImageCompression", required=False)
    if syntax not in COMPRESSED_PLUGINS and not tag:
        return None
    lossy_syntax = syntax in LOSSY_TRANSFER_SYNTAXES
    return {"transfer_syntax": SUPPORTED_TRANSFER_SYNTAXES[syntax], "lossy": lossy_syntax or tag == "01",
            "lossy_transfer_syntax": lossy_syntax, "lossy_image_compression": tag}


def _color_display(ds, stored_pixels: np.ndarray) -> np.ndarray:
    """8-bit RGB for display. YBR_FULL / YBR_FULL_422 pixels are converted; RGB is shown as is."""
    photometric = _text(ds, "PhotometricInterpretation", required=True)
    if photometric == "RGB":
        return np.array(stored_pixels, dtype=np.uint8, copy=True)
    from pydicom.pixels.processing import convert_color_space

    return np.asarray(convert_color_space(np.array(stored_pixels, copy=True), "YBR_FULL", "RGB"), dtype=np.uint8)


def _build_import(name: str, data: bytes, frame_index: int | None, *, parsed: tuple[Dataset, str] | None = None,
                  compressed_frames: list[bytes] | None = None) -> DicomImport:
    ds, stored_pixels, modality_values, source_id, slope, intercept, window = _inspect_dicom(
        data, frame_index, parsed=parsed, compressed_frames=compressed_frames,
    )
    frame = 0 if frame_index is None else int(frame_index)
    photometric = _text(ds, "PhotometricInterpretation", required=True)
    if stored_pixels.ndim == 3:
        rgb = _color_display(ds, stored_pixels)
        mapping = DisplayMapping(COLOR_DISPLAY_METHOD, 127.5, 256.0, False)
        display_image = Image.fromarray(rgb, mode="RGB")
    else:
        center, width = window
        display, mapping = display_values(modality_values, center, width, photometric == "MONOCHROME1")
        display_image = Image.fromarray(np.stack([display] * 3, axis=-1))
    return DicomImport(
        source_id=source_id, file_name=str(name), byte_count=len(data),
        transfer_syntax_uid=str(ds.file_meta.TransferSyntaxUID), sop_class_uid=str(ds.SOPClassUID),
        sop_uid=str(ds.SOPInstanceUID), study_uid=str(ds.StudyInstanceUID),
        series_uid=str(ds.SeriesInstanceUID), patient_issuer=_text(ds, "IssuerOfPatientID", required=True),
        patient_id=_text(ds, "PatientID", required=True),
        modality=_text(ds, "Modality", required=False), body_region=_text(ds, "BodyPartExamined", required=False),
        study_date=_date(ds), frame_count=int(ds.get("NumberOfFrames", 1)), rows=int(ds.Rows), columns=int(ds.Columns),
        bits_allocated=int(ds.BitsAllocated), bits_stored=int(ds.BitsStored),
        pixel_representation=int(ds.PixelRepresentation), photometric=photometric,
        rescale_slope=slope, rescale_intercept=intercept,
        display=mapping, stored_pixels=stored_pixels,
        display_image=display_image, original_bytes=data,
        pixel_geometry=_pixel_geometry(ds, source_id, frame), frame_index=frame,
        compression=_compression_record(ds), plane_geometry=_plane_geometry(ds),
    )


def to_viewer_source(imported: DicomImport) -> ViewerSource:
    """The viewer/processing contract: full-size RGB display image + untouched original bytes."""
    return ViewerSource(imported.source_id, imported.file_name, "DICOM", imported.byte_count,
                        imported.display_image.copy(), original_bytes=imported.original_bytes)


def load_dicom_source(name: str, data: bytes) -> ViewerSource:
    """Drop-in counterpart of viewer.load_image for .dcm files (A wires the branch)."""
    return to_viewer_source(read_dicom(name, data))


def _storage_metadata_from_dataset(ds):
    from src.pacs.domains.dicom.dicom_instance_store import DicomMetadata
    from src.pacs.shared.patient_study_identity import PatientIdentity

    return DicomMetadata(PatientIdentity(_text(ds, "IssuerOfPatientID", required=True),
                                        _text(ds, "PatientID", required=True)),
                         str(ds.StudyInstanceUID), str(ds.SeriesInstanceUID), str(ds.SOPInstanceUID),
                         str(ds.SOPClassUID), int(ds.get("NumberOfFrames", 1)),
                         _text(ds, "Modality", required=False), _text(ds, "BodyPartExamined", required=False))


def storage_stack_plane(data: bytes):
    """Read geometry from an immutable registered original without decoding its pixels."""
    ds, _ = _read_dataset(data, headers_only=True)
    return _storage_metadata_from_dataset(ds), _plane_geometry(ds)


def _storage_metadata_for_frame(data: bytes, frame_index: int | None):
    ds, *_ = _inspect_dicom(data, frame_index, validate_all_frames=True)
    return _storage_metadata_from_dataset(ds)


def storage_metadata(data: bytes):
    """Decoder for C's register_dicom_original: original bytes -> C's DicomMetadata.

    C's modules live on feature/C-patient-study-storage; they are imported lazily so
    this branch works on its own. Unsupported or broken input raises, as C expects.
    """
    return _storage_metadata_for_frame(data, None)


def storage_metadata_multiframe(data: bytes):
    """Decoder for single- or multi-frame DICOM registration and reopening (BC 3rd-round)."""
    return _storage_metadata_for_frame(data, 0)
