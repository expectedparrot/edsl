"""Automatic EndCurrentSurvey checks must work without a Survey Flow branch."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_quotas import quota_survey
from tests.surveys.test_qsf_stratified_allocation import run


def automatic(limit=1, **options):
    data = quota_survey(limit)
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    root["Flow"].pop(1)
    counter = data["SurveyElements"][-1]["Payload"]
    counter["QuotaAction"] = "EndCurrentSurvey"
    if options:
        counter["EndSurveyOptions"] = options
    return data


@pytest.mark.parametrize("count", [None, "No", "Yes"])
def test_automatic_stop_after_screen(tmp_path, count):
    data = automatic(**({"CountQuotas": count} if count else {}))
    original = deepcopy(data)
    result = import_qsf(data, allocation_scope="automatic")
    assert original == data
    assert not result.diagnostics
    (plan,) = result.quotas
    assert plan["action"] == "EndCurrentSurvey"
    assert plan["checks"][0]["after"] == "gender"
    path = tmp_path / "screen.ep"
    result.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, result.humanize_schema)

    def respond(rid, group):
        return run(survey, [(rid, group, "")])[0].answer

    first = respond("1", "Woman")
    assert first["end"] == "ok" and first[plan["question"]] == "counted"
    full = respond("2", "Woman")
    assert full[plan["exit_question"]] == "QuotaMet"
    assert full.get("end") is None and full.get(plan["question"]) is None
    if count == "No":
        assert not plan["exit_records"]
    else:
        assert full[plan["exit_records"][0]["question"]] == "counted"
    other = respond("3", "Man")
    assert other["end"] == "ok" and other.get(plan["question"]) is None
    assert not other.get(plan["exit_question"])


def test_unsupported_exit_does_not_write():
    report = import_qsf(automatic(IgnoreResponse="Yes"), allocation_scope="direct")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes


def test_no_scope_and_inactive_definitions():
    data = automatic()
    report = import_qsf(data)
    assert any(d.feature == "Quota" for d in report.diagnostics)
    data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"]["QuestionID"] = "QIDunused"
    inactive = import_qsf(data, allocation_scope="test")
    assert not inactive.quotas and not inactive.survey._state_before_writes


def test_overlapping_quotas_record_all_matches_at_the_first_full_stage():
    data = automatic(0)
    group, first = data["SurveyElements"][-2:]
    extra = deepcopy(first)
    extra["PrimaryAttribute"] = extra["Payload"]["ID"] = "QO_B"
    extra["Payload"]["Occurrences"] = 20
    group["Payload"]["Quotas"].append("QO_B")
    data["SurveyElements"].append(extra)
    result = import_qsf(data, allocation_scope="both")
    assert not result.diagnostics
    answer = run(result.survey, [("1", "Woman", "")])[0].answer
    for plan in result.quotas:
        assert answer[plan["exit_records"][0]["question"]] == "counted"
        assert answer[plan["exit_question"]] == "QuotaMet"
        assert not answer.get(plan["question"])
    assert not answer.get("end")


def test_count_qualifying_early_exits_and_skip_excluded_ones():
    data = automatic(1)
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    from tests.surveys.test_qsf_stratified_allocation import branch

    exit_node = dict(
        Type="EndSurvey",
        FlowID="FL_exit",
        EndingType="Advanced",
        Options={"ResponseFlag": "Screened", "SurveyTermination": "DefaultMessage"},
    )
    root["Flow"].insert(1, branch("QIDgender", 1, [exit_node], "FL_early"))
    for count in ("Yes", "No"):
        exit_node["Options"]["CountQuotas"] = count
        result = import_qsf(data, allocation_scope="early" + count)
        assert not result.diagnostics
        (plan,) = result.quotas
        first, second = [
            run(result.survey, [(i, "Woman", "")])[0].answer for i in ("1", "2")
        ]
        assert first[result.flow_endings[0]["question"]] == "Screened"
        assert not first.get(plan["question"])
        assert (second.get(plan["exit_question"]) == "QuotaMet") == (count == "Yes")


def test_page_break_precedes_quota_and_custom_completion():
    data = automatic(
        0,
        EndingType="Advanced",
        SurveyTermination="DisplayMessage",
        EOSMessageLibrary="lib",
        EOSMessage="msg",
    )
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    blocks[0]["BlockElements"].extend(
        [{"Type": "Page Break"}, *blocks[-1]["BlockElements"]]
    )
    root["Flow"].pop()
    result = import_qsf(
        data, allocation_scope="message", completion_messages={"lib": {"msg": "Full."}}
    )
    assert not result.diagnostics
    (plan,) = result.quotas
    assert result.flow_endings[0]["completion_text"] == "Full."
    assert result.survey.question_names[:2] == ["gender", plan["checks"][0]["question"]]
    assert not run(result.survey, [("1", "Woman", "")])[0].answer.get("end")


def test_cli_guides_rebuild_and_rehearse_completion_quota(tmp_path, monkeypatch):
    import json
    import runpy
    from click.testing import CliRunner
    from edsl.__main__ import app

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    def invoke(*args):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]

    (tmp_path / "input.qsf").write_text(json.dumps(automatic()))
    imported = invoke(
        "surveys",
        "import-qsf",
        "input.qsf",
        "--output",
        "direct.ep",
        "--allocation-scope",
        "study",
        "--strict",
    )
    (plan,) = imported["completion_quotas"]
    assert plan["checks"][0]["after"] == "gender"
    shown = invoke("surveys", "show", "direct.ep")
    assert shown["quota_guide"] == imported["quota_guide"]
    (counter,) = shown["completion_quotas"]
    assert set(counter["record_questions"]) == {
        plan["question"],
        plan["exit_records"][0]["question"],
    }
    recipe = invoke(*shown["quota_guide"].split()[1:], "--json")["files"][0]["content"]
    (tmp_path / "demo.py").write_text(recipe.split("```python\n")[1].split("```")[0])
    runpy.run_path("demo.py")
    (saved,) = invoke("surveys", "show", "stores.ep")["completion_quotas"]
    assert saved["record_questions"] == ["receipt"]


def test_later_question_skip_counts_an_earlier_match():
    data = automatic()
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    blocks[1]["BlockElements"][0]["SkipLogic"] = [
        {
            "SkipLogicID": 1,
            "Condition": "NotEmpty",
            "SkipToDestination": "ENDOFSURVEY",
            "ChoiceLocator": "q://QIDcontrol/ChoiceTextEntryValue",
        }
    ]
    root["Flow"].insert(1, dict(Type="Block", ID="BL_1", FlowID="FL_1"))
    report = import_qsf(data, allocation_scope="skip")
    assert not report.diagnostics
    (quota,) = report.quotas
    first, second = [
        run(report.survey, [(i, "Woman", "")])[0].answer for i in ("1", "2")
    ]
    assert not first.get("end") and first[quota["question"]] == "counted"
    assert second[quota["exit_question"]] == "QuotaMet"
    assert not second.get("control")


def mixed(limit=1, count="No"):
    data = quota_survey(1)
    group, first = data["SurveyElements"][-2:]
    group["Payload"].update(Public=True, Quotas=["QO_A", "QO_B"])
    first["Payload"].update(
        OverQuotaAction="Record",
        EndSurveyOptions={
            "EndingType": "Default",
            "SurveyTermination": "DefaultMessage",
        },
    )
    second = deepcopy(first)
    second["PrimaryAttribute"] = "QO_B"
    second["Payload"].update(
        ID="QO_B",
        QuotaAction="EndCurrentSurvey",
        Occurrences=limit,
        EndSurveyOptions={"CountQuotas": count},
    )
    second["Payload"]["Logic"]["0"]["0"][
        "ChoiceLocator"
    ] = "q://QIDgender/SelectableChoice/2"
    data["SurveyElements"].append(second)
    return data


def test_mixed_quota_branch_reads_are_independent_of_automatic_exits(tmp_path):
    data = mixed()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="mixed")
    assert not report.diagnostics and data == original
    manual, automatic_plan = report.quotas
    assert manual["source_public_dashboard"] is True
    assert manual["action"] == "ForBranching" and "exit_question" not in manual
    assert len(manual["checks"]) == 2
    assert automatic_plan["action"] == "EndCurrentSurvey"
    assert automatic_plan["exit_records"] == manual["exit_records"] == []
    branch_exit = next(
        e["question"] for e in report.flow_endings if e["flow_id"] == "FL_over"
    )
    path = tmp_path / "mixed.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)
    for i, (choice, must_count, exit_marker) in enumerate(
        [
            ("Woman", manual, None),
            ("Man", automatic_plan, None),
            ("Woman", None, branch_exit),
            ("Man", None, automatic_plan["exit_question"]),
            ("Nonbinary", None, None),
        ]
    ):
        answer = run(survey, [(str(i), choice, "")])[0].answer
        for plan in report.quotas:
            assert (answer.get(plan["question"]) == "counted") == (plan is must_count)
        assert (answer.get("end") == "ok") == (exit_marker is None)
        if exit_marker:
            assert answer[exit_marker] == "QuotaMet"


@pytest.mark.parametrize("count", ["Yes", "No"])
def test_mixed_matching_counters_obey_automatic_exit_policy(count):
    data = mixed(limit=0, count=count)
    data["SurveyElements"][-1]["Payload"]["Logic"] = deepcopy(
        data["SurveyElements"][-2]["Payload"]["Logic"]
    )
    result = import_qsf(data, allocation_scope="overlap")
    assert not result.diagnostics
    answer = run(result.survey, [("1", "Woman", "")])[0].answer
    assert answer[result.quotas[1]["exit_question"]] == "QuotaMet"
    for plan in result.quotas:
        assert not answer.get(plan["question"])
        if count == "Yes":
            assert answer[plan["exit_records"][0]["question"]] == "counted"
        else:
            assert plan["exit_records"] == []


def test_mixed_invalid_action_does_not_apply_partial_counts():
    data = mixed()
    data["SurveyElements"][-2]["Payload"]["ActionInfo"] = {
        "Type": "BooleanExpression",
        "0": {
            "Type": "If",
            "0": {
                "Type": "Expression",
                "LogicType": "QuotaAction",
                "ActionType": "EndCurrentSurvey",
            },
        },
    }
    result = import_qsf(data, allocation_scope="invalid")
    assert any(d.feature == "Quota" for d in result.diagnostics)
    assert not result.survey._state_before_writes


def test_automatic_action_and_flow_read_share_a_counter():
    data = quota_survey()
    data["SurveyElements"][-1]["Payload"].update(
        QuotaAction="EndCurrentSurvey", EndSurveyOptions={"CountQuotas": "No"}
    )
    result = import_qsf(data, allocation_scope="shared")
    assert not result.diagnostics
    (plan,) = result.quotas
    manual, auto = plan["checks"]
    assert manual["flow_id"] == "FL_check"
    assert auto["after"] == "gender"
    assert result.survey.question_names.index(
        auto["question"]
    ) < result.survey.question_names.index(manual["question"])
    first, second = [
        run(result.survey, [(rid, "Woman", "")])[0].answer for rid in ("1", "2")
    ]
    assert first[auto["question"]] == first[manual["question"]] == "open"
    assert first[plan["question"]] == "counted"
    assert second[auto["question"]] == "met"
    assert second[plan["exit_question"]] == "QuotaMet"
    assert not second.get(manual["question"]) and not second.get(plan["question"])


def gated_data():
    data = mixed()
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    intro, _, main = root["Flow"]
    root["Flow"] = [
        intro,
        {
            "FlowID": "FL_stage",
            "Type": "EmbeddedData",
            "EmbeddedData": [{"Type": "Custom", "Field": "finished", "Value": "yes"}],
        },
        main,
    ]
    passive, direct = [e["Payload"] for e in data["SurveyElements"][-2:]]
    term = {
        "Type": "Expression",
        "LogicType": "EmbeddedField",
        "LeftOperand": "finished",
        "Operator": "EqualTo",
        "RightOperand": "yes",
    }
    group = passive["Logic"]["0"]
    group["1"] = dict(
        group["0"], ChoiceLocator="q://QIDgender/SelectableChoice/2", Conjunction="Or"
    )
    passive["Logic"]["1"] = {"Type": "AndIf", "0": term}
    direct["Logic"]["0"]["0"] = term
    direct["Occurrences"] = 2
    return data


def test_later_required_field_gates_the_whole_disjunction(tmp_path):
    data = gated_data()
    report = import_qsf(data, allocation_scope="milestone")
    assert not report.diagnostics
    passive, direct = report.quotas
    for plan in report.quotas:
        assert plan["checks"][0]["after"] == "qsf_finished"
    assert "exit_question" not in passive
    path = tmp_path / "gate.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    first, second, third = [
        run(survey, [(rid, choice, "")])[0].answer
        for rid, choice in (("1", "Man"), ("2", "Woman"), ("3", "Man"))
    ]
    # The passive quota is already full on the second visit. It cannot end the survey.
    assert first[passive["question"]] == second[passive["question"]] == "counted"
    assert second[passive["checks"][0]["question"]] == "met"
    assert first["end"] == second["end"] == "ok"
    assert third[direct["exit_question"]] == "QuotaMet"
    assert not third.get("end") and not any(
        third.get(p["question"]) for p in report.quotas
    )


@pytest.mark.parametrize(
    "change", ["earlier_match", "duplicate_write", "missing_field"]
)
def test_ambiguous_quota_timing_has_no_writes(change):
    data = gated_data()
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    if change == "earlier_match":
        data["SurveyElements"][-2]["Payload"]["Logic"]["1"]["Type"] = "ElseIf"
    elif change == "duplicate_write":
        root["Flow"].append(dict(root["Flow"][1], FlowID="FL_later"))
    else:
        root["Flow"].pop(1)
    result = import_qsf(data, allocation_scope="ambiguous")
    assert any(d.feature == "Quota" for d in result.diagnostics)
    assert not result.survey._state_before_writes


def test_mixed_quota_cli_retains_check_types_and_rehearses_guide(tmp_path, monkeypatch):
    import json
    import runpy
    from click.testing import CliRunner
    from edsl.__main__ import app

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    def invoke(*args):
        reply = runner.invoke(app, args)
        assert reply.exit_code == 0, reply.output
        return json.loads(reply.output)["data"]

    (tmp_path / "input.qsf").write_text(json.dumps(mixed()))
    data = invoke(
        "surveys",
        "import-qsf",
        "input.qsf",
        "--allocation-scope",
        "wave",
        "--output",
        "mixed.ep",
        "--strict",
    )
    passive, active = data["completion_quotas"]
    assert passive["source_public_dashboard"] and active["source_public_dashboard"]
    assert "exit_question" in active and "exit_question" not in passive
    assert {c.get("flow_id") for c in passive["checks"]} == {"FL_check", None}
    command = data["mixed_quota_guide"]
    hits = invoke(
        "skills", "search", "combine automatic and branching quotas", "--snippets"
    )
    assert hits["results"][0]["snippet"]["show_command"] == command
    content = invoke(*command.split()[1:], "--json")["files"][0]["content"]
    (tmp_path / "demo.py").write_text(content.split("```python\n")[1].split("```")[0])
    runpy.run_path("demo.py")
    counters = invoke("surveys", "show", "reviews.ep")["completion_quotas"]
    assert {q for c in counters for q in c["record_questions"]} == {
        "total_receipt",
        "east_receipt",
    }


def entry_screen(sample=2):
    from tests.surveys.test_qsf_native_randomization import randomizer

    data = automatic(0)
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    blocks = [dict(Type="Block", ID=f"BL_{i}", FlowID=f"FL_{i}") for i in (1, 2)]
    root["Flow"].insert(1, randomizer(blocks, SubSet=sample))
    locator = "q://QIDcontrol/ChoiceTextEntryValue"
    data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"] = dict(
        Type="Expression", LogicType="Question", QuestionID="QIDcontrol",
        Operator="NotEmpty", ChoiceLocator=locator, LeftOperand=locator,
    )
    return data


def test_automatic_entry_moves_with_its_page(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    data = entry_screen()
    result = import_qsf(data, allocation_scope="entry")
    assert not result.diagnostics
    plan, = result.quotas
    check, = plan["checks"]
    moving = plan["moving_check"]
    assert moving["steps"] == [
        check["question"], plan["exit_records"][0]["question"], plan["exit_question"]
    ]
    src, out = tmp_path / "input.qsf", tmp_path / "buyers.ep"
    src.write_text(json.dumps(data))
    reply = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(src), "--allocation-scope", "entry",
        "--output", str(out), "--strict",
    ])
    assert reply.exit_code == 0, reply.output
    summary = json.loads(reply.output)["data"]
    assert summary["completion_quotas"][0]["moving_check"] == moving
    assert summary["moving_quota_guide"].endswith("/moving-quotas.md")
    assert summary["moving_quota_guide"] in summary["randomization_guides"]
    survey = Survey.git.load(out, sync_coop=False)
    orders = {tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(24)}
    assert len(orders) == 2
    for order in orders:
        start = order.index("control") + 1
        assert list(order[start:start + len(moving["steps"])]) == moving["steps"]
        assert order[-1] == plan["question"]
    answer = run(survey, [("1", "Woman", "")])[0].answer
    assert answer[plan["exit_question"]] == "QuotaMet"
    assert not answer.get("end") and not answer.get(plan["question"])


@pytest.mark.parametrize("sample", [1, 2])
def test_no_moving_check_for_sample_or_mismatched_locator(sample):
    data = entry_screen(sample)
    if sample == 2:
        term = data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"]
        term["ChoiceLocator"] = "q://QIDtreatment/ChoiceTextEntryValue"
    result = import_qsf(data, allocation_scope="entry")
    assert result.diagnostics and not result.survey._state_before_writes


def test_displayed_question_on_fixed_page_can_stop():
    data = entry_screen()
    flow = next(e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL")
    flow[1] = flow[1]["Flow"][0]
    term = data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"]
    term.update(Operator="Displayed", LeftOperand="q://QIDcontrol/ChoiceDisplayed")
    result = import_qsf(data, allocation_scope="shown")
    assert not result.diagnostics
    plan, = result.quotas
    assert plan["checks"][0]["after"] == "control"
    answer = run(result.survey, [("1", "Woman", "")])[0].answer
    assert answer[plan["exit_question"]] == "QuotaMet" and not answer.get("end")


@pytest.mark.parametrize("overlap", [True, False])
def test_different_automatic_messages_need_exclusive_matches(overlap):
    data = automatic(0, CountQuotas="No")
    group, first = data["SurveyElements"][-2:]
    extra = deepcopy(first)
    extra["PrimaryAttribute"] = extra["Payload"]["ID"] = "QO_B"
    group["Payload"]["Quotas"].append("QO_B")
    data["SurveyElements"].append(extra)
    if not overlap:
        extra["Payload"]["Logic"]["0"]["0"]["ChoiceLocator"] = "q://QIDgender/SelectableChoice/2"
    extra["Payload"]["EndSurveyOptions"].update(
        SurveyTermination="DisplayMessage", EOSMessageLibrary="lib", EOSMessage="msg"
    )
    result = import_qsf(data, allocation_scope="separate", completion_messages={"lib": {"msg": "Full."}})
    if overlap:
        assert result.diagnostics and not result.survey._state_before_writes
        return
    assert not result.diagnostics
    assert result.flow_endings[1]["completion_text"] == "Full."
    for i, option in enumerate(("Woman", "Man")):
        answer = run(result.survey, [(str(i), option, "")])[0].answer
        assert answer[result.quotas[i]["exit_question"]] == "QuotaMet"
        assert not answer.get(result.quotas[1 - i]["exit_question"])
        assert not answer.get("end")


def visit_screen(limit=1):
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = entry_screen()
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    root["Flow"][1:2] = [
        branch("QIDgender", i, [dict(Type="Block", ID="BL_1", FlowID=f"FL_v{i}")], f"FL_b{i}")
        for i in (1, 2)
    ]
    data["SurveyElements"][-1]["Payload"]["Occurrences"] = limit
    return data


@pytest.mark.parametrize("first, second", [("Woman", "Man"), ("Man", "Woman")])
def test_not_empty_quota_uses_the_reached_visit(first, second):
    report = import_qsf(visit_screen(), allocation_scope="visits")
    assert not report.diagnostics
    plan, = report.quotas
    survey = Survey.from_dict(report.survey.to_dict())
    checks = plan["checks"]
    assert [x["after"] for x in checks] == ["control", "control_2"]
    assert [r["exit_question"] for r in plan["exit_records"]] == [c["exit_question"] for c in checks]
    a = run(survey, [("first", first, "")])[0].answer
    assert a[plan["question"]] == "counted" and a["end"] == "ok"
    b = run(survey, [("second", second, "")])[0].answer
    reached = int(second == "Man")
    assert b[checks[reached]["question"]] == "met"
    assert b[checks[reached]["exit_question"]] == "QuotaMet"
    assert b[plan["exit_records"][reached]["question"]] == "counted"
    assert not b.get(checks[1 - reached]["question"]) and not b.get("end")
    c = run(survey, [("third", "Nonbinary", "")])[0].answer
    assert c["end"] == "ok" and not c.get(plan["question"])


def test_visit_check_rejects_unknown_locator():
    data = visit_screen()
    data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"]["LeftOperand"] += "/2"
    result = import_qsf(data, allocation_scope="wrong")
    assert any(d.feature == "Quota" for d in result.diagnostics)
    assert not result.survey._state_before_writes


def with_unplaced_counter(limit, locator, op):
    data = automatic(1, CountQuotas="No")
    group, active = data["SurveyElements"][-2:]
    inactive = deepcopy(active)
    inactive["PrimaryAttribute"] = inactive["Payload"]["ID"] = "QO_old"
    inactive["Payload"].update(Occurrences=limit, Count=0)
    term = inactive["Payload"]["Logic"]["0"]["0"]
    term.update(QuestionID="QIDcontrol", Operator=op, ChoiceLocator="q://QIDcontrol/" + locator)
    if op == "GreaterThanOrEqual":
        term["RightOperand"] = "18"
    group["Payload"]["Quotas"].append("QO_old")
    data["SurveyElements"].append(inactive)
    return data


@pytest.mark.parametrize("limit,locator,op", [
    (0, "SelectableChoice/1", "Selected"), (2, "SelectableAnswer/12", "Selected"),
    (2, "ChoiceTextEntryValue", "GreaterThanOrEqual"),
])
def test_only_reachable_automatic_counter_runs_in_mixed_group(limit, locator, op):
    data = with_unplaced_counter(limit, locator, op)
    result = import_qsf(data, allocation_scope="mixed")
    assert not any(d.feature == "Quota" for d in result.diagnostics)
    dormant, = result.inactive_quotas
    assert dormant["unplaced_qids"] == ["QIDcontrol"] and dormant["limit"] == limit
    plan, = result.quotas
    assert plan["quota_id"] == "QO_A"
    saved = Survey.from_dict(result.survey.to_dict())
    first, second = [run(saved, [(rid, "Woman", "")])[0].answer for rid in ("1", "2")]
    assert first[plan["question"]] == "counted"
    assert second[plan["exit_question"]] == "QuotaMet" and not second.get("end")


@pytest.mark.parametrize("change", ["zero bound", "conflicting locator", "positive count", "open flow", "alternative"])
def test_absence_proof_never_silently_drops_a_possible_counter(change):
    data = with_unplaced_counter(2, "ChoiceTextEntryValue", "GreaterThanOrEqual")
    group = data["SurveyElements"][-1]["Payload"]["Logic"]["0"]
    if change == "zero bound":
        group["0"]["RightOperand"] = "0"
    elif change == "conflicting locator":
        group["0"]["QuestionIDFromLocator"] = "QIDgender"
    elif change == "positive count":
        data["SurveyElements"][-1]["Payload"]["Count"] = 1
    elif change == "open flow":
        next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")["Flow"].append(
            dict(Type="WebService", FlowID="later")
        )
    else:
        group["1"] = dict(data["SurveyElements"][-2]["Payload"]["Logic"]["0"]["0"], Conjunction="Or")
    result = import_qsf(data, allocation_scope="mixed")
    assert not result.inactive_quotas
    assert any(d.feature == "Quota" for d in result.diagnostics)
    assert not result.survey._state_before_writes


def test_passive_counter_obeys_excluded_screen_without_becoming_an_automatic_exit():
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = automatic(1)
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    root["Flow"].insert(1, branch("QIDgender", 2, [dict(
        Type="EndSurvey", FlowID="exclude", EndingType="Advanced",
        Options=dict(Advanced="true", CountQuotas="No", IgnoreResponse="Yes",
                     AnonymizeResponse="Yes", ResponseFlag="Screened"),
    )], "screen"))
    counter = data["SurveyElements"][-1]["Payload"]
    counter["QuotaAction"] = "ForBranching"
    counter["Logic"]["0"]["0"].update(
        Operator="Displayed", ChoiceLocator="q://QIDgender/DisplayableQuestion/1",
        LeftOperand="q://QIDgender/QuestionDisplayed",
    )
    result = import_qsf(data, allocation_scope="passive")
    plan, = result.quotas
    screen, = result.flow_endings
    assert screen["discard_response"] and plan["excluded_endings"] == ["exclude"]
    assert "exit_question" not in plan
    survey = Survey.from_dict(result.survey.to_dict())
    validate_humanize_schema(survey, result.humanize_schema)
    denied, first, second = [
        run(survey, [(rid, label, "")])[0].answer
        for rid, label in (("a", "Man"), ("b", "Woman"), ("c", "Woman"))
    ]
    assert denied[screen["question"]] == "Screened" and not denied.get(plan["question"])
    assert first[plan["checks"][0]["question"]] == "open" and first[plan["question"]] == "counted"
    assert second[plan["checks"][0]["question"]] == "met" and second["end"] == "ok"


@pytest.mark.parametrize("same", [True, False])
def test_direct_skip_preserves_counts_only_for_the_same_terminal_message(same):
    data = automatic()
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    blocks[1]["BlockElements"][0]["SkipLogic"] = [dict(
        SkipLogicID=1, Condition="NotEmpty", SkipToDestination="ENDOFSURVEY",
        ChoiceLocator="q://QIDcontrol/ChoiceTextEntryValue",
    )]
    root["Flow"].insert(1, dict(Type="Block", ID="BL_1", FlowID="FL_1"))
    options = dict(SurveyTermination="DisplayMessage", EOSMessageLibrary="library", EOSMessage="finish")
    root["Flow"].append(dict(
        Type="EndSurvey", FlowID="final", EndingType="Advanced",
        Options=dict(options, Advanced="true", EOSMessage="finish" if same else "different"),
    ))
    data["SurveyElements"].append(dict(Element="SO", Payload=options))
    report = import_qsf(data, allocation_scope="skip", completion_messages={"library": {"finish": "Thanks!"}})
    if not same:
        assert any(d.feature == "Quota" for d in report.diagnostics)
        assert not report.survey._state_before_writes
        return
    plan, = report.quotas
    for rid, gender, expected in [("1", "Man", None), ("2", "Woman", "counted")]:
        answers = run(report.survey, [(rid, gender, "")])[0].answer
        assert not answers.get("end") and answers.get(plan["question"]) == expected


@pytest.mark.parametrize("named", [True, False])
def test_numeric_jump_runs_other_qualifying_answers_first(named):
    data = automatic(1, CountQuotas="No")
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    age = data["SurveyElements"][1]["Payload"]
    age.update(DataExportTag="age", Validation={"Settings": {
        "Type": "ContentType", "ContentType": "ValidNumber", "ForceResponse": "ON",
        "ValidNumber": {"Min": "0", "Max": "110", "NumDecimals": "0"},
    }})
    blocks[0]["BlockElements"].extend([
        dict(Type="Question", QuestionID="QIDcontrol", SkipLogic=[dict(
            SkipLogicID=1, Condition="LessThan", Value="18",
            SkipToDestination="QIDend" if named else "ENDOFBLOCK",
            ChoiceLocator="q://QIDcontrol/ChoiceTextEntryValue",
        )]),
        dict(Type="Page Break"), dict(Type="Question", QuestionID="QIDtreatment"),
    ])
    if named:
        flow = next(e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL")
        flow.pop()
        blocks[0]["BlockElements"].extend([dict(Type="Page Break"), dict(Type="Question", QuestionID="QIDend")])
    report = import_qsf(data, allocation_scope="age")
    plan, = report.quotas
    jump, = report.skips
    assert jump["after_check"] and jump["status"] == "compiled"
    saved = Survey.from_dict(report.survey.to_dict())
    for rid, gender, value, visits in [
        ("a", "Man", 18, True), ("b", "Woman", 17, False), ("c", "Woman", 17, False),
    ]:
        answers = run(saved, [(rid, gender, value)])[0].answer
        assert bool(answers.get("treatment")) == visits
        assert bool(answers.get("end")) == (rid != "c")
        assert bool(answers.get(plan["exit_question"])) == (rid == "c")
        assert bool(answers.get(plan["question"])) == (rid == "b")


def page_exit_survey(join="Or", *, condition="Selected", choice=1):
    data = automatic(1, CountQuotas="No")
    elements = data["SurveyElements"]
    blocks = next(e["Payload"] for e in elements if e["Element"] == "BL")
    age = elements[1]["Payload"]
    age.update(DataExportTag="age", Validation={"Settings": {
        "Type": "ContentType", "ContentType": "ValidNumber", "ForceResponse": "ON",
        "ValidNumber": {"Min": "0", "Max": "110"},
    }})
    screen = blocks[0]["BlockElements"]
    screen[0]["SkipLogic"] = [dict(
        SkipLogicID=1, Condition=condition, SkipToDestination="ENDOFBLOCK",
        ChoiceLocator=f"q://QIDgender/SelectableChoice/{choice}",
    )]
    screen.extend([dict(Type="Page Break"), dict(Type="Question", QuestionID="QIDcontrol")])
    elements[-1]["Payload"]["Logic"]["0"]["1"] = dict(
        Type="Expression", LogicType="Question", QuestionID="QIDcontrol",
        ChoiceLocator="q://QIDcontrol/ChoiceTextEntryValue", Operator="LessThanOrEqual",
        RightOperand="17", Conjuction=join,
    )
    return data


@pytest.mark.parametrize("condition, choice", [("Selected", 1), ("NotSelected", 2)])
def test_check_first_matching_page_before_skipping_unanswered_age(condition, choice):
    data = page_exit_survey(condition=condition, choice=choice)
    report = import_qsf(data, allocation_scope="two_screens")
    plan, = report.quotas
    first, second = plan["checks"]
    assert (first["after"], second["after"]) == ("gender", "age")
    jump, = report.skips
    assert jump["status"] == "compiled" and jump["after_check"]
    survey = Survey.from_dict(report.survey.to_dict())
    first_stop = first["exit_question"]
    second_stop = second["exit_question"]
    index = survey.question_names.index
    assert index(first_stop) < index(jump["after_check"]) < index("age") < index(second_stop)
    for rid, gender, age, expected in [
        ("open", "Woman", 25, "counted"), ("full", "Woman", 25, first_stop),
        ("later", "Man", 17, second_stop), ("other", "Man", 18, None),
    ]:
        answer = run(survey, [(rid, gender, age)])[0].answer
        assert (answer.get("age") is not None) == (gender == "Man")
        assert (answer.get(plan["question"]) == "counted") == (expected == "counted")
        for stop in (first_stop, second_stop):
            assert (answer.get(stop) == "QuotaMet") == (expected == stop)
        assert (answer.get("end") == "ok") == (expected in ("counted", None))


def test_two_page_and_never_stops_on_the_first_term():
    report = import_qsf(page_exit_survey("And"), allocation_scope="two_required")
    plan, = report.quotas
    check, = plan["checks"]
    assert check["after"] == "age"
    answer = run(report.survey, [("skipped", "Woman", 16)])[0].answer
    assert answer["end"] == "ok" and not answer.get("age") and not answer.get(plan["question"])


@pytest.mark.parametrize("change", [
    {"RightOperand": "${e://Field/limit}"}, {"QuestionIDFromLocator": "QIDgender"},
    {"Operator": "NotEmpty"}, {"ChoiceLocator": "q://QIDgender/ChoiceTextEntryValue"},
])
def test_unresolved_numeric_alternative_does_not_install_partial_state(change):
    data = page_exit_survey()
    data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["1"].update(change)
    report = import_qsf(data, allocation_scope="bad_age")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes
