from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


def source():
    data = instrument()
    block = data["SurveyElements"][2]["Payload"][0]
    block["BlockElements"][0].pop("SkipLogic")
    block["BlockElements"].append({"Type": "Question", "QuestionID": "QID3"})
    raw = {
        "QuestionID": "QID3",
        "DataExportTag": "ReadTime",
        "QuestionType": "Timing",
        "Selector": "PageTimer",
        "QuestionText": "Timing",
        "Choices": {"3": {"Display": "Page Submit"}, "4": {"Display": "Click Count"}},
        "Configuration": {"MinSeconds": "2", "MaxSeconds": "10.5", "ShowTimer": True},
    }
    data["SurveyElements"].append(
        {"Element": "SQ", "PrimaryAttribute": "QID3", "Payload": raw}
    )
    return data, block, raw


@pytest.mark.parametrize("explicit_break", [True, False])
def test_skip_ends_page_before_followup_and_its_timer(explicit_break):
    data, block, _ = source()
    elements = block["BlockElements"]
    elements[0]["SkipLogic"] = instrument()["SurveyElements"][2]["Payload"][0][
        "BlockElements"
    ][0]["SkipLogic"]
    if not explicit_break:
        elements.pop(1)
    report = import_qsf(data)
    assert report.skips[0]["status"] == "compiled"
    (timer,) = report.page_timers
    assert timer["source_page"] == 2
    assert report.survey.question_groups[timer["timer"]["page"]["group"]] == (1, 1)
    assert sorted(report.survey.question_groups.values()) == [(0, 0), (1, 1)]
    for answer, expected in [("Non", None), ("Oui", "feedback")]:
        session = report.survey.start_session()
        session.answer("consent", answer)
        session.forward()
        assert session.current_name == expected


def test_isolated_timer_preserves_blank_page_and_controls_on_reload(tmp_path):
    data, block, _ = source()
    block["BlockElements"].insert(-1, {"Type": "Page Break"})
    report = import_qsf(data)
    path = tmp_path / "timer.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    (record,) = report.page_timers
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    assert timer == record["timer"]
    assert record["source_page"] == 3
    assert survey.question_names == ["consent", "feedback", record["standalone_message"]]
    message = survey.questions[-1]
    assert message.question_type == "survey_message"
    assert message.question_text == ""
    assert survey.question_groups[timer["page"]["group"]] == (2, 2)
    assert timer["source"]["qid"] == "QID3"
    assert timer["min_seconds"] == 2
    assert timer["auto_advance_seconds"] == 10.5
    assert timer["show_timer"] is True


def test_implicit_break_keeps_isolated_timer_out_of_skip_source():
    data, block, _ = source()
    first, boundary, feedback, clock = block["BlockElements"]
    first["SkipLogic"] = instrument()["SurveyElements"][2]["Payload"][0][
        "BlockElements"
    ][0]["SkipLogic"]
    block["BlockElements"] = [first, clock, boundary, feedback]
    report = import_qsf(data)
    (record,) = report.page_timers
    assert record["source_page"] == 2
    assert report.survey.question_groups[record["timer"]["page"]["group"]] == (1, 1)
    for answer, expected in [("Non", None), ("Oui", record["standalone_message"])]:
        session = report.survey.start_session()
        session.answer("consent", answer)
        session.forward()
        assert session.current_name == expected


def test_invalid_isolated_timer_does_not_create_a_blank_page():
    data, block, raw = source()
    block["BlockElements"].insert(-1, {"Type": "Page Break"})
    raw["Configuration"]["Seconds"] = -3
    report = import_qsf(data)
    assert report.humanize_schema is None
    assert "standalone_message" not in report.page_timers[0]
    assert report.survey.question_names == ["consent", "feedback"]


def test_timer_uses_reloaded_page_group_and_preserves_source_controls():
    data, block, _ = source()
    block["BlockElements"][-1]["SkipLogic"] = [
        {
            "Condition": "LessThan",
            "ChoiceLocator": "q://QID3/ChoiceNumericEntryValue/3",
            "Value": "9",
            "SkipToDestination": "ENDOFSURVEY",
        }
    ]
    result = import_qsf(data)
    survey = Survey.from_dict(result.survey.to_dict())
    assert survey.question_names == ["consent", "feedback"]
    schema = result.humanize_schema["survey"]
    assert schema["presentation"] == "group"
    (timer,) = schema["page_timers"]
    assert survey.question_groups[timer["page"]["group"]] == (1, 1)
    assert timer["source"] == {
        "qid": "QID3",
        "export_tag": "ReadTime",
        "choice_ids": {"page_submit": "3", "click_count": "4"},
    }
    assert (
        timer["min_seconds"],
        timer["auto_advance_seconds"],
        timer["end_if_submit_before_seconds"],
        timer["show_timer"],
    ) == (2, 10.5, 9, True)
    (record,) = result.page_timers
    assert (record["source_page"], record["block_id"], record["flow_id"]) == (
        2,
        "BL_1",
        "FL_2",
    )
    assert result.skips[0]["status"] == "humanize"


@pytest.mark.parametrize(
    "case,reason",
    [
        ("shared", "Multiple timers"),
        ("unmapped", "empty"),
        ("seconds", "Negative timing duration"),
        ("bad_cutoff", "skip predicate"),
        ("conditional", "custom behavior"),
    ],
)
def test_unresolved_timer_retains_source_location_and_withholds_companion(case, reason):
    data, block, raw = source()
    elements = block["BlockElements"]
    if case == "shared":
        elements.append(deepcopy(elements[-1]))
    elif case == "unmapped":
        data["SurveyElements"][0]["Payload"]["QuestionType"] = "Unknown"
    elif case == "seconds":
        raw["Configuration"]["Seconds"] = -3
    elif case == "bad_cutoff":
        elements[-1]["SkipLogic"] = [
            {"Condition": "GreaterThan", "SkipToDestination": "ENDOFSURVEY"}
        ]
    else:
        raw["QuestionJS"] = "source script"
    report = import_qsf(data)
    assert report.humanize_schema is None
    assert all(reason in r["reason"] and r["qid"] == "QID3" for r in report.page_timers)


@pytest.mark.parametrize(
    "display_settings",
    [
        {"Seconds": 720},
        {"ShowTimer": False, "CountDirection": "Decrementing", "Seconds": "5.25"},
        {"ShowTimer": "0", "CountDirection": "Incrementing"},
    ],
)
def test_hidden_clock_settings_preserve_navigation_and_metrics(display_settings):
    data, _, raw = source()
    raw["Configuration"] = {"MinSeconds": 2, "MaxSeconds": 10.5, **display_settings}
    (timer,) = import_qsf(data).humanize_schema["survey"]["page_timers"]
    assert not timer["show_timer"]
    assert timer["min_seconds"] == 2
    assert timer["auto_advance_seconds"] == 10.5
    assert timer["metrics"] == ["page_submit", "click_count"]


@pytest.mark.parametrize(
    "settings",
    [
        {"CountDirection": "unexpected"},
        {"Seconds": -5},
        {"Seconds": 720, "OtherTimerControl": 1},
        {"ShowTimer": True, "Seconds": 0},
        {"ShowTimer": True, "Seconds": 720, "CountDirection": None},
        {"ShowTimer": True, "Seconds": 720, "CountDirection": "other"},
    ],
)
def test_unknown_clock_settings_remain_in_review(settings):
    data, _, raw = source()
    raw["Configuration"] = settings
    report = import_qsf(data)
    assert report.humanize_schema is None
    assert report.page_timers[0]["reason"]


def test_unused_definition_does_not_impose_a_timer():
    data, block, _ = source()
    block["BlockElements"].pop()
    report = import_qsf(data)
    assert not report.page_timers
    assert report.humanize_schema == {"questions": {}}


def conditional_source():
    data, block, timer = source()
    feedback = data["SurveyElements"][0]["Payload"]
    choice = {
        "Type": "Expression",
        "LogicType": "Question",
        "QuestionID": "QID1",
        "Operator": "Selected",
        "ChoiceLocator": "q://QID1/SelectableChoice/7",
    }
    # Exercise the legacy spelling on a conjunction with a second operand.
    other = {
        **choice,
        "Conjuction": "And",
        "Operator": "NotSelected",
        "ChoiceLocator": "q://QID1/SelectableChoice/3",
    }
    guard = {"Type": "BooleanExpression", "0": {"Type": "If", "0": choice, "1": other}}
    timer["DisplayLogic"] = deepcopy(guard)
    timer["Configuration"] = {}
    feedback["DisplayLogic"] = guard
    block["BlockElements"].extend(
        [{"Type": "Page Break"}, {"Type": "Question", "QuestionID": "QID4"}]
    )
    data["SurveyElements"].append(
        {
            "Element": "SQ",
            "PrimaryAttribute": "QID4",
            "Payload": {
                "QuestionID": "QID4",
                "DataExportTag": "closing",
                "QuestionText": "Final comments",
                "QuestionType": "TE",
                "Selector": "SL",
            },
        }
    )
    return data, block, timer, feedback


@pytest.mark.parametrize("consent,expected", [("Oui", "feedback"), ("Non", "closing")])
@pytest.mark.parametrize("guard_timer", [False, True])
def test_conditional_timer_follows_reloaded_survey_route(consent, expected, guard_timer):
    data, _, timer, _ = conditional_source()
    if not guard_timer:
        del timer["DisplayLogic"]
    report = import_qsf(data)
    group = report.humanize_schema["survey"]["page_timers"][0]["page"]["group"]
    survey = Survey.from_dict(report.survey.to_dict())
    first = survey.next_group()
    page = survey.next_group(first["group_name"], {"consent": consent})
    assert page["question_names"] == [expected]
    assert (page["group_name"] == group) == (expected == "feedback")


@pytest.mark.parametrize("consent,visible", [("Oui", True), ("Non", False)])
def test_ordinary_followups_leave_separate_timed_page_intact(consent, visible):
    data, block, timer, feedback = conditional_source()
    del timer["DisplayLogic"]
    elements = block["BlockElements"]
    choice, page_break, followup, clock, _, closing = elements
    second = deepcopy(data["SurveyElements"][0])
    second["PrimaryAttribute"] = second["Payload"]["QuestionID"] = "QID5"
    second["Payload"]["DataExportTag"] = "more_feedback"
    data["SurveyElements"].append(second)
    block["BlockElements"] = [
        choice,
        followup,
        {"Type": "Question", "QuestionID": "QID5"},
        page_break,
        closing,
        clock,
    ]
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    assert sorted(survey.question_groups.values()) == [(0, 0), (1, 1), (2, 2), (3, 3)]
    timer_page = report.humanize_schema["survey"]["page_timers"][0]["page"]["group"]
    page = survey.next_group()
    answers = {"consent": consent}
    assert page["question_names"] == ["consent"]
    for name in ["feedback", "more_feedback"] if visible else []:
        page = survey.next_group(page["group_name"], answers)
        assert page["question_names"] == [name]
        answers[name] = "details"
    page = survey.next_group(page["group_name"], answers)
    assert (page["group_name"], page["question_names"]) == (timer_page, ["closing"])


def test_followup_keeps_its_controlling_answer_in_a_shuffled_block():
    data, block, timer, _ = conditional_source()
    del timer["DisplayLogic"]
    choice, _, followup, clock, _, closing = block["BlockElements"]
    block["BlockElements"] = [choice, followup]
    data["SurveyElements"][2]["Payload"].append(
        {"ID": "BL_2", "Description": "Timed block", "BlockElements": [closing, clock]}
    )
    root = data["SurveyElements"][3]["Payload"]
    root["Flow"] = [
        {
            "Type": "BlockRandomizer",
            "FlowID": "FL_draw",
            "SubSet": 2,
            "EvenPresentation": False,
            "Flow": [*root["Flow"], {"Type": "Block", "ID": "BL_2", "FlowID": "FL_3"}],
        }
    ]
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    group = report.humanize_schema["survey"]["page_timers"][0]["page"]["group"]
    assert survey.question_groups[group] == (2, 2)
    assert sorted(survey.question_groups.values()) == [(0, 0), (1, 1), (2, 2)]
    orders = {
        tuple(survey.draw_question_plan(order_seed=seed, sampling_seed=seed)["order"])
        for seed in range(16)
    }
    assert orders == {
        ("consent", "feedback", "closing"),
        ("closing", "consent", "feedback"),
    }


@pytest.mark.parametrize("scripted_qid", ["QID2", "QID4"])
def test_ordinary_display_pages_with_script_in_another_block(scripted_qid):
    data, block, timer, _ = conditional_source()
    del timer["DisplayLogic"]
    choice, _, followup, clock, _, closing = block["BlockElements"]
    block["BlockElements"] = [choice, followup]
    data["SurveyElements"][2]["Payload"].append(
        {"ID": "BL_2", "Description": "Closing", "BlockElements": [closing, clock]}
    )
    data["SurveyElements"][3]["Payload"]["Flow"].append(
        {"Type": "Block", "ID": "BL_2", "FlowID": "FL_3"}
    )
    raw = next(
        e["Payload"]
        for e in data["SurveyElements"]
        if e["Element"] == "SQ" and e["PrimaryAttribute"] == scripted_qid
    )
    raw["QuestionJS"] = (
        "Qualtrics.SurveyEngine.addOnReady(function(){this.hideNextButton();});"
    )
    report = import_qsf(data)
    if scripted_qid == "QID2":
        assert report.page_timers[0].get("reason")
        return
    survey = Survey.from_dict(report.survey.to_dict())
    timer_group = report.page_timers[0]["timer"]["page"]["group"]
    first = survey.next_group()
    assert first["question_names"] == ["consent"]
    accepted = survey.next_group(first["group_name"], {"consent": "Oui"})
    assert accepted["question_names"] == ["feedback"]
    assert (
        survey.next_group(first["group_name"], {"consent": "Non"})["group_name"]
        == timer_group
    )


def test_known_displayed_status_does_not_create_an_answer_dependency():
    data, block, timer, feedback = conditional_source()
    group = feedback["DisplayLogic"]["0"]
    group.pop("1")
    group["0"].update(
        Operator="Displayed", ChoiceLocator="q://QID1/DisplayableQuestion/1"
    )
    del timer["DisplayLogic"]
    choice, page_break, followup, clock, _, closing = block["BlockElements"]
    block["BlockElements"] = [choice, followup, page_break, closing, clock]
    report = import_qsf(data)
    assert sorted(report.survey.question_groups.values()) == [(0, 1), (2, 2)]
    assert report.page_timers[0]["timer"]["source"]["qid"] == "QID3"


def test_unconditional_timer_on_a_partly_conditional_page():
    data, block, timer, _ = conditional_source()
    del timer["DisplayLogic"]
    block["BlockElements"].pop(
        -2
    )  # Move the unconditional closing question onto the timed page.
    report = import_qsf(data)
    group = report.humanize_schema["survey"]["page_timers"][0]["page"]["group"]
    survey = report.survey
    for consent, names in [("Oui", ["feedback", "closing"]), ("Non", ["closing"])]:
        page = survey.next_group(
            survey.next_group()["group_name"], {"consent": consent}
        )
        assert (page["group_name"], page["question_names"]) == (group, names)


@pytest.mark.parametrize(
    "case,reason",
    [
        ("timer_alone", "different display predicates"),
        ("same_page", "from the timed page"),
        ("untranslated", "Untranslated question display"),
        ("unknown_join", "Untranslated question display"),
    ],
)
def test_timer_with_unproven_visibility_stays_in_review(case, reason):
    data, block, timer, feedback = conditional_source()
    if case == "timer_alone":
        del feedback["DisplayLogic"]
    elif case == "same_page":
        block["BlockElements"].pop(1)
    elif case == "untranslated":
        timer["DisplayLogic"]["inPage"] = True
    else:
        timer["DisplayLogic"]["0"]["1"]["Conjuction"] = "Xor"
    report = import_qsf(data)
    assert report.humanize_schema is None
    assert reason in report.page_timers[0]["reason"]


@pytest.mark.parametrize("join", ["Or", "ElseIf"])
@pytest.mark.parametrize("singleton", [False, True])
def test_grouped_branch_controls_all_members_of_timed_page(join, singleton):
    data, block, timer, feedback = conditional_source()
    guard = timer.pop("DisplayLogic")
    del feedback["DisplayLogic"]
    source_choice = data["SurveyElements"][1]["Payload"]
    source_choice["Choices"]["9"] = {"Display": "Other"}
    source_choice["ChoiceOrder"].append("9")
    either = guard["0"]["1"]
    either["Operator"] = "Selected"
    if join == "Or":
        either["Conjuction"] = "Or"
    else:
        del either["Conjuction"]
        guard["1"] = {"Type": "ElseIf", "0": guard["0"].pop("1")}
    elements = block["BlockElements"]
    blocks = data["SurveyElements"][2]["Payload"]
    blocks.extend(
        [
            {"ID": "BL_2", "Description": "Timed arm", "BlockElements": elements[2:4]},
            {"ID": "BL_3", "Description": "Final", "BlockElements": elements[-1:]},
        ]
    )
    block["BlockElements"] = elements[:1]
    data["SurveyElements"][3]["Payload"]["Flow"].extend(
        [
            {
                "Type": "Branch",
                "FlowID": "FL_3",
                "BranchLogic": guard,
                "Flow": [{"Type": "Block", "FlowID": "FL_4", "ID": "BL_2"}],
            },
            {"Type": "Block", "FlowID": "FL_5", "ID": "BL_3"},
        ]
    )
    if singleton:
        flow = data["SurveyElements"][3]["Payload"]["Flow"]
        flow[1] = {
            "Type": "BlockRandomizer",
            "FlowID": "FL_only",
            "SubSet": 1,
            "EvenPresentation": True,
            "Flow": [flow[1]],
        }
    report = import_qsf(data)
    group = report.humanize_schema["survey"]["page_timers"][0]["page"]["group"]
    survey = Survey.from_dict(report.survey.to_dict())
    for answer, expected in [
        ("Oui", "feedback"),
        ("Non", "feedback"),
        ("Other", "closing"),
    ]:
        page = survey.next_group(survey.next_group()["group_name"], {"consent": answer})
        assert page["question_names"] == [expected]
        assert (page["group_name"] == group) == (expected == "feedback")


def test_balanced_draw_has_its_own_background_page_before_timed_arms():
    from tests.surveys.test_qsf_balanced_allocation import balanced_source

    data = balanced_source()
    blocks = data["SurveyElements"][-2]["Payload"]
    for i, block in enumerate(blocks):
        qid = f"QIDtimer{i}"
        timer = dict(source()[2], QuestionID=qid, DataExportTag=f"Time{i}")
        block["BlockElements"].append({"Type": "Question", "QuestionID": qid})
        data["SurveyElements"].append(
            {"Element": "SQ", "PrimaryAttribute": qid, "Payload": timer}
        )
    report = import_qsf(data, allocation_scope="study")
    survey = Survey.from_dict(report.survey.to_dict())
    (assignment,) = report.assignments
    first = survey.next_group()
    assert first["question_names"] == [assignment["question"]]
    assert survey.questions[0].question_type == "compute"
    timers = report.humanize_schema["survey"]["page_timers"]
    for arm, timer in zip(assignment["alternatives"], timers, strict=True):
        answers = {assignment["question"]: arm["alternative"]}
        page = survey.next_group(first["group_name"], answers)
        assert page["group_name"] == timer["page"]["group"]
        assert page["question_names"] == arm["questions"]
        assert survey.next_group(page["group_name"], answers)["is_end"]


@pytest.mark.parametrize("draw_fields", [False, True])
def test_native_draws_have_background_groups_and_the_timed_source_page_survives(
    draw_fields,
):
    from tests.surveys.test_qsf_native_randomization import randomizer
    from edsl.coop.coop_humanize_schema import _is_background_question

    data, block, _ = source()
    flow = data["SurveyElements"][3]["Payload"]["Flow"]
    if draw_fields:
        arms = [
            {
                "Type": "EmbeddedData",
                "FlowID": f"FL_arm{i}",
                "EmbeddedData": [{"Type": "Custom", "Field": "treatment", "Value": v}],
            }
            for i, v in enumerate(("Blue", "Green"))
        ]
        flow.insert(0, randomizer(arms, SubSet=1))
    else:
        second = deepcopy(block)
        second.update(
            ID="BL_2", BlockElements=[{"Type": "Question", "QuestionID": "QID4"}]
        )
        extra = deepcopy(data["SurveyElements"][0])
        extra.update(PrimaryAttribute="QID4")
        extra["Payload"].update(QuestionID="QID4", DataExportTag="alternative")
        data["SurveyElements"].append(extra)
        data["SurveyElements"][2]["Payload"].append(second)
        flow[:] = [
            randomizer(
                [flow[0], {"Type": "Block", "FlowID": "FL_new", "ID": "BL_2"}], SubSet=1
            )
        ]
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    draw = report.assignments[0]
    controls = ([draw["draw"]] if "draw" in draw else []) + list(
        draw.get("fields", {}).values()
    )
    for name in controls:
        idx = survey.question_names.index(name)
        (group,) = [
            window
            for window in survey.question_groups.values()
            if window[0] <= idx <= window[1]
        ]
        assert all(
            _is_background_question(q)
            for q in survey.questions[group[0] : group[1] + 1]
        )
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    start, end = survey.question_groups[timer["page"]["group"]]
    assert survey.question_names[start : end + 1] == ["feedback"]


@pytest.mark.parametrize(
    ("first", "last", "submit", "count"),
    [
        (
            "#EditSection, TimingFirstClick#",
            "#EditSection, TimingLastClick#",
            "#EditSection, TimingPageSubmit#",
            "#EditSection, TimingClickCount#",
        ),
        ("最初のクリック", "最後のクリック", "ページ滞在時間", "クリック数"),
        ("Erster Klick", "Letzter Klick", "Seite absenden", "Auf Anzahl klicken"),
        ("Premier clic", "Dernier clic", "Envoi de page", "Cliquer sur le compte"),
        ("Primer clic", "Último clic", "Envío de página", "Recuento de clics"),
        ("Eerste klik", "Laatste klik", "Pagina Indienen", "Aantal klikken"),
        ("Primo clic", "Ultimo clic", "Inoltra pagina", "Conteggio clic"),
    ],
)
def test_localized_timer_metrics_keep_original_export_ids(first, last, submit, count):
    data, _, raw = source()
    raw["Choices"] = {
        key: {"Display": label}
        for key, label in [("7", count), ("11", last), ("5", submit), ("8", first)]
    }
    (timer,) = import_qsf(data).humanize_schema["survey"]["page_timers"]
    assert timer["source"] == {
        "qid": "QID3",
        "export_tag": "ReadTime",
        "choice_ids": {
            "first_click": "8",
            "last_click": "11",
            "page_submit": "5",
            "click_count": "7",
        },
    }


@pytest.mark.parametrize("label", ["#EditSection, OtherMetric#", "Envoi de page"])
def test_unrecognized_or_duplicate_localized_metrics_require_review(label):
    data, _, raw = source()
    raw["Choices"]["4"]["Display"] = label
    result = import_qsf(data)
    assert result.humanize_schema is None
    assert "Unrecognized or duplicate timing metric" in result.page_timers[0]["reason"]


@pytest.mark.parametrize(
    ("selector", "direction", "visible", "minimum", "maximum", "start"),
    [
        ("I", "Incrementing", True, 0, 0, 300),
        ("PageTimer", "Incrementing", True, 5, 0, 300),
        ("D", "Decrementing", True, 2, 10, 10),
        ("PageTimer", "Decrementing", True, 5, 10, 10),
        ("D", "Decrementing", False, 85, 90, 12),
        ("I", "Incrementing", False, 2, 10, 300),
    ],
)
def test_explicit_clock_controls_match_native_display(
    selector, direction, visible, minimum, maximum, start
):
    data, _, raw = source()
    raw.update(
        Selector=selector,
        Configuration={
            "MinSeconds": minimum,
            "MaxSeconds": maximum,
            "ShowTimer": visible,
            "CountDirection": direction,
            "Seconds": start,
        },
    )
    (timer,) = import_qsf(data).humanize_schema["survey"]["page_timers"]
    assert (
        timer["min_seconds"],
        timer["auto_advance_seconds"],
        timer["show_timer"],
    ) == (minimum, maximum or None, visible)
    assert timer["source"]["choice_ids"] == {"page_submit": "3", "click_count": "4"}


@pytest.mark.parametrize(
    ("selector", "config"),
    [
        ("I", {"CountDirection": "Decrementing"}),
        ("I", {"CountDirection": "Incrementing", "ShowTimer": None}),
        ("D", {"Seconds": 20}),
        ("D", {"ShowTimer": False, "CountDirection": "Incrementing"}),
        ("D", {"ShowTimer": True, "CountDirection": "Decrementing"}),
    ],
)
def test_ambiguous_or_independent_legacy_clocks_require_review(selector, config):
    data, _, raw = source()
    raw.update(Selector=selector, Configuration=config)
    assert import_qsf(data).humanize_schema is None


@pytest.mark.parametrize(
    ("selector", "direction", "maximum", "start", "display"),
    [
        ("I", "Incrementing", 20, 30, {"direction": "up"}),
        ("PageTimer", "Incrementing", 5, 0, {"direction": "up"}),
        ("D", "Decrementing", 20, 19, {"direction": "down", "start_seconds": 19}),
        (
            "PageTimer",
            "Decrementing",
            0,
            30,
            {"direction": "down", "start_seconds": 30},
        ),
        ("D", "Decrementing", 5, 0, {"direction": "down", "start_seconds": 0}),
    ],
)
def test_visible_clock_independent_from_navigation(
    selector, direction, maximum, start, display
):
    data, _, raw = source()
    raw.update(
        Selector=selector,
        Configuration={
            "MinSeconds": 2,
            "MaxSeconds": maximum,
            "ShowTimer": True,
            "CountDirection": direction,
            "Seconds": start,
        },
    )
    (timer,) = import_qsf(data).humanize_schema["survey"]["page_timers"]
    assert timer["show_timer"] == display
    assert timer["auto_advance_seconds"] == (maximum or None)
    assert timer["min_seconds"] == 2
    assert timer["source"]["choice_ids"] == {"page_submit": "3", "click_count": "4"}


@pytest.mark.parametrize(
    ("start", "deadline", "display"),
    [
        (20, 20, True),
        ("5.25", 10, {"direction": "down", "start_seconds": 5.25}),
        (180, 0, {"direction": "down", "start_seconds": 180}),
    ],
)
def test_page_timer_with_only_countdown_origin(start, deadline, display):
    data, _, raw = source()
    config = dict(ShowTimer=True, Seconds=start, MinSeconds=2, MaxSeconds=deadline)
    raw["Configuration"] = config
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    assert timer["show_timer"] == display
    assert timer["auto_advance_seconds"] == (deadline or None)
    assert timer["min_seconds"] == 2
    config["CountDirection"] = "Decrementing"
    assert report.page_timers == import_qsf(data).page_timers


def archived_source():
    data, block, timer = source()
    block["BlockElements"].remove({"Type": "Question", "QuestionID": "QID1"})
    live = {
        "ID": "BL_live",
        "Description": "Live",
        "BlockElements": [{"Type": "Question", "QuestionID": "QID1"}],
    }
    data["SurveyElements"][2]["Payload"].append(live)
    data["SurveyElements"][3]["Payload"]["Flow"][0]["ID"] = "BL_live"
    return data, block, timer


def test_unused_timed_block_is_independently_reloadable(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    data, block, _ = archived_source()
    ordinary = import_qsf(data)
    report = import_qsf(data, include_archived_questions=True)
    assert report.humanize_schema == ordinary.humanize_schema == {"questions": {}}
    assert report.survey.to_dict() == ordinary.survey.to_dict()
    assert report.survey.question_names == ["consent"]
    assert report.archived_questions.survey.question_names == ["feedback"]
    archived = report.archived_questions.timed_blocks["BL_1"]
    (timer,) = archived.page_timers
    assert (timer["qid"], timer["source_page"], timer["flow_id"]) == ("QID3", 2, None)
    assert timer["timer"]["source"]["export_tag"] == "ReadTime"
    source_path, output = tmp_path / "timed.qsf", tmp_path / "live.json"
    source_path.write_text(json.dumps(data))
    receipt = CliRunner().invoke(
        app,
        [
            "surveys",
            "import-qsf",
            str(source_path),
            "-o",
            str(output),
            "--include-archived-questions",
        ],
    )
    assert receipt.exit_code == 0, receipt.output
    artifact = json.loads((tmp_path / "live.json.qsf-report.json").read_text())[
        "archived_questions"
    ]["timed_blocks"]["BL_1"]
    survey = Survey.from_dict(artifact["survey"])
    assert artifact["humanize_schema"]["survey"]["page_timers"] == [timer["timer"]]
    assert survey.question_groups[timer["timer"]["page"]["group"]] == (0, 0)
    assert survey.question_names == ["feedback"]


@pytest.mark.parametrize(
    "change", ["trash", "orphan", "repeated", "dynamic_page", "missing_member"]
)
def test_archived_timer_needs_an_unambiguous_intact_source_block(change):
    data, block, raw = archived_source()
    elements = block["BlockElements"]
    if change == "trash":
        block["Type"] = "Trash"
    elif change == "orphan":
        elements.pop()
    elif change == "repeated":
        elements.append(dict(elements[-1]))
    elif change == "dynamic_page":
        block["Options"] = {"RandomizeQuestions": "Advanced"}
    else:
        elements.append({"Type": "Question", "QuestionID": "QID_missing"})
    report = import_qsf(data, include_archived_questions=True)
    assert not report.archived_questions.timed_blocks
    assert not report.page_timers


def test_automatic_advance_can_precede_manual_navigation():
    data, _, raw = source()
    raw["Configuration"] = {"MinSeconds": 10, "MaxSeconds": 6}
    (timer,) = import_qsf(data).humanize_schema["survey"]["page_timers"]
    assert (timer["min_seconds"], timer["auto_advance_seconds"]) == (10, 6)


def test_archived_cli_uses_response_maps_local_to_each_timed_block(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    data, block, _ = archived_source()
    elements = data["SurveyElements"]
    prompt = elements[0]["Payload"]
    prompt.update(
        QuestionType="MC",
        Selector="MAVR",
        DataExportTag="pick",
        Choices={"7": {"Display": "Blue"}, "9": {"Display": "Green"}},
        ChoiceOrder=["7", "9"],
    )
    orphan = dict(
        prompt,
        QuestionID="QIDunused",
        Choices={"1": {"Display": "Red"}, "2": {"Display": "Gray"}},
        ChoiceOrder=["1", "2"],
    )
    ranking = dict(
        prompt,
        QuestionID="QIDrank",
        DataExportTag="ranked",
        QuestionType="RO",
        Selector="RB",
        Validation={"Settings": {"Type": "Consecutive"}},
    )
    elements.insert(
        0, {"Element": "SQ", "PrimaryAttribute": "QIDunused", "Payload": orphan}
    )
    elements.append(
        {"Element": "SQ", "PrimaryAttribute": "QIDrank", "Payload": ranking}
    )
    block["BlockElements"].append({"Type": "Question", "QuestionID": "QIDrank"})
    source, output = tmp_path / "maps.qsf", tmp_path / "live.json"
    source.write_text(json.dumps(data))
    receipt = CliRunner().invoke(
        app,
        [
            "surveys",
            "import-qsf",
            str(source),
            "-o",
            str(output),
            "--include-archived-questions",
        ],
    )
    assert receipt.exit_code == 0, receipt.output
    bank = json.loads((tmp_path / "live.json.qsf-report.json").read_text())[
        "archived_questions"
    ]
    saved = bank["timed_blocks"]["BL_1"]
    assert bank["checkboxes"]["pick"]["choices"] == {"1": "Red", "2": "Gray"}
    assert saved["checkboxes"]["pick"]["choices"] == {"7": "Blue", "9": "Green"}
    assert saved["rankings"]["ranked"]["choices"] == {"7": "Blue", "9": "Green"}


@pytest.mark.parametrize("value", [False, "false", True])
def test_timer_respects_explicit_even_presentation_setting(value):
    data, _, raw = source()
    expected = import_qsf(data).humanize_schema
    raw["Randomization"] = {
        "Type": "None",
        "Advanced": None,
        "TotalRandSubset": "",
        "EvenPresentation": value,
    }
    report = import_qsf(data)
    assert report.humanize_schema == (None if value is True else expected)
    assert raw["Randomization"]["EvenPresentation"] == value


def test_explicit_timer_defaults_produce_the_same_page_and_export_settings():
    data, _, raw = source()
    expected = import_qsf(data).humanize_schema
    raw.update(
        Validation={"Settings": {"Type": "None"}},
        Randomization={"Advanced": None, "Type": "None", "TotalRandSubset": ""},
        Language={
            "ES": [],
            "FR": {},
            "EN": {
                "QuestionText": "Timing",
                "Choices": {"4": {"Display": "Click Count"}},
            },
        },
    )
    assert import_qsf(data).humanize_schema == expected
    for key, value in [
        ("Validation", {"Settings": {"Type": "None", "ForceResponse": "ON"}}),
        ("Randomization", {"Advanced": None, "Type": "All", "TotalRandSubset": ""}),
        ("Language", {"DE": {"QuestionText": "Zeit"}}),
        ("Language", {"EN": {"Choices": {"4": {"Display": "Last Click"}}}}),
        ("Language", {"EN": {"Choices": {"5": {"Display": "Click Count"}}}}),
        ("Language", {"EN": {"QuestionJS": "custom()"}}),
    ]:
        changed = deepcopy(data)
        changed["SurveyElements"][-1]["Payload"][key] = value
        assert import_qsf(changed).humanize_schema is None


@pytest.mark.parametrize("show_timer", [None, False, "0"])
def test_localized_hidden_timer_title_round_trips_as_source_metadata(show_timer):
    data, _, raw = source()
    if show_timer is None:
        del raw["Configuration"]["ShowTimer"]
    else:
        raw["Configuration"]["ShowTimer"] = show_timer
    expected = import_qsf(data).humanize_schema
    raw["Language"] = {
        "JA": {"QuestionText": "時間"},
        "PT": {"QuestionText": "<p>Cronômetro</p>"},
        "IT": {"QuestionText": '<span style="font-size:13px;">Tempo</span>'},
    }
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    assert timer["show_timer"] is False
    assert report.humanize_schema == expected
    question = next(
        q for q in report.source.to_dict()["questions"] if q["id"] == "QID3"
    )
    assert question["metadata"]["qsf_language"] == raw["Language"]


@pytest.mark.parametrize(
    "overlay",
    [
        {"QuestionText": "${e://Field/title}"},
        {"QuestionText": '<img src="title.png">'},
        {"QuestionText": {"Value": "Zeit"}},
        {"QuestionText": "Zeit", "Choices": {"4": {"Display": "Last Click"}}},
        {"QuestionText": "Zeit", "Configuration": {"MinSeconds": 5}},
    ],
)
def test_hidden_timer_rejects_dynamic_titles_or_changed_locale_behavior(overlay):
    data, _, raw = source()
    raw["Configuration"]["ShowTimer"] = False
    raw["Language"] = {"DE": overlay}
    assert import_qsf(data).humanize_schema is None


def test_discarded_timer_round_trips_and_binds_only_to_chosen_group(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app
    from edsl.interop.qsf import bind_timer_to_group

    data, block, raw = archived_source()
    block["Type"] = "Trash"
    block["BlockElements"][-1]["SkipLogic"] = [
        {
            "Condition": "LessThan",
            "Value": "4.5",
            "QuestionID": "QID3",
            "ChoiceLocator": "q://QID3/ChoiceNumericEntryValue/3",
            "SkipToDestination": "ENDOFSURVEY",
        }
    ]
    path, output = tmp_path / "source.qsf", tmp_path / "live.ep"
    path.write_text(json.dumps(data))
    receipt = CliRunner().invoke(
        app,
        [
            "surveys",
            "import-qsf",
            str(path),
            "-o",
            str(output),
            "--include-archived-questions",
        ],
    )
    assert receipt.exit_code == 0, receipt.output
    doc = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())
    archived = doc["archived_questions"]
    assert doc["page_timers"] == [] and doc["humanize_schema"] == {"questions": {}}
    assert not archived["timed_blocks"] and archived["humanize_schema"] == {
        "questions": {}
    }
    ((qid, template),) = archived["timer_templates"].items()
    assert qid == "QID3" and "page" not in template
    assert template["min_seconds"] == 2 and template["auto_advance_seconds"] == 10.5
    assert (
        template["show_timer"] is True
        and template["end_if_submit_before_seconds"] == 4.5
    )
    assert template["source"] == {
        "qid": qid,
        "export_tag": "ReadTime",
        "choice_ids": {"page_submit": "3", "click_count": "4"},
    }
    assert template["metrics"] == ["page_submit", "click_count"]
    active = bind_timer_to_group(template, "chosen")
    assert active["page"] == {"group": "chosen"} and "page" not in template
    active["source"]["choice_ids"].clear()
    assert template["source"]["choice_ids"]
    with pytest.raises(ValueError):
        bind_timer_to_group(template, "")
    with pytest.raises(ValueError):
        bind_timer_to_group(active, "different")


@pytest.mark.parametrize(
    "kind",
    [
        "active",
        "unused",
        "unplaced",
        "shared",
        "conditional",
        "script",
        "custom_skip",
        "unknown_choice",
    ],
)
def test_deleted_timer_templates_require_unambiguous_discarded_controls(kind):
    data, block, raw = archived_source()
    block["Type"] = "Trash"
    element = block["BlockElements"][-1]
    if kind == "active":
        data["SurveyElements"][3]["Payload"]["Flow"].append(
            {"Type": "Block", "ID": "BL_1"}
        )
    elif kind == "unused":
        block["Type"] = "Standard"
    elif kind == "unplaced":
        block["BlockElements"].pop()
    elif kind == "shared":
        data["SurveyElements"][2]["Payload"][-1]["BlockElements"].append(dict(element))
    elif kind == "conditional":
        raw["DisplayLogic"] = {"Type": "BooleanExpression"}
    elif kind == "script":
        raw["QuestionJS"] = "customTimer()"
    elif kind == "custom_skip":
        element["SkipLogic"] = [{"Condition": "Other"}]
    else:
        raw["Choices"]["4"]["DisplayLogic"] = {"custom": True}
    report = import_qsf(data, include_archived_questions=True)
    assert not report.archived_questions.timer_templates


@pytest.mark.parametrize(
    "order, supported",
    [
        ([3, 1, 2], True),
        (["2", "1", "3", "8"], True),
        ([1, 2, 8], False),
        ([1, 2, 2, 3], False),
        ([1, 2, 99], False),
        ([], False),
    ],
)
def test_deleted_timer_metric_order_retains_legacy_count(order, supported):
    data, block, raw = archived_source()
    block["Type"] = "Trash"
    raw["ChoiceOrder"] = order
    raw["Choices"] = {
        "1": {"Display": "First Click"},
        "2": {"Display": "Last Click"},
        "3": {"Display": "Page Submit"},
        "8": {"Display": "#QuestionText, TimingClickCount#"},
    }
    original = deepcopy(data)
    report = import_qsf(data, include_archived_questions=True)
    assert data == original and not report.page_timers
    templates = report.archived_questions.timer_templates
    if supported:
        template = templates["QID3"]
        assert "page" not in template
        assert template["metrics"] == [
            "first_click",
            "last_click",
            "page_submit",
            "click_count",
        ]
        assert template["source"]["choice_ids"]["click_count"] == "8"
    else:
        assert not templates
        assert any(
            "unresolved metric order" in d.message
            for d in report.archived_questions.diagnostics
        )


def assigned_page(values=("left", "right")):
    from tests.surveys.test_qsf_native_randomization import instrument, randomizer

    data = instrument(groups=(("left", "right"),))
    elements = data["SurveyElements"]
    root = elements[-1]["Payload"]
    block = elements[-2]["Payload"][0]
    rows = [
        {"Type": "EmbeddedData", "EmbeddedData": [{"Field": "arm", "Value": value}]}
        for value in values
    ]
    root["Flow"].insert(0, randomizer(rows, SubSet=1, EvenPresentation=True))
    for element in elements[:2]:
        question = element["Payload"]
        question["DisplayLogic"] = {
            "Type": "BooleanExpression",
            "0": {
                "Type": "If",
                "0": {
                    "Type": "Expression",
                    "LogicType": "EmbeddedField",
                    "LeftOperand": "arm",
                    "Operator": "EqualTo",
                    "RightOperand": question["DataExportTag"],
                },
            },
        }
    timer = source()[2]
    elements.append({"Element": "SQ", "PrimaryAttribute": "QID3", "Payload": timer})
    block["BlockElements"].append({"Type": "Question", "QuestionID": "QID3"})
    return data


def test_assigned_prompts_share_the_source_timer_after_reload():
    report = import_qsf(assigned_page())
    survey = Survey.from_dict(report.survey.to_dict())
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    first = survey.next_group()
    assert first["question_names"] == ["qsf_arm"]
    for row in report.scenario_list:
        page = survey.next_group(first["group_name"], {"qsf_arm": row["arm"]})
        assert page["group_name"] == timer["page"]["group"]
        assert page["question_names"] == [row["arm"]]


@pytest.mark.parametrize("case", ["uncovered", "conjunction", "different_fields"])
def test_incomplete_assigned_page_allows_empty_routes(case):
    data = assigned_page(
        ("left", "right", "uncovered") if case == "uncovered" else ("left", "right")
    )
    elements = data["SurveyElements"]
    group = elements[1]["Payload"]["DisplayLogic"]["0"]
    if case in {"conjunction", "different_fields"}:
        draw = next(e["Payload"] for e in elements if e["Element"] == "FL")["Flow"][0]
        for child in draw["Flow"]:
            field = child["EmbeddedData"][0]
            child["EmbeddedData"].append({"Field": "other", "Value": field["Value"]})
        if case == "conjunction":
            group["1"] = dict(
                group["0"], LeftOperand="other", RightOperand="left", Conjunction="And"
            )
        else:
            group["0"]["LeftOperand"] = "other"
    report = import_qsf(data)
    assert report.page_timers[0]["skip_if_empty"] is True


def branched_timed_page():
    data = assigned_page(["1", "2", "3", "4"])
    elements = data["SurveyElements"]
    flow = next(e["Payload"]["Flow"] for e in elements if e["Element"] == "FL")
    block = flow.pop()
    for e, code in zip(elements[:2], ["2", "3"]):
        e["Payload"]["DisplayLogic"]["0"]["0"]["RightOperand"] = code
    logic = elements[0]["Payload"]["DisplayLogic"]

    def wrap(child, op, bound, flow_id):
        gate = deepcopy(logic)
        gate["0"]["0"].update(Operator=op, RightOperand=bound)
        return {
            "Type": "Branch",
            "FlowID": flow_id,
            "BranchLogic": gate,
            "Flow": [child],
        }

    flow.append(
        wrap(wrap(block, "LessThan", "4", "FL_inner"), "GreaterThan", "1", "FL_outer")
    )
    return data, flow, block


@pytest.mark.parametrize("kind", ["Timing", "Meta"])
def test_nested_branch_domains_bind_only_the_reachable_prompts(kind):
    data, _, _ = branched_timed_page()
    if kind == "Meta":
        from tests.surveys.test_qsf_browser_metadata import instrument as capture_source

        data["SurveyElements"][-1]["Payload"] = capture_source()[2]
    report = import_qsf(data)
    schema = report.humanize_schema["survey"]
    if kind == "Timing":
        group = schema["page_timers"][0]["page"]["group"]
    else:
        group = schema["browser_metadata"][0]["page"]
    survey = Survey.from_dict(report.survey.to_dict())
    first = survey.next_group()["group_name"]
    for row in report.scenario_list:
        arm = row["arm"]
        result = survey.next_group(first, {"qsf_arm": arm})
        if arm in ("2", "3"):
            assert result["group_name"] == group
            assert result["question_names"] == (["left"] if arm == "2" else ["right"])
        else:
            assert not result or not result.get("question_names")


def test_branch_constraints_do_not_reach_a_sibling_placement():
    data, flow, block = branched_timed_page()
    flow.append(dict(block, FlowID="FL_again"))
    report = import_qsf(data)
    outside = next(r for r in report.page_timers if r["flow_id"] == "FL_again")
    assert outside["skip_if_empty"] is True


def test_disjunction_with_another_field_allows_the_excluded_arm_to_enter():
    data, flow, _ = branched_timed_page()
    for row in flow[0]["Flow"]:
        row["EmbeddedData"].append({"Field": "gate", "Value": "yes"})
    condition = flow[1]["BranchLogic"]["0"]
    condition["1"] = dict(
        condition["0"],
        Conjunction="Or",
        LeftOperand="gate",
        Operator="EqualTo",
        RightOperand="yes",
    )
    report = import_qsf(data)
    assert report.page_timers[0]["skip_if_empty"] is True


def test_grouped_prompt_covers_all_remaining_branch_values():
    data, flow, _ = branched_timed_page()
    flow[1]["Flow"] = flow[1]["Flow"][0]["Flow"]  # Arms 2, 3 and 4 now reach the block.
    group = data["SurveyElements"][1]["Payload"]["DisplayLogic"]["0"]
    group["1"] = dict(group["0"], Conjunction="Or", RightOperand="4")
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    survey = Survey.from_dict(report.survey.to_dict())
    page = survey.next_group(survey.next_group()["group_name"], {"qsf_arm": "4"})
    assert page["group_name"] == timer["page"]["group"]
    assert page["question_names"] == ["right"]


@pytest.mark.parametrize("service_first", [True, False])
def test_only_a_draw_after_an_opaque_action_establishes_its_page_values(service_first):
    data = assigned_page(["left", "right"])
    flow = next(
        e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL"
    )
    flow.insert(
        0 if service_first else 1, {"Type": "WebService", "FlowID": "FL_service"}
    )
    report = import_qsf(data, allocation_scope="web_service")
    (timer,) = report.page_timers
    if service_first:
        assert timer["timer"]["source"]["qid"] == "QID3"
    else:
        assert "no always-visible" in timer["reason"]


def test_conditional_assignment_can_leave_the_timed_page_empty():
    data = assigned_page()
    elements = data["SurveyElements"]
    flow = next(e["Payload"] for e in elements if e["Element"] == "FL")["Flow"]
    # This prefix field can gate the draw. Respondents who bypass the draw
    # have neither of the two values referenced by the timed prompts.
    draw = flow.pop(0)
    branch_test = deepcopy(elements[0]["Payload"]["DisplayLogic"])
    branch_test["0"]["0"].update(LeftOperand="gate", RightOperand="yes")
    from tests.surveys.test_qsf_native_randomization import randomizer

    gates = [
        {"Type": "EmbeddedData", "EmbeddedData": [{"Field": "gate", "Value": value}]}
        for value in ("yes", "no")
    ]
    flow[:0] = [
        randomizer(gates, name="FL_gate", SubSet=1, EvenPresentation=True),
        {"Type": "Branch", "BranchLogic": branch_test, "Flow": [draw]},
    ]
    result = import_qsf(data, allocation_scope="conditional_page")
    assert any(a.get("eligibility") for a in result.assignments)
    assert "no always-visible" in result.page_timers[0]["reason"]


@pytest.mark.parametrize(
    "values,first,second,expected",
    [
        (
            ["WIUNG", "WISB", "IUNG", "ISB"],
            ("MatchesRegex", "^WI.*"),
            ("MatchesRegex", "^I.*"),
            ["left", "left", "right", "right"],
        ),
        (
            ["AIHI", "HMHI", "AILO", "HMLO"],
            ("Contains", "HI"),
            ("DoesNotContain", "HI"),
            ["left", "left", "right", "right"],
        ),
        (
            ["-2", "2", "10", "10.25"],
            ("LessThan", "10"),
            ("GreaterThanOrEqual", "10"),
            ["left", "left", "right", "right"],
        ),
        (
            ["-2", "2", "10", "10.25"],
            ("LessThanOrEqual", "10"),
            ("GreaterThan", "10"),
            ["left", "left", "left", "right"],
        ),
    ],
)
def test_embedded_comparisons_route_each_attached_row_on_the_timed_page(
    values, first, second, expected
):
    data = assigned_page(values)
    for element, (op, value) in zip(data["SurveyElements"][:2], [first, second]):
        element["Payload"]["DisplayLogic"]["0"]["0"].update(
            Operator=op, RightOperand=value
        )
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    for row, name in zip(report.scenario_list, expected, strict=True):
        page = survey.next_group(
            survey.next_group()["group_name"], {"qsf_arm": row["arm"]}
        )
        assert page["group_name"] == timer["page"]["group"]
        assert page["question_names"] == [name]


@pytest.mark.parametrize(
    "values,op,bound,extra",
    [
        (["01", "10"], "GreaterThan", "2", {}),
        (["2", "10"], ["LessThan"], "5", {}),
        (["2", "10"], "LessThanOrEqual", "02", {}),
        (["2", "unknown"], "LessThan", "10", {}),
        (["AIHI", "AILO"], "Contains", "${e://Field/suffix}", {}),
        (["AIHI", "AILO"], "Contains", "hi", {"IgnoreCase": True}),
    ],
)
def test_unresolved_embedded_comparison_keeps_page_under_review(
    values, op, bound, extra
):
    data = assigned_page(values)
    for element in data["SurveyElements"][:2]:
        element["Payload"]["DisplayLogic"]["0"]["0"].update(
            Operator=op, RightOperand=bound, **extra
        )
    report = import_qsf(data)
    assert report.humanize_schema is None
    assert "Untranslated question display predicate" in report.page_timers[0]["reason"]


def test_substring_conditions_that_leave_a_treatment_without_a_prompt():
    data = assigned_page(["AIHI", "HMHI", "OTHER"])
    for e, value in zip(data["SurveyElements"][:2], ["AI", "HM"]):
        e["Payload"]["DisplayLogic"]["0"]["0"].update(
            Operator="Contains", RightOperand=value
        )
    report = import_qsf(data)
    assert report.page_timers[0]["skip_if_empty"] is True


def test_opposite_embedded_field_tests_share_a_timer_without_exhausting_the_domain():
    data = assigned_page(values=("left", "right", "other"))
    second = data["SurveyElements"][1]["Payload"]["DisplayLogic"]["0"]["0"]
    second.update(Operator="NotEqualTo", RightOperand="left")
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    survey = Survey.from_dict(report.survey.to_dict())
    for arm in ("left", "right", "other"):
        page = survey.next_group(survey.next_group()["group_name"], {"qsf_arm": arm})
        assert page["group_name"] == timer["page"]["group"]
        assert page["question_names"] == ["left" if arm == "left" else "right"]


@pytest.mark.parametrize("same_choice", [True, False])
def test_selected_and_not_selected_must_test_the_same_choice(same_choice):
    data, block, timer, feedback = conditional_source()
    del timer["DisplayLogic"]
    del feedback["DisplayLogic"]["0"]["1"]
    other = deepcopy(feedback)
    other.update(QuestionID="QID5", DataExportTag="alternative")
    second = other["DisplayLogic"]["0"]["0"]
    second["Operator"] = "NotSelected"
    if not same_choice:
        second["ChoiceLocator"] = "q://QID1/SelectableChoice/3"
    data["SurveyElements"].append(
        {"Element": "SQ", "PrimaryAttribute": "QID5", "Payload": other}
    )
    block["BlockElements"].insert(-2, {"Type": "Question", "QuestionID": "QID5"})
    report = import_qsf(data)
    if not same_choice:
        assert report.page_timers[0]["skip_if_empty"] is True
        survey = Survey.from_dict(report.survey.to_dict())
        first = survey.next_group()["group_name"]
        assert survey.next_group(first, {"consent": "Non"})["question_names"] == ["closing"]
        assert survey.next_group(first, {"consent": "Oui"})["question_names"] == [
            "feedback", "alternative"
        ]
        return
    survey = Survey.from_dict(report.survey.to_dict())
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    for answer, prompt in [("Oui", "feedback"), ("Non", "alternative")]:
        page = survey.next_group(survey.next_group()["group_name"], {"consent": answer})
        assert page["group_name"] == timer["page"]["group"] and page[
            "question_names"
        ] == [prompt]


def fully_fixed_page():
    data, block, _ = source()
    block["BlockElements"] = [
        item for item in block["BlockElements"] if item["Type"] == "Question"
    ]
    layout = {
        "QuestionsPerPage": 0,
        "FixedOrder": {"4": "QID3", "0": "QID1", "2": "QID2"},
        "RandomizeAll": [],
        "RandomSubSet": [],
        "Undisplayed": [],
        "TotalRandSubset": 1,
    }
    block["Options"] = {
        "RandomizeQuestions": "Advanced",
        "Randomization": {"Advanced": layout, "EvenPresentation": False},
    }
    return data, block, layout


def test_fully_fixed_layout_keeps_page_and_timer_after_reload():
    data, _, _ = fully_fixed_page()
    result = import_qsf(data)
    survey = Survey.from_dict(result.survey.to_dict())
    page = survey.next_group()
    assert page["question_names"] == ["consent", "feedback"]
    (timer,) = result.humanize_schema["survey"]["page_timers"]
    assert timer["page"] == {"group": page["group_name"]}
    assert timer["source"]["qid"] == "QID3"
    assert not result.assignments


@pytest.mark.parametrize(
    "pool,marker",
    [
        (None, "QID2"),
        ("RandomizeAll", "{~Randomized~}"),
        ("RandomSubSet", "{~SubSet~}"),
    ],
)
def test_fixed_slots_set_the_served_order_and_override_manual_breaks(pool, marker):
    data, block, layout = fully_fixed_page()
    block["BlockElements"].insert(1, {"Type": "Page Break"})
    block["BlockElements"][0]["SkipLogic"] = [
        {"Condition": "Selected", "SkipToDestination": "ENDOFSURVEY"}
    ]
    layout["FixedOrder"] = {"10": "QID1", "2": marker, "9": "QID3"}
    if pool:
        layout[pool] = ["QID2"]
    snapshot = deepcopy(data)
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    survey = Survey.from_dict(report.survey.to_dict())
    page = survey.next_group()
    assert page["question_names"] == ["feedback", "consent"]
    assert timer["page"]["group"] == page["group_name"]
    assert not report.skips and not report.assignments
    assert data == snapshot
    original = next(b for b in report.source.blocks if b.id == block["ID"])
    assert original.elements[1].kind == "page_break"
    assert original.elements[0].raw["SkipLogic"]


def test_advanced_questions_per_page_binds_to_its_actual_neighbor():
    data, _, layout = fully_fixed_page()
    layout.update(QuestionsPerPage="2", FixedOrder=["QID3", "QID2", "QID1"])
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    page = survey.next_group()
    assert page["group_name"] == timer["page"]["group"]
    assert page["question_names"] == ["feedback"]
    assert survey.next_group(page["group_name"])["question_names"] == ["consent"]
    layout["QuestionsPerPage"] = 1
    isolated = import_qsf(data)
    (timer,) = isolated.page_timers
    assert isolated.survey.question_names == [
        timer["standalone_message"], "feedback", "consent"
    ]
    assert isolated.survey.question_groups[timer["timer"]["page"]["group"]] == (0, 0)


@pytest.mark.parametrize(
    "case",
    [
        "missing",
        "duplicate",
        "sample",
        "other_setting",
        "ambiguous_positions",
    ],
)
def test_similar_randomization_layouts_require_review(case):
    data, block, layout = fully_fixed_page()
    layout.update(
        {
            "missing": {"FixedOrder": ["QID1", "QID2"]},
            "duplicate": {"FixedOrder": ["QID1", "QID2", "QID2"]},
            "sample": {"RandomSubSet": ["QID1"]},
            "other_setting": {"TimingMode": "custom"},
            "ambiguous_positions": {
                "FixedOrder": {"00": "QID1", "0": "QID2", "1": "QID3"}
            },
        }[case]
    )
    result = import_qsf(data)
    assert "resolved page order" in result.page_timers[0]["reason"]


def shuffled_prompts_page():
    from tests.surveys.test_qsf_native_randomization import instrument

    data = instrument(groups=[("intro", "a", "b", "outro"), ("next_page",)])
    elements = data["SurveyElements"]
    block = elements[-2]["Payload"][0]
    timer = source()[2]
    elements.append({"Element": "SQ", "PrimaryAttribute": "QID3", "Payload": timer})
    block["BlockElements"].insert(2, {"Type": "Question", "QuestionID": "QID3"})
    layout = {
        "QuestionsPerPage": 0,
        "RandomizeAll": ["QIDb", "QIDa"],
        "RandomSubSet": [],
        "Undisplayed": [],
        "FixedOrder": [
            "QIDintro",
            "{~Randomized~}",
            "QID3",
            "{~Randomized~}",
            "QIDoutro",
        ],
    }
    block["Options"] = {
        "RandomizeQuestions": "Advanced",
        "Randomization": {"Advanced": layout},
    }
    return data, block, layout


@pytest.mark.parametrize("shuffle_timer", [False, True])
def test_same_page_shuffle_keeps_the_fixed_slots_and_source_timer(
    tmp_path, shuffle_timer
):
    data, _, layout = shuffled_prompts_page()
    if shuffle_timer:
        layout["RandomizeAll"].append("QID3")
        layout["FixedOrder"][2] = "{~Randomized~}"
    result = import_qsf(data)
    (timer,) = result.humanize_schema["survey"]["page_timers"]
    (plan,) = result.assignments
    assert plan["questions"] == ["a", "b"]
    path = str(tmp_path / "page.ep")
    result.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    seen = set()
    for seed in range(32):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        page = survey.next_group(order=order)
        assert page["group_name"] == timer["page"]["group"]
        assert page["question_names"] == order[:4]
        seen.add(tuple(page["question_names"]))
        assert survey.next_group(page["group_name"], order=order)["question_names"] == [
            "next_page"
        ]
    assert seen == {("intro", "a", "b", "outro"), ("intro", "b", "a", "outro")}


def test_shuffling_only_a_prompt_and_timer_has_one_visible_order():
    data, _, layout = shuffled_prompts_page()
    layout["RandomizeAll"] = ["QIDa", "QID3"]
    layout["FixedOrder"] = [
        "QIDintro",
        "{~Randomized~}",
        "{~Randomized~}",
        "QIDb",
        "QIDoutro",
    ]
    result = import_qsf(data)
    (timer,) = result.humanize_schema["survey"]["page_timers"]
    page = result.survey.next_group()
    assert page["group_name"] == timer["page"]["group"]
    assert page["question_names"] == ["intro", "a", "b", "outro"]
    assert not result.assignments


def test_sampled_timed_page_keeps_fixed_slots_and_does_not_ask_omitted_questions(
    tmp_path,
):
    data, _, layout = shuffled_prompts_page()
    layout.update(
        RandomSubSet=layout.pop("RandomizeAll"),
        TotalRandSubset="1",
        FixedOrder=["QIDoutro", "{~SubSet~}", "QID3", "QIDintro"],
    )
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    path = str(tmp_path / "subset.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.question_sampling["eligible_questions"] == ["a", "b"]
    seen = set()
    for seed in range(24):
        plan = survey.draw_question_plan(order_seed=seed, sampling_seed=seed)
        route = {"order": plan["order"], "unselected": plan["unselected"]}
        page = survey.next_group(**route)
        assert page["question_names"] == ["outro", *plan["sampled"], "intro"]
        assert len(plan["sampled"]) == len(plan["unselected"]) == 1
        assert page["group_name"] == timer["page"]["group"]
        assert survey.next_group(page["group_name"], **route)["question_names"] == [
            "next_page"
        ]
        seen.update(plan["sampled"])
    assert seen == {"a", "b"}


@pytest.mark.parametrize("count,balanced", [(0, False), (2, False), (1, True)])
def test_invalid_or_balanced_sample_does_not_activate_single_page_timer(
    count, balanced
):
    data, block, layout = shuffled_prompts_page()
    layout.update(
        RandomSubSet=layout.pop("RandomizeAll"),
        TotalRandSubset=count,
        FixedOrder=["QIDintro", "{~SubSet~}", "QID3", "QIDoutro"],
    )
    block["Options"]["Randomization"]["EvenPresentation"] = balanced
    report = import_qsf(data)
    assert not report.assignments
    assert "resolved page order" in report.page_timers[0]["reason"]


def test_advanced_shuffle_uses_authored_slots_and_overrides_manual_breaks():
    data, block, layout = shuffled_prompts_page()
    block["BlockElements"].insert(2, {"Type": "Page Break"})
    block["BlockElements"][0]["SkipLogic"] = {"custom": "overridden"}
    layout["RandomizeAll"] = {"9": "QIDa", "2": "QIDb"}
    layout["FixedOrder"] = {
        "11": "QIDintro",
        "1": "QIDoutro",
        "3": "{~Randomized~}",
        "8": "QID3",
        "10": "{~Randomized~}",
    }
    result = import_qsf(data)
    (timer,) = result.humanize_schema["survey"]["page_timers"]
    seen = set()
    for seed in range(16):
        order = result.survey.draw_question_plan(order_seed=seed)["order"]
        page = result.survey.next_group(order=order)
        assert page["group_name"] == timer["page"]["group"]
        seen.add(tuple(page["question_names"]))
    assert seen == {("outro", "a", "b", "intro"), ("outro", "b", "a", "intro")}
    assert block["BlockElements"][2]["Type"] == "Page Break"


@pytest.mark.parametrize(
    "case",
    [
        "sampled_timer",
        "timer_shuffled_across_fixed_prompt",
        "missing_slot",
        "script",
        "unmapped",
        "ambiguous_pool_keys",
    ],
)
def test_unresolved_pool_cannot_activate_the_timer(case):
    data, block, layout = shuffled_prompts_page()
    if case == "sampled_timer":
        layout.update(
            RandomSubSet=["QIDa", "QIDb", "QID3"],
            RandomizeAll=[],
            TotalRandSubset=2,
            FixedOrder=["QIDintro", "{~SubSet~}", "{~SubSet~}", "QIDoutro"],
        )
    elif case == "timer_shuffled_across_fixed_prompt":
        layout["RandomizeAll"].append("QID3")
        layout["FixedOrder"] = [
            "{~Randomized~}",
            "QIDintro",
            "{~Randomized~}",
            "{~Randomized~}",
            "QIDoutro",
        ]
    elif case == "missing_slot":
        layout["FixedOrder"].pop()
    elif case == "script":
        data["SurveyElements"][1]["Payload"]["QuestionJS"] = "custom();"
    elif case == "unmapped":
        data["SurveyElements"][1]["Payload"]["QuestionType"] = "UnknownType"
    else:
        layout["RandomizeAll"] = {"0": "QIDa", "00": "QIDb"}
    result = import_qsf(data)
    assert not result.assignments
    assert result.humanize_schema is None


def test_shuffled_subgroup_cannot_move_out_of_its_page():
    from edsl.surveys.exceptions import SurveyError

    data, block, layout = shuffled_prompts_page()
    block["BlockElements"].pop()
    layout["FixedOrder"].pop()
    survey = import_qsf(data).survey
    before = survey.question_order
    name = before["blocks"][0]["name"]
    with pytest.raises(SurveyError, match="split display group"):
        survey.randomize_block_order("move", {name: ["a", "b"], "tail": ["next_page"]})
    assert survey.question_order == before


def test_fixed_timer_slots_stay_on_their_authored_pages_after_reload(tmp_path):
    data, block, layout = shuffled_prompts_page()
    layout.update(
        QuestionsPerPage=2,
        FixedOrder=["{~Randomized~}", "QID3", "QIDintro", "{~Randomized~}", "QIDoutro"],
    )
    result = import_qsf(data)
    (timer,) = result.humanize_schema["survey"]["page_timers"]
    (plan,) = result.assignments
    assert plan["slot_pages"] == [["a"], ["intro", "b"], ["outro"]]
    path = str(tmp_path / "slots.ep")
    result.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    observed = set()
    for seed in range(16):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        first = survey.next_group(order=order)
        second = survey.next_group(first["group_name"], order=order)
        third = survey.next_group(second["group_name"], order=order)
        assert first["group_name"] == timer["page"]["group"]
        assert second["question_names"][0] == "intro"
        assert third["question_names"] == ["outro"]
        observed.add((first["question_names"][0], second["question_names"][1]))
        assert survey.next_group(third["group_name"], order=order)[
            "question_names"
        ] == ["next_page"]
    assert observed == {("a", "b"), ("b", "a")}


def test_fixed_page_slots_reject_a_dependency_on_an_intervening_prompt():
    from edsl import QuestionFreeText
    from edsl.surveys.exceptions import SurveyError

    survey = Survey(
        [
            QuestionFreeText(question_name=n, question_text=n)
            for n in ["first", "middle", "last"]
        ]
    )
    survey.add_question_group("first", "middle", "page_one")
    survey.add_question_group("last", "last", "page_two")
    survey.add_skip_rule("last", "{{ middle.answer }} == 'skip'")
    with pytest.raises(SurveyError, match="dependency"):
        survey.randomize_question_order(
            "pool", ["first", "last"], fixed_page_slots=True
        )
    assert not survey.question_order["blocks"]


def test_same_timer_export_tag_preserves_distinct_source_questions():
    data, block, raw = source()
    other = dict(raw, QuestionID="QID4")
    data["SurveyElements"].append(
        {"Element": "SQ", "PrimaryAttribute": "QID4", "Payload": other}
    )
    block["BlockElements"].insert(1, {"Type": "Question", "QuestionID": "QID4"})
    report = import_qsf(data)
    timers = report.humanize_schema["survey"]["page_timers"]
    assert [t["source"]["qid"] for t in timers] == ["QID4", "QID3"]
    assert {t["source"]["export_tag"] for t in timers} == {"ReadTime"}
    assert len({t["page"]["group"] for t in timers}) == 2
    block["BlockElements"][1]["QuestionID"] = "QID3"
    repeated = import_qsf(data)
    assert repeated.humanize_schema is None
    assert all("QID is repeated" in r["reason"] for r in repeated.page_timers)


def test_reused_block_retains_separate_timed_group_at_each_placement():
    data, _, _ = source()
    flow = next(
        e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL"
    )
    flow.append(dict(flow[0], FlowID="FL_again"))
    report = import_qsf(data)
    first, second = report.humanize_schema["survey"]["page_timers"]
    assert first["key"] != second["key"] and first["page"] != second["page"]
    assert [t["source"]["placement"] for t in (first, second)] == ["FL_2", "FL_again"]
    assert first["source"] | {"placement": "FL_again"} == second["source"]
    assert first["min_seconds"] == second["min_seconds"] == 2
    flow[1]["FlowID"] = flow[0]["FlowID"]
    assert import_qsf(data).humanize_schema is None


@pytest.mark.parametrize("position", [1, 2])
def test_unresolved_branch_does_not_erase_an_independent_timer_visit(position):
    data, flow, block = branched_timed_page()
    branch = flow[1]
    visit = dict(block, FlowID="FL_again")
    flow.insert(position, visit)
    original = import_qsf(data)
    expected = next(r for r in original.page_timers if r["flow_id"] == "FL_again")
    assert expected["timer"]["source"]["placement"] == "FL_again"
    branch["BranchLogic"]["0"]["0"]["LeftOperand"] = "missing"
    report = import_qsf(data)
    by_flow = {r["flow_id"]: r for r in report.page_timers}
    assert report.humanize_schema is None
    assert by_flow[block["FlowID"]]["reason"] == "Untranslated branch predicate"
    assert "timer" not in by_flow[block["FlowID"]]
    assert by_flow["FL_again"] == expected
    visit["FlowID"] = block["FlowID"]
    assert all("timer" not in r for r in import_qsf(data).page_timers)


def timed_choice_source(explicit_break=False):
    data, block, timer = source()
    elements = data["SurveyElements"]
    elements[1]["Payload"]["Validation"] = {"Settings": {"ForceResponse": "ON"}}
    follow = elements[0]["Payload"]
    guard = {
        "Type": "BooleanExpression",
        "0": {
            "Type": "If",
            "0": {
                "Type": "Expression",
                "LogicType": "Question",
                "Operator": "Selected",
                "QuestionID": "QID1",
                "ChoiceLocator": "q://QID1/SelectableChoice/7",
            },
        },
    }
    follow["DisplayLogic"] = guard
    other = deepcopy(follow)
    other.update(QuestionID="QID4", DataExportTag="other")
    other["DisplayLogic"]["0"]["0"]["ChoiceLocator"] = "q://QID1/SelectableChoice/3"
    for raw in (other, dict(timer, QuestionID="QID5", DataExportTag="ChoiceTime")):
        elements.append(
            {"Element": "SQ", "PrimaryAttribute": raw["QuestionID"], "Payload": raw}
        )
    block["BlockElements"] = [
        {"Type": "Question", "QuestionID": qid}
        for qid in ("QID1", "QID5", "QID2", "QID4", "QID3")
    ]
    if explicit_break:
        block["BlockElements"].insert(2, {"Type": "Page Break"})
    return data


@pytest.mark.parametrize("explicit_break", [False, True])
def test_exhaustive_answer_followups_keep_two_timed_stages(explicit_break, tmp_path):
    result = import_qsf(timed_choice_source(explicit_break))
    timers = result.humanize_schema["survey"]["page_timers"]
    assert [t["source"]["qid"] for t in timers] == ["QID5", "QID3"]
    assert [r["source_page"] for r in result.page_timers] == [1, 2]
    path = str(tmp_path / "choice.ep")
    result.survey.save(path, sync_coop=False)
    survey = Survey.load(path)
    first, second = (t["page"]["group"] for t in timers)
    assert survey.question_groups[first] == (0, 0)
    assert survey.question_groups[second] == (1, 2)
    for answer, name in (("Oui", "feedback"), ("Non", "other")):
        page = survey.next_group(first, {"consent.answer": answer})
        assert (page["group_name"], page["question_names"]) == (second, [name])


@pytest.mark.parametrize("explicit_break", [False, True])
@pytest.mark.parametrize("mode", [None, "OFF", "RequestResponse"])
def test_optional_choice_skips_only_the_unanswered_followup_timer(explicit_break, mode):
    data = timed_choice_source(explicit_break)
    choice = data["SurveyElements"][1]["Payload"]
    if mode is None:
        choice.pop("Validation")
    else:
        choice["Validation"]["Settings"] = {"ForceResponse": mode, "ForceResponseType": mode}
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    first, second = report.humanize_schema["survey"]["page_timers"]
    assert [first["source"]["qid"], second["source"]["qid"]] == ["QID5", "QID3"]
    assert [t.get("skip_if_empty", False) for t in report.page_timers] == [False, True]
    group = first["page"]["group"]
    for answer, expected in (("Oui", "feedback"), ("Non", "other")):
        page = survey.next_group(group, {"consent.answer": answer})
        assert page["group_name"] == second["page"]["group"]
        assert page["question_names"] == [expected]
    assert survey.next_group(group, {"consent.answer": None})["is_end"]


@pytest.mark.parametrize(
    "case", ["in_page", "overlap", "script", "checkbox", "uncovered"]
)
@pytest.mark.parametrize("timed_followup", [True, False])
def test_uncertain_followup_visits_withhold_timer(case, timed_followup):
    data = timed_choice_source()
    if not timed_followup:
        data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop()
    definitions = {
        e["PrimaryAttribute"]: e["Payload"]
        for e in data["SurveyElements"]
        if e["Element"] == "SQ"
    }
    if case == "in_page":
        definitions["QID2"]["DisplayLogic"]["inPage"] = True
    elif case == "overlap":
        definitions["QID4"]["DisplayLogic"] = deepcopy(
            definitions["QID2"]["DisplayLogic"]
        )
    elif case == "script":
        definitions["QID2"]["QuestionJS"] = "this.hideNextButton();"
    elif case == "checkbox":
        definitions["QID1"]["Selector"] = "MAVR"
    else:
        definitions["QID1"]["Choices"]["8"] = {"Display": "Other"}
        definitions["QID1"]["ChoiceOrder"].append("8")
    report = import_qsf(data)
    if case == "uncovered" and timed_followup:
        first, second = report.page_timers
        assert second["skip_if_empty"]
        group = first["timer"]["page"]["group"]
        assert report.survey.next_group(group, {"consent.answer": "Other"})["is_end"]
        assert report.survey.next_group(group, {"consent.answer": "Non"})["question_names"] == ["other"]
    else:
        assert report.page_timers and all("reason" in t for t in report.page_timers)


def test_untimed_decision_can_lead_to_a_timed_followup():
    data = timed_choice_source()
    data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop(1)
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    assert report.survey.question_groups[timer["page"]["group"]] == (1, 2)


def test_timed_slots_move_with_their_complete_block(tmp_path):
    from tests.surveys.test_qsf_native_randomization import randomizer

    data, _, layout = shuffled_prompts_page()
    layout.update(
        QuestionsPerPage=2,
        FixedOrder=["{~Randomized~}", "QID3", "QIDintro", "{~Randomized~}", "QIDoutro"],
    )
    flow = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    flow["Flow"] = [randomizer(flow["Flow"], EvenPresentation=True)]
    report = import_qsf(data)
    timer, = report.humanize_schema["survey"]["page_timers"]
    path = tmp_path / "nested.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    outcomes = set()
    for seed in range(32):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        pages = []
        page = survey.next_group(order=order)
        while not page["is_end"]:
            pages.append((page["group_name"], page["question_names"]))
            assert len(pages) <= 4
            page = survey.next_group(page["group_name"], order=order)
        assert len(pages) == 4
        other_first = pages[0][1] == ["next_page"]
        other_index = 0 if other_first else -1
        assert pages.pop(other_index)[1] == ["next_page"]
        assert pages[0][0] == timer["page"]["group"]
        first, = pages[0][1]
        assert pages[1][1][0] == "intro"
        assert {first, pages[1][1][1]} == {"a", "b"}
        assert pages[2][1] == ["outro"]
        outcomes.add((other_first, first))
    assert outcomes == {(position, name) for position in (False, True) for name in ("a", "b")}


def test_moving_page_slot_block_cannot_split_a_page():
    from edsl import QuestionFreeText
    from edsl.surveys.exceptions import SurveyError

    survey = Survey([QuestionFreeText(question_name=q, question_text=q) for q in ("a", "b", "c")])
    survey.add_question_group("a", "a", "first")
    survey.add_question_group("b", "c", "second")
    survey.randomize_question_order("pool", ["a", "b"], fixed_page_slots=True)
    with pytest.raises(SurveyError, match="split.*(group|page)|intersects display group"):
        survey.randomize_block_order("both", {"pool": ["a", "b"], "tail": ["c"]})


def test_permuted_page_slots_can_be_drawn_as_a_whole_block():
    from edsl import QuestionFreeText

    names = ["a", "b", "c", "d", "other"]
    survey = Survey([QuestionFreeText(question_name=q, question_text=q) for q in names])
    survey.add_question_group("a", "b", "first")
    survey.add_question_group("c", "d", "second")
    survey.add_question_group("other", "other", "last")
    survey.randomize_question_order("pool", names[:4], fixed_page_slots=True)
    survey.randomize_block_order("sections", {"pool": names[:4], "tail": ["other"]}, sample_size=1)
    first_pages = set()
    for seed in range(32):
        plan = survey.draw_question_plan(order_seed=seed, sampling_seed=seed)
        order = plan["order"]
        page = survey.next_group(order=order, unselected=plan["unselected"])
        first_pages.add(page["group_name"])
        assert page["question_names"] == order[:2]
        if page["group_name"] == "first":
            following = survey.next_group("first", order=order, unselected=plan["unselected"])
            assert following["group_name"] == "second"
            assert following["question_names"] == order[2:]
    assert first_pages == {"first", "last"}


def test_imported_timer_and_conditional_followup_share_a_rendered_group():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from tests.surveys.test_qsf_prior_page_display import local_display_source

    data = local_display_source()
    elements = data["SurveyElements"]
    elements[2]["Payload"]["DisplayLogic"]["inPage"] = True
    _, _, raw = source()
    elements[-2]["Payload"][1]["BlockElements"].append(
        {"Type": "Question", "QuestionID": raw["QuestionID"]}
    )
    elements.append({"Element": "SQ", "PrimaryAttribute": raw["QuestionID"], "Payload": raw})
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, report.humanize_schema)
    settings = report.humanize_schema["survey"]
    assert settings["in_page_conditions"]["followup"] == {"source": "choice", "option": "Yes"}
    timer, = settings["page_timers"]
    assert timer["source"]["qid"] == raw["QuestionID"]
    start, end = survey.question_groups[timer["page"]["group"]]
    assert survey.question_names[start:end + 1] == ["choice", "followup"]


def test_two_timed_subsets_keep_fixed_prompts_and_page_timers_after_reload(tmp_path):
    from tests.surveys.test_qsf_native_randomization import instrument, set_options

    pools = [("a", "b", "c"), ("d", "e", "f")]
    data = instrument([[f"start{i}", *pool, f"end{i}"] for i, pool in enumerate(pools)])
    elements = data["SurveyElements"]
    blocks = elements[-2]["Payload"]
    timers = []
    for i, pool in enumerate(pools):
        qid = f"QIDtimer{i}"
        settings = set_options(data, pool, 2, index=i)
        layout = settings["Randomization"]["Advanced"]
        layout.update(
            QuestionsPerPage=0,
            FixedOrder=[f"QIDstart{i}", *layout["FixedOrder"], qid, f"QIDend{i}"],
        )
        blocks[i]["BlockElements"].append({"Type": "Question", "QuestionID": qid})
        timer = dict(source()[2], QuestionID=qid, DataExportTag=f"read{i}")
        timers.append({"Element": "SQ", "PrimaryAttribute": qid, "Payload": timer})
    elements.extend(timers)
    report = import_qsf(data)
    pages = report.humanize_schema["survey"]["page_timers"]
    assert len(pages) == 2
    path = tmp_path / "independent.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    seen = set()
    for seed in range(64):
        plan = survey.draw_question_plan(sampling_seed=seed, order_seed=5)
        assert plan == report.survey.draw_question_plan(sampling_seed=seed, order_seed=5)
        assert len(plan["unselected"]) == 2
        seen.add(tuple(plan["unselected"]))
        args = {"order": plan["order"], "unselected": plan["unselected"]}
        page = survey.next_group(**args)
        for i, pool in enumerate(pools):
            assert page["group_name"] == pages[i]["page"]["group"]
            start, left, right, end = page["question_names"]
            assert (start, end) == (f"start{i}", f"end{i}")
            assert {left, right} == set(pool) - set(plan["unselected"])
            page = survey.next_group(page["group_name"], **args)
        assert page["is_end"]
    assert seen == {(x, y) for x in pools[0] for y in pools[1]}


def factorial_page():
    from tests.surveys.test_qsf_native_randomization import instrument, randomizer

    names = ["left_a", "right_a", "left_b", "right_b"]
    data = instrument(groups=[names])
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    block = elements[-2]["Payload"][0]
    alternatives = [
        {
            "Type": "EmbeddedData",
            "EmbeddedData": [
                {"Field": "arm", "Value": arm},
                {"Field": "variant", "Value": variant},
            ],
        }
        for arm in ("left", "right")
        for variant in ("a", "b")
    ]
    flow.insert(0, randomizer(alternatives, SubSet=1))
    template = assigned_page()["SurveyElements"][0]["Payload"]["DisplayLogic"]
    for item, name in zip(elements, names):
        arm, variant = name.split("_")
        logic = deepcopy(template)
        group = logic["0"]
        group["0"]["RightOperand"] = arm
        group["1"] = dict(
            group["0"], Conjunction="And", LeftOperand="variant", RightOperand=variant
        )
        item["Payload"]["DisplayLogic"] = logic
    block["BlockElements"].append({"Type": "Question", "QuestionID": "QID3"})
    elements.append({"Element": "SQ", "PrimaryAttribute": "QID3", "Payload": source()[2]})
    return data


@pytest.mark.parametrize("kind", ["Timing", "Meta"])
def test_two_assignments_cover_each_visible_page_after_reload(kind):
    data = factorial_page()
    if kind == "Meta":
        from tests.surveys.test_qsf_browser_metadata import instrument as capture
        data["SurveyElements"][-1]["Payload"] = capture()[2]
    report = import_qsf(data)
    schema = report.humanize_schema["survey"]
    if kind == "Timing":
        group = schema["page_timers"][0]["page"]["group"]
    else:
        group = schema["browser_metadata"][0]["page"]
    survey = Survey.from_dict(report.survey.to_dict())
    assert len(report.scenario_list) == 4
    for row in report.scenario_list:
        answers = {f"qsf_{k}": row[k] for k in ("arm", "variant")}
        page = survey.next_group(survey.next_group()["group_name"], answers)
        assert page["group_name"] == group
        assert page["question_names"] == [f"{row['arm']}_{row['variant']}"]


@pytest.mark.parametrize("missing", ["duplicate", "unknown_field", "unsupported_operator"])
def test_incomplete_factorial_page_requires_resolved_inputs(missing):
    data = factorial_page()
    last = data["SurveyElements"][3]["Payload"]["DisplayLogic"]["0"]["1"]
    if missing == "duplicate":
        last["RightOperand"] = "a"
    elif missing == "unknown_field":
        # An undeclared custom field is an external contact input. A
        # platform-owned field still has no provider in this survey.
        last["LeftOperand"] = "Q_Unknown"
    else:
        last["Operator"] = "UnknownOperator"
    report = import_qsf(data)
    if missing != "duplicate":
        assert "timer" not in report.page_timers[0]
        return
    assert report.page_timers[0]["skip_if_empty"] is True
    survey = Survey.from_dict(report.survey.to_dict())
    first = survey.next_group()["group_name"]
    assert survey.next_group(first, {"qsf_arm": "right", "qsf_variant": "b"})["is_end"]
    page = survey.next_group(first, {"qsf_arm": "right", "qsf_variant": "a"})
    assert page["question_names"] == ["right_a", "right_b"]


def test_empty_route_skips_browser_capture_after_reload():
    from tests.surveys.test_qsf_browser_metadata import instrument as capture

    data = assigned_page(("left", "right", "other"))
    data["SurveyElements"][-1]["Payload"] = capture()[2]
    report = import_qsf(data)
    assert report.browser_metadata[0]["skip_if_empty"] is True
    capture, = report.humanize_schema["survey"]["browser_metadata"]
    survey = Survey.from_dict(report.survey.to_dict())
    first = survey.next_group()["group_name"]
    for arm in ("left", "right"):
        page = survey.next_group(first, {"qsf_arm": arm})
        assert page["group_name"] == capture["page"]
        assert page["question_names"] == [arm]
    assert survey.next_group(first, {"qsf_arm": "other"})["is_end"]

    # A separately conditional capture must still match all visible routes.
    data["SurveyElements"][-1]["Payload"]["DisplayLogic"] = deepcopy(
        data["SurveyElements"][0]["Payload"]["DisplayLogic"]
    )
    report = import_qsf(data)
    assert "browser_metadata" not in report.humanize_schema.get("survey", {})
    assert "different display predicates" in report.browser_metadata[0]["reason"]


def test_timed_page_uses_latest_stratified_draw_and_allows_a_blank():
    data = assigned_page(("A", "B", "control"))
    elements = data["SurveyElements"]
    flow = next(e["Payload"]["Flow"] for e in elements if e["Element"] == "FL")
    entry = flow[0]
    entry["FlowID"] = "FL_entry"
    for i, child in enumerate(entry["Flow"]):
        child.update(FlowID=f"FL_store_{i}")
        child["EmbeddedData"][0]["Field"] = "store"
    for i, store in enumerate(("A", "B")):
        guard = deepcopy(elements[0]["Payload"]["DisplayLogic"])
        guard["0"]["0"].update(LeftOperand="store", RightOperand=store)
        draw = deepcopy(entry)
        draw.update(FlowID=f"FL_draw_{i}", Flow=draw["Flow"][:2])
        for j, child in enumerate(draw["Flow"]):
            child.update(FlowID=f"FL_arm_{i}_{j}")
            child["EmbeddedData"][0].update(Field="arm", Value=("left", "right")[j])
        flow.insert(i + 1, dict(
            Type="Branch", FlowID=f"FL_gate_{i}", BranchLogic=guard, Flow=[draw]
        ))
    report = import_qsf(data, allocation_scope="strata")
    assert report.page_timers[0]["skip_if_empty"] is True
    _, east, west = report.assignments
    assert east["fields"]["arm"] != west["fields"]["arm"]
    survey = Survey.from_dict(report.survey.to_dict())
    group = report.page_timers[0]["timer"]["page"]["group"]
    previous = west["fields"]["arm"]
    name = next(g for g, (a, b) in survey.question_groups.items()
                if previous in survey.question_names[a:b + 1])
    for value in ("left", "right", ""):
        page = survey.next_group(name, {previous: value})
        if value:
            assert page["group_name"] == group and page["question_names"] == [value]
        else:
            assert page["is_end"]


def test_joint_coverage_limits_only_referenced_domains():
    from edsl.interop.qsf.timing import covers_field_combinations

    guards = [
        e["Payload"]["DisplayLogic"]
        for e in factorial_page()["SurveyElements"][:4]
    ]
    many = {str(i) for i in range(10000)}
    domains = {"arm": {"left", "right"}, "variant": {"a", "b"}, "unused": many}
    assert covers_field_combinations(guards, domains)
    assert not covers_field_combinations(guards, dict(domains, variant=many))
    assert not covers_field_combinations(guards, {"arm": domains["arm"]})


@pytest.mark.parametrize("visible", [False, True])
def test_page_timer_layout_hints_preserve_the_full_control_and_source(visible):
    data, _, timer = source()
    config = timer["Configuration"]
    config.update(MinSeconds=120, MaxSeconds=0, Seconds=120, ShowTimer=visible)
    expected = import_qsf(deepcopy(data)).humanize_schema["survey"]["page_timers"]
    if visible:
        config.update(InputWidth=680, InputHeight=375)
    else:
        config.update(TextPosition="inline")
    before = deepcopy(config)
    report = import_qsf(data)
    assert report.humanize_schema["survey"]["page_timers"] == expected
    assert config == before


@pytest.mark.parametrize(
    "extra",
    [
        {"InputWidth": 680},
        {"InputWidth": 640, "InputHeight": True},
        {"InputWidth": 0, "InputHeight": 10},
        {"InputWidth": 640, "InputHeight": 29, "OtherSetting": 1},
        {"TextPosition": "inline", "ShowTimer": True},
        {"TextPosition": "other", "ShowTimer": False},
    ],
)
def test_unrecognized_timer_layout_settings_still_require_review(extra):
    data, _, timer = source()
    timer["Configuration"].update(extra)
    report = import_qsf(data)
    assert "Review source timing settings" in report.page_timers[0]["reason"]


@pytest.mark.parametrize("tag", ["", "   "])
def test_blank_timer_tag_round_trips_and_uses_qid_for_export(tag):
    from edsl.coop.coop_humanize_schema import PageTimer, timers_with_repeated_tags

    data, _, raw = source()
    raw["DataExportTag"] = tag
    report = import_qsf(data)
    (record,) = report.page_timers
    (saved,) = report.humanize_schema["survey"]["page_timers"]
    timer = PageTimer.model_validate(saved)
    assert record["timer"]["source"]["export_tag"] == timer.source.export_tag == tag
    assert timer.source.qid == "QID3"
    assert timer.min_seconds == 2
    assert timers_with_repeated_tags([timer]) == {timer.key}


@pytest.mark.parametrize("tag", [None, 0])
def test_malformed_timer_export_metadata_still_needs_review(tag):
    data, _, raw = source()
    raw["DataExportTag"] = tag
    (record,) = import_qsf(data).page_timers
    assert record["reason"] == "Missing timing export tag"


@pytest.mark.parametrize("required", [True, False])
def test_timed_choice_ends_before_untimed_exhaustive_prompts(tmp_path, required):
    data = timed_choice_source()
    elements = data["SurveyElements"]
    elements[2]["Payload"][0]["BlockElements"].pop()
    if not required:
        elements[1]["Payload"]["Validation"] = {}
    report = import_qsf(data)
    timer, = report.humanize_schema["survey"]["page_timers"]
    assert timer["source"]["qid"] == "QID5"
    path = tmp_path / "decision.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    first = timer["page"]["group"]
    assert survey.question_groups[first] == (0, 0)
    for answer, target in (("Oui", "feedback"), ("Non", "other")):
        page = survey.next_group(first, {"consent.answer": answer})
        assert page["question_names"] == [target]
        assert page["group_name"] != first
    if not required:
        assert survey.next_group(first, {"consent.answer": None})["is_end"]


@pytest.mark.parametrize("selector,direction", [("I", "Incrementing"), ("D", "Decrementing")])
@pytest.mark.parametrize("start", [0, 20])
def test_missing_legacy_visibility_is_hidden_and_reported(selector, direction, start):
    data, _, raw = source()
    raw.update(Selector=selector, Configuration={"CountDirection": direction, "Seconds": start})
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    assert timer["show_timer"] is False and timer["auto_advance_seconds"] is None
    assert report.page_timers[0]["visibility_default"] == {
        "selector": selector, "direction": direction, "seconds": start, "show_timer": False,
    }
    assert any("assumed hidden" in d.message for d in report.diagnostics)


@pytest.mark.parametrize("selector,direction", [("I", "Incrementing"), ("D", "Decrementing")])
def test_legacy_clock_ignores_only_paired_positive_input_dimensions(selector, direction):
    data, _, raw = source()
    config = {"CountDirection": direction, "Seconds": 60, "InputWidth": 680}
    raw.update(Selector=selector, Configuration=config)
    assert import_qsf(data).humanize_schema is None
    config["InputHeight"] = 99
    (timer,) = import_qsf(data).humanize_schema["survey"]["page_timers"]
    assert timer["show_timer"] is False and timer["auto_advance_seconds"] is None


@pytest.mark.parametrize("maximum", [0, 180])
def test_deleted_zero_clock_needs_direction_on_restoration(maximum, tmp_path):
    import json
    from click.testing import CliRunner
    from edsl import QuestionFreeText
    from edsl.__main__ import app
    from edsl.interop.qsf import bind_timer_to_group, restore_timer_page

    data, block, raw = archived_source()
    block["Type"] = "Trash"
    raw["Configuration"].update(Seconds="0", MaxSeconds=maximum)
    path = tmp_path / "clock.qsf"
    path.write_text(json.dumps(data))
    receipt = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "-o", str(tmp_path / "clock.ep"),
        "--include-archived-questions",
    ])
    assert receipt.exit_code == 0, receipt.output
    assert json.loads(receipt.output)["data"]["archived_timer_clocks"] == {
        "QID3": {"seconds": 0, "show_timer": True},
    }
    report = import_qsf(data, include_archived_questions=True)
    assert not report.page_timers
    template = report.archived_questions.timer_templates["QID3"]
    saved = deepcopy(template)
    assert "show_timer" not in template
    prompt = QuestionFreeText(question_name="note", question_text="Type a note")
    for choice in (None, "unknown"):
        with pytest.raises(ValueError, match="clock_direction"):
            bind_timer_to_group(template, "reading", clock_direction=choice)
    for direction in ("up", "down"):
        _, schema = restore_timer_page(template, [prompt], group="reading", clock_direction=direction)
        (timer,) = schema["survey"]["page_timers"]
        expected = {"direction": "up"} if maximum else True
        if direction == "down":
            expected = {"direction": "down", "start_seconds": 0}
        assert timer["show_timer"] == expected
        assert timer["auto_advance_seconds"] == (maximum or None)
        assert "clock_input" not in timer
    assert template == saved


def test_different_minimums_on_one_page_preserve_both_measurements():
    data, first, _ = shared_timer_source()
    first["Configuration"]["MinSeconds"] = 5
    timers = import_qsf(data).humanize_schema["survey"]["page_timers"]
    assert timers[0]["page"] == timers[1]["page"]
    assert [(t["source"]["qid"], t["min_seconds"]) for t in timers] == [
        ("QID3", 5), ("QID4", 61),
    ]


def shared_timer_source():
    data, block, first = source()
    first["Configuration"] = {"ShowTimer": True, "Seconds": 60}
    second = deepcopy(first)
    second.update(
        QuestionID="QID4", DataExportTag="Deadline",
        Configuration={"MinSeconds": 61, "MaxSeconds": 60},
    )
    data["SurveyElements"].append(
        {"Element": "SQ", "PrimaryAttribute": "QID4", "Payload": second}
    )
    block["BlockElements"].append({"Type": "Question", "QuestionID": "QID4"})
    return data, first, second


def test_countdown_and_deadline_share_one_visit_and_keep_both_sources():
    data, _, _ = shared_timer_source()
    result = import_qsf(data)
    first, second = result.humanize_schema["survey"]["page_timers"]
    assert first["page"] == second["page"]
    assert first["source"]["qid"] == "QID3"
    assert second["source"]["qid"] == "QID4"
    assert first["show_timer"] == {"direction": "down", "start_seconds": 60}
    assert second["min_seconds"] == 61 and second["auto_advance_seconds"] == 60
    assert result.survey.question_groups[first["page"]["group"]] == (1, 1)


@pytest.mark.parametrize("change", [
    {"MaxSeconds": 10}, {"ShowTimer": True, "Seconds": 20},
])
def test_conflicting_page_controls_keep_all_timers_under_review(change):
    data, first, second = shared_timer_source()
    first["Configuration"].update(change)
    if "ShowTimer" in change:
        second["Configuration"].update(ShowTimer=True, Seconds=60)
    report = import_qsf(data)
    assert all("reason" in t for t in report.page_timers)
    assert report.humanize_schema is None


def test_noncontiguous_full_pool_keeps_middle_question_and_timer():
    data, _, layout = shuffled_prompts_page()
    layout["RandomizeAll"] = ["QIDa", "QIDoutro"]
    layout["FixedOrder"][3:] = ["QIDb", "{~Randomized~}"]
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    orders = set()
    for seed in range(20):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        page = survey.next_group(order=order)
        assert page["group_name"] == timer["page"]["group"]
        orders.add(tuple(page["question_names"]))
    assert orders == {("intro", "a", "b", "outro"), ("intro", "outro", "b", "a")}


@pytest.mark.parametrize("answer,visible", [("Oui", True), ("Non", False)])
@pytest.mark.parametrize("stimulus", [True, False])
def test_timer_stops_before_submitted_choice_followups(answer, visible, stimulus):
    data, block, timer, _ = conditional_source()
    del timer["DisplayLogic"]
    choice, _, followup, clock, _, closing = block["BlockElements"]
    other = deepcopy(data["SurveyElements"][0])
    other["PrimaryAttribute"] = other["Payload"]["QuestionID"] = "QID5"
    other["Payload"]["DataExportTag"] = "details"
    data["SurveyElements"].append(other)
    block["BlockElements"] = [
        clock, choice, followup, {"Type": "Question", "QuestionID": "QID5"}, closing,
    ]
    if stimulus:
        lead = deepcopy(other)
        lead["PrimaryAttribute"] = "QID6"
        lead["Payload"].update(
            QuestionID="QID6", DataExportTag="lead", QuestionType="DB", Selector="TB"
        )
        del lead["Payload"]["DisplayLogic"]
        data["SurveyElements"].append(lead)
        block["BlockElements"].insert(0, {"Type": "Question", "QuestionID": "QID6"})
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    survey = Survey.from_dict(report.survey.to_dict())
    page = survey.next_group()
    assert page["group_name"] == timer["page"]["group"]
    assert page["question_names"] == (["lead", "consent"] if stimulus else ["consent"])
    answers = {"consent": answer}
    for name in (["feedback", "details"] if visible else []) + ["closing"]:
        page = survey.next_group(page["group_name"], answers)
        assert page["group_name"] != timer["page"]["group"]
        assert page["question_names"] == [name]
        answers[name] = "text"


def test_leading_and_trailing_clocks_with_optional_followup_stay_unresolved():
    data, block, timer, _ = conditional_source()
    del timer["DisplayLogic"]
    choice, _, followup, clock, _, closing = block["BlockElements"]
    second = dict(timer, QuestionID="QID5", DataExportTag="SecondTime")
    data["SurveyElements"].append(
        {"Element": "SQ", "PrimaryAttribute": "QID5", "Payload": second}
    )
    block["BlockElements"] = [
        clock, choice, followup, closing, {"Type": "Question", "QuestionID": "QID5"},
    ]
    report = import_qsf(data)
    assert len(report.page_timers) == 2
    assert all("reason" in record for record in report.page_timers)


@pytest.mark.parametrize("balanced", [True, False])
@pytest.mark.parametrize("position", [0, 2, 3])
def test_sample_preserves_isolated_timer_in_its_fixed_slot(balanced, position):
    data, block, layout = shuffled_prompts_page()
    slots = ["QIDintro", "{~SubSet~}", "QIDoutro"]
    slots.insert(position, "QID3")
    layout.update(
        QuestionsPerPage=1,
        RandomSubSet=layout.pop("RandomizeAll"),
        TotalRandSubset=1,
        FixedOrder=slots,
    )
    block["Options"]["Randomization"]["EvenPresentation"] = balanced
    report = import_qsf(data, allocation_scope="timer_sample")
    (record,) = report.page_timers
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    survey = Survey.from_dict(report.survey.to_dict())
    name = record["standalone_message"]
    assert record["source_page"] == position + 1
    plan = next(p for p in report.assignments if "slot_pages" in p)
    assert plan["slot_pages"][position] == [name]
    assert set(plan["slot_pages"][slots.index("{~SubSet~}")]) == {"a", "b"}
    index = survey.question_names.index(name)
    assert survey.question_groups[timer["page"]["group"]] == (index, index)
    assert index == position + (2 if position > slots.index("{~SubSet~}") else 0)


@pytest.mark.parametrize("size,position", [(1, 0), (1, 2), (1, 4), (2, 4)])
def test_full_shuffle_preserves_fixed_timer_page_after_reload(tmp_path, size, position):
    data, _, layout = shuffled_prompts_page()
    slots = layout["FixedOrder"]
    slots.remove("QID3")
    slots.insert(position, "QID3")
    layout["QuestionsPerPage"] = size
    report = import_qsf(data)
    (record,) = report.page_timers
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    (plan,) = report.assignments
    name = record["standalone_message"]
    assert record["source_page"] == 1 + position // size
    assert plan["slot_pages"][position // size] == [name]
    assert set(plan["questions"]) == {"a", "b"}
    path = tmp_path / "isolated.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.question_groups[timer["page"]["group"]] == (position, position)
    observed = set()
    for seed in range(12):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        assert order[position] == name
        assert order[-1] == "next_page"
        observed.add(tuple(q for q in order if q in {"a", "b"}))
    assert observed == {("a", "b"), ("b", "a")}


def test_timer_in_a_moving_pool_cannot_become_a_fixed_blank_page():
    data, _, layout = shuffled_prompts_page()
    layout.update(QuestionsPerPage=1, RandomizeAll=["QID3", "QIDa", "QIDb"])
    layout["FixedOrder"][2] = "{~Randomized~}"
    report = import_qsf(data)
    assert "standalone_message" not in report.page_timers[0]
    assert report.humanize_schema is None


@pytest.mark.parametrize("explicit_break", [False, True])
def test_timed_followup_for_removed_choice_keeps_live_page_and_blank_skip(explicit_break):
    data = timed_choice_source(explicit_break)
    elements = data["SurveyElements"]
    choice = elements[1]["Payload"]
    choice["ChoiceOrder"].remove("3")
    del choice["Choices"]["3"]
    choice["Validation"]["Settings"] = {"ForceResponse": "RequestResponse"}
    removed = next(e["Payload"] for e in elements if e.get("PrimaryAttribute") == "QID4")
    test = removed["DisplayLogic"]["0"]["0"]
    test.update(LeftOperand=test["ChoiceLocator"], QuestionIDFromLocator="QID1")
    report = import_qsf(data)
    assert len(report.inactive_choices) == 1
    survey = Survey.from_dict(report.survey.to_dict())
    first, second = report.humanize_schema["survey"]["page_timers"]
    assert [r["source_page"] for r in report.page_timers] == [1, 2]
    assert report.page_timers[1]["skip_if_empty"]
    group = first["page"]["group"]
    follow = survey.next_group(group, {"consent.answer": "Oui"})
    assert follow["group_name"] == second["page"]["group"]
    assert follow["question_names"] == ["feedback"]
    assert survey.next_group(group, {"consent.answer": None})["is_end"]

    # A new live ID never inherits a removed ID's prompt by position.
    choice["ChoiceOrder"].append("9")
    choice["Choices"]["9"] = {"Display": "Maybe"}
    report = import_qsf(data)
    assert report.page_timers[1]["skip_if_empty"]
    assert report.survey.next_group(group, {"consent.answer": "Maybe"})["is_end"]


def test_unused_block_keeps_removed_choice_and_skips_second_clock(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    data = timed_choice_source()
    elements = data["SurveyElements"]
    choice = elements[1]["Payload"]
    choice["ChoiceOrder"] = ["7", "9"]
    choice["Choices"]["9"] = choice["Choices"].pop("3")
    removed = next(e["Payload"] for e in elements if e.get("PrimaryAttribute") == "QID4")
    test = removed["DisplayLogic"]["0"]["0"]
    test.update(LeftOperand=test["ChoiceLocator"], QuestionIDFromLocator="QID1")
    live = {"ID": "BL_live", "Description": "Live",
            "BlockElements": [{"Type": "Question", "QuestionID": "QID6"}]}
    elements[2]["Payload"].append(live)
    elements[3]["Payload"]["Flow"][0]["ID"] = live["ID"]
    elements.append({"Element": "SQ", "PrimaryAttribute": "QID6",
                     "Payload": dict(choice, QuestionID="QID6", DataExportTag="live")})
    path = tmp_path / "paired.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "-o", str(tmp_path / "live.json"),
        "--include-archived-questions",
    ])
    assert result.exit_code == 0, result.output
    receipt = dict(flow_id=None, display_qid="QID4", qid="QID1", choice_id="3")
    assert json.loads(result.output)["data"]["archived_timer_inactive_choices"] == [
        dict(receipt, block_id="BL_1")
    ]
    doc = json.loads((tmp_path / "live.json.qsf-report.json").read_text())
    assert not doc["inactive_choices"]
    block = doc["archived_questions"]["timed_blocks"]["BL_1"]
    assert block["inactive_choices"] == [receipt]
    survey = Survey.from_dict(block["survey"])
    first, second = block["page_timers"]
    assert second["skip_if_empty"]
    group = first["timer"]["page"]["group"]
    assert survey.next_group(group, {"consent.answer": "Oui"})["question_names"] == ["feedback"]
    assert survey.next_group(group, {"consent.answer": "Non"})["is_end"]


def test_contact_input_allows_an_empty_timed_page_without_proving_coverage():
    data = factorial_page()
    last = data["SurveyElements"][3]["Payload"]["DisplayLogic"]["0"]["1"]
    last["LeftOperand"] = "contact_group"
    report = import_qsf(data)
    assert report.page_timers[0]["skip_if_empty"] is True
    survey = Survey.from_dict(report.survey.to_dict())
    name = report.assignments[0]["fields"]["contact_group"]
    answers = {"qsf_arm": "right", "qsf_variant": "b"}
    first = survey.next_group()["group_name"]
    entry = survey.next_group(first, {name: ""})
    assert entry["question_names"] == ["qsf_arm", "qsf_variant"]
    group = entry["group_name"]
    assert survey.next_group(group, {**answers, name: ""})["is_end"]
    assert survey.next_group(group, {**answers, name: "b"})["question_names"] == ["right_b"]


def test_successive_timed_entries_stop_at_their_own_feedback():
    from tests.surveys.test_qsf_prior_page_display import text_display_source

    data = text_display_source("ML", "NotEqualTo")
    elements = data["SurveyElements"]
    block = elements[-2]["Payload"][0]
    block["BlockElements"] = []
    _, _, clock = source()
    for n in ("1", "2"):
        entry, feedback = [deepcopy(e["Payload"]) for e in elements[:2]]
        feedback.update(QuestionType="DB", Selector="TB")
        qid = "QIDtask" + n
        locator = f"q://{qid}/ChoiceTextEntryValue"
        feedback["DisplayLogic"]["0"]["0"].update(
            QuestionID=qid, ChoiceLocator=locator, LeftOperand=locator,
        )
        for name, raw in [("task", entry), ("time", deepcopy(clock)), ("hint", feedback)]:
            raw.update(QuestionID="QID" + name + n, DataExportTag=name + n)
            elements.insert(-2, {"Element": "SQ", "PrimaryAttribute": raw["QuestionID"], "Payload": raw})
            block["BlockElements"].append({"Type": "Question", "QuestionID": raw["QuestionID"]})
    del elements[:2]
    report = import_qsf(data)
    timers = report.humanize_schema["survey"]["page_timers"]
    assert [t["source"]["qid"] for t in timers] == ["QIDtime1", "QIDtime2"]
    survey = Survey.from_dict(report.survey.to_dict())
    for i, timer in enumerate(timers):
        assert survey.question_groups[timer["page"]["group"]] == (2 * i, 2 * i)


@pytest.mark.parametrize("time_controller", [True, False])
@pytest.mark.parametrize("repeat", [True, False])
def test_ordinary_followup_has_its_own_trailing_clocks(time_controller, repeat):
    data, block, timer, feedback = conditional_source()
    del timer["DisplayLogic"]
    choice, _, followup, clock, boundary, closing = block["BlockElements"]
    elements = [choice]
    if time_controller:
        first = dict(timer, QuestionID="QIDfirst", DataExportTag="DecisionTime")
        data["SurveyElements"].append({"Element": "SQ", "PrimaryAttribute": "QIDfirst", "Payload": first})
        elements.append({"Type": "Question", "QuestionID": "QIDfirst"})
    elements.extend([followup, clock])
    if repeat:
        for raw, tag in [(feedback, "details"), (timer, "detail_time")]:
            qid = "QID" + tag
            data["SurveyElements"].append({
                "Element": "SQ", "PrimaryAttribute": qid,
                "Payload": dict(raw, QuestionID=qid, DataExportTag=tag),
            })
            elements.append({"Type": "Question", "QuestionID": qid})
    block["BlockElements"] = elements + [boundary, closing]
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    timers = report.humanize_schema["survey"]["page_timers"]
    expected = (["consent"] if time_controller else []) + ["feedback"] + (["details"] if repeat else [])
    assert [t["page"]["group"] for t in timers] == [survey.get_question_group(q) for q in expected]
    assert all(r["source_page"] == 1 for r in report.page_timers)
    assert all(r["skip_if_empty"] for r in report.page_timers[int(time_controller):])
    first = survey.next_group()
    for answer in ("Oui", "Non"):
        answers = {"consent": answer}
        page = first
        for name in (["feedback"] + (["details"] if repeat else []) if answer == "Oui" else []) + ["closing"]:
            page = survey.next_group(page["group_name"], answers)
            assert page["question_names"] == [name]
            answers[name] = "ok"


def archived_gate(operator):
    data, block, raw = archived_source()
    block["Type"] = "Trash"
    if operator in ("Selected", "NotSelected"):
        locator = "q://QID1/SelectableChoice/7"
        test = dict(
            LogicType="Question",
            QuestionID="QID1",
            QuestionIDFromLocator="QID1",
            ChoiceLocator=locator,
            LeftOperand=locator,
        )
    else:
        test = dict(
            LogicType="EmbeddedField", LeftOperand="version", RightOperand="Video 1"
        )
    test.update(Type="Expression", Operator=operator)
    logic = {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}}
    raw["DisplayLogic"] = logic
    return data, block, logic, test


@pytest.mark.parametrize("op", ["EqualTo", "NotEqualTo", "Selected", "NotSelected"])
def test_gated_template_restores_only_the_chosen_page(op, tmp_path):
    import json
    from edsl import QuestionFreeText
    from edsl.interop.qsf import bind_timer_to_group, restore_timer_page

    data, _, _, _ = archived_gate(op)
    live = import_qsf(data)
    report = import_qsf(data, include_archived_questions=True)
    assert live.survey.to_dict() == report.survey.to_dict()
    assert live.humanize_schema == report.humanize_schema == {"questions": {}}
    archive = report.archived_questions
    assert not archive.unplaced_timer_templates
    timer = json.loads(json.dumps(archive.timer_templates["QID3"]))
    with pytest.raises(ValueError, match="restore_timer_page"):
        bind_timer_to_group(timer, "reading")
    questions = [
        QuestionFreeText(question_name=name, question_text="Comments?")
        for name in ("first", "second")
    ]
    choice = op in ("Selected", "NotSelected")
    prior = live.survey.questions[0] if choice else None
    if choice:
        with pytest.raises(ValueError, match="controller"):
            restore_timer_page(timer, questions, group="reading")
    survey, schema = restore_timer_page(
        timer, questions, group="reading", controller=prior
    )
    assert schema["survey"]["page_timers"] == [
        {
            **{k: v for k, v in timer.items() if k != "display_condition"},
            "page": {"group": "reading"},
        }
    ]
    path = str(tmp_path / "read.ep")
    survey.git.save(path, sync_coop=False)
    saved = Survey.git.load(path, sync_coop=False)
    target, other = ("Oui", "Non") if choice else ("Video 1", "Video 2")
    for value in (target, other):
        visible = (value == target) == (op in ("EqualTo", "Selected"))
        page = saved.next_group("timer_input", {saved.question_names[0]: value})
        assert page["is_end"] is not visible
        if visible:
            assert page["question_names"] == ["first", "second"]
    assert timer == archive.timer_templates["QID3"]


@pytest.mark.parametrize(
    "case",
    [
        "live",
        "compound",
        "dynamic",
        "loop",
        "wrong_id",
        "unknown",
        "injected",
        "ambiguous",
    ],
)
def test_unresolved_timer_predicate_has_no_restorable_template(case):
    data, _, logic, test = archived_gate(
        "EqualTo" if case in ("dynamic", "injected") else "Selected"
    )
    if case == "live":
        logic["inPage"] = True
    elif case == "compound":
        logic["0"]["1"] = {**test, "Conjuction": "Or"}
    elif case == "dynamic":
        test["RightOperand"] = "${e://Field/test}"
    elif case == "loop":
        test["QuestionIsInLoop"] = "yes"
    elif case == "wrong_id":
        test["QuestionIDFromLocator"] = "QID22"
    elif case == "unknown":
        test["ChoiceLocator"] = test["LeftOperand"] = "q://QID1/SelectableChoice/42"
    elif case == "injected":
        test["LeftOperand"] = "{{ other.answer }}"
    else:
        test["Operator"] = "Displayed"
    archive = import_qsf(data, include_archived_questions=True).archived_questions
    assert not archive.timer_templates and not archive.unplaced_timer_templates


@pytest.mark.parametrize("closed", [True, False])
def test_unplaced_timer_requires_complete_block_inventory(closed):
    from edsl.interop.qsf import restore_timer_page

    data, block, _ = archived_source()
    block["BlockElements"].pop()
    if not closed:
        data["SurveyElements"][3]["Payload"]["Flow"].append(
            {"Type": "Block", "ID": "BL_missing"}
        )
    report = import_qsf(data, include_archived_questions=True)
    archive = report.archived_questions
    assert not archive.timer_templates and not report.page_timers
    assert bool(archive.unplaced_timer_templates) == closed
    if closed:
        timer = archive.unplaced_timer_templates["QID3"]
        assert "page" not in timer
        assert next(r for r in archive.questions if r["qid"] == "QID3")[
            "locations"
        ] == [{"scope": "unplaced", "block_id": None}]
        survey, schema = restore_timer_page(
            timer, archive.survey.questions, group="chosen"
        )
        assert survey.question_groups == {"chosen": (0, 0)}
        assert schema["survey"]["page_timers"][0]["page"] == {"group": "chosen"}


def test_cli_returns_executable_timer_restoration_guide(tmp_path, monkeypatch):
    import json
    import re
    from click.testing import CliRunner
    from edsl.__main__ import app

    monkeypatch.chdir(tmp_path)
    data, _, _, _ = archived_gate("EqualTo")
    (tmp_path / "demo.qsf").write_text(json.dumps(data))
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "surveys",
            "import-qsf",
            "demo.qsf",
            "-o",
            "demo.ep",
            "--include-archived-questions",
        ],
    )
    assert result.exit_code == 0, result.output
    doc = json.loads((tmp_path / "demo.ep.qsf-report.json").read_text())
    assert not doc["archived_questions"]["unplaced_timer_templates"]
    assert (
        doc["archived_questions"]["timer_templates"]["QID3"]["display_condition"][
            "field"
        ]
        == "version"
    )
    command = json.loads(result.output)["data"]["timer_restoration_guide"]
    result = runner.invoke(app, command.split()[1:])
    assert result.exit_code == 0, result.output
    content = json.loads(result.output)["data"]["files"][0]["content"]
    (code,) = re.findall(r"```python\n(.*?)\n```", content, re.S)
    exec(code, {})


@pytest.mark.parametrize("conflict", [False, True])
def test_fixed_timers_on_one_shuffled_page(conflict):
    data, block, layout = shuffled_prompts_page()
    first = data["SurveyElements"][-1]["Payload"]
    first["Configuration"] = {"MinSeconds": 12, "MaxSeconds": 30}
    second = deepcopy(first)
    second.update(QuestionID="QID4", DataExportTag="second")
    if conflict:
        second["Configuration"]["MaxSeconds"] = 10
    data["SurveyElements"].append({"Element": "SQ", "PrimaryAttribute": "QID4", "Payload": second})
    block["BlockElements"].extend([{"Type": "Page Break"}, {"Type": "Question", "QuestionID": "QID4"}])
    layout["FixedOrder"].append("QID4")
    report = import_qsf(data)
    if conflict:
        assert all("Multiple timers" in t["reason"] for t in report.page_timers)
        return
    a, b = report.humanize_schema["survey"]["page_timers"]
    assert a["page"] == b["page"] and a["key"] != b["key"]
    assert a["min_seconds"] == b["min_seconds"] == 12
    assert a["auto_advance_seconds"] == b["auto_advance_seconds"] == 30
    for seed in range(8):
        order = report.survey.draw_question_plan(order_seed=seed)["order"]
        page = report.survey.next_group(order=order)
        assert page["group_name"] == a["page"]["group"]
        assert page["question_names"][0::3] == ["intro", "outro"]


@pytest.mark.parametrize("limit, page, singleton", [(1, 3, True), (2, 2, True), (3, 1, False)])
def test_automatic_limit_can_isolate_a_clock_on_the_next_page(limit, page, singleton):
    data, block, _ = source()
    del block["BlockElements"][1]
    data["SurveyElements"].append({"Element": "SO", "Payload": {"QuestionsPerPage": str(limit)}})
    result = import_qsf(data)
    record, = result.page_timers
    assert record["source_page"] == page
    assert ("standalone_message" in record) == singleton
    assert record["timer"]["source"]["qid"] == "QID3"
    if singleton:
        survey = Survey.from_dict(result.survey.to_dict())
        assert survey.question_groups[record["timer"]["page"]["group"]] == (2, 2)
        assert survey.questions[-1].question_text == ""


def test_restored_quiz_retries_and_skip_after_a_correct_answer():
    from edsl import QuestionFreeText, QuestionMultipleChoice
    from edsl.interop.qsf import restore_timer_page

    data, block, logic, first = archived_gate("NotSelected")
    source = data["SurveyElements"][1]["Payload"]
    source["Validation"] = {"Settings": {"ForceResponse": "ON", "Type": "None"}}
    timer = data["SurveyElements"][-1]["Payload"]
    timer["Configuration"].pop("ShowTimer")
    timer["Randomization"] = {"Type": "All", "Advanced": None, "TotalRandSubset": ""}
    controls = {}
    for number in (1, 4, 5):
        qid = f"QID{number}"
        controls[qid] = QuestionMultipleChoice(question_name=f"test_{number}", question_text="Quiz",
                                                question_options=["Oui", "Non"])
        if number == 1:
            continue
        raw = dict(source, QuestionID=qid, DataExportTag=f"test_{number}")
        if number == 4:
            raw["DisplayLogic"] = deepcopy(logic)
        locator = f"q://{qid}/SelectableChoice/7"
        logic["0"][str(number - 3)] = dict(first, ChoiceLocator=locator, LeftOperand=locator,
                                            QuestionID=qid, QuestionIDFromLocator=qid,
                                            Conjuction="And" if number == 4 else "Or")
        data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute=qid, Payload=raw))
        block["BlockElements"].append(dict(Type="Question", QuestionID=qid))
    report = import_qsf(data, include_archived_questions=True)
    template = report.archived_questions.timer_templates["QID3"]
    page = [QuestionFreeText(question_name="read", question_text="Read")]
    with pytest.raises(ValueError, match="matching controller"):
        restore_timer_page(template, page, group="reading", controller={"QID1": controls["QID1"]})
    restored, schema = restore_timer_page(template, page, group="reading", controller=controls)
    assert not schema["survey"]["page_timers"][0]["show_timer"]
    saved = Survey.from_dict(restored.to_dict())
    for a, b, c in [("Oui", "Non", "Oui"), ("Non", "Oui", "Oui"),
                    ("Non", "Non", "Oui"), ("Oui", "Oui", "Non")]:
        answers = dict(test_1=a, test_4=b, test_5=c)
        next_step = saved.next_group("timer_input", answers)
        assert next_step["question_names"] == (["test_5"] if a == "Oui" else ["test_4"])
        assert saved.next_group("timer_input_2", answers)["is_end"] == (
            (a == "Oui" or b == "Oui") and c == "Oui"
        )
    source["Validation"]["Settings"]["ForceResponse"] = "OFF"
    assert not import_qsf(data, include_archived_questions=True).archived_questions.timer_templates


@pytest.mark.parametrize("identical", [True, False])
def test_archived_choice_gate_checks_a_stale_copy_locator(identical):
    data, _, _, test = archived_gate("Selected")
    source = data["SurveyElements"][1]["Payload"]
    source["Choices"]["7"]["Display"] = '<span style="font-size:18px;">Oui</span>'
    copy = deepcopy(source)
    copy["QuestionID"] = test["QuestionIDFromLocator"] = "QID4"
    if not identical:
        copy["Choices"]["7"]["Display"] = "Other"
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID4", Payload=copy))
    bank = import_qsf(data, include_archived_questions=True).archived_questions
    assert bool(bank.timer_templates) == identical
    if identical:
        condition = bank.timer_templates["QID3"]["display_condition"]
        assert condition["qid"] == "QID1" and condition["options"]["7"] == "Oui"


@pytest.mark.parametrize("missing", [False, True])
def test_timer_can_match_the_union_of_individual_retry_prompts(missing):
    data, block, timer, feedback = conditional_source()
    first = feedback["DisplayLogic"]["0"]
    first.pop("1")
    second = deepcopy(feedback)
    second.update(QuestionID="QID5", DataExportTag="other")
    second["DisplayLogic"]["0"]["0"]["ChoiceLocator"] = "q://QID1/SelectableChoice/3"
    if not missing:
        data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID5", Payload=second))
        block["BlockElements"].insert(3, dict(Type="Question", QuestionID="QID5"))
    timer["DisplayLogic"]["0"]["1"].update(Operator="Selected", Conjuction="Or")
    report = import_qsf(data)
    if missing:
        assert "different display predicates" in report.page_timers[0]["reason"]
        return
    group = report.humanize_schema["survey"]["page_timers"][0]["page"]["group"]
    survey = Survey.from_dict(report.survey.to_dict())
    for answer, prompt in [("Oui", "feedback"), ("Non", "other")]:
        page = survey.next_group(survey.next_group()["group_name"], {"consent": answer})
        assert page["group_name"] == group and page["question_names"] == [prompt]


def test_retry_coverage_keeps_pairs_of_misses_together():
    from edsl.interop.qsf.timing import _page_matches_any_member

    def misses(*pairs):
        group = {"Type": "If"}
        for pair in pairs:
            for i, qid in enumerate(pair):
                term = dict(Type="Expression", LogicType="Question", QuestionID=qid,
                            ChoiceLocator=f"q://{qid}/SelectableChoice/1", Operator="NotSelected")
                if "0" in group:
                    term["Conjuction"] = "And" if i else "Or"
                group[str(len(group) - 1)] = term
        return {"Type": "BooleanExpression", "0": group}

    guard = misses(("QID1", "QID2"), ("QID3", "QID4"))
    retry = misses(("QID2", "QID1"))
    assert _page_matches_any_member(guard, [retry, misses(("QID3", "QID4"))])
    assert not _page_matches_any_member(guard, [retry, misses(("QID3",)), misses(("QID4",))])
    assert not _page_matches_any_member(guard, [retry, misses(("QID3", "QID2"))])


@pytest.mark.parametrize("matched", [True, False])
def test_shared_timer_follows_member_on_partly_conditional_page(matched):
    from edsl.coop.coop_humanize_schema import (
        HumanizeSchemaValidationError, validate_humanize_schema,
    )

    data, block, timer, feedback = conditional_source()
    block["BlockElements"].pop(-2)
    other = deepcopy(timer)
    other.update(QuestionID="QID5", DataExportTag="Whole")
    del other["DisplayLogic"]
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID5", Payload=other))
    block["BlockElements"].append(dict(Type="Question", QuestionID="QID5"))
    if not matched:
        del feedback["DisplayLogic"]
    report = import_qsf(data)
    if not matched:
        assert all("reason" in row for row in report.page_timers)
        return
    survey = Survey.from_dict(report.survey.to_dict())
    schema = report.humanize_schema
    conditional, whole = schema["survey"]["page_timers"]
    assert conditional["when_served"] == "feedback"
    assert "when_served" not in whole
    assert conditional["page"] == whole["page"]
    validate_humanize_schema(survey, schema)
    for answer, expected in [("Oui", True), ("Non", False)]:
        page = survey.next_group(survey.next_group()["group_name"], {"consent": answer})
        assert (conditional["when_served"] in page["question_names"]) == expected
        assert "closing" in page["question_names"]
    conditional["when_served"] = "consent"
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(survey, schema)


@pytest.mark.parametrize("active", [False, True])
def test_passive_clocks_around_controller_end_before_implicit_break(active):
    data, block, timer, followup = conditional_source()
    del timer["DisplayLogic"]
    followup["DisplayLogic"]["inPage"] = False
    choice, _, dependent, clock, _, closing = block["BlockElements"]
    second = dict(timer, QuestionID="QID5", DataExportTag="SecondTime",
                  Configuration={"MaxSeconds": "5" if active else "0"})
    data["SurveyElements"].append(
        {"Element": "SQ", "PrimaryAttribute": "QID5", "Payload": second}
    )
    block["BlockElements"] = [
        clock, choice, {"Type": "Question", "QuestionID": "QID5"}, dependent,
        {"Type": "Page Break"}, closing,
    ]
    report = import_qsf(data)
    assert len(report.page_timers) == 2
    if active:
        assert all("reason" in row for row in report.page_timers)
        return
    saved = Survey.from_dict(report.survey.to_dict())
    first = saved.next_group()
    assert first["question_names"] == ["consent"]
    clocks = report.humanize_schema["survey"]["page_timers"]
    assert {t["source"]["qid"] for t in clocks} == {"QID3", "QID5"}
    assert {t["page"]["group"] for t in clocks} == {first["group_name"]}
    for answer, expected in (("Oui", "feedback"), ("Non", "closing")):
        assert saved.next_group(first["group_name"], {"consent": answer})["question_names"] == [expected]


@pytest.mark.parametrize("position", [0, 1, 2])
def test_pick_one_passive_timer_consumes_one_interval_without_a_visit(position):
    data, block, timer = source()
    timer["Configuration"] = {"MinSeconds": "0", "MaxSeconds": "0"}
    choice, _, followup, clock = block["BlockElements"]
    block["BlockElements"] = [choice, followup]
    block["BlockElements"].insert(position, clock)
    block["Options"] = {
        "RandomizeQuestions": "RandomWithOnlyX",
        "Randomization": {"Advanced": {"TotalRandSubset": "1", "QuestionsPerPage": 0,
                                        "FixedOrder": ["QID2", "QID3"]}},
    }
    report = import_qsf(data)
    assert not report.page_timers
    draw, = [r for r in report.assignments if r["kind"] == "uniform_page_sample"]
    assert draw["inactive_timer"]["source"]["qid"] == "QID3"
    assert draw["alternatives"] == {"QID1": ["consent"], "QID2": ["feedback"], "QID3": []}
    saved = Survey.from_dict(report.survey.to_dict())
    for index, element in enumerate(block["BlockElements"]):
        answers = {draw["draw"] + ".answer": (index + .5) / 3}
        first = saved.next_group(answers=answers)
        assert first["question_names"] == [draw["draw"]]
        page = saved.next_group(first["group_name"], answers=answers)
        expected = draw["alternatives"][element["QuestionID"]]
        if expected:
            assert page["question_names"] == expected
        else:
            assert page["is_end"]


@pytest.mark.parametrize("problem", ["two", "visible", "limit", "conditional", "balanced"])
def test_do_not_silence_an_active_or_shared_timer_in_a_draw(problem):
    data, block, timer = source()
    del block["BlockElements"][1]
    timer["Configuration"] = {}
    settings = {"Advanced": {"TotalRandSubset": 1, "QuestionsPerPage": 0}}
    block["Options"] = {"RandomizeQuestions": "RandomWithOnlyX", "Randomization": settings}
    if problem == "two":
        settings["Advanced"]["TotalRandSubset"] = 2
    elif problem == "visible":
        timer["Configuration"]["ShowTimer"] = True
    elif problem == "limit":
        timer["Configuration"]["MaxSeconds"] = 5
    elif problem == "balanced":
        settings["EvenPresentation"] = True
    else:
        timer["DisplayLogic"] = conditional_source()[2]["DisplayLogic"]
    report = import_qsf(data)
    assert not any(a.get("inactive_timer") for a in report.assignments)
    assert any("reason" in row for row in report.page_timers)
