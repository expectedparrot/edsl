"""Check computed quota timing, overlapping cells, and explicit counter repair."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_direct_quotas import automatic
from tests.surveys.test_qsf_quotas import quota_survey
from tests.surveys.test_qsf_segment_quotas import second_counter
from tests.surveys.test_qsf_stratified_allocation import run, source
from tests.test_cli_qsf import invoke


def cells():
    data = source(nested=True)
    elements = data["SurveyElements"]
    intro, *_, end = elements[-1]["Payload"]["Flow"]
    elements[1]["Payload"]["GradingData"] = [
        dict(ChoiceID=str(i), Grades={"SC_age": str(i), "SC_other": str(3 - i)})
        for i in [1, 2]
    ]
    fields = [
        dict(Type="Custom", Field=field, Value="${gr://SC_" + tag + "/Score}")
        for field, tag in [("band", "age"), ("other", "other")]
    ]
    write = dict(Type="EmbeddedData", FlowID="FL_scores", EmbeddedData=fields)
    elements[-1]["Payload"]["Flow"] = [intro, write, end]
    elements.extend(automatic(1, CountQuotas="No")["SurveyElements"][-2:])
    first = elements[-1]["Payload"]
    first["Logic"]["0"]["1"] = dict(
        Type="Expression",
        LogicType="EmbeddedField",
        LeftOperand="band",
        Operator="EqualTo",
        RightOperand="1",
        Conjunction="And",
    )
    second = second_counter(data)
    second["Logic"]["0"]["1"]["RightOperand"] = "2"
    second["EndSurveyOptions"]["CountQuotas"] = "Yes"
    return data, first, second


def test_wait_for_whole_score_page_then_use_the_matching_counter():
    data, _, _ = cells()
    report = import_qsf(data, allocation_scope="ages")
    assert not [d for d in report.diagnostics if d.feature == "Quota"]
    (plan,) = [a for a in report.assignments if a["kind"] == "score_field_write"]
    a, b = report.quotas
    for quota in (a, b):
        (check,) = quota["checks"]
        assert check["after"] == plan["fields"]["other"]
    assert not report.quota_exit_conflicts
    survey = Survey.from_dict(report.survey.to_dict())
    for i, (age, selected, other) in enumerate([("Younger", a, b), ("Older", b, a)]):
        admitted = run(survey, [(str(i), "Woman", age)])[0].answer
        assert admitted[selected["question"]] == "counted"
        assert not admitted.get(other["question"])
        rejected = run(survey, [(str(i + 2), "Woman", age)])[0].answer
        assert rejected[selected["exit_question"]] == "QuotaMet"
        assert not rejected.get("end")
    assert run(survey, [("other", "Man", "Younger")])[0].answer["end"] == "ok"


@pytest.mark.parametrize(
    "case", ["same_cell", "broad_cell", "or", "changed_after", "unknown_score"]
)
def test_score_cannot_establish_a_unique_safe_automatic_check(case):
    data, first, second = cells()
    tests = first["Logic"]["0"]
    if case == "same_cell":
        tests["1"]["RightOperand"] = "2"
    elif case == "broad_cell":
        tests["0"] = dict(tests.pop("1"), RightOperand="2")
        del tests["0"]["Conjunction"]
    elif case == "or":
        tests["1"]["Conjunction"] = "Or"
    elif case == "changed_after":
        flow = data["SurveyElements"][-4]["Payload"]["Flow"]
        flow.append(
            dict(
                Type="EmbeddedData",
                FlowID="FL_again",
                EmbeddedData=[dict(Field="band", Type="Custom", Value="1")],
            )
        )
    elif case == "unknown_score":
        flow = data["SurveyElements"][-4]["Payload"]["Flow"]
        flow[1]["EmbeddedData"][0]["Value"] = "${gr://SC_unknown/Score}"
    result = import_qsf(data, allocation_scope="unsafe")
    assert any(d.feature == "Quota" for d in result.diagnostics)
    assert not result.survey._state_before_writes


def stale_counter():
    data = quota_survey()
    test = data["SurveyElements"][-3]["Payload"]["Flow"][1]["BranchLogic"]["0"]["1"]
    test.update(QuotaID="QO_old", LeftOperand="qo://QO_old/QuotaMet")
    return data


def test_branch_counter_confirmation_preserves_the_source_and_limit(tmp_path):
    data = stale_counter()
    before = deepcopy(data)
    draft = import_qsf(data, allocation_scope="stale")
    decisions = draft.quota_references
    assert decisions["QO_old"]["replacement_id"] is None
    assert decisions["QO_old"]["counter_limits"] == {"QO_A": 1}
    assert not draft.survey._state_before_writes
    decisions["QO_old"]["replacement_id"] = "QO_A"
    report = import_qsf(data, allocation_scope="stale", quota_references=decisions)
    assert data == before and report.source == draft.source
    assert report.quota_references == decisions
    assert not any(d.feature in ("Quota", "BranchLogic") for d in report.diagnostics)
    assert report.quotas[0]["checks"][0]["flow_id"] == "FL_check"
    source_path = tmp_path / "study.qsf"
    source_path.write_text(json.dumps(data))
    mapping = tmp_path / "ids.json"
    mapping.write_text(json.dumps(decisions))
    result, envelope = invoke(
        source_path,
        tmp_path / "restored.ep",
        "--allocation-scope",
        "stale",
        "--quota-references",
        str(mapping),
    )
    assert result.exit_code == 0
    assert envelope["data"]["quota_references"] == decisions


@pytest.mark.parametrize(
    "case",
    [
        "no_scope",
        "bad_target",
        "limit",
        "changed_logic",
        "stale",
        "extra",
        "wrong_locator",
    ],
)
def test_reject_stale_or_unconfirmed_quota_identifiers(case):
    data = stale_counter()
    config = import_qsf(data, allocation_scope="x").quota_references
    config["QO_old"]["replacement_id"] = "QO_A"
    if case == "bad_target":
        config["QO_old"]["replacement_id"] = "QO_B"
    if case == "extra":
        config["QO_A"] = dict(config["QO_old"])
    if case == "limit":
        data["SurveyElements"][-1]["Payload"]["Occurrences"] = 2
    if case == "changed_logic":
        data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"]["ChoiceLocator"] = (
            "q://QIDgender/SelectableChoice/3"
        )
    if case == "wrong_locator":
        data["SurveyElements"][-3]["Payload"]["Flow"][1]["BranchLogic"]["0"]["1"][
            "LeftOperand"
        ] = "qo://QO_A/QuotaMet"
    if case == "stale":
        data = quota_survey()
    with pytest.raises(ValueError, match="quota|replacement_id"):
        import_qsf(
            data,
            allocation_scope=None if case == "no_scope" else "x",
            quota_references=config,
        )
