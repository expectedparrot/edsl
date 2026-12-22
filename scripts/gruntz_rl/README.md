# Gruntz self-play with compiled EDSL

This experiment learns a 27-weight position evaluator from scratch. Rust calls the generated EDSL `State::render_view` and `State::execute` for every order, including simulated candidates. The evaluator reads the board through typed accessors. Python is used for project generation only. The existing JavaScript game supplies a feature specification, independent checks and tournament opponents.

## Build and train

Run these commands from the EDSL checkout. Use a new directory for the generated Cargo project. By default the builder reads `~/teaching/gruntz/gruntz_machine.py`. Set `GRUNTZ` to use another checkout, or pass `--machine path/to/machine.json` to use an exported Gruntz definition. Use a current stable Rust compiler. No ML packages or GPU are required.

```sh
export EDSL_ROOT="$PWD"
export PYTHONPATH="$PWD"
export GRUNTZ="$HOME/teaching/gruntz"
.venv/bin/python scripts/gruntz_rl/build.py artifacts/gruntz-project
cargo build --manifest-path artifacts/gruntz-project/Cargo.toml --locked --release --example train
bin=artifacts/gruntz-project/target/release/examples/train
"$bin" train artifacts/run1 500 8
```

The last two arguments are the **total batch count** and the number of CPU workers. Each batch uses 96 independent seeds and one frozen set of weights. The trainer applies one Adam update per batch in a deterministic order. Use a fresh output folder for each experiment. The trainer updates model.json, history.json and training-state.json there and keeps an inference checkpoint every 50 batches.

To resume from batch 500 and stop at batch 600, run the following command.

```sh
"$bin" train artifacts/run2 600 8 artifacts/run1/training-state.json
```

## Play and evaluate

`play` accepts one nonterminal EDSL snapshot per line, including `position` and `revision`. It emits the chosen order and the resulting state. Feed the returned state into the next decision until a winner is recorded. The model checks that the machine fingerprint matches. The Gruntz project includes its own player and search routines. To evaluate with that deeper search, give `Elite.plan` the learned weights in `V.keys` order as in arena.cjs.

```sh
.venv/bin/python - <<'PY' | "$bin" play artifacts/run1/model.json
import json
from pathlib import Path
from edsl.sharedstate import Machine, Runtime

machine = Machine.from_json(Path("artifacts/gruntz-project/machine.json").read_text())
print(json.dumps(Runtime().initial_state(machine)))
PY
node scripts/gruntz_rl/check.cjs artifacts/gruntz-project artifacts/run1/model.json artifacts/evaluation test
node scripts/gruntz_rl/arena.cjs artifacts/run1/model.json artifacts/evaluation test prior
node scripts/gruntz_rl/arena.cjs artifacts/run1/model.json artifacts/evaluation test veteran
node scripts/gruntz_rl/arena.cjs artifacts/run1/model.json artifacts/evaluation all elite
```

The JS checks need the local Gruntz sources under `GRUNTZ` and Node.js. They compare legal lists and both ordinary and projected feature vectors. They also replay Rust-selected orders against the independent JS engine, checking every final position. The Rust comparison uses the same shallow policy on both sides for the zero weights, original hand-set weights and existing Elite weights. The random opponent picks uniformly from legal orders. The JS comparison uses Elite's deeper turn search for our model, the hand-set weights and the existing Elite evaluation. Veteran uses its own policy.

## Learning objective and limitations

The TD(λ) target uses +1 for a Green win, −1 for Blue and 0 for games unresolved after 60 turns. The value estimate is tanh of a linear score. The discount is 0.985 and λ is 0.85. Each training example is a full turn. During training, both sides rank candidate positions using the current weights with seeded exploration. The policy prefers immediate wins and gives a fixed 0.08 bonus to stopping movement when an extra deployment is available. Only legal orders are considered.

The initial three deployments per player are sampled. The first deployment is a truck with transport or anti-air gear, excluding every preset opening pair from training. The model learns play after setup. Tournament games reuse fixed openings, swap roles and colors and have a 60-turn cutoff. Outcomes on related starts are correlated. Comparing fixed opponents measures this policy and search on those starts, with no estimate of general human playing strength.
