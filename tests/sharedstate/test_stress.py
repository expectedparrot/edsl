"""Offline sharing and seeded cooperative schedules, without remote services."""

import json
import re

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.sharedstate.explorer import Explorer
from edsl.sharedstate.standalone import offline_html
from edsl.sharedstate.stress import stress_test


def recording(html):
    assert 'src="app.js"' not in html
    assert 'href="style.css"' not in html
    return json.loads(
        re.search(
            r'<script type="application/json" id="recording">(.*?)</script>', html
        ).group(1)
    )


def test_portable_choices_and_orders(tmp_path):
    path = tmp_path / "demo.html"
    result = CliRunner().invoke(
        app,
        ["state", "explore", "--example", "parallel_booking", "--output", str(path)],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["mode"] == "offline"
    variants = recording(path.read_text())["variants"]
    assert len(variants) == 18
    for v in variants:
        holds = [x for x in v["events"] if x["label"] == "hold"]
        assert holds[0]["person"] == v["leader"]
        assert (holds[1]["status"] == "rejected") == (
            v["choices"][0] == v["choices"][1]
        )


def test_offline_escaping_and_partial_paths(tmp_path):
    source = Explorer.example("appointment_booking")
    person = source.people[0]
    injected = "</script><script>alert(1)</script>"
    person["traits"].update(respondent_id=injected, private_note="unrelated_trait")
    html = offline_html(source)
    assert injected not in html and "unrelated_trait" not in html
    assert recording(html)["info"]["people"][0]["traits"]["respondent_id"] == injected
    with pytest.raises(ValueError, match="Supply answers"):
        source.survey.explore(people=[person], output=tmp_path / "partial.html")


def test_parallel_schedule_is_seeded_and_respects_concurrency(tmp_path):
    model = Explorer.example("appointment_booking")
    path = tmp_path / "report.html"
    report = stress_test(
        model,
        simulations=4,
        seed=0,
        concurrency=2,
        output=path,
        require_no_rejections=True,
    )
    assert (
        report["failed"] > 0
        and report["checks"]["unique_active_bookings"]["passed"] == 4
    )
    runs = recording(path.read_text())["runs"]
    assert len(runs) == report["failed"]
    for run in runs:
        failed = run["events"][run["position"]]
        assert failed["reason"] == "slot_unavailable"
        assert failed["before"] == failed["state"]
        assert failed["inputs"]["slot"] in failed["view"]["options"]
        versions = [e["version"] for e in run["events"]]
        assert versions == sorted(versions)
    replay = tmp_path / "same.html"
    stress_test(
        model,
        simulations=1,
        seed=runs[0]["seed"],
        concurrency=2,
        output=replay,
        require_no_rejections=True,
    )
    assert recording(replay.read_text())["runs"][0] == runs[0]
    serial = stress_test(
        model, simulations=2, concurrency=1, require_no_rejections=True
    )
    assert serial["passed"] == 2 and not serial["rejections"]


@pytest.mark.parametrize(
    "name,check",
    [
        ("parallel_market", "stock_conserved"),
        ("parallel_quota", "group_limits"),
        ("second_price_auction", "nonnegative_balances"),
    ],
)
def test_named_checks(name, check):
    result = stress_test(Explorer.example(name), simulations=2)
    assert result["checks"][check]["passed"] == 2


def test_python_predicate_and_missing_input():
    source = Explorer.example("crowdfunding")
    people = [dict(p, answers={"pledge": p["traits"]["amount"]}) for p in source.people]
    report = source.survey.stress_test(
        people=people,
        simulations=2,
        respondents=3,
        invariants={"cap": lambda e: e["state"]["total"] < 50},
    )
    assert report["checks"]["cap"]["failed"] == 2
    with pytest.raises(ValueError, match="Supply an answer"):
        source.survey.stress_test(people=source.people, simulations=1)
    with pytest.raises(ValueError, match="positive"):
        stress_test(source, concurrency=0)


def test_failed_check_cli_preserves_replay(tmp_path):
    path = tmp_path / "failure.html"
    result = CliRunner().invoke(
        app,
        [
            "state",
            "stress-test",
            "--example",
            "parallel_booking",
            "--seed",
            "1",
            "--simulations",
            "1",
            "--require-no-rejections",
            "--output",
            str(path),
        ],
    )
    assert result.exit_code == 5, result.output
    err = json.loads(result.output)["error"]
    assert err["code"] == "INVARIANT_FAILURE"
    assert err["details"][0]["failed"] == 1
    assert recording(path.read_text())["runs"][0]["seed"] == 1
