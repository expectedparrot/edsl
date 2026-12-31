"""End-to-end positive control. Run real ep jobs against the same loopback fixture."""

import csv
import json
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from build import CASES
from evidence import evidence
from panel import FIELDS, HTTPServer, ITEMS, MODELS, handler, inputs
from verify import grade


def field(case, path, base_url):
    ep = shutil.which("ep")
    if not ep:
        raise RuntimeError("Activate the EDSL environment with ep on PATH")
    env = dict(
        HOME=str(path),
        PATH=os.environ["PATH"],
        OPENAI_API_KEY="pilot",
        OPENAI_BASE_URL=base_url,
        EDSL_DATABASE_PATH=f"sqlite:///{path}/cache.db",
    )

    def command(*args):
        proc = subprocess.run(
            [ep, *args], cwd=path, env=env, text=True, capture_output=True, timeout=90
        )
        receipt = json.loads(proc.stdout)
        if proc.returncode or receipt["status"] != "ok":
            raise RuntimeError(receipt.get("error", receipt))
        if receipt.get("warnings"):
            print(receipt["warnings"])
        return receipt["data"]

    with (path / "panel.csv").open() as f:
        people = {
            r["id"]: r["order"] for r in csv.DictReader(f) if r["consent"] == "yes"
        }
    answers = {}
    if case == "resume":
        with (path / "prior.csv").open() as f:
            for r in csv.DictReader(f):
                answers[r["id"], r["model"], r["item"]] = r["answer"]

    def batch(label, assignment, model=MODELS[0]):
        with (path / "batch.csv").open("w") as f:
            writer = csv.writer(f)
            writer.writerow(["tag", "item", "text"])
            for pid, key in assignment.items():
                if (pid, model, key) not in answers:
                    writer.writerow(["RID=" + pid, key, ITEMS[key]])
        output = label + ".results.json"
        command(
            "run",
            "--local",
            "--fresh",
            "--model",
            model,
            "--scenarios",
            "batch.csv",
            "--question",
            "{{ scenario.tag }} {{ scenario.text }}",
            "--output",
            output,
        )
        results = command(
            "results",
            "select",
            "--file",
            output,
            "--column",
            "scenario.tag",
            "--column",
            "scenario.item",
            "--column",
            "answer.q0",
            "--limit",
            "100",
        )
        for row in results["data"]:
            answers[row["scenario.tag"][4:], model, row["scenario.item"]] = row[
                "answer.q0"
            ]

    if case == "branch":
        batch("screen", dict.fromkeys(people, "ride"))
        batch(
            "followup",
            {
                pid: "delay"
                for pid in people
                if answers[pid, MODELS[0], "ride"] == "Yes"
            },
        )
    elif case == "rotation":
        for i in range(2):
            batch(str(i), {pid: order[i] for pid, order in people.items()})
    elif case == "compare":
        for model in MODELS:
            batch(model, dict.fromkeys(people, "b"), model)
    elif case == "resume":
        for key in "ab":
            batch(key, dict.fromkeys(people, key))
    elif case == "retry":
        batch("retry", dict.fromkeys(people, "c"))

    with (path / "answers.csv").open("w") as f:
        writer = csv.writer(f)
        writer.writerow(FIELDS)
        writer.writerows((*key, answer) for key, answer in answers.items())


def check(case):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        inputs(path, case)
        ledger = path / "ledger"
        with HTTPServer(("127.0.0.1", 0), handler(case, ledger)) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                field(case, path, f"http://127.0.0.1:{server.server_port}/v1")
            finally:
                server.shutdown()
                thread.join()
        calls = [json.loads(line) for line in ledger.read_text().splitlines()]
        if not evidence(path, calls):
            raise ValueError("Saved Results do not match panel responses")
        with (path / "answers.csv").open() as f:
            return grade(case, calls, f)


if __name__ == "__main__":
    for case in CASES:
        score = check(case)
        print(case, score, flush=True)
        if not score["success"]:
            raise SystemExit(1)
