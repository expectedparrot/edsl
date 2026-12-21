"""A displayed option may never be submitted by a human respondent."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_stratified_allocation import branch


def choice(q, labels):
    q.update(
        QuestionType="MC", Selector="SAVR", ChoiceOrder=list(labels),
        Choices={key: {"Display": text} for key, text in labels.items()},
    )


def study():
    data = instrument([["1"], ["2"], ["3"]])
    first, driver, target, blocks, root = [e["Payload"] for e in data["SurveyElements"]]
    root["Flow"].insert(1, randomizer([
        {"Type": "EmbeddedData", "FlowID": f"FL_{value}",
         "EmbeddedData": [{"Field": "firm", "Value": value}]}
        for value in ("North", "South")
    ], SubSet=1, EvenPresentation=True))
    choice(driver, {"1": "One", "10": "Ten", "11": "Company ${e://Field/firm}"})
    driver["Randomization"] = {
        "Type": "Advanced", "EvenPresentation": True,
        "Advanced": {"RandomSubSet": ["1", "10", "11"], "TotalRandSubset": 1,
                     "FixedOrder": ["{~SubSet~}"], "Undisplayed": []},
    }
    target["QuestionText"] = "Explain ${lm://Field/1} in ${lm://Field/2}."
    locator = "q://QID2/ChoiceGroup/DisplayedChoices"
    blocks[2]["Options"] = {
        "Looping": "Question",
        "LoopingOptions": {
            "QID": "QID2", "Locator": locator, "ChoiceGroupLocator": locator,
            "Static": {key: {"2": f"room {key}"} for key in driver["ChoiceOrder"]},
            "Randomization": "None",
        },
    }
    return data


def test_displayed_identifier_survives_save_and_blank_answer(tmp_path):
    report = import_qsf(study(), allocation_scope="test")
    draw, = [p for p in report.assignments if p["kind"] == "balanced_choice_subset"]
    plan, = [p for p in report.assignments if p.get("displayed_choice")]
    assert plan["displayed_choice"]["draw"] == draw["question"]
    path = tmp_path / "draw.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    field = draw["label_fields"]["firm"]
    for firm in ("North", "South"):
        for value, label in (("1", "One"), ("10", "Ten"), ("11", "Company " + firm)):
            answers = {draw["question"]: {"answer": value}, field: {"answer": firm}}
            assert survey[draw["target"]].render(answers).question_options == [label]
            for key, row in plan["rows"].items():
                name, = row["questions"]
                index = survey.question_names.index(name)
                rule, = [r for r in survey.rule_collection if r.before_rule and r.current_q == index]
                assert rule.evaluate({draw["question"] + ".answer": value}) == (key != value)
                if key == value:
                    assert survey[name].render(answers).question_text == f"Explain {label} in room {key}."


@pytest.mark.parametrize("fault", ["locator", "cell", "pool", "collision", "repeat", "subset"])
def test_ambiguous_displayed_choice_stays_in_review(fault):
    data = study()
    first, driver, target, blocks, root = [e["Payload"] for e in data["SurveyElements"]]
    spec = blocks[2]["Options"]["LoopingOptions"]
    if fault == "locator":
        spec["Locator"] = "q://QID1/ChoiceGroup/DisplayedChoices"
    elif fault == "cell":
        spec["Static"]["1"]["1"] = "wrong"
    elif fault == "pool":
        del spec["Static"]["11"]
    elif fault == "collision":
        driver["Choices"]["1"]["Display"] = "Company South"
    elif fault == "repeat":
        root["Flow"].insert(3, {**root["Flow"][2], "FlowID": "FL_other"})
    elif fault == "subset":
        spec.update(Randomization="Subset", TotalRandSubset=1)
    report = import_qsf(data, allocation_scope="test")
    assert not any(p.get("displayed_choice") for p in report.assignments)
    assert any(d.feature in ("Looping", "LoopingOptions", "Randomization") for d in report.diagnostics)


def test_retry_rechecks_the_entire_visibility_chain_after_an_edit():
    data = instrument([["1", "2", "3"], ["retry"]])
    entry, second, quiz, _, _, root = [e["Payload"] for e in data["SurveyElements"]]
    for q in (entry, second, quiz):
        choice(q, {"1": "Yes", "2": "No"})
    for source, q in (("QID1", second), ("QID2", quiz)):
        q["InPageDisplayLogic"] = dict(branch(source, "1", [], "")["BranchLogic"], inPage=True)
    retry = branch("QID3", "1", [root["Flow"][1]], "FL_retry")
    retry["BranchLogic"]["0"]["0"]["Operator"] = "NotSelected"
    root["Flow"][1] = retry
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = report.survey
    rule, = [r for r in survey.rule_collection if r.before_rule and r.current_q == survey.question_names.index("retry")]
    first, second, quiz = [n + ".answer" for n in survey.question_names[:3]]
    for a, b, c in (("Yes", "Yes", "Yes"), ("Yes", "Yes", "No"), ("No", "Yes", "No"), ("Yes", "No", "No")):
        assert rule.evaluate({first: a, second: b, quiz: c}) == (a != "Yes" or b != "Yes" or c == "Yes")


def test_cli_reports_the_shared_draw(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    path, report = tmp_path / "sample.qsf", tmp_path / "report.json"
    path.write_text(json.dumps(study()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "sample.ep"),
        "--report", str(report), "--allocation-scope", "test",
    ])
    assert result.exit_code == 0, result.output
    rows = json.loads(result.stdout)["data"]["displayed_choice_loops"]
    assert rows == json.loads(report.read_text())["displayed_choice_loops"]
    loop, = rows
    assert loop["source_id"] == "QID2" and loop["rows"] == ["1", "10", "11"]
    assert set(loop["label_fields"]) == {"firm"}
