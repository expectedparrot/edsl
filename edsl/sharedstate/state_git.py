"""Git-backed package persistence for SharedStateMap objects.

A package holds one state space: one machine plus its identity.

    board.ep/
      manifest.json   # package format, class name, state_id, machine name
      state.json      # state_id, description, machine_name
      machine.json    # the Machine definition (pretty-printed, key-sorted)

Keeping the machine in its own file means ``git diff`` between two commits
shows exactly which fields, commands or views changed.
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from edsl.base import BaseException as EDSLBaseException
from edsl.base import git_package as gitpkg
from edsl.base.git_accessor import GitBackedDescriptor, GitObjectSpec

if TYPE_CHECKING:
    from .model import SharedStateMap

FORMAT_NAME = "edsl.shared_state.git_package"
FORMAT_VERSION = 1
PACKAGE_SUFFIX = ".ep"
CLASS_NAME = "SharedStateMap"
STATE_FILE = "state.json"
MACHINE_FILE = "machine.json"
_WARNED_NESTED_PACKAGE_PATHS: set[Path] = set()


class SharedStateGitError(EDSLBaseException):
    """Raised when an underlying git command fails."""

    def __init__(self, command: list[str], stderr: str = "", stdout: str = "") -> None:
        details = (stderr or stdout or "").strip()
        message = f"Git command failed: {_display_git_command(command)}"
        if details:
            message = f"{message}\n{details}"
        super().__init__(message, show_docs=False)


class SharedStateGitNestedRepoWarning(UserWarning):
    """Warning emitted when a shared-state package is nested in another Git repo."""


class SharedStateGitDescriptor(GitBackedDescriptor):
    def __init__(self) -> None:
        super().__init__(_git_spec)


class SharedStateGitPackage(gitpkg.GitPackage):
    def __init__(self, path: Path) -> None:
        super().__init__(
            path,
            package_suffix=PACKAGE_SUFFIX,
            object_type=CLASS_NAME,
            display_name=Path(path).stem,
            error_cls=SharedStateGitError,
        )

    def validate(self) -> dict:
        errors = _validate_package(self.path)
        return {"status": "ok" if not errors else "invalid", "errors": errors}

    def html(self, filename: str | Path | None = None, *, ref: str = "HEAD") -> str:
        data = _read_state_dict_at_ref(self.path, ref)
        name = data["machine_name"]
        machine = data["definition"]["machines"][name]

        def items(title: str, keys) -> str:
            listed = "".join(f"<li><code>{html.escape(str(k))}</code></li>" for k in keys)
            return f"<h2>{title}</h2><ul>{listed or '<li>none</li>'}</ul>"

        title = html.escape(data["state_id"])
        document = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            f"<title>{title}</title></head><body><h1>{title}</h1>"
            f"<p>{html.escape(data.get('description', ''))}</p>"
            f"<p>Machine <code>{html.escape(name)}</code>: "
            f"{html.escape(str(machine.get('name', '')))}</p>"
            + items("Fields", sorted(machine.get("fields", {})))
            + items("Commands", sorted(machine.get("commands", {})))
            + items("Views", sorted(machine.get("view", {})))
            + "</body></html>"
        )
        if filename is not None:
            Path(filename).write_text(document, encoding="utf-8")
        return document


def _git_spec() -> GitObjectSpec:
    return GitObjectSpec(
        object_type=CLASS_NAME,
        package_suffix=PACKAGE_SUFFIX,
        default_name="shared_state",
        error_cls=SharedStateGitError,
        warning_cls=SharedStateGitNestedRepoWarning,
        warned_paths=_WARNED_NESTED_PACKAGE_PATHS,
        package_cls=SharedStateGitPackage,
        read=_read_state,
        write=_write_state,
        refresh=_refresh_instance_from_loaded,
        accessor_key="_shared_state_git_accessor",
        default_commit_message="Save SharedStateMap",
    )


def _dump(data: Any) -> str:
    # Later field initializers may depend on earlier fields.
    return json.dumps(data, indent=2) + "\n"


def _assemble(state: dict, machine: dict) -> dict:
    """Rebuild the SharedStateMap dict from the two package files."""
    return {
        "type": "shared_state_map",
        "version": state.get("version"),
        "state_id": state["state_id"],
        "description": state.get("description", ""),
        "definition": {
            "type": "shared_state_definition",
            "version": 1,
            "machines": {state["machine_name"]: machine},
        },
        # Not part of the SharedStateMap dict; used by html() and validation.
        "machine_name": state["machine_name"],
    }


def _check_manifest(manifest: Any) -> None:
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT_NAME:
        raise ValueError(f"Unsupported SharedStateMap git package format: {manifest!r}")
    if manifest.get("format_version") != FORMAT_VERSION:
        raise ValueError(
            "Unsupported SharedStateMap git package version: "
            f"{manifest.get('format_version')!r}"
        )
    if manifest.get("edsl_class_name") != CLASS_NAME:
        raise ValueError("SharedStateMap package manifest has an invalid edsl_class_name")


def _read_state_dict_at_ref(path: Path, ref: str) -> dict:
    manifest = gitpkg.read_json_at_ref(
        path, "manifest.json", ref, error_cls=SharedStateGitError
    )
    _check_manifest(manifest)
    state = gitpkg.read_json_at_ref(path, STATE_FILE, ref, error_cls=SharedStateGitError)
    machine = gitpkg.read_json_at_ref(
        path, MACHINE_FILE, ref, error_cls=SharedStateGitError
    )
    return _assemble(state, machine)


def _read_state(path: Path, ref: str) -> "SharedStateMap":
    from .model import SharedStateMap

    data = _read_state_dict_at_ref(path, ref)
    data.pop("machine_name")
    return SharedStateMap.from_dict(data)


def _write_state(path: Path, state_map: "SharedStateMap", **_kwargs) -> dict:
    data = state_map.to_dict(add_edsl_version=False)
    state = {
        "version": data["version"],
        "state_id": data["state_id"],
        "description": data["description"],
        "machine_name": state_map.machine_name,
    }
    (path / STATE_FILE).write_text(_dump(state), encoding="utf-8")
    (path / MACHINE_FILE).write_text(
        _dump(data["definition"]["machines"][state_map.machine_name]), encoding="utf-8"
    )
    existing = gitpkg.read_manifest_file(path)
    manifest = {
        "format": FORMAT_NAME,
        "format_version": FORMAT_VERSION,
        "edsl_class_name": CLASS_NAME,
        "object_type": CLASS_NAME,
        "state_id": state_map.state_id,
        "machine_name": state_map.machine_name,
        "machine": state_map.machine.name,
    }
    gitpkg.carry_package_metadata(existing, manifest)
    from edsl import __version__

    manifest["edsl_version"] = __version__
    gitpkg.write_manifest_dict(path, manifest)
    return {}


def _refresh_instance_from_loaded(
    instance: "SharedStateMap", loaded: "SharedStateMap"
) -> None:
    accessor = instance.__dict__.get("_shared_state_git_accessor")
    instance.__dict__.update(loaded.__dict__)
    if accessor is not None:
        instance.__dict__["_shared_state_git_accessor"] = accessor


def _validate_package(path: Path) -> list[str]:
    errors: list[str] = []
    manifest_path = path / "manifest.json"
    if not manifest_path.exists():
        return ["missing manifest.json"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return [f"invalid manifest.json: {exc}"]
    if not isinstance(manifest, dict):
        return ["invalid manifest.json: expected a JSON object"]
    if manifest.get("format") != FORMAT_NAME:
        errors.append("invalid manifest format")
    if manifest.get("format_version") != FORMAT_VERSION:
        errors.append("invalid manifest format_version")
    if manifest.get("edsl_class_name") != CLASS_NAME:
        errors.append("invalid manifest edsl_class_name")
    if "edsl_version" not in manifest:
        errors.append("missing manifest edsl_version")

    parsed: dict[str, Any] = {}
    for name in (STATE_FILE, MACHINE_FILE):
        file_path = path / name
        if not file_path.is_file():
            errors.append(f"missing {name}")
            continue
        try:
            parsed[name] = json.loads(file_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            errors.append(f"invalid {name}: {exc}")
    if len(parsed) == 2:
        try:
            from .model import SharedStateMap

            data = _assemble(parsed[STATE_FILE], parsed[MACHINE_FILE])
            data.pop("machine_name")
            loaded = SharedStateMap.from_dict(data)
        except Exception as exc:  # validation reports, never raises
            errors.append(f"invalid shared state definition: {exc}")
        else:
            if manifest.get("state_id") not in (None, loaded.state_id):
                errors.append("manifest state_id does not match state.json")
            if manifest.get("machine_name") not in (None, loaded.machine_name):
                errors.append("manifest machine_name does not match state.json")
    return errors


def _display_git_command(command: list[str]) -> str:
    if len(command) >= 4 and command[0] == "git" and command[1] == "-C":
        return " ".join([command[0], *command[3:]])
    return " ".join(command)
