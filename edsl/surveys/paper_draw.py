"""Measure and render a compound question in the sheet or card coordinate system."""

import re
import unicodedata

from .paper_fields import GRIDS, plan


def print_text(value, where="paper survey"):
    """Avoid printing a fallback square for a missing glyph in the built-in fonts."""
    text = unicodedata.normalize("NFC", str(value))
    text = re.sub(r"[^\S\n]", " ", text)
    if text.isascii() and (text.isprintable() or text.replace("\n", "").isprintable()):
        return text
    from reportlab.pdfbase.pdfmetrics import getFont

    base = getFont("Helvetica")
    fonts = [base, *base.substitutionFonts]
    for char in dict.fromkeys(text):
        if char == "\n" or " " <= char <= "~":
            continue
        for font in fonts:
            try:
                char.encode(font.encName)
            except UnicodeEncodeError:
                continue
            break
        else:
            raise ValueError(
                f"The PDF fonts cannot print {char!r} (U+{ord(char):04X}) in {where}. "
                "Change the wording or collect this part online."
            )
    return text


def option_captions(name, options, labels):
    """Check the words the respondent actually sees. Keep answer values intact."""
    captions = []
    for option in options:
        description = labels.get(option, labels.get(str(option), ""))
        value = print_text(f"{option} {description}", name)
        captions.append(" ".join(value.split()))
    if len(set(captions)) != len(captions):
        raise ValueError(
            f"Two options in {name} look identical in print. Give each a distinct label."
        )
    return captions


def draw_fields(
    pdf, q, settings, y, *, left, right, height, scale, fillable, accent, measure=False
):
    """Return the final y coordinate and the physical fields. Measurement draws nothing."""
    from reportlab.lib.utils import simpleSplit

    k = q.question_type
    card = height == 432
    if card and k == "free_text":
        settings = {"writing_lines": 2, **settings}
    hint, parts = plan(q, settings)
    size = 9 if card else 10.5
    leading = 12 if card else 14
    width = right - left
    step = 19 if card else 21
    ink = "#162A38"
    font = "Helvetica"
    bold = "Helvetica-Bold"

    def wrap(value, available, face=font, pt=size):
        lines = simpleSplit(print_text(value, q.question_name), face, pt, available)
        if any(pdf.stringWidth(line, face, pt) > available + 0.01 for line in lines):
            raise ValueError(
                f"Shorten the labels for {q.question_name} or choose larger paper."
            )
        return lines

    def text(x, top, value, face=font, pt=size, color=ink, center=False):
        if not measure:
            pdf.setFillColor(color)
            pdf.setFont(face, pt)
            (pdf.drawCentredString if center else pdf.drawString)(
                x, height - top, print_text(value, q.question_name)
            )

    def mark(p, i, x, top):
        if measure:
            return
        p["bubbles"].append([x, top])
        pdf.setLineWidth(0.8)
        pdf.setStrokeColor(ink)
        pdf.circle(x, height - top, 6, fill=0)
        if fillable:
            widget = dict(
                x=x - 6,
                y=height - top - 6,
                size=12 * scale,
                relative=True,
                borderWidth=0,
                buttonStyle="circle",
                shape="circle",
            )
            if p["kind"] == "checkbox" or len(p["options"]) == 1:
                pdf.acroForm.checkbox(name=f"{p['name']}.{i}", fieldFlags="", **widget)
            else:
                pdf.acroForm.radio(
                    name=p["name"],
                    value=str(p["options"][i]),
                    fieldFlags="radio",
                    **widget,
                )

    if hint:
        offset = 0
        if parts and parts[0].get("bracket"):
            offset = 38
            if not measure:
                base = height - y - size
                pdf.setStrokeColor("#91AAA8")
                pdf.setLineWidth(0.65)
                pdf.line(left, base, left + 29, base)
                pdf.setStrokeColor(accent)
                pdf.setLineWidth(1.2)
                pdf.lines(
                    [
                        (left + 6, base, left + 6, base + 7),
                        (left + 6, base + 7, left + 23, base + 7),
                        (left + 23, base + 7, left + 23, base),
                    ]
                )
        for line in wrap(hint, width - offset, bold):
            text(left + offset, y + size, line, bold, color=accent)
            y += leading
        y += 4
    if not parts:
        return y, parts
    from .paper_widgets import draw_widget

    end = draw_widget(
        pdf,
        q,
        parts,
        y,
        left,
        right,
        height,
        scale,
        fillable,
        accent,
        measure,
        text,
        wrap,
        mark,
    )
    if end is not None:
        return end, parts
    grid = k in GRIDS or (k == "numerical" and parts[0]["options"])
    labels = getattr(q, "option_labels", None) or {}
    if grid:
        options = parts[0]["options"]
        col = min((width * 0.70) / len(options), width * 0.3)
        if col < 17:
            raise ValueError(
                f"Too many columns for {q.question_name}. Use a larger sheet or fewer options."
            )
        edge = right - col * len(options)
        xs = [edge + col * (i + 0.5) for i in range(len(options))]
        header_size = 8 if card else 9
        heads = []
        for caption in option_captions(q.question_name, options, labels):
            heads.append(wrap(caption, col - 3, bold, header_size))
        y += max(map(len, heads)) * (header_size + 2)
        for x, lines in zip(xs, heads):
            for i, line in enumerate(reversed(lines)):
                text(
                    x, y - i * (header_size + 2), line, bold, header_size, accent, True
                )
        y += 5
    for p in parts:
        if p["options"] and grid:
            lines = wrap(p["label"], edge - left - 5)
            row_height = max(step + 2, leading * len(lines) + 6)
            mid = y + row_height / 2
            if not measure:
                pdf.setStrokeColor("#C3D5D3")
                pdf.setLineWidth(0.45)
                pdf.line(left, height - y, right, height - y)
            for i, line in enumerate(lines):
                text(
                    left, mid + size * 0.35 + leading * (i - (len(lines) - 1) / 2), line
                )
            for i, x in enumerate(xs):
                mark(p, i, x, mid)
            y += row_height
        elif p["options"]:
            captions = option_captions(q.question_name, p["options"], {})
            for i, option in enumerate(captions):
                lines = wrap(option, width - 22)
                mark(p, i, left + 8, y + 9)
                for j, line in enumerate(lines):
                    baseline = y + 12 + leading * j
                    text(left + 21, baseline, line)
                    if p["kind"] == "checkbox" and not measure:
                        x = left + 21
                        p.setdefault("label_boxes", []).append(
                            [
                                x,
                                baseline - 1.22 * size,
                                x + pdf.stringWidth(line, font, size),
                                baseline + 0.57 * size,
                            ]
                        )
                y += max(step, len(lines) * leading + 5)
        else:
            label = p["label"]
            x = left
            if k == "edit":
                source_top = y
                y += 6
                for paragraph in p["source"].splitlines():
                    for line in wrap(
                        paragraph, width - 44, "Times-Roman", size + 2
                    ) or [""]:
                        y += leading * 2.3
                        text(left + 22, y, line, "Times-Roman", size + 2)
                y += 15
                p["passage_box"] = [left, source_top, right, y]
                if not measure:
                    pdf.setStrokeColor("#C3D5D3")
                    pdf.setLineWidth(0.5)
                    pdf.rect(left, height - y, width, y - source_top, stroke=1, fill=0)
                y += 5
            elif label:
                if k == "list":
                    x = left + 24
                elif k in {
                    "budget",
                    "demand",
                    "distribution",
                    "numerical_range",
                    "date_time",
                    "date",
                }:
                    x = left + width * 0.53
                elif pdf.stringWidth(label, font, size) < width * 0.4:
                    x = left + width * 0.42
                lines = wrap(label, x - left - 6 if x != left else width)
                for i, line in enumerate(lines):
                    text(left, y + 14 + i * leading, line)
                y += leading * (len(lines) - (1 if x != left else 0))
            top = y + 1
            for _ in range(p["lines"]):
                y += step
                if not measure:
                    pdf.setStrokeColor("#91AAA8")
                    pdf.setLineWidth(0.55)
                    pdf.line(x, height - y, right, height - y)
            # Scanner masks baselines 3pt above the box bottom on sheets, 2 on cards.
            bottom = y + (2 if card else 3)
            p["box"] = [x, top, right, bottom]
            if card:
                p["line_height"] = step
            if fillable and not measure:
                pdf.acroForm.textfield(
                    name=p["name"],
                    x=x,
                    y=height - bottom,
                    width=(right - x) * scale,
                    height=(bottom - top) * scale,
                    relative=True,
                    fieldFlags="multiline",
                    borderWidth=0,
                    fontSize=10 if card else 12,
                )
            y = bottom + 3
    return y + 3, parts
