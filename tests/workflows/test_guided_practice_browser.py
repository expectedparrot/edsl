"""Desktop and mobile walkthroughs exercise the actual JavaScript and native state."""

import os
import socket
import threading
import time

import pytest

from edsl.workflows.live import LiveWorkflow, create_live_app
from edsl.workflows.practice import load_tutorial
from test_guided_practice import market

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in Playwright test"
)


@pytest.mark.parametrize("width", [1240, 390])
def test_interactive_training_keeps_drafts_and_requires_understanding(tmp_path, width):
    playwright = pytest.importorskip("playwright.sync_api")
    uvicorn = pytest.importorskip("uvicorn")
    run = LiveWorkflow(
        load_tutorial("asset-market", return_url="http://127.0.0.1:8768/"),
        tmp_path / "run",
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_live_app(run), log_level="error"))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        until = time.monotonic() + 10
        while not server.started and time.monotonic() < until:
            time.sleep(0.01)
        assert server.started
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": width, "height": 940})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f'http://127.0.0.1:{port}/join/{run.tokens["learner"]}')
            page.get_by_role("button", name="Start practice").click()
            playwright.expect(
                page.get_by_role("heading", name="Buy your first asset.")
            ).to_be_visible()
            playwright.expect(
                page.get_by_role("table", name="Open sell orders")
            ).to_contain_text("40")
            page.get_by_role("radio", name="Buy", exact=True).check()
            page.get_by_role("spinbutton").fill("35")
            page.get_by_role("button", name="Place practice order").click()
            playwright.expect(page.get_by_role("alert")).to_contain_text("limit of 50")
            assert len(market(run)["trades"]) == 0
            page.get_by_role("spinbutton").fill("50")
            page.get_by_role("spinbutton").focus()
            # Force an ordinary background refresh while an answer is being edited.
            page.evaluate("refresh()")
            playwright.expect(page.get_by_role("spinbutton")).to_have_value("50")
            playwright.expect(page.get_by_role("spinbutton")).to_be_focused()
            page.screenshot(path=str(tmp_path / "buy.png"), full_page=True)
            page.get_by_role("button", name="Place practice order").click()
            assert not errors, errors
            playwright.expect(
                page.get_by_role("heading", name="An order can wait.")
            ).to_be_visible()
            playwright.expect(page.locator("#metrics")).to_contain_text("460")
            page.get_by_role("radio", name="Buy", exact=True).check()
            page.get_by_role("spinbutton").fill("20")
            page.get_by_role("button", name="Post bid").click()
            playwright.expect(
                page.get_by_role("heading", name="Cancel an unfilled order.")
            ).to_be_visible()
            page.reload()
            playwright.expect(
                page.get_by_role("heading", name="Cancel an unfilled order.")
            ).to_be_visible()
            playwright.expect(
                page.get_by_role("table", name="Open buy orders")
            ).to_contain_text("20")
            page.screenshot(path=str(tmp_path / "cancel.png"), full_page=True)
            page.get_by_role("radio", name="Cancel", exact=True).check()
            page.get_by_role("button", name="Cancel the open order").click()
            playwright.expect(
                page.get_by_role("heading", name="Sell an asset back.")
            ).to_be_visible()
            page.get_by_role("radio", name="Sell", exact=True).check()
            page.get_by_role("spinbutton").fill("70")
            page.get_by_role("button", name="Post ask").click()
            playwright.expect(
                page.get_by_role("heading", name="Finish means stop trading.")
            ).to_be_visible()
            playwright.expect(page.locator("#metrics")).to_contain_text("530")
            page.get_by_role("radio", name="Finish", exact=True).check()
            page.get_by_role(
                "button", name="Finish this practice period", exact=True
            ).click()
            playwright.expect(
                page.get_by_text("Finish is irreversible", exact=False)
            ).to_be_visible()
            page.get_by_role("button", name="Keep practicing").click()
            assert market(run)["done"]["Trader 1"] is False
            page.get_by_role(
                "button", name="Finish this practice period", exact=True
            ).click()
            page.get_by_role(
                "button", name="Yes, finish this practice period", exact=True
            ).click()
            playwright.expect(
                page.get_by_role("heading", name="Holdings earn dividends.")
            ).to_be_visible()
            playwright.expect(page.locator("#metrics")).to_contain_text("560")
            page.get_by_role("spinbutton").fill("30")
            page.get_by_role("button", name="Check my answer").click()
            playwright.expect(
                page.get_by_role("heading", name="Two checks, then you’re ready.")
            ).to_be_visible()
            page.get_by_role("radio", name="50 tokens", exact=True).check()
            page.get_by_role(
                "radio", name="Ends my trading for this period", exact=True
            ).check()
            page.get_by_role("button", name="Complete practice").click()
            playwright.expect(page.get_by_role("alert")).to_contain_text(
                "older resting order"
            )
            assert run.store.instance_status(run.instance_id) == "running"
            page.get_by_role("radio", name="40 tokens", exact=True).check()
            page.get_by_role("button", name="Complete practice").click()
            playwright.expect(
                page.get_by_role("heading", name="You’re ready to trade.")
            ).to_be_visible()
            playwright.expect(
                page.get_by_role("link", name="Return to your market")
            ).to_have_attribute("href", "http://127.0.0.1:8768/")
            page.reload()
            playwright.expect(
                page.get_by_role("heading", name="You’re ready to trade.")
            ).to_be_visible()
            page.screenshot(path=str(tmp_path / "completed.png"), full_page=True)
            assert page.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            )
            assert not errors
            assert run.store.instance_status(run.instance_id) == "completed"
            browser.close()
    finally:
        server.should_exit = True
        thread.join(15)
        assert not thread.is_alive()
        sock.close()
