"""Emit actual Rust schedule loops around the existing machine dispatcher."""

import hashlib
import json
import subprocess
import tempfile
from contextlib import contextmanager
from threading import Lock

try:
    from pydantic_core import from_json as _decode_worker
except ImportError:  # Older versions of Pydantic 2
    from json import loads as _decode_worker

from ..model import SharedState
from ..rust_compiler import _ASSETS, RustCompiler, _constants, _quote
from .decisions import Decisions
from .plan import (
    Ask,
    Each,
    Pair,
    Parallel,
    Population,
    Repeat,
    Sweep,
    When,
    _source,
    _steps,
)
from .runner import SimulationColumns, SimulationResults


def _condition(binding):
    op, args = binding.op, binding.args
    if op == "complete":
        return f"s.complete({_quote(args[0])})?"
    if op in ("any", "all"):
        join = " || " if op == "any" else " && "
        return "(" + join.join(map(_condition, args)) + ")"
    return f"boolean({_read(binding)})?"


def _read(binding):
    op, args = binding.op, binding.args
    if op == "literal":
        # The existing emitter's object helper is private to the library.
        _constants(args[0])
        return f"serde_json::from_str::<V>({_quote(json.dumps(args[0],allow_nan=False))}).unwrap()"
    name = _quote(args[0]) if isinstance(args[0], str) else None
    if op == "param":
        return f"s.params[{name}].clone()"
    if op == "view":
        return f"s.view({name},{args[2] or 0},{_quote(args[1])})?"
    if op == "views":
        return f"s.views({name},{_quote(args[1])})?"
    return f"V::Bool({_condition(binding)})"


def _call(call):
    ask = call if isinstance(call, Ask) else None
    if ask is not None:
        call = ask.then
    name = _quote(call.target)
    if isinstance(call, Pair):
        by = "None" if call.by is None else f"Some({_quote(call.by)})"
        bindings = "\n".join(
            f"inputs[{_quote(k)}]=s.view({name},j,{_quote(v)})?;"
            for k, v in call.inputs.items()
        )
        return f"""
        for (a,b) in s.pairs({name},{_quote(call.left)},{_quote(call.right)},{by})? {{
            for (i,j) in [(a,b),(b,a)] {{
                let mut inputs=json!({{}});
                {bindings}
                let before=s.rejections;
                s.execute({name},i,{_quote(call.command)},inputs,true)?;
                if s.rejections!=before {{ return Err(format!("Pair rejected at member {{i}}")); }}
            }}
        }}"""
    mode = call.mode if isinstance(call, Each) else "simultaneous"
    staged = mode == "simultaneous"
    order = f"s.order({name})?" if mode == "random" else f"0..s.states[{name}].len()"
    shared = ["let mut inputs=json!({});"]
    members = []
    guard = ""
    if isinstance(call, Each) and call.where is not None:
        guard = f"if !boolean(s.view({name},i,{_quote(call.where)})?)? {{ continue; }}"
    indices_by_key = {}
    answers = []
    bindings = [("inputs", key, value) for key, value in call.inputs.items()]
    if ask is not None:
        shared.append("let mut scenario=json!({});")
        bindings.extend(("scenario", key, value) for key, value in ask.scenario.items())
    for dest, key, value in bindings:
        v = _source(value)
        if v.op == "answer":
            answers.append(f"inputs[{_quote(key)}]=answer.clone();")
        elif v.op == "gather":
            target, field, indices = map(_quote, v.args)
            members.append(
                f"{dest}[{_quote(key)}]=s.gather({name},i,{indices},{target},{field})?;"
            )
        elif v.op == "lookup":
            target, field, by, match = map(_quote, v.args)
            if (target, by) not in indices_by_key:
                index = f"lookup_{len(indices_by_key)}"
                shared.append(f"let {index}=s.lookup_index({target},{by})?;")
                indices_by_key[target, by] = index
            index = indices_by_key[target, by]
            members.append(
                f"{dest}[{_quote(key)}]=s.lookup({name},i,{match},{target},{field},&{index})?;"
            )
        elif v.op == "own":
            members.append(
                f"{dest}[{_quote(key)}]=s.view({name},i,{_quote(v.args[0])})?;"
            )
        elif v.op == "member":
            members.append(
                f"{dest}[{_quote(key)}]=s.members[{name}][i][{_quote(v.args[0])}].clone();"
            )
        else:
            shared.append(f"{dest}[{_quote(key)}]={_read(v)};")
    if ask is not None:
        spec = _quote(json.dumps(ask.job, allow_nan=False))
        members.append(f"let answer=s.ask({name},i,{spec},scenario)?;")
        members.extend(answers)
    init = "\n".join(shared)
    return f"""{{
        {init if staged else ''}
        for i in {order} {{
            {guard}
            {'let mut inputs=inputs.clone();' if staged else init}
            {'let mut scenario=scenario.clone();' if staged and ask is not None else ''}
            {' '.join(members)}
            s.execute({name},i,{_quote(call.command)},inputs,{str(staged).lower()})?;
        }}
    }}"""


def _schedule(steps):
    code = []
    for step in _steps(steps):
        if isinstance(step, Sweep):
            bindings = "".join(
                f"inputs[{_quote(k)}]={_read(v)};" for k, v in step.inputs.items()
            )
            code.append(
                f"""{{
                let values={_read(step.items)};
                for value in values.as_array().ok_or("Sweep requires a sequence")? {{
                    for command in [{",".join(_quote(c) for c in step.commands())}] {{
                        s.begin();
                        let mut inputs=json!({{}});
                        inputs[{_quote(step.item)}]=value.clone();
                        {bindings}
                        s.execute({_quote(step.target)},0,command,inputs,false)?;
                        s.commit();
                    }}
                }}
            }}"""
            )
        elif isinstance(step, Repeat):
            code.append(f"for _ in 0..{step.times}u64 {{ {_schedule(step.steps)} }}")
        elif isinstance(step, When):
            code.append(
                f"if {_condition(step.condition)} {{ {_schedule(step.steps)} }}"
            )
        else:
            group = _steps(step.steps) if isinstance(step, Parallel) else [step]
            code.extend(["s.begin();", *map(_call, group), "s.commit();"])
    return "\n".join(code)


def _has_ask(steps):
    return any(
        isinstance(step, Ask)
        or (isinstance(step, (When, Parallel, Repeat)) and _has_ask(step.steps))
        for step in _steps(steps)
    )


def _generate(plan):
    design = {
        "parameters": plan.parameters,
        "axes": dict(sorted(plan.axes.items())),
        "members": {
            k: m.members for k, m in plan.machines.items() if isinstance(m, Population)
        },
        "sizes": {k: plan.size(k) for k in plan.machines},
    }
    _constants(design)
    record = "\n".join(
        f"row[{_quote(k)}]={_read(v)};" for k, v in plan.raw_outputs().items()
    )
    if plan.measurements:
        name = _quote(plan._measurement_machine().name)
        # A wide record can exceed the recursion limit of serde_json's
        # token-by-token macro expansion. Copy only public columns at runtime.
        inputs = ",".join(_quote(k) for k in plan.record)
        record += f"""
        let mut request=json!({{
            "op":"render_view", "machine":{name}, "state":{{}},
            "current":{{"round":s.round,"seed":s.seed}}
        }});
        for key in [{inputs}] {{request["state"][key]=row[key].clone();}}
        let measures=edsl_machine::run(&request)?;
        for (key,value) in measures.as_object().ok_or("Invalid measurements")? {{
            row[key.as_str()]=value.clone();
        }}
        """
    return f"""
const HAS_ASK: bool = {str(_has_ask(plan.setup) or _has_ask(plan.schedule)).lower()};
const TRACE: bool = {str(plan.trace).lower()};
const HISTORY: bool = {str(plan.history).lower()};
const RUNS: usize = {plan.run_count};
const REPETITIONS: usize = {plan.repetitions};
const SEED: u64 = {plan.seed};
const MAX_ROUNDS: u64 = {plan.max_rounds};
fn design() -> V {{
    serde_json::from_str({_quote(json.dumps(design,allow_nan=False))}).unwrap()
}}
fn setup(s:&mut Trial) -> R<()> {{ {_schedule(plan.setup)} Ok(()) }}
fn advance(s:&mut Trial) -> R<()> {{ {_schedule(plan.schedule)} Ok(()) }}
fn finished(s:&mut Trial) -> R<bool> {{
    Ok({_condition(plan.until) if plan.until is not None else 'false'})
}}
fn record(s:&mut Trial,row:&mut V) -> R<()> {{ {record} Ok(()) }}
"""


class _Project(RustCompiler):
    def __init__(self, plan, target, optimize, *, equilibrium=None):
        machines = {k: plan.machine(k) for k in plan.machines}
        if plan.measurements:
            observer = plan._measurement_machine()
            machines[observer.name] = observer
        super().__init__(SharedState(**machines), target=target)
        from .typed import specialize

        typed = specialize(plan) if optimize else None
        self.is_typed = typed is not None
        self.plan_code = _generate(plan)
        if typed is None:
            from .typed_layout import columns

            self.plan_code += columns({})[0]
            self.plan_code += (
                "\nfn specialized(_:&Options) -> Option<Tables> { None }\n"
            )
        else:
            self.plan_code += (_ASSETS / "typed.rs").read_text(encoding="utf-8") + typed

        self.plan_code += (
            f"\nconst SOLVING: bool = {str(equilibrium is not None).lower()};\n"
        )
        if equilibrium is None:
            self.plan_code += "\nfn main() -> R<()> { simulation_main() }\n"
        else:
            spec = _quote(json.dumps(equilibrium, allow_nan=False))
            self.plan_code += f"\nconst SOLVER_SPEC: &str = {spec};\n"
            self.plan_code += (
                f"const SOLVER_TYPED: bool = {str(self.is_typed).lower()};\n"
            )
            self.plan_code += (_ASSETS / "equilibrium.rs").read_text(encoding="utf-8")
            solver = "equilibrium"
            if "estimation" in equilibrium:
                solver = "moments"
                self.plan_code += (_ASSETS / "moments.rs").read_text(encoding="utf-8")
            self.plan_code += (
                f"\nfn main() -> R<()> {{ {solver}::solve(solver_workers()?) }}\n"
            )

    def write(self, directory, *, server=False):
        root = super().write(directory)
        src = root / "src"
        (src / "plan.rs").write_text(self.plan_code, encoding="utf-8")
        (src / "main.rs").write_bytes((_ASSETS / "simulation.rs").read_bytes())
        with (src / "lib.rs").open("a") as f:
            f.write(
                "\npub use runtime::{seeded_order,permutation,draw,round_ratio,SplitMix,in_radius};\n"
            )
        return root

    def _cache_path(self, target, cache_dir):
        path = super()._cache_path(target, cache_dir)
        key = hashlib.sha256(self.plan_code.encode())
        key.update((_ASSETS / "simulation.rs").read_bytes())
        key.update(path.name.encode())
        return path.with_name(key.hexdigest() + path.suffix)


class SimulationCompiler:
    """A standalone native executable running an entire fixed design."""

    def __init__(self, plan, *, target="rust", optimize=False):
        self._project = _Project(plan, target, optimize)
        self.is_typed = self._project.is_typed
        self._hosted = _has_ask(plan.setup) or _has_ask(plan.schedule)
        self._seed, self._repetitions = plan.seed, plan.repetitions
        self.names = tuple(plan.machines)
        self.native_modules = self._project.native_modules

    def write(self, directory):
        return self._project.write(directory)

    def build(self, output=None, *, target="native", cache=True, cache_dir=None):
        if target != "native":
            raise ValueError("Simulation plans support rust source and native binaries")
        return self._project.build(output, cache=cache, cache_dir=cache_dir)

    def _options(self, workers, columns):
        if workers is not None and (
            type(workers) is not int or not 1 <= workers < 2**63
        ):
            raise ValueError("workers must be a positive integer")
        if type(columns) is not bool:
            raise ValueError("columns must be Boolean")
        if self._hosted and (columns or workers not in (None, 1)):
            raise ValueError("Ask requires serial, row-oriented execution")

    def run(self, *, replay=None, cache=False, workers=None, columns=False):
        self._options(workers, columns)
        binary = self._project.binary or self.build()
        args = ["--workers", str(workers)] if workers is not None else []
        if columns:
            args.append("--columns")
        with Decisions(replay, cache) as decisions:
            rows = _execute(binary, decisions, args)
            result = decisions.finish(rows)
            return SimulationColumns(result) if columns else SimulationResults(result)

    @contextmanager
    def worker(self, *, workers=None):
        """Keep a compiled local process alive. Each run starts from fresh state."""
        self._options(workers, False)
        if self._hosted:
            raise ValueError("Ask requires the EDSL host, use compiled.run()")
        binary = self._project.binary or self.build()
        with tempfile.TemporaryFile(
            mode="w+", encoding="utf-8"
        ) as errors, subprocess.Popen(
            [binary, "--worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors,
        ) as child:
            try:
                yield _Worker(self, child, errors, workers)
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.wait()


class _Worker:
    def __init__(self, compiler, child, errors, workers):
        self._compiler = compiler
        self._child = child
        self._errors = errors
        self._workers = workers
        self._lock = Lock()
        # Keep seed-only requests on the existing fast path.
        self._requests = {
            columns: b'{"seed":%d,"workers":'
            + json.dumps(workers).encode()
            + b',"columns":'
            + json.dumps(columns).encode()
            + b"}\n"
            for columns in (False, True)
        }

    def run(self, *, seed=None, columns=False, parameters=None):
        """Override the seed or non-grid numeric parameters for one request.

        Supply the original types (signed integers, floats or same-length
        float lists). Omitted values always come from the compiled design.
        """
        self._compiler._options(self._workers, columns)
        if seed is None:
            seed = self._compiler._seed
        if (
            type(seed) is not int
            or not 0 <= seed <= 2**63 - self._compiler._repetitions
        ):
            raise ValueError("Invalid seed range")
        request = self._requests[columns] % seed
        if parameters is not None:
            if not isinstance(parameters, dict) or not all(
                isinstance(k, str) for k in parameters
            ):
                raise ValueError("Expected a map of parameter names to values")
            request = (
                json.dumps(
                    dict(
                        seed=seed,
                        workers=self._workers,
                        columns=columns,
                        parameters=parameters,
                    ),
                    allow_nan=False,
                ).encode()
                + b"\n"
            )
        with self._lock:
            if self._child.poll() is not None:
                raise RuntimeError("Simulation worker is closed")
            try:
                self._child.stdin.write(request)
                self._child.stdin.flush()
                line = self._child.stdout.readline()
            except BrokenPipeError:
                line = ""
            if not line:
                self._errors.seek(0)
                raise RuntimeError(
                    f"Simulation worker exited: {self._errors.read().strip()}"
                )
            try:
                result = _decode_worker(line)
            except ValueError:
                # Preserve stdlib behavior for deeply nested JSON.
                result = json.loads(line)
            if "error" in result:
                raise RuntimeError(f"Compiled simulation failed: {result['error']}")
            return SimulationColumns(result) if columns else SimulationResults(result)


def _execute(binary, decisions, args):
    """Serve newline-delimited Ask requests until Rust emits the final tables."""
    with tempfile.TemporaryFile(
        mode="w+", encoding="utf-8"
    ) as errors, subprocess.Popen(
        [binary, "--edsl-host", *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=errors,
        text=True,
        encoding="utf-8",
    ) as child:
        try:
            for line in child.stdout:
                message = json.loads(line)
                if "ask" not in message:
                    break
                answer = decisions.ask(**message["ask"])
                child.stdin.write(
                    json.dumps({"answer": answer}, allow_nan=False) + "\n"
                )
                child.stdin.flush()
            else:
                message = None
            if child.wait() or message is None:
                errors.seek(0)
                raise RuntimeError(
                    f"Compiled simulation failed: {errors.read().strip()}"
                )
            return message
        finally:
            if child.poll() is None:
                child.kill()
