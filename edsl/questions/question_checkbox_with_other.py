from __future__ import annotations

from typing import Any, Literal, Optional

from jinja2 import Template
from pydantic import BaseModel, Field, model_validator

from .decorators import inject_exception
from .write_in_options import primary_write_in, split_write_in
from .descriptors import OtherOptionTextDescriptor
from .question_check_box import CheckBoxResponseValidator, QuestionCheckBox


def create_checkbox_with_other_response_model(
    choices: list[Any],
    other_option_text: str,
    min_selections: Optional[int] = None,
    max_selections: Optional[int] = None,
    permissive: bool = False,
    exclusive_choices: Optional[list[Any]] = None,
    exclusive_other: bool = False,
    inline_other: Optional[str] = None,
    other_code: Optional[int] = None,
    write_in_options: Optional[dict[str, str]] = None,
):
    """Create a response model accepting choices and ``Other: value`` entries."""

    class CheckboxWithOtherResponse(BaseModel):
        answer: list[Any] = Field(description="List of selected choices")
        comment: Optional[str] = None
        generated_tokens: Optional[Any] = None

        @model_validator(mode="after")
        def validate_answer(self):
            prefix = other_option_text + ":"

            def written(value):
                return (
                    isinstance(value, str)
                    and value.startswith(prefix)
                    and value not in choices
                )

            selected_labels = self.answer
            if write_in_options:
                selected_labels = [
                    split_write_in(value, choices, write_in_options)[0]
                    for value in self.answer
                ]
                if len(set(selected_labels)) != len(selected_labels):
                    raise ValueError("Each choice can be selected only once")
            elif inline_other:
                if any(value in self.answer[:i] for i, value in enumerate(self.answer)):
                    raise ValueError("Each choice can be selected only once")
                selected = [
                    v
                    for v in self.answer
                    if v == other_option_text
                    or (other_code is not None and v == other_code)
                    or written(v)
                ]
                if len(selected) > 1:
                    raise ValueError(
                        "The inline write-in choice can be selected only once"
                    )
                if selected and inline_other == "required" and not written(selected[0]):
                    raise ValueError(
                        "Text is required for the selected write-in choice"
                    )
            has_exclusive_choice = any(
                choice in (exclusive_choices or [])
                or (
                    not write_in_options
                    and exclusive_other
                    and isinstance(choice, str)
                    and (
                        (choice == other_option_text or written(choice))
                        if inline_other
                        else choice.partition(":")[0].strip().casefold()
                        == other_option_text.casefold()
                    )
                )
                for choice in selected_labels
            )
            if has_exclusive_choice:
                if len(self.answer) != 1:
                    raise ValueError("Exclusive options must be selected by themselves")
            if not permissive and not has_exclusive_choice:
                if min_selections is not None and len(self.answer) < min_selections:
                    raise ValueError(f"Must select at least {min_selections} option(s)")
                if max_selections is not None and len(self.answer) > max_selections:
                    raise ValueError(f"Must select at most {max_selections} option(s)")

            if write_in_options:
                return self
            for choice in self.answer:
                if choice in choices or choice == other_option_text:
                    continue
                if inline_other:
                    if written(choice) and choice[len(prefix) :].strip():
                        continue
                    raise ValueError(f"Invalid inline write-in answer: {choice!r}")
                if isinstance(choice, str):
                    label, separator, custom_value = choice.partition(":")
                    if (
                        separator
                        and label.strip().casefold() == other_option_text.casefold()
                        and custom_value.strip()
                    ):
                        continue
                raise ValueError(
                    f"Invalid choice: {choice}. Must be one of: {choices}, "
                    f"or '{other_option_text}: <custom response>'"
                )
            return self

    return CheckboxWithOtherResponse


class CheckboxWithOtherResponseValidator(CheckBoxResponseValidator):
    """Validate checkbox responses that may contain custom ``Other`` values."""

    required_params = CheckBoxResponseValidator.required_params + [
        "other_option_text", "write_in_options"
    ]

    def validate(self, raw_edsl_answer_dict, *args, **kwargs):
        if self.write_in_options:
            # A text repair could turn an invalid write-in into a different choice.
            parsed = self._base_validate(self._preprocess(raw_edsl_answer_dict))
            return self._post_process(self._extract_answer(parsed))
        return super().validate(raw_edsl_answer_dict, *args, **kwargs)

    valid_examples = [
        (
            {"answer": ["Good", "Other: Fantastic"]},
            {
                "question_options": ["Good", "Great", "OK", "Bad"],
                "use_code": False,
                "other_option_text": "Other",
                "write_in_options": None,
                "exclusive_options": [],
            },
        )
    ]
    invalid_examples = [
        (
            {"answer": ["Unknown"]},
            {
                "question_options": ["Good", "Great", "OK", "Bad"],
                "use_code": False,
                "other_option_text": "Other",
                "write_in_options": None,
                "exclusive_options": [],
            },
            "Invalid choice",
        )
    ]


class QuestionCheckBoxWithOther(QuestionCheckBox):
    """A checkbox question that also accepts one or more custom responses.

    Custom responses use the form ``"Other: response text"`` and may appear
    in the same answer list as predefined options. To attach one text box
    per choice, set ``write_in_options`` to a mapping from listed labels to
    ``"optional"`` or ``"required"``. A choice counts once with or without text.
    """

    question_type = "checkbox_with_other"
    purpose = "When multiple options can be selected and custom responses are allowed"
    other_option_text = OtherOptionTextDescriptor()
    _response_model = None
    response_validator_class = CheckboxWithOtherResponseValidator

    def __init__(
        self,
        question_name: str,
        question_text: str,
        question_options: list[str] | str,
        min_selections: Optional[int] = None,
        max_selections: Optional[int] = None,
        include_comment: bool = True,
        use_code: bool = False,
        question_presentation: Optional[str] = None,
        answering_instructions: Optional[str] = None,
        permissive: bool = False,
        other_option_text: str = "Other",
        exclusive_options: Optional[list[str]] = None,
        inline_other: Optional[Literal["optional", "required"]] = None,
        write_in_options: Optional[dict[str, Literal["optional", "required"]]] = None,
        option_content: Optional[dict[str, list[str | dict]]] = None,
    ):
        super().__init__(
            question_name=question_name,
            question_text=question_text,
            question_options=question_options,
            min_selections=min_selections,
            max_selections=max_selections,
            include_comment=include_comment,
            use_code=use_code,
            question_presentation=question_presentation,
            answering_instructions=answering_instructions,
            permissive=permissive,
            exclusive_options=exclusive_options,
            option_content=option_content,
        )
        if option_content is not None and not (inline_other or write_in_options):
            raise ValueError("A picture write-in needs a listed option key.")
        if write_in_options is not None:
            if inline_other is not None:
                raise ValueError("Set either write_in_options or inline_other")
            other_option_text = primary_write_in(
                question_options, write_in_options, other_option_text, use_code
            )
            self._write_in_options = dict(write_in_options)
        self.other_option_text = other_option_text
        if inline_other is not None:
            if (
                inline_other not in ("optional", "required")
                # Rendering constructs a fresh question with the resolved
                # list. Validate the write-in position at that point.
                or not isinstance(question_options, (list, str))
                or (isinstance(question_options, list) and other_option_text not in question_options)
            ):
                raise ValueError(
                    "inline_other requires an optional or required write-in at a named option"
                )
            self._inline_other = inline_other

    @property
    def write_in_options(self):
        return getattr(self, "_write_in_options", None)

    @property
    def inline_other(self):
        """Text requirement for one write-in attached to an option in place."""
        return getattr(self, "_inline_other", None)

    def create_response_model(self):
        choices: list[Any]
        if self._use_code:
            choices = list(range(len(self.question_options)))
        else:
            choices = list(self.question_options)
        return create_checkbox_with_other_response_model(
            choices=choices,
            inline_other=self.inline_other,
            write_in_options=self.write_in_options,
            other_code=(
                self.question_options.index(self.other_option_text)
                if self.inline_other and self.use_code
                else None
            ),
            other_option_text=self.other_option_text,
            min_selections=self.min_selections,
            max_selections=self.max_selections,
            permissive=self.permissive,
            exclusive_other=self.other_option_text in self.exclusive_options,
            exclusive_choices=(
                [
                    self.question_options.index(option)
                    for option in self.exclusive_options
                ]
                if self._use_code
                else self.exclusive_options
            ),
        )

    def _simulate_answer(self, human_readable=True):
        result = super()._simulate_answer(human_readable=human_readable or bool(self.write_in_options))
        if self.write_in_options:
            result["answer"] = [
                f"{label}: sample" if self.write_in_options.get(label) == "required" else label
                for label in result["answer"]
            ]
        elif self.inline_other == "required":
            code = (
                self.question_options.index(self.other_option_text)
                if not human_readable
                else None
            )
            result["answer"] = [
                (
                    f"{self.other_option_text}: sample"
                    if v in (self.other_option_text, code)
                    else v
                )
                for v in result["answer"]
            ]
        return result

    def _translate_answer_code_to_answer(self, answer_codes, scenario=None):
        if not self._use_code:
            return list(answer_codes)
        translated = []
        for choice in answer_codes:
            if isinstance(choice, str) and (
                choice == self.other_option_text or ":" in choice
            ):
                translated.append(choice)
            else:
                translated.extend(
                    super()._translate_answer_code_to_answer([choice], scenario)
                )
        return translated

    @property
    def question_html_content(self) -> str:
        """Return checkbox inputs plus a text field for a custom response."""
        return Template("""
        {% for option in question_options %}
        <div>
        <input type="checkbox" id="{{ question_name }}_{{ loop.index0 }}"
               name="{{ question_name }}" value="{{ option|e }}">
        <label for="{{ question_name }}_{{ loop.index0 }}">{{ option|e }}</label>
        {% if write_in_options and option in write_in_options %}
        <input type="text" name="{{ question_name }}_other_text_{{ loop.index0 }}" aria-label="{{ option|e }}">
        {% elif inline_other and option == other_option_text %}
        <input type="text" name="{{ question_name }}_other_text" aria-label="{{ other_option_text }}">
        {% endif %}
        </div>
        {% endfor %}
        {% if not inline_other and not write_in_options %}
        <div>
        <input type="checkbox" id="{{ question_name }}_other"
               name="{{ question_name }}" value="{{ other_option_text }}">
        <label for="{{ question_name }}_other">{{ other_option_text }}</label>
        <input type="text" id="{{ question_name }}_other_text"
               name="{{ question_name }}_other_text" placeholder="Please specify">
        </div>
        {% endif %}
        """).render(
            question_name=self.question_name,
            inline_other=self.inline_other,
            write_in_options=self.write_in_options,
            question_options=self.question_options,
            other_option_text=self.other_option_text,
        )

    @classmethod
    @inject_exception
    def example(
        cls, include_comment: bool = False, use_code: bool = False
    ) -> "QuestionCheckBoxWithOther":
        return cls(
            question_name="foods",
            question_text="Which foods do you enjoy?",
            question_options=["Pizza", "Pasta", "Salad"],
            min_selections=1,
            max_selections=3,
            include_comment=include_comment,
            use_code=use_code,
        )


if __name__ == "__main__":
    import doctest

    doctest.testmod(optionflags=doctest.ELLIPSIS)
