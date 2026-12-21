from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_stratified_allocation import branch, run, source


def field_node(flow_id, value):
    return {
        "Type": "EmbeddedData",
        "FlowID": flow_id,
        "EmbeddedData": [{"Field": "site", "Type": "Custom", "Value": value}],
    }


def conditional_source():
    data = source(nested=True)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    intro, end = flow[0], flow[-1]
    first = branch("QIDgender", 1, [field_node("FL_one", "001")], "FL_first")
    second = branch("QIDage", 2, [field_node("FL_two", "002")], "FL_second")
    gated = branch("QIDage", 1, [end], "FL_gate")
    gated["BranchLogic"]["0"]["0"] = {
        "Type": "Expression",
        "LogicType": "EmbeddedField",
        "LeftOperand": "site",
        "Operator": "EqualTo",
        "RightOperand": "002",
    }
    flow[:] = [intro, first, second, gated]
    return data, flow


@pytest.mark.parametrize("metadata", [{}, {"FlowOnly": False}])
def test_later_writes_keep_or_replace_the_previous_value(tmp_path, metadata):
    data, flow = conditional_source()
    for node in flow[1:3]:
        node["Flow"][0]["EmbeddedData"][0].update(metadata)
    original = deepcopy(flow)
    report = import_qsf(data)
    assert flow == original and report.scenario_list is None
    one, two = report.assignments
    assert one["branch_flow_id"] == "FL_first" and two["branch_flow_id"] == "FL_second"
    path = str(tmp_path / "conditional.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    for result in run(
        survey,
        [
            ("both", "Woman", "Older"),
            ("first", "Woman", "Younger"),
            ("last", "Man", "Older"),
            ("neither", "Man", "Younger"),
        ],
    ):
        a = result.answer
        first = a["gender"] == "Woman"
        second = a["age"] == "Older"
        assert a[one["fields"]["site"]] == ("001" if first else "")
        assert a[two["fields"]["site"]] == ("002" if second else "001" if first else "")
        assert (a.get("end") == "ok") == second


@pytest.mark.parametrize("case", ["unresolved", "external", "script", "flow_only"])
def test_unknown_writes_do_not_supply_later_branch_inputs(case):
    data, flow = conditional_source()
    if case == "unresolved":
        flow[2]["BranchLogic"]["0"]["0"]["Operator"] = "Unknown"
    elif case == "flow_only":
        flow[2]["Flow"][0]["EmbeddedData"][0]["FlowOnly"] = True
    elif case == "external":
        flow.insert(
            0,
            {
                "Type": "EmbeddedData",
                "EmbeddedData": [{"Field": "site", "Type": "Recipient"}],
            },
        )
    else:
        data["SurveyElements"][0]["Payload"]["QuestionJS"] = "updateFields();"
    report = import_qsf(data)
    assert any(
        d.source_id == "FL_gate" and d.feature == "BranchLogic"
        for d in report.diagnostics
    )


def test_write_and_visible_block_share_the_branch_in_an_ordered_group():
    data, flow = conditional_source()
    first = flow[1]
    end = flow.pop()["Flow"][0]
    first["Flow"].append(end)
    flow[1] = {"Type": "Group", "FlowID": "FL_group", "Flow": [first]}
    question = next(
        e["Payload"]
        for e in data["SurveyElements"]
        if e["Element"] == "SQ" and e["Payload"]["DataExportTag"] == "end"
    )
    question["QuestionText"] = "Site ${e://Field/site}"
    report = import_qsf(data)
    one, two = report.assignments
    assert (
        one["fields"]["site"] + ".answer"
        in report.survey.questions[
            report.survey.question_names.index("end")
        ].question_text
    )
    for result in run(
        report.survey, [("first", "Woman", "Younger"), ("last", "Man", "Older")]
    ):
        assert (result.answer.get("end") == "ok") == (
            result.answer["gender"] == "Woman"
        )
        assert result.answer[two["fields"]["site"]] == (
            "001" if result.answer["gender"] == "Woman" else "002"
        )


def stratified_rows(even):
    from tests.surveys.test_qsf_native_randomization import randomizer

    data, flow = conditional_source()
    for i, branch_node in enumerate(flow[1:3]):
        values = ("001", "003") if i == 0 else ("002", "004")
        rows = [field_node(f"FL_row_{i}_{j}", value) for j, value in enumerate(values)]
        branch_node["Flow"] = [
            randomizer(rows, f"FL_draw_{i}", SubSet=1, EvenPresentation=even)
        ]
    return data, flow


@pytest.mark.parametrize("even", [True, False])
def test_skipped_stratum_preserves_prior_row_and_reached_stratum_replaces_it(
    tmp_path, even
):
    data, _ = stratified_rows(even)
    report = import_qsf(data, allocation_scope="strata")
    one, two = report.assignments
    assert (one["flow_id"], two["flow_id"]) == ("FL_draw_0", "FL_draw_1")
    path = str(tmp_path / "strata.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    profiles = [
        ("both", "Woman", "Older"),
        ("first", "Woman", "Younger"),
        ("last", "Man", "Older"),
        ("neither", "Man", "Younger"),
    ]
    for row in run(survey, profiles):
        a = row.answer
        first, last = a["gender"] == "Woman", a["age"] == "Older"
        prior = a[one["fields"]["site"]]
        value = a[two["fields"]["site"]]
        assert prior in ({"001", "003"} if first else {""})
        assert value in ({"002", "004"} if last else {prior})
        assert (a.get("end") == "ok") == (value == "002")
        for draw, reached in [(one, first), (two, last)]:
            assert (a.get(draw.get("question") or draw["draw"]) is not None) == reached


@pytest.mark.parametrize("change", ["unknown_gate", "recipient", "dynamic_row"])
def test_uncertain_stratum_prevents_using_an_earlier_value(change):
    data, flow = stratified_rows(True)
    if change == "unknown_gate":
        flow[2]["BranchLogic"]["0"]["0"]["Operator"] = "Unknown"
    elif change == "recipient":
        flow.insert(
            0,
            {
                "Type": "EmbeddedData",
                "EmbeddedData": [{"Field": "site", "Type": "Recipient"}],
            },
        )
    else:
        flow[2]["Flow"][0]["Flow"][1]["EmbeddedData"][0]["Value"] = "${e://Field/other}"
    report = import_qsf(data, allocation_scope="strata")
    assert any(
        d.source_id == "FL_gate" and d.feature == "BranchLogic"
        for d in report.diagnostics
    )


def nested_writes():
    data, flow = conditional_source()
    intro, outer, inner, gated = flow
    outer["Flow"].append(inner)
    flow[:] = [intro, field_node("FL_default", "000"), outer, gated]
    return data, flow


@pytest.mark.parametrize("grouped", [True, False])
def test_nested_branch_writes_preserve_the_last_reached_value(tmp_path, grouped):
    data, flow = nested_writes()
    if grouped:
        inner = flow[2]["Flow"][-1]
        flow[2]["Flow"][-1] = {"Type": "Group", "FlowID": "FL_group", "Flow": [inner]}
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not any(
        d.feature in ("BranchLogic", "EmbeddedData") for d in report.diagnostics
    )
    default, outer, inner = report.assignments
    assert [a["flow_id"] for a in report.assignments] == [
        "FL_default",
        "FL_one",
        "FL_two",
    ]
    path = str(tmp_path / "nested.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    profiles = [
        ("both", "Woman", "Older"),
        ("outer", "Woman", "Younger"),
        ("inner_only", "Man", "Older"),
        ("neither", "Man", "Younger"),
    ]
    for result in run(survey, profiles):
        answer = result.answer
        first = answer["gender"] == "Woman"
        both = first and answer["age"] == "Older"
        assert answer[default["fields"]["site"]] == "000"
        assert answer[outer["fields"]["site"]] == ("001" if first else "000")
        assert answer[inner["fields"]["site"]] == (
            "002" if both else "001" if first else "000"
        )
        assert (answer.get("end") == "ok") == both


@pytest.mark.parametrize(
    "case", ["outer", "inner", "conflict", "dynamic", "unknown_options"]
)
def test_unresolved_nested_writes_do_not_leave_a_stale_default(case):
    data, flow = nested_writes()
    outer = flow[2]
    inner = outer["Flow"][-1]
    write = inner["Flow"][0]
    if case in ("outer", "inner"):
        step = outer if case == "outer" else inner
        step["BranchLogic"]["0"]["0"]["Operator"] = "Unknown"
    elif case == "dynamic":
        write["EmbeddedData"][0]["Value"] = "${e://Field/other}"
    elif case == "unknown_options":
        outer["Options"] = {"Custom": True}
    else:
        write["EmbeddedData"].append(dict(write["EmbeddedData"][0]))
    flow[-1]["BranchLogic"]["0"]["0"]["RightOperand"] = "000"
    report = import_qsf(data)
    assert any(
        d.feature == "BranchLogic" and d.source_id == "FL_gate"
        for d in report.diagnostics
    )


def test_joint_declaration_with_unknown_writer_cannot_supply_an_empty_default():
    data, flow = nested_writes()
    flow[1]["EmbeddedData"].append({"Field": "other", "Type": "Custom", "Value": "a"})
    late = field_node("FL_late", "${e://Field/input}")
    late["EmbeddedData"][0]["Field"] = "other"
    flow.append(late)
    report = import_qsf(data)
    assert any(
        d.feature == "BranchLogic" and d.source_id == "FL_gate"
        for d in report.diagnostics
    )


def test_conditional_domain_uses_fixed_keys_when_labels_can_repeat():
    data, flow = nested_writes()
    flow[-1] = flow[-1]["Flow"][0]
    end = next(
        e["Payload"]
        for e in data["SurveyElements"]
        if e["Element"] == "SQ" and e["Payload"]["DataExportTag"] == "end"
    )
    end.update(
        QuestionType="MC",
        Selector="SAVR",
        ChoiceOrder=[1, 2],
        Choices={"1": {"Display": "${e://Field/site}"}, "2": {"Display": "other"}},
    )
    report = import_qsf(data)
    name = report.assignments[-1]["fields"]["site"]
    for value in ("000", "001", "002"):
        item = report.survey["end"].render({name: {"answer": value}})
        assert item.question_options == [value, "other"]
    end["Choices"]["2"]["Display"] = "001"
    report = import_qsf(data)
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    item = report.survey["end"].render({name: {"answer": "001"}})
    assert item.question_options == ["choice_1", "choice_2"]
    assert item.option_labels == {"choice_1": "001", "choice_2": "001"}


def piped_source():
    data, flow = conditional_source()
    elements = data["SurveyElements"]
    text = next(e for e in elements if e.get("PrimaryAttribute") == "QIDcontrol")
    text["PrimaryAttribute"] = text["Payload"]["QuestionID"] = "QID1"
    text["Payload"]["DataExportTag"] = "person"
    blocks = elements[-2]["Payload"]
    blocks[1]["BlockElements"][0]["QuestionID"] = "QID1"
    flow.insert(0, dict(flow[0], ID="BL_1", FlowID="FL_text"))
    flow[2]["Flow"][0]["EmbeddedData"][0].update(Field="a/b", Value="001")
    flow[3]["Flow"][0]["EmbeddedData"][0].update(
        Field="letter text",
        Value='For "${q://QID1/ChoiceTextEntryValue}" ${e://Field/a%2Fb}',
    )
    flow[-1] = flow[-1]["Flow"][0]
    end = next(e for e in elements if e.get("PrimaryAttribute") == "QIDend")
    end["Payload"]["QuestionText"] = "Message ${e://Field/letter%20text}"
    return data, flow


def test_branch_pipes_quote_answers_and_forward_values(tmp_path):
    data, flow = piped_source()
    fallback = field_node("FL_replace", "replacement")
    fallback["EmbeddedData"][0]["Field"] = "letter text"
    flow.insert(-1, branch("QIDage", 1, [fallback], "FL_later"))
    report = import_qsf(data)
    first, second, third = report.assignments
    assert second["kind"] == "conditional_piped_write"
    assert second["field_inputs"] == first["fields"]
    assert second["answer_inputs"] == {"QID1": "person"}
    path = str(tmp_path / "branch.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    for person in ("{{ 7*7 }}", "001", None):
        for taken in (True, False):
            context = {"person": {"answer": person}, first["fields"]["a/b"]: {"answer": "001"}}
            if taken:
                context[second["condition_question"]] = {"answer": "taken"}
            expected = f'For "{person or ""}" 001' if taken else ""
            for plan in (second, third):
                name = plan["fields"]["letter text"]
                context[name] = survey[name].answer_question_directly(context)
                assert context[name]["answer"] == expected
            assert survey["end"].render(context).question_text == "Message " + expected


@pytest.mark.parametrize("value", [
    "${q://QID2/ChoiceTextEntryValue}",
    "${q://QID1/SelectedChoices}",
    "${e://Field/letter%20text}",
    "${e://Field/undeclared}",
    "{{ person.answer }}",
    "<em>${e://Field/a%2Fb}</em>",
])
def test_branch_pipes_reject_unknown_or_unsafe_sources(value):
    data, flow = piped_source()
    flow[3]["Flow"][0]["EmbeddedData"][0]["Value"] = value
    report = import_qsf(data)
    assert all("letter text" not in p.get("fields", {}) for p in report.assignments)
    assert any(d.feature == "PipedText" for d in report.diagnostics)


def calculation_source():
    data, flow = conditional_source()
    gender = next(e for e in data["SurveyElements"] if e.get("PrimaryAttribute") == "QIDgender")
    gender["Payload"]["GradingData"] = [dict(ChoiceID=1, Grades={"SC_main": "2"})]
    flow[1]["Flow"][0]["EmbeddedData"] = [
        {"Field": "points", "Value": "$e{3*${gr://SC_main/Score}}"},
        {"Field": "round.1", "Value": "1"},
        {"Field": "bonus", "Value": "0.1"},
    ]
    flow[2]["Flow"][0]["EmbeddedData"] = [
        {"Field": "total", "Value": "$e{${e://Field/points}+${e://Field/bonus}}"},
        {"Field": "bonus", "Value": "$e{${e://Field/bonus}+0.2}"},
    ]
    flow[-1]["BranchLogic"]["0"]["0"].update(
        LeftOperand="total", Operator="GreaterThanOrEqual", RightOperand="6.1"
    )
    return data, flow


def test_conditional_score_addition_and_self_update_round_trip(tmp_path):
    data, flow = calculation_source()
    original = deepcopy(flow)
    report = import_qsf(data)
    assert original == flow
    first, second = report.assignments
    assert first["kind"] == second["kind"] == "conditional_calculated_write"
    assert second["field_inputs"]["bonus"] == first["fields"]["bonus"]
    path = str(tmp_path / "points.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    for r in run(survey, [
        ("both", "Woman", "Older"), ("first", "Woman", "Younger"),
        ("second", "Man", "Older"), ("neither", "Man", "Younger"),
    ]):
        a = r.answer
        scored, added = a["gender"] == "Woman", a["age"] == "Older"
        assert a[first["fields"]["points"]] == ("6" if scored else "")
        assert a[first["fields"]["round.1"]] == ("1" if scored else "")
        assert a[second["fields"]["bonus"]] == ("0.3" if scored and added else "0.1" if scored else "")
        assert a[second["fields"]["total"]] == ("6.1" if scored and added else "")
        assert (a.get("end") == "ok") == (scored and added)


@pytest.mark.parametrize("bad", [
    "$e{${e://Field/unknown}+1}", "$e{1*${gr://SC_missing/Score}}",
    "$e{${e://Field/bonus}+1/0}", "$e{${e://Field/bonus}+1}{{7*7}}",
    "$e{${e://Field/bonus}+0.12345}",
])
def test_unknown_calculation_keeps_whole_write_under_review(bad):
    data, flow = calculation_source()
    flow[2]["Flow"][0]["EmbeddedData"][0]["Value"] = bad
    report = import_qsf(data)
    assert all(p.get("flow_id") != "FL_two" for p in report.assignments)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_ambiguous_sibling_and_blank_coercion_stay_under_review():
    data, flow = calculation_source()
    flow[2]["Flow"][0]["EmbeddedData"].reverse()
    assert all(p.get("flow_id") != "FL_two" for p in import_qsf(data).assignments)
    data, flow = calculation_source()
    flow[-1]["BranchLogic"]["0"]["0"]["Operator"] = "LessThan"
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


def test_dotted_branch_key_uses_its_generated_name_in_rules():
    data, flow = calculation_source()
    flow[-1]["BranchLogic"]["0"]["0"].update(
        LeftOperand="round.1", Operator="EqualTo", RightOperand="1"
    )
    report = import_qsf(data)
    name = report.assignments[0]["fields"]["round.1"]
    assert name.isidentifier()
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    for r in run(report.survey, [("one", "Woman", "Younger"), ("two", "Man", "Older")]):
        assert (r.answer.get("end") == "ok") == (r.answer["gender"] == "Woman")


def test_closed_numeric_thresholds_and_ambiguous_decimal_codes():
    from edsl.interop.qsf.treatment import field_predicate

    domain = {"0.5", "0.75"}
    fields = {"value": ("prior", domain)}
    test = {"LeftOperand": "value", "Operator": "EqualTo", "RightOperand": "1"}
    assert field_predicate(test, fields, {"value": domain}) is not None
    test["RightOperand"] = "0.50"
    assert field_predicate(test, fields, {"value": domain}) is None


def test_large_decimal_lookups_stay_under_review():
    from edsl.interop.qsf.conditional_math import _addition

    values = {str(n) for n in range(33)}
    assert _addition(("a", values), ("b", values)) is None
    assert _addition(("a", {str(n) for n in range(257)}), (None, {"1"})) is None


def site_draw(even):
    from tests.surveys.test_qsf_native_randomization import randomizer

    return randomizer(
        [field_node("FL_site_a", "001"), field_node("FL_site_b", "003")],
        name="FL_assign", SubSet=1, EvenPresentation=even,
    )


@pytest.mark.parametrize("even", [False, True])
@pytest.mark.parametrize("draw_first", [False, True])
def test_pick_one_and_conditional_writes_share_latest_value(tmp_path, even, draw_first):
    data, flow = conditional_source()
    if draw_first:
        flow[1] = site_draw(even)
    else:
        flow[2]["Flow"] = [site_draw(even)]
    flow[-1]["BranchLogic"]["0"]["0"]["RightOperand"] = "003"
    report = import_qsf(data, allocation_scope="site")
    assert not [d for d in report.diagnostics if d.feature in ("Randomizer", "BranchLogic")]
    first, second = report.assignments
    path = tmp_path / "sites.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    for result in run(survey, [
        ("both", "Woman", "Older"), ("one", "Woman", "Younger"),
        ("two", "Man", "Older"), ("neither", "Man", "Younger"),
    ]):
        answers = result.answer
        before = answers[first["fields"]["site"]]
        after = answers[second["fields"]["site"]]
        if draw_first:
            assert before in {"001", "003"}
        else:
            assert before == ("001" if answers["gender"] == "Woman" else "")
        if answers["age"] == "Younger":
            assert after == before
        elif draw_first:
            assert after == "002"
        else:
            assert after in {"001", "003"}
        assert (answers.get("end") == "ok") == (after == "003")


@pytest.mark.parametrize("even", [True, False])
def test_redundant_defaults_before_unconditional_draw(even):
    data, flow = conditional_source()
    defaults = field_node("FL_init", "001")
    defaults["EmbeddedData"] += field_node("unused", "002")["EmbeddedData"]
    flow[1:3] = [defaults, site_draw(even)]
    flow[-1]["BranchLogic"]["0"]["0"]["RightOperand"] = "003"
    report = import_qsf(data, allocation_scope="site")
    assert not [d for d in report.diagnostics if d.feature in ("Randomizer", "BranchLogic")]
    declaration, draw = report.assignments
    assert declaration == dict(kind="superseded_declaration", flow_id="FL_init",
                               overwritten_by="FL_assign", source_fields=["site"])
    for result in run(report.survey, [("first", "Woman", "Younger"), ("next", "Man", "Older")]):
        assert result.answer[draw["fields"]["site"]] in {"001", "003"}
        assert (result.answer.get("end") == "ok") == (result.answer[draw["fields"]["site"]] == "003")


@pytest.mark.parametrize("case", ["sparse", "intervening", "pipe", "wrong_count", "conditional"])
def test_draw_must_replace_every_default_immediately(case):
    data, flow = conditional_source()
    defaults = field_node("FL_init", "001")
    defaults["EmbeddedData"] += field_node("unused", "002")["EmbeddedData"]
    draw = site_draw(True)
    flow[1:3] = [defaults, draw]
    if case == "sparse":
        draw["Flow"][1]["EmbeddedData"][0]["Field"] = "other"
    if case == "intervening":
        flow.insert(1, flow.pop(0))
    if case == "pipe":
        draw["Flow"][0]["EmbeddedData"][0]["Value"] = "${e://Field/site}"
    if case == "wrong_count":
        draw["SubSet"] = 2
    if case == "conditional":
        flow[2] = branch("QIDage", 1, [draw], "FL_later")
    report = import_qsf(data, allocation_scope="site")
    assert not any(p.get("kind") == "superseded_declaration" for p in report.assignments)


@pytest.mark.parametrize("case", ["dynamic", "unknown_branch", "unknown_draw"])
def test_invalid_interleaved_write_cannot_reuse_a_stale_assignment(case):
    data, flow = conditional_source()
    flow[1] = site_draw(False)
    flow[-1]["BranchLogic"]["0"]["0"]["RightOperand"] = "001"
    if case == "dynamic":
        flow[2]["Flow"][0]["EmbeddedData"][0]["Value"] = "${e://Field/input}"
    elif case == "unknown_branch":
        flow[2]["BranchLogic"]["0"]["0"]["Operator"] = "Unknown"
    else:
        flow[1]["SubSet"] = 0
    result = import_qsf(data)
    assert any(d.source_id == "FL_gate" and d.feature == "BranchLogic" for d in result.diagnostics)


def shuffled_default(even):
    data, flow = stratified_rows(even)
    first = flow[1]["Flow"][0]
    flow[1] = first
    first["SubSet"] = 2
    a, b = first["Flow"]
    a["EmbeddedData"].append({"Field": "enabled", "Type": "Custom", "Value": "no"})
    b["EmbeddedData"] = [{"Field": "enabled", "Type": "Custom", "Value": "yes"}]
    return data, flow


@pytest.mark.parametrize("even", [True, False])
def test_full_shuffle_establishes_a_default_for_a_conditional_draw(tmp_path, even):
    data, _ = shuffled_default(even)
    report = import_qsf(data, allocation_scope="sites")
    assert report.diagnostics == []
    shuffle, draw = report.assignments
    path = str(tmp_path / "sites.ep")
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    for row in run(survey, [("skip", "Man", "Younger"), ("enter", "Woman", "Older")]):
        answers = row.answer
        order = answers[shuffle["write_order"]].split("|")
        assert sorted(order) == ["FL_row_0_0", "FL_row_0_1"]
        assert answers[shuffle["fields"]["enabled"]] == shuffle["writes"][order[-1]]["enabled"]
        assert answers[shuffle["fields"]["site"]] == "001"
        reached = answers["age"] == "Older"
        assert (answers.get(draw.get("question") or draw["draw"]) is not None) == reached
        value = answers[draw["fields"]["site"]]
        assert value in ({"002", "004"} if reached else {"001"})
        assert (answers.get("end") == "ok") == (value == "002")


@pytest.mark.parametrize("case", ["conditional", "alias", "unsupported"])
def test_cannot_assume_every_shuffle_supplies_a_default(case):
    data, flow = shuffled_default(False)
    if case == "conditional":
        flow[1] = branch("QIDgender", 1, [flow[1]], "FL_maybe")
    elif case == "alias":
        flow.append({"Type": "EmbeddedData", "FlowID": "FL_alias",
                     "EmbeddedData": [{"Field": "Site", "Type": "Custom", "Value": "x"}]})
    else:
        flow[1]["CustomSettings"] = True
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" and d.source_id == "FL_gate" for d in report.diagnostics)


@pytest.mark.parametrize("even", [True, False])
def test_piped_draw_then_conditional_replacement_uses_each_version(tmp_path, even):
    data, flow = conditional_source()
    context = field_node("FL_context", "city")
    context["EmbeddedData"][0]["Field"] = "context"
    draw = site_draw(even)
    draw["Flow"][0]["EmbeddedData"][0]["Value"] = "first ${e://Field/context}"
    draw["Flow"][1]["EmbeddedData"][0]["Value"] = "other ${e://Field/context}"
    flow[1:2] = [context, draw]
    flow[-2]["Flow"][0]["EmbeddedData"][0]["Value"] = "later ${e://Field/context}"
    flow.pop()
    report = import_qsf(data, allocation_scope="sites")
    assert not [d for d in report.diagnostics if d.feature in ("Randomizer", "BranchLogic", "EmbeddedData")]
    initial, choice, replacement = report.assignments
    assert choice["field_inputs"] == replacement["field_inputs"] == initial["fields"]
    for row in run(report.survey, [("skip", "Man", "Younger"), ("enter", "Woman", "Older")]):
        a = row.answer
        original = a[choice["fields"]["site"]]
        assert original in ("first city", "other city")
        assert a[replacement["fields"]["site"]] == (
            "later city" if a["age"] == "Older" else original
        )
    context["EmbeddedData"][0]["Field"] = "missing"
    assert any(d.feature == "Randomizer" for d in import_qsf(data, allocation_scope="sites").diagnostics)


def test_recipient_read_inside_branch_keeps_previous_value_on_bypass(tmp_path):
    data, flow = conditional_source()
    row = flow[2]["Flow"][0]
    row["EmbeddedData"] = [{"Type": "Recipient", "Field": "site"}]
    flow[3]["BranchLogic"]["0"]["0"]["RightOperand"] = "East"
    report = import_qsf(data)
    one, two = report.assignments
    assert two["kind"] == "conditional_recipient_input"
    assert two["branch_flow_id"] == "FL_second"
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    path = tmp_path / "conditional_reader"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    reader = two["fields"]["site"]
    for contact in ("East", "002", "", None, "{{ untouched }}"):
        for taken in (True, False):
            context = {"scenario": {"site": contact}, one["fields"]["site"]: {"answer": "001"}}
            if taken:
                context[two["condition_question"]] = {"answer": "taken"}
            value = survey[reader].answer_question_directly(context)["answer"]
            assert value == ((contact or "") if taken else "001")
            assert survey.rule_collection.skip_question_before_running(
                survey.question_names.index("end"), {reader + ".answer": value}
            ) == (value != "East")


@pytest.mark.parametrize("change", ["invalid", "duplicate", "alias", "hidden"])
def test_unsafe_recipient_branch_does_not_supply_followup(change):
    data, flow = conditional_source()
    entries = [{"Field": "site", "Type": "Recipient"}]
    flow[2]["Flow"][0]["EmbeddedData"] = entries
    if change == "invalid":
        flow[2]["BranchLogic"]["0"]["0"]["Operator"] = "Unsupported"
    elif change == "duplicate":
        entries.append(entries[0].copy())
    elif change == "alias":
        entries.append({"Field": "Site", "Type": "Recipient"})
    else:
        entries[0]["FlowOnly"] = True
    report = import_qsf(data)
    assert not any(a.get("kind") == "conditional_recipient_input" for a in report.assignments)
    assert any(d.source_id == "FL_gate" and d.feature == "BranchLogic" for d in report.diagnostics)


def test_graded_choice_labels_use_recipient_values_without_changing_choice_ids():
    data, flow = conditional_source()
    flow[2]["Flow"][0]["EmbeddedData"] = [{"Type": "Recipient", "Field": "site"}]
    flow[3]["BranchLogic"]["0"]["0"]["RightOperand"] = "East"
    raw = next(e["Payload"] for e in data["SurveyElements"] if e.get("PrimaryAttribute") == "QIDend")
    raw.update(
        QuestionType="MC", Selector="SAHR", Choices={
            "4": {"Display": "Visit ${e://Field/site}"}, "9": {"Display": "Stay home"}
        }, ChoiceOrder=["4", "9"], GradingData=[{"ChoiceID": "4", "Grades": {"SC_test": "1"}}],
    )
    report = import_qsf(data)
    item = report.survey["end"]
    assert item.question_options == ["choice_4", "choice_9"]
    name = report.assignments[1]["fields"]["site"]
    assert item.data["option_labels"]["choice_4"] == "Visit {{ " + name + ".answer | verbatim }}"
    assert any(d.feature == "GradingData" for d in report.diagnostics)
