import gzip
import hashlib
import json
import os
from pathlib import Path
from copy import deepcopy
from uuid import uuid4

import pytest
from click.testing import CliRunner

from edsl import (
    QuestionCheckBox,
    QuestionFreeText,
    QuestionMultipleChoice,
    QuestionNumerical,
    Results,
    Survey,
)
from edsl.__main__ import app
from edsl.instructions import Instruction
from edsl.surveys.offline.snapshot import read_html


@pytest.fixture
def renderer_release(tmp_path, monkeypatch):
    """A small pinned release for non-browser export and cache tests."""
    from edsl.surveys.offline import renderer

    files = {
        "app.respond.js.gz": gzip.compress(b"/* test renderer */"),
        "app.respond.css.gz": gzip.compress(b"/* test styles */"),
        "app.jakarta.ttf": b"test-font",
        "app.jakarta.LICENSE": b"test-notice",
    }
    manifest = {
        "release": renderer.RELEASE,
        "renderer_contract": 1,
        "archive_contract": 1,
        "assets": {
            name: {
                "url": name,
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            for name, data in files.items()
        },
    }
    files["manifest.json"] = json.dumps(manifest).encode()
    monkeypatch.setattr(renderer, "cache_dir", str(tmp_path / "cache"))
    monkeypatch.setattr(
        renderer, "MANIFEST_SHA256", hashlib.sha256(files["manifest.json"]).hexdigest()
    )
    monkeypatch.setattr(renderer, "_download", lambda name, limit: files[name])
    return files


@pytest.fixture(autouse=True)
def local_renderer_for_unit_tests(request):
    # Browser acceptance runs use the real pinned Coopr release.
    if not os.environ.get("EDSL_OFFLINE_BROWSER"):
        request.getfixturevalue("renderer_release")


def test_renderer_cache_and_failed_download(tmp_path, renderer_release, monkeypatch):
    from edsl.surveys.offline import renderer

    output = tmp_path / "survey.html"
    survey = instrument()
    survey.to_offline_html(output)
    original = output.read_bytes()
    name = "app.respond.js.gz"
    cached = Path(renderer.cache_dir) / "offline-renderers" / renderer.RELEASE / name
    assert cached.read_bytes() == renderer_release[name]
    with monkeypatch.context() as patch:
        patch.setattr(
            renderer, "_download", lambda *args: pytest.fail("unexpected download")
        )
        survey.to_offline_html(tmp_path / "cached.html")
    cached.write_bytes(b"bad cache")
    renderer_release[name] = b"wrong download"
    with pytest.raises(renderer.RendererError, match="SHA-256 mismatch"):
        survey.to_offline_html(output)
    assert output.read_bytes() == original


def invoke(*args, code=0):
    result = CliRunner().invoke(app, ["surveys", *map(str, args)])
    assert result.exit_code == code, result.stdout or repr(result.exception)
    return json.loads(result.stdout)["data" if code == 0 else "error"]


def instrument():
    survey = Survey(
        [
            Instruction(name="intro", text="Read each question aloud."),
            QuestionMultipleChoice(
                question_name="consent",
                question_text="Participate?",
                question_options=["Yes", "No"],
            ),
            QuestionNumerical(
                question_name="age", question_text="Age?", min_value=0, max_value=120
            ),
            QuestionCheckBox(
                question_name="pets",
                question_text="Pets at age {{ age.answer }}?",
                question_options=["Dog", "Cat", "Fish"],
                min_selections=1,
                max_selections=2,
            ),
            QuestionFreeText(question_name="note", question_text="Other notes?"),
        ],
        questions_to_randomize=["pets"],
    )
    survey.add_stop_rule("consent", "{{ consent.answer }} == 'No'")
    survey.add_skip_rule("pets", "{{ age.answer }} < 18")
    return survey


@pytest.fixture
def exported(tmp_path):
    source = tmp_path / "household.ep"
    html = tmp_path / "field.html"
    instrument().git.save(source, sync_coop=False)
    info = invoke("export-offline", source, "-o", html, "--survey-id", "household")
    return html, {k: info[k] for k in ["survey_id", "survey_version"]}


def collection(identity):
    time = "2026-08-20T09:10:00.000Z"
    session = {
        **identity,
        "session_id": str(uuid4()),
        "fieldworker_id": "FW01",
        "status": "completed",
        "started_at": time,
        "completed_at": time,
        "answers": {"consent": "No"},
        "current_question": None,
        "draft": None,
        "question_order": ["consent", "age", "pets", "note"],
        "option_order": {"consent": ["Yes", "No"], "pets": ["Fish", "Cat", "Dog"]},
    }
    return {
        **identity,
        "format": "edsl.offline-archive",
        "schema_version": 1,
        "exported_at": time,
        "fieldworker_id": "FW01",
        "session_count": 1,
        "sessions": [session],
    }


def test_html_round_trip_and_local_merge(exported, tmp_path):
    html, identity = exported
    restored = tmp_path / "restored.ep"
    invoke("import-offline", html, "-o", restored)
    assert Survey.git.load(restored, sync_coop=False) == instrument()
    archive = tmp_path / "field.json"
    data = collection(identity)
    s = data["sessions"][0]
    data["sessions"].append(
        dict(
            s,
            session_id=str(uuid4()),
            status="abandoned",
            completed_at=None,
            answers={},
            current_question="consent",
            draft="Yes",
        )
    )
    data["session_count"] = len(data["sessions"])
    archive.write_text(json.dumps(data))
    destination = tmp_path / "results.ep"
    args = ["import-offline", html, archive, "-o", destination]
    assert invoke(*args, "--dry-run")["new"] == 1 and not destination.exists()
    receipt = invoke(*args)
    assert (receipt["imported"], receipt["unfinished"]) == (1, 1)
    row = Results.git.load(destination, sync_coop=False)[0]
    assert row.agent.name == s["session_id"]
    assert row.agent.traits["fieldworker_id"] == "FW01"
    assert row.metadata["started_at"] == s["started_at"]
    assert row.answer["consent"] == "No" and row.answer["age"] is None
    assert row["raw_model_response"]["age_question_presented"] is False
    original = destination.read_bytes()
    assert invoke(*args)["duplicates"] == 1
    assert destination.read_bytes() == original

    other = tmp_path / "second.json"
    second = collection(identity)
    second["sessions"][0].update(
        fieldworker_id="FW02", answers={"consent": "Yes", "age": 13, "note": "Hello."}
    )
    other.write_text(json.dumps(second))
    receipt = invoke("import-offline", html, archive, other, "-o", destination)
    assert (receipt["result_count"], receipt["imported"], receipt["duplicates"]) == (
        2,
        1,
        1,
    )
    assert (
        Results.git.load(destination, sync_coop=False)[1].agent.traits["fieldworker_id"]
        == "FW02"
    )
    original = destination.read_bytes()
    second["sessions"][0]["answers"]["age"] = 15
    other.write_text(json.dumps(second))
    details = invoke("import-offline", html, other, "-o", destination, code=5)[
        "details"
    ][0]
    assert details["conflicting_session_ids"] == [second["sessions"][0]["session_id"]]
    assert destination.read_bytes() == original


def test_invalid_archives_are_atomic(exported, tmp_path):
    html, identity = exported
    good = collection(identity)
    pairs = [
        ("survey_version", "0" * 64),
        ("answers", {"consent": "Yes"}),
        ("session_id", "oops"),
        ("draft", "orphan"),
        ("started_at", "2026-13-22T00:00:00.000Z"),
        ("option_order", {"consent": ["No", "Yes"], "pets": ["Dog", "Cat", "Fish"]}),
        ("answers", {"consent": "No", "age": 10}),
        ("question_order", []),
    ]
    valid_path = tmp_path / "valid.json"
    valid_path.write_text(json.dumps(good))
    bad_path = tmp_path / "bad.json"
    out = tmp_path / "results.ep"
    for key, value in pairs:
        bad = deepcopy(good)
        bad["sessions"][0][key] = value
        bad_path.write_text(json.dumps(bad))
        detail = invoke(
            "import-offline", html, valid_path, bad_path, "-o", out, code=5
        )["details"][0]
        assert detail["invalid_archives"] and not out.exists()
    bad = deepcopy(good)
    bad["schema_version"] = 99
    bad_path.write_text(json.dumps(bad))
    assert invoke("import-offline", html, bad_path, "-o", out, code=5)["details"][0][
        "invalid_archives"
    ]


def test_upload_keeps_good_interviews(exported):
    from edsl.surveys.offline.archive import check_upload

    spec = read_html(exported[0])[1]
    data = collection({key: spec[key] for key in ("survey_id", "survey_version")})
    good = data["sessions"][0]
    bad = [dict(deepcopy(good), session_id=str(uuid4())) for _ in range(3)]
    bad[0]["completed_at"] = "2000-01-01T00:00:00.000Z"
    bad[1]["answers"] = {"consent": "private words"}
    bad[2]["started_at"] = "private words"
    data.update(sessions=[*bad, good], session_count=4)
    accepted, rejected = check_upload(data, spec)
    assert [s.session_id for s in accepted] == [good["session_id"]]
    assert [r["session_id"] for r in rejected] == [s["session_id"] for s in bad]
    assert "private words" not in json.dumps(rejected)
    for change in (
        {"session_count": 3},
        {"survey_version": "f" * 64},
        {"sessions": [good, good], "session_count": 2},
        {"sessions": [{}], "session_count": 1},
    ):
        with pytest.raises(ValueError):
            check_upload({**data, **change}, spec)


def test_compatibility_snapshot_and_script_escaping(tmp_path):
    from edsl import QuestionInterview
    from edsl.surveys.offline.snapshot import snapshot

    survey = Survey(
        [
            QuestionInterview.example(),
            QuestionFreeText(question_name="q", question_text="{{ scenario.name }}"),
        ]
    )
    out = tmp_path / "field.html"
    out.write_text("keep this")
    with pytest.raises(ValueError, match="interview"):
        survey.to_offline_html(out)
    assert out.read_text() == "keep this"
    q = QuestionFreeText(question_name="q", question_text="Literal </script> & <text>")
    survey = Survey([q])
    receipt = survey.to_offline_html(out, survey_id="stable")
    assert "Literal </script>" not in out.read_text()
    assert read_html(out)[0] == survey
    assert (
        snapshot(survey, survey_id="stable")["survey_version"]
        == receipt["survey_version"]
    )
    assert (
        snapshot(instrument(), survey_id="stable")["survey_version"]
        != receipt["survey_version"]
    )
    out.write_text(out.read_text().replace("Literal ", "Changed "))
    with pytest.raises(ValueError, match="does not match"):
        read_html(out)
    with pytest.raises(ValueError, match="templating"):
        Survey(
            [QuestionFreeText(question_name="q", question_text="{{ scenario.text }}")]
        ).to_offline_html(out)
    assert (
        invoke("offline-archive-schema")["$defs"]["Session"]["additionalProperties"]
        is False
    )


def test_browser_fieldwork(exported, tmp_path):
    """Opt-in browser acceptance test. The browser opens only a local file."""
    import csv
    import os

    channel = os.environ.get("EDSL_OFFLINE_BROWSER")
    if not channel:
        pytest.skip("Set EDSL_OFFLINE_BROWSER=chrome to run the installed browser.")
    playwright = pytest.importorskip("playwright.sync_api")
    html, identity = exported
    archived = tmp_path / "archive.json"
    final = tmp_path / "final.json"
    csv_file = tmp_path / "answers.csv"
    requests = []
    errors = []

    with playwright.sync_playwright() as p, p.chromium.launch(
        channel=channel
    ) as browser:

        def open_file():
            ctx = browser.new_context(offline=True)
            page = ctx.new_page()
            page.set_default_timeout(4000)
            page.on("request", lambda req: requests.append(req.url))
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(html.as_uri())
            return ctx, page

        def download(page, label, path):
            with page.expect_download() as pending:
                page.get_by_role("button", name=label, exact=True).click()
            pending.value.save_as(path)

        ctx, page = open_file()
        guide = page.locator("#import-guide")
        guide.locator("summary").click()
        assert page.locator("#export-command").inner_text() == (
            "ep surveys export-offline survey.ep -o './field.html' --title 'household' --survey-id 'household'"
        )
        assert page.locator("#restore-command").inner_text() == (
            "ep surveys import-offline './field.html' -o restored-survey.ep"
        )
        assert page.locator("#preview-command").inner_text() == (
            "ep surveys import-offline './field.html' './fieldworker_archive.json' -o responses.ep --dry-run"
        )
        page.get_by_label("Fieldworker ID").fill("FW01")
        page.get_by_role("button", name="Start new interview", exact=True).click()
        assert guide.is_hidden()
        page.get_by_text("No", exact=True).click()
        page.get_by_text("Next", exact=True).click()
        page.get_by_role("button", name="Start new interview", exact=True).click()
        page.get_by_text("Yes", exact=True).click()
        page.get_by_text("Next", exact=True).click()
        page.locator(".edsl-question input").fill("150")
        page.get_by_text("Next", exact=True).click()
        assert "120" in page.locator(".edsl-error").inner_text()
        page.locator(".edsl-question input").fill("25")
        page.go_back()
        download(page, "Export session archive", archived)
        assert "household_FW01_" in page.locator("#import-command").inner_text()
        assert "verify" in page.locator("#backup-status").inner_text()
        ctx.close()

        ctx, page = open_file()
        page.locator("#file").set_input_files(archived)
        page.get_by_text("Imported 2, skipped 0, conflicting 0.", exact=True).wait_for()
        assert "'./archive.json'" in page.locator("#import-command").text_content()
        page.locator("#file").set_input_files(archived)
        page.get_by_text("Imported 0, skipped 2, conflicting 0.", exact=True).wait_for()
        page.get_by_text("Resume", exact=True).click()
        assert page.locator(".edsl-question input").input_value() == "25"
        page.get_by_text("Next", exact=True).click()
        assert page.get_by_text("Pets at age 25?", exact=True).is_visible()
        page.get_by_text("Dog", exact=True).click()
        page.get_by_text("Next", exact=True).click()
        page.locator(".edsl-question textarea").fill('Visit, "again"\nsoon.')
        page.get_by_text("Next", exact=True).click()
        page.get_by_text("View responses", exact=True).first.click()
        assert page.get_by_text('"No"', exact=True).is_visible()
        page.get_by_text("Return to dashboard", exact=True).click()
        page.get_by_label("Fieldworker ID").fill("FW02")
        page.get_by_role("button", name="Start new interview", exact=True).click()
        page.get_by_text("Yes", exact=True).click()
        page.get_by_text("Next", exact=True).click()
        page.locator(".edsl-question input").fill("17")
        page.get_by_text("Next", exact=True).click()
        page.locator(".edsl-question textarea").fill("Visit")
        # The before-rule skips pets for a minor.
        assert page.locator(".edsl-question textarea").is_visible()
        page.get_by_text("Next", exact=True).click()
        page.get_by_role("button", name="Start new interview", exact=True).click()
        page.go_back()
        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_text("Abandon", exact=True).click()
        download(page, "Export responses as CSV", csv_file)
        download(page, "Export session archive", final)
        page.locator("#file").set_input_files(archived)
        page.get_by_text(
            "Imported 0, skipped 1, conflicting 1.", exact=False
        ).wait_for()
        assert "4 total" in page.locator("#collection").inner_text()
        ctx.close()
    assert requests and all(url.startswith(("file:", "data:")) for url in requests)
    assert not errors
    with csv_file.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 3 and rows[1]["note"] == 'Visit, "again"\nsoon.'
    data = json.loads(final.read_text())
    assert [s["status"] for s in data["sessions"]] == [
        "completed",
        "completed",
        "completed",
        "abandoned",
    ]
    assert data["sessions"][2]["fieldworker_id"] == "FW02"
    output_file = tmp_path / "merged.ep"
    receipt = invoke("import-offline", html, final, "-o", output_file)
    assert (receipt["imported"], receipt["unfinished"]) == (3, 1)
    assert Results.git.load(output_file, sync_coop=False)[1].answer["pets"] == ["Dog"]


def test_permuted_block_and_scoped_instructions(tmp_path):
    from edsl.instructions import ChangeInstruction
    from edsl.surveys.offline.archive import Session, check_session

    a, b, c = [
        QuestionFreeText(question_name=n, question_text=n.upper()) for n in "abc"
    ]
    survey = Survey(
        [
            Instruction(name="intro", text="First only"),
            a,
            ChangeInstruction(drop=["intro"]),
            b,
            c,
        ]
    )
    survey.randomize_question_order("pair", ["b", "c"])
    html = tmp_path / "block.html"
    identity = survey.to_offline_html(html)
    restored, spec = read_html(html)
    assert spec["plan"]["questions"]["a"]["instructions"] == ["First only"]
    assert spec["plan"]["questions"]["b"]["instructions"] == []
    data = collection({k: identity[k] for k in ["survey_id", "survey_version"]})
    s = data["sessions"][0]
    s.update(
        question_order=["a", "c", "b"],
        option_order={},
        answers={"a": "A", "b": "B", "c": "C"},
    )
    check_session(Session(**s), spec)
    archive = tmp_path / "sessions.json"
    archive.write_text(json.dumps(data))
    output_file = tmp_path / "block_results.ep"
    invoke("import-offline", html, archive, "-o", output_file)
    result = Results.git.load(output_file, sync_coop=False)
    assert result.survey == restored and result[0]["randomization"][
        "exposure_order"
    ] == ["a", "c", "b"]
    s.update(question_order=["b", "c", "a"])
    with pytest.raises(ValueError, match="question block"):
        check_session(Session(**s), spec)


def test_forward_rules_match_edsl(tmp_path):
    from edsl.surveys.offline.archive import Session, check_session
    from edsl.surveys.base import EndOfSurvey

    first, middle, last = [
        QuestionFreeText(question_name=k, question_text=k)
        for k in ("first", "middle", "last")
    ]
    survey = Survey([first, middle, last])
    survey.add_rule("first", "{{ first.answer }} in ['jump', 'stop']", "last")
    survey.add_stop_rule("first", "{{ first.answer }} == 'stop'")
    html = tmp_path / "route.html"
    survey.to_offline_html(html)
    _, spec = read_html(html)
    data = collection({k: spec[k] for k in ["survey_id", "survey_version"]})[
        "sessions"
    ][0]
    for answer in ["jump", "stop", "continue"]:
        item = survey.next_question("first", {"first.answer": answer})
        cursor = None if item is EndOfSurvey else item.name
        s = dict(
            data,
            answers={"first": answer},
            question_order=survey.question_names,
            option_order={},
            current_question=cursor,
            status="completed" if cursor is None else "in_progress",
            completed_at=data["completed_at"] if cursor is None else None,
        )
        check_session(Session(**s), spec)


def test_respondent_gallery_offline(tmp_path):
    import os
    from examples.offline_question_gallery import library_survey
    from edsl.surveys.offline.snapshot import TYPE_FIELDS

    html = tmp_path / "gallery.html"
    library_survey().to_offline_html(html)
    survey, _ = read_html(html)
    assert {q.question_type for q in survey.questions} == set(TYPE_FIELDS)
    channel = os.environ.get("EDSL_OFFLINE_BROWSER")
    if not channel:
        pytest.skip("Set EDSL_OFFLINE_BROWSER=chrome for the respondent gallery.")
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p, p.chromium.launch(
        channel=channel
    ) as browser:
        page = browser.new_page(offline=True)
        page.set_default_timeout(3000)
        errors, external = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on(
            "request",
            lambda r: (
                external.append(r.url)
                if r.url.startswith(("https:", "http:"))
                else None
            ),
        )
        page.goto(html.as_uri())
        page.get_by_label("Fieldworker ID").fill("tester")
        page.locator("#start").click()
        for q in survey.questions:
            name, kind = q.name, q.question_type
            area = page.locator(f'[data-question-name="{name}"]')
            assert area.count() or not errors, errors
            area.wait_for()
            assert not page.locator("#fieldwork").is_visible()
            assert not page.get_by_text("Save and exit", exact=True).is_visible()
            if kind in {
                "multiple_choice",
                "likert_five",
                "linear_scale",
                "yes_no",
                "multiple_choice_with_other",
            }:
                area.locator("label.edsl-option").nth(
                    1 if kind == "yes_no" else 0
                ).click()
            elif kind in {"checkbox", "checkbox_with_other", "top_k"}:
                area.locator("label.edsl-option").first.click()
                if kind == "top_k":
                    area.locator("label.edsl-option").nth(1).click()
            elif kind == "dropdown":
                area.get_by_placeholder("Type to search...").fill("Bookbinding")
                page.get_by_role("option", name="Bookbinding").click()
            elif kind in {"list", "free_text"}:
                area.locator("textarea").fill("One\nTwo")
            elif kind in {
                "numerical",
                "numerical_range",
                "budget",
                "dict",
                "email",
                "url",
            }:
                values = {
                    "numerical": ["45"],
                    "numerical_range": ["5", "20"],
                    "budget": ["20", "30", "50"],
                    "dict": ["Middlemarch", "3"],
                    "email": ["test@example.org"],
                    "url": ["example.org"],
                }
                for i, value in enumerate(values[kind]):
                    area.locator("input:visible").nth(i).fill(value)
            elif kind in {"matrix", "checkbox_matrix"}:
                for row in area.locator("table:visible tbody tr").all():
                    row.locator("label").first.click()
            elif kind in {"date", "date_time"}:
                area.locator(".edsl-date-trigger").click()
                page.get_by_text("15", exact=True).last.click()
                if kind == "date_time":
                    area.locator("input[type=time]").fill("11:30")
            page.get_by_role("button", name="Next", exact=True).click()
            try:
                area.wait_for(state="detached")
            except playwright.TimeoutError:
                pytest.fail(
                    f"{kind} did not submit: {area.inner_text()}, {errors}, {page.locator('.edsl-error').all_text_contents()}"
                )
        file = tmp_path / "collection.json"
        with page.expect_download() as dl:
            page.get_by_role("button", name="Export session archive").click()
        dl.value.save_as(file)
        assert not errors and not external
        page.locator("#file").set_input_files(file)
        page.get_by_text("Imported 0, skipped 1, conflicting 0.", exact=True).wait_for()
    destination = tmp_path / "gallery.ep"
    assert invoke("import-offline", html, file, "-o", destination)["imported"] == 1
    answers = Results.git.load(destination, sync_coop=False)[0].answer
    assert answers["book"] == {"title": "Middlemarch", "copies": 3}
    assert answers["ticket"] == {"min": 5, "max": 20}
    assert answers["thanks"] == "continued"
    assert len(answers) == len(TYPE_FIELDS)


@pytest.fixture
def offline_chrome():
    import os

    channel = os.environ.get("EDSL_OFFLINE_BROWSER")
    if not channel:
        pytest.skip("Set EDSL_OFFLINE_BROWSER=chrome to run the installed browser.")
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p:
        yield p.chromium, channel


def test_browser_crash_recovery(exported, tmp_path, offline_chrome):
    from playwright.sync_api import Error

    html, _ = exported
    chromium, channel = offline_chrome
    profile = tmp_path / "browser-profile"

    def reopen():
        context = chromium.launch_persistent_context(
            profile, channel=channel, offline=True
        )
        page = context.pages[0]
        page.goto(html.as_uri())
        page.wait_for_selector("#fieldwork:not([inert])")
        return context, page

    context, page = reopen()
    page.get_by_label("Fieldworker ID").fill("FW13")
    page.get_by_role("button", name="Start new interview", exact=True).click()
    page.get_by_text("No", exact=True).click()
    page.get_by_text("Next", exact=True).click()
    page.get_by_role("button", name="Start new interview", exact=True).click()
    page.get_by_text("Yes", exact=True).click()
    page.get_by_text("Next", exact=True).click()
    page.locator(".edsl-question input").fill("42")

    # A second tab cannot replace the first tab's local copy.
    other = context.new_page()
    other.goto(html.as_uri())
    other.get_by_text(
        "Browser recovery is unavailable in this tab.", exact=False
    ).first.wait_for()
    other.get_by_label("Fieldworker ID").fill("OTHER")
    other.close()

    # Crash the renderer without running the survey's navigation or unload handlers.
    with page.expect_event("crash"):
        try:
            context.new_cdp_session(page).send(
                "Page.navigate", {"url": "chrome://crash"}
            )
        except Error:
            pass
    context.close()

    context, page = reopen()
    assert page.get_by_label("Fieldworker ID").input_value() == "FW13"
    assert (
        "2 total · 1 completed · 1 in progress"
        in page.locator("#collection").inner_text()
    )
    assert "last verified JSON backup" in page.locator("#backup-status").inner_text()
    page.get_by_text("Resume", exact=True).click()
    assert page.locator(".edsl-question input").input_value() == "42"

    # A full cache preserves its last successful save. JSON still captures newer work.
    page.evaluate(
        """() => { Storage.prototype.setItem = () => { throw new DOMException('Full', 'QuotaExceededError'); }; }"""
    )
    page.locator(".edsl-question input").fill("43")
    assert page.locator("#recovery-alert").is_visible()
    page.go_back()
    archive = tmp_path / "current.json"
    with page.expect_download() as download:
        page.get_by_role("button", name="Export session archive", exact=True).click()
    download.value.save_as(archive)
    assert json.loads(archive.read_text())["sessions"][1]["draft"] == "43"
    context.close()

    context, page = reopen()
    page.get_by_text("Resume", exact=True).click()
    assert page.locator(".edsl-question input").input_value() == "42"
    page.go_back()
    page.once("dialog", lambda d: d.accept())
    page.get_by_text("Clear local collection", exact=True).click()
    context.close()
    context, page = reopen()
    assert "0 total" in page.locator("#collection").inner_text()
    assert page.get_by_label("Fieldworker ID").input_value() == ""
    context.close()


def test_damaged_interview_and_backward_clock(exported, tmp_path, offline_chrome):
    html, _ = exported
    chromium, channel = offline_chrome
    with chromium.launch(channel=channel) as browser:
        page = browser.new_context(offline=True).new_page()
        page.goto(html.as_uri())
        page.get_by_label("Fieldworker ID").fill("FW")

        def interview():
            page.get_by_role("button", name="Start new interview", exact=True).click()
            page.get_by_text("No", exact=True).click()
            page.get_by_text("Next", exact=True).click()

        def saved():
            return json.loads(
                page.evaluate("localStorage.getItem(localStorage.key(0))")
            )

        page.get_by_role("button", name="Start new interview", exact=True).click()
        page.get_by_text("No", exact=True).click()
        page.evaluate(
            """() => { const real = Date; window.Date = class extends real {
            constructor(...a) { a.length ? super(...a) : super(real.now() - 3600000); }
        }; }"""
        )
        page.get_by_text("Next", exact=True).click()
        page.reload()
        page.get_by_text("1 total · 1 completed", exact=False).wait_for()
        clock = saved()["archive"]["sessions"][0]
        assert clock["completed_at"] == clock["started_at"]

        interview()
        record = saved()
        bad = record["archive"]["sessions"][0]
        bad["completed_at"] = "2000-01-01T00:00:00.000Z"
        page.evaluate(
            "raw => localStorage.setItem(localStorage.key(0), raw)", json.dumps(record)
        )
        page.reload()
        page.get_by_text("1 damaged interview(s)", exact=False).wait_for()
        assert "1 total · 1 completed" in page.locator("#collection").inner_text()
        # Saving new work keeps the damaged one, across another reload too.
        interview()
        assert saved()["damaged"] == [bad]
        page.reload()
        page.get_by_text("2 total · 2 completed", exact=False).wait_for()
        assert saved()["damaged"] == [bad]
        with page.expect_download() as download:
            page.get_by_role("button", name="Export damaged interviews (1)").click()
        output = tmp_path / "damaged.json"
        download.value.save_as(output)
        assert json.loads(output.read_text()) == [bad]
        page.once("dialog", lambda d: d.accept())
        page.get_by_text("Clear local collection", exact=True).click()
        assert page.locator("#export-damaged").is_hidden()


def test_browser_storage_denied_or_corrupt(exported, offline_chrome):
    html, _ = exported
    chromium, channel = offline_chrome
    with chromium.launch(channel=channel) as browser:
        for corrupt in [False, True]:
            context = browser.new_context(offline=True)
            if not corrupt:
                context.add_init_script(
                    """Object.defineProperty(window, 'localStorage', {
                    get() { throw new DOMException('Denied', 'SecurityError'); }
                });"""
                )
            page = context.new_page()
            page.goto(html.as_uri())
            if corrupt:
                page.get_by_label("Fieldworker ID").fill("original")
                page.evaluate("localStorage.setItem(localStorage.key(0), 'bad json')")
                page.reload()
            page.get_by_text(
                "Browser recovery could not be opened.", exact=False
            ).first.wait_for()
            page.get_by_label("Fieldworker ID").fill("FW")
            page.get_by_role("button", name="Start new interview", exact=True).click()
            page.get_by_text("No", exact=True).click()
            page.get_by_text("Next", exact=True).click()
            assert "1 completed" in page.locator("#collection").inner_text()
            with page.expect_download():
                page.get_by_role(
                    "button", name="Export session archive", exact=True
                ).click()
            if corrupt:
                assert (
                    page.evaluate("localStorage.getItem(localStorage.key(0))")
                    == "bad json"
                )
            context.close()


@pytest.fixture
def paired_export(exported, tmp_path, monkeypatch):
    from unittest.mock import Mock
    from edsl.surveys.offline import pairing

    local_html, identity = exported
    _, spec = read_html(local_html)
    researcher_key = "researcher-test-key"
    token = "ep_offline_" + "a" * 40
    origin = "https://api.expectedparrot.com"
    headers = {"Authorization": "Bearer " + researcher_key}
    client = Mock(
        api_url=origin, api_key=researcher_key, has_api_key=True, headers=headers
    )
    monkeypatch.setattr(pairing, "Coop", lambda **kw: client)
    response = Mock(status_code=201)
    response.json.return_value = {
        "protocol": "edsl.offline-sync.v1",
        **identity,
        "upload_token": token,
    }
    post = Mock(return_value=response)
    monkeypatch.setattr(pairing.requests, "post", post)
    html = tmp_path / "paired.html"
    info = invoke(
        "export-offline",
        tmp_path / "household.ep",
        "-o",
        html,
        "--sync",
        "--survey-id",
        "household",
    )
    post.assert_called_once_with(
        origin + "/api/v0/offline-survey-sync/grants",
        headers=headers,
        json=spec,
        timeout=30,
        allow_redirects=False,
    )
    assert read_html(html)[1] == spec
    assert token in html.read_text() and researcher_key not in html.read_text()
    assert token not in str(info) and token not in local_html.read_text()
    return html, identity, token, response


def test_export_pairing_failure_preserves_file(paired_export, tmp_path):
    html, identity, token, response = paired_export
    before = html.read_bytes()
    args = [
        "export-offline",
        tmp_path / "household.ep",
        "-o",
        html,
        "--sync",
        "--survey-id",
        "household",
    ]
    response.json.return_value["survey_version"] = "different"
    assert invoke(*args, code=6)["code"] == "REMOTE_ERROR"
    response.status_code = 403
    assert invoke(*args, code=4)["code"] == "AUTH_ERROR"
    assert html.read_bytes() == before


def test_dashboard_sync_receipts_and_file_fallback(
    paired_export, tmp_path, offline_chrome
):
    from playwright.sync_api import expect

    html, identity, code, _ = paired_export
    archive = collection(identity)
    first = archive["sessions"][0]
    second = dict(first, session_id=str(uuid4()))
    unfinished = dict(
        first,
        session_id=str(uuid4()),
        status="in_progress",
        answers={},
        current_question="consent",
        draft="Yes",
        completed_at=None,
    )
    archive["sessions"].extend([second, unfinished])
    archive["session_count"] = 3
    source = tmp_path / "field.json"
    source.write_text(json.dumps(archive))

    protocol = "edsl.offline-sync.v1"
    endpoint = "https://api.expectedparrot.com/api/v0/offline-survey-sync"
    cors = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "authorization, content-type",
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    }
    available = False
    uploads = []
    revoked = False

    def service(route):
        req = route.request
        if req.method == "OPTIONS":
            return route.fulfill(status=204, headers=cors)
        if req.method == "GET":
            assert req.url == endpoint and "authorization" not in req.headers
            return route.fulfill(
                json={"protocol": protocol if available else "other"}, headers=cors
            )
        assert req.method == "POST"
        if revoked:
            return route.fulfill(status=403, headers=cors)
        assert req.headers["authorization"] == "Bearer " + code
        batch = req.post_data_json
        assert batch["survey_id"] == identity["survey_id"]
        assert all(s["status"] == "completed" for s in batch["sessions"])
        ids = [s["session_id"] for s in batch["sessions"]]
        assert len(ids) == batch["session_count"]
        uploads.append(ids)
        receipt = {
            "protocol": protocol,
            **identity,
            "imported": [],
            "duplicates": [],
            "conflicts": [],
            "rejected": [],
        }
        if len(uploads) == 1:
            return route.abort("connectionreset")
        elif len(uploads) == 2:
            # A partial receipt must leave the entire batch pending.
            receipt["imported"] = ids[:1]
        elif len(uploads) == 3:
            receipt.update(duplicates=ids[:1], conflicts=ids[1:])
        elif len(uploads) == 4:
            receipt["rejected"] = [{"session_id": ids[0], "reason": "Bad clock."}]
        else:
            receipt["imported"] = ids
        route.fulfill(json=receipt, headers=cors)

    chromium, channel = offline_chrome
    with chromium.launch(channel=channel) as browser:
        ctx = browser.new_context()
        ctx.route(endpoint, service)
        page = ctx.new_page()
        page.goto(html.as_uri())
        expect(page.locator("#sync-status")).to_contain_text("unavailable")
        expect(page.locator("#sync-send")).to_be_disabled()
        expect(page.locator("#archive")).to_be_enabled()
        assert (
            page.get_by_role("link", name="Expected Parrot").get_attribute("href")
            == "https://www.expectedparrot.com/"
        )
        assert page.locator(".brand img").evaluate(
            "img => img.complete && img.naturalWidth > 0"
        )
        page.locator("#file").set_input_files(source)
        expect(page.locator("#sync-count")).to_contain_text("2 completed awaiting sync")
        available = True
        page.get_by_text("Check connection", exact=True).click()
        expect(page.locator("#sync-status")).to_contain_text("Connected")
        send = page.get_by_role("button", name="Sync completed interviews")
        expect(send).to_be_enabled()
        expect(page.get_by_label("Survey upload code")).to_have_count(0)
        expect(page.get_by_role("heading", name="Offline Survey")).to_be_visible()
        expect(page.get_by_role("table", name="Survey details")).to_contain_text(
            "household"
        )
        expect(page.locator("#question-count")).to_have_text("4")
        expect(page.get_by_label("Fieldworker ID")).to_have_attribute(
            "aria-describedby", "worker-help"
        )
        assert not uploads
        send.click()
        expect(page.locator("#sync-result")).to_contain_text("Unconfirmed interviews")
        expect(page.locator("#sync-count")).to_have_text(
            "0 synced · 2 completed awaiting sync"
        )
        send.click()
        expect(page.locator("#sync-result")).to_contain_text("missing session IDs")
        expect(page.locator("#sync-count")).to_have_text(
            "0 synced · 2 completed awaiting sync"
        )
        send.click()
        expect(page.locator("#sync-result")).to_contain_text(second["session_id"])
        expect(page.locator("#sync-count")).to_have_text(
            "1 synced · 1 completed awaiting sync"
        )
        page.reload()
        expect(page.locator("#sync-count")).to_have_text(
            "1 synced · 1 completed awaiting sync"
        )
        send.click()
        expect(page.locator("#sync-result")).to_contain_text(
            f"Not accepted: {second['session_id']} (Bad clock.)"
        )
        expect(page.locator("#sync-count")).to_have_text(
            "1 synced · 1 completed awaiting sync"
        )
        send.click()
        expect(page.locator("#sync-count")).to_have_text(
            "2 synced · 0 completed awaiting sync"
        )
        assert uploads == [[first["session_id"], second["session_id"]]] * 3 + [
            [second["session_id"]]
        ] * 2
        assert code not in page.evaluate("JSON.stringify(localStorage)")
        with page.expect_download() as downloaded:
            page.locator("#archive").click()
        output = tmp_path / "after-sync.json"
        downloaded.value.save_as(output)
        assert json.loads(output.read_text())["sessions"] == archive["sessions"]
        assert code not in output.read_text()
        ctx.close()
        revoked = True
        ctx = browser.new_context()
        ctx.route(endpoint, service)
        page = ctx.new_page()
        page.goto(html.as_uri())
        page.locator("#file").set_input_files(source)
        page.locator("#sync-send").click()
        expect(page.locator("#sync-status")).to_contain_text("newly paired survey file")
        expect(page.locator("#sync-send")).to_be_disabled()
        expect(page.locator("#archive")).to_be_enabled()
        ctx.close()


@pytest.mark.parametrize(
    "kind", ["multiple_choice", "checkbox", "matrix", "checkbox_matrix", "linear_scale"]
)
def test_numeric_choice_archive_round_trip(kind, tmp_path, offline_chrome):
    from edsl import Question
    from playwright.sync_api import expect

    is_matrix = kind in {"matrix", "checkbox_matrix"}
    options = [1.0, 2.0] if kind == "linear_scale" else [1.0, "1", 1e-7]
    survey = Survey(
        [
            Question(
                kind,
                question_name="q",
                question_text="Pick one.",
                question_options=options,
                **({"question_items": ["Row A", "Row B"]} if is_matrix else {}),
            )
        ],
        questions_to_randomize=["q"] if kind in {"multiple_choice", "checkbox"} else [],
    )
    html = tmp_path / "numbers.html"
    survey.to_offline_html(html)
    chromium, channel = offline_chrome
    archive = tmp_path / "numbers.json"

    def select(page, text):
        if is_matrix:
            page.locator("table:visible tbody tr").first.wait_for()
            for row in page.locator("table:visible tbody tr").all():
                row.locator("label").nth(["1.0", "1", "1e-07"].index(text)).click()
        else:
            page.locator("#respondent").get_by_text(text, exact=True).click()

    with chromium.launch(channel=channel) as browser:
        page = browser.new_page(offline=True)
        page.goto(html.as_uri())
        page.get_by_label("Fieldworker ID").fill("A")
        page.locator("#start").click()
        select(page, "1.0" if kind == "linear_scale" else "1")
        page.get_by_role("button", name="Next").click()
        page.locator("#start").click()
        selected = "1.0" if kind in {"multiple_choice", "linear_scale"} else "1e-07"
        select(page, selected)
        page.go_back()
        with page.expect_download() as dl:
            page.locator("#archive").click()
        dl.value.save_as(archive)
        page.close()
        result_path = tmp_path / "responses.ep"
        receipt = invoke("import-offline", html, archive, "-o", result_path)
        assert (receipt["imported"], receipt["unfinished"]) == (1, 1)
        page = browser.new_page(offline=True)
        page.goto(html.as_uri())
        page.locator("#file").set_input_files(archive)
        expect(page.locator("#notice")).to_contain_text("Imported 2")
        page.get_by_role("button", name="Resume").click()
        # Submit the recovered draft as-is.
        page.get_by_role("button", name="Next").click()
        expect(page.locator("#collection")).to_contain_text("2 completed")
        with page.expect_download() as dl:
            page.locator("#archive").click()
        dl.value.save_as(archive)
        assert (
            invoke("import-offline", html, archive, "-o", result_path)["imported"] == 1
        )

    def answer(value):
        if kind in {"checkbox", "checkbox_matrix"}:
            value = [value]
        return {"Row A": value, "Row B": value} if is_matrix else value

    results = Results.git.load(result_path, sync_coop=False)
    assert [r.answer["q"] for r in results] == [
        answer(1 if kind == "linear_scale" else "1"),
        answer(float(selected)),
    ]


def test_whole_block_shuffling_is_refused():
    """The page would shuffle inside fixed blocks and never move the blocks."""
    from edsl.surveys.offline.snapshot import snapshot

    survey = Survey(
        [
            QuestionFreeText(question_name=name, question_text=name)
            for name in ("a", "b", "c", "d")
        ]
    )
    within = survey.duplicate().randomize_question_order("pair", ["a", "b"])
    assert snapshot(within)["plan"]["blocks"] == [["a", "b"]]
    blocks = survey.duplicate().randomize_block_order(
        "sections", {"first": ["a", "b"], "second": ["c", "d"]}
    )
    with pytest.raises(ValueError, match="question_order.block_order"):
        snapshot(blocks)


def test_snapshot_schema():
    from examples.offline_question_gallery import library_survey
    from edsl.surveys.offline.snapshot import TYPE_FIELDS, snapshot
    from edsl.surveys.offline.snapshot_schema import check_snapshot

    # Making a snapshot checks it, so this covers every supported question type.
    spec = snapshot(library_survey(), survey_id="library")
    questions = spec["plan"]["questions"]
    assert {q["question_type"] for q in questions.values()} == set(TYPE_FIELDS)

    def missing_plan_field(s):
        del s["plan"]["blocks"]

    def missing_question_field(s):
        del s["plan"]["questions"]["visited"]["answer_schema"]

    def unknown_setting(s):
        s["plan"]["block_order"] = []

    def other_version(s):
        s["runtime_version"] = 2

    def boolean_version(s):
        s["runtime_version"] = True

    def unknown_shuffle(s):
        s["plan"]["shuffle"] = ["absent"]

    def unknown_target(s):
        s["plan"]["questions"]["first_impression"]["before"][0]["target"] = "absent"

    def missing_question(s):
        del s["plan"]["questions"]["visited"]

    def blank_title(s):
        s["title"] = " "

    for change, message in [
        (missing_plan_field, "plan.blocks"),
        (missing_question_field, "plan.questions.visited.answer_schema"),
        (unknown_setting, "plan.block_order"),
        (other_version, "runtime_version"),
        (boolean_version, "runtime_version"),
        (unknown_shuffle, "absent"),
        (unknown_target, "absent"),
        (missing_question, "definitions differ"),
        (blank_title, "title"),
    ]:
        bad = deepcopy(spec)
        change(bad)
        with pytest.raises(ValueError, match=message):
            check_snapshot(bad)


def test_number_choice_labels(tmp_path):
    from edsl.surveys.offline.snapshot import _check_definition

    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="q",
                question_text="Choose.",
                question_options=[1.0, "1", 1e-7],
            )
        ]
    )
    html = tmp_path / "float-options.html"
    survey.to_offline_html(html)
    _, spec = read_html(html)
    question = spec["plan"]["questions"]["q"]
    assert (
        question["choice_texts"]
        == question["draft_schema"]["anyOf"][0]["enum"]
        == ["1.0", "1", "1e-07"]
    )

    ambiguous = deepcopy(spec["definition"])
    ambiguous["questions"][0]["question_options"] = [1, "1"]
    with pytest.raises(ValueError, match="distinct respondent labels"):
        _check_definition(ambiguous)


def test_humanize_field_link(monkeypatch):
    from edsl.coop import Coop
    from requests import Response

    survey_id = str(uuid4())
    receipt = {
        "human_survey_uuid": survey_id,
        "fieldworker_url": "https://example.org/field/",
        "responses_url": "https://example.org/responses",
        "survey_version": "abc",
    }
    response = Response()
    response.status_code = 200
    response._content = json.dumps(receipt).encode()

    def request(self, uri, method):
        assert not self.interactive
        assert (method, uri) == ("POST", f"api/v0/human-surveys/{survey_id}/field-link")
        return response

    monkeypatch.setattr(Coop, "_send_server_request", request)
    args = ["humanize", "field-link", survey_id]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert (
        data.pop("commands")["results"]
        == f"ep humanize responses {survey_id} --output responses.ep"
    )
    assert data == receipt
    response.status_code = 422
    response._content = (
        b'{"detail":"Unsupported offline Humanize settings: login_required"}'
    )
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 5
    assert "login_required" in json.loads(result.stdout)["error"]["message"]


def test_fieldwork_results_keep_frozen_questions():
    row = {
        "response_uuid": str(uuid4()),
        "response_json_string": json.dumps(
            {"old_name": {"answer": "Quiet", "question_presented": True}}
        ),
        "fieldwork_question_attributes": {
            "old_name": {
                "question_text": "Original wording",
                "question_type": "free_text",
            }
        },
    }
    survey = Survey(
        [QuestionFreeText(question_name="new_name", question_text="New wording")]
    )
    rows = Results.from_human_responses(survey, [row, {"response_uuid": str(uuid4())}])
    restored = Results.from_dict(rows.to_dict())
    assert restored[0].answer == {"old_name": "Quiet"}
    assert (
        restored[0].data["question_to_attributes"]["old_name"]["question_text"]
        == "Original wording"
    )
    assert restored[0].data["randomization"]["exposure_order"] == ["old_name"]
    assert restored[1].answer == {"new_name": None}
    assert restored.answer_keys == {
        "old_name": "Original wording",
        "new_name": "New wording",
    }
    assert {"old_name", "new_name"} <= set(restored.all_keys)
    reworded = Survey(
        [QuestionFreeText(question_name="old_name", question_text="Changed")]
    )
    assert Results.from_human_responses(reworded, [row]).answer_keys == {
        "old_name": "Original wording"
    }


def test_inspect_and_inventory_before_field_page_arrives(tmp_path, exported):
    import shlex

    html, identity = exported
    first = collection(identity)
    first["sessions"][0]["answers"]["note"] = "private-note-sentinel"
    paths = [tmp_path / n for n in ("card A.json", "card B.json", "card C.json")]
    for path in paths[:2]:
        path.write_text(json.dumps(first))
    other = collection({**identity, "survey_version": "a" * 64})
    paths[2].write_text(json.dumps(other))
    inspect = CliRunner().invoke(app, ["inspect", str(paths[0])])
    assert inspect.exit_code == 0, inspect.output
    single = json.loads(inspect.output)["data"]
    assert single["status_counts"] == {"completed": 1, "in_progress": 0, "abandoned": 0}
    assert single["validated_against_html"] is False
    assert "private-note-sentinel" not in inspect.output
    output = tmp_path / "week end.ep"
    probe = CliRunner().invoke(app, ["inspect", str(paths[0]), "--save", str(output)])
    assert probe.exit_code == 2 and not output.exists()
    assert "import-offline" in json.loads(probe.output)["error"]["suggestion"]

    inventory = invoke("offline-inventory", *paths)
    assert "private-note-sentinel" not in json.dumps(inventory)
    groups = inventory["snapshot_groups"]
    assert [g["archives"] for g in groups] == [[str(p) for p in paths[:2]], [str(paths[2])]]
    assert all(r["session_count"] == 1 for r in inventory["archives"])
    args = shlex.split(groups[0]["dry_run_template"])
    assert args[:4] == ["ep", "surveys", "import-offline", "SURVEY.html"]
    # Structural inventory succeeds even though this answer cannot pass route validation.
    assert invoke("import-offline", html, *paths[:2], "-o", output, "--dry-run", code=5)["code"] == "VALIDATION_ERROR"

    # Once the matching page arrives, the suggested command can be run verbatim
    # after filling in the page path. Two copies represent one finished interview.
    del first["sessions"][0]["answers"]["note"]
    for path in paths[:2]:
        path.write_text(json.dumps(first))
    args[3] = str(html)
    with CliRunner().isolated_filesystem(temp_dir=tmp_path):
        receipt = invoke(*args[2:])
        assert (receipt["new"], receipt["duplicates"]) == (1, 1)
        assert not Path("responses-1.ep").exists()

    first["session_count"] = 12
    paths[0].write_text(json.dumps(first))
    assert invoke("offline-inventory", *paths, code=5)["code"] == "VALIDATION_ERROR"
