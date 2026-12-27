"""In-memory simulations. Persistent survey storage remains the host's concern."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import threading
from uuid import uuid4
import weakref

from .dsl_runtime import DSLValidationError


@dataclass(frozen=True)
class BatchResult:
    state: dict
    events: list[dict]


def _steps(commands):
    """Accept (command, inputs) or (command, inputs, current) per step."""
    for i, step in enumerate(commands):
        if not isinstance(step, (tuple, list)) or len(step) not in (2, 3):
            raise DSLValidationError(f"step {i}: expected (command, inputs[, current])")
        command, inputs = step[:2]
        current = step[2] if len(step) == 3 else None
        if not isinstance(command, str) or not isinstance(inputs, dict):
            raise DSLValidationError(f"step {i}: expected a command name and input map")
        item = {"command": command, "inputs": inputs}
        if current is not None:
            if not isinstance(current, dict):
                raise DSLValidationError(f"step {i}: expected a current map")
            item["current"] = current
        yield item


class _Session:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def execute(self, command, inputs, *, current=None):
        """Apply one command and return its event. Use snapshot() for the state."""
        return self.execute_many([(command, inputs, current)])[0]

    def execute_many(self, commands, *, events=True):
        """Commit a sequence atomically. Rejections are normal events."""
        return self._call(
            "execute_many", commands=list(_steps(commands)), events=events
        )

    def snapshot(self):
        """Return a detached copy suitable for starting another session."""
        return self._call("snapshot")

    def render_view(self, *, current=None, closed=False):
        return self._call("render_view", current=current or {}, closed=closed)

    def complete(self):
        return self._call("complete")

    def finish(self):
        """Run the machine's close effects and return the resulting event."""
        return self._call("close_result")


class PythonSession(_Session):
    """A local session using the existing interpreter, including registered callbacks."""

    def __init__(self, runtime, machine, state):
        self._runtime = runtime
        self._machine = machine
        self._lock = threading.RLock()
        self._state = (
            runtime.initial_state(machine) if state is None else deepcopy(state)
        )

    def close(self):
        with self._lock:
            self._state = None

    def _call(self, op, **params):
        with self._lock:
            state = self._state
            if state is None:
                raise RuntimeError("Session is closed")
            rt, machine = self._runtime, self._machine
            if op == "snapshot":
                return deepcopy(state)
            if op == "render_view":
                return deepcopy(rt.render_view(machine, state, **params))
            if op == "complete":
                return rt.complete(machine, state)
            if op == "close_result":
                result = rt.close_result(machine, state)
                self._state = result.state
                return result.event
            events = []
            for i, step in enumerate(params["commands"]):
                try:
                    result = rt.execute(
                        machine,
                        state,
                        step["command"],
                        step["inputs"],
                        current=step.get("current"),
                    )
                except DSLValidationError as exc:
                    raise DSLValidationError(f"step {i}: {exc}") from exc
                state = result.state
                if params["events"]:
                    events.append(result.event)
            self._state = state
            return events


class RustSession(_Session):
    """One independent state held by a compiler's native worker."""

    def __init__(self, compiler, machine, state, *, owned=False):
        self._compiler = compiler
        self._key = uuid4().hex
        params = {} if state is None else {"state": state}
        with compiler._lock:
            compiler.request("open", machine=machine, session=self._key, **params)
            self._worker = compiler._worker
            self._release = weakref.finalize(
                self, compiler._release_session, self._key, self._worker, owned
            )

    def close(self):
        with self._compiler._lock:
            self._release()

    def _call(self, op, **params):
        with self._compiler._lock:
            if not self._release.alive:
                raise RuntimeError("Session is closed")
            if not self._compiler._active(self._worker):
                raise RuntimeError("Session worker lost. Restore from a snapshot.")
            return self._compiler.request(op, session=self._key, **params)
