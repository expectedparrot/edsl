"""Exercise recorder orchestration without launching an agent or encoder."""

import sys

import pytest

from videos import agent_video


def test_failed_demo_preserves_session(tmp_path, monkeypatch):
    async def fail(prompts, workdir, scratch, args):
        assert workdir == tmp_path.resolve() / "study"
        assert workdir.is_dir()
        (scratch / "sessions.jsonl").write_text('{"session_id":"test"}\n{')
        raise RuntimeError("interrupted")

    prompt = tmp_path / "prompt.txt"
    prompt.write_text("Hello")
    monkeypatch.setattr(agent_video, "record", fail)
    monkeypatch.setattr(sys, "argv", [
        "agent-video", "record", str(prompt), "--demo", str(tmp_path),
        "-o", str(tmp_path / "take.mp4"),
    ])
    with pytest.raises(RuntimeError, match="interrupted"):
        agent_video.main()
    assert (tmp_path / "take.session").read_text().strip() == "test"


@pytest.mark.parametrize("speed,expected", [(2, b"larger"), (1, b"orig")])
def test_compress_respects_speed(tmp_path, monkeypatch, speed, expected):
    source, dest = tmp_path / "in.gif", tmp_path / "out.gif"
    source.write_bytes(b"orig")
    monkeypatch.setattr(agent_video, "make_gif", lambda src, out, args: out.write_bytes(b"larger"))
    monkeypatch.setattr(sys, "argv", [
        "agent-video", "compress", str(source), "--speed", str(speed), "-o", str(dest),
    ])
    agent_video.main()
    assert dest.read_bytes() == expected
