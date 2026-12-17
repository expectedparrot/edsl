import csv
import json

import pytest
from click.testing import CliRunner

from edsl import Results
from edsl.__main__ import app


@pytest.fixture
def responses(tmp_path):
    data = Results.example().to_dict()
    original = data["data"][0]
    records = []
    for code, group, status in [
        ("A", "rider", "complete"),
        ("B", "rider", "complete"),
        ("C", "rider", "complete"),
        ("D", "rider", "complete"),
        ("A", "rider", "complete"),
        ("P", "rider", "in_progress"),
        ("S", "staff", "complete"),
    ]:
        agent = {
            **original["agent"],
            "traits": {
                "response_uuid": code,
                "response_status": status,
                "group": group,
            },
        }
        records.append({**original, "agent": agent})
    data["data"] = records
    path = tmp_path / "responses.ep"
    Results.from_dict(data).git.save(path, sync_coop=False)
    return path


def event(response, id, **fields):
    return {
        "response_uuid": response,
        "id": id,
        "log_session_uuid": "page1",
        "session_state": "complete",
        "question_name": "route",
        "event_name": "opened",
        **fields,
    }


def write(path, events):
    path.write_text("".join(json.dumps(row) + "\n" for row in events))
    return path


def run(path, *flags, code=0):
    result = CliRunner().invoke(
        app,
        [
            "results",
            "event-summary",
            str(path),
            "--event",
            "opened",
            "--question",
            "route",
            *map(str, flags),
        ],
    )
    assert result.exit_code == code, (result.output, result.exception)
    return json.loads(result.stdout)


def test_overlapping_downloads_and_repeated_responses(responses, tmp_path):
    first = event("A", "1", session_state="truncated")
    early = write(
        tmp_path / "early.jsonl",
        [
            first,
            event("B", "4", question_name="different"),
            event("C", "5", event_name="other"),
            event("S", "6"),
            event("P", "7"),
            event("B", "8", is_preview=True),
            event("B", "9", family="interaction"),
        ],
    )
    late = write(
        tmp_path / "late.ndjson",
        [
            first,
            event("A", "2"),
            event(
                "C",
                "10",
                log_session_uuid="page2",
                session_state="unknown",
                question_name="elsewhere",
            ),
        ],
    )
    path = tmp_path / "subdir" / "report.csv"
    args = ["--filter", "agent.group == 'rider'", "--events", early, "--events", late]
    data = run(responses, *args, "-o", path)["data"]
    assert data["eligible_responses"] == 4
    assert data["observed_fraction"] == 0.25
    assert (
        data["distinct_events"],
        data["observed"],
        data["no_recorded_event"],
        data["inconclusive"],
    ) == (2, 1, 1, 2)
    with path.open(newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["response_uuid", "event_count", "finding"],
            ["A", "2", "observed"],
            ["B", "0", "no_recorded_event"],
            ["C", "0", "inconclusive"],
            ["D", "0", "inconclusive"],
        ]
    partial = run(responses, *args, "--include-partial")["data"]
    assert partial["eligible_responses"] == 5 and partial["observed"] == 2


def test_empty_log_and_empty_cohort(responses, tmp_path):
    empty = write(tmp_path / "empty.jsonl", [])
    all_rows = run(responses, "--events", empty)["data"]
    assert all_rows["inconclusive"] == all_rows["eligible_responses"] == 5
    out = tmp_path / "empty.csv"
    report = run(
        responses, "--filter", "agent.group == 'other'", "--events", empty, "-o", out
    )["data"]
    assert report["eligible_responses"] == 0 and report["observed_fraction"] is None
    assert out.read_text() == "response_uuid,event_count,finding\n"


@pytest.mark.parametrize("bad_line", ["{", "[]", '{"response_uuid":"A"}'])
def test_malformed_late_record_leaves_existing_report(responses, tmp_path, bad_line):
    path = write(tmp_path / "events.jsonl", [event("A", "1")])
    with path.open("a") as stream:
        stream.write(bad_line)
    dest = tmp_path / "report.csv"
    dest.write_text("previous")
    error = run(responses, "--events", path, "-o", dest, code=5)["error"]
    assert str(path) in error["message"] and "line 2" in error["message"]
    assert dest.read_text() == "previous"


def test_incomplete_metadata_and_aliases(responses, tmp_path):
    rows = [
        event("A", "1", session_state=None, event_name="other"),
        event("B", "2", log_session_uuid=None, event_name="other"),
    ]
    path = write(tmp_path / "events.jsonl", rows)
    report = run(responses, "--events", path)["data"]
    assert report["inconclusive"] == 5
    for source in (responses, path):
        alias = tmp_path / "alias.csv"
        alias.symlink_to(source)
        before = source.read_bytes()
        assert (
            run(responses, "--events", path, "-o", alias, code=2)["status"] == "error"
        )
        assert source.read_bytes() == before
        alias.unlink()


def test_non_human_results_and_invalid_filter(responses, tmp_path):
    simulated = tmp_path / "simulated.ep"
    Results.example().git.save(simulated, sync_coop=False)
    path = write(tmp_path / "events.jsonl", [])
    assert (
        "response_uuid" in run(simulated, "--events", path, code=5)["error"]["message"]
    )
    assert (
        run(responses, "--events", path, "--filter", "agent.group = 'rider'", code=5)[
            "status"
        ]
        == "error"
    )
