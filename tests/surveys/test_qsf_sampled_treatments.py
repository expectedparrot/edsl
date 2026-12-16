"""Guard the whole topic sample and reserve conditions only inside reached groups."""

from collections import Counter

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_balanced_allocation import run


def write(uid, field, value):
    return dict(Type="EmbeddedData", FlowID=uid, EmbeddedData=[
        dict(Type="Custom", Field=field, Value=value)
    ])


def nested():
    data = instrument([["intro"], ["a"], ["b"], ["c"], ["other"], ["end"]])
    root = data["SurveyElements"][-1]["Payload"]
    intro, a, b, c, other, end = root["Flow"]
    groups = []
    for i, page in enumerate([a, b, c]):
        flag = write(f"flag{i}", f"shown{i}", "yes")
        versions = [write(f"v{i}_{j}", f"copy{i}", value) for j, value in enumerate(["x", "y"])]
        local = randomizer(versions, f"local{i}", SubSet=1, EvenPresentation=True)
        groups.append(dict(Type="Group", FlowID=f"arm{i}", Flow=[flag, local, page]))
        data["SurveyElements"][i + 1]["Payload"]["QuestionText"] = "Read ${e://Field/copy" + str(i) + "}"
    sample = randomizer(groups, "topics", SubSet=2, EvenPresentation=True)
    programs = [
        dict(Type="Group", FlowID="A", Flow=[write("wA", "program", "A"), intro, sample]),
        dict(Type="Group", FlowID="B", Flow=[write("wB", "program", "B"), other]),
    ]
    root["Flow"] = [randomizer(programs, "programs", SubSet=1, EvenPresentation=True), end]
    return data


def test_balanced_sample_moves_condition_draw_with_its_page(tmp_path):
    report = import_qsf(nested(), allocation_scope="topics")
    assert not report.diagnostics, report.diagnostics
    path = str(tmp_path / "sample.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    draws = {p["flow_id"]: p for p in report.assignments if p.get("state_id")}
    assert len(draws) == len({p["state_id"] for p in draws.values()}) == 5
    sample = draws["topics"]
    assert sample["kind"] == "balanced_block_subset" and sample["eligibility"]
    visits = Counter()
    for row in run(survey, [f"reader-{i}" for i in range(12)]):
        answers = row.answer
        active = answers[draws["programs"]["question"]] == "0"
        assert (answers.get("intro") == "ok") == active
        assert (answers.get("other") == "ok") != active
        chosen = answers.get(sample["question"])
        assert bool(chosen) == active
        assert answers["end"] == "ok"
        assert sum(answers.get(page) == "ok" for page in "abc") == (2 if active else 0)
        for i, page in enumerate("abc"):
            reached = f"|{i}|" in (chosen or "")
            local = draws[f"local{i}"]
            assert answers[sample["fields"][f"shown{i}"]] == ("yes" if reached else "")
            version = answers.get(local["question"])
            assert version in (("0", "1") if reached else (None,))
            expected = "xy"[int(version)] if reached else ""
            assert answers[local["fields"][f"copy{i}"]] == expected
            assert answers.get(page) == ("ok" if reached else None)
            if reached:
                visits[i, version] += 1
    assert visits == {(i, v): 2 for i in range(3) for v in ("0", "1")}


@pytest.mark.parametrize("fault", ["scope", "alias", "duplicate", "read", "jump", "extra", "missing", "late"])
def test_ambiguous_sample_keeps_entire_draw_in_review(fault):
    data = nested()
    sample = data["SurveyElements"][-1]["Payload"]["Flow"][0]["Flow"][0]["Flow"][-1]
    first, second, _ = sample["Flow"]
    if fault == "alias":
        second["Flow"][0]["EmbeddedData"][0]["Field"] = "COPY0"
    if fault == "duplicate":
        first["Flow"][1]["FlowID"] = second["Flow"][1]["FlowID"]
    if fault == "read":
        data["SurveyElements"][1]["Payload"]["QuestionText"] = "Read ${e://Field/copy1}"
    if fault == "jump":
        data["SurveyElements"][2]["Payload"]["SkipLogic"] = [{"SkipTo": "ENDOFSURVEY"}]
    if fault == "extra":
        first["ExtraAction"] = True
    if fault == "missing":
        first["Flow"][0].pop("EmbeddedData")
    if fault == "late":
        first["Flow"].reverse()
    report = import_qsf(data, allocation_scope=None if fault == "scope" else "test")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(a.get("kind") == "balanced_block_subset" for a in report.assignments)


def field_test(field, value):
    return {"Type": "BooleanExpression", "0": {"Type": "If", "0": dict(
        Type="Expression", LogicType="EmbeddedField", LeftOperand=field,
        Operator="EqualTo", RightOperand=value,
    )}}


def clock(index, condition=None):
    key = "QIDclock" + str(index)
    raw = dict(QuestionID=key, QuestionType="Timing", Selector="PageTimer",
               QuestionText="Timing", DataExportTag=f"clock{index}",
               Choices={"3": {"Display": "Page Submit"}}, Configuration={})
    if condition:
        raw["DisplayLogic"] = condition
    return dict(Element="SQ", PrimaryAttribute=key, Payload=raw)


def test_control_timer_tracks_the_complement_of_a_complete_treatment_bank():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema, HumanizeSchemaValidationError

    data = nested()
    elements = data["SurveyElements"]
    block = elements[-2]["Payload"][1]
    block["BlockElements"] = [
        {"Type": "Question", "QuestionID": "QID" + name} for name in ("clock1", "hint", "clock2", "a")
    ]
    elements.extend([
        clock(1), clock(2, field_test("copy0", "y")),
        dict(Element="SQ", PrimaryAttribute="QIDhint", Payload=dict(
            QuestionID="QIDhint", QuestionText="Hint", QuestionType="DB", Selector="TB",
            DataExportTag="hint", DisplayLogic=field_test("copy0", "x"),
        )),
    ])
    report = import_qsf(data, allocation_scope="study")
    schema = report.humanize_schema
    assert schema, report.diagnostics
    base, control = schema["survey"]["page_timers"]
    assert base["page"] == control["page"] and control["when_none_served"] == ["hint"]
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, schema)
    for invalid in ([], ["hint", "hint"], ["other"], ["intro"]):
        control["when_none_served"] = invalid
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(survey, schema)
    # A third assignment without a hint breaks the proof.
    sample = elements[7]["Payload"]["Flow"][0]["Flow"][0]["Flow"][-1]
    sample["Flow"][0]["Flow"][1]["Flow"].append(write("v0_2", "copy0", "z"))
    broken = import_qsf(data, allocation_scope="study")
    assert all("reason" in t for t in broken.page_timers) and not broken.humanize_schema


def test_archived_clock_replays_live_choice_and_random_integer_separately():
    data = instrument([["vote"], ["follow"]])
    vote, follow, blocks, flow = data["SurveyElements"]
    vote["Payload"].update(QuestionType="MC", Selector="SAVR", Choices={
        "1": {"Display": "Yes"}, "2": {"Display": "No"},
    }, ChoiceOrder=["1", "2"])
    condition = field_test("version", "0")
    condition["0"]["1"] = dict(
        LogicType="Question", Type="Expression", Operator="Selected", QuestionID="QIDvote",
        ChoiceLocator="q://QIDvote/SelectableChoice/1", Conjuction="And",
    )
    follow["Payload"]["DisplayLogic"] = condition
    blocks["Payload"][1]["BlockElements"].insert(0, {"Type": "Question", "QuestionID": "QIDclock1"})
    data["SurveyElements"].append(clock(1))
    draw = write("rnd", "version", "${rand://int/0:1}")
    flow["Payload"]["Flow"] = [draw, flow["Payload"]["Flow"][0]]
    result = import_qsf(data, include_archived_questions=True)
    assert not result.page_timers and "follow" not in result.survey.question_names
    task = result.archived_questions.timed_blocks["BL_1"]
    timer, = task.page_timers
    assert timer["prior_answers"]["integer_fields"] == {"version": "rnd"}
    assert timer["prior_answers"]["question_ids"] == ["QIDvote"]
    assert timer["skip_if_empty"]
    flow["Payload"]["Flow"].reverse()
    bad = import_qsf(data, include_archived_questions=True)
    assert not bad.archived_questions.timed_blocks


def test_cli_exposes_separate_condition_draws(tmp_path):
    import json
    from tests.test_cli_qsf import invoke

    source = tmp_path / "sample.qsf"
    source.write_text(json.dumps(nested()))
    result, envelope = invoke(source, tmp_path / "sample.ep", "--strict", "--allocation-scope", "study")
    assert result.exit_code == 0, result.output
    assert envelope["data"]["sampled_group_draws"] == {"topics": {f"arm{i}": [f"local{i}"] for i in range(3)}}
