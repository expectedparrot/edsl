"""check-paths on surveys that shuffle blocks or questions, or sample questions.

A case can name the order to check (`block_order`, or `question_order` for a
shuffle inside a block) or the questions sampled (`sampled_questions`). Without
one, the case is checked against every permitted order or sample when there are
at most 24, and must hold in all of them. With more, the case is refused: it
has to name the order it is about.
"""

import json

from click.testing import CliRunner

from edsl import QuestionFreeText, Survey
from edsl.__main__ import app


def questionnaire(*names):
    return Survey(
        [QuestionFreeText(question_name=n, question_text=f"{n}?") for n in names]
    )


def check(survey, tmp_path, cases):
    survey_path = tmp_path / "survey.ep"
    survey.git.save(survey_path, sync_coop=False)
    cases_path = tmp_path / "paths.json"
    cases_path.write_text(json.dumps({"cases": cases}))
    reply = CliRunner().invoke(
        app, ["surveys", "check-paths", str(survey_path), "--cases", str(cases_path)]
    )
    return reply.exit_code, json.loads(reply.output)


NAMES = ["intro", "a1", "a2", "b1", "debrief"]
BLOCKS = {"A": ["a1", "a2"], "B": ["b1"]}


def stop_survey():
    survey = questionnaire(*NAMES).add_stop_rule("b1", "{{ b1.answer }} == 'No'")
    return survey.randomize_block_order(BLOCKS)


def test_case_with_a_named_block_order_follows_that_order(tmp_path):
    code, result = check(
        stop_survey(),
        tmp_path,
        [
            {
                "name": "B first, declines",
                "block_order": ["B", "A"],
                "answers": {"b1": "No"},
                "expected_path": ["intro", "b1"],
            },
            {
                "name": "A first, declines",
                "block_order": ["A", "B"],
                "answers": {"b1": "No"},
                "expected_path": ["intro", "a1", "a2", "b1"],
            },
        ],
    )
    assert code == 0, result
    assert result["data"]["passed"] == 2
    assert result["data"]["cases"][0]["visited"] == ["intro", "b1"]


def test_case_without_an_order_must_hold_in_every_permitted_order(tmp_path):
    code, result = check(
        stop_survey(),
        tmp_path,
        [
            {
                "name": "agrees",
                "answers": {"b1": "Yes"},
                "expected_path": ["intro", "a1", "a2", "b1", "debrief"],
            }
        ],
    )
    # Holds for A, B but not for B, A, where b1 comes before a1.
    assert code == 5
    assert result["error"]["code"] == "PATH_CHECK_FAILED"
    failure = result["error"]["details"][0]
    assert failure["name"] == "agrees"
    assert failure["block_order"] == ["B", "A"]


def test_case_without_an_order_passes_when_it_holds_in_every_order(tmp_path):
    survey = questionnaire(*NAMES).add_rule("intro", "{{ intro.answer }} == 'out'", "debrief")
    survey.randomize_block_order(BLOCKS)
    code, result = check(
        survey,
        tmp_path,
        [
            {
                "name": "opts out",
                "answers": {"intro": "out"},
                "expected_path": ["intro", "debrief"],
            }
        ],
    )
    assert code == 0, result


def test_unknown_block_in_a_case_is_a_usage_error(tmp_path):
    code, result = check(
        stop_survey(),
        tmp_path,
        [
            {
                "name": "typo",
                "block_order": ["B", "Z"],
                "answers": {"b1": "No"},
                "expected_path": ["intro", "b1"],
            }
        ],
    )
    assert code == 2
    assert result["error"]["code"] == "INVALID_PATH_CASES"


def test_too_many_orders_requires_the_case_to_name_one(tmp_path):
    names = ["intro", "p1", "p2", "p3", "p4", "p5", "debrief"]
    blocks = {f"P{i}": [f"p{i}"] for i in range(1, 6)}  # 120 orders
    survey = questionnaire(*names).randomize_block_order(blocks)
    code, result = check(
        survey,
        tmp_path,
        [{"name": "written", "answers": {}, "expected_path": names}],
    )
    assert code == 2
    assert result["error"]["code"] == "INVALID_PATH_CASES"
    assert "'written'" in result["error"]["message"]
    assert "120" in result["error"]["message"]
    assert "block_order" in result["error"]["suggestion"]

    named = {
        "name": "reversed",
        "block_order": ["P5", "P4", "P3", "P2", "P1"],
        "answers": {},
        "expected_path": ["intro", "p5", "p4", "p3", "p2", "p1", "debrief"],
    }
    code, result = check(survey, tmp_path, [named])
    assert code == 0, result


def test_the_limit_counts_only_the_orders_the_survey_allows(tmp_path):
    names = ["intro", "p1", "p2", "p3", "p4", "p5", "debrief"]
    blocks = {f"P{i}": [f"p{i}"] for i in range(1, 6)}
    survey = questionnaire(*names).randomize_block_order(
        blocks, allowed_orders=[list(blocks), list(reversed(list(blocks)))]
    )
    code, result = check(
        survey,
        tmp_path,
        [
            {
                "name": "assumes the written order",
                "answers": {"intro": "x"},
                "expected_path": ["intro", "p1", "p2", "p3", "p4", "p5", "debrief"],
            }
        ],
    )
    # Two permitted orders, so the case is checked in both, and fails in the
    # reversed one.
    assert code == 5
    assert result["error"]["details"][0]["block_order"] == ["P5", "P4", "P3", "P2", "P1"]


def test_case_with_a_named_question_order_inside_a_shuffled_block(tmp_path):
    survey = questionnaire(*NAMES).add_stop_rule("a2", "{{ a2.answer }} == 'No'")
    survey.randomize_question_order("A", BLOCKS["A"])
    code, result = check(
        survey,
        tmp_path,
        [
            {
                "name": "a2 first, declines",
                "question_order": ["intro", "a2", "a1", "b1", "debrief"],
                "answers": {"a2": "No"},
                "expected_path": ["intro", "a2"],
            }
        ],
    )
    assert code == 0, result


def test_case_with_named_sampled_questions(tmp_path):
    survey = questionnaire("intro", "p", "q", "r").add_skip_rule(
        "r", "{{ p.answer }} != 'Yes'"
    )
    survey.sample_questions(["p", "q"], 1)
    code, result = check(
        survey,
        tmp_path,
        [
            {
                "name": "p left out",
                "sampled_questions": ["q"],
                "answers": {},
                "expected_path": ["intro", "q"],
            },
            {
                "name": "p asked, says yes",
                "sampled_questions": ["p"],
                "answers": {"p": "Yes"},
                "expected_path": ["intro", "p", "r"],
            },
        ],
    )
    assert code == 0, result
