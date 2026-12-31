"""A selected checkbox bank becomes a matrix only after submission."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_entered_form_rows import roster


def choices(*, explicit=False, minimum=None, shuffle=True):
    data = roster()
    parent, grid, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    parent.update(
        QuestionType="MC", Selector="MAVR", SubSelector="TX",
        Choices={"1": {"Display": "O'Brien"}, "3": {"Display": 'A "quoted" name'}, "8": {"Display": "Red"}},
        Randomization={"Type": "All"},
        Validation={"Settings": {"Type": "None", "ForceResponse": "OFF"}},
    )
    grid["DynamicChoices"]["Locator"] = "q://QIDnames/ChoiceGroup/SelectedChoices"
    grid["Validation"] = {"Settings": {"Type": "None", "ForceResponse": "OFF"}}
    if not explicit:
        blocks[0]["BlockElements"].pop(1)
    if shuffle:
        grid["Randomization"] = {"Type": "All"}
    if minimum:
        locator = "q://QIDnames/SelectedChoicesCount"
        grid["DisplayLogic"] = {
            "Type": "BooleanExpression", "inPage": False,
            "0": {"Type": "If", "0": {
                "Type": "Expression", "LogicType": "Question", "QuestionID": "QIDnames",
                "ChoiceLocator": locator, "LeftOperand": locator,
                "Operator": "GreaterThanOrEqual", "RightOperand": str(minimum),
            }},
        }
    return data


@pytest.mark.parametrize("explicit", [True, False])
@pytest.mark.parametrize("minimum", [None, 1, 2])
@pytest.mark.parametrize("shuffle", [True, False])
def test_selection_after_edits(explicit, minimum, shuffle):
    data = choices(explicit=explicit, minimum=minimum, shuffle=shuffle)
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not any(d.feature in ("Matrix", "DisplayLogic", "DynamicChoices", "Randomization")
                   for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, report.humanize_schema)
    name, target = survey.question_names
    assert not any(a <= 0 and b >= 1 for a, b in survey.question_groups.values())
    assert report.humanize_schema["questions"][name]["optional"]
    assert report.questions[-1]["selected_checkbox_rows"] == {
        "source_id": "QIDnames", "question": name,
        "rows": {"3": "row_3", "1": "row_1", "8": "row_8"},
    }
    item = survey[target]
    assert item.allow_partial and item.randomize_items == shuffle
    skip, = survey.rule_collection.applicable_rules(1, before_rule=True)
    options = survey[name].question_options
    for positions in ([], [1], [2, 0], [0, 1, 2], [2], []):
        answer = [options[i] for i in positions]
        assert bool(skip.evaluate({name: answer})) == (len(answer) < (minimum or 1))
        if answer:
            rendered = item.render({name: {"answer": answer}})
            expected = {["row_3", "row_1", "row_8"][i]: options[i] for i in sorted(positions)}
            assert rendered.question_items == list(expected)
            assert rendered.item_labels == expected


@pytest.mark.parametrize("issue", ["mixed", "wrong", "unknown", "duplicate", "entry", "order", "later", "reactive"])
def test_unproven_keys_stay_in_review(issue):
    data = choices()
    source, target, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    if issue == "mixed":
        target["Choices"] = {"3": {"Display": "fixed"}}
    elif issue == "wrong":
        target["DynamicChoices"]["Locator"] = "q://QIDnames/ChoiceGroup/SelectedChoicesForAnswer/2"
    elif issue == "unknown":
        target["DynamicChoices"]["Locator"] = "q://missing/ChoiceGroup/SelectedChoices"
    elif issue == "duplicate":
        source["Choices"]["3"] = dict(source["Choices"]["1"])
    elif issue == "entry":
        source["Choices"]["1"]["TextEntry"] = "true"
    elif issue == "order":
        source["ChoiceOrder"].pop()
    elif issue == "later":
        blocks[0]["BlockElements"].reverse()
    else:
        target["InPageDisplayLogic"] = True
    report = import_qsf(data)
    assert not any(r.get("selected_checkbox_rows") for r in report.questions)
    assert any(d.feature == "DynamicChoices" for d in report.diagnostics)


def test_archived_follow_up_has_its_own_source():
    data = choices()
    blocks = data["SurveyElements"][-2]["Payload"]
    deleted = blocks[0]["BlockElements"].pop()
    blocks.append({"ID": "BL_old", "Type": "Trash", "BlockElements": [deleted]})
    report = import_qsf(data, include_archived_questions=True)
    assert len(report.survey) == 1
    pair = report.archived_questions.carry_forward_blocks["QIDrate"]
    assert pair.questions[-1]["selected_checkbox_rows"]["source_id"] == "QIDnames"


@pytest.mark.parametrize("data_factory", [roster, choices])
def test_repeated_visits_have_distinct_sources(data_factory):
    data = data_factory()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.append(dict(flow[0], FlowID="FL_repeat"))
    report = import_qsf(data)
    saved = Survey.from_dict(report.survey.to_dict())
    first, target, next_source, next_target = report.questions
    assert set(first["edsl_names"]).isdisjoint(next_source["edsl_names"])
    for source, grid in ((first, target), (next_source, next_target)):
        item = saved[grid["edsl_names"][0]]
        if data_factory is roster:
            fields = grid["entered_form_rows"]["fields"]
            assert list(fields.values()) == source["edsl_names"]
            answers = {fields["3"]: {"answer": "Ada"}}
        else:
            field = grid["selected_checkbox_rows"]["question"]
            assert field == source["edsl_names"][0]
            answers = {field: {"answer": [saved[field].question_options[0]]}}
        assert item.render(answers).question_items == ["row_3"]


def test_cli_records_source_and_visit(tmp_path):
    src = tmp_path / "example.qsf"
    src.write_text(json.dumps(choices()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(src), "--output", str(tmp_path / "example.ep"),
    ])
    assert result.exit_code == 0, result.output
    binding, = json.loads(result.output)["data"]["selected_checkbox_rows"]
    assert binding["flow_id"] == "FL_0" and binding["qid"] == "QIDrate"
    assert binding["rows"]["8"] == "row_8"


def test_opaque_enclosing_branch_keeps_only_submitted_local_fields():
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = roster()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(0, branch("QIDmissing", 1, [dict(flow[0], FlowID="FL_branch")], "FL_unknown"))
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    first, target, other, repeated = report.questions
    for source, grid in ((first, target), (other, repeated)):
        assert list(grid["entered_form_rows"]["fields"].values()) == source["edsl_names"]
    # Even under the same branch guard, a name on the current page cannot
    # supply a row before submission.
    data["SurveyElements"][-2]["Payload"][0]["BlockElements"].pop(1)
    draft = import_qsf(data)
    assert not any(r.get("entered_form_rows") for r in draft.questions)


def statement_grid():
    data = choices(explicit=True, shuffle=False)
    source = data["SurveyElements"][0]["Payload"]
    source.update(QuestionType="Matrix", Selector="Likert", SubSelector="MultipleAnswer",
                  Answers={"7": {"Display": "Pick"}}, AnswerOrder=["7"])
    source["Choices"]["8"]["TextEntry"] = "true"
    return data


@pytest.mark.parametrize("archive", [False, True])
def test_only_checked_statements_are_rated(archive):
    data = statement_grid()
    if archive:
        blocks = data["SurveyElements"][-2]["Payload"]
        deleted = blocks[0]["BlockElements"].pop()
        blocks.append({"ID": "BL_old", "Type": "Trash", "BlockElements": [deleted]})
    report = import_qsf(data, include_archived_questions=archive)
    if archive:
        assert all(r["qid"] != "QIDrate" for r in report.questions)
        report = report.archived_questions.carry_forward_blocks["QIDrate"]
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, report.humanize_schema)
    source, target = report.questions
    name, = source["edsl_names"]
    field = source["row_text_questions"]["8"]
    follow, = target["edsl_names"]
    assert target["selected_checkbox_rows"] == {
        "source_id": "QIDnames", "question": name, "answer_id": "7",
        "rows": {"3": "row_3", "1": "row_1", "8": "row_8"},
    }
    skip, = survey.rule_collection.applicable_rules(survey.question_names.index(follow), before_rule=True)
    assert skip.evaluate({})
    for answer, expected in [
        ({}, {}), ({"Red": []}, {}), ({"Red": ["Pick"]}, {"row_8": "Red"}),
        ({"O'Brien": ["Pick"], 'A "quoted" name': ["Pick"], "Red": []},
         {"row_3": 'A "quoted" name', "row_1": "O'Brien"}),
        ({"Red": ["Else"]}, {}),
    ]:
        assert skip.evaluate({name: answer, field: "note"}) == (not expected)
        if expected:
            item = survey[follow].render({name: {"answer": answer}, field: {"answer": "note"}})
            assert item.question_items == list(expected)
            assert item.item_labels == expected


@pytest.mark.parametrize("problem", ["columns", "duplicate", "missing", "mixed"])
def test_ambiguous_statements_require_review(problem):
    data = statement_grid()
    source, target = [e["Payload"] for e in data["SurveyElements"][:2]]
    if problem == "columns":
        source["Answers"]["2"] = {"Display": "Second"}
        source["AnswerOrder"].append("2")
    elif problem == "duplicate":
        source["Choices"]["3"] = dict(source["Choices"]["1"])
    elif problem == "missing":
        source["ChoiceOrder"].pop()
    else:
        target["Choices"] = {"1": {"Display": "Fixed"}}
    report = import_qsf(data)
    assert not any(r.get("selected_checkbox_rows") for r in report.questions)
    assert any(d.feature == "DynamicChoices" for d in report.diagnostics)
