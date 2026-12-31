import json

import pytest
from click.testing import CliRunner

from edsl import FileStore, QuestionCheckboxMatrix, Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionCreationValidationError
from tests.surveys.test_qsf_native_randomization import instrument


def priorities():
    data = instrument([["grid", "form", "summary"]])
    grid, form, summary, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    loc = "q://QIDgrid/SelectedAnswerCount/1"
    count = dict(QuestionID="QIDgrid", LeftOperand=loc, ChoiceLocator=loc, Operator="LessThan",
                 RightOperand="2", Type="Expression", LogicType="Question")
    logic = {"Type": "BooleanExpression", "0": {"Type": "If", "0": count}}
    grid.update(
        QuestionType="Matrix", Selector="Likert", SubSelector="MultipleAnswer",
        Choices={"3": {"Display": "Tea"}, "7": {"Display": "Joe's coffee"}, "2": {"Display": "Juice"}},
        ChoiceOrder=["3", "7", "2"],
        Answers={"1": {"Display": "High", "ExclusiveAnswer": True},
                 "2": {"Display": "Low", "ExclusiveAnswer": True}}, AnswerOrder=["1", "2"],
        Validation={"Settings": {"Type": "CustomValidation", "ForceResponse": "OFF",
                                 "CustomValidation": {"Logic": logic}}},
    )
    ref = "q://QIDgrid/ChoiceGroup/SelectedChoicesForAnswer/1"
    form.update(Selector="FORM", Choices=[], ChoiceOrder=[],
                DynamicChoices=dict(Type="Dynamic", DynamicType="ChoiceGroup", Locator=ref),
                Validation={"Settings": {"ForceResponse": "OFF"}})
    summary.update(QuestionType="DB", Selector="TB", QuestionText="Top choices: $" + "{" + ref + "}")
    for i in (1, 3):
        blocks[0]["BlockElements"].insert(i, {"Type": "Page Break"})
    return data


def test_matrix_form_round_trip_and_revisit():
    report = import_qsf(priorities())
    saved = Survey.from_dict(report.survey.to_dict())
    grid = saved["grid"]
    assert grid.column_limits == {"High": 1}
    assert "Select High in at most 1 row across" in grid.get_instructions().render(grid.data).text
    model = grid.create_response_model()
    model(**grid._simulate_answer())
    with pytest.raises(ValueError, match="at most"):
        model(answer={"Tea": ["High"], "Joe's coffee": [], "Juice": ["High"]})
    with pytest.raises(ValueError, match="alone"):
        model(answer={"Tea": ["High", "Low"], "Joe's coffee": [], "Juice": []})
    fields = report.questions[1]["matrix_entry_form"]["fields"]
    assert list(fields) == ["x3", "x7", "x2"]
    for key, label in zip(fields, grid.question_items, strict=True):
        name = fields[key]
        assert report.humanize_schema["questions"][name]["optional"]
        assert saved[name].question_text.endswith(label)
        rule, = saved.rule_collection.applicable_rules(saved.question_names.index(name), before_rule=True)
        assert rule.evaluate({})
        for row in grid.question_items:
            answer = {s: ["High" if s == row else "Low"] for s in grid.question_items}
            model(answer=answer)
            assert bool(rule.evaluate({"grid": answer})) == (label != row)
            assert saved["summary"].render({"grid": {"answer": answer}}).question_text == "Top choices: " + row


@pytest.mark.parametrize("limit", [True, 1.5, 4, -1, "1"])
def test_invalid_column_limit(limit):
    with pytest.raises(QuestionCreationValidationError, match="column_limits"):
        QuestionCheckboxMatrix(question_name="grid", question_text="Rate", question_items=["A", "B"],
                               question_options=["High", "Low"], column_limits={"High": limit})


def test_reserve_capacity_for_required_rows():
    params = dict(question_name="grid", question_text="Rate", question_items=["A", "B", "C"],
                  question_options=["High", "Low", "Other"], min_selections=2)
    question = QuestionCheckboxMatrix(**params, column_limits={"High": 2, "Low": 2, "Other": 2})
    question.create_response_model()(**question._simulate_answer())
    with pytest.raises(QuestionCreationValidationError, match="minimum"):
        QuestionCheckboxMatrix(**params, column_limits={"High": 1, "Low": 1})


@pytest.mark.parametrize("bad", ["operator", "wrong_question", "same_page", "required", "style"])
def test_unsupported_matrix_form_or_validation(bad):
    data = priorities()
    grid, form, _, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    count = grid["Validation"]["Settings"]["CustomValidation"]["Logic"]["0"]["0"]
    if bad == "operator":
        count["Operator"] = "GreaterThan"
    elif bad == "wrong_question":
        count["QuestionID"] = "QIDelse"
    elif bad == "same_page":
        blocks[0]["BlockElements"].pop(1)
    elif bad == "style":
        form["DynamicChoicesData"] = {"x7": {"Display": "changed"}}
    else:
        form["Validation"]["Settings"]["ForceResponse"] = "ON"
    report = import_qsf(data)
    if bad in ("operator", "wrong_question"):
        assert not report.survey["grid"].column_limits
        assert any(d.feature == "Validation" for d in report.diagnostics)
    else:
        assert not any(row.get("matrix_entry_form") for row in report.questions)
        assert any(d.feature == "DynamicChoices" for d in report.diagnostics)


def test_matrix_summary_picture(tmp_path):
    from PIL import Image

    data = priorities()
    raw = data["SurveyElements"][2]["Payload"]
    url = "https://example.org/chart.png"
    path = tmp_path / "chart.png"
    Image.new("RGB", (30, 10), "red").save(path)
    file = FileStore(str(path))
    raw["QuestionText"] = (
        f'<div>Results</div><img src="{url}" /><table><tr><td>Favorite<br>'
        + raw["QuestionText"].split(": ")[1] + "</td></tr></table>"
    )
    report = import_qsf(data, graphics={url: file})
    field, = report.scenario_list[0].keys()
    assert report.scenario_list[0][field].base64_string == file.base64_string
    params = {"scenario": {field: "chart.png"}, "grid": {"answer": {"Tea": ["High"]}}}
    text = report.survey["summary"].render(params).question_text
    assert "![](chart.png)" in text and "| Favorite |\n| --- |\n| Tea |" in text
    assert any(d.feature == "Media" for d in import_qsf(data).diagnostics)
    raw["QuestionText"] = raw["QuestionText"].replace("<td>", '<td colspan="2">')
    assert any(d.feature == "Media" for d in import_qsf(data, graphics={url: file}).diagnostics)


def test_matrix_form_cli(tmp_path):
    source = tmp_path / "grid.qsf"
    source.write_text(json.dumps(priorities()))
    run = CliRunner().invoke(app, ["surveys", "import-qsf", str(source), "--output", str(tmp_path / "grid.ep")])
    assert run.exit_code == 0, run.output
    info = json.loads(run.output)["data"]
    assert info["matrix_column_limits"] == {"grid": {"High": 1}}
    row, = info["matrix_entry_forms"]
    assert row["column"] == "High" and row["fields"]["x7"] == "form_x7"


def unanswered():
    data = priorities()
    follow = data["SurveyElements"][1]["Payload"]
    follow.update(QuestionType="MC", Selector="MACOL", SubSelector="TX",
                  Validation={"Settings": {"ForceResponse": "OFF", "Type": "None"}},
                  Randomization={"Type": "Advanced", "Advanced": {
                      "FixedOrder": ["{~Randomized~}", "{~Randomized~}", "x2", "x99"],
                      "RandomizeAll": ["x7", "x3"],
                  }})
    follow["DynamicChoices"]["Locator"] = "q://QIDgrid/ChoiceGroup/UnselectedChoices"
    loc = "q://QIDgrid/SelectedChoicesCount"
    count = dict(QuestionID="QIDgrid", LeftOperand=loc, ChoiceLocator=loc, Operator="EqualTo",
                 RightOperand="1", Type="Expression", LogicType="Question")
    follow["DisplayLogic"] = {"Type": "BooleanExpression", "0": {"Type": "If", "0": count}}
    return data


def test_unselected_matrix_rows_before_shuffle():
    report = import_qsf(unanswered())
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.options_to_pin == {"form": ["x2"]}
    assert report.questions[1]["unselected_matrix_rows"]["keys"] == ["x7", "x3", "x2"]
    skip, = survey.rule_collection.applicable_rules(1, before_rule=True)
    assert skip.evaluate({})
    assert skip.evaluate({"grid": {"Tea": [], "Juice": []}})
    assert skip.evaluate({"grid": {"Tea": ["Low"], "Juice": ["High"]}})
    for row, keys in [("Tea", ["x7", "x2"]), ("Juice", ["x7", "x3"])]:
        answer = {s: ["Low"] if s == row else [] for s in survey["grid"].question_items}
        assert not skip.evaluate({"grid": answer})
        question = survey["form"].render({"grid": {"answer": answer}})
        assert question.question_options == keys
        assert question.option_labels["x7"] == "Joe's coffee"
        question.create_response_model()(answer=keys)
        assert report.checkboxes["form"].encode(keys)["selected"] == keys


@pytest.mark.parametrize("bad", ["missing_row", "mixed", "different_count", "same_page"])
def test_reject_unresolved_complement(bad):
    data = unanswered()
    _, follow, _, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    if bad == "same_page":
        blocks[0]["BlockElements"].pop(1)
    elif bad == "different_count":
        follow["DisplayLogic"]["0"]["0"]["QuestionID"] = "QIDunknown"
    else:
        follow["Randomization"]["Advanced"]["FixedOrder"][2] = "x5" if bad == "missing_row" else "2"
    report = import_qsf(data)
    assert not any(r.get("unselected_matrix_rows") for r in report.questions)
    assert any(d.feature == "DynamicChoices" for d in report.diagnostics)


def retired_followup():
    data = unanswered()
    _, target, _, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    layout = target["Randomization"]["Advanced"]
    layout["RandomizeAll"] = ["x7", "x41"]
    layout["FixedOrder"] = ["{~Randomized~}", "{~Randomized~}", "x42"]
    blocks.append({"ID": "BL_bin", "Type": "Trash", "BlockElements": [blocks[0]["BlockElements"].pop(2)]})
    return data


def test_restore_matrix_followup_from_saved_archive(tmp_path):
    from edsl.interop.qsf import restore_matrix_followup
    from tests.test_cli_qsf import invoke

    data = retired_followup()
    path = tmp_path / "survey.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "live.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["matrix_followup_restoration"]["QIDform"] == {
        "source_id": "QIDgrid", "retired": ["41", "42"], "unassigned": ["2", "3"],
        "helper": "restore_matrix_followup",
    }
    archive = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())["archived_questions"]
    template = archive["matrix_followup_templates"]["QIDform"]
    live = import_qsf(data)
    assert "form" not in live.survey.question_names
    for a, b in [("2", "3"), ("3", "2")]:
        pair = restore_matrix_followup(template, row_map={"41": a, "42": b})
        saved = Survey.from_dict(pair.survey.to_dict())
        assert saved.options_to_pin == {"form": ["x" + b]}
        assert pair.questions[-1]["unselected_matrix_rows"]["keys"] == ["x7", "x" + a, "x" + b]
        skip, = saved.rule_collection.applicable_rules(1, before_rule=True)
        assert skip.evaluate({"grid": {}})
        answer = {"Joe's coffee": ["Low"]}
        assert not skip.evaluate({"grid": answer})
        assert saved["form"].render({"grid": {"answer": answer}}).question_options == ["x" + a, "x" + b]
    assert template == dict(source=data["SurveyElements"][0]["Payload"], followup=data["SurveyElements"][1]["Payload"])
    for bad in (None, {"41": "2"}, {"41": "2", "42": "2"}, {"41": "3", "42": "7"},
                {"41": "2", "42": 3}, {"41": "2", "42": "3", "7": "7"}):
        with pytest.raises(ValueError, match="retired row"):
            restore_matrix_followup(template, row_map=bad)


@pytest.mark.parametrize("bad", ["duplicate", "mixed", "unequal", "condition", "placement", "unused"])
def test_no_template_for_ambiguous_matrix_followup(bad):
    data = retired_followup()
    _, target, _, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    layout = target["Randomization"]["Advanced"]
    if bad == "duplicate":
        layout["FixedOrder"][-1] = "x41"
    elif bad == "mixed":
        layout["FixedOrder"][-1] = "42"
    elif bad == "unequal":
        layout["FixedOrder"].append("x43")
    elif bad == "condition":
        target["DisplayLogic"]["0"]["0"]["QuestionID"] = "QIDunknown"
    elif bad == "placement":
        blocks[-1]["BlockElements"][0]["SkipLogic"] = True
    else:
        blocks[-1]["Type"] = "Standard"
    report = import_qsf(data, include_archived_questions=True)
    assert not report.archived_questions.matrix_followup_templates
