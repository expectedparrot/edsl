"""Run matched policy comparisons and replay saved views, commands and scores."""

import difflib
import json
import random
from concurrent.futures import ThreadPoolExecutor
from statistics import mean, stdev

from edsl.sharedstate import Machine, Runtime
from edsl.sharedstate.dsl_runtime import DSLValidationError

from .design import DESIGNS, build, generate, seed_stream
from .outcomes import score
from .participants import baseline, model_action, packet


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def save(path, obj):
    temp = path.with_suffix(".tmp")
    temp.write_text(encode(obj), encoding="utf-8")
    temp.replace(path)


def read(path):
    return json.loads(path.read_bytes())


def schedule(machine):
    for phase in machine.constants["phases"]:
        for actor in machine.constants["turns"][phase]:
            yield phase, actor


def execute(case, machine, decide, checkpoint=None):
    """A single writer serializes operations. Only the rendered packet reaches decide."""
    runtime = Runtime()
    state = runtime.initial_state(machine)
    events = []
    log = dict(machine=machine.to_dict(), events=events)
    for phase, actor in schedule(machine):
        context = {"name": actor}
        feedback = None
        for attempt in range(3):
            view = runtime.render_view(machine, state, current=context)
            # EDSL decodes literal sequences as tuples. The participant wire format is JSON.
            request = json.loads(encode(packet(case["task"], phase, actor, view)))
            if feedback:
                request["retry"] = feedback
            raw = decide(request)
            try:
                inputs = json.loads(raw)
                json.dumps(inputs, allow_nan=False)
                if not isinstance(inputs, dict):
                    raise ValueError("Expected a JSON object")
            except ValueError:
                status, reason = "invalid", "Return one JSON object only"
            else:
                try:
                    result = runtime.execute(
                        machine, state, phase, inputs, current=context
                    )
                except DSLValidationError as exc:
                    status, reason = "invalid", str(exc)
                else:
                    state = result.state
                    status = result.event["status"]
                    reason = result.event["reason_code"]
            events.append(dict(request=request, raw=raw, status=status, reason=reason))
            if checkpoint:
                checkpoint(log)
            if status == "applied":
                break
            feedback = {"previous": raw, "error": reason}
        else:
            raise ValueError(f"{actor} could not complete {phase} after 3 attempts")
    if not runtime.complete(machine, state):
        raise ValueError("Schedule did not complete")
    log.update(state=state, metrics=score(case, state))
    return log


def diff(machines):
    left, right = machines

    def lines(name):
        return json.dumps(
            machines[name].to_dict(), sort_keys=True, indent=2
        ).splitlines(True)

    return "".join(
        difflib.unified_diff(lines(left), lines(right), fromfile=left, tofile=right)
    )


def summarize(task, rows):
    control, treatment, endpoint, better = DESIGNS[task]
    metrics = {}
    for key, sample in rows[0][control].items():
        if not isinstance(sample, (int, float)) and key != "regret":
            continue
        pairs = [
            (row[control][key], row[treatment][key])
            for row in rows
            if row[control][key] is not None and row[treatment][key] is not None
        ]
        deltas = [b - a for a, b in pairs]
        metrics[key] = dict(
            pairs=len(pairs),
            control=mean(a for a, _ in pairs) if pairs else None,
            treatment=mean(b for _, b in pairs) if pairs else None,
            delta=mean(deltas) if pairs else None,
            paired_se=stdev(deltas) / len(deltas) ** 0.5 if len(deltas) > 1 else None,
        )
    return dict(
        control=control,
        treatment=treatment,
        primary=endpoint,
        better=better,
        metrics=metrics,
    )


def arm_order(task, seed, index):
    arms = list(DESIGNS[task][:2])
    random.Random(f"arm/{seed_stream(task)}/{seed}/{index}").shuffle(arms)
    return arms


def run(root, tasks, pairs, seed, driver="baseline", model=None, workers=1):
    if workers < 1:
        raise ValueError("Workers must be positive")
    if pairs < 1 or not tasks or len(set(tasks)) != len(tasks):
        raise ValueError("Specify a positive pair count and distinct tasks")
    if driver == "baseline" and model:
        raise ValueError("A model is only used with a model driver")
    root.mkdir(parents=True, exist_ok=False)
    config = dict(tasks=tasks, pairs=pairs, seed=seed, driver=driver, model=model)
    if workers > 1:
        config["workers"] = workers
    save(root / "design.json", config)

    def decide(request):
        if driver == "baseline":
            return json.dumps(baseline(request))
        return model_action(driver, request, model)

    summary = {}
    for task in tasks:

        def run_pair(i):
            folder = root / task / f"{i:04d}"
            folder.mkdir(parents=True)
            case = generate(task, seed, i)
            machines = {arm: build(case, arm) for arm in DESIGNS[task][:2]}
            order = arm_order(task, seed, i)
            save(folder / "pair.json", dict(case=case, order=order))
            (folder / "policy.diff").write_text(diff(machines), encoding="utf-8")
            row = {}
            for arm in order:
                path = folder / f"{arm}.json"
                log = execute(
                    case,
                    machines[arm],
                    decide,
                    (lambda data: save(path, data)) if driver != "baseline" else None,
                )
                save(path, log)
                row[arm] = log["metrics"]
            return row

        # Independent pairs may overlap. Decisions within each pair stay sequential.
        if workers == 1:
            rows = [run_pair(i) for i in range(pairs)]
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                rows = list(pool.map(run_pair, range(pairs)))
        summary[task] = summarize(task, rows)
    save(root / "summary.json", summary)
    return summary


def replay(root):
    """Check every saved decision in order without invoking the original agents."""
    config = read(root / "design.json")
    summary = {}
    count = 0
    for task in config["tasks"]:
        rows = []
        for i in range(config["pairs"]):
            folder = root / task / f"{i:04d}"
            pair = read(folder / "pair.json")
            case = pair["case"]
            if case != generate(task, config["seed"], i) or pair["order"] != arm_order(
                task, config["seed"], i
            ):
                raise ValueError(f"Instance mismatch in {folder}")
            row, machines = {}, {}
            for arm in DESIGNS[task][:2]:
                path = folder / f"{arm}.json"
                saved = read(path)
                machine = Machine.from_dict(saved["machine"])
                if machine.to_dict() != build(case, arm).to_dict():
                    raise ValueError(f"Definition mismatch in {path}")
                machines[arm] = machine
                actions = iter(saved["events"])

                def recorded(request):
                    event = next(actions, None)
                    if event is None or request != event["request"]:
                        raise ValueError(f"Agent view mismatch in {path}")
                    return event["raw"]

                actual = execute(case, machine, recorded)
                if actual != saved:
                    raise ValueError(f"Event, state or score mismatch in {path}")
                count += len(actual["events"])
                row[arm] = actual["metrics"]
            if (folder / "policy.diff").read_text(encoding="utf-8") != diff(machines):
                raise ValueError(f"Policy diff mismatch in {folder}")
            rows.append(row)
        summary[task] = summarize(task, rows)
    if summary != read(root / "summary.json"):
        raise ValueError("Aggregate mismatch")
    return dict(arms=2 * len(summary) * config["pairs"], decisions=count)
