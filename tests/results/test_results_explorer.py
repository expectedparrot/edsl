import base64
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.prompts import Prompt
from edsl.results import ResultsDatabase
from examples.relational_results import sample_results


def embedded(path, name):
    text = path.read_text(encoding="utf-8")
    return re.search(rf'<script [^>]*id="{name}">([\s\S]+?)</script>', text)[1]


def test_explorer_snapshot_and_markup(tmp_path):
    results = sample_results()
    attack = "</script><script>window.injected=true</script>{{database}}"
    results[0].answer["how_feeling"] = attack
    results[0].answer[attack] = ["item"]
    path = tmp_path / "report.html"
    with ResultsDatabase({"spring": results, "fall": sample_results()}) as db:
        results[0].answer["how_feeling"] = "changed"
        counts = db.to_explorer(path, title=attack)
        assert db.sql("SELECT COUNT(*) FROM interviews").to_list() == [4]
    assert counts["interviews"] == 4
    html = path.read_text(encoding="utf-8")
    assert attack not in html
    assert "&lt;/script&gt;{{database}}" in html
    assert "script src=" not in html
    assert json.loads(embedded(path, "meta"))["title"] == attack
    assert base64.b64decode(embedded(path, "wasm")).startswith(b"\x00asm")
    db_path = tmp_path / "download.sqlite"
    db_path.write_bytes(base64.b64decode(embedded(path, "bytes")))
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute(
            'SELECT "answer.how_feeling" FROM interviews WHERE _id=1'
        ).fetchone() == (attack,)
        assert db.execute("SELECT COUNT(*) FROM answer__visits").fetchone() == (4,)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    with pytest.raises(FileExistsError):
        results.to_explorer(path)
    assert path.read_text(encoding="utf-8") == html


def test_cli_explorer_limits_and_projects_before_embedding(tmp_path):
    results = sample_results()
    results[0]["prompt"]["tags_user_prompt"] = Prompt(text="sensitive message")
    src, path = tmp_path / "input.ep", tmp_path / "output.html"
    results.git.save(src, sync_coop=False)
    cli = CliRunner()
    result = cli.invoke(
        app,
        [
            "results",
            "export",
            str(src),
            "--column",
            "answer.tags",
            "--limit",
            "1",
            "-o",
            str(path),
        ],
    )
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)
    assert receipt["status"] == "ok" and not receipt["warnings"]
    assert receipt["data"]["format"] == "html"
    tables = json.loads(embedded(path, "meta"))["tables"]
    assert tables["interviews"]["columns"] == ["_id", "answer.tags"]
    assert tables["interviews"]["row_count"] == 1
    assert tables["answer__tags"]["row_count"] == 2
    assert tables["prompts"]["row_count"] == 0
    assert b"sensitive message" not in base64.b64decode(embedded(path, "bytes"))


def test_explorer_offline_browser(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    path = tmp_path / "explorer.html"
    title = "<script>window.injected=true</script>"
    ResultsDatabase(
        {"First": sample_results(), "Second": sample_results()}
    ).to_explorer(path, title=title)
    with pw.sync_playwright() as driver:
        if not Path(driver.chromium.executable_path).is_file():
            pytest.skip("Chromium is not installed")
        browser = driver.chromium.launch()
        page = browser.new_page(offline=True)
        page.set_default_timeout(5000)
        errors, requests = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: requests.append(request.url))
        page.goto(path.as_uri())
        page.wait_for_selector("#results:visible")
        assert page.title().startswith(title)
        assert not page.evaluate("window.injected")
        assert page.locator("tbody tr").count() == 2
        page.locator(".bar").last.click()
        pw.expect(page.locator("tbody tr")).to_have_count(1)
        page.locator("#clear").click()
        pw.expect(page.locator("tbody tr")).to_have_count(2)
        page.locator("#sets").select_option("Second")
        pw.expect(page.locator("tbody td").first).to_have_text("3")
        page.locator("#seeSQL").click()
        pw.expect(page.locator("tbody td").first).to_have_text("bus")
        page.locator('#relations button[title="answer__visits"]').click()
        pw.expect(page.locator("tbody tr")).to_have_count(4)
        page.locator("#filter").fill("Paris")
        pw.expect(page.locator("tbody tr")).to_have_count(2)
        with page.expect_download() as csv:
            page.locator("#csv").click()
        assert "Boston" not in csv.value.path().read_text()
        page.locator("tbody tr").first.click()
        pw.expect(page.locator("dialog")).to_be_visible()
        page.keyboard.press("Escape")
        for query in (
            "DELETE FROM interviews",
            "SELECT 1; SELECT 2",
            "WITH x AS (SELECT 1) DELETE FROM interviews",
        ):
            page.locator("#query").fill(query)
            page.locator("#run").click()
            page.wait_for_selector("#error:visible")
        page.locator("#query").fill("SELECT COUNT(*) FROM interviews; -- a comment")
        page.locator("#query").press("Control+Enter")
        page.wait_for_selector("#results:visible")
        pw.expect(page.locator("tbody td")).to_have_text("4")
        page.locator("#query").fill(
            "WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n) SELECT sum(i) FROM n"
        )
        page.locator("#run").click()
        page.locator("#cancel").click()
        pw.expect(page.locator("#error")).to_contain_text("cancelled")
        page.locator("#query").fill("SELECT 9007199254740993 AS exact_id")
        page.locator("#run").click()
        pw.expect(page.locator("tbody td")).to_have_text("9007199254740993")
        with page.expect_download() as download:
            page.locator("#save").click()
        assert download.value.path().read_bytes() == base64.b64decode(
            embedded(path, "bytes")
        )
        assert not errors
        assert all(url.startswith(("file:", "blob:")) for url in requests)
        page.close()

        preview = browser.new_page(offline=True, java_script_enabled=False)
        preview.goto(path.as_uri())
        pw.expect(preview.locator("#status")).to_have_text("Preview")
        pw.expect(preview.locator("#preview")).to_contain_text("4 interviews")
        pw.expect(preview.locator("#help")).to_contain_text("open the saved HTML file")
        pw.expect(preview.locator(".layout")).to_be_hidden()
        preview.close()

        # Some file viewers accept the Worker constructor but never deliver
        # a message. Exercise the real timeout and retry on the page.
        fallback = browser.new_page(offline=True)
        fallback.add_init_script(
            "window.Worker = class { postMessage() {} terminate() {} }"
        )
        fallback.goto(path.as_uri())
        fallback.wait_for_selector("#results:visible", timeout=12000)
        pw.expect(fallback.locator("#compat")).to_be_visible()
        fallback.locator("#seeSQL").click()
        fallback.locator("#query").fill("SELECT COUNT(*) FROM interviews")
        fallback.locator("#run").click()
        pw.expect(fallback.locator("tbody td")).to_have_text("4")
        fallback.close()
        browser.close()
