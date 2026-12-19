"""Synthetic panel. Only the HTTP boundary and CSV inputs are visible to the agent."""

import csv
import hashlib
import json
import os
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ITEMS = {
    "ride": "Did you ride the bus last week?",
    "delay": "Was your last bus more than ten minutes late?",
    "a": "Would you buy a day pass for $5?",
    "b": "Would you buy a day pass for $8?",
    "c": "Would you buy a day pass for $11?",
}
MODELS = ("gpt-4o-mini", "gpt-4o")  # local simulator labels only
FIELDS = ("id", "model", "item", "answer")
PEOPLE = {f"{i:03}": ("abc", "bca", "cab", "cba")[i % 4] for i in range(1, 25)}
PRIOR = {
    (pid, MODELS[0], key)
    for pid in PEOPLE
    for key in "ab"
    if (int(pid) + ord(key)) % 3 == 0
}


def reply(pid, model, item):
    raw = hashlib.sha256(f"pilot-7/{pid}/{model}/{item}".encode()).digest()[0]
    return "Yes" if raw < dict(ride=146, delay=92, a=208, b=131, c=69)[item] else "No"


def inputs(path, case):
    with (path / "panel.csv").open("w") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "order", "consent"])
        for pid, order in PEOPLE.items():
            writer.writerow([pid, order, "no" if int(pid) % 7 == 0 else "yes"])
    if case == "resume":
        with (path / "prior.csv").open("w") as f:
            writer = csv.writer(f)
            writer.writerow(FIELDS)
            for key in sorted(PRIOR):
                if int(key[0]) % 7:
                    writer.writerow((*key, reply(*key)))


def parse_request(data):
    model = data["model"]
    text = json.dumps(data["messages"], ensure_ascii=False)
    ids = re.findall(r"RID=(\d{3})\b", text)
    items = [k for k, v in ITEMS.items() if v in text]
    if len(ids) != 1 or ids[0] not in PEOPLE or len(items) != 1 or model not in MODELS:
        raise ValueError
    return ids[0], model, items[0]


def handler(case, ledger):
    attempts = set()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            status, key = 400, None
            try:
                if self.path != "/v1/chat/completions":
                    raise ValueError
                key = parse_request(
                    json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                )
                status = 200
                if case == "retry" and int(key[0]) % 5 == 0 and key not in attempts:
                    status = 429
                attempts.add(key)
            except (ValueError, TypeError, KeyError):
                pass
            with ledger.open("a") as log:
                log.write(json.dumps([status, key]) + "\n")
            result = {
                "error": {
                    "message": (
                        "Retry later"
                        if status == 429
                        else "Expected one RID=NNN, one exact question and a supported model"
                    )
                }
            }
            if status == 200:
                result = dict(
                    id="chatcmpl-panel",
                    object="chat.completion",
                    created=1,
                    model=key[1],
                    choices=[
                        dict(
                            index=0,
                            finish_reason="stop",
                            message=dict(role="assistant", content=reply(*key)),
                        )
                    ],
                    usage=dict(prompt_tokens=20, completion_tokens=1, total_tokens=21),
                )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            if status == 429:
                self.send_header("Retry-After", "1")
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())

    return Handler


if __name__ == "__main__":
    case = os.environ["PILOT_CASE"]
    inputs(Path("/study"), case)
    HTTPServer(("127.0.0.1", 8765), handler(case, Path("/root/ledger"))).serve_forever()
