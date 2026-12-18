import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def slider_source(policy):
    data = instrument(groups=[("rating_1", "rating", "after")])
    source = data["SurveyElements"][1]["Payload"]
    source.update(
        QuestionType="Slider", Selector="HSLIDER",
        Choices={str(i): {"Display": f"Row {i}"} for i in (1, 2, 3)},
        ChoiceOrder=[1, 2, 3], Randomization=policy,
        Configuration={
            "CSSliderMin": 0, "CSSliderMax": 100, "CustomStart": True,
            "SliderStartPositions": {"1": 0, "2": 0.5, "3": 1},
        },
    )
    return data


@pytest.mark.parametrize("fixed", [False, True])
@pytest.mark.parametrize("selector", ["HSLIDER", "HBAR"])
def test_saved_row_slots_keep_prompts_and_starts_together(fixed, selector):
    policy = {"Type": "All", "EvenPresentation": False}
    if fixed:
        policy.update(Type="Advanced", Advanced={
            "FixedOrder": ["{~Randomized~}", "2", "{~Randomized~}"],
            "RandomizeAll": ["3", "1"],
        })
    data = slider_source(policy)
    data["SurveyElements"][1]["Payload"]["Selector"] = selector
    report = import_qsf(data)
    (plan,) = report.assignments
    names = plan["rows"]
    assert names == report.questions[1]["edsl_names"]
    assert "rating_1" not in names
    survey = Survey.from_dict(report.survey.to_dict())
    for i, name in enumerate(names, start=1):
        fmt = report.humanize_schema["questions"][name]["format"]
        assert fmt.get("appearance", "slider") == ("bar" if selector == "HBAR" else "slider")
        assert f"Row {i}" in survey[name].question_text
        assert report.humanize_schema["questions"][name]["format"]["initial_position"] == 50 * (i - 1)
    orders = set()
    for seed in range(24):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        assert order[0] == "rating_1" and order[-1] == "after"
        assert set(order[1:-1]) == set(names)
        if fixed:
            assert order[2] == names[1]
        orders.add(tuple(order))
    assert len(orders) == (2 if fixed else 6)


@pytest.mark.parametrize("policy", [
    {"Type": "All", "EvenPresentation": True},
    {"Type": "Advanced", "Advanced": {"FixedOrder": ["1", "2"], "Undisplayed": ["3"]}},
])
def test_other_row_policies_retain_their_import_finding(policy):
    report = import_qsf(slider_source(policy))
    assert not report.assignments
    assert any(d.feature == "Randomization" for d in report.diagnostics)


@pytest.mark.parametrize("size", [0, 1])
@pytest.mark.parametrize("row_shuffle", [True, False])
def test_multi_row_question_moves_as_a_unit_inside_shuffled_blocks(size, row_shuffle):
    from tests.surveys.test_qsf_native_randomization import set_options, shuffle

    data = instrument([("intro", "rating", "follow"), ("outside",)])
    policy = {"Type": "All", "EvenPresentation": False} if row_shuffle else None
    raw = slider_source(policy)["SurveyElements"][1]["Payload"]
    if not row_shuffle:
        raw.pop("Randomization")
    data["SurveyElements"][1]["Payload"] = raw
    layout = set_options(data, ["rating", "follow"])["Randomization"]["Advanced"]
    layout.update(FixedOrder=["QIDintro", "{~Randomized~}", "{~Randomized~}"], QuestionsPerPage=size)
    shuffle(data)
    report = import_qsf(data)
    assert not report.diagnostics
    native = Survey.from_dict(report.survey.to_dict())
    rows = report.questions[1]["edsl_names"]
    assert len(rows) == 3
    seen = set()
    permutations = set()
    for seed in range(40):
        plan = native.draw_question_plan(order_seed=seed)
        order = plan["order"]
        assert order == report.survey.draw_question_plan(order_seed=seed)["order"]
        assert sorted(order) == sorted(native.question_names)
        positions = [order.index(r) for r in rows]
        assert max(positions) - min(positions) == 2
        assert order.index("intro") < min(positions + [order.index("follow")])
        assert order.index("outside") in (0, len(order) - 1)
        seen.add((order[0] == "outside", min(positions) < order.index("follow")))
        permutations.add(tuple(r for r in order if r in rows))
        group = native.get_question_group(rows[0])
        assert all(native.get_question_group(r) == group for r in rows)
        assert (native.get_question_group("follow") == group) == (size == 0)
    assert len(seen) == 4
    if row_shuffle:
        assert len(permutations) == 6
    else:
        assert permutations == {tuple(rows)}


@pytest.mark.parametrize("blank", ["&nbsp;", "&nbsp", '<p><span style="font-size: 22px;">&nbsp;</span></p>'])
def test_single_unlabelled_row_survives_deleted_slider_slots(blank):
    data = slider_source({"Type": "Advanced", "Advanced": {
        "FixedOrder": ["{~Randomized~}"] * 2,
        "RandomizeAll": ["1", "2"],
    }})
    source = data["SurveyElements"][1]["Payload"]
    source.update(QuestionText=blank, Choices={"1": {"Display": "&nbsp;"}}, ChoiceOrder=[1])
    source["Configuration"]["SliderStartPositions"] = {"1": 0.25}
    report = import_qsf(data)
    assert not any(d.feature == "Randomization" for d in report.diagnostics)
    assert not report.assignments
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey["rating"].question_text == "Select a value from 0 to 100."
    fmt = report.humanize_schema["questions"]["rating"]["format"]
    assert fmt["show_prompt"] is False
    assert fmt["initial_position"] == 25
    assert "default_value" not in fmt


@pytest.mark.parametrize("selector", ["HBAR", "HSLIDER"])
@pytest.mark.parametrize("line_break", ["<br>", "<BR />", "<br/>"])
def test_single_scale_with_spacing_keeps_its_captions(selector, line_break):
    data = slider_source({"Type": "None"})
    source = data["SurveyElements"][1]["Payload"]
    source.update(
        Selector=selector,
        QuestionText='<span style="font-size: 22px;">&nbsp;</span>' + line_break,
        Choices={"1": {"Display": "&nbsp;"}}, ChoiceOrder=[1],
        Labels={"1": {"Display": "Cold"}, "2": {"Display": "Hot"}},
    )
    source["Configuration"]["SliderStartPositions"] = {"1": 0.25}
    report = import_qsf(data)
    assert report.survey["rating"].question_text == "Select a value from 0 to 100."
    fmt = report.humanize_schema["questions"]["rating"]["format"]
    assert fmt["show_prompt"] is False
    assert fmt["labels"] == ["Cold", "Hot"]
    assert fmt["initial_position"] == 25

    source["QuestionText"] = line_break + "Temperature"
    visible = import_qsf(data)
    assert visible.survey["rating"].question_text == "Temperature"
    assert visible.slider_settings["rating"]["format"].get("show_prompt", True)


def test_surplus_slider_slots_cannot_discard_a_live_row():
    data = slider_source({"Type": "Advanced", "Advanced": {
        "FixedOrder": ["{~Randomized~}"] * 4,
        "RandomizeAll": ["1", "2", "4"],
    }})
    report = import_qsf(data)
    assert any(d.feature == "Randomization" for d in report.diagnostics)
    assert not report.assignments


@pytest.mark.parametrize("overrides", [
    {"default_value": 0}, {"initial_position": 0}, {"appearance": "gauge"},
    {"max": 9, "step": 1}, {"keyboard_start": "left"},
])
def test_midpoint_keyboard_start_requires_an_unanswered_selectable_midpoint(overrides):
    from edsl.coop.coop_humanize_schema import NumericalFormatSliderSchema

    with pytest.raises(ValueError):
        NumericalFormatSliderSchema(**{"keyboard_start": "midpoint", **overrides})


def test_midpoint_start_keeps_shuffled_row_id_and_links_to_runnable_guide(tmp_path):
    import json
    import re
    import shlex
    from pathlib import Path
    from click.testing import CliRunner
    from edsl.__main__ import app
    from tests.test_cli_qsf import invoke

    data = slider_source({"Type": "All"})
    raw = data["SurveyElements"][1]["Payload"]
    raw["Configuration"]["SliderStartPositions"] = {"1": 0, "3": 1, "8": 0.25}
    path = tmp_path / "slider.qsf"
    path.write_text(json.dumps(data))
    result, response = invoke(path, tmp_path / "slider.ep")
    assert result.exit_code == 0, result.output
    start, = response["data"]["midpoint_keyboard_starts"]
    assert start["midpoint_keyboard_starts"] == {"2": "rating_2"}
    runner = CliRunner()
    guide = runner.invoke(app, shlex.split(response["data"]["slider_start_guide"])[1:])
    assert guide.exit_code == 0, guide.output
    text = json.loads(guide.output)["data"]["files"][0]["content"]
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("starts.json").write_text(re.search(r"```json\n(.*?)\n```", text, re.S)[1])
        commands = re.findall(r"^ep .*", text, re.MULTILINE)
        assert len(commands) == 5
        for command in commands:
            reply = runner.invoke(app, shlex.split(command)[1:])
            assert reply.exit_code == 0, reply.output


def test_archived_slider_shuffles_separately_and_preserves_missing_start_on_its_row():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data = instrument(groups=[("rating", "note"), ("live",)])
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(slider_source({"Type": "All"})["SurveyElements"][1]["Payload"])
    del raw["Configuration"]["SliderStartPositions"]["2"]
    data["SurveyElements"][-1]["Payload"]["Flow"].pop(0)
    report = import_qsf(data, include_archived_questions=True)
    assert report.survey.question_names == ["live"]
    assert not report.survey.question_order["blocks"]
    assert not report.slider_settings
    bank = report.archived_questions
    saved = Survey.from_dict(bank.survey.to_dict())
    validate_humanize_schema(saved, bank.humanize_schema)
    assert bank.humanize_schema["survey"]["presentation"] == "group"
    assert list(saved.question_groups.values()) == [(0, 2), (3, 3)]
    assert bank.questions[0]["midpoint_keyboard_starts"] == {"2": "rating_2"}
    orders = {tuple(saved.draw_question_plan(order_seed=i)["order"]) for i in range(60)}
    assert len(orders) == 6
    assert all(order[-1] == "note" for order in orders)


def row_sample(size=2, fixed=False):
    slots = ["{~SubSet~}"] * size
    if fixed:
        slots.insert(1, "4")
    policy = dict(
        Type="Advanced", ConsistentScaleReversal=False, EvenPresentation=True,
        Advanced=dict(
            FixedOrder=slots, RandomSubSet=["3", "1", "2"], TotalRandSubset=size,
            RandomizeAll=[], Undisplayed=[], ScaleReversal=[],
        ),
    )
    data = slider_source(policy)
    if fixed:
        source = data["SurveyElements"][1]["Payload"]
        source["Choices"]["4"] = {"Display": "Overall"}
        source["ChoiceOrder"].append(4)
        source.update(QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
                      Answers={"1": {"Display": "No"}, "2": {"Display": "Yes"}},
                      AnswerOrder=[1, 2], Configuration={})
    return data


@pytest.mark.parametrize("size", [1, 2])
def test_balanced_slider_slots_keep_selection_distinct_from_order(size):
    from collections import Counter
    from edsl import Agent, AgentList, Model

    data = row_sample(size)
    report = import_qsf(data, allocation_scope="ratings")
    gate, shuffle = report.assignments
    assert gate["kind"] == "balanced_slider_subset"
    assert gate["sample_size"] == size
    assert list(gate["rows"].values()) == shuffle["questions"]
    survey = Survey.from_dict(report.survey.to_dict())
    results = survey.by(AgentList([Agent(traits={"respondent_id": str(i)}) for i in range(6)])).by(
        Model("test", canned_response="42")
    ).run(cache=False, disable_remote_inference=True, disable_remote_cache=True,
          progress_bar=False, stop_on_exceptions=True)
    counts = Counter()
    for result in results:
        answers = result.answer
        selected = answers[gate["question"]].strip("|").split("|")
        assert len(set(selected)) == size
        counts.update(selected)
        for cid, name in gate["rows"].items():
            assert answers.get(name) == (42 if cid in selected else None)
    assert counts == dict.fromkeys(gate["rows"], 2 * size)


def test_balanced_matrix_keeps_fixed_row_and_id_labels_after_save(tmp_path):
    import json
    import shlex
    from click.testing import CliRunner
    from edsl.__main__ import app
    from jinja2.nativetypes import NativeEnvironment

    path = tmp_path / "grid.qsf"
    path.write_text(json.dumps(row_sample(fixed=True)))
    dest = tmp_path / "grid.ep"
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(dest), "--allocation-scope", "study",
    ])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)["data"]
    plan, = summary["allocations"]
    assert plan["kind"] == "balanced_matrix_subset"
    grid = Survey.load(str(dest))[plan["target"]]
    assert grid.randomize_items and grid.items_to_pin == ["row_4"]
    assert grid.item_labels["row_4"] == "Overall"
    template = NativeEnvironment().from_string(grid.question_items)
    assert template.render({plan["question"]: {"answer": "|3|1|"}}) == ["row_3", "row_4", "row_1"]
    guide = CliRunner().invoke(app, shlex.split(summary["row_sample_guide"])[1:])
    assert guide.exit_code == 0, guide.output
    assert "balanced_matrix_subset" in guide.output


@pytest.mark.parametrize("change", ["no_scope", "wrong_size", "reversal", "duplicate", "unknown_fixed"])
def test_ambiguous_sample_or_missing_state_never_silently_shuffles_every_row(change):
    data = row_sample(fixed=change == "unknown_fixed")
    layout = data["SurveyElements"][1]["Payload"]["Randomization"]["Advanced"]
    if change == "wrong_size":
        layout["TotalRandSubset"] = 1
    elif change == "reversal":
        layout["ScaleReversal"] = ["2"]
    elif change == "duplicate":
        layout["RandomSubSet"][0] = "1"
    elif change == "unknown_fixed":
        layout["FixedOrder"][1] = "99"
    report = import_qsf(data, allocation_scope=None if change == "no_scope" else "ratings")
    assert not report.assignments
    assert any(d.feature == "Randomization" for d in report.diagnostics)


@pytest.mark.parametrize("reversal", [None, [], ["1"]])
def test_slider_retained_reversal_switch_requires_explicit_empty_pool(reversal):
    layout = {"RandomizeAll": ["3", "1", "2"], "FixedOrder": ["{~Randomized~}"] * 3}
    if reversal is not None:
        layout["ScaleReversal"] = reversal
    report = import_qsf(slider_source(dict(Type="Advanced", ConsistentScaleReversal=True, Advanced=layout)))
    assert bool(report.assignments) == (reversal == [])
    assert any(d.feature == "Randomization" for d in report.diagnostics) == (reversal != [])


def split_sliders(size=2):
    from copy import deepcopy

    data = instrument([("rating",), ("later",)])
    source = row_sample(size)["SurveyElements"][1]["Payload"]
    source["Randomization"]["EvenPresentation"] = False
    data["SurveyElements"][0]["Payload"] = source
    target = data["SurveyElements"][1]["Payload"]
    config = deepcopy(source["Configuration"])
    config["SliderStartPositions"] = {"x" + k: v for k, v in config["SliderStartPositions"].items()}
    target.update(
        QuestionType="Slider", Selector="HSLIDER", ChoiceOrder=[], Configuration=config,
        Randomization={"Type": "All"},
        DynamicChoices=dict(Type="Dynamic", DynamicType="ChoiceGroup",
                            Locator="q://QIDrating/ChoiceGroup/NotDisplayedChoices"),
    )
    return data


@pytest.mark.parametrize("size", [1, 2])
def test_uniform_slider_complement_uses_the_saved_draw_without_a_response(tmp_path, size):
    import json
    import shlex
    from click.testing import CliRunner
    from jinja2 import Environment
    from edsl.__main__ import app
    from tests.test_cli_qsf import invoke

    path = tmp_path / "split.qsf"
    path.write_text(json.dumps(split_sliders(size)))
    result, response = invoke(path, tmp_path / "split.ep")
    assert result.exit_code == 0, result.output
    summary = response["data"]
    assert not summary["allocations"]
    plan, = summary["slider_row_pools"]
    assert plan["kind"] == "uniform_slider_subset"
    assert plan["pool"] == ["3", "1", "2"]
    assert len(plan["draws"]) == size
    assert "not_displayed" in CliRunner().invoke(app, shlex.split(summary["row_sample_guide"])[1:]).output
    survey = Survey.load(str(tmp_path / "split.ep"))
    assert len(survey.question_order["blocks"]) == 2
    gate = plan["question"]
    template = Environment().from_string(survey[gate].question_text)
    for fraction in (0, 0.51, 0.99999):
        value = template.render({n: {"answer": fraction} for n in plan["draws"]})
        pool = plan["pool"].copy()
        chosen = [pool.pop(int(fraction * len(pool))) for _ in range(size)]
        assert value == "|" + "|".join(chosen) + "|"
        for bank, visible in [(plan, chosen), (plan["not_displayed"], pool)]:
            assert set(bank["rows"]) == set(plan["pool"])
            for cid, name in bank["rows"].items():
                index = survey.question_names.index(name)
                rule, = survey.rule_collection.applicable_rules(index, before_rule=True)
                assert rule.evaluate({gate + ".answer": value}) == (cid not in visible)
                assert rule.evaluate({gate + ".answer": None})


@pytest.mark.parametrize("change", ["missing_flag", "reversed", "separated", "different_filter", "incomplete"])
def test_ambiguous_complement_stays_under_review(change):
    data = split_sliders()
    first, second, blocks, flow = [e["Payload"] for e in data["SurveyElements"]]
    if change == "reversed":
        flow["Flow"].reverse()
    if change == "missing_flag":
        del first["Randomization"]["EvenPresentation"]
    if change == "separated":
        flow["Flow"].insert(1, {"Type": "EmbeddedData", "FlowID": "FL_set",
                               "EmbeddedData": [{"Field": "new", "Value": "x", "Type": "Custom"}]})
    if change == "different_filter":
        second["DynamicChoices"]["Locator"] = "q://QIDrating/ChoiceGroup/UnselectedChoices"
    if change == "incomplete":
        first["Randomization"]["Advanced"]["RandomSubSet"].pop()
    report = import_qsf(data)
    assert any(d.feature == "DynamicChoices" for d in report.diagnostics)
    assert not any("not_displayed" in a for a in report.assignments)


def test_hidden_rows_never_join_the_permutation_and_overlap_is_rejected():
    layout = dict(FixedOrder=["{~Randomized~}"] * 2, RandomizeAll=["1", "3"], Undisplayed=["2"])
    data = slider_source({"Type": "Advanced", "Advanced": layout})
    report = import_qsf(data)
    hidden, shuffle = report.assignments
    assert hidden["rows"] == {"2": "rating_2"}
    assert shuffle["questions"] == [shuffle["rows"][0], shuffle["rows"][2]]
    saved = Survey.from_dict(report.survey.to_dict())
    rules = saved.rule_collection.applicable_rules(saved.question_names.index("rating_2"), before_rule=True)
    assert any(r.evaluate({}) for r in rules)
    layout["Undisplayed"] = ["3"]
    assert any(d.feature == "Randomization" for d in import_qsf(data).diagnostics)


def test_uniform_slot_preserves_fixed_neighbors_and_moves_all_rows_together():
    from tests.surveys.test_qsf_native_randomization import set_options

    data = instrument([("first", "a", "b", "last")])
    for index in (1, 2):
        raw = data["SurveyElements"][index]["Payload"]
        slider = slider_source({"Type": "None"})["SurveyElements"][1]["Payload"]
        raw.update({k: v for k, v in slider.items() if k not in ("QuestionID", "DataExportTag")})
    layout = set_options(data, ["a", "b"], 1)["Randomization"]["Advanced"]
    layout.update(FixedOrder=["QIDfirst", "{~SubSet~}", "QIDlast"], QuestionsPerPage=0)
    report = import_qsf(data)
    plan, = report.assignments
    assert plan["kind"] == "uniform_page_sample"
    saved = Survey.from_dict(report.survey.to_dict())
    assert plan["page_questions"] == saved.question_names[1:]
    for qid, names in plan["alternatives"].items():
        assert len(names) == 3
        for name in names:
            rules = saved.rule_collection.applicable_rules(saved.question_names.index(name), before_rule=True)
            rule, = rules
            for draw in (0.25, 0.75):
                assert rule.evaluate({plan["draw"] + ".answer": draw}) == ((draw < .5) != (qid == "QIDa"))


def edited_sample():
    data = row_sample(fixed=True)
    raw = data["SurveyElements"][1]["Payload"]
    raw["DataExportTag"] = "item-bank"
    raw["Choices"]["5"] = raw["Choices"].pop("4")
    raw["Choices"]["6"] = {"Display": "Another fixed row"}
    raw["ChoiceOrder"][-1:] = [6, 5]
    raw["Randomization"]["Advanced"]["FixedOrder"].append("5")
    raw["ChoiceDataExportTags"] = {
        "1": "item_bank_1", "2": "item_bank_2", "3": "item_bank_3",
        "5": "item_bank_4", "6": "item_bank_5",
    }
    return data, raw


def test_fixed_rows_use_a_complete_export_mapping_independent_of_choice_order():
    data, _ = edited_sample()
    report = import_qsf(data, allocation_scope="ratings")
    plan, = report.assignments
    assert plan["fixed_export_ids"] == {"4": "5", "5": "6"}
    grid = Survey.from_dict(report.survey.to_dict())[plan["target"]]
    assert grid.items_to_pin == ["row_5", "row_6"]
    assert grid.item_labels["row_5"] == "Overall"
    assert any("export numbers" in d.message for d in report.diagnostics)


@pytest.mark.parametrize("change", ["missing", "duplicate", "wrong_bank", "pool", "bad_order"])
def test_partial_or_inconsistent_tags_cannot_resolve_retired_rows(change):
    data, raw = edited_sample()
    tags = raw["ChoiceDataExportTags"]
    if change == "missing":
        del tags["6"]
    elif change == "duplicate":
        tags["5"] = tags["6"]
    elif change == "wrong_bank":
        tags["6"] = "other_5"
    elif change == "pool":
        tags["1"], tags["5"] = tags["5"], tags["1"]
    else:
        raw["ChoiceOrder"].pop()
    report = import_qsf(data, allocation_scope="ratings")
    assert not any(a["kind"] == "balanced_matrix_subset" for a in report.assignments)
    assert any(d.feature == "Randomization" for d in report.diagnostics)


@pytest.mark.parametrize("size", [1, 2])
def test_uniform_grid_uses_persisted_draws_and_stable_ids(tmp_path, size):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app
    from jinja2.nativetypes import NativeEnvironment

    data = row_sample(size, fixed=True)
    source = data["SurveyElements"][1]["Payload"]
    source["Randomization"]["EvenPresentation"] = False
    path = tmp_path / "grid.qsf"
    path.write_text(json.dumps(data))
    dest = tmp_path / "grid.ep"
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(dest),
    ])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)["data"]
    assert not summary["allocations"] and summary["row_sample_guide"]
    plan, = summary["matrix_row_pools"]
    assert plan["kind"] == "uniform_matrix_subset"
    survey = Survey.load(str(dest))
    grid = survey[plan["target"]]
    assert grid.randomize_items == (size == 2)
    assert grid.items_to_pin == ["row_4"]
    gate = survey[plan["question"]]
    template = NativeEnvironment().from_string(grid.question_items)
    for fraction in (0, 0.5, 0.9999):
        answers = {name: {"answer": fraction} for name in plan["draws"]}
        pool = ["3", "1", "2"]
        ids = [pool.pop(int(fraction * len(pool))) for _ in range(size)]
        selection = gate.answer_question_directly(answers)
        assert selection["answer"] == "|" + "|".join(ids) + "|"
        ids.insert(1, "4")
        assert template.render({plan["question"]: selection}) == ["row_" + i for i in ids]


def sampled_followup(operator, row="1"):
    data = row_sample(2, fixed=True)
    first, grid, followup, blocks, flow = data["SurveyElements"]
    grid["Payload"]["Randomization"]["EvenPresentation"] = False
    grid["Payload"]["RecodeValues"] = {"1": "10", "2": "20"}
    grid["Payload"]["GradingData"] = [
        {"ChoiceID": 1, "AnswerID": "2", "Grades": {"SC_demo": "5"}},
    ]
    question = grid["PrimaryAttribute"]
    display = operator in ("Displayed", "NotDisplayed")
    locator = f"q://{question}/SelectedAnswerRecode/{row}" if display else f"q://{question}/SelectableChoice/{row}/2"
    test = dict(
        Type="Expression", LogicType="Question", QuestionID=question, Operator=operator,
        ChoiceLocator=locator, QuestionIDFromLocator=question,
        LeftOperand=f"q://{question}/ChoiceDisplayed/{row}" if display else locator,
    )
    followup["Payload"].update(
        QuestionText="Rating ${q://QIDrating/SelectedAnswerRecode/1}",
        DisplayLogic={"0": {"0": test, "Type": "If"}, "Type": "BooleanExpression", "inPage": False},
    )
    last = blocks["Payload"][0]["BlockElements"].pop()
    blocks["Payload"].append(dict(ID="BL_tail", Description="Tail", BlockElements=[last]))
    flow["Payload"]["Flow"].extend([
        dict(Type="EmbeddedData", FlowID="FL_score", EmbeddedData=[
            dict(Field="points", Type="Custom", Value="${gr://SC_demo/Score}"),
        ]),
        dict(Type="Block", FlowID="FL_tail", ID="BL_tail"),
    ])
    return data


@pytest.mark.parametrize("operator", ["Displayed", "NotDisplayed", "Selected", "NotSelected"])
def test_sampled_followup_distinguishes_omission_nonresponse_and_score(operator):
    report = import_qsf(sampled_followup(operator))
    survey = Survey.from_dict(report.survey.to_dict())
    draw, points = report.assignments
    gate = draw["question"]
    score = survey[points["fields"]["points"]]
    index = survey.question_names.index("after")
    rule, = survey.rule_collection.applicable_rules(index, before_rule=True)
    assert "matrix_answer" in survey["after"].question_text
    for member, value in [(False, None), (True, None), (True, "No"), (True, "Yes")]:
        answer = {"row_1": value} if value else {}
        assert score.answer_question_directly({"rating": {"answer": answer}})["answer"] == (
            5 if value == "Yes" else 0
        )
        visible = {
            "Displayed": member, "NotDisplayed": not member,
            "Selected": value == "Yes", "NotSelected": value == "No",
        }[operator]
        assert rule.evaluate({
            gate + ".answer": "|1|2|" if member else "|3|2|", "rating.answer": answer,
        }) == (not visible)


@pytest.mark.parametrize("fault", ["flag", "missing", "repeated", "unknown", "overlap"])
def test_uniform_grid_requires_complete_unambiguous_slots(fault):
    data = row_sample(2, fixed=True)
    policy = data["SurveyElements"][1]["Payload"]["Randomization"]
    policy["EvenPresentation"] = False
    layout = policy["Advanced"]
    if fault == "flag":
        del policy["EvenPresentation"]
    elif fault == "missing":
        layout["FixedOrder"].pop()
    elif fault == "repeated":
        layout["RandomSubSet"][0] = "2"
    elif fault == "unknown":
        layout["FixedOrder"][1] = "99"
    else:
        layout["FixedOrder"][1] = "1"
    report = import_qsf(data)
    assert not report.assignments
    assert any(d.feature == "Randomization" for d in report.diagnostics)


def repeated_sliders():
    data = split_sliders()
    first, second = [e["Payload"] for e in data["SurveyElements"][:2]]
    first["Randomization"] = dict(Type="SubSet", Advanced=None, TotalRandSubset="2", EvenPresentation=False)
    second.pop("Randomization")
    second["DynamicChoices"]["Locator"] = "q://QIDrating/ChoiceGroup/DisplayedChoices"
    return data


def test_displayed_sliders_reuse_membership_and_order(tmp_path):
    import json
    from tests.test_cli_qsf import invoke

    source = tmp_path / "repeated.qsf"
    source.write_text(json.dumps(repeated_sliders()))
    result, response = invoke(source, tmp_path / "repeated.ep")
    assert result.exit_code == 0, result.output
    plan, = response["data"]["slider_row_pools"]
    later, = plan["displayed"]
    assert plan["pool"] == ["1", "2", "3"] and plan["sample_size"] == 2
    assert later["source_id"] == "QIDlater"
    saved = Survey.load(str(tmp_path / "repeated.ep"))
    leader, follower = saved.question_order["blocks"]
    assert follower["follow_order_of"] == later["follow_order_of"] == leader["name"]
    orders = set()
    for seed in range(24):
        draw = saved.draw_question_plan(order_seed=seed)
        assert len(set(draw["question_order_seeds"].values())) == 1
        first, second = [
            tuple(key for n in draw["order"] for key, name in bank["rows"].items() if name == n)
            for bank in (plan, later)
        ]
        assert first == second
        orders.add(first)
    assert len(orders) == 6
    for bank in (plan, later):
        for key, name in bank["rows"].items():
            idx = saved.question_names.index(name)
            rule, = saved.rule_collection.applicable_rules(idx, before_rule=True)
            assert rule.evaluate({plan["question"] + ".answer": "|1|3|"}) == (key == "2")
            assert rule.evaluate({plan["question"] + ".answer": None})


@pytest.mark.parametrize("change", ["missing_flag", "balanced", "no_count", "bad_order", "another_draw", "reversed", "siblings"])
def test_displayed_slider_needs_a_known_prior_draw(change):
    from tests.surveys.test_qsf_native_randomization import randomizer

    data = repeated_sliders()
    first, second, _, flow = [e["Payload"] for e in data["SurveyElements"]]
    if change == "missing_flag":
        del first["Randomization"]["EvenPresentation"]
    if change == "balanced":
        first["Randomization"]["EvenPresentation"] = True
    if change == "no_count":
        first["Randomization"]["TotalRandSubset"] = ""
    if change == "bad_order":
        first["ChoiceOrder"] = [1, 2, 2]
    if change == "another_draw":
        second["Randomization"] = {"Type": "All"}
    if change == "reversed":
        flow["Flow"].reverse()
    if change == "siblings":
        flow["Flow"] = [randomizer(flow["Flow"], SubSet=1, EvenPresentation=True)]
    report = import_qsf(data, allocation_scope="test")
    assert any(d.feature == "DynamicChoices" for d in report.diagnostics)
    assert not any("displayed" in a for a in report.assignments)
