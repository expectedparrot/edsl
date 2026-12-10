"""Fixed-period clocks neither accelerate on early responses nor reset on restart."""

import pytest

from test_deadlines import clock
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.store import SQLiteWorkflowStore
from edsl.workflows.templates import load_template


def task(run, i):
    return run.snapshot(f"group-1-bidder-{i}")["items"][0]


def send(run, i, answers):
    item = task(run, i)
    run.submit(f"group-1-bidder-{i}", item["id"], answers)
    return item


def ready(run):
    for i in range(1, 4):
        send(run, i, {"ready": "Ready"})


@pytest.mark.parametrize(
    "name,decision", [("dutch-auction", "Pass"), ("ascending-auction", "Stay")]
)
def test_early_answers_wait_for_scheduled_next_price(tmp_path, clock, name, decision):
    run = LiveWorkflow(
        load_template(name).expand({"price_seconds": 5, "price_levels": 3}), tmp_path
    )
    try:
        ready(run)
        first = task(run, 1)
        for i in range(1, 4):
            send(run, i, {"decision": decision})
        waiting = run.snapshot("group-1-bidder-1")
        assert not waiting["items"]
        assert waiting["next_release_at"] == "2026-12-07T00:00:05+00:00"
        clock(4.999)
        assert not run.snapshot("group-1-bidder-1")["items"]
        clock(0.001)
        next_task = task(run, 1)
        assert "price-2" in next_task["step"]
        assert next_task["deadline"]["due_at"] == "2026-12-07T00:00:10+00:00"
        assert (
            "Current price: 80 tokens"
            if name == "dutch-auction"
            else "Current price: 20 tokens"
        ) in next_task["questions"][0]["question_text"]
        with pytest.raises(ValueError, match="different content"):
            run.submit(
                "group-1-bidder-1",
                first["id"],
                {"decision": "Buy" if name == "dutch-auction" else "Drop"},
            )
    finally:
        run.close()


def test_dutch_silence_moves_clock_and_rejects_stale_purchase(tmp_path, clock):
    run = LiveWorkflow(
        load_template("dutch-auction").expand({"price_seconds": 5, "price_levels": 3}),
        tmp_path,
    )
    try:
        ready(run)
        old = task(run, 1)
        clock(5)
        assert "price-2" in task(run, 1)["step"]
        assert len(run.store.rows("SELECT * FROM workflow_deadline_actions")) == 3
        with pytest.raises(ValueError, match="different content"):
            run.submit("group-1-bidder-1", old["id"], {"decision": "Buy"})
        send(run, 2, {"decision": "Buy"})
        for i, pay in [(1, 0), (2, 10), (3, 0)]:
            text = task(run, i)["questions"][0]["question_text"]
            assert "Sale price: 80." in text and f"Your payoff is {pay} tokens." in text
    finally:
        run.close()


def test_dutch_restart_catches_up_missed_periods_without_granting_time(tmp_path, clock):
    exp = load_template("dutch-auction").expand({"price_seconds": 5, "price_levels": 3})
    run = LiveWorkflow(exp, tmp_path)
    ready(run)
    run.close()
    clock(16)
    run = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        assert "Winner: None." in task(run, 1)["questions"][0]["question_text"]
        assert len(run.store.rows("SELECT * FROM workflow_deadline_actions")) == 9
        state = run.backends["dutch-g1-r1"].snapshot("group-1/round-1").state["ledger"]
        assert state["closed"] and state["winner"] is None
        deadlines = run.store.rows(
            "SELECT DISTINCT due_at FROM workflow_deadlines ORDER BY due_at"
        )
        assert [r["due_at"] for r in deadlines] == [
            "2026-12-07T00:00:05+00:00",
            "2026-12-07T00:00:10+00:00",
            "2026-12-07T00:00:15+00:00",
        ]
    finally:
        run.close()


def test_ascending_timeout_drops_irreversibly_and_allocates_prior_commitment(
    tmp_path, clock
):
    exp = load_template("ascending-auction").expand(
        {"price_seconds": 5, "price_levels": 3}
    )
    run = LiveWorkflow(exp, tmp_path)
    try:
        ready(run)
        for i in range(1, 4):
            send(run, i, {"decision": "Stay"})
        clock(10)
        # Everyone stays at zero then times out at twenty: the published all-drop
        # tie rule picks the lowest-numbered prior stayer at the accepted zero.
        text = task(run, 1)["questions"][0]["question_text"]
        assert "Winner: Bidder 1." in text and "Sale price: 0." in text
        assert "Your payoff is 120 tokens." in text
        assert len(run.store.rows("SELECT * FROM workflow_deadline_actions")) == 3
        for i in range(1, 4):
            recorded = SQLiteWorkflowStore.read_recorded_item(
                run.root / "workflow.sqlite",
                "experiment",
                f"g1-r1-price-2-bidder-{i}",
                f"group-1-bidder-{i}",
            )
            assert recorded["response_source"] == "timeout"
            assert recorded["answers"] == {"decision": "Drop"}
    finally:
        run.close()


def test_ascending_silent_opening_has_no_sale(tmp_path, clock):
    run = LiveWorkflow(
        load_template("ascending-auction").expand(
            {"price_seconds": 5, "price_levels": 3}
        ),
        tmp_path,
    )
    try:
        ready(run)
        clock(5)
        assert "Winner: None." in task(run, 1)["questions"][0]["question_text"]
        assert len(run.store.rows("SELECT * FROM workflow_deadline_actions")) == 3
    finally:
        run.close()
