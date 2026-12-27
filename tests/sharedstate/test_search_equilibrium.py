"""Check the auction policy inside a compiled market on a known CDF."""

import json
import os
import subprocess

import pytest

from edsl.sharedstate import Simulation
from examples.job_search_equilibrium.plan import BINS, POINTS, STEP, integrals, plan


def test_integral_resets_at_job_boundaries():
    cdf = [i * STEP / 5 for i in range(POINTS)] * BINS
    areas = integrals(cdf)
    for i, area in enumerate(areas):
        assert area == pytest.approx(((i % POINTS) * STEP) ** 2 / 10)


@pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust")
def test_uniform_competitor_surplus_splits_match_surplus_evenly():
    design = Simulation.from_json(plan().to_json())
    compiled = design.compile(optimize=True)
    assert compiled.is_typed
    cdf = [i * STEP / 5 for i in range(POINTS)] * BINS
    # Avoid zero probability at zero surplus. The first knot changes the area
    # by at most STEP * 1e-9 / 2 for the bids checked below.
    cdf = [max(1e-9, p) for p in cdf]
    request = dict(seed=712, parameters=dict(cdf=cdf, areas=integrals(cdf)))
    output = subprocess.check_output(
        [compiled.build(), "--worker", "--require-typed"],
        input=(json.dumps(request) + "\n").encode(),
    )
    rows = json.loads(output)["runs"]
    assert len(rows) == design.run_count
    assert any(r["bids"] for r in rows)
    for row in rows:
        assert row["stop_reason"] == "until"
        hires = [i for i in row["hires"] if i >= 0]
        assert len(hires) == len(set(hires))
        for bid in row["bids"]:
            i = bid["worker"]
            surplus = bid["output"] - row["reserves"][i]
            assert bid["chance"] == pytest.approx(surplus / 5)
            assert bid["margin"] == pytest.approx(surplus / 2)
            assert bid["gain"] > 0
