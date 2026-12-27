"""Source tests need only Python. Set EDSL_TEST_RUST=1 to build and replay the corpus."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from importlib import import_module
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess

from click.testing import CliRunner
import pytest

from edsl import Model
from edsl.__main__ import app
from edsl.examples.shared_state.machine_primitives.__main__ import EXAMPLES
from edsl.examples.shared_state.survey_quota import build_survey
from edsl.sharedstate import (
    Command,
    Machine,
    Runtime,
    SharedState,
    StateType,
    UnsupportedCapabilityError,
    arg,
    assign,
    choose,
    constant,
    current_value,
    expr,
    field,
    filter_items,
    fold,
    local,
    map_sequence,
    reduce,
    reject,
    require,
    set_once,
    state_field,
    when,
)
from edsl.sharedstate.dsl_runtime import DSLValidationError


def atomic():
    return Machine(
        name="Atomic",
        constants={},
        fields={
            "n": state_field(StateType.integer(minimum=0), 0),
            "old": state_field(StateType.optional(StateType.integer()), None),
        },
        commands={
            "increment": Command(
                {"amount": StateType.integer()},
                (
                    assign("n", field("n") + arg("amount")),
                    set_once("old", field("n")),
                    when(arg("amount") == 0, reject("zero")),
                ),
            )
        },
        close_effects=(reject("still_open"),),
        view={"label": '💡"\\\n\t', "done": current_value("closed", False)},
    )


def lookup_table():
    return replace(
        atomic(),
        constants={"table": {str(i): f'row "{i}"' for i in range(500)}},
        view={
            "selected": constant("table").get(current_value("key", "9"), "absent"),
            "fallback": current_value("extra", {"x": 3}).get("x"),
        },
    )


def inventory():
    stock = field("stock")
    available = fold(
        constant("groups"),
        [],
        item="group",
        accumulator="menu",
        body=local("menu")
        + map_sequence(
            filter_items(
                constant("items").get(local("group")),
                item="row",
                predicate=stock.get(local("row").get("key")) > 0,
            ),
            item="entry",
            value_expr=local("entry").get("key"),
        ),
    )
    key = arg("key")
    return Machine(
        name="Inventory",
        constants={
            "groups": ["east", "west"],
            "items": {"east": [{"key": "a"}, {"key": "b"}], "west": [{"key": "c"}]},
        },
        fields={
            "stock": state_field(
                StateType.map(StateType.text(), StateType.integer(minimum=0)),
                {"a": 1, "b": 0, "c": 2},
            )
        },
        commands={
            "take": Command(
                {"key": StateType.text()},
                (
                    require(available.contains(key), code="unavailable"),
                    assign("stock", stock.with_item(key, stock.get(key) - 1)),
                ),
            ),
        },
        view={"available": available, "first": stock.values().at(0)},
        complete_when=available.length() == 0,
    )


def counter():
    return Machine(
        name="Counter",
        constants={"cap": 100, "steps": ["up", "down"]},
        fields={"n": state_field(StateType.integer(maximum=constant("cap")), 0)},
        commands={
            "step": Command(
                inputs={"way": StateType.choice(constant("steps"))},
                require=field("n") < constant("cap"),
                effects=(assign("n", field("n") + choose(arg("way") == "up", 1, -1)),),
            )
        },
        view={"n": field("n")},
        complete_when=field("n") == constant("cap"),
    )


def test_session_defaults_to_python_without_toolchain(monkeypatch):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(
        Machine, "compile", lambda *a, **kw: pytest.fail("compile called")
    )
    machine = atomic()
    commands = [("increment", {"amount": n}) for n in [1, 0, 2]]
    state = Runtime().initial_state(machine)
    batch = Runtime().execute_many(machine, state, commands)
    with machine.session(state=state) as session:
        assert session.execute_many(iter(commands)) == batch.events
        assert [e["status"] for e in batch.events] == ["applied", "rejected", "applied"]
        assert session.snapshot() == batch.state == {"old": 0, "n": 3}
        assert state["n"] == 0
        with pytest.raises(DSLValidationError, match="step 1"):
            session.execute_many([commands[0], ("increment", {})])
        assert session.snapshot() == batch.state
        assert session.finish()["reason_code"] == "still_open"
    with pytest.raises(RuntimeError, match="closed"):
        session.snapshot()


def test_native_layout_selection():
    compiler = inventory().compile()
    assert compiler.native_modules == {"Inventory": "native"}
    assert "pub mod native" in compiler.source()
    assert "Hits::default()" in compiler.source()
    restored = Machine.from_json(inventory().to_json()).compile()
    assert restored.native_modules == compiler.native_modules
    general = replace(inventory(), close_effects=(reject("open"),))
    assert not general.compile().native_modules


def test_large_lookup_compiles_to_borrowed_access():
    source = lookup_table().compile().source()
    assert 'c.checked_ref("constant", "table")' in source
    assert "serde_json::from_str" in source


def corpus():
    for name in EXAMPLES:
        mod = import_module(f"edsl.examples.shared_state.machine_primitives.{name}")
        yield name, Machine.from_json(mod.build_machine().to_json()), mod.DEMO


def test_generation_is_deterministic_and_standalone(tmp_path):
    definition = SharedState(**{n: m for n, m, _ in corpus()})
    compiler = definition.compile(target="rust")
    assert compiler.names == EXAMPLES
    assert (
        compiler.source()
        == SharedState.from_dict(definition.to_dict()).compile().source()
    )
    project = compiler.write(tmp_path / "project")
    assert (project / "src" / "machines.rs").read_text() == compiler.source()
    assert (project / "Cargo.lock").is_file()
    assert "tx.put(" in compiler.source()
    assert "fn seeded_order" in (project / "src" / "runtime.rs").read_text()
    with pytest.raises(FileExistsError):
        compiler.write(project)


def test_refuses_unsupported_dead_code_and_out_of_range_literals():
    m = replace(
        atomic(), view={"v": choose(False, reduce("tail", [1, 2, 3], count=2), 0)}
    )
    with pytest.raises(UnsupportedCapabilityError, match="reducer:tail@1"):
        m.compile()
    with pytest.raises(ValueError, match="64-bit"):
        replace(atomic(), view={"v": 2**63}).compile()


@pytest.mark.parametrize(
    "source", ["example", "machine", "shared_state", "map", "survey", "jobs"]
)
def test_cli_source(tmp_path, source):
    survey, states = build_survey()
    path = tmp_path / "input.json"
    args = [str(path)]
    if source == "example":
        args = ["--example", "survey_quota"]
    elif source in ("survey", "jobs"):
        obj = survey if source == "survey" else survey.by(Model("test"))
        path = tmp_path / "input.ep"
        obj.git.save(str(path), sync_coop=False)
        args = [str(path)]
    else:
        obj = {"machine": atomic(), "shared_state": states.definition, "map": states}[
            source
        ]
        path.write_text(json.dumps(obj.to_dict()))
    output = tmp_path / "project"
    result = CliRunner().invoke(
        app, ["state", "compile", *args, "--output", str(output)]
    )
    assert result.exit_code == 0, result.output
    reply = json.loads(result.output)
    assert reply["status"] == "ok" and not reply["warnings"]
    assert reply["data"]["machines"] == [
        {"example": "SurveyQuota", "machine": "Atomic"}.get(source, "quota")
    ]
    assert (output / "src" / "machines.rs").is_file()


def test_cli_reports_missing_cargo(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    result = CliRunner().invoke(
        app,
        [
            "state",
            "compile",
            "--example",
            "survey_quota",
            "--target",
            "native",
            "-o",
            str(tmp_path / "bin"),
        ],
    )
    assert result.exit_code == 1
    assert json.loads(result.output)["error"]["code"] == "BUILD_ERROR"


build_test = pytest.mark.skipif(
    os.environ.get("EDSL_TEST_RUST") != "1",
    reason="optional Cargo build and dependency download",
)


def list_ordering():
    rows = [
        {"key": [1, 2]},
        {"key": []},
        {"key": [1], "id": "first"},
        {"key": [1, 0]},
        {"key": [1], "id": "second"},
    ]
    return replace(
        atomic(),
        view={
            "empty_mean": reduce("mean", []),
            "empty_median": reduce("median", []),
            "even_median": reduce("median", [6, 1.0, 3, 2]),
            "odd_median": reduce("median", [4, -2.0, 3]),
            "mixed_mean": reduce("mean", [-1, 5, 1.25]),
            "share": reduce("mean", [True, False, False, True]),
            "middle_bool": reduce("median", [True, False]),
            "less": expr("less_than", [1], [2]),
            "prefix": expr("greater_than", [1, 0], [1]),
            "equal": expr("at_most", [None, {"x": True}], [None, {"x": 1}]),
            "nested": expr("at_least", [[1, "b"]], [[1.0, "a"], 2]),
            "minimum": expr("minimum", [1, 2], [1], [2]),
            "maximum": reduce("max", [[], [1, 2], [1, 3]]),
            "sorted": reduce(
                "sort_records", current_value("rows", rows), fields=["key"]
            ),
            "descending": reduce(
                "sort_records", rows, fields=["key"], descending=[True]
            ),
        },
    )


def comparison_cases():
    runtime = Runtime()
    ordering = list_ordering()
    state = runtime.initial_state(ordering)
    yield dict(op="render_view", machine="ordering", state=state), runtime.render_view(
        ordering, state
    )
    for name, machine, demo in corpus():
        state = runtime.initial_state(machine)
        yield dict(op="initial_state", machine=name), state
        for cmd, inputs in demo:
            current = {"respondent_id": inputs.get("respondent_id", "A0")}
            request = dict(machine=name, state=state)
            if cmd == "$close":
                result = runtime.close_result(machine, state)
                request.update(op="close_result")
            else:
                result = runtime.execute(machine, state, cmd, inputs, current=current)
                request.update(
                    op="execute", command=cmd, inputs=inputs, current=current
                )
            yield request, vars(result)
            state = result.state
            view = dict(current=current, closed=cmd == "$close")
            yield dict(
                op="render_view", machine=name, state=state, **view
            ), runtime.render_view(machine, state, **view)
            yield dict(op="complete", machine=name, state=state), runtime.complete(
                machine, state
            )


def equivalent(actual, expected):
    if isinstance(expected, float):
        assert isinstance(actual, (int, float)) and not isinstance(actual, bool)
        assert actual == pytest.approx(expected, abs=1e-14, rel=1e-14)
    elif isinstance(expected, dict):
        assert actual.keys() == expected.keys()
        for k, v in expected.items():
            equivalent(actual[k], v)
    elif isinstance(expected, list):
        assert len(actual) == len(expected)
        for a, b in zip(actual, expected):
            equivalent(a, b)
    else:
        assert type(actual) is type(expected) and actual == expected


def vectors():
    directory = (
        Path(__file__).resolve().parents[2] / "docs/shared_state_semantics/test-vectors"
    )
    for path in sorted(directory.glob("*.json")):
        yield path.stem.replace("-", "_"), json.loads(path.read_text())


@pytest.fixture(scope="module")
def compiled():
    fixtures = Path(__file__).resolve().parents[1] / "fixtures/shared_state/dsl"
    games = {
        path.stem: runpy.run_path(str(path))["SPEC"]
        for path in fixtures.glob("shared_*_game.py")
    }
    bundle = SharedState(
        atomic=atomic(),
        ordering=list_ordering(),
        counter=counter(),
        lookup=lookup_table(),
        inventory=inventory(),
        limited=replace(
            atomic(),
            fields={
                **atomic().fields,
                "limit": state_field(StateType.integer(), 10),
                "n": state_field(StateType.integer(maximum=field("limit")), 0),
            },
        ),
        **games,
        **{n: m for n, m, _ in corpus()},
        **{n: Machine.from_dict(v["envelope"]["machine"]) for n, v in vectors()},
    ).compile()
    with bundle:
        yield bundle


@build_test
def test_compiled_session_parity_and_rollback(compiled):
    assert "counter" in compiled.native_modules
    for name, spec, commands in [
        ("counter", counter(), [("step", {"way": "up"})] * 101),
        (
            "atomic",
            atomic(),
            [("increment", {"amount": n}, {"name": "A"}) for n in (1, 0, 2)],
        ),
        (
            "inventory",
            inventory(),
            [("take", {"key": k}) for k in ("a", "a", "c", "c")],
        ),
    ]:
        rt = Runtime()
        initial = rt.initial_state(spec)
        expected = rt.execute_many(spec, initial, commands)
        assert compiled.execute_many(initial, commands, machine=name) == expected
        with compiled.session(machine=name) as first, compiled.session(
            machine=name
        ) as second:
            with pytest.raises(DSLValidationError, match="step 1"):
                first.execute_many([commands[0], ("missing", {})])
            assert first.snapshot() == initial
            assert first.execute_many(commands) == expected.events
            assert first.snapshot() == expected.state
            assert first.complete() == rt.complete(spec, expected.state)
            assert first.render_view() == rt.render_view(spec, expected.state)
            assert second.snapshot() == initial
            assert second.execute_many(commands, events=False) == []
            assert second.snapshot() == expected.state
            assert first.finish() == rt.close_result(spec, expected.state).event
        with pytest.raises(RuntimeError, match="closed"):
            first.complete()


@build_test
def test_compiled_session_restarts_and_layout_fallback(compiled):
    state = {"stock": {"extra": 1, "a": 1, "b": 0, "c": 2}}
    with compiled.session(machine="inventory", state=state) as session:
        assert session.execute("take", {"key": "a"})["changed"]
        saved = session.snapshot()
        assert saved["stock"]["extra"] == 1 and saved["stock"]["a"] == 0
        compiled.close()
        with pytest.raises(RuntimeError, match="lost"):
            session.snapshot()
    with compiled.session(machine="inventory", state=saved) as restored:
        assert restored.snapshot() == saved


@build_test
def test_cache_reuse_and_invalidation_with_configured_target(tmp_path, monkeypatch):
    root = tmp_path / "builds"
    monkeypatch.setenv("EDSL_RUST_CACHE_DIR", str(root))
    rustc = os.environ.get("RUSTC", "rustc")
    version = subprocess.check_output([rustc, "-vV"], text=True)
    host = next(
        line.split()[1] for line in version.splitlines() if line.startswith("host:")
    )
    monkeypatch.setenv("CARGO_BUILD_TARGET", host)
    first = counter().compile()
    binary = first.build()
    assert binary.parent == root
    second = counter().compile()
    monkeypatch.setattr(
        type(first), "_cargo_build", lambda *a: pytest.fail("unexpected rebuild")
    )
    assert second.build() == binary
    assert second.build(tmp_path / "export").read_bytes() == binary.read_bytes()
    with pytest.raises(FileExistsError):
        second.build(tmp_path / "export")
    assert second._cache_path("wasm", root) != binary
    assert inventory().compile()._cache_path("native", root) != binary
    with counter().session(backend="rust") as session:
        assert session.execute("step", {"way": "up"})["changed"]
        assert session.snapshot() == {"n": 1}
    monkeypatch.setenv("RUSTFLAGS", "-C opt-level=2")
    assert second._cache_path("native", root) != binary


@build_test
def test_sort_rejects_incomparable_list_elements(compiled):
    # Both nonempty keys compare successfully with the empty first key.
    state = compiled.initial_state(machine="ordering")
    for keys in ([[], [1], ["a"]], [[0], ["a"], [2], [1]] * 10):
        with pytest.raises(DSLValidationError):
            compiled.render_view(
                state, machine="ordering", current={"rows": [{"key": k} for k in keys]}
            )
    assert compiled.initial_state(machine="ordering") == state


@build_test
def test_dynamic_validation_is_not_cached(compiled):
    state = compiled.initial_state(machine="limited")
    compiled.execute(state, "increment", {"amount": 5}, machine="limited")
    with pytest.raises(DSLValidationError, match="above maximum"):
        compiled.execute(
            dict(state, limit=2), "increment", {"amount": 5}, machine="limited"
        )


@build_test
@pytest.mark.parametrize("ballots", [[], ["BAC", "BCA", "ACB"], ["ABC", "BCA", "CAB"]])
def test_ranked_ballot_results(compiled, ballots):
    name = "shared_voting_game"
    path = (
        Path(__file__).resolve().parents[1]
        / "fixtures/shared_state/dsl"
        / (name + ".py")
    )
    spec = runpy.run_path(str(path))["SPEC"]
    state = compiled.initial_state(machine=name)
    for voter, ranking in enumerate(ballots):
        state = compiled.execute(
            state, "vote", {"voter": str(voter), "ranking": list(ranking)}, machine=name
        ).state
    expected = Runtime().close_result(spec, state)
    assert vars(compiled.close_result(state, machine=name)) == vars(expected)


@build_test
def test_maximum_payoff(compiled):
    name = "shared_money_request_game"
    state = compiled.initial_state(machine=name)
    for player, request in [("A", 18), ("B", 19)]:
        state = compiled.execute(
            state, "submit", {"player": player, "request": request}, machine=name
        ).state
    assert compiled.close_result(state, machine=name).state["payoffs"] == {
        "A": 38,
        "B": 19,
    }


@build_test
def test_in_process_native_api(tmp_path):
    project = inventory().compile().write(tmp_path)
    (project / "tests").mkdir()
    (project / "tests" / "native.rs").write_text(
        """
        use edsl_machine::native::State;
        use serde_json::json;

        #[test]
        fn inventory() {
            let state = State::initial().unwrap();
            assert_eq!(state.read_stock().entries().collect::<Vec<_>>(),
                       [("a", 1), ("b", 0), ("c", 2)]);
            assert_eq!(state.render_view().unwrap().available, ["a", "c"]);
            let input = json!({"key":"a"});
            let first = state.execute("take", &input).unwrap();
            assert_eq!(first.status(), "applied");
            let next = first.state;
            assert_eq!(next.render_view().unwrap().available, ["c"]);
            assert_eq!(State::from_json(&next.to_json()), Some(next));
            let duplicate = next.execute("take", &input).unwrap();
            assert_eq!(duplicate.reason_code, Some("unavailable"));
            assert_eq!(duplicate.state, next);
            assert!(state.execute("take", &json!({"key":42})).is_none());
            assert!(State::from_json(&json!({"stock":{"b":0,"a":1,"c":2}})).is_none());
        }
        """
    )
    subprocess.run(
        ["cargo", "test", "--locked", "--test", "native"], cwd=project, check=True
    )


@build_test
def test_native_inventory_and_layout_fallback(compiled):
    spec, runtime = inventory(), Runtime()
    assert "inventory" in compiled.native_modules
    state = compiled.initial_state(machine="inventory")
    for key in ("a", "a", "unknown", "c", "c"):
        inputs = {"key": key}
        assert compiled.render_view(state, machine="inventory") == runtime.render_view(
            spec, state
        )
        result = compiled.execute(state, "take", inputs, machine="inventory")
        assert vars(result) == vars(runtime.execute(spec, state, "take", inputs))
        state = result.state
    assert compiled.complete(state, machine="inventory")
    for stock in ({"c": 2, "a": 1, "b": 0}, {"d": 5, "a": 1, "b": 0, "c": 2}):
        state = {"stock": stock}
        assert compiled.render_view(state, machine="inventory") == runtime.render_view(
            spec, state
        )
        inputs = {"key": "a"}
        result = compiled.execute(state, "take", inputs, machine="inventory")
        assert vars(result) == vars(runtime.execute(spec, state, "take", inputs))


@build_test
def test_compiled_lookup_defaults(compiled):
    state = compiled.initial_state(machine="lookup")
    assert compiled.render_view(state, machine="lookup") == {
        "selected": 'row "9"',
        "fallback": 3,
    }
    current = {"key": "missing", "extra": {"x": 42}}
    assert compiled.render_view(state, machine="lookup", current=current) == {
        "selected": "absent",
        "fallback": 42,
    }


@build_test
def test_persistent_worker_lifecycle(compiled):
    with compiled:
        state = compiled.initial_state(machine="atomic")
        worker = compiled._worker
        with pytest.raises(DSLValidationError):
            compiled.execute(state, "increment", {}, machine="atomic")

        def increment(amount):
            return compiled.execute(
                state, "increment", {"amount": amount}, machine="atomic"
            ).state["n"]

        with ThreadPoolExecutor(max_workers=6) as pool:
            assert list(pool.map(increment, range(1, 101))) == list(range(1, 101))
        assert compiled._worker is worker
        worker.kill()
        worker.wait(timeout=5)
        assert increment(11) == 11
        restarted = compiled._worker
        assert restarted is not worker
    assert restarted.poll() is not None
    compiled.close()
    assert compiled.initial_state(machine="atomic") == state
    assert compiled._worker is not restarted


@build_test
def test_native_semantics_vectors(compiled):
    for name, vector in vectors():
        state = compiled.initial_state(machine=name)
        for step in vector["steps"]:
            result = compiled.execute(
                state,
                step["command"],
                step["inputs"],
                machine=name,
                current=step.get("current"),
            )
            if "expect_changed" in step:
                assert result.event["changed"] is step["expect_changed"]
            state = result.state
        if vector.get("close"):
            state = compiled.close_result(state, machine=name).state
        assert state == vector["expected_state"]
        assert (
            compiled.render_view(
                state,
                machine=name,
                current=vector.get("view_current"),
                closed=bool(vector.get("close")),
            )
            == vector["expected_view"]
        )


@build_test
@pytest.mark.parametrize("target", ["native", "wasm"])
def test_compiled_corpus(compiled, target):
    if target == "wasm" and not shutil.which("node"):
        pytest.skip("Node required for browser-compatible Wasm test")
    binary = compiled.build(target=target)
    args = [binary]
    if target == "wasm":
        args = [
            "node",
            "-e",
            """
            const fs = require('node:fs');
            const moduleBytes = fs.readFileSync(process.argv[1]);
            const wasm = new WebAssembly.Instance(new WebAssembly.Module(moduleBytes)).exports;
            for (const line of fs.readFileSync(0, 'utf8').trim().split('\\n')) {
                const bytes = new TextEncoder().encode(line);
                const ptr = wasm.prepare(bytes.length);
                new Uint8Array(wasm.memory.buffer, ptr, bytes.length).set(bytes);
                const out = wasm.execute();
                console.log(new TextDecoder().decode(new Uint8Array(wasm.memory.buffer, out, wasm.result_len())));
            }
        """,
            binary,
        ]
    cases = list(comparison_cases())
    commands = [("step", {"way": "up"})] * 101
    initial = {"n": 0}
    cases.append(
        (
            dict(
                op="execute_many",
                machine="counter",
                state=initial,
                commands=[dict(command=c, inputs=i) for c, i in commands],
            ),
            vars(Runtime().execute_many(counter(), initial, commands)),
        )
    )
    lines = "".join(json.dumps(req) + "\n" for req, _ in cases)
    result = subprocess.run(
        args, input=lines, text=True, capture_output=True, check=True
    )
    replies = result.stdout.splitlines()
    assert len(replies) == len(cases)
    for line, (request, expected) in zip(replies, cases):
        reply = json.loads(line)
        assert reply["status"] == "ok", (request, reply)
        equivalent(reply["data"], expected)


@build_test
def test_atomicity_invalid_inputs_and_escaping(compiled):
    state = compiled.initial_state(machine="atomic")
    assert compiled.render_view(state, machine="atomic", closed=True) == {
        "label": atomic().view["label"],
        "done": True,
    }
    applied = compiled.execute(state, "increment", {"amount": 3}, machine="atomic")
    assert applied.state == {"n": 3, "old": 0}
    rejected = compiled.execute(state, "increment", {"amount": 0}, machine="atomic")
    assert rejected.state == state and rejected.event["reason_code"] == "zero"
    assert (
        compiled.close_result(state, machine="atomic").event["reason_code"]
        == "still_open"
    )
    for inputs in (
        {"amount": True},
        {"amount": -1},
        {"amount": 2**100},
        {},
        {"amount": 1, "extra": 0},
    ):
        with pytest.raises(DSLValidationError):
            compiled.execute(state, "increment", inputs, machine="atomic")
    with pytest.raises(DSLValidationError, match="overflow"):
        compiled.execute(
            applied.state, "increment", {"amount": 2**63 - 1}, machine="atomic"
        )
