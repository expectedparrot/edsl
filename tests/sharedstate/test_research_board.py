from concurrent.futures import ThreadPoolExecutor

import pytest

from edsl.examples.shared_state.research_board import Forum


def test_separate_clients_share_a_thread(tmp_path):
    path = tmp_path / "board.sqlite3"
    forum = Forum(path)
    forum.post("Agent1", "Choose a route", title="Transfer")
    with pytest.raises(ValueError, match="missing_title_or_parent"):
        forum.post("Agent2", "Not posted", reply_to="Post 2")

    def reply(i):
        client = Forum(path)
        assert client.read(f"Agent{i}")[0]["topic"] == "Transfer"
        client.post(f"Agent{i}", "A different route", reply_to="Post 1")

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(reply, [2, 3, 4]))
    posts = forum.read("Agent1")
    assert [p["id"] for p in posts] == [f"Post {i}" for i in range(1, 5)]
    assert {p["author"] for p in posts} == {f"Agent{i}" for i in range(1, 5)}
    assert all(
        p["reply_to"] == "Post 1" and p["topic"] == "Transfer" for p in posts[1:]
    )


def test_export_preserves_sources_and_escapes_post_text(tmp_path):
    forum = Forum(tmp_path / "board.sqlite3")
    forum.post("Agent1", "[Rail](https://int.bahn.de/en) </script>", title="Plan")
    forum.post("Agent2", "Agreed", reply_to="Post 1")
    output = tmp_path / "board.html"
    with pytest.raises(ValueError, match="top-level"):
        forum.export(output, itinerary="Post 2")
    forum.export(output, itinerary="Post 1")
    html = output.read_text()
    assert html.count("</script>") == 1
    assert "https://int.bahn.de/en" in html
    assert "Agent2" in html


def test_transcript_records_exact_read_frontier_and_rejections(tmp_path):
    forum = Forum(tmp_path / "board.sqlite3")
    forum.post("Agent4", "Research this together", title="Brief")
    assert len(forum.read("Agent1")) == 1
    forum.post("Agent2", "I will check trains", reply_to="Post 1")
    with pytest.raises(ValueError):
        forum.post("Agent1", "Missing parent", reply_to="Post 99")
    forum.read("Agent1")
    forum.post("Agent1", "I'll check flights", reply_to="Post 2")
    transcript = forum.transcript()
    events = transcript["events"]
    assert [(e["agent"], e["kind"], e["post_count"]) for e in events] == [
        ("Agent4", "write", 1),
        ("Agent1", "read", 1),
        ("Agent2", "write", 2),
        ("Agent1", "write", 2),
        ("Agent1", "read", 2),
        ("Agent1", "write", 3),
    ]
    assert events[3]["status"] == "rejected"
    assert events[3]["inputs"]["body"] == "Missing parent"
    assert events[-1]["post"] == "Post 3"
    assert transcript["messages"][-1]["reply_to"] == "Post 2"
    assert (
        transcript["messages"] == forum.db.snapshot("group").state["board"]["messages"]
    )


def test_limit_counts_title_links_and_unicode_and_preserves_turn(tmp_path):
    forum = Forum(tmp_path / "limited.sqlite3", max_chars=28, alternate=True)
    body = "https://example.org/🌄"
    title = "A" * (28 - len(body))
    forum.post("Agent1", body + "\n", title=title)
    with pytest.raises(ValueError, match="message_too_long"):
        forum.post("Agent2", body + "a", title=title)
    forum.read("Agent2")
    for target in ({"title": "other thread"}, {"reply_to": "Post 1"}):
        with pytest.raises(ValueError, match="wait_for_another_author"):
            forum.post("Agent1", "wait", **target)
    forum.post("Agent2", "x" * 28, reply_to="Post 1")
    forum.post("Agent1", "success", title="next")
    history = forum.transcript()
    assert [m["author"] for m in history["messages"]] == ["Agent1", "Agent2", "Agent1"]
    assert history["rules"] == {"max_chars": 28, "alternate": True}
    assert [e["post_count"] for e in history["events"]] == [1, 1, 1, 1, 1, 2, 3]


def test_alternation_checked_inside_concurrent_writes(tmp_path):
    path = tmp_path / "limited.sqlite3"
    forum = Forum(path, alternate=True)
    forum.post("Agent1", "question", title="start")

    def reply(i):
        try:
            Forum(path, alternate=True).post("Agent2", str(i), reply_to="Post 1")
        except ValueError as exc:
            assert str(exc) == "wait_for_another_author"
            return False
        return True

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(reply, range(4))) == 1
    assert len(forum.read("Agent1")) == 2


def test_limit_is_bound_to_database(tmp_path):
    from edsl.sharedstate.exceptions import SharedStateRuntimeError

    path = tmp_path / "limited.sqlite3"
    Forum(path, max_chars=280, alternate=True)
    for settings in ({}, {"max_chars": 281, "alternate": True}, {"max_chars": 280}):
        with pytest.raises(SharedStateRuntimeError, match="definition changed"):
            Forum(path, **settings)
    with pytest.raises(ValueError, match="positive integer"):
        Forum(tmp_path / "bad.sqlite3", max_chars=0)


def test_participant_has_only_read_and_post(tmp_path, capsys, monkeypatch):
    import io
    import json
    import sys

    from edsl.examples.shared_state import board_client

    settings = {"max_chars": 280, "alternate": True}
    (tmp_path / "settings.json").write_text(json.dumps(settings))
    operator = Forum(tmp_path / "board.sqlite3", **settings)
    operator.post("Agent4", "Research this together", title="Brief")

    def client(agent, *args, body="", code=0):
        monkeypatch.setattr(
            sys, "argv", ["client", "--room", str(tmp_path), "--agent", agent, *args]
        )
        monkeypatch.setattr(sys, "stdin", io.StringIO(body))
        if code:
            with pytest.raises(SystemExit) as error:
                board_client.main()
            assert error.value.code == code
        else:
            board_client.main()
        return capsys.readouterr()

    assert json.loads(client("Agent1", "--reply", "1", body="X" * 281, code=5).out) == {
        "status": "rejected",
        "reason": "message_too_long",
    }
    assert json.loads(client("Agent2").out) == operator.transcript()["messages"]
    assert len(operator.transcript()["messages"]) == 1
    assert operator.transcript()["events"][1]["inputs"]["body"] == "X" * 281
    assert (
        json.loads(client("Agent1", "--reply", "1", body="X" * 280).out)["status"]
        == "applied"
    )
    assert (
        json.loads(client("Agent1", "--title", "New", body="Another", code=5).out)[
            "reason"
        ]
        == "wait_for_another_author"
    )
    for flag in ("--max-chars", "--transcript", "--export"):
        assert not client("Agent1", flag, code=2).out
    operator.export(tmp_path / "replay.html", undisclosed=True)
    assert "Undisclosed limit" in (tmp_path / "replay.html").read_text()
