"""Role isolation, snapshot handoffs and conditional re-entry, without a provider."""

from contextlib import asynccontextmanager
import json
import subprocess
import sys

import pytest

from edsl import Agent, FileTree, Model, QuestionAgentTask as Task, Results, Survey
from edsl.agent_tasks import AgentRuntime
from edsl.agent_tasks.explore import _interview
from edsl.agent_tasks.modal import _DELIVER
from examples.agent_tasks.sealed_offers import market, cases, check


class Sandbox:
    def __init__(self, answers):
        self.answers = answers
        self.started = []
        self.closed = []

    @asynccontextmanager
    async def __call__(self, model):
        workspace = Workspace(self.answers)
        self.started.append(workspace)
        try:
            yield workspace
        finally:
            self.closed.append(workspace)

    @asynccontextmanager
    async def connect(self, workspace, model, limit, record):
        record("ready", sandbox_id=str(len(self.started)))
        yield workspace

    @property
    def runtime(self):
        return AgentRuntime(self, self)


class Workspace:
    def __init__(self, answers):
        self.answers = answers
        self.questions = []
        self.files = {}

    async def put(self, files):
        assert not self.questions
        self.files.update(files)

    async def deliver(self, files):
        assert self.questions
        if self.files.keys() & files.keys():
            raise ValueError("Already exists")
        self.files.update(files)

    async def get(self, paths):
        return FileTree({path: self.files[path] for path in paths})

    async def ask(self, prompt, *, tools):
        payload = json.loads(prompt)
        name = payload["question"]["name"]
        self.questions.append(name)
        assert tools == (name != "traded")
        return json.dumps({name: self.answers(self, name, payload)})


def test_sealed_offers(tmp_path):
    def answer(w, name, payload):
        assert "confidential" not in str(payload)
        if name in ("bid", "ask"):
            assert list(w.files) == ["private.txt"]
            assert payload["role"] == ("buyer" if name == "bid" else "seller")
            high = "90" in w.files["private.txt"]
            offers = {"bid": ("40", "85"), "ask": ("45", "100")}
            w.files["offer.txt"] = offers[name][high]
            w.files["notes.txt"] = "unreleased"
        if name == "clear":
            assert set(w.files) == {"ask.txt", "bid.txt"}
            assert set(payload["received_files"]) == set(w.files)
            w.files["price.txt"] = "65" if w.files["bid.txt"] == "85" else "NO TRADE"
        if name == "traded":
            assert w.questions == ["clear", "traded"]
            assert payload["role"] == "broker"
            return "Yes" if w.files["price.txt"] == "65" else "No"
        if name == "settle":
            assert payload["received_files"] == ["receipt.txt"]
            assert w.questions == ["bid", "settle"]
            assert set(w.files) == {
                "private.txt",
                "offer.txt",
                "notes.txt",
                "receipt.txt",
            }
            assert w.files["receipt.txt"] == "65"
            w.files["surplus.txt"] = "25"
        return "ok"

    fake = Sandbox(answer)
    market().git.save(tmp_path / "survey.ep", sync_coop=False)
    survey = Survey.git.load(tmp_path / "survey.ep", sync_coop=False)
    assert survey["clear"].inputs == {
        "bid.txt": ["bid", "offer.txt"],
        "ask.txt": ["ask", "offer.txt"],
    }
    result = (
        survey.by(cases())
        .by(Agent(instruction="confidential"))
        .by(Model("test"))
        .run(agent_runtime=fake.runtime, stop_on_exception=True, max_concurrency=1)
    )
    assert len(fake.closed) == len(fake.started) == 6
    assert fake.closed[:3] == fake.started[:3][::-1]
    result.git.save(tmp_path / "result.ep", sync_coop=False)
    saved = Results.git.load(tmp_path / "result.ep", sync_coop=False)
    assert check(saved[0], 90, 40) == (85, 45, "65")
    assert check(saved[1], 40, 90) == (40, 100, "NO TRADE")
    stages = _interview(saved[0], "one")["stages"]
    assert [s["role"] for s in stages] == [
        "buyer",
        "seller",
        "broker",
        "broker",
        "buyer",
    ]
    assert [s["ready"]["sandbox_id"] for s in stages] == ["1", "2", "3", "3", "1"]
    assert stages[1]["files"][0]["state"] == "First snapshot"
    assert stages[-1]["deliveries"] == [
        dict(role="broker", source="clear", path="price.txt", dest="receipt.txt")
    ]


def test_handoff_uses_named_snapshot_not_latest_bytes():
    def answer(w, name, payload):
        if name == "read":
            assert w.files == {"in/old.bin": b"\x00first", "in/new.bin": b"\x00second"}
        else:
            w.files["data.bin"] = b"\x00" + name.encode()
        return "done"

    first = Task("first", "produce", outputs=["data.bin"])
    second = Task("second", "overwrite", outputs=["data.bin"])
    reader = Task(
        "read",
        "read",
        role="reader",
        inputs={"in/old.bin": first.output(), "in/new.bin": second.output()},
    )
    fake = Sandbox(answer)
    Survey([first, second, reader]).by(Model("test")).run(
        agent_runtime=fake.runtime, stop_on_exception=True
    )
    assert len(fake.closed) == 2


def test_invalid_or_skipped_inputs():
    fake = Sandbox(lambda *_: "ok")
    with pytest.raises(ValueError):
        Task("read", "read", role="../review")
    with pytest.raises(ValueError):
        Task("read", "read", inputs={"../data": ["draft", "data"]})
    with pytest.raises(ValueError):
        Task("read", "read", inputs={"data": "draft"})
    with pytest.raises(ValueError):
        Task("write", "write", outputs=["a", "b"]).output()
    q = Task("draft", "write", outputs=["file"])
    r = Task("read", "read", role="editor", inputs={"doc": q.output()})
    with pytest.raises(ValueError, match="earlier declared output"):
        Survey([r, q]).by(Model("test")).run(agent_runtime=fake.runtime)
    assert not fake.started
    survey = Survey([Task("choose", "choose"), q, r])
    survey.add_skip_rule("draft", "{{ choose.answer }} == 'ok'")
    with pytest.raises(ValueError, match="skipped task"):
        survey.by(Model("test")).run(agent_runtime=fake.runtime, stop_on_exception=True)
    assert len(fake.started) == len(fake.closed) == 1
    results = survey.by(Model("test")).run(
        agent_runtime=fake.runtime, print_exceptions=False
    )
    choose, read = _interview(results[0], "test")["stages"]
    assert choose["events"][-1]["event"] == "answered"
    assert read["setup_failed"] and read["role"] == "editor"
    assert [r["status"] for r in results.answer_health()] == [
        "answered",
        "skipped",
        "failed",
    ]


def test_delivery_does_not_overwrite_or_follow_links(tmp_path):
    def deliver(path):
        return subprocess.run(
            [sys.executable, "-IS", "-c", _DELIVER, path, "5"],
            cwd=tmp_path,
            input=b"hello",
            capture_output=True,
        )

    assert deliver("dir/doc").returncode == 0
    assert (tmp_path / "dir/doc").read_bytes() == b"hello"
    assert deliver("dir/doc").returncode != 0
    (tmp_path / "alias").symlink_to(tmp_path / "dir", target_is_directory=True)
    assert deliver("alias/new").returncode != 0
    (tmp_path / "target").symlink_to(tmp_path / "dir/new")
    assert deliver("target").returncode != 0
    assert not (tmp_path / "dir/new").exists()


def test_skipped_role_never_starts_and_active_role_retains_its_context():
    def answer(w, name, prompt):
        assert prompt["role"] == "writer"
        assert "confidential" not in str(prompt)
        return "skip"

    fake = Sandbox(answer)
    survey = Survey(
        [
            Task("draft", "draft", role="writer"),
            Task("review", "review", role="editor"),
            Task("revise", "revise", role="writer"),
        ]
    )
    survey.add_skip_rule("review", "{{ draft.answer }} == 'skip'")
    row = survey.by(Model("test")).run(
        agent_runtime=fake.runtime, stop_on_exception=True
    )[0]
    assert row.answer["review"] is None
    assert len(fake.started) == 1
    assert fake.started[0].questions == ["draft", "revise"]


def test_seed_and_live_collisions_release_all_workspaces():
    def answer(w, name, payload):
        w.files["doc"] = "first"
        return "ok"

    fake = Sandbox(answer)
    draft = Task("draft", "draft", outputs=["doc"])
    read = Task(
        "read", "read", role="reader", inputs={"doc": draft.output()}, outputs=["doc"]
    )
    revise = Task("revise", "revise", inputs={"doc": read.output()})
    with pytest.raises(ValueError, match="Already exists"):
        Survey([draft, read, revise]).by(Model("test")).run(
            agent_runtime=fake.runtime, stop_on_exception=True
        )
    assert len(fake.started) == 2
    assert fake.closed == fake.started[::-1]
    read = Task(
        "read",
        "read",
        role="reader",
        files="buyer_info",
        inputs={"private.txt": draft.output()},
    )
    with pytest.raises(ValueError, match="overwrite"):
        Survey([draft, read]).by(cases()[0]).by(Model("test")).run(
            agent_runtime=fake.runtime, stop_on_exception=True
        )
    assert len(fake.started) == len(fake.closed) == 3
