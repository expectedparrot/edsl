"""Quota observations on source pages and on changes to incoming fields."""

from copy import deepcopy
import json

import pytest
from click.testing import CliRunner

from edsl import Agent, Model, Scenario, Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_recipient_quotas import contact_quota
from tests.surveys.test_qsf_direct_quotas import automatic, entry_screen
from tests.surveys.test_qsf_stratified_allocation import answer, branch, run


def updates():
    data, _ = contact_quota()
    root = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "FL")
    root["Flow"].insert(0, dict(Type="EmbeddedData", FlowID="FL_in",
                                EmbeddedData=[dict(Type="Recipient", Field="region")]))
    for i, value in enumerate(("East", "West"), 1):
        root["Flow"].insert(-1, branch("QIDgender", i, [
            dict(Type="EmbeddedData", FlowID=f"FL_field_{i}",
                 EmbeddedData=[dict(Type="Custom", Field="region", Value=value)])
        ], f"FL_arm_{i}"))
    return data


def visit(survey, rid, gender, columns):
    person = Agent(traits=dict(respondent_id=rid, scripted_gender=gender, scripted_age=""))
    person.add_direct_question_answering_method(answer)
    return survey.by(Scenario(columns)).by(person).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0].answer


def test_overwritten_matches_do_not_count_and_unchanged_codes_do_not_read_twice(tmp_path):
    report = import_qsf(updates(), allocation_scope="update")
    plan, = report.quotas
    assert plan["recipient_versions"] == {"region": ["qsf_region", "qsf_region_2", "qsf_region_3"]}
    first, east, west = plan["checks"]
    path = tmp_path / "updates.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, report.humanize_schema)
    changed = visit(survey, "leave", "Man", {"region": "East"})
    assert changed[first["question"]] == "open"
    assert not changed.get(east["question"]) and not changed.get(west["question"])
    assert not changed.get(plan["question"])
    same = visit(survey, "stay", "Woman", {"region": "East"})
    assert same[first["question"]] == "open" and same[plan["question"]] == "counted"
    assert not same.get(east["question"]) and not same.get(west["question"])
    full = visit(survey, "join", "Woman", {"region": "West"})
    assert full[east["question"]] == "met" and full[east["exit_question"]] == "QuotaMet"
    assert not full.get("end") and not full.get(plan["question"])
    closed = visit(survey, "early", "Man", {"region": "East"})
    assert closed[first["exit_question"]] == "QuotaMet" and not closed.get("gender")


def test_cli_identifies_reader_order(tmp_path):
    path = tmp_path / "updates.qsf"
    path.write_text(json.dumps(updates()))
    result = CliRunner().invoke(app, ["surveys", "import-qsf", str(path),
                                     "--allocation-scope", "codes", "--output", str(tmp_path / "out.ep")])
    receipt = json.loads(result.stdout)
    assert receipt["status"] == "ok"
    plan, = receipt["data"]["completion_quotas"]
    assert plan["recipient_versions"]["region"] == [c["after"] for c in plan["checks"]]


@pytest.mark.parametrize("description,accepted", [
    ('<span class="LeftOpDesc">1 group code</span>', True),
    ('<span class="LeftOpDesc">1 Group code</span>', False),
    ("", False),
])
def test_literal_contact_label_needs_editor_evidence(description, accepted):
    data, group = contact_quota()
    group["0"].update(LeftOperand="1 group code", Description=description)
    report = import_qsf(data, allocation_scope="contact")
    if not accepted:
        assert any(d.feature == "Quota" for d in report.diagnostics)
        assert not report.survey._state_before_writes
        return
    plan, = report.quotas
    assert plan["contact_inputs"] == {"1 group code": "qsf_1_group_code"}
    survey = Survey.from_dict(report.survey.to_dict())
    assert not visit(survey, "missing", "Woman", {}).get(plan["question"])
    assert visit(survey, "match", "Man", {"1 group code": "East"})[plan["question"]] == "counted"


def displayed():
    data = entry_screen()
    elements = data["SurveyElements"]
    root = next(e["Payload"] for e in elements if e["Element"] == "FL")
    root["Flow"].pop(1)
    blocks = next(e["Payload"] for e in elements if e["Element"] == "BL")
    blocks[0]["BlockElements"] += [{"Type": "Page Break"}, *blocks[1]["BlockElements"]]
    by_id = {e["PrimaryAttribute"]: e["Payload"] for e in elements if e["Element"] == "SQ"}
    predicate = dict(Type="Expression", LogicType="Quota", QuotaID="QO_A",
                     Operator="QuotaNotMet", LeftOperand="qo://QO_A/QuotaNotMet")
    by_id["QIDgender"]["DisplayLogic"] = {"Type": "BooleanExpression", "0": {"Type": "If", "0": predicate}}
    logic = branch("QIDgender", 1, [], "FL_s")["BranchLogic"]
    logic["0"]["1"] = dict(predicate, Conjunction="And")
    by_id["QIDcontrol"]["DisplayLogic"] = logic
    elements[-1]["Payload"]["Occurrences"] = 1
    return data


def test_page_visibility_reads_do_not_trigger_exit_or_count_stale_text():
    data = displayed()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="visible")
    assert data == original and not any(d.feature in ("Quota", "DisplayLogic") for d in report.diagnostics)
    plan, = report.quotas
    first, second, check = plan["checks"]
    assert [first["display_page"], second["display_page"]] == [1, 2]
    assert check["after"] == "control"
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, report.humanize_schema)
    skip, = [r for r in survey.rule_collection if r.before_rule and
             r.current_q == survey.question_names.index(check["question"])]
    values = {"gender": "Woman", "control": "typed", first["question"]: "open", second["question"]: "open"}
    assert not skip.evaluate(values)
    assert skip.evaluate({**values, "control": ""})
    assert skip.evaluate({**values, first["question"]: "met"})
    assert skip.evaluate({**values, second["question"]: "met"})
    for i, (gender, counted) in enumerate([("Man", False), ("Woman", True), ("Woman", False)]):
        result = run(survey, [(str(i), gender, "")])[0].answer
        assert bool(result.get(plan["question"])) == counted
        assert bool(result.get("gender")) == (i != 2)
        assert not result.get(plan["exit_question"]) and result["end"] == "ok"


def test_malformed_display_locator_cannot_authorize_counter():
    data = displayed()
    q = next(e["Payload"] for e in data["SurveyElements"] if e.get("PrimaryAttribute") == "QIDcontrol")
    q["DisplayLogic"]["0"]["1"]["LeftOperand"] = "qo://wrong/QuotaMet"
    report = import_qsf(data, allocation_scope="invalid")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes


def test_service_output_does_not_shadow_an_unrelated_contact_input():
    from types import SimpleNamespace
    from edsl.interop.qsf.treatment import contact_fields

    service = SimpleNamespace(children=[], raw=dict(Type="WebService", SchemaVersion=0,
                                       ResponseMap=[dict(key="random", value="code")]))
    assert contact_fields(service, {"code", "region"}) == ["region"]
    service.raw["ResponseMap"] = []
    assert contact_fields(service, {"code", "region"}) == []


def test_missing_evidence_for_a_conditional_update_keeps_the_entire_group_in_review():
    data = updates()
    term = data["SurveyElements"][-1]["Payload"]["Logic"]["0"]["0"]
    term.update(Operator="NotEqualTo")
    report = import_qsf(data, allocation_scope="unsupported")
    assert any(d.feature == "Quota" for d in report.diagnostics)
    assert not report.survey._state_before_writes
