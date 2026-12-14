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
