"""The Jobs module is the core orchestration component of the EDSL framework.

It provides functionality to define, configure, and execute computational jobs that
involve multiple agents, scenarios, models, and a survey. Jobs are the primary way
that users run large-scale experiments or simulations in EDSL.

"""

from __future__ import annotations
import html as html_module
import json
from importlib import import_module
from pathlib import Path
from typing import (
    Optional,
    Union,
    Any,
    Dict,
    Literal,
    Sequence,
    Generator,
    Tuple,
    TYPE_CHECKING,
)

from edsl.utilities.object_markdown import MarkdownPreviewMixin
from ..base import Base
from ..utilities import remove_edsl_version
from ..logger import get_logger

# from ..scenarios import Scenario, ScenarioList
# from ..surveys import Survey

from .exceptions import JobsValueError, JobsImplementationError
from .jobs_git import JobsGitDescriptor
from .jobs_pricing_estimation import JobsPrompts
from .remote_inference import JobsRemoteInferenceHandler
from .jobs_checks import JobsChecks
from .data_structures import RunEnvironment, RunParameters, RunConfig
from .check_survey_scenario_compatibility import CheckSurveyScenarioCompatibility
from .decorators import with_config
from ..coop.exceptions import CoopServerResponseError
from .cost_estimation import JobCostEstimator, JobCostEstimate, TokenOverride


def get_bucket_collection():
    """Get the BucketCollection class from the buckets module.

    Returns
    -------
        The BucketCollection class.

    """
    buckets_module = import_module("edsl.buckets")
    return buckets_module.BucketCollection


def get_interview():
    """Get the Interview class from the interviews module.

    Returns
    -------
        The Interview class.

    """
    interviews_module = import_module("edsl.interviews.interview")
    return interviews_module.Interview


if TYPE_CHECKING:
    from ..agents import Agent
    from ..agents import AgentList
    from ..coop.coop_humanize_notifications import DeliveryMap
    from ..language_models import LanguageModel
    from ..scenarios import Scenario, ScenarioList
    from ..surveys import Survey
    from ..results import Results
    from ..dataset import Dataset
    from ..language_models import ModelList
    from ..questions import QuestionBase as Question
    from ..caching import Cache
    from ..key_management import KeyLookup
    from ..buckets import BucketCollection
    from ..interviews.interview import Interview

VisibilityType = Literal["private", "public", "unlisted"]

# Post-run result transforms allowed to REPLAY from a deserialized Jobs
# (_post_run_methods). Mirrors the recording allowlist plus the builtin->dunder
# conversions. Methods that touch the filesystem/network are blocked on replay
# even if present here, so a stored job cannot write files or exfiltrate.
_POST_RUN_ALLOWED_METHODS = frozenset(
    {
        "to_pandas",
        "to_dict",
        "to_csv",
        "to_json",
        "to_list",
        "select",
        "filter",
        "sort_values",
        "head",
        "tail",
        "groupby",
        "pivot",
        "melt",
        "drop",
        "rename",
        "to_scenario_list",
        "to_agent_list",
        "to_survey",
        "concatenate",
        "collapse",
        "expand",
        "first",
        "last",
        "len",
        "str",
        "repr",
        "bool",
        "int",
        "float",
        "hash",
        "iter",
        "next",
        "reversed",
    }
)
_POST_RUN_DISALLOWED_METHODS = frozenset(
    {"to_csv", "to_json", "to_excel", "to_docx", "to_sqlite", "to_pdf", "save", "push"}
)


class Jobs(MarkdownPreviewMixin, Base):
    """A collection of agents, scenarios, models, and a survey that orchestrates interviews.

    The Jobs class is the central component for running large-scale experiments or simulations
    in EDSL. It manages the execution of interviews where agents interact with surveys through
    language models, possibly in different scenarios.

    Key responsibilities:
    1. Managing collections of agents, scenarios, and models
    2. Configuring execution parameters (caching, API keys, etc.)
    3. Managing parallel execution of interviews
    4. Handling remote cache and inference capabilities
    5. Collecting and organizing results

    A typical workflow involves:
    1. Creating a survey with questions
    2. Creating a Jobs instance with that survey
    3. Adding agents, scenarios, and models using the `by()` method
    4. Running the job with `run()` or `run_async()`
    5. Analyzing the results

    Jobs implements a fluent interface pattern, where methods return self to allow
    method chaining for concise, readable configuration.
    """

    __documentation__ = "https://docs.expectedparrot.com/en/latest/jobs"
    _logger = get_logger(__name__)
    git = JobsGitDescriptor()

    def __init__(
        self,
        survey: "Survey",
        agents: Optional[Union[list["Agent"], "AgentList"]] = None,
        models: Optional[Union["ModelList", list["LanguageModel"]]] = None,
        scenarios: Optional[Union["ScenarioList", list["Scenario"]]] = None,
    ):
        """Initialize a Jobs instance with a survey and optional components.

        The Jobs constructor requires a survey and optionally accepts collections of
        agents, models, and scenarios. If any of these optional components are not provided,
        they can be added later using the `by()` method or will be automatically populated
        with defaults when the job is run.

        Parameters
        ----------
        survey : Survey
            The survey containing questions to be used in the job
        agents : Union[list[Agent], AgentList], optional
            The agents that will take the survey
        models : Union[ModelList, list[LanguageModel]], optional
            The language models to use
        scenarios : Union[ScenarioList, list[Scenario]], optional
            The scenarios to run

        Raises
        ------
            ValueError: If the survey contains questions with invalid names
                       (e.g., names containing template variables)

        Examples
        --------
            >>> from edsl.surveys import Survey
            >>> from edsl.questions import QuestionFreeText
            >>> q = QuestionFreeText(question_name="name", question_text="What is your name?")
            >>> s = Survey(questions=[q])
            >>> j = Jobs(survey = s)
            >>> q = QuestionFreeText(question_name="{{ bad_name }}", question_text="What is your name?")
            >>> s = Survey(questions=[q])

        Notes
        -----
            - The survey's questions must have valid names without templating variables
            - If agents, models, or scenarios are not provided, defaults will be used when running
            - Upon initialization, a RunConfig is created with default environment and parameters

        """
        self.run_config = RunConfig(
            environment=RunEnvironment(), parameters=RunParameters()
        )

        self.survey = survey
        self.agents: AgentList = agents
        self.scenarios: ScenarioList = scenarios
        self.models: ModelList = models

        self._where_clauses = []
        self._include_expression = None
        self._assignment_plan = None
        self._treatment_assignment = None

        self._post_run_methods = []
        self._depends_on = None

        try:
            assert self.survey.question_names_valid()
        except Exception:
            invalid_question_names = [
                q.question_name
                for q in self.survey.questions
                if not q.is_valid_question_name()
            ]
            raise JobsValueError(
                f"At least some question names are not valid: {invalid_question_names}"
            )

    def add_running_env(self, running_env: RunEnvironment) -> Jobs:
        """Add a running environment to the job.

        Args:
        ----
            running_env: A RunEnvironment object containing details about the execution
                environment like API keys and other configuration.

        Returns:
        -------
            Jobs: The Jobs instance with the updated running environment.

        Example:
        -------
            >>> from edsl import Cache
            >>> job = Jobs.example()
            >>> my_cache = Cache.example()
            >>> env = RunEnvironment(cache=my_cache)
            >>> j = job.add_running_env(env)
            >>> j.run_config.environment.cache == my_cache
            True

        """
        self.run_config.add_environment(running_env)
        return self

    def using_cache(self, cache: "Cache") -> "Jobs":
        """Add a Cache object to the job.

        Args:
        ----
            cache: The Cache object to add to the job's configuration.

        Returns:
        -------
            Jobs: The Jobs instance with the updated cache.

        """
        self.run_config.add_cache(cache)
        return self

    def using_bucket_collection(self, bucket_collection: "BucketCollection") -> "Jobs":
        """Add a BucketCollection object to the job.

        Args:
        ----
            bucket_collection: The BucketCollection object to add to the job's configuration.

        Returns:
        -------
            Jobs: The Jobs instance with the updated bucket collection.

        """
        self.run_config.add_bucket_collection(bucket_collection)
        return self

    def using_key_lookup(self, key_lookup: "KeyLookup") -> "Jobs":
        """Add a KeyLookup object to the job.

        Args:
        ----
            key_lookup: The KeyLookup object to add to the job's configuration.

        Returns:
        -------
            Jobs: The Jobs instance with the updated key lookup.

        """
        self.run_config.add_key_lookup(key_lookup)
        return self

    def using(self, obj) -> "Jobs":
        """Add a Cache, BucketCollection, or KeyLookup object to the job.

        Args:
        ----
            obj: The object to add to the job's configuration. Must be one of:
                Cache, BucketCollection, or KeyLookup.

        Returns:
        -------
            Jobs: The Jobs instance with the updated configuration object.

        """
        from ..caching import Cache
        from ..key_management import KeyLookup

        BucketCollection = get_bucket_collection()

        handlers = {
            Cache: self.using_cache,
            BucketCollection: self.using_bucket_collection,
            KeyLookup: self.using_key_lookup,
        }
        handler = next((fn for t, fn in handlers.items() if isinstance(obj, t)), None)
        if handler is None:
            raise ValueError(f"Invalid object type: {type(obj)}")
        handler(obj)
        return self

    @property
    def models(self):
        """Get the models associated with this job.

        Returns
        -------
            ModelList: The models for this job.

        """
        return self._models

    @models.setter
    def models(self, value) -> None:
        from ..language_models import ModelList

        self._validate_assignment_component("models", value)
        if value:
            if not isinstance(value, ModelList):
                self._models = ModelList(value)
            else:
                self._models = value
        else:
            self._models = ModelList(None)

        # update the bucket collection if it exists
        if self.run_config.environment.bucket_collection is None:
            self.run_config.environment.bucket_collection = (
                self.create_bucket_collection()
            )
        self._invalidate_filtered_assignment_plan()

    @property
    def agents(self):
        """Get the agents associated with this job.

        Returns
        -------
            AgentList: The agents for this job.

        """
        return self._agents

    @agents.setter
    def agents(self, value):
        from ..agents import AgentList

        self._validate_assignment_component("agents", value)
        if value:
            if not isinstance(value, AgentList):
                self._agents = AgentList(value)
            else:
                self._agents = value
        else:
            self._agents = AgentList([])
        self._invalidate_filtered_assignment_plan()

    def where(self, expression: str) -> Jobs:
        """Filter the agents, scenarios, and models based on a condition.

        :param expression: a condition to filter the agents, scenarios, and models
        """
        self._where_clauses.append(expression)
        return self

    @property
    def head_job(self) -> Jobs:
        """Get the head job of the job."""
        current_job = self
        while current_job._depends_on is not None:
            current_job = current_job._depends_on
        return current_job

    @property
    def head_parameters(self) -> set:
        params = set()
        for question in self.head_job.survey.questions:
            params = params.union(question.detailed_parameters)
        return params

    def add_survey_to_head(self, survey: "Survey") -> Jobs:
        """Add a survey to the head job of the job."""
        self.head_job.survey = survey
        return self

    def add_agent_list_to_head(self, agent_list: "AgentList") -> Jobs:
        """Add an agent list to the head job of the job."""
        self.head_job.agents = agent_list
        return self

    def add_scenario_head(
        self, scenario_or_scenario_list: Union["Scenario", "ScenarioList"]
    ) -> Jobs:
        """Add a scenario to the job.

        Args:
        ----
            scenario: The scenario to add to the job.
        """
        # Find the head of the job
        current_job = self
        while current_job._depends_on is not None:
            current_job = current_job._depends_on

        from ..scenarios import ScenarioList, Scenario

        if isinstance(scenario_or_scenario_list, Scenario):
            current_job.scenarios = ScenarioList([scenario_or_scenario_list])
        else:
            current_job.scenarios = scenario_or_scenario_list
        return self

    @property
    def scenarios(self) -> ScenarioList:
        """Get the scenarios associated with this job.

        Returns
        -------
            ScenarioList: The scenarios for this job.

        """
        return self._scenarios

    @scenarios.setter
    def scenarios(self, value) -> None:
        from ..scenarios import ScenarioList
        from ..dataset import Dataset

        if isinstance(value, Dataset):
            value = value.to_scenario_list()
        self._validate_assignment_component("scenarios", value)
        if value:
            if not isinstance(value, ScenarioList):
                self._scenarios = ScenarioList(value)
            else:
                self._scenarios = value
        else:
            self._scenarios = ScenarioList([])
        self._invalidate_filtered_assignment_plan()

        # Validate that scenario fields are used in the survey
        if hasattr(self, "survey") and self.survey is not None:
            from .check_survey_scenario_compatibility import (
                CheckSurveyScenarioCompatibility,
            )

            checker = CheckSurveyScenarioCompatibility(self.survey, self._scenarios)
            checker.check()

    def _invalidate_filtered_assignment_plan(self) -> None:
        # Explicit and zipped rows refer to source positions, so same-length
        # replacements preserve them. Only expression-derived plans are caches.
        if self.__dict__.get("_include_expression") is not None:
            self._assignment_plan = None

    def _validate_assignment_component(self, axis, value) -> None:
        plan = self.__dict__.get("_assignment_plan")
        if plan is None or self.__dict__.get("_include_expression") is not None:
            return
        if len(value or []) != len(getattr(self, axis)):
            from .exceptions import JobsValueError

            raise JobsValueError(
                f"Cannot change the number of {axis} after assign() or zip_assign(). "
                "Build a new job with the desired collections and assignments."
            )

    def _assignment_metadata(self) -> dict:
        """Resolve defaults before any serializer captures source collections."""
        if self._assignment_plan is None and self._include_expression is None:
            return {}
        metadata = self.assignment_plan.to_dict()
        if self._include_expression is not None:
            metadata["include_expression"] = self._include_expression
        return metadata

    def _restore_assignment_metadata(self, data) -> None:
        if "assignments" in data:
            from .assignment_plan import AssignmentPlan

            plan = AssignmentPlan.from_dict(data)
            plan.validate(self.agents, self.scenarios, self.models)
            self._assignment_plan = plan
        if "include_expression" in data:
            self._include_expression = data["include_expression"]

    @property
    def treatment_assignment(self):
        """Return the optional precomputed treatment-assignment policy."""
        return self._treatment_assignment

    def set_treatment_assignment(self, policy) -> "Jobs":
        """Attach and validate a precomputed treatment schedule to this Jobs object."""
        from .treatment_assignment import TreatmentAssignment

        if policy is None:
            self._treatment_assignment = None
            return self
        if isinstance(policy, dict):
            policy = TreatmentAssignment.from_dict(policy)
        if not isinstance(policy, TreatmentAssignment):
            raise JobsValueError(
                "policy must be a TreatmentAssignment or its serialized dictionary."
            )
        self.replace_missing_objects()
        policy.validate_for_job(self, policy.planned_iterations)
        self._treatment_assignment = policy
        return self

    def by(
        self,
        *args: Union[
            "Agent",
            "Scenario",
            "LanguageModel",
            Sequence[Union["Agent", "Scenario", "LanguageModel"]],
        ],
    ) -> "Jobs":
        """Add agents, scenarios, and language models to a job using a fluent interface.

        This method is the primary way to configure a Jobs instance with components.
        It intelligently handles different types of objects and collections, making
        it easy to build complex job configurations with a concise syntax.

        Parameters
        ----------
        *args : Union[Agent, Scenario, LanguageModel, Sequence[Union[Agent, Scenario, LanguageModel]]]
            Objects or sequences of objects to add to the job.
            Supported types are Agent, Scenario, LanguageModel, and sequences of these.

        Returns
        -------
            Jobs: The Jobs instance (self) for method chaining

        Examples
        --------
            >>> from edsl.surveys import Survey
            >>> from edsl.questions import QuestionFreeText
            >>> q = QuestionFreeText(question_name="name", question_text="What is your name?")
            >>> j = Jobs(survey = Survey(questions=[q]))
            >>> j
            Jobs(survey=Survey(...), agents=AgentList([]), models=ModelList([]), scenarios=ScenarioList([]))
            >>> from edsl.agents import Agent; a = Agent(traits = {"status": "Sad"})
            >>> j.by(a).agents
            AgentList([Agent(traits = {'status': 'Sad'})])

            # Adding multiple components at once
            >>> from edsl.language_models import Model
            >>> from edsl.scenarios import Scenario
            >>> j = Jobs.example()
            >>> _ = j.by(Agent(traits={"mood": "happy"})).by(Model(temperature=0.7)).by(Scenario({"time": "morning"}))

            # Adding a sequence of the same type
            >>> agents = [Agent(traits={"age": i}) for i in range(5)]
            >>> _ = j.by(agents)

        Notes
        -----
            - All objects must implement 'get_value', 'set_value', and '__add__' methods
            - Agent traits: When adding agents with traits to existing agents, the traits are
              combined. Avoid overlapping trait names to prevent unexpected behavior.
            - Scenario traits: When adding scenarios with traits to existing scenarios, new
              traits overwrite existing ones with the same name.
            - Models: New models with the same attributes will override existing models.
            - The method detects object types automatically and routes them to the appropriate
              collection (agents, scenarios, or models).

        """
        from .jobs_component_constructor import JobsComponentConstructor

        return JobsComponentConstructor(self).by(*args)

    def prompts(self, iterations=1) -> "Dataset":
        """Return a Dataset of prompts that will be used.

        >>> from edsl.jobs import Jobs
        >>> Jobs.example().prompts()
        Dataset(...)
        """
        jobs_prompts = JobsPrompts.from_jobs(self)
        return jobs_prompts.prompts(iterations=iterations)

    def show_prompts(self, all: bool = False) -> None:
        """Print the prompts."""
        if all:
            print(self.prompts().to_scenario_list().table())
        else:
            print(
                self.prompts().to_scenario_list().table("user_prompt", "system_prompt")
            )

    @staticmethod
    def estimate_prompt_cost(
        system_prompt: str,
        user_prompt: str,
        price_lookup: dict,
        inference_service: str,
        model: str,
    ) -> dict:
        """Estimate the cost of running the prompts.

        :param iterations: the number of iterations to run
        :param system_prompt: the system prompt
        :param user_prompt: the user prompt
        :param price_lookup: the price lookup
        :param inference_service: the inference service
        :param model: the model name
        """
        return JobsPrompts.estimate_prompt_cost(
            system_prompt, user_prompt, price_lookup, inference_service, model
        )

    def estimate_job_cost(self, iterations: int = 1) -> dict:
        """Estimate the cost of running the job.

        :param iterations: the number of iterations to run
        """
        return JobsPrompts.from_jobs(self).estimate_job_cost(iterations)

    def estimate_job_cost_from_external_prices(
        self, price_lookup: dict, iterations: int = 1
    ) -> dict:
        """Estimate the cost of running the job using external price lookup.

        Args:
        ----
            price_lookup: Dictionary containing price information.
            iterations: Number of iterations to run.

        Returns:
        -------
            dict: Cost estimation details.

        """
        # Create JobsPrompts object
        jobs_prompts = JobsPrompts.from_jobs(self)

        # Call the actual estimation method
        result = jobs_prompts.estimate_job_cost_from_external_prices(
            price_lookup, iterations
        )

        return result

    def estimate_remote_job_cost(
        self,
        token_overrides: dict[str, TokenOverride | list[TokenOverride]] | None = None,
        branch_weights: dict[tuple, float] | None = None,
        price_lookup: dict | None = None,
        chars_per_token: int | None = None,
    ) -> "JobCostEstimate":
        """Estimate the cost of running this job using the new cost estimator.

        Args:
            token_overrides: Per-question-name TokenOverride overrides.
                Only non-None fields are applied; others use the estimated value.
            branch_weights: dict keyed by (from_question_name, to_question_name)
                with probability of taking that branch. Used to compute expected
                cost when the survey has skip logic.
            price_lookup: Price dict keyed by (inference_service, model).
                If None, fetched from Coop.
            chars_per_token: Override the default characters-per-token ratio.

        Returns:
            JobCostEstimate with .total_cost_usd, .detail, .warnings,
            and .to_markdown() for a human-readable summary.
        """
        kwargs = {}
        if chars_per_token is not None:
            kwargs["chars_per_token"] = chars_per_token

        estimator = JobCostEstimator(**kwargs)
        return estimator.estimate_cost(
            self,
            token_overrides=token_overrides,
            branch_weights=branch_weights,
            price_lookup=price_lookup,
        )

    @staticmethod
    def compute_job_cost(job_results: Results) -> float:
        """Compute the cost of a completed job in USD."""
        return job_results.compute_job_cost()

    def include_when(self, expression: str) -> "Jobs":
        """Filter interview combinations using a Jinja2 expression.

        This method allows filtering which (agent, scenario, model) combinations
        will be included when generating interviews. Only combinations where the
        expression evaluates to True will be yielded.

        Parameters
        ----------
        expression : str
            A Jinja2 expression that will be evaluated for each combination.
            Available variables: agent, scenario, model (with their attributes).
            The expression should evaluate to a boolean.

        Returns
        -------
        Jobs
            The Jobs instance with the include expression set (fluent interface).

        Examples
        --------
        Only run interviews where scenario index matches agent index:

            >>> from edsl.jobs import Jobs
            >>> job = Jobs.example()
            >>> job.include_when("{{ scenario._index == agent._index }}")
            Jobs(...)

        Only use the first 5 agents:

            >>> job = Jobs.example()
            >>> job.include_when("{{ agent._index < 5 }}")
            Jobs(...)

        Only even-indexed scenarios:

            >>> job = Jobs.example()
            >>> job.include_when("{{ scenario._index % 2 == 0 }}")
            Jobs(...)

        """
        self._include_expression = expression
        self._assignment_plan = None
        return self

    def assign(self, assignments) -> "Jobs":
        """Use explicit non-cartesian interview assignments.

        Each assignment row references indices into this job's agents, scenarios,
        and models. Rows may be dictionaries such as
        ``{"agent": 0, "scenario": 1, "model": 0}`` or 3-item sequences ordered
        as ``(agent_index, scenario_index, model_index)``.
        """
        from .assignment_plan import AssignmentPlan

        self.replace_missing_objects()
        self._ensure_position_indices()
        self._assignment_plan = AssignmentPlan.from_explicit(
            assignments,
            self.agents,
            self.scenarios,
            self.models,
        )
        self._include_expression = None
        return self

    def cross_models_with_assigned_pairs(self, models):
        """Assign each new model once to each distinct saved agent/scenario pair.

        The order of first occurrence of pairs and the new panel's order are
        preserved. Model-specific allocation and repeated rows are replaced.
        """
        from ..language_models import ModelList
        from .assignment_plan import AssignmentPlan
        from .exceptions import JobsValueError

        if (
            self._assignment_plan is None
            or self._assignment_plan.mode not in ("explicit", "zip")
            or self._include_expression is not None
            or self.treatment_assignment is not None
            or getattr(self, "_interviews", None)
        ):
            raise JobsValueError(
                "Crossing models with assigned pairs requires explicit or zipped assignments."
            )
        panel = ModelList(models)
        if not panel:
            raise JobsValueError(
                "Supply at least one model to cross with the assigned pairs."
            )
        pairs = dict.fromkeys((a, s) for a, s, _ in self.assignment_plan.iter_indices())
        rows = ((a, s, m) for a, s in pairs for m in range(len(panel)))
        plan = AssignmentPlan.from_explicit(rows, self.agents, self.scenarios, panel)
        # Install the validated plan and panel together. The ordinary models
        # setter intentionally rejects resizing a panel beneath existing rows.
        self._models, self._assignment_plan = panel, plan
        self.run_config.environment.bucket_collection = self.create_bucket_collection()
        return self

    def zip_assign(
        self,
        over=("agents", "scenarios"),
        strict: bool = True,
        cross_remaining: bool = True,
    ) -> "Jobs":
        """Pair source collections by index and optionally cross remaining axes.

        By default, ``over=("agents", "scenarios")`` pairs ``agents[i]`` with
        ``scenarios[i]`` and crosses each pair with every model.
        """
        from .assignment_plan import AssignmentPlan

        self.replace_missing_objects()
        self._ensure_position_indices()
        self._assignment_plan = AssignmentPlan.from_zip(
            self.agents,
            self.scenarios,
            self.models,
            over=over,
            strict=strict,
            cross_remaining=cross_remaining,
        )
        self._include_expression = None
        return self

    def _ensure_position_indices(self) -> None:
        for index, agent in enumerate(self.agents):
            agent._index = index
            agent._position_index = index
        for index, model in enumerate(self.models):
            model._index = index
            model._position_index = index
        for index, scenario in enumerate(self.scenarios):
            scenario._index = index
            scenario._position_index = index

    def assignment_summary(self) -> dict:
        """Describe interview counts without drawing surveys or evaluating filters."""
        if self.treatment_assignment is not None:
            mode = "treatment_schedule"
            count = max(1, len(self.agents)) * max(1, len(self.models))
        elif getattr(self, "_interviews", None):
            mode, count = "stored_interviews", len(self._interviews)
        elif self._include_expression is not None:
            return {
                "assignment_mode": "filtered",
                "interviews_per_iteration": None,
                "interview_filter": self._include_expression,
            }
        elif self._assignment_plan is not None:
            mode, count = self._assignment_plan.mode, len(self._assignment_plan)
        else:
            mode, count = "cross", len(self)
        summary = {"assignment_mode": mode, "interviews_per_iteration": count}
        if mode == "zip":
            comparisons = self._assignment_plan.paired_identifier_counts(
                self.agents, self.scenarios
            )
            if comparisons:
                summary["paired_identifier_counts"] = comparisons
        return summary

    @property
    def assignment_plan(self):
        """Return the normalized plan of interviews to construct."""
        from .assignment_plan import AssignmentPlan

        self.replace_missing_objects()
        self._ensure_position_indices()
        if self._include_expression is not None:
            # Collections and their contents are mutable, so a cached filter can
            # become stale even when no component setter was called.
            return AssignmentPlan.from_filter(
                self.agents,
                self.scenarios,
                self.models,
                self._include_expression,
            )
        if self._assignment_plan is not None:
            self._assignment_plan.validate(self.agents, self.scenarios, self.models)
            return self._assignment_plan
        return AssignmentPlan.from_cross(self.agents, self.scenarios, self.models)

    def replace_missing_objects(self) -> None:
        """If the agents, models, or scenarios are not set, replace them with defaults."""
        from ..agents import Agent
        from ..language_models.model import Model
        from ..scenarios import Scenario

        if not self.agents:
            self.agents = [Agent()]
        if not self.models:
            self.models = [Model()]
        if not self.scenarios:
            self.scenarios = [Scenario()]

    def generate_interviews(self) -> Generator:
        """Generate interviews.

        Note that this sets the agents, model and scenarios if they have not been set. This is a side effect of the method.
        This is useful because a user can create a job without setting the agents, models, or scenarios, and the job will still run,
        with us filling in defaults.

        """
        from .jobs_interview_constructor import InterviewsConstructor

        # If we have pre-stored interviews (from from_interviews method), use those
        if hasattr(self, "_interviews") and self._interviews:
            yield from self._interviews
        else:
            self.replace_missing_objects()
            yield from InterviewsConstructor(
                self, cache=self.run_config.environment.cache
            ).create_interviews()

    def stress_test(self, **kwargs):
        """Check seeded, interleaved interviews using supplied participants and answers."""
        from edsl.sharedstate.stress import stress_test

        return stress_test(self, **kwargs)

    def explore(self, **kwargs):
        """Launch a local shared-state explorer. Return a server with .url and .close()."""
        from edsl.sharedstate.explorer_server import explore

        return explore(self, **kwargs)

    def show_flow(self, filename: Optional[str] = None) -> None:
        """Visualize either the *Job* dependency/post-processing flow **or** the underlying survey flow.

        The method automatically decides which flow to render:

        1. If the job has dependencies created via :py:meth:`Jobs.to` (i.e.
           ``_depends_on`` is not *None*) **or** has post-run methods queued in
           ``_post_run_methods``, the *job* flow (dependencies → post-processing
           chain) is rendered using :class:`edsl.jobs.job_flow_visualization.JobsFlowVisualization`.
        2. Otherwise, it falls back to the original behaviour and shows the
           survey question flow using
           :class:`edsl.surveys.survey_flow_visualization.SurveyFlowVisualization`.

        >>> from edsl.jobs import Jobs
        >>> job = Jobs.example()
        >>> _ = job.show_flow()  # doctest: +SKIP
        >>> job2 = job.select('how_feeling').to_pandas()  # add post-run methods
        >>> _ = job2.show_flow()  # doctest: +SKIP
        """
        # Decide which visualisation to use
        has_dependencies = getattr(self, "_depends_on", None) is not None
        has_post_methods = bool(getattr(self, "_post_run_methods", []))

        if has_dependencies or has_post_methods:
            # Use the new Jobs flow visualisation
            from .job_flow_visualization import JobsFlowVisualization

            JobsFlowVisualization(self).show_flow(filename=filename)
        else:
            # Fallback to survey flow visualisation
            from ..surveys.extras.survey_flow_visualization import (
                SurveyFlowVisualization,
            )

            scenario = self.scenarios[0] if self.scenarios else None
            SurveyFlowVisualization(
                self.survey, scenario=scenario, agent=None
            ).show_flow(filename=filename)

    def push(self, *args, **kwargs):
        """Push the job to the remote server, in pieces."""
        from ..agents import AgentList
        from ..scenarios import ScenarioList
        from ..language_models import ModelList

        survey_info = self.survey.push()
        agent_info = AgentList(self.agents).push()
        scenario_info = ScenarioList(self.scenarios).push()
        models_info = ModelList(self.models).push()

        from ..scenarios import Scenario

        jobs_scenario = Scenario(
            {
                "survey": survey_info.to_dict(),
                "agents": agent_info.to_dict(),
                "scenarios": scenario_info.to_dict(),
                "models_info": models_info.to_dict(),
                "_depends_on": (
                    self._depends_on.to_dict(add_edsl_version=False)
                    if self._depends_on is not None
                    else None
                ),
                "_post_run_methods": (
                    self._post_run_methods
                    if self._post_run_methods is not None
                    else None
                ),
            }
        )
        info = jobs_scenario.push(git_repo=kwargs.get("git_repo", False))
        return info

        # @classmethod
        # def pull(cls, edsl_uuid: str) -> "Jobs":
        #     """Pull the job from the remote server."""
        #     from ..scenarios import Scenario
        #     from ..surveys import Survey
        #     from ..agents import AgentList
        #     from ..language_models import ModelList
        #     from ..scenarios import ScenarioList

        #     jobs_scenario = Scenario.pull(edsl_uuid)
        #     # extract the components
        #     survey_info = jobs_scenario.to_dict()["survey"]
        #     agent_info = jobs_scenario.to_dict()["agents"]
        #     scenario_info = jobs_scenario.to_dict()["scenarios"]
        #     models_info = jobs_scenario.to_dict()["models_info"]
        #     depends_on = jobs_scenario.to_dict()["_depends_on"]
        #     post_run_methods = jobs_scenario.to_dict()["_post_run_methods"]

        #     jobs = cls(
        #         survey=Survey.pull(survey_info["uuid"]),
        #         agents=AgentList.pull(agent_info["uuid"]),
        #         scenarios=ScenarioList.pull(scenario_info["uuid"]),
        #         models=ModelList.pull(models_info["uuid"]),
        #     )
        #     jobs._depends_on = depends_on
        #     jobs._post_run_methods = post_run_methods
        #     return jobs

        # This are methods for chaining jobs together

        #         # Add _post_run_methods if not empty
        # if self._post_run_methods:
        #     d["_post_run_methods"] = self._post_run_methods

        # # Add _depends_on if not None
        # if self._depends_on is not None:
        #     d["_depends_on"] = self._depends_on.to_dict(
        #         add_edsl_version=add_edsl_version
        #     )

        return {
            "survey": survey_info,
            "agents": agent_info,
            "scenarios": scenario_info,
            "models_info": models_info,
        }
        # [agent.push() for agent in self.agents]

        #  d = {
        #     "survey": self.survey.to_dict(add_edsl_version=add_edsl_version),
        #     "agents": [
        #         agent.to_dict(add_edsl_version=add_edsl_version)
        #         for agent in self.agents
        #     ],
        #     "models": [
        #         model.to_dict(add_edsl_version=add_edsl_version)
        #         for model in self.models
        #     ],
        #     "scenarios": [
        #         scenario.to_dict(add_edsl_version=add_edsl_version)
        #         for scenario in self.scenarios
        #     ],
        # }

        # raise NotImplementedError("Not implemented")

    def interviews(self) -> list:
        """Return a list of :class:`edsl.jobs.interviews.Interview` objects.

        It returns one Interview for each combination of Agent, Scenario, and LanguageModel.
        If any of Agents, Scenarios, or LanguageModels are missing, it fills in with defaults.

        >>> from edsl.jobs import Jobs
        >>> j = Jobs.example()
        >>> len(j.interviews())
        4
        >>> j.interviews()[0]  # doctest: +ELLIPSIS
        Interview(agent = Agent(traits = {'status': 'Joyful'}...), survey = Survey(...), scenario = Scenario({'period': 'morning'}), model = Model(...))
        """
        result = list(self.generate_interviews())
        return result

    @classmethod
    def from_interviews(cls, interview_list: list["Interview"]) -> Jobs:
        """Return a Jobs instance from a list of interviews.

        This is useful when you have, say, a list of failed interviews and you want to create
        a new job with only those interviews.
        """
        if not interview_list:
            raise JobsValueError("Cannot create Jobs from empty interview list")

        survey = interview_list[0].survey
        # get all the models
        models = list(set([interview.model for interview in interview_list]))
        jobs = cls(survey)
        jobs.models = models
        jobs._interviews = interview_list
        return jobs

    def create_bucket_collection(self) -> "BucketCollection":
        """Create a collection of buckets for each model.

        These buckets are used to track API calls and token usage.
        For test models and scripted response models, infinity buckets are used
        to avoid rate limiting delays.

        >>> from edsl.jobs import Jobs
        >>> from edsl import Model
        >>> j = Jobs.example().by(Model(temperature = 1), Model(temperature = 0.5))
        >>> bc = j.create_bucket_collection()
        >>> bc
        BucketCollection(...)
        """
        BucketCollection = get_bucket_collection()

        # Check if we should use infinity buckets for test/scripted models
        use_infinity_buckets = self._should_use_infinity_buckets()

        bc = BucketCollection.from_models(
            self.models, infinity_buckets=use_infinity_buckets
        )

        if self.run_config.environment.key_lookup is not None:
            bc.update_from_key_lookup(self.run_config.environment.key_lookup)
        return bc

    def _should_use_infinity_buckets(self) -> bool:
        """Determine if infinity buckets should be used for the models in this job.

        Infinity buckets (no rate limiting) are used for:
        - Scripted response models (specific class type)
        - Models with _model_ attribute set to "scripted"

        Returns:
            bool: True if infinity buckets should be used, False otherwise
        """
        from ..language_models.scripted_response_model import (
            ScriptedResponseLanguageModel,
        )

        for model in self.models:
            # Check for scripted response model by class
            if isinstance(model, ScriptedResponseLanguageModel):
                self._logger.info(
                    f"Using infinity buckets for scripted response model: {model}"
                )
                return True

            # Check for scripted model by _model_ attribute
            if getattr(model, "_model_", None) == "scripted":
                self._logger.info(f"Using infinity buckets for scripted model: {model}")
                return True

        return False

    def html(self):
        """Return the HTML representations for each scenario."""
        links = []
        for index, scenario in enumerate(self.scenarios):
            links.append(
                self.survey.html(
                    scenario=scenario, return_link=True, cta=f"Scenario {index}"
                )
            )
        return links

    def to_html(self, filename: Optional[Union[str, Path]] = None) -> str:
        """Create a standalone HTML artifact for this Jobs object."""
        html = self._jobs_html_document()
        if filename is not None:
            Path(filename).write_text(html, encoding="utf-8")
        return html

    def save_html(self, filename: Union[str, Path]) -> Path:
        """Write a standalone HTML artifact and return its path."""
        path = Path(filename)
        self.to_html(filename=path)
        return path

    def _jobs_html_document(self) -> str:
        from .jobs_html_renderer import JobsHTMLRenderer

        return JobsHTMLRenderer(self).render()

    def _jobs_survey_html(self) -> str:
        rows = []
        for index, question in enumerate(self.survey.questions, start=1):
            question_type = getattr(question, "question_type", type(question).__name__)
            question_name = getattr(question, "question_name", f"q{index}")
            question_text = getattr(question, "question_text", "")
            rows.append(
                "<tr>"
                f"<td>{index}</td>"
                f"<td><code>{html_module.escape(str(question_name))}</code></td>"
                f'<td><span class="pill">{html_module.escape(str(question_type))}</span></td>'
                f"<td>{html_module.escape(str(question_text))}</td>"
                f"<td>{self._jobs_pre_html(self._jobs_question_details(question))}</td>"
                "</tr>"
            )
        if not rows:
            return '<p class="empty">No questions.</p>'
        return (
            "<table><thead><tr>"
            "<th>#</th><th>Name</th><th>Type</th><th>Text</th><th>Details</th>"
            "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
        )

    @staticmethod
    def _jobs_question_details(question: Any) -> dict:
        data = question.to_dict(add_edsl_version=False)
        for key in ["question_name", "question_text", "question_type"]:
            data.pop(key, None)
        return data

    def _jobs_collection_table_html(self, collection: Any, label: str) -> str:
        rows = []
        for index, item in enumerate(collection or [], start=1):
            rows.append(
                "<tr>"
                f"<td>{index}</td>"
                f"<td>{self._jobs_item_title(item, label, index)}</td>"
                f"<td>{self._jobs_pre_html(self._jobs_item_dict(item))}</td>"
                "</tr>"
            )
        if not rows:
            return f'<p class="empty">No {html_module.escape(label)} entries.</p>'
        return (
            "<table><thead><tr><th>#</th><th>Item</th><th>Serialized data</th></tr></thead><tbody>"
            + "".join(rows)
            + "</tbody></table>"
        )

    @staticmethod
    def _jobs_item_dict(item: Any) -> Any:
        if hasattr(item, "to_dict"):
            try:
                return item.to_dict(add_edsl_version=False)
            except TypeError:
                return item.to_dict()
        return item

    @staticmethod
    def _jobs_item_title(item: Any, label: str, index: int) -> str:
        if label == "agent":
            name = getattr(item, "name", None)
            traits = getattr(item, "traits", {}) or {}
            title = name or traits.get("name") or traits.get("status")
            return html_module.escape(str(title or f"Agent {index}"))
        if label == "model":
            title = getattr(item, "model", None) or getattr(item, "_model_", None)
            return html_module.escape(str(title or f"Model {index}"))
        if label == "scenario":
            keys = ", ".join(str(key) for key in getattr(item, "keys", lambda: [])())
            return html_module.escape(keys or f"Scenario {index}")
        return html_module.escape(f"{label.title()} {index}")

    @staticmethod
    def _jobs_pre_html(value: Any) -> str:
        text = json.dumps(value, indent=2, default=str, ensure_ascii=False)
        return f'<pre class="jobs-json">{html_module.escape(text)}</pre>'

    def _jobs_metadata_html(
        self,
        post_run_methods: Any,
        where_clauses: Any,
        include_expression: Any,
        dependency: Any,
    ) -> str:
        metadata = {
            "post_run_methods": post_run_methods,
            "where_clauses": where_clauses,
            "include_expression": include_expression,
            "has_dependency": dependency is not None,
        }
        if dependency is not None:
            metadata["dependency_summary"] = dependency._summary()
        return self._jobs_pre_html(metadata)

    def __hash__(self):
        """Allow the model to be used as a key in a dictionary.

        >>> from edsl.jobs import Jobs
        >>> hash(Jobs.example())
        1072190019220942511

        """
        from ..utilities import dict_hash

        return dict_hash(self.to_dict(add_edsl_version=False))

    def offload_files(self, coop=None, max_workers: int = 20) -> "Jobs":
        """Upload all FileStore objects in scenarios to GCS in parallel.

        This method finds all FileStore objects in the job's scenarios and uploads
        them to Google Cloud Storage. After uploading, each FileStore will have its
        `external_locations.gcs` set with `file_uuid` and `user_uuid`.

        When `to_dict()` is called after offloading, FileStores that have been
        uploaded will automatically have their `base64_string` set to "offloaded"
        instead of the full content.

        Args:
            coop: Optional Coop instance. If not provided, creates a new one.
            max_workers: Maximum number of parallel upload threads (default: 10).

        Returns:
            Jobs: Returns self for method chaining.

        Example:
            >>> job = Jobs.example()
            >>> _ = job.offload_files()  # Uploads FileStores to GCS in parallel
            >>> job_dict = job.to_dict()  # FileStores auto-offloaded in dict
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        if coop is None:
            from ..coop import Coop

            coop = Coop()

        from ..scenarios import FileStore

        # Collect all FileStores that need uploading
        filestores_to_upload = []
        for scenario in self.scenarios:
            for key, value in scenario.items():
                if isinstance(value, FileStore):
                    # Skip if already uploaded
                    gcs_info = getattr(value, "external_locations", {}).get("gcs", {})
                    if gcs_info.get("uploaded") and gcs_info.get("file_uuid"):
                        continue

                    # Skip if already offloaded (no content to upload)
                    if value.base64_string == "offloaded":
                        continue

                    filestores_to_upload.append(value)

        # Upload in parallel
        if filestores_to_upload:
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(coop._upload_filestore, fs): fs
                    for fs in filestores_to_upload
                }
                for future in as_completed(futures):
                    future.result()  # Raises exception if upload failed

        return self

    def _output(self, message) -> None:
        """Check if a Job is verbose. If so, print the message."""
        if self.run_config.parameters.verbose:
            print(message)

    def all_question_parameters(self) -> set:
        """Return all the fields in the questions in the survey.

        >>> from edsl.jobs import Jobs
        >>> Jobs.example().all_question_parameters()
        {'period'}
        """
        return set.union(*[question.parameters for question in self.survey.questions])

    def use_remote_cache(self) -> bool:
        """Determine whether to use remote cache for this job.

        Returns
        -------
            bool: True if remote cache should be used, False otherwise.

        """
        import requests

        if self.run_config.parameters.disable_remote_cache:
            return False

        try:
            from ..coop import Coop

            user_edsl_settings = Coop().edsl_settings
            return user_edsl_settings.get("remote_caching", False)
        except requests.ConnectionError:
            pass
        except CoopServerResponseError:
            pass

        return False

    def _start_remote_inference_job(
        self, job_handler: Optional[JobsRemoteInferenceHandler] = None
    ):
        if job_handler is None:
            job_handler = self._create_remote_inference_handler()

        job_info = job_handler.create_remote_inference_job(
            iterations=self.run_config.parameters.n,
            remote_inference_description=self.run_config.parameters.remote_inference_description,
            remote_inference_results_visibility=self.run_config.parameters.remote_inference_results_visibility,
            fresh=self.run_config.parameters.fresh,
            new_format=self.run_config.parameters.new_format,
            alert_on_completion_config=self.run_config.parameters.alert_on_completion_config,
            results_description=self.run_config.parameters.results_description,
            task_timeout=self.run_config.parameters.task_timeout,
        )
        return job_info

    def _create_remote_inference_handler(self) -> "JobsRemoteInferenceHandler":
        return JobsRemoteInferenceHandler(
            self,
            verbose=self.run_config.parameters.verbose,
            api_key=self.run_config.parameters.expected_parrot_api_key,
        )

    def _remote_results(
        self,
        config: RunConfig,
    ) -> Tuple[Optional["Results"], Optional[str]]:
        from .remote_inference import RemoteJobInfo

        if any(
            model.parameters.get("tools") or getattr(model, "tools", None)
            for model in self._models_with_question_models()
        ):
            from .exceptions import JobsRunError

            raise JobsRunError(
                "Models configured with provider tools must run directly through "
                "the provider API for now. Set offload_execution=False and "
                "disable_remote_inference=True; "
                "remote worker support is not available yet."
            )

        background = config.parameters.background

        jh = self._create_remote_inference_handler()
        if jh.use_remote_inference(self.run_config.parameters.disable_remote_inference):
            job_info: RemoteJobInfo = self._start_remote_inference_job(jh)
            if background:
                from ..results import Results

                results = Results.from_job_info(job_info)
                return results, None
            else:
                results, reason = jh.poll_remote_inference_job(job_info)
                if results is not None:
                    if self._remote_results_are_invalid(results):
                        from .exceptions import JobsRunError

                        raise JobsRunError(
                            "Remote execution returned structurally invalid results. "
                            "Inspect the remote job before retrying; local execution "
                            "was not started."
                        )
                    return results, reason
                # Remote was used but returned no results — don't fall back to local
                if reason:
                    raise RuntimeError(
                        f"Remote execution did not return results. Reason: {reason}"
                    )
                raise RuntimeError(
                    "Remote execution completed but results could not be retrieved."
                )
        else:
            if self.run_config.parameters.disable_remote_inference:
                return None, None

            explicit_parameters = getattr(
                self.run_config.parameters, "_explicit_parameters", set()
            )
            if "offload_execution" not in explicit_parameters:
                return None, None

            from .exceptions import JobsRunError

            raise JobsRunError(
                "Remote execution was requested, but remote inference is not "
                "available. Check EXPECTED_PARROT_URL, EXPECTED_PARROT_API_KEY, "
                "and the remote inference setting. To run locally, pass "
                "disable_remote_inference=True or offload_execution=False."
            )

    def _models_with_question_models(self):
        """Return all job models, including models attached to questions."""
        models = list(self.models)
        for question in getattr(self.survey, "questions", []):
            question_model = getattr(question, "_model", None)
            if question_model is not None:
                models.append(question_model)
        return models

    @staticmethod
    def _remote_results_are_invalid(results: "Results") -> bool:
        """Detect remote result payloads that look structurally complete but empty.

        Some remote failures currently materialize as a Results object with the
        expected interview rows, but with every answer set to ``None``, no raw model
        responses, and no task-history evidence. Those should not count as a
        successful remote run because downstream analysis will silently operate on
        null data.
        """
        if len(results) == 0:
            return False

        task_history = getattr(results, "task_history", None)
        task_history_dict = (
            task_history.to_dict()
            if task_history and hasattr(task_history, "to_dict")
            else {}
        )
        interviews = task_history_dict.get("interviews") or []
        if interviews:
            return False

        saw_any_non_null_answer = False
        saw_any_raw_payload = False
        for row in results:
            answer_dict = getattr(row, "answer", None)
            if isinstance(answer_dict, dict) and any(
                value is not None for value in answer_dict.values()
            ):
                saw_any_non_null_answer = True
                break

            try:
                raw_payload = row["raw_model_response"]
            except Exception:
                raw_payload = None
            if isinstance(raw_payload, dict) and any(
                value not in (None, {}, "") for value in raw_payload.values()
            ):
                saw_any_raw_payload = True
                break

        return not saw_any_non_null_answer and not saw_any_raw_payload

    def _prepare_to_run(self) -> None:
        """Prepare the job to run and ensure keys are in place for a remote job."""
        from ..language_models.output_token_policy import token_limit_warnings

        token_limit_warnings(self.models, emit=True)
        # Check for collisions between agent trait keys and question names
        from .exceptions import JobsValueError

        question_names = {q.question_name for q in self.survey.questions}
        for agent in self.agents:
            conflicting = set(agent.traits.keys()) & question_names
            if conflicting:
                raise JobsValueError(
                    f"Agent trait key(s) {conflicting} conflict with question name(s). "
                    f"Please rename the trait(s) or question(s) to avoid collisions. "
                    f"For example: agent.rename({{{repr(list(conflicting)[0])}: 'agent_{list(conflicting)[0]}'}})"
                )
        CheckSurveyScenarioCompatibility(self.survey, self.scenarios).check()

    def _check_if_remote_keys_ok(self) -> None:
        jc = JobsChecks(self)
        if not jc.user_has_ep_api_key():
            jc.key_process(remote_inference=True)

    def _check_if_local_keys_ok(self) -> None:
        jc = JobsChecks(self)
        if self.run_config.parameters.check_api_keys:
            jc.check_api_keys()

    async def _execute_with_remote_cache(self, run_job_async: bool) -> Results:
        """Core interview execution logic for jobs execution."""
        # Import needed modules inline to avoid early binding
        import time
        import weakref
        from ..caching import Cache
        from ..results import Results
        from ..tasks import TaskHistory
        from .jobs_runner_status import JobsRunnerStatus
        from .async_interview_runner import AsyncInterviewRunner
        from .progress_bar_manager import ProgressBarManager
        from .results_exceptions_handler import ResultsExceptionsHandler

        execution_start = time.time()
        self._logger.info("Starting core interview execution logic")

        assert isinstance(self.run_config.environment.cache, Cache)

        # Create the RunConfig for the job
        run_config = RunConfig(
            parameters=self.run_config.parameters,
            environment=self.run_config.environment,
        )

        # Setup JobsRunnerStatus if needed
        if self.run_config.environment.jobs_runner_status is None:
            self.run_config.environment.jobs_runner_status = JobsRunnerStatus(
                self, n=self.run_config.parameters.n
            )

        # Create a shared function to process interview results
        async def process_interviews(interview_runner, results_obj):
            async for result, interview, idx in interview_runner.run():
                # Set the order attribute on the result for correct ordering
                result.order = idx

                results_obj.add_task_history_entry(interview)
                results_obj.insert_sorted(result)

                # Memory management: Set up reference for next iteration and clear old references
                weakref.ref(interview)
                if hasattr(interview, "clear_references"):
                    interview.clear_references()

                # Force garbage collection
                del result
                del interview

            # Finalize results object with cache and bucket collection
            results_obj.cache = results_obj.relevant_cache(
                self.run_config.environment.cache
            )
            results_obj.bucket_collection = (
                self.run_config.environment.bucket_collection
            )
            return results_obj

        # Core execution logic
        runner_start = time.time()
        self._logger.info("Creating interview runner and results objects")
        interview_runner = AsyncInterviewRunner(self, run_config)

        # Create an initial Results object with appropriate traceback settings
        results = Results(
            survey=self.survey,
            data=[],
            task_history=TaskHistory(
                include_traceback=not self.run_config.parameters.progress_bar
            ),
        )
        self._logger.info(
            f"Interview runner setup completed in {time.time() - runner_start:.3f}s"
        )

        # Execute interviews
        interview_start = time.time()
        if run_job_async:
            # For async execution mode (simplified path without progress bar)
            self._logger.info("Starting async interview execution (no progress bar)")
            try:
                await process_interviews(interview_runner, results)
            except Exception as e:
                from .exceptions import JobTerminationError
                from ..language_models.exceptions import (
                    LanguageModelInsufficientCreditsError,
                )

                if isinstance(e, JobTerminationError):
                    self._logger.error(f"Job terminated: {e}")
                    if isinstance(e.cause, LanguageModelInsufficientCreditsError):
                        # Handle insufficient credits termination
                        print("❌ Job terminated due to insufficient credits")
                        print(
                            f"💰 Current balance: {getattr(e.cause, 'current_balance', 'Unknown')}"
                        )
                        print(
                            f"📊 Completed: {len(results)} interviews before termination"
                        )
                        print(
                            "🔗 Add credits at: https://www.expectedparrot.com/home/credits"
                        )
                    return results  # Return partial results
                raise  # Re-raise other exceptions
        else:
            # For synchronous execution mode (with progress bar)
            self._logger.info("Starting sync interview execution with progress bar")
            with ProgressBarManager(self, run_config, self.run_config.parameters):
                try:
                    await process_interviews(interview_runner, results)
                except KeyboardInterrupt:
                    self._logger.info("Keyboard interrupt received during execution")
                    print("Keyboard interrupt received. Stopping gracefully...")
                    results = Results(
                        survey=self.survey, data=[], task_history=TaskHistory()
                    )
                except Exception as e:
                    from .exceptions import JobTerminationError
                    from ..language_models.exceptions import (
                        LanguageModelInsufficientCreditsError,
                    )

                    if isinstance(e, JobTerminationError):
                        self._logger.error(f"Job terminated: {e}")
                        if isinstance(e.cause, LanguageModelInsufficientCreditsError):
                            # Handle insufficient credits termination
                            print("❌ Job terminated due to insufficient credits")
                            print(
                                f"💰 Current balance: {getattr(e.cause, 'current_balance', 'Unknown')}"
                            )
                            print(
                                f"📊 Completed: {len(results)} interviews before termination"
                            )
                            print(
                                "🔗 Add credits at: https://www.expectedparrot.com/home/credits"
                            )
                        return results  # Return partial results

                    self._logger.error(
                        f"Exception during interview execution: {str(e)}"
                    )
                    if self.run_config.parameters.stop_on_exception:
                        raise
                    results = Results(
                        survey=self.survey, data=[], task_history=TaskHistory()
                    )

        self._logger.info(
            f"Interview execution completed in {time.time() - interview_start:.3f}s"
        )

        # Process any exceptions in the results
        exception_start = time.time()
        if results:
            self._logger.info("Processing exceptions in results")
            ResultsExceptionsHandler(
                results, self.run_config.parameters
            ).handle_exceptions()
            self._logger.info(
                f"Exception handling completed in {time.time() - exception_start:.3f}s"
            )

        self._logger.info(
            f"Total execution time: {time.time() - execution_start:.3f}s, "
            f"final results count: {len(results) if results else 0}"
        )

        return results

    @property
    def num_interviews(self) -> int:
        """Calculate the total number of interviews that will be run.

        >>> Jobs.example().num_interviews
        4

        This is the product of the number of scenarios, agents, and models,
        multiplied by the number of iterations specified in the run configuration.
        """
        if self.run_config.parameters.n is None:
            return len(self)
        else:
            return len(self) * self.run_config.parameters.n

    @property
    def nr_questions(self) -> int:
        """Calculate the total number of questions that will be executed.

        This is the product of the number of interviews and the number of questions
        in the survey. It represents the total number of LLM API calls that will be
        made during job execution.

        >>> Jobs.example().nr_questions
        8

        Returns
        -------
            int: Total number of questions to be executed (num_interviews × num_survey_questions)
        """
        return self.num_interviews * len(self.survey)

    def _run(self, config: RunConfig) -> Tuple[Optional["Results"], Optional[str]]:
        """Shared code for run and run_async methods.

        This method handles all pre-execution setup including:
        1. Transferring configuration settings from the input config
        2. Ensuring all required objects (agents, models, scenarios) exist
        3. Checking API keys and remote execution availability
        4. Setting up caching and bucket collections
        5. Attempting remote execution if appropriate

        Returns
        -------
            Tuple containing (Results, reason) if remote execution succeeds,
            or (None, reason) if local execution should proceed

        """
        import time

        start_time = time.time()

        self._logger.info("Starting job configuration transfer")
        # Apply configuration from input config to self.run_config
        for attr_name in [
            "cache",
            "jobs_runner_status",
            "bucket_collection",
            "key_lookup",
        ]:
            if getattr(config.environment, attr_name) is not None:
                setattr(
                    self.run_config.environment,
                    attr_name,
                    getattr(config.environment, attr_name),
                )

        # Replace parameters with the ones from the config
        self.run_config.parameters = config.parameters

        # Handle backward compatibility for deprecated parameters
        # Logic:
        # - disable_remote_inference=False OR use_remote_inference_endpoint=True => offload_execution=True
        # - use_api_proxy=True (explicit user choice) => offload_execution=False (overrides everything)

        # First, check deprecated parameters and set offload_execution
        if (
            not config.parameters.disable_remote_inference
            or config.parameters.use_remote_inference_endpoint
        ):
            # Old parameters indicate remote execution should be enabled
            self.run_config.parameters.offload_execution = True

        self._logger.info(
            f"Configuration transfer completed in {time.time() - start_time:.3f}s"
        )

        # Make sure all required objects exist
        setup_start = time.time()
        self._logger.info("Starting object validation and preparation")
        self.replace_missing_objects()
        self._prepare_to_run()
        self._logger.info(
            f"Object validation completed in {time.time() - setup_start:.3f}s"
        )

        # Handle mutual exclusivity between use_api_proxy and offload_execution
        # If user explicitly sets use_api_proxy=True, it takes priority and disables offload_execution
        if self.run_config.parameters.use_api_proxy:
            if any(
                model.parameters.get("tools") or getattr(model, "tools", None)
                for model in self._models_with_question_models()
            ):
                from .exceptions import JobsRunError

                raise JobsRunError(
                    "Models configured with provider tools cannot use the API proxy "
                    "yet. Set use_api_proxy=False, offload_execution=False, and "
                    "disable_remote_inference=True to run directly through the "
                    "provider API."
                )
            # User explicitly wants API proxy mode - disable offload_execution no matter what
            self.run_config.parameters.offload_execution = False
            self._logger.info(
                "use_api_proxy=True (explicit) - disabling offload_execution for local execution with API proxy"
            )
        elif self.run_config.parameters.offload_execution:
            # offload_execution is True (from defaults or deprecated params) - ensure use_api_proxy is False
            self.run_config.parameters.use_api_proxy = False
            self._logger.info("offload_execution=True - using full remote execution")

        if (
            self.run_config.parameters.offload_execution
            and not self.run_config.parameters.disable_remote_inference
        ):
            from .exceptions import JobsRunError

            local_policy = None
            if getattr(self.survey, "scale_direction_randomization", None) is not None:
                local_policy = "Scale-direction randomization"
            elif any(
                getattr(q, "option_sample_size", None) for q in self.survey.questions
            ):
                local_policy = "Option sampling"
            if local_policy:
                raise JobsRunError(
                    f"{local_policy} is not supported by full remote job "
                    "offload yet. Run locally with disable_remote_inference=True or "
                    "offload_execution=False."
                )

        if (
            "block_order" in self.survey.question_order
            and self.run_config.parameters.offload_execution
            and not self.run_config.parameters.disable_remote_inference
        ):
            from .exceptions import JobsRunError

            raise JobsRunError(
                "Whole-block randomization requires local job execution. "
                "Use ep run --local or set offload_execution=False."
            )

        # Use new parameter (use_api_proxy) to determine if we should enable proxy mode
        if self.run_config.parameters.use_api_proxy:
            # Enable progress bar by default when using API proxy
            if self.run_config.parameters.progress_bar is False:
                self.run_config.parameters.progress_bar = True
                self._logger.info("Enabled progress bar for API proxy mode")

            key_check_start = time.time()
            self._logger.info("Checking remote inference keys")
            self._check_if_remote_keys_ok()
            self._logger.info(
                f"Remote key check completed in {time.time() - key_check_start:.3f}s"
            )

            # Pass fresh parameter to all models
            all_models = list(self.models)
            for q in getattr(self.survey, "questions", []):
                if (
                    hasattr(q, "_model")
                    and getattr(q, "question_type", None) == "thinking"
                ):
                    all_models.append(q._model)
            for model in all_models:
                model.fresh = self.run_config.parameters.fresh
                self._logger.debug(f"Set fresh={model.fresh} for model: {model.model}")
        else:
            # Pass fresh parameter to all models
            all_models = list(self.models)
            for q in getattr(self.survey, "questions", []):
                if (
                    hasattr(q, "_model")
                    and getattr(q, "question_type", None) == "thinking"
                ):
                    all_models.append(q._model)
            for model in all_models:
                model.fresh = self.run_config.parameters.fresh
                self._logger.debug(f"Set fresh={model.fresh} for model: {model.model}")

        # Setup caching
        cache_start = time.time()
        self._logger.info("Setting up caching system")
        from ..caching import CacheHandler, Cache

        if (
            self.run_config.environment.cache is None
            or self.run_config.environment.cache is True
        ):
            self.run_config.environment.cache = CacheHandler().get_cache()
        elif self.run_config.environment.cache is False:
            self.run_config.environment.cache = Cache(immediate_write=False)
        self._logger.info(f"Cache setup completed in {time.time() - cache_start:.3f}s")

        # Try to offload entire job execution to Expected Parrot servers
        remote_start = time.time()
        if self.run_config.parameters.offload_execution:
            self._logger.info("Offloading job execution to Expected Parrot servers")
            results, reason = self._remote_results(config)
        else:
            self._logger.info("Execution offloading disabled, running locally")
            results, reason = None, ""

        if results is not None:
            self._logger.info(
                f"Remote execution successful in {time.time() - remote_start:.3f}s"
            )
            return results, reason
        self._logger.info(
            f"Remote execution check completed in {time.time() - remote_start:.3f}s, proceeding with local execution"
        )

        # If we need to run locally, ensure keys and resources are ready
        local_prep_start = time.time()
        self._logger.info("Preparing for local execution")
        self._check_if_local_keys_ok()

        # Create bucket collection if it doesn't exist
        # this is respect API service request limits
        if self.run_config.environment.bucket_collection is None:
            bucket_start = time.time()
            self._logger.info("Creating bucket collection for rate limiting")
            self.run_config.environment.bucket_collection = (
                self.create_bucket_collection()
            )
            self._logger.info(
                f"Bucket collection created in {time.time() - bucket_start:.3f}s"
            )
        else:
            # Ensure models are properly added to the bucket collection
            self._logger.info("Adding models to existing bucket collection")
            for model in self.models:
                self.run_config.environment.bucket_collection.add_model(model)

        # Update bucket collection from key lookup if both exist
        if (
            self.run_config.environment.key_lookup is not None
            and self.run_config.environment.bucket_collection is not None
        ):
            self._logger.info("Updating bucket collection with key lookup")
            self.run_config.environment.bucket_collection.update_from_key_lookup(
                self.run_config.environment.key_lookup
            )

        self._logger.info(
            f"Local execution preparation completed in {time.time() - local_prep_start:.3f}s"
        )
        self._logger.info(
            f"Total _run method execution time: {time.time() - start_time:.3f}s"
        )

        return None, reason

    def then(self, method_name, *args, **kwargs) -> "Jobs":
        """Schedule a method to be called on the results object after the job runs.

        This allows for method chaining like:
        jobs.then('to_scenario_list').then('to_pandas').then('head', 10)

        Args:
        ----
            method_name: Name of the method to call on the results
            *args: Positional arguments to pass to the method
            **kwargs: Keyword arguments to pass to the method

        """
        self._post_run_methods.append((method_name, args, kwargs))
        return self

    def __getattr__(self, name):
        """Safer version of attribute access for method chaining.

        Only captures specific patterns to avoid masking real AttributeErrors.
        """
        # Safeguard: ensure _post_run_methods exists
        if "_post_run_methods" not in self.__dict__:
            raise AttributeError(
                f"'{self.__class__.__name__}' object has no attribute '{name}'"
            )

        # Only capture names that look like result methods (could be customized)
        # This is a whitelist approach - only capture known safe patterns
        safe_method_patterns = {
            "to_pandas",
            "to_dict",
            "to_csv",
            "to_json",
            "to_list",
            "select",
            "filter",
            "sort_values",
            "head",
            "tail",
            "groupby",
            "pivot",
            "melt",
            "drop",
            "rename",
            "to_scenario_list",
            "to_agent_list",
            "to_survey",
            "concatenate",
            "collapse",
            "expand",
            "first",
            "last",
        }

        if name in safe_method_patterns:

            def method_proxy(*args, **kwargs):
                self._post_run_methods.append((name, args, kwargs))
                return self

            return method_proxy

        # For unknown methods, raise AttributeError immediately
        raise AttributeError(
            f"'{self.__class__.__name__}' object has no attribute '{name}'. "
            f"Use .then('{name}', ...) for post-run method chaining."
        )

    @property
    def has_post_run_methods(self) -> bool:
        """Check if the jobs object has post-run methods."""
        return len(self._post_run_methods) > 0

    def _notify_failed_answers(self, results) -> None:
        """Say which answers failed, unless the caller passed print_exceptions=False."""
        if self.run_config.parameters.print_exceptions:
            from .run_notices import notify_failed_answers

            notify_failed_answers(results)

    def _apply_post_run_methods(self, results) -> Any:
        """Apply all post-run methods to the results object.

        Returns the transformed results object, or the original results if no methods were applied.
        """
        if not self._post_run_methods:
            return results

        from ..results import Results

        # Mapping of built-in functions to their corresponding dunder methods
        builtin_to_dunder = {
            "len": "__len__",
            "str": "__str__",
            "repr": "__repr__",
            "bool": "__bool__",
            "int": "__int__",
            "float": "__float__",
            "hash": "__hash__",
            "iter": "__iter__",
            "next": "__next__",
            "reversed": "__reversed__",
        }

        converted_object = results
        for method_info in self._post_run_methods:
            if isinstance(method_info, str):
                # Handle old format (just method name)
                method_name = method_info
                args, kwargs = (), {}
            else:
                # Handle new format (method name, args, kwargs)
                method_name, args, kwargs = method_info

            # Security: enforce the allowlist at REPLAY, not only when .then()
            # records a method. A Jobs rebuilt from stored JSON (from_dict)
            # carries attacker-controlled _post_run_methods; unchecked
            # getattr(...)(*args) would invoke any method (e.g. ggplot2 -> R,
            # to_sqlite, FileStore.write) with attacker arguments.
            if (
                not isinstance(method_name, str)
                or method_name not in _POST_RUN_ALLOWED_METHODS
                or method_name in _POST_RUN_DISALLOWED_METHODS
            ):
                raise JobsImplementationError(
                    f"Post-run method '{method_name}' is not an allowed operation."
                )

            # Convert built-in function names to their dunder method equivalents
            if method_name in builtin_to_dunder:
                method_name = builtin_to_dunder[method_name]

            try:
                converted_object = getattr(converted_object, method_name)(
                    *args, **kwargs
                )
            except AttributeError:
                raise JobsImplementationError(
                    f"Could not apply method '{method_name}' to object."
                )

        if not isinstance(converted_object, Results):
            converted_object._associated_results = results

        return converted_object

    @staticmethod
    def _cleanup_async_clients() -> None:
        """Close cached async HTTP clients to prevent 'Unclosed client session' warnings."""
        import asyncio

        async def _close():
            from ..inference_services.services.open_ai_service import OpenAIService
            from ..inference_services.services.open_ai_service_v2 import OpenAIServiceV2

            def descendants(cls):
                found = [cls]
                for child in cls.__subclasses__():
                    found.extend(descendants(child))
                return found

            service_classes = list(
                dict.fromkeys(descendants(OpenAIService) + descendants(OpenAIServiceV2))
            )
            for svc_cls in service_classes:
                for client in list(svc_cls._async_client_instances.values()):
                    try:
                        await client.close()
                    except Exception:
                        pass
                svc_cls._async_client_instances = {}

        try:
            asyncio.run(_close())
        except RuntimeError:
            # Event loop already running or closed — fall back to new loop
            loop = asyncio.new_event_loop()
            loop.run_until_complete(_close())
            loop.close()

    def _execute_with_runner(self) -> "Results":
        """Execute job locally using the Runner engine."""
        from ..runner.runner import Runner

        schedule = self.run_config.parameters.interview_schedule
        from .interview_schedule import validate_interview_schedule

        validate_interview_schedule(self, schedule, self.run_config.parameters.n)
        runner = Runner(
            max_workers=self.run_config.parameters.max_concurrency or 400,
            interview_schedule=schedule,
        )
        handle = runner.submit(
            self,
            n=(
                schedule.count
                if getattr(schedule, "kind", None) == "rounds"
                else self.run_config.parameters.n
            ),
            cache=self.run_config.environment.cache,
            stop_on_exception=self.run_config.parameters.stop_on_exception,
        )
        return handle.results(
            show_progress=self.run_config.parameters.progress_bar,
        )

    def _uses_agent_runtime(self, config):
        has_tasks = any(q.question_type == "agent_task" for q in self.survey.questions)
        if has_tasks and config.environment.agent_runtime is None:
            raise ValueError(
                "QuestionAgentTask requires an explicit agent_runtime in run()"
            )
        if not has_tasks and config.environment.agent_runtime is not None:
            raise ValueError("agent_runtime requires a survey with QuestionAgentTask")
        return has_tasks

    @with_config
    def run(self, *, config: RunConfig) -> Optional["Results"]:
        """Run the job by conducting interviews and return their results.

        This is the main entry point for executing a job. It processes all interviews
        (combinations of agents, scenarios, and models) and returns a Results object
        containing all responses and metadata.

        Parameters
        ----------
        config : RunConfig
            Configuration object containing runtime parameters and environment settings
        agent_runtime : AgentRuntime, optional
            Required for surveys containing QuestionAgentTask. Orchestrate locally,
            using one fresh sandbox per interview and no response cache.
        n : int, optional
            Number of iterations to run each interview (default: 1)
        progress_bar : bool, optional
            Whether to show a progress bar (default: False)
        stop_on_exception : bool, optional
            Whether to stop the job if an exception is raised (default: False)
        check_api_keys : bool, optional
            Whether to verify API keys before running (default: False)
        verbose : bool, optional
            Whether to print extra messages during execution (default: True)
        print_exceptions : bool, optional
            Whether to print exceptions as they occur (default: True)
        remote_cache_description : str, optional
            Description for entries in the remote cache
        remote_inference_description : str, optional
            Description for the remote inference job
        remote_inference_results_visibility : VisibilityType, optional
            Visibility of results on Coop ("private", "public", "unlisted")
        disable_remote_cache : bool, optional
            Whether to disable the remote cache (default: False)
        disable_remote_inference : bool, optional
            [DEPRECATED] Whether to disable remote inference proxy mode (default: False). Use 'use_api_proxy' instead.
        use_remote_inference_endpoint : bool, optional
            [DEPRECATED] Whether to use the old remote inference endpoint (default: False). Use 'offload_execution' instead.
        use_api_proxy : bool, optional
            Whether to proxy API calls through Expected Parrot (default: True)
        offload_execution : bool, optional
            Whether to offload entire job execution to Expected Parrot servers (default: False)
        fresh : bool, optional
            Whether to ignore cache and force new results (default: False)
        skip_retry : bool, optional
            Whether to skip retrying failed interviews (default: False)
        raise_validation_errors : bool, optional
            Whether to raise validation errors (default: False)
        background : bool, optional
            Whether to run in background mode (default: False)
        job_uuid : str, optional
            UUID for the job, used for tracking
        cache : Cache, optional
            Cache object to store results
        bucket_collection : BucketCollection, optional
            Object to track API keys
        key_lookup : KeyLookup, optional
            Object to manage API keys
        memory_threshold : int, optional
            Memory threshold in bytes for the Results object's SQLList,
            controlling when data is offloaded to SQLite storage
        new_format : bool, optional
            If True, uses remote_inference_create method, if False uses old_remote_inference_create method (default: True)
        expected_parrot_api_key : str, optional
            Custom EXPECTED_PARROT_API_KEY to use for this job run
        alert_on_completion_config : dict or AlertOnCompletionConfig, optional
            Config for job completion alerts (email and/or webhooks). Pass a dict with
            "email" (bool), "webhooks" (list of {"url": str}, max 3 items), and optional
            "filters" ({"status": a terminal status or list of them}) to only alert on
            certain outcomes, e.g. {"email": True, "filters": {"status": "failed"}}.
        results_description : str, optional
            Description for the initial results object. Only used with remote inference
            (offloaded execution).

        Returns
        -------
            Results: A Results object containing all responses and metadata

        Notes
        -----
            - This method will first try to use remote inference if available
            - If remote inference is unavailable (no EP API key, connection error, or setting disabled),
              a JobsRunError is raised unless disable_remote_inference=True is explicitly passed
            - For long-running jobs, consider using progress_bar=True
            - For maximum performance, ensure appropriate caching is configured

        Example:
            >>> from edsl.jobs import Jobs
            >>> from edsl.caching import Cache
            >>> job = Jobs.example()
            >>> from edsl import Model
            >>> m = Model('test')
            >>> results = job.by(m).run(cache=Cache(), progress_bar=False, n=2, disable_remote_inference=True)
            ...

        """

        if self._uses_agent_runtime(config):
            from ..utilities.decorators import jupyter_nb_handler

            return jupyter_nb_handler(self.run_async)(config=config)

        self._logger.info("Starting job execution")
        self._logger.info(
            f"Job configuration: {self.num_interviews} total interviews, "
            f"api_proxy={'enabled' if config.parameters.use_api_proxy else 'disabled'}, "
            f"offload_execution={'enabled' if config.parameters.offload_execution else 'disabled'}, "
            f"progress_bar={config.parameters.progress_bar}"
        )

        if self._depends_on is not None:
            self._logger.info("Checking job dependencies")
            prior_results = self._depends_on.run(config=config)
            self = self.by(prior_results)
            self._logger.info("Job dependencies resolved successfully")

        self._logger.info("Starting pre-run setup and configuration")
        potentially_completed_results, reason = self._run(config)

        if potentially_completed_results is not None:
            self._logger.info(
                "Job completed via remote execution, applying post-run methods"
            )
            self._notify_failed_answers(potentially_completed_results)
            return self._apply_post_run_methods(potentially_completed_results)

        if reason and "insufficient funds" in reason:
            self._logger.info(f"Job cancelled due to insufficient funds: {reason}")
            print("❌ Job cancelled before execution")
            print(f"💰 {reason}")
            print("🔗 Add credits at: https://www.expectedparrot.com/home/credits")
            return None

        self._logger.info("Starting local execution with Runner")
        try:
            results = self._execute_with_runner()
        finally:
            # Close cached async HTTP clients on success, failure, or cancellation.
            self._cleanup_async_clients()

        self._notify_failed_answers(results)

        self._logger.info("Applying post-run methods to results")
        final_results = self._apply_post_run_methods(results)

        self._logger.info(
            f"Job execution completed successfully with {len(final_results) if final_results else 0} results"
        )
        return final_results

    def run_batch(self, num_batches: int, **kwargs) -> Optional["Results"]:
        """Run the job by splitting interviews into batches and running them separately.

        This method splits all interviews into the specified number of batches, shuffles
        them to ensure even distribution of models/agents/scenarios across batches,
        runs each batch as a separate job, and then merges the results while preserving
        the original ordering.

        Parameters
        ----------
        config : RunConfig
            Configuration object containing runtime parameters and environment settings
        num_batches : int
            Number of batches to split the interviews into
        n : int, optional
            Number of iterations to run each interview (default: 1)
        progress_bar : bool, optional
            Whether to show a progress bar (default: False)
        stop_on_exception : bool, optional
            Whether to stop the job if an exception is raised (default: False)
        check_api_keys : bool, optional
            Whether to verify API keys before running (default: False)
        verbose : bool, optional
            Whether to print extra messages during execution (default: True)
        print_exceptions : bool, optional
            Whether to print exceptions as they occur (default: True)
        remote_cache_description : str, optional
            Description for entries in the remote cache
        remote_inference_description : str, optional
            Description for the remote inference job
        remote_inference_results_visibility : VisibilityType, optional
            Visibility of results on Coop ("private", "public", "unlisted")
        disable_remote_cache : bool, optional
            Whether to disable the remote cache (default: False)
        disable_remote_inference : bool, optional
            [DEPRECATED] Whether to disable remote inference proxy mode (default: False). Use 'use_api_proxy' instead.
        use_remote_inference_endpoint : bool, optional
            [DEPRECATED] Whether to use the old remote inference endpoint (default: False). Use 'offload_execution' instead.
        use_api_proxy : bool, optional
            Whether to proxy API calls through Expected Parrot (default: True)
        offload_execution : bool, optional
            Whether to offload entire job execution to Expected Parrot servers (default: False)
        fresh : bool, optional
            Whether to ignore cache and force new results (default: False)
        skip_retry : bool, optional
            Whether to skip retrying failed interviews (default: False)
        raise_validation_errors : bool, optional
            Whether to raise validation errors (default: False)
        background : bool, optional
            Whether to run in background mode (default: False)
        job_uuid : str, optional
            UUID for the job, used for tracking
        cache : Cache, optional
            Cache object to store results
        bucket_collection : BucketCollection, optional
            Object to track API keys
        key_lookup : KeyLookup, optional
            Object to manage API keys
        memory_threshold : int, optional
            Memory threshold in bytes for the Results object's SQLList,
            controlling when data is offloaded to SQLite storage
        new_format : bool, optional
            If True, uses remote_inference_create method, if False uses old_remote_inference_create method (default: True)
        expected_parrot_api_key : str, optional
            Custom EXPECTED_PARROT_API_KEY to use for this job run

        Returns
        -------
            Results: A Results object containing all responses and metadata

        Notes
        -----
            - This method is useful for large jobs that need to be split for resource management
            - Interviews are shuffled before splitting to ensure even distribution across batches
            - The final results maintain the original interview ordering regardless of batch execution order
            - Each batch runs as a completely separate job, allowing for different execution environments
            - Shared-state or ordered jobs must use run(), or num_batches=1,
              because splitting them would change state scope and execution order

        Example:
            >>> from edsl.jobs import Jobs
            >>> from edsl import Model
            >>> job = Jobs.example().by(Model('test'))
            >>> results = job.run_batch(num_batches=2, disable_remote_inference=True, progress_bar=False) # doctest: +ELLIPSIS
            >>> len(results) > 0
            True

        """
        import random
        from ..results import Results
        from ..tasks import TaskHistory
        from .data_structures import RunEnvironment, RunParameters, RunConfig

        if num_batches <= 0:
            raise ValueError("num_batches must be greater than 0")

        schedule = kwargs.get(
            "interview_schedule", self.run_config.parameters.interview_schedule
        )
        has_state = bool(
            self.survey._state_reads
            or self.survey._state_writes
            or self.survey._state_before_writes
        )
        if has_state or schedule != "concurrent":
            if num_batches == 1:
                return self.run(**kwargs)
            from .exceptions import JobsValueError

            raise JobsValueError(
                "run_batch() cannot split shared-state or ordered jobs into "
                "independent batches. Use run() or num_batches=1 to preserve "
                "shared state and the interview schedule."
            )

        # Manually create config from kwargs like @with_config would do
        parameter_fields = {
            name: field.default
            for name, field in RunParameters.__dataclass_fields__.items()
        }
        environment_fields = {
            name: field.default
            for name, field in RunEnvironment.__dataclass_fields__.items()
        }

        environment = RunEnvironment(
            **{k: v for k, v in kwargs.items() if k in environment_fields}
        )
        parameters = RunParameters(
            **{k: v for k, v in kwargs.items() if k in parameter_fields}
        )
        config = RunConfig(environment=environment, parameters=parameters)

        self._logger.info(f"Starting batch execution with {num_batches} batches")
        self._logger.info(
            f"Job configuration: {self.num_interviews} total interviews, "
            f"remote_inference={'disabled' if config.parameters.disable_remote_inference else 'enabled'}, "
            f"progress_bar={config.parameters.progress_bar}"
        )

        # Handle job dependencies first
        if self._depends_on is not None:
            self._logger.info("Checking job dependencies")
            prior_results = self._depends_on.run(config=config)
            self = self.by(prior_results)
            self._logger.info("Job dependencies resolved successfully")

        # Get all interviews and create a list with original indices
        self._logger.info("Generating interviews and preserving original ordering")
        all_interviews = list(self.generate_interviews())
        total_interviews = len(all_interviews)

        if num_batches > total_interviews:
            self._logger.warning(
                f"num_batches ({num_batches}) is greater than total interviews ({total_interviews}), adjusting to {total_interviews}"
            )
            num_batches = total_interviews

        # Create (interview, original_index) pairs
        indexed_interviews = list(enumerate(all_interviews))

        # Shuffle to ensure even distribution of models/agents/scenarios across batches
        random.shuffle(indexed_interviews)
        self._logger.info("Shuffled interviews for even distribution across batches")

        # Split into batches
        batch_size = len(indexed_interviews) // num_batches
        remainder = len(indexed_interviews) % num_batches

        batches = []
        start_idx = 0
        for i in range(num_batches):
            # Add one extra interview to the first 'remainder' batches
            current_batch_size = batch_size + (1 if i < remainder else 0)
            end_idx = start_idx + current_batch_size
            batches.append(indexed_interviews[start_idx:end_idx])
            start_idx = end_idx

        self._logger.info(
            f"Split interviews into {num_batches} batches: {[len(batch) for batch in batches]}"
        )

        # Run each batch separately
        batch_results = []
        for i, batch in enumerate(batches):
            if not batch:  # Skip empty batches
                continue

            self._logger.info(
                f"Running batch {i + 1}/{num_batches} with {len(batch)} interviews"
            )

            # Extract just the interviews (without original indices) for this batch
            batch_interviews = [interview for _, interview in batch]

            # Create a job for this batch
            batch_job = Jobs.from_interviews(batch_interviews)

            # Run the batch job with the same config
            batch_result = batch_job.run(config=config)

            if batch_result is not None:
                # Add original indices back to results for proper ordering
                for j, result in enumerate(batch_result.data):
                    if j < len(batch):  # Safety check
                        original_index = batch[j][0]  # Get original index from batch
                        result.order = original_index
                    else:
                        self._logger.warning(
                            f"Batch {i + 1}: more results ({len(batch_result.data)}) than expected ({len(batch)})"
                        )

                batch_results.append(batch_result)
                self._logger.info(
                    f"Batch {i + 1} completed with {len(batch_result)} results"
                )
            else:
                self._logger.warning(f"Batch {i + 1} returned None results")

        if not batch_results:
            self._logger.warning("No batch results to merge")
            return None

        # Merge all batch results while preserving original order
        self._logger.info("Merging batch results and restoring original order")
        final_results = Results(survey=self.survey, data=[], task_history=TaskHistory())

        # Collect all individual results from all batches
        all_results = []
        all_task_histories = []
        for batch_result in batch_results:
            all_results.extend(batch_result.data)
            # Collect task histories for merging
            if batch_result.task_history:
                all_task_histories.append(batch_result.task_history)

        # Sort results by their original order
        all_results.sort(key=lambda x: x.order)
        final_results.data = all_results

        # Merge task histories - create a new TaskHistory with all interviews
        if all_task_histories:
            merged_task_history = TaskHistory()
            for task_history in all_task_histories:
                # Add each interview from the task history to the merged one
                for interview in task_history.total_interviews:
                    merged_task_history.add_interview(interview)
            final_results.task_history = merged_task_history

        # Merge other attributes from the first batch result
        if batch_results:
            first_batch = batch_results[0]
            final_results.cache = first_batch.cache
            # Only set bucket_collection if it exists on the first batch
            if hasattr(first_batch, "bucket_collection"):
                final_results.bucket_collection = first_batch.bucket_collection

        self._logger.info("Applying post-run methods to merged results")
        final_results = self._apply_post_run_methods(final_results)

        self._logger.info(
            f"Batch execution completed successfully with {len(final_results) if final_results else 0} results"
        )
        return final_results

    @with_config
    async def run_async(self, *, config: RunConfig) -> "Results":
        """Asynchronously runs the job by conducting interviews and returns their results.

        This method is the asynchronous version of `run()`. It has the same functionality and
        parameters but can be awaited in an async context for better integration with
        asynchronous code.

        Parameters
        ----------
        config : RunConfig
            Configuration object containing runtime parameters and environment settings
        agent_runtime : AgentRuntime, optional
            Required for surveys containing QuestionAgentTask. Orchestrate locally,
            using one fresh sandbox per interview and no response cache.
        n : int, optional
            Number of iterations to run each interview (default: 1)
        progress_bar : bool, optional
            Whether to show a progress bar (default: False)
        stop_on_exception : bool, optional
            Whether to stop the job if an exception is raised (default: False)
        check_api_keys : bool, optional
            Whether to verify API keys before running (default: False)
        verbose : bool, optional
            Whether to print extra messages during execution (default: True)
        print_exceptions : bool, optional
            Whether to print exceptions as they occur (default: True)
        remote_cache_description : str, optional
            Description for entries in the remote cache
        remote_inference_description : str, optional
            Description for the remote inference job
        remote_inference_results_visibility : VisibilityType, optional
            Visibility of results on Coop ("private", "public", "unlisted")
        disable_remote_cache : bool, optional
            Whether to disable the remote cache (default: False)
        disable_remote_inference : bool, optional
            [DEPRECATED] Whether to disable remote inference proxy mode (default: False). Use 'use_api_proxy' instead.
        use_remote_inference_endpoint : bool, optional
            [DEPRECATED] Whether to use the old remote inference endpoint (default: False). Use 'offload_execution' instead.
        use_api_proxy : bool, optional
            Whether to proxy API calls through Expected Parrot (default: True)
        offload_execution : bool, optional
            Whether to offload entire job execution to Expected Parrot servers (default: False)
        fresh : bool, optional
            Whether to ignore cache and force new results (default: False)
        skip_retry : bool, optional
            Whether to skip retrying failed interviews (default: False)
        raise_validation_errors : bool, optional
            Whether to raise validation errors (default: False)
        background : bool, optional
            Whether to run in background mode (default: False)
        job_uuid : str, optional
            UUID for the job, used for tracking
        cache : Cache, optional
            Cache object to store results
        bucket_collection : BucketCollection, optional
            Object to track API calls
        key_lookup : KeyLookup, optional
            Object to manage API keys
        memory_threshold : int, optional
            Memory threshold in bytes for the Results object's SQLList,
            controlling when data is offloaded to SQLite storage
        new_format : bool, optional
            If True, uses remote_inference_create method, if False uses old_remote_inference_create method (default: True)
        expected_parrot_api_key : str, optional
            Custom EXPECTED_PARROT_API_KEY to use for this job run

        Returns
        -------
            Results: A Results object containing all responses and metadata

        Notes
        -----
            - This method should be used in async contexts (e.g., with `await`)
            - For non-async contexts, use the `run()` method instead
            - This method is particularly useful in notebook environments or async applications

        Example:
            >>> import asyncio
            >>> from edsl.jobs import Jobs
            >>> from edsl.caching import Cache
            >>> job = Jobs.example()
            >>> # In an async context
            >>> async def run_job():
            ...     results = await job.run_async(cache=Cache(), progress_bar=True)
            ...     return results

        """
        if self._uses_agent_runtime(config):
            from ..agent_tasks.runner import run_agents

            return self._apply_post_run_methods(await run_agents(self, config))

        potentially_completed_results, reason = self._run(config)

        # If remote execution completed, return those results immediately
        if potentially_completed_results is not None:
            self._notify_failed_answers(potentially_completed_results)
            return self._apply_post_run_methods(potentially_completed_results)

        # If job was cancelled due to insufficient funds, mirror run() behavior
        if reason == "insufficient funds":
            return None

        # Otherwise, proceed with local async execution
        results = await self._execute_with_remote_cache(run_job_async=True)
        self._notify_failed_answers(results)
        return results

    def __repr__(self) -> str:
        """Return a string representation of the Jobs instance.

        Uses traditional repr format when running doctests, otherwise uses
        rich-based display for better readability.
        """
        import os

        if os.environ.get("EDSL_RUNNING_DOCTESTS") == "True":
            return self._eval_repr_()

        result = self._summary_repr()
        info = self._store_info_line()
        if info:
            result = result.rstrip() + "\n" + info
        return result

    def _eval_repr_(self) -> str:
        """Return an eval-able string representation of the Jobs instance.

        This representation can be used with eval() to recreate the Jobs object.
        Used primarily for doctests and debugging.
        """
        # Use _eval_repr_() on components to ensure eval-able representation
        survey_repr = (
            self.survey._eval_repr_()
            if hasattr(self.survey, "_eval_repr_")
            else repr(self.survey)
        )
        agents_repr = (
            self.agents._eval_repr_()
            if hasattr(self.agents, "_eval_repr_")
            else repr(self.agents)
        )
        models_repr = (
            self.models._eval_repr_()
            if hasattr(self.models, "_eval_repr_")
            else repr(self.models)
        )
        scenarios_repr = (
            self.scenarios._eval_repr_()
            if hasattr(self.scenarios, "_eval_repr_")
            else repr(self.scenarios)
        )

        return f"Jobs(survey={survey_repr}, agents={agents_repr}, models={models_repr}, scenarios={scenarios_repr})"

    def info(self) -> list:
        """Return display sections as (title, Dataset) pairs."""
        from edsl.dataset import Dataset

        components = []
        counts = []
        details = []

        if self.survey:
            names = [q.question_name for q in self.survey.questions]
            components.append("Survey")
            counts.append(str(len(self.survey.questions)))
            details.append(", ".join(names) if names else "")

        num_agents = len(self.agents) if self.agents else 0
        agent_detail = ""
        if num_agents > 0 and hasattr(self.agents, "trait_keys"):
            keys = sorted(self.agents.trait_keys)
            if keys:
                agent_detail = f"traits: {', '.join(keys)}"
        components.append("Agents")
        counts.append(str(num_agents))
        details.append(agent_detail)

        num_models = len(self.models) if self.models else 0
        model_names = []
        if num_models > 0:
            for model in list(self.models):
                model_names.append(
                    str(getattr(model, "model", getattr(model, "_model_", "unknown")))
                )
        components.append("Models")
        counts.append(str(num_models))
        details.append(", ".join(model_names))

        num_scenarios = len(self.scenarios) if self.scenarios else 0
        scenario_detail = ""
        if num_scenarios > 0 and hasattr(self.scenarios, "parameters"):
            params = sorted(self.scenarios.parameters)
            if params:
                scenario_detail = f"keys: {', '.join(params)}"
        components.append("Scenarios")
        counts.append(str(num_scenarios))
        details.append(scenario_detail)

        summary = Dataset(
            [
                {"Component": components},
                {"Count": counts},
                {"Details": details},
            ]
        )
        return [("Jobs", summary)]

    def _summary_repr(self) -> str:
        """Generate a summary representation of the Jobs as a Rich table."""
        from ..utilities.summary_table import ColumnDef, render_summary_table

        num_interviews = self.num_interviews
        title = f"Jobs ({num_interviews} interview{'s' if num_interviews != 1 else ''})"

        columns = [
            ColumnDef("Component", style="bold green", no_wrap=True),
            ColumnDef("Count", style="dim", no_wrap=True, justify="right"),
            ColumnDef("Details"),
        ]

        rows: list[tuple] = []

        # Survey
        if self.survey:
            num_q = len(self.survey.questions)
            names = [q.question_name for q in self.survey.questions]
            rows.append(
                (
                    "Survey",
                    str(num_q),
                    ", ".join(names) if names else "",
                )
            )

        # Agents
        num_agents = len(self.agents) if self.agents else 0
        agent_detail = ""
        if num_agents > 0 and hasattr(self.agents, "trait_keys"):
            keys = sorted(self.agents.trait_keys)
            if keys:
                agent_detail = f"traits: {', '.join(keys)}"
        rows.append(("Agents", str(num_agents), agent_detail))

        # Models
        num_models = len(self.models) if self.models else 0
        model_names = []
        if num_models > 0:
            for model in list(self.models):
                model_names.append(
                    getattr(model, "model", getattr(model, "_model_", "unknown"))
                )
        rows.append(("Models", str(num_models), ", ".join(model_names)))

        # Scenarios
        num_scenarios = len(self.scenarios) if self.scenarios else 0
        scenario_detail = ""
        if num_scenarios > 0 and hasattr(self.scenarios, "parameters"):
            params = sorted(self.scenarios.parameters)
            if params:
                scenario_detail = f"keys: {', '.join(params)}"
        rows.append(("Scenarios", str(num_scenarios), scenario_detail))

        return render_summary_table(title=title, columns=columns, rows=rows)

    def _summary(self):
        return {
            "questions": len(self.survey),
            "agents": len(self.agents or [1]),
            "models": len(self.models or [1]),
            "scenarios": len(self.scenarios or [1]),
        }

    def __len__(self) -> int:
        """Return the number of interviews that will be conducted for one iteration of this job.

        An interview is the result of one survey, taken by one agent, with one model, with one scenario.

        >>> from edsl.jobs import Jobs
        >>> len(Jobs.example())
        4
        """
        # If we have pre-stored interviews (from from_interviews method), count those
        if hasattr(self, "_interviews") and self._interviews:
            return len(self._interviews)

        if self._assignment_plan is not None or self._include_expression is not None:
            return len(self.assignment_plan)

        number_of_interviews = (
            len(self.agents or [1])
            * len(self.scenarios or [1])
            * len(self.models or [1])
        )
        return number_of_interviews

    def to(
        self, question_or_survey_or_jobs: Union["Question", "Survey", "Jobs"]
    ) -> "Jobs":
        """Create a new :class:`Jobs` instance from *self* and a target object.

        The target can be one of the following:

        • `Question` – A single question which will be wrapped in a one-question
          survey.
        • `Survey` – A survey object that will be used directly.
        • `Jobs`   – An existing *Jobs* object. In this case the target *Jobs*
          is **returned unchanged**, but its ``_depends_on`` attribute is set to
          reference *self*, establishing an execution dependency chain.

        Args:
        ----
            question_or_survey_or_jobs (Union[Question, Survey, Jobs]):
                The object used to build (or identify) the new *Jobs* instance.

        Returns:
        -------
            Jobs: A new *Jobs* instance that depends on the current instance, or
            the target *Jobs* instance when the target itself is a *Jobs*.

        Raises:
        ------
            ValueError: If *question_or_survey_or_jobs* is not one of the
                supported types.

        Examples:
        --------
            The following doctest demonstrates sending one job to another and
            verifying the dependency link via the private ``_depends_on``
            attribute::

                >>> from edsl.jobs import Jobs
                >>> base_job = Jobs.example()
                >>> downstream_job = Jobs.example()
                >>> new_job = base_job.to(downstream_job)
                >>> new_job is downstream_job  # the same object is returned
                True
                >>> new_job._depends_on is base_job  # dependency recorded
                True

        """
        from ..questions import QuestionBase
        from ..surveys import Survey

        type_handlers = {
            QuestionBase: lambda q: Jobs(survey=Survey(questions=[q])),
            Survey: lambda s: Jobs(survey=s),
            Jobs: lambda j: j,
        }
        handler = next(
            (
                fn
                for t, fn in type_handlers.items()
                if isinstance(question_or_survey_or_jobs, t)
            ),
            None,
        )

        if handler is None:
            raise ValueError(f"Invalid type: {type(question_or_survey_or_jobs)}")

        new_jobs = handler(question_or_survey_or_jobs)
        new_jobs._depends_on = self
        return new_jobs

    def duplicate(self):
        """Create a duplicate copy of this Jobs instance.

        Returns
        -------
            Jobs: A new Jobs instance that is a copy of this one.

        """
        return Jobs.from_dict(self.to_dict())

    def to_jsonl(self, filename=None, root=None, message="", **kwargs):
        """Export as JSONL with an inline Jobs dictionary payload."""
        from .jobs_serializer import JobsSerializer

        return JobsSerializer(self).to_jsonl(
            filename=filename, root=root, message=message
        )

    @classmethod
    def from_jsonl(cls, source, root=None, **kwargs):
        """Load a Jobs from a JSONL file."""
        from .jobs_serializer import JobsSerializer

        return JobsSerializer.from_jsonl(source, root=root)

    def to_dict(self, add_edsl_version=True, full_dict=None):
        """Convert the Jobs instance to a dictionary representation.

        Args:
        ----
            add_edsl_version: Whether to include EDSL version information.
            full_dict: Additional dictionary to merge (currently unused).

        Returns:
        -------
            dict: Dictionary representation of this Jobs instance.

        """
        assignment_metadata = self._assignment_metadata()
        d = {
            "survey": self.survey.to_dict(add_edsl_version=add_edsl_version),
            "agents": [
                agent.to_dict(add_edsl_version=add_edsl_version)
                for agent in self.agents
            ],
            "models": [
                model.to_dict(add_edsl_version=add_edsl_version)
                for model in self.models
            ],
            "scenarios": [
                scenario.to_dict(add_edsl_version=add_edsl_version)
                for scenario in self.scenarios
            ],
        }

        schedule = self.run_config.parameters.interview_schedule
        if schedule != "concurrent":
            from .interview_schedule import InterviewSchedule

            d["interview_schedule"] = (
                schedule.to_dict()
                if isinstance(schedule, InterviewSchedule)
                else schedule
            )

        # Add _post_run_methods if not empty
        if self._post_run_methods:
            d["_post_run_methods"] = self._post_run_methods

        # Add _depends_on if not None
        if self._depends_on is not None:
            d["_depends_on"] = self._depends_on.to_dict(
                add_edsl_version=add_edsl_version
            )

        d.update(assignment_metadata)

        if self._treatment_assignment is not None:
            d["treatment_assignment"] = self._treatment_assignment.to_dict()

        if add_edsl_version:
            from .. import __version__

            d["edsl_version"] = __version__
            d["edsl_class_name"] = "Jobs"

        return d

    def table(self):
        """Return a table view of the job's prompts.

        Returns
        -------
            Table representation of the job's prompts.

        """
        return self.prompts().to_scenario_list().table()

    @classmethod
    @remove_edsl_version
    def from_dict(cls, data: dict) -> Jobs:
        """Create a Jobs instance from a dictionary."""
        from ..surveys import Survey
        from ..agents import Agent
        from ..language_models import LanguageModel
        from ..scenarios import Scenario

        # Create the base Jobs instance
        job = cls(
            survey=Survey.from_dict(data["survey"]),
            agents=[Agent.from_dict(agent) for agent in data["agents"]],
            models=[LanguageModel.from_dict(model) for model in data["models"]],
            scenarios=[Scenario.from_dict(scenario) for scenario in data["scenarios"]],
        )

        if "interview_schedule" in data:
            from .interview_schedule import InterviewSchedule

            schedule = data["interview_schedule"]
            if isinstance(schedule, dict):
                schedule = InterviewSchedule.from_dict(schedule)
            job.run_config.parameters.interview_schedule = schedule

        # Restore _post_run_methods if present
        if "_post_run_methods" in data:
            job._post_run_methods = data["_post_run_methods"]

        # Restore _depends_on if present
        if "_depends_on" in data:
            job._depends_on = cls.from_dict(data["_depends_on"])

        job._restore_assignment_metadata(data)

        if "treatment_assignment" in data:
            job.set_treatment_assignment(data["treatment_assignment"])

        return job

    def __eq__(self, other: Jobs) -> bool:
        """Return True if the Jobs instance is the same as another Jobs instance.

        >>> from edsl.jobs import Jobs
        >>> Jobs.example() == Jobs.example()
        True

        """
        return hash(self) == hash(other)

    @classmethod
    def example(
        cls,
        throw_exception_probability: float = 0.0,
        randomize: bool = False,
        test_model=False,
    ) -> Jobs:
        """Return an example Jobs instance.

        :param throw_exception_probability: the probability that an exception will be thrown when answering a question. This is useful for testing error handling.
        :param randomize: whether to randomize the job by adding a random string to the period
        :param test_model: whether to use a test model

        >>> Jobs.example()
        Jobs(...)

        """
        import random
        from uuid import uuid4
        from ..questions import QuestionMultipleChoice
        from ..agents import Agent
        from ..scenarios import Scenario

        addition = "" if not randomize else str(uuid4())

        if test_model:
            from ..language_models import LanguageModel

            m = LanguageModel.example(test_model=True)

        # (status, question, period)
        agent_answers = {
            ("Joyful", "how_feeling", "morning"): "OK",
            ("Joyful", "how_feeling", "afternoon"): "Great",
            ("Joyful", "how_feeling_yesterday", "morning"): "Great",
            ("Joyful", "how_feeling_yesterday", "afternoon"): "Good",
            ("Sad", "how_feeling", "morning"): "Terrible",
            ("Sad", "how_feeling", "afternoon"): "OK",
            ("Sad", "how_feeling_yesterday", "morning"): "OK",
            ("Sad", "how_feeling_yesterday", "afternoon"): "Terrible",
        }

        def answer_question_directly(self, question, scenario):
            """Return the answer to a question. This is a method that can be added to an agent."""
            if random.random() < throw_exception_probability:
                from .exceptions import JobsErrors

                raise JobsErrors("Simulated error during question answering")
            return agent_answers[
                (self.traits["status"], question.question_name, scenario["period"])
            ]

        sad_agent = Agent(traits={"status": "Sad"})
        joy_agent = Agent(traits={"status": "Joyful"})

        sad_agent.add_direct_question_answering_method(answer_question_directly)
        joy_agent.add_direct_question_answering_method(answer_question_directly)

        q1 = QuestionMultipleChoice(
            question_text="How are you this {{ period }}?",
            question_options=["Good", "Great", "OK", "Terrible"],
            question_name="how_feeling",
        )
        q2 = QuestionMultipleChoice(
            question_text="How were you feeling yesterday {{ period }}?",
            question_options=["Good", "Great", "OK", "Terrible"],
            question_name="how_feeling_yesterday",
        )
        from ..surveys import Survey
        from ..scenarios import ScenarioList

        base_survey = Survey(questions=[q1, q2])

        scenarios = [
            Scenario({"period": f"morning{addition}"}),
            Scenario({"period": "afternoon"}),
        ]
        scenario_list = ScenarioList(data=scenarios)
        if test_model:
            job = base_survey.by(m).by(scenario_list).by(joy_agent, sad_agent)
        else:
            job = base_survey.by(scenario_list).by(joy_agent, sad_agent)

        assert len(scenario_list) == 2

        return job

    def code(self):
        """Return the code to create this instance."""
        raise JobsImplementationError("Code generation not implemented yet")

    def humanize(
        self,
        human_survey_name: str = "New survey",
        scenario_list_method: Optional[
            Literal["randomize", "loop", "single_scenario", "ordered"]
        ] = None,
        survey_description: Optional[str] = None,
        survey_alias: Optional[str] = None,
        survey_visibility: Optional["VisibilityType"] = "private",
        agent_list_description: Optional[str] = None,
        agent_list_alias: Optional[str] = None,
        agent_list_visibility: Optional["VisibilityType"] = "private",
        scenario_list_description: Optional[str] = None,
        scenario_list_alias: Optional[str] = None,
        scenario_list_visibility: Optional["VisibilityType"] = "private",
        humanize_schema: Optional[Dict[str, Any]] = None,
        delivery_map: Optional["DeliveryMap"] = None,
    ):
        """Send survey, scenarios, and agents to Coop.

        Then, create a project on Coop so you can share the survey with human respondents.
        """
        from edsl.coop import Coop
        from edsl.coop.exceptions import CoopValueError
        from ..scenarios import Scenario
        from ..surveys import Survey

        if self._treatment_assignment is not None:
            raise CoopValueError(
                "Humanize does not support treatment assignment schedules. "
                "Clear the schedule before publishing this job."
            )

        if len(self.models) > 0:
            raise CoopValueError("We don't support humanize with models yet.")

        if len(self.scenarios) > 0 and scenario_list_method is None:
            raise CoopValueError(
                "You must specify both a scenario list and a scenario list method to use scenarios with your survey."
            )
        elif len(self.scenarios) == 0 and scenario_list_method is not None:
            raise CoopValueError(
                "You must specify both a scenario list and a scenario list method to use scenarios with your survey."
            )
        elif scenario_list_method == "loop":
            questions, long_scenario_list = self.survey.to_long_format(self.scenarios)

            # Replace the questions with new ones from the loop method
            self.survey = Survey(questions)
            self.scenarios = long_scenario_list

            if len(self.scenarios) != 1:
                raise CoopValueError("Something went wrong with the loop method.")
        elif len(self.scenarios) != 1 and scenario_list_method == "single_scenario":
            raise CoopValueError(
                "The single_scenario method requires exactly one scenario. "
                "If you have a scenario list with multiple scenarios, try using the randomize or loop methods."
            )

        if len(self.scenarios) == 0:
            scenario_list = None
        else:
            scenario_list = self.scenarios

        if len(self.agents) == 0:
            agent_list = None
        else:
            agent_list = self.agents

        c = Coop()
        human_survey_details = c.create_human_survey(
            survey=self.survey,
            agent_list=agent_list,
            scenario_list=scenario_list,
            scenario_list_method=scenario_list_method,
            human_survey_name=human_survey_name,
            survey_description=survey_description,
            survey_alias=survey_alias,
            survey_visibility=survey_visibility,
            agent_list_description=agent_list_description,
            agent_list_alias=agent_list_alias,
            agent_list_visibility=agent_list_visibility,
            scenario_list_description=scenario_list_description,
            scenario_list_alias=scenario_list_alias,
            scenario_list_visibility=scenario_list_visibility,
            humanize_schema=humanize_schema,
            delivery_map=delivery_map,
        )
        return Scenario(human_survey_details)

    def to_pdf(
        self,
        filename: Optional[str] = None,
        *,
        title: str = "Survey",
        humanize_schema: Optional[dict] = None,
        transcribe_model: Optional[str] = None,
        card_logo=None,
    ):
        """Print one scannable paper version per scenario (requires edsl[paper]).

        Photocopy each version as often as needed: every complete scanned copy
        becomes one Result when read with read_scans, using this same Job, title
        and schema. The Job must not contain agents. Nothing is uploaded.
        transcribe_model names the vision model that will read handwriting; the
        form then prints a notice that AI may read it.
        card_logo is an image file or bytes for a card's logo. Without it, a
        schema's card logo is fetched from your asset library.

        Returns a FileStore holding the PDF.
        """
        import warnings

        from ..surveys.paper import pdf_file
        from ..surveys.paper_card import load_card_logo
        from ..surveys.paper_local import build_forms

        data, form = build_forms(
            self,
            title,
            humanize_schema=humanize_schema,
            transcribe_model=transcribe_model,
            card_logo=load_card_logo(humanize_schema, card_logo),
        )
        for warning in form["warnings"]:
            warnings.warn(warning, UserWarning, stacklevel=2)
        return pdf_file(data, filename)

    def read_scans(
        self,
        scans,
        *,
        title: str = "Survey",
        humanize_schema: Optional[dict] = None,
        corrections: Optional[dict] = None,
        readings=None,
        transcribe_model=None,
        review_dir: Optional[str] = None,
        report: Optional[dict] = None,
        **run_options,
    ) -> "Results":
        """Read scans of forms printed by to_pdf into Results (requires edsl[paper]).

        scans is a path or list of paths to PDFs or images, one sheet per page.
        Each page 1 starts a copy; its later pages must follow in order. Circles,
        X marks on scales, brackets and drawings are read automatically.

        Clear marks are decided automatically and explained in each answer's
        comment. With transcribe_model, a vision model reads handwriting and
        anything else unsettled. What remains is listed in report["review"];
        report["review_survey"] is a Job for people to settle it in Humanize,
        whose responses go back in as readings. corrections
        ({"copy-0001": {"field": value}}) override everything. Other keyword
        arguments go to run() for the transcription Job.
        """
        from ..surveys.paper_local import read_paper_results

        if isinstance(scans, (str, Path)):
            scans = [scans]
        results, details = read_paper_results(
            self,
            scans,
            title=title,
            humanize_schema=humanize_schema,
            corrections=corrections,
            readings=readings,
            transcribe_model=transcribe_model,
            review_dir=review_dir,
            make_review_job=report is not None,
            make_review_survey=report is not None,
            run_options=run_options,
        )
        if report is not None:
            report.update(details)
        return results


def main():
    """Run the module's doctests."""
    from ..caching import Cache

    job = Jobs.example()
    len(job) == 4
    results = job.run(cache=Cache())
    len(results) == 4
    results


if __name__ == "__main__":
    """Run the module's doctests."""
    import doctest

    doctest.testmod(optionflags=doctest.ELLIPSIS)
