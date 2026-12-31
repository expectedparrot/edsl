"""A Survey is a collection of questions that can be administered to an Agent or a Human.

This module defines the Survey class, which is the central data structure for creating
and managing surveys. A Survey consists of questions, instructions, and rules that
determine the flow of questions based on previous answers.

Surveys can include skip logic, memory management, and question groups.
"""

from __future__ import annotations
import copy
import re
import random
import re
from uuid import uuid4
from pathlib import Path

from typing import (
    Any,
    Generator,
    Optional,
    Union,
    List,
    Callable,
    TYPE_CHECKING,
    Dict,
    Tuple,
)
from typing_extensions import Literal
from ..base import Base
from ..scenarios import Scenario
from ..utilities import remove_edsl_version

if TYPE_CHECKING:
    from ..questions import QuestionBase
    from ..agents import Agent, AgentList
    from .dag import DAG
    from ..language_models import LanguageModel, ModelList
    from ..caching import Cache
    from ..jobs import Jobs
    from ..results import Results, Result
    from ..scenarios import ScenarioList
    from ..buckets.bucket_collection import BucketCollection
    from ..key_management.key_lookup import KeyLookup
    from ..scenarios import FileStore

    # Define types for documentation purpose only
    VisibilityType = Literal["unlisted", "public", "private"]
    Table = Any  # Type for table display
    # Type alias for docx document
    Document = Any

    QuestionType = Union[QuestionBase, "Instruction", "ChangeInstruction"]
    QuestionGroupType = Dict[str, Tuple[int, int]]


from ..instructions import InstructionCollection
from ..instructions import Instruction
from ..instructions import ChangeInstruction

from .base import EndOfSurvey, EndOfSurveyParent
from .descriptors import QuestionsDescriptor, QuestionsToRandomizeDescriptor
from .memory import MemoryPlan
from ..instructions import InstructionHandler
from .edit_survey import EditSurvey
from .memory import MemoryManagement
from .rules import RuleManager, RuleCollection
from .survey_export import SurveyExport
from .pseudo_indices import PseudoIndices
from .survey_navigator import SurveyNavigator
from .survey_git import SurveyGitDescriptor
from .exceptions import (
    SurveyCreationError,
    SurveyError,
)


def _sanitize_source_template(text: str) -> str:
    """Neutralize source-answer and logic templates for use in a meta-survey.

    Source *answer* references cannot resolve in the meta-survey (the source
    questions are not asked there), so they are rewritten to prose. Scenario
    references, however, are the subject of the question and must survive so the
    meta-survey can still be run across scenarios via ``.by(scenarios)``. A bare
    ``{{ field }}`` (no dotted path) is treated as a scenario/field reference and
    preserved; a dotted ``{{ q0.answer }}`` becomes prose; anything else piped is
    replaced with a neutral placeholder. ``{% ... %}`` logic blocks are removed.
    """

    def _replace(match: "re.Match") -> str:
        inner = match.group(1).strip()
        head = inner.split("|")[0].strip()  # ignore any Jinja filters
        # Scenario subject -> keep verbatim so scenarios still fill it at run time.
        if head.startswith("scenario.") or head.startswith("scenario["):
            return match.group(0)
        # Bare field name (no dotted path) -> scenario/agent fill; keep verbatim.
        if re.fullmatch(r"[A-Za-z_]\w*", head):
            return match.group(0)
        # Source answer reference -> readable prose.
        answer_ref = re.fullmatch(r"([A-Za-z_]\w*)\.answer", head)
        if answer_ref:
            return f"the answer to {answer_ref.group(1)}"
        return "[a piped source value]"

    text = re.sub(r"\{\{(.*?)\}\}", _replace, text)
    text = re.sub(r"\{%.*?%\}", "[conditional source text]", text)
    return text


class Survey(Base):
    """A collection of questions with logic for navigating between them.

    Survey is the main class for creating, modifying, and running surveys. It supports:

    - Skip logic: conditional navigation between questions based on previous answers
    - Memory: controlling which previous answers are visible to agents
    - Question grouping: organizing questions into logical sections
    - Randomization: randomly ordering certain questions to reduce bias
    - Instructions: adding non-question elements to guide respondents

    A Survey instance can be used to:
    1. Define a set of questions and their order
    2. Add rules for navigating between questions
    3. Run the survey with agents or humans
    4. Export the survey in various formats

    The survey maintains the order of questions, any skip logic rules, and handles
    serialization for storage or transmission.
    """

    __documentation__ = """https://docs.expectedparrot.com/en/latest/surveys"""

    git = SurveyGitDescriptor()

    questions = QuestionsDescriptor()
    """A descriptor that manages the list of questions in the survey.
    
    This descriptor handles the setting and getting of questions, ensuring
    proper validation and maintaining internal data structures. It manages
    both direct question objects and their names.
    
    The underlying questions are stored in the protected `_questions` attribute,
    while this property provides the public interface for accessing them.
    
    Notes:
        - The presumed order of the survey is the order in which questions are added
        - Questions must have unique names within a survey
        - Each question can have rules associated with it that determine the next question
    """

    questions_to_randomize = QuestionsToRandomizeDescriptor()
    """A descriptor that manages the list of question names to randomize.
    
    This descriptor validates that all question names in the list are strings
    and exist in the survey. When set to None, it defaults to an empty list.
    
    The underlying list is stored in the protected `_questions_to_randomize` attribute,
    while this property provides the public interface for accessing it.
    
    Notes:
        - All question names must exist in the survey
        - Only string values are allowed
        - Defaults to an empty list if not specified
    """

    def __init__(
        self,
        questions: Optional[List["QuestionType"] | str] = None,
        memory_plan: Optional["MemoryPlan"] = None,
        rule_collection: Optional["RuleCollection"] = None,
        question_groups: Optional["QuestionGroupType"] = None,
        name: Optional[str] = None,
        questions_to_randomize: Optional[List[str]] = None,
        options_to_pin: Optional[Dict[str, List]] = None,
        scale_direction_randomization: Optional[dict] = None,
        question_sampling: Optional[dict] = None,
        question_order: Optional[dict] = None,
        _internal_copy: bool = False,
    ):
        """Initialize a new Survey instance.

        This constructor sets up a new survey with the provided questions and optional
        configuration for memory, rules, grouping, and randomization.

        Args:
            questions: A list of question objects to include in the survey.
                Can include QuestionBase objects, Instructions, and ChangeInstructions.
            memory_plan: Defines which previous questions and answers are available
                when answering each question. If None, a default plan is created.
            rule_collection: Contains rules for determining which question comes next
                based on previous answers. If None, default sequential rules are created.
            question_groups: A dictionary mapping group names to (start_idx, end_idx)
                tuples that define groups of questions.
            name: DEPRECATED. The name of the survey.
            questions_to_randomize: A list of question names to randomize when the
                survey is drawn. This affects the order of options in these questions.
            question_sampling: Versioned policy for exact-count sampling from
                explicitly named eligible questions. Prefer ``sample_questions``.
            question_order: Versioned plan of named question blocks. Prefer
                ``randomize_question_order`` for within-block shuffling or
                ``randomize_block_order`` to shuffle complete blocks.

        Examples:
            Create a basic survey with three questions:

            >>> from edsl import QuestionFreeText
            >>> q1 = QuestionFreeText(question_text="What is your name?", question_name="name")
            >>> q2 = QuestionFreeText(question_text="What is your favorite color?", question_name="color")
            >>> q3 = QuestionFreeText(question_text="Is a hot dog a sandwich?", question_name="food")
            >>> s = Survey([q1, q2, q3])

            Create a survey with question groups:

            >>> s = Survey([q1, q2, q3], question_groups={"demographics": (0, 1), "food_questions": (2, 2)})
        """
        if questions is not None and isinstance(questions, str):
            pulled_survey = Survey.pull(questions)
            self.__dict__.update(pulled_survey.__dict__)
            return

        self.raw_passed_questions = questions

        true_questions = self._process_raw_questions(self.raw_passed_questions)

        self.rule_collection = RuleCollection(
            num_questions=len(true_questions) if true_questions else None
        )
        # the RuleCollection needs to be present while we add the questions; we might override this later
        # if a rule_collection is provided. This allows us to serialize the survey with the rule_collection.

        # this is where the Questions constructor is called.
        self.questions = true_questions
        # self.instruction_names_to_instructions = instruction_names_to_instructions

        self.memory_plan = memory_plan or MemoryPlan(self)

        if question_groups is not None:
            self.question_groups = {
                name: tuple(indices) for name, indices in question_groups.items()
            }
        else:
            self.question_groups = {}

        # if a rule collection is provided, use it instead of the constructed one
        if rule_collection is not None:
            self.rule_collection = rule_collection
        # The question list is authoritative, including for older serialized
        # surveys whose count was not updated after adding questions.
        self.rule_collection.num_questions = len(self.questions)

        self.name = name

        # Set through descriptor (handles validation and None -> [] conversion)
        self.questions_to_randomize = questions_to_randomize

        self.options_to_pin: Dict[str, List] = options_to_pin or {}
        self._scale_direction_randomization = None
        if scale_direction_randomization is not None:
            self._validate_scale_direction_randomization(
                scale_direction_randomization
            )
            self._scale_direction_randomization = copy.deepcopy(
                scale_direction_randomization
            )
        self._question_sampling = None
        if question_sampling is not None:
            self._validate_question_sampling(question_sampling)
            self._question_sampling = copy.deepcopy(question_sampling)
        self._question_order = {
            "version": 1,
            "blocks": [],
            "memory": {"mode": "preserve"},
        }
        if question_order is not None:
            self._validate_question_order(question_order)
            self._question_order = copy.deepcopy(question_order)

        self._seed: Optional[int] = None

        # Cache the InstructionCollection
        self._cached_instruction_collection: Optional[InstructionCollection] = None

        self._exporter = SurveyExport(self)
        self._navigator = SurveyNavigator(self)
        self._editor = EditSurvey(self)

        if not _internal_copy:
            from .dag import ConstructDAG

            ConstructDAG(self).validate()

    def to_meta_survey(
        self,
        sample_size: Optional[int] = None,
        question_framing: str = "For the population described by you",
        themes_by_question: Optional[dict[str, list[str]]] = None,
    ) -> "Survey":
        """Return a survey that elicits population response estimates for this survey.

        The returned survey is intended to be run with an Agent whose traits or
        instructions describe the target population. It translates known response
        spaces into typed EDSL distribution questions: one distribution for each
        single-choice question, one binary distribution per checkbox option, and
        one distribution per rank position. Free-text questions use a typed
        dictionary containing generated themes and their estimated proportions,
        unless a fixed theme codebook is supplied for that source question.
        Applicable skip conditions from the source survey are included explicitly.

        Args:
            sample_size: Optional number of respondents to estimate. When given,
                request estimated respondent counts as well as proportions.
            question_framing: Lead-in used to frame each generated question. The
                default is suitable when the Agent describes the target population.
            themes_by_question: Optional mapping from free-text source question
                names to fixed theme labels. Questions with a supplied codebook
                become ``QuestionDistribution`` questions over those labels (and
                a skipped outcome when applicable), instead of generating labels.
        """
        if sample_size is not None and (
            isinstance(sample_size, bool)
            or not isinstance(sample_size, int)
            or sample_size < 1
        ):
            raise ValueError("sample_size must be a positive integer or None")
        if not isinstance(question_framing, str) or not question_framing.strip():
            raise ValueError("question_framing must be a non-empty string")
        question_framing = question_framing.strip().rstrip(".,;:")
        if themes_by_question is None:
            themes_by_question = {}
        if not isinstance(themes_by_question, dict):
            raise ValueError(
                "themes_by_question must be a mapping of question names to theme lists"
            )
        source_questions_by_name = {
            question.question_name: question
            for question in self.questions
            if hasattr(question, "question_name")
        }
        for source_name, themes in themes_by_question.items():
            if source_name not in source_questions_by_name:
                raise ValueError(
                    f"themes_by_question refers to unknown source question {source_name!r}"
                )
            if (
                getattr(source_questions_by_name[source_name], "question_type", None)
                != "free_text"
            ):
                raise ValueError(
                    f"A fixed theme codebook can only be supplied for a free-text "
                    f"question; {source_name!r} is not free-text."
                )
            if (
                not isinstance(themes, list)
                or len(themes) < 2
                or any(
                    not isinstance(theme, str) or not theme.strip()
                    for theme in themes
                )
                or len({theme.strip().casefold() for theme in themes}) != len(themes)
            ):
                raise ValueError(
                    f"Themes for {source_name!r} must be a list of at least two "
                    "non-empty, unique strings."
                )
        from ..questions import QuestionDistribution, QuestionDict, QuestionList

        converted = []
        meta_names_by_source: dict[str, list[str]] = {}

        source_text_as_prose = _sanitize_source_template

        def _is_default_rule(rule) -> bool:
            return rule.expression == "True" and rule.priority == -1

        def _jumps_past(rule, question_index: int) -> bool:
            next_q = rule.next_q
            return next_q is EndOfSurvey or (
                isinstance(next_q, int) and question_index < next_q
            )

        def skip_conditions(
            question_index: int,
        ) -> list[tuple[str, list[str]]]:
            """Get source skip conditions and their source question names.

            Honors rule priority. A rule that jumps past this question only skips
            respondents when no competing rule of equal-or-higher priority at the
            same source question routes them into it (EDSL fires the highest
            priority true rule at each node). Flows where priority makes the skip
            population undecidable from static text are rejected rather than
            silently mislabeled.
            """
            conditions = []
            for rule in self.rule_collection:
                if _is_default_rule(rule):
                    continue
                direct_skip = rule.current_q == question_index and rule.before_rule
                jump_skips = rule.current_q < question_index and _jumps_past(
                    rule, question_index
                )
                if jump_skips:
                    # If another rule at the same source question has equal or
                    # higher priority but does NOT jump past this question, it can
                    # route some of the same respondents into it. Which population
                    # a shared condition actually skips is then undecidable from the
                    # expression text alone, so refuse rather than guess.
                    for other in self.rule_collection:
                        if (
                            other is rule
                            or other.before_rule
                            or _is_default_rule(other)
                            or other.current_q != rule.current_q
                        ):
                            continue
                        if other.priority >= rule.priority and not _jumps_past(
                            other, question_index
                        ):
                            raise ValueError(
                                "Survey.to_meta_survey cannot faithfully derive "
                                "the skip condition for source question index "
                                f"{question_index}: a rule jumping past it shares "
                                "the source question with a higher- or "
                                "equal-priority rule that routes into it. Simplify "
                                "the survey flow or convert it manually."
                            )
                if direct_skip or jump_skips:
                    source_names = re.findall(
                        r"\{\{\s*([A-Za-z_]\w*)\.answer\b",
                        rule.expression,
                    )
                    expression = source_text_as_prose(rule.expression)
                    item = (expression, source_names)
                    if item not in conditions:
                        conditions.append(item)
            return conditions

        def sample_text() -> str:
            if sample_size is None:
                return "Report proportions."
            return (
                f"Assume a sample size of {sample_size}; report proportions and "
                "approximate respondent counts."
            )

        def skip_text(
            conditions: list[tuple[str, list[str]]],
            *,
            include_skip_outcome: bool = True,
        ) -> str:
            if not conditions:
                return "This question has no skip condition in the source survey."
            source_names = list(
                dict.fromkeys(
                    source_name
                    for _expression, references in conditions
                    for source_name in references
                )
            )
            piped_estimates = []
            for source_name in source_names:
                for meta_name in meta_names_by_source.get(source_name, []):
                    piped_estimates.append(
                        f"Estimated population distribution for source question "
                        f"{source_name!r}: {{{{ {meta_name}.answer }}}}"
                    )
            pipe_context = (
                " Previous source estimates are provided here: "
                + "; ".join(piped_estimates)
                + "."
                if piped_estimates
                else ""
            )
            expressions = "; ".join(expression for expression, _refs in conditions)
            skip_representation = (
                "Represent these respondents with the 'Skipped by survey logic' "
                "outcome."
                if include_skip_outcome
                else "Report this share in the skipped_proportion field."
            )
            distribution_instruction = (
                "Estimate the response distribution among respondents who are not "
                "skipped, then scale it by the share reaching this question so all "
                "outcomes, including skipped, sum to 1."
                if include_skip_outcome
                else "Estimate theme proportions conditional on answering; keep the "
                "skipped share separate from those theme proportions."
            )
            return (
                "Respondents meeting the source skip condition(s) are skipped: "
                + expressions
                + ". "
                + skip_representation
                + " Use the piped source estimate(s) to determine the population "
                "share meeting each condition. "
                + distribution_instruction
                + pipe_context
            )

        def _is_templated(value) -> bool:
            return isinstance(value, str) and any(
                marker in value for marker in ("{{", "{%", "{#")
            )

        def _options_are_dynamic(options) -> bool:
            """True when response options are piped/templated rather than literal.

            QuestionOptionsDescriptor accepts a literal list, a template string
            (e.g. ``"{{ choices }}"``), or a combine mapping
            (e.g. ``{"from": "{{ choices }}", "add": ["Other"]}``). Only a literal
            list can be converted mechanically; the string and mapping forms, and
            a list containing a templated entry, are dynamic.
            """
            if _is_templated(options):
                return True
            if isinstance(options, dict):
                return True
            if isinstance(options, (list, tuple)):
                return any(_is_templated(option) for option in options)
            return False

        for index, question in enumerate(self.questions):
            if not hasattr(question, "question_name"):
                continue
            name = question.question_name
            conditions = skip_conditions(index)
            kind = getattr(question, "question_type", "unknown")
            options = getattr(question, "question_options", None)
            source_question_text = source_text_as_prose(question.question_text)
            generated_for_source = []
            if options is not None and _options_are_dynamic(options):
                raise ValueError(
                    f"Survey.to_meta_survey cannot mechanically convert question "
                    f"{name!r} because its response options are dynamically piped."
                )
            if kind in {"multiple_choice", "yes_no", "linear_scale"} and options:
                outcomes = [str(option) for option in options]
                if conditions:
                    outcomes.append("Skipped by survey logic")
                labels = getattr(question, "option_labels", None)
                label_text = ""
                if isinstance(labels, dict) and labels:
                    rendered = "; ".join(
                        f"{key} = {value}" for key, value in labels.items()
                    )
                    label_text = (
                        f" The outcome values carry these meanings: {rendered}. "
                        "Treat the numeric values as the outcome keys."
                    )
                prompt = (
                    f"{question_framing}, estimate the response "
                    f"distribution for this question: {source_question_text}\n\n"
                    f"Use exactly these outcomes: {outcomes!r}.{label_text} "
                    "Report probabilities that sum to 1. "
                    + skip_text(conditions)
                    + " "
                    + sample_text()
                )
                meta_name = f"meta_{index}_{name}"
                converted.append(
                    QuestionDistribution(
                        question_name=meta_name,
                        question_text=prompt,
                        question_options=outcomes,
                    )
                )
                generated_for_source.append(meta_name)
            elif kind == "checkbox" and options:
                all_choices = [str(choice) for choice in options]
                min_sel = getattr(question, "min_selections", None)
                max_sel = getattr(question, "max_selections", None)
                limits = []
                if min_sel is not None:
                    limits.append(f"at least {min_sel}")
                if max_sel is not None:
                    limits.append(f"at most {max_sel}")
                limit_text = (
                    f" Respondents must select {' and '.join(limits)} of the options."
                    if limits
                    else ""
                )
                for option_index, option in enumerate(options):
                    outcomes = ["Selected", "Not selected"]
                    if conditions:
                        outcomes.append("Skipped by survey logic")
                    prompt = (
                        f"{question_framing}, estimate whether "
                        f"respondents would select {option!r} for: "
                        f"{source_question_text}\n\nThe full set of options is "
                        f"{all_choices!r}.{limit_text} Estimate this one option "
                        "accounting for the competing choices and any selection "
                        f"limit. Use exactly these outcomes: {outcomes!r}. Report "
                        "probabilities that sum to 1. "
                        + skip_text(conditions)
                        + " "
                        + sample_text()
                    )
                    meta_name = f"meta_{index}_{name}_option_{option_index}"
                    converted.append(
                        QuestionDistribution(
                            question_name=meta_name,
                            question_text=prompt,
                            question_options=outcomes,
                        )
                    )
                    generated_for_source.append(meta_name)
            elif kind == "rank" and options:
                num_positions = min(
                    getattr(question, "num_selections", len(options)) or len(options),
                    len(options),
                )
                for position in range(num_positions):
                    outcomes = [str(option) for option in options]
                    if getattr(question, "permissive", False):
                        outcomes.append(f"No item at rank {position + 1}")
                    if conditions:
                        outcomes.append("Skipped by survey logic")
                    prompt = (
                        f"{question_framing}, estimate the "
                        f"distribution of the item placed at rank {position + 1} "
                        f"for: {source_question_text}\n\nUse exactly these "
                        f"outcomes: {outcomes!r}. Report probabilities that sum "
                        "to 1. "
                        + skip_text(conditions)
                        + " "
                        + sample_text()
                    )
                    meta_name = f"meta_{index}_{name}_rank_{position + 1}"
                    converted.append(
                        QuestionDistribution(
                            question_name=meta_name,
                            question_text=prompt,
                            question_options=outcomes,
                        )
                    )
                    generated_for_source.append(meta_name)
            elif kind == "free_text" and name in themes_by_question:
                theme_outcomes = [
                    theme.strip() for theme in themes_by_question[name]
                ]
                if conditions and any(
                    theme.casefold() == "skipped by survey logic"
                    for theme in theme_outcomes
                ):
                    raise ValueError(
                        f"The theme label 'Skipped by survey logic' is reserved "
                        f"for the skip outcome in question {name!r}."
                    )
                outcomes = list(theme_outcomes)
                if conditions:
                    outcomes.append("Skipped by survey logic")
                prompt = (
                    f"{question_framing}, estimate the distribution of response "
                    f"themes for: {source_question_text}\n\n"
                    f"Use exactly these theme outcomes: {theme_outcomes!r}. "
                    "Classify each answer into its single best-fitting theme; treat "
                    "the themes as the complete, mutually exclusive codebook. Report "
                    "probabilities summing to 1 across the full population. "
                    + skip_text(conditions)
                    + " "
                    + sample_text()
                )
                meta_name = f"meta_{index}_{name}"
                converted.append(
                    QuestionDistribution(
                        question_name=meta_name,
                        question_text=prompt,
                        question_options=outcomes,
                    )
                )
                generated_for_source.append(meta_name)
            elif kind == "free_text":
                # Themes are not in the source response space, so this is the one
                # case where the model must generate outcome labels.
                prompt = (
                    f"{question_framing}, estimate the distribution "
                    f"of themes in responses to: {source_question_text}\n\n"
                    "Return themes and matching proportions for respondents who "
                    "answer the question; do not include skipped respondents as a "
                    "theme. Those theme proportions should sum to 1 among answerers. "
                    "Report the skipped share separately as a proportion of the full "
                    "sample. "
                    + skip_text(conditions, include_skip_outcome=False)
                    + " "
                    + sample_text()
                )
                meta_name = f"meta_{index}_{name}"
                converted.append(
                    QuestionDict(
                        question_name=meta_name,
                        question_text=prompt,
                        answer_keys=["themes", "proportions", "skipped_proportion"],
                        value_types=["list[str]", "list[float]", "float"],
                        value_descriptions=[
                            "Generated response themes",
                            "Estimated share for each theme, in matching order",
                            "Share skipped under the listed source rule(s), or 0 if none",
                        ],
                        answering_instructions=(
                            "Return JSON with exactly the requested fields. Keep themes "
                            "and proportions the same length. Theme proportions sum to "
                            "1 among respondents who answered; skipped_proportion is "
                            "the separate share of the full sample that skipped. Do not "
                            "include skipping as a theme."
                        ),
                    )
                )
                generated_for_source.append(meta_name)
            else:
                raise ValueError(
                    f"Survey.to_meta_survey cannot mechanically convert question "
                    f"{name!r} of type {kind!r}; supported types are multiple_choice, "
                    "yes_no, linear_scale, checkbox, rank, and free_text."
                )
            meta_names_by_source[name] = generated_for_source

        return Survey(converted)

    def to_meta_theme_survey(
        self,
        num_themes: int = 6,
    ) -> "Survey":
        """Return a survey that proposes fixed theme codebooks for free-text items.

        Run this auxiliary survey once, review the proposed labels, and pass the
        approved mapping to :meth:`to_meta_survey` as ``themes_by_question``.
        The Agent used to run it can describe a target population when the theme
        set should be tailored to that population.

        Args:
            num_themes: Exact number of theme labels to propose per free-text
                question. Defaults to six.
        """
        if (
            isinstance(num_themes, bool)
            or not isinstance(num_themes, int)
            or num_themes < 2
        ):
            raise ValueError("num_themes must be an integer of at least 2")
        from ..questions import QuestionList

        suggestions = []
        for index, question in enumerate(self.questions):
            if getattr(question, "question_type", None) != "free_text":
                continue
            source_question_text = _sanitize_source_template(question.question_text)
            prompt = (
                f"For responses to this survey question: {source_question_text}\n\n"
                f"Propose exactly {num_themes} concise themes that are collectively "
                "exhaustive and mutually exclusive for classifying one response. "
                "Make them specific to the question, use plain-language labels, and "
                "avoid catch-all categories unless needed for coverage."
            )
            suggestions.append(
                QuestionList(
                    question_name=f"meta_themes_{index}_{question.question_name}",
                    question_text=prompt,
                    min_list_items=num_themes,
                    max_list_items=num_themes,
                    answering_instructions=(
                        f'Return exactly a JSON list of {num_themes} quoted strings, '
                        'for example ["theme one", "theme two"]. Do not number '
                        "items or add prose. Each label should be concise, distinct, "
                        "and suitable as one mutually exclusive response category."
                    ),
                )
            )
        if not suggestions:
            raise ValueError(
                "This survey has no free-text questions to propose themes for"
            )
        return Survey(suggestions)

    def clipboard_data(self) -> str:
        """Return the clipboard data for the survey."""
        text = []
        for question in self.questions:
            text.append(question.human_readable())
        return "\n\n".join(text)

    def update_questions(self, patches):
        """Return a revised survey from a mapping of question names to field patches."""
        from .questionnaire_review import update_questions

        return update_questions(self, patches)

    def review_questionnaire(self, *, proposals=None, model=None):
        """Audit item wording and measurement changes using a reviewer or supplied proposals."""
        from .questionnaire_review import review_questionnaire

        return review_questionnaire(self, proposals=proposals, model=model)

    def apply_review(self, review, accepted):
        """Return a revised copy containing the named accepted edits."""
        from .questionnaire_review import apply_review

        return apply_review(self, review, accepted)

    def create_review_survey(
        self,
        *,
        screenshot_paths=None,
        output_dir=None,
        scenario=None,
        reviewer_question_text=(
            "What is your name? (Your name will be attached to your review comments.)"
        ),
        reviewer_question_name="reviewer_name",
        approval_options=("Looks good", "Has an issue"),
        review_question_text=None,
        feedback_question_text=None,
        question_name_prefix="review",
        screenshot_key_prefix="review_screenshot",
    ):
        """Create a visual survey for reviewing each question in this survey.

        By default, question cards are captured with Playwright. Existing PNGs can
        instead be supplied with ``screenshot_paths``. Returns a ``(Survey,
        Scenario)`` tuple; pass the scenario when running or humanizing the review.

        Examples:
            >>> from edsl import Survey
            >>> source = Survey.example()
            >>> review, scenario = source.create_review_survey()  # doctest: +SKIP
        """
        from .survey_review import create_review_survey

        return create_review_survey(
            self,
            screenshot_paths=screenshot_paths,
            output_dir=output_dir,
            scenario=scenario,
            reviewer_question_text=reviewer_question_text,
            reviewer_question_name=reviewer_question_name,
            approval_options=approval_options,
            review_question_text=review_question_text,
            feedback_question_text=feedback_question_text,
            question_name_prefix=question_name_prefix,
            screenshot_key_prefix=screenshot_key_prefix,
        )

    #: Default upper bound on loop iterations when ``loop_over`` is called
    #: without an explicit ``max_items``. See :meth:`loop_over`.
    DEFAULT_LOOP_MAX_ITEMS = 10

    # Marker embedded in every question name that ``loop_over`` materializes, so
    # downstream consumers (e.g. the Coop survey renderer) can *detect* and
    # *parse* loop-expanded questions without heuristics. The name format is
    # ``<base>__loop<i>__<source>`` where ``base`` is the template's
    # question_name, ``i`` is the 0-based iteration index, and ``source`` is the
    # list question being looped over (e.g. ``head__loop0__departments``). The
    # ``__loop<digits>__`` infix is unambiguous even when ``base`` or ``source``
    # themselves contain underscores.
    LOOP_NAME_MARKER = "__loop"
    _LOOP_NAME_RE = re.compile(r"^(?P<base>.+?)__loop(?P<index>\d+)__(?P<source>.+)$")

    @staticmethod
    def loop_question_name(base: str, source: str, index: int) -> str:
        """Build the materialized question name for a ``loop_over`` template copy.

        This is the single source of truth for the loop naming scheme (see
        :attr:`LOOP_NAME_MARKER`); ``loop_over`` and any consumer reconstructing
        names must go through here.

        >>> Survey.loop_question_name("head", "departments", 0)
        'head__loop0__departments'
        """
        return f"{base}{Survey.LOOP_NAME_MARKER}{index}__{source}"

    @classmethod
    def parse_loop_question_name(cls, name: str) -> Optional[dict]:
        """Parse a loop-expanded question name into its parts, or ``None``.

        Inverse of :meth:`loop_question_name`. Returns
        ``{"base", "source", "index"}`` for a loop-materialized name, or
        ``None`` for an ordinary question. Consumers (e.g. a survey renderer)
        can use this to group the ``max_items`` copies of each template back
        into a single loop block, keyed by ``source``.

        >>> Survey.parse_loop_question_name("head__loop2__departments")
        {'base': 'head', 'source': 'departments', 'index': 2}
        >>> Survey.parse_loop_question_name("risk_tolerance") is None
        True
        >>> Survey.parse_loop_question_name("used_recently__loop1__products")
        {'base': 'used_recently', 'source': 'products', 'index': 1}
        """
        m = cls._LOOP_NAME_RE.match(name)
        if not m:
            return None
        return {
            "base": m.group("base"),
            "source": m.group("source"),
            "index": int(m.group("index")),
        }

    def loop_question_groups(self) -> dict:
        """Group this survey's loop-expanded questions by their source list.

        Returns ``{source: {"item_count", "bases", "iterations"}}`` where
        ``iterations[i]`` is the ordered list of question names for iteration
        ``i``. Empty if the survey has no ``loop_over`` questions. This is a
        convenience for consumers that render loop blocks; it relies solely on
        the public naming scheme (:meth:`parse_loop_question_name`).
        """
        groups: dict = {}
        for name in self.question_names:
            parsed = self.parse_loop_question_name(name)
            if parsed is None:
                continue
            g = groups.setdefault(parsed["source"], {"bases": [], "iterations": {}})
            if parsed["base"] not in g["bases"]:
                g["bases"].append(parsed["base"])
            g["iterations"].setdefault(parsed["index"], []).append(name)
        # Normalize: sort iterations by index, add item_count.
        for source, g in groups.items():
            iterations = [g["iterations"][i] for i in sorted(g["iterations"])]
            g["iterations"] = iterations
            g["item_count"] = len(iterations)
        return groups

    def loop_over(
        self,
        question: Union[str, "QuestionType"],
        ask: Union["QuestionType", List["QuestionType"]],
        item: str = "item",
        max_items: Optional[int] = None,
    ) -> "Survey":
        """Loop a block of follow-up questions once per item of a list answer.

        Unlike ``Question.loop()`` (which expands a *known* ScenarioList by
        substituting concrete values), this handles a loop set that is only
        known at run time: the answer to ``question``. It does so by **statically
        expanding**, at build time, into ``max_items`` copies of each ``ask``
        question, wired together with ordinary piping and skip/jump rules:

        - each copy's ``{{ <item> }}`` reference is rewritten to
          ``{{ <question>.answer[i] }}`` so the i-th item's value is *piped* in
          at render time (no runtime injection required);
        - each copy carries an overflow guard ``skip_when`` so that iterations
          beyond the actual answer length are skipped (make no model call);
        - per-iteration ``skip_when`` / ``jump_when`` rules attached to the
          ``ask`` questions become native survey skip/jump rules on the copies.

        The result is a *plain* survey with more questions — no dynamic runtime
        machinery — so it runs identically on the local, remote, and distributed
        runners. Injected question names match ``<base>__loop<i>__<question>``
        (e.g. ``head__loop0__depts``) — see :meth:`loop_question_name` /
        :meth:`parse_loop_question_name` — so result columns are stable and the
        loop structure is detectable by downstream consumers.

        The ``ask`` questions must NOT already be members of the survey. Each
        should reference the current item via ``{{ <item> }}`` (default
        ``{{ item }}``) and may also use ``{{ loop_index }}`` (rewritten to the
        integer index).

        Args:
            question: The question (or its ``question_name``) whose answer is the
                loop set. Its answer should be a list (e.g. ``QuestionList``).
            ask: A follow-up question, or list of them, asked once per item.
            item: Template key the current item is exposed under. Defaults to
                ``"item"`` (so templates use ``{{ item }}``).
            max_items: Upper bound on iterations to materialize. Because
                expansion happens at build time, the number of items must be
                bounded; iterations past the actual answer length are skipped.
                Defaults to :attr:`DEFAULT_LOOP_MAX_ITEMS`.

        Per-iteration conditional logic is attached to an ``ask`` question (not
        here), via ``question.skip_when(expression)`` and
        ``question.jump_when(expression, to=...)``. See those methods for details.

        Returns:
            self (for chaining).

        Examples:
            >>> from edsl import QuestionList, QuestionFreeText, Survey
            >>> q1 = QuestionList(question_name="depts", question_text="List your departments.")
            >>> follow = QuestionFreeText(question_name="head", question_text="Who heads {{ item }}?")
            >>> s = Survey([q1]).loop_over("depts", ask=follow, max_items=3)
            >>> s.question_names
            ['depts', 'head__loop0__depts', 'head__loop1__depts', 'head__loop2__depts']
            >>> s.question_names_to_questions()['head__loop1__depts'].question_text
            'Who heads {{ depts.answer[1] }}?'
        """
        source_name = question if isinstance(question, str) else question.question_name
        if not isinstance(ask, list):
            ask = list(ask) if isinstance(ask, (list, tuple)) else [ask]
        else:
            ask = list(ask)

        if source_name not in self.question_names:
            raise SurveyCreationError(
                f"loop_over source '{source_name}' is not a question in the "
                f"survey. Add it before calling loop_over. Existing questions: "
                f"{self.question_names}."
            )
        if max_items is None:
            max_items = self.DEFAULT_LOOP_MAX_ITEMS
        if not isinstance(max_items, int) or max_items < 1:
            raise SurveyCreationError(
                f"loop_over max_items must be a positive integer, got {max_items!r}."
            )

        self._expand_loop_over_static(source_name, ask, item, max_items)
        return self

    def _rewrite_loop_template_str(
        self,
        text: str,
        i: int,
        source_name: str,
        item_key: str,
        base_name_map: dict,
    ) -> str:
        """Rewrite a loop template string for iteration ``i``.

        Inside each ``{{ ... }}`` the leading identifier is rewritten:
        ``{{ item }}`` -> ``{{ source.answer[i] }}``; ``{{ loop_index }}`` ->
        ``{{ i }}``; a block-local base name -> its per-iteration mangled name;
        outer references (and everything else) are left untouched. Text outside
        ``{{ ... }}`` (operators, literals) is preserved verbatim.
        """
        import re

        def repl(match: "re.Match") -> str:
            inner = match.group(1).strip()
            lead = re.match(r"(scenario\.)?([A-Za-z_][A-Za-z0-9_]*)(.*)$", inner, re.S)
            if not lead:
                return match.group(0)
            ident, rest = lead.group(2), lead.group(3)
            if ident == item_key:
                return "{{ " + f"{source_name}.answer[{i}]" + rest + " }}"
            if ident == "loop_index":
                return "{{ " + str(i) + " }}"
            if ident in base_name_map:
                return "{{ " + base_name_map[ident] + rest + " }}"
            # Outer answer or anything else: leave as-is.
            return match.group(0)

        return re.sub(r"\{\{(.+?)\}\}", repl, text, flags=re.S)

    def _expand_loop_over_static(
        self,
        source_name: str,
        templates: List["QuestionType"],
        item_key: str,
        max_items: int,
    ) -> None:
        """Materialize a dynamic loop block into plain questions + rules.

        Phase 1 creates and appends every per-iteration question. Phase 2 adds
        the skip/jump rules (deferred so jump targets in a *later* iteration —
        e.g. ``NEXT_ITEM`` -> the next iteration's first question — already
        exist). See :meth:`loop_over` for the rewrite semantics.
        """
        import copy
        from ..questions import QuestionBase

        block_bases = [t.question_name for t in templates]

        def name_map(i: int) -> dict:
            return {b: self.loop_question_name(b, source_name, i) for b in block_bases}

        # --- Phase 1: create all expanded questions -------------------------
        for i in range(max_items):
            base_name_map = name_map(i)
            for t in templates:
                new_name = base_name_map[t.question_name]
                q_dict = copy.deepcopy(t.to_dict())
                # Strip transient loop-rule keys (from_dict rejects unknown params);
                # the real rules are read off the template object in Phase 2.
                q_dict.pop("loop_skip_rule", None)
                q_dict.pop("loop_jump_rules", None)
                q_dict["question_name"] = new_name
                if isinstance(q_dict.get("question_text"), str):
                    q_dict["question_text"] = self._rewrite_loop_template_str(
                        q_dict["question_text"], i, source_name, item_key, base_name_map
                    )
                opts = q_dict.get("question_options")
                if isinstance(opts, list):
                    q_dict["question_options"] = [
                        (
                            self._rewrite_loop_template_str(
                                o, i, source_name, item_key, base_name_map
                            )
                            if isinstance(o, str)
                            else o
                        )
                        for o in opts
                    ]
                self.add_question(QuestionBase.from_dict(q_dict))

        # --- Phase 2: add skip/jump rules -----------------------------------
        for i in range(max_items):
            base_name_map = name_map(i)
            # Overflow guard: skip every question in iterations past the actual
            # answer length. The source answer renders as a Python list literal,
            # so "list[i:] == []" is true exactly when the list has <= i items.
            # (A "| length" filter would trip the rule's AST name validator,
            # which reads "length" as an unknown question; this form surfaces
            # only the source question as a referenced name.)
            overflow_guard = f"{{{{ {source_name}.answer }}}}[{i}:] == []"
            for t in templates:
                new_name = base_name_map[t.question_name]
                self.add_skip_rule(new_name, overflow_guard)
                own_skip = getattr(t, "_loop_skip_rule", None)
                if own_skip:
                    self.add_skip_rule(
                        new_name,
                        self._rewrite_loop_template_str(
                            own_skip, i, source_name, item_key, base_name_map
                        ),
                    )
            for t in templates:
                new_name = base_name_map[t.question_name]
                for expr, to in getattr(t, "_loop_jump_rules", None) or []:
                    if to in (QuestionBase.NEXT_ITEM, "next_item"):
                        if i + 1 < max_items:
                            target = self.loop_question_name(
                                block_bases[0], source_name, i + 1
                            )
                        else:
                            target = EndOfSurvey
                    elif to in base_name_map:
                        target = base_name_map[to]
                    else:
                        raise SurveyCreationError(
                            f"jump_when target '{to}' from '{t.question_name}' is "
                            f"not a question in the same loop block "
                            f"{block_bases} (or QuestionBase.NEXT_ITEM)."
                        )
                    self.add_rule(
                        new_name,
                        self._rewrite_loop_template_str(
                            expr, i, source_name, item_key, base_name_map
                        ),
                        target,
                    )

    def add_loop_merge(
        self,
        source: Union[str, "QuestionType"],
        templates: Union["QuestionType", List["QuestionType"]],
        item_key: str = "loop_item",
    ) -> "Survey":
        """Deprecated alias for :meth:`loop_over`.

        ``source`` -> ``question``, ``templates`` -> ``ask``, ``item_key`` ->
        ``item``. Note the old default item key was ``"loop_item"``; ``loop_over``
        defaults to ``"item"``.
        """
        import warnings

        warnings.warn(
            "add_loop_merge() is deprecated; use "
            "loop_over(question, ask=..., item=...).",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.loop_over(source, ask=templates, item=item_key)

    # @classmethod
    # def auto_survey(
    #     cls, overall_question: str, population: str, num_questions: int
    # ) -> Survey:
    #     """Create a survey with a single question that asks the user how they are doing."""
    #     from edsl import ext

    #     survey_info = ext.create_survey(
    #         overall_question=overall_question,
    #         population=population,
    #         num_questions=num_questions,
    #     )
    #     return survey_info["survey"]

    # def generate_description(self) -> str:
    #     """Generate a description of the survey."""
    #     from ..questions import QuestionFreeText

    #     question_texts = [q.question_text for q in self.questions]
    #     q = QuestionFreeText(
    #         question_text=f"What is a good one sentence description of this survey? The questions are: {question_texts}",
    #         question_name="description",
    #     )
    #     results = q.run(verbose=False)
    #     return results.select("answer.description").first()

    def question_names_valid(self) -> bool:
        """Check if the question names are valid."""
        return all(q.is_valid_question_name() for q in self.questions)

    def question_to_attributes(self) -> dict:
        """Return a dictionary of question attributes.

        >>> s = Survey.example()
        >>> s.question_to_attributes()
        {'q0': {'question_text': 'Do you like school?', 'question_type': 'multiple_choice', 'question_options': ['yes', 'no']}, 'q1': {'question_text': 'Why not?', 'question_type': 'multiple_choice', 'question_options': ['killer bees in cafeteria', 'other']}, 'q2': {'question_text': 'Why?', 'question_type': 'multiple_choice', 'question_options': ['**lack*** of killer bees in cafeteria', 'other']}}
        """
        return {
            q.question_name: {
                "question_text": q.question_text,
                "question_type": q.question_type,
                "question_options": (
                    None if not hasattr(q, "question_options") else q.question_options
                ),
                **(
                    {"question_items": q.question_items}
                    if hasattr(q, "question_items")
                    else {}
                ),
            }
            for q in self.questions
        }

    def draw(self) -> "Survey":
        """Return a new survey with a randomly selected permutation of the options.

        Scale-direction policies are applied by the Jobs runner, which can persist
        a per-interview assignment and expose it in Results.
        """
        if self._seed is None:  # only set once
            self._seed = hash(self)
            random.seed(self._seed)  # type: ignore

        # Always create new questions to avoid sharing state between interviews
        # This is necessary even when there's no randomization because:
        # 1. Piping might require each interview to have its own survey instance
        # 2. Different agents/scenarios need independent survey instances
        new_questions = []
        for question in self.questions:
            if question.question_name in self.questions_to_randomize:
                pin = self.options_to_pin.get(question.question_name, None)
                new_questions.append(question.draw(pin_options=pin))
            else:
                new_questions.append(question.duplicate())

        d = self.to_dict()
        d["questions"] = [q.to_dict() for q in new_questions]
        new_survey = Survey.from_dict(d, _internal_copy=True)

        # Preserve any non-serialized attributes from the new_questions
        for i, new_question in enumerate(new_questions):
            survey_question = new_survey.questions[i]
            stem_reads = getattr(new_question.question_text, "_stem_question_reads", None)
            if stem_reads is not None:
                from ..stem import CompiledStem

                copied_text = CompiledStem(str(survey_question.question_text))
                copied_text._stem_question_reads = stem_reads
                survey_question.question_text = copied_text
            if hasattr(new_question, "exception_to_throw"):
                survey_question.exception_to_throw = new_question.exception_to_throw
            if hasattr(new_question, "override_answer"):
                survey_question.override_answer = new_question.override_answer

        return new_survey

    def _process_raw_questions(self, questions: Optional[List["QuestionType"]]) -> list:
        """Process the raw questions passed to the survey."""
        from ..sharedstate.model import (
            SharedState,
            StateRead,
            StateWrite,
            validate_step_binding,
        )
        from ..sharedstate.exploration import verify_declared_checks
        from ..sharedstate.exceptions import SharedStateAuthoringError
        from ..questions import QuestionBase

        ordinary = []
        state_reads, state_writes, state_before_writes = {}, {}, {}
        pending_reads, pending_before_writes = [], []
        state_definitions = {}
        step_ids = set()
        preceding_question = None
        known_questions = set()

        def register_step(step):
            if not isinstance(step.definition, SharedState) or not all(
                isinstance(value, str) and value
                for value in (step.state_id, step.target, step.step_id)
            ):
                raise SharedStateAuthoringError(
                    "A state step requires a SharedState definition and nonempty state_id, target, and step_id"
                )
            if isinstance(step, StateWrite) and not isinstance(step.command, str):
                raise SharedStateAuthoringError(
                    f"{step.target!r}: expected a command name"
                )
            previous = state_definitions.setdefault(step.state_id, step.definition)
            # Steps usually share one definition object (authored once, or decoded
            # once per survey load); only distinct objects need comparing.
            if (
                previous is not step.definition
                and previous.to_dict() != step.definition.to_dict()
            ):
                raise SharedStateAuthoringError(
                    f"state_id {step.state_id!r} is used with conflicting definitions"
                )
            if step.step_id in step_ids:
                raise SharedStateAuthoringError(
                    f"duplicate shared-state step_id {step.step_id!r}"
                )
            step_ids.add(step.step_id)

        checked = set()

        def check_binding(step, anchor):
            validate_step_binding(step, anchor, known_questions)
            key = (step.state_id, step.target)
            if key not in checked:
                verify_declared_checks(
                    step.definition.machines[step.target],
                    f"Question {anchor!r}, machine {step.target!r}",
                )
                checked.add(key)

        for item in questions or []:
            if isinstance(item, StateRead):
                register_step(item)
                pending_reads.append(item)
                continue
            if isinstance(item, StateWrite):
                register_step(item)
                machine = item.definition.machines.get(item.target)
                command = machine.commands.get(item.command) if machine else None
                if command is not None and command.timing == "before_question":
                    pending_before_writes.append(item)
                    continue
                if preceding_question is None:
                    raise SharedStateAuthoringError(
                        f"{item.target}.{item.command}: a state write must follow a question"
                    )
                check_binding(item, preceding_question)
                state_writes.setdefault(preceding_question, []).append(item)
                continue
            ordinary.append(item)
            if isinstance(item, QuestionBase):
                stem_reads = getattr(item.question_text, "_stem_question_reads", ())
                unavailable_stem_reads = sorted(
                    name for name in stem_reads if name not in known_questions
                )
                if unavailable_stem_reads:
                    from ..stem import StemError

                    raise StemError(
                        f"Question {item.question_name!r} uses Stem answer references "
                        f"that are not available earlier in the survey: {unavailable_stem_reads}"
                    )
                preceding_question = item.question_name
                for step in (*pending_before_writes, *pending_reads):
                    check_binding(step, preceding_question)
                known_questions.add(preceding_question)
                if pending_before_writes:
                    state_before_writes.setdefault(preceding_question, []).extend(
                        pending_before_writes
                    )
                    pending_before_writes = []
                if pending_reads:
                    state_reads.setdefault(preceding_question, []).extend(pending_reads)
                    pending_reads = []
        if pending_reads or pending_before_writes:
            raise SharedStateAuthoringError(
                "a before-question state step must be followed by its question"
            )
        self._state_reads = state_reads
        self._state_writes = state_writes
        self._state_before_writes = state_before_writes
        handler = InstructionHandler(self)
        result = handler.separate_questions_and_instructions(ordinary)

        # Handle result safely for mypy
        if (
            hasattr(result, "true_questions")
            and hasattr(result, "instruction_names_to_instructions")
            and hasattr(result, "pseudo_indices")
        ):
            # It's the SeparatedComponents dataclass
            self._instruction_names_to_instructions = (
                result.instruction_names_to_instructions
            )  # type: ignore
            self._pseudo_indices = PseudoIndices(result.pseudo_indices)  # type: ignore
            return result.true_questions  # type: ignore
        else:
            # For older versions that return a tuple
            # This is a hacky way to get mypy to allow tuple unpacking of an Any type
            result_list = list(result)  # type: ignore
            if len(result_list) == 3:
                true_q = result_list[0]
                inst_dict = result_list[1]
                pseudo_idx = result_list[2]
                self._instruction_names_to_instructions = inst_dict
                self._pseudo_indices = PseudoIndices(pseudo_idx)
                return true_q
            else:
                raise TypeError(
                    f"Unexpected result type from separate_questions_and_instructions: {type(result)}"
                )

    @property
    def _relevant_instructions_dict(self) -> InstructionCollection:
        """Return a dictionary with keys as question names and values as instructions that are relevant to the question."""
        if self._cached_instruction_collection is None:
            self._cached_instruction_collection = InstructionCollection(
                self._instruction_names_to_instructions, self.questions
            )
        return self._cached_instruction_collection

    def _relevant_instructions(self, question: QuestionBase) -> dict:
        """Return instructions that are relevant to the question."""
        try:
            return self._relevant_instructions_dict[question]
        except KeyError:
            # Question is not a member of this survey (e.g. a dynamically
            # injected Loop & Merge follow-up question). Such questions carry
            # no survey-level instructions.
            return []

    def stress_test(self, **kwargs):
        """Check seeded, interleaved interviews using supplied participants and answers."""
        from edsl.sharedstate.stress import stress_test

        return stress_test(self, **kwargs)

    def explore(self, **kwargs):
        """Launch a local shared-state explorer. Return a server with .url and .close()."""
        from edsl.sharedstate.explorer_server import explore

        return explore(self, **kwargs)

    def show_flow(self, filename: Optional[str] = None, renderer: Optional[str] = None):
        """Show authored routing, groups, randomization policies, and state steps.

        This is a design diagram, not a sampled interview or live state snapshot.
        Rendering does not draw assignments or read/write a state backend.

        Args:
            filename: Optional path to save the output without opening a window.
            renderer: "mermaid" (default, text) or "pydot" (PNG, requires Graphviz).
        """
        from edsl.surveys.extras.survey_flow_visualization import (
            SurveyFlowVisualization,
        )

        return SurveyFlowVisualization(self).show_flow(
            filename=filename, renderer=renderer
        )

    def add_instruction(
        self, instruction: Union["Instruction", "ChangeInstruction"]
    ) -> Survey:
        """
        Add an instruction to the survey.

        :param instruction: The instruction to add to the survey.

        >>> from edsl import Instruction
        >>> i = Instruction(text="Pay attention to the following questions.", name="intro")
        >>> s = Survey().add_instruction(i)
        >>> s._instruction_names_to_instructions
        {'intro': Instruction(name="intro", text="Pay attention to the following questions.")}
        >>> s._pseudo_indices
        {'intro': -0.5}
        """
        return self._editor.add_instruction(instruction)

    # @classmethod
    # def random_survey(cls):
    #     return Simulator.random_survey()

    # def simulate(self) -> dict:
    #     """Simulate the survey and return the answers."""
    #     return Simulator(self).simulate()

    def _get_question_index(
        self, q: Union["QuestionBase", str, EndOfSurveyParent]
    ) -> Union[int, EndOfSurveyParent]:
        """Return the index of the question or EndOfSurvey object.

        :param q: The question or question name to get the index of.

        It can handle it if the user passes in the question name, the question object, or the EndOfSurvey object.

        >>> s = Survey.example()
        >>> s._get_question_index("q0")
        0

        This doesnt' work with questions that don't exist:

        # Example with a non-existent question name would raise SurveyError
        """
        if q is EndOfSurvey:
            return EndOfSurvey
        else:
            if isinstance(q, str):
                question_name = q
            elif isinstance(q, EndOfSurveyParent):
                return EndOfSurvey
            else:
                question_name = q.question_name
            if question_name not in self.question_name_to_index:
                raise SurveyError(
                    f"""Question name {question_name} not found in survey. The current question names are {self.question_name_to_index}."""
                )
            return self.question_name_to_index[question_name]

    def _get_question_by_name(self, question_name: str) -> QuestionBase:
        """Return the question object given the question name.

        :param question_name: The name of the question to get.

        >>> s = Survey.example()
        >>> s._get_question_by_name("q0")
        Question('multiple_choice', question_name = \"""q0\""", question_text = \"""Do you like school?\""", question_options = ['yes', 'no'])
        """
        if question_name not in self.question_name_to_index:
            raise SurveyError(f"Question name {question_name} not found in survey.")
        return self.questions[self.question_name_to_index[question_name]]

    def get(self, question_name: str) -> QuestionBase:
        """Return the question object given the question name."""
        return self._get_question_by_name(question_name)

    def question_names_to_questions(self) -> dict:
        """Return a dictionary mapping question names to question attributes."""
        if not hasattr(self, "_cached_qname_to_q"):
            self._cached_qname_to_q = {q.question_name: q for q in self.questions}
        return self._cached_qname_to_q

    @property
    def question_names(self) -> list[str]:
        """Return a list of question names in the survey.

        Example:

        >>> s = Survey.example()
        >>> s.question_names
        ['q0', 'q1', 'q2']
        """
        if not hasattr(self, "_cached_question_names"):
            self._cached_question_names = [q.question_name for q in self.questions]
        return self._cached_question_names

    @property
    def question_name_to_index(self) -> dict[str, int]:
        """Return a dictionary mapping question names to question indices.

        Example:

        >>> s = Survey.example()
        >>> s.question_name_to_index
        {'q0': 0, 'q1': 1, 'q2': 2}
        """
        if not hasattr(self, "_cached_qname_to_index"):
            self._cached_qname_to_index = {
                q.question_name: i for i, q in enumerate(self.questions)
            }
        return self._cached_qname_to_index

    def to_long_format(
        self, scenario_list: "ScenarioList"
    ) -> Tuple[List[QuestionBase], ScenarioList]:
        """Return a new survey with the questions in long format and the associated scenario list."""

        from ..questions.loop_processor import LongSurveyLoopProcessor

        lp = LongSurveyLoopProcessor(self, scenario_list)
        return lp.process_templates_for_all_questions()

    def to_dict(self, add_edsl_version: bool = True) -> dict[str, Any]:
        """Serialize the Survey object to a dictionary for storage or transmission.

        This method converts the entire survey structure, including questions, rules,
        memory plan, and question groups, into a dictionary that can be serialized to JSON.
        This is essential for saving surveys, sharing them, or transferring them between
        systems.

        The serialized dictionary contains the complete state of the survey, allowing it
        to be fully reconstructed using the from_dict() method.

        Args:
            add_edsl_version: If True (default), includes the EDSL version and class name
                in the dictionary, which can be useful for backward compatibility when
                deserializing.

        Returns:
            dict[str, Any]: A dictionary representation of the survey with the following keys:
                - 'questions': List of serialized questions and instructions
                - 'memory_plan': Serialized memory plan
                - 'rule_collection': Serialized rule collection
                - 'question_groups': Dictionary of question groups
                - 'questions_to_randomize': List of questions to randomize (if any)
                - 'edsl_version': EDSL version (if add_edsl_version=True)
                - 'edsl_class_name': Class name (if add_edsl_version=True)

        Examples:
            >>> s = Survey.example()
            >>> s.to_dict(add_edsl_version=False).keys()
            dict_keys(['questions', 'memory_plan', 'rule_collection', 'question_groups'])

            With version information:

            >>> d = s.to_dict(add_edsl_version=True)
            >>> 'edsl_version' in d and 'edsl_class_name' in d
            True
        """
        from edsl import __version__

        # Create the base dictionary with all survey components
        d = {
            "questions": [
                q.to_dict(add_edsl_version=add_edsl_version)
                for q in self._recombined_questions_and_instructions()
            ],
            "memory_plan": self.memory_plan.to_dict(add_edsl_version=add_edsl_version),
            "rule_collection": self.rule_collection.to_dict(
                add_edsl_version=add_edsl_version
            ),
            "question_groups": self.question_groups,
        }
        if self._state_reads or self._state_writes or self._state_before_writes:
            from ..sharedstate.model import step_to_dict

            d["state_steps"] = {
                "reads": {
                    anchor: [step_to_dict(step) for step in steps]
                    for anchor, steps in self._state_reads.items()
                },
                "before_writes": {
                    anchor: [step_to_dict(step) for step in steps]
                    for anchor, steps in self._state_before_writes.items()
                },
                "writes": {
                    anchor: [step_to_dict(step) for step in steps]
                    for anchor, steps in self._state_writes.items()
                },
            }
        if self.name is not None:
            d["name"] = self.name

        # Include randomization information if present
        if self.questions_to_randomize != []:
            d["questions_to_randomize"] = self.questions_to_randomize

        # Include pinned options if present
        if self.options_to_pin:
            d["options_to_pin"] = self.options_to_pin

        if self._scale_direction_randomization is not None:
            d["scale_direction_randomization"] = copy.deepcopy(
                self._scale_direction_randomization
            )
        if self._question_sampling is not None:
            d["question_sampling"] = copy.deepcopy(self._question_sampling)
        if self._question_order["blocks"]:
            d["question_order"] = copy.deepcopy(self._question_order)

        # Add version information if requested
        if add_edsl_version:
            d["edsl_version"] = __version__
            d["edsl_class_name"] = "Survey"

        return d

    def to_jsonl(self, filename=None, **kwargs):
        """Export the Survey as JSONL.

        >>> sv = Survey.example()
        >>> sv2 = Survey.from_jsonl(sv.to_jsonl())
        >>> sv == sv2
        True
        """
        from .survey_serializer import SurveySerializer

        return SurveySerializer(self).to_jsonl(filename=filename)

    def to_jsonl_rows(self, blob_writer=None):
        from .survey_serializer import SurveySerializer

        return SurveySerializer(self).to_jsonl_rows()

    @classmethod
    def from_jsonl(cls, source, **kwargs):
        """Create a Survey from a JSONL source (file path, string, or iterable)."""
        from .survey_serializer import SurveySerializer

        return SurveySerializer.from_jsonl(source)

    @classmethod
    @remove_edsl_version
    def from_dict(cls, data: dict, _internal_copy: bool = False) -> Survey:
        """Reconstruct a Survey object from its dictionary representation.

        This class method is the counterpart to to_dict() and allows you to recreate
        a Survey object from a serialized dictionary. This is useful for loading saved
        surveys, receiving surveys from other systems, or cloning surveys.

        The method handles deserialization of all survey components, including questions,
        instructions, memory plan, rules, and question groups.

        Args:
            data: A dictionary containing the serialized survey data, typically
                created by the to_dict() method.

        Returns:
            Survey: A fully reconstructed Survey object with all the original
                questions, rules, and configuration.

        Examples:
            Create a survey, serialize it, and deserialize it back:

            >>> d = Survey.example().to_dict()
            >>> s = Survey.from_dict(d)
            >>> s == Survey.example()
            True

            Works with instructions as well:

            >>> s = Survey.example(include_instructions=True)
            >>> d = s.to_dict()
            >>> news = Survey.from_dict(d)
            >>> news == s
            True
        """

        # Helper function to determine the correct class for each serialized component
        def get_class(pass_dict):
            from ..questions import QuestionBase

            if (class_name := pass_dict.get("edsl_class_name")) == "QuestionBase":
                return QuestionBase
            elif pass_dict.get("edsl_class_name") == "QuestionDict":
                from ..questions import QuestionDict

                return QuestionDict
            elif class_name == "Instruction":
                from ..instructions import Instruction

                return Instruction
            # Version-free .ep packages store changes as just the keep/drop lists.
            elif class_name == "ChangeInstruction" or pass_dict.keys() == {"keep", "drop"}:
                from ..instructions import ChangeInstruction

                return ChangeInstruction
            else:
                return QuestionBase

        # Deserialize each question and instruction
        questions = []
        question_dicts = data.get("questions", None)
        if question_dicts is None:
            raise SurveyError(
                f"No questions found in the survey dictionary. The keys are {data.keys()}"
            )
        for q_dict in data["questions"]:
            cls_type = get_class(q_dict)
            questions.append(cls_type.from_dict(q_dict))

        state_data = data.get("state_steps")
        if state_data is not None:
            from ..sharedstate.model import restore_survey_steps

            questions = restore_survey_steps(questions, state_data)

        # Deserialize the memory plan
        memory_plan = MemoryPlan.from_dict(data["memory_plan"])

        # Get the list of questions to randomize if present
        if "questions_to_randomize" in data:
            questions_to_randomize = data["questions_to_randomize"]
        else:
            questions_to_randomize = None

        # Get the pinned options if present
        options_to_pin = data.get("options_to_pin", None)
        scale_direction_randomization = data.get("scale_direction_randomization")
        question_sampling = data.get("question_sampling")
        question_order = data.get("question_order")

        if "name" in data:
            name = data["name"]
        else:
            name = None

        # Inject question_name_to_index into rule_collection dict if missing or empty
        # This provides backwards compatibility for older serialized formats
        rule_collection_data = data["rule_collection"]
        if not rule_collection_data.get("question_name_to_index"):
            rule_collection_data["question_name_to_index"] = {
                q.question_name: i
                for i, q in enumerate(questions)
                if hasattr(q, "question_name")
            }

        # Create and return the reconstructed survey
        rule_collection = RuleCollection.from_dict(rule_collection_data)

        survey = cls(
            questions=questions,
            memory_plan=memory_plan,
            rule_collection=rule_collection,
            question_groups=data["question_groups"],
            questions_to_randomize=questions_to_randomize,
            name=name,
            options_to_pin=options_to_pin,
            scale_direction_randomization=scale_direction_randomization,
            question_sampling=question_sampling,
            question_order=question_order,
            _internal_copy=_internal_copy,
        )

        return survey

    @classmethod
    def from_qsf(
        cls,
        source,
        encoding: str = "utf-8",
        *,
        strict: bool = False,
        allocation_scope: Optional[str] = None,
        graphics: Optional[dict] = None,
        library_blocks: Optional[dict] = None,
        choice_layouts: Optional[dict] = None,
        order_evidence=None,
        apply_order_evidence: bool = False,
        scale_totals: Optional[dict] = None,
        scale_total_evidence=None,
        apply_scale_total_evidence: bool = False,
        country_code_replacements: Optional[dict] = None,
        admission_displays: Optional[dict] = None,
        arm_formula_repairs: Optional[dict] = None,
        restored_screens: Optional[dict] = None,
        empty_branch_conditions: Optional[dict] = None,
        quota_exit_priority: Optional[list[str]] = None,
        completion_model: Optional[str] = None,
    ) -> Survey:
        """Import a Qualtrics instrument in survey-flow order.

        Accepts a path, HTTP(S) URL, FileStore or decoded QSF dictionary.
        Supply Heat Map images as a graphics mapping from GraphicID to FileStore.
        Map missing local IDs to (source QSF, block ID) with library_blocks.
        Use choice_layouts for author-confirmed orders missing from the QSF.
        To draft from a local order export, pass order_evidence and
        apply_order_evidence=True. Use import_qsf to inspect the evidence.
        Pass confirmed independent controls or a listed budget in scale_totals.
        Use scale_total_evidence and apply_scale_total_evidence=True for
        a reviewable draft when observed sums contradict the listed limits.
        Use country_code_replacements for confirmed corrections to unreachable exits.
        Use admission_displays to bind verified external question display flags.
        Pass confirmed corrections to broken feedback formulas in arm_formula_repairs.
        Use restored_screens for a confirmed archived radio item and its exit operator.
        Pass confirmed take_branch values in empty_branch_conditions from the draft.
        List simultaneous automatic exits in quota_exit_priority, highest first.
        Partial translations emit a QSFImportWarning with source locations.
        Set strict=True to raise on reported limitations. For the question
        crosswalk and the complete list of findings use edsl.interop.qsf.import_qsf.
        Set allocation_scope to opt into shared-state balanced one-of-N blocks.
        This requires stable agent.respondent_id traits and counts reservations
        on entry, not completed responses or confirmed browser exposure.
        """
        from ..interop.qsf import import_qsf

        return import_qsf(
            source,
            encoding=encoding,
            survey_class=cls,
            allocation_scope=allocation_scope,
            attach_random_rows=False,
            graphics=graphics,
            library_blocks=library_blocks,
            choice_layouts=choice_layouts,
            order_evidence=order_evidence,
            apply_order_evidence=apply_order_evidence,
            scale_totals=scale_totals,
            scale_total_evidence=scale_total_evidence,
            apply_scale_total_evidence=apply_scale_total_evidence,
            country_code_replacements=country_code_replacements,
            admission_displays=admission_displays,
            arm_formula_repairs=arm_formula_repairs,
            restored_screens=restored_screens,
            empty_branch_conditions=empty_branch_conditions,
            quota_exit_priority=quota_exit_priority,
            completion_model=completion_model,
        ).as_survey(strict=strict)

    @classmethod
    def _extract_question_groups(
        cls, qsf_blocks: List, edsl_questions: List
    ) -> Dict[str, Tuple[int, int]]:
        """Extract question groups from QSF blocks."""
        question_groups = {}

        # Map EDSL questions by their names for lookup
        question_name_to_index = {}
        for i, q in enumerate(edsl_questions):
            if hasattr(q, "question_name"):
                question_name_to_index[q.question_name] = i
            elif hasattr(q, "name"):
                question_name_to_index[q.name] = i

        for block in qsf_blocks:
            block_questions = []
            for element in block.elements:
                if element.kind == "question" and element.question_id:
                    # Find corresponding EDSL question
                    qsf_name = cls._sanitize_name(element.question_id)
                    if qsf_name in question_name_to_index:
                        block_questions.append(question_name_to_index[qsf_name])

            if block_questions:
                group_name = cls._sanitize_name(block.name or f"block_{block.id}")
                question_groups[group_name] = (
                    min(block_questions),
                    max(block_questions),
                )

        return question_groups

    # @classmethod
    # def _extract_randomized_questions(
    #     cls, qsf_flow, qsf_blocks: List, edsl_questions: List
    # ) -> List[str]:
    #     """Extract questions that should be randomized from QSF flow."""
    #     randomized_questions = []

    #     def process_flow_node(node):
    #         if hasattr(node, "type") and node.type == "randomizer":
    #             for child in getattr(node, "children", []):
    #                 if (
    #                     hasattr(child, "type")
    #                     and child.type == "block"
    #                     and hasattr(child, "block_id")
    #                 ):
    #                     # Find questions in this block
    #                     for block in qsf_blocks:
    #                         if block.id == child.block_id:
    #                             for element in block.elements:
    #                                 if (
    #                                     element.kind == "question"
    #                                     and element.question_id
    #                                 ):
    #                                     qsf_name = cls._sanitize_name(
    #                                         element.question_id
    #                                     )
    #                                     if qsf_name not in randomized_questions:
    #                                         randomized_questions.append(qsf_name)

    #         for child in getattr(node, "children", []):
    #             process_flow_node(child)

    #     process_flow_node(qsf_flow)
    #     return randomized_questions

    @classmethod
    def _sanitize_name(cls, name: str) -> str:
        """Convert a string to a valid Python variable name."""
        import re

        if not name:
            return "question"

        # Remove HTML tags and decode entities
        name = re.sub(r"<[^>]+>", "", name)
        name = name.replace("&nbsp;", " ").replace("&amp;", "&")

        # Replace invalid characters with underscores
        name = re.sub(r"[^a-zA-Z0-9_]", "_", name)

        # Ensure it starts with a letter or underscore
        if name and name[0].isdigit():
            name = f"q_{name}"

        # Remove consecutive underscores and strip
        name = re.sub(r"_+", "_", name).strip("_")

        # Ensure it's not empty and not too long
        name = name or "question"
        if len(name) > 50:
            name = name[:50]

        return name

    # @classmethod
    # def _is_yes_no(cls, options: List[str]) -> bool:
    #     """Check if options represent a yes/no question."""
    #     if len(options) != 2:
    #         return False

    #     options_lower = [opt.lower().strip() for opt in options]
    #     yes_variants = {"yes", "y", "true", "1", "agree", "si", "oui"}
    #     no_variants = {"no", "n", "false", "0", "disagree", "non", "non"}

    #     return any(opt in yes_variants for opt in options_lower) and any(
    #         opt in no_variants for opt in options_lower
    #     )

    @property
    def scenario_attributes(self) -> list[str]:
        """Return a list of attributes that admissible Scenarios should have.

        Here we have a survey with a question that uses a jinja2 style {{ }} template:

        >>> from edsl import QuestionFreeText
        >>> s = Survey().add_question(QuestionFreeText(question_text="{{ greeting }}. What is your name?", question_name="name"))
        >>> s.scenario_attributes
        ['greeting']

        >>> s = Survey().add_question(QuestionFreeText(question_text="{{ greeting }}. What is your {{ attribute }}?", question_name="name"))
        >>> s.scenario_attributes
        ['greeting', 'attribute']


        """
        temp = []
        for question in self.questions:
            question_text = question.question_text
            # extract the contents of all {{ }} in the question text using regex
            matches = re.findall(r"\{\{(.+?)\}\}", question_text)
            # remove whitespace
            matches = [match.strip() for match in matches]
            # add them to the temp list
            temp.extend(matches)
        return temp

    @property
    def parameters(self) -> set:
        """Return a set of parameters in the survey.

        >>> s = Survey.example()
        >>> s.parameters
        set()
        """
        return set.union(*[q.parameters for q in self.questions])

    @property
    def routing_scenario_fields(self) -> set[str]:
        """Scenario columns read directly by Jinja rules, including before the first prompt."""
        from jinja2 import nodes
        from ..utilities.jinja import make_environment

        fields = set()
        environment = None
        for rule in self.rule_collection.non_default_rules:
            if "scenario" not in rule.expression or "{{" not in rule.expression:
                continue
            if environment is None:
                environment = make_environment()
            tree = environment.parse(rule.expression)
            for ref in tree.find_all((nodes.Getattr, nodes.Getitem)):
                if isinstance(ref.node, nodes.Name) and ref.node.name == "scenario":
                    if isinstance(ref, nodes.Getattr):
                        fields.add(ref.attr)
                    elif isinstance(ref.arg, nodes.Const) and isinstance(ref.arg.value, str):
                        fields.add(ref.arg.value)
        return fields

    @property
    def parameters_by_question(self) -> dict[str, set]:
        """Return a dictionary of parameters by question in the survey.
        >>> from edsl import QuestionFreeText
        >>> q = QuestionFreeText(question_name = "example", question_text = "What is the capital of {{ country }}?")
        >>> s = Survey([q])
        >>> s.parameters_by_question
        {'example': {'country'}}
        """
        return {q.question_name: q.parameters for q in self.questions}

    def __add__(self, other: Survey) -> Survey:
        """Combine two surveys.

        :param other: The other survey to combine with this one.
        >>> s1 = Survey.example()
        >>> from edsl import QuestionFreeText
        >>> s2 = Survey([QuestionFreeText(question_text="What is your name?", question_name="yo")])
        >>> s3 = s1.clear_non_default_rules() + s2
        >>> len(s3.questions)
        4

        """
        if (
            len(self.rule_collection.non_default_rules) > 0
            or len(other.rule_collection.non_default_rules) > 0
        ):
            raise SurveyCreationError(
                "Cannot combine two surveys with non-default rules. Please use the 'clear_non_default_rules' method to remove non-default rules from the survey.",
            )

        scale_policies = [policy for policy in (self.scale_direction_randomization, other.scale_direction_randomization) if policy]
        scale_policy = None
        if scale_policies:
            scale_names = [name for policy in scale_policies for name in policy["questions"]]
            if len(set(scale_names)) != len(scale_names):
                raise SurveyCreationError("Cannot combine surveys with overlapping scale-direction targets.")
            if len({policy["method"] for policy in scale_policies}) != 1:
                raise SurveyCreationError("Cannot combine independent and shared scale-direction policies.")
            scale_policy = {**scale_policies[0], "questions": scale_names}
        sampling_policies = [policy for policy in (self.question_sampling, other.question_sampling) if policy]
        if len(sampling_policies) > 1:
            raise SurveyCreationError("Cannot combine surveys that both define question sampling.")
        combined = Survey(questions=self.questions + other.questions,
                          scale_direction_randomization=scale_policy,
                          options_to_pin={**self.options_to_pin, **other.options_to_pin},
                          question_sampling=sampling_policies[0] if sampling_policies else None)
        blocks = self.question_order["blocks"] + other.question_order["blocks"]
        if blocks:
            plan = {"version": 1, "blocks": blocks, "memory": {"mode": "preserve"}}
            orders = [
                policy
                for s in (self, other)
                for policy in s.question_order.get("block_order", [])
            ]
            names = [policy["name"] for policy in orders]
            for name in names:
                if names.count(name) > 1:
                    raise SurveyCreationError(
                        f"Both surveys have a block order named {name!r}; rename one "
                        "with randomize_block_order before combining."
                    )
            if orders:
                plan.update(version=2, block_order=orders)
            combined._validate_question_order(plan)
            combined._question_order = plan
        return combined

    def move_question(self, identifier: Union[str, int], new_index: int) -> Survey:
        """Move a question to a zero-based position, in place.

        Default routing follows the new order. A before-rule pointing to the
        immediate successor skips one question in the new order. Other jumps
        retain their destinations. Instructions stay at their positions.
        A move that breaks a dependency or splits a group raises before editing.

        >>> from edsl import Survey
        >>> s = Survey(Survey.example().questions)
        >>> s.question_names
        ['q0', 'q1', 'q2']
        >>> s.move_question("q0", 2).question_names
        ['q1', 'q2', 'q0']
        """
        return self._editor.move_question(identifier, new_index)

    def delete_question(self, identifier: Union[str, int]) -> Survey:
        """
        Delete a question from the survey.

        :param identifier: The name or index of the question to delete.
        :return: The updated Survey object.

        >>> from edsl import QuestionMultipleChoice, Survey
        >>> q1 = QuestionMultipleChoice(question_text="Q1", question_options=["A", "B"], question_name="q1")
        >>> q2 = QuestionMultipleChoice(question_text="Q2", question_options=["C", "D"], question_name="q2")
        >>> s = Survey().add_question(q1).add_question(q2)
        >>> _ = s.delete_question("q1")
        >>> len(s.questions)
        1
        >>> _ = s.delete_question(0)
        >>> len(s.questions)
        0
        """
        return self._editor.delete_question(identifier)

    @property
    def question_sampling(self) -> Optional[dict]:
        """Return the optional exact-count question-sampling policy."""
        return copy.deepcopy(self._question_sampling)

    def _validate_question_sampling(self, policy: dict) -> None:
        """Validate exact-count sampling over independent eligible questions."""
        from .exceptions import SurveyError

        expected_keys = {
            "version",
            "eligible_questions",
            "sample_size",
            "required_questions",
            "method",
        }
        if not isinstance(policy, dict) or set(policy) != expected_keys:
            raise SurveyError(
                "question_sampling must contain version, eligible_questions, "
                "sample_size, required_questions, and method."
            )
        if (
            isinstance(policy["version"], bool)
            or not isinstance(policy["version"], int)
            or policy["version"] != 1
        ):
            raise SurveyError("Unsupported question_sampling version; supported version is 1.")
        if policy["method"] != "uniform_without_replacement":
            raise SurveyError(
                "Question sampling method must be 'uniform_without_replacement'."
            )
        eligible = policy["eligible_questions"]
        required = policy["required_questions"]
        sample_size = policy["sample_size"]
        if not isinstance(eligible, list) or not eligible or not all(
            isinstance(name, str) for name in eligible
        ):
            raise SurveyError("eligible_questions must be a non-empty list of question names.")
        if len(set(eligible)) != len(eligible):
            raise SurveyError("eligible_questions cannot contain duplicate names.")
        if not isinstance(required, list) or not all(
            isinstance(name, str) for name in required
        ):
            raise SurveyError("required_questions must be a list of question names.")
        if len(set(required)) != len(required):
            raise SurveyError("required_questions cannot contain duplicate names.")
        if not set(required).issubset(eligible):
            raise SurveyError("Every required question must be in eligible_questions.")
        if isinstance(sample_size, bool) or not isinstance(sample_size, int):
            raise SurveyError("sample_size must be an integer, not a boolean.")
        if sample_size < max(1, len(required)) or sample_size > len(eligible):
            raise SurveyError(
                "sample_size must be at least one, at least the number of required "
                "questions, and no greater than the number of eligible questions."
            )

        names = set(self.question_names)
        missing = set(eligible) - names
        if missing:
            raise SurveyError(
                f"Question sampling names unknown questions: {sorted(missing)}."
            )
        positions = [self.question_names.index(name) for name in eligible]
        if positions != sorted(positions):
            raise SurveyError(
                "eligible_questions must follow the survey's declared question order."
            )

        eligible_set = set(eligible)
        required_set = set(required)
        names_by_index = {index: q.question_name for index, q in enumerate(self.questions)}
        index_by_name = {name: index for index, name in names_by_index.items()}
        for group_name, (start, end) in self.question_groups.items():
            grouped = set(self.question_names[start : end + 1])
            if (
                len(grouped) > 1
                and grouped.intersection(eligible_set)
                and not eligible_set.issubset(grouped)
            ):
                raise SurveyError(
                    f"The sampling pool crosses the boundary of display group {group_name!r}."
                )

        from .dag.execution import content_dependencies

        for child_index, parents in content_dependencies(self).items():
            child = names_by_index.get(child_index)
            for parent_index in parents:
                parent = names_by_index.get(parent_index)
                if (
                    child in eligible_set
                    and parent in index_by_name
                    and index_by_name[parent] > child_index
                ):
                    raise SurveyError(
                        f"Question sampling prerequisite {parent!r} appears after "
                        f"dependent question {child!r}."
                    )
                if parent in eligible_set and parent not in required_set:
                    raise SurveyError(
                        f"Question sampling cannot guarantee prerequisite {parent!r} "
                        f"for dependent question {child!r}; mark it required or remove "
                        "the dependency."
                    )

    def sample_questions(
        self,
        eligible_questions: list[str],
        sample_size: int,
        required_questions: Optional[list[str]] = None,
    ) -> Survey:
        """Sample exactly ``sample_size`` eligible questions per assignment.

        Required questions are always included and count toward ``sample_size``.
        Questions outside the eligible set remain fixed and are always presented.
        """
        policy = {
            "version": 1,
            "eligible_questions": list(eligible_questions),
            "sample_size": sample_size,
            "required_questions": list(required_questions or []),
            "method": "uniform_without_replacement",
        }
        self._validate_question_sampling(policy)
        self._validate_block_order_sampling(self.question_order, policy)
        self._question_sampling = policy
        return self

    def _inherit_question_sampling(self, new_survey: Survey) -> None:
        """Preserve the policy only when a derived survey retains its full pool."""
        if self._question_sampling is None:
            return
        old_eligible = set(self._question_sampling["eligible_questions"])
        selected = set(new_survey.question_names)
        overlap = old_eligible.intersection(selected)
        if overlap and overlap != old_eligible:
            from .exceptions import SurveyError

            raise SurveyError(
                "A derived survey cannot contain only part of the question-sampling "
                "pool; retain the full pool or remove it entirely."
            )
        if overlap:
            new_survey._validate_question_sampling(self._question_sampling)
            new_survey._question_sampling = copy.deepcopy(self._question_sampling)

    @property
    def question_order(self) -> dict:
        """Return the versioned random question-order plan."""
        return copy.deepcopy(self._question_order)

    def _validate_question_order(self, plan: dict) -> None:
        """Validate within-block shuffling and optional whole-block ordering."""
        from .exceptions import SurveyError
        from .block_order import (
            validate_block_order,
            validate_order_dependencies,
            validate_order_rules,
        )
        from .dag.execution import execution_dependencies

        version = plan.get("version") if isinstance(plan, dict) else None
        if version not in (1, 2):
            raise SurveyError("Unsupported question_order version (expected 1 or 2).")
        keys = {"version", "blocks", "memory"}
        if version == 2:
            keys.add("block_order")
        if set(plan) != keys:
            raise SurveyError(
                f"question_order version {version} requires {sorted(keys)}."
            )
        if plan["memory"] != {"mode": "preserve"}:
            raise SurveyError(
                "Question-order randomization currently supports "
                "memory.mode='preserve' only."
            )
        if not isinstance(plan["blocks"], list):
            raise SurveyError("question_order.blocks must be a list.")

        sequence = self._recombined_questions_and_instructions()
        sequence_names = [getattr(item, "question_name", None) for item in sequence]
        # Large loops have a block and often a page per row. Index them once
        # per validation, while keeping instruction slots in sequence positions.
        position = {name: i for i, name in enumerate(sequence_names) if name is not None}
        question_names = self.question_names
        groups = {}
        groups_by_question = {}
        for group_name, (start, end) in self.question_groups.items():
            groups[group_name] = set(question_names[start : end + 1])
            for question in groups[group_name]:
                groups_by_question.setdefault(question, []).append(group_name)
        blocks_seen: set[str] = set()
        within_page = {}
        page_slot_blocks = []
        independent_slots = {}
        for block in plan["blocks"]:
            if not isinstance(block, dict) or set(block) not in (
                {"name", "questions", "method"},
                {"name", "questions", "method", "fixed_page_slots"},
                {"name", "questions", "method", "fixed_page_slots", "follow_order_of"},
            ):
                raise SurveyError(
                    "Each question-order block needs name, questions, and method."
                )
            name, members = block["name"], block["questions"]
            if not isinstance(name, str) or not name.strip() or name in blocks_seen:
                raise SurveyError(
                    "Question-order block names must be unique, non-empty strings."
                )
            blocks_seen.add(name)
            if block["method"] != "permute" and not (
                version == 2 and block["method"] == "fixed"
            ):
                raise SurveyError("Invalid question-order block method.")
            if (
                not isinstance(members, list)
                or len(members) < (2 if block["method"] == "permute" else 1)
                or not all(isinstance(q, str) for q in members)
            ):
                raise SurveyError(
                    "Each block needs named questions (at least two for within-block shuffling)."
                )
            if len(set(members)) != len(members):
                raise SurveyError(f"Question-order block {name!r} repeats a question name.")
            missing = {q for q in members if q not in position}
            if missing:
                raise SurveyError(
                    f"Question-order block {name!r} names unknown questions: "
                    f"{sorted(missing)}."
                )
            positions = [position[q] for q in members]
            if "fixed_page_slots" in block:
                if (
                    block["fixed_page_slots"] is not True
                    or block["method"] != "permute"
                ):
                    raise SurveyError("fixed_page_slots requires a permuted block.")
                if "follow_order_of" in block:
                    source = block["follow_order_of"]
                    if not isinstance(source, str) or independent_slots.get(source) != len(members):
                        raise SurveyError(
                            "follow_order_of requires an earlier independent page-slot shuffle of equal size."
                        )
                else:
                    independent_slots[name] = len(members)
                page_slot_blocks.append((block, positions))
                continue
            if positions != list(range(min(positions), max(positions) + 1)):
                raise SurveyError(
                    f"Question-order block {name!r} must be contiguous in the declared survey."
                )
            declared = [
                q
                for q in sequence_names[min(positions) : max(positions) + 1]
                if q is not None
            ]
            if declared != members:
                raise SurveyError(
                    f"Question-order block {name!r} members must follow "
                    "declared survey order."
                )

            member_set = set(members)
            touched = dict.fromkeys(
                group for q in members for group in groups_by_question.get(q, ())
            )
            for group_name in touched:
                grouped = groups[group_name]
                if block["method"] == "fixed" and grouped <= member_set:
                    continue
                if member_set < grouped:
                    within_page.setdefault(name, set()).add(group_name)
                    continue
                if len(grouped) > 1 and grouped != member_set:
                    raise SurveyError(
                        f"Question-order block {name!r} intersects display group "
                        f"{group_name!r}; the group must contain exactly the block members."
                    )

        self._validate_block_nesting(plan)
        if version == 2:
            validate_block_order(plan, sequence_names)
            for policy in plan["block_order"]:
                # Moving adjacent blocks inside a single page keeps its boundary
                # intact. A block crossing that boundary would split the page.
                pages = [within_page.get(name, set()) for name in policy["blocks"]]
                if any(page != pages[0] for page in pages[1:]):
                    raise SurveyError(
                        f"Moving blocks in {policy['name']!r} would split display groups."
                    )
        self._validate_block_order_sampling(plan, self.question_sampling)

        if plan["blocks"]:
            if page_slot_blocks:
                dependencies = execution_dependencies(self, written_order=False)
            for block, positions in page_slot_blocks:
                self._validate_fixed_page_slots(
                    plan, block, sequence_names, positions, dependencies
                )
            validate_order_rules(
                plan, sequence_names, self.rule_collection, self.question_names
            )
            required = execution_dependencies(self, written_order=False, include_skip_rules=False)
            validate_order_dependencies(plan, sequence_names, required)

    def add_block_exit_rule(
        self,
        block: str,
        expression: str,
        next_question: Union["QuestionBase", str, int, EndOfSurveyParent],
    ) -> Survey:
        """Branch after every question in a named question-order block has been answered.

        Declare the block with `randomize_question_order` first. Expressions can
        read any of its named answers, regardless of presentation order. Rules
        use the same destinations as `add_rule`. A stop rule on a question in the
        block comes first; among exit rules, the most recently added match wins.

        >>> from edsl import QuestionFreeText
        >>> s = Survey([QuestionFreeText(question_name=n, question_text=n) for n in ["q0", "q1", "q2"]])
        >>> _ = s.randomize_question_order("first_two", ["q0", "q1"])
        >>> s.add_block_exit_rule("first_two", "{{ q0.answer }} == 'yes'", EndOfSurvey) is s
        True
        """

        for entry in self._question_order["blocks"]:
            if entry["name"] == block:
                # The runner evaluates an after-rule on the last declared slot at block exit.
                return RuleManager(self).add_rule(
                    entry["questions"][-1], expression, next_question, block_exit=True
                )
        raise SurveyError(
            f"Unknown question-order block {block!r}. Declare it with randomize_question_order first."
        )

    def randomize_question_order(
        self, block: str, questions: list[str], *, fixed_page_slots: bool = False,
        follow_order_of: Optional[str] = None,
    ) -> Survey:
        """Shuffle the named questions per interview.

        With fixed_page_slots, permute only their authored slots. Intervening
        questions stay put and each slot retains its original display group.
        Use follow_order_of to repeat an earlier page-slot shuffle by position.
        """
        if follow_order_of is not None and (not fixed_page_slots or not isinstance(follow_order_of, str)):
            from .exceptions import SurveyError
            raise SurveyError("follow_order_of needs a named source and fixed_page_slots=True.")
        order = (block, questions, fixed_page_slots)
        self._add_question_orders([order if follow_order_of is None else (*order, follow_order_of)])
        return self

    def _add_question_orders(self, orders):
        """Validate all new within-block shuffles before installing any of them."""
        from .exceptions import SurveyError

        candidate = self.question_order
        by_name = {b["name"]: b for b in candidate["blocks"]}
        for name, questions, fixed_slots, *leader in orders:
            if not isinstance(name, str):
                raise SurveyError("Question-order block names must be strings.")
            existing = by_name.get(name)
            if existing is None:
                existing = {"name": name, "questions": list(questions), "method": "permute"}
                candidate["blocks"].append(existing)
                by_name[name] = existing
            elif existing["method"] == "fixed" and existing["questions"] == list(questions):
                existing["method"] = "permute"
            else:
                raise SurveyError(f"Question-order block {name!r} already exists.")
            if fixed_slots:
                existing["fixed_page_slots"] = True
                if leader:
                    existing["follow_order_of"], = leader
        self._validate_question_order(candidate)
        self._question_order = candidate

    def _validate_fixed_page_slots(
        self, plan, block, sequence, positions, dependencies
    ):
        from .block_order import skips_only_itself
        from .exceptions import SurveyError

        if (
            positions != sorted(positions)
            or None in sequence[positions[0] : positions[-1] + 1]
        ):
            raise SurveyError(
                "Page slots must follow survey order without intervening instructions."
            )
        members = set(block["questions"])
        region = set(sequence[positions[0] : positions[-1] + 1])
        names = self.question_names
        pages = [
            set(names[start : end + 1])
            for start, end in self.question_groups.values()
            if members.intersection(names[start : end + 1])
        ]
        if any(sum(q in page for page in pages) != 1 for q in members):
            raise SurveyError(
                "Each shuffled page slot must belong to exactly one group."
            )
        moves_as_unit = any(
            block["name"] in policy["blocks"] for policy in plan.get("block_order", [])
        )
        if moves_as_unit and any(page - members for page in pages):
            raise SurveyError("Moving a page-slot block would split a display group.")
        for other in plan["blocks"]:
            if other is block:
                continue
            # The inner draw is arranged first. A fixed enclosing block then
            # carries the entire slot region, including its stationary prompts.
            if other["method"] == "fixed" and region <= set(other["questions"]):
                continue
            spots = [sequence.index(q) for q in other["questions"]]
            if spots and min(spots) <= positions[-1] and max(spots) >= positions[0]:
                raise SurveyError(
                    "A page-slot shuffle requires an independent order region."
                )
        # A fixed prompt between slots can appear before or after any pool
        # member. Even a prerequisite just outside the pool can share its page.
        affected = region.union(*pages)
        for child, parents in dependencies.items():
            for parent in parents:
                if (child in members and parent in affected) or (
                    parent in members and child in affected
                ):
                    raise SurveyError(
                        f"Page-slot shuffle can invalidate the dependency {parent!r} -> {child!r}."
                    )
        for rule in self.rule_collection.non_default_rules:
            if skips_only_itself(rule):
                continue
            # A stationary page between shuffled slots can stop on its
            # own answer (e.g. an incomplete shared-state reservation).
            # Its position and inputs are invariant under this permutation.
            if (
                not rule.before_rule and rule.next_q is EndOfSurvey
                and names[rule.current_q] not in members
                and not any(names[rule.current_q] in page for page in pages)
                and set(rule.named_questions_by_index) == {rule.current_q}
            ):
                continue
            target = (
                names[rule.next_q]
                if isinstance(rule.next_q, int) and 0 <= rule.next_q < len(names)
                else None
            )
            if names[rule.current_q] in affected or target in affected:
                raise SurveyError(
                    "A jump or stop at a shuffled page needs a fixed route."
                )

    def question_page_indices(self, order=None):
        """Declared page-slot index for each question served in this order."""
        indices = dict(self.question_name_to_index)
        if order is not None:
            for block in self._question_order["blocks"]:
                if block.get("fixed_page_slots"):
                    members = set(block["questions"])
                    shown = [q for q in order if q in members]
                    slots = sorted(indices[q] for q in shown)
                    indices.update(zip(shown, slots))
        return indices

    @staticmethod
    def _validate_block_nesting(plan: dict) -> None:
        """Blocks may sit inside one another, but not partly overlap.

        A block holding another block can't also shuffle its own questions.
        """
        from .exceptions import SurveyError

        order_of = {
            name: policy["name"]
            for policy in plan.get("block_order") or []
            for name in policy["blocks"]
        }
        blocks = plan["blocks"]
        by_question = {}
        members = [set(block["questions"]) for block in blocks]
        for index, names in enumerate(members):
            for question in names:
                by_question.setdefault(question, []).append(index)
        for index, first in enumerate(blocks):
            a = members[index]
            overlaps = {j for q in a for j in by_question[q] if j > index}
            for j in sorted(overlaps):
                second, b = blocks[j], members[j]
                if not (a <= b or b <= a):
                    raise SurveyError(
                        f"Blocks {first['name']!r} and {second['name']!r} partly "
                        "overlap. Blocks must be disjoint, or sit inside one block "
                        "of another order."
                    )
                outer, inner = (second, first) if a <= b else (first, second)
                if outer["method"] == "permute":
                    held = order_of.get(inner["name"])
                    what = f"order {held!r}" if held else f"block {inner['name']!r}"
                    raise SurveyError(
                        f"Block {outer['name']!r} contains {what}, so its questions "
                        "can't also be shuffled."
                    )

    def _within_block_order(self) -> dict:
        plan = self.question_order
        plan.pop("block_order", None)
        plan["version"] = 1
        plan["blocks"] = [b for b in plan["blocks"] if b["method"] == "permute"]
        return plan

    def _without_block_order(self, name: str) -> dict:
        """The plan with one block order removed, and its unshuffled blocks."""
        plan = self.question_order
        orders = [o for o in plan.get("block_order", []) if o["name"] != name]
        kept = {block for o in orders for block in o["blocks"]}
        plan["blocks"] = [
            b for b in plan["blocks"] if b["method"] == "permute" or b["name"] in kept
        ]
        if orders:
            plan["block_order"] = orders
        else:
            plan.pop("block_order", None)
            plan["version"] = 1
        return plan

    def clear_block_order(self, name: Optional[str] = None) -> Survey:
        """Restore authored block positions, preserving within-block shuffling.

        With a name, clear only that block order; otherwise clear every one.
        """
        from .exceptions import SurveyError

        if name is None:
            candidate = self._within_block_order()
        else:
            if name not in [o["name"] for o in self._question_order.get("block_order", [])]:
                raise SurveyError(f"The survey has no block order named {name!r}.")
            candidate = self._without_block_order(name)
        self._validate_question_order(candidate)
        self._question_order = candidate
        return self

    def draw_question_plan(
        self,
        sampling_seed: Optional[int] = None,
        order_seed: Optional[int] = None,
    ) -> dict:
        """Draw which questions one respondent is asked, and in what order.

        Applies question sampling first, then every block order and every
        shuffle inside a block. Model runs draw each respondent's plan with
        this, so a human survey drawing with it matches them.

        Two independent seeds: ``sampling_seed`` for the sample, and
        ``order_seed`` for the order. A seed that isn't given is drawn fresh
        and returned in the plan, so the same seeds always replay the same
        plan.

        Returns a dict with ``order`` (the questions asked, in the order
        shown), ``sampled``, ``unselected``, ``block_order`` (each block
        order's blocks as drawn), ``sampling_seed``,
        ``question_order_root_seed`` (the order seed, which replays the whole
        order) and ``question_order_seeds`` (each shuffled block's seed,
        derived from it). Pass ``order`` and ``unselected`` to
        ``next_question_with_instructions`` or ``next_group`` to navigate it.

        >>> from edsl import QuestionFreeText
        >>> s = Survey([QuestionFreeText(question_name=n, question_text=n) for n in ["q0", "q1", "q2"]])
        >>> _ = s.randomize_question_order("pair", ["q1", "q2"])
        >>> plan = s.draw_question_plan(order_seed=7)
        >>> plan["order"][0], sorted(plan["order"][1:])
        ('q0', ['q1', 'q2'])
        >>> s.draw_question_plan(order_seed=7) == plan
        True
        """
        from .question_plan import draw_question_plan

        return draw_question_plan(self, sampling_seed, order_seed)

    def randomize_block_order(
        self,
        name: str,
        blocks: dict[str, list[str]],
        *,
        allowed_orders: Optional[list[list[str]]] = None,
        sample_size: Optional[int] = None,
    ) -> Survey:
        """Move adjacent named blocks as units, once per agent/scenario/iteration.

        Name the order, then list its blocks and their members in questionnaire
        order. By default all permutations are equally likely. Supply
        allowed_orders to draw uniformly from a specific set of sequences.
        With sample_size, uniformly select that many complete blocks without
        replacement before shuffling them. Each named order has its own pool.
        Questions keep their within-block order unless the same block also uses
        randomize_question_order().

        A survey can have several orders: each call adds one, and calling again
        with a name already used replaces that order. An order's blocks must sit
        inside a single block of another order, or apart from it:

            survey.randomize_block_order("sections", {"a": [...], "b": [...]})
            survey.randomize_block_order("pages", {"p1": [...], "p2": [...]})  # inside "a"
        """
        candidate = self._without_block_order(name)
        self._append_block_order(candidate, name, blocks, allowed_orders, sample_size)
        self._validate_question_order(candidate)
        self._question_order = candidate
        return self

    @staticmethod
    def _append_block_order(candidate, name, blocks, allowed_orders, sample_size):
        from .exceptions import SurveyError

        if not isinstance(name, str) or not name.strip():
            raise SurveyError("Name the block order with a non-empty string.")
        if not isinstance(blocks, dict):
            raise SurveyError("blocks must map block names to lists of question names.")
        existing = {b["name"]: b for b in candidate["blocks"]}
        order_of = {
            block: o["name"]
            for o in candidate.get("block_order", [])
            for block in o["blocks"]
        }
        for block, members in blocks.items():
            if block in order_of:
                raise SurveyError(
                    f"Block {block!r} is already in order {order_of[block]!r}."
                )
            if block not in existing:
                candidate["blocks"].append(
                    {
                        "name": block,
                        "questions": copy.deepcopy(members),
                        "method": "fixed",
                    }
                )
            elif existing[block]["questions"] != members:
                raise SurveyError(
                    f"Block {block!r} is already defined with other questions."
                )
        candidate["version"] = 2
        candidate["block_order"] = [
            *candidate.get("block_order", []),
            {
                "name": name,
                "blocks": list(blocks),
                "allowed_orders": copy.deepcopy(allowed_orders),
                **({"sample_size": sample_size} if sample_size is not None else {}),
            },
        ]

    def _add_block_orders(self, orders):
        """Validate a set of new block orders together and install it atomically."""
        from .exceptions import SurveyError

        candidate = self.question_order
        names = {o["name"] for o in candidate.get("block_order", [])}
        for name, blocks, sample_size in orders:
            if name in names:
                raise SurveyError(f"Duplicate block order {name!r}.")
            names.add(name)
            self._append_block_order(candidate, name, blocks, None, sample_size)
        self._validate_question_order(candidate)
        self._question_order = candidate

    @staticmethod
    def _validate_block_order_sampling(plan, sampling):
        """A question sample may shrink a moving block, but must stay inside it."""
        from .exceptions import SurveyError

        from .block_order import sampled_block_orders

        # Matched slots require the same positional bank on both pages.
        # Skip rules can hide rows after ordering. Pre-order samples cannot.
        linked = {b["follow_order_of"] for b in plan["blocks"] if "follow_order_of" in b}
        if linked:
            paired = {q for b in plan["blocks"] if b["name"] in linked or "follow_order_of" in b
                      for q in b["questions"]}
            if sampling and sampling["sample_size"] < len(sampling["eligible_questions"]):
                optional = set(sampling["eligible_questions"]) - set(sampling["required_questions"])
                if paired.intersection(optional):
                    raise SurveyError("Question sampling cannot remove matched page slots.")
            sampled = {name for p in sampled_block_orders(plan) for name in p["blocks"]}
            if any(b["name"] in sampled and paired.intersection(b["questions"]) for b in plan["blocks"]):
                raise SurveyError("Block sampling cannot remove matched page slots.")

        if sampling:
            members = {b["name"]: b["questions"] for b in plan["blocks"]}
            eligible = set(sampling["eligible_questions"])
            if any(
                eligible.intersection(members[b])
                for p in sampled_block_orders(plan)
                for b in p["blocks"]
            ):
                raise SurveyError(
                    "A question cannot be sampled both individually and as a whole block."
                )

        if (
            not sampling
            or "block_order" not in plan
            or sampling["sample_size"] == len(sampling["eligible_questions"])
        ):
            return
        optional = set(sampling["eligible_questions"]) - set(
            sampling["required_questions"]
        )
        moving = {name for policy in plan["block_order"] for name in policy["blocks"]}
        for block in plan["blocks"]:
            # Sampling precedes ordering. A positive-size pool contained in
            # the block always leaves at least one member for the permutation.
            # Check every enclosing order, including nested permutations.
            if (
                block["name"] in moving
                and optional.intersection(block["questions"])
                and not eligible.issubset(block["questions"])
            ):
                raise SurveyError(
                    f"Question sampling crosses moving block {block['name']!r}."
                )

    def _inherit_question_order(self, new_survey: Survey) -> None:
        """Carry complete blocks into derived surveys and reject partial blocks."""
        from .exceptions import SurveyError

        selected = set(new_survey.question_names)
        blocks = []
        for block in self._question_order["blocks"]:
            members = set(block["questions"])
            overlap = selected.intersection(members)
            if overlap and overlap != members:
                raise SurveyError(
                    f"Subset contains only part of question-order block "
                    f"{block['name']!r}; retain all block questions or none."
                )
            if overlap:
                blocks.append(copy.deepcopy(block))
        if blocks:
            plan = copy.deepcopy(self._question_order)
            plan["blocks"] = blocks
            kept = {b["name"] for b in blocks}
            orders = []
            for policy in plan.get("block_order", []):
                retained = kept.intersection(policy["blocks"])
                if retained and retained != set(policy["blocks"]):
                    raise SurveyError(
                        f"Subset contains only part of block order {policy['name']!r}."
                    )
                if retained:
                    orders.append(policy)
            if orders:
                plan["block_order"] = orders
            else:
                plan.pop("block_order", None)
                plan["version"] = 1
            new_survey._validate_question_order(plan)
            new_survey._question_order = plan

    def add_question(
        self, question: QuestionBase, index: Optional[int] = None
    ) -> Survey:
        return self._editor.add_question(question, index)

    add_question.__doc__ = EditSurvey.add_question.__doc__

    def combine_multiple_choice_to_matrix(
        self,
        question_names: List[str],
        matrix_question_name: str,
        matrix_question_text: Optional[str] = None,
        use_question_text_as_items: bool = True,
        remove_original_questions: bool = True,
        index: Optional[int] = None,
        **kwargs,
    ) -> "Survey":
        """
        Combine multiple choice questions into a single matrix question.

        This is useful when importing surveys from platforms like Qualtrics or SurveyMonkey
        where matrix questions are sometimes broken down into separate multiple choice questions.

        Args:
            question_names: List of question names to combine into a matrix
            matrix_question_name: Name for the new matrix question
            matrix_question_text: Text for the new matrix question. If None, will attempt to
                                  infer from the common prefix of existing question texts.
            use_question_text_as_items: If True, uses question_text as matrix items.
                                       If False, uses question_name as matrix items.
                                       When matrix_question_text is None and this is True,
                                       the items will be auto-extracted from question texts.
            remove_original_questions: If True, removes the original questions after combining
            index: Position to insert the matrix question. If None, adds at the end.
            **kwargs: Additional arguments to pass to QuestionMatrix constructor

        Returns:
            Survey: A new Survey object with the matrix question

        Raises:
            ValueError: If questions don't exist, aren't multiple choice, or have incompatible options

        Examples:
            >>> from edsl import Survey, QuestionMultipleChoice

            # Example 1: Explicit matrix question text
            >>> q1 = QuestionMultipleChoice("satisfaction_work", "How satisfied are you with work?", ["Very satisfied", "Somewhat satisfied", "Not satisfied"])
            >>> q2 = QuestionMultipleChoice("satisfaction_pay", "How satisfied are you with pay?", ["Very satisfied", "Somewhat satisfied", "Not satisfied"])
            >>> survey = Survey().add_question(q1).add_question(q2)
            >>> new_survey = survey.combine_multiple_choice_to_matrix(
            ...     question_names=["satisfaction_work", "satisfaction_pay"],
            ...     matrix_question_name="satisfaction_matrix",
            ...     matrix_question_text="How satisfied are you with each aspect?"
            ... )

            # Example 2: Auto-inferred matrix question text
            >>> q1 = QuestionMultipleChoice("trust1", "Overall, how much would you trust: - A freelancer without AI", ["High", "Medium", "Low"])
            >>> q2 = QuestionMultipleChoice("trust2", "Overall, how much would you trust: - A freelancer with AI", ["High", "Medium", "Low"])
            >>> survey = Survey().add_question(q1).add_question(q2)
            >>> new_survey = survey.combine_multiple_choice_to_matrix(
            ...     question_names=["trust1", "trust2"],
            ...     matrix_question_name="trust_matrix"
            ...     # matrix_question_text will be inferred as "Overall, how much would you trust"
            ...     # matrix items will be ["A freelancer without AI", "A freelancer with AI"]
            ... )
        """
        from .matrix_combiner import combine_multiple_choice_to_matrix

        return combine_multiple_choice_to_matrix(
            survey=self,
            question_names=question_names,
            matrix_question_name=matrix_question_name,
            matrix_question_text=matrix_question_text,
            use_question_text_as_items=use_question_text_as_items,
            remove_original_questions=remove_original_questions,
            index=index,
            **kwargs,
        )

    def add_summation_question(
        self,
        question_name: str = "total_score",
        include: Optional[List[Union[str, "QuestionBase"]]] = None,
    ) -> "Survey":
        """Add a compute question that sums answers from prior numeric questions.

        This convenience method appends a `compute` question that renders the sum of
        answers from all previous questions of type `numerical` or `linear_scale`.
        Optionally, pass a subset to include. Prior answers are available automatically
        to the compute template; no extra memory wiring is required.

        Args:
            question_name: Name for the new compute question.
            include: Optional list of question names or question objects to include;
                if omitted, all prior `numerical` and `linear_scale` questions are used.

        Returns:
            Survey: The updated survey (supports chaining).

        Raises:
            SurveyCreationError: If any included question is not of an
                allowed type, or if none are available.

        Example:
            Adds a `total_score` question that sums prior numeric answers.
        """
        # Resolve included questions
        if include is None:
            included_questions: List["QuestionBase"] = [
                q
                for q in self.questions
                if getattr(q, "question_type", None) in ("numerical", "linear_scale")
            ]
        else:
            name_to_q = self.question_names_to_questions()
            included_questions = []
            for item in include:
                if isinstance(item, str):
                    if item not in name_to_q:
                        raise SurveyCreationError(
                            f"Question '{item}' not found in survey."
                        )
                    q_obj = name_to_q[item]
                else:
                    q_obj = item

                if getattr(q_obj, "question_type", None) not in (
                    "numerical",
                    "linear_scale",
                ):
                    raise SurveyCreationError(
                        f"Question '{q_obj.question_name}' must be of type 'numerical' or 'linear_scale'."
                    )
                included_questions.append(q_obj)

        # Must have at least one valid prior question
        if not included_questions:
            raise SurveyCreationError(
                "No prior 'numerical' or 'linear_scale' questions available to sum."
            )

        # Build the Jinja template to sum answers
        answers_expr = ", ".join(
            f"{q.question_name}.answer" for q in included_questions
        )
        question_text = (
            f"{{% set numbers = [{answers_expr}] %}}\n"  # list of answers
            "{{ numbers | sum }}"
        )

        # Create and add the compute question
        from ..questions import QuestionCompute

        compute_q = QuestionCompute(
            question_name=question_name, question_text=question_text
        )
        return self.add_question(compute_q)

    def add_weighted_linear_scale_sum(
        self,
        question_name: str = "weighted_score",
        include: Optional[List[Union[str, "QuestionBase"]]] = None,
    ) -> "Survey":
        """Add a compute question that sums weighted answers from linear_scale questions.

        This method creates a QuestionCompute that iterates through all linear_scale
        questions (or a specified subset), multiplying each answer by its weight
        (if provided) and summing the results. Questions without a weight are skipped.

        Args:
            question_name: Name for the new compute question.
            include: Optional list of question names or question objects to include;
                if omitted, all prior `linear_scale` questions with weights are used.

        Returns:
            Survey: The updated survey (supports chaining).

        Raises:
            SurveyCreationError: If any included question is not of type linear_scale,
                or if none with weights are available.

        Example:
            >>> from edsl import Survey
            >>> from edsl.questions import QuestionLinearScale
            >>> s = Survey()
            >>> s = s.add_question(QuestionLinearScale(
            ...     question_name="q1",
            ...     question_text="Quality?",
            ...     question_options=[1, 2, 3, 4, 5],
            ...     weight=2.0
            ... ))
            >>> s = s.add_question(QuestionLinearScale(
            ...     question_name="q2",
            ...     question_text="Speed?",
            ...     question_options=[1, 2, 3, 4, 5],
            ...     weight=1.5
            ... ))
            >>> s = s.add_weighted_linear_scale_sum()
        """
        # Resolve included questions
        if include is None:
            included_questions: List["QuestionBase"] = [
                q
                for q in self.questions
                if getattr(q, "question_type", None) == "linear_scale"
                and getattr(q, "_weight", None) is not None
            ]
        else:
            name_to_q = self.question_names_to_questions()
            included_questions = []
            for item in include:
                if isinstance(item, str):
                    if item not in name_to_q:
                        raise SurveyCreationError(
                            f"Question '{item}' not found in survey."
                        )
                    q_obj = name_to_q[item]
                else:
                    q_obj = item

                if getattr(q_obj, "question_type", None) != "linear_scale":
                    raise SurveyCreationError(
                        f"Question '{q_obj.question_name}' must be of type 'linear_scale'."
                    )
                if getattr(q_obj, "_weight", None) is None:
                    raise SurveyCreationError(
                        f"Question '{q_obj.question_name}' must have a weight."
                    )
                included_questions.append(q_obj)

        # Must have at least one valid prior question
        if not included_questions:
            raise SurveyCreationError(
                "No prior 'linear_scale' questions with weights available."
            )

        # Build the Jinja template to compute weighted sum
        # Create a list of weighted values and sum them
        weighted_values = []
        for q in included_questions:
            weight = getattr(q, "_weight")
            weighted_values.append(f"({q.question_name}.answer * {weight})")

        question_text = (
            f"{{% set weighted_values = [{', '.join(weighted_values)}] %}}\n"
            "{{ weighted_values | sum }}"
        )

        # Create and add the compute question
        from ..questions import QuestionCompute

        compute_q = QuestionCompute(
            question_name=question_name, question_text=question_text
        )
        return self.add_question(compute_q)

    @property
    def scale_direction_randomization(self) -> Optional[dict]:
        """Return a copy of the optional forward/reverse scale policy."""
        return copy.deepcopy(self._scale_direction_randomization)

    def _validate_scale_direction_randomization(self, policy: dict) -> None:
        from .exceptions import SurveyError

        expected_keys = {
            "version",
            "questions",
            "method",
            "assignment_unit",
            "balance",
        }
        if not isinstance(policy, dict) or set(policy) != expected_keys:
            raise SurveyError(
                "scale_direction_randomization must contain version, questions, "
                "method, assignment_unit, and balance."
            )
        if (
            isinstance(policy["version"], bool)
            or not isinstance(policy["version"], int)
            or policy["version"] != 1
        ):
            raise SurveyError(
                "Unsupported scale-direction policy version; supported version is 1."
            )
        if policy["method"] not in ("uniform_forward_reverse", "shared_forward_reverse"):
            raise SurveyError(
                "Scale-direction method must be 'uniform_forward_reverse' or 'shared_forward_reverse'."
            )
        if policy["assignment_unit"] != "agent_scenario_iteration":
            raise SurveyError(
                "Scale-direction assignment_unit must be 'agent_scenario_iteration'."
            )
        if policy["balance"] != "none":
            raise SurveyError("Scale-direction v1 does not provide balance guarantees.")
        names = policy["questions"]
        if not isinstance(names, list) or not names or not all(
            isinstance(name, str) and name for name in names
        ):
            raise SurveyError(
                "Scale-direction questions must be non-empty question names."
            )
        if len(set(names)) != len(names):
            raise SurveyError("Scale-direction questions cannot contain duplicates.")
        known = set(self.question_names)
        unknown = set(names) - known
        if unknown:
            raise SurveyError(
                f"Scale-direction policy references unknown questions: {sorted(unknown)}."
            )
        question_by_name = self.question_names_to_questions()
        non_scales = [
            name
            for name in names
            if (
                getattr(question_by_name[name], "question_type", None) not in ("linear_scale", "matrix", "multiple_choice")
                and not (question_by_name[name].question_type == "checkbox" and question_by_name[name].option_groups)
            )
            or getattr(question_by_name[name], "cell_labels", None) is not None
            or getattr(question_by_name[name], "option_sample_size", None) is not None
        ]
        if non_scales:
            raise SurveyError(
                "Scale-direction randomization only supports QuestionLinearScale, unsampled QuestionMultipleChoice, grouped QuestionCheckBox or QuestionMatrix without cell labels; "
                f"unsupported question(s): {non_scales}."
            )
        conflicts = set(names).intersection(self.questions_to_randomize or [])
        if conflicts:
            raise SurveyError(
                "Scale-direction questions cannot also use ordinary option shuffling: "
                f"{sorted(conflicts)}."
            )
        for name in names:
            options = question_by_name[name].question_options
            if not isinstance(options, list) or len(options) < 2:
                raise SurveyError(
                    f"Scale-direction question {name!r} must have at least two options."
                )

            pins = self.options_to_pin.get(name, [])
            groups = getattr(question_by_name[name], "option_groups", None)
            if groups and (pins or len(set(groups.values())) < 2):
                raise SurveyError("Group reversal needs two or more groups and no pinned options.")
            if any(options.count(p) != 1 for p in pins) or sum(o not in pins for o in options) < 2:
                raise SurveyError("A reversible scale needs valid pins and two or more movable choices.")

    def randomize_scale_direction(self, *question_names, consistent: bool = False) -> "Survey":
        """Flip fixed choices, checkbox groups, linear scales or matrix answer columns.

        One direction is assigned per agent/scenario/iteration and shared across
        model variants. Set consistent=True for one direction across all
        named questions and opted-in matrix rows. No exact balance is promised.
        Pass question names as arguments or as one list.
        """
        if len(question_names) == 1 and not isinstance(question_names[0], str):
            question_names = tuple(question_names[0])
        if not isinstance(consistent, bool):
            from .exceptions import SurveyError
            raise SurveyError("consistent must be boolean")
        questions = list(question_names)
        policy = {
            "version": 1,
            "questions": questions,
            "method": "shared_forward_reverse" if consistent else "uniform_forward_reverse",
            "assignment_unit": "agent_scenario_iteration",
            "balance": "none",
        }
        self._validate_scale_direction_randomization(policy)
        self._scale_direction_randomization = policy
        return self

    def clear_scale_direction_randomization(self) -> "Survey":
        """Remove the forward/reverse scale assignment policy."""
        self._scale_direction_randomization = None
        return self

    def _recombined_questions_and_instructions(
        self,
    ) -> List[Union["QuestionBase", "Instruction"]]:
        """Return a list of questions and instructions sorted by pseudo index."""
        questions_and_instructions = list(self.questions) + list(
            self._instruction_names_to_instructions.values()
        )
        return sorted(
            questions_and_instructions, key=lambda x: self._pseudo_indices[x.name]
        )

    # NEW: Public alias for compatibility with other modules such as SurveyExport
    def recombined_questions_and_instructions(
        self,
    ) -> List[Union["QuestionBase", "Instruction"]]:
        """Return a list of questions and instructions (public wrapper).

        This is a thin wrapper around the internal
        `_recombined_questions_and_instructions` method, provided for
        compatibility with modules that expect a public accessor.
        """
        return self._recombined_questions_and_instructions()

    def set_full_memory_mode(self) -> Survey:
        """Configure the survey so agents remember all previous questions and answers.

        In full memory mode, when an agent answers any question, it will have access to
        all previously asked questions and the agent's answers to them. This is useful
        for surveys where later questions build on or reference earlier responses.

        Returns:
            Survey: The modified survey instance (allows for method chaining).

        Examples:
            >>> s = Survey.example().set_full_memory_mode()
        """
        names = self.question_names
        MemoryManagement(self)._set_memory_plan(lambda i: names[:i])
        return self

    def set_lagged_memory(self, lags: int) -> Survey:
        """Configure the survey so agents remember a limited window of previous questions.

        In lagged memory mode, when an agent answers a question, it will only have access
        to the most recent 'lags' number of questions and answers. This is useful for
        limiting context when only recent questions are relevant.

        Args:
            lags: The number of previous questions to remember. For example, if lags=2,
                the two preceding questions in the saved order are eligible for recall.
                Zero clears all recall. Setting a window replaces the previous plan.

        Returns:
            Survey: The modified survey instance (allows for method chaining).

        Examples:
            Remember only the two most recent questions:

            >>> s = Survey.example().set_lagged_memory(2)
        """
        from operator import index

        lags = index(lags)
        if lags < 0:
            raise ValueError("lags must be a non-negative integer.")
        names = self.question_names
        MemoryManagement(self)._set_memory_plan(lambda i: names[max(0, i - lags) : i])
        return self

    def _set_memory_plan(self, prior_questions_func: Callable) -> None:
        """Set a custom memory plan based on a provided function.

        This is an internal method used to define custom memory plans. The function
        provided determines which previous questions should be remembered for each
        question index.

        Args:
            prior_questions_func: A function that takes the index of the current question
                and returns a list of question names to remember.

        Examples:
            >>> s = Survey.example()
            >>> s._set_memory_plan(lambda i: s.question_names[:i])
        """
        MemoryManagement(self)._set_memory_plan(prior_questions_func)

    def add_targeted_memory(
        self,
        focal_question: Union[QuestionBase, str],
        prior_question: Union[QuestionBase, str],
    ) -> Survey:
        """Configure the survey so a specific question has access to a prior question's answer.

        This method allows you to define memory relationships between specific questions.
        When an agent answers the focal_question, it will have access to the prior_question
        and its answer, regardless of other memory settings.

        Args:
            focal_question: The question for which to add memory, specified either as a
                QuestionBase object or its question_name string.
            prior_question: The prior question to remember, specified either as a
                QuestionBase object or its question_name string.

        Returns:
            Survey: The modified survey instance (allows for method chaining).

        Examples:
            When answering q2, remember the answer to q0:

            >>> s = Survey.example().add_targeted_memory("q2", "q0")
            >>> s.memory_plan
            {'q2': Memory(prior_questions=['q0'])}
        """
        return MemoryManagement(self).add_targeted_memory(
            focal_question, prior_question
        )

    def add_memory_collection(
        self,
        focal_question: Union[QuestionBase, str],
        prior_questions: List[Union[QuestionBase, str]],
    ) -> Survey:
        """Configure the survey so a specific question has access to multiple prior questions.

        This method allows you to define memory relationships between specific questions.
        When an agent answers the focal_question, it will have access to all the questions
        and answers specified in prior_questions.

        Args:
            focal_question: The question for which to add memory, specified either as a
                QuestionBase object or its question_name string.
            prior_questions: A list of prior questions to remember, each specified either
                as a QuestionBase object or its question_name string.

        Returns:
            Survey: The modified survey instance (allows for method chaining).

        Examples:
            When answering q2, remember the answers to both q0 and q1:

            >>> s = Survey.example().add_memory_collection("q2", ["q0", "q1"])
            >>> s.memory_plan
            {'q2': Memory(prior_questions=['q0', 'q1'])}
        """
        return MemoryManagement(self).add_memory_collection(
            focal_question, prior_questions
        )

    def add_question_group(
        self,
        start_question: Union[QuestionBase, str],
        end_question: Union[QuestionBase, str],
        group_name: str,
    ) -> Survey:
        """Create a logical group of questions within the survey.

        Question groups allow you to organize questions into meaningful sections,
        which can be useful for:
        - Analysis (analyzing responses by section)
        - Navigation (jumping between sections)
        - Presentation (displaying sections with headers)

        Groups are defined by a contiguous range of questions from start_question
        to end_question, inclusive. Groups cannot overlap with other groups.

        Args:
            start_question: The first question in the group, specified either as a
                QuestionBase object or its question_name string.
            end_question: The last question in the group, specified either as a
                QuestionBase object or its question_name string.
            group_name: A name for the group. Must be a valid Python identifier
                and must not conflict with existing group or question names.

        Returns:
            Survey: The modified survey instance (allows for method chaining).

        Raises:
            SurveyCreationError: If the group name is invalid, already exists,
                conflicts with a question name, if start comes after end,
                or if the group overlaps with an existing group.

        Examples:
            Create a group of questions for demographics:

            >>> from edsl.questions import QuestionMultipleChoice
            >>> q0 = QuestionMultipleChoice(question_name="q0", question_text="Age?", question_options=["18-30", "31-50", "50+"])
            >>> q1 = QuestionMultipleChoice(question_name="q1", question_text="Gender?", question_options=["Male", "Female", "Other"])
            >>> s = Survey(questions=[q0, q1]).add_question_group("q0", "q1", "demographics")
            >>> s.question_groups
            {'demographics': (0, 1)}

            Group names must be valid Python identifiers:

            >>> from edsl.surveys.exceptions import SurveyCreationError
            >>> # Example showing invalid group name error
            >>> try:
            ...     Survey.example().add_question_group("q0", "q2", "1group1")
            ... except SurveyCreationError:
            ...     print("Error: Invalid group name (as expected)")
            Error: Invalid group name (as expected)

            Group names can't conflict with question names:

            >>> # Example showing name conflict error
            >>> try:
            ...     Survey.example().add_question_group("q0", "q1", "q0")
            ... except SurveyCreationError:
            ...     print("Error: Group name conflicts with question name (as expected)")
            Error: Group name conflicts with question name (as expected)

            Start question must come before end question:

            >>> # Example showing index order error
            >>> try:
            ...     Survey.example().add_question_group("q1", "q0", "group1")
            ... except SurveyCreationError:
            ...     print("Error: Start index greater than end index (as expected)")
            Error: Start index greater than end index (as expected)
        """

        if not group_name.isidentifier():
            raise SurveyCreationError(
                f"Group name {group_name} is not a valid identifier."
            )

        if group_name in self.question_groups:
            raise SurveyCreationError(
                f"Group name {group_name} already exists in the survey."
            )

        if group_name in self.question_name_to_index:
            raise SurveyCreationError(
                f"Group name {group_name} already exists as a question name in the survey."
            )

        start_index = self._get_question_index(start_question)
        end_index = self._get_question_index(end_question)

        # Check if either index is the EndOfSurvey object
        if start_index is EndOfSurvey or end_index is EndOfSurvey:
            raise SurveyCreationError(
                "Cannot use EndOfSurvey as a boundary for question groups."
            )

        # Now we know both are integers
        assert isinstance(start_index, int) and isinstance(end_index, int)

        if start_index > end_index:
            raise SurveyCreationError(
                f"Start index {start_index} is greater than end index {end_index}."
            )

        # Check for overlaps with existing groups
        for existing_group_name, (
            exist_start,
            exist_end,
        ) in self.question_groups.items():
            # Ensure the existing indices are integers (they should be, but for type checking)
            assert isinstance(exist_start, int) and isinstance(exist_end, int)

            # Check containment and overlap cases
            if start_index < exist_start and end_index > exist_end:
                raise SurveyCreationError(
                    f"Group {existing_group_name} is contained within the new group."
                )
            if start_index > exist_start and end_index < exist_end:
                raise SurveyCreationError(
                    f"New group would be contained within existing group {existing_group_name}."
                )
            if start_index < exist_start and end_index > exist_start:
                raise SurveyCreationError(
                    f"New group overlaps with the start of existing group {existing_group_name}."
                )
            if start_index < exist_end and end_index > exist_end:
                raise SurveyCreationError(
                    f"New group overlaps with the end of existing group {existing_group_name}."
                )

        # Validate that questions in the group can be fully rendered
        self._validate_group_dependencies(start_index, end_index, group_name)

        self.question_groups[group_name] = (start_index, end_index)
        return self

    def _validate_group_dependencies(
        self, start_index: int, end_index: int, group_name: str
    ) -> None:
        """Validate that questions in a group don't have dependencies on each other.

        A group is served as one page, so every question on it is rendered before any
        of it is answered. A question may therefore not need anything else in the same
        group: not its text, through piping or memory, and not its presence, through a
        rule reading an answer given on that page.

        Uses :meth:`rendering_dag` rather than :meth:`dag`. The two differ only for
        skip rules, where `dag` reports a dependency on every preceding question
        because that is the order they are reached in. That would refuse a page holding
        a question skipped on an answer given pages earlier, which renders perfectly
        well -- the answer is in hand before the page is built.

        Args:
            start_index: Starting index of the group
            end_index: Ending index of the group
            group_name: Name of the group (for error messages)

        Raises:
            SurveyCreationError: If any question in the group depends on another
                question in the same group.
        """
        dag = self.rendering_dag()

        # Get all question indices in the proposed group
        group_indices = set(range(start_index, end_index + 1))

        # Check each question in the group for dependencies on other group members
        violations = []
        for question_idx in group_indices:
            # Get dependencies for this question
            dependencies = dag.get(question_idx, set())

            # Check if any dependencies are within the same group
            internal_deps = dependencies.intersection(group_indices)

            if internal_deps:
                question_name = self.questions[question_idx].question_name
                dep_names = [
                    self.questions[dep_idx].question_name for dep_idx in internal_deps
                ]
                violations.append(f"Question '{question_name}' depends on {dep_names}")

        if violations:
            error_msg = (
                f"Group '{group_name}' contains questions with internal dependencies:\n"
                + "\n".join(f"  - {violation}" for violation in violations)
                + "\n\nQuestions in a group must be able to render independently of other questions in the same group."
            )
            raise SurveyCreationError(error_msg)

    def suggest_dependency_aware_groups(self, group_name_prefix: str = "group") -> dict:
        """Suggest valid question groups that respect dependency constraints.

        This method analyzes the survey's dependency graph to suggest question groups
        where every question in a group can be fully rendered without depending on
        any other question in the same group.

        Args:
            group_name_prefix: Prefix for suggested group names.

        Returns:
            dict: A dictionary mapping suggested group names to (start_idx, end_idx) tuples.

        Examples:
            >>> from edsl import Survey, QuestionFreeText
            >>> q1 = QuestionFreeText(question_text="What's your name?", question_name="q1")
            >>> q2 = QuestionFreeText(question_text="What's your age?", question_name="q2")
            >>> q3 = QuestionFreeText(question_text="Hi {{q1}}, based on your age {{q2}}, ...", question_name="q3")
            >>> s = Survey([q1, q2, q3])
            >>> suggestions = s.suggest_dependency_aware_groups("section")
            >>> # Might return: {"section_0": (0, 1), "section_1": (2, 2)}
        """
        # Get the complete dependency DAG
        dag = self.dag()

        # Track which questions have been grouped
        grouped_questions = set()
        suggested_groups = {}
        group_counter = 0

        # Process questions in order
        for i in range(len(self.questions)):
            if i in grouped_questions:
                continue

            # Start a new group with the current question
            current_group = [i]  # Use list to maintain order
            grouped_questions.add(i)

            # Try to add more questions to this group (only look forward to maintain contiguous groups)
            j = i + 1
            while j < len(self.questions):
                if j in grouped_questions:
                    j += 1
                    continue

                # Check if this question depends on any question already in the current group
                candidate_deps = dag.get(j, set())
                current_group_set = set(current_group)

                if not candidate_deps.intersection(current_group_set):
                    # Also check if any question in current group depends on candidate
                    group_depends_on_candidate = any(
                        j in dag.get(group_member, set())
                        for group_member in current_group_set
                    )
                    if not group_depends_on_candidate:
                        # No dependencies either way, add it to the group
                        current_group.append(j)
                        grouped_questions.add(j)
                        j += 1
                    else:
                        # Can't add this question, stop looking for more
                        break
                else:
                    # Can't add this question, stop looking for more
                    break

            # Create the suggested group if it's not just a single question
            # or if it's the last remaining question(s)
            if len(current_group) >= 1:
                group_name = f"{group_name_prefix}_{group_counter}"
                suggested_groups[group_name] = (current_group[0], current_group[-1])
                group_counter += 1

        return suggested_groups

    def create_allowable_groups(
        self, group_name_prefix: str = "group", max_group_size: Optional[int] = None
    ) -> Survey:
        """Create and apply allowable question groups that respect dependency constraints.

        This method automatically creates and applies question groups to the survey,
        ensuring that every question in a group can be fully rendered without depending
        on any other question in the same group. Optionally limits the maximum size of
        each group.

        Args:
            group_name_prefix: Prefix for automatically generated group names.
                Groups will be named as "{prefix}_0", "{prefix}_1", etc.
            max_group_size: Maximum number of questions allowed in each group.
                If None, groups can be any size that respects dependencies.
                If specified, groups will be split when they exceed this size.

        Returns:
            Survey: The modified survey instance with new dependency-aware groups applied.

        Examples:
            Create groups with no size limit:
            >>> from edsl.questions import QuestionMultipleChoice
            >>> q1 = QuestionMultipleChoice(question_name="q1", question_text="Age?", question_options=["18-30", "31-50", "50+"])
            >>> q2 = QuestionMultipleChoice(question_name="q2", question_text="Gender?", question_options=["Male", "Female", "Other"])
            >>> q3 = QuestionMultipleChoice(question_name="q3", question_text="Income?", question_options=["Low", "Medium", "High"])
            >>> q4 = QuestionMultipleChoice(question_name="q4", question_text="Location?", question_options=["Urban", "Suburban", "Rural"])
            >>> survey = Survey([q1, q2, q3, q4])
            >>> survey.create_allowable_groups("section") # doctest: +ELLIPSIS
            Survey(...)

            Create groups with maximum 2 questions each:
            >>> survey = Survey([q1, q2, q3, q4])
            >>> survey.create_allowable_groups("part", max_group_size=2) # doctest: +ELLIPSIS
            Survey(...)

            Create single-question groups only:
            >>> survey = Survey([q1, q2, q3, q4])
            >>> survey.create_allowable_groups("individual", max_group_size=1) # doctest: +ELLIPSIS
            Survey(...)
        """
        # Clear existing groups to rebuild them
        self.question_groups.clear()

        # Get the complete dependency DAG
        dag = self.dag()

        # Track which questions have been grouped
        grouped_questions = set()
        group_counter = 0

        # Process questions in order
        for i in range(len(self.questions)):
            if i in grouped_questions:
                continue

            # Start a new group with the current question
            current_group = [i]
            grouped_questions.add(i)

            # Try to add more questions to this group (respecting max_group_size)
            j = i + 1
            while j < len(self.questions):
                if j in grouped_questions:
                    j += 1
                    continue

                # Check max group size constraint
                if max_group_size is not None and len(current_group) >= max_group_size:
                    break

                # Check if this question depends on any question already in the current group
                candidate_deps = dag.get(j, set())
                current_group_set = set(current_group)

                if not candidate_deps.intersection(current_group_set):
                    # Also check if any question in current group depends on candidate
                    group_depends_on_candidate = any(
                        j in dag.get(group_member, set())
                        for group_member in current_group_set
                    )
                    if not group_depends_on_candidate:
                        # No dependencies either way, add it to the group
                        current_group.append(j)
                        grouped_questions.add(j)
                        j += 1
                    else:
                        # Can't add this question, stop looking for more
                        break
                else:
                    # Can't add this question, stop looking for more
                    break

            # Create and apply the group
            if current_group:
                group_name = f"{group_name_prefix}_{group_counter}"
                start_question = self.questions[current_group[0]].question_name
                end_question = self.questions[current_group[-1]].question_name

                # Use the existing add_question_group method (which includes validation)
                self.add_question_group(start_question, end_question, group_name)
                group_counter += 1

        return self

    def show_rules(self) -> None:
        """Print out the rules in the survey.

        >>> s = Survey.example()
        >>> s.show_rules()
        Dataset([{'current_q': [0, 0, 1, 2]}, {'expression': ['True', "{{ q0.answer }}== 'yes'", 'True', 'True']}, {'next_q': [1, 2, 2, 3]}, {'priority': [-1, 0, -1, -1]}, {'before_rule': [False, False, False, False]}])
        """
        return self.rule_collection.show_rules()

    def add_stop_rule(
        self, question: Union[QuestionBase, str], expression: str
    ) -> Survey:
        """Add a rule that stops the survey.
        The rule is evaluated *after* the question is answered. If the rule is true, the survey ends.

        :param question: The question to add the stop rule to.
        :param expression: The expression to evaluate.

        If this rule is true, the survey ends.

        Here, answering "yes" to q0 ends the survey:

        >>> s = Survey.example().add_stop_rule("q0", "{{ q0.answer }} == 'yes'")
        >>> s.next_question("q0", {"q0.answer": "yes"})
        EndOfSurvey

        By comparison, answering "no" to q0 does not end the survey:

        >>> s.next_question("q0", {"q0.answer": "no"}).question_name
        'q1'

        # Using invalid operators like '<>' would raise SurveyCreationError
        """
        return RuleManager(self).add_stop_rule(question, expression)

    def clear_non_default_rules(self) -> Survey:
        """Remove all non-default rules from the survey.

        >>> Survey.example().show_rules()
        Dataset([{'current_q': [0, 0, 1, 2]}, {'expression': ['True', "{{ q0.answer }}== 'yes'", 'True', 'True']}, {'next_q': [1, 2, 2, 3]}, {'priority': [-1, 0, -1, -1]}, {'before_rule': [False, False, False, False]}])
        >>> Survey.example().clear_non_default_rules().show_rules()
        Dataset([{'current_q': [0, 1, 2]}, {'expression': ['True', 'True', 'True']}, {'next_q': [1, 2, 3]}, {'priority': [-1, -1, -1]}, {'before_rule': [False, False, False]}])
        """
        s = Survey()
        for question in self.questions:
            s.add_question(question)
        return s

    def add_skip_rule(
        self, question: Union["QuestionBase", str], expression: str,
        *, prior_answers: tuple[str, ...] = (),
    ) -> Survey:
        """Add a rule to skip a question based on a conditional expression.

        Skip rules are evaluated *before* the question is presented. If the expression
        evaluates to True, the question is skipped and the flow proceeds to the next
        question in sequence. This is different from jump rules which are evaluated
        *after* a question is answered.

        Args:
            question: The question to add the skip rule to, either as a QuestionBase object
                or its question_name string.
            expression: A string expression that will be evaluated to determine if the
                question should be skipped. Can reference previous questions' answers
                using the template syntax, e.g., "{{ q0.answer }} == 'yes'".
            prior_answers: Names of earlier questions whose answers are available
                only if their blocks have already appeared in the respondent's order.
                Guard each read with "{{ q0.answer if q0 else None }}".

        Returns:
            Survey: The modified survey instance (allows for method chaining).

        Examples:
            Skip q0 unconditionally (always skip):

            >>> from edsl import QuestionFreeText
            >>> q0 = QuestionFreeText.example()
            >>> q0.question_name = "q0"
            >>> q1 = QuestionFreeText.example()
            >>> q1.question_name = "q1"
            >>> s = Survey([q0, q1]).add_skip_rule("q0", "True")
            >>> s.next_question("q0", {}).question_name
            'q1'

            Skip a question conditionally:

            >>> q2 = QuestionFreeText.example()
            >>> q2.question_name = "q2"
            >>> s = Survey([q0, q1, q2])
            >>> s = s.add_skip_rule("q1", "{{ q0.answer }} == 'skip next'")
        """
        question_index = self._get_question_index(question)

        # Only proceed if question_index is an integer (not EndOfSurvey)
        if isinstance(question_index, int):
            next_index = question_index + 1
            return RuleManager(self).add_rule(
                question, expression, next_index, before_rule=True, prior_answers=prior_answers
            )
        else:
            raise SurveyCreationError("Cannot add skip rule to EndOfSurvey")

    def add_rule(
        self,
        question: Union["QuestionBase", str],
        expression: str,
        next_question: Union["QuestionBase", str, int, EndOfSurveyParent],
        before_rule: bool = False,
    ) -> Survey:
        """Add a conditional rule for navigating between questions in the survey.

        Rules determine the flow of questions based on conditional expressions. When a rule's
        expression evaluates to True, the survey will navigate to the specified next question,
        potentially skipping questions or jumping to an earlier question.

        By default, rules are evaluated *after* a question is answered. When before_rule=True,
        the rule is evaluated before the question is presented (which is useful for skip logic).

        Args:
            question: The question this rule applies to, either as a QuestionBase object
                or its question_name string.
            expression: A string expression that will be evaluated to determine if the
                rule should trigger. Can reference previous questions' answers using
                the template syntax, e.g., "{{ q0.answer }} == 'yes'".
            next_question: The destination question to jump to if the expression is True.
                Can be specified as a QuestionBase object, a question_name string, an index,
                or the EndOfSurvey class to end the survey.
            before_rule: If True, the rule is evaluated before the question is presented.
                If False (default), the rule is evaluated after the question is answered.

        Returns:
            Survey: The modified survey instance (allows for method chaining).

        Examples:
            Add a rule that navigates to q2 if the answer to q0 is 'yes':

            >>> s = Survey.example().add_rule("q0", "{{ q0.answer }} == 'yes'", "q2")
            >>> s.next_question("q0", {"q0.answer": "yes"}).question_name
            'q2'

            Add a rule to end the survey conditionally:

            >>> from edsl.surveys.base import EndOfSurvey
            >>> s = Survey.example().add_rule("q0", "{{ q0.answer }} == 'end'", EndOfSurvey)
        """
        return RuleManager(self).add_rule(
            question, expression, next_question, before_rule=before_rule
        )

    def add_followup_questions(
        self,
        reference_question: Union["QuestionBase", str],
        followup_template: "QuestionBase",
        answer_template_var: str = "answer",
    ) -> "Survey":
        """Add follow-up questions for each option in a reference question with skip logic.

        This method provides syntactical sugar for creating conditional follow-up questions
        based on a multiple choice or checkbox question's options. For each option in the
        reference question, it creates a follow-up question and adds the appropriate skip
        logic to show it only when that option is selected.

        The method automatically:
        1. Creates one follow-up question per option in the reference question
        2. Substitutes the template variable with each option value
        3. Adds skip logic so each follow-up only appears for its corresponding option
        4. Maintains proper survey flow after all follow-ups

        Args:
            reference_question: The question with options (must be MultipleChoice or CheckBox type).
                Can be specified as a QuestionBase object or its question_name string.
            followup_template: A template question to use for follow-ups. The question text
                can include `{{ <ref_name>.<template_var> }}` which will be replaced with
                each option value. For example, `{{ restaurants.answer }}` will be replaced
                with "Italian", "Chinese", etc.
            answer_template_var: The template variable name to replace in the followup text
                (default: "answer"). This is the part after the dot in the template syntax.

        Returns:
            Survey: The modified survey with follow-up questions added.

        Raises:
            ValueError: If the reference question doesn't have options (not MultipleChoice
                or CheckBox type).

        Examples:
            Basic usage with multiple choice question:

            >>> from edsl import QuestionMultipleChoice, QuestionFreeText, Survey
            >>> q_rest = QuestionMultipleChoice(
            ...     question_name="restaurants",
            ...     question_text="Which restaurant do you prefer?",
            ...     question_options=["Italian", "Chinese", "Mexican"]
            ... )
            >>> q_followup = QuestionFreeText(
            ...     question_name="why_restaurant",
            ...     question_text="Why do you like {{ restaurants.answer }}?"
            ... )
            >>> s = Survey([q_rest]).add_followup_questions("restaurants", q_followup)
            >>> len(s.questions)
            4

            The survey will now have 4 questions:
            - restaurants (the original multiple choice)
            - why_restaurant_restaurants_0 (shown only if "Italian" selected)
            - why_restaurant_restaurants_1 (shown only if "Chinese" selected)
            - why_restaurant_restaurants_2 (shown only if "Mexican" selected)

            Each follow-up will have the option value substituted in its text:
            - "Why do you like Italian?"
            - "Why do you like Chinese?"
            - "Why do you like Mexican?"
        """
        from .followup_questions import FollowupQuestionAdder

        return FollowupQuestionAdder.add_followup_questions(
            self, reference_question, followup_template, answer_template_var
        )

    def by(
        self,
        *args: Union[
            "Agent",
            "Scenario",
            "LanguageModel",
            "AgentList",
            "ScenarioList",
            "ModelList",
        ],
    ) -> "Jobs":
        """Add components to the survey and return a runnable Jobs object.

        This method is the primary way to prepare a survey for execution. It adds the
        necessary components (agents, scenarios, language models) to create a Jobs object
        that can be run to generate responses to the survey.

        The method can be chained to add multiple components in sequence.

        Args:
            *args: One or more components to add to the survey. Can include:
                - Agent: The persona that will answer the survey questions
                - Scenario: The context for the survey, with variables to substitute
                - LanguageModel: The model that will generate the agent's responses

        Returns:
            Jobs: A Jobs object that can be run to execute the survey.

        Examples:
            Create a runnable Jobs object with an agent:

            >>> s = Survey.example()
            >>> from edsl.agents import Agent
            >>> s.by(Agent.example())
            Jobs(...)

            Chain all components in a single call:

            >>> from edsl.language_models import LanguageModel
            >>> s.by(Agent.example(), LanguageModel.example())
            Jobs(...)
        """
        from edsl.jobs import Jobs

        return Jobs(survey=self).by(*args)

    def gold_standard(self, q_and_a_dict: dict[str, str]) -> "Result":
        """Run the survey with a gold standard agent and return the result object.

        Args:
            q_and_a_dict: A dictionary of question names and answers.
        """
        try:
            assert set(q_and_a_dict.keys()) == set(self.question_names), (
                "q_and_a_dict must have the same keys as the survey"
            )
        except AssertionError:
            raise ValueError(
                "q_and_a_dict must have the same keys as the survey",
                set(q_and_a_dict.keys()),
                set(self.question_names),
            )
        from ..agents import Agent

        gold_agent = Agent()

        def f(self, question, scenario):
            return q_and_a_dict[question.question_name]

        gold_agent.add_direct_question_answering_method(f)
        return self.by(gold_agent).run(disable_remote_inference=True)[0]

    def to_evaluation(self):
        """Create a fluent workload for batched, independent typed judgments.

        Bind scenarios and JudgmentModel objects with ``.by()``. ``compile()``
        validates support without inference; ``run()`` returns standard Results.
        """
        from ..evaluations import Evaluation

        return Evaluation(self)

    def to_jobs(self) -> "Jobs":
        """Convert the survey to a Jobs object without adding components.

        This method creates a Jobs object from the survey without adding any agents,
        scenarios, or language models. You'll need to add these components later
        using the `by()` method before running the job.

        Returns:
            Jobs: A Jobs object based on this survey.

        Examples:
            >>> s = Survey.example()
            >>> jobs = s.to_jobs()
            >>> jobs
            Jobs(...)
        """
        from edsl.jobs import Jobs

        return Jobs(survey=self)

    def show_prompts(self, all: bool = False) -> None:
        """Display the prompts that will be used when running the survey.

        This method converts the survey to a Jobs object and shows the prompts that
        would be sent to a language model. This is useful for debugging and understanding
        how the survey will be presented.

        Args:
            all: If True, show all prompt fields; if False (default), show only user_prompt and system_prompt.
        """
        self.to_jobs().show_prompts(all=all)

    def __call__(
        self,
        model=None,
        agent=None,
        cache=None,
        verbose=False,
        disable_remote_cache: bool = False,
        disable_remote_inference: bool = False,
        **kwargs,
    ) -> "Results":
        """Execute the survey with the given parameters and return results.

        This is a convenient shorthand for creating a Jobs object and running it immediately.
        Any keyword arguments are passed as scenario parameters.

        Args:
            model: The language model to use. If None, a default model is used.
            agent: The agent to use. If None, a default agent is used.
            cache: The cache to use for storing results. If None, no caching is used.
            verbose: If True, show detailed progress information.
            disable_remote_cache: If True, don't use remote cache even if available.
            disable_remote_inference: If True, don't use remote inference even if available.
            **kwargs: Key-value pairs to use as scenario parameters.

        Returns:
            Results: The results of running the survey.

        Examples:
            Run a survey with a functional question that uses scenario parameters:

            >>> from edsl.questions import QuestionFunctional  # doctest: +SKIP
            >>> def f(scenario, agent_traits): return "yes" if scenario["period"] == "morning" else "no"  # doctest: +SKIP
            >>> q = QuestionFunctional(question_name="q0", func=f)  # doctest: +SKIP
            >>> s = Survey([q])  # doctest: +SKIP
            >>> s(period="morning", cache=False, disable_remote_cache=True, disable_remote_inference=True).select("answer.q0").first()  # doctest: +SKIP
            'yes'
            >>> s(period="evening", cache=False, disable_remote_cache=True, disable_remote_inference=True).select("answer.q0").first()  # doctest: +SKIP
            'no'
        """
        return self.get_job(model, agent, **kwargs).run(
            cache=cache,
            verbose=verbose,
            disable_remote_cache=disable_remote_cache,
            disable_remote_inference=disable_remote_inference,
        )

    async def run_async(
        self,
        model: Optional["LanguageModel"] = None,
        agent: Optional["Agent"] = None,
        cache: Optional["Cache"] = None,
        **kwargs,
    ) -> "Results":
        """Execute the survey asynchronously and return results.

        This method provides an asynchronous way to run surveys, which is useful for
        concurrent execution or integration with other async code. It creates a Jobs
        object and runs it asynchronously.

        Args:
            model: The language model to use. If None, a default model is used.
            agent: The agent to use. If None, a default agent is used.
            cache: The cache to use for storing results. If provided, reuses cached results.
            **kwargs: Key-value pairs to use as scenario parameters. May include:
                - disable_remote_inference: If True, don't use remote inference even if available.
                - disable_remote_cache: If True, don't use remote cache even if available.

        Returns:
            Results: The results of running the survey.

        Examples:
            Run a survey asynchronously with morning parameter:

            >>> import asyncio
            >>> from edsl.questions import QuestionFunctional
            >>> def f(scenario, agent_traits): return "yes" if scenario["period"] == "morning" else "no"
            >>> q = QuestionFunctional(question_name="q0", func=f)
            >>> from edsl import Model
            >>> s = Survey([q])
            >>> async def test_run_async():
            ...     result = await s.run_async(period="morning", disable_remote_inference = True)
            ...     print(result.select("answer.q0").first())
            >>> asyncio.run(test_run_async())
            yes

            Run with evening parameter:

            >>> async def test_run_async2():
            ...     result = await s.run_async(period="evening", disable_remote_inference = True)
            ...     print(result.select("answer.q0").first())
            >>> asyncio.run(test_run_async2())
            no
        """
        # Create a cache if none provided
        if cache is None:
            from edsl.caching import Cache

            c = Cache()
        else:
            c = cache

        # Get scenario parameters, excluding any that will be passed to run_async
        scenario_kwargs = {
            k: v
            for k, v in kwargs.items()
            if k not in ["disable_remote_inference", "disable_remote_cache"]
        }

        # Get the job options to pass to run_async
        job_kwargs = {
            k: v
            for k, v in kwargs.items()
            if k in ["disable_remote_inference", "disable_remote_cache"]
        }

        jobs: "Jobs" = self.get_job(model=model, agent=agent, **scenario_kwargs).using(
            c
        )
        return await jobs.run_async(**job_kwargs)

    def run(self, *args, **kwargs) -> "Results":
        """Convert the survey to a Job and execute it with the provided parameters.

        This method creates a Jobs object from the survey and runs it immediately with
        the provided arguments. It's a convenient way to run a survey without explicitly
        creating a Jobs object first.

        Args:
            *args: Positional arguments passed to the Jobs.run() method.
            **kwargs: Keyword arguments passed to the Jobs.run() method, which can include:
                - cache: The cache to use for storing results
                - verbose: Whether to show detailed progress
                - disable_remote_cache: Whether to disable remote caching
                - disable_remote_inference: Whether to disable remote inference

        Returns:
            Results: The results of running the survey.

        Examples:
            Run a survey with a test language model:

            >>> from edsl import QuestionFreeText
            >>> s = Survey([QuestionFreeText.example()])
            >>> from edsl.language_models import LanguageModel
            >>> m = LanguageModel.example(test_model=True, canned_response="Great!")
            >>> results = s.by(m).run(cache=False, disable_remote_cache=True, disable_remote_inference=True)
            >>> results.select('answer.*')
            Dataset([{'answer.how_are_you': ['Great!']}])
        """
        from ..jobs import Jobs

        return Jobs(survey=self).run(*args, **kwargs)

    def using(self, obj: Union["Cache", "KeyLookup", "BucketCollection"]) -> "Jobs":
        """Turn the survey into a Job and appends the arguments to the Job."""
        from ..jobs.Jobs import Jobs

        return Jobs(survey=self).using(obj)

    def duplicate(self):
        """Duplicate the survey.

        >>> s = Survey.example()
        >>> s2 = s.duplicate()
        >>> s == s2
        True
        >>> s is s2
        False

        """
        return Survey.from_dict(self.to_dict())

    def next_question(
        self,
        current_question: Optional[Union[str, "QuestionBase"]] = None,
        answers: Optional[Dict[str, Any]] = None,
    ) -> Union["QuestionBase", EndOfSurveyParent]:
        """
        Return the next question in a survey.

        :param current_question: The current question in the survey.
        :param answers: The answers for the survey so far

        - If called with no arguments, it returns the first question in the survey.
        - If no answers are provided for a question with a rule, the next question is returned. If answers are provided, the next question is determined by the rules and the answers.
        - If the next question is the last question in the survey, an EndOfSurvey object is returned.

        >>> s = Survey.example()
        >>> s.next_question("q0", {"q0.answer": "yes"}).question_name
        'q2'
        >>> s.next_question("q0", {"q0.answer": "no"}).question_name
        'q1'

        """
        return self._navigator.next_question(current_question, answers)

    def next_question_group(
        self,
        current_question: Optional[Union[str, "QuestionBase"]] = None,
        answers: Optional[Dict[str, Any]] = None,
    ) -> Optional[Tuple[str, List[Union["QuestionBase", EndOfSurveyParent]]]]:
        """
        Find the next question group and return its name along with all renderable questions in it.

        This method handles the complexity that even if questions within a group have no internal
        dependencies, some questions in the group might be skipped due to rules based on answers
        from previous groups. It returns all non-skipped questions in the group so the UI can
        render them all at once.

        Args:
            current_question: The current question in the survey. If None, finds the first group.
            answers: The answers for the survey so far, used to evaluate skip rules.

        Returns:
            A tuple of (group_name, list_of_renderable_questions) or None if no more groups.
            The list contains all questions in the group that would not be skipped, in order.
            If the entire group is skipped, returns (group_name, [EndOfSurvey]).

        Examples:
            >>> from edsl.questions import QuestionMultipleChoice
            >>> q1 = QuestionMultipleChoice(question_name="q1", question_text="Age?", question_options=["18-30", "31-50", "50+"])
            >>> q2 = QuestionMultipleChoice(question_name="q2", question_text="Gender?", question_options=["Male", "Female", "Other"])
            >>> survey = Survey([q1, q2])
            >>> _ = survey.create_allowable_groups("section", max_group_size=2)
            >>> result = survey.next_question_group(None, {})  # Get first group
            >>> result[0]  # Group name
            'section_0'
        """
        return self._navigator.next_question_group(current_question, answers)

    def next_group(
        self,
        current_group: Optional[str] = None,
        answers: Optional[Dict[str, Any]] = None,
        include_instructions: bool = True,
        *,
        order: Optional[List[str]] = None,
        unselected: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Return the next renderable group for human-facing grouped survey presentation.

        This method treats a question group as a page. When called with no current
        group, it returns the first renderable group. When called after a group has
        been submitted, it advances from that group's last renderable question using
        the same rule logic as ``next_question`` and returns the target group.

        Args:
            current_group: The name of the group that was just submitted. If None,
                returns the first renderable group.
            answers: Answers collected so far, including answers from current_group.
            include_instructions: Whether to include instructions that fall before or
                inside the returned group.
            order: For a respondent whose questions were shuffled, their stored
                question order. Pages then follow it.
            unselected: The questions sampling left out for this respondent.

        Returns:
            A dictionary with ``group_name``, ``items``, ``question_names``, and
            ``is_end`` keys. ``items`` contains questions and optional instructions;
            at the end of the survey it contains ``[EndOfSurvey]``.

        Examples:
            >>> from edsl.questions import QuestionFreeText
            >>> q0 = QuestionFreeText(question_name="q0", question_text="First")
            >>> q1 = QuestionFreeText(question_name="q1", question_text="Second")
            >>> survey = Survey([q0, q1])
            >>> survey.question_groups = {"page_0": (0, 0), "page_1": (1, 1)}
            >>> survey.next_group()["group_name"]
            'page_0'
        """
        return self._navigator.next_group(
            current_group=current_group,
            answers=answers,
            include_instructions=include_instructions,
            order=order,
            unselected=unselected,
        )

    def get_question_group(self, question: Union[str, "QuestionBase"]) -> Optional[str]:
        """
        Get the group name that contains the specified question.

        Args:
            question: The question to find the group for, either as a question name string
                     or a QuestionBase object.

        Returns:
            The name of the group containing the question, or None if the question
            is not in any group.

        Examples:
            >>> from edsl.questions import QuestionMultipleChoice
            >>> q1 = QuestionMultipleChoice(question_name="q1", question_text="Age?", question_options=["18-30", "31-50", "50+"])
            >>> q2 = QuestionMultipleChoice(question_name="q2", question_text="Gender?", question_options=["Male", "Female", "Other"])
            >>> q3 = QuestionMultipleChoice(question_name="q3", question_text="Income?", question_options=["Low", "Medium", "High"])
            >>> q4 = QuestionMultipleChoice(question_name="q4", question_text="Location?", question_options=["Urban", "Suburban", "Rural"])
            >>> survey = Survey([q1, q2, q3, q4])
            >>> _ = survey.create_allowable_groups("section", max_group_size=2)
            >>> survey.get_question_group("q1")
            'section_0'
            >>> survey.get_question_group("q3")
            'section_1'
        """
        return self._navigator.get_question_group(question)

    def next_question_with_instructions(
        self,
        current_item: Optional[Union[str, "QuestionBase", "Instruction"]] = None,
        answers: Optional[Dict[str, Any]] = None,
        *,
        order: Optional[List[str]] = None,
        unselected: Optional[List[str]] = None,
    ) -> Union["QuestionBase", "Instruction", EndOfSurveyParent]:
        """
        Return the next question or instruction in a survey, including instructions in sequence.

        This method extends the functionality of next_question to also handle Instructions
        that are interspersed between questions. It follows the proper sequence based on
        pseudo indices and respects survey rules for question flow.

        :param current_item: The current question or instruction in the survey.
        :param answers: The answers for the survey so far

        - If called with no arguments, it returns the first item (question or instruction) in the survey.
        - For instructions, it returns the next item in sequence since instructions don't have answers.
        - For questions, it uses the rule logic to determine the next question, then returns any
          instructions that come before that target question, or the target question itself.
        - If the next item would be past the end of the survey, an EndOfSurvey object is returned.

        For a respondent whose questions were shuffled or sampled, pass their
        stored order as ``order`` and the questions sampling left out as
        ``unselected``. Rules then apply in that order, unselected questions are
        never returned, and a rule that reads one sees no answer (None).
        Instructions keep their written places, so one just before a shuffled
        region shows before whichever question comes first. Without either,
        navigation follows the written order.

        Returns:
            Union["QuestionBase", "Instruction", EndOfSurveyParent]: The next question, instruction, or EndOfSurvey.

        Examples:
            With a survey that has instructions:

            >>> from edsl import Instruction
            >>> s = Survey.example(include_instructions=True)
            >>> # Get the first item (should be the instruction)
            >>> first_item = s.next_question_with_instructions()
            >>> hasattr(first_item, 'text')  # Instructions have text attribute
            True

            >>> # After an instruction, get the next item
            >>> next_item = s.next_question_with_instructions(first_item)
            >>> hasattr(next_item, 'question_name')  # Questions have question_name attribute
            True
        """
        return self._navigator.next_question_with_instructions(
            current_item, answers, order=order, unselected=unselected
        )

    def conversational_session(
        self, *, model=None, interviewer_model=None, window_size=5, verbatim=()
    ):
        """Start a text conversation over this survey's deterministic route.

        Pass an EDSL model or a callable accepting (system_prompt, user_prompt).
        The model extracts answers and also asks questions unless you provide
        a separate interviewer_model. Without an extraction model, supply
        explicit proposals to each process_utterance call.
        The window bounds extraction lookahead. Verbatim question names require
        a separate turn with the original wording. QuestionInterview pauses
        extraction and collects one transcript using its own guide and turn limit.
        """
        from .conversational_session import ConversationalSession

        return ConversationalSession(
            self,
            model=model,
            interviewer_model=interviewer_model,
            window_size=window_size,
            verbatim=verbatim,
        )

    def start_session(self, humanize_schema=None):
        """Start a stateful local session using human navigation policy."""
        from .survey_session import SurveySession

        return SurveySession(self, humanize_schema=humanize_schema)

    def next_question_group_with_instructions(
        self,
        current_item: Optional[Union[str, "QuestionBase", "Instruction"]] = None,
        answers: Optional[Dict[str, Any]] = None,
    ) -> Optional[Tuple[str, List[Union["QuestionBase", EndOfSurveyParent]]]]:
        """
        Find the next question group, handling both questions and instructions.

        This method extends next_question_group to handle instructions as current items.
        If the current item is an instruction, it finds the next question group that comes
        after that instruction in the survey sequence.

        Args:
            current_item: The current question or instruction in the survey. If None, finds the first group.
            answers: The answers for the survey so far, used to evaluate skip rules.

        Returns:
            A tuple of (group_name, list_of_renderable_questions) or None if no more groups.
            The list contains all questions in the group that would not be skipped, in order.
            If the entire group is skipped, returns (group_name, [EndOfSurvey]).

        Examples:
            >>> from edsl import Survey, Instruction
            >>> from edsl.questions import QuestionMultipleChoice
            >>> i = Instruction(name="intro", text="Please answer.")
            >>> q1 = QuestionMultipleChoice(question_name="q1", question_text="Age?", question_options=["18-30", "31-50"])
            >>> q2 = QuestionMultipleChoice(question_name="q2", question_text="Gender?", question_options=["Male", "Female"])
            >>> survey = Survey([i, q1, q2])
            >>> _ = survey.create_allowable_groups("section", max_group_size=2)
            >>> result = survey.next_question_group_with_instructions(i, {})
            >>> result[0]  # Group name
            'section_0'
        """
        return self._navigator.next_question_group_with_instructions(
            current_item, answers
        )

    def next_questions_with_instructions(
        self,
        current_item: Optional[Union[str, "QuestionBase", "Instruction"]] = None,
        answers: Optional[Dict[str, Any]] = None,
    ) -> List[Union["QuestionBase", "Instruction", EndOfSurveyParent]]:
        """
        Return a list of questions and instructions from the next question group, or the next question/instruction.

        This method first checks for the next question group. If a group exists, it returns all
        questions and instructions (in order) that fall within that group's range. If no group
        exists, it falls back to returning the next single question or instruction.

        Args:
            current_item: The current question or instruction in the survey. If None, finds the first group or item.
            answers: The answers for the survey so far, used to evaluate skip rules.

        Returns:
            A list of QuestionBase and/or Instruction objects from the next question group,
            or a list containing the next single question/instruction if no group exists.
            The list will contain [EndOfSurvey] if the survey has ended.

        Examples:
            >>> from edsl import Survey, Instruction
            >>> from edsl.questions import QuestionMultipleChoice
            >>> q1 = QuestionMultipleChoice(question_name="q1", question_text="Age?", question_options=["18-30", "31-50", "50+"])
            >>> q2 = QuestionMultipleChoice(question_name="q2", question_text="Gender?", question_options=["Male", "Female", "Other"])
            >>> i = Instruction(name="intro", text="Please answer the following questions.")
            >>> survey = Survey([i, q1, q2])
            >>> _ = survey.create_allowable_groups("section", max_group_size=2)
            >>> result = survey.next_questions_with_instructions(None, {})  # Get first group
            >>> len(result)  # Should include instruction and questions from the group
            3
        """
        return self._navigator.next_questions_with_instructions(current_item, answers)

    def gen_path_through_survey(self) -> Generator[QuestionBase, dict, None]:
        """Generate a coroutine that navigates through the survey based on answers.

        This method creates a Python generator that implements the survey flow logic.
        It yields questions and receives answers, handling the branching logic based
        on the rules defined in the survey. This generator is the core mechanism used
        by the Interview process to administer surveys.

        The generator follows these steps:
        1. Yields the first question (or skips it if skip rules apply)
        2. Receives an answer dictionary from the caller via .send()
        3. Updates the accumulated answers
        4. Determines the next question based on the survey rules
        5. Yields the next question
        6. Repeats steps 2-5 until the end of survey is reached

        Returns:
            Generator[QuestionBase, dict, None]: A generator that yields questions and
                receives answer dictionaries. The generator terminates when it reaches
                the end of the survey.

        Examples:
            For the example survey with conditional branching:

            >>> s = Survey.example()
            >>> s.show_rules()
            Dataset([{'current_q': [0, 0, 1, 2]}, {'expression': ['True', "{{ q0.answer }}== 'yes'", 'True', 'True']}, {'next_q': [1, 2, 2, 3]}, {'priority': [-1, 0, -1, -1]}, {'before_rule': [False, False, False, False]}])

            Path when answering "yes" to first question:

            >>> i = s.gen_path_through_survey()
            >>> next(i)  # Get first question
            Question('multiple_choice', question_name = \"""q0\""", question_text = \"""Do you like school?\""", question_options = ['yes', 'no'])
            >>> i.send({"q0.answer": "yes"})  # Answer "yes" and get next question
            Question('multiple_choice', question_name = \"""q2\""", question_text = \"""Why?\""", question_options = ['**lack*** of killer bees in cafeteria', 'other'])

            Path when answering "no" to first question:

            >>> i2 = s.gen_path_through_survey()
            >>> next(i2)  # Get first question
            Question('multiple_choice', question_name = \"""q0\""", question_text = \"""Do you like school?\""", question_options = ['yes', 'no'])
            >>> i2.send({"q0.answer": "no"})  # Answer "no" and get next question
            Question('multiple_choice', question_name = \"""q1\""", question_text = \"""Why not?\""", question_options = ['killer bees in cafeteria', 'other'])
        """
        return self._navigator.gen_path_through_survey()

    def dag(self, textify: bool = False) -> "DAG":
        """Return a Directed Acyclic Graph (DAG) representation of the survey flow.

        This method constructs a DAG that represents the possible paths through the survey,
        taking into account both skip logic and memory relationships. The DAG is useful
        for visualizing and analyzing the structure of the survey.

        Args:
            textify: If True, the DAG will use question names as nodes instead of indices.
                This makes the DAG more human-readable but less compact.

        Returns:
            DAG: A dictionary where keys are question indices (or names if textify=True)
                and values are sets of prerequisite questions. For example, {2: {0, 1}}
                means question 2 depends on questions 0 and 1.

        Examples:
            >>> s = Survey.example()
            >>> d = s.dag()
            >>> d
            {1: {0}, 2: {0}}

            With textify=True:

            >>> dag = s.dag(textify=True)
            >>> sorted([(k, sorted(list(v))) for k, v in dag.items()])
            [('q1', ['q0']), ('q2', ['q0'])]
        """
        from .dag import ConstructDAG

        return ConstructDAG(self).dag(textify)

    def rendering_dag(self, textify: bool = False) -> "DAG":
        """Return the DAG of what each question needs in order to be rendered.

        Differs from :meth:`dag` only in what a skip rule contributes. `dag` treats a
        skippable question as depending on every question before it, which describes
        the order it is reached in; here it depends only on the questions its skip
        expression reads. Ask this when questions are served together -- a page of a
        grouped survey -- and :meth:`dag` when you mean traversal order.

        Args:
            textify: If True, use question names as nodes instead of indices.

        Examples:
            >>> from edsl.questions import QuestionMultipleChoice
            >>> q0 = QuestionMultipleChoice(question_name="q0", question_text="?", question_options=["y", "n"])
            >>> q1 = QuestionMultipleChoice(question_name="q1", question_text="?", question_options=["y", "n"])
            >>> q2 = QuestionMultipleChoice(question_name="q2", question_text="?", question_options=["y", "n"])
            >>> s = Survey([q0, q1, q2]).add_skip_rule("q2", "{{ q0.answer }} == 'y'")
            >>> s.dag()[2] == {0, 1}
            True
            >>> s.rendering_dag()[2] == {0}
            True
        """
        from .dag import ConstructDAG

        return ConstructDAG(self).rendering_dag(textify)

    ###################
    # DUNDER METHODS
    ###################
    def __len__(self) -> int:
        """Return the number of questions in the survey.

        >>> s = Survey.example()
        >>> len(s)
        3
        """
        return len(self.questions)

    def _create_subsurvey(self, selected_questions: List["QuestionBase"]) -> "Survey":
        """Create a new Survey with the specified questions.

        This helper method creates a new Survey instance containing only the
        selected questions. The new survey inherits relevant attributes from
        the parent survey but gets fresh rule collections and memory plans
        appropriate for the subset of questions.

        :param selected_questions: List of question objects to include in the new survey
        :return: New Survey instance with the selected questions
        """
        # Create new survey with selected questions
        new_survey = Survey(questions=selected_questions)

        # Copy relevant attributes that make sense for a subsurvey
        if hasattr(self, "questions_to_randomize") and self.questions_to_randomize:
            # Only include randomization settings for questions that are in the subsurvey
            selected_names = {q.question_name for q in selected_questions}
            relevant_randomization = [
                name for name in self.questions_to_randomize if name in selected_names
            ]
            if relevant_randomization:
                new_survey.questions_to_randomize = relevant_randomization

        scale_policy = self.scale_direction_randomization
        if scale_policy is not None:
            relevant_scales = [
                name
                for name in scale_policy["questions"]
                if name in {q.question_name for q in selected_questions}
            ]
            if relevant_scales:
                scale_policy["questions"] = relevant_scales
                new_survey._validate_scale_direction_randomization(scale_policy)
                new_survey._scale_direction_randomization = scale_policy
        self._inherit_question_sampling(new_survey)
        self._inherit_question_order(new_survey)

        return new_survey

    def __getitem__(
        self, index: Union[int, str, slice, List[str]]
    ) -> Union["QuestionBase", "Survey"]:
        """Return question(s) or a new Survey based on the index type.

        :param index: The index of the question(s) to get. Can be:
            - int: return single question by position
            - str: return single question by name
            - slice: return new Survey with sliced questions
            - List[str]: return new Survey with questions selected by name

        Examples:
            >>> s = Survey.example()
            >>> s[0]  # Single question by index
            Question('multiple_choice', question_name = \"""q0\""", question_text = \"""Do you like school?\""", question_options = ['yes', 'no'])

            >>> sub = s[:2]  # First 2 questions as new Survey
            >>> len(sub) == 2
            True
            >>> sub.question_names == ['q0', 'q1']
            True

            >>> s['q0']  # Single question by name
            Question('multiple_choice', question_name = \"""q0\""", question_text = \"""Do you like school?\""", question_options = ['yes', 'no'])

            >>> sub2 = s[['q0', 'q2']]  # Questions by name list as new Survey
            >>> sub2.question_names == ['q0', 'q2']
            True
        """
        if isinstance(index, int):
            return self.questions[index]
        elif isinstance(index, str):
            # Return single question by name
            question_map = self.question_names_to_questions()
            if index not in question_map:
                raise KeyError(
                    f"Question '{index}' not found in survey. Available questions: {list(question_map.keys())}"
                )
            return question_map[index]
        elif isinstance(index, slice):
            # Return a new Survey with sliced questions
            selected_questions = self.questions[index]
            return self._create_subsurvey(selected_questions)
        elif isinstance(index, list) and all(isinstance(name, str) for name in index):
            # Return a new Survey with questions selected by name
            question_map = self.question_names_to_questions()
            selected_questions = []
            for name in index:
                if name not in question_map:
                    raise KeyError(
                        f"Question '{name}' not found in survey. Available questions: {list(question_map.keys())}"
                    )
                selected_questions.append(question_map[name])
            return self._create_subsurvey(selected_questions)
        else:
            raise TypeError(
                f"Survey indices must be int, str, slice, or List[str], not {type(index)}"
            )

    def select(self, *args, **kwargs) -> "Dataset":
        """Treat like a dataset.select()"""
        return self.info()[0][1].select(*args, **kwargs)

    def subset(self, *question_names: List[str]) -> "Survey":
        """Create a new Survey with questions selected by name."""
        if isinstance(question_names, str):
            question_names = [question_names]

        if not question_names:
            raise ValueError("At least one question name must be provided")

        kept_questions = [self.get(name) for name in question_names]
        assert all(kept_questions), f"Question(s) {question_names} not found in survey"
        new_survey = self._create_subsurvey(kept_questions)
        self._inherit_question_sampling(new_survey)
        self._inherit_question_order(new_survey)
        return new_survey

    def drop(self, *question_names) -> "Survey":
        """Create a new Survey with specified questions removed by name.

        This method creates a new Survey instance that contains all questions
        except those specified in the question_names parameter. It's the inverse
        of the select() method.

        Args:
            *question_names: Variable number of question names to remove from the survey.

        Returns:
            Survey: A new Survey instance with the specified questions removed.

        Raises:
            ValueError: If no question names are provided.
            KeyError: If any specified question name is not found in the survey.

        Examples:
            >>> s = Survey.example()
            >>> s.question_names
            ['q0', 'q1', 'q2']
            >>> s_dropped = s.drop('q1')
            >>> s_dropped.question_names
            ['q0', 'q2']
            >>> s_dropped2 = s.drop('q0', 'q2')
            >>> s_dropped2.question_names
            ['q1']
        """
        # Handle case where a single string is passed
        if isinstance(question_names, str):
            question_names = [question_names]

        if not question_names:
            raise ValueError("At least one question name must be provided")

        # Validate that all question names exist
        question_map = self.question_names_to_questions()
        for name in question_names:
            if name not in question_map:
                raise KeyError(
                    f"Question '{name}' not found in survey. Available questions: {list(question_map.keys())}"
                )

        # Get all questions except the ones to drop
        kept_questions = [
            q for q in self.questions if q.question_name not in question_names
        ]

        return self._create_subsurvey(kept_questions)

    def _eval_repr_(self) -> str:
        """Return an eval-able string representation of the survey.

        This representation can be used with eval() to recreate the Survey object.
        Used primarily for doctests and debugging.
        """
        if self.raw_passed_questions is None:
            questions_string = ", ".join([repr(q) for q in self.questions])
        else:
            questions_string = ", ".join(
                [repr(q) for q in self.raw_passed_questions or []]
            )
        return f"Survey(questions=[{questions_string}], memory_plan={self.memory_plan}, rule_collection={self.rule_collection}, question_groups={self.question_groups}, questions_to_randomize={self.questions_to_randomize})"

    def to_dataset(self):
        """Convert the survey to a Dataset with one row per question.

        Returns a tabular Dataset with columns for question_name,
        question_type, question_text, question_options, and skip_logic
        (when any non-default rules exist).
        """
        _, dataset = self.info()[0]
        return dataset

    def _summary_repr(self, max_text_preview: int = 60, max_items: int = 50) -> str:
        """Generate a summary representation of the Survey with Rich formatting.

        Args:
            max_text_preview: Maximum characters to show for question text previews
            max_items: Maximum number of items to show in lists before truncating
        """
        from .survey_repr import generate_summary_repr

        return generate_summary_repr(self, max_text_preview, max_items)

    def _summary(self) -> dict:
        return {
            "# questions": len(self),
            "question_name list": self.question_names,
        }

    def info(self) -> list:
        """Return display sections as (title, Dataset) pairs.

        Builds one section with a column per question field (using the
        actual field names from each question's ``to_dict()``).  Fields
        that don't apply to a given question are shown as blank strings.
        A ``skip_logic`` column is appended when any non-default rules
        exist.
        """
        from edsl.dataset import Dataset
        from collections import defaultdict, OrderedDict
        from .base import EndOfSurvey

        num_questions = len(self.questions)

        # Collect dicts and discover the union of all field names.
        q_dicts: list[dict] = []
        # Use ordered priority list so common fields come first.
        priority = [
            "question_name",
            "question_type",
            "question_text",
            "question_options",
        ]
        all_keys: OrderedDict[str, None] = OrderedDict()
        for key in priority:
            all_keys[key] = None

        for question in self.questions:
            d = question.to_dict(add_edsl_version=False)
            q_dicts.append(d)
            for key in d:
                if key not in all_keys:
                    all_keys[key] = None

        # Build column lists — blank string for missing / None values.
        columns: dict[str, list] = {k: [] for k in all_keys}
        for d in q_dicts:
            for key in all_keys:
                val = d.get(key)
                if val is None:
                    columns[key].append("")
                elif isinstance(val, list):
                    columns[key].append(", ".join(str(o) for o in val))
                elif isinstance(val, dict):
                    columns[key].append(", ".join(f"{k}: {v}" for k, v in val.items()))
                else:
                    columns[key].append(str(val))

        # Skip logic column (only if any rules exist).
        rules_by_q: dict[int, list] = defaultdict(list)
        for rule in self.rule_collection.non_default_rules:
            rules_by_q[rule.current_q].append(rule)

        if rules_by_q:
            skip_logic: list[str] = []
            for idx in range(num_questions):
                if idx in rules_by_q:
                    lines = []
                    for rule in rules_by_q[idx]:
                        if rule.next_q == EndOfSurvey or rule.next_q >= num_questions:
                            target = "END"
                        else:
                            target = self.questions[rule.next_q].question_name
                        lines.append(f"if {rule.expression} → {target}")
                    skip_logic.append("\n".join(lines))
                else:
                    skip_logic.append("")
            columns["skip_logic"] = skip_logic

        # Drop columns that are entirely blank.
        data = []
        for key, values in columns.items():
            if any(v != "" for v in values):
                data.append({key: values})

        return [("Questions", Dataset(data))]

    def tree(self, node_list: Optional[List[str]] = None):
        return self.to_scenario_list().tree(node_list=node_list)

    def table(self, *fields, tablefmt="rich") -> Table:
        return self.to_scenario_list().to_dataset().table(*fields, tablefmt=tablefmt)

    def codebook(self) -> Dict[str, str]:
        """Create a codebook for the survey, mapping question names to question text.

        >>> s = Survey.example()
        >>> s.codebook()
        {'q0': 'Do you like school?', 'q1': 'Why not?', 'q2': 'Why?'}
        """
        codebook = {}
        for question in self.questions:
            codebook[question.question_name] = question.question_text
        return codebook

    def rename(self, rename_dict: Dict[str, str]) -> "Survey":
        """Return a new Survey with the specified questions renamed.

        Args:
            rename_dict: Original question names mapped to their final names. Swaps
                and cycles are applied simultaneously. Rule references, piped answers,
                memory, and randomization settings follow the renamed questions.

        Returns:
            A new Survey instance with the renamed questions.

        Raises:
            ValueError: If any key in rename_dict does not correspond to an existing question name.

        Examples:
            >>> s = Survey.example()
            >>> s.question_names
            ['q0', 'q1', 'q2']
            >>> s_renamed = s.rename({'q0': 'likes_school', 'q1': 'reason_no'})
            >>> s_renamed.question_names
            ['likes_school', 'reason_no', 'q2']

            Attempting to rename a non-existent question raises an error:

            >>> s.rename({'q0': 'new_name', 'nonexistent': 'another_name'})
            Traceback (most recent call last):
            ...
            ValueError: The following question names in rename_dict do not exist in the survey: {'nonexistent'}
        """
        from .question_renamer import QuestionRenamer

        return QuestionRenamer.with_renamed_questions(self, rename_dict)

    def with_edited_question(
        self,
        question_name: str,
        field_name_new_values: dict,
        pop_fields: Optional[List[str]] = None,
    ) -> "Survey":
        """Return a new Survey with the specified question edited.

        This method creates a new Survey instance with the specified question edited.
        The new survey inherits relevant attributes from the parent survey but gets
        fresh rule collections and memory plans appropriate for the subset of questions.
        """
        new_survey = self.duplicate()
        question = new_survey.get(question_name)
        from ..questions import Question

        old_dict = question.to_dict(add_edsl_version=False)
        old_dict.update(field_name_new_values)
        for field_name in pop_fields or []:
            _ = old_dict.pop(field_name)
        new_question = Question(**old_dict)
        new_survey.questions[new_survey.questions.index(question)] = new_question
        return new_survey

    # Could add back, but work with Polly instead
    # def edit(self):
    #     import webbrowser
    #     import time

    #     info = self.push()
    #     print("Waiting for survey to be created on Coop...")
    #     time.sleep(5)
    #     url = f"https://chick.expectedparrot.com/edit/survey/{info['uuid']}"
    #     webbrowser.open(url)
    #     print(f"Survey opened in web editor: {url}")

    #     # Wait for user to confirm editing is complete
    #     while True:
    #         user_input = input("Is editing complete [y/n]: ").strip().lower()
    #         if user_input in ["y", "yes"]:
    #             print("Waiting for changes to sync...")
    #             time.sleep(5)
    #             # Pull the updated survey and update current object
    #             updated_survey = Survey.pull(info["uuid"])
    #             # Update the current object's attributes with the pulled survey
    #             self.__dict__.update(updated_survey.__dict__)
    #             print("Survey updated with changes from web editor.")
    #             break
    #         elif user_input in ["n", "no"]:
    #             print("Editing session ended. Survey remains unchanged.")
    #             break
    #         else:
    #             print("Please enter 'y' for yes or 'n' for no.")

    @classmethod
    def example(
        cls,
        params: bool = False,
        randomize: bool = False,
        include_instructions: bool = False,
        custom_instructions: Optional[str] = None,
    ) -> Survey:
        """Create an example survey for testing and demonstration purposes.

        This method creates a simple branching survey about school preferences.
        The default survey contains three questions with conditional logic:
        - If the user answers "yes" to liking school, they are asked why they like it
        - If the user answers "no", they are asked why they don't like it

        Args:
            params: If True, adds a fourth question that demonstrates parameter substitution
                by referencing the question text and answer from the first question.
            randomize: If True, adds a random UUID to the first question text to ensure
                uniqueness across multiple instances.
            include_instructions: If True, adds an instruction to the beginning of the survey.
            custom_instructions: Custom instruction text to use if include_instructions is True.
                Defaults to "Please pay attention!" if not provided.

        Returns:
            Survey: A configured example survey instance.

        Examples:
            Create a basic example survey:

            >>> s = Survey.example()
            >>> [q.question_text for q in s.questions]
            ['Do you like school?', 'Why not?', 'Why?']

            Create an example with parameter substitution:

            >>> s = Survey.example(params=True)
            >>> s.questions[3].question_text
            "To the question '{{ q0.question_text}}', you said '{{ q0.answer }}'. Do you still feel this way?"
        """
        from ..questions import QuestionMultipleChoice

        # Add random UUID to question text if randomization is requested
        addition = "" if not randomize else str(uuid4())

        # Create the basic questions
        q0 = QuestionMultipleChoice(
            question_text=f"Do you like school?{addition}",
            question_options=["yes", "no"],
            question_name="q0",
        )
        q1 = QuestionMultipleChoice(
            question_text="Why not?",
            question_options=["killer bees in cafeteria", "other"],
            question_name="q1",
        )
        q2 = QuestionMultipleChoice(
            question_text="Why?",
            question_options=["**lack*** of killer bees in cafeteria", "other"],
            question_name="q2",
        )

        # Add parameter demonstration question if requested
        if params:
            q3 = QuestionMultipleChoice(
                question_text="To the question '{{ q0.question_text}}', you said '{{ q0.answer }}'. Do you still feel this way?",
                question_options=["yes", "no"],
                question_name="q3",
            )
            s = cls(questions=[q0, q1, q2, q3])
            return s

        # Add instruction if requested
        if include_instructions:
            from edsl import Instruction

            custom_instructions = (
                custom_instructions if custom_instructions else "Please pay attention!"
            )

            i = Instruction(text=custom_instructions, name="attention")
            s = cls(questions=[i, q0, q1, q2])
            return s

        # Create the basic survey with branching logic
        s = cls(questions=[q0, q1, q2])
        s = s.add_rule(q0, "{{ q0.answer }}== 'yes'", q2)
        return s

    def get_job(self, model=None, agent=None, **kwargs):
        if model is None:
            from edsl.language_models.model import Model

            model = Model()

        from edsl.scenarios import Scenario

        s = Scenario(kwargs)

        if not agent:
            from edsl.agents import Agent

            agent = Agent()

        return self.by(s).by(agent).by(model)

    ###################
    # COOP METHODS
    ###################
    def humanize(
        self,
        human_survey_name: str = "New survey",
        survey_description: Optional[str] = None,
        survey_alias: Optional[str] = None,
        survey_visibility: Optional["VisibilityType"] = "private",
        humanize_schema: Optional[Dict[str, Any]] = None,
    ) -> dict:
        """
        Send the survey to Coop.

        Then, create a project on Coop so you can share the survey with human respondents.
        """
        from ..coop import Coop
        from ..scenarios import Scenario

        c = Coop()
        human_survey_details = c.create_human_survey(
            self,
            human_survey_name=human_survey_name,
            survey_description=survey_description,
            survey_alias=survey_alias,
            survey_visibility=survey_visibility,
            humanize_schema=humanize_schema,
        )
        return Scenario(human_survey_details)

    def preview(
        self,
        humanize_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        Returns a link to preview the humanize survey on Coop.
        """
        from ..coop import Coop

        c = Coop()
        return c.get_survey_preview_url(self, humanize_schema=humanize_schema)

    # Add export method delegations
    def css(self):
        """Return the default CSS style for the survey."""
        return self._exporter.css()

    # def get_description(self) -> str:
    #     """Return the description of the survey."""
    #     return self._exporter.get_description()

    # NEW PREFERRED METHOD NAMES
    def to_pdf(
        self,
        filename: Optional[str] = None,
        *,
        title: str = "Survey",
        humanize_schema: Optional[dict] = None,
        page_size: Optional[str] = None,
        collection_mode: Optional[str] = None,
        collection_instructions: Optional[str] = None,
        fillable: bool = False,
        card_logo=None,
    ) -> FileStore:
        """Print a local proof with best-effort routing hints (requires edsl[paper]).

        Choose proctor, self_upload or either for collection_mode. Override
        the printed directions with collection_instructions. Use
        Coop.create_paper_form on a human survey to enable scan collection.
        card_logo is an image file or bytes for a card's logo. Without it, a
        schema's card logo is fetched from your asset library.
        """
        import warnings

        from .paper import pdf_file, render_paper
        from .paper_card import load_card_logo

        chosen = {
            name: value
            for name, value in (
                ("page_size", page_size),
                ("collection_mode", collection_mode),
                ("collection_instructions", collection_instructions),
            )
            if value is not None
        }
        if chosen:
            humanize_schema = dict(humanize_schema or {})
            settings = humanize_schema.get("survey") or {}
            paper = dict(settings.get("paper") or {})
            paper["print_defaults"] = {**(paper.get("print_defaults") or {}), **chosen}
            humanize_schema["survey"] = {**settings, "paper": paper}
        data, layout = render_paper(
            self,
            title,
            humanize_schema=humanize_schema,
            fillable=fillable,
            card_logo=load_card_logo(humanize_schema, card_logo),
        )
        for warning in layout["warnings"]:
            warnings.warn(warning, UserWarning, stacklevel=2)
        return pdf_file(data, filename)

    def to_docx(
        self,
        filename: Optional[str] = None,
    ) -> FileStore:
        """Generate a docx document for the survey.

        This is the preferred alias for the deprecated ``docx`` method.
        """
        return self._exporter.docx(filename)

    @classmethod
    def from_docx(cls, source) -> "Survey":
        """Rebuild a Survey from the visible fields in a programming DOCX.

        ``source`` may be a path, file-like object, or FileStore. Question
        wording, options, settings, and supported navigation rules are read
        from the document body; no hidden copy of the original Survey is used.
        """
        from .survey_export import survey_from_docx

        return survey_from_docx(source)

    def to_html(
        self,
        scenario: Optional[dict] = None,
        filename: Optional[str] = None,
        return_link: bool = False,
        css: Optional[str] = None,
        cta: str = "Open HTML file",
        include_question_name: bool = False,
    ) -> FileStore:
        """Generate HTML representation of the survey.

        This is the preferred alias for the deprecated ``html`` method.
        """
        return self._exporter.html(
            scenario, filename, return_link, css, cta, include_question_name
        )

    def html(
        self,
        scenario: Optional[dict] = None,
        filename: Optional[str] = None,
        return_link: bool = False,
        css: Optional[str] = None,
        cta: str = "Open HTML file",
        include_question_name: bool = False,
    ) -> FileStore:
        """Generate HTML representation of the survey."""
        return self.to_html(
            scenario=scenario,
            filename=filename,
            return_link=return_link,
            css=css,
            cta=cta,
            include_question_name=include_question_name,
        )

    def to_offline_html(self, filename, *, survey_id=None, title=None):
        """Write a standalone fieldwork app."""
        from .offline.snapshot import export_html

        return export_html(self, filename, survey_id=survey_id, title=title)

    def to_markdown(
        self,
        *,
        style: str = "table",
        with_question_names: bool = False,
        with_question_types: bool = False,
        expand_options: bool = False,
    ) -> str:
        """Return the question table or a respondent-facing questionnaire with routing.

        The default table uses << >> for piping. The questionnaire preserves the
        authored templates, lists response options, and describes routing in survey order.
        Pass `expand_options=True` to list every dropdown choice in that style.

        >>> from edsl import QuestionFreeText, Survey
        >>> survey = Survey([QuestionFreeText(question_name="name", question_text="Your name?")])
        >>> print(survey.to_markdown(style="questionnaire"))
        # Survey
        <BLANKLINE>
        **1. “Your name?”**
        <BLANKLINE>
        *Free-text response*
        """
        if style == "questionnaire":
            from .survey_markdown import questionnaire

            return questionnaire(
                self,
                with_question_names=with_question_names,
                with_question_types=with_question_types,
                expand_options=expand_options,
            )
        if style != "table":
            raise ValueError("Markdown style must be 'table' or 'questionnaire'.")
        if with_question_names or with_question_types or expand_options:
            raise ValueError("Display options apply to the questionnaire style.")
        text = self.table().to_markdown_table()
        # Replace Jinja2 braces with << >> to indicate piping
        text = re.sub(r"\{\{", "<<", text)
        text = re.sub(r"\}\}", ">>", text)
        return text

    # Deprecated aliases – keep for backward compatibility
    def docx(
        self,
        filename: Optional[str] = None,
    ) -> FileStore:
        """DEPRECATED: Use :py:meth:`to_docx` instead."""
        import warnings

        warnings.warn(
            "Survey.docx is deprecated and will be removed in a future release. Use Survey.to_docx instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.to_docx(filename)

    def show(self):
        """Display the survey in a rich format."""
        return self._exporter.show()

    def to_scenario_list(
        self,
        questions_only: bool = True,
        rename=False,
        remove_jinja2_syntax: bool = False,
    ) -> "ScenarioList":
        """Convert the survey to a scenario list.

        Args:
            questions_only: If True, only include questions (not instructions).
            rename: If True, rename keys for display (e.g., 'question_name' to 'identifier').
            remove_jinja2_syntax: If True, remove Jinja2 template syntax ({{ }}) from question text.

        Returns:
            ScenarioList: A scenario list containing survey data.
        """
        return self._exporter.to_scenario_list(
            questions_only, rename, remove_jinja2_syntax
        )

    def code(self, filename: str = "", survey_var_name: str = "survey") -> list[str]:
        """Create the Python code representation of a survey."""
        return self._exporter.code(filename, survey_var_name)

    # def latex(
    #     self,
    #     filename: Optional[str] = None,
    #     include_question_name: bool = False,
    #     standalone: bool = True,
    # ) -> "FileStore":
    #     """Generate a LaTeX (.tex) representation of the survey.

    #     Parameters
    #     ----------
    #     filename : Optional[str]
    #         The filename to write to. If not provided, a temporary file is created
    #         in the current working directory with a ``.tex`` suffix.
    #     include_question_name : bool
    #         If True, includes the internal ``question_name`` of each question. Default False.
    #     standalone : bool
    #         If True, the LaTeX file is standalone. Default True.
    #     """
    #     return self._exporter.latex(filename, include_question_name, standalone)

    def copy(self) -> "Survey":
        """Create a deep copy of the survey using serialization.

        This method creates a completely independent copy of the survey by serializing
        and then deserializing it. This ensures all components are properly copied
        and maintains consistency with the survey's serialization format.

        Returns:
            Survey: A new Survey instance that is a deep copy of the original.

        Examples:
            >>> s = Survey.example()
            >>> s2 = s.copy()
            >>> s == s2
            True
            >>> s is s2
            False
            >>> s.questions[0] is s2.questions[0]
            False
        """
        return Survey.from_dict(self.to_dict())

    def with_renamed_question(self, old_name: str, new_name: str) -> "Survey":
        """Return a new survey with a question renamed and all references updated.

        This method creates a new survey with the specified question renamed. It also
        updates all references to the old question name in:
        - Rules and expressions (both old format 'q1' and new format '{{ q1.answer }}')
        - Memory plans (focal questions and prior questions)
        - Question text piping (e.g., {{ old_name.answer }})
        - Question options that use piping
        - Instructions that reference the question
        - Question groups (keys only, not ranges since those use indices)

        Args:
            old_name: The current name of the question to rename
            new_name: The new name for the question

        Returns:
            Survey: A new survey with the question renamed and all references updated

        Raises:
            SurveyError: If old_name doesn't exist, new_name already exists, or new_name is invalid

        Examples:
            >>> s = Survey.example()  # doctest: +SKIP
            >>> s_renamed = s.with_renamed_question("q0", "school_preference")  # doctest: +SKIP
            >>> s_renamed.get("school_preference").question_name  # doctest: +SKIP
            'school_preference'

            >>> # Rules are also updated
            >>> s_renamed.show_rules()  # doctest: +SKIP
        """
        from .question_renamer import QuestionRenamer

        return QuestionRenamer.with_renamed_question(self, old_name, new_name)

    # @classmethod
    # def generate_from_topic(
    #     cls,
    #     topic: str,
    #     n_questions: int = 5,
    #     model: Optional["LanguageModel"] = None,
    #     scenario_keys: Optional[List[str]] = None,
    #     verbose: bool = True,
    # ) -> "Survey":
    #     """Generate a survey from a topic using an LLM.

    #     This method uses a language model to generate a well-balanced survey
    #     for the given topic with the specified number of questions.

    #     Args:
    #         topic: The topic to generate questions about
    #         n_questions: Number of questions to generate (default: 5)
    #         model: Language model to use for generation. If None, uses default model.
    #         scenario_keys: Optional list of scenario keys to include in question texts.
    #                       Each key will be added as {{ scenario.<key> }} in the questions.
    #         verbose: Whether to show the underlying survey generation process (default: True)

    #     Returns:
    #         Survey: A new Survey instance with generated questions

    #     Examples:
    #         >>> survey = Survey.generate_from_topic("workplace satisfaction", n_questions=3)  # doctest: +SKIP
    #         >>> survey = Survey.generate_from_topic("product feedback", scenario_keys=["product_name", "version"])  # doctest: +SKIP
    #         >>> survey = Survey.generate_from_topic("feedback", verbose=False)  # doctest: +SKIP
    #     """
    #     from .survey_generator import SurveyGenerator

    #     return SurveyGenerator.generate_from_topic(
    #         cls, topic, n_questions, model, scenario_keys, verbose
    #     )

    # @classmethod
    # def generate_from_questions(
    #     cls,
    #     question_texts: List[str],
    #     question_types: Optional[List[str]] = None,
    #     question_names: Optional[List[str]] = None,
    #     model: Optional["LanguageModel"] = None,
    #     scenario_keys: Optional[List[str]] = None,
    #     verbose: bool = True,
    # ) -> "Survey":
    #     """Generate a survey from a list of question texts.

    #     This method takes a list of question texts and optionally infers question types
    #     and generates question names using an LLM.

    #     Args:
    #         question_texts: List of question text strings
    #         question_types: Optional list of question types corresponding to each text.
    #                       If None, types will be inferred by the model.
    #         question_names: Optional list of question names. If None, names will be generated.
    #         model: Language model to use for inference. If None, uses default model.
    #         scenario_keys: Optional list of scenario keys to include in question texts.
    #                       Each key will be added as {{ scenario.<key> }} in the questions.
    #         verbose: Whether to show the underlying survey generation process (default: True)

    #     Returns:
    #         Survey: A new Survey instance with the questions

    #     Examples:
    #         >>> texts = ["How satisfied are you?", "What is your age?"]
    #         >>> survey = Survey.generate_from_questions(texts)  # doctest: +SKIP
    #         >>> types = ["LinearScale", "Numerical"]
    #         >>> names = ["satisfaction", "age"]
    #         >>> survey = Survey.generate_from_questions(texts, types, names)  # doctest: +SKIP
    #         >>> survey = Survey.generate_from_questions(texts, scenario_keys=["product_name"])  # doctest: +SKIP
    #         >>> survey = Survey.generate_from_questions(texts, verbose=False)  # doctest: +SKIP
    #     """
    #     from .survey_generator import SurveyGenerator

    #     return SurveyGenerator.generate_from_questions(
    #         cls,
    #         question_texts,
    #         question_types,
    #         question_names,
    #         model,
    #         scenario_keys,
    #         verbose,
    #     )

    # @property
    # def vibe(self) -> "SurveyVibeAccessor":
    #     """Access vibe-based survey editing methods.

    #     Returns a SurveyVibeAccessor that provides natural language methods
    #     for editing, adding questions, and describing the survey.

    #     Returns:
    #         SurveyVibeAccessor: Accessor for vibe methods

    #     Examples:
    #         >>> survey = Survey.from_vibes("Customer satisfaction")  # doctest: +SKIP
    #         >>> survey.vibe.edit("Translate to Spanish")  # doctest: +SKIP
    #         >>> survey.vibe.add("Add age question")  # doctest: +SKIP
    #         >>> survey.vibe.describe()  # doctest: +SKIP
    #     """
    #     from .vibes.vibe_accessor import SurveyVibeAccessor

    #     return SurveyVibeAccessor(self)

    # @classmethod
    # @with_spinner("Generating survey from description...")
    # def from_vibes(
    #     cls,
    #     description: str,
    #     *,
    #     num_questions: Optional[int] = None,
    #     model: str = "gpt-4o",
    #     temperature: float = 0.7,
    #     remote: bool = False,
    # ) -> "Survey":
    #     """Generate a survey from a natural language description.

    #     This method uses an LLM to generate a complete survey based on a description
    #     of what the survey should cover. It can execute in two modes:
    #     - Local: Uses your OPENAI_API_KEY to generate surveys locally
    #     - Remote: Delegates to a FastAPI server (used when no key or remote=True)

    #     The method automatically determines which mode to use:
    #     1. If remote=True, always use remote generation
    #     2. If OPENAI_API_KEY is not set, automatically use remote generation
    #     3. Otherwise, use local generation

    #     Args:
    #         description: Natural language description of the survey topic.
    #             Examples:
    #             - "Survey about a new consumer brand of vitamin water"
    #             - "Customer satisfaction survey for a restaurant"
    #             - "Employee engagement survey"
    #         num_questions: Optional number of questions to generate. If not provided,
    #             the LLM will decide based on the topic (typically 5-10).
    #         model: OpenAI model to use for generation (default: "gpt-4o")
    #         temperature: Temperature for generation (default: 0.7)
    #         remote: Force remote generation even if OPENAI_API_KEY is available
    #             (default: False)

    #     Returns:
    #         Survey: A new Survey instance with the generated questions

    #     Examples:
    #         Basic usage (automatically chooses local/remote based on API key):

    #         >>> survey = Survey.from_vibes("Survey about a new consumer brand of vitamin water")  # doctest: +SKIP

    #         Force remote generation:

    #         >>> survey = Survey.from_vibes("Employee engagement survey", remote=True)  # doctest: +SKIP

    #         With specific number of questions:

    #         >>> survey = Survey.from_vibes("Employee engagement survey", num_questions=8)  # doctest: +SKIP

    #         Using a different model:

    #         >>> survey = Survey.from_vibes(
    #         ...     "Customer satisfaction for a restaurant",
    #         ...     model="gpt-4",
    #         ...     temperature=0.5
    #         ... )  # doctest: +SKIP

    #     Notes:
    #         - Local mode requires OPENAI_API_KEY environment variable to be set
    #         - Remote mode requires EXPECTED_PARROT_API_KEY and network access to server
    #         - If no OPENAI_API_KEY is available, automatically uses remote generation
    #         - The generator will select from available question types: free_text,
    #           multiple_choice, checkbox, numerical, likert_five, linear_scale,
    #           yes_no, rank, budget, list, matrix
    #         - Questions are automatically given appropriate names and options
    #     """
    #     from .vibes.vibes_dispatcher import default_dispatcher

    #     return default_dispatcher.dispatch(
    #         target="survey",
    #         method="from_vibes",
    #         survey_cls=cls,
    #         description=description,
    #         num_questions=num_questions,
    #         model=model,
    #         temperature=temperature,
    #         remote=remote,
    #     )

    # @classmethod
    # def _infer_question_types(
    #     cls, question_data: List[Dict[str, Any]], model: "LanguageModel"
    # ) -> List[Dict[str, Any]]:
    #     """Infer question types for question data using an LLM."""
    #     from .survey_generator import SurveyGenerator

    #     return SurveyGenerator._infer_question_types(question_data, model)

    @classmethod
    def _create_question_from_dict(
        cls, data: Dict[str, Any], default_name: str
    ) -> "QuestionBase":
        """Create a question object from a dictionary."""
        from .survey_generator import SurveyGenerator

        return SurveyGenerator._create_question_from_dict(data, default_name)

    @classmethod
    def _trace_callers(
        cls,
        method_name: str,
        *,
        exclude_dirs: Optional[List[str]] = None,
    ) -> Dict[str, List[str]]:
        """Find files outside ``surveys/`` that call a Survey method.

        Parameters
        ----------
        method_name : str
            Name of the method to search for (e.g. ``"add_question"``).
        exclude_dirs : list[str], optional
            Directory *names* (relative to the ``edsl`` package root) to
            exclude from the search.  Defaults to ``["surveys"]``.

        Returns
        -------
        dict
            Mapping of file paths to lists of matching lines.
        """
        import subprocess

        if exclude_dirs is None:
            exclude_dirs = ["surveys"]

        edsl_root = Path(__file__).resolve().parent.parent  # edsl/

        pattern = rf"\.{method_name}\s*\("
        cmd = [
            "grep",
            "-rn",
            "-E",
            pattern,
            "--include=*.py",
        ]
        for d in exclude_dirs:
            cmd.extend(["--exclude-dir", d])
        cmd.append(str(edsl_root))

        result = subprocess.run(cmd, capture_output=True, text=True)
        hits: Dict[str, List[str]] = {}
        for line in result.stdout.splitlines():
            # lines look like /path/to/file.py:123:  some code
            parts = line.split(":", 2)
            if len(parts) >= 3:
                filepath, lineno, text = parts[0], parts[1], parts[2]
                rel = str(Path(filepath).relative_to(edsl_root))
                hits.setdefault(rel, []).append(f"{lineno}:{text}")
        return hits

    @classmethod
    def _trace_all_callers(
        cls,
        *,
        exclude_dirs: Optional[List[str]] = None,
        include_private: bool = False,
    ) -> Dict[str, Dict[str, List[str]]]:
        """Run :meth:`_trace_callers` for every method on ``Survey``.

        Parameters
        ----------
        exclude_dirs : list[str], optional
            Passed through to :meth:`_trace_callers`.
        include_private : bool
            If *False* (default), skip methods whose names start with ``_``.

        Returns
        -------
        dict
            ``{method_name: {file: [lines]}}`` for methods that have at least
            one external caller.
        """
        results: Dict[str, Dict[str, List[str]]] = {}
        for name in sorted(dir(cls)):
            if not include_private and name.startswith("_"):
                continue
            if not callable(getattr(cls, name, None)):
                continue
            hits = cls._trace_callers(name, exclude_dirs=exclude_dirs)
            if hits:
                results[name] = hits
        return results


def main():
    """Run the example survey."""

    def example_survey():
        """Return an example survey."""
        from edsl import QuestionMultipleChoice, QuestionList, QuestionNumerical, Survey

        q0 = QuestionMultipleChoice(
            question_name="q0",
            question_text="What is the capital of France?",
            question_options=["London", "Paris", "Rome", "Boston", "I don't know"],
        )
        q1 = QuestionList(
            question_name="q1",
            question_text="Name some cities in France.",
            max_list_items=5,
        )
        q2 = QuestionNumerical(
            question_name="q2",
            question_text="What is the population of {{ q0.answer }}?",
        )
        s = Survey(questions=[q0, q1, q2])
        s = s.add_rule(q0, "q0 == 'Paris'", q2)
        return s

    s = example_survey()
    survey_dict = s.to_dict()
    s2 = Survey.from_dict(survey_dict)
    results = s2.run()
    print(results)


if __name__ == "__main__":
    import doctest

    # doctest.testmod(optionflags=doctest.ELLIPSIS | doctest.SKIP)
    doctest.testmod(optionflags=doctest.ELLIPSIS)
