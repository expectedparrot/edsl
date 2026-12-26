"""Portable workflow, state, participant, and executor specifications.

Only data is loaded. Algorithm implementations must already be available in
the selected EDSL runtime; no source text, imports, or pickle is executed.
"""

from copy import deepcopy
import json
from pathlib import Path

from edsl import Agent, Model, Scenario, Survey
from edsl._data_contracts import definition_fingerprint, validate_data
from edsl.sharedstate import SharedStateMap, SQLiteStateBackend
from edsl.sharedstate.dsl_runtime import default_runtime

from .coordinator import WorkflowCoordinator
from .definition import HumanWorkflow
from .execution import ExecutionPlan
from .store import SQLiteWorkflowStore


class WorkflowExperiment:
    """A JSON-portable experiment with explicit runtime capability dependencies."""

    def __init__(
        self, workflow, states, agents, execution_plan, *, metadata=None, runtime=None
    ):
        agents = tuple(agents)
        if any(
            a.has_dynamic_traits_function or hasattr(a, "answer_question_directly")
            for a in agents
        ):
            raise ValueError("portable agents cannot contain Python callbacks")
        self._check_questions(workflow.to_dict())
        self.workflow = HumanWorkflow.from_dict(workflow.to_dict())
        self.states = tuple(SharedStateMap.from_dict(s.to_dict()) for s in states)
        self.agents = tuple(Agent.from_dict(a.to_dict()) for a in agents)
        self.execution_plan = ExecutionPlan.from_dict(execution_plan.to_dict())
        self.metadata = deepcopy(metadata or {})
        self.runtime = runtime or default_runtime()
        self.validate()

    def validate(self):
        validate_data(self.to_dict(), path="workflow experiment")
        if "guided_practice" in self.metadata:
            from .practice import validate_practice

            validate_practice(self)
        maps = {s.state_id: s for s in self.states}
        if len(maps) != len(self.states):
            raise ValueError("experiment state IDs must be unique")
        names = [a.name for a in self.agents]
        if any(not n for n in names) or len(names) != len(set(names)):
            raise ValueError("experiment agents require unique names")
        for state in self.states:
            for machine in state.definition.machines.values():
                self.runtime.validate_capabilities(machine)
        operations = [
            op for step in self.workflow.steps for op in (*step.reads, *step.writes)
        ]
        operations += [rule.read for rule in self.workflow.pause_rules]
        fingerprints = {}

        def fingerprint(definition):
            # Shared definitions recur in many reads/writes. Reuse only within
            # this validation pass; later calls must observe caller mutations.
            key = id(definition)
            if key not in fingerprints:
                fingerprints[key] = (
                    definition,
                    definition_fingerprint(definition.to_dict()),
                )
            return fingerprints[key][1]

        for op in operations:
            if op.state_id not in maps or fingerprint(op.definition) != fingerprint(
                maps[op.state_id].definition
            ):
                raise ValueError(
                    "workflow references an absent or different state definition"
                )
        for step in self.workflow.steps:
            if not any(step.assignee.matches(a.traits) for a in self.agents):
                raise ValueError(f"step {step.name!r} has no assigned participant")
        for step in self.workflow.steps:
            if any(
                step.assignee.matches(a.traits)
                and self.execution_plan.resolve(a.traits).kind
                in {"state_machine", "programmatic"}
                for a in self.agents
            ):
                from .live import validate_browser_survey

                # A player answers one complete frozen form, just like a browser.
                # Reject routing/piping we cannot execute instead of ignoring it.
                try:
                    validate_browser_survey(step.survey)
                except ValueError as exc:
                    raise ValueError(
                        f"Offline player step {step.name!r} requires the flat-form contract: {exc}"
                    ) from exc
        for agent in self.agents:
            executor = self.execution_plan.resolve(agent.traits)
            if executor.kind in {"state_machine", "programmatic"}:
                from .players import validate_player

                validate_player(executor)
            if executor.kind == "llm" and not executor.options.get("model"):
                raise ValueError("LLM executor must name a model")
            if executor.kind == "scripted" and not isinstance(
                executor.options.get("answers"), dict
            ):
                raise ValueError("portable scripted executor requires literal answers")

    def to_dict(self):
        return {
            "type": "workflow_experiment",
            "version": 1,
            "workflow": self.workflow.to_dict(),
            "states": [s.to_dict() for s in self.states],
            "agents": [a.to_dict() for a in self.agents],
            "execution_plan": self.execution_plan.to_dict(),
            "metadata": deepcopy(self.metadata),
        }

    @classmethod
    def from_dict(cls, data, *, runtime=None):
        if data.get("type") != "workflow_experiment" or data.get("version") != 1:
            raise ValueError("unsupported workflow experiment serialization")
        cls._check_questions(data["workflow"])
        if any("traits" not in agent for agent in data["agents"]):
            raise ValueError(
                "portable agents require the data-only traits representation"
            )
        return cls(
            HumanWorkflow.from_dict(data["workflow"]),
            [SharedStateMap.from_dict(s) for s in data["states"]],
            [Agent.from_dict(deepcopy(a)) for a in data["agents"]],
            ExecutionPlan.from_dict(data["execution_plan"]),
            metadata=data.get("metadata"),
            runtime=runtime,
        )

    @staticmethod
    def _check_questions(workflow):
        for step in workflow["steps"]:
            for question in step["survey"]["questions"]:
                if question.get("question_type") == "functional":
                    raise ValueError(
                        "portable experiments do not embed functional Python questions"
                    )

    def save(self, path):
        path = Path(path)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps(self.to_dict(), indent=2, allow_nan=False) + "\n"
        )
        temporary.replace(path)

    @classmethod
    def load(cls, path, *, runtime=None):
        return cls.from_dict(json.loads(Path(path).read_text()), runtime=runtime)

    def runner(self, *, backend="python", replay=False):
        """Prepare a backend once; use its context to run independent games."""
        from .experiment_runner import ExperimentRunner

        return ExperimentRunner(self, backend=backend, replay=replay)

    def run(
        self,
        output,
        *,
        responses=None,
        resume=False,
        instance_id="experiment",
        players=None,
        backend="python",
    ):
        """Run a saved experiment with Python or compiled Rust machine execution."""
        with self.runner(backend=backend, replay=responses is not None) as runner:
            return runner.run(
                output,
                responses=responses,
                resume=resume,
                instance_id=instance_id,
                players=players,
            )

    def run_many(
        self,
        output,
        *,
        iterations,
        backend="python",
        responses=None,
        instance_id="experiment",
        players=None,
    ):
        """Repeat into fresh directories, reusing one engine; no model calls on replay."""
        with self.runner(backend=backend, replay=responses is not None) as runner:
            return runner.run_many(
                output,
                iterations=iterations,
                responses=responses,
                instance_id=instance_id,
                players=players,
            )

    def _run_offline(
        self,
        output,
        *,
        responses=None,
        resume=False,
        instance_id="experiment",
        players=None,
        runtime,
        player_runtime,
        backend_receipt,
    ):
        """Run offline; players maps adapter IDs to explicit local callables.

        Each callable receives a JSON request and returns {answers, state}.
        Loading a definition never resolves or invokes these implementations.
        Replay bypasses both programmatic and machine players.
        """
        from filelock import FileLock

        players = dict(players or {})
        if responses is None:
            for agent in self.agents:
                spec = self.execution_plan.resolve(agent.traits)
                if spec.kind == "programmatic" and not callable(
                    players.get(spec.options["adapter"])
                ):
                    raise ValueError(
                        f"Missing runtime player binding: {spec.options['adapter']!r}"
                    )
        output = Path(output).resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(output) + ".lock", timeout=0):
            exporters = []
            try:
                return self._run(
                    output,
                    responses=responses,
                    resume=resume,
                    instance_id=instance_id,
                    players=players,
                    exporters=exporters,
                    runtime=runtime,
                    player_runtime=player_runtime,
                    backend_receipt=backend_receipt,
                )
            finally:
                for decisions in exporters:
                    decisions.export(output, instance_id)

    def _run(
        self,
        output,
        *,
        responses=None,
        resume=False,
        instance_id="experiment",
        players=None,
        exporters,
        runtime,
        player_runtime,
        backend_receipt,
    ):
        """Execute until a declared pause or completion.

        ``responses`` is optional replay data: a sequence of dictionaries with
        ``step``, ``participant``, and ``answers``. Supplying it forbids model
        calls, including when an answer is missing. Without it, configured LLM
        executors call their hosted provider through EDSL. All questions in a
        ready batch are opened before submitting any of that batch's answers.
        Live LLM work in each ready batch is executed as one EDSL Jobs object,
        preserving each interview's own rendered survey, agent, and model.
        Replay answers are submitted in supplied order among ready items. LLM
        batch results are submitted in returned result order, not provider arrival
        order; use a live host when arrival timing is part of the treatment.
        """
        if any(
            ("deadline" in step.metadata or "not_before" in step.metadata)
            for step in self.workflow.steps
        ):
            raise ValueError(
                "Wall-clock deadlines require LiveWorkflow; batch execution cannot enforce them"
            )
        if any("live_observation" in step.metadata for step in self.workflow.steps):
            raise ValueError(
                "Live observations require LiveWorkflow; batch execution cannot refresh them"
            )
        output = Path(output)
        pinned = output / "experiment.json"
        if pinned.exists():
            if not resume:
                raise FileExistsError("saved experiment exists; use resume=True")
            if WorkflowExperiment.load(pinned).to_dict() != self.to_dict():
                raise ValueError("saved experiment specification changed")
        elif resume:
            raise FileNotFoundError("no experiment to resume")
        from .players import write_player_manifest

        backend_path = output / "execution-backend.json"
        if pinned.exists():
            saved_backend = (
                json.loads(backend_path.read_text())
                if backend_path.exists()
                else {"backend": "python"}
            )
            if saved_backend["backend"] != backend_receipt["backend"]:
                raise ValueError("Cannot change execution backend when resuming a run")
        replay = None
        if responses is not None:
            replay = {}
            for row in responses:
                key = (row["step"], row["participant"])
                if key in replay:
                    raise ValueError(f"duplicate replay response: {key}")
                replay[key] = row["answers"]
        replay_order = {key: i for i, key in enumerate(replay or {})}
        self.validate()
        output.mkdir(parents=True, exist_ok=True)
        if not pinned.exists():
            self.save(pinned)
        store = SQLiteWorkflowStore(output / "workflow.sqlite")
        from .players import PlayerDecisions

        decisions = PlayerDecisions(
            self, store, players, replay=replay is not None, runtime=player_runtime
        )
        mode_path = output / "player-run-mode.json"
        mode = {"replay": replay is not None}
        if mode_path.exists() and json.loads(mode_path.read_text()) != mode:
            raise ValueError(
                "Cannot switch between player execution and replay when resuming"
            )
        if backend_path.exists():
            if json.loads(backend_path.read_text()) != backend_receipt:
                raise ValueError("Saved execution backend metadata changed")
        else:
            write_player_manifest(backend_path, backend_receipt)
        if not mode_path.exists():
            write_player_manifest(mode_path, mode)
        if replay is None:
            provenance = {}
            for agent in self.agents:
                spec = self.execution_plan.resolve(agent.traits)
                if spec.kind == "programmatic":
                    name = spec.options["adapter"]
                    player = players[name]
                    provenance[name] = (
                        player.provenance()
                        if hasattr(player, "provenance")
                        else {
                            "kind": "python",
                            "implementation": getattr(
                                player, "__module__", type(player).__module__
                            )
                            + "."
                            + getattr(
                                player, "__qualname__", type(player).__qualname__
                            ),
                            "identity_verified": False,
                        }
                    )
            provenance_path = output / "player-adapters.json"
            if (
                provenance_path.exists()
                and json.loads(provenance_path.read_text()) != provenance
            ):
                raise ValueError(
                    "Runtime player bindings changed; use the original bindings or start a new run"
                )
            if not provenance_path.exists():
                write_player_manifest(provenance_path, provenance)
        backends = {
            s.state_id: SQLiteStateBackend(
                s, output / f"state-{i}.sqlite", runtime=runtime
            )
            for i, s in enumerate(self.states)
        }
        if resume:
            # The run-wide file lock proves no other offline runner owns these
            # player attempts. Reclaim interruptions without waiting for a lease.
            for item in store.items(instance_id):
                actor = next(a for a in self.agents if a.name == item["participant_id"])
                if self.execution_plan.resolve(actor.traits).kind not in {
                    "state_machine",
                    "programmatic",
                }:
                    continue
                if item["status"] not in {"ready", "in_progress"}:
                    continue
                for attempt in store.attempts(item["id"]):
                    if attempt["status"] == "running":
                        store.finish_attempt(
                            attempt["id"],
                            status="abandoned",
                            error_kind="interrupted_player",
                            error_message="Recovered under exclusive offline run lock",
                        )
            coordinator = WorkflowCoordinator.restore(
                instance_id, store, state_backends=backends
            )
            coordinator.recover(instance_id, max_attempts=3)
            if store.instance_status(instance_id) == "paused":
                coordinator.resume(instance_id)
        else:
            coordinator = WorkflowCoordinator(
                self.workflow, store, state_backends=backends
            )
            coordinator.launch(
                self.agents,
                instance_id=instance_id,
                random_seed=self.metadata.get("seed", instance_id),
            )
        exporters.append(decisions)
        agents = {a.name: a for a in self.agents}
        while pending := store.pending_outbox(instance_id):
            opened_items = []
            # Stable schedule, independent of randomly generated outbox IDs.
            order = {step.name: i for i, step in enumerate(self.workflow.steps)}
            pending = sorted(
                pending,
                key=lambda row: (
                    order[store.item(row["work_item_id"])["step_name"]],
                    store.item(row["work_item_id"])["participant_id"],
                ),
            )
            for row in pending:
                claim = store.claim_outbox(row["id"])
                if claim is None:
                    continue
                store.mark_delivered(row["id"], claim_token=claim)
                opened_items.append(coordinator.open(row["work_item_id"]))
            if replay is None:
                llm_items = [
                    item
                    for item in opened_items
                    if self.execution_plan.resolve(
                        agents[item.participant_id].traits
                    ).kind
                    == "llm"
                ]
                groups = {}
                for item in llm_items:
                    options = self.execution_plan.resolve(
                        agents[item.participant_id].traits
                    ).options
                    key = (
                        item.step_name,
                        json.dumps(options, sort_keys=True),
                        json.dumps(self._batch_survey(item).to_dict(), sort_keys=True),
                    )
                    groups.setdefault(key, []).append(item)
                for group in groups.values():
                    self._run_llm_batch(group, agents, coordinator, store, output)
                opened_items = [item for item in opened_items if item not in llm_items]
            if replay is not None:
                opened_items.sort(
                    key=lambda item: replay_order.get(
                        (item.step_name, item.participant_id), len(replay_order)
                    )
                )
            for opened in opened_items:
                # Scripted work and supplied replay answers need no inference job.
                # An earlier submission can supersede peers opened in this batch.
                if store.item(opened.id)["status"] in {"skipped", "superseded"}:
                    continue
                attempt = store.start_attempt(opened.id, lease_seconds=600)
                agent = agents[opened.participant_id]
                executor = self.execution_plan.resolve(agent.traits)
                store.record_executor(opened.id, executor.kind, executor.options)
                try:
                    if executor.kind == "scripted":
                        answers = deepcopy(executor.options["answers"])
                    elif replay is not None:
                        answers = deepcopy(replay[(opened.step_name, agent.name)])
                    elif executor.kind in {"state_machine", "programmatic"}:
                        answers = decisions.decide(opened, executor, agent)
                    else:
                        raise ValueError(
                            "human work needs a human delivery adapter or replay responses"
                        )
                    if executor.kind in {"state_machine", "programmatic"}:
                        from .live import validate_answers

                        answers = validate_answers(opened.survey, answers)
                    coordinator.submit(
                        opened.id,
                        answers,
                        idempotency_key=f"experiment:{opened.id}",
                        attempt_id=attempt["id"],
                    )
                except Exception as exc:
                    if store.item(opened.id)["status"] != "committing":
                        store.finish_attempt(
                            attempt["id"],
                            status="failed",
                            error_kind="exception",
                            error_message=str(exc)[:1000],
                        )
                        store.retry_item(
                            opened.id, reason="resume after executor failure"
                        )
                    raise
        status = store.instance_status(instance_id)
        if status not in {"paused", "completed"}:
            raise RuntimeError("workflow has unfinished work without a declared pause")
        return {
            "status": status,
            "instance_id": instance_id,
            "completed_items": sum(
                i["status"] == "completed" for i in store.items(instance_id)
            ),
            "pauses": [
                e for e in store.events(instance_id) if e["kind"] == "workflow.paused"
            ],
        }

    @staticmethod
    def _batch_survey(item):
        """Parameterize text only; differing response schemas get separate jobs."""
        import re

        data = item.survey.to_dict()
        for question in data["questions"]:
            if "question_name" in question:
                name = question["question_name"]
                frozen_text = (
                    "{{ workflow_question_texts[" + repr(name) + "] | verbatim }}"
                )
                question["question_text"] = frozen_text
                # Resolve the per-interview lookup before quoting its value.
                # Quoting question_text here would quote the lookup itself.
                question["question_presentation"] = re.sub(
                    r"{{\s*question_text\s*\|\s*verbatim\s*}}",
                    lambda match: frozen_text,
                    question.get(
                        "question_presentation", "{{ question_text | verbatim }}"
                    ),
                )
        data["memory_plan"]["survey_question_texts"] = [
            q["question_text"] for q in data["questions"] if "question_name" in q
        ]
        return Survey.from_dict(data)

    def _run_llm_batch(self, opened_items, agents, coordinator, store, output):
        """One EDSL job per compatible step; match unordered results by participant."""
        from datetime import datetime, timezone
        import time

        opened_items = [
            item
            for item in opened_items
            if store.item(item.id)["status"] not in {"skipped", "superseded"}
        ]
        if not opened_items:
            return
        attempts, participants, scenarios = {}, [], []
        by_id = {item.id: item for item in opened_items}
        started = time.monotonic()
        try:
            for item in opened_items:
                attempts[item.id] = store.start_attempt(item.id, lease_seconds=600)
                agent = agents[item.participant_id]
                executor = self.execution_plan.resolve(agent.traits)
                options = executor.options
                store.record_executor(item.id, executor.kind, options)
                model = Model(
                    options["model"],
                    service_name=options.get("service"),
                    **options.get("parameters", {}),
                )
                store.record_model(item.id, model.to_dict())
                participants.append(agent)
                scenarios.append(
                    Scenario(
                        {
                            "workflow_work_item_id": item.id,
                            "workflow_question_texts": {
                                q.question_name: q.question_text
                                for q in item.survey.questions
                            },
                        }
                    )
                )
            if len({a.name for a in participants}) != len(opened_items):
                raise ValueError("batch requires distinct participants")
            # Pair agent i only with its own frozen private scenario i.
            job = (
                self._batch_survey(opened_items[0])
                .by(participants)
                .by(scenarios)
                .by(model)
                .zip_assign(over=("agents", "scenarios"))
            )
            jobs_folder = output / "jobs"
            jobs_folder.mkdir(exist_ok=True)
            job_path = (
                jobs_folder
                / f"batch-{opened_items[0].id}-{attempts[opened_items[0].id]['id']}.json"
            )
            job_path.write_text(json.dumps(job.to_dict(), indent=2) + "\n")
            batch = {
                "started_at": datetime.now(timezone.utc).isoformat(),
                "work_item_ids": list(by_id),
                "steps": sorted({item.step_name for item in opened_items}),
                "interviews": len(opened_items),
                "job_path": str(job_path.relative_to(output)),
            }
            with (output / "inference-batches.jsonl").open("a") as handle:
                handle.write(json.dumps({**batch, "event": "started"}) + "\n")
            results = job.run(
                disable_remote_inference=True,
                disable_remote_cache=True,
                cache=False,
                stop_on_exceptions=False,
            )
            seen, failures, superseded_results = set(), [], 0
            for result in results:
                item_id = result.scenario["workflow_work_item_id"]
                if item_id not in by_id or item_id in seen:
                    raise ValueError("unexpected or duplicate work-item result")
                seen.add(item_id)
                item = by_id[item_id]
                if result.agent.name != item.participant_id:
                    raise ValueError("result participant differs from work item")
                record = {
                    "work_item_id": item_id,
                    "step": item.step_name,
                    "participant": item.participant_id,
                    "result": result.to_dict(),
                }
                superseded = store.item(item_id)["status"] in {"skipped", "superseded"}
                if superseded:
                    record["disposition"] = "superseded"
                with (output / "model-calls.jsonl").open("a") as handle:
                    handle.write(json.dumps(record, allow_nan=False) + "\n")
                if superseded:
                    # Preserve already-generated model evidence, but it is not an
                    # accepted participant response and must not mutate state.
                    superseded_results += 1
                    store.finish_attempt(attempts[item_id]["id"], status="abandoned")
                    continue
                try:
                    required = {q.question_name for q in item.survey.questions}
                    if not required.issubset(result.answer) or any(
                        result.answer[name] is None for name in required
                    ):
                        raise ValueError("incomplete model result")
                    coordinator.submit(
                        item_id,
                        dict(result.answer),
                        idempotency_key=f"experiment:{item_id}",
                        attempt_id=attempts[item_id]["id"],
                    )
                except Exception as exc:
                    failures.append(exc)
            if seen != set(by_id):
                failures.append(ValueError("EDSL job returned an incomplete batch"))
            if failures:
                raise failures[0]
            with (output / "inference-batches.jsonl").open("a") as handle:
                handle.write(
                    json.dumps(
                        {
                            **batch,
                            "event": "completed",
                            "results": len(results),
                            "superseded_results": superseded_results,
                            "elapsed_seconds": time.monotonic() - started,
                        }
                    )
                    + "\n"
                )
        except Exception as exc:
            # Keep successful submissions; only unfinished interviews retry.
            for item_id, attempt in attempts.items():
                if store.item(item_id)["status"] not in {
                    "completed",
                    "committing",
                    "skipped",
                    "superseded",
                }:
                    store.finish_attempt(
                        attempt["id"],
                        status="failed",
                        error_kind="exception",
                        error_message=str(exc)[:1000],
                    )
                    store.retry_item(item_id, reason="resume after EDSL batch failure")
            raise
