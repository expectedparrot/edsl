"""Drive data-template rehearsals through independent real browser contexts."""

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
    reason="opt-in Playwright rehearsal",
)


@pytest.mark.parametrize(
    "template_name,case_name",
    [
        ("real-effort-tournament", "one-problem"),
        ("compensation-choice", "past-not-current-opponents"),
        ("dictator", "changed-endowment"),
        ("ultimatum", "reject"),
        ("impunity", "reject"),
        ("trust", "zero-transfer"),
        ("trust", "return-limit"),
        ("prisoners-dilemma", "ab"),
        ("battle-of-sexes", "bb"),
        ("public-goods", "mixed"),
        ("threshold-public-good", "missed-refund"),
        ("market-entry", "none"),
        ("minimum-effort", "dispersed"),
        ("first-price-auction", "tie-reversed-arrival"),
        ("second-price-auction", "reserve-sets-price"),
        ("all-pay-auction", "reserve-not-met"),
        ("procurement-auction", "no-trade"),
        ("beauty-contest", "tie"),
        ("public-goods-punishment", "targeted"),
        ("common-pool-resource", "depletion"),
        ("common-pool-resource", "two-groups"),
        ("gift-exchange", "reciprocate"),
        ("third-party-punishment", "floor-binding"),
        ("travelers-dilemma", "lower-second"),
        ("alternating-offers", "accept-first"),
        ("alternating-offers", "asymmetric-discount"),
        ("alternating-offers", "deadline"),
        ("risk-mpl", "single-switch"),
        ("risk-mpl", "scaled-repeated-groups"),
        ("time-mpl", "single-switch"),
        ("time-mpl", "front-end-delay"),
        ("sender-receiver", "independent-rounds"),
        ("sender-receiver", "literal-template-message"),
        ("belief-elicitation", "known-prior"),
        ("belief-elicitation", "asymmetric-prior"),
        ("information-cascade", "correct-cascade"),
        ("information-cascade", "independent-rounds"),
        ("peer-prediction", "reverse-arrival"),
        ("peer-prediction", "asymmetric-prior"),
        ("bertrand", "fractional-price"),
        ("posted-offer", "sell-out"),
        ("posted-offer", "budget-exclusion"),
        ("posted-offer", "independent-rounds"),
        ("call-market", "ties-reverse-arrival"),
        ("call-market", "rejected-orders-bound-price"),
        ("call-market", "independent-rounds"),
        ("continuous-double-auction", "cancel-and-reprice"),
        ("continuous-double-auction", "earlier-order-first"),
        ("continuous-double-auction", "cash-limited"),
        ("allais", "b-zero"),
        ("ellsberg", "independent-rounds"),
        ("bdm", "zero-cash"),
        ("bdm", "literal-item"),
        ("sequential-search", "recall-earlier"),
        ("sequential-search", "single-draw"),
        ("sequential-search", "negative-payoff"),
        ("tullock-contest", "equal-effort"),
        ("tullock-contest", "zero-endowment"),
        ("common-value-auction", "first-price"),
        ("common-value-auction", "second-price-tie"),
        ("common-value-auction", "negative-signals"),
        ("deferred-acceptance", "displacement-chain"),
        ("deferred-acceptance", "competing-first-choice"),
        ("serial-dictatorship", "reverse-priority"),
        ("serial-dictatorship", "all-unmatched"),
        ("multi-unit-auction", "uniform-competitive"),
        ("multi-unit-auction", "discriminatory-competitive"),
        ("multi-unit-auction", "fractional-grid"),
        ("dutch-auction", "pass-then-buy"),
        ("dutch-auction", "lower-price"),
        ("dutch-auction", "single-price-no-sale"),
        ("ascending-auction", "two-drop-tie"),
        ("ascending-auction", "single-price-tie"),
        ("ascending-auction", "opening-no-sale"),
        ("binarized-belief", "certain-red-correct"),
        ("binarized-belief", "last-winning-ticket"),
        ("binarized-belief", "first-losing-ticket"),
        ("costly-signaling", "high-signal"),
        ("costly-signaling", "no-offers-sunk-cost"),
        ("costly-signaling", "zero-grid"),
        ("quadratic-resource", "all-outside"),
        ("quadratic-resource", "zero-endowment"),
        ("quadratic-resource", "fractional-returns"),
        ("percentage-punishment", "no-punishment"),
        ("percentage-punishment", "cost-after-sanction"),
        ("percentage-punishment", "custom-linear-cost"),
        ("asset-market", "resale"),
        ("asset-market", "dividend-funds-next-buy"),
        ("asset-market", "unfunded-buy"),
    ],
)
def test_data_template_browser_rehearsal(template_name, case_name, tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    from edsl.workflows.templates import load_template
    from edsl.workflows.store import SQLiteWorkflowStore

    _, case = load_template(template_name).rehearsal(case_name)
    definition = tmp_path / "experiment.json"
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "edsl",
            "orchestration",
            "templates",
            "build",
            template_name,
            "--parameters",
            json.dumps(case.get("parameters", {})),
            "--output",
            str(definition),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(built.stdout)["status"] == "ok"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    root = tmp_path / "run"
    base = f"http://127.0.0.1:{port}"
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
    with (tmp_path / "server.log").open("w") as log:
        process = subprocess.Popen(command, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                assert process.poll() is None, (tmp_path / "server.log").read_text()
                try:
                    if httpx.get(base, timeout=0.5).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail("Browser experiment did not start")
            links = json.loads((root / "participant-links.json").read_text())
            with playwright.sync_playwright() as p:
                browser = p.chromium.launch()
                pages = {}
                errors = []
                for name, link in links.items():
                    page = browser.new_context(
                        viewport=(
                            {"width": 390, "height": 850}
                            if template_name == "multi-unit-auction"
                            else {"width": 1280, "height": 850}
                        )
                    ).new_page()
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(link)
                    pages[name] = page
                waiting_buyer = None
                if (template_name, case_name) == (
                    "continuous-double-auction",
                    "cancel-and-reprice",
                ):
                    waiting_buyer = pages["group-1-player-1"]
                    playwright.expect(
                        waiting_buyer.get_by_role("spinbutton")
                    ).to_be_visible()
                    waiting_buyer.get_by_role("spinbutton").fill("57")
                for response in case["responses"]:
                    if (
                        template_name == "dutch-auction"
                        and case_name == "pass-then-buy"
                        and response["step"] == "g1-r1-feedback"
                        and response["participant"] == "group-1-bidder-1"
                    ):
                        # Bidder 3 never submits or reloads: polling must retire
                        # its still-open offer and show the winner's feedback.
                        peer = pages["group-1-bidder-3"]
                        playwright.expect(peer.locator("form")).to_contain_text(
                            "Winner: Bidder 2."
                        )
                        playwright.expect(
                            peer.get_by_label("Buy", exact=True)
                        ).to_have_count(0)
                        peer.screenshot(
                            path=str(tmp_path / "withdrawn-offer.png"), full_page=True
                        )
                    page = pages[response["participant"]]
                    page.reload()
                    playwright.expect(
                        page.locator("button[type=submit]")
                    ).to_be_visible()
                    state = page.evaluate("fetch('/api/state').then(r=>r.json())")
                    task = next(
                        i for i in state["items"] if i["step"] == response["step"]
                    )
                    for check in case["checks"]:
                        if (check["step"], check["participant"]) != (
                            response["step"],
                            response["participant"],
                        ):
                            continue
                        for text in check.get("contains", []):
                            if page.locator(".round-result").count():
                                # The card restructures the authorized feedback text.
                                assert text in task["questions"][0]["question_text"]
                                playwright.expect(
                                    page.locator(".payoff-amount strong")
                                ).to_be_visible()
                            else:
                                playwright.expect(page.locator("form")).to_contain_text(
                                    text
                                )
                        for text in check.get("excludes", []):
                            playwright.expect(page.locator("form")).not_to_contain_text(
                                text
                            )
                        for text in check.get("observation_contains", []):
                            playwright.expect(
                                page.locator("#observation-text")
                            ).to_contain_text(text)
                        for text in check.get("observation_excludes", []):
                            playwright.expect(
                                page.locator("#observation-text")
                            ).not_to_contain_text(text)
                        for bounds in check.get("bounds", {}).values():
                            for field, attr in [
                                ("min_value", "min"),
                                ("max_value", "max"),
                            ]:
                                if field in bounds:
                                    assert (
                                        float(
                                            page.get_by_role(
                                                "spinbutton"
                                            ).get_attribute(attr)
                                        )
                                        == bounds[field]
                                    )
                    for invalid in case.get("reject", []):
                        if (invalid["step"], invalid["participant"]) == (
                            response["step"],
                            response["participant"],
                        ):
                            status = page.evaluate(
                                """async p => (await fetch('/api/items/'+p.id+'/submit', {
                                method:'POST',headers:{'Content-Type':'application/json','X-EDSL-Submit':'1'},
                                body:JSON.stringify({answers:p.answers,observation_id:p.observation_id})})).status""",
                                {
                                    "id": task["id"],
                                    "answers": invalid["answers"],
                                    "observation_id": task.get("observation", {}).get(
                                        "id"
                                    ),
                                },
                            )
                            assert status == 409
                    for question in task["questions"]:
                        value = response["answers"][question["question_name"]]
                        if question["question_type"] == "numerical":
                            page.get_by_role("spinbutton").fill(str(value))
                        elif question["question_type"] == "free_text":
                            page.get_by_role("textbox").fill(value)
                        elif question["question_type"] == "matrix":
                            assert page.evaluate(
                                "document.documentElement.scrollWidth <= window.innerWidth"
                            ), "Wide decision tables must scroll inside the form"
                            wrapper = page.locator(".matrix-wrap")
                            playwright.expect(wrapper).to_have_attribute(
                                "tabindex", "0"
                            )
                            if not (tmp_path / "matrix-form.png").exists():
                                page.screenshot(
                                    path=str(tmp_path / "matrix-form.png"),
                                    full_page=True,
                                )
                            for row, choice in value.items():
                                page.get_by_role(
                                    "radio", name=f"{row} — {choice}", exact=True
                                ).check()
                        elif question["question_type"] == "rank":
                            if not (tmp_path / "rank-form.png").exists():
                                page.screenshot(
                                    path=str(tmp_path / "rank-form.png"), full_page=True
                                )
                            if (
                                template_name == "deferred-acceptance"
                                and case_name == "competing-first-choice"
                            ):
                                for rank, option in enumerate(
                                    ["North", "North", "East", "Unmatched"], 1
                                ):
                                    page.get_by_role(
                                        "combobox", name=f"Rank {rank}", exact=True
                                    ).select_option(label=option)
                                assert page.locator("form").evaluate(
                                    "form=>!form.checkValidity()"
                                )
                            for index, option in enumerate(value, 1):
                                page.get_by_role(
                                    "combobox", name=f"Rank {index}", exact=True
                                ).select_option(label=str(option))
                        elif question["question_type"] == "budget":
                            if not (tmp_path / "budget-form.png").exists():
                                page.screenshot(
                                    path=str(tmp_path / "budget-form.png"),
                                    full_page=True,
                                )
                            for target, amount in value.items():
                                if (
                                    task.get("response_constraints", {})
                                    .get(question["question_name"], {})
                                    .get("whole_numbers")
                                ):
                                    playwright.expect(
                                        page.get_by_role(
                                            "spinbutton", name=target, exact=True
                                        )
                                    ).to_have_attribute("step", "1")
                                page.get_by_role(
                                    "spinbutton", name=target, exact=True
                                ).fill(str(amount))
                        elif question["question_type"] in {
                            "multiple_choice",
                            "yes_no",
                            "linear_scale",
                        }:
                            if (
                                question["question_options"] == ["Continue"]
                                and len(task["questions"]) == 1
                            ):
                                playwright.expect(
                                    page.get_by_role(
                                        "button", name="Continue", exact=True
                                    )
                                ).to_be_visible()
                            else:
                                page.get_by_role(
                                    "radio", name=str(value), exact=True
                                ).check()
                        else:
                            pytest.fail("Add a browser driver for this decision widget")
                    if (
                        template_name
                        in {
                            "allais",
                            "ellsberg",
                            "bdm",
                            "ascending-auction",
                            "dutch-auction",
                        }
                        and not (tmp_path / "choice-form.png").exists()
                    ):
                        page.screenshot(
                            path=str(tmp_path / "choice-form.png"), full_page=True
                        )
                    page.locator("button[type=submit]").click()
                    page.wait_for_function(
                        """async id => !(await (await fetch('/api/state')).json()).items.some(i=>i.id===id)""",
                        arg=task["id"],
                    )
                    if (
                        waiting_buyer is not None
                        and response["participant"] == "group-1-player-3"
                        and response["step"].endswith(
                            ("action-1", "action-2", "action-3")
                        )
                    ):
                        expected_ask = {
                            "Post": (
                                "Open asks: O1 at 50;"
                                if response["answers"]["price"] == 50
                                else "Open asks: O2 at 30;"
                            ),
                            "Cancel": "Open asks: none",
                        }[response["answers"]["action"]]
                        playwright.expect(
                            waiting_buyer.locator("#observation-text")
                        ).to_contain_text(expected_ask)
                        playwright.expect(
                            waiting_buyer.get_by_role("spinbutton")
                        ).to_have_value("57")
                        if response["step"].endswith("action-3"):
                            waiting_buyer.screenshot(
                                path=str(tmp_path / "live-market.png"), full_page=True
                            )
                assert not errors
                page.screenshot(path=str(tmp_path / "completed.png"), full_page=True)
                browser.close()
            store = SQLiteWorkflowStore(root / "workflow.sqlite")
            assert store.instance_status("experiment") == "completed"
            for check in case["checks"]:
                recorded = store.read_recorded_item(
                    root / "workflow.sqlite",
                    "experiment",
                    check["step"],
                    check["participant"],
                )
                assert recorded["status"] == check.get("status", "completed")
                if recorded["status"] == "skipped":
                    assert recorded["survey"] is None
                    assert recorded["answers"] is None
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
