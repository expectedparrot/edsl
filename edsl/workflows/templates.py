"""Data-only experiment templates expanding to ordinary WorkflowExperiments.

No game dispatch, imports from template content, eval, or Python callbacks.
Parameter arithmetic reuses the existing shared-state expression interpreter.
"""

from copy import deepcopy
from importlib.resources import files
import json
from pathlib import Path
import re

from edsl._data_contracts import definition_fingerprint, validate_data
from edsl.sharedstate.dsl import decode
from edsl.sharedstate.dsl_runtime import default_runtime
from .experiment import WorkflowExperiment


_SUBSTITUTION = re.compile(r"\$\{([A-Za-z_][A-Za-z_0-9]*)\}")


def template_catalog():
    root = files("edsl.workflows").joinpath("template_data")
    return sorted(p.name[:-5] for p in root.iterdir() if p.name.endswith(".json"))


def load_template(name_or_path):
    path = Path(name_or_path)
    if path.is_file():
        text = path.read_text()
    else:
        if name_or_path not in template_catalog():
            raise ValueError(f"Unknown template: {name_or_path}")
        text = (
            files("edsl.workflows")
            .joinpath("template_data", name_or_path + ".json")
            .read_text()
        )
    return ExperimentTemplate(json.loads(text))


class ExperimentTemplate:
    def __init__(self, definition):
        validate_data(definition, path="experiment template")
        if (
            definition.get("type") != "workflow_experiment_template"
            or definition.get("version") != 1
        ):
            raise ValueError("Unsupported experiment template format")
        required = {
            "name",
            "description",
            "family",
            "parameters",
            "experiment",
            "rehearsals",
        }
        if not required <= definition.keys():
            raise ValueError(
                f"Missing template fields: {sorted(required - definition.keys())}"
            )
        self.definition = deepcopy(definition)

    def parameters(self, supplied=None):
        supplied = {} if supplied is None else supplied
        if not isinstance(supplied, dict):
            raise ValueError("Template parameters must be a JSON object")
        schemas = self.definition["parameters"]
        if set(supplied) - set(schemas):
            raise ValueError(
                f"Unknown parameters: {sorted(set(supplied) - set(schemas))}"
            )
        values = {}
        for name, schema in schemas.items():
            if name not in supplied and "default" not in schema:
                raise ValueError(f"Missing parameter: {name}")
            value = deepcopy(supplied.get(name, schema.get("default")))
            _validate_parameter(value, schema, name)
            values[name] = value
        return values

    def expand(self, supplied=None):
        parameters = self.parameters(supplied)
        expander = _Expander()
        for constraint in self.definition.get("constraints", []):
            if expander.expand(constraint["condition"], parameters) is not True:
                raise ValueError(constraint["message"])
        result = expander.expand(self.definition["experiment"], parameters)
        experiment = WorkflowExperiment.from_dict(result)
        experiment.metadata["template"] = {
            "name": self.definition["name"],
            "fingerprint": definition_fingerprint(self.definition),
            "parameters": parameters,
        }
        experiment.validate()
        return experiment

    def rehearsal(self, name, supplied=None):
        matches = [r for r in self.definition["rehearsals"] if r["name"] == name]
        if len(matches) != 1:
            raise ValueError(f"Unknown or ambiguous rehearsal: {name}")
        case = matches[0]
        parameters = self.parameters({**case.get("parameters", {}), **(supplied or {})})
        return self.expand(parameters), _Expander().expand(case, parameters)


def _validate_parameter(value, schema, name):
    supported = {
        "type",
        "default",
        "minimum",
        "maximum",
        "enum",
        "description",
        "items",
        "minItems",
        "maxItems",
    }
    if set(schema) - supported:
        raise ValueError(
            f"Unknown parameter constraints for {name}: {set(schema) - supported}"
        )
    kind = schema.get("type")
    applicable = {"type", "default", "enum", "description"}
    if kind in {"integer", "number"}:
        applicable |= {"minimum", "maximum"}
    elif kind == "array":
        applicable |= {"items", "minItems", "maxItems"}
    if set(schema) - applicable:
        raise ValueError(
            f"Inapplicable parameter constraints for {name}: {set(schema) - applicable}"
        )
    valid = {
        "integer": type(value) is int,
        "number": type(value) in (int, float),
        "boolean": type(value) is bool,
        "string": isinstance(value, str),
        "array": isinstance(value, list),
        "object": isinstance(value, dict),
    }
    if kind not in valid or not valid[kind]:
        raise ValueError(f"Parameter {name} must be {kind}")
    validate_data(value, path=f"parameter {name}")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f'Parameter {name} must be one of {schema["enum"]}')
    if kind in {"integer", "number"}:
        if (
            "minimum" in schema
            and value < schema["minimum"]
            or "maximum" in schema
            and value > schema["maximum"]
        ):
            raise ValueError(f"Parameter {name} is outside its bounds")
    if kind == "array":
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get(
            "maxItems", 10000
        ):
            raise ValueError(f"Parameter {name} has an invalid length")
        for index, item in enumerate(value):
            if "items" in schema:
                _validate_parameter(item, schema["items"], f"{name}[{index}]")


class _Expander:
    def __init__(self):
        self.remaining = 500_000
        self.runtime = default_runtime()

    def expand(self, value, env, depth=0):
        self.remaining -= 1
        if self.remaining < 0 or depth > 100:
            raise ValueError("Template expansion exceeds its size/depth budget")
        expand = lambda child, scope=env: self.expand(child, scope, depth + 1)
        if isinstance(value, str):

            def substitute(match):
                name = match[1]
                if name not in env:
                    raise ValueError(f"Unknown template variable: {name}")
                if not isinstance(env[name], (str, int, float, bool)):
                    raise ValueError(f"Use $param for structured variable: {name}")
                return str(env[name])

            return _SUBSTITUTION.sub(substitute, value)
        if isinstance(value, list):
            result = []
            for item in value:
                expanded = expand(item)
                if isinstance(item, dict) and "$for" in item:
                    result.extend(expanded)
                else:
                    result.append(expanded)
            return result
        if not isinstance(value, dict):
            return value
        # Native shared-state references belong to the workflow runtime, not
        # the template evaluator. Preserve their tags while expanding names.
        if set(value) in ({"$answer"}, {"$current"}):
            key = next(iter(value))
            return {key: expand(value[key])}
        directives = [key for key in value if key.startswith("$")]
        if directives:
            directive = directives[0]
            expected = {
                "$param": {"$param"},
                "$eval": {"$eval"},
                "$if": {"$if", "then", "else"},
                "$for": {"$for", "body"},
                "$let": {"$let", "body"},
                "$literal": {"$literal"},
            }
            if directive not in expected or set(value) != expected[directive]:
                raise ValueError(f"Invalid template directive: {directive}")
            if directive == "$literal":
                return deepcopy(value["$literal"])
            if directive == "$param":
                if value["$param"] not in env:
                    raise ValueError(f'Unknown template variable: {value["$param"]}')
                return deepcopy(env[value["$param"]])
            if directive == "$eval":
                return self.runtime.evaluate(
                    decode(expand(value["$eval"])), {"input": env, "constant": env}
                )
            if directive == "$if":
                condition = expand(value["$if"])
                if type(condition) is not bool:
                    raise ValueError("$if requires a boolean condition")
                return expand(value["then"] if condition else value["else"])
            if directive == "$let":
                nested = dict(env)
                for name, expression in value["$let"].items():
                    if name in nested:
                        raise ValueError(f"Template variables cannot shadow {name}")
                    nested[name] = expand(expression, nested)
                return expand(value["body"], nested)
            loop = value["$for"]
            if set(loop) not in ({"var", "range"}, {"var", "items"}):
                raise ValueError("$for requires var and either range or items")
            name = loop["var"]
            if not isinstance(name, str) or not name.isidentifier() or name in env:
                raise ValueError("Loop variables must be fresh identifiers")
            if "range" in loop:
                bounds = expand(loop["range"])
                if len(bounds) != 2 or any(type(n) is not int for n in bounds):
                    raise ValueError("$for range requires two integer inclusive bounds")
                if bounds[1] - bounds[0] > 1000:
                    raise ValueError("Template loop exceeds 1000 entries")
                items = range(bounds[0], bounds[1] + 1)
            else:
                items = expand(loop["items"])
                if not isinstance(items, list) or len(items) > 1000:
                    raise ValueError(
                        "$for items must be a list of at most 1000 entries"
                    )
            result = []
            for item in items:
                body = expand(value["body"], {**env, name: item})
                if not isinstance(body, list):
                    raise ValueError("$for body must produce a list")
                result.extend(body)
            return result
        result = {}
        for key, child in value.items():
            rendered_key = expand(key)
            if rendered_key in result:
                raise ValueError(f"Duplicate expanded key: {rendered_key}")
            result[rendered_key] = expand(child)
        return result


def route_ai_players(experiment, *, count, model, service, parameters=None):
    """Generic performer override: last N human participants in each group."""
    from .execution import ExecutionPlan, ExecutorSpec
    from .definition import ParticipantSelector

    experiment = WorkflowExperiment.from_dict(experiment.to_dict())

    if type(count) is not int or count < 0:
        raise ValueError("AI count must be a nonnegative integer")
    if count and (not model or not service):
        raise ValueError("AI players require explicit model and service")
    groups = {}
    for agent in experiment.agents:
        spec = experiment.execution_plan.resolve(agent.traits)
        if spec.kind == "human":
            groups.setdefault(agent.traits.get("group", "default"), []).append(
                agent.name
            )
    if any(count > len(names) for names in groups.values()):
        raise ValueError("AI count exceeds human participants in a group")
    chosen = {
        name for names in groups.values() for name in (names[-count:] if count else [])
    }
    plan = ExecutionPlan()
    for agent in experiment.agents:
        spec = experiment.execution_plan.resolve(agent.traits)
        if agent.name in chosen:
            spec = ExecutorSpec(
                "llm",
                {"model": model, "service": service, "parameters": parameters or {}},
            )
        agent.traits = {**agent.traits, "_template_participant": agent.name}
        plan = plan.bind(
            ParticipantSelector({"_template_participant": agent.name}), spec
        )
    return WorkflowExperiment(
        experiment.workflow,
        experiment.states,
        experiment.agents,
        plan,
        metadata=experiment.metadata,
    )


def history_projection(entries):
    """Stable recalled decisions, omitting runtime IDs and rendered prose."""
    return [
        {key: entry[key] for key in ("source_step", "question_name", "answer")}
        for entry in entries
    ]


def history_equal(actual, expected):
    """JSON structural equality, allowing numeric coercion but not bool/int aliasing."""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    if isinstance(actual, dict) and isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            history_equal(actual[key], expected[key]) for key in actual
        )
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(
            history_equal(a, b) for a, b in zip(actual, expected)
        )
    return actual == expected


def rehearse_template(template, case_name, output_dir, parameters=None):
    """Execute supplied decisions through live validation, without model calls."""
    experiment, case = template.rehearsal(case_name, parameters)
    if any("advance_seconds" in row for row in case["responses"]) or any(
        "deadline" in step.metadata or "not_before" in step.metadata
        for step in experiment.workflow.steps
    ):
        from .rehearsal_clock import simulated_clock

        with simulated_clock() as clock:
            return _rehearse_experiment(
                template, case_name, output_dir, experiment, case, clock
            )
    return _rehearse_experiment(template, case_name, output_dir, experiment, case)


def _rehearse_experiment(template, case_name, output_dir, experiment, case, clock=None):
    from .live import LiveWorkflow
    from .store import SQLiteWorkflowStore

    responses = {}
    waits = []
    for row in case["responses"]:
        if "advance_seconds" in row:
            if set(row) != {"advance_seconds"}:
                raise ValueError("A clock advance cannot also submit a response")
            # Validate before starting the run, including malicious serialized input.
            from .rehearsal_clock import RehearsalClock

            RehearsalClock().advance(row["advance_seconds"])
            waits.append((set(responses), row["advance_seconds"]))
            continue
        key = (row["step"], row["participant"])
        if key in responses:
            raise ValueError(f"Duplicate rehearsal response: {key}")
        responses[key] = row["answers"]
    used = set()
    response_order = {key: index for index, key in enumerate(responses)}
    rejected = []
    event_checks = 0
    time_advances = 0
    run = LiveWorkflow(experiment, output_dir)
    try:
        while run.store.instance_status(run.instance_id) == "running":
            if waits and waits[0][0] <= used:
                _, seconds = waits.pop(0)
                clock.advance(seconds)
                time_advances += 1
                # A participant refresh uses the normal deadline and release machinery.
                run.snapshot(next(iter(run.agents)))
                continue
            ready = [
                i
                for i in run.store.items(run.instance_id)
                if i["status"] in {"ready", "in_progress"}
            ]
            if waits:
                ready = [
                    i
                    for i in ready
                    if (i["step_name"], i["participant_id"]) in waits[0][0]
                ]
            if not ready:
                raise ValueError(
                    "Rehearsal stalled before completion; timed cases require explicit case-advance actions at the intended points"
                )
            ready.sort(
                key=lambda item: response_order.get(
                    (item["step_name"], item["participant_id"]), len(response_order)
                )
            )
            # One action can release its actor's next action ahead of other
            # already-ready participants. Recompute readiness after each reply
            # to preserve the declared arrival sequence across those releases.
            # LiveWorkflow still freezes the complete ready batch of forms.
            # Unlisted peers may be superseded by a listed affirmative
            # response. Try declared arrivals first; an unlisted item that
            # remains actionable still raises the missing-response error.
            for item in ready[:1]:
                key = (item["step_name"], item["participant_id"])
                observation = run.coordinator.observe(item["id"])
                observation_id = observation["id"] if observation else None
                for invalid in case.get("reject", []):
                    if (invalid["step"], invalid["participant"]) != key:
                        continue
                    try:
                        run.submit(
                            item["participant_id"],
                            item["id"],
                            invalid["answers"],
                            observation_id=observation_id,
                        )
                    except ValueError as exc:
                        if invalid.get("message", "") not in str(exc):
                            raise ValueError(
                                f"Unexpected rejection for {key}: {exc}"
                            ) from exc
                        if run.store.submission_intent(item["id"]) is not None:
                            raise ValueError(
                                "Rejected response left a submission intent"
                            )
                        rejected.append(invalid)
                    else:
                        raise ValueError(
                            f"Invalid rehearsal response was accepted: {key}"
                        )
                executor = experiment.execution_plan.resolve(
                    run.agents[item["participant_id"]].traits
                )
                if executor.kind == "scripted":
                    answers = executor.options["answers"]
                else:
                    if key not in responses:
                        raise ValueError(f"Missing rehearsal response: {key}")
                    answers = responses[key]
                    used.add(key)
                run.submit(
                    item["participant_id"],
                    item["id"],
                    answers,
                    observation_id=observation_id,
                )
        if run.store.instance_status(run.instance_id) != "completed":
            raise ValueError("Rehearsal did not complete")
        if waits:
            raise ValueError("Unused rehearsal clock advances after completion")
        if set(responses) != used:
            raise ValueError(
                f"Unused rehearsal responses: {sorted(set(responses) - used)}"
            )
        if len(rejected) != len(case.get("reject", [])):
            raise ValueError("Some invalid-response checks were never exercised")
        for check in case.get("expected_events", []):
            key = (check["step"], check["participant"])
            matches = [
                i
                for i in run.store.items(run.instance_id, step_name=check["step"])
                if i["participant_id"] == check["participant"]
                and i["status"] == "completed"
            ]
            if len(matches) != 1:
                raise ValueError(f"State-event target did not complete: {key}")
            item = matches[0]
            writes = experiment.workflow.step(item["step_name"]).writes
            write = writes[check["write_index"]]
            events = [
                event
                for event in run.backends[write.state_id].history()
                if event["kind"] == "write"
                and event["execution_id"] == item["id"]
                and event["step_id"] == write.step_id
            ]
            actual = [(event["status"], event["reason_code"]) for event in events]
            expected = [(check["status"], check["reason_code"])]
            if actual != expected:
                raise ValueError(
                    f"Incorrect state event {key[0]}/{key[1]} "
                    f"write {check['write_index']} ({write.target}.{write.command}): "
                    f"expected {expected!r}, got {actual!r}"
                )
            event_checks += 1
        if event_checks != len(case.get("expected_events", [])):
            raise ValueError("Some state-event checks were never exercised")
        for check in case["checks"]:
            recorded = SQLiteWorkflowStore.read_recorded_item(
                Path(output_dir) / "workflow.sqlite",
                run.instance_id,
                check["step"],
                check["participant"],
            )
            if recorded is None or recorded["status"] != check.get(
                "status", "completed"
            ):
                raise ValueError(f"Rehearsal status check failed: {check}")
            if "answers" in check and not history_equal(
                recorded.get("answers"), check["answers"]
            ):
                raise ValueError(f"Rehearsal answer check failed: {check}")
            if "response_source" in check:
                source = (
                    "timeout"
                    if recorded.get("response_source") == "timeout"
                    else "submitted"
                )
                if (
                    recorded.get("answers") is None
                    or source != check["response_source"]
                ):
                    raise ValueError(f"Rehearsal response-source check failed: {check}")
            text = "\n".join(
                q["question_text"]
                for q in (recorded["survey"] or {}).get("questions", [])
            )
            observed_text = (recorded.get("observation") or {}).get("text", "")
            if any(
                s not in observed_text for s in check.get("observation_contains", [])
            ) or any(s in observed_text for s in check.get("observation_excludes", [])):
                raise ValueError(f"Rehearsal observation check failed: {check}")
            for expected in check.get("contains", []):
                if expected not in text:
                    raise ValueError(
                        f'Missing expected text {expected!r} for {check["participant"]}'
                    )
            for forbidden in check.get("excludes", []):
                if forbidden in text:
                    raise ValueError(
                        f'Unexpected information {forbidden!r} for {check["participant"]}'
                    )
            for question_name, bounds in check.get("bounds", {}).items():
                question = next(
                    (
                        q
                        for q in recorded["survey"]["questions"]
                        if q["question_name"] == question_name
                    ),
                    None,
                )
                if question is None or any(
                    question.get(key) != expected for key, expected in bounds.items()
                ):
                    raise ValueError(
                        f'Incorrect displayed bounds for {check["step"]}.{question_name}'
                    )
        for check in case.get("expected_views", []):
            recorded = SQLiteWorkflowStore.read_recorded_item(
                Path(output_dir) / "workflow.sqlite",
                run.instance_id,
                check["step"],
                check["participant"],
                include_observation_state=check.get("at") == "submission",
            )
            at = check.get("at", "opening")
            if at not in {"opening", "submission"}:
                raise ValueError(f"Unknown view checkpoint: {at}")
            source = recorded or {}
            if at == "submission":
                source = source.get("observation") or {}
            views = source.get("shared_state") or {}
            if (
                check["machine"] not in views
                or views[check["machine"]] != check["equals"]
            ):
                raise ValueError(
                    f"Incorrect {at} view {check['step']}/{check['participant']}."
                    f"{check['machine']}: expected {check['equals']!r}, "
                    f"got {views.get(check['machine'])!r}"
                )
        for check in case.get("expected_history", []):
            recorded = SQLiteWorkflowStore.read_recorded_item(
                Path(output_dir) / "workflow.sqlite",
                run.instance_id,
                check["step"],
                check["participant"],
            )
            if recorded is None or recorded["status"] != "completed":
                raise ValueError(
                    f"History target did not complete: {check['step']}/{check['participant']}"
                )
            actual = history_projection(recorded.get("participant_history") or [])
            if not history_equal(actual, check["entries"]):
                raise ValueError(
                    f"Incorrect opened history {check['step']}/{check['participant']}: "
                    f"expected {check['entries']!r}, got {actual!r}"
                )
        actual_derived = run.coordinator._evaluate_derived(run.instance_id)
        for name, fields in case.get("expected_derived", {}).items():
            for field, expected in fields.items():
                if actual_derived.get(name, {}).get(field) != expected:
                    raise ValueError(
                        f"Incorrect outcome {name}.{field}: expected {expected!r}, got {actual_derived.get(name, {}).get(field)!r}"
                    )
        for check in case.get("expected_state", []):
            actual = run.backends[check["state_id"]].snapshot(check["scope"]).state
            for machine, fields in check["machines"].items():
                for field, expected in fields.items():
                    if actual[machine][field] != expected:
                        raise ValueError(
                            f"Incorrect shared state {check['scope']}.{machine}.{field}: "
                            f"expected {expected!r}, got {actual[machine][field]!r}"
                        )
        receipt = {
            "status": "ok",
            "template": template.definition["name"],
            "case": case_name,
            "experiment_fingerprint": definition_fingerprint(experiment.to_dict()),
            "completed_items": sum(
                i["status"] == "completed" for i in run.store.items(run.instance_id)
            ),
            "checks": len(case["checks"]),
            "rejected_responses": len(rejected),
            "state_checks": len(case.get("expected_state", [])),
            "view_checks": len(case.get("expected_views", [])),
            "event_checks": event_checks,
            "history_checks": len(case.get("expected_history", [])),
            "model_calls": 0,
            **(
                {
                    "clock": "simulated",
                    "time_advances": time_advances,
                    "elapsed_seconds": clock.elapsed,
                }
                if clock is not None
                else {}
            ),
        }
        (Path(output_dir) / "rehearsal.json").write_text(
            json.dumps(receipt, indent=2) + "\n"
        )
        return receipt
    finally:
        run.close()
