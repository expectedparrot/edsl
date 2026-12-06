"""Real Codex TUI / MCP smoke test with a local Responses stub (no model calls).

Run with a Python environment containing edsl, mcp>=1.27,<2, pexpect and pyte:
    python harnesses/tests/codex_native_forms.py --ep /absolute/path/to/ep
Writes its screen and response receipt to a new temporary directory.
"""

import argparse
import tempfile
import http.server, json, threading, os, sys, time
from pathlib import Path
import pexpect, pyte

parser = argparse.ArgumentParser()
parser.add_argument("--ep", required=True)
args = parser.parse_args()
lab = Path(tempfile.mkdtemp(prefix="edsl-codex-smoke-")).resolve()
(lab / "demo").mkdir()
repo = Path(__file__).resolve().parents[2]
from edsl import Survey, QuestionMultipleChoice, QuestionCheckBox, QuestionFreeText

Survey(
    [
        QuestionMultipleChoice(
            question_name="goal",
            question_text="What should the bakery improve?",
            question_options=["Bread, cakes", "Service"],
        ),
        QuestionCheckBox(
            question_name="topics",
            question_text="Which topics matter? Choose at least two.",
            question_options=["Bread, cakes", "Service", "Prices"],
            min_selections=2,
        ),
        QuestionFreeText(
            question_name="notes", question_text="Anything else? Demo answers only."
        ),
    ]
).git.save(lab / "demo/bakery-demo.ep")
print(f"Test artifacts: {lab}", flush=True)
requests = []


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        requests.append(data)
        (lab / "probe-request.json").write_text(json.dumps(data))
        tools = data.get("tools", [])
        names = [t.get("name") for t in tools]
        (lab / "probe-tools.json").write_text(json.dumps(names))
        done = any(
            x.get("type") == "function_call_output"
            for x in data.get("input", [])
            if isinstance(x, dict)
        )
        name = "ask_user_survey" if "mcp__edsl_user_input" in names else None
        # Compatibility probe is scripted, not a model or external API request.
        if not done and name:
            item = {
                "type": "function_call",
                "id": "fc_demo",
                "call_id": "call_demo",
                "name": name,
                "namespace": "mcp__edsl_user_input",
                "arguments": json.dumps(
                    {
                        "survey_path": "bakery-demo.ep",
                        "output_path": "probe.answers.json",
                    }
                ),
                "status": "completed",
            }
        else:
            item = {
                "type": "message",
                "id": "msg_demo",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {
                        "type": "output_text",
                        "text": "Native survey compatibility probe complete.",
                        "annotations": [],
                    }
                ],
            }
        response = {
            "id": "resp_demo" + str(len(requests)),
            "object": "response",
            "model": data.get("model"),
            "status": "completed",
            "output": [item],
            "usage": {"input_tokens": 10, "output_tokens": 10, "total_tokens": 20},
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def event(t, **v):
            self.wfile.write(
                ("data: " + json.dumps({"type": t, **v}) + "\n\n").encode()
            )
            self.wfile.flush()

        event(
            "response.created",
            response={**response, "output": [], "status": "in_progress"},
        )
        event(
            "response.output_item.added",
            output_index=0,
            item={
                **item,
                **({"arguments": ""} if item["type"] == "function_call" else {}),
            },
        )
        if item["type"] == "function_call":
            event(
                "response.function_call_arguments.delta",
                item_id=item["id"],
                output_index=0,
                delta=item["arguments"],
            )
        else:
            event(
                "response.output_text.delta",
                item_id=item["id"],
                output_index=0,
                content_index=0,
                delta=item["content"][0]["text"],
            )
        event("response.output_item.done", output_index=0, item=item)
        event("response.completed", response=response)


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
home = lab / "probe-home"
home.mkdir(exist_ok=True)
(home / "config.toml").write_text(
    """model = "probe"
model_provider = "probe"
[model_providers.probe]
name = "Local compatibility probe"
base_url = "http://127.0.0.1:%d/v1"
wire_api = "responses"
requires_openai_auth = false
[projects.%s]
trust_level = "trusted"
"""
    % (server.server_port, json.dumps(str(lab / "demo")))
)
env = dict(os.environ, CODEX_HOME=str(home), TERM="xterm-256color")
for key in list(env):
    if key.startswith("CODEX_") and key != "CODEX_HOME":
        env.pop(key, None)
env.pop("OPENAI_API_KEY", None)
cmd = [
    sys.executable,
    str(repo / "edsl/harnesses/codex/launch.py"),
    "--ep",
    str(Path(args.ep).absolute()),
    "--workspace",
    str(lab / "demo"),
    "--state-root",
    str(lab / "probe-state"),
    "--session",
    "probe",
    "--",
    "--no-alt-screen",
    "-c",
    "check_for_update_on_startup=false",
    "-c",
    "features.code_mode=false",
    "Run the ask_user_survey tool for bakery-demo.ep and save probe.answers.json.",
]
child = pexpect.spawn(
    cmd[0],
    cmd[1:],
    env=env,
    cwd=str(lab / "demo"),
    encoding="utf8",
    dimensions=(45, 120),
)


class Screen(pyte.Screen):
    def report_device_status(self, mode):
        if mode == 6:
            child.send("\x1b[1;1R")

    def report_device_attributes(self, *a, **k):
        child.send("\x1b[?1;2c")


screen = Screen(120, 45)
stream = pyte.Stream(screen)


def drain(duration=0.2):
    end = time.monotonic() + duration
    while time.monotonic() < end:
        try:
            stream.feed(child.read_nonblocking(size=65536, timeout=0.05))
        except pexpect.TIMEOUT:
            pass
        except pexpect.EOF:
            break
    (lab / "probe-screen.txt").write_text("\n".join(screen.display))


def send(s):
    child.send(s)
    drain(0.3)


def expect(text, timeout=45):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        drain()
        view = "\n".join(screen.display)
        if (
            'Allow the edsl_user_input MCP server to run tool "ask_user_survey"?'
            in view
        ):
            send("\r")  # Approve only the known demo survey tool for this call.
        if text in view:
            return
    raise AssertionError(
        f'Missing {text!r}. Screen saved to {lab / "probe-screen.txt"}'
    )


try:
    expect("Question 1/3")
    send("\x1b")
    expect("Survey actions")
    for key in ["\x1b[B", "\x1b[B", "\x1b[B", "\r"]:
        send(key)  # Back to question; no answer has been submitted.
    expect("Question 1/3")
    send("\r")
    expect("Question 2/3")
    for key in ["\r", "\r", "\x1b[B", "\r"]:
        send(key)
    expect("Question 3/3")
    for key in [
        "\x1b[200~Demo response only: morning pastries.\nCafé seating.\x1b[201~",
        "\r",
    ]:
        send(key)
    expect("Review your answers")
    send("\r")
    expect("Native survey compatibility probe complete.")
    receipt = json.loads((lab / "demo/probe.answers.json").read_text())
    assert receipt["status"] == "answered"
    assert receipt["answers"] == {
        "goal": "Bread, cakes",
        "topics": ["Bread, cakes", "Service"],
        "notes": "Demo response only: morning pastries.\nCafé seating.",
    }
    assert (
        len(requests) == 2
    ), "Expected one tool call followed by the model continuation."
    print(
        "PASS: native choice, boolean selections, multiline text, final review, CLI receipt and tool continuation."
    )
finally:
    child.terminate(force=True)
    server.shutdown()
