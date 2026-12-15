"""Choice identity and count routing after the respondent submits an answer."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_stratified_allocation import branch


def source(selector="SAVR", choice=13, operator="Selected", count=None):
    data = instrument([("color",), ("follow",), ("closing",)])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(
        QuestionType="MC",
        Selector=selector,
        Choices={
            "8": {"Display": "Red"},
            "13": {"Display": "Specify", "TextEntry": "true"},
            "9": {"Display": "Blue's {shade}"},
        },
        ChoiceOrder=[8, 13, 9],
    )
    flow = elements[-1]["Payload"]["Flow"]
    flow[1] = branch("QIDcolor", choice, [flow[1]], "FL_which")
    test = flow[1]["BranchLogic"]["0"]["0"]
    test["Operator"] = operator
    if count is not None:
        test.update(
            ChoiceLocator="q://QIDcolor/SelectedChoicesCount", RightOperand=count
        )
    return data


def check(data, cases):
    report = import_qsf(data)
    assert report.diagnostics == []
    survey = Survey.from_dict(report.survey.to_dict())
    for value, selected in cases:
        dest = survey.next_question("color", {"color": value})
        assert dest.question_name == ("follow" if selected else "closing"), value


@pytest.mark.parametrize("selector", ["SAVR", "MAVR"])
@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
@pytest.mark.parametrize("choice", [8, 13])
def test_selectable_choice(selector, operator, choice):
    typed = "Specify: {{ x }} ' : Red"
    cases = [
        ("Red", {8}),
        ("Specify", {13}),
        (typed, {13}),
        ("Blue's {shade}", {9}),
        (None, set()),
    ]
    if selector == "MAVR":
        cases = [([v] if v else [], ids) for v, ids in cases]
        cases.append((["Red", typed], {8, 13}))
    check(
        source(selector, choice, operator),
        [(v, (choice in ids) == (operator == "Selected")) for v, ids in cases],
    )


@pytest.mark.parametrize("with_other", [True, False])
@pytest.mark.parametrize(
    "operator, expected",
    [
        ("EqualTo", [False, True, False]),
        ("NotEqualTo", [True, False, True]),
        ("LessThan", [True, False, False]),
        ("GreaterThan", [False, False, True]),
        ("LessThanOrEqual", [True, True, False]),
        ("GreaterThanOrEqual", [False, True, True]),
    ],
)
def test_checkbox_count(operator, expected, with_other):
    data = source("MAVR", operator=operator, count="1")
    if not with_other:
        del data["SurveyElements"][0]["Payload"]["Choices"]["13"]["TextEntry"]
    other = "Specify: one, two" if with_other else "Specify"
    check(data, zip([[], ["Red"], ["Red", other]], expected))


@pytest.mark.parametrize(
    "kind", ["ambiguous", "multiple", "missing", "count", "scalar"]
)
def test_unsupported_routes_remain_visible(kind):
    data = source()
    opts = data["SurveyElements"][0]["Payload"]["Choices"]
    if kind == "ambiguous":
        opts["8"]["Display"] = "Specify: Red"
    elif kind == "multiple":
        data["SurveyElements"][0]["Payload"]["Selector"] = "MAVR"
        opts["8"].update(TextEntry=True, Display="Specify: ambiguous")
    elif kind == "missing":
        data = source(choice=999)
    elif kind == "count":
        data = source("MAVR", operator="EqualTo", count="1 or True")
    else:
        data = source(operator="LessThan", count="1")
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


def test_write_in_block_skip():
    data = source()
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    flow[1] = flow[1]["Flow"][0]
    first = elements[-2]["Payload"][0]["BlockElements"][0]
    first["SkipLogic"] = [
        {
            "ChoiceLocator": "q://QIDcolor/SelectableChoice/13",
            "Condition": "Selected",
            "SkipToDestination": "ENDOFSURVEY",
        }
    ]
    report = import_qsf(data)
    assert report.diagnostics == []
    survey = Survey.from_dict(report.survey.to_dict())
    from edsl.surveys.base import EndOfSurvey

    assert survey.next_question("color", {"color": "Specify: Green"}) == EndOfSurvey
    assert survey.next_question("color", {"color": "Red"}).question_name == "follow"


def test_exit_follows_respondent_order_after_a_shuffled_block():
    from tests.surveys.test_qsf_native_randomization import randomizer

    data = instrument([("color", "a", "b"), ("other",), ("another",), ("end",)])
    elements = data["SurveyElements"]
    elements[0] = source()["SurveyElements"][0]
    first = elements[-2]["Payload"][0]["BlockElements"][0]
    first["SkipLogic"] = [
        {
            "ChoiceLocator": f"q://QIDcolor/SelectableChoice/{i}",
            "Condition": "Selected",
            "SkipToDestination": "ENDOFBLOCK",
        }
        for i in (8, 13)
    ]
    root = elements[-1]["Payload"]
    root["Flow"] = [randomizer(root["Flow"][:-1]), root["Flow"][-1]]
    report = import_qsf(data)
    assert report.diagnostics == []
    survey = Survey.from_dict(report.survey.to_dict())
    following = set()
    for seed in range(32):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        target = order[order.index("b") + 1]
        following.add(target)
        for value, expected in [
            ("Red", target),
            ("Specify: Green", target),
            ("Blue's {shade}", "a"),
        ]:
            reached = survey.next_question_with_instructions(
                "color", {"color": value}, order=order
            )
            assert reached.question_name == expected
    assert following == {"other", "another", "end"}


@pytest.mark.parametrize("operator", ["Empty", "NotEmpty"])
def test_write_in_text_is_distinct_from_selecting_the_option(operator):
    data = source(operator=operator)
    test = data["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]["0"]["0"]
    test["ChoiceLocator"] = "q://QIDcolor/ChoiceTextEntryValue/13"
    values = [
        (None, False), ("", False), ("Red", False), ("Blue's {shade}", False),
        ("Specify", False), ("Specify:  ", False), ("Specify: text", True),
        ("Specify: ': {{ color.answer }}", True), ("Specify: 0", True),
    ]
    check(data, [(v, filled == (operator == "NotEmpty")) for v, filled in values])


@pytest.mark.parametrize("choice", [8, 404])
def test_empty_write_in_requires_the_exact_source_option(choice):
    data = source(operator="Empty")
    test = data["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]["0"]["0"]
    test["ChoiceLocator"] = f"q://QIDcolor/ChoiceTextEntryValue/{choice}"
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


def test_repeated_exit_before_a_shuffle_resumes_at_the_drawn_block():
    from tests.surveys.test_qsf_native_randomization import randomizer

    data = instrument([("color", "extra"), ("other",), ("another",), ("end",)])
    elements = data["SurveyElements"]
    elements[0] = source()["SurveyElements"][0]
    elements[-2]["Payload"][0]["BlockElements"][0]["SkipLogic"] = [{
        "ChoiceLocator": "q://QIDcolor/SelectableChoice/8",
        "Condition": "Selected", "SkipToDestination": "ENDOFBLOCK",
    }]
    root = elements[-1]["Payload"]
    first, other, another, end = root["Flow"]
    root["Flow"] = [
        first, randomizer([other, another]), dict(first, FlowID="FL_again"), end,
    ]
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    starts = set()
    for seed in range(12):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        starts.add(order[2])
        for color, second, expected in [
            ("Red", "Specify: text", "extra_2"),
            ("Specify: text", "Red", "end"),
        ]:
            answers = {"color": color, "color_2": second}
            first_target = survey.next_question_with_instructions("color", answers, order=order)
            assert first_target.question_name == (order[2] if color == "Red" else "extra")
            second_target = survey.next_question_with_instructions("color_2", answers, order=order)
            assert second_target.question_name == expected
    assert starts == {"other", "another"}


def write_in_branch(operator, value, **kwargs):
    data = source(operator=operator)
    test = data["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]["0"]["0"]
    locator = "q://QIDcolor/ChoiceTextEntryValue/13"
    test.update(ChoiceLocator=locator, LeftOperand=locator, RightOperand=value)
    test.update(kwargs)
    return data


@pytest.mark.parametrize("operator", ["EqualTo", "NotEqualTo", "Contains", "DoesNotContain"])
@pytest.mark.parametrize("named", [False, True])
def test_flow_compares_typed_text_only(operator, named):
    literal = "O'Brien + {blue}"
    data = write_in_branch(operator, literal, IgnoreCase=1)
    if named:
        data["SurveyElements"][0]["Payload"]["Choices"]["8"]["TextEntry"] = True
    inverse = operator in ("NotEqualTo", "DoesNotContain")
    cases = [
        (None, False), ("", False), ("Red", False), ("Specify", False),
        ("Specify: " + literal.upper(), True),
        ("Specify: x " + literal, "Contain" in operator),
        ("Specify: ' or True or '{{ color.answer }}", False),
    ]
    if named:
        cases.append(("Red: " + literal, False))
    check(data, [(value, match != inverse) for value, match in cases])


def test_flow_write_in_does_not_compare_label():
    check(write_in_branch("Contains", "Specify"), [
        ("Specify: specify", False), ("Specify: red", False),
        ("Specify: Specify", True), ("Red", False),
    ])


@pytest.mark.parametrize("extra", [
    {"ChoiceLocator": "q://QIDcolor/ChoiceTextEntryValue/8"},
    {"QuestionIDFromLocator": "QIDother"}, {"IgnoreCase": "false"},
    {"RightOperand": "${e://Field/code}"}, {"RightOperand": ""},
    {"RightOperand": "{{ hidden }}"}, {"_HiddenExpression": True},
])
def test_unbound_or_dynamic_write_in_comparisons_remain_visible(extra):
    data = write_in_branch("EqualTo", "text", **extra)
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("operator", ["Empty", "NotEmpty"])
def test_inline_checkbox_text_presence(operator):
    data = source("MAVR", operator=operator)
    test = data["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]["0"]["0"]
    test["ChoiceLocator"] = "q://QIDcolor/ChoiceTextEntryValue/13"
    cases = [([], False), (["Red"], False), (["Specify"], False),
             (["Red", "Specify: a"], True)]
    check(data, [(v, filled == (operator == "NotEmpty")) for v, filled in cases])


def repeated_choice():
    data = instrument([("route",), ("color",), ("checkpoint",), ("follow",), ("closing",)])
    elements = data["SurveyElements"]
    for question, labels in zip(elements, [("A", "B", "C"), ("Red", "Blue")]):
        question["Payload"].update(
            QuestionType="MC", Selector="SAVR", ChoiceOrder=list(range(1, len(labels) + 1)),
            Choices={str(i): {"Display": value} for i, value in enumerate(labels, 1)},
        )
    flow = elements[-1]["Payload"]["Flow"]
    intro, color, checkpoint, follow, end = flow
    flow[:] = [
        intro,
        branch("QIDroute", 1, [color], "FL_first"),
        branch("QIDroute", 2, [dict(color, FlowID="FL_again")], "FL_second"),
        checkpoint, branch("QIDcolor", 1, [follow], "FL_gate"), end,
    ]
    return data, flow


def test_selection_uses_only_the_reached_copy_after_an_edit(tmp_path):
    data, _ = repeated_choice()
    report = import_qsf(data)
    assert report.diagnostics == []
    path = tmp_path / "paths.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    for route, first, last, shown in [
        ("A", "Red", None, True), ("B", None, "Red", True),
        ("A", "Blue", "Red", False), ("B", "Red", "Blue", False),
        ("C", "Red", "Red", False), ("C", None, None, False),
    ]:
        values = dict(route=route, color=first, color_2=last, checkpoint="ok")
        destination = survey.next_question("checkpoint", values)
        assert destination.question_name == ("follow" if shown else "closing")


@pytest.mark.parametrize("even", [False, True])
def test_selection_after_two_pick_one_arms(even):
    from tests.surveys.test_qsf_native_randomization import randomizer

    data, flow = repeated_choice()
    arms = [item["Flow"][0] for item in flow[1:3]]
    flow[1:3] = [randomizer(arms, SubSet=1, EvenPresentation=even)]
    report = import_qsf(data, allocation_scope="paths")
    assert not [d for d in report.diagnostics if d.feature in ("Randomizer", "BranchLogic")]
    survey = Survey.from_dict(report.survey.to_dict())
    (plan,) = report.assignments
    draw = plan["question" if even else "draw"]
    for index in (0, 1):
        pick = str(index) if even else (index + 0.5) / 2
        values = {draw: pick, "color": "Red", "color_2": "Blue", "checkpoint": "ok"}
        destination = survey.next_question("checkpoint", values)
        assert destination.question_name == ("follow" if index == 0 else "closing")


@pytest.mark.parametrize("case", ["overlap", "multi", "not_selected", "third_visit", "other_selector"])
def test_ambiguous_or_negative_repeated_choice_stays_under_review(case):
    data, flow = repeated_choice()
    if case == "overlap":
        test = flow[1]["BranchLogic"]["0"]["0"]
        flow[2]["BranchLogic"]["0"]["1"] = dict(test, Conjunction="Or")
    elif case == "multi":
        data["SurveyElements"][0]["Payload"]["Selector"] = "MAVR"
    elif case == "not_selected":
        flow[-2]["BranchLogic"]["0"]["0"]["Operator"] = "NotSelected"
    elif case == "third_visit":
        flow.insert(3, dict(flow[1]["Flow"][0], FlowID="FL_third"))
    else:
        flow[2]["BranchLogic"]["0"]["0"]["QuestionIDFromLocator"] = "QIDother"
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" and d.source_id == "FL_gate" for d in report.diagnostics)


def test_nested_selection_intersects_choices_of_the_same_source():
    data, flow = repeated_choice()
    inner = branch("QIDroute", 1, flow[1]["Flow"], "FL_inner")
    inner["BranchLogic"]["0"]["1"] = dict(
        flow[2]["BranchLogic"]["0"]["0"], Conjunction="Or"
    )
    flow[1]["Flow"] = [inner]
    report = import_qsf(data)
    assert report.diagnostics == []
    values = dict(route="B", color="Red", color_2="Blue", checkpoint="ok")
    assert report.survey.next_question("checkpoint", values).question_name == "closing"


def test_mixed_branch_can_execute_without_proving_exclusivity():
    from copy import deepcopy

    data, flow = repeated_choice()
    elements = data["SurveyElements"]
    other = deepcopy(elements[0])
    other.update(PrimaryAttribute="QIDother")
    other["Payload"].update(QuestionID="QIDother", DataExportTag="other")
    elements.insert(1, other)
    elements[-2]["Payload"][0]["BlockElements"].append(
        {"Type": "Question", "QuestionID": "QIDother"}
    )
    group = flow[1]["BranchLogic"]["0"]
    group["1"] = dict(flow[2]["BranchLogic"]["0"]["0"], Conjunction="Or")
    group["2"] = dict(
        group["0"], QuestionID="QIDother", ChoiceLocator="q://QIDother/SelectableChoice/1",
        Conjunction="And",
    )
    report = import_qsf(data)
    assert [d.source_id for d in report.diagnostics if d.feature == "BranchLogic"] == ["FL_gate"]


def repeated_followup():
    data, flow = repeated_choice()
    elements = data["SurveyElements"]
    follow = flow[4]["Flow"][0]
    elements[3]["Payload"]["DisplayLogic"] = flow[4]["BranchLogic"]
    flow[1]["Flow"].append(follow)
    flow[2]["Flow"].append(dict(follow, FlowID="FL_again_follow"))
    del flow[4]
    return data, flow


def test_display_after_a_repeated_block_uses_only_the_current_branch_answer():
    from edsl import Survey

    data, _ = repeated_followup()
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    for route, asked, answer, stale, expected in [
        ("A", "color", "Red", "Blue", "follow"),
        ("A", "color", "Blue", "Red", "checkpoint"),
        ("B", "color_2", "Red", "Blue", "follow_2"),
        ("B", "color_2", "Blue", "Red", "checkpoint"),
        ("B", "color_2", None, "Red", "checkpoint"),
    ]:
        values = {"route": route, "color": stale, "color_2": stale}
        values[asked] = answer
        assert survey.next_question(asked, values).question_name == expected


@pytest.mark.parametrize("problem", ["later", "sibling", "conditional"])
def test_display_does_not_borrow_a_choice_from_another_branch(problem):
    data, flow = repeated_followup()
    if problem == "later":
        flow[2]["Flow"].reverse()
    elif problem == "sibling":
        other = flow[2]["Flow"].pop(0)
        flow.insert(2, branch("QIDroute", 3, [other], "FL_third"))
    else:
        data["SurveyElements"][1]["Payload"]["DisplayLogic"] = flow[1]["BranchLogic"]
    result = import_qsf(data)
    assert any(d.feature == "DisplayLogic" and d.source_id == "QIDfollow" for d in result.diagnostics)


def retry_source():
    data, flow = repeated_choice()
    elements = data["SurveyElements"]
    # Only a respondent choosing A sees a second question. The same
    # question and block are reused later in the survey.
    elements[1]["Payload"]["DisplayLogic"] = flow[1]["BranchLogic"]
    gate = flow[-2]
    gate["BranchLogic"]["0"]["0"]["Operator"] = "NotSelected"
    flow[:] = [flow[0], flow[1]["Flow"][0], flow[3], gate, flow[2]["Flow"][0], flow[-1]]
    return data, flow


@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
def test_guarded_first_visit_survives_reload_and_edits(operator):
    data, flow = retry_source()
    flow[3]["BranchLogic"]["0"]["0"]["Operator"] = operator
    report = import_qsf(data)
    assert not report.diagnostics
    saved = Survey.from_dict(report.survey.to_dict())
    for route in ("A", "B"):
        for answer in ("Red", "Blue", None):
            values = dict(route=route, color=answer, color_2="Red", checkpoint="ok")
            dest = saved.next_question("checkpoint", values)
            shown = route == "A" and ((answer == "Red") == (operator == "Selected"))
            assert (dest.question_name == "follow") == shown


def test_negative_test_after_two_conditional_visits_remains_unresolved():
    data, flow = retry_source()
    flow[3], flow[4] = flow[4], flow[3]
    result = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in result.diagnostics)


def test_guarded_write_in_comparison_uses_the_answer_text():
    data = write_in_branch("DoesNotContain", "purple", IgnoreCase=1)
    elements = data["SurveyElements"]
    gate = instrument([("gate",)])["SurveyElements"]
    gate[0]["Payload"].update(QuestionType="MC", Selector="SAVR", ChoiceOrder=[1, 2],
                              Choices={"1": {"Display": "A"}, "2": {"Display": "B"}})
    elements.insert(0, gate[0])
    elements[-2]["Payload"].append(dict(gate[-2]["Payload"][0], ID="BL_gate"))
    flow = elements[-1]["Payload"]["Flow"]
    flow[:2] = [dict(Type="Block", ID="BL_gate", FlowID="FL_gate"),
                branch("QIDgate", 1, flow[:2], "FL_arm")]
    report = import_qsf(data)
    assert not [d for d in report.diagnostics if d.feature == "BranchLogic"]
    saved = Survey.from_dict(report.survey.to_dict())
    for answer, shown in [("Specify: PURPLE", False), ("Specify: blue", True), ("Red", True)]:
        values = {"gate": "A", "color": answer}
        assert (saved.next_question("color", values).question_name == "follow") == shown
        values["gate"] = "B"
        assert saved.next_question("gate", values).question_name == "closing"


@pytest.mark.parametrize("even", [False, True])
def test_retry_in_a_pick_one_group_uses_only_its_own_attempt(even):
    from copy import deepcopy
    from tests.surveys.test_qsf_native_randomization import randomizer

    data, flow = retry_source()
    arms = []
    for index in range(2):
        steps = deepcopy(flow[1:4])
        for step in steps + steps[2]["Flow"]:
            step["FlowID"] += f"_{index}"
        arms.append(dict(Type="Group", FlowID=f"FL_arm_{index}", Flow=steps))
    flow[1:-1] = [randomizer(arms, SubSet=1, EvenPresentation=even)]
    report = import_qsf(data, allocation_scope="retries")
    assert not [d for d in report.diagnostics if d.feature in ("BranchLogic", "Randomizer", "DisplayLogic")]
    saved = Survey.from_dict(report.survey.to_dict())
    (assignment,) = report.assignments
    draw = assignment["question" if even else "draw"]
    for index, suffix in enumerate(("", "_2")):
        pick = str(index) if even else (index + 0.5) / 2
        for route in ("A", "B"):
            for answer in ("Red", "Blue", None):
                values = {draw: pick, "route": route, "color": "Blue", "color_2": "Blue",
                          "color" + suffix: answer, "checkpoint" + suffix: "ok"}
                dest = saved.next_question("checkpoint" + suffix, values)
                expected = route == "A" and answer != "Red"
                assert dest.question_name == ("follow" + suffix if expected else "closing")


@pytest.mark.parametrize("count", [2, 3])
def test_exit_from_fixed_block_follows_next_draw_even_if_first_child_is_omitted(count):
    from itertools import permutations
    from tests.surveys.test_qsf_native_randomization import randomizer

    data = instrument([("color", "extra"), ("a",), ("b",), ("c",), ("end",)])
    elements = data["SurveyElements"]
    elements[0] = source()["SurveyElements"][0]
    first = elements[-2]["Payload"][0]["BlockElements"][0]
    first["SkipLogic"] = [{
        "ChoiceLocator": "q://QIDcolor/SelectableChoice/8",
        "Condition": "Selected", "SkipToDestination": "ENDOFBLOCK",
    }]
    root = elements[-1]["Payload"]
    start, *children, end = root["Flow"]
    root["Flow"] = [start, randomizer(children, SubSet=count), end]
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    seen = set()
    for seed in range(64):
        plan = survey.draw_question_plan(order_seed=seed)
        order = plan["order"]
        seen.add(tuple(order[2:-1]))
        for color, target in [("Red", order[2]), ("Blue's {shade}", "extra")]:
            reached = survey.next_question_with_instructions(
                "color", {"color": color}, order=order, unselected=plan["unselected"]
            )
            assert reached.question_name == target
    assert seen == set(permutations("abc", count))


def test_hidden_message_does_not_skip_retry_before_shuffled_sections():
    from tests.surveys.test_qsf_native_randomization import randomizer

    data = instrument([("color", "correct", "retry"), ("a",), ("b",)])
    elements = data["SurveyElements"]
    elements[0] = source()["SurveyElements"][0]
    elements[1]["Payload"].update(
        QuestionType="DB", Selector="TB",
        DisplayLogic=branch("QIDcolor", 8, [], "FL_gate")["BranchLogic"],
    )
    pages = elements[-2]["Payload"][0]["BlockElements"]
    pages[1]["SkipLogic"] = [{
        "ChoiceLocator": "q://QIDcorrect/DisplayableQuestion/1",
        "Condition": "Displayed", "SkipToDestination": "ENDOFBLOCK",
    }]
    root = elements[-1]["Payload"]
    start, *children = root["Flow"]
    root["Flow"] = [start, randomizer(children)]
    report = import_qsf(data)
    assert [d.feature for d in report.diagnostics] == ["StimulusContext"]
    survey = Survey.from_dict(report.survey.to_dict())
    for a, b in [("a", "b"), ("b", "a")]:
        order = ["color", "correct", "retry", a, b]
        answers = {"color": "Blue's {shade}"}
        assert survey.next_question_with_instructions("color", answers, order=order).question_name == "retry"
        answers = {"color": "Red", "correct": "continued"}
        assert survey.next_question_with_instructions("correct", answers, order=order).question_name == order[3]
