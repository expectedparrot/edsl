"""An evidence-backed draft still needs confirmation and an unchanged source manifest."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_display_sequences import save, spss, table
from tests.surveys.test_qsf_order_evidence import evidence, study
from tests.test_cli_qsf import invoke


@pytest.mark.parametrize("kind", ["csv", "sav", "ranks"])
def test_recorded_order_draft(kind, tmp_path, monkeypatch):
    data = study()
    original = deepcopy(data)
    if kind == "sav":
        spss(monkeypatch, [1, 2])
        path = tmp_path / "evidence.sav"
        path.touch()
    else:
        path = evidence(tmp_path) if kind == "ranks" else save(tmp_path, table())
    review = import_qsf(data, order_evidence=path)
    assert not review.applied_order_evidence
    proposal = review.proposed_choice_layouts
    draft = import_qsf(data, order_evidence=path, apply_order_evidence=True)
    assert draft.applied_order_evidence == proposal
    assert not draft.proposed_choice_layouts
    assert draft.order_evidence == review.order_evidence
    assert draft.choice_layouts == review.choice_layouts
    assert draft.choice_layouts["QIDtarget"]["randomization"] is None
    assert any(d.feature == "AppliedOrderEvidence" and d.source_id == "QIDtarget" for d in draft.diagnostics)
    confirmed = import_qsf(data, choice_layouts=proposal, order_evidence=path)
    assert not confirmed.applied_order_evidence and not confirmed.proposed_choice_layouts
    assert confirmed.order_evidence == draft.order_evidence
    assert draft.survey.to_dict() == confirmed.survey.to_dict()
    assert draft.humanize_schema == confirmed.humanize_schema
    assert data == original
    with pytest.warns(UserWarning, match="review finding"):
        saved = Survey.from_qsf(data, order_evidence=path, apply_order_evidence=True)
    assert set(saved.questions_to_randomize) == ({"control", "target"} if kind == "ranks" else {"control"})
    with pytest.raises(ValueError, match="review finding"):
        Survey.from_qsf(data, order_evidence=path, apply_order_evidence=True, strict=True)
    source = tmp_path / "study.qsf"
    source.write_text(json.dumps(data))
    args = ["--order-evidence", str(path), "--apply-order-evidence"]
    dest = tmp_path / "draft.json"
    result, receipt = invoke(source, dest, *args)
    assert result.exit_code == 0, result.output
    assert receipt["data"]["applied_order_evidence"] == proposal
    assert any(w["code"] == "QSF_APPLIED_ORDER_EVIDENCE" for w in receipt["warnings"])
    local = (tmp_path / "draft.json.qsf-report.json").read_text()
    assert json.loads(local)["applied_order_evidence"] == proposal
    output = local + dest.read_text() + result.output
    assert all(text not in output for text in ("private note", "private text", '"private"'))
    strict = tmp_path / "strict.ep"
    result, _ = invoke(source, strict, *args, "--strict")
    assert result.exit_code and not strict.exists()


def test_require_one_source_of_orders(tmp_path):
    path = save(tmp_path, table())
    review = import_qsf(study(), order_evidence=path)
    with pytest.raises(ValueError, match="without choice_layouts"):
        import_qsf(study(), order_evidence=path, apply_order_evidence=True, choice_layouts=review.proposed_choice_layouts)
    with pytest.raises(ValueError, match="requires order_evidence"):
        import_qsf(study(), apply_order_evidence=True)
    with pytest.raises(ValueError, match="boolean"):
        import_qsf(study(), order_evidence=path, apply_order_evidence="false")


@pytest.mark.parametrize("case", ["another", "low", "contradiction", "no_control"])
def test_incomplete_or_conflicting_export_never_partially_applies(tmp_path, case):
    data = study()
    rows = table()
    if case == "another":
        elements = data["SurveyElements"]
        other = deepcopy(elements[0])
        other["PrimaryAttribute"] = "QIDanother"
        other["Payload"].update(QuestionID="QIDanother", DataExportTag="another")
        elements.insert(2, other)
        elements[-2]["Payload"][0]["BlockElements"].append({"Type": "Question", "QuestionID": "QIDanother"})
    if case == "low":
        rows.pop(3)
    if case == "contradiction":
        rows[3][0] = "3|9"
    if case == "no_control":
        del data["SurveyElements"][1]["Payload"]["Randomization"]
    with pytest.raises(ValueError, match="every missing layout"):
        import_qsf(data, order_evidence=save(tmp_path, rows), apply_order_evidence=True)


def test_spss_does_not_drop_missing_last_wave(monkeypatch):
    columns = spss(monkeypatch, [1, 2, 3])
    del columns["DO_Q_targetPt3"]
    with pytest.raises(ValueError, match="every missing layout"):
        import_qsf(study(), order_evidence="wave.sav", apply_order_evidence=True)

def test_fixed_order_contradicted_by_ranks(tmp_path):
    confirmed = {"QIDtarget": dict(choice_ids=["9", "3"], randomization={"Type": "None"})}
    with pytest.raises(ValueError, match="contradict"):
        import_qsf(study(), choice_layouts=confirmed, order_evidence=evidence(tmp_path))
