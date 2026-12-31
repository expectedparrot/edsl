"""A number requested in an ordered group belongs to its moving section."""

from copy import deepcopy
import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def example():
    data = instrument([["a", "a_bonus"], ["b", "b_bonus"], ["last", "last_bonus"]])
    elements = data["SurveyElements"]
    steps = elements[-1]["Payload"]["Flow"]
    groups = []
    for index, page in enumerate(steps):
        key = f"ticket{index}"
        request = dict(
            Type="WebService", FlowID=f"service{index}", Method="GET",
            URL="https://reporting.qualtrics.com/projects/randomNumGen.php",
            RequestParams=[dict(key="min", value="0"), dict(key="max", value="1")],
            ResponseMap=[dict(key="random", value=key)], StringifyValues=index == 1,
        )
        groups.append(dict(Type="Group", FlowID=f"group{index}", Flow=[request, page]))
        test = dict(Type="Expression", LogicType="EmbeddedField", LeftOperand=key,
                    Operator="EqualTo", RightOperand="1")
        elements[index * 2 + 1]["Payload"]["DisplayLogic"] = {
            "Type": "BooleanExpression", "0": {"Type": "If", "0": test},
        }
    steps[:] = [randomizer(groups[:2]), groups[2]]
    return data


def test_integer_requests_move_with_their_questions(tmp_path):
    data = example()
    original = deepcopy(data)
    result = import_qsf(data)
    assert data == original
    assert not any(d.feature in ("Randomizer", "WebService", "DisplayLogic") for d in result.diagnostics)
    assert result.source.flow.children[0].children[0].children[0].raw["Type"] == "WebService"
    result.survey.git.save(tmp_path / "survey.ep", sync_coop=False)
    saved = Survey.git.load(tmp_path / "survey.ep", sync_coop=False)
    draws = [p for p in result.assignments if p["kind"] == "random_integer"]
    assert len(draws) == 3
    for i, (draw, name) in enumerate(zip(draws, ("a", "b", "last"), strict=True)):
        assert draw["group_flow_id"] == f"group{i}"
        assert draw["shuffled_in"] == ("FL_order" if i < 2 else None)
        bonus = name + "_bonus"
        rule, = [r for r in saved.rule_collection if r.before_rule and
                 r.current_q == saved.question_names.index(bonus)]
        for point, expected in [(0.0, 0), (0.5, 1)]:
            value = saved[draw["question"]].answer_question_directly({draw["draw"]: {"answer": point}})["answer"]
            assert value == (str(expected) if i == 1 else expected)
            assert bool(rule.evaluate({draw["question"] + ".answer": value})) == (expected == 0)
    orders = set()
    for seed in range(24):
        names = saved.draw_question_plan(order_seed=seed)["order"]
        orders.add(names.index("a") < names.index("b"))
        for draw, name in zip(draws, ("a", "b", "last"), strict=True):
            start = names.index(draw["draw"])
            assert names[start:start+4] == [draw["draw"], draw["question"], name, name + "_bonus"]
        assert names[-1] == "last_bonus"
    assert orders == {True, False}


@pytest.mark.parametrize("case", ["subset", "duplicate", "collision", "sibling_read", "url", "extra", "jump"])
def test_unsupported_groups_do_not_receive_partial_draws(case):
    data = example()
    elements = data["SurveyElements"]
    order = elements[-1]["Payload"]["Flow"][0]
    a, b = [group["Flow"][0] for group in order["Flow"]]
    if case == "subset":
        order["SubSet"] = 1
    elif case == "duplicate":
        b["FlowID"] = a["FlowID"]
    elif case == "collision":
        b["ResponseMap"][0]["value"] = "Ticket0"
    elif case == "sibling_read":
        elements[1]["Payload"]["DisplayLogic"]["0"]["0"]["LeftOperand"] = "ticket1"
    elif case == "url":
        a["URL"] = "https://example.org/randomNumGen.php"
    elif case == "extra":
        b["Headers"] = [{"key": "test", "value": "opaque"}]
    elif case == "jump":
        elements[-2]["Payload"][0]["BlockElements"][0]["SkipLogic"] = [{"SkipToDestination": "ENDOFSURVEY"}]
    report = import_qsf(data)
    assert not any(p.get("group_flow_id") in ("group0", "group1") for p in report.assignments)
    assert any(d.feature == "WebService" for d in report.diagnostics)


def test_cli_records_stationary_and_shuffled_services(tmp_path):
    src = tmp_path / "groups.qsf"
    src.write_text(json.dumps(example()))
    report = tmp_path / "groups.json"
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(src), "--output", str(tmp_path / "groups.ep"),
        "--report", str(report),
    ])
    assert result.exit_code == 0, result.output
    entries = json.loads(result.stdout)["data"]["grouped_integers"]
    assert entries == json.loads(report.read_text())["grouped_integers"]
    assert [(p["group_flow_id"], p["shuffled_in"]) for p in entries] == [
        ("group0", "FL_order"), ("group1", "FL_order"), ("group2", None),
    ]
