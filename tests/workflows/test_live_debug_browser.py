"""Operator panel is usable alongside the game without submitting human answers."""

import os
import socket
import threading
import time
import pytest
from edsl.workflows.live import LiveWorkflow, create_live_app
from test_live_debug import experiment

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in browser test"
)


@pytest.mark.parametrize("width", [1440, 390])
def test_debug_drawer_prompts_auth_and_unmodified_form(tmp_path, width):
    playwright = pytest.importorskip("playwright.sync_api")
    uvicorn = pytest.importorskip("uvicorn")
    run = LiveWorkflow(experiment(), tmp_path / "run", debug=True)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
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
            context = browser.new_context(viewport={"width": width, "height": 1000})
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/debug/" + run.debug.token)
            playwright.expect(
                page.get_by_role("complementary", name="LLM debug panel")
            ).to_be_visible()
            playwright.expect(page.locator("#debug-count")).to_have_text(
                "1 recorded entry", timeout=15000
            )
            playwright.expect(page.locator("#debug-detail")).to_contain_text(
                "Private prompt marker."
            )
            playwright.expect(page.locator("#debug-detail")).to_contain_text(
                "Work item: succeeded"
            )
            page.get_by_role("button", name="Hide panel", exact=True).click()
            page.get_by_role("spinbutton").fill("7")
            page.get_by_role("button", name="LLM debug", exact=True).click()
            playwright.expect(page.get_by_role("spinbutton")).to_have_value("7")
            assert run.snapshot("Human")["items"][0]["step"] == "round-1-choose"
            # Literal provider output cannot run HTML or scripts in the panel.
            record = run.debug.detail(run.debug.listing()["calls"][0]["id"])
            record["response"] = {
                "text": '<img src=x onerror="window.debugInjected=true">'
            }
            run.debug.save(record)
            playwright.expect(page.locator("#debug-detail")).to_contain_text(
                "<img src=x", timeout=5000
            )
            assert page.evaluate("window.debugInjected") is None
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(tmp_path / "debug.png"), full_page=True)
            outsider = browser.new_context().new_page()
            outsider.goto(base + "/join/" + run.tokens["Human"])
            assert outsider.locator("#llm-debug").count() == 0
            assert (
                outsider.evaluate("fetch('/api/debug/calls').then(r=>r.status)") == 401
            )
            page.get_by_role("button", name="Exit debug mode", exact=True).click()
            playwright.expect(page.locator("#llm-debug")).to_have_count(0)
            assert page.evaluate("fetch('/api/debug/calls').then(r=>r.status)") == 401
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()
        if run.process_lock.is_locked:
            run.close()
