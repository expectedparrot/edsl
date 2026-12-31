import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


def source(policy):
    qsf = instrument()
    follow, choice, blocks, _ = [e["Payload"] for e in qsf["SurveyElements"]]
    block = blocks[0]
    del block["BlockElements"][0]["SkipLogic"]
    block["Options"] = {
        "Looping": "Static",
        "LoopingOptions": {
            "Static": {"10": {"1": "Tea"}, "2": {"1": "Coffee"}},
            "Randomization": policy,
        },
    }
    choice["QuestionText"] = "Do you like ${lm://Field/1}?"
    follow["QuestionText"] = "Why ${lm://Field/1}?"
    return qsf


@pytest.mark.parametrize("policy", ["None", "All"])
def test_loop_row_ids_and_pages_survive_reload(policy):
    report = import_qsf(source(policy))
    survey = Survey.from_dict(report.survey.to_dict())
    by_row = {}
    for row in report.questions:
        (name,) = row["edsl_names"]
        key = row["loop_row"]
        assert (
            row["export_tag"]
            == key + "_" + {"QID1": "consent", "QID2": "feedback"}[row["qid"]]
        )
        assert {"10": "Tea", "2": "Coffee"}[key] in survey[name].question_text
        by_row.setdefault(key, []).append(name)
    a, b = by_row["2"], by_row["10"]
    assert len(set(a + b)) == 4
    orders = {
        tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(20)
    }
    assert orders == (
        {tuple(a + b), tuple(b + a)} if policy == "All" else {tuple(a + b)}
    )


@pytest.mark.parametrize("unsupported", ["missing_cell", "subset", "dependent"])
def test_unresolved_loop_keeps_finding(unsupported):
    data = source("All")
    elements = data["SurveyElements"]
    spec = elements[2]["Payload"][0]["Options"]["LoopingOptions"]
    if unsupported == "missing_cell":
        del spec["Static"]["2"]["1"]
    elif unsupported == "subset":
        spec.update(Randomization="Subset", TotalRandSubset="3")
    else:
        elements[0]["Payload"][
            "QuestionText"
        ] = "${q://QID1/ChoiceGroup/SelectedChoices}"
    report = import_qsf(data)
    assert any(d.feature == "Looping" for d in report.diagnostics)
    assert all("loop_row" not in row for row in report.questions)


def test_subset_loop_selects_whole_rows_without_replacement():
    data = source("Subset")
    spec = data["SurveyElements"][2]["Payload"][0]["Options"]["LoopingOptions"]
    spec["TotalRandSubset"] = "1"
    report = import_qsf(data)
    selected = set()
    for seed in range(12):
        plan = report.survey.draw_question_plan(sampling_seed=seed, order_seed=0)
        assert len(plan["order"]) == len(plan["unselected"]) == 2
        row_ids = {
            q["loop_row"]
            for q in report.questions
            if q["edsl_names"][0] in plan["order"]
        }
        assert len(row_ids) == 1
        selected.update(row_ids)
    assert selected == {"2", "10"}


def current_row_condition():
    locator = "q://QID1/SelectableChoice/7"
    return {
        "Type": "BooleanExpression",
        "inPage": False,
        "0": {
            "Type": "If",
            "0": {
                "Type": "Expression",
                "LogicType": "Question",
                "QuestionID": "QID1",
                "QuestionIDFromLocator": "QID1",
                "QuestionIsInLoop": "yes",
                "LoopAndMergeLoops": "current",
                "LoopTarget": "none",
                "ChoiceLocator": locator,
                "LeftOperand": locator,
                "Operator": "Selected",
            },
        },
    }


def test_current_loop_choice_rule_uses_only_its_own_row():
    data = source("All")
    data["SurveyElements"][0]["Payload"]["DisplayLogic"] = current_row_condition()
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    assert len(report.questions) == 4
    for row in ("2", "10"):
        target = f"loop_{row}_feedback"
        (rule,) = [
            r
            for r in survey.rule_collection
            if r.before_rule and r.current_q == survey.question_name_to_index[target]
        ]
        other = "10" if row == "2" else "2"
        assert rule.evaluate(
            {f"loop_{row}_consent.answer": "Non", f"loop_{other}_consent.answer": "Oui"}
        )
        assert not rule.evaluate(
            {f"loop_{row}_consent.answer": "Oui", f"loop_{other}_consent.answer": "Non"}
        )
    assert (
        data["SurveyElements"][0]["Payload"]["DisplayLogic"] == current_row_condition()
    )


def test_other_iteration_remains_unresolved():
    data = source("None")
    condition = current_row_condition()
    condition["0"]["0"]["LoopAndMergeLoops"] = "previous"
    data["SurveyElements"][0]["Payload"]["DisplayLogic"] = condition
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)


def test_loop_cell_reads_form_choice_id_across_a_page_submission():
    import copy

    data = source("All")
    elements = data["SurveyElements"]
    form = {
        "QuestionID": "QID3",
        "QuestionType": "TE",
        "Selector": "FORM",
        "DataExportTag": "people",
        "QuestionText": "Names",
        "ChoiceOrder": ["7", "4"],
        "Choices": {"4": {"Display": "Last"}, "7": {"Display": "First"}},
    }
    elements.append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=form))
    block = elements[2]["Payload"][0]
    intake = dict(
        ID="BL_intake",
        Description="Roster",
        BlockElements=[dict(Type="Question", QuestionID="QID3")],
    )
    elements[2]["Payload"].insert(0, intake)
    elements[3]["Payload"]["Flow"].insert(
        0, dict(Type="Block", ID="BL_intake", FlowID="FL_intake")
    )
    for key, choice in [("10", "7"), ("2", "4")]:
        block["Options"]["LoopingOptions"]["Static"][key]["1"] = (
            "${q://QID3/ChoiceTextEntryValue/" + choice + "}"
        )
    original = copy.deepcopy(data)
    report = import_qsf(data)
    for row, choice in [("10", "7"), ("2", "4")]:
        prompt = report.survey[f"loop_{row}_feedback"].question_text
        assert f"people_{choice}.answer" in prompt
        assert (
            report.survey[f"loop_{row}_feedback"]
            .render({f"people_{choice}": {"answer": "Ada"}})
            .question_text
            == "Why Ada?"
        )
    assert data == original


def prior_choice_loop():
    from copy import deepcopy

    data = source("All")
    elements = data["SurveyElements"]
    choice = deepcopy(elements[1]["Payload"])
    choice.update(QuestionID="QID3", QuestionText="Campus?", DataExportTag="campus")
    elements.append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=choice))
    block = elements[2]["Payload"][0]
    elements[2]["Payload"].insert(
        0,
        {
            "ID": "BL_first",
            "Description": "Intake",
            "BlockElements": [{"Type": "Question", "QuestionID": "QID3"}],
        },
    )
    elements[3]["Payload"]["Flow"].insert(
        0, dict(Type="Block", ID="BL_first", FlowID="FL_first")
    )
    cell = block["Options"]["LoopingOptions"]["Static"]["2"]
    cell["1"] = "A & B at ${q://QID3/ChoiceGroup/SelectedChoices}"
    return data, cell


def test_loop_cell_preserves_text_around_a_prior_answer_after_reload():
    data, cell = prior_choice_loop()
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    question = survey["loop_2_feedback"]
    for answer in ("Oui", "Non"):
        rendered = question.render({"campus": {"answer": answer}})
        assert rendered.question_text == f"Why A & B at {answer}?"
    assert survey["loop_10_feedback"].question_text == "Why Tea?"
    assert cell["1"].endswith("${q://QID3/ChoiceGroup/SelectedChoices}")


@pytest.mark.parametrize(
    "bad",
    [
        "${q://QID1/ChoiceGroup/SelectedChoices}",
        "${q://QID3/ChoiceGroup/UnselectedChoices}",
        "${e://Field/campus}",
        "<img src='x'>",
        "{{ other.answer }}",
        "&#36;{q://QID3/ChoiceGroup/SelectedChoices}",
    ],
)
def test_unresolved_expression_alongside_valid_pipe_keeps_loop_under_review(bad):
    data, cell = prior_choice_loop()
    cell["1"] += bad
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)


def test_loop_choice_labels_bind_distinct_answers_after_reload():
    data, _ = prior_choice_loop()
    choices = data["SurveyElements"][1]["Payload"]["Choices"]
    choices["7"]["Display"] = "First: ${lm://Field/1}"
    choices["3"]["Display"] = "Second: ${lm://Field/1}"
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    assert not any(d.feature in ("Looping", "PipedText") for d in report.diagnostics)
    for answer in ("Oui", "Non", "{{ literal }}", ""):
        q = survey["loop_2_consent"].render({"campus": {"answer": answer}})
        assert q.question_options == [
            f"{prefix}: A & B at {answer}" for prefix in ("First", "Second")
        ]
    assert survey["loop_10_consent"].question_options == ["First: Tea", "Second: Tea"]


@pytest.mark.parametrize(
    "case", ["collision", "empty", "routing", "attribute", "unresolved"]
)
def test_unsafe_loop_choice_labels_stay_under_review(case):
    data, cell = prior_choice_loop()
    elements = data["SurveyElements"]
    choices = elements[1]["Payload"]["Choices"]
    choices["7"]["Display"] = "First: ${lm://Field/1}"
    if case == "collision":
        choices["3"]["Display"] = "First: ${lm://Field/1}"
    elif case == "empty":
        choices["7"]["Display"] = "${lm://Field/1}"
        cell["1"] = "${q://QID3/ChoiceGroup/SelectedChoices}"
    elif case == "routing":
        elements[0]["Payload"]["DisplayLogic"] = current_row_condition()
    elif case == "attribute":
        choices["7"]["Display"] = '<a href="${lm://Field/1}">First</a>'
    else:
        choices["7"]["Display"] += "${q://QID999/ChoiceTextEntryValue}"
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("available", [{"EN": []}, {"EN": [], "FR": []}, {}, None])
def test_only_inactive_loop_translations_may_reference_a_missing_cell(available):
    data, _ = prior_choice_loop()
    data["SurveyEntry"]["SurveyLanguage"] = "EN"
    elements = data["SurveyElements"]
    elements[0]["Payload"]["Language"] = {"FR": {"QuestionText": "${lm://Field/9}"}}
    elements.append({"Element": "SO", "Payload": {"AvailableLanguages": available}})
    report = import_qsf(data)
    assert any(d.feature == "Looping" for d in report.diagnostics) == (
        available != {"EN": []}
    )
    assert "FR" in elements[0]["Payload"]["Language"]


def numbered_loop(policy):
    data = source(policy)
    elements = data["SurveyElements"]
    spec = elements[2]["Payload"][0]["Options"]["LoopingOptions"]
    spec["Static"]["21"] = {"1": "Juice"}
    if policy == "Subset":
        spec["TotalRandSubset"] = "2"
    for element in elements[:2]:
        element["Payload"][
            "QuestionText"
        ] = "Visit #${lm://CurrentLoopNumber}/${lm://TotalLoops} ${lm://Field/1}"
    return data


@pytest.mark.parametrize("policy", ["None", "All", "Subset"])
def test_loop_ordinal_follows_realized_blocks_and_keeps_response_identity(policy):
    from edsl.surveys.question_plan import block_positions

    report = import_qsf(numbered_loop(policy))
    survey = Survey.from_dict(report.survey.to_dict())
    sizes = 2 if policy == "Subset" else 3
    seen = set()
    for seed in range(10):
        draw = survey.draw_question_plan(sampling_seed=seed, order_seed=seed)
        positions = block_positions(draw["block_order"])
        seen.add(tuple(draw["order"]))
        for i, name in enumerate(draw["order"]):
            question = survey[name].render({"run": {"block_positions": positions}})
            source_id = name.split("_")[1]
            field = {"2": "Coffee", "10": "Tea", "21": "Juice"}[source_id]
            assert question.question_text == f"Visit #{1+i//2}/{sizes} {field}"
    assert (len(seen) > 1) == (policy != "None")


def test_runner_renders_saved_loop_draw_in_single_and_batch_prompts():
    from edsl import Model
    from edsl.runner import Runner
    from edsl.runner.render import RenderService

    survey = import_qsf(numbered_loop("Subset")).survey
    runner = Runner()
    handle = runner.submit(survey.by(Model("test", canned_response="Oui")), cache=False)
    job = runner.service._jobs.get_definition(handle.job_id)
    (interview_id,) = job.interview_ids
    interview = runner.service._interviews.get_definition(handle.job_id, interview_id)
    renderer = RenderService(runner._storage)
    for task_id in interview.task_ids:
        task = runner.service._tasks.get_definition(
            handle.job_id, interview_id, task_id
        )
        i = interview.question_order.index(task.question_name)
        prompt = renderer.render_task(handle.job_id, interview_id, task_id)
        assert f"Visit #{1+i//2}/2" in prompt.user_prompt
    results = handle.results(stop_on_exception=True)
    for i, name in enumerate(interview.question_order):
        assert f"Visit #{1+i//2}/2" in str(results[0]["prompt"][name + "_user_prompt"])


def test_duplicate_tags_are_distinct_by_question_id_and_row():
    data = numbered_loop("All")
    data["SurveyElements"][0]["Payload"]["DataExportTag"] = "consent"
    report = import_qsf(data)
    assert len({(r["loop_row"], r["qid"]) for r in report.questions}) == 6
    assert len(set(report.survey.question_names)) == 6


@pytest.mark.parametrize(
    "bad",
    [
        "<script>text</script>",
        "<div onclick='x'>",
        "{{ a }}",
        "${lm://CurrentLoopNumber}",
    ],
)
def test_row_data_cannot_introduce_expressions_or_active_markup(bad):
    data = numbered_loop("All")
    data["SurveyElements"][2]["Payload"][0]["Options"]["LoopingOptions"]["Static"]["2"][
        "1"
    ] = bad
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)


def answer_loop(driver, matrix=False):
    data = source("None")
    elements = data["SurveyElements"]
    choices = {"2": {"Display": "Coffee"}, "10": {"Display": "Tea"}}
    question = {
        "QuestionID": "QID3",
        "DataExportTag": "drinks",
        "QuestionText": "Drinks?",
        "QuestionType": "MC",
        "Selector": "MAVR",
        "Choices": choices,
        "ChoiceOrder": [2, 10],
    }
    if matrix:
        question.update(
            QuestionType="Matrix",
            Selector="Likert",
            SubSelector="MultipleAnswer",
            Answers={"4": {"Display": "Today"}, "7": {"Display": "Yesterday"}},
            AnswerOrder=[7, 4],
        )
    elements.append({"Element": "SQ", "PrimaryAttribute": "QID3", "Payload": question})
    blocks = elements[2]["Payload"]
    options = blocks[0]["Options"]
    options["Looping"] = "Question"
    locator = f"q://QID3/ChoiceGroup/{driver}"
    options["LoopingOptions"].update(
        Static={"2": {"2": "A"}, "10": {"2": "B"}},
        QID="QID3",
        Locator=locator,
        ChoiceGroupLocator=locator,
    )
    blocks.insert(
        0,
        {
            "ID": "BL_pre",
            "Description": "Before",
            "BlockElements": [{"Type": "Question", "QuestionID": "QID3"}],
        },
    )
    elements[3]["Payload"]["Flow"].insert(
        0, {"Type": "Block", "ID": "BL_pre", "FlowID": "FL_pre"}
    )
    return data


@pytest.mark.parametrize(
    "locator,answer,shown",
    [
        ("SelectedChoices", ["Tea"], ["10"]),
        ("UnselectedChoices", ["Tea"], ["2"]),
        ("SelectedChoices", [], []),
        (
            "SelectedChoicesForAnswer/4",
            {"Coffee": ["Yesterday", "Today"], "Tea": ["Yesterday"]},
            ["2"],
        ),
        ("SelectedChoicesForAnswer/4", {"Tea": ["Today"]}, ["10"]),
    ],
)
def test_answer_driven_rows_guard_every_page(locator, answer, shown):
    data = answer_loop(locator, matrix="/" in locator)
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    (plan,) = [p for p in report.assignments if p["kind"] == "loop_rows"]
    session = survey.start_session()
    session.answer("drinks", answer)
    session.forward()
    for row in shown:
        for name in plan["rows"][row]["questions"]:
            assert session.current_name == name
            assert {"2": "Coffee", "10": "Tea"}[row] in survey[name].question_text
            session.answer(name, "Oui")
            session.forward()
    assert session.current_name is None


def subset_loop(locator="UnselectedChoices", size=2):
    data = answer_loop(locator, matrix="/" in locator)
    elements = data["SurveyElements"]
    driver = elements[-1]["Payload"]
    spec = elements[2]["Payload"][1]["Options"]["LoopingOptions"]
    for key, label in [(13, "Juice"), (47, "Water")]:
        driver["Choices"][str(key)] = {"Display": label}
        driver["ChoiceOrder"].append(key)
        spec["Static"][str(key)] = {"2": label}
    spec.update(Randomization="Subset", TotalRandSubset=str(size))
    elements[0]["Payload"][
        "QuestionText"
    ] = "Visit ${lm://CurrentLoopNumber} of ${lm://TotalLoops}: ${lm://Field/1}"
    return data


@pytest.mark.parametrize(
    "locator", ["SelectedChoices", "UnselectedChoices", "SelectedChoicesForAnswer/4"]
)
def test_dynamic_subset_filters_the_saved_permutation_before_limiting_rows(locator):
    from edsl.surveys.question_plan import block_positions

    report = import_qsf(subset_loop(locator))
    survey = Survey.from_dict(report.survey.to_dict())
    plan = next(p for p in report.assignments if p["kind"] == "loop_rows")
    selected = plan["selection_question"]
    labels = {"2": "Coffee", "10": "Tea", "13": "Juice", "47": "Water"}
    for seed in range(6):
        draw = survey.draw_question_plan(order_seed=seed)
        positions = block_positions(draw["block_order"])
        order = sorted(
            labels, key=lambda k: positions[plan["order"]][plan["rows"][k]["block"]]
        )
        for n in (0, 1, 2, 3, 4):
            # Put the only matches at the end to catch premature truncation.
            eligible = order[len(order) - n :]
            answer = [
                label
                for k, label in labels.items()
                if (k in eligible) != (locator == "UnselectedChoices")
            ]
            if "/" in locator:
                answer = {label: ["Today"] for label in answer}
            ctx = {"run": {"block_positions": positions}, "drinks": {"answer": answer}}
            actual = survey[selected].answer_question_directly(ctx)["answer"]
            assert actual == eligible[:2]
            ctx[selected] = {"answer": actual}
            for key, row in plan["rows"].items():
                for name in row["questions"]:
                    (rule,) = [
                        r
                        for r in survey.rule_collection
                        if r.before_rule
                        and r.current_q == survey.question_name_to_index[name]
                    ]
                    assert rule.evaluate({selected + ".answer": actual}) == (
                        key not in actual
                    )
                if key in actual:
                    q = survey[row["questions"][-1]].render(ctx)
                    assert (
                        q.question_text
                        == f"Visit {actual.index(key)+1} of {len(actual)}: {labels[key]}"
                    )


def test_subset_runner_compute_uses_the_interview_order():
    from edsl import Model

    data = subset_loop("SelectedChoices")
    data["SurveyElements"][-1]["Payload"]["Selector"] = "SAVR"
    block = data["SurveyElements"][2]["Payload"][1]
    block["BlockElements"] = block["BlockElements"][-1:]
    survey = import_qsf(data).survey
    result = survey.by(Model("test", canned_response="Coffee")).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False
    )
    answers = result[0]["answer"]
    assert answers["qsf_loop_selection"] == ["2"]
    assert answers["loop_2_feedback"] == "Coffee"
    assert answers["loop_10_feedback"] is None


def test_empty_editor_slots_use_live_choice_ids_only():
    data = subset_loop()
    spec = data["SurveyElements"][2]["Payload"][1]["Options"]["LoopingOptions"]
    spec["Static"] = {f"x{i}": {"2": ""} for i in range(1, 6)}
    report = import_qsf(data)
    plan = next(p for p in report.assignments if p["kind"] == "loop_rows")
    assert list(plan["rows"]) == ["2", "10", "13", "47"]
    spec["Static"]["x1"]["2"] = "cannot infer a row mapping"
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("whole_cell", [False, True])
def test_row_library_images_need_local_original_and_keep_row_binding(whole_cell):
    from edsl import FileStore
    import base64

    data = source("All")
    elements = data["SurveyElements"]
    text = "${lm://Field/2}"
    tag = '<img src="${lm://Field/2}" style="width: 180px; height: 180px;" />'
    elements[1]["Payload"]["QuestionText"] = "Compare " + (text if whole_cell else tag)
    images = {}
    for key, cells in elements[2]["Payload"][0]["Options"]["LoopingOptions"][
        "Static"
    ].items():
        url = f"https://library.qualtrics.com/ControlPanel/Graphic.php?IM=IM_{key}"
        cells["2"] = tag.replace(text, url) if whole_cell else url
        images["IM_" + key] = FileStore(
            base64_string=base64.b64encode(("image " + key).encode()).decode("ascii"),
            suffix="png",
            mime_type="image/png",
            binary=True,
            extracted_text="",
        )
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)
    result = import_qsf(data, graphics=images)
    survey = Survey.from_dict(result.survey.to_dict())
    for row in ("2", "10"):
        field = f"qsf_graphic_IM_{row}"
        assert (
            "{{ scenario." + field + " }}"
            in survey[f"loop_{row}_consent"].question_text
        )
        assert (
            result.scenario_list[0][field].base64_string
            == images["IM_" + row].base64_string
        )


def test_checkbox_shuffle_and_external_loop_images_need_explicit_url_bindings():
    import base64
    from edsl import FileStore

    data = subset_loop()
    elements = data["SurveyElements"]
    elements[-1]["Payload"]["Randomization"] = {
        "Type": "All",
        "EvenPresentation": False,
        "TotalRandSubset": "",
    }
    elements[1]["Payload"][
        "QuestionText"
    ] = '<img height="50%" src="${lm://Field/2}" width="50%"> ${lm://Field/1}'
    graphics = {}
    spec = elements[2]["Payload"][1]["Options"]["LoopingOptions"]
    for key, row in spec["Static"].items():
        row["2"] = f"https://images.example.org/{key}.png"
        graphics[row["2"]] = FileStore(
            base64_string=base64.b64encode(key.encode()).decode("ascii"),
            suffix="png",
            mime_type="image/png",
            binary=True,
            extracted_text="",
        )
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)
    result = import_qsf(data, graphics=graphics)
    assert "drinks" in result.survey.questions_to_randomize
    for key, row in spec["Static"].items():
        prompt = result.survey[f"loop_{key}_consent"].question_text
        field = prompt.split("scenario.")[1].split(" ")[0]
        assert (
            result.scenario_list[0][field].base64_string
            == graphics[row["2"]].base64_string
        )
        assert "https:" not in prompt


def two_visits(policy="All"):
    data = source(policy)
    elements = data["SurveyElements"]
    spec = elements[2]["Payload"][0]["Options"]["LoopingOptions"]
    spec["Static"] = {"M2": {"1": "Tea"}, "M10": {"1": "Coffee"}}
    flow = elements[3]["Payload"]["Flow"]
    flow.append({**flow[0], "FlowID": "FL_9"})
    return data


@pytest.mark.parametrize("policy", ["All", "None", "Subset"])
def test_repeated_loop_draws_and_current_row_references_are_visit_local(policy):
    data = two_visits(policy)
    elements = data["SurveyElements"]
    if policy == "Subset":
        elements[2]["Payload"][0]["Options"]["LoopingOptions"]["TotalRandSubset"] = "1"
    elements[0]["Payload"]["DisplayLogic"] = current_row_condition()
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    plans = [p for p in report.assignments if p["kind"] == "loop_rows"]
    assert [p["flow_id"] for p in plans] == ["FL_2", "FL_9"]
    assert len(survey.question_names) == len(set(survey.question_names)) == 8
    assert len(report.questions) == 8
    for record in report.questions:
        flow, key = record["flow_id"], record["loop_row"]
        suffix = "consent" if record["qid"] == "QID1" else "feedback"
        assert record["export_tag"] == f"{key}_{suffix}"
        assert record["edsl_names"] == [f"loop_{flow}_{key}_{suffix}"]
    for plan in plans:
        assert list(plan["rows"]) == ["M2", "M10"]
        for row in plan["rows"].values():
            first, second = row["questions"]
            (rule,) = [
                r
                for r in survey.rule_collection
                if r.before_rule
                and r.current_q == survey.question_name_to_index[second]
            ]
            answers = {
                n + ".answer": "Oui"
                for n in survey.question_names
                if n.endswith("_consent")
            }
            assert not rule.evaluate(answers)
            answers[first + ".answer"] = "Non"
            assert rule.evaluate(answers)
    if policy == "None":
        assert survey.question_names == [
            n for p in plans for row in p["rows"].values() for n in row["questions"]
        ]
    else:
        assert plans[0]["order"] != plans[1]["order"]
        seen = set()
        for seed in range(20):
            draw = survey.draw_question_plan(sampling_seed=seed, order_seed=seed)
            assert len(draw["order"]) == (4 if policy == "Subset" else 8)
            seen.add(tuple(tuple(draw["block_order"][p["order"]]) for p in plans))
        assert len(seen) == 4


@pytest.mark.parametrize("flow_id", [None, "FL_2", ""])
def test_loop_visits_without_unique_flow_ids_stay_under_review(flow_id):
    data = two_visits()
    data["SurveyElements"][3]["Payload"]["Flow"][-1]["FlowID"] = flow_id
    report = import_qsf(data)
    assert any(d.feature == "Looping" for d in report.diagnostics)
    assert not any(p["kind"] == "loop_rows" for p in report.assignments)


def test_repeated_timer_retains_source_and_qualifies_placement():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from tests.surveys.test_qsf_page_timers import source as timed_source

    data = two_visits()
    elements = data["SurveyElements"]
    timed, block, _ = timed_source()
    elements.append(timed["SurveyElements"][-1])
    elements[2]["Payload"][0]["BlockElements"].append(block["BlockElements"][-1])
    report = import_qsf(data)
    timers = [r["timer"] for r in report.page_timers]
    assert len({t["key"] for t in timers}) == len(timers) == 4
    assert {(t["source"]["placement"], t["source"]["export_tag"]) for t in timers} == {
        (visit, row + "_ReadTime")
        for visit in ("FL_2", "FL_9")
        for row in ("M2", "M10")
    }
    validate_humanize_schema(
        Survey.from_dict(report.survey.to_dict()), report.humanize_schema
    )


def specific_followup(op="Selected", *, branch=False, policy="All", row="2"):
    data = source(policy)
    elements = data["SurveyElements"]
    (block,) = elements[2]["Payload"]
    spec = block["Options"]["LoopingOptions"]
    if policy == "Subset":
        spec["TotalRandSubset"] = "1"
    if row != "2":
        spec["Static"][row] = spec["Static"].pop("2")
    logic = current_row_condition()
    test = logic["0"]["0"]
    test.update(LoopAndMergeLoops=f"{block['ID']},{row}", Operator=op)
    operand = "SelectableChoice/7"
    if op in ("Displayed", "NotDisplayed"):
        payload = elements[1]["Payload"]
        payload.update(QuestionType="DB", Selector="TB")
        del payload["Choices"], payload["ChoiceOrder"]
        test["ChoiceLocator"] = "q://QID1/DisplayableQuestion/1"
        operand = "QuestionDisplayed"
    elif op == "EqualTo":
        test.update(
            QuestionID="QID2",
            QuestionIDFromLocator="QID2",
            ChoiceLocator="q://QID2/ChoiceTextEntryValue",
            RightOperand="correct",
        )
        operand = "ChoiceTextEntryValue"
    test["LeftOperand"] = f"q://{row}_{test['QuestionID']}/{operand}"
    item = dict(
        QuestionID="QID3",
        QuestionType="TE",
        Selector="SL",
        QuestionText="Tell us more.",
        DataExportTag="detail",
    )
    elements.append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=item))
    elements[2]["Payload"].append(
        dict(
            ID="BL_after",
            Description="After",
            BlockElements=[dict(Type="Question", QuestionID="QID3")],
        )
    )
    after = dict(Type="Block", ID="BL_after", FlowID="FL_after")
    if branch:
        after = dict(Type="Branch", BranchLogic=logic, FlowID="FL_if", Flow=[after])
    else:
        item["DisplayLogic"] = logic
    elements[3]["Payload"]["Flow"].append(after)
    return data, test


@pytest.mark.parametrize("branch", [True, False])
@pytest.mark.parametrize("op", ["Selected", "Displayed", "NotDisplayed", "EqualTo"])
@pytest.mark.parametrize("policy", ["None", "All", "Subset"])
def test_specific_row_followup_reads_only_the_authored_row(branch, op, policy):
    data, test = specific_followup(op, branch=branch, policy=policy, row="agent3")
    report = import_qsf(data)
    assert not [
        d
        for d in report.diagnostics
        if d.feature in ("Looping", "DisplayLogic", "BranchLogic", "Randomization")
    ]
    survey = Survey.from_dict(report.survey.to_dict())
    assert len(survey) == (6 if policy == "Subset" else 5)
    (rule,) = [
        r
        for r in survey.rule_collection
        if r.before_rule and r.current_q == survey.question_name_to_index["detail"]
    ]
    suffix = "feedback" if op == "EqualTo" else "consent"
    target = f"loop_agent3_{suffix}"
    positive = {"EqualTo": "correct", "Selected": "Oui"}.get(op, "continued")
    other = {f"loop_10_{suffix}.answer": positive}
    assert rule.evaluate(other) == (op != "NotDisplayed")
    assert rule.evaluate({target + ".answer": positive}) == (op == "NotDisplayed")
    assert test["LeftOperand"].startswith("q://agent3_")
    if policy == "Subset":
        from edsl.surveys.question_plan import block_positions

        loop = next(p for p in report.assignments if p["kind"] == "loop_rows")
        seen = set()
        for seed in range(10):
            plan = survey.draw_question_plan(sampling_seed=seed, order_seed=seed)
            positions = block_positions(plan["block_order"])
            selected = survey[loop["selection_question"]].answer_question_directly(
                {"run": {"block_positions": positions}}
            )["answer"]
            assert len(selected) == 1
            seen.update(selected)
            assert (
                loop["rows"][selected[0]]["block"]
                == plan["block_order"][loop["order"]][0]
            )
        assert seen == {"agent3", "10"}


@pytest.mark.parametrize("branch", [True, False])
@pytest.mark.parametrize(
    "case",
    [
        "wrong_row",
        "wrong_block",
        "wrong_operand",
        "repeat",
        "future",
        "aggregate",
        "unordered",
    ],
)
def test_specific_row_requires_an_unambiguous_completed_placement(branch, case):
    data, test = specific_followup(branch=branch)
    flow = data["SurveyElements"][3]["Payload"]["Flow"]
    if case == "wrong_row":
        test.update(
            LoopAndMergeLoops="BL_1,99", LeftOperand="q://99_QID1/SelectableChoice/7"
        )
    elif case == "wrong_block":
        test.update(LoopAndMergeLoops="BL_other,2")
    elif case == "wrong_operand":
        test.update(LeftOperand="q://10_QID1/SelectableChoice/7")
    elif case == "repeat":
        flow.insert(1, dict(flow[0], FlowID="FL_repeat"))
    elif case == "future":
        flow.reverse()
    elif case == "unordered":
        flow[:] = [
            dict(Type="BlockRandomizer", FlowID="FL_mix", SubSet=2, Flow=list(flow))
        ]
    else:
        test.update(
            LoopAndMergeLoops="BL_1,any", LoopTarget="evaluateAnyInArrayFunction"
        )
    report = import_qsf(data)
    assert any(
        d.feature in ("DisplayLogic", "BranchLogic", "FlowRandomizer", "Randomizer")
        for d in report.diagnostics
    ), report.diagnostics


def test_specific_numeric_row_compares_zero_and_missing_separately():
    data, test = specific_followup("EqualTo")
    test.update(Operator="LessThanOrEqual", RightOperand="10")
    data["SurveyElements"][0]["Payload"]["Validation"] = {
        "Settings": {
            "Type": "ContentType",
            "ContentType": "ValidNumber",
            "ValidNumber": {"Min": "0", "Max": "250", "NumDecimals": "2"},
        }
    }
    survey = import_qsf(data).survey
    (rule,) = [
        r
        for r in survey.rule_collection
        if r.before_rule and r.current_q == survey.question_name_to_index["detail"]
    ]
    for value in (0, 10, 10.01):
        assert rule.evaluate({"loop_2_feedback.answer": value}) == (value > 10)
    assert rule.evaluate({"loop_10_feedback.answer": 0})


def any_selection(test, block="BL_1"):
    test.update(
        LoopAndMergeLoops=block + ",any",
        LoopTarget="evaluateAnyInArrayFunction",
        FunctionName="evaluateAnyInArrayFunction",
        LeftOperand=test["ChoiceLocator"],
    )


@pytest.mark.parametrize("branch", [False, True])
@pytest.mark.parametrize("policy", ["None", "All", "Subset"])
def test_any_iteration_uses_submitted_answers_only(policy, branch):
    data, test = specific_followup(branch=branch, policy=policy)
    any_selection(test)
    report = import_qsf(data)
    assert not [
        d
        for d in report.diagnostics
        if d.feature in ("Looping", "DisplayLogic", "BranchLogic")
    ]
    survey = Survey.from_dict(report.survey.to_dict())
    (rule,) = [
        r
        for r in survey.rule_collection
        if r.before_rule and r.current_q == survey.question_name_to_index["detail"]
    ]
    assert rule.evaluate({})
    assert rule.evaluate({"loop_2_consent.answer": "Non"})
    assert not rule.evaluate({"loop_2_consent.answer": "Oui"})
    assert not rule.evaluate(
        {"loop_10_consent.answer": "Oui", "loop_2_consent.answer": "Non"}
    )


def test_any_iteration_in_a_fixed_loop_cannot_read_future_rows():
    data = source("None")
    logic = current_row_condition()
    any_selection(logic["0"]["0"])
    data["SurveyElements"][0]["Payload"]["DisplayLogic"] = logic
    survey = import_qsf(data).survey
    for row in ("2", "10"):
        (rule,) = [
            r
            for r in survey.rule_collection
            if r.before_rule
            and r.current_q == survey.question_name_to_index[f"loop_{row}_feedback"]
        ]
        assert not rule.evaluate(
            {"loop_2_consent.answer": "Oui", "loop_10_consent.answer": "Non"}
        )
        assert rule.evaluate(
            {"loop_2_consent.answer": "Non", "loop_10_consent.answer": "Oui"}
        ) == (row == "2")


@pytest.mark.parametrize(
    "case", ["wrong_block", "wrong_target", "negated", "wrong_locator", "mixed"]
)
def test_unresolved_any_row_predicates_stay_under_review(case):
    data, test = specific_followup(branch=True)
    any_selection(test)
    if case == "wrong_block":
        test["LoopAndMergeLoops"] = "BL_unknown,any"
    elif case == "wrong_target":
        test["FunctionName"] = "evaluateAllInArrayFunction"
    elif case == "negated":
        test["Operator"] = "NotSelected"
    elif case == "wrong_locator":
        test["LeftOperand"] = "q://QID2/SelectableChoice/7"
    else:
        test["LoopAndMergeLoops"] = "BL_1,2"
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


def image_row_fixture():
    import base64
    from edsl import FileStore

    data = source("None")
    elements = data["SurveyElements"]
    rows = elements[2]["Payload"][0]["Options"]["LoopingOptions"]["Static"]
    url = "https://library.qualtrics.com/CP/Graphic.php?IM=IM_logo"
    other = "https://example.org/glass.jpg"
    for row in rows.values():
        row.update({"2": url, "3": other})
    question = elements[1]["Payload"]
    a = '<img src="${lm://Field/2}" style="width: 100px; height: 125px;">'
    b = '<img src="${lm://Field/3}">'
    question["QuestionText"] = (
        f'Compare {a}{b} then <img style="width: 120px;" src="{url}">'
    )
    question["Choices"] = {"7": {"Display": b}, "3": {"Display": a}}
    return data, {
        k: FileStore(
            base64_string=base64.b64encode(k.encode()).decode(),
            suffix="png",
            mime_type="image/png",
            binary=True,
            extracted_text="",
        )
        for k in ("IM_logo", other)
    }


@pytest.mark.parametrize("path", ["ControlPanel", "CP"])
def test_loop_library_id_and_full_url_resolve_to_the_same_file(path):
    import re

    data, images = image_row_fixture()
    elements = data["SurveyElements"]
    rows = elements[2]["Payload"][0]["Options"]["LoopingOptions"]["Static"]
    images["IM_cup"] = images["https://example.org/glass.jpg"]
    for key, row in rows.items():
        row["4"] = "IM_cup" if key == "10" else "IM_logo"
        row["2"] += " "
    elements[1]["Payload"]["QuestionText"] = (
        f'<img src="https://library.qualtrics.com/{path}/Graphic.php?IM='
        '${lm://Field/4}" style="border-width: 0px; border-style: solid;" />'
        ' Compare <img src="${lm://Field/2}">'
    )
    report = import_qsf(data, graphics=images)
    survey = Survey.from_dict(report.survey.to_dict())
    scenario = report.scenario_list[0]
    for key, row in rows.items():
        text = survey[f"loop_{key}_consent"].question_text
        first, second = re.findall(r"{{ scenario\.(\w+) }}", text)
        assert scenario[first].base64_string == images[row["4"]].base64_string
        assert scenario[second].base64_string == images["IM_logo"].base64_string
        assert (first == second) == (key == "2")
        assert row["2"].endswith(" ")


@pytest.mark.parametrize("bad", ["host", "query", "id", "field", "style", "file"])
def test_library_id_cannot_supply_arbitrary_attributes_or_partial_draws(bad):
    data, images = image_row_fixture()
    elements = data["SurveyElements"]
    rows = elements[2]["Payload"][0]["Options"]["LoopingOptions"]["Static"]
    for row in rows.values():
        row["4"] = "IM_logo"
    prompt = '<img src="https://x.qualtrics.com/CP/Graphic.php?IM=${lm://Field/4}">'
    if bad == "host":
        prompt = prompt.replace("qualtrics.com", "example.org")
    elif bad == "query":
        prompt = prompt.replace('}"', '}&extra=1"')
    elif bad == "id":
        rows["10"]["4"] = 'IM_logo" width="1'
    elif bad == "field":
        del rows["10"]["4"]
    elif bad == "style":
        prompt = prompt.replace("<img ", '<img style="display:none" ')
    else:
        rows["10"]["4"] = "IM_absent"
    elements[1]["Payload"]["QuestionText"] = prompt
    report = import_qsf(data, graphics=images)
    assert any(d.feature == "Looping" for d in report.diagnostics)
    assert not any(p.get("kind") == "loop_rows" for p in report.assignments)


def test_multiple_row_images_reuse_their_file_and_preserve_option_order():
    import re

    data, images = image_row_fixture()
    report = import_qsf(data, graphics=images)
    survey = Survey.from_dict(report.survey.to_dict())
    assert len(report.scenario_list[0]) == 2
    for key in ("2", "10"):
        item = survey[f"loop_{key}_consent"]
        a, b, c = re.findall(r"{{ scenario\.(\w+) }}", item.question_text)
        assert a == c and a != b
        assert item.question_options == ["{{ scenario." + k + " }}" for k in (b, a)]
        assert (
            report.scenario_list[0][a].base64_string == images["IM_logo"].base64_string
        )


@pytest.mark.parametrize(
    "case", ["missing", "event", "partial", "collision", "attribute", "nonimage"]
)
def test_invalid_loop_image_rejects_whole_draw(case):
    data, images = image_row_fixture()
    question = data["SurveyElements"][1]["Payload"]
    if case == "missing":
        images.pop("IM_logo")
    elif case == "event":
        question["QuestionText"] += '<img src="${lm://Field/3}" onerror="bad()">'
    elif case == "partial":
        question["Choices"]["3"]["Display"] = "text"
    elif case == "collision":
        question["Choices"]["3"] = question["Choices"]["7"]
    elif case == "attribute":
        question["Choices"]["3"][
            "Display"
        ] = '<img src="${lm://Field/2}" data-extra="x">'
    else:
        images["IM_logo"] = "url"
    result = import_qsf(data, graphics=images)
    assert any(d.feature == "Looping" for d in result.diagnostics)
    assert not any(p["kind"] == "loop_rows" for p in result.assignments)


def test_deleted_reference_cannot_block_a_live_loop():
    data = source("All")
    elements = data["SurveyElements"]
    elements.append(
        dict(
            Element="SQ",
            PrimaryAttribute="QIDold",
            Payload=dict(
                QuestionID="QIDold",
                DataExportTag="old",
                QuestionType="TE",
                Selector="SL",
                QuestionText="You said ${q://QID1/ChoiceGroup/SelectedChoices}",
            ),
        )
    )
    elements[2]["Payload"].append(
        dict(
            ID="BL_old",
            Type="Trash",
            Description="Discarded",
            BlockElements=[dict(Type="Question", QuestionID="QIDold")],
        )
    )
    report = import_qsf(data, include_archived_questions=True)
    assert any(a["kind"] == "loop_rows" for a in report.assignments)
    assert not any(q["qid"] == "QIDold" for q in report.questions)
    assert any(q["qid"] == "QIDold" for q in report.archived_questions.questions)
    elements[2]["Payload"][-1]["Type"] = "Standard"
    elements[3]["Payload"]["Flow"].append(
        dict(Type="Block", ID="BL_old", FlowID="FL_old")
    )
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)


def row_is(row="2", block="BL_1"):
    return {
        "Type": "BooleanExpression",
        "0": {
            "Type": "If",
            "0": {
                "Type": "Expression",
                "LogicType": "LoopAndMerge",
                "LeftOperand": f"{block},{row}",
                "Operator": "EqualTo",
                "RightOperand": "lm://CurrentLoop",
            },
        },
    }


@pytest.mark.parametrize("operator", ["EqualTo", "NotEqualTo"])
def test_current_loop_is_an_id_even_after_shuffling(tmp_path, operator):
    data = source("All")
    logic = row_is()
    logic["0"]["0"]["Operator"] = operator
    data["SurveyElements"][0]["Payload"].update(
        DisplayLogic=logic, QuestionText="Why ${lm://Field/1/}?"
    )
    report = import_qsf(data)
    path = tmp_path / "loop.ep"
    report.survey.git.save(path, sync_coop=False)
    saved = Survey.git.load(path, sync_coop=False)
    assert saved["loop_2_feedback"].question_text == "Why Coffee?"
    assert saved["loop_10_feedback"].question_text == "Why Tea?"
    orders = {tuple(saved.draw_question_plan(order_seed=i)["order"]) for i in range(20)}
    assert len(orders) == 2
    for row in ("2", "10"):
        rule, = [
            r for r in saved.rule_collection if r.before_rule
            and r.current_q == saved.question_name_to_index[f"loop_{row}_feedback"]
        ]
        assert rule.evaluate({}) == ((row == "2") != (operator == "EqualTo"))


@pytest.mark.parametrize("change", [
    {"LeftOperand": "BL_1,3"}, {"LeftOperand": "BL_other,2"},
    {"RightOperand": "lm://CurrentLoopNumber"}, {"Operator": "LessThan"},
    {"_HiddenExpression": True},
])
def test_ambiguous_loop_selector_does_not_expand(change):
    data = source("All")
    logic = row_is()
    logic["0"]["0"].update(change)
    data["SurveyElements"][0]["Payload"]["DisplayLogic"] = logic
    result = import_qsf(data)
    assert any(d.feature == "Looping" for d in result.diagnostics)
    assert not any(p["kind"] == "loop_rows" for p in result.assignments)


def with_live_choice(key="InPageDisplayLogic"):
    data = source("All")
    follow, _, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    del blocks[0]["BlockElements"][1]
    follow[key] = {**current_row_condition(), "inPage": True}
    return data


@pytest.mark.parametrize("key", ["InPageDisplayLogic", "DisplayLogic"])
def test_live_choice_in_shuffled_loop_binds_only_its_own_row(key):
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data = with_live_choice(key)
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, report.humanize_schema)
    conditions = report.humanize_schema["survey"]["in_page_conditions"]
    for row in ("2", "10"):
        target = f"loop_{row}_feedback"
        name = f"loop_{row}_consent"
        assert conditions[target] == {"source": name, "option": "Oui"}
        rule, = [
            r for r in survey.rule_collection if r.before_rule
            and r.current_q == survey.question_name_to_index[target]
        ]
        assert rule.evaluate({"loop_2_consent.answer": "Oui", "loop_10_consent.answer": "Non"}) == (row == "10")
        assert rule.evaluate({"loop_2_consent.answer": "Non", "loop_10_consent.answer": "Oui"}) == (row == "2")
    assert data["SurveyElements"][0]["Payload"][key]["0"]["0"]["QuestionID"] == "QID1"


def test_live_choice_cannot_read_another_row():
    data = with_live_choice()
    data["SurveyElements"][0]["Payload"]["InPageDisplayLogic"]["0"]["0"]["LoopAndMergeLoops"] = "previous"
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)


def test_prior_field_in_a_loop_cell_and_display_predicate():
    data = source("All")
    follow, choice, blocks, root = [e["Payload"] for e in data["SurveyElements"]]
    blocks[0]["Options"]["LoopingOptions"]["Static"]["2"]["1"] = "${e://Field/drink}"
    root["Flow"].insert(0, dict(
        Type="EmbeddedData", FlowID="FL_field",
        EmbeddedData=[dict(Field="drink", Type="Custom", Value="Coffee", VariableType="String")],
    ))
    follow["DisplayLogic"] = row_is()
    follow["DisplayLogic"]["0"]["0"].update(
        LogicType="EmbeddedField", LeftOperand="drink", RightOperand="Coffee"
    )
    report = import_qsf(data)
    assert report.survey["loop_2_consent"].question_text == "Do you like Coffee?"
    assert report.survey["loop_10_consent"].question_text == "Do you like Tea?"
    for row in ("2", "10"):
        rule, = [
            r for r in report.survey.rule_collection if r.before_rule
            and r.current_q == report.survey.question_name_to_index[f"loop_{row}_feedback"]
        ]
        assert not rule.evaluate({"qsf_drink.answer": "Coffee"})
        assert rule.evaluate({"qsf_drink.answer": "Tea"})


def test_loop_same_row_selection_requires_the_controller_to_remain_visible():
    data, cell = prior_choice_loop()
    cell["1"] = "Coffee"
    follow, choice = [e["Payload"] for e in data["SurveyElements"][:2]]
    follow["DisplayLogic"] = current_row_condition()
    choice["DisplayLogic"] = current_row_condition()
    locator = "q://QID3/SelectableChoice/7"
    test = choice["DisplayLogic"]["0"]["0"]
    del test["LoopAndMergeLoops"], test["LoopTarget"]
    test.update(QuestionID="QID3", QuestionIDFromLocator="QID3", QuestionIsInLoop="no",
                LeftOperand=locator, ChoiceLocator=locator)
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    rule, = [
        r for r in survey.rule_collection if r.before_rule
        and r.current_q == survey.question_name_to_index["loop_2_feedback"]
    ]
    answers = {"campus.answer": "Oui", "loop_2_consent.answer": "Oui"}
    assert not rule.evaluate(answers)
    answers["campus.answer"] = "Non"
    assert rule.evaluate(answers)


def slider_loop(policy="All", *, branch=True):
    data, test = specific_followup(branch=branch, policy=policy)
    data["SurveyElements"][1]["Payload"].update(
        QuestionType="Slider",
        Selector="HSLIDER",
        Choices={"8": {"Display": "Rating"}},
        ChoiceOrder=["8"],
        Configuration={"CSSliderMin": 0, "CSSliderMax": 100, "NumDecimals": 1},
    )
    locator = "q://QID1/ChoiceNumericEntryValue/8"
    test.update(
        LoopAndMergeLoops="BL_1,all",
        LoopTarget="evaluateAllInArrayFunction",
        FunctionName="evaluateAllInArrayFunction",
        ChoiceLocator=locator,
        LeftOperand=locator,
        Operator="EqualTo",
        RightOperand="0",
    )
    return data, test


@pytest.mark.parametrize("branch", [False, True])
@pytest.mark.parametrize("policy", ["None", "All"])
def test_all_slider_rows_must_match_even_after_shuffling(policy, branch):
    data, _ = slider_loop(policy, branch=branch)
    report = import_qsf(data)
    assert not [
        d for d in report.diagnostics
        if d.feature in ("Looping", "DisplayLogic", "BranchLogic")
    ]
    survey = Survey.from_dict(report.survey.to_dict())
    (rule,) = [
        r for r in survey.rule_collection
        if r.before_rule and r.current_q == survey.question_name_to_index["detail"]
    ]
    a, b = "loop_2_consent.answer", "loop_10_consent.answer"
    assert not rule.evaluate({a: 0, b: 0})
    for answers in ({}, {a: 0}, {a: 0, b: None}, {a: 1, b: 0}, {a: 0, b: 1}):
        assert rule.evaluate(answers)


@pytest.mark.parametrize("case", [
    "Subset", "wrong_scope", "missing_question", "wrong_slider",
    "wrong_function", "wrong_operand", "bad_value", "display_logic",
])
def test_all_slider_rows_require_a_complete_unambiguous_loop(case):
    data, test = slider_loop("Subset" if case == "Subset" else "All")
    if case == "wrong_scope":
        test["LoopAndMergeLoops"] = "BL_unknown,all"
    elif case == "missing_question":
        test.update(QuestionID="QID99", QuestionIDFromLocator="QID99")
        test["ChoiceLocator"] = test["LeftOperand"] = "q://QID99/ChoiceNumericEntryValue/8"
    elif case == "wrong_slider":
        test["ChoiceLocator"] = test["LeftOperand"] = "q://QID1/ChoiceNumericEntryValue/7"
    elif case == "wrong_function":
        test["FunctionName"] = "evaluateAnyInArrayFunction"
    elif case == "wrong_operand":
        test["LeftOperand"] = "q://QID1/ChoiceNumericEntryValue/1"
    elif case == "bad_value":
        test["RightOperand"] = "unknown"
    elif case == "display_logic":
        data["SurveyElements"][1]["Payload"]["DisplayLogic"] = current_row_condition()
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


def rating_flags():
    from tests.surveys.test_qsf_piped_writes import write

    data, _ = slider_loop()
    flow = data["SurveyElements"][3]["Payload"]["Flow"]
    flow.insert(0, write("defaults", visited="no", passed="no"))
    flow.insert(2, write("visited", visited="yes"))
    flow[-1]["Flow"].insert(0, write("passed", passed="yes"))
    return data


def test_all_row_branch_retains_joint_defaults_and_later_writes():
    report = import_qsf(rating_flags())
    assert not [d for d in report.diagnostics if d.feature in ("BranchLogic", "EmbeddedData")]
    survey = Survey.from_dict(report.survey.to_dict())
    writes = {p["flow_id"]: p for p in report.assignments if "fields" in p}
    default = writes["FL_write_defaults"]["fields"]
    visited = writes["FL_write_visited"]["fields"]["visited"]
    assert visited != default["visited"]
    assert survey[visited].answer_question_directly({})["answer"] == "yes"
    passed = writes["FL_write_passed"]
    marker = passed["condition_question"]
    flag = survey[passed["fields"]["passed"]]
    (skip,) = [
        r for r in survey.rule_collection
        if r.before_rule and r.current_q == survey.question_name_to_index[marker]
    ]
    for second, expected in [(0, "yes"), (4, "no"), (None, "no")]:
        answers = {"loop_2_consent.answer": 0, "loop_10_consent.answer": second}
        context = {default["passed"]: {"answer": "no"}}
        if not skip.evaluate(answers):
            context[marker] = {"answer": "taken"}
        assert flag.answer_question_directly(context)["answer"] == expected


@pytest.mark.parametrize("case", ["case_collision", "unknown_write", "computed"])
def test_unresolved_sibling_does_not_supply_a_branch_default(case):
    data = rating_flags()
    flow = data["SurveyElements"][3]["Payload"]["Flow"]
    if case == "case_collision":
        from tests.surveys.test_qsf_piped_writes import write
        flow.insert(2, write("collision", Visited="no"))
    elif case == "unknown_write":
        flow[2]["EmbeddedData"][0]["VariableType"] = "Scale"
    else:
        flow[2]["EmbeddedData"][0]["Value"] = "${e://Field/unknown}"
    report = import_qsf(data)
    assert not any(p.get("flow_id") == "FL_write_defaults" for p in report.assignments)
    assert any(d.feature == "EmbeddedData" for d in report.diagnostics)


def entered_form_loop(policy):
    data = source(policy)
    elements = data["SurveyElements"]
    form = dict(
        QuestionID="QID3",
        QuestionType="TE",
        Selector="FORM",
        DataExportTag="languages",
        QuestionText="Languages spoken",
        ChoiceOrder=[7, 4, 12],
        Choices={str(k): {"Display": str(k)} for k in (4, 7, 12)},
    )
    elements.append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=form))
    locator = "q://QID3/ChoiceGroup/EnteredChoicesTextEntry"
    block = elements[2]["Payload"][0]
    block["Options"] = dict(
        Looping="Question",
        LoopingOptions=dict(
            Locator=locator,
            ChoiceGroupLocator=locator,
            QID="QID3",
            Static={"12": {}, "4": {}, "7": {}},
            Randomization=policy,
        ),
    )
    if policy == "Subset":
        block["Options"]["LoopingOptions"]["TotalRandSubset"] = "2"
    elements[2]["Payload"].insert(
        0,
        dict(
            ID="BL_intake",
            Description="Languages",
            BlockElements=[dict(Type="Question", QuestionID="QID3")],
        ),
    )
    elements[3]["Payload"]["Flow"].insert(
        0, dict(Type="Block", ID="BL_intake", FlowID="FL_intake")
    )
    elements[0]["Payload"].update(
        Selector="FORM",
        ChoiceOrder=[9, 5],
        QuestionText="When?",
        Choices={
            "9": {"Display": "Read ${lm://Field/1}"},
            "5": {"Display": "Speak ${lm://Field/1}"},
        },
    )
    return data


@pytest.mark.parametrize("policy", ["None", "All", "Subset"])
def test_entered_form_loops_preserve_source_slots_after_reload(policy):
    from itertools import combinations
    from edsl.surveys.question_plan import block_positions

    report = import_qsf(entered_form_loop(policy))
    survey = Survey.from_dict(report.survey.to_dict())
    (plan,) = [p for p in report.assignments if p.get("kind") == "loop_rows"]
    ids = ["7", "4", "12"]
    assert list(plan["rows"]) == ids
    by_block = {row["block"]: key for key, row in plan["rows"].items()}
    for seed in range(8):
        draw = survey.draw_question_plan(order_seed=seed)
        order = (
            [by_block[b] for b in draw["block_order"][plan["order"]]]
            if policy != "None"
            else ids
        )
        for n in range(4):
            for filled in combinations(ids, n):
                # Duplicates must produce separate answers. The empty middle
                # slot must not renumber the last one.
                values = {
                    f"languages_{key}": {"answer": "O'Brien" if key in filled else ""}
                    for key in ids
                }
                expected = [key for key in order if key in filled]
                if policy == "Subset":
                    expected = expected[:2]
                    selection = plan["selection_question"]
                    result = survey[selection].answer_question_directly(
                        {
                            **values,
                            "run": {
                                "block_positions": block_positions(draw["block_order"])
                            },
                        }
                    )
                    assert result["answer"] == expected
                    values[selection] = result
                answers = {name + ".answer": v["answer"] for name, v in values.items()}
                seen = [
                    name
                    for name in draw["order"]
                    if name.startswith("loop_")
                    and not survey.rule_collection.skip_question_before_running(
                        survey.question_name_to_index[name], answers
                    )
                ]
                assert seen == [
                    name for key in expected for name in plan["rows"][key]["questions"]
                ]
    for key in ids:
        context = {f"languages_{key}": {"answer": "Farsi {{literal}}"}}
        for field, action in [("9", "Read"), ("5", "Speak")]:
            item = survey[f"loop_{key}_feedback_{field}"]
            assert (
                item.render(context).question_text
                == "When?\n" + action + " Farsi {{literal}}"
            )


@pytest.mark.parametrize("problem", ["wrong_id", "overwritten", "wrong_driver"])
def test_ambiguous_entered_form_loop_is_not_expanded(problem):
    data = entered_form_loop("None")
    spec = data["SurveyElements"][2]["Payload"][1]["Options"]["LoopingOptions"]
    if problem == "wrong_id":
        spec["Static"]["5"] = spec["Static"].pop("4")
    elif problem == "overwritten":
        spec["Static"]["4"]["1"] = "stale"
    else:
        data["SurveyElements"][-1]["Payload"]["Selector"] = "SL"
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)


def test_obsolete_loop_editor_column_is_not_a_live_field():
    data = source("All")
    prompt = data["SurveyElements"][0]["Payload"]
    prompt.update(
        QuestionDescription="Why ${lm://Field/1}?",
        QuestionText_Unsafe="Why ${lm://Field/2}?",
    )
    report = import_qsf(data)
    assert report.survey["loop_2_feedback"].question_text == "Why Coffee?"
    assert prompt["QuestionText_Unsafe"] == "Why ${lm://Field/2}?"
    prompt["QuestionText"] = prompt["QuestionText_Unsafe"]
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)


def visit_text():
    data = source("All")
    follow, entry, _, _ = [e["Payload"] for e in data["SurveyElements"]]
    entry.clear()
    entry.update(QuestionID="QID1", QuestionType="TE", Selector="SL",
                 DataExportTag="person", QuestionText="Name?")
    follow["QuestionText"] = "Why ${q://QID1/ChoiceTextEntryValue} at ${lm://Field/1}?"
    return data


def test_visit_text_is_local_to_placement_and_row_after_reload():
    from copy import deepcopy

    data = visit_text()
    flow = data["SurveyElements"][3]["Payload"]["Flow"]
    flow.append(dict(flow[0], FlowID="FL_3"))
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    survey = Survey.from_dict(report.survey.to_dict())
    answers = {n: {"answer": n + " {{ literal }}"} for n in survey.question_names if n.endswith("_person")}
    assert len(answers) == 4
    for flow_id in ("FL_2", "FL_3"):
        for row, drink in (("2", "Coffee"), ("10", "Tea")):
            prefix = f"loop_{flow_id}_{row}_"
            q = survey[prefix + "feedback"]
            assert q.render(answers).question_text == f"Why {answers[prefix + 'person']['answer']} at {drink}?"


@pytest.mark.parametrize("case", ["same_page", "forward", "conditional", "attribute", "slot", "field"])
def test_unsafe_visit_input_preserves_loop_finding(case):
    data = visit_text()
    follow, entry, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    elements = blocks[0]["BlockElements"]
    if case == "same_page":
        elements.pop(1)
    elif case == "forward":
        elements.reverse()
    elif case == "conditional":
        entry["DisplayLogic"] = current_row_condition()
    elif case == "attribute":
        follow["QuestionText"] = '<div title="${q://QID1/ChoiceTextEntryValue}">Why?</div>'
    elif case == "slot":
        follow["QuestionText"] = "${q://QID1/ChoiceTextEntryValue/3}"
    else:
        follow["QuestionText"] += " ${e://Field/unknown}"
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)


def binary_loop():
    data, cell = prior_choice_loop()
    cell["1"] = "Coffee"
    items = data["SurveyElements"]
    prior = items[-1]["Payload"]
    prior["Validation"] = {"Settings": {"ForceResponse": "ON"}}
    prior["Choices"]["7"]["Display"] = "A person's first choice"
    prior["Choices"]["3"]["Display"] = 'The "other" choice'
    choices = items[1]["Payload"]["Choices"]
    choices["7"]["Display"] = "${q://QID3/ChoiceGroup/SelectedChoices} first"
    choices["3"]["Display"] = "${q://QID3/ChoiceGroup/UnselectedChoices} with ${lm://Field/1}"
    return data


def test_required_pair_uses_complement_in_shuffled_choices():
    data = binary_loop()
    survey = Survey.from_dict(import_qsf(data).survey.to_dict())
    a, b = survey["campus"].question_options
    for chosen, other in [(a, b), (b, a)]:
        for row, drink in [("2", "Coffee"), ("10", "Tea")]:
            q = survey[f"loop_{row}_consent"].render({"campus": {"answer": chosen}})
            assert q.question_options == [chosen + " first", other + " with " + drink]


@pytest.mark.parametrize("case", ["optional", "three", "conditional", "collision", "multiple"])
def test_ambiguous_complement_stays_under_review(case):
    data = binary_loop()
    items = data["SurveyElements"]
    prior = items[-1]["Payload"]
    if case == "optional":
        del prior["Validation"]
    elif case == "three":
        prior["Choices"]["9"] = {"Display": "Other"}
        prior["ChoiceOrder"].append("9")
    elif case == "conditional":
        prior["Choices"]["7"]["DisplayLogic"] = current_row_condition()
    elif case == "multiple":
        prior["Selector"] = "MAVR"
    else:
        items[1]["Payload"]["Choices"]["3"]["Display"] = "${q://QID3/ChoiceGroup/UnselectedChoices} first"
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)
