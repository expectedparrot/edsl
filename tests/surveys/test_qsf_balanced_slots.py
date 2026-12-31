"""Sampling over page breaks and around fixed prompts must use one reservation."""

from collections import Counter
from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_balanced_allocation import run
from tests.surveys.test_qsf_native_randomization import instrument, set_options


SLOT = "{~SubSet~}"


def bank():
    data = instrument([["intro", "a", "b", "c", "d", "e", "check"]])
    config = set_options(data, "abcde", 4)["Randomization"]
    config["EvenPresentation"] = True
    config["Advanced"].update(
        QuestionsPerPage=3,
        FixedOrder=["QIDintro", SLOT, SLOT, SLOT, "QIDcheck", SLOT],
    )
    return data, config["Advanced"]


def test_partition_one_reservation_and_preserve_fixed_prompts(tmp_path):
    data, _ = bank()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="study")
    assert original == data
    assert not report.diagnostics
    plan, = [p for p in report.assignments if p["kind"] == "balanced_slot_sample"]
    assert [r["count"] for r in plan["runs"]] == [2, 1, 1]
    path = tmp_path / "sample.ep"
    report.survey.save(str(path))
    survey = Survey.load(str(path))
    assert survey.to_dict() == report.survey.to_dict()
    assert plan["slot_pages"][0][0] == "intro"
    assert plan["slot_pages"][1][5] == "check"
    counts = Counter()
    for row in run(survey, [f"r{i}" for i in range(5)]):
        selected = row.answer[plan["question"]].strip("|").split("|")
        assert len(set(selected)) == len(selected) == 4
        counts.update(selected)
        for record in plan["runs"]:
            start = record["offset"]
            expected = set(selected[start:start + record["count"]])
            assert {key for key, name in record["members"].items() if row.answer.get(name)} == expected
        assert row.answer["intro"] and row.answer["check"]
    assert sorted(counts.values()) == [4] * 5


@pytest.mark.parametrize("case", ["duplicate", "count", "condition", "timer", "lost_fixed", "scope"])
def test_ambiguous_banks_still_require_review(case):
    data, layout = bank()
    if case == "duplicate":
        layout["RandomSubSet"][-1] = "QIDa"
    if case == "count":
        layout["TotalRandSubset"] = 3
    if case == "condition":
        data["SurveyElements"][1]["Payload"]["DisplayLogic"] = {"unknown": True}
    if case == "timer":
        data["SurveyElements"][1]["Payload"].update(QuestionType="Timing", Selector="PageTimer")
    if case == "lost_fixed":
        layout["FixedOrder"].pop(4)
    report = import_qsf(data, allocation_scope=None if case == "scope" else "study")
    assert any(d.feature == "RandomizeQuestions" for d in report.diagnostics)
    assert not any(p["kind"] == "balanced_slot_sample" for p in report.assignments)


def test_parallel_page_needed_to_infer_fixed_tail():
    data = instrument([[f"{key}{i}" for key in "abct"] for i in range(2)])
    for i in range(2):
        config = set_options(data, [f"a{i}", f"b{i}"], 1, index=i)["Randomization"]
        config["EvenPresentation"] = True
        config["Advanced"].update(QuestionsPerPage=0, FixedOrder=[SLOT, f"QIDc{i}"])
        tail = data["SurveyElements"][4*i+3]["Payload"]
        tail.update(
            QuestionType="MC", Selector="SAVR", QuestionText="Check",
            Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}}, ChoiceOrder=[1, 2],
        )
    config["Advanced"]["FixedOrder"].append("QIDt1")
    report = import_qsf(data, allocation_scope="test")
    plan, = [p for p in report.assignments if p.get("recovered_slots")]
    assert plan["recovered_slots"] == {"appended_sample_tail": "QIDt0", "witness_block": "BL_1"}
    assert plan["page_questions"][-1] == "t0"
    tail["QuestionText"] = "Different"
    assert not any(p.get("recovered_slots") for p in import_qsf(data, allocation_scope="test").assignments)
