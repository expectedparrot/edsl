"""Empty scales are reusable only after an explicit row binding."""

from copy import deepcopy
import json

import pytest

from edsl.interop.qsf import import_qsf, restore_scale_rows
from tests.surveys.test_qsf_native_randomization import instrument


def example(matrix=False, **changes):
    data = instrument([("intro",), ("old",)])
    elements = data["SurveyElements"]
    elements[-1]["Payload"]["Flow"].pop()
    elements[-2]["Payload"][1]["Type"] = "Trash"
    q = elements[1]["Payload"]
    q.update(QuestionText="How often?", Choices=[], ChoiceOrder=[])
    if matrix:
        q.update(
            QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
            Answers={"2": {"Display": "Never"}, "9": {"Display": "Often"}},
            AnswerOrder=[9, 2],
        )
    else:
        q.update(
            QuestionType="Slider", Selector="HSLIDER",
            Configuration=dict(
                CSSliderMin=-10, CSSliderMax=10, NumDecimals="0", GridLines=4,
                CustomStart=True, SliderStartPositions={"x1": 0.75, "2": 0},
            ),
            Labels={"1": {"Display": "Low"}, "2": {"Display": "High"}},
            Validation={"Settings": {"Type": "None", "ForceResponse": "ON"}},
        )
    q.update(changes)
    return data


@pytest.mark.parametrize("matrix", [True, False])
def test_restore_separate_scale_after_json_round_trip(matrix):
    data = example(matrix)
    original = deepcopy(data)
    report = import_qsf(data, include_archived_questions=True)
    assert report.survey.to_dict() == import_qsf(data).survey.to_dict()
    bank = report.archived_questions
    assert not bank.survey.questions and bank.questions[0]["edsl_names"] == []
    saved = json.loads(json.dumps(bank.scale_templates))["QIDold"]
    restored = restore_scale_rows(saved, {"2": "First", "x1": "Second"})
    assert data == original and saved == original["SurveyElements"][1]["Payload"]
    items = restored.survey.questions
    if matrix:
        item, = items
        assert item.question_items == ["First", "Second"]
        assert item.question_options == ["Often", "Never"]
    else:
        assert [q.question_text for q in items] == ["How often?\nFirst", "How often?\nSecond"]
        for item, start in zip(items, [-10, 5], strict=True):
            settings = restored.humanize_schema["questions"][item.question_name]
            assert settings["optional"] is False
            assert settings["format"]["labels"] == ["Low", "High"]
            assert settings["format"]["initial_position"] == start
            assert "default_value" not in settings["format"]


@pytest.mark.parametrize("changes", [
    {"DynamicChoices": {"Locator": "q://QIDintro"}},
    {"ChoiceOrder": ["4"]}, {"DisplayLogic": {"Type": "BooleanExpression"}},
    {"QuestionText": "${e://Field/x}"}, {"QuestionText": "&#123;{ scenario.key }}"},
    {"Validation": {"Settings": {"Type": "CustomValidation"}}},
])
def test_unresolved_rows_and_conditions_are_not_templates(changes):
    result = import_qsf(example(**changes), include_archived_questions=True)
    assert not result.archived_questions.scale_templates


def test_live_unused_and_repeated_placements_are_not_templates():
    for scope in ("live", "unused", "duplicate"):
        data = example()
        elements = data["SurveyElements"]
        block = elements[-2]["Payload"][1]
        if scope == "duplicate":
            block["BlockElements"] *= 2
        else:
            block["Type"] = "Standard"
            if scope == "live":
                elements[-1]["Payload"]["Flow"].append({"Type": "Block", "ID": block["ID"]})
        report = import_qsf(data, include_archived_questions=True)
        assert not report.archived_questions.scale_templates


@pytest.mark.parametrize("rows", [{}, {"3": ""}, {"x": "{{bad}}"}, {"a": "A", "b": "A"}, {"a.b": "B"}])
def test_invalid_row_bindings_fail_closed(rows):
    with pytest.raises(ValueError):
        restore_scale_rows(example()["SurveyElements"][1]["Payload"], rows)


def test_cli_keeps_template_out_of_the_live_package(tmp_path):
    from tests.test_cli_qsf import invoke

    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(example()))
    result, receipt = invoke(path, tmp_path / "live.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    assert "qualtrics-migration.md" in receipt["data"]["scale_restoration_guide"]
    document = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())
    assert document["archived_questions"]["scale_templates"]["QIDold"]["Choices"] == []


def no_columns(**changes):
    data = example(True, Choices={"2": {"Display": "Two"}, "8": {"Display": "Eight"}},
                   ChoiceOrder=[8, 2], Answers=[], AnswerOrder=[])
    data["SurveyElements"][1]["Payload"].update(changes)
    return data


@pytest.mark.parametrize("style", ["SingleAnswer", "DL"])
def test_archived_rows_and_shuffle_remain_in_separate_restoration(style, tmp_path):
    from edsl.interop.qsf import restore_scale_columns
    from tests.test_cli_qsf import invoke

    data = no_columns(SubSelector=style, Randomization={"Type": "All"})
    path = tmp_path / "input.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "live.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["scale_restoration"] == {"QIDold": "restore_scale_columns"}
    document = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())
    template = document["archived_questions"]["scale_templates"]["QIDold"]
    report = restore_scale_columns(template, {"17": "Rare", "3": "Often"})
    matrix, = report.survey.questions
    assert matrix.question_items == ["Eight", "Two"] and matrix.randomize_items
    assert matrix.question_options == ["Rare", "Often"]
    assert template == data["SurveyElements"][1]["Payload"]
    assert import_qsf(data, include_archived_questions=True).survey.question_names == ["intro"]
    with pytest.raises(ValueError):
        restore_scale_rows(template, {"2": "Low"})
    for columns in ({}, {"1": " "}, {"8": "A", "2": "A"}, {"1": "{{x}}"}):
        with pytest.raises(ValueError):
            restore_scale_columns(template, columns)


@pytest.mark.parametrize("changes", [
    {"AnswerOrder": [2]}, {"RecodeValues": {"2": 1}}, {"SubSelector": "MultipleAnswer"},
    {"ChoiceOrder": [8]}, {"Randomization": {"Type": "Advanced"}},
    {"DisplayLogic": {"Type": "If"}}, {"DynamicAnswers": True},
    {"Choices": {"2": {"Display": "One"}, "8": {"Display": "${e://Field/x}"}}},
])
def test_incomplete_or_dynamic_grid_needs_review(changes):
    report = import_qsf(no_columns(**changes), include_archived_questions=True)
    assert not report.archived_questions.scale_templates


def test_restore_title_and_endpoint_labels_with_empty_axes():
    from edsl.interop.qsf import restore_scale_columns

    def captions(*texts):
        return [{"Display": t, "IsLabelDefault": False} for t in texts]

    for data, restore, expected in [
        (no_columns(ColumnLabels=captions("Dollars")), restore_scale_columns, ["Dollars"]),
        (example(True, ColumnLabels=captions("Easy", "Hard")), restore_scale_rows, ["Often — Easy", "Never — Hard"]),
    ]:
        template = import_qsf(data, include_archived_questions=True).archived_questions.scale_templates["QIDold"]
        result = restore(template, {"2": "A", "1": "B"})
        assert all(t in result.survey.questions[0].question_text for t in expected)
        assert template == data["SurveyElements"][1]["Payload"]
    invalid = no_columns(ColumnLabels=captions("${q://QID1/SelectedAnswer}"))
    assert not import_qsf(invalid, include_archived_questions=True).archived_questions.scale_templates


def test_deleted_profile_requires_explicit_bijection(tmp_path):
    from edsl.interop.qsf import restore_profile_columns
    from tests.test_cli_qsf import invoke

    data = no_columns(Selector="Profile", AnswerOrder=["2", "7"], AnswerColumns=2,
                      Answers={r: {"1": {"Display": "Low " + r}, "2": {"Display": "High " + r}}
                               for r in ("2", "8")})
    path = tmp_path / "profile.qsf"
    path.write_text(json.dumps(data))
    output, receipt = invoke(path, tmp_path / "live.ep", "--include-archived-questions")
    assert output.exit_code == 0, output.output
    assert receipt["data"]["scale_restoration"] == {"QIDold": "restore_profile_columns"}
    report = import_qsf(data, include_archived_questions=True)
    template = report.archived_questions.scale_templates["QIDold"]
    original = deepcopy(template)
    for binding in ({}, {"2": "1", "7": "1"}, {"2": "1", "9": "2"}):
        with pytest.raises(ValueError):
            restore_profile_columns(template, binding)
    matrix, = restore_profile_columns(template, {"7": "1", "2": "2"}).survey.questions
    assert matrix.question_options == ["[2]", "[7]"]
    assert list(matrix.cell_labels["Eight"].values()) == ["High 8", "Low 8"]
    assert template == original and not report.archived_questions.survey.questions
    del data["SurveyElements"][1]["Payload"]["Answers"]["2"]["1"]
    assert not import_qsf(data, include_archived_questions=True).archived_questions.scale_templates

def test_deleted_bipolar_preserves_polarity_and_optional_scale():
    data = example(matrix=True, Selector="Bipolar", SubSelector=None, AnswerColumns="2",
                   ColumnLabels=[{"IsLabelDefault": True, "Display": "Placeholder"}],
                   Validation={"Settings": {"ForceResponse": "OFF", "Type": "None"}})
    report = import_qsf(data, include_archived_questions=True)
    original = data["SurveyElements"][1]["Payload"]
    saved = json.loads(json.dumps(report.archived_questions.scale_templates))["QIDold"]
    assert not report.archived_questions.survey.questions
    result = restore_scale_rows(saved, {"8": "Cold:Hot", "3": "High:Low"})
    matrix, = result.survey.questions
    assert matrix.question_items == ["Cold:Hot", "High:Low"]
    assert matrix.question_options == ["Often", "Never"] and matrix.allow_partial
    assert saved == original and not saved["Choices"]
    for label in ("Cold", ":Hot", "Cold: ", "Cold:Warm:Hot", "{{ x }}:Hot"):
        with pytest.raises(ValueError):
            restore_scale_rows(saved, {"7": label})


@pytest.mark.parametrize("changes", [
    {"AnswerColumns": 3}, {"AnswerOrder": ["9", "9"]}, {"SubSelector": "MultipleAnswer"},
    {"DynamicChoices": {"Locator": "q://QIDintro"}}, {"AnswerRandomization": {"Type": "All"}},
    {"ColumnLabels": [{"Display": "Important", "IsLabelDefault": False}]},
])
def test_incomplete_or_dynamic_bipolar_is_not_restorable(changes):
    data = example(matrix=True, Selector="Bipolar", **changes)
    report = import_qsf(data, include_archived_questions=True)
    assert not report.archived_questions.scale_templates


def missing_shuffled_rows():
    return example(
        True,
        Randomization={
            "Type": "Advanced", "EvenPresentation": False, "ConsistentScaleReversal": False,
            "Advanced": {
                "RandomizeAll": [4, "17", "9"], "FixedOrder": ["{~Randomized~}"] * 8,
                "Undisplayed": [], "RandomSubSet": [], "ScaleReversal": [], "TotalRandSubset": 0,
            },
        },
        AnswerRandomization={"Type": "Advanced", "Advanced": None, "ConsistentScaleReversal": True},
        Validation={"Settings": {"Type": "None", "ForceResponse": "ON"}},
        ChoiceDataExportTags={"19": "old"}, VariableNaming={"2": "2", "9": "9"},
    )


def test_restore_shuffled_deleted_matrix_requires_pool_and_column_order(tmp_path):
    from edsl import Survey
    from tests.test_cli_qsf import invoke

    data = missing_shuffled_rows()
    path = tmp_path / "grid.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "live.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["shuffled_scale_rows"] == {"QIDold": {
        "row_ids": ["4", "17", "9"], "column_order_required": True, "unbound_export_tags": ["19"],
    }}
    doc = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())
    template = doc["archived_questions"]["scale_templates"]["QIDold"]
    labels = {"17": "Middle", "4": "First", "9": "Last"}
    for bad in ({"17": "Middle"}, {**labels, "19": "Extra"}, {"4": "A", "17": "B", "19": "C"}):
        with pytest.raises(ValueError, match="row IDs"):
            restore_scale_rows(template, bad, column_order="fixed")
    with pytest.raises(ValueError, match="column_order"):
        restore_scale_rows(template, labels)
    with pytest.raises(ValueError, match="column_order"):
        restore_scale_rows(template, labels, column_order="guess")
    for mode in ("fixed", "shuffle", "random_direction"):
        restored = restore_scale_rows(template, labels, column_order=mode)
        survey = Survey.from_dict(restored.survey.to_dict())
        matrix, = survey.questions
        assert matrix.randomize_items and not matrix.allow_partial
        assert matrix.question_items == list(labels.values())
        assert matrix.question_options == ["Often", "Never"]
        assert bool(survey.questions_to_randomize) == (mode == "shuffle")
        assert bool(survey.scale_direction_randomization) == (mode == "random_direction")
        if mode == "random_direction":
            assert survey.scale_direction_randomization["method"] == "shared_forward_reverse"
        assert template == data["SurveyElements"][1]["Payload"]
    assert import_qsf(data, include_archived_questions=True).survey.question_names == ["intro"]


def test_simple_shuffle_with_identity_recodes_keeps_original_scale():
    data = example(True, Randomization={"Type": "All"}, RecodeValues={"9": "9", "2": "2"})
    template = import_qsf(data, include_archived_questions=True).archived_questions.scale_templates["QIDold"]
    matrix, = restore_scale_rows(template, {"a": "Earlier", "b": "Later"}).survey.questions
    assert matrix.randomize_items and matrix.question_options == ["Often", "Never"]
    with pytest.raises(ValueError, match="missing column"):
        restore_scale_rows(template, {"a": "Earlier", "b": "Later"}, column_order="shuffle")


@pytest.mark.parametrize("problem", ["subset", "pin", "hidden", "duplicate", "short", "balanced",
                                    "dynamic", "answer", "coding", "stale_columns"])
def test_ambiguous_shuffle_and_dynamic_axes_stay_under_review(problem):
    data = missing_shuffled_rows()
    raw = data["SurveyElements"][1]["Payload"]
    policy = raw["Randomization"]
    layout = policy["Advanced"]
    if problem == "subset":
        layout["RandomSubSet"] = ["8"]
    elif problem == "pin":
        layout["FixedOrder"][0] = "3"
    elif problem == "hidden":
        layout["Undisplayed"] = ["8"]
    elif problem == "duplicate":
        layout["RandomizeAll"].append("4")
    elif problem == "short":
        layout["FixedOrder"] = layout["FixedOrder"][:2]
    elif problem == "balanced":
        policy["EvenPresentation"] = True
    elif problem == "dynamic":
        raw["DynamicChoices"] = {"Locator": "q://undefined/ChoiceGroup/undefined"}
    elif problem == "answer":
        raw["DynamicAnswers"] = {"Locator": "q://QID1/ChoiceGroup/SelectedAnswers"}
    elif problem == "coding":
        raw["RecodeValues"] = {"2": "5"}
    else:
        raw["AnswerRandomization"]["Advanced"] = {"ScaleReversal": ["1"]}
    assert not import_qsf(data, include_archived_questions=True).archived_questions.scale_templates
