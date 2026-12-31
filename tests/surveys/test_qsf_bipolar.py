"""Bipolar scales use matrix identities for storage and opposite labels for display."""

import json
from copy import deepcopy

from click.testing import CliRunner
import pytest

from edsl import QuestionMatrix, Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import HumanizeSchemaValidationError, validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_matrix_statement_order import matrix_source


def example():
    data, raw = matrix_source()
    raw.update(Selector="Bipolar", SubSelector=None, AnswerOrder=["8", "2", "4"],
               Answers={"2": {"Display": "2"}, "4": {"Display": "3"}, "8": {"Display": "1"}})
    for row, label in zip(raw["Choices"].values(), [
        r'<span style="font-size\:17px;">Cool</span>:Warm', r"Low\: wet:High", "Dark:Light",
    ], strict=True):
        row["Display"] = label
    return data, raw


def test_import_bipolar_endpoints_and_cli_output(tmp_path):
    data, raw = example()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    item, = Survey.from_dict(report.survey.to_dict()).questions
    assert item.randomize_items
    assert item.question_options == ["1", "2", "3"]
    assert sorted(list(row.values()) for row in item.cell_labels.values()) == [["Cool", "", "Warm"], ["Dark", "", "Light"], ["Low: wet", "", "High"]]
    assert report.humanize_schema["questions"][item.question_name]["format"] == {"type": "bipolar"}
    validate_humanize_schema(report.survey, report.humanize_schema)
    assert item._validate_answer({"answer": {"Dark:Light": "2"}})["answer"] == {"Dark:Light": "2"}
    path = tmp_path / "survey.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "study.ep"),
    ])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["bipolar_matrices"] == [
        {"qid": raw["QuestionID"], "question": item.question_name, "archived": False}
    ]


def test_explicit_anchors_for_a_named_row():
    data, raw = example()
    raw.update(Choices={"1": {"Display": "Reliability:"}}, ChoiceOrder=["1"],
               ColumnLabels=[{"Display": t, "IsLabelDefault": False} for t in ("Low", "High")])
    del raw["Randomization"]
    item, = import_qsf(data).survey.questions
    assert item.cell_labels == {"Reliability:": {"1": "Low", "2": "", "3": "High"}}
    assert item.item_labels == {"Reliability:": "Reliability"}


@pytest.mark.parametrize("label", ["Cold:", "Cold:Warm:Hot", "{{ hidden }}:Hot", "<img>:Hot"])
def test_ambiguous_endpoints_keep_review(label):
    data, raw = example()
    next(iter(raw["Choices"].values()))["Display"] = label
    report = import_qsf(data)
    assert not report.matrix_settings
    assert any(d.feature == "Template" or "Bipolar endpoints" in d.message for d in report.diagnostics)


@pytest.mark.parametrize("cells", [None, ["", "", "High"], ["Low", "Medium", "High"]])
def test_custom_format_requires_endpoints_only(cells):
    item = QuestionMatrix("rating", "Choose.", ["one", "two"], ["1", "2", "3"],
                          cell_labels={k: dict(zip(["1", "2", "3"], cells)) for k in ["one", "two"]} if cells else None)
    with pytest.raises(HumanizeSchemaValidationError, match="bipolar"):
        validate_humanize_schema(Survey([item]), {"questions": {"rating": {"format": {"type": "bipolar"}}}})


def test_polarity_does_not_change_a_cell_branch():
    from tests.surveys.test_qsf_matrix_statement_order import cell_branch_source
    from tests.surveys.test_qsf_stratified_allocation import exposure_route

    data = cell_branch_source()
    data["SurveyElements"][0]["Payload"].update(
        Selector="Bipolar", SubSelector=None,
        Choices={"8": {"Display": "Bright:Dark"}, "2": {"Display": "Cold:Hot"}},
    )
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    for value, middle in [({"Bright:Dark": "Low"}, ["yes"]), ({"Bright:Dark": "High"}, ["no"]),
                          ({"Cold:Hot": "Low"}, [])]:
        assert exposure_route(survey, {"rating": value}) == ["rating", *middle, "finish"]


@pytest.mark.parametrize("mode", ["All", "None"])
def test_missing_order_is_not_implied_by_consistency(mode):
    data, raw = example()
    raw["Randomization"] = {"Type": "Advanced", "Advanced": None, "ConsistentScaleReversal": True}
    draft = import_qsf(data)
    assert any(d.feature == "Randomization" for d in draft.diagnostics)
    layouts = draft.choice_layouts
    record = layouts[raw["QuestionID"]]
    assert record["randomization"] is None
    record["randomization"] = {"Type": mode}
    with pytest.raises(ValueError, match="must preserve"):
        import_qsf(data, choice_layouts=layouts)
    record["randomization"]["ConsistentScaleReversal"] = True
    result = import_qsf(data, choice_layouts=layouts)
    assert not any(d.feature == "Randomization" for d in result.diagnostics)
    assert result.survey[0].randomize_items == (mode == "All")
    assert not result.survey[0].items_to_reverse
    assert list(result.survey[0].cell_labels["Dark:Light"].values()) == ["Dark", "", "Light"]
    assert raw["Randomization"]["Advanced"] is None
    raw["Randomization"].pop("ConsistentScaleReversal")
    with pytest.raises(ValueError):
        import_qsf(data, choice_layouts=layouts)


def test_escaped_piped_endpoints_stay_literal_and_keep_immutable_row_keys():
    from tests.surveys.test_qsf_text_piping import source

    data, _, raw = source()
    slot = "$" + r"{q\://QID1/ChoiceTextEntryValue}"
    raw.update(QuestionType="Matrix", Selector="Bipolar", SubSelector=None,
               Choices={"2": {"Display": f"Prefer {slot} to A:Prefer A to {slot}"},
                        "4": {"Display": f"Prefer {slot} to B:Prefer B to {slot}"}},
               ChoiceOrder=["4", "2"], Answers={"1": {"Display": "1"}, "2": {"Display": "2"}},
               AnswerOrder=[1, 2], Randomization={"Type": "All"})
    result = import_qsf(data)
    first, grid = Survey.from_dict(result.survey.to_dict()).questions
    assert grid.randomize_items and grid.question_items == ["row_4", "row_2"]
    for value in ("A:B {{ 4+4 }}", "new", ""):
        rendered = grid.render({first.question_name: {"answer": value}})
        assert rendered.question_items == grid.question_items
        assert list(rendered.cell_labels["row_2"].values()) == [f"Prefer {value} to A", f"Prefer A to {value}"]
        assert list(rendered.cell_labels["row_4"].values()) == [f"Prefer {value} to B", f"Prefer B to {value}"]
    assert not any(d.feature == "PipedText" for d in result.diagnostics)
    raw["Choices"]["4"]["Display"] = raw["Choices"]["4"]["Display"].replace("QID1", "QID404")
    invalid = import_qsf(data)
    assert not invalid.matrix_settings
    assert any(d.feature == "PipedText" for d in invalid.diagnostics)
