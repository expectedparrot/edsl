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
        ("LessThan", "18", {}),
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
def test_entry_display_needs_a_submitted_page(separate_pages):
    data = instrument([("entry", "matched"), ("everyone",)])
    elements = data["SurveyElements"]
    logic = source("EqualTo", "001")["SurveyElements"][-1]["Payload"]["Flow"][1][
        "BranchLogic"
    ]
    elements[1]["Payload"]["DisplayLogic"] = logic
    if separate_pages:
        elements[-2]["Payload"][0]["BlockElements"].insert(1, {"Type": "Page Break"})
    report = import_qsf(data)
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics) == (
        not separate_pages
    )
    if separate_pages:
        survey = Survey.from_dict(report.survey.to_dict())
        for answer, name in (("001", "matched"), ("1", "everyone"), (None, "everyone")):
            assert (
                survey.next_question("entry", {"entry.answer": answer}).question_name
                == name
            )
