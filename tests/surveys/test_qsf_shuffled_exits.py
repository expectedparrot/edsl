"""Moving screens must record the first reached exclusion before the stop."""

import json
from copy import deepcopy
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_entry_quotas import source
from tests.surveys.test_qsf_group_conditions import group
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_piped_writes import write
from tests.surveys.test_qsf_stratified_allocation import branch, run


def screens():
    data = instrument([["gender", "a"], ["age", "b"], ["end"]])
    elements = data["SurveyElements"]
    pages = elements[-1]["Payload"]["Flow"]
    groups = []
    for i, name in enumerate(("gender", "age")):
        item = elements[2*i]["Payload"]
        item.update(
            QuestionType="MC", Selector="SAVR", SubSelector="TX", ChoiceOrder=["1", "2"],
            Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
        )
        elements[-2]["Payload"][i]["Options"] = {
            "RandomizeQuestions": "Advanced", "Randomization": {"Advanced": {
                "FixedOrder": ["{~Randomized~}"] * 2,
                "RandomizeAll": ["QID" + name, "QID" + ("a", "b")[i]],
                "QuestionsPerPage": "0",
            }}
        }
        stop = dict(Type="EndSurvey", FlowID="exit_" + name)
        reject = branch("QID" + name, 1, [write(name, excluded="1", reason=name), stop],
                        "fail_" + name)
        reject["BranchLogic"]["0"]["0"]["Operator"] = "NotSelected"
        groups.append(group("screen_" + name, pages[i], reject))
    pages[:] = [randomizer(groups), pages[-1], write("finish", excluded="0"),
                dict(Type="EndSurvey", FlowID="complete")]
    elements.extend(source()["SurveyElements"][-2:])
    elements[-1]["Payload"]["Logic"]["0"]["0"] = dict(
        Type="Expression", LogicType="EmbeddedField", LeftOperand="excluded",
        Operator="EqualTo", RightOperand="0",
    )
    return data


def test_cli_matches_exit_values_to_their_stop(tmp_path):
    path = tmp_path / "screen.qsf"
    path.write_text(json.dumps(screens()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--allocation-scope", "screen",
        "--output", str(tmp_path / "screen.ep"),
    ])
    assert result.exit_code == 0, result.output
    writes = json.loads(result.output)["data"]["exit_writes"]
    assert [(w["branch_flow_id"], w["exit_flow_id"]) for w in writes] == [
        ("fail_gender", "exit_gender"), ("fail_age", "exit_age"),
    ]
    assert all(set(w["fields"]) == {"excluded", "reason"} for w in writes)


def test_exit_moves_with_shuffled_screen_and_only_completion_counts(tmp_path):
    data = screens()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="screen")
    assert data == original
    assert not [d for d in report.diagnostics if d.feature != "EmbeddedData"]
    quota, = report.quotas
    assert quota["exit_records"] == []
    writes = {a["branch_flow_id"]: a["fields"] for a in report.assignments
              if a.get("kind") == "exit_literal_write"}
    assert len(writes) == 2
    path = str(tmp_path / "screens.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.load(path)
    seen = set()
    for seed in range(40):
        plan = survey.draw_question_plan(order_seed=seed)
        order = tuple(q for q in plan["order"] if q in ("gender", "age"))
        if order in seen:
            continue
        seen.add(order)
        first, second = order
        with patch("edsl.runner.service.draw_question_plan", return_value=plan):
            excluded = run(survey, [(str(seed), "No", "No")])[0].answer
        assert excluded[writes["fail_" + first]["reason"]] == first
        assert excluded[writes["fail_" + first]["excluded"]] == "1"
        assert not excluded.get(second) and not excluded.get("end")
        assert not excluded.get(writes["fail_" + second]["reason"])
        assert not excluded.get(quota["question"])
    assert len(seen) == 2
    complete = run(survey, [("pass", "Yes", "Yes")])[0].answer
    assert complete["end"] == "ok" and complete[quota["question"]] == "counted"
    final, = [a["fields"]["excluded"] for a in report.assignments if a.get("flow_id") == "FL_write_finish"]
    assert complete[final] == "0" and not excluded.get(final)
    assert all(not complete.get(name) for fields in writes.values() for name in fields.values())
    full = run(survey, [("next", "Yes", "Yes")])[0].answer
    assert full[quota["checks"][0]["question"]] == "met"
    assert not full.get("gender") and not full.get("age")


@pytest.mark.parametrize("case", ["pipe", "choice_subset", "unsupported", "later_page", "conflict", "quota"])
def test_uncertain_exit_effects_block_the_permutation(case):
    data = screens()
    elements = data["SurveyElements"]
    draw = next(e["Payload"]["Flow"][0] for e in elements if e["Element"] == "FL")
    reject = draw["Flow"][0]["Flow"][1]
    assignment, exit_step = reject["Flow"]
    if case == "pipe":
        assignment["EmbeddedData"][0]["Value"] = "${e://Field/previous}"
    elif case == "choice_subset":
        layout = elements[-4]["Payload"][0]["Options"]["Randomization"]["Advanced"]
        layout.update(RandomSubSet=layout.pop("RandomizeAll"), TotalRandSubset="1",
                      FixedOrder=["{~SubSet~}"])
    elif case == "unsupported":
        exit_step.update(EndingType="Advanced", Options={"AnonymizeResponse": "Yes"})
    elif case == "quota":
        elements[-1]["Payload"]["Logic"]["0"]["0"]["LeftOperand"] = "unrelated"
    elif case == "later_page":
        reject["Flow"].insert(1, dict(Type="Block", FlowID="unexpected", ID="BL_2"))
    else:
        assignment["EmbeddedData"][0]["Field"] = "Excluded"
    report = import_qsf(data, allocation_scope="screen")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(a.get("kind") == "exit_literal_write" for a in report.assignments)


def test_reached_matching_exit_counts_once_before_later_groups():
    data = screens()
    data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"]["RightOperand"] = "1"
    report = import_qsf(data, allocation_scope="early")
    quota, = report.quotas
    assert {r["flow_id"] for r in quota["exit_records"]} == {"exit_age", "exit_gender"}
    survey = Survey.from_dict(report.survey.to_dict())
    records = [r["question"] for r in quota["exit_records"]]
    result = run(survey, [("first", "No", "No")])[0].answer
    assert [result[name] for name in records if result.get(name)] == ["counted"]
    assert not result.get("end")
    full = run(survey, [("next", "Yes", "Yes")])[0].answer
    assert full[quota["checks"][0]["question"]] == "met"


def test_unselected_screening_arm_never_excludes_a_control_respondent():
    data = screens()
    data["SurveyElements"][-1]["Payload"]["Occurrences"] = 10
    flow = next(e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL")
    control = flow.pop(1)
    flow[0] = randomizer([group("screen", flow[0]), control], "parent",
                         SubSet=1, EvenPresentation=True)
    report = import_qsf(data, allocation_scope="nested")
    assert not [d for d in report.diagnostics if d.feature != "EmbeddedData"]
    survey = Survey.from_dict(report.survey.to_dict())
    allocation, = [a for a in report.assignments if a.get("flow_id") == "parent"]
    writes = [a["fields"]["excluded"] for a in report.assignments
              if a.get("kind") == "exit_literal_write"]
    assert len(writes) == 2
    result = run(survey, [("a", "No", "No"), ("b", "No", "No")])
    by_arm = {r.answer[allocation["question"]]: r.answer for r in result}
    assert len(by_arm) == 2
    assert sum(by_arm["0"].get(name) == "1" for name in writes) == 1
    assert not any(by_arm["1"].get(name) for name in writes)
    assert by_arm["1"]["end"] == "ok"


def test_fixed_screening_code_is_saved_with_the_same_entry_quota():
    data = screens()
    flow = next(e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL")
    first, second = flow[0]["Flow"]
    flow[:2] = first["Flow"] + [randomizer([second, flow[1]])]
    report = import_qsf(data, allocation_scope="fixed")
    code, = [a["fields"]["excluded"] for a in report.assignments
             if a.get("kind") == "exit_literal_write" and a["branch_flow_id"] == "fail_gender"]
    survey = Survey.from_dict(report.survey.to_dict())
    result = run(survey, [("early", "No", "Yes")])[0].answer
    assert result[code] == "1" and not result.get("age") and not result.get("end")


def terminal_sections():
    data = instrument([["gender"], ["screen"], ["a"], ["shared"], ["b"], ["tail"]])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(
        QuestionType="MC", Selector="SAVR", SubSelector="TX", ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
    )
    flow = elements[-1]["Payload"]["Flow"]
    intro, screen, a, shared, b, tail = flow

    def section(name, *pages):
        return [write(name, treatment=name), *pages, dict(Type="EndSurvey", FlowID="end_" + name)]

    flow[:] = [
        intro, branch("QIDgender", 2, section("reject", screen), "screen_out"),
        randomizer([
            group("first", *section("one", a, shared)),
            group("second", *section("two", b, dict(shared, FlowID="repeat"))),
        ], EvenPresentation=True), tail,
    ]
    return data


def test_terminal_sections_execute_only_the_reached_code_pages_and_stop():
    data = terminal_sections()
    copy = deepcopy(data)
    report = import_qsf(data)
    assert data == copy
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    assert not survey._state_before_writes
    codes = {a["group_flow_id"] if "group_flow_id" in a else a["branch_flow_id"]: a["fields"]["treatment"]
             for a in report.assignments if a.get("kind") == "exit_literal_write"}
    stops = {e["flow_id"]: e["question"] for e in report.flow_endings}
    assert set(codes) == {"screen_out", "first", "second"}
    tested = set()
    for seed in range(40):
        plan = survey.draw_question_plan(order_seed=seed)
        order = plan["order"]
        first = order.index("a") < order.index("b")
        if first in tested:
            continue
        tested.add(first)
        key, code, page, common = (("first", "one", "a", "shared") if first
                                    else ("second", "two", "b", "shared_2"))
        start = order.index(codes[key])
        assert order[start:start+4] == [codes[key], page, common, stops["end_" + code]]
        with patch("edsl.runner.service.draw_question_plan", return_value=plan):
            passed, screened = run(survey, [("yes", "Yes", ""), ("no", "No", "")])
        for result, owner, value, shown in [
            (passed, key, code, {page, common}), (screened, "screen_out", "reject", {"screen"}),
        ]:
            answers = result.answer
            assert answers[codes[owner]] == value
            assert {name for name in codes.values() if answers.get(name)} == {codes[owner]}
            assert {name for name in stops.values() if answers.get(name)} == {stops["end_" + value]}
            assert {name for name in ("screen", "a", "b", "shared", "shared_2", "tail")
                    if answers.get(name)} == shown
    assert len(tested) == 2


@pytest.mark.parametrize("case", ["read", "write", "jump", "missing", "effect", "extra"])
def test_terminal_section_requires_an_independent_literal_and_certain_stop(case):
    data = terminal_sections()
    elements = data["SurveyElements"]
    steps = elements[-1]["Payload"]["Flow"][2]["Flow"][0]["Flow"]
    if case == "read":
        elements[2]["Payload"]["QuestionText"] = "Assigned ${e://Field/treatment}"
    elif case == "write":
        steps[0]["EmbeddedData"][0]["Value"] = "${e://Field/other}"
    elif case == "jump":
        elements[-2]["Payload"][2]["BlockElements"][0]["SkipLogic"] = [
            {"Condition": "NotEmpty", "SkipToDestination": "ENDOFSURVEY"}
        ]
    elif case == "missing":
        steps[1]["ID"] = "BL_absent"
    elif case == "effect":
        steps[-1].update(EndingType="Advanced", Options={"AnonymizeResponse": "Yes"})
    else:
        steps.append(write("after", later="ignored"))
    report = import_qsf(data)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(a.get("group_flow_id") for a in report.assignments)


def test_cli_identifies_terminal_groups_without_an_enclosing_branch(tmp_path):
    path = tmp_path / "sections.qsf"
    path.write_text(json.dumps(terminal_sections()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "sections.ep"),
    ])
    assert result.exit_code == 0, result.output
    writes = json.loads(result.output)["data"]["exit_writes"]
    assert [(w.get("group_flow_id"), w["branch_flow_id"], w["exit_flow_id"]) for w in writes] == [
        (None, "screen_out", "end_reject"), ("first", None, "end_one"), ("second", None, "end_two"),
    ]
