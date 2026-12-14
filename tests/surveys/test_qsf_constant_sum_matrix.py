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
