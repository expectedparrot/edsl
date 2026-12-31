import csv
from copy import deepcopy
from itertools import product
import json

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def study():
    data = instrument([("target", "control")])
    for i, ids in enumerate((["9", "3"], ["1", "2"])):
        data["SurveyElements"][i]["Payload"].update(
            QuestionType="MC",
            Selector="SAVR",
            ChoiceOrder=ids,
            Choices={k: {"Display": "Option " + k} for k in ids},
            Randomization={"Type": "All" if i else "Advanced", "Advanced": None},
        )
    return data


def evidence(tmp_path, pattern="both"):
    path = tmp_path / "orders.csv"
    headers = ["target_DO_3", "note", "control_DO_1", "TARGET_DO_9", "control_DO_2"]
    rows = [
        [3 - i, "private text", j, i, 3 - j] for i, j in product((1, 2), repeat=2)
    ] * 8
    rows.append(["", "unrelated", "", "", ""])
    if pattern == "shared":
        rows = [r for r in rows if r[2] == r[3]] * 2
    if pattern == "small":
        rows = rows[:29]
    if pattern == "fixed":
        rows = [r for r in rows if r[3] == 1] * 2
    if pattern == "bad control":
        rows[0] = [2, "", 1, 1, 1]
    if pattern == "half":
        rows.append(["1", "", "", "", ""])
    if pattern == "duplicate":
        headers[1] = "Target_DO_3"
    if pattern == "extra":
        headers[1] = "Target_DO_4"
    if pattern == "incomplete":
        headers[0] = "other_DO_3"
    if pattern == "short":
        rows.append(["", ""])
    if pattern == "bad position":
        rows.append(["secret", "", "", "2", ""])
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        csv.writer(out).writerows([headers, *rows])
    return path


def test_propose_only_then_apply(tmp_path):
    data = study()
    before = deepcopy(data)
    report = import_qsf(data, order_evidence=evidence(tmp_path))
    assert report.order_evidence == {
        "QIDtarget": dict(
            declared=16,
            reversed=16,
            blank=1,
            comparison=dict(question_id="QIDcontrol", joint_observations=32),
        )
    }
    assert report.proposed_choice_layouts == {
        "QIDtarget": dict(choice_ids=["9", "3"], randomization={"Type": "All"})
    }
    assert report.choice_layouts["QIDtarget"]["randomization"] is None
    assert report.survey.to_dict() == import_qsf(data).survey.to_dict()
    confirmed = import_qsf(data, choice_layouts=report.proposed_choice_layouts)
    assert confirmed.choice_layouts == report.proposed_choice_layouts
    assert data == before


@pytest.mark.parametrize(
    "case", ["small", "shared", "fixed", "bad control", "no control"]
)
def test_insufficient_evidence(tmp_path, case):
    data = study()
    if case == "no control":
        del data["SurveyElements"][1]["Payload"]["Randomization"]
    result = import_qsf(data, order_evidence=evidence(tmp_path, case))
    assert not result.proposed_choice_layouts


@pytest.mark.parametrize(
    "case",
    [
        "half",
        "short",
        "duplicate",
        "incomplete",
        "extra",
        "bad position",
        "ambiguous tag",
        "balanced",
        "consistent",
    ],
)
def test_ambiguous_layouts_and_malformed_ranks(tmp_path, case):
    data = study()
    if case == "ambiguous tag":
        data["SurveyElements"][1]["Payload"]["DataExportTag"] = "Target"
    if case in ("balanced", "consistent"):
        key = "EvenPresentation" if case == "balanced" else "ConsistentScaleReversal"
        data["SurveyElements"][0]["Payload"]["Randomization"][key] = True
    with pytest.raises(ValueError) as caught:
        import_qsf(data, order_evidence=evidence(tmp_path, case))
    assert "secret" not in str(caught.value)


def test_cli_never_saves_the_source_csv(tmp_path):
    path = tmp_path / "study.qsf"
    path.write_text(json.dumps(study()))
    dest = tmp_path / "study.json"
    result = CliRunner().invoke(
        app,
        [
            "surveys",
            "import-qsf",
            str(path),
            "--output",
            str(dest),
            "--order-evidence",
            str(evidence(tmp_path)),
        ],
    )
    assert result.exit_code == 0, result.output
    output = json.loads(result.output)["data"]
    saved = (tmp_path / "study.json.qsf-report.json").read_text()
    for key in ("order_evidence", "proposed_choice_layouts"):
        assert json.loads(saved)[key] == output[key] and output[key]
    assert "private text" not in saved + dest.read_text() + result.output
    assert output["choice_layouts"]["QIDtarget"]["randomization"] is None
