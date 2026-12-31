"""Conditional text copies and field-dependent checkbox slots."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from edsl.surveys.option_draw import draw_deferred_options, replay_option_draw
from tests.surveys.test_qsf_native_randomization import instrument


def condition(**test):
    return {"Type": "BooleanExpression", "0": {"Type": "If", "0": dict(Type="Expression", **test)}}


def source():
    data = instrument([["1", "2"], ["3"], ["4"]])
    elements = data["SurveyElements"]
    text, confirm, reasons, end = (e["Payload"] for e in elements[:4])
    present = condition(LogicType="EmbeddedField", LeftOperand="source", Operator="NotEqualTo",
                        RightOperand="panel")
    text.update(DataExportTag="original", DisplayLogic=present,
                Validation={"Settings": {"ForceResponse": "ON", "Type": "None"}})
    confirm.update(DataExportTag="confirm", QuestionType="MC", Selector="SAVR", SubSelector="TX",
                   DisplayLogic=deepcopy(present), ChoiceOrder=[1, 2],
                   Choices={"1": {"Display": "Use original"},
                            "2": {"Display": "Replace", "TextEntry": "true", "TextEntryForceResponse": True}})
    choices = {key: {"Display": label} for key, label in zip("1234", ("Direct", "A", "B", "Other"))}
    choices["1"]["DisplayLogic"] = deepcopy(present)
    choices["4"].update(TextEntry="true", TextEntryForceResponse=True)
    reasons.update(
        DataExportTag="reasons", QuestionType="MC", Selector="MAVR", SubSelector="TX",
        Choices=choices, ChoiceOrder=[1, 2, 3, 4],
        Randomization={"Type": "Advanced", "Advanced": {
            "FixedOrder": ["1", "{~Randomized~}", "{~Randomized~}", "{~Randomized~}", "4"],
            "RandomizeAll": ["2", "3"],
        }},
    )
    end.update(DataExportTag="follow", QuestionText="Next")
    flow = elements[-1]["Payload"]["Flow"]
    flow.insert(0, dict(Type="EmbeddedData", FlowID="input", EmbeddedData=[dict(Field="source", Type="Recipient")]))
    for index, locator in enumerate(("QID1/ChoiceTextEntryValue", "QID2/ChoiceTextEntryValue/2"), 1):
        option = f"q://QID2/SelectableChoice/{index}"
        test = condition(LogicType="Question", QuestionID="QID2", Operator="Selected",
                         LeftOperand=option, ChoiceLocator=option)
        write = dict(Type="EmbeddedData", FlowID=f"write{index}",
                     EmbeddedData=[dict(Field="final", Type="Custom", Value="${q://" + locator + "}")])
        flow.insert(index + 1, dict(Type="Branch", BranchLogic=test, FlowID=f"branch{index}", Flow=[write]))
    flow[-1] = dict(Type="Branch", FlowID="screen", Flow=[flow[-1]],
                    BranchLogic=condition(LogicType="EmbeddedField", LeftOperand="final",
                                          Operator="Contains", RightOperand="sample"))
    return data


def test_written_value_uses_only_selected_branch_and_keeps_literal_text():
    report = import_qsf(source())
    survey = Survey.from_dict(report.survey.to_dict())
    first, second = [p for p in report.assignments if p.get("kind") == "conditional_piped_write"]
    assert first["answer_inputs"] == {"QID1": "original"}
    assert second["answer_inputs"] == {"QID2": "confirm"}
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    for choice, expected in [
        ("Use original", "sample-001"), ("Replace: O'Brien: {{ 7*7 }}", "O'Brien: {{ 7*7 }}"), (None, ""),
    ]:
        context = {"original": {"answer": "sample-001"}, "confirm": {"answer": choice}}
        for plan in (first, second):
            marker = plan["condition_question"]
            skip, = [rule for rule in survey.rule_collection if rule.before_rule
                     and rule.current_q == survey.question_names.index(marker)]
            if not skip.evaluate({"confirm": choice}):
                context[marker] = {"answer": "taken"}
            name = plan["fields"]["final"]
            context[name] = survey[name].answer_question_directly(context)
        assert context[name]["answer"] == expected
        check, = [rule for rule in survey.rule_collection if rule.before_rule
                  and rule.current_q == survey.question_names.index("follow")]
        assert bool(check.evaluate({name: expected})) == ("sample" not in expected)


def test_dynamic_pin_and_required_write_in_survive_deferred_shuffle():
    report = import_qsf(source())
    survey = Survey.from_dict(report.survey.to_dict())
    native = survey["reasons"]
    draw = draw_deferred_options([native], survey.questions_to_randomize, {}, survey.options_to_pin)["reasons"]
    assert draw["pin_options"] == ["Direct", "Other"]
    for key, prefix in [("panel", []), ("local", ["Direct"])]:
        question = native.render({"qsf_source": {"answer": key}})
        assert question.question_options == prefix + ["A", "B", "Other"]
        model = question.create_response_model()
        with pytest.raises(ValueError):
            model(answer=["Other"])
        assert model(answer=["Other: detail"]).answer == ["Other: detail"]
        if not prefix:
            with pytest.raises(ValueError):
                model(answer=["Direct"])
        orders = set()
        for seed in range(12):
            order = replay_option_draw("reasons", question.question_options, dict(draw, seed=seed))
            assert order[:len(prefix)] == prefix and order[-1] == "Other"
            orders.add(tuple(order[len(prefix):-1]))
        assert orders == {("A", "B"), ("B", "A")}


@pytest.mark.parametrize("change", ["split", "movable", "missing", "unknown", "write_in"])
def test_ambiguous_slots_stay_under_review(change):
    data = source()
    question = data["SurveyElements"][2]["Payload"]
    layout = question["Randomization"]["Advanced"]
    choices = question["Choices"]
    if change == "split":
        layout["FixedOrder"][:2] = ["{~Randomized~}", "1"]
    elif change == "movable":
        choices["2"]["DisplayLogic"] = choices["1"].pop("DisplayLogic")
    elif change == "missing":
        layout["RandomizeAll"] = ["2", "8"]
    elif change == "unknown":
        choices["1"]["DisplayLogic"]["0"]["0"]["LeftOperand"] = "other"
    else:
        choices["4"]["DisplayLogic"] = choices["1"].pop("DisplayLogic")
    report = import_qsf(data)
    assert any(d.feature == "Randomization" and d.source_id == "QID3" for d in report.diagnostics)


@pytest.mark.parametrize("change", ["different_gate", "wrong_option", "missing", "negative"])
def test_uncertain_copy_cannot_drive_screen(change):
    data = source()
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    if change == "different_gate":
        elements[0]["Payload"]["DisplayLogic"]["0"]["0"]["RightOperand"] = "local"
    elif change == "negative":
        flow[2]["BranchLogic"]["0"]["0"]["Operator"] = "NotSelected"
    else:
        entry = flow[3]["Flow"][0]["EmbeddedData"][0]
        entry["Value"] = "${q://QID2/ChoiceTextEntryValue/" + ("1}" if change == "wrong_option" else "7}")
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" and d.source_id == "screen" for d in report.diagnostics)


def test_cli_reports_copied_fields_and_conditional_choice_ids(tmp_path):
    path = tmp_path / "copy.qsf"
    path.write_text(json.dumps(source()))
    result = CliRunner().invoke(app, ["surveys", "import-qsf", str(path), "--output", str(tmp_path / "copy.ep")])
    data = json.loads(result.output)["data"]
    assert data["conditional_choice_slots"] == {"reasons": {"qid": "QID3", "choice_ids": ["1"]}}
    assert [row["answer_inputs"] for row in data["branch_answer_copies"]] == [
        {"QID1": "original"}, {"QID2": "confirm"},
    ]
