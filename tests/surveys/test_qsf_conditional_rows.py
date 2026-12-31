"""Earlier submitted form entries determine row membership, never answer identity."""

import pytest

from edsl import Model, QuestionMatrix, Survey
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionCreationValidationError
from tests.surveys.test_qsf_native_randomization import instrument


def entry(field):
    locator = "q://QIDnames/ChoiceTextEntryValue/" + field
    return {
        "Type": "Expression", "LogicType": "Question", "Operator": "NotEmpty",
        "QuestionID": "QIDnames", "ChoiceLocator": locator, "LeftOperand": locator,
    }


def row(field):
    return {
        "Display": "${q://QIDnames/ChoiceTextEntryValue/" + field + "}",
        "DisplayLogic": {"Type": "BooleanExpression", "0": {"Type": "If", "0": entry(field)}},
    }


def form():
    doc = instrument([["names"], ["rate"]])
    names, rate, *_ = doc["SurveyElements"]
    names["Payload"].update(
        Selector="FORM", ChoiceOrder=["3", "1"],
        Choices={"1": {"Display": "Second"}, "3": {"Display": "First"}},
    )
    rate["Payload"].update(
        QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
        Choices={"8": row("3"), "2": row("1")}, ChoiceOrder=["8", "2"],
        Answers={"1": {"Display": "Low"}, "2": {"Display": "High"}},
        Randomization={"Type": "All", "Advanced": None, "TotalRandSubset": ""},
    )
    return doc


def test_submitted_rows_keep_stable_keys_after_reopen(tmp_path):
    report = import_qsf(form())
    assert not any(d.feature in ("PipedText", "Randomization") for d in report.diagnostics)
    path = tmp_path / "names.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    first, second, target = survey.question_names
    matrix = survey[target]
    assert matrix.randomize_items
    skip, = (r for r in survey.rule_collection if r.current_q == 2 and r.before_rule)
    assert skip.evaluate({}) and skip.evaluate({first: "", second: None})
    for value in ["Ada", "{{ literal }}", "0", "O'Brien"]:
        assert not skip.evaluate({first: value})
        one = matrix.render({first: {"answer": value}})
        assert one.question_items == ["row_8"]
        assert one.item_labels == {"row_8": value}
        both = matrix.render({k: {"answer": value} for k in (first, second)})
        assert both.item_labels == {"row_8": value, "row_2": value}


def test_and_condition_and_always_visible_row():
    doc = form()
    choices = doc["SurveyElements"][1]["Payload"]["Choices"]
    choices["8"]["DisplayLogic"]["0"]["1"] = {**entry("1"), "Conjuction": "And"}
    choices["2"] = {"Display": "Reference"}
    survey = import_qsf(doc).survey
    first, second, target = survey.question_names
    matrix = survey[target]
    assert matrix.render({first: {"answer": "Lee"}}).item_labels == {"row_2": "Reference"}
    assert matrix.render({k: {"answer": "Lee"} for k in (first, second)}).question_items == [
        "row_8", "row_2",
    ]
    assert not any(r.current_q == 2 and r.before_rule for r in survey.rule_collection)


@pytest.mark.parametrize("case", ["live", "missing", "other", "logic", "subset"])
def test_uncertain_row_sources_remain_under_review(case):
    doc = form()
    rate = doc["SurveyElements"][1]["Payload"]
    logic = rate["Choices"]["8"]["DisplayLogic"]
    if case == "live":
        logic["inPage"] = True
    elif case == "missing":
        logic["0"]["0"] = entry("90")
    elif case == "other":
        logic["0"]["0"]["QuestionID"] = "QIDother"
    elif case == "logic":
        logic["0"]["0"]["Operator"] = "Empty"
    elif case == "subset":
        rate["Randomization"]["TotalRandSubset"] = "1"
    features = {d.feature for d in import_qsf(doc).diagnostics}
    assert {"PipedText", "DisplayLogic"} <= features


def test_unknown_dynamic_label_is_rejected():
    matrix = QuestionMatrix("grid", "Rate.", "{{ scenario.rows }}", ["Low", "High"],
                            item_labels={"a": "Ada"})
    with pytest.raises(QuestionCreationValidationError, match="item_labels"):
        matrix.render({"rows": ["other"]})


def test_local_model_rates_only_submitted_items():
    survey = import_qsf(form()).survey
    first, second, target = survey.question_names
    result = survey.by(Model("test", canned_response={
        first: "Ada", second: "", target: '{"0":1}',
    })).run(
        disable_remote_inference=True, disable_remote_cache=True, progress_bar=False,
        cache=False, stop_on_exceptions=True,
    )[0]
    assert result.answer[target] == {"row_8": "High"}
    prompt = result["prompt"][target + "_user_prompt"].text
    assert "0: Ada" in prompt and "1: " not in prompt.split("Columns:")[0]
