# Generative agents and offline replay

Use a `Machine` for each resident or a `Population` with independent member
state. Keep plans, observations and decisions in the machine. Use `Ask` with
a standard EDSL question and model when an actor needs language inference.
Only the supplied scenario goes to the model.

1. Create `memory = MemoryStream()`. Put `memory.name: memory.state()` in
   the machine fields. Add an observation with the command effect
   `memory.remember(arg("text"), at=arg("time"), topic="work", importance=6)`.
   Use the input time if the same command changes the clock. Command effects
   read the pre-command state.
2. Expose a limited view such as
   `memory.recall("work", now=field("hour"), limit=4, half_life=8)`.
   This ranks by exact topic match, importance divided by ten and recency
   since creation. Keep times in consistent units.
3. Schedule a `When` on a Boolean view such as
   `memory.pending_importance() >= 15`. Bind the recalled entries to a
   free-text question. Pass its answer to a command that stores
   `kind="reflection", evidence=context`. The new record points to the
   supplied entries and resets pending importance. The IDs show which
   memories were available. They do not establish what caused an answer.
4. Use a separate choice question to revise an actor's plan. Keep action
   validation and delivery to other actors in the simulation.

Try the town locally with scripted answers. This produces the replay without
any provider credentials.

```bash
python -m edsl.examples.shared_state.generative_town --output artifacts/generative-town/scripted
python -m edsl.examples.shared_state.town_explorer
```

The explorer opens as a standalone file at `artifacts/generative-town/index.html`.
For live inference run the first module with `--ollama MODEL_TAG` and
`--output artifacts/generative-town/reflection`. Add `--no-reflection` for
a paired run in `artifacts/generative-town/no-reflection`, then rebuild the
explorer. Use its scripted run to check the full chain of invitations.

For a general simulation, save the plan and results separately with
`to_json()`. Use `plan.replay_steps(result)` on small runs for a private state
snapshot per command group. It checks the recorded decisions and final
outputs without inference. `result.decision_report("trace.html")` exports
the model inputs and answers. Treat both exports as sensitive data.

## Local encounters in a moving population

For the two-day, 25-person version run the following modules in order.

```bash
python -m edsl.examples.shared_state.small_town --output artifacts/small-town/scripted
python -m edsl.examples.shared_state.small_town_explorer
```

Choose `--ollama MODEL_TAG` with output folder `artifacts/small-town/live`
or add `--no-reflection` with `artifacts/small-town/no-reflection`. Rebuild the
explorer. Open `artifacts/small-town/index.html` and select **News paths** for
the conversations behind each transfer.

Use `Own("context")` in an `Ask` scenario to read the respondent's view.
Use `then=Each("people", "reflect", {"thought": question.answer}, where="ready")`
to ask only eligible members. For local meetings set `by="place"` in `Pair`,
with two disjoint eligibility views and a text location. Validate each
speaker's information before crediting a keyword match. Record knowledge,
intentions and physical presence separately.
