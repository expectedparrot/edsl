"""Printable surveys. All coordinates in the layout are points from the top left."""

import ast
import base64
import io
import json
import re
import secrets
from pathlib import Path

from .base import EndOfSurvey
from .paper_draw import draw_fields, option_captions, print_text
from .paper_fields import EXTENDED, supports, print_settings

CHOICES = {"multiple_choice", "yes_no", "linear_scale", "likert_five", "checkbox"}
# OpenCV DICT_4X4_50, IDs 0..3. Draw as vectors without a vision dependency.
MARKERS = (0xB532, 0x0F9A, 0x332D, 0x9946)
CENTERS = ((32, 32), (580, 32), (580, 760), (32, 760))


def _logo():
    from pathlib import Path

    from reportlab.lib.utils import ImageReader

    return ImageReader(str(Path(__file__).parent / "assets" / "expected_parrot_logo.png"))
# Forms printed from a Job and read locally. Copies are reusable, so no packet number.
LOCAL_FORM_PREFIX = "edsl-paper:"


def pdf_file(data, filename):
    from ..scenarios.file_store import FileStore

    if filename is not None:
        Path(filename).write_bytes(data)
    return FileStore(
        base64_string=base64.b64encode(data).decode("ascii"),
        suffix="pdf",
        binary=True,
        mime_type="application/pdf",
        display_name=Path(filename).name if filename else "survey.pdf",
    )


def paper_split(survey, schema):
    """Keep the paper section a prefix so resuming follows the original survey."""
    settings = ((schema or {}).get("survey") or {}).get("paper") or {}
    modes = settings.get("modes", {})
    unknown = set(modes) - set(survey.question_names)
    if unknown:
        raise ValueError(f"Unknown paper question names: {sorted(unknown)}")
    online = []
    for q in survey.questions:
        name = q.question_name
        mode = modes.get(name, "auto")
        printable = (
            supports(q, print_settings(q, schema or {}))
            or q.question_type == "free_text"
            or (
                q.question_type in CHOICES
                and isinstance(getattr(q, "question_options", None), (list, tuple))
            )
        )
        if mode == "paper" and (not printable or online):
            raise ValueError(
                f"{name} cannot be printed. Place printable questions before the online section."
            )
        if online or mode == "online" or not printable:
            online.append(name)
    if online and settings.get("allow_online_first"):
        if survey.rule_collection.non_default_rules or any(
            "{{" in str(q.to_dict())
            or "{%" in str(q.to_dict())
            or q.question_type == "interview"
            for q in survey.questions
        ):
            raise ValueError(
                "Online-first requires independent questions. Wait for the paper scan for routing, piping or interviews."
            )
    return online


def question_label(question, schema):
    name = question.question_name
    config = (schema.get("questions") or {}).get(name) or {}
    text = print_text(question.question_text, name)
    if config.get("optional") and not re.search(r"\boptional\b", text, re.I):
        return f"{text} (optional)"
    return text


def selection_hint(question, schema):
    config = (schema.get("questions") or {}).get(question.question_name) or {}
    lo = getattr(question, "min_selections", None) or 0
    hi = getattr(question, "max_selections", None)
    if hi is None:
        hi = len(question.question_options)
    if lo == hi:
        hint = f"Select exactly {lo}."
    elif lo:
        hint = f"Select {lo} to {hi}."
    elif hi < len(question.question_options):
        hint = f"Select up to {hi}."
    else:
        hint = "Select all that apply."
    for option in config.get("exclusive_options", []):
        hint += f" Choose “{option}” only on its own."
    return hint


def directions(survey, online=(), *, mode="proctor"):
    """Translate only comparisons we can state faithfully. Never evaluate user code."""
    names = list(survey.question_names)
    hints = [[] for _ in names]
    warnings = []
    rules = sorted(
        survey.rule_collection.non_default_rules, key=lambda r: r.priority, reverse=True
    )
    for rule in rules:
        i = rule.current_q
        if names[i] in online:
            continue
        stop = rule.next_q == EndOfSurvey or rule.next_q == len(names)
        action = (
            {
                "proctor": "stop here and return the form",
                "self_upload": "stop here and upload your answers",
                "either": "stop here and upload or return the form",
            }[mode]
            if stop
            else f"go to question {rule.next_q + 1}"
        )
        if not stop and names[rule.next_q] in online:
            action = "skip the remaining paper questions and continue online"
        expr = re.sub(r"{{\s*(\w+)\.answer\s*}}", r"\1", rule.expression)
        try:
            node = ast.parse(expr, mode="eval").body
            if expr == "True":
                hint = action.capitalize() + "."
            elif (
                isinstance(node, ast.Compare)
                and len(node.ops) == 1
                and isinstance(node.ops[0], (ast.In, ast.NotIn))
                and isinstance(node.left, ast.Constant)
                and isinstance(node.left.value, str)
                and isinstance(node.comparators[0], ast.Name)
            ):
                ref = names.index(node.comparators[0].id)
                if survey.questions[ref].question_type != "checkbox":
                    raise ValueError
                verb = (
                    "selected" if isinstance(node.ops[0], ast.In) else "did not select"
                )
                where = "" if ref == i else f" in question {ref + 1}"
                hint = f"If you {verb} “{node.left.value}”{where}, {action}."
            elif (
                isinstance(node, ast.Compare)
                and isinstance(node.left, ast.Name)
                and len(node.ops) == 1
                and isinstance(node.comparators[0], ast.Constant)
            ):
                op = {
                    ast.Eq: "is",
                    ast.NotEq: "is not",
                    ast.Lt: "is below",
                    ast.Gt: "is above",
                    ast.LtE: "is at most",
                    ast.GtE: "is at least",
                }[type(node.ops[0])]
                ref = names.index(node.left.id)
                subject = (
                    "your answer" if ref == i else f"your answer to question {ref+1}"
                )
                hint = f"If {subject} {op} {node.comparators[0].value}, {action}."
            else:
                raise ValueError
        except (SyntaxError, KeyError, ValueError):
            warnings.append(
                f"Check the skip instructions for question {i+1} ({names[i]})."
            )
            hint = "Answer only the questions that apply to you."
        hints[i].append((rule.before_rule, hint))
    return hints, warnings


def collection_copy(paper, mode, online, *, card=False):
    """Keep collection instructions separate from mandatory continuation directions."""
    item = "card" if card else "form"
    heading, body = {
        "proctor": (
            f"Return your {item}",
            f"Please return this {item} to the organizer.",
        ),
        "self_upload": (
            "Scan to upload",
            f"Photograph your {item} with all four corners visible.",
        ),
        "either": (
            "Upload or return",
            f"Scan to upload a photo or give this {item} to the organizer. Choose one.",
        ),
    }[mode]
    custom = paper.get("collection_instructions", "").strip()
    if card and not online and not custom:
        custom = paper.get("card_instructions", "").strip()
    if online:
        heading = "Continue online"
        body = {
            "proctor": f"Return your {item}.",
            "self_upload": "Scan to upload.",
            "either": f"Upload or hand in your {item}.",
        }[mode]
        if paper.get("allow_online_first"):
            hint = "Scan to answer online now."
        elif mode == "self_upload":
            hint = "Continue online after review."
        else:
            hint = "Save the QR link to finish after scanning."
        return heading, custom or body, hint
    return heading, custom or body, ""


def render_paper(
    survey,
    title="Survey",
    *,
    code=None,
    phone_upload=None,
    packets=0,
    transcription_notice=None,
    humanize_schema=None,
    fillable=False,
):
    """Generate a proof, reusable single sheet, or a series of uniquely coded packets.

    With packets=0 a multi-page survey gets one unique packet automatically.
    The URL fragment identifies each sheet to the scanner without changing the
    phone upload endpoint. A printed packet must only be handed to one person.
    """
    if type(packets) is not int or not 0 <= packets <= 500:
        raise ValueError("Choose a whole number from 0 to 500 packets.")
    if code and fillable:
        raise ValueError("Interactive fields are for local proofs only.")
    schema = humanize_schema or {}
    if schema:
        from ..coop.coop_humanize_schema import (
            HumanizeSchemaValidationError,
            validate_humanize_schema,
        )

        try:
            validate_humanize_schema(survey, schema)
        except HumanizeSchemaValidationError as exc:
            raise ValueError(str(exc)) from exc
    settings = (schema.get("survey") or {}).get("paper") or {}
    mode = settings.get("collection_mode")
    if mode is None:
        # Legacy live renders use the permission of the registered form.
        if not code and phone_upload is None:
            phone_upload = settings.get("phone_upload", False)
        mode = "self_upload" if phone_upload else "proctor"
    elif phone_upload is not None and phone_upload != (mode != "proctor"):
        raise ValueError("phone_upload conflicts with collection_mode")
    if not code and settings.get("transcribe_handwriting"):
        transcription_notice = "AI may read handwriting and proofreading marks. The organizer checks all drafts."
    online = paper_split(survey, schema)
    if online and len(online) == len(survey.questions):
        if code:
            raise ValueError(
                "No printable questions. Use the online link alone (preview only)."
            )
        online = []
    if online and code:
        packets = packets or 1
    args = (
        survey,
        print_text(title, "the survey title"),
        code,
        mode,
        transcription_notice,
        schema,
        fillable,
        online,
    )
    renderer = _render
    if settings.get("page_size", "letter") not in ("letter", "a4"):
        from .paper_card import render_card

        renderer = render_card
    pdf, layout = renderer(*args)
    count = layout["page_count"]
    if not code or (count == 1 and not packets):
        return pdf, layout
    packets = packets or 1
    if count > 50:
        raise ValueError(
            f"This survey needs {count} pages. Use at most 50 pages per packet."
        )
    if count * packets > 500:
        raise ValueError(
            f"Each packet needs {count} pages. Choose at most {500 // count} packets "
            "to stay within 500 printed pages per run. Register another run for the rest."
        )
    tokens = [secrets.token_urlsafe(12) for _ in range(packets)]
    return renderer(*args, tokens, count)


def _render(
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
):
    """Return PDF bytes and a JSON layout. Only Coopr supplies a live form code."""
    try:
        from reportlab.lib.utils import simpleSplit
        from reportlab.pdfgen.canvas import Canvas
    except ImportError as exc:
        raise ImportError("Install edsl[paper] to print surveys.") from exc

    if code and not survey.questions:
        raise ValueError("Add a question before collecting responses.")
    hints, warnings = directions(survey, online, mode=mode)
    if online:
        warnings.append(
            "Print one packet per person. Continue online from "
            + online[0]
            + " through the end."
        )
    out = io.BytesIO()
    from reportlab.lib.pagesizes import A4, letter

    paper = (schema.get("survey") or {}).get("paper") or {}
    size = paper.get("page_size", "letter")
    dimensions = A4 if size == "a4" else letter
    pdf = Canvas(out, pagesize=dimensions)
    pdf.setTitle(title)
    ink, accent = "#162A38", "#006B63"
    name_label = paper.get("name_label") or ""
    LOGO = _logo()
    layout = dict(
        page_size=size, version=1, markers=CENTERS, fields=[], warnings=warnings
    )
    heading, collection_text, continuation = collection_copy(paper, mode, online)
    qr_size = 60 if mode == "proctor" and not online else 84
    qr_x, qr_y = 514 - qr_size / 2, 64 - qr_size / 2
    layout.update(
        collection_mode=mode, qr_box=[qr_x, qr_y, qr_x + qr_size, qr_y + qr_size]
    )
    scale = min(dimensions[0] / 612, dimensions[1] / 792)
    if online:
        layout.update(
            online=online, allow_online_first=paper.get("allow_online_first", False)
        )
    if tokens:
        layout.update(version=2, packet_tokens=tokens)
    page = 0

    def label(x, y, text, size=11, font="Helvetica", color=ink):
        pdf.setFillColor(color)
        pdf.setFont(font, size)
        pdf.drawString(x, 792 - y, print_text(text))

    def start_page():
        nonlocal page
        if page or packet_index:
            pdf.showPage()
        page += 1
        # Keep scanner coordinates in a fixed space for both paper sizes.
        pdf.translate(
            (dimensions[0] - 612 * scale) / 2, (dimensions[1] - 792 * scale) / 2
        )
        pdf.scale(scale, scale)
        # Brand mark: the E[parrot] logo and the site, small and out of the way.
        pdf.drawImage(LOGO, 57, 792 - 44, width=25, height=14, mask="auto")
        label(86, 40, "expectedparrot.com" if code else "expectedparrot.com  /  PRINT PREVIEW", 8, "Helvetica", accent)
        if name_label:
            # A write-in line on every page, so a loose sheet can be matched to its taker.
            text = print_text(name_label)
            label(250, 40, text, 9, "Helvetica-Bold")
            start = 254 + pdf.stringWidth(text, "Helvetica-Bold", 9)
            pdf.setStrokeColor(ink)
            pdf.setLineWidth(0.6)
            pdf.line(start, 792 - 42, 470, 792 - 42)
            layout["name_box"] = [start, 22, 470, 46]
        lines = split(title, "Times-Bold", 23, 402)
        if len(lines) > 2 and page == 1 and not packet_index:
            warnings.append("The title was shortened to two lines.")
        for n, line in enumerate(lines[:2]):
            label(56, 71 + 25 * n, line, 23, "Times-Bold")
        y = 94 + 25 * (min(len(lines), 2) - 1)
        label(
            57,
            y,
            "Use a dark pen. Fill any circles completely. Follow the instructions for each question.",
            10,
        )
        draw_markers(pdf, CENTERS, 792, 24)
        value = f"{code}#{tokens[packet_index]}.{page}" if tokens else code
        draw_qr(pdf, value, qr_x, 792 - qr_y - qr_size, qr_size)
        label(
            470,
            114,
            "Form identifier" if mode == "proctor" and not online else heading,
            9,
            "Helvetica-Bold",
            accent,
        )
        if not code:
            label(472, 126, "PREVIEW ONLY", 8, "Helvetica-Bold", accent)
        # Keep longer collection text out of the numbered footer.
        for line in split(collection_text, "Helvetica-Bold", 10, 398):
            y += 15
            label(57, y, line, 10, "Helvetica-Bold", accent)
        if continuation:
            y += 15
            label(57, y, continuation + " Keep the link private.", 10)
        if transcription_notice:
            label(57, 750, transcription_notice, 8, "Helvetica-Bold", accent)
        if mode != "proctor":
            label(57, 763, "Include all four corners. Submit each sheet only once.", 9)
        elif not code:
            label(57, 763, "Preview only • Scan collection is off.", 9)
        if tokens:
            label(
                348,
                763,
                (
                    f"Version {tokens[packet_index]}"
                    if code.startswith(LOCAL_FORM_PREFIX)
                    else f"Packet {packet_index+1:03}    /    {tokens[packet_index][:5]}"
                ),
                9,
                "Helvetica-Bold",
                accent,
            )
        label(495, 763, f"Page {page} of {count}" if count else f"Page {page}", 9)
        return max(133, y + 24)

    def split(text, font, size, width):
        # simpleSplit wraps at spaces only. Split oversized tokens such as URLs too.
        tokens = []
        for word in print_text(text).split(" "):
            while pdf.stringWidth(word, font, size) > width:
                end = max(1, int(len(word) * width / pdf.stringWidth(word, font, size)))
                while end > 1 and pdf.stringWidth(word[:end], font, size) > width:
                    end -= 1
                tokens.append(word[:end])
                word = word[end:]
            tokens.append(word)
        return simpleSplit(" ".join(tokens), font, size, width)

    for packet_index in range(len(tokens) if tokens else 1):
        page = 0
        fields = []
        y = start_page()
        previous_instructions = set()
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
            choices = (
                not extended and kind in CHOICES and isinstance(options, (list, tuple))
            )
            if choices and kind != "linear_scale":
                options = [str(option) for option in options]
            if choices and (not options or any(not str(o).strip() for o in options)):
                raise ValueError(f"Use non-empty option labels for {name}.")
            if not extended and not choices and kind != "free_text":
                if code:
                    raise ValueError(f"{name} ({kind}) supports preview only.")
                warnings.append(
                    f"{name} ({kind}) uses a write-in area in this preview."
                )
            rows = []

            def add(text, style, width=460, font="Helvetica", size=11):
                for line in split(str(text), font, size, width):
                    rows.append((style, line))

            instructions = survey._relevant_instructions(q)
            for instruction in instructions:
                if instruction.name not in previous_instructions:
                    add(instruction.text, "hint")
            previous_instructions = {instruction.name for instruction in instructions}
            add(question_label(q, schema), "prompt", 460, "Helvetica-Bold", 12)
            if not extended and not choices and kind != "free_text":
                add(f"Preview only ({kind})", "hint")
            for before, hint in hints[i]:
                if before:
                    add(hint, "hint")
            if choices:
                if kind == "checkbox":
                    add(selection_hint(q, schema), "hint")
                labels = getattr(q, "option_labels", {}) or {}
                for j, caption in enumerate(option_captions(name, options, labels)):
                    lines = split(caption, "Helvetica", 11, 429)
                    rows.extend(
                        (j if k == 0 else "continuation", line)
                        for k, line in enumerate(lines)
                    )
            elif not extended:
                lines = setting.get("writing_lines", 3)
                rows.extend([("write", "")] * lines)
            extra = 0
            if extended:
                drawing = dict(
                    left=88,
                    right=553,
                    height=792,
                    scale=scale,
                    fillable=fillable,
                    accent=accent,
                )
                extra, _ = draw_fields(pdf, q, setting, 0, measure=True, **drawing)
                rows.append(("extended", None))
            for before, hint in hints[i]:
                if not before:
                    add(hint, "hint")
            required = (len(rows) - int(extended)) * 21 + extra + 26
            if y + required > 735 and fields:
                y = start_page()
            if extended and y + required > 735:
                raise ValueError(
                    f"Question {name} must fit on one page. Shorten it before printing."
                )
            field = dict(
                name=name,
                page=page,
                kind=kind,
                options=list(options) if choices else None,
                bubbles=[],
            )
            fields.append(field)
            pdf.setStrokeColor("#BCD2CE")
            pdf.line(56, 792 - y, 556, 792 - y)
            y += 22
            label(57, y, f"{i+1:02}", 11, "Helvetica-Bold", accent)
            for style, line in rows:
                if y > 735:
                    if code or fillable:
                        raise ValueError(
                            f"Question {name} must fit on one page. Shorten it before printing."
                        )
                    y = start_page() + 16
                    label(57, y, f"{i+1:02}", 11, "Helvetica-Bold", accent)
                if style == "extended":
                    y, field["parts"] = draw_fields(pdf, q, setting, y - 9, **drawing)
                    if kind == "top_k":
                        field["count"] = q.min_selections
                    y += 9
                    continue
                if kind == "checkbox" and (
                    isinstance(style, int) or style == "continuation"
                ):
                    # Include every wrapped line, in scanner coordinates.
                    width = pdf.stringWidth(line, "Helvetica", 11)
                    field.setdefault("label_boxes", []).append(
                        [115, y - 13.4, 115 + width, y + 6.3]
                    )
                if isinstance(style, int):
                    field["bubbles"].append((99, y - 4))
                    pdf.setStrokeColor(ink)
                    pdf.circle(99, 796 - y, 6, fill=0)
                    if fillable:
                        widget = dict(
                            x=93,
                            y=790 - y,
                            size=12 * scale,
                            relative=True,
                            borderWidth=1,
                            buttonStyle="circle",
                            shape="circle",
                            fieldFlags="",
                        )
                        if kind == "checkbox":
                            pdf.acroForm.checkbox(name=f"{name}.{style}", **widget)
                        else:
                            widget["fieldFlags"] = "radio"
                            pdf.acroForm.radio(
                                name=name, value=str(options[style]), **widget
                            )
                    label(115, y, line)
                elif style == "write":
                    field.setdefault("box", [88, y - 14, 553, y + 5])[3] = y + 5
                    pdf.setStrokeColor("#ADBEBE")
                    pdf.line(88, 790 - y, 553, 790 - y)
                elif style == "hint":
                    label(88, y, line, 10, "Helvetica-Bold", accent)
                elif style == "prompt":
                    label(88, y, line, 12, "Helvetica-Bold")
                else:
                    label(115, y, line)
                y += 21
            if fillable and "box" in field:
                left, top, right, bottom = field["box"]
                pdf.acroForm.textfield(
                    name=name,
                    x=left,
                    y=792 - bottom,
                    width=(right - left) * scale,
                    height=(bottom - top) * scale,
                    relative=True,
                    fieldFlags="multiline",
                    borderWidth=0,
                    fontSize=12,
                )
            y += 5
        if not packet_index:
            layout.update(fields=fields, page_count=page)
        if count and (page != count or fields != layout["fields"]):
            raise ValueError("The packet layout changed while printing.")
    save_layout(pdf, layout, fillable, code)
    return out.getvalue(), layout


def draw_markers(pdf, centers, height, size):
    for value, (x, y) in zip(MARKERS, centers):
        pdf.saveState()
        pdf.translate(x - size / 2, height - y - size / 2)
        pdf.scale(size / 6, size / 6)
        pdf.setFillColor("#000000")
        pdf.rect(0, 0, 6, 6, stroke=0, fill=1)
        pdf.setFillColor("#ffffff")
        for bit in range(16):
            if value & (1 << (15 - bit)):
                pdf.rect(1 + bit % 4, 4 - bit // 4, 1, 1, stroke=0, fill=1)
        pdf.restoreState()


def draw_qr(pdf, value, x, y, size):
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing

    qr = QrCodeWidget(value or "https://example.invalid/preview-only")
    _, _, w, h = qr.getBounds()
    drawing = Drawing(size, size, transform=[size / w, 0, 0, size / h, 0, 0])
    drawing.add(qr)
    renderPDF.draw(drawing, pdf, x, y)


def save_layout(pdf, layout, fillable, code):
    # Include coordinates for the local test filler, never a key or response.
    manifest = dict(
        fields=layout["fields"],
        pages=layout["page_count"],
        packets=len(layout.get("packet_tokens", [])),
        canvas_size=layout.get("canvas_size", [612, 792]),
        live=bool(code),
        fillable=fillable,
    )
    pdf.setKeywords(
        "EDSL-PAPER-1:"
        + base64.b64encode(
            json.dumps(manifest, separators=(",", ":")).encode()
        ).decode()
    )
    pdf.save()
