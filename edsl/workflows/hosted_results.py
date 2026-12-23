"""Project compatible hosted work items into Results without running interviews."""

import json
from collections import Counter, defaultdict
from copy import deepcopy
from fnmatch import fnmatchcase
from pathlib import Path

from .hosted_export import validate_run_record


def read_run_export(path):
    path = Path(path)
    if path.suffix == ".ep":
        from zipfile import BadZipFile

        from edsl import FileTree
        from edsl.base import BaseException as EDSLException

        try:
            tree = FileTree.git.load(path, sync_coop=False)
        except (EDSLException, BadZipFile) as exc:
            raise ValueError(
                "Expected a readable FileTree package containing run.json"
            ) from exc
        if "run.json" not in tree:
            raise ValueError("The FileTree does not contain a hosted run.json")
        record = json.loads(tree["run.json"])
    else:
        record = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(record, dict):
        raise TypeError("Expected a hosted run export JSON object")
    return record


def _signature(survey):
    return [(q.question_name, q.question_type) for q in survey.questions]


def run_results(record, patterns):
    """One row per selected assignment, retaining unanswered items and defaults.

    The Results survey is the first selected step's authored survey. Each row's
    attributes come from its frozen form, or explicitly have unknown wording and
    options when no form was frozen. No display or provider-call count is inferred
    from an answer. Full work-item and execution records remain in row metadata.
    """
    from edsl import Agent, Model, Results, Scenario, Survey
    from edsl._data_contracts import definition_fingerprint
    from edsl.prompts import Prompt
    from edsl.results import Result
    from edsl.workflows.live import validate_answers

    experiment = validate_run_record(record, record["id"])
    if not patterns:
        raise ValueError("Select at least one step name or pattern")
    known = {s.name for s in experiment.workflow.steps}
    selected = set()
    for pattern in patterns:
        matching = (
            {pattern}
            if pattern in known
            else {name for name in known if fnmatchcase(name, pattern)}
        )
        if not matching:
            raise ValueError(f"No step matches {pattern!r}")
        selected.update(matching)
    steps = {s.name: s for s in experiment.workflow.steps if s.name in selected}
    base = next(iter(steps.values())).survey
    signature = _signature(base)
    if any(_signature(step.survey) != signature for step in steps.values()):
        raise ValueError(
            "Selected steps must share question names, order and types; "
            "use separate Results packages for different forms"
        )
    names = set(base.question_names)
    agents = {a.name: a for a in experiment.agents}
    expected = {
        (step.name, agent.name)
        for step in steps.values()
        for agent in experiment.agents
        if step.assignee.matches(agent.traits)
    }
    items = [item for item in record["items"] if item["step_name"] in steps]
    actual = [(item["step_name"], item["participant_id"]) for item in items]
    if len(actual) != len(set(actual)) or set(actual) != expected:
        raise ValueError("Export has missing, extra or duplicate selected assignments")
    item_ids = [item["id"] for item in record["items"]]
    if len(item_ids) != len(set(item_ids)):
        raise ValueError("Export has duplicate work-item identifiers")
    executions = defaultdict(list)
    execution_ids = set()
    for execution in record["executions"]:
        if (
            execution["id"] in execution_ids
            or execution["run_id"] != record["id"]
            or execution["work_item_id"] not in item_ids
        ):
            raise ValueError("Export has duplicate, foreign or unassigned executions")
        execution_ids.add(execution["id"])
        executions[execution["work_item_id"]].append(execution)

    rows, sources = [], Counter()
    for item in items:
        agent = agents[item["participant_id"]]
        planned = experiment.execution_plan.resolve(agent.traits).to_dict()
        executor = item["executor"] or planned
        if item["instance_id"] != record["id"] or executor != planned:
            raise ValueError(
                "Work item differs from the saved run or executor assignment"
            )
        kind = executor["kind"]
        if kind not in {"human", "llm", "scripted"}:
            raise ValueError(f"Unsupported hosted executor {kind!r}")
        answers = item["answers"]
        if (answers is not None) != (item["status"] == "completed"):
            raise ValueError("Accepted answers must belong to a completed work item")
        if answers is not None and (
            not isinstance(answers, dict) or set(answers) - names
        ):
            raise ValueError("Accepted answers do not match the selected survey")
        timeout = item.get("expiry_action") == "answer"
        if timeout != (item.get("response_source") == "timeout") or (
            timeout and answers is None
        ):
            raise ValueError("Export has inconsistent timeout attribution")
        source = "unanswered" if answers is None else "timeout" if timeout else kind
        sources[source] += 1

        related = executions[item["id"]]
        if kind == "scripted" and (set(executor["options"]) != {"answers"} or related):
            raise ValueError(
                "Scripted seats require literal answers and no model executions"
            )
        accepted = [
            e for e in related if (e.get("receipt") or {}).get("accepted") is True
        ]
        if len(accepted) != (1 if source == "llm" else 0):
            raise ValueError(
                "Accepted execution receipts do not match the work-item source"
            )
        execution = accepted[0] if accepted else None
        rendered = item["rendered"]
        frozen = (
            execution["request"]["survey"]
            if execution
            else (rendered or {}).get("survey")
        )
        survey = (
            Survey.from_dict(frozen)
            if frozen is not None
            else steps[item["step_name"]].survey
        )
        if _signature(survey) != signature:
            raise ValueError(
                "Frozen question names/types differ from the selected step"
            )
        if source == "scripted" and (
            frozen is None
            or validate_answers(survey, executor["options"]["answers"]) != answers
        ):
            raise ValueError(
                "Scripted answers differ from their frozen literal assignment"
            )
        attributes = survey.question_to_attributes()
        if frozen is None:
            for attribute in attributes.values():
                for key in attribute:
                    if key != "question_type":
                        attribute[key] = None

        prompt, raw = {}, {}
        if execution:
            response = execution["response"]
            request = execution["request"]
            if (
                request["definition_hash"] != record["definition_hash"]
                or Agent.from_dict(request["agent"]).to_dict() != agent.to_dict()
                or request["executor"] != executor
                or execution["receipt"]["id"] != execution["id"]
                or execution["response_hash"] != definition_fingerprint(response)
            ):
                raise ValueError(
                    "Accepted execution differs from its recorded assignment or response"
                )
            if (
                response["outcome"] != "succeeded"
                or validate_answers(survey, response["answers"]) != answers
            ):
                raise ValueError(
                    "Accepted execution answers differ from stored answers"
                )
            seen = set()
            evidence = response.get("evidence") or {}
            for call in evidence.get("calls", []):
                name = call["question"]
                if name not in names or name in seen:
                    raise ValueError(
                        "Execution evidence has unknown or duplicate questions"
                    )
                seen.add(name)
                prompt[f"{name}_system_prompt"] = Prompt(call["system_prompt"])
                prompt[f"{name}_user_prompt"] = Prompt(call["user_prompt"])
                raw[f"{name}_raw_model_response"] = call["response"]
        for name in base.question_names:
            raw[f"{name}_response_metadata"] = {
                "task_status": item["status"],
                **(
                    {"failure": "hosted_work_item_failed"}
                    if item["status"] == "failed"
                    else {}
                ),
                **({"provider_calls_attempted": 0} if kind != "llm" else {}),
            }
            # A frozen form is not proof that a person viewed it. Exposure stays
            # unknown; the original observations are retained below for analysis.
            raw[f"{name}_question_presented"] = None

        options = executor["options"]
        model = (
            Model("test")
            if kind != "llm"
            else Model(
                options["model"],
                service_name=options["service"],
                **options.get("parameters", {}),
            )
        )
        rows.append(
            Result(
                agent=Agent.from_dict(agent.to_dict()),
                scenario=Scenario(
                    {
                        "hosted_run_id": record["id"],
                        "hosted_run_status": record["status"],
                        "hosted_work_item_id": item["id"],
                        "hosted_step": item["step_name"],
                        "hosted_status": item["status"],
                        "hosted_executor_kind": kind,
                        "hosted_response_source": source,
                        "hosted_model_placeholder": kind != "llm",
                        "hosted_form_frozen": frozen is not None,
                        "hosted_execution_id": execution["id"] if execution else None,
                        "hosted_evidence_source": (
                            execution["response"].get("evidence") or {}
                        ).get("source")
                        if execution
                        else None,
                    }
                ),
                model=model,
                iteration=0,
                answer=deepcopy(answers) if answers is not None else {},
                survey=base,
                question_to_attributes=attributes,
                prompt=prompt,
                raw_model_response=raw,
                metadata={
                    "hosted_experiment": {
                        "version": 1,
                        "definition_hash": record["definition_hash"],
                        "edsl_revision": record.get("edsl_revision"),
                        "deployment_id": record.get("deployment_id"),
                        "model_basis": "human_import_placeholder"
                        if kind == "human"
                        else "scripted_executor_placeholder"
                        if kind == "scripted"
                        else "executor_configuration",
                        "work_item": deepcopy(item),
                        "executions": deepcopy(related),
                    }
                },
            )
        )
    results = Results(survey=base, data=rows, name=f"Hosted run {record['id']}")
    return results, {
        "id": record["id"],
        "run_status": record["status"],
        "selected_steps": list(steps),
        "row_count": len(rows),
        "status_counts": dict(Counter(item["status"] for item in items)),
        "response_sources": dict(sources),
        "model_calls": 0,
        "survey_basis": next(iter(steps)),
    }
