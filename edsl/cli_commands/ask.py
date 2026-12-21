"""Administer a saved Survey to the current user through a host-neutral mailbox.

No model calls, terminal prompts, or Macaw dependencies. The host advertises a
private EP_USER_INPUT_DIR; pending.json is the versioned request, containing the
actual EDSL Survey snapshot rather than a second questionnaire schema.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
import uuid

import click
from filelock import FileLock, Timeout

from edsl.cli_shared import error, output, load_any_object, package_content_warning, EXIT_USAGE, EXIT_VALIDATION, EXIT_ERROR, EXIT_NOT_FOUND

PROTOCOL = "edsl.user-input.v1"
SUPPORTED = {"free_text", "multiple_choice", "checkbox"}


def write_json(path, data, *, exclusive=False):
    """Publish complete JSON atomically, private from the first byte written."""
    path = Path(path)
    # A same-directory temporary file makes publication atomic on this filesystem.
    # mkstemp creates it with mode 0600 regardless of a permissive umask.
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        if exclusive:
            # Linking a complete inode fails atomically if the destination exists;
            # unlike replace(), it cannot overwrite another publisher's request.
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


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
    for key in ("questions_to_randomize", "questions_to_randomize_options", "question_models", "options_to_pin",
                "question_sampling", "question_order", "state_steps"):
        if data.get(key):
            raise ValueError(f"User cards do not yet support {key}")
    names = set()
    for q in survey.questions:
        if q.question_type not in SUPPORTED:
            raise ValueError(f"Unsupported user-card question type: {q.question_type}")
        if q.question_name in names:
            raise ValueError("Question names must be unique")
        names.add(q.question_name)
        if getattr(q, "probabilistic_response", None) is not None:
            raise ValueError("User cards do not support probabilistic_response")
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
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    request = json.loads(raw)
    if not isinstance(request, dict) or request.get("protocol") != PROTOCOL:
        raise ValueError("Unsupported user-input protocol")
    return request


def _response_receipt(request, response):
    from edsl import Survey

    status = response.get("status", "answered")
    if status not in ("answered", "cancelled"):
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
                enumeration = getattr(q, "enumeration", None)
                codes = enumeration.codes_for(len(q.question_options)) if enumeration is not None else None
                if codes is None and getattr(q, "use_code", False):
                    codes = list(range(len(q.question_options)))
                if codes is not None:
                    selected_codes = [codes[q.question_options.index(x)] for x in values]
                    validated_value = selected_codes if q.question_type == "checkbox" else selected_codes[0]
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
    return receipt


def _save_receipt(request, receipt):
    path = Path(request["output"])
    root = Path(request["workspace_root"]).resolve()
    if not path.resolve().is_relative_to(root) or path.suffix != ".json":
        raise ValueError("Response output must remain a JSON file inside the workspace")
    if path.exists():
        if json.loads(path.read_text(encoding="utf-8")) != receipt:
            raise ValueError("Response output already exists with different contents")
    else:
        write_json(path, receipt, exclusive=True)
    return {"path": str(path), "request_id": request["request_id"],
            "status": receipt["status"], "answers": receipt["answers"], "skipped": receipt["skipped"]}


def complete_request(directory, response):
    """Validate and save a response; identical retries return the saved result.

    Answer entries are {status: answered, value: ...} or {status: skipped}.
    Cancellation is request-wide and never masquerades as an empty answer.
    Completed requests retain the frozen request and receipt for recovery after
    a lost acknowledgement. Conflicting retries cannot alter saved answers.
    """
    if not isinstance(response, dict):
        raise ValueError("Response must be an object")
    request_id = response.get("request_id")
    try:
        if not isinstance(request_id, str) or str(uuid.UUID(request_id)) != request_id:
            raise ValueError()
    except (ValueError, AttributeError):
        raise ValueError("Invalid survey request ID") from None
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError("No matching pending survey request")
    # Serialize publishers and completions, including retries racing a new request.
    with FileLock(str(directory / ".mailbox.lock"), timeout=30):
        archived = directory / (request_id + ".completed.json")
        pending = read_pending(directory)
        if archived.exists():
            completed = json.loads(archived.read_text(encoding="utf-8"))
            request = completed["request"]
            receipt = _response_receipt(request, response)
            if receipt != completed["receipt"]:
                raise ValueError("Response conflicts with the completed survey request")
        else:
            if pending is None or pending["request_id"] != request_id:
                raise ValueError("No matching pending survey request")
            request = pending
            receipt = _response_receipt(request, response)
        result = _save_receipt(request, receipt)
        if not archived.exists():
            write_json(archived, {"request": request, "receipt": receipt}, exclusive=True)
        # A retry of an older completed request must not clear a newer pending one.
        if pending is not None and pending["request_id"] == request_id:
            (directory / "pending.json").unlink()
        return result


@contextmanager
def _cli_mailbox_errors():
    """Keep host-facing commands on the ordinary CLI JSON error contract."""
    try:
        yield
    except json.JSONDecodeError as exc:
        error("INVALID_JSON", str(exc), exit_code=EXIT_USAGE)
    except ValueError as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
    except Timeout:
        error("USER_INPUT_BUSY", "Another operation is using the user-input mailbox.",
              suggestion="Retry after the other operation finishes.", exit_code=EXIT_ERROR)
    except OSError as exc:
        error("USER_INPUT_IO_ERROR", str(exc),
              suggestion="Check that the mailbox and response paths are available and accessible.",
              exit_code=EXIT_ERROR)


def _host_directory(directory):
    if not directory:
        error("USER_INPUT_UNAVAILABLE", "No user-input mailbox is configured.",
              suggestion="Set EP_USER_INPUT_DIR or pass --directory for this host session.",
              exit_code=EXIT_USAGE)
    return Path(directory)


def register(app):
    @app.group("user-input", invoke_without_command=True)
    @click.pass_context
    def user_input(ctx):
        """Read and complete ep ask requests from a user-input host."""
        if ctx.invoked_subcommand is None:
            output({"commands": ["pending", "respond"],
                    "help": "Use 'ep user-input <command> --help' for details."})

    @user_input.command("pending")
    @click.option("--directory", envvar="EP_USER_INPUT_DIR", type=click.Path(path_type=Path),
                  help="Private session mailbox; defaults to EP_USER_INPUT_DIR.")
    def pending(directory):
        """Return the frozen Survey request, or state idle when none is pending."""
        directory = _host_directory(directory)
        with _cli_mailbox_errors():
            request = read_pending(directory)
        output({"state": "awaiting_user" if request is not None else "idle", "request": request})

    @user_input.command("respond")
    @click.option("--directory", envvar="EP_USER_INPUT_DIR", type=click.Path(path_type=Path),
                  help="Private session mailbox; defaults to EP_USER_INPUT_DIR.")
    @click.option("--file", "response_file", type=str,
                  help="Response JSON file, or '-' to read explicitly from stdin.")
    @click.option("--json", "response_json", type=str, help="Inline response JSON object.")
    def respond(directory, response_file, response_json):
        """Validate actual user answers and save the receipt; identical retries are safe."""
        if (response_file is None) == (response_json is None):
            error("USAGE_ERROR", "Supply exactly one of --file or --json.", exit_code=EXIT_USAGE)
        directory = _host_directory(directory)
        with _cli_mailbox_errors():
            if response_file == "-":
                raw = click.get_text_stream("stdin").read()
            elif response_file is not None:
                try:
                    raw = Path(response_file).read_text(encoding="utf-8")
                except FileNotFoundError:
                    error("FILE_NOT_FOUND", f"Response file not found: {response_file}",
                          suggestion="Check the response file path.", exit_code=EXIT_NOT_FOUND)
            else:
                raw = response_json
            receipt = complete_request(directory, json.loads(raw))
        output(receipt)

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
            with FileLock(str(directory / ".mailbox.lock"), timeout=30):
                try:
                    write_json(directory / "pending.json", request, exclusive=True)
                except FileExistsError:
                    error("USER_INPUT_PENDING", "A survey is already awaiting a response.", exit_code=EXIT_USAGE)
        except ValueError as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        except Timeout:
            error("USER_INPUT_BUSY", "Another operation is using the user-input mailbox.",
                  suggestion="Retry after the other operation finishes.", exit_code=EXIT_ERROR)
        except OSError as exc:
            error("USER_INPUT_IO_ERROR", str(exc),
                  suggestion="Check that the mailbox and output directories are available and writable.",
                  exit_code=EXIT_ERROR)
        output({"state": "awaiting_user", "request_id": request["request_id"],
                "survey_sha256": request["survey_sha256"], "output": str(target),
                "instruction": "The host will show this survey and resume the conversation after the user responds. Stop dependent work until then."})
