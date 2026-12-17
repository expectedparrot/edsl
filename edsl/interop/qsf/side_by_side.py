"""Translate Qualtrics side-by-side columns, response domains and export identities."""

import re

from ...questions import QuestionMatrix, QuestionSideBySide
from ...surveys.qsf_parser import Choice, QSFParser
from .choices import simple_order
from .logic import boolean_expression
from .matrix_entries import entry_visibility, simple_write_in
from .piping import pipe_field_labels
from .questions import display, labels


def table_visibility(compiler, q, raw, prior_choice):
    """Compile complete row predicates and a matching all-hidden skip."""
    choices = raw.get("Choices")
    if not isinstance(choices, dict) or not any(
        isinstance(c, dict) and c.get("DisplayLogic") for c in choices.values()
    ):
        return None
    if any(not isinstance(k, str) or not k.isdigit() or not isinstance(v, dict)
           for k, v in choices.items()):
        return None
    conditions, rules = entry_visibility(compiler, q, raw, prior_choice=prior_choice)
    if not conditions:
        # An optional external field can gate a row even in a static loop.
        # Require an exact, immutable entry binding for the entire predicate.
        def field(term):
            key = term.get("LeftOperand")
            if (
                term.get("LogicType") != "EmbeddedField" or not isinstance(key, str)
                or term.get("Type") != "Expression" or term.get("RightOperand") not in (None, "")
                or term.get("Operator") not in ("Empty", "NotEmpty")
                or key not in compiler.recipient_fields or key not in compiler.fields
                or compiler.writer_spellings[key.casefold()] > 1
            ):
                return None
            return compiler.condition_test(term, flow_branch=True)

        for choice in q.choices:
            logic = choices[choice.id].get("DisplayLogic")
            if not logic:
                continue
            rule = boolean_expression(logic, field)
            if not rule:
                return None
            rules[choice.id] = rule
            conditions["row_" + choice.id] = re.sub(
                r"\{\{ (\w+\.answer) \}\}", r"\1", rule
            )
            if any(mark in conditions["row_" + choice.id] for mark in ("{{", "}}", "{%", "{#")):
                return None
    if not conditions:
        return None
    empty = None
    if len(conditions) == len(q.choices):
        empty = "not (" + " or ".join(f"({r})" for r in rules.values()) + ")"
    return conditions, empty


def table_write_ins(q, raw):
    """Separate optional row descriptions from a single static radio scale."""
    columns = raw.get("AdditionalQuestions")
    rows = raw.get("Choices")
    if (not isinstance(columns, dict) or len(columns) != 1 or not isinstance(rows, dict)
            or not rows or any(not isinstance(row, dict) for row in rows.values())
            or set(rows) != {c.id for c in q.choices}):
        return raw, {}
    column, = columns.values()
    if (not isinstance(column, dict) or column.get("Selector") != "Likert"
            or any(re.search(r"<img\b", str(x.get("QuestionText", "")), re.I) for x in (raw, column))
            or column.get("SubSelector") not in ("SingleAnswer", "DL")
            or column.get("Choices") != rows or any(row.get("DisplayLogic") for row in rows.values())):
        return raw, {}
    entries = {k: row for k, row in rows.items() if row.get("TextEntry") in (True, "true")}
    if not entries or any(not simple_write_in(row) for row in entries.values()):
        return raw, {}
    if any(re.search(r"[{}]|<img\b", str(c.text), re.I) for c in q.choices):
        return raw, {}
    cleaned = {
        k: {key: value for key, value in row.items() if key != "TextEntry"} if k in entries else row
        for k, row in rows.items()
    }
    return dict(raw, Choices=cleaned, AdditionalQuestions={
        key: dict(c, Choices=cleaned) for key, c in columns.items()
    }), entries


def archived_row_translations(raw, language):
    """Retain alternate row captions separately from the primary archived form."""
    variants = raw.get("Language")
    rows = raw.get("Choices")
    if not isinstance(language, str) or not language or not isinstance(rows, dict) or not isinstance(variants, dict) or not variants:
        return None
    for locale, variant in variants.items():
        if (not isinstance(locale, str) or not locale or locale.casefold() == language.casefold()
                or not isinstance(variant, dict) or set(variant) != {"Choices"}
                or not isinstance(variant["Choices"], dict) or not variant["Choices"]
                or not variant["Choices"].keys() <= rows.keys()):
            return None
        for row in variant["Choices"].values():
            if (not isinstance(row, dict) or set(row) != {"Display"}
                    or not isinstance(row["Display"], str) or not display(row["Display"])
                    or re.search(r"[{}<>]", row["Display"])):
                return None
    return variants


def _static_axis(values, order):
    if not isinstance(values, dict) or not values:
        raise ValueError("Side-by-side row and answer definitions must be nonempty")
    ids = list(values) if order is None else [str(i) for i in order]
    if len(ids) != len(values) or set(ids) != set(values):
        raise ValueError("Side-by-side order does not cover each definition once")
    for definition in values.values():
        if not isinstance(definition, dict) or set(definition) != {"Display"}:
            raise ValueError("Customized side-by-side row or answer requires review")
    return ids


def _settings(raw, *, numeric_entry=False):
    validation = raw.get("Validation") or {}
    if not isinstance(validation, dict) or validation.keys() - {"Settings"}:
        raise ValueError("Unrecognized side-by-side validation")
    settings = validation.get("Settings") or {}
    if (
        numeric_entry
        and isinstance(settings, dict)
        and settings.get("Type") == "ContentType"
        and settings.get("ContentType") == "ValidNumber"
    ):
        settings = {
            k: v for k, v in settings.items() if k not in ("Type", "ContentType")
        }
    if (
        not isinstance(settings, dict)
        or settings.keys() - {"ForceResponse", "ForceResponseType", "Type"}
        or settings.get("Type") not in (None, "None")
        or settings.get("ForceResponse") not in (None, "ON", "OFF", "RequestResponse")
        or settings.get("ForceResponseType")
        not in (None, "ON", "OFF", "RequestResponse")
    ):
        raise ValueError("Custom side-by-side validation requires review")
    return settings


def _bound_headings(columns, compiler):
    """Resolve only guaranteed assignments, checking all headings as one tuple."""
    headings = [
        Choice(id=key, text=column.get("QuestionText") or "", order=index)
        for index, (key, column) in enumerate(columns.items())
    ]
    if any(
        token in text for heading in headings
        for text in (heading.text, display(heading.text))
        for token in ("{{", "{%", "{#")
    ):
        raise ValueError("Authored table templates require review")
    if not compiler or not any("${e://Field/" in h.text for h in headings):
        return {}
    bound = pipe_field_labels(
        headings, compiler.fields, compiler.guaranteed_field_domains, compiler.assigned_rows
    )
    if bound is headings or any(
        re.search(r"<(?:script|style|iframe|video|audio|object|embed|svg)\b", h.text, re.I)
        for h in headings
    ):
        raise ValueError("Side-by-side headings need distinct, guaranteed field values")
    return {h.id: display(h.text) for h in bound}


# Only templates generated by field and submitted-text bindings.
_ROW_VALUE = re.compile(
    r"\{\{ (?:\w+\.answer|\((\w+)\.answer if \1 is defined and \1\.answer is string else ''\))"
    r" \| verbatim \}\}"
)


def graded_column(raw):
    """Validate the two representations of a single scored radio column.

    The parent addresses (ChoiceID, AnswerID, SeriesID) as (row, column,
    option). The child addresses (ChoiceID, AnswerID) as (row, option).
    Index and array order are editor details. Never add both copies.
    """
    columns = raw["AdditionalQuestions"]
    if len(columns) != 1:
        raise ValueError("Graded side-by-side tables need one response column")
    key, column = next(iter(columns.items()))
    if column.get("Selector") != "Likert" or column.get("SubSelector") not in ("SingleAnswer", "DL"):
        raise ValueError("Graded side-by-side tables need a single answer per row")
    choices, answers = raw["Choices"], column.get("Answers")
    order = _static_axis(answers, column.get("AnswerOrder"))

    def weights(source, parent):
        cells = source.get("GradingData")
        if not cells or not isinstance(cells, list):
            raise ValueError("Missing side-by-side grading table")
        result = {}
        allowed = {"ChoiceID", "AnswerID", "Grades", "index"}
        if parent:
            allowed.add("SeriesID")
        for cell in cells:
            if not isinstance(cell, dict) or cell.keys() - allowed:
                raise ValueError("Unexpected side-by-side grading metadata")
            row = str(cell.get("ChoiceID"))
            option = str(cell.get("SeriesID" if parent else "AnswerID"))
            grades = cell.get("Grades")
            if (
                (parent and str(cell.get("AnswerID")) != key)
                or row not in choices or option not in answers or (row, option) in result
                or not isinstance(grades, dict) or not grades
                or not all(isinstance(k, str) and re.fullmatch(r"SC_[A-Za-z0-9_]+", k)
                           and re.fullmatch(r"-?[0-9]{1,12}", str(v)) for k, v in grades.items())
            ):
                raise ValueError("Invalid side-by-side score cell")
            result[row, option] = {k: int(v) for k, v in grades.items()}
        return result

    if weights(raw, True) != weights(column, False):
        raise ValueError("Side-by-side parent and column grades disagree")
    return column, order


def _column(q, raw, column_id, column, notes, row_ids, bound_heading):
    if (
        not isinstance(column, dict)
        or column.get("QuestionType") != "Matrix"
        or column.get("Choices") != raw.get("Choices")
        or column.get("QuestionID") != f"{q.id}#{column_id}"
    ):
        raise ValueError(
            "Side-by-side column has an unsupported response type or row binding"
        )

    kinds = {
        ("Likert", "SingleAnswer"): "radio",
        ("Likert", "DL"): "dropdown",
        ("Likert", "MultipleAnswer"): "checkbox",
        ("TE", "Short"): "text",
        ("TE", "Medium"): "text",
        ("TE", "Long"): "text",
        ("TE", "Essay"): "text",
    }
    kind = kinds.get((column.get("Selector"), column.get("SubSelector")))
    if kind is None:
        raise ValueError("Unrecognized side-by-side column response type")
    parent_settings, child_settings = (
        _settings(raw),
        _settings(column, numeric_entry=kind == "text"),
    )
    if (
        kind == "text"
        and ((column.get("Validation") or {}).get("Settings") or {}).get("ContentType")
        == "ValidNumber"
    ):
        kind = "number"

    for item in (raw, column):
        if any(
            item.get(k)
            for k in (
                "QuestionJS",
                "DynamicAnswers",
                "DynamicAnswersData",
                "DynamicChoices",
                "DynamicChoicesData",
                "DefaultChoices",
                "ChoiceDisplayLogic",
                "Language",
                "AnswerRandomization",
            )
        ):
            raise ValueError("Customized side-by-side behavior requires review")
    if any(
        column.get(k)
        for k in ("DisplayLogic", "SkipLogic", "InPageDisplayLogic", "Randomization")
    ):
        raise ValueError("Customized side-by-side column routing requires review")
    if (
        column.get("ChoiceOrder") is not None
        and _static_axis(column["Choices"], column["ChoiceOrder"]) != row_ids
    ):
        raise ValueError("Side-by-side column specifies a different row order")
    answers = column.get("Answers")
    order = _static_axis(answers, column.get("AnswerOrder"))
    recodes = column.get("RecodeValues") or {}
    if not isinstance(recodes, dict) or recodes.keys() - set(order):
        raise ValueError("Side-by-side answer recodes do not match the source scale")
    choices = QSFParser._normalize_choice_dict(answers, order, recodes, {})
    scale = labels(choices)
    rows = labels(q.choices)
    header = column.get("QuestionText") or ""
    source_text = " ".join(
        [
            header if bound_heading is None else "",
            *(v["Display"] for v in answers.values()),
            *(_ROW_VALUE.sub("", c.text) for c in q.choices),
        ]
    )
    if (
        "${" in q.raw_text
        or any(t in source_text for t in ("${", "{{", "{%", "{#"))
        or re.search(
            r"<(?:img|iframe|video|audio|object|embed|script)\b",
            source_text + " " + q.raw_text,
            re.I,
        )
    ):
        raise ValueError("Dynamic or media-based side-by-side content requires review")
    if (
        parent_settings.get("ForceResponse") is not None
        and child_settings.get("ForceResponse") is not None
        and parent_settings["ForceResponse"] != child_settings["ForceResponse"]
    ):
        raise ValueError("Conflicting side-by-side response requirements need review")
    settings = {**parent_settings, **child_settings}
    request = (
        settings.get("ForceResponse") == "RequestResponse"
        or settings.get("ForceResponseType") == "RequestResponse"
    )
    definition = dict(
        key=column_id,
        label=display(header) if bound_heading is None else bound_heading,
        kind=kind,
        required=not request and settings.get("ForceResponse") == "ON",
    )
    if kind in ("text", "number"):
        definition["fields"] = [
            {"key": cid, "label": display(answers[cid]["Display"])} for cid in order
        ]
    else:
        definition["options"] = scale
    mapping = dict(
        column_id=column_id,
        qid=column["QuestionID"],
        export_tag=column.get("DataExportTag"),
        rows=dict(zip(row_ids, rows, strict=True)),
        choices=dict(zip(order, scale, strict=True)),
        recodes={c.id: c.recode if c.recode is not None else c.id for c in choices},
        row_export_tags=column.get("ChoiceDataExportTags")
        or raw.get("ChoiceDataExportTags")
        or {},
        variable_names=column.get("VariableNaming") or {},
        answer_export_tag=column.get("AnswerDataExportTag"),
    )
    return definition, mapping


def side_by_side_question(q, raw, name, notes, *, compiler=None, row_conditions=None):
    columns = raw.get("AdditionalQuestions")
    if (
        raw.get("Selector") != "SBSMatrix"
        or not isinstance(columns, dict)
        or not columns
        or not all(isinstance(column, dict) for column in columns.values())
        or str(raw.get("NumberOfQuestions")) != str(len(columns))
    ):
        raise ValueError("Side-by-side column count or layout requires review")
    policy = raw.get("Randomization")
    shuffled = simple_order(policy, "All")
    if policy and not (shuffled or simple_order(policy, "None")):
        raise ValueError("Side-by-side row selection requires review")
    picture = re.compile(r"<img\b[^>]*>", re.I)
    media = picture.search(q.raw_text) or any(
        picture.search(col.get("QuestionText") or "")
        for col in columns.values()
    )
    if media:
        if not compiler:
            raise ValueError("Side-by-side pictures require scenario files")
        from dataclasses import replace
        from .display_graphics import graphic_prompt

        # Stage all bindings until the entire table, including every scale, validates.
        fields = compiler.graphic_fields.copy()
        reserved = compiler.scenario_field_names | compiler.names
        prompt, nodes, css, _ = graphic_prompt(q.raw_text, name, compiler.graphics, fields, reserved)
        settings = {"prompt_content": nodes or ["Complete the table."]}
        native = [prompt or "Complete the table."]
        columns = columns.copy()
        for index, (key, column) in enumerate(columns.items()):
            header = column.get("QuestionText") or ""
            if not picture.search(header):
                continue
            # HTML fragment parsing ignores a stray closing div after
            # a lone void image. Never relax matching for nested markup.
            lone = re.fullmatch(r"\s*(<img\b[^>]*>)\s*</div>\s*", header, re.I)
            if lone:
                header = lone[1]
            caption, parts, rules, bound = graphic_prompt(
                header, name, compiler.graphics, fields, reserved,
                container=f".edsl-table-heading-{index}",
            )
            if not bound:
                raise ValueError("Missing side-by-side column picture")
            settings.setdefault("column_content", {})[key] = parts
            css += "\n" + rules
            label = display(picture.sub("", header)) or f"Column {key}"
            columns[key] = dict(column, QuestionText=label)
            native.append(f"Column {key}: {caption}")
        # Validate row and answer text as usual, without treating generated
        # references as authored templates. Only question_text carries files.
        q = replace(q, raw_text="\n".join(native))
    # Every nested column must describe precisely the same source rows.
    # ExclusiveAnswer on a statement is redundant for single-choice cells.
    choices = raw.get("Choices")
    if not isinstance(choices, dict) or any(c.get("Choices") != choices for c in columns.values()):
        raise ValueError("Inconsistent side-by-side statements")
    radio = all(
        c.get("Selector") == "Likert" and c.get("SubSelector") in ("SingleAnswer", "DL")
        for c in columns.values()
    )
    cleaned = {}
    for key, row in choices.items():
        if not isinstance(row, dict):
            raise ValueError("Invalid table statement")
        if any(token in display(row.get("Display", "")) for token in ("{{", "{%", "{#")):
            raise ValueError("Authored templates in table rows require review")
        cleaned[key] = dict(row)
        if radio and row.get("ExclusiveAnswer") is True:
            del cleaned[key]["ExclusiveAnswer"]
        if row_conditions and "row_" + key in row_conditions:
            cleaned[key].pop("DisplayLogic")
    raw = dict(raw, Choices=cleaned)
    columns = {key: dict(c, Choices=cleaned) for key, c in columns.items()}
    row_ids = _static_axis(raw["Choices"], raw.get("ChoiceOrder"))
    headings = _bound_headings(columns, compiler)
    definitions, mappings = zip(
        *(
            _column(q, raw, key, column, notes, row_ids, headings.get(key))
            for key, column in columns.items()
        )
    )
    graded = bool(raw.get("GradingData") or any(c.get("GradingData") for c in columns.values()))
    if graded:
        graded_column(raw)
        mappings[0]["score_categories"] = sorted({
            category for cell in raw["GradingData"] for category in cell["Grades"]
        })
    first = definitions[0]
    rows = list(mappings[0]["rows"].values())
    item_labels = None
    if row_conditions or any("{{" in text for text in rows):
        keys = ["row_" + key for key in row_ids]
        item_labels = dict(zip(keys, rows, strict=True))
        for mapping in mappings:
            mapping["rows"] = dict(zip(row_ids, keys, strict=True))
        rows = keys
        if row_conditions:
            entries = [
                f"{key!r} if {row_conditions[key]} else none" if key in row_conditions else repr(key)
                for key in keys
            ]
            rows = "{{ [" + ", ".join(entries) + "] | reject('none') | list }}"
    if (not media and not headings and not row_conditions and len(columns) == 1
            and first["kind"] in ("radio", "dropdown")
            and (not item_labels or any("${q://" in row["Display"] for row in cleaned.values()))):
        if first["kind"] == "dropdown":
            notes.append("Dropdown matrix rendered as a single-choice grid")
        prompt = "\n".join(filter(None, (display(q.raw_text), first["label"])))
        return QuestionMatrix(
            question_name=name,
            question_text=prompt or "Rate each item.",
            question_items=rows,
            item_labels=item_labels,
            question_options=first["options"],
            randomize_items=shuffled,
            allow_partial=not first["required"],
        ), mappings[0]
    if graded:
        raise ValueError("Graded rows require a static single-column matrix")
    table = QuestionSideBySide(
        question_name=name,
        question_text=q.raw_text if media else display(q.raw_text) or "Complete the table.",
        question_items=rows,
        question_columns=list(definitions),
        item_labels=item_labels,
        randomize_items=shuffled,
    )
    if media:
        compiler.graphic_fields.update(fields)
        for field, _ in fields.values():
            compiler.scenario_field_names.add(field)
            compiler.names.add(field)
        compiler.matrix_settings[name] = settings
        compiler.message_css[name] = css
    return table, {"columns": {m["column_id"]: m for m in mappings}}
