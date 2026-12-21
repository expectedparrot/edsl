"""Blank editor rows in a treatment should not mask the authored field writes."""

from copy import deepcopy
from urllib.parse import quote

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer

MARKER = "Create New Field or Choose From Dropdown..."


def source():
    data = instrument([("intro",), ("task",)])
    blank = dict(
        Type="Recipient", Field=MARKER, Description=MARKER, VariableType="String",
        DataVisibility=[], AnalyzeText=False,
    )
    root = data["SurveyElements"][-1]["Payload"]["Flow"]
    arms = [
        dict(
            Type="EmbeddedData", FlowID=f"FL_arm{i}",
            EmbeddedData=[
                dict(Field="color", Type="Custom", VariableType="String", Value=value),
                blank.copy(), blank.copy(),
            ],
        )
        for i, value in enumerate(("Red", "Blue"))
    ]
    root.insert(1, randomizer(arms, SubSet=1, EvenPresentation=True))
    return data, arms


def test_balance_survives_editor_rows(tmp_path):
    data, arms = source()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="test")
    assert data == original
    assert report.source.flow.children[1].children[0].raw == arms[0]
    plan, = report.assignments
    assert plan["kind"] == "balanced_allocation"
    assert [a["values"] for a in plan["alternatives"]] == [{"color": "Red"}, {"color": "Blue"}]
    path = tmp_path / "draw.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.to_dict() == report.survey.to_dict()
    assert not import_qsf(data).assignments


@pytest.mark.parametrize("change", ["value", "metadata", "reference", "encoded", "other", "empty"])
def test_do_not_drop_authored_field_or_draw_arm(change):
    data, arms = source()
    fields = arms[0]["EmbeddedData"]
    if change == "value":
        fields[-1]["Value"] = "authored"
    elif change == "metadata":
        fields[-1]["AnalyzeText"] = True
    elif change == "other":
        fields[-1]["Field"] = "external"
    elif change == "empty":
        fields.pop(0)
    else:
        key = quote(MARKER) if change == "encoded" else MARKER
        data["SurveyElements"][0]["Payload"]["QuestionText"] = "${e://Field/" + key + "}"
    report = import_qsf(data, allocation_scope="test")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(p["kind"] == "balanced_allocation" for p in report.assignments)


def test_entry_draw_remains_a_balanced_scenario_list():
    data, _ = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(0, flow.pop(1))
    report = import_qsf(data, allocation_scope="test")
    assert report.scenario_list_method == "balanced"
    assert [row["color"] for row in report.scenario_list] == ["Red", "Blue"]
    assert report.assignments[0]["fields"] == {"color": "qsf_color"}
