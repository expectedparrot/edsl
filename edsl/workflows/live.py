"""Single-process live delivery of portable workflows to browsers and EDSL models.

The coordinator and shared-state backends remain authoritative. Browser requests
never supply participant identities, state commands, or next-step decisions.
"""

from __future__ import annotations

from contextlib import nullcontext
from copy import deepcopy
import hashlib
import json
import logging
import math
from pathlib import Path
import secrets
import threading

from filelock import FileLock

from edsl import Model
from edsl._data_contracts import definition_fingerprint
from edsl.sharedstate import SQLiteStateBackend
from .coordinator import ResponseContractError, WorkflowCoordinator
from .experiment import WorkflowExperiment
from .store import SQLiteWorkflowStore

LOGGER = logging.getLogger(__name__)
SUPPORTED_QUESTIONS = {
    "numerical",
    "free_text",
    "multiple_choice",
    "yes_no",
    "linear_scale",
    "checkbox",
    "budget",
    "matrix",
    "rank",
}


def validate_browser_survey(survey, *, rendered=False):
    """Fail explicitly for presentation semantics this first renderer cannot honor."""
    data = survey.to_dict()
    if any(r["priority"] != -1 for r in data["rule_collection"]["rules"]):
        raise ValueError(
            "Live browser steps require straight-line surveys; put branching in the workflow."
        )
    if data.get("question_groups") or data.get("questions_to_randomize"):
        raise ValueError(
            "Live browser steps do not yet support question groups or option randomization."
        )
    # Model memory is prompt context, not browser routing. All questions in this
    # straight-line form are already visible to the human. Keep backward memory
    # links for LLM execution; answer piping below still requires separate steps.
    positions = {name: index for index, name in enumerate(survey.question_names)}
    for target, memory in data.get("memory_plan", {}).get("data", {}).items():
        if target not in positions or any(
            source not in positions or positions[source] >= positions[target]
            for source in memory.get("prior_questions", [])
        ):
            raise ValueError(
                "Live forms require memory to reference earlier questions."
            )
    if data.get("state_steps"):
        raise ValueError(
            "Put live state reads and writes on workflow steps, not inside the survey."
        )
    for q in data["questions"]:
        if q.get("question_type") not in SUPPORTED_QUESTIONS:
            raise ValueError(
                f"Unsupported live browser question: {q.get('question_type', 'instruction')}"
            )
        if q.get("use_code") or q.get("enumeration"):
            raise ValueError(
                "Live browser questions must accept option values, not answer codes."
            )
        if q.get("question_type") == "matrix" and any(
            q.get(key) for key in ("permissive", "randomize_items", "items_with_text")
        ):
            raise ValueError(
                "Live browser matrices require fixed rows and one listed option per row."
            )
        if q.get("question_type") == "rank" and q.get("permissive"):
            raise ValueError(
                "Live browser rankings require a fixed number of selections."
            )
    if rendered:
        return  # Saved stems and recalled answers are literal participant data.
    # Workflow/state references are resolved by coordinator.open; references to
    # answers within this same form would require a sequential survey renderer.
    from jinja2 import Environment, meta
    from edsl.utilities.verbatim import verbatim

    environment = Environment()
    environment.filters["verbatim"] = verbatim

    names = set(survey.question_names)

    def check_templates(value):
        if isinstance(value, dict):
            for child in value.values():
                check_templates(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                check_templates(child)
        elif isinstance(value, str):
            references = meta.find_undeclared_variables(environment.parse(value))
            if references & names:
                raise ValueError(
                    "Put piped follow-up questions in separate workflow steps."
                )

    for q in survey.questions:
        check_templates(q.to_dict())


def validate_answers(survey, answers):
    """Validate submitted values without the model-response repair machinery."""
    if not isinstance(answers, dict) or set(answers) != set(survey.question_names):
        raise ValueError("Submit exactly the questions in this work item.")
    normalized = {}
    for question in survey.questions:
        value = answers[question.question_name]
        allocation = None
        if question.question_type == "rank" and (
            not isinstance(value, list) or any(isinstance(item, bool) for item in value)
        ):
            raise ValueError("Rank answers must be ordered lists of literal options.")
        if question.question_type == "matrix":
            from .structured import validate_choice_mapping

            validate_choice_mapping(
                question.question_items, question.question_options, value
            )
        if question.question_type == "budget":
            from .structured import normalize_allocation

            allocation = normalize_allocation(question.question_options, value)
            value = list(allocation.values())
        if question.question_type == "numerical" and (
            isinstance(value, bool)
            or not isinstance(value, (float, int))
            or not math.isfinite(value)
        ):
            raise ValueError(f"{question.question_name}: enter a finite number.")
        try:
            normalized[question.question_name] = question.response_model.model_validate(
                {"answer": value}
            ).model_dump(mode="json")["answer"]
            if allocation is not None:
                normalized[question.question_name] = dict(
                    zip(question.question_options, normalized[question.question_name])
                )
        except Exception as exc:
            raise ValueError(
                f"{question.question_name}: answer does not satisfy the question constraints."
            ) from exc
    return normalized


class LiveWorkflow:
    """A durable run with one owner process and serialized coordinator mutations.

    Model requests run outside the mutation lock. The process lock prevents two
    servers from advancing the same run. Close the runtime before reopening it.
    """

    def __init__(
        self,
        experiment: WorkflowExperiment,
        output,
        *,
        resume=False,
        retry_failed=False,
        instance_id="experiment",
        presentation=None,
        debug=False,
    ):
        if retry_failed and not resume:
            raise ValueError("retry_failed requires resume")
        experiment.validate()
        if any(
            experiment.execution_plan.resolve(a.traits).kind
            in {"state_machine", "programmatic"}
            for a in experiment.agents
        ):
            raise ValueError(
                "Machine and programmatic players currently require offline orchestration run"
            )
        if presentation is not None:
            if (
                isinstance(presentation, dict)
                and presentation.get("renderer") == "payoff-matrix"
            ):
                from .matrix_presentation import validate_presentation
            else:
                from .market_presentation import validate_presentation

            validate_presentation(experiment, presentation)
        self.presentation = deepcopy(presentation)
        self.debug = None
        for step in experiment.workflow.steps:
            from .deadlines import deadline_config

            deadline = deadline_config(step)
            if deadline is not None and deadline["on_expiry"] == "answer":
                validate_answers(step.survey, deadline["answers"])
            if any(
                step.assignee.matches(a.traits)
                and experiment.execution_plan.resolve(a.traits).kind == "human"
                for a in experiment.agents
            ):
                if step.metadata.get("humanize_schema"):
                    raise ValueError(
                        "This step requires Humanize presentation settings. "
                        "Use HumanizeDeliveryAdapter; the local live renderer "
                        "does not apply Humanize CSS or JavaScript hooks."
                    )
                validate_browser_survey(step.survey)
        self.experiment = experiment
        self.root = Path(output)
        self.instance_id = instance_id
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.worker = None
        self.clock_worker = None
        self._prepared_items = set()
        self.root.mkdir(parents=True, exist_ok=True)
        self.process_lock = FileLock(self.root / ".live.lock", thread_local=False)
        self.process_lock.acquire(timeout=0)
        try:
            self._initialize(resume, retry_failed=retry_failed)
            if debug:
                from .live_debug import LiveDebug

                self.debug = LiveDebug(self)
            if self.presentation is not None:
                folder = self.root / "presentations"
                folder.mkdir(exist_ok=True)
                (
                    folder / (definition_fingerprint(self.presentation) + ".json")
                ).write_text(json.dumps(self.presentation, indent=2) + "\n")
        except BaseException:
            self.process_lock.release()
            raise

    def _initialize(self, resume, *, retry_failed=False):
        manifest_path = self.root / "live.json"
        fingerprint = definition_fingerprint(self.experiment.to_dict())
        if resume:
            manifest = json.loads(manifest_path.read_text())
            saved_experiment = json.loads((self.root / "experiment.json").read_text())
            if (
                manifest.get("version") != 1
                or manifest.get("instance_id") != self.instance_id
                or manifest.get("experiment_fingerprint")
                != definition_fingerprint(saved_experiment)
                or WorkflowExperiment.from_dict(saved_experiment).to_dict()
                != self.experiment.to_dict()
            ):
                raise ValueError("Cannot resume a different experiment or instance.")
            for name in [
                "workflow.sqlite",
                *[f"state-{i}.sqlite" for i in range(len(self.experiment.states))],
            ]:
                if not (self.root / name).is_file():
                    raise ValueError(f"Missing run database: {name}")
            self.tokens = manifest["participant_tokens"]
        else:
            if any(p.name != ".live.lock" for p in self.root.iterdir()):
                raise ValueError(
                    "Use an empty run directory, or --resume with the original definition."
                )
            self.tokens = {
                a.name: secrets.token_urlsafe(32)
                for a in self.experiment.agents
                if self.experiment.execution_plan.resolve(a.traits).kind == "human"
            }
            self.experiment.save(self.root / "experiment.json")
            manifest = {
                "version": 1,
                "instance_id": self.instance_id,
                "experiment_fingerprint": fingerprint,
                "participant_tokens": self.tokens,
            }
        self.agents = {a.name: a for a in self.experiment.agents}
        self.store = SQLiteWorkflowStore(self.root / "workflow.sqlite")
        self.backends = {
            state.state_id: SQLiteStateBackend(
                state, self.root / f"state-{i}.sqlite", runtime=self.experiment.runtime
            )
            for i, state in enumerate(self.experiment.states)
        }
        if resume:
            self.coordinator = WorkflowCoordinator.restore(
                self.instance_id, self.store, state_backends=self.backends
            )
            # Exclusive ownership proves that attempts from the previous process
            # cannot still be running. Accepted intents are recovered, not rerun.
            for item in self.store.items(self.instance_id):
                for attempt in self.store.attempts(item["id"]):
                    if attempt["status"] == "running":
                        self.store.finish_attempt(
                            attempt["id"],
                            status="abandoned",
                            error_kind="server_restart",
                        )
            if retry_failed:
                failed = [
                    item["id"]
                    for item in self.store.items(self.instance_id)
                    if item["status"] == "failed"
                    and self.experiment.execution_plan.resolve(
                        self.agents[item["participant_id"]].traits
                    ).kind
                    == "llm"
                ]
                self.store.retry_failed_items(self.instance_id, failed, max_attempts=3)
            self.coordinator.recover(self.instance_id, max_attempts=3)
        else:
            self.coordinator = WorkflowCoordinator(
                self.experiment.workflow, self.store, state_backends=self.backends
            )
            self.coordinator.launch(
                self.experiment.agents,
                instance_id=self.instance_id,
                random_seed=self.experiment.metadata.get("seed", self.instance_id),
            )
            with manifest_path.open("x") as handle:
                manifest_path.chmod(0o600)
                json.dump(manifest, handle, indent=2)
        self._open_ready()
        self.cookie_name = (
            "edsl_live_"
            + hashlib.sha256(
                json.dumps(self.tokens, sort_keys=True).encode()
            ).hexdigest()[:16]
        )

    def _open_ready(self):
        """Freeze the whole ready batch before any member may submit."""
        if self.store.instance_status(self.instance_id) == "paused":
            return
        self.coordinator.advance_time(self.instance_id)
        for item in self.store.items(self.instance_id):
            if item["status"] in {"ready", "in_progress"}:
                spec = self.experiment.execution_plan.resolve(
                    self.agents[item["participant_id"]].traits
                )
                self.store.record_executor(item["id"], spec.kind, spec.options)
                if item["id"] in self._prepared_items:
                    continue
                opened = self.coordinator.open(item["id"])
                if spec.kind == "human":
                    validate_browser_survey(opened.survey, rendered=True)
                self._prepared_items.add(item["id"])
        # Delivery is an inbox in the run directory, so no external side effect
        # is needed. Reopening recorded renders is safe after a crash.
        for row in self.store.pending_outbox(self.instance_id):
            claim = self.store.claim_outbox(row["id"])
            if claim:
                self.store.mark_delivered(row["id"], claim_token=claim)

    def participant_for_token(self, token):
        for name, expected in self.tokens.items():
            if secrets.compare_digest(token, expected):
                return name
        raise PermissionError("Invalid participant link.")

    def snapshot(self, participant):
        with self.lock:
            self._expire_deadlines()
            status = self.store.instance_status(self.instance_id)
            items = self.store.items(self.instance_id)
            own = [i for i in items if i["participant_id"] == participant]
            result = {
                "participant": participant,
                "title": self.experiment.workflow.name,
                "status": status,
                "items": [],
            }
            if "guided_practice" in self.experiment.metadata:
                result["guided_practice"] = deepcopy(
                    self.experiment.metadata["guided_practice"]
                )
            if self.coordinator.has_timers:
                result["server_time"] = self.store.now()
                actions = self.store.rows(
                    "SELECT a.kind, COUNT(*) AS n FROM workflow_deadline_actions a "
                    "JOIN workflow_items i ON i.id = a.work_item_id "
                    "WHERE i.instance_id = ? AND i.participant_id = ? GROUP BY a.kind",
                    (self.instance_id, participant),
                )
                # Operational receipts for this participant only. Do not expose
                # other seats' defaults, answers, question text or hidden history.
                result["timeout_summary"] = {row["kind"]: row["n"] for row in actions}
            if self.coordinator.has_releases:
                upcoming = [
                    row["ready_at"]
                    for row in self.store.waiting_releases(self.instance_id)
                    if row["participant_id"] == participant
                ]
                if upcoming and status == "running":
                    result["next_release_at"] = min(upcoming)
            if any(i["status"] in {"failed", "committing"} for i in items):
                result["status"] = "attention"
            elif status != "paused":
                for item in own:
                    if item["status"] in {"ready", "in_progress"}:
                        saved = self.store.rendered_item(item["id"])
                        # Only the rendered questionnaire and declared input
                        # constraints cross the boundary.
                        # No traits, unselected workflow history, or raw machine state.
                        visible = {
                            "id": item["id"],
                            "step": item["step_name"],
                            "questions": saved["survey"]["questions"],
                        }
                        stems = self.store.question_stems(item["id"])
                        if saved.get("participant_history") and all(
                            q["question_name"] in stems for q in visible["questions"]
                        ):
                            # This is the same recipient-selected recall already
                            # embedded in the frozen prompt. Separate it for the
                            # browser without changing model context or exposing
                            # internal item IDs, traits, or unselected answers.
                            visible["participant_history"] = [
                                {
                                    key: entry[key]
                                    for key in (
                                        "question_text",
                                        "answer",
                                        "question_options",
                                        "response_source",
                                    )
                                    if key in entry
                                }
                                for entry in saved["participant_history"]
                            ]
                            for question in visible["questions"]:
                                question["display_text"] = stems[
                                    question["question_name"]
                                ]
                        tables = self.experiment.workflow.step(
                            item["step_name"]
                        ).metadata.get("view_tables")
                        if tables:
                            from .observation_tables import render_tables, tables_text

                            visible["view_tables"] = render_tables(
                                tables, saved["shared_state"]
                            )
                            prefix = tables_text(visible["view_tables"]) + "\n\n"
                            for question in visible["questions"]:
                                display = question.get(
                                    "display_text", question["question_text"]
                                )
                                if not display.startswith(prefix):
                                    raise ValueError(
                                        "Saved question is missing its frozen table context"
                                    )
                                question["display_text"] = display[len(prefix) :]
                        optional = self.experiment.workflow.step(
                            item["step_name"]
                        ).metadata.get("optional_text_questions", [])
                        if optional:
                            visible["optional_text_questions"] = list(optional)
                        presentation = self.experiment.workflow.step(
                            item["step_name"]
                        ).metadata.get("question_presentation")
                        if presentation:
                            visible["question_presentation"] = deepcopy(presentation)
                        card = self.experiment.workflow.step(
                            item["step_name"]
                        ).metadata.get("practice_card")
                        if (
                            "guided_practice" in self.experiment.metadata
                            and card is not None
                        ):
                            visible["practice_card"] = deepcopy(card)
                        constraints = {
                            contract["question_name"]: {"whole_numbers": True}
                            for contract in self.experiment.workflow.step(
                                item["step_name"]
                            ).metadata.get("response_contracts", [])
                            if contract.get("type") == "allocation_vector"
                            and contract.get("whole_numbers") is True
                        }
                        if constraints:
                            visible["response_constraints"] = constraints
                        deadline = self.store.deadline(item["id"])
                        if deadline is not None:
                            visible["deadline"] = {
                                "due_at": deadline["due_at"],
                                "on_expiry": deadline["on_expiry"],
                            }
                        observation = self.coordinator.observe(item["id"])
                        if observation is not None:
                            visible["observation"] = {
                                "id": observation["id"],
                                **observation["display"],
                            }
                        result["items"].append(visible)
            if (
                status == "running"
                and own
                and all(
                    i["status"] in {"completed", "skipped", "superseded"} for i in own
                )
            ):
                result["status"] = "completed"
            if self.presentation is not None:
                if self.presentation["renderer"] == "payoff-matrix":
                    from .matrix_presentation import attach_tables

                    attach_tables(self, result)
                else:
                    from .market_presentation import attach_market

                    attach_market(self, result, own)
            return result

    def submit(self, participant, item_id, answers, *, observation_id=None):
        with self.lock:
            self._expire_deadlines()
            try:
                item = self.store.item(item_id)
            except (KeyError, ValueError):
                raise PermissionError(
                    "Work item is not assigned to this participant."
                ) from None
            if item is None or item["participant_id"] != participant:
                raise PermissionError("Work item is not assigned to this participant.")
            saved = self.store.rendered_item(item_id)
            if saved is None:
                raise ValueError("Work item is not ready.")
            from edsl import Survey

            normalized = validate_answers(Survey.from_dict(saved["survey"]), answers)
            self.coordinator.submit(
                item_id,
                normalized,
                idempotency_key=f"live:{item_id}",
                observation_id=observation_id,
            )
            self._open_ready()
            return self.snapshot(participant)

    def advance_automatic(self):
        """Execute one ready non-human item; network work does not block browsers."""
        with self.lock:
            self._expire_deadlines()
            if self.store.instance_status(self.instance_id) != "running":
                return False
            item = next(
                (
                    i
                    for i in self.store.items(self.instance_id)
                    if i["status"] in {"ready", "in_progress"}
                    and self.experiment.execution_plan.resolve(
                        self.agents[i["participant_id"]].traits
                    ).kind
                    != "human"
                    and not (
                        self.store.deadline(i["id"]) is not None
                        and len(self.store.attempts(i["id"])) >= 3
                    )
                ),
                None,
            )
            if item is None:
                return False
            opened = self.coordinator.open(item["id"])
            observation = self.coordinator.observe(item["id"])
            survey = opened.survey
            if observation is not None:
                from .observations import survey_with_observation

                survey = survey_with_observation(survey, observation["display"])
            agent = self.agents[item["participant_id"]]
            spec = self.experiment.execution_plan.resolve(agent.traits)
            attempt = self.store.start_attempt(item["id"], lease_seconds=3600)
        validating_answers = False
        try:
            if spec.kind == "scripted":
                answers = deepcopy(spec.options["answers"])
            else:
                options = spec.options
                acknowledgement = all(
                    q.question_type == "multiple_choice"
                    and len(q.question_options) == 1
                    for q in survey.questions
                )
                if attempt["number"] > 1 or acknowledgement:
                    # Execution-only formatting guidance, archived in Results;
                    # the pinned participant and experimental rules stay intact.
                    agent = deepcopy(agent)
                    if acknowledgement:
                        # A one-option acknowledgement contains no choice to
                        # role-play. Trading/persona directives can otherwise
                        # override its required administrative response.
                        agent.instruction = (
                            "Complete the current administrative acknowledgement. "
                            "Read the displayed information and return the sole "
                            "listed option exactly, with no additional text."
                        )
                    retry_note = (
                        "A previous execution attempt failed. "
                        if attempt["number"] > 1
                        else ""
                    )
                    agent.instruction = (
                        agent.instruction
                        + "\n"
                        + retry_note
                        + (
                            "Answer only the current "
                            "question, using exactly its requested format and allowed values. "
                            "Your role instructions do not change the current question. "
                            "If only one response option is offered, use that option exactly."
                        )
                    )
                model = Model(
                    options["model"],
                    service_name=options.get("service"),
                    **options.get("parameters", {}),
                )
                self.store.record_model(item["id"], model.to_dict())
                capture = (
                    self.debug.capture(item, attempt, survey)
                    if self.debug
                    else nullcontext()
                )
                with capture:
                    results = (
                        survey.by(agent)
                        .by(model)
                        .run(
                            disable_remote_inference=True,
                            disable_remote_cache=True,
                            cache=False,
                            stop_on_exceptions=True,
                        )
                    )
                folder = self.root / "results"
                folder.mkdir(exist_ok=True)
                (folder / f"{item['id']}-{attempt['id']}.json").write_text(
                    json.dumps(results.to_dict(), allow_nan=False) + "\n"
                )
                if self.debug is not None:
                    self.debug.annotate(attempt["id"], results)
                if len(results) != 1:
                    raise ValueError("Expected one model interview for the work item.")
                answers = dict(results[0].answer)
            with self.lock:
                self._expire_deadlines()
                if self.store.deadline_action(item["id"]) is not None:
                    # Expiry owns the item now. Keep the late model result as
                    # attempt evidence, but never replace the recorded outcome.
                    self.store.finish_attempt(
                        attempt["id"], status="abandoned", error_kind="deadline_expired"
                    )
                    return True
                validating_answers = True
                answers = validate_answers(survey, answers)
                from .structured import validate_text_requirements

                validate_text_requirements(
                    survey,
                    answers,
                    self.experiment.workflow.step(item["step_name"]).metadata.get(
                        "optional_text_questions", ()
                    ),
                )
                validating_answers = False
                self.coordinator.submit(
                    item["id"],
                    answers,
                    idempotency_key=f"live:{item['id']}",
                    attempt_id=attempt["id"],
                    observation_id=observation["id"] if observation else None,
                )
                self._open_ready()
        except Exception as exc:
            with self.lock:
                self._expire_deadlines()
                if self.store.item(item["id"])["status"] not in {
                    "committing",
                    "completed",
                    "superseded",
                    "skipped",
                }:
                    timed_invalid_answer = (
                        (
                            (validating_answers and isinstance(exc, ValueError))
                            or isinstance(exc, ResponseContractError)
                        )
                        and spec.kind == "llm"
                        and self.store.deadline(item["id"]) is not None
                        and self.store.submission_intent(item["id"]) is None
                    )
                    self.store.finish_attempt(
                        attempt["id"],
                        status="failed",
                        error_kind=(
                            "invalid_answer"
                            if timed_invalid_answer
                            else "executor_error"
                        ),
                        error_message=str(exc) if timed_invalid_answer else None,
                    )
                    if timed_invalid_answer:
                        # An invalid model reply is not an accepted participant
                        # action. Keep peers and the declared timeout running.
                        # At most three attempts; after that, await expiry.
                        self.store.retry_item(
                            item["id"],
                            reason=(
                                "invalid model answer; retry within original deadline"
                                if attempt["number"] < 3
                                else "invalid model answers exhausted; awaiting declared timeout"
                            ),
                        )
                    else:
                        self.store.fail_item(
                            item["id"],
                            reason="Automatic executor failed; inspect server logs.",
                        )
            raise
        return True

    def _expire_deadlines(self):
        if self.coordinator.advance_time(self.instance_id):
            self._open_ready()

    def start(self):
        if self.worker is not None:
            return

        def work():
            while not self.stop.is_set():
                try:
                    if self.advance_automatic():
                        continue
                except Exception:
                    LOGGER.exception("Live workflow executor failed")
                self.stop.wait(0.25)

        self.worker = threading.Thread(
            target=work, name="edsl-live-executor", daemon=True
        )
        self.worker.start()
        if self.coordinator.has_timers:

            def clock_work():
                while not self.stop.wait(0.1):
                    try:
                        with self.lock:
                            self._expire_deadlines()
                    except Exception:
                        LOGGER.exception("Live workflow deadline failed")

            self.clock_worker = threading.Thread(
                target=clock_work, name="edsl-live-clock", daemon=True
            )
            self.clock_worker.start()

    def close(self):
        self.stop.set()
        if self.clock_worker:
            self.clock_worker.join(timeout=5)
            if self.clock_worker.is_alive():
                raise RuntimeError(
                    "A deadline action is still running; the run remains locked."
                )
        if self.worker:
            self.worker.join(timeout=5)
            if self.worker.is_alive():
                # Retain ownership until the provider call exits/process ends.
                raise RuntimeError(
                    "An executor is still running; the run remains locked."
                )
        self.process_lock.release()


def create_live_app(runtime: LiveWorkflow):
    """Create the optional FastAPI transport without importing it into core EDSL."""
    try:
        from fastapi import FastAPI, HTTPException, Request
        from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
    except ImportError as exc:
        raise RuntimeError("Install edsl[services] to serve live workflows.") from exc
    from contextlib import asynccontextmanager
    from .live_html import PARTICIPANT_HTML

    if (
        runtime.presentation is not None
        and runtime.presentation["renderer"] == "asset-market"
    ):
        from .market_html import MARKET_HTML

        PARTICIPANT_HTML = MARKET_HTML

    if "guided_practice" in runtime.experiment.metadata:
        from .practice_html import PRACTICE_HTML

        PARTICIPANT_HTML = PRACTICE_HTML

    @asynccontextmanager
    async def lifespan(app):
        runtime.start()
        try:
            yield
        finally:
            runtime.close()

    app = FastAPI(
        title="EDSL Live Experiment",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    def participant(request):
        try:
            return runtime.participant_for_token(
                request.cookies.get(runtime.cookie_name, "")
            )
        except PermissionError as exc:
            raise HTTPException(401, str(exc)) from exc

    def debug_authorized(request):
        return runtime.debug is not None and runtime.debug.authorized(
            request.cookies.get(runtime.debug.cookie_name, "")
        )

    def index(request):
        if debug_authorized(request):
            from .live_debug_html import with_debug_panel

            return HTMLResponse(with_debug_panel(PARTICIPANT_HTML))
        return HTMLResponse(PARTICIPANT_HTML)

    index.__annotations__ = {"request": Request}
    app.get("/")(index)

    if runtime.debug is not None:

        @app.get("/debug/{token}")
        def debug_join(token: str):
            if not runtime.debug.authorized(token):
                raise HTTPException(401, "Invalid experimenter debug link.")
            response = RedirectResponse("/", status_code=303)
            response.set_cookie(
                runtime.debug.cookie_name, token, httponly=True, samesite="strict"
            )
            if len(runtime.tokens) == 1:
                response.set_cookie(
                    runtime.cookie_name,
                    next(iter(runtime.tokens.values())),
                    httponly=True,
                    samesite="strict",
                )
            return response

        def debug_calls(request, offset: int = 0, limit: int = 50):
            if not debug_authorized(request):
                raise HTTPException(401, "Experimenter debug access required.")
            if offset < 0 or not 1 <= limit <= 100:
                raise HTTPException(
                    400, "Use a nonnegative offset and limit from 1 to 100."
                )
            return runtime.debug.listing(offset, limit)

        debug_calls.__annotations__ = {"request": Request, "offset": int, "limit": int}
        app.get("/api/debug/calls")(debug_calls)

        def debug_call(call_id: str, request):
            if not debug_authorized(request):
                raise HTTPException(401, "Experimenter debug access required.")
            try:
                return runtime.debug.detail(call_id)
            except KeyError:
                raise HTTPException(404, "Call not found.")

        debug_call.__annotations__ = {"call_id": str, "request": Request}
        app.get("/api/debug/calls/{call_id}")(debug_call)

        def debug_logout(request):
            if (
                not debug_authorized(request)
                or request.headers.get("x-edsl-submit") != "1"
            ):
                raise HTTPException(403, "Use the debug panel to exit.")
            response = JSONResponse({"ok": True})
            response.delete_cookie(runtime.debug.cookie_name)
            return response

        debug_logout.__annotations__ = {"request": Request}
        app.post("/api/debug/logout")(debug_logout)

    @app.get("/join/{token}")
    def join(token: str):
        try:
            runtime.participant_for_token(token)
        except PermissionError as exc:
            raise HTTPException(401, str(exc)) from exc
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(
            runtime.cookie_name, token, httponly=True, samesite="strict"
        )
        return response

    # Assign annotations explicitly because Request is an optional local import.
    def state(request):
        return runtime.snapshot(participant(request))

    state.__annotations__ = {"request": Request}
    app.get("/api/state")(state)

    def submit(item_id: str, payload: dict, request):
        name = participant(request)
        if request.headers.get("x-edsl-submit") != "1":
            raise HTTPException(403, "Use the participant form to submit.")
        try:
            return runtime.submit(
                name,
                item_id,
                payload.get("answers"),
                observation_id=payload.get("observation_id"),
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception:
            LOGGER.exception("Submission requires recovery")
            return JSONResponse(
                {
                    "detail": "Submission needs recovery. Please wait for the experimenter."
                },
                status_code=503,
            )

    submit.__annotations__ = {"item_id": str, "payload": dict, "request": Request}
    app.post("/api/items/{item_id}/submit")(submit)
    return app
