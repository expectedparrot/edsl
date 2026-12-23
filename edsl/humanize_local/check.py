"""Automated checks for ``ep humanize serve-local --check``.

Opens the local survey in headless Chromium as one or more respondents, visits
every page they reach, and reports what a person would otherwise have to watch
for: hook errors, code the page blocks, ep.log problems, console errors, and
hooks that logged nothing. Each page is screenshotted.

Respondents advance in turns, one page each, so they read shared state the
others have written, as concurrent respondents would. Answers are EDSL's
simulated answers unless ``answers`` gives values: ``{question: value}`` for
everyone, or ``{question: [value per respondent]}``.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from .session import LocalHumanizeRun, LocalRunError, simulated_answer


class CheckUnavailable(RuntimeError):
    """Playwright or its browser isn't installed."""


def _answer_for(run: LocalHumanizeRun, name: str, index: int, answers: dict) -> Any:
    if name in answers:
        value = answers[name]
        return value[index % len(value)] if isinstance(value, list) and value else value
    question = run.survey.get(name)
    if question.question_type == "survey_message":
        return None
    return simulated_answer(question)


def run_check(
    run: LocalHumanizeRun,
    url: str,
    *,
    respondents: int = 1,
    answers: dict | None = None,
    screenshots: str | Path | None = None,
    settle: float = 1.0,
    channel: str | None = None,
    timeout_ms: int = 15000,
) -> dict:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise CheckUnavailable(
            "--check needs Playwright: pip install playwright && playwright install chromium"
        ) from exc

    answers = answers or {}
    shots = Path(screenshots) if screenshots else run.output_dir / "check"
    shots.mkdir(parents=True, exist_ok=True)
    pages_report: list[dict] = []
    warnings: list[str] = []

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel=channel) if channel else p.chromium.launch()
        except Exception as exc:
            raise CheckUnavailable(f"Couldn't start Chromium ({exc}). Run: playwright install chromium") from exc
        people = []
        for index in range(respondents):
            context = browser.new_context(viewport={"width": 1280, "height": 900})
            page = context.new_page()
            page.set_default_timeout(timeout_ms)
            console: list[str] = []
            page.on("console", lambda m, c=console: c.append(f"{m.type}: {m.text}") if m.type in ("error", "warning") else None)
            page.on("pageerror", lambda e, c=console: c.append(f"pageerror: {e}"))
            page.goto(url)
            page.wait_for_selector("body[data-response-uuid]")
            people.append({"index": index, "page": page, "console": console, "step": 0, "done": False,
                           "response": page.get_attribute("body", "data-response-uuid")})

        while not all(person["done"] for person in people):
            for person in people:
                if person["done"]:
                    continue
                page = person["page"]
                if page.get_attribute("body", "data-status") == "completed":
                    person["done"] = True
                    continue
                name = page.get_attribute("body", "data-question")
                page.wait_for_selector(f'body[data-hooks-done="{name}"]')
                time.sleep(settle)  # let hooks log and timers fire
                question = run.survey.get(name)
                events_before = {e["id"] for e in run.events(person["response"]) if e["question_name"] == name}
                problems = page.inner_text("#problems").strip()
                person["step"] += 1
                shot = shots / f"r{person['index'] + 1}-{person['step']:02d}-{name}.png"
                page.screenshot(path=str(shot), full_page=True)
                events = [e["event_name"] for e in run.events(person["response"]) if e["question_name"] == name]
                hooks = sorted(run.hooks(name))
                entry = {
                    "respondent": person["index"] + 1,
                    "question": name,
                    "type": question.question_type,
                    "hooks": hooks,
                    "events": events,
                    "problems": [line for line in problems.splitlines() if line.strip()],
                    "console": list(person["console"]),
                    "screenshot": str(shot),
                }
                person["console"].clear()
                if hooks and not events and not events_before:
                    warnings.append(
                        f"respondent {entry['respondent']}, {name}: its hook logged no events while the page was open"
                    )
                value = _answer_for(run, name, person["index"], answers)
                try:
                    result = run.submit(person["response"], name, value)
                    if result.get("error") and run.is_optional(name):
                        result = run.submit(person["response"], name, None, skip=True)
                except LocalRunError as exc:
                    result = {"error": str(exc)}
                entry["answer"] = value
                if result.get("error"):
                    entry["problems"].append(f"Answer {value!r} was refused: {result['error']}")
                    person["done"] = True
                pages_report.append(entry)
                page.reload()
                page.wait_for_selector("body[data-response-uuid]")
        browser.close()

    failing = [e for e in pages_report if e["problems"] or any(c.startswith(("error", "pageerror")) for c in e["console"])]
    return {
        "ok": not failing,
        "respondents": respondents,
        "pages_checked": len(pages_report),
        "pages_with_problems": len(failing),
        "warnings": warnings,
        "pages": pages_report,
        "shared_state": run.state_views(),
        "screenshots": str(shots),
    }
