"""A's pure conversion between displayed CSS pixels and original pixel indices."""

import math

from src.pacs.shared.viewer_core import ViewTransform


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def transformed_size(transform):
    left, top, right, bottom = transform.box
    width, height = right - left, bottom - top
    if width < 1 or height < 1:
        raise ValueError("표시 범위가 비어 있습니다.")
    return (height, width) if transform.turns % 2 else (width, height)


def original_pixel(point, image_rect, transform: ViewTransform):
    """The right/bottom display edges and letterboxing are outside the image."""
    if (not isinstance(point, (list, tuple)) or len(point) != 2
            or not isinstance(image_rect, (list, tuple)) or len(image_rect) != 4
            or not all(_number(v) for v in (*point, *image_rect))):
        raise ValueError("표시 좌표를 확인하세요.")
    x, y = point
    left, top, width, height = image_rect
    if width <= 0 or height <= 0 or not (left <= x < left + width and top <= y < top + height):
        raise ValueError("영상 바깥이나 여백의 조작은 적용하지 않았습니다.")
    rotated_width, rotated_height = transformed_size(transform)
    if not math.isclose(width / height, rotated_width / rotated_height, rel_tol=0.01):
        raise ValueError("영상 표시 크기가 달라졌습니다. 다시 조작하세요.")
    u = min(max(math.floor((x - left) / width * rotated_width), 0), rotated_width - 1)
    v = min(max(math.floor((y - top) / height * rotated_height), 0), rotated_height - 1)
    if transform.flip_horizontal:
        u = rotated_width - 1 - u
    if transform.flip_vertical:
        v = rotated_height - 1 - v
    crop_left, crop_top, right, bottom = transform.box
    crop_width, crop_height = right - crop_left, bottom - crop_top
    turns = transform.turns % 4
    if turns == 1:
        u, v = v, crop_height - 1 - u
    elif turns == 2:
        u, v = crop_width - 1 - u, crop_height - 1 - v
    elif turns == 3:
        u, v = crop_width - 1 - v, u
    return crop_left + u, crop_top + v


def gesture_geometry(event, transform):
    first = original_pixel(event["start"], event["image_rect"], transform)
    last = original_pixel(event["end"], event["image_rect"], transform)
    if event["tool"] == "line":
        return {"kind": "line", "points": [list(first), list(last)]}
    if event["tool"] in {"rectangle", "roi"}:
        return {"kind": "rectangle", "bounds": [min(first[0], last[0]), min(first[1], last[1]),
                                                   max(first[0], last[0]) + 1, max(first[1], last[1]) + 1]}
    return {"kind": "select", "point": first}
