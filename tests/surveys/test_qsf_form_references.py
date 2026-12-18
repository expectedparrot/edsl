"""Submitted form rows and side-by-side text cells must retain their identities."""

import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_side_by_side import table
from tests.test_cli_qsf import invoke


def forms():
    data = instrument([["team"], ["first", "second", "third"], ["other"]])
    source, a, b, c, other, blocks, flow = data["SurveyElements"]
    source["Payload"].update(
        Selector="FORM", ChoiceOrder=[9, 4],
        Choices={"4": {"Display": "Colleague"}, "9": {"Display": "Manager"}},
    )
    source["PrimaryAttribute"] = source["Payload"]["QuestionID"] = "QID72"
    blocks["Payload"][0]["BlockElements"][0]["QuestionID"] = "QID72"
    one = "${q://QID72/ChoiceTextEntryValue/4}"
    two = "${q://QID72/ChoiceTextEntryValue/9}"
    for index, element in enumerate((a, b, c)):
        element["Payload"].update(
            QuestionType="MC", Selector="SAVR", SubSelector="TX",
            QuestionText=f"Share between <b>{one}</b> and {two}?",
            ChoiceOrder=[1, 2],
            Choices={"1": {"Display": f"{one} takes {index+1}"},
                     "2": {"Display": f"{one} and {two} split it"}},
        )
    c["Payload"]["QuestionText"] = c["Payload"]["QuestionText"].replace("QID72", "bad", 1)
    children = flow["Payload"]["Flow"]
    children[1:] = [randomizer(children[1:])]
    return data


def test_form_recovery_is_auditable_and_preserves_native_block_draw(tmp_path):
    data = forms()
    report = import_qsf(data)
    receipt, = [r["recovered_form_reference"] for r in report.questions if "recovered_form_reference" in r]
    assert receipt["matching_questions"] == ["QIDfirst", "QIDsecond"]
    assert receipt["source_name"] == "team_4"
    assert receipt["original"] == "${q://bad/ChoiceTextEntryValue/4}"
    assert any(d.feature == "RecoveredFormReference" for d in report.diagnostics)
    assert not any(d.feature == "Randomizer" for d in report.diagnostics)
    assert receipt["original"] in data["SurveyElements"][3]["Payload"]["QuestionText"]
    survey = Survey.from_dict(report.survey.to_dict())
    assert next(iter(survey.draw_question_plan(order_seed=3)["block_order"].values()))
    shown = survey["third"].render({"team_4": {"answer": "{{ 7*7 }}"}, "team_9": {"answer": "Kim"}})
    assert shown.question_text == "Share between {{ 7*7 }} and Kim?"
    assert shown.question_options == ["{{ 7*7 }} takes 3", "{{ 7*7 }} and Kim split it"]
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    result, output = invoke(path, tmp_path / "survey.ep")
    assert result.exit_code == 0, result.output
    assert output["data"]["recovered_form_references"] == [dict(qid="QIDthird", **receipt)]


@pytest.mark.parametrize("variant", ["real_id", "another_field", "one_option", "one_peer", "future", "defined"])
def test_no_guess_for_unconfirmed_form_bindings(variant):
    data = forms()
    source, a, b, c, other, blocks, flow = data["SurveyElements"]
    raw = c["Payload"]
    if variant == "real_id":
        raw["QuestionText"] = raw["QuestionText"].replace("bad", "QID771")
    if variant == "another_field":
        raw["QuestionText"] = raw["QuestionText"].replace("/4}", "/6}")
    if variant == "one_option":
        raw["Choices"]["1"]["Display"] = "Keep everything"
    if variant == "one_peer":
        a["Payload"]["Choices"]["1"]["Display"] = "Other option"
    if variant == "future":
        flow["Payload"]["Flow"].reverse()
    if variant == "defined":
        other["Payload"]["QuestionID"] = other["PrimaryAttribute"] = "bad"
        blocks["Payload"][2]["BlockElements"][0]["QuestionID"] = "bad"
    report = import_qsf(data)
    assert not any("recovered_form_reference" in r for r in report.questions)
    assert "${q://" in report.survey["third"].question_text


def cell_survey(locator, page=True):
    data = instrument([["feedback", "follow"]])
    first, second, blocks, _ = data["SurveyElements"]
    _, original, column = table()
    column.update(Selector="TE", SubSelector="Medium", RecodeValues={})
    original.update(Randomization={"Type": "All"})
    first.update(PrimaryAttribute="QID2", Payload=original)
    elements = blocks["Payload"][0]["BlockElements"]
    elements[0]["QuestionID"] = "QID2"
    if page:
        elements.insert(1, {"Type": "Page Break"})
    second["Payload"]["QuestionText"] = "Recall ${q://" + locator + "}."
    return data


@pytest.mark.parametrize("separator", ["#", "%23"])
def test_side_by_side_cell_by_id_across_shuffle_and_reload(separator):
    report = import_qsf(cell_survey("QID2" + separator + "4/ChoiceTextEntryValue/3/7"))
    survey = Survey.from_dict(report.survey.to_dict())
    first, second = survey.questions
    assert first.randomize_items
    answer = {"First": {"4": {"1": "other", "7": "Arun {{ 3 * 3 }}"}}, "Second": {"4": {"7": "Jo"}}}
    assert second.render({first.question_name: {"answer": answer}}).question_text == "Recall Arun {{ 3 * 3 }}."
    for missing in ({}, {"First": {}}, {"First": {"4": {"7": 3}}}, None):
        assert second.render({first.question_name: {"answer": missing}}).question_text == "Recall ."
    assert second.render({}).question_text == "Recall ."


@pytest.mark.parametrize("column,cell,page", [("5", "3/7", True), ("4", "7/3", True), ("4", "3/7", False)])
def test_table_requires_known_subquestion_cell_and_page_boundary(column, cell, page):
    locator = f"QID2%23{column}/ChoiceTextEntryValue/{cell}"
    report = import_qsf(cell_survey(locator, page))
    assert locator in report.survey["follow"].question_text


def test_table_entry_cli_guidance(tmp_path):
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(cell_survey("QID2%234/ChoiceTextEntryValue/3/7")))
    result, output = invoke(path, tmp_path / "survey.ep")
    assert result.exit_code == 0, result.output
    assert output["data"]["answer_piping_questions"] == ["follow"]
    assert "answer-piping.md" in output["data"]["answer_piping_guide"]
