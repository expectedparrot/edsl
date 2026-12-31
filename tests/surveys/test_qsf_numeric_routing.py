"""Submitted numerical rows retain their source identity when used in rules."""

from copy import deepcopy

import pytest

from edsl import Model, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_numeric_rows import numbers


def source(*, kind="Slider", op="EqualTo", value="0", display=False):
    data = numbers(randomized=True)
    elements = data["SurveyElements"]
    if kind == "Slider":
        elements[0]["Payload"] = {
            "QuestionID": "QIDtrips", "DataExportTag": "trips", "QuestionType": "Slider",
            "Selector": "HSLIDER", "QuestionText": "Rate these options",
            "Choices": {"2": {"Display": "Train"}, "7": {"Display": "Bus"}},
            "ChoiceOrder": [7, 2], "Randomization": {"Type": "All"},
            "Configuration": {"CSSliderMin": 0, "CSSliderMax": 100, "NumDecimals": "1"},
        }
    locator = "q://QIDtrips/ChoiceNumericEntryValue/2"
    test = {
        "Type": "Expression", "LogicType": "Question", "QuestionID": "QIDtrips",
        "ChoiceLocator": locator, "LeftOperand": locator, "QuestionIDFromLocator": "QIDtrips",
        "QuestionIsInLoop": "no", "Operator": op,
    }
    if value is not None:
        test["RightOperand"] = value
    logic = {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}}
    flow = elements[-1]["Payload"]["Flow"]
    if display:
        elements[1]["Payload"]["DisplayLogic"] = logic
    else:
        flow[-1] = {"Type": "Branch", "FlowID": "FL_test", "BranchLogic": logic, "Flow": [flow[-1]]}
    return data, test


@pytest.mark.parametrize("kind", ["CS", "Slider"])
@pytest.mark.parametrize("display", [True, False])
@pytest.mark.parametrize("op,value,expected", [
    ("Empty", None, [True, False, False, False]),
    ("NotEmpty", None, [False, True, True, True]),
    ("EqualTo", "0", [False, True, False, False]),
    ("NotEqualTo", "0", [True, False, True, True]),
    ("LessThan", "4.5", [False, True, False, False]),
    ("LessThanOrEqual", "4.5", [False, True, True, False]),
    ("GreaterThan", "4.5", [False, False, False, True]),
    ("GreaterThanOrEqual", "4.5", [False, False, True, True]),
])
def test_row_comparison_survives_reordering(kind, display, op, value, expected):
    data, _ = source(kind=kind, display=display, op=op, value=value)
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original and not report.diagnostics
    survey = Survey.from_dict(report.as_survey(strict=True).to_dict())
    assert survey.question_names == ["trips_7", "trips_2", "other"]
    rule, = survey.rule_collection.applicable_rules(2, before_rule=True)
    for answer, shown in zip([None, 0, 4.5, 5], expected):
        assert bool(rule.evaluate({"trips_2.answer": answer, "trips_7.answer": 4.5})) != shown


def test_ordinary_same_page_display_submits_both_rows_before_testing():
    data, _ = source(display=True)
    blocks, flow = data["SurveyElements"][-2:]
    first, last = blocks["Payload"]
    first["BlockElements"].extend(last["BlockElements"])
    blocks["Payload"].pop()
    flow["Payload"]["Flow"].pop()
    survey = import_qsf(data).as_survey(strict=True)
    assert survey.next_group(answers={})["question_names"] == ["trips_7", "trips_2"]
    first = survey.next_group()
    next_page = survey.next_group(first["group_name"], {"trips_7": 3, "trips_2": 0})
    assert next_page["question_names"] == ["other"]


@pytest.mark.parametrize("case", ["missing", "locator", "malformed", "dynamic", "unknown", "na", "future"])
def test_ambiguous_row_predicates_remain_under_review(case):
    data, test = source()
    row = data["SurveyElements"][0]["Payload"]
    if case == "missing":
        test["LeftOperand"] = test["ChoiceLocator"] = "q://QIDtrips/ChoiceNumericEntryValue/1"
    elif case == "locator":
        test["QuestionIDFromLocator"] = "QIDother"
    elif case == "malformed":
        test["LeftOperand"] = test["ChoiceLocator"] = "q://QIDtrips/ChoiceNumericEntryValue/7/2"
    elif case == "dynamic":
        test["RightOperand"] = "${e://Field/threshold}"
    elif case == "unknown":
        test["Reverse"] = True
    elif case == "na":
        row["Configuration"]["NotApplicable"] = True
    else:
        data["SurveyElements"][-1]["Payload"]["Flow"].reverse()
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


def counter_survey():
    data, _ = source()
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    intro, branch = flow
    closing, = branch["Flow"]

    def fields(name, **values):
        return {"Type": "EmbeddedData", "FlowID": name, "EmbeddedData": [
            {"Type": "Custom", "Field": k, "Value": v} for k, v in values.items()
        ]}

    branch["Flow"] = [fields("FL_step", count="$e{ e://Field/count + 1 }")]
    second = deepcopy(branch)
    second["FlowID"] = "FL_next"
    second["Flow"][0]["FlowID"] = "FL_again"
    t = second["BranchLogic"]["0"]["0"]
    t["ChoiceLocator"] = t["LeftOperand"] = "q://QIDtrips/ChoiceNumericEntryValue/7"
    flow[:] = [
        fields("FL_start", count="0", base="3", total="0", token="${rand://int/10:30}"),
        intro, {"Type": "Group", "FlowID": "FL_group", "Flow": [branch, second]},
        fields("FL_sum", total="$e{ e://Field/count + e://Field/base }"), closing,
    ]
    elements[1]["Payload"]["QuestionText"] = "Total ${e://Field/total}"
    return data


@pytest.mark.parametrize("answer,expected", [(0, 5), (1, 3)])
def test_conditional_increments_feed_the_latest_total(tmp_path, answer, expected):
    report = import_qsf(counter_survey())
    assert not report.diagnostics
    path = str(tmp_path / "count.ep")
    report.as_survey(strict=True).git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    result = survey.by(Model("test", canned_response=answer)).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0]
    total, = [p["fields"]["total"] for p in report.assignments if p.get("kind") == "score_field_write"]
    assert result.answer[total] == expected
    assert total + ".answer" in survey["other"].question_text
    step, = [a for a in report.assignments if a["kind"] == "numeric_row_count"]
    assert [c["row"] for c in step["checks"]] == ["2", "7"]
    assert result.answer[step["fields"]["count"]] == str(expected - 3)


def test_fallback_keeps_increment_steps_when_the_delta_varies():
    data = counter_survey()
    group = data["SurveyElements"][-1]["Payload"]["Flow"][2]
    group["Flow"][1]["Flow"][0]["EmbeddedData"][0]["Value"] = "$e{ e://Field/count + 2 }"
    report = import_qsf(data)
    assert not report.diagnostics
    first, second = [a for a in report.assignments if a["kind"] == "conditional_calculated_write"]
    assert second["field_inputs"]["count"] == first["fields"]["count"]
    ctx = {
        second["condition_question"]: {"answer": "taken"},
        first["fields"]["count"]: {"answer": "1"},
    }
    assert report.survey[second["fields"]["count"]].answer_question_directly(ctx)["answer"] == "3"


def test_unresolved_increment_cannot_publish_the_initial_total():
    data = counter_survey()
    data["SurveyElements"][-1]["Payload"]["Flow"][2]["Flow"][0]["BranchLogic"]["0"]["0"]["Operator"] = "unknown"
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert not any(a.get("kind") == "score_field_write" for a in report.assignments)
    assert "${e://Field/total}" in report.survey["other"].question_text


def test_hidden_source_cannot_count_as_an_empty_response():
    data, _ = source(op="Empty", value=None)
    elements = data["SurveyElements"]
    intro = deepcopy(elements[1])
    intro["PrimaryAttribute"] = intro["Payload"]["QuestionID"] = "QIDstart"
    intro["Payload"]["DataExportTag"] = "start"
    elements.insert(0, intro)
    elements[-2]["Payload"].insert(0, {
        "ID": "BL_start", "Description": "Intro",
        "BlockElements": [{"Type": "Question", "QuestionID": "QIDstart"}],
    })
    elements[-1]["Payload"]["Flow"].insert(0, {"Type": "Block", "ID": "BL_start", "FlowID": "FL_start"})
    loc = "q://QIDstart/ChoiceTextEntryValue"
    elements[1]["Payload"]["DisplayLogic"] = {"Type": "BooleanExpression", "0": {
        "Type": "If", "0": {"Type": "Expression", "LogicType": "Question", "QuestionID": "QIDstart",
                           "ChoiceLocator": loc, "LeftOperand": loc, "Operator": "EqualTo", "RightOperand": "yes"},
    }}
    survey = import_qsf(data).as_survey(strict=True)
    rule, = survey.rule_collection.applicable_rules(survey.question_names.index("other"), before_rule=True)
    assert rule.evaluate({"start.answer": "no"})
    assert not rule.evaluate({"start.answer": "yes", "trips_2.answer": None})
    assert rule.evaluate({"start.answer": "yes", "trips_2.answer": 0})


def test_cli_returns_count_inputs_and_construction_guide(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    qsf = tmp_path / "count.qsf"
    qsf.write_text(json.dumps(counter_survey()))
    reply = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(qsf), "--strict", "--output", str(tmp_path / "count.ep"),
    ])
    assert reply.exit_code == 0, reply.output
    receipt = json.loads(reply.output)["data"]
    count, = receipt["numeric_row_counts"]
    assert [c["question"] for c in count["checks"]] == ["trips_2", "trips_7"]
    assert receipt["numeric_row_count_guide"] == receipt["randomization_guides"][0]
    assert receipt["numeric_row_count_guide"].endswith("/numeric-row-counts.md")


def payout_survey():
    data, test = source(value="5", op="LessThanOrEqual")
    elements = data["SurveyElements"]
    slider = elements[0]["Payload"]
    slider.pop("Randomization")
    slider["Configuration"]["NumDecimals"] = "0"
    slider["Validation"] = {"Settings": {"ForceResponse": "ON", "Type": "None"}}
    slider["QuestionID"] = elements[0]["PrimaryAttribute"] = test["QuestionID"] = "QID1"
    test["QuestionIDFromLocator"] = "QID1"
    test["LeftOperand"] = test["ChoiceLocator"] = "q://QID1/ChoiceNumericEntryValue/2"
    elements[-2]["Payload"][0]["BlockElements"][0]["QuestionID"] = "QID1"
    elements[1]["Payload"]["QuestionText"] = "Bonus ${e://Field/bonus}"
    flow = elements[-1]["Payload"]["Flow"]
    first, branch = flow
    last, = branch["Flow"]

    def fields(name, **values):
        return {"Type": "EmbeddedData", "FlowID": name, "EmbeddedData": [
            {"Type": "Custom", "Field": k, "Value": v} for k, v in values.items()
        ]}

    branch["Flow"] = [fields("award", bonus="$e{50 - 25 + ${q://QID1/ChoiceNumericEntryValue/2}}")]
    flow[:] = [first, fields("start", bonus="50", play="0"), branch, last]
    return data


def test_conditional_payment_reads_the_selected_row_and_preserves_the_default():
    result = import_qsf(payout_survey())
    start, step = result.assignments
    assert step["kind"] == "conditional_calculated_write"
    assert step["answer_inputs"] == {"q://QID1/ChoiceNumericEntryValue/2": "trips_2"}
    assert [(d.source_id, d.feature) for d in result.diagnostics] == [("QID1", "Validation")]
    survey = Survey.from_dict(result.survey.to_dict())
    compute = survey[step["fields"]["bonus"]]
    for value in (0, 1, 5, 6, 100):
        ctx = {start["fields"]["bonus"]: {"answer": "50"},
               "trips_2": {"answer": value}, "trips_7": {"answer": 80}}
        marker = step["condition_question"]
        rule, = survey.rule_collection.applicable_rules(survey.question_names.index(marker), before_rule=True)
        if not rule.evaluate({"trips_2.answer": value}):
            ctx[marker] = {"answer": "taken"}
        actual = compute.answer_question_directly(ctx)["answer"]
        assert actual == str(25 + value if value <= 5 else 50)


@pytest.mark.parametrize("problem", ["missing", "fractional", "optional", "too_wide", "future"])
def test_unsupported_payout_does_not_report_a_constant_bonus(problem):
    data = payout_survey()
    elements = data["SurveyElements"]
    slider = elements[0]["Payload"]
    flow = elements[-1]["Payload"]["Flow"]
    if problem == "missing":
        flow[2]["Flow"][0]["EmbeddedData"][0]["Value"] = "$e{50 - ${q://QID1/ChoiceNumericEntryValue/3}}"
    elif problem == "fractional":
        slider["Configuration"]["NumDecimals"] = "1"
    elif problem == "optional":
        slider.pop("Validation")
    elif problem == "too_wide":
        slider["Configuration"]["CSSliderMax"] = 500
    else:
        flow.insert(2, flow.pop(0))
    report = import_qsf(data)
    assert "${e://Field/bonus}" in report.survey["other"].question_text
    assert not any(a.get("kind") == "conditional_calculated_write" for a in report.assignments)


def test_cli_identifies_payout_operand_and_guide(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    path = tmp_path / "payout.qsf"
    path.write_text(json.dumps(payout_survey()))
    runner = CliRunner()
    result = runner.invoke(app, ["surveys", "import-qsf", str(path), "--output", str(tmp_path / "offer.ep")])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    update, = data["conditional_slider_updates"]
    assert update["answer_inputs"] == {"q://QID1/ChoiceNumericEntryValue/2": "trips_2"}
    guide = runner.invoke(app, data["conditional_slider_guide"].split()[1:])
    assert guide.exit_code == 0 and "conditional_slider_updates" in guide.output


def required_boxes():
    data, test = source(kind="CS")
    question = data["SurveyElements"][0]["Payload"]
    required = dict(test, Operator="NotEmpty")
    del required["RightOperand"]
    group = {"Type": "If", "0": required}
    question["Validation"]["Settings"] = {
        "Type": "CustomValidation", "EnforceRange": "ON",
        "CustomValidation": {
            "Logic": {"Type": "BooleanExpression", "0": group},
            "Message": {"subMessageID": "VE_FORCE_RESPONSE"},
        },
    }
    return data, group


@pytest.mark.parametrize("both", [True, False])
def test_required_numeric_boxes_keep_source_ids_and_zero_after_shuffle(both):
    data, group = required_boxes()
    if both:
        locator = "q://QIDtrips/ChoiceNumericEntryValue/7"
        group["1"] = dict(group["0"], Conjuction="And", LeftOperand=locator, ChoiceLocator=locator)
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original and not report.diagnostics
    survey = Survey.from_dict(report.as_survey(strict=True).to_dict())
    settings = report.humanize_schema["questions"]
    assert settings["trips_7"]["optional"] is (not both)
    assert settings["trips_2"]["optional"] is False
    assert survey["trips_2"].max_value == 90
    assert report.questions[0]["numeric_rows"] == {"2": "trips_2", "7": "trips_7"}
    rule, = survey.rule_collection.applicable_rules(2, before_rule=True)
    for value, skip in [(0, False), (None, True), (1, True)]:
        assert bool(rule.evaluate({"trips_2.answer": value, "trips_7.answer": 0})) == skip


@pytest.mark.parametrize("problem", ["or", "stale", "foreign", "operator", "message"])
def test_decline_unsupported_numeric_box_requirements(problem):
    data, group = required_boxes()
    if problem == "or":
        locator = "q://QIDtrips/ChoiceNumericEntryValue/7"
        group["1"] = dict(group["0"], Conjuction="Or", LeftOperand=locator, ChoiceLocator=locator)
    elif problem == "stale":
        group["0"]["LeftOperand"] = "q://QIDtrips/ChoiceNumericEntryValue/7"
    elif problem == "foreign":
        group["0"]["QuestionID"] = "QIDother"
    elif problem == "operator":
        group["0"]["Operator"] = "Empty"
    else:
        settings = data["SurveyElements"][0]["Payload"]["Validation"]["Settings"]
        settings["CustomValidation"]["Message"]["messageID"] = "custom"
    report = import_qsf(data)
    assert not report.numeric_row_settings
    assert any(d.feature == "CS" for d in report.diagnostics)


def test_cli_identifies_required_rows_by_choice_id(tmp_path):
    import json
    from tests.test_cli_qsf import invoke

    path = tmp_path / "required.qsf"
    path.write_text(json.dumps(required_boxes()[0]))
    result, receipt = invoke(path, tmp_path / "required.ep", "--strict")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["numeric_rows"][0]["required_choice_ids"] == ["2"]


def minimum_boxes(minimum="0.1"):
    data, group = required_boxes()
    group["0"].update(Operator="GreaterThanOrEqual", RightOperand=minimum)
    locator = "q://QIDtrips/ChoiceNumericEntryValue/7"
    group["1"] = dict(group["0"], Conjuction="Or", LeftOperand=locator, ChoiceLocator=locator)
    return data, group


@pytest.mark.parametrize("minimum", ["0", "0.1"])
def test_shared_box_minimum_survives_shuffle_and_cli(tmp_path, minimum):
    import json
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from tests.test_cli_qsf import invoke

    data, _ = minimum_boxes(minimum)
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original and not report.diagnostics
    saved = Survey.from_dict(report.as_survey(strict=True).to_dict())
    validate_humanize_schema(saved, report.humanize_schema)
    for name in ["trips_2", "trips_7"]:
        cfg = report.humanize_schema["questions"][name]
        assert cfg["optional"]
        assert cfg["format"]["at_least_one_min"] == float(minimum)
        assert saved[name].min_value == 0 and saved[name].max_value == 90
    path = tmp_path / "minimum.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "minimum.ep", "--strict")
    assert result.exit_code == 0, result.output
    row, = receipt["data"]["numeric_rows"]
    assert row["at_least_one_min"] == float(minimum)
    assert row["required_choice_ids"] == []


@pytest.mark.parametrize("case", ["different", "subset", "foreign", "nan", "rounding", "and", "mixed", "impossible"])
def test_decline_inexact_group_limits(case):
    data, group = minimum_boxes()
    if case == "different":
        group["1"]["RightOperand"] = "0.2"
    elif case == "subset":
        del group["1"]
    elif case == "foreign":
        group["0"]["QuestionID"] = "QIDother"
    elif case == "nan":
        group["1"]["RightOperand"] = "NaN"
    elif case == "rounding":
        group["1"]["RightOperand"] = group["0"]["RightOperand"] = "0.10000000000000001"
    elif case == "and":
        group["1"]["Conjuction"] = "And"
    elif case == "mixed":
        group["2"] = dict(group["1"], Conjuction="And")
    else:
        group["1"]["RightOperand"] = group["0"]["RightOperand"] = "91"
    result = import_qsf(data)
    assert not result.numeric_row_settings
    assert any(d.source_id == "QIDtrips" for d in result.diagnostics)


def test_group_minimum_must_match_on_every_row():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from edsl.coop.exceptions import HumanizeSchemaValidationError

    report = import_qsf(minimum_boxes()[0])
    schema = deepcopy(report.humanize_schema)
    del schema["questions"]["trips_2"]["format"]["at_least_one_min"]
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(report.survey, schema)


def test_cli_keeps_archived_group_minimum_off_live_questions(tmp_path):
    import json
    from tests.test_cli_qsf import invoke

    data, _ = minimum_boxes()
    data["SurveyElements"][-1]["Payload"] = numbers()["SurveyElements"][-1]["Payload"]
    data["SurveyElements"][-1]["Payload"]["Flow"].pop(0)
    path = tmp_path / "archived.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "archived.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    assert "numeric_rows" not in receipt["data"]
    row, = receipt["data"]["archived_numeric_rows"]
    assert row["qid"] == "QIDtrips" and row["at_least_one_min"] == 0.1
    assert row["required_choice_ids"] == []
