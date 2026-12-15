"""A later draw can fill or replace values assigned at an earlier step."""

from collections import Counter
from copy import deepcopy

import pytest

from edsl import Agent, Model, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_default_treatment import source
from tests.surveys.test_qsf_native_randomization import randomizer
from tests.surveys.test_qsf_piped_writes import write


def staged(even=True):
    data = source(even)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    gate = flow[1]["BranchLogic"]["0"]["0"]
    gate.update(LeftOperand="second", Operator="EqualTo", RightOperand="yes")
    flow.insert(
        0,
        randomizer(
            [write(0, cond="1", label="Fixed", second="no"), write(1, second="yes")],
            "FL_initial",
            SubSet=1,
            EvenPresentation=True,
        ),
    )
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "Before ${e://Field/label}"
    data["SurveyElements"][1]["Payload"]["QuestionText"] = "After ${e://Field/label}"
    return data, flow


@pytest.mark.parametrize("even", [True, False])
def test_only_eligible_respondents_draw_and_later_pages_read_latest_value(
    even, tmp_path
):
    data, _ = staged(even)
    report = import_qsf(data, allocation_scope=str(tmp_path))
    assert not report.diagnostics
    assert report.scenario_list_method == "balanced"
    first, later = report.assignments
    assert first["fields"]["cond"] != later["fields"]["cond"]
    path = str(tmp_path / "staged.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    allocation = later["question"] if even else later["draw"]
    taken = Counter()
    for i in range(6):
        scenario = report.scenario_list[i % 2]
        (result,) = (
            survey.by(scenario)
            .by(Agent(traits={"respondent_id": f"respondent-{i}"}))
            .by(Model("test", canned_response="ok"))
            .run(
                cache=False,
                disable_remote_inference=True,
                disable_remote_cache=True,
                progress_bar=False,
                stop_on_exceptions=True,
            )
        )
        choice = result.answer.get(allocation)
        assert result.answer[first["fields"]["label"]] == scenario.get("label", "")
        if i % 2:
            assert choice is not None
            index = int(choice) if even else int(2 * choice)
            taken[index] += 1
            expected = [("1", "Control"), ("2", "Active")][index]
        else:
            assert choice is None
            expected = ("1", "Fixed")
        for key, value in zip(("cond", "label"), expected):
            assert result.answer[later["fields"][key]] == value
        assert bool(result.answer.get("control")) == (expected[0] == "1")
        assert bool(result.answer.get("active")) == (expected[0] == "2")
        if expected[0] == "1":
            assert (
                f"After {expected[1]}" in result["prompt"]["control_user_prompt"].text
            )
    if even:
        assert sorted(taken.values()) == [1, 2]


@pytest.mark.parametrize("even", [True, False])
def test_partial_overwrite_keeps_prior_answer_on_omitted_arm(even):
    data, flow = staged(even)
    followup = flow[2]["Flow"][0]
    flow[2:] = [followup]
    followup["Flow"][0] = write(2, label="Updated")
    report = import_qsf(data, allocation_scope="stage")
    assert not report.diagnostics
    first, later = report.assignments
    survey = Survey.from_dict(report.survey.to_dict())
    for row in report.scenario_list:
        context = {"scenario": row}
        old = first["fields"]["cond"]
        context[old] = survey[old].answer_question_directly(context)
        for index in (0, 1):
            context[later.get("question") or later["draw"]] = {
                "answer": str(index) if even else index * 0.5
            }
            output = survey[later["fields"]["cond"]].answer_question_directly(context)
            assert output["answer"] == ("2" if index else row.get("cond", ""))


@pytest.mark.parametrize("issue", ["unknown", "extra", "unresolved", "shuffle"])
def test_unsupported_writer_or_guard_cannot_leave_stale_routes(issue):
    data, flow = staged()
    if issue == "unknown":
        flow.insert(2, {"Type": "WebService", "FlowID": "FL_opaque"})
    elif issue == "extra":
        flow.append(write(3, cond="3"))
    elif issue == "unresolved":
        flow[2]["BranchLogic"]["0"]["0"]["LeftOperand"] = "missing"
        # A later declaration rules out a contact-list input at entry.
        flow.append(write("late", missing="yes"))
    else:
        flow[:3] = [randomizer(deepcopy(flow[:3]), "FL_shuffled")]
    report = import_qsf(data, allocation_scope="stage")
    assert any(
        d.feature == "BranchLogic" and d.source_id == "FL_path1"
        for d in report.diagnostics
    )


@pytest.mark.parametrize("case", ["later_default", "unknown_writer", "hidden_default"])
def test_pick_one_cannot_assume_a_default_with_unresolved_writers(case):
    data, flow = staged()
    default = write("base", label="Fixed", cond="0")
    flow[0] = default
    draw = flow[2]["Flow"][0]
    flow[2] = draw
    if case == "later_default":
        flow.append(flow.pop(0))
    elif case == "unknown_writer":
        flow.append(write("later", label="${e://Field/missing}"))
    else:
        default["EmbeddedData"][0]["DataVisibility"] = ["Private"]
    result = import_qsf(data, allocation_scope="test")
    assert any(d.feature == "Randomizer" for d in result.diagnostics)


def grouped_fields(*, incoming=False):
    from tests.surveys.test_qsf_stratified_allocation import source, branch

    data = source(nested=True)
    root = data["SurveyElements"][-1]["Payload"]
    first, *_, last = root["Flow"]
    data["SurveyElements"][4]["Payload"]["QuestionText"] = "Message: ${e://Field/message}"

    def sequence(i, word, qid, choice):
        initial = write(i, **({"title_extra": "unrelated"} if incoming and i == 1 else {"title": word}))
        if i == 2:
            initial = randomizer([initial], "FL_one", SubSet=1, EvenPresentation=True)
        rows = [write(10 * i + j, message=f"{i}-{j} ${{e://Field/title}}") for j in (1, 2)]
        draw = randomizer(rows, f"FL_draw_{i}", SubSet=1 if incoming or i == 1 else 2, EvenPresentation=True)
        group = dict(Type="Group", Description="Fields", FlowID=f"FL_group_{i}", Flow=[initial, draw])
        return branch(qid, choice, [group], f"FL_path_{i}")

    root["Flow"] = [
        first, sequence(1, "A", "QIDgender", 1), sequence(2, "B", "QIDage", 2), last
    ]
    return data


def test_branch_sequences_apply_writes_in_order_and_keep_prior_when_skipped(tmp_path):
    from tests.surveys.test_qsf_stratified_allocation import run

    data = grouped_fields()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope=str(tmp_path))
    assert data == original and not report.diagnostics
    gate, draw, update, shuffle = report.assignments
    assert gate["branch_flow_id"] == "FL_path_1" and update["branch_flow_id"] == "FL_path_2"
    assert draw["field_inputs"] == gate["fields"]
    assert shuffle["field_inputs"] == update["fields"]
    assert shuffle["fallback_fields"] == draw["fields"]
    survey = Survey.from_dict(report.survey.to_dict())
    assert shuffle["fields"]["message"] + ".answer" in survey["end"].question_text
    profiles = [("a", "Woman", "Younger"), ("b", "Man", "Older"),
                ("both", "Woman", "Older"), ("neither", "Man", "Younger")]
    results = run(survey, profiles)
    for result in results:
        rid = result.agent.traits["respondent_id"]
        answers = result.answer
        value = answers[shuffle["fields"]["message"]]
        if rid in ("both", "b"):
            final = answers[shuffle["write_order"]].split("|")[-1]
            assert value == f"2-{final[-1]} B"
        else:
            assert not answers.get(shuffle["write_order"])
            assert value == (answers[draw["fields"]["message"]] if rid == "a" else "")
            if rid == "a":
                assert value in ("1-1 A", "1-2 A")


def test_early_input_is_not_a_later_assignment_or_a_nearby_spelling(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    path = tmp_path / "branch.qsf"
    path.write_text(json.dumps(grouped_fields(incoming=True)))
    dest = tmp_path / "branch.ep"
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(dest), "--allocation-scope", "study",
    ])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)["data"]
    entry, = summary["pre_branch_inputs"]
    assert entry["replaced_by"] == {"title": "FL_write_2"}
    first, second = summary["allocations"]
    assert first["field_inputs"] == entry["fields"]
    assert second["field_inputs"] != entry["fields"]
    survey = Survey.load(str(dest))
    for scenario, expected in [({}, ""), ({"title": "007 {{ verbatim }}"}, "007 {{ verbatim }}")]:
        reader = entry["fields"]["title"]
        context = {reader: survey[reader].answer_question_directly({"scenario": scenario}),
                   first["question"]: {"answer": "0"}}
        message = first["fields"]["message"]
        context[message] = survey[message].answer_question_directly(context)
        assert context[message]["answer"] == "1-1 " + expected
        final = survey[second["fields"]["message"]]
        assert final.answer_question_directly(context) == context[message]
    assert "| verbatim" in survey["end"].question_text


@pytest.mark.parametrize("issue", ["unknown", "case_collision", "hidden", "opaque_group"])
def test_early_draw_needs_an_unambiguous_later_declaration(issue):
    data = grouped_fields(incoming=True)
    children = data["SurveyElements"][-1]["Payload"]["Flow"]
    second = children[2]["Flow"][0]
    write_row = second["Flow"][0]["Flow"][0]["EmbeddedData"][0]
    if issue == "unknown":
        write_row["Field"] = "description"
    elif issue == "case_collision":
        children.append(write(4, TITLE="other"))
    elif issue == "hidden":
        write_row["DataVisibility"] = ["Private"]
    else:
        second["CustomOptions"] = True
    report = import_qsf(data, allocation_scope="study")
    assert not any(a.get("kind") == "pre_branch_scenario_input" for a in report.assignments)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


def test_conditional_shuffle_and_literal_share_one_dotted_source_label():
    from tests.surveys.test_qsf_stratified_allocation import source, branch, run

    data = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    label = "item.rate"
    rows = [write(i, **{label: str(i)}) for i in (1, 2, 3)]
    draw = randomizer(rows, "FL_shuffle", SubSet=3, EvenPresentation=True)
    flow[1:-1] = [
        branch("QIDgender", 1, [draw], "FL_shuffled"),
        branch("QIDgender", 2, [write(4, **{label: "unknown"})], "FL_static"),
    ]
    data["SurveyElements"][3]["Payload"]["QuestionText"] = "Value ${e://Field/item.rate}"
    report = import_qsf(data)
    shuffle, update = report.assignments
    assert shuffle["kind"] == "shuffled_field_writes"
    assert update["kind"] == "conditional_literal_write"
    saved = Survey.from_dict(report.survey.to_dict())
    final = update["fields"][label]
    assert final + ".answer" in saved["end"].question_text
    profiles = [("draw", "Woman", "Younger"), ("literal", "Man", "Older"), ("none", "Nonbinary", "Older")]
    results = run(saved, profiles)
    for result in results:
        rid = result.agent.traits["respondent_id"]
        order = result.answer.get(shuffle["write_order"])
        if rid == "draw":
            assert set(order.split("|")) == set(shuffle["writes"])
            assert result.answer[final] == shuffle["writes"][order.split("|")[-1]][label]
        else:
            assert not order
            assert result.answer[final] == ("unknown" if rid == "literal" else "")
