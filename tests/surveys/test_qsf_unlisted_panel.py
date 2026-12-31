"""A panel can have a leftover automatic quota outside the only explicit group."""

from copy import deepcopy
import json

import pytest

from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_direct_quotas import automatic
from tests.surveys.test_qsf_segment_quotas import second_counter
from tests.test_cli_qsf import invoke


def panel():
    data = automatic(130, EndingType="Advanced", ResponseFlag="QuotaMet", CountQuotas="No",
                     SurveyTermination="Redirect", EOSRedirectURL="https://panel.example/full")
    group, first = data["SurveyElements"][-2:]
    group["Payload"].update(ID="QG_1", Selected=True)
    first["Payload"].pop("Count")
    first["Payload"]["Name"] = "North"
    second = second_counter(data)
    second["Name"] = "South"
    second["Logic"]["0"]["0"]["ChoiceLocator"] = "q://QIDgender/SelectableChoice/2"
    extra = deepcopy(first)
    extra["PrimaryAttribute"] = "QO_X"
    extra["Payload"].update(
        ID="QO_X", Name="New Quota", Occurrences=100,
        EndSurveyOptions=dict(EndingType="Default", ResponseFlag="QuotaMet", SurveyTermination="DefaultMessage"),
    )
    data["SurveyElements"].append(extra)
    return data


def test_only_group_members_run_in_draft_and_author_can_override(tmp_path):
    data = panel()
    original = deepcopy(data)
    draft = import_qsf(data, allocation_scope="roster")
    info = {"QO_X": dict(group_id="QG_1", include=False, limit=100, listed_id="QO_A", listed_limit=130)}
    assert draft.inferred_quota_membership == info
    assert draft.quota_membership == {"QO_X": dict(group_id="QG_1", include=None, limit=100)}
    assert {q["quota_id"] for q in draft.quotas} == {"QO_A", "QO_B"}
    assert any(d.feature == "InferredQuotaMembership" for d in draft.diagnostics)
    assert not any(d.feature == "Quota" for d in draft.diagnostics)
    assert not import_qsf(data).inferred_quota_membership
    assert data == original
    assert len([e for e in draft.source.metadata["qsf_misc_elements"] if e["Element"] == "QO"]) == 3
    for include in (True, False):
        confirmed = import_qsf(data, allocation_scope="roster", quota_membership={
            "QO_X": dict(draft.quota_membership["QO_X"], include=include)
        })
        assert not confirmed.inferred_quota_membership
        assert bool(confirmed.quota_exit_conflicts) == include
        assert len(confirmed.quotas) == 2 + include
        assert confirmed.source == draft.source
    path = tmp_path / "panel.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "draft.ep", "--allocation-scope", "panel")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["inferred_quota_membership"] == info
    assert any(w["code"] == "QSF_INFERRED_QUOTA_MEMBERSHIP" for w in receipt["warnings"])
    strict = tmp_path / "strict.ep"
    result, _ = invoke(path, strict, "--allocation-scope", "panel", "--strict")
    assert result.exit_code and not strict.exists()


@pytest.mark.parametrize("case", [
    "name", "limit", "counter", "condition", "two_matches", "listed", "no_selection",
    "different_exit", "script", "count", "reference", "additional", "extra_exit", "no_panel", "foreign_group",
])
def test_use_explicit_review_for_any_other_shape(case):
    data = panel()
    group, first, second, extra = (e["Payload"] for e in data["SurveyElements"][-4:])
    if case == "name":
        extra["Name"] = "Overflow"
    elif case == "limit":
        extra["Occurrences"] = 55
    elif case == "counter":
        extra["Count"] = 8
    elif case == "condition":
        extra["Logic"]["0"]["0"]["ChoiceLocator"] = "q://QIDgender/SelectableChoice/3"
    elif case == "two_matches":
        second["Logic"] = first["Logic"]
    elif case == "listed":
        group["Quotas"].append(extra["ID"])
    elif case == "no_selection":
        group["Selected"] = False
    elif case == "different_exit":
        second["EndSurveyOptions"]["EOSRedirectURL"] += "/other"
    elif case == "count":
        first["EndSurveyOptions"]["CountQuotas"] = "Yes"
    elif case == "script":
        data["SurveyElements"][0]["Payload"]["QuestionJS"] = "custom()"
    elif case == "reference":
        data["SurveyElements"][0]["Payload"]["QuestionText"] = "${qo://QO_X/QuotaCount}"
    elif case == "additional":
        group["Quotas"].remove(second["ID"])
    elif case == "extra_exit":
        extra["EndSurveyOptions"]["CountQuotas"] = "No"
    elif case == "no_panel":
        del first["EndSurveyOptions"]
    elif case == "foreign_group":
        group["ID"] = "QG_another"
    report = import_qsf(data, allocation_scope="test")
    assert not report.inferred_quota_membership
    if case != "listed":
        assert not report.quotas
