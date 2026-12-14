"""QSF visibility follows the route, including across repeated visits."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_stratified_allocation import branch, display_branch, display_source


def repeated_source(local=False):
    data = instrument([["route"], ["notice", "detail"] if local else ["notice"], ["result"]])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(
        QuestionType="MC", Selector="SAVR",
        Choices={str(i): {"Display": s} for i, s in enumerate(("A", "B", "C"), 1)},
        ChoiceOrder=["1", "2", "3"],
    )
    elements[1]["Payload"].update(QuestionType="DB", Selector="TB")
    elements[2]["Payload"]["DisplayLogic"] = display_branch(
        "QIDnotice", "Displayed", {}
    )["BranchLogic"]
    root = elements[-1]["Payload"]
    start, visit, end = root["Flow"]
    if local:
        elements[1]["Payload"]["DisplayLogic"] = branch(
            "QIDroute", 2, [], "FL_show"
        )["BranchLogic"]
    root["Flow"] = [
        start,
        branch("QIDroute", 1, [visit], "FL_a"),
        branch("QIDroute", 2, [dict(visit, FlowID="FL_again")], "FL_b"),
        end,
    ]
    return data


@pytest.mark.parametrize("local", [True, False])
@pytest.mark.parametrize("operator", ["Displayed", "NotDisplayed"])
def test_message_on_this_visit_or_any_completed_visit(tmp_path, local, operator):
    data = repeated_source(local)
    data["SurveyElements"][2]["Payload"]["DisplayLogic"]["0"]["0"]["Operator"] = operator
    result = import_qsf(data)
    assert not any(d.feature in ("DisplayLogic", "BranchLogic") for d in result.diagnostics)
    path = tmp_path / "repeated.ep"
    result.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    for route in ("A", "B", "C"):
        group = None
        seen = []
        for _ in range(len(survey.questions) + 1):
            page = survey.next_group(group, {"route": route})
            if page["is_end"]:
                break
            group = page["group_name"]
            seen.extend(page["question_names"])
        else:
            pytest.fail("navigation did not terminate")
        if local:
            assert ("detail" in seen) == (route == "A" and operator == "NotDisplayed")
            assert ("detail_2" in seen) == (route == "B" and operator == "Displayed")
        else:
            assert ("result" in seen) == ((route in ("A", "B")) == (operator == "Displayed"))


def test_message_bypassed_by_a_skip_requires_review():
    data = repeated_source()
    block = data["SurveyElements"][-2]["Payload"][1]
    before = deepcopy(data["SurveyElements"][1])
    before["PrimaryAttribute"] = before["Payload"]["QuestionID"] = "QIDbefore"
    before["Payload"]["DataExportTag"] = "before"
    data["SurveyElements"].insert(0, before)
    block["BlockElements"].insert(0, {
        "Type": "Question", "QuestionID": "QIDbefore",
        "SkipLogic": [{"Condition": "Displayed", "SkipToDestination": "ENDOFBLOCK"}],
    })
    assert any(d.feature == "DisplayLogic" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("field", ["2", "missing", "prefix/2"])
def test_drawn_form_field_visibility_does_not_require_a_response(field):
    data = display_source(False)
    data["SurveyElements"][1]["Payload"].update(
        QuestionType="TE", Selector="FORM",
        Choices={"2": {"Display": "Notes"}, "7": {"Display": "Details"}},
        ChoiceOrder=["7", "2"],
    )
    for node in data["SurveyElements"][-1]["Payload"]["Flow"][1:]:
        node["BranchLogic"]["0"]["0"].update(
            ChoiceLocator="q://QIDmarker/ChoiceTextEntryValue/" + field,
            LeftOperand="q://QIDmarker/ChoiceDisplayed/" + field,
        )
    result = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in result.diagnostics) == (field != "2")
    if field == "2":
        draw = result.assignments[0]["draw"]
        survey = Survey.from_dict(result.survey.to_dict())
        for value, expected in ((0.1, "shown"), (0.7, "hidden")):
            for name in ("shown", "hidden"):
                skipped = survey.rule_collection.skip_question_before_running(
                    survey.question_names.index(name),
                    {draw + ".answer": value, "marker_2.answer": ""},
                )
                assert skipped == (name != expected)


@pytest.mark.parametrize("operator", ["Displayed", "NotDisplayed", "Selected", "NotSelected"])
@pytest.mark.parametrize("unresolved", [False, True])
@pytest.mark.parametrize("placement", ["branch", "display"])
def test_after_a_sample_uses_only_the_submitted_item(tmp_path, operator, unresolved, placement):
    from tests.surveys.test_qsf_native_randomization import randomizer, set_options

    names = ["marker", "b", "c"]
    data = instrument([names, ["other"], ["follow"], ["end"]])
    elements = data["SurveyElements"]
    marker = elements[0]["Payload"]
    flow = elements[-1]["Payload"]["Flow"]
    if operator in ("Displayed", "NotDisplayed"):
        marker.update(QuestionType="DB", Selector="TB")
        flow[2] = display_branch("QIDmarker", operator, flow[2])
    else:
        marker.update(
            QuestionType="MC", Selector="SAVR",
            Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
            ChoiceOrder=[1, 2],
        )
        flow[2] = branch("QIDmarker", 1, [flow[2]], "FL_gate")
        flow[2]["BranchLogic"]["0"]["0"]["Operator"] = operator
    if placement == "display":
        elements[4]["Payload"]["DisplayLogic"] = flow[2]["BranchLogic"]
        flow[2] = flow[2]["Flow"][0]
    if unresolved:
        flow[:2] = [randomizer(flow[:2], EvenPresentation="unknown")]
    else:
        set_options(data, names, 2)
    report = import_qsf(data)
    assert any(d.feature == "Randomizer" for d in report.diagnostics) == unresolved
    # Neither an untracked sample nor an unknown order proves that a
    # respondent saw the choice and left it blank.
    feature = "BranchLogic" if placement == "branch" else "DisplayLogic"
    review = operator == "NotSelected" or (placement == "display" and unresolved)
    assert any(d.feature == feature for d in report.diagnostics) == review
    if review:
        return
    path = tmp_path / "routes.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    if not unresolved:
        assert survey.question_sampling["sample_size"] == 2
    for value in (None, "Yes", "No", "continued"):
        skipped = survey.rule_collection.skip_question_before_running(
            survey.question_names.index("follow"),
            {} if value is None else {"marker.answer": value},
        )
        match = {
            "Selected": value == "Yes",
            "Displayed": value == "continued",
            "NotDisplayed": value != "continued",
        }[operator]
        assert skipped == (not match)


def test_shuffled_siblings_cannot_read_an_unordered_sample():
    from tests.surveys.test_qsf_native_randomization import randomizer, set_options

    names = ["marker", "b", "c"]
    data = instrument([names, ["follow"], ["end"]])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(QuestionType="DB", Selector="TB")
    elements[3]["Payload"]["DisplayLogic"] = display_branch(
        "QIDmarker", "Displayed", {}
    )["BranchLogic"]
    set_options(data, names, 2)
    flow = elements[-1]["Payload"]["Flow"]
    flow[:2] = [randomizer(flow[:2])]
    report = import_qsf(data)
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
