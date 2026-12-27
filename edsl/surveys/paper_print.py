"""Arrange original feedback cards on printer stock without scaling or reissuing IDs."""

import base64
import io
import json
from copy import copy


def print_sheets(data: bytes, stock="letter", copies=None):
    """Return a cut-ready PDF and counts. Numbered cards are always used once."""
    try:
        from PyPDF2 import PdfReader, PdfWriter, Transformation
        from PyPDF2.generic import RectangleObject
        from reportlab.lib.pagesizes import A4, letter
        from reportlab.pdfgen.canvas import Canvas
    except ImportError as exc:
        from edsl.utilities.optional_packages import missing_package

        raise missing_package("Preparing print sheets", "edsl[paper]", exc) from exc

    if stock not in ("letter", "a4"):
        raise ValueError("Choose letter or a4 printer stock.")
    reader = PdfReader(io.BytesIO(data))
    prefix = "EDSL-PAPER-1:"
    raw = (reader.metadata or {}).get("/Keywords", "")
    mixed = raw.startswith("EDSL-PAPER-2:")
    if not mixed and not raw.startswith(prefix):
        raise ValueError("Use an original EDSL feedback card PDF.")
    manifest = json.loads(base64.b64decode(raw[len(prefix) :], validate=True))
    parts = manifest if mixed else [manifest]
    if not parts or any(
        info.get("pages") != 1
        or info.get("canvas_size", [0, 0])[1] != 432
        or info.get("canvas_size") != parts[0].get("canvas_size")
        or info.get("fillable")
        for info in parts
    ):
        raise ValueError("Use a single-sided feedback card without interactive fields.")
    packets = sum(info["packets"] for info in parts)
    if len(reader.pages) != (packets or 1):
        raise ValueError("Card count does not match the original layout.")
    if packets and copies is not None:
        raise ValueError(
            "Numbered cards cannot be copied. Register more packets instead."
        )
    sw, sh = letter if stock == "letter" else A4
    box = reader.pages[0].mediabox
    w, h = float(box.width), float(box.height)
    # Landscape cards stacked vertically fit two on most sheets. Never shrink.
    rotate = h <= sw + 0.001 and 2 * w <= sh + 0.001
    capacity = 2 if rotate else 1
    width, height = (h, w) if rotate else (w, h)
    if not (0 < width <= sw + 0.001 and 0 < height <= sh + 0.001):
        raise ValueError("Cards do not fit the selected printer stock.")
    total = packets or (capacity if copies is None else copies)
    if not 1 <= total <= 500:
        raise ValueError("Print 1 to 500 cards.")
    writer = PdfWriter()
    for start in range(0, total, capacity):
        buf = io.BytesIO()
        guides = Canvas(buf, pagesize=(sw, sh))
        guides.setStrokeColorRGB(0.32, 0.36, 0.37)
        guides.setLineWidth(0.35)
        placements = []
        for slot in range(min(capacity, total - start)):
            x = (sw - width) / 2
            y = sh / 2 - height if capacity == 2 else (sh - height) / 2
            if capacity == 2 and slot == 0:
                y = sh / 2
            placements.append((x, y))
            for left, dx in ((x, -1), (x + width, 1)):
                for bottom, dy in ((y, -1), (y + height, 1)):
                    if x >= 4:
                        guides.line(
                            left + dx * 2, bottom, left + dx * min(14, x), bottom
                        )
                    if (capacity == 1 or abs(bottom - sh / 2) > 1) and (
                        sh - capacity * height
                    ) / 2 >= 4:
                        guides.line(
                            left,
                            bottom + dy * 2,
                            left,
                            bottom + dy * min(14, (sh - capacity * height) / 2),
                        )
        if capacity == 2 and sw - width < 8:
            # Full-bleed half sheets have no exterior room for crop marks.
            guides.line(0, sh / 2, sw, sh / 2)
        guides.showPage()
        guides.save()
        sheet = PdfReader(io.BytesIO(buf.getvalue())).pages[0]
        for slot, (x, y) in enumerate(placements):
            card = copy(reader.pages[start + slot if packets else 0])
            transform = (
                Transformation().rotate(90).translate(x + h, y)
                if rotate
                else Transformation().translate(x, y)
            )
            card.add_transformation(transform)
            card.trimbox = RectangleObject((x, y, x + width, y + height))
            sheet.merge_page(card)
        writer.add_page(sheet)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), dict(
        cards=total,
        sheets=len(writer.pages),
        per_sheet=capacity,
        stock=stock,
        registered=mixed or parts[0]["live"],
    )
