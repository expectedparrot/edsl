"""Navigation in a respondent's own order, for Humanize.

Humanize draws each respondent's question order once, stores it, and asks
EDSL for the next question or page. ``next_question_with_instructions`` and
``next_group`` take that order as ``order=``, and the questions sampling left
out as ``unselected=``. Without them, navigation follows the written order, as
it always has.

Instructions keep their written slots. EDSL refuses instructions inside a
shuffled region, so an instruction just before the region shows before
whichever question comes first for this respondent.
"""

import pytest

from edsl import Instruction, QuestionFreeText, Survey
from edsl.surveys.base import EndOfSurvey
from edsl.surveys.exceptions import SurveyError


def q(name):
    return QuestionFreeText(question_name=name, question_text=f"{name}?")


BLOCKS = {"A": ["a1", "a2"], "B": ["b1", "b2"], "C": ["c1"]}
# One respondent's order: C, then B, then A.
ORDER = ["intro", "screen", "gate", "c1", "b1", "b2", "a1", "a2", "debrief"]


def standard():
    """welcome | intro screen gate | before_blocks | A B C | after_blocks | debrief"""
    return Survey(
        [
            Instruction(name="welcome", text="Welcome."),
            q("intro"),
            q("screen"),
            q("gate"),
            Instruction(name="before_blocks", text="Now some sections."),
            q("a1"),
            q("a2"),
            q("b1"),
            q("b2"),
            q("c1"),
            Instruction(name="after_blocks", text="Nearly done."),
            q("debrief"),
        ]
    )


def shuffled(survey):
    return survey.randomize_block_order("sections", BLOCKS)


def name(item):
    if item is EndOfSurvey:
        return None
    return getattr(item, "question_name", None) or item.name


def walk(survey, answers=None, **kwargs):
    """Every item shown, answering each question from ``answers``."""
    answers = answers or {}
    context = {}
    shown = []
    item = survey.next_question_with_instructions(None, context, **kwargs)
    while item is not EndOfSurvey:
        shown.append(name(item))
        assert len(shown) < 50, shown
        if hasattr(item, "question_name"):
            context[f"{item.question_name}.answer"] = answers.get(
                item.question_name, "ok"
            )
        item = survey.next_question_with_instructions(item, context, **kwargs)
    return shown


def questions_only(shown, survey):
    return [n for n in shown if n in survey.question_names]


# ---------------------------------------------------------------------------
# One question at a time
# ---------------------------------------------------------------------------


def test_without_an_order_navigation_is_unchanged():
    survey = shuffled(standard())
    assert walk(survey) == [
        "welcome", "intro", "screen", "gate", "before_blocks",
        "a1", "a2", "b1", "b2", "c1",
        "after_blocks", "debrief",
    ]  # fmt: skip


def test_questions_follow_the_respondents_order():
    assert walk(shuffled(standard()), order=ORDER) == [
        "welcome", "intro", "screen", "gate", "before_blocks",
        "c1", "b1", "b2", "a1", "a2",
        "after_blocks", "debrief",
    ]  # fmt: skip


def test_an_instruction_before_the_region_shows_before_whichever_block_is_first():
    survey = shuffled(standard())
    context = {f"{n}.answer": "ok" for n in ["intro", "screen", "gate"]}
    item = survey.next_question_with_instructions("gate", context, order=ORDER)
    assert name(item) == "before_blocks"
    item = survey.next_question_with_instructions(item, context, order=ORDER)
    assert name(item) == "c1"


def test_the_current_item_can_be_given_by_name():
    survey = shuffled(standard())
    context = {f"{n}.answer": "ok" for n in ORDER[:5]}
    assert name(survey.next_question_with_instructions("b1", context, order=ORDER)) == "b2"
    assert name(survey.next_question_with_instructions("b2", context, order=ORDER)) == "a1"


def test_after_the_last_block_shown_comes_the_instruction_after_the_region():
    survey = shuffled(standard())
    context = {f"{n}.answer": "ok" for n in ORDER[:-1]}
    item = survey.next_question_with_instructions("a2", context, order=ORDER)
    assert name(item) == "after_blocks"


def test_a_skip_rule_passes_over_its_question_in_the_respondents_order():
    survey = standard().add_skip_rule("b2", "{{ b1.answer }} == 'No'")
    survey = shuffled(survey)
    shown = questions_only(walk(survey, {"b1": "No"}, order=ORDER), survey)
    assert shown == ["intro", "screen", "gate", "c1", "b1", "a1", "a2", "debrief"]


def test_a_stop_rule_ends_at_its_place_in_the_respondents_order():
    survey = standard().add_stop_rule("b1", "{{ b1.answer }} == 'stop'")
    survey = shuffled(survey)
    shown = questions_only(walk(survey, {"b1": "stop"}, order=ORDER), survey)
    # In written order, stopping at b1 would have shown a1 and a2 first.
    assert shown == ["intro", "screen", "gate", "c1", "b1"]


def test_a_jump_over_the_whole_region_lands_after_it():
    survey = standard().add_rule("gate", "{{ gate.answer }} == 'out'", "debrief")
    survey = shuffled(survey)
    shown = questions_only(walk(survey, {"gate": "out"}, order=ORDER), survey)
    assert shown == ["intro", "screen", "gate", "debrief"]


def test_resuming_from_an_instruction_uses_the_respondents_order():
    survey = shuffled(standard())
    context = {f"{n}.answer": "ok" for n in ORDER[:-1]}
    item = survey.next_question_with_instructions("after_blocks", context, order=ORDER)
    assert name(item) == "debrief"


def test_shuffled_questions_inside_a_block_follow_the_order():
    survey = shuffled(standard()).randomize_question_order("A", BLOCKS["A"])
    order = ["intro", "screen", "gate", "a2", "a1", "b1", "b2", "c1", "debrief"]
    shown = questions_only(walk(survey, order=order), survey)
    assert shown == order


def test_an_order_that_does_not_list_every_question_is_refused():
    survey = shuffled(standard())
    with pytest.raises(SurveyError, match="order"):
        survey.next_question_with_instructions(None, {}, order=ORDER[:-1])


# ---------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------


def sampled():
    survey = Survey([q(n) for n in ["intro", "s1", "s2", "s3", "follow", "debrief"]])
    survey.add_skip_rule("follow", "{{ s2.answer }} != 'yes'")
    return survey.sample_questions(["s1", "s2", "s3"], 2)


def test_unselected_questions_are_never_shown():
    survey = sampled()
    shown = walk(survey, {"s2": "yes"}, unselected=["s1"])
    assert shown == ["intro", "s2", "s3", "follow", "debrief"]


def test_a_rule_reading_an_unselected_question_sees_no_answer():
    # s2 wasn't asked, so its answer is None, and None != 'yes'.
    shown = walk(sampled(), unselected=["s2"])
    assert shown == ["intro", "s1", "s3", "debrief"]


def test_unselected_questions_may_be_left_in_or_out_of_the_order():
    survey = sampled()
    full = ["intro", "s1", "s2", "s3", "follow", "debrief"]
    trimmed = ["intro", "s1", "s3", "follow", "debrief"]
    assert walk(survey, order=full, unselected=["s2"]) == walk(
        survey, order=trimmed, unselected=["s2"]
    )


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


def paged():
    """intro page | before_blocks | pages A B C | end page"""
    survey = Survey(
        [
            q("intro"),
            Instruction(name="before_blocks", text="Now some sections."),
            q("a1"),
            q("a2"),
            q("b1"),
            q("b2"),
            q("c1"),
            q("debrief"),
        ]
    )
    for page, (first, last) in {
        "page_intro": ("intro", "intro"),
        "page_a": ("a1", "a2"),
        "page_b": ("b1", "b2"),
        "page_c": ("c1", "c1"),
        "page_end": ("debrief", "debrief"),
    }.items():
        survey = survey.add_question_group(first, last, page)
    return survey


PAGE_ORDER = ["intro", "c1", "b1", "b2", "a1", "a2", "debrief"]


def pages(survey, answers=None, **kwargs):
    """(page name, item names) for every page shown."""
    answers = answers or {}
    context = {}
    shown = []
    page = survey.next_group(None, context, **kwargs)
    while not page["is_end"]:
        shown.append((page["group_name"], [name(item) for item in page["items"]]))
        assert len(shown) < 20, shown
        for question in page["question_names"]:
            context[f"{question}.answer"] = answers.get(question, "ok")
        page = survey.next_group(page["group_name"], context, **kwargs)
    return shown


def test_pages_without_an_order_are_unchanged():
    survey = shuffled(paged())
    assert [p for p, _ in pages(survey)] == [
        "page_intro", "page_a", "page_b", "page_c", "page_end",
    ]  # fmt: skip


def test_pages_follow_the_respondents_order():
    assert pages(shuffled(paged()), order=PAGE_ORDER) == [
        ("page_intro", ["intro"]),
        ("page_c", ["before_blocks", "c1"]),
        ("page_b", ["b1", "b2"]),
        ("page_a", ["a1", "a2"]),
        ("page_end", ["debrief"]),
    ]


def test_a_skipped_question_leaves_the_rest_of_its_page():
    survey = paged().add_skip_rule("b2", "{{ intro.answer }} == 'short'")
    shown = dict(pages(shuffled(survey), {"intro": "short"}, order=PAGE_ORDER))
    assert shown["page_b"] == ["b1"]


def test_a_page_with_nothing_left_is_passed_over_and_its_instruction_moves_on():
    survey = paged().add_skip_rule("c1", "{{ intro.answer }} == 'short'")
    shown = pages(shuffled(survey), {"intro": "short"}, order=PAGE_ORDER)
    assert shown[:2] == [
        ("page_intro", ["intro"]),
        ("page_b", ["before_blocks", "b1", "b2"]),
    ]


def test_a_stop_rule_on_a_page_ends_in_the_respondents_order():
    survey = paged().add_stop_rule("b1", "{{ b1.answer }} == 'stop'")
    shown = pages(shuffled(survey), {"b1": "stop"}, order=PAGE_ORDER)
    assert [p for p, _ in shown] == ["page_intro", "page_c", "page_b"]


def test_a_shuffled_page_lists_its_questions_in_the_respondents_order():
    survey = shuffled(paged()).randomize_question_order("A", BLOCKS["A"])
    order = ["intro", "a2", "a1", "b1", "b2", "c1", "debrief"]
    shown = dict(pages(survey, order=order))
    assert shown["page_a"] == ["before_blocks", "a2", "a1"]


def test_the_next_page_after_a_named_page_follows_the_order():
    survey = shuffled(paged())
    context = {f"{n}.answer": "ok" for n in ["intro", "c1", "b1", "b2"]}
    page = survey.next_group("page_b", context, order=PAGE_ORDER)
    assert page["group_name"] == "page_a"
    assert page["question_names"] == ["a1", "a2"]


def test_group_preview_waits_for_current_page_before_testing_later_rules(monkeypatch):
    survey = Survey([q("gate"), q("hidden"), q("follow"), q("end")])
    survey.add_question_group("gate", "hidden", "first")
    survey.add_question_group("follow", "end", "second")
    survey.add_skip_rule("hidden", "True")
    survey.add_skip_rule("follow", "{{ gate.answer }} == 'skip'")
    rule = next(r for r in survey.rule_collection.non_default_rules if r.current_q == 2)
    evaluate = type(rule).evaluate
    calls = []

    def track(self, answers, *args, **kwargs):
        if self.current_q == 2 and self.before_rule:
            calls.append(answers)
        return evaluate(self, answers, *args, **kwargs)

    monkeypatch.setattr(type(rule), "evaluate", track)
    order = survey.question_names
    assert survey.next_group(order=order)["question_names"] == ["gate"]
    assert not calls
    page = survey.next_group("first", {"gate": "skip"}, order=order)
    assert calls and page["question_names"] == ["end"]


def test_reused_sequence_only_reuses_layout_and_respects_edited_answers(monkeypatch):
    from edsl.surveys.ordered_route import RespondentSequence

    survey = Survey([q("intro"), q("omitted"), q("follow"), q("end")])
    for name in survey.question_names:
        survey.add_question_group(name, name, name + "_page")
    survey.add_skip_rule("follow", "{{ intro.answer }} == 'skip'")
    survey.add_stop_rule("follow", "{{ follow.answer }} == 'stop'")
    sequence = RespondentSequence(survey, ["intro", "follow", "end"], ["omitted"])
    calls = []
    reaches = sequence.route.reaches

    def track(name, answers):
        calls.append(name)
        return reaches(name, answers)

    monkeypatch.setattr(sequence.route, "reaches", track)
    answers = {"intro": "ask", "follow": "stop"}
    first = sequence.next_page(None, answers)
    follow = sequence.next_page(first["group_name"], answers, current_group_reached=True)
    assert follow["question_names"] == ["follow"]
    assert sequence.next_page(follow["group_name"], answers, current_group_reached=True)["is_end"]
    assert not calls
    # The old page is no longer reachable after Back. Its stop rule cannot fire.
    answers["intro"] = "skip"
    assert sequence.next_page("follow_page", answers)["question_names"] == ["end"]
    assert calls == ["follow"]
    assert sequence.next_page("intro_page", answers)["question_names"] == ["end"]


def test_known_group_still_checks_multi_item_pages():
    from edsl.surveys.ordered_route import RespondentSequence

    survey = Survey([q("first"), q("hidden"), q("last")])
    survey.add_question_group("first", "hidden", "start")
    survey.add_question_group("last", "last", "finish")
    survey.add_skip_rule("hidden", "True")
    survey.add_stop_rule("hidden", "{{ hidden.answer }} == 'stop'")
    sequence = RespondentSequence(survey, survey.question_names)
    answers = {"hidden": "stop"}
    page = sequence.next_page(None, answers)
    assert page["question_names"] == ["first"]
    assert sequence.next_page("start", answers, current_group_reached=True)["question_names"] == ["last"]


@pytest.mark.parametrize("decision", ["stop", "go"])
def test_forward_walk_reuses_multi_item_page_and_checks_exit(monkeypatch, decision):
    from edsl.surveys.ordered_route import RespondentSequence

    survey = Survey([q("gate"), q("picture"), q("decision"), q("feedback")])
    survey.add_question_group("gate", "gate", "screen")
    survey.add_question_group("picture", "decision", "task")
    survey.add_question_group("feedback", "feedback", "result")
    survey.add_rule("gate", "{{ gate.answer }} == 'skip'", "feedback")
    survey.add_stop_rule("decision", "{{ decision.answer }} == 'stop'")
    sequence = RespondentSequence(survey, survey.question_names)
    answers = {"gate": "ask", "decision": decision}
    expected = sequence.next_page("task", answers)
    assert expected["is_end"] == (decision == "stop")
    if decision == "go":
        assert expected["question_names"] == ["feedback"]

    calls = []
    reaches = sequence.route.reaches

    def track(name, answers):
        calls.append(name)
        return reaches(name, answers)

    monkeypatch.setattr(sequence.route, "reaches", track)
    screen = sequence.next_page(None, answers)
    task = sequence.next_page(screen["group_name"], answers, current_group_reached=True)
    assert task["question_names"] == ["picture", "decision"]
    assert sequence.next_page("task", answers, current_group_reached=True) == expected
    assert not calls

    # After Back the answer on the skipped page must no longer end the survey.
    answers["gate"] = "skip"
    assert sequence.next_page("task", answers)["question_names"] == ["feedback"]
    assert calls == ["picture", "decision"]


def test_forward_walk_honors_stop_before_last_item_in_shuffled_page():
    from edsl.surveys.ordered_route import RespondentSequence

    survey = Survey([q("one"), q("two"), q("last")])
    survey.add_question_group("one", "two", "pair")
    survey.add_question_group("last", "last", "finish")
    survey.add_stop_rule("two", "{{ two.answer }} == 'stop'")
    sequence = RespondentSequence(survey, ["two", "one", "last"])
    answers = {"two": "stop"}
    assert sequence.next_page(None, answers)["question_names"] == ["two", "one"]
    assert sequence.next_page("pair", answers, current_group_reached=True)["is_end"]
