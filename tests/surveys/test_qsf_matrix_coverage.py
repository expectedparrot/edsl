"""Responses can exclude certain layouts without establishing row order."""

import csv
import json
from copy import deepcopy

from click.testing import CliRunner
import pytest

from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_matrix_statement_order import matrix_source


def study():
    data, raw = matrix_source()
    raw["Randomization"] = {"Type": "Advanced", "Advanced": None}
    return data, raw


def export(tmp_path, edit=None, *, partial_only=False):
    rows = [
        ["note", "preference_8", "PREFERENCE_2", "preference_19"],
        ["", "Rank two. - Water", "Rank two. - Juice", "Rank two. - Tea"],
        ["", *[json.dumps({"ImportId": "QID1_" + k}) for k in ("8", "2", "19")]],
        ["private text", "2", "", "1"],
        ["", "", "", ""],
    ]
    if not partial_only:
        rows.append(["", "1", "2", "1"])
    if edit:
        edit(rows)
    path = tmp_path / "matrix.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        csv.writer(stream).writerows(rows)
    return path


def test_matrix_coverage_cli(tmp_path):
    data, _ = study()
    source = tmp_path / "survey.qsf"
    source.write_text(json.dumps(data))
    dest = tmp_path / "study.json"
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(source), "--output", str(dest),
        "--order-evidence", str(export(tmp_path)),
    ])
    assert result.exit_code == 0, result.output
    output = json.loads(result.output)["data"]
    saved = (tmp_path / "study.json.qsf-report.json").read_text()
    assert output["order_evidence"] == json.loads(saved)["order_evidence"] == {
        "QID1": dict(rows=3, complete=1, partial=1, blank=1,
                     max_answered_together=3, order_observed=False)
    }
    assert not output["proposed_choice_layouts"]
    assert output["choice_layouts"]["QID1"]["randomization"] is None
    assert "private text" not in result.output + saved + dest.read_text()


@pytest.mark.parametrize("edit", [
    lambda rows: rows[0].__setitem__(0, "Preference_8"),
    lambda rows: rows[0].__setitem__(1, "unrelated"),
    lambda rows: rows[1].__setitem__(2, "Wrong label"),
    lambda rows: rows[2].__setitem__(0, rows[2][1]),
    lambda rows: rows[2].__setitem__(1, '{"ImportId":"QID2_8"}'),
    lambda rows: rows[2].reverse(),
    lambda rows: rows.pop(2),
    lambda rows: rows[-1].pop(),
    lambda rows: rows[-1].__setitem__(1, "private text"),
])
def test_reject_mismatched_columns_and_values(tmp_path, edit):
    with pytest.raises(ValueError) as caught:
        import_qsf(study()[0], order_evidence=export(tmp_path, edit))
    assert "private text" not in str(caught.value)


@pytest.mark.parametrize("settings", [
    {"DynamicChoices": True}, {"RecodeValues": {"1": "8"}},
    {"SubSelector": "MultipleAnswer"}, {"ChoiceDataExportTags": {"8": "custom"}},
])
def test_unsupported_scale(tmp_path, settings):
    data, raw = study()
    raw.update(settings)
    with pytest.raises(ValueError):
        import_qsf(data, order_evidence=export(tmp_path))


@pytest.mark.parametrize("policy", [
    dict(FixedOrder=["2", "19"], Undisplayed=["8"]),
    dict(FixedOrder=["2", "{~SubSet~}"], RandomSubSet=["8", "19"], TotalRandSubset="1"),
])
def test_check_specific_pool_even_when_total_slots_suffice(tmp_path, policy):
    data, _ = study()
    before = deepcopy(data)
    table = export(tmp_path, partial_only=True)
    draft = import_qsf(data, order_evidence=table)
    assert draft.order_evidence["QID1"]["max_answered_together"] == 2
    layouts = draft.choice_layouts
    layouts["QID1"]["randomization"] = {"Type": "Advanced", "Advanced": policy}
    with pytest.raises(ValueError, match="answered rows together"):
        import_qsf(data, choice_layouts=layouts, order_evidence=table)
    layouts["QID1"]["randomization"] = {"Type": "All"}
    result = import_qsf(data, choice_layouts=layouts, order_evidence=table)
    assert result.order_evidence == draft.order_evidence
    assert result.survey[0].randomize_items and data == before
