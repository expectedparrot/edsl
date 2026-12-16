"""Qualtrics rank questions use one response cell per source choice."""

from dataclasses import dataclass, field

from .choices import choice_definitions, flagged


@dataclass
class RankColumns:
    """Map source choice IDs to the answer labels in one imported rank question."""

    choices: dict[str, str | None]
    count: int | None  # None means the count depends on earlier answers.
    choice_fields: dict = field(default_factory=dict)

    # Plain draggable lists have no answer until the respondent ranks them.
    # None keeps the native display-order default for other source formats.
    optional_on_interaction: bool | None = None

    def encode_response(self, answer, *, blank=""):
        """Return ordered-rank cells and attached-value cells keyed by source ID."""
        if not self.choice_fields:
            return self.encode(answer, blank=blank), {}
        from ...questions import QuestionRank

        value_cells = {
            cid: blank
            for cid, label in self.choices.items()
            if label in self.choice_fields
        }
        if answer is None:
            return self.encode(None, blank=blank), value_cells
        question = QuestionRank(
            "qsf_rank",
            "Rank choices.",
            list(self.choices.values()),
            num_selections=self.count,
            use_code=False,
            choice_fields=self.choice_fields,
        )
        validated = question._validate_answer({"answer": answer})["answer"]
        for cid in value_cells:
            label = self.choices[cid]
            if label in validated["choice_values"]:
                value_cells[cid] = str(validated["choice_values"][label])
        return self.encode(validated["ranking"], blank=blank), value_cells

    def decode_response(self, cells, value_cells, *, blank=""):
        """Restore typed per-choice values along with the ranked labels."""
        ranking = self.decode(cells, blank=blank)
        expected = {
            cid for cid, label in self.choices.items() if label in self.choice_fields
        }
        if value_cells.keys() != expected:
            raise ValueError("Value columns must match the source write-in choice IDs")
        if not self.choice_fields:
            return ranking
        values = {}
        for cid, cell in value_cells.items():
            if cell == blank:
                continue
            label = self.choices[cid]
            kind = self.choice_fields[label]["type"]
            if kind == "integer" or (kind == "number" and cell.lstrip("-").isdecimal()):
                cell = int(cell)
            elif kind == "number":
                cell = float(cell)
            values[label] = cell
        if ranking is None and not values:
            return None
        answer = {"ranking": ranking, "choice_values": values}
        self.encode_response(answer, blank=blank)
        return answer

    def decode(self, cells: dict[str, str], *, blank: str = "") -> list[str] | None:
        """Decode per-choice cells keyed by original choice ID, including blank cells."""
        if cells.keys() != self.choices.keys():
            raise ValueError("Rank columns must match the source choice IDs")
        positions = {}
        for choice_id, cell in cells.items():
            if cell == blank:
                continue
            if not isinstance(cell, str) or not cell.isascii() or not cell.isdecimal():
                raise ValueError(f"Invalid rank for choice {choice_id}: {cell!r}")
            position = int(cell)
            if position in positions or not 1 <= position <= (self.count or len(self.choices)):
                raise ValueError(f"Duplicate or out-of-range rank {position}")
            if self.choices[choice_id] is None:
                raise ValueError(f"Hidden choice {choice_id} cannot have a rank")
            positions[position] = self.choices[choice_id]
        if not positions:
            return None
        count = self.count or len(positions)
        if set(positions) != set(range(1, count + 1)):
            raise ValueError(f"Expected {count} consecutive ranked choices")
        return [positions[i] for i in range(1, count + 1)]

    def encode(
        self, answer: list[str] | dict[str, int] | None, *, blank: str = ""
    ) -> dict[str, str]:
        """Encode native ordered labels or Humanize option-to-position answers."""
        cells = dict.fromkeys(self.choices, blank)
        if answer is None:
            return cells
        if not isinstance(answer, (list, tuple, dict)):
            raise ValueError("Expected an ordered ranking or a mapping of ranks")
        count = self.count or len(answer)
        if not count or len(answer) != count or len(set(answer)) != count:
            raise ValueError(f"Expected {count} distinct ranked choices")
        if isinstance(answer, dict):
            positions = answer.values()
            if any(type(p) is not int for p in positions) or set(positions) != set(
                range(1, count + 1)
            ):
                raise ValueError(
                    "Rank positions must number each selection once, starting at one"
                )
            answer = sorted(answer, key=answer.__getitem__)
        ids = {label: choice_id for choice_id, label in self.choices.items() if label is not None}
        for position, label in enumerate(answer, start=1):
            if label not in ids:
                raise ValueError(f"Unknown rank choice {label!r}")
            cells[ids[label]] = str(position)
        return cells


@dataclass
class PipedRankColumns(RankColumns):
    """Resolve labels against one respondent before converting rank positions."""

    expressions: dict[str, str] = field(default_factory=dict)

    def encode(self, answer, *, blank=""):
        raise ValueError("Bind the earlier answers with .bind(answers) before encoding")

    def decode(self, cells, *, blank=""):
        raise ValueError("Bind the earlier answers with .bind(answers) before decoding")

    def bind(self, answers):
        from ...utilities.jinja import make_native_environment

        template = "{{ [" + ", ".join(self.expressions.values()) + "] }}"
        values = make_native_environment().from_string(template).render(
            {name: {"answer": answer} for name, answer in answers.items()}
        )
        labels = [value for value in values if value]
        if not all(isinstance(v, str) for v in labels) or len(set(labels)) != len(labels):
            raise ValueError("Expected distinct rank labels")
        return RankColumns(
            {cid: value or None for cid, value in zip(self.expressions, values, strict=True)},
            len(labels),
        )


def fixed_rank_count(settings, option_count):
    if settings.get("Type") == "ConsecutiveNumberRange":
        low = str(settings.get("MinConsecutiveChoices", ""))
        high = str(settings.get("MaxConsecutiveChoices", ""))
        if low == high and low.isascii() and low.isdecimal():
            count = int(low)
            if 1 <= count <= option_count:
                return count
    raise ValueError(
        "Rank needs equal, explicit consecutive-choice bounds; review the source"
    )


def open_rank_entries(raw):
    """Keep each optional text box independent when there is no rank validation."""
    if raw.get("QuestionType") != "RO" or not isinstance(raw.get("Validation"), dict):
        return False
    settings = raw["Validation"].get("Settings")
    return (
        isinstance(settings, dict) and raw.get("Selector") in ("VR", "HR")
        and raw.get("SubSelector") == "TX" and settings.get("Type") == "None"
        and settings.get("ForceResponse") == "OFF"
        and set(settings) <= {"Type", "ForceResponse", "ForceResponseType"}
    )


def shuffle_rank_entries(question, raw):
    """Only normalize a complete permutation with no pinned rows."""
    from .choices import static_row_layout

    if not open_rank_entries(raw) or not raw.get("Randomization"):
        return False
    layout = static_row_layout(question, raw)
    return bool(layout and not layout[1] and set(layout[0]) == {c.id for c in question.choices})


def shuffles_all_choices(raw):
    policy = raw.get("Randomization")
    return (
        raw.get("QuestionType") == "RO"
        and isinstance(policy, dict)
        and policy.get("Type") == "All"
        and not policy.get("Advanced")
        and not policy.get("TotalRandSubset")
        and set(policy) <= {"Type", "Advanced", "TotalRandSubset"}
    )


def rank_choice_fields(qid, raw, labels, settings):
    """Translate choice input types and one conjunction of literal numeric bounds."""
    fields = {}
    for cid, choice in choice_definitions(raw).items():
        if not flagged(choice.get("TextEntry")):
            continue
        rule = choice.get("TextEntryValidation")
        if rule not in (None, "", "None", "ValidNumber"):
            raise ValueError(f"Choice {cid}: unsupported TextEntryValidation {rule!r}")
        if cid not in labels:
            raise ValueError(f"Write-in choice {cid} is absent from ChoiceOrder")
        fields[cid] = {
            "type": "number" if rule == "ValidNumber" else "text",
            "required": flagged(choice.get("TextEntryForceResponse")),
        }
    if fields and (
        settings.get("Type") == "CustomValidation" or settings.get("CustomValidation")
    ):
        custom = settings.get("CustomValidation")
        logic = custom.get("Logic") if isinstance(custom, dict) else None
        if (
            not isinstance(logic, dict)
            or set(logic) != {"0", "Type"}
            or logic["Type"] != "BooleanExpression"
        ):
            raise ValueError(
                f"Unsupported custom validation for choices {', '.join(fields)}"
            )
        group = logic["0"]
        if not isinstance(group, dict) or group.get("Type") != "If":
            raise ValueError("Expected a single group of rank choice bounds")
        operators = {"GreaterThanOrEqual": "minimum", "LessThanOrEqual": "maximum"}
        for index, term in group.items():
            if index == "Type":
                continue
            if not isinstance(term, dict):
                raise ValueError(f"Unsupported rank validation term {index!r}")
            locator = term.get("ChoiceLocator", "")
            cid = locator.rsplit("/", 1)[-1]
            bound = operators.get(term.get("Operator"))
            if not (
                cid in fields
                and fields[cid]["type"] == "number"
                and bound
                and term.get("Type") == "Expression"
                and term.get("LogicType") == "Question"
                and term.get("QuestionID") == qid
                and locator
                == term.get("LeftOperand")
                == f"q://{qid}/ChoiceTextEntryValue/{cid}"
                and term.get("Conjuction", "And") == "And"
                and term.get("Conjunction", "And") == "And"
            ):
                raise ValueError(
                    f"Unsupported rank validation on {locator!r}: {term.get('Operator')}"
                )
            value = float(term["RightOperand"])
            if bound in fields[cid]:
                raise ValueError(f"Repeated {bound} for choice {cid}")
            fields[cid][bound] = value
    return {labels[cid]: spec for cid, spec in fields.items()}
