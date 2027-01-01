import asyncio
from contextlib import asynccontextmanager
import json

import pytest

from edsl import FileTree, Model, QuestionAgentTask, Results, Survey
from edsl.agent_tasks import AgentRuntime
from examples.agent_tasks.sales import sales_job


class Fake:
    def __init__(self):
        self.open = self.peak = 0
        self.sessions = []

    @asynccontextmanager
    async def __call__(self, model):
        self.open += 1
        self.peak = max(self.peak, self.open)
        try:
            workspace = Workspace()
            self.sessions.append(workspace)
            yield workspace
        finally:
            self.open -= 1

    @asynccontextmanager
    async def connect(self, workspace, model, limit, record):
        workspace.record = record
        yield workspace


class Workspace:
    def __init__(self):
        self.turns = []
        self.files = {}

    async def put(self, files):
        assert not self.files
        self.files.update(files)

    async def get(self, paths):
        return FileTree({p: self.files[p] for p in paths})

    async def ask(self, prompt, *, tools):
        await asyncio.sleep(0.001)
        self.record("model_calls", calls=[{"cost": 0.001}])
        if prompt.startswith("Correct"):
            return '{"review":"Yes"}'
        q = json.loads(prompt)["question"]
        name = q["name"]
        self.turns.append((name, tools))
        if name == "draft":
            self.files["report.md"] = self.files["sales.csv"]
        if name == "review":
            return (
                '{"review":"No"}'
                if "51" in self.files["report.md"]
                else '{"review":"maybe"}'
            )
        if name == "revise":
            self.files["report.md"] += "mean 20"
        return json.dumps({name: "</script> summary"})


def test_sales(tmp_path):
    fake = Fake()
    job = sales_job(Model("test"))
    results = job.run(
        agent_runtime=AgentRuntime(fake, fake),
        max_concurrency=2,
        n=2,
        stop_on_exception=True,
    )
    assert len(results) == 4
    assert fake.peak == 2 and fake.open == 0
    assert [r["iteration"] for r in results] == [0, 0, 1, 1]
    assert [r.agent.name for r in results] == ["north", "south"] * 2
    assert fake.sessions[0].turns == [
        ("draft", True),
        ("review", False),
        ("revise", True),
    ]
    assert fake.sessions[1].turns == [("draft", True), ("review", False)]
    assert results.compute_job_cost() == pytest.approx(0.012)
    results.git.save(tmp_path / "results.ep", sync_coop=False)
    loaded = Results.git.load(tmp_path / "results.ep", sync_coop=False)
    assert loaded[0].answer["review"] == "Yes"
    assert loaded[0].agent_files("revise")["report.md"].endswith("mean 20")
    assert "mean" not in loaded[0].agent_files("draft")["report.md"]
    assert loaded[1].answer["revise"] is None
    assert "51" in loaded[1].agent_files("draft")["report.md"]
    assert loaded[0].agent_session["model_calls"] == 4
    assert (
        loaded[0]
        .agent_session["events"][1]["text"]
        .startswith("Read sales.csv for north")
    )
    with pytest.raises(KeyError):
        loaded[1].agent_files("revise")
    page = loaded.export_agent_replay(tmp_path / "replay.html")
    assert "</script> summary" not in page.read_text()
    assert "mean 20" in page.read_text()


def test_task_serialization_and_opt_in(tmp_path):
    q = QuestionAgentTask(
        "draft", "write", files="{{ scenario.project }}", outputs=["work/report.md"]
    )
    survey = Survey([q])
    survey.git.save(tmp_path / "task.ep", sync_coop=False)
    loaded = Survey.git.load(tmp_path / "task.ep", sync_coop=False)
    assert isinstance(loaded[0], QuestionAgentTask)
    assert loaded[0].files == "project"
    assert loaded[0].outputs == q.outputs
    with pytest.raises(ValueError, match="explicit agent_runtime"):
        loaded.by(Model("test")).run()
    fake = Fake()
    with pytest.raises(ValueError, match="FileTree"):
        loaded.by(Model("test")).run(agent_runtime=AgentRuntime(fake, fake))
    assert not fake.sessions
    for outputs in ("x", ["../private"], ["link/../foo"], ["/home/x"], ["x", "x"]):
        with pytest.raises(ValueError):
            QuestionAgentTask("q", "write", outputs=outputs)


def test_partial_failures_and_fail_fast():
    fake = Fake()
    job = sales_job(Model("test"))

    def check(files):
        if "30" in files["report.md"]:
            raise ValueError("Bad report")

    runtime = AgentRuntime(fake, fake, checks={"draft": check})
    results = asyncio.run(
        job.run_async(agent_runtime=runtime, skip_retry=True, print_exceptions=False)
    )
    assert fake.open == 0
    assert results[0].answer["draft"] is None
    assert results[0].agent_session["status"] == "failed"
    assert results[0].agent_session["files"] == {}
    assert results[1].agent_session["status"] == "finished"
    with pytest.raises(ValueError, match="Bad report"):
        job.run(agent_runtime=runtime, skip_retry=True, stop_on_exception=True)
    assert fake.open == 0


def test_timeout_releases_workspace(monkeypatch):
    async def hang(*args, **kwargs):
        await asyncio.sleep(10)

    monkeypatch.setattr(Workspace, "ask", hang)
    fake = Fake()
    results = sales_job(Model("test")).run(
        agent_runtime=AgentRuntime(fake, fake, timeout=0.05),
        max_concurrency=1,
        print_exceptions=False,
    )
    assert fake.open == 0 and fake.peak == 1
    assert all(
        r.agent_session["events"][-1]["error"] == "TimeoutError" for r in results
    )


def test_tool_limit(monkeypatch):
    async def many(self, *args, **kwargs):
        for i in range(2):
            self.record("tool", tool="write", id=str(i))

    monkeypatch.setattr(Workspace, "ask", many)
    fake = Fake()
    with pytest.raises(RuntimeError, match="limit reached"):
        sales_job(Model("test")).run(
            agent_runtime=AgentRuntime(fake, fake, max_tool_calls=1),
            stop_on_exception=True,
        )
    assert fake.open == 0


def test_async_survey_keeps_runtime_out_of_scenario():
    fake = Fake()
    job = sales_job(Model("test"))
    results = asyncio.run(
        job.survey.run_async(
            model=job.models[0],
            agent=job.agents[0],
            project=job.scenarios[0]["project"],
            agent_runtime=AgentRuntime(fake, fake),
        )
    )
    assert results[0].agent_session["status"] == "finished"
    assert "agent_runtime" not in results[0].scenario


def test_missing_output_can_be_corrected_in_same_session(monkeypatch):
    async def ask(self, prompt, *, tools):
        assert tools
        if self.turns:
            assert prompt.startswith("Correct")
            self.files["answer.txt"] = "corrected"
        self.turns.append(prompt)
        return '{"work":"done"}'

    async def get(self, paths):
        if "answer.txt" not in self.files:
            raise FileNotFoundError("answer.txt")
        return FileTree(self.files)

    monkeypatch.setattr(Workspace, "ask", ask)
    monkeypatch.setattr(Workspace, "get", get)
    fake = Fake()
    question = QuestionAgentTask("work", "Write the file", outputs=["answer.txt"])
    result = question.by(Model("test")).run(
        agent_runtime=AgentRuntime(fake, fake), stop_on_exception=True
    )[0]
    assert len(fake.sessions) == 1 and len(fake.sessions[0].turns) == 2
    assert result.agent_files("work")["answer.txt"] == "corrected"
