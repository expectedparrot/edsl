"""Verified panel choices are independent inputs, never implicit negative answers."""

from copy import deepcopy
from itertools import product
import json

import pytest

from edsl import Model, Scenario, ScenarioList, Survey
from edsl.coop.coop_humanize_schema import SurveyHumanizeSchema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke


def screening():
    doc = instrument([["intro"]])
    flow = doc["SurveyElements"][-1]["Payload"]["Flow"]

    def exit_step(key, path):
        return dict(
            Type="EndSurvey", FlowID=key, EndingType="Advanced",
            Options=dict(Advanced="true", SurveyTermination="Redirect",
                         EOSRedirectURL="https://app.cloudresearch.com/Router/" + path),
        )

    def gate(qid, ids, operator, join):
        group = {"Type": "If"}
        for i, cid in enumerate(ids):
            url = f"q://{qid}/SelectableChoice/{cid}"
            group[str(i)] = dict(Type="Expression", LogicType="Question", Operator=operator,
                                 QuestionID=qid, QuestionIDFromLocator=qid, LeftOperand=url,
                                 ChoiceLocator=url, **({"Conjuction": join} if i else {}))
        return dict(Type="Branch", FlowID=f"FL_{qid}", BranchLogic={"Type": "BooleanExpression", "0": group},
                    Flow=[exit_step(f"FL_end_{qid}", "ThankYouNotQualified")])

    flow[:0] = [gate("QID70", [3, 4], "Selected", "Or"), gate("QID80", [5, 6], "NotSelected", "And")]
    flow.extend([
        dict(Type="EmbeddedData", FlowID="FL_aid",
             EmbeddedData=[dict(Field="aid", Type="Recipient", VariableType="String")]),
        exit_step("FL_end", "End?aid=${e://Field/aid}"),
    ])
    return doc, flow


KEYS = ["entry_QID70_3", "entry_QID70_4", "entry_QID80_5", "entry_QID80_6"]


def test_selection_inputs_preserve_each_exit_after_reload(tmp_path):
    doc, _ = screening()
    original = deepcopy(doc)
    report = import_qsf(doc)
    assert report.entry_selection_fields == report.humanize_schema["survey"]["entry_selection_fields"] == KEYS
    assert not report.inactive_branch_sources
    assert [e["flow_id"] for e in report.flow_endings] == ["FL_end_QID70", "FL_end_QID80"]
    first, second = [e["question"] for e in report.flow_endings]
    assert doc == original
    path = str(tmp_path / "entry.ep")
    report.survey.save(path)
    survey = Survey.load(path)
    rows = [dict(zip(KEYS, values)) for values in product([False, True], repeat=4)]
    eligible = rows[1]
    invalid = [{}, *[dict(eligible, entry_QID70_3=v) for v in (None, 0, "False", 1)]]
    answers = survey.by(ScenarioList([
        Scenario(dict(row, ix=i)) for i, row in enumerate(rows + invalid)
    ])).by(Model("test", canned_response="ok")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    assert len(answers) == len(rows) + len(invalid)
    for r in answers:
        i = r.scenario["ix"]
        one = two = admitted = False
        if i < len(rows):
            a, b, c, d = rows[i].values()
            one = a or b
            two = not one and not (c or d)
            admitted = not one and not two
        assert (r.answer.get(first) == "end") == one
        assert (r.answer.get(second) == "end") == two
        assert (r.answer.get("intro") == "ok") == admitted


def test_cli_describes_required_panel_fields(tmp_path):
    source = tmp_path / "input.qsf"
    source.write_text(json.dumps(screening()[0]))
    _, output = invoke(source, tmp_path / "review.ep")
    assert output["data"]["entry_selection_fields"] == KEYS


@pytest.mark.parametrize("change", [
    "local", "operator", "wrong_locator", "other_router", "other_exit", "join", "loop",
    "duplicate", "more_actions", "collision", "not_first", "script", "no_aid", "no_block",
])
def test_dangling_references_are_not_generic_panel_flags(change):
    doc, flow = screening()
    test = flow[1]["BranchLogic"]["0"]["1"]
    if change == "local":
        doc["SurveyElements"][0]["Payload"]["QuestionID"] = "QID80"
        doc["SurveyElements"][0]["PrimaryAttribute"] = "QID80"
        doc["SurveyElements"][-2]["Payload"][0]["BlockElements"][0]["QuestionID"] = "QID80"
    elif change == "operator":
        test["Operator"] = "Displayed"
    elif change == "wrong_locator":
        test["ChoiceLocator"] = "q://QID90/SelectableChoice/6"
    elif change == "other_router":
        flow[-1]["Options"]["EOSRedirectURL"] = "https://example.org/end"
    elif change == "other_exit":
        flow[1]["Flow"][0]["Options"]["EOSRedirectURL"] = "https://example.org/end"
    elif change == "join":
        test["Conjunction"] = "Or"
    elif change == "loop":
        test["QuestionIsInLoop"] = "yes"
    elif change == "duplicate":
        flow[1]["FlowID"] = flow[0]["FlowID"]
    elif change == "more_actions":
        flow[1]["Flow"].append(flow[2])
    elif change == "collision":
        doc["SurveyElements"][0]["Payload"]["DataExportTag"] = KEYS[0]
    elif change == "not_first":
        flow.insert(0, flow.pop(2))
    elif change == "no_block":
        flow.pop(2)
    elif change == "script":
        doc["SurveyElements"][0]["Payload"]["QuestionJS"] = "custom()"
    else:
        flow.pop(-2)
    assert not import_qsf(doc).entry_selection_fields


def test_schema_disallows_duplicate_or_shared_keys():
    for keys in [KEYS * 2, ["unexpected"], ["entry_country"]]:
        with pytest.raises(ValueError):
            SurveyHumanizeSchema(entry_selection_fields=keys, country_code_field="entry_country")
