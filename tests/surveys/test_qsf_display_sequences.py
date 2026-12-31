import csv
from copy import deepcopy
import json
import sys
from types import SimpleNamespace

from click.testing import CliRunner
import pytest

from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_order_evidence import study


def table():
    return [
        ["target_DO", "control_DO", "notes"],
        ["Question one", "Question two", ""],
        ['{"ImportId":"QIDtarget_DO"}', '{"ImportId":"QIDcontrol_DO"}', "{}"],
        *[["9|3", "1|2" if i % 2 else "2|1", "private note"] for i in range(30)],
        ["", "", ""],
    ]


def save(tmp_path, rows):
    path = tmp_path / "orders.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows(rows)
    return path


def test_fixed_suggestion_needs_review_and_checks_supplied_order(tmp_path):
    qsf = study()
    original = deepcopy(qsf)
    rows = table()
    path = save(tmp_path, rows)
    draft = import_qsf(qsf, order_evidence=path)
    assert qsf == original
    assert draft.survey.to_dict() == import_qsf(qsf).survey.to_dict()
    assert draft.choice_layouts["QIDtarget"]["randomization"] is None
    assert draft.proposed_choice_layouts == {
        "QIDtarget": {"choice_ids": ["9", "3"], "randomization": {"Type": "None"}}
    }
    assert draft.order_evidence["QIDtarget"]["parts"]["all"] == dict(
        observations=30, declared=30, distinct_orders=1, blank=1,
        comparison=dict(question_id="QIDcontrol", observations=30, joint_observations=30, distinct_orders=2)
    )
    confirmed = import_qsf(qsf, choice_layouts=draft.proposed_choice_layouts, order_evidence=path)
    assert confirmed.order_evidence == draft.order_evidence
    assert not confirmed.proposed_choice_layouts
    rows[3][0] = "3|9"
    with pytest.raises(ValueError, match="contradicts"):
        import_qsf(qsf, choice_layouts=draft.proposed_choice_layouts, order_evidence=save(tmp_path, rows))


@pytest.mark.parametrize("change", [
    lambda rows: rows.pop(3),
    lambda rows: rows[3].__setitem__(0, "3|9"),
    lambda rows: rows[3].__setitem__(1, "2|2"),
    lambda rows: rows[3].__setitem__(1, ""),
    lambda rows: [row.__setitem__(1, "1|2") for row in rows[3:]],
])
def test_no_fixed_suggestion_for_weak_or_conflicting_records(tmp_path, change):
    rows = table()
    change(rows)
    draft = import_qsf(study(), order_evidence=save(tmp_path, rows))
    assert draft.order_evidence and not draft.proposed_choice_layouts


@pytest.mark.parametrize("line,column,value", [
    (0, 2, "Target_DO"), (2, 2, '{"ImportId":"QIDtarget_DO"}'),
    (2, 0, '{"ImportId":"QIDcontrol_DO"}'), (2, 0, "{}"),
    (0, 2, "Target_DO_3"), (3, 0, "9|9"), (3, 0, "private note"),
    (3, 0, "9"), (3, 0, "3|9|1"),
])
def test_fail_closed_without_leaking_cells(tmp_path, line, column, value):
    rows = table()
    rows[line][column] = value
    with pytest.raises(ValueError) as caught:
        import_qsf(study(), order_evidence=save(tmp_path, rows))
    assert "private note" not in str(caught.value)


def test_cli_report_has_counts_only(tmp_path):
    source, dest = tmp_path / "source.qsf", tmp_path / "draft.json"
    source.write_text(json.dumps(study()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(source), "-o", str(dest), "--order-evidence", str(save(tmp_path, table())),
    ])
    assert result.exit_code == 0, result.output
    output = json.loads(result.output)["data"]
    saved = (tmp_path / "draft.json.qsf-report.json").read_text()
    assert "private note" not in result.output + dest.read_text() + saved
    assert json.loads(saved)["order_evidence"] == output["order_evidence"]
    assert output["proposed_choice_layouts"]["QIDtarget"]["randomization"] == {"Type": "None"}


def spss(monkeypatch, waves):
    cols = {"unrelated": ["private"] * 60}
    for n in waves:
        cols[f"DO_Q_targetPt{n}"] = ["9|3", ""] * 30
        cols[f"DO_Q_controlPt{n}"] = ["", "1|2", "", "2|1"] * 15

    def read_sav(path, *, metadataonly=False, usecols=None, **kwargs):
        if metadataonly:
            return None, SimpleNamespace(column_names=list(cols))
        assert "unrelated" not in usecols
        return {k: cols[k] for k in usecols}, None

    monkeypatch.setitem(sys.modules, "pyreadstat", SimpleNamespace(read_sav=read_sav))
    return cols


def test_sav_distinguishes_separate_groups_in_each_part(monkeypatch):
    cols = spss(monkeypatch, [1, 2])
    draft = import_qsf(study(), order_evidence="study.sav")
    assert draft.proposed_choice_layouts["QIDtarget"]["choice_ids"] == ["9", "3"]
    for part in draft.order_evidence["QIDtarget"]["parts"].values():
        assert part["comparison"]["joint_observations"] == 0
        assert part["comparison"]["observations"] == 30
    cols["DO_Q_targetPt2"][4] = "3|9"
    assert not import_qsf(study(), order_evidence="study.sav").proposed_choice_layouts
    cols["DO_Q_targetPt2"][4] = "3|3"
    with pytest.raises(ValueError, match="each choice ID"):
        import_qsf(study(), order_evidence="study.sav")


@pytest.mark.parametrize("waves", [[1], [1, 3], [2, 3]])
def test_no_sav_proposal_for_missing_wave(monkeypatch, waves):
    spss(monkeypatch, waves)
    assert not import_qsf(study(), order_evidence="study.sav").proposed_choice_layouts


def test_no_sav_proposal_for_missing_control(monkeypatch):
    cols = spss(monkeypatch, [1, 2])
    del cols["DO_Q_controlPt2"]
    assert not import_qsf(study(), order_evidence="study.sav").proposed_choice_layouts
    cols["do_q_targetpt2"] = cols["DO_Q_targetPt2"]
    with pytest.raises(ValueError, match="ambiguous"):
        import_qsf(study(), order_evidence="study.sav")
