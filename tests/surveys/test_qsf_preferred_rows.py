"""Selection, rank, and subsequent first-choice piping use original matrix IDs."""

import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_matrix_carry import grids
from tests.test_cli_qsf import invoke


def predicate(qid, path, operator, value=None):
    locator = f"q://{qid}/{path}"
    term = dict(Type="Expression", LogicType="Question", QuestionID=qid,
                ChoiceLocator=locator, LeftOperand=locator, Operator=operator)
    if value is not None:
        term["RightOperand"] = value
    return term


def when(first, *others):
    group = {"Type": "If", "0": first}
    for i, term in enumerate(others, 1):
        group[str(i)] = dict(term, Conjuction="And")
    return {"Type": "BooleanExpression", "0": group}


def ranking(optional=False, shuffle=False):
    data = grids(shuffle=shuffle)
    grid, rank, final = [e["Payload"] for e in data["SurveyElements"][:3]]
    grid["Choices"]["7"] = {"Display": "Walk, then ride"}
    grid["ChoiceOrder"].insert(1, 7)
    for key in ("Answers", "AnswerOrder"):
        rank.pop(key)
    rank.update(QuestionType="RO", Selector="VR", SubSelector="TX",
                RecodeValues={"x8": "1", "x7": "2", "x3": "3"})
    rank["DynamicChoices"]["Description"] = "Services used"
    if optional:
        grid["Validation"]["Settings"]["ForceResponse"] = "OFF"
        rank.update(Selector="DND", Randomization={"Type": "All"})
        rank["Validation"]["Settings"]["ForceResponse"] = "OFF"
        return data
    many = predicate("QIDused", "SelectedAnswerCount/7", "GreaterThan", "1")
    one = predicate("QIDused", "SelectedAnswerCount/7", "EqualTo", "1")
    rank["Validation"]["Settings"]["Type"] = "Consecutive"
    rank["DisplayLogic"] = when(many)
    final.update(QuestionType="RO", Selector="VR", SubSelector="TX", ChoiceOrder=[4, 9, 3],
                 Validation={"Settings": {"Type": "Consecutive", "ForceResponse": "ON"}},
                 Choices={
                     "9": {"Display": "${q://QIDused/ChoiceGroup/SelectedChoicesForAnswer/7}",
                           "DisplayLogic": when(one, predicate("QIDused", "SelectableChoice/3/7", "NotSelected"))},
                     "4": {"Display": "${q://QIDrate/ChoiceGroup/ChoiceWithLowestValue}",
                           "DisplayLogic": when(many, predicate("QIDrate", "ChoiceNumericEntryValue/x3", "NotEqualTo", "1"))},
                     "3": {"Display": "Drive"},
                 })
    return data


@pytest.mark.parametrize("shuffle", [False, True])
def test_optional_grid_skips_empty_and_preserves_partial_rank_identity(shuffle):
    report = import_qsf(ranking(optional=True, shuffle=shuffle))
    survey = Survey.from_dict(report.survey.to_dict())
    assert "rate" in survey.questions_to_randomize
    assert report.humanize_schema["questions"]["rate"]["optional"]
    assert report.humanize_schema["questions"]["used"]["optional"]
    rule, = survey.rule_collection.applicable_rules(1, before_rule=True)
    assert rule.evaluate({}) and rule.evaluate({"used.answer": {}})
    for rows in [["Walk, then ride"], ["Lee's train", "Walk, then ride"]]:
        answer = dict.fromkeys(reversed(rows), "Yes")
        assert not rule.evaluate({"used.answer": answer})
        shown = survey["rate"].render({"used": {"answer": answer}})
        assert shown.question_options == rows
        assert shown.num_selections == len(rows)
        mapping = report.rankings["rate"]
        cells = mapping.encode(rows)
        assert cells["x3"] == "" and mapping.decode(cells) == rows
        with pytest.raises(ValueError):
            mapping.decode(dict(cells, x7="3"))


@pytest.mark.parametrize("human", [True, False])
def test_rank_first_choice_again_and_preserve_branch_specific_export_columns(human):
    report = import_qsf(ranking())
    survey = Survey.from_dict(report.survey.to_dict())
    rows = ["Lee's train", "Walk, then ride", 'Bus "B"']
    rule, = survey.rule_collection.applicable_rules(1, before_rule=True)
    for included, slot in [([], None), ([1], "9"), ([2], None), ([1, 2], "4"), ([2, 0], None)]:
        answer = {v: "Yes" if i in included else "No" for i, v in enumerate(rows)}
        assert rule.evaluate({"used.answer": answer}) == (len(included) <= 1)
        inputs = {"used": answer}
        if len(included) > 1:
            ranked = [rows[i] for i in included]
            inputs["rate"] = {v: i for i, v in enumerate(ranked, 1)} if human else ranked
        shown = survey["finish"].render({k: {"answer": v} for k, v in inputs.items()})
        labels = (["Walk, then ride"] if slot else []) + ["Drive"]
        assert shown.question_options == labels
        assert shown.num_selections == len(labels)
        with pytest.raises(ValueError, match="bind"):
            report.rankings["finish"].encode(labels)
        mapping = report.rankings["finish"].bind(inputs)
        cells = mapping.encode(labels)
        assert cells == {k: str(len(labels)) if k == "3" else "1" if k == slot else "" for k in ("4", "9", "3")}
        assert mapping.decode(cells) == labels
        with pytest.raises(ValueError):
            mapping.decode({"4": "1", "9": "2", "3": ""})


@pytest.mark.parametrize("change", ["column", "recode", "bounds", "predicate", "or", "duplicate"])
def test_unsupported_rank_eligibility_remains_unmapped(change):
    data = ranking()
    grid, rank, final = [e["Payload"] for e in data["SurveyElements"][:3]]
    if change == "column":
        rank["DynamicChoices"]["Locator"] += "0"
    if change == "recode":
        rank["RecodeValues"]["x7"] = "1"
    if change == "bounds":
        rank["Validation"]["Settings"].update(Type="ConsecutiveNumberRange", MinConsecutiveChoices=2, MaxConsecutiveChoices=2)
    if change == "predicate":
        final["Choices"]["4"]["DisplayLogic"]["0"]["1"]["RightOperand"] = "2"
    if change == "or":
        final["Choices"]["9"]["DisplayLogic"]["0"]["1"]["Conjuction"] = "Or"
    if change == "duplicate":
        final["Choices"]["3"]["Display"] = "Walk, then ride"
    report = import_qsf(data)
    assert "finish" not in report.rankings
    if change in ("column", "recode", "bounds"):
        assert "rate" not in report.rankings


def test_preference_receipt(tmp_path):
    path = tmp_path / "survey.qsf"
    path.write_text(json.dumps(ranking()))
    result, receipt = invoke(path, tmp_path / "survey.ep")
    assert result.exit_code == 0, result.output
    record, = receipt["data"]["carried_matrix_rows"]
    assert record["rows"] == {"8": "x8", "7": "x7", "3": "x3"}
    assert receipt["data"]["piped_rankings"] == ["finish"]


@pytest.mark.parametrize("ambiguous", [True, False])
def test_archived_matrix_pair_is_separate_and_needs_unique_source(ambiguous):
    data = ranking(optional=True)
    blocks, flow = [e["Payload"] for e in data["SurveyElements"][-2:]]
    flow["Flow"].pop(0)
    blocks[0]["Type"] = "Standard"
    target = blocks[0]["BlockElements"].pop()
    blocks.append({"ID": "BL_detached", "Type": "Standard", "BlockElements": [target]})
    if ambiguous:
        blocks.append(dict(blocks[0], ID="BL_second_source"))
    report = import_qsf(data, include_archived_questions=True)
    assert report.survey.question_names == ["finish"]
    pairs = report.archived_questions.carry_forward_blocks
    if ambiguous:
        assert not pairs
    else:
        assert pairs["QIDrate"].survey.question_names == ["used", "rate"]
