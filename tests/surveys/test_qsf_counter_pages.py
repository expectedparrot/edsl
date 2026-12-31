"""A repeated count is local to its occurrence, including across sibling branches."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke


def expression(**terms):
    return {"Type": "BooleanExpression", "0": {"Type": "If", "0": dict(Type="Expression", **terms)}}


def source():
    data = instrument([("1", "2"), ("3", "4")])
    history, grid, recap, choice, blocks, flow = data["SurveyElements"]
    rows = {}
    for i, key in enumerate(["8", "3", "12"], 1):
        gate = expression(LogicType="EmbeddedField", LeftOperand="step", Operator="EqualTo", RightOperand=str(i))
        rows[key] = dict(Display=str(i), DisplayLogic=gate)
    for record, tag in [(history, "list"), (grid, "sample"), (recap, "repeated")]:
        record["Payload"].update(
            QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
            QuestionText="Step ${e://Field/step}", DataExportTag=tag,
            Choices=deepcopy(rows), ChoiceOrder=list(rows), Answers=[], AnswerOrder=[],
            Validation={"Settings": {"ForceResponse": "OFF", "Type": "None"}},
        )
    grid["Payload"].update(Answers={"5": {"Display": "Continue"}, "4": {"Display": "Done"}},
                           AnswerOrder=["5", "4"], Validation={"Settings": {"ForceResponse": "ON"}})
    choice["Payload"].update(QuestionType="MC", Selector="SAVR", DataExportTag="decision",
                             Choices={"1": {"Display": "A"}, "2": {"Display": "B"}}, ChoiceOrder=["1", "2"])
    first, last = flow["Payload"]["Flow"]

    def write(key, value):
        return dict(Type="EmbeddedData", FlowID=key, EmbeddedData=[
            dict(Field="step", Type="Custom", VariableType="String", Value=value)
        ])

    def repeat(index):
        locator = "q://QID2/SelectedAnswerCount/4"
        test = expression(LogicType="Question", Operator="EqualTo", RightOperand="0",
                          QuestionID="QID2", ChoiceLocator=locator, LeftOperand=locator)
        return dict(Type="Branch", FlowID="branch" + index, BranchLogic=test, Flow=[
            write("increment" + index, "$e{1+e://Field/step}"), dict(first, FlowID="visit" + index)
        ])

    steps = [write("init", "1"), dict(Type="Group", FlowID="part", Flow=[first, repeat("2")]),
             repeat("3"), dict(Type="Group", FlowID="summary", Flow=[last])]
    flow["Payload"]["Flow"] = [dict(Type="Group", FlowID="trial", Flow=steps)]
    return data, steps


def test_counter_advances_only_on_continue_and_recaps_the_stopping_visit(tmp_path):
    data, _ = source()
    before = deepcopy(data)
    report = import_qsf(data)
    assert data == before
    plan, = [a for a in report.assignments if a["kind"] == "counter_pages"]
    assert [v["row_id"] for v in plan["visits"]] == ["8", "3", "12"]
    assert plan["stop_column"] == "4"
    assert plan["fields"] == {"step": plan["result"]}
    assert not report.diagnostics
    assert report.humanize_schema["survey"]["presentation"] == "group"
    survey = Survey.from_dict(report.survey.to_dict())
    for i, visit in enumerate(plan["visits"]):
        name = visit["question"]
        item = survey[name]
        key = "row_" + visit["row_id"]
        assert item.item_labels == {key: str(i + 1)}
        for label in item.question_options:
            answer = {key: label}
            dest = survey.next_question(name, {name: answer})
            if label == "Done" or i == 2:
                assert dest.question_name == plan["result"]
                value = int(dest.render({name: {"answer": answer}}).question_text)
                assert value == i + 1
                message = survey.next_question(dest.question_name, {dest.question_name: value})
                assert message.question_name == plan["recap"]["messages"][i]
                assert message.question_text == f"Step {value}\n{value}"
            else:
                following = plan["visits"][i + 1]["question"]
                assert survey.get_question_group(dest.question_name) == survey.get_question_group(following)
    # A later stale answer cannot override the earlier stop.
    assert survey[plan["result"]].render({
        "sample": {"answer": {"row_8": "Done"}},
        "sample_2": {"answer": {"row_3": "Done"}},
    }).question_text == "1"
    path = tmp_path / "study.qsf"
    path.write_text(json.dumps(data))
    _, body = invoke(path, tmp_path / "survey.ep")
    assert body["data"]["counter_pages"] == [plan]


def test_decision_prompt_reads_the_result_of_the_chain():
    data, _ = source()
    data["SurveyElements"][3]["Payload"]["QuestionText"] = "Finished at ${e://Field/step}"
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey["decision"].render({"qsf_step": {"answer": 2}}).question_text == "Finished at 2"


@pytest.mark.parametrize("problem", [
    "different_column", "increment", "unknown_field", "multiple_rows", "optional",
    "wrong_source", "different_block", "paged", "extra_term", "hidden_answer",
    "unknown_test", "incomplete_scale", "duplicate", "group_override",
])
def test_ambiguous_chain_is_rejected_as_a_unit(problem):
    data, steps = source()
    test = steps[2]["BranchLogic"]["0"]["0"]
    grid = data["SurveyElements"][1]["Payload"]
    if problem == "different_column":
        test["ChoiceLocator"] = test["LeftOperand"] = "q://QID2/SelectedAnswerCount/5"
    elif problem == "increment":
        steps[2]["Flow"][0]["EmbeddedData"][0]["Value"] = "$e{2+e://Field/step}"
    elif problem == "unknown_field":
        grid["Choices"]["3"]["DisplayLogic"]["0"]["0"]["LeftOperand"] = "unbound"
    elif problem == "multiple_rows":
        grid["Choices"]["3"].pop("DisplayLogic")
    elif problem == "optional":
        grid["Validation"]["Settings"]["ForceResponse"] = "OFF"
    elif problem == "wrong_source":
        test["QuestionID"] = "QID1"
    elif problem == "different_block":
        steps[2]["Flow"][-1]["ID"] = "BL_1"
    elif problem == "paged":
        data["SurveyElements"][-2]["Payload"][0]["BlockElements"].insert(1, {"Type": "Page Break"})
    elif problem == "extra_term":
        steps[2]["BranchLogic"]["0"]["1"] = dict(test, Conjuction="Or")
    elif problem == "unknown_test":
        test["Negated"] = True
    elif problem == "incomplete_scale":
        grid["Answers"]["6"] = {"Display": "Missing option"}
    elif problem == "duplicate":
        elements = data["SurveyElements"][-2]["Payload"][0]["BlockElements"]
        elements.append(deepcopy(elements[-1]))
    elif problem == "group_override":
        steps[1]["Randomization"] = "All"
    else:
        grid["Answers"]["5"]["DisplayLogic"] = grid["Choices"]["8"]["DisplayLogic"]
    report = import_qsf(data)
    assert not any(a["kind"] == "counter_pages" for a in report.assignments)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
