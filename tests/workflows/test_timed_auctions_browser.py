"""Clock auctions wait for absolute release and withdraw expired browser forms."""

import os
import socket
import threading
import time

import pytest

from test_deadlines import clock
from edsl.workflows.live import LiveWorkflow, create_live_app
from edsl.workflows.templates import load_template

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in Playwright test"
)


@pytest.mark.parametrize(
    "name,decision", [("dutch-auction", "Pass"), ("ascending-auction", "Stay")]
)
def test_fixed_period_wait_and_expired_forms(tmp_path, clock, name, decision):
    playwright = pytest.importorskip("playwright.sync_api")
    uvicorn = pytest.importorskip("uvicorn")
    run = LiveWorkflow(
        load_template(name).expand({"price_seconds": 5, "price_levels": 3}),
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
            pages = [browser.new_context().new_page() for _ in range(3)]
            errors = []
            for i, page in enumerate(pages, 1):
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(
                    f'http://127.0.0.1:{port}/join/{run.tokens[f"group-1-bidder-{i}"]}'
                )
                page.get_by_role("radio", name="Ready", exact=True).check()
                page.get_by_role("button", name="Submit").click()
            for page in pages:
                page.get_by_role("radio", name=decision, exact=True).check()
                page.get_by_role("button", name="Submit").click()
            for page in pages:
                playwright.expect(
                    page.get_by_role("heading", name="Waiting for the next period")
                ).to_be_visible()
                playwright.expect(page.get_by_role("timer")).to_contain_text(
                    "Next task in:"
                )
                assert page.get_by_role("radio").count() == 0
            pages[0].screenshot(path=str(tmp_path / "waiting.png"), full_page=True)
            clock(5)
            for page in pages:
                playwright.expect(page.locator("legend")).to_contain_text(
                    "Current price: "
                    + ("80" if name == "dutch-auction" else "20")
                    + " tokens"
                )
            if name == "dutch-auction":
                pages[1].get_by_role("radio", name="Buy", exact=True).check()
                pages[1].get_by_role("button", name="Submit").click()
                winner = "Bidder 2"
                price = 80
            else:
                clock(5)
                winner = "Bidder 1"
                price = 0
            for page in pages:
                playwright.expect(page.locator("legend")).to_contain_text(
                    f"Winner: {winner}. Sale price: {price}."
                )
                playwright.expect(
                    page.get_by_role("button", name="Continue", exact=True)
                ).to_be_visible()
            assert not errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(15)
        assert not thread.is_alive()
        sock.close()
