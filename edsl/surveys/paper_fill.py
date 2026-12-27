"""Mark copies of EDSL-generated PDFs locally. No network calls or answer keys."""

import base64
import io
import json
from copy import copy
from pathlib import Path

from .paper_draw import print_text
from .paper_fields import axis_index, split_answer


def _mark(canvas, field, answer, height):
    from reportlab.lib.utils import simpleSplit

    if answer is None:
        return
    if "parts" in field:
        values = split_answer(field, answer)
        if field["parts"] and field["parts"][0].get("bracket"):
            part = field["parts"][0]
            axis = part["axis"]
            lo, hi = (axis_index(axis, value) for value in values)
            if lo > hi:
                raise ValueError("The lower endpoint cannot exceed the upper endpoint.")
            if lo == hi:
                _mark(canvas, part, values[0], height)
                return
            left, y, right = part["scale_line"]
            pitch = (right - left) / axis["intervals"]
            a, b = left + lo * pitch, left + hi * pitch
            canvas.setStrokeColor("#123968")
            canvas.setLineWidth(1.45)
            canvas.setLineCap(1)
            canvas.setLineJoin(1)
            base = height - y
            path = canvas.beginPath()
            path.moveTo(a, base)
            path.lineTo(a, base + 15)
            path.lineTo(b, base + 15)
            path.lineTo(b, base)
            canvas.drawPath(path)
            return
        for part, value in zip(field["parts"], values):
            _mark(canvas, part, value, height)
        return
    name = field["name"]
    canvas.setFillColor("#123968")
    if field.get("scale_line"):
        left, y, right = field["scale_line"]
        axis = field.get("axis")
        canvas.setStrokeColor("#123968")
        canvas.setLineWidth(1.45)
        canvas.setLineCap(1)
        for value in answer if isinstance(answer, list) else [answer]:
            if axis:
                fraction = axis_index(axis, value) / axis["intervals"]
            else:
                if (
                    type(value) not in (int, str, float)
                    or value not in field["options"]
                ):
                    raise ValueError(f"Unknown rating for {name}.")
                fraction = field["options"].index(value) / (len(field["options"]) - 1)
            x = left + (right - left) * fraction
            for slope in (-1, 1):
                canvas.line(
                    x - 5.5, height - y - 6 * slope, x + 5.5, height - y + 6 * slope
                )
        return
    if field.get("box"):
        if not isinstance(answer, str):
            raise ValueError(f"{name} expects text.")
        left, top, right, bottom = field["box"]
        if field.get("cells"):
            if field.get("format") == "date":
                answer = answer.replace("-", "")
            if len(answer) > len(field["cells"]) or "\n" in answer:
                raise ValueError(f"Text exceeds the character boxes for {name}.")
            canvas.setFont("Courier-Bold", 12)
            for ch, (x, y) in zip(print_text(answer, name), field["cells"]):
                canvas.drawCentredString(x, height - y - 4, ch)
            return
        if field.get("plot"):
            plot = field["plot"]
            xmin, xmax = plot["x"]
            ymin, ymax = plot["y"]
            canvas.setStrokeColor("#123968")
            canvas.setLineWidth(1.7)
            canvas.setLineCap(1)
            for stroke in json.loads(answer)["strokes"]:
                previous = None
                for x, y in stroke["points"]:
                    if not (xmin <= x <= xmax and ymin <= y <= ymax):
                        raise ValueError(f"Point outside the plot for {name}.")
                    point = (
                        left + (x - xmin) / (xmax - xmin) * (right - left),
                        height - bottom + (y - ymin) / (ymax - ymin) * (bottom - top),
                    )
                    if previous is None:
                        canvas.circle(*point, 1, stroke=0, fill=1)
                    else:
                        canvas.line(*previous, *point)
                    previous = point
            return
        step = field.get("line_height", 21)
        font_size = 10 if height == 432 else 13
        lines = simpleSplit(
            print_text(answer, name), "Times-Italic", font_size, right - left - 10
        )
        if len(lines) > round((bottom - top) / step):
            raise ValueError(
                f"Text exceeds the space for {name}. Use more writing lines."
            )
        canvas.setFont("Times-Italic", font_size)
        for n, line in enumerate(lines):
            if canvas.stringWidth(line, "Times-Italic", font_size) > right - left - 10:
                raise ValueError(f"Text exceeds the width of {name}.")
            canvas.drawString(left + 5, height - top - font_size - n * step, line)
        return
    # Arrays also allow an intentional double mark on a single-choice item.
    choices = answer if isinstance(answer, list) else [answer]
    for choice in choices:
        matches = [
            i
            for i, option in enumerate(field["options"])
            if (
                type(choice) is type(option)
                or (field.get("slider") and type(choice) in (float, int))
            )
            and choice == option
        ]
        if len(matches) != 1:
            raise ValueError(
                f"Unknown or ambiguous option {choice!r} for {name}. Expected {field['options']}."
            )
        x, y = field["bubbles"][matches[0]]
        canvas.circle(x, height - y, 5.4, stroke=0, fill=1)


def fill_pdf(source, answers, destination):
    """Overlay a named answer dictionary or one dictionary per printed packet."""
    try:
        from PyPDF2 import PdfReader, PdfWriter
        from reportlab.pdfgen.canvas import Canvas
    except ImportError as exc:
        from edsl.utilities.optional_packages import missing_package

        raise missing_package("Filling PDFs", "edsl[paper]", exc) from exc
    if Path(source).resolve() == Path(destination).resolve():
        raise ValueError("Save filled sheets to a different path.")
    reader = PdfReader(io.BytesIO(Path(source).read_bytes()))
    metadata = (reader.metadata or {}).get("/Keywords", "")
    prefix = "EDSL-PAPER-1:"
    mixed = metadata.startswith("EDSL-PAPER-2:")
    if not mixed and not metadata.startswith(prefix):
        raise ValueError(
            "Use an original EDSL paper PDF with embedded layout. Re-export older forms."
        )
    decoded = json.loads(base64.b64decode(metadata[len(prefix) :], validate=True))
    manifests = decoded if mixed else [decoded]
    responses = answers if isinstance(answers, list) else [answers]
    if not responses or not all(isinstance(row, dict) for row in responses):
        raise ValueError("Supply a JSON answer object or an array of answer objects.")
    packets = sum(part["packets"] for part in manifests)
    if packets and len(responses) > packets:
        raise ValueError(f"This PDF contains only {packets} numbered packet(s).")
    total = sum(part["pages"] * (part["packets"] or 1) for part in manifests)
    if (not manifests or total != len(reader.pages)
            or any(part["pages"] < 1 or part["packets"] < int(mixed) for part in manifests)):
        raise ValueError("PDF page count does not match its original layout.")
    if len(responses) > 500:
        raise ValueError("Fill up to 500 sheets at a time.")
    sequence = (part for part in manifests for _ in range(part["packets"] or len(responses)))
    writer = PdfWriter()
    offset = 0
    for n, row in enumerate(responses):
        manifest = next(sequence)
        count, fields = manifest["pages"], manifest["fields"]
        if len(writer.pages) + count > 500:
            raise ValueError("Fill up to 500 sheets at a time.")
        unknown = set(row) - {f["name"] for f in fields}
        if unknown:
            raise ValueError(
                f"Unknown questions in answer set {n+1}: {sorted(unknown)}"
            )
        for i in range(count):
            original = reader.pages[offset + i]
            # Clone per copy so earlier answers cannot bleed into a later one.
            writer.reset_translation(reader)
            page = copy(original)
            page.pop("/Annots", None)
            width, height = float(page.mediabox.width), float(page.mediabox.height)
            buf = io.BytesIO()
            overlay = Canvas(buf, pagesize=(width, height))
            w, h = manifest.get("canvas_size", [612, 792])
            scale = min(width / w, height / h)
            overlay.translate((width - w * scale) / 2, (height - h * scale) / 2)
            overlay.scale(scale, scale)
            overlay.setFont("Helvetica-Bold", 9)
            overlay.setFillColor("#8C361A")
            if h == 432:
                overlay.setFont("Helvetica-Bold", 6)
                overlay.drawCentredString(w / 2, h - 13, "TEST COPY")
            else:
                overlay.drawString(324, 752, "TEST COPY")
            for field in fields:
                if field["page"] == i + 1:
                    _mark(overlay, field, row.get(field["name"]), h)
            overlay.save()
            layer = PdfReader(io.BytesIO(buf.getvalue())).pages[0]
            page.merge_page(layer)
            # Clone after merging so PyPDF2 writes an indirect content stream.
            writer.add_page(page)
        if packets:
            offset += count
    with Path(destination).open("wb") as stream:
        writer.write(stream)
    return dict(
        responses=len(responses), sheets=len(writer.pages), registered=mixed or manifest["live"]
    )
