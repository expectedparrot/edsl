"""
question_matrix.py

Module implementing the matrix question type with Pydantic validation
"""

from __future__ import annotations
from typing import Union, Optional, Dict, List, Any, Type, Literal
import random
import json
import re

from pydantic import (
    BaseModel,
    Field,
    create_model,
    ValidationError,
    model_validator,
    ConfigDict,
)
from jinja2 import Template

from . import markdown_layout as md
from .question_base import QuestionBase
from .descriptors import (
    QuestionOptionsDescriptor,
    OptionLabelDescriptor,
    QuestionTextDescriptor,
)
from .response_validator_abc import ResponseValidatorABC
from .decorators import inject_exception

from .exceptions import (
    QuestionCreationValidationError,
    QuestionAnswerValidationError,
)


def visible_item_labels(rows, labels):
    """Limit a dynamic label bank to the keys selected for this interview."""
    if any(row not in labels for row in rows):
        raise QuestionCreationValidationError("Missing item_labels for resolved matrix row")
    return {row: labels[row] for row in rows}


def visible_column_labels(keys, labels):
    """Return only the headings for distinct, resolved answer keys."""
    if (not isinstance(keys, list) or not keys
            or any(not isinstance(key, str) or key not in labels for key in keys)
            or len(set(keys)) != len(keys)):
        from .exceptions import QuestionValueError

        raise QuestionValueError("Expected distinct matrix column keys with headings.")
    return {key: labels[key] for key in keys}


class MatrixResponseBase(BaseModel):
    """
    Base model for matrix question responses.

    Attributes:
        answer: A dictionary mapping each item to a selected option
        comment: Optional comment about the selections
        generated_tokens: Optional token usage data

    Examples:
        >>> # Valid response with two items
        >>> model = MatrixResponseBase(answer={"Item1": 1, "Item2": 2})
        >>> model.answer
        {'Item1': 1, 'Item2': 2}

        >>> # Valid response with a comment
        >>> model = MatrixResponseBase(
        ...     answer={"Item1": "Yes", "Item2": "No"},
        ...     comment="This is my reasoning"
        ... )
        >>> model.comment
        'This is my reasoning'
    """

    answer: Dict[str, Any]
    comment: Optional[str] = None
    generated_tokens: Optional[Any] = None


def create_matrix_response(
    question_items: List[str],
    question_options: List[Union[int, str, float]],
    permissive: bool = False,
    items_with_text: Optional[List[str]] = None,
    allow_partial: bool = False,
    unique_columns: bool = False,
    neutral_option: Optional[str] = None,
    min_non_neutral: int = 0,
    max_non_neutral: Optional[int] = None,
    require_all_columns: bool = False,
) -> Type[BaseModel]:
    """
    Create a dynamic Pydantic model for matrix questions with appropriate validation.

    Args:
        question_items: List of items that need responses
        question_options: List of allowed options for each item
        permissive: If True, allows any values and additional items

    Returns:
        A Pydantic model class for validating matrix responses

    Examples:
        >>> # Create a model for a 2x3 matrix
        >>> Model = create_matrix_response(
        ...     ["Item1", "Item2"],
        ...     [1, 2, 3]
        ... )
        >>> # Valid response
        >>> response = Model(answer={"Item1": 1, "Item2": 2})
        >>> isinstance(response.answer, BaseModel)
        True
        >>> response.answer.Item1
        1
        >>> response.answer.Item2
        2

        >>> # Invalid: missing an item
        >>> try:
        ...     Model(answer={"Item1": 1})
        ... except Exception:
        ...     print("Validation error occurred")
        Validation error occurred

        >>> # Invalid: invalid option value
        >>> try:
        ...     Model(answer={"Item1": 4, "Item2": 2})
        ... except Exception:
        ...     print("Validation error occurred")
        Validation error occurred
    """
    # Convert question_options to a tuple for Literal type
    option_tuple = tuple(question_options)

    # If non-permissive, build a Literal for each valid option
    # e.g. Literal[1,2,3] or Literal["Yes","No"] or a mix
    if not permissive:
        # If question_options is empty (edge case), fall back to 'Any'
        if question_options:
            AllowedOptions = Literal[option_tuple]  # type: ignore
        else:
            AllowedOptions = Any
    else:
        # Permissive => let each item be anything
        AllowedOptions = Any

    def check_columns(answer):
        if neutral_option is not None:
            count = sum(choice != neutral_option for choice in answer.values())
            if not min_non_neutral <= count <= max_non_neutral:
                raise ValueError(f"Choose between {min_non_neutral} and {max_non_neutral} non-neutral rows")
        if unique_columns:
            selected = [v.get("choice") if isinstance(v, dict) else v for v in answer.values()]
            if len(set(selected)) != len(selected):
                raise ValueError("Choose each matrix column at most once")
            if require_all_columns and len(selected) != len(question_options):
                raise ValueError("Choose a different row for every column")

    if allow_partial:
        row_labels = Literal[tuple(question_items)]
        row_codes = {str(i): row for i, row in enumerate(question_items)}
        column_codes = {str(i): col for i, col in enumerate(question_options)}

        class PartialMatrixResponse(MatrixResponseBase):
            model_config = ConfigDict(extra="allow" if permissive else "forbid")
            answer: Dict[row_labels, AllowedOptions]

            @model_validator(mode="before")
            @classmethod
            def decode_displayed_codes(cls, data):
                answer = data.get("answer") if isinstance(data, dict) else None
                if not isinstance(answer, dict) or not answer:
                    return data
                # Stored answers use labels, which can themselves look like indices.
                # The model prompt uses displayed row and column codes.
                if not all(str(key).isdecimal() for key in answer):
                    return data
                if not data.get("generated_tokens") and all(
                    key in question_items for key in answer
                ):
                    return data
                try:
                    decoded = {
                        row_codes[str(row)]: column_codes[str(column)]
                        for row, column in answer.items()
                    }
                except KeyError as error:
                    raise ValueError(
                        f"Unknown matrix row or column code {error}"
                    ) from error
                if len(decoded) != len(answer):
                    raise ValueError("Duplicate matrix row code")
                return {**data, "answer": decoded}

            @model_validator(mode="after")
            def validate_column_use(self):
                check_columns(self.answer)
                return self

        return PartialMatrixResponse

    # Build field definitions for the answer submodel
    field_definitions = {}
    items_with_text = items_with_text or []
    for item in question_items:
        if item in items_with_text:
            RowAnswer = create_model(
                "MatrixRowTextAnswer",
                choice=(AllowedOptions, Field(...)),
                text=(Optional[str], Field(None)),
            )
            field_definitions[item] = (RowAnswer, Field(...))
        else:
            field_definitions[item] = (AllowedOptions, Field(...))  # required field

    # Dynamically create the submodel
    MatrixAnswerSubModel = create_model(
        "MatrixAnswerSubModel", __base__=BaseModel, **field_definitions
    )

    # Create the full response model with custom validation
    class MatrixResponse(MatrixResponseBase):
        """
        Model for matrix question responses with validation for specific items and options.
        """

        answer: MatrixAnswerSubModel  # Use the dynamically created submodel

        @model_validator(mode="before")
        @classmethod
        def check_grid_rows(cls, data):
            if neutral_option is not None and isinstance(data, dict) and isinstance(data.get("answer"), dict):
                # Decode only a complete grid of displayed codes. Region names
                # themselves can be numeric and need to survive a label answer.
                answer = data["answer"]
                codes = {str(i): row for i, row in enumerate(question_items)}
                if (answer.keys() == codes.keys() and all(isinstance(v, str) for v in question_options)
                        and all(type(v) is int and 0 <= v < len(question_options) for v in answer.values())):
                    return {**data, "answer": {codes[k]: question_options[v] for k, v in answer.items()}}
            if (unique_columns or neutral_option is not None) and isinstance(data, dict) and isinstance(data.get("answer"), dict):
                if data["answer"].keys() - set(question_items):
                    raise ValueError("Unknown matrix row")
            return data

        @model_validator(mode="after")
        def validate_matrix_constraints(self):
            """
            Validates that:
            1. All required items have responses
            2. All responses are valid options
            3. No unexpected items are included (unless permissive)
            """
            matrix_answer = self.answer.model_dump()
            check_columns(matrix_answer)

            # Check that all required items have responses
            missing_items = [
                item for item in question_items if item not in matrix_answer
            ]
            if missing_items and not permissive:
                missing_str = ", ".join(missing_items)
                validation_error = ValidationError.from_exception_data(
                    title="MatrixResponse",
                    line_errors=[
                        {
                            "type": "value_error",
                            "loc": ("answer",),
                            "msg": f"Missing responses for items: {missing_str}",
                            "input": matrix_answer,
                            "ctx": {"missing_items": missing_items},
                        }
                    ],
                )
                raise QuestionAnswerValidationError(
                    message=f"Missing responses for items: {missing_str}",
                    data=self.model_dump(),
                    model=self.__class__,
                    pydantic_error=validation_error,
                )

            # Check that all responses are valid options
            if not permissive:
                invalid_items = {}
                for item, value in matrix_answer.items():
                    candidate = value.get("choice") if isinstance(value, dict) else value
                    if candidate not in option_tuple:
                        invalid_items[item] = value

                if invalid_items:
                    items_str = ", ".join(f"{k}: {v}" for k, v in invalid_items.items())
                    validation_error = ValidationError.from_exception_data(
                        title="MatrixResponse",
                        line_errors=[
                            {
                                "type": "value_error",
                                "loc": ("answer",),
                                "msg": f"Invalid options selected: {items_str}",
                                "input": matrix_answer,
                                "ctx": {
                                    "invalid_items": invalid_items,
                                    "allowed_options": option_tuple,
                                },
                            }
                        ],
                    )
                    raise QuestionAnswerValidationError(
                        message=f"Invalid options selected: {items_str}. Allowed options: {option_tuple}",
                        data=self.model_dump(),
                        model=self.__class__,
                        pydantic_error=validation_error,
                    )

            return self

        def _json_schema_extra(schema: dict, model_: BaseModel) -> None:
            # Add the options to the schema for better documentation
            if "properties" in schema and "answer" in schema["properties"]:
                schema["properties"]["answer"][
                    "description"
                ] = "Matrix responses for each item"
                if "properties" in schema["properties"]["answer"]:
                    for _, prop in schema["properties"]["answer"]["properties"].items():
                        prop["enum"] = list(question_options)

        model_config = ConfigDict(
            extra="allow" if permissive else "forbid",
            json_schema_extra=_json_schema_extra,
        )

    return MatrixResponse


class MatrixResponseValidator(ResponseValidatorABC):
    """
    Validator for matrix question responses that attempts to fix invalid responses.

    This validator tries multiple approaches to recover valid matrix responses from
    malformed inputs, including JSON parsing, remapping numeric keys, and extracting
    structured data from text.
    """

    required_params = [
        "question_items", "question_options", "permissive", "allow_partial"
    ]

    valid_examples = [
        (
            {"answer": {"Item1": 1, "Item2": 2}},
            {
                "question_items": ["Item1", "Item2"],
                "question_options": [1, 2, 3],
                "permissive": False,
                "allow_partial": False,
            },
        ),
        (
            {"answer": {"Item1": "Yes", "Item2": "No"}},
            {
                "question_items": ["Item1", "Item2"],
                "question_options": ["Yes", "No", "Maybe"],
                "permissive": False,
                "allow_partial": False,
            },
        ),
    ]

    invalid_examples = [
        (
            {"answer": {"Item1": 1}},
            {
                "question_items": ["Item1", "Item2"],
                "question_options": [1, 2, 3],
                "permissive": False,
                "allow_partial": False,
            },
            "Missing responses for items",
        ),
        (
            {"answer": {"Item1": 4, "Item2": 5}},
            {
                "question_items": ["Item1", "Item2"],
                "question_options": [1, 2, 3],
                "permissive": False,
                "allow_partial": False,
            },
            "Invalid options selected",
        ),
    ]

    def fix(self, response, verbose=False):
        """
        Attempts to fix an invalid matrix response by trying multiple parsing strategies.

        Args:
            response: The invalid response to fix
            verbose: Whether to print verbose debugging information

        Returns:
            A fixed response dict if fixable, otherwise the original response
        """
        if self.allow_partial:
            # Partial responses must never be repaired by dropping invalid entries.
            return response

        if verbose:
            print(f"Fixing matrix response: {response}")

        # If response doesn't have an answer field, nothing to do
        if "answer" not in response:
            if verbose:
                print("Response has no answer field, cannot fix")
            return response

        # Coerce answer values to match option types (e.g., int 3 -> str '3')
        answer = response.get("answer")
        if isinstance(answer, dict) and self.question_options:
            option_type = type(self.question_options[0])
            coerced = {}
            for k, v in answer.items():
                if not isinstance(v, option_type):
                    try:
                        coerced[k] = option_type(v)
                    except (ValueError, TypeError):
                        coerced[k] = v
                else:
                    coerced[k] = v
            response["answer"] = coerced

        # Strategy 1: If we have generated_tokens, try to parse them as JSON
        if "generated_tokens" in response and response["generated_tokens"]:
            try:
                # Try to parse generated_tokens as JSON
                tokens_text = str(response["generated_tokens"])
                json_match = re.search(r"\{.*\}", tokens_text, re.DOTALL)

                if json_match:
                    json_str = json_match.group(0)
                    fixed = json.loads(json_str)

                    if isinstance(fixed, dict):
                        # Map numeric keys to question items if needed
                        if all(str(k).isdigit() for k in fixed.keys()):
                            if verbose:
                                print(f"JSON extraction found numeric keys: {fixed}")
                                print(f"Question items: {self.question_items}")
                                print(f"Question options: {self.question_options}")

                            # Special handling for case when numeric keys directly represent option indices
                            # This is the case we're trying to fix: {"0": 1, "1": 3, "2": 0} maps to options at those indices
                            direct_mapped_answer = {}
                            if verbose:
                                print(
                                    f"Attempting to map numeric key/value format in JSON: {fixed}"
                                )

                            for idx, item in enumerate(self.question_items):
                                if str(idx) in fixed:
                                    # Get the option index directly from the value
                                    option_idx = fixed[str(idx)]

                                    # Convert to int if needed
                                    if (
                                        isinstance(option_idx, str)
                                        and option_idx.isdigit()
                                    ):
                                        option_idx = int(option_idx)

                                    if verbose:
                                        print(
                                            f"Item {item} at index {idx} maps to value {option_idx}"
                                        )

                                    if isinstance(
                                        option_idx, (int, float)
                                    ) and 0 <= option_idx < len(self.question_options):
                                        direct_mapped_answer[item] = (
                                            self.question_options[option_idx]
                                        )
                                        if verbose:
                                            print(
                                                f"Mapped option_idx {option_idx} to {self.question_options[option_idx]}"
                                            )

                            if direct_mapped_answer and len(
                                direct_mapped_answer
                            ) == len(self.question_items):
                                proposed_data = {
                                    "answer": direct_mapped_answer,
                                    "comment": response.get("comment"),
                                    "generated_tokens": response.get(
                                        "generated_tokens"
                                    ),
                                }
                                if verbose:
                                    print(
                                        f"Created direct option mapping from JSON: {proposed_data}"
                                    )
                                try:
                                    self.response_model(**proposed_data)
                                    if verbose:
                                        print(
                                            f"Successfully fixed with direct option mapping from JSON: {proposed_data}"
                                        )
                                    return proposed_data
                                except Exception as e:
                                    if verbose:
                                        print(
                                            f"Direct option mapping from JSON failed validation: {e}"
                                        )

                            # Try the standard approach as well
                            mapped_answer = {}
                            for idx, item in enumerate(self.question_items):
                                if str(idx) in fixed:
                                    # Get the value (column index) from the response
                                    value_idx = fixed[str(idx)]

                                    # Convert to int if it's a digit string
                                    if (
                                        isinstance(value_idx, str)
                                        and value_idx.isdigit()
                                    ):
                                        value_idx = int(value_idx)

                                    # Convert column index to actual option value
                                    if isinstance(
                                        value_idx, (int, float)
                                    ) and 0 <= value_idx < len(self.question_options):
                                        option_value = self.question_options[value_idx]
                                        mapped_answer[item] = option_value
                                    else:
                                        # If the value is already a valid option, use it directly
                                        if value_idx in self.question_options:
                                            mapped_answer[item] = value_idx
                                        else:
                                            # Last resort - try to use it as a direct value even if not in options
                                            mapped_answer[item] = value_idx

                            if mapped_answer and (
                                len(mapped_answer) == len(self.question_items)
                                or self.permissive
                            ):
                                proposed_data = {
                                    "answer": mapped_answer,
                                    "comment": response.get("comment"),
                                    "generated_tokens": response.get(
                                        "generated_tokens"
                                    ),
                                }
                                try:
                                    # Validate the fixed response
                                    self.response_model(**proposed_data)
                                    if verbose:
                                        print(
                                            f"Successfully fixed by parsing JSON: {proposed_data}"
                                        )
                                    return proposed_data
                                except Exception as e:
                                    if verbose:
                                        print(f"Fixed response failed validation: {e}")

                                # Try again with string values for all options
                                text_mapped_answer = {}
                                for item_name, option_value in mapped_answer.items():
                                    text_mapped_answer[item_name] = str(option_value)

                                proposed_data = {
                                    "answer": text_mapped_answer,
                                    "comment": response.get("comment"),
                                    "generated_tokens": response.get(
                                        "generated_tokens"
                                    ),
                                }
                                try:
                                    self.response_model(**proposed_data)
                                    if verbose:
                                        print(
                                            f"Successfully fixed with string conversion from JSON: {proposed_data}"
                                        )
                                    return proposed_data
                                except Exception as e:
                                    if verbose:
                                        print(
                                            f"String conversion from JSON failed validation: {e}"
                                        )
                        else:
                            # The JSON already has string keys, use directly
                            proposed_data = {
                                "answer": fixed,
                                "comment": response.get("comment"),
                                "generated_tokens": response.get("generated_tokens"),
                            }
                            try:
                                self.response_model(**proposed_data)
                                if verbose:
                                    print(
                                        f"Successfully fixed by direct JSON: {proposed_data}"
                                    )
                                return proposed_data
                            except Exception as e:
                                if verbose:
                                    print(f"Fixed response failed validation: {e}")

                                # If validation failed, check if we need to map string keys to item names
                                # This handles cases where the model responded with something like {"Row 0": 1, "Row 1": 2}
                                # instead of using the exact item names
                                item_map = {}
                                for item in self.question_items:
                                    # Create various forms of the item name that might appear in responses
                                    item_variants = [
                                        item.lower(),
                                        item.upper(),
                                        item.strip(),
                                        f"Row {self.question_items.index(item)}",
                                        f"Item {self.question_items.index(item)}",
                                        f"{self.question_items.index(item)}",
                                    ]
                                    for key in fixed.keys():
                                        if isinstance(key, str):
                                            key_lower = key.lower().strip()
                                            if (
                                                key_lower in item_variants
                                                or item.lower() in key_lower
                                            ):
                                                item_map[key] = item

                                if item_map:
                                    mapped_answer = {}
                                    for key, value in fixed.items():
                                        if key in item_map:
                                            # Handle both numeric indices and direct values
                                            if isinstance(
                                                value, (int, float)
                                            ) and 0 <= value < len(
                                                self.question_options
                                            ):
                                                mapped_answer[item_map[key]] = (
                                                    self.question_options[value]
                                                )
                                            else:
                                                mapped_answer[item_map[key]] = value

                                    if mapped_answer:
                                        proposed_data = {
                                            "answer": mapped_answer,
                                            "comment": response.get("comment"),
                                            "generated_tokens": response.get(
                                                "generated_tokens"
                                            ),
                                        }
                                        try:
                                            self.response_model(**proposed_data)
                                            if verbose:
                                                print(
                                                    f"Successfully fixed by mapping item names: {proposed_data}"
                                                )
                                            return proposed_data
                                        except Exception as e:
                                            if verbose:
                                                print(
                                                    f"Item-mapped response failed validation: {e}"
                                                )
            except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
                if verbose:
                    print(f"JSON parsing failed: {e}")
                # Continue to other strategies

        # Strategy 2: If answer uses numeric keys, map them to question items
        if isinstance(response.get("answer"), dict):
            answer_dict = response["answer"]

            if all(str(k).isdigit() for k in answer_dict.keys()):
                if verbose:
                    print(f"Processing answer with numeric keys: {answer_dict}")
                    print(f"Question items: {self.question_items}")
                    print(f"Question options: {self.question_options}")

                mapped_answer = {}
                for idx, item in enumerate(self.question_items):
                    if str(idx) in answer_dict:
                        # Get the value (column index) from the response
                        value_idx = answer_dict[str(idx)]

                        # Convert to int if it's a digit string
                        if isinstance(value_idx, str) and value_idx.isdigit():
                            value_idx = int(value_idx)

                        if verbose:
                            print(
                                f"Processing item {item} at index {idx}, value_idx={value_idx}"
                            )

                        # Convert column index to actual option value
                        if isinstance(value_idx, (int, float)) and 0 <= value_idx < len(
                            self.question_options
                        ):
                            option_value = self.question_options[value_idx]
                            mapped_answer[item] = option_value
                            if verbose:
                                print(
                                    f"Mapped column index {value_idx} to option '{option_value}'"
                                )
                        else:
                            # If the value is already a valid option, use it directly
                            if value_idx in self.question_options:
                                mapped_answer[item] = value_idx
                                if verbose:
                                    print(f"Used direct option value '{value_idx}'")
                            else:
                                # Last resort - try to use it as a direct value even if not in options
                                # (this helps with permissive mode)
                                mapped_answer[item] = value_idx
                                if verbose:
                                    print(
                                        f"Used non-option value '{value_idx}' as direct value"
                                    )

                if mapped_answer and len(mapped_answer) == len(self.question_items):
                    if verbose:
                        print(f"Created complete mapped answer: {mapped_answer}")

                    proposed_data = {
                        "answer": mapped_answer,
                        "comment": response.get("comment"),
                        "generated_tokens": response.get("generated_tokens"),
                    }
                    try:
                        self.response_model(**proposed_data)
                        if verbose:
                            print(
                                f"Successfully fixed by mapping numeric keys: {proposed_data}"
                            )
                        return proposed_data
                    except Exception as e:
                        if verbose:
                            print(f"Fixed response failed validation: {e}")

                    # Try again with string values for the options
                    text_mapped_answer = {}
                    for item_name, option_value in mapped_answer.items():
                        text_mapped_answer[item_name] = str(option_value)

                    proposed_data = {
                        "answer": text_mapped_answer,
                        "comment": response.get("comment"),
                        "generated_tokens": response.get("generated_tokens"),
                    }
                    try:
                        self.response_model(**proposed_data)
                        if verbose:
                            print(
                                f"Successfully fixed with string conversion: {proposed_data}"
                            )
                        return proposed_data
                    except Exception as e:
                        if verbose:
                            print(f"String conversion failed validation: {e}")

                # Special handling for case when numeric keys directly represent option indices
                # This is the case we're trying to fix: {"0": 1, "1": 3, "2": 0} maps to options at those indices
                direct_mapped_answer = {}
                if verbose:
                    print(
                        f"Attempting to map numeric key/value format in answer: {answer_dict}"
                    )

                for idx, item in enumerate(self.question_items):
                    if str(idx) in answer_dict:
                        # Get the option index directly from the value
                        option_idx = answer_dict[str(idx)]

                        # Convert to int if needed
                        if isinstance(option_idx, str) and option_idx.isdigit():
                            option_idx = int(option_idx)

                        if verbose:
                            print(
                                f"Item {item} at index {idx} maps to value {option_idx}"
                            )

                        if isinstance(
                            option_idx, (int, float)
                        ) and 0 <= option_idx < len(self.question_options):
                            direct_mapped_answer[item] = self.question_options[
                                option_idx
                            ]
                            if verbose:
                                print(
                                    f"Mapped option_idx {option_idx} to {self.question_options[option_idx]}"
                                )

                if direct_mapped_answer and len(direct_mapped_answer) == len(
                    self.question_items
                ):
                    proposed_data = {
                        "answer": direct_mapped_answer,
                        "comment": response.get("comment"),
                        "generated_tokens": response.get("generated_tokens"),
                    }
                    if verbose:
                        print(f"Created direct option mapping: {proposed_data}")
                    try:
                        self.response_model(**proposed_data)
                        if verbose:
                            print(
                                f"Successfully fixed with direct option mapping: {proposed_data}"
                            )
                        return proposed_data
                    except Exception as e:
                        if verbose:
                            print(f"Direct option mapping failed validation: {e}")

        # Strategy 3: If answer is a string, try to extract a structured response
        if isinstance(response.get("answer"), str):
            answer_text = response["answer"]

            # Try to extract item-option pairs using regex
            pairs = re.findall(r"([^:,]+):\s*([^,]+)", answer_text)
            if pairs:
                extracted = {}
                for item, option in pairs:
                    item = item.strip()
                    option = option.strip()

                    # Match the item name with the closest question item
                    best_match = None
                    for q_item in self.question_items:
                        if q_item.lower() in item.lower():
                            best_match = q_item
                            break

                    if best_match:
                        # Try to match the option with question options
                        matched_option = None
                        for q_option in self.question_options:
                            q_option_str = str(q_option)
                            if q_option_str == option or q_option_str in option:
                                matched_option = q_option
                                break

                        if matched_option is not None:
                            extracted[best_match] = matched_option

                if extracted and (
                    len(extracted) == len(self.question_items) or self.permissive
                ):
                    proposed_data = {
                        "answer": extracted,
                        "comment": response.get("comment"),
                        "generated_tokens": response.get("generated_tokens"),
                    }
                    try:
                        self.response_model(**proposed_data)
                        if verbose:
                            print(
                                f"Successfully fixed by extracting pairs: {proposed_data}"
                            )
                        return proposed_data
                    except Exception as e:
                        if verbose:
                            print(f"Fixed response failed validation: {e}")

        # If we got here, we couldn't fix the response
        if verbose:
            print("Could not fix matrix response, returning original")
        return response


class QuestionMatrix(QuestionBase):
    """
    A ratings grid with one choice per row. Rows may come from a prior checkbox answer.

    This question type allows respondents to provide an answer for each row
    in a grid, selecting from the same set of options for each row. It's often
    used for Likert scales, ratings grids, or any scenario where multiple items
    need to be rated using the same scale.

    Examples:
        >>> # Create a happiness rating matrix
        >>> question = QuestionMatrix(
        ...     question_name="happiness_matrix",
        ...     question_text="Rate your happiness with each aspect:",
        ...     question_items=["Work", "Family", "Social life"],
        ...     question_options=[1, 2, 3, 4, 5],
        ...     option_labels={1: "Very unhappy", 3: "Neutral", 5: "Very happy"}
        ... )
        >>> # The response is a dict matching each item to a rating
        >>> response = {"answer": {"Work": 4, "Family": 5, "Social life": 3}}
    """

    question_type = "matrix"
    question_text = QuestionTextDescriptor()
    question_items = QuestionOptionsDescriptor()
    question_options = QuestionOptionsDescriptor()
    option_labels = OptionLabelDescriptor()

    _response_model = None
    response_validator_class = MatrixResponseValidator

    def __init__(
        self,
        question_name: str,
        question_text: str,
        question_items: List[str],
        question_options: List[Union[int, str, float]],
        option_labels: Optional[Dict[Union[int, str, float], str]] = None,
        include_comment: bool = True,
        answering_instructions: Optional[str] = None,
        question_presentation: Optional[str] = None,
        permissive: bool = False,
        randomize_items: bool = False,
        items_to_pin: Optional[List[str]] = None,
        allow_partial: bool = False,
        cell_labels: Optional[Dict[str, List[str]]] = None,
        item_labels: Optional[Dict[str, str]] = None,
        items_to_reverse: Optional[List[str]] = None,
        consistent_item_reversal: bool = False,
        unique_columns: bool = False,
        neutral_option: Optional[str] = None,
        min_non_neutral: int = 0,
        max_non_neutral: Optional[int] = None,
        require_all_columns: bool = False,
        item_content: Optional[dict] = None,
        column_labels: Optional[Dict[str, str]] = None,
    ):
        """
        Initialize a matrix question.

        Args:
            question_name: The name of the question
            question_text: The text of the question
            question_items: List of items to be rated or answered (rows)
            question_options: Possible answer options for each item (columns)
            option_labels: Optional mapping of options to labels (e.g. {1: "Sad", 5: "Happy"})
            include_comment: Whether to include a comment field
            answering_instructions: Custom instructions template
            question_presentation: Custom presentation template
            permissive: Whether to allow any values & extra items instead of strictly checking
            randomize_items: Whether to randomize the matrix rows for each interview
            items_to_reverse: Row keys that flip together in their own slots.
                Other unpinned rows shuffle independently.
            consistent_item_reversal: Share the direction with other opted-in
                grids and consistent scale-direction draws.
            items_to_pin: Row values that should remain in their declared positions
            item_content: Literal text and scenario image parts by static row key.
                Each row must have content. Use this in place of item_labels.
            column_labels: Headings by stable text key, including the full bank
                of potential keys for templated question_options. Headings can repeat.
            item_labels: Display text by stable row key. With templated question_items,
                supply labels for all possible keys. Only visible labels are served.
            cell_labels: Text for each cell, keyed by row with a list in column order.
            allow_partial: Allow unanswered rows, subject to column requirements.
            unique_columns: Limit each column to one selected row, as in a rank grid.
            require_all_columns: Fill every unique column, leaving other rows blank.
            neutral_option: A fixed column that does not count toward row limits.
            min_non_neutral: Minimum rows marked with another column.
            max_non_neutral: Maximum such rows (defaults to the whole grid).
        """
        self.question_name = question_name

        try:
            self.question_text = question_text
        except Exception as e:
            raise QuestionCreationValidationError(
                "question_text cannot be empty or too short!"
            ) from e

        self.question_items = question_items
        self.question_options = question_options
        if neutral_option is not None:
            if (
                permissive or allow_partial or unique_columns
                or not isinstance(question_items, list) or not isinstance(question_options, list)
                or not isinstance(neutral_option, str) or neutral_option not in question_options
                or len(question_options) < 2
            ):
                raise QuestionCreationValidationError("A neutral option requires a fixed, complete rating grid")
            if max_non_neutral is None:
                max_non_neutral = len(question_items)
            if (type(min_non_neutral) is not int or type(max_non_neutral) is not int
                    or not 0 <= min_non_neutral <= max_non_neutral <= len(question_items)):
                raise QuestionCreationValidationError("Invalid non-neutral row limits")
            self._neutral_option = neutral_option
            self._min_non_neutral = min_non_neutral
            self._max_non_neutral = max_non_neutral
        elif min_non_neutral != 0 or max_non_neutral is not None:
            raise QuestionCreationValidationError("Row limits require a neutral option")
        if not isinstance(unique_columns, bool):
            raise QuestionCreationValidationError("unique_columns must be boolean")
        if unique_columns:
            if (
                permissive or not isinstance(question_items, list)
                or not isinstance(question_options, list)
                or len(set(map(str, question_options))) != len(question_options)
                or (not allow_partial and len(question_items) > len(question_options))
            ):
                raise QuestionCreationValidationError(
                    "Unique columns require a fixed, unambiguous grid with enough available options"
                )
            self._unique_columns = True
        if not isinstance(require_all_columns, bool):
            raise QuestionCreationValidationError("require_all_columns must be boolean")
        if require_all_columns:
            if (not unique_columns or not allow_partial
                    or len(set(question_items)) < len(question_options)):
                raise QuestionCreationValidationError(
                    "Required columns need unique_columns=True, allow_partial=True "
                    "and enough distinct rows for every column"
                )
            self._require_all_columns = True
        if column_labels is not None:
            if (not isinstance(column_labels, dict) or not column_labels or option_labels
                    or any(not isinstance(k, str) or not k or not isinstance(v, str) or not v.strip()
                           for k, v in column_labels.items())
                    or (isinstance(question_options, list) and set(question_options) != set(column_labels))):
                raise QuestionCreationValidationError(
                    "column_labels must supply one heading per text key without option_labels."
                )
            self._column_labels = dict(column_labels)
        self.option_labels = option_labels or {}
        if item_content is not None:
            from .option_content import _checked_option_content

            if (
                item_labels is not None or not isinstance(question_items, list)
                or not isinstance(item_content, dict) or not question_items
                or not all(isinstance(k, str) for k in question_items)
                or set(question_items) != item_content.keys()
            ):
                raise QuestionCreationValidationError(
                    "item_content needs one entry per static matrix row and cannot accompany item_labels"
                )
            self._item_content = _checked_option_content(question_items, item_content, allow_numbers=False)
        if item_labels is not None:
            if (
                not isinstance(item_labels, dict)
                or not isinstance(question_items, (list, str))
                or not item_labels
                or not all(isinstance(key, str) and "{{" not in key and "{%" not in key
                           for key in item_labels)
                or (isinstance(question_items, list) and set(item_labels) != set(question_items))
                or not all(isinstance(label, str) for label in item_labels.values())
            ):
                raise QuestionCreationValidationError(
                    "item_labels must supply one string per matrix row key"
                )
            self._item_labels = dict(item_labels)
        if cell_labels is not None:
            if (
                not isinstance(cell_labels, dict)
                or not isinstance(question_items, list)
                or not isinstance(question_options, list)
                or set(cell_labels) != set(question_items)
                or any(
                    not isinstance(row, list) or len(row) != len(question_options)
                    or not all(isinstance(text, str) for text in row)
                    for row in cell_labels.values()
                )
            ):
                raise QuestionCreationValidationError(
                    "cell_labels must supply one string per column for every matrix row"
                )
            self._cell_labels = cell_labels

        self.include_comment = include_comment
        self.answering_instructions = answering_instructions
        self.question_presentation = question_presentation
        self.permissive = permissive
        if allow_partial:
            self._allow_partial = True
        if randomize_items:
            self._randomize_items = True
        if items_to_pin:
            self._items_to_pin = items_to_pin
        if not isinstance(consistent_item_reversal, bool):
            raise QuestionCreationValidationError("consistent_item_reversal must be boolean")
        if items_to_reverse is not None:
            if (
                not randomize_items or not isinstance(question_items, list)
                or not isinstance(items_to_reverse, list) or len(items_to_reverse) < 2
                or not all(isinstance(k, str) and question_items.count(k) == 1
                           and k not in (items_to_pin or []) for k in items_to_reverse)
                or len(set(items_to_reverse)) != len(items_to_reverse)
            ):
                raise QuestionCreationValidationError(
                    "items_to_reverse requires randomize_items and at least two distinct unpinned row keys"
                )
            self._items_to_reverse = list(items_to_reverse)
        if consistent_item_reversal:
            if not items_to_reverse:
                raise QuestionCreationValidationError("consistent_item_reversal needs items_to_reverse")
            self._consistent_item_reversal = True

    @property
    def items_to_reverse(self) -> List[str]:
        return getattr(self, "_items_to_reverse", [])

    @property
    def consistent_item_reversal(self) -> bool:
        return getattr(self, "_consistent_item_reversal", False)

    @property
    def item_content(self):
        """Display parts for each matrix row, independent of the served order."""
        return getattr(self, "_item_content", None)

    def option_image_fields(self, options=None):
        # Row images stay with the row when columns or rows are shuffled.
        if self.item_content:
            for key in self.question_items:
                for part in self.item_content[key]:
                    if isinstance(part, dict):
                        yield part["field"]

    def _all_text(self):
        return super()._all_text() + "".join(
            "{{ scenario." + field + " }}" for field in self.option_image_fields()
        )

    @property
    def column_labels(self) -> Optional[Dict[str, str]]:
        """Heading text for each stored column key."""
        return getattr(self, "_column_labels", None)

    @property
    def item_labels(self) -> Optional[Dict[str, str]]:
        """Text shown for each key in question_items, independent of row order."""
        return getattr(self, "_item_labels", None)

    @property
    def cell_labels(self) -> Optional[Dict[str, List[str]]]:
        """Cell text follows the item identity when rows are shuffled."""
        return getattr(self, "_cell_labels", None)

    @property
    def neutral_option(self):
        return getattr(self, "_neutral_option", None)

    @property
    def min_non_neutral(self):
        return getattr(self, "_min_non_neutral", 0)

    @property
    def max_non_neutral(self):
        return getattr(self, "_max_non_neutral", None)

    @property
    def require_all_columns(self) -> bool:
        """Every column must be assigned to one distinct row."""
        return getattr(self, "_require_all_columns", False)

    @property
    def unique_columns(self) -> bool:
        """Each option can be assigned to at most one row."""
        return getattr(self, "_unique_columns", False)

    @property
    def allow_partial(self) -> bool:
        """Whether the respondent can leave matrix rows unanswered."""
        return getattr(self, "_allow_partial", False)

    @property
    def randomize_items(self) -> bool:
        """Whether matrix rows should be randomized after they are resolved."""
        return getattr(self, "_randomize_items", False)

    @property
    def items_to_pin(self) -> List[str]:
        """Rows that retain their declared positions during randomization."""
        return getattr(self, "_items_to_pin", [])

    def create_response_model(self) -> Type[BaseModel]:
        """
        Returns the pydantic model for validating responses to this question.

        The model is dynamically created based on the question's configuration,
        including allowed items, options, and permissiveness.
        """
        return create_matrix_response(
            self.question_items, self.question_options, self.permissive,
            getattr(self, "items_with_text", None),
            allow_partial=self.allow_partial,
            unique_columns=self.unique_columns,
            require_all_columns=self.require_all_columns,
            neutral_option=self.neutral_option,
            min_non_neutral=self.min_non_neutral,
            max_non_neutral=self.max_non_neutral,
        )

    def _simulate_answer(self) -> dict:
        """
        Simulate a random valid answer for testing purposes.

        Returns:
            A valid simulated response with random selections
        """
        if self.neutral_option is not None:
            marked = set(random.sample(self.question_items, random.randint(self.min_non_neutral, self.max_non_neutral)))
            options = [o for o in self.question_options if o != self.neutral_option]
            return {"answer": {
                row: random.choice(options) if row in marked else self.neutral_option
                for row in self.question_items
            }}
        if self.unique_columns:
            n = min(len(self.question_items), len(self.question_options))
            return {
                "answer": dict(zip(self.question_items[:n], random.sample(self.question_options, n))),
                "comment": "Sample matrix response",
            }
        return {
            "answer": {
                item: random.choice(self.question_options)
                for item in self.question_items
            },
            "comment": "Sample matrix response",
        }

    def _markdown_answer(self, view):
        instruction = "Choose one option per row."
        if self.require_all_columns:
            instruction = "Choose one different row per column. Leave the remaining rows blank."
        elif self.allow_partial:
            instruction += " You may leave rows unanswered."
        if self.unique_columns and not self.require_all_columns:
            instruction += " Use each column at most once."
        return md.matrix(self, instruction)

    @property
    def question_html_content(self) -> str:
        """
        Generate an HTML representation of the matrix question.

        Returns:
            HTML content string for rendering the question
        """
        template = Template(
            """
        <table class="matrix-question">
            <tr>
                <th></th>
                {% for option in question_options %}
                <th>
                    {{ (column_labels[option] if column_labels else option) | e }}
                    {% if option in option_labels %}
                    <br>
                    <small>{{ option_labels[option] }}</small>
                    {% endif %}
                </th>
                {% endfor %}
            </tr>
            {% for item in question_items %}
            <tr>
                <td>{{ (item_labels[item] if item_labels else item) | e }}</td>
                {% for option in question_options %}
                <td>
                    {% if cell_labels %}
                    <span style="white-space:pre-line">{{ cell_labels[item][loop.index0] | e }}</span>
                    {% endif %}
                    <input type="radio" 
                           name="{{ question_name }}_{{ item }}" 
                           value="{{ option }}"
                           id="{{ question_name }}_{{ item }}_{{ option }}">
                </td>
                {% endfor %}
            </tr>
            {% endfor %}
        </table>
        """
        )
        return template.render(
            question_name=self.question_name,
            question_items=self.question_items,
            question_options=self.question_options,
            option_labels=self.option_labels,
            column_labels=self.column_labels,
            cell_labels=self.cell_labels,
            item_labels=self.item_labels,
        )

    @classmethod
    @inject_exception
    def example(cls) -> QuestionMatrix:
        """
        Return an example matrix question.

        Returns:
            An example QuestionMatrix instance for happiness ratings by family size
        """
        return cls(
            question_name="child_happiness",
            question_text="How happy would you be with different numbers of children?",
            question_items=[
                "No children",
                "1 child",
                "2 children",
                "3 or more children",
            ],
            question_options=[1, 2, 3, 4, 5],
            option_labels={1: "Very sad", 3: "Neutral", 5: "Extremely happy"},
        )
