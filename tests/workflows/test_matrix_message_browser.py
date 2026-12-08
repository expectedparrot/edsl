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
            playwright.expect(page.get_by_role("dialog")).to_be_visible()
            playwright.expect(page.get_by_role("dialog")).to_contain_text(
                "Play 2 rounds"
            )
            page.screenshot(path=str(tmp_path / "game-guide.png"), full_page=True)
            page.get_by_role("button", name="Start playing", exact=True).click()
            peer_context = browser.new_context(
                viewport={"width": width, "height": 1100}
            )
            peer_page = peer_context.new_page()
            peer_page.on("pageerror", lambda e: errors.append(str(e)))
            peer_page.goto(
                f'http://127.0.0.1:{port}/join/{run.tokens["group-1-player-2"]}'
            )
            peer_page.get_by_role("button", name="Start playing", exact=True).click()
            playwright.expect(
                peer_page.get_by_role("heading", name="Waiting for Player 1 to commit")
            ).to_be_visible()
            page.get_by_role("table", name="Payoffs: (you, other player)").wait_for()
            assert run.snapshot("group-1-player-2")["items"] == []
            page.get_by_role("radio", name="Opera", exact=True).check()
            page.get_by_role("textbox").fill(
                "Please choose Opera with me. {{ 7 * 7 }} <script>window.injected=true</script> "
                + "A long message to test history scrolling. " * 60
            )
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(tmp_path / "message-form.png"), full_page=True)
            page.get_by_role("button", name="Submit", exact=True).click()
            playwright.expect(
                page.get_by_role("heading", name="Choice and message saved")
            ).to_be_visible()
            playwright.expect(page.locator(".commitment h2")).to_have_text(
                "You committed to Opera"
            )
            page.reload()
            playwright.expect(page.locator(".commitment h2")).to_have_text(
                "You committed to Opera"
            )
            playwright.expect(page.get_by_role("dialog")).not_to_be_visible()
            peer = run.snapshot("group-1-player-2")["items"][0]
            assert (
                "Please choose Opera with me. {{ 7 * 7 }}"
                in peer["questions"][0]["question_text"]
            )
            playwright.expect(peer_page.locator(".commitment h2")).to_have_text(
                "Player 1 committed to Opera"
            )
            playwright.expect(
                peer_page.locator(".commitment blockquote")
            ).to_contain_text("{{ 7 * 7 }} <script>window.injected=true</script>")
            assert not peer_page.locator(".original-question").evaluate("e=>e.open")
            assert peer_page.evaluate("window.injected") is None
            peer_page.screenshot(
                path=str(tmp_path / "received-message.png"), full_page=True
            )
            peer_page.get_by_role("radio", name="Opera", exact=True).check()
            peer_page.get_by_role("button", name="Submit", exact=True).click()
            playwright.expect(page.locator(".outcome-player h3")).to_have_text(
                ["Opera", "Opera"]
            )
            playwright.expect(page.locator(".earned strong")).to_have_text(["3", "2"])
            playwright.expect(page.locator(".own-total")).to_have_text("3")
            playwright.expect(page.locator(".peer-total")).to_have_text("2")
            page.get_by_role("button", name="Continue", exact=True).click()
            playwright.expect(
                page.get_by_role(
                    "heading", name="Waiting for the other player to continue"
                )
            ).to_be_visible()
            peer_page.get_by_role("button", name="Continue", exact=True).click()
            playwright.expect(page.get_by_role("textbox")).to_be_visible()
            assert "Your previous experience:" not in page.locator("form").inner_text()
            history = page.locator("#game-progress details")
            assert not history.evaluate("d=>d.open")
            history.locator("summary").click()
            scroll = history.locator(".history-scroll")
            assert scroll.evaluate(
                "n=>n.clientHeight<=280 && n.scrollHeight>n.clientHeight"
            )
            scroll.evaluate("n=>n.scrollTop=80")
            page.get_by_role("textbox").fill("Unsaved next-round draft")
            page.get_by_role("button", name="Game guide", exact=True).click()
            page.get_by_role("button", name="Back to game", exact=True).click()
            page.wait_for_timeout(1700)
            playwright.expect(page.get_by_role("textbox")).to_have_value(
                "Unsaved next-round draft"
            )
            assert history.evaluate("d=>d.open")
            assert scroll.evaluate("n=>n.scrollTop") == 80
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(tmp_path / "history-totals.png"), full_page=True)
            page.reload()
            playwright.expect(page.locator(".own-total")).to_have_text("3")
            playwright.expect(page.locator(".peer-total")).to_have_text("2")
            playwright.expect(page.locator("#turn-status")).to_contain_text(
                "Round 2 of 2"
            )
            assert not page.get_by_role("textbox").evaluate("e=>e.required")
            assert page.get_by_role("radio", name="Football", exact=True).evaluate(
                "e=>e.required"
            )
            page.get_by_role("radio", name="Football", exact=True).check()
            page.get_by_role("textbox").fill("")
            page.get_by_role("button", name="Submit", exact=True).click()
            playwright.expect(peer_page.locator(".commitment blockquote")).to_have_text(
                "No message sent"
            )
            peer_page.get_by_role("radio", name="Football", exact=True).check()
            peer_page.get_by_role("button", name="Submit", exact=True).click()
            for current in (page, peer_page):
                playwright.expect(current.locator(".own-total")).to_have_text("5")
                current.get_by_role("button", name="Continue", exact=True).click()
            for current in (page, peer_page):
                playwright.expect(
                    current.get_by_role("heading", name="Thank you", exact=True)
                ).to_be_visible()
            assert not errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()
        if run.process_lock.is_locked:
            run.close()
