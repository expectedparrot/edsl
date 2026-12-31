"""Execution selection for portable offline experiments; storage stays in Python."""

from copy import deepcopy
from pathlib import Path
from time import perf_counter

from edsl._data_contracts import canonical_data, definition_fingerprint
from edsl.sharedstate import Machine, SharedState
from edsl.sharedstate.dsl_runtime import default_runtime
from edsl.sharedstate.resources import ExecutionLimits


class RustExperimentRuntime:
    """One generated library and persistent worker for all experiment machines.

    Requests supply the state read inside the SQLite transaction. The worker is
    a compute service, never a second authoritative store. This also keeps
    scopes, historical reads, retries and player-private state isolated.
    """

    def __init__(self, machines, reference):
        if reference.limits != ExecutionLimits():
            raise ValueError(
                "Rust execution does not support custom interpreter limits"
            )
        self.reference = reference
        self._keys = {}
        self._objects = {}
        definitions = {}
        for spec in machines:
            reference.validate_capabilities(spec)
            fingerprint = definition_fingerprint(spec.to_dict())
            if fingerprint not in self._keys:
                key = f"machine_{len(definitions)}"
                self._keys[fingerprint] = key
                definitions[key] = Machine.from_dict(spec.to_dict())
        self.compiler = None
        self.preparation_seconds = 0.0
        if definitions:
            start = perf_counter()
            try:
                self.compiler = SharedState(**definitions).compile()
                # Compile and start before creating any run or invoking a player.
                for key in definitions:
                    self.compiler.initial_state(machine=key)
            except BaseException:
                self.close()
                raise
            self.preparation_seconds = perf_counter() - start

    def _key(self, spec):
        cached = self._objects.get(id(spec))
        if cached is None:
            fingerprint = definition_fingerprint(spec.to_dict())
            if fingerprint not in self._keys:
                raise ValueError("Machine changed after preparing the Rust runner")
            cached = (spec, self._keys[fingerprint])
            self._objects[id(spec)] = cached
        return cached[1]

    def validate_capabilities(self, spec):
        self.reference.validate_capabilities(spec)
        self._key(spec)

    def initial_state(self, spec):
        return self.compiler.initial_state(machine=self._key(spec))

    def execute(self, spec, state, command_name, inputs, *, current=None):
        return self.compiler.execute(
            state, command_name, inputs, current=current, machine=self._key(spec)
        )

    def render_view(self, spec, state, *, current=None, closed=False):
        return self.compiler.render_view(
            state, current=current, closed=closed, machine=self._key(spec)
        )

    def complete(self, spec, state):
        return self.compiler.complete(state, machine=self._key(spec))

    def close_result(self, spec, state):
        return self.compiler.close_result(state, machine=self._key(spec))

    def close(self):
        if self.compiler is not None:
            self.compiler.close()


class ExperimentRunner:
    """Reuse a prepared backend across isolated durable experiment runs.

    Use as a context manager. Game definitions are frozen on entry. External
    player implementations remain explicitly supplied to each run.
    """

    def __init__(self, experiment, *, backend="python", replay=False):
        if backend not in {"python", "rust"}:
            raise ValueError("backend must be 'python' or 'rust'")
        experiment.validate()
        # Freeze without invoking deserializers again: Agent.from_dict escapes
        # literal template-looking trait text, changing an already valid agent.
        self.experiment = deepcopy(
            experiment, {id(experiment.runtime): experiment.runtime}
        )
        self._definition = canonical_data(self.experiment.to_dict())
        self.backend, self.replay = backend, replay
        self.runtime = None
        self.player_runtime = None
        self.receipt = None
        self._entered = False

    def __enter__(self):
        if self._entered:
            raise ValueError("Create a new runner instead of re-entering it")
        self._entered = True
        machines = [
            m for s in self.experiment.states for m in s.definition.machines.values()
        ]
        if not self.replay:
            for agent in self.experiment.agents:
                spec = self.experiment.execution_plan.resolve(agent.traits)
                if spec.kind == "state_machine":
                    machines.append(Machine.from_dict(spec.options["machine"]))
        if self.backend == "rust":
            self.runtime = RustExperimentRuntime(machines, self.experiment.runtime)
            self.player_runtime = self.runtime
        else:
            self.runtime = self.experiment.runtime
            self.player_runtime = default_runtime()
        self.receipt = {
            "version": 1,
            "backend": self.backend,
            "machine_fingerprints": sorted(
                {definition_fingerprint(m.to_dict()) for m in machines}
            ),
            "persistence": "sqlite",
        }
        return self

    def __exit__(self, *exc):
        if self.backend == "rust" and self.runtime is not None:
            self.runtime.close()
        self.runtime = None
        self.player_runtime = None

    def run(self, output, *, responses=None, **kwargs):
        if self.runtime is None:
            raise RuntimeError("Use the experiment runner as a context manager")
        if (responses is not None) != self.replay:
            raise ValueError("Runner replay mode must match supplied responses")
        if canonical_data(self.experiment.to_dict()) != self._definition:
            raise ValueError("Experiment changed after preparing the runner")
        try:
            result = self.experiment._run_offline(
                output,
                responses=responses,
                runtime=self.runtime,
                player_runtime=self.player_runtime,
                backend_receipt=self.receipt,
                **kwargs,
            )
        finally:
            if self.backend == "rust":
                # Do not retain each run's deserialized definition objects.
                self.runtime._objects.clear()
        return {**result, "backend": self.backend}

    def run_many(self, output, *, iterations, responses=None, **kwargs):
        """Fresh collection, separate directories; interrupted children can resume."""
        from .players import write_player_manifest

        if type(iterations) is not int or iterations < 1:
            raise ValueError("iterations must be a positive integer")
        if self.runtime is None:
            raise RuntimeError("Use the experiment runner as a context manager")
        if kwargs.get("resume"):
            raise ValueError("Resume an individual run directory, not a collection")
        root = Path(output).resolve()
        root.mkdir(parents=True, exist_ok=False)
        self.experiment.save(root / "experiment.json")
        receipt = {
            "version": 1,
            "status": "running",
            "iterations": iterations,
            "execution": deepcopy(self.receipt),
            "preparation_seconds": getattr(self.runtime, "preparation_seconds", 0.0),
            "runs": [],
        }
        path = root / "simulation.json"
        write_player_manifest(path, receipt)
        try:
            for index in range(1, iterations + 1):
                directory = root / f"run-{index:04d}"
                start = perf_counter()
                result = self.run(directory, responses=responses, **kwargs)
                write_player_manifest(directory / "completion.json", result)
                receipt["runs"].append(
                    {
                        "directory": directory.name,
                        "seconds": perf_counter() - start,
                        **result,
                    }
                )
                write_player_manifest(path, receipt)
        except BaseException:
            receipt["status"] = "interrupted"
            write_player_manifest(path, receipt)
            raise
        receipt["status"] = (
            "completed"
            if all(r["status"] == "completed" for r in receipt["runs"])
            else "paused"
        )
        write_player_manifest(path, receipt)
        return receipt
