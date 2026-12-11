"""Local browser playground for the shared-state interpreter."""

from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
import inspect
import json
from pathlib import Path

from .dsl import Machine
from .dsl_runtime import Runtime
from .exploration import execute_call
from .visualization import _references, _type


EXAMPLES = (
    "appointment_booking",
    "survey_quota",
    "balanced_assignment",
    "question_coverage",
    "price_elicitation",
    "reason_discovery",
    "pairwise_comparisons",
    "team_formation",
    "shared_state_activity_poll",
    "economic_game_ultimatum",
    "posted_price_market",
    "second_price_auction",
    "uniform_price_auction",
)


@lru_cache(maxsize=len(EXAMPLES))
def _example(name):
    if name not in EXAMPLES:
        raise ValueError("Unknown example")
    package = "edsl.examples.shared_state."
    if name == "shared_state_activity_poll":
        module = import_module(package + name)
        factory = module.activity_poll
        calls = [
            ("vote", {"voter": "A", "activity": "sailing"}),
            ("vote", {"voter": "B", "activity": "hike"}),
        ]
    elif name == "economic_game_ultimatum":
        module = import_module(package + name)
        factory = module.ultimatum_game
        calls = [
            ("offer", {"player": "A", "amount": 35}),
            ("respond", {"player": "B", "decision": "accept"}),
        ]
    else:
        module = import_module(package + "machine_primitives." + name)
        factory = module.build_machine
        calls = module.DEMO
    return (
        factory(),
        inspect.getsource(factory),
        [{"command": command, "inputs": inputs} for command, inputs in calls],
    )


def _pretty(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _describe(machine, source, cases):
    commands = {}
    for name, command in machine.commands.items():
        fields = []
        for key, spec in command.inputs.items():
            kind = spec.args[0]
            options = spec.kwargs.get("options")
            # Expression-dependent choices remain editable as arbitrary JSON.
            choices = None
            if kind == "choice" and isinstance(options, (tuple, list)):
                try:
                    choices = [_pretty(v) for v in options]
                except TypeError:
                    pass  # The option list itself contains DSL expressions.
            fields.append(
                {"name": key, "kind": kind, "type": _type(spec), "choices": choices}
            )
        commands[name] = fields
    return {
        "name": machine.name,
        "commands": commands,
        "cases": [
            {
                "command": c.get("command"),
                "inputs": {k: _pretty(v) for k, v in c.get("inputs", {}).items()},
                "current": _pretty(c.get("current", {})),
                "operation": c.get("operation"),
            }
            for c in cases
        ],
        "source": source or _pretty(machine.to_dict()),
        "source_type": "Python" if source else "Machine JSON",
        "context_keys": sorted(_references(machine.view, "current") - {"closed"}),
    }


def playground_request(payload, supplied=None):
    """Resolve a definition and evaluate one independent browser request."""
    runtime = Runtime()
    if "definition" in payload:
        machine = Machine.from_dict(json.loads(payload["definition"]))
        machine.validate()
        source, cases = None, [
            case for check in machine.checks for case in check["cases"]
        ]
    elif payload.get("example") == "supplied" and supplied is not None:
        machine = supplied
        source, cases = None, [
            case for check in machine.checks for case in check["cases"]
        ]
    else:
        machine, source, cases = _example(payload.get("example", EXAMPLES[0]))
    current = json.loads(payload.get("current", "{}"))
    if not isinstance(current, dict):
        raise ValueError("Participant context must be a JSON object")
    action = payload.get("action")
    result = {}
    if action == "start":
        state = runtime.initial_state(machine)
        closed = False
        result["machine"] = _describe(machine, source, cases)
    elif action in ("read", "step"):
        state = json.loads(payload["state"])
        closed = payload["closed"]
        if not isinstance(state, dict) or not isinstance(closed, bool):
            raise ValueError("Invalid state snapshot")
        if action == "step":
            call = (
                {"operation": "close"}
                if payload.get("close")
                else {
                    "command": payload["command"],
                    "current": current,
                    "inputs": {
                        key: json.loads(value)
                        for key, value in payload["inputs"].items()
                    },
                }
            )
            before = state
            step, closed = execute_call(runtime, machine, state, call, closed=closed)
            state = step.state
            result["event"] = step.event
            result["receipt"] = _pretty(step.event)
            result["changes"] = [
                {
                    "field": key,
                    "before": _pretty(before[key]),
                    "after": _pretty(state[key]),
                }
                for key in state
                if before[key] != state[key]
            ]
    else:
        raise ValueError("Unknown playground action")
    try:
        view = _pretty(
            runtime.render_view(machine, state, current=current, closed=closed)
        )
    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError) as exc:
        # A view may require a participant identity even to read the initial state.
        view = f"View unavailable for this context. {exc}"
    return dict(
        result,
        state=_pretty(state),
        view=view,
        closed=closed,
        complete=(
            runtime.complete(machine, state)
            if machine.complete_when is not None
            else None
        ),
    )


def playground_server(machine=None, *, port=0):
    page = Path(__file__).with_name("playground.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, content_type, body):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def json_reply(self, status, data):
            self.reply(
                status, "application/json", json.dumps(data, allow_nan=False).encode()
            )

        def do_GET(self):
            if self.path == "/":
                self.reply(200, "text/html; charset=utf-8", page)
            elif self.path == "/examples":
                self.json_reply(
                    200,
                    {
                        "examples": EXAMPLES,
                        "supplied": machine.name if machine else None,
                    },
                )
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path != "/run":
                self.send_error(404)
                return
            origin = f"http://127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != origin[7:] or self.headers.get(
                "Origin"
            ) not in (None, origin):
                self.send_error(403)
                return
            if self.headers.get_content_type() != "application/json":
                self.send_error(415)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 32 * 1024 * 1024:
                    self.send_error(413)
                    return
                data = playground_request(json.loads(self.rfile.read(length)), machine)
            except Exception as exc:
                self.json_reply(400, {"error": str(exc)})
                return
            self.json_reply(200, data)

        def log_message(self, format, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
