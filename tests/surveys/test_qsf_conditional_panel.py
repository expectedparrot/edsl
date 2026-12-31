"""A nested panel gates its body, leaving earlier reservations in place."""

from copy import deepcopy

import pytest

from edsl import Agent, Model, Scenario, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_panel_inputs import section_source
from tests.surveys.test_qsf_recipient_scenarios import source as field_source


def data():
    source = instrument([["start"], ["inside"], ["after"]])
    items = source["SurveyElements"]
    items[1]["Payload"]["QuestionText"] = "Here: ${e://Field/display}"
    items[2]["Payload"]["QuestionText"] = "Remains: ${e://Field/site}"
    root = items[-1]["Payload"]
    start, inside, after = root["Flow"]
    prior, _, screen, _ = field_source()[0]["SurveyElements"][-1]["Payload"]["Flow"]
    prior["EmbeddedData"].extend([dict(Type="Recipient", Field=k) for k in ("region", "join")])
    panel = section_source(empty=True)["SurveyElements"][-1]["Payload"]["Flow"][2]

    def branch(key, value, fid, children):
        test = dict(Type="Expression", LogicType="EmbeddedField", LeftOperand=key, Operator="EqualTo", RightOperand=value)
        return dict(Type="Branch", FlowID=fid, Flow=children,
                    BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": test}})

    def row(key, value, fid):
        field = dict(Field=key, Type="Recipient") if value is None else dict(Field=key, Type="Custom", Value=value)
        return dict(Type="EmbeddedData", FlowID=fid, EmbeddedData=[field])

    screen["Flow"] = [dict(Type="EndSurvey", FlowID="FL_stop")]
    screen["BranchLogic"]["0"]["0"] = dict(
        Type="Expression", LogicType="EmbeddedField", LeftOperand="site", Operator="Empty"
    )
    panel["Flow"] = [
        screen, row("caption", "<br/>From ${e://Field/region}.<br/>", "FL_line"),
        branch("arm", "A", "FL_a", [row("display", "${e://Field/caption}", "FL_show")]),
        branch("arm", "B", "FL_b", [row("display", None, "FL_returned")]),
        inside,
    ]
    draw = randomizer([row("arm", k, "FL_" + k) for k in "AB"], "FL_draw", SubSet=1, EvenPresentation=True)
    root["Flow"] = [prior, start, branch("join", "yes", "FL_outer", [draw, panel]), after]
    return source


def test_nested_gate_and_selected_contact_writes():
    original = data()
    before = deepcopy(original)
    report = import_qsf(original, allocation_scope="day")
    assert original == before
    assert not any(d.feature in {"PipedText", "BranchLogic", "Randomizer"} for d in report.diagnostics)
    panel, = [a for a in report.assignments if a.get("kind") == "panel_section"]
    draw, = [a for a in report.assignments if a.get("kind") == "balanced_allocation"]
    write, = [a for a in report.assignments if a.get("kind") == "conditional_recipient_input"]
    assert panel["branch_flow_id"] == "FL_outer"
    survey = Survey.from_dict(report.survey.to_dict())
    gate = panel["question"]
    columns = panel["scenario_fields"]
    assert set(columns) == {"join", "site", "region"}
    assert survey.question_names.index(draw["question"]) < survey.question_names.index(gate)

    def visit(ix, enabled, flag, site):
        row = Scenario({
            "ix": ix, "join": "yes" if enabled else "no", "site": "before", "region": "prior",
            panel["verified_field"]: flag, columns["site"]: site, columns["region"]: "East",
            "display": "stale", panel["conditional_columns"]["display"]: "007"
        })
        agent = Agent(traits={"respondent_id": str(ix)})
        return survey.by(row).by(agent).by(Model("test", canned_response="ok")).run(
            cache=False, disable_remote_inference=True, disable_remote_cache=True,
            progress_bar=False, stop_on_exceptions=True,
        )

    for i, allowed in enumerate((True, False, None, "true")):
        result = visit(i, False, allowed, "blocked")
        answer = result[0].answer
        assert all(not binding["events"] for binding in result.shared_state["bindings"])
        assert not answer.get(gate) and answer[panel["fields"]["site"]] == "before"
        assert not answer.get("inside") and answer["after"] == "ok"

    for i, flag in enumerate((False, None, "true", 1)):
        answer = visit(i + 10, True, flag, "blocked")[0].answer
        assert answer[draw["question"]] in ("0", "1")
        assert not answer.get("inside")
        assert answer.get("after") == ("ok" if flag is False else None)
        if flag is False:
            assert answer[panel["fields"]["site"]] == "before"
    exit_answer = visit(19, True, True, "")[0].answer
    assert exit_answer[report.flow_endings[0]["question"]] == "end"
    assert not exit_answer.get("inside") and not exit_answer.get("after")
    answer = visit(20, True, True, "001")[0].answer
    assert answer[panel["fields"]["site"]] == "001"
    assert answer["inside"] == answer["after"] == "ok"
    expected = "\n\nFrom East.\n\n" if answer[draw["fields"]["arm"]] == "A" else "007"
    assert answer[write["fields"]["display"]] == expected


@pytest.mark.parametrize("case", [
    "opaque", "duplicate", "nested_draw", "resume", "dynamic", "mixed", "collision", "later_sibling",
    "missing_key", "extra_key", "respondent_map", "expression",
])
def test_uncertain_authenticator_never_unlocks_the_draw(case):
    source = data()
    prior, start, branch, _ = source["SurveyElements"][-1]["Payload"]["Flow"]
    draw, panel = branch["Flow"]
    if case == "opaque":
        panel["Flow"].append(dict(Type="WebService", FlowID="unknown"))
    elif case == "duplicate":
        prior["EmbeddedData"].append(dict(Field="SITE", Type="Recipient"))
    elif case == "nested_draw":
        panel["Flow"].append(dict(draw, FlowID="other"))
    elif case == "resume":
        panel["Options"]["loadExistingSession"] = True
    elif case == "dynamic":
        panel["Flow"][1]["EmbeddedData"][0]["Value"] = "${e://Field/missing}"
    elif case == "mixed":
        panel["Flow"][1]["EmbeddedData"].append(dict(Field="more", Type="Recipient"))
    elif case == "missing_key":
        panel["FieldData"]["0"]["0"].pop("PanelField")
    elif case == "extra_key":
        panel["FieldData"]["0"]["1"] = dict(panel["FieldData"]["0"]["0"])
    elif case == "respondent_map":
        panel["SSOOptions"] = {"respondentMap": {"a": "b"}}
    elif case == "expression":
        panel["Flow"][1]["EmbeddedData"][0]["Value"] = "$e{ 1 + 2 }"
    elif case == "collision":
        prior["EmbeddedData"].append(dict(Field="display", Type="Recipient"))
    else:
        branch["Flow"].append(dict(start, FlowID="second"))
    report = import_qsf(source, allocation_scope="day")
    assert not any(a.get("kind") in {"panel_section", "balanced_allocation"} for a in report.assignments)
    assert any(d.feature == "Authenticator" for d in report.diagnostics)
