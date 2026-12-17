"""Author decisions for otherwise empty predicates stay scoped to the source branch."""

from copy import deepcopy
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
    assert inputs == {"FL_missing": {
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
