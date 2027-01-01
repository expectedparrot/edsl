from typing import Optional, Literal, TYPE_CHECKING, Any, List, Union
from dataclasses import dataclass, asdict
from collections import UserDict

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..data_transfer_models import EDSLResultObjectInput
from ..base import Base

from .jobs_runner_status import JobsRunnerStatus

if TYPE_CHECKING:
    from ..agent_tasks import AgentRuntime
    from ..questions.question_base import QuestionBase
    from ..surveys import Survey
    from ..buckets import BucketCollection
    from ..key_management import KeyLookup
    from ..caching import Cache

VisibilityType = Literal["private", "public", "unlisted"]

JobTerminalStatus = Literal["completed", "failed", "cancelled", "partial_failed"]


class WebhookConfig(BaseModel):
    """Config for a single completion webhook."""

    model_config = ConfigDict(extra="forbid")

    url: str


class AlertFilters(BaseModel):
    """Conditions a finished job must meet for alerts to fire.

    Every filter that is set must match. A filter left as None matches anything.
    """

    model_config = ConfigDict(extra="forbid")

    # Only alert when the job ends in one of these statuses.
    status: Optional[Union[JobTerminalStatus, List[JobTerminalStatus]]] = None

    @field_validator("status")
    @classmethod
    def _normalize_status(cls, value):
        """Store a list, whichever form was sent.

        A bare string would make ``matches`` a substring test, and
        "failed" in "partial_failed" is True.
        """
        if value is None:
            return None
        values = [value] if isinstance(value, str) else list(dict.fromkeys(value))
        if not values:
            raise ValueError("status cannot be an empty list; omit it instead.")
        return values

    def matches(self, job_status: JobTerminalStatus) -> bool:
        return self.status is None or job_status in self.status


class AlertOnCompletionConfig(BaseModel):
    """Config for job completion alerts (email and/or webhooks)."""

    model_config = ConfigDict(extra="forbid")

    filters: AlertFilters = Field(default_factory=AlertFilters)
    email: bool = False
    webhooks: List[WebhookConfig] = Field(default_factory=list, max_length=3)


@dataclass
class RunEnvironment:
    """
    Contains environment-related resources for job execution.

    This dataclass holds references to shared resources and infrastructure components
    needed for job execution. These components are typically long-lived and may be
    shared across multiple job runs.

    Attributes:
        cache (Cache, optional): Cache for storing and retrieving interview results
        bucket_collection (BucketCollection, optional): Collection of token rate limit buckets
        key_lookup (KeyLookup, optional): Manager for API keys across models
        jobs_runner_status (JobsRunnerStatus, optional): Tracker for job execution progress
    """

    cache: Optional["Cache"] = None
    bucket_collection: Optional[Any] = (
        None  # Using Any to avoid circular import of BucketCollection
    )
    key_lookup: Optional["KeyLookup"] = None
    jobs_runner_status: Optional["JobsRunnerStatus"] = None
    agent_runtime: Optional["AgentRuntime"] = None


@dataclass
class RunParameters(Base):
    """
    Contains execution-specific parameters for job runs.

    This dataclass holds parameters that control the behavior of a specific job run,
    such as iteration count, error handling preferences, and remote execution options.
    Unlike RunEnvironment, these parameters are specific to a single job execution.

    Attributes:
        n (int): Number of iterations to run each interview, default is 1
        progress_bar (bool): Whether to show a progress bar, default is False
        stop_on_exception (bool): Whether to stop if an exception occurs, default is False
        check_api_keys (bool): Whether to validate API keys before running, default is False
        verbose (bool): Whether to print detailed execution information, default is True
        print_exceptions (bool): Whether to print exceptions as they occur, default is True
        remote_cache_description (str, optional): Description for entries in the remote cache
        remote_inference_description (str, optional): Description for the remote inference job
        remote_inference_results_visibility (VisibilityType): Visibility setting for results
            on Coop: "private", "public", or "unlisted" (default is "private")
        skip_retry (bool): Whether to skip retry attempts for failed interviews, default is False
        raise_validation_errors (bool): Whether to raise validation errors, default is False
        background (bool): Whether to run in background mode, default is False
        disable_remote_cache (bool): Whether to disable remote cache usage, default is False
        disable_remote_inference (bool): [DEPRECATED] Whether to disable remote inference proxy mode, default is False. Use 'use_api_proxy' instead.
        use_remote_inference_endpoint (bool): [DEPRECATED] Whether to use the old remote inference endpoint, default is False. Use 'offload_execution' instead.
        use_api_proxy (bool): Whether to proxy API calls through Expected Parrot, default is True
        offload_execution (bool): Whether to offload entire job execution to Expected Parrot servers, default is False
        job_uuid (str, optional): UUID for the job, used for tracking
        fresh (bool): If True, ignore cache and generate new results, default is False
        new_format (bool): If True, uses remote_inference_create method, if False uses old_remote_inference_create method, default is True
        alert_on_completion_config (dict, optional): Config for job completion alerts (email and/or webhooks). Dict with "email" (bool), "webhooks" (list of {"url": str}, max 3), and optional "filters" ({"status": a terminal status or list of them}) to only alert on certain outcomes.
        results_description (str, optional): Description for the initial results object created by remote inference. Only used with offloaded execution.
        task_timeout (int, optional): Maximum seconds allowed for each remotely
            executed interview. The service may impose an upper bound.
    """

    n: int = 1
    progress_bar: bool = False
    stop_on_exception: bool = False
    check_api_keys: bool = False
    verbose: bool = True
    print_exceptions: bool = True
    remote_cache_description: Optional[str] = None
    remote_inference_description: Optional[str] = None
    remote_inference_results_visibility: Optional[VisibilityType] = "private"
    skip_retry: bool = False
    raise_validation_errors: bool = False
    background: bool = False
    disable_remote_cache: bool = False
    disable_remote_inference: bool = False  # DEPRECATED: Use use_api_proxy instead
    use_remote_inference_endpoint: bool = (
        False  # DEPRECATED: Use offload_execution instead
    )
    use_api_proxy: bool = False
    offload_execution: bool = True
    job_uuid: Optional[str] = None
    fresh: bool = (
        False  # if True, will not use cache and will save new results to cache
    )
    memory_threshold: Optional[int] = (
        None  # Threshold in bytes for Results SQLList memory management
    )
    new_format: bool = True  # if True, uses remote_inference_create, if False uses old_remote_inference_create
    expected_parrot_api_key: Optional[str] = (
        None  # Custom EXPECTED_PARROT_API_KEY to use for this job run
    )
    alert_on_completion_config: Optional[dict] = None
    results_description: Optional[str] = None
    task_timeout: Optional[int] = None
    max_concurrency: Optional[int] = None
    interview_schedule: Any = "concurrent"

    def to_dict(self, add_edsl_version=False) -> dict:
        d = asdict(self)
        if add_edsl_version:
            from .. import __version__

            d["edsl_version"] = __version__
            d["edsl_class_name"] = "RunConfig"
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "RunConfig":
        return cls(**data)

    def code(self):
        return f"RunConfig(**{self.to_dict()})"

    @classmethod
    def example(cls) -> "RunConfig":
        return cls()

    def _eval_repr_(self) -> str:
        """Return an eval-able string representation of RunParameters.

        This representation can be used with eval() to recreate the RunParameters object.
        Used primarily for doctests and debugging.
        """
        return f"RunParameters(**{self.to_dict()})"

    def _summary_repr(self) -> str:
        """Generate a summary representation of the RunParameters with Rich formatting.

        Returns:
            str: A formatted summary representation of the RunParameters
        """
        from edsl.config import RICH_STYLES

        # Only show non-default values for brevity
        non_defaults = []
        defaults = RunParameters()
        for field_name in [
            "n",
            "progress_bar",
            "stop_on_exception",
            "check_api_keys",
            "verbose",
            "print_exceptions",
            "skip_retry",
            "raise_validation_errors",
            "background",
            "disable_remote_cache",
            "use_api_proxy",
            "offload_execution",
            "fresh",
        ]:
            current_val = getattr(self, field_name)
            default_val = getattr(defaults, field_name)
            if current_val != default_val:
                non_defaults.append(f"{field_name}={current_val}")

        if self.remote_cache_description:
            non_defaults.append(
                f"remote_cache_description='{self.remote_cache_description}'"
            )
        if self.remote_inference_description:
            non_defaults.append(
                f"remote_inference_description='{self.remote_inference_description}'"
            )
        if self.job_uuid:
            non_defaults.append(f"job_uuid='{self.job_uuid}'")

        params_str = ", ".join(non_defaults) if non_defaults else "all defaults"
        return f"[{RICH_STYLES['primary']}]RunParameters[/{RICH_STYLES['primary']}]({params_str})"


@dataclass
class RunConfig:
    """
    Combines environment resources and execution parameters for a job run.

    This class brings together the two aspects of job configuration:
    1. Environment resources (caches, API keys, etc.) via RunEnvironment
    2. Execution parameters (iterations, error handling, etc.) via RunParameters

    It provides helper methods for modifying environment components after construction.

    Attributes:
        environment (RunEnvironment): The environment resources for the job
        parameters (RunParameters): The execution parameters for the job
    """

    environment: RunEnvironment
    parameters: RunParameters

    def add_environment(self, environment: RunEnvironment) -> None:
        """
        Replace the entire environment configuration.

        Parameters:
            environment (RunEnvironment): The new environment configuration
        """
        self.environment = environment

    def add_bucket_collection(self, bucket_collection: "BucketCollection") -> None:
        """
        Set or replace the bucket collection in the environment.

        Parameters:
            bucket_collection (BucketCollection): The bucket collection to use
        """
        self.environment.bucket_collection = bucket_collection

    def add_cache(self, cache: "Cache") -> None:
        """
        Set or replace the cache in the environment.

        Parameters:
            cache (Cache): The cache to use
        """
        self.environment.cache = cache

    def add_key_lookup(self, key_lookup: "KeyLookup") -> None:
        """
        Set or replace the key lookup in the environment.

        Parameters:
            key_lookup (KeyLookup): The key lookup to use
        """
        self.environment.key_lookup = key_lookup


"""
Additional data structures for working with job results and answers.
"""


class Answers(UserDict):
    """
    A specialized dictionary for holding interview response data.

    This class extends UserDict to provide a flexible container for survey answers,
    with special handling for response metadata like comments and token usage.

    Key features:
    - Stores answers by question name
    - Associates comments with their respective questions
    - Tracks token usage for generation
    - Handles missing answers automatically
    """

    def add_answer(
        self, response: EDSLResultObjectInput, question: "QuestionBase"
    ) -> None:
        """
        Add a response to the answers dictionary.

        This method processes a response and stores it in the dictionary with appropriate
        naming conventions for the answer itself, comments, and token usage tracking.

        Parameters:
            response (EDSLResultObjectInput): The response object containing answer data
            question (QuestionBase): The question that was answered

        Notes:
            - The main answer is stored with the question's name as the key
            - Comments are stored with "_comment" appended to the question name
            - Token usage is stored with "_generated_tokens" appended
        """
        answer = response.answer
        comment = response.comment
        generated_tokens = response.generated_tokens

        # Record token usage if available
        if generated_tokens:
            self[question.question_name + "_generated_tokens"] = generated_tokens

        # Record the primary answer
        self[question.question_name] = answer

        # Record comment if present
        if comment:
            self[question.question_name + "_comment"] = comment

        if getattr(response, "reasoning_summary", None):
            self[question.question_name + "_reasoning_summary"] = (
                response.reasoning_summary
            )

    def replace_missing_answers_with_none(self, survey: "Survey") -> None:
        """
        Replace missing answers with None for all questions in the survey.

        This method ensures that all questions in the survey have an entry in the
        answers dictionary, even if they were skipped during the interview.

        Parameters:
            survey (Survey): The survey containing the questions to check

        Notes:
            - Answers can be missing if the agent skips a question due to skip logic
            - This ensures consistent data structure even with partial responses
        """
        for question_name in survey.question_names:
            if question_name not in self:
                self[question_name] = None

    def to_dict(self) -> dict:
        """
        Convert the answers to a standard dictionary.

        Returns:
            dict: A plain dictionary containing all the answers data
        """
        return self.data

    @classmethod
    def from_dict(cls, d: dict) -> "Answers":
        """
        Create an Answers object from a dictionary.

        Parameters:
            d (dict): The dictionary containing answer data

        Returns:
            Answers: A new Answers instance with the provided data
        """
        return cls(d)


if __name__ == "__main__":
    import doctest

    doctest.testmod()
