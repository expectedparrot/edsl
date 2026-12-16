"""Single-sided feedback cards. Use a 432-unit height and the stock's aspect ratio."""

import io

from .paper import CHOICES, directions, draw_markers, draw_qr, save_layout

INK = "#1C3146"
ACCENT = "#006D70"
TEXT = "#2E3030"
HEIGHT = 432
LEFT = 22


def render_card(
    survey,
    title,
    code,
    phone_upload,
    transcription_notice,
    schema,
    fillable,
    online,
    tokens=None,
    count=None,
):
    try:
        from reportlab.lib.pagesizes import A5
        from reportlab.pdfgen.canvas import Canvas
    except ImportError as exc:
        raise ImportError("Install edsl[paper] to print cards.") from exc

    paper = schema["survey"]["paper"]
    size = paper["page_size"]
    stock = {"4x6": (288, 432), "5x7": (360, 504), "half-letter": (396, 612), "a5": A5}[
        size
    ]
    scale = stock[1] / HEIGHT
    width = stock[0] / scale
    right = width - LEFT
    row_pt = min(9.3, 9.3 * width / 288)
    centers = [(20, 20), (width - 20, 20), (width - 20, 412), (20, 412)]
    qr_left = width - 105
    hints, warnings = directions(survey, online)
    layout = dict(
        version=1,
        markers=centers,
        canvas_size=[width, HEIGHT],
        page_size=size,
        qr_box=[qr_left, 337, qr_left + 78, 415],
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
        value = str(text)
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
        for line in simpleSplit(str(text), font, pt, available):
            label(LEFT, y, line, font, pt, color, limit=available)
            y += leading
        return y

    for index in range(len(tokens or []) or 1):
        if index:
            pdf.showPage()
        pdf.scale(scale, scale)
        pdf.setFillColor(ACCENT)
        pdf.rect(0, HEIGHT - 4, width, 4, fill=1, stroke=0)
        draw_markers(pdf, centers, HEIGHT, 17)
        subtitle = paper.get("card_label", "Feedback").upper()
        label(
            width / 2,
            26,
            " ".join(subtitle),
            "Helvetica-Bold",
            7.2,
            ACCENT,
            True,
            width - 68,
        )
        title_size = min(
            23, 23 * (width - 44) / max(1, pdf.stringWidth(title, "Times-Roman", 23))
        )
        if title_size < 14:
            raise ValueError("Shorten the card title or choose Letter or A4.")
        label(width / 2, 54, title, "Times-Roman", title_size, INK, True)
        rule(65, True)

        y = 65
        fields = []
        last_scale = None
        previous = set()
        for i, q in enumerate(survey.questions):
            name, kind = q.question_name, q.question_type
            if name in online:
                break
            options = getattr(q, "question_options", None)
            if kind not in CHOICES or not isinstance(options, (tuple, list)):
                if kind != "free_text":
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
                y = lines(y + 10, text, font="Helvetica-Bold", pt=8.5, color=ACCENT) - 8
                last_scale = None
            labels = getattr(q, "option_labels", None) or {}
            prompt = f"{i+1}. {q.question_text}" if any(hints) else q.question_text
            # Share a numbered header only when the scale and its anchors match.
            grid = (
                kind == "linear_scale"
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
                            ACCENT,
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
            elif not options:
                if last_scale:
                    rule(y + 3)
                    y += 3
                last_scale = None
                y = (
                    lines(
                        y + 16,
                        prompt,
                        font="Times-BoldItalic",
                        pt=11.7,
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
                captions = [
                    f"{v} {labels.get(v,labels.get(str(v),''))}".strip()
                    for v in options
                ]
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
                        lo = getattr(q, "min_selections", None) or 0
                        hi = getattr(q, "max_selections", None) or len(options)
                        y = lines(y, f"Select {lo} to {hi}.", pt=8.5, color=ACCENT)
                    for j, t in enumerate(captions):
                        bubble(field, j, LEFT + 7, y + 2)
                        label(LEFT + 18, y + 5, t, pt=9, limit=right - LEFT - 18)
                        y += 18
                rule(y, True)
            for text in after:
                y = lines(y + 11, text, font="Helvetica-Bold", pt=8.5, color=ACCENT) - 8
                last_scale = None
            if y > 326:
                raise ValueError(
                    f"Question {name} exceeds this card. Shorten it, use fewer writing lines or choose Letter or A4."
                )
        if index and layout["fields"] != fields:
            raise ValueError("The layout changed between cards.")
        layout["fields"] = fields
        rule(333, True)
        value = f"{code}#{tokens[index]}.1" if tokens else code
        draw_qr(pdf, value, qr_left, 17, 78)
        if phone_upload:
            heading = "Scan to submit"
            body = "Upload a photo of your card with all four corners visible."
            if online:
                body += " Continue online."
        elif online:
            heading = "Continue online"
            body = (
                "Scan to answer online. Return the card for scanning."
                if layout["allow_online_first"]
                else "Save this link before returning your card. Continue after staff scan it."
            )
        else:
            heading = "Return your card"
            body = (
                "Please give this card to the organizer. The code identifies the form."
            )
        label(LEFT, 354, heading, "Times-Bold", 14, INK)
        end = lines(369, body, qr_left - LEFT - 2, pt=9, leading=10.5)
        if end > 402:
            raise ValueError("Card instructions exceed available space.")
        if paper.get("card_note"):
            label(
                LEFT,
                end + 1,
                paper["card_note"],
                "Helvetica-Oblique",
                9,
                "#616565",
                limit=qr_left - LEFT,
            )
        caption = (
            "PREVIEW ONLY" if not code else f"PACKET {index+1:03}" if tokens else ""
        )
        label(qr_left + 39, 421, caption, "Helvetica-Bold", 6.5, ACCENT, True)
        if transcription_notice:
            from reportlab.lib.utils import simpleSplit

            notice_lines = simpleSplit(
                transcription_notice, "Helvetica", 6.4, qr_left - 34
            )
            if len(notice_lines) > 3:
                raise ValueError("Shorten the transcription notice.")
            for n, line in enumerate(notice_lines):
                label(33, 410 + 7 * n, line, pt=6.4, color=ACCENT)
    save_layout(pdf, layout, fillable, code)
    return out.getvalue(), layout
