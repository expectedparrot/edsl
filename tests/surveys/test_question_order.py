import pytest

from edsl import Agent, Model, QuestionFreeText, QuestionMultipleChoice, Results, Survey
from edsl.runner.service import JobService
from edsl.runner.storage import InMemoryStorage
from edsl.instructions import Instruction
from edsl.surveys.exceptions import SurveyError


def make_survey():
    return Survey(
        [
            QuestionFreeText(question_name="intro", question_text="Intro?"),
            QuestionFreeText(question_name="trust", question_text="Trust?"),
            QuestionFreeText(question_name="fairness", question_text="Fair?"),
            QuestionFreeText(question_name="satisfaction", question_text="Satisfied?"),
            QuestionFreeText(question_name="age", question_text="Age?"),
        ]
    )


def test_named_order_blocks_validate_and_round_trip_json_jsonl_and_ep(tmp_path):
    survey = make_survey().randomize_question_order(
        "attitudes", ["trust", "fairness", "satisfaction"]
    )

    assert survey.question_order == {
        "version": 1,
        "blocks": [
            {
                "name": "attitudes",
                "questions": ["trust", "fairness", "satisfaction"],
                "method": "permute",
            }
        ],
        "memory": {"mode": "preserve"},
    }
    assert Survey.from_dict(survey.to_dict()).question_order == survey.question_order
    assert Survey.from_jsonl(survey.to_jsonl()).question_order == survey.question_order
    package_path = tmp_path / "survey.ep"
    survey.git.save(package_path)
    assert Survey.git.load(package_path).question_order == survey.question_order


def test_order_blocks_must_be_disjoint_and_contiguous():
    survey = make_survey().randomize_question_order("one", ["trust", "fairness"])
    with pytest.raises(SurveyError, match="disjoint"):
        survey.randomize_question_order("two", ["fairness", "satisfaction"])
    with pytest.raises(SurveyError, match="contiguous"):
        make_survey().randomize_question_order("split", ["intro", "fairness"])


def test_subsets_preserve_whole_blocks_and_reject_partial_blocks():
    survey = make_survey().randomize_question_order(
        "attitudes", ["trust", "fairness", "satisfaction"]
    )
    with pytest.raises(SurveyError, match="only part"):
        survey.subset("trust", "fairness")
    assert survey.subset("trust", "fairness", "satisfaction").question_order == (
        survey.question_order
    )
    assert survey.subset("intro", "age").question_order["blocks"] == []


def test_rename_updates_order_block_references():
    survey = make_survey().randomize_question_order(
        "attitudes", ["trust", "fairness", "satisfaction"]
    )
    renamed = survey.rename({"fairness": "equity"})
    assert renamed.question_order["blocks"][0]["questions"] == [
        "trust",
        "equity",
        "satisfaction",
    ]


def test_question_order_does_not_change_answer_option_randomization():
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name=name,
                question_text=f"{name}?",
                question_options=["yes", "no"],
            )
            for name in ("q1", "q2")
        ],
        questions_to_randomize=["q1"],
    ).randomize_question_order("block", ["q1", "q2"])

    assert survey.questions_to_randomize == ["q1"]


def test_order_blocks_reject_internal_piping_dependencies_and_instructions():
    dependent = Survey(
        [
            QuestionFreeText(question_name="trust", question_text="Trust?"),
            QuestionFreeText(
                question_name="fairness",
                question_text="You said {{ trust.answer }}. Fair?",
            ),
        ]
    )
    with pytest.raises(SurveyError, match="depends on"):
        dependent.randomize_question_order("attitudes", ["trust", "fairness"])

    with_instruction = Survey(
        [
            QuestionFreeText(question_name="trust", question_text="Trust?"),
            Instruction(name="boundary", text="Pause."),
            QuestionFreeText(question_name="fairness", question_text="Fair?"),
        ]
    )
    with pytest.raises(SurveyError, match="contiguous"):
        with_instruction.randomize_question_order("attitudes", ["trust", "fairness"])

    memory_dependent = Survey(
        [
            QuestionFreeText(question_name="trust", question_text="Trust?"),
            QuestionFreeText(question_name="fairness", question_text="Fair?"),
        ]
    ).add_targeted_memory("fairness", "trust")
    with pytest.raises(SurveyError, match="depends on"):
        memory_dependent.randomize_question_order("attitudes", ["trust", "fairness"])

    branched = make_survey().add_skip_rule("fairness", "{{ trust.answer }} == 'skip'")
    with pytest.raises(SurveyError, match="'fairness' is skipped based on 'trust'"):
        branched.randomize_question_order(
            "attitudes", ["trust", "fairness", "satisfaction"]
        )


def test_multiple_blocks_keep_their_fixed_positions_and_have_independent_seeds():
    survey = Survey(
        [
            QuestionFreeText(question_name=name, question_text=f"{name}?")
            for name in ("fixed_start", "a1", "a2", "middle", "b1", "b2", "fixed_end")
        ]
    )
    survey.randomize_question_order("first", ["a1", "a2"])
    survey.randomize_question_order("second", ["b1", "b2"])
    plan = survey.draw_question_plan()
    order, seeds = plan["order"], plan["question_order_seeds"]

    assert order[0] == "fixed_start"
    assert set(order[1:3]) == {"a1", "a2"}
    assert order[3] == "middle"
    assert set(order[4:6]) == {"b1", "b2"}
    assert order[6] == "fixed_end"
    assert seeds.keys() == {"first", "second"}
    assert len(set(seeds.values())) == 2


def test_realized_order_is_persisted_and_shared_across_models():
    survey = make_survey().randomize_question_order(
        "attitudes", ["trust", "fairness", "satisfaction"]
    )
    job = survey.by(Agent()).by(
        [Model("test", temperature=0.1), Model("test", temperature=0.9)]
    )
    service = JobService(InMemoryStorage())
    job_id, _, _ = service.submit_job(job, job_id="question-order")
    definitions = service.interviews.get_definitions_batch(
        job_id, service.jobs.get_definition(job_id).interview_ids
    )

    orders = {tuple(definition.question_order) for definition in definitions.values()}
    assert len(orders) == 1
    assignment_ids = {
        definition.randomization_assignment_id for definition in definitions.values()
    }
    assert len(assignment_ids) == 1
    order = next(iter(orders))
    assert order[0] == "intro"
    assert set(order[1:4]) == {"trust", "fairness", "satisfaction"}
    assert order[4] == "age"
    assert all(
        definition.question_order_seeds.keys() == {"attitudes"}
        for definition in definitions.values()
    )

    serialized = next(iter(definitions.values())).to_dict()
    restored = type(next(iter(definitions.values()))).from_dict(
        next(iter(definitions.values())).interview_id, job_id, serialized
    )
    assert restored.question_order == list(order)
    assert (
        restored.question_order_seeds
        == next(iter(definitions.values())).question_order_seeds
    )

    for interview_id, definition in definitions.items():
        task_definitions = service.tasks.get_definitions_batch(
            job_id, interview_id, definition.task_ids
        )
        task_by_question = {
            task.question_name: task for task in task_definitions.values()
        }
        for previous, current in zip(
            definition.question_order, definition.question_order[1:]
        ):
            assert (
                task_by_question[previous].task_id
                in task_by_question[current].depends_on
            )
        for question_name in definition.question_order:
            task = task_by_question[question_name]
            service.on_task_completed(job_id, interview_id, task.task_id, "answer")

    results = service.build_edsl_results(job_id)
    assert len(results) == 2
    assert len({result["randomization"]["assignment_id"] for result in results}) == 1
    assert all(
        result["randomization"]["planned_question_order"] == list(order)
        for result in results
    )


def test_randomized_question_order_runs_with_local_test_models():
    survey = make_survey().randomize_question_order(
        "attitudes", ["trust", "fairness", "satisfaction"]
    )
    job = survey.by(Agent()).by(
        [
            Model("test", temperature=0.1, canned_response="local answer"),
            Model("test", temperature=0.9, canned_response="local answer"),
        ]
    )

    results = job.run(
        n=1,
        cache=False,
        disable_remote_inference=True,
        disable_remote_cache=True,
        progress_bar=False,
    )

    assert len(results) == 2
    orders = [
        result["randomization"]["planned_question_order"] for result in results
    ]
    assert orders[0] == orders[1]
    assert orders[0][0] == "intro"
    assert set(orders[0][1:4]) == {"trust", "fairness", "satisfaction"}
    assert orders[0][4] == "age"
    for result in results:
        assert result["randomization"]["exposure_order"] == orders[0]
        assert set(result.answer) == set(orders[0])
        assert set(result.answer.values()) == {"local answer"}


def test_routed_order_block_in_native_interviews(tmp_path, monkeypatch):
    import itertools
    import random

    menus = {
        ("yes", "yes"): "both",
        ("yes", "no"): "natural_only",
        ("no", "yes"): "rating_only",
        ("no", "no"): "neither",
    }
    names = ["consent", "natural", "rating", *menus.values(), "done"]
    survey = Survey([QuestionFreeText(question_name=n, question_text=n) for n in names])
    survey.randomize_question_order("filters", ["natural", "rating"])
    survey.add_stop_rule("consent", "{{ consent.answer }} == 'no'")
    survey.add_rule("consent", "{{ consent.answer }} == 'bypass'", "done")
    for (natural, rating), menu in menus.items():
        survey.add_block_exit_rule(
            "filters",
            f"{{{{ natural.answer }}}} == '{natural}' and {{{{ rating.answer }}}} == '{rating}'",
            menu,
        )
        survey.add_rule(menu, "True", "done")
    path = tmp_path / "routed.ep"
    survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)

    seeds = itertools.cycle([0, 1])
    monkeypatch.setattr(random, "getrandbits", lambda bits: next(seeds))
    cases = [("no", "yes", "yes", None), ("bypass", "yes", "yes", None)]
    cases.extend(("enter", *answers, menu) for answers, menu in menus.items())
    for consent, natural, rating, menu in cases:
        replies = dict.fromkeys(names, "ok")
        replies.update(consent=consent, natural=natural, rating=rating)
        results = survey.by(Model("test", canned_response=replies)).run(
            n=2,
            cache=False,
            disable_remote_inference=True,
            disable_remote_cache=True,
            progress_bar=False,
            stop_on_exception=True,
        )
        results_path = tmp_path / f"{consent}-{natural}-{rating}.ep"
        results.git.save(results_path, sync_coop=False)
        reopened = Results.git.load(results_path, sync_coop=False)
        assert len(reopened) == 2
        orders = set()
        for row in reopened:
            history = row["randomization"]
            order = history["planned_question_order"][1:3]
            expected = ["consent"]
            if menu:
                expected += order + [menu]
                orders.add(tuple(order))
                assert row.answer["natural"] == natural and row.answer["rating"] == rating
            if consent != "no":
                expected.append("done")
            assert history["exposure_order"] == expected
            assert {q for q in names if row.answer.get(q) is not None} == set(expected)
        if menu:
            assert orders == {("natural", "rating"), ("rating", "natural")}


def test_rule_cannot_enter_middle_of_permutation():
    survey = make_survey().add_rule("intro", "True", "fairness")
    with pytest.raises(SurveyError, match="jumps into the middle"):
        survey.randomize_question_order("attitudes", ["trust", "fairness"])


def test_before_rule_cannot_read_its_own_answer():
    survey = make_survey().add_skip_rule("age", "{{ age.answer }} == 'skip'")
    with pytest.raises(SurveyError, match="before delivery"):
        survey.randomize_question_order("attitudes", ["trust", "fairness"])


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda s: s.add_rule("intro", "True", "fairness"), "middle"),
        (lambda s: s.add_skip_rule("fairness", "{{ trust.answer }} == 'no'"), "skipped based on"),
        (lambda s: s.add_skip_rule("age", "{{ age.answer }} == 'no'"), "before delivery"),
        (lambda s: s.add_block_exit_rule("missing", "True", "age"), "Unknown question-order block"),
    ],
)
def test_rejected_rule_edits_preserve_survey(edit, message):
    survey = make_survey().randomize_question_order("items", ["trust", "fairness"])
    before = survey.to_dict()
    with pytest.raises(SurveyError, match=message):
        edit(survey)
    assert survey.to_dict() == before


def test_block_exit_obeys_other_blocks_and_ordinary_rule_priority():
    survey = make_survey()
    survey.randomize_question_order("early", ["intro", "trust"])
    survey.randomize_question_order("late", ["fairness", "satisfaction"])
    before = survey.to_dict()
    with pytest.raises(SurveyError, match="middle"):
        survey.add_block_exit_rule("early", "True", "satisfaction")
    assert survey.to_dict() == before
    survey.add_block_exit_rule("early", "True", "fairness")
    survey.add_block_exit_rule("early", "True", "age")
    assert survey.next_question("trust", {}).name == "age"


def test_replace_rule_cannot_retarget_to_middle_of_block():
    from edsl.cli_commands.survey_edits import replace_rule

    survey = make_survey().add_rule("intro", "True", "age")
    survey.randomize_question_order("items", ["trust", "fairness"])
    before = survey.to_dict()
    with pytest.raises(SurveyError, match="middle"):
        replace_rule(survey, "intro", "True", "after", None, "fairness", None)
    assert survey.to_dict() == before


def test_block_exit_and_question_stop_keep_their_timing_after_edit_and_reload():
    from edsl.cli_commands.survey_edits import replace_rule
    from edsl.surveys.ordered_route import OrderedRoute

    survey = make_survey().randomize_question_order("items", ["trust", "fairness"])
    survey.add_stop_rule("fairness", "{{ fairness.answer }} == 'stop'")
    survey.add_block_exit_rule("items", "{{ trust.answer }} == 'yes'", "age")
    replace_rule(
        survey, "fairness", "{{ trust.answer }} == 'skip'", "after", None,
        "age", "{{ trust.answer }} == 'yes'",
    )
    reopened = Survey.from_dict(survey.to_dict())
    route = OrderedRoute(reopened, ["intro", "fairness", "trust", "satisfaction", "age"])
    assert route.next("fairness", {"fairness.answer": "stop"}) is None
    answers = {"fairness.answer": "keep", "trust.answer": "skip"}
    assert route.next("fairness", answers) == "trust"
    assert route.next("trust", answers) == "age"


@pytest.mark.parametrize("stopper", ["trust", "fairness"])
@pytest.mark.parametrize("exit_first", [True, False])
def test_a_stop_in_a_block_beats_its_exit_in_every_order(stopper, exit_first):
    from edsl.surveys.ordered_route import OrderedRoute

    survey = make_survey().randomize_question_order("items", ["trust", "fairness"])
    if exit_first:
        survey.add_block_exit_rule("items", "True", "age")
    survey.add_stop_rule(stopper, f"{{{{ {stopper}.answer }}}} == 'stop'")
    if not exit_first:
        survey.add_block_exit_rule("items", "True", "age")

    for block in (["trust", "fairness"], ["fairness", "trust"]):
        route = OrderedRoute(survey, ["intro", *block, "satisfaction", "age"])
        answers = {"trust.answer": "go", "fairness.answer": "go"}
        assert route.next(block[-1], answers) == "age"
        answers[f"{stopper}.answer"] = "stop"
        assert route.next(stopper, answers) is None


def test_block_exit_enters_the_first_presented_member_of_the_next_block():
    from edsl.surveys.ordered_route import OrderedRoute

    survey = make_survey()
    survey.randomize_question_order("early", ["intro", "trust"])
    survey.randomize_question_order("late", ["fairness", "satisfaction"])
    survey.add_block_exit_rule("early", "True", "fairness")
    restored = Survey.from_dict(survey.to_dict())
    route = OrderedRoute(restored, ["trust", "intro", "satisfaction", "fairness", "age"])
    assert route.next("trust", {}) == "intro"
    assert route.next("intro", {}) == "satisfaction"
    assert route.next("satisfaction", {}) == "fairness"
