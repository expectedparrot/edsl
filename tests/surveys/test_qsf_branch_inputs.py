"""Use the value available at each display test, including after a flow draw."""

import json

import pytest

from edsl import QuestionImageClick, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_conditional_literals import conditional_source
from tests.surveys.test_qsf_heat_map import click_test, instrument as heat_map
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_piped_writes import write
from tests.surveys.test_qsf_stratified_allocation import run


def logic(test):
    return {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}}


def compare(key, value, operator="EqualTo"):
    return logic(dict(
        Type="Expression", LogicType="EmbeddedField", LeftOperand=key,
        Operator=operator, RightOperand=value,
    ))


def before_after(even):
    data = instrument([["early"], ["later"], ["end"]])
    items = data["SurveyElements"]
    items[0]["Payload"]["DisplayLogic"] = compare("arm", "B")
    items[1]["Payload"]["DisplayLogic"] = compare("arm", "A")
    items[1]["Payload"]["QuestionText"] = "Now ${e://Field/arm}"
    draw = randomizer([write(0, arm="A"), write(1, arm="B")], "FL_draw",
                      SubSet=1, EvenPresentation=even)
    items[-1]["Payload"]["Flow"].insert(1, draw)
    return data, draw


@pytest.mark.parametrize("even", [False, True])
def test_reader_precedes_the_draw_and_expires_at_the_write(even, tmp_path):
    data, _ = before_after(even)
    report = import_qsf(data, allocation_scope=str(tmp_path))
    early, allocation = report.assignments
    assert early["kind"] == "pre_draw_scenario_input"
    assert early["replaced_by"] == {"arm": "FL_draw"}
    assert not any(d.feature in ("Randomizer", "DisplayLogic") for d in report.diagnostics)
    survey = Survey.from_dict(json.loads(json.dumps(report.survey.to_dict())))
    first = early["fields"]["arm"]
    second = allocation["fields"]["arm"]
    assert first != second
    assert second + ".answer" in survey["later"].question_text
    assert first + ".answer" not in survey["later"].question_text
    for value, show in [("B", True), ("A", False), (None, False)]:
        previous = survey[first].answer_question_directly({"scenario": {"arm": value}})
        assert previous["answer"] == (value or "")
        target = survey.next_question_with_instructions(first, {first: previous["answer"]})
        assert (target.question_name == "early") == show
        for index, expected in enumerate(["A", "B"]):
            gate = allocation["question" if even else "draw"]
            ctx = {first: previous, gate: {"answer": str(index) if even else index * 0.5}}
            answer = survey[second].answer_question_directly(ctx)["answer"]
            assert answer == expected
            target = survey.next_question_with_instructions(second, {first: value or "", second: answer})
            assert target.question_name == ("later" if index == 0 else "end")


@pytest.mark.parametrize("case", ["partial", "mixed_case", "external", "recipient", "reserved"])
def test_ambiguous_or_external_writers_cannot_become_pre_draw_inputs(case):
    data, draw = before_after(True)
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    if case == "partial":
        draw["Flow"][0] = write(0, other="A")
    elif case == "mixed_case":
        flow.append(write(2, ARM="C"))
    elif case == "external":
        flow.insert(0, {"Type": "WebService", "FlowID": "FL_service"})
    elif case == "recipient":
        draw["Flow"][0]["EmbeddedData"] = [{"Type": "Recipient", "Field": "arm"}]
    else:
        data = json.loads(json.dumps(data).replace('"arm"', '"UserAgent"'))
    report = import_qsf(data, allocation_scope="pre_draw")
    assert not any(a["kind"] == "pre_draw_scenario_input" for a in report.assignments)
    assert any(d.feature == "DisplayLogic" and d.source_id == "QIDearly" for d in report.diagnostics)


def test_only_the_taken_path_can_rely_on_an_intermediate_value():
    data, flow = conditional_source()
    flow[1]["Flow"] = [
        write("first", a="1"),
        write("second", b="$e{ e://Field/a + 2 }"),
        flow[-1]["Flow"][0],
    ]
    flow[2:] = []
    end = next(e["Payload"] for e in data["SurveyElements"] if e.get("PrimaryAttribute") == "QIDend")
    end["DisplayLogic"] = compare("b", "4", "LessThan")
    report = import_qsf(data)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    total = report.assignments[-1]["fields"]["b"]
    for result in run(survey, [("y", "Woman", "Older"), ("n", "Man", "Younger")]):
        taken = result.answer["gender"] == "Woman"
        assert result.answer[total] == ("3" if taken else "")
        assert (result.answer.get("end") == "ok") == taken
    # Once the paths merge, the same test is ambiguous for an empty field.
    flow.append(flow[1]["Flow"].pop())
    outer = import_qsf(data)
    assert any(d.feature == "DisplayLogic" for d in outer.diagnostics)


def scored_map(indices):
    data = instrument([["4"], ["end"]])
    items = data["SurveyElements"]
    items[0]["Payload"] = heat_map()[1]
    flow = items[-1]["Payload"]["Flow"]
    flow.insert(0, write("start", first="0", extra="0"))
    for position, index in enumerate(indices):
        flow.insert(position + 2, dict(
            Type="Branch", FlowID=f"FL_{position}_gate", BranchLogic=logic(click_test(index)),
            Flow=[write(position, **{("first" if index == 0 else "extra"): "1"})],
        ))
    flow.insert(-1, write("total", total="$e{ e://Field/first + e://Field/extra }"))
    return data


def test_surplus_region_never_awards_points_after_roundtrip():
    report = import_qsf(scored_map([0, 1]), graphics={"IM_map": QuestionImageClick.example().stimulus_file()})
    assert report.inactive_regions == [dict(qid="QID4", flow_id="FL_1_gate", region_index=1)]
    assert not any(d.feature in ("BranchLogic", "EmbeddedData") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    _, hit, absent, total = report.assignments
    for points, expected in [([], 0), ([{"x": 3, "y": 1}], 1), ([{"x": 32, "y": 40}], 0)]:
        context = {"Location": {"answer": points}}
        current = survey.questions[0]
        while current.question_name != "end":
            name = current.question_name
            if name != "Location":
                context[name] = current.answer_question_directly(context)
            current = survey.next_question_with_instructions(name, {k: v["answer"] for k, v in context.items()})
        assert (hit["condition_question"] in context) == bool(expected)
        assert absent["condition_question"] not in context
        assert context[total["fields"]["total"]]["answer"] == expected


@pytest.mark.parametrize("indices", [[1], [0, 2], [1, 0]])
def test_unknown_or_noncontiguous_regions_remain_under_review(indices):
    report = import_qsf(scored_map(indices), graphics={"IM_map": QuestionImageClick.example().stimulus_file()})
    assert not report.inactive_regions
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_pre_draw_input_explicit_in_cli_output(tmp_path):
    from tests.test_cli_qsf import invoke

    path = tmp_path / "arms.qsf"
    path.write_text(json.dumps(before_after(False)[0]))
    result, receipt = invoke(path, tmp_path / "arms.ep")
    assert result.exit_code == 0, result.output
    entry, = receipt["data"]["pre_draw_inputs"]
    assert entry["replaced_by"] == {"arm": "FL_draw"}
    assert not receipt["data"]["contact_inputs"]


def test_missing_raster_cannot_prove_unused_regions():
    report = import_qsf(scored_map([0, 1]))
    assert not report.inactive_regions
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
