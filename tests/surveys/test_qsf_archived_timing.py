"""An archived timer can depend on choices outside the block being restored."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_page_timers import source


def condition(*terms):
    return {"Type": "BooleanExpression", "0": {
        "Type": "If", **{str(i): dict(term, Type="Expression", **({"Conjuction": "Or"} if i else {}))
                         for i, term in enumerate(terms)}
    }}


def study(balanced=False):
    labels = ["A", "B"] if balanced else ["A"]
    data = instrument([["live"], labels, ["follow", "anchor", "timer"]])
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    del flow[1:]
    blocks = elements[-2]["Payload"]
    blocks[1]["Type"] = "Trash"
    blocks[2]["Type"] = "Standard"
    if balanced:
        flow.insert(0, randomizer([
            {"Type": "EmbeddedData", "FlowID": "FL_" + arm, "EmbeddedData": [{"Field": "arm", "Value": arm}]}
            for arm in labels
        ], SubSet=1, EvenPresentation=True))
    terms = []
    for entry, arm in zip(elements[1:-5], labels, strict=True):
        raw = entry["Payload"]
        raw.update(
            QuestionType="MC", Selector="SAVR", SubSelector="TX",
            Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}}, ChoiceOrder=[1, 2],
            Validation={"Settings": {"Type": "None", "ForceResponse": "ON", "ForceResponseType": "ON"}},
        )
        if balanced:
            raw["DisplayLogic"] = condition(dict(LogicType="EmbeddedField", LeftOperand="arm",
                                                 Operator="EqualTo", RightOperand=arm))
            raw["Randomization"] = {"Type": "All"}
        locator = f"q://QID{arm}/SelectableChoice/2"
        terms.append(dict(LogicType="Question", QuestionID="QID" + arm, ChoiceLocator=locator,
                          LeftOperand=locator, Operator="Selected" if balanced else "NotSelected"))
    elements[-5]["Payload"]["DisplayLogic"] = condition(*terms)
    elements[-3]["Payload"] = dict(source()[2], QuestionID="QIDtimer")
    return data


@pytest.mark.parametrize("balanced", [False, True])
def test_prior_page_and_choice_guards_survive_roundtrip(balanced):
    data = study(balanced)
    original = deepcopy(data)
    live = import_qsf(data)
    result = import_qsf(data, include_archived_questions=True)
    assert data == original and result.survey.question_names == live.survey.question_names
    assert result.page_timers == []
    package = result.archived_questions.timed_blocks["BL_2"]
    saved = Survey.from_dict(package.survey.to_dict())
    validate_humanize_schema(saved, package.humanize_schema)
    timer, = package.page_timers
    first, last = saved.question_groups[timer["timer"]["page"]["group"]]
    assert saved.question_names[first:last+1] == ["follow", "anchor"]
    previous = timer["prior_answers"]
    assert previous["block_id"] == "BL_1"
    assert previous["question_ids"] == (["QIDA", "QIDB"] if balanced else ["QIDA"])
    rule, = [r for r in saved.rule_collection if r.before_rule and r.current_q == first]
    if balanced:
        assert previous["draw_flow_id"] == "FL_order"
        assert package.scenario_list_method == "balanced"
        assert set(saved.questions_to_randomize) == {"A", "B"}
        for arm, other in (("A", "B"), ("B", "A")):
            assert rule.evaluate({"qsf_arm": arm, arm: "Yes", other: "No"})
            assert not rule.evaluate({"qsf_arm": arm, arm: "No", other: "Yes"})
    else:
        assert not rule.evaluate({"A": "Yes"})
        assert rule.evaluate({"A": "No"})


@pytest.mark.parametrize("problem", ["live", "duplicate", "optional", "unknown", "draw", "guard", "skip"])
def test_ambiguous_or_unavailable_inputs_do_not_create_a_timer(problem):
    data = study(problem in {"draw", "guard"})
    elements = data["SurveyElements"]
    raw = elements[1]["Payload"]
    blocks = elements[-2]["Payload"]
    flow = elements[-1]["Payload"]["Flow"]
    if problem == "live":
        blocks[1]["Type"] = "Standard"
        flow.append({"Type": "Block", "ID": "BL_1", "FlowID": "FL_1"})
    elif problem == "duplicate":
        blocks[1]["BlockElements"] *= 2
    elif problem == "optional":
        raw.pop("Validation")
    elif problem == "unknown":
        raw["Choices"].pop("2")
    elif problem == "draw":
        flow[0]["SubSet"] = 2
    elif problem == "guard":
        raw["DisplayLogic"]["0"]["0"]["RightOperand"] = "B"
    elif problem == "skip":
        blocks[1]["BlockElements"][0]["SkipLogic"] = [{}]
    assert not import_qsf(data, include_archived_questions=True).archived_questions.timed_blocks


def test_cli_lists_prior_answers(tmp_path):
    path = tmp_path / "test.qsf"
    path.write_text(json.dumps(study()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--include-archived-questions",
        "--output", str(tmp_path / "test.ep"),
    ])
    assert result.exit_code == 0, result.output
    row, = json.loads(result.output)["data"]["archived_timer_inputs"]
    assert row == {"block_id": "BL_2", "qid": "QIDtimer",
                   "prior_answers": {"block_id": "BL_1", "question_ids": ["QIDA"]}}


def test_picture_above_required_choices_keeps_size_and_prompt():
    from edsl import QuestionImageClick

    image = QuestionImageClick.example().stimulus_file()
    data = study()
    raw = data["SurveyElements"][1]["Payload"]
    raw["QuestionText"] = ('<div><img style="width: 129px; height: 337px;" '
                           'src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_chart">Choose one</div>')
    result = import_qsf(data, graphics={"IM_chart": image}, include_archived_questions=True)
    package = result.archived_questions.timed_blocks["BL_2"]
    saved = Survey.from_dict(package.survey.to_dict())
    validate_humanize_schema(saved, package.humanize_schema)
    assert saved["A"].question_options == ["Yes", "No"]
    picture, text = package.humanize_schema["questions"]["A"]["prompt_content"][0]["children"]
    assert text == "Choose one" and (picture["width"], picture["height"]) == (129, 337)
    assert picture["field"] in saved["A"].question_text
    assert package.scenario_list[0][picture["field"]].base64_string == image.base64_string
