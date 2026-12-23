"""Trade through the actual UI on desktop and phone, using native state."""

import os
import socket
import threading
import time

import pytest
from edsl.workflows.live import LiveWorkflow, create_live_app
from edsl.workflows.market_presentation import market_presentation
from test_continuous_asset_template import experiment, act, send, person, state

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in browser test"
)


@pytest.mark.parametrize("width", [1240, 390])
def test_market_arrival_acknowledgement_reload_and_transition(tmp_path, width):
    from edsl.workflows.readiness import add_readiness

    playwright = pytest.importorskip("playwright.sync_api")
    uvicorn = pytest.importorskip("uvicorn")
    exp, _ = add_readiness(experiment(period_seconds=180), name="arrival")
    run = LiveWorkflow(exp, tmp_path / "run", presentation=market_presentation(exp))
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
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
            page = browser.new_page(viewport={"width": width, "height": 940})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(
                f"http://127.0.0.1:{sock.getsockname()[1]}/join/{run.tokens[person(1)]}"
            )
            playwright.expect(
                page.get_by_role("button", name="Ready", exact=True)
            ).to_be_visible()
            playwright.expect(page.locator("#metrics")).not_to_be_visible()
            playwright.expect(
                page.get_by_role("heading", name="Order book")
            ).not_to_be_visible()
            page.screenshot(path=str(tmp_path / "arrival.png"), full_page=True)
            page.get_by_role("button", name="Ready", exact=True).click()
            playwright.expect(page.locator("#arrivalCard")).to_contain_text(
                "Your response is recorded"
            )
            page.reload()
            playwright.expect(page.locator("#arrivalCard")).to_contain_text(
                "Waiting for the other participants"
            )
            playwright.expect(
                page.get_by_role("button", name="Ready", exact=True)
            ).to_have_count(0)
            page.screenshot(path=str(tmp_path / "arrival-waiting.png"), full_page=True)
            for i in range(2, 5):
                send(run, i, {"ready": "Ready"})
            playwright.expect(
                page.get_by_role("button", name="I’m ready to trade")
            ).to_be_visible()
            playwright.expect(page.locator("#arrivalCard")).not_to_be_visible()
            playwright.expect(page.locator("#metrics")).to_be_visible()
            page.get_by_role("button", name="I’m ready to trade").click()
            for i in range(2, 5):
                send(run, i, {"ready": "Ready"})
            playwright.expect(
                page.get_by_role("heading", name="Trade 1 unit")
            ).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()
        if run.process_lock.is_locked:
            run.close()


@pytest.mark.parametrize("width", [1240, 390])
def test_market_order_ticket_and_watch(tmp_path, width):
    playwright = pytest.importorskip("playwright.sync_api")
    uvicorn = pytest.importorskip("uvicorn")
    exp = experiment(period_seconds=180, action_limit=10)
    run = LiveWorkflow(exp, tmp_path / "run", presentation=market_presentation(exp))
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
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
            page = browser.new_page(viewport={"width": width, "height": 940})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(
                f"http://127.0.0.1:{sock.getsockname()[1]}/join/{run.tokens[person(1)]}"
            )
            page.get_by_role("button", name="I’m ready to trade").click()
            playwright.expect(
                page.get_by_role("heading", name="Waiting for other traders")
            ).to_be_visible()
            for i in range(2, 5):
                send(run, i, {"ready": "Ready"})
            act(run, 2, "Sell", 40)
            playwright.expect(
                page.get_by_role("heading", name="Trade 1 unit")
            ).to_be_visible()
            page.get_by_role("button", name="Prepare buy at 40").click()
            playwright.expect(page.get_by_role("spinbutton")).to_have_value("40")
            assert len(state(run)["trades"]) == 0
            page.get_by_role("spinbutton").fill("50")
            page.get_by_role("spinbutton").focus()
            page.evaluate("refresh()")
            playwright.expect(page.get_by_role("spinbutton")).to_have_value("50")
            playwright.expect(page.get_by_role("spinbutton")).to_be_focused()
            page.screenshot(path=str(tmp_path / "trading.png"), full_page=True)
            page.get_by_role("button", name="Place buy order").click()
            playwright.expect(page.locator("#notice")).to_contain_text(
                "Traded one unit at 40"
            )
            playwright.expect(page.locator("#metrics")).to_contain_text("60")
            playwright.expect(page.locator("#fillToast")).to_be_visible()
            playwright.expect(page.locator("#fillTitle")).to_have_text(
                "Bought 1 unit at 40 tokens"
            )
            playwright.expect(page.locator("#fillDetail")).to_contain_text(
                "Trading cash -40"
            )
            page.screenshot(path=str(tmp_path / "buy-confirmation.png"), full_page=True)
            page.get_by_role("button", name="Dismiss trade confirmation").click()
            playwright.expect(page.locator("#fillToast")).not_to_be_visible()
            playwright.expect(page.locator("#receipts")).to_contain_text(
                "Bought 1 unit at 40 tokens"
            )
            page.get_by_role("spinbutton").fill("20")
            page.get_by_role("button", name="Place buy order").click()
            playwright.expect(
                page.get_by_role("button", name="Cancel open order")
            ).to_be_visible()
            page.reload()
            playwright.expect(
                page.get_by_role("button", name="Place buy order")
            ).to_be_disabled()
            page.get_by_role("button", name="Cancel open order").click()
            playwright.expect(page.get_by_role("spinbutton")).to_be_enabled()
            page.get_by_role("button", name="Sell", exact=True).click()
            page.get_by_role("spinbutton").fill("70")
            page.get_by_role("button", name="Place sell order").click()
            playwright.expect(
                page.get_by_role("button", name="Cancel open order")
            ).to_be_visible()
            act(run, 3, "Buy", 80)
            playwright.expect(page.locator("#metrics")).to_contain_text("130")
            playwright.expect(page.locator("#notice")).to_contain_text("Trade update")
            playwright.expect(page.locator("#fillTitle")).to_have_text(
                "Sold 1 unit at 70 tokens"
            )
            playwright.expect(page.locator("#fillDetail")).to_contain_text(
                "Trading cash +70"
            )
            page.screenshot(
                path=str(tmp_path / "sell-confirmation.png"), full_page=True
            )
            page.get_by_role("button", name="Dismiss trade confirmation").click()
            page.get_by_role("button", name="End my trading for this period").click()
            page.get_by_role("button", name="Keep trading").click()
            playwright.expect(page.get_by_role("dialog")).not_to_be_visible()
            page.get_by_role("button", name="End my trading for this period").click()
            page.get_by_role("button", name="End my trading", exact=True).click()
            playwright.expect(
                page.get_by_role("heading", name="You have finished trading")
            ).to_be_visible()
            act(run, 4, "Sell", 30)
            playwright.expect(
                page.get_by_role("table", name="Open sell orders")
            ).to_contain_text("30")
            page.screenshot(path=str(tmp_path / "watching.png"), full_page=True)
            for i in range(2, 5):
                act(run, i, "Finish")
            playwright.expect(
                page.get_by_role("heading", name="Period 1 complete")
            ).to_be_visible()
            page.screenshot(path=str(tmp_path / "settled.png"), full_page=True)
            playwright.expect(
                page.locator("#fillToast")
            ).not_to_be_visible()  # dividend is not a trade
            playwright.expect(page.locator("#receipts .receipt-row")).to_have_count(
                1
            )  # tab was reloaded after buy
            page.get_by_role("button", name="Continue to next period").click()
            for i in range(2, 5):
                send(run, i, {"acknowledge": "Continue"})
            playwright.expect(
                page.get_by_role("heading", name="Period 2 of 2")
            ).to_be_visible()
            playwright.expect(
                page.get_by_role("button", name="I’m ready to trade")
            ).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()
        if run.process_lock.is_locked:
            run.close()
