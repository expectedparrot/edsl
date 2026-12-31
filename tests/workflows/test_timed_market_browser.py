"""The live quote panel and timer preserve drafts until closing withdraws them."""

import os
import socket
import threading
import time

import pytest

from test_deadlines import clock
from test_continuous_market_template import state
from edsl.workflows.live import LiveWorkflow, create_live_app
from edsl.workflows.templates import load_template
from edsl.workflows.store import SQLiteWorkflowStore

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in Playwright test"
)


def test_timed_closing_preserves_trade_and_discards_unsubmitted_order(tmp_path, clock):
    playwright = pytest.importorskip("playwright.sync_api")
    uvicorn = pytest.importorskip("uvicorn")
    run = LiveWorkflow(
        load_template("continuous-double-auction").expand({"duration_seconds": 10}),
        tmp_path / "run",
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(create_live_app(run), loop="asyncio", log_level="error")
    )
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        until = time.monotonic() + 10
        while not server.started and time.monotonic() < until:
            time.sleep(0.01)
        assert server.started
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch()
            pages = [browser.new_context().new_page() for _ in range(4)]
            errors = []
            for i, page in enumerate(pages, 1):
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(
                    f"http://127.0.0.1:{port}/join/{run.tokens[f'group-1-player-{i}']}"
                )
                page.get_by_role("radio", name="Ready", exact=True).check()
                page.get_by_role("button", name="Submit").click()

            def post(page, price):
                page.get_by_role("radio", name="Post", exact=True).check()
                page.get_by_role("spinbutton").fill(str(price))
                page.get_by_role("button", name="Submit").click()

            post(pages[2], 40)
            playwright.expect(pages[0].locator("#observation-text")).to_contain_text(
                "O1 at 40"
            )
            post(pages[0], 50)
            playwright.expect(pages[3].locator("#observation-text")).to_contain_text(
                "Trade prices: [40]"
            )
            post(pages[1], 20)
            playwright.expect(pages[3].locator("#observation-text")).to_contain_text(
                "at 20"
            )
            pages[3].get_by_role("radio", name="Post", exact=True).check()
            pages[3].get_by_role("spinbutton").fill("10")
            pages[3].get_by_role("spinbutton").focus()
            clock(3)
            playwright.expect(pages[3].get_by_role("timer")).to_contain_text(
                "7 seconds"
            )
            playwright.expect(pages[3].get_by_role("spinbutton")).to_have_value("10")
            playwright.expect(pages[3].get_by_role("spinbutton")).to_be_focused()
            pages[3].screenshot(path=str(tmp_path / "timed-market.png"), full_page=True)
            clock(7)
            for page in pages:
                playwright.expect(
                    page.get_by_role("button", name="Continue", exact=True)
                ).to_be_visible()
                assert page.get_by_role("spinbutton").count() == 0
            market = state(run)
            assert len(market["trades"]) == 1 and market["trades"][0]["price"] == 40
            assert all(o["status"] != "open" for o in market["orders"])
            assert sum(a["cash"] for a in market["accounts"].values()) == 400
            saved = SQLiteWorkflowStore.read_recorded_item(
                run.root / "workflow.sqlite",
                "experiment",
                "g1-r1-player-4-action-1",
                "group-1-player-4",
            )
            assert (
                saved["response_source"] == "timeout"
                and saved["answers"]["action"] == "Finish"
            )
            assert not errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(15)
        assert not thread.is_alive()
        sock.close()
