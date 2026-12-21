"""An empty inner gate must never detach the exit from its country check."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_empty_conditions import country_gate
from tests.test_cli_qsf import invoke


def entry():
    data = country_gate(code="FR")
    elements = data["SurveyElements"]
    flow = elements[3]["Payload"]["Flow"]
    intro, gate, rest = flow
    page = dict(Type="Standard", ID="BL_check", FlowID="FL_check")
    elements[2]["Payload"].append(dict(
        ID="BL_check", BlockElements=[dict(Type="Question", QuestionID="QID3")]
    ))
    item = deepcopy(elements[1])
    item["PrimaryAttribute"] = item["Payload"]["QuestionID"] = "QID3"
    item["Payload"]["DataExportTag"] = "check"
    elements.append(item)

    def peer(qid, operator):
        locator = f"q://{qid}/SelectableChoice/3"
        test = dict(Type="Expression", LogicType="Question", Operator=operator,
                    QuestionID=qid, QuestionIDFromLocator=qid,
                    ChoiceLocator=locator, LeftOperand=locator)
        end = deepcopy(gate["Flow"][0]["Flow"][0])
        end["FlowID"] = "FL_end_" + qid
        end["Options"]["EOSMessage"] = "MS_" + qid
        return dict(Type="Branch", FlowID="FL_" + qid, Flow=[end],
                    BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": test}})

    flow[:] = [intro, gate, peer("QID1", "Selected"), page, peer("QID3", "NotSelected"), rest]
    return data, flow


def test_warning_and_precedence(tmp_path):
    data, _ = entry()
    before = deepcopy(data)
    result = import_qsf(data)
    assert result.inferred_country_screens == [dict(
        kind="inferred_country_screen", flow_id="FL_missing", parent_flow_id="FL_gate",
        operator="NotEqualTo", country_code="FR", exit_flow_id="FL_end",
        peer_flow_ids=["FL_QID1", "FL_QID3"],
    )]
    assert any(d.feature == "InferredCountryScreen" for d in result.diagnostics)
    assert not any(d.feature == "BranchLogic" for d in result.diagnostics)
    manifest = result.empty_branch_conditions["FL_missing"]
    assert manifest["take_branch"] is None
    assert not result.assignments
    for decision in (None, True, False):
        current = result
        if decision is not None:
            current = import_qsf(data, empty_branch_conditions={
                "FL_missing": dict(manifest, take_branch=decision)
            })
            assert not current.inferred_country_screens
            assert not any(d.feature == "InferredCountryScreen" for d in current.diagnostics)
        assert data == before and result.source == current.source
        survey = Survey.from_dict(current.survey.to_dict())
        exit_row, = [e for e in current.flow_endings if e["flow_id"] == "FL_end"]
        index = survey.question_names.index(exit_row["question"])
        rule, = [r for r in survey.rule_collection.non_default_rules if r.current_q == index and r.before_rule]
        for country in ("FR", "BE", "", None):
            fields = {"scenario." + current.country_code_field: country} if country is not None else {}
            assert bool(rule.evaluate(fields)) == (country != "BE" or decision is False)
    source = tmp_path / "panel.qsf"
    source.write_text(json.dumps(data))
    cmd, output = invoke(source, tmp_path / "panel.ep")
    assert cmd.exit_code == 0
    assert output["data"]["inferred_country_screens"] == result.inferred_country_screens
    assert any(w["code"] == "QSF_INFERRED_COUNTRY_SCREEN" for w in output["warnings"])
    saved = json.loads((tmp_path / "panel.ep.qsf-report.json").read_text())
    assert saved["inferred_country_screens"] == result.inferred_country_screens
    path = tmp_path / "strict.ep"
    cmd, output = invoke(source, path, "--strict")
    assert cmd.exit_code != 0 and not path.exists()


@pytest.mark.parametrize("case", [
    "one_peer", "different_library", "same_message", "wrong_item", "hidden", "named",
    "second_action", "redirect", "quota", "discard", "partial", "equality", "no_code",
    "unrelated_page", "late", "invalid_choice", "duplicate", "compound", "conditional_item", "second_country",
])
def test_unconfirmed_gate_stays_unresolved(case):
    data, flow = entry()
    gate = flow[1]
    empty = gate["Flow"][0]
    exit_options = empty["Flow"][0]["Options"]
    peer = flow[2]
    term = peer["BranchLogic"]["0"]["0"]
    if case == "one_peer":
        del flow[4]
    elif case == "different_library":
        exit_options["EOSMessageLibrary"] = "UR_other"
    elif case == "same_message":
        exit_options["EOSMessage"] = "MS_QID1"
    elif case == "wrong_item":
        term["QuestionID"] = "QID3"
    elif case == "hidden":
        term["_HiddenExpression"] = True
    elif case == "named":
        empty["Description"] = "Disabled for pilot"
    elif case == "second_action":
        empty["Flow"].append(dict(Type="EndSurvey", FlowID="FL_extra"))
    elif case == "redirect":
        exit_options.update(SurveyTermination="Redirect", EOSRedirectURL="https://example.org")
    elif case == "quota":
        exit_options["ResponseFlag"] = "QuotaMet"
    elif case == "discard":
        exit_options.update(IgnoreResponse="Yes", CountQuotas="No")
    elif case == "partial":
        empty["BranchLogic"]["0"] = {"Type": "If"}
    elif case == "equality":
        gate["BranchLogic"]["0"]["0"]["Operator"] = "EqualTo"
    elif case == "no_code":
        gate["BranchLogic"]["0"]["0"]["RightOperand"] = ""
    elif case == "unrelated_page":
        flow.insert(2, flow.pop())
    elif case == "late":
        flow.append(flow.pop(1))
    elif case == "invalid_choice":
        term["ChoiceLocator"] = term["LeftOperand"] = "q://QID1/SelectableChoice/111"
    elif case == "duplicate":
        flow[4]["FlowID"] = flow[2]["FlowID"]
    elif case == "compound":
        peer["BranchLogic"]["0"]["1"] = dict(term, Conjunction="And")
    elif case == "second_country":
        other = deepcopy(gate)
        other["FlowID"] = "FL_other"
        other["Flow"] = [dict(empty["Flow"][0], FlowID="FL_other_end")]
        flow.append(other)
    elif case == "conditional_item":
        data["SurveyElements"][-1]["Payload"]["DisplayLogic"] = deepcopy(peer["BranchLogic"])
    report = import_qsf(data)
    assert not report.inferred_country_screens
    assert any(d.feature == "BranchLogic" and d.source_id == "FL_missing" for d in report.diagnostics)
