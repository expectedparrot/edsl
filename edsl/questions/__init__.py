"""
EDSL Questions Module: The core system for creating and processing questions.

The questions module provides a comprehensive framework for creating, validating,
and processing various types of questions that can be asked to language models.
It is one of the foundational components of EDSL and enables the creation of 
surveys, interviews, and other question-based interactions.

Key Features:
-------------
- A wide variety of question types including free text, multiple choice, checkbox, etc.
- Consistent interface for asking questions to language models
- Robust validation of responses
- Support for question templates and parameterization with scenarios
- Integration with the rest of the EDSL framework
- Extensible architecture for creating custom question types

Question Types:
--------------
Core Question Types:
- QuestionFreeText: Free-form text responses without constraints
- QuestionMultipleChoice: Selection from a predefined list of options
- QuestionCheckBox: Selection of multiple options from a predefined list
- QuestionNumerical: Numeric responses within an optional range
- QuestionList: Responses in the form of lists or arrays
- QuestionDict: Responses with key-value pairs
- QuestionMatrix: Grid-based responses with rows and columns
- QuestionBudget: Allocation of a budget across multiple options
- QuestionDistribution: Probability mass across outcomes or numerical intervals
- QuestionDemand: Quantities demanded at various price points (demand curve)
- QuestionRank: Ordering of items by preference or other criteria
- QuestionExtract: Extraction of specific information from text or data
- QuestionDropdown: BM25-powered search through large option sets
- QuestionInterview: Simulates interview dialogue between interviewer and respondent
- QuestionDrawing: Freehand paths and named curves in data coordinates
- QuestionDiagram: Renders Graphviz DOT source as an SVG or PNG FileStore

Derived Question Types:
- QuestionLikertFive: Standard 5-point Likert scale (agree/disagree)
- QuestionLinearScale: Linear scale with customizable range and labels
- QuestionYesNo: Simple binary yes/no response
- QuestionTopK: Selection of top K items from a list of options
- QuestionMultipleChoiceWithOther: Multiple choice with option to specify "Other" custom response
- QuestionCheckBoxWithOther: Selection of multiple options with custom "Other" responses
- QuestionEDSLObject: Expects JSON representation of any EDSL object (questions, surveys, agents, scenarios, etc.) as answer

Technical Architecture:
---------------------
1. Base Classes and Mixins:
   - QuestionBase: Abstract base class for all question types
   - SimpleAskMixin: Basic asking functionality to models and agents
   - AnswerValidatorMixin: Validation of responses
   - QuestionBasePromptsMixin: Template-based prompt generation
   - QuestionBaseGenMixin: Integration with language models
   
2. Validation System:
   - Response validators ensure answers conform to expected formats
   - Pydantic models provide schema validation
   - Repair functionality attempts to fix invalid responses
   
3. Template System:
   - Jinja2 templates for consistent prompt generation
   - Separate templates for answering instructions and question presentation
   - Support for dynamic content through scenario variables

4. Registry System:
   - RegisterQuestionsMeta metaclass for automatic registration
   - Question types are automatically available for serialization
   - Registry enables runtime lookup of question types

Example Usage:
-------------
    >>> from edsl import QuestionFreeText
    >>> question = QuestionFreeText(
    ...     question_name="greeting",
    ...     question_text="Say hello to the user."
    ... )
    >>> from edsl.language_models import Model
    >>> model = Model()
    >>> # result = question.by(model).run()
    
    >>> from edsl import QuestionMultipleChoice
    >>> choice_q = QuestionMultipleChoice(
    ...     question_name="preference",
    ...     question_text="Which color do you prefer?",
    ...     question_options=["Red", "Blue", "Green", "Yellow"]
    ... )
    >>> # result = choice_q.by(model).run()

Integration with Surveys:
-----------------------
Questions can be combined into surveys for more complex interactions:

    # Note: Actual survey usage in code
    # from edsl import Survey
    # survey = Survey()
    # survey.add_question(question)
    # survey.add_question(choice_q)
    # results = survey.by(model).run()

Extension Points:
---------------
The questions module is designed to be extensible:
- Create custom question types by subclassing QuestionBase
- Implement custom validators for specialized validation
- Define custom templates for unique presentation needs
- Combine questions in surveys with custom flow logic
"""

# Schemas and metadata
from .settings import Settings
from .register_questions_meta import RegisterQuestionsMeta

# Base Class and registry
from .question_base import QuestionBase
from .question_registry import Question

# Core Questions
from .question_check_box import QuestionCheckBox
from .question_checkbox_matrix import QuestionCheckboxMatrix
from .question_date import QuestionDate, QuestionDateTime
from .question_extract import QuestionExtract
from .question_email import QuestionEmail
from .question_free_text import QuestionFreeText
from .question_edit import QuestionEdit
from .question_url import QuestionURL
from .question_markdown import QuestionMarkdown
from .question_functional import QuestionFunctional
from .question_compute import QuestionCompute
from .question_detect_ai import QuestionDetectAI, DetectAI
from .question_list import QuestionList
from .question_side_by_side import QuestionSideBySide
from .question_matrix import QuestionMatrix
from .question_matrix_with_text import QuestionMatrixWithText
from .question_dict import QuestionDict
from .question_multiple_choice import QuestionMultipleChoice
from .probabilistic_response import ProbabilisticResponse
from .question_numerical import QuestionNumerical
from .question_numerical_range import QuestionNumericalRange
from .question_budget import QuestionBudget
from .question_distribution import QuestionDistribution
from .question_demand import QuestionDemand
from .question_rank import QuestionRank
from .question_group_rank import QuestionGroupRank
from .question_random import QuestionRandom
from .question_dropdown import QuestionDropdown
from .question_interview import QuestionInterview
from .question_group_discussion import QuestionGroupDiscussion
from .question_diagram import QuestionDiagram
from .question_drawing import QuestionDrawing

# Questions derived from core questions
from .question_likert_five import QuestionLikertFive
from .question_linear_scale import QuestionLinearScale
from .question_yes_no import QuestionYesNo
from .question_top_k import QuestionTopK
from .question_multiple_choice_with_other import QuestionMultipleChoiceWithOther
from .question_checkbox_with_other import QuestionCheckBoxWithOther
from .question_file_upload import QuestionFileUpload
from .question_edsl_object import QuestionEDSLObject
from .question_pydantic import QuestionPydantic
from .question_thinking import QuestionThinking, thinking_question
from .question_image_click import QuestionImageClick
from .question_image_generation import QuestionImageGeneration
from .survey_message import SurveyMessage

from .exceptions import QuestionScenarioRenderError

# Import validation modules
from .validation_logger import (
    log_validation_failure,
    get_validation_failure_logs,
    clear_validation_logs,
)
from .validation_analysis import (
    get_validation_failure_stats,
    suggest_fix_improvements,
    export_improvements_report,
)
from .validation_html_report import generate_html_report, generate_and_open_report

__all__ = [
    # Exceptions
    "QuestionScenarioRenderError",
    # Schema and metadata
    "Settings",
    "RegisterQuestionsMeta",
    # Base question class and registry
    "QuestionBase",
    "Question",
    # Core question types
    "QuestionFreeText",
    "QuestionEdit",
    "QuestionURL",
    "QuestionMarkdown",
    "QuestionMultipleChoice",
    "QuestionCheckBox",
    "QuestionCheckboxMatrix",
    "QuestionDate",
    "QuestionDateTime",
    "QuestionDict",
    "QuestionExtract",
    "QuestionEmail",
    "QuestionFunctional",
    "QuestionCompute",
    "QuestionDetectAI",
    "DetectAI",
    "QuestionList",
    "QuestionMatrix",
    "QuestionSideBySide",
    "QuestionMatrixWithText",
    "QuestionNumerical",
    "QuestionNumericalRange",
    "QuestionBudget",
    "QuestionDemand",
    "QuestionRank",
    "QuestionGroupRank",
    "QuestionRandom",
    "QuestionDropdown",
    "QuestionInterview",
    "QuestionGroupDiscussion",
    "QuestionDiagram",
    "QuestionDrawing",
    # Derived question types
    "QuestionLinearScale",
    "QuestionTopK",
    "QuestionLikertFive",
    "QuestionYesNo",
    "QuestionMultipleChoiceWithOther",
    "QuestionCheckBoxWithOther",
    "QuestionFileUpload",
    "QuestionEDSLObject",
    "QuestionPydantic",
    "QuestionThinking",
    "QuestionImageClick",
    "QuestionImageGeneration",
    "SurveyMessage",
    "thinking_question",
    # Validation utilities
    "log_validation_failure",
    "get_validation_failure_logs",
    "clear_validation_logs",
    "get_validation_failure_stats",
    "suggest_fix_improvements",
    "export_improvements_report",
    "generate_html_report",
    "generate_and_open_report",
]
