"""Package previews should work offline in an opaque frame."""

import json
import os

import pytest
from click.testing import CliRunner

from edsl import (
    AgentList,
    Jobs,
    ModelList,
    QuestionFreeText,
    QuestionMultipleChoice,
    ResearchAgentSession,
    Results,
    ScenarioList,
    Survey,
)
from edsl.__main__ import app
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


def test_embedded_survey_in_opaque_frame(tmp_path):
    channel = os.environ.get("EDSL_OFFLINE_BROWSER")
    if not channel:
        pytest.skip("Set EDSL_OFFLINE_BROWSER=chrome to run the installed browser.")
    playwright = pytest.importorskip("playwright.sync_api")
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
    with playwright.sync_playwright() as p, p.chromium.launch(
        channel=channel
    ) as browser:
        page = browser.new_page()
        page.route(
            "https://preview.test/",
            lambda r: r.fulfill(content_type="text/html", body=html),
        )
        page.set_content(
            '<iframe width="320" height="710" sandbox="allow-scripts" src="https://preview.test/"></iframe>'
        )
        frame = page.frame_locator("iframe")
        expect = playwright.expect
        expect(frame.get_by_role("heading")).to_have_text("Survey")
        expect(frame.locator("html")).to_have_js_property("scrollWidth", 320)
        expect(frame.get_by_text("Multiple choice", exact=True)).to_be_visible()
        frame.get_by_role("button", name="Show logic").click()
        expect(frame.get_by_role("button", name="Hide logic")).to_be_visible()
        frame.get_by_role("combobox").select_option("index ↓")
        expect(frame.locator("tr[data-index]").first).to_have_attribute(
            "data-index", "1"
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
