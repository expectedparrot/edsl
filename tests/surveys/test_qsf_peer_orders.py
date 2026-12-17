"""Parallel blocks can suggest an order without authorizing it."""

from copy import deepcopy
import json

import pytest

from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke


def source(matrix=False):
    size = 3 if matrix else 5
    data = instrument([[f"item{group}_{i}" for i in range(size)] for group in range(4 if matrix else 1)])
    elements = data["SurveyElements"]
    for block in elements[-2]["Payload"]:
        pool = [e["QuestionID"] for e in block["BlockElements"]]
        layout = dict(FixedOrder=["{~Randomized~}"] * size, RandomizeAll=pool, Undisplayed=[],
                      RandomSubSet=[], TotalRandSubset=0, QuestionsPerPage=0)
        block["Options"] = dict(RandomizeQuestions="Advanced", Randomization={"Advanced": layout})
    for i, item in enumerate(elements[:-2]):
        q = item["Payload"]
        if matrix:
            q.update(QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
                     QuestionText=f"Rate group {i % size}", ChoiceOrder=["1", "3"],
                     Choices={"1": {"Display": "Coffee"}, "3": {"Display": "Tea"}},
                     AnswerOrder=["1", "2"], Answers={"1": {"Display": "Low"}, "2": {"Display": "High"}},
                     Randomization={"Type": "None"})
        else:
            q.update(QuestionType="MC", Selector="SAHR", SubSelector="TX", ChoiceOrder=[1, 2, 3, 4, 5],
                     Choices={str(k): {"Display": f"{k}<br>Level {k}"} for k in range(1, 6)})
    elements[0]["Payload"]["Randomization"] = {"Type": "Advanced", "Advanced": None}
    return data


@pytest.mark.parametrize("matrix", [False, True])
def test_proposals_preserve_original_and_require_confirmation(matrix, tmp_path):
    data = source(matrix)
    original = deepcopy(data)
    key = "QIDitem0_0"
    report = import_qsf(data)
    ids = ["1", "3"] if matrix else list("12345")
    assert report.choice_layouts[key] == {"choice_ids": ids, "randomization": None}
    assert report.proposed_choice_layouts == {key: {"choice_ids": ids, "randomization": {"Type": "None"}}}
    assert report.order_evidence[key]["witnesses"] == (
        [f"QIDitem{i}_0" for i in range(1, 4)] if matrix else [f"QIDitem0_{i}" for i in range(1, 5)]
    )
    assert any(d.feature == "Randomization" and d.source_id == key for d in report.diagnostics)
    path = tmp_path / "input.qsf"
    path.write_text(json.dumps(data))
    _, result = invoke(path, tmp_path / "review.ep")
    assert result["data"]["proposed_choice_layouts"] == report.proposed_choice_layouts
    assert result["data"]["order_evidence"] == report.order_evidence
    for order in ("None", "All"):
        confirmed = {key: {"choice_ids": ids, "randomization": {"Type": order}}}
        restored = import_qsf(data, choice_layouts=confirmed)
        assert restored.choice_layouts == confirmed and not restored.proposed_choice_layouts
        assert not any(d.feature == "Randomization" and d.source_id == key for d in restored.diagnostics)
    assert data == original


@pytest.mark.parametrize("change", [
    "one_option", "one_prompt", "inactive", "repeat", "row_order", "conflict", "hidden", "balance", "script",
])
def test_repeated_matrix_witnesses_require_entire_matching_pools(change):
    data = source(True)
    elements = data["SurveyElements"]
    other = elements[10]["Payload"]
    if change == "one_option":
        other["Answers"]["1"]["Display"] = "Maybe"
    elif change == "one_prompt":
        other["QuestionText"] += " today"
    elif change == "inactive":
        elements[-1]["Payload"]["Flow"].pop()
    elif change == "repeat":
        elements[-1]["Payload"]["Flow"].append(dict(elements[-1]["Payload"]["Flow"][-1], FlowID="FL_extra"))
    elif change == "row_order":
        other["ChoiceOrder"].reverse()
    elif change == "conflict":
        elements[9]["Payload"]["Randomization"]["Type"] = "All"
    elif change == "hidden":
        elements[-2]["Payload"][-1]["Options"]["Randomization"]["Advanced"]["Undisplayed"] = ["QIDitem3_1"]
    elif change == "balance":
        elements[0]["Payload"]["Randomization"]["EvenPresentation"] = True
    else:
        other["QuestionJS"] = "/* custom */"
    assert not import_qsf(data).proposed_choice_layouts


@pytest.mark.parametrize("change", ["unnumbered", "reverse_order", "different", "shuffle", "reverse_flag"])
def test_numbered_scale_requires_consistent_visible_positions(change):
    data = source()
    elements = data["SurveyElements"]
    if change == "unnumbered":
        for e in elements[:-2]:
            e["Payload"]["Choices"]["2"]["Display"] = "Low"
    elif change == "reverse_order":
        for e in elements[:-2]:
            e["Payload"]["ChoiceOrder"].reverse()
    elif change == "different":
        elements[3]["Payload"]["Choices"]["1"]["Display"] = "1 Never"
    elif change == "shuffle":
        elements[3]["Payload"]["Randomization"] = {"Type": "All"}
    else:
        elements[0]["Payload"]["Randomization"]["ConsistentScaleReversal"] = True
    assert not import_qsf(data).proposed_choice_layouts
