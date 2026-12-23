"""Offline players: native machines or explicitly supplied runtime implementations.

Experiment data never imports code or starts a process. Runtime bindings are
supplied separately by the caller. A completed proposal is journaled before
submission; private state is taken only from completed submissions.
"""

import json
import subprocess
from copy import deepcopy
from pathlib import Path

from edsl._data_contracts import canonical_data, validate_data
from edsl.sharedstate import Machine
from edsl.sharedstate.dsl_runtime import default_runtime

PLAYER_KINDS = frozenset({"state_machine", "programmatic"})


def write_player_manifest(path, data):
    """Pin JSON metadata atomically under the offline run's process lock."""
    validate_data(data, path="player runtime manifest")
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    temporary.replace(path)


def validate_player(executor):
    options = executor.options
    if executor.kind == "state_machine":
        if set(options) - {"machine", "command"}:
            raise ValueError("Unknown state-machine player options")
        machine = Machine.from_dict(options["machine"])
        machine.validate()
        default_runtime().validate_capabilities(machine)
        command = options.get("command", "decide")
        if command not in machine.commands or set(machine.commands[command].inputs) != {
            "observation"
        }:
            raise ValueError(
                "Player command must accept exactly one input named observation"
            )
        if "answers" not in machine.view:
            raise ValueError(
                "Player machine must expose an answers mapping in its view"
            )
        if machine.complete_when is not None or machine.close_effects:
            raise ValueError(
                "Player lifecycle is controlled by the experiment; omit machine completion"
            )
    elif executor.kind == "programmatic":
        if set(options) - {"adapter", "config", "initial_state"}:
            raise ValueError(
                "Unknown programmatic player options; supply executable bindings at run time"
            )
        if (
            not isinstance(options.get("adapter"), str)
            or not options["adapter"].strip()
        ):
            raise ValueError(
                "Programmatic player requires a nonempty adapter identifier"
            )
        if not isinstance(options.get("config", {}), dict):
            raise ValueError("Player config must be a JSON object")
    validate_data(dict(options), path="player options")


class CommandPlayer:
    """One JSON request on stdin, one JSON response on stdout, diagnostics on stderr.

    This is trusted local code, running with the caller's permissions. A new
    process handles each decision. Use an in-process callable to retain loaded
    network weights, or a command that delegates to a persistent model service.
    """

    def __init__(self, argv, *, timeout=60, cwd=None):
        if (
            not isinstance(argv, list)
            or not argv
            or any(not isinstance(x, str) or not x for x in argv)
        ):
            raise ValueError("Player command must be a nonempty argv array")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not 0 < timeout <= 3600
        ):
            raise ValueError("Player timeout must be between 0 and 3600 seconds")
        self.argv, self.timeout, self.cwd = list(argv), timeout, cwd

    def __call__(self, request):
        result = subprocess.run(
            self.argv,
            input=json.dumps(request, allow_nan=False),
            text=True,
            capture_output=True,
            timeout=self.timeout,
            cwd=self.cwd,
            check=False,
        )
        if result.returncode:
            raise RuntimeError(f"Player process exited with code {result.returncode}")
        if len(result.stdout) > 8_000_000:
            raise ValueError("Player response exceeds 8 MB")
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise ValueError("Player stdout must contain one JSON response") from exc

    def provenance(self):
        return {
            "kind": "command",
            "argv": self.argv,
            "cwd": self.cwd,
            "timeout": self.timeout,
        }


def load_player_bindings(path):
    """Read explicit local runtime bindings; this does not start any process."""
    path = Path(path).resolve()
    data = json.loads(path.read_text())
    if (
        not isinstance(data, dict)
        or data.get("version") != 1
        or set(data) != {"version", "adapters"}
        or not isinstance(data["adapters"], dict)
    ):
        raise ValueError("Player bindings require version 1 and an adapters mapping")
    players = {}
    for name, spec in data["adapters"].items():
        if (
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(spec, dict)
            or set(spec) - {"argv", "cwd", "timeout"}
        ):
            raise ValueError("Invalid player adapter binding")
        cwd = spec.get("cwd", ".")
        if not isinstance(cwd, str):
            raise TypeError("Player cwd must be a path string")
        players[name] = CommandPlayer(
            spec.get("argv"),
            timeout=spec.get("timeout", 60),
            cwd=str((path.parent / cwd).resolve()),
        )
    return players


def bind_players(experiment, participants, executor):
    """Materialize disjoint trait selectors for a fixed experiment roster."""
    from .experiment import WorkflowExperiment

    selected = set(participants)
    if not selected or selected - {a.name for a in experiment.agents}:
        raise ValueError("Select existing participant names")
    bindings = {}
    for agent in experiment.agents:
        spec = (
            executor
            if agent.name in selected
            else experiment.execution_plan.resolve(agent.traits)
        )
        key = canonical_data(dict(agent.traits))
        binding = {
            "selector": {"traits": deepcopy(dict(agent.traits))},
            "executor": spec.to_dict(),
        }
        if key in bindings and bindings[key] != binding:
            raise ValueError(
                "These participants have identical traits; give them distinct role traits before assigning different players"
            )
        bindings[key] = binding
    data = experiment.to_dict()
    data["execution_plan"]["bindings"] = list(bindings.values())
    return WorkflowExperiment.from_dict(data, runtime=experiment.runtime)


class PlayerDecisions:
    def __init__(self, experiment, store, players, *, replay=False, runtime=None):
        self.experiment, self.store, self.players = experiment, store, players
        self.runtime = runtime or default_runtime()
        self.machines = {}
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS workflow_player_decisions (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                work_item_id TEXT UNIQUE NOT NULL,
                request TEXT NOT NULL, response TEXT NOT NULL
            )""")
        if not replay:
            required = {
                experiment.execution_plan.resolve(a.traits).options["adapter"]
                for a in experiment.agents
                if experiment.execution_plan.resolve(a.traits).kind == "programmatic"
            }
            missing = required - players.keys()
            if missing:
                raise ValueError(f"Missing runtime player bindings: {sorted(missing)}")
            if any(not callable(players[name]) for name in required):
                raise ValueError("Player bindings must be callable")

    def decide(self, opened, executor, agent):
        saved = self.store.rows(
            "SELECT response FROM workflow_player_decisions WHERE work_item_id = ?",
            (opened.id,),
        )
        if saved:
            return json.loads(saved[0]["response"])["answers"]
        options = executor.options
        if executor.kind == "state_machine":
            key = canonical_data(options)
            if key not in self.machines:
                self.machines[key] = Machine.from_dict(options["machine"])
            machine = self.machines[key]
            initial = self.runtime.initial_state(machine)
        else:
            initial = deepcopy(options.get("initial_state"))
        previous = self.store.rows(
            "SELECT d.response FROM workflow_player_decisions d JOIN workflow_items i ON i.id=d.work_item_id "
            "WHERE i.instance_id=? AND i.participant_id=? AND i.status='completed' ORDER BY d.sequence DESC LIMIT 1",
            (opened.instance_id, opened.participant_id),
        )
        state = json.loads(previous[0]["response"])["state"] if previous else initial
        observation = {
            "step": opened.step_name,
            "participant": {"name": agent.name, "traits": deepcopy(dict(agent.traits))},
            "questions": [q.to_dict() for q in opened.survey.questions],
            "shared_state": deepcopy(opened.shared_state),
            "participant_history": self.store.rendered_item(opened.id)[
                "participant_history"
            ],
        }
        request = {
            "type": "edsl.player.request",
            "version": 1,
            "decision_id": opened.id,
            "observation": observation,
            "state": state,
            "config": deepcopy(options.get("config", {})),
        }
        validate_data(request, path="player request")
        if executor.kind == "state_machine":
            transition = self.runtime.execute(
                machine,
                state,
                options.get("command", "decide"),
                {"observation": observation},
            )
            if transition.event["status"] == "rejected" or any(
                o.get("status") == "requirement_not_met"
                for o in transition.event["outcomes"]
            ):
                raise ValueError("Player machine rejected this observation")
            response = {
                "answers": self.runtime.render_view(machine, transition.state)[
                    "answers"
                ],
                "state": transition.state,
            }
        else:
            response = self.players[options["adapter"]](deepcopy(request))
        if (
            not isinstance(response, dict)
            or set(response) - {"answers", "state"}
            or not isinstance(response.get("answers"), dict)
        ):
            raise ValueError(
                "Player response must contain answers and optional JSON state"
            )
        response = {
            "answers": deepcopy(response["answers"]),
            "state": deepcopy(response.get("state", state)),
        }
        validate_data(response, path="player response")
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO workflow_player_decisions(work_item_id, request, response) VALUES (?, ?, ?)",
                (opened.id, canonical_data(request), canonical_data(response)),
            )
        return response["answers"]

    def export(self, output, instance_id):
        rows = self.store.rows(
            "SELECT d.*, i.step_name, i.participant_id, i.status FROM workflow_player_decisions d "
            "JOIN workflow_items i ON i.id=d.work_item_id WHERE i.instance_id=? ORDER BY d.sequence",
            (instance_id,),
        )
        records = [
            {
                "step": r["step_name"],
                "participant": r["participant_id"],
                "status": r["status"],
                "request": json.loads(r["request"]),
                "response": json.loads(r["response"]),
            }
            for r in rows
        ]
        responses = self.store.rows(
            "SELECT i.step_name, i.participant_id, s.answers FROM workflow_submissions s JOIN workflow_items i "
            "ON i.id=s.work_item_id WHERE i.instance_id=? ORDER BY s.rowid",
            (instance_id,),
        )
        for name, text in {
            "player-decisions.jsonl": "".join(
                json.dumps(r, allow_nan=False) + "\n" for r in records
            ),
            "responses.json": json.dumps(
                [
                    {
                        "step": r["step_name"],
                        "participant": r["participant_id"],
                        "answers": json.loads(r["answers"]),
                    }
                    for r in responses
                ],
                indent=2,
            )
            + "\n",
        }.items():
            path = Path(output) / name
            temporary = path.with_suffix(path.suffix + ".tmp")
            temporary.write_text(text)
            temporary.replace(path)
