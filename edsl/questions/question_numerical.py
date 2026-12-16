from __future__ import annotations

from typing import Any, Literal, Optional, Union
import re
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from math import ceil, floor, gcd, isfinite, lcm
from pydantic import BaseModel, model_validator, ValidationError

from . import markdown_layout as md
from .question_base import QuestionBase
from .descriptors import NumericalOrNoneDescriptor
from .decorators import inject_exception
from .response_validator_abc import ResponseValidatorABC
from .exceptions import QuestionAnswerValidationError, QuestionCreationValidationError


class NumericalResponse(BaseModel):
    """
    Pydantic model for validating numerical responses.

    This model defines the structure and validation rules for responses to
    numerical questions. It ensures that responses contain a valid number
    and that the number falls within any specified range constraints.

    Attributes:
        answer: The numerical response (int or float)
        comment: Optional comment provided with the answer
        generated_tokens: Optional raw LLM output for token tracking

    Examples:
        >>> # Valid response with just answer
        >>> response = NumericalResponse(answer=42)
        >>> response.answer
        42

        >>> # Valid response with comment
        >>> response = NumericalResponse(answer=3.14, comment="Pi approximation")
        >>> response.answer
        3.14
        >>> response.comment
        'Pi approximation'

        >>> # Invalid non-numeric answer
        >>> try:
        ...     NumericalResponse(answer="not a number")
        ... except Exception as e:
        ...     print("Validation error occurred")
        Validation error occurred
    """

    answer: Union[int, float]
    comment: Optional[str] = None
    generated_tokens: Optional[Any] = None


class NumericalOrNotApplicableResponse(NumericalResponse):
    """An explicit alternate answer, distinct from an unanswered question."""

    answer: Union[int, float, Literal["NA"]]


def is_on_numeric_step(value, minimum, step):
    """Test a raw numerical response against the minimum-anchored decimal grid."""
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return False
    if not number.is_finite():
        return False
    if number and not isinstance(value, int):
        # Coopr and the native response model store numerical answers as int/float.
        # Reject values that would underflow or lose significant fractional digits.
        if number.adjusted() < -324 or not isfinite(float(number)):
            return False
        if number != number.to_integral_value() and Decimal(str(float(number))) != number:
            return False
    point = Fraction(number) if number else Fraction(0)
    return (point - Fraction(str(minimum or 0))) % Fraction(str(step)) == 0


def _step_sample(minimum, maximum, step, places):
    """Choose a point on the step grid that also satisfies the decimal limit."""
    from random import randint

    origin = Fraction(str(minimum or 0))
    stride = Fraction(str(step))
    if places is not None:
        # Intersect the two grids by solving origin + index * stride == 0
        # modulo the smallest allowed decimal unit, using integer arithmetic.
        digits = max(0, *(-Decimal(str(v)).as_tuple().exponent for v in (minimum or 0, step)))
        scale = 10 ** min(places, digits)
        a, b = origin * scale, stride * scale
        denominator = lcm(a.denominator, b.denominator)
        offset, increment = int(a * denominator), int(b * denominator)
        divisor = gcd(increment, denominator)
        if offset % divisor:
            raise QuestionCreationValidationError("No step value meets max_decimal_places")
        period = denominator // divisor
        index = (-offset // divisor * pow(increment // divisor, -1, period)) % period
        origin += index * stride
        stride *= period
    first = ceil((Fraction(str(minimum)) - origin) / stride) if minimum is not None else None
    last = floor((Fraction(str(maximum)) - origin) / stride) if maximum is not None else None
    if first is None:
        first = min(0, last) - 100 if last is not None else 0
    if last is None:
        last = first + 100
    if first > last:
        raise QuestionCreationValidationError("No step value within the numerical bounds")
    # A rational grid point can round off-grid when stored as a float. Try the
    # bounds as well, including the authored minimum when it meets precision.
    for index in (randint(first, last), first, last):
        point = origin + index * stride
        if point.denominator == 1:
            return int(point)
        value = float(point)
        if isfinite(value) and Fraction(str(value)) == point:
            return value
    if places != 0:
        return _step_sample(minimum, maximum, step, 0)
    raise QuestionCreationValidationError("No representable step value within the bounds")


def create_numeric_response(
    min_value: Optional[float] = None,
    max_value: Optional[float] = None,
    permissive=False,
    max_decimal_places: Optional[int] = None,
    step: Optional[float] = None,
    allow_not_applicable: bool = False,
    allowed_values: Optional[list[Union[int, float]]] = None,
):
    """Create a constrained numerical response model with range validation.

    Examples:
        >>> # Create model with constraints
        >>> ConstrainedModel = create_numeric_response(min_value=0, max_value=100)
        >>> response = ConstrainedModel(answer=42)
        >>> response.answer
        42

        >>> # Test min value constraint failure
        >>> try:
        ...     ConstrainedModel(answer=-5)
        ... except Exception as e:
        ...     "must be greater than or equal to" in str(e)
        True

        >>> # Test max value constraint failure
        >>> try:
        ...     ConstrainedModel(answer=150)
        ... except Exception as e:
        ...     "must be less than or equal to" in str(e)
        True

        >>> # Permissive mode ignores constraints
        >>> PermissiveModel = create_numeric_response(min_value=0, max_value=100, permissive=True)
        >>> response = PermissiveModel(answer=150)
        >>> response.answer
        150
    """
    response_type = NumericalOrNotApplicableResponse if allow_not_applicable else NumericalResponse
    if permissive:
        return response_type

    permitted = None if allowed_values is None else frozenset(Decimal(str(v)) for v in allowed_values)

    class ConstrainedNumericResponse(response_type):
        """Numerical response model with added range constraints."""

        @model_validator(mode="before")
        @classmethod
        def validate_numeric_grid(cls, response):
            if (
                (max_decimal_places is None and step is None and permitted is None)
                or not isinstance(response, dict)
                or "answer" not in response
                or (allow_not_applicable and response["answer"] == "NA")
            ):
                return response
            try:
                number = Decimal(str(response["answer"]))
            except InvalidOperation:
                if step is not None or permitted is not None:
                    raise ValueError("Answer must be a number")
                return response  # The numerical field handles non-numeric inputs.
            if not number.is_finite():
                raise ValueError("Answer must be finite")
            if permitted is not None and number not in permitted:
                raise ValueError("Answer must be one of the allowed values")
            _, digits, exponent = number.as_tuple()
            # Check before coercion to float. Zeros beyond the allowed places
            # have no effect on the numeric value (e.g. "2.500" equals 2.5).
            first_excess = max(0, len(digits) + exponent + (max_decimal_places or 0))
            if max_decimal_places is not None and any(digits[first_excess:]):
                raise ValueError(
                    f"Answer must have at most {max_decimal_places} decimal places"
                )
            if step is not None and not is_on_numeric_step(response["answer"], min_value, step):
                raise ValueError(f"Answer must be in increments of {step} from {min_value or 0}")
            return response

        @model_validator(mode="after")
        def validate_range_constraints(self):
            """Validate that the number meets range constraints."""
            if allow_not_applicable and self.answer == "NA":
                return self
            # Cast to float in case values come from template resolution as strings
            _min = float(min_value) if min_value is not None else None
            _max = float(max_value) if max_value is not None else None

            if _min is not None and self.answer < _min:
                validation_error = ValidationError.from_exception_data(
                    title="ConstrainedNumericResponse",
                    line_errors=[
                        {
                            "type": "value_error",
                            "loc": ("answer",),
                            "msg": f"Answer must be greater than or equal to {min_value}",
                            "input": self.answer,
                            "ctx": {"error": "Value too small"},
                        }
                    ],
                )
                raise QuestionAnswerValidationError(
                    message=f"Answer {self.answer} must be greater than or equal to {min_value}",
                    data=self.model_dump(),
                    model=self.__class__,
                    pydantic_error=validation_error,
                )

            if _max is not None and self.answer > _max:
                validation_error = ValidationError.from_exception_data(
                    title="ConstrainedNumericResponse",
                    line_errors=[
                        {
                            "type": "value_error",
                            "loc": ("answer",),
                            "msg": f"Answer must be less than or equal to {max_value}",
                            "input": self.answer,
                            "ctx": {"error": "Value too large"},
                        }
                    ],
                )
                raise QuestionAnswerValidationError(
                    message=f"Answer {self.answer} must be less than or equal to {max_value}",
                    data=self.model_dump(),
                    model=self.__class__,
                    pydantic_error=validation_error,
                )
            return self

    return ConstrainedNumericResponse


class NumericalResponseValidator(ResponseValidatorABC):
    """
    Validator for numerical question responses.

    This class implements the validation and fixing logic for numerical responses.
    It ensures that responses contain valid numbers within specified ranges and
    provides methods to fix common issues in responses.

    Attributes:
        required_params: List of required parameters for validation.
        valid_examples: Examples of valid responses for testing.
        invalid_examples: Examples of invalid responses for testing.

    Examples:
        >>> from edsl import QuestionNumerical
        >>> q = QuestionNumerical.example()
        >>> validator = q.response_validator

        >>> # Fix string to number
        >>> response = {"answer": "42"}
        >>> fixed = validator.fix(response)
        >>> fixed
        {'answer': 42, 'answer_source': 'repaired'}

        >>> # Extract number from text
        >>> response = {"answer": "The answer is 42"}
        >>> fixed = validator.fix(response)
        >>> fixed
        {'answer': 42, 'answer_source': 'repaired'}

        >>> # Preserve comments when fixing
        >>> response = {"answer": "The answer is 42", "comment": "My explanation"}
        >>> fixed = validator.fix(response)
        >>> fixed
        {'answer': 42, 'comment': 'My explanation', 'answer_source': 'repaired'}
    """

    required_params = ["min_value", "max_value", "permissive"]

    _number_pattern = re.compile(
        r"(?<![\w.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)"
        r"(?:\.\d+)?(?:[eE][-+]?\d+)?(?![\w]|\.\d)"
    )
    _final_answer_pattern = re.compile(
        r"\bfinal(?:\s+(?:answer|value|probability|estimate))?"
        r"\s*(?:is|:|=)?\s*(" + _number_pattern.pattern + r")",
        re.IGNORECASE,
    )
    _answer_marker_pattern = re.compile(
        r"\b(?:the\s+)?(?:answer|probability|estimate)"
        r"\s*(?:is|:|=)\s*(" + _number_pattern.pattern + r")",
        re.IGNORECASE,
    )
    _standalone_number_pattern = re.compile(
        r"^\s*(" + _number_pattern.pattern + r")\s*%?\s*[.!]?\s*$"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._pending_answer_source = "structured"

    def validate(
        self,
        raw_edsl_answer_dict,
        fix=False,
        verbose=False,
        replacement_dict=None,
    ):
        """Validate a response and reset repair provenance for each new answer."""
        if not fix:
            self._pending_answer_source = "structured"
        return super().validate(
            raw_edsl_answer_dict,
            fix=fix,
            verbose=verbose,
            replacement_dict=replacement_dict,
        )

    def _extract_answer(self, response: BaseModel) -> dict:
        """Include whether the numerical answer was parsed or heuristically repaired."""
        answer = super()._extract_answer(response)
        answer["answer_source"] = self._pending_answer_source
        self._pending_answer_source = "structured"
        return answer

    valid_examples = [
        ({"answer": 1}, {"min_value": 0, "max_value": 10}),
        ({"answer": 1}, {"min_value": None, "max_value": None}),
    ]

    invalid_examples = [
        ({"answer": 10}, {"min_value": 0, "max_value": 5}, "Answer is out of range"),
        ({"answer": "ten"}, {"min_value": 0, "max_value": 5}, "Answer is not a number"),
        ({}, {"min_value": 0, "max_value": 5}, "Answer key is missing"),
    ]

    def fix(self, response, verbose=False):
        """
        Fix common issues in numerical responses.

        This method attempts to extract valid numbers from text responses,
        handle formatting issues, and ensure the response contains a valid number.

        Args:
            response: The response dictionary to fix.
            verbose: If True, print information about the fixing process.

        Returns:
            A fixed version of the response dictionary.

        Notes:
            - Preserves structured numeric answers without examining other fields.
            - Uses answer text, or generated_tokens only when answer is missing.
            - Refuses to choose among multiple plausible numeric candidates.
            - Preserves comments and generated tokens for auditability.
        """
        fixed_response = dict(response)
        answer = response.get("answer")

        # A structured numeric answer always takes precedence over unrelated
        # numbers in the generated text, even when the structured value itself
        # later fails a range constraint.
        if isinstance(answer, (int, float)) and not isinstance(answer, bool):
            self._pending_answer_source = "structured"
            fixed_response["answer_source"] = self._pending_answer_source
            return fixed_response

        text = answer if isinstance(answer, str) else None
        if text is None and answer is None:
            # Some providers return no parsed answer but retain the model's raw
            # text. This is the only supported fallback to generated_tokens.
            generated_tokens = response.get("generated_tokens")
            text = generated_tokens if isinstance(generated_tokens, str) else None

        if text is None:
            return fixed_response

        if verbose:
            print(f"Attempting numerical repair from answer text: {text}")

        candidates = self._extract_repair_candidates(text)
        if len(candidates) != 1:
            self._pending_answer_source = "ambiguous"
            fixed_response["answer_source"] = self._pending_answer_source
            return fixed_response

        solution = candidates[0]
        self._pending_answer_source = "repaired"
        # Keep ordinary repairs numeric. Preserve the original precision until
        # validation when a float would round away digits or overflow.
        value = str(solution)
        if solution.as_tuple().exponent == 0:
            try:
                value = int(value)
            except ValueError:
                pass  # Python limits conversion of very long integer strings.
        else:
            number = float(solution)
            if Decimal(str(number)) == solution:
                value = number
        fixed_response["answer"] = value
        fixed_response["answer_source"] = self._pending_answer_source

        if verbose:
            print("Proposed solution is: ", solution)
        return fixed_response

    def _extract_repair_candidates(self, text: str) -> list[Decimal]:
        """Extract unambiguous numbers without rounding before validation."""

        def parse_number(match: re.Match) -> Decimal:
            captured = match.group(1) if match.re.groups else match.group(0)
            return Decimal(captured.replace(",", ""))

        def unique_numbers(matches: list[re.Match]) -> list[Decimal]:
            values = []
            for match in matches:
                value = parse_number(match)
                if value not in values:
                    values.append(value)
            return values

        def marker_numbers(pattern: re.Pattern) -> list[Decimal]:
            values = []
            for match in pattern.finditer(text):
                line_end = text.find("\n", match.end())
                if line_end == -1:
                    line_end = len(text)
                answer_line = text[match.start(1) : line_end]
                values.extend(
                    parse_number(number_match)
                    for number_match in self._number_pattern.finditer(answer_line)
                )
            return list(dict.fromkeys(values))

        final_markers = marker_numbers(self._final_answer_pattern)
        if final_markers:
            return final_markers

        answer_markers = marker_numbers(self._answer_marker_pattern)
        if answer_markers:
            return answer_markers

        nonempty_lines = [line for line in text.splitlines() if line.strip()]
        if nonempty_lines:
            final_line = self._standalone_number_pattern.fullmatch(nonempty_lines[-1])
            if final_line:
                final_line_start = text.rfind(nonempty_lines[-1])
                prior_numbers = list(
                    self._number_pattern.finditer(text[:final_line_start])
                )
                if prior_numbers:
                    connector = text[prior_numbers[-1].end() : final_line_start]
                    if re.search(r"\b(?:or|and/or)\b", connector, re.IGNORECASE):
                        return unique_numbers(list(self._number_pattern.finditer(text)))
                return unique_numbers([final_line])

        return unique_numbers(list(self._number_pattern.finditer(text)))

    def _check_constraints(self, pydantic_edsl_answer: BaseModel):
        """Method preserved for compatibility, constraints handled in Pydantic model."""
        pass


class QuestionNumerical(QuestionBase):
    """
    A question that prompts the agent to answer with a numerical value.

    QuestionNumerical is designed for responses that must be numbers, with optional
    range constraints to ensure values fall within acceptable bounds. It's useful for
    age questions, ratings, measurements, and any scenario requiring numerical answers.

    Attributes:
        question_type (str): Identifier for this question type, set to "numerical".
        min_value: Optional lower bound for acceptable answers.
        max_value: Optional upper bound for acceptable answers.
        _response_model: Initially None, set by create_response_model().
        response_validator_class: Class used to validate and fix responses.

    Examples:
        >>> # Basic self-check passes
        >>> QuestionNumerical.self_check()

        >>> # Create age question with range constraints
        >>> q = QuestionNumerical(
        ...     question_name="age",
        ...     question_text="How old are you in years?",
        ...     min_value=0,
        ...     max_value=120
        ... )
        >>> q.min_value
        0
        >>> q.max_value
        120
    """

    question_type = "numerical"
    min_value = NumericalOrNoneDescriptor()
    max_value = NumericalOrNoneDescriptor()

    _response_model = None
    response_validator_class = NumericalResponseValidator

    def __init__(
        self,
        question_name: str,
        question_text: str,
        min_value: Optional[Union[int, float]] = None,
        max_value: Optional[Union[int, float]] = None,
        include_comment: bool = True,
        question_presentation: Optional[str] = None,
        answering_instructions: Optional[str] = None,
        permissive: bool = False,
        max_decimal_places: Optional[int] = None,
        step: Optional[Union[int, float]] = None,
        not_applicable_label: Optional[str] = None,
        allowed_values: Optional[list[Union[int, float]]] = None,
        scale_labels: Optional[list[Union[str, list[str]]]] = None,
    ):
        """
        Initialize a new numerical question.

        Args:
            question_name: Identifier for the question, used in results and templates.
                          Must be a valid Python variable name.
            question_text: The actual text of the question to be asked.
            min_value: Optional minimum value for the answer (inclusive).
            max_value: Optional maximum value for the answer (inclusive).
            max_decimal_places: Maximum fractional digits in the numeric value. Zero requires a whole number.
            step: Positive increment from min_value, or from zero when no minimum is set.
            allowed_values: Increasing list of selectable numbers for a discrete scale.
            scale_labels: Ordered slider captions. Each is plain text or the text
                fragments of a formatted caption in reading order.
            not_applicable_label: Display text for an explicit "NA" answer. Omit for numbers only.
            include_comment: Whether to allow comments with the answer.
            question_presentation: Optional custom presentation template.
            answering_instructions: Optional additional instructions.
            permissive: If True, ignore bounds, step, decimal and allowed-value constraints.

        Examples:
            >>> q = QuestionNumerical(
            ...     question_name="temperature",
            ...     question_text="What is the temperature in Celsius?",
            ...     min_value=-273.15  # Absolute zero
            ... )
            >>> q.question_name
            'temperature'

            >>> # Question with both min and max
            >>> q = QuestionNumerical(
            ...     question_name="rating",
            ...     question_text="Rate from 1 to 10",
            ...     min_value=1,
            ...     max_value=10
            ... )
        """
        self.question_name = question_name
        self.question_text = question_text
        self.min_value = min_value
        self.max_value = max_value
        self.max_decimal_places = max_decimal_places
        self.step = step
        self.allowed_values = allowed_values
        self.scale_labels = scale_labels
        self.not_applicable_label = not_applicable_label

        self.include_comment = include_comment
        self.question_presentation = question_presentation
        self.answering_instructions = answering_instructions
        self.permissive = permissive

    # Optional runtime spelling supplied by Humanize. A model answer
    # only carries a number. Define the attribute in both cases so Jinja
    # does not fall through to QuestionBase.__getitem__ on a missing key.
    entered_text: str | None = None

    @property
    def scale_labels(self):
        return getattr(self, "_scale_labels", None)

    @scale_labels.setter
    def scale_labels(self, value):
        if value is None:
            self.__dict__.pop("_scale_labels", None)
        elif isinstance(value, list) and value and all(
            isinstance(label, str)
            or (isinstance(label, list) and all(isinstance(part, str) for part in label))
            for label in value
        ):
            self._scale_labels = value
        else:
            raise QuestionCreationValidationError("Expected an ordered list of scale captions")

    @property
    def max_decimal_places(self):
        return getattr(self, "_max_decimal_places", None)

    @max_decimal_places.setter
    def max_decimal_places(self, value):
        if value is None:
            self.__dict__.pop("_max_decimal_places", None)
        elif type(value) is int and value >= 0:
            self._max_decimal_places = value
        else:
            raise QuestionCreationValidationError(
                "max_decimal_places must be a nonnegative integer or None"
            )

    @property
    def step(self):
        return getattr(self, "_step", None)

    @step.setter
    def step(self, value):
        if value is None:
            self.__dict__.pop("_step", None)
        elif type(value) in (float, int) and value > 0 and (type(value) is int or isfinite(value)):
            self._step = value
        else:
            raise QuestionCreationValidationError("step must be a positive finite number")

    @property
    def allowed_values(self):
        return getattr(self, "_allowed_values", None)

    @allowed_values.setter
    def allowed_values(self, values):
        if values is None:
            self.__dict__.pop("_allowed_values", None)
            return
        if (
            not isinstance(values, list) or not values
            or any(type(v) not in (int, float) or (type(v) is float and not isfinite(v)) for v in values)
            or any(a >= b for a, b in zip(values, values[1:]))
        ):
            raise QuestionCreationValidationError("allowed_values must be an increasing list of finite numbers")
        model = create_numeric_response(
            self.min_value, self.max_value, False, self.max_decimal_places, self.step
        )
        try:
            for value in values:
                model(answer=value)
        except (ValidationError, QuestionAnswerValidationError) as exc:
            raise QuestionCreationValidationError(
                "allowed_values must respect the bounds, precision and step"
            ) from exc
        self._allowed_values = list(values)

    @property
    def not_applicable_label(self):
        return getattr(self, "_not_applicable_label", None)

    @not_applicable_label.setter
    def not_applicable_label(self, value):
        if value is None:
            self.__dict__.pop("_not_applicable_label", None)
        elif isinstance(value, str) and value.strip():
            self._not_applicable_label = value.strip()
        else:
            raise QuestionCreationValidationError("not_applicable_label must be nonempty text")

    def create_response_model(self):
        """
        Create a response model with the appropriate constraints.

        This method creates a Pydantic model customized with the min/max constraints
        specified for this question instance. If permissive=True, constraints are ignored.

        Returns:
            A Pydantic model class tailored to this question's constraints.

        Examples:
            >>> q = QuestionNumerical.example()
            >>> model = q.create_response_model()
            >>> model(answer=45).answer
            45
        """
        return create_numeric_response(
            self.min_value, self.max_value, self.permissive, self.max_decimal_places, self.step,
            allow_not_applicable=self.not_applicable_label is not None,
            allowed_values=self.allowed_values,
        )

    def _simulate_answer(self, human_readable: bool = False) -> dict:
        """
        Generate a simulated valid answer respecting min/max constraints.

        Overrides the base class method to ensure values are within defined bounds.

        Args:
            human_readable: Flag for human-readable output (not used for numerical questions)

        Returns:
            A dictionary with a valid numerical answer within constraints

        Examples:
            >>> q = QuestionNumerical(question_name="test", question_text="Test", min_value=1, max_value=10)
            >>> answer = q._simulate_answer()
            >>> 1 <= answer["answer"] <= 10
            True
        """
        from random import choice, randint, uniform

        if self.allowed_values is not None:
            return {"answer": choice(self.allowed_values), "comment": None, "generated_tokens": None}

        if self.step is not None:
            value = _step_sample(self.min_value, self.max_value, self.step, self.max_decimal_places)
            return {"answer": value, "comment": None, "generated_tokens": None}

        min_val = self.min_value if self.min_value is not None else 0
        max_val = self.max_value if self.max_value is not None else 100

        if self.max_decimal_places is not None:
            if self.min_value is None:
                min_val = min(min_val, max_val - 100)
            if self.max_value is None:
                max_val = max(max_val, min_val + 100)
            # Sampling integer grid points enforces both bounds even when the
            # authored endpoints do not align with the requested precision.
            bounds = [Decimal(str(v)) for v in (min_val, max_val)]
            places = min(
                self.max_decimal_places,
                max(6, *(-v.as_tuple().exponent for v in bounds)),
            )
            scale = 10**places
            first = ceil(Fraction(bounds[0]) * scale)
            last = floor(Fraction(bounds[1]) * scale)
            if first > last:
                raise QuestionCreationValidationError(
                    "No number within the bounds meets max_decimal_places"
                )
            point = randint(first, last)
            value = point // scale if point % scale == 0 else point / scale
            return {"answer": value, "comment": None, "generated_tokens": None}

        # Generate a value within the constraints
        if isinstance(min_val, int) and isinstance(max_val, int):
            value = randint(int(min_val), int(max_val))
        else:
            value = uniform(float(min_val), float(max_val))

        return {"answer": value, "comment": None, "generated_tokens": None}

    ################
    # Answer methods
    ################

    def _markdown_answer(self, view):
        text = "Enter a number" + md.bounds(self.min_value, self.max_value)
        if self.max_decimal_places is not None:
            text += f" with at most {self.max_decimal_places} decimal places"
        if self.step is not None:
            text += f" in increments of {self.step} from {self.min_value or 0}"
        if self.allowed_values is not None:
            text += " from the allowed values " + ", ".join(map(str, self.allowed_values))
        if self.not_applicable_label:
            text += f' or enter NA for “{self.not_applicable_label}”'
        return text + "."

    @property
    def question_html_content(self) -> str:
        """
        Generate HTML content for rendering the question in web interfaces.

        This property generates HTML markup for the question when it needs to be
        displayed in web interfaces or HTML contexts. For a numerical question,
        this is typically an input element with type="number".

        Returns:
            str: HTML markup for rendering the question.
        """
        from jinja2 import Template

        question_html_content = Template(
            """
        <div>
        <input type="number" id="{{ question_name }}" name="{{ question_name }}"{% if minimum is not none %} min="{{ minimum }}"{% endif %}{% if maximum is not none %} max="{{ maximum }}"{% endif %}{% if step %} step="{{ step }}"{% endif %}>
        </div>
        """
        ).render(
            question_name=self.question_name,
            minimum=self.min_value if self.step is not None else None,
            maximum=self.max_value if self.step is not None else None,
            step=self.step or (
                None
                if self.max_decimal_places is None
                else f"1e-{self.max_decimal_places}"
            ),
        )
        return question_html_content

    ################
    # Helpful methods
    ################
    @classmethod
    @inject_exception
    def example(cls, include_comment=False) -> QuestionNumerical:
        """
        Create an example instance of a numerical question.

        This class method creates a predefined example of a numerical question
        for demonstration, testing, and documentation purposes.

        Args:
            include_comment: Whether to include a comment field with the answer.

        Returns:
            QuestionNumerical: An example numerical question.

        Examples:
            >>> q = QuestionNumerical.example()
            >>> q.question_name
            'age'
            >>> q.question_text
            'You are a 45 year old man. How old are you in years?'
            >>> q.min_value
            0
            >>> q.max_value
            86.7
        """
        return cls(
            question_name="age",
            question_text="You are a 45 year old man. How old are you in years?",
            min_value=0,
            max_value=86.7,
            include_comment=include_comment,
        )


def main():
    """
    Demonstrate the functionality of the QuestionNumerical class.

    This function creates an example numerical question and demonstrates its
    key features including validation, serialization, and answer simulation.
    It's primarily intended for testing and development purposes.

    Note:
        This function will be executed when the module is run directly,
        but not when imported.
    """
    # Create an example question
    q = QuestionNumerical.example()
    print(f"Question text: {q.question_text}")
    print(f"Question name: {q.question_name}")
    print(f"Min value: {q.min_value}")
    print(f"Max value: {q.max_value}")

    # Validate an answer
    valid_answer = {"answer": 42}
    validated = q._validate_answer(valid_answer)
    print(f"Validated answer: {validated}")

    # Test constraints - this should be in range
    valid_constrained = {"answer": 75}
    constrained = q._validate_answer(valid_constrained)
    print(f"Valid constrained answer: {constrained}")

    # Simulate an answer
    simulated = q._simulate_answer()
    print(f"Simulated answer: {simulated}")

    # Serialization demonstration
    serialized = q.to_dict()
    print(f"Serialized: {serialized}")
    deserialized = QuestionBase.from_dict(serialized)
    print(
        f"Deserialization successful: {deserialized.question_text == q.question_text}"
    )

    # Run doctests
    import doctest

    doctest.testmod(optionflags=doctest.ELLIPSIS)
    print("Doctests completed")


if __name__ == "__main__":
    import doctest

    doctest.testmod(optionflags=doctest.ELLIPSIS)

    # Uncomment to run demonstration
    # main()
