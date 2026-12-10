"""CLI assertions test the frozen own-history sequence, including empty recall."""

import json
import pytest
from click.testing import CliRunner
from edsl.__main__ import app
from edsl import QuestionNumerical, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.workflows.templates import history_equal


@pytest.fixture
def recipe(tmp_path):
    runner = CliRunner()
    draft = tmp_path / "draft.json"

    def call(*args, ok=True):
        result = runner.invoke(app, ["orchestration", "author", *map(str, args)])
        envelope = json.loads(result.output)
        assert (result.exit_code == 0) == ok, result.output
        assert envelope["status"] == ("ok" if ok else "error")
        return envelope

    call("init", "--name", "Own recall", "--output", draft)
    for person in ["A", "B"]:
        call("participant", draft, "--name", person, "--instruction", "Answer.")
    first = tmp_path / "first.json"
    first.write_text(
        json.dumps(
            Survey(
                [
                    QuestionNumerical(
                        question_name="amount", question_text="Enter amount."
                    ),
                    QuestionFreeText(question_name="note", question_text="Your note."),
                ]
            ).to_dict()
        )
    )
    next_survey = tmp_path / "next.json"
    next_survey.write_text(
        json.dumps(
            Survey(
                [
                    QuestionMultipleChoice(
                        question_name="ack",
                        question_text="Continue.",
                        question_options=["OK"],
                    )
                ]
            ).to_dict()
        )
    )
    call(
        "step",
        draft,
        "--name",
        "first",
        "--group",
        "group-1",
        "--survey",
        first,
        "--private",
    )
    call(
        "step",
        draft,
        "--name",
        "next",
        "--group",
        "group-1",
        "--survey",
        next_survey,
        "--after",
        "first",
        "--history",
        "first:amount",
        "--history",
        "first:note",
    )
    call(
        "step",
        draft,
        "--name",
        "a-only",
        "--participant",
        "A",
        "--survey",
        next_survey,
        "--after",
        "next",
    )
    for person, amount, note in [("A", 1, "{{ literal }}"), ("B", 2, "private B")]:
        call(
            "case-answer",
            draft,
            "--case",
            "own",
            "--step",
            "first",
            "--participant",
            person,
            "--answer-json",
            f"amount={amount}",
            "--answer",
            f"note={note}",
        )
        call(
            "case-answer",
            draft,
            "--case",
            "own",
            "--step",
            "next",
            "--participant",
            person,
            "--answer",
            "ack=OK",
        )
    call(
        "case-answer",
        draft,
        "--case",
        "own",
        "--step",
        "a-only",
        "--participant",
        "A",
        "--answer",
        "ack=OK",
    )
    return call, draft, tmp_path


def test_exact_own_history_and_empty_projection(recipe):
    call, draft, tmp_path = recipe
    for person, amount, note in [
        ("A", "1.0", '"{{ literal }}"'),
        ("B", "2", '"private B"'),
    ]:
        call(
            "case-history",
            draft,
            "--case",
            "own",
            "--step",
            "first",
            "--participant",
            person,
            "--empty",
        )
        call(
            "case-history",
            draft,
            "--case",
            "own",
            "--step",
            "next",
            "--participant",
            person,
            "--entry",
            "first",
            "amount",
            amount,
            "--entry",
            "first",
            "note",
            note,
        )
    result = call("rehearse", draft, "--output", tmp_path / "run")
    assert result["data"]["rehearsals"][0]["history_checks"] == 4


@pytest.mark.parametrize(
    "flags",
    [
        ["--empty"],
        ["--entry", "first", "amount", "1"],  # Unlisted note is also an error.
        [
            "--entry",
            "first",
            "amount",
            "2",
            "--entry",
            "first",
            "note",
            '"{{ literal }}"',
        ],
        [
            "--entry",
            "first",
            "note",
            '"{{ literal }}"',
            "--entry",
            "first",
            "amount",
            "1",
        ],
        [
            "--entry",
            "first",
            "amount",
            "true",
            "--entry",
            "first",
            "note",
            '"{{ literal }}"',
        ],
    ],
)
def test_mismatching_history_fails_rehearsal(recipe, flags):
    call, draft, tmp_path = recipe
    call(
        "case-history",
        draft,
        "--case",
        "own",
        "--step",
        "next",
        "--participant",
        "A",
        *flags,
    )
    result = call("rehearse", draft, "--output", tmp_path / "bad-run", ok=False)
    assert "Incorrect opened history next/A" in result["error"]["message"]


@pytest.mark.parametrize(
    "step,person,flags",
    [
        ("next", "A", []),
        ("next", "A", ["--empty", "--entry", "first", "amount", "1"]),
        ("next", "A", ["--entry", "first", "amount", "NaN"]),
        ("next", "A", ["--entry", "first", "missing", "1"]),
        ("first", "A", ["--entry", "next", "ack", '"OK"']),
        (
            "next",
            "A",
            ["--entry", "first", "amount", "1", "--entry", "first", "amount", "1"],
        ),
        ("next", "B", ["--entry", "a-only", "ack", '"OK"']),
        ("a-only", "B", ["--empty"]),
    ],
)
def test_invalid_history_specification_is_atomic(recipe, step, person, flags):
    call, draft, _ = recipe
    before = draft.read_bytes()
    call(
        "case-history",
        draft,
        "--case",
        "own",
        "--step",
        step,
        "--participant",
        person,
        *flags,
        ok=False,
    )
    assert draft.read_bytes() == before


def test_duplicate_history_check_is_atomic(recipe):
    call, draft, _ = recipe
    args = [
        "case-history",
        draft,
        "--case",
        "own",
        "--step",
        "first",
        "--participant",
        "A",
        "--empty",
    ]
    call(*args)
    before = draft.read_bytes()
    call(*args, ok=False)
    assert draft.read_bytes() == before


def test_history_numeric_equality_does_not_alias_boolean_answers():
    assert history_equal({"allocations": [1, 2.0]}, {"allocations": [1.0, 2]})
    assert not history_equal({"allocations": [1]}, {"allocations": [True]})


def test_skipped_target_cannot_satisfy_empty_history_expectation(recipe):
    call, draft, tmp_path = recipe
    call(
        "step",
        draft,
        "--name",
        "skip",
        "--participant",
        "A",
        "--survey",
        tmp_path / "next.json",
        "--after",
        "a-only",
        "--when",
        "false",
    )
    call(
        "case-history",
        draft,
        "--case",
        "own",
        "--step",
        "skip",
        "--participant",
        "A",
        "--empty",
    )
    result = call("rehearse", draft, "--output", tmp_path / "skip-run", ok=False)
    assert "History target did not complete: skip/A" in result["error"]["message"]
