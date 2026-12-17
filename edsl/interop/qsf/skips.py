"""Translate post-answer rules attached to a QSF block element."""

import json
import re
from collections import defaultdict
from itertools import groupby
from operator import itemgetter

from ...surveys.in_page_conditions import MatrixCellSelected, checkbox_write_in_test
from ...surveys.base import EndOfSurvey
from .choices import choice_definitions, flagged
from .logic import absent_selection, boolean_expression
from .questions import labels
from .randomization import uses_source_order
from .slider_differences import feedback_text, slider_difference
from .treatment import numeric_field_predicate


def skip_statements(element):
    raw = element.raw.get("SkipLogic") or []
    if isinstance(raw, dict):
        return [raw] if "Condition" in raw else list(raw.values())
    return raw if isinstance(raw, list) else [raw]


def display_sections(block):
    """Identify runs of questions with no jump landing inside the run.

    Within a run, reaching a later question implies the respondent passed
    the visibility check on every earlier question. A jump to the start
    of a run is fine. A jump into the middle starts a new run there.
    """
    ids = [e.question_id for e in block.elements if e.kind == "question"]
    positions = {key: i for i, key in enumerate(ids)}
    if not all(ids) or len(ids) != len(positions):
        return {}
    starts = set()
    for element in block.elements:
        for rule in skip_statements(element):
            dest = rule.get("SkipToDestination") if isinstance(rule, dict) else None
            if dest in ("ENDOFBLOCK", "ENDOFSURVEY"):
                continue
            if (not isinstance(dest, str) or dest not in positions
                    or element.question_id not in positions
                    or positions[dest] <= positions[element.question_id]):
                return {}
            starts.add(dest)
    sections = {}
    current = 0
    for key in ids:
        current += key in starts
        sections[key] = current
    return sections


def _explicit_and_skip_pages(block, raw_questions):
    """Yield each element with its Qualtrics page number, including implicit skip breaks."""
    page = 1
    after_skip = False
    options = block.raw.get("Options") or {}
    default_order = options.get("RandomizeQuestions") in (None, False, "false", "None")
    for element in block.elements:
        if element.kind == "page_break":
            page += 1
            after_skip = False
            continue
        if after_skip:
            page += 1
        yield page, element
        # Timing cutoffs act on page submission. Only a respondent question
        # with post-answer skip logic introduces this implicit page break.
        raw = raw_questions.get(element.question_id, {})
        after_skip = bool(
            default_order
            and element.kind == "question"
            and raw.get("QuestionType") not in (None, "Timing")
            and skip_statements(element)
        )


def timed_followup_coverage(previous, following, raw_questions) -> bool | None:
    """Return whether a timed follow-up is guaranteed, or None for an unknown layout.

    One prompt per choice or a clock at the end of each stage establishes
    the boundary. A second visit requires a matching selection.
    """
    if not previous or not following:
        return None
    timed = raw_questions.get(following[-1].question_id, {}).get("QuestionType") == "Timing"
    prompts = following[:-1] if timed else following
    if len(prompts) < 2:
        return None
    choice = previous[-1]
    timed_decision = raw_questions.get(choice.question_id, {}).get("QuestionType") == "Timing"
    if timed_decision:
        if len(previous) < 2:
            return None
        choice = previous[-2]
    source = raw_questions.get(choice.question_id, {})
    options = source.get("Choices")
    validation = source.get("Validation", {})
    settings = validation.get("Settings", {}) if isinstance(validation, dict) else None
    if (
        source.get("QuestionType") != "MC"
        or source.get("Selector") not in ("SAVR", "SAHR", "SACOL", "DL", "SB")
        or not isinstance(settings, dict)
        or settings.get("ForceResponse") not in (None, "OFF", "ON", "RequestResponse")
        or settings.get("ForceResponseType") not in (None, "OFF", "ON", "RequestResponse")
        or not isinstance(options, dict)
        or not options
        or any(
            source.get(k)
            for k in (
                "DisplayLogic",
                "InPageDisplayLogic",
                "ChoiceDisplayLogic",
                "DynamicChoices",
            )
        )
    ):
        return None
    for element in [*previous, *following]:
        raw = raw_questions.get(element.question_id, {})
        if (
            element.kind != "question"
            or skip_statements(element)
            or raw.get("QuestionJS")
            or raw.get("SkipLogic")
        ):
            return None

    inactive = object()
    removed = set()

    def selected(test):
        if (
            test.get("LogicType") == "Question"
            and test.get("QuestionID") == choice.question_id
            and test.get("Operator") == "Selected"
        ):
            if missing := absent_selection(test, raw_questions):
                if missing in removed:
                    return None
                removed.add(missing)
                return inactive
            return test.get("ChoiceLocator")
        return None

    # A removed alternative still has a follow-up in some exports. Keep
    # that guarded item in the group, but only live choices need coverage.
    remaining = {f"q://{choice.question_id}/SelectableChoice/{key}" for key in options}
    for element in prompts:
        raw = raw_questions.get(element.question_id, {})
        if raw.get("QuestionType") in (None, "Meta", "Timing") or raw.get(
            "InPageDisplayLogic"
        ):
            return None
        locator = boolean_expression(
            raw.get("DisplayLogic"), selected, combine=lambda *args: None
        )
        if locator is inactive:
            continue
        if not isinstance(locator, str) or locator not in remaining:
            return None
        remaining.remove(locator)
    if remaining:
        # Two trailing clocks and distinct submitted selection guards
        # establish the split even when some choices have no follow-up.
        # Those answers skip the entire second visit, including its clock.
        if timed_decision and timed and len(remaining) < len(options):
            return False
        return None
    return settings.get("ForceResponse") == "ON" and settings.get(
        "ForceResponseType"
    ) in (None, "ON")


def source_pages(block, raw_questions):
    """Yield source page, elements and whether a required choice covers its prompts."""
    numbered = _explicit_and_skip_pages(block, raw_questions)
    previous = []
    previous_number = 0
    offset = 0
    ordered = uses_source_order(block)
    for number, pairs in groupby(numbered, key=itemgetter(0)):
        page = [element for _, element in pairs]
        number += offset
        covered = False
        if ordered:
            # An ordinary display rule reads a submitted choice. The timer
            # can belong to the decision, its follow-ups, or both stages.
            timed_tail = raw_questions.get(page[-1].question_id, {}).get("QuestionType") == "Timing"
            start = len(page) - int(timed_tail)
            while start and raw_questions.get(page[start - 1].question_id, {}).get(
                "DisplayLogic"
            ):
                start -= 1
            timed_decision = (
                1 < start < len(page)
                and raw_questions.get(page[start - 1].question_id, {}).get("QuestionType") == "Timing"
            )
            if (timed_tail and (start or previous_number == number - 1)) or timed_decision:
                coverage = timed_followup_coverage(
                    page[:start] if start else previous, page[start:], raw_questions
                )
                if coverage is not None:
                    if start:
                        yield number, page[:start], False
                        page = page[start:]
                        offset += 1
                        number += 1
                    covered = coverage
        yield number, page, covered
        previous, previous_number = page, number


def automatic_page_size(options):
    """Return zero for unbounded pages and None for malformed limits."""
    value = options.get("QuestionsPerPage")
    if value in (None, ""):
        return 0
    size = str(value)
    return int(size) if size.isascii() and size.isdigit() and len(size) <= 10 else None


def paginated_pages(block, raw_questions, questions_per_page=0):
    """Use the same source boundaries for prompts, browser captures and timers."""
    extra_pages = 0
    for number, page, covered in source_pages(block, raw_questions):
        size = questions_per_page or len(page)
        for start in range(0, len(page), size):
            # A coverage proof for the entire page need not hold for a slice.
            yield number + extra_pages, page[start:start + size], covered and size >= len(page)
            if start + size < len(page):
                extra_pages += 1


def source_page_elements(block, raw_questions, questions_per_page=0):
    """Split at source question boundaries before one question expands to native fields."""
    for number, page, _ in paginated_pages(block, raw_questions, questions_per_page):
        for element in page:
            yield number, element


def _write_in(question, item, raw):
    """Check that every source write-in has a distinct native label."""
    options = item.question_options
    definitions = choice_definitions(raw or {})
    entries = [
        label
        for choice, label in zip(question.choices, options, strict=True)
        if flagged(definitions.get(choice.id, {}).get("TextEntry"))
    ]
    other = item.other_option_text
    named = getattr(item, "write_in_options", None)
    if named:
        if set(entries) != set(named):
            raise ValueError("write-in labels differ from authored choices")
        return other
    if entries != [other] or any(
        "{{" in label
        or (label != other and re.match(re.escape(other) + r"\s*:", label, re.I))
        for label in options
    ):
        raise ValueError("ambiguous write-in choice identity")
    return other


def _write_in_label(question, item, locator):
    labels = getattr(item, "write_in_options", None) or {item.other_option_text}
    label = next((
        text for choice, text in zip(question.choices, item.question_options, strict=True)
        if locator == f"q://{question.id}/ChoiceTextEntryValue/{choice.id}"
    ), None)
    if label not in labels:
        raise ValueError("unsupported write-in locator")
    return label


def write_in_comparison(test, question, item, raw):
    """Compare typed text on a previously served single-choice question."""
    if item.question_type != "multiple_choice_with_other":
        return None
    op, value = test.get("Operator"), test.get("RightOperand")
    if (
        op not in ("EqualTo", "NotEqualTo", "Contains", "DoesNotContain")
        or not isinstance(value, str) or not value.strip()
        or any(marker in value for marker in ("${", "{{", "{%", "{#"))
    ):
        return None
    try:
        _write_in(question, item, raw)
        label = _write_in_label(question, item, test["ChoiceLocator"])
    except ValueError:
        return None

    # Operate on the parsed string. Respondent input never becomes rule syntax.
    name = item.question_name
    answer = f"({{{{ {name}.answer if {name} and {name}.answer else 'None' }}}} or '')"
    if getattr(item, "write_in_options", None):
        length = len(label) + 2
        prefix = _literal(label + ": ")
        selected = f"{answer}[:{length}] == {prefix}"
        text = f"{answer}[{length}:]"
    else:
        suffix = f"{answer}[{len(label)}:].strip()"
        selected = (
            f"{answer}[:{len(label)}].lower() == {_literal(label.lower())} "
            f"and {suffix}[:1] == ':'"
        )
        text = f"{suffix}[1:].strip()"
    if test.get("IgnoreCase"):
        text += ".lower()"
        value = value.lower()
    symbol = "==" if op in ("EqualTo", "NotEqualTo") else "in"
    match = f"({selected} and {_literal(value)} {symbol} {text})"
    # An unselected or bare option has empty text and cannot match a
    # nonempty literal. Negate the whole test for negative comparisons.
    return f"not {match}" if op in ("NotEqualTo", "DoesNotContain") else match


def _literal(value):
    return repr(value).replace("{", r"\x7b").replace("}", r"\x7d")


def _write_in_test(question, item, locator, condition, rule):
    """Test the text part of one validated write-in.

    Ordinary choices, an omitted answer and the bare Other label all
    have empty text.
    """
    label = _write_in_label(question, item, locator)
    if (
        (item.question_type != "multiple_choice_with_other"
         and not getattr(item, "write_in_options", None)
         and not getattr(item, "inline_other", None))
        or rule.get("RightOperand") not in (None, "")
    ):
        raise ValueError("unsupported write-in locator")
    name = item.question_name
    if item.question_type == "checkbox_with_other":
        filled = checkbox_write_in_test(name, label, include_bare=False, allow_missing=True)
        return (f"not ({filled})" if condition == "Empty" else filled), None
    literal = _literal(label.lower())
    # Rule rendering quotes strings as Python literals. Inspect the decoded
    # value so quotes and template characters in the typed text stay data.
    answer = f"({{{{ {name}.answer if {name} and {name}.answer else 'None' }}}} or '')"
    if getattr(item, "write_in_options", None):
        prefix = _literal(label + ": ")
        n = len(label) + 2
        filled = f"({answer}[:{n}] == {prefix} and {answer}[{n}:].strip() != '')"
        return (f"not {filled}" if condition == "Empty" else filled), None
    suffix = f"{answer}[{len(label)}:].strip()"
    filled = (
        f"({answer}[:{len(label)}].lower() == {literal} and "
        f"{suffix}[:1] == ':' and {suffix}[1:].strip() != '')"
    )
    return (f"not {filled}" if condition == "Empty" else filled), None


def _selection_count(rule, item, allow_missing):
    symbols = {
        "LessThan": "<",
        "LessThanOrEqual": "<=",
        "GreaterThan": ">",
        "GreaterThanOrEqual": ">=",
        "EqualTo": "==",
        "NotEqualTo": "!=",
    }
    value = rule.get("RightOperand")
    op = symbols.get(rule.get("Condition"))
    if (
        item.question_type not in ("checkbox", "checkbox_with_other")
        or not op
        or not isinstance(value, str)
        or not re.fullmatch(r"0|[1-9][0-9]*", value)
    ):
        raise ValueError("unsupported selection count comparison")
    name = item.question_name
    count = f"({name}.answer or []) | length"
    if allow_missing:
        count = f"({count} if {name} else 0)"
    return "'{{ " + f"{count} {op} {value}" + " }}' == 'True'"


def entry_presence(name, condition):
    """A missing text entry has the same presence as an empty string."""
    answer = f"{{{{ {name}.answer if {name} and {name}.answer else 'None' }}}}"
    return answer + (" in [None, '']" if condition == "Empty" else " not in [None, '']")


def ordered_text_comparison(name, op, value):
    # Only for ordered comparisons. Equality on a free-text field must
    # preserve leading zeros. Render a boolean, never the input as code.
    if not isinstance(value, str) or not re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value):
        return None
    symbol = {"LessThan": "<", "LessThanOrEqual": "<=",
              "GreaterThan": ">", "GreaterThanOrEqual": ">="}[op]
    # The rule renderer supplies repr(text), including its outer quotes.
    text = f"{name}.answer[1:-1].strip()"
    digits = f'{text}.removeprefix("-").replace(".", "", 1)'
    return (
        "'{{ " + name + " is defined and " + name + ".answer is string and "
        + digits + ".isascii() and " + digits + ".isdigit() and ("
        + text + " | float) " + symbol + " " + value + " }}' == 'True'"
    )


def entry_comparison(item, test, *, numeric_text=False):
    """Use the same typed comparison for branches, displays and forward jumps."""
    op, value = test.get("Operator"), test.get("RightOperand")
    name = item.question_name
    if item.question_type == "numerical":
        # Some exports localize numeric jump values. A group of three
        # digits could instead be a thousands separator. Leave it for review.
        if isinstance(value, str) and re.fullmatch(r"-?(?:0|[1-9][0-9]*),[0-9]{1,2}", value):
            value = value.replace(",", ".")
        return numeric_field_predicate(
            {"Operator": op, "RightOperand": value}, name, optional=True
        )
    if item.question_type != "free_text":
        return None
    if numeric_text and op in ("LessThan", "LessThanOrEqual", "GreaterThan", "GreaterThanOrEqual"):
        return ordered_text_comparison(name, op, value)
    answer = f"{{{{ {name}.answer if {name} and {name}.answer else 'None' }}}}"
    if op in ("Empty", "NotEmpty") and value in (None, ""):
        return entry_presence(name, op)
    if (
        op not in ("EqualTo", "NotEqualTo", "Contains", "DoesNotContain")
        or not isinstance(value, str)
        or not value
        or "${" in value
        or "{{" in value or "{%" in value or "{#" in value
    ):
        return None
    # EDSL renders answer strings as Python literals. Apply case conversion
    # to the parsed string, so escapes and quotes retain their meaning.
    answer = f"({answer} or '')"
    if test.get("IgnoreCase"):
        answer += ".lower()"
        value = value.lower()
    literal = repr(value).replace("{", r"\x7b").replace("}", r"\x7d")
    if op in ("Contains", "DoesNotContain"):
        symbol = "in" if op == "Contains" else "not in"
        return f"{literal} {symbol} {answer}"
    symbol = "==" if op == "EqualTo" else "!="
    return f"{answer} {symbol} {literal}"


def matrix_cell(test, question, item, raw, *, stable_rows=False):
    """Resolve source IDs to the label pair in a submitted matrix answer."""
    from .choices import sampled_matrix_keys

    bipolar = (raw.get("Selector") == "Bipolar" and item.question_type == "matrix"
               and bool(getattr(item, "cell_labels", None)))
    stable_rows = stable_rows or bool(sampled_matrix_keys(question, raw, item))
    locator = test.get("ChoiceLocator")
    cell = re.fullmatch(r"q://([^/]+)/SelectableChoice/([^/]+)/([^/]+)", locator) if isinstance(locator, str) else None
    if (
        not cell or cell[1] != question.id
        or test.get("QuestionIDFromLocator", question.id) != question.id
        or test.get("Operator") not in ("Selected", "NotSelected")
        or not (bipolar or raw.get("Selector") == "Likert" and (
            item.question_type == "matrix" and raw.get("SubSelector") in ("SingleAnswer", "DL", "DND", "SACV")
            or item.question_type == "checkbox_matrix" and raw.get("SubSelector") == "MultipleAnswer"
        ))
        or any(raw.get(key) for key in (
            "ChoiceDisplayLogic", "DynamicChoices", "DynamicAnswers",
            "DynamicChoicesData", "DynamicAnswersData", "QuestionJS",
        ))
    ):
        return None
    rows = dict(zip((c.id for c in question.choices), labels(question.choices)))
    if stable_rows:
        rows = {c.id: "row_" + c.id for c in question.choices}
        if not getattr(item, "item_labels", None) or set(item.item_labels) != set(rows.values()):
            return None
    options = dict(zip((c.id for c in question.scale), labels(question.scale)))
    if (
        cell[2] not in rows or cell[3] not in options
        or len(rows) != len(question.choices) or len(options) != len(question.scale)
        or (not stable_rows and sorted(rows.values()) != sorted(item.question_items))
        or list(options.values()) != item.question_options
    ):
        return None

    return MatrixCellSelected(
        source=item.question_name, row=rows[cell[2]], option=options[cell[3]]
    )


def _slider_comparison(rule, question, items, raw, previous):
    """Compare one submitted slider row to an earlier row from this visit."""
    symbols = {"GreaterThan": ">", "GreaterThanOrEqual": ">=", "LessThan": "<", "LessThanOrEqual": "<="}
    symbol = symbols.get(rule.get("Condition"))
    value = rule.get("Value")
    locator = rule.get("ChoiceLocator")
    if (
        not symbol or not isinstance(value, str) or value not in previous
        or rule.get("QuestionID", question.id) != question.id
        or rule.get("Locator", locator) != locator
        or rule.keys() - {
            "QuestionID", "ChoiceLocator", "Condition", "Locator", "SkipLogicID",
            "Description", "SkipToDescription", "SkipToDestination", "Value",
        }
        or len(items) != 1 or len(question.choices) != 1
        or locator != f"q://{question.id}/ChoiceNumericEntryValue/{question.choices[0].id}"
        or items[0].question_type != "numerical" or items[0].not_applicable_label
        or raw.get("Selector") != "HSLIDER" or raw.get("ChoiceDisplayLogic")
    ):
        raise ValueError("unresolved slider comparison")
    left, right = items[0].question_name, previous[value]
    checks = " and ".join(
        f"{name} is defined and {name}.answer is number" for name in (left, right)
    )
    return "'{{ " + f"{checks} and {left}.answer {symbol} {right}.answer" + " }}' == 'True'", None


def skip_predicate(rule, question, items, *, raw, allow_missing=False, previous_sliders=None):
    """Translate a post-answer jump without broadening display or branch logic."""
    if (
        raw and raw.get("QuestionType") == "Slider"
        and str(rule.get("Value")).startswith("${q://")
    ):
        return _slider_comparison(rule, question, items, raw, previous_sliders or {})
    if rule.get("ChoiceLocator") == f"q://{question.id}/SelectedChoicesCount" and "Value" in rule:
        if rule.keys() - {
            "QuestionID", "ChoiceLocator", "Condition", "Locator", "SkipLogicID", "RightOperand",
            "Description", "SkipToDescription", "SkipToDestination", "Value",
        }:
            raise ValueError("unsupported selection count jump")
        if (
            rule.get("QuestionID", question.id) != question.id
            or rule.get("Locator", rule["ChoiceLocator"]) != rule["ChoiceLocator"]
            or rule.get("RightOperand", rule["Value"]) != rule["Value"]
        ):
            raise ValueError("ambiguous selection count jump")
        rule = {**rule, "RightOperand": rule["Value"]}
    if raw and raw.get("QuestionType") == "Matrix" and len(items) == 1:
        locator = rule.get("ChoiceLocator")
        if (
            rule.get("QuestionID", question.id) != question.id
            or rule.get("Locator", locator) != locator
            or rule.keys() - {
                "QuestionID", "ChoiceLocator", "Condition", "Locator", "SkipLogicID",
                "Description", "SkipToDescription", "SkipToDestination",
            }
        ):
            raise ValueError("unsupported matrix jump")
        test = {"ChoiceLocator": locator, "Operator": rule.get("Condition")}
        cell = matrix_cell(test, question, items[0], raw)
        if not cell:
            raise ValueError("unresolved matrix cell")
        return cell.expression(
            selected=rule["Condition"] == "Selected",
            multiple=items[0].question_type == "checkbox_matrix",
        ), locator
    if (
        rule.get("Condition") in (
            "Empty", "NotEmpty", "Contains", "DoesNotContain", "EqualTo", "NotEqualTo",
            "LessThan", "LessThanOrEqual", "GreaterThan", "GreaterThanOrEqual", "Displayed",
        )
        and raw and raw.get("QuestionType") == "TE"
        and raw.get("Selector") in ("SL", "ML", "ESTB", "FORM")
        and len(items) == 1 and items[0].question_type in ("free_text", "numerical")
    ):
        locator = f"q://{question.id}/ChoiceTextEntryValue"
        displayed = rule["Condition"] == "Displayed"
        if raw["Selector"] == "FORM":
            if len(question.choices) != 1 or displayed:
                raise ValueError("unresolved form field jump")
            locator += f"/{question.choices[0].id}"
        expected = f"q://{question.id}/ChoiceDisplayed" if displayed else locator
        if (
            rule.get("QuestionID", question.id) != question.id
            or rule.get("ChoiceLocator") != locator
            or rule.get("Locator", None if displayed else locator) != expected
            or ("Value" in rule and "RightOperand" in rule and rule["Value"] != rule["RightOperand"])
            or rule.keys() - {
                "QuestionID", "Condition", "ChoiceLocator", "Locator", "RightOperand", "Value",
                "Description", "SkipToDescription", "SkipLogicID", "SkipToDestination",
            }
        ):
            raise ValueError("unsupported text entry skip")
        if displayed:
            # The post-answer rule only runs when this entry was reached.
            # A blank response is still a display. A tail guard cannot tell.
            if allow_missing or rule.get("Value", rule.get("RightOperand")) not in (None, ""):
                raise ValueError("entry display requires a reached question")
            return "True", None
        expression = entry_comparison(items[0], {
            "Operator": rule["Condition"],
            "RightOperand": rule.get("Value", rule.get("RightOperand")),
        }, numeric_text="Value" in rule and raw["Selector"] in ("SL", "FORM"))
        if expression is None:
            raise ValueError("unsupported entry comparison")
        return expression, None
    return predicate(rule, question, items, allow_missing=allow_missing, raw=raw)


def predicate(rule, question, items, *, allow_missing=False, raw=None):
    """Return a native rule expression and its triggering choice, if applicable."""
    locator = rule.get("ChoiceLocator") or rule.get("Locator") or ""
    condition = rule.get("Condition")
    if (
        condition == "Displayed"
        and locator == f"q://{question.id}/DisplayableQuestion/1"
    ):
        if allow_missing and len(items) == 1 and items[0].question_type == "survey_message":
            # A tail skip runs even if display logic hid the message.
            name = items[0].question_name
            return "{{ " + name + ".answer if " + name + " else 'None' }} == 'continued'", None
        return "True", None
    if len(items) != 1 or items[0].question_type not in (
        "multiple_choice",
        "checkbox",
        "linear_scale",
        "multiple_choice_with_other",
        "checkbox_with_other",
    ):
        raise ValueError("predicate requires source answer or presentation state")
    item = items[0]
    other = None
    if item.question_type in ("multiple_choice_with_other", "checkbox_with_other"):
        other = _write_in(question, item, raw)
        if condition in ("Empty", "NotEmpty"):
            return _write_in_test(question, item, locator, condition, rule)
    if locator == f"q://{question.id}/SelectedChoicesCount":
        return _selection_count(rule, item, allow_missing), None
    match = re.fullmatch(r"q://([^/]+)/SelectableChoice/([^/]+)", locator)
    if (
        not match
        or match[1] != question.id
        or condition not in ("Selected", "NotSelected")
    ):
        raise ValueError("unsupported predicate or locator")
    choices = {
        c.id: label
        for c, label in zip(question.choices, items[0].question_options, strict=True)
    }
    if match[2] not in choices:
        raise ValueError("choice ID missing from source question")
    label = choices[match[2]]
    # The source label is data inside a Python literal in a Jinja rule.
    # Escape braces to keep source text literal during the template pass.
    literal = repr(label).replace("{", r"\x7b").replace("}", r"\x7d")
    name = items[0].question_name
    reference = name + ".answer"
    if allow_missing:
        # A navigator can test a page in an unvisited branch. Supply a valid
        # Python literal during Jinja rendering so the enclosing guard can skip it.
        reference += f" if {name} else 'None'"
    answer = "{{ " + reference + " }}"
    if label in (getattr(item, "write_in_options", None) or {}):
        if item.question_type == "checkbox_with_other":
            selected = checkbox_write_in_test(
                name, label, include_bare=True, allow_missing=allow_missing
            )
            return (selected if condition == "Selected" else f"not ({selected})"), label
        # A bare optional choice and a labeled write-in have the same source ID.
        prefix = _literal(label + ": ")
        selected = f"({answer} == {literal} or ({answer} or '')[:{len(label)+2}] == {prefix})"
        return (selected if condition == "Selected" else "not " + selected), label
    if other is not None and label == other:
        # The validated answer contains either the bare label or "label: text".
        # Only this option can produce a value outside the fixed alternatives.
        fixed = [opt for opt in item.question_options if opt != other]
        if item.question_type == "multiple_choice_with_other":
            op = "not in" if condition == "Selected" else "in"
            ordinary = (
                repr([None, "", *fixed]).replace("{", r"\x7b").replace("}", r"\x7d")
            )
            return f"{answer} {op} {ordinary}", label
        # Do the list operation in Jinja. Never interpolate respondent text
        # into the expression. Quote the template for the initial Python AST.
        options = json.dumps(fixed, ensure_ascii=False)
        options = (
            options.replace("'", r"\u0027")
            .replace("{", r"\u007b")
            .replace("}", r"\u007d")
        )
        values = f"{name}.answer or []"
        if allow_missing:
            values = f"({values}) if {name} else []"
        count = f'({values}) | reject("in", {options}) | list | length'
        op = ">" if condition == "Selected" else "=="
        return "'{{ " + f"{count} {op} 0" + " }}' == 'True'", label
    if item.question_type in ("checkbox", "checkbox_with_other"):
        op = "in" if condition == "Selected" else "not in"
        return f"{literal} {op} ({answer} or [])", label
    op = "==" if condition == "Selected" else "!="
    return f"{answer} {op} {literal}", label


def check_destinations(items, rules, compiled):
    # A single-choice selection can only satisfy one distinct Selected choice.
    exclusive = (
        len(items) == 1
        and items[0].question_type
        in ("multiple_choice", "multiple_choice_with_other", "linear_scale")
        and all(r.get("Condition") == "Selected" for r in rules)
        and len({c for _, c, _ in compiled}) == len(compiled)
    )
    # Opposite predicates on one cell can never both match. A
    # missing row satisfies neither, so it follows normal order.
    if (
        len(items) == 1 and items[0].question_type in ("matrix", "checkbox_matrix")
        and len(rules) == 2
        and {r.get("Condition") for r in rules} == {"Selected", "NotSelected"}
        and compiled[0][1] == compiled[1][1]
    ):
        exclusive = True
    if len({dest for _, _, dest in compiled}) > 1 and not exclusive:
        raise ValueError(
            "overlapping predicates may have different destinations"
        )


def after_jump_guards(block, rows, raw_questions, guards, eligibility, *, through=None):
    """Recover visibility on fixed pages that an earlier jump could bypass.

    Track each jump until its destination. A jump from a bypassed page
    cannot fire on a stale answer. If a prior jump skips both the source
    and destination, it already hides the entire range of the new jump.
    """
    ordered = [e for e in block.elements if e.kind == "question"]
    positions = {e.question_id: i for i, e in enumerate(ordered)}
    if len(positions) != len(ordered):
        return {}
    result = {}
    active = []
    for index, element in enumerate(ordered):
        qid = element.question_id
        active = [(stop, expr) for stop, expr in active if stop > index]
        if active and qid in guards:
            parts = [expr for _, expr in active]
            if guards[qid]:
                parts.append(guards[qid])
            result[qid] = " or ".join(f"({part})" for part in parts)
        if qid == through:
            # Reaching the requested source proves every earlier jump
            # was resolved. A missing key means that proof failed.
            result.setdefault(qid, guards[qid])
            return result
        rules = skip_statements(element)
        if not rules:
            continue
        if qid not in guards or qid in eligibility or qid not in rows:
            break
        question, items = rows[qid]
        staged = []
        for rule in rules:
            if not isinstance(rule, dict):
                return result
            dest = rule.get("SkipToDestination")
            if not isinstance(dest, str):
                return result
            end = len(ordered) if dest in ("ENDOFBLOCK", "ENDOFSURVEY") else positions.get(dest, -1)
            if end <= index or dest in eligibility or (
                dest in positions and dest not in guards and through is None
            ):
                return result
            try:
                expr, choice = skip_predicate(
                    rule, question, items, raw=raw_questions.get(qid), allow_missing=True
                )
            except ValueError:
                return result
            blocked = [part for stop, part in active if stop < end]
            if guards[qid]:
                blocked.append(guards[qid])
            if blocked:
                expr = " and ".join([*(f"not ({part})" for part in blocked), f"({expr})"])
            staged.append((expr, choice, dest))
        try:
            check_destinations(items, rules, staged)
        except ValueError:
            return result
        active.extend(
            (positions.get(dest, len(ordered)), expr)
            for expr, _, dest in staged if dest != "ENDOFSURVEY"
        )
        if sum(len(part) for _, part in active) > 8192:
            break
    return result


def install_block_skips(
    survey,
    block,
    rows_by_qid,
    end_index,
    repeated,
    eligibility_notes,
    audit,
    raw_questions,
    *,
    variable_successor=False,
    terminal=None,
    deferred=None,
    page_size=0,
    slider_context=None,
):
    """Install unambiguous jumps. Keep the entire source decision for review on ambiguity."""
    names = survey.question_names
    if not any(skip_statements(e) for e in block.elements):
        return
    ordered = uses_source_order(block) and page_size is not None
    timer_targets = {}
    if ordered:
        for _, page, _ in paginated_pages(block, raw_questions, page_size):
            if len(page) != 2:
                continue
            timer, companion = (e.question_id for e in page)
            raw = raw_questions.get(timer, {})
            if (
                raw.get("QuestionType") == "Timing" and not raw.get("DisplayLogic")
                and not raw.get("InPageDisplayLogic") and not skip_statements(page[0])
                and timer not in repeated and timer not in eligibility_notes
                and raw_questions.get(companion, {}).get("QuestionType") == "DB"
                and not raw_questions[companion].get("DisplayLogic")
                and not raw_questions[companion].get("InPageDisplayLogic")
            ):
                timer_targets[timer] = companion
    previous_sliders = {}
    before_first_jump = True
    for element in block.elements:
        rules = skip_statements(element)
        owner = element.question_id
        if not rules:
            raw = raw_questions.get(owner, {})
            if (
                ordered and before_first_jump and raw.get("QuestionType") == "Slider"
                and raw.get("Selector") == "HSLIDER" and not raw.get("ChoiceDisplayLogic")
                and owner in rows_by_qid and owner not in eligibility_notes and owner not in repeated
                and not raw.get("DisplayLogic") and not raw.get("InPageDisplayLogic")
            ):
                source, controls = rows_by_qid[owner]
                if (
                    len(controls) == len(source.choices) == 1
                    and controls[0].question_type == "numerical" and not controls[0].not_applicable_label
                ):
                    ref = "${q://" + owner + "/ChoiceNumericEntryValue/" + str(source.choices[0].id) + "}"
                    previous_sliders[ref] = controls[0].question_name
            continue
        difference = None
        if (
            before_first_jump and len(rules) == 1 and isinstance(rules[0], dict)
            and raw_questions.get(owner, {}).get("QuestionType") == "Slider"
        ):
            difference = slider_difference(
                rules[0], owner, previous_sliders, timer_targets, slider_context, block
            )
        before_first_jump = False
        question, items = rows_by_qid.get(owner, (None, []))
        compiled = []
        local_exit = variable_successor and all(
            isinstance(rule, dict)
            and (
                rule.get("Condition") == "Selected"
                or (
                    rule.get("Condition") == "Displayed"
                    and len(items) == 1 and items[0].question_type == "survey_message"
                )
                # Positive entry tests cannot fire on an absent source.
                or (
                    raw_questions.get(owner, {}).get("QuestionType") == "TE"
                    and rule.get("Condition") in (
                        "Contains", "EqualTo", "NotEmpty", "LessThan", "LessThanOrEqual",
                        "GreaterThan", "GreaterThanOrEqual",
                    )
                )
            )
            and rule.get("SkipToDestination") == "ENDOFBLOCK"
            for rule in rules
        )
        try:
            if not items or owner in repeated:
                raise ValueError("source item omitted or repeated in flow")
            if owner in eligibility_notes:
                raise ValueError(eligibility_notes[owner])
            for rule in rules:
                if not isinstance(rule, dict):
                    raise ValueError("unrecognized skip statement")
                expression, choice = skip_predicate(
                    dict(rule, Value=difference[0]["prior_locator"]) if difference else rule,
                    question,
                    items,
                    raw=raw_questions.get(owner),
                    allow_missing=local_exit,
                    previous_sliders=previous_sliders,
                )
                target = rule.get("SkipToDestination")
                target = timer_targets.get(target, target)
                if target == "ENDOFSURVEY":
                    destination = terminal or EndOfSurvey
                elif target == "ENDOFBLOCK":
                    destination = (
                        names[end_index] if end_index < len(names) else EndOfSurvey
                    )
                elif (
                    target in rows_by_qid
                    and target not in repeated
                    and target not in eligibility_notes
                    and rows_by_qid[target][1]
                ):
                    destination = rows_by_qid[target][1][0].question_name
                else:
                    raise ValueError("target omitted, repeated or outside source block")
                if destination is not EndOfSurvey and names.index(
                    destination
                ) <= names.index(items[-1].question_name):
                    raise ValueError("target is not a forward destination")
                compiled.append((expression, choice, destination))
            check_destinations(items, rules, compiled)
            if difference:
                evidence, token = difference
                message = survey[compiled[0][2]]
                if message.question_type != "survey_message" or message.question_text.count(token) != 1:
                    raise ValueError("unresolved slider feedback")
        except ValueError as exc:
            reason = str(exc)
            status = "review"
        else:
            grouped = defaultdict(list)
            for expression, _, destination in compiled:
                grouped[destination].append(expression)
            for destination, expressions in grouped.items():
                trigger = " or ".join(f"({x})" for x in expressions)
                if local_exit:
                    # The next block varies by respondent. Suppress only the
                    # tail of this block and follow the respondent's plan.
                    start = names.index(items[-1].question_name) + 1
                    for name in names[start:end_index]:
                        survey.add_skip_rule(name, trigger)
                else:
                    source = items[-1].question_name
                    survey.add_rule((deferred or {}).get(source, source), trigger, destination)
            if difference:
                message.question_text = feedback_text(
                    message.question_text, token, items[0].question_name, previous_sliders[evidence["prior_locator"]]
                )
                # Survey snapshots the prompts when it creates the memory plan.
                memory = survey.memory_plan
                memory.question_texts[memory.survey_question_names.index(message.question_name)] = message.question_text
            status, reason = "compiled", ""
        for i, rule in enumerate(rules):
            rule = rule if isinstance(rule, dict) else {}
            audit.append(
                dict(
                    block=block.id,
                    qid=owner,
                    source_item=items[-1].question_name if items else "",
                    **({"after_check": deferred[items[-1].question_name]}
                       if items and deferred and items[-1].question_name in deferred else {}),
                    rule_id=rule.get("SkipLogicID"),
                    predicate=rule.get("Condition"),
                    locator=rule.get("ChoiceLocator") or rule.get("Locator"),
                    target=rule.get("SkipToDestination"),
                    status=status,
                    reason=reason,
                    destination=(
                        (
                            None
                            if local_exit or compiled[i][2] is EndOfSurvey
                            else compiled[i][2]
                        )
                        if status == "compiled"
                        else None
                    ),
                    choice=compiled[i][1] if status == "compiled" else None,
                    **({"slider_difference": evidence} if status == "compiled" and difference else {}),
                    **({"timer_companion": timer_targets[rule["SkipToDestination"]]}
                       if status == "compiled" and rule.get("SkipToDestination") in timer_targets else {}),
                )
            )
