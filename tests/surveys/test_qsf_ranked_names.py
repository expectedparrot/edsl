"""Enter names once, filter by a matrix column, then rank the eligible IDs."""

import copy
import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_entered_form_rows import roster
from tests.surveys.test_qsf_native_randomization import instrument


def example(filtered=True):
    data = roster()
    form, grid, blocks, flow = [e["Payload"] for e in data["SurveyElements"]]
    form["Validation"] = {"Settings": {"ForceResponse": "OFF", "Type": "None"}}
    grid["Validation"] = {"Settings": {"ForceResponse": "OFF", "Type": "None"}}
    rank, follow, table = instrument([["pick", "about", "grid"]])["SurveyElements"][:3]
    prefix = "xx" if filtered else "x"
    locator = "QIDrate/ChoiceGroup/SelectedChoicesForAnswer/2" if filtered else "QIDnames/ChoiceGroup/EnteredChoicesTextEntry"
    rank["Payload"].update(
        QuestionType="RO", Selector="SB", QuestionText="Rank names",
        Validation={"Settings": {"Type": "None"}}, Choices=[], ChoiceOrder=[],
        RecodeValues={prefix + cid: str(i) for i, cid in enumerate(form["ChoiceOrder"], 1)},
        DynamicChoices=dict(Type="Dynamic", DynamicType="ChoiceGroup", Locator="q://" + locator),
    )
    top = "${q://QIDpick/ChoiceGroup/ChoiceWithLowestValue}"
    follow["Payload"].update(QuestionText="Describe " + top, DisplayLogic={
        "Type": "BooleanExpression", "0": {"Type": "If", "0": dict(
            Type="Expression", LogicType="Question", Operator="Displayed", QuestionID="QIDpick",
            ChoiceLocator="q://QIDpick/ChoiceNumericEntryValue/" + prefix + "3",
            LeftOperand="q://QIDpick/ChoiceDisplayed/" + prefix + "3",
        )},
    })
    table["Payload"].update(
        QuestionType="Matrix", Selector="Likert", SubSelector="MultipleAnswer",
        QuestionText="About " + top, Choices={"2": {"Display": "Knows " + top}, "1": {"Display": "Other"}},
        ChoiceOrder=["1", "2"], Answers={"7": {"Display": "Confirm " + top}}, AnswerOrder=["7"],
        Validation={"Settings": {"Type": "None", "ForceResponse": "OFF"}},
    )
    data["SurveyElements"][2:2] = [rank, follow, table]
    for q in (rank, follow, table):
        blocks[0]["BlockElements"].extend([
            {"Type": "Page Break"}, {"Type": "Question", "QuestionID": q["PrimaryAttribute"]},
        ])
    return data


@pytest.mark.parametrize("filtered", [False, True])
def test_submitted_field_keys_survive_rank_and_recall(filtered):
    data = example(filtered)
    original = copy.deepcopy(data)
    report = import_qsf(data)
    assert data == original
    survey = Survey.from_dict(report.survey.to_dict())
    first, second, third, rate, rank, about, table = survey.question_names
    literal = "{{ literal }} O'Brien"
    values = {first: literal, second: "", third: literal, rate: dict.fromkeys(["row_3", "row_1", "row_8"], "High")}

    def render(name):
        return survey[name].render({k: {"answer": v} for k, v in values.items()})

    def skipped(name):
        rules = survey.rule_collection.applicable_rules(survey.question_names.index(name), before_rule=True)
        return any(rule.evaluate(values) for rule in rules)

    keys = ["field_3", "field_8"]
    saved = render(rank)
    assert saved.option_labels == dict.fromkeys(keys, literal)
    assert saved.num_selections == 2 and saved.question_options == keys
    assert not skipped(rank) and not skipped(about)
    assert render(about).question_text.strip() == "Describe"
    values[third] = "New name"
    values[rank] = keys[::-1]
    assert render(about).question_text == "Describe New name"
    prefix = "xx" if filtered else "x"
    assert report.rankings[rank].encode(values[rank]) == {
        prefix + "3": "2", prefix + "1": "", prefix + "8": "1",
    }
    values[rank] = {"field_3": 1, "field_8": 2}
    assert render(about).question_text == "Describe " + literal
    assert render(table).column_labels == {"column_7": "Confirm " + literal}
    assert render(table).item_labels == {"row_1": "Other", "row_2": "Knows " + literal}
    if filtered:
        values[rate]["row_3"] = "Low"
    else:
        values[first] = ""
    assert skipped(about) and not skipped(rank)
    assert render(rank).question_options == ["field_8"]
    assert render(about).question_text.strip() == "Describe"
    values[third] = ""
    assert skipped(rank)


@pytest.mark.parametrize("issue", ["recode", "absent", "custom", "same_page", "fixed"])
def test_indeterminate_ranks_require_review(issue):
    data = example()
    form, grid, rank, _, _, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    if issue == "recode":
        rank["RecodeValues"]["xx1"] = "99"
    elif issue == "absent":
        rank["DynamicChoices"]["Locator"] = "q://QIDrate/ChoiceGroup/SelectedChoicesForAnswer/98"
    elif issue == "custom":
        rank["Validation"]["Settings"]["Type"] = "CustomValidation"
    elif issue == "same_page":
        blocks[0]["BlockElements"].pop(3)
    else:
        rank["Choices"] = {"7": {"Display": "Other"}}
        rank["ChoiceOrder"] = ["7"]
    assert not import_qsf(data).questions[2].get("form_choices")


def test_cli_keeps_grid_and_field_identifiers(tmp_path):
    path = tmp_path / "test.qsf"
    path.write_text(json.dumps(example()))
    run = CliRunner().invoke(app, ["surveys", "import-qsf", str(path), "-o", str(tmp_path / "test.ep")])
    assert run.exit_code == 0, run.output
    binding, = json.loads(run.output)["data"]["form_choices"]
    assert binding["matrix_id"] == "QIDrate" and binding["answer_id"] == "2"
    assert binding["flow_id"] == "FL_0" and list(binding["fields"]) == ["3", "1", "8"]
