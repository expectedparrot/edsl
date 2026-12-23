"""A real browser preserves draft inputs and advances on authoritative expiry."""

import os
import socket
import threading
import time

import pytest

from test_deadlines import clock, experiment
from edsl.workflows.live import LiveWorkflow, create_live_app
from edsl.workflows.store import SQLiteWorkflowStore

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in Playwright test"
)


@pytest.mark.parametrize("action", ["skip", "answer"])
def test_countdown_and_expiry_without_reload(tmp_path, clock, action):
    playwright = pytest.importorskip("playwright.sync_api")
    uvicorn = pytest.importorskip("uvicorn")
    runtime = LiveWorkflow(experiment(anchor=True, action=action), tmp_path / "run")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_live_app(runtime), log_level="error"))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        until = time.monotonic() + 5
        while not server.started and time.monotonic() < until:
            time.sleep(0.01)
        assert server.started
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch()
            pages = [browser.new_context().new_page() for _ in range(2)]
            errors = []
            for name, page in zip(["a", "b"], pages):
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{port}/join/{runtime.tokens[name]}")
                page.get_by_role("radio", name="Ready", exact=True).check()
                page.get_by_role("button", name="Submit").click()
            for page in pages:
                playwright.expect(page.get_by_role("spinbutton")).to_be_visible()
            page = pages[0]
            original = page.evaluate("fetch('/api/state').then(r=>r.json())")["items"][
                0
            ]
            page.get_by_role("spinbutton").fill("7")
            page.get_by_role("spinbutton").focus()
            clock(3)
            playwright.expect(page.get_by_role("timer")).to_contain_text("7 seconds")
            playwright.expect(page.get_by_role("spinbutton")).to_have_value("7")
            playwright.expect(page.get_by_role("spinbutton")).to_be_focused()
            page.screenshot(path=str(tmp_path / "countdown.png"), full_page=True)
            clock(7)
            for page in pages:
                playwright.expect(page.locator("legend")).to_contain_text(
                    "The timed task has ended."
                )
                assert page.get_by_role("spinbutton").count() == 0
                playwright.expect(
                    page.get_by_role("status", name="Time limit record")
                ).to_contain_text(
                    "automatic defaults"
                    if action == "answer"
                    else "skipped without an answer"
                )
            status = pages[0].evaluate(
                """async id => {
                const r = await fetch('/api/items/'+id+'/submit', {method:'POST', headers:{'Content-Type':'application/json','X-EDSL-Submit':'1'}, body:JSON.stringify({answers:{number:7}})});
                return r.status;
            }""",
                original["id"],
            )
            assert status == 409
            saved = SQLiteWorkflowStore.read_recorded_item(
                runtime.root / "workflow.sqlite", "experiment", "timed", "a"
            )
            assert saved["answers"] == ({"number": 0} if action == "answer" else None)
            assert saved["deadline"]["expiry_action"] == action
            assert not errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        assert not thread.is_alive()
        sock.close()
