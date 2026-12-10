"""An updating information panel preserves inputs, evidence and reconnect behavior."""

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
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in Playwright test"
)


@pytest.mark.parametrize("tables", [False, True])
def test_live_panel_updates_without_losing_input_and_survives_restart(tmp_path, tables):
    playwright = pytest.importorskip("playwright.sync_api")
    from test_live_observations import observation_experiment
    from edsl.workflows.store import SQLiteWorkflowStore

    definition = tmp_path / "experiment.json"
    if tables:
        from test_live_observations import CONFIG
        from test_observation_tables import TABLE
        from edsl.workflows.experiment import WorkflowExperiment

        from copy import deepcopy
        from edsl.sharedstate import field as F

        entries = {
            "name": "actions",
            "title": "Public actions",
            "target": "ledger",
            "rows": "entries",
            "columns": [{"field": ".", "label": "Amount"}],
            "empty_text": "No actions",
            "announce_new_rows": True,
        }
        raw = observation_experiment({**CONFIG, "tables": [TABLE]}).to_dict()
        for definition_data in [
            raw["states"][0]["definition"],
            *raw["workflow"]["state_definitions"].values(),
        ]:
            definition_data["machines"]["ledger"]["view"]["entries"] = (
                F("moves").values().to_dict()
            )
        raw["workflow"]["steps"][0]["metadata"]["live_observation"]["tables"].append(
            entries
        )
        recall = raw["workflow"]["steps"][1]
        recall["reads"] = deepcopy(raw["workflow"]["steps"][0]["reads"])
        recall["reads"][0]["step_id"] = "recall-read"
        recall["metadata"]["view_tables"] = [TABLE, entries]
        raw["workflow"]["steps"][0]["metadata"]["question_presentation"] = {
            "amount": {"label": "Amount", "details_title": "Rules", "collapsed": True}
        }
        WorkflowExperiment.from_dict(raw).save(definition)
    else:
        observation_experiment().save(definition)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    root = tmp_path / "run"
    command = [
        sys.executable,
        "-m",
        "edsl",
        "orchestration",
        "serve",
        "--file",
        str(definition),
        "--output",
        str(root),
        "--port",
        str(port),
    ]
    processes = []
    logs = []

    def start(resume=False):
        log = (tmp_path / f"server-{len(logs)}.log").open("w")
        logs.append(log)
        process = subprocess.Popen(
            command + (["--resume"] if resume else []), stdout=log, stderr=log
        )
        processes.append(process)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            assert process.poll() is None, Path(log.name).read_text()
            try:
                if httpx.get(base, timeout=0.5).status_code == 200:
                    return process
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        pytest.fail("Server failed to start")

    try:
        server = start()
        links = json.loads((root / "participant-links.json").read_text())
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch()
            a = browser.new_context().new_page()
            b = browser.new_context().new_page()
            errors = []
            for page, name in [(a, "a"), (b, "b")]:
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(links[name])
                playwright.expect(page.locator("#observation-text")).to_contain_text(
                    "Public total: 0"
                )
            if tables:
                for page, private in [(a, "17"), (b, "23")]:
                    table = page.get_by_role("region", name="Your account", exact=True)
                    playwright.expect(table).to_contain_text("Own value")
                    playwright.expect(table).to_contain_text(private)
                    assert table.locator("script").count() == 0
                    rules = page.locator("details.question-instructions")
                    assert not rules.evaluate("e=>e.open")
                    rules.locator("summary").click()
                    playwright.expect(rules).to_contain_text(
                        "Choose an amount from 0 to 10."
                    )
                    rules.locator("summary").click()
                    playwright.expect(page.locator("legend")).to_have_text("Amount")
            b.get_by_role("spinbutton").fill("2")
            b.get_by_role("spinbutton").focus()
            old_b = b.evaluate("fetch('/api/state').then(r=>r.json())")["items"][0]
            old_a = a.evaluate("fetch('/api/state').then(r=>r.json())")["items"][0]
            a.get_by_role("spinbutton").fill("7")
            a.get_by_role("button", name="Submit", exact=True).click()
            playwright.expect(b.locator("#observation-text")).to_contain_text(
                "Public total: 7"
            )
            playwright.expect(b.get_by_role("spinbutton")).to_have_value("2")
            playwright.expect(b.get_by_role("spinbutton")).to_be_focused()
            if tables:
                playwright.expect(
                    b.locator("#observation-tables tbody tr").first
                ).to_have_text("Public total7")
                playwright.expect(
                    b.locator("#observation-tables tbody tr").nth(1)
                ).to_have_text("Own value23")
            if tables:
                playwright.expect(b.locator("#observation-updates")).to_have_text(
                    "Public actions: Amount: 7"
                )
                playwright.expect(b.locator(".new-observation-row")).to_have_count(1)
            assert b.locator("#observation script").count() == 0
            assert "{{ 2 + 2 }}" in b.locator("#observation-text").inner_text()
            status = b.evaluate(
                """async p=>(await fetch('/api/items/'+p.item+'/submit',{method:'POST',headers:{'Content-Type':'application/json','X-EDSL-Submit':'1'},body:JSON.stringify({answers:{amount:2},observation_id:p.observation})})).status""",
                {"item": old_b["id"], "observation": old_a["observation"]["id"]},
            )
            assert status == 409
            server.kill()
            server.wait(timeout=10)
            server = start(True)
            playwright.expect(b.locator("#observation-text")).to_contain_text(
                "Public total: 7"
            )
            playwright.expect(b.get_by_role("spinbutton")).to_have_value("2")
            b.screenshot(path=str(tmp_path / "live-panel.png"), full_page=True)
            # An earlier poll may finish after the answer POST. It cannot restore
            # the completed form or replace the observation of the next item.
            stale = b.evaluate("fetch('/api/state').then(r=>r.json())")
            delayed = []
            b.route("**/api/state", lambda route: delayed.append(route))
            deadline = time.monotonic() + 5
            while not delayed and time.monotonic() < deadline:
                b.wait_for_timeout(50)
            assert delayed
            b.get_by_role("button", name="Submit", exact=True).click()
            playwright.expect(
                b.get_by_role("button", name="Continue", exact=True)
            ).to_be_visible()
            delayed.pop().fulfill(
                status=200, content_type="application/json", body=json.dumps(stale)
            )
            b.unroute("**/api/state")
            playwright.expect(b.get_by_role("spinbutton")).to_have_count(0)
            if tables:
                # The next page uses a frozen table, while history retains the
                # exact live table used for the preceding decision.
                playwright.expect(
                    b.locator("#observation-tables tbody tr").first
                ).to_have_text("Public total9")
                playwright.expect(b.locator("#observation-updates")).to_have_text(
                    "Public actions: Amount: 2"
                )
                playwright.expect(b.locator(".new-observation-row")).to_have_count(1)
            # Recall is rendered in the collapsible history panel, separately
            # from the current acknowledgement's question legend.
            history = b.locator("details.game-history")
            playwright.expect(history).to_have_count(1)
            assert not history.evaluate("element => element.open")
            history.locator("summary").click()
            playwright.expect(history).to_contain_text("Public total: 7")
            playwright.expect(history).not_to_contain_text("Public total: 9")
            playwright.expect(b.locator("legend")).to_have_text("Continue.")
            for page in [a, b]:
                page.get_by_role("button", name="Continue", exact=True).click()
                playwright.expect(
                    page.get_by_role("heading", name="Thank you", exact=True)
                ).to_be_visible()
            assert not errors
            browser.close()
        store = SQLiteWorkflowStore(root / "workflow.sqlite")
        assert store.instance_status("experiment") == "completed"
        recorded = store.read_recorded_item(
            root / "workflow.sqlite", "experiment", "move", "b"
        )
        assert recorded["observation"]["id"] != old_b["observation"]["id"]
        assert recorded["observation"]["text"].startswith("Public total: 7")
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        for log in logs:
            log.close()
