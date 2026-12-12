from collections import Counter

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_stratified_allocation import branch, run


def source(even, conditional=False):
    data = instrument([["gender"], ["a1", "a2"], ["b1", "b2"], ["c1", "c2"], ["end"]])
    root = data["SurveyElements"][-1]["Payload"]
    entry, *arms, end = root["Flow"]
    data["SurveyElements"][0]["Payload"].update(
        QuestionType="MC",
        Selector="SAVR",
        ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "Woman"}, "2": {"Display": "Man"}},
    )
    draw = randomizer(arms, "FL_subset", SubSet=2, EvenPresentation=even)
    root["Flow"] = [
        entry,
        branch("QIDgender", 1, [draw], "FL_branch") if conditional else draw,
        end,
    ]
    return data


@pytest.mark.parametrize("even", [False, True])
def test_reopened_block_subset_preserves_members_and_pages(even):
    report = import_qsf(source(even), allocation_scope="study")
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    (order,) = survey.question_order["block_order"]
    assert order.get("sample_size", 3) == (3 if even else 2)
    allocation = next(
        (p for p in report.assignments if p.get("kind") == "balanced_block_subset"),
        None,
    )
    assert bool(allocation) == even
    observed = set()
    for seed in range(40):
        plan = survey.draw_question_plan(order_seed=seed, sampling_seed=seed)
        args = dict(order=plan["order"], unselected=plan["unselected"])
        answers = {allocation["question"]: "|0|2|"} if even else {}
        page = survey.next_group(answers=answers, **args)
        pages = []
        while not page["is_end"]:
            pages.append(page["question_names"])
            page = survey.next_group(page["group_name"], answers, **args)
        assert pages[0] == ["gender"] and pages[-1] == ["end"]
        middle = [p for p in pages[1:-1] if p[0] in {"a1", "b1", "c1"}]
        assert len(middle) == 2 and all(p == [p[0], p[0][0] + "2"] for p in middle)
        observed.add(tuple(p[0] for p in middle))
    assert len(observed) == (2 if even else 6)


def test_conditional_allocation_counts_only_reached_respondents(tmp_path):
    report = import_qsf(source(True, conditional=True), allocation_scope="study")
    assert not report.diagnostics
    (plan,) = [
        p for p in report.assignments if p.get("kind") == "balanced_block_subset"
    ]
    path = str(tmp_path / "study.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    profiles = [(str(i), "Woman" if i < 6 else "Man", None) for i in range(8)]
    results = run(survey, profiles)
    counts = Counter()
    for row in results:
        included = set()
        for i, names in enumerate((("a1", "a2"), ("b1", "b2"), ("c1", "c2"))):
            answers = [row.answer.get(n) for n in names]
            assert answers in (["ok", "ok"], [None, None])
            if answers[0]:
                included.add(str(i))
        assert row.answer["end"] == "ok"
        recorded = row.answer.get(plan["question"])
        if row.answer["gender"] == "Woman":
            assert len(included) == 2 and included == set(
                recorded.strip("|").split("|")
            )
            counts.update(included)
        else:
            assert not included and recorded is None
    assert counts == {"0": 4, "1": 4, "2": 4}
    events = [
        e
        for b in results.shared_state["bindings"]
        for e in b["events"]
        if e["kind"] == "write"
    ]
    assert len(events) == 6
    retry = run(survey, profiles[:1])
    assert retry[0].answer[plan["question"]] == next(
        r.answer[plan["question"]]
        for r in results
        if r.agent.traits["respondent_id"] == "0"
    )
    assert all(
        e["status"] == "noop"
        for b in retry.shared_state["bindings"]
        for e in b["events"]
        if e["kind"] == "write"
    )
