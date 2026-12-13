"""Elicit probability mass over named outcomes or a numerical partition."""

from __future__ import annotations

import json
import math
import re
from html import escape
from typing import Any, Optional
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

from .decorators import inject_exception
from .distribution_intervals import MAX_BINS, generate_bins, parse_bins, portable
from .exceptions import QuestionCreationValidationError
from . import markdown_layout as md
from .question_base import QuestionBase
from .response_validator_abc import ResponseValidatorABC


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


_FENCE_OPEN = re.compile(r"```(?:json)?\s*$", re.I)
_LEADING_FENCE = re.compile(r"```(?:json)?\s*", re.I)
_OBJECT_OPENING = re.compile(r"""\{\s*(?:["']|$)""")
_FENCE_CLOSE = re.compile(r"^```\s*", re.I)
_COMMENT_PREFIX = re.compile(r"^COMMENT:\s*", re.I)
_ERROR_MARKER = "[ERROR:"


def _strip_surroundings(preamble, trailing):
    """Drop code fences and the COMMENT: label around the JSON object."""
    preamble = _FENCE_OPEN.sub("", preamble.strip(), count=1).strip()
    trailing = _FENCE_CLOSE.sub("", trailing.strip(), count=1).strip()
    trailing = _COMMENT_PREFIX.sub("", trailing, count=1).strip()
    return "\n".join(part for part in (preamble, trailing) if part) or None


def _decode_generated(text, keys=None):
    """Read the original JSON before generic response repair can change values.

    The instructions ask for the object first and any comment after it, so
    a response that opens with a matching object (optionally fenced) is
    answered by that object, and the comment is not searched for others.

    Models that ignore this often reason in prose before the object or
    restate the example object from the instructions. For those, the
    last object whose keys match ``keys`` is taken as the answer, since a
    model's final answer follows its reasoning; anything around it becomes
    the comment. An object left open after the last complete one is a
    truncated final answer, so it is rejected rather than falling back to
    an earlier object. Duplicate keys inside the chosen object are still
    rejected so that nothing is silently repaired; duplicate keys in other
    objects, such as one quoted in a comment, are ignored.
    """
    decoder = json.JSONDecoder(object_pairs_hook=_unique_object)
    stripped = text.strip()
    lenient = json.JSONDecoder()

    def matches(answer):
        return keys is None or (isinstance(answer, dict) and set(answer) == set(keys))

    fence = _LEADING_FENCE.match(stripped)
    start = fence.end() if fence else 0
    if stripped.startswith("{", start):
        duplicate = answer = None
        try:
            answer, end = decoder.raw_decode(stripped, start)
        except json.JSONDecodeError:
            pass
        except ValueError as error:
            duplicate = error
            answer, end = lenient.raw_decode(stripped, start)
        if answer is not None and matches(answer):
            # A leading answer with duplicate keys is rejected outright,
            # so an object quoted in its comment cannot take its place.
            if duplicate is not None:
                raise duplicate
            return answer, _strip_surroundings(stripped[:start], stripped[end:])
    chosen = fallback = None
    parsed_end = 0
    for match in re.finditer(r"\{", stripped):
        start = match.start()
        duplicate = None
        try:
            answer, end = decoder.raw_decode(stripped, start)
        except json.JSONDecodeError:
            continue
        except ValueError as error:
            # Duplicate keys only matter if this object ends up as the answer.
            duplicate = error
            answer, end = lenient.raw_decode(stripped, start)
        parsed_end = max(parsed_end, end)
        found = (
            answer,
            _strip_surroundings(stripped[:start], stripped[end:]),
            duplicate,
        )
        if matches(answer):
            chosen = found
        elif fallback is None:
            fallback = found
    # A brace that opens like an object after the last complete one is a
    # final answer that failed to parse, so it is rejected rather than
    # letting an earlier object stand in for it. A stray brace in prose
    # (e.g. "I {think so") is not an object opening and is ignored.
    opening = _OBJECT_OPENING.search(stripped, parsed_end)
    if opening:
        tail = stripped[opening.start():]
        if tail.count("{") > tail.count("}"):
            raise ValueError(
                "The response ended before the JSON object was closed; the model "
                "likely ran out of output tokens. Raise max_tokens or ask for the "
                "JSON before any reasoning."
            )
        raise ValueError(
            "The final JSON object in the response could not be parsed; it "
            "must be strict JSON with double-quoted keys."
        )
    if chosen is not None or fallback is not None:
        answer, comment, duplicate = chosen or fallback
        if duplicate is not None:
            raise duplicate
        return answer, comment
    raise ValueError("No JSON object was found in the response.")


class DistributionResponseValidator(ResponseValidatorABC):
    required_params = []
    valid_examples = [({"answer": {"a": 0.2, "b": 0.2, "c": 0.6}}, {})]
    invalid_examples = [({"answer": {"a": 1}}, {}, "Missing outcomes")]


class QuestionDistribution(QuestionBase):
    """Allocate probabilities totaling one across categories or numeric bins.

    Supply exactly one of ``question_options``, ``bins``, or the combination
    ``min_value``, ``max_value``, ``bucket_size``. Answers are dictionaries of
    finite probabilities summing to one (absolute tolerance defaults to 1e-6).
    Explicit bins must partition their support without gaps or overlaps.

    >>> q = QuestionDistribution("forecast", "Predict the outcome", question_options=["a", "b"])
    >>> q._validate_answer({"answer": {"b": 0.8, "a": 0.2}})["answer"]
    {'a': 0.2, 'b': 0.8}
    """

    question_type = "distribution"
    _response_model = None
    response_validator_class = DistributionResponseValidator

    def __init__(
        self,
        question_name: str,
        question_text: str,
        *,
        question_options: Optional[list[str]] = None,
        bins: Optional[list[str]] = None,
        min_value: int | float | str | None = None,
        max_value: int | float | str | None = None,
        bucket_size: int | float | None = None,
        tolerance: float = 1e-6,
        min_support: int = 1,
        include_comment: bool = True,
        question_presentation: Optional[str] = None,
        answering_instructions: Optional[str] = None,
    ):
        self.question_name = question_name
        self.question_text = question_text
        self.include_comment = include_comment
        self.question_presentation = question_presentation
        self.answering_instructions = answering_instructions
        if (
            isinstance(tolerance, bool)
            or not isinstance(tolerance, (int, float))
            or not math.isfinite(tolerance)
            or not 0 <= tolerance <= 1e-3
        ):
            raise QuestionCreationValidationError(
                "tolerance must be a finite number between 0 and 0.001."
            )
        config = {"tolerance": tolerance}
        intervals = None
        if question_options is not None:
            if any(v is not None for v in (bins, min_value, max_value, bucket_size)):
                raise QuestionCreationValidationError(
                    "question_options cannot be combined with numerical fields."
                )
            if (
                not isinstance(question_options, list)
                or not 1 <= len(question_options) <= MAX_BINS
            ):
                raise QuestionCreationValidationError(
                    f"question_options must contain 1 to {MAX_BINS} labels."
                )
            for value in question_options:
                if (
                    not isinstance(value, str)
                    or not value
                    or value != value.strip()
                    or any(marker in value for marker in ("{{", "{%", "{#"))
                ):
                    raise QuestionCreationValidationError(
                        "Options must be nonempty, static string labels without outside whitespace."
                    )
            if len(set(question_options)) != len(question_options):
                raise QuestionCreationValidationError("Option labels must be unique.")
            config["question_options"] = tuple(question_options)
            keys = tuple(question_options)
        elif bins is not None:
            if bucket_size is not None:
                raise QuestionCreationValidationError(
                    "bins and bucket_size are mutually exclusive."
                )
            intervals = parse_bins(bins, min_value, max_value)
            keys = tuple(interval.label for interval in intervals)
            config["bins"] = keys
            if min_value is not None:
                config["min_value"] = portable(min_value)
            if max_value is not None:
                config["max_value"] = portable(max_value)
        else:
            if any(value is None for value in (min_value, max_value, bucket_size)):
                raise QuestionCreationValidationError(
                    "Supply question_options, bins, or min_value/max_value/bucket_size."
                )
            intervals = generate_bins(min_value, max_value, bucket_size)
            keys = tuple(interval.label for interval in intervals)
            config.update(
                min_value=min_value, max_value=max_value, bucket_size=bucket_size
            )
        if type(min_support) is not int or not 1 <= min_support <= len(keys):
            raise QuestionCreationValidationError(
                "min_support must be an integer between 1 and the number of outcomes."
            )
        if min_support > 1:
            config["min_support"] = min_support
        self._distribution_config = config
        self._distribution_keys = keys
        self._distribution_intervals = intervals

    @property
    def answer_keys(self) -> tuple[str, ...]:
        return self._distribution_keys

    @property
    def resolved_bins(self) -> Optional[tuple[str, ...]]:
        return self.answer_keys if self._distribution_intervals is not None else None

    @property
    def question_options(self):
        return list(self.answer_keys)

    @property
    def bins(self):
        values = self._distribution_config.get("bins")
        return list(values) if values is not None else None

    @property
    def min_value(self):
        value = self._distribution_config.get("min_value")
        return float(value) if isinstance(value, str) else value

    @property
    def max_value(self):
        value = self._distribution_config.get("max_value")
        return float(value) if isinstance(value, str) else value

    @property
    def bucket_size(self):
        return self._distribution_config.get("bucket_size")

    @property
    def min_support(self):
        """Minimum number of outcomes with strictly positive probability."""
        return self._distribution_config.get("min_support", 1)

    @property
    def tolerance(self):
        return self._distribution_config["tolerance"]

    @property
    def data(self):
        data = super().data
        for name in (
            "distribution_config",
            "distribution_keys",
            "distribution_intervals",
        ):
            data.pop(name, None)
        data.update(
            {
                key: list(value) if isinstance(value, tuple) else value
                for key, value in self._distribution_config.items()
            }
        )
        # Prompt machinery treats string bounds as scenario templates. Expose
        # numerical infinities internally, but keep strict JSON on the wire.
        for key in ("min_value", "max_value"):
            if key in data:
                data[key] = getattr(self, key)
        # Prompt context includes the realized partition, while serialization
        # retains exactly one constructor form.
        data["answer_keys"] = list(self.answer_keys)
        data["resolved_bins"] = self.resolved_bins
        data["example_answer"] = json.dumps(self._simulate_answer()["answer"])
        return data

    def to_dict(self, add_edsl_version=True):
        data = super().to_dict(add_edsl_version=add_edsl_version)
        for key in ("answer_keys", "resolved_bins", "example_answer"):
            data.pop(key, None)
        for key in ("min_value", "max_value"):
            if key in data:
                data[key] = portable(data[key])
        return data

    def create_response_model(self):
        keys, tolerance = self.answer_keys, self.tolerance
        min_support = self.min_support

        class DistributionResponse(BaseModel):
            answer: dict[str, float] = Field(
                json_schema_extra={
                    "properties": {
                        key: {"type": "number", "minimum": 0, "maximum": 1}
                        for key in keys
                    },
                    "required": list(keys),
                    "additionalProperties": False,
                }
            )
            comment: Optional[str] = None
            generated_tokens: Optional[Any] = None

            @model_validator(mode="before")
            @classmethod
            def validate_distribution(cls, data):
                if not isinstance(data, dict):
                    raise ValueError("Response must contain an answer dictionary.")
                data = data.copy()
                raw = data.get("generated_tokens")
                if isinstance(raw, str) and raw.strip():
                    if raw.lstrip().startswith(_ERROR_MARKER):
                        raise ValueError(
                            "The model response contained no usable text: "
                            + raw.strip()[:200]
                        )
                    # Generic parsers may split pretty-printed JSON at a
                    # newline or stop at a preamble, so re-read the original.
                    answer, comment = _decode_generated(raw, keys)
                    data["answer"] = answer
                    data["comment"] = comment
                elif isinstance(raw, str) and not isinstance(
                    data.get("answer"), dict
                ):
                    raise ValueError("The model returned an empty response.")
                answer = data.get("answer")
                if not isinstance(answer, dict) or set(answer) != set(keys):
                    raise ValueError(
                        f"Answer must contain exactly these keys: {list(keys)!r}."
                    )
                values = list(answer.values())
                for value in values:
                    if (
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not 0 <= value <= 1
                        or not math.isfinite(value)
                    ):
                        raise ValueError(
                            "Probabilities must be finite numbers in [0,1], not strings or booleans."
                        )
                if sum(v > 0 for v in values) < min_support:
                    raise ValueError(f"Assign positive probability to at least {min_support} outcomes.")
                total = math.fsum(values)
                if abs(total - 1) > tolerance:
                    raise ValueError(
                        f"Probabilities must sum to 1 within {tolerance}; got {total}."
                    )
                data["answer"] = {key: answer[key] for key in keys}
                return data

        return DistributionResponse

    def draw(self, *args, **kwargs):
        raise QuestionCreationValidationError(
            "QuestionDistribution does not support option randomization."
        )

    def human_readable(self) -> str:
        """Describe the complete allocation rather than a single-choice answer."""
        lines = [
            f"Question Type: {self.question_type}",
            f"Question: {self.question_text}",
            "Allocate probability across every outcome below:",
            *(json.dumps(key, ensure_ascii=False) for key in self.answer_keys),
        ]
        if self.resolved_bins is not None:
            lines.append(
                "Each value is probability mass in the whole interval, not a density height. "
                "Square brackets include endpoints; parentheses exclude them. "
                "Inf denotes an unbounded tail."
            )
        lines.extend([
            "Return a JSON object mapping every exact label to its probability, "
            "including zero-probability outcomes.",
            "Use numeric probabilities from 0 to 1, not percentages. "
            f"Probabilities must sum to 1 within a tolerance of {self.tolerance}.",
        ])
        if self.min_support > 1:
            lines.append(f"Assign positive probability to at least {self.min_support} outcomes.")
        return "\n".join(lines)

    @property
    def unselected(self):
        # Every outcome is represented, including those assigned zero mass.
        return []

    def _eval_repr_(self):
        data = self.to_dict(add_edsl_version=False)
        data.pop("question_type")
        arguments = ", ".join(f"{key}={value!r}" for key, value in data.items())
        return f"Question('distribution', {arguments})"

    @classmethod
    def example_model(cls):
        from ..language_models import Model

        return Model(
            "test",
            canned_response=json.dumps(cls.example()._simulate_answer()["answer"]),
        )

    def _simulate_answer(self, human_readable=False):
        # Exact valid distribution even for tolerance=0; no random rounding.
        unit = 1 / (1 << (self.min_support - 1).bit_length())
        answer = dict.fromkeys(self.answer_keys, 0.0)
        for key in self.answer_keys[:self.min_support]:
            answer[key] = unit
        answer[self.answer_keys[0]] += 1 - unit * self.min_support
        return {
            "answer": answer,
            "comment": "Simulated answer",
        }

    def _markdown_answer(self, view):
        instruction = "Allocate probabilities totaling 1."
        if self.min_support > 1:
            instruction += f" Assign positive probability to at least {self.min_support} outcomes."
        return instruction + "\n\n" + md.options(self, "·")

    @property
    def question_html_content(self):
        rows = "".join(
            f'<label>{escape(key)} <input type="number" min="0" max="1" step="any" '
            f'name="{escape(self.question_name, quote=True)}[{escape(key, quote=True)}]" '
            'value="0" required></label><br>'
            for key in self.answer_keys
        )
        return (
            '<fieldset class="edsl-distribution">'
            + rows
            + '<output aria-live="polite">Total: 0 — probabilities must sum to 1.</output>'
            + "<script>(function(s){const f=s.parentElement;"
            'const update=()=>{const inputs=[...f.querySelectorAll("input")];'
            "const total=inputs.reduce((s,i)=>s+Number(i.value),0);"
            f'const error=Math.abs(total-1)>{self.tolerance}?"Probabilities must sum to 1.":'
            f'inputs.filter(i=>Number(i.value)>0).length<{self.min_support}?'
            f'"Assign positive probability to at least {self.min_support} outcomes.":"";'
            'f.querySelector("output").textContent="Total: "+total+(error?" — "+error:"");'
            'inputs.forEach(i=>i.setCustomValidity(error));};'
            'f.addEventListener("input",update);update();'
            "})(document.currentScript);</script></fieldset>"
        )

    @classmethod
    @inject_exception
    def example(cls, randomize=False):
        return cls(
            "outcome",
            "Predict the outcome." + (f" {uuid4()}" if randomize else ""),
            question_options=["a", "b", "c"],
        )
