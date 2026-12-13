"""A fast worker advances independently; a real browser sees expiry settlement."""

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


def test_independent_work_shared_clock_and_final_score(tmp_path, clock):
    playwright = pytest.importorskip("playwright.sync_api")
    uvicorn = pytest.importorskip("uvicorn")
    runtime = LiveWorkflow(
        load_template("real-effort-piece-rate").expand(
            {"task_count": 2, "duration_seconds": 10}
        ),
        tmp_path / "run",
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_live_app(runtime), log_level="error"))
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
                    f'http://127.0.0.1:{port}/join/{runtime.tokens[f"group-1-worker-{i}"]}'
                )
                page.get_by_role("radio", name="Ready", exact=True).check()
                page.get_by_role("button", name="Submit").click()
            page = pages[0]
            playwright.expect(page.get_by_role("spinbutton")).to_be_visible()
            book = (
                runtime.backends["real-effort-piece-rate-g1-r1"]
                .snapshot("group-1/round-1")
                .state["ledger"]["book"]["1"]
            )
            page.get_by_role("spinbutton").fill(str(sum(book["1"])))
            page.get_by_role("button", name="Submit").click()
            playwright.expect(page.locator("legend")).to_contain_text("Problem 2 of 2.")
            playwright.expect(page.locator("legend")).to_contain_text(
                "Correct so far: 1."
            )
            playwright.expect(pages[1].locator("legend")).to_contain_text(
                "Problem 1 of 2."
            )
            clock(3)
            playwright.expect(page.get_by_role("timer")).to_contain_text("7 seconds")
            page.get_by_role("spinbutton").fill(str(sum(book["2"])))
            page.screenshot(path=str(tmp_path / "effort.png"), full_page=True)
            page.get_by_role("button", name="Submit").click()
            playwright.expect(
                page.get_by_role("heading", name="Waiting for other participants")
            ).to_be_visible()
            clock(7)
            for i, page in enumerate(pages):
                playwright.expect(page.locator("legend")).to_contain_text(
                    "Round 1 complete."
                )
                playwright.expect(page.locator("legend")).to_contain_text(
                    "Your payoffs by block: {'1': " + str(2 if i == 0 else 0) + "}."
                )
            assert (
                len(runtime.store.rows("SELECT * FROM workflow_deadline_actions")) == 6
            )
            assert not errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(15)
        assert not thread.is_alive()
        sock.close()
