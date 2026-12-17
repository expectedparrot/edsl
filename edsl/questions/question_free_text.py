from __future__ import annotations
from typing import Optional

from uuid import uuid4

from pydantic import model_validator, field_validator, BaseModel


from .question_base import QuestionBase
from .response_validator_abc import ResponseValidatorABC
from .decorators import inject_exception


class FreeTextResponse(BaseModel):
    """
    Pydantic model for validating free text responses.

    This model defines the structure and validation rules for responses to
    free text questions. It ensures that responses contain a valid text string
    and that the answer and generated_tokens fields match when both are present.

    Attributes:
        answer: The text response string.
        generated_tokens: Optional raw LLM output for token tracking.

    Examples:
        >>> # Valid response with just answer
        >>> response = FreeTextResponse(answer="Hello world")
        >>> response.answer
        'Hello world'

        >>> # Valid response with matching tokens
        >>> response = FreeTextResponse(answer="Hello world", generated_tokens="Hello world")
        >>> response.answer
        'Hello world'

        >>> # Mismatched tokens are accepted (answer may differ from generated_tokens)
        >>> response = FreeTextResponse(answer="Hello world", generated_tokens="Different text")
        >>> response.answer
        'Hello world'

        >>> # Empty string is valid
        >>> response = FreeTextResponse(answer="")
        >>> response.answer
        ''
    """

    answer: str
    generated_tokens: Optional[str] = None

    @field_validator("answer", mode="before")
    @classmethod
    def convert_answer_to_string(cls, v):
        """Convert answer to string to handle integer responses from language models."""
        if v is not None:
            return str(v)
        return v

    @model_validator(mode="after")
    def validate_tokens_match_answer(self):
        """
        Accept answer even when it differs from generated_tokens.

        parse_response intentionally splits on the last newline: everything
        before it becomes 'answer', the last paragraph becomes 'comment',
        and 'generated_tokens' keeps the full raw text. These are meant to
        be different, so no equality check is needed for free text.

        Returns:
            The validated model instance.
        """
        return self


class FreeTextResponseValidator(ResponseValidatorABC):
    """
    Validator for free text question responses.

    This class implements the validation and fixing logic for free text responses.
    It ensures that responses contain a valid text string and provides methods
    to fix common issues in responses.

    Attributes:
        required_params: List of required parameters for validation.
        valid_examples: Examples of valid responses for testing.
        invalid_examples: Examples of invalid responses for testing.

    Examples:
        >>> from edsl import QuestionFreeText
        >>> q = QuestionFreeText.example()
        >>> validator = q.response_validator

        >>> # Fix mismatched tokens by using generated_tokens
        >>> response = {"answer": "Hello", "generated_tokens": "Goodbye"}
        >>> fixed = validator.fix(response)
        >>> fixed
        {'answer': 'Goodbye', 'generated_tokens': 'Goodbye'}

        >>> # Handle None values by converting to strings
        >>> response = {"answer": None, "generated_tokens": "Some text"}
        >>> fixed = validator.fix(response)
        >>> fixed
        {'answer': 'Some text', 'generated_tokens': 'Some text'}

        >>> # Validate fixed response
        >>> validated = validator.validate(fixed)
        >>> validated['answer'] == validated['generated_tokens']
        True

        >>> # Fix when only generated_tokens is present
        >>> response = {"generated_tokens": "Solo tokens"}
        >>> fixed = validator.fix(response)
        >>> fixed['answer'] == fixed['generated_tokens'] == "Solo tokens"
        True
    """

    required_params = []
    valid_examples = [({"answer": "This is great"}, {})]
    invalid_examples = [
        (
            {"answer": None},
            {},
            "Answer code must not be missing.",
        ),
    ]

    def fix(self, response: dict, verbose: bool = False) -> dict:
        """
        Fix common issues in free text responses.

        This method attempts to fix invalid responses by ensuring the answer
        field contains a valid string and is consistent with the generated_tokens
        field if present.

        Args:
            response: The response dictionary to fix.
            verbose: If True, print information about the fixing process.

        Returns:
            A fixed version of the response dictionary.

        Notes:
            - For free text responses, the answer is always synchronized with generated_tokens
            - Both fields are converted to strings to ensure type consistency
        """
        # Convert both answer and generated_tokens to strings to handle integer responses
        answer = response.get("answer")
        generated_tokens = response.get("generated_tokens")

        # Convert answer to string if it's not None
        if answer is not None:
            answer = str(answer)

        # Convert generated_tokens to string if it's not None
        if generated_tokens is not None:
            generated_tokens = str(generated_tokens)

        # If generated_tokens exists, prefer it over answer for consistency
        if generated_tokens is not None:
            return {
                "answer": generated_tokens,
                "generated_tokens": generated_tokens,
            }
        else:
            # If no generated_tokens, use the answer (converted to string)
            return {
                "answer": answer or "",
                "generated_tokens": None,
            }


class QuestionFreeText(QuestionBase):
    """
    A question that allows an agent to respond with free-form text.

    QuestionFreeText is one of the simplest and most commonly used question types
    in EDSL. It prompts an agent or language model to provide a textual response
    without any specific structure or constraints on the format. The response can
    be of any length and content, making it suitable for open-ended questions,
    explanations, storytelling, and other scenarios requiring unrestricted text.

    Attributes:
        question_type (str): Identifier for this question type, set to "free_text".
        _response_model: Pydantic model for validating responses.
        response_validator_class: Class used to validate and fix responses.

    Examples:
        >>> q = QuestionFreeText(
        ...     question_name="opinion",
        ...     question_text="What do you think about AI?"
        ... )
        >>> q.question_type
        'free_text'

        >>> from edsl.language_models import Model
        >>> model = Model("test", canned_response="I think AI is fascinating.")
        >>> result = q.by(model).run(disable_remote_inference=True)
        >>> answer = result.select("answer.*").to_list()[0]
        >>> "fascinating" in answer
        True
    """

    question_type = "free_text"
    _markdown_hint = "Free-text response"
    _response_model = FreeTextResponse
    response_validator_class = FreeTextResponseValidator

    def __init__(
        self,
        question_name: str,
        question_text: str,
        answering_instructions: Optional[str] = None,
        question_presentation: Optional[str] = None,
        numeric_range: Optional[dict] = None,
    ):
        """
        Initialize a new free text question.

        Args:
            question_name: Identifier for the question, used in results and templates.
                          Must be a valid Python variable name.
            question_text: The actual text of the question to be asked.
            answering_instructions: Optional additional instructions for answering
                                    the question, overrides default instructions.
            question_presentation: Optional custom presentation template for the
                                  question, overrides default presentation.
            numeric_range: Decimal text bounds (gt, gte, lt, lte) with an optional
                           enabled template. Answers retain their original spelling.

        Examples:
            >>> q = QuestionFreeText(
            ...     question_name="feedback",
            ...     question_text="Please provide your thoughts on this product."
            ... )
            >>> q.question_name
            'feedback'

            >>> q = QuestionFreeText(
            ...     question_name="explanation",
            ...     question_text="Explain how photosynthesis works.",
            ...     answering_instructions="Provide a detailed scientific explanation."
            ... )
        """
        self.question_name = question_name
        self.question_text = question_text
        self.answering_instructions = answering_instructions
        self.question_presentation = question_presentation
        if numeric_range is not None:
            from .numeric_text import numeric_text_range

            self._numeric_range = numeric_text_range(numeric_range)

    @property
    def numeric_range(self):
        return getattr(self, "_numeric_range", None)

    @property
    def response_model(self):
        if self.numeric_range is None:
            return super().response_model
        from .numeric_text import validate_numeric_text

        limits = self.numeric_range

        class BoundedTextResponse(FreeTextResponse):
            @field_validator("answer")
            @classmethod
            def check_range(cls, value):
                return validate_numeric_text(value, limits)

        return BoundedTextResponse

    @property
    def new_default_instructions(self):
        instructions = super().new_default_instructions
        if self.numeric_range and self.numeric_range.get("enabled", "True") == "True":
            from .numeric_text import range_hint
            from ..prompts import Prompt

            return instructions + Prompt("\n" + range_hint(self.numeric_range))
        return instructions

    def _simulate_answer(self, human_readable=False):
        if self.numeric_range and self.numeric_range.get("enabled") != "False":
            from .numeric_text import example_numeric_text

            value = example_numeric_text(self.numeric_range)
            return {"answer": value, "generated_tokens": value}
        return super()._simulate_answer(human_readable)

    @property
    def question_html_content(self) -> str:
        """
        Generate HTML content for rendering the question in web interfaces.

        This property generates HTML markup for the question when it needs to be
        displayed in web interfaces or HTML contexts. For a free text question,
        this is typically a textarea element.

        Returns:
            str: HTML markup for rendering the question.

        Notes:
            - Uses Jinja2 templating to generate the HTML
            - Creates a textarea input element with the question_name as the ID and name
            - Can be used for displaying the question in web UIs or HTML exports
        """
        from jinja2 import Template

        question_html_content = Template(
            """
        <div>
        <textarea id="{{ question_name }}" name="{{ question_name }}"></textarea>
        </div>
        """
        ).render(question_name=self.question_name)
        return question_html_content

    @classmethod
    @inject_exception
    def example(cls, randomize: bool = False) -> "QuestionFreeText":
        """
        Create an example instance of a free text question.

        This class method creates a predefined example of a free text question
        for demonstration, testing, and documentation purposes.

        Args:
            randomize: If True, appends a random UUID to the question text to
                     ensure uniqueness in tests and examples.

        Returns:
            QuestionFreeText: An example free text question.

        Examples:
            >>> q = QuestionFreeText.example()
            >>> q.question_name
            'how_are_you'
            >>> q.question_text
            'How are you?'

            >>> q1 = QuestionFreeText.example(randomize=True)
            >>> q2 = QuestionFreeText.example(randomize=True)
            >>> q1.question_text != q2.question_text
            True
        """
        addition = "" if not randomize else str(uuid4())
        return cls(question_name="how_are_you", question_text=f"How are you?{addition}")


def main():
    """
    Demonstrate the functionality of the QuestionFreeText class.

    This function creates an example free text question and demonstrates its
    key features including validation, serialization, and answer simulation.
    It's primarily intended for testing and development purposes.

    Note:
        This function will be executed when the module is run directly,
        but not when imported.
    """
    from .question_free_text import QuestionFreeText

    # Create an example question
    q = QuestionFreeText.example()
    print(f"Question text: {q.question_text}")
    print(f"Question name: {q.question_name}")

    # Validate an answer
    valid_answer = {"answer": "I like custard", "generated_tokens": "I like custard"}
    validated = q._validate_answer(valid_answer)
    print(f"Validated answer: {validated}")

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
