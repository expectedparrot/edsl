# Sandboxed agent interviews

A `QuestionAgentTask` gives an agent tools for one question. Each role in an
interview has its own workspace and conversation across ordinary questions
and validation retries. For example, [sales.py](sales.py) pairs two sales
desks with different data. Each writes `report.md`, answers a multiple-choice
question with tools disabled, and revises the report only if the answer is Yes.

## Run the example

Use a checkout of this branch with EDSL installed. Install the optional
Modal SDK with `python -m pip install modal==1.7.1` and authenticate with Modal.
The example expects a Modal Secret named `anthropic-api-key` containing
`ANTHROPIC_API_KEY`. Running it starts two billable sandboxes and calls
Anthropic. Choose a new output directory.

```sh
python examples/agent_tasks/sales.py examples/agent_tasks/runs/demo
ep validate --file examples/agent_tasks/runs/demo/interviews.ep
```

Open `replay.html` in that directory. Replay steps through questions, tool
calls, rejected responses, corrections, and accepted files. Compare agents
shows their timelines and file changes side by side. To reopen the data
without starting another run, use the saved Results.

```python
from edsl import Results

results = Results.git.load("examples/agent_tasks/runs/demo/interviews.ep", sync_coop=False)
row = results[0]
print(row.agent_session["status"], row.answer)
print(row.agent_files("draft")["report.md"])
if row.answer["revise"] is not None:
    print(row.agent_files("revise")["report.md"])
results.export_agent_replay("another-replay.html")
```


## Fork one interview into several continuations

Choose a point in the survey where the agent has made a commitment. Run
everything through that question once. Then vary what happens next.

```python
from edsl import Model
from edsl.agent_tasks import AgentRuntime, ModalSandbox
from pathlib import Path
from examples.agent_tasks.fork_bakery import bakery

runtime = AgentRuntime(sandbox=ModalSandbox(env_file=Path(".env")))
experiment = runtime.fork(
    after="plan",
    branches={
        "control": {"bulletin": "No change."},
        "crowd": {"bulletin": "Expect 35 additional customers."},
        "closure": {"bulletin": "Expect 35 fewer customers."},
    },
)
job = bakery().by(Model("claude-haiku-4-5", service_name="anthropic"))
results = job.run(agent_runtime=experiment, max_concurrency=3)
results.select("scenario.fork_parent", "scenario.branch", "answer.quantity")
```

[The runnable example](fork_bakery.py) asks the agent to choose production
from sales data, write its plan and invent a bakery name. After the fork,
the next question uses `{{ scenario.bulletin }}`. Each continuation can
read the original working notes and recall the name. Try two branches with
the same bulletin to measure variation without changing the intervention.

```sh
python examples/agent_tasks/fork_bakery.py examples/agent_tasks/runs/new-bakery --env-file .env
ep results select --file examples/agent_tasks/runs/new-bakery/results.ep --column scenario.branch --column answer.quantity
```

This example starts four billable sandboxes. Open `replay.html` to compare
the outcomes and jump to the first question after the fork.

### Fork semantics

- Configure one fork per run. The original runtime and survey are unchanged.
  Each assignment and iteration gets its own prefix. The controller applies
  the named scenario changes after accepting the specified answer and before
  evaluating the next routing rule. Existing scenario values can be replaced,
  except for the FileTrees that seed roles. Use new fields if both the old and
  new values should appear in Results. Give a pre-fork question or rule only
  fields available before the fork.
- The controller closes the original sandboxes and creates a clean sandbox for
  each role when a branch next needs it. Pi restores its conversation, including
  tool results. Tools from the shared portion are never re-executed. Files
  preserve their contents, directories and executable flags. Treat external
  services as shared. Side effects such as remote jobs are outside the snapshot.
- The Modal adapter copies regular files under `/work`, including unsubmitted
  notes. It excludes processes, installed packages outside that directory,
  open handles and random generator state. Stop background writers before the
  fork. Links and special files fail the checkpoint. The workspace budget
  defaults to 4 MiB including path overhead. The Pi conversation limit is
  960 KiB after base64 encoding. The temporary copies travel through the
  controller's memory. Results contain ordinary recorded events, declared
  snapshots and trace previews. They cannot restart a closed session.
- Each branch inherits the remaining tool budget. The prefix and each
  continuation have separate timeouts. `max_concurrency` bounds active
  interviews and continuations together. One continuation may use multiple
  role sandboxes. A custom workspace must implement `await checkpoint()`
  returning a FileTree. A custom harness session must implement
  `await checkpoint()` returning copyable state and its harness must accept
  `connect(..., resume=state)`.
- Results use assignment order then branch declaration order. The two reserved
  fields `scenario.fork_parent` and `scenario.branch` identify pairs in a run.
  Branch labels are added only to Results. A path ending before the fork
  contributes a single row with a null branch. A failed continuation retains
  earlier answers without discarding its siblings unless fail-fast is enabled.
  Each record shows the full path. Shared model cost is divided equally across
  branches so the full Results total counts it once. Raw event counts overlap
  before the fork. Group the rows by parent when analyzing treatment effects.

## Private roles and explicit file handoffs

A survey can describe interactions among several participants. Use the same
`role` to resume a participant's conversation and workspace. Use a new role
to start a separate participant. A task's `output()` is a reference to the
file captured at that precise turn, even if it changes later.

```python
from edsl import QuestionAgentTask as Task, Survey

draft = Task("draft", "Write report.md from data.csv.",
             role="author", files="project", outputs=["report.md"])
review = Task("review", "Check submission.md and write comments.md.",
              role="referee", inputs={"submission.md": draft.output()},
              outputs=["comments.md"])
revise = Task("revise", "Use feedback.md to revise report.md.",
              role="author", inputs={"feedback.md": review.output()},
              outputs=["report.md"])
survey = Survey([draft, review, revise])
```

The referee gets the submitted report. The author keeps the original data,
working notes and conversation. To give the referee two independent reports,
use `inputs={"a.md": first.output(), "b.md": second.output()}`. For a task
with multiple outputs select one with `draft.output("report.md")`.

[sealed_offers.py](sealed_offers.py) shows how to combine this with a normal
multiple-choice question and a skip rule. A buyer and seller submit offers
from private valuations. A broker sees both offers. Only a successful trade
sends a receipt back to the buyer. The two example scenarios exercise both
routes. This starts six billable sandboxes and requires an Anthropic key.

```sh
python examples/agent_tasks/sealed_offers.py examples/agent_tasks/runs/trades --env-file .env
```

Open `replay.html` and select a turn under **Who saw what**. For programmatic
access, each event in `row.agent_session["events"]` has a role. The question
event records the incoming file references. Use `row.agent_files("clear")`
to read the broker's saved price. Results contain all participants' data.

### Execution rules

- The default role, `main`, uses the assigned EDSL agent. Other names create
  separate participants with blank traits. Put their instructions in the
  corresponding tasks. The assigned model and runtime are common to all.
  A regular question goes to the most recently active role with tools off.
  Before any task it goes to `main`.
- A role receives one initial scenario FileTree at its first turn. Different
  roles may use different trees. Earlier answers and scenario values can
  still be shown by explicit survey templates. Survey-wide instructions apply
  to all relevant questions. Avoid piping private information into those
  prompts. Isolation covers conversations and workspaces. The controller,
  results and replay are for the researcher.
- Inputs copy selected outputs using fresh destination paths. A missing
  source after a skip fails the interview. Route around dependent questions
  too. Unknown sources and undeclared outputs fail before provisioning.
  A custom sandbox needs `await workspace.deliver(files)` only to send files
  to an already running participant. Implement it without overwriting files
  or following symlinks.
- Tasks run in survey order. Roles start only when reached and remain live
  until the interview ends. With X concurrent interviews and Y roles per
  interview, up to X times Y sandboxes can be open. The timeout and tool
  budget cover the whole interview. Each sandbox also has its own lifetime.

## Build a job

```python
from edsl import FileTree, Model, QuestionAgentTask, Scenario, Survey
from edsl.agent_tasks import AgentRuntime, ModalSandbox, Pi

task = QuestionAgentTask(
    question_name="check",
    question_text="Read data.csv. Write the sum of x to total.txt and summarize it.",
    files="project",
    outputs=["total.txt"],
)
scenario = Scenario({"project": FileTree({"data.csv": "x\n12\n18\n30\n"})})
job = Survey([task]).by(scenario).by(Model("claude-haiku-4-5", service_name="anthropic"))
runtime = AgentRuntime(
    sandbox=ModalSandbox(model_secret="anthropic-api-key"),
    harness=Pi(trace_files=("data.csv", "total.txt")),
    max_tool_calls=12,
    timeout=180,
)
results = job.run(agent_runtime=runtime, max_concurrency=2, stop_on_exception=True)
print(results[0].agent_files("check")["total.txt"])
```

- `files` names one scenario FileTree for a role. Declare it
  once or use the same field throughout. EDSL copies it once at startup.
  Without it the workspace starts empty. Every task has access to the whole
  workspace. `outputs` selects required files to collect after the task.
  An already existing file satisfies this requirement. To validate content,
  pass `checks={"check": callable}` to AgentRuntime. The callable receives
  the output FileTree and may raise ValueError with feedback for the agent.
  Never execute untrusted output on the controller.
- `job.run_async(agent_runtime=runtime)` is the async equivalent. Interviews
  run in assignment order with up to four concurrent interviews by default.
  Each iteration gets fresh sandboxes. Within an interview one model handles
  all turns. The model ID and service select a Pi model. Pi controls sampling.
- A Jobs treatment schedule selects the scenario for each agent, model and
  iteration before provisioning. Inspect `row["randomization"]` for the
  assigned condition and which exposure questions reached the harness.
  Scale direction randomization is unsupported and raises before launch.
- The local controller handles assignment, rendering, answer validation,
  routing and Results. Pi runs inside Modal and calls the model provider.
  Survey and Jobs packages carry no runtime configuration. Supply the runtime
  explicitly on every run. No EDSL response cache, background submission or
  job offload is used. Use fixed question order, direct-response questions
  and ordinary skip rules. The agent retains the full conversation, regardless
  of survey memory settings.
- A bad answer or missing output gets one correction in the same conversation
  unless `skip_retry=True`. By default, failures retain prior answers, accepted
  snapshots and a failure event. Inspect `row.agent_session["status"]`.
  Use `stop_on_exception=True` to raise and cancel other interviews.
- `results.compute_job_cost()` sums reported Pi model cost estimates in USD.
  It excludes sandbox charges and any calls made by code inside the sandbox.
  `row.agent_session["estimated_model_cost_usd"]` is null when usage is missing.
  Tool and time limits do not impose a dollar cap.

## Credentials, files and other runtimes

The Modal adapter supports Anthropic and OpenAI. Use a named Modal Secret or
`ModalSandbox(env_file=Path("agent.env"))`. Only the selected service key is
read for authentication. To allow requests to Expected Parrot, set
`enable_ep=True` with `ep_secret` or include `EXPECTED_PARROT_API_KEY` in that
file. Modal replaces placeholder headers on outbound HTTPS requests to the
selected domains and blocks other destinations. The controller's Modal token
and environment file stay outside the workspace. Use narrowly scoped accounts.
The agent can use the services you authorize.

Review inputs before uploading them. Project files and model-visible text can
reach the model provider. Results retain the input scenario, responses, event
log and accepted output files. Replay includes the text of saved outputs.
Pi only records read/write/edit previews for paths in `trace_files`, which
defaults to empty. Shell arguments and shell output are omitted. Treat both
Results and the standalone HTML as sensitive.

The default image includes Node, Pi and the `ep` CLI. Extend it with
`edsl.agent_tasks.modal.agent_image().apt_install(...)` and pass the resulting
image to `ModalSandbox(image=...)`. Modal runs the agent as an unprivileged
worker with a five-minute sandbox lifetime and a 4 MiB limit per snapshot.

For another runtime, pass an async context manager factory to `sandbox`.
It receives the assigned model and yields a workspace with `put` and `get`.
Pi additionally needs `open_agent()`, a bidirectional JSON channel to the
bundled `native.mjs` worker. A different harness can implement `connect` and
yield a session with `ask(prompt, tools=...)`. The harness must enforce tool
permissions and limits. For a tool-using session, implement
`set_tool_budget(remaining)` to receive the interview's remaining allowance
before each turn, including corrections and turns after another role acts.
Block excess calls before execution and report each permitted call through
`record("tool", ...)`. See the [protocols](../../edsl/agent_tasks/runner.py)
and the [offline tests](../../tests/agent_tasks/test_runner.py).

## Research and rank animal facts

[animals.py](animals.py) pairs each animal in `ANIMALS` with its own agent and
Modal workspace. It uses two Pi tools, with the standard shell and file tools
disabled. The `web_search` tool calls Anthropic's hosted web search with a
list of science, wildlife and museum domains. The agent picks five facts from
at least two pages and cites search result IDs. The `rank_facts` tool submits
one private EDSL `QuestionRank` job per animal to Expected Parrot. A separate
Claude Haiku 4.5 call judges interest for a general audience. One is best.

Use a parent environment file with `ANTHROPIC_API_KEY` for Pi and search and
`EXPECTED_PARROT_API_KEY` for production EP. The controller reads those two
keys. Each sandbox gets a scoped `/work/.env` with placeholders. Modal injects
the corresponding real key only on requests to the matching API. Other parent
settings stay local. The explicit `ep_remote_jobs=True` option also allows
HTTPS to storage.googleapis.com for EP's signed transfers, without injecting
any authorization headers there.

With this branch installed and Modal authenticated, start with one animal.
Reuse that directory to run the rest, or omit `--limit` to start all ten.
Replace the environment path with your own. The default is `.env` in the
invoking directory.

```sh
python examples/agent_tasks/animals.py examples/agent_tasks/runs/animals --env-file .env_backup --limit 1
python examples/agent_tasks/animals.py examples/agent_tasks/runs/animals --env-file .env_backup --concurrency 4
```

Open `facts.html` for the ranking and sources or `facts.csv` for one row per
fact. Each row includes the EP job UUID. The report uses the actual ranking
returned by EP. The agent's final summary and tool history are in
`interviews.ep` and `replay.html`. The batch packages retain failed attempts.
Rerunning a saved directory reuses finished animals by name. To review a specific claim, pass `--feedback review.json` with a JSON
object mapping animals to new research instructions, such as
`{"Sea otter": "Focus on sea otters. Exclude studies of freshwater species."}`.
The script repeats research and remote ranking for changed instructions,
preserves earlier batches, and rebuilds the report. Use a fresh directory to
repeat the whole experiment.

The script validates source IDs and the rank permutation. Check original
sources before publication. Search summaries may miss qualifications, and
the ranks reflect one model's judgment. Budget separately for Modal,
Anthropic model and web search calls, and EP credits. The outer Results cost
estimate covers Pi's own model calls only.
