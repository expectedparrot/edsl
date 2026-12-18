"""Advanced question pools retain their own slots on saved, timed pages."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_page_timers import shuffled_prompts_page


def two_pools(even=True):
    data, block, layout = shuffled_prompts_page()
    block["Options"]["Randomization"]["EvenPresentation"] = even
    layout.update(
        RandomSubSet=["QIDintro", "QIDoutro"],
        TotalRandSubset=2,
        FixedOrder=[
            "{~Randomized~}",
            "{~Randomized~}",
            "QID3",
            "{~SubSet~}",
            "{~SubSet~}",
        ],
    )
    return data, layout


@pytest.mark.parametrize("even", [True, False, "true"])
def test_separate_permutations_with_one_timer(tmp_path, even):
    data, _ = two_pools(even)
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    path = tmp_path / "pools.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    assert len(survey.question_order["blocks"]) == 2
    seen = set()
    for seed in range(24):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        page = survey.next_group(order=order)
        assert page["group_name"] == timer["page"]["group"]
        assert page["question_names"] == order[:4]
        assert set(order[:2]) == {"a", "b"}
        assert set(order[2:4]) == {"intro", "outro"}
        assert order[4:] == ["next_page"]
        seen.add(tuple(order))
    assert len(seen) == 4


@pytest.mark.parametrize(
    "case", ["overlap", "unscoped", "interleaved", "missing", "hidden"]
)
def test_invalid_or_unscoped_second_draw_cannot_activate_the_first(case):
    data, layout = two_pools()
    if case == "overlap":
        layout["RandomSubSet"][1] = "QIDa"
    elif case == "unscoped":
        layout["TotalRandSubset"] = 1
        layout["FixedOrder"].pop()
    elif case == "interleaved":
        slots = layout["FixedOrder"]
        slots[1], slots[3] = slots[3], slots[1]
    elif case == "missing":
        layout["FixedOrder"].pop()
    else:
        layout["Undisplayed"] = ["QIDoutro"]
    report = import_qsf(data, allocation_scope=None if case == "unscoped" else "test")
    assert not report.survey.question_order["blocks"]
    assert not report.assignments
    assert "reason" in report.page_timers[0]


def test_full_even_subset_needs_no_shared_counter():
    data, block, layout = shuffled_prompts_page()
    block["Options"]["Randomization"]["EvenPresentation"] = True
    layout.update(
        RandomSubSet=layout.pop("RandomizeAll"),
        TotalRandSubset=2,
        FixedOrder=["QIDintro", "{~SubSet~}", "QID3", "{~SubSet~}", "QIDoutro"],
    )
    report = import_qsf(data)
    (plan,) = report.assignments
    assert plan["kind"] == "question_order"
    assert plan["questions"] == ["a", "b"]
    assert "timer" in report.page_timers[0]


@pytest.mark.parametrize(
    "case", ["appended", "middle", "excluded", "missing_prompt", "page_size"]
)
def test_only_an_unambiguous_appended_timer_can_be_outside_the_slots(case):
    data, block, layout = shuffled_prompts_page()
    elements = block["BlockElements"]
    if case != "middle":
        elements.append(elements.pop(2))
    layout["FixedOrder"].remove("QID3")
    if case == "excluded":
        layout["Undisplayed"] = ["QID3"]
    elif case == "missing_prompt":
        layout["FixedOrder"].pop()
    elif case == "page_size":
        layout["QuestionsPerPage"] = 2
    report = import_qsf(data)
    if case == "appended":
        assert report.assignments[0]["questions"] == ["a", "b"]
        assert "timer" in report.page_timers[0]
        assert "QID3" not in layout["FixedOrder"]
    else:
        assert "reason" in report.page_timers[0]


@pytest.mark.parametrize("fixed", [False, True])
def test_resolved_layout_replaces_auto_pagination_only_in_its_block(fixed):
    data, _, layout = shuffled_prompts_page()
    if fixed:
        layout.update(
            RandomizeAll=[], FixedOrder=["QIDintro", "QIDa", "QID3", "QIDb", "QIDoutro"]
        )
    elements = data["SurveyElements"]
    elements.append({"Element": "SO", "Payload": {"QuestionsPerPage": "1"}})
    following = next(e["Payload"] for e in elements if e["Element"] == "BL")[1]
    following["BlockElements"].append({"Type": "Question", "QuestionID": "QIDlast"})
    elements.append(
        {
            "Element": "SQ",
            "PrimaryAttribute": "QIDlast",
            "Payload": {
                "QuestionID": "QIDlast",
                "DataExportTag": "last",
                "QuestionType": "TE",
                "Selector": "SL",
                "QuestionText": "Last",
            },
        }
    )
    report = import_qsf(data)
    group = report.page_timers[0]["timer"]["page"]["group"]
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.question_groups[group] == (0, 3)
    assert set(survey.question_groups.values()) == {(0, 3), (4, 4), (5, 5)}


def mixed_page(even, page_size=0):
    data, layout = two_pools(even)
    layout.update(
        TotalRandSubset=1,
        QuestionsPerPage=page_size,
        FixedOrder=["{~Randomized~}", "{~SubSet~}", "{~Randomized~}", "QID3"],
    )
    return data, layout


@pytest.mark.parametrize("even", [True, False])
@pytest.mark.parametrize("page_size", [0, 1, 2, 4])
def test_one_sampled_slot_between_full_shuffle_slots(tmp_path, page_size, even):
    data, _ = mixed_page(even, page_size)
    report = import_qsf(data, allocation_scope="field" if even else None)
    sample, shuffle = report.assignments
    assert sample["kind"] == ("balanced_page_sample" if even else "uniform_page_sample")
    assert sample["companion_order"] == shuffle["name"]
    assert shuffle["questions"] == ["a", "b"]
    assert set(sample["alternatives"]) == {"QIDintro", "QIDoutro"}
    gate = sample["question" if even else "draw"]
    path = tmp_path / "draw.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    timer, = report.page_timers
    seen = set()
    for seed in range(16):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        first, last = [q for q in order if q in ("a", "b")]
        for i, pick in enumerate(["intro", "outro"]):
            page = survey.next_group(order=order)
            served = []
            while not page["is_end"]:
                names = page["question_names"]
                if page["group_name"] == timer["timer"]["page"]["group"]:
                    assert names == (
                        [timer["standalone_message"]] if page_size == 1 else
                        [last] if page_size == 2 else [first, pick, last]
                    )
                served.extend(names)
                page = survey.next_group(
                    page["group_name"], {gate: "QID" + pick if even else .25 + .5 * i}, order=order
                )
            expected = [first, gate, pick, last] if page_size == 1 else [gate, first, pick, last]
            if page_size == 1:
                expected.append(timer["standalone_message"])
            assert served == expected + ["next_page"]
            seen.add((first, pick))
    assert len(seen) == 4
    if even and page_size == 1:
        page = survey.next_group(order=order)
        gate_page = survey.next_group(page["group_name"], {}, order=order)
        assert gate_page["question_names"] == [gate]
        assert survey.next_group(gate_page["group_name"], {gate: ""}, order=order)["is_end"]


@pytest.mark.parametrize("case", ["overlap", "duplicate", "count", "hidden", "timer", "conditional"])
def test_mixed_pool_rejects_ambiguous_membership(case):
    data, layout = mixed_page(True)
    if case == "overlap":
        layout["RandomSubSet"][0] = "QIDa"
    elif case == "duplicate":
        layout["RandomizeAll"] = ["QIDa", "QIDa"]
    elif case == "count":
        layout["TotalRandSubset"] = 2
    elif case == "hidden":
        layout["Undisplayed"] = ["QIDintro"]
    elif case == "timer":
        layout["RandomizeAll"][0] = "QID3"
        layout["FixedOrder"][-1] = "QIDb"
    else:
        data["SurveyElements"][1]["Payload"]["DisplayLogic"] = {"Type": "BooleanExpression"}
    report = import_qsf(data, allocation_scope="study")
    assert not report.survey.question_order["blocks"]
    assert not report.assignments
    assert any(d.feature == "RandomizeQuestions" for d in report.diagnostics)


def test_moving_stop_cannot_become_a_stationary_gate():
    from edsl import QuestionFreeText
    from edsl.surveys.exceptions import SurveyError

    for source, answer in [("left", "left"), ("gate", "left")]:
        survey = Survey([
            QuestionFreeText(question_name=n, question_text=n) for n in ("left", "gate", "right")
        ])
        for name in survey.question_names:
            survey.add_question_group(name, name, name + "_page")
        survey.add_stop_rule(source, "{{ " + answer + ".answer }} == 'stop'")
        with pytest.raises(SurveyError):
            survey.randomize_question_order("slots", ["left", "right"], fixed_page_slots=True)


def test_full_pools_validate_together_inside_a_section_shuffle(monkeypatch):
    from edsl.interop.qsf.importer import _Compiler
    from tests.surveys.test_qsf_native_randomization import instrument, set_options, shuffle

    groups = [("a", "b", "c", "d"), ("j", "k", "l", "m")]
    data = instrument(groups)
    for i, group in enumerate(groups):
        advanced = set_options(data, group, index=i)["Randomization"]["Advanced"]
        advanced.update(
            RandomizeAll=["QID" + n for n in group[:2]],
            RandomSubSet=["QID" + n for n in group[2:]],
            TotalRandSubset=2,
            FixedOrder=["{~Randomized~}"] * 2 + ["{~SubSet~}"] * 2,
        )
    shuffle(data)
    batches = []
    install = Survey._add_question_orders

    def record(survey, orders):
        orders = list(orders)
        batches.append(len(orders))
        return install(survey, orders)

    monkeypatch.setattr(Survey, "_add_question_orders", record)
    batched = import_qsf(data)
    assert batches == [4]
    monkeypatch.setattr(_Compiler, "install_page_shuffles", lambda self, survey: False)
    original = import_qsf(data)
    assert batches == [4, 1, 1, 1, 1]
    assert batched.survey.to_dict() == original.survey.to_dict()
    assert batched.assignments == original.assignments
    assert not batched.diagnostics
    for seed in range(20):
        assert batched.survey.draw_question_plan(
            order_seed=seed
        ) == original.survey.draw_question_plan(order_seed=seed)


def test_invalid_batch_leaves_the_order_unchanged():
    from edsl import QuestionFreeText
    from edsl.surveys.exceptions import SurveyError

    survey = Survey([QuestionFreeText(name, name) for name in "abcd"])
    before = survey.question_order
    with pytest.raises(SurveyError):
        survey._add_question_orders(
            [("first", ["a", "b"], False), ("second", ["c", "missing"], False)]
        )
    assert survey.question_order == before


def test_failed_batch_retries_independent_pages(monkeypatch):
    from edsl.surveys.exceptions import SurveyError
    from tests.surveys.test_qsf_native_randomization import instrument, set_options

    groups = [("a", "b"), ("c", "d")]
    data = instrument(groups)
    for i, group in enumerate(groups):
        set_options(data, group, index=i)["Randomization"]["Advanced"].update(
            QuestionsPerPage=0
        )
    install = Survey._add_question_orders
    batches = []

    def fail_second(survey, orders):
        orders = list(orders)
        batches.append(len(orders))
        if any("c" in members for _, members, _ in orders):
            raise SurveyError("Rejected test pool")
        return install(survey, orders)

    monkeypatch.setattr(Survey, "_add_question_orders", fail_second)
    report = import_qsf(data)
    assert batches == [2, 1, 1]
    assert [p["questions"] for p in report.assignments] == [["a", "b"]]
    assert any("Rejected test pool" in d.message for d in report.diagnostics)
    assert len(report.survey.question_order["blocks"]) == 1
