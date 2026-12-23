"""Slow and stale responses must not starve the market or undo accepted actions."""

import os

import pytest
from test_continuous_asset_template import experiment, person, send

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.market_html import MARKET_HTML
from edsl.workflows.market_presentation import market_presentation

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in browser test"
)


def test_slow_market_reads_are_coalesced_and_cannot_undo_submission(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    exp = experiment(period_seconds=180)
    run = LiveWorkflow(exp, tmp_path / "run", presentation=market_presentation(exp))
    try:
        ready = run.snapshot(person(1))
        send(run, 1, {"ready": "Ready"})
        waiting = run.snapshot(person(1))
        for i in range(2, 5):
            send(run, i, {"ready": "Ready"})
        trading = run.snapshot(person(1))
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route(
                "**/*",
                lambda route: route.fulfill(
                    status=200, content_type="text/html", body=MARKET_HTML
                ),
            )
            page.add_init_script("""
                window.reads = []; window.readCount = 0; window.pending = 0;
                window.peakPending = 0; window.ticks = 0;
                setInterval(() => window.ticks++, 1000);
                window.fetch = async (path, options={}) => {
                    if (options.method === 'POST') {
                        return Response.json(window.accepted);
                    }
                    window.readCount++; window.pending++;
                    window.peakPending = Math.max(window.peakPending, window.pending);
                    try {
                        const data = await new Promise((resolve, reject) => {
                            window.reads.push({resolve, reject});
                        });
                        return Response.json(data);
                    } finally { window.pending--; }
                };
            """)
            page.goto("http://market.invalid/")
            # Hold the first response across several polling intervals. A newer
            # request must not repeatedly invalidate an otherwise usable reply.
            page.wait_for_function("window.ticks >= 3")
            assert page.evaluate("window.readCount") == 1
            page.evaluate("data => window.reads.shift().resolve(data)", ready)
            playwright.expect(page.locator("#ready")).to_be_enabled()
            timeout_notice = page.get_by_role("status", name="Time limit record")
            playwright.expect(timeout_notice).to_be_hidden()

            # Accept a move while a pre-submit read is still in flight.
            page.wait_for_function("window.pending === 1")
            page.evaluate("data => window.accepted = data", waiting)
            page.locator("#ready").click()
            playwright.expect(
                page.get_by_role("heading", name="Waiting for other traders")
            ).to_be_visible()
            page.evaluate("data => window.reads.shift().resolve(data)", ready)
            page.wait_for_function("window.pending === 0")
            playwright.expect(page.locator("#ready")).to_have_count(0)

            # Polling resumes after the stale reply, without replacing typed input.
            page.wait_for_function("window.pending === 1")
            page.evaluate("data => window.reads.shift().resolve(data)", trading)
            price = page.get_by_role("spinbutton")
            price.fill("33")
            price.focus()
            page.wait_for_function("window.pending === 1")
            page.evaluate("data => window.reads.shift().resolve(data)", trading)
            playwright.expect(price).to_have_value("33")
            playwright.expect(price).to_be_focused()

            # A failed read disables orders; the following read restores them.
            page.wait_for_function("window.pending === 1")
            page.evaluate("window.reads.shift().reject(new Error('Offline'))")
            playwright.expect(page.locator("#place")).to_be_disabled()
            page.wait_for_function("window.pending === 1")
            page.evaluate("data => window.reads.shift().resolve(data)", trading)
            playwright.expect(page.locator("#place")).to_be_enabled()
            playwright.expect(price).to_have_value("33")
            # Timeout history is cumulative, including skipped decisions. It
            # must not claim that a particular order or Finish was submitted.
            page.wait_for_function("window.pending === 1")
            page.evaluate(
                "data => window.reads.shift().resolve(data)",
                {**trading, "timeout_summary": {"answer": 2, "skip": 1}},
            )
            playwright.expect(timeout_notice).to_contain_text(
                "During this session, 2 of your decisions used the experiment’s "
                "automatic timeout response."
            )
            playwright.expect(timeout_notice).to_contain_text(
                "1 of your decisions was skipped without an answer when time expired."
            )
            playwright.expect(price).to_have_value("33")
            assert page.evaluate("window.peakPending") == 1
            assert errors == []
            browser.close()
    finally:
        run.close()
