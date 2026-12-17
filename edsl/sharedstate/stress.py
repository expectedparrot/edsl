"""Seeded cooperative interleavings of local shared-state interviews."""

from collections import Counter
from copy import copy, deepcopy
import random
import json

from .explorer import Explorer, Simulation
from .model import canonical_json


def _booking(state, constants):
    active = [b for b in state["bookings"].values() if b["status"] != "released"]
    return all(
        len({b[key] for b in active}) == len(active)
        for key in ("slot", "respondent_id")
    )


def _quota(state, constants):
    counts = Counter(state["admissions"].values())
    return all(n <= constants["limits"].get(group, 0) for group, n in counts.items())


def _balances(state, constants):
    ledger = state.get("auction", state)
    return all(n >= 0 for n in ledger["cash"].values()) and ledger["seller_cash"] >= 0


def _stock(state, constants):
    return (
        state["stock"] >= 0
        and state["stock"] + sum(state["inventory"].values())
        == constants["initial_stock"]
    )


BUILTINS = {
    "AppointmentBooking": {"unique_active_bookings": _booking},
    "SurveyQuota": {"group_limits": _quota},
    "PostedPriceMarket": {"nonnegative_balances": _balances, "stock_conserved": _stock},
    "SecondPriceAuction": {"nonnegative_balances": _balances},
    "UniformPriceAuction": {"nonnegative_balances": _balances},
}


def _schedule(source, seed, concurrency):
    """Each cursor keeps its own view. Only committed state and versions are shared."""
    rng = random.Random(seed)
    states, versions = {}, {}
    active = []
    queue = iter(enumerate(source.people))
    events = []
    while True:
        while len(active) < concurrency:
            item = next(queue, None)
            if item is None:
                break
            index, person = item
            run = Simulation(source)
            run.states = states
            run.versions = versions
            active.append((index, run.steps(index, person, True)))
        if not active:
            break
        slot = rng.randrange(len(active))
        index, cursor = active[slot]
        try:
            event = next(cursor)
        except StopIteration:
            active.pop(slot)
            continue
        except Exception as exc:
            return events, f"Interview {index + 1}: {type(exc).__name__}: {exc}"
        if event["kind"] in ("question", "compute") and "machine" in event:
            key = event["machine"]
            space = canonical_json(event["scope"])
            event["state"] = states.get((key, space), event["state"])
            event["version"] = versions.get((json.loads(key)[0], space), 0)
            event["complete"] = source.runtime.complete(
                source.machines[key], event["state"]
            )
        events.append(event)
        if event["kind"] == "question" and "answer" not in event:
            raise ValueError(
                f"Supply an answer for {event['label']} for participant {index + 1}"
            )
    return events, None


def stress_test(
    source,
    *,
    people=None,
    respondents=None,
    simulations=20,
    concurrency=2,
    seed=0,
    invariants=None,
    require_no_rejections=False,
    output=None,
):
    """Randomize scheduling, holding participant answers or demo policies fixed.

    Each named predicate in invariants receives a copy of a write event and
    must return a boolean. A rejection is a valid outcome by default.
    """
    if (
        any(type(x) is not int or x < 1 for x in (simulations, concurrency))
        or type(seed) is not int
    ):
        raise ValueError(
            "Use positive integers for simulations and concurrency and an integer seed"
        )
    model = (
        copy(source)
        if isinstance(source, Explorer)
        else Explorer(source, people=people)
    )
    if model.mode != "survey":
        raise ValueError(
            "Stress tests require a Survey or Jobs with shared-state bindings"
        )
    if people is not None:
        model.validate_people(people)
        model.people = people
    if respondents is not None:
        if type(respondents) is not int or not 1 <= respondents <= len(model.people):
            raise ValueError(
                "respondents must select a nonempty prefix of the supplied interviews"
            )
        model.people = model.people[:respondents]
    model.validate_people(model.people)
    model.parallel = None
    checks = {
        "rejections_preserve_state": lambda event: event["status"] != "rejected"
        or event["before"] == event["state"]
    }
    if require_no_rejections:
        checks["no_rejections"] = lambda event: event["status"] != "rejected"
    builtins = {key: BUILTINS.get(m.name, {}) for key, m in model.machines.items()}
    names = {
        "interviews_finish",
        *checks,
        *[name for group in builtins.values() for name in group],
    }
    for name, predicate in (invariants or {}).items():
        if (
            not isinstance(name, str)
            or not name
            or name in names
            or not callable(predicate)
        ):
            raise ValueError(f"Invalid or duplicate invariant: {name}")
        names.add(name)
        checks[name] = predicate

    counts = {name: dict(passed=0, failed=0, skipped=0) for name in sorted(names)}
    failures = []
    examples = []
    rejected = Counter()
    for trial in range(seed, seed + simulations):
        events, exception = _schedule(model, trial, concurrency)
        tested = {"interviews_finish"}
        violations = {}
        if exception:
            violations["interviews_finish"] = dict(event=len(events), reason=exception)
        for index, event in enumerate(events, 1):
            if event["kind"] != "write":
                continue
            if event["status"] == "rejected":
                rejected[event["reason_code"]] += 1
            machine = model.machines[event["machine"]]
            predicates = builtins[event["machine"]]
            for name, predicate in {**checks, **predicates}.items():
                tested.add(name)
                if name in violations:
                    continue
                ok = (
                    predicate(event["state"], machine.constants)
                    if name in predicates
                    else predicate(deepcopy(event))
                )
                if type(ok) is not bool:
                    raise TypeError(f"Invariant {name} must return True or False")
                if not ok:
                    violations[name] = dict(
                        event=index, reason=event.get("reason") or event["label"]
                    )
        for name, record in counts.items():
            record[
                "failed"
                if name in violations
                else "passed"
                if name in tested
                else "skipped"
            ] += 1
        if violations:
            failures.append(dict(seed=trial, violations=violations))
        if output and (violations or trial == seed):
            if violations and len(failures) == 1:
                examples.clear()
            if events:
                examples.append(
                    dict(
                        seed=trial,
                        events=events,
                        violations=violations,
                        position=max(
                            0,
                            min((v["event"] for v in violations.values()), default=1)
                            - 1,
                        ),
                    )
                )
    report = dict(
        simulations=simulations,
        seed=seed,
        concurrency=concurrency,
        respondents=len(model.people),
        passed=simulations - len(failures),
        failed=len(failures),
        checks=counts,
        rejections=dict(rejected),
        failures=failures,
    )
    if output:
        from .standalone import write_replay

        report["output"] = write_replay(model, output, runs=examples, report=report)
    return report
