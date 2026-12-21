"""Speech presentation and conservative marking for a single rendered EDSL item.

Both the human survey browser and phone calls supply the actual served question.
The marker has no survey, conversation, tool access or ability to invent probes.
"""

from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass
from typing import Any, Literal, Mapping


SPOKEN_TYPES = frozenset(
    {
        "yes_no",
        "multiple_choice",
        "likert_five",
        "linear_scale",
        "checkbox",
        "numerical",
        "free_text",
    }
)
Question = Mapping[str, Any]


@dataclass(frozen=True)
class VoiceMark:
    status: Literal["answered", "unclear", "no_speech", "refused", "dont_know"]
    answer: Any = None


def _plain(value) -> str:
    text = re.sub(r"</?[a-zA-Z][^>]*>", " ", str(value))
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return " ".join(html.unescape(text).replace("**", "").replace("__", "").split())


def _label(q, value):
    labels = q.get("option_labels") or {}
    return labels.get(str(value), labels.get(value))


def voice_prompt(q: Question, *, read_options: bool = True) -> str:
    """Read the actual options in served order, including scale anchors."""
    kind = q["question_type"]
    if kind not in SPOKEN_TYPES:
        raise ValueError(f"Unsupported voice question type {kind!r}")
    parts = [_plain(q["question_text"])]
    if kind == "numerical":
        low, high = q.get("min_value"), q.get("max_value")
        if low is not None and high is not None:
            parts.append(f"Say a number from {low} to {high}.")
        elif low is not None:
            parts.append(f"Say a number of at least {low}.")
        elif high is not None:
            parts.append(f"Say a number no greater than {high}.")
        else:
            parts.append("Say one number.")
    elif kind != "free_text":
        options = q.get("question_options")
        if not isinstance(options, list) or not options:
            raise ValueError("Voice questions need resolved choices.")
        if (
            kind == "linear_scale"
            and read_options
            and len(options) >= 2
            and all(abs(b - a) == 1 for a, b in zip(options, options[1:]))
            and (options == sorted(options) or options == sorted(options, reverse=True))
        ):
            parts.append(f"{options[0]} to {options[-1]}.")
            for value in options:
                if _label(q, value):
                    parts.append(f"{value} means {_plain(_label(q, value))}.")
            return " ".join(parts)
        if kind == "checkbox":
            low, high = q.get("min_selections"), q.get("max_selections")
            if low is not None and low == high:
                parts.append(f"Say exactly {low} choices.")
            else:
                parts.append("Say all that apply.")
                if low:
                    parts.append(f"Choose at least {low}.")
                if high is not None:
                    parts.append(f"Choose at most {high}.")
        else:
            parts.append("Choose one.")
        if read_options:
            parts.extend(
                (
                    f"{_plain(o)} means {_plain(_label(q, o))}."
                    if kind == "linear_scale" and _label(q, o)
                    else f"{_plain(o)}."
                )
                for o in options
            )
    return " ".join(parts)


def _normalize(value):
    return " ".join(str(value).casefold().replace("’", "'").split()).rstrip(".!?, ")


_SMALL = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_WORDS = {word: i for i, word in enumerate(_SMALL)}
for i, tens in enumerate(_TENS, 2):
    _WORDS[tens] = 10 * i
    for j, units in enumerate(_SMALL[1:10], 1):
        _WORDS[f"{tens} {units}"] = 10 * i + j


def _number(text):
    # Do not extract the first number of a range, correction or mixed units.
    if re.fullmatch(r"[+-]?(?:\d+|\d*\.\d+)", text):
        n = float(text)
        if math.isfinite(n) and abs(n) < 2**53:
            return int(n) if n.is_integer() else n
        return None
    if " point " in text:
        whole, fraction = text.split(" point ", 1)
        digits = [_WORDS.get(word) for word in fraction.split()]
        if not digits or any(d is None or d > 9 for d in digits):
            return None
        sign = "-" if whole.startswith(("minus ", "negative ")) else ""
        value = _WORDS.get(whole.removeprefix("minus ").removeprefix("negative "))
        if value is not None:
            return float(f"{sign}{value}." + "".join(map(str, digits)))
        return None
    match = re.fullmatch(
        r"(minus |negative )?([a-z]+(?:[ -][a-z]+)?)( and a half)?", text
    )
    if match:
        n = _WORDS.get(match[2].replace("-", " "))
        if n is not None:
            return (-1 if match[1] else 1) * (n + (0.5 if match[3] else 0))
    return None


def _scale_match(phrase, number, option, label):
    if number == option:
        return True
    if not label:
        return False
    label = _normalize(_plain(label))
    if phrase == label:
        return True
    # Accept a rating with a confirming label, including a restarted label
    # ("one, very p- very poor"). A conflicting number must still be clarified.
    if not label or not phrase.endswith(" " + label):
        return False
    prefix = phrase[: -len(label) - 1]
    if prefix.endswith(("-", "–", "—")):
        rating, _, fragment = prefix[:-1].partition(" ")
        if not fragment or not label.startswith(fragment):
            return False
        prefix = rating
    return _number(prefix.rstrip(",.")) == option


def mark_voice(q: Question, transcript: str, *, exclusive_options=()) -> VoiceMark:
    """Return a typed answer only for a complete, unambiguous utterance."""
    kind = q["question_type"]
    if kind not in SPOKEN_TYPES:
        raise ValueError(f"Unsupported voice question type {kind!r}")
    text = _normalize(transcript)
    if not text or text in {"[silence]", "[blank_audio]", "[music]", "[inaudible]"}:
        return VoiceMark("no_speech")
    options = q.get("question_options") or []
    unclear = VoiceMark("unclear")

    def matches(phrase):
        return [o for o in options if _normalize(_plain(o)) == phrase]

    def selections(values):
        if any(v in values[:i] for i, v in enumerate(values)):
            return unclear
        if any(v in exclusive_options for v in values):
            if len(values) != 1:
                return unclear
        else:
            low, high = q.get("min_selections"), q.get("max_selections")
            if len(values) < (low or 0) or (high is not None and len(values) > high):
                return unclear
        return VoiceMark("answered", [o for o in options if o in values])

    # A survey's explicit refusal / don't-know category is a valid response.
    exact = matches(text)
    if exact and kind != "linear_scale":
        if len(exact) != 1:
            return unclear
        return (
            selections(exact) if kind == "checkbox" else VoiceMark("answered", exact[0])
        )
    if re.fullmatch(
        r"(?:i )?(?:don't know|do not know|dont know|am not sure|not sure|i'm not sure)",
        text,
    ):
        return VoiceMark("dont_know")
    if re.fullmatch(
        r"(?:(?:i |i'd )?(?:prefer|rather) not (?:to )?(?:answer|say)|skip(?: this question)?|pass|i refuse(?: to answer)?)",
        text,
    ):
        return VoiceMark("refused")
    if kind == "free_text":
        return VoiceMark("answered", transcript.strip())

    phrase = re.sub(r"^(?:oh|um|uh),? ", "", text)
    phrase = re.sub(
        r"^(?:definitely|i prefer|i choose|i'd say|my answer is) ", "", phrase
    )
    phrase = re.sub(r",? please$", "", phrase)
    if kind == "numerical":
        n = _number(phrase)
        if n is None:
            return unclear
        low, high = q.get("min_value"), q.get("max_value")
        if (low is not None and n < low) or (high is not None and n > high):
            return unclear
        return VoiceMark("answered", n)
    if kind == "linear_scale":
        phrase = re.sub(r"^(?:(?:um|uh)[,.]? )+", "", phrase)
        n = _number(phrase)
        found = [o for o in options if _scale_match(phrase, n, o, _label(q, o))]
    elif kind == "checkbox":
        # A comma or "and" may belong to a label. Keep at most two parses
        # of each suffix, since a second interpretation makes it ambiguous.
        labels = [(_normalize(_plain(option)), option) for option in options]
        separator = re.compile(r",\s*(?:and )?|\s+and\s+")
        parses = {}
        starts = [0, *(match.end() for match in separator.finditer(phrase))]
        for start in reversed(starts):
            paths = []
            for label, option in labels:
                if not label or not phrase.startswith(label, start):
                    continue
                end = start + len(label)
                if end == len(phrase):
                    paths.append([option])
                elif match := separator.match(phrase, end):
                    paths.extend([option, *tail] for tail in parses.get(match.end(), []))
                if len(paths) > 1:
                    break
            parses[start] = paths[:2]
        return selections(parses[0][0]) if len(parses[0]) == 1 else unclear
    else:
        if kind == "yes_no":
            if phrase in {"yep", "yeah", "yes i do", "yes, i do"}:
                phrase = "yes"
            elif phrase in {"nope", "no i don't", "no, i don't"}:
                phrase = "no"
        person = re.fullmatch(r"(?:i'm )?an? (.+) person", phrase)
        found = matches(person[1] if person else phrase)
    return VoiceMark("answered", found[0]) if len(found) == 1 else unclear
