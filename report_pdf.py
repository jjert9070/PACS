"""C-D10: Pure-Python PDF 1.4 generator for saved PACS review report snapshots.

Produces deterministic, standards-compliant PDF 1.4 bytes without external PDF
dependencies: ASCII clinical identifiers, calibration/measurement summaries, and
version metadata are emitted as selectable PDF text, and the representative
frame (plus optional rendered Unicode note block) is embedded via Pillow.
"""

from __future__ import annotations

from io import BytesIO
import math
import textwrap

from PIL import Image, ImageDraw, ImageFont


_PAGE_W = 595
_PAGE_H = 842


def _pdf_escape(text: str) -> bytes:
    cleaned = "".join(ch if 32 <= ord(ch) <= 126 else "?" for ch in str(text))
    escaped = cleaned.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return escaped.encode("ascii")


def _format_measurement(item: dict) -> str:
    kind = item.get("kind", "unknown")
    label = item.get("label", "")
    meas = item.get("measurement") or {}
    px = meas.get("pixel_value")
    px_unit = meas.get("pixel_unit", "")
    phys = meas.get("physical_value")
    phys_unit = meas.get("physical_unit")
    status = meas.get("calibration_status", "unverified")
    px_text = f"{px:.2f} {px_unit}" if isinstance(px, float) else f"{px} {px_unit}"
    if phys is not None and phys_unit:
        phys_text = f"{phys:.2f} {phys_unit}" if isinstance(phys, float) else f"{phys} {phys_unit}"
    else:
        phys_text = "N/A (unverified)"
    tag = f" [{label}]" if label and all(32 <= ord(c) <= 126 for c in label) else ""
    return f"- {kind}{tag}: pixel={px_text}, physical={phys_text}, status={status}"


def _encode_jpeg_rgb(image: Image.Image, max_w: int = 480, max_h: int = 320) -> tuple[bytes, int, int]:
    rgb = image.convert("RGB")
    w, h = rgb.size
    if w < 1 or h < 1:
        raise ValueError("대표 프레임 이미지 크기가 비어 있습니다.")
    scale = min(max_w / w, max_h / h, 1.0)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    if (new_w, new_h) != (w, h):
        rgb = rgb.resize((new_w, new_h), Image.Resampling.BILINEAR)
    buf = BytesIO()
    rgb.save(buf, format="JPEG", quality=88)
    return buf.getvalue(), new_w, new_h


def _render_note_image(note: str) -> tuple[bytes, int, int] | None:
    """Render non-ASCII notes (e.g. Korean) as an embedded strip if needed."""
    if not note or all(32 <= ord(ch) <= 126 or ch in "\r\n\t" for ch in note):
        return None
    font = None
    for candidate in (
        "C:/Windows/Fonts/malgun.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ):
        try:
            font = ImageFont.truetype(candidate, 14)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()
    lines = []
    for raw in note.splitlines() or [""]:
        lines.extend(textwrap.wrap(raw, width=42) or [""])
    lines = lines[:14]
    width = 500
    line_h = 20
    height = max(36, 16 + line_h * len(lines))
    canvas = Image.new("RGB", (width, height), (248, 249, 250))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, width - 1, height - 1), outline=(200, 205, 210))
    y = 8
    for line in lines:
        draw.text((10, y), line, fill=(25, 28, 32), font=font)
        y += line_h
    buf = BytesIO()
    canvas.save(buf, format="JPEG", quality=90)
    return buf.getvalue(), width, height


def render_report_pdf(snapshot: dict, representative_image: Image.Image | None = None) -> bytes:
    """Render a validated saved report snapshot into PDF 1.4 bytes.

    Requires a snapshot containing schema 'pacs_report_v1', report_id, study_id,
    source_ref, note, annotations, and revision. Never embeds patient secrets
    beyond the report snapshot's declared identifiers.
    """
    if not isinstance(snapshot, dict) or snapshot.get("schema") != "pacs_report_v1":
        raise ValueError("PDF로 변환할 저장된 보고서 스냅샷(pacs_report_v1)이 필요합니다.")
    source_ref = snapshot.get("source_ref")
    if not isinstance(source_ref, dict):
        raise ValueError("보고서 스냅샷에 source_ref가 필요합니다.")
    if representative_image is not None and not isinstance(representative_image, Image.Image):
        raise TypeError("대표 프레임 이미지는 PIL Image여야 합니다.")

    lines = [
        ("F2", 15, "PACS Review Report (Non-Diagnostic / Academic Snapshot)"),
        ("F1", 10, f"Report ID: {snapshot.get('report_id', '')}"),
        ("F1", 10, f"Revision: {snapshot.get('revision', 1)} | Saved At: {snapshot.get('saved_at', 'pending')}"),
        ("F1", 10, f"Author UID: {snapshot.get('author_uid', source_ref.get('owner_uid', ''))}"),
        ("F1", 10, f"Study ID: {snapshot.get('study_id', source_ref.get('study_id', ''))}"),
        ("F1", 10, f"Series ID: {source_ref.get('series_id', '')}"),
        ("F1", 10, f"Object ID: {source_ref.get('object_id', '')}"),
        ("F1", 10, f"Format: {source_ref.get('file_format', '')} | Frame Index: {source_ref.get('frame_index', 0)} "
                   f"| Size: {source_ref.get('width', '')}x{source_ref.get('height', '')} px"),
        ("F1", 9, f"Source SHA-256: {source_ref.get('source_id', '')}"),
    ]
    if snapshot.get("source_review_id"):
        lines.append((
            "F1", 10,
            f"Frozen Review Ref: {snapshot.get('source_review_id')} (rev {snapshot.get('source_review_revision', '')})",
        ))

    annotations = snapshot.get("annotations") or []
    lines.append(("F2", 11, f"Measurements / Annotations ({len(annotations)})"))
    if not annotations:
        lines.append(("F1", 10, "- None"))
    else:
        for item in annotations[:12]:
            lines.append(("F1", 9, _format_measurement(item)))

    note = str(snapshot.get("note", ""))
    lines.append(("F2", 11, "Review Memo"))
    ascii_note = all(32 <= ord(ch) <= 126 or ch in "\r\n\t" for ch in note)
    if not note.strip():
        lines.append(("F1", 10, "(empty)"))
    elif ascii_note:
        for raw in note.splitlines():
            for wrapped in textwrap.wrap(raw, width=82) or [""]:
                lines.append(("F1", 10, wrapped))
    else:
        lines.append(("F1", 9, "[Unicode memo rendered below; char_count=" + str(len(note)) + "]"))

    note_img = _render_note_image(note)
    frame_img = _encode_jpeg_rgb(representative_image) if representative_image is not None else None

    stream_parts: list[bytes] = []
    y = _PAGE_H - 48
    for font_name, font_size, text in lines:
        if y < 60:
            break
        stream_parts.append(
            b"BT /" + font_name.encode("ascii") + f" {font_size} Tf 48 {y} Td (".encode("ascii")
            + _pdf_escape(text) + b") Tj ET\n"
        )
        y -= (font_size + 6)

    xobjects: list[tuple[str, bytes, int, int]] = []
    if note_img is not None:
        jpeg_bytes, img_w, img_h = note_img
        draw_w = min(499, img_w)
        draw_h = int(round(img_h * (draw_w / img_w)))
        if y - draw_h >= 40:
            y -= draw_h + 6
            xobjects.append(("ImNote", jpeg_bytes, img_w, img_h))
            stream_parts.append(f"q {draw_w} 0 0 {draw_h} 48 {y} cm /ImNote Do Q\n".encode("ascii"))

    if frame_img is not None:
        jpeg_bytes, img_w, img_h = frame_img
        avail_h = max(80, y - 54)
        scale = min(499 / img_w, avail_h / img_h, 1.0)
        draw_w = max(1, int(round(img_w * scale)))
        draw_h = max(1, int(round(img_h * scale)))
        img_y = max(44, y - draw_h - 10)
        xobjects.append(("ImFrame", jpeg_bytes, img_w, img_h))
        stream_parts.append(f"q {draw_w} 0 0 {draw_h} 48 {img_y} cm /ImFrame Do Q\n".encode("ascii"))

    content_stream = b"".join(stream_parts)

    # Assemble PDF 1.4 objects
    # 1: Catalog, 2: Pages, 3: Page, 4: Font F1 (Helvetica), 5: Font F2 (Helvetica-Bold), 6: Content, 7..: XObjects
    objects: list[bytes] = []
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")

    xobj_entries = " ".join(f"/{name} {7 + idx} 0 R" for idx, (name, _, _, _) in enumerate(xobjects))
    xobj_dict = f" /XObject << {xobj_entries} >>" if xobj_entries else ""
    page_dict = (
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_W} {_PAGE_H}] "
        f"/Resources << /Font << /F1 4 0 R /F2 5 0 R >>{xobj_dict} >> /Contents 6 0 R >>"
    ).encode("ascii")
    objects.append(page_dict)
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    objects.append(
        f"<< /Length {len(content_stream)} >>\nstream\n".encode("ascii")
        + content_stream
        + b"endstream"
    )
    for _, jpeg_bytes, img_w, img_h in xobjects:
        objects.append(
            f"<< /Type /XObject /Subtype /Image /Width {img_w} /Height {img_h} "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpeg_bytes)} >>\n".encode("ascii")
            + b"stream\n" + jpeg_bytes + b"\nendstream"
        )

    out = BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{idx} 0 obj\n".encode("ascii"))
        out.write(body)
        out.write(b"\nendobj\n")
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.write(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.write(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return out.getvalue()
