"""Draw the order of one respondent's answer choices and matrix rows.

The runner and Humanize both call these, so a model run and a human survey never
draw or record that order differently. Four kinds of draw:

- A fixed option list in ``questions_to_randomize`` is shuffled up front, from
  its own seed (``draw_option_permutations``). The order is what is shown; the
  seed is kept so ``replay_option_draw`` can reproduce it.
- A list that isn't known until the interview runs (a template or a
  ``{"from", "add"}`` list), and any question with ``option_sample_size``, gets
  a seed up front (``draw_deferred_options``). Once its options are resolved,
  ``replay_option_draw`` shuffles or samples them from that seed.
- A linear scale or matrix answer scale is shown forward or reversed
  (``draw_scale_directions``), from separate seeds or one shared seed; ``scale_direction``
  gives the direction a seed draws, and ``present_scale`` puts the options in it.
- A matrix with ``randomize_items`` gets a seed up front (``draw_row_seeds``).
  Once its rows are resolved, ``replay_row_draw`` shuffles them from that seed,
  keeping ``items_to_pin`` in place.

All use the global generator by default. Pass one ``rng`` through the draw
functions to replay an attempt without changing global random state.
"""

import random
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypedDict, TypeVar

if TYPE_CHECKING:
    from ..questions import QuestionBase

T = TypeVar("T")
ScaleDirection = Literal["forward", "reverse"]


class _OptionDraw(TypedDict):
    """Persisted draw parameters for an option list resolved at interview time."""

    seed: int
    pin_options: list


class OptionRandomization(_OptionDraw, total=False):
    sample_size: int


class Sampler(Protocol):
    """What a shuffle draws from: a ``random.Random``, or the ``random`` module itself."""

    def sample(self, population: Sequence[T], k: int) -> list[T]: ...


class SeedSource(Protocol):
    """What seeds are drawn from: a ``random.Random``, or the ``random`` module itself."""

    def getrandbits(self, k: int, /) -> int: ...


def shuffle_pinned(
    items: Sequence[T], pinned_values: Collection[Any], rng: Sampler
) -> list[T]:
    """``items`` shuffled by ``rng``, with each value in ``pinned_values`` kept in place."""
    pinned = {i: value for i, value in enumerate(items) if value in pinned_values}
    movable = rng.sample(
        [value for value in items if value not in pinned_values],
        len(items) - len(pinned),
    )
    result: list[Any] = [None] * len(items)
    for index, value in pinned.items():
        result[index] = value
    movable_iter = iter(movable)
    return [next(movable_iter) if value is None else value for value in result]


def draw_option_permutations(
    questions: Iterable["QuestionBase"],
    questions_to_randomize: Collection[str],
    options_to_pin: Mapping[str, list] | None = None,
    *,
    rng: SeedSource = random,
) -> dict[str, tuple[int, list]]:
    """Each fixed option list's seed and the order it draws, by question name.

    ``questions`` are the survey's questions being asked. A list with fewer than two
    options, or one that isn't a list yet, is left out.

    The seed reproduces the order from the options as written and the question's
    pins: ``replay_option_draw(name, options, {"seed": seed, "pin_options": pins})``.
    An option that is itself a template is shuffled as written and filled in later.
    """
    if not questions_to_randomize:
        return {}

    permutations: dict[str, tuple[int, list]] = {}
    for question in questions:
        name = question.question_name
        if name not in questions_to_randomize:
            continue
        options = getattr(question, "question_options", None)
        if options and isinstance(options, list) and len(options) > 1:
            draw: OptionRandomization = {
                "seed": rng.getrandbits(64),
                "pin_options": list((options_to_pin or {}).get(name, [])),
            }
            permutations[name] = (
                draw["seed"],
                replay_option_draw(name, options, draw),
            )
    return permutations


def draw_deferred_options(
    questions: Iterable["QuestionBase"],
    questions_to_randomize: Collection[str],
    option_sample_sizes: Mapping[str, int],
    options_to_pin: Mapping[str, list] | None = None,
    *,
    rng: SeedSource = random,
) -> dict[str, OptionRandomization]:
    """The seed of each draw made once options are resolved, by question name.

    A question with an option sample size samples ``sample_size`` choices; one
    to randomize whose options are a template or a ``{"from", "add"}`` list is
    shuffled, keeping ``pin_options`` in place. ``questions_to_randomize``
    should already leave out the questions that sample.
    """
    draws: dict[str, OptionRandomization] = {}
    for question in questions:
        name = question.question_name
        if name in option_sample_sizes:
            draws[name] = {
                "seed": rng.getrandbits(64),
                "pin_options": [],
                "sample_size": option_sample_sizes[name],
            }
        elif name in questions_to_randomize and isinstance(
            question.to_dict().get("question_options"), (str, dict)
        ):
            draws[name] = {
                "seed": rng.getrandbits(64),
                "pin_options": list((options_to_pin or {}).get(name, [])),
            }
    return draws


def replay_option_draw(
    name: str, options: Any, draw: OptionRandomization, *, strict: bool = True
) -> Any:
    """A question's resolved ``options`` as its deferred ``draw`` presents them.

    ``options`` is whatever resolution produced; only a list can be drawn.

    The draw is a sample when its ``sample_size`` is set; a missing or None
    ``sample_size`` means a shuffle.

    With ``strict=False``, options that can't be drawn come back unchanged for a
    shuffle and as None for a sample, instead of raising.
    """
    samples = draw.get("sample_size") is not None
    if not isinstance(options, list):
        if strict:
            raise ValueError(
                f"Randomized options for question {name!r} must resolve to a list; "
                f"got {type(options).__name__}."
            )
        return None if samples else options
    rng = random.Random(draw["seed"])
    if samples:
        from ..questions.exceptions import QuestionValueError

        size = draw["sample_size"]
        if len(set(map(str, options))) != len(options):
            if strict:
                raise QuestionValueError(f"{name!r} needs a pool of unique choices.")
            return None
        if size > len(options):
            if strict:
                raise QuestionValueError(
                    f"{name!r} needs {size} choices but its pool contains {len(options)}."
                )
            return None
        return rng.sample(options, size)
    return shuffle_pinned(options, draw["pin_options"], rng)


def scale_direction(seed: int) -> ScaleDirection:
    """The direction a scale's ``seed`` draws: forward or reverse with even odds."""
    return random.Random(seed).choice(("forward", "reverse"))


def draw_scale_directions(
    question_names: Iterable[str], rng: SeedSource = random, *, consistent: bool = False
) -> dict[str, tuple[int, ScaleDirection]]:
    """Each scale's seed and the direction it draws, by question name.

    ``scale_direction(seed)`` reproduces each direction.
    """
    directions: dict[str, tuple[int, ScaleDirection]] = {}
    shared = rng.getrandbits(64) if consistent else None
    for name in question_names:
        seed = shared if shared is not None else rng.getrandbits(64)
        directions[name] = (seed, scale_direction(seed))
    return directions


def present_scale(
    options: Sequence[T], direction: ScaleDirection, pins: Collection[Any] = (),
    *, groups: Mapping[T, str] | None = None,
) -> list[T]:
    """Apply a saved direction, preserving the order within each heading."""
    if groups:
        from itertools import groupby

        if pins:
            raise ValueError("Grouped reversal cannot pin individual options.")
        runs = [list(run) for _, run in groupby(options, groups.__getitem__)]
        if direction == "reverse":
            runs.reverse()
        return [key for run in runs for key in run]
    if direction == "forward":
        return list(options)
    choices = iter(v for v in reversed(options) if v not in pins)
    return [v if v in pins else next(choices) for v in options]


def draw_row_seeds(
    questions: Iterable["QuestionBase"], *, shared_direction: ScaleDirection | None = None,
    rng: SeedSource = random,
) -> dict[str, int]:
    """A row seed for each matrix with ``randomize_items``, by question name.

    ``questions`` are the survey's questions being asked. The rows are shuffled
    once resolved, with ``replay_row_draw``.
    """
    seeds = {}
    for question in questions:
        if not question.to_dict().get("randomize_items"):
            continue
        seed = rng.getrandbits(64)
        if getattr(question, "consistent_item_reversal", False):
            # Reserve one bit for direction only on grids with a reversal.
            # Keep a distinct 63-bit draw for the rest of each grid.
            if shared_direction is None:
                shared_direction = "reverse" if seed & 1 else "forward"
            seed = (seed & ~1) | int(shared_direction == "reverse")
        seeds[question.question_name] = seed
    return seeds


def replay_row_draw(
    items: Sequence[T], items_to_pin: Collection[Any], seed: int,
    items_to_reverse: Collection[Any] = (),
) -> list[T]:
    """Replay a row permutation, optionally reversing a separate set of slots."""
    if not items_to_reverse:
        return shuffle_pinned(items, items_to_pin, random.Random(seed))
    group = set(items_to_reverse)
    slots = [i for i, key in enumerate(items) if key in group]
    if len(slots) != len(group) or group.intersection(items_to_pin):
        raise ValueError("Reversal rows must occupy distinct unpinned positions")
    rows = shuffle_pinned(items, [*items_to_pin, *group], random.Random(seed >> 1))
    if seed & 1:
        for dest, src in zip(slots, reversed(slots)):
            rows[dest] = items[src]
    return rows
