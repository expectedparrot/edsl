import json

from click.testing import CliRunner
import pytest

from edsl import ResearchAgentSession
from edsl.__main__ import app
from edsl.research_agent_sessions.local import SecretsFound, clean

SID = "00000000-0000-4000-8000-000000000009"
HOME = "/Users/janedoe"


def entry(kind, content, **extra):
    return {
        "type": kind,
        "sessionId": SID,
        "timestamp": "2026-01-01T00:00:00Z",
        "cwd": f"{HOME}/study",
        "message": {"role": kind, "content": content},
        **extra,
    }


def use(id, **input):
    return {"type": "tool_use", "id": id, "name": "Bash", "input": input}


def result(id, content, **extra):
    return {"type": "tool_result", "tool_use_id": id, "content": content, **extra}


@pytest.fixture
def transcript(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setattr("pathlib.Path.home", lambda: __import__("pathlib").Path(HOME))
    path = tmp_path / "claude/projects/-Users-janedoe-study" / f"{SID}.jsonl"
    path.parent.mkdir(parents=True)

    def write(*entries):
        path.write_text("\n".join(map(json.dumps, entries)) + '\n{"cut off')
        return path

    return write


def run(*args):
    done = CliRunner().invoke(app, ["research-agent", *map(str, args)])
    return done.exit_code, json.loads(done.output)


def test_capture_keeps_the_conversation_and_cleans_it(transcript, tmp_path):
    path = transcript(
        {"type": "ai-title", "aiTitle": "Bakery survey"},
        entry("user", "Ask jane@example.com <system-reminder>x</system-reminder>"),
        entry("user", "Injected", isMeta=True),
        entry("user", "<command-name>/model</command-name>"),
        entry("assistant", [{"type": "thinking", "thinking": "hidden"}]),
        entry("assistant", [use("a", command=f"ls {HOME}/study"), use("b", command="no")]),
        entry("user", [result("b", "bad", is_error=True)]),
        entry("user", [result("a", [{"type": "text", "text": "\x1b[33mjanedoe\x1b[0m staff"}, {"type": "image"}])]),
        entry("assistant", "subagent", isSidechain=True),
        entry("assistant", [{"type": "text", "text": "Done."}]),
    )
    out = tmp_path / "s.ep"
    code, body = run("capture", path, "-o", out)
    assert code == 0, body
    assert body["data"]["replaced"] == {"home_folder": 1, "email": 1, "username": 1}
    session = ResearchAgentSession.load(out)
    assert session.title == "Bakery survey"
    assert [(m["role"], m["content"]) for m in session.messages] == [
        ("user", "Ask [email]"),
        ("assistant", ""),
        ("assistant", "Done."),
    ]
    first, second = session.tool_calls
    assert first["input"] == {"command": "ls ~/study"}
    assert first["output"] == "[user] staff\n[image]" and not first["is_error"]
    assert second["output"] == "bad" and second["is_error"]
    assert "hidden" not in json.dumps(session.to_dict())


def test_keys_stop_the_capture_unless_masked(transcript, tmp_path):
    key = "sk-ant-" + "a1" * 20
    path = transcript(entry("user", "hi"), entry("assistant", [use("a", command=f"X={key}")]))
    out = tmp_path / "s.ep"
    code, body = run("capture", path, "-o", out)
    assert code != 0 and body["error"]["code"] == "SECRETS_FOUND"
    assert "message 2" in body["error"]["message"] and key not in json.dumps(body)
    assert not out.exists()
    code, body = run("capture", path, "-o", out, "--mask-keys")
    assert code == 0 and body["data"]["replaced"]["key"] == 1
    assert key not in json.dumps(ResearchAgentSession.load(out).to_dict())


@pytest.mark.parametrize(
    "text",
    [
        "EXPECTED_PARROT_API_KEY=Zx81kQpLm20vRt55yWqA",
        '"password": "hunter2hunter2hunter2"',
        "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
        "Authorization: Bearer abcdefghij0123456789xyz",
    ],
)
def test_common_keys_are_found(text):
    with pytest.raises(SecretsFound):
        clean([{"role": "user", "content": text}], home=HOME)


@pytest.mark.parametrize(
    "text",
    [
        "token = get_access_token_from_env()",
        "max_tokens: 1000",
        "git@github.com:org/repo.git",
        "/Users/janedoes/file",
        "the password is on the wall",
    ],
)
def test_ordinary_text_is_left_alone(text):
    message = {"role": "user", "content": text}
    assert clean([message], home=HOME) == ([message], {})


def test_local_lists_sessions(transcript):
    path = transcript(entry("user", "Design a survey"))
    code, body = run("local")
    assert code == 0
    (found,) = body["data"]["sessions"]
    assert found["title"] == "Design a survey" and found["path"] == str(path)


def test_wrong_inputs(tmp_path):
    out = tmp_path / "s.ep"
    assert run("capture", tmp_path / "no.jsonl", "-o", out)[1]["error"]["code"] == "FILE_NOT_FOUND"
    assert run("capture", SID, "-o", out, "--mask-keys")[1]["error"]["code"] == "USAGE_ERROR"


def test_capture_takes_the_files_the_session_worked_on(transcript, tmp_path):
    study = tmp_path / "study"
    (study / "node_modules").mkdir(parents=True)
    made = {
        "survey.md": "# Survey",
        "my notes.txt": "x",
        ".env": "A=1",
        "config.txt": "sk-ant-" + "a1" * 20,
        "node_modules/x.js": "x",
        "unmentioned.md": "x",
        "extra.md": "x",
        "answer_key.md": "x",
        "api_key.txt": "x",
    }
    for name, text in made.items():
        (study / name).write_text(text)
    old = study / "old.md"
    old.write_text("x")
    __import__("os").utime(old, (0, 0))
    outside = tmp_path / "outside.md"
    outside.write_text("x")
    (study / "link.md").symlink_to(outside)
    command = "cat survey.md answer_key.md api_key.txt .env config.txt node_modules/x.js old.md link.md ../outside.md"
    path = transcript(
        entry("user", "hi", cwd=str(study)),
        entry("assistant", [use("a", command=command)], cwd=str(study)),
        entry("assistant", [use("b", file_path=str(study / "my notes.txt"))], cwd=str(study)),
    )
    out = tmp_path / "s.ep"
    code, body = run("capture", path, "-o", out, "--file", study / "extra.md")
    assert code == 0, body
    assert body["data"]["files"] == [
        "answer_key.md", "extra.md", "my notes.txt", "survey.md",
    ]
    assert set(body["data"]["files_left_out"]) == {".env", "api_key.txt", "config.txt"}
    assert ResearchAgentSession.load(out).files["survey.md"] == b"# Survey"
    code, body = run("capture", path, "-o", tmp_path / "n.ep", "--no-files")
    assert body["data"]["files"] == []


def test_capture_mentions_in_both_roles_and_skips_linked_folders(transcript, tmp_path):
    from edsl.research_agent_sessions.local import capture_local

    root = tmp_path / "workspace"
    root.mkdir()
    (root / "draft.md").write_text("draft")
    (root / "reply.md").write_text("reply")
    (tmp_path / "outside.md").write_text("outside")
    (root / "linked").symlink_to(tmp_path, target_is_directory=True)
    path = transcript(
        entry("user", "Read draft.md and linked/outside.md", cwd=str(root)),
        entry("assistant", [{"type": "text", "text": "Saved reply.md."}], cwd=str(root)),
    )
    session, _, _ = capture_local(path)
    assert sorted(session.files) == ["draft.md", "reply.md"]


@pytest.mark.parametrize("home", ["/home/user", "/root", "/home/content", "/home/assistant"])
def test_logins_preserve_message_fields_and_tool_keys(home):
    messages = [
        {"role": "user", "content": "The user has a root user_id"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "call", "name": "Read", "input": {"user": "root", "content": "x"}}
        ]},
    ]
    assert clean(messages, home=home) == (messages, {})
    assert clean([{"content": home + "/study"}], home=home)[0] == [{"content": "~/study"}]
