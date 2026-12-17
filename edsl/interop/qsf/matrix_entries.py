"""Bind row write-ins and carry submitted matrix rows into follow-up questions."""

import json
import re
from dataclasses import replace

from ...questions import QuestionFreeText
from .choices import flagged, sampled_matrix_keys
from .logic import boolean_expression
from .questions import display, labels, make_name


def submitted_cell_test(test, question, item, raw, *, rule, entries=None):
    """Match a cell of a static submitted grid by source IDs, before row shuffling."""
    from decimal import Decimal
    import operator

    from .skips import entry_presence, matrix_cell

    if (
        item.question_type not in ("matrix", "checkbox_matrix")
        or (not isinstance(item.question_items, list) and not sampled_matrix_keys(question, raw, item))
        or any(raw.get(k) for k in (
            "DefaultChoices", "DisplayLogic", "InPageDisplayLogic", "SkipLogic",
            "AnswerDisplayLogic", "CarryForwardChoices",
        ))
        or any(
            not isinstance(bank, dict)
            or any(not isinstance(c, dict) or c.get("DisplayLogic") or (
                c.get("TextEntry") and not (kind == "Choices" and entries and cid in entries)
            ) for cid, c in bank.items())
            for kind, bank in (("Choices", raw.get("Choices")), ("Answers", raw.get("Answers")))
        )
    ):
        return None
    multiple = item.question_type == "checkbox_matrix"
    op, right = test.get("Operator"), test.get("RightOperand")
    if entries and op in ("Empty", "NotEmpty") and right in (None, ""):
        match = re.fullmatch(r"q://([^/]+)/ChoiceTextEntryValue/([0-9]+)", str(test.get("ChoiceLocator")))
        if not match or match[1] != question.id or match[2] not in entries:
            return None
        name = entries[match[2]].question_name
        if rule:
            return entry_presence(name, op)
        filled = f"({name} is defined and {name}.answer is string and {name}.answer != '')"
        return "not " + filled if op == "Empty" else filled
    if op in ("Selected", "NotSelected") and right in (None, ""):
        cell = matrix_cell(test, question, item, raw)
        if not cell:
            return None
        render = cell.expression if rule else cell.template_test
        return render(selected=op == "Selected", multiple=multiple)

    match = re.fullmatch(r"q://([^/]+)/SelectedAnswerRecode/([0-9]+)", str(test.get("ChoiceLocator")))
    compare = {
        "EqualTo": operator.eq, "NotEqualTo": operator.ne,
        "LessThan": operator.lt, "LessThanOrEqual": operator.le,
        "GreaterThan": operator.gt, "GreaterThanOrEqual": operator.ge,
    }.get(op)
    if not match or match[1] != question.id or multiple or not compare:
        return None
    # Default codes are safe only for an intact, sequential answer scale.
    # A partial custom map cannot establish the meaning of the missing codes.
    scale = question.scale
    codes = [c.recode for c in scale]
    if not raw.get("RecodeValues"):
        codes = [c.id for c in scale]
        if codes != [str(i + 1) for i in range(len(scale))]:
            return None
    if not all(re.fullmatch(r"-?[0-9]{1,15}(?:\.[0-9]{1,15})?", str(x)) for x in [right, *codes]):
        return None
    matches = []
    for column, code in zip(scale, codes):
        if compare(Decimal(code), Decimal(str(right))):
            locator = f"q://{question.id}/SelectableChoice/{match[2]}/{column.id}"
            cell = matrix_cell(dict(test, ChoiceLocator=locator, Operator="Selected"), question, item, raw)
            if not cell:
                return None
            matches.append(cell.expression() if rule else cell.template_test())
    return "(" + " or ".join(matches) + ")" if matches else None


def matrix_rank_source(raw):
    """A full ranking whose entire option bank comes from one Likert column."""
    from .rankings import shuffles_all_choices

    if raw.get("QuestionType") != "RO":
        return None
    validation = raw.get("Validation") or {}
    if not isinstance(validation, dict) or validation.keys() - {"Settings"}:
        return None
    settings = validation.get("Settings") or {}
    dynamic = raw.get("DynamicChoices")
    if (
        not isinstance(settings, dict)
        or raw.get("SubSelector") not in (None, "TX")
        or raw.get("Selector") not in ("DND", "VR", "HR")
        or settings.get("Type") not in (None, "None", "Consecutive")
        or (raw.get("Selector") != "DND" and settings.get("Type") != "Consecutive")
        or not isinstance(dynamic, dict)
        or dynamic.get("Type") != "Dynamic" or dynamic.get("DynamicType") != "ChoiceGroup"
        or dynamic.keys() - {"Type", "DynamicType", "Locator", "Description"}
        or any(raw.get(k) for k in (
            "InPageDisplayLogic", "Answers", "AnswerOrder", "ChoiceDataExportTags",
        ))
        or (raw.get("Randomization") and not shuffles_all_choices(raw))
    ):
        return None
    match = re.fullmatch(
        r"q://([^/{}]+)/ChoiceGroup/(?:Selected|Unselected)ChoicesForAnswer/[0-9]+",
        str(dynamic.get("Locator")),
    )
    return match[1] if match else None


def grid_source(raw):
    """Identify a matrix whose rows all come from one submitted source."""
    dynamic = raw.get("DynamicChoices")
    if (
        raw.get("QuestionType") != "Matrix" or raw.get("Selector") != "Likert"
        or raw.get("SubSelector") not in ("SingleAnswer", "DL")
        or not isinstance(dynamic, dict) or dynamic.get("Type") != "Dynamic"
        or dynamic.get("DynamicType") != "ChoiceGroup"
        or dynamic.keys() - {"Type", "DynamicType", "Locator", "Description"}
    ):
        return None
    match = re.fullmatch(
        r"q://([^/{}]+)/ChoiceGroup/(?:SelectedChoices|EnteredChoicesTextEntry|(?:Unselected|Selected)ChoicesForAnswer/[0-9]+)",
        str(dynamic.get("Locator")),
    )
    return match[1] if match else None


def submitted_form_fields(compiler, source, rows, guard, submitted, *, local=False):
    """Match each form ID to the plain text field submitted under this guard."""
    parent, items = rows[source]
    definition = compiler.raw[source]
    ids = [c.id for c in parent.choices]
    if (
        definition.get("QuestionType") != "TE" or definition.get("Selector") != "FORM"
        or not isinstance(definition.get("Choices"), dict) or not ids
        or len(ids) != len(set(ids)) or set(ids) != set(definition["Choices"])
        or not isinstance(definition.get("ChoiceOrder"), list)
        or list(map(str, definition["ChoiceOrder"])) != ids
        or len(ids) != len(items) or not all(re.fullmatch(r"[0-9]+", i) for i in ids)
        or any(definition.get(k) for k in (
            "DisplayLogic", "InPageDisplayLogic", "SkipLogic", "Randomization", "ChoiceRandomization",
            "DynamicChoices", "DynamicChoicesData", "DefaultChoices", "Language", "ChoiceDisplayLogic",
        ))
        or any(not isinstance(c, dict) or c.get("DisplayLogic") for c in definition["Choices"].values())
    ):
        return None
    fields = {}
    for choice, item in zip(parent.choices, items, strict=True):
        name = item.question_name
        if (
            item.question_type != "free_text"
            or submitted.get((source, "ChoiceTextEntryValue", choice.id)) != name
            # Local pipes are restricted to earlier pages in this visit.
            # Their guard has been checked without registering a global answer.
            or (not local and (
                name not in compiler.text_entry_guards or compiler.text_entry_guards[name] != guard
            ))
        ):
            return None
        fields[choice.id] = name
    return fields


def form_choice_options(compiler, question, raw, rows, guards, guard, submitted, *, local=False):
    """Use stable field IDs as answers, including when two entries are identical."""
    from .choices import form_choice_source
    from .skips import entry_presence

    source = form_choice_source(raw)
    if (
        not source or question.type not in ("single_choice", "multi_choice", "rank") or question.scale
        or [c.id for c in question.choices] != list(map(str, raw.get("ChoiceOrder") or []))
        or (not local and compiler.question_placements[source] != 1)
        or (local and (source not in rows or question.type != "rank" or raw.get("Selector") != "SB"))
    ):
        return None
    if source in rows:
        if source not in guards or guards[source] != guard:
            return None
    else:
        # The submitted field bindings are restricted to preceding blocks.
        skipped, parent = compiler.flow_exposures.get(source, (None, None))
        if not parent or skipped or guard or source not in compiler.earlier_answers:
            return None
        rows = {source: parent}
    fields = submitted_form_fields(compiler, source, rows, guard, submitted, local=local)
    if not fields or (raw.get("RecodeValues") and raw["RecodeValues"] != {
        "x" + cid: str(i) for i, cid in enumerate(fields, 1)
    }):
        return None
    entered = raw["DynamicChoices"]["Locator"].endswith("/EnteredChoicesTextEntry")
    empty = None
    from .questions import display

    fixed = {c.id: display(c.text) for c in question.choices}
    if entered and not fixed:
        empty = "not (" + " or ".join(entry_presence(n, "NotEmpty") for n in fields.values()) + ")"
    return dict(source_id=source, fields=fields, entered_only=entered, fixed=fixed), empty


def filtered_form_rank(question, raw, grids, page_answers):
    """Compose submitted form -> entered matrix rows -> one selected column."""
    from .choices import entered_rank_source

    source = entered_rank_source(raw, filtered=True)
    if (not source or source not in grids or source in page_answers
            or question.type != "rank" or question.choices or question.scale):
        return None
    form, matrix, columns = grids[source]
    column = raw["DynamicChoices"]["Locator"].rsplit("/", 1)[1]
    if (column not in columns or list(columns.values()) != matrix.question_options
            or len(set(columns.values())) != len(columns)
            or not re.fullmatch(r"[\w .-]+", columns[column])
            or (raw.get("RecodeValues") and raw["RecodeValues"] != {
                "xx" + cid: str(i) for i, cid in enumerate(form["fields"], 1)
            })):
        return None
    binding = dict(**form, entered_only=True, fixed={}, matrix_id=source,
                   matrix_question=matrix.question_name, answer_id=column, column=columns[column])
    # Evaluate the same submitted rows for navigation and display, including
    # when an edit removed a name but the old matrix still contains a rating.
    terms = [form_membership_rule(binding, cid) for cid in binding["fields"]]
    empty = "not (" + " or ".join(terms) + ")"
    return binding, empty


def form_cell(binding, cid):
    matrix = binding["matrix_question"]
    return (
        f'{matrix} is defined and {matrix}.answer is mapping'
        f' and {matrix}.answer["row_{cid}"] == "{binding["column"]}"'
    )


def form_membership_rule(binding, cid):
    # The rule evaluator quotes text with repr(). An empty string would
    # therefore have length two inside a template. Test presence separately.
    from .skips import entry_presence

    present = entry_presence(binding["fields"][cid], "NotEmpty")
    if "matrix_question" in binding:
        selected = "'{{ " + form_cell(binding, cid) + " }}' == 'True'"
        return f"(({present}) and ({selected}))"
    return present


def form_row_display(test, source, guard, binding):
    """A rank row can be seen without the respondent submitting a ranking."""
    if (test.get("Type") != "Expression" or test.get("LogicType") != "Question"
            or test.get("QuestionIDFromLocator", source) != source
            or test.get("QuestionIsInLoop") not in (None, "no")
            or test.get("Operator") not in ("Displayed", "NotDisplayed")
            or test.get("RightOperand") not in (None, "")):
        return None
    for cid in binding["fields"]:
        row = ("xx" if "matrix_id" in binding else "x") + cid
        if (test.get("ChoiceLocator") == f"q://{source}/ChoiceNumericEntryValue/{row}"
                and test.get("LeftOperand") == f"q://{source}/ChoiceDisplayed/{row}"):
            seen = form_membership_rule(binding, cid)
            if guard:
                seen = f"(not ({guard}) and ({seen}))"
            return seen if test["Operator"] == "Displayed" else f"not ({seen})"
    return None


def full_rank_display(logic, rankings, pending):
    """An OR over every carried row is true exactly when the rank page is visible."""
    from .logic import boolean_expression

    def displayed(test):
        source = test.get("QuestionID")
        if source in rankings and source not in pending and test.get("Operator") == "Displayed":
            guard, binding = rankings[source]
            if form_row_display(test, source, guard, binding):
                return [(source, test["ChoiceLocator"].rsplit("/", 1)[1])]
        return None

    def combine(operator, parts):
        if operator == "or" and all(parts):
            return [v for part in parts for v in part]
        return None

    terms = boolean_expression(logic, displayed, combine)
    if terms:
        source = terms[0][0]
        skip, binding = rankings[source]
        if set(terms) == {(source, key) for key in form_option_keys(binding)}:
            return f"not ({skip})" if skip else "True"
    return None


def form_option_keys(binding):
    return {
        **{cid: "choice_" + cid for cid in binding["fixed"]},
        **{("xx" if "matrix_id" in binding else "x") + cid: "field_" + cid for cid in binding["fields"]},
    }


def form_option_params(binding):
    from .piping import text_answer_expression

    labels = {"choice_" + cid: text for cid, text in binding["fixed"].items()}
    terms = [repr(list(labels))] if labels else []
    for cid, name in binding["fields"].items():
        key = "field_" + cid
        value = text_answer_expression(name)
        labels[key] = "{{ " + value + " | verbatim }}"
        test = f"{value} | length > 0"
        if "matrix_id" in binding:
            test += " and " + form_cell(binding, cid)
        terms.append(f"(['{key}'] if {test} else [])")
    keys = "{{ " + " + ".join(terms) + " }}" if binding["entered_only"] else list(labels)
    return dict(question_options=keys, option_labels=labels)


def _selected_statements(compiler, parent, item, definition, raw, keys):
    """A single checkbox column makes statement membership unambiguous."""
    from .skips import matrix_cell

    if (
        item.question_type != "checkbox_matrix" or not isinstance(item.question_items, list)
        or len(parent.scale) != 1 or item.option_labels
        or any(definition.get(k) for k in ("AnswerDisplayLogic", "DynamicAnswers", "DynamicAnswersData"))
        or raw.get("RecodeValues") or raw.get("DisplayLogic")
    ):
        return None
    column = parent.scale[0].id
    answers = definition.get("Answers")
    order = definition.get("AnswerOrder")
    if (
        not re.fullmatch("[0-9]+", column) or not isinstance(answers, dict) or set(answers) != {column}
        or not isinstance(order, list) or list(map(str, order)) != [column]
        or not isinstance(answers[column], dict) or answers[column].get("DisplayLogic")
    ):
        return None
    texts = [display(c.text) for c in parent.choices]
    if len(set(texts)) != len(keys) or any(not s or re.search(r"[{}]", s) for s in texts):
        return None
    inputs = compiler.matrix_inputs.get(item.question_name, {})
    if set(inputs) != {k for k in keys if flagged(definition["Choices"][k].get("TextEntry"))}:
        return None
    conditions = {}
    for key in keys:
        cell = matrix_cell({
            "ChoiceLocator": f"q://{parent.id}/SelectableChoice/{key}/{column}", "Operator": "Selected",
        }, parent, item, definition)
        if not cell or cell.row != display(definition["Choices"][key].get("Display", "")):
            return None
        conditions[keys[key]] = "(" + cell.template_test(multiple=True) + ")"
    empty = "'{{ " + " or ".join(conditions.values()) + " }}' != 'True'"
    return conditions, empty, column


def selected_checkbox_rows(compiler, question, raw, rows, guards, guard):
    """Bind a Likert follow-up to stable IDs from a submitted checkbox."""
    from ...surveys.in_page_conditions import literal
    from .choices import simple_order

    source = grid_source(raw)
    if (
        not source or source not in rows or source not in guards or guards[source] != guard
        or raw["DynamicChoices"]["Locator"] != f"q://{source}/ChoiceGroup/SelectedChoices"
        or question.type != "matrix_single" or question.choices or not question.scale
        or any(raw.get(k) for k in (
            "Choices", "ChoiceOrder", "ChoiceDisplayLogic", "DynamicChoicesData", "Language",
            "AnswerDisplayLogic", "DynamicAnswers", "DynamicAnswersData", "CarryForwardChoices",
            "InPageDisplayLogic", "SkipLogic", "DefaultChoices", "ChoiceRandomization",
            "GradingData", "ChoiceGroups", "ChoiceDataExportTags",
        ))
        or (raw.get("Randomization") and not any(
            simple_order(raw["Randomization"], mode) for mode in ("All", "None")
        ))
    ):
        return None
    parent, items = rows[source]
    definition = compiler.raw[source]
    ids = [c.id for c in parent.choices]
    if (
        len(items) != 1 or not isinstance(definition.get("Choices"), dict) or not ids
        or not isinstance(definition.get("ChoiceOrder"), list)
        or list(map(str, definition["ChoiceOrder"])) != ids
        or len(ids) != len(set(ids)) or set(ids) != set(definition["Choices"])
        or not all(re.fullmatch(r"[0-9]+", k) for k in ids)
        or any(definition.get(k) for k in (
            "DisplayLogic", "InPageDisplayLogic", "SkipLogic", "DynamicChoices", "DynamicChoicesData",
            "DefaultChoices", "Language", "ChoiceDisplayLogic", "CarryForwardChoices", "ChoiceGroups",
        ))
        or any(not isinstance(c, dict) or c.get("DisplayLogic") for c in definition["Choices"].values())
    ):
        return None
    item = items[0]
    name = item.question_name
    keys = {key: "row_" + key for key in ids}
    binding = dict(source_id=source, question=name, rows=keys)
    if parent.type == "matrix_multi":
        statements = _selected_statements(compiler, parent, item, definition, raw, keys)
        if not statements:
            return None
        conditions, empty, binding["answer_id"] = statements
    else:
        if (
            parent.type != "multi_choice" or item.question_type != "checkbox"
            or item.use_code or getattr(item, "option_labels", None)
            or getattr(item, "write_in_options", None) or getattr(item, "option_content", None)
            or any(flagged(c.get("TextEntry")) for c in definition["Choices"].values())
        ):
            return None
        options = [display(c.text) for c in parent.choices]
        if (
            item.question_options != options or len(set(options)) != len(options)
            or any(not text or "{" in text or "}" in text for text in options)
        ):
            return None
        conditions = {
            keys[key]: f"({name} is defined and {literal(text)} in ({name}.answer or []))"
            for key, text in zip(ids, options, strict=True)
        }
        empty = "'{{ " + name + " is defined and (" + name + ".answer or []) | length > 0 }}' != 'True'"
    # Keep optional text inputs attached to the source. The target asks
    # for the selected statements and has no new write-in fields.
    choices = [replace(c, recode=None, export_tag=None) for c in parent.choices]
    local = dict(raw, DynamicChoices=None, ChoiceOrder=ids,
                 Choices={c.id: {"Display": c.text} for c in choices})
    return replace(question, choices=choices), local, conditions, empty, binding


def matrix_entry_form(compiler, question, raw, rows, guards, guard, submitted):
    """Expand a form supplied by a submitted column into keyed free-text fields."""
    from .piping import MatrixSelection

    dynamic = raw.get("DynamicChoices")
    if (raw.get("QuestionType") != "TE" or raw.get("Selector") != "FORM"
            or question.choices or question.scale or not isinstance(dynamic, dict)
            or dynamic.get("Type") != "Dynamic" or dynamic.get("DynamicType") != "ChoiceGroup"
            or dynamic.keys() - {"Type", "DynamicType", "Locator", "Description"}
            or any(raw.get(k) for k in (
                "Choices", "ChoiceOrder", "Answers", "AnswerOrder", "Language", "DynamicAnswers",
                "ChoiceDisplayLogic", "DefaultChoices", "GradingData", "DisplayLogic", "SkipLogic",
                "QuestionJS", "RecodeValues", "Randomization", "ChoiceRandomization", "ChoiceDataExportTags",
            ))):
        return None
    match = re.fullmatch(r"q://([^/{}]+)/ChoiceGroup/SelectedChoicesForAnswer/([0-9]+)", str(dynamic.get("Locator")))
    if not match:
        return None
    source, column = match.groups()
    selection = submitted.get((source, "ChoiceGroup/SelectedChoicesForAnswer", column))
    if (not isinstance(selection, MatrixSelection) or source not in rows or source not in guards
            or guards[source] != guard or compiler.question_placements[source] != 1):
        return None
    settings = question.validation.raw if question.validation else {}
    if (settings.keys() - {"Type", "ForceResponse", "ForceResponseType"}
            or settings.get("Type") not in (None, "None") or settings.get("ForceResponse") != "OFF"
            or settings.get("ForceResponseType") not in (None, "ON", "OFF", "RequestResponse")):
        return None
    parent, items = rows[source]
    if (len(items) != 1 or items[0].question_name != selection.name
            or tuple(labels(parent.choices)) != selection.rows
            or any(not re.fullmatch(r"[0-9]+", c.id) for c in parent.choices)):
        return None
    keys = {"x" + c.id: c.id for c in parent.choices}
    overrides = raw.get("DynamicChoicesData") or {}
    if (not isinstance(overrides, dict) or overrides.keys() - keys.keys()
            or any(v not in ({}, {"TextEntryLength": "Long"}) for v in overrides.values())):
        return None
    choices, predicates = [], {}
    matrix = selection.name

    def quoted(label):
        return json.dumps(label, ensure_ascii=False).replace("'", "\\u0027")

    for choice, label in zip(parent.choices, selection.rows, strict=True):
        cid = "x" + choice.id
        choices.append(replace(choice, id=cid, text=choice.text, recode=None, export_tag=None))
        cell = f"{matrix}.answer[{quoted(label)}]"
        value = quoted(selection.column)
        selected = (f"{cell} == {value}" if items[0].question_type == "matrix"
                    else f"{cell} is sequence and {cell} is not string and {value} in {cell}")
        predicates[cid] = f"{matrix} is defined and {matrix}.answer is mapping and {cell} is defined and {selected}"
    local = dict(raw, DynamicChoices=None, DynamicChoicesData=None, ChoiceOrder=list(keys),
                 Choices={c.id: {"Display": c.text} for c in choices})
    binding = dict(source_id=source, matrix_question=matrix, answer_id=column, column=selection.column)
    return replace(question, choices=choices), local, predicates, binding


def entered_form_rows(compiler, question, raw, rows, guards, guard, submitted, *, local=False):
    """Use the submitted form field ID as the key, even for duplicate labels."""
    source = grid_source(raw)
    if (
        not source or source not in rows or source not in guards or guards[source] != guard
        or raw["DynamicChoices"]["Locator"] != f"q://{source}/ChoiceGroup/EnteredChoicesTextEntry"
        or question.type != "matrix_single" or question.choices or not question.scale
        or any(raw.get(k) for k in (
            "Choices", "ChoiceOrder", "ChoiceDisplayLogic", "DynamicChoicesData", "Language",
            "AnswerDisplayLogic", "DynamicAnswers", "DynamicAnswersData", "CarryForwardChoices",
            "DisplayLogic", "InPageDisplayLogic", "SkipLogic", "DefaultChoices", "Randomization",
            "ChoiceRandomization", "GradingData", "ChoiceGroups", "ChoiceDataExportTags",
        ))
    ):
        return None
    fields = submitted_form_fields(compiler, source, rows, guard, submitted, local=local)
    if not fields:
        return None
    choices, conditions = [], {}
    ids = list(fields)
    for choice in rows[source][0].choices:
        name = fields[choice.id]
        row = "row_" + choice.id
        choices.append(replace(
            choice, text="${q://" + source + "/ChoiceTextEntryValue/" + choice.id + "}",
            recode=None, export_tag=None,
        ))
        conditions[row] = (
            f"({name} is defined and {name}.answer is string and {name}.answer | length > 0)"
        )
    # Rules see quoted strings, while rendered rows see raw values.
    from .skips import entry_presence

    empty = "not (" + " or ".join(entry_presence(n, "NotEmpty") for n in fields.values()) + ")"
    local = dict(raw, DynamicChoices=None, ChoiceOrder=ids,
                 Choices={c.id: {"Display": c.text} for c in choices})
    return replace(question, choices=choices), local, conditions, empty, dict(source_id=source, fields=fields)


def carried_matrix_rows(compiler, question, raw, rows, guards, guard):
    """Select submitted Likert rows by original answer ID within a fixed block."""
    from .piping import matrix_sources

    dynamic = raw.get("DynamicChoices")
    sliders = question.type == "slider" and raw.get("Selector") == "HSLIDER"
    ranking = matrix_rank_source(raw) is not None
    grid = (
        question.type == "matrix_single" and raw.get("Selector") == "Likert"
        and raw.get("SubSelector") == "SingleAnswer"
    )
    if (
        not (grid or sliders or ranking) or question.choices
        or not isinstance(dynamic, dict) or dynamic.get("Type") != "Dynamic"
        or dynamic.get("DynamicType") != "ChoiceGroup"
        or (not ranking and (
            set(dynamic) != {"Type", "DynamicType", "Locator"}
            or raw.get("Randomization") or raw.get("DisplayLogic")
        ))
        or any(raw.get(k) for k in (
            "Choices", "ChoiceOrder", "ChoiceDisplayLogic", "AnswerDisplayLogic", "Language",
            "DynamicChoicesData", "DynamicAnswers", "DynamicAnswersData", "CarryForwardChoices",
            "SkipLogic", "DefaultChoices", "ChoiceRandomization",
            "GradingData", "ChoiceGroups",
        ))
    ):
        return None
    match = re.fullmatch(
        r"q://([^/{}]+)/ChoiceGroup/(Selected|Unselected)ChoicesForAnswer/([0-9]+)",
        str(dynamic.get("Locator")),
    )
    if not match:
        return None
    source, operation, column = match.groups()
    if source not in rows or source not in guards or guards[source] != guard:
        return None
    parent, items = rows[source]
    definition = compiler.raw[source]
    if (
        parent.type != "matrix_single" or len(items) != 1 or items[0].question_type != "matrix"
        or (not (ranking and operation == "Selected") and (
            items[0].allow_partial or not parent.validation or not parent.validation.force_response
        ))
        or any(definition.get(k) for k in ("DisplayLogic", "SkipLogic", "Language", "InPageDisplayLogic"))
        or any(not re.fullmatch(r"[0-9]+", c.id) for c in parent.choices)
    ):
        return None
    selection = matrix_sources(parent, items, definition).get(
        (source, "ChoiceGroup/SelectedChoicesForAnswer", column)
    )
    ids = [row.id for row in parent.choices]
    if (
        not selection or not isinstance(definition.get("ChoiceOrder"), list)
        or ids != list(map(str, definition["ChoiceOrder"]))
        or set(ids) != set(definition["Choices"]) or len(ids) != len(set(ids))
        or (ranking and raw.get("RecodeValues") and raw["RecodeValues"] != {
            "x" + cid: str(i) for i, cid in enumerate(ids, 1)
        })
    ):
        return None

    # The skip evaluator parses a quoted template as a Python string first.
    def literal(value):
        return json.dumps(value, ensure_ascii=False).replace("'", "\\u0027")

    answer = selection.name + ".answer"
    tests = {}
    keys = {k: ("x" if sliders or ranking else "row_") + k for k in ids}
    op = "==" if operation == "Selected" else "!="
    for c, label in zip(parent.choices, selection.rows, strict=True):
        cell = f"{answer}[{literal(label)}]"
        tests[keys[c.id]] = (
            f"({cell} is string and {cell} | length > 0 and {cell} {op} {literal(selection.column)})"
        )
    valid = f"{selection.name} is defined and {answer} is mapping"
    conditions = {k: f"({valid} and {v})" for k, v in tests.items()}
    empty = "'{{ " + valid + " and (" + " or ".join(tests.values()) + ") }}' != 'True'"
    local = dict(raw, DynamicChoices=None, Choices=definition["Choices"], ChoiceOrder=definition["ChoiceOrder"])
    receipt = dict(source_id=source, answer_id=column, selected=operation == "Selected", rows=keys)
    if sliders or ranking:
        choices = [replace(c, id=keys[c.id]) for c in parent.choices]
        local["Choices"] = {"x" + k: v for k, v in definition["Choices"].items()}
        local["ChoiceOrder"] = [c.id for c in choices]
        return replace(question, choices=choices), local, conditions, empty if ranking else None, receipt
    return replace(question, choices=parent.choices), local, conditions, empty, receipt


def matrix_default(question, raw):
    """Resolve a uniform single-choice grid default by source column ID."""
    defaults = raw.get("DefaultChoices")
    if (
        question.type != "matrix_single" or raw.get("Selector") != "Likert"
        or raw.get("SubSelector") != "SingleAnswer" or not isinstance(defaults, dict)
        or not defaults or set(defaults) != {row.id for row in question.choices}
        or any(raw.get(key) for key in (
            "DynamicChoices", "DynamicChoicesData", "DynamicAnswers", "DynamicAnswersData",
            "ChoiceDisplayLogic", "AnswerDisplayLogic",
        ))
    ):
        return None
    for column in question.scale:
        expected = {column.id: {"Selected": True}}
        if all(row == expected and row[column.id]["Selected"] is True for row in defaults.values()):
            label = display(column.text)
            if label and not any(c in label for c in "{}") and labels(question.scale).count(label) == 1:
                return label
    return None


def budget_entry_choices(q, raw):
    """Only pair optional single-line inputs on fixed, fully identified budgets."""
    settings = q.validation.raw if q.validation else None
    if (
        raw.get("QuestionType") != "CS"
        or (raw.get("SubSelector") != "TX" and raw.get("Selector") != "HSLIDER")
        or not isinstance(settings, dict) or settings.get("Type") != "ChoicesTotal"
        or not isinstance(raw.get("Choices"), dict)
        or {c.id for c in q.choices} != set(raw["Choices"])
        or len(q.choices) != len(raw["Choices"])
        or any(token in str(c.text) for c in q.choices for token in ("${", "$e{", "{{", "{%", "{#"))
        or any(re.search(r"<(?:img|video|audio|script|iframe)\b", str(c.text), re.I) for c in q.choices)
    ):
        return {}
    rows = entry_choices(q, raw)
    return rows if all(simple_write_in(r) for r in rows.values()) else {}


def simple_write_in(row):
    return (
        not flagged(row.get("TextEntryForceResponse"))
        and row.get("TextEntryValidation") in (None, "", "None")
        and row.get("TextEntryType") in (None, "", "SingleLine")
    )


def entry_choices(q, raw):
    if raw.get("QuestionType") not in ("Matrix", "CS") or not isinstance(raw.get("Choices"), dict):
        return {}
    return {
        choice.id: row
        for choice in q.choices
        if isinstance(row := raw["Choices"].get(choice.id), dict)
        and flagged(row.get("TextEntry"))
    }


def entry_visibility(compiler, q, raw, *, prior_choice=None):
    """Use the same submitted selection for row visibility and page skips."""
    rows = {}
    rules = {}
    if q.type != "side_by_side" and (
        raw.get("Selector") != "Likert" or raw.get("SubSelector") not in ("DL", "SingleAnswer")
    ):
        return rows, rules

    operators = ("Selected", "NotSelected") if prior_choice else ("Selected",)

    def selection(test, *, template):
        qid = test.get("QuestionID")
        if not isinstance(qid, str):
            return None
        source = prior_choice(qid) if prior_choice else compiler.earlier_answers.get(qid)
        if prior_choice and (
            test.get("Type") != "Expression" or test.get("RightOperand") not in (None, "")
        ):
            return None
        locator = test.get("ChoiceLocator")
        if (
            not source
            or len(source[1]) != 1
            or compiler.question_placements[qid] != 1
            or (source[1][0].question_type not in ("checkbox", "multiple_choice")
                and not (q.type == "side_by_side" and source[1][0].question_type == "multiple_choice_with_other"))
            or test.get("LogicType") != "Question"
            or test.get("Operator") not in operators
            or not isinstance(locator, str)
            or not locator.startswith(f"q://{qid}/SelectableChoice/")
            or not compiler.valid_entry_locator(test, qid, locator)
        ):
            return None
        rule = compiler.answer_test(test, source, allow_missing=bool(prior_choice and not template))
        if not template or not rule:
            return rule
        # The rule renderer supplies Python literals. The item template
        # evaluates the same expression on the raw answer instead.
        name = source[1][0].question_name
        token = "{{ " + name + ".answer }}"
        if rule.count(token) != 1:
            return None
        expression = rule.replace(token, name + ".answer")
        if any(mark in expression for mark in ("{{", "}}", "{%", "{#")):
            return None
        return f"({name} is defined and {expression})"

    for choice in q.choices:
        definition = raw["Choices"].get(choice.id)
        if not isinstance(definition, dict) or not choice.id.isdigit():
            return {}, {}
        logic = definition.get("DisplayLogic")
        if not logic:
            continue
        condition = boolean_expression(logic, lambda t: selection(t, template=True))
        rule = boolean_expression(logic, lambda t: selection(t, template=False))
        if not condition or not rule:
            return {}, {}
        rows["row_" + choice.id] = condition
        rules[choice.id] = rule
    return rows, rules


def bind_entries(compiler, q, raw, rows, items, visibility, *, drawn):
    """Return source ID -> native text question. Leave ambiguous bindings visible for review."""
    if not rows:
        return {}
    if (
        raw.get("Selector") == "CS" and raw.get("SubSelector") == "WVTB"
        and items and len(items) == len(q.choices)
        and all(item.question_name in compiler.numeric_row_settings for item in items)
        and set(rows) == {q.choices[-1].id} and simple_write_in(rows[q.choices[-1].id])
        and not visibility
    ):
        # The numerical group has no option slots. Follow its final field
        # immediately with the optional description on the same page.
        cid = q.choices[-1].id
        owner = items[-1].question_name
        name = make_name(f"{owner}_text", q.id, compiler.names)
        label = compiler.numeric_row_settings[owner]["format"]["label"]
        inputs = {cid: QuestionFreeText(question_name=name, question_text=f"Text entry for {label}")}
        compiler.matrix_settings[name] = {"optional": True}
        compiler.matrix_inputs[owner] = inputs
        return inputs
    budget = len(items) == 1 and items[0].question_type == "budget"
    feature = "BudgetTextEntry" if budget else "MatrixTextEntry"
    if (
        drawn
        or len(items) != 1
        or not (budget or (
            items[0].question_type in ("matrix", "checkbox_matrix")
            and (
                (raw.get("Selector") == "Likert"
                 and raw.get("SubSelector") in ("SingleAnswer", "MultipleAnswer", "DL"))
                or (raw.get("QuestionType") == "SBS" and raw.get("Selector") == "SBSMatrix"
                    and items[0].question_name in compiler.side_by_side)
            )
        ))
        or any(
            raw.get(k)
            for k in ("DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic")
        )
        or (
            not visibility
            and any(
                isinstance(c, dict) and c.get("DisplayLogic")
                for c in raw["Choices"].values()
            )
        )
        or not all(simple_write_in(row) for row in rows.values())
    ):
        compiler.report(q.id, feature, "row inputs require review")
        return {}
    owner = items[0]
    names = labels(q.choices)
    keys = ["row_" + c.id for c in q.choices] if visibility else names
    if budget:
        if owner.option_labels:
            keys = ["choice_" + c.id for c in q.choices]
        actual = owner.question_options
    else:
        actual = owner.item_labels if visibility else owner.question_items
    if (
        not isinstance(actual, (list, dict))
        or set(actual) != set(keys)
        or len(set(keys)) != len(keys)
        or len(set(c.id for c in q.choices)) != len(keys)
        or any(mark in name for name in names for mark in ("{{", "{%", "{#", "${"))
    ):
        compiler.report(
            q.id,
            feature,
            "could not identify the row for each text input",
        )
        return {}
    inputs = {}
    mapping = {}
    for choice, key, label in zip(q.choices, keys, names):
        if choice.id not in rows:
            continue
        name = make_name(
            f"{owner.question_name}_text_{choice.id}", q.id, compiler.names
        )
        inputs[choice.id] = QuestionFreeText(
            question_name=name, question_text=f"Text entry for {label}"
        )
        mapping[key] = name
        compiler.matrix_settings[name] = {"optional": True}
        if choice.id in visibility:
            compiler.rules.append((name, f"not ({visibility[choice.id]})"))
    settings = compiler.matrix_settings.setdefault(owner.question_name, {})
    settings["row_text_questions"] = mapping
    if (budget and owner.question_name in compiler.optional_budgets) or (
        q.validation and (q.validation.raw or {}).get("ForceResponse") == "OFF"
    ):
        settings["optional"] = True
    compiler.matrix_inputs[owner.question_name] = inputs
    return inputs


def matrix_complement_source(raw):
    """Optional checkbox drawn from unanswered rows of an earlier question."""
    from .choices import _choice_group_source

    if (raw.get("QuestionType") != "MC" or raw.get("Selector") not in ("MACOL", "MAVR", "MAHR")
            or not raw.get("DynamicChoices") or raw.get("RecodeValues") or raw.get("ChoiceDataExportTags")):
        return None
    validation = raw.get("Validation")
    if not isinstance(validation, dict) or set(validation) != {"Settings"}:
        return None
    settings = validation["Settings"]
    if (not isinstance(settings, dict) or settings.get("Type") != "None"
            or settings.get("ForceResponse") != "OFF"
            or any(not re.fullmatch("[0-9]+", str(settings[k]))
                   for k in ("MinChoices", "MaxChoices") if k in settings)):
        return None
    # Inactive min/max metadata is not a choice-count validator. The
    # layout and display test depend on the actual parent and are read below.
    current = {k: v for k, v in settings.items() if k not in ("MinChoices", "MaxChoices")}
    return _choice_group_source(dict(raw, DisplayLogic=None, Randomization=None,
                                     Validation={"Settings": current}), "UnselectedChoices")


def _unselected_order(raw, keys):
    from .choices import simple_order

    order = raw.get("Randomization")
    if not order or simple_order(order, "None"):
        return keys, [], False
    if simple_order(order, "All"):
        return keys, [], True
    slots = unselected_slots(order)
    if not slots:
        return None
    ids, size = slots
    # Discard retired IDs only when every current row has a unique slot.
    if set(keys) - set(ids):
        return None
    return ([k for k in ids if k in keys], [k for k in ids[size:] if k in keys], True)


def unselected_slots(order):
    """Read the shuffled pool and fixed tail, including retired row IDs."""
    if (not isinstance(order, dict) or order.get("Type") != "Advanced"
            or order.keys() - {"Advanced", "Type", "EvenPresentation", "TotalRandSubset"}
            or order.get("EvenPresentation") or order.get("TotalRandSubset")):
        return None
    layout = order.get("Advanced")
    if (not isinstance(layout, dict)
            or any(v for k, v in layout.items() if k not in ("RandomizeAll", "FixedOrder"))):
        return None
    pool, slots = layout.get("RandomizeAll"), layout.get("FixedOrder")
    if (not isinstance(pool, list) or not isinstance(slots, list) or not pool
            or slots[:len(pool)] != ["{~Randomized~}"] * len(pool)):
        return None
    ids = pool + slots[len(pool):]
    if not all(re.fullmatch(r"x?[0-9]+", str(k)) for k in ids):
        return None
    if len({str(k).startswith("x") for k in ids}) != 1:
        return None
    ids = ["x" + str(k).removeprefix("x") for k in ids]
    if len(ids) != len(set(ids)):
        return None
    return ids, len(pool)


def matrix_complement(compiler, raw, rows, guards, guard, page):
    """Filter before applying a deferred choice shuffle, preserving the fixed tail."""
    source = matrix_complement_source(raw)
    if (not source or source not in rows or source in page or source not in guards
            or guards[source] != guard or compiler.question_placements[source] != 1):
        return None
    parent, items = rows[source]
    if (len(items) != 1 or items[0].question_type not in ("matrix", "checkbox_matrix")
            or compiler.raw[source].get("Selector") != "Likert"
            or any(compiler.raw[source].get(k) for k in ("ChoiceDisplayLogic", "DynamicChoices", "DynamicAnswers"))
            or not isinstance(items[0].question_items, list)
            or any(not re.fullmatch("[0-9]+", c.id) for c in parent.choices)):
        return None
    options = dict(zip(("x" + c.id for c in parent.choices), labels(parent.choices), strict=True))
    if (set(options.values()) != set(items[0].question_items) or len(set(options.values())) != len(options)
            or any(not s or re.search(r"[{}]", s) for s in options.values())):
        return None
    order = _unselected_order(raw, list(options))
    if not order:
        return None
    keys, pins, shuffle = order
    name = items[0].question_name

    def cell(key):
        label = json.dumps(options[key], ensure_ascii=False).replace("'", "\\u0027")
        return f"({name}.answer[{label}] | default(none))"

    count = "([" + ", ".join(map(cell, keys)) + "] | select | list | length)"

    def selected(test):
        op = {"GreaterThan": ">", "EqualTo": "=="}.get(str(test.get("Operator")))
        value = str(test.get("RightOperand"))
        loc = f"q://{source}/SelectedChoicesCount"
        if (op and re.fullmatch("[0-9]{1,5}", value) and test.get("QuestionID") == source
                and test.get("QuestionIDFromLocator", source) == source
                and test.get("QuestionIsInLoop") in ("no", None)
                and test.get("LogicType") == "Question" and test.get("Type") == "Expression"
                and test.get("ChoiceLocator") == loc == test.get("LeftOperand")):
            return f"{count} {op} {int(value)}"
        return None

    condition = f"{name} is defined and {name}.answer is mapping and {count} < {len(keys)}"
    if raw.get("DisplayLogic"):
        test = boolean_expression(raw["DisplayLogic"], selected)
        if not test:
            return None
        condition += f" and ({test})"
    terms = [f"([] if {cell(k)} else ['{k}'])" for k in keys]
    binding = dict(source_id=source, matrix_question=name, keys=keys, pins=pins, shuffle=shuffle)
    return binding, dict(question_options="{{ " + " + ".join(terms) + " }}", option_labels=options), (
        "'{{ " + condition + " }}' == 'True'"
    )


def import_question_pair(source, target):
    """Build a separate two-page survey from a question and a restored follow-up."""
    from .importer import import_qsf

    qid = target["QuestionID"]
    block = {
        "Type": "Standard", "ID": "BL_restored",
        "BlockElements": [
            {"Type": "Question", "QuestionID": source["QuestionID"]},
            {"Type": "Page Break"},
            {"Type": "Question", "QuestionID": qid},
        ],
    }
    return import_qsf({
        "SurveyEntry": {},
        "SurveyElements": [
            {"Element": "SQ", "PrimaryAttribute": source["QuestionID"], "Payload": source},
            {"Element": "SQ", "PrimaryAttribute": qid, "Payload": target},
            {"Element": "BL", "Payload": [block]},
            {"Element": "FL", "Payload": {"Type": "Root", "Flow": [
                {"Type": "Block", "ID": block["ID"]},
            ]}},
        ],
    })
