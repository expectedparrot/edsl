"""Follow-up grids select required matrix rows by scale ID, even in a shuffled block."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def grids(mode="Selected", *, page=False, shuffle=False):
    data = instrument([["used", "rate"], ["finish"]])
    source, target, _, blocks, flow = data["SurveyElements"]
    for raw in (source["Payload"], target["Payload"]):
        raw.update(
            QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
            Answers={"7": {"Display": "Yes"}, "1": {"Display": "No"}},
            AnswerOrder=["7", "1"],
            Validation={"Settings": {"ForceResponse": "ON", "Type": "None"}},
        )
    source["Payload"].update(
        Choices={"8": {"Display": "Lee's train"}, "3": {"Display": 'Bus "B"'}},
        ChoiceOrder=[8, 3], Randomization={"Type": "All"},
    )
    target["Payload"].update(DynamicChoices={
        "Type": "Dynamic", "DynamicType": "ChoiceGroup",
        "Locator": f"q://QIDused/ChoiceGroup/{mode}ChoicesForAnswer/7",
    })
    if page:
        blocks["Payload"][0]["BlockElements"].insert(1, {"Type": "Page Break"})
    if shuffle:
        children = flow["Payload"]["Flow"]
        flow["Payload"]["Flow"] = [randomizer(children)]
    return data


@pytest.mark.parametrize("mode", ["Selected", "Unselected"])
@pytest.mark.parametrize("page,shuffle", [(False, False), (True, False), (False, True)])
def test_only_matching_rows_are_asked_after_submission(mode, page, shuffle):
    report = import_qsf(grids(mode, page=page, shuffle=shuffle))
    assert not any(d.feature in ("Randomizer", "DynamicChoices") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    receipt = report.questions[1]["carried_matrix_rows"]
    assert receipt == dict(source_id="QIDused", answer_id="7", selected=mode == "Selected",
                           rows={"8": "row_8", "3": "row_3"})
    rule, = survey.rule_collection.applicable_rules(1, before_rule=True)
    assert rule.evaluate({})
    for first in ("Yes", "No"):
        for second in ("Yes", "No"):
            answer = {'Bus "B"': second, "Lee's train": first}
            expected = {k: v for k, v in [("row_8", "Lee's train"), ("row_3", 'Bus "B"')]
                        if (answer[v] == "Yes") == (mode == "Selected")}
            assert rule.evaluate({"used.answer": answer}) == (not expected)
            if expected:
                shown = survey["rate"].render({"used": {"answer": answer}})
                assert shown.question_items == list(expected)
                assert shown.item_labels == expected


@pytest.mark.parametrize("variant", ["missing_column", "partial", "incomplete_order", "mixed", "wrong_source"])
def test_uncertain_matrix_row_sets_stay_unmapped(variant):
    data = grids()
    source, target = [e["Payload"] for e in data["SurveyElements"][:2]]
    if variant == "missing_column":
        target["DynamicChoices"]["Locator"] += "0"
    elif variant == "partial":
        source["Validation"]["Settings"]["ForceResponse"] = "OFF"
    elif variant == "incomplete_order":
        source["ChoiceOrder"] = [8]
    elif variant == "mixed":
        target["Choices"] = {"1": {"Display": "Other"}}
    else:
        target["DynamicChoices"]["Locator"] = target["DynamicChoices"]["Locator"].replace("QIDused", "QIDfinish")
    report = import_qsf(data)
    assert not any("carried_matrix_rows" in r for r in report.questions)
    assert any(d.feature == "DynamicChoices" for d in report.diagnostics)


def slider_grid():
    data = grids(shuffle=True)
    target = data["SurveyElements"][1]["Payload"]
    for key in ("SubSelector", "Answers", "AnswerOrder"):
        target.pop(key)
    target.update(QuestionType="Slider", Selector="HSLIDER", Configuration={
        "CSSliderMin": 0, "CSSliderMax": 10, "NumDecimals": 2, "SnapToGrid": False,
        "CustomStart": True, "SliderStartPositions": {"x8": 0.1, "x3": 0.4},
    })
    return data


def test_slider_guards_and_start_positions_follow_row_ids():
    report = import_qsf(slider_grid())
    assert not any(d.feature in ("Randomizer", "DynamicChoices") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert report.questions[1]["carried_matrix_rows"]["rows"] == {"8": "rate_x8", "3": "rate_x3"}
    for index, start in [(1, 1), (2, 4)]:
        item = survey.questions[index]
        assert report.slider_settings[item.question_name]["format"]["initial_position"] == start
        rule, = survey.rule_collection.applicable_rules(index, before_rule=True)
        assert rule.evaluate({})
        for selection in ("Yes", "No"):
            answer = {"Lee's train": selection, 'Bus "B"': "No"}
            assert rule.evaluate({"used.answer": answer}) == (index == 2 or selection != "Yes")
