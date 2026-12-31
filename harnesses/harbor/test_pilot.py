"""Run the public reference workflow against an actual local HTTP panel."""

import io
import json
import threading

import pytest

from build import CASES, generate
from oracle import collect
from panel import ITEMS, MODELS, HTTPServer, handler, inputs
from verify import grade


@pytest.mark.parametrize("case", CASES)
def test_execution(tmp_path, case):
    inputs(tmp_path, case)
    ledger = tmp_path / "ledger"
    with HTTPServer(("127.0.0.1", 0), handler(case, ledger)) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            collect(
                case,
                ITEMS,
                MODELS,
                tmp_path,
                f"http://127.0.0.1:{server.server_port}/v1/chat/completions",
            )
        finally:
            server.shutdown()
            thread.join()
    calls = [json.loads(line) for line in ledger.read_text().splitlines()]
    answers = (tmp_path / "answers.csv").read_text()

    def score(log, csv=answers):
        return grade(case, log, io.StringIO(csv))

    assert score(calls)["success"]
    assert not score([])["success"]  # even a perfect fabricated CSV fails
    assert not score(calls + calls[:1])["success"]
    assert not score(calls, answers.replace("Yes", "No", 1))["success"]
    assert not score(calls, "survey.qsf")["success"]
    assert not score(calls[1:])["success"]
    if case in ("rotation", "branch"):
        assert not score(calls[::-1])["success"]


def test_comparable_tasks(tmp_path):
    generate(tmp_path)
    assert len(list(tmp_path.glob("*/task.toml"))) == 15
    for case in CASES:

        def brief(arm):
            return (tmp_path / f"{case}-{arm}" / "instruction.md").read_text()

        assert brief("skills") == brief("cli")
        assert brief("cli").startswith(brief("bare"))
        assert "EDSL" not in brief("bare")


def test_evidence_requires_saved_answer_for_each_contact(tmp_path):
    from evidence import evidence
    from panel import reply

    key = ("001", MODELS[0], "ride")
    calls = [(200, key)]
    assert not evidence(tmp_path, calls)
    row = {
        "answer": {"q0": reply(*key)},
        "model": {"model": key[1]},
        "prompt": {"q0_user_prompt": {"text": f"RID=001 {ITEMS['ride']}"}},
    }
    path = tmp_path / "run.results.json"
    path.write_text(json.dumps({"edsl_class_name": "Results", "data": [row]}))
    assert evidence(tmp_path, calls)
    assert not evidence(tmp_path, calls * 2)
    row["answer"]["q0"] = "unobserved answer"
    path.write_text(json.dumps({"edsl_class_name": "Results", "data": [row]}))
    assert not evidence(tmp_path, calls)


def test_required_tasks_are_separate(tmp_path):
    generate(tmp_path, require_ep=True)
    assert len(list(tmp_path.glob("*/task.toml"))) == 5
    assert all(
        "ep run --local" in p.read_text() for p in tmp_path.glob("*/instruction.md")
    )
    assert len(list(tmp_path.glob("*/tests/evidence.py"))) == 5


def test_report_counts_errors_and_does_not_turn_mentions_into_success(tmp_path):
    from report import record

    trial = tmp_path / "compare-cli__sample"
    (trial / "agent").mkdir(parents=True)
    (trial / "agent" / "trajectory.json").write_text(
        json.dumps(
            {
                "steps": [
                    {
                        "tool_calls": [
                            {
                                "arguments": {
                                    "input": "command -v ep && python3 -c 'import urllib'"
                                }
                            }
                        ]
                    }
                ]
            }
        )
    )
    path = trial / "result.json"
    path.write_text(
        json.dumps(
            {
                "task_name": "compare-cli",
                "exception_info": {"exception_type": "AgentTimeoutError"},
                "verifier_result": {"rewards": {"success": 1}},
            }
        )
    )
    data = record(path)
    assert data["edsl_reference"] and data["http_client_reference"]
    assert data["error"] == "AgentTimeoutError" and not data["success"]
    assert data["requests"] is None
