"""A transposed clock is recoverable only with an independent speed-screen action."""

from copy import deepcopy
import json

import pytest

from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke


def example():
    source = instrument((("start",), ("end",)))
    flow = source["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(
        0,
        dict(
            Type="EmbeddedData",
            FlowID="FL_initial",
            EmbeddedData=[dict(Field="Q_TotalDuration", Type="Recipient")],
        ),
    )
    test = dict(
        Type="Expression",
        LogicType="EmbeddedField",
        LeftOperand="Q_TotalDruation",
        Operator="LessThanOrEqual",
        RightOperand="75",
    )
    branch = dict(
        Type="Branch",
        FlowID="FL_speed",
        BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": test}},
        Flow=[
            dict(
                Type="EmbeddedData",
                FlowID="FL_reason",
                EmbeddedData=[
                    dict(Type="Custom", Field="term", Value="Speeder"),
                ],
            ),
            dict(
                Type="EndSurvey",
                FlowID="FL_screen",
                EndingType="Advanced",
                Options=dict(
                    ResponseFlag="Screened",
                    CountQuotas="No",
                    IgnoreResponse="Yes",
                    SurveyTermination="DefaultMessage",
                ),
            ),
        ],
    )
    flow.insert(2, branch)
    return source, flow, branch, test


def test_transposed_clock_matches_declared_screen_and_warns(tmp_path):
    data, _, _, test = example()
    before = deepcopy(data)
    result = import_qsf(data)
    assert before == data
    assert result.elapsed_seconds_field
    assert any(d.feature == "InferredDurationScreen" for d in result.diagnostics)
    assert not any(d.feature == "BranchLogic" for d in result.diagnostics)
    path = tmp_path / "study.qsf"
    path.write_text(json.dumps(data))
    _, receipt = invoke(path, tmp_path / "draft.ep")
    assert receipt["data"]["requires_review"]
    assert any(w["code"] == "QSF_INFERRED_DURATION_SCREEN" for w in receipt["warnings"])
    destination = tmp_path / "strict.ep"
    rejected, _ = invoke(path, destination, "--strict")
    assert rejected.exit_code != 0 and not destination.exists()
    assert receipt["data"]["inferred_duration_screens"] == [
        dict(
            kind="inferred_duration_screen",
            flow_id="FL_speed",
            operand=test["LeftOperand"],
            clock="Q_TotalDuration",
            operator="<=",
            seconds=75,
            exit_id="FL_screen",
        )
    ]
    test["LeftOperand"] = "Q_TotalDuration"
    exact = import_qsf(data)
    assert not any(d.feature == "InferredDurationScreen" for d in exact.diagnostics)
    assert exact.flow_endings == result.flow_endings
    assert exact.survey == result.survey


@pytest.mark.parametrize(
    "case",
    [
        "absent",
        "override",
        "alias",
        "twice",
        "other_use",
        "not_speed",
        "second_action",
        "no_discard",
        "counted",
        "not_screened",
        "different_field",
        "different_prefix",
        "zero",
        "later_declaration",
        "long_duration",
        "mixed_logic",
        "script",
    ],
)
def test_no_inference_when_evidence_is_missing_or_conflicts(case):
    data, flow, branch, test = example()
    declaration = flow[0]["EmbeddedData"]
    reason, end = branch["Flow"]
    if case == "absent":
        flow.pop(0)
    elif case == "override":
        declaration[0].update(Type="Custom", Value="7")
    elif case == "alias":
        declaration.append(dict(Field=test["LeftOperand"].lower(), Type="Recipient"))
    elif case == "twice":
        declaration.append(deepcopy(declaration[0]))
    elif case == "other_use":
        data["SurveyElements"][0]["Payload"]["QuestionText"] = (
            "${e://Field/Q_TotalDruation}"
        )
    elif case == "not_speed":
        reason["EmbeddedData"][0]["Value"] = "ineligible"
    elif case == "second_action":
        reason["EmbeddedData"].append(dict(Type="Custom", Field="offer", Value="1"))
    elif case == "no_discard":
        end["Options"]["IgnoreResponse"] = "No"
    elif case == "counted":
        end["Options"]["CountQuotas"] = "Yes"
    elif case == "not_screened":
        end["Options"]["ResponseFlag"] = "QuotaMet"
    elif case == "different_field":
        test["LeftOperand"] = "Q_TotalDurations"
    elif case == "different_prefix":
        test["LeftOperand"] = "Q_TtoalDuration"
    elif case == "zero":
        test["RightOperand"] = "0"
    elif case == "later_declaration":
        flow.insert(2, flow.pop(0))
    elif case == "long_duration":
        test["Operator"] = "GreaterThan"
    elif case == "mixed_logic":
        branch["BranchLogic"]["0"]["1"] = dict(test, Conjunction="Or")
    elif case == "script":
        data["SurveyElements"][0]["Payload"]["QuestionJS"] = "alert(1)"
    result = import_qsf(data)
    assert not result.elapsed_seconds_field
    assert not any(d.feature == "InferredDurationScreen" for d in result.diagnostics)
