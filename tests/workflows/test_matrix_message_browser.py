import os
import socket
import threading
import time
import pytest
from edsl.workflows.live import LiveWorkflow, create_live_app
from edsl.workflows.matrix_presentation import matrix_presentation
from test_matrix_message import experiment

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in browser test"
)


@pytest.mark.parametrize("width", [1240, 390])
def test_choice_and_message_form_releases_receiver_and_scores(tmp_path, width):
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
            page = browser.new_page(viewport={"width": width, "height": 1100})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f'http://127.0.0.1:{port}/join/{run.tokens["group-1-player-1"]}')
            page.get_by_role("table", name="Payoffs: (you, other player)").wait_for()
            assert run.snapshot("group-1-player-2")["items"] == []
            page.get_by_role("radio", name="Opera", exact=True).check()
            page.get_by_role("textbox").fill("Please choose Opera with me. {{ 7 * 7 }}")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(tmp_path / "message-form.png"), full_page=True)
            page.get_by_role("button", name="Submit", exact=True).click()
            playwright.expect(
                page.get_by_role("heading", name="Waiting for other participants")
            ).to_be_visible()
            peer = run.snapshot("group-1-player-2")["items"][0]
            assert (
                "Please choose Opera with me. {{ 7 * 7 }}"
                in peer["questions"][0]["question_text"]
            )
            run.submit("group-1-player-2", peer["id"], {"action": "Opera"})
            playwright.expect(page.locator(".outcome-player h3")).to_have_text(
                ["Opera", "Opera"]
            )
            playwright.expect(page.locator(".earned strong")).to_have_text(["3", "2"])
            assert not errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()
        if run.process_lock.is_locked:
            run.close()
