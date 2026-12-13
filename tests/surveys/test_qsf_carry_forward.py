import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_loop_rows import source


def choices(deleted=False):
    data = source("All")
    follow, first, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    first.update(Selector="MAVR")
    follow.update(
        QuestionType="MC", Selector="MACOL", Choices=[], ChoiceOrder=[],
        Randomization={"Type": "All"},
        DynamicChoices={
            "DynamicType": "ChoiceGroup", "Type": "Dynamic",
            "Locator": "q://QID1/ChoiceGroup/SelectedChoices",
        },
    )
    if deleted:
        elements = blocks[0]["BlockElements"]
        blocks.append({"ID": "BL_trash", "Type": "Trash", "BlockElements": [elements.pop()]})
        elements.pop()
    return data


@pytest.mark.parametrize("deleted", [True, False])
def test_row_scoped_selection_and_restoration(deleted):
    data = choices(deleted)
    before = json.dumps(data)
    result = import_qsf(data, include_archived_questions=True)
    if deleted:
        assert all(row["qid"] == "QID1" for row in result.questions)
        assert not result.archived_questions.survey.questions
        result = result.archived_questions.carry_forward_blocks["QID2"]
    assert json.dumps(data) == before
    survey = Survey.from_dict(json.loads(json.dumps(result.survey.to_dict())))
    assert len(result.questions) == 4
    for key in ("2", "10"):
        first = f"loop_{key}_consent"
        name = f"loop_{key}_feedback"
        assert survey[name].question_options == "{{ " + first + ".answer }}"
        assert name in survey.questions_to_randomize
        assert result.checkboxes[name].encode(["Non"])["selected"] == ["3"]
        rule, = [r for r in survey.rule_collection.non_default_rules if r.current_q == survey.question_names.index(name)]
        assert not rule.evaluate({first + ".answer": ["Oui"]})
        for answer in ([], None):
            assert rule.evaluate({first + ".answer": answer})


@pytest.mark.parametrize("setting", [
    {"Choices": {"4": {"Display": "Extra"}}},
    {"Validation": {"Settings": {"ForceResponse": "ON"}}},
    {"DynamicChoices": {"Locator": "q://QID1/ChoiceGroup/UnselectedChoices"}},
    {"QuestionJS": "authored()"},
    {"Randomization": {"Type": "Subset"}},
])
def test_incomplete_restorations_stay_in_review(setting):
    data = choices(True)
    data["SurveyElements"][0]["Payload"].update(setting)
    bank = import_qsf(data, include_archived_questions=True).archived_questions
    assert not bank.carry_forward_blocks


def test_same_page_cannot_supply_submitted_choices():
    data = choices()
    del data["SurveyElements"][2]["Payload"][0]["BlockElements"][1]
    report = import_qsf(data)
    assert any(d.feature == "DynamicChoices" for d in report.diagnostics)


def test_missing_source_placement_cannot_restore_follow_up():
    data = choices(True)
    data["SurveyElements"][-1]["Payload"]["Flow"] = []
    bank = import_qsf(data, include_archived_questions=True).archived_questions
    assert not bank.carry_forward_blocks
