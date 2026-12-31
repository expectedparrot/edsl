"""Grade the order allocated to a respondent without using other copies."""

from copy import deepcopy
import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_page_timers import conditional_source

TOKEN = "${gr://SC_total/Score}"


def rotated(repeat=False, nested=False):
    data = instrument([["left"], ["right"], ["summary"], ["end"]])
    elements = data["SurveyElements"]
    for item, grade in zip(elements, (1, 2)):
        item["Payload"].update(
            QuestionType="MC", Selector="SAVR", Choices={"1": {"Display": "X"}, "2": {"Display": "Y"}},
            ChoiceOrder=[1, 2], Validation={"Settings": {"ForceResponse": "ON"}},
            GradingData=[dict(ChoiceID=str(grade), Grades={"SC_total": str(grade)})],
        )
    elements[2]["Payload"].update(
        QuestionType="DB", Selector="TB", QuestionText=TOKEN + " points, $e{ gr://SC_total/Score *25} cents"
    )
    flow = elements[-1]["Payload"]["Flow"]
    a, b, summary, end = flow
    draw = randomizer([
        dict(Type="Group", FlowID="forward", Flow=[a, b]),
        dict(Type="Group", FlowID="reverse", Flow=[dict(b, FlowID="b2"), dict(a, FlowID="a2")]),
    ], SubSet=1, EvenPresentation=True)
    write = dict(Type="EmbeddedData", FlowID="score", EmbeddedData=[
        dict(Field="points", Type="Custom", Value=TOKEN * (2 if repeat else 1)),
    ])
    flow[:] = [draw, write, summary]
    if nested:
        flow[:] = [randomizer([
            dict(Type="Group", FlowID="treatment", Flow=flow.copy()), end,
        ], name="outer", SubSet=1, EvenPresentation=True)]
    return data


@pytest.mark.parametrize("repeat", [False, True])
@pytest.mark.parametrize("nested", [False, True])
def test_allocation_selects_one_gradebook(tmp_path, repeat, nested):
    data = rotated(repeat, nested)
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="training")
    assert data == original
    report.survey.git.save(tmp_path / "quiz.ep", sync_coop=False)
    survey = Survey.git.load(tmp_path / "quiz.ep", sync_coop=False)
    write, = [p for p in report.assignments if p.get("rotation_inputs")]
    gate = write["allocation_question"]
    score = write["score_question"]
    saved = write["fields"]["points"]
    assert (score != saved) == repeat
    assert not any(d.feature in ("PipedText", "Randomizer") for d in report.diagnostics)
    assert score + ".answer" in survey["summary"].question_text
    assert "* 25" in survey["summary"].question_text
    for selected in ("0", "1"):
        context = {gate: {"answer": selected}}
        for key, names in write["rotation_inputs"].items():
            context[names["QIDleft"]] = {"answer": "X" if key == "0" else "Y"}
            context[names["QIDright"]] = {"answer": "X" if key == "0" else "Y"}
        points = survey[score].answer_question_directly(context)["answer"]
        assert points == int(selected) + 1
        if repeat:
            assert survey[saved].answer_question_directly({score: {"answer": points}})["answer"] == str(points) * 2
    assert survey[score].answer_question_directly({})["answer"] == 0


@pytest.mark.parametrize("fault", ["missing", "extra", "malformed", "intervening", "unbalanced", "prior"])
def test_incomplete_or_ambiguous_orders_do_not_supply_total(fault):
    data = rotated()
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    draw, write, summary = flow
    if fault == "missing":
        draw["Flow"][1]["Flow"].pop()
    elif fault == "extra":
        write["EmbeddedData"][0]["Value"] += "${gr://SC_other/Score}"
    elif fault == "malformed":
        elements[0]["Payload"]["GradingData"][0]["Grades"]["SC_total"] = "credit"
    elif fault == "intervening":
        flow[:] = [draw, summary, write]
    elif fault == "unbalanced":
        draw["EvenPresentation"] = False
    elif fault == "prior":
        elements[3]["Payload"].update(QuestionType="MC", Selector="SAVR",
                                     GradingData=[dict(ChoiceID="1", Grades={"SC_total": "1"})],
                                     Choices={"1": {"Display": "X"}, "2": {"Display": "Y"}}, ChoiceOrder=[1, 2])
        flow.insert(0, dict(Type="Block", ID="BL_3", FlowID="before"))
    report = import_qsf(data, allocation_scope="training")
    assert not any(p.get("rotation_inputs") for p in report.assignments)
    assert any(d.feature == "PipedText" for d in report.diagnostics)


def test_cli_names_each_allocated_copy(tmp_path):
    src = tmp_path / "survey.qsf"
    src.write_text(json.dumps(rotated()))
    report = tmp_path / "report.json"
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(src), "--output", str(tmp_path / "quiz.ep"),
        "--allocation-scope", "quiz", "--report", str(report),
    ])
    assert result.exit_code == 0, result.output
    rows = json.loads(result.stdout)["data"]["rotation_scores"]
    assert rows == json.loads(report.read_text())["rotation_scores"]
    assert set(rows[0]["rotation_inputs"]) == {"0", "1"}


@pytest.mark.parametrize("answer", ["Oui", "Non"])
def test_timer_after_implicit_submit_and_new_prompt(answer):
    data, block, timer, _ = conditional_source()
    del timer["DisplayLogic"]
    choice, _, followup, clock, _, closing = block["BlockElements"]
    block["BlockElements"] = [choice, followup, closing, clock]
    report = import_qsf(data)
    timer, = report.humanize_schema["survey"]["page_timers"]
    survey = Survey.from_dict(report.survey.to_dict())
    page = survey.next_group()
    assert page["question_names"] == ["consent"]
    answers = {"consent": answer}
    page = survey.next_group(page["group_name"], answers)
    if answer == "Oui":
        assert page["question_names"] == ["feedback"]
        assert page["group_name"] != timer["page"]["group"]
        page = survey.next_group(page["group_name"], dict(answers, feedback="test"))
    assert page["question_names"] == ["closing"]
    assert page["group_name"] == timer["page"]["group"]
