"""Compile static and answer-driven Loop & Merge rows with stable source IDs."""

import hashlib
import json
import re
from copy import deepcopy
from dataclasses import replace
from html import escape, unescape
from math import isfinite

from ...questions import QuestionCompute
from ...scenarios import FileStore
from ...surveys.in_page_conditions import MatrixCellSelected
from ...surveys.qsf_parser import QSFParser
from .display_graphics import bind_graphic
from .displayed_choices import displayed_draw
from .logic import boolean_expression
from .loop_feedback import remember_visit
from .loop_validation import any_visit_range
from .loop_retries import retry_pages, retry_plan, retry_question
from .choices import selected_choice_source
from .piping import PROMPT_FIELD, pipe_choices
from .questions import display, labels, make_name
from .randomization import compact_question_layout, position_list, question_layout, uses_source_order
from .skips import entry_presence
from .treatment import exclude_when, prompt_integers

_FIELD = re.compile(r"\$\{lm://Field/([1-9][0-9]*)/?\}")
# Each source is a lookup key for a supplied FileStore. Ignore passive
# editor styles only. An unrecognized attribute leaves the entire row for review.
_EXTERNAL = re.compile(r'https?://[A-Za-z0-9.-]+/[^\s<>"{}]+', re.I)
_LIBRARY_PREFIX = (
    r"https://[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.qualtrics\.com/"
    r"(?:CP|ControlPanel)/Graphic\.php\?IM="
)
_LIBRARY = re.compile(_LIBRARY_PREFIX + r"(IM_[A-Za-z0-9]+)", re.I)
_DIMENSION = r'(?:width|height)="[0-9]+%?"'
_STYLE = (
    r'style="\s*(?:(?:(?:width|height):\s*[0-9]+px;?|cursor: default;|'
    r"color: rgb\([0-9, ]+\);|font-family: (?:[a-zA-Z0-9 ,-]|&quot;)+;|"
    r'font-size: [0-9]+px;|background-color: rgb\([0-9, ]+\);)\s*)+"'
)
_ATTRS = rf"(?:\s+(?:{_DIMENSION}|{_STYLE}))*"


def image_tag(source):
    return re.compile(rf'<img{_ATTRS}\s+src="{source}"{_ATTRS}\s*/?>', re.I)


_IMAGE = image_tag(f"({_EXTERNAL.pattern})")
_IMAGE_FIELD = image_tag(_FIELD.pattern)
# A Qualtrics library URL may keep only the opaque graphic ID in the row.
# Limit the extra editor styles to this form of image.
_ID_STYLE = r'(?:style="(?:border-width: 0px; border-style: solid;|max-height: [0-9]+px;)")'
_ID_ATTRS = rf"(?:\s+(?:{_DIMENSION}|{_STYLE}|{_ID_STYLE}))*"
_IMAGE_ID = re.compile(
    rf'<img{_ID_ATTRS}\s+src="({_LIBRARY_PREFIX}){_FIELD.pattern}"{_ID_ATTRS}\s*/?>',
    re.I,
)
_PASSIVE = re.compile(
    r'</?(?:b|strong|i|em|u|p|div)>|<br\s*/?>|<div style="text-align: (?:center|justify);">',
    re.I,
)
LOOP_PROMPTS = {
    "QuestionText",
    "QuestionText_Safe",
    "QuestionText_Unsafe",
    "QuestionDescription",
}
_TEXT_KEYS = LOOP_PROMPTS | {"Display"}


_CELL_ANSWER = re.compile(
    r"\$\{q://([^/{}]+)/(ChoiceGroup/SelectedChoices|ChoiceTextEntryValue)(?:/([^/{}]+))?\}"
)


_CHOICE_ANSWER = re.compile(
    r"\$\{q://([^/{}]+)/(ChoiceGroup/(?:SelectedChoices|UnselectedChoices)|ChoiceTextEntryValue)(?:/([^/{}]+))?\}"
)


def loop_reference(test):
    """Validate the QSF scope, operator and both locators before row lookup."""
    if (
        test.get("Type") != "Expression"
        or test.get("LogicType") != "Question"
        or test.get("QuestionIsInLoop") != "yes"
        or test.get("_HiddenExpression") not in (None, False, "")
        or test.keys()
        - {
            "Type",
            "LogicType",
            "QuestionID",
            "QuestionIDFromLocator",
            "QuestionIsInLoop",
            "LoopAndMergeLoops",
            "LoopTarget",
            "FunctionName",
            "ChoiceLocator",
            "LeftOperand",
            "RightOperand",
            "Operator",
            "Description",
            "IgnoreCase",
            "Conjunction",
            "Conjuction",
            "_HiddenExpression",
        }
    ):
        return None
    qid = test.get("QuestionID")
    scope = test.get("LoopAndMergeLoops")
    if (
        not isinstance(qid, str)
        or not qid
        or test.get("QuestionIDFromLocator", qid) != qid
        or not isinstance(scope, str)
        or scope.count(",") != 1
    ):
        return None
    block, row = scope.split(",")
    if not block or not row:
        return None
    locator = test.get("ChoiceLocator")
    prefix = f"q://{qid}/"
    if not isinstance(locator, str) or not locator.startswith(prefix):
        return None
    part = locator[len(prefix) :]
    op = test.get("Operator")
    if row.lower() == "all":
        if (
            row != "all"
            or op != "EqualTo"
            or test.get("LoopTarget") != "evaluateAllInArrayFunction"
            or test.get("FunctionName") != "evaluateAllInArrayFunction"
            or test.get("LeftOperand") != locator
            or test.get("IgnoreCase")
            or not re.fullmatch(r"ChoiceNumericEntryValue/[1-9][0-9]*", part)
        ):
            return None
        return block, row, qid
    if part == "DisplayableQuestion/1" and op in ("Displayed", "NotDisplayed"):
        part = "QuestionDisplayed"
    elif part == "ChoiceTextEntryValue":
        if op not in (
            "EqualTo",
            "Contains",
            "LessThan",
            "LessThanOrEqual",
            "GreaterThan",
            "GreaterThanOrEqual",
        ):
            return None
    elif not (re.fullmatch(r"SelectableChoice/[^/]+", part) and op == "Selected"):
        return None
    if row == "any":
        if (
            op != "Selected"
            or test.get("LoopTarget") != "evaluateAnyInArrayFunction"
            or test.get("FunctionName") != "evaluateAnyInArrayFunction"
            or test.get("LeftOperand") != locator
        ):
            return None
        return block, row, qid
    if test.get("LoopTarget") != "none" or "FunctionName" in test:
        return None
    if test.get("LeftOperand") != f"q://{row}_{qid}/{part}":
        return None
    return block, row, qid


def row_condition(compiler, test, preceding, *, current=None):
    """Read one earlier row, any selection, or equality across a full slider loop."""
    key = loop_reference(test)
    if not key:
        return None
    block, row, qid = key
    if row in ("any", "all"):
        if current is not None:
            if row == "all":
                return None
            # A fixed loop can only have observed answers up to this point.
            block, answer = current
            answers = [
                a
                for (b, _, q), a in compiler.loop_answers.items()
                if b == block and q == qid
            ] + [answer]
        else:
            if block not in preceding:
                return None
            plan = next(
                (
                    p
                    for p in compiler.assignments
                    if p.get("kind") == "loop_rows" and p["block_id"] == block
                ),
                None,
            )
            if not plan:
                return None
            if row == "all":
                # Require a full population. A sample or conditional visit
                # cannot establish equality across every authored row.
                raw = compiler.raw.get(qid, {})
                if (
                    compiler.block_placements[block] != 1
                    or plan["policy"] not in ("None", "All")
                    or plan.get("eligibility")
                    or plan.get("guarded")
                    or raw.get("QuestionType") != "Slider"
                    or raw.get("DisplayLogic")
                    or raw.get("InPageDisplayLogic")
                ):
                    return None
            answers = [compiler.loop_answers.get((block, k, qid)) for k in plan["rows"]]
        terms = [row_test(compiler, test, answer) for answer in answers]
        if not terms or not all(terms):
            return None
        joiner = " and " if row == "all" else " or "
        return joiner.join(f"({term})" for term in terms)
    if block not in preceding:
        return None
    return row_test(compiler, test, compiler.loop_answers.get(key))


def row_test(compiler, test, answer):
    if not answer or len(answer[1]) != 1:
        return None
    question, (item,) = answer
    op = test["Operator"]
    if test.get("LoopTarget") == "evaluateAllInArrayFunction":
        from .skips import entry_comparison

        row = test["ChoiceLocator"].rsplit("/", 1)[1]
        if (
            item.question_type != "numerical"
            or len(question.choices) != 1
            or question.choices[0].id != row
        ):
            return None
        return entry_comparison(item, test)
    if op in ("Displayed", "NotDisplayed"):
        # A message has a positive receipt even though it has no input.
        # A blank optional input, in contrast, cannot establish visibility.
        if item.question_type != "survey_message":
            return None
        name = item.question_name
        symbol = "==" if op == "Displayed" else "!="
        return f"{{{{ {name}.answer if {name} else 'None' }}}} {symbol} 'continued'"
    locator = test["ChoiceLocator"].replace(
        f"q://{test['QuestionID']}/", f"q://{question.id}/", 1
    )
    local = {
        k: v
        for k, v in test.items()
        if k not in ("LoopTarget", "LoopAndMergeLoops", "FunctionName")
    }
    local.update(
        QuestionID=question.id,
        QuestionIDFromLocator=question.id,
        QuestionIsInLoop="no",
        ChoiceLocator=locator,
        LeftOperand=locator,
    )
    if op == "Selected":
        return compiler.answer_test(local, answer, allow_missing=True)
    return compiler.entry_condition(local, answer)


def bind_display(
    logic, prior, row_key, *, block_id, row_id, table, fixed, single, compiler, reactive
):
    """Bind current-row tests and validate the scope of any-row selections."""
    logic = deepcopy(logic)
    if not isinstance(logic, dict):
        raise ValueError("Malformed loop display condition")

    def bind(test):
        source = test.get("QuestionID")
        kind = test.get("LogicType")
        if source is not None and not isinstance(source, str):
            return None
        if not reactive and kind == "LoopAndMerge":
            # The condition names a table row, independent of the position
            # at which this respondent encounters it in a shuffle.
            left = test.get("LeftOperand")
            if (
                test.keys() - {"Type", "LogicType", "LeftOperand", "RightOperand",
                               "Operator", "Conjunction", "Conjuction", "Description"}
                or test.get("Type") != "Expression"
                or test.get("RightOperand") != "lm://CurrentLoop"
                or test.get("Operator") not in ("EqualTo", "NotEqualTo")
                or not isinstance(left, str)
                or not isinstance(block_id, str)
                or not left.startswith(block_id + ",")
                or left.split(",", 1)[1] not in table
            ):
                return None
            matches = left == f"{block_id},{row_id}"
            value = matches if test["Operator"] == "EqualTo" else not matches
            joins = {k: test[k] for k in ("Conjunction", "Conjuction") if k in test}
            test.clear()
            test.update(Type="Expression", LogicType="BooleanValue", Value=value, **joins)
            return "True"
        if not reactive and (
            (kind == "EmbeddedField" and isinstance(test.get("LeftOperand"), str)
             and test["LeftOperand"] in compiler.fields)
            or (kind == "Question" and test.get("QuestionIsInLoop") == "no"
                and isinstance(source, str) and source in compiler.earlier_answers
                and test.get("Operator") == "Selected")
        ):
            # An earlier field or answer stays fixed throughout the loop.
            # Validate it before expanding, then let the ordinary display
            # compiler bind it in the context of each visit.
            test.pop("Description", None)
            return compiler.condition_test(test)
        locator = test.get("ChoiceLocator", "")
        scope = loop_reference(test)
        if not reactive and scope and scope[1] == "any":
            # Copied one-row blocks can retain the original block ID. Only
            # the unique local QID can supply the answer in that case.
            if (
                not fixed
                or source not in prior
                or compiler.raw[source].get("DisplayLogic")
                or compiler.question_placements[source] != 1
                or (
                    scope[0] != block_id
                    and not (
                        single
                        and scope[0] in compiler.blocks
                        and (compiler.blocks[scope[0]].raw.get("Options") or {}).get(
                            "LoopingOptions"
                        )
                    )
                )
                or locator.split("/")[-1] not in prior[source]
            ):
                return None
            test.pop("Description", None)
            return "True"
        if (
            source not in prior
            or test.get("LogicType") != "Question"
            or test.get("Type") != "Expression"
            or test.get("QuestionIsInLoop") != "yes"
            or test.get("LoopAndMergeLoops") != "current"
            or test.get("LoopTarget", "none") != "none"
            or test.get("Operator") not in ("Selected", "NotSelected")
            or test.get("QuestionIDFromLocator", source) != source
            or test.get("LeftOperand", locator) != locator
            or not isinstance(locator, str)
            or not locator.startswith(f"q://{source}/SelectableChoice/")
            or locator.split("/")[-1] not in prior[source]
            or (compiler.raw[source].get("DisplayLogic") and (
                reactive or test["Operator"] != "Selected"
            ))
        ):
            return None
        virtual = f"{source}_loop_{row_key}"
        choice = locator.split("/")[-1]
        if locator != f"q://{source}/SelectableChoice/{choice}":
            return None
        target = f"q://{virtual}/SelectableChoice/{choice}"
        test.update(
            QuestionID=virtual,
            QuestionIDFromLocator=virtual,
            ChoiceLocator=target,
            LeftOperand=target,
            QuestionIsInLoop="no",
        )
        for key in ("Description", "LoopAndMergeLoops", "LoopTarget"):
            test.pop(key, None)
        return "True"

    # Only rewrite the locators. Preserve inPage on the returned payload
    # so the ordinary page compiler emits a live Humanize condition.
    validated = {**logic, "inPage": False} if reactive else logic
    if not boolean_expression(validated, bind):
        raise ValueError("Unsupported loop display condition")
    return logic


def graphic_reference(graphics, match):
    return graphic_from_url(graphics, match[1])


def graphic_from_url(graphics, url):
    """Only look up files supplied by the caller. Never retrieve a source URL."""
    if not _EXTERNAL.fullmatch(url):
        raise ValueError("Expected an absolute HTTP(S) graphic reference")
    library = _LIBRARY.fullmatch(url)
    if library and url not in graphics:
        key = (library[1], "")
        return key, graphics.get(key, graphics.get(library[1]))
    key = ("url_" + hashlib.sha256(url.encode()).hexdigest(), "")
    return key, graphics.get(url)


def bind_prompt_graphic(compiler, match):
    """Return the shared Scenario column for one previously validated image."""
    key, image = graphic_reference(compiler.graphics, match)
    compiler.scenario_field_names.update(compiler.names)
    field = bind_graphic(
        key, image, compiler.graphic_fields, compiler.scenario_field_names
    )
    compiler.names.add(field)
    return field


def prompt_graphic(compiler, text, *, option=False):
    """Bind each raster to its reusable scenario field in authored order."""

    def bind(match):
        field = bind_prompt_graphic(compiler, match)
        reference = "{{ scenario." + field + " }}"
        return reference if option else "\n\n![](" + reference + ")\n\n"

    return _IMAGE.sub(bind, text)


def prompt_images(text):
    return list(_IMAGE.finditer(text))


def has_graphic(graphics, text):
    matches = prompt_images(text)
    if not matches or len(matches) != len(re.findall(r"<img\b", text, re.I)):
        return False
    for match in matches:
        _, image = graphic_reference(graphics, match)
        if not (
            isinstance(image, FileStore)
            and image.base64_string
            and image.mime_type
            in ("image/png", "image/jpeg", "image/gif", "image/webp")
        ):
            return False
    return True


def bind_text(value, cells, path=(), *, prior_answers=()):
    if isinstance(value, dict):
        return {
            k: bind_text(v, cells, (*path, k), prior_answers=prior_answers)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [bind_text(v, cells, path, prior_answers=prior_answers) for v in value]
    if not isinstance(value, str):
        return value
    key = path[-1] if path else None
    # Only actual option text can use an answer. Other Display properties
    # include scale anchors and metadata whose keys must remain static.
    choice_label = len(path) == 3 and path[0] == "Choices" and key == "Display"
    if "${q://" in value:
        pattern = _CHOICE_ANSWER if choice_label else _CELL_ANSWER
        if (
            (key not in _TEXT_KEYS or (key == "Display" and not choice_label))
            or re.search(r"<[^>]*\$\{q://", value)
            or "${q://" in pattern.sub("", value)
            or any(
                m.groups() not in prior_answers for m in pattern.finditer(value)
            )
        ):
            raise ValueError("Unsupported prior answer in loop prompt")
    if (key in _TEXT_KEYS - {"Display"} or choice_label) and "<img" in value.lower():

        def source(match):
            url = cells.get(match[1])
            if isinstance(url, str):
                url = url.strip(" \t")
            if not isinstance(url, str) or not _EXTERNAL.fullmatch(url):
                raise ValueError("Loop image requires a raster reference")
            return '<img src="' + url + '">'

        def library_source(match):
            graphic = cells.get(match[2])
            if not isinstance(graphic, str) or not re.fullmatch(r"IM_[A-Za-z0-9]+", graphic):
                raise ValueError("Loop library image requires a graphic ID")
            return '<img src="' + match[1] + graphic + '">'

        value = _IMAGE_ID.sub(library_source, value)
        value = _IMAGE_FIELD.sub(source, value)
    if "${lm://" not in value:
        return value
    if key not in _TEXT_KEYS or re.search(r"<[^>]*\$\{lm://", value):
        raise ValueError("Loop value occurs in a control or HTML attribute")

    def check_answer(pipe):
        if (
            key == "Display" and not choice_label
        ) or pipe.groups() not in prior_answers:
            raise ValueError("Unresolved answer in loop field")
        return ""

    def insert(match):
        cell = cells.get(match[1])
        if (
            isinstance(cell, (int, float))
            and not isinstance(cell, bool)
            and isfinite(cell)
        ):
            cell = str(cell)
        if not isinstance(cell, str):
            raise ValueError("Missing loop field")
        # Keep the original references until the normal question compiler
        # binds them. Only text positions may depend on submitted answers.
        literal = _CELL_ANSWER.sub(check_answer, cell)
        if key != "Display" and _IMAGE.fullmatch(cell.strip()):
            return cell
        plain = _PASSIVE.sub("", literal)
        if re.search(r"<[!a-zA-Z/]|\$\{|\{[{%#]", unescape(plain)):
            raise ValueError(
                "Loop field contains unsupported markup or another expression"
            )
        # Only retain simple formatting already handled by the native prompt
        # converter. Escape every text fragment, including encoded delimiters.
        parts = []
        start = 0
        for tag in _PASSIVE.finditer(cell):
            parts.extend((escape(unescape(cell[start : tag.start()])), tag[0]))
            start = tag.end()
        parts.append(escape(unescape(cell[start:])))
        return "".join(parts)

    result = _FIELD.sub(insert, value)
    if key != "Display":
        # Resolve the ordinal after the compiler has assigned native block
        # names and checked the source prompt for authored Jinja expressions.
        remaining = result.replace("${lm://CurrentLoopNumber}", "").replace(
            "${lm://TotalLoops}", ""
        )
    else:
        remaining = result
    if "${lm://" in remaining:
        raise ValueError("Unrecognized loop expression")
    return result


def _loop_player(text, cells):
    """Bind one entire, quoted media source. No partial URL or attribute interpolation."""
    from ...coop.completion_redirects import static_https_url
    from .video import native_player

    match = re.search(r"""<source\s+[^<>]*?\bsrc\s*=\s*(["'])(\$\{lm://Field/([1-9][0-9]*)/?\})\1""", text, re.I)
    if (not match or text.count("${") != 1
            or re.search(r"<(?!/?(?:audio|video|source|br|div|p)\b)|\son[a-z]+\s*=|\bstyle\s*=", text, re.I)):
        raise ValueError("Loop player requires a single source field")
    url = cells.get(match[3])
    if not isinstance(url, str) or not _EXTERNAL.fullmatch(url):
        raise ValueError("Invalid loop media source")
    url = static_https_url(url)
    bound = text.replace(match[2], escape(url, quote=True))
    player = native_player(bound, display(bound), {})
    if not player or player[0]["src"] != url:
        raise ValueError("Unsupported loop media player")
    return bound


def bind_row(qid, raw, cells, prior_answers, referenced, *, submitted=None):
    allowed = prior_answers
    if submitted:
        raw, local = _visit_prompts(raw, submitted)
        allowed = prior_answers.keys() | local
    payload = bind_text(raw, cells, prior_answers=allowed)
    choices = payload.get("Choices")
    if "${q://" not in str(choices):
        return payload
    # Each form field becomes a separate question with a stable answer
    # name. Its label can use the same submitted pipes as the prompt.
    form = raw.get("QuestionType") == "TE" and raw.get("Selector") == "FORM"
    # Routing tests compare against source labels. A dynamically rendered
    # label cannot safely serve as a literal in a current-row condition.
    if (
        (referenced and not form)
        or (raw.get("QuestionType") != "MC" and not form)
        or not isinstance(choices, dict)
        or any(
            raw.get(k)
            for k in (
                "DefaultChoices",
                "DynamicChoices",
                "DynamicChoicesData",
                "ChoiceRandomization",
            )
        )
    ):
        raise ValueError("Loop choice needs a fixed answer key")
    # Check all labels together before expanding any rows. Leave the source
    # locators intact for the ordinary question compiler to bind once.
    q = QSFParser({})._normalize_question(qid, payload)
    if not q.choices or (not form and q.type not in ("single_choice", "multi_choice")):
        raise ValueError("Unsupported loop choice type")
    bound = pipe_choices(q.choices, prior_answers, used_as_keys=not form)
    if any("${q://" in str(c.text) for c in bound):
        raise ValueError("Loop choices need stable, distinct answer labels")
    return payload


def entered_rows(compiler, question, items, table, prior_answers, compute):
    """Repeat in form order, keeping distinct slots even for identical text."""
    qid = question.id
    source = compiler.raw[qid]
    ids = [c.id for c in question.choices]
    if (
        source.get("QuestionType") != "TE"
        or source.get("Selector") != "FORM"
        or source.get("Randomization")
        or len(ids) != len(items)
        or len(set(ids)) != len(ids)
        or set(ids) != set(table)
    ):
        return None
    rows, conditions = {}, {}
    for key, item in zip(ids, items):
        name = item.question_name
        if (
            item.question_type != "free_text"
            or prior_answers.get((qid, "ChoiceTextEntryValue", key)) != name
            or name not in compiler.text_entry_guards
        ):
            return None
        skip = compiler.text_entry_guards[name]
        if compute:
            # A computed selection cannot apply a prior page's skip rule.
            # A stale answer after Back must not enter the eligible pool.
            if skip:
                return None
            test = (
                f"{name} is defined and {name}.answer is string and {name}.answer != ''"
            )
        else:
            test = entry_presence(name, "NotEmpty")
            if skip:
                test = f"not ({skip}) and ({test})"
        conditions[key] = test
        rows[key] = {
            **table[key],
            "1": "${q://" + qid + "/ChoiceTextEntryValue/" + key + "}",
        }
    return rows, conditions


def answer_rows(compiler, spec, table, prior_answers, *, compute=False):
    """Bind Field/1 and eligibility to the same stable source choice ID."""
    qid = spec.get("QID")
    locator = spec.get("Locator")
    if (
        not isinstance(qid, str)
        or not isinstance(locator, str)
        or locator != spec.get("ChoiceGroupLocator")
        or qid not in compiler.earlier_answers
        or compiler.question_placements[qid] != 1
        or spec.get("Randomization", "None") not in ("None", "All", "Subset")
        or any("1" in row for row in table.values())
    ):
        return None
    question, items = compiler.earlier_answers[qid]
    source = compiler.raw[qid]
    if any(
        source.get(k)
        for k in (
            "ChoiceRandomization",
            "ChoiceDisplayLogic",
            "DynamicChoices",
            "DynamicAnswers",
            "DynamicChoicesData",
            "DynamicAnswersData",
            "QuestionJS",
        )
    ):
        return None
    if locator == f"q://{qid}/ChoiceGroup/EnteredChoicesTextEntry":
        return entered_rows(compiler, question, items, table, prior_answers, compute)
    if len(items) != 1:
        return None
    item = items[0]
    if source.get("Randomization") and not (
        isinstance(source["Randomization"], dict)
        and item.question_name in compiler.shuffled_questions
        and source["Randomization"].get("Type") == "All"
    ):
        return None
    choices = dict(zip((c.id for c in question.choices), labels(question.choices)))
    if (
        set(choices) != set(table)
        or len(choices) != len(question.choices)
        or any(re.search(r"\$\{|\{[{%#]", value) for value in choices.values())
    ):
        return None
    prefix = f"q://{qid}/ChoiceGroup/"
    conditions = {}
    if locator in (prefix + "SelectedChoices", prefix + "UnselectedChoices"):
        if (
            item.question_type not in ("checkbox", "multiple_choice")
            or list(choices.values()) != item.question_options
        ):
            return None
        operator = (
            "Selected" if locator == prefix + "SelectedChoices" else "NotSelected"
        )
        for key, label in choices.items():
            if compute:
                name = item.question_name
                literal = (
                    json.dumps(label, ensure_ascii=False)
                    .replace("{", r"\u007b")
                    .replace("}", r"\u007d")
                )
                op = "in" if item.question_type == "checkbox" else "=="
                match = f"{name} is defined and {name}.answer is not none and {literal} {op} {name}.answer"
                conditions[key] = match if operator == "Selected" else f"not ({match})"
                continue
            test = dict(
                ChoiceLocator=f"q://{qid}/SelectableChoice/{key}", Operator=operator
            )
            conditions[key] = compiler.answer_test(
                test, (question, items), allow_missing=True
            )
    elif locator.startswith(prefix + "SelectedChoicesForAnswer/"):
        answer = locator[len(prefix + "SelectedChoicesForAnswer/") :]
        options = dict(zip((c.id for c in question.scale), labels(question.scale)))
        if (
            item.question_type not in ("matrix", "checkbox_matrix")
            or source.get("Selector") != "Likert"
            or list(choices.values()) != item.question_items
            or list(options.values()) != item.question_options
            or answer not in options
        ):
            return None
        for key, label in choices.items():
            cell = MatrixCellSelected(
                source=item.question_name, row=label, option=options[answer]
            )
            test = cell.template_test if compute else cell.expression
            conditions[key] = test(multiple=item.question_type == "checkbox_matrix")
    else:
        return None
    if not all(conditions.values()):
        return None
    return {k: {**table[k], "1": label} for k, label in choices.items()}, conditions


def visit_prefix(compiler, node, block):
    """Require an unambiguous source flow ID for each repeat of this block."""
    placements = compiler.block_placements[block.id]
    if placements == 1:
        return ""
    pending = [compiler.source.flow]
    visits = set()
    while pending:
        current = pending.pop()
        pending.extend(current.children)
        if current.block_id != block.id or current.type not in ("block", "standard"):
            continue
        if not isinstance(current.id, str) or not re.fullmatch(
            r"[A-Za-z0-9_]+", current.id
        ):
            return None
        visits.add(current.id)
    if len(visits) != placements or node.id not in visits:
        return None
    return f"{node.id}_"


def _literal_cells(compiler, cells):
    """Use only a single guaranteed earlier value, never a guessed treatment."""
    result = cells.copy()
    for key, value in cells.items():
        field = isinstance(value, str) and re.fullmatch(r"\$\{e://Field/([^/{}]+)\}", value)
        if not field or field[1] not in compiler.fields:
            continue
        _, domain = compiler.fields[field[1]]
        if (
            domain and len(domain) == 1
            and compiler.guaranteed_field_domains.get(field[1]) == domain
            and field[1] not in compiler.recipient_fields
        ):
            literal = next(iter(domain))
            if isinstance(literal, str) and not re.search(r"[<>]|\$\{|\{[{%#]", unescape(literal)):
                result[key] = literal
    return result


def _known_prompt_fields(compiler, raw, *, displayed=False):
    """Permit earlier treatment text only in the visible part of a prompt."""
    for key, text in raw.items():
        if "${e://" not in str(text):
            continue
        if raw.get("QuestionType") == "SBS" and key in ("Choices", "AdditionalQuestions"):
            # The table parser verifies identical copies of all rows and
            # checks each literal field against its guaranteed assignment.
            continue
        if key not in LOOP_PROMPTS or not isinstance(text, str):
            return False
        matches = [m for m in PROMPT_FIELD.finditer(text) if m[1]]
        if len(matches) != text.count("${e://"):
            return False
        for match in matches:
            field = match[1]
            values = compiler.guaranteed_field_domains.get(field)
            if displayed and values and field in compiler.fields:
                if field in compiler.stimulus_fields and field in compiler.positioned_fields:
                    continue
                if (field in compiler.scenario_field_names and compiler.scenario_list
                        and all(field in r and r[field] in values for r in compiler.scenario_list)
                        and all(isinstance(v, str) and not re.search(r"[<>]|\$\{|\{[{%#]", unescape(v))
                                for v in values)):
                    continue
            if (
                field not in compiler.positioned_fields or not values
                or field in compiler.stimulus_fields
                or any(not isinstance(v, str) or re.search(r"[<>]|\$\{|\{[{%#]", unescape(v)) for v in values)
            ):
                return False
    return True


def _visit_prompts(raw, submitted):
    """Give a local text pipe the virtual ID of this visit's submitted input."""
    answers = set()

    def replace_entry(match):
        source, kind, slot = match.groups()
        if source not in submitted:
            return match[0]
        field = submitted[source]
        if (
            kind != "ChoiceTextEntryValue"
            or field.get("QuestionType") != "TE"
            or field.get("Selector") not in ("SL", "ML", "ESTB", "FORM")
            or field.get("DisplayLogic") or field.get("InPageDisplayLogic")
            or (field.get("Selector") == "FORM" and slot not in (field.get("Choices") or {}))
            or (field.get("Selector") != "FORM" and slot is not None)
        ):
            raise ValueError("Unsupported current visit answer")
        # bind_text checks the locator here. The normal page compiler
        # supplies the actual answer name after it builds the input.
        virtual = field["QuestionID"]
        answers.add((virtual, kind, slot))
        return match[0].replace("q://" + source + "/", "q://" + virtual + "/", 1)

    return {
        k: _CELL_ANSWER.sub(replace_entry, v)
        if k in LOOP_PROMPTS and isinstance(v, str) else v
        for k, v in raw.items()
    }, answers


def _matching_tables(source, target, language):
    """Match every static row by ID. Never match on a label alone."""
    if not isinstance(source, dict) or source.keys() != target.keys():
        return False
    if source == target:
        return True
    # Some English copies insert an article before every object name.
    # Require the same edit direction throughout the column, no other
    # differences, and distinct names before permitting this inference.
    if language != "EN" or len(source) < 2:
        return False
    for left, right in ((source, target), (target, source)):
        names = set()
        for key, cells in left.items():
            other = right[key]
            if not isinstance(cells, dict) or not isinstance(other, dict):
                return False
            name = cells.get("1")
            if (not isinstance(name, str) or not name.strip() or name in names
                    or other.get("1") not in ("a " + name, "an " + name)
                    or other != {**cells, "1": other["1"]}):
                break
            names.add(name)
        else:
            return True
    return False


def _copied_loop_test(compiler, block, qid, raw, spec):
    """Recognize a current-row condition copied from a mutually exclusive arm."""
    logic = raw.get("DisplayLogic")
    if not isinstance(logic, dict) or logic.get("inPage") not in (None, False, "false"):
        return
    group = logic.get("0")
    test = group.get("0") if isinstance(group, dict) else None
    if (not isinstance(test, dict) or test.get("LogicType") != "LoopAndMerge"
            or test.get("RightOperand") != "lm://CurrentLoop"
            or not isinstance(test.get("LeftOperand"), str)
            or any(str(k).isdigit() and k != "0" for obj in (logic, group) for k in obj)):
        return
    source_id, _, row = test["LeftOperand"].partition(",")
    if (not source_id or source_id == block.id or row not in spec["Static"] or not compiler.closed_inventory
            or compiler.duplicate_qids or not raw.get("QuestionText")
            or any(compiler.block_placements[k] != 1 for k in (block.id, source_id))):
        return
    source = compiler.blocks.get(source_id)
    if not source:
        return
    options = source.raw.get("Options") or {}
    original = options.get("LoopingOptions")
    if (options.get("Looping") != "Static" or not isinstance(original, dict)
            or original != {**spec, "Static": original.get("Static")}
            or not _matching_tables(original.get("Static"), spec["Static"], compiler.source.language)):
        return

    def signature_of(candidate):
        # An editor may add an explicit visibility default or change the
        # placement of text. Compare the full condition and answer domain.
        if candidate.get("DataVisibility") not in (None, {"Hidden": False, "Private": False}):
            return None
        config = candidate.get("Configuration", {})
        if not isinstance(config, dict) or config.get("TextPosition") not in (None, "inline"):
            return None
        return ({k: v for k, v in candidate.items()
                 if k not in ("QuestionID", "DataExportTag", "DataVisibility", "Configuration")},
                {k: v for k, v in config.items() if k != "TextPosition"})

    signature = signature_of(raw)
    if signature is None:
        return

    def copies(b):
        return [e.question_id for e in b.elements if e.kind == "question"
                and signature_of(compiler.raw.get(e.question_id, {})) == signature]

    witnesses = copies(source)
    if (len(witnesses) != 1 or copies(block) != [qid]
            or any(compiler.question_placements[k] != 1 for k in (witnesses[0], qid))):
        return
    pending = [compiler.source.flow]
    while pending:
        node = pending.pop()
        pending.extend(node.children)
        if (node.type == "randomizer" and node.id and node.randomizer.present == 1
                and node.randomizer.evenly is not None and compiler.plain_draw(node)
                and all(c.type in ("block", "standard") and c.id and not c.children for c in node.children)
                and len({c.id for c in node.children}) == len(node.children)
                and {source_id, block.id} <= {c.block_id for c in node.children}):
            return dict(source_id=qid, witness_id=witnesses[0], referenced_block=source_id,
                        row_id=row, draw_id=node.id, article_change=original["Static"] != spec["Static"])


def prepare_rows(compiler, block, prior_answers, prefix, displayed=None, retry=None):
    options = block.raw.get("Options") or {}
    spec = options.get("LoopingOptions")
    if (
        options.get("Looping") not in ("Static", "Question")
        or not isinstance(spec, dict)
        or options.get("BlockRandomization")
        or compiler.scripted
    ):
        return None
    row_draw = layout = None
    if not uses_source_order(block):
        try:
            resolved, row_draw = question_layout(block, compiler.raw)
        except ValueError:
            return None
        if not (
            row_draw
            and row_draw.single_page
            and not row_draw.balanced
            and row_draw.count == len(row_draw.qids)
            and options.get("RandomizeQuestions") in ("Advanced", "RandomWithXPerPage")
            and all(e.kind == "question" for e in block.elements)
            and len(resolved.elements) == len(block.elements)
            and {e.question_id for e in resolved.elements} == {e.question_id for e in block.elements}
        ):
            return None
        # The same validated full-page draw runs on each visit. Basic mode
        # can retain stale Advanced IDs. Only current questions participate.
        mode = options["RandomizeQuestions"]
        layout = options["Randomization"]["Advanced"]
        if mode == "RandomWithXPerPage":
            layout = compact_question_layout(block, mode, layout)
        if not all(isinstance(position_list(layout.get(k)), list) for k in ("FixedOrder", "RandomizeAll")):
            return None
        block = resolved
    driven = options["Looping"] == "Question"
    allowed = {"Static", "Randomization", "TotalRandSubset"}
    if driven:
        allowed.update({"Locator", "QID", "ChoiceGroupLocator"})
    if spec.keys() - allowed:
        return None
    policy = spec.get("Randomization", "None")
    table = spec.get("Static")
    if (
        not isinstance(table, dict)
        or not table
        or policy not in ("None", "All", "Subset")
    ):
        return None
    size = spec.get("TotalRandSubset")
    if policy == "Subset":
        if not re.fullmatch(r"[1-9][0-9]*", str(size)) or int(size) > len(table):
            return None
    elif size not in (None, ""):
        return None
    if any(not isinstance(row, dict) for row in table.values()):
        return None
    conditions = {}
    if driven and displayed:
        gate = displayed["question"]
        conditions = {
            cid: "{{ " + gate + ".answer if " + gate + " else None }} == " + repr(cid)
            for cid in table
        }
        table = {cid: {**cells, "1": displayed["alternatives"][cid]} for cid, cells in table.items()}
    elif driven:
        # Empty placeholder columns carry no row data. Field 1 comes from
        # the source choices, even if the editor left stale x1...xN slots.
        if (
            all(
                isinstance(k, str)
                and re.fullmatch(r"x[1-9][0-9]*", k)
                and all(v == "" for v in row.values())
                for k, row in table.items()
            )
            and isinstance(spec.get("QID"), str)
            and spec["QID"] in compiler.earlier_answers
        ):
            driver = compiler.earlier_answers[spec["QID"]][0]
            table = {c.id: {} for c in driver.choices}
        if not table or (policy == "Subset" and int(size) > len(table)):
            return None
        bound = answer_rows(
            compiler, spec, table, prior_answers, compute=policy == "Subset"
        )
        if not bound:
            return None
        table, conditions = bound
    if any(
        not isinstance(k, str)
        or not re.fullmatch(r"[1-9][0-9]*|[A-Za-z][A-Za-z0-9_]*", k)
        for k in table
    ):
        return None
    qids = [e.question_id for e in block.elements if e.kind == "question"]
    if (
        not qids
        or len(set(qids)) != len(qids)
        or any(
            e.kind not in ("question", "page_break") or e.raw.get("SkipLogic")
            for e in block.elements
        )
    ):
        return None
    ranges = {}
    if not driven and policy != "Subset" and not retry:
        for qid in qids:
            limits = any_visit_range(compiler.raw.get(qid, {}), block.id)
            if limits:
                ranges[qid] = limits
    for qid in qids:
        external = compiler.loop_references[qid].difference(qids)
        if qid in ranges:
            external.discard(("validation", qid))
        if retry:
            if qid == retry["gate"]:
                external.discard(("block", block.id))
            if qid in retry["entries"]:
                # Inactive custom validation can retain a self-reference
                # when the active validator is ValidNumber.
                external.discard(("validation", qid))
        if external or compiler.question_placements[qid] != compiler.block_placements[block.id]:
            return None
    pages = {}
    page = 0
    for element in block.elements:
        if element.kind == "page_break":
            page += 1
        else:
            pages[element.question_id] = page
    recovered = []
    payloads = {}
    players = set()
    for qid in qids:
        raw = compiler.raw.get(qid, {})
        if displayed and raw.get("InPageDisplayLogic"):
            # A copied editor description can quote the entire prompt,
            # including fields. Only the actual operands control the row.
            logic = deepcopy(raw["InPageDisplayLogic"])

            def strip_caption(test):
                test.pop("Description", None)
                return "True"

            if not isinstance(logic, dict) or not boolean_expression(dict(logic, inPage=False), strip_caption):
                return None
            raw = dict(raw, InPageDisplayLogic=logic)
        # The parser reads QuestionText. Some copies retain an older
        # editor draft referencing columns that no longer exist. Only omit
        # that draft from the virtual copy when the current prompt and
        # description agree on a live field or the same static text. Keep the source untouched.
        prompt = raw.get("QuestionText")
        draft = raw.get("QuestionText_Unsafe")
        description = raw.get("QuestionDescription")
        if (
            isinstance(prompt, str)
            and isinstance(draft, str)
            and isinstance(description, str)
            and not raw.get("QuestionText_Safe")
            and not re.search(r"<(?:audio|video|iframe|script|img)\b", draft, re.I)
            and (
                (
                    set(_FIELD.findall(prompt)).intersection(_FIELD.findall(description))
                    and any(
                        all(key not in cells for cells in table.values())
                        for key in _FIELD.findall(draft)
                    )
                )
                or (
                    "${q://" in draft and "${" not in prompt
                    and display(prompt) and display(prompt) == display(description)
                    and not re.search(r"[<>]|\$\{", _CELL_ANSWER.sub("", _PASSIVE.sub("", unescape(draft))))
                )
            )
        ):
            raw = {k: v for k, v in raw.items() if k != "QuestionText_Unsafe"}
        # Exports can retain translations for disabled languages. Only omit
        # them from the expanded copy when the source offers the base locale alone.
        overlays = raw.get("Language")
        available = compiler.source.options.raw.get("AvailableLanguages")
        language = compiler.source.language
        if (
            isinstance(overlays, dict)
            and isinstance(language, str)
            and language
            and isinstance(available, dict)
            and set(available) == {language}
            and all(
                isinstance(code, str) and code.casefold() != language.casefold()
                for code in overlays
            )
        ):
            raw = {k: v for k, v in raw.items() if k != "Language"}
        # Only expand a single typed player in a static display. Retain
        # the original editor copy for review, outside the virtual row.
        player = isinstance(prompt, str) and re.search(r"<(?:audio|video)\b", prompt, re.I)
        if player:
            if (driven or retry or compiler.scripted or raw.get("QuestionText_Safe")
                    or (raw.get("QuestionType"), raw.get("Selector")) != ("DB", "TB")
                    or raw.get("Choices") or raw.get("Answers") or not _FIELD.search(prompt)
                    or (draft and (not isinstance(draft, str)
                                   or re.search(r"<(?:script|iframe|object|embed)\b|\son[a-z]+\s*=", draft, re.I)))):
                return None
            raw = {k: v for k, v in raw.items() if k != "QuestionText_Unsafe"}
            players.add(qid)
        # Keep native integer draws outside the shuffled blocks. Only
        # allow the complete expression in visible descriptive text.
        inspected = raw
        if "${rand:" in str(raw):
            if (driven or policy == "Subset" or retry
                    or (raw.get("QuestionType"), raw.get("Selector")) != ("DB", "TB")
                    or not isinstance(prompt, str) or not prompt_integers(prompt)
                    or re.search(r"<[^>]*\$\{rand:|\$\{(?!rand:)", prompt)
                    or len(prompt_integers(display(prompt))) != len(prompt_integers(prompt))):
                return None
            inspected = dict(raw, QuestionText="")
        if (
            raw.get("QuestionType")
            not in ("TE", "MC", "DB", "Timing", "Matrix", "Slider", "SBS")
            or re.search(
                r"\$\{(?!q://|e://Field/|lm://(?:Field/|CurrentLoopNumber\}|TotalLoops\}))",
                str(inspected),
            )
            or not _known_prompt_fields(compiler, raw, displayed=bool(displayed))
            or not raw.get("DataExportTag")
            or not isinstance(raw["DataExportTag"], str)
            or any(
                raw.get(k)
                for k in (
                    "SkipLogic",
                    "ChoiceDisplayLogic",
                    "QuestionJS",
                    "Language",
                )
            )
            or re.search(r"<(?:audio|video|iframe|script)\b",
                         str(dict(raw, QuestionText="") if player else raw), re.I)
            or any(
                re.search(r"<img\b", str(v), re.I)
                for k, v in raw.items()
                if k not in _TEXT_KEYS - {"Display"} and k != "Choices"
            )
        ):
            return None
        # The number of eligible rows is response dependent. A static
        # ordinal or the unfiltered draw would misstate it.
        if (
            driven
            and policy != "Subset"
            and re.search(r"\$\{lm://(?:CurrentLoopNumber|TotalLoops)\}", str(raw))
        ):
            return None
        if not driven and (repair := _copied_loop_test(compiler, block, qid, raw, spec)):
            logic = deepcopy(raw["DisplayLogic"])
            logic["0"]["0"]["LeftOperand"] = block.id + "," + repair["row_id"]
            raw = dict(raw, DisplayLogic=logic)
            recovered.append(repair)
        payloads[qid] = raw
    # Preserve the original QID, export tag and row in the crosswalk. Only
    # native questions and current-row references need the visit prefix.
    rows = {}
    try:
        # Numeric row IDs follow Qualtrics numeric order. Named rows keep
        # their authored order (M1, M2, ..., M10), without renumbering.
        row_ids = list(table)
        if not driven and all(key.isdecimal() for key in row_ids):
            row_ids.sort(key=int)
        for row_id in row_ids:
            cells = _literal_cells(compiler, table[row_id])
            row_key = prefix + row_id
            row = {}
            prior = {}
            for qid, raw in payloads.items():
                virtual = f"{qid}_loop_{row_key}"
                if virtual in compiler.questions:
                    return None
                tag = f"{row_key}_{raw['DataExportTag']}"
                if retry:
                    raw = retry_question(raw, qid, retry, row_key)
                for key in (() if retry else ("DisplayLogic", "InPageDisplayLogic")):
                    logic = raw.get(key)
                    if not logic:
                        continue
                    if not isinstance(logic, dict):
                        return None
                    live = logic.get("inPage") in (True, "true", "True")
                    if (key == "InPageDisplayLogic" and not live) or (live and row_draw):
                        return None
                    raw = {
                        **raw,
                        key: bind_display(
                            logic,
                            prior,
                            row_key,
                            block_id=block.id,
                            row_id=row_id,
                            table=table,
                            fixed=policy == "None" and not row_draw,
                            single=len(row_ids) == 1,
                            compiler=compiler,
                            reactive=live,
                        ),
                    }
                source = selected_choice_source(raw)
                if source:
                    if source not in row or row_draw:
                        return None
                    raw = {**raw, "DynamicChoices": {
                        **raw["DynamicChoices"],
                        "Locator": f"q://{row[source]['QuestionID']}/ChoiceGroup/SelectedChoices",
                    }}
                submitted = None
                if pages[qid] and not row_draw and "${q://" in str(raw):
                    submitted = {k: v for k, v in row.items() if pages[k] < pages[qid]}
                if displayed and displayed.get("label_fields") and "${e://" in cells["1"]:
                    # Field 1 is the checked, dynamic driver label. Substitute
                    # it only in prompt text and let the normal field compiler
                    # bind the original source field at this exact visit.
                    for key in LOOP_PROMPTS:
                        text = raw.get(key)
                        if isinstance(text, str) and "${lm://" in text:
                            if re.search(r"<[^>]*\$\{lm://", text):
                                return None
                            text = _FIELD.sub(lambda m: cells["1"] if m[1] == "1" else m[0], text)
                            raw = {**raw, key: text}
                if qid in players:
                    raw = dict(raw, QuestionText=_loop_player(raw["QuestionText"], cells))
                payload = bind_row(
                    qid,
                    raw,
                    cells,
                    prior_answers,
                    compiler.loop_references[qid]
                    or qid in compiler.loop_specific_sources,
                    submitted=submitted,
                )
                if re.search(r"<img\b", str(raw.get("Choices")), re.I):
                    choices = payload.get("Choices")
                    if (
                        raw.get("QuestionType") != "MC"
                        or raw.get("Selector")
                        not in ("SAVR", "SACOL", "SAHR", "MAVR", "MACOL", "MAHR")
                        or not isinstance(choices, dict)
                        or compiler.loop_references[qid]
                        or qid in compiler.loop_specific_sources
                    ):
                        return None
                    keys = set()
                    for choice in choices.values():
                        if not isinstance(choice, dict) or set(choice) != {"Display"}:
                            return None
                        label = choice.get("Display")
                        match = (
                            _IMAGE.fullmatch(label) if isinstance(label, str) else None
                        )
                        if not match or not has_graphic(compiler.graphics, label):
                            return None
                        keys.add(graphic_reference(compiler.graphics, match)[0])
                    if len(keys) != len(choices):
                        return None
                prompt = payload.get("QuestionText") or ""
                if re.search(r"<img\b", prompt, re.I) and (
                    raw.get("QuestionType")
                    not in ("MC", "Matrix", "DB", "TE", "Slider")
                    or not has_graphic(compiler.graphics, prompt)
                ):
                    return None
                if (
                    raw.get("QuestionType") == "MC"
                    and (displayed or not raw.get("InPageDisplayLogic"))
                    and not raw.get("Randomization")
                    and isinstance(raw.get("Choices"), dict)
                ):
                    prior[qid] = raw["Choices"]

                if raw.get("QuestionType") == "SBS":
                    columns = payload.get("AdditionalQuestions")
                    if not isinstance(columns, dict) or not columns or any(
                        not isinstance(v, dict) or v.get("QuestionID") != f"{qid}#{k}"
                        for k, v in columns.items()
                    ):
                        return None
                    payload["AdditionalQuestions"] = {
                        key: dict(col, QuestionID=f"{virtual}#{key}")
                        for key, col in columns.items()
                    }
                row[qid] = {
                    **payload,
                    "QuestionID": virtual,
                    "DataExportTag": "loop_" + tag,
                }
            rows[row_id] = row
    except ValueError:
        return None
    return policy, rows, conditions, layout, recovered, ranges


def select_eligible_rows(compiler, node, order, names, conditions, count, guard):
    """Restrict one native uniform permutation, then take its first k matches.

    The saved order is independent of the answer. Filtering it gives a uniform
    draw without replacement for every eligible set, including the empty set.
    A single computed response records the actual source IDs for every page.
    """
    name = make_name("qsf_loop_selection", node.id, compiler.names)
    entries = []
    for key, block in names.items():
        position = f"run.block_positions[{order!r}][{block!r}]" if order else "1"
        entries.append(f"[{position}, {key!r}] if ({conditions[key]}) else none")
    template = (
        "{{ (["
        + ", ".join(entries)
        + "] | select | sort | map(attribute=1) | list)[:"
        + str(count)
        + "] | tojson }}"
    )
    start = len(compiler.items)
    compiler.items.append(
        QuestionCompute(question_name=name, question_text=template, result_type="json")
    )
    compiler.field_windows.append((start, start))
    if guard:
        compiler.rules.append((name, guard))
    return name


def compile_loop(compiler, node, block, guard, uncertain, arm_guard):
    if uncertain:
        return False
    prefix = visit_prefix(compiler, node, block)
    if prefix is None:
        return False
    settings = block.raw["Options"]
    spec = settings["LoopingOptions"]
    displayed = (displayed_draw(compiler, node, spec)
                 if settings.get("Looping") == "Question" and isinstance(spec, dict) else None)
    retry = retry_plan(compiler, block)
    if retry:
        block = retry_pages(block)
    prepared = prepare_rows(compiler, block, compiler.prior_answer_pipes(node), prefix, displayed, retry)
    if prepared is None:
        return False
    policy, rows, conditions, row_layout, recovered, ranges = prepared
    parser = QSFParser({})
    options = {
        k: v
        for k, v in block.raw["Options"].items()
        if k not in ("Looping", "LoopingOptions", "RandomizeQuestions", "Randomization")
    }
    plan = dict(
        kind="loop_rows", block_id=block.id, flow_id=node.id, policy=policy, rows={}
    )
    if retry:
        plan["retry"] = retry
        if retry.get("referenced_block"):
            compiler.report(
                retry["gate"], "LoopReference",
                f"Inferred local retry exit {retry['success']} from both locators and the "
                f"caption despite table ID {retry['referenced_block']}. Verify before launch.",
            )
    if displayed:
        plan["displayed_choice"] = {
            "source_id": displayed["source_id"], "target": displayed["target"],
            "draw": displayed["question"], "label_fields": displayed.get("label_fields", {}),
        }
    for element in block.elements:
        source = compiler.raw.get(element.question_id, {})
        prompt = source.get("QuestionText")
        if (isinstance(prompt, str) and re.search(r"<(?:audio|video)\b", prompt, re.I)
                and source.get("QuestionText_Unsafe") not in (None, prompt)):
            compiler.report(
                element.question_id, "VideoEditorDraft",
                "The loop uses the active media source. Check the different saved editor draft.",
                category="question_content",
            )
    if recovered:
        plan["recovered_loop_tests"] = recovered
        for repair in recovered:
            compiler.report(
                repair["source_id"], "LoopReference",
                f"Inferred current row {repair['row_id']} in {block.id} from matching question "
                f"{repair['witness_id']} in alternative {repair['referenced_block']}. Verify before launch.",
            )
    if guard:
        plan["guarded"] = True
    if conditions:
        plan["eligibility"] = conditions
    blocks = {}
    first = len(compiler.occurrences)
    shuffled = policy in ("All", "Subset") and len(rows) > 1
    order = make_name("qsf_loop_order", node.id, compiler.names) if shuffled else None
    count = (
        int(block.raw["Options"]["LoopingOptions"]["TotalRandSubset"])
        if policy == "Subset"
        else len(rows)
    )
    names_by_id = {
        key: make_name(f"qsf_loop_row_{key}", node.id, compiler.names) for key in rows
    }
    selection = None
    # EDSL cannot read a sampled-out question as a rule dependency.
    # Keep every candidate in the permutation and skip unselected rows
    # so a later branch can observe the absence of a response.
    addressed = any(
        e.question_id in compiler.loop_specific_sources for e in block.elements
    )
    if (conditions or addressed) and policy == "Subset":
        selection = select_eligible_rows(
            compiler,
            node,
            order,
            names_by_id,
            conditions or {key: "true" for key in rows},
            count,
            guard,
        )
        plan.update(selection_question=selection, sample_size=count)
    if ranges:
        plan["first_visit_ranges"] = ranges
    visits = {}
    draw_elements = []
    for index, (row_id, payloads) in enumerate(rows.items(), 1):
        row_name = names_by_id[row_id]
        ordinal = (
            "{{ run.block_positions[" + repr(order) + "][" + repr(row_name) + "] }}"
            if order
            else str(index)
        )
        total = str(count)
        if selection:
            ordinal = "{{ " + selection + ".answer.index(" + repr(row_id) + ") + 1 }}"
            total = "{{ " + selection + ".answer | length }}"
        elements = []
        for e in block.elements:
            if e.kind != "question":
                elements.append(e)
                continue
            raw = payloads[e.question_id]
            virtual = raw["QuestionID"]
            compiler.loop_positions[virtual] = (ordinal, total)
            if e.question_id in ranges:
                enabled = ("{{ run.block_positions[" + repr(order) + "][" + repr(row_name) + "] == 1 }}"
                           if order else str(index == 1))
                compiler.loop_text_ranges[virtual] = dict(ranges[e.question_id], enabled=enabled)
            compiler.questions[virtual] = parser._normalize_question(virtual, raw)
            compiler.raw[virtual] = raw
            compiler.question_placements[virtual] = 1
            compiler.loop_aliases[virtual] = (
                e.question_id,
                row_id,
                f"{row_id}_{compiler.raw[e.question_id]['DataExportTag']}",
            )
            elements.append(
                replace(e, question_id=virtual, raw={**e.raw, "QuestionID": virtual})
            )
            if "${rand:" in str(raw.get("QuestionText")):
                draw_elements.append(elements[-1])
        visits[row_id] = elements
    if draw_elements:
        # Allocate the draws before the first visit, keeping the shuffled
        # blocks contiguous. Refresh and final field writes reuse these values.
        compiler.loop_draws.update(compiler.prompt_draws(node, replace(block, elements=draw_elements)))
    for row_id, payloads in rows.items():
        row_name = names_by_id[row_id]
        elements = visits[row_id]
        row_options = dict(options)
        if row_layout:
            # Remap positions independently of the outer loop order.
            layout = dict(row_layout)
            for key in ("RandomizeAll", "FixedOrder"):
                layout[key] = [
                    payloads[q]["QuestionID"] if q in payloads else q
                    for q in position_list(layout[key])
                ]
            row_options.update(
                RandomizeQuestions="Advanced",
                Randomization={**block.raw["Options"]["Randomization"], "Advanced": layout},
            )
        row_block = replace(
            block, elements=elements, raw={**block.raw, "Options": row_options}
        )
        start = len(compiler.items)
        skip = guard
        if selection:
            test = "{{ " + selection + ".answer if " + selection + " else [] }}"
            skip = exclude_when(guard, f"{row_id!r} not in {test}")
        elif conditions:
            skip = exclude_when(guard, f"not ({conditions[row_id]})")
        previous = len(compiler.question_plans)
        compiler.block(node, skip, uncertain, arm_guard, row_block=row_block)
        _, _, _, answers, unresolved, _ = compiler.occurrences[-1]
        if (not guard and not retry and not conditions and policy != "Subset"
                and compiler.block_placements[block.id] == 1 and block.id in compiler.ordered_blocks
                and not unresolved and any(child is node for child in compiler.execution_flow.children)):
            remember_visit(compiler, block, row_id, payloads, answers)
        for virtual, answer in answers.items():
            source = compiler.loop_aliases[virtual][0]
            if (
                source in compiler.loop_specific_sources
                and virtual not in unresolved
                and len(answer[1]) == 1
            ):
                compiler.loop_answers[block.id, row_id, source] = answer
        for draw in compiler.question_plans[previous:]:
            draw["loop_row"] = row_id
        names = [item.question_name for item in compiler.items[start:]]
        blocks[row_name] = names
        plan["rows"][row_id] = {"block": row_name, "questions": names}
    if order:
        plan["order"] = order
        compiler.order_occurrences[order] = compiler.occurrences[first:]
        compiler.order_plans.append(
            dict(
                kind="block_order",
                flow_id=node.id,
                source_id=node.id,
                name=order,
                blocks=blocks,
                **(
                    {"sample_size": count}
                    if policy == "Subset" and not selection
                    else {}
                ),
            )
        )
    compiler.assignments.append(plan)
    return True
