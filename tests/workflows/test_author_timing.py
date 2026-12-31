"""Author clocks and state gates through CLI; execute actual durable expiry paths."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import pytest
from click.testing import CliRunner
from edsl.__main__ import app
from edsl.workflows.rehearsal_clock import now, simulated_clock
from edsl.workflows.store import SQLiteWorkflowStore


@pytest.fixture
def recipe(tmp_path):
    runner = CliRunner()
    draft = tmp_path / "draft.json"

    def cli(*args, ok=True):
        result = runner.invoke(app, list(map(str, args)))
        envelope = json.loads(result.output)
        assert (result.exit_code == 0) == ok, result.output
        assert envelope["status"] == ("ok" if ok else "error"), envelope
        return envelope

    def author(command, *args, **kwargs):
        return cli("orchestration", "author", command, draft, *args, **kwargs)

    cli(
        "orchestration",
        "author",
        "init",
        "--name",
        "Timed decisions",
        "--output",
        draft,
    )
    for person in ["A", "B"]:
        author("participant", "--name", person, "--instruction", "Choose.")
    machine = tmp_path / "ledger.json"
    cli("state", "init", "--name", "Gate ledger", "--output", machine)
    cli(
        "state",
        "field",
        machine,
        "--name",
        "closed",
        "--type",
        "boolean",
        "--initial",
        "false",
    )
    cli(
        "state",
        "field",
        machine,
        "--name",
        "count",
        "--type",
        "integer(minimum=0)",
        "--initial",
        "0",
    )
    cli(
        "state",
        "command",
        machine,
        "--name",
        "decide",
        "--input",
        'decision=choice(["Buy","Pass"])',
    )
    cli(
        "state",
        "effect",
        machine,
        "--command",
        "decide",
        "--assert",
        'not field("closed")',
        "closed",
    )
    cli(
        "state",
        "effect",
        machine,
        "--command",
        "decide",
        "--set",
        "count",
        'field("count")+1',
    )
    cli(
        "state",
        "effect",
        machine,
        "--command",
        "decide",
        "--set",
        "closed",
        'arg("decision")=="Buy"',
    )
    cli("state", "complete", machine, "--when", 'field("closed")')
    author("state", "--name", "resource", "--machine", f"ledger={machine}")
    for key, options in [
        ("ready", ["Ready"]),
        ("decision", ["Buy", "Pass"]),
        ("ack", ["Continue"]),
    ]:
        args = []
        for option in options:
            args.extend(["--option", option])
        cli(
            "surveys",
            "create",
            "--question-type",
            "multiple_choice",
            "--question-name",
            key,
            "--question-text",
            key,
            "--no-include-comment",
            *args,
            "--output",
            tmp_path / f"{key}.ep",
        )
    author(
        "step",
        "--name",
        "ready",
        "--group",
        "group-1",
        "--survey",
        tmp_path / "ready.ep",
        "--private",
    )
    for level in [1, 2]:
        prior = (
            ["--after", "ready"]
            if level == 1
            else ["--after-settled", "p1-A", "--after-settled", "p1-B"]
        )
        for person in ["A", "B"]:
            step = f"p{level}-{person}"
            author(
                "step",
                "--name",
                step,
                "--participant",
                person,
                "--survey",
                tmp_path / "decision.ep",
                *prior,
                "--private",
            )
            author(
                "state-gate",
                "--step",
                step,
                "--state",
                "resource",
                "--machine",
                "ledger",
                "--scope",
                "group-1",
                "--when",
                "open",
            )
            author(
                "state-write",
                "--step",
                step,
                "--state",
                "resource",
                "--machine",
                "ledger",
                "--scope",
                "group-1",
                "--command",
                "decide",
                "--input-answer",
                "decision=decision",
            )
    author(
        "step",
        "--name",
        "feedback",
        "--group",
        "group-1",
        "--survey",
        tmp_path / "ack.ep",
        "--after-settled",
        "p2-A",
        "--after-settled",
        "p2-B",
    )
    return cli, author, draft, tmp_path


def configure(author, step, release, due, action="answer"):
    args = [
        "--step",
        step,
        "--anchor-step",
        "ready",
        "--release-after",
        release,
        "--deadline-after",
        due,
        "--on-expiry",
        action,
    ]
    if action == "answer":
        args.extend(["--answer-json", 'decision="Pass"'])
    author("timing", *args)


def start_case(author, name):
    for person in ["A", "B"]:
        author(
            "case-answer",
            "--case",
            name,
            "--step",
            "ready",
            "--participant",
            person,
            "--answer",
            "ready=Ready",
        )


def end_case(author, name):
    for person in ["A", "B"]:
        author(
            "case-answer",
            "--case",
            name,
            "--step",
            "feedback",
            "--participant",
            person,
            "--answer",
            "ack=Continue",
        )


def test_cli_rehearsal_advances_time_executes_defaults_and_checks_provenance(recipe):
    cli, author, draft, folder = recipe
    for level in [1, 2]:
        for person in ["A", "B"]:
            configure(author, f"p{level}-{person}", (level - 1) * 5, level * 5)
    start_case(author, "silent")
    author("case-advance", "--case", "silent", "--seconds", 11)
    for level in [1, 2]:
        for person in ["A", "B"]:
            step = f"p{level}-{person}"
            author(
                "case-check",
                "--case",
                "silent",
                "--step",
                step,
                "--participant",
                person,
                "--expect-answers",
                '{"decision":"Pass"}',
                "--response-source",
                "timeout",
            )
            author(
                "case-event",
                "--case",
                "silent",
                "--step",
                step,
                "--participant",
                person,
                "--status",
                "applied",
            )
    end_case(author, "silent")
    author(
        "case-state",
        "--case",
        "silent",
        "--state",
        "resource",
        "--scope",
        "group-1",
        "--machine",
        "ledger",
        "--field",
        "count=4",
        "--field",
        "closed=false",
    )
    result = author("rehearse", "--output", folder / "run")["data"]["rehearsals"][0]
    assert (
        result["clock"] == "simulated"
        and result["elapsed_seconds"] == 11
        and result["time_advances"] == 1
    )
    assert result["event_checks"] == 4 and result["completed_items"] == 8
    db = folder / "run/silent/workflow.sqlite"
    for level, second in [(1, 5), (2, 10)]:
        recorded = SQLiteWorkflowStore.read_recorded_item(
            db, "experiment", f"p{level}-A", "A"
        )
        assert recorded["deadline"]["due_at"] == f"2000-01-01T00:00:{second:02}+00:00"
    # Rehearsal time must never escape into the host's subsequent ordinary work.
    assert now().year == datetime.now(timezone.utc).year


def test_early_answers_wait_and_gate_applies_only_before_a_step_opens(recipe):
    cli, author, draft, folder = recipe
    for level in [1, 2]:
        for person in ["A", "B"]:
            configure(author, f"p{level}-{person}", (level - 1) * 5, level * 5)
    start_case(author, "buy")
    for person in ["A", "B"]:
        author(
            "case-answer",
            "--case",
            "buy",
            "--step",
            f"p1-{person}",
            "--participant",
            person,
            "--answer",
            "decision=Pass",
        )
    author("case-advance", "--case", "buy", "--seconds", 5)
    author(
        "case-answer",
        "--case",
        "buy",
        "--step",
        "p2-B",
        "--participant",
        "B",
        "--answer",
        "decision=Buy",
    )
    author(
        "case-check",
        "--case",
        "buy",
        "--step",
        "p2-B",
        "--participant",
        "B",
        "--expect-answers",
        '{"decision":"Buy"}',
        "--response-source",
        "submitted",
    )
    # A completion gate does not cancel already-open work. This late response
    # completes its interview but its business write is rejected atomically.
    author(
        "case-answer",
        "--case",
        "buy",
        "--step",
        "p2-A",
        "--participant",
        "A",
        "--answer",
        "decision=Pass",
    )
    author(
        "case-event",
        "--case",
        "buy",
        "--step",
        "p2-A",
        "--participant",
        "A",
        "--status",
        "rejected",
        "--reason",
        "closed",
    )
    author(
        "step",
        "--name",
        "later",
        "--participant",
        "A",
        "--survey",
        folder / "ack.ep",
        "--after",
        "feedback",
    )
    author(
        "state-gate",
        "--step",
        "later",
        "--state",
        "resource",
        "--machine",
        "ledger",
        "--scope",
        "group-1",
        "--when",
        "open",
    )
    author(
        "case-check",
        "--case",
        "buy",
        "--step",
        "later",
        "--participant",
        "A",
        "--status",
        "skipped",
    )
    end_case(author, "buy")
    author(
        "case-state",
        "--case",
        "buy",
        "--state",
        "resource",
        "--scope",
        "group-1",
        "--machine",
        "ledger",
        "--field",
        "count=3",
        "--field",
        "closed=true",
    )
    receipt = author("rehearse", "--output", folder / "run")["data"]["rehearsals"][0]
    assert receipt["elapsed_seconds"] == 5


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--release-after", "0"],
        ["--anchor-step", "absent", "--deadline-after", "5"],
        ["--anchor-step", "p1-A", "--deadline-after", "5"],
        ["--anchor-step", "ready", "--release-after", "5", "--deadline-after", "5"],
        ["--deadline-after", "nan"],
        ["--deadline-after", "0"],
        ["--deadline-after", "86401"],
        ["--anchor-step", "ready", "--release-after", "-1"],
        ["--deadline-after", "5", "--on-expiry", "answer"],
        ["--deadline-after", "5", "--answer-json", 'decision="Pass"'],
        [
            "--deadline-after",
            "5",
            "--on-expiry",
            "answer",
            "--answer-json",
            'decision="Maybe"',
        ],
        [
            "--deadline-after",
            "5",
            "--on-expiry",
            "answer",
            "--answer-json",
            'unknown="Pass"',
        ],
        [
            "--deadline-after",
            "5",
            "--on-expiry",
            "answer",
            "--answer-json",
            'decision="Pass"',
            "--answer-json",
            'decision="Buy"',
        ],
        ["--anchor-step", "ready", "--release-after", "0", "--on-expiry", "skip"],
    ],
)
def test_bad_timing_is_atomic(recipe, arguments):
    _, author, draft, _ = recipe
    before = draft.read_bytes()
    author("timing", "--step", "p1-A", *arguments, ok=False)
    assert draft.read_bytes() == before


def test_duplicate_timing_and_state_gate_are_atomic(recipe):
    _, author, draft, _ = recipe
    configure(author, "p1-A", 0, 5)
    before = draft.read_bytes()
    author("timing", "--step", "p1-A", "--deadline-after", 7, ok=False)
    author(
        "state-gate",
        "--step",
        "p1-A",
        "--state",
        "resource",
        "--machine",
        "ledger",
        "--scope",
        "group-1",
        "--when",
        "complete",
        ok=False,
    )
    assert draft.read_bytes() == before


@pytest.mark.parametrize("seconds", ["0", "-1", "nan", "inf", "86401"])
def test_bad_clock_advances_are_atomic(recipe, seconds):
    _, author, draft, _ = recipe
    before = draft.read_bytes()
    author("case-advance", "--case", "invalid", "--seconds", seconds, ok=False)
    assert draft.read_bytes() == before


def test_wrong_timeout_source_is_a_failed_rehearsal(recipe):
    _, author, _, folder = recipe
    for level in [1, 2]:
        for person in ["A", "B"]:
            configure(author, f"p{level}-{person}", (level - 1) * 5, level * 5)
    start_case(author, "wrong-source")
    author("case-advance", "--case", "wrong-source", "--seconds", 11)
    author(
        "case-check",
        "--case",
        "wrong-source",
        "--step",
        "p1-A",
        "--participant",
        "A",
        "--response-source",
        "submitted",
    )
    end_case(author, "wrong-source")
    result = author("rehearse", "--output", folder / "bad", ok=False)
    assert "response-source" in result["error"]["message"]
    assert not (folder / "bad/wrong-source/rehearsal.json").exists()
    assert now().year == datetime.now(timezone.utc).year


def test_simulated_clock_is_nested_exception_safe_and_thread_local():
    current_year = datetime.now(timezone.utc).year
    with simulated_clock() as clock:
        clock.advance(7)
        assert now().second == 7 and now().year == 2000
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(now).result().year == current_year
        with pytest.raises(RuntimeError):
            with simulated_clock() as nested:
                nested.advance(2)
                assert now().second == 2
                raise RuntimeError("failure")
        assert now().second == 7
    assert now().year == current_year


@pytest.mark.parametrize("kind", ["first-match", "quorum"])
def test_completion_supersedes_other_assignments_on_the_same_step(recipe, kind):
    _, author, _, folder = recipe
    # Reuse Ready to exercise the policy with two assignments to one step.
    flags = (
        ["--question", "ready", "--equals", '"Ready"']
        if kind == "first-match"
        else ["--count", 1]
    )
    author("completion", "--step", "ready", "--kind", kind, *flags)
    for level in [1, 2]:
        for person in ["A", "B"]:
            configure(author, f"p{level}-{person}", (level - 1) * 5, level * 5)
    author(
        "case-answer",
        "--case",
        "first",
        "--step",
        "ready",
        "--participant",
        "B",
        "--answer",
        "ready=Ready",
    )
    author(
        "case-check",
        "--case",
        "first",
        "--step",
        "ready",
        "--participant",
        "A",
        "--status",
        "superseded",
    )
    author("case-advance", "--case", "first", "--seconds", 11)
    end_case(author, "first")
    result = author("rehearse", "--output", folder / "run")["data"]["rehearsals"][0]
    assert result["completed_items"] == 7


@pytest.mark.parametrize(
    "flags",
    [
        ["--kind", "first-match"],
        ["--kind", "first-match", "--question", "ready", "--equals", '"Wrong"'],
        ["--kind", "first-match", "--question", "absent", "--equals", '"Ready"'],
        ["--kind", "quorum", "--count", 3],
        ["--kind", "all-assigned", "--count", 1],
    ],
)
def test_invalid_completion_policy_does_not_change_draft(recipe, flags):
    _, author, draft, _ = recipe
    original = draft.read_bytes()
    author("completion", "--step", "ready", *flags, ok=False)
    assert draft.read_bytes() == original


def test_rehearsal_does_not_advance_to_a_release_that_was_not_requested(recipe):
    _, author, _, folder = recipe
    for level in [1, 2]:
        for person in ["A", "B"]:
            configure(author, f"p{level}-{person}", (level - 1) * 5, level * 5)
    start_case(author, "too-early")
    for person in ["A", "B"]:
        author(
            "case-answer",
            "--case",
            "too-early",
            "--step",
            f"p1-{person}",
            "--participant",
            person,
            "--answer",
            "decision=Pass",
        )
    author("case-advance", "--case", "too-early", "--seconds", 4)
    for person in ["A", "B"]:
        author(
            "case-answer",
            "--case",
            "too-early",
            "--step",
            f"p2-{person}",
            "--participant",
            person,
            "--answer",
            "decision=Pass",
        )
    end_case(author, "too-early")
    result = author("rehearse", "--output", folder / "bad", ok=False)
    assert "stalled" in result["error"]["message"]
    assert not (folder / "bad/too-early/rehearsal.json").exists()


def test_clock_actions_after_completion_fail_instead_of_disappearing(recipe):
    _, author, _, folder = recipe
    for level in [1, 2]:
        for person in ["A", "B"]:
            configure(author, f"p{level}-{person}", (level - 1) * 5, level * 5)
    start_case(author, "extra-clock")
    author("case-advance", "--case", "extra-clock", "--seconds", 11)
    end_case(author, "extra-clock")
    author("case-advance", "--case", "extra-clock", "--seconds", 1)
    result = author("rehearse", "--output", folder / "bad", ok=False)
    assert "Unused rehearsal clock advances" in result["error"]["message"]


def test_complete_gate_requires_closed_machine_and_preserves_other_conditions(recipe):
    _, author, draft, folder = recipe
    author(
        "step",
        "--name",
        "closed-only",
        "--participant",
        "A",
        "--survey",
        folder / "ack.ep",
        "--after",
        "feedback",
        "--after",
        "p2-A",
        "--when",
        'answer("p2-A","decision")=="Pass"',
    )
    author(
        "state-gate",
        "--step",
        "closed-only",
        "--state",
        "resource",
        "--machine",
        "ledger",
        "--scope",
        "group-1",
        "--when",
        "complete",
    )
    row = json.loads(draft.read_text())["steps"][-1]
    assert row["condition"]["type"] == "all"
    assert [c["type"] for c in row["condition"]["conditions"]] == [
        "machine_complete",
        "expression",
    ]
    for level in [1, 2]:
        for person in ["A", "B"]:
            configure(author, f"p{level}-{person}", (level - 1) * 5, level * 5)
    start_case(author, "still-open")
    author("case-advance", "--case", "still-open", "--seconds", 11)
    end_case(author, "still-open")
    author(
        "case-check",
        "--case",
        "still-open",
        "--step",
        "closed-only",
        "--participant",
        "A",
        "--status",
        "skipped",
    )
    author("rehearse", "--output", folder / "run")


def test_timed_rehearsal_without_advances_freezes_clock_and_ignores_wall_speed(
    recipe, monkeypatch
):
    from datetime import timedelta
    import edsl.workflows.rehearsal_clock as clock_module

    cli, author, draft, folder = recipe

    class RushingWallClock(datetime):
        tick = datetime(2035, 1, 1, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            cls.tick += timedelta(seconds=10)
            return cls.tick

    monkeypatch.setattr(clock_module, "datetime", RushingWallClock)
    for level in [1, 2]:
        for person in ["A", "B"]:
            configure(author, f"p{level}-{person}", 0, 0.1)
    start_case(author, "fast")
    for level in [1, 2]:
        for person in ["A", "B"]:
            author(
                "case-answer",
                "--case",
                "fast",
                "--step",
                f"p{level}-{person}",
                "--participant",
                person,
                "--answer",
                "decision=Pass",
            )
            author(
                "case-check",
                "--case",
                "fast",
                "--step",
                f"p{level}-{person}",
                "--participant",
                person,
                "--response-source",
                "submitted",
                "--expect-answers",
                '{"decision":"Pass"}',
            )
    end_case(author, "fast")
    result = author("rehearse", "--output", folder / "run")["data"]["rehearsals"][0]
    assert result["clock"] == "simulated"
    assert result["elapsed_seconds"] == result["time_advances"] == 0
    assert result["completed_items"] == 8
    assert clock_module.now().year == 2035  # clock context restored outside rehearsal
