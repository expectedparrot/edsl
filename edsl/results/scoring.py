"""Offline answer-key scoring with explicit multiple-choice and checkbox semantics."""

from collections import Counter
from dataclasses import dataclass
from math import fsum, isfinite
from statistics import mean

from .analysis_fields import fields, scalar_key
from .completion_summary import _answer_present


def _points(value):
    if type(value) not in (float, int) or not isfinite(value) or value < 0:
        raise ValueError("Points must be finite nonnegative numbers.")
    return value


def _choices(values):
    if not isinstance(values, list) or not values:
        raise ValueError("Expected a nonempty list of choices.")
    keys = {scalar_key(x) for x in values}
    if len(keys) != len(values):
        raise ValueError("Repeated answer-key choice.")
    return keys


@dataclass(frozen=True)
class Rule:
    kind: str
    accepted: set | dict
    points: float
    partial_credit: bool = False

    @classmethod
    def parse(cls, spec):
        if not isinstance(spec, dict):
            spec = {"any_of": spec} if isinstance(spec, list) else {"correct": spec}
        kinds = spec.keys() & {"correct", "any_of", "checkbox", "rubric", "out_of"}
        if len(kinds) != 1:
            raise ValueError(
                "Choose exactly one of correct, any_of, checkbox, rubric or out_of."
            )
        kind = next(iter(kinds))
        allowed = {kind}
        if kind not in ("rubric", "out_of"):
            allowed.add("points")
        if kind == "checkbox":
            allowed.add("partial_credit")
        if spec.keys() - allowed:
            raise ValueError(
                f"Unexpected fields for {kind}: {sorted(spec.keys()-allowed)}."
            )
        if kind == "out_of":
            points = _points(spec[kind])
            accepted = {}
        elif kind == "rubric":
            rubric = spec[kind]
            if (
                not isinstance(rubric, dict)
                or not rubric
                or any(not isinstance(k, str) or not k.strip() for k in rubric)
            ):
                raise ValueError("A rubric maps nonempty rating labels to points.")
            points = max(_points(v) for v in rubric.values())
            accepted = rubric
        else:
            points = _points(spec.get("points", 1))
            accepted = _choices([spec[kind]] if kind == "correct" else spec[kind])
        partial = spec.get("partial_credit", False)
        if not points or type(partial) is not bool:
            raise ValueError(
                "Use positive possible points and a boolean partial_credit flag."
            )
        return cls(kind, accepted, points, partial)

    def grade(self, answer):
        if not _answer_present(answer):
            return "missing", 0
        if self.kind == "out_of":
            earned = _points(answer)
            if earned > self.points:
                raise ValueError("Recorded points exceed the maximum.")
        elif self.kind == "rubric":
            if not isinstance(answer, str) or answer not in self.accepted:
                raise ValueError("Recorded rating is absent from the rubric.")
            earned = self.accepted[answer]
        elif self.kind == "checkbox":
            if not isinstance(answer, list):
                raise ValueError("A checkbox answer must be a list.")
            selected = {scalar_key(x) for x in answer}
            if len(selected) != len(answer):
                raise ValueError("Repeated checkbox selection.")
            if selected == self.accepted:
                earned = self.points
            elif self.partial_credit:
                net = len(selected & self.accepted) - len(selected - self.accepted)
                earned = self.points * (max(0, net) / len(self.accepted))
            else:
                earned = 0
        else:
            earned = self.points if scalar_key(answer) in self.accepted else 0
        status = (
            "correct" if earned == self.points else "partial" if earned else "incorrect"
        )
        return status, earned


def compile_key(answer_key):
    if not isinstance(answer_key, dict) or not answer_key:
        raise ValueError("An answer key must map question names to scoring rules.")
    rules = {}
    for name, spec in answer_key.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Use nonempty question names in the answer key.")
        try:
            rules[name] = Rule.parse(spec)
        except ValueError as exc:
            raise ValueError(f"Invalid rule for {name}: {exc}") from exc
    return rules


def grade_row(answers, rules):
    items = {}
    for name, rule in rules.items():
        try:
            status, earned = rule.grade(answers.get(name))
        except ValueError as exc:
            raise ValueError(f"Cannot score {name}: {exc}") from exc
        items[name] = {"status": status, "earned": earned, "possible": rule.points}
    return items


def score(results, answer_key, id_field=None):
    rules = compile_key(answer_key)
    available = set(results.survey.question_names if results.survey is not None else ())
    for row in results:
        available.update(row.answer)
    if rules.keys() - available:
        raise ValueError(
            f"Unknown questions in answer key: {sorted(rules.keys()-available)}."
        )
    possible = fsum(rule.points for rule in rules.values())
    ids = fields(results, [id_field]) if id_field else None
    rows = []
    counts = {name: Counter() for name in rules}
    for i, result in enumerate(results):
        try:
            items = grade_row(result.answer, rules)
        except ValueError as exc:
            raise ValueError(f"Result {i}: {exc}") from exc
        for name, item in items.items():
            counts[name][item["status"]] += 1
        earned = fsum(item["earned"] for item in items.values())
        record = {
            "result_index": i,
            "earned": earned,
            "possible": possible,
            "fraction": earned / possible,
            "items": items,
        }
        if ids is not None:
            identifier = next(ids)[0]
            scalar_key(identifier)
            record["id"] = identifier
        rows.append(record)
    return {
        "row_count": len(rows),
        "possible": possible,
        "mean_earned": mean(row["earned"] for row in rows) if rows else None,
        "item_counts": {
            name: {s: c[s] for s in ("correct", "partial", "incorrect", "missing")}
            for name, c in counts.items()
        },
        "rows": rows,
    }
