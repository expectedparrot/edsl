from __future__ import annotations
from typing import Any, Optional, TYPE_CHECKING

import random
from ..utilities.jinja import safe_template as Template
from pydantic import (
    BaseModel,
    Field,
    model_validator,
    ValidationError,
    StrictFloat,
    StrictInt,
)
from typing import List, Literal, Annotated, Union

from .exceptions import QuestionAnswerValidationError, QuestionValueError
from ..scenarios import Scenario

from . import markdown_layout as md
from .option_content import OptionContentMixin, _checked_option_content
from .question_base import QuestionBase
from .descriptors import (
    IntegerDescriptor,
    QuestionOptionsDescriptor,
)
from .decorators import inject_exception
from .response_validator_abc import ResponseValidatorABC
from .probabilistic_response import ProbabilisticResponse

if TYPE_CHECKING:
    pass


class CheckboxResponse(BaseModel):
    """
    Base Pydantic model for validating checkbox responses.

    This model defines the structure and validation rules for responses to
    checkbox questions, ensuring that selected options are properly formatted
    as a list of choices.

    Attributes:
        answer: List of selected choices
        comment: Optional comment provided with the answer
        generated_tokens: Optional raw LLM output for token tracking

    Examples:
        >>> # Valid response with list of options
        >>> response = CheckboxResponse(answer=[0, 1])
        >>> response.answer
        [0, 1]

        >>> # Valid response with comment
        >>> response = CheckboxResponse(answer=[1], comment="This is my choice")
        >>> response.answer
        [1]
        >>> response.comment
        'This is my choice'

        >>> # Invalid non-list answer
        >>> try:
        ...     CheckboxResponse(answer=1)
        ... except Exception as e:
        ...     print("Validation error occurred")
        Validation error occurred
    """

    answer: List[Any]
    comment: Optional[str] = None
    generated_tokens: Optional[Any] = None


class InclusionProbabilityPayload(BaseModel):
    inclusion_probabilities: List[Union[StrictInt, StrictFloat]] = Field(
        description="One marginal inclusion probability per displayed option"
    )


class ProbabilisticCheckboxResponse(BaseModel):
    answer: InclusionProbabilityPayload
    comment: Optional[str] = None
    generated_tokens: Optional[Any] = None


def create_checkbox_response_model(
    choices: list,
    min_selections: Optional[int] = None,
    max_selections: Optional[int] = None,
    permissive: bool = False,
    exclusive_choices: Optional[list] = None,
):
    """
    Dynamically create a CheckboxResponse model with a predefined list of choices.

    This function creates a customized Pydantic model for checkbox questions that
    validates both the format of the response and any constraints on selection count.

    Args:
        choices: A list of allowed values for the answer field
        min_selections: Optional minimum number of selections required
        max_selections: Optional maximum number of selections allowed
        permissive: If True, constraints are not enforced

    Returns:
        A new Pydantic model class with appropriate validation

    Examples:
        >>> # Create model with constraints
        >>> choices = [0, 1, 2, 3]
        >>> ConstrainedModel = create_checkbox_response_model(
        ...     choices=choices,
        ...     min_selections=1,
        ...     max_selections=2
        ... )

        >>> # Valid response within constraints
        >>> response = ConstrainedModel(answer=[0, 1])
        >>> response.answer
        [0, 1]

        >>> # Too few selections fails validation
        >>> try:
        ...     ConstrainedModel(answer=[])
        ... except Exception as e:
        ...     "at least 1" in str(e)
        True

        >>> # Too many selections fails validation
        >>> try:
        ...     ConstrainedModel(answer=[0, 1, 2])
        ... except Exception as e:
        ...     "at most 2" in str(e)
        True

        >>> # Invalid choice fails validation
        >>> try:
        ...     ConstrainedModel(answer=[4])
        ... except Exception as e:
        ...     any(x in str(e) for x in ["Invalid choice", "not a valid enumeration member", "validation error"])
        True

        >>> # Permissive model ignores constraints
        >>> PermissiveModel = create_checkbox_response_model(
        ...     choices=choices,
        ...     min_selections=1,
        ...     max_selections=2,
        ...     permissive=True
        ... )
        >>> response = PermissiveModel(answer=[0, 1, 2])
        >>> len(response.answer)
        3
    """
    exclusive_choices = exclusive_choices or []

    # Convert the choices list to a tuple for use with Literal
    choice_tuple = tuple(choices)

    if permissive:
        # For permissive mode, we still validate the choice values but ignore count constraints
        class PermissiveCheckboxResponse(CheckboxResponse):
            """Checkbox response model with choices validation but no count constraints."""

            answer: Annotated[
                List[Literal[choice_tuple]],  # type: ignore[valid-type]
                Field(description="List of selected choices"),
            ]

            @model_validator(mode="after")
            def validate_choices(self):
                """Validate that each selected choice is valid."""
                for choice in self.answer:
                    if choice not in choices:
                        validation_error = ValidationError.from_exception_data(
                            title="CheckboxResponse",
                            line_errors=[
                                {
                                    "type": "value_error",
                                    "loc": ("answer",),
                                    "msg": f"Invalid choice: {choice}. Must be one of: {choices}",
                                    "input": choice,
                                    "ctx": {"error": "Invalid choice"},
                                }
                            ],
                        )
                        raise QuestionAnswerValidationError(
                            message=f"Invalid choice: {choice}. Must be one of: {choices}",
                            data=self.model_dump(),
                            model=self.__class__,
                            pydantic_error=validation_error,
                        )
                if any(choice in exclusive_choices for choice in self.answer):
                    if len(self.answer) != 1:
                        raise ValueError(
                            "Exclusive options must be selected by themselves"
                        )
                return self

        return PermissiveCheckboxResponse
    else:
        # For non-permissive mode, enforce both choice values and count constraints
        class ConstrainedCheckboxResponse(CheckboxResponse):
            """Checkbox response model with both choice and count constraints."""

            answer: Annotated[
                List[Literal[choice_tuple]],  # type: ignore[valid-type]
                Field(description="List of selected choices"),
            ]

            @model_validator(mode="after")
            def validate_selection_count(self):
                """Validate that the number of selections meets constraints."""
                has_exclusive_choice = any(
                    choice in exclusive_choices for choice in self.answer
                )
                if has_exclusive_choice:
                    if len(self.answer) != 1:
                        raise ValueError(
                            "Exclusive options must be selected by themselves"
                        )
                    return self
                if min_selections is not None and len(self.answer) < min_selections:
                    validation_error = ValidationError.from_exception_data(
                        title="CheckboxResponse",
                        line_errors=[
                            {
                                "type": "value_error",
                                "loc": ("answer",),
                                "msg": f"Must select at least {min_selections} option(s)",
                                "input": self.answer,
                                "ctx": {"error": "Too few selections"},
                            }
                        ],
                    )
                    raise QuestionAnswerValidationError(
                        message=f"Must select at least {min_selections} option(s), got {len(self.answer)}",
                        data=self.model_dump(),
                        model=self.__class__,
                        pydantic_error=validation_error,
                    )

                if max_selections is not None and len(self.answer) > max_selections:
                    validation_error = ValidationError.from_exception_data(
                        title="CheckboxResponse",
                        line_errors=[
                            {
                                "type": "value_error",
                                "loc": ("answer",),
                                "msg": f"Must select at most {max_selections} option(s)",
                                "input": self.answer,
                                "ctx": {"error": "Too many selections"},
                            }
                        ],
                    )
                    raise QuestionAnswerValidationError(
                        message=f"Must select at most {max_selections} option(s), got {len(self.answer)}",
                        data=self.model_dump(),
                        model=self.__class__,
                        pydantic_error=validation_error,
                    )

                # Also validate that each choice is valid
                for choice in self.answer:
                    if choice not in choices:
                        validation_error = ValidationError.from_exception_data(
                            title="CheckboxResponse",
                            line_errors=[
                                {
                                    "type": "value_error",
                                    "loc": ("answer",),
                                    "msg": f"Invalid choice: {choice}. Must be one of: {choices}",
                                    "input": choice,
                                    "ctx": {"error": "Invalid choice"},
                                }
                            ],
                        )
                        raise QuestionAnswerValidationError(
                            message=f"Invalid choice: {choice}. Must be one of: {choices}",
                            data=self.model_dump(),
                            model=self.__class__,
                            pydantic_error=validation_error,
                        )

                return self

        return ConstrainedCheckboxResponse


class CheckBoxResponseValidator(ResponseValidatorABC):
    """
    Validator for checkbox question responses.

    This class implements the validation and fixing logic for checkbox responses.
    It ensures that responses contain valid selections from the available options
    and that the number of selections meets any constraints.

    Attributes:
        required_params: List of required parameters for validation.
        valid_examples: Examples of valid responses for testing.
        invalid_examples: Examples of invalid responses for testing.

    Examples:
        >>> from edsl import QuestionCheckBox
        >>> q = QuestionCheckBox.example(use_code=True)
        >>> validator = q.response_validator

        >>> # Fix string to list
        >>> response = {"answer": 1}
        >>> fixed = validator.fix(response)
        >>> isinstance(fixed["answer"], list)
        True

        >>> # Extract selections from text
        >>> response = {"generated_tokens": "I choose options 0 and 2"}
        >>> fixed = validator.fix(response)
        >>> sorted(fixed["answer"])
        [0, 2]

        >>> # Fix comma-separated list
        >>> response = {"generated_tokens": "0, 1, 3"}
        >>> fixed = validator.fix(response)
        >>> sorted(fixed["answer"])
        [0, 1, 3]

        >>> # Preserve comments when fixing
        >>> response = {"answer": 1, "comment": "My explanation"}
        >>> fixed = validator.fix(response)
        >>> "comment" in fixed and fixed["comment"] == "My explanation"
        True
    """

    required_params = [
        "question_options",
        "min_selections",
        "max_selections",
        "use_code",
        "permissive",
        "probabilistic_response",
        "probabilistic_seed_context",
        "exclusive_options",
    ]

    def _post_process(self, edsl_answer_dict):
        contract = getattr(self, "probabilistic_response", None)
        if contract is None:
            return edsl_answer_dict

        payload = edsl_answer_dict["answer"]
        if isinstance(payload, BaseModel):
            payload = payload.model_dump()
        try:
            probabilities = contract.validate(
                payload["inclusion_probabilities"], len(self.question_options)
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise QuestionAnswerValidationError(
                message=str(exc),
                data=edsl_answer_dict,
                model=self.response_model,
                pydantic_error=exc,
            ) from exc

        resolution = contract.resolve(
            probabilities,
            context=getattr(self, "probabilistic_seed_context", None),
        )[0]
        if contract.resolution == "none":
            answer = None
        else:
            indices = resolution["indices"]
            answer = (
                indices
                if self.use_code
                else [self.question_options[index] for index in indices]
            )

        edsl_answer_dict["answer"] = answer
        edsl_answer_dict["distribution"] = probabilities
        edsl_answer_dict["resolution_draw"] = resolution["draw"]
        edsl_answer_dict["resolution_seed"] = resolution["seed"]
        edsl_answer_dict["resolution_method"] = resolution["method"]
        return edsl_answer_dict

    valid_examples = [
        (
            {"answer": [1, 2]},
            {
                "question_options": ["Good", "Great", "OK", "Bad"],
                "exclusive_options": [],
            },
        )
    ]

    invalid_examples = [
        (
            {"answer": [-1]},
            {
                "question_options": ["Good", "Great", "OK", "Bad"],
                "exclusive_options": [],
            },
            "Invalid choice",
        ),
        (
            {"answer": 1},
            {
                "question_options": ["Good", "Great", "OK", "Bad"],
                "exclusive_options": [],
            },
            "value is not a valid list",
        ),
        (
            {"answer": [1, 2, 3, 4]},
            {
                "question_options": ["Good", "Great", "OK", "Bad"],
                "min_selections": 1,
                "max_selections": 2,
                "exclusive_options": [],
            },
            "Must select at most 2",
        ),
    ]

    def fix(self, response, verbose=False):
        """
        Fix common issues in checkbox responses.

        This method attempts to extract valid selections from responses with
        format issues. It can handle:
        1. Single values that should be lists
        2. Comma-separated strings in answer field or generated_tokens
        3. Finding option indices mentioned in text

        Args:
            response: The response dictionary to fix
            verbose: If True, print information about the fixing process

        Returns:
            A fixed version of the response dictionary with a valid list of selections

        Notes:
            - First tries to convert to a list if the answer is not already a list
            - Then tries to parse comma-separated values from answer or generated_tokens
            - Finally tries to find option indices mentioned in the text
            - Preserves any comment in the original response
        """
        if verbose:
            print("Invalid response of QuestionCheckBox was: ", response)

        if self.exclusive_options:
            # Generic repair extracts a subset of recognizable options. Doing so
            # could turn a contradictory selection into an exclusive answer.
            return response

        # Check if answer exists and is a comma-separated string (common LLM output format)
        if (
            "answer" in response
            and isinstance(response["answer"], str)
            and "," in response["answer"]
        ):
            if verbose:
                print(f"Parsing comma-separated answer string: {response['answer']}")

            # Split by commas and strip whitespace
            proposed_list = response["answer"].split(",")
            proposed_list = [item.strip() for item in proposed_list]

            # Try to convert to integers if use_code is True
            if self.use_code:
                try:
                    proposed_list = [int(i) for i in proposed_list]
                except ValueError:
                    # If we can't convert to integers, try to match values to indices
                    if verbose:
                        print(
                            "Could not convert comma-separated values to integers, trying to match options"
                        )

                    # Try to match option text values to their indices
                    index_map = {}
                    for i, option in enumerate(self.question_options):
                        index_map[option.lower().strip()] = i

                    converted_list = []
                    for item in proposed_list:
                        item_lower = item.lower().strip()
                        if item_lower in index_map:
                            converted_list.append(index_map[item_lower])

                    if converted_list:
                        proposed_list = converted_list

            if verbose:
                print("Proposed solution from comma separation is: ", proposed_list)

            proposed_data = {
                "answer": proposed_list,
                "comment": response.get("comment"),
                "generated_tokens": response.get("generated_tokens"),
            }

            # Try validating with the proposed solution
            try:
                validated = self._base_validate(proposed_data)
                return validated.model_dump()
            except Exception as e:
                if verbose:
                    print(f"Comma-separated solution invalid: {e}")

        # If answer exists but is not a list, convert it to a list
        elif "answer" in response and not isinstance(response["answer"], list):
            if verbose:
                print(f"Converting non-list answer {response['answer']} to a list")
            answer_value = response["answer"]
            response = {**response, "answer": [answer_value]}

            # Try validating the fixed response
            try:
                validated = self._base_validate(response)
                return validated.model_dump()
            except Exception:
                if verbose:
                    print("Converting to list didn't fix the issue")

        # Try parsing from generated_tokens if present
        response_text = response.get("generated_tokens")
        if response_text and isinstance(response_text, str):
            # Try comma-separated list first
            if "," in response_text:
                proposed_list = response_text.split(",")
                proposed_list = [item.strip() for item in proposed_list]

                if self.use_code:
                    try:
                        proposed_list = [int(i) for i in proposed_list]
                    except ValueError:
                        # If we can't convert to integers, try to match values to indices
                        if verbose:
                            print(
                                "Could not convert comma-separated values to integers, trying to match options"
                            )

                        # Try to match option text values to their indices
                        index_map = {}
                        for i, option in enumerate(self.question_options):
                            index_map[option.lower().strip()] = i

                        converted_list = []
                        for item in proposed_list:
                            item_lower = item.lower().strip()
                            if item_lower in index_map:
                                converted_list.append(index_map[item_lower])

                        if converted_list:
                            proposed_list = converted_list

                if verbose:
                    print("Proposed solution from comma separation is: ", proposed_list)

                proposed_data = {
                    "answer": proposed_list,
                    "comment": response.get("comment"),
                    "generated_tokens": response.get("generated_tokens"),
                }

                # Try validating with the proposed solution
                try:
                    validated = self._base_validate(proposed_data)
                    return validated.model_dump()
                except Exception as e:
                    if verbose:
                        print(f"Comma-separated solution invalid: {e}")

            # Try finding option indices mentioned in the text
            matches = []
            for index, option in enumerate(self.question_options):
                if self.use_code:
                    if str(index) in response_text:
                        matches.append(index)
                else:
                    if option in response_text:
                        matches.append(option)

            if matches:
                if verbose:
                    print(f"Found options mentioned in text: {matches}")

                proposed_data = {
                    "answer": matches,
                    "comment": response.get("comment"),
                    "generated_tokens": response.get("generated_tokens"),
                }

                # Try validating with the proposed solution
                try:
                    validated = self._base_validate(proposed_data)
                    return validated.model_dump()
                except Exception as e:
                    if verbose:
                        print(f"Text matching solution invalid: {e}")

        # Try partial matching on answer field if it's a string or list of strings
        # Only apply partial matching when use_code=False (when answers should be option text values)
        if "answer" in response and not self.use_code:
            answer_value = response["answer"]
            # Handle both single string and list of strings
            answer_list = (
                answer_value if isinstance(answer_value, list) else [answer_value]
            )

            if all(isinstance(item, str) for item in answer_list):
                if verbose:
                    print(f"Attempting partial match for answer: {answer_list}")

                partial_matches = []
                for answer_item in answer_list:
                    # Try exact match first
                    if answer_item in self.question_options:
                        partial_matches.append(answer_item)
                        continue

                    # Try partial matching - check if answer_item is a prefix/substring of any option
                    answer_item_lower = answer_item.lower().strip()
                    best_match = None
                    for option in self.question_options:
                        option_lower = option.lower().strip()
                        # Check if the answer is a prefix or the option starts with the answer
                        if option_lower.startswith(answer_item_lower):
                            best_match = option
                            break
                        # Also check if answer appears at the start (before a colon/dash)
                        if ":" in option_lower or "-" in option_lower:
                            prefix = (
                                option_lower.split(":")[0].strip()
                                if ":" in option_lower
                                else option_lower.split("-")[0].strip()
                            )
                            if (
                                prefix == answer_item_lower
                                or answer_item_lower.startswith(prefix)
                            ):
                                best_match = option
                                break

                    if best_match:
                        partial_matches.append(best_match)
                        if verbose:
                            print(f"Matched '{answer_item}' to '{best_match}'")

                if partial_matches and len(partial_matches) == len(answer_list):
                    if verbose:
                        print(f"Successfully matched all answers: {partial_matches}")

                    proposed_data = {
                        "answer": partial_matches,
                        "comment": response.get("comment"),
                        "generated_tokens": response.get("generated_tokens"),
                    }

                    # Try validating with the proposed solution
                    try:
                        validated = self._base_validate(proposed_data)
                        return validated.model_dump()
                    except Exception as e:
                        if verbose:
                            print(f"Partial matching solution invalid: {e}")

        # If nothing worked, return the original response
        return response


class QuestionCheckBox(OptionContentMixin, QuestionBase):
    """
    A question that prompts the agent to select multiple options from a list.

    QuestionCheckBox allows agents to select one or more items from a predefined
    list of options. It's useful for "select all that apply" scenarios, multi-select
    preferences, or any question where multiple valid selections are possible.

    Attributes:
        question_type (str): Identifier for this question type, set to "checkbox".
        purpose (str): Brief description of when to use this question type.
        question_options: List of available options to select from.
        min_selections: Optional minimum number of selections required.
        max_selections: Optional maximum number of selections allowed.
        _response_model: Initially None, set by create_response_model().
        response_validator_class: Class used to validate and fix responses.

    Examples:
        >>> # Basic creation works
        >>> q = QuestionCheckBox.example()
        >>> q.question_type
        'checkbox'

        >>> # Create preferences question with selection constraints
        >>> q = QuestionCheckBox(
        ...     question_name="favorite_fruits",
        ...     question_text="Which fruits do you like?",
        ...     question_options=["Apple", "Banana", "Cherry", "Durian", "Elderberry"],
        ...     min_selections=1,
        ...     max_selections=3
        ... )
        >>> q.question_options
        ['Apple', 'Banana', 'Cherry', 'Durian', 'Elderberry']
        >>> q.min_selections
        1
        >>> q.max_selections
        3
    """

    question_type = "checkbox"
    purpose = "When options are known and limited"
    question_options = QuestionOptionsDescriptor()
    min_selections = IntegerDescriptor(none_allowed=True)
    max_selections = IntegerDescriptor(none_allowed=True)

    _response_model = None
    response_validator_class = CheckBoxResponseValidator

    @property
    def exclusive_options(self) -> list[str]:
        """Options that are valid only when selected by themselves."""
        return list(getattr(self, "_exclusive_options", []))

    def __init__(
        self,
        question_name: str,
        question_text: str,
        question_options: list[str],
        min_selections: Optional[int] = None,
        max_selections: Optional[int] = None,
        include_comment: bool = True,
        use_code: bool = False,
        question_presentation: Optional[str] = None,
        answering_instructions: Optional[str] = None,
        permissive: bool = False,
        probabilistic_response: ProbabilisticResponse | dict | None = None,
        exclusive_options: Optional[list[str]] = None,
        option_content: dict[str, list[str | dict]] | None = None,
        option_labels: dict[str, str] | None = None,
        option_groups: dict[str, str] | None = None,
        option_sample_size: int | None = None,
    ):
        """
        Initialize a new checkbox question.

        Args:
            question_name: Identifier for the question, used in results and templates.
                          Must be a valid Python variable name.
            question_text: The actual text of the question to be asked.
            question_options: List of options the agent can select from.
            min_selections: Optional minimum number of options that must be selected.
            max_selections: Optional maximum number of options that can be selected.
            include_comment: Whether to allow comments with the answer.
            use_code: If True, use indices (0,1,2...) instead of option text values.
            option_labels: Text to display for each answer key when use_code is False.
            option_groups: Map every option to its contiguous group heading.
            option_sample_size: Number of choices to draw without replacement for each interview.
            question_presentation: Optional custom presentation template.
            answering_instructions: Optional additional instructions.
            permissive: If True, ignore selection count constraints during validation.

        Examples:
            >>> q = QuestionCheckBox(
            ...     question_name="symptoms",
            ...     question_text="Select all symptoms you are experiencing:",
            ...     question_options=["Fever", "Cough", "Headache", "Fatigue"],
            ...     min_selections=1
            ... )
            >>> q.question_name
            'symptoms'

            >>> # Question with both min and max
            >>> q = QuestionCheckBox(
            ...     question_name="pizza_toppings",
            ...     question_text="Choose 2-4 toppings for your pizza:",
            ...     question_options=["Cheese", "Pepperoni", "Mushroom", "Onion",
            ...                       "Sausage", "Bacon", "Pineapple"],
            ...     min_selections=2,
            ...     max_selections=4
            ... )
        """
        self.question_name = question_name
        self.question_text = question_text

        # Validate min_selections and max_selections
        if min_selections is not None and min_selections < 0:
            raise ValueError(
                f"min_selections must be non-negative, got {min_selections}"
            )
        if max_selections is not None and max_selections < 0:
            raise ValueError(
                f"max_selections must be non-negative, got {max_selections}"
            )

        self.min_selections = min_selections
        self.max_selections = max_selections
        self.question_options = question_options
        if option_sample_size is not None:
            if (type(option_sample_size) is not int or not isinstance(question_options, list)
                    or not 1 <= option_sample_size <= len(question_options)
                    or any(n is not None and (type(n) is not int or n > option_sample_size)
                           for n in (min_selections, max_selections))
                    or (min_selections is not None and max_selections is not None and min_selections > max_selections)
                    or any(not isinstance(k, str) or "{{" in k or "{%" in k for k in question_options)
                    or len(set(question_options)) != len(question_options)
                    or use_code or exclusive_options or probabilistic_response
                    or option_groups is not None or option_labels is not None):
                raise QuestionValueError(
                    "Checkbox samples need distinct fixed options and selection limits within the sample."
                )
            self._option_sample_size = option_sample_size
        if option_content is not None:
            if use_code:
                raise QuestionValueError("option_content uses answer keys without enumeration.")
            self._option_content = _checked_option_content(question_options, option_content)
        if option_labels is not None:
            from .option_content import checked_option_labels

            self._option_labels = checked_option_labels(
                question_options, option_labels,
                incompatible=use_code or option_content is not None,
            )
        if option_groups is not None:
            from itertools import groupby

            if (
                not isinstance(question_options, list) or not isinstance(option_groups, dict)
                or not all(isinstance(k, str) and k.strip() for k in question_options)
                or set(option_groups) != set(question_options)
                or not all(isinstance(v, str) and v.strip() for v in option_groups.values())
                or any("{" in v or "}" in v for v in [*option_groups, *option_groups.values()])
                or option_content is not None or use_code
            ):
                raise QuestionValueError("option_groups requires one literal heading per fixed answer key.")
            runs = [heading for heading, _ in groupby(question_options, option_groups.__getitem__)]
            if len(runs) != len(set(runs)):
                raise QuestionValueError("Each option group must be contiguous.")
            self._option_groups = dict(option_groups)
        if exclusive_options is not None and (
            not isinstance(exclusive_options, list)
            or not all(isinstance(label, str) for label in exclusive_options)
        ):
            raise QuestionValueError(
                "exclusive_options must be a list of option labels"
            )
        exclusive_options = list(exclusive_options or [])
        if len(exclusive_options) != len(set(exclusive_options)):
            raise QuestionValueError("exclusive_options must not contain duplicates")
        unknown_exclusive_options = (
            [option for option in exclusive_options if option not in question_options]
            if isinstance(question_options, list)
            else []
        )
        if unknown_exclusive_options:
            raise QuestionValueError(
                "exclusive_options must exactly match question_options; unknown: "
                f"{unknown_exclusive_options}"
            )
        if exclusive_options:
            self._exclusive_options = exclusive_options

        self._include_comment = include_comment
        self._use_code = use_code
        self.permissive = permissive
        self._probabilistic_response = ProbabilisticResponse.from_value(
            probabilistic_response
        )
        if self._probabilistic_response is not None:
            if self.exclusive_options:
                raise QuestionValueError(
                    "exclusive_options cannot be combined with probabilistic_response"
                )
            if self._probabilistic_response.representation != "inclusion_probabilities":
                raise ValueError(
                    "Checkbox probabilistic responses require "
                    "representation='inclusion_probabilities'."
                )
            if min_selections is not None or max_selections is not None:
                raise ValueError(
                    "Independent inclusion probabilities cannot be combined with "
                    "min_selections or max_selections because conditioning would "
                    "change the supplied marginal probabilities."
                )

        self.question_presentation = question_presentation
        self.answering_instructions = answering_instructions

    def create_response_model(self):
        """
        Create a response model with the appropriate constraints.

        This method creates a Pydantic model customized with the options and
        selection count constraints specified for this question instance.

        Returns:
            A Pydantic model class tailored to this question's constraints.

        Examples:
            >>> q = QuestionCheckBox.example(use_code=True)
            >>> model = q.create_response_model()
            >>> model(answer=[0, 2])  # Select first and third options
            ConstrainedCheckboxResponse(answer=[0, 2], comment=None, generated_tokens=None)
        """
        if self.probabilistic_response is not None:
            return ProbabilisticCheckboxResponse
        if not self._use_code:
            # Use option text values as valid choices
            return create_checkbox_response_model(
                self.question_options,
                min_selections=self.min_selections,
                max_selections=self.max_selections,
                permissive=self.permissive,
                exclusive_choices=self.exclusive_options,
            )
        else:
            # Use option indices (0, 1, 2...) as valid choices
            return create_checkbox_response_model(
                list(range(len(self.question_options))),
                min_selections=self.min_selections,
                max_selections=self.max_selections,
                permissive=self.permissive,
                exclusive_choices=[
                    self.question_options.index(option)
                    for option in self.exclusive_options
                ],
            )

    @property
    def probabilistic_response(self) -> ProbabilisticResponse | None:
        return self._probabilistic_response

    @property
    def probabilistic_seed_context(self) -> dict | None:
        return getattr(self, "_probabilistic_seed_context", None)

    def to_dict(self, add_edsl_version: bool = True):
        data = super().to_dict(add_edsl_version=add_edsl_version)
        if self.probabilistic_response is not None:
            data["probabilistic_response"] = self.probabilistic_response.to_dict()
        return data

    def _translate_answer_code_to_answer(
        self, answer_codes, scenario: "Optional[Scenario]" = None
    ):
        """
        Translate the answer codes to the actual answer text.

        For checkbox questions with use_code=True, the agent responds with
        option indices (e.g., [0, 1]) which need to be translated to their
        corresponding option text values (e.g., ["Option A", "Option B"]).

        Args:
            answer_codes: List of selected option indices or values
            scenario: Optional scenario with variables for template rendering

        Returns:
            List of selected option texts

        Examples:
            >>> q = QuestionCheckBox(
            ...     question_name="example",
            ...     question_text="Select options:",
            ...     question_options=["A", "B", "C"],use_code=True
            ... )
            >>> q._translate_answer_code_to_answer([0, 2])
            ['A', 'C']
        """
        scenario = scenario or Scenario()
        translated_options = [
            Template(str(option)).render(scenario) for option in self.question_options
        ]
        translated_codes = []
        for answer_code in answer_codes:
            if self._use_code:
                translated_codes.append(translated_options[int(answer_code)])
            else:
                translated_codes.append(answer_code)
        return translated_codes

    def _simulate_answer(self, human_readable=True):
        """
        Simulate a valid answer for debugging purposes.

        This method generates a random valid answer for the checkbox question,
        useful for testing and demonstrations.

        Args:
            human_readable: If True, return option text values; if False, return indices

        Returns:
            A dictionary with a valid random answer

        Examples:
            >>> q = QuestionCheckBox.example()
            >>> answer = q._simulate_answer(human_readable=False)
            >>> len(answer["answer"]) >= q.min_selections
            True
            >>> len(answer["answer"]) <= q.max_selections
            True
        """
        from edsl.utilities.utilities import random_string

        options = list(self.question_options)
        minimum = self.min_selections if self.min_selections is not None else 1
        maximum = (
            self.max_selections if self.max_selections is not None else len(options)
        )
        regular = [
            i
            for i, option in enumerate(options)
            if option not in self.exclusive_options
        ]
        exclusive = [
            i for i, option in enumerate(options) if option in self.exclusive_options
        ]
        upper = min(maximum, len(regular))
        if exclusive and (minimum > upper or random.choice([True, False])):
            indices = [random.choice(exclusive)]
        else:
            count = random.randint(min(minimum, upper), upper)
            indices = random.sample(regular, count)
        answer = [options[i] for i in indices] if human_readable else indices
        return {"answer": answer, "comment": random_string()}

    def _markdown_answer(self, view):
        if self.probabilistic_response is not None:
            return "Give the inclusion probability for each option.\n\n" + md.options(
                self, "·"
            )
        instruction = md.select_count(self.min_selections, self.max_selections)
        return f"{instruction}\n\n" + md.options(self, "☐")

    @property
    def option_sample_size(self) -> int | None:
        """Number of options sampled once by the interview's option draw."""
        return getattr(self, "_option_sample_size", None)

    @property
    def option_groups(self) -> dict[str, str] | None:
        """Heading by answer key, independent of the direction drawn."""
        return getattr(self, "_option_groups", None)

    @property
    def option_labels(self) -> dict[str, str] | None:
        """Display text by stable answer key."""
        return getattr(self, "_option_labels", None)

    @property
    def question_html_content(self) -> str:
        """
        Generate HTML content for rendering the question in web interfaces.

        This property generates HTML markup for the question when it needs to be
        displayed in web interfaces or HTML contexts. For a checkbox question,
        this is a set of checkbox input elements, one for each option.

        Returns:
            str: HTML markup for rendering the question.
        """
        instructions = ""
        if self.min_selections is not None:
            instructions += f"Select at least {self.min_selections} option(s). "
        if self.max_selections is not None:
            instructions += f"Select at most {self.max_selections} option(s)."

        question_html_content = Template(
            """
        <p>{{ instructions }}</p>
        {% for option in question_options %}
        {% if option_groups and (loop.first or option_groups[option] != option_groups[question_options[loop.index0 - 1]]) %}
        <strong>{{ option_groups[option] | e }}</strong>
        {% endif %}
        <div>
        <input type="checkbox" id="{{ option | e }}" name="{{ question_name | e }}" value="{{ option | e }}">
        <label for="{{ option | e }}">{{ option_labels.get(option, option) | e }}</label>
        </div>
        {% endfor %}
        """
        ).render(
            instructions=instructions,
            option_labels=self.option_labels or {},
            option_groups=self.option_groups,
            question_name=self.question_name,
            question_options=self.question_options,
        )
        return question_html_content

    ################
    # Helpful methods
    ################
    @classmethod
    @inject_exception
    def example(cls, include_comment=False, use_code=False) -> QuestionCheckBox:
        """
        Create an example instance of a checkbox question.

        This class method creates a predefined example of a checkbox question
        for demonstration, testing, and documentation purposes.

        Args:
            include_comment: Whether to include a comment field with the answer.
            use_code: Whether to use indices (True) or values (False) for answer codes.

        Returns:
            QuestionCheckBox: An example checkbox question.

        Examples:
            >>> q = QuestionCheckBox.example()
            >>> q.question_name
            'never_eat'
            >>> len(q.question_options)
            5
            >>> q.min_selections
            2
            >>> q.max_selections
            5
        """
        return cls(
            question_name="never_eat",
            question_text="Which of the following foods would you eat if you had to?",
            question_options=[
                "soggy meatpie",
                "rare snails",
                "mouldy bread",
                "panda milk custard",
                "McDonalds",
            ],
            min_selections=2,
            max_selections=5,
            use_code=use_code,
            include_comment=include_comment,
        )


def main():
    """
    Demonstrate the functionality of the QuestionCheckBox class.

    This function creates an example checkbox question and demonstrates its
    key features including validation, serialization, and answer simulation.
    It's primarily intended for testing and development purposes.

    Note:
        This function will be executed when the module is run directly,
        but not when imported.
    """
    print("Creating a QuestionCheckBox example...")
    q = QuestionCheckBox.example()
    print(f"Question text: {q.question_text}")
    print(f"Question name: {q.question_name}")
    print(f"Question options: {q.question_options}")
    print(f"Min selections: {q.min_selections}")
    print(f"Max selections: {q.max_selections}")

    # Validate an answer
    print("\nValidating an answer...")
    valid_answer = {"answer": [1, 2], "comment": "I like these foods"}
    validated = q._validate_answer(valid_answer)
    print(f"Validated answer: {validated}")

    # Translate answer codes
    print("\nTranslating answer codes...")
    translated = q._translate_answer_code_to_answer([1, 2])
    print(f"Translated answer: {translated}")

    # Simulate answers
    print("\nSimulating answers...")
    simulated_human = q._simulate_answer(human_readable=True)
    print(f"Simulated human-readable answer: {simulated_human}")

    simulated_codes = q._simulate_answer(human_readable=False)
    print(f"Simulated code answer: {simulated_codes}")

    # Validate simulated answer
    validated_simulated = q._validate_answer(simulated_codes)
    print(f"Validated simulated answer: {validated_simulated}")

    # Serialization demonstration
    print("\nTesting serialization...")
    serialized = q.to_dict()
    print(f"Serialized question (keys): {list(serialized.keys())}")
    deserialized = QuestionBase.from_dict(serialized)
    print(
        f"Deserialization successful: {deserialized.question_text == q.question_text}"
    )

    # Run doctests
    print("\nRunning doctests...")
    import doctest

    doctest.testmod(optionflags=doctest.ELLIPSIS)
    print("Doctests completed")


if __name__ == "__main__":
    import doctest

    doctest.testmod(optionflags=doctest.ELLIPSIS)

    # Uncomment to run demonstration
    # main()
