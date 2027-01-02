"""Package previews should work offline in an opaque frame."""

import csv
import json
import os
from contextlib import contextmanager

import pytest
from click.testing import CliRunner

from edsl import (
    Agent,
    AgentList,
    Jobs,
    Model,
    ModelList,
    QuestionFreeText,
    QuestionMultipleChoice,
    ResearchAgentSession,
    Results,
    Scenario,
    ScenarioList,
    Survey,
)
from edsl.__main__ import app
from edsl.base import git_package as gitpkg
from edsl.base.collection_html_renderer import render_collection_html
from edsl.collections import Collection


def _open(package, tmp_path, *options):
    output = tmp_path / "preview.html"
    result = CliRunner().invoke(
        app,
        ["open", str(package), "--output", str(output), "--no-browser", *options],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["opened"] is False
    return output.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "factory, title, control",
    [
        (Survey.example, "Survey", 'id="question-sort"'),
        (AgentList.example, "Agent list", ">Descriptions</button>"),
        (ScenarioList.example, "Scenario list", ">Descriptions</button>"),
        (lambda: Jobs.example(test_model=True), "Survey setup", 'id="view-survey"'),
        (Results.example, "Survey results", ">Copy table</button>"),
        (ModelList.example, "AI models", ">Copy table</button>"),
        (lambda: Collection("A & B"), "A &amp; B", "<table>"),
        (ResearchAgentSession.example, "Research session", 'id="transcript"'),
    ],
)
def test_embedded_package_is_opt_in(tmp_path, factory, title, control):
    package = tmp_path / "source.ep"
    factory().git.save(package)
    html = _open(package, tmp_path, "--embedded")
    assert title + "</title>" in html
    assert control in html
    assert '<div class="brand">' not in html
    assert 'data-view-tab="package"' not in html
    assert "data:font/ttf;base64,AA" in html
    assert "ep-preview-theme" in html
    if 'id="facts"' in html:
        assert html.count('class="file-details"') == 1
        assert "<summary>File details</summary>" in html
        assert html.index("<summary>File details") < html.index('id="facts"')
    standalone = _open(package, tmp_path)
    assert "ep-preview-theme" not in standalone
    assert 'class="file-details"' not in standalone
    assert "data:font/ttf;base64," not in standalone
    if 'id="facts"' in standalone:
        assert '<div class="brand">' in standalone


def test_embedded_survey_keeps_the_selected_revision(tmp_path):
    package = tmp_path / "survey.ep"
    survey = Survey(
        [QuestionFreeText(question_name="q", question_text="First version")]
    )
    survey.git.save(package)
    survey.add_question(
        QuestionFreeText(question_name="q2", question_text="Later edit")
    )
    survey.git.save(package)
    html = _open(package, tmp_path, "--embedded", "--ref", "HEAD~1")
    assert "1 question · 1 question type" in html
    # The Versions tab still includes the later edit. Inspect the selected rows.
    data = json.JSONDecoder().raw_decode(html.split("const DATA = ", 1)[1])[0]
    assert [row["text"] for row in data["questions"]] == ["First version"]


@contextmanager
def _preview(html):
    channel = os.environ.get("EDSL_OFFLINE_BROWSER")
    if not channel:
        pytest.skip("Set EDSL_OFFLINE_BROWSER=chrome to run the installed browser.")
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p, p.chromium.launch(
        channel=channel
    ) as browser:
        page = browser.new_page()
        page.route(
            "https://preview.test/",
            lambda r: r.fulfill(content_type="text/html", body=html),
        )
        page.set_content(
            '<iframe width="320" height="710" sandbox="allow-scripts allow-downloads" src="https://preview.test/"></iframe>'
        )
        yield page, page.frames[1], playwright.expect


def test_embedded_survey_in_opaque_frame(tmp_path):
    package = tmp_path / "survey.ep"
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="travel",
                question_text="How do you get to work?",
                question_options=["Walk", "Drive"],
            ),
            QuestionFreeText(
                question_name="time", question_text="How long does it take?"
            ),
        ]
    )
    survey.add_stop_rule("travel", "travel == 'Walk'")
    survey.git.save(package)
    html = _open(package, tmp_path, "--embedded")
    with _preview(html) as (page, frame, expect):
        expect(frame.get_by_role("heading")).to_have_text("Survey")
        expect(frame.locator("html")).to_have_js_property("scrollWidth", 320)
        expect(frame.get_by_text("Multiple choice", exact=True)).to_be_visible()
        frame.get_by_role("button", name="Show logic").click()
        expect(frame.get_by_role("button", name="Hide logic")).to_be_visible()
        frame.get_by_role("combobox").select_option("index ↓")
        expect(frame.locator("tr[data-index]").first).to_have_attribute(
            "data-index", "1"
        )
        for query, index in [
            ("Multiple choice", "0"),
            ("multiple_choice", "0"),
            ("Free text", "1"),
            ("free_text", "1"),
        ]:
            frame.get_by_role("searchbox").fill(query)
            expect(frame.locator("tr[data-index]")).to_have_count(1)
            expect(frame.locator("tr[data-index]")).to_have_attribute(
                "data-index", index
            )
        frame.get_by_role("searchbox").fill("Walk")
        expect(frame.locator("tr[data-index]")).to_have_count(1)
        frame.locator(".open-question").press("Enter")
        expect(frame.locator(".drawer.open")).to_be_visible()
        frame.locator("#drawer-close").click()
        expect(frame.locator("#download-json")).to_be_hidden()
        frame.get_by_text("File details", exact=True).click()
        page.locator("iframe").evaluate(
            """frame => {
            frame.contentWindow.postMessage({type: 'ep-preview-theme', dark: true}, '*');
            frame.width = '1100';
        }"""
        )
        expect(frame.locator("html")).to_have_class("dark")
        expect(frame.locator("#download-json")).to_be_visible()
        expect(frame.get_by_role("searchbox")).to_have_value("Walk")
        expect(frame.locator("th[data-sort=options]")).to_be_visible()
        expect(frame.get_by_role("combobox")).to_be_hidden()


def test_embedded_jobs_only_formats_survey_types(tmp_path):
    package = tmp_path / "setup.ep"
    job = Jobs(
        survey=Survey(
            [QuestionFreeText(question_name="q", question_text="What is {{ type }}?")]
        ),
        agents=AgentList([Agent(traits={"type": "trial_A"})]),
        scenarios=ScenarioList(
            [Scenario({"type": "control_group"}), Scenario({"type": "Control group"})]
        ),
        models=ModelList([Model("test")]),
    )
    job.git.save(package)
    with _preview(_open(package, tmp_path, "--embedded")) as (_, frame, expect):
        expect(frame.locator("#view-survey .jobs-pill")).to_have_text("Free text")
        frame.locator('[data-view-tab="agents"]').click()
        expect(frame.locator("#view-agents tbody td:last-child")).to_have_text(
            "trial_A"
        )
        frame.locator('[data-view-tab="scenarios"]').click()
        expect(frame.locator("#view-scenarios tbody td:last-child")).to_have_text(
            ["control_group", "Control group"]
        )


def test_embedded_manual_copy_preserves_visible_csv_and_original_data():
    rows = [
        {"name": "a", "group": "keep", "answer": 'Yes, "please"'},
        {"name": "b", "group": "keep", "answer": "Café\r\nsecond\rthird\nlast"},
        {"name": "c", "group": "hide", "answer": "</textarea>"},
    ]
    html = render_collection_html(
        embedded=True,
        title="Survey results",
        subtitle="",
        facts=[],
        columns=["name", "group", "answer"],
        rows=rows,
        raw=rows,
        remote_context={"display_rows": [{"label": "UUID", "value": "id_42"}]},
    )
    csv = '"name","answer"\n"b","Café\r\nsecond\rthird\nlast"\n"a","Yes, ""please"""'
    with _preview(html) as (page, frame, expect):
        # A denied write and an unavailable API must both offer a manual copy.
        frame.evaluate(
            """() => {
            Object.defineProperty(document, 'featurePolicy', {value: undefined});
            Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {
                writeText: () => Promise.reject(new Error('denied'))
            }});
            document.execCommand = () => false;
        }"""
        )
        frame.get_by_role("searchbox").fill("keep")
        frame.get_by_role("button", name="Columns").click()
        frame.locator('[data-column="group"]').uncheck()
        frame.get_by_role("button", name="Columns").click()
        frame.locator('th[data-sort="name"]').click()
        frame.get_by_role("button", name="Copy table").click()
        field = frame.get_by_role("textbox", name="Text to copy")
        expect(field).to_have_value(csv.replace("\r\n", "\n").replace("\r", "\n"))
        expect(field).to_be_focused()
        assert field.evaluate(
            "el => el.selectionStart === 0 && el.selectionEnd === el.value.length"
        )
        expect(frame.locator("html")).to_have_js_property("scrollWidth", 320)
        # A full manual copy supplies the original line endings. Selecting
        # only part of the text must leave the browser's copy action alone.
        assert (
            field.evaluate(
                """el => {
            const data = new DataTransfer();
            el.dispatchEvent(new ClipboardEvent('copy', {clipboardData: data, cancelable: true}));
            return data.getData('text/plain');
        }"""
            )
            == csv
        )
        assert field.evaluate(
            """el => {
            el.setSelectionRange(0, 4);
            return el.dispatchEvent(new ClipboardEvent('copy', {
                clipboardData: new DataTransfer(), cancelable: true
            }));
        }"""
        )
        with page.expect_download() as manual:
            frame.get_by_role("dialog").get_by_role(
                "button", name="Download CSV"
            ).click()
        assert manual.value.path().read_bytes() == csv.encode("utf-8")
        frame.get_by_role("button", name="Done").click()
        expect(frame.get_by_role("searchbox")).to_have_value("keep")

        frame.evaluate(
            """() => {
            Object.defineProperty(navigator, 'clipboard', {value: undefined});
            document.execCommand = () => { throw new Error('unavailable'); };
        }"""
        )
        frame.get_by_text("File details", exact=True).click()
        with page.expect_download() as direct:
            frame.get_by_role("button", name="Download CSV").click()
        assert direct.value.path().read_bytes() == csv.encode("utf-8")
        assert direct.value.suggested_filename == "survey_results.csv"
        frame.get_by_role("button", name="Copy JSON").click()
        assert json.loads(field.input_value()) == rows
        expect(frame.locator("#copy-download")).to_be_hidden()
        field.press("Escape")
        frame.locator("#remote-summary button[data-copy]").click()
        expect(field).to_have_value("id_42")
        expect(frame.locator("#copy-download")).to_be_hidden()


def test_embedded_automatic_copy_keeps_original_csv_line_endings():
    rows = [{"answer": "first\r\nsecond\rthird\nlast"}]
    html = render_collection_html(
        embedded=True,
        title="Survey results",
        subtitle="",
        facts=[],
        columns=["answer"],
        rows=rows,
        raw=rows,
    )
    with _preview(html) as (_, frame, expect):
        # Exercise the selection fallback without writing to the system clipboard.
        frame.evaluate(
            """() => {
            Object.defineProperty(navigator, 'clipboard', {value: undefined});
            document.execCommand = action => {
                const data = new DataTransfer();
                const event = new ClipboardEvent(action, {clipboardData: data, cancelable: true});
                document.activeElement.dispatchEvent(event);
                window.copied = data.getData('text/plain');
                return event.defaultPrevented;
            };
        }"""
        )
        frame.get_by_role("button", name="Copy table").click()
        assert (
            frame.evaluate("window.copied")
            == '"answer"\n"first\r\nsecond\rthird\nlast"'
        )
        expect(frame.locator("#toast")).to_have_text("Table copied")
        expect(frame.get_by_role("dialog")).to_be_hidden()

        # A reported success without a copy event cannot confirm the original
        # line endings. Keep the exact download available in that case.
        frame.evaluate("document.execCommand = () => true")
        frame.get_by_role("button", name="Copy table").click()
        expect(frame.locator("#copy-download")).to_be_visible()


def test_embedded_copy_uses_automatic_methods_when_available(tmp_path):
    package = tmp_path / "survey.ep"
    Survey.example().git.save(package)
    with _preview(_open(package, tmp_path, "--embedded")) as (_, frame, expect):
        frame.get_by_text("File details", exact=True).click()
        frame.evaluate(
            """() => {
            Object.defineProperty(document, 'featurePolicy', {value: undefined});
            Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {
                writeText: async value => { window.copied = value; }
            }});
        }"""
        )
        button = frame.get_by_role("button", name="Copy JSON")
        button.click()
        expect(frame.locator("#toast")).to_have_text("JSON copied")
        assert frame.evaluate("window.copied === JSON.stringify(DATA, null, 2)")
        frame.evaluate(
            """() => {
            Object.defineProperty(navigator, 'clipboard', {value: undefined});
            document.execCommand = action => {
                window.selectionCopy = document.activeElement.value;
                return action === 'copy';
            };
        }"""
        )
        button.click()
        assert frame.evaluate("window.selectionCopy === window.copied")
        expect(frame.get_by_role("dialog")).to_be_hidden()


def test_embedded_transcript_downloads_only_the_interview_on_screen():
    names = ["Ana", "Ben", "Chloe"]
    html = render_collection_html(
        embedded=True,
        title="Survey results",
        subtitle="",
        facts=[],
        columns=["#", "agent.name", "answer.q"],
        rows=[
            {"#": i, "agent.name": name, "answer.q": f"from {name}"}
            for i, name in enumerate(names, 1)
        ],
        raw={},
        transcript_rows=[
            {
                "index": i,
                "label": name,
                "agent": {"name": name},
                "questions": [{"name": "q", "text": "Q", "answer": f"from {name}"}],
            }
            for i, name in enumerate(names, 1)
        ],
    )

    def download(page, frame, has_answer=True):
        with page.expect_download() as saved:
            frame.locator("#download-csv").click()
        with open(saved.value.path(), encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
        assert all(("answer.q" in row) is has_answer for row in rows)
        return [row["agent.name"] for row in rows]

    with _preview(html) as (page, frame, expect):
        button = frame.locator("#download-csv")
        frame.get_by_text("File details", exact=True).click()
        assert download(page, frame) == names
        # The table's search must not change which interview is saved.
        frame.get_by_role("searchbox").fill("Ana")
        assert download(page, frame) == ["Ana"]
        frame.get_by_role("button", name="Transcript", exact=True).click()
        expect(button).to_have_attribute("title", "Download this interview as CSV")
        assert download(page, frame) == ["Ana"]
        frame.get_by_role("button", name="Next agent").click()
        expect(frame.locator("#transcript-content")).to_contain_text("from Ben")
        assert download(page, frame) == ["Ben"]
        frame.get_by_role("button", name="Table", exact=True).click()
        expect(button).to_have_attribute("title", "Download visible rows as CSV")
        assert download(page, frame) == ["Ana"]
        # A column hidden in the table is still on screen in the transcript.
        frame.get_by_role("button", name="Columns", exact=True).click()
        frame.locator('[data-column="answer.q"]').uncheck()
        assert download(page, frame, has_answer=False) == ["Ana"]
        frame.get_by_role("button", name="Transcript", exact=True).click()
        expect(frame.locator("#transcript-content")).to_contain_text("from Ben")
        assert download(page, frame) == ["Ben"]


def test_embedded_model_list_without_a_count(tmp_path):
    package = tmp_path / "models.ep"
    models = ModelList([Model("test")])
    models.git.save(package)
    tree = models.git.worktree_path
    manifest = json.loads((tree / "manifest.json").read_text(encoding="utf-8"))
    (tree / "manifest.json").write_text(json.dumps({**manifest, "n_models": None}))
    gitpkg.commit_paths(tree, "manifest.json", message="No count")
    gitpkg.pack_package_archive(tree, package, package_suffix=".ep")
    assert "1 model · 1 provider" in _open(package, tmp_path, "--embedded")


def test_embedded_session_failure_is_readable_in_dark_mode():
    data = ResearchAgentSession.example().to_dict()
    data["messages"].append(
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"name": "Bash", "output": "no", "is_error": True}],
        }
    )
    html = ResearchAgentSession.from_dict(data).to_html(embedded=True)
    with _preview(html) as (page, frame, expect):
        page.locator("iframe").evaluate(
            "f => f.contentWindow.postMessage({type: 'ep-preview-theme', dark: true}, '*')"
        )
        expect(frame.locator("html")).to_have_class("dark")
        # --error in dark mode, on --panel: about 8:1.
        expect(frame.locator("summary em")).to_have_css("color", "rgb(252, 165, 165)")
