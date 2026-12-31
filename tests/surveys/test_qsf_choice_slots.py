from copy import deepcopy

import pytest

from edsl import Survey
from edsl.surveys.base import EndOfSurvey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, shuffle

MARKER = "{~Randomized~}"


def authored(selector="SAVR", write_in=False):
    data = instrument([("answer", "follow"), ("last",)])
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionType="MC",
        Selector=selector,
        Choices={
            str(i): {"Display": label}
            for i, label in enumerate(["Red", "Green", "Blue", "Other", "Hidden"], 1)
        },
        ChoiceOrder=[1, 2, 3, 4, 5],
        Randomization={
            "Type": "Advanced",
            "EvenPresentation": False,
            "Advanced": {
                "FixedOrder": {"0": MARKER, "2": "4", "4": MARKER, "5": "1"},
                "RandomizeAll": ["3", "2"],
                "Undisplayed": ["5"],
                "RandomSubSet": [],
            },
        },
    )
    if write_in:
        raw["Choices"]["4"]["TextEntry"] = "true"
    return data


@pytest.mark.parametrize(
    "selector,write_in",
    [("SAVR", False), ("MAVR", False), ("SAVR", True), ("MAVR", True)],
)
def test_native_draw_preserves_source_slots_and_whole_block_shuffle(
    tmp_path, selector, write_in
):
    data = authored(selector, write_in)
    shuffle(data)
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not any(
        d.feature in ("Randomizer", "Randomization") for d in report.diagnostics
    )
    path = tmp_path / "choices.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.options_to_pin == {"answer": ["Other", "Red"]}
    assert survey["answer"].question_options == ["Blue", "Other", "Green", "Red"]
    assert survey.questions_to_randomize == ["answer"]
    observed = {
        tuple(
            survey["answer"]
            .draw(random_seed=i, pin_options=survey.options_to_pin["answer"])
            .question_options
        )
        for i in range(20)
    }
    assert observed == {
        ("Blue", "Other", "Green", "Red"),
        ("Green", "Other", "Blue", "Red"),
    }
    assert survey.question_order["block_order"]
    if write_in:
        assert survey["answer"].other_option_text == "Other"
    if selector == "MAVR":
        assert report.checkboxes["answer"].encode(["Red", "Blue"])["selected"] == [
            "1",
            "3",
        ]


def test_display_condition_uses_choice_id_after_reordering():
    data = authored()
    data["SurveyElements"][1]["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression",
        "inPage": True,
        "0": {
            "Type": "If",
            "0": {
                "Type": "Expression",
                "LogicType": "Question",
                "QuestionID": "QIDanswer",
                "Operator": "Selected",
                "ChoiceLocator": "q://QIDanswer/SelectableChoice/3",
            },
        },
    }
    report = import_qsf(data)
    assert report.in_page_conditions["follow"].option == "Blue"
    assert (
        report.survey.next_question("answer", {"answer": "Blue"}).question_name
        == "follow"
    )
    assert (
        report.survey.next_question("answer", {"answer": "Green"}).question_name
        == "last"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"RandomizeAll": ["3", "3"]},
        {"RandomSubSet": ["2"]},
        {"Undisplayed": ["4"]},
        {"ScaleReversal": ["1", "2"]},
    ],
)
def test_unsupported_advanced_layout_keeps_review_finding(change):
    data = authored()
    data["SurveyElements"][0]["Payload"]["Randomization"]["Advanced"].update(change)
    report = import_qsf(data)
    assert any(
        d.feature == "Randomization" and d.source_id == "QIDanswer"
        for d in report.diagnostics
    )
    assert not report.survey.options_to_pin


@pytest.mark.parametrize("even,expected", [(False, 2), (True, None)])
def test_advanced_subset_of_plain_choices_uses_native_option_sample_size(
    even, expected
):
    data = authored()
    raw = data["SurveyElements"][0]["Payload"]
    raw["Randomization"] = {
        "Type": "Advanced",
        "EvenPresentation": even,
        "Advanced": {
            "FixedOrder": ["{~SubSet~}", "{~SubSet~}"],
            "RandomSubSet": ["4", "3", "1", "2", "5"],
            "TotalRandSubset": "2",
            "RandomizeAll": [],
            "Undisplayed": [],
        },
    }
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey["answer"].option_sample_size == expected
    assert any(d.feature == "Randomization" for d in report.diagnostics) == even


@pytest.mark.parametrize("mode", ["optional", "required"])
@pytest.mark.parametrize("use_code", [True, False])
def test_inline_checkbox_values_roundtrip(tmp_path, mode, use_code):
    from edsl import QuestionCheckBoxWithOther
    from pydantic import ValidationError

    raw = authored("MAVR", True)
    raw["SurveyElements"][0]["Payload"]["Choices"]["4"]["TextEntryForceResponse"] = (
        mode == "required"
    )
    report = import_qsf(raw)
    path = tmp_path / "survey.ep"
    report.survey.git.save(path)
    question = Survey.git.load(path, sync_coop=False)["answer"]
    assert question.inline_other == mode
    q = QuestionCheckBoxWithOther(
        **{**question.data, "use_code": use_code, "exclusive_options": ["Other"]}
    )
    model = q.create_response_model()
    bare = q.question_options.index("Other") if use_code else "Other"
    ordinary = 0 if use_code else "Blue"
    typed = "Other: Red"
    assert model(answer=[typed]).answer == [typed]
    assert report.checkboxes["answer"].encode([typed]) == {
        "selected": ["4"],
        "write_ins": {"4": "Red"},
    }
    if mode == "optional":
        assert model(answer=[bare]).answer == [bare]
        assert report.checkboxes["answer"].encode(["Other"]) == {
            "selected": ["4"],
            "write_ins": {},
        }
    else:
        with pytest.raises(ValidationError):
            model(answer=[bare])
    for invalid in (
        [bare, typed],
        [typed, "Other: Blue"],
        [typed, ordinary],
        ["Other:  "],
    ):
        with pytest.raises(ValidationError):
            model(answer=invalid)


def subset_source(*, balanced=True, count=1):
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = authored()
    elements = data["SurveyElements"]
    elements[0]["Payload"]["Randomization"] = {
        "Type": "Advanced",
        "EvenPresentation": balanced,
        "Advanced": {
            "FixedOrder": ["{~SubSet~}"] * count,
            "RandomSubSet": ["1", "3", "4"],
            "Undisplayed": ["2", "5"],
            "TotalRandSubset": count,
        },
    }
    flow = elements[-1]["Payload"]["Flow"]
    flow[1] = branch("QIDanswer", "3", [flow[1]], "FL_blue")
    return data


@pytest.mark.parametrize("count", [1, 2])
def test_balanced_subset_pipes_the_saved_choice_ids_without_renumbering(tmp_path, count):
    data = subset_source(count=count)
    report = import_qsf(data, allocation_scope="test")
    assert not any(d.feature in ("BranchLogic", "Randomization") for d in report.diagnostics)
    plan, = report.assignments
    assert plan["kind"] == "balanced_choice_subset"
    assert plan["alternatives"] == {"1": "Red", "3": "Blue", "4": "Other"}
    path = tmp_path / "options.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.get_question_group("answer") == survey.get_question_group("follow")
    assert survey.get_question_group(plan["question"]) != survey.get_question_group("answer")
    selected = "3" if count == 1 else "|3|1|"
    shown = survey["answer"].render({plan["question"]: {"answer": selected}})
    assert shown.question_options == ["Blue", "Red"][:count]
    assert survey.next_question("follow", {"answer": "Blue"}).question_name == "last"
    assert survey.next_question("follow", {"answer": "Red"}) == EndOfSurvey


def test_uniform_subset_excludes_hidden_options_even_for_a_single_candidate():
    data = subset_source(balanced=False)
    layout = data["SurveyElements"][0]["Payload"]["Randomization"]["Advanced"]
    layout.update(RandomSubSet=["3"], Undisplayed=["1", "2", "4", "5"])
    report = import_qsf(data)
    assert not any(d.feature in ("BranchLogic", "Randomization") for d in report.diagnostics)
    assert report.survey["answer"].question_options == ["Blue"]
    assert report.survey.next_question("follow", {"answer": "Blue"}).question_name == "last"


@pytest.mark.parametrize("case", ["scope", "overlap", "missing", "write_in", "count"])
def test_unproven_choice_subset_retains_review(case):
    data = subset_source()
    raw = data["SurveyElements"][0]["Payload"]
    layout = raw["Randomization"]["Advanced"]
    if case == "overlap":
        layout["Undisplayed"] = ["3", "5"]
    elif case == "missing":
        layout["Undisplayed"] = ["5"]
    elif case == "write_in":
        raw["Choices"]["1"]["TextEntry"] = "true"
    elif case == "count":
        layout["TotalRandSubset"] = 2
    report = import_qsf(data, allocation_scope=None if case == "scope" else "test")
    assert any(d.feature == "Randomization" for d in report.diagnostics)
    assert not report.assignments


def test_balanced_answers_use_stable_source_ids_on_retry(tmp_path):
    from collections import Counter
    from tests.surveys.test_qsf_balanced_allocation import run

    data = subset_source()
    label = """Bob's "Tea" offer"""
    data["SurveyElements"][0]["Payload"]["Choices"]["3"]["Display"] = label
    report = import_qsf(data, allocation_scope="test")
    gate = report.assignments[0]["question"]
    survey = report.survey
    survey.add_stop_rule(gate, f"{{{{ {gate}.answer }}}} != ''")
    path = tmp_path / "retry.ep"
    survey.git.save(path)
    saved = Survey.git.load(path, sync_coop=False)
    ids = [f"R{i}" for i in range(6)]
    first = [row.answer[gate] for row in run(saved, ids)]
    assert Counter(first) == {"1": 2, "3": 2, "4": 2}
    assert [row.answer[gate] for row in run(saved, ids)] == first
    for cid in first:
        actual = saved["answer"].render({gate: {"answer": cid}})
        assert actual.question_options == [{"1": "Red", "3": label, "4": "Other"}[cid]]


@pytest.mark.parametrize("mode", ["All", "None"])
@pytest.mark.parametrize("selector", ["SAVR", "MAVR"])
def test_inactive_reversal_checkbox_preserves_mode_and_block_shuffle(mode, selector):
    data = authored(selector)
    shuffle(data)
    data["SurveyElements"][0]["Payload"]["Randomization"] = {
        "Type": mode, "ConsistentScaleReversal": True, "Advanced": None,
    }
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not any(d.feature in ("Randomization", "Randomizer") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert ("answer" in survey.questions_to_randomize) == (mode == "All")
    assert {
        tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(12)
    } == {("answer", "follow", "last"), ("last", "answer", "follow")}


def test_empty_reversal_pool_keeps_balanced_subset_and_source_ids():
    data = subset_source(count=2)
    policy = data["SurveyElements"][0]["Payload"]["Randomization"]
    policy["ConsistentScaleReversal"] = True
    policy["Advanced"]["ScaleReversal"] = []
    report = import_qsf(data, allocation_scope="test")
    plan, = report.assignments
    assert plan["kind"] == "balanced_choice_subset"
    survey = Survey.from_dict(report.survey.to_dict())
    context = {plan["question"]: {"answer": "|3|1|"}}
    assert survey["answer"].render(context).question_options == ["Blue", "Red"]


@pytest.mark.parametrize("policy", [
    {"Type": "ScaleReversal", "Unknown": True},
    {"Type": "All", "Advanced": {"ScaleReversal": ["1", "2"]}},
    {"Type": "Advanced", "Advanced": {"FixedOrder": ["1"], "ScaleReversal": ["1"]}},
    {"Type": "All", "Unknown": True},
])
def test_active_or_unknown_order_policy_still_blocks_outer_draw(policy):
    data = authored()
    shuffle(data)
    data["SurveyElements"][0]["Payload"]["Randomization"] = {
        **policy, "ConsistentScaleReversal": True,
    }
    assert {"Randomizer", "Randomization"} <= {d.feature for d in import_qsf(data).diagnostics}


@pytest.mark.parametrize("pin", [False, True])
def test_shared_choice_reversal_survives_outer_draw(pin):
    from edsl.surveys.option_draw import present_scale
    data = authored()
    shuffle(data)
    raw = data["SurveyElements"][0]["Payload"]
    raw["Randomization"] = {"Type": "ScaleReversal", "ConsistentScaleReversal": True}
    if pin:
        raw["Randomization"].update(Type="Advanced", Advanced={
            "ScaleReversal": ["1", "2", "3"], "FixedOrder": ["{~ScaleReversal~}"] * 3 + ["4", "5"],
        })
    result = import_qsf(data)
    assert not any(d.feature in ("Randomization", "Randomizer") for d in result.diagnostics)
    survey = Survey.from_dict(result.survey.to_dict())
    assert survey.scale_direction_randomization["method"] == "shared_forward_reverse"
    assert survey.scale_direction_randomization["questions"] == ["answer"]
    options = survey["answer"].question_options
    reversed_options = present_scale(options, "reverse", survey.options_to_pin.get("answer", []))
    assert reversed_options == (options[2::-1] + options[3:] if pin else options[::-1])


def test_all_choices_with_even_presentation_preserves_both_shuffles():
    data = authored()
    shuffle(data)
    data["SurveyElements"][0]["Payload"]["Randomization"] = {
        "Type": "All", "EvenPresentation": True, "ConsistentScaleReversal": True,
    }
    report = import_qsf(data)
    survey = Survey.from_dict(report.as_survey(strict=True).to_dict())
    assert survey.questions_to_randomize == ["answer"]
    orders = {tuple(survey["answer"].draw(random_seed=i).question_options) for i in range(16)}
    assert len(orders) > 1
    assert all(set(row) == {"Red", "Green", "Blue", "Other", "Hidden"} for row in orders)
    assert {tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(16)} == {
        ("answer", "follow", "last"), ("last", "answer", "follow"),
    }


@pytest.mark.parametrize("kind, selector", [("TE", "SL"), ("DB", "TB")])
def test_legacy_all_with_no_choices_has_no_effect_on_outer_draw(kind, selector):
    data = instrument([("intro",), ("end",)])
    shuffle(data)
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(QuestionType=kind, Selector=selector, Randomization="All")
    assert not any(d.feature in ("Randomizer", "Randomization") for d in import_qsf(data).diagnostics)
    raw["Choices"] = {"2": {"Display": "Keep for review"}}
    assert any(d.feature == "Randomization" for d in import_qsf(data).diagnostics)


def retired_slots(selector="SAVR"):
    data = authored(selector, write_in=True)
    raw = data["SurveyElements"][0]["Payload"]
    raw["NextChoiceId"] = 9
    raw["Randomization"]["Advanced"] = {
        "FixedOrder": ["7", "1", MARKER, MARKER, MARKER, "4", "5"],
        "RandomizeAll": ["3", "8", "2"],
        "Undisplayed": [],
    }
    return data, raw


@pytest.mark.parametrize("selector", ["SAVR", "MAVR"])
def test_retired_choices_leave_live_pins_and_write_ins_in_order(selector):
    data, raw = retired_slots(selector)
    shuffle(data)
    original = deepcopy(data)
    report = import_qsf(data)
    assert original == data
    assert not any(d.feature in ("Randomizer", "Randomization") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.options_to_pin["answer"] == ["Red", "Other", "Hidden"]
    assert survey["answer"].other_option_text == "Other"
    assert {
        tuple(survey["answer"].draw(
            random_seed=i, pin_options=survey.options_to_pin["answer"]
        ).question_options)
        for i in range(16)
    } == {
        ("Red", "Green", "Blue", "Other", "Hidden"),
        ("Red", "Blue", "Green", "Other", "Hidden"),
    }
    if selector == "MAVR":
        assert report.checkboxes["answer"].encode(["Blue"])["selected"] == ["3"]
    assert survey.question_order["block_order"]


@pytest.mark.parametrize("case", ["no_counter", "future", "split", "duplicate", "missing", "extra", "incomplete"])
def test_ambiguous_retired_choice_layout_requires_review(case):
    data, raw = retired_slots()
    layout = raw["Randomization"]["Advanced"]
    if case == "no_counter":
        del raw["NextChoiceId"]
    elif case == "future":
        raw["NextChoiceId"] = 8
    elif case == "split":
        layout["FixedOrder"] = ["7", MARKER, "1", MARKER, MARKER, "4", "5"]
    elif case == "duplicate":
        layout["FixedOrder"][0] = "8"
    elif case == "missing":
        layout["RandomizeAll"][0] = "6"
    elif case == "extra":
        raw["Choices"]["8"] = {"Display": "Actually present"}
    else:
        raw["ChoiceOrder"].pop()
    report = import_qsf(data)
    assert any(d.feature == "Randomization" for d in report.diagnostics)
    assert not report.survey.options_to_pin


def appended_source(selector="SAVR"):
    data = authored(selector, write_in=True)
    raw = data["SurveyElements"][0]["Payload"]
    raw["ChoiceOrder"] = [1, 2, 4, 3, 5, "6"]
    raw["NextChoiceId"] = 7
    raw["Choices"]["5"] = {"Display": "Neither"}
    raw["Choices"]["6"] = {"Display": "Decline"}
    raw["Randomization"]["Advanced"] = {
        "FixedOrder": [MARKER, MARKER, "3", "4"],
        "RandomizeAll": ["1", "2"], "Undisplayed": [],
    }
    return data, raw


@pytest.mark.parametrize("selector", ["SAVR", "MAVR"])
def test_appended_choices_stay_fixed_after_explicit_pins(selector):
    data, raw = appended_source(selector)
    original = deepcopy(data)
    report = import_qsf(data)
    assert not any(d.feature == "Randomization" for d in report.diagnostics)
    assert original == data
    survey = Survey.from_dict(report.survey.to_dict())
    pins = survey.options_to_pin["answer"]
    assert pins == ["Blue", "Other", "Neither", "Decline"]
    assert survey["answer"].other_option_text == "Other"
    assert {
        tuple(survey["answer"].draw(random_seed=i, pin_options=pins).question_options)
        for i in range(20)
    } == {(*pool, *pins) for pool in [("Red", "Green"), ("Green", "Red")]}
    if selector == "MAVR":
        assert report.checkboxes["answer"].encode(["Decline"])["selected"] == ["6"]


@pytest.mark.parametrize("case", ["middle", "duplicate", "counter", "missing", "hidden", "older"])
def test_ambiguous_pin_extension_stays_unresolved(case):
    data, raw = appended_source()
    layout = raw["Randomization"]["Advanced"]
    if case == "middle":
        raw["ChoiceOrder"] = [1, 2, 5, 3, 4, 6]
    elif case == "duplicate":
        layout["FixedOrder"][-1] = "3"
    elif case == "counter":
        raw["NextChoiceId"] = 6
    elif case == "missing":
        raw["ChoiceOrder"].pop()
    elif case == "hidden":
        layout["Undisplayed"] = ["5"]
    else:
        raw["ChoiceOrder"] = [1, 2, 4, 6, 3, 5]
        layout["FixedOrder"][2] = "6"
    report = import_qsf(data)
    assert any(d.feature == "Randomization" for d in report.diagnostics)
    assert not report.survey.options_to_pin


def test_cli_lists_inferred_pins_by_source_id(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    source = tmp_path / "choice.qsf"
    source.write_text(json.dumps(appended_source()[0]))
    path = tmp_path / "choice.ep"
    runner = CliRunner()
    receipt = runner.invoke(app, ["surveys", "import-qsf", str(source), "--output", str(path)])
    assert receipt.exit_code == 0, receipt.output
    assert json.loads(receipt.output)["data"]["appended_choices"] == [
        dict(kind="appended_choices", source_id="QIDanswer", target="answer", fixed_ids=["5", "6"])
    ]
    saved = runner.invoke(app, ["surveys", "show", str(path)])
    assert saved.exit_code == 0, saved.output
    assert json.loads(saved.output)["data"]["options_to_pin"]["answer"][-2:] == ["Neither", "Decline"]


@pytest.mark.parametrize("selector", ["SAVR", "MAVR"])
def test_new_choice_at_boundary_before_fixed_suffix(selector):
    data, raw = appended_source(selector)
    raw["ChoiceOrder"] = [1, 2, "5", "6", 3, 4]
    report = import_qsf(data)
    assert not any(d.feature == "Randomization" for d in report.diagnostics)
    plan, = [a for a in report.assignments if a.get("kind") == "appended_choices"]
    assert plan["fixed_ids"] == ["5", "6"] and plan["before_fixed_id"] == "3"
    survey = Survey.from_dict(report.survey.to_dict())
    pins = survey.options_to_pin["answer"]
    assert pins == ["Neither", "Decline", "Blue", "Other"]
    assert {tuple(survey["answer"].draw(random_seed=i, pin_options=pins).question_options)
            for i in range(20)} == {("Green", "Red", *pins), ("Red", "Green", *pins)}
    if selector == "MAVR":
        assert report.checkboxes["answer"].encode(["Neither"])["selected"] == ["5"]


@pytest.mark.parametrize("case", ["no_counter", "future", "reordered_pool", "reordered_pins", "split"])
def test_ambiguous_boundary_choices_stay_in_review(case):
    data, raw = appended_source()
    raw["ChoiceOrder"] = [1, 2, 5, 6, 3, 4]
    if case == "no_counter":
        del raw["NextChoiceId"]
    elif case == "future":
        raw["NextChoiceId"] = 6
    elif case == "reordered_pool":
        raw["ChoiceOrder"][:2] = [2, 1]
    elif case == "reordered_pins":
        raw["ChoiceOrder"][-2:] = [4, 3]
    else:
        raw["Randomization"]["Advanced"]["FixedOrder"] = [MARKER, "3", MARKER, "4"]
    report = import_qsf(data)
    assert any(d.feature == "Randomization" for d in report.diagnostics)
    assert not report.survey.options_to_pin


@pytest.mark.parametrize("selector", ["SAVR", "MAVR"])
@pytest.mark.parametrize("several", [False, True])
def test_full_shuffle_moves_write_ins_with_their_options(selector, several):
    data = authored(selector, write_in=True)
    shuffle(data)
    raw = data["SurveyElements"][0]["Payload"]
    raw["Randomization"] = {"Type": "All", "Advanced": None, "TotalRandSubset": ""}
    if several:
        raw["Choices"]["2"].update(TextEntry="true", TextEntryForceResponse="true")
    report = import_qsf(data)
    assert not any(d.feature in ("Randomization", "Randomizer") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.questions_to_randomize == ["answer"]
    assert not survey.options_to_pin
    q = survey["answer"]
    orders = set()
    for i in range(30):
        drawn = q.draw(random_seed=i)
        assert sorted(drawn.question_options) == sorted(q.question_options)
        assert drawn.other_option_text == q.other_option_text
        if several:
            assert drawn.write_in_options == {"Other": "optional", "Green": "required"}
        elif selector == "MAVR":
            assert drawn.inline_other == "optional"
        orders.add(drawn.question_options.index("Other"))
    assert len(orders) == len(q.question_options)
    assert len({tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(16)}) == 2


@pytest.mark.parametrize("case", ["incomplete", "conditional", "numeric", "subset", "group"])
def test_incomplete_write_in_shuffle_stays_under_review(case):
    data = authored(write_in=True)
    raw = data["SurveyElements"][0]["Payload"]
    raw["Randomization"] = {"Type": "All"}
    if case == "incomplete":
        raw["ChoiceOrder"].pop()
    elif case == "conditional":
        raw["Choices"]["4"]["DisplayLogic"] = {"Type": "Unknown"}
    elif case == "numeric":
        raw["Choices"]["4"]["TextEntryValidation"] = "ValidNumber"
    elif case == "subset":
        raw["Randomization"]["TotalRandSubset"] = 2
    else:
        raw["ChoiceGroups"] = {"cg_1": ["3", "4"]}
    report = import_qsf(data)
    assert any(d.feature == "Randomization" for d in report.diagnostics)
    assert not report.survey.questions_to_randomize


@pytest.mark.parametrize("full", [True, False])
def test_cli_identifies_movable_and_pinned_write_ins(tmp_path, full):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    data = authored(write_in=True)
    if full:
        data["SurveyElements"][0]["Payload"]["Randomization"] = {"Type": "All"}
    path = tmp_path / "write.qsf"
    path.write_text(json.dumps(data))
    run = CliRunner().invoke(app, ["surveys", "import-qsf", str(path), "--output", str(tmp_path / "write.ep")])
    assert run.exit_code == 0, run.output
    assert json.loads(run.output)["data"]["shuffled_write_ins"] == {
        "answer": {"fields": {"Other": "optional"}, "pinned": [] if full else ["Other"]}
    }
