import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


PIPE = "${q://QID1/ChoiceTextEntryValue}"


def source():
    data = instrument()
    follow, earlier, blocks, _ = data["SurveyElements"]
    block = blocks["Payload"][0]
    del block["BlockElements"][0]["SkipLogic"]
    earlier["Payload"] = {
        "QuestionID": "QID1",
        "DataExportTag": "my goal",
        "QuestionType": "TE",
        "Selector": "SL",
        "QuestionText": "Enter a goal",
    }
    follow["Payload"]["QuestionText"] = "You wrote «" + PIPE + "»."
    return data, block, follow["Payload"]


@pytest.mark.parametrize("answer", ["étudier", "{{ untouched }}", "", None])
def test_reopened_followup_repeats_the_submitted_text(tmp_path, answer):
    data, _, _ = source()
    result = import_qsf(data)
    assert not result.diagnostics
    path = tmp_path / "study.ep"
    result.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    name, follow = survey.question_names
    question = survey[follow].render({name: {"answer": answer}, "untouched": "wrong"})
    assert question.question_text == f"You wrote «{answer or ''}»."


@pytest.mark.parametrize(
    "variant", ["same_page", "later", "attribute", "repeat", "choice"]
)
def test_unproven_or_unsupported_pipes_keep_the_review_diagnostic(variant):
    data, block, follow = source()
    elements = block["BlockElements"]
    if variant == "same_page":
        elements.pop(1)
    elif variant == "later":
        elements.reverse()
    elif variant == "attribute":
        follow["QuestionText"] = f"""<span title='a > {PIPE}'>Your goal</span>"""
    elif variant == "repeat":
        elements.append(elements[0].copy())
    else:
        data["SurveyElements"][1] = instrument()["SurveyElements"][1]
    result = import_qsf(data)
    assert any(
        d.feature == "PipedText" and d.source_id == "QID2" for d in result.diagnostics
    )


def test_repeated_block_reads_the_current_visit_after_a_page_break(tmp_path):
    data, _, _ = source()
    flow = data["SurveyElements"][3]["Payload"]["Flow"]
    flow.append({**flow[0], "FlowID": "FL_second"})
    result = import_qsf(data)
    path = tmp_path / "repeat.ep"
    result.survey.git.save(path)
    restored = Survey.git.load(path, sync_coop=False)
    first, before, second, after = restored.question_names
    answers = {first: {"answer": "Monday"}, second: {"answer": "Friday"}}
    assert restored[before].render(answers).question_text == "You wrote «Monday»."
    assert restored[after].render(answers).question_text == "You wrote «Friday»."
    del answers[second]
    assert restored[after].render(answers).question_text == "You wrote «»."


def test_selected_choice_reuses_submitted_label_and_handles_an_absent_answer():
    from edsl.invigilators.prompt_constructor import PromptConstructor
    data = instrument()
    follow, _, blocks, _ = data["SurveyElements"]
    blocks["Payload"][0]["BlockElements"][0].pop("SkipLogic")
    follow["Payload"]["QuestionText"] = "Selected [${q://QID1/ChoiceGroup/SelectedChoices}]"
    report = import_qsf(data)
    question = report.survey["feedback"]
    for answers, expected in [
        ({"consent": {"answer": "Oui"}}, "Oui"),
        ({"consent": {"answer": "{{ literal }}"}}, "{{ literal }}"),
        ({"consent": {"answer": PromptConstructor._PLACEHOLDER_ANSWER}}, ""),
        ({}, ""),
    ]:
        assert question.render(answers).question_text == f"Selected [{expected}]"


@pytest.mark.parametrize("follow_inside_draw", [False, True])
def test_pipe_from_sampled_block_uses_only_answers_from_completed_draws(
    follow_inside_draw, tmp_path
):
    data, first, _ = source()
    _, _, blocks, flow = data["SurveyElements"]
    first["BlockElements"] = first["BlockElements"][:1]
    neutral = {
        "QuestionID": "QID3", "DataExportTag": "neutral",
        "QuestionType": "TE", "Selector": "SL", "QuestionText": "Other goal?",
    }
    data["SurveyElements"].append(
        {"Element": "SQ", "PrimaryAttribute": "QID3", "Payload": neutral}
    )
    for number in (2, 3):
        blocks["Payload"].append({
            "ID": f"BL_{number}",
            "BlockElements": [{"Type": "Question", "QuestionID": f"QID{number}"}],
        })
    placements = [
        {"Type": "Standard", "FlowID": f"FL_{n+1}", "ID": f"BL_{n}"}
        for n in (1, 2, 3)
    ]
    draw = {
        "Type": "BlockRandomizer", "FlowID": "FL_draw", "SubSet": 1,
        "Flow": [placements[0], placements[1 if follow_inside_draw else 2]],
    }
    flow["Payload"]["Flow"] = [draw, placements[2 if follow_inside_draw else 1]]
    report = import_qsf(data)
    report.survey.git.save(tmp_path / "draw.ep")
    survey = Survey.git.load(tmp_path / "draw.ep", sync_coop=False)
    target = survey["feedback"]
    if follow_inside_draw:
        assert PIPE in target.question_text
    else:
        assert target.render({"my_goal": {"answer": "{{ literal }}"}}).question_text == "You wrote «{{ literal }}»."
        assert target.render({}).question_text == "You wrote «»."


def test_repeated_destination_uses_source_only_on_visits_after_it():
    data, first, _ = source()
    _, _, blocks, flow = data["SurveyElements"]
    first["BlockElements"] = first["BlockElements"][:1]
    blocks["Payload"].append({
        "ID": "BL_2", "BlockElements": [{"Type": "Question", "QuestionID": "QID2"}]
    })
    (earlier,) = flow["Payload"]["Flow"]
    flow["Payload"]["Flow"] = [
        {"Type": "Standard", "FlowID": "FL_before", "ID": "BL_2"},
        earlier,
        {"Type": "Standard", "FlowID": "FL_after", "ID": "BL_2"},
    ]
    survey = import_qsf(data).survey
    assert PIPE in survey["feedback"].question_text
    assert survey["feedback_2"].render({"my_goal": {"answer": "goal"}}).question_text == "You wrote «goal»."


@pytest.mark.parametrize("kind", ["MC", "Matrix", "TE", "Slider"])
def test_piped_labels_render_from_saved_survey(kind, tmp_path):
    data, _, follow = source()
    follow.update(
        QuestionText="Rate the goal", QuestionType=kind,
        Selector={"MC": "SAVR", "Matrix": "Likert", "TE": "FORM", "Slider": "HSLIDER"}[kind],
        Choices={"1": {"Display": "Before " + PIPE}, "2": {"Display": "After " + PIPE}},
        ChoiceOrder=["1", "2"],
    )
    if kind == "Matrix":
        follow.update(SubSelector="SingleAnswer", Answers={"1": {"Display": "Low"}, "2": {"Display": "High"}})
    if kind == "Slider":
        follow["Configuration"] = {"CSSliderMin": 0, "CSSliderMax": 10}
    report = import_qsf(data)
    report.survey.git.save(tmp_path / "labels.ep")
    survey = Survey.git.load(tmp_path / "labels.ep", sync_coop=False)
    for previous, value in [({"my_goal": {"answer": "{{ literal }}"}}, "{{ literal }}"), ({}, "")]:
        questions = [survey[n].render(previous) for n in survey.question_names[1:]]
        if kind == "MC":
            labels = questions[0].question_options
        elif kind == "Matrix":
            labels = questions[0].question_items
        else:
            labels = [q.question_text.split("\n")[-1] for q in questions]
        assert [s.rstrip() for s in labels] == [f"Before {value}".rstrip(), f"After {value}".rstrip()]


@pytest.mark.parametrize("variant", ["blank", "overlap", "skip", "media"])
def test_piped_answer_labels_separate_keys_from_text(variant):
    data, block, follow = source()
    follow.update(QuestionType="MC", Selector="SAVR", QuestionText="Choose",
                  Choices={"1": {"Display": "Team " + PIPE}, "2": {"Display": "Team A"}},
                  ChoiceOrder=["1", "2"])
    if variant == "blank":
        follow["Choices"]["1"]["Display"] = PIPE
    if variant == "media":
        follow["Choices"]["1"]["Display"] += '<img src="image.png" alt="Item">'
        follow["Choices"]["2"]["Display"] = "Neither"
    if variant == "skip":
        follow["Choices"]["2"]["Display"] = "Neither"
        skip = instrument()["SurveyElements"][2]["Payload"][0]["BlockElements"][0]["SkipLogic"][0]
        block["BlockElements"][-1]["SkipLogic"] = [{**skip, "ChoiceLocator": "q://QID2/SelectableChoice/1"}]
    report = import_qsf(data)
    item = report.survey["feedback"]
    if variant == "media":
        assert any(PIPE in option for option in item.question_options)
        assert any(d.feature == "PipedText" for d in report.diagnostics)
        return
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    assert item.question_options == ["choice_1", "choice_2"]
    labels = item.render({"my_goal": {"answer": "A"}}).option_labels
    assert labels == {
        "choice_1": "A" if variant == "blank" else "Team A",
        "choice_2": "Neither" if variant == "skip" else "Team A",
    }
    if variant == "blank":
        assert item.render({}).option_labels["choice_1"] == ""


def test_number_entry_spelling_with_typed_model_fallback(tmp_path):
    data, _, _ = source()
    earlier = data["SurveyElements"][1]["Payload"]
    earlier["Validation"] = {"Settings": {
        "Type": "ContentType", "ContentType": "ValidNumber",
        "ValidNumber": {"Min": "0", "Max": "250", "NumDecimals": "2"},
    }}
    report = import_qsf(data)
    report.survey.git.save(tmp_path / "numeric.ep")
    survey = Survey.git.load(tmp_path / "numeric.ep", sync_coop=False)
    assert survey["my_goal"].question_type == "numerical"
    assert survey["my_goal"].max_decimal_places == 2
    for prior, expected in [
        ({"answer": 2.5, "entered_text": "02.50"}, "02.50"),
        ({"answer": 2.5}, "2.5"),
        ({"answer": 0}, "0"),
        ({"answer": None}, ""),
        ({"answer": True}, ""),
        ({}, ""),
    ]:
        assert survey["feedback"].render({"my_goal": prior}).question_text == f"You wrote «{expected}»."


def field_label_source(kind="MC", values=("red", "blue")):
    from tests.surveys.test_qsf_native_randomization import instrument, randomizer

    data = instrument([["pick"]])
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionType=kind, Selector="SAVR" if kind == "MC" else "Likert",
        Choices={"7": {"Display": "${e://Field/color}"}, "2": {"Display": "green"}},
        ChoiceOrder=["2", "7"],
    )
    if kind == "Matrix":
        raw.update(
            SubSelector="SingleAnswer",
            Answers={"1": {"Display": "Low"}, "2": {"Display": "High"}},
        )
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(0, randomizer([
        {"Type": "EmbeddedData", "FlowID": f"FL_choice_{i}",
         "EmbeddedData": [{"Field": "color", "Value": value, "Type": "Custom"}]}
        for i, value in enumerate(values)
    ], SubSet=1))
    return data


@pytest.mark.parametrize("kind", ["MC", "Matrix"])
def test_embedded_label_uses_the_selected_scenario_after_reload(kind, tmp_path):
    report = import_qsf(field_label_source(kind))
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    path = tmp_path / "labels.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    name = report.assignments[0]["fields"]["color"]
    for scenario in report.scenario_list:
        selected = survey[name].answer_question_directly({"scenario": scenario})
        item = survey["pick"].render({name: selected})
        if kind == "Matrix":
            assert item.question_items == ["green", scenario["color"]]
            assert item.question_options == ["Low", "High"]
        else:
            assert item.question_options == ["green", scenario["color"]]


@pytest.mark.parametrize("case", ["collision", "unknown", "late", "default", "media", "logic", "graded"])
def test_field_labels_require_known_sources_and_supported_choices(case):
    data = field_label_source(values=("red", "green" if case == "collision" else "blue"))
    raw = data["SurveyElements"][0]["Payload"]
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if case == "late":
        flow.reverse()
    elif case == "unknown":
        raw["Choices"]["7"]["Display"] = "${e://Field/absent}"
    elif case == "default":
        raw["DefaultChoices"] = {"2": {"Selected": True}}
    elif case == "media":
        raw["Choices"]["7"]["Display"] += '<img src="example.png"/>'
    elif case == "logic":
        raw["DisplayLogic"] = {"ChoiceLocator": "q://QIDpick/SelectableChoice/2"}
    elif case == "graded":
        raw["GradingData"] = [{"ChoiceID": "7", "Grades": {"SC_x": 1}}]
    report = import_qsf(data)
    if case == "graded":
        name = report.assignments[0]["fields"]["color"]
        item = report.survey["pick"].render({name: {"answer": "blue"}})
        assert item.option_labels == {"choice_2": "green", "choice_7": "blue"}
        assert item.question_options == ["choice_2", "choice_7"]
        assert any(d.feature == "GradingData" for d in report.diagnostics)
        assert not any(d.feature == "PipedText" for d in report.diagnostics)
        return
    if case == "collision":
        name = report.assignments[0]["fields"]["color"]
        item = report.survey["pick"].render({name: {"answer": "green"}})
        assert item.option_labels == {"choice_2": "green", "choice_7": "green"}
        assert not any(d.feature == "PipedText" for d in report.diagnostics)
    else:
        assert any(d.feature == "PipedText" for d in report.diagnostics)


DISPLAYED = "${q://QID1/ChoiceGroup/DisplayedChoices}"


def sampled_choice(force="ON", size=1, force_type="ON"):
    data = instrument()
    follow, earlier, blocks, _ = data["SurveyElements"]
    blocks["Payload"][0]["BlockElements"][0].pop("SkipLogic")
    earlier["Payload"].update(
        Randomization={"Type": "SubSet", "TotalRandSubset": str(size)},
        Validation={"Settings": {"ForceResponse": force, "ForceResponseType": force_type}},
    )
    follow["Payload"]["QuestionText"] = f"[{DISPLAYED}] [{DISPLAYED}]"
    return data


def test_displayed_choice_reuses_the_only_required_label_after_reload(tmp_path):
    survey = import_qsf(sampled_choice()).survey
    survey.git.save(tmp_path / "draw")
    restored = Survey.git.load(tmp_path / "draw", sync_coop=False)
    assert restored["consent"].option_sample_size == 1
    follow = restored["feedback"]
    for label in restored["consent"].question_options:
        rendered = follow.render({"consent": {"answer": label}})
        assert rendered.question_text == f"[{label}] [{label}]"
    assert follow.render({}).question_text == "[] []"


@pytest.mark.parametrize("settings", [
    {"force": "OFF"}, {"force": "RequestResponse"}, {"force_type": "RequestResponse"},
    {"size": 2},
])
def test_displayed_choices_require_an_unambiguous_answer(settings):
    report = import_qsf(sampled_choice(**settings))
    assert DISPLAYED in report.survey["feedback"].question_text


def test_displayed_choice_is_not_available_on_the_same_page():
    data = sampled_choice()
    data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop(1)
    assert DISPLAYED in import_qsf(data).survey["feedback"].question_text


def swapped_labels(kind="MC", colors=("blue", "red")):
    data = field_label_source(kind)
    raw = data["SurveyElements"][0]["Payload"]
    raw["Choices"]["2"]["Display"] = "${e://Field/second}"
    draw = data["SurveyElements"][-1]["Payload"]["Flow"][0]
    for arm, color in zip(draw["Flow"], colors):
        arm["EmbeddedData"].append({"Field": "second", "Value": color, "Type": "Custom"})
    return data, draw


@pytest.mark.parametrize("kind", ["MC", "Matrix"])
@pytest.mark.parametrize("mode", ["scenario", "uniform", "balanced"])
def test_swapped_field_labels_remain_distinct_in_every_assignment(kind, mode):
    data, draw = swapped_labels(kind)
    draw["EvenPresentation"] = mode == "balanced"
    if mode == "balanced":
        # At entry the balanced draw is attached as a ScenarioList. Place
        # it after a question to exercise the shared-state runtime path.
        from tests.surveys.test_qsf_native_randomization import instrument as native

        intro = native([["intro"]])["SurveyElements"]
        elements = data["SurveyElements"]
        elements.insert(0, intro[0])
        elements[-2]["Payload"].append(dict(intro[1]["Payload"][0], ID="BL_intro"))
        elements[-1]["Payload"]["Flow"].insert(
            0, dict(Type="Block", ID="BL_intro", FlowID="FL_intro")
        )
    report = import_qsf(data, attach_random_rows=mode == "scenario", allocation_scope="labels")
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    plan = report.assignments[0]
    for index, expected in enumerate([["blue", "red"], ["red", "blue"]]):
        if mode == "scenario":
            context = {"scenario": report.scenario_list[index]}
        elif mode == "uniform":
            context = {plan["draw"]: {"answer": 0.25 + index / 2}}
        else:
            context = {plan["question"]: {"answer": str(index)}}
        for name in plan["fields"].values():
            context[name] = survey[name].answer_question_directly(context)
        item = survey["pick"].render(context)
        assert (item.question_options if kind == "MC" else item.question_items) == expected


@pytest.mark.parametrize("case", ["same", "blank", "independent", "sparse"])
def test_possible_label_collisions_preserve_keys_for_bound_fields(case):
    data, draw = swapped_labels()
    if case == "independent":
        from copy import deepcopy

        other = deepcopy(draw)
        other["FlowID"] = "FL_independent"
        for arm, second in zip(draw["Flow"], other["Flow"]):
            second["FlowID"] += "_independent"
            second["EmbeddedData"].pop(0)
            arm["EmbeddedData"].pop()
        data["SurveyElements"][-1]["Payload"]["Flow"].insert(1, other)
    elif case == "sparse":
        draw["Flow"][1]["EmbeddedData"].pop()
    else:
        draw["Flow"][1]["EmbeddedData"][1]["Value"] = "blue" if case == "same" else ""
    report = import_qsf(data, attach_random_rows=False)
    if case == "blank":
        assert any(d.feature == "PipedText" for d in report.diagnostics)
        return
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    item = report.survey["pick"]
    assert item.question_options == ["choice_2", "choice_7"]
    assert set(item.option_labels) == set(item.question_options)
    assert item.option_labels["choice_2"] != item.option_labels["choice_7"]


def recoded_choice():
    data = instrument()
    follow, source, blocks, _ = data["SurveyElements"]
    blocks["Payload"][0]["BlockElements"][0].pop("SkipLogic")
    source["Payload"]["RecodeValues"] = {"3": "-12", "7": "007"}
    source["Payload"]["Randomization"] = {"Type": "All"}
    follow["Payload"]["QuestionText"] = "Rating: [${q://QID1/SelectedChoicesRecode}]"
    return data


@pytest.mark.parametrize("label", ["Oui", "🍵", "L'été &amp; thé", 'The "good" one'])
def test_submitted_choice_pipes_original_code_by_label_after_shuffle(label):
    data = recoded_choice()
    source = data["SurveyElements"][1]["Payload"]
    source["Choices"]["7"]["Display"] = label
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.questions_to_randomize == ["consent"]
    for answer, code in [
        (survey["consent"].question_options[0], "007"), ("Non", "-12"),
        ("unknown", ""), (None, ""),
    ]:
        context = {"consent": {"answer": answer}} if answer is not None else {}
        assert survey["feedback"].render(context).question_text == f"Rating: [{code}]"


@pytest.mark.parametrize("problem", ["missing", "partial", "noninteger", "duplicate", "same page", "attribute"])
def test_unproven_choice_code_remains_visible_for_review(problem):
    data = recoded_choice()
    follow, source, blocks, _ = data["SurveyElements"]
    row = source["Payload"]
    if problem == "missing":
        del row["RecodeValues"]
    elif problem == "partial":
        del row["RecodeValues"]["7"]
    elif problem == "noninteger":
        row["RecodeValues"]["7"] = "x"
    elif problem == "duplicate":
        row["Choices"]["7"]["Display"] = "[3]"
        row["Choices"]["3"]["Display"] = "&nbsp;"
    elif problem == "same page":
        blocks["Payload"][0]["BlockElements"].pop(1)
    elif problem == "attribute":
        follow["Payload"]["QuestionText"] = '<span title="${q://QID1/SelectedChoicesRecode}">Rate</span>'
    report = import_qsf(data)
    assert any(d.feature == "PipedText" and d.source_id == "QID2" for d in report.diagnostics)


def test_recode_distinguishes_repeated_labels_after_shuffle():
    data = recoded_choice()
    for choice in data["SurveyElements"][1]["Payload"]["Choices"].values():
        choice["Display"] = "Same"
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.questions_to_randomize == ["consent"]
    assert survey["consent"].question_options == ["Same [7]", "Same [3]"]
    for option, code in [("Same [7]", "007"), ("Same [3]", "-12"), ("Same", "")]:
        rendered = survey["feedback"].render({"consent": {"answer": option}})
        assert rendered.question_text == f"Rating: [{code}]"
    assert survey["feedback"].render({}).question_text == "Rating: []"


def test_recode_uses_native_choice_id_when_source_labels_are_blank():
    data = recoded_choice()
    for choice in data["SurveyElements"][1]["Payload"]["Choices"].values():
        choice["Display"] = "&nbsp;"
    report = import_qsf(data)
    assert not report.diagnostics
    for option, code in zip(report.survey["consent"].question_options, ["007", "-12"]):
        rendered = report.survey["feedback"].render({"consent": {"answer": option}})
        assert rendered.question_text == f"Rating: [{code}]"


def test_arithmetic_with_a_bare_answer_reference_stays_under_review():
    data = recoded_choice()
    data["SurveyElements"][0]["Payload"]["QuestionText"] += " Sum $e{ q://QID1/SelectedChoicesRecode + 1 }"
    report = import_qsf(data)
    assert any(d.feature == "PipedText" and d.source_id == "QID2" for d in report.diagnostics)


def test_shuffled_forms_feed_stable_matrix_rows_after_draw(tmp_path):
    from tests.surveys.test_qsf_native_randomization import instrument, set_options

    data = instrument([["city", "food"], ["rate"]])
    set_options(data, ["city", "food"])
    city, food, rate, *_ = data["SurveyElements"]
    for e in (city, food):
        e["Payload"].update(
            Selector="FORM", ChoiceOrder=["3", "1"],
            Choices={"1": {"Display": "Other"}, "3": {"Display": "Favorite"}},
        )
    rate["Payload"].update(
        QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
        Choices={
            "8": {"Display": "${q://QIDcity/ChoiceTextEntryValue/3}"},
            "2": {"Display": "${q://QIDfood/ChoiceTextEntryValue/1}"},
        },
        ChoiceOrder=["8", "2"],
        Answers={"1": {"Display": "Low"}, "2": {"Display": "High"}},
    )
    result = import_qsf(data)
    assert not any(d.feature in ("PipedText", "RandomizeQuestions") for d in result.diagnostics)
    result.survey.git.save(tmp_path / "forms.ep", sync_coop=False)
    survey = Survey.git.load(tmp_path / "forms.ep", sync_coop=False)
    a, _, _, b, name = survey.question_names
    assert survey.question_order["block_order"]
    matrix = survey[name]
    assert matrix.question_items == ["row_8", "row_2"]
    for answer in ("", "{{ literal }}"):
        received = {k: {"answer": answer} for k in (a, b)} if answer else {}
        assert matrix.render(received).item_labels == {"row_8": answer, "row_2": answer}
    assert matrix.render({a: {"answer": "Rome"}}).item_labels == {"row_8": "Rome", "row_2": ""}


@pytest.mark.parametrize("case", ["same_draw", "subset", "repeated", "other_arm"])
def test_question_shuffle_never_assumes_prior_answer_order(case):
    from tests.surveys.test_qsf_native_randomization import instrument, set_options, shuffle

    data = instrument([["one", "two"], ["later"]])
    set_options(data, ["one", "two"], size=1 if case == "subset" else None)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if case == "repeated":
        flow.insert(1, dict(flow[0], FlowID="FL_again"))
    if case == "other_arm":
        shuffle(data)
    token = "${q://QIDone/ChoiceTextEntryValue}"
    data["SurveyElements"][1 if case == "same_draw" else 2]["Payload"]["QuestionText"] = token
    assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)


def binary_followup():
    data = recoded_choice()
    follow, source, _, _ = data["SurveyElements"]
    source["Payload"]["Validation"] = {"Settings": {"ForceResponse": "ON"}}
    follow["Payload"]["QuestionText"] = "Alternative [${q://QID1/ChoiceGroup/UnselectedChoices}]"
    return data


def test_complement_uses_the_actual_selection_after_choice_shuffle():
    report = import_qsf(binary_followup())
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.questions_to_randomize == ["consent"]
    for selected, other in [("Oui", "Non"), ("Non", "Oui"), (None, "")]:
        context = {"consent": {"answer": selected}} if selected else {}
        assert survey["feedback"].render(context).question_text == f"Alternative [{other}]"


@pytest.mark.parametrize("case", ["optional", "three", "same_page", "checkbox"])
def test_complement_requires_one_proven_alternative(case):
    data = binary_followup()
    _, source, blocks, _ = data["SurveyElements"]
    raw = source["Payload"]
    if case == "optional":
        raw.pop("Validation")
    elif case == "three":
        raw["Choices"]["5"] = {"Display": "Maybe"}
        raw["ChoiceOrder"].append("5")
    elif case == "same_page":
        blocks["Payload"][0]["BlockElements"].pop(1)
    else:
        raw["Selector"] = "MAVR"
    assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("multiple", [False, True])
def test_individual_choice_write_in_survives_reload(multiple):
    data = recoded_choice()
    follow, source, _, _ = data["SurveyElements"]
    source["Payload"].pop("Randomization")
    if multiple:
        source["Payload"]["Selector"] = "MAVR"
    source["Payload"]["Choices"]["7"]["TextEntry"] = "true"
    follow["Payload"]["QuestionText"] = "Detail [${q://QID1/ChoiceTextEntryValue/7}]"
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    for answer, text in [
        ("Oui: A: {{ other }}", "A: {{ other }}"), ("Oui", ""), ("Non", ""), (None, ""),
    ]:
        value = [answer] if multiple else answer
        context = {"consent": {"answer": value}, "other": "bad"} if answer else {}
        assert survey["feedback"].render(context).question_text == f"Detail [{text}]"
    follow["Payload"]["QuestionText"] = "Detail [${q://QID1/ChoiceTextEntryValue/3}]"
    assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)


def test_choice_description_uses_authored_id_without_reading_a_response():
    data = recoded_choice()
    follow, source, blocks, _ = data["SurveyElements"]
    blocks["Payload"][0]["BlockElements"].reverse()
    source["Payload"]["Choices"]["7"]["Display"] = "<span>Tea &amp; coffee</span>"
    follow["Payload"]["QuestionText"] = "Rate ${q://QID1/ChoiceDescription/7}."
    report = import_qsf(data)
    assert report.survey["feedback"].question_text == "Rate Tea & coffee."
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    for bad in ("{{ other }}", "${e://Field/unsafe}", "<img src='x'>", "<script>bad()</script>"):
        source["Payload"]["Choices"]["7"]["Display"] = bad
        assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)


def test_hosted_write_in_filter_keeps_external_environment_unchanged():
    from jinja2.sandbox import SandboxedEnvironment
    from edsl import QuestionFreeText

    env = SandboxedEnvironment()
    original = env.filters.copy()
    question = QuestionFreeText(
        question_name="results",
        question_text='Region [{{ area.answer | write_in_text("Other") | verbatim }}]',
    )
    rendered = question.render(
        {"area": {"answer": ["North", "Other: {{ raw }}"]}, "raw": "bad"}, jinja_env=env,
    )
    assert rendered.question_text == "Region [{{ raw }}]"
    assert env.filters == original


def test_selected_choice_with_write_in_uses_the_requested_part_after_reload(tmp_path):
    data = recoded_choice()
    follow, source, _, _ = data["SurveyElements"]
    source["Payload"].pop("Randomization")
    source["Payload"]["Choices"]["7"].update(Display="L'été &amp; thé:", TextEntry="true")
    follow["Payload"]["QuestionText"] = (
        "Label [${q://QID1/ChoiceGroup/SelectedChoices}] "
        "Value [${q://QID1/ChoiceGroup/SelectedChoicesTextEntry}]"
    )
    report = import_qsf(data)
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    path = tmp_path / "written.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    label = "L'été & thé:"
    for answer, chosen, text in [
        ("Non", "Non", "Non"), (label, label, label), (None, "", ""),
        (label + ": test: {{ x }}", label, "test: {{ x }}"),
    ]:
        context = {"consent": {"answer": answer}, "x": "bad"} if answer else {}
        assert survey["feedback"].render(context).question_text == f"Label [{chosen}] Value [{text}]"


@pytest.mark.parametrize("multiple", [False, True])
def test_selected_text_from_two_named_write_ins(multiple):
    data = recoded_choice()
    follow, source, _, _ = data["SurveyElements"]
    source["Payload"].pop("Randomization")
    if multiple:
        source["Payload"]["Selector"] = "MAVR"
    for option in source["Payload"]["Choices"].values():
        option["TextEntry"] = "true"
    follow["Payload"]["QuestionText"] = "Value [${q://QID1/ChoiceGroup/SelectedChoicesTextEntry}]"
    report = import_qsf(data)
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    if multiple:
        context = {"consent": {"answer": ["Non: elsewhere", "Oui: here: {{ x }}"]}, "x": "wrong"}
        assert report.survey["feedback"].render(context).question_text == "Value [here: {{ x }}, elsewhere]"
    else:
        for label in ["Oui", "Non"]:
            context = {"consent": {"answer": label + ": text"}}
            assert report.survey["feedback"].render(context).question_text == "Value [text]"


def matrix_followup(selector="Likert", multiple=False):
    data, block, follow = source()
    raw = data["SurveyElements"][1]["Payload"]
    raw.update(
        QuestionType="Matrix", Selector=selector,
        SubSelector=("MultipleAnswer" if multiple else "SingleAnswer") if selector == "Likert" else "Long",
        ChoiceOrder=["4", "2", "6"],
        Choices={"2": {"Display": "Tea"}, "4": {"Display": "Coffee"}, "6": {"Display": "Juice"}},
        AnswerOrder=["8", "3"], Answers={"3": {"Display": "No"}, "8": {"Display": "Yes"}},
    )
    return data, block, follow


@pytest.mark.parametrize("multiple", [False, True])
def test_matrix_selected_rows_use_column_id_and_ignore_submission_order(multiple):
    data, _, follow = matrix_followup(multiple=multiple)
    follow["QuestionText"] = "Liked [${q://QID1/ChoiceGroup/SelectedChoicesForAnswer/8}]"
    report = import_qsf(data)
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    matrix, question = survey.questions
    for answers, expected in [
        ({"Juice": "Yes", "Coffee": "Yes", "Tea": "No"}, "Coffee, Juice"),
        ({"Tea": "Yes"}, "Tea"), ({"Tea": "No"}, ""), ({}, ""),
    ]:
        if multiple:
            answers = {k: [v] for k, v in answers.items()}
        context = {matrix.question_name: {"answer": answers}} if answers else {}
        assert question.render(context).question_text == f"Liked [{expected}]"


def test_expanded_matrix_cell_pipe_uses_both_authored_ids():
    data, _, follow = matrix_followup("TE")
    follow["QuestionText"] = "Entry [${q://QID1/ChoiceTextEntryValue/2/8}]"
    report = import_qsf(data)
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    cells = survey.questions[:-1]
    answers = {q.question_name: {"answer": q.question_name} for q in cells}
    assert len(cells) == 6
    assert cells[2].question_name.endswith("_2_8")
    answers[cells[2].question_name]["answer"] = "{{ untouched }}"
    assert survey["feedback"].render(answers).question_text == "Entry [{{ untouched }}]"
    assert survey["feedback"].render({}).question_text == "Entry []"


@pytest.mark.parametrize("variant", ["missing_column", "same_page", "conditional", "bad_cell"])
def test_unresolved_matrix_pipes_remain_visible(variant):
    data, block, follow = matrix_followup("TE" if variant == "bad_cell" else "Likert")
    token = "ChoiceGroup/SelectedChoicesForAnswer/8"
    if variant == "same_page":
        block["BlockElements"].pop(1)
    elif variant == "conditional":
        data["SurveyElements"][1]["Payload"]["Choices"]["4"]["DisplayLogic"] = {"custom": True}
    elif variant == "bad_cell":
        token = "ChoiceTextEntryValue/8/2"
    else:
        token = "ChoiceGroup/SelectedChoicesForAnswer/1"
    follow["QuestionText"] = "Check [${q://QID1/" + token + "}]"
    assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)


def test_cli_piping_recipe_is_discoverable_and_rehearses_saved_prompts(tmp_path, monkeypatch):
    import json
    import runpy
    from click.testing import CliRunner
    from edsl.__main__ import app

    runner = CliRunner()
    monkeypatch.chdir(tmp_path)

    def invoke(*args):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]

    data, _, follow = matrix_followup()
    follow["QuestionText"] = "Liked [${q://QID1/ChoiceGroup/SelectedChoicesForAnswer/8}]"
    (tmp_path / "matrix.qsf").write_text(json.dumps(data))
    receipt = invoke("surveys", "import-qsf", "matrix.qsf", "--output", "matrix.ep")
    assert receipt["answer_piping_questions"] == ["feedback"]
    command = receipt["answer_piping_guide"]
    hits = invoke("skills", "search", "pipe a write-in answer and list matching matrix rows", "--snippets")
    assert hits["results"][0]["snippet"]["show_command"] == command
    recipe = invoke(*command.split()[1:], "--json")["files"][0]["content"]
    for lang, file in [("python", "build.py"), ("json", "visits.json")]:
        (tmp_path / file).write_text(recipe.split("```" + lang + "\n")[1].split("```")[0])
    runpy.run_path("build.py")
    shown = invoke("surveys", "show", "visits.ep")
    assert shown["answer_piping_guide"] == command
    assert shown["answer_piping_questions"] == ["followup"]
    results = invoke("surveys", "check-prompts", "visits.ep", "--cases", "visits.json")
    assert len(results["checks"]) == 2 and all(c["passed"] for c in results["checks"])


def test_prompt_sums_use_only_complete_decimal_entries():
    data, _, follow = source()
    raw = data["SurveyElements"][1]["Payload"]
    raw.update(Selector="FORM", Choices={"2": {"Display": "Tax"}, "7": {"Display": "Price"}},
               ChoiceOrder=["7", "2"])
    follow["QuestionText"] = "Total $$e{q://QID1/ChoiceTextEntryValue/2 + q://QID1/ChoiceTextEntryValue/7}"
    report = import_qsf(data)
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    first, second, question = Survey.from_dict(report.survey.to_dict()).questions
    for a, b, total in [(".10", "0.20", "0.3"), ("0", "0", "0"), ("12.50", "-2.50", "10"),
                        ("bad", "5", ""), ("{{ user }}", "1", ""), ("1", "", "")]:
        context = {first.question_name: {"answer": a}, second.question_name: {"answer": b}}
        assert question.render(context).question_text == "Total $" + total
    assert question.render({}).question_text == "Total $"


def test_prompt_sum_uses_recode_values_and_never_evaluates_arbitrary_math():
    data = recoded_choice()
    follow = data["SurveyElements"][0]["Payload"]
    follow["QuestionText"] = "Twice $e{q://QID1/SelectedChoicesRecode + q://QID1/SelectedChoicesRecode}"
    report = import_qsf(data)
    question = report.survey["feedback"]
    assert question.render({"consent": {"answer": "Oui"}}).question_text == "Twice 14"
    assert question.render({"consent": {"answer": "Non"}}).question_text == "Twice -24"
    for other in ["unknown()", "q://missing/SelectedChoicesRecode", "q://QID1/SelectedChoices", "1 * 2"]:
        follow["QuestionText"] = "No $e{q://QID1/SelectedChoicesRecode + " + other + "}"
        assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("same_page", [True, False])
def test_first_ranked_choice_uses_submitted_order_in_both_runtimes(same_page):
    data, block, follow = source()
    if same_page:
        block["BlockElements"].pop(1)
    data["SurveyElements"][1]["Payload"].update(
        QuestionType="RO", Selector="DND", SubSelector="TX",
        Choices={"4": {"Display": "Tea"}, "2": {"Display": "Coffee"}},
        ChoiceOrder=["4", "2"], Validation={"Settings": {"Type": "None", "ForceResponse": "ON"}},
    )
    follow["QuestionText"] = "Top [${q://QID1/ChoiceGroup/ChoiceWithLowestValue}]"
    report = import_qsf(data)
    if same_page:
        assert any(d.feature == "PipedText" for d in report.diagnostics)
        return
    ranking, prompt = Survey.from_dict(report.survey.to_dict()).questions
    for answer, label in [
        (["Coffee", "Tea"], "Coffee"), ({"Tea": 2, "Coffee": 1}, "Coffee"),
        (["Tea", "Coffee"], "Tea"), (None, ""), ({"Tea": 1, "Coffee": 1}, ""),
        ({"Tea": True, "Coffee": 2}, ""), (["Tea"], ""), (["Tea", "Unknown"], ""),
    ]:
        context = {ranking.question_name: {"answer": answer}} if answer else {}
        assert prompt.render(context).question_text == f"Top [{label}]"


@pytest.mark.parametrize("mode", ["valid", "missing", "partial", "multi", "same_page"])
def test_matrix_answer_and_recode_resolve_both_source_ids(mode):
    data, block, follow = matrix_followup(multiple=mode == "multi")
    if mode == "same_page":
        block["BlockElements"].pop(1)
    if mode != "missing":
        data["SurveyElements"][1]["Payload"]["RecodeValues"] = (
            {"8": "0"} if mode == "partial" else {"8": "0", "3": "-5"}
        )
    follow["QuestionText"] = "Tea [${q://QID1/ChoiceGroup/SelectedAnswers/2}] [${q://QID1/SelectedAnswerRecode/2}]"
    report = import_qsf(data)
    if mode != "valid":
        assert any(d.feature == "PipedText" for d in report.diagnostics)
        return
    matrix, prompt = Survey.from_dict(report.survey.to_dict()).questions
    for answer, expected in [
        ({"Coffee": "No", "Tea": "Yes"}, "[Yes] [0]"),
        ({"Tea": "No"}, "[No] [-5]"), ({"Tea": ["Yes"]}, "[] []"),
        ({"Coffee": "Yes"}, "[] []"), ({}, "[] []"),
    ]:
        context = {matrix.question_name: {"answer": answer}} if answer else {}
        assert prompt.render(context).question_text == f"Tea {expected}"


@pytest.mark.parametrize("different", [True, False])
def test_matrix_recall_keeps_fixed_keys_and_uniform_default(different):
    from edsl.cli_commands.surveys import _answer_piping_guidance
    data, _, follow = matrix_followup()
    data["SurveyElements"][1]["Payload"]["RecodeValues"] = {"8": "42", "3": "0"}
    follow.update(
        QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
        QuestionText="Change rating?", ChoiceOrder=["6", "2"],
        Choices={i: {"Display": f"Row {i} (${{q://QID1/SelectedAnswerRecode/{i}}})"} for i in ("2", "6")},
        AnswerOrder=["9", "7"], Answers={"7": {"Display": "Keep"}, "9": {"Display": "Change"}},
        DefaultChoices={"2": {"7": {"Selected": True}}, "6": {"9" if different else "7": {"Selected": True}}},
        Randomization={"Type": "All"},
    )
    report = import_qsf(data)
    if different:
        assert any(d.feature == "DefaultChoices" for d in report.diagnostics)
        return
    survey = Survey.from_dict(report.survey.to_dict())
    matrix, target = survey.questions
    assert _answer_piping_guidance(survey)["answer_piping_questions"] == [target.question_name]
    answer = {"Tea": "Yes", "Juice": "No"}
    rendered = target.render({matrix.question_name: {"answer": answer}})
    assert rendered.item_labels == {"row_6": "Row 6 (0)", "row_2": "Row 2 (42)"}
    assert rendered.question_items == ["row_6", "row_2"]
    settings = report.humanize_schema["questions"][target.question_name]
    assert settings["preselection"]["rules"] == [
        {"match": {"type": "all"}, "option": {"type": "text", "value": "Keep"}}
    ]


def test_passive_message_hides_answer_before_substitution_without_editing_source():
    data, _, follow = source()
    original = (
        "<style>\n#unused { display:none; }\n</style>\nHello<br>"
        "<div id='old' style='display:none'>${q://QID99/ChoiceTextEntryValue}</div>"
        '<span style="DISPLAY: none;">' + PIPE + "</span>Done"
    )
    follow.update(QuestionType="DB", Selector="TB", QuestionText=original)
    report = import_qsf(data)
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    assert report.survey["feedback"].question_text == "Hello\nDone"
    assert next(q.raw_text for q in report.source.questions if q.id == "QID2") == original


@pytest.mark.parametrize("fragment", [
    '<p style="display:none" style="display:block">Hidden</p>',
    '<p style="display:none; display:block">Hidden</p>',
    '<div style="display:none"><img src="photo"></div>',
    '<p style="display:none">Hidden',
    '<style>p {display:block !important}</style><p style="display:none">Hidden</p>',
    '<style>#live {display:none}</style><p id="live">Content</p><p style="display:none">Hidden</p>',
])
def test_uncertain_message_visibility_needs_review(fragment):
    data, _, follow = source()
    follow.update(QuestionType="DB", Selector="TB", QuestionText="Intro" + fragment)
    report = import_qsf(data)
    assert any(d.feature == "Visibility" for d in report.diagnostics)
    assert "feedback" not in report.survey.question_names


@pytest.mark.parametrize("same_page", [False, True])
def test_unknown_enclosing_branch_keeps_only_submitted_local_pipes(same_page):
    from tests.surveys.test_qsf_native_randomization import instrument as blocks

    data = blocks([["entry", "follow"], ["outside"]])
    entry, follow, outside, bank, flow = data["SurveyElements"]
    follow["Payload"]["QuestionText"] = outside["Payload"]["QuestionText"] = (
        "Recall [${q://QIDentry/ChoiceTextEntryValue}]"
    )
    if not same_page:
        bank["Payload"][0]["BlockElements"].insert(1, {"Type": "Page Break"})
    steps = flow["Payload"]["Flow"]
    first = steps[0]
    steps[0] = {
        "Type": "Branch", "FlowID": "FL_unknown", "BranchLogic": {"Type": "unknown"},
        "Flow": [first, dict(first, FlowID="FL_again")],
    }
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert "${q://" in survey["outside"].question_text
    for suffix in ("", "_2"):
        q = survey["follow" + suffix]
        if same_page:
            assert "${q://" in q.question_text
        else:
            context = {"entry": {"answer": "one"}, "entry_2": {"answer": "two"}}
            assert q.render(context).question_text == ("Recall [two]" if suffix else "Recall [one]")


@pytest.mark.parametrize("shuffle", [False, True])
def test_checkbox_pipe_requires_fixed_display_order(shuffle):
    from edsl.cli_commands.surveys import _answer_piping_guidance

    data = recoded_choice()
    follow, source, _, _ = data["SurveyElements"]
    source["Payload"]["Selector"] = "MAVR"
    if not shuffle:
        source["Payload"].pop("Randomization")
    follow["Payload"]["QuestionText"] = "Picked [${q://QID1/ChoiceGroup/SelectedChoices}]"
    report = import_qsf(data)
    if shuffle:
        assert any(d.feature == "PipedText" for d in report.diagnostics)
        return
    survey = Survey.from_dict(report.survey.to_dict())
    assert _answer_piping_guidance(survey)["answer_piping_questions"] == ["feedback"]
    for answer, expected in [
        (["Non", "Oui"], "Oui, Non"), (["Non"], "Non"), ([], ""), (None, ""),
        (["Oui", "Oui"], ""), (["Unknown"], ""), (["Non: unlisted"], ""),
    ]:
        values = {"consent": {"answer": answer}} if answer is not None else {}
        assert survey["feedback"].render(values).question_text == f"Picked [{expected}]"


def branch_entries():
    from tests.surveys.test_qsf_native_randomization import instrument as blocks
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = blocks([["route"], ["entry"], ["recall"], ["after"]])
    route, entry, recall, after, bank, root = data["SurveyElements"]
    route["Payload"].update(
        QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "First"}, "2": {"Display": "Second"}},
    )
    recall["Payload"]["QuestionText"] = after["Payload"]["QuestionText"] = (
        "Recall [${q://QIDentry/ChoiceTextEntryValue}]"
    )
    start, source, target, end = root["Payload"]["Flow"]
    arms = [
        branch("QIDroute", str(i), [
            dict(source, FlowID=f"FL_source_{i}"),
            dict(target, FlowID=f"FL_target_{i}"),
        ], f"FL_arm_{i}")
        for i in (1, 2)
    ]
    root["Payload"]["Flow"] = [start, *arms, end]
    return data, arms


@pytest.mark.parametrize("numeric", [True, False])
def test_shared_entry_block_pipes_only_its_own_branch(tmp_path, numeric):
    data, _ = branch_entries()
    if numeric:
        data["SurveyElements"][1]["Payload"]["Validation"] = {"Settings": {
            "Type": "ContentType", "ContentType": "ValidNumber",
            "ValidNumber": {"Min": "0", "Max": "250", "NumDecimals": "2"},
        }}
    result = import_qsf(data)
    path = tmp_path / "branches.ep"
    result.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    context = {
        "entry": {"answer": 0} if numeric else {"answer": "{{ literal }}"},
        "entry_2": {"answer": 2.5, "entered_text": "02.50"} if numeric else {"answer": "two"},
    }
    for suffix, value in [("", "0" if numeric else "{{ literal }}"), ("_2", "02.50" if numeric else "two")]:
        q = survey["recall" + suffix]
        assert q.render(context).question_text == f"Recall [{value}]"
        other = {k: v for k, v in context.items() if k != "entry" + suffix}
        assert q.render(other).question_text == "Recall []"
    after = survey["after"]
    if numeric:
        # Entered numeric formatting still needs an explicit route binding.
        assert "${q://" in after.question_text
    else:
        assert after.render(context).question_text == "Recall []"
        for route, value in [("First", "{{ literal }}"), ("Second", "two")]:
            context["route"] = {"answer": route}
            assert after.render(context).question_text == f"Recall [{value}]"
        del context["entry_2"]
        assert after.render(context).question_text == "Recall []"


@pytest.mark.parametrize("case", ["later", "twice", "unknown", "duplicate_flow_id", "form"])
def test_ambiguous_branch_entry_is_left_for_review(case):
    data, arms = branch_entries()
    flow = arms[0]["Flow"]
    if case == "later":
        flow.reverse()
    elif case == "twice":
        flow.insert(1, dict(flow[0], FlowID="FL_extra"))
    elif case == "unknown":
        arms[0]["BranchLogic"] = {"Type": "unknown"}
    elif case == "duplicate_flow_id":
        flow[0]["FlowID"] = arms[1]["Flow"][0]["FlowID"]
    else:
        data["SurveyElements"][1]["Payload"].update(
            Selector="FORM", Choices={"1": {"Display": "Goal"}}, ChoiceOrder=["1"]
        )
    result = import_qsf(data)
    assert "${q://" in result.survey["recall"].question_text
    assert any(d.feature == "PipedText" and d.source_id == "QIDrecall" for d in result.diagnostics)


def numeric_followup():
    data, block, follow = source()
    data["SurveyElements"][1]["Payload"]["Validation"] = {"Settings": {
        "Type": "ContentType", "ContentType": "ValidNumber",
        "ValidNumber": {"Min": "0", "Max": "2000", "NumDecimals": "2"},
    }}
    return data, block, follow


def test_scaled_matrix_prices_keep_keys_on_backtrack_and_duplicate_labels(tmp_path):
    from edsl.cli_commands.surveys import _answer_piping_guidance

    data, _, follow = numeric_followup()
    follow.update(
        QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
        QuestionText="Accept these offers?", ChoiceOrder=["7", "3"],
        Choices={
            "7": {"Display": "$$e{round(q://QID1/ChoiceTextEntryValue * 0.1,2)}"},
            "3": {"Display": "$$e{q://QID1/ChoiceTextEntryValue * 0.2}"},
        },
        AnswerOrder=["9", "7"], Answers={"7": {"Display": "Keep"}, "9": {"Display": "Sell"}},
    )
    report = import_qsf(data)
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    report.survey.git.save(tmp_path / "offers.ep")
    survey = Survey.git.load(tmp_path / "offers.ep", sync_coop=False)
    assert "feedback" in _answer_piping_guidance(survey)["answer_piping_questions"]
    for price, labels in [(None, ["$", "$"]), (0, ["$0", "$0"]), (10.05, ["$1.01", "$2.01"])]:
        question = survey["feedback"].render({"my_goal": {"answer": price}})
        assert question.question_items == ["row_7", "row_3"]
        assert question.item_labels == dict(zip(question.question_items, labels))
        supplied = {"row_7": "Sell", "row_3": "Keep"}
        assert question.create_response_model()(answer=supplied).model_dump()["answer"] == supplied


def test_scaled_decimal_recodes_are_looked_up_after_shuffle():
    data = recoded_choice()
    data["SurveyElements"][1]["Payload"]["RecodeValues"] = {"3": "1", "7": "0.25"}
    data["SurveyElements"][0]["Payload"]["QuestionText"] = (
        "Units $e{round( (1014 - (q://QID1/SelectedChoicesRecode * 110)) / 19.5) }"
    )
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    for label, expected in [("Oui", "51"), ("Non", "46"), ("missing", ""), (None, "")]:
        assert survey["feedback"].render({"consent": {"answer": label}}).question_text == "Units " + expected


def test_ordinal_numeric_pipe_and_rounded_product_use_the_submitted_number():
    data, _, follow = numeric_followup()
    follow["QuestionText"] = (
        "Entered ${q://QID1/ChoiceNumericEntryValue/1}, total $e{round(q://QID1/ChoiceTextEntryValue * 57.2)}!"
    )
    question = import_qsf(data).survey["feedback"]
    assert question.render({"my_goal": {"answer": 2.5, "entered_text": "02.50"}}).question_text == "Entered 02.50, total 143!"
    assert question.render({}).question_text == "Entered , total !"


@pytest.mark.parametrize("body", [
    "q://QID1/ChoiceTextEntryValue * unknown()", "q://QID1/ChoiceTextEntryValue * 2 + 1",
    "round((q://QID1/ChoiceTextEntryValue * 5) / 0)", "round(q://QID1/ChoiceTextEntryValue * 3,9)",
    "round(q://QID1/ChoiceTextEntryValue * 2", "q://QID1/ChoiceTextEntryValue * 1e6",
    "q://QID1/ChoiceTextEntryValue * 1.2)", "q://QID9/ChoiceTextEntryValue * 1",
])
def test_unrecognized_scaled_input_is_not_evaluated(body):
    data, _, follow = numeric_followup()
    follow["QuestionText"] = "Total $e{" + body + "}"
    report = import_qsf(data)
    assert any(d.feature == "PipedText" for d in report.diagnostics)
    assert report.survey["feedback"].question_text == follow["QuestionText"]


@pytest.mark.parametrize("case", ["same page", "unvalidated", "wrong index", "attribute"])
def test_numeric_references_require_a_known_submitted_input(case):
    data, block, follow = numeric_followup()
    follow["QuestionText"] = "Entered ${q://QID1/ChoiceNumericEntryValue/1}"
    if case == "same page":
        block["BlockElements"].pop(1)
    elif case == "unvalidated":
        del data["SurveyElements"][1]["Payload"]["Validation"]
    elif case == "wrong index":
        follow["QuestionText"] = follow["QuestionText"].replace("/1}", "/7}")
    else:
        follow["QuestionText"] = '<a title="$e{q://QID1/ChoiceTextEntryValue * 2}">link</a>'
    assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)


def test_numeric_feedback_rejects_malformed_operands_and_rounds_ties_away_from_zero():
    from edsl.utilities.jinja import answer_scale

    assert answer_scale("-1.005", 1, places=2) == "-1.01"
    assert answer_scale("0.1", "0.2") == "0.02"
    for value in (False, {}, "1e1000", float("inf"), 10**5000, "{{ other.answer }}"):
        assert answer_scale(value, "1.2") == ""
    assert answer_scale(1, 1, divisor=0, places=1) == ""
    assert answer_scale(1, 1, divisor=3) == ""


def message_on_entry_page():
    data, block, follow = source()
    block["BlockElements"].pop(1)
    follow.update(QuestionType="DB", Selector="TB", QuestionText=f"Now <b>{PIPE}</b> [{PIPE}].")
    return data, block, follow


def form_recap():
    data, block, follow = source()
    data["SurveyElements"][1]["Payload"].update(
        Selector="FORM", ChoiceOrder=["7", "3"],
        Choices={"7": {"Display": "Start"}, "3": {"Display": "End"}},
    )
    follow.update(
        QuestionType="TE", Selector="FORM", ChoiceOrder=["9", "2"],
        Choices={"9": {"Display": "Low"}, "2": {"Display": "High"}},
        QuestionText="From [${q://QID1/ChoiceTextEntryValue/7}] to [${q://QID1/ChoiceTextEntryValue/3}].",
    )
    block["BlockElements"].pop(1)
    return data, block, follow


@pytest.mark.parametrize("submitted", [False, True])
def test_form_recap_respects_submission_boundary(submitted):
    data, block, _ = form_recap()
    if submitted:
        block["BlockElements"].insert(1, {"Type": "Page Break"})
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    start, end, low, high = survey.question_names
    assert (survey.get_question_group(start) == survey.get_question_group(low)) == (not submitted)
    assert report.questions[-1].get("blank_entry_pipes", []) == (
        [] if submitted else ["QID1/7", "QID1/3"]
    )
    context = {start: {"answer": "one"}, end: {"answer": "two"}}
    expected = "From [one] to [two]." if submitted else "From [] to []."
    for name, label in [(low, "Low"), (high, "High")]:
        assert survey[name].render(context).question_text == f"{expected}\n{label}"


@pytest.mark.parametrize("problem", ["unknown", "attribute", "future"])
def test_form_recap_does_not_erase_unresolved_fields(problem):
    data, block, follow = form_recap()
    if problem == "unknown":
        follow["QuestionText"] = follow["QuestionText"].replace("/7}", "/5}")
    elif problem == "attribute":
        follow["QuestionText"] = f'<span title="{follow["QuestionText"]}">Range</span>'
    else:
        block["BlockElements"].reverse()
    report = import_qsf(data)
    assert not any(r.get("blank_entry_pipes") for r in report.questions)
    assert any(d.feature == "PipedText" and d.source_id == "QID2" for d in report.diagnostics)


def test_same_page_entry_message_is_blank_and_reported(tmp_path):
    import json
    from tests.test_cli_qsf import invoke

    data, block, follow = message_on_entry_page()
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    entry, message = survey.question_names
    assert survey.get_question_group(entry) == survey.get_question_group(message)
    assert survey[message].render({entry: {"answer": "draft"}}).question_text == "Now []."
    assert any(d.feature == "UnsubmittedEntry" for d in report.diagnostics)
    path = tmp_path / "survey.qsf"
    path.write_text(json.dumps(data))
    result, payload = invoke(path, tmp_path / "blank.ep")
    assert result.exit_code == 0, result.output
    row, = payload["data"]["blank_entry_pipes"]
    assert row["sources"] == ["QID1", "QID1"] and row["qid"] == "QID2"
    block["BlockElements"].insert(1, {"Type": "Page Break"})
    report = import_qsf(data)
    assert not any(d.feature == "UnsubmittedEntry" for d in report.diagnostics)
    assert "[sent]" in report.survey[message].render({entry: {"answer": "sent"}}).question_text


@pytest.mark.parametrize("variant", ["attribute", "mixed", "empty", "future", "repeat", "script"])
def test_same_page_message_keeps_unproven_references_for_review(variant):
    data, block, follow = message_on_entry_page()
    if variant == "attribute":
        follow["QuestionText"] = f"<span title='{PIPE}'>Intro</span>"
    elif variant == "mixed":
        follow["QuestionText"] += " ${q://QID3/ChoiceTextEntryValue}"
    elif variant == "empty":
        follow["QuestionText"] = PIPE
    elif variant == "future":
        block["BlockElements"].reverse()
    elif variant == "repeat":
        block["BlockElements"].append(block["BlockElements"][0].copy())
    else:
        follow["QuestionJS"] = "alterMessage()"
    report = import_qsf(data)
    assert not any(d.feature == "UnsubmittedEntry" for d in report.diagnostics)
    assert any(d.feature == "PipedText" for d in report.diagnostics)


def matrix_feedback():
    data, block, follow = source()
    grid = data["SurveyElements"][1]["Payload"]
    grid.update(QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
                Choices={"8": {"Display": "Oak"}, "2": {"Display": "Pine"}},
                Answers={"7": {"Display": "Keep"}, "3": {"Display": "Drop"}},
                ChoiceOrder=[8, 2], AnswerOrder=[7, 3],
                Validation={"Settings": {"ForceResponse": "ON"}})
    follow.update(QuestionType="MC", Selector="SAVR", Choices=[], ChoiceOrder=[],
                  QuestionText="Keep<div>&nbsp;</div><div>${q://QID1/ChoiceGroup/SelectedChoicesForAnswer/7}</div>",
                  Validation={"Settings": {"ForceResponse": "OFF"}})
    return data, block, follow


def test_choice_free_matrix_recap_tracks_edits_and_empty_selection():
    data, _, _ = matrix_feedback()
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    name, recap = survey.question_names
    assert survey[recap].question_type == "survey_message"
    for oak, pine in (("Keep", "Drop"), ("Drop", "Keep"), ("Keep", "Keep"), ("Drop", "Drop")):
        answer = {"Oak": oak, "Pine": pine}
        text = survey[recap].render({name: {"answer": answer}}).question_text
        assert ("Oak" in text) == (oak == "Keep")
        assert ("Pine" in text) == (pine == "Keep")
        assert "matrix_rows_for" not in text


@pytest.mark.parametrize("problem", ["unsubmitted", "missing_column", "attribute", "required"])
def test_unresolved_matrix_recap_stays_under_review(problem):
    data, block, follow = matrix_feedback()
    if problem == "unsubmitted":
        block["BlockElements"].pop(1)
    elif problem == "missing_column":
        follow["QuestionText"] = follow["QuestionText"].replace("Answer/7", "Answer/5")
    elif problem == "attribute":
        follow["QuestionText"] = '<span title="${q://QID1/ChoiceGroup/SelectedChoicesForAnswer/7}">Keep</span>'
    else:
        follow["Validation"]["Settings"]["ForceResponse"] = "ON"
    report = import_qsf(data)
    assert any(d.feature == "MC" and "omitted" in d.message for d in report.diagnostics)
