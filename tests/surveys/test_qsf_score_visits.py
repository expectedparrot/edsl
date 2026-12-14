import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import HumanizeSchemaValidationError, validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def retry_quiz():
    data = instrument([["quiz"], ["failed"], ["closing"]])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(
        QuestionType="MC", Selector="SAVR", ChoiceOrder=["8", "3"],
        Choices={"8": {"Display": "Right"}, "3": {"Display": "Wrong"}},
        Validation={"Settings": {"ForceResponse": "ON", "Type": "None"}},
        GradingData=[{"ChoiceID": "8", "Grades": {"SC_test": 2}}],
        Randomization={"Type": "All", "Advanced": None, "TotalRandSubset": ""},
    )
    flow = elements[-1]["Payload"]["Flow"]
    quiz, failed, closing = flow

    def attempt(i):
        score = f"total{i}"
        return [
            dict(quiz, FlowID=f"FL_quiz{i}"),
            dict(Type="EmbeddedData", FlowID=f"FL_score{i}",
                 EmbeddedData=[dict(Field=score, Type="Custom", Value="${gr://SC_test/Score}")]),
            dict(Type="Branch", FlowID=f"FL_retry{i}",
                 BranchLogic={"Type": "BooleanExpression", "0": {
                     "Type": "If", "0": dict(Type="Expression", LogicType="EmbeddedField",
                                             LeftOperand=score, Operator="LessThan", RightOperand="2"),
                 }}, Flow=attempt(i + 1) if i < 3 else [failed]),
        ]

    flow[:] = [*attempt(1), closing]
    return data


def test_score_each_visit_separately_and_review_the_latest_answer(tmp_path):
    result = import_qsf(retry_quiz())
    assert not any(d.feature == "BranchLogic" for d in result.diagnostics)
    scores = [p for p in result.assignments if p.get("kind") == "score_field_write"]
    assert [p["visit_flow_id"] for p in scores] == ["FL_quiz1", "FL_quiz2", "FL_quiz3"]
    names = [p["score_inputs"]["QIDquiz"] for p in scores]
    assert len(set(names)) == 3
    path = tmp_path / "quiz.ep"
    result.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, result.humanize_schema)
    for i, plan in enumerate(scores):
        if i:
            assert result.humanize_schema["questions"][names[i]]["preselect_from"] == names[:i][::-1]
        compute = survey[plan["fields"][f"total{i+1}"]]
        for selected, expected in [("Right", 2), ("Wrong", 0), (None, 0)]:
            context = {n: {"answer": "Right"} for n in names}
            context[names[i]]["answer"] = selected
            assert compute.answer_question_directly(context)["answer"] == expected
    src = tmp_path / "quiz.qsf"
    src.write_text(json.dumps(retry_quiz()))
    reply = CliRunner().invoke(app, ["surveys", "import-qsf", str(src),
                                     "--output", str(tmp_path / "cli.ep")])
    assert reply.exit_code == 0, reply.output
    assert json.loads(reply.output)["data"]["score_visits"] == scores


@pytest.mark.parametrize("case", ["optional", "default", "unrelated", "partial", "unsupported"])
def test_unsafe_repeated_scores_stay_unresolved(case):
    data = retry_quiz()
    raw, failed, closing, blocks, root = data["SurveyElements"]
    q = raw["Payload"]
    if case == "optional":
        q["Validation"]["Settings"]["ForceResponse"] = "OFF"
    elif case == "default":
        q["DefaultChoices"] = {"8": {"Selected": True}}
    elif case == "unrelated":
        root["Payload"]["Flow"].insert(1, dict(Type="Block", ID="BL_2", FlowID="FL_extra"))
    elif case == "partial":
        closing["Payload"]["GradingData"] = q["GradingData"]
        root["Payload"]["Flow"].insert(0, root["Payload"]["Flow"].pop())
    else:
        q["GradingData"][0]["Grades"]["SC_test"] = "2.5"
    result = import_qsf(data)
    assert not any("score_inputs" in p for p in result.assignments)
    assert any(d.feature == "BranchLogic" for d in result.diagnostics)


def test_review_settings_only_accept_matching_earlier_choices():
    report = import_qsf(retry_quiz())
    survey = report.survey
    first, second, third = [p["score_inputs"]["QIDquiz"] for p in report.assignments if "score_inputs" in p]
    for entry in [{"preselect_from": [third]}, {"preselect_from": ["missing"]},
                  {"preselect_from": [first], "preselected_option": "Right"},
                  {"preselect_from": [first, first]}, {"preselect_from": []}]:
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(survey, {"questions": {second: entry}})


@pytest.mark.parametrize("attempts", [
    ["Right"], ["Wrong", "Right"], ["Wrong", "Wrong", "Right"], ["Wrong"] * 3,
])
def test_earlier_success_skips_remaining_attempts_and_failure_feedback(attempts):
    from edsl import Model

    replies = iter(attempts)

    def respond(user_prompt, system_prompt, files_list):
        return json.dumps(next(replies)) if "Right" in user_prompt else "text"

    report = import_qsf(retry_quiz())
    plans = [a for a in report.assignments if a.get("score_inputs")]
    results = report.survey.by(Model("test", func=respond)).run(
        cache=False, disable_remote_cache=True, disable_remote_inference=True
    )
    answers = results[0].answer
    for i, plan in enumerate(plans):
        expected = attempts[i] if i < len(attempts) else None
        assert answers[plan["score_inputs"]["QIDquiz"]] == expected
        assert answers[plan["fields"][f"total{i+1}"]] == (
            None if expected is None else 2 * int(expected == "Right")
        )
    assert bool(answers["failed"]) == ("Right" not in attempts)
    assert answers["closing"]
