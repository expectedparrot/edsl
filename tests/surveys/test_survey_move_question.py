import copy
import json

import pytest
from click.testing import CliRunner

from edsl import Instruction, QuestionFreeText, Survey
from edsl.__main__ import app
from edsl.surveys.base import EndOfSurvey
from edsl.surveys.exceptions import SurveyError


def questions(*names):
    return [QuestionFreeText(question_name=n, question_text=n) for n in names]


def routed():
    survey = Survey(questions("mode", "entrance", "rating", "closing"))
    survey.add_skip_rule("entrance", "{{ mode.answer }} == 'online'")
    survey.add_targeted_memory("entrance", "mode")
    survey.add_targeted_memory("closing", "entrance")
    return survey


def test_moved_skip_and_memory_roundtrip():
    survey = routed()
    survey.add_stop_rule("entrance", "{{ entrance.answer }} == 'leave'")
    assert survey.move_question(1, 2) is survey
    saved = Survey.from_dict(survey.to_dict())
    assert saved.question_names == ["mode", "rating", "entrance", "closing"]
    skip, stop = saved.rule_collection.non_default_rules
    assert (skip.current_q, skip.next_q, skip.before_rule) == (2, 3, True)
    assert (stop.current_q, stop.next_q, stop.before_rule) == (2, EndOfSurvey, False)
    assert saved.memory_plan["entrance"] == ["mode"]
    assert saved.memory_plan["closing"] == ["entrance"]
    assert saved.memory_plan.survey_question_names == saved.question_names
    assert saved.next_question("rating", {"mode.answer": "online"}).name == "closing"


def test_move_cannot_bury_conditional_jump_inside_page():
    survey = Survey(questions("a", "b", "c", "d"))
    survey.add_rule("c", "{{ c.answer }} == 'yes'", "d")
    survey.add_question_group("b", "c", "middle")
    original = copy.deepcopy(survey.to_dict())
    with pytest.raises(SurveyError, match="internal dependencies"):
        survey.move_question("c", 1)
    assert survey.to_dict() == original


def test_destination_and_instruction_slots():
    q = questions("start", "ratings", "detail", "last")
    survey = Survey(
        [q[0], q[1], Instruction(name="intro", text="Give details."), *q[2:]]
    )
    survey.add_rule("start", "True", "detail")
    assert survey._relevant_instructions(q[1]) == []
    survey.move_question("detail", 1)
    (rule,) = survey.rule_collection.non_default_rules
    assert survey.questions[rule.next_q] is q[2]
    assert survey._relevant_instructions(q[2]) == []
    assert [i.name for i in survey._relevant_instructions(q[1])] == ["intro"]


@pytest.mark.parametrize("index", [-1, 4, 0, 3])
def test_invalid_move_is_atomic(index):
    survey = routed()
    before = copy.deepcopy(survey.to_dict())
    with pytest.raises(SurveyError):
        survey.move_question("entrance", index)
    assert survey.to_dict() == before


def test_same_position_is_idempotent():
    survey = routed()
    before = copy.deepcopy(survey.to_dict())
    assert survey.move_question("entrance", 1) is survey
    assert survey.to_dict() == before


def test_group_and_randomization_membership():
    survey = Survey(questions("a", "b", "c", "d"), question_groups={"page": (1, 2)})
    survey.randomize_question_order("block", ["b", "c"])
    survey.move_question("a", 3)
    assert survey.question_groups == {"page": (0, 1)}
    survey.move_question("c", 0)
    assert survey.question_order["blocks"][0]["questions"] == ["c", "b"]
    with pytest.raises(SurveyError, match="split question group"):
        survey.move_question("d", 1)


def test_reject_reversed_jump_and_forward_piping():
    survey = Survey(questions("a", "b", "c"))
    survey.add_rule("a", "True", "c")
    with pytest.raises(SurveyError, match="jumps to 'c'"):
        survey.move_question("c", 0)
    a, b = questions("a", "b")
    b.question_text = "Why {{ a.answer }}?"
    survey = Survey([a, b])
    with pytest.raises(SurveyError, match="forward piping"):
        survey.move_question("a", 1)
    assert survey.question_names == ["a", "b"]


def test_cli_relative_moves_and_conflicts(tmp_path):
    source, output = tmp_path / "source.ep", tmp_path / "revised.ep"
    routed().git.save(source)
    original = source.read_bytes()
    args = [
        "surveys",
        "move-question",
        str(source),
        "--question",
        "entrance",
        "--output",
        str(output),
    ]
    for dest in [["--before", "closing"], ["--after", "rating"], ["--index", "2"]]:
        result = CliRunner().invoke(app, args + dest)
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["question_names"] == [
            "mode",
            "rating",
            "entrance",
            "closing",
        ]
    last = output.read_bytes()
    for dest in [
        [],
        ["--before", "entrance"],
        ["--after", "typo"],
        ["--index", "1", "--after", "rating"],
        ["--before", "mode"],
    ]:
        result = CliRunner().invoke(app, args + dest)
        assert result.exit_code != 0
        assert json.loads(result.output)["status"] == "error"
        assert source.read_bytes() == original and output.read_bytes() == last


def test_sample_pool_and_skip_to_named_destination_survive_move():
    survey = Survey(questions("a", "b", "c", "d"))
    survey.sample_questions(["b", "c"], sample_size=1)
    survey.move_question("c", 1)
    assert Survey.from_dict(survey.to_dict()).question_sampling[
        "eligible_questions"
    ] == ["c", "b"]

    survey = Survey(questions("a", "b", "c", "d"))
    survey.add_rule("a", "True", "d", before_rule=True)
    survey.move_question("d", 2)
    (jump,) = survey.rule_collection.non_default_rules
    assert jump.before_rule and survey.questions[jump.next_q].name == "d"


@pytest.mark.parametrize("condition", [
    "{{ visit.answer }} == 'online'",
    "visit == 'online'",
    '''"{{ visit.answer }}" == "'online'"''',
])
def test_drop_refreshes_surviving_routing_inputs_and_refuses_a_dangling_one(tmp_path, condition):
    from edsl.surveys.exceptions import SurveyRoutingDependencyError

    survey = Survey(questions("badge", "visit", "entrance", "access", "close"))
    survey.add_skip_rule("entrance", condition)
    survey.add_stop_rule("access", "{{ visit.answer }} == 'leave'")
    original = copy.deepcopy(survey.to_dict())
    with pytest.raises(SurveyRoutingDependencyError) as exc:
        survey.delete_question("visit")
    assert [r["question"] for r in exc.value.affected_rules] == ["entrance", "access"]
    assert survey.to_dict() == original

    survey.delete_question("badge")
    path = tmp_path / "revised.ep"
    survey.git.save(path, sync_coop=False)
    for form in [survey, Survey.git.load(path, sync_coop=False)]:
        assert form.rule_collection.question_name_to_index == form.question_name_to_index
        assert [r.named_questions_by_index for r in form.rule_collection.non_default_rules] == [[0], [0]]
        assert form.next_question(form.get("visit"), {"visit.answer": "online"}).question_name == "access"
    path_bytes = path.read_bytes()
    result = CliRunner().invoke(app, ["surveys", "drop-question", str(path), "--question", "visit"])
    assert result.exit_code == 5, result.output
    error = json.loads(result.stdout)["error"]
    assert [r["when"] for r in error["details"][0]["affected_rules"]] == ["before", "after"]
    assert path.read_bytes() == path_bytes


def test_drop_ignores_own_rules_literals_and_external_attributes():
    survey = Survey(questions("mode", "other", "closing"))
    survey.add_stop_rule("mode", "{{ mode.answer }} == 'end'")
    survey.add_skip_rule("closing", "{{ scenario.mode }} == 'mode' or {{ other.answer }} == 'mode'")
    survey.delete_question("mode")
    assert survey.question_names == ["other", "closing"]
    assert survey.rule_collection.non_default_rules[0].named_questions_by_index == [0]
