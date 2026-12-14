from itertools import permutations
import random

import pytest

from edsl import Agent, Model, QuestionFreeText, Results, Survey
from edsl.instructions import Instruction
from edsl.surveys.exceptions import SurveyError


BLOCKS = {"A": ["a1", "a2"], "B": ["b"], "C": ["c1", "c2", "c3"]}
NAMES = ["intro", "a1", "a2", "b", "c1", "c2", "c3", "debrief"]


def questionnaire():
    return Survey(
        [QuestionFreeText(question_name=q, question_text=f"{q}?") for q in NAMES]
    )


def expected(order):
    return ["intro", *(q for block in order for q in BLOCKS[block]), "debrief"]


def test_all_permutations_and_independent_within_block_draw():
    survey = questionnaire().randomize_block_order("blocks", BLOCKS)
    shuffled = (
        questionnaire()
        .randomize_question_order("A", BLOCKS["A"])
        .randomize_block_order("blocks", BLOCKS)
    )
    sequences = set()
    internal = set()
    for seed in range(64):

        def draw(s):
            return s.draw_question_plan(order_seed=seed)["order"]

        names = draw(survey)
        order = tuple(sorted(BLOCKS, key=lambda b: names.index(BLOCKS[b][0])))
        sequences.add(order)
        assert names == expected(order)
        alternate = draw(shuffled)
        start = names.index("a1")
        internal.add(tuple(alternate[start : start + 2]))
        assert alternate[:start] == names[:start]
        assert alternate[start + 2 :] == names[start + 2 :]
    assert sequences == set(permutations(BLOCKS))
    assert internal == {("a1", "a2"), ("a2", "a1")}
    assert (
        shuffled.question_order
        == survey.randomize_question_order("A", BLOCKS["A"]).question_order
    )


def test_one_job_one_results_with_order_and_stable_answers(tmp_path, monkeypatch):
    survey = questionnaire().randomize_block_order(
        "blocks", BLOCKS, allowed_orders=[list("BCA"), list("CBA")],
    )
    answers = {name: f"reply to {name}" for name in NAMES}
    job = survey.by(Agent()).by(
        [Model("test", temperature=t, canned_response=answers) for t in (0.1, 0.9)]
    )
    monkeypatch.setattr(
        "edsl.surveys.question_plan.secrets.randbits", random.Random(17).getrandbits
    )
    results = job.run(
        n=4,
        cache=False,
        disable_remote_inference=True,
        disable_remote_cache=True,
        progress_bar=False,
    )
    assert len(results) == 8
    assert survey.question_names == NAMES
    seen = {}
    for row in results:
        record = row["randomization"]
        assert list(record["planned_block_order"]) == ["blocks"]
        order = record["planned_block_order"]["blocks"]
        assert row.answer == answers
        assert (
            expected(order)
            == record["planned_question_order"]
            == record["exposure_order"]
        )
        seen.setdefault(record["assignment_id"], []).append("".join(order))
    assert len(seen) == 4
    assert all(len(pair) == 2 and pair[0] == pair[1] for pair in seen.values())
    assert {pair[0] for pair in seen.values()} == {"BCA", "CBA"}
    path = tmp_path / "results.ep"
    results.git.save(path)
    reopened = Results.git.load(path)
    assert (
        reopened.select("randomization.planned_block_order").to_list()
        == results.select("randomization.planned_block_order").to_list()
    )
    assert reopened.survey.question_order == survey.question_order


def test_round_trips_and_edits(tmp_path):
    survey = questionnaire().randomize_block_order("blocks", BLOCKS, allowed_orders=[list("CBA")])
    assert Survey.from_dict(survey.to_dict()).question_order == survey.question_order
    assert Survey.from_jsonl(survey.to_jsonl()).question_order == survey.question_order
    path = tmp_path / "survey.ep"
    survey.git.save(path)
    assert Survey.git.load(path).question_order == survey.question_order
    assert survey.subset(*NAMES[1:-1]).question_order == survey.question_order
    assert survey.subset("intro", "debrief").question_order["blocks"] == []
    with pytest.raises(SurveyError, match="only part"):
        survey.subset("a1", "a2", "b")
    renamed = survey.rename({"b": "bee"})
    assert renamed.question_order["blocks"][1]["questions"] == ["bee"]
    with pytest.raises(SurveyError, match="empty whole block"):
        survey.delete_question("b")
    survey.delete_question("a1")
    assert Survey.from_dict(survey.to_dict()).question_order["blocks"][0][
        "questions"
    ] == ["a2"]


@pytest.mark.parametrize(
    "blocks, orders, message",
    [
        ({"A": ["a1"], "C": ["c1"]}, None, "adjacent"),
        ({"B": ["b"], "A": ["a1", "a2"]}, None, "adjacent"),
        ({"A": ["a1", "a2"], "B": ["a2"]}, None, "disjoint"),
        ({"A": ["missing"], "B": ["b"]}, None, "unknown"),
        ({"A": ["a1"]}, None, "at least two"),
        (BLOCKS, [], "non-empty"),
        (BLOCKS, [list("ABA")], "exactly once"),
        (BLOCKS, [list("ABC"), list("ABC")], "duplicate"),
    ],
)
def test_invalid_policy_does_not_change_survey(blocks, orders, message):
    survey = questionnaire()
    with pytest.raises(SurveyError, match=message):
        survey.randomize_block_order("blocks", blocks, allowed_orders=orders)
    assert survey.question_order["blocks"] == []


def test_dependencies_checked_against_permitted_orders():
    survey = (
        questionnaire().add_targeted_memory("a2", "a1").add_targeted_memory("c1", "b")
    )
    survey.randomize_block_order("blocks", BLOCKS, allowed_orders=[list("BCA"), list("ABC")])
    with pytest.raises(SurveyError, match="'c1' depends on 'b'"):
        survey.randomize_block_order("blocks", BLOCKS)
    with pytest.raises(SurveyError, match="'a2' depends on 'a1'"):
        survey.randomize_question_order("A", BLOCKS["A"])
    questions = questionnaire().questions
    with pytest.raises(SurveyError, match="adjacent"):
        Survey(
            [*questions[:3], Instruction(name="pause", text="Pause"), *questions[3:]]
        ).randomize_block_order("blocks", BLOCKS)
    with pytest.raises(SurveyError, match="crosses moving block"):
        questionnaire().randomize_block_order("blocks", BLOCKS).sample_questions(["a1", "b"], 1)


@pytest.mark.parametrize("sample_first", [True, False])
def test_question_sample_moves_with_its_section_and_replays(sample_first):
    survey = questionnaire()
    if sample_first:
        survey.sample_questions(BLOCKS["C"], 2, required_questions=["c1"])
    survey.randomize_block_order("blocks", BLOCKS)
    if not sample_first:
        survey.sample_questions(BLOCKS["C"], 2, required_questions=["c1"])
    restored = Survey.from_dict(survey.to_dict())
    seen = set()
    for seed in range(128):
        plan = survey.draw_question_plan(sampling_seed=seed, order_seed=seed)
        assert restored.draw_question_plan(sampling_seed=seed, order_seed=seed) == plan
        other = survey.draw_question_plan(sampling_seed=seed, order_seed=seed + 1)
        assert plan["sampled"] == other["sampled"]
        assert plan["sampled"][0] == "c1"
        assert len(plan["unselected"]) == 1
        blocks = plan["block_order"]["blocks"]
        assert plan["order"] == [q for q in expected(blocks) if q not in plan["unselected"]]
        seen.add((tuple(blocks), plan["unselected"][0]))
    assert len(seen) == 12


def test_nested_sampling_must_respect_inner_block_boundaries():
    survey = questionnaire().randomize_block_order(
        "inside", {"x": ["c1"], "y": ["c2", "c3"]}
    )
    survey.randomize_block_order("outside", BLOCKS)
    with pytest.raises(SurveyError, match="crosses moving block"):
        survey.sample_questions(["c1", "c2", "c3"], 1)
    survey.sample_questions(["c2", "c3"], 1)
    plan = survey.draw_question_plan(sampling_seed=1, order_seed=2)
    assert len(plan["order"]) == len(NAMES) - 1
    assert "c1" in plan["order"]
    assert set(plan["block_order"]["inside"]) == {"x", "y"}


def test_cli_saved_package_and_failed_replacement(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    path = tmp_path / "survey.ep"
    questionnaire().git.save(path)
    args = [
        "surveys",
        "set-block-order",
        str(path),
        "--name",
        "blocks",
        "--blocks",
        json.dumps(BLOCKS),
        "--allowed-orders",
    ]
    allowed = [list("CBA")]
    runner = CliRunner()
    reply = runner.invoke(app, [*args, json.dumps(allowed)])
    assert reply.exit_code == 0, reply.output
    assert (
        json.loads(reply.output)["data"]["question_order"]["block_order"][0][
            "allowed_orders"
        ]
        == allowed
    )
    failed = runner.invoke(app, [*args, '[["B","C"]]'])
    assert failed.exit_code == 5, failed.output
    assert json.loads(failed.output)["status"] == "error"
    assert (
        Survey.git.load(path).question_order["block_order"][0]["allowed_orders"]
        == allowed
    )

    cleared = runner.invoke(app, ["surveys", "set-block-order", str(path), "--clear"])
    assert cleared.exit_code == 0, cleared.output
    assert Survey.git.load(path).question_order["blocks"] == []


def test_full_remote_offload_fails_before_submission():
    from edsl.jobs.exceptions import JobsRunError

    with pytest.raises(JobsRunError, match="local job execution"):
        questionnaire().randomize_block_order("blocks", BLOCKS).by(Model("test")).run(
            offload_execution=True
        )


def test_clear_preserves_shuffling_with_safe_cross_block_memory():
    blocks = {"A": ["a1", "a2"], "C": ["c1", "c2", "c3"]}
    names = blocks["A"] + blocks["C"]
    survey = questionnaire().subset(*names).add_targeted_memory("c1", "a1")
    survey.randomize_block_order("blocks", blocks, allowed_orders=[["A", "C"]])
    for name, questions in blocks.items():
        survey.randomize_question_order(name, questions)

    survey.clear_block_order()
    restored = Survey.from_dict(survey.to_dict())
    assert "block_order" not in restored.question_order
    assert restored.question_order["blocks"] == [
        {"name": name, "questions": questions, "method": "permute"}
        for name, questions in blocks.items()
    ]
    result = restored.by(Model("test", canned_response="ok")).run(
        cache=False,
        disable_remote_inference=True,
        disable_remote_cache=True,
    )[0]
    order = result["randomization"]["exposure_order"]
    assert set(order[:2]) == set(blocks["A"])
    assert set(order[2:]) == set(blocks["C"])
    assert result.answer == dict.fromkeys(names, "ok")


def test_draw_two_whole_blocks_and_replay_both_seeds():
    survey = questionnaire().randomize_block_order("blocks", BLOCKS, sample_size=2)
    survey = Survey.from_dict(survey.to_dict())
    orders = set()
    for seed in range(50):
        plan = survey.draw_question_plan(sampling_seed=seed, order_seed=5)
        chosen = plan["block_order"]["blocks"]
        assert len(set(chosen)) == len(chosen) == 2
        assert plan["order"] == expected(chosen)
        assert set(plan["unselected"]) == set(NAMES) - set(plan["order"])
        assert set(plan["sampled"]) == set(plan["order"]) - {"intro", "debrief"}
        assert (
            survey.draw_question_plan(sampling_seed=seed, order_seed=9)["sampled"]
            == plan["sampled"]
        )
        assert survey.draw_question_plan(sampling_seed=seed, order_seed=5) == plan
        orders.add(frozenset(chosen))
    assert len(orders) == 3


@pytest.mark.parametrize("size", [0, 4, -1, "2", True, 1.5])
def test_reject_invalid_block_sample_size(size):
    with pytest.raises(SurveyError, match="sample_size"):
        questionnaire().randomize_block_order("blocks", BLOCKS, sample_size=size)


def test_block_sampling_rejects_missing_dependencies_and_overlapping_pools():
    survey = questionnaire()
    survey.add_skip_rule("debrief", "{{ a1.answer }} == 'no'")
    with pytest.raises(SurveyError):
        survey.randomize_block_order("blocks", BLOCKS, sample_size=1)
    survey = questionnaire().randomize_block_order("blocks", BLOCKS, sample_size=1)
    with pytest.raises(SurveyError):
        survey.sample_questions(["intro", "a1"], 1, required_questions=["a1"])


def test_model_run_records_only_sampled_blocks():
    survey = questionnaire().randomize_block_order("blocks", BLOCKS, sample_size=2)
    answers = {name: f"reply to {name}" for name in NAMES}
    result = survey.by(Model("test", canned_response=answers)).run(
        n=2,
        cache=False,
        disable_remote_inference=True,
        disable_remote_cache=True,
        progress_bar=False,
    )
    for row in result:
        record = row["randomization"]
        chosen = record["planned_block_order"]["blocks"]
        assert len(chosen) == 2
        assert expected(chosen) == record["exposure_order"]
        assert {q for q, a in row.answer.items() if a is not None} == set(
            expected(chosen)
        )


def test_nested_block_samples_leave_omitted_inner_regions_empty():
    s = questionnaire().randomize_block_order(
        "inside", {"x": ["c1"], "y": ["c2", "c3"]}, sample_size=1
    )
    s.randomize_block_order("outside", BLOCKS, sample_size=1)
    for seed in range(25):
        draw = s.draw_question_plan(sampling_seed=seed, order_seed=3)
        assert set(draw["order"]) == set(NAMES) - set(draw["unselected"])
        (outer,) = draw["block_order"]["outside"]
        if outer == "C":
            (inner,) = draw["block_order"]["inside"]
            assert draw["order"][1:-1] == (["c1"] if inner == "x" else ["c2", "c3"])
        else:
            assert "inside" not in draw["block_order"]
            assert draw["order"] == expected([outer])


def test_sampling_subgroups_within_a_page_keeps_fixed_prompts():
    survey = questionnaire()
    survey.add_question_group("intro", "c3", "page")
    survey.randomize_block_order("sample", BLOCKS, sample_size=2)
    saved = Survey.from_dict(survey.to_dict())
    seen = set()
    for seed in range(48):
        plan = saved.draw_question_plan(sampling_seed=seed, order_seed=seed)
        blocks = plan["block_order"]["sample"]
        assert len(blocks) == 2
        seen.add(tuple(blocks))
        assert plan["order"] == expected(blocks)
        page = saved.next_group(order=plan["order"], unselected=plan["unselected"])
        assert page["question_names"] == plan["order"][:-1]
        assert page["group_name"] == "page"
    assert seen == set(permutations(BLOCKS, 2))


def test_sampling_subgroups_cannot_move_a_question_between_pages():
    survey = questionnaire()
    survey.add_question_group("intro", "a2", "first")
    survey.add_question_group("b", "c3", "second")
    with pytest.raises(SurveyError, match="split display group"):
        survey.randomize_block_order("sample", BLOCKS, sample_size=2)
    assert not survey.question_order["blocks"]


def test_separate_row_pages_keep_boundaries_across_independent_orders():
    survey = questionnaire()
    survey.add_question_group("a1", "a2", "first_page")
    survey.add_question_group("c1", "c3", "last_page")
    survey.randomize_block_order("first", {"A": ["a1", "a2"], "B": ["b"]})
    survey.randomize_block_order("last", {"C": ["c1"], "D": ["c2", "c3"]})
    restored = Survey.from_dict(survey.to_dict())
    assert restored.question_order == survey.question_order
    # A fixed row may contain an entire page, but cannot take just the
    # end of that page along with a question from another one.
    with pytest.raises(SurveyError, match="intersects display group"):
        restored.randomize_block_order("first", {"A": ["a1"], "B": ["a2", "b"]})
    assert restored.question_order == survey.question_order


def test_guarded_skip_after_sampling_runs_for_models_and_restored_pages():
    survey = questionnaire()
    for name in NAMES:
        survey.add_question_group(name, name, name + "_page")
    survey.add_skip_rule("debrief", "{{ a1.answer if a1 else 'absent' }} != 'ok'")
    survey.randomize_block_order("blocks", BLOCKS, sample_size=1)
    saved = Survey.from_dict(survey.to_dict())
    visited = set()
    for seed in range(32):
        plan = saved.draw_question_plan(order_seed=seed, sampling_seed=seed)
        answers = {}
        page = saved.next_group(answers=answers, order=plan["order"], unselected=plan["unselected"])
        while not page["is_end"]:
            assert not answers.keys() & set(page["question_names"])
            answers.update(dict.fromkeys(page["question_names"], "ok"))
            page = saved.next_group(
                page["group_name"], answers, order=plan["order"], unselected=plan["unselected"]
            )
        visited.add("debrief" in answers)
        assert ("debrief" in answers) == ("a1" in answers)
    assert visited == {True, False}
    results = saved.by(Model("test", canned_response="ok")).run(
        n=5, cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False,
    )
    for row in results:
        served = row["randomization"]["exposure_order"]
        assert ("debrief" in served) == ("a1" in served)
        assert bool(row.answer.get("debrief")) == ("a1" in served)


@pytest.mark.parametrize("bad_read", [
    "{{ a1.answer if a1 else 'absent' }} == 'ok' or {{ a1.answer }} == 'no'",
    "{{ a1.answer if intro else 'absent' }} == 'ok'",
    "{{ a1.answer if a1 else a1.answer }} == 'ok'",
    "'{{ a1.answer }}' == 'ok'",
])
def test_unsafe_reads_still_require_the_source_block(bad_read):
    survey = questionnaire()
    survey.add_skip_rule("debrief", bad_read)
    with pytest.raises(SurveyError):
        survey.randomize_block_order("blocks", BLOCKS, sample_size=1)


def test_guarded_skip_cannot_erase_a_required_prompt_dependency():
    survey = questionnaire()
    survey["debrief"].question_text = "Explain {{ a1.answer }}."
    survey.add_skip_rule("debrief", "{{ a1.answer if a1 else 'absent' }} == 'absent'")
    with pytest.raises(SurveyError, match="depends"):
        survey.randomize_block_order("blocks", BLOCKS, sample_size=1)


def test_guarded_answer_cannot_be_read_while_the_source_can_still_follow():
    survey = questionnaire()
    survey.add_skip_rule("b", "{{ a1.answer if a1 else 'absent' }} == 'absent'")
    with pytest.raises(SurveyError, match="can ask"):
        survey.randomize_block_order("blocks", BLOCKS, sample_size=2)
