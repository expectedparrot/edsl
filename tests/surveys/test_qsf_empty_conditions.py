"""Author decisions for otherwise empty predicates stay scoped to the source branch."""

from copy import deepcopy
from hashlib import sha256
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_constant_branches import _inactive_gate
from tests.test_cli_qsf import invoke


def example():
    data, group = _inactive_gate()
    data["SurveyEntry"]["SurveyID"] = "SV_example"
    root = data["SurveyElements"][3]["Payload"]
    root["FlowID"] = "FL_root"
    group["0"] = {k: v.replace("QID99", "QID1") if isinstance(v, str) else v
                  for k, v in group["0"].items()}
    gate = root["Flow"][1]
    gate["Flow"] = [{
        "Type": "Branch", "FlowID": "FL_missing",
        "BranchLogic": {"Type": "BooleanExpression"}, "Flow": gate["Flow"],
    }]
    return data


@pytest.mark.parametrize("decision", [False, True])
def test_author_decision_keeps_parent_check_and_original_source(decision):
    data = example()
    original = deepcopy(data)
    draft = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in draft.diagnostics)
    inputs = draft.empty_branch_conditions
    flow = data["SurveyElements"][3]["Payload"]
    digest = sha256(json.dumps(flow, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert inputs == {"FL_missing": {
        "flow_sha256": digest,
        "survey_id": "SV_example", "parent_flow_ids": ["FL_root", "FL_gate"],
        "child_flow_ids": ["FL_end"], "take_branch": None,
    }}
    inputs["FL_missing"]["take_branch"] = decision
    report = import_qsf(data, empty_branch_conditions=inputs)
    assert report.empty_branch_conditions == inputs
    assert report.source.flow.children[1].children[0].branch_logic == {"Type": "BooleanExpression"}
    assert data == original and not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_qsf(data, empty_branch_conditions=inputs)
    inputs["FL_missing"]["take_branch"] = not decision
    assert report.empty_branch_conditions["FL_missing"]["take_branch"] is decision
    for answer in ("Oui", "Non"):
        session = Survey.from_dict(survey.to_dict()).start_session()
        session.answer("consent", answer)
        session.forward()
        assert session.current_name == (
            report.flow_endings[0]["question"] if decision and answer == "Non" else "feedback"
        )


@pytest.mark.parametrize("bad", [None, 0, 1, "true", "False", {}, []])
def test_decision_requires_explicit_boolean(bad):
    data = example()
    inputs = import_qsf(data).empty_branch_conditions
    inputs["FL_missing"]["take_branch"] = bad
    with pytest.raises(ValueError, match="take_branch"):
        import_qsf(data, empty_branch_conditions=inputs)


@pytest.mark.parametrize("case", ["survey", "duplicate_parent", "no_id", "parent", "child", "existing", "duplicate", "empty",
                                  "partial", "randomizer", "unreachable", "unknown"])
def test_reject_stale_or_ambiguous_inputs(case):
    data = example()
    inputs = import_qsf(data).empty_branch_conditions
    inputs["FL_missing"]["take_branch"] = False
    flow = data["SurveyElements"][3]["Payload"]["Flow"]
    parent = flow[1]
    branch = parent["Flow"][0]
    if case == "survey":
        data["SurveyEntry"]["SurveyID"] = "SV_other"
    elif case == "duplicate_parent":
        flow[0]["FlowID"] = parent["FlowID"]
        assert not import_qsf(data).empty_branch_conditions
    elif case == "no_id":
        del data["SurveyEntry"]["SurveyID"]
        assert not import_qsf(data).empty_branch_conditions
    elif case == "parent":
        parent["FlowID"] = "FL_other"
    elif case == "child":
        branch["Flow"][0]["FlowID"] = "FL_other"
    elif case == "existing":
        branch["BranchLogic"] = parent["BranchLogic"]
    elif case == "duplicate":
        flow[0]["FlowID"] = "FL_missing"
    elif case == "empty":
        branch["Flow"].clear()
    elif case == "partial":
        branch["BranchLogic"]["0"] = {"Type": "If"}
    elif case == "randomizer":
        parent.update(Type="BlockRandomizer", SubSet=1, EvenPresentation=False)
        del parent["BranchLogic"]
    elif case == "unreachable":
        flow.insert(1, {"Type": "EndSurvey", "FlowID": "FL_before"})
    elif case == "unknown":
        inputs["FL_other"] = inputs.pop("FL_missing")
    with pytest.raises(ValueError, match="FL_missing|FL_other"):
        import_qsf(data, empty_branch_conditions=inputs)


def test_unconfirmed_decisions_stay_in_review():
    data = example()
    flow = data["SurveyElements"][3]["Payload"]["Flow"]
    other = deepcopy(flow[1]["Flow"][0])
    other["FlowID"] = "FL_second"
    other["Flow"][0]["FlowID"] = "FL_stop"
    flow.insert(2, other)
    inputs = import_qsf(data).empty_branch_conditions
    inputs.pop("FL_second")
    inputs["FL_missing"]["take_branch"] = True
    report = import_qsf(data, empty_branch_conditions=inputs)
    assert report.empty_branch_conditions["FL_second"]["take_branch"] is None
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_cli_records_inputs_and_rejects_repeated_ids(tmp_path):
    path = tmp_path / "study.qsf"
    path.write_text(json.dumps(example()))
    _, receipt = invoke(path, tmp_path / "draft.ep")
    inputs = receipt["data"]["empty_branch_conditions"]
    inputs["FL_missing"]["take_branch"] = True
    decisions = tmp_path / "decisions.json"
    decisions.write_text(json.dumps(inputs))
    option = "--empty-branch-conditions"
    result, receipt = invoke(path, tmp_path / "live.ep", option, str(decisions))
    assert result.exit_code == 0, result.output
    assert receipt["data"]["empty_branch_conditions"] == inputs
    document = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())
    assert document["empty_branch_conditions"] == inputs
    decisions.write_text('{"FL_missing": {},' + json.dumps(inputs)[1:])
    result, _ = invoke(path, tmp_path / "invalid.ep", option, str(decisions))
    assert result.exit_code and "Duplicate key" in result.output
    assert not (tmp_path / "invalid.ep").exists()


def country_gate(code="US", operator="NotEqualTo"):
    data = example()
    parent = data["SurveyElements"][3]["Payload"]["Flow"][1]
    parent["BranchLogic"]["0"]["0"] = dict(
        LogicType="GeoIP", Type="Expression", LeftOperand="loc://CountryCode",
        RightOperand=code, Operator=operator,
    )
    end = parent["Flow"][0]["Flow"][0]
    end.update(EndingType="Advanced", Options={
        "Advanced": "true", "SurveyTermination": "DisplayMessage",
        "EOSMessage": "MS_test", "EOSMessageLibrary": "UR_test", "ResponseFlag": "Screened",
    })
    return data


@pytest.mark.parametrize("code,operator", [("US", "NotEqualTo"), ("CA", "EqualTo")])
def test_empty_screen_examples_match_saved_routes(tmp_path, code, operator):
    data = country_gate(code, operator)
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "draft.ep")
    assert result.exit_code == 0, result.output
    entry = receipt["data"]["empty_branch_conditions"]["FL_missing"]
    assert entry["take_branch"] is None
    preview = entry["country_screen"]
    assert preview["parent_flow_id"] == "FL_gate" and preview["exit_flow_id"] == "FL_end"
    assert preview["country_code"] == code and preview["operator"] == operator
    assert preview["response_flag"] == "Screened" and "MS_test" not in json.dumps(preview)
    cases = preview["when_parent_reached"]
    assert {r["country_code"] for r in cases} == {"US", "CA", ""}
    for take in (True, False):
        report = import_qsf(data, empty_branch_conditions={"FL_missing": dict(entry, take_branch=take)})
        saved = Survey.from_dict(report.survey.to_dict())
        stop, = report.flow_endings
        assert stop["response_flag"] == "Screened"
        index = saved.question_names.index(stop["question"])
        rule, = [r for r in saved.rule_collection.non_default_rules if r.current_q == index and r.before_rule]
        for row in cases:
            value = row["country_code"]
            skip = rule.evaluate({"scenario." + report.country_code_field: value})
            expected = "FL_end" if take and value == "CA" else None
            assert (None if skip else stop["flow_id"]) == expected
            assert row["exit_if_true" if take else "exit_if_false"] == expected


@pytest.mark.parametrize("case", ["country", "operator", "ending", "sibling", "stale", "tamper", "message"])
def test_reject_stale_decision_even_if_ids_are_unchanged(case):
    data = country_gate()
    decisions = import_qsf(data).empty_branch_conditions
    entry = decisions["FL_missing"]
    entry["take_branch"] = True
    flow = data["SurveyElements"][3]["Payload"]["Flow"]
    parent = flow[1]
    options = parent["Flow"][0]["Flow"][0]["Options"]
    if case == "country":
        parent["BranchLogic"]["0"]["0"]["RightOperand"] = "CA"
    elif case == "operator":
        parent["BranchLogic"]["0"]["0"]["Operator"] = "EqualTo"
    elif case == "ending":
        options["ResponseFlag"] = "QuotaMet"
    elif case == "message":
        options["EOSMessage"] = "MS_other"
    elif case == "sibling":
        flow[0], flow[2] = flow[2], flow[0]
    elif case == "tamper":
        entry["country_screen"]["when_parent_reached"][0]["exit_if_true"] = "FL_end"
    else:
        del entry["flow_sha256"]
    with pytest.raises(ValueError, match="FL_missing"):
        import_qsf(data, empty_branch_conditions=decisions)


@pytest.mark.parametrize("case", ["compound", "empty", "unknown", "quota", "discard", "second_action"])
def test_country_examples_require_a_single_supported_screen(case):
    data = country_gate()
    parent = data["SurveyElements"][3]["Payload"]["Flow"][1]
    options = parent["Flow"][0]["Flow"][0]["Options"]
    group = parent["BranchLogic"]["0"]
    if case == "compound":
        group["1"] = dict(group["0"], RightOperand="CA", Conjunction="And")
    elif case in ("empty", "unknown"):
        group["0"]["RightOperand"] = "" if case == "empty" else "XX"
    elif case == "quota":
        options["ResponseFlag"] = "QuotaMet"
    elif case == "discard":
        options["IgnoreResponse"] = "Yes"
        options["CountQuotas"] = "No"
    else:
        parent["Flow"].append({"Type": "EndSurvey", "FlowID": "FL_other"})
    entry = import_qsf(data).empty_branch_conditions["FL_missing"]
    assert "country_screen" not in entry
