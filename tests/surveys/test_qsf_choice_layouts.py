"""Author-supplied layout files must fill a hole without changing the source."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_choice_slots import authored, shuffle
from tests.surveys.test_qsf_matrix_statement_order import matrix_source


def fixture():
    data = authored("MAVR")
    shuffle(data)
    raw = data["SurveyElements"][0]["Payload"]
    policy = raw["Randomization"]
    raw["Randomization"] = {"Type": "Advanced", "Advanced": None}
    return (
        data,
        raw,
        {raw["QuestionID"]: {"choice_ids": raw["ChoiceOrder"], "randomization": policy}},
    )


def test_reimport_pinned_choices_and_hidden_ids_inside_block_shuffle(tmp_path):
    data, raw, layouts = fixture()
    qid = raw["QuestionID"]
    original = deepcopy(data)
    draft = import_qsf(data)
    assert draft.choice_layouts == {qid: {"choice_ids": list("12345"), "randomization": None}}
    assert any(d.feature == "Randomization" for d in draft.diagnostics)
    report = import_qsf(data, choice_layouts=layouts)
    assert original == data
    assert (
        next(q for q in report.source.questions if q.id == qid).randomization
        == raw["Randomization"]
    )
    assert not any(d.feature in ("Randomization", "Randomizer") for d in report.diagnostics)
    layouts[qid]["randomization"].clear()
    assert report.choice_layouts[qid]["randomization"]["Type"] == "Advanced"
    path = tmp_path / "choices.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.question_order["block_order"]
    assert survey.options_to_pin == {"answer": ["Other", "Red"]}
    assert report.checkboxes["answer"].encode(["Red", "Green"])["selected"] == ["1", "2"]
    assert {
        tuple(
            survey["answer"]
            .draw(random_seed=i, pin_options=survey.options_to_pin["answer"])
            .question_options
        )
        for i in range(20)
    } == {("Blue", "Other", "Green", "Red"), ("Green", "Other", "Blue", "Red")}


@pytest.mark.parametrize("kind", ["All", "None"])
def test_confirmed_row_order_preserves_columns(kind):
    data, raw = matrix_source()
    raw["Randomization"] = {"Type": "Advanced"}
    layouts = import_qsf(data).choice_layouts
    layouts[raw["QuestionID"]]["randomization"] = {"Type": kind}
    survey = Survey.from_qsf(data, choice_layouts=layouts, strict=True)
    (grid,) = Survey.from_dict(survey.to_dict()).questions
    assert bool(grid.randomize_items) == (kind == "All")
    assert grid.question_items == ["Juice", "Tea", "Water"]
    assert grid.question_options == ["Low", "High"]


@pytest.mark.parametrize(
    "case",
    [
        "duplicate",
        "unknown",
        "filled",
        "missing",
        "unconfirmed",
        "stale",
        "repeated",
        "slots",
        "hidden",
        "flag",
        "incomplete",
        "reordered",
        "wrong_key",
        "empty",
    ],
)
def test_invalid_or_ambiguous_evidence_is_rejected(case):
    data, raw, mapping = fixture()
    record = mapping[raw["QuestionID"]]
    layout = record["randomization"]["Advanced"]
    if case == "duplicate":
        data["SurveyElements"].append(deepcopy(data["SurveyElements"][0]))
    elif case == "unknown":
        mapping["QIDother"] = record
    elif case == "filled":
        raw["Randomization"] = record["randomization"]
    elif case == "missing":
        raw.pop("Randomization")
    elif case == "unconfirmed":
        record["randomization"] = None
    elif case == "stale":
        layout["RandomizeAll"][0] = "20"
    elif case == "repeated":
        layout["RandomizeAll"][0] = "2"
    elif case == "slots":
        layout["FixedOrder"]["8"] = "{~Randomized~}"
    elif case == "hidden":
        layout["Undisplayed"].clear()
    elif case == "flag":
        raw["Randomization"]["EvenPresentation"] = True
    elif case == "incomplete":
        record["randomization"] = {"Type": "Advanced", "Advanced": None}
    elif case == "reordered":
        record["choice_ids"] = [2, 1, 3, 4, 5]
    elif case == "wrong_key":
        record["randomization"]["Type"] = "Some"
    else:
        record["randomization"] = {}
    with pytest.raises(ValueError):
        import_qsf(data, choice_layouts=mapping)


def test_cli_manifest_round_trip_and_duplicate_key(tmp_path):
    data, raw, mapping = fixture()
    src = tmp_path / "source.qsf"
    src.write_text(json.dumps(data))
    layouts = tmp_path / "order.json"
    report = tmp_path / "report.json"
    base = [
        "surveys",
        "import-qsf",
        str(src),
        "--output",
        str(tmp_path / "survey.ep"),
        "--report",
        str(report),
        "--choice-layouts",
        str(layouts),
    ]
    layouts.write_text('{"bad": {}, "bad": {}}')
    failed = CliRunner().invoke(app, base)
    assert failed.exit_code != 0 and json.loads(failed.stdout)["status"] == "error"
    assert not report.exists()
    layouts.write_text(json.dumps(mapping))
    result = CliRunner().invoke(app, base)
    assert result.exit_code == 0, result.stdout
    summary = json.loads(result.stdout)
    assert summary["status"] == "ok"
    saved = json.loads(report.read_text())
    assert summary["data"]["choice_layouts"] == saved["choice_layouts"]
    assert (
        saved["choice_layouts"][raw["QuestionID"]]["randomization"]
        == mapping[raw["QuestionID"]]["randomization"]
    )
