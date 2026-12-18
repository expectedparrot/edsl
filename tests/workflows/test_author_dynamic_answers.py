"""Case construction defers rendered menus, not validation at submission time."""

import json

import click
from click.testing import CliRunner
import pytest

from edsl import (
    QuestionMatrix,
    QuestionMultipleChoice,
    QuestionNumerical,
    QuestionRank,
    Survey,
)
from edsl.cli_commands.orchestration_author import register_author_commands


@pytest.fixture
def author(tmp_path):
    group = click.Group()
    register_author_commands(group)
    runner = CliRunner()

    def call(*args, ok=True):
        result = runner.invoke(group, ["author", *map(str, args)])
        envelope = json.loads(result.output)
        assert (result.exit_code == 0) == ok, result.output
        assert envelope["status"] == ("ok" if ok else "error")
        return envelope

    def build(questions):
        draft = tmp_path / "draft.json"
        path = tmp_path / "survey.json"
        path.write_text(json.dumps(Survey(questions).to_dict()))
        call("init", "--name", "Dynamic menu", "--output", draft)
        call(
            "participant",
            draft,
            "--name",
            "P1",
            "--instruction",
            "Use the displayed menu.",
            "--trait",
            'menu=["A","B"]',
            "--trait",
            'rows=["Price","Quality"]',
            "--trait",
            'chosen="A"',
        )
        call(
            "step",
            draft,
            "--name",
            "choose",
            "--participant",
            "P1",
            "--survey",
            path,
            "--private",
        )
        return draft

    return call, build


@pytest.mark.parametrize("kind", ["menu", "option-text", "rank", "matrix-rows"])
def test_dynamic_case_uses_rendered_response_contract(author, tmp_path, kind):
    call, build = author
    common = dict(
        question_name="choice", question_text="Choose.", include_comment=False
    )
    if kind == "rank":
        question = QuestionRank(
            **common,
            question_options="{{ participant.menu }}",
            num_selections=2,
            use_code=False
        )
        answer, invalid = ["B", "A"], ["B", "B"]
    elif kind == "matrix-rows":
        question = QuestionMatrix(
            **common,
            question_items="{{ participant.rows }}",
            question_options=["Yes", "No"]
        )
        answer, invalid = {"Price": "Yes", "Quality": "No"}, {"Price": "Yes"}
    else:
        question = QuestionMultipleChoice(
            **common,
            question_options=(
                "{{ participant.menu }}"
                if kind == "menu"
                else ["{{ participant.chosen }}", "B"]
            ),
            use_code=False
        )
        answer, invalid = "A", "Unknown"
    draft = build([question])
    receipt = call(
        "case-answer",
        draft,
        "--case",
        "valid",
        "--step",
        "choose",
        "--participant",
        "P1",
        "--answer-json",
        "choice=" + json.dumps(answer),
    )
    assert receipt["data"]["answer_validation"]["deferred_questions"] == ["choice"]
    call(
        "case-reject",
        draft,
        "--case",
        "valid",
        "--step",
        "choose",
        "--participant",
        "P1",
        "--answers",
        json.dumps({"choice": invalid}),
    )
    result = call("rehearse", draft, "--output", tmp_path / "valid-run")
    assert result["data"]["rehearsals"][0]["rejected_responses"] == 1
    # A stored case answer is not proof of a valid response. Even if construction
    # accepts an unresolved value, replay must reject it against the actual menu.
    call(
        "case-answer",
        draft,
        "--case",
        "invalid",
        "--step",
        "choose",
        "--participant",
        "P1",
        "--answer-json",
        "choice=" + json.dumps(invalid),
    )
    call("rehearse", draft, "--output", tmp_path / "invalid-run", ok=False)


def test_dynamic_question_does_not_defer_static_bounds(author):
    call, build = author
    draft = build(
        [
            QuestionMultipleChoice(
                question_name="choice",
                question_text="Choose.",
                question_options="{{ participant.menu }}",
                use_code=False,
            ),
            QuestionNumerical(
                question_name="amount",
                question_text="Amount.",
                min_value=0,
                max_value=3,
            ),
        ]
    )
    before = draft.read_bytes()
    call(
        "case-answer",
        draft,
        "--case",
        "bad",
        "--step",
        "choose",
        "--participant",
        "P1",
        "--answer",
        "choice=A",
        "--answer-json",
        "amount=4",
        ok=False,
    )
    assert draft.read_bytes() == before
    receipt = call(
        "case-answer",
        draft,
        "--case",
        "valid",
        "--step",
        "choose",
        "--participant",
        "P1",
        "--answer",
        "choice=A",
        "--answer-json",
        "amount=3",
    )
    assert receipt["data"]["answer_validation"] == {
        "deferred_questions": ["choice"],
        "validated_questions": ["amount"],
    }


def test_deferred_answer_must_still_be_finite_serializable_data(author):
    call, build = author
    draft = build(
        [
            QuestionMultipleChoice(
                question_name="choice",
                question_text="Choose.",
                question_options="{{ participant.menu }}",
                use_code=False,
            )
        ]
    )
    before = draft.read_bytes()
    call(
        "case-answer",
        draft,
        "--case",
        "bad",
        "--step",
        "choose",
        "--participant",
        "P1",
        "--answer-json",
        "choice=NaN",
        ok=False,
    )
    assert draft.read_bytes() == before
