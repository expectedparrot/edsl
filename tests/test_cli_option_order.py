import json

import pytest
from click.testing import CliRunner

from edsl import Jobs, QuestionMultipleChoice, Survey
from edsl.__main__ import app


def ballot():
    choices = {
        "fare": ["Weekly", "Monthly", "Standard"],
        "alert": ["SMS", "Email", "App"],
        "local": "{{ scenario.offers }}",
        "valid": ["Pass", "Credit", "None"],
        "fixed": ["Rarely", "Often"],
    }
    return Survey(
        [
            QuestionMultipleChoice(
                question_name=k, question_text="Choose.", question_options=v
            )
            for k, v in choices.items()
        ],
        questions_to_randomize=["fare", "alert", "local", "valid"],
        options_to_pin={
            "fare": ["Old fare"],
            "alert": ["SMS", "Email"],
            "local": ["None"],
            "valid": ["None"],
            "fixed": ["Often"],
            "retired": ["None"],
        },
    )


@pytest.mark.parametrize("source", ["survey", "job", "show"])
def test_existing_packages_report_ineffective_order_and_deferred_choices(
    tmp_path, source
):
    survey = ballot()
    path = tmp_path / "study.ep"
    (Jobs(survey=survey) if source == "job" else survey).git.save(path, sync_coop=False)
    before = path.read_bytes()
    args = (
        ["surveys", "show", str(path)]
        if source == "show"
        else ["validate", "--file", str(path)]
    )
    reply = CliRunner().invoke(app, args)
    assert reply.exit_code == 0, reply.output
    data = json.loads(reply.output)
    assert {(w["code"], w["question"]) for w in data["warnings"]} == {
        ("INACTIVE_OPTION_PINS", "retired"),
        ("INACTIVE_OPTION_PINS", "fixed"),
        ("UNKNOWN_PINNED_OPTION", "fare"),
        ("INEFFECTIVE_OPTION_SHUFFLE", "alert"),
    }
    assert data["data"]["option_order_check"] == {
        "fixed_question_count": 3,
        "verified_fixed_shuffles": [
            {
                "question": "valid",
                "movable_count": 2,
                "pinned_slots": [{"value": "None", "position": 3}],
            }
        ],
        "requires_interview_data": [{"question": "local", "pins": ["None"]}],
    }
    assert path.read_bytes() == before


def test_editor_rejects_a_stale_pin_before_saving_and_accepts_dynamic_values(tmp_path):
    path = tmp_path / "survey.ep"
    ballot().git.save(path, sync_coop=False)
    before = path.read_bytes()
    args = ["surveys", "set-option-randomization", str(path)]
    reply = CliRunner().invoke(
        app, args + ["--question", "fare", "--pin-options", '{"fare":["Retired"]}']
    )
    assert reply.exit_code == 5, reply.output
    err = json.loads(reply.output)["error"]
    assert err["code"] == "INVALID_PINNED_OPTIONS"
    assert err["details"][0]["choices"] == ["Weekly", "Monthly", "Standard"]
    assert path.read_bytes() == before
    reply = CliRunner().invoke(
        app, args + ["--question", "local", "--pin-options", '{"local":["Seasonal"]}']
    )
    assert reply.exit_code == 0, reply.output
    assert Survey.git.load(path, sync_coop=False).options_to_pin == {
        "local": ["Seasonal"]
    }
    assert CliRunner().invoke(app, args + ["--clear"]).exit_code == 0


def test_csv_can_select_a_warning_family_from_a_mixed_review(tmp_path):
    import csv

    survey = ballot()
    survey.add_skip_rule("alert", "fare == 'Retired fare'")
    source, out = tmp_path / "survey.ep", tmp_path / "routing.csv"
    survey.git.save(source, sync_coop=False)
    args = [
        "validate",
        "--file",
        str(source),
        "--warnings-csv",
        str(out),
        "--warning-code",
        "UNKNOWN_ROUTING_LABEL",
        "--warning-column",
        "rule_question",
        "--warning-column",
        "label",
    ]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    body = json.loads(result.output)
    assert body["data"]["warnings_report"]["count"] == 1
    assert len(body["warnings"]) == 5
    with out.open(newline="") as stream:
        assert list(csv.DictReader(stream)) == [
            {"rule_question": "alert", "label": "Retired fare"}
        ]


def test_sample_size_patch_preserves_dynamic_source_and_coding(tmp_path):
    draft = tmp_path / "draft.ep"
    revised = tmp_path / "revised.ep"
    question = QuestionMultipleChoice(
        question_name="plan",
        question_text="Choose your plan.",
        question_options="{{ scenario.offers }}",
        use_code=True,
    )
    Survey([question]).git.save(draft, sync_coop=False)
    before = draft.read_bytes()
    reply = CliRunner().invoke(
        app,
        [
            "surveys",
            "update-question",
            str(draft),
            "plan",
            "--patch",
            '{"option_sample_size":2}',
            "--output",
            str(revised),
        ],
    )
    assert reply.exit_code == 0, reply.output
    assert json.loads(reply.output)["status"] == "ok"
    assert draft.read_bytes() == before
    saved = Survey.git.load(revised, sync_coop=False).questions[0]
    assert saved.to_dict() == {**question.to_dict(), "option_sample_size": 2}
