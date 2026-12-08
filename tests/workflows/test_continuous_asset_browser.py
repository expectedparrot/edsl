"""Four browsers trade, resell, time out and carry portfolios into a new period."""

import os
import socket
import threading
import time

import pytest

from test_deadlines import clock
from test_continuous_asset_template import experiment, state
from edsl.workflows.live import LiveWorkflow, create_live_app

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in Playwright test"
)


def test_resale_dividends_and_portfolios_in_four_browsers(tmp_path, clock):
    playwright = pytest.importorskip("playwright.sync_api")
    uvicorn = pytest.importorskip("uvicorn")
    run = LiveWorkflow(experiment(action_limit=6), tmp_path / "run")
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
            pages = [browser.new_context().new_page() for _ in range(4)]
            errors = []
            for i, page in enumerate(pages, 1):
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(
                    f'http://127.0.0.1:{port}/join/{run.tokens[f"group-1-trader-{i}"]}'
                )
                page.get_by_role("radio", name="Ready", exact=True).check()
                page.get_by_role("button", name="Submit").click()

            def act(page, action, price):
                page.get_by_role("radio", name=action, exact=True).check()
                page.get_by_role("spinbutton").fill(str(price))
                page.get_by_role("button", name="Submit").click()

            act(pages[1], "Sell", 40)
            playwright.expect(pages[0].locator("#observation-text")).to_contain_text(
                "O1 at 40"
            )
            act(pages[0], "Buy", 50)
            playwright.expect(pages[0].locator("#observation-text")).to_contain_text(
                "Your units: 2"
            )
            act(pages[0], "Sell", 70)
            playwright.expect(pages[2].locator("#observation-text")).to_contain_text(
                "O3 at 70"
            )
            act(pages[2], "Buy", 80)
            playwright.expect(pages[3].locator("#observation-text")).to_contain_text(
                "Trade prices this period: [40, 70]"
            )
            pages[3].get_by_role("radio", name="Buy", exact=True).check()
            pages[3].get_by_role("spinbutton").fill("90")
            pages[3].screenshot(
                path=str(tmp_path / "asset-trading.png"), full_page=True
            )
            clock(10)
            for page in pages:
                playwright.expect(
                    page.get_by_role("radio", name="Continue", exact=True)
                ).to_be_visible()
                page.get_by_role("radio", name="Continue", exact=True).check()
                page.get_by_role("button", name="Submit").click()
            for page in pages:
                page.get_by_role("radio", name="Ready", exact=True).check()
                page.get_by_role("button", name="Submit").click()
            playwright.expect(pages[2].locator("#observation-text")).to_contain_text(
                "Your cash: 50. Your units: 2"
            )
            playwright.expect(pages[2].locator("#observation-text")).to_contain_text(
                "Expected remaining dividends per unit: 10"
            )
            act(pages[2], "Sell", 25)
            playwright.expect(pages[1].locator("#observation-text")).to_contain_text(
                "O1 at 25"
            )
            act(pages[1], "Buy", 30)
            playwright.expect(pages[3].locator("#observation-text")).to_contain_text(
                "Trade prices this period: [25]"
            )
            clock(10)
            for page in pages:
                playwright.expect(
                    page.get_by_role("radio", name="Continue", exact=True)
                ).to_be_visible()
                playwright.expect(page.locator("body")).to_contain_text(
                    "The asset has expired"
                )
            market = state(run)
            assert sum(a["cash"] for a in market["accounts"].values()) == 480
            assert sum(a["inventory"] for a in market["accounts"].values()) == 4
            assert [h["trade_prices"] for h in market["history"]] == [[40, 70], [25]]
            assert not errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(15)
        assert not thread.is_alive()
        sock.close()
