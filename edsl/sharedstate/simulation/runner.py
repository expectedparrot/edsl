"""Reference executor. Only declared views can cross machine boundaries."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import dataclass
from itertools import product

from ..dsl import seeded_order
from ..dsl_runtime import default_runtime
from .decisions import Decisions
from .plan import Ask, Call, Each, Pair, Parallel, Repeat, Sweep, When, _source, _steps


@dataclass
class SimulationResults:
    """Row-oriented JSON for interchange and EDSL Datasets for analysis."""

    rows: dict[str, list[dict]]

    @staticmethod
    def _table(rows):
        from edsl.dataset import Dataset

        return Dataset([{k: [row[k] for row in rows]} for k in rows[0]] if rows else [])

    @property
    def runs(self):
        return self._table(self.rows["runs"])

    @property
    def rounds(self):
        return self._table(self.rows["rounds"])

    @property
    def events(self):
        return self._table(self.rows["events"])

    @property
    def decisions(self):
        return self._table(self.rows.get("decisions", []))

    def measure(self, **expressions):
        """Derive columns offline from saved runs and any saved round history.

        No simulation or inference runs. Events and decision logs are retained.
        """
        from .measurements import RESERVED, validate

        runs = self.rows["runs"]
        if not runs:
            raise ValueError("Expected saved trial rows")
        columns = {k for k in runs[0] if k.isidentifier() and k not in RESERVED}
        observer = validate(columns, expressions)
        runtime = default_runtime()
        rows = dict(self.rows)
        for table in ("runs", "rounds"):
            rows[table] = []
            for i, row in enumerate(self.rows[table]):
                try:
                    if expressions.keys() & row.keys():
                        raise ValueError("Measurement overwrites a saved column")
                    values = {k: row[k] for k in columns}
                    current = {"round": row["round"], "seed": str(row["seed"])}
                    extra = runtime.render_view(observer, values, current=current)
                except (ArithmeticError, TypeError, ValueError, KeyError) as exc:
                    raise ValueError(f"Cannot measure {table} row {i}: {exc}") from exc
                rows[table].append({**row, **extra})
        return SimulationResults(rows)

    def decision_support(self, *others):
        """Group identical Ask inputs across runs and count distinct replies.

        A factorial cell may change information hidden from the deciding actor.
        Group by role, question/model specification and visible scenario. Counts
        include repeated answers, including any served from a cache.
        """
        groups = {}
        for result in (self, *others):
            for row in result.rows.get("decisions", []):
                key = (
                    row["machine"],
                    row["spec_hash"],
                    json.dumps(row["scenario"], sort_keys=True),
                )
                if key not in groups:
                    groups[key] = dict(
                        machine=row["machine"],
                        question=row["question"],
                        model=row["model"],
                        spec_hash=row["spec_hash"],
                        scenario=deepcopy(row["scenario"]),
                        count=0,
                        answers={},
                    )
                group = groups[key]
                group["count"] += 1
                group["answers"][json.dumps(row["answer"], sort_keys=True)] = row[
                    "answer"
                ]
        rows = []
        for group in groups.values():
            answers = list(group.pop("answers").values())
            rows.append(
                dict(**group, distinct_answers=len(answers), answers=deepcopy(answers))
            )
        return self._table(rows)

    def decision_report(self, path, *, title="Simulation decisions", description=""):
        """Save an offline trace. Includes scenario inputs and model answers."""
        from pathlib import Path
        from .decision_report import render_decisions

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        page = render_decisions(self.rows.get("decisions", []), title, description)
        path.write_text(page, encoding="utf-8")
        return path

    def members(self, *columns, table="rounds"):
        """Expand aligned population views to one row per member and observation."""
        if not columns or table not in ("rounds", "runs"):
            raise ValueError("Choose population columns from rounds or runs")
        expanded = []
        for row in self.rows[table]:
            arrays = [row.get(k) for k in columns]
            if (
                not all(isinstance(a, list) for a in arrays)
                or len({len(a) for a in arrays}) != 1
            ):
                raise ValueError("Expected aligned population columns")
            context = {
                k: v
                for k, v in row.items()
                if k in ("run_id", "round", "replicate", "seed")
                or k.startswith("param.")
            }
            for index, values in enumerate(zip(*arrays)):
                expanded.append(
                    {**context, "member_index": index, **dict(zip(columns, values))}
                )
        return self._table(expanded)

    @classmethod
    def from_json(cls, text):
        rows = json.loads(text)
        if not isinstance(rows, dict) or set(rows) not in (
            {"runs", "rounds", "events"},
            {"runs", "rounds", "events", "decisions"},
        ):
            raise ValueError("Expected simulation result tables")
        for name, table in rows.items():
            if not isinstance(table, list) or not all(
                isinstance(row, dict) and row.keys() == table[0].keys() for row in table
            ):
                raise ValueError(f"Inconsistent rows in {name}")
        return cls(rows)

    def to_dict(self):
        return self.rows

    def to_json(self):
        return json.dumps(self.rows, allow_nan=False)


@dataclass
class SimulationColumns:
    """Column-oriented output, directly consumable by EDSL Dataset."""

    columns: dict[str, dict[str, list]]

    @staticmethod
    def _table(fields):
        from edsl.dataset import Dataset

        return Dataset([{name: values} for name, values in fields.items()])

    @property
    def runs(self):
        return self._table(self.columns["runs"])

    @property
    def rounds(self):
        return self._table(self.columns["rounds"])

    @property
    def events(self):
        return self._table(self.columns["events"])

    def to_results(self):
        """Materialize ordinary row-oriented tables only when needed."""
        return SimulationResults(
            {
                table: [
                    dict(zip(fields, values))
                    for values in zip(*fields.values(), strict=True)
                ]
                for table, fields in self.columns.items()
            }
        )


class _Trial:
    def __init__(
        self, plan, runtime, prepared, params, metadata, rows, decisions, frames=None
    ):
        self.frames = frames
        self.decisions = decisions
        self.plan, self.runtime, self.params = plan, runtime, params
        self.meta, self.rows = metadata, rows
        self.machines = {k: machine for k, (machine, _) in prepared.items()}
        self.states = {
            name: [
                (
                    deepcopy(initial)
                    if initial is not None
                    else runtime.initial_state(machine)
                )
                for _ in range(plan.size(name))
            ]
            for name, (machine, initial) in prepared.items()
        }
        self.round = self.step = self.rejections = 0
        self.views = {}

    def context(self, name, i):
        return {
            "index": i,
            "round": self.round,
            "seed": str(self.meta["seed"]),
            "key": f"{self.round}:{self.step}:{name}:{i}",
        }

    def view(self, name, i):
        if (name, i) not in self.views:
            self.views[name, i] = self.runtime.render_view(
                self.machines[name],
                self.states[name][i],
                current=self.context(name, i),
            )
        return self.views[name, i]

    def read(self, binding):
        op, args = binding.op, binding.args
        name = args[0]
        if op == "literal":
            return name
        if op == "param":
            return self.params[name]
        if op == "view":
            return self.view(name, args[2] or 0)[args[1]]
        if op == "views":
            return [self.view(name, i)[args[1]] for i in range(self.plan.size(name))]
        if op == "complete":
            return all(
                self.runtime.complete(self.machines[name], s) for s in self.states[name]
            )
        if op in ("any", "all"):
            return (any if op == "any" else all)(self.condition(x) for x in args)
        raise ValueError(f"Unexpected binding {op}")

    def condition(self, source):
        value = self.read(source)
        if type(value) is not bool:
            raise ValueError("Expected a Boolean condition")
        return value

    def shuffled(self, name):
        order = self.runtime.evaluate(
            seeded_order(
                list(map(str, range(self.plan.size(name)))),
                seed=str(self.meta["seed"]),
                scope=name,
                key=f"{self.round}:{self.step}",
            ),
            {},
        )
        return map(int, order)

    def pairs(self, step):
        groups = {}
        for i in self.shuffled(step.target):
            view = self.view(step.target, i)
            a, b = view[step.left], view[step.right]
            if type(a) is not bool or type(b) is not bool or (a and b):
                raise ValueError("Pair selectors must be disjoint Boolean views")
            if a or b:
                key = view[step.by] if step.by is not None else ""
                if not isinstance(key, str):
                    raise ValueError("Pair.by requires text values")
                left, right = groups.setdefault(key, ([], []))
                (left if a else right).append(i)
        for left, right in groups.values():
            for i, j in zip(left, right):
                for here, other in ((i, j), (j, i)):
                    yield (
                        here,
                        {
                            k: self.view(step.target, other)[v]
                            for k, v in step.inputs.items()
                        },
                    )

    def lookup_index(self, target, by):
        index = {}
        for j in range(self.plan.size(target)):
            key = self.view(target, j)[by]
            if key is None:
                continue
            if not isinstance(key, str) or key in index:
                raise ValueError(f"Lookup needs unique text keys in {target}.{by}")
            index[key] = j
        return index

    def requests(self, call, mode, ask=None):
        if isinstance(call, Pair):
            yield from self.pairs(call)
            return
        name = call.target
        order = self.shuffled(name) if mode == "random" else range(self.plan.size(name))
        bindings = {k: _source(v) for k, v in call.inputs.items()}
        if ask is not None:
            # Keep scenario and command inputs separate even when names overlap.
            bindings.update({(k,): _source(v) for k, v in ask.scenario.items()})
        # One index per join key and snapshot, even when reading several columns.
        indices_by_key = {
            (target, by): self.lookup_index(target, by)
            for target, by in {
                (v.args[0], v.args[2]) for v in bindings.values() if v.op == "lookup"
            }
        }
        shared = None
        for i in order:
            if isinstance(call, Each) and call.where is not None:
                selected = self.view(name, i)[call.where]
                if type(selected) is not bool:
                    raise ValueError("Each.where requires a Boolean view")
                if not selected:
                    continue
            if shared is None or mode != "simultaneous":
                shared = {
                    k: self.read(v)
                    for k, v in bindings.items()
                    if v.op not in ("member", "own", "gather", "lookup", "answer")
                }
            inputs = shared.copy()
            for k, v in bindings.items():
                if v.op == "member":
                    inputs[k] = self.plan.machines[name].members[i][v.args[0]]
                elif v.op == "own":
                    inputs[k] = self.view(name, i)[v.args[0]]
                elif v.op == "lookup":
                    target, key, by, match = v.args
                    value = self.view(name, i)[match]
                    index = indices_by_key[target, by]
                    if value is None:
                        inputs[k] = None
                    elif not isinstance(value, str) or value not in index:
                        raise ValueError(
                            f"Lookup needs a matching text key in {target}.{by}"
                        )
                    else:
                        inputs[k] = self.view(target, index[value])[key]
                elif v.op == "gather":
                    target, key, indices = v.args
                    inputs[k] = [
                        self.view(target, j)[key]
                        for j in self.plan.machines[name].members[i][indices]
                    ]
            if ask is not None:
                scenario = {key: inputs.pop((key,)) for key in ask.scenario}
                answer = self.decisions.ask(
                    spec=ask.job,
                    scenario=scenario,
                    run_id=self.meta["run_id"],
                    seed=self.meta["seed"],
                    round=self.round,
                    step=self.step,
                    machine=name,
                    index=i,
                )
                for k, v in bindings.items():
                    if v.op == "answer":
                        inputs[k] = answer
            yield i, inputs

    def group(self, calls):
        # Stage all updates until every target has read the same snapshot.
        self.step += 1
        self.views.clear()
        pending = []
        if self.frames is not None:
            event_start = len(self.rows["events"])
            decision_start = len(self.decisions.rows)
        for call in calls:
            ask = call if isinstance(call, Ask) else None
            if ask is not None:
                call = ask.then
            name = call.target
            mode = call.mode if isinstance(call, Each) else "simultaneous"
            for i, inputs in self.requests(call, mode, ask):
                result = self.runtime.execute(
                    self.machines[name],
                    self.states[name][i],
                    call.command,
                    inputs,
                    current=self.context(name, i),
                )
                event = result.event
                if event["status"] == "rejected":
                    if isinstance(call, Pair):
                        raise ValueError(
                            f"Pair rejected on {name}[{i}]: {event['reason_code']}"
                        )
                    self.rejections += 1
                if self.plan.trace:
                    self.rows["events"].append(
                        {
                            "run_id": self.meta["run_id"],
                            "round": self.round,
                            "step": self.step,
                            "machine": name,
                            "index": i,
                            "command": call.command,
                            "inputs": event["inputs"],
                            "status": event["status"],
                            "reason_code": event["reason_code"],
                        }
                    )
                if mode == "simultaneous":
                    pending.append((name, i, result.state))
                else:
                    self.states[name][i] = result.state
                    self.views.pop((name, i), None)
        for name, i, state in pending:
            self.states[name][i] = state
        self.views.clear()
        if self.frames is not None:
            self.frames.append(
                {
                    **self.meta,
                    "round": self.round,
                    "step": self.step,
                    "events": deepcopy(self.rows["events"][event_start:]),
                    "decisions": deepcopy(self.decisions.rows[decision_start:]),
                    "states": deepcopy(self.states),
                }
            )

    def execute(self, steps):
        for step in _steps(steps):
            if isinstance(step, Sweep):
                items = self.read(step.items)
                if not isinstance(items, (tuple, list)):
                    raise ValueError("Sweep requires a sequence")
                for value in items:
                    for command in step.commands():
                        self.group(
                            [
                                Call(
                                    step.target,
                                    command,
                                    {**step.inputs, step.item: _source(value)},
                                )
                            ]
                        )
            elif isinstance(step, When):
                if self.condition(step.condition):
                    self.execute(step.steps)
            elif isinstance(step, Repeat):
                for _ in range(step.times):
                    self.execute(step.steps)
            elif isinstance(step, Parallel):
                self.group(_steps(step.steps))
            else:
                self.group([step])

    def run(self, observer):
        self.execute(self.plan.setup)
        outputs = self.plan.raw_outputs()
        while True:
            done = self.plan.until is not None and self.condition(self.plan.until)
            last = done or self.round == self.plan.max_rounds
            if self.plan.history or last:
                values = {key: self.read(v) for key, v in outputs.items()}
                if observer is not None:
                    current = {"round": self.round, "seed": str(self.meta["seed"])}
                    values.update(
                        self.runtime.render_view(observer, values, current=current)
                    )
                row = {
                    **self.meta,
                    "round": self.round,
                    "rejections": self.rejections,
                    **values,
                }
                if self.plan.history:
                    self.rows["rounds"].append(row)
                if last:
                    self.rows["runs"].append(
                        {**row, "stop_reason": "until" if done else "max_rounds"}
                    )
                    return
            self.round += 1
            self.step = 0
            self.views.clear()
            self.execute(self.plan.schedule)


def run(plan, *, replay=None, cache=False):
    with Decisions(replay, cache) as decisions:
        return SimulationResults(decisions.finish(_simulate(plan, decisions)))


def replay_steps(plan, result):
    from dataclasses import replace

    if not isinstance(result, SimulationResults):
        raise TypeError("Expected saved SimulationResults for offline replay")
    frames = []
    with Decisions(replay=result) as decisions:
        rows = decisions.finish(_simulate(replace(plan, trace=True), decisions, frames))
    if rows["runs"] != result.rows["runs"]:
        raise ValueError("Replayed final outputs differ from the saved run")
    return frames


def _simulate(plan, decisions, frames=None):
    rows = {"runs": [], "rounds": [], "events": []}
    runtime = default_runtime()
    # Initial expressions see only the definition, with no member, parameter
    # or trial context. Reuse the template, never a member's working state.
    prepared = {k: runtime._prepare_simulation(plan.machine(k)) for k in plan.machines}
    observer = plan._measurement_machine() if plan.measurements else None
    keys = sorted(plan.axes)
    for values in product(*(plan.axes[k] for k in keys)):
        params = {**plan.parameters, **dict(zip(keys, values))}
        for replicate in range(plan.repetitions):
            meta = {
                "run_id": len(rows["runs"]),
                "replicate": replicate,
                "seed": plan.seed + replicate,
                **{"param." + k: v for k, v in params.items()},
            }
            trial = _Trial(
                plan, runtime, prepared, params, meta, rows, decisions, frames
            )
            try:
                trial.run(observer)
            except (ValueError, TypeError, ArithmeticError) as exc:
                raise ValueError(
                    f"Run {meta['run_id']} round {trial.round} step {trial.step}: {exc}"
                ) from exc
    return rows
