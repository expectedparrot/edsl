"""Matrix decisions render as accessible tables on desktop and mobile."""

import os
import socket
import threading
import time

import pytest
from edsl.workflows.live import LiveWorkflow, create_live_app
from edsl.workflows.matrix_presentation import matrix_presentation
from test_matrix_presentation import experiment
from edsl.workflows.templates import load_template

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in browser test"
)


@pytest.mark.parametrize("full_feedback", [False, True])
@pytest.mark.parametrize("width", [1240, 390])
@pytest.mark.parametrize("other_action,payoff", [("Opera", "3"), ("Football", "0")])
def test_payoffs_render_in_table_and_choices_still_settle(
    tmp_path, width, other_action, payoff, full_feedback
):
    playwright = pytest.importorskip("playwright.sync_api")
    uvicorn = pytest.importorskip("uvicorn")
    exp = load_template("battle-of-sexes").expand(
        {"rounds": 2, "full_feedback": full_feedback}
    )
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
            run.submit("group-1-player-2", other["id"], {"action": other_action})
            if full_feedback:
                playwright.expect(page.locator(".outcome")).to_be_visible()
                playwright.expect(page.locator(".outcome-player h3")).to_have_text(
                    ["Opera", other_action]
                )
                playwright.expect(page.locator(".earned strong")).to_have_text(
                    [payoff, "2" if other_action == "Opera" else "0"]
                )
                playwright.expect(
                    page.locator(".outcome-matrix .realized")
                ).to_have_count(1)
                playwright.expect(page.locator(".outcome-explanation")).to_contain_text(
                    "both chose Opera"
                    if other_action == "Opera"
                    else "different events"
                )
            else:
                playwright.expect(
                    page.get_by_role("heading", name="Round 1 complete", exact=True)
                ).to_be_visible()
                playwright.expect(page.locator(".payoff-amount strong")).to_have_text(
                    payoff
                )
            playwright.expect(page.get_by_role("radio")).to_have_count(0)
            playwright.expect(
                page.get_by_role("button", name="Submit", exact=True)
            ).to_have_count(0)
            playwright.expect(
                page.get_by_role("button", name="Continue", exact=True)
            ).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(tmp_path / "feedback.png"), full_page=True)
            # Refresh must not silently acknowledge feedback.
            page.reload()
            playwright.expect(
                page.locator(".outcome" if full_feedback else ".round-result")
            ).to_be_visible()
            own = run.snapshot("group-1-player-1")["items"][0]
            assert own["step"] == "g1-r1-feedback"
            other = run.snapshot("group-1-player-2")["items"][0]
            run.submit("group-1-player-2", other["id"], {"acknowledge": "Continue"})
            page.get_by_role("button", name="Continue", exact=True).click()
            playwright.expect(
                page.get_by_role("table", name="Payoffs: (you, other player)")
            ).to_be_visible()
            assert (
                run.snapshot("group-1-player-1")["items"][0]["step"] == "g1-r2-choose"
            )
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()
        if run.process_lock.is_locked:
            run.close()
