from ..base import BaseException


class SurveyError(BaseException):
    """
    Base exception class for all survey-related errors.

    This exception is the parent class for all exceptions related to Survey operations,
    including creation, validation, and navigation. It provides a common type
    for catching any survey-specific error.

    This exception is raised directly when:
    - Question names don't meet validation requirements
    - Survey operations encounter general errors not covered by more specific exceptions
    """

    doc_page = "surveys"


class SurveyRoutingDependencyError(SurveyError):
    """A surviving routing rule needs the answer to the question being removed."""

    def __init__(self, question_name: str, affected_rules: list[dict]):
        self.question_name = question_name
        self.affected_rules = affected_rules
        owners = ", ".join(dict.fromkeys(rule["question"] for rule in affected_rules))
        super().__init__(
            f"Cannot remove {question_name!r}: routing at {owners} reads its answer.",
            show_docs=False,
        )


class SurveySamplingCapacityError(SurveyError):
    """Removing an item would leave fewer eligible questions than the configured draw."""

    def __init__(self, question_name: str, remaining: int, sample_size: int):
        self.question_name = question_name
        self.remaining = remaining
        self.sample_size = sample_size
        super().__init__(
            f"Removing {question_name!r} leaves an eligible pool of {remaining} for a "
            f"sample of {sample_size}. Change the eligible pool or sample size first.",
            show_docs=False,
        )


class SurveyCreationError(SurveyError):
    """
    Exception raised when there's an error creating or modifying a survey.

    This exception occurs when:
    - Adding skip rules to EndOfSurvey (which isn't allowed)
    - Combining surveys with non-default rules
    - Adding questions with duplicate names
    - Creating invalid question groups
    - Validating group names and boundaries

    To fix this error:
    1. Ensure all question names in a survey are unique
    2. Don't add skip rules to EndOfSurvey
    3. Check that question groups are properly defined
    4. When combining surveys, ensure they're compatible

    Examples:
        ```python
        survey.add(question)  # Raises SurveyCreationError if question's name already exists
        survey.add_rules_to_question(EndOfSurvey)  # Raises SurveyCreationError
        ```
    """

    doc_anchor = "assemble-questions"


class SurveyHasNoRulesError(SurveyError):
    """
    Exception raised when rules are required but not found for a question.

    This exception occurs when:
    - The survey's next_question method is called but no rules exist for the current question
    - Navigation can't proceed because there's no defined path forward

    To fix this error:
    1. Add appropriate rules to all questions in the survey
    2. Ensure the survey has a complete navigation path from start to finish
    3. Use default rules where appropriate (add_default_rules method)

    Examples:
        ```python
        survey.next_question(0)  # Raises SurveyHasNoRulesError if question 0 has no rules
        ```
    """

    doc_anchor = "logic-piping-and-memory"


class SurveyRuleSendsYouBackwardsError(SurveyError):
    """
    Exception raised when a rule would navigate backward in the survey flow.

    This exception occurs during rule initialization to prevent rules that
    would navigate backward in the survey flow, which is not allowed.

    Backward navigation creates potential loops and is generally considered
    poor survey design. EDSL enforces forward-only navigation.

    To fix this error:
    1. Redesign your survey to avoid backward navigation
    2. Use forward-only rules with proper branching logic
    3. Consider using memory to carry forward information if needed

    Examples:
        ```python
        survey.add_rule(question_index=2, rule=Rule(lambda x: True, 1))  # Raises SurveyRuleSendsYouBackwardsError
        ```
    """

    doc_anchor = "logic-piping-and-memory"


class SurveyRuleSkipLogicSyntaxError(SurveyError):
    """
    Exception raised when a rule's expression has invalid syntax.

    This exception occurs when:
    - The expression in a rule is not valid Python syntax
    - The expression can't be parsed or compiled

    To fix this error:
    1. Check the syntax of your rule expression
    2. Ensure all variables in the expression are properly referenced
    3. Test the expression in isolation to verify it's valid Python

    Examples:
        ```python
        Rule(lambda x: x[question] ==, 1)  # Raises SurveyRuleSkipLogicSyntaxError (invalid syntax)
        ```
    """

    doc_anchor = "logic-piping-and-memory"


class SurveyRuleReferenceInRuleToUnknownQuestionError(SurveyError):
    """
    Exception raised when a rule references an unknown question.

    This exception is designed to catch cases where a rule's condition
    references a question that doesn't exist in the survey.

    To fix this error:
    1. Ensure all questions referenced in rule conditions exist in the survey
    2. Check for typos in question names or indices

    Note: This exception is defined but not actively used in the codebase.
    It raises Exception("not used") to indicate this state.
    """

    def __init__(self, message="Rule references an unknown question", **kwargs):
        super().__init__(message, **kwargs)


class SurveyRuleRefersToFutureStateError(SurveyError):
    """
    Exception raised when a rule references questions that come later in the survey.

    This exception occurs when:
    - A rule condition refers to questions that haven't been presented yet
    - Rule evaluation would require information not yet collected

    To fix this error:
    1. Redesign your rules to only reference current or previous questions
    2. Ensure rule conditions only depend on information already collected
    3. Restructure your survey if you need different branching logic

    Examples:
        ```python
        # If question 3 hasn't been asked yet:
        Rule(lambda x: x['q3_answer'] == 'Yes', next_question=4)  # Raises SurveyRuleRefersToFutureStateError
        ```
    """

    doc_anchor = "logic-piping-and-memory"


class SurveyRuleCollectionHasNoRulesAtNodeError(SurveyError):
    """
    Exception raised when no rules are found for a specific question during navigation.

    This exception occurs when:
    - The RuleCollection's next_question method can't find applicable rules
    - A survey is trying to determine the next question but has no rule for the current state

    To fix this error:
    1. Add rules for all questions in your survey
    2. Ensure rules are properly added to the RuleCollection
    3. Add default rules where appropriate

    Examples:
        ```python
        # If rule_collection has no rules for question 2:
        rule_collection.next_question(2, {})  # Raises SurveyRuleCollectionHasNoRulesAtNodeError
        ```
    """

    doc_anchor = "logic-piping-and-memory"


class SurveyRuleCannotEvaluateError(SurveyError):
    """
    Exception raised when a rule expression cannot be evaluated.

    This exception occurs when:
    - The rule's expression fails to evaluate with the provided data
    - Required variables are missing in the evaluation context
    - The expression contains errors that only appear at runtime

    To fix this error:
    1. Check that your rule expression is valid
    2. Ensure all referenced variables are available in the context
    3. Add error handling in complex expressions
    4. Test rules with sample data before using in production

    Examples:
        ```python
        # If 'q1_answer' is not in the data dictionary:
        Rule(lambda x: x['q1_answer'] == 'Yes', 2).evaluate({})  # Raises SurveyRuleCannotEvaluateError
        ```
    """

    doc_anchor = "logic-piping-and-memory"


class SurveyQuestionsToRandomizeError(SurveyCreationError):
    """
    Exception raised when the questions_to_randomize parameter is invalid.

    This exception occurs when:
    - The questions_to_randomize parameter is not a list of strings
    - One or more question names in questions_to_randomize don't exist in the survey
    - A non-string value is included in questions_to_randomize
    - A linear scale is included, whose options only mean something in order

    To fix this error:
    1. Ensure questions_to_randomize is a list of strings
    2. Verify that each string matches a question_name in the survey
    3. Check for typos in question names
    4. For a linear scale, use randomize_scale_direction() instead

    Examples:
        ```python
        # Invalid: question name doesn't exist
        Survey([q1, q2], questions_to_randomize=['q1', 'q3'])  # Raises SurveyQuestionsToRandomizeError

        # Invalid: non-string value
        Survey([q1, q2], questions_to_randomize=['q1', 123])  # Raises SurveyQuestionsToRandomizeError
        ```
    """

    doc_anchor = "assemble-questions"


class DuplicateQuestionNameError(SurveyCreationError):
    """
    Exception raised when duplicate question names are detected in a survey.

    This exception occurs when:
    - A survey is created or modified with multiple questions having the same name
    - Question names must be unique within a survey to ensure proper identification

    To fix this error:
    1. Ensure all questions in the survey have unique names
    2. Check the duplicate_names property to see which names are duplicated
    3. Rename questions to have distinct identifiers

    Examples:
        ```python
        # Creating a survey with duplicate names
        q1 = QuestionFreeText(question_name="age", question_text="What is your age?")
        q2 = QuestionMultipleChoice(question_name="age", question_text="Age group?", ...)
        Survey([q1, q2])  # Raises DuplicateQuestionNameError: duplicate_names=['age']
        ```
    """

    doc_anchor = "assemble-questions"


class SurveyPipingReferenceError(SurveyCreationError):
    """
    Exception raised when a question pipes/references data from a question that comes later in the survey.

    This exception occurs when:
    - A question's text uses Jinja2 templating to reference answers from questions that haven't been asked yet
    - The survey order is invalid because a question depends on future data

    Forward references in piping create an impossible situation where a question needs
    data that doesn't exist yet. Questions can only reference answers from questions
    that appear earlier in the survey.

    To fix this error:
    1. Reorder your survey so dependent questions come after the questions they reference
    2. Ensure piping only references previous questions, not future ones
    3. Check your survey.dag() to visualize dependencies

    Examples:
        ```python
        # Invalid: q2 references q1 but comes before it
        q1 = QuestionFreeText(question_name="q1", question_text="What is your name?")
        q2 = QuestionFreeText(question_name="q2", question_text="Hello {{ q1.answer }}, what is your age?")
        Survey([q2, q1])  # Raises SurveyPipingReferenceError

        # Valid: q2 comes after q1
        Survey([q1, q2])  # OK
        ```
    """

    doc_anchor = "logic-piping-and-memory"
