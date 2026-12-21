import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError
from tests.surveys.test_qsf_native_randomization import instrument


def predicate(qid, suffix, operator):
    path = f"q://{qid}/{suffix}"
    return dict(Type="Expression", LogicType="Question", QuestionID=qid,
                ChoiceLocator=path, LeftOperand=path, Operator=operator)


def logic(*tests, op="Or"):
    parts = {str(i): dict(t, Conjuction=op) if i else t for i, t in enumerate(tests)}
    return {"Type": "BooleanExpression", "0": {"Type": "If", **parts}}


def grids():
    data = instrument([["places", "activities", "been", "experience"]])
    form, check, first, follow, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    blocks[0]["BlockElements"].insert(1, {"Type": "Page Break"})
    form.update(Selector="FORM", ChoiceOrder=[9, 4],
                Choices={"4": {"Display": "Second"}, "9": {"Display": "First"}})
    present = [predicate("QIDplaces", f"ChoiceTextEntryValue/{i}", "NotEmpty") for i in (9, 4)]
    cells = [predicate("QIDbeen", f"SelectableChoice/{i}/7", "NotSelected") for i in (2, 6)]
    labels = [{"Display": "${" + test["ChoiceLocator"] + "}", "DisplayLogic": logic(test)}
              for test in present]
    check.update(
        QuestionType="Matrix", Selector="Likert", SubSelector="MultipleAnswer",
        Choices={"1": {"Display": "Read"}, "2": {"Display": "Eat"}},
        AnswerOrder=[3, 5, 1, 8],
        Answers={"5": labels[1], "3": labels[0],
                 "1": {"Display": "Neither", "ExclusiveAnswer": True},
                 "8": {"Display": "No response", "ExclusiveAnswer": True}},
        Validation={"Settings": {"ForceResponse": "ON", "Type": "None"}},
    )
    for q in (first, follow):
        q.update(
            QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
            ChoiceOrder=[2, 6], Choices={"2": labels[0], "6": labels[1]},
            AnswerOrder=[7, 9], Answers={"7": {"Display": "No"}, "9": {"Display": "Yes"}},
            DisplayLogic=logic(*present),
        )
    follow.update(DisplayLogic=logic(*cells), Choices={
        k: dict(label, DisplayLogic=logic(a, b, op="And"))
        for k, label, a, b in zip(("2", "6"), labels, present, cells)
    })
    return data


def test_conditional_columns_keep_empty_and_duplicate_values_distinct():
    from edsl.runner.question_resolution import resolve_question_data

    result = import_qsf(grids())
    survey = Survey.from_dict(json.loads(json.dumps(result.survey.to_dict())))
    q = survey["activities"]
    for first, second, keys in [
        (None, "", []), ("001", None, ["column_3"]),
        ("Lee", "Lee", ["column_3", "column_5"]), ("", "{{ literal }}", ["column_5"]),
    ]:
        answers = {"places_9": first, "places_4": second}
        rendered = q.render({k: {"answer": v} for k, v in answers.items()})
        assert rendered.question_options == keys + ["column_1", "column_8"]
        assert list(rendered.column_labels) == rendered.question_options
        assert rendered.exclusive_options == ["column_1", "column_8"]
        assert [rendered.column_labels[k] for k in keys] == [v for v in (first, second) if v]
        assert rendered.max_selections == len(keys) + 2
        actual = resolve_question_data(q.to_dict(), answers, {})
        assert actual["question_options"] == rendered.question_options
        assert set(actual["column_labels"]) == set(rendered.column_labels)
        valid = {"Read": keys or ["column_1"], "Eat": ["column_8"]}
        assert rendered._validate_answer({"answer": valid})["answer"] == valid
        if not second:
            with pytest.raises(QuestionAnswerValidationError):
                rendered._validate_answer({"answer": {**valid, "Read": ["column_5"]}})


def test_model_sees_only_visible_column_keys_and_matching_bounds():
    from edsl import Model

    survey = Survey(import_qsf(grids()).survey.questions[:3])

    def respond(user_prompt, system_prompt, files_list):
        if user_prompt.startswith("activities"):
            return '{"Read":["column_3"],"Eat":["column_8"]}'
        return "Lee {{literal}}" if "First" in user_prompt else ""

    results = survey.by(Model("test", func=respond)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exception=True,
    )
    prompt = str(results.select("prompt.activities_user_prompt").to_list()[0])
    assert "column_3: Lee {{literal}}" in prompt and "column_5" not in prompt
    assert "between 1 and 3 selections" in prompt
    assert results[0].answer["activities"]["Read"] == ["column_3"]


def test_filtered_matrix_answer_controls_later_rows_after_submission():
    result = import_qsf(grids())
    survey = Survey.from_dict(json.loads(json.dumps(result.survey.to_dict())))
    assert not any(d.feature in ("PipedText", "DisplayLogic") for d in result.diagnostics)
    a, b = map(survey.question_names.index, ("been", "experience"))
    assert not any(start <= a < b <= end for start, end in survey.question_groups.values())
    rule, = [r for r in survey.rule_collection.non_default_rules if r.current_q == b]
    for first, second, prior, expected in [
        ("Lee", "Lee", {"row_2": "Yes", "row_6": "No"}, ["row_2"]),
        ("", "Lee", {"row_2": "Yes", "row_6": "No"}, []),
        ("Lee", "Lee", {"row_6": "Yes"}, ["row_6"]),
        ("Lee", "", None, []),
    ]:
        values = {"places_9": first, "places_4": second, "been": prior}
        rendered = survey["experience"].render({k: {"answer": v} for k, v in values.items()}, return_dict=True)
        assert rendered["question_items"] == expected
        assert rendered["item_labels"] == {k: "Lee" for k in expected}
        assert bool(rule.evaluate({k + ".answer": v for k, v in values.items()})) == (not expected)


@pytest.mark.parametrize("bad", ["different", "reactive", "same page", "no fallback"])
def test_unresolved_columns_stay_in_review(bad):
    data = grids()
    check = data["SurveyElements"][1]["Payload"]
    answer = check["Answers"]["3"]
    if bad == "different":
        answer["Display"] = check["Answers"]["5"]["Display"]
    elif bad == "reactive":
        answer["DisplayLogic"]["inPage"] = True
    elif bad == "same page":
        data["SurveyElements"][-2]["Payload"][0]["BlockElements"].pop(1)
    else:
        for k in ("1", "8"):
            del check["Answers"][k]
        check["AnswerOrder"] = [3, 5]
    result = import_qsf(data)
    assert any(d.feature == "PipedText" and d.source_id == "QIDactivities" for d in result.diagnostics)
