"""Matrix decisions render as accessible tables on desktop and mobile."""

import os
import socket
import threading
import time

import pytest
from edsl.workflows.live import LiveWorkflow, create_live_app
from edsl.workflows.matrix_presentation import matrix_presentation
from test_matrix_presentation import experiment

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in browser test"
)


@pytest.mark.parametrize("width", [1240, 390])
def test_payoffs_render_in_table_and_choices_still_settle(tmp_path, width):
    playwright = pytest.importorskip("playwright.sync_api")
    uvicorn = pytest.importorskip("uvicorn")
    exp = experiment()
    run = LiveWorkflow(exp, tmp_path / "run", presentation=matrix_presentation(exp))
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
            page = browser.new_page(viewport={"width": width, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f'http://127.0.0.1:{port}/join/{run.tokens["group-1-player-1"]}')
            table = page.get_by_role("table", name="Payoffs: (you, other player)")
            playwright.expect(table).to_be_visible()
            playwright.expect(table.get_by_role("cell")).to_have_text(
                ["(3, 2)", "(0, 0)", "(0, 0)", "(2, 3)"]
            )
            playwright.expect(page.locator(".original-question p")).not_to_be_visible()
            page.screenshot(path=str(tmp_path / "matrix.png"), full_page=True)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.get_by_role("radio", name="Opera", exact=True).check()
            page.get_by_role("button", name="Submit").click()
            other = run.snapshot("group-1-player-2")["items"][0]
            run.submit("group-1-player-2", other["id"], {"action": "Opera"})
            playwright.expect(
                page.get_by_text(
                    "Round 1 results. Your payoff is 3 tokens.", exact=True
                )
            ).to_be_visible()
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()
        if run.process_lock.is_locked:
            run.close()
