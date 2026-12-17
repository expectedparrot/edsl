"""Draw freehand paths or named curves in the question's coordinate system."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

from .decorators import inject_exception
from .drawing_geometry import answer_schema, validate_definition, validate_drawing
from .exceptions import QuestionCreationValidationError
from .question_base import QuestionBase
from .question_base_gen_mixin import TemplateRenderer
from .response_validator_abc import ResponseValidatorABC


class DrawingResponseValidator(ResponseValidatorABC):
    required_params = []
    valid_examples = [({"answer": {"strokes": [{"points": [[1, 2]]}]}}, {})]
    invalid_examples = [({"answer": {"strokes": []}}, {}, "Empty drawing")]


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate drawing field {key!r}")
        result[key] = value
    return result


class QuestionDrawing(QuestionBase):
    """Collect ordered strokes of [x, y] points. Omit lines for free drawing.

    Named lines can have multiple disconnected strokes. Locked initial_lines
    are displayed separately and never become part of an answer.
    """

    question_type = "drawing"
    _response_model = None
    response_validator_class = DrawingResponseValidator
    geometry_fields = ("x_range", "y_range", "lines", "initial_lines")

    def __init__(
        self,
        question_name: str,
        question_text: str,
        *,
        background: str = "blank",
        x_label: str = "",
        y_label: str = "",
        x_range: list | str | None = None,
        y_range: list | str | None = None,
        lines: list[dict] | None = None,
        initial_lines: list[dict] | None = None,
        max_strokes: int = 100,
        max_points: int = 10000,
        include_comment: bool = True,
        question_presentation: str | None = None,
        answering_instructions: str | None = None,
    ):
        self.question_name = question_name
        self.question_text = question_text
        self.question_presentation = question_presentation
        self.answering_instructions = answering_instructions
        self.include_comment = include_comment
        self.background = background
        self.x_label = x_label
        self.y_label = y_label
        self.x_range = [0, 100] if x_range is None else deepcopy(x_range)
        self.y_range = [0, 100] if y_range is None else deepcopy(y_range)
        self.lines = deepcopy(lines)
        self.initial_lines = [] if initial_lines is None else deepcopy(initial_lines)
        self.max_strokes = max_strokes
        self.max_points = max_points
        try:
            validate_definition(self)
        except ValueError as exc:
            raise QuestionCreationValidationError(str(exc)) from exc

    @property
    def data(self):
        data = super().data
        for key in (
            *self.geometry_fields,
            "background",
            "x_label",
            "y_label",
            "max_strokes",
            "max_points",
        ):
            data[key] = deepcopy(getattr(self, key))
        return data

    @property
    def required_lines(self):
        return [item["name"] for item in self.lines or [] if item.get("required", True)]

    def _render_geometry(self, render_native, render_string):
        """Resolve nested point arrays without converting numbers to text."""

        def resolve(value):
            if isinstance(value, list):
                return [resolve(item) for item in value]
            if isinstance(value, dict):
                return {
                    key: (
                        render_string(item)
                        if key in ("label", "name")
                        else resolve(item)
                    )
                    for key, item in value.items()
                }
            return (
                render_native(value)
                if TemplateRenderer.has_jinja_syntax(value)
                else value
            )

        return {key: resolve(getattr(self, key)) for key in self.geometry_fields}

    def resolve_geometry(self, replacements):
        """Return a copy with only the geometry fields rendered.

        The text fields keep their templates, so prompt construction still sees
        file references and verbatim fragments in them.
        """
        rendered = self.render(replacements, return_dict=True)
        resolved = self.duplicate()
        for key in self.geometry_fields:
            setattr(resolved, key, rendered[key])
        try:
            validate_definition(resolved)
        except ValueError as exc:
            raise QuestionCreationValidationError(str(exc)) from exc
        return resolved

    def resolve_for(self, scenario=None, agent=None, answers=None):
        """Render the drawing as shown, from the values a model prompt sees.

        Text and geometry both resolve, for callers outside prompt construction:
        direct answers and the drawing definition they record.

        ``answers`` holds earlier answers keyed as an interview stores them:
        ``name``, ``name_comment`` and so on.
        """
        from ..invigilators.prompt_constructor import PromptConstructor
        from ..invigilators.question_template_replacements_builder import (
            QuestionTemplateReplacementsBuilder,
        )
        from ..scenarios import Scenario
        from .question_free_text import QuestionFreeText

        answers = {
            key: value
            for key, value in (answers or {}).items()
            if "." not in key
        }
        names = {
            PromptConstructor._extract_question_and_entry_type(key)[0]
            for key in answers
        }
        prior = PromptConstructor._add_answers(
            {
                name: QuestionFreeText(question_name=name, question_text="(dependency)")
                for name in names - {self.question_name}
            },
            answers,
        )
        builder = QuestionTemplateReplacementsBuilder(
            Scenario(dict(scenario or {})), self, prior, agent
        )
        return self.render(builder.build_replacement_dict(self.data))

    def prompt_preview(self, scenario=None, agent=None):
        if scenario is None:
            return super().prompt_preview(scenario, agent)
        rendered = self.render({**scenario, "scenario": scenario, "agent": agent})
        return super(QuestionDrawing, rendered).prompt_preview(scenario, agent)

    def create_response_model(self):
        question = self

        class DrawingResponse(BaseModel):
            answer: dict[str, Any] = Field(json_schema_extra=answer_schema(question))
            comment: str | None = None
            generated_tokens: Any = None

            @model_validator(mode="before")
            @classmethod
            def check_drawing(cls, data):
                data = dict(data)
                raw = data.get("generated_tokens")
                # The generic parser can split a multi-line JSON reply at its
                # first newline. Read the intact JSON before any repair.
                if (
                    isinstance(raw, str)
                    and raw.strip()
                    and raw != str(data.get("answer"))
                ):
                    decoder = json.JSONDecoder(object_pairs_hook=_unique_fields)
                    raw = raw.strip()
                    answer, end = decoder.raw_decode(raw)
                    trailing = raw[end:]
                    if trailing.strip() and not trailing.lstrip(" \t").startswith(
                        ("\n", "\r")
                    ):
                        raise ValueError(
                            "Expected one drawing object and an optional comment on a new line"
                        )
                    data["answer"] = answer
                    data["comment"] = (
                        trailing.strip().removeprefix("COMMENT:").strip() or None
                    )
                validate_drawing(question, data.get("answer"))
                return data

        return DrawingResponse

    def _simulate_answer(self, human_readable=False):
        start = [self.x_range[0], self.y_range[0]]
        end = [self.x_range[1], self.y_range[1]]
        if self.lines:
            strokes = [
                {"line": name, "points": [start.copy(), end.copy()]}
                for name in self.required_lines or [self.lines[0]["name"]]
            ]
        else:
            strokes = [{"points": [start, end][: self.max_points]}]
        return {"answer": {"strokes": strokes}, "comment": "Simulated answer"}

    def normalized_strokes(self, answer):
        """Return a detached list of strokes with lower-left origin in [0, 1]²."""
        validate_drawing(self, answer)
        strokes = deepcopy(answer["strokes"])
        for stroke in strokes:
            stroke["points"] = [self._normalize(pair) for pair in stroke["points"]]
        return strokes

    def _normalize(self, pair):
        return [
            (v - lo) / (hi - lo)
            for v, (lo, hi) in zip(pair, (self.x_range, self.y_range))
        ]

    def render_drawing(self, answer, format="svg"):
        """Return a derived SVG or PNG FileStore. The answer remains plain JSON."""
        from .drawing_renderer import render_file

        validate_drawing(self, answer)
        return render_file(self, answer["strokes"], format)

    def drawing_preview(self, answer=None):
        """Show the plot and any reference lines or recorded strokes."""
        from .drawing_renderer import svg

        if answer is not None:
            validate_drawing(self, answer)
        return svg(self, answer["strokes"] if answer else [])

    @property
    def question_html_content(self):
        return self.drawing_preview()

    def save(self, filename=None, compress=None, **kwargs):
        """An explicit .ep path uses EDSL's single-question Survey package."""
        if str(filename).endswith(".ep") and compress is None:
            return self.to_survey().save(filename, **kwargs)
        return super().save(filename, compress=compress, **kwargs)

    @classmethod
    def load(cls, filename):
        if str(filename).endswith(".ep"):
            from ..surveys import Survey

            questions = Survey.load(filename).questions
            if len(questions) != 1 or not isinstance(questions[0], cls):
                raise ValueError(
                    "Expected a single drawing question in the survey package"
                )
            return questions[0]
        return super().load(filename)

    def _markdown_answer(self, view):
        names = ", ".join(self.required_lines)
        return f"Draw {names or 'a sketch'} within x {self.x_range}, y {self.y_range}."

    @classmethod
    def example_model(cls):
        from ..language_models import Model

        return Model(
            "test",
            canned_response=json.dumps(cls.example()._simulate_answer()["answer"]),
        )

    @classmethod
    @inject_exception
    def example(cls, randomize=False):
        return cls(
            "bicycle",
            "Draw a bicycle from memory." + (f" {uuid4()}" if randomize else ""),
        )

    @classmethod
    def example_named(cls):
        return cls(
            "housing_market",
            "Draw supply and demand before and after a population increase, holding supply fixed.",
            background="cartesian",
            x_label="Quantity",
            y_label="Price",
            lines=[
                {
                    "name": "supply",
                    "label": "Supply",
                    "style": "solid",
                    "color": "#B73527",
                },
                {
                    "name": "demand_before",
                    "label": "Original demand",
                    "style": "dashed",
                    "color": "#1958A6",
                },
                {
                    "name": "demand_after",
                    "label": "New demand",
                    "style": "dotted",
                    "color": "#1958A6",
                },
            ],
        )
