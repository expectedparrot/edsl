from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest

from edsl.sharedstate import (
    Machine,
    Runtime,
    SharedState,
    SharedStateMap,
    SQLiteStateBackend,
    balanced_allocator,
    resolve_write,
)
from edsl.sharedstate.steps import StepContext


def test_every_prefix_balances_and_retries_do_not_recount():
    machine = Machine.from_json(
        balanced_allocator(["A", "B", "C"], seed="test").to_json()
    )
    runtime = Runtime()
    state = runtime.initial_state(machine)
    seen = []
    for i in range(31):
        rid = f"person-{i}"
        previous = state
        state = runtime.execute(
            machine, state, "allocate", {"respondent_id": rid}
        ).state
        arm = state["assignments"][rid]
        assert previous["counts"][arm] == min(previous["counts"].values())
        assert max(state["counts"].values()) - min(state["counts"].values()) <= 1
        assert dict(Counter(state["assignments"].values())) == {
            k: v for k, v in state["counts"].items() if v
        }
        repeated = runtime.execute(
            machine, state, "allocate", {"respondent_id": "person-0"}
        )
        assert repeated.state == state and repeated.event["status"] == "noop"
        seen.append(arm)
    replay = runtime.initial_state(machine)
    for i in range(31):
        replay = runtime.execute(
            machine, replay, "allocate", {"respondent_id": f"person-{i}"}
        ).state
    assert replay == state
    assert runtime.render_view(
        machine, state, current={"respondent_id": "person-0"}
    ) == {"alternative": seen[0]}
    assert runtime.render_view(machine, state, current={"respondent_id": "new"}) == {
        "alternative": None
    }
    rejected = runtime.execute(machine, state, "allocate", {"respondent_id": " "})
    assert (
        rejected.state == state
        and rejected.event["reason_code"] == "missing_respondent_id"
    )


def test_concurrent_writers_restart_and_isolated_scopes(tmp_path):
    spaces = SharedStateMap(
        SharedState(allocator=balanced_allocator(["A", "B", "C"], seed="races"))
    )
    path = tmp_path / "allocation.sqlite"
    backend = SQLiteStateBackend(spaces, path)
    target = spaces.by("study").allocator
    operations = [
        resolve_write(
            target.allocate(respondent_id=f"R{i}"), StepContext({}, f"delivery-{i}")
        )
        for i in range(30)
    ]
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(backend.apply, operations + operations[:5]))
    state = backend.snapshot("study").state["allocator"]
    assert state["counts"] == {"A": 10, "B": 10, "C": 10}
    assert len(state["assignments"]) == 30
    restarted = SQLiteStateBackend(SharedStateMap.from_dict(spaces.to_dict()), path)
    # New delivery/step IDs must also be idempotent at the respondent level.
    restarted.apply(
        resolve_write(
            target.allocate(respondent_id="R0"), StepContext({}, "new-delivery")
        )
    )
    assert restarted.snapshot("study").state["allocator"] == state
    other = spaces.by("other-study").allocator
    restarted.apply(
        resolve_write(other.allocate(respondent_id="R0"), StepContext({}, "other"))
    )
    assert (
        sum(restarted.snapshot("other-study").state["allocator"]["counts"].values())
        == 1
    )
    assert restarted.snapshot("study").state["allocator"] == state


@pytest.mark.parametrize(
    "alternatives", [[], ["A"], ["A", "A"], ["A", ""], ["A", 1], "AB"]
)
def test_invalid_alternatives(alternatives):
    with pytest.raises(ValueError):
        balanced_allocator(alternatives)


def test_balanced_subset_restarts_and_counts_each_item_once_per_respondent(tmp_path):
    arms = ["A", "B", "C", "D"]
    machine = balanced_allocator(arms, seed="subset-test", sample_size=2)
    spaces = SharedStateMap(SharedState(subset=machine))
    backend = SQLiteStateBackend(spaces, tmp_path / "subset.sqlite")
    handle = spaces.by("study").subset

    def allocation(i, delivery):
        return resolve_write(
            handle.allocate(respondent_id=str(i)), StepContext({}, delivery)
        )

    writes = [allocation(i, f"first-{i}") for i in range(60)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(backend.apply, writes))
    state = backend.snapshot("study").state["subset"]
    assert set(state["counts"].values()) == {30}
    assert len(state["assignments"]) == 60
    assert len({frozenset(v) for v in state["assignments"].values()}) == 6
    assert all(len(set(v)) == len(v) == 2 for v in state["assignments"].values())
    restored = SQLiteStateBackend(
        SharedStateMap.from_dict(spaces.to_dict()), tmp_path / "subset.sqlite"
    )
    for i in range(60):
        restored.apply(allocation(i, f"resume-{i}"))
    assert restored.snapshot("study").state["subset"] == state


@pytest.mark.parametrize("size", [0, 5, True, 2.5])
def test_balanced_subset_rejects_invalid_size(size):
    with pytest.raises(ValueError, match="sample_size"):
        balanced_allocator(["A", "B", "C", "D"], sample_size=size)


def test_subset_preserves_seeded_ties_and_presentation_order():
    runtime = Runtime()
    machine = balanced_allocator(list("01234"), seed="fixed", sample_size=2)
    state = runtime.initial_state(machine)
    for i, expected in enumerate(
        [["0", "2"], ["1", "3"], ["4", "1"], ["4", "3"], ["2", "0"]]
    ):
        rid = str(i)
        state = runtime.execute(
            machine, state, "allocate", {"respondent_id": rid}
        ).state
        assert state["assignments"][rid] == expected


def test_large_block_sample_reserves_and_validates_with_standard_limits():
    from edsl.sharedstate.dsl_runtime import DSLValidationError

    runtime = Runtime()
    machine = balanced_allocator(
        [str(i) for i in range(359)], seed="large", sample_size=150
    )
    state = runtime.initial_state(machine)
    for i in range(6):
        request = {"respondent_id": str(i)}
        state = runtime.execute(machine, state, "allocate", request).state
        chosen = runtime.render_view(machine, state, current=request)["alternative"]
        assert len(chosen) == len(set(chosen)) == 150
        assert runtime.execute(machine, state, "allocate", request).state == state
    assert max(state["counts"].values()) - min(state["counts"].values()) == 1
    assert sum(state["counts"].values()) == 900
    state["assignments"]["0"][0] = "unrecognized"
    with pytest.raises(DSLValidationError, match="must be one of"):
        runtime.execute(machine, state, "allocate", {"respondent_id": "0"})


@pytest.mark.parametrize("size", [1, 2])
def test_balance_across_changing_eligible_pools_and_resume(tmp_path, size):
    from edsl.sharedstate.dsl_runtime import DSLValidationError

    arms = ["a", "b", "c", "d"]
    machine = balanced_allocator(
        arms, sample_size=size, with_eligibility=True, seed="study"
    )
    spaces = SharedStateMap(SharedState(draw=machine))
    path = tmp_path / "eligible.sqlite"
    backend = SQLiteStateBackend(spaces, path)
    handle = spaces.by("study").draw

    def operation(i, pool, delivery):
        return resolve_write(
            handle.allocate(respondent_id=str(i), eligible=pool),
            StepContext({}, delivery),
        )

    pools = [["b", "a"], ["c", "b", "b"], ["d", "d", "b"], ["b", "a", "c", "d"]] * 3
    counts = dict.fromkeys(arms, 0)
    for i, pool in enumerate(pools):
        before = counts.copy()
        backend.apply(operation(i, pool, str(i)))
        state = backend.snapshot("study").state["draw"]
        chosen = state["assignments"][str(i)]
        selected = {chosen} if size == 1 else set(chosen)
        assert len(selected) == size
        assert selected <= set(pool)
        assert (
            sorted(before[k] for k in selected)
            == sorted(before[k] for k in set(pool))[:size]
        )
        for k in selected:
            counts[k] += 1
        assert state["counts"] == counts

    restored = SQLiteStateBackend(SharedStateMap.from_dict(spaces.to_dict()), path)
    restored.apply(operation(0, [], "replay"))
    assert restored.snapshot("study").state["draw"] == state
    runtime = Runtime()
    rejected = runtime.execute(
        machine, state, "allocate", {"respondent_id": "new", "eligible": []}
    )
    assert rejected.event["reason_code"] == "insufficient_eligible_alternatives"
    assert rejected.state == state
    if size > 1:
        repeated = runtime.execute(
            machine, state, "allocate", {"respondent_id": "new", "eligible": ["a", "a"]}
        )
        assert repeated.state == state and repeated.event["status"] == "rejected"
    with pytest.raises(DSLValidationError):
        runtime.execute(
            machine,
            state,
            "allocate",
            {"respondent_id": "new", "eligible": ["unknown"]},
        )


def test_saved_survey_draws_only_from_preceding_checkbox_answer(tmp_path):
    from edsl import Agent, Model, QuestionCheckBox, QuestionCompute, Survey
    from edsl.sharedstate import current

    pool = QuestionCheckBox(
        question_name="eligible",
        question_text="Which topics apply?",
        question_options=["reading", "running", "music"],
        min_selections=1,
    )
    selected = QuestionCompute(
        question_name="topic", question_text="{{ shared_state.draw.alternative }}"
    )
    spaces = SharedStateMap(
        SharedState(
            draw=balanced_allocator(pool.question_options, with_eligibility=True)
        )
    )
    draw = spaces.by("study").draw
    survey = Survey(
        [
            pool,
            draw.allocate(
                respondent_id=current.agent.respondent_id, eligible=pool.answer
            ),
            draw.read(),
            selected,
        ]
    )
    filename = str(tmp_path / "topics.ep")
    survey.save(filename)
    loaded = Survey.load(filename)
    agent = Agent(traits={"respondent_id": "participant"})

    def answer(self, question, scenario):
        return ["music"]

    agent.add_direct_question_answering_method(answer)
    results = (
        loaded.by(agent)
        .by(Model("test"))
        .run(
            cache=False,
            disable_remote_inference=True,
            disable_remote_cache=True,
            progress_bar=False,
            stop_on_exceptions=True,
        )
    )
    assert results[0].answer["eligible"] == ["music"]
    assert results[0].answer["topic"] == "music"


@pytest.mark.parametrize("size", [1, 150])
def test_large_eligible_pool_uses_standard_execution_limits(size):
    arms = [str(i) for i in range(359)]
    machine = balanced_allocator(
        arms, with_eligibility=True, seed="filtered", sample_size=size
    )
    runtime = Runtime()
    eligible = arms[::2]
    state = runtime.execute(
        machine,
        runtime.initial_state(machine),
        "allocate",
        {"respondent_id": "p", "eligible": eligible},
    ).state
    assert sum(state["counts"].values()) == size
    assert all(arm in eligible for arm, count in state["counts"].items() if count)


def test_distinct_rounds_in_respondent_order_after_serialization():
    ids = ["red", "blue", "green"]
    rounds = ["early", "late", "free"]
    machine = balanced_allocator(
        ids, rounds=rounds, uniform_rounds=["free"], seed="rounds"
    )
    machine = Machine.from_dict(machine.to_dict())
    runtime = Runtime()
    state = runtime.initial_state(machine)
    free_chose_above_minimum = False
    for index in range(30):
        rid = str(index)
        chosen = {}
        shift = index % len(rounds)
        for key in rounds[shift:] + rounds[:shift]:
            inputs = {"respondent_id": rid, "round_id": key}
            prior = state["counts"][key]
            lowest = min(
                n for topic, n in prior.items() if topic not in chosen.values()
            )
            state = runtime.execute(machine, state, "allocate", inputs).state
            selected = state["assignments"][rid][key]
            assert selected not in chosen.values()
            chosen[key] = selected
            if key == "free":
                free_chose_above_minimum |= prior[selected] > lowest
            else:
                assert prior[selected] == lowest
            assert runtime.render_view(machine, state, current=inputs) == {
                "alternatives": chosen
            }
        for key in rounds:
            repeated = runtime.execute(
                machine, state, "allocate", {"respondent_id": rid, "round_id": key}
            )
            assert repeated.state == state and repeated.event["status"] == "noop"
    assert free_chose_above_minimum
    assert all(sum(row.values()) == 30 for row in state["counts"].values())
    assert runtime.render_view(
        machine, state, current={"respondent_id": "unknown"}
    ) == {"alternatives": {}}


@pytest.mark.parametrize(
    "options",
    [
        {"rounds": []},
        {"rounds": ["a", "a"]},
        {"rounds": ["a", "b", "c"]},
        {"rounds": ["a", "b"], "uniform_rounds": ["other"]},
        {"rounds": ["a", "b"], "with_eligibility": True},
        {"rounds": ["a", "b"], "sample_size": 2},
        {"uniform_rounds": ["a"]},
    ],
)
def test_reject_inconsistent_round_configuration(options):
    with pytest.raises(ValueError):
        balanced_allocator(["1", "2"], **options)


def test_small_pool_can_opt_into_reserving_all_eligible_items():
    runtime = Runtime()
    machine = balanced_allocator(
        list("abcd"), seed="small", sample_size=3, with_eligibility=True, allow_shortfall=True
    )
    machine = Machine.from_dict(machine.to_dict())
    state = runtime.initial_state(machine)
    for i, pool in enumerate(["aa", "ab", "abc", "abcd", "abcd"]):
        args = {"respondent_id": str(i), "eligible": list(pool)}
        previous = state
        state = runtime.execute(machine, state, "allocate", args).state
        selected = state["assignments"][str(i)]
        assert len(selected) == len(set(selected)) == min(3, len(set(pool)))
        assert set(selected) <= set(pool)
        for key in "abcd":
            assert state["counts"][key] == previous["counts"][key] + int(key in selected)
        if len(set(pool)) > len(selected):
            assert max(previous["counts"][k] for k in selected) <= min(
                previous["counts"][k] for k in set(pool) - set(selected)
            )
        repeat = runtime.execute(machine, state, "allocate", {**args, "eligible": []})
        assert repeat.event["status"] == "noop" and repeat.state == state
    denied = runtime.execute(machine, state, "allocate", {"respondent_id": "new", "eligible": []})
    assert denied.event["reason_code"] == "insufficient_eligible_alternatives"
    assert denied.state == state
    for options in ({"sample_size": 2}, {"with_eligibility": True}):
        with pytest.raises(ValueError, match="allow_shortfall"):
            balanced_allocator(list("abc"), allow_shortfall=True, **options)


def test_eligible_template_rejects_a_stale_assignment_after_rescreening():
    from jinja2 import Template
    from edsl.sharedstate.balanced_allocation import allocation_answer_template

    template = Template(allocation_answer_template("draw", 2, eligible_question="pool"))
    state = {"draw": {"alternative": ["blue"]}}
    assert template.render(shared_state=state, pool={"answer": ["blue"]}) == "|blue|"
    assert template.render(shared_state=state, pool={"answer": ["red"]}) == ""
    assert template.render(shared_state=state, pool={"answer": ["blue", "red"]}) == ""
