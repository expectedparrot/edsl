"""Compile static stimuli selected alongside routing fields in a balanced draw."""

from dataclasses import dataclass, replace
from html import unescape
import json
import re

from .loops import bind_prompt_graphic, has_graphic, prompt_graphic, prompt_images
from .piping import emphasized_label, expand_prompt, prompt_sources, static_prompt
from .static_messages import markdown_passage
from .treatment import treatment_rows


@dataclass(frozen=True)
class TreatmentPrompt:
    text: str
    css: tuple[str, ...] = ()


def _image_rows(value, graphics):
    """Accept rectangular sheets of supplied raster files with a common width."""
    centered = re.fullmatch(r'<div style="text-align: center;">(.*)</div>', value, re.S)
    if centered:
        value = centered[1]
    if not has_graphic(graphics, value):
        raise ValueError("treatment image missing or unsupported")
    rows = re.split(r"<br\s*/?>", value, flags=re.I)
    tags = []
    widths = set()
    columns = None
    for line in rows:
        if re.sub(r"<img\b[^>]+>", "", line, flags=re.I).strip():
            raise ValueError("mixed text and treatment images")
        cells = prompt_images(line)
        if not cells or columns not in (None, len(cells)):
            raise ValueError("irregular treatment images")
        columns = len(cells)
        for match in cells:
            cell = match[0]
            width = re.search(r'style="\s*width:\s*([1-9][0-9]{0,3})px;?\s*"', cell)
            if not width and re.search(r"\s(?:style|width|height)=", cell, re.I):
                raise ValueError("unsupported treatment image dimensions")
            widths.add(int(width[1]) if width else None)
        tags.extend(cells)
    if len(widths) != 1:
        raise ValueError("unequal treatment image widths")
    return (columns, len(tags), widths.pop(), bool(centered)), tags


def _numbered_passage(text):
    """A single flat list with optional introductory text and trailing breaks."""
    parts = re.fullmatch(
        r"(.*?)<ol>(.*?)</ol>(?:\s|&nbsp;|<br\s*/?>)*", text, re.S | re.I
    )
    if not parts:
        return None
    intro = markdown_passage(parts[1]) if parts[1] else ""
    if intro is None:
        return None
    lines = []
    items = re.split(r"<li>(.*?)</li>", parts[2], flags=re.S | re.I)
    if len(items) < 3 or any(gap.strip() for gap in items[::2]):
        return None
    for item in items[1::2]:
        paragraph = re.fullmatch(r"\s*<p>(.*?)</p>\s*", item, re.S | re.I)
        body = markdown_passage(paragraph[1] if paragraph else item)
        if not body or not body.strip() or "\n" in body.strip():
            return None
        lines.append(f"{len(lines) + 1}. {body.strip()}")
    return (intro.rstrip() + "\n\n" if intro.strip() else "") + "\n".join(lines)


def _copy_passages(compiler, node):
    """Resolve a unique passive text definition before reserving an arm."""
    definitions = {}
    arms = []
    for arm in node.children:
        fields = []
        for field in arm.raw["EmbeddedData"]:
            value = field.get("Value")
            if isinstance(value, str) and "${q://" in value:
                for qid in prompt_sources(value):
                    if not isinstance(qid, str) or qid in compiler.duplicate_qids:
                        raise ValueError("ambiguous treatment passage")
                    raw = compiler.raw.get(qid, {})
                    text = static_prompt(raw)
                    if (
                        not text or raw.get("QuestionType") != "DB" or raw.get("Selector") != "TB"
                        or raw.get("Choices") or re.search(r"<(?:img|source)\b", text, re.I)
                    ):
                        raise ValueError("non-text treatment passage")
                    definitions[qid] = text
                field = {**field, "Value": expand_prompt(value, definitions).strip()}
            fields.append(field)
        arms.append(replace(arm, raw={**arm.raw, "EmbeddedData": fields}))
    return replace(node, children=arms)


def _emphasis(value):
    """Convert passive authored emphasis to Markdown, keeping punctuation literal."""
    # Some exports close the two emphasis tags in the same order they opened.
    rules = set()

    def underline(match):
        rules.add(
            ".edsl-question-text em { text-decoration: underline; font-weight: bold; font-style: normal; }"
        )
        return "<em>" + match[1] + "</em>"

    def color(match):
        rgb = [int(part) for part in match[1].split(",")]
        if max(rgb) > 255:
            raise ValueError("invalid treatment text color")
        rules.add(
            ".edsl-question-text em { color: #%02x%02x%02x; font-weight: bold; font-style: normal; }"
            % tuple(rgb)
        )
        return "<em>" + match[2] + "</em>"

    value = re.sub(r"<strong><u>([^<>]*)</(?:strong></u|u></strong)>", underline, value)
    value = re.sub(
        r'<span style="color: rgb\((\d{1,3}, \d{1,3}, \d{1,3})\);"><strong>([^<>]*)</strong></span>',
        color,
        value,
    )
    highlight = re.fullmatch(
        r'<span style="background-color:(#[a-fA-F0-9]{6});">([^<>]*(?:<strong>[^<>]+</strong>[^<>]*)*)</span>',
        value,
    )
    if highlight:
        rules.add(
            ".edsl-question-text em { font-style: normal; background-color: "
            + highlight[1] + "; }"
        )
        value = highlight[2]
    if len(rules) > 1:
        raise ValueError("different emphasis styles in a treatment")
    result = _numbered_passage(value) if "<ol>" in value.lower() else markdown_passage(value)
    if result is None:
        raise ValueError("unsupported formatted treatment")
    if highlight:
        result = "_" + result + "_"
    return result, tuple(rules)


def _choose(expressions, draw):
    return "{{ [" + ", ".join(expressions) + "][" + draw + ".answer | int] }}"


def label_only(compiler, key, values):
    """Permit raw comparisons but never send formatted codes through a prompt."""
    if compiler.scripted or not all(emphasized_label(v) for v in values if "<" in v):
        return False
    needle = "${e://Field/" + key + "}"
    found = False
    for raw in compiler.raw.values():
        if needle.casefold() in str(raw.get("QuestionText")).casefold():
            return False
        if any(needle in str(raw.get(k)) for k in ("Answers", "Choices")):
            found = True
    return found


def treatment_prompts(compiler, node, writers):
    """Validate the entire bank before attaching files or reserving an arm."""
    if (
        not compiler.literal_writes
        or not compiler.plain_draw(node)
        or not all(
            isinstance(arm.raw.get("EmbeddedData"), list)
            and all(isinstance(f, dict) for f in arm.raw["EmbeddedData"])
            and compiler.supports_positioned_literal(arm)
            for arm in node.children
        )
    ):
        raise ValueError("unsupported treatment metadata")
    rows = treatment_rows(_copy_passages(compiler, node), writers, target="balanced", allow_markup=True)
    bank = {}
    has_labels = False
    for key in rows[0]:
        values = [row[key] for row in rows]
        if not any("<" in value for value in values):
            continue
        if any(
            count
            for field, count in compiler.writers.items()
            if field != key and field.casefold() == key.casefold()
        ):
            raise ValueError("ambiguous treatment field spelling")
        needle = "${e://Field/" + key + "}"
        if label_only(compiler, key, values):
            has_labels = True
            continue
        used = False
        message_only = True
        for raw in compiler.raw.values():
            text = raw.get("QuestionText") or ""
            if any(needle in str(raw.get(k)) for k in ("Answers", "Choices")):
                raise ValueError("formatted answer labels require review")
            if needle in text:
                if raw.get("QuestionType") not in {"DB", "MC", "TE"} or re.search(
                    r"<[^>]*" + re.escape(needle), text
                ):
                    raise ValueError("formatted field outside ordinary prompt text")
                message_only &= (
                    raw.get("QuestionType") == "DB" and raw.get("Selector") == "TB"
                )
                used = True
        if not used:
            raise ValueError("unresolved formatted field destination")
        if any(re.search(r"[{}]", unescape(v)) for v in values):
            raise ValueError("dynamic treatment content")
        if any("<img" in v.lower() for v in values):
            images = [_image_rows(v, compiler.graphics) for v in values]
            if len({layout for layout, _ in images}) != 1:
                raise ValueError("different treatment image layouts")
            if images[0][0][0] > 1 and not message_only:
                raise ValueError("multi-column images require a display message")
            bank[key] = images[0][0], [cells for _, cells in images], ()
        else:
            text, styles = zip(*(_emphasis(v) for v in values))
            if len(set(styles)) != 1:
                raise ValueError("different text styles in different arms")
            if styles[0] and "background-color" in styles[0][0]:
                # The emphasis selector is scoped to a question. Do not let
                # another field in the same prompt inherit its highlight.
                for raw in compiler.raw.values():
                    prompt = raw.get("QuestionText") or ""
                    if needle in prompt and re.search(
                        r"\$\{e://Field/|[*_]", prompt.replace(needle, "")
                    ):
                        raise ValueError("ambiguous treatment highlight")
            bank[key] = None, text, styles[0]
    if not bank and not has_labels:
        raise ValueError("no formatted treatment fields")
    return rows, bank


def bind_treatment_prompts(compiler, bank, draw):
    """Use the saved allocator answer for every image slot and passage."""
    for key, (layout, values, styles) in bank.items():
        if not layout:
            quoted = [
                json.dumps(v, ensure_ascii=False)
                .replace("&", r"\u0026")
                .replace("<", r"\u003c")
                for v in values
            ]
            yield key, TreatmentPrompt(_choose(quoted, draw), styles)
            continue
        columns, _, width, centered = layout
        slots = []
        for cells in zip(*values):
            expressions = [
                "scenario." + bind_prompt_graphic(compiler, tag) for tag in cells
            ]
            slots.append("![](" + _choose(expressions, draw) + ")")
        yield key, TreatmentPrompt(
            "\n".join(slots), _sheet_css(columns, width, centered)
        )


def _sheet_css(columns, width, centered):
    rules = []
    if width:
        rules.append(
            f".edsl-question-image {{ width: {width}px; max-width: 100%; height: auto; }}"
        )
    if centered:
        rules.append(".edsl-question-image { margin-inline: auto; }")
    if columns > 1:
        rules.extend(
            (
                ".edsl-survey-message-question > div { display: grid; "
                f"grid-template-columns: repeat({columns}, minmax(0, 1fr)); }}",
                ".edsl-survey-message-question > div > div:has(.edsl-question-text) { grid-column: 1 / -1; }",
                ".edsl-question-image { margin-inline: auto; }",
            )
        )
    return tuple(rules)


def fixed_sheet(compiler, text):
    """Bind a supplied image sheet in a display message with a literal caption."""
    matches = prompt_images(text)
    if not matches or not has_graphic(compiler.graphics, text):
        return None
    sheet = text[matches[0].start() : matches[-1].end()]
    # An editor can wrap the second row in one or more new paragraphs.
    sheet = re.sub(r"(?:\s*<div>\s*)+", "<br>", sheet, flags=re.I)
    try:
        (columns, _, width, centered), _ = _image_rows(sheet, compiler.graphics)
    except ValueError:
        return None
    return TreatmentPrompt(
        prompt_graphic(compiler, text), _sheet_css(columns, width, centered)
    )


def stratified_prompts(compiler, children, start):
    """Balance separately within strata and share one downstream stimulus bank.

    Only consecutive, exhaustive branches on one known field qualify. Derive
    a display index from the winning reservation. Each allocator still has
    its own counter and is reached only in its original branch.
    """
    from ...questions import QuestionCompute
    from .questions import make_name
    from .treatment import matching_field_values

    if (
        not compiler.literal_writes
        or not compiler.allocation_scope
        or start + 1 >= len(children)
    ):
        return 0
    groups, covered = [], set()
    controller = None
    for i in range(start, len(children)):
        branch = children[i]
        logic = branch.branch_logic
        if (
            branch.type != "branch"
            or len(branch.children) != 1
            or branch.raw.keys()
            - {"Type", "FlowID", "Flow", "Description", "BranchLogic"}
            or not isinstance(logic, dict)
            or set(logic) != {"0", "Type"}
            or not isinstance(logic["0"], dict)
            or set(logic["0"]) != {"0", "Type"}
        ):
            return 0
        term = logic["0"]["0"]
        if not isinstance(term, dict) or term.get("LogicType") != "EmbeddedField":
            return 0
        key = term.get("LeftOperand")
        if not isinstance(key, str) or controller not in (None, key):
            return 0
        controller = key
        domain = compiler.guaranteed_field_domains.get(key)
        if (
            not domain
            or len(domain) < 2
            or key not in compiler.fields
            or compiler.fields[key][1] != domain
        ):
            return 0
        matches = matching_field_values(term, domain)
        (draw,) = branch.children
        if (
            not matches
            or covered.intersection(matches)
            or draw.type != "randomizer"
            or not compiler.plain_draw(draw)
            or draw.randomizer.present != 1
            or draw.randomizer.evenly is not True
            or len(draw.children) < 2
            or any(arm.type != "embedded_data" for arm in draw.children)
        ):
            return 0
        guard = compiler.branch_condition(logic)
        if not guard:
            return 0
        groups.append((draw, f"not ({guard})", sorted(matches)))
        covered.update(matches)
        if covered == domain:
            break
    if len(groups) < 2 or covered != domain:
        return 0

    # Check all arms together before adding any file, question or state step.
    # This also verifies identical field sets, compatible layouts and no
    # unrelated writers. The combined node is never used for allocation.
    arms = [arm for draw, _, _ in groups for arm in draw.children]
    ids = [arm.id for arm in arms] + [draw.id for draw, _, _ in groups]
    if not all(ids) or len(set(ids)) != len(ids):
        return 0
    try:
        rows, bank = treatment_prompts(
            compiler, replace(groups[0][0], children=arms), compiler.writers
        )
    except ValueError:
        return 0
    keys = set(rows[0])
    if controller in keys or keys.intersection(compiler.fields):
        return 0

    name = make_name("qsf_stimulus_index", groups[0][0].id, compiler.names)
    offset = 0
    index = "''"
    for draw, guard, values in groups:
        count = len(draw.children)
        compiler.balanced_fields(
            draw, rows[offset : offset + count], guard, preserve=keys
        )
        allocation = compiler.assignments[-1]
        allocation.update(
            prompt_fields=list(bank),
            prompt_index=name,
            prompt_offset=offset,
            stratum_field=controller,
            stratum_values=values,
        )
        answer = allocation["question"]
        ids = [str(i) for i in range(count)]
        index = (
            f"({offset} + ({answer}.answer | int)) if {answer} is defined "
            f"and {answer}.answer in {ids!r} else ({index})"
        )
        offset += count
    position = len(compiler.items)
    compiler.items.append(
        QuestionCompute(
            question_name=name,
            question_text="{{ " + index + " }}",
            result_type="text",
        )
    )
    compiler.field_windows.append((position, position))
    compiler.stimulus_fields.update(bind_treatment_prompts(compiler, bank, name))
    for key in keys:
        field, _ = compiler.fields[key]
        domain = {row[key] for row in rows}
        compiler.fields[key] = field, domain
        compiler.guaranteed_field_domains[key] = domain
    return len(groups)
