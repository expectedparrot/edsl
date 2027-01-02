"""A fork runs the prefix once and isolates continuations, without network access."""

import asyncio
from contextlib import asynccontextmanager
import json
import subprocess
import sys

import pytest

from edsl import FileTree, Model, QuestionAgentTask as Task, Results, Scenario, Survey
from edsl.agent_tasks import AgentRuntime
from edsl.agent_tasks.modal import _CHECKPOINT


class Work:
    async def put(self, tree):
        self.files = dict(tree)

    async def get(self, paths):
        return FileTree({k: self.files[k] for k in paths})

    async def checkpoint(self):
        return FileTree(self.files)


class Conversation:
    def __init__(self, fake, work, record, resume):
        self.fake = fake
        self.work = work
        self.record = record
        self.turns = [] if resume is None else resume

    async def checkpoint(self):
        return self.turns

    async def ask(self, prompt, *, tools):
        question = json.loads(prompt)["question"]
        name = question["name"]
        text = question["question_text"]
        self.record("model_calls", calls=[dict(cost=0.03)])
        self.record("tool", tool="write", id=name)
        await asyncio.sleep(0.005)
        if name == "plan":
            self.fake.plans += 1
            assert "bulletin" not in prompt and not self.turns
            self.work.files["scratch"] = "not for the log"
            self.work.files["result"] = "first"
            self.turns.append("history sentinel")
        elif name == "update":
            assert self.turns == ["history sentinel"]
            assert self.work.files.pop("scratch") == "not for the log"
            assert self.work.files["result"] == "first"
            self.turns.append(text)
            if text == "fail":
                raise RuntimeError("failed branch")
            self.work.files["result"] = text
        return json.dumps({name: text})


class Runtime:
    def __init__(self):
        self.plans = self.open = self.peak = 0
        self.budgets = []

    @asynccontextmanager
    async def __call__(self, model):
        self.open += 1
        self.peak = max(self.peak, self.open)
        try:
            yield Work()
        finally:
            self.open -= 1

    @asynccontextmanager
    async def connect(self, workspace, model, limit, record, *, resume=None):
        self.budgets.append(limit)
        yield Conversation(self, workspace, record, resume)

    def fork(self, *values):
        return AgentRuntime(self, self, max_tool_calls=5).fork(
            after="plan", branches={v: {"bulletin": v} for v in values}
        )


def job():
    return Survey(
        [
            Task("plan", "before", outputs=["result"]),
            Task("update", "{{ scenario.bulletin }}", outputs=["result"]),
        ]
    ).by(Model("test"))


def test_independent_branches_and_saved_results(tmp_path):
    runtime = Runtime()
    result = job().run(
        agent_runtime=runtime.fork("left", "right", "repeat"),
        max_concurrency=2,
        stop_on_exception=True,
    )
    assert runtime.open == 0 and runtime.peak == 2
    assert runtime.plans == 1 and runtime.budgets == [5, 4, 4, 4]
    assert result.compute_job_cost() == pytest.approx(0.12)
    result.git.save(tmp_path / "fork.ep", sync_coop=False)
    loaded = Results.git.load(tmp_path / "fork.ep", sync_coop=False)
    assert loaded.compute_job_cost() == pytest.approx(0.12)
    assert [r.scenario["branch"] for r in loaded] == ["left", "right", "repeat"]
    for row in loaded:
        assert row.answer["plan"] == "before"
        assert row.agent_files("plan")["result"] == "first"
        assert (
            row.answer["update"]
            == row.scenario["branch"]
            == row.agent_files("update")["result"]
        )
        assert row.agent_session["fork"]["parent"] == 0
        assert row.agent_session["estimated_model_cost_usd"] == pytest.approx(0.04)
    replay = loaded.export_agent_replay(tmp_path / "replay.html").read_text()
    for private in ["history sentinel", "not for the log"]:
        assert private not in replay and private not in str(loaded.to_dict())


def test_partial_failure_and_fail_fast():
    runtime = Runtime()
    forks = runtime.fork("left", "fail", "right")
    r = job().run(agent_runtime=forks, print_exceptions=False, n=2, max_concurrency=1)
    assert runtime.plans == 2 and runtime.peak == 1 and runtime.open == 0
    assert [a.scenario["fork_parent"] for a in r] == [0, 0, 0, 1, 1, 1]
    assert [a.answer["update"] for a in r] == ["left", None, "right"] * 2
    assert r[1].agent_session["status"] == "failed"
    with pytest.raises(RuntimeError, match="failed branch"):
        job().run(agent_runtime=forks, stop_on_exception=True)
    assert runtime.open == 0


def test_branch_specific_routing():
    runtime = Runtime()
    j = job()
    j.survey.add_skip_rule("update", "'{{ scenario.bulletin }}' == 'left'")
    r = j.run(agent_runtime=runtime.fork("left", "right"), stop_on_exception=True)
    assert [a.answer["update"] for a in r] == [None, "right"]
    assert runtime.budgets == [5, 4]


def test_validation_before_launch():
    fake = Runtime()
    with pytest.raises(ValueError, match="at least two"):
        fake.fork("one")
    with pytest.raises(ValueError, match="follow-up"):
        job().run(
            agent_runtime=AgentRuntime(fake, fake).fork(
                after="update", branches={"a": {}, "b": {}}
            )
        )
    with pytest.raises(ValueError, match="reserves"):
        job().by(Scenario({"branch": "taken"})).run(agent_runtime=fake.fork("a", "b"))
    assert fake.peak == 0


def test_workspace_preserves_files_and_rejects_links(tmp_path):
    def capture(limit=1024):
        return subprocess.run(
            [sys.executable, "-IS", "-c", _CHECKPOINT, str(limit)],
            cwd=tmp_path,
            capture_output=True,
        )

    (tmp_path / "empty").mkdir()
    (tmp_path / "data").write_bytes(b"\xff\x00")
    (tmp_path / "data").chmod(0o700)
    tree = FileTree.from_dict(json.loads(capture().stdout))
    assert tree["data"] == b"\xff\x00" and "data" in tree.executables
    assert tree.directories == ("empty",)
    assert capture(1).returncode == 3
    (tmp_path / "link").symlink_to(tmp_path / "data")
    assert capture().returncode == 2


def test_same_history_across_roles_and_interventions(monkeypatch):
    # Separate sessions with private memory must survive even if the branch
    # first resumes the other role.
    seen = []

    async def ask(self, prompt, *, tools):
        q = json.loads(prompt)["question"]
        name = q["name"]
        if name in ("buy", "sell"):
            assert not self.turns
            self.turns.append(name)
            self.work.files["note"] = name
        else:
            owner = {"rebid": "buy", "reask": "sell"}[name]
            assert self.turns == [owner]
            assert self.work.files == {"note": owner}
            seen.append((owner, q["question_text"]))
            self.turns.append("resumed")
        return json.dumps({name: name})

    monkeypatch.setattr(Conversation, "ask", ask)
    fake = Runtime()
    survey = Survey(
        [
            Task("buy", "offer", role="buyer"),
            Task("sell", "offer", role="seller"),
            Task("rebid", "{{ scenario.news }}", role="buyer"),
            Task("reask", "{{ scenario.news }}", role="seller"),
        ]
    )
    runtime = AgentRuntime(fake, fake).fork(
        after="sell", branches={"a": {"news": "high"}, "b": {"news": "low"}}
    )
    result = survey.by(Model("test")).run(agent_runtime=runtime, stop_on_exception=True)
    assert sorted(seen) == [
        ("buy", "high"),
        ("buy", "low"),
        ("sell", "high"),
        ("sell", "low"),
    ]
    assert len({r.agent_session["fork"]["checkpoint_id"] for r in result}) == 1
    assert fake.open == 0


def test_unreached_fork_is_one_unbranched_record():
    fake = Runtime()
    j = job()
    j.survey.add_skip_rule("plan", "1 == 1")
    j.survey.add_skip_rule("update", "1 == 1")
    results = j.run(agent_runtime=fake.fork("a", "b"), stop_on_exception=True)
    assert len(results) == 1 and results[0].scenario["branch"] is None
    assert fake.plans == 0 and fake.open == 0


def test_pi_resumes_without_recording_history():
    from edsl.agent_tasks import Pi

    sent, events = [], []

    class Channel:
        sandbox_id = "fake"

        async def send(self, data):
            sent.append(data)

        async def receive(self):
            if "checkpoint" in sent[-1]:
                return dict(type="checkpoint", state="opaque")
            return dict(type="ready", pi="1", edsl="2")

    class Workspace:
        @asynccontextmanager
        async def open_agent(self):
            yield Channel()

    async def run():
        record = lambda kind, **kw: events.append((kind, kw))
        async with Pi().connect(Workspace(), Model("test"), 5, record) as session:
            history = await session.checkpoint()
        async with Pi().connect(Workspace(), Model("test"), 3, record, resume=history):
            pass

    asyncio.run(run())
    assert "resume" not in sent[0]
    assert sent[-1]["resume"] == "opaque" and "opaque" not in str(events)


def test_replay_keeps_setup_failure_out_of_shared_prefix():
    from edsl.agent_tasks.explore import _interview

    fake = Runtime()
    runtime = AgentRuntime(fake, fake).fork(
        after="plan", branches={"good": {"bulletin": "ok"}, "bad": {}}
    )
    rows = job().run(agent_runtime=runtime, print_exceptions=False)
    assert rows[0].answer["update"] == "ok"
    shared, failed = _interview(rows[1], "bad")["stages"]
    assert shared["shared"] and shared["events"][-1]["event"] == "answered"
    assert not failed["shared"] and failed["name"] == "update"
    assert failed["start"] >= shared["end"]
    assert failed["events"][-1]["event"] == "failed"
    assert rows.completion_summary()["failed_interviews"] == 1
