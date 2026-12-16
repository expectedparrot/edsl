from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_matrix_statement_order import cell_branch_source


def score_source():
    data = cell_branch_source()
    elements = data["SurveyElements"]
    raw = elements[0]["Payload"]
    raw["GradingData"] = [
        {"ChoiceID": row, "AnswerID": option, "Grades": {"SC_a": a, "SC_b": b}}
        for row, option, a, b in [(8, "3", -2, 2), ("2", 5, "3", 1)]
    ]
    flow = elements[-1]["Payload"]["Flow"]
    for step, op in zip(flow[1:3], ["GreaterThanOrEqual", "LessThan"]):
        step["BranchLogic"]["0"]["0"] = dict(
            Type="Expression",
            LogicType="EmbeddedField",
            LeftOperand="score",
            Operator=op,
            RightOperand="1",
        )
    flow.insert(
        1,
        dict(
            Type="EmbeddedData",
            FlowID="FL_score",
            EmbeddedData=[
                dict(Type="Custom", Field="score", Value="${gr://SC_a/Score}"),
                dict(Type="Custom", Field="other", Value="${gr://SC_b/Score}"),
            ],
        ),
    )
    return data


def test_scores_follow_source_ids_and_saved_labels(tmp_path):
    data = score_source()
    original = deepcopy(data)
    report = import_qsf(data)
    assert original == data
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    (assignment,) = report.assignments
    assert assignment["kind"] == "score_field_write"
    path = str(tmp_path / "scores.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    score, other = [survey[assignment["fields"][key]] for key in ("score", "other")]
    assert survey["rating"].randomize_items
    (skip,) = survey.rule_collection.applicable_rules(
        survey.question_names.index("yes"), before_rule=True
    )
    for answers, expected, secondary in [
        ({"A": "High", "Bob's {item}": "Low"}, 1, 3),
        ({"Bob's {item}": "Low"}, -2, 2),
        ({"A": "Low"}, 0, 0),
        ({"A": "High"}, 3, 1),
        (None, 0, 0),
    ]:
        ctx = {"rating": {"answer": answers}}
        actual = score.answer_question_directly(ctx)["answer"]
        assert actual == expected
        assert other.answer_question_directly(ctx)["answer"] == secondary
        assert bool(skip.evaluate({score.question_name + ".answer": actual})) == (
            actual < 1
        )


@pytest.mark.parametrize(
    "case",
    [
        "early",
        "duplicate",
        "stale",
        "decimal",
        "unknown",
        "repeated",
        "wrong_type",
        "hidden",
    ],
)
def test_unsafe_grades_do_not_partially_bind(case):
    data = score_source()
    raw = data["SurveyElements"][0]["Payload"]
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    cells = raw["GradingData"]
    if case == "early":
        flow[0], flow[1] = flow[1], flow[0]
    elif case == "duplicate":
        cells.append(cells[0])
    elif case == "stale":
        cells[0]["ChoiceID"] = 99
    elif case == "decimal":
        cells[0]["Grades"]["SC_b"] = "0.25"
    elif case == "unknown":
        flow[1]["EmbeddedData"][1]["Value"] = "${gr://SC_unknown/Score}"
    elif case == "repeated":
        flow.append(dict(flow[0], FlowID="FL_again"))
    elif case == "hidden":
        flow[1]["EmbeddedData"][1]["DataVisibility"] = ["private"]
    else:
        cells[0]["Grades"] = None
    report = import_qsf(data)
    assert not any(a["kind"] == "score_field_write" for a in report.assignments)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_multiple_choice_score_uses_only_prior_responses():
    data = score_source()
    for i in (0, 3):
        q = data["SurveyElements"][i]["Payload"]
        for key in ("SubSelector", "Randomization", "Answers", "AnswerOrder"):
            q.pop(key, None)
        q.update(
            QuestionType="MC",
            Selector="SAVR",
            ChoiceOrder=["2", "8"],
            Choices={"2": {"Display": "Cat"}, "8": {"Display": "Dog"}},
            GradingData=[dict(ChoiceID=8, Grades={"SC_a": 2, "SC_b": -1})],
        )
    report = import_qsf(data)
    (assignment,) = report.assignments
    ctx = {q: {"answer": "Dog"} for q in ("rating", "finish")}
    score = report.survey[assignment["fields"]["score"]]
    assert score.answer_question_directly(ctx)["answer"] == 2
    assert score.answer_question_directly({})["answer"] == 0


def additive_source(value):
    data = score_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[1]["EmbeddedData"][0]["Value"] = value
    flow.insert(1, dict(
        Type="EmbeddedData", FlowID="FL_points",
        EmbeddedData=[dict(Type="Custom", Field="points", Value="2")],
    ))
    return data


def test_add_fixed_points_and_multiple_scores():
    data = additive_source("$e{ ${e://Field/points} + ${gr://SC_a/Score} + ${gr://SC_b/Score} }")
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    points, total = report.assignments
    score = survey[total["fields"]["score"]]
    for answers, expected in [({"A": "High"}, 6), (None, 2)]:
        ctx = {"rating": {"answer": answers}, points["fields"]["points"]: {"answer": "2"}}
        assert score.answer_question_directly(ctx)["answer"] == expected


@pytest.mark.parametrize("term", [
    "${e://Field/unknown}", "${gr://SC_unknown/Score}", "1", "{{ 2 + 3 }}", "",
])
def test_score_sum_requires_all_operands(term):
    report = import_qsf(additive_source("$e{ ${e://Field/points} + " + term + " }"))
    assert all("score" not in p.get("fields", {}) for p in report.assignments)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def optional_scores():
    from tests.surveys.test_qsf_prior_page_display import local_display_source

    data = local_display_source()
    elements = data["SurveyElements"]
    elements[1]["Payload"]["GradingData"] = [
        dict(ChoiceID=2, Grades={"SC_opt": "4"})
    ]
    flow = elements[-1]["Payload"]["Flow"]
    later = deepcopy(flow[1])
    later["FlowID"] = "FL_negative"
    later["Flow"] = [flow.pop()]
    test = later["BranchLogic"]["0"]["0"]
    test.update(
        QuestionID="QIDchoice", QuestionIDFromLocator="QIDchoice",
        Operator="NotSelected", ChoiceLocator="q://QIDchoice/SelectableChoice/1",
        LeftOperand="q://QIDchoice/SelectableChoice/1",
    )
    flow.append(later)
    flow.append(dict(
        Type="EmbeddedData", FlowID="FL_score",
        EmbeddedData=[dict(Type="Custom", Field="points", Value="${gr://SC_opt/Score}")],
    ))
    return data


def test_optional_block_negative_requires_entry_and_skipped_choice_scores_zero():
    from edsl.invigilators.prompt_constructor import PlaceholderAnswer

    report = import_qsf(optional_scores())
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    (assignment,) = report.assignments
    score = survey[assignment["fields"]["points"]]
    for answer, total in [(PlaceholderAnswer(), 0), (None, 0), ("Yes", 0), ("No", 4)]:
        context = {"choice": {"answer": answer}}
        assert score.answer_question_directly(context)["answer"] == total
    assert score.answer_question_directly({})["answer"] == 0
    (skip,) = survey.rule_collection.applicable_rules(
        survey.question_names.index("closing"), before_rule=True
    )
    for route in ("Yes", "No"):
        for choice in ("Yes", "No", None):
            answers = {"route.answer": route, "choice.answer": choice}
            assert bool(skip.evaluate(answers)) == (route == "No" or choice == "Yes")


@pytest.mark.parametrize("upper,compiled", [("3", True), ("2", False), ("3.5", False)])
def test_add_conditional_points_only_after_exhaustive_integer_thresholds(upper, compiled):
    data = score_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    for step, op, threshold, value in (
        (flow[2], "GreaterThanOrEqual", "4", "1"),
        (flow[3], "LessThanOrEqual", upper, "0"),
    ):
        step["BranchLogic"]["0"]["0"].update(Operator=op, RightOperand=threshold)
        step["Flow"] = [dict(
            Type="EmbeddedData", FlowID="FL_set" + value,
            EmbeddedData=[dict(Type="Custom", Field="bonus", Value=value)],
        )]
    flow.append(dict(
        Type="EmbeddedData", FlowID="FL_total",
        EmbeddedData=[dict(Type="Custom", Field="total",
                           Value="$e{ ${e://Field/bonus} + ${gr://SC_a/Score} }")],
    ))
    report = import_qsf(data)
    assert any("total" in p.get("fields", {}) for p in report.assignments) == compiled


def test_digit_prefixed_score_and_branch_fields_keep_original_keys():
    data = score_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[1]["EmbeddedData"][0]["Field"] = "2019_points"
    for step, flag in zip(flow[2:4], ("1", "0")):
        step["BranchLogic"]["0"]["0"]["LeftOperand"] = "2019_points"
        step["Flow"] = [dict(
            Type="EmbeddedData", FlowID="FL_flag" + flag,
            EmbeddedData=[dict(Type="Custom", Field="2019_flag", Value=flag)],
        )]
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    score, high, low = report.assignments
    assert score["fields"]["2019_points"] == "qsf_2019_points"
    assert high["fields"]["2019_flag"] != low["fields"]["2019_flag"]
    survey = Survey.from_dict(report.survey.to_dict())
    for total in (0, 1):
        for step, expected in [(low, bool(total)), (high, not total)]:
            (rule,) = survey.rule_collection.applicable_rules(
                survey.question_names.index(step["condition_question"]), before_rule=True
            )
            assert bool(rule.evaluate({"qsf_2019_points.answer": total})) == expected


def test_optional_selected_label_copy_handles_absent_and_skipped_visits():
    from edsl.invigilators.prompt_constructor import PlaceholderAnswer

    data = optional_scores()
    data["SurveyElements"][-1]["Payload"]["Flow"].append(dict(
        Type="EmbeddedData", FlowID="FL_copy",
        EmbeddedData=[dict(Type="Custom", Field="label",
                           Value="${q://QIDchoice/ChoiceGroup/SelectedChoices}")],
    ))
    report = import_qsf(data)
    plan = report.assignments[-1]
    assert plan["kind"] == "selected_choice_write"
    assert plan["answer_inputs"]["label"] == "choice"
    survey = Survey.from_dict(report.survey.to_dict())
    copy = survey[plan["fields"]["label"]]
    assert copy.answer_question_directly({})["answer"] == ""
    for value in (None, PlaceholderAnswer(), "No", "001", "{{ untouched }}"):
        expected = value if isinstance(value, str) else ""
        assert copy.answer_question_directly({"choice": {"answer": value}})["answer"] == expected


def test_score_names_remain_distinct_after_identifier_normalization():
    data = score_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    first, second = flow[1]["EmbeddedData"]
    first["Field"], second["Field"] = "Section-1 Total", "Section 1 Total"
    for branch in flow[2:4]:
        branch["BranchLogic"]["0"]["0"]["LeftOperand"] = first["Field"]
    result = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in result.diagnostics)
    fields = result.assignments[0]["fields"]
    assert set(fields) == {first["Field"], second["Field"]}
    assert len(set(fields.values())) == 2
    survey = Survey.from_dict(result.survey.to_dict())
    skip, = survey.rule_collection.applicable_rules(survey.question_names.index("yes"), before_rule=True)
    for label, expected in [("High", False), ("Low", True)]:
        ctx = {"rating": {"answer": {"A": label}}}
        answers = {name: survey[name].answer_question_directly(ctx)["answer"] for name in fields.values()}
        assert bool(skip.evaluate(answers)) == expected


def replaced_score(value="NA"):
    data = score_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[2]["BranchLogic"]["0"]["0"]["_HiddenExpression"] = ""
    flow[2]["Flow"] = [dict(
        Type="EmbeddedData", FlowID="FL_replace",
        EmbeddedData=[dict(Type="Custom", Field="score", Value=value)],
    )]
    flow[3]["BranchLogic"]["0"]["0"].update(Operator="EqualTo", RightOperand="NA" if value == "NA" else "1")
    return data


@pytest.mark.parametrize("value", ["NA", "${gr://SC_b/Score}"])
def test_snapshot_uses_previous_grade_until_replaced(tmp_path, value):
    report = import_qsf(replaced_score(value))
    assert not any(d.feature in ("BranchLogic", "EmbeddedData") for d in report.diagnostics)
    initial, replacement = report.assignments
    assert initial["kind"] == "score_field_write" and initial["result_type"] == "text"
    path = str(tmp_path / "snapshot.ep")
    report.survey.save(path, sync_coop=False)
    saved = Survey.git.load(path, sync_coop=False)
    score = initial["fields"]["score"]
    marker = replacement["condition_question"]
    latest = replacement["fields"]["score"]
    skip, = saved.rule_collection.applicable_rules(saved.question_names.index(marker), before_rule=True)
    for answers, expected in [({}, "0"), ({"A": "High"}, "3"), ({"Bob's {item}": "Low"}, "-2")]:
        ctx = {"rating": {"answer": answers}}
        original = saved[score].answer_question_directly(ctx)["answer"]
        assert original == expected
        ctx[score] = {"answer": original}
        if not skip.evaluate({score + ".answer": original}):
            ctx[marker] = {"answer": "taken"}
        assert (marker in ctx) == (original == "3")
        updated = saved[latest].answer_question_directly(ctx)["answer"]
        assert updated == (("NA" if value == "NA" else "1") if original == "3" else original)
        assert saved[score].answer_question_directly(ctx)["answer"] == original
        skip_no, = saved.rule_collection.applicable_rules(saved.question_names.index("no"), before_rule=True)
        assert bool(skip_no.evaluate({latest + ".answer": updated})) == (original != "3")


@pytest.mark.parametrize("case", ["unmapped", "collision", "draw", "second_default"])
def test_incomplete_score_versions_remain_unresolved(case):
    data = replaced_score()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if case == "unmapped":
        flow[1]["EmbeddedData"][1]["Value"] = "${gr://SC_unknown/Score}"
    else:
        extra = deepcopy(flow[2]["Flow"][0])
        extra["FlowID"] = "FL_extra"
        if case == "collision":
            extra["EmbeddedData"][0]["Field"] = "SCORE"
        if case == "draw":
            extra = dict(Type="BlockRandomizer", FlowID="FL_draw", SubSet=1, Flow=[extra, flow.pop()])
        flow.append(extra)
    report = import_qsf(data)
    assert not any(a.get("kind") == "score_field_write" for a in report.assignments)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


@pytest.mark.parametrize("mapped", [True, False])
def test_only_resolved_display_conditions_can_contribute_optional_grades(mapped):
    data = optional_scores()
    elements = data["SurveyElements"]
    followup = elements[2]["Payload"]
    followup.update(
        QuestionType="MC", Selector="SAVR", Choices=elements[1]["Payload"]["Choices"],
        ChoiceOrder=[1, 2], GradingData=[dict(ChoiceID=1, Grades={"SC_opt": "2"})],
    )
    if not mapped:
        followup["DisplayLogic"]["0"]["0"]["Operator"] = "Unknown"
    report = import_qsf(data)
    if not mapped:
        assert any(d.feature == "DisplayLogic" for d in report.diagnostics)
        assert not any(a.get("kind") == "score_field_write" for a in report.assignments)
        return
    plan, = report.assignments
    score = report.survey[plan["fields"]["points"]]
    assert score.answer_question_directly({})["answer"] == 0
    assert score.answer_question_directly({"choice": {"answer": "No"}})["answer"] == 4
    ctx = {"choice": {"answer": "Yes"}, "followup": {"answer": "Yes"}}
    assert score.answer_question_directly(ctx)["answer"] == 2


def direct_total():
    from tests.surveys.test_qsf_import import instrument

    data = instrument()
    follow, choice, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    del blocks[0]["BlockElements"][0]["SkipLogic"]
    choice["Choices"]["7"]["Display"] = "A &amp; B"
    choice["GradingData"] = [
        {"ChoiceID": "7", "Grades": {"SC_a": "2", "SC_b": "-1"}},
        {"ChoiceID": "3", "Grades": {"SC_a": "0", "SC_b": "3"}},
    ]
    follow["QuestionText"] = "Totals: ${gr://SC_a/Score} and ${gr://SC_b/Score}."
    return data


def test_direct_category_totals_use_prior_page_and_saved_choice_labels():
    report = import_qsf(direct_total())
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    for value, expected in [("A & B", "2 and -1"), ("Non", "0 and 3"), (None, "0 and 0")]:
        q = survey["feedback"].render({"consent": {"answer": value}})
        assert q.question_text == f"Totals: {expected}."


@pytest.mark.parametrize("case", ["same_page", "forward", "unknown", "attribute", "formula", "weighted"])
def test_direct_totals_reject_partial_or_unsubmitted_scores(case):
    data = direct_total()
    follow, _, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    elements = blocks[0]["BlockElements"]
    if case == "same_page":
        elements.pop(1)
    elif case == "forward":
        elements.reverse()
    elif case == "unknown":
        follow["QuestionText"] += " ${gr://SC_other/Score}"
    elif case == "attribute":
        follow["QuestionText"] += '<div title="${gr://SC_a/Score}">More</div>'
    elif case == "formula":
        follow["QuestionText"] += " $e{ 1 + ${gr://SC_b/Score} }"
    else:
        follow["QuestionText"] += " ${gr://SC_a/WeightedMean}"
    report = import_qsf(data)
    assert any(d.feature == "PipedText" for d in report.diagnostics)
    assert "${gr://SC_a/Score}" in report.survey["feedback"].question_text


def test_grade_submitted_key_even_when_two_captions_match():
    from tests.surveys.test_qsf_text_piping import field_label_source

    data = field_label_source(values=("red", "green"))
    data["SurveyElements"][0]["Payload"]["GradingData"] = [
        {"ChoiceID": "7", "Grades": {"SC_a": 3}},
    ]
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.append(dict(
        Type="EmbeddedData", FlowID="FL_score",
        EmbeddedData=[dict(Type="Custom", Field="score", Value="${gr://SC_a/Score}")],
    ))
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    score = survey[report.assignments[-1]["fields"]["score"]]
    for key, value in (("choice_7", 3), ("choice_2", 0), ("green", 0)):
        assert score.answer_question_directly({"pick": {"answer": key}})["answer"] == value
