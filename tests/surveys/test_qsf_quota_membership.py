"""Unlisted counters require confirmation and incoming flags have their own boundary."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_direct_quotas import automatic
from tests.surveys.test_qsf_quota_priority import conflict
from tests.surveys.test_qsf_stratified_allocation import run
from tests.test_cli_qsf import invoke


def unlisted():
    data = conflict()
    group = data["SurveyElements"][-3]["Payload"]
    group.update(ID="QG_1", Quotas=["QO_A"])
    return data


@pytest.mark.parametrize("include", [False, True])
def test_cli_preserves_unlisted_counter_and_requires_author_input(tmp_path, include):
    data = unlisted()
    original = deepcopy(data)
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    draft = import_qsf(data, allocation_scope="test")
    assert not draft.quotas and not draft.survey._state_before_writes
    assert draft.quota_membership == {"QO_B": dict(group_id="QG_1", limit=0, include=None)}
    assert any(d.feature == "Quota" for d in draft.diagnostics)
    choices = {"QO_B": dict(draft.quota_membership["QO_B"], include=include)}
    decision = tmp_path / "group.json"
    decision.write_text(json.dumps(choices))
    result, receipt = invoke(path, tmp_path / "confirmed.ep", "--allocation-scope", "study",
                             "--quota-membership", str(decision))
    assert result.exit_code == 0, result.output
    assert receipt["data"]["quota_membership"] == choices
    report = import_qsf(data, allocation_scope="test", quota_membership=choices)
    assert len(report.quotas) == 1 + include
    assert bool(report.quota_exit_conflicts) == include
    assert len([e for e in report.source.metadata["qsf_misc_elements"] if e["Element"] == "QO"]) == 2
    assert original == data


@pytest.mark.parametrize("bad", [None, 1, "false", False, "extra", "reference", "repeated", "limit", "group"])
def test_no_stale_incomplete_or_unscoped_memberships(bad):
    data = unlisted()
    choice = dict(group_id="QG_1", limit=0, include=False)
    decisions = {"QO_B": choice}
    if bad == "extra":
        decisions["QO_A"] = choice
    elif bad == "reference":
        data["SurveyElements"][0]["Payload"]["QuestionText"] = "See QO_B"
    elif bad == "repeated":
        data["SurveyElements"][-3]["Payload"]["Quotas"].append("QO_A")
    elif bad == "group":
        choice["group_id"] = "QG_other"
    elif bad == "limit":
        choice["limit"] = 1
    elif bad is not False:
        choice["include"] = bad
    with pytest.raises(ValueError):
        import_qsf(data, allocation_scope=None if bad is False else "scope", quota_membership=decisions)


def panel(limit=0):
    data = automatic(limit, CountQuotas="No")
    flow = next(e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL")
    flow.insert(0, dict(Type="EmbeddedData", FlowID="FL_panel",
                        EmbeddedData=[dict(Type="Recipient", Field="ready")]))
    flow.append(dict(Type="EmbeddedData", FlowID="FL_set",
                     EmbeddedData=[dict(Type="Custom", Field="ready", Value="yes")]))
    condition = data["SurveyElements"][-1]["Payload"]["Logic"]["0"]
    condition["1"] = dict(LogicType="EmbeddedField", Type="Expression", Operator="EqualTo",
                          LeftOperand="ready", RightOperand="yes", Conjunction="And")
    return data, flow


def test_check_on_submit_then_recheck_at_the_qualifying_write():
    data, _ = panel()
    report = import_qsf(data, allocation_scope="incoming")
    plan, = report.quotas
    first, second = plan["checks"]
    assert plan["recipient_gate"] == {"ready": ["qsf_ready", "qsf_ready_2"]}
    assert (first["after"], second["after"]) == ("gender", "qsf_ready_2")
    survey = Survey.from_dict(report.survey.to_dict())
    answer = run(survey, [("1", "Woman", "")])[0].answer
    assert answer.get(first["question"]) is None and answer["end"] == "ok"
    assert answer[second["question"]] == "met" and answer[second["exit_question"]] == "QuotaMet"
    assert answer.get(plan["question"]) is None


@pytest.mark.parametrize("bad", ["different", "earlier", "third", "opaque", "collision"])
def test_ambiguous_replacement_does_not_install_automatic_exits(bad):
    data, flow = panel()
    if bad == "different":
        flow[-1]["EmbeddedData"][0]["Value"] = "no"
    elif bad == "earlier":
        flow.insert(1, flow.pop())
    elif bad == "third":
        flow.append(dict(flow[-1], FlowID="FL_again"))
    else:
        target = "ready" if bad == "collision" else "unproven target"
        flow.insert(0, dict(Type="WebService", FlowID="FL_external", Method="GET", FireAndForget=False,
                            StringifyValues=True, URL="https://example.org",
                            ResponseMap=[dict(key=target, value=target)]))
    report = import_qsf(data, allocation_scope="ambiguous")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes


@pytest.mark.parametrize("per_page", [0, 1])
def test_only_a_single_full_shuffled_page_has_a_fixed_submit_boundary(per_page):
    data, flow = panel()
    flow.insert(0, dict(Type="WebService", FlowID="FL_external", Method="GET", FireAndForget=False,
                        StringifyValues=True, URL="https://example.org",
                        ResponseMap=[dict(key="F-1-2", value="F-1-2")]))
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    blocks[0]["BlockElements"].extend(blocks[1]["BlockElements"])
    blocks[0]["Options"] = {
        "RandomizeQuestions": "RandomWithXPerPage",
        "Randomization": {"Advanced": {"QuestionsPerPage": per_page}},
    }
    report = import_qsf(data, allocation_scope="pages")
    plan, = report.quotas
    if per_page:
        assert any(d.feature == "Quota" for d in report.diagnostics)
        assert not report.survey._state_before_writes
    else:
        assert report.survey.question_order["blocks"][0]["method"] == "permute"
        assert [check["after"] for check in plan["checks"]] == ["control", "qsf_ready_2"]
