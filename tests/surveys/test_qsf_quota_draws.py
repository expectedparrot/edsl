"""Quota reads filter candidate arms. Completions and reservations are separate."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_piped_writes import write
from tests.surveys.test_qsf_stratified_allocation import run


def expression(term):
    return {"Type": "BooleanExpression", "0": {"Type": "If", "0": term}}


def quota_draw(*, trailing=False, action="EndCurrentSurvey", limits=(1, 1)):
    data = instrument([["intro"], ["east"], ["west"], ["finish"]])
    root = data["SurveyElements"][-1]["Payload"]
    intro, *blocks, finish = root["Flow"]
    arms = []
    for i, (block, limit) in enumerate(zip(blocks, limits)):
        key = f"QO_{i}"
        test = dict(
            Type="Expression",
            LogicType="Quota",
            Operator="QuotaNotMet",
            QuotaID=key,
            LeftOperand=f"qo://{key}/QuotaNotMet",
        )
        body = [write(i, store=str(i)), block]
        arms.append(
            dict(
                Type="Branch",
                FlowID=f"FL_arm_{i}",
                BranchLogic=expression(test),
                Flow=body[::-1] if trailing else body,
            )
        )
        match = dict(
            Type="Expression",
            LogicType="EmbeddedField",
            LeftOperand="store",
            Operator="EqualTo",
            RightOperand=str(i),
        )
        payload = dict(
            ID=key,
            Occurrences=limit,
            Logic=expression(match),
            LogicType="Simple",
            QuotaAction=action,
        )
        data["SurveyElements"].append(
            dict(Element="QO", PrimaryAttribute=key, Payload=payload)
        )
    root["Flow"] = [intro, randomizer(arms, SubSet=1, EvenPresentation=True), finish]
    return data, arms


@pytest.mark.parametrize("trailing", [False, True])
@pytest.mark.parametrize("action", ["EndCurrentSurvey", "ForBranching"])
def test_filter_before_reservation_count_only_the_selected_store(
    tmp_path, trailing, action
):
    data, _ = quota_draw(trailing=trailing, action=action)
    original = deepcopy(data)
    result = import_qsf(data, allocation_scope=str(tmp_path))
    assert data == original and not result.diagnostics
    (draw,) = result.assignments
    path = tmp_path / "study.ep"
    result.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    available = {"0", "1"}
    for i in range(3):
        answers = run(survey, [(str(i), "", "")])[0].answer
        assert answers["finish"] == "ok"
        assert set(answers[draw["eligible_question"]]) == available
        chosen = answers.get(draw["question"])
        if available:
            assert chosen in available
            available.remove(chosen)
        else:
            assert chosen is None
        assert answers[draw["fields"]["store"]] == (chosen or "")
        for j, plan in enumerate(result.quotas):
            assert (
                draw["quota_reads"][plan["quota_id"]] == plan["checks"][0]["question"]
            )
            assert (answers.get(plan["question"]) == "counted") == (str(j) == chosen)
            assert (answers.get(("east", "west")[j]) == "ok") == (str(j) == chosen)


def test_duplicate_quota_references_share_one_observation(tmp_path):
    data, arms = quota_draw(limits=(0, 1))
    arms[1]["BranchLogic"] = deepcopy(arms[0]["BranchLogic"])
    report = import_qsf(data, allocation_scope=str(tmp_path))
    assert not report.diagnostics
    (draw,) = report.assignments
    assert len(draw["quota_reads"]) == 1
    answers = run(report.survey, [("r", "", "")])[0].answer
    assert answers[draw["eligible_question"]] == []
    assert not answers.get(draw["question"])


@pytest.mark.parametrize("bad", ["missing", "wrong_id", "unknown_body"])
def test_unsupported_arm_does_not_install_partial_quota_reads(bad):
    data, arms = quota_draw()
    term = arms[1]["BranchLogic"]["0"]["0"]
    if bad == "missing":
        term["QuotaID"] = "QO_other"
    elif bad == "wrong_id":
        term["LeftOperand"] = "qo://QO_0/QuotaNotMet"
    else:
        arms[1]["Flow"][0]["EmbeddedData"][0]["Value"] = "${e://Field/unknown}"
    report = import_qsf(data, allocation_scope="test")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(a.get("quota_reads") for a in report.assignments)
    assert all(not q["checks"] for q in report.quotas)


@pytest.mark.parametrize("op", ["Selected", "NotSelected"])
def test_block_exit_can_only_bypass_positive_matches_on_unvisited_pages(op):
    from tests.surveys.test_qsf_direct_quotas import automatic

    data = automatic()
    elements = data["SurveyElements"]
    blocks = next(e["Payload"] for e in elements if e["Element"] == "BL")
    quota = elements[-1]["Payload"]
    quota["Logic"]["0"]["0"]["Operator"] = op
    before = blocks[1]["BlockElements"].pop()
    before["SkipLogic"] = [
        dict(
            SkipLogicID=1,
            Condition="NotEmpty",
            SkipToDestination="ENDOFBLOCK",
            ChoiceLocator="q://QIDcontrol/ChoiceTextEntryValue",
        )
    ]
    blocks[0]["BlockElements"][:0] = [before, {"Type": "Page Break"}]
    report = import_qsf(data, allocation_scope="screen")
    if op == "NotSelected":
        assert any(d.feature == "Quota" for d in report.diagnostics)
        return
    assert not report.diagnostics
    (plan,) = report.quotas
    answers = run(report.survey, [("1", "Woman", "")])[0].answer
    assert answers["end"] == "ok" and not answers.get("gender")
    assert not answers.get(plan["question"])
    assert not answers.get(plan["checks"][0]["question"])


def test_last_question_block_exit_still_tests_the_submitted_answer():
    from tests.surveys.test_qsf_direct_quotas import automatic

    data = automatic()
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    blocks[0]["BlockElements"][0]["SkipLogic"] = [
        dict(
            SkipLogicID=1,
            Condition="Selected",
            SkipToDestination="ENDOFBLOCK",
            ChoiceLocator="q://QIDgender/SelectableChoice/2",
        )
    ]
    report = import_qsf(data, allocation_scope="last")
    assert not report.diagnostics
    (plan,) = report.quotas
    for rid, gender in [("1", "Man"), ("2", "Woman")]:
        answers = run(report.survey, [(rid, gender, "")])[0].answer
        assert answers["end"] == "ok"
        assert bool(answers.get(plan["question"])) == (gender == "Woman")


def control_draw():
    data, _ = quota_draw(trailing=True)
    elements = data["SurveyElements"]
    blocks = next(e["Payload"] for e in elements if e["Element"] == "BL")
    blank = blocks[1]
    del blank["BlockElements"]
    blank.update(Type="Standard", SubType="", Options={"RandomizeQuestions": "false"})
    elements.pop(1)
    return data, blank


def test_control_with_omitted_array_keeps_its_assignment_and_completion():
    data, _ = control_draw()
    original = deepcopy(data)
    result = import_qsf(data, allocation_scope="control")
    assert data == original and not result.diagnostics
    draw, = result.assignments
    control, treatment = draw["alternatives"]
    assert control["implicit_empty_blocks"] == ["BL_1"]
    assert control["questions"] == [] and treatment["questions"] == ["west"]
    survey = Survey.from_dict(result.survey.to_dict())
    available = {"0", "1"}
    for i in range(3):
        answers = run(survey, [(str(i), "", "")])[0].answer
        assert answers["finish"] == "ok"
        assert set(answers[draw["eligible_question"]]) == available
        chosen = answers.get(draw["question"])
        if available:
            available.remove(chosen)
        else:
            assert chosen is None
        assert answers[draw["fields"]["store"]] == (chosen or "")
        assert bool(answers.get("west")) == (chosen == "1")
        for j, plan in enumerate(result.quotas):
            assert (answers.get(plan["question"]) == "counted") == (str(j) == chosen)


@pytest.mark.parametrize("fault", ["unplaced", "null", "reference", "advanced", "duplicate"])
def test_control_needs_a_complete_local_question_bank(fault):
    data, blank = control_draw()
    if fault == "unplaced":
        data["SurveyElements"].insert(0, instrument([["lost"]])["SurveyElements"][0])
    elif fault == "duplicate":
        data["SurveyElements"].insert(0, deepcopy(data["SurveyElements"][0]))
    elif fault == "null":
        blank["BlockElements"] = None
    elif fault == "reference":
        blank["SubType"] = "Reference"
    else:
        blank["Options"]["RandomizeQuestions"] = "Advanced"
    result = import_qsf(data, allocation_scope="control")
    assert any(d.feature == "Randomizer" for d in result.diagnostics)
    assert not any(a.get("quota_reads") for a in result.assignments)


@pytest.mark.parametrize("fault", [None, "counted stop", "automatic"])
def test_terminal_overwrite_with_excluded_automatic_stops(fault):
    data, _ = quota_draw(trailing=True)
    elements = data["SurveyElements"]
    flow = next(e["Payload"]["Flow"] for e in elements if e["Element"] == "FL")
    flow.insert(0, write("early", status="pending"))
    flow.append(write("late", status="complete"))
    for element in elements[-2:]:
        element["Payload"]["EndSurveyOptions"] = {"CountQuotas": "No"}
    if fault == "counted stop":
        elements[-1]["Payload"]["EndSurveyOptions"]["CountQuotas"] = "Yes"
    counter = deepcopy(elements[-1])
    counter["PrimaryAttribute"] = counter["Payload"]["ID"] = "QO_total"
    if fault != "automatic":
        counter["Payload"]["QuotaAction"] = "ForBranching"
    counter["Payload"]["Logic"]["0"]["0"].update(LeftOperand="status", RightOperand="complete")
    elements.append(counter)
    result = import_qsf(data, allocation_scope="mixed")
    if fault:
        assert any(d.feature == "Quota" for d in result.diagnostics)
        return
    assert not result.diagnostics
    plan = result.quotas[-1]
    assert plan["checks"][0]["after"] == result.assignments[-1]["fields"]["status"]
    survey = Survey.from_dict(result.survey.to_dict())
    for i in range(2):
        answers = run(survey, [(str(i), "", "")])[0].answer
        assert answers["finish"] == "ok"
        assert answers[plan["question"]] == "counted"


def exit_draw(nested=False, limit=1):
    data, arms = quota_draw(action="ForBranching", limits=(limit, limit))
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    draw = root["Flow"][1]
    for branch in arms:
        branch["Flow"].pop()
    stops = [
        dict(Type="EndSurvey", FlowID=f"FL_stop_{i}", EndingType="Default")
        for i in range(4)
    ]
    if nested:
        draw["Flow"] = [
            randomizer([arms[i], *stops[i*2:i*2+2]], f"FL_inner_{i}", SubSet=1, EvenPresentation=True)
            for i in range(2)
        ]
    else:
        draw["Flow"] = [*arms, *stops[:2]]
    return data, draw


def test_duplicate_stops_keep_their_slots_and_quota_reads(tmp_path):
    data, draw = exit_draw()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope=str(tmp_path))
    assert data == original
    assert not any(d.feature in ("Randomizer", "BranchLogic", "Quota") for d in report.diagnostics)
    path = tmp_path / "stops.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    allocation, = [a for a in report.assignments if a.get("kind") == "balanced_allocation"]
    assert [a["flow_id"] for a in allocation["alternatives"]] == [n["FlowID"] for n in draw["Flow"]]
    available = {"0", "1", "2", "3"}
    seen = set()
    for i in range(5):
        answers = run(survey, [(str(i), "", "")])[0].answer
        assert set(answers[allocation["eligible_question"]]) == available
        slot = answers[allocation["question"]]
        assert slot in available
        seen.add(slot)
        ended = [e["flow_id"] for e in report.flow_endings if answers.get(e["question"]) == "end"]
        if slot in ("0", "1"):
            available.remove(slot)
            assert not ended and answers["finish"] == "ok"
        else:
            assert ended == [draw["Flow"][int(slot)]["FlowID"]]
            assert not answers.get("finish")
        for j, plan in enumerate(report.quotas):
            assert (answers.get(plan["question"]) == "counted") == (slot == str(j))
    assert seen == {"0", "1", "2", "3"} and available == {"2", "3"}


def test_nested_balanced_stops_reserve_only_reached_pool(tmp_path):
    data, _ = exit_draw(nested=True, limit=0)
    report = import_qsf(data, allocation_scope=str(tmp_path))
    draws = {a["flow_id"]: a for a in report.assignments if a.get("kind") == "balanced_allocation"}
    assert len(draws) == 3
    survey = Survey.from_dict(report.survey.to_dict())
    reached = set()
    for i in range(4):
        answers = run(survey, [(str(i), "", "")])[0].answer
        slot = int(answers[draws["FL_order"]["question"]])
        active = draws[f"FL_inner_{slot}"]
        skipped = draws[f"FL_inner_{1-slot}"]
        assert answers[active["eligible_question"]] == ["1", "2"]
        assert not answers.get(skipped["question"])
        assert not any(answers.get(q) for q in skipped["quota_reads"].values())
        hit, = [e["flow_id"] for e in report.flow_endings if answers.get(e["question"]) == "end"]
        assert hit == active["alternatives"][int(answers[active["question"]])]["flow_id"]
        reached.add(hit)
    assert len(reached) == 4


def test_all_stops_excluded_still_use_the_eligible_draw(tmp_path):
    data, draw = exit_draw(limit=0)
    for stop in draw["Flow"][-2:]:
        stop.update(EndingType="Advanced", Options={
            "CountQuotas": "No", "SurveyTermination": "DefaultMessage",
        })
    report = import_qsf(data, allocation_scope=str(tmp_path))
    allocation, = [a for a in report.assignments if a.get("kind") == "balanced_allocation"]
    answers = run(report.survey, [("participant", "", "")])[0].answer
    assert answers[allocation["eligible_question"]] == ["2", "3"]
    assert not answers.get("finish")
    assert len(report.quotas) == 2
    for plan in report.quotas:
        assert plan["excluded_endings"] == ["FL_stop_0", "FL_stop_1"]
        assert not plan["exit_records"] and not answers.get(plan["question"])


def test_countable_exit_before_a_write_uses_the_incoming_field(tmp_path):
    data, draw = exit_draw(limit=0)
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    root["Flow"].insert(1, write("prior", store="0"))
    draw["Flow"][-1].update(EndingType="Advanced", Options={
        "CountQuotas": "No", "SurveyTermination": "DefaultMessage",
    })
    report = import_qsf(data, allocation_scope=str(tmp_path))
    plan = report.quotas[0]
    receipt, = plan["exit_records"]
    assert receipt["flow_ids"] == ["FL_stop_0"]
    for i in range(2):
        answers = run(report.survey, [(str(i), "", "")])[0].answer
        reached, = [e["flow_id"] for e in report.flow_endings if answers.get(e["question"]) == "end"]
        assert (answers.get(receipt["question"]) == "counted") == (reached == "FL_stop_0")
        assert not answers.get(plan["question"])


@pytest.mark.parametrize("bad", ["duplicate", "no_scope", "unbound", "incomplete"])
def test_exit_draw_rejects_uncertain_inventory(bad):
    data, draw = exit_draw()
    if bad == "duplicate":
        draw["Flow"][-1]["FlowID"] = draw["Flow"][-2]["FlowID"]
    elif bad == "unbound":
        draw["Flow"][0]["BranchLogic"]["0"]["0"]["QuotaID"] = "QO_missing"
    elif bad == "incomplete":
        draw["Flow"][0]["Flow"][0]["EmbeddedData"][0]["Value"] = "${e://Field/unknown}"
    report = import_qsf(data, allocation_scope=None if bad == "no_scope" else "study")
    assert any(d.feature in ("Quota", "Randomizer", "BranchLogic") for d in report.diagnostics)
    assert not report.survey._state_before_writes
