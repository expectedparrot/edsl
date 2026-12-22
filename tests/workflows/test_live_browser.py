"""Opt-in end-to-end browser rehearsal with four isolated human participants.

Run with EDSL_LIVE_BROWSER_TEST=1 and Playwright/Chromium installed. The server
is a separate process, so restart exercises real persistence and reconnection.
"""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1",
    reason="opt-in Playwright browser test",
)


def test_four_participants_two_rounds_and_server_restart(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    from edsl.workflows.live_example import public_goods_experiment
    from edsl.workflows.store import SQLiteWorkflowStore

    experiment = tmp_path / "experiment.json"
    public_goods_experiment().save(experiment)
    run_dir = tmp_path / "run"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    command = [
        sys.executable,
        "-m",
        "edsl",
        "orchestration",
        "serve",
        "--file",
        str(experiment),
        "--output",
        str(run_dir),
        "--port",
        str(port),
    ]
    processes = []
    handles = []

    def start(resume=False):
        log = (tmp_path / f"server-{len(processes)}.log").open("w")
        handles.append(log)
        process = subprocess.Popen(
            command + (["--resume"] if resume else []), stdout=log, stderr=log
        )
        processes.append(process)
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if process.poll() is not None:
                pytest.fail(f"Server exited: {Path(log.name).read_text()}")
            try:
                if httpx.get(base, timeout=0.5).status_code == 200:
                    return process
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        pytest.fail(f"Server did not start: {Path(log.name).read_text()}")

    try:
        server = start()
        links = json.loads((run_dir / "participant-links.json").read_text())
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch()
            contexts = [browser.new_context() for _ in links]
            pages = [context.new_page() for context in contexts]
            console_errors = []
            for page, link in zip(pages, links.values()):
                page.on("pageerror", lambda error: console_errors.append(str(error)))
                page.goto(link)
                playwright.expect(page.get_by_role("spinbutton")).to_be_visible()
            pages[0].screenshot(path=str(tmp_path / "contribution.png"), full_page=True)
            # Polling must not clear a partially entered answer.
            pages[3].get_by_role("spinbutton").fill("4")
            pages[3].wait_for_timeout(1000)
            playwright.expect(pages[3].get_by_role("spinbutton")).to_have_value("4")
            first = pages[0].evaluate("fetch('/api/state').then(r=>r.json())")["items"][
                0
            ]
            for i, page in enumerate(pages[:3], 1):
                page.get_by_role("spinbutton").fill(str(i))
                page.get_by_role("button", name="Submit").click()
                playwright.expect(
                    page.get_by_role("heading", name="Waiting for other participants")
                ).to_be_visible()
            # Duplicate submissions after the UI has advanced remain harmless.
            duplicate = pages[0].evaluate(
                """async id => {
                const r=await fetch('/api/items/'+id+'/submit',{method:'POST',headers:{'Content-Type':'application/json','X-EDSL-Submit':'1'},body:JSON.stringify({answers:{contribution:1}})});
                return r.status;
            }""",
                first["id"],
            )
            assert duplicate == 200
            pages[0].reload()
            playwright.expect(
                pages[0].get_by_role("heading", name="Waiting for other participants")
            ).to_be_visible()
            # An abrupt process death leaves browsers and their cookies intact.
            server.kill()
            server.wait(timeout=10)
            server = start(resume=True)
            assert json.loads((run_dir / "participant-links.json").read_text()) == links
            pages[3].reload()
            playwright.expect(pages[3].get_by_role("spinbutton")).to_be_visible()
            pages[3].get_by_role("spinbutton").fill("4")
            pages[3].get_by_role("button", name="Submit").click()
            for page, payoff in zip(pages, [14, 13, 12, 11]):
                playwright.expect(page.locator("legend")).to_contain_text(
                    f"Your payoff is {payoff}"
                )
                if payoff == 14:
                    page.screenshot(path=str(tmp_path / "feedback.png"), full_page=True)
                page.get_by_role("button", name="Continue", exact=True).click()
            for page in pages:
                playwright.expect(page.locator("legend")).to_contain_text(
                    "Round 2 of 2"
                )
                page.get_by_role("spinbutton").fill("10")
                page.get_by_role("button", name="Submit").click()
            for page in pages:
                playwright.expect(page.locator("legend")).to_contain_text(
                    "Your payoff is 20"
                )
                page.get_by_role("button", name="Continue", exact=True).click()
                playwright.expect(
                    page.get_by_role("heading", name="Thank you", exact=True)
                ).to_be_visible()
            pages[0].screenshot(path=str(tmp_path / "completed.png"), full_page=True)
            assert not console_errors
            browser.close()
        store = SQLiteWorkflowStore(run_dir / "workflow.sqlite")
        assert store.instance_status("experiment") == "completed"
        assert (
            len([i for i in store.items("experiment") if i["status"] == "completed"])
            == 18
        )
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        for handle in handles:
            handle.close()


def test_cli_mixed_players_receive_private_history_after_restart(tmp_path):
    """Entire protocol and executor plan are CLI-authored serializable data."""
    playwright = pytest.importorskip("playwright.sync_api")
    from edsl.workflows.store import SQLiteWorkflowStore

    experiment = tmp_path / "mixed.json"
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "edsl",
            "orchestration",
            "demo",
            "--output",
            str(experiment),
            "--ai-players",
            "3",
            "--model",
            "test",
            "--service",
            "test",
            "--model-parameters",
            json.dumps(
                {"canned_response": {"contribution": "4", "acknowledge": "Continue"}}
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(built.stdout)["status"] == "ok"
    run_dir = tmp_path / "mixed-run"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    command = [
        sys.executable,
        "-m",
        "edsl",
        "orchestration",
        "serve",
        "--file",
        str(experiment),
        "--output",
        str(run_dir),
        "--port",
        str(port),
    ]
    processes = []
    with (tmp_path / "mixed-server.log").open("w") as log:

        def start(resume=False):
            process = subprocess.Popen(
                command + (["--resume"] if resume else []), stdout=log, stderr=log
            )
            processes.append(process)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                assert process.poll() is None
                try:
                    if httpx.get(base, timeout=0.5).status_code == 200:
                        return process
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            pytest.fail("Mixed server did not start")

        try:
            server = start()
            links = json.loads((run_dir / "participant-links.json").read_text())
            assert list(links) == ["group-1-player-1"]
            with playwright.sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page()
                page.goto(links["group-1-player-1"])
                page.get_by_role("spinbutton").fill("9")
                page.get_by_role("button", name="Submit").click()
                playwright.expect(page.locator("legend")).to_contain_text(
                    "Your payoff is 11.5", timeout=30000
                )
                page.get_by_role("button", name="Continue", exact=True).click()
                playwright.expect(page.get_by_role("spinbutton")).to_be_visible(
                    timeout=30000
                )
                history = page.locator(".game-history")
                playwright.expect(history).to_be_visible()
                assert not history.evaluate("e=>e.open")
                playwright.expect(page.locator("legend")).not_to_contain_text(
                    "Your previous experience"
                )
                history.locator("summary").click()
                playwright.expect(history).to_contain_text("Your contribution was 9")
                playwright.expect(history).not_to_contain_text(
                    "Your contribution was 4"
                )
                assert page.locator(".history-scroll").evaluate(
                    "e=>e.clientHeight <= 280"
                )
                frozen = page.locator("legend").inner_text()
                server.kill()
                server.wait(timeout=10)
                server = start(resume=True)
                page.reload()
                playwright.expect(page.locator("legend")).to_have_text(frozen)
                assert (
                    json.loads((run_dir / "participant-links.json").read_text())
                    == links
                )
                page.screenshot(
                    path=str(tmp_path / "mixed-history.png"), full_page=True
                )
                page.get_by_role("spinbutton").fill("10")
                page.get_by_role("button", name="Submit").click()
                playwright.expect(page.locator("legend")).to_contain_text(
                    "Your payoff is 11.0", timeout=30000
                )
                page.get_by_role("button", name="Continue", exact=True).click()
                playwright.expect(
                    page.get_by_role("heading", name="Thank you", exact=True)
                ).to_be_visible()
                browser.close()
            store = SQLiteWorkflowStore(run_dir / "workflow.sqlite")
            # The human's thank-you page can precede the final AI acknowledgements.
            deadline = time.monotonic() + 30
            while (
                store.instance_status("experiment") == "running"
                and time.monotonic() < deadline
            ):
                assert not any(
                    i["status"] == "failed" for i in store.items("experiment")
                )
                time.sleep(0.1)
            assert store.instance_status("experiment") == "completed"
            for player in range(2, 5):
                recorded = store.read_recorded_item(
                    run_dir / "workflow.sqlite",
                    "experiment",
                    "group-1-contribute-2",
                    f"group-1-player-{player}",
                )
                memory = recorded["participant_history"]
                assert len(memory) == 1
                assert "Your contribution was 4" in memory[0]["question_text"]
                assert "Your payoff is 16.5" in memory[0]["question_text"]
                assert "Your contribution was 9" not in json.dumps(recorded["survey"])
            ai_decisions = []
            for path in (run_dir / "results").glob("*.json"):
                result = json.loads(path.read_text())["data"][0]
                prompts = json.dumps(result["prompt"])
                if "Round 2 of 2" in prompts:
                    ai_decisions.append(prompts)
                    assert "Your contribution was 4" in prompts
                    assert "Your payoff is 16.5" in prompts
                    assert "Your contribution was 9" not in prompts
            assert len(ai_decisions) == 3
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
