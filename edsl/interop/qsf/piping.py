"""Translate Qualtrics answer references in respondent-facing text."""

import re
from dataclasses import dataclass, replace
from itertools import combinations

from .questions import display


# Leave HTML attributes, media URLs and comments to their respective renderers.
_TEXT = re.compile(
    r"""<!--.*?-->|<(?:[^>"']|"[^"]*"|'[^']*')*>|\$\{q://([^/{}]+)/(ChoiceTextEntryValue|ChoiceGroup/SelectedChoices|ChoiceNumericEntryValue|TotalSum)(?:/([^/{}]+))?\}""",
    re.S,
)
_SUBSTITUTION = re.compile(r"({{.*?}})", re.S)


@dataclass(frozen=True)
class NumericalEntry:
    name: str


@dataclass(frozen=True)
class SliderValues:
    names: tuple[str, ...]
    decimals: int

    def expression(self):
        values = [name + ".answer" for name in self.names]
        ready = " and ".join(
            f"{name} is defined and {value} is number and {value} is not boolean"
            for name, value in zip(self.names, values)
        )
        total = " + ".join(values)
        if len(values) > 1:
            total = f"({total}) | round({self.decimals})"
            if self.decimals == 0:
                total += " | int"
        return "{{ (" + total + " if " + ready + " else '') }}"


def pipe_text(text, answers):
    if not isinstance(text, str) or "${q://" not in text:
        return text

    def substitute(match):
        name = answers.get(match.groups())
        if name is None:
            return match[0]
        if isinstance(name, SliderValues):
            if re.search(r"<(?:img|iframe|audio|video|object|embed)\b", text, re.I):
                return match[0]
            return name.expression()
        if isinstance(name, NumericalEntry):
            name = name.name
            return (
                "{{ (" + name + ".entered_text | default(" + name + ".answer) if "
                + name + " is defined and (" + name + ".answer is string or ("
                + name + ".answer is number and " + name + ".answer is not boolean))"
                " else '') | verbatim }}"
            )
        return (
            "{{ (" + name + ".answer if " + name + " is defined and " + name
            + ".answer is string else '') | verbatim }}"
        )

    return _TEXT.sub(substitute, text)


def distinct_labels(left, right):
    """Prove the labels stay distinct for all values of the referenced answers."""
    # Different fixed lengths remain different if the same substitutions occur.
    if sorted(left[1::2]) == sorted(right[1::2]):
        if sum(map(len, left[::2])) != sum(map(len, right[::2])):
            return True
    # Remove equal leading or trailing substitutions with their adjacent text.
    while len(left) > 2 and len(right) > 2 and left[:2] == right[:2]:
        left, right = left[2:], right[2:]
    while len(left) > 2 and len(right) > 2 and left[-2:] == right[-2:]:
        left, right = left[:-2], right[:-2]
    if len(left) == len(right) == 1:
        return left != right
    return (
        not (left[0].startswith(right[0]) or right[0].startswith(left[0]))
        or not (left[-1].endswith(right[-1]) or right[-1].endswith(left[-1]))
    )


def pipe_choices(choices, answers, *, used_as_keys):
    if not any(isinstance(c.text, str) and "${q://" in c.text for c in choices):
        return choices
    # An option can combine pictures with piped prices. Its text representation
    # carries only the URLs. Keep the reference for review until the option can
    # display the original media alongside the entered amount.
    if any(re.search(r"<(?:img|iframe|audio|video|object|embed)\b", str(c.text), re.I) for c in choices):
        return choices
    bound = [replace(choice, text=pipe_text(choice.text, answers)) for choice in choices]
    if used_as_keys:
        # EDSL records these answers by displayed label. A skipped or repeated
        # answer must not collapse two distinct source rows into a single key.
        parts = [_SUBSTITUTION.split(display(choice.text)) for choice in bound]
        if any("${q://" in str(choice.text) for choice in bound) or any(
            not "".join(label[::2]).strip() for label in parts
        ) or any(not distinct_labels(a, b) for a, b in combinations(parts, 2)):
            return choices
    return bound
