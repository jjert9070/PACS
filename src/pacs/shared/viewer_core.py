"""Framework-free image validation, viewing transforms, and display tone helpers.

Extracted from legacy Streamlit `viewer.py` so core DICOM decoding, storage,
and FastAPI endpoints have zero dependency on Streamlit.
"""

from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 20_000_000
TONE_MIN = 50
TONE_MAX = 150
TONE_DEFAULT = 100
VIEW_DEFAULTS = {
    "viewer_zoom": 1.0,
    "viewer_x": 50,
    "viewer_y": 50,
    "viewer_turns": 0,
    "viewer_flip_horizontal": False,
    "viewer_flip_vertical": False,
    "viewer_brightness": TONE_DEFAULT,
    "viewer_contrast": TONE_DEFAULT,
}

# Pillow names rotation constants by their counterclockwise angles.
CLOCKWISE_ROTATION = (
    None,
    Image.Transpose.ROTATE_270,
    Image.Transpose.ROTATE_180,
    Image.Transpose.ROTATE_90,
)


class ViewerInputError(ValueError):
    """A file cannot be safely displayed within this starter's support limits."""


class ProcessingPending(Exception):
    """A processor has no applied result yet; display guidance, not an error."""


@dataclass(frozen=True)
class ViewerSource:
    source_id: str
    name: str
    file_format: str
    byte_count: int
    image: Image.Image
    original_bytes: bytes = field(default=b"", repr=False, kw_only=True)


@dataclass(frozen=True)
class ViewTransform:
    """Crop in source coordinates, then rotate and flip along the display axes."""

    box: tuple[int, int, int, int]
    turns: int = 0
    flip_horizontal: bool = False
    flip_vertical: bool = False

    def apply(self, image: Image.Image) -> Image.Image:
        preview = image.crop(self.box)
        rotation = CLOCKWISE_ROTATION[self.turns % 4]
        if rotation is not None:
            preview = preview.transpose(rotation)
        if self.flip_horizontal:
            preview = preview.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if self.flip_vertical:
            preview = preview.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        return preview


def adjust_display_tone(preview: Image.Image, brightness: int, contrast: int) -> Image.Image:
    """Apply the same 8-bit mapping to both panes, using a fixed contrast midpoint."""
    if brightness == contrast == TONE_DEFAULT:
        return preview

    brightness_factor = brightness / 100
    contrast_factor = contrast / 100
    midpoint = 127.5
    table = [
        max(0, min(255, round((value * brightness_factor - midpoint) * contrast_factor + midpoint)))
        for value in range(256)
    ]
    if preview.has_transparency_data:
        return preview.convert("RGBA").point(table * 3 + list(range(256)))
    if preview.mode == "L":
        return preview.point(table)
    return preview.convert("RGB").point(table * 3)


def load_image(
    name: str,
    data: bytes,
    *,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_pixels: int = MAX_PIXELS,
) -> ViewerSource:
    """Validate the actual file, decode fully, and preserve the original bytes."""
    if not isinstance(name, str) or not isinstance(data, bytes):
        raise ViewerInputError("파일명은 문자열, 원본 내용은 바이트여야 합니다.")
    suffix = Path(name).suffix.lower()
    expected = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}.get(suffix)
    if expected is None:
        raise ViewerInputError("이 입력은 PNG 또는 JPEG 파일이어야 합니다.")
    if not data or len(data) > max_file_bytes:
        raise ViewerInputError("비어 있는 파일이거나 파일 크기가 20 MB를 초과했습니다.")
    if expected == "PNG":
        # PNG signature + first chunk length/type, followed by 13 IHDR bytes
        # and its CRC. Bit depth follows the 4-byte width and 4-byte height.
        # Read before Pillow, which exposes 16-bit color PNG as RGB/RGBA.
        if len(data) < 33 or data[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR":
            raise ViewerInputError("PNG 헤더가 올바르지 않거나 파일이 손상되었습니다.")
        bit_depth = data[24]
        if bit_depth > 8:
            raise ViewerInputError(f"{bit_depth}비트 PNG는 지원하지 않습니다. 8비트 이하 PNG를 선택하세요.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data), formats=(expected,)) as opened:
                if opened.format != expected:
                    raise ViewerInputError("파일 확장자와 실제 영상 형식이 다릅니다.")
                if opened.width * opened.height > max_pixels:
                    raise ViewerInputError("영상 크기는 2,000만 픽셀 이하여야 합니다.")
                if getattr(opened, "n_frames", 1) != 1:
                    raise ViewerInputError("여러 프레임 영상은 지원하지 않습니다. 단일 영상으로 선택하세요.")
                if opened.mode not in {"1", "L", "P", "RGB", "RGBA", "CMYK"}:
                    raise ViewerInputError("8비트 표시용 영상을 선택하세요. 고비트 영상은 아직 지원하지 않습니다.")
                opened.load()
                image = ImageOps.exif_transpose(opened).convert("RGB")
    except ViewerInputError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError,
            Image.DecompressionBombWarning, Image.DecompressionBombError) as error:
        raise ViewerInputError("영상 파일을 읽을 수 없습니다. 손상 여부와 파일 형식을 확인하세요.") from error
    return ViewerSource(sha256(data).hexdigest(), name, expected, len(data), image, original_bytes=data)


def sample_image_bytes() -> bytes:
    """Generate a deterministic grayscale test image without patient data."""
    width, height = 640, 480
    pixels = bytes(
        235 if 220 <= x < 420 and 140 <= y < 340 else x * 255 // (width - 1)
        for y in range(height) for x in range(width)
    )
    stream = BytesIO()
    Image.frombytes("L", (width, height), pixels).save(stream, format="PNG")
    return stream.getvalue()


def viewport_box(size: tuple[int, int], zoom: float, x: int, y: int) -> tuple[int, int, int, int]:
    """Return original-image pixel bounds; x/y select a position in available travel."""
    if not 1 <= zoom <= 4 or not 0 <= x <= 100 or not 0 <= y <= 100:
        raise ValueError("Invalid viewing position or zoom")
    width, height = size
    view_width, view_height = max(1, round(width / zoom)), max(1, round(height / zoom))
    left = round((width - view_width) * x / 100)
    top = round((height - view_height) * y / 100)
    return left, top, left + view_width, top + view_height
