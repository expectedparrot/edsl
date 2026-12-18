from copy import deepcopy
import json

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


def logic(*terms):
    return {"Type": "BooleanExpression", "0": {
        "Type": "If", **{str(i): term for i, term in enumerate(terms)}
    }}


def exposure(qid, **extra):
    return dict(Type="Expression", LogicType="Question", Operator="Displayed", QuestionID=qid,
                LeftOperand=f"q://{qid}/QuestionDisplayed",
                ChoiceLocator=f"q://{qid}/DisplayableQuestion/1", **extra)


def dormant():
    data = instrument()
    dependent = dict(Type="Expression", LogicType="Quota", QuotaID="first",
                     Operator="QuotaMet", LeftOperand="qo://first/QuotaMet")
    for key, action, condition in [
        ("closed", "DontDisplaySurvey", logic(dependent)),
        ("first", "DontDisplayBlock", logic(exposure("removed"), exposure("QID1", Conjuction="And"))),
    ]:
        data["SurveyElements"].append(dict(
            Element="QO", PrimaryAttribute=key,
            Payload=dict(ID=key, LogicType="Simple", Logic=condition, QuotaAction=action, Occurrences=1),
        ))
    return data


def test_empty_dependency_chain_has_a_checkable_proof_and_no_state(tmp_path):
    data = dormant()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="test")
    assert original == data
    first, second = report.inactive_quotas
    assert first["unplaced_qids"] == ["removed"]
    assert second["unmet_quota_ids"] == ["first"]
    assert not report.quotas and not report.survey._state_before_writes
    assert report.survey.to_dict() == import_qsf(instrument()).survey.to_dict()
    path = tmp_path / "study.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, ["surveys", "import-qsf", str(path),
                                     "--output", str(tmp_path / "out.ep")])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["inactive_quotas"] == report.inactive_quotas


@pytest.mark.parametrize("case", ["or", "live", "cycle", "zero", "count", "negative", "locator", "scheduled"])
def test_every_counter_must_be_provably_unreachable(case):
    data = dormant()
    dependent, first = [e["Payload"] for e in data["SurveyElements"][-2:]]
    group = first["Logic"]["0"]
    if case == "or":
        group["1"]["Conjuction"] = "Or"
    if case == "live":
        group["0"] = exposure("QID2")
    if case == "cycle":
        group["0"] = dict(dependent["Logic"]["0"]["0"], QuotaID="closed", LeftOperand="qo://closed/QuotaMet")
    if case == "zero":
        first["Occurrences"] = 0
    if case == "count":
        first["Count"] = 1
    if case == "negative":
        group["0"]["Operator"] = "NotDisplayed"
    if case == "locator":
        group["0"]["ChoiceLocator"] = "q://QID1/DisplayableQuestion/1"
    if case == "scheduled":
        first["QuotaSchedule"] = {"Reset": "daily"}
    report = import_qsf(data, allocation_scope="test")
    assert not report.inactive_quotas
    assert any(d.feature == "Quota" for d in report.diagnostics)


def test_unplaced_cross_quota_checks_every_cell():
    data = dormant()
    data["SurveyElements"].pop(-2)
    first = data["SurveyElements"][-1]["Payload"]

    def choice(qid):
        return logic(dict(Type="Expression", LogicType="Question", Operator="Selected", QuestionID=qid,
                          ChoiceLocator=f"q://{qid}/SelectableChoice/1", Conjuction="50%"))

    first.update(LogicType="Cross", Logic=[choice("missing")], QuotaAction="ForBranching",
                 CrossLogicDef=[dict(Occurrences=1.5, Logic=choice("missing"))])
    assert import_qsf(data).inactive_quotas[0]["unplaced_qids"] == ["missing"]
    first["CrossLogicDef"].append(dict(Occurrences=1.5, Logic=choice("QID1")))
    assert not import_qsf(data).inactive_quotas
