"""
DirectAnswerRegistry - Client-side registry for direct answer functions.

Handles tasks that can be answered without LLM calls:
- Agent-level: Agent has `answer_question_directly(self, question, scenario)` method
- Question-level: `QuestionFunctional` with `func(scenario, agent_traits)`

Functions cannot be serialized to Redis/SQLite storage, so they stay in memory
on the client. The registry maps task_id -> callable for local execution.
"""

from dataclasses import dataclass
from typing import Any
import inspect

from .presentation import capture_presentation


@dataclass
class DirectAnswerEntry:
    """Registry entry for a direct answer callable."""

    task_id: str
    execution_type: str  # "agent_direct" or "functional"
    agent: Any  # EDSL Agent object (has the method)
    question: Any  # EDSL Question object
    scenario: Any  # EDSL Scenario object
    job_id: str | None = None
    interview_id: str | None = None
    item_randomization_seed: int | None = None
    shared_state_reads: tuple[tuple[str, int], ...] = ()


class DirectAnswerRegistry:
    """
    Client-side registry of direct answer functions.

    Functions cannot be serialized, so they stay in memory on the client.
    The registry maps task_id -> DirectAnswerEntry for local execution.

    Task status flow for direct answer tasks:
        PENDING -> READY -> COMPLETED  (skip rendering and queuing)

    vs LLM tasks:
        PENDING -> READY -> RENDERING -> QUEUED -> RUNNING -> COMPLETED
    """

    def __init__(self, job_service: Any | None = None):
        self._entries: dict[str, DirectAnswerEntry] = {}
        self._job_service = job_service

    def register(self, task_id: str, entry: DirectAnswerEntry) -> None:
        """Register a task for direct answering."""
        self._entries[task_id] = entry

    def has_entry(self, task_id: str) -> bool:
        """Check if task has direct answer registered."""
        return task_id in self._entries

    def get_entry(self, task_id: str) -> DirectAnswerEntry | None:
        """Get the entry for a task."""
        return self._entries.get(task_id)

    async def execute(self, task_id: str) -> dict:
        """
        Execute a direct answer task.

        Returns dict with:
            - answer: The answer value
            - comment: Comment about the answer
            - cached: Always False for direct answers
            - input_tokens: Always 0 for direct answers
            - output_tokens: Always 0 for direct answers

        Raises:
            ValueError: If task_id not found or unknown execution type
        """
        entry = self._entries.get(task_id)
        if not entry:
            raise ValueError(f"No direct answer entry for task {task_id}")

        if entry.execution_type == "agent_direct":
            result = await self._maybe_await(self._execute_agent_direct(entry))
        elif entry.execution_type == "functional":
            result = await self._maybe_await(self._execute_functional(entry))
        else:
            raise ValueError(f"Unknown execution type: {entry.execution_type}")
        if entry.question.question_type == "distribution":
            result["answer"] = entry.question._validate_answer(
                {"answer": result["answer"]}
            )["answer"]
        return self._resolve_probabilistic_answer(entry, result)

    def _resolve_probabilistic_answer(
        self, entry: DirectAnswerEntry, result: dict
    ) -> dict:
        """Apply probabilistic contracts to answers that bypass the LLM worker."""
        contract = getattr(entry.question, "probabilistic_response", None)
        if contract is None:
            return result
        question = self._question_for_interview(entry)

        iteration = 0
        if self._job_service and entry.job_id and entry.interview_id:
            definition = self._job_service._tasks.get_definition(
                entry.job_id, entry.interview_id, entry.task_id
            )
            if definition is not None:
                iteration = definition.iteration

        question._probabilistic_seed_context = contract.seed_context(
            agent=entry.agent,
            scenario=entry.scenario,
            question_name=entry.question.question_name,
            iteration=iteration,
        )
        validated = question._validate_answer(
            {
                "answer": result["answer"],
                "comment": result.get("comment"),
            }
        )
        result["answer"] = validated["answer"]
        for field in (
            "distribution",
            "resolution_draw",
            "resolution_seed",
            "resolution_method",
        ):
            result[field] = validated.get(field)
        return result

    @staticmethod
    async def _maybe_await(value):
        if inspect.isawaitable(value):
            return await value
        return value

    async def _execute_agent_direct(self, entry: DirectAnswerEntry) -> dict:
        """
        Execute agent-level direct answering.

        The agent has an `answer_question_directly(question, scenario)` method
        that returns either the answer directly or a dict with "answer" and
        optional "comment" keys.
        """
        question = self._question_for_interview(entry)
        if question.question_type == "drawing":
            question = question.resolve_for(
                entry.scenario, entry.agent, self._current_answers(entry)
            )
        presentation = capture_presentation(
            question.to_dict(add_edsl_version=False),
            source="agent_direct",
            read_versions=entry.shared_state_reads,
        )
        result = await self._maybe_await(
            entry.agent.answer_question_directly(question, entry.scenario)
        )
        if question.question_type == "drawing":
            payload = result if isinstance(result, dict) and "answer" in result else {"answer": result}
            result = question._validate_answer(payload)
        # Handle dicts with answer and comment keys - this is used for humanize
        # to turn responses into results
        distribution_mapping = (
            question.question_type == "distribution"
            and isinstance(result, dict)
            and set(result) == set(question.answer_keys)
            and not isinstance(result.get("answer"), dict)
        )
        if isinstance(result, dict) and "answer" in result and not distribution_mapping:
            return {
                "answer": result["answer"],
                "comment": result.get("comment"),
                "cached": False,
                "input_tokens": 0,
                "output_tokens": 0,
                "question_presentation": presentation,
            }
        return {
            "answer": result,
            "comment": "Direct answer from agent method",
            "question_presentation": presentation,
            "cached": False,
            "input_tokens": 0,
            "output_tokens": 0,
        }

    def _current_answers(self, entry: DirectAnswerEntry) -> dict:
        """Answers this interview has given so far; empty outside a job."""
        if not self._job_service or not entry.job_id or not entry.interview_id:
            return {}
        return self._job_service._gather_current_answers(
            entry.job_id, entry.interview_id
        )

    def _question_for_interview(self, entry: DirectAnswerEntry):
        """Return an isolated question with this interview's option and row orders."""
        if not self._job_service or not entry.job_id or not entry.interview_id:
            return entry.question
        question = entry.question.duplicate()
        current_answers = self._job_service._gather_current_answers(
            entry.job_id, entry.interview_id
        )
        question_data = question.to_dict(add_edsl_version=False)
        interview_def = self._job_service._interviews.get_definition(
            entry.job_id, entry.interview_id
        )
        if (
            interview_def
            and hasattr(question, "question_options")
            and question.question_type != "distribution"
        ):
            options = self._job_service._resolve_interview_options(
                question_data, interview_def, current_answers, entry.scenario
            )
            if isinstance(options, list):
                if (
                    question.question_type == "linear_scale"
                    and options != sorted(options)
                ):
                    # Scale direction changes display order while retaining the
                    # underlying numeric values and their label mapping.
                    question.__dict__["_question_options"] = list(options)
                else:
                    question.question_options = list(options)
        if question.question_type == "side_by_side":
            from .question_resolution import resolve_table_headings

            question.question_columns = resolve_table_headings(
                question.question_columns, current_answers, entry.scenario
            )
        items = self._job_service._resolve_question_items(
            question_data,
            current_answers,
            entry.scenario,
            entry.item_randomization_seed,
        )
        if isinstance(items, list) and hasattr(question, "question_items"):
            question.question_items = items
            if getattr(question, "item_labels", None):
                from ..questions.question_matrix import visible_item_labels

                question._item_labels = visible_item_labels(items, question.item_labels)
        if question.question_type == "matrix" and question.column_labels:
            from ..questions.question_matrix import visible_column_labels
            from .question_resolution import resolve_table_labels

            question._column_labels = resolve_table_labels(
                visible_column_labels(question.question_options, question.column_labels),
                current_answers, entry.scenario,
            )
        if getattr(question, "item_labels", None) and (
            question.question_type == "side_by_side"
            or (question.question_type == "matrix" and question.column_labels)
        ):
            from .question_resolution import resolve_table_labels

            question._item_labels = resolve_table_labels(
                question.item_labels, current_answers, entry.scenario
            )
        return question

    async def _execute_functional(self, entry: DirectAnswerEntry) -> dict:
        """
        Execute question-level functional answering.

        QuestionFunctional has an `answer_question_directly(scenario, agent_traits)`
        method that computes the answer using a provided function.
        """
        # Get agent traits if agent exists
        agent_traits = None
        if entry.agent:
            if hasattr(entry.agent, "traits"):
                agent_traits = entry.agent.traits
            elif hasattr(entry.agent, "_traits"):
                agent_traits = entry.agent._traits

        current_answers = {}
        if self._job_service and entry.job_id and entry.interview_id:
            current_answers = self._job_service._gather_current_answers(
                entry.job_id, entry.interview_id
            )

        # Functional/self-answering questions historically ran through
        # InvigilatorFunctional, which enriched the scenario with answered
        # Question objects.  Jinja piping relies on that object shape, e.g.
        # ``{{ q0.answer }}``.  The direct-answer runner bypasses the
        # invigilator, so reconstruct the same context here rather than passing
        # only the original job scenario.
        scenario = entry.scenario
        # Compute questions need agent context on the first question too,
        # before there are any earlier answers to pipe into the scenario.
        if entry.agent is not None:
            context_traits = dict(agent_traits or {})
            if getattr(entry.agent, "name", None):
                context_traits.setdefault("name", entry.agent.name)
            scenario = scenario | {"agent": context_traits}
        if current_answers and self._job_service and entry.job_id:
            survey_data = self._job_service._jobs.get_survey(entry.job_id)
            if survey_data:
                answered_questions = self._job_service._survey_cache.get(
                    survey_data
                ).question_names_to_questions()
                for question_name, answer in current_answers.items():
                    if question_name in answered_questions:
                        answered_questions[question_name].answer = answer

                scenario = scenario | answered_questions

        if (
            getattr(entry.question, "question_type", None) == "compute"
            and self._job_service and entry.job_id and entry.interview_id
        ):
            # Direct computations bypass prompt rendering but must see the
            # same saved permutation as the prompts that use their result.
            from .render import _run_context

            interview = self._job_service._interviews.get_definition(
                entry.job_id, entry.interview_id
            )
            if interview and interview.planned_block_order:
                scenario = scenario | {"run": _run_context(interview.iteration, interview)}

        kwargs = {"scenario": scenario, "agent_traits": agent_traits}
        answer_func = getattr(
            entry.question,
            "async_answer_question_directly",
            entry.question.answer_question_directly,
        )
        signature = inspect.signature(answer_func)
        if "current_answers" in signature.parameters:
            kwargs["current_answers"] = current_answers

        # QuestionFunctional.answer_question_directly returns a dict
        result = await self._maybe_await(
            answer_func(**kwargs)
        )

        # Handle both dict and direct value returns
        if isinstance(result, dict):
            return {
                "answer": result.get("answer"),
                "comment": result.get("comment", "Functional question result"),
                "cached": False,
                # Preserve any token/cost metadata the question reported (e.g.
                # QuestionImageGeneration prices each generated image); most
                # functional questions omit these and default to 0.
                "input_tokens": result.get("input_tokens", 0),
                "output_tokens": result.get("output_tokens", 0),
                **{
                    key: value
                    for key, value in result.items()
                    if key
                    not in {
                        "answer",
                        "comment",
                        "cached",
                        "input_tokens",
                        "output_tokens",
                    }
                },
            }
        else:
            # Direct value return
            return {
                "answer": result,
                "comment": "Functional question result",
                "cached": False,
                "input_tokens": 0,
                "output_tokens": 0,
            }

    def remove(self, task_id: str) -> None:
        """Remove entry after execution."""
        self._entries.pop(task_id, None)

    def clear(self) -> None:
        """Clear all entries."""
        self._entries.clear()

    def __len__(self) -> int:
        """Number of registered entries."""
        return len(self._entries)

    def get_task_ids(self) -> list[str]:
        """Get all registered task IDs."""
        return list(self._entries.keys())


def detect_execution_type(agent: Any, question: Any) -> str:
    """
    Detect how a task should be executed.

    Args:
        agent: EDSL Agent object
        question: EDSL Question object

    Returns:
        "functional" - QuestionFunctional (question handles it)
        "agent_direct" - Agent with direct answering method
        "llm" - Standard LLM execution (default)
    """
    direct = getattr(agent, "answer_question_directly", None) if agent else None

    # An agent replaying recorded answers can mark itself authoritative for
    # specific question names by tagging its direct-answering method with
    # stored_answer_question_names. Those names take priority over the
    # question's own answer_question_directly, so a question type that can
    # answer itself replays the stored value instead of re-executing. Opt-in:
    # agents that don't set the attribute keep the original precedence.
    stored = getattr(direct, "stored_answer_question_names", None)
    if stored and getattr(question, "question_name", None) in stored:
        return "agent_direct"

    # Check question-level first (QuestionFunctional)
    # These have answer_question_directly on the question itself
    if hasattr(question, "answer_question_directly"):
        return "functional"

    # Check agent-level direct answering
    # These have answer_question_directly on the agent
    if direct is not None:
        return "agent_direct"

    # Default to LLM execution
    return "llm"
