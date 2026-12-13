from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, shuffle

MARKER = "{~Randomized~}"


def authored(selector="SAVR", write_in=False):
    data = instrument([("answer", "follow"), ("last",)])
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionType="MC",
        Selector=selector,
        Choices={
            str(i): {"Display": label}
            for i, label in enumerate(["Red", "Green", "Blue", "Other", "Hidden"], 1)
        },
        ChoiceOrder=[1, 2, 3, 4, 5],
        Randomization={
            "Type": "Advanced",
            "EvenPresentation": False,
            "Advanced": {
                "FixedOrder": {"0": MARKER, "2": "4", "4": MARKER, "5": "1"},
                "RandomizeAll": ["3", "2"],
                "Undisplayed": ["5"],
                "RandomSubSet": [],
            },
        },
    )
    if write_in:
        raw["Choices"]["4"]["TextEntry"] = "true"
    return data


@pytest.mark.parametrize(
    "selector,write_in",
    [("SAVR", False), ("MAVR", False), ("SAVR", True), ("MAVR", True)],
)
def test_native_draw_preserves_source_slots_and_whole_block_shuffle(
    tmp_path, selector, write_in
):
    data = authored(selector, write_in)
    shuffle(data)
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not any(
        d.feature in ("Randomizer", "Randomization") for d in report.diagnostics
    )
    path = tmp_path / "choices.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.options_to_pin == {"answer": ["Other", "Red"]}
    assert survey["answer"].question_options == ["Blue", "Other", "Green", "Red"]
    assert survey.questions_to_randomize == ["answer"]
    observed = {
        tuple(
            survey["answer"]
            .draw(random_seed=i, pin_options=survey.options_to_pin["answer"])
            .question_options
        )
        for i in range(20)
    }
    assert observed == {
        ("Blue", "Other", "Green", "Red"),
        ("Green", "Other", "Blue", "Red"),
    }
    assert survey.question_order["block_order"]
    if write_in:
        assert survey["answer"].other_option_text == "Other"
    if selector == "MAVR":
        assert report.checkboxes["answer"].encode(["Red", "Blue"])["selected"] == [
            "1",
            "3",
        ]


def test_display_condition_uses_choice_id_after_reordering():
    data = authored()
    data["SurveyElements"][1]["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression",
        "inPage": True,
        "0": {
            "Type": "If",
            "0": {
                "Type": "Expression",
                "LogicType": "Question",
                "QuestionID": "QIDanswer",
                "Operator": "Selected",
                "ChoiceLocator": "q://QIDanswer/SelectableChoice/3",
            },
        },
    }
    report = import_qsf(data)
    assert report.in_page_conditions["follow"].option == "Blue"
    assert (
        report.survey.next_question("answer", {"answer": "Blue"}).question_name
        == "follow"
    )
    assert (
        report.survey.next_question("answer", {"answer": "Green"}).question_name
        == "last"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"RandomizeAll": ["3", "3"]},
        {"RandomSubSet": ["2"]},
        {"Undisplayed": ["4"]},
        {"ScaleReversal": ["1", "2"]},
    ],
)
def test_unsupported_advanced_layout_keeps_review_finding(change):
    data = authored()
    data["SurveyElements"][0]["Payload"]["Randomization"]["Advanced"].update(change)
    report = import_qsf(data)
    assert any(
        d.feature == "Randomization" and d.source_id == "QIDanswer"
        for d in report.diagnostics
    )
    assert not report.survey.options_to_pin


@pytest.mark.parametrize("even,expected", [(False, 2), (True, None)])
def test_advanced_subset_of_plain_choices_uses_native_option_sample_size(
    even, expected
):
    data = authored()
    raw = data["SurveyElements"][0]["Payload"]
    raw["Randomization"] = {
        "Type": "Advanced",
        "EvenPresentation": even,
        "Advanced": {
            "FixedOrder": ["{~SubSet~}", "{~SubSet~}"],
            "RandomSubSet": ["4", "3", "1", "2", "5"],
            "TotalRandSubset": "2",
            "RandomizeAll": [],
            "Undisplayed": [],
        },
    }
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey["answer"].option_sample_size == expected
    assert any(d.feature == "Randomization" for d in report.diagnostics) == even


@pytest.mark.parametrize("mode", ["optional", "required"])
@pytest.mark.parametrize("use_code", [True, False])
def test_inline_checkbox_values_roundtrip(tmp_path, mode, use_code):
    from edsl import QuestionCheckBoxWithOther
    from pydantic import ValidationError

    raw = authored("MAVR", True)
    raw["SurveyElements"][0]["Payload"]["Choices"]["4"]["TextEntryForceResponse"] = (
        mode == "required"
    )
    report = import_qsf(raw)
    path = tmp_path / "survey.ep"
    report.survey.git.save(path)
    question = Survey.git.load(path, sync_coop=False)["answer"]
    assert question.inline_other == mode
    q = QuestionCheckBoxWithOther(
        **{**question.data, "use_code": use_code, "exclusive_options": ["Other"]}
    )
    model = q.create_response_model()
    bare = q.question_options.index("Other") if use_code else "Other"
    ordinary = 0 if use_code else "Blue"
    typed = "Other: Red"
    assert model(answer=[typed]).answer == [typed]
    assert report.checkboxes["answer"].encode([typed]) == {
        "selected": ["4"],
        "write_ins": {"4": "Red"},
    }
    if mode == "optional":
        assert model(answer=[bare]).answer == [bare]
        assert report.checkboxes["answer"].encode(["Other"]) == {
            "selected": ["4"],
            "write_ins": {},
        }
    else:
        with pytest.raises(ValidationError):
            model(answer=[bare])
    for invalid in (
        [bare, typed],
        [typed, "Other: Blue"],
        [typed, ordinary],
        ["Other:  "],
    ):
        with pytest.raises(ValidationError):
            model(answer=invalid)
