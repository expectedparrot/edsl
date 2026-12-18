"""Cross-block row locators and independent shuffles within loop rows."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_loop_rows import row_is, source
from tests.test_cli_qsf import invoke


def alternatives():
    data = source("All")
    data["SurveyEntry"]["SurveyLanguage"] = "EN"
    elements = data["SurveyElements"]
    follow, _, blocks, flow = [e["Payload"] for e in elements]
    follow["DisplayLogic"] = row_is()
    copy = deepcopy(blocks[0])
    copy["ID"] = "BL_copy"
    for element in copy["BlockElements"]:
        if "QuestionID" not in element:
            continue
        original = element["QuestionID"]
        question = deepcopy(next(e for e in elements if e.get("PrimaryAttribute") == original))
        element["QuestionID"] = question["PrimaryAttribute"] = original + "x"
        question["Payload"]["QuestionID"] = original + "x"
        question["Payload"]["DataExportTag"] += "_copy"
        elements.append(question)
    blocks.append(copy)
    flow["Flow"] = [dict(
        Type="BlockRandomizer", FlowID="FL_draw", SubSet=1, EvenPresentation=False,
        Flow=flow["Flow"] + [dict(Type="Block", ID="BL_copy", FlowID="FL_copy")],
    )]
    return data


def test_source_evidence_survives_expansion_and_cli(tmp_path):
    data = alternatives()
    before = deepcopy(data)
    result = import_qsf(data)
    assert data == before
    plan, = [a for a in result.assignments if a.get("recovered_loop_tests")]
    assert plan["block_id"] == "BL_copy"
    assert plan["recovered_loop_tests"] == [dict(
        source_id="QID2x", witness_id="QID2", referenced_block="BL_1",
        row_id="2", draw_id="FL_draw", article_change=False,
    )]
    assert any(d.feature == "LoopReference" and d.source_id == "QID2x" for d in result.diagnostics)
    saved = Survey.from_dict(result.survey.to_dict())
    for row in ("2", "10"):
        name = f"loop_{row}_feedback_copy"
        rule, = [r for r in saved.rule_collection if r.before_rule
                 and r.current_q == saved.question_name_to_index[name]]
        assert f"not ({row == '2'})" in rule.expression
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    output, receipt = invoke(path, tmp_path / "copy.ep")
    assert output.exit_code == 0, output.output
    copy, = [p for p in receipt["data"]["loop_rows"] if p["block_id"] == "BL_copy"]
    assert copy["recovered_loop_tests"] == plan["recovered_loop_tests"]


@pytest.mark.parametrize("change", ["selection", "unknown", "repeated", "wording", "choices",
                                     "different_row", "witness", "article", "hidden", "swapped"])
def test_ambiguous_copies_stay_unresolved(change):
    data = alternatives()
    elements = data["SurveyElements"]
    follow, _, blocks, root, _, clone = [e["Payload"] for e in elements]
    draw = root["Flow"][0]
    cells = blocks[1]["Options"]["LoopingOptions"]["Static"]
    if change == "selection":
        draw["SubSet"] = 2
    elif change == "unknown":
        clone["DisplayLogic"] = row_is(block="BL_missing")
    elif change == "repeated":
        root["Flow"].append(dict(Type="Block", ID="BL_1", FlowID="FL_more"))
    elif change == "wording":
        clone["QuestionText"] = "Another question"
    elif change == "choices":
        clone["Choices"] = {"1": {"Display": "Other"}}
    elif change == "different_row":
        clone["DisplayLogic"] = row_is("10")
    elif change == "witness":
        follow.pop("DisplayLogic")
    elif change == "article":
        cells["2"]["1"] = "a Coffee"
    elif change == "hidden":
        clone["DataVisibility"] = {"Hidden": True}
    else:
        cells["2"], cells["10"] = cells["10"], cells["2"]
    report = import_qsf(data)
    assert not any(p.get("recovered_loop_tests") for p in report.assignments)
    assert any(d.feature == "Looping" and d.source_id == "BL_copy" for d in report.diagnostics)


@pytest.mark.parametrize("advanced", [False, True])
def test_full_shuffle_per_row_preserves_original_ids(advanced):
    data = source("All")
    _, _, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    block = blocks[0]
    del block["BlockElements"][1]
    layout = {"FixedOrder": {"2": "QID2", "14": "QID_old"}, "QuestionsPerPage": 0}
    if advanced:
        layout.update(FixedOrder={"3": "{~Randomized~}", "10": "{~Randomized~}"},
                      RandomizeAll=["QID1", "QID2"])
    block["Options"].update(
        RandomizeQuestions="Advanced" if advanced else "RandomWithXPerPage",
        Randomization={"Advanced": layout},
    )
    report = import_qsf(data)
    saved = Survey.from_dict(report.survey.to_dict())
    assert {p["loop_row"] for p in report.assignments if p["kind"] == "question_order"} == {"2", "10"}
    orders = set()
    for seed in range(40):
        plan = saved.draw_question_plan(order_seed=seed)
        order = plan["order"]
        for pair in (order[:2], order[2:]):
            row = pair[0].split("_")[1]
            assert set(pair) == {f"loop_{row}_consent", f"loop_{row}_feedback"}
        orders.add(tuple(order))
    assert len(orders) == 8


@pytest.mark.parametrize("language", ["EN", "FR"])
def test_consistent_article_insertion_requires_english_and_keeps_local_text(language):
    data = alternatives()
    data["SurveyEntry"]["SurveyLanguage"] = language
    table = data["SurveyElements"][2]["Payload"][1]["Options"]["LoopingOptions"]["Static"]
    for row in table.values():
        row["1"] = "a " + row["1"]
    report = import_qsf(data)
    repairs = [p["recovered_loop_tests"] for p in report.assignments if p.get("recovered_loop_tests")]
    if language == "EN":
        assert repairs[0][0]["article_change"]
        assert report.survey["loop_2_feedback_copy"].question_text == "Why a Coffee?"
    else:
        assert not repairs


def test_fixed_question_after_sparse_shuffle_stays_last():
    data = source("All")
    elements = data["SurveyElements"]
    block = elements[2]["Payload"][0]
    elements.append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=dict(
        QuestionID="QID3", QuestionText="Anything else?", DataExportTag="other",
        QuestionType="TE", Selector="SL",
    )))
    block["BlockElements"][1] = dict(Type="Question", QuestionID="QID3")
    block["Options"].update(
        RandomizeQuestions="Advanced",
        Randomization={"Advanced": dict(
            FixedOrder={"2": "{~Randomized~}", "10": "{~Randomized~}", "14": "QID3"},
            RandomizeAll=["QID1", "QID2"], QuestionsPerPage=0,
        )},
    )
    report = import_qsf(data)
    saved = Survey.from_dict(report.survey.to_dict())
    for seed in range(10):
        order = saved.draw_question_plan(order_seed=seed)["order"]
        assert {order[2], order[5]} == {"loop_2_other", "loop_10_other"}
        assert all(len({n.split("_")[1] for n in row}) == 1 for row in (order[:3], order[3:]))
