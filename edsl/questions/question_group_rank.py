"""Assign distinct choices to named groups and rank them within each group."""

from html import escape
from typing import Optional

from pydantic import BaseModel, field_validator

from .decorators import inject_exception
from .exceptions import QuestionCreationValidationError
from .question_base import QuestionBase
from .response_validator_abc import ResponseValidatorABC


class GroupRankResponseValidator(ResponseValidatorABC):
    required_params = []
    valid_examples = []
    invalid_examples = []


class QuestionGroupRank(QuestionBase):
    """An answer maps each group label to its selected choices in rank order."""

    question_type = "group_rank"
    _response_model = None
    response_validator_class = GroupRankResponseValidator

    def __init__(
        self,
        question_name: str,
        question_text: str,
        question_options: list[str],
        group_labels: list[str],
        min_items: int = 0,
        max_items: Optional[int] = None,
        min_per_group: int = 0,
        max_per_group: Optional[int] = None,
        include_comment: bool = True,
        question_presentation: Optional[str] = None,
        answering_instructions: Optional[str] = None,
        choice_images: Optional[dict[str, dict]] = None,
    ):
        self.question_name = question_name
        self.question_text = question_text
        for labels in (question_options, group_labels):
            if (
                not isinstance(labels, list)
                or not labels
                or any(
                    not isinstance(label, str) or not label.strip() for label in labels
                )
                or len(set(labels)) != len(labels)
            ):
                raise QuestionCreationValidationError(
                    "Choices and groups each need distinct nonempty labels."
                )
        size = len(question_options)
        max_items = size if max_items is None else max_items
        max_per_group = size if max_per_group is None else max_per_group
        group_count = len(group_labels)
        for low, high in ((min_items, max_items), (min_per_group, max_per_group)):
            if (
                type(low) is not int
                or type(high) is not int
                or not 0 <= low <= high <= size
            ):
                raise QuestionCreationValidationError(
                    "Bounds must be whole numbers between zero and the number of choices."
                )
        if max(min_items, group_count * min_per_group) > min(
            max_items, group_count * max_per_group
        ):
            raise QuestionCreationValidationError(
                "Total and per-group bounds do not permit any assignment."
            )
        self._question_options = question_options.copy()
        if choice_images is not None:
            if not isinstance(choice_images, dict) or not choice_images.keys() <= set(question_options):
                raise QuestionCreationValidationError("Images must name existing group/rank choices.")
            for image in choice_images.values():
                if (
                    not isinstance(image, dict)
                    or image.keys() - {"field", "show_label", "width", "height", "alt"}
                    or any(type(image[k]) is not int or image[k] <= 0 for k in ("width", "height") if k in image)
                    or not isinstance(image.get("alt", ""), str)
                    or not isinstance(image.get("field"), str)
                    or not image["field"].isascii()
                    or not image["field"].isidentifier()
                    or image["field"].startswith("_")
                    or image["field"] == "all"
                    or type(image.get("show_label", True)) is not bool
                ):
                    raise QuestionCreationValidationError(
                        "Each card needs a public scenario image field and optional boolean show_label."
                    )
            self._choice_images = {key: spec.copy() for key, spec in choice_images.items()}
        self._group_labels = group_labels.copy()
        self._min_items = min_items
        self._max_items = max_items
        self._min_per_group = min_per_group
        self._max_per_group = max_per_group
        self.include_comment = include_comment
        self.question_presentation = question_presentation
        self.answering_instructions = answering_instructions

    @property
    def question_options(self):
        return self._question_options

    @question_options.setter
    def question_options(self, options):
        if (
            not isinstance(options, list)
            or len(options) != len(self._question_options)
            or set(options) != set(self._question_options)
        ):
            raise QuestionCreationValidationError(
                "A served permutation must preserve all group/rank choices."
            )
        self._question_options = options.copy()

    def _all_text(self):
        # Include picture dependencies in the same scenario checks as a
        # file named directly in the question stem.
        return super()._all_text() + "".join(
            "{{ scenario." + image["field"] + " }}" for image in self.choice_images.values()
        )

    @property
    def choice_images(self):
        """Images follow the stable choice key as the pool is shuffled and sorted."""
        return getattr(self, "_choice_images", {})

    @property
    def group_labels(self):
        return self._group_labels

    @property
    def min_items(self):
        return self._min_items

    @property
    def max_items(self):
        return self._max_items

    @property
    def min_per_group(self):
        return self._min_per_group

    @property
    def max_per_group(self):
        return self._max_per_group

    def create_response_model(self):
        groups, choices = set(self._group_labels), set(self._question_options)

        class GroupRankResponse(BaseModel):
            answer: dict[str, list[str]]
            comment: Optional[str] = None
            generated_tokens: Optional[str] = None

            @field_validator("answer")
            @classmethod
            def check_groups(cls, answer):
                if answer.keys() != groups:
                    raise ValueError("Include each authored group exactly once.")
                selected = set()
                for values in answer.values():
                    if not self._min_per_group <= len(values) <= self._max_per_group:
                        raise ValueError(
                            "Number of choices in a group is outside its bounds."
                        )
                    for value in values:
                        if value not in choices or value in selected:
                            raise ValueError(
                                "Each selected choice must be known and occur only once."
                            )
                        selected.add(value)
                if not self._min_items <= len(selected) <= self._max_items:
                    raise ValueError(
                        "Total number of selected choices is outside its bounds."
                    )
                return answer

        return GroupRankResponse

    def _simulate_answer(self, human_readable=False):
        # Fill the required minimum in every group before distributing extras.
        choices = iter(self._question_options)
        answer = {
            g: [next(choices) for _ in range(self._min_per_group)]
            for g in self._group_labels
        }
        extra = max(0, self._min_items - self._min_per_group * len(answer))
        for values in answer.values():
            count = min(extra, self._max_per_group - len(values))
            values.extend(next(choices) for _ in range(count))
            extra -= count
        return {"answer": answer}

    def _markdown_answer(self, view):
        return (
            "Choices: "
            + ", ".join(self.question_options)
            + "\n\n"
            + "\n".join(f"- {label}: ______" for label in self.group_labels)
        )

    @property
    def question_html_content(self):
        groups = "".join(
            f"<option>{escape(label)}</option>" for label in self.group_labels
        )
        return "".join(
            f"<fieldset><legend>{escape(choice)}</legend>"
            f'<label>Group <select><option value="">Unassigned</option>{groups}</select></label>'
            f'<label>Rank <input type="number" min="1" max="{self.max_per_group}"></label></fieldset>'
            for choice in self.question_options
        )

    @classmethod
    @inject_exception
    def example(cls):
        return cls(
            "reading",
            "Group the books and rank them within each group.",
            ["Dune", "Emma", "Solaris"],
            ["Read", "To read"],
            min_items=2,
        )
