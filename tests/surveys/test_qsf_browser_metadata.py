from copy import deepcopy
import pytest

from edsl.interop.qsf import import_qsf, bind_metadata_to_page
from tests.surveys.test_qsf_page_timers import source


def instrument():
    data, block, raw = source()
    raw.update(
        QuestionType="Meta",
        Selector="Browser",
        Configuration={},
        DataExportTag="Device",
        Choices={"4": {"Display": "Screen Resolution"}},
    )
    return data, block, raw


def test_capture_uses_source_page_and_export_name():
    data, _, _ = instrument()
    result = import_qsf(data)
    (receipt,) = result.browser_metadata
    assert receipt["choice_ids"] == {"screen_resolution": "4"}
    (capture,) = result.humanize_schema["survey"]["browser_metadata"]
    assert capture == {
        "page": receipt["capture"]["page"],
        "key": "qsf_QID3",
        "fields": {"screen_resolution": "Device_Resolution"},
    }
    assert result.survey.question_groups[capture["page"]] == (1, 1)
    assert receipt["source_page"] == 2


@pytest.mark.parametrize(
    "cause",
    ["conditional_alone", "script", "repeated", "script_alone", "repeated_alone"],
)
def test_unresolved_metadata_stays_under_review(cause):
    data, block, raw = instrument()
    if cause.endswith("_alone"):
        block["BlockElements"].insert(-1, {"Type": "Page Break"})
    if cause == "conditional_alone":
        raw["DisplayLogic"] = {"unknown": True}
    elif cause.startswith("script"):
        raw["QuestionJS"] = "custom"
    else:
        block["BlockElements"].append(deepcopy(block["BlockElements"][-1]))
    report = import_qsf(data)
    assert all("reason" in r for r in report.browser_metadata)
    assert "browser_metadata" not in report.humanize_schema.get("survey", {})


def test_archived_metadata_is_inactive_until_restored():
    data, block, _ = instrument()
    data["SurveyElements"][2]["Payload"].append(
        dict(ID="BL_trash", Type="Trash", BlockElements=[block["BlockElements"].pop()])
    )
    report = import_qsf(data, include_archived_questions=True)
    assert not report.browser_metadata
    template = report.archived_questions.metadata_templates["QID3"]
    assert bind_metadata_to_page(template, "new_page") == {
        "key": "qsf_QID3",
        "fields": {"screen_resolution": "Device_Resolution"},
        "page": "new_page",
    }


def test_unused_block_keeps_its_metadata_off_the_live_survey():
    from tests.surveys.test_qsf_page_timers import archived_source

    data, _, raw = archived_source()
    _, _, metadata = instrument()
    raw.clear()
    raw.update(metadata)
    report = import_qsf(data, include_archived_questions=True)
    assert not report.browser_metadata
    archived = report.archived_questions.metadata_blocks["BL_1"]
    (receipt,) = archived.browser_metadata
    (capture,) = archived.humanize_schema["survey"]["browser_metadata"]
    assert archived.survey.question_names == ["feedback"]
    assert archived.survey.question_groups[capture["page"]] == (0, 0)
    assert receipt["flow_id"] is None and receipt["source_page"] == 2


def test_inconsistent_field_selection_is_flagged():
    data, _, raw = instrument()
    raw["ChoiceOrder"] = ["2"]
    report = import_qsf(data)
    assert "choices disagree" in report.browser_metadata[0]["reason"]


@pytest.mark.parametrize("separator", ["explicit", "skip"])
def test_isolated_metadata_has_no_capture_or_extra_page(separator):
    from tests.surveys.test_qsf_import import instrument as with_skip

    data, block, _ = instrument()
    elements = block["BlockElements"]
    elements.insert(1, elements.pop())
    if separator == "skip":
        elements[0].update(
            with_skip()["SurveyElements"][2]["Payload"][0]["BlockElements"][0]
        )
    else:
        elements.insert(1, {"Type": "Page Break"})
    report = import_qsf(data)
    (receipt,) = report.browser_metadata
    assert receipt["source_page"] == 2
    assert "capture" not in receipt
    assert "browser_metadata" not in report.humanize_schema.get("survey", {})
    assert report.survey.question_names == ["consent", "feedback"]
    assert sorted(report.survey.question_groups.values()) == [(0, 0), (1, 1)]
    template = receipt["inactive_template"]
    assert template["choice_ids"] == {"screen_resolution": "4"}
    assert template["export_tag"] == "Device"
    assert bind_metadata_to_page(template, "new_page") == {
        "key": "qsf_QID3",
        "page": "new_page",
        "fields": {"screen_resolution": "Device_Resolution"},
    }
    if separator == "skip":
        for selected, expected in (("Non", None), ("Oui", "feedback")):
            session = report.survey.start_session()
            session.answer("consent", selected)
            session.forward()
            assert session.current_name == expected


def test_unmapped_prompt_does_not_make_metadata_inactive():
    data, _, _ = instrument()
    data["SurveyElements"][0]["Payload"]["QuestionType"] = "Unsupported"
    (receipt,) = import_qsf(data).browser_metadata
    assert "unmapped member" in receipt["reason"]
    assert "inactive_template" not in receipt


@pytest.mark.parametrize("live", [False, True])
def test_browser_sample_stays_on_decision_page(live):
    from edsl import Survey
    from edsl.surveys.in_page_conditions import group_navigation_survey
    from tests.surveys.test_qsf_page_timers import conditional_source

    data, block, timer, follow = conditional_source()
    timer.clear()
    timer.update(instrument()[2])
    elements = block["BlockElements"]
    elements[1:4] = [elements[3], elements[2]]
    if live:
        follow["InPageDisplayLogic"] = dict(follow.pop("DisplayLogic"), inPage=True)
    result = import_qsf(data)
    survey = Survey.from_dict(result.survey.to_dict())
    (receipt,) = result.browser_metadata
    assert receipt["source_page"] == 1
    (capture,) = result.humanize_schema["survey"]["browser_metadata"]
    assert capture == receipt["capture"]
    assert receipt.get("submitted_before") == (None if live else "QID2")
    first = group_navigation_survey(survey, result.in_page_conditions).next_group()
    assert first["group_name"] == capture["page"]
    assert first["question_names"] == (["consent", "feedback"] if live else ["consent"])
    for answer in ("Oui", "Non"):
        answers = {"consent": answer}
        shown = survey.next_group(None, answers)["question_names"]
        assert ("feedback" in shown) == (live and answer == "Oui")
        following = survey.next_group(capture["page"], answers)
        assert ("feedback" in following["question_names"]) == (not live and answer == "Oui")


def test_capture_after_submit_cannot_move_back_to_the_controller():
    from tests.surveys.test_qsf_page_timers import conditional_source

    data, block, timer, _ = conditional_source()
    timer.clear()
    timer.update(instrument()[2])
    block["BlockElements"].pop(1)
    result = import_qsf(data)
    assert "reason" in result.browser_metadata[0]
    assert "browser_metadata" not in result.humanize_schema.get("survey", {})


def browser_branches():
    data, block, raw = instrument()
    raw["Choices"]["8"] = {"Display": "User Agent", "TextEntry": 1}
    blocks, flow = (data["SurveyElements"][i]["Payload"] for i in (2, 3))
    for index, operator in enumerate(("Contains", "DoesNotContain"), 4):
        qid = f"QID{index}"
        question = dict(data["SurveyElements"][0]["Payload"], QuestionID=qid, DataExportTag=f"path{index}")
        data["SurveyElements"].append(dict(Element="SQ", Payload=question, PrimaryAttribute=qid))
        blocks.append({"ID": "BL_" + qid, "BlockElements": [{"Type": "Question", "QuestionID": qid}]})
        test = dict(Type="Expression", LogicType="Question", QuestionID="QID3",
                    ChoiceLocator="q://QID3/ChoiceTextEntryValue/8", Operator=operator, RightOperand="Mobile")
        flow["Flow"].append({
            "Type": "Branch", "FlowID": "FL_test_" + qid,
            "BranchLogic": {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}},
            "Flow": [{"Type": "Block", "ID": "BL_" + qid, "FlowID": "FL_" + qid}],
        })
    return data


def test_user_agent_branch_uses_the_authored_field_and_ignores_missing_samples():
    from edsl import Survey

    data = browser_branches()
    report = import_qsf(data)
    capture, = report.humanize_schema["survey"]["browser_metadata"]
    assert capture["user_agent_field"] == "qsf_user_agent_QID3"
    survey = Survey.from_dict(report.survey.to_dict())
    for agent, expected in [(None, []), ("A Mobile Browser", ["path4"]), ("Browser", ["path5"])]:
        answers = {} if agent is None else {"scenario." + capture["user_agent_field"]: agent}
        assert [survey.question_names[r.current_q] for r in survey.rule_collection.non_default_rules
                if r.before_rule and not r.evaluate(answers)] == expected


@pytest.mark.parametrize("change", ["wrong_id", "absent", "template", "later", "bad_capture"])
def test_user_agent_requires_a_unique_preceding_capture(change):
    data = browser_branches()
    flow = data["SurveyElements"][3]["Payload"]["Flow"]
    test = flow[1]["BranchLogic"]["0"]["0"]
    if change == "wrong_id":
        test["ChoiceLocator"] = "q://QID3/ChoiceTextEntryValue/4"
    elif change == "absent":
        test["QuestionID"] = "QID80"
    elif change == "template":
        test["RightOperand"] = "{{ other.answer }}"
    elif change == "later":
        flow.append(flow.pop(0))
    else:
        data["SurveyElements"][4]["Payload"]["ChoiceOrder"] = ["4"]
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" and d.source_id == "FL_test_QID4" for d in report.diagnostics)


@pytest.mark.parametrize("as_timer", [True, False])
def test_capture_and_timer_share_survey_page_boundaries(as_timer):
    data, block, raw = source() if as_timer else instrument()
    data["SurveyElements"].append({"Element": "SO", "Payload": {"QuestionsPerPage": "2"}})
    block["BlockElements"].pop(1)
    # First two source questions fill page one. The third shares page two
    # with the capture even though the block has no manual break.
    extra = dict(data["SurveyElements"][0]["Payload"], QuestionID="QID4", DataExportTag="visit")
    data["SurveyElements"].append(dict(Element="SQ", Payload=extra, PrimaryAttribute="QID4"))
    block["BlockElements"].insert(-1, {"Type": "Question", "QuestionID": "QID4"})
    report = import_qsf(data)
    row, = report.page_timers if as_timer else report.browser_metadata
    assert row["source_page"] == 2
    group = row["timer"]["page"]["group"] if as_timer else row["capture"]["page"]
    assert report.survey.question_groups[group] == (2, 2)
    data["SurveyElements"][5]["Payload"]["QuestionsPerPage"] = "auto"
    report = import_qsf(data)
    assert "reason" in (report.page_timers if as_timer else report.browser_metadata)[0]


def test_timer_uses_embedded_comparison_even_if_editor_caption_is_stale():
    from edsl.interop.qsf.timing import _page_predicate

    authored = {"0": {"0": {"Type": "Expression", "LogicType": "EmbeddedField",
                            "LeftOperand": "version", "Operator": "EqualTo",
                            "RightOperand": "A", "Description": "prior label"}}}
    other = deepcopy(authored)
    other["0"]["0"]["Description"] = "new label"
    assert _page_predicate(authored) == _page_predicate(other)
    other["0"]["0"]["RightOperand"] = "B"
    assert _page_predicate(authored) != _page_predicate(other)


def test_browser_branch_receipt_and_shared_state_visits(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app
    from tests.surveys.test_qsf_balanced_allocation import sampled_visits

    def receipt(name, source):
        path = tmp_path / f"{name}.qsf"
        path.write_text(json.dumps(source))
        result = CliRunner().invoke(app, ["surveys", "import-qsf", str(path),
            "--output", str(path.with_suffix(".ep")), "--allocation-scope", "check"])
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]

    assert receipt("device", browser_branches())["user_agent_fields"] == {"QID3": "qsf_user_agent_QID3"}
    state = receipt("visits", sampled_visits())["shared_page_allocators"]
    assert set(state) == {"BL_1"} and len(set(state["BL_1"]["questions"])) == 2


def standard_fields():
    data, block, raw = instrument()
    raw["Choices"] = {
        str(i): {"Display": label, "TextEntry": 1}
        for i, label in enumerate((
            "Browser", "Version", "Operating System", "Screen Resolution",
            "Flash Version", "Java Support", "User Agent",
        ), 1)
    }
    raw["ChoiceOrder"] = ["1", "2", "3"]
    return data, block, raw


def test_partial_display_order_keeps_all_declared_browser_inputs(tmp_path):
    import json

    from click.testing import CliRunner
    from edsl.__main__ import app

    data, _, _ = standard_fields()
    qsf, output = tmp_path / "browser.qsf", tmp_path / "browser.json"
    qsf.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(qsf), "--output", str(tmp_path / "browser.ep"),
        "--report", str(output),
    ])
    assert result.exit_code == 0, result.output
    saved = json.loads(output.read_text())
    record, = json.loads(result.stdout)["data"]["browser_metadata"]
    assert [record] == saved["browser_metadata"]
    assert record["source_choice_order"] == ["1", "2", "3"]
    assert record["fields_outside_order"] == [
        "screen_resolution", "flash_version", "java_support", "user_agent",
    ]
    capture, = saved["humanize_schema"]["survey"]["browser_metadata"]
    assert record["capture"] == capture
    assert len(capture["fields"]) == 7 and capture["fields"]["user_agent"] == "Device_User Agent"
    assert any(d["feature"] == "BrowserFieldOrder" for d in saved["diagnostics"])


def test_partial_display_order_survives_archive_without_activating_capture():
    data, block, raw = standard_fields()
    raw["ChoiceOrder"] = [4, 7]
    data["SurveyElements"][2]["Payload"].append(
        dict(ID="BL_trash", Type="Trash", BlockElements=[block["BlockElements"].pop()])
    )
    result = import_qsf(data, include_archived_questions=True)
    assert not result.browser_metadata
    template = result.archived_questions.metadata_templates["QID3"]
    assert template["source_choice_order"] == [4, 7]
    assert "user_agent" not in template["fields_outside_order"]
    assert "browser" in template["fields_outside_order"]
    assert len(bind_metadata_to_page(template, "visit")["fields"]) == 7


@pytest.mark.parametrize("order", [[], [1, "1"], [9], [True], "123", [{}]])
def test_partial_browser_order_must_contain_known_distinct_ids(order):
    data, _, raw = standard_fields()
    raw["ChoiceOrder"] = order
    assert "reason" in import_qsf(data).browser_metadata[0]


@pytest.mark.parametrize("fault", ["disabled", "custom", "missing", "repeated"])
def test_partial_order_cannot_enable_uncertain_browser_fields(fault):
    data, _, raw = standard_fields()
    last = raw["Choices"]["7"]
    if fault == "disabled":
        last["TextEntry"] = 0
    elif fault == "custom":
        last["DisplayLogic"] = {"hidden": True}
    elif fault == "missing":
        raw["Choices"].pop("7")
    else:
        last["Display"] = "Browser"
    assert "reason" in import_qsf(data).browser_metadata[0]
