"""Compare generated in-process Rust across EDSL game fixtures.

Run from the checkout with PYTHONPATH=. python scripts/benchmark_shared_state_rust.py.
Add --compare-python to include Runtime.execute and the persistent Rust worker.
Requires Cargo. Only warmed, validated commands are timed.
"""

import argparse
import csv
import json
from pathlib import Path
import runpy
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter_ns

from edsl.sharedstate import Machine, Runtime, SharedState

FIXTURES = Path(__file__).resolve().parents[1] / "tests/fixtures/shared_state/dsl"
PLAYERS = ("A", "B")
TRACES = {
    "centipede": [
        ("move", dict(player=p, node=i, action="pass" if i < 3 else "take"))
        for i, p in enumerate("ABA", 1)
    ],
    "cheap_talk": [
        ("message", dict(sender="A", state="L", preference="aligned", message="L")),
        ("act", dict(receiver="B", action="L")),
    ],
    "common_pool": [("extract", dict(player=p, amount=10)) for p in "ABC"],
    "dictator": [("allocate", dict(dictator="A", recipient="B", transfer=30))],
    "market_entry": [("submit", dict(player=p, action="enter")) for p in "ABC"],
    "money_request": [
        ("submit", dict(player=p, request=18 + i)) for i, p in enumerate(PLAYERS)
    ],
    "voting": [
        ("vote", dict(voter=p, ranking=list(order)))
        for p, order in zip("ABC", ("ABC", "BCA", "CAB"))
    ],
    "matrix": [
        ("submit", dict(player=p, seat=str(i), action="cooperate"))
        for i, p in enumerate(PLAYERS)
    ],
    "nash_demand": [
        ("demand", dict(player=p, seat=str(i), amount=40))
        for i, p in enumerate(PLAYERS)
    ],
    "principal_agent": [
        ("contract", dict(principal="A", bonus=50)),
        ("effort", dict(worker="B", effort="high")),
    ],
    "repeated_matrix": [
        ("submit", dict(player=p, seat=str(i), round=r, action="defect"))
        for r in range(1, 4)
        for i, p in enumerate(PLAYERS)
    ],
    "signaling": [
        ("signal", dict(worker="A", productivity=80, signal_cost=10, education=2)),
        ("decide", dict(employer="B", decision="hire")),
    ],
    "trust": [
        ("send", dict(player="A", amount=20)),
        ("return_funds", dict(player="B", amount=25)),
    ],
    "ultimatum": [
        ("offer", dict(player="A", amount=30)),
        ("respond", dict(player="B", decision="accept")),
    ],
}


def cases(name, machine):
    runtime = Runtime()
    state = runtime.initial_state(machine)
    yield dict(op="initial_state", machine=name), state
    for command, inputs in TRACES[name]:
        request = dict(
            op="execute", machine=name, command=command, state=state, inputs=inputs
        )
        result = runtime.execute(machine, state, command, inputs)
        assert result.event["status"] == "applied", (name, result)
        yield request, vars(result)
        state = result.state
        yield dict(op="render_view", machine=name, state=state), runtime.render_view(
            machine, state
        )
        yield dict(op="complete", machine=name, state=state), runtime.complete(
            machine, state
        )
    assert runtime.complete(machine, state)
    if machine.close_effects:
        result = runtime.close_result(machine, state)
        yield dict(op="close_result", machine=name, state=state), vars(result)
        yield dict(
            op="render_view", machine=name, state=result.state, closed=True
        ), runtime.render_view(machine, result.state, closed=True)


BENCH = """
use edsl_machine::run;
use serde_json::Value;
use std::{fs, hint::black_box, time::Instant};
fn main() {
    let traces: Value = serde_json::from_slice(&fs::read("cases.json").unwrap()).unwrap();
    println!("game,commands,median_us");
    for (name, trace) in traces.as_object().unwrap() {
        let mut commands = vec![];
        for pair in trace.as_array().unwrap() {
            let q = &pair[0];
            assert_eq!(run(q).unwrap(), pair[1], "{name}: {q}");
            if q["op"]=="execute" {commands.push(q);}
        }
        let batch = || {
            for q in &commands {black_box(run(black_box(q)).unwrap());}
        };
        for _ in 0..100 {batch();}
        let mut samples = [0f64; 9];
        for us in &mut samples {
            let start=Instant::now();
            let mut n=0;
            while start.elapsed().as_millis()<30 {
                for _ in 0..50 {batch();}
                n+=50;
            }
            *us=start.elapsed().as_secs_f64()*1e6/(n*commands.len()) as f64;
        }
        samples.sort_by(f64::total_cmp);
        println!("{name},{},{:.4}",commands.len(),samples[4]);
    }
}
"""


def median_us(fn, commands):
    """Measure batches of complete traces, excluding setup and parity checks."""
    for request, expected in commands:
        # A sequence in a machine constant can be a Python tuple. Both that
        # tuple and the worker's list represent the same JSON array.
        actual = json.dumps(vars(fn(request)), sort_keys=True, allow_nan=False)
        if actual != json.dumps(expected, sort_keys=True, allow_nan=False):
            raise ValueError(f"Unexpected transition for {request}")
    return time_requests(fn, [q for q, _ in commands])


def time_requests(fn, requests, commands_per_request=1):
    samples = []
    for _ in range(9):
        start = perf_counter_ns()
        count = 0
        while perf_counter_ns() - start < 30_000_000:
            for request in requests:
                fn(request)
            count += len(requests) * commands_per_request
        samples.append((perf_counter_ns() - start) / count / 1000)
    return median(samples)


def compare_python(games, traces, compiler, native_csv):
    runtime = Runtime()
    output = csv.writer(sys.stdout, lineterminator="\n")
    output.writerow(
        [
            "game",
            "commands",
            "median_us",
            "python_us",
            "worker_us",
            "native_speedup_vs_python",
            "worker_speedup_vs_python",
            "batch_us",
            "final_state_only_us",
        ]
    )
    for row in csv.DictReader(native_csv.splitlines()):
        name = row["game"]
        commands = [(q, v) for q, v in traces[name] if q["op"] == "execute"]
        python = median_us(
            lambda q: runtime.execute(
                games[name], q["state"], q["command"], q["inputs"]
            ),
            commands,
        )
        worker = median_us(
            lambda q: compiler.execute(
                q["state"], q["command"], q["inputs"], machine=name
            ),
            commands,
        )
        native = float(row["median_us"])
        initial = commands[0][0]["state"]
        steps = [(q["command"], q["inputs"]) for q, _ in commands]
        batch_times = []
        for events in (True, False):

            def replay(trace):
                return compiler.execute_many(
                    initial, trace, machine=name, events=events
                )

            expected = {
                "state": commands[-1][1]["state"],
                "events": [v["event"] for _, v in commands] if events else [],
            }
            if json.dumps(vars(replay(steps)), sort_keys=True) != json.dumps(
                expected, sort_keys=True
            ):
                raise ValueError(f"Unexpected batch result for {name}")
            batch_times.append(round(time_requests(replay, [steps], len(steps)), 4))
        output.writerow(
            [
                name,
                len(commands),
                native,
                round(python, 4),
                round(worker, 4),
                round(python / native, 3),
                round(python / worker, 3),
                *batch_times,
            ]
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--compare-python",
        action="store_true",
        help="Time Python and Python calling compiled Rust on the same inputs.",
    )
    args = parser.parse_args()
    games = {}
    for name in TRACES:
        spec = runpy.run_path(str(FIXTURES / f"shared_{name}_game.py"))["SPEC"]
        games[name] = Machine.from_json(spec.to_json())
    traces = {k: list(cases(k, m)) for k, m in games.items()}
    with tempfile.TemporaryDirectory() as tmp, SharedState(
        **games
    ).compile() as compiler:
        project = compiler.write(tmp)
        (project / "cases.json").write_text(json.dumps(traces))
        (project / "examples").mkdir()
        (project / "examples/bench.rs").write_text(BENCH)
        result = subprocess.run(
            ["cargo", "run", "--release", "--locked", "--example", "bench"],
            cwd=project,
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        )
        if args.compare_python:
            compare_python(games, traces, compiler, result.stdout)
        else:
            sys.stdout.write(result.stdout)


if __name__ == "__main__":
    main()
