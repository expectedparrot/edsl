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


def shuffled_retry():
    data = instrument([["one"], ["two"], ["review"], ["failed"], ["passed"], ["closing"]])
    elements = data["SurveyElements"]
    template = retry_quiz()["SurveyElements"][0]["Payload"]
    for row in elements[:2]:
        raw = row["Payload"]
        raw.update({k: v for k, v in template.items()
                    if k not in ("QuestionID", "DataExportTag", "QuestionText")})
    elements[2]["Payload"]["QuestionText"] = "Previous score ${gr://SC_test/Score}"
    flow = elements[-1]["Payload"]["Flow"]
    one, two, review, failed, passed, closing = flow

    def quiz(i):
        return [
            dict(Type="BlockRandomizer", FlowID=f"FL_draw{i}", SubSet="2", EvenPresentation=True,
                 Flow=[dict(row, FlowID=f"FL_{i}_{j}") for j, row in enumerate((one, two))]),
            dict(Type="EmbeddedData", FlowID=f"FL_score{i}", EmbeddedData=[
                dict(Field="total", Type="Custom", Value="${gr://SC_test/Score}"),
            ]),
        ]

    def branch(i, steps, op="LessThan"):
        return dict(Type="Branch", FlowID=f"FL_gate{i}", Flow=steps,
                    BranchLogic={"Type": "BooleanExpression", "0": {
                        "Type": "If", "0": dict(Type="Expression", LogicType="EmbeddedField",
                                                LeftOperand="total", Operator=op, RightOperand="4"),
                    }})

    flow[:] = [
        *quiz(1), branch(2, [review, *quiz(2)]),
        branch(3, [dict(review, FlowID="FL_review3"), *quiz(3)]),
        branch(4, [failed]), branch(5, [passed], "GreaterThanOrEqual"), closing,
    ]
    return data


@pytest.mark.parametrize("attempts", [[4], [2, 4], [0, 2, 4], [2, 2, 0]])
def test_complete_shuffles_replace_the_score_only_on_a_taken_retry(attempts):
    from edsl import Model

    report = import_qsf(shuffled_retry())
    assert not [d for d in report.diagnostics if d.feature in ("BranchLogic", "Randomizer", "PipedText")]
    saved = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(saved, report.humanize_schema)
    plans = [a for a in report.assignments if "score_inputs" in a]
    assert [a["visit_flow_id"] for a in plans] == ["FL_draw1", "FL_draw2", "FL_draw3"]
    assert len([a for a in report.assignments if a.get("kind") == "block_order"]) == 3
    assert saved["review"].question_text == "Previous score {{ " + plans[0]["fields"]["total"] + ".answer }}"
    assert saved["review_2"].question_text == "Previous score {{ " + plans[1]["fields"]["total"] + ".answer }}"
    for i, plan in enumerate(plans[1:], 1):
        assert plan["previous_score"] == plans[i - 1]["fields"]["total"]
        for qid, name in plan["score_inputs"].items():
            assert report.humanize_schema["questions"][name]["preselect_from"] == [
                prev["score_inputs"][qid] for prev in plans[:i][::-1]
            ]

    replies = iter("Right" if i < score // 2 else "Wrong" for score in attempts for i in range(2))

    def respond(user_prompt, system_prompt, files_list):
        return json.dumps(next(replies)) if "Right" in user_prompt else "text"

    answers = saved.by(Model("test", func=respond)).run(
        cache=False, disable_remote_cache=True, disable_remote_inference=True
    )[0].answer
    for i, plan in enumerate(plans):
        assert answers[plan["fields"]["total"]] == attempts[min(i, len(attempts) - 1)]
        for name in plan["score_inputs"].values():
            assert (answers[name] is not None) == (i < len(attempts))
    assert bool(answers["passed"]) == (4 in attempts)
    assert bool(answers["failed"]) == (4 not in attempts)
    assert answers["closing"]


@pytest.mark.parametrize("case", ["subset", "optional", "other_writer", "different_pool", "missing_grade"])
def test_incomplete_or_ambiguous_quiz_attempts_require_review(case):
    data = shuffled_retry()
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    if case == "subset":
        flow[2]["Flow"][1]["SubSet"] = "1"
    elif case == "optional":
        elements[0]["Payload"]["Validation"]["Settings"]["ForceResponse"] = "OFF"
    elif case == "other_writer":
        flow.append(dict(Type="EmbeddedData", FlowID="FL_more",
                         EmbeddedData=[dict(Type="Custom", Field="total", Value="0")]))
    elif case == "different_pool":
        flow[2]["Flow"][1]["Flow"][0]["ID"] = "BL_2"
    else:
        elements[5]["Payload"]["GradingData"] = elements[0]["Payload"]["GradingData"]
    result = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in result.diagnostics)
