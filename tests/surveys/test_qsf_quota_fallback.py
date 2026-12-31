"""A branch can redirect an allocation before its final completion is counted."""

from copy import deepcopy
import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import randomizer, set_options
from tests.surveys.test_qsf_piped_writes import write
from tests.surveys.test_qsf_quotas import quota_survey
from tests.surveys.test_qsf_stratified_allocation import branch, run


def fallback():
    data = quota_survey(0)
    elements = data["SurveyElements"]
    root = next(e["Payload"] for e in elements if e["Element"] == "FL")
    intro, screen, last = root["Flow"]
    counter = elements[-1]
    match = dict(
        Type="Expression",
        LogicType="EmbeddedField",
        LeftOperand="store",
        Operator="EqualTo",
        RightOperand="east",
    )
    counter["Payload"]["Logic"]["0"]["0"] = match
    other = deepcopy(counter)
    other["PrimaryAttribute"] = other["Payload"]["ID"] = "QO_B"
    other["Payload"]["Occurrences"] = 3
    other["Payload"]["Logic"]["0"]["0"]["RightOperand"] = "west"
    elements[-2]["Payload"]["Quotas"].append("QO_B")
    elements.append(other)
    screen["BranchLogic"]["0"]["0"] = deepcopy(match)
    screen["Flow"] = [write(3, store="west")]
    draw = randomizer(
        [write(1, store="east"), write(2, store="west")],
        SubSet=1,
        EvenPresentation=True,
    )
    early = branch(
        "QIDgender", 2, [dict(Type="EndSurvey", FlowID="FL_done")], "FL_test"
    )
    root["Flow"] = [intro, early, draw, screen, last]
    return data, root["Flow"]


def test_quota_reassignment_counts_final_destination_and_skips_early_exit(tmp_path):
    data, _ = fallback()
    report = import_qsf(data, allocation_scope="branches")
    assert not report.diagnostics
    east, west = report.quotas
    assert east["nonmatching_endings"] == west["nonmatching_endings"] == ["FL_done"]
    assert east["checks"] and not west["checks"] and west["record_only"]
    assert not east["excluded_endings"]
    path = tmp_path / "fallback.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    stop = run(survey, [("stop", "Man", "")])[0].answer
    assert stop[report.flow_endings[0]["question"]] == "end"
    assert not any(stop.get(q["question"]) for q in report.quotas)
    assert stop.get("qsf_assignment") is None
    rows = run(survey, [("1", "Woman", ""), ("2", "Woman", "")])
    assert {r.answer["qsf_store"] for r in rows} == {"east", "west"}
    for row in rows:
        assert row.answer["qsf_store_2"] == "west"
        assert row.answer[west["question"]] == "counted"
        assert row.answer.get(east["question"]) is None


@pytest.mark.parametrize(
    "change", ["before", "alias", "external", "matches_blank", "unknown"]
)
def test_cannot_assume_a_countable_exit_misses_the_counter(change):
    data, flow = fallback()
    if change == "before":
        flow[1], flow[2] = flow[2], flow[1]
    elif change == "alias":
        flow.insert(0, write(4, Store="east"))
    elif change == "external":
        flow.insert(
            0,
            dict(
                Type="EmbeddedData",
                FlowID="FL_input",
                EmbeddedData=[{"Field": "store", "Type": "Recipient"}],
            ),
        )
    elif change == "matches_blank":
        data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"]["RightOperand"] = ""
    else:
        flow[1]["Flow"][0]["Options"] = {"CountQuotas": "maybe"}
    report = import_qsf(data, allocation_scope="unsafe")
    assert not report.quotas
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_only_later_message_can_qualify_a_completion():
    data, flow = fallback()
    elements = data["SurveyElements"]
    last = next(e for e in elements if e.get("PrimaryAttribute") == "QIDend")
    last["Payload"].update(QuestionType="DB", Selector="TB")
    elements[-1]["Payload"]["Logic"]["0"]["0"] = dict(
        Type="Expression",
        LogicType="Question",
        QuestionID="QIDend",
        ChoiceLocator="q://QIDend/DisplayableQuestion/1",
        Operator="Displayed",
        LeftOperand="q://QIDend/QuestionDisplayed",
    )
    assert len(import_qsf(data, allocation_scope="later").quotas) == 2
    flow.insert(0, flow.pop())
    assert not import_qsf(data, allocation_scope="too_early").quotas


@pytest.mark.parametrize("force", ["ON", "OFF"])
def test_fixed_choice_exposure_after_page_permutation(force):
    from tests.surveys.test_qsf_stratified_allocation import source

    data = source(nested=True)
    elements = data["SurveyElements"]
    root = elements[-1]["Payload"]
    intro, *_, last = root["Flow"]
    test = branch("QIDgender", 1, [last], "FL_visible")
    test["BranchLogic"]["0"]["0"].update(
        Operator="Displayed",
        LeftOperand="q://QIDgender/ChoiceDisplayed/1",
    )
    root["Flow"] = [intro, test]
    elements[0]["Payload"]["Validation"] = {"Settings": {"ForceResponse": force}}
    set_options(data, ["gender", "age"])
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics) == (
        force == "OFF"
    )
    if force == "ON":
        (row,) = run(report.survey, [("1", "Man", "Older")])
        assert row.answer["end"] == "ok"


def test_missing_branch_cannot_turn_into_a_record_only_counter():
    data, flow = fallback()
    bad = deepcopy(flow[-2])
    bad["FlowID"] = "FL_bad"
    bad["BranchLogic"]["0"]["1"]["QuotaID"] = "QO_B"
    bad["Flow"] = []
    flow.insert(-1, bad)
    report = import_qsf(data, allocation_scope="bad")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not any(p.get("question") for p in report.quotas)


def test_cli_reports_fallback_in_import_and_saved_survey(tmp_path):
    source = tmp_path / "fallback.qsf"
    path = tmp_path / "study.ep"
    source.write_text(json.dumps(fallback()[0]))
    runner = CliRunner()
    for args in [
        [
            "import-qsf",
            str(source),
            "--allocation-scope",
            "demo",
            "--output",
            str(path),
        ],
        ["show", str(path)],
    ]:
        result = runner.invoke(app, ["surveys", *args])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["randomization_guides"][0].endswith("/quota-fallback.md")
        assert len(data["completion_quotas"]) == 2
        if args[0] == "import-qsf":
            assert data["completion_quotas"][1]["record_only"]
            assert data["completion_quotas"][0]["nonmatching_endings"] == ["FL_done"]


@pytest.mark.parametrize("limit", [0, 10])
def test_nested_quota_check_keeps_the_incoming_value_if_not_reached(tmp_path, limit):
    data, flow = fallback()
    data["SurveyElements"][-2]["Payload"]["Occurrences"] = limit
    data["SurveyElements"][-1]["Payload"]["Occurrences"] = 0
    outer = flow[-2]
    # Observe East first, then West only if East is full. A skipped read
    # must not let the nested arm fire or erase the saved assignment.
    inner = deepcopy(outer)
    inner["FlowID"] = "FL_inner"
    inner["BranchLogic"]["0"] = {
        "Type": "If",
        "0": dict(
            Type="Expression",
            LogicType="Quota",
            Operator="QuotaMet",
            QuotaID="QO_B",
            LeftOperand="qo://QO_B/QuotaMet",
        ),
    }
    inner["Flow"] = [write(4, store="east")]
    outer["Flow"].append(inner)
    report = import_qsf(data, allocation_scope="nested")
    assert not report.diagnostics
    path = tmp_path / "nested.ep"
    report.survey.git.save(path, sync_coop=False)
    saved = Survey.git.load(path, sync_coop=False)
    east, west = report.quotas
    check = west["checks"][0]["question"]
    for result in run(saved, [("1", "Woman", ""), ("2", "Woman", "")]):
        row = result.answer
        entered = not limit and row["qsf_store"] == "east"
        assert (row.get(check) == "met") == entered
        assert row["qsf_store_2"] == ("west" if entered else row["qsf_store"])
        assert row["qsf_store_3"] == row["qsf_store"]
        plan = east if row["qsf_store"] == "east" else west
        assert row[plan["question"]] == "counted"
