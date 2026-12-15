import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import (
    DrillDownFormat,
    HumanizeSchemaValidationError,
    validate_humanize_schema,
)
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


def source(required=True):
    data = instrument()
    block = data["SurveyElements"][2]["Payload"][0]
    del block["BlockElements"][0]["SkipLogic"]
    raw = data["SurveyElements"][1]["Payload"]
    raw.update(
        QuestionType="DD",
        Selector="DL",
        ChoiceOrder=["7", "3"],
        Choices={"7": {"Display": "Region"}, "3": {"Display": "Town"}},
        Answers=[
            {"Display": label}
            for label in ("East", "East ~ Center", "West", "West ~ Center")
        ],
        AnswerMap={"0": {"1": None}, "2": {"3": None}},
        Validation={"Settings": {"ForceResponse": "ON" if required else "OFF"}},
    )
    return data


@pytest.mark.parametrize("required", [True, False])
def test_export_codes_and_selectable_prefixes_survive_round_trip(required, tmp_path):
    result = import_qsf(source(required))
    schema = result.humanize_schema
    survey = result.survey
    path = tmp_path / "town.ep"
    survey.git.save(path)
    restored = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(restored, schema)
    entry = schema["questions"]["consent"]
    fmt = DrillDownFormat.model_validate(entry["format"])
    assert fmt.levels == ["Region", "Town"]
    assert entry["optional"] is not required
    assert restored["consent"].question_options == (
        ["East ~ Center", "West ~ Center"]
        if required
        else ["East", "East ~ Center", "West", "West ~ Center"]
    )
    assert fmt.export_values("East ~ Center") == {"consent_7": "0", "consent_3": "1"}
    assert fmt.export_values("West") == {"consent_7": "2", "consent_3": None}
    assert fmt.export_values(None) == {"consent_7": None, "consent_3": None}
    del entry["format"]["source"]["codes"]["East"]
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(restored, schema)


@pytest.mark.parametrize(
    "changes",
    [
        {"AnswerMap": {}},
        {"AnswerMap": {"0": {"3": None}, "2": {"1": None}}},
        {"AnswerMap": {"0": {"1": None}}},
        {"RecodeValues": {"0": "100"}},
    ],
)
def test_unavailable_or_inconsistent_tree_stays_unmapped(changes):
    data = source()
    data["SurveyElements"][1]["Payload"].update(changes)
    result = import_qsf(data)
    assert not result.drill_down_settings
    assert "consent" not in result.survey.question_names


def test_formatted_prompt_converts_literal_rgb_to_scoped_css():
    data = source()
    data["SurveyElements"][1]["Payload"]["QuestionText"] = (
        '<span style="color: rgb(51, 0, 255);">Where?</span>'
    )
    result = import_qsf(data)
    assert "color: #3300ff;" in result.humanize_schema["survey"]["custom_css"]
    assert result.survey["consent"].question_text == "Where?"


def test_empty_coded_leaf_is_distinct_from_an_unanswered_menu():
    data = source(False)
    raw = data["SurveyElements"][1]["Payload"]
    raw["Answers"][1]["Display"] = "East ~ "
    report = import_qsf(data)
    settings = report.drill_down_settings["consent"]
    fmt = DrillDownFormat.model_validate(settings["format"])
    assert "East ~ (blank)" in report.survey["consent"].question_options
    assert fmt.export_values("East ~ (blank)") == {"consent_7": "0", "consent_3": "1"}
    assert fmt.export_values("East") == {"consent_7": "0", "consent_3": None}
    assert "answer 1" in report.questions[0]["notes"][0]
    raw["AnswerMap"]["0"]["4"] = None
    raw["Answers"].append({"Display": "East ~ Other"})
    assert not import_qsf(data).drill_down_settings


def test_only_a_single_blank_level_can_use_the_prompt():
    data = source()
    raw = data["SurveyElements"][1]["Payload"]
    raw["Choices"]["7"]["Display"] = "&nbsp;"
    assert not import_qsf(data).drill_down_settings
    raw.update(Choices={"7": raw["Choices"]["7"]}, ChoiceOrder=[7],
               AnswerMap={"0": None, "1": None}, Answers=[{"Display": "A"}, {"Display": "B"}],
               QuestionText="Country?")
    result = import_qsf(data)
    fmt = result.drill_down_settings["consent"]["format"]
    assert fmt["levels"] == ["Country?"]
    assert fmt["source"]["columns"] == ["consent_7"]
    raw["Answers"][0]["Display"] = ""
    assert not import_qsf(data).drill_down_settings


def discarded_tree():
    from tests.surveys.test_qsf_scale_templates import example

    data = example(True)
    raw = data["SurveyElements"][1]["Payload"]
    for field in ("Answers", "AnswerOrder", "SubSelector"):
        del raw[field]
    raw.update(QuestionType="DD", Selector="DL", QuestionText="Where?",
               Choices={"8": {"Display": "Region"}, "3": {"Display": "Town"}},
               ChoiceOrder=[8, 3])
    return data, raw


def test_cli_roundtrip_without_restoring_any_deleted_items_to_live_flow(tmp_path):
    import json
    from edsl.interop.qsf import restore_drill_down
    from tests.test_cli_qsf import invoke

    data, raw = discarded_tree()
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "live.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["drill_down_templates"] == ["QIDold"]
    archived = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())["archived_questions"]
    template = archived["drill_down_templates"]["QIDold"]
    assert import_qsf(data, include_archived_questions=True).survey.question_names == ["intro"]
    paths = {"9": "East", "4": "East ~ Hill & Vale", "2": "West", "1": "West ~ Hill & Vale"}
    restored = restore_drill_down(template, paths)
    assert template == raw
    question, = restored.survey.questions
    assert question.question_options == list(paths.values())
    fmt = DrillDownFormat.model_validate(restored.drill_down_settings["old"]["format"])
    assert fmt.export_values(paths["4"]) == {"old_8": "9", "old_3": "4"}
    for invalid in ({}, {"1": "East ~ Hill"}, {"a": "A", "b": "A"},
                    {"1": "A", "2": "A ~ "}, {"a": "A", "b": "A ~ ${x}"}):
        with pytest.raises(ValueError):
            restore_drill_down(template, invalid)


@pytest.mark.parametrize("change", [
    {"Answers": {}}, {"AnswerMap": {}}, {"DisplayLogic": {"Type": "BooleanExpression"}},
    {"ChoiceOrder": [8, 8]}, {"QuestionJS": "run()"}, {"Configuration": {"Extra": True}},
])
def test_partial_or_dynamic_deleted_trees_stay_unresolved(change):
    data, raw = discarded_tree()
    raw.update(change)
    assert not import_qsf(data, include_archived_questions=True).archived_questions.drill_down_templates
