"""Compare a local survey with its hosted preview: ``serve-local --compare-hosted``.

Local pages imitate hosted ones, and an imitation can be wrong without anything
erroring. So this walks both, the local page and the hosted preview link, the same
way: the same browser, viewport and answers, typed and clicked through each page's
own form. On every page it records what a respondent's browser saw:

- **layout:** the question container's size, its element count, canvases, inputs,
  and whether content sits below the Next button or below the first screen;
- **events:** each ``ep.log`` call, name and payload keys, read from the console
  echo hosted previews print (the local page prints the same);
- **errors:** console errors and uncaught exceptions;
- a screenshot of each side.

Then it reports what differs, page by page. Payload *values* are not compared
(scores and seeds vary between runs), nor is content built from shared state,
which the hosted survey and a fresh local run hold differently.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .check import CheckUnavailable
from .session import simulated_answer

VIEWPORT = {"width": 1280, "height": 900}

# Read in the page: the question's container, and where things sit.
_OBSERVE = """item => {
  const c = item.querySelector('.edsl-question-container') || item;
  const box = c.getBoundingClientRect();
  const next = document.querySelector('.edsl-next-button');
  const nextTop = next ? next.getBoundingClientRect().top : null;
  let below = 0;
  for (const el of c.querySelectorAll('*')) {
    const r = el.getBoundingClientRect();
    if (r.width && r.height && nextTop !== null && r.top >= nextTop) below += 1;
  }
  return {
    container_class: c.className || c.tagName.toLowerCase(),
    width: Math.round(box.width), height: Math.round(box.height),
    elements: c.querySelectorAll('*').length,
    // The classes author CSS and scripts target, in document order.
    edsl_classes: [...c.querySelectorAll('[class*="edsl-"]')]
      .flatMap(e => [...e.classList].filter(k => k.startsWith('edsl-'))),
    canvases: c.querySelectorAll('canvas').length,
    inputs: [...c.querySelectorAll('input,textarea,select,[role=radio],[role=checkbox]')]
      .map(i => (i.type || i.getAttribute('role') || i.tagName.toLowerCase()) + (i.offsetParent === null ? ':hidden' : '')),
    elements_below_next: below,
    bottom_below_first_screen: box.bottom > window.innerHeight,
    next_top: nextTop === null ? null : Math.round(nextTop),
  };
}"""

# A hidden input is filled the way survey scripts fill it: the native setter, then
# the events React listens for.
_SET_VALUE = """(el, value) => {
  const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
}"""


def preview_url(url: str) -> str:
    """The link with ``save_response=false``: a preview stores nothing and echoes ep.log."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "save_response"]
    query.append(("save_response", "false"))
    return urlunsplit(parts._replace(query=urlencode(query)))


def answers_for(survey, answers: dict | None) -> dict:
    """One value per question: ``answers`` where given, else EDSL's simulated answer."""
    answers = answers or {}
    out = {}
    for question in survey.questions:
        name = question.question_name
        if name in answers:
            value = answers[name]
            out[name] = value[0] if isinstance(value, list) and value and question.question_type != "checkbox" else value
        elif question.question_type in ("survey_message", "compute"):
            out[name] = None
        else:
            out[name] = simulated_answer(question)
    return out


def _fill(item, question, value) -> str | None:
    """Answer ``question`` through its form. Returns a note when it couldn't."""
    if value is None:
        return None
    qtype = question.question_type
    if qtype in ("multiple_choice", "linear_scale", "likert_five", "yes_no", "checkbox"):
        values = value if isinstance(value, list) else [value]
        for one in values:
            option = item.get_by_text(str(one), exact=True)
            if option.count() == 0:
                return f"no option labelled {one!r}"
            option.first.click()
        return None
    if qtype == "dropdown":
        choice = str(value[0] if isinstance(value, list) else value)
        search = item.get_by_role("combobox")
        search.click()
        search.fill(choice)
        # The list opens outside the question's element.
        option = item.page.get_by_role("option", name=choice, exact=True)
        try:
            option.first.click(timeout=3000)
        except Exception:
            search.press("Escape")  # an open list covers Next
            return f"no option labelled {choice!r}"
        return None
    visible = item.locator("textarea:visible, input:visible:not([type=radio]):not([type=checkbox])")
    if visible.count():
        visible.first.fill(str(value))
        return None
    hidden = item.locator("textarea, input:not([type=radio]):not([type=checkbox])")
    if hidden.count():
        hidden.first.evaluate(_SET_VALUE, str(value))
        return None
    return f"no input found for a {qtype} question"


def _current(page) -> str | None:
    # One call, so a re-render between "is there one?" and "which?" can't hang it.
    try:
        return page.eval_on_selector_all(
            "[data-question-name]", "els => els.length ? els[0].dataset.questionName : null")
    except Exception:
        return None


def walk(page, url: str, survey, answers: dict, *, label: str, shots: Path, settle: float = 1.5,
         timeout: float = 20.0, max_pages: int = 200, simulate=None) -> dict:
    """Open ``url`` and answer every page through its form, observing each.

    ``simulate(page, name)`` replaces the value in ``answers`` when it returns one."""
    pages, notes = [], []
    events: list[dict] = []
    errors: list[str] = []

    def on_console(message):
        if message.type == "info" and message.text.startswith("[ep.log]"):
            try:
                args = [a.json_value() for a in message.args]
            except Exception:
                args = message.text.split(" ", 2)
            payload = args[2] if len(args) > 2 else None
            events.append({"event_name": args[1] if len(args) > 1 else "",
                           "payload_keys": sorted(payload) if isinstance(payload, dict) else []})
        elif message.type == "error":
            errors.append(message.text[:500])

    page.on("console", on_console)
    page.on("pageerror", lambda exc: errors.append(f"uncaught: {str(exc)[:500]}"))
    page.goto(url)  # after listening, since the first question's hook runs right away

    try:
        page.wait_for_selector("[data-question-name]", timeout=timeout * 1000)
    except Exception:
        return {"pages": [], "notes": [f"{label}: no question appeared within {timeout:.0f}s"],
                "finished": False}
    for step in range(max_pages):
        name = _current(page)
        if name is None:
            break
        time.sleep(settle)  # let the hook draw and log
        question = survey.get(name)
        item = page.locator(f'[data-question-name="{name}"]').first
        shot = shots / f"{label}-{step:02d}-{name}.png"
        page.screenshot(path=str(shot), full_page=True)
        record = {"question": name, "type": question.question_type,
                  "layout": item.evaluate(_OBSERVE), "screenshot": str(shot)}
        record["events"], record["errors"] = events[:], errors[:]
        events.clear(); errors.clear()
        simulated = simulate(page, name) if simulate else None
        if simulated is not None:
            answers[name] = simulated
        trouble = _fill(item, question, answers.get(name))
        if trouble:
            notes.append(f"{label} {name}: {trouble}")
        page.click(".edsl-next-button")
        deadline = time.time() + timeout
        while time.time() < deadline and _current(page) == name:
            time.sleep(0.2)
        record["events"] += events  # what was logged as the page was left
        record["errors"] += errors
        events.clear(); errors.clear()
        pages.append(record)
        if _current(page) == name:
            alert = page.locator("[role=alert], .text-red-600, .text-red-500")
            text = alert.first.inner_text().strip() if alert.count() else ""
            notes.append(f"{label} {name}: Next didn't advance" + (f" ({text})" if text else ""))
            return {"pages": pages, "notes": notes, "finished": False}
    return {"pages": pages, "notes": notes, "finished": True}


def _differences(local: dict, hosted: dict, *, shows_state: bool = False) -> tuple[list[str], list[str]]:
    """What differs on one page: (differences, minor).

    Differences are what a respondent or an author's code would meet: the classes
    scripts and CSS target, canvases, inputs, content pushed below Next, events and
    errors. Minor: unclassed wrapper elements, which change between renderer
    releases, and sizes on pages that show shared state, which the two sides hold
    differently.
    """
    out, minor = [], []
    a, b = local["layout"], hosted["layout"]
    if a["container_class"] != b["container_class"]:
        out.append(f"script container is {a['container_class']!r} locally, {b['container_class']!r} hosted")
    if a["canvases"] != b["canvases"]:
        out.append(f"canvases: {a['canvases']} local, {b['canvases']} hosted")
    if a["inputs"] != b["inputs"]:
        out.append(f"inputs: {a['inputs']} local, {b['inputs']} hosted")
    if a["edsl_classes"] != b["edsl_classes"]:
        only_a = sorted(set(a["edsl_classes"]) - set(b["edsl_classes"]))
        only_b = sorted(set(b["edsl_classes"]) - set(a["edsl_classes"]))
        detail = f"only local {only_a}, only hosted {only_b}" if only_a or only_b else "same classes, different order or count"
        (minor if shows_state else out).append(f"edsl- classes differ: {detail}")
    elif a["elements"] != b["elements"]:
        minor.append(f"{abs(a['elements'] - b['elements'])} unclassed wrapper element(s) differ "
                     f"({a['elements']} local, {b['elements']} hosted); selectors on edsl- classes are unaffected")
    if bool(a["elements_below_next"]) != bool(b["elements_below_next"]):
        out.append(f"content below Next: {a['elements_below_next']} elements local, "
                   f"{b['elements_below_next']} hosted")
    if a["bottom_below_first_screen"] != b["bottom_below_first_screen"]:
        side = "locally" if a["bottom_below_first_screen"] else "hosted"
        (minor if shows_state else out).append(f"the question runs past the first screen only {side}")
    if abs(a["width"] - b["width"]) > 8:
        out.append(f"container width: {a['width']}px local, {b['width']}px hosted")
    if abs(a["height"] - b["height"]) > max(24, 0.15 * max(a["height"], b["height"])):
        (minor if shows_state else out).append(f"container height: {a['height']}px local, {b['height']}px hosted")
    names_a = [e["event_name"] for e in local["events"]]
    names_b = [e["event_name"] for e in hosted["events"]]
    if names_a != names_b:
        out.append(f"ep.log events: {names_a} local, {names_b} hosted")
    else:
        for x, y in zip(local["events"], hosted["events"]):
            if x["payload_keys"] != y["payload_keys"]:
                out.append(f"{x['event_name']} payload keys differ: "
                           f"only local {sorted(set(x['payload_keys']) - set(y['payload_keys']))}, "
                           f"only hosted {sorted(set(y['payload_keys']) - set(x['payload_keys']))}")
    if bool(local["errors"]) != bool(hosted["errors"]):
        side, errs = ("local", local["errors"]) if local["errors"] else ("hosted", hosted["errors"])
        out.append(f"console errors only {side}: {errs[:3]}")
    return out, minor


def compare(survey, local_url: str, hosted_url: str, *, answers: dict | None = None,
            screenshots: str | Path, settle: float = 1.5, channel: str | None = None,
            reads_state: set[str] | None = None, run=None) -> dict:
    """Walk both surveys with the same answers and report how their pages differ.

    With the local ``run``, simulated answers pick from the options each page
    displays, with earlier answers filled in; the hosted walk then reuses them."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        from edsl.utilities.optional_packages import playwright_command

        raise CheckUnavailable(
            f"--compare-hosted needs Playwright. Install it with: {playwright_command()}"
        ) from exc
    shots = Path(screenshots)
    shots.mkdir(parents=True, exist_ok=True)
    given = answers_for(survey, answers)
    hosted_url = preview_url(hosted_url)
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel=channel) if channel else p.chromium.launch()
        except Exception as exc:
            from edsl.utilities.optional_packages import browser_command

            raise CheckUnavailable(f"Couldn't start Chromium ({exc}). Run: {browser_command()}") from exc

        def simulate(page, name):
            if name in (answers or {}) or survey.get(name).question_type == "survey_message":
                return None
            return simulated_answer(run.rendered_question(page.get_attribute("body", "data-response-uuid")))

        walks = {}
        for label, url in (("local", local_url), ("hosted", hosted_url)):
            context = browser.new_context(viewport=VIEWPORT)
            # The local developer panel would narrow the page; start it closed.
            context.add_init_script("try { localStorage.setItem('ep-local-dev-open', '0') } catch (e) {}")
            page = context.new_page()
            walks[label] = walk(page, url, survey, given, label=label, shots=shots, settle=settle,
                                simulate=simulate if run is not None and label == "local" else None)
            context.close()
        browser.close()

    local, hosted = walks["local"], walks["hosted"]
    path_local = [r["question"] for r in local["pages"]]
    path_hosted = [r["question"] for r in hosted["pages"]]
    by_name = {r["question"]: r for r in hosted["pages"]}
    reads_state = reads_state or set()
    pages = []
    for record in local["pages"]:
        other = by_name.get(record["question"])
        if other is None:
            continue
        shows_state = record["question"] in reads_state
        diffs, minor = _differences(record, other, shows_state=shows_state)
        entry = {"question": record["question"], "type": record["type"],
                 "same": not diffs, "differences": diffs, "minor": minor,
                 "local": {k: record[k] for k in ("layout", "events", "errors", "screenshot")},
                 "hosted": {k: other[k] for k in ("layout", "events", "errors", "screenshot")}}
        if shows_state:
            entry["note"] = ("This page shows shared state. Hosted previews keep their own preview "
                             "state and a local comparison starts fresh, so its content can differ.")
        pages.append(entry)
    differing = [p["question"] for p in pages if not p["same"]]
    return {
        "same": not differing and path_local == path_hosted and local["finished"] and hosted["finished"],
        "hosted_url": hosted_url,
        "path": {"local": path_local, "hosted": path_hosted, "same": path_local == path_hosted},
        "pages_compared": len(pages),
        "pages_differing": differing,
        "pages": pages,
        "answers": {k: v for k, v in given.items() if v is not None},
        "notes": local["notes"] + hosted["notes"],
        "screenshots": str(shots),
    }
