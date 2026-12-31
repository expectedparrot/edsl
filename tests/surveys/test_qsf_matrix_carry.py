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


def archived_slider(answer_id):
    data = slider_grid()
    _, target, _, blocks, _ = data["SurveyElements"]
    blocks = blocks["Payload"]
    blocks.append(dict(ID="BL_trash", Type="Trash", BlockElements=[blocks[0]["BlockElements"].pop()]))
    target["Payload"]["DynamicChoices"]["Locator"] = f"q://QIDused/ChoiceGroup/SelectedChoicesForAnswer/{answer_id}"
    return data


def test_deleted_sliders_with_a_valid_column_keep_a_separate_executable_pair():
    report = import_qsf(archived_slider("7"), include_archived_questions=True)
    assert "rate_x8" not in report.survey.question_names
    archive = report.archived_questions
    assert not archive.matrix_slider_templates
    pair = archive.carry_forward_blocks["QIDrate"]
    assert pair.questions[1]["carried_matrix_rows"]["answer_id"] == "7"
    assert set(pair.slider_settings) == {"rate_x8", "rate_x3"}


def test_deleted_sliders_need_an_explicit_replacement_column(tmp_path):
    import json
    from edsl.interop.qsf import restore_matrix_sliders
    from tests.test_cli_qsf import invoke

    path = tmp_path / "deleted.qsf"
    data = archived_slider("4")
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "live.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["matrix_slider_restoration"]["QIDrate"] == {
        "locator": "q://QIDused/ChoiceGroup/SelectedChoicesForAnswer/4",
        "answer_ids": ["7", "1"], "helper": "restore_matrix_sliders",
    }
    bank = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())["archived_questions"]
    template = bank["matrix_slider_templates"]["QIDrate"]
    for key, label in [("1", "No"), ("7", "Yes")]:
        pair = restore_matrix_sliders(template, answer_id=key)
        saved = Survey.from_dict(pair.survey.to_dict())
        assert pair.questions[1]["carried_matrix_rows"]["answer_id"] == key
        assert pair.slider_settings["rate_x8"]["format"]["initial_position"] == 1
        rule, = saved.rule_collection.applicable_rules(1, before_rule=True)
        assert not rule.evaluate({"used.answer": {"Lee's train": label}})
        assert rule.evaluate({"used.answer": {}})
    for invalid in ("4", "0", 1, None, "7/1"):
        with pytest.raises(ValueError, match="existing answer ID"):
            restore_matrix_sliders(template, answer_id=invalid)
    assert template == {"source": data["SurveyElements"][0]["Payload"],
                        "followup": data["SurveyElements"][1]["Payload"]}


@pytest.mark.parametrize("fault", ["live", "unused", "repeated", "unknown", "fixed", "duplicate_columns"])
def test_template_requires_a_unique_deleted_reference_to_an_existing_matrix(fault):
    data = archived_slider("4")
    first, target, _, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    if fault == "live":
        blocks[0]["BlockElements"].append(blocks.pop()["BlockElements"][0])
    elif fault == "unused":
        blocks[-1]["Type"] = "Standard"
    elif fault == "repeated":
        blocks[-1]["BlockElements"] *= 2
    elif fault == "unknown":
        target["DynamicChoices"]["Locator"] = "q://QIDlost/ChoiceGroup/SelectedChoicesForAnswer/4"
    elif fault == "fixed":
        target["Choices"] = {"1": {"Display": "Extra"}}
    elif fault == "duplicate_columns":
        first["AnswerOrder"] = ["1", "1"]
    report = import_qsf(data, include_archived_questions=True)
    assert not report.archived_questions or not report.archived_questions.matrix_slider_templates
