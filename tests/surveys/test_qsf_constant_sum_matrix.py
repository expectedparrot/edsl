import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError
from tests.surveys.test_qsf_native_randomization import instrument


def source(mode="WTB", force="OFF"):
    data = instrument([["days", "finish"]])
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionText="Divide your days", QuestionType="Matrix", Selector="CS", SubSelector=mode,
        Choices={"2": {"Display": "Last week"}, "7": {"Display": "This week"}},
        ChoiceOrder=[7, "2"],
        Answers={"5": {"Display": "Home"}, "3": {"Display": "Office"}},
        AnswerOrder=[3, 5],
        Validation={"Settings": {"ForceResponse": force, "Type": "ChoicesTotal", "ChoiceTotal": "5"}},
    )
    return data, raw


@pytest.mark.parametrize("mode,groups,labels,ids", [
    ("WTB", ["days_7", "days_2"], ["Office", "Home"], [("7", "3"), ("7", "5")]),
    ("WVTB", ["days_3", "days_5"], ["This week", "Last week"], [("7", "3"), ("2", "3")]),
])
@pytest.mark.parametrize("force", ["ON", "OFF"])
def test_matrix_totals_round_trip_by_source_cell(mode, groups, labels, ids, force):
    data, _ = source(mode, force)
    report = import_qsf(data)
    saved = Survey.from_dict(report.survey.to_dict())
    row = report.questions[0]
    assert row["edsl_names"] == groups
    assert row["budget_cells"][groups[0]] == [
        {"choice_id": r, "answer_id": c, "option": option}
        for (r, c), option in zip(ids, labels)
    ]
    assert report.humanize_schema["survey"]["presentation"] == "group"
    for name in groups:
        entry = report.humanize_schema["questions"].get(name, {})
        assert entry.get("optional", False) == (force == "OFF")
        item = saved[name]
        assert item.question_options == labels and item.budget_sum == 5
        model = item.create_response_model()
        assert model(answer=[2, 3]).answer == [2, 3]
        for amounts in ([1, 3], [3, 3], [-1, 6]):
            with pytest.raises(QuestionAnswerValidationError):
                model(answer=amounts)


def test_column_total_without_constraint_uses_independent_fields():
    data, raw = source("WVTB")
    raw.update(Answers={"5": {"Display": "Days"}}, AnswerOrder=[5])
    raw["Validation"]["Settings"]["Type"] = "None"
    report = import_qsf(data)
    assert report.questions[0]["numeric_rows"] == {"7": "days_7", "2": "days_2"}
    fmt = report.numeric_row_settings["days_7"]["format"]
    assert fmt["show_total"] and fmt["heading"] == "Divide your days\nDays"
    assert report.survey["days_7"].max_value is None


@pytest.mark.parametrize("update", [
    {"ChoiceOrder": [2, 2]}, {"AnswerOrder": [3]}, {"DefaultChoices": {"2": {"3": {"Value": "1"}}}},
    {"DynamicChoices": {"Type": "Dynamic"}}, {"Randomization": {"Type": "All"}},
    {"SubSelector": "other"}, {"Validation": {"Settings": {"Type": "CustomValidation"}}},
    {"Answers": {"5": {"Display": "Home", "TextEntry": True}, "3": {"Display": "Office"}}},
    {"Validation": {"Settings": {"Type": "ChoicesTotal", "ChoiceTotal": 5, "EnforceRange": "ON"}},
     "Configuration": {"CSSliderMin": 0, "CSSliderMax": 3}},
])
def test_ambiguous_matrix_cannot_turn_into_plain_budget(update):
    data, raw = source()
    raw.update(update)
    report = import_qsf(data)
    assert not any(q.question_type == "budget" for q in report.survey.questions)
    assert any(d.source_id == raw["QuestionID"] and "omitted" in d.message for d in report.diagnostics)


def test_cli_exports_matrix_cells(tmp_path):
    from tests.test_cli_qsf import invoke

    data, raw = source()
    raw.update(Choices={"7": {"Display": "Week"}}, ChoiceOrder=[7],
               Randomization={"Type": "All"}, Configuration={"Transpose": "transposeTable"})
    path = tmp_path / "days.qsf"
    path.write_text(json.dumps(data))
    reply, result = invoke(path, tmp_path / "days.ep")
    assert reply.exit_code == 0, reply.output
    mapping, = result["data"]["budget_cells"]
    assert mapping["budget_cells"]["days"][1] == {"choice_id": "7", "answer_id": "5", "option": "Home"}


def test_rehearse_weekly_budgets_from_skill(tmp_path):
    import shlex
    from click.testing import CliRunner
    from edsl.__main__ import app

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(app, ["skills", "show", "edsl-surveys", "--reference",
                                     "references/matrix-budgets.md"])
        assert result.exit_code == 0, result.output
        recipe = json.loads(result.output)["data"]["files"][0]["content"]
        commands = [line for line in recipe.splitlines() if line.startswith("ep ")]
        assert len(commands) == 5
        for command in commands:
            result = runner.invoke(app, shlex.split(command)[1:])
            assert result.exit_code == 0, result.output
        saved = Survey.git.load("weeks.ep", sync_coop=False)
        assert [q.budget_sum for q in saved.questions] == [5, 5]


def numeric_source(mode="WTB"):
    data, raw = source(mode)
    raw.update(Configuration={"CSSliderMin": 0, "CSSliderMax": 28, "Transpose": "transposeTable"},
               DefaultChoices={"7": {"3": {"Value": " "}}}, Randomization={"TotalRandSubset": ""})
    group = {"Type": "If"}
    for i, (r, c) in enumerate((("7", "3"), ("7", "5"), ("2", "3"), ("2", "5"))):
        locator = f"q://QIDdays/ChoiceNumericEntryValue/{r}/{c}"
        group[str(i)] = dict(Type="Expression", LogicType="Question", QuestionID="QIDdays",
                             ChoiceLocator=locator, LeftOperand=locator, Operator="NotEmpty")
        if i:
            group[str(i)]["Conjuction"] = "And"
    raw["Validation"]["Settings"].update(
        Type="CustomValidation", EnforceRange="ON",
        CustomValidation={"Logic": {"Type": "BooleanExpression", "0": group}},
    )
    return data, raw, group


@pytest.mark.parametrize("mode", ["WTB", "WOTB"])
def test_numeric_cells_roundtrip_and_cli(tmp_path, mode):
    from tests.test_cli_qsf import invoke

    data, raw, group = numeric_source(mode)
    group["0"].update(Operator="GreaterThanOrEqual", RightOperand="0.5")
    group["1"].update(Operator="LessThanOrEqual", RightOperand="35")
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    names = ["days_7_3", "days_7_5", "days_2_3", "days_2_5"]
    assert report.questions[0]["edsl_names"] == names
    for i, name in enumerate(names):
        item = survey[name]
        assert item.question_type == "numerical"
        assert item.min_value == (0.5 if i == 0 else 0) and item.max_value == 28
        entry = report.humanize_schema["questions"][name]
        assert entry["optional"] is False
        fmt = entry["format"]
        assert fmt["group"] == names[i - i % 2] and fmt["layout"] == "vertical"
        assert fmt["show_total"] == (mode == "WTB")
        assert item.question_text == fmt["heading"] + "\n" + fmt["label"]
    path = tmp_path / "daily.qsf"
    path.write_text(json.dumps(data))
    reply, result = invoke(path, tmp_path / "daily.ep")
    assert reply.exit_code == 0, reply.output
    mapping, = result["data"]["numeric_cells"]
    assert mapping["numeric_cells"]["days_7_5"] == {"choice_id": "7", "answer_id": "5"}


@pytest.mark.parametrize("split", [True, False])
def test_reference_to_required_cells_does_not_require_a_second_answer(split):
    from copy import deepcopy

    data, raw, _ = numeric_source()
    other = deepcopy(raw)
    other.update(QuestionID="QIDfinish", DataExportTag="finish")
    data["SurveyElements"][1]["Payload"] = other
    if split:
        data["SurveyElements"][2]["Payload"][0]["BlockElements"].insert(1, {"Type": "Page Break"})
    report = import_qsf(data)
    assert len(report.numeric_row_settings) == (4 if split else 8)
    assert [v["optional"] for v in report.numeric_row_settings.values()] == [False] * 4 + [True] * (0 if split else 4)


@pytest.mark.parametrize("defect", ["partial", "or", "nonblank", "foreign", "missing", "operator", "reversed"])
def test_unsupported_cell_tests_remain_visible(defect):
    data, raw, group = numeric_source()
    if defect == "partial":
        del group["3"]
    elif defect == "or":
        group["2"]["Conjuction"] = "Or"
    elif defect == "nonblank":
        raw["DefaultChoices"]["7"]["3"]["Value"] = "0"
    elif defect == "foreign":
        group["1"]["QuestionID"] = "QIDelse"
    elif defect == "missing":
        group["0"].update(ChoiceLocator="q://QIDdays/ChoiceNumericEntryValue/7/4")
    elif defect == "operator":
        group["2"]["Operator"] = "Empty"
    else:
        group["0"].update(Operator="GreaterThanOrEqual", RightOperand="29")
    report = import_qsf(data)
    assert not report.numeric_row_settings
    assert any(d.source_id == "QIDdays" and "omitted" in d.message for d in report.diagnostics)


@pytest.mark.parametrize("total", [True, False])
def test_vertical_write_in_keeps_optional_text_on_same_page(total):
    data, raw = source("WVTB")
    raw.update(Answers={"5": {"Display": "Days"}}, AnswerOrder=[5])
    raw["Choices"]["2"].update(TextEntry="true", InputWidth=120)
    if not total:
        raw["Validation"]["Settings"]["Type"] = "None"
    report = import_qsf(data)
    record = report.questions[0]
    text = record["row_text_questions"]["2"]
    assert report.survey[text].question_type == "free_text"
    assert report.humanize_schema["questions"][text]["optional"]
    index = report.survey.question_names.index(text)
    assert index == len(record["edsl_names"])
    assert any(a == 0 and b >= index for a, b in report.survey.question_groups.values())
    if total:
        assert report.humanize_schema["questions"]["days"]["row_text_questions"]["Last week"] == text
    else:
        assert report.survey[text].question_text == "Text entry for Last week"


def test_shuffle_single_column_allocation_with_stable_keys():
    data, raw = source("WVTB")
    raw.update(Answers={"5": {"Display": "Days"}}, AnswerOrder=[5],
               Randomization={"Type": "Advanced", "Advanced": {
                   "FixedOrder": ["{~Randomized~}"] * 2, "RandomizeAll": ["7", "2"],
               }})
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.questions_to_randomize == ["days"]
    assert survey["days"].option_labels == {"choice_7": "This week", "choice_2": "Last week"}
    assert report.questions[0]["budget_cells"]["days"][0]["option"] == "choice_7"
    assert len({tuple(survey["days"].draw(random_seed=i).question_options) for i in range(12)}) == 2
    raw["Randomization"]["Advanced"]["Undisplayed"] = ["7"]
    assert not any(r.get("budget_cells") for r in import_qsf(data).questions)
