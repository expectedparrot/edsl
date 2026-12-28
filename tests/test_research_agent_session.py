import base64
import io
import json
import zipfile

import pytest
import requests
from click.testing import CliRunner

from edsl import FileTree, ResearchAgentSession
from edsl.__main__ import app
from edsl.cli_commands import research_agent
from edsl.coop.utils import ObjectRegistry


def test_capture_and_open(tmp_path, monkeypatch):
    session = ResearchAgentSession.example()
    path = tmp_path / "session.ep"
    binary = b"\x00\xff\x80"
    message = "<script>private text</script>"
    messages = [
        {"role": "assistant", "content": message, "metadata": {"internal": "omit"}}
    ]
    listing = [
        {"path": "images/p.png", "is_dir": False, "size": len(binary)},
        {"path": "empty", "is_dir": True, "size": 0},
    ]
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("chat_history.md", message + "\r\n")
        z.writestr("images/p.png", binary)

    class Service:
        def research_agent_get(self, endpoint, **kwargs):
            response = requests.Response()
            response.status_code = 200
            if endpoint.endswith("download-zip"):
                response.raw = io.BytesIO(archive.getvalue())
            else:
                data = (
                    {
                        "title": session.title,
                        "history": messages,
                        "events": ["diagnostic"],
                    }
                    if endpoint.endswith("history")
                    else {"files": listing}
                )
                response._content = json.dumps(data).encode()
            return response

    monkeypatch.setattr(research_agent, "_coop_client", Service)
    runner = CliRunner()

    def cli(*args):
        result = runner.invoke(app, list(map(str, args)))
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]

    capture = ("research-agent", "capture", session.session_id, "-o", path)
    cli(*capture)
    snapshot = ResearchAgentSession.load(path)
    assert snapshot.messages == [{"role": "assistant", "content": message}]
    assert snapshot.files["images/p.png"] == binary
    assert "empty" in snapshot.files.directories
    assert snapshot.transcript.endswith("\r\n")
    assert (
        ObjectRegistry.get_object_type_by_edsl_class(snapshot)
        == "research_agent_session"
    )
    assert (
        ResearchAgentSession.from_dict(snapshot.to_dict()).to_dict()
        == snapshot.to_dict()
    )
    assert cli("inspect", path)["message_count"] == 1
    assert cli("validate", "--file", path)["valid"]
    messages.append({"role": "user", "content": "Thanks"})
    cli(*capture)
    assert len(ResearchAgentSession.load(path).messages) == 2
    reader = tmp_path / "reader.html"
    cli("open", path, "--ref", "HEAD~1", "--no-browser", "-o", reader)
    html = reader.read_text()
    assert "Transcript (1)" in html and "&lt;script&gt;" in html
    assert message not in html and "diagnostic" not in html
    assert base64.b64encode(binary).decode() in html
    existing = path.read_bytes()
    session.session_id = "00000000-0000-4000-8000-000000000002"
    with pytest.raises(ValueError, match="different session"):
        session.git.save(path)
    assert path.read_bytes() == existing


def test_changes_during_capture_do_not_replace_package(tmp_path, monkeypatch):
    session = ResearchAgentSession.example()
    path = tmp_path / "saved.ep"
    session.git.save(path)
    before = path.read_bytes()
    monkeypatch.setattr(research_agent, "_coop_client", object)
    monkeypatch.setattr(research_agent, "_pull_files", lambda *args: None)
    snapshots = iter([("Title", []), ("Title", [{"role": "user", "content": "new"}])])
    monkeypatch.setattr(
        research_agent, "_capture_history", lambda *args: next(snapshots)
    )
    monkeypatch.setattr(research_agent, "_get_json", lambda *args: {"files": []})
    result = CliRunner().invoke(
        app, ["research-agent", "capture", session.session_id, "-o", str(path)]
    )
    assert json.loads(result.output)["error"]["code"] == "SESSION_CHANGED"
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "ignored", ["session.json", "chat_history.md", "manifest.json", "*"]
)
def test_snapshot_round_trips_despite_global_git_ignore(tmp_path, monkeypatch, ignored):
    import subprocess

    excludes = tmp_path / "global-ignore"
    excludes.write_text(ignored + "\n", encoding="utf-8")
    config = tmp_path / "gitconfig"
    config.write_text(f"[core]\n\texcludesFile = {json.dumps(str(excludes))}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    session = ResearchAgentSession.example()
    package = tmp_path / "saved.ep"
    session.git.save(package, sync_coop=False)
    first = session.to_dict()
    assert ResearchAgentSession.git.load(package, sync_coop=False).to_dict() == first
    tracked = subprocess.check_output(
        ["git", "-C", str(session.git.worktree_path), "ls-tree", "--name-only", "HEAD"],
        text=True,
    ).splitlines()
    assert {"manifest.json", "session.json", "chat_history.md", ".gitattributes"} <= set(tracked)

    session.transcript += "\nA later decision.\n"
    session.git.save(package, sync_coop=False)
    assert ResearchAgentSession.git.load(package, sync_coop=False).to_dict() == session.to_dict()
    assert ResearchAgentSession.git.load(package, ref="HEAD~1", sync_coop=False).to_dict() == first


def test_snapshot_keeps_original_transcript_with_autocrlf(tmp_path, monkeypatch):
    config = tmp_path / "gitconfig"
    config.write_text("[core]\n\tautocrlf = true\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    session = ResearchAgentSession.example()
    session.transcript = "# Décisions\r\n\r\nOriginal Markdown.\r\n"
    package = tmp_path / "saved.ep"
    session.git.save(package, sync_coop=False)
    original = session.transcript.encode("utf-8")
    assert ResearchAgentSession.git.load(package, sync_coop=False).transcript.encode("utf-8") == original

    session.transcript += "A second decision.\r\n"
    session.git.save(package, sync_coop=False)
    assert ResearchAgentSession.git.load(package, sync_coop=False).transcript == session.transcript
    assert ResearchAgentSession.git.load(package, ref="HEAD~1", sync_coop=False).transcript.encode("utf-8") == original


def session_with_tools():
    data = ResearchAgentSession.example().to_dict()
    data["messages"] += [
        {
            "role": "assistant",
            "content": "Checking.",
            "tool_calls": [
                {"id": "t1", "name": "Bash", "input": {"command": "ep check <s>"},
                 "output": "<b>missing</b>", "is_error": True, "internal": "omit"},
                {"name": "Read", "input": {"path": "a.md", "lines": [1, 2]}},
            ],
        },
        {"role": "assistant", "content": "", "tool_calls": [{"name": "Bash", "output": "ok"}]},
    ]
    return ResearchAgentSession.from_dict(data)


def test_tool_calls_round_trip(tmp_path):
    session = session_with_tools()
    assert session.messages[1]["tool_calls"] == [
        {"id": "t1", "name": "Bash", "input": {"command": "ep check <s>"},
         "output": "<b>missing</b>", "is_error": True},
        {"name": "Read", "input": {"path": "a.md", "lines": [1, 2]}, "output": None, "is_error": False},
    ]
    path = tmp_path / "saved.ep"
    session.git.save(path, sync_coop=False)
    loaded = ResearchAgentSession.git.load(path, sync_coop=False)
    assert loaded.to_dict() == session.to_dict()
    assert eval(session.code()).to_dict() == session.to_dict()
    data = json.loads(CliRunner().invoke(app, ["inspect", str(path)]).output)["data"]
    assert (data["tool_call_count"], data["tool_error_count"]) == (3, 1)


@pytest.mark.parametrize("embedded", [False, True])
def test_reader_shows_tool_calls_safely(embedded):
    html = session_with_tools().to_html(embedded=embedded)
    assert ("ep-preview-theme" in html) == embedded
    assert "3 tool calls, 1 failed" in html
    assert "ep check &lt;s&gt;" in html and "&lt;b&gt;missing&lt;/b&gt;" in html
    assert "<b>missing" not in html
    assert "tool calls" not in ResearchAgentSession.example().to_html(embedded=embedded)


def test_copies_do_not_share_tool_calls():
    session = session_with_tools()
    session.to_dict()["messages"][1]["tool_calls"][0]["input"]["command"] = "changed"
    assert session.tool_calls[0]["input"] == {"command": "ep check <s>"}
    plain = session.without_tool_calls()
    assert plain.tool_calls == []
    assert [m["content"] for m in plain.messages] == ["Review the survey.", "Checking."]
    assert len(session.tool_calls) == 3


def test_sessions_without_tool_calls_are_unchanged():
    message = {"role": "user", "content": "Hi", "tool_calls": []}
    data = {**ResearchAgentSession.example().to_dict(), "messages": [message]}
    assert ResearchAgentSession.from_dict(data).messages == [{"role": "user", "content": "Hi"}]


@pytest.mark.parametrize("calls", [
    {"name": "Bash"}, ["Bash"], [{}], [{"name": "Bash", "input": "ls"}],
    [{"name": "Bash", "output": ["text"]}], [{"name": "Bash", "is_error": "no"}],
    [{"name": "Bash", "input": {"n": float("nan")}}], [{"name": "Bash", "id": 1}],
])
def test_bad_tool_calls_are_rejected(calls):
    data = ResearchAgentSession.example().to_dict()
    data["messages"][0]["tool_calls"] = calls
    with pytest.raises(ValueError):
        ResearchAgentSession.from_dict(data)
