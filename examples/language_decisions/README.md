# Where does a language model help?

[Open the offline report](qwen/index.html) in a browser with the adjacent `data.js` file. [The Python plans](plans.py) define the actors, observations, decisions, rules and experimental grids. Each `Ask` passes only its declared scenario to an EDSL question. Rust resumes the simulation with the validated answer.

The saved runs use local Ollama `qwen3.5:9b-mlx` (local ID `203e30078279`) at temperature zero with reasoning effort set to `none`. They used the base model without LoRA. Each plan starts with an empty EDSL cache. Repeated prompts reuse answers. The six plans produced 274 logged decisions and 149 cache entries across 80 runs. The repeated cases are paired comparisons, not independent samples.

## Inspect and reproduce

From the repository root with EDSL installed, run the offline checks. This replays the saved decisions in Python, compares the current builders with the saved plans, independently checks scores and timing, and regenerates the report data. It makes no inference calls.

```sh
python examples/language_decisions/verify.py
```

To collect fresh results, install the Rust toolchain, start Ollama with the model available locally, and use a new directory for each mode. Supply `--ollama TAG` to try a different local model. The report and its interpretation are specific to the checked-in run.

```sh
python examples/language_decisions/run.py /tmp/edsl-direct --mode direct
python examples/language_decisions/run.py /tmp/edsl-forecast --mode forecast
python examples/language_decisions/run.py /tmp/edsl-language --mode language
```

Each directory contains a manifest and one plan and result file per experiment. Each result contains run summaries, round snapshots, events and the full decision log. The runner checks each Rust result against Python replay. For example, to inspect the model inputs and answers in the saved queue experiment, use

```python
from pathlib import Path
from edsl.sharedstate import SimulationResults

folder = Path("examples/language_decisions/qwen/language")
results = SimulationResults.from_json((folder / "dispatch.results.json").read_text())
for row in results.rows["decisions"][:12]:
    print(row["scenario"]["text"], row["answer"])
```

## What changes across runs?

| Mode | Plan | Model task | Runs |
| --- | --- | --- | ---: |
| direct | repair | Choose C or D after a surprise defection | 10 |
| forecast | repair | Predict reciprocal play or persistent defection | 10 |
| direct | inventory | Choose a batch each morning | 18 |
| forecast | inventory | Predict whether at least 12 customers will arrive | 18 |
| language | interpret | Interpret the crew update once, then use observed demand | 18 |
| language | dispatch | Route a passenger message to a department | 6 |

**Dispatch.** A single desk handles 12 hand-written requests in both orders with one, two or three minutes between arrivals. A correct route takes one minute and a transfer adds two. The comparison rule chooses billing if the lowercase text contains charge, bill, payment, fare, refund or receipt. Otherwise it chooses lost property. The labels are hand-assigned. Simulated time excludes model latency and cost. A stronger classifier or different tickets could change the result.

**Inventory.** All shops see the same four opening days. Six future paths cross with three updates. The matching update describes the intended demand regime, which can differ from the first day's realized demand. The opposite update describes the other regime. Unknown falls back to yesterday's demand. The forecast policy uses a simple threshold, without estimating probabilities. The interpretation policy changes both the question and how often the model acts. Its performance reflects the whole policy.

**Axelrod.** Starting from CCC against CCD, the first three rounds score 6 points for us and 11 for the opponent. Four pairs play ten more turns. The first two pairs mirror or forgive once. The other two use the model with options in both orders. After the fourth turn our player always copies the opponent. Each of five messages is paired with each hidden opponent. These messages carry no predictive information by construction. The experiment measures sensitivity to wording and option order.
