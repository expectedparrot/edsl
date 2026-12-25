"""Compare two-step demand estimation on the EDSL synthetic market panel.

Install pyblp==1.3.0 alongside EDSL and run python -m examples.pyblp_comparison.
Repeat the panel with distinct market IDs to measure scaling on the same design.
"""

import argparse
import json
import os
import platform
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
import pyblp
import scipy

from edsl.examples.shared_state.moment_estimation import demand_fit, market_data


def problem(records):
    ids = np.repeat(np.arange(len(records)), 2)
    z = np.repeat([r["z"] for r in records], 2)
    products = dict(
        market_ids=ids,
        clustering_ids=ids,
        prices=np.array([[r["price_a"], r["price_b"]] for r in records]).ravel(),
        shares=np.array([[r["a"], r["b"]] for r in records]).ravel(),
        quality=np.tile([1.0, 1.5], len(records)),
        demand_instruments=np.column_stack([z**k for k in range(4)]),
    )
    agents = dict(
        market_ids=ids,
        weights=np.full(len(ids), 0.5),
        nodes=np.tile([-1.0, 1.0], len(records))[:, None],
    )
    return pyblp.Problem(
        (pyblp.Formulation("0 + quality + prices"), pyblp.Formulation("0 + prices")),
        products,
        agent_data=agents,
        add_exogenous=False,
    )


def solve(p, *, hessian=False, concentrate=False):
    # PyBLP estimates a negative price coefficient. EDSL estimates its magnitude.
    # For concentration only, remove its bounds and solve it by IV at each sigma.
    return p.solve(
        sigma=[[0.22]],
        sigma_bounds=([[0.05]], [[0.65]]),
        beta=[1.0, np.nan if concentrate else -0.9],
        beta_bounds=(
            ([1.0, -np.inf], [1.0, np.inf])
            if concentrate
            else ([1.0, -1.6], [1.0, -0.8])
        ),
        method="2s",
        W=np.eye(4),
        W_type="clustered",
        se_type="clustered",
        iteration=pyblp.Iteration("squarem", {"atol": 1e-10}),
        optimization=pyblp.Optimization("l-bfgs-b", {"ftol": 0, "gtol": 1e-8}),
        check_optimality="both" if hessian else "gradient",
        error_behavior="raise",
    )


def diagnostics(name, result):
    if name == "edsl":
        r = result.rows
        if not r["converged"]:
            raise RuntimeError(r["status"])
        return dict(
            estimates=[r["estimates"][k] for k in ("alpha", "spread")],
            standard_errors=[r["standard_errors"][k] for k in ("alpha", "spread")],
            moments=[m["training"] for m in r["moments"]],
            model_evaluations=r["evaluations"],
            simulation_runs=r["trials"],
        )
    if not result.cumulative_converged:
        raise RuntimeError(f"{name} failed to converge")
    return dict(
        estimates=[float(-result.beta[1, 0]), float(result.sigma[0, 0])],
        standard_errors=[float(result.beta_se[1, 0]), float(result.sigma_se[0, 0])],
        moments=result.moments.ravel().tolist(),
        objective_evaluations=int(result.cumulative_objective_evaluations),
    )


def benchmark(records, repeats):
    start = perf_counter()
    c = demand_fit(records).compile()
    setup = perf_counter() - start
    if not c.is_typed:
        raise RuntimeError("Expected typed Rust")
    start = perf_counter()
    c.build(cache=False)
    build = perf_counter() - start
    start = perf_counter()
    p = problem(records)
    py_setup = perf_counter() - start
    runs = {
        "edsl": lambda: c.run(workers=1),
        "pyblp_joint": lambda: solve(p),
        "pyblp_joint_hessian": lambda: solve(p, hessian=True),
        "pyblp_concentrated": lambda: solve(p, concentrate=True),
    }
    checks = {}
    times = {name: [] for name in runs}
    first = {}
    for i in range(repeats + 1):
        names = list(runs)
        offset = i % len(names)
        for name in names[offset:] + names[:offset]:
            start = perf_counter()
            result = runs[name]()
            elapsed = perf_counter() - start
            d = diagnostics(name, result)
            if not i:
                checks[name] = d
                first[name] = elapsed
            else:
                times[name].append(elapsed)
            for key in ("estimates", "standard_errors", "moments"):
                np.testing.assert_allclose(
                    d[key], checks["edsl"][key], atol=1e-7, rtol=0
                )
            np.testing.assert_allclose(d["estimates"], [1.10, 0.38], atol=1e-7, rtol=0)
        print(
            len(records),
            i,
            "warmup" if not i else {k: round(v[-1], 4) for k, v in times.items()},
            flush=True,
        )
    seconds = {k: median(v) for k, v in times.items()}
    return dict(
        markets=len(records),
        edsl_setup=setup,
        edsl_build=build,
        pyblp_setup=py_setup,
        first_fit_seconds=first,
        diagnostics=checks,
        seconds=times,
        median_seconds=seconds,
        relative_to_edsl={k: v / seconds["edsl"] for k, v in seconds.items()},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--copies", type=int, default=1)
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    if min(args.repeats, args.copies) < 1:
        parser.error("copies and repeats must be positive")
    pyblp.options.verbose = False
    records = market_data() * args.copies
    result = benchmark(records, args.repeats)
    result["environment"] = dict(
        python=platform.python_version(),
        pyblp=pyblp.__version__,
        numpy=np.__version__,
        scipy=scipy.__version__,
        platform=platform.platform(),
        thread_limits={
            k: os.getenv(k)
            for k in (
                "OPENBLAS_NUM_THREADS",
                "MKL_NUM_THREADS",
                "OMP_NUM_THREADS",
                "VECLIB_MAXIMUM_THREADS",
            )
        },
    )
    root = Path("artifacts/equilibrium/estimation")
    root.mkdir(exist_ok=True, parents=True)
    (root / f"pyblp_{len(records)}.json").write_text(
        json.dumps(result, indent=2, allow_nan=False)
    )
    print(result["median_seconds"], flush=True)


if __name__ == "__main__":
    main()
