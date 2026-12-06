"""Antigravity native forms use exact EDSL option labels and CLI validation."""

import json
import pytest
from edsl.harnesses.antigravity.adapter import Adapter
from edsl.harnesses.antigravity.configure import configure
from tests.test_codex_user_input_adapter import bridge as codex_bridge, run, accepted


@pytest.fixture
def bridge(codex_bridge):
    old, work = codex_bridge
    return Adapter(old.ep, old.root, work, old.session_id, old.run_cli), work


def complete():
    return [
        accepted(answer="Bread, cakes"),
        accepted(answer=["Bread, cakes", "Service"]),
        accepted(answer="café\nDemo only"),
        accepted(action="Submit answers"),
    ]


def test_native_array_and_single_submit(bridge):
    result, calls = run(bridge, complete())
    assert result["status"] == "complete"
    assert len(calls) == 4
    assert all("navigation" not in schema["properties"] for _, schema in calls)
    assert calls[1][1]["properties"]["answer"]["type"] == "array"
    assert calls[1][1]["properties"]["answer"]["items"]["enum"] == [
        "Bread, cakes",
        "Service",
    ]
    saved = json.loads((bridge[1] / "answers.json").read_text())
    assert saved["answers"] == {
        "goal": "Bread, cakes",
        "topics": ["Bread, cakes", "Service"],
        "notes": "café\nDemo only",
    }


@pytest.mark.parametrize(
    "value", [[], ["unknown"], ["Bread, cakes", "Bread, cakes"], "Service"]
)
def test_checkbox_validation_repeats(bridge, value):
    replies = complete()
    replies.insert(1, accepted(answer=value))
    result, calls = run(bridge, replies)
    assert result["status"] == "complete"
    assert "Please provide a valid answer" in calls[2][0]


def test_skip_and_pause_resume(bridge):
    result, _ = run(
        bridge,
        [
            accepted(answer="Service"),
            {"action": "cancel"},
            accepted(action="Pause for later"),
        ],
    )
    assert result["status"] == "paused"
    old, work = bridge
    restarted = Adapter(old.ep, old.root, work, old.session_id, old.run_cli)
    result, _ = run(
        (restarted, work),
        [
            {"action": "cancel"},
            accepted(action="Skip this question"),
            accepted(answer=""),
            accepted(action="Submit answers"),
        ],
        False,
    )
    assert result["user_survey_response"]["skipped"] == ["topics"]
    assert result["user_survey_response"]["answers"] == {"goal": "Service", "notes": ""}


def test_cancel_requires_confirmation(bridge):
    result, _ = run(
        bridge,
        [
            {"action": "cancel"},
            accepted(action="Cancel survey"),
            accepted(action="Cancel survey"),
        ],
    )
    assert result["user_survey_response"]["status"] == "cancelled"
    assert result["user_survey_response"]["answers"] == {}


def test_workspace_config_preserves_other_servers_and_is_idempotent(tmp_path):
    directory = tmp_path / ".agents"
    directory.mkdir()
    path = directory / "mcp_config.json"
    other = {"command": "other-server", "args": ["with spaces"]}
    path.write_text(json.dumps({"mcpServers": {"other": other}, "custom": True}))
    kwargs = dict(
        ep="/path with spaces/ep",
        workspace=tmp_path,
        state_root=tmp_path / "state",
        python="/test/python",
    )
    assert configure(**kwargs) == path
    before = path.read_bytes()
    configure(**kwargs)
    assert path.read_bytes() == before
    data = json.loads(path.read_text())
    assert data["custom"] is True
    assert data["mcpServers"]["other"] == other
    ours = data["mcpServers"]["edsl_user_input"]
    assert ours["command"] == "/test/python"
    assert "/path with spaces/ep" in ours["args"]
    assert ours["tools"]["ask_user_survey"] == {"eager": True, "background": "off"}


def test_workspace_config_does_not_replace_existing_entry(tmp_path):
    path = tmp_path / ".agents/mcp_config.json"
    path.parent.mkdir()
    path.write_text(
        json.dumps({"mcpServers": {"edsl_user_input": {"command": "existing"}}})
    )
    before = path.read_bytes()
    with pytest.raises(ValueError, match="different configuration"):
        configure("/ep", tmp_path, tmp_path / "state")
    assert path.read_bytes() == before
