"""Single-sided feedback cards. Use a 432-unit height and the stock's aspect ratio."""

import io
from pathlib import Path

from .paper import (
    CHOICES,
    LOCAL_FORM_PREFIX,
    collection_copy,
    directions,
    draw_markers,
    draw_qr,
    question_label,
    selection_hint,
    save_layout,
)
from .paper_draw import draw_fields, option_captions, print_text
from .paper_fields import EXTENDED, supports, print_settings

INK = "#1C3146"
ACCENT = "#006D70"
TEXT = "#2E3030"
HEIGHT = 432
LEFT = 22


# The asset library's limits, so any logo it accepts prints.
LOGO_MAX_BYTES = 2 * 1024 * 1024
LOGO_MAX_SIDE = 4096


def logo_image(data):
    """A card logo from image bytes, shrunk to what a card needs."""
    from PIL import Image
    from reportlab.lib.utils import ImageReader

    try:
        if len(data) > LOGO_MAX_BYTES:
            raise ValueError("Use a smaller card logo.")
        with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP", "GIF")) as image:
            if max(image.size) > LOGO_MAX_SIDE:
                raise ValueError("Use a smaller card logo.")
            image.load()
            logo = image.convert("RGBA")
    except (ValueError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError(
            "Use a PNG, JPEG, WebP or GIF logo up to 2 MB and 4096 pixels per side."
        ) from exc
    # Printed at most 65 by 17 points, so this is well over 300 dpi.
    logo.thumbnail((800, 800))
    return ImageReader(logo)


def load_card_logo(schema, card_logo=None):
    """The card logo for printing locally, as bytes, or None for no logo.

    A file or bytes given here win. Otherwise the schema's asset is fetched from
    the asset library, which needs a Coop login. Sheets have no logo, so nothing
    is fetched for Letter or A4.
    """
    if card_logo is not None:
        return card_logo if isinstance(card_logo, bytes) else Path(card_logo).read_bytes()
    paper = ((schema or {}).get("survey") or {}).get("paper") or {}
    if paper.get("print_defaults", {}).get("page_size", "letter") in ("letter", "a4"):
        return None
    source = paper.get("style", {}).get("card", {}).get("logo")
    if not source:
        return None
    import requests

    from ..coop import Coop

    asset = Coop().get_human_survey_asset(source["asset_uuid"])
    # A signed storage URL, so the Coop API key must not be sent with it.
    response = requests.get(asset.url, timeout=60)
    response.raise_for_status()
    return response.content


def render_card(
    survey,
    title,
    code,
    mode,
    transcription_notice,
    schema,
    fillable,
    online,
    tokens=None,
    count=None,
    logo=None,
):
    try:
        from reportlab.lib.pagesizes import A5
        from reportlab.pdfgen.canvas import Canvas
    except ImportError as exc:
        from edsl.utilities.optional_packages import missing_package

        raise missing_package("Printing cards", "edsl[paper]", exc) from exc

    paper = schema["survey"]["paper"]
    card = paper.get("style", {}).get("card", {})
    accent = card.get("accent", ACCENT)
    logo = logo_image(logo) if logo else None
    sans = card.get("font") == "sans"
    title_font = "Helvetica-Bold" if sans else "Times-Roman"
    prompt_font = "Helvetica-Bold" if sans else "Times-BoldItalic"
    footer_font = "Helvetica-Bold" if sans else "Times-Bold"
    size = paper["print_defaults"]["page_size"]
    stock = {"4x6": (288, 432), "5x7": (360, 504), "half-letter": (396, 612), "a5": A5}[
        size
    ]
    scale = stock[1] / HEIGHT
    width = stock[0] / scale
    right = width - LEFT
    row_pt = min(9.3, 9.3 * width / 288)
    centers = [(20, 20), (width - 20, 20), (width - 20, 412), (20, 412)]
    qr_size = 54 if mode == "proctor" and not online else 78
    qr_left = width - 66 - qr_size / 2
    qr_top = 376 - qr_size / 2
    heading, body, continuation = collection_copy(paper, mode, online, card=True)
    if continuation:
        body = (
            f"{continuation} {body}"
            if paper.get("allow_online_first")
            else f"{body} {continuation}"
        )
    hints, warnings = directions(survey, online, mode=mode)
    layout = dict(
        version=1,
        markers=centers,
        canvas_size=[width, HEIGHT],
        page_size=size,
        qr_box=[qr_left, qr_top, qr_left + qr_size, qr_top + qr_size],
        page_count=1,
        warnings=warnings,
    )
    if online:
        warnings.append(f"Use one card per person. Continue online from {online[0]}.")
        layout.update(
            online=online, allow_online_first=paper.get("allow_online_first", False)
        )
    if tokens:
        layout.update(version=2, packet_tokens=tokens)
    out = io.BytesIO()
    pdf = Canvas(out, pagesize=stock)
    pdf.setTitle(title)
    if not survey.questions:
        raise ValueError("Add a question before printing a card.")

    def label(
        x, y, text, font="Helvetica", pt=9.5, color=TEXT, center=False, limit=None
    ):
        value = print_text(text)
        if limit is not None and pdf.stringWidth(value, font, pt) > limit:
            raise ValueError(f"Shorten the card text: {value[:60]}")
        pdf.setFillColor(color)
        pdf.setFont(font, pt)
        draw = pdf.drawCentredString if center else pdf.drawString
        draw(x, HEIGHT - y, value)

    def rule(y, heavy=False):
        pdf.setLineWidth(0.8 if heavy else 0.45)
        pdf.setStrokeColor(TEXT if heavy else "#AAB1B3")
        pdf.line(LEFT, HEIGHT - y, right, HEIGHT - y)

    def bubble(field, index, x, y):
        field["bubbles"].append([x, y])
        pdf.setLineWidth(0.78)
        pdf.setStrokeColor("#565858")
        pdf.circle(x, HEIGHT - y, 6.25, stroke=1, fill=0)
        if fillable:
            widget = dict(
                x=x - 6.25,
                y=HEIGHT - y - 6.25,
                size=12.5 * scale,
                relative=True,
                borderWidth=0.8,
                buttonStyle="circle",
                shape="circle",
                fieldFlags="",
            )
            if field["kind"] == "checkbox":
                pdf.acroForm.checkbox(name=f'{field["name"]}.{index}', **widget)
            else:
                widget["fieldFlags"] = "radio"
                pdf.acroForm.radio(
                    name=field["name"], value=str(field["options"][index]), **widget
                )

    def lines(y, text, available=0, font="Helvetica", pt=9.5, color=TEXT, leading=12):
        from reportlab.lib.utils import simpleSplit

        available = available or right - LEFT
        for line in simpleSplit(print_text(text), font, pt, available):
            label(LEFT, y, line, font, pt, color, limit=available)
            y += leading
        return y

    for index in range(len(tokens or []) or 1):
        if index:
            pdf.showPage()
        pdf.scale(scale, scale)
        pdf.setFillColor(accent)
        pdf.rect(0, HEIGHT - 4, width, 4, fill=1, stroke=0)
        draw_markers(pdf, centers, HEIGHT, 17)
        subtitle = print_text(card.get("label", "Feedback"), "card label").upper()
        label_text = " ".join(subtitle)
        label_width = pdf.stringWidth(label_text, "Helvetica-Bold", 7.2)
        logo_width = 0
        if logo:
            lw, lh = logo.getSize()
            ratio = min(17 / lh, 65 / lw)
            logo_width = lw * ratio
            space = logo_width + (6 if label_text else 0)
            pdf.drawImage(
                logo,
                (width - label_width - space) / 2,
                HEIGHT - 23 - lh * ratio / 2,
                width=logo_width,
                height=lh * ratio,
                mask="auto",
            )
            logo_width = space
        label(
            (width + logo_width) / 2,
            26,
            label_text,
            "Helvetica-Bold",
            7.2,
            accent,
            True,
            width - 68 - logo_width,
        )
        title_size = min(
            23, 23 * (width - 44) / max(1, pdf.stringWidth(title, title_font, 23))
        )
        if title_size < 14:
            raise ValueError("Shorten the card title or choose Letter or A4.")
        label(width / 2, 54, title, title_font, title_size, INK, True)
        rule(65, True)

        y = 65
        fields = []
        last_scale = None
        previous = set()
        for i, q in enumerate(survey.questions):
            name, kind = q.question_name, q.question_type
            if name in online:
                break
            setting = print_settings(q, schema)
            extended = (
                setting.get("layout") == "x"
                or (kind in EXTENDED and supports(q, setting))
                or (
                    kind == "free_text"
                    and setting.get("layout") in {"grid", "boxes", "phone"}
                )
            )
            options = getattr(q, "question_options", None)
            if kind not in CHOICES or not isinstance(options, (tuple, list)):
                if kind != "free_text" and not extended:
                    raise ValueError(
                        f"{name} needs the online survey. Start with a printable question."
                    )
                options = None
            else:
                options = (
                    list(options) if kind == "linear_scale" else list(map(str, options))
                )
                if not options or any(not str(o).strip() for o in options):
                    raise ValueError(f"Use non-empty option labels for {name}.")
            field = dict(name=name, kind=kind, page=1, options=options, bubbles=[])
            fields.append(field)
            instructions = survey._relevant_instructions(q)
            before = [v.text for v in instructions if v.name not in previous]
            previous = {v.name for v in instructions}
            before.extend(text for pre, text in hints[i] if pre)
            after = [text for pre, text in hints[i] if not pre]
            for text in before:
                y = lines(y + 10, text, font="Helvetica-Bold", pt=8.5, color=accent) - 8
                last_scale = None
            labels = getattr(q, "option_labels", None) or {}
            prompt = question_label(q, schema)
            if any(hints):
                prompt = f"{i+1}. {prompt}"
            # Share a numbered header only when the scale and its anchors match.
            grid = (
                not extended
                and kind == "linear_scale"
                and 2 <= len(options) <= 5
                and all(len(str(v)) <= 3 for v in options)
                and all(
                    str(k) in {str(options[0]), str(options[-1])}
                    for k, v in labels.items()
                    if v
                )
                and pdf.stringWidth(prompt, "Helvetica", row_pt) <= width - 160
            )
            if grid:
                anchors = [
                    str(labels.get(v, labels.get(str(v), ""))).upper()
                    for v in (options[0], options[-1])
                ]
                grid = all(
                    pdf.stringWidth(t, "Helvetica-Bold", 6.5) <= 53 for t in anchors
                )
            if grid:
                xs = [
                    right - 108 + 96 * j / (len(options) - 1)
                    for j in range(len(options))
                ]
                if last_scale != (options, anchors):
                    label(LEFT, y + 19, "Fill one circle", color="#626868")
                    label(LEFT, y + 31, "in each row.", color="#626868")
                    for x, t in zip((xs[0], xs[-1]), anchors):
                        label(
                            min(
                                x, right - pdf.stringWidth(t, "Helvetica-Bold", 6.5) / 2
                            ),
                            y + 17,
                            t,
                            "Helvetica-Bold",
                            6.5,
                            accent,
                            True,
                        )
                    for x, o in zip(xs, options):
                        label(x, y + 32, o, "Helvetica-Bold", 9.5, INK, True)
                    y += 38
                last_scale = (options, anchors)
                label(LEFT, y + 15, prompt, pt=row_pt)
                for j, x in enumerate(xs):
                    bubble(field, j, x, y + 11.5)
                y += 23
            elif extended:
                last_scale = None
                y = lines(y + 14, prompt, font="Helvetica-Bold", color=INK) - 6
                y, field["parts"] = draw_fields(
                    pdf,
                    q,
                    setting,
                    y,
                    left=LEFT,
                    right=right,
                    height=HEIGHT,
                    scale=scale,
                    fillable=fillable,
                    accent=accent,
                )
                if kind == "top_k":
                    field["count"] = q.min_selections
            elif not options:
                if last_scale:
                    rule(y + 3)
                    y += 3
                last_scale = None
                y = (
                    lines(
                        y + 16,
                        prompt,
                        font=prompt_font,
                        pt=10.3 if sans else 11.7,
                        color=INK,
                        leading=13,
                    )
                    - 13
                )
                setting = (schema.get("questions") or {}).get(name) or {}
                n = (setting.get("paper") or {}).get("writing_lines", 2)
                top = y + 4
                for _ in range(n):
                    y += 19.5
                    rule(y)
                field.update(box=[LEFT, top, right, y + 2], line_height=19.5)
                if fillable:
                    pdf.acroForm.textfield(
                        name=name,
                        x=LEFT,
                        y=HEIGHT - y - 2,
                        width=(right - LEFT) * scale,
                        height=(y + 2 - top) * scale,
                        relative=True,
                        fieldFlags="multiline",
                        borderWidth=0,
                        fontSize=10,
                    )
                y += 2
            else:
                if last_scale:
                    y += 4
                    rule(y)
                last_scale = None
                captions = option_captions(name, options, labels)
                widths = [pdf.stringWidth(t, "Helvetica", 9) for t in captions]
                available = (
                    right
                    - LEFT
                    - pdf.stringWidth(prompt, "Helvetica-Bold", 10)
                    - sum(widths)
                    - 17 * len(options)
                )
                if kind != "checkbox" and available >= 7 * len(options):
                    label(LEFT, y + 20, prompt, "Helvetica-Bold", 10, INK)
                    x = right
                    positions = []
                    for length in reversed(widths):
                        x -= length + 10
                        positions.append(x)
                        x -= 7 + available / len(options)
                    for j, x in enumerate(reversed(positions)):
                        bubble(field, j, x, y + 16.5)
                        label(x + 10, y + 20, captions[j], pt=9)
                    y += 33
                else:
                    y = lines(y + 13, prompt, font="Helvetica-Bold", color=INK)
                    if kind == "checkbox":
                        y = lines(y, selection_hint(q, schema), pt=8.5, color=accent)
                    # Long prompts can use a full line while short choices
                    # still fit side by side. Keep checklists in one column.
                    x = LEFT
                    for j, t in enumerate(captions):
                        if j and (kind == "checkbox" or x + 18 + widths[j] > right):
                            x = LEFT
                            y += 18
                        bubble(field, j, x + 7, y + 2)
                        label(x + 18, y + 5, t, pt=9, limit=right - x - 18)
                        if kind == "checkbox":
                            field.setdefault("label_boxes", []).append(
                                [x + 18, y - 6, x + 18 + widths[j], y + 10]
                            )
                        x += 30 + widths[j]
                    y += 18
                if not after:
                    rule(y, True)
            for text in after:
                y = lines(y + 9, text, font="Helvetica-Bold", pt=8.5, color=accent) - 6
                last_scale = None
            if after:
                rule(y, True)
            if y > 326:
                raise ValueError(
                    f"Question {name} exceeds this card. Shorten it, use fewer writing lines or choose Letter or A4."
                )
        if index and layout["fields"] != fields:
            raise ValueError("The layout changed between cards.")
        layout["fields"] = fields
        rule(333, True)
        value = f"{code}#{tokens[index]}.1" if tokens else code
        draw_qr(pdf, value, qr_left, HEIGHT - qr_top - qr_size, qr_size)
        label(LEFT, 354, heading, footer_font, 14, INK, limit=qr_left - LEFT)
        end = lines(369, body, qr_left - LEFT - 2, pt=9, leading=10.5)
        if end > 402:
            raise ValueError("Card instructions exceed available space.")
        if card.get("note"):
            label(
                LEFT,
                end + 1,
                card["note"],
                "Helvetica-Oblique",
                9,
                "#616565",
                limit=qr_left - LEFT,
            )
        caption = (
            "PREVIEW ONLY"
            if not code
            else f"VERSION {tokens[index]}"
            if tokens and code.startswith(LOCAL_FORM_PREFIX)
            else f"PACKET {index+1:03}" if tokens else ""
        )
        label(
            qr_left + qr_size / 2,
            qr_top + qr_size + 6,
            caption,
            "Helvetica-Bold",
            6.5,
            accent,
            True,
        )
        if transcription_notice:
            from reportlab.lib.utils import simpleSplit

            notice_lines = simpleSplit(
                transcription_notice, "Helvetica", 6.4, qr_left - 34
            )
            if len(notice_lines) > 3:
                raise ValueError("Shorten the transcription notice.")
            for n, line in enumerate(notice_lines):
                label(33, 410 + 7 * n, line, pt=6.4, color=accent)
    save_layout(pdf, layout, fillable, code)
    return out.getvalue(), layout
