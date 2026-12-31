"""Read contact values from a trusted panel before the first empty-field exit."""

from copy import deepcopy

import pytest

from edsl import Model, Scenario, ScenarioList, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_panel_inputs import section_source


def late_source():
    data = section_source(empty=True)
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    declaration, entry, panel, branch, end = flow
    stop = deepcopy(branch)
    stop["FlowID"] = "FL_empty"
    stop["Flow"] = [dict(Type="EndSurvey", FlowID="FL_stop")]
    check = stop["BranchLogic"]["0"]["0"]
    check.update(Operator="Empty")
    del check["RightOperand"]
    followup, = branch["Flow"]
    fragment = '<br/>At <span style="color:#ABCDEF;">${e://Field/place}</span> ' \
               'the rate was <span style="color:#0a0b0c;">${e://Field/rate}%</span>.<br/>'
    branch["Flow"] = [dict(Type="EmbeddedData", FlowID="FL_fragment", EmbeddedData=[
        dict(Type="Custom", Field="caption", Value=fragment)
    ])]
    elements[1]["Payload"]["QuestionText"] = "Please read ${e://Field/caption} before answering."
    flow[:] = [entry, panel, stop, declaration, branch, followup, end]
    return data


def test_saved_panel_exit_and_conditional_prompt():
    data = late_source()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    plan, = [a for a in report.assignments if a.get("kind") == "panel_section"]
    assert plan["exit_field"] == dict(field="site", branch_flow_id="FL_empty", declaration_flow_id="FL_input")
    assert plan["prompt_inputs"] == ["place", "rate"]
    assert plan["prompt_fragments"] == ["caption"]
    assert not plan["previous_fields"]
    assert any(d.feature == "Authenticator" for d in report.diagnostics)
    assert not any(d.feature in {"PipedText", "BranchLogic"} for d in report.diagnostics)
    css = report.message_css["followup"]
    assert "em { color: #abcdef;" in css and "strong { color: #0a0b0c;" in css
    write, = [a for a in report.assignments if a.get("kind") == "conditional_piped_write"]
    survey = Survey.from_dict(report.survey.to_dict())
    columns = plan["scenario_fields"]
    cases = [(True, "001"), (True, "excluded"), (True, ""), (False, "001"),
             (True, None), (True, 1), (None, "001"), ("true", "001")]
    rows = ScenarioList([
        Scenario({"ix": i, "site": "stale", plan["verified_field"]: flag, columns["site"]: site,
                  columns["place"]: "Swansea", columns["rate"]: "09"})
        for i, (flag, site) in enumerate(cases)
    ])
    results = survey.by(rows).by(Model("test", canned_response="ok")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    assert len(results) == len(cases)
    for result in results:
        i = result.scenario["ix"]
        answer = result.answer
        assert answer["entry"] == "ok"
        assert answer.get("end") == ("ok" if i < 2 else None)
        if i < 2:
            expected = "\n\nAt *Swansea* the rate was **09%**.\n\n" if not i else ""
            assert answer[write["fields"]["caption"]] == expected
        elif i < 6:
            assert answer[plan["fields"]["site"]] == ""
        else:
            assert answer.get(plan["fields"]["site"]) is None


@pytest.mark.parametrize("change", [
    "mismatch", "additional", "another_writer", "compound", "other_exit", "resume", "system", "nonempty",
])
def test_uncertain_panel_field_stays_unbound(change):
    data = late_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    _, panel, branch, declaration, *_ = flow
    field, = declaration["EmbeddedData"]
    test = branch["BranchLogic"]["0"]["0"]
    if change == "mismatch":
        field["Field"] = "other"
    elif change == "additional":
        declaration["EmbeddedData"].append(dict(Field="b", Type="Recipient"))
    elif change == "another_writer":
        flow.append(dict(declaration, FlowID="other"))
    elif change == "compound":
        branch["BranchLogic"]["0"]["1"] = dict(test, Conjuction="Or")
    elif change == "other_exit":
        branch["Flow"] = [flow[-1]]
    elif change == "resume":
        panel["Options"]["loadExistingSession"] = True
    elif change == "system":
        field["Field"] = test["LeftOperand"] = "UserAgent"
    else:
        test["Operator"] = "NotEmpty"
    report = import_qsf(data)
    assert not any(a.get("exit_field") for a in report.assignments)


@pytest.mark.parametrize("extra", ["<script>bad()</script>", "{{ x }}", "${q://QID1/ChoiceTextEntryValue}",
                                   '<span style="color:#111111;">third</span>', "${e://Field/SessionID}"])
def test_unknown_fragments_do_not_copy_other_contact_columns(extra):
    data = late_source()
    step, = data["SurveyElements"][-1]["Payload"]["Flow"][4]["Flow"]
    field, = step["EmbeddedData"]
    field["Value"] = field["Value"][:-5] + extra + "<br/>"
    report = import_qsf(data)
    plan, = [a for a in report.assignments if a.get("kind") == "panel_section"]
    assert not plan["prompt_fragments"] and not plan["prompt_inputs"]
    assert any(d.feature == "PipedText" for d in report.diagnostics)
