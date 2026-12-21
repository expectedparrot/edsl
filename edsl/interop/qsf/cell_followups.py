"""Follow-up tables whose rows depend on cells submitted in earlier grids."""

from dataclasses import dataclass
import re

from ...questions import QuestionSideBySide
from .choices import simple_order
from .logic import boolean_expression
from .matrix_entries import submitted_cell_test
from .questions import display


@dataclass
class CellFollowup:
    conditions: dict
    sources: dict
    cells: dict
    empty: str | None
    entry_kind: str | None

    def binding(self):
        return dict(sources=self.sources, cells=self.cells, skip_if_empty=self.empty,
                    column="entry" if self.entry_kind else None, entry_kind=self.entry_kind)


def _entry_kind(q, raw):
    validation = raw.get("Validation")
    if not isinstance(validation, dict) or validation.keys() - {"Settings"} or not q.validation:
        return None
    settings = validation.get("Settings")
    if not isinstance(settings, dict):
        return None
    if settings.get("Type") == "ContentType" and settings.get("ContentType") == "ValidNumber":
        kind = "number"
    elif settings.get("Type") == "None" and not settings.keys() - {
        "Type", "ForceResponse", "ForceResponseType",
    }:
        kind = "text"
    else:
        return None
    if (
        raw.get("QuestionType") == "Matrix" and raw.get("Selector") == "TE"
        and raw.get("SubSelector") in ("Short", "Medium", "Long")
        and not settings.keys() - {
            "Type", "ContentType", "ForceResponse", "ForceResponseType",
            "ValidDateType", "ValidPhoneType", "ValidZipType",
        }
        and settings.get("ForceResponse") in (None, "OFF", "ON", "RequestResponse")
        and settings.get("ForceResponseType") in (None, "OFF", "ON", "RequestResponse")
        and isinstance(raw.get("Answers"), dict) and q.scale
        and len(q.scale) == len(raw["Answers"])
        and all(isinstance(a, dict) and set(a) == {"Display"} for a in raw["Answers"].values())
        and {c.id for c in q.scale} == set(raw["Answers"])
        and all(re.fullmatch(r"[0-9]+", c.id) for c in q.scale)
        and all(display(c.text) for c in q.choices)
        and all(not raw.get(k) for k in ("Language", "AnswerDisplayLogic", "DefaultAnswers"))
        and not re.search(r"\$\{|\{[\{%#]|<(?:img|iframe|video|audio|object|embed|script)\b",
                          " ".join(str(c.text) for c in q.choices + q.scale) + q.raw_text, re.I)
    ):
        return kind
    return None


def cell_followup(compiler, q, raw, prior, *, archived=None, submitted=None):
    """Bind only complete mappings. Never use positions in either shuffled axis."""
    choices = raw.get("Choices")
    if (raw.get("QuestionType") not in ("Matrix", "SBS")
            or not isinstance(choices, dict) or not choices
            or not any(isinstance(c, dict) and c.get("DisplayLogic") for c in choices.values())
            or not compiler.closed_inventory or compiler.scripted
            or any(raw.get(k) for k in (
                "QuestionJS", "DefaultChoices", "ChoiceDisplayLogic", "DynamicChoices",
                "DynamicChoicesData", "DynamicAnswers", "DynamicAnswersData", "GradingData",
                "SkipLogic", "AnswerRandomization", "ChoiceRandomization", "CarryForwardChoices",
            ))
            or raw.get("Randomization") and not any(
                simple_order(raw["Randomization"], k) for k in ("All", "None")
            )):
        return None
    entry_kind = _entry_kind(q, raw) if raw.get("QuestionType") == "Matrix" else None
    if not (q.type == "side_by_side" or entry_kind):
        return None
    if (len(q.choices) != len(choices) or set(choices) != {c.id for c in q.choices}
            or any(not re.fullmatch(r"[0-9]+", k) or not isinstance(c, dict)
                   or c.keys() - {"Display", "DisplayLogic"} for k, c in choices.items())):
        return None

    sources, cells, conditions = {}, {}, {}
    # A full block shuffle changes which page comes first inside the draw.
    # Its pages have all been submitted before a subsequent sibling draw.
    grids = {
        source: answer for block, _, _, rows, eligibility, _ in compiler.occurrences
        if prior is None or block.id in prior
        for source, answer in rows.items()
        if source not in eligibility and compiler.question_placements[source] == 1
        and source in compiler.earlier_answers
        and (source in compiler.shuffled_sources or (
            compiler.exposure_blocks.get(source) == block.id
            and source in compiler.flow_exposures and not compiler.flow_exposures[source][0]
        ))
    }
    if archived:
        grids.update(archived)
    if submitted:
        grids.update(submitted)

    def selected(test):
        src, path = test.get("QuestionID"), test.get("ChoiceLocator")
        if (not isinstance(src, str) or src not in grids or src in compiler.duplicate_qids
                or test.get("Type") != "Expression" or test.get("LogicType") != "Question"
                or test.get("QuestionIsInLoop") not in (None, "no")
                or test.get("QuestionIDFromLocator", src) != src
                or test.get("Operator") != "Selected" or test.get("LeftOperand") != path
                or not isinstance(path, str)
                or not re.fullmatch(rf"q://{re.escape(src)}/SelectableChoice/\d+/\d+", path)
                or test.keys() - {"Type", "LogicType", "QuestionID", "QuestionIDFromLocator",
                                  "QuestionIsInLoop", "Operator", "ChoiceLocator", "LeftOperand",
                                  "Description"}):
            return None
        question, items = grids[src]
        if (len(items) != 1 or items[0].question_type not in ("matrix", "checkbox_matrix")
                or not isinstance(items[0].question_items, list)):
            return None
        item, = items
        expr = submitted_cell_test(test, question, item, compiler.raw[src], rule=False)
        if expr and not any(mark in expr for mark in ("{{", "}}", "{%", "{#")):
            return expr, src, item.question_name, path.rsplit("/", 2)[1:]

    for key, row in choices.items():
        if "DisplayLogic" not in row:
            continue
        result = boolean_expression(row["DisplayLogic"], selected, combine=lambda *_: None)
        if not result:
            return None
        expr, src, name, ids = result
        conditions["row_" + key] = expr
        sources[src] = name
        cells[key] = [src, *ids]
    if not cells or len(set(sources.values())) != len(sources):
        return None
    empty = None
    if len(cells) == len(choices):
        tests = ", ".join(f"({expr})" for expr in conditions.values())
        empty = "'{{ [" + tests + "] | select | list | length == 0 }}' == 'True'"
    return CellFollowup(conditions, sources, cells, empty, entry_kind)


def entry_table(q, raw, name, conditions):
    """Keep entry fields and their visibility together through a row shuffle."""
    labels = {"row_" + c.id: display(c.text) for c in q.choices}
    entries = [
        f"{key!r} if {conditions[key]} else none" if key in conditions else repr(key)
        for key in labels
    ]
    return QuestionSideBySide(
        question_name=name, question_text=display(q.raw_text) or "Complete the table.",
        question_items="{{ [" + ", ".join(entries) + "] | reject('none') | list }}",
        item_labels=labels, randomize_items=simple_order(raw.get("Randomization"), "All"),
        question_columns=[dict(
            key="entry", kind=_entry_kind(q, raw), label="", required=q.validation.force_response,
            fields=[dict(key=c.id, label=display(c.text)) for c in q.scale],
        )],
    )
