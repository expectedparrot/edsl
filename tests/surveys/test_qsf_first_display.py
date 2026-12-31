"""Exposure depends on prior eligible sections, even when a prompt was left blank."""

from copy import deepcopy
from itertools import permutations

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.interop.qsf import import_qsf
from edsl.surveys.question_plan import block_positions
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def library():
    data = instrument([["a", "clock", "other", "last"], ["b"], ["c"]])
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    flow[:] = [randomizer(list(flow))]
    elements[-2]["Payload"][0]["Options"] = dict(
        RandomizeQuestions="Advanced",
        Randomization={
            "Advanced": {
                "FixedOrder": ["QIDother"] + ["{~Randomized~}"] * 3,
                "RandomizeAll": ["QIDa", "QIDclock", "QIDlast"],
                "QuestionsPerPage": "2",
            }
        },
    )
    elements[1]["Payload"].update(
        QuestionType="Timing",
        Selector="PageTimer",
        Choices={"9": {"Display": "Page Submit"}},
        Configuration={},
    )
    for idx in (0, 4, 5):
        q = elements[idx]["Payload"]
        group = {"Type": "If"}
        for ref in sorted({"QIDa", "QIDb", "QIDc"} - {q["QuestionID"]}):
            group[str(len(group) - 1)] = dict(
                Type="Expression",
                LogicType="Question",
                QuestionID=ref,
                ChoiceLocator=f"q://{ref}/SelectableChoice/1",
                LeftOperand=f"q://{ref}/ChoiceDisplayed/1",
                Operator="NotDisplayed",
                **({"Conjunction": "And"} if len(group) > 1 else {}),
            )
        q.update(
            QuestionType="MC",
            Selector="SAVR",
            ChoiceOrder=["1", "2"],
            Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
            DisplayLogic={"Type": "BooleanExpression", "0": group},
        )
    return data


def test_deduplicate_by_position_and_keep_the_timer_slot(tmp_path):
    data = library()
    before = deepcopy(data)
    report = import_qsf(data)
    assert data == before
    (exposure,) = [
        p for p in report.assignments if p.get("kind") == "first_eligible_display"
    ]
    path = str(tmp_path / "library.ep")
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)
    slot = report.page_timers[0]["timer"]["slot_question"]
    orders, targets = set(), set()
    for seed in range(50):
        plan = survey.draw_question_plan(order_seed=seed)
        positions = block_positions(plan["block_order"])
        answers = {
            name
            + ".answer": survey[name].answer_question_directly(
                {"run": {"block_positions": positions}}
            )["answer"]
            for name in exposure["positions"].values()
        }
        order = tuple(q for q in plan["order"] if q in ("a", "b", "c"))
        orders.add(order)
        visible = [
            q
            for q in (*order, slot)
            if not survey.rule_collection.skip_question_before_running(
                survey.question_names.index(q), answers
            )
        ]
        assert visible == [order[0]]
        targets.add(survey.question_page_indices(plan["order"])[slot])
    assert orders == set(permutations("abc"))
    assert len(targets) == 3


@pytest.mark.parametrize(
    "change", ["or", "partial", "bad_id", "mixed", "timed", "unmapped"]
)
def test_never_infer_first_exposure_from_unresolved_inputs(change):
    data = library()
    elements = data["SurveyElements"]
    q = elements[0]["Payload"]
    if change == "or":
        q["DisplayLogic"]["0"]["1"]["Conjunction"] = "Or"
    if change == "partial":
        elements[-1]["Payload"]["Flow"][0]["SubSet"] = 2
    if change == "bad_id":
        q["DisplayLogic"]["0"]["0"]["ChoiceLocator"] += "/1"
    if change == "mixed":
        del q["DisplayLogic"]["0"]["1"]
    if change == "timed":
        elements[1]["Payload"]["Configuration"]["ShowTimer"] = True
    if change == "unmapped":
        elements[3]["Payload"]["QuestionType"] = "Unknown"
    report = import_qsf(data)
    assert not any(
        p.get("kind") == "first_eligible_display" for p in report.assignments
    )
    assert not any(
        "run.block_positions" in q.question_text for q in report.survey.questions
    )
    assert any(d.feature in ("DisplayLogic", "Randomizer") for d in report.diagnostics)


@pytest.mark.parametrize("case", ["missing", "wrong_group", "overlap", "deadline"])
def test_slot_must_be_in_an_exclusive_passive_pool(case):
    report = import_qsf(library())
    schema = report.humanize_schema
    timers = schema["survey"]["page_timers"]
    timer = timers[0]
    (pool,) = [
        p["questions"] for p in report.assignments if p.get("kind") == "question_order"
    ]
    (other,) = [
        key
        for key, (a, b) in report.survey.question_groups.items()
        if key != timer["page"]["group"]
        and set(report.survey.question_names[a : b + 1]).intersection(pool)
    ]
    if case == "missing":
        timer["slot_question"] = "no_such_slot"
    if case == "wrong_group":
        timer["page"] = {"group": other}
    if case == "overlap":
        timers.append({"key": "conflict", "page": {"group": other}})
    if case == "deadline":
        timer["min_seconds"] = 4
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(report.survey, schema)


def test_gate_before_shuffle_can_hide_the_earliest_candidate():
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = library()
    elements = data["SurveyElements"]
    root = elements[-1]["Payload"]["Flow"]
    outer = root[0]
    gate = deepcopy(elements[0])
    gate["PrimaryAttribute"] = "QIDenable"
    gate["Payload"].pop("DisplayLogic")
    gate["Payload"].update(QuestionID="QIDenable", DataExportTag="enable")
    elements.insert(0, gate)
    elements[-2]["Payload"].append(
        {
            "ID": "BL_check",
            "BlockElements": [{"Type": "Question", "QuestionID": "QIDenable"}],
        }
    )
    root.insert(0, {"Type": "Block", "ID": "BL_check", "FlowID": "FL_check"})
    outer["Flow"][0] = branch("QIDenable", 1, [outer["Flow"][0]], "FL_gate")
    report = import_qsf(data)
    survey = report.survey
    (exposure,) = [
        p for p in report.assignments if p.get("kind") == "first_eligible_display"
    ]
    for seed in range(10):
        plan = survey.draw_question_plan(order_seed=seed)
        positions = block_positions(plan["block_order"])
        answers = {"enable.answer": "No"}
        for name in exposure["positions"].values():
            index = survey.question_names.index(name)
            if not survey.rule_collection.skip_question_before_running(index, answers):
                answers[name + ".answer"] = survey[name].answer_question_directly(
                    {"run": {"block_positions": positions}}
                )["answer"]
        assert len(answers) == 3
        expected = next(name for name in plan["order"] if name in ("b", "c"))
        assert [
            name
            for name in ("a", "b", "c")
            if not survey.rule_collection.skip_question_before_running(
                survey.question_names.index(name), answers
            )
        ] == [expected]
