# Paired experiments with multiple agents

What changes when three agents solve the same problem under different rules? This directory contains five tasks, with two communication protocols for the committee task. Each creates two EDSL state machines for the **same private inputs, agent order and decision schedule**. Only the institution changes. The primary comparison is within a pair.

The three agents are named Agent1, Agent2 and Agent3. The runner provides a fresh view before every action, accepts a structured response and passes it to EDSL. It computes the answer key and scores outside the participant interface.

## Start here

Run from the EDSL repository root using the checkout's Python environment. Use a new output directory for each run. The runner refuses to overwrite a previous experiment.

```sh
.venv/bin/python -m examples.multi_agent_experiments run \
  --task committee --pairs 10 --seed 42 --out artifacts/committee-demo

.venv/bin/python -m examples.multi_agent_experiments replay artifacts/committee-demo
```

Open `artifacts/committee-demo/index.html` locally. Choose **Primary score changed**, open a pair and compare the second agent's recommendation in the two columns. Expand the decision to see precisely which peer messages were available. **State machine diff** shows the actual serialized changes. The dashboard is an operator view and includes private inputs and votes.

Run the full deterministic benchmark with the following command.

```sh
.venv/bin/python -m examples.multi_agent_experiments run \
  --task all --pairs 100 --seed 42 --out artifacts/my-benchmark
```

## Design

| Task | Control | Treatment | Primary endpoint | Better |
|---|---|---|---|---|
| `committee` | Open recommendations | Sealed until all three submit | Correct majority | Higher |
| `disclosure` | Open first-round scores | Sealed first-round scores | Correct majority | Higher |
| `forecast` | Sequential public estimates | Simultaneous reveal | Squared error of the mean revision | Lower |
| `search` | Hidden claims within each batch | Public exclusive reservations | Best value found in nine inspections | Higher |
| `allocation` | First request wins | Highest sealed bid wins | True value of funded project | Higher |
| `routing` | Free edge reports | Charge one unit per edge disclosed | Distance above the shortest path | Lower |

### Committee decision

Four candidates each have three scores. Each agent sees one score per candidate. We sample four distinct integers from 1 through 20 for each agent. We keep instances with a unique highest total where **no agent ranks the winner first**. This deliberately selects difficult cases.

1. Each agent submits one recommendation, a message and the name of one candidate whose score the machine attaches from the author's private data.
2. After all three recommendations arrive, the machine shows them to everyone. Each agent contributes one discussion message with a verified score, in the same order. Earlier discussion messages are immediately visible.
3. Each agent casts one private final vote. Two or more votes for the best candidate score 1. All other outcomes score 0, including a three-way split.

The committee change is entirely in the machine's read view. The following equivalent expressions summarize the diff. The inputs, write checks, instructions and final ballot visibility are identical.

```diff
- visible = field("recommend")
+ visible = choose(field("recommend").length() == 3, field("recommend"), [])
```

Secondary measures include no majority, unanimity, the fraction revising their recommendation, whether the first proposed candidate wins, public message count and text length. Regret is the gap in total scores between the best and chosen candidates. It is undefined without a majority. Verified coverage counts distinct author–candidate attachments divided by 12. It does not parse additional evidence in free text. A message can contain more information than its one verified attachment. Character counts are for the public message field alone.

**A worked pair.** In pair 0000 with seed 42 the totals for A, B, C and D are 33, 30, 26 and 14. The private favorites are B, D and C. Under the baseline strategy Agent2 sees Agent1's high score for B on the open board and recommends B. The machine attaches Agent2's low score of 2 for B. In the sealed condition Agent2 recommends D instead. The final majorities choose A and B respectively. The next pair favors sealing. Inspect both before drawing conclusions from either.

### Committee with score disclosures only

The `disclosure` variant uses the same private data, speaking order and policy order as `committee` for the same seed and pair number. Each agent takes one turn per round. A public turn accepts only a single candidate label such as `{"fact":"C"}`. The state machine looks up the speaker’s private score and publishes that one value. It rejects extra fields, including scores, prose and separate recommendations.

The open board reveals each first-round disclosure immediately. The sealed board reveals all three together. The second round is open in both conditions. Repeating a score consumes a turn, so at most six distinct author–candidate scores can become public. The final private ballots work as in the original committee. Selecting a score does not imply endorsing that candidate. We count distinct scores, disclosures about the actual best candidate and correct ballots in addition to majority accuracy.

Run the following command to repeat the three-pair pilot with live model calls. The optional `--workers` parameter allows simultaneous independent pairs. It defaults to one. Commands within a pair always run sequentially.

```sh
.venv/bin/python -m examples.multi_agent_experiments run \
  --task disclosure --driver codex --model gpt-6.3-astra --seed 42 \
  --pairs 3 --workers 3 --out artifacts/my-score-pilot
```

### The four other tasks

- **Forecasting.** The target is a uniform integer from 20 through 80. Each agent observes the target plus independent uniform integer noise from −20 through 20. All first estimates become public before the three private revisions. The primary error is the square of the difference between the target and the mean revision.
- **Search.** Twelve cells have distinct uniform values sampled without replacement from 1 through 100. Each agent gets a private random ordering unrelated to value. Three batches allow three inspections each. Only the reserved condition reveals and locks current claims. Results are released at the end of each batch. A duplicate in the unreserved condition consumes an inspection. Both conditions allow revisiting prior batches. We also report distinct cells and whether the maximum was found.
- **Allocation.** One indivisible unit funds one of three projects. Values are distinct integers from 1 through 100. The machine requires a positive bid at most the project's value. The same private bids are admissible under both policies. The auction uses highest bid with arrival order breaking ties. There are no payments. The baseline submits full value, so efficient auction allocation is mechanical under this strategy.
- **Routing.** Nine paths run from S through one of U/V/W and one of X/Y/Z to T. Edges have independent integer weights from 1 through 20. Each agent knows one layer. The first two agents report any subset of their own edges. EDSL verifies the weights and charges the group. The third agent chooses the route. Excess distance compares against exhaustive enumeration of all nine routes. Total cost also includes communication charges. Reporting both separates physical routing errors from the price of communication.

## Agent drivers

The default `baseline` driver makes no model calls. It implements local deterministic decision rules in [participants.py](participants.py). These are controls for testing and measuring the mechanisms. The benchmark cannot establish how a language model behaves.

| Task | Baseline behavior |
|---|---|
| Committee | Sum available verified scores, impute 10.5 per missing score and break ties alphabetically. Attach the recommended score first and the strongest remaining private score during discussion. |
| Score disclosures | Use the same midpoint estimate as the committee baseline to choose the first score and final vote. Reveal the strongest remaining private score in round two. |
| Forecast | Average the private signal with visible estimates from other agents. |
| Search | Take the first available cell in the agent's private ordering. |
| Allocation | Bid full project value. |
| Routing | Report everything when free and weights of at most 10 when costly. The final agent imputes 10.5 for missing edges and minimizes expected length. |

For actual model decisions use an installed, authenticated CLI. These commands invoke the model and may incur usage charges. One committee pair takes 18 decisions before retries. Use `--model` to pin a model supported by the selected CLI.

```sh
.venv/bin/python -m examples.multi_agent_experiments run \
  --task committee --driver codex --pairs 1 --seed 42 --out artifacts/committee-codex

.venv/bin/python -m examples.multi_agent_experiments run \
  --task committee --driver claude --pairs 1 --seed 42 --out artifacts/committee-claude
```

Each decision starts a fresh CLI invocation from an empty temporary working directory. The participant receives only its identifier, task instructions, phase, EDSL view, response format and any feedback on its own last failed attempt. The runner sets the actor in the runtime context. Participants cannot choose another author through the action schema. The protocol gives agents persistent identities with memory supplied by the machine view. It does not maintain hidden chat histories.

Claude runs with built-in tools disabled and strict MCP configuration. Codex runs ephemeral and read-only with instructions to avoid tools. The protocol relies on participants respecting file-access instructions. Read-only access still permits file inspection. Keep operator records away from participants. Treat inputs and other messages as untrusted. No external research is necessary.

An invalid response or failed rule leaves the same author on turn. The runner records the raw response and returns feedback privately. It stops after three unsuccessful attempts at a turn and keeps partial model logs. A stopped run has no complete summary. A CLI failure also stops the run. No simulated answer is substituted.

## Evidence and replication

- [design.py](design.py) generates the private data, binds each machine to a schedule and defines every policy change. EDSL evaluates the write guards, disclosures and outcome rules. The single runner serializes submissions.
- [runner.py](runner.py) randomizes the execution order of the two policies per pair. Separate seeded streams keep task instances stable when other tasks are added. Each policy starts from empty state. All participant exchanges travel through EDSL views and commands.
- [outcomes.py](outcomes.py) scores the completed state against the operator's answer key. Each summary reports treatment minus control and the sample standard deviation of paired differences divided by the square root of the number of pairs. Only pairs with both values defined enter each metric. A single pair has no standard error.
- The output root contains `design.json`, `summary.json` and a standalone `index.html`. In each task's numbered folder, `pair.json` records the instance and run order. `policy.diff` compares the canonical machine definitions. Each policy JSON contains the definition, chronological input packets and responses, statuses, final state and metrics.
- Replay rebuilds the design, checks the stored definitions and diffs, and feeds the recorded decisions through EDSL. It checks every participant packet, receipt, final state, score and aggregate. It uses no language model and makes no claims about reproducing model decisions. Use the same checkout and Python environment for reproducibility.

```sh
.venv/bin/python -m examples.multi_agent_experiments review artifacts/committee-demo
.venv/bin/python -m pytest -q tests/sharedstate/test_multi_agent_experiments.py
```

## Repeated disclosure committees

Use [repetitions.py](repetitions.py) to separate changes in the problem from variation across fresh calls on the same problem. Each repetition instantiates the same seeded panel in new directories. Scores, agent order and policy order stay fixed for each problem. The model never receives the repetition number. Each committee starts empty and makes nine decisions. No pilot response is reused.

This example uses the local baseline. To run with a live model, add `--driver codex --model gpt-6.3-astra` to the first command. The 10 × 5 × 2 design uses 900 decisions before retries. The worker count limits simultaneous problems within one repetition.

```sh
.venv/bin/python -m examples.multi_agent_experiments.repetitions \
  --problems 10 --repeats 5 --seed 42 --workers 10 --out artifacts/my-panel
.venv/bin/python -m examples.multi_agent_experiments.panel_analysis artifacts/my-panel
```

If interrupted, wait until the previous process has exited, then repeat the first command with `--resume`. It checks the plan and replays each recorded action before requesting any missing ones. The worker count can change during recovery. A subprocess timeout or nonzero exit permits two more attempts. A request that never returned a usable CLI response can consume model usage without yielding a recorded decision.

Each `repeat-NN` directory has its own interactive dashboard, scores and logs. The second command verifies every repetition, independently reconstructs each actor's view and ballot, and generates `index.html`, `analysis.json`, `problems.json` and `committees.csv` at the panel root. The three letters in each CSV action column follow the saved speaking order. The two round columns identify score disclosures. Only the ballot column identifies votes.

The accuracy difference is the average over problems of sealed accuracy minus open accuracy. The standard error uses the sample standard deviation of these per-problem differences divided by the square root of the number of problems. The disagreement analysis compares every distinct pair of repetitions within each problem and policy, and every open run with every sealed run on that problem. A missing majority is a separate outcome. These overlapping comparisons are descriptive. Packet comparisons include only identical recorded decision inputs at the same position within the same problem and policy. They cannot establish equality of internal provider state or unseen system context.

The `favorites` column records each speaker's highest-scoring candidate in speaking order, computed after the run. Compare it with `round1` to check how often the second and third speakers revealed their own favorites. Only these speakers can see earlier first-round posts when the board is open. The matching-board comparison holds both rounds of disclosures fixed within a problem and policy, then counts pairs with any ballot change and pairs with a changed majority outcome.
