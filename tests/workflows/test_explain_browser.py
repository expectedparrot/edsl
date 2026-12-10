"""Walkthrough navigation is offline and works across distinct mechanisms."""

import os
import pytest
from edsl.workflows.explain import render_html
from edsl.workflows.templates import load_template
from edsl.workflows.live_example import public_goods_experiment

pytestmark = pytest.mark.skipif(
    os.environ.get("EDSL_LIVE_BROWSER_TEST") != "1", reason="opt-in browser test"
)


@pytest.mark.parametrize(
    "kind",
    [
        "matrix",
        "stateful",
        "branching",
        "bounds",
        "choice-table",
        "wide-table",
        "repeated-state",
        "long-market",
        "long-auction",
    ],
)
@pytest.mark.parametrize("width", [1280, 390])
def test_offline_report_navigation(tmp_path, kind, width):
    pw = pytest.importorskip("playwright.sync_api")
    exp = (
        public_goods_experiment()
        if kind == "stateful"
        else load_template(
            {
                "matrix": "battle-of-sexes-message",
                "branching": "alternating-offers",
                "bounds": "trust",
                "choice-table": "risk-mpl",
                "wide-table": "multi-unit-auction",
                "repeated-state": "belief-elicitation",
                "long-market": "continuous-asset-market",
                "long-auction": "continuous-double-auction",
            }[kind]
        ).expand(
            {"groups": 2, "rounds": 3}
            if kind == "repeated-state"
            else {"action_limit": 20} if kind == "long-auction" else {}
        )
    )
    path = tmp_path / "report.html"
    path.write_text(render_html(exp))
    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 900})
        errors = []
        external = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "request",
            lambda r: (
                external.append(r.url)
                if r.url.startswith(("http:", "https:"))
                else None
            ),
        )
        page.goto(path.as_uri())
        assert page.locator(".step").count() == len(exp.workflow.steps)
        # Large workflows expose dependencies before the expanded ledger.
        overview = page.locator(".chain-overview")
        if overview.count():
            assert overview.bounding_box()["y"] < 450
            region = page.get_by_role(
                "region",
                name="Workflow overview; scroll horizontally to see all assignments",
            )
            if width == 390:
                region.focus()
                page.keyboard.press("ArrowRight")
                page.wait_for_function(
                    "document.querySelector('.overview-scroll').scrollLeft > 0"
                )
                region.evaluate("node=>node.scrollLeft=0")
            assert not page.locator("#full-flow").evaluate("node=>node.open")
            page.screenshot(path=str(tmp_path / "chains.png"))
            from edsl.workflows.explain import explain_data
            from edsl.workflows.explain_overview import chain_groups

            groups, edges = chain_groups(explain_data(exp)["steps"])
            assert page.locator(".overview-edge").count() == len(edges)
            for i, names in enumerate(groups):
                link = page.locator(".chain-link").nth(i)
                link.click()
                members = page.locator("#inspect-body .chain-step-link")
                assert members.count() == len(names)
                pw.expect(members.last).to_contain_text(names[-1])
                members.last.click()
                pw.expect(page.locator("#inspect-title")).to_contain_text(names[-1])
                pw.expect(page.locator("#inspect-body .question").first).to_be_visible()
                page.keyboard.press("Escape")
                pw.expect(link).to_be_focused()
            page.locator("#full-flow > summary").click()
        else:
            # The mechanism is visible on the opening screen, before any detail.
            assert page.locator(".flow").bounding_box()["y"] < 450
        # Mechanism constants may wrap on mobile; the map still starts in the
        # upper half of the 900px viewport.
        assert page.locator(".flow-link").count() == len(exp.workflow.steps)
        assert page.locator(".dependency").count() == sum(
            len(s.after) + len(s.settled_after) for s in exp.workflow.steps
        )
        if kind == "branching":
            assert '02.decision = "Reject"' in page.locator(".flow").inner_text()
            assert page.locator(".dependency.settled_after").count() == 2
        if kind == "bounds":
            assert "≤ returned ≤" in page.locator(".flow").inner_text()
            page.locator(".flow-link").nth(1).click()
            pw.expect(page.locator("#inspect-body")).to_contain_text("Runtime bounds:")
            page.screenshot(path=str(tmp_path / "bounds-inspector.png"))
            page.keyboard.press("Escape")
        if kind == "repeated-state":
            variants = page.locator(".constant-variants")
            pw.expect(variants).to_have_count(1)
            assert not variants.evaluate("node=>node.open")
            assert (
                page.locator(".constants").inner_text().count("information-demo") == 1
            )
            variants.locator("summary").click()
            pw.expect(variants.locator("tbody tr")).to_have_count(6)
            pw.expect(variants).to_contain_text("group-2/round-3")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            variants.locator("summary").click()
        page.screenshot(path=str(tmp_path / "overview.png"))
        page.locator(".flow-link").first.click()
        assert page.locator("#step-0").evaluate("e=>e.open")
        pw.expect(page.locator("#inspector")).to_be_visible()
        assert page.locator("#inspect-body .question").count() > 0
        if kind in {"choice-table", "wide-table"}:
            table = page.locator("#inspect-body .choice-table")
            pw.expect(table).to_be_visible()
            assert table.locator("tbody tr").count() == (
                10 if kind == "choice-table" else 2
            )
            assert table.locator("thead th").count() == (
                3 if kind == "choice-table" else 12
            )
            assert page.locator("#inspector").evaluate(
                "e=>e.scrollWidth <= e.clientWidth"
            )
        assert page.locator(".dependency.active").count() > 0
        page.screenshot(path=str(tmp_path / "inspector.png"))
        page.keyboard.press("Escape")
        pw.expect(page.locator("#inspector")).to_be_hidden()
        page.locator("#search").fill("no-such-step-123456")
        pw.expect(page.locator("#match-count")).to_have_text(
            f"0 of {len(exp.workflow.steps)} steps"
        )
        page.locator("#search").fill("")
        page.locator("#expand").click()
        assert page.locator(".step").evaluate_all("els=>els.every(e=>e.open)")
        page.locator("#collapse").click()
        assert page.locator(".step").evaluate_all("els=>els.every(e=>!e.open)")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.evaluate("scrollTo(0,0)")
        page.screenshot(path=str(tmp_path / "report.png"))
        assert not errors and not external
        browser.close()
