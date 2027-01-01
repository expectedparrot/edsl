"""Question metadata and analytical views for SQLite and DuckDB Results exports."""

from __future__ import annotations

import json
from collections.abc import Mapping

from .exposure_order import recorded_exposure, recorded_menu
from .relational_context import (
    Dimensions,
    Execution,
    _json,
    _text,
    evidence_names,
    write_tables,
)


# Each question_id denotes one version of the question, including option order.
# The response links a particular interview to the version it used.
_TABLES = {
    "questions": """
        question_id BIGINT PRIMARY KEY, result_set_id VARCHAR REFERENCES result_sets(result_set_id),
        question_name VARCHAR NOT NULL,
        question_type VARCHAR, question_text VARCHAR, question_options VARCHAR,
        option_labels VARCHAR, question_items VARCHAR, question_columns VARCHAR
    """,
    "question_options": """
        question_id BIGINT REFERENCES questions(question_id), position BIGINT,
        option VARCHAR, label VARCHAR, PRIMARY KEY (question_id, position)
    """,
    "responses": """
        interview_id BIGINT REFERENCES interviews(_id),
        question_id BIGINT REFERENCES questions(question_id),
        presented BOOLEAN, answer_json VARCHAR,
        PRIMARY KEY (interview_id, question_id)
    """,
    "response_items": """
        interview_id BIGINT, question_id BIGINT, position BIGINT, item VARCHAR,
        column_name VARCHAR, field_name VARCHAR, value VARCHAR, numeric_value DOUBLE,
        text VARCHAR, FOREIGN KEY (interview_id, question_id)
            REFERENCES responses(interview_id, question_id)
    """,
    "transcript_turns": """
        interview_id BIGINT, question_id BIGINT, turn BIGINT, speaker VARCHAR,
        text VARCHAR, stage VARCHAR, kind VARCHAR, round_number BIGINT, private_to VARCHAR,
        FOREIGN KEY (interview_id, question_id)
            REFERENCES responses(interview_id, question_id)
    """,
}

# SQLite and DuckDB have different JSON operators and casting rules. Extract
# typed facts once in Python and use the same portable SQL in both databases.
VIEWS = {
    "rankings": (
        "response_items",
        "position AS rank, value AS option, text AS choice_value",
        ("rank",),
    ),
    "selections": (
        "response_items",
        "position, value AS option",
        ("checkbox", "checkbox_with_other", "top_k"),
    ),
    "allocations": (
        "response_items",
        "position, item AS option, numeric_value AS allocation",
        ("budget", "demand", "distribution"),
    ),
    "matrix_responses": (
        "response_items",
        "item, column_name, field_name, position, value AS choice, numeric_value, text",
        ("matrix", "matrix_with_text", "checkbox_matrix", "side_by_side"),
    ),
    "interview_turns": (
        "transcript_turns",
        "turn, speaker, text, stage, kind, round_number, private_to",
        ("interview", "group_discussion"),
    ),
}


VIEW_NAMES = (*VIEWS, "inference_calls")


def _option(kind, value):
    # Match QuestionDemand's decoded labels for both raw and decoded answers.
    if kind == "demand" and isinstance(value, (int, float)):
        return f"${value:.2f}"
    return _text(value)


def _definition(result, name, question):
    saved = (result.get("question_to_attributes") or {}).get(name) or {}
    kind = saved.get("question_type") or getattr(question, "question_type", None)
    if kind != getattr(question, "question_type", None):
        question = None  # Same name in a different survey revision.

    def attribute(key):
        return saved.get(key, getattr(question, key, None))

    options = recorded_menu(result, name)
    if options is None:
        options = attribute("question_options")
    if kind == "demand" and options is None:
        options = attribute("prices")
    labels = attribute("option_labels") or {}
    definition = (
        name,
        kind,
        _text(attribute("question_text")),
        _json(options),
        _json(labels),
        _json(attribute("question_items")),
        _json(attribute("question_columns")),
    )
    if not isinstance(options, (list, tuple)):
        options = ()
    return definition, options, labels


def _item(position, value, *, item=None, column=None, field=None, text=None):
    number = value if type(value) in (int, float) else None
    return position, _text(item), column, field, _text(value), number, _text(text)


def _items(kind, answer, options):
    if kind in ("rank", "checkbox", "checkbox_with_other", "top_k"):
        values = {}
        if kind == "rank" and isinstance(answer, Mapping):
            values = answer.get("choice_values") or {}
            answer = answer.get("ranking")
        if isinstance(answer, (list, tuple)):
            for position, choice in enumerate(answer, 1):
                yield _item(position, choice, text=values.get(str(choice)))
    elif kind in ("budget", "demand", "distribution"):
        if isinstance(answer, Mapping):
            for position, (option, amount) in enumerate(answer.items(), 1):
                yield _item(position, amount, item=_option(kind, option))
        elif isinstance(answer, (list, tuple)):
            for index, entry in enumerate(answer):
                # Decoded budgets carry their own labels. Older/raw answers
                # can be positional, in the recorded menu order.
                if isinstance(entry, Mapping):
                    for option, amount in entry.items():
                        yield _item(index + 1, amount, item=_option(kind, option))
                else:
                    option = options[index] if len(options) == len(answer) else None
                    yield _item(index + 1, entry, item=_option(kind, option))
    elif kind in ("matrix", "matrix_with_text", "checkbox_matrix", "side_by_side"):
        if not isinstance(answer, Mapping):
            return
        for item, response in answer.items():
            if kind == "matrix_with_text" and isinstance(response, Mapping):
                yield _item(
                    1, response.get("choice"), item=item, text=response.get("text")
                )
                continue
            cells = (
                response
                if kind == "side_by_side" and isinstance(response, Mapping)
                else {None: response}
            )
            for column, cell in cells.items():
                if isinstance(cell, Mapping):
                    for field, value in cell.items():
                        yield _item(1, value, item=item, column=column, field=field)
                elif isinstance(cell, (list, tuple)):
                    for position, value in enumerate(cell, 1):
                        yield _item(position, value, item=item, column=column)
                else:
                    yield _item(1, cell, item=item, column=column)


def _turns(answer):
    if isinstance(answer, str):
        try:
            answer = json.loads(answer)
        except ValueError:
            return
    if isinstance(answer, Mapping):
        answer = [answer]
    if not isinstance(answer, (list, tuple)):
        return
    for number, message in enumerate(answer, 1):
        if not isinstance(message, Mapping):
            continue
        content = message.get("content", message.get("text"))
        if isinstance(content, list):
            texts = [
                block["text"]
                for block in content
                if isinstance(block, Mapping)
                and block.get("type") == "text"
                and isinstance(block.get("text"), str)
            ]
            content = "\n".join(texts) if texts else None
        yield (
            number,
            message.get("speaker") or message.get("role"),
            _text(content),
            message.get("stage"),
            message.get("kind"),
            message.get("round"),
            _json(message.get("private_to")),
        )


class Analysis:
    """Accumulate one set of facts per exported interview across all input sets."""

    def __init__(self):
        self.versions = {}
        self.tables = {name: [] for name in _TABLES}
        self.dimensions = Dimensions()
        self.execution = Execution()

    def add(self, interview_id, key, result, survey, selected, context):
        names = dict.fromkeys(result.answer)
        if selected is None:
            names.update(evidence_names(result))
        for name in names:
            if selected is not None and name not in selected:
                continue
            question = survey.get(name)
            definition, options, labels = _definition(result, name, question)
            kind = definition[1]
            version = (key, *definition)
            if version not in self.versions:
                question_id = self.versions[version] = len(self.versions) + 1
                self.tables["questions"].append((question_id, *version))
                for position, option in enumerate(options, 1):
                    label = labels.get(str(option))
                    if isinstance(option, (str, int, float)):
                        label = labels.get(option, label)
                    self.tables["question_options"].append(
                        (question_id, position, _option(kind, option), _text(label))
                    )
            ids = (interview_id, self.versions[version])
            if selected is None:
                override = getattr(question, "_model", None)
                model_id = context["model_id"]
                if override is not None and question.question_type == kind:
                    model_id = self.dimensions.model(key, override)
                self.execution.question(ids, key, result, name, model_id)
            if name not in result.answer:
                continue
            answer = result.answer[name]
            shown = recorded_exposure(result, name)["presented"]
            self.tables["responses"].append((*ids, shown, _json(answer)))
            if kind in ("interview", "group_discussion"):
                self.tables["transcript_turns"].extend(
                    (*ids, *turn) for turn in _turns(answer)
                )
            else:
                self.tables["response_items"].extend(
                    (*ids, *item) for item in _items(kind, answer, options)
                )

    def write(self, db, counts):
        write_tables(db, _TABLES, self.tables, counts)
        self.execution.write(db, counts)
        for name, (source, fields, kinds) in VIEWS.items():
            types = ", ".join(f"'{kind}'" for kind in kinds)
            db.execute(
                f"CREATE VIEW {name} AS SELECT result_set_id, interview_id, question_id, question_name, "
                f"question_type, {fields} FROM {source} JOIN questions USING (question_id) "
                f"WHERE question_type IN ({types})"
            )
