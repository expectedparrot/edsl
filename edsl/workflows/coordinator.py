"""Coordinator for durable human or simulated-agent workflow execution."""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from collections import defaultdict
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from edsl._data_contracts import canonical_data, definition_fingerprint, validate_data
from edsl.agents import Agent
from edsl.sharedstate import (
    StateBackend,
    StateCondition,
    WriteOperation,
    resolve_read,
    resolve_write,
)
from edsl.sharedstate.dsl_runtime import Runtime
from edsl.sharedstate.steps import StepContext
from edsl.surveys import Survey

from ._definition_cache import definition_cache
from .definition import (
    AllCondition,
    AnyCondition,
    HumanWorkflow,
    MachineCompleteCondition,
    NotCondition,
)
from .store import SQLiteWorkflowStore

_MAX_CACHED_WORKFLOW_BYTES = 2 * 1024 * 1024


@definition_cache(maxsize=8, maxbytes=_MAX_CACHED_WORKFLOW_BYTES)
def _compiled_workflow(encoded: str) -> HumanWorkflow:
    return HumanWorkflow.from_dict(json.loads(encoded))


def _detached_workflow(workflow: HumanWorkflow) -> HumanWorkflow:
    data = workflow.to_dict()
    # Preserve mapping insertion order, including experimenter-supplied metadata.
    # Fingerprint canonicalization has a different purpose from cloning.
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if (
        len(encoded.encode("utf-8")) > _MAX_CACHED_WORKFLOW_BYTES
        or data != json.loads(encoded)
        or any(
            question.get("question_type") == "functional"
            for step in data["steps"]
            for question in step["survey"]["questions"]
        )
    ):
        # Python callers may retain tuple-valued metadata. Preserve the prior
        # clone semantics when a JSON round-trip would change its container.
        # Legacy functional questions also need separately compiled callables;
        # deepcopy cannot detach Python functions and their mutable attributes.
        return HumanWorkflow.from_dict(data)
    # Exact content keys observe caller mutations. Cached objects are private;
    # neither a coordinator nor a backend receives a shared mutable definition.
    return deepcopy(_compiled_workflow(encoded))


@dataclass(frozen=True)
class OpenedWorkItem:
    id: str
    instance_id: str
    step_name: str
    participant_id: str
    survey: Survey
    shared_state: Mapping[str, Any]
    state_versions: Mapping[str, int]


class ResponseContractError(ValueError):
    """A submitted answer failed a declared response contract."""


class WorkflowCoordinator:
    """Turns completed submissions into newly deliverable work."""

    def __init__(
        self,
        workflow: HumanWorkflow,
        store: SQLiteWorkflowStore,
        *,
        state_backends: Mapping[str, StateBackend] | None = None,
    ):
        self.workflow = _detached_workflow(workflow)
        # This coordinator owns a detached copy of the pinned definition.
        self._observation_definition = canonical_data(self.workflow.to_dict())
        self.has_deadlines = any(
            "deadline" in step.metadata for step in self.workflow.steps
        )
        self.has_releases = any(
            "not_before" in step.metadata for step in self.workflow.steps
        )
        self.has_timers = self.has_deadlines or self.has_releases
        self.store = store
        self.state_backends = dict(state_backends or {})
        fingerprints = {}

        def state_fingerprint(definition):
            # The detached workflow shares native definitions across operations.
            # Check each object once in this construction, as the document-scoped
            # serializer does. Retain the object to prevent identity reuse; never
            # retain this cache on a coordinator, backend or subsequent request.
            # A new coordinator always reads mutable backend definitions again.
            identity = id(definition)
            if identity not in fingerprints:
                fingerprints[identity] = (
                    definition,
                    definition_fingerprint(definition.to_dict()),
                )
            return fingerprints[identity][1]

        for step in self.workflow.steps:
            for operation in (*step.reads, *step.writes):
                backend = self._backend(operation.state_id)
                if (
                    backend.state_map.state_id != operation.state_id
                    or state_fingerprint(backend.state_map.definition)
                    != state_fingerprint(operation.definition)
                ):
                    raise ValueError(
                        "workflow operation and state backend use different definitions"
                    )
        for rule in self.workflow.pause_rules:
            backend = self._backend(rule.read.state_id)
            if state_fingerprint(backend.state_map.definition) != state_fingerprint(
                rule.read.definition
            ):
                raise ValueError(
                    "pause rule and state backend use different definitions"
                )
        for block in self.workflow.repeat_blocks:
            for iteration in block.iterations:
                for condition in self._condition_nodes(iteration.until):
                    if isinstance(condition, MachineCompleteCondition):
                        self._validate_machine_condition(condition.state_condition)

    @staticmethod
    def _condition_nodes(condition):
        if condition is None:
            return
        yield condition
        if isinstance(condition, (AllCondition, AnyCondition)):
            for child in condition.conditions:
                yield from WorkflowCoordinator._condition_nodes(child)
        elif isinstance(condition, NotCondition):
            yield from WorkflowCoordinator._condition_nodes(condition.condition)

    def _validate_machine_condition(self, condition: StateCondition) -> None:
        backend = self._backend(condition.state_id)
        if backend.state_map.state_id != condition.state_id or definition_fingerprint(
            backend.state_map.definition.to_dict()
        ) != definition_fingerprint(condition.definition.to_dict()):
            raise ValueError(
                "repeat condition and state backend use different definitions"
            )
        if condition.target not in condition.definition.machines:
            raise ValueError("repeat condition references an unknown Machine")

    def resume(self, instance_id: str) -> None:
        """Acknowledge a declared observation pause without terminating the market."""
        self.store.assert_definition(instance_id, self.workflow.to_dict())
        pauses = [
            e for e in self.store.events(instance_id) if e["kind"] == "workflow.paused"
        ]
        if pauses:
            rule = next(
                r for r in self.workflow.pause_rules if r.name == pauses[-1]["rule"]
            )
            backend = self._backend(rule.read.state_id)
            machine = backend.state_map.definition.machines[rule.read.target]
            permitted = Runtime().evaluate(
                rule.resume_when,
                {
                    "state": backend.snapshot(rule.read.scope).state[rule.read.target],
                    "constant": machine.constants,
                    "input": {},
                    "current": {},
                },
            )
            if permitted is not True:
                raise ValueError("workflow pause's resume condition is not satisfied")
        self.store.resume_paused(instance_id)
        self.reevaluate(instance_id)

    def _pause_at_boundary(self, instance_id: str) -> bool:
        if self.store.instance_status(instance_id) == "paused":
            return True
        checked = self.store.pause_checks(instance_id)
        for rule in self.workflow.pause_rules:
            if rule.name in checked or not self._step_succeeded(
                instance_id, rule.after
            ):
                continue
            # A global pause is applied only when no other work is in flight.
            if any(
                i["status"] in {"ready", "in_progress", "committing"}
                for i in self.store.items(instance_id)
            ):
                # Drain already released work, but do not release successors
                # past this boundary until its pause predicate is checked.
                return True
            backend = self._backend(rule.read.state_id)
            snapshot = backend.snapshot(rule.read.scope)
            machine = backend.state_map.definition.machines[rule.read.target]
            matched = Runtime().evaluate(
                rule.condition,
                {
                    "state": snapshot.state[rule.read.target],
                    "constant": machine.constants,
                    "input": {},
                    "current": {},
                },
            )
            if not isinstance(matched, bool):
                raise ValueError("pause condition must evaluate to a boolean")
            if self.store.record_pause_check(
                instance_id,
                rule.name,
                matched,
                {"after": rule.after, "state_version": snapshot.version},
            ):
                return True
        return False

    @classmethod
    def restore(
        cls,
        instance_id: str,
        store: SQLiteWorkflowStore,
        *,
        state_backends: Mapping[str, StateBackend] | None = None,
    ) -> "WorkflowCoordinator":
        """Restore a coordinator from the instance's pinned protocol snapshot."""
        workflow = HumanWorkflow.from_dict(store.definition(instance_id))
        coordinator = cls(workflow, store, state_backends=state_backends)
        store.assert_definition(instance_id, coordinator.workflow.to_dict())
        return coordinator

    def launch(
        self,
        participants: Sequence[Agent],
        *,
        instance_id: str | None = None,
        random_seed: str | int | None = None,
    ) -> str:
        instance_id = instance_id or str(uuid4())
        if random_seed is not None and (
            isinstance(random_seed, bool) or not isinstance(random_seed, (str, int))
        ):
            raise TypeError("random_seed must be a string or integer")
        encoded: list[tuple[str, dict[str, Any]]] = []
        seen: set[str] = set()
        for index, agent in enumerate(participants):
            participant_id = agent.name or f"participant-{index + 1}"
            if participant_id in seen:
                raise ValueError(
                    f"participant identifiers must be unique: {participant_id!r}"
                )
            seen.add(participant_id)
            encoded.append((participant_id, agent.to_dict()))
        assignments = []
        for step in self.workflow.steps:
            matches = [
                participant_id
                for participant_id, data in encoded
                if step.assignee.matches(data.get("traits", {}))
            ]
            if not matches:
                raise ValueError(f"step {step.name!r} has no matching participant")
            from .definition import Quorum

            if isinstance(step.completion, Quorum) and step.completion.count > len(
                matches
            ):
                raise ValueError(
                    f"step {step.name!r} requires quorum {step.completion.count}, "
                    f"but only {len(matches)} participants match"
                )
            assignments.extend(
                (step.name, participant_id) for participant_id in matches
            )
        self.store.create_instance(
            instance_id,
            self.workflow.to_dict(),
            encoded,
            random_seed=random_seed,
            assignments=assignments,
        )
        self.reevaluate(instance_id)
        return instance_id

    def reevaluate(self, instance_id: str) -> None:
        self.store.assert_definition(instance_id, self.workflow.to_dict())
        self._settle_quorums(instance_id)
        if self._pause_at_boundary(instance_id):
            return
        items = [dict(item) for item in self.store.items(instance_id)]
        # Creation timestamps can be identical (including under a test clock).
        # Propagate terminal/skipped dependencies in validated graph order,
        # never in the incidental UUID order used to break timestamp ties.
        positions = {step.name: index for index, step in enumerate(self.workflow.steps)}
        items.sort(key=lambda item: positions[item["step_name"]])
        by_step = defaultdict(list)
        for item in items:
            by_step[item["step_name"]].append(item)
        for item in items:
            if item["status"] != "blocked":
                continue
            step = self.workflow.step(item["step_name"])
            dependencies = [
                dependency_item
                for dependency in (*step.after, *step.settled_after)
                for dependency_item in by_step[dependency]
            ]
            if not all(
                dependency["status"] in ("completed", "skipped", "superseded")
                for dependency in dependencies
            ):
                continue
            if step.enabled_when is None and any(
                not self._items_succeeded(dependency, by_step[dependency])
                for dependency in step.after
            ):
                if self.store.skip(item["id"], reason="dependency skipped"):
                    item["status"] = "skipped"
            elif self._enabled(instance_id, step.enabled_when):
                from .deadlines import deadline_config, release_config

                release = release_config(step)
                if release is not None and not self.store.release_ready(
                    item["id"], release
                ):
                    continue
                if self.store.make_ready(item["id"], deadline=deadline_config(step)):
                    item["status"] = "ready"
            else:
                repeat = step.metadata.get("repeat")
                reason = (
                    f"repeat {repeat['name']!r} terminated before iteration "
                    f"{repeat['iteration']}"
                    if repeat
                    else "enable condition was false"
                )
                if self.store.skip(item["id"], reason=reason):
                    item["status"] = "skipped"
        self.store.finish_instance_if_complete(instance_id)

    def _settle_quorums(self, instance_id: str) -> None:
        from .definition import Quorum, FirstMatchingAnswer

        for step in self.workflow.steps:
            if not isinstance(step.completion, (Quorum, FirstMatchingAnswer)):
                continue
            items = self.store.items(instance_id, step_name=step.name)
            completed = sum(item["status"] == "completed" for item in items)
            reached = (
                completed >= step.completion.count
                if isinstance(step.completion, Quorum)
                else self._has_matching_answer(step.completion, items)
            )
            if reached:
                for item in items:
                    if item["status"] not in (
                        "completed",
                        "skipped",
                        "superseded",
                        "committing",
                    ):
                        self.store.skip(
                            item["id"],
                            reason=(
                                "quorum reached"
                                if isinstance(step.completion, Quorum)
                                else "matching answer completed"
                            ),
                            superseded=True,
                        )

    def _has_matching_answer(self, policy, items) -> bool:
        for item in items:
            if item["status"] != "completed":
                continue
            answers = self.store.item_answers(item["id"])
            if (
                policy.question_name in answers
                and answers[policy.question_name] == policy.equals
            ):
                return True
        return False

    def _step_succeeded(self, instance_id: str, step_name: str) -> bool:
        return self._items_succeeded(
            step_name, self.store.items(instance_id, step_name=step_name)
        )

    def _items_succeeded(self, step_name: str, items) -> bool:
        from .definition import Quorum, FirstMatchingAnswer

        policy = self.workflow.step(step_name).completion
        if isinstance(policy, Quorum):
            return sum(item["status"] == "completed" for item in items) >= policy.count
        if isinstance(policy, FirstMatchingAnswer) and self._has_matching_answer(
            policy, items
        ):
            return True
        return bool(items) and all(item["status"] == "completed" for item in items)

    def _step_complete(self, instance_id: str, step_name: str) -> bool:
        items = self.store.items(instance_id, step_name=step_name)
        return bool(items) and all(
            item["status"] in ("completed", "skipped", "superseded") for item in items
        )

    def _enabled(self, instance_id: str, condition) -> bool:
        from .definition import (
            AllCondition,
            AnswerCondition,
            AnyCondition,
            ChanceCondition,
            ExpressionCondition,
            NotCondition,
            OutputCountCondition,
            OutputDisagreementCondition,
            OutputMajorityCondition,
            OutputRangeCondition,
            StepCompletedCondition,
            MachineCompleteCondition,
        )

        if condition is None:
            return True
        if isinstance(condition, AnswerCondition):
            answers = self.store.step_answers(instance_id, condition.step_name)
            return bool(answers) and all(
                answer.get(condition.question_name) == condition.equals
                for answer in answers
            )
        if isinstance(condition, StepCompletedCondition):
            return self._step_succeeded(instance_id, condition.step_name)
        if isinstance(condition, MachineCompleteCondition):
            state_condition = condition.state_condition
            backend = self._backend(state_condition.state_id)
            snapshot = backend.snapshot(state_condition.scope)
            machine = state_condition.definition.machines[state_condition.target]
            runtime = getattr(backend, "runtime", None) or Runtime()
            return runtime.complete(machine, snapshot.state[state_condition.target])
        if isinstance(condition, AllCondition):
            return all(
                self._enabled(instance_id, item) for item in condition.conditions
            )
        if isinstance(condition, AnyCondition):
            return any(
                self._enabled(instance_id, item) for item in condition.conditions
            )
        if isinstance(condition, NotCondition):
            return not self._enabled(instance_id, condition.condition)
        if isinstance(condition, ChanceCondition):
            digest = hashlib.sha256(
                f"{self.store.random_seed(instance_id)}:{condition.key}".encode("utf-8")
            ).digest()
            draw = int.from_bytes(digest, "big") / (1 << (8 * len(digest)))
            return draw < condition.probability
        if isinstance(condition, ExpressionCondition):
            return bool(self._evaluate_expression(instance_id, condition.expression))
        if isinstance(condition, OutputCountCondition):
            values = self._output_values(
                instance_id, condition.step_name, condition.question_name
            )
            return (
                sum(value == condition.value for value in values) >= condition.minimum
            )
        if isinstance(condition, OutputDisagreementCondition):
            values = self._output_values(
                instance_id, condition.step_name, condition.question_name
            )
            return (
                len(values) > 1 and len({self._hashable(value) for value in values}) > 1
            )
        if isinstance(condition, OutputMajorityCondition):
            values = self._output_values(
                instance_id, condition.step_name, condition.question_name
            )
            return (
                bool(values)
                and sum(value == condition.value for value in values) > len(values) / 2
            )
        if isinstance(condition, OutputRangeCondition):
            values = self._output_values(
                instance_id, condition.step_name, condition.question_name
            )
            try:
                numeric = [float(value) for value in values]
            except (TypeError, ValueError):
                return False
            return bool(numeric) and max(numeric) - min(numeric) <= condition.maximum
        raise TypeError(f"unsupported workflow condition {type(condition).__name__}")

    def _output_values(
        self, instance_id: str, step_name: str, question_name: str
    ) -> list[Any]:
        return [
            answers[question_name]
            for answers in self.store.step_answers(instance_id, step_name)
            if question_name in answers
        ]

    def _evaluate_expression(
        self,
        instance_id: str,
        expression,
        derived: Mapping[str, Mapping[str, Any]] | None = None,
        bindings: Mapping[str, Any] | None = None,
    ) -> Any:
        from .definition import WorkflowExpression

        def evaluate(value):
            return (
                self._evaluate_expression(instance_id, value, derived, bindings)
                if isinstance(value, WorkflowExpression)
                else value
            )

        op = expression.op
        if op in {"submission_value", "submission_participant"}:
            if bindings is None or op not in bindings:
                raise ValueError(f"{op} is only valid inside a submission map")
            return bindings[op]
        if op == "joined_value":
            if bindings is None or "joined_values" not in bindings:
                raise ValueError(
                    "joined_value is only valid inside a participant join map"
                )
            return bindings["joined_values"][expression.options["source"]][
                expression.options["question_name"]
            ]
        if op == "map_submissions":
            submissions = evaluate(expression.args[0])
            question = expression.options["question_name"]
            mapped = {}
            for submission in submissions:
                try:
                    own_value = submission["answers"][question]
                except KeyError as exc:
                    raise ValueError(
                        f"submission has no answer for mapped question {question!r}"
                    ) from exc
                mapped[submission["participant_id"]] = self._evaluate_expression(
                    instance_id,
                    expression.args[1],
                    derived,
                    {
                        "submission_value": own_value,
                        "submission_participant": submission["participant_id"],
                    },
                )
            if not mapped:
                raise LookupError("submission-map inputs are not available")
            return mapped
        if op == "map_joined_submissions":
            rows = evaluate(expression.args[0])
            if not rows:
                raise LookupError("joined submission inputs are not available")
            return {
                row["participant_id"]: self._evaluate_expression(
                    instance_id,
                    expression.args[1],
                    derived,
                    {
                        "joined_values": row["sources"],
                        "submission_participant": row["participant_id"],
                    },
                )
                for row in rows
            }
        if op == "if_else":
            condition = evaluate(expression.args[0])
            return evaluate(expression.args[1] if condition else expression.args[2])
        args = [evaluate(item) for item in expression.args]
        if op == "literal":
            return args[0]
        if op == "length":
            return len(args[0])
        if op == "parameter":
            try:
                return self.workflow.metadata["parameters"][expression.options["name"]][
                    "value"
                ]
            except KeyError as exc:
                raise ValueError(
                    f"unknown workflow parameter {expression.options['name']!r}"
                ) from exc
        if op == "seeded_uniform":
            digest = hashlib.sha256(
                f"{self.store.random_seed(instance_id)}:{expression.options['key']}".encode(
                    "utf-8"
                )
            ).digest()
            unit = int.from_bytes(digest, "big") / (1 << (8 * len(digest)))
            return args[0] + (args[1] - args[0]) * unit
        if op == "seeded_integer":
            digest = hashlib.sha256(
                f"{self.store.random_seed(instance_id)}:{expression.options['key']}".encode(
                    "utf-8"
                )
            ).digest()
            return args[0] + int.from_bytes(digest, "big") % (args[1] - args[0] + 1)
        if op == "step_outputs":
            values = self._output_values(
                instance_id,
                expression.options["step_name"],
                expression.options["question_name"],
            )
            if not values:
                raise LookupError("workflow output is not available")
            return values
        if op == "step_answer":
            values = self._output_values(
                instance_id,
                expression.options["step_name"],
                expression.options["question_name"],
            )
            if len(values) != 1:
                raise LookupError(
                    "workflow answer requires exactly one available value"
                )
            return values[0]
        if op == "step_submissions":
            return [
                {"participant_id": item["participant_id"], "answers": dict(answers)}
                for item in self.store.items(
                    instance_id, step_name=expression.options["step_name"]
                )
                if (answers := self.store.item_answers(item["id"])) is not None
            ]
        if op == "join_submissions":
            names = tuple(expression.options["names"])
            indexed = [
                {item["participant_id"]: item["answers"] for item in submissions}
                for submissions in args
            ]
            participant_sets = [set(items) for items in indexed]
            if (
                not participant_sets
                or not participant_sets[0]
                or any(items != participant_sets[0] for items in participant_sets[1:])
            ):
                raise LookupError(
                    "participant join inputs are incomplete or do not match"
                )
            return [
                {
                    "participant_id": participant_id,
                    "sources": {
                        name: indexed[position][participant_id]
                        for position, name in enumerate(names)
                    },
                }
                for participant_id in sorted(participant_sets[0])
            ]
        if op == "derived_ref":
            available = (
                derived if derived is not None else self._evaluate_derived(instance_id)
            )
            return available[expression.options["name"]][expression.options["field"]]
        if op in {"mean", "median", "minimum", "maximum", "range", "sum"}:
            values = [float(value) for value in args[0]]
            if not values:
                raise ValueError(f"{op} requires at least one numeric value")
            operations = {
                "mean": statistics.fmean,
                "median": statistics.median,
                "minimum": min,
                "maximum": max,
                "range": lambda items: max(items) - min(items),
                "sum": sum,
            }
            return operations[op](values)
        if op == "count_value":
            return sum(value == args[1] for value in args[0])
        if op == "all_equal":
            if not args[0]:
                raise LookupError("all_equal inputs are not available")
            return len({self._hashable(value) for value in args[0]}) == 1
        if op == "absolute":
            return abs(args[0])
        if op == "order_statistic":
            values = [float(value) for value in args[0]]
            rank = int(expression.options["rank"])
            if rank < 1 or rank > len(values):
                raise LookupError(
                    f"order-statistic rank {rank} is unavailable for {len(values)} values"
                )
            reverse = expression.options.get("direction") == "largest"
            if expression.options.get("direction") not in {"largest", "smallest"}:
                raise ValueError(
                    "order-statistic direction must be 'largest' or 'smallest'"
                )
            return sorted(values, reverse=reverse)[rank - 1]
        binary = {
            "contains": lambda left, right: right in left,
            "add": lambda left, right: left + right,
            "subtract": lambda left, right: left - right,
            "multiply": lambda left, right: left * right,
            "divide": lambda left, right: left / right,
            "at_most": lambda left, right: left <= right,
            "at_least": lambda left, right: left >= right,
            "equals": lambda left, right: left == right,
        }
        if op in binary:
            return binary[op](*args)
        if op == "get_item":
            collection, key = args
            if isinstance(collection, Mapping):
                return collection[str(key)]
            return collection[int(key)]
        if op == "lookup":
            key = str(args[0])
            mapping = expression.options["mapping"]
            if key in mapping:
                return evaluate(mapping[key])
            if expression.options.get("has_default"):
                return evaluate(expression.options["default"])
            raise KeyError(f"lookup has no value for key {key!r}")
        if op == "payoff_matrix":
            submissions = sorted(args[0], key=lambda item: item["participant_id"])
            if len(submissions) != 2:
                raise LookupError("payoff_matrix inputs are not available")
            question = expression.options["question_name"]
            action_codes = expression.options.get("action_codes")
            actions = [str(item["answers"][question]) for item in submissions]
            if action_codes is None:
                codes = [action[0].upper() for action in actions]
            else:
                try:
                    codes = [action_codes[action] for action in actions]
                except KeyError as exc:
                    raise ValueError(
                        f"no payoff-matrix action code for submitted answer {exc.args[0]!r}"
                    ) from exc
            key = "".join(codes)
            try:
                values = expression.options["matrix"][key]
            except KeyError as exc:
                raise ValueError(
                    f"payoff matrix has no outcome for action-code key {key!r}"
                ) from exc
            if len(values) != len(submissions):
                raise ValueError(
                    f"payoff matrix outcome {key!r} must contain {len(submissions)} payoffs"
                )
            return {
                item["participant_id"]: values[index]
                for index, item in enumerate(submissions)
            }
        if op == "argmin_by":
            submissions, target = args
            if not submissions:
                raise LookupError("ranking inputs are not available")
            question = expression.options["question_name"]
            distances = [
                (
                    abs(float(item["answers"][question]) - float(target)),
                    item["participant_id"],
                )
                for item in submissions
            ]
            best = min(distance for distance, _ in distances)
            winners = [
                participant for distance, participant in distances if distance == best
            ]
            return winners if expression.options["ties"] == "all" else winners[:1]
        raise ValueError(f"unsupported workflow expression operator {op!r}")

    def _evaluate_derived(self, instance_id: str) -> dict[str, dict[str, Any]]:
        derived: dict[str, dict[str, Any]] = {}
        for definition in self.workflow.derived_values:
            if not all(
                self._step_complete(instance_id, name)
                for name in definition.dependencies
            ):
                continue
            try:
                derived[definition.name] = {
                    name: self._evaluate_expression(instance_id, expression, derived)
                    for name, expression in definition.fields.items()
                }
                validate_data(
                    derived[definition.name], path=f"derived value {definition.name}"
                )
            except (LookupError, KeyError):
                continue
        return derived

    @staticmethod
    def _hashable(value: Any) -> str:
        import json

        return json.dumps(value, sort_keys=True, default=str)

    def open(self, item_id: str) -> OpenedWorkItem:
        from .visibility import visible_derived

        item = self.store.item(item_id)
        if self.store.instance_status(item["instance_id"]) == "paused":
            raise ValueError(
                "workflow is paused; explicitly resume before opening work"
            )
        self.store.assert_definition(item["instance_id"], self.workflow.to_dict())
        if item["status"] not in ("ready", "in_progress"):
            raise ValueError(f"work item {item_id!r} is not ready")
        saved = self.store.rendered_item(item_id)
        if saved is not None:
            self.store.mark_opened(item_id)
            return self._opened(item, saved)
        step = self.workflow.step(item["step_name"])
        agent_data = self.store.participant(item["instance_id"], item["participant_id"])
        traits = {**dict(agent_data.get("traits", {})), "name": item["participant_id"]}
        context = StepContext({}, item_id, agent_traits=traits)
        views: dict[str, Any] = {}
        versions: dict[str, int] = {}
        for read in step.reads:
            backend = self._backend(read.state_id)
            observed = backend.read(resolve_read(read, context))
            views[read.target] = observed.value
            versions[read.target] = observed.version
        history_answers, history_submissions = self.store.render_history(
            item["instance_id"]
        )
        visible_steps = {
            workflow_step.name
            for workflow_step in self.workflow.steps
            if workflow_step.name in history_answers
            and (
                workflow_step.output_visibility is None
                or any(
                    selector.matches(traits)
                    for selector in workflow_step.output_visibility
                )
            )
        }
        prior_answers = {
            name: answers
            for name, answers in history_answers.items()
            if name in visible_steps
        }
        prior_submissions = {
            name: submissions
            for name, submissions in history_submissions.items()
            if name in visible_steps
        }
        participant_views = {}
        for view in step.participant_submission_views:
            submissions = prior_submissions.get(view.source_step, [])
            own = next(
                (
                    submission
                    for submission in submissions
                    if submission["participant_id"] == item["participant_id"]
                ),
                None,
            )
            participant_views[view.name] = {
                view.own_key: own,
                view.others_key: [
                    submission
                    for submission in submissions
                    if submission["participant_id"] != item["participant_id"]
                ],
            }
        replacements = {
            "shared_state": views,
            "participant": traits,
            "workflow": {
                "answers": {
                    name: answers[0]
                    for name, answers in prior_answers.items()
                    if answers
                },
                "outputs": {
                    name: answers for name, answers in prior_answers.items() if answers
                },
                "submissions": {
                    name: submissions
                    for name, submissions in prior_submissions.items()
                    if submissions
                },
                "participant_views": participant_views,
                "derived": visible_derived(
                    self.workflow,
                    step,
                    traits,
                    self._evaluate_derived(item["instance_id"]),
                ),
            },
        }
        survey_data = step.survey.to_dict()
        from .rendering import WorkflowTemplateRenderer

        renderer = WorkflowTemplateRenderer()
        questions = {
            q.question_name: q.render(
                replacements, template_renderer=renderer
            ).to_dict()
            for q in step.survey.questions
        }
        # A contingent action's available range is part of the frozen question,
        # not merely an error discovered after the participant submits it.
        for name, (minimum, maximum) in step.answer_bounds.items():
            question = questions[name]
            if question["question_type"] != "numerical":
                raise ValueError("Dynamic answer bounds require numerical questions")
            for key, expression, combine in (
                ("min_value", minimum, max),
                ("max_value", maximum, min),
            ):
                if expression is None:
                    continue
                value = self._evaluate_expression(item["instance_id"], expression)
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise ValueError(
                        f"Dynamic bound {name}.{key} must be a finite number"
                    )
                existing = question.get(key)
                question[key] = (
                    combine(existing, value) if existing is not None else value
                )
            if (
                question.get("min_value") is not None
                and question.get("max_value") is not None
                and question["min_value"] > question["max_value"]
            ):
                raise ValueError(
                    f"Dynamic bounds for {name} have an empty feasible range"
                )
        if step.metadata.get("view_tables"):
            from .observation_tables import render_tables, tables_text

            prefix = (
                tables_text(render_tables(step.metadata["view_tables"], views)) + "\n\n"
            )
            for question in questions.values():
                question["question_text"] = prefix + question["question_text"]
        # Save each question's own rendered stem before adding recalled context.
        # Otherwise explicit multi-turn recall recursively duplicates old history.
        question_stems = {name: q["question_text"] for name, q in questions.items()}
        participant_history = self.store.participant_history(
            item["instance_id"], item["participant_id"], step.participant_history
        )
        if participant_history:
            # Add literal history AFTER Jinja rendering: prior answers are data,
            # including any template syntax a participant happened to enter.
            import json

            lines = ["Your previous experience:"]
            for entry in participant_history:
                lines.extend(
                    [
                        "Earlier question:",
                        entry["question_text"],
                        *(
                            [
                                "Displayed options: "
                                + json.dumps(
                                    entry["question_options"], ensure_ascii=False
                                )
                            ]
                            if "question_options" in entry
                            else []
                        ),
                        (
                            "Automatic timeout answer: "
                            if entry.get("response_source") == "timeout"
                            else "Your answer: "
                        )
                        + json.dumps(entry["answer"], ensure_ascii=False),
                    ]
                )
            context_text = "\n".join(lines) + "\n\nCurrent question:\n"
            for question in questions.values():
                question["question_text"] = context_text + question["question_text"]
        # All frozen stems can contain participant-supplied text, including
        # messages delivered through shared state without a history selection.
        # The later model prompt pass must not reinterpret that text as Jinja.
        import re
        from edsl.questions import QuestionBase

        for question in questions.values():
            presentation = str(QuestionBase.from_dict(question).question_presentation)
            question["question_presentation"] = re.sub(
                r"{{\s*question_text\s*}}",
                "{{ question_text | verbatim }}",
                presentation,
            )
        survey_data["questions"] = [
            questions.get(q.get("question_name"), q) for q in survey_data["questions"]
        ]
        survey_data["memory_plan"]["survey_question_texts"] = [
            questions[q.question_name]["question_text"] for q in step.survey.questions
        ]
        rendered = Survey.from_dict(survey_data)
        saved = self.store.record_render(
            item_id,
            survey=rendered.to_dict(),
            shared_state=views,
            state_versions=versions,
            participant_history=participant_history,
            question_stems=question_stems,
        )
        self.store.mark_opened(item_id)
        return self._opened(item, saved)

    @staticmethod
    def _opened(item, saved) -> OpenedWorkItem:
        return OpenedWorkItem(
            id=item["id"],
            instance_id=item["instance_id"],
            step_name=item["step_name"],
            participant_id=item["participant_id"],
            survey=Survey.from_dict(saved["survey"]),
            shared_state=saved["shared_state"],
            state_versions=saved["state_versions"],
        )

    def observe(self, item_id: str):
        """Read declared views and save an immutable participant-facing display."""
        from .rendering import WorkflowTemplateRenderer

        item = self.store.item(item_id)
        step = self.workflow.step(item["step_name"])
        config = step.metadata.get("live_observation")
        if config is None:
            return None
        if item["status"] == "in_progress":
            if self.store.instance_status(item["instance_id"]) == "paused":
                raise ValueError(
                    "workflow is paused; explicitly resume before opening work"
                )
            self.store.assert_encoded_definition(
                item["instance_id"], self._observation_definition
            )
        else:
            self.open(item_id)  # First render or reject an unavailable item.
        agent = self.store.participant(item["instance_id"], item["participant_id"])
        traits = {**agent.get("traits", {}), "name": item["participant_id"]}
        context = StepContext({}, item_id, agent_traits=traits)
        views, versions = {}, {}
        for read in step.reads:
            if read.target not in config["targets"]:
                continue
            value = self._backend(read.state_id).read(resolve_read(read, context))
            views[read.target], versions[read.target] = value.value, value.version
        text = WorkflowTemplateRenderer().render_string(
            config["text"], {"shared_state": views, "participant": traits}
        )
        display = {"title": config["title"], "text": text}
        if config.get("tables"):
            from .observation_tables import render_tables, tables_text

            tables = render_tables(config["tables"], views)
            display.update(
                prose=text, tables=tables, text=text + "\n\n" + tables_text(tables)
            )
        return self.store.record_observation(
            item_id,
            display=display,
            shared_state=views,
            state_versions=versions,
        )

    def submit(
        self,
        item_id: str,
        answers: Mapping[str, Any],
        *,
        idempotency_key: str,
        attempt_id: str | None = None,
        observation_id: str | None = None,
        _deadline_expired: bool = False,
    ) -> None:
        item = self.store.item(item_id)
        self.store.assert_definition(item["instance_id"], self.workflow.to_dict())
        step = self.workflow.step(item["step_name"])
        if "live_observation" in step.metadata:
            if not isinstance(observation_id, str) or not observation_id:
                raise ValueError("This decision requires its displayed observation_id")
            self.store.observation(item_id, observation_id)
        elif observation_id is not None:
            raise ValueError("This step does not accept live observations")
        from .structured import structured_contract_from_dict

        contracts = [
            structured_contract_from_dict(data)
            for data in step.metadata.get("response_contracts", ())
        ]
        try:
            for contract in contracts:
                if hasattr(contract, "normalize"):
                    answers = contract.normalize(answers)
        except ValueError as exc:
            raise ResponseContractError(str(exc)) from exc
        validate_data(dict(answers), path="workflow answers")
        if self.store.submission_intent(item_id) is not None:
            # Retry validation is against the accepted response, not live bounds
            # or a newly resolved set of effects.
            self.store.prepare_submission(
                item_id,
                answers,
                idempotency_key,
                attempt_id=attempt_id,
                operations=(),
                observation_id=observation_id,
                deadline_expired=_deadline_expired,
            )
            self._commit_submission(item_id)
            self.reevaluate(item["instance_id"])
            return
        if self.store.instance_status(item["instance_id"]) == "paused":
            raise ValueError(
                "workflow is paused; explicitly resume before submitting work"
            )
        from .structured import validate_text_requirements

        validate_text_requirements(
            step.survey, answers, step.metadata.get("optional_text_questions", ())
        )
        try:
            for contract in contracts:
                contract.validate(answers)
        except ValueError as exc:
            raise ResponseContractError(str(exc)) from exc
        for question_name, (minimum, maximum) in step.answer_bounds.items():
            if question_name not in answers:
                continue
            value = float(answers[question_name])
            if not math.isfinite(value):
                raise ValueError(f"answer {question_name!r} must be finite")
            low = (
                self._evaluate_expression(item["instance_id"], minimum)
                if minimum is not None
                else None
            )
            high = (
                self._evaluate_expression(item["instance_id"], maximum)
                if maximum is not None
                else None
            )
            if (low is not None and value < float(low)) or (
                high is not None and value > float(high)
            ):
                raise ValueError(
                    f"answer {question_name!r}={value:g} is outside dynamic bounds [{low}, {high}]"
                )
        agent_data = self.store.participant(item["instance_id"], item["participant_id"])
        context = StepContext(
            dict(answers),
            item_id,
            agent_traits={
                **dict(agent_data.get("traits", {})),
                "name": item["participant_id"],
            },
        )
        operations = [resolve_write(write, context).to_dict() for write in step.writes]
        self.store.prepare_submission(
            item_id,
            answers,
            idempotency_key,
            attempt_id=attempt_id,
            operations=operations,
            observation_id=observation_id,
            deadline_expired=_deadline_expired,
        )
        self._commit_submission(item_id)
        self.reevaluate(item["instance_id"])

    def advance_time(self, instance_id: str) -> bool:
        """Apply due expiry policies; a real-time host calls this periodically.

        The acceptance transaction enforces the deadline independently, so a
        delayed host tick cannot admit a late response. Accepted effects retain
        ownership and finish normally. Expiry answers are separately attributed.
        """
        if not self.has_timers or self.store.instance_status(instance_id) != "running":
            return False
        changed = False
        if self.has_releases and self.store.waiting_releases(instance_id, due=True):
            self.reevaluate(instance_id)
            changed = True
        while self.store.instance_status(instance_id) == "running":
            due = self.store.due_items(instance_id)
            if not due:
                break
            progressed = False
            for item in due:
                config = self.store.deadline(item["id"])
                if config["on_expiry"] == "skip":
                    applied = self.store.skip(
                        item["id"], reason="deadline expired", deadline_expired=True
                    )
                    if applied:
                        self.reevaluate(instance_id)
                else:
                    from .live import validate_answers

                    try:
                        opened = self.open(item["id"])
                        answers = validate_answers(opened.survey, config["answers"])
                        observation = self.observe(item["id"])
                        self.submit(
                            item["id"],
                            answers,
                            idempotency_key=f"deadline:{item['id']}",
                            _deadline_expired=True,
                            observation_id=(
                                observation["id"] if observation is not None else None
                            ),
                        )
                        applied = True
                    except ValueError:
                        # Another accepted response may have won the race after
                        # the due-items snapshot. Never replace its effects.
                        if self.store.item(item["id"])["status"] not in {
                            "committing",
                            "completed",
                            "skipped",
                            "superseded",
                        }:
                            raise
                        applied = False
                progressed |= applied
                changed |= applied
            if not progressed:
                break
        return changed

    def _commit_submission(self, item_id: str) -> None:
        intent = self.store.submission_intent(item_id)
        if intent is None:
            raise ValueError("work item has no accepted submission")
        for effect in self.store.pending_effects(item_id):
            operation = WriteOperation.from_dict(effect["operation"])
            outcome = self._backend(operation.state_id).apply(operation)
            if not outcome.accepted:
                raise RuntimeError(
                    f"shared-state write {operation.step_id!r} was rejected"
                )
            self.store.effect_applied(item_id, effect["position"])
        self.store.complete(item_id, intent["answers"], intent["idempotency_key"])

    def recover(self, instance_id: str, *, max_attempts: int = 1) -> None:
        """Finish accepted effects before scheduling any new model or human work."""
        self.store.assert_definition(instance_id, self.workflow.to_dict())
        for item in self.store.items(instance_id):
            if item["status"] == "committing":
                self._commit_submission(item["id"])
        if self.has_timers:
            self.reevaluate(instance_id)
            self.advance_time(instance_id)
        self.store.recover_items(instance_id, max_attempts=max_attempts)
        self.reevaluate(instance_id)

    def _backend(self, state_id: str) -> StateBackend:
        try:
            return self.state_backends[state_id]
        except KeyError as exc:
            raise KeyError(
                f"no workflow state backend registered for {state_id!r}"
            ) from exc
