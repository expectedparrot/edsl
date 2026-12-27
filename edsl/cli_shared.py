"""Shared helpers for the EDSL CLI."""

from __future__ import annotations

import errno
import gzip
import json
import os
import secrets
import sys
import zipfile
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterator, Optional


EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_NOT_FOUND = 3
EXIT_AUTH = 4
EXIT_VALIDATION = 5
EXIT_REMOTE = 6


def read_text_or_value(value: str) -> str:
    """Read an existing regular file, or keep an inline CLI argument verbatim."""
    path = Path(value)
    try:
        is_file = path.is_file()
    except OSError as exc:
        if exc.errno == errno.ENAMETOOLONG:
            return value
        raise
    return path.read_text(encoding="utf-8") if is_file else value


def output(data: dict, warnings: Optional[list] = None) -> None:
    """Write a success envelope to stdout."""
    envelope = {"status": "ok", "data": data, "warnings": warnings or []}
    json.dump(envelope, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def error(
    code: str,
    message: str,
    suggestion: str = "",
    exit_code: int = EXIT_ERROR,
    details: Optional[list] = None,
) -> None:
    """Write an error envelope to stdout and exit.

    When called while handling an EDSL exception, ``message`` keeps what went
    wrong and drops the exception class's general help, which lists causes that
    may not apply.
    """
    summary = getattr(sys.exc_info()[1], "summary", None)
    if isinstance(summary, str) and summary:
        message = str(message).replace(str(sys.exc_info()[1]), summary)
    err = {"code": code, "message": message}
    if suggestion:
        err["suggestion"] = suggestion
    if details:
        err["details"] = details
    envelope = {"status": "error", "error": err}
    json.dump(envelope, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    raise SystemExit(exit_code)


def prepare_private_file(path) -> Path:
    """Create ``path`` empty, readable and writable by its owner only.

    For files holding sensitive data -- respondent links, logged event payloads.
    Call it before writing: a writer that then opens the file in the usual way
    truncates it without changing its permissions, so the data is never readable by
    other users, not even for a moment.

    Created with mode 0o600 from the start, and chmodded as well, because an
    existing file keeps its old mode when it is opened. On Windows only the
    read-only flag exists, so this changes nothing there.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.close(fd)
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return target


@contextmanager
def private_output(path) -> Iterator[Path]:
    """Write a sensitive file in full, or not at all.

    Yields the path of a private temporary file beside ``path`` for the caller to
    write to, however it writes. Once the block finishes, the temporary file replaces
    ``path``, keeping its owner-only permissions. If the block raises, the temporary
    file is deleted and ``path`` is left exactly as it was, so a failed write never
    erases a previous export or leaves a partial one that looks complete.

    A symlink is followed first, so the file it points to is replaced and the link
    keeps pointing at it -- what writing through the link would have done. Renaming
    onto the link itself would swap it for a plain file and leave its target stale.

    The temporary file takes the extension of ``path`` as requested, not of the file a
    link resolves to, since some writers choose the format from it and the requested
    name is the format the caller asked for.
    """
    requested = Path(path)
    target = requested.resolve()
    temp = prepare_private_file(
        target.with_name(f".{target.stem}.{secrets.token_hex(4)}.tmp{requested.suffix}")
    )
    try:
        yield temp
        os.replace(temp, target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def write_json_rows(path: Path, rows, *, lines: bool) -> None:
    """Write JSON records in iteration order, as an array or one object per line."""
    with path.open("w", newline="\n", encoding="utf-8") as stream:
        if not lines:
            stream.write("[")
        for index, row in enumerate(rows, 1):
            try:
                record = json.dumps(row, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError) as exc:
                format_name = "JSON Lines" if lines else "JSON"
                error(
                    "VALIDATION_ERROR",
                    f"Selected row {index} cannot be written as {format_name}: {exc}",
                    "Select JSON-compatible values, including finite numbers.",
                    exit_code=EXIT_VALIDATION,
                )
            if not lines and index > 1:
                stream.write(",")
            stream.write(record)
            if lines:
                stream.write("\n")
        if not lines:
            stream.write("]\n")


def json_values_match(expected, actual):
    if type(expected) in (float, int) and type(actual) in (float, int):
        return expected == actual
    if type(expected) is not type(actual):
        return False
    if isinstance(expected, list):
        return len(expected) == len(actual) and all(
            json_values_match(x, y) for x, y in zip(expected, actual)
        )
    if isinstance(expected, dict):
        return expected.keys() == actual.keys() and all(
            json_values_match(v, actual[k]) for k, v in expected.items()
        )
    return expected == actual


def load_json_object(value: str) -> dict:
    path = Path(value)
    try:
        is_file = path.is_file()
    except OSError:
        is_file = False
    raw = path.read_text(encoding="utf-8") if is_file else value
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        error("INVALID_JSON", f"Failed to parse JSON: {e}", exit_code=EXIT_USAGE)
    if not isinstance(data, dict):
        error("USAGE_ERROR", "JSON input must be an object.", exit_code=EXIT_USAGE)
    return data


def read_json_file(path: str) -> dict:
    """Read and parse a JSON file, or emit an error."""
    if path == "-":
        try:
            return json.loads(sys.stdin.read())
        except json.JSONDecodeError as e:
            error(
                "INVALID_JSON",
                f"Failed to parse JSON from stdin: {e}",
                suggestion="Pipe raw EDSL object JSON, not a status envelope.",
                exit_code=EXIT_USAGE,
            )
    p = Path(path)
    if not p.exists():
        error(
            "FILE_NOT_FOUND",
            f"File not found: {path}",
            suggestion="Check the file path.",
            exit_code=EXIT_NOT_FOUND,
        )
    try:
        return json.loads(p.read_text())
    except json.JSONDecodeError as e:
        error(
            "INVALID_JSON",
            f"Failed to parse JSON from {path}: {e}",
            suggestion="Ensure the file contains valid JSON.",
            exit_code=EXIT_USAGE,
        )


def read_package_manifest(path: Path) -> dict:
    if path.is_dir():
        manifest_path = path / "manifest.json"
        if not manifest_path.exists():
            error(
                "INVALID_PACKAGE",
                f"No manifest.json found in package: {path}",
                exit_code=EXIT_USAGE,
            )
        return json.loads(manifest_path.read_text(encoding="utf-8"))

    with zipfile.ZipFile(path) as archive:
        with archive.open("manifest.json") as manifest_file:
            return json.loads(manifest_file.read().decode("utf-8"))


def load_survey_docx(path):
    """Read the visible Word questionnaire fields for import and validation."""
    from edsl.surveys import Survey
    from edsl.surveys.survey_export import InvalidDocxResponseCode, UnrecognizedSurveyDocx

    if not Path(path).is_file():
        error("FILE_NOT_FOUND", f"Word document not found: {path}", exit_code=EXIT_NOT_FOUND)
    try:
        return Survey.from_docx(path)
    except InvalidDocxResponseCode as exc:
        error("VALIDATION_ERROR", str(exc),
              "Match the intended answer to its coding in the proof and correct the visible routing instruction.",
              exit_code=EXIT_VALIDATION, details=[exc.details])
    except UnrecognizedSurveyDocx as exc:
        error("VALIDATION_ERROR", str(exc),
              "Read the questionnaire wording and field notes, then use 'ep surveys create' and "
              "'ep surveys add-question' to build a Survey. The preview contains body paragraphs only.",
              exit_code=EXIT_VALIDATION, details=[exc.preview])
    except ImportError as exc:
        error("SURVEYS_DOCX_IMPORT_ERROR", str(exc), "Install the edsl[file-formats] extra.", EXIT_ERROR)
    except ValueError as exc:
        error("VALIDATION_ERROR", str(exc), "Check the question IDs, response codes and visible routing instructions in the Word proof.", EXIT_VALIDATION)
    except Exception as exc:
        error("SURVEYS_DOCX_IMPORT_ERROR", str(exc), "Check that the file is a readable .docx document.", EXIT_ERROR)


def read_serialized_object(path: Path) -> dict:
    if str(path) == "-":
        return read_json_file("-")
    if path.name.endswith(".json.gz"):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    return read_json_file(str(path))


def cli_object_type(value: str) -> str:
    """Resolve user-facing persona aliases to their stored object type."""
    return {
        "agent": "agent",
        "agentlist": "agent_list",
        "agent-list": "agent_list",
        "agent_list": "agent_list",
        "persona": "agent",
        "personalist": "agent_list",
        "persona-list": "agent_list",
        "persona_list": "agent_list",
    }.get(value.casefold(), value)


GIT_OBJECT_MODULES = {
    "Survey": "edsl.surveys",
    "AgentList": "edsl.agents",
    "Jobs": "edsl.jobs",
    "Evaluation": "edsl.evaluations",
    "Results": "edsl.results",
    "Collection": "edsl.collections",
    "FileTree": "edsl.file_trees",
    "ResearchAgentSession": "edsl.research_agent_sessions",
    "ScenarioList": "edsl.scenarios",
    "ModelList": "edsl.language_models",
    "SharedStateMap": "edsl.sharedstate",
}

# Package types that load locally but that Expected Parrot does not accept yet.
LOCAL_ONLY_GIT_OBJECTS = frozenset({"SharedStateMap"})


def load_git_object(path: Path, *, sync_coop: bool = True, ref: str = "HEAD"):
    import importlib

    manifest = read_package_manifest(path)
    class_name = manifest.get("edsl_class_name") or manifest.get("object_type")
    module_name = GIT_OBJECT_MODULES.get(class_name)
    if module_name:
        object_class = getattr(importlib.import_module(module_name), class_name)
        return object_class.git.load(path, ref=ref, sync_coop=sync_coop)
    error(
        "UNSUPPORTED_OBJECT",
        f"Object package type does not support push: {class_name or 'unknown'}",
        suggestion="Currently supported package types: Survey, AgentList, Jobs, Evaluation, Results, ScenarioList, ModelList, Collection, FileTree, ResearchAgentSession, SharedStateMap. Prompts use JSON files instead.",
        exit_code=EXIT_USAGE,
    )


def package_content_warning(obj, source, *, ref=None):
    """Compare an archive's tracked working files with its committed content."""
    path = Path(source)
    if ref not in (None, "HEAD") or path.suffix != ".ep" or not path.is_file():
        return None

    from edsl.base.git_package import archived_content_changes

    changes = archived_content_changes(obj.git.worktree_path, obj.git.commit)
    if not changes:
        return None
    if type(obj).__name__ == "Survey":
        suggestion = ("Use ep surveys questions to read the committed questions. Reapply the intended "
                      "edits with ep surveys (see ep surveys --help), save a separate revision, "
                      "then run ep validate --file on it.")
    else:
        suggestion = ("Reapply the intended edits with the object's ep commands, save a separate "
                      "revision, then run ep validate --file on it.")
    return {
        "code": "PACKAGE_CONTENT_MISMATCH",
        "message": "Tracked files in the archive differ from its saved revision. EDSL reopens the committed object.",
        "commit": obj.git.commit,
        "changed_files": changes,
        "suggestion": suggestion,
    }


def coop_content_identifier(identifier: str, expected_parrot_url: str) -> str:
    """Expand an owner/alias for the Coop client. UUIDs and URLs pass through."""
    if "/" in identifier and not identifier.startswith(("http://", "https://")):
        return f"{expected_parrot_url.rstrip('/')}/content/{identifier.strip('/')}"
    return identifier


def load_any_object(
    target: str, expected_object_type: str | None = None, *,
    preview: bool = False, ref: str | None = None,
):
    if ref is not None:
        path = Path(target)
        if not (path.is_dir() or (path.is_file() and path.suffix == ".ep")):
            error(
                "USAGE_ERROR", "--ref requires a local git-backed package.",
                suggestion="Pass the local .ep path and a commit from ep log.", exit_code=EXIT_USAGE,
            )
        if not ref or ref.startswith("-"):
            error("USAGE_ERROR", "Invalid revision.", suggestion="Use a commit from ep log.", exit_code=EXIT_USAGE)
        return load_git_object(path, sync_coop=False, ref=ref)
    if target == "-":
        return load_openable_json(Path("-"), preview=preview)
    path = Path(target)
    if path.exists():
        if path.is_dir() or path.suffix == ".ep":
            return load_git_object(path, sync_coop=not preview)
        return load_openable_json(path, preview=preview)

    from edsl.config import CONFIG
    from edsl.coop import Coop

    # Only the two-part library shorthand is an alias here. Preserve how missing
    # filesystem paths are passed to Coop by callers of this general loader.
    parts = target.rstrip("/").split("/")
    identifier = target
    if len(parts) == 2 and all(part and part not in {".", ".."} for part in parts):
        identifier = coop_content_identifier(target, CONFIG.EXPECTED_PARROT_URL)
    if expected_object_type:
        from edsl.coop.utils import ObjectRegistry

        expected_object_type = ObjectRegistry().edsl_class_to_object_type.get(
            expected_object_type, expected_object_type
        )
    return Coop().pull(identifier, expected_object_type=expected_object_type)


def load_list_input(target, list_class, *, preview=False, require_csv_rows=False):
    """Read a list using its native CSV importer or the serialized object loader."""
    path = Path(target)
    if path.suffix.lower() != ".csv" or path.is_dir() or "://" in target:
        return load_any_object(target, expected_object_type=list_class.__name__, preview=preview)
    if not path.is_file():
        error("FILE_NOT_FOUND", f"CSV file not found: {target}", exit_code=EXIT_NOT_FOUND)

    from .cli_commands.csv_inspection import CSVRecordError, report_csv_error

    try:
        items = list_class.from_source("csv", target, validate_rows=True)
    except CSVRecordError as exc:
        report_csv_error(exc, target)
    if require_csv_rows and not items:
        error("INVALID_CSV", f"No data rows in {target}.", exit_code=EXIT_VALIDATION)
    return items


def load_openable_json(path: Path, *, preview: bool = False):
    return deserialize_openable_json(read_serialized_object(path), preview=preview)


def deserialize_openable_json(data, *, preview=False):
    class_name = data.get("edsl_class_name", "")
    if class_name == "Survey":
        from edsl.surveys import Survey

        return Survey.from_dict(data)
    if class_name == "AgentList":
        from edsl.agents import AgentList

        return AgentList.from_dict(data)
    if class_name == "Evaluation":
        from edsl.evaluations import Evaluation

        return Evaluation.from_dict(data)
    if class_name == "Jobs":
        from edsl.jobs import Jobs

        return Jobs.from_dict(data)
    if class_name == "Results":
        from edsl.results import Results

        return Results.from_dict(data)
    if class_name == "ScenarioList":
        from edsl.scenarios import ScenarioList

        return ScenarioList.from_dict(data)
    if class_name == "ModelList":
        from edsl.language_models import ModelList

        return ModelList.from_dict(data)
    if class_name == "ResearchAgentSession":
        from edsl.research_agent_sessions import ResearchAgentSession

        return ResearchAgentSession.from_dict(data)
    if class_name == "FileTree":
        from edsl.file_trees import FileTree

        return FileTree.from_dict(data)
    if class_name == "Collection":
        from edsl.collections import Collection

        return Collection.from_dict(data)
    if class_name == "SharedStateMap":
        from edsl.sharedstate import SharedStateMap

        return SharedStateMap.from_dict(data)
    if preview:
        if class_name == "Agent":
            from edsl.agents import Agent

            return Agent.from_dict(data)
        if class_name in ("Scenario", "FileStore"):
            from edsl.scenarios import Scenario

            return Scenario.from_dict(data)
        if class_name == "QuestionBase":
            from edsl.questions.question_base import QuestionBase

            return QuestionBase.from_dict(data)
        if "model" in data and "inference_service" in data and "parameters" in data:
            from edsl.language_models.language_model import LanguageModel

            return LanguageModel.from_dict(data)
    if is_serialized_prompt(data):
        from edsl.prompts import Prompt

        return Prompt.from_dict(data)
    error(
        "UNSUPPORTED_OBJECT",
        f"Unsupported or missing edsl_class_name in JSON: {class_name or 'unknown'}",
        suggestion="Expected a serialized Survey, AgentList, Jobs, Results, ScenarioList, ModelList, Collection, FileTree, ResearchAgentSession, SharedStateMap, or Prompt.",
        exit_code=EXIT_USAGE,
    )


def markdown_page(obj, page, page_size, **question_options) -> str:
    """Adapt Markdown pagination defaults and validation to the CLI error envelope."""
    from edsl.utilities.object_markdown import MarkdownPageError, object_markdown

    try:
        return object_markdown(
            obj,
            page=1 if page is None else page,
            page_size=10 if page_size is None else page_size,
            **question_options,
        )
    except MarkdownPageError as exc:
        error("USAGE_ERROR", str(exc), exit_code=EXIT_USAGE)


def is_serialized_prompt(data) -> bool:
    """Whether a dict is a serialized Prompt.

    Standalone prompts carry ``edsl_class_name``. ``Prompt.save()`` writes the
    older shape, which names the class only in ``class_name``. A dict that just
    happens to have a ``text`` key is not a Prompt.
    """
    if not isinstance(data, dict):
        return False
    if "edsl_class_name" in data:
        return data["edsl_class_name"] == "Prompt"
    return data.get("class_name") == "Prompt" and isinstance(data.get("text"), str)


def jsonable(value):
    if isinstance(value, str):
        # str subclasses such as Prompt have a __dict__ that would replace the text.
        return str.__str__(value)
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    if isinstance(value, tuple):
        return [jsonable(item) for item in value]
    if hasattr(value, "items"):
        return {key: jsonable(val) for key, val in value.items()}
    if hasattr(value, "__dict__"):
        return {
            key: jsonable(val)
            for key, val in value.__dict__.items()
            if not key.startswith("_")
        }
    return value


def save_results(results_obj, output_path: str) -> dict:
    if output_path == "-":
        _write_raw_object_json(results_obj)
        return {
            "path": "-",
            "format": "json",
            "object_type": "Results",
            "pipeable": True,
            "raw_output": True,
        }
    path = Path(output_path)
    if path.suffix == ".ep":
        info = results_obj.git.save(path)
        return {
            "path": info.get("path", str(path)),
            "format": "ep",
            "object_type": "Results",
            "commit": info.get("commit"),
        }

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(results_obj.to_dict(), indent=2, default=str),
        encoding="utf-8",
    )
    return {"path": str(path), "format": "json", "object_type": "Results"}


def save_edsl_object(obj, output_path: str, object_type: str | None = None, *, sync_coop: bool = True) -> dict:
    class_name = object_type or type(obj).__name__
    if output_path == "-":
        _write_raw_object_json(obj)
        return {
            "path": "-",
            "format": "json",
            "object_type": class_name,
            "pipeable": True,
            "raw_output": True,
        }

    path = Path(output_path)
    if path.suffix == ".ep" and not hasattr(obj, "git"):
        error(
            "UNSUPPORTED_OBJECT",
            f"{class_name} cannot be saved as a .ep package.",
            suggestion=f"Save the {class_name} as .json or .json.gz instead.",
            exit_code=EXIT_USAGE,
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".ep":
        info = obj.git.save(path) if sync_coop else obj.git.save(path, sync_coop=False)
        return {
            "path": info.get("path", str(path)),
            "format": "ep",
            "object_type": class_name,
            "commit": info.get("commit"),
        }

    if hasattr(obj, "save") and path.suffix in ("", ".gz"):
        with redirect_stdout(sys.stderr):
            saved = obj.save(str(path))
        return {
            "path": str(saved) if saved else str(path),
            "format": "serialized",
            "object_type": class_name,
        }

    path.write_text(
        json.dumps(obj.to_dict(), indent=2, default=str),
        encoding="utf-8",
    )
    return {"path": str(path), "format": "json", "object_type": class_name}


def save_new_edsl_object(obj, save_path: str) -> dict:
    """Publish an independent local copy without overwriting an existing destination."""
    if save_path == "-":
        return save_edsl_object(obj, save_path, sync_coop=False)
    # The normal .ep writer appends history when the destination exists.
    # A standalone copy must start an independent package.
    destination = Path(save_path)
    if destination.suffix not in {".ep", ".json"} and not destination.name.endswith(
        ".json.gz"
    ):
        error(
            "USAGE_ERROR",
            "Use a .ep, .json, or .json.gz filename for the copy.",
            exit_code=EXIT_USAGE,
        )
    if destination.exists() or destination.is_symlink():
        error(
            "USAGE_ERROR",
            "Choose a new output path for the copy.",
            exit_code=EXIT_USAGE,
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as directory:
        saved = save_edsl_object(obj, str(Path(directory) / destination.name), sync_coop=False)
        try:
            os.link(saved["path"], destination)
        except FileExistsError:
            error(
                "USAGE_ERROR",
                "Choose a new output path for the copy.",
                exit_code=EXIT_USAGE,
            )
    return {**saved, "path": str(destination)}


def raw_output_written(saved: Optional[dict]) -> bool:
    return bool(saved and saved.get("raw_output"))


def _write_raw_object_json(obj) -> None:
    json.dump(obj.to_dict(), sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def load_results_object(file_path: str, *, sync_coop: bool = True, ref: str | None = None):
    from edsl.results import Results

    if ref is not None:
        path = Path(file_path)
        if path.suffix != ".ep" or not path.is_file():
            error("USAGE_ERROR", "--ref requires a local Results .ep file.", exit_code=EXIT_USAGE)
        if not ref.strip() or ref.startswith("-"):
            error("USAGE_ERROR", "Choose a revision from ep log.", exit_code=EXIT_USAGE)
        return Results.git.load(path, ref=ref, sync_coop=False)
    if file_path == "-":
        data = read_json_file("-")
        return Results.from_dict(data)
    path = Path(file_path)
    if path.is_dir() or path.suffix == ".ep":
        return Results.git.load(path, sync_coop=sync_coop)
    if path.name.endswith(".json.gz"):
        data = read_serialized_object(path)
    else:
        data = read_json_file(file_path)
    return Results.from_dict(data)
