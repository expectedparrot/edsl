"""Offline run reviews retain attribution, inert text, and complete evidence."""

import json
import os
import re
from copy import deepcopy

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.workflows.hosted_export import run_file_tree, save_run_file_tree
from edsl.workflows.hosted_review import render_run_html
from tests.workflows import test_hosted_results as fixtures


@pytest.fixture
def run_record():
    return fixtures.record.__wrapped__()


def test_review_embeds_exact_evidence_as_inert_json(run_record):
    record = run_record
    record["items"][0]["answers"] = {
        "action": '</script><script>window.PWNED=1</script>__TITLE____DATA__ & "'
    }
    record["definition"]["metadata"]["template"]["name"] = "__DATA__"
    from edsl._data_contracts import definition_fingerprint

    record["definition_hash"] = definition_fingerprint(record["definition"])
    original = deepcopy(record)
    document = render_run_html(record)
    payload = re.search(
        r'<script type="application/json" id="run-data">(.*?)</script>',
        document,
        re.DOTALL,
    )[1]
    assert json.loads(payload)["record"] == record
    assert "<script>" not in payload
    assert record == original
    assert "connect-src 'none'" in document
    assert "innerHTML" not in document
    assert json.loads(payload)["steps"][1]["after"]
    assert run_file_tree(record, record["id"])["run.html"] == document


@pytest.mark.parametrize("package", [False, True])
def test_review_cli_is_private_local_and_does_not_overwrite(
    tmp_path, run_record, monkeypatch, package
):
    record = run_record
    import socket

    source = tmp_path / ("run.ep" if package else "run.json")
    if package:
        save_run_file_tree(record, record["id"], source)
    else:
        source.write_text(json.dumps(record))

    def forbidden(*args, **kwargs):
        pytest.fail("Offline review attempted network access")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    path = tmp_path / "review.html"
    args = [
        "orchestration",
        "hosted",
        "review",
        "--file",
        str(source),
        "--output",
        str(path),
    ]
    runner = CliRunner()
    reply = runner.invoke(app, args)
    assert reply.exit_code == 0, (reply.output, reply.exception)
    receipt = json.loads(reply.output)
    assert receipt["status"] == "ok" and receipt["warnings"] == []
    assert receipt["data"]["model_calls"] == 0
    assert "Football" not in reply.output
    assert path.stat().st_mode & 0o777 == 0o600
    original = path.read_bytes()
    repeat = runner.invoke(app, args)
    assert repeat.exit_code == 5
    assert "new HTML output" in json.loads(repeat.output)["error"]["message"]
    assert path.read_bytes() == original
    bad = runner.invoke(app, args[:-1] + [str(tmp_path / "wrong.ep")])
    assert bad.exit_code == 5
    assert not (tmp_path / "wrong.ep").exists()


@pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in browser test"
)
@pytest.mark.parametrize("width", [1280, 390])
def test_review_browser_navigation_and_untrusted_evidence(tmp_path, run_record, width):
    record = run_record
    pw = pytest.importorskip("playwright.sync_api")
    attack = '</script><img src="https://example.invalid/x" onerror="window.PWNED=1">'
    record["items"][0]["answers"] = {"action": attack}
    record["items"][0]["observations"] = [{"display": attack}]
    record["operator_actions"] = [{"action": "pause", "reason": attack}]
    record["state_events"] = {
        "state-a": [{"kind": "read", "version": 1, "value": attack}]
    }
    record["events"] = [
        {
            "sequence": 1,
            "kind": "work_item.completed",
            "payload": {"work_item_id": record["items"][0]["id"], "note": attack},
        }
    ]
    path = tmp_path / "review.html"
    path.write_text(render_run_html(record))
    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 900})
        errors, external = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "request",
            lambda r: (
                external.append(r.url)
                if r.url.startswith(("https:", "http:"))
                else None
            ),
        )
        page.goto(path.as_uri())
        assert page.locator(".item").count() == len(record["items"])
        assert page.locator(".edge").count() == 3
        assert page.locator("#matrix-wrap").bounding_box()["y"] < 500
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        first = page.locator(".item").first
        first.click()
        pw.expect(page.get_by_role("dialog")).to_be_visible()
        pw.expect(page.locator("#detail")).to_contain_text("window.PWNED=1")
        page.get_by_text("All recorded displays", exact=True).click()
        page.screenshot(path=str(tmp_path / "item.png"))
        page.keyboard.press("Escape")
        pw.expect(first).to_be_focused()
        page.get_by_role("button", name="Executions", exact=True).click()
        assert page.locator("#ledger tbody tr").count() == 2
        page.get_by_role("button", name="Rejected", exact=True).click()
        pw.expect(page.locator("#detail")).to_contain_text("scripted_test")
        page.get_by_text("Saved response and model calls", exact=True).click()
        # The response is kept even when its game move was rejected.
        pw.expect(page.locator("#detail")).to_contain_text("LATE PROMPT")
        page.keyboard.press("Escape")
        for tab in ["Events", "State journal", "Interventions", "Run metadata"]:
            page.get_by_role("button", name=tab, exact=True).click()
            page.locator("#ledger tbody button").first.click()
            pw.expect(page.get_by_role("dialog")).to_be_visible()
            page.keyboard.press("Escape")
        page.get_by_role("button", name="Assignments", exact=True).click()
        page.get_by_role("searchbox").fill("g1-r2-choose")
        assert page.locator("#matrix tbody tr").count() == 1
        assert page.locator(".item").count() == 2
        page.get_by_role("searchbox").fill("not-a-step-or-answer")
        assert page.locator(".item").count() == 0
        page.get_by_role("searchbox").fill("")
        page.screenshot(path=str(tmp_path / "matrix.png"))
        assert page.evaluate("window.PWNED === undefined")
        assert not errors and not external
        browser.close()


@pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in browser test"
)
def test_review_large_assignment_matrix_stays_navigable(tmp_path):
    from uuid import uuid4

    from edsl._data_contracts import definition_fingerprint
    from edsl.workflows.live_example import public_goods_experiment

    # A saved unfinished run near the host's 2,000-assignment admission limit.
    # No interviews are executed or fabricated as accepted choices.
    experiment = public_goods_experiment(players=20, rounds=47)
    definition = experiment.to_dict()
    items = [
        {
            "id": str(uuid4()),
            "step_name": step.name,
            "participant_id": agent.name,
            "status": "blocked",
            "answers": None,
        }
        for step in experiment.workflow.steps
        for agent in experiment.agents
        if step.assignee.matches(agent.traits)
    ]
    assert len(items) == 1927
    record = {
        "id": str(uuid4()),
        "type": "hosted_experiment_run",
        "version": 1,
        "status": "running",
        "definition": definition,
        "definition_hash": definition_fingerprint(definition),
        "items": items,
        "counts": {"blocked": len(items)},
        "events": [],
        "executions": [],
    }
    path = tmp_path / "large.html"
    path.write_text(render_run_html(record))
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(path.as_uri())
        assert page.locator(".item").count() == len(items)
        assert page.locator("#matrix tbody tr").count() == 141
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        region = page.get_by_role(
            "region",
            name="Assignments and dependencies; scroll to see all participants",
        )
        region.focus()
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(250)  # Browser keyboard-scroll animation.
        assert region.evaluate("node => node.scrollLeft > 0")
        region.evaluate("node => node.scrollTop = node.scrollHeight")
        assert region.evaluate("node => node.scrollTop > 1000")
        page.get_by_role("searchbox").fill("group-1-feedback-47")
        assert page.locator("#matrix tbody tr").count() == 1
        assert page.locator(".item").count() == 20
        assert region.evaluate("node => node.scrollTop === 0")
        # Old dependency lines must not preserve the original full-table height.
        page.wait_for_timeout(50)  # requestAnimationFrame updates the SVG.
        assert region.evaluate("node => node.scrollHeight < 250")
        page.locator(".item").last.click()
        pw.expect(page.locator("#detail")).to_contain_text("No accepted answers.")
        page.keyboard.press("Escape")
        page.get_by_role("searchbox").fill("")
        assert page.locator(".item").count() == 1927
        page.screenshot(path=str(tmp_path / "large.png"))
        assert not errors
        browser.close()
