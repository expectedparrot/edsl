"""Replay conflicting automatic quota exits with an author-supplied priority."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_direct_quotas import automatic
from tests.surveys.test_qsf_segment_quotas import second_counter
from tests.surveys.test_qsf_stratified_allocation import branch, run


def conflict(first_limit=0, second_limit=0):
    data = automatic(first_limit, CountQuotas="No")
    second = second_counter(data)
    second["Occurrences"] = second_limit
    second["EndSurveyOptions"] = {}
    return data


@pytest.mark.parametrize("priority", [None, ["QO_A"], ["QO_B"]])
def test_no_implicit_tie_break_or_partial_writes(priority):
    report = import_qsf(conflict(), allocation_scope="tie", quota_exit_priority=priority)
    assert report.quota_exit_conflicts == [
        dict(after="gender", count_on_exit={"QO_A": False, "QO_B": True})
    ]
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes


@pytest.mark.parametrize("priority", [
    "QO_A", ["QO_A", "QO_A"], ["QO_A", "unknown"], [], [None], {"QO_B", "QO_A"},
])
def test_reject_invalid_priority(priority):
    with pytest.raises(ValueError, match="quota_exit_priority"):
        import_qsf(conflict(), allocation_scope="tie", quota_exit_priority=priority)


def test_reject_missing_scope_and_passive_id():
    with pytest.raises(ValueError, match="allocation_scope"):
        import_qsf(conflict(), quota_exit_priority=["QO_A", "QO_B"])
    data = conflict()
    data["SurveyElements"][-1]["Payload"]["QuotaAction"] = "ForBranching"
    with pytest.raises(ValueError, match="EndCurrentSurvey"):
        import_qsf(data, allocation_scope="tie", quota_exit_priority=["QO_A", "QO_B"])


@pytest.mark.parametrize("limits,order,winner", [
    ((0, 0), ["QO_A", "QO_B"], "QO_A"),
    ((0, 0), ["QO_B", "QO_A"], "QO_B"),
    ((1, 0), ["QO_A", "QO_B"], "QO_B"),
    ((0, 1), ["QO_B", "QO_A"], "QO_A"),
    ((1, 1), ["QO_B", "QO_A"], None),
])
def test_only_full_counters_compete_and_winner_controls_all_writes(limits, order, winner):
    data = conflict(*limits)
    original = deepcopy(data)
    opts = dict(allocation_scope="counts", quota_exit_priority=order)
    report = import_qsf(data, **opts)
    assert data == original and not report.diagnostics and not report.quota_exit_conflicts
    survey = Survey.from_dict(report.survey.to_dict())
    result = run(survey, [("1", "Woman", "")])[0].answer
    assert (result.get("end") == "ok") == (winner is None)
    for plan, limit in zip(report.quotas, limits):
        check, = plan["checks"]
        assert check["exit_priority"] == order.index(plan["quota_id"]) + 1
        assert result[check["question"]] == ("open" if limit else "met")
        assert (result.get(plan["exit_question"]) == "QuotaMet") == (plan["quota_id"] == winner)
        record, = plan["exit_records"]
        assert (result.get(record["question"]) == "counted") == (winner == "QO_B")
        assert (result.get(plan["question"]) == "counted") == (winner is None)


def test_cli_priority_and_survey_constructor(tmp_path):
    data = conflict()
    src = tmp_path / "source.qsf"
    src.write_text(json.dumps(data))
    args = ["surveys", "import-qsf", str(src), "--allocation-scope", "cli", "--output"]
    def imported(name, *options):
        result = CliRunner().invoke(app, [*args, str(tmp_path / name), *options])
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]

    draft = imported("draft.ep")
    assert draft["quota_exit_conflicts"][0]["count_on_exit"] == {"QO_A": False, "QO_B": True}
    ready = imported("ready.ep", "--quota-exit-priority", "QO_B", "--quota-exit-priority", "QO_A")
    assert not ready["quota_exit_conflicts"]
    assert [q["checks"][0]["exit_priority"] for q in ready["completion_quotas"]] == [2, 1]
    survey = Survey.from_qsf(data, strict=True, allocation_scope="cli", quota_exit_priority=["QO_B", "QO_A"])
    assert survey.question_names == Survey.git.load(tmp_path / "ready.ep", sync_coop=False).question_names


def test_disjoint_choices_share_only_identical_redirects():
    redirect = dict(SurveyTermination="Redirect", EOSRedirectURL="https://example.org/panel")
    data = automatic(0, **redirect)
    second = second_counter(data)
    second["EndSurveyOptions"]["CountQuotas"] = "No"
    second["Logic"] = branch("QIDgender", 2, [], "unused")["BranchLogic"]
    third = deepcopy(data["SurveyElements"][-2])
    third["PrimaryAttribute"] = third["Payload"]["ID"] = "QO_C"
    third["Payload"]["Logic"] = branch("QIDgender", 3, [], "unused")["BranchLogic"]
    data["SurveyElements"][-3]["Payload"]["Quotas"].append("QO_C")
    data["SurveyElements"].append(third)
    report = import_qsf(data, allocation_scope="regions")
    assert not report.diagnostics
    a, b, c = report.quotas
    assert a["exit_question"] == c["exit_question"] != b["exit_question"]
    assert all(len(p["exit_records"]) == 1 for p in report.quotas)
    for i, choice in enumerate(["Woman", "Man", "Nonbinary"]):
        answers = run(report.survey, [(str(i), choice, "")])[0].answer
        assert answers[report.quotas[i]["exit_question"]] == "QuotaMet"
        assert [j for j, p in enumerate(report.quotas)
                if answers.get(p["exit_records"][0]["question"]) == "counted"] == ([] if i == 1 else [i])
