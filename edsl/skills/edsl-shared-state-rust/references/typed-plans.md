# Check a typed simulation plan

Use a small trusted design with a Python reference. To create `queue.json`
from an installed package, follow the example from
`ep skills show edsl-simulations --reference references/discrete-events.md`.
The Rust build needs Cargo. SimPy is only needed for independent comparisons.

## Check both the executable and the worker

```python
import json
import subprocess
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from edsl.sharedstate import Simulation

plan = Simulation.from_json(Path("queue.json").read_text(encoding="utf-8"))
expected = plan.run().rows
compiled = plan.compile(optimize=True)
if not compiled.is_typed:
    raise RuntimeError("This plan uses the general scheduler")
binary = compiled.build()
run = subprocess.run(
    [binary, "--require-typed", "--workers", "1"],
    capture_output=True, check=True,
)
assert json.loads(run.stdout) == expected

samples = []
with compiled.worker(workers=1) as worker:
    assert worker.run().rows == expected
    for _ in range(100):
        start = perf_counter_ns()
        result = worker.run().rows
        samples.append((perf_counter_ns() - start) / 1000)
        assert result == expected
print(f"Median warm call including JSON transport: {median(samples):.1f} µs")
```

`is_typed` reports code generation. A failed runtime assumption can still
restart a run on the general scheduler. The executable's `--require-typed`
flag turns that fallback into an error for the tested inputs. Keep the
default general path for untrusted plans or interpreter work limits. Plans
with `Ask` need the Python host and cannot use this worker.

## Derived outcomes

Check typed execution after adding measurements. Use named record columns.
For example, the bundled opinions plan records a list of opinions, so you can
calculate its average at recording time without changing the schedule.

```bash
ep state plan --example opinions --measure average mean opinions -o opinions.measured.json
ep state run-plan opinions.measured.json --backend rust --optimize -o opinions.measured.runs.json
```

Use `opinions.measured.json` in place of `queue.json` in the executable check above.
The event calendar example uses automatic columns such as `server.waits`.
To measure those values in a plan, first give the view a name with
`record={"waits": View("server", "waits")}` on the original Simulation.
Include the other views you want to keep in that mapping.

The Rust compiler supports numeric sums, means and medians. For Boolean
indicators, use a sum for the count and a mean for the share. An empty mean
or median returns null. An empty collection at round zero can trigger runtime
fallback when history is enabled. Integer medians can return either an integer
or a float, so they use the general compiler. Compare original event IDs,
seed assignments, counts and stopping reasons exactly. For floating aggregates
allow a justified rounding tolerance and inspect larger differences.

## Event queues and timing

- Use a consistent record layout and value type across all events.
  The compiler can use a binary heap when the initial sequence is sorted
  and each write drops the head and stably sorts the tail plus optional
  individual additions by the same ascending keys. Equal keys retain
  insertion order. The serialized machine still uses ordinary expressions.
- Read the head and length in the dispatch loop. Exposing the entire
  queue as a recorded view requires a sorted snapshot. For long runs,
  choose the output fields explicitly and use `history=False` when only
  final rows are needed.
- Compare the same inputs, grid, worker count and output volume. Report
  build time and process startup separately. The executable's `--timing`
  writes seconds to stderr, excluding startup and JSON export. A warm
  worker includes communication and decoding. For tiny trials, group
  repetitions into one plan and label the batch size.
- From a source checkout, run
  `uv run --with simpy==4.1.2 python -m examples.simpy_models --runs 100 --scale`.
  Inspect `artifacts/simpy_models/summary.json` and each workload's
  `samples.json`. The large queue compares Rust directly with SimPy.
