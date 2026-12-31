"""Answer links across copies of a conversation and across disjoint routes."""

import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.test_cli_qsf import invoke


def pipe(key):
    return "${q://QID" + key + "/ChoiceTextEntryValue}"


def routed(second="2"):
    data = instrument([("route",), ("reply",), ("other",), ("recap",)])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(
        QuestionType="MC", Selector="SAVR", SubSelector="TX",
        Choices={"1": {"Display": "A"}, "2": {"Display": "B"}}, ChoiceOrder=["1", "2"],
    )
    elements[3]["Payload"]["QuestionText"] = "Earlier " + pipe("reply")
    flow = elements[-1]["Payload"]["Flow"]

    def branch(key, cid):
        locator = f"q://QIDroute/SelectableChoice/{cid}"
        test = dict(Type="Expression", LogicType="Question", QuestionID="QIDroute",
                    ChoiceLocator=locator, LeftOperand=locator, Operator="Selected")
        draw = randomizer([dict(node, FlowID=node["FlowID"] + key) for node in flow[1:3]],
                          "FL_draw" + key, SubSet=1)
        return dict(Type="Branch", FlowID="FL_path" + key, Flow=[draw],
                    BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": test}})

    flow[1:3] = [branch("a", "1"), branch("b", second)]
    return data


def test_repeated_entry_checks_both_branch_and_draw_on_edit():
    report = import_qsf(routed())
    survey = Survey.from_dict(report.survey.to_dict())
    first, second = [r["edsl_names"][0] for r in report.questions if r["qid"] == "QIDreply"]
    a, b = [r["draw"] for r in report.assignments if r.get("draw")]
    values = {first: "left", second: "right {{ secret }}", a: 0, b: 0.499, "route": "A"}

    def shown():
        return survey["recap"].render({k: {"answer": v} for k, v in values.items()}).question_text.strip()

    assert shown() == "Earlier left"
    values["route"] = "B"
    assert shown() == "Earlier right {{ secret }}"
    values[b] = 0.5
    assert shown() == "Earlier"
    del values[b]
    assert shown() == "Earlier"
    values[b] = 0
    del values[second]
    assert shown() == "Earlier"


def test_overlapping_routes_stay_unresolved():
    assert pipe("reply") in import_qsf(routed("1")).survey["recap"].question_text


def transcript():
    data = instrument([("1", "2", "3", "4", "5", "6", "7")])
    elements = data["SurveyElements"]
    pages = elements[-2]["Payload"][0]["BlockElements"]
    pages[:] = [e for page in pages for e in (page, {"Type": "Page Break"})][:-1]
    history = "Alex: " + pipe("1") + " Lee: " + pipe("2") + " Alex: "
    elements[2]["Payload"]["QuestionText"] = history + "Your reply"
    for i, link in enumerate(["99", "99", "3", "3"], 3):
        elements[i]["Payload"]["QuestionText"] = history + pipe(link) + f" Lee: Turn {i}"
    return data


def test_missing_turn_has_multiple_confirmations_on_different_pages(tmp_path):
    report = import_qsf(transcript())
    proofs = [r["recovered_entry_pipe"] for r in report.questions if r.get("recovered_entry_pipe")]
    assert len(proofs) == 2
    assert proofs[0] == proofs[1] == dict(kind="transcript", local_id="QID3", referenced_id="QID99",
                                          block_id="BL_0", witness_ids=["QID6", "QID7"])
    survey = Survey.from_dict(report.survey.to_dict())
    source = tmp_path / "history.qsf"
    source.write_text(json.dumps(transcript()))
    result, receipt = invoke(source, tmp_path / "history.ep")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["recovered_entry_pipes"] == [
        dict(qid=qid, flow_id="FL_0", **proofs[0]) for qid in ("QID4", "QID5")
    ]
    names = survey.question_names
    for i in (3, 4):
        item = survey[names[i]]
        context = {k: {"answer": v} for k, v in zip(names[:3], ["x", "y", "{{ other }}"])}
        assert item.render(context).question_text == f"Alex: x Lee: y Alex: {{{{ other }}}} Lee: Turn {i}"


@pytest.mark.parametrize("change", ["ambiguous", "different", "single", "same_page", "no_source"])
def test_incomplete_history_does_not_guess(change):
    data = transcript()
    elements = data["SurveyElements"]
    last = elements[6]["Payload"]
    if change == "ambiguous":
        last["QuestionText"] = last["QuestionText"].replace(pipe("3"), pipe("1"))
    if change == "different":
        elements[4]["Payload"]["QuestionText"] = "Unrelated " + pipe("99")
    if change == "single":
        last["QuestionText"] = "Not a recap"
    if change == "same_page":
        del elements[-2]["Payload"][0]["BlockElements"][-2]
    if change == "no_source":
        elements[2]["Payload"]["QuestionText"] = "Unrelated input"
    report = import_qsf(data)
    assert not any(r.get("recovered_entry_pipe") for r in report.questions)
    assert pipe("99") in report.survey.questions[3].question_text
