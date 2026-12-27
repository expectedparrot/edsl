"""Ahead-of-time compilation of validated Machine definitions to a Cargo project."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import threading
import weakref
from copy import deepcopy

from .dsl import Expr, Machine
from .dsl_runtime import CommandResult, DSLValidationError
from .model import SharedState


_ASSETS = Path(__file__).with_name("rust")
_FILES = ("Cargo.toml", "Cargo.lock", "main.rs", "lib.rs", "runtime.rs", "session.rs")
_SERVER_FILES = ("server.toml", "server.lock", "server.rs", "storage.rs", "docs.html")
_WASM = "wasm32-unknown-unknown"
# The general emitter uses generated identifiers and quotes user names as strings.
_SIMPLE = set(
    """
    absolute add append_value at casefold contains divide drop_first exp first get
    sqrt sin cos floor log atan2 power without_key
    length logsumexp multiply put_value remove_value strip subtract take values
""".split()
)
_REDUCERS = {
    "count_by",
    "sum",
    "mean",
    "median",
    "latest_by",
    "sort_records",
    "count_equal",
    "max",
    "ranked_ballot_results",
}
_COMPARE = {
    "less_than": "is_lt",
    "greater_than": "is_gt",
    "at_most": "is_le",
    "at_least": "is_ge",
}
_EXPRESSIONS = (
    _SIMPLE
    | _COMPARE.keys()
    | set(
        """
    indexed_get ref record type reduce equals not_equals and or if not let fold iterate map_items
    filter_items sort_items map_sequence concat minimum seeded_integer seeded_order splitmix_integer splitmix_shuffle within_radius decimal_units
    round_ratio map_of neural_network
""".split()
    )
)
_SUPPORTED = ["language:machine@1"] + [
    f"{category}:{name}@1"
    for category, names in {
        "expression": _EXPRESSIONS,
        "reducer": _REDUCERS,
        "type": "any boolean integer number choice rank optional text sequence map record".split(),
        "effect": "set set_once put append assert reject".split(),
        "feature": ["fold.accumulator_type", "iterate.state_type"],
    }.items()
    for name in sorted(names)
]


def _quote(text: str) -> str:
    """Encode as a Rust string, including controls unsupported by JSON escapes."""
    return (
        '"'
        + "".join(
            (
                "\\" + ch
                if ch in '"\\'
                else ch if ch.isprintable() else f"\\u{{{ord(ch):x}}}"
            )
            for ch in text
        )
        + '"'
    )


def _literal(value):
    if isinstance(value, dict):
        pairs = ", ".join(f"({_quote(k)}, {_literal(v)})" for k, v in value.items())
        return f"object([{pairs}])"
    if isinstance(value, (list, tuple)):
        return "V::Array(vec![" + ", ".join(map(_literal, value)) + "])"
    if value is None:
        return "V::Null"
    if isinstance(value, str):
        return f"V::from({_quote(value)})"
    if isinstance(value, bool):
        return f"V::Bool({str(value).lower()})"
    if isinstance(value, int):
        if not -(2**63) <= value < 2**63:
            raise ValueError("Rust target requires signed 64-bit integers")
        return f"V::from({value}i64)"
    if isinstance(value, float):
        return f"V::from({value!r}f64)"
    raise ValueError(f"Unsupported literal: {value!r}")


def _constants(values):
    """Keep large immutable tables out of the optimizer's instruction stream."""
    literal = _literal(values)  # Also checks the integer range recursively.
    if len(literal) < 4096 or "$serde_json::private::Number" in literal:
        return literal
    data = json.dumps(
        values, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    return f'serde_json::from_str({_quote(data)}).expect("validated constants")'


def _static_schema(node):
    """Only literal types and machine constants survive across requests."""
    if isinstance(node, Expr):
        if node.op == "ref":
            return (
                node.kwargs["namespace"] == "constant" and "default" not in node.kwargs
            )
        return node.op == "type" and _static_schema(node.kwargs)
    if isinstance(node, dict):
        return all(map(_static_schema, node.values()))
    if isinstance(node, (list, tuple)):
        return all(map(_static_schema, node))
    return True


class _Emitter:
    """Emit one function per distinct expression."""

    def __init__(self):
        self.functions = {}

    def schema(self, node):
        value = self.value(node)
        if not _static_schema(node):
            return f"&{value}"
        return f"""{{
            static TYPES: Schema = Schema::new();
            c.schema(&TYPES, || Ok({value}))?
        }}"""

    def value(self, node):
        if not isinstance(node, (dict, list, tuple, Expr)):
            return _literal(node)
        body = self.expression(node)
        name = self.functions.setdefault(body, f"e{len(self.functions)}")
        return f"{name}(c)?"

    def expression(self, node):
        emit = self.value
        if isinstance(node, dict):
            pairs = ", ".join(f"({_quote(k)}, {emit(v)})" for k, v in node.items())
            return f"object([{pairs}])"
        if isinstance(node, (list, tuple)):
            return "V::Array(vec![" + ", ".join(map(emit, node)) + "])"
        op, args, kw = node.op, node.args, node.kwargs
        if op == "ref":
            return f'c.lookup({_quote(kw["namespace"])}, {_quote(kw["name"])}, &{emit(kw.get("default"))})?.clone()'
        if op == "indexed_get":
            source, key, default = args
            ns = source.kwargs["namespace"]
            name = source.kwargs["name"]
            return f"get(c.lookup({_quote(ns)}, {_quote(name)}, &V::Null)?, V::from(text(&{emit(key)})?), {emit(default)})?"
        if op == "get":
            source, key, default = args
            if (
                isinstance(source, Expr)
                and source.op == "ref"
                and "default" not in source.kwargs
            ):
                ref = source.kwargs
                container = (
                    f'c.checked_ref({_quote(ref["namespace"])}, {_quote(ref["name"])})?'
                )
            else:
                container = f"&{emit(source)}"
            return f"get({container}, {emit(key)}, {emit(default)})?"
        if op == "type":
            return f'object([("kind", {emit(args[0])}), ("options", {emit(kw)})])'
        if op == "record":
            return emit(kw)
        if op == "reduce":
            context = "c, " if args[0] in ("mean", "median") else ""
            return f"{args[0]}({context}{emit(args[1])}, {emit(kw)})?"
        if op == "neural_network":
            # The validated coefficients are static f64 slices. Only the feature
            # expressions cross the JSON value boundary on each prediction.
            layers = []
            for layer in kw["layers"]:
                weights = ",".join(
                    repr(float(w)) for row in layer["weights"] for w in row
                )
                bias = ",".join(repr(float(b)) for b in layer["bias"])
                activation = _quote(layer["activation"])
                layers.append(
                    f"DenseLayer {{ weights: &[{weights}], bias: &[{bias}], activation: {activation} }}"
                )
            features = ", ".join(map(emit, args))
            return f"neural_network(c, &[{features}], &[{', '.join(layers)}])?"
        if op == "let":
            return f"""{{
                let bound = {emit(args[0])};
                let c = &c.bind({_quote(kw["name"])}, &bound);
                {emit(kw["body"])}
            }}"""
        if op == "sort_items":
            reverse = "true" if kw.get("descending", False) else "false"
            return f"""sort_items(c, {emit(args[0])}, {reverse}, |item| {{
                let c = &c.bind({_quote(kw["item"])}, item);
                Ok({emit(kw["key"])})
            }})?"""
        if op in ("map_sequence", "filter_items", "map_items"):
            if op == "map_items":
                return f"""{{
                    let mut out = serde_json::Map::new();
                    for (key, item) in map(&{emit(args[0])})? {{
                        let key = V::from(key.as_str());
                        let c = &c.bind({_quote(kw["key"])}, &key).bind({_quote(kw["value"])}, item);
                        out.insert(text(&{emit(kw["key_expr"])})?.to_owned(), {emit(kw["value_expr"])});
                    }}
                    V::Object(out)
                }}"""
            action = (
                f'out.push({emit(kw["value_expr"])});'
                if op == "map_sequence"
                else f'if truth(&{emit(kw["predicate"])}) {{ out.push(item.clone()); }}'
            )
            return f"""{{
                let mut out = Vec::new();
                for item in array(&{emit(args[0])})? {{
                    let c = &c.bind({_quote(kw["item"])}, item);
                    {action}
                }}
                V::Array(out)
            }}"""
        if op in ("fold", "iterate"):
            invariant = kw.get("accumulator_type" if op == "fold" else "state_type")
            check = (
                f"validate(&acc, {self.schema(invariant)})?;"
                if invariant is not None
                else ""
            )
            if op == "fold":
                return f"""{{
                    let items = {emit(args[0])};
                    let mut acc = {emit(args[1])};
                    {check}
                    for item in array(&items)? {{
                        acc = {{
                            let c = &c.bind({_quote(kw["item"])}, item).bind({_quote(kw["accumulator"])}, &acc);
                            {emit(kw["body"])}
                        }};
                        {check}
                    }}
                    acc
                }}"""
            return f"""{{
                let limit = integer(&{emit(kw["max_steps"])})?;
                ensure((0..=100000).contains(&limit), "invalid iterate limit")?;
                let mut acc = {emit(args[0])};
                {check}
                for i in 0..=limit {{
                    acc = {{
                        let c = &c.bind({_quote(kw["state"])}, &acc);
                        if boolean(&{emit(kw["until"])})? {{ break; }}
                        ensure(i < limit, "iterate exhausted max_steps")?;
                        {emit(kw["step"])}
                    }};
                    {check}
                }}
                acc
            }}"""
        a = list(map(emit, args))
        if op == "if":
            return f"if truth(&{a[0]}) {{ {a[1]} }} else {{ {a[2]} }}"
        if op in ("and", "or"):
            join = "&&" if op == "and" else "||"
            return f"V::Bool(truth(&{a[0]}) {join} truth(&{a[1]}))"
        if op == "not":
            return f"V::Bool(!truth(&{a[0]}))"
        if op in ("equals", "not_equals"):
            invert = "!" if op == "not_equals" else ""
            return f"V::Bool({invert}equal(&{a[0]}, &{a[1]}))"
        if op in _COMPARE:
            return f"V::Bool(compare(&{a[0]}, &{a[1]})?.{_COMPARE[op]}())"
        if op in ("minimum", "concat", "map_of"):
            return f"{op}(vec![{', '.join(a)}])?"
        if op in (
            "seeded_order",
            "seeded_integer",
            "splitmix_integer",
            "splitmix_shuffle",
            "within_radius",
            "decimal_units",
            "round_ratio",
        ):
            a.append(emit(kw))
        elif op not in _SIMPLE:
            raise ValueError(f"Unsupported Rust operator {op!r}")
        return f"{op}({', '.join(a)})?"

    def effects(self, effects):
        lines = []
        for effect in effects:
            op, options = effect.op, effect.options
            target = _quote(effect.target)
            args = list(map(self.value, effect.args))
            if op in ("assert", "reject"):
                passed = f"boolean(&{args[0]})?" if op == "assert" else "false"
                action = f"""if !{passed} {{ return Ok(tx.rejected({_quote(options["code"])})); }}
                    tx.outcomes.push(json!({{"effect":"assert","status":"passed"}}));"""
            else:
                if op == "put":
                    args.append(str(bool(options.get("once"))).lower())
                action = f'tx.{op}({target}, {", ".join(args)})?;'
            if options.get("when") is not None:
                action = f"""if truth(&{self.value(options["when"])}) {{
                    {action}
                }} else {{ tx.outcome("{op}", {target}, "condition_false"); }}"""
            lines.append(action + "\nc.check(&tx.next)?;")
        return "\n".join(lines)

    def module(self, name, machine):
        emit = self.value
        init = "\n".join(
            f"let value = {{ let c = &c.with_state(&state); {emit(f.initial)} }}; state[{_quote(k)}] = value;"
            for k, f in machine.fields.items()
        )
        commands = []
        for key, cmd in machine.commands.items():
            guard = ""
            if cmd.require is not None:
                guard = f"if !truth(&{emit(cmd.require)}) {{ return Ok(tx.unmet()); }}"
            commands.append(
                f"""{_quote(key)} => {{
                {{ let c = &c.for_inputs(); fields(c.inputs, {self.schema(cmd.inputs)}, false)?; }}
                {guard}
                {self.effects(cmd.effects)}
            }}"""
            )
        body = f"""
        pub fn run(request: &V) -> R<V> {{
            static CONSTANTS: std::sync::LazyLock<V> =
                std::sync::LazyLock::new(|| {_constants(machine.constants)});
            let constants = &*CONSTANTS;
            let empty = json!({{}});
            let op = text(&request["op"])?;
            let mut state = empty.clone();
            let budget = Budget::default();
            budget.check(request)?;
            let c = &Context::new(constants, &empty, &empty, &empty, &budget);
            if op == "initial_state" {{
                {init}
                budget.check(&state)?;
                return Ok(state);
            }}
            let state = request.get("state").ok_or("missing state")?;
            map(state)?;
            let mut current = request.get("current").unwrap_or(&empty).clone();
            map(&current)?;
            let inputs = request.get("inputs").unwrap_or(&empty);
            let command = match op {{
                "render_view" => {{
                    current["closed"] = V::Bool(boolean(request.get("closed").unwrap_or(&V::Bool(false)))?);
                    let c = &Context::new(constants, state, &empty, &current, &budget);
                    return Ok({emit(machine.view)});
                }},
                "complete" => {{
                    let c = &c.with_state(state);
                    return Ok(V::Bool(truth(&{emit(machine.complete_when)})));
                }},
                "close_result" => {{ current = json!({{"closed":true}}); "$close" }},
                "execute" => text(&request["command"])?,
                _ => return Err("unknown operation".into()),
            }};
            let inputs = if op == "close_result" {{ &empty }} else {{ inputs }};
            let c = &Context::new(constants, state, inputs, &current, &budget);
            let mut tx = Transaction::new(state, command, inputs);
            if op == "close_result" {{
                {self.effects(machine.close_effects)}
            }} else {{
                match command {{
                    {"".join(commands)}
                    _ => return Err(format!("unknown command {{command}}")),
                }}
            }}
            let c = &c.with_state(&tx.next);
            fields(&tx.next, {self.schema({k: f.type for k, f in machine.fields.items()})}, false)?;
            Ok(tx.finish())
        }}"""
        functions = "\n".join(
            f"fn {fn}(c: &Context) -> R<V> {{ c.tick()?; let v = {code}; c.check(&v)?; Ok(v) }}"
            for code, fn in self.functions.items()
        )
        return f"mod {name} {{\nuse super::*;\n{functions}\n{body}\n}}"


def _stop_worker(process, owner):
    """Reap our own child, including when the compiler is garbage collected."""
    if os.getpid() != owner:
        return
    with process:
        try:
            process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()


class RustCompiler:
    """Generate a standalone Rust project and optionally build a native or Wasm runner.

    native_modules maps eligible machine names to their in-process Rust modules.
    All machines also support requests through the generated JSON dispatcher.
    """

    def __init__(self, definition: Machine | SharedState, *, target="rust"):
        if target != "rust":
            raise ValueError(
                "The supported source target is rust. Use build(target='wasm') for WebAssembly."
            )
        machines = (
            definition.machines
            if isinstance(definition, SharedState)
            else {definition.name: definition}
        )
        self.names = tuple(machines)
        # Freeze the HTTP contract alongside the generated code, even if the
        # author later edits the original machine's input maps.
        self._machines = deepcopy(machines)
        from .rust_native import specialize

        self.native_modules = {}
        modules, arms = [], []
        for i, (key, machine) in enumerate(machines.items()):
            machine.validate()
            machine.check_capabilities({"version": 1, "supported": _SUPPORTED})
            modules.append(_Emitter().module(f"machine_{i}", machine))
            module = "native" if len(machines) == 1 else f"native_{i}"
            typed = specialize(machine, module, f"machine_{i}")
            call = f"machine_{i}::run(request)"
            if typed is not None:
                self.native_modules[key] = module
                modules.append(typed)
                call = f"{module}::dispatch(request).map(Ok).unwrap_or_else(|| {call})"
            arms.append(f"{_quote(key)} => {call},")
        default = (
            _quote(self.names[0])
            if len(machines) == 1
            else 'return Err("missing machine".into())'
        )
        typed_states = ",".join(
            f"{_quote(key)} => {module}" for key, module in self.native_modules.items()
        )
        self._source = (
            "\n".join(modules)
            + f"""
stored_states!({typed_states});
fn machine_name(request: &V) -> R<&str> {{
    let machine = match request.get("machine") {{
        Some(v) => text(v)?,
        None => {default},
    }};
    match machine {{
        {" | ".join(map(_quote,self.names))} => Ok(machine),
        _ => Err(format!("unknown machine {{machine}}")),
    }}
}}
fn run_one(request: &V) -> R<V> {{
    match machine_name(request)? {{
        {" ".join(arms)}
        _ => unreachable!(),
    }}
}}
"""
        )
        self.binary = None
        self._temp = None
        self._lock = threading.RLock()
        self._worker = None
        self._cleanup = None
        self._owner = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        """Stop the native worker. The next request can reuse the built binary."""
        with self._lock:
            if self._cleanup is not None:
                self._cleanup()
                self._cleanup = None
                self._worker = None

    def source(self) -> str:
        """Machine-specific Rust source. The support functions live in runtime.rs."""
        return self._source

    def _server_spec(self):
        from .server_schema import openapi

        return json.dumps(openapi(self._machines), allow_nan=False).encode()

    def write(self, directory, *, server=False) -> Path:
        """Write a new Cargo project without overwriting existing files."""
        spec = self._server_spec() if server else None
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        if any(root.iterdir()):
            raise FileExistsError(f"Expected an empty output directory: {root}")
        src = root / "src"
        src.mkdir()
        for name in _FILES:
            shutil.copyfile(
                _ASSETS / name, (src if name.endswith(".rs") else root) / name
            )
        (src / "machines.rs").write_text(self.source(), encoding="utf-8")
        if server:
            with (root / "Cargo.toml").open("ab") as manifest:
                manifest.write(b"\n" + (_ASSETS / "server.toml").read_bytes())
            shutil.copyfile(_ASSETS / "server.lock", root / "Cargo.lock")
            shutil.copyfile(_ASSETS / "server.rs", src / "main.rs")
            for name in ("storage.rs", "docs.html"):
                shutil.copyfile(_ASSETS / name, src / name)
            (src / "openapi.json").write_bytes(spec)
        return root

    def _cache_path(self, target, cache_dir):
        from platformdirs import user_cache_path

        root = (
            Path(
                cache_dir
                or os.environ.get("EDSL_RUST_CACHE_DIR")
                or user_cache_path("edsl") / "rust"
            )
            .expanduser()
            .absolute()
        )
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = root.stat()
        if root.is_symlink() or (
            os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o022)
        ):
            raise PermissionError(f"Use a private Rust cache directory: {root}")

        # Cache only the final artifact. Key on the exact generated crate, host,
        # target and toolchain, including flags affecting code generation.
        rustc = os.environ.get("RUSTC", "rustc")
        version = subprocess.run([rustc, "-vV"], capture_output=True, text=True)
        if version.returncode:
            raise RuntimeError(f"Cannot identify rustc: {version.stderr.strip()}")
        flags = {
            key: value
            for key, value in os.environ.items()
            if key.startswith(("CARGO_PROFILE_RELEASE_", "CARGO_TARGET_"))
            or key
            in (
                "RUSTFLAGS",
                "CARGO_ENCODED_RUSTFLAGS",
                "CARGO_BUILD_TARGET",
                "CARGO_BUILD_RUSTFLAGS",
                "MACOSX_DEPLOYMENT_TARGET",
            )
        }
        key = hashlib.sha256(
            json.dumps(
                [target, platform.system(), platform.machine(), version.stdout, flags],
                sort_keys=True,
            ).encode()
        )
        for name in _FILES:
            key.update(hashlib.sha256((_ASSETS / name).read_bytes()).digest())
        if target == "server":
            for name in _SERVER_FILES:
                key.update(hashlib.sha256((_ASSETS / name).read_bytes()).digest())
            key.update(self._server_spec())
        key.update(self.source().encode())
        return root / (key.hexdigest() + (".wasm" if target == "wasm" else _EXE))

    def build(
        self, output=None, *, target="native", cache=True, cache_dir=None
    ) -> Path:
        """Build or reuse an artifact. Set cache=False to avoid persistent storage."""
        with self._lock:
            path = self._build(output, target, cache, cache_dir)
            if target == "native" and self.binary != path:
                self.close()
                self.binary = path
            return path

    def _build(self, output, target, cache, cache_dir):
        if target not in ("native", "wasm", "server"):
            raise ValueError("target must be native, wasm or server")
        path = Path(output).absolute() if output is not None else None
        if path is not None:
            if path.exists():
                raise FileExistsError(f"Output already exists: {path}")
            path.parent.mkdir(parents=True, exist_ok=True)
        if not shutil.which("cargo"):
            raise RuntimeError(
                "Cargo is required to build compiled machines. Install Rust or emit source."
            )
        if cache:
            from filelock import FileLock

            cached = self._cache_path(target, cache_dir)
            with FileLock(str(cached) + ".lock"):
                if cached.is_symlink():
                    raise PermissionError("Refusing a symlinked Rust cache entry")
                if not cached.is_file() or not cached.stat().st_size:
                    with tempfile.TemporaryDirectory(dir=cached.parent) as staging:
                        tmp = Path(staging) / "artifact"
                        self._cargo_build(tmp, target)
                        os.replace(tmp, cached)
                if path is None:
                    return cached
                self._copy_artifact(cached, path, target)
        else:
            if path is None:
                if self._temp is None:
                    self._temp = tempfile.TemporaryDirectory(prefix="edsl-machine-")
                path = Path(self._temp.name) / (
                    "machine.wasm" if target == "wasm" else target + _EXE
                )
            if not path.exists():
                self._cargo_build(path, target)
        return path

    def _cargo_build(self, path, target):
        with tempfile.TemporaryDirectory(prefix="edsl-build-") as tmp:
            root = self.write(tmp, server=target == "server")
            args = ["cargo", "build", "--locked", "--release", "--target-dir", "target"]
            if target == "wasm":
                args += ["--lib", "--target", _WASM]
                artifact = root / "target" / _WASM / "release" / "edsl_machine.wasm"
            else:
                args += [
                    "--bin",
                    "edsl-machine",
                    "--message-format=json-render-diagnostics",
                ]
            result = subprocess.run(args, cwd=root, capture_output=True, text=True)
            if result.returncode:
                raise RuntimeError(f"Cargo build failed: {result.stderr.strip()}")
            if target in ("native", "server"):
                # Cargo's configured build target can add a target-specific directory.
                executables = [
                    msg["executable"]
                    for msg in map(json.loads, result.stdout.splitlines())
                    if msg["reason"] == "compiler-artifact"
                    and msg["target"]["name"] == "edsl-machine"
                    and msg.get("executable")
                ]
                if len(executables) != 1:
                    raise RuntimeError(
                        "Expected one edsl-machine executable from Cargo"
                    )
                artifact = Path(executables[0])
            self._copy_artifact(artifact, path, target)

    @staticmethod
    def _copy_artifact(artifact, path, target):
        with artifact.open("rb") as src, path.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        if target != "wasm":
            path.chmod(artifact.stat().st_mode & 0o777)

    def _active(self, worker):
        return (
            self._owner == os.getpid()
            and worker is self._worker
            and worker is not None
            and worker.poll() is None
        )

    def _release_session(self, key, worker, owned):
        with self._lock:
            if self._active(worker):
                if owned:
                    self.close()
                else:
                    self.request("drop", session=key)

    def session(self, *, machine=None, state=None):
        """Start an independent simulation on the shared native worker."""
        from .session import RustSession

        return RustSession(self, machine, state)

    def execute_many(self, state, commands, *, machine=None, events=True):
        """Send a complete trace in a single request and return its final state."""
        from .session import BatchResult, _steps

        return BatchResult(
            **self.request(
                "execute_many",
                machine=machine,
                state=state,
                commands=list(_steps(commands)),
                events=events,
            )
        )

    def request(self, op, *, machine=None, **kwargs):
        """Exchange one JSON line with a lazily started native worker."""
        if machine is not None:
            kwargs["machine"] = machine
        line = json.dumps(dict(op=op, **kwargs), allow_nan=False) + "\n"
        # One request and its response must stay together across caller threads.
        with self._lock:
            if self.binary is None:
                self.build()
            if not self._active(self._worker):
                self.close()
                self._owner = os.getpid()
                self._worker = subprocess.Popen(
                    [self.binary],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    encoding="utf-8",
                )
                self._cleanup = weakref.finalize(
                    self, _stop_worker, self._worker, self._owner
                )
            worker = self._worker
            try:
                worker.stdin.write(line)
                worker.stdin.flush()
                response = worker.stdout.readline()
                if not response:
                    raise RuntimeError("Rust worker exited without a response")
                reply = json.loads(response)
            except BaseException:
                # An interrupted exchange can leave a stale response in the pipe.
                self.close()
                raise
        if reply["status"] != "ok":
            raise DSLValidationError(reply["error"])
        return reply["data"]

    def initial_state(self, *, machine=None):
        return self.request("initial_state", machine=machine)

    def execute(self, state, command, inputs, *, current=None, machine=None):
        return CommandResult(
            **self.request(
                "execute",
                state=state,
                command=command,
                inputs=inputs,
                current=current or {},
                machine=machine,
            )
        )

    def close_result(self, state, *, machine=None):
        return CommandResult(
            **self.request("close_result", state=state, machine=machine)
        )

    def complete(self, state, *, machine=None):
        return self.request("complete", state=state, machine=machine)

    def render_view(self, state, *, current=None, closed=False, machine=None):
        return self.request(
            "render_view",
            state=state,
            current=current or {},
            closed=closed,
            machine=machine,
        )


_EXE = ".exe" if os.name == "nt" else ""
