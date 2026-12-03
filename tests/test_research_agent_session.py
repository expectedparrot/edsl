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
