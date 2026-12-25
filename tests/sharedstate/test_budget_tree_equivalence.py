"""Budget.tree behaves exactly as the straightforward walk it replaced.

The walk runs over every value a state operation takes and returns, so it is
written for speed. This holds the plain version as the reference and compares
the two on random trees under random limits: same counts, same byte estimate,
same steps charged, and the same limit reported when one is exceeded.
"""

import random
from dataclasses import dataclass, fields, is_dataclass

import pytest

from edsl.sharedstate.resources import Budget, ExecutionLimits, ResourceLimitError


class ReferenceBudget(Budget):
    """Budget.tree as originally written: one charge() and check() per limit."""

    def tree(self, value, *, ast=False, start_depth=0):
        pending = [(value, start_depth)]
        count = size = 0
        while pending:
            item, depth = pending.pop()
            count += 1
            self.charge()
            self.check("max_depth", depth)
            self.check("max_ast_nodes" if ast else "max_value_nodes", count)
            if isinstance(item, str):
                size += 2 + 6 * len(item)
            elif isinstance(item, bool) or item is None:
                size += 5
            elif isinstance(item, int):
                self.check("max_integer_bits", item.bit_length())
                size += max(1, item.bit_length()) + 1
            elif isinstance(item, float):
                size += 32
            elif isinstance(item, dict):
                self.check("max_collection_items", len(item))
                size += 2 + 2 * len(item)
                pending.extend(
                    (child, depth + 1) for pair in item.items() for child in pair
                )
            elif isinstance(item, (tuple, list)):
                self.check("max_collection_items", len(item))
                size += 2 + len(item)
                pending.extend((child, depth + 1) for child in item)
            elif is_dataclass(item):
                pending.extend((getattr(item, f.name), depth + 1) for f in fields(item))
            self.check("max_value_bytes", size)
        return count, size


@dataclass(frozen=True)
class Node:
    op: str
    args: tuple = ()
    options: dict = None


@dataclass
class Pair:
    left: object
    right: object


class Text(str):
    """A str subclass, as EDSL's validated strings are."""


class Opaque:
    """Not a container the walk knows: counted as one node of no size."""


def random_value(rng, depth=0):
    leaf = depth > rng.randint(1, 6)
    kind = rng.choice(
        ["str", "text", "int", "big", "bool", "none", "float", "opaque"]
        if leaf
        else ["dict", "list", "tuple", "node", "pair", "class", "str", "int"]
    )

    def child():
        return random_value(rng, depth + 1)

    width = rng.randint(0, 5)
    if kind == "str":
        return "x" * rng.randint(0, 12)
    if kind == "text":
        return Text("y" * rng.randint(0, 12))
    if kind == "int":
        return rng.randint(-1000, 1000)
    if kind == "big":
        return rng.choice([-1, 1]) * (1 << rng.randint(0, 80))
    if kind == "bool":
        return rng.random() < 0.5
    if kind == "none":
        return None
    if kind == "float":
        return rng.random()
    if kind == "opaque":
        return Opaque()
    if kind == "dict":
        return {f"k{i}": child() for i in range(width)}
    if kind == "list":
        return [child() for _ in range(width)]
    if kind == "tuple":
        return tuple(child() for _ in range(width))
    if kind == "node":
        return Node("op", tuple(child() for _ in range(width)), {"k": child()})
    if kind == "pair":
        return Pair(child(), child())
    return Node  # a dataclass class, not an instance


def random_limits(rng):
    """Mostly generous, with one or two limits tight enough to trip."""
    values = dict(
        max_steps=10_000,
        max_ast_nodes=10_000,
        max_depth=80,
        max_collection_items=10_000,
        max_value_nodes=10_000,
        max_value_bytes=1_000_000,
        max_integer_bits=4096,
    )
    tight = dict(
        max_steps=(1, 60),
        max_ast_nodes=(1, 60),
        max_depth=(1, 6),
        max_collection_items=(1, 4),
        max_value_nodes=(1, 60),
        max_value_bytes=(1, 400),
        max_integer_bits=(1, 40),
    )
    for name in rng.sample(sorted(tight), rng.randint(0, 2)):
        values[name] = rng.randint(*tight[name])
    return ExecutionLimits(**values)


def outcome(budget, value, **kwargs):
    try:
        result = budget.tree(value, **kwargs)
    except ResourceLimitError as exc:
        result = str(exc)
    except Exception as exc:  # a dataclass class has fields without values
        result = (type(exc).__name__, str(exc))
    return result, budget.steps


@pytest.mark.parametrize("seed", range(20))
def test_matches_the_reference_walk(seed):
    rng = random.Random(seed)
    tripped = 0
    for _ in range(400):
        value = random_value(rng)
        limits = random_limits(rng)
        kwargs = dict(ast=rng.random() < 0.5, start_depth=rng.choice([0, 0, 1, 3]))
        already = rng.choice([0, 0, 7])
        new, reference = Budget(limits), ReferenceBudget(limits)
        new.steps = reference.steps = already
        expected = outcome(reference, value, **kwargs)
        assert outcome(new, value, **kwargs) == expected, (value, limits, kwargs)
        tripped += isinstance(expected[0], str)
    assert 20 < tripped < 380, "the cases should exercise both success and limits"


def test_every_limit_is_reached_by_the_cases():
    seen = set()
    for seed in range(20):
        rng = random.Random(seed)
        for _ in range(400):
            value, limits = random_value(rng), random_limits(rng)
            result, _ = outcome(Budget(limits), value, ast=rng.random() < 0.5)
            if isinstance(result, str):
                seen.add(result.split()[3])
    assert seen == {
        "max_steps",
        "max_ast_nodes",
        "max_depth",
        "max_collection_items",
        "max_value_nodes",
        "max_value_bytes",
        "max_integer_bits",
    }


def test_a_machine_and_its_state_match_the_reference():
    from edsl.examples.shared_state.survey_quota import build_survey
    from edsl.sharedstate.dsl_runtime import default_runtime

    survey, _ = build_survey()
    step = next(iter(survey._state_reads.values()))[0]
    for machine in step.definition.machines.values():
        state = default_runtime().initial_state(machine)
        for value, ast in ((machine, True), (state, False), (machine.to_dict(), True)):
            limits = ExecutionLimits()
            assert outcome(Budget(limits), value, ast=ast) == outcome(
                ReferenceBudget(limits), value, ast=ast
            )


def test_repeated_expression_reads_and_collection_entries_match_plain_walks():
    rng = random.Random(952)
    for _ in range(2000):
        value, limits = random_value(rng), random_limits(rng)
        new, reference = Budget(limits), ReferenceBudget(limits)
        new.read_sizes = {}
        for pair in ((value,), ("key", value)):
            expected, steps = outcome(reference, value)
            if isinstance(expected, tuple) and isinstance(expected[0], str):
                # A dataclass class with missing attributes is not DSL data.
                break
            if isinstance(expected, str):
                with pytest.raises(ResourceLimitError) as error:
                    new.evaluated(value)
                assert (str(error.value), new.steps) == (expected, steps)
                break
            new.evaluated(value)
            assert new.steps == steps
            expected, steps = outcome(reference, pair, start_depth=1)
            try:
                actual = new.entry(pair)
            except ResourceLimitError as error:
                actual = str(error)
            assert (actual, new.steps) == (expected, steps)
            if isinstance(expected, str):
                break
