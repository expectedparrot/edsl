"""Run a Humanize survey locally: flow, templates, shared state, scripts and events.

This is the engine behind ``ep humanize serve-local``. It holds no HTTP or
browser code, so tests drive it directly. One ``LocalHumanizeRun`` serves any
number of local respondents. Shared state lives in SQLite files that survive
restarts, so a leaderboard keeps its entries between runs.

What it reproduces from hosted Humanize:

* question order, including skip and jump rules (``Survey.next_question``);
* Jinja wording over earlier answers and ``shared_state.<name>``;
* shared-state reads before a question, and writes after its answer;
* ``question.ready`` hooks, with ``context`` and ``ep.log``;
* ``ep.log`` limits, and events in the shape ``ep humanize events`` downloads.

What it doesn't: question formats such as sliders and carousels, matrix labels,
human verification (``not_shown`` lists the questions that use these), respondent identity, quotas,
links, timing limits, assistants, page grouping, and checks of the script rules,
which the server makes when a schema is saved.
"""

from __future__ import annotations

import json
import hashlib
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_EVENT_NAME_CHARS = 200
MAX_PAYLOAD_CHARS = 4000
MAX_EVENTS_PER_RESPONSE = 10_000
HOOK_EVENT = "question.ready"

# Question types the pinned Coopr respondent renderer can show (the offline
# subset), and types answered without the respondent.
from edsl.surveys.offline.snapshot import TYPE_FIELDS

RENDERED_TYPES = frozenset(TYPE_FIELDS)
COMPUTED_TYPES = frozenset({"compute"})
# The renderer submits option labels for these; map them back to options.
LABELLED_TYPES = frozenset(
    {"multiple_choice", "checkbox", "top_k", "linear_scale", "matrix", "checkbox_matrix"}
)
# These validate option codes when the question uses codes. Rank does too, but its
# renderer submits ranks, so ``_typed`` converts it.
CODED_TYPES = frozenset(
    {"multiple_choice", "multiple_choice_with_other", "checkbox", "checkbox_with_other",
     "top_k", "dropdown"}
)


class LocalRunError(ValueError):
    """The survey or schema can't run locally."""


def _option_codes(question) -> list | None:
    """The code of each option, in order, or None when answers aren't coded."""
    if question.question_type not in CODED_TYPES:
        return None
    count = len(question.question_options)
    if hasattr(question, "enumeration"):
        return question.enumeration.codes_for(count)
    return list(range(count)) if question.use_code else None


def simulated_answer(question):
    """EDSL's simulated answer, in the form the respondent page submits it."""
    answer = question._simulate_answer()["answer"]
    if question.question_type == "budget":
        return [{str(option): amount} for option, amount in zip(question.question_options, answer)]
    if question.question_type == "rank":
        options = question.question_options
        if question.use_code and not all(isinstance(option, str) for option in options):
            answer = [options[index] for index in answer]  # simulated as positions
        return {str(option): rank for rank, option in enumerate(answer, 1)}
    codes = _option_codes(question)
    if codes is None:
        return answer
    options = dict(zip(codes, question.question_options))

    def one(value):
        return value if value in question.question_options else options.get(value, value)

    return [one(value) for value in answer] if isinstance(answer, list) else one(answer)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class Response:
    response_uuid: str
    log_session_uuid: str
    started_at: str
    answers: dict[str, Any] = field(default_factory=dict)
    shared_state: dict[str, Any] = field(default_factory=dict)
    plan: dict = field(default_factory=dict)
    rendered: Any = None
    presented_options: dict[str, list] = field(default_factory=dict)
    # question -> when it was shown (started_at) and answered (answered_at)
    question_times: dict[str, dict[str, str]] = field(default_factory=dict)
    current: str | None = None
    completed_at: str | None = None
    path: list[str] = field(default_factory=list)
    state_outcomes: list[dict[str, Any]] = field(default_factory=list)
    events: int = 0
    client_seq: int = 0
    dropped: int = 0          # events this server refused
    client_dropped: int = 0   # events the page reported dropping

    @property
    def completed(self) -> bool:
        return self.completed_at is not None


class LocalHumanizeRun:
    """A survey, its humanize schema, local shared state, and local output files."""

    def __init__(
        self,
        survey,
        humanize_schema: dict | None = None,
        *,
        output_dir: str | Path,
        fresh_state: bool = False,
        script_files: dict[str, dict[str, str | Path]] | None = None,
        state_maps: list | None = None,
    ):
        """``script_files`` maps question -> hook event -> a .js file. Those files
        are read again for each new respondent, so edits need no restart.

        ``state_maps`` are SharedStateMap objects (for example loaded from a .ep
        package at some ref). Each replaces the definition the survey's steps
        carry for its ``state_id``, to test a survey against another version.

        The run holds ``output_dir`` until ``close()``, so two runs can't
        overwrite each other's events."""
        from edsl._data_contracts import definition_fingerprint

        self.survey = survey
        self.script_files = {
            q: {event: Path(path) for event, path in events.items()}
            for q, events in (script_files or {}).items()
        }
        self.schema = {}
        self.reload_schema(humanize_schema or {})
        unsupported = [
            f"{q.question_name} ({q.question_type})"
            for q in survey.questions
            if q.question_type not in RENDERED_TYPES | COMPUTED_TYPES
        ]
        if unsupported:
            raise LocalRunError(
                "These questions can't run locally yet: " + ", ".join(unsupported)
                + ". Supported: " + ", ".join(sorted(RENDERED_TYPES | COMPUTED_TYPES)) + "."
            )

        self.output_dir = Path(output_dir)
        self.state_dir = self.output_dir / "state"
        if self.state_dir.is_symlink():
            raise LocalRunError("Local state directory cannot be a symbolic link.")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        # Answers only make sense with the questions they were given to.
        # The JSON form, since fingerprints need text keys and scale labels have numeric ones.
        questions = [question.to_dict(add_edsl_version=False) for question in survey.questions]
        self.questions_hash = definition_fingerprint(json.loads(json.dumps(questions)))
        self._folder_lock = self._hold_folder()
        try:
            self._open_folder(fresh_state, state_maps or [])
        except BaseException:
            self.close()
            raise

    def _hold_folder(self):
        from filelock import FileLock, Timeout

        lock = FileLock(str(self.output_dir / ".serve-local.lock"), timeout=0, thread_local=False)
        try:
            lock.acquire()
        except Timeout:
            raise LocalRunError(
                f"Another local run is using {self.output_dir}. Stop it first (it saves its "
                "results when it stops), or choose another output folder."
            ) from None
        return lock

    def close(self) -> None:
        """Let another run use the output folder."""
        self._folder_lock.release()

    def _open_folder(self, fresh_state: bool, state_maps: list) -> None:
        self.state_dir.mkdir(exist_ok=True)
        self.responses_path = self.output_dir / "responses.jsonl"
        self.events_path = self.output_dir / "events.jsonl"
        self._lock = threading.RLock()
        self._responses: dict[str, Response] = {}
        self._events: list[dict[str, Any]] = []
        if self.events_path.exists():
            for line in self.events_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self._events.append(json.loads(line))
        self._bindings: dict[str, Any] = {}
        self.state_overrides = {m.state_id: m for m in state_maps}
        self._check_overrides()
        if fresh_state and self.state_ids:
            # A new store cannot describe the previous respondents' history.
            # Archive the local run together, leaving versioned Results intact.
            if self.responses_path.exists() or self.events_path.exists() or any(self.state_dir.iterdir()):
                archive = self.output_dir / f"previous-{uuid.uuid4().hex}"
                archive.mkdir()
                for path in (self.responses_path, self.events_path, self.state_dir):
                    if path.exists():
                        path.rename(archive / path.name)
                self.state_dir.mkdir()
                self._events.clear()
        # Open every store now, so a definition clash fails before anything is served.
        for phase in self._phases():
            for steps in phase.values():
                for step in steps:
                    self._binding(step)

    def reload_schema(self, humanize_schema: dict) -> None:
        """Validate and use a (possibly edited) humanize schema; script files are merged in."""
        from edsl.coop.coop_humanize_schema import (
            HumanizeSchemaValidationError,
            refuse_unsupported_state,
            validate_humanize_schema,
        )

        schema = json.loads(json.dumps(humanize_schema))
        for q, events in self.script_files.items():
            entry = schema.setdefault("questions", {}).setdefault(q, {})
            hooks = entry.setdefault("javascript", {}).setdefault("hooks", {})
            for event, path in events.items():
                hooks[event] = path.read_text(encoding="utf-8")
        try:
            if schema:
                validate_humanize_schema(self.survey, schema)
            refuse_unsupported_state(self.survey, schema)
        except HumanizeSchemaValidationError as exc:
            raise LocalRunError(str(exc)) from exc
        self.schema = schema

    # ---- survey facts ------------------------------------------------------------

    @property
    def state_ids(self) -> list[str]:
        ids = []
        for phase in self._phases():
            for steps in phase.values():
                for step in steps:
                    if step.state_id not in ids:
                        ids.append(step.state_id)
        return ids

    def _phases(self):
        s = self.survey
        return (s._state_reads, s._state_before_writes, s._state_writes)

    def question_schema(self, name: str) -> dict:
        return (self.schema.get("questions") or {}).get(name) or {}

    def not_shown(self, name: str | None = None) -> list[str]:
        """What the local page can't show of the survey's settings, or of one question's.

        The pinned renderer draws every question in its default format and doesn't
        know matrix labels, so without this a page would look right and be wrong.
        """
        from edsl.coop.coop_humanize_schema import QUESTION_TYPE_TO_HUMANIZE_CLASS

        notes = []
        for question in self.survey.questions if name is None else [self.survey.get(name)]:
            missing = []
            settings = self.question_schema(question.question_name).get("format")
            if settings:
                model = QUESTION_TYPE_TO_HUMANIZE_CLASS[question.question_type]
                default = model.model_fields["format"].get_default(call_default_factory=True).type
                chosen = settings.get("type", default)
                if chosen != default:
                    missing.append(f"the {chosen!r} format (the page shows {default!r})")
            missing += [
                setting for setting in ("item_labels", "column_labels", "cell_labels")
                if getattr(question, setting, None)
            ]
            if self.question_schema(question.question_name).get("human_verification"):
                missing.append("the human verification check")
            if missing:
                notes.append(
                    f"{question.question_name}: serve-local can't show {', '.join(missing)}. "
                    "Check the layout with 'ep humanize preview'."
                )
        return notes

    def hooks(self, name: str) -> dict[str, str]:
        hooks = dict((self.question_schema(name).get("javascript") or {}).get("hooks") or {})
        for event, path in self.script_files.get(name, {}).items():
            hooks[event] = path.read_text(encoding="utf-8")
        return hooks

    def is_optional(self, name: str) -> bool:
        question = self.survey.get(name)
        return bool(self.question_schema(name).get("optional")) or question.question_type == "survey_message"

    def describe(self) -> dict:
        return {
            "questions": [
                {
                    "name": q.question_name,
                    "type": q.question_type,
                    "optional": self.is_optional(q.question_name),
                    "hooks": sorted(self.hooks(q.question_name)),
                    "state_reads": [s.target for s in self.survey._state_reads.get(q.question_name, [])],
                    "state_writes": [s.target for s in self.survey._state_writes.get(q.question_name, [])],
                }
                for q in self.survey.questions
            ],
            "state_ids": self.state_ids,
            "state_replaced": sorted(self.state_overrides),
            "output_dir": str(self.output_dir),
            "responses": str(self.responses_path),
            "events": str(self.events_path),
        }

    # ---- shared state ---------------------------------------------------------

    def _check_overrides(self) -> None:
        used = set(self.state_ids)
        unknown = sorted(set(self.state_overrides) - used)
        if unknown:
            raise LocalRunError(
                f"No step in this survey uses state_id {', '.join(map(repr, unknown))}; "
                f"its steps use {', '.join(map(repr, sorted(used))) or 'no shared state'}."
            )
        problems = []
        for phase in self._phases():
            for anchor, steps in phase.items():
                for step in steps:
                    override = self.state_overrides.get(step.state_id)
                    if override is None:
                        continue
                    machines = override.definition.machines
                    if step.target not in machines:
                        problems.append(f"{anchor}: machine {step.target!r} isn't in the replacement")
                        continue
                    command = getattr(step, "command", None)
                    if command is None:
                        continue
                    commands = machines[step.target].commands
                    if command not in commands:
                        problems.append(f"{anchor}: command {step.target}.{command} isn't in the replacement")
                    elif set(commands[command].inputs) != set(step.inputs):
                        problems.append(
                            f"{anchor}: {step.target}.{command} takes {sorted(commands[command].inputs)}, "
                            f"but the survey passes {sorted(step.inputs)}"
                        )
        if problems:
            raise LocalRunError(
                "The replacement state definition doesn't fit this survey:\n- " + "\n- ".join(problems)
            )

    def definition_for(self, step):
        override = self.state_overrides.get(step.state_id)
        return override.definition if override is not None else step.definition

    def _state_path(self, state_id: str) -> Path:
        # Preserve existing simple IDs. Reserve the encoded namespace for
        # arbitrary IDs, including drive-qualified and relative paths.
        if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", state_id):
            stem = state_id
        else:
            stem = "id." + hashlib.sha256(state_id.encode()).hexdigest()
        path = self.state_dir / f"{stem}.sqlite3"
        for suffix in ("", "-wal", "-shm", "-journal"):
            if path.with_name(path.name + suffix).is_symlink():
                raise LocalRunError("Local state files cannot be symbolic links.")
        return path

    def _binding(self, step):
        if step.state_id not in self._bindings:
            from edsl.sharedstate.backend import SQLiteStateBackend
            from edsl.sharedstate.model import SharedStateMap

            state_map = SharedStateMap(self.definition_for(step), state_id=step.state_id)
            try:
                self._bindings[step.state_id] = SQLiteStateBackend(
                    state_map, self._state_path(step.state_id)
                )
            except Exception as exc:
                if "definition changed" not in str(exc):
                    raise
                raise LocalRunError(
                    f"The local store for {step.state_id!r} holds state under another definition. "
                    "Hosted surveys refuse this too. Start over with --fresh-state, or use a new state_id."
                ) from exc
        return self._bindings[step.state_id]

    def _context(self, response: Response):
        from edsl.sharedstate.steps import StepContext

        return StepContext(
            answers=dict(response.answers),
            interview_id=response.response_uuid,
            agent_traits={},
            run_context={"round": 1},
        )

    def _write(self, response: Response, steps, phase: str) -> None:
        from edsl.sharedstate.model import resolve_write

        for step in steps:
            outcome = self._binding(step).apply(resolve_write(step, self._context(response)))
            status = getattr(outcome, "status", None)
            response.state_outcomes.append(
                {
                    "question_name": response.current,
                    "phase": phase,
                    "target": step.target,
                    "command": getattr(step, "command", None),
                    "status": status,
                    "reason": getattr(outcome, "reason_code", None),
                }
            )

    def _read_before(self, response: Response, name: str) -> None:
        from edsl.sharedstate.model import resolve_read

        self._write(response, self.survey._state_before_writes.get(name, []), "before")
        for step in self.survey._state_reads.get(name, []):
            observed = self._binding(step).read(resolve_read(step, self._context(response)))
            response.shared_state[step.target] = observed.value

    def state_views(self) -> dict[str, Any]:
        """The latest view this run observed for each machine, across respondents."""
        with self._lock:
            latest: dict[str, Any] = {}
            for response in self._responses.values():
                latest.update(response.shared_state)
            return latest

    # ---- flow -----------------------------------------------------------------

    def _render_context(self, response: Response) -> dict:
        return {"shared_state": dict(response.shared_state)} | {
            name: {"answer": value} for name, value in response.answers.items()
        }

    def _navigation_answers(self, response: Response) -> dict:
        return {f"{name}.answer": value for name, value in response.answers.items()}

    def _advance(self, response: Response, after: str | None) -> None:
        from edsl.surveys.base import EndOfSurveyParent

        while True:
            nxt = self.survey.next_question_with_instructions(
                after, self._navigation_answers(response),
                order=response.plan["order"], unselected=response.plan["unselected"],
            )
            if isinstance(nxt, EndOfSurveyParent):
                break
            if not hasattr(nxt, "question_name"):
                after = nxt
                continue
            name = nxt.question_name
            response.current = name
            response.path.append(name)
            self._read_before(response, name)
            if nxt.question_type not in COMPUTED_TYPES:
                response.rendered = nxt.render(self._render_context(response))
                options = getattr(response.rendered, "question_options", None)
                if isinstance(options, list):
                    response.presented_options[name] = list(options)
                response.question_times[name] = {"started_at": _now()}
                return
            response.question_times[name] = {"started_at": _now()}
            result = nxt.answer_question_directly(self._render_context(response), agent_traits={})
            response.answers[name] = result["answer"]
            response.question_times[name]["answered_at"] = _now()
            self._write(response, self.survey._state_writes.get(name, []), "after")
            after = name
        response.rendered = None
        response.current = None
        response.completed_at = _now()
        self._save_response(response)
        self._save_events()

    def start(self) -> dict:
        with self._lock:
            response = Response(
                response_uuid=str(uuid.uuid4()),
                log_session_uuid=str(uuid.uuid4()),
                started_at=_now(),
                plan=self.survey.draw_question_plan(),
            )
            self._responses[response.response_uuid] = response
            self._advance(response, None)
            return self.page(response.response_uuid)

    def _response(self, response_uuid: str) -> Response:
        try:
            return self._responses[response_uuid]
        except KeyError:
            raise LocalRunError(f"No local response {response_uuid!r}.") from None

    def page(self, response_uuid: str) -> dict:
        with self._lock:
            response = self._response(response_uuid)
            data = {
                "response_uuid": response.response_uuid,
                "status": "completed" if response.completed else "in_progress",
                "answers": dict(response.answers),
                "shared_state": dict(response.shared_state),
                "state_outcomes": list(response.state_outcomes),
                "events": response.events,
                "payload_bytes": sum(
                    len(json.dumps(e["payload"], separators=(",", ":"), ensure_ascii=False)) for e in self._events
                    if e["response_uuid"] == response.response_uuid
                ),
            }
            if response.completed:
                return data
            name = response.current
            question = self.survey.get(name)
            names = response.plan["order"]
            data.update(
                question_name=name,
                question_type=question.question_type,
                question=self._renderer_question(response, question),
                optional=self.is_optional(name),
                hooks=sorted(self.hooks(name)),
                not_shown=self.not_shown(name),
                progress=names.index(name) / len(names),
                context={
                    "questionName": name,
                    "questionType": question.question_type,
                    "isPreview": False,
                },
            )
            return data

    def rendered_question(self, response_uuid: str):
        """The question this respondent is on, with earlier answers filled in."""
        with self._lock:
            return self._response(response_uuid).rendered

    def _renderer_question(self, response: Response, question) -> dict:
        item = response.rendered.to_dict(add_edsl_version=False)
        item["edsl_class_name"] = "QuestionBase"
        item["instructions"] = [
            instruction.text for instruction in self.survey._relevant_instructions(question)
        ]
        if question.question_type in LABELLED_TYPES and "question_options" in item:
            item["question_options"] = [str(option) for option in item["question_options"]]
        return item

    def _typed(self, question, value):
        if question.question_type == "budget" and isinstance(value, list):
            options = [str(option) for option in question.question_options]
            if not all(isinstance(entry, dict) and len(entry) == 1 for entry in value):
                raise ValueError("Expected one allocation per option")
            amounts = {key: amount for entry in value for key, amount in entry.items()}
            if len(amounts) != len(value) or set(amounts) != set(options):
                raise ValueError("Missing, duplicate or unknown budget option")
            return [amounts[key] for key in options]
        if question.question_type == "rank" and isinstance(value, dict):
            options = {str(option): i for i, option in enumerate(question.question_options)}
            if (not value.keys() <= options.keys()
                    or any(type(rank) is not int for rank in value.values())
                    or sorted(value.values()) != list(range(1, len(value) + 1))):
                raise ValueError("Expected consecutive ranks for known options")
            indices = [options[key] for key in sorted(value, key=value.get)]
            return indices if question.use_code else [question.question_options[i] for i in indices]
        if question.question_type not in LABELLED_TYPES:
            return value
        options = list(getattr(question, "question_options", []) or [])
        by_label = {str(option): option for option in options}

        def one(label):
            return by_label.get(label, label) if isinstance(label, str) else label

        if question.question_type in {"checkbox", "top_k"}:
            return [one(v) for v in value] if isinstance(value, list) else value
        if question.question_type in {"matrix", "checkbox_matrix"} and isinstance(value, dict):
            return {
                row: [one(v) for v in cell] if isinstance(cell, list) else one(cell)
                for row, cell in value.items()
            }
        return one(value)

    def _validated(self, question, value):
        """Check a submitted value and return the answer to store."""
        codes = _option_codes(question)
        if codes is None:
            answer = self._typed(question, value)
            validated = question._validate_answer({"answer": answer})
            answer = validated["answer"] if isinstance(validated, dict) else answer
            if question.question_type == "rank" and question.use_code:
                answer = question._translate_answer_code_to_answer(answer)
            return answer

        # The validator wants codes, but answers hold the options themselves.
        by_label = {
            str(option): (option, code) for option, code in zip(question.question_options, codes)
        }
        reserved = {str(code) for code in codes}
        allows_other = question.question_type.endswith("_with_other")

        def one(label):
            if str(label) in by_label:
                return by_label[str(label)]
            # A bare code must not pass as a typed-in "Other" answer.
            if allows_other and str(label) not in reserved:
                return label, label
            raise ValueError("Expected one of the displayed options")

        if isinstance(value, list):
            pairs = [one(label) for label in value]
            answer, coded = [option for option, _ in pairs], [code for _, code in pairs]
        else:
            answer, coded = one(value)
        question._validate_answer({"answer": coded})
        return answer

    def submit(self, response_uuid: str, question_name: str, value: Any, *, skip: bool = False) -> dict:
        """Record an answer (or a skip) for the current question and move on."""
        with self._lock:
            response = self._response(response_uuid)
            if response.completed or response.current != question_name:
                raise LocalRunError(
                    f"{question_name!r} isn't the current question"
                    + (f" (that's {response.current!r})." if response.current else "; the response is complete.")
                )
            question = response.rendered
            if skip:
                if not self.is_optional(question_name):
                    return {"error": f"{question_name} isn't optional."}
                answer = None
            elif question.question_type == "survey_message":
                answer = None
            else:
                try:
                    answer = self._validated(question, value)
                except Exception as exc:
                    detail = next(
                        (line.strip() for line in str(exc).splitlines()[1:] if line.strip() and not line.startswith(" ")),
                        "",
                    )
                    return {"error": "Please enter a valid answer for this question."
                            + (f" ({detail})" if detail else "")}
            response.answers[question_name] = answer
            if not skip:
                response.question_times[question_name]["answered_at"] = _now()
            self._write(response, self.survey._state_writes.get(question_name, []), "after")
            self._advance(response, question_name)
            return self.page(response_uuid)

    # ---- events -----------------------------------------------------------------

    def log(self, response_uuid: str, question_name: str, events: list[dict], client_dropped: int = 0) -> dict:
        """Record a batch of ep.log calls. Returns counts of accepted and dropped events.

        Follows coopr's event_log.py: payloads are measured as compact JSON, and a
        session with any dropped event is reported as ``truncated``."""
        with self._lock:
            response = self._response(response_uuid)
            response.client_dropped = max(response.client_dropped, int(client_dropped or 0))
            accepted, dropped = 0, []
            for event in events:
                name = event.get("event_name")
                if not isinstance(name, str) or not name:
                    dropped.append("event_name must be a non-empty string")
                    response.dropped += 1
                    continue
                payload = event.get("payload")
                try:
                    # JSON.stringify(...).length counts UTF-16 code units.
                    text = json.dumps(payload, allow_nan=False, separators=(",", ":"), ensure_ascii=False)
                    size = len(text.encode("utf-16-le")) // 2
                except (TypeError, ValueError):
                    dropped.append(f"{name}: payload isn't JSON")
                    response.dropped += 1
                    continue
                if size > MAX_PAYLOAD_CHARS:
                    dropped.append(f"{name}: payload is {size} characters; the limit is {MAX_PAYLOAD_CHARS}")
                    response.dropped += 1
                    continue
                if response.events >= MAX_EVENTS_PER_RESPONSE:
                    dropped.append(f"{name}: the response already has {MAX_EVENTS_PER_RESPONSE} events")
                    response.dropped += 1
                    continue
                self._events.append(
                    {
                        "id": str(uuid.uuid4()),
                        "received_at": _now(),
                        "client_ts": event.get("client_ts") or _now(),
                        "response_uuid": response.response_uuid,
                        "log_session_uuid": response.log_session_uuid,
                        "session_state": "unknown",
                        "client_seq": response.client_seq,
                        "question_name": question_name,
                        "event_name": name[:MAX_EVENT_NAME_CHARS],
                        "payload": payload,
                        "hook_event": HOOK_EVENT,
                        "event_type": "ep.log",
                        "source": "author_script",
                    }
                )
                response.client_seq += 1
                response.events += 1
                accepted += 1
            self._save_events()
            return {"accepted": accepted, "dropped": dropped, "events": response.events}

    def events(self, response_uuid: str | None = None) -> list[dict]:
        with self._lock:
            return [
                dict(e)
                for e in self._events
                if response_uuid is None or e["response_uuid"] == response_uuid
            ]

    # ---- Results ------------------------------------------------------------------

    def completed_records(self) -> list[dict]:
        """Completed responses to this survey's current questions."""
        return [r for r in self._saved_records() if r.get("questions_hash") == self.questions_hash]

    def _saved_records(self) -> list[dict]:
        if not self.responses_path.exists():
            return []
        return [
            json.loads(line)
            for line in self.responses_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def shared_state_export(self) -> dict | None:
        """Bindings in the shape the runner stores on Results, over the whole local store."""
        steps = {}
        for phase in self._phases():
            for anchored in phase.values():
                for step in anchored:
                    steps.setdefault(step.state_id, step)
        bindings = []
        for state_id, step in steps.items():
            binding = self._binding(step)
            events = binding.history(after_sequence=0)
            scopes = []
            for event in events:
                if event["scope"] not in scopes:
                    scopes.append(event["scope"])
            bindings.append(
                {
                    "state_id": state_id,
                    "definition": binding.state_map.definition.to_dict(),
                    "entry_snapshots": [binding.snapshot(scope, at_sequence=0).__dict__ for scope in scopes],
                    "events": events,
                    "exit_snapshots": [binding.snapshot(scope).__dict__ for scope in scopes],
                }
            )
        return {"version": 1, "bindings": bindings} if bindings else None

    def results(self):
        """Human Results for completed responses to the current questions, as hosted surveys return them."""
        with self._lock:
            return self._build_results()

    def _build_results(self):
        from edsl.results import Results

        records = self.completed_records()
        if not records:
            others = len(self._saved_records())
            if others:
                raise LocalRunError(
                    f"No completed local responses to these questions yet. {self.responses_path} "
                    f"has {others} from another version of the survey."
                )
            raise LocalRunError("No completed local responses yet.")
        rows = []
        for record in records:
            presented = set(record.get("path") or [])
            times = record.get("question_times") or {}
            entries = {
                name: {
                    "question_presented": name in presented,
                    "answer": record["answers"].get(name),
                    "question_options": record.get("presented_options", {}).get(name),
                    **times.get(name, {}),
                }
                for name in self.survey.question_names
            }
            rows.append(
                {
                    "response_uuid": record["response_uuid"],
                    "response_json_string": json.dumps(entries, default=str),
                    # Hosted Humanize Results carry these traits; event-summary joins on them.
                    "agent_traits_json_string": json.dumps(
                        {"response_uuid": record["response_uuid"], "response_status": "complete"}
                    ),
                }
            )
        results = Results.from_human_responses(self.survey, rows, decode_files=False)
        for result, record in zip(results, records):
            result.metadata.update(
                local_run=True,
                started_at=record["started_at"],
                completed_at=record["completed_at"],
                events=record.get("events", 0),
            )
        results.shared_state = self.shared_state_export()
        return results

    def save_results(self, path: str | Path | None = None) -> dict:
        target = Path(path) if path else self.output_dir / "results.ep"
        with self._lock:
            results = self._build_results()
            left_out = len(self._saved_records()) - len(results)
            info = results.git.save(
                target, sync_coop=False, allow_new_commit=True, message="local serve-local responses"
            )
        return {
            "path": str(target),
            "responses": len(results),
            "other_version_responses": left_out,
            "commit": info.get("commit"),
        }

    # ---- output -------------------------------------------------------------------

    def _save_events(self) -> None:
        # As coopr reports it: truncated if events are known to be missing,
        # complete if the session ended cleanly, otherwise unknown.
        states = {}
        for r in self._responses.values():
            if r.dropped or r.client_dropped:
                states[r.response_uuid] = "truncated"
            elif r.completed:
                states[r.response_uuid] = "complete"
        for event in self._events:
            if event["response_uuid"] in states:
                event["session_state"] = states[event["response_uuid"]]
        temporary = self.events_path.with_suffix(".jsonl.tmp")
        temporary.write_text(
            "".join(json.dumps(e, default=str) + "\n" for e in self._events), encoding="utf-8"
        )
        temporary.replace(self.events_path)

    def _save_response(self, response: Response) -> None:
        record = {
            "response_uuid": response.response_uuid,
            "questions_hash": self.questions_hash,
            "started_at": response.started_at,
            "completed_at": response.completed_at,
            "answers": response.answers,
            "path": response.path,
            "presented_options": response.presented_options,
            "question_times": response.question_times,
            "shared_state": response.shared_state,
            "state_outcomes": response.state_outcomes,
            "events": response.events,
        }
        with self.responses_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")
