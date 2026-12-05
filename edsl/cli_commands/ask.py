"""Administer a saved Survey to the current user through a host-neutral mailbox.

No model calls, terminal prompts, or Macaw dependencies. The host advertises a
private EP_USER_INPUT_DIR; pending.json is the versioned request, containing the
actual EDSL Survey snapshot rather than a second questionnaire schema.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import uuid

import click

from edsl.cli_shared import error, output, load_any_object, package_content_warning, EXIT_USAGE, EXIT_VALIDATION

PROTOCOL = "edsl.user-input.v1"
SUPPORTED = {"free_text", "multiple_choice", "checkbox"}


def write_json(path, data, *, exclusive=False):
    with Path(path).open("x" if exclusive else "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    Path(path).chmod(0o600)


def check_survey(survey):
    from edsl import Survey
    if not isinstance(survey, Survey) or not survey.questions:
        raise ValueError("Ask requires a nonempty Survey")
    data = survey.to_dict()
    # Compare with the ordinary sequential survey to reject all custom routing.
    baseline = Survey(survey.questions).to_dict()
    # Incremental survey edits can leave num_questions as the original count;
    # compare the actual rules, not that cached count.
    if data.get("rule_collection", {}).get("rules") != baseline.get("rule_collection", {}).get("rules"):
        raise ValueError("User cards do not yet support custom routing")
    for key in ("memory_plan", "question_groups", "instructions", "item_order"):
        if data.get(key) != baseline.get(key):
            raise ValueError(f"User cards do not yet support custom {key}")
    for key in ("questions_to_randomize", "questions_to_randomize_options", "question_models", "options_to_pin"):
        if data.get(key):
            raise ValueError(f"User cards do not yet support {key}")
    names = set()
    for q in survey.questions:
        if q.question_type not in SUPPORTED:
            raise ValueError(f"Unsupported user-card question type: {q.question_type}")
        if q.question_name in names:
            raise ValueError("Question names must be unique")
        names.add(q.question_name)
        raw = json.dumps(q.to_dict())
        if any(marker in raw for marker in ("{{", "{%")):
            raise ValueError("User cards do not yet support templated content")
        if q.question_type != "free_text":
            options = q.question_options
            if not isinstance(options, list) or not options or any(not isinstance(x, str) or not x for x in options):
                raise ValueError("User cards require nonempty string options")
            if len(set(options)) != len(options):
                raise ValueError("User cards require unique options")
        if getattr(q, "permissive", False):
            raise ValueError("User cards do not support permissive validation")
    return data


def read_pending(directory):
    path = Path(directory) / "pending.json"
    if not path.exists():
        return None
    request = json.loads(path.read_text())
    if request.get("protocol") != PROTOCOL:
        raise ValueError("Unsupported user-input protocol")
    return request


def complete_request(directory, response):
    """Validate a host response and save a durable receipt; safe to retry exactly.

    Answer entries are {status: answered, value: ...} or {status: skipped}.
    Cancellation is request-wide and never masquerades as an empty answer.
    """
    from edsl import Survey
    directory = Path(directory)
    request = read_pending(directory)
    if request is None or response.get("request_id") != request["request_id"]:
        raise ValueError("No matching pending survey request")
    status = response.get("status", "answered")
    if status not in {"answered", "cancelled"}:
        raise ValueError("Invalid survey response status")
    survey = Survey.from_dict(request["survey"])
    check_survey(survey)
    entries = response.get("answers", {})
    if not isinstance(entries, dict):
        raise ValueError("Answers must be keyed by question name")
    answers, skipped = {}, []
    if status == "answered":
        if set(entries) != set(survey.question_names):
            raise ValueError("Supply an answered or skipped entry for every question")
        for q in survey.questions:
            entry = entries[q.question_name]
            if not isinstance(entry, dict):
                raise ValueError("Invalid answer entry")
            if entry.get("status") == "skipped":
                skipped.append(q.question_name)
                continue
            if entry.get("status") != "answered":
                raise ValueError("Invalid answer state")
            value = entry.get("value")
            validated_value = value
            if q.question_type == "free_text":
                if not isinstance(value, str):
                    raise ValueError("Free-text answers must be strings")
            else:
                values = value if q.question_type == "checkbox" else [value]
                if not isinstance(values, list) or any(not isinstance(x, str) or x not in q.question_options for x in values):
                    raise ValueError("Answer is not among the survey's options")
                if len(set(values)) != len(values):
                    raise ValueError("Duplicate checkbox selections")
                if getattr(q, "use_code", False):
                    codes = [q.question_options.index(x) for x in values]
                    validated_value = codes if q.question_type == "checkbox" else codes[0]
            try:
                q._validate_answer({"answer": validated_value})
            except Exception:
                raise ValueError(f"Answer violates the constraints for {q.question_name}") from None
            answers[q.question_name] = value
    elif entries:
        raise ValueError("A cancelled request cannot contain answers")
    receipt = {"protocol": PROTOCOL, "request_id": request["request_id"],
               "status": status, "survey": request["survey"],
               "survey_sha256": request["survey_sha256"], "answers": answers, "skipped": skipped}
    path = Path(request["output"])
    root = Path(request["workspace_root"]).resolve()
    if not path.resolve().is_relative_to(root) or path.suffix != ".json":
        raise ValueError("Response output must remain a JSON file inside the workspace")
    if path.exists():
        if json.loads(path.read_text()) != receipt:
            raise ValueError("Response output already exists with different contents")
    else:
        write_json(path, receipt, exclusive=True)
    # Archive before clearing the mailbox, preserving the frozen survey and reply.
    write_json(directory / (request["request_id"] + ".completed.json"), receipt)
    (directory / "pending.json").unlink()
    return {"path": str(path), "request_id": request["request_id"],
            "status": status, "answers": answers, "skipped": skipped}


def register(app):
    @app.command("ask")
    @click.argument("survey_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
    @click.option("--output", "output_path", required=True, type=click.Path(path_type=Path))
    def ask(survey_path, output_path):
        """Ask the current user a saved Survey through a connected host's cards."""
        directory = os.getenv("EP_USER_INPUT_DIR")
        if not directory:
            error("USER_INPUT_UNAVAILABLE", "No user-input host is connected.",
                  suggestion="Run this command in a host that supports edsl.user-input.v1.", exit_code=EXIT_USAGE)
        try:
            if survey_path.suffix != ".ep":
                raise ValueError("Use a saved .ep Survey package")
            survey = load_any_object(str(survey_path), preview=True)
            if package_content_warning(survey, survey_path):
                raise ValueError("Survey archive differs from its committed revision; save with ep surveys and validate it first")
            data = check_survey(survey)
            root = Path(os.getenv("EP_WORKSPACE_ROOT", str(Path.cwd()))).resolve()
            target = output_path.resolve()
            if not target.is_relative_to(root) or target.suffix != ".json":
                raise ValueError("--output must be a .json file inside the workspace")
            if target.exists() or not target.parent.is_dir():
                raise ValueError("Choose a new output file in an existing directory")
            directory = Path(directory)
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            request = {"protocol": PROTOCOL, "request_id": str(uuid.uuid4()),
                       "survey": data, "survey_sha256": hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest(),
                       "survey_path": str(survey_path.resolve()), "output": str(target), "workspace_root": str(root)}
            write_json(directory / "pending.json", request, exclusive=True)
        except FileExistsError:
            error("USER_INPUT_PENDING", "A survey is already awaiting a response.", exit_code=EXIT_USAGE)
        except ValueError as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output({"state": "awaiting_user", "request_id": request["request_id"],
                "survey_sha256": request["survey_sha256"], "output": str(target),
                "instruction": "The host will show this survey and resume the conversation after the user responds. Stop dependent work until then."})
