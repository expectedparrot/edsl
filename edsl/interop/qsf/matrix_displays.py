"""Display-only uses of a Likert grid without response columns."""

from html import unescape
import re

from ...questions import SurveyMessage
from .choices import simple_order
from .display_graphics import bound_passage
from .prompt_content import styled_prompt
from .questions import _static_message_settings, display, make_name
from .randomization import uses_source_order


def _placement(compiler, qid):
    """Require the original page and exclude any consumer of a missing answer."""
    if (not compiler.closed_inventory or qid in compiler.duplicate_qids
            or compiler.question_placements[qid] != 1):
        return
    locator = f"q://{qid}/"
    if (locator in str(compiler.source.flow.raw) or any(locator in str(b.raw) for b in compiler.blocks.values())
            or any(locator in str(q) for q in compiler.raw.values())):
        return
    for block in compiler.blocks.values():
        if not any(e.question_id == qid for e in block.elements):
            continue
        if not uses_source_order(block) or (block.raw.get("Options") or {}).get("Looping"):
            return
        pages = [[]]
        for e in block.elements:
            if e.kind == "page_break":
                pages.append([])
            else:
                if e.question_id == qid and e.raw.keys() - {"Type", "QuestionID"}:
                    return
                pages[-1].append(e.question_id)
        index = next(i for i, page in enumerate(pages) if qid in page)
        return pages[index], pages[index + 1] if index + 1 < len(pages) else []


def _following_grid(compiler, policy, following):
    """Prove that a saved full shuffle refers to rows in the following grid."""
    if not following or not isinstance(policy, dict) or policy.get("Type") != "Advanced":
        return
    grid = compiler.raw.get(following[0], {})
    layout = policy.get("Advanced")
    if (grid.get("QuestionType") != "Matrix" or grid.get("Selector") != "Likert"
            or not grid.get("Answers") or not isinstance(grid.get("Choices"), dict)
            or not isinstance(grid.get("ChoiceOrder"), list)
            or not grid["Choices"] or grid.get("Randomization") != policy
            or policy.keys() - {"Type", "Advanced", "EvenPresentation", "TotalRandSubset"}
            or policy.get("EvenPresentation") or policy.get("TotalRandSubset")
            or not isinstance(layout, dict)
            or layout.keys() - {"FixedOrder", "RandomizeAll", "RandomSubSet", "Undisplayed", "TotalRandSubset"}
            or any(layout.get(k) for k in ("RandomSubSet", "Undisplayed", "TotalRandSubset"))):
        return
    ids = list(map(str, grid.get("ChoiceOrder") or []))
    if (len(ids) == len(set(ids)) and set(ids) == grid["Choices"].keys()
            and layout.get("RandomizeAll") == ids and layout.get("FixedOrder") == ["{~Randomized~}"] * len(ids)):
        return following[0]


def display_matrix(compiler, q, raw, flow_id):
    """Build messages for explicit example lists or a timed picture with no cells."""
    text = raw.get("QuestionText")
    config = raw.get("Configuration") or {}
    validation = raw.get("Validation")
    if (raw.get("SubSelector") != "SingleAnswer" or raw.get("AnswerOrder") != []
            or raw.get("Answers") not in ([], {}) or q.scale or not isinstance(text, str) or not text or text != q.raw_text
            or not isinstance(config, dict)
            or config.keys() - {"QuestionDescriptionOption", "TextPosition", "ChoiceColumnWidth",
                                "ChoiceColumnWidthPixels", "RepeatHeaders", "WhiteSpace", "MobileFirst"}
            or config.get("TextPosition", "inline") != "inline" or raw.get("DisplayLogic")
            or any(raw.get(k, text) != text for k in ("QuestionText_Unsafe", "QuestionText_Safe"))
            or re.search(r"\$e?\{|\{[{%#]", unescape(text))
            or not isinstance(validation, dict) or not isinstance(validation.get("Settings"), dict)):
        return
    settings = validation["Settings"]
    force = settings.get("ForceResponse")
    if force not in ("OFF", "ON"):
        return
    metadata = dict(raw, ChoiceOrder=None, Randomization=None, Configuration={},
                    Validation=dict(validation, Settings=dict(settings, ForceResponse="OFF")))
    if not _static_message_settings(metadata):
        return
    placement = _placement(compiler, q.id)
    if not placement:
        return
    page, following = placement
    policy = raw.get("Randomization")
    name = make_name(q.export_tag, q.id, compiler.names.copy())
    if not q.choices:
        if (raw.get("Choices") not in ([], {}) or raw.get("ChoiceOrder") != []
                or len(page) != 2 or page[0] != q.id or not re.search(r"<img\b", text, re.I)
                or compiler.raw.get(page[1], {}).get("QuestionType") != "Timing"):
            return
        witness = _following_grid(compiler, policy, following)
        if (policy or force == "ON") and not witness:
            return
        try:
            item = bound_passage(compiler, text, name)
        except ValueError as exc:
            compiler.report(q.id, "Media", str(exc))
            return []
        compiler.names.add(name)
        compiler.matrix_displays[q.id] = dict(kind="timed_picture", timer_id=page[1],
                                              following_grid=witness, force_response=force)
        if witness:
            compiler.report(q.id, "MatrixDisplay",
                            f"No cells. Verify the saved shuffle against {witness} on the next page.",
                            category="question_content")
        return [item]

    rows = raw.get("Choices")
    ordered = [c.id for c in q.choices]
    shuffle = simple_order(policy, "All")
    if (force != "OFF" or not isinstance(rows, dict) or len(rows) != len(ordered)
            or not isinstance(raw.get("ChoiceOrder"), list)
            or ordered != list(map(str, raw["ChoiceOrder"])) or set(ordered) != rows.keys()
            or (policy and not shuffle and not simple_order(policy, "None"))
            or not display(text) or not display(text).endswith(":")):
        return
    labels = []
    for key in ordered:
        row = rows[key]
        if not isinstance(row, dict) or row.keys() != {"Display"} or not isinstance(row["Display"], str):
            return
        label = unescape(row["Display"]).strip()
        if not re.fullmatch(r"[•‣▪]\s+\S.*", label) or re.search(r"[<>]|\$e?\{|\{[{%#]", label):
            return
        labels.append(label)
    try:
        nodes, css = styled_prompt(text, name)
    except ValueError:
        return
    compiler.names.add(name)
    compiler.message_prompts[name] = nodes
    if css:
        compiler.message_css[name] = css
    items = [SurveyMessage(question_name=name, question_text=display(text))]
    for key, label in zip(ordered, labels):
        target = make_name(f"{name}_row_{key}", q.id, compiler.names)
        items.append(SurveyMessage(question_name=target, question_text=label))
    names = [item.question_name for item in items]
    compiler.matrix_displays[q.id] = dict(kind="list", rows=dict(zip(ordered, names[1:])), shuffle=shuffle)
    if shuffle and len(rows) > 1:
        compiler.question_plans.append(dict(
            kind="display_row_order", source_id=q.id, flow_id=flow_id,
            name=make_name(f"{name}_row_order", q.id, compiler.names),
            rows=names, questions=names[1:], sample_size=len(rows),
        ))
    return items


def video_matrix(compiler, q, raw):
    """An optional bipolar scale with zero rows has no response cells."""
    if (
        raw.get("QuestionType") != "Matrix" or raw.get("Selector") != "Bipolar"
        or q.choices or raw.get("Choices") not in ([], {}) or raw.get("ChoiceOrder") != []
        or raw.get("DisplayLogic") or raw.get("SubSelector")
    ):
        return False
    # Only scale metadata may remain. A carry-forward, a hidden field,
    # dynamic choices or an active validation could still generate cells.
    config = raw.get("Configuration") or {}
    if not isinstance(config, dict) or config.keys() - {
        "QuestionDescriptionOption", "TextPosition", "ChoiceColumnWidth", "MobileFirst",
    }:
        return False
    remaining = {k: v for k, v in raw.items() if k not in (
        "Answers", "AnswerOrder", "AnswerColumns", "Configuration",
    )}
    return bool(
        _static_message_settings(remaining)
        and (raw.get("Validation") or {}).get("Settings", {}).get("ForceResponse") == "OFF"
        and _placement(compiler, q.id)
    )
