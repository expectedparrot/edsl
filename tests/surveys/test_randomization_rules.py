"""Skip, stop and jump rules alongside question order, block order and sampling.

A rule is safe under randomization when it means the same thing in every order a
respondent can be given:

- A skip rule is safe when every question its condition reads is asked before
  the skipped question in every permitted order.
- A stop rule is always safe. It ends the interview at that point in the
  respondent's own order.
- A jump rule is safe when it passes over the same questions in every permitted
  order.
"""

from itertools import permutations

import pytest

from edsl import Model, QuestionFreeText, Survey
from edsl.surveys.base import EndOfSurvey
from edsl.surveys.dag.execution import execution_dependencies
from edsl.surveys.exceptions import SurveyError


def questionnaire(*names):
    return Survey(
        [QuestionFreeText(question_name=n, question_text=f"{n}?") for n in names]
    )


# Fixed start, three moving blocks, fixed end.
NAMES = ["intro", "screen", "gate", "a1", "a2", "a3", "b1", "b2", "c1", "debrief"]
BLOCKS = {"A": ["a1", "a2", "a3"], "B": ["b1", "b2"], "C": ["c1"]}


def standard():
    return questionnaire(*NAMES)


def run(survey, answers):
    """Run one local interview with canned answers and return its Result."""
    canned = {name: answers.get(name, f"reply to {name}") for name in survey.question_names}
    return survey.by(Model("test", canned_response=canned)).run(
        n=1,
        cache=False,
        disable_remote_inference=True,
        disable_remote_cache=True,
        progress_bar=False,
    )[0]


def shown(result):
    """The questions the respondent was actually asked, in the order asked."""
    return result["randomization"]["exposure_order"]


def drawn_orders(survey, draws=96):
    return {
        tuple(survey.draw_question_plan(order_seed=seed)["order"])
        for seed in range(draws)
    }


# The three ways to randomize, each over block A.
def block_order(survey):
    return survey.randomize_block_order("blocks", BLOCKS)


def question_order(survey):
    return survey.randomize_question_order("A", BLOCKS["A"])


def sampling(survey):
    return survey.sample_questions(BLOCKS["A"], 2)


RANDOMIZERS = [block_order, question_order, sampling]


# ---------------------------------------------------------------------------
# 1a. Validation: each rule is checked on its own
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("randomize", RANDOMIZERS)
@pytest.mark.parametrize("rule_first", [True, False])
def test_skip_rule_reading_a_fixed_earlier_question_is_accepted(randomize, rule_first):
    survey = standard()
    if rule_first:
        survey.add_skip_rule("a2", "{{ gate.answer }} != 'Yes'")
        randomize(survey)
    else:
        randomize(survey)
        survey.add_skip_rule("a2", "{{ gate.answer }} != 'Yes'")
    assert len(survey.rule_collection.non_default_rules) == 1


@pytest.mark.parametrize("randomize", RANDOMIZERS)
def test_skip_rule_after_the_region_reading_a_randomized_question_is_accepted(
    randomize,
):
    survey = randomize(standard())
    survey.add_skip_rule("debrief", "{{ a1.answer }} == 'No'")


def test_skip_rule_reading_another_moving_block_is_rejected():
    survey = standard().add_skip_rule("c1", "{{ a1.answer }} == 'x'")
    with pytest.raises(SurveyError, match="'c1' is skipped based on 'a1'"):
        survey.randomize_block_order("blocks", BLOCKS)
    assert survey.question_order["blocks"] == []


def test_skip_rule_reading_another_block_is_accepted_when_every_order_asks_it_first():
    survey = standard().add_skip_rule("c1", "{{ a1.answer }} == 'x'")
    survey.randomize_block_order(
        "blocks", BLOCKS, allowed_orders=[list("ABC"), list("BAC"), list("ACB")],
    )
    with pytest.raises(SurveyError, match="'c1' is skipped based on 'a1'"):
        survey.randomize_block_order("blocks", BLOCKS, allowed_orders=[list("ABC"), list("CAB")])


def test_skip_rule_inside_a_fixed_moving_block_may_read_an_earlier_member():
    survey = standard().add_skip_rule("a2", "{{ a1.answer }} == 'x'")
    survey.randomize_block_order("blocks", BLOCKS)


def test_skip_rule_inside_a_shuffled_block_may_not_read_another_member():
    survey = standard().add_skip_rule("a2", "{{ a1.answer }} == 'x'")
    with pytest.raises(SurveyError, match="'a2' is skipped based on 'a1'"):
        survey.randomize_question_order("A", BLOCKS["A"])
    assert survey.question_order["blocks"] == []


def test_adding_an_unsafe_skip_rule_after_randomizing_is_rejected_and_not_kept():
    survey = standard().randomize_block_order("blocks", BLOCKS)
    with pytest.raises(SurveyError, match="'c1' is skipped based on 'a1'"):
        survey.add_skip_rule("c1", "{{ a1.answer }} == 'x'")
    assert survey.rule_collection.non_default_rules == []


@pytest.mark.parametrize("question", ["intro", "a1", "a2", "b2", "c1", "debrief"])
@pytest.mark.parametrize("randomize", RANDOMIZERS)
def test_stop_rule_is_accepted_anywhere(question, randomize):
    survey = standard().add_stop_rule(question, f"{{{{ {question}.answer }}}} == 'No'")
    randomize(survey)


@pytest.mark.parametrize("randomize", RANDOMIZERS)
def test_jump_within_the_fixed_start_is_accepted(randomize):
    survey = standard().add_rule("intro", "{{ intro.answer }} == 'x'", "gate")
    randomize(survey)


@pytest.mark.parametrize("randomize", RANDOMIZERS)
def test_jump_over_the_whole_randomized_region_is_accepted(randomize):
    # Passes over all of A, B and C, whatever order they come in.
    survey = standard().add_rule("gate", "{{ gate.answer }} == 'out'", "debrief")
    randomize(survey)


def test_jump_within_a_block_that_moves_but_is_not_shuffled_is_accepted():
    survey = standard().add_rule("a1", "{{ a1.answer }} == 'x'", "a3")
    survey.randomize_block_order("blocks", BLOCKS)


def test_jump_within_a_shuffled_block_is_rejected():
    survey = standard().add_rule("a1", "{{ a1.answer }} == 'x'", "a3")
    with pytest.raises(SurveyError, match="'a1' jumps to 'a3'"):
        survey.randomize_question_order("A", BLOCKS["A"])


@pytest.mark.parametrize(
    "source, target",
    [
        ("a1", "b1"),  # from one moving block into another
        ("a3", "b1"),  # next to each other in written order; B can come first
        ("gate", "b1"),  # from the fixed start into the middle of the region
        ("b2", "debrief"),  # passes over C in some orders, A and C in others
    ],
)
def test_jump_that_passes_over_different_questions_in_different_orders_is_rejected(
    source, target
):
    survey = standard().add_rule(source, f"{{{{ {source}.answer }}}} == 'x'", target)
    with pytest.raises(SurveyError, match=f"'{source}' jumps to '{target}'"):
        survey.randomize_block_order("blocks", BLOCKS)


def test_jump_to_end_of_survey_from_a_moving_block_is_accepted():
    survey = standard().add_rule("b1", "{{ b1.answer }} == 'x'", EndOfSurvey)
    survey.randomize_block_order("blocks", BLOCKS)


def test_adding_an_unsafe_jump_after_randomizing_is_rejected_and_not_kept():
    survey = standard().randomize_block_order("blocks", BLOCKS)
    with pytest.raises(SurveyError, match="'a1' jumps to 'b1'"):
        survey.add_rule("a1", "{{ a1.answer }} == 'x'", "b1")
    assert survey.rule_collection.non_default_rules == []


def test_sampling_accepts_a_jump_into_the_pool():
    survey = standard().add_rule("gate", "{{ gate.answer }} == 'x'", "a2")
    survey.sample_questions(BLOCKS["A"], 1)


def test_rules_and_block_order_survive_a_round_trip(tmp_path):
    survey = (
        standard()
        .add_skip_rule("a2", "{{ gate.answer }} != 'Yes'")
        .add_stop_rule("b1", "{{ b1.answer }} == 'No'")
        .add_rule("gate", "{{ gate.answer }} == 'out'", "debrief")
        .randomize_block_order("blocks", BLOCKS)
    )
    for reopened in (
        Survey.from_dict(survey.to_dict()),
        Survey.from_jsonl(survey.to_jsonl()),
    ):
        assert reopened.question_order == survey.question_order
        assert len(reopened.rule_collection.non_default_rules) == 3
    path = tmp_path / "survey.ep"
    survey.git.save(path, sync_coop=False)
    reopened = Survey.git.load(path, sync_coop=False)
    assert reopened.question_order == survey.question_order
    assert len(reopened.rule_collection.non_default_rules) == 3


# ---------------------------------------------------------------------------
# 1b. Dependencies: a question waits only for what its condition reads
# ---------------------------------------------------------------------------

# A fixed pick, then three pages. Each page's follow-up shows only on the
# picked page.
PAGES = {
    "X": ["x_rate", "x_followup"],
    "Y": ["y_rate", "y_followup"],
    "Z": ["z_rate", "z_followup"],
}


def followup_survey():
    names = ["pick", *(q for page in PAGES.values() for q in page), "debrief"]
    survey = questionnaire(*names)
    for page, (_, followup) in PAGES.items():
        survey.add_skip_rule(followup, f"{{{{ pick.answer }}}} != '{page}'")
    return survey


def test_a_skipped_question_waits_only_for_the_questions_its_condition_reads():
    deps = execution_dependencies(followup_survey())
    for _, followup in PAGES.values():
        assert deps.get(followup, set()) == {"pick"}


def test_a_skip_rule_does_not_hold_up_questions_written_after_it():
    deps = execution_dependencies(followup_survey())
    for later in ["y_rate", "y_followup", "z_rate", "z_followup", "debrief"]:
        assert "x_followup" not in deps.get(later, set())


def test_a_stop_rule_still_holds_up_later_questions_when_the_order_is_fixed():
    # Without randomization the runner schedules from these edges, so a stop
    # rule must keep them.
    survey = questionnaire("first", "second", "third").add_stop_rule(
        "first", "{{ first.answer }} == 'No'"
    )
    deps = execution_dependencies(survey)
    assert "first" in deps["second"]
    assert "first" in deps["third"]


@pytest.mark.parametrize("target", [EndOfSurvey, "exit_survey"])
def test_post_answer_decision_waits_for_earlier_inputs_only_in_concurrent_runs(target):
    from edsl import QuestionCompute

    survey = questionnaire("store", "unrelated")
    survey.add_question(QuestionCompute(
        question_name="status", question_text="full", result_type="text",
    ))
    for question in questionnaire("review", "exit_survey").questions:
        survey.add_question(question)
    survey.add_rule("status", "{{ store.answer }} == 'East' and {{ status.answer }} == 'full'", target)

    deps = execution_dependencies(survey)
    assert deps["status"] == {"store"}
    assert "status" in deps["review"]
    assert 0 not in survey.rendering_dag().get(2, ())
    assert "status" not in execution_dependencies(survey, written_order=False)


def test_pages_with_follow_up_skip_rules_can_be_shuffled_into_every_order():
    survey = followup_survey().randomize_block_order("blocks", PAGES)
    orders = drawn_orders(survey)
    pages_seen = {
        tuple(page for q in order for page, qs in PAGES.items() if q == qs[0])
        for order in orders
    }
    assert pages_seen == set(permutations(PAGES))


def test_a_stop_rule_does_not_limit_which_block_orders_are_allowed():
    survey = standard().add_stop_rule("a1", "{{ a1.answer }} == 'No'")
    survey.randomize_block_order("blocks", BLOCKS)
    pages_seen = {
        tuple(b for q in order for b, qs in BLOCKS.items() if q == qs[0])
        for order in drawn_orders(survey)
    }
    assert pages_seen == set(permutations(BLOCKS))


# ---------------------------------------------------------------------------
# 1c. At run time, rules follow the respondent's own order
# ---------------------------------------------------------------------------

STOP_NAMES = ["intro", "a1", "a2", "b1", "b2", "debrief"]
STOP_BLOCKS = {"A": ["a1", "a2"], "B": ["b1", "b2"]}


@pytest.mark.parametrize(
    "order, expected",
    [
        (["B", "A"], ["intro", "b1"]),
        (["A", "B"], ["intro", "a1", "a2", "b1"]),
    ],
)
def test_stop_rule_ends_the_interview_in_the_respondents_order(order, expected):
    survey = questionnaire(*STOP_NAMES).add_stop_rule("b1", "{{ b1.answer }} == 'No'")
    survey.randomize_block_order("blocks", STOP_BLOCKS, allowed_orders=[order])
    result = run(survey, {"b1": "No"})
    assert shown(result) == expected
    assert all(result.answer[q] is None for q in STOP_NAMES if q not in expected)


@pytest.mark.parametrize(
    "order, expected",
    [
        (["X", "Y", "Z"], ["pick", "x_rate", "y_rate", "y_followup", "z_rate", "debrief"]),
        (["Z", "Y", "X"], ["pick", "z_rate", "y_rate", "y_followup", "x_rate", "debrief"]),
    ],
)
def test_follow_up_appears_only_on_the_picked_page_in_any_order(order, expected):
    survey = followup_survey().randomize_block_order("blocks", PAGES, allowed_orders=[order])
    assert shown(run(survey, {"pick": "Y"})) == expected


def test_skip_rule_reading_an_earlier_block_uses_its_answer():
    survey = questionnaire(*STOP_NAMES).add_skip_rule("b1", "{{ a1.answer }} == 'x'")
    survey.randomize_block_order("blocks", STOP_BLOCKS, allowed_orders=[["A", "B"]])
    assert shown(run(survey, {"a1": "x"})) == ["intro", "a1", "a2", "b2", "debrief"]


def test_jump_inside_a_moved_block_continues_in_the_respondents_order():
    names = ["intro", "a1", "a2", "a3", "b1", "debrief"]
    blocks = {"A": ["a1", "a2", "a3"], "B": ["b1"]}
    survey = questionnaire(*names).add_rule("a1", "{{ a1.answer }} == 'skip'", "a3")
    survey.randomize_block_order("blocks", blocks, allowed_orders=[["B", "A"]])
    assert shown(run(survey, {"a1": "skip"})) == ["intro", "b1", "a1", "a3", "debrief"]


def test_jump_over_the_whole_randomized_region():
    survey = standard().add_rule("gate", "{{ gate.answer }} == 'out'", "debrief")
    survey.randomize_block_order("blocks", BLOCKS)
    assert shown(run(survey, {"gate": "out"})) == ["intro", "screen", "gate", "debrief"]


def test_stop_rule_inside_a_shuffled_block_cuts_off_whatever_follows_it():
    survey = standard().add_stop_rule("a2", "{{ a2.answer }} == 'No'")
    survey.randomize_question_order("A", BLOCKS["A"])
    asked = shown(run(survey, {"a2": "No"}))
    assert asked[-1] == "a2"
    assert asked[:3] == ["intro", "screen", "gate"]
    assert set(asked[3:]) <= set(BLOCKS["A"])


# ---------------------------------------------------------------------------
# 1d. Rules and questions left out by sampling
# ---------------------------------------------------------------------------

SAMPLED_NAMES = ["intro", "x", "p", "q", "r"]


def sampled_survey():
    # q is always chosen and p never is: a sample of 1 with q required.
    return questionnaire(*SAMPLED_NAMES)


def sample(survey):
    return survey.sample_questions(["p", "q"], 1, required_questions=["q"])


def asked(result):
    """Questions presented, in written order. Sampling alone doesn't fix the order
    the runner answers independent questions in, so compare which, not when."""
    skipped = set(result["randomization"]["not_presented_questions"])
    return [q for q in SAMPLED_NAMES if q not in skipped]


def test_condition_reading_an_unsampled_question_sees_no_answer():
    survey = sample(sampled_survey().add_skip_rule("r", "{{ p.answer }} != 'Yes'"))
    assert asked(run(survey, {})) == ["intro", "x", "q"]


def test_condition_reading_an_unsampled_question_with_equals_does_not_skip():
    # The trap the docs should warn about: None == 'No' is False.
    survey = sample(sampled_survey().add_skip_rule("r", "{{ p.answer }} == 'No'"))
    assert asked(run(survey, {})) == ["intro", "x", "q", "r"]


def test_stop_rule_on_an_unsampled_question_never_fires():
    survey = sample(sampled_survey().add_stop_rule("p", "True"))
    assert asked(run(survey, {})) == ["intro", "x", "q", "r"]


def test_jump_to_an_unsampled_question_lands_on_the_next_one_asked():
    survey = sample(sampled_survey().add_rule("intro", "{{ intro.answer }} == 'go'", "p"))
    result = run(survey, {"intro": "go"})
    assert asked(result) == ["intro", "q", "r"]
    assert result.answer["x"] is None


@pytest.mark.parametrize("reserved", ["START", "END"])
def test_blocks_named_like_the_region_edges_get_the_same_jump_checks(reserved):
    # The jump passes over different blocks depending on the draw, so it is
    # refused even though a block shares its name with an edge of the region.
    survey = questionnaire("intro", "e1", "b1", "c1", "debrief")
    survey.randomize_block_order(
        "blocks", {reserved: ["e1"], "B": ["b1"], "C": ["c1"]}
    )
    with pytest.raises(SurveyError, match="'intro' jumps to 'e1'"):
        survey.add_rule("intro", "{{ intro.answer }} == 'x'", "e1")
