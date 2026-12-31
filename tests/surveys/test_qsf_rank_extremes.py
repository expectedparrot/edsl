"""A submitted number is eligible only while its checkbox remains selected."""

import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf, restore_choice_copy
from edsl.questions.exceptions import QuestionValueError
from tests.surveys.test_qsf_selected_rank_entries import entries, pictures
from tests.test_cli_qsf import invoke


def extreme(trash, images, high):
    data, _, _ = entries(trash, images)
    block = data["SurveyElements"][2]["Payload"][0]
    end = "ChoiceWithHighestValue" if high else "ChoiceWithLowestValue"
    child = dict(QuestionID="QID3", QuestionType="MC", Selector="SAVR", SubSelector="TX",
                 DataExportTag="pick", QuestionText="&nbsp;", Choices=[], ChoiceOrder=[],
                 Validation={"Settings": {"Type": "None", "ForceResponse": "OFF"}},
                 DynamicChoices=dict(DynamicType="ChoiceGroup", Type="Dynamic",
                                     Locator=f"q://QID2/ChoiceGroup/{end}"),
                 RecodeValues={"xx3": "9"})
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=child))
    if not trash:
        block["BlockElements"].append({"Type": "Page Break"})
    block["BlockElements"].append({"Type": "Question", "QuestionID": "QID3"})
    return data, block, child


@pytest.mark.parametrize("trash", [False, True])
@pytest.mark.parametrize("images", [False, True])
@pytest.mark.parametrize("high", [False, True])
def test_extreme_resolves_selected_rows_and_ties(tmp_path, trash, images, high):
    data, _, _ = extreme(trash, images, high)
    before = json.dumps(data)
    result = import_qsf(data, graphics=pictures(tmp_path)[1], include_archived_questions=True)
    assert json.dumps(data) == before
    if trash:
        assert not result.questions
        result = result.archived_questions.carry_forward_blocks["QID3"]
    binding = result.questions[-1]["rank_extreme"]
    assert binding == dict(source_id="QID2", checkbox_id="QID1", direction="highest" if high else "lowest",
                           ties="all", recodes={"xx3": "9"})
    saved = Survey.from_dict(result.survey.to_dict())
    picker, follow = saved["consent"], saved["pick"]
    names = result.questions[1]["edsl_names"]
    options = picker.question_options
    assert result.humanize_schema["questions"]["pick"]["optional"]
    for picked, values, expected in [
        ([0, 1], [0, 4, 99], ["xx3"] if high else ["xx7"]),
        ([2, 0], [-2, 99, -2], ["xx7", "xx5"]),
        ([1, 2], [-5, 2, 1], ["xx3"] if high else ["xx5"]),
        ([0, 1], [2, 2, None], ["xx7", "xx3"]),
    ]:
        context = {"consent": {"answer": [options[i] for i in picked]}}
        context.update({key: {"answer": value} for key, value in zip(names, values) if value is not None})
        rendered = follow.render(context)
        assert rendered.question_options == expected
        bank = rendered.option_content if images else rendered.option_labels
        assert list(bank) == expected
        for key in expected:
            option = options[["xx7", "xx3", "xx5"].index(key)]
            assert bank[key] == (picker.option_content[option] if images else option)
        rendered.create_response_model()(answer=expected[0])
    if images:
        with pytest.raises(QuestionValueError):
            follow.render({"consent": {"answer": []}})
        bad = follow.to_dict()
        bad["question_options"] = "{{ ['unknown'] }}"
        with pytest.raises(QuestionValueError):
            type(follow).from_dict(bad).render({})


@pytest.mark.parametrize("case", ["script", "same_page", "recode", "extra", "controller", "rank", "missing"])
def test_invalid_extreme(case):
    data, block, child = extreme(False, False, False)
    if case == "script":
        child["QuestionJS"] = "xyz"
    elif case == "same_page":
        block["BlockElements"].pop(-2)
    elif case == "recode":
        child["RecodeValues"]["xx99"] = "2"
    elif case == "extra":
        child["Choices"] = {"2": {"Display": "Unexpected"}}
    elif case == "controller":
        child["DisplayLogic"] = {"Type": "Unknown"}
    elif case == "rank":
        data["SurveyElements"][0]["Payload"]["Validation"]["Settings"]["ForceResponse"] = "OFF"
    else:
        child["DynamicChoices"]["Locator"] = "q://QID99/ChoiceGroup/ChoiceWithLowestValue"
    assert not any(r.get("rank_extreme") for r in import_qsf(data).questions)


def definition(key):
    return dict(QuestionID=key, QuestionType="MC", Selector="SAVR", SubSelector="TX",
                QuestionText=key, DataExportTag="test_" + key, ChoiceOrder=["1", "2"],
                Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
                Validation={"Settings": {"Type": "None", "ForceResponse": "OFF"}})


def with_live_question(data):
    elements = data["SurveyElements"]
    elements.append(dict(Element="SQ", PrimaryAttribute="QIDlive", Payload=definition("QIDlive")))
    elements[2]["Payload"].append(dict(ID="BL_live", Type="Standard", BlockElements=[
        dict(Type="Question", QuestionID="QIDlive"),
    ]))
    elements[3]["Payload"]["Flow"] = [dict(Type="Block", ID="BL_live")]
    return data


def broken_copy():
    data, block, child = extreme(True, False, False)
    rank, parent = [e["Payload"] for e in data["SurveyElements"][:2]]
    rank.clear()
    rank.update(QuestionID="QID2", DataExportTag="source", QuestionType="DB", Selector="TB",
                QuestionText="Old display")
    child.pop("RecodeValues")
    child["DynamicChoices"]["Locator"] = "q://QID2/ChoiceGroup/AllChoices?displayLogic=0"
    term = dict(QuestionID="QID1", QuestionIDFromLocator="QID1", Operator="Displayed",
                LogicType="Question", Type="Expression", ChoiceLocator="q://QID1/SelectableChoice/2",
                LeftOperand="q://QID1/ChoiceDisplayed/2")
    child["DisplayLogic"] = {"0": {"0": term, "Type": "If"}, "Type": "BooleanExpression"}
    return data


def test_restore_copy_with_controller(tmp_path):
    path = tmp_path / "archived.qsf"
    data = with_live_question(broken_copy())
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "live.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["choice_copy_restoration"]["QID3"]["required"] == {"QID2": [], "QID1": ["2"]}
    archive = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())["archived_questions"]
    template = archive["choice_copy_templates"]["QID3"]
    before = json.dumps(template)
    items = {k: definition(k) for k in ("QID1", "QID2")}
    loc = "q://QID2/SelectableChoice/1"
    term = dict(LogicType="Question", QuestionID="QID2", Operator="Selected",
                ChoiceLocator=loc, LeftOperand=loc, Type="Expression")
    items["QID1"]["DisplayLogic"] = {"0": {"0": term, "Type": "If"}, "Type": "BooleanExpression"}
    restored = restore_choice_copy(template, questions=items)
    saved = Survey.from_dict(restored.survey.to_dict())
    assert saved["pick"].question_options == ["Yes", "No"]
    rule, = saved.rule_collection.applicable_rules(2, before_rule=True)
    assert rule.evaluate({"test_QID2.answer": "No", "test_QID1.answer": "Yes"})
    assert not rule.evaluate({"test_QID2.answer": "Yes", "test_QID1.answer": None})
    assert json.dumps(template) == before
    with pytest.raises(ValueError):
        restore_choice_copy(template, questions={"QID2": items["QID2"]})
    items["QID1"]["Choices"].pop("2")
    items["QID1"]["ChoiceOrder"].pop()
    with pytest.raises(ValueError):
        restore_choice_copy(template, questions=items)


def test_cli_archived_extreme(tmp_path):
    path = tmp_path / "archived.qsf"
    path.write_text(json.dumps(with_live_question(extreme(True, False, True)[0])))
    result, receipt = invoke(path, tmp_path / "live.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    record, = receipt["data"]["rank_extremes"]
    assert record["archive_block"] == record["qid"] == "QID3"
    assert record["direction"] == "highest" and record["recodes"] == {"xx3": "9"}


def test_runner_resolves_only_selected_images(tmp_path):
    import re
    from edsl import Model

    data, _, child = extreme(False, True, True)
    child["QuestionText"] = "Which tied picture?"
    result = import_qsf(data, graphics=pictures(tmp_path)[1])

    def reply(user_prompt, system_prompt, files_list):
        if "Which days" in user_prompt:
            return json.dumps(re.findall(r"choice_[0-9]+", user_prompt))
        if "Which tied picture" in user_prompt:
            shown = re.findall(r"xx[0-9]+", user_prompt)
            assert len(shown) == 2 and len(files_list) == len(set(re.findall(r"<see file (\w+)>", user_prompt)))
            return shown[-1]
        return "2"

    row, = result.survey.by(result.scenario_list).by(Model("test", func=reply)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exceptions=True
    )
    assert row.answer["pick"].replace("xx", "choice_") in row.answer["consent"]


@pytest.mark.parametrize("change", ["live", "condition", "choices", "duplicate", "controller"])
def test_broken_reference_template_requires_unambiguous_trash(change):
    data = broken_copy()
    rank, parent, blocks, flow, child = [e["Payload"] for e in data["SurveyElements"]]
    if change == "live":
        blocks[0]["Type"] = "Standard"
        flow["Flow"] = [dict(Type="Block", ID=blocks[0]["ID"])]
    elif change == "condition":
        child["DisplayLogic"]["0"]["0"]["QuestionIDFromLocator"] = "QIDmissing"
    elif change == "choices":
        child["Choices"] = {"1": {"Display": "Own choice"}}
    elif change == "duplicate":
        blocks[0]["BlockElements"].append(dict(Type="Question", QuestionID="QID2"))
    else:
        parent["Choices"]["2"] = {"Display": "Real option"}
    result = import_qsf(data, include_archived_questions=True)
    assert not result.archived_questions or not result.archived_questions.choice_copy_templates


def test_exposure_is_not_assumed_for_a_subset():
    template = import_qsf(broken_copy(), include_archived_questions=True).archived_questions.choice_copy_templates["QID3"]
    items = {k: definition(k) for k in ("QID1", "QID2")}
    items["QID1"]["Randomization"] = dict(Type="Advanced", Advanced=dict(
        RandomSubSet=["1", "2"], TotalRandSubset=1, FixedOrder=["{~SubSet~}"],
    ))
    with pytest.raises(ValueError, match="display conditions"):
        restore_choice_copy(template, questions=items)
