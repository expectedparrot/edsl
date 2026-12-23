# Train through an EDSL machine

## Run the bundled example

With EDSL installed, use a fresh target directory. Check that the install command returns `status: ok` and inspect any warnings before running the installed script.

```sh
ep skills install --skill edsl-shared-state-rust --target demo-skills
script=demo-skills/edsl-shared-state-rust/scripts/self_play.py
python "$script" --backend python --episodes 500 --seed 7
python "$script" --backend rust --episodes 500 --seed 7
```

The second run needs Cargo. Both runs print a policy mapping stones remaining to stones taken. Compare the policies and check that `missed_winning_positions` is empty. The independent check uses the known solution only after training.

The machine starts with ten stones and exposes how many can be taken. Each player takes one or two and the last move wins. A shared Q table scores moves for the acting player. A win has target +1. Otherwise the target is the negative of the opponent's best value. This sign change assumes alternating turns in a two-player zero-sum game. If a player can make several moves in a turn, switch signs only when control changes.

## Adapt to a larger game

1. Specify the observation, legal commands, actor, terminal outcome and cutoff. Use the player's view for imperfect information. Pass the actor and revision when the command requires them. Check each event before rewarding an action.
2. Test a seeded episode against Python. Reset the session per game. For lookahead, evaluate alternatives from the same snapshot and advance only the selected successor. Keep training starts separate from evaluation starts.
3. When Python-to-worker calls dominate, use `ep state compile game.json --target rust -o game-src`. Look up the module in `data.native_modules`. If present, import its `State` from `edsl_machine`. Call `State::initial()`, `render_view()`, `execute(command, &inputs)` and `complete()`. Read candidate features with generated `read_<field>()` accessors. A typed operation returning `None` needs the general JSON path or an explicit error. A rejected command has a transition with a status.
4. Save the machine version, policy, feature order, seeds and optimizer state. Check that a resumed run reaches the same checkpoint. Evaluate without exploration against a random policy and a fixed opponent on matched openings with roles reversed. Report wins, losses and unresolved games separately from training reward and throughput.

## Gruntz experiment in the EDSL source tree

The optional example in `scripts/gruntz_rl` needs a local Gruntz definition. These commands assume the EDSL checkout as the working directory, an active Python environment and a local exported Gruntz Machine JSON file. Use fresh output directories.

```sh
PYTHONPATH=. python scripts/gruntz_rl/build.py artifacts/gruntz-project --machine gruntz.json
cargo build --locked --release --manifest-path artifacts/gruntz-project/Cargo.toml --example train
bin=artifacts/gruntz-project/target/release/examples/train
"$bin" train artifacts/pilot 2 2
"$bin" train artifacts/continued 5 2 artifacts/pilot/training-state.json
```

The numeric arguments are total batches and workers. At 96 games per batch the second command adds 288 games. Use `model.json` for inference and `training-state.json` for resuming. A 500-batch run trains on 48,000 games. The independent JavaScript checks described in `scripts/gruntz_rl/README.md` require Node and the external Gruntz sources.

Gruntz learns a linear position evaluator by TD(λ) over full turns. The observation encoder, action selection, reward and evaluation opponents depend on Gruntz. Replace those parts for another game. Keep transitions and legality in the generated machine and check the new feature ordering against a reference before comparing weights.
