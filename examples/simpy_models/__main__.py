"""Run equivalent event workloads with SimPy, EDSL and typed Rust."""

import argparse
import json
import statistics
import subprocess
from dataclasses import replace
from pathlib import Path
from time import perf_counter_ns

from edsl.sharedstate import Simulation

from . import (
    Job,
    bank_jobs,
    bank_renege,
    breakdowns,
    carwash,
    carwash_jobs,
    clocks,
    event_latency,
    fuel_requests,
    gas_station,
    machine_shop,
    message_times,
    movie_renege,
    parcel_line,
    process_communication,
    service_queue,
    ticket_requests,
)


def cases():
    from . import reference

    wash, bank, fuel = carwash_jobs(), bank_jobs(), fuel_requests()
    caps = [1, 2, 3, 4]
    yield "clocks", clocks(), lambda: [reference.clocks()]
    yield "carwash", carwash().grid(capacity=caps), lambda: [
        reference.service_queue(wash, capacity=n, until=20) for n in caps
    ]
    yield "bank", bank_renege().grid(capacity=caps), lambda: [
        reference.service_queue(bank, capacity=n) for n in caps
    ]
    yield "station", gas_station().grid(capacity=caps), lambda: [
        reference.gas_station(fuel, capacity=n) for n in caps
    ]

    delays = [0.0, 5.0, 10.0]
    yield "latency", event_latency().grid(latency=delays), lambda: [
        reference.message_pipe(range(5, 100, 5), latency=d) for d in delays
    ]
    times = message_times()
    yield "communication", process_communication(), lambda: [
        reference.message_pipe(times, service=(4, 9))
    ]
    repairs = [2.0, 4.0, 6.0]
    failures = breakdowns()
    yield "shop", machine_shop(failures).grid(repair=repairs), lambda: [
        reference.machine_shop(failures, repair=t) for t in repairs
    ]
    requests = ticket_requests()
    yield "cinema", movie_renege(requests), lambda: [reference.movie_renege(requests)]

    sizes = [1, 2]
    yield "parcels", parcel_line().grid(servers=sizes, slots=sizes), lambda: [
        reference.parcel_line(servers=n, slots=m) for n in sizes for m in sizes
    ]


def compare(name, plan, simulate, runs, root, *, check_python=True):
    path = root / name
    path.mkdir(exist_ok=True, parents=True)
    encoded = plan.to_json()
    (path / "plan.json").write_text(encoded)
    restored = Simulation.from_json(encoded)
    compiler = restored.compile(optimize=True)
    if not compiler.is_typed:
        raise ValueError(f"{name} failed to lower to typed Rust")
    binary = compiler.build()
    # The large case compares Rust directly to SimPy. Interpreting thousands
    # of full queue snapshots in Python would dominate the entire benchmark.
    baseline = (restored.run() if check_python else compiler.run(workers=1)).rows
    expected = simulate()
    for ref, row in zip(expected, baseline["runs"], strict=True):
        if row["stop_reason"] != "until" or row["rejections"]:
            raise ValueError(f"{name} did not finish cleanly")
        for k, value in ref.items():
            if row[k] != value:
                raise ValueError(f"{name}, run {row['run_id']}, {k} differs from SimPy")

    samples = [{} for _ in range(runs)]
    for sample in samples:
        start = perf_counter_ns()
        reference = simulate()
        sample["simpy_us"] = (perf_counter_ns() - start) / 1000
        if reference != expected:
            raise ValueError("Reference workload changed between runs")

    # Warm each native execution mode once. Report transport and process
    # startup separately so small event workloads are not misleading.
    with compiler.worker(workers=1) as worker:
        for sample in [{}, *samples]:
            start = perf_counter_ns()
            result = worker.run().rows
            sample["rust_worker_us"] = (perf_counter_ns() - start) / 1000
            if result != baseline:
                raise ValueError(f"{name} Rust worker differs from the baseline")

    for sample in [{}, *samples]:
        start = perf_counter_ns()
        native = subprocess.run(
            [binary, "--require-typed", "--workers", "1", "--timing"],
            capture_output=True,
            check=True,
        )
        result = json.loads(native.stdout)
        sample["rust_subprocess_us"] = (perf_counter_ns() - start) / 1000
        sample["rust_us"] = float(native.stderr) * 1e6
        if result != baseline:
            raise ValueError(f"{name} Rust output differs from the baseline")
    for key, data in (
        ("reference", expected),
        ("results", result),
        ("samples", samples),
    ):
        (path / (key + ".json")).write_text(json.dumps(data, indent=2) + "\n")
    return dict(
        model=name,
        configurations=len(expected),
        **{k: statistics.median(s[k] for s in samples) for k in samples[0]},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("artifacts/simpy_models"))
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument(
        "--scale",
        action="store_true",
        help="Also compare 100 trials of the clock model and a 1,000-customer queue with SimPy",
    )
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("Choose at least one measurement")
    try:
        import simpy
    except ImportError:
        parser.error(
            "Install SimPy for the reference run with uv run --with simpy==4.1.2"
        )
    summary = dict(simpy_version=simpy.__version__, runs=args.runs, medians=[])
    for case in cases():
        summary["medians"].append(compare(*case, args.runs, args.out))
    if args.scale:
        from . import reference

        summary["medians"].append(
            compare(
                "clocks_batch",
                replace(clocks(), repetitions=100),
                lambda: [reference.clocks() for _ in range(100)],
                args.runs,
                args.out,
            )
        )
        jobs = [Job(float(i // 3), 1.25, 2.5) for i in range(1000)]
        summary["medians"].append(
            compare(
                "large",
                service_queue(jobs, capacity=3),
                lambda: [reference.service_queue(jobs, capacity=3)],
                args.runs,
                args.out,
                check_python=False,
            )
        )
    text = json.dumps(summary, indent=2)
    (args.out / "summary.json").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
