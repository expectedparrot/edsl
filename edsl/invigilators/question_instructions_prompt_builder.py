from typing import Dict, Set, Any, Union, TYPE_CHECKING
from warnings import warn
import logging
from copy import copy
import time as _time
import threading

from .prompt_constructor import PromptConstructor
from .prompt_file_references import FileAnswerPlaceholder, PromptFileReferences

# Thread-safe timing accumulators for build() sub-steps
_build_timing_lock = threading.Lock()
_build_timing_accum = {
    "create_base_prompt": 0.0,
    "enrich_options": 0.0,
    "render_prompt": 0.0,
    "render_prompt__build_dict": 0.0,
    "render_prompt__prompt_render": 0.0,
    "validate_template": 0.0,
    "append_survey_instr": 0.0,
    "call_count": 0,
}


def reset_build_timings():
    with _build_timing_lock:
        for k in _build_timing_accum:
            _build_timing_accum[k] = (
                0.0 if isinstance(_build_timing_accum[k], float) else 0
            )


def get_build_timings() -> dict:
    with _build_timing_lock:
        return dict(_build_timing_accum)


if TYPE_CHECKING:
    from ..language_models import Model
    from ..surveys import Survey
    from ..questions import QuestionBase
    from ..scenarios import Scenario
    from ..agents import Agent
    from ..prompts import Prompt


from .question_template_replacements_builder import (
    QuestionTemplateReplacementsBuilder as QTRB,
)


class QuestionInstructionPromptBuilder:
    """Handles the construction and rendering of question instructions."""

    @classmethod
    def from_prompt_constructor(cls, prompt_constructor: "PromptConstructor"):
        model = prompt_constructor.model
        survey = prompt_constructor.survey
        question = prompt_constructor.question
        scenario = prompt_constructor.scenario
        prior_answers_dict = prompt_constructor.prior_answers_dict()
        agent = prompt_constructor.agent

        instance = cls(
            prompt_constructor,
            model,
            survey,
            question,
            scenario,
            prior_answers_dict,
            agent,
        )

        return instance

    def __init__(
        self,
        prompt_constructor: "PromptConstructor",
        model: "Model",
        survey: "Survey",
        question: "QuestionBase",
        scenario: "Scenario",
        prior_answers_dict: Dict[str, Any],
        agent: "Agent",
    ):
        self.qtrb = QTRB(scenario, question, prior_answers_dict, agent)
        self.model = model
        self.survey = survey
        self.question = question
        self.agent = agent
        self.scenario = scenario
        self.prior_answers_dict = prior_answers_dict
        self.captured_variables = {}
        self.rendered_files = {}

    def build(self) -> "Prompt":
        """Builds the complete question instructions prompt with all necessary components.

        Returns:
            Prompt: The fully rendered question instructions to be send to the Language Model

        >>> from edsl import QuestionMultipleChoice
        >>> from edsl import Survey
        >>> q = Survey.example().questions[0]
        >>> from edsl import Model
        >>> class FakePromptConstructor:
        ...     def __init__(self, scenario, question, agent):
        ...         self.scenario = scenario
        ...         self.question = question
        ...         self.agent = agent
        ...         self.model = Model('test')
        ...         self.survey = Survey.example()
        ...     scenario = {"file1": "file1"}
        ...     question = q
        ...     agent = "agent"
        ...     def prior_answers_dict(self):
        ...         return {'q0': 'q0'}
        >>> mpc = FakePromptConstructor(
        ...     scenario={"file1": "file1"},
        ...     question=q,
        ...     agent="agent"
        ... )
        >>> qipb = QuestionInstructionPromptBuilder.from_prompt_constructor(mpc)
        >>> qipb.build()
        Prompt(text=\"""
        Do you like school?
        <BLANKLINE>
        <BLANKLINE>
        yes
        <BLANKLINE>
        no
        <BLANKLINE>
        <BLANKLINE>
        Only 1 option may be selected.
        <BLANKLINE>
        Respond only with a string corresponding to one of the options.
        <BLANKLINE>
        <BLANKLINE>
        After the answer, you can put a comment explaining why you chose that option on the next line.
        \""")
        """
        # Create base prompt
        _t0 = _time.time()
        if self.question.question_type == "drawing":
            # Resolve bounds and reference points once for both prompt and validation.
            # The text keeps its templates so file references still attach.
            replacements = self.qtrb.build_replacement_dict(self.question.data)
            self.question = self.question.resolve_geometry(replacements)
        base_prompt = self._create_base_prompt()
        _t1 = _time.time()

        # Option templates are rendered before the outer question prompt.
        # Keep their literal fragments protected until both stages finish.
        from ..utilities.verbatim import CONTEXT_KEY, VerbatimFragments

        fragments = VerbatimFragments()
        enriched_prompt = self._enrich_with_question_options(
            prompt_data=base_prompt,
            scenario=self.scenario,
            prior_answers_dict={**self.prior_answers_dict, CONTEXT_KEY: fragments},
        )
        self.ordered_items = enriched_prompt["data"].get("question_items")
        self.fragments = fragments
        _t2 = _time.time()

        # Render prompt
        files = PromptFileReferences()
        rendered_prompt = self._render_prompt(enriched_prompt, fragments, files)
        _t3 = _time.time()

        # Validate template variables
        self._validate_template_variables(rendered_prompt)
        # Expand literal files only after all template processing and validation.
        rendered_prompt, self.rendered_files = files.resolve(rendered_prompt)
        self.captured_variables.update(rendered_prompt.captured_variables or {})
        _t4 = _time.time()

        # Append survey instructions
        final_prompt = self._append_survey_instructions(rendered_prompt)
        _t5 = _time.time()
        with _build_timing_lock:
            _build_timing_accum["create_base_prompt"] += _t1 - _t0
            _build_timing_accum["enrich_options"] += _t2 - _t1
            _build_timing_accum["render_prompt"] += _t3 - _t2
            _build_timing_accum["validate_template"] += _t4 - _t3
            _build_timing_accum["append_survey_instr"] += _t5 - _t4
            _build_timing_accum["call_count"] += 1

        return final_prompt

    def render_question(self) -> dict:
        """Render the answer schema using the matrix rows selected by build()."""
        question = self.question
        if question.question_type == "drawing":
            return question.to_dict(add_edsl_version=False)
        if self.ordered_items is not None:
            # The survey question can be shared across interviews.
            question = copy(question)
            question.question_items = self.ordered_items
        replacements = self.qtrb.build_replacement_dict(question.data)
        rendered = question.render(replacements, return_dict=True)
        return self.fragments.restore(rendered)

    def _create_base_prompt(self) -> Dict[str, Union["Prompt", Dict[str, Any]]]:
        """Creates the initial prompt with basic question data.

        The data are, e.g., the question name, question text, question options, etc.

        >>> from edsl import QuestionMultipleChoice
        >>> QuestionMultipleChoice.example().data.copy()
        {'question_name': 'how_feeling', 'question_text': 'How are you?', 'question_options': ['Good', 'Great', 'OK', 'Bad'], 'include_comment': False}

        Returns:
            Dict[str, Union[Prompt, Dict[str, Any]]]: Base question data with prompt and data fields
        """
        from ..prompts import Prompt

        question = self.question
        if question.question_type == "free_text" and getattr(question, "numeric_range", None):
            # Resolve only the switch here. Prompt text, prior answers and
            # FileStores must still go through the normal rendering path.
            switch = question.numeric_range.get("enabled", "True")
            if switch.startswith("{{"):
                from ..questions.question_base_gen_mixin import TemplateRenderer

                replacements = self.qtrb.build_replacement_dict(question.data)
                enabled = TemplateRenderer().render_string(switch, replacements)
                if enabled not in ("True", "False"):
                    raise ValueError("Numeric text range must resolve to True or False")
                question = copy(question)
                question._numeric_range = dict(question.numeric_range, enabled=enabled)
        return {
            "prompt": Prompt(question.get_instructions(model=self.model.model)),
            "data": question.data.copy(),
        }

    @staticmethod
    def _process_question_options(
        question_data: Dict, scenario: "Scenario", prior_answers_dict: Dict
    ) -> Dict:
        """Processes and replaces question options in the question data if they exist.

        The question_options could be intended to be replaced with data from a scenario or prior answers.

        >>> question_data = {'question_name': 'q0', 'question_text': 'Do you like school?', 'question_options': '{{ scenario.options }}'}
        >>> scenario = {"options": ["yes", "no"]}
        >>> prior_answers_dict = {}
        >>> QuestionInstructionPromptBuilder._process_question_options(question_data, scenario, prior_answers_dict)
        {'question_name': 'q0', 'question_text': 'Do you like school?', 'question_options': ['yes', 'no']}

        Args:
            question_data: Dictionary containing question data
            scenario: Scenario object
            prior_answers_dict: Dictionary of prior answers

        Returns:
            Dict: Question data with processed question options
        """
        if "question_items" in question_data:
            from .question_item_processor import QuestionItemProcessor

            question_items = QuestionItemProcessor(
                scenario, prior_answers_dict
            ).get_question_items(question_data=question_data)
            question_data["question_items"] = question_items

        if "question_options" in question_data:
            from .question_option_processor import QuestionOptionProcessor

            question_options = QuestionOptionProcessor(
                scenario, prior_answers_dict
            ).get_question_options(question_data=question_data)
            question_data["question_options"] = question_options
        if isinstance(question_data.get("prices"), str):
            from .question_attribute_processor import QuestionAttributeProcessor

            prices = QuestionAttributeProcessor(
                scenario, prior_answers_dict
            )._render_template_to_native_value(question_data["prices"])
            if isinstance(prices, tuple):
                prices = list(prices)
            if not isinstance(prices, list):
                from .exceptions import InvigilatorValueError

                raise InvigilatorValueError(
                    "QuestionDemand prices must resolve to a list of numbers."
                )
            try:
                question_data["prices"] = [float(price) for price in prices]
            except (TypeError, ValueError) as exc:
                from .exceptions import InvigilatorValueError

                raise InvigilatorValueError(
                    "QuestionDemand prices must resolve to a list of numbers."
                ) from exc
        if "min_value" in question_data and question_data["min_value"] is not None:
            from .question_numerical_processor import QuestionNumericalProcessor

            question_min_value = QuestionNumericalProcessor(
                scenario, prior_answers_dict
            ).get_question_numerical_value(question_data=question_data, key="min_value")
            question_data["min_value"] = question_min_value
        if "max_value" in question_data and question_data["max_value"] is not None:
            from .question_numerical_processor import QuestionNumericalProcessor

            question_max_value = QuestionNumericalProcessor(
                scenario, prior_answers_dict
            ).get_question_numerical_value(question_data=question_data, key="max_value")
            question_data["max_value"] = question_max_value

        return question_data

    def _enrich_with_question_options(
        self, prompt_data: Dict, scenario: "Scenario", prior_answers_dict: Dict
    ) -> Dict:
        """Enriches the prompt data with processed question options if they exist.

        Args:
            prompt_data: Dictionary containing prompt and question data
            scenario: Scenario object
            prior_answers_dict: Dictionary of prior answers

        Returns:
            Dict: Enriched prompt data
        """
        item_seed = getattr(self.question, "_item_randomization_seed", None)
        if item_seed is not None:
            prompt_data["data"]["item_randomization_seed"] = item_seed

        prompt_data["data"] = (
            QuestionInstructionPromptBuilder._process_question_options(
                prompt_data["data"], scenario, prior_answers_dict
            )
        )

        return prompt_data

    def _render_prompt(self, prompt_data: Dict, fragments, files) -> "Prompt":
        """Renders the prompt using the replacement dictionary.

        Args:
            prompt_data: Dictionary containing prompt and question data

        Returns:
            Prompt: Rendered instructions
        """
        # Build replacement dict
        _t0 = _time.time()
        scenario_refs = {
            key: files.scenario_reference(key, self.scenario[key])
            for key in self.qtrb.question_file_keys()
        }
        replacement_dict = self.qtrb.build_replacement_dict(
            prompt_data["data"], file_references=scenario_refs
        )
        for name, question in self.prior_answers_dict.items():
            answer = getattr(question, "answer", None)
            if isinstance(answer, FileAnswerPlaceholder):
                local = copy(question)
                local.answer = FileAnswerPlaceholder(name, answer._files, files)
                replacement_dict[name] = local
        _t1 = _time.time()

        # Render with dict
        if fragments is not None:
            from ..utilities.verbatim import CONTEXT_KEY

            replacement_dict[CONTEXT_KEY] = fragments
        rendered_prompt = prompt_data["prompt"].render(replacement_dict)
        _t2 = _time.time()

        with _build_timing_lock:
            _build_timing_accum["render_prompt__build_dict"] += _t1 - _t0
            _build_timing_accum["render_prompt__prompt_render"] += _t2 - _t1

        return rendered_prompt

    def _validate_template_variables(self, rendered_prompt: "Prompt") -> None:
        """Validates that all template variables have been properly replaced.

        Args:
            rendered_prompt: The rendered prompt to validate

        Warns:
            If any template variables remain undefined
        """
        undefined_vars = rendered_prompt.undefined_template_variables({})

        # Check for question names in undefined variables
        self._check_question_names_in_undefined_vars(undefined_vars)

        # Warn about any remaining undefined variables
        if undefined_vars:
            warn(f"Question instructions still has variables: {undefined_vars}.")

    def _check_question_names_in_undefined_vars(self, undefined_vars: Set[str]) -> None:
        """Checks if any undefined variables match question names in the survey.

        Args:
            undefined_vars: Set of undefined template variables
        """
        if not undefined_vars:
            return
        question_names_set = set(self.survey.question_names)
        for var in set(undefined_vars) & question_names_set:
            logging.warning(
                f"Question name found in undefined_template_variables: {var}"
            )

    def _append_survey_instructions(self, rendered_prompt: "Prompt") -> "Prompt":
        """Appends any relevant survey instructions to the rendered prompt.

        Args:
            rendered_prompt: The rendered prompt to append instructions to

        Returns:
            Prompt: Final prompt with survey instructions
        """
        from ..prompts import Prompt

        relevant_instructions = self.survey._relevant_instructions(
            self.question.question_name
        )

        if not relevant_instructions:
            return rendered_prompt

        preamble = Prompt(text="")
        for instruction in relevant_instructions:
            preamble += instruction.preamble + "\n" + instruction.text + "\n"

        return preamble + "\n" + rendered_prompt


if __name__ == "__main__":
    import doctest

    doctest.testmod()
