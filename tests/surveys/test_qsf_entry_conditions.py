import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def source(operator, value, *, numeric=False, **options):
    data = instrument([("entry",), ("matched",), ("everyone",)])
    elements = data["SurveyElements"]
    if numeric:
        elements[0]["Payload"]["Validation"] = {
            "Settings": {
                "Type": "ContentType",
                "ContentType": "ValidNumber",
                "ValidNumber": {"Min": "0", "Max": "250", "NumDecimals": "2"},
            }
        }
    flow = elements[-1]["Payload"]["Flow"]
    locator = "q://QIDentry/ChoiceTextEntryValue"
    flow[1] = {
        "Type": "Branch",
        "FlowID": "FL_test",
        "Flow": [flow[1]],
        "BranchLogic": {
            "Type": "BooleanExpression",
            "0": {
                "Type": "If",
                "0": {
                    "Type": "Expression",
                    "LogicType": "Question",
                    "QuestionID": "QIDentry",
                    "ChoiceLocator": locator,
                    "LeftOperand": locator,
                    "Operator": operator,
                    "RightOperand": value,
                    **options,
                },
            },
        },
    }
    return data


@pytest.mark.parametrize(
    "operator,value,options,yes,no",
    [
        ("LessThan", "18", {"numeric": True}, [17.99, 0], [18, 18.01, None]),
        ("GreaterThanOrEqual", "18.5", {"numeric": True}, [18.5, 20], [18, None]),
        ("LessThan", "18", {}, ["0", " 017 ", "17.9", "-2"], ["18", "y", "1 + 2", "", None]),
        ("EqualTo", "001", {}, ["001"], ["1", None]),
        ("NotEqualTo", "A'B", {"IgnoreCase": 1}, ["xx", None], ["a'b", "A'B"]),
        ("Contains", "ありがとう", {}, ["ありがとう!"], ["!", None]),
        (
            "DoesNotContain",
            "Thank you",
            {"IgnoreCase": 1},
            ["Thank", None],
            ["THANK You!"],
        ),
        ("Empty", None, {}, ["", None], ["0", " "]),
        ("NotEmpty", None, {}, ["0", " "], [None, ""]),
    ],
)
def test_saved_entry_condition(tmp_path, operator, value, options, yes, no):
    report = import_qsf(source(operator, value, **options))
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    path = tmp_path / "branch.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    if None in yes + no:
        assert survey.next_question("entry", {}).question_name == (
            "matched" if None in yes else "everyone"
        )
    for answer in yes + no:
        nxt = survey.next_question("entry", {"entry.answer": answer})
        assert nxt.question_name == ("matched" if answer in yes else "everyone")


@pytest.mark.parametrize(
    "operator,value,options",
    [
        ("EqualTo", "${e://Field/secret}", {}),
        ("EqualTo", "{{x}}", {}),
        ("LessThan", "18x", {}),
        ("LessThan", "18x", {"numeric": True}),
        ("EqualTo", "foo", {"QuestionIsInLoop": "yes"}),
        ("EqualTo", "foo", {"QuestionIDFromLocator": "QIDother"}),
        ("Contains", "foo", {"LeftOperand": "different"}),
        ("Contains", "foo", {"Unknown": True}),
    ],
)
def test_unsupported_entry_stays_in_review(operator, value, options):
    assert any(
        d.feature == "BranchLogic"
        for d in import_qsf(source(operator, value, **options)).diagnostics
    )


@pytest.mark.parametrize("separate_pages", [True, False])
def test_entry_display_uses_explicit_or_implicit_submit(separate_pages):
    data = instrument([("entry", "matched"), ("everyone",)])
    elements = data["SurveyElements"]
    logic = source("EqualTo", "001")["SurveyElements"][-1]["Payload"]["Flow"][1][
        "BranchLogic"
    ]
    elements[1]["Payload"]["DisplayLogic"] = logic
    if separate_pages:
        elements[-2]["Payload"][0]["BlockElements"].insert(1, {"Type": "Page Break"})
    report = import_qsf(data)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    first = survey.next_group()
    assert first["question_names"] == ["entry"]
    for answer, name in (("001", "matched"), ("1", "everyone"), (None, "everyone")):
        assert survey.next_question("entry", {"entry.answer": answer}).question_name == name
        after = survey.next_group(first["group_name"], {"entry": answer})
        assert after["question_names"] == [name]


@pytest.mark.parametrize("separate_blocks", [True, False])
@pytest.mark.parametrize("operator,cut,inside,outside", [
    ("LessThanOrEqual", "23", ["23", " 022 ", "-1"], ["23.1", "40"]),
    ("GreaterThan", "23", ["23.1", "40"], ["23", "022"]),
    ("GreaterThanOrEqual", "74", ["74", "100"], ["73", "9"]),
    ("LessThan", "40", ["39", "9"], ["40", "100"]),
])
def test_single_line_display_compares_numbers_after_submission(separate_blocks, operator, cut, inside, outside):
    blocks = [("entry",), ("matched",), ("everyone",)] if separate_blocks else [("entry", "matched"), ("everyone",)]
    data = instrument(blocks)
    elements = data["SurveyElements"]
    elements[1]["Payload"]["DisplayLogic"] = source(operator, cut)["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]
    report = import_qsf(data)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    saved = Survey.from_dict(report.survey.to_dict())
    for answer in inside + outside + ["", None, "twenty", "10+20", "1,5", "1.2.3"]:
        following = saved.next_question("entry", {"entry.answer": answer})
        assert following.question_name == ("matched" if answer in inside else "everyone")


def nested_source(numeric=False):
    data = instrument([("gate",), ("entry",), ("matched",), ("everyone",)])
    elements = data["SurveyElements"]
    inner = source("LessThan" if numeric else "NotEqualTo", "18", numeric=numeric)[
        "SurveyElements"
    ]
    elements[1] = inner[0]
    flow = elements[-1]["Payload"]["Flow"]
    test = inner[-1]["Payload"]["Flow"][1]
    test["Flow"] = [flow[2]]
    outer = source("EqualTo", "enter")["SurveyElements"][-1]["Payload"]["Flow"][1]
    outer["FlowID"] = "FL_outer"
    condition = outer["BranchLogic"]["0"]["0"]
    condition["QuestionID"] = "QIDgate"
    condition["ChoiceLocator"] = condition["LeftOperand"] = "q://QIDgate/ChoiceTextEntryValue"
    outer["Flow"] = [flow[1], test]
    flow[1:3] = [outer]
    return data


@pytest.mark.parametrize("numeric,match,miss", [(False, "018", "18"), (True, 17.5, 18)])
def test_nested_entry_uses_answer_only_inside_its_parent(numeric, match, miss):
    report = import_qsf(nested_source(numeric))
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    for value, target in [(match, "matched"), (miss, "everyone")]:
        answers = {"gate.answer": "enter", "entry.answer": value}
        assert survey.next_question("entry", answers).question_name == target
        answers["gate.answer"] = "decline"
        assert survey.next_question("gate", answers).question_name == "everyone"


@pytest.mark.parametrize("case", ["sibling", "conditional"])
def test_guarded_entry_rechecks_visibility_before_negative_comparison(case):
    data = nested_source()
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    parent = flow[1]
    if case == "sibling":
        flow.insert(2, parent["Flow"].pop())
    else:
        elements[1]["Payload"]["DisplayLogic"] = parent["BranchLogic"]
    report = import_qsf(data)
    assert not [d for d in report.diagnostics if d.feature in ("BranchLogic", "DisplayLogic")]
    saved = Survey.from_dict(report.survey.to_dict())
    for answer in ("wrong", "18", None):
        answers = {"gate": "enter", "entry": answer}
        dest = saved.next_question("entry", answers)
        assert dest.question_name == ("everyone" if answer == "18" else "matched")
        answers["gate"] = "decline"
        assert saved.next_question("gate", answers).question_name == "everyone"


def test_repeated_text_entry_requires_unambiguous_prior_block():
    data = nested_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.append(dict(flow[1]["Flow"][0], FlowID="FL_again"))
    report = import_qsf(data)
    assert any(
        d.feature == "BranchLogic" and d.source_id == "FL_test"
        for d in report.diagnostics
    )


def jump_source(condition, value, numeric):
    data = instrument([("entry", "detail", "finish")])
    elements = data["SurveyElements"]
    if numeric:
        elements[0]["Payload"]["Validation"] = source("LessThan", "1", numeric=True)[
            "SurveyElements"
        ][0]["Payload"]["Validation"]
    locator = "q://QIDentry/ChoiceTextEntryValue"
    rule = dict(Condition=condition, ChoiceLocator=locator, Locator=locator,
                QuestionID="QIDentry", Value=value, SkipToDestination="QIDfinish")
    elements[-2]["Payload"][0]["BlockElements"][0]["SkipLogic"] = [rule]
    return data, rule


@pytest.mark.parametrize("condition,threshold,numeric,skip,show", [
    ("LessThan", "1", True, [0, 0.99], [1, 2, None]),
    ("EqualTo", "0", True, [0], [None, 1]),
    ("EqualTo", "0,00", True, [0], [None, 1]),
    ("GreaterThanOrEqual", "2.5", True, [2.5, 3], [None, 0, 2.49]),
    ("LessThan", "18", False, ["0", " 017 ", "17.9", "-1"],
     [None, "", "18", "21", "1.8.0", "1_2", "12 or True", "{{ 1 }}", "NaN"]),
    ("Contains", "A'B", False, ["xxA'B"], ["a'b", "", None]),
    ("NotEqualTo", "001", False, ["1", None], ["001"]),
])
def test_entry_jump_compares_submitted_value(condition, threshold, numeric, skip, show):
    data, _ = jump_source(condition, threshold, numeric)
    report = import_qsf(data)
    assert report.skips[0]["status"] == "compiled"
    survey = Survey.from_dict(report.survey.to_dict())
    for answers, expected in [(skip, "finish"), (show, "detail")]:
        for answer in answers:
            assert survey.next_question("entry", {"entry": answer}).question_name == expected


@pytest.mark.parametrize("change", [
    {"Value": "1,000"}, {"Value": "1 or True"}, {"RightOperand": "2"}, {"Value": "${e://Field/limit}"},
    {"Locator": "q://QIDwrong/ChoiceTextEntryValue"}, {"QuestionID": "QIDwrong"},
    {"Condition": "Contains"}, {"IgnoreCase": True},
])
def test_unresolved_entry_jump_never_changes_the_default_path(change):
    data, rule = jump_source("LessThan", "1", True)
    rule.update(change)
    report = import_qsf(data)
    assert any(d.feature == "SkipLogic" for d in report.diagnostics)
    assert report.survey.next_question("entry", {"entry": 0}).question_name == "detail"


def test_conditional_entry_exit_resumes_at_the_next_shuffled_block():
    from tests.surveys.test_qsf_native_randomization import randomizer

    data = instrument([("entry", "detail", "more"), ("other",), ("finish",)])
    elements = data["SurveyElements"]
    elements[0]["Payload"]["Selector"] = "ML"
    elements[-2]["Payload"][0]["BlockElements"][0]["SkipLogic"] = [
        dict(Condition="Contains", ChoiceLocator="q://QIDentry/ChoiceTextEntryValue",
             Value=word, SkipToDestination="ENDOFBLOCK") for word in ("stop", "skip")
    ]
    flow = elements[-1]["Payload"]["Flow"]
    flow[:] = [randomizer(flow[:2]), flow[-1]]
    report = import_qsf(data)
    survey = Survey.from_dict(report.as_survey(strict=True).to_dict())
    following = set()
    for seed in range(16):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        next_block = order[order.index("more") + 1]
        following.add(next_block)
        for answer, expected in [("stop here", next_block), ("skip", next_block),
                                 ("continue", "detail"), (None, "detail")]:
            actual = survey.next_question_with_instructions("entry", {"entry": answer}, order=order)
            assert actual.question_name == expected
    assert following == {"other", "finish"}

@pytest.mark.parametrize("problem", [None, "unknown", "dynamic", "conditional", "mismatch"])
def test_submitted_form_uses_the_authored_field_id(problem):
    data = source("LessThan", "18")
    elements = data["SurveyElements"]
    question = elements[0]["Payload"]
    question.update(Selector="FORM", ChoiceOrder=[8, 2],
                    Choices={"2": {"Display": "Age"}, "8": {"Display": "Store"}})
    test = elements[-1]["Payload"]["Flow"][1]["BranchLogic"]["0"]["0"]
    suffix = "1" if problem == "unknown" else "2"
    test["LeftOperand"] = test["ChoiceLocator"] = test["ChoiceLocator"] + "/" + suffix
    if problem == "dynamic":
        question["DynamicChoices"] = {"Type": "Dynamic"}
    if problem == "conditional":
        question["Choices"]["2"]["DisplayLogic"] = {"Type": "BooleanExpression"}
    if problem == "mismatch":
        test["QuestionIDFromLocator"] = "QIDother"
    report = import_qsf(data)
    if problem:
        assert any(d.feature == "BranchLogic" for d in report.diagnostics)
        return
    assert not [d for d in report.diagnostics if d.feature == "BranchLogic"]
    saved = Survey.from_dict(report.survey.to_dict())
    for age, match in [("17", True), ("18", False), ("abc", False), (None, False)]:
        dest = saved.next_question("entry_2", {"entry_8": "1", "entry_2": age})
        assert dest.question_name == ("matched" if match else "everyone")


def test_jump_over_retry_cannot_use_a_stale_retry_answer():
    from tests.surveys.test_qsf_native_randomization import shuffle

    data = instrument([("first", "entry", "detail", "finish"), ("other",)])
    elements = data["SurveyElements"]
    template = source("NotEqualTo", "0,00", numeric=True)["SurveyElements"]
    for i in (0, 1):
        elements[i]["Payload"]["Validation"] = template[0]["Payload"]["Validation"]
    elements[2]["Payload"]["DisplayLogic"] = template[-1]["Payload"]["Flow"][1]["BranchLogic"]
    locator = "q://QIDfirst/ChoiceTextEntryValue"
    skip = dict(Condition="EqualTo", ChoiceLocator=locator, Locator=locator,
                QuestionID="QIDfirst", Value="0", SkipToDestination="QIDdetail")
    block = elements[-2]["Payload"][0]
    block["BlockElements"][0]["SkipLogic"] = [skip]
    block["BlockElements"].insert(2, {"Type": "Page Break"})
    block["BlockElements"].insert(1, {"Type": "Page Break"})
    shuffle(data)
    report = import_qsf(data)
    assert not [d for d in report.diagnostics if d.feature in ("SkipLogic", "DisplayLogic")]
    survey = Survey.from_dict(report.survey.to_dict())
    for first, retry, expected in [(0, 1, "finish"), (1, 0, "finish"), (1, 1, "detail")]:
        answers = {"first": first, "entry": retry}
        assert survey.next_question("first" if not first else "entry", answers).question_name == expected
