"""Source choice IDs carry their text boxes through import, shuffling and routing."""

import pytest

from edsl import Survey
from edsl.questions.exceptions import QuestionAnswerValidationError
from edsl.interop.qsf import import_qsf
from edsl.questions.question_multiple_choice_with_other import QuestionMultipleChoiceWithOther
from tests.surveys.test_qsf_choice_routes import source, check
from tests.surveys.test_qsf_choice_slots import authored


def test_save_draw_and_answer(tmp_path):
    data = authored(write_in=True)
    choices = data["SurveyElements"][0]["Payload"]["Choices"]
    choices["3"].update(Display="Team: Blue", TextEntry=True, TextEntryForceResponse=True)
    report = import_qsf(data)
    assert not report.diagnostics
    path = tmp_path / "choices.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.to_dict() == report.survey.to_dict()
    orders = set()
    for seed in range(8):
        q = survey["answer"].draw(random_seed=seed, pin_options=survey.options_to_pin["answer"])
        orders.add(tuple(q.question_options))
        assert q.write_in_options == {"Team: Blue": "required", "Other": "optional"}
        assert q.question_html_content.count('type="text"') == 2
        for value in ("Other", "Other: A", "Red", "Team: Blue: a: b"):
            assert q._validate_answer({"answer": value})["answer"] == value
        for value in ("Team: Blue", "Team: Blue:  ", "Red: a", "Other: ", "Unknown"):
            with pytest.raises(QuestionAnswerValidationError):
                q._validate_answer({"answer": value})
    assert len(orders) == 2
    instructions = str(q.get_instructions().render(q.data))
    assert "Team: Blue: [your text] (text is required)" in instructions
    assert "Other: [your text] (text is optional)" in instructions


@pytest.mark.parametrize("operator", ["Selected", "NotSelected", "Empty", "NotEmpty"])
def test_route_by_correct_owner(operator):
    data = source(operator=operator)
    data["SurveyElements"][0]["Payload"]["Choices"]["8"].update(
        Display="SPECIFY", TextEntry=True
    )
    if operator in ("Empty", "NotEmpty"):
        rule = data["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]["0"]["0"]
        rule["ChoiceLocator"] = "q://QIDcolor/ChoiceTextEntryValue/13"
    values = [
        (None, False), ("SPECIFY: x", False), ("Specify", operator in ("Selected", "NotSelected")),
        ("Specify: ': {{ color.answer }}", True), ("Blue's {shade}", False),
    ]
    check(data, [(v, hit == (operator in ("Selected", "NotEmpty"))) for v, hit in values])


@pytest.mark.parametrize("options,modes", [
    (["A", "B"], {"A": "unknown"}),
    (["A", "B"], {"C": "required"}),
    (["A", "A: B"], {"A": "optional"}),
])
def test_reject_ambiguous_or_invalid_labels(options, modes):
    with pytest.raises(ValueError):
        QuestionMultipleChoiceWithOther(
            question_name="q", question_text="Pick", question_options=options,
            write_in_options=modes,
        )


def test_checkbox_entries_survive_shuffle_validation_and_export(tmp_path):
    data = authored("MAVR", write_in=True)
    choices = data["SurveyElements"][0]["Payload"]["Choices"]
    choices["3"].update(Display="Team: Blue", TextEntry=True, TextEntryForceResponse=True)
    choices["2"].update(ExclusiveAnswer=True, TextEntry=True)
    report = import_qsf(data)
    assert not report.diagnostics
    path = tmp_path / "checkboxes.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.to_dict() == report.survey.to_dict()
    mapping = report.checkboxes["answer"]
    answers = ["Other: same", "Team: Blue: same", "Red"]
    assert mapping.encode(answers) == {
        "selected": ["4", "3", "1"], "write_ins": {"3": "same", "4": "same"}
    }
    assert mapping.encode(["Other", "Team: Blue: more: text"]) == {
        "selected": ["4", "3"], "write_ins": {"3": "more: text"}
    }
    with pytest.raises(ValueError):
        mapping.encode(["Other", "Other: repeated"])
    for seed in range(4):
        q = survey["answer"].draw(random_seed=seed, pin_options=survey.options_to_pin["answer"])
        assert q.write_in_options == {
            "Green": "optional", "Team: Blue": "required", "Other": "optional"
        }
        assert q.question_html_content.count('type="text"') == 3
        assert "Team: Blue: your response" in str(q.get_instructions().render(q.data))
        for value in (answers, ["Green: only"], ["Other"], ["Other: A", "Red"]):
            assert q._validate_answer({"answer": value})["answer"] == value
        for value in (
            ["Green: only", "Red"], ["Team: Blue"], ["Team: Blue:  "],
            ["Other", "Other: repeated"], ["Other: a", "Other: b"], ["Red: a"],
        ):
            with pytest.raises(QuestionAnswerValidationError):
                q._validate_answer({"answer": value})


@pytest.mark.parametrize("operator", ["Selected", "NotSelected", "Empty", "NotEmpty"])
def test_checkbox_entry_route(operator):
    data = source("MAVR", choice=9, operator=operator)
    data["SurveyElements"][0]["Payload"]["Choices"]["9"]["TextEntry"] = True
    if operator in ("Empty", "NotEmpty"):
        rule = data["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]["0"]["0"]
        rule["ChoiceLocator"] = "q://QIDcolor/ChoiceTextEntryValue/9"
    label = "Blue's {shade}"
    values = [
        ([], False), (["Specify: " + label + ": data"], False),
        ([label, "Specify: data"], operator in ("Selected", "NotSelected")),
        (["Red", label + ": ': {{ color.answer }}"], True),
    ]
    check(data, [(v, hit == (operator in ("Selected", "NotEmpty"))) for v, hit in values])


def test_single_required_entry_survives_pins_and_shuffle(tmp_path):
    data = authored(write_in=True)
    raw = data["SurveyElements"][0]["Payload"]
    raw["Choices"]["4"].update(TextEntryForceResponse="ON")
    survey = import_qsf(data).as_survey(strict=True)
    path = tmp_path / "required.ep"
    survey.git.save(path)
    loaded = Survey.git.load(path, sync_coop=False)
    assert loaded.options_to_pin == {"answer": ["Other", "Red"]}
    for seed in range(5):
        item = loaded["answer"].draw(random_seed=seed, pin_options=loaded.options_to_pin["answer"])
        assert item.write_in_options == {"Other": "required"}
        assert item.question_options[1] == "Other"
        for label in ("Blue", "Other: x: y"):
            assert item._validate_answer({"answer": label})["answer"] == label
        for label in ("Other", "Other:  ", "Blue: x"):
            with pytest.raises(QuestionAnswerValidationError):
                item._validate_answer({"answer": label})


def test_single_required_entry_keeps_ambiguous_label_under_review():
    data = authored(write_in=True)
    choices = data["SurveyElements"][0]["Payload"]["Choices"]
    choices["4"]["TextEntryForceResponse"] = True
    choices["1"]["Display"] = "Other: option"
    report = import_qsf(data)
    assert any("TextEntryForceResponse" in d.message for d in report.diagnostics)
    with pytest.raises(ValueError, match="write-in checks"):
        report.as_survey(strict=True)
