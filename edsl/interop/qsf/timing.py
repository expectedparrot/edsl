"""Bind a Qualtrics Timing item to the Humanize page that will actually be served."""

from collections import defaultdict
from copy import deepcopy
from itertools import product
from math import prod
import re

from ...coop.coop_humanize_schema import (
    PageTimer,
    validate_page_bindings,
    _is_background_question,
    validate_humanize_schema,
)
from ...coop.exceptions import HumanizeSchemaValidationError
from .logic import boolean_expression, device_category, inactive_question_test
from .treatment import field_values_for_logic, matching_field_values
from .questions import labels, source_number
from .randomization import uses_source_order
from .skips import automatic_page_size, paginated_pages, skip_statements


# Exact display labels from QSF timing choices. Choice IDs and order vary by item.
METRIC_LABELS = {
    "first_click": (
        "First Click",
        "#EditSection, TimingFirstClick#",
        "最初のクリック",
        "Erster Klick",
        "Premier clic",
        "Primer clic",
        "Eerste klik",
        "Primo clic",
    ),
    "last_click": (
        "Last Click",
        "#EditSection, TimingLastClick#",
        "最後のクリック",
        "Letzter Klick",
        "Dernier clic",
        "Último clic",
        "Laatste klik",
        "Ultimo clic",
    ),
    "page_submit": (
        "Page Submit",
        "#QuestionText, TimingPageSubmit#",
        "#EditSection, TimingPageSubmit#",
        "ページ滞在時間",
        "Seite absenden",
        "Envoi de page",
        "Envío de página",
        "Pagina Indienen",
        "Inoltra pagina",
    ),
    "click_count": (
        "Click Count",
        "#QuestionText, TimingClickCount#",
        "#EditSection, TimingClickCount#",
        "クリック数",
        "Auf Anzahl klicken",
        "Cliquer sur le compte",
        "Recuento de clics",
        "Aantal klikken",
        "Conteggio clic",
    ),
}
METRICS = {
    label: metric for metric, labels in METRIC_LABELS.items() for label in labels
}


def seconds(value):
    value = source_number(value)
    if value < 0:
        raise ValueError("Negative timing duration")
    return value


# Static editor titles found in localized QSFs. The normalized source retains
# the original markup. Piped text, media and active markup still require review.
_STATIC_TITLE = re.compile(
    r'[^<>{}]+|<p>[^<>{}]+</p>|<span style="font-size:\s*\d+px;?">[^<>{}]+</span>'
)


def has_unsupported_timer_translation(raw, *, visible):
    """Check whether a locale changes more than a hidden editor title."""
    locales = raw.get("Language")
    if not locales:
        return False
    if not isinstance(locales, dict):
        return True
    base_choices = raw.get("Choices") or {}
    for overlay in locales.values():
        if overlay in ({}, []):
            continue
        if not isinstance(overlay, dict) or overlay.keys() - {
            "QuestionText",
            "Choices",
        }:
            return True
        if "QuestionText" in overlay and overlay["QuestionText"] != raw.get(
            "QuestionText"
        ):
            title = overlay["QuestionText"]
            if (
                visible
                or not isinstance(title, str)
                or not _STATIC_TITLE.fullmatch(title)
            ):
                return True
        if "Choices" in overlay:
            choices = overlay["Choices"]
            if not isinstance(choices, dict) or not isinstance(base_choices, dict):
                return True
            for key, choice in choices.items():
                base = base_choices.get(key)
                if not isinstance(base, dict) or choice != {
                    "Display": base.get("Display")
                }:
                    return True
    return False


def _visibility_default(raw):
    config = raw.get("Configuration") or {}
    if raw.get("Selector") in ("I", "D") and "ShowTimer" not in config:
        return {
            "selector": raw["Selector"],
            "direction": config["CountDirection"],
            "seconds": config.get("Seconds"),
            "show_timer": False,
        }


def controls(raw, element, *, archive=False):
    config = raw.get("Configuration") or {}
    selector = raw.get("Selector")
    if selector not in ("PageTimer", "I", "D") or not isinstance(config, dict):
        raise ValueError("Unrecognized timing selector or configuration")
    unknown = config.keys() - {
        "QuestionDescriptionOption",
        "MinSeconds",
        "MaxSeconds",
        "ShowTimer",
    }
    clock = str(config.get("ShowTimer", False)).lower()
    if clock not in {"0", "1", "true", "false"}:
        raise ValueError("Unrecognized timer visibility setting")
    direction = config.get("CountDirection")
    if selector in ("I", "D"):
        expected = {"I": "Incrementing", "D": "Decrementing"}[selector]
        if direction != expected:
            raise ValueError("Legacy timing selector needs matching direction")
    minimum = seconds(config.get("MinSeconds", 0))
    maximum = seconds(config.get("MaxSeconds", 0))
    start = seconds(config["Seconds"]) if "Seconds" in config else None
    visible = clock in {"1", "true"}
    display = visible
    # An archived zero origin alone cannot distinguish elapsed from remaining
    # time. Keep the unresolved setting outside the publishable timer schema.
    needs_direction = (
        archive and visible and selector == "PageTimer"
        and start == 0 and "CountDirection" not in config
    )
    if needs_direction:
        unknown.discard("Seconds")
    if not visible:
        unknown.discard("Seconds")
        if direction in ("Incrementing", "Decrementing"):
            unknown.discard("CountDirection")
    elif direction == "Incrementing":
        unknown.difference_update(("Seconds", "CountDirection"))
        if maximum:
            display = {"direction": "up"}
    elif start is not None and (
        direction == "Decrementing"
        or (selector == "PageTimer" and start > 0 and "CountDirection" not in config)
    ):
        # PageTimer exports can store the visible countdown origin on its own.
        # MaxSeconds independently controls when the page advances.
        unknown.difference_update(("Seconds", "CountDirection"))
        if not maximum or start != maximum:
            display = {"direction": "down", "start_seconds": start}
    # None of these timer selectors has a text-entry widget. The editor
    # may retain the paired dimensions of a previous input.
    if all(
        type(config.get(key)) is int and config[key] > 0
        for key in ("InputHeight", "InputWidth")
    ):
        unknown.difference_update(("InputHeight", "InputWidth"))
    if selector == "PageTimer" and not visible and config.get("TextPosition") == "inline":
        unknown.discard("TextPosition")
    if unknown:
        raise ValueError("Review source timing settings: " + ", ".join(sorted(unknown)))
    visibility = raw.get("DataVisibility") or {}
    if (
        any(
            raw.get(k)
            for k in (
                "QuestionJS",
                "InPageDisplayLogic",
                "SkipLogic",
            )
        )
        or (
            raw.get("Randomization")
            and raw["Randomization"]
            != {"Advanced": None, "Type": "None", "TotalRandSubset": ""}
            # A hidden PageTimer has no visible choices to reorder. Each
            # metric still binds to its own source ID below.
            and not (
                selector == "PageTimer" and not visible
                and raw["Randomization"] == {"Advanced": None, "Type": "All", "TotalRandSubset": ""}
            )
        )
        or has_unsupported_timer_translation(raw, visible=visible)
        or raw.get("Validation")
        not in (None, {}, "None", {"Settings": {"Type": "None"}})
        or raw.get("PrivateData")
        or not isinstance(visibility, dict)
        or any(visibility.values())
    ):
        raise ValueError(
            "Timer has custom behavior, translations, validation or visibility"
        )
    ids = {}
    choices = raw.get("Choices")
    if not isinstance(choices, dict) or not choices:
        raise ValueError("Timer has no named metrics")
    for choice_id, choice in choices.items():
        metric = (
            METRICS.get(choice.get("Display")) if isinstance(choice, dict) else None
        )
        if not metric or metric in ids:
            raise ValueError("Unrecognized or duplicate timing metric")
        ids[metric] = str(choice_id)
    tag = raw.get("DataExportTag")
    if not isinstance(tag, str):
        raise ValueError("Missing timing export tag")
    qid = element.question_id
    key = "qsf_" + qid
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", key):
        raise ValueError("Source QID cannot be used as a timer key")
    timer = dict(
        key=key,
        source=dict(qid=qid, export_tag=tag, choice_ids=ids),
        metrics=list(ids),
        min_seconds=minimum,
        auto_advance_seconds=maximum or None,
        show_timer=display,
    )
    if needs_direction:
        timer["clock_input"] = {"seconds": start, "show_timer": timer.pop("show_timer")}
    rules = skip_statements(element)
    if rules:
        rule = rules[0]
        locator = f"q://{qid}/ChoiceNumericEntryValue/{ids.get('page_submit')}"
        if (
            len(rules) != 1
            or not isinstance(rule, dict)
            or "page_submit" not in ids
            or rule.get("Condition") != "LessThan"
            or rule.get("SkipToDestination") != "ENDOFSURVEY"
            or (rule.get("ChoiceLocator") or rule.get("Locator")) != locator
            or rule.get("Locator", locator) != locator
            or rule.get("QuestionID", qid) != qid
        ):
            raise ValueError("Unsupported timing skip predicate or destination")
        timer["end_if_submit_before_seconds"] = seconds(rule.get("Value"))
    return timer


def submitted_timer_metric(test, raw):
    """Click count and elapsed time are always recorded together, even at zero."""
    qid = test.get("QuestionID")
    choices = raw.get("Choices")
    path = test.get("ChoiceLocator")
    if (
        raw.get("Selector") not in ("PageTimer", "I", "D")
        or test.get("Operator") != "NotEmpty" or test.get("RightOperand") not in (None, "")
        or not isinstance(choices, dict) or not isinstance(path, str)
        or test.get("LeftOperand", path) != path or test.get("QuestionIDFromLocator", qid) != qid
        or test.get("QuestionIsInLoop") not in (None, "no")
    ):
        return None
    metrics = {}
    for key, choice in choices.items():
        if not isinstance(choice, dict) or not isinstance(choice.get("Display"), str):
            return None
        metric = METRICS.get(choice["Display"])
        if not metric or metric in metrics:
            return None
        metrics[metric] = key
    if "page_submit" in metrics:
        for metric in ("page_submit", "click_count"):
            if metric in metrics and path == f"q://{qid}/ChoiceNumericEntryValue/{metrics[metric]}":
                return metric
    return None


def page_submit_comparison(test, raw):
    """Match the authored Page Submit choice ID, even when IDs are nonstandard."""
    qid = test.get("QuestionID")
    operators = {
        "GreaterThan": ">", "GreaterThanOrEqual": ">=",
        "LessThan": "<", "LessThanOrEqual": "<=",
    }
    locator = test.get("ChoiceLocator")
    choices = raw.get("Choices")
    if (
        not isinstance(choices, dict)
        or not isinstance(locator, str)
        or test.get("LeftOperand", locator) != locator
        or test.get("QuestionIDFromLocator", qid) != qid
        or test.get("QuestionIsInLoop") not in (None, "no")
        or test.get("Operator") not in operators
    ):
        return None
    metric_ids = [
        key for key, choice in choices.items()
        if isinstance(choice, dict) and choice.get("Display") in METRIC_LABELS["page_submit"]
    ]
    if len(metric_ids) != 1 or locator != f"q://{qid}/ChoiceNumericEntryValue/{metric_ids[0]}":
        return None
    try:
        threshold = seconds(test.get("RightOperand"))
    except ValueError:
        return None
    return operators[test["Operator"]], threshold


def _timer_condition(logic, questions, raw_questions):
    """Retain one comparison or a flat set of choice tests with AND before OR."""
    group = logic.get("0") if isinstance(logic, dict) else None
    if isinstance(group, dict) and "1" in group:
        if "1" in logic or not boolean_expression(logic, lambda _: "True"):
            raise ValueError("Unresolved timer condition groups")
        groups, seen = [], set()
        for i in range(len(group) - 1):
            term = group[str(i)]
            join = term.get("Conjuction", term.get("Conjunction"))
            if not i or join == "Or":
                groups.append([])
            qid = term.get("QuestionID")
            source = raw_questions.get(qid, {})
            validation = source.get("Validation")
            settings = validation.get("Settings") if isinstance(validation, dict) else None
            if (
                term.get("LogicType") != "Question" or qid in seen
                or not isinstance(settings, dict) or settings.get("ForceResponse") != "ON"
                or source.get("InPageDisplayLogic")
            ):
                raise ValueError("Expected distinct required timer controllers")
            leaf = _timer_test(term, questions, raw_questions, allow_retry=True)
            if source.get("DisplayLogic"):
                # A hidden retry cannot affect the outcome. Its prerequisite
                # must already occur in this same conjunction.
                test = boolean_expression(source["DisplayLogic"], lambda x: x, combine=lambda *_: None)
                prior = _timer_test(test, questions, raw_questions)
                if prior not in groups[-1]:
                    raise ValueError("Timer retry depends on an unrelated controller")
                leaf["requires"] = prior["qid"]
            seen.add(qid)
            groups[-1].append(leaf)
        return {"any_of": groups}
    test = boolean_expression(logic, lambda term: term, combine=lambda *_: None)
    return _timer_test(test, questions, raw_questions)


def _timer_test(test, questions, raw_questions, *, allow_retry=False):
    if not test or test.get("Type") != "Expression":
        raise ValueError("Unresolved timer display condition")
    op = test.get("Operator")
    if test.get("LogicType") == "EmbeddedField":
        field, value = test.get("LeftOperand"), test.get("RightOperand")
        if (
            test.keys()
            - {
                "Type",
                "LogicType",
                "LeftOperand",
                "Operator",
                "RightOperand",
                "Description",
            }
            or op not in ("EqualTo", "NotEqualTo")
            or not isinstance(field, str)
            or not re.fullmatch(r"[A-Za-z_]\w*", field)
            or not isinstance(value, str)
            or not re.fullmatch(r"[\w -]+", value)
            or not value.strip()
        ):
            raise ValueError("Unresolved field in timer display condition")
        return {"field": field, "operator": op, "value": value}

    # Both selection operators need the same single, consistent locator.
    # Copying a question can leave the informational ID on the original.
    # Both actual locators must still identify the declared controller.
    declared, prior = test.get("QuestionID"), test.get("QuestionIDFromLocator")
    if (
        isinstance(prior, str) and prior != declared and prior in questions and declared in questions
        and all(raw_questions[prior].get(key) == raw_questions[declared].get(key)
                for key in ("QuestionType", "Selector", "QuestionText", "Choices", "ChoiceOrder"))
    ):
        test = {**test, "QuestionIDFromLocator": declared}
    qid = inactive_question_test({**test, "Operator": "Selected"})
    raw = raw_questions.get(qid, {})
    if (
        not qid
        or qid not in questions
        or op not in ("Selected", "NotSelected")
        or raw.get("QuestionType") != "MC"
        or raw.get("Selector") != "SAVR"
        or (raw.get("DisplayLogic") and not allow_retry)
        or any(raw.get(k) for k in (
            "DynamicChoices", "ChoiceDisplayLogic", "InPageDisplayLogic", "QuestionJS",
        ))
    ):
        raise ValueError("Unresolved question in timer display condition")
    choices = questions[qid].choices
    options = dict(zip((c.id for c in choices), labels(choices)))
    choice = test["ChoiceLocator"].rsplit("/", 1)[1]
    if (
        choice not in options
        or len(options) < 2
        or set(options) != set(raw["Choices"])
        or any(
            set(raw["Choices"][key]) != {"Display"}
            or not isinstance(raw["Choices"][key]["Display"], str)
            or re.sub(r"</?span(?: style=[^<>]*)?>", "", raw["Choices"][key]["Display"]) != label
            for key, label in options.items()
        )
        or any(
            not value or any(ch in value for ch in "{}") for value in options.values()
        )
    ):
        raise ValueError("Unresolved choice in timer display condition")
    return {"qid": qid, "choice_id": choice, "operator": op, "options": options}


def deleted_timer_template(raw, element, *, questions=None, raw_questions=None):
    """Translate an inactive timer without inventing its former page."""
    if element.raw.keys() - {"Type", "QuestionID", "SkipLogic"} or any(
        raw.get(k)
        for k in (
            "ChoiceDisplayLogic",
            "DynamicChoices",
            "DynamicChoicesData",
            "ChoiceDataExportTags",
            "DefaultChoices",
            "GradingData",
        )
    ):
        raise ValueError("Deleted timer has additional placement or question behavior")
    choices = raw.get("Choices")
    if isinstance(choices, dict) and any(
        not isinstance(choice, dict) or set(choice) != {"Display"}
        for choice in choices.values()
    ):
        raise ValueError("Deleted timer has custom metric settings")
    template = controls(raw, element, archive=True)
    if default := _visibility_default(raw):
        template["visibility_default"] = default
    order = raw.get("ChoiceOrder")
    if order is not None:
        if not isinstance(order, list):
            raise ValueError("Deleted timer has an unresolved metric order")
        ids = template["source"]["choice_ids"]
        listed = sorted(map(str, order))
        if listed != sorted(ids.values()):
            # Legacy QSFs also export Click Count when only the three time
            # metrics are listed in ChoiceOrder. Keep its actual source ID.
            times = {"first_click", "last_click", "page_submit"}
            if set(ids) != times | {"click_count"} or listed != sorted(
                ids[m] for m in times
            ):
                raise ValueError("Deleted timer has an unresolved metric order")
    if raw.get("DisplayLogic") is not None:
        template["display_condition"] = _timer_condition(
            raw["DisplayLogic"], questions or {}, raw_questions or {}
        )
    return template


def bind_timer_to_group(template, group, *, clock_direction=None):
    """Build a Humanize page timer for an explicitly chosen native question group."""
    if not isinstance(group, str) or not group.strip():
        raise ValueError("Choose a named survey group for the timer")
    if "display_condition" in template:
        raise ValueError(
            "Use restore_timer_page to preserve the timer display condition"
        )
    if "page" in template:
        raise ValueError("The timer already has a page")
    timer = deepcopy(template)
    timer.pop("visibility_default", None)
    if "clock_input" in timer:
        if timer.pop("clock_input") != {"seconds": 0, "show_timer": True} or "show_timer" in timer:
            raise ValueError("Invalid unresolved timer clock")
        if clock_direction == "up":
            timer["show_timer"] = {"direction": "up"} if timer["auto_advance_seconds"] else True
        elif clock_direction == "down":
            timer["show_timer"] = {"direction": "down", "start_seconds": 0}
        else:
            raise ValueError("Choose clock_direction='up' or 'down' for the archived timer")
    elif clock_direction is not None:
        raise ValueError("The timer already specifies its display")
    return timer | {"page": {"group": group}}


def _timer_quiz(gate, controllers):
    """Restore required inputs and the conditional retry after each failed check."""
    if not isinstance(controllers, dict) or not isinstance(gate, list) or not gate:
        raise ValueError("Supply timer controllers by source question ID")
    inputs, skips, clauses, seen = [], {}, [], set()
    for terms in gate:
        if not isinstance(terms, list) or not terms:
            raise ValueError("Empty timer condition")
        tests = {}
        for term in terms:
            qid = term["qid"]
            item = controllers.get(qid)
            options = term["options"]
            op = term["operator"]
            if (
                qid in seen or getattr(item, "question_type", None) != "multiple_choice"
                or item.use_code or sorted(item.question_options) != sorted(options.values())
                or op not in ("Selected", "NotSelected") or term["choice_id"] not in options
            ):
                raise ValueError("Expected a distinct matching controller for every timer test")
            label = options[term["choice_id"]]
            if not isinstance(label, str) or "{" in label or "}" in label:
                raise ValueError("Expected a static choice label")
            name = item.question_name
            if "requires" in term:
                prior = term["requires"]
                if prior not in tests:
                    raise ValueError("Missing prerequisite for a timer retry")
                skips[name] = "not (" + tests[prior] + ")"
            read = "{{ " + name + ".answer if " + name + " else 'None' }}"
            tests[qid] = read + (" == " if op == "Selected" else " != ") + repr(label)
            inputs.append(item)
            seen.add(qid)
        clauses.append("(" + " and ".join(tests.values()) + ")")
    if seen != controllers.keys():
        raise ValueError("Unexpected timer controller")
    return inputs, skips, "not (" + " or ".join(clauses) + ")"


def restore_timer_page(template, questions, *, group, controller=None, clock_direction=None):
    """Build an isolated Survey and Humanize schema for a replacement page.

    Field gates read the original key from the scenario. For a choice gate,
    pass the corresponding earlier multiple-choice question as controller.
    For any_of, pass a mapping from source QID to each radio controller.
    No source or archived survey is modified.
    """
    from ...questions import QuestionCompute
    from ...surveys import Survey

    config = deepcopy(template)
    gate = config.pop("display_condition", None)
    timer = bind_timer_to_group(config, group, clock_direction=clock_direction)
    prompts = list(questions)
    if not prompts or any(_is_background_question(q) for q in prompts):
        raise ValueError("Supply visible questions for the timed page")
    if "display_condition" in template and not isinstance(gate, dict):
        raise ValueError("Invalid timer display condition")
    inputs, skips = [], {}
    if gate is None:
        if controller is not None:
            raise ValueError("This timer has no controlling question")
    elif set(gate) == {"any_of"}:
        inputs, skips, skip = _timer_quiz(gate["any_of"], controller)
    else:
        op = gate.get("operator")
        if set(gate) == {"field", "operator", "value"} and op in (
            "EqualTo",
            "NotEqualTo",
        ):
            field, value = gate["field"], gate["value"]
            if (
                controller is not None
                or not isinstance(field, str)
                or not isinstance(value, str)
                or not re.fullmatch(r"[A-Za-z_]\w*", field)
                or not re.fullmatch(r"[\w -]+", value)
                or not value.strip()
            ):
                raise ValueError("Expected a scenario field and a literal value")
            controller = QuestionCompute(
                question_name="timer_field",
                result_type="text",
                question_text="{{ scenario[" + repr(field) + "] }}",
            )
        elif set(gate) == {"qid", "choice_id", "operator", "options"} and op in (
            "Selected",
            "NotSelected",
        ):
            options = gate["options"]
            if (
                getattr(controller, "question_type", None) != "multiple_choice"
                or gate["choice_id"] not in options
                or sorted(controller.question_options) != sorted(options.values())
            ):
                raise ValueError(
                    "Supply the original multiple-choice controller with matching options"
                )
            value = options[gate["choice_id"]]
            if "{" in value or "}" in value:
                raise ValueError("Expected a static choice label")
        else:
            raise ValueError("Invalid timer display condition")
        comparison = "!=" if op in ("EqualTo", "Selected") else "=="
        skip = (
            "{{ "
            + controller.question_name
            + ".answer }} "
            + comparison
            + " "
            + repr(value)
        )

        inputs = [controller]

    restored = Survey(inputs + prompts)
    for i, item in enumerate(inputs):
        name = item.question_name
        key = "timer_input" if not i else f"timer_input_{i}"
        restored.add_question_group(name, name, key if group != key else "input_page")
        if name in skips:
            restored.add_skip_rule(name, skips[name])
    if inputs:
        for prompt in prompts:
            restored.add_skip_rule(prompt.question_name, skip)
    restored.add_question_group(
        prompts[0].question_name, prompts[-1].question_name, group
    )
    schema = {
        "questions": {},
        "survey": {"presentation": "group", "page_timers": [timer]},
    }
    validate_humanize_schema(restored, schema)
    return restored, schema


COMPLEMENTARY_TESTS = (
    {"EqualTo", "NotEqualTo"},
    {"Empty", "NotEmpty"},
    {"Selected", "NotSelected"},
    {"Displayed", "NotDisplayed"},
)


def covers_page_conditions(guards, field_domains):
    """Does at least one prompt appear for every outcome of these translated tests?"""
    for field, domain in field_domains.items():
        if domain is None:
            continue
        covered = set()
        for logic in guards:
            covered.update(
                field_values_for_logic(logic, field, domain, other_tests_match=False)
            )
        if domain and domain <= covered:
            return True
    predicates = defaultdict(set)
    for logic in guards:
        # Each predicate was already compiled against fields in scope at the
        # source block. A conjunction with another test cannot prove coverage.
        if set(logic) - {"Type", "inPage"} != {"0"}:
            continue
        group = logic["0"]
        if set(group) != {"Type", "0"}:
            continue
        test = group["0"]
        kind, op = test.get("LogicType"), test.get("Operator")
        if kind == "EmbeddedField":
            field, value = test["LeftOperand"], test.get("RightOperand")
            operand = (kind, field, value)
        elif kind == "Question":
            operand = (kind, test["QuestionID"], test["ChoiceLocator"])
        else:
            continue
        operators = predicates[operand]
        operators.add(op)
        if any(pair <= operators for pair in COMPLEMENTARY_TESTS):
            return True
    return covers_field_combinations(guards, field_domains)


def covers_field_combinations(guards, field_domains):
    """Prove coverage even when each prompt depends on several assignments."""
    domains = {}

    def compile_test(test):
        field = test.get("LeftOperand")
        if test.get("LogicType") != "EmbeddedField" or not isinstance(field, str):
            return None
        domain = field_domains.get(field)
        if not domain:
            return None
        matches = matching_field_values(test, domain)
        if matches is None:
            return None
        domains[field] = domain
        return lambda row: row[field] in matches

    def combine(op, parts):
        check = all if op == "and" else any
        return lambda row: check(part(row) for part in parts)

    predicates = [
        predicate
        for guard in guards
        if (predicate := boolean_expression(guard, compile_test, combine)) is not None
    ]
    # Only fields referenced on this page matter. Check a superset of possible
    # combinations, so correlation can never hide a missing treatment. Keep
    # large cross products under review rather than sampling a subset.
    if len(domains) < 2 or not predicates or prod(map(len, domains.values())) > 4096:
        return False
    for values in product(*domains.values()):
        row = dict(zip(domains, values))
        if not any(predicate(row) for predicate in predicates):
            return False
    return True


def _can_skip_empty_page(guards, field_domains):
    """Only use ordinary, translated guards whose inputs are available on entry."""

    def known(test):
        # The caller has checked translation and rejected same-page reads.
        if device_category(test) is not None:
            # Coopr supplies the attempt's opening device before group navigation.
            # Unknown devices match neither side and may leave the page empty.
            return True
        if test.get("LogicType") == "Question":
            return True
        if test.get("LogicType") != "EmbeddedField":
            return False
        key = test.get("LeftOperand")
        if key in field_domains and field_domains[key] is None:
            # The caller already compiled this predicate against a contact
            # value available before the page. There is no finite value set.
            return True
        domain = field_domains.get(key)
        return bool(domain) and matching_field_values(test, domain) is not None

    # Even an OR needs every input resolved, regardless of its truth value.
    return bool(guards) and all(
        boolean_expression(guard, known, lambda op, parts: all(parts)) is True
        for guard in guards
    )


def page_anchors(members, rows, in_page_conditions):
    """Only prompts independent of live edits establish whether a page opens."""
    return [
        member for member in members
        if not all(item.question_name in in_page_conditions for item in rows[member.question_id][1])
    ]


def _page_predicate(logic):
    """Embedded field descriptions are editor captions, sometimes from an older value."""
    if not isinstance(logic, dict):
        return logic
    if logic.get("Type") == "Expression" and logic.get("LogicType") == "EmbeddedField":
        return {k: v for k, v in logic.items() if k != "Description"}
    return {k: _page_predicate(v) for k, v in logic.items()}


def _page_matches_any_member(guard, members):
    """Prove timer visibility equals the union of the visible item predicates.

    A retry page can open on any miss, while each repeated item appears
    for its own miss only. Keep conjunctions intact, including the pair
    of misses required for a second retry.
    """
    def atom(test):
        return frozenset({tuple(sorted(
            (k, v) for k, v in test.items() if k not in ("Description", "Conjuction", "Conjunction")
        ))})

    def combine(op, terms):
        if op == "or":
            return frozenset().union(*terms)
        return frozenset({("and", frozenset(terms))})

    try:
        target = boolean_expression(guard, atom, combine)
        clauses = [boolean_expression(member, atom, combine) for member in members]
        return bool(target and clauses and all(clauses) and target == frozenset().union(*clauses))
    except TypeError:
        # Structured operands do not have a simple literal identity.
        return False


def check_page_visibility(
    timer,
    members,
    rows,
    raw_questions,
    field_domains,
    choice_covers_page=False,
    *,
    allow_empty_route=False,
    matched_member=False,
):
    """Validate capture placement and return whether the group may be skipped."""
    guard = timer.get("DisplayLogic") or None
    visible = [
        e
        for e in members
        if any(not _is_background_question(item) for item in rows[e.question_id][1])
    ]
    member_guards = [
        raw_questions[e.question_id].get("DisplayLogic")
        or raw_questions[e.question_id].get("InPageDisplayLogic")
        or None
        for e in visible
    ]
    # The compiler has already translated every predicate on this page. Humanize
    # evaluates group visibility before collecting answers from the group.
    page_qids = {timer.get("QuestionID"), *(e.question_id for e in members)}
    for logic in [guard, *member_guards]:
        if logic and any(
            test.get("QuestionID") in page_qids
            for key, group in logic.items()
            if key.isdigit()
            for pos, test in group.items()
            if pos.isdigit() and test.get("LogicType") == "Question"
        ):
            raise ValueError("Display predicate reads an answer from the timed page")
    if guard is None:
        if (
            not choice_covers_page
            and None not in member_guards
            and not covers_page_conditions(member_guards, field_domains)
        ):
            if allow_empty_route and _can_skip_empty_page(member_guards, field_domains):
                # Coopr starts timing or collects a browser sample only
                # when it serves the group. Neither creates a visit.
                return True
            raise ValueError("Unconditional timer has no always-visible page member")
    elif not matched_member and (
        any(_page_predicate(condition) != _page_predicate(guard) for condition in member_guards)
        and not _page_matches_any_member(guard, member_guards)
    ):
        raise ValueError(
            "Conditional timer and page members have different display predicates"
        )
    return False


def standalone_timer_pages(block, raw_questions, page_size=0):
    """Find single-clock pages before converting any of their neighbors."""
    pages = set()
    for number, page, _ in paginated_pages(block, raw_questions, page_size):
        if len(page) != 1:
            continue
        element = page[0]
        raw = raw_questions.get(element.question_id, {})
        if raw.get("QuestionType") != "Timing" or raw.get("DisplayLogic"):
            continue
        try:
            config = controls(raw, element)
            PageTimer(**config, page={"group": "standalone"})
        except (TypeError, ValueError):
            # bind_timers reports the actual control error.
            continue
        pages.add((number, element.question_id))
    return pages


def submitted_timer_pages(block, raw_questions, rows, submitted_followups, page_size=0):
    """Account for implicit submits before ordinary follow-ups.

    Preserve the exported page number for provenance. A repeated timed task
    can have several submit boundaries between two explicit page breaks.
    Never infer a split through an unmatched clock or a shuffled block.
    """
    for number, page, covered in paginated_pages(block, raw_questions, page_size):
        if not submitted_followups or not uses_source_order(block):
            yield number, page, covered
            continue
        timed = [
            i for i, e in enumerate(page)
            if raw_questions.get(e.question_id, {}).get("QuestionType") == "Timing"
        ]
        if not timed:
            continue
        cuts = []
        for i, e in enumerate(page):
            items = rows.get(e.question_id, (None, []))[1]
            if items and items[0].question_name in submitted_followups:
                cuts.append(i)

        def independent_prompt(element):
            raw = raw_questions.get(element.question_id, {})
            items = rows.get(element.question_id, (None, []))[1]
            return (
                not raw.get("DisplayLogic") and not raw.get("InPageDisplayLogic")
                and any(not _is_background_question(item) for item in items)
            )

        # A normal display test inserts a break BEFORE the dependent
        # question. Two passive clocks around its controller are therefore
        # both on the submitted page. Preserve both export keys. Do not
        # move a clock across the break to time the follow-up instead.
        def passive_clock(i):
            raw = raw_questions[page[i].question_id]
            if raw.get("DisplayLogic") or raw.get("InPageDisplayLogic"):
                return False
            try:
                control = controls(raw, page[i])
            except (TypeError, ValueError):
                return False
            return not any(control.get(k) for k in ("show_timer", "min_seconds", "auto_advance_seconds"))

        if cuts and (
            (len(timed) == 1 and timed[0] == 0)
            or (cuts == [len(page) - 1] and len(timed) == 2
                and timed[0] + 1 < timed[1] == cuts[0] - 1
                and (raw_questions[page[-1].question_id].get("DisplayLogic") or {}).get("inPage") is False
                and all(map(passive_clock, timed)))
            or (timed[-1] < cuts[0] and any(map(independent_prompt, page[timed[-1] + 1:cuts[0]])))
        ):
            # A clock between a stimulus and its question measures the
            # same visit as a leading clock. Feedback based on the submitted
            # answer is a separate visit. A trailing clock right at the
            # boundary needs the additional placement checks below.
            yield number, page[:cuts[0]], covered
        elif (
            cuts and cuts[0] > 0 and timed == [len(page) - 1]
            and timed[0] > cuts[-1] + 1
            and all(map(independent_prompt, page[cuts[-1] + 1:timed[0]]))
        ):
            # A submitted follow-up has its own page. A trailing timer after
            # fresh, unconditional prompts belongs to that final group. The
            # group name lookup still requires an exact native page match.
            yield number, page[cuts[-1] + 1:], False
        elif (
            cuts and cuts[0] > 0
            and (timed[0] >= cuts[0] or cuts[0] - 1 in timed)
            and all(not raw_questions[page[i].question_id].get("DisplayLogic") for i in timed)
            and all(
                end > start + 1 and all(
                    raw_questions.get(page[i].question_id, {}).get("QuestionType") == "Timing"
                    for i in range(start + 1, end)
                )
                for start, end in zip(cuts, cuts[1:] + [len(page)])
            )
        ):
            # Each submitted follow-up is immediately followed by its own
            # clock(s). A skipped follow-up has no visit or elapsed time.
            # Keep the original page number. The group check below still
            # requires an exact match for each set of visible questions.
            yield number, page[:cuts[0]], covered
            for start, end in zip(cuts, cuts[1:] + [len(page)]):
                yield number, page[start:end], False
        elif (
            len(cuts) == len(timed) and cuts[-1] == len(page) - 1
            and all(start < clock == end - 1 for start, clock, end in zip(
                [0] + [i + 1 for i in cuts[:-1]], timed, cuts
            ))
            # A clock immediately before a single feedback message ends
            # a task. Multiple possible follow-ups are ambiguous here.
            and all(raw_questions[page[i].question_id].get("QuestionType") == "DB"
                    for i in cuts)
        ):
            start = 0
            for end in cuts:
                yield number, page[start:end], False
                start = end + 1
        else:
            yield number, page, covered


def _control_witnesses(guard, candidates, domains):
    """Prove that every other assignment serves at least one named prompt."""
    def equality(logic):
        if not isinstance(logic, dict) or set(logic) - {"Type", "inPage"} != {"0"} or logic.get("inPage"):
            return None
        group = logic["0"]
        if not isinstance(group, dict) or set(group) != {"Type", "0"} or group["Type"] != "If":
            return None
        test = group["0"]
        if (isinstance(test, dict) and test.get("LogicType") == "EmbeddedField"
                and test.get("Operator") == "EqualTo"
                and isinstance(test.get("LeftOperand"), str) and isinstance(test.get("RightOperand"), str)):
            return test["LeftOperand"], test["RightOperand"]
        return None

    target = equality(guard)
    if not target:
        return None
    field, value = target
    domain = domains.get(field)
    if not domain or value not in domain or len(domain) < 2:
        return None
    names = {}
    for name, condition in candidates:
        pair = equality(condition)
        if pair and pair[0] == field and pair[1] in domain and pair[1] != value:
            names.setdefault(pair[1], name)
    if names.keys() == domain - {value}:
        return list(names.values())
    return None


def bind_timers(
    survey,
    occurrences,
    raw_questions,
    survey_options,
    shuffled_pages,
    bound_metadata=(),
    *,
    in_page_conditions=(),
    layout_blocks=(),
    submitted_followups=(),
    standalone_pages=None,
    sample_pages=None,
):
    if not any(q.get("QuestionType") == "Timing" for q in raw_questions.values()):
        return []
    question_names = survey.question_names
    occupied = set(question_names)
    groups = {
        tuple(question_names[a : b + 1]): name
        for name, (a, b) in survey.question_groups.items()
    }
    records = []
    for block, flow_id, _, rows, eligibility, field_domains in occurrences:
        source_order = uses_source_order(block)
        page_size = 0 if (flow_id, block.id) in layout_blocks else automatic_page_size(survey_options)
        for page_number, page, choice_covers_page in submitted_timer_pages(
            block, raw_questions, rows, submitted_followups, page_size or 0
        ):
            timed = [
                e
                for e in page
                if raw_questions.get(e.question_id, {}).get("QuestionType") == "Timing"
            ]
            if not timed:
                continue
            members = [
                e
                for e in page
                if e not in timed and e.question_id not in bound_metadata
            ]
            native = tuple(
                item for e in members for item in rows.get(e.question_id, (None, []))[1]
            )
            # A shuffled timer has a skipped placeholder in the slot plan.
            # Include it in the page identity, never in the visibility proof.
            names = tuple(
                item.question_name for e in page if e.question_id not in bound_metadata
                for item in rows.get(e.question_id, (None, []))[1]
            )
            # One source ID can have distinct guarded copies on several
            # pages. Look up this visit's exact native names in slot order.
            pages = (sample_pages or {}).get((flow_id, block.id))
            if pages and 1 <= page_number <= len(pages) and len(pages[page_number - 1]) == len(names):
                names = tuple(pages[page_number - 1])
            # Only an originally isolated timer can have a blank message.
            # Never treat a failed conversion as an intentionally empty page.
            standalone = None
            if len(page) == 1 and standalone_pages:
                standalone = standalone_pages.get(
                    (flow_id, block.id, page_number, timed[0].question_id)
                )
                if standalone:
                    names = (standalone,)
            # A conditional source can share a visit if the page has a
            # foreground member with exactly the same server-side predicate.
            witnesses = {}
            shared_error = None
            if len(timed) > 1:
                try:
                    candidates = []
                    for source in timed:
                        raw = raw_questions[source.question_id]
                        if guard := raw.get("DisplayLogic"):
                            if not source_order or pages:
                                raise ValueError("conditional timer on a reordered page")
                            visible = [
                                (items[0].question_name, raw_questions[member.question_id].get("DisplayLogic"))
                                for member in members
                                if (items := rows.get(member.question_id, (None, []))[1])
                                and len(items) == 1 and not _is_background_question(items[0])
                                and items[0].question_name not in in_page_conditions
                                and not raw_questions[member.question_id].get("InPageDisplayLogic")
                                and not raw_questions[member.question_id].get("SkipLogic")
                            ]
                            witness = next((name for name, condition in visible
                                            if _page_predicate(condition) == _page_predicate(guard)), None)
                            if witness:
                                witnesses[source.question_id] = {"when_served": witness}
                            elif excluded := _control_witnesses(guard, visible, field_domains):
                                witnesses[source.question_id] = {"when_none_served": excluded}
                            else:
                                raise ValueError("conditional timer has no matching member")
                        config = controls(raw, source)
                        candidates.append(PageTimer(**config, page={"group": "shared"}))
                    validate_page_bindings(candidates)
                except (ValueError, TypeError):
                    shared_error = "Multiple timers share the source page"
            for element in timed:
                qid = element.question_id
                raw = raw_questions[qid]
                record = dict(
                    qid=qid,
                    export_tag=raw.get("DataExportTag"),
                    flow_id=flow_id,
                    block_id=block.id,
                    source_page=page_number,
                )
                records.append(record)
                try:
                    timer = controls(raw, element)
                    if shared_error:
                        raise ValueError(shared_error)
                    if not source_order and names not in shuffled_pages:
                        raise ValueError(
                            "Randomized questions require a resolved page order"
                        )
                    if page_size is None or (page_size and not source_order):
                        raise ValueError(
                            "Survey-wide automatic pagination requires resolving page breaks"
                        )
                    for e in page:
                        if e.question_id in eligibility:
                            raise ValueError(eligibility[e.question_id])
                    if not standalone and (
                        not members or any(
                            not rows.get(e.question_id, (None, []))[1] for e in members
                        )
                    ):
                        raise ValueError(
                            "Timed page is empty or contains an unmapped item"
                        )
                    if not standalone and (
                        all(_is_background_question(item) for item in native)
                        or any(item.question_type == "interview" for item in native)
                    ):
                        raise ValueError("Timer requires a visible non-interview page")
                    # A validated live follow-up can appear or disappear after
                    # the clock starts. Only the remaining items establish whether
                    # the page is shown. Keep every item in the group binding.
                    anchors = page_anchors(members, rows, in_page_conditions)
                    if qid in witnesses:
                        timer.update(witnesses[qid])
                    may_skip = not standalone and check_page_visibility(
                        raw,
                        anchors,
                        rows,
                        raw_questions,
                        field_domains,
                        choice_covers_page,
                        allow_empty_route=True,
                        matched_member=qid in witnesses,
                    )
                    if names not in groups:
                        raise ValueError("Native group does not match the source page")
                    if any(
                        f"timing_{timer['key']}_{m}" in occupied
                        for m in [*timer["metrics"], "visit"]
                    ):
                        raise ValueError(
                            "Timing field collides with an existing survey item"
                        )
                    record["timer"] = bind_timer_to_group(timer, groups[names])
                    if default := _visibility_default(raw):
                        record["visibility_default"] = default
                    if slot := rows.get(qid, (None, []))[1]:
                        record["timer"]["slot_question"] = slot[0].question_name
                    if standalone:
                        record["standalone_message"] = standalone
                    if may_skip:
                        record["skip_if_empty"] = True
                except (ValueError, TypeError) as exc:
                    record["reason"] = str(exc)
    if not records:
        return records
    by_qid = defaultdict(list)
    for record in records:
        by_qid[record["qid"]].append(record)
    reserved_keys = {r["timer"]["key"] for r in records if "timer" in r}
    for placements in by_qid.values():
        if len(placements) > 1:
            bind_repeated_placements(placements, reserved_keys, occupied)
    if any("timer" in r for r in records):
        try:
            validate_humanize_schema(survey, {"survey": {"presentation": "group"}})
        except HumanizeSchemaValidationError as exc:
            for r in records:
                if "timer" in r:
                    del r["timer"]
                    r["reason"] = str(exc).splitlines()[0]
    return records


def bind_repeated_placements(placements, reserved_keys, question_names):
    """Keep each visit to the same authored block under its source flow ID."""
    flow_ids = [r["flow_id"] for r in placements]
    resolved = [r for r in placements if "timer" in r]
    if not resolved:
        return
    # A missing upstream predicate can block one visit without making
    # the other visits ambiguous. Check identities across *all* visits.
    keys = [f"{r['timer']['key']}_{r['flow_id']}" for r in resolved]
    if (
        len({(r["block_id"], r["source_page"]) for r in placements}) != 1
        or not all(isinstance(fid, str) and fid.strip() for fid in flow_ids)
        or len(set(flow_ids)) != len(placements)
        or len({r["timer"]["page"]["group"] for r in resolved}) != len(resolved)
        or any(
            k in reserved_keys or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", k)
            for k in keys
        )
        or any(
            f"timing_{key}_{metric}" in question_names
            for key, r in zip(keys, resolved)
            for metric in [*r["timer"]["metrics"], "visit"]
        )
    ):
        for r in resolved:
            del r["timer"]
            r["reason"] = "Timing QID is repeated across placements"
        return
    for key, record in zip(keys, resolved, strict=True):
        timer = record["timer"]
        timer["key"] = key
        timer["source"]["placement"] = record["flow_id"]
    reserved_keys.update(keys)
