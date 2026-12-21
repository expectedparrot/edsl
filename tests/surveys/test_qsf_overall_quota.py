"""Only a corroborated completion gate can supply a missing overall quota."""

from copy import deepcopy
import json

import pytest

from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_quotas import quota_survey
from tests.test_cli_qsf import invoke


def expression(**kwargs):
    return {"Type": "BooleanExpression", "0": {"Type": "If", "0": dict(Type="Expression", **kwargs)}}


def marker(key, **values):
    return dict(Type="EmbeddedData", FlowID=key, EmbeddedData=[
        dict(Type="Custom", Field=field, Value=value) for field, value in values.items()
    ])


def panel():
    data = quota_survey(limit=31)
    root, group, counter = [e["Payload"] for e in data["SurveyElements"][-3:]]
    counter["Name"] = "gc 30"
    counter["Logic"] = expression(LogicType="EmbeddedField", LeftOperand="gc",
                                  Operator="EqualTo", RightOperand="1")
    intro, gate, main = root["Flow"]
    gate["BranchLogic"] = expression(LogicType="Quota", QuotaID="QO_missing", QuotaType="Simple",
                                     QuotaName="Overall_Quota", Operator="QuotaMet",
                                     LeftOperand="qo://QO_missing/QuotaMet")
    gate["Flow"].insert(0, marker("FL_full", gc="3", term="Overall_Quota_Full"))
    root["Flow"] = [marker("FL_entry", campaign="test"), gate, intro, main,
                    marker("FL_finish", gc="1", another="yes"),
                    dict(Type="EndSurvey", FlowID="FL_done", EndingType="Advanced",
                         Options=dict(SurveyTermination="DefaultMessage"))]
    return data, root["Flow"], group, counter


def test_overall_panel_gate(tmp_path):
    data, *_ = panel()
    before = deepcopy(data)
    draft = import_qsf(data, allocation_scope="panel")
    inferred = {"QO_missing": dict(flow_id="FL_check", counter_id="QO_A", limit=31,
                                   completion_id="FL_finish", exit_id="FL_over")}
    assert draft.inferred_quota_references == inferred
    assert any(d.feature == "InferredOverallQuota" for d in draft.diagnostics)
    assert not any(d.feature in ("Quota", "BranchLogic") for d in draft.diagnostics)
    assert not import_qsf(data).inferred_quota_references
    assert draft.quota_references["QO_missing"]["replacement_id"] is None
    choices = deepcopy(draft.quota_references)
    choices["QO_missing"]["replacement_id"] = "QO_A"
    confirmed = import_qsf(data, allocation_scope="panel", quota_references=choices)
    assert not confirmed.inferred_quota_references
    assert not any(d.feature == "InferredOverallQuota" for d in confirmed.diagnostics)
    assert draft.source == confirmed.source and data == before
    assert draft.quotas[0]["limit"] == confirmed.quotas[0]["limit"] == 31
    assert draft.quotas[0]["checks"] == confirmed.quotas[0]["checks"]
    path = tmp_path / "survey.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "panel.ep", "--allocation-scope", "panel")
    assert result.exit_code == 0
    assert receipt["data"]["inferred_quota_references"] == inferred
    assert any(w["code"] == "QSF_INFERRED_OVERALL_QUOTA" for w in receipt["warnings"])
    out = tmp_path / "strict.ep"
    result, _ = invoke(path, out, "--allocation-scope", "panel", "--strict")
    assert result.exit_code != 0 and not out.exists()


@pytest.mark.parametrize("case", [
    "segment", "compound", "counts", "reason", "screen", "finish", "no_count",
    "other_exit", "other_write", "reader", "duplicate", "late", "wrong_field",
    "wrong_limit", "not_met", "locator", "case", "extra_group", "service",
])
def test_abstain_on_other_panel_shapes(case):
    data, flow, group, counter = panel()
    gate = flow[1]
    test = gate["BranchLogic"]["0"]["0"]
    if case == "segment":
        test["QuotaName"] = "Overall men"
    elif case == "compound":
        gate["BranchLogic"]["0"]["1"] = dict(counter["Logic"]["0"]["0"], Conjunction="And")
    elif case == "counts":
        gate["Flow"][1]["Options"]["CountQuotas"] = "Yes"
    elif case == "reason":
        gate["Flow"][0] = marker("FL_full", gc="3", term="Region_Full")
    elif case == "screen":
        gate["Flow"][0]["EmbeddedData"][0]["Value"] = "2"
    elif case == "finish":
        flow[-2] = marker("FL_finish", gc="4")
    elif case == "no_count":
        flow[-1]["Options"]["CountQuotas"] = "No"
    elif case == "other_exit":
        gate["Flow"].append(dict(flow[-1], FlowID="FL_counted"))
    elif case == "other_write":
        flow.insert(3, marker("FL_changed", gc="1"))
    elif case == "reader":
        flow[0]["EmbeddedData"][0]["Value"] = "${qo://QO_missing/QuotaCount}"
    elif case == "duplicate":
        group["Quotas"].append("QO_B")
        data["SurveyElements"].append(dict(
            Element="QO", PrimaryAttribute="QO_B", Payload=dict(counter, ID="QO_B")))
    elif case == "late":
        flow[1], flow[2] = flow[2], flow[1]
    elif case == "wrong_field":
        counter["Logic"]["0"]["0"]["LeftOperand"] = "campaign"
    elif case == "wrong_limit":
        counter["Occurrences"] = 0
    elif case == "not_met":
        test.update(Operator="QuotaNotMet", LeftOperand="qo://QO_missing/QuotaNotMet")
    elif case == "locator":
        test["LeftOperand"] = "qo://QO_A/QuotaMet"
    elif case == "case":
        flow[-2]["EmbeddedData"].append(dict(Type="Custom", Field="GC", Value="2"))
    elif case == "extra_group":
        data["SurveyElements"].append(dict(Element="QG", PrimaryAttribute="QG_other", Payload=group))
    elif case == "service":
        flow.insert(3, dict(Type="WebService", FlowID="FL_external"))
    assert not import_qsf(data, allocation_scope="panel").inferred_quota_references
