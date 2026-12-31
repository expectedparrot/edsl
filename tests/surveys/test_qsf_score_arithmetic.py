"""Score snapshots, calculated thresholds, and skipped recomputations."""

from copy import deepcopy
import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_conditional_literals import conditional_source
from tests.surveys.test_qsf_scored_fields import score_source


def fields(flow_id, **values):
    return dict(Type="EmbeddedData", FlowID=flow_id, EmbeddedData=[
        dict(Type="Custom", Field=k, Value=v) for k, v in values.items()
    ])


def percentages():
    data = score_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    raw = flow[1]
    raw["EmbeddedData"] = raw["EmbeddedData"][:1]
    converted = fields(
        "FL_percent",
        score="$e{ round ( ( ${gr://SC_a/Score} - 1*2 ) / ( 2*5 - 2*1 ) * 100, 0 ) }",
    )
    cuts = fields("FL_cuts", cutoff="13")
    flow[1] = dict(Type="Group", FlowID="FL_group", Flow=[raw, converted, cuts])
    for branch in flow[2:4]:
        branch["BranchLogic"]["0"]["0"]["RightOperand"] = "e://Field/cutoff"
    return data, flow, converted


def test_rescaled_score_reloads_and_uses_current_version(tmp_path):
    data, _, _ = percentages()
    original = deepcopy(data)
    report = import_qsf(data)
    assert original == data
    assert not any(d.feature in ("BranchLogic", "EmbeddedData") for d in report.diagnostics)
    raw, converted, cutoff = report.assignments
    assert converted["field_inputs"] == raw["fields"]
    assert converted["score_ranges"] == {"score": [2, 10]}
    path = str(tmp_path / "percent.ep")
    report.survey.git.save(path, sync_coop=False)
    saved = Survey.git.load(path, sync_coop=False)
    first, last = raw["fields"]["score"], converted["fields"]["score"]
    assert saved.question_names.index(first) < saved.question_names.index(last)
    # Exact halves in both directions, reverse coding, a skipped matrix and a partial grid.
    for answers, total, percent in [
        ({"A": "High"}, 3, 13), ({"Bob's {item}": "Low"}, -2, -50),
        ({"A": "High", "Bob's {item}": "Low"}, 1, -13), (None, 0, -25),
    ]:
        ctx = {"rating": {"answer": answers}}
        ctx[first] = saved[first].answer_question_directly(ctx)
        assert ctx[first]["answer"] == str(total)
        actual = saved[last].answer_question_directly(ctx)["answer"]
        assert actual == str(percent)
        assert saved.rule_collection.skip_question_before_running(
            saved.question_names.index("yes"), {last: actual}
        ) == (percent < 13)


@pytest.mark.parametrize("case", ["wrong_category", "zero", "base", "extra", "other", "branch", "collision"])
def test_unsafe_rescaling_cannot_leave_raw_score_as_final_value(case):
    data, flow, converted = percentages()
    entry = converted["EmbeddedData"][0]
    if case == "other":
        flow.append(fields("FL_other", score="3"))
    elif case == "branch":
        flow[1]["Flow"].remove(converted)
        flow[2]["Flow"].append(converted)
    elif case == "collision":
        flow.append(fields("FL_case", SCORE="3"))
    else:
        old, new = {
            "wrong_category": ("SC_a", "SC_b"), "zero": ("2*5", "1*2"),
            "base": ("2*1", "3*1"), "extra": ("100", "100 + 1"),
        }[case]
        entry["Value"] = entry["Value"].replace(old, new)
    report = import_qsf(data)
    assert not any(a.get("score_ranges") for a in report.assignments)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_threshold_requires_an_earlier_singleton():
    data, flow, _ = percentages()
    flow.append(flow[1]["Flow"].pop())
    report = import_qsf(data)
    assert any(a.get("score_ranges") for a in report.assignments)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_score_cli_reports_both_names_and_links_to_worked_example(tmp_path):
    data, _, _ = percentages()
    qsf = tmp_path / "scale.qsf"
    qsf.write_text(json.dumps(data))
    runner = CliRunner()
    result = runner.invoke(app, [
        "surveys", "import-qsf", str(qsf), "--output", str(tmp_path / "score.ep")
    ])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)["data"]
    raw, final = summary["score_fields"]
    percent, = summary["score_percentages"]
    assert percent["field_inputs"] == raw["fields"]
    assert percent["fields"] == final["fields"]
    assert percent["score_ranges"] == {"score": [2, 10]}
    assert summary["score_percentage_guide"].endswith("/score-percentages.md")


def test_cumulative_scores_reference_saved_totals_and_score_differences():
    data = score_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[2:2] = [
        fields("FL_sum", points="$e{ ${e://field/score} + e://Field/other }"),
        fields("FL_gap", gap="$e{ 6 - e://Field/points }"),
        fields("FL_goal", goal="$e{ e://Field/gap + 4 }"),
    ]
    report = import_qsf(data)
    assert not any(d.feature == "EmbeddedData" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    context = {"rating": {"answer": {"A": "High"}}}
    expected = {"score": 3, "other": 1, "points": 4, "gap": "2", "goal": "6"}
    for step in report.assignments:
        for key, name in step["fields"].items():
            context[name] = survey[name].answer_question_directly(context)
            assert context[name]["answer"] == expected.pop(key)
    assert not expected


def test_optional_sum_uses_previous_score_on_skip_and_blank_on_missing_input():
    data, flow = conditional_source()
    flow[1]["Flow"] = [fields("FL_flags", a="1", b="0", c="1")]
    flow[2]["Flow"] = [fields("FL_new", site="$e{ e://Field/a + ${e://Field/b} + e://Field/c }")]
    flow.insert(1, fields("FL_old", site="7"))
    flow[-1]["BranchLogic"]["0"]["0"]["RightOperand"] = "2"
    report = import_qsf(data)
    original, flags, total = report.assignments
    survey = Survey.from_dict(report.survey.to_dict())
    question = survey[total["fields"]["site"]]
    ctx = {original["fields"]["site"]: {"answer": "7"}}
    assert question.answer_question_directly(ctx)["answer"] == "7"
    ctx[total["condition_question"]] = {"answer": "taken"}
    for key, name in flags["fields"].items():
        ctx[name] = {"answer": "1" if key != "b" else ""}
    assert question.answer_question_directly(ctx)["answer"] == ""
    ctx[flags["fields"]["b"]] = {"answer": "0"}
    assert question.answer_question_directly(ctx)["answer"] == "2"
