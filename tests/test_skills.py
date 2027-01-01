import json
import runpy
import shlex
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

from click.testing import CliRunner

from edsl.skills.cli import _anchor_slug
from edsl.skills.cli import skills as skills_command


def test_catalog_workflows_find_their_bundled_skill():
    catalog = json.loads(Path("harnesses/trials/catalog.json").read_text())
    runner = CliRunner()
    for task in catalog.values():
        for query in task.get("queries", []):
            response = runner.invoke(
                skills_command, ["search", query, "--limit", "3", "--snippets"]
            )
            assert response.exit_code == 0, response.output
            result = json.loads(response.output)
            assert result["status"] == "ok" and not result["warnings"], response.output
            hits = result["data"]["results"]
            expected = task["skill"]
            assert any(row["name"] == expected and row["snippet"] for row in hits), (
                query, expected, [row["name"] for row in hits]
            )


def test_skills_index_advertises_package_guide():
    result = CliRunner().invoke(skills_command, [])

    assert result.exit_code == 0, result.output
    envelope = json.loads(result.output)
    assert envelope["status"] == "ok"
    assert "guide" in envelope["data"]["commands"]
    assert set(envelope["data"]["commands"]) == set(skills_command.commands)


def test_skills_index_routes_to_runnable_task_entrypoints():
    runner = CliRunner()
    index = json.loads(runner.invoke(skills_command, []).output)["data"]
    expected = {
        "edsl-surveys", "edsl-run", "edsl-agent-lists", "edsl-human-survey",
        "edsl-human-survey-paper", "edsl-results", "edsl-interactive-html-pages",
        "edsl-results-scoring", "edsl-results-classification", "edsl-results-weighting",
    }
    found = set()
    for route in index["tasks"]:
        ep, group, *args = shlex.split(route["show_command"])
        assert route["task"] and (ep, group) == ("ep", "skills")
        text = runner.invoke(skills_command, args)
        assert text.exit_code == 0, text.output
        assert "\n## SKILL.md\n" in text.output
        result = runner.invoke(skills_command, [*args, "--json"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["reference"] == "SKILL.md"
        found.add(data["name"])
    assert expected <= found
    fallback = shlex.split(index["search_command"].replace("<task topic>", "shared state"))
    from edsl.__main__ import app

    assert fallback[:2] == ["ep", "search"]
    assert fallback[3:] == ["--kind", "skill", "--kind", "package"]
    response = runner.invoke(app, fallback[1:])
    assert response.exit_code == 0, response.output
    hits = json.loads(response.stdout)["data"]["results"]
    assert hits[0]["name"] == "edsl-shared-state"
    assert hits[0]["next_command"].startswith("ep skills show edsl-shared-state ")


@pytest.mark.parametrize(
    "query, skill",
    [
        ("grade an exam", "edsl-results-scoring"),
        ("checkbox partial credit", "edsl-results-scoring"),
        ("confusion matrix", "edsl-results-classification"),
        ("inter-rater agreement", "edsl-results-classification"),
        ("survey weights", "edsl-results-weighting"),
        ("held-out margins", "edsl-results-weighting"),
    ],
)
def test_find_results_skill(query, skill):
    runner = CliRunner()
    result = runner.invoke(skills_command, ["search", query, "--snippets"])
    assert result.exit_code == 0, result.output
    match = json.loads(result.stdout)["data"]["results"][0]
    assert match["name"] == skill
    command = shlex.split(match["show_command"])
    assert command == ["ep", "skills", "show", skill, "--reference", "SKILL.md"]
    shown = runner.invoke(skills_command, command[2:])
    assert shown.exit_code == 0, shown.output


def test_results_skills_install_with_routing_tags(tmp_path):
    runner = CliRunner()
    result = runner.invoke(skills_command, ["list", "--routing"])
    catalog = {s["name"]: s for s in json.loads(result.stdout)["data"]["skills"]}
    for task in ("scoring", "classification", "weighting"):
        name = "edsl-results-" + task
        assert task in catalog[name]["tags"]
        install = runner.invoke(skills_command, ["install", "--skill", name, "--target", str(tmp_path)])
        assert install.exit_code == 0, install.output
        assert (tmp_path / name / "SKILL.md").is_file()


@pytest.mark.parametrize("query", ["printable survey", "comment card", "bulk scans", "paper survey API"])
def test_find_paper_skill(query):
    result = CliRunner().invoke(skills_command, ["search", query, "--snippets"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"]["results"][0]["name"] == "edsl-human-survey-paper"


def test_paper_skill_install_matches_linked_guides(tmp_path):
    runner = CliRunner()
    name = "edsl-human-survey-paper"
    shown = runner.invoke(skills_command, ["show", "edsl:" + name, "--json"])
    assert shown.exit_code == 0, shown.output
    files = {f["path"]: f["content"] for f in json.loads(shown.stdout)["data"]["files"]}
    assert {
        "SKILL.md",
        "references/questions.md",
        "references/design.md",
        "references/collection.md",
        "references/python.md",
    } <= files.keys()
    installed = runner.invoke(skills_command, ["install", "--skill", name, "--target", str(tmp_path)])
    assert installed.exit_code == 0, installed.output
    for path, content in files.items():
        assert (tmp_path / name / path).read_text(encoding="utf-8") == content


def test_paper_question_guide_matches_renderer():
    from edsl.questions.register_questions_meta import RegisterQuestionsMeta
    from edsl.surveys.paper import CHOICES
    from edsl.surveys.paper_fields import EXTENDED

    reference = "references/questions.md"
    result = CliRunner().invoke(
        skills_command, ["show", "edsl-human-survey-paper", "--reference", reference, "--json"]
    )
    assert result.exit_code == 0, result.output
    guide, = json.loads(result.stdout)["data"]["files"]
    assert guide["path"] == reference
    rows = [
        line.split("|")
        for line in guide["content"].splitlines()
        if line.startswith("| ") and "| `" in line
    ]
    documented = {row[2].strip(" `"): row[3].strip(" `") for row in rows}
    registry = RegisterQuestionsMeta.question_types_to_classes()
    expected = CHOICES | EXTENDED | {"free_text"}
    assert documented == {kind: registry[kind].__name__ for kind in expected}
    assert len(rows) == len(expected)


def test_html_heading_and_link_fragments_share_a_slug():
    heading = "Per-question model + system prompt (`thinking_question`)"
    fragment = "per-question-model--system-prompt-thinking_question"

    assert _anchor_slug(heading) == _anchor_slug(fragment)


def test_installed_interactive_page_embeds_only_grouped_data(tmp_path):
    from edsl.base.html_artifacts import EDSL_BRAND_HTML

    name = "edsl-interactive-html-pages"
    _install("--target", tmp_path, "--skill", name)
    builder = runpy.run_path(str(tmp_path / name / "scripts" / "answer_shares.py"))
    source = tmp_path / "counts.csv"
    source.write_text(
        'segment,answer,n,private\n007,"Tea, </script>",12,omit-me\n008,Coffee,3,omit-me\n',
        encoding="utf-8",
    )
    rows = builder["read_counts"](source)
    page = builder["build_page"](rows, "Coffee & tea", "Group", "<sample>")
    assert EDSL_BRAND_HTML in page
    assert "omit-me" not in page and "<sample>" not in page
    assert page.count("</script>") == 1
    embedded, _ = json.JSONDecoder().raw_decode(page.split("const ROWS = ", 1)[1])
    assert embedded == [["007", "Tea, </script>", 12], ["008", "Coffee", 3]]


def test_interactive_page_export_keeps_answers_without_a_period(tmp_path, monkeypatch):
    from edsl import Results
    from edsl.__main__ import app

    name = "edsl-interactive-html-pages"
    _install("--target", tmp_path, "--skill", name)
    skill = tmp_path / name
    guide = (skill / "SKILL.md").read_text(encoding="utf-8")
    command = guide.split("ep results sql results.ep --query ", 1)[1].split("```", 1)[0]

    monkeypatch.chdir(tmp_path)
    results = Results.example()
    for row, period in zip(results, [None, "", "morning", "   "]):
        row.scenario["period"] = period
    results.git.save(tmp_path / "results.ep", sync_coop=False)
    result = CliRunner().invoke(
        app, ["results", "sql", "results.ep", "--query", *shlex.split(command)]
    )
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)
    assert receipt["status"] == "ok" and not receipt["warnings"], result.output

    builder = runpy.run_path(str(skill / "scripts" / "answer_shares.py"))
    assert builder["read_counts"](tmp_path / "counts.csv") == [
        ["(Missing period)", "Great", 1],
        ["(Missing period)", "OK", 2],
        ["morning", "Terrible", 1],
    ]


def test_interactive_page_sorts_compares_and_exports_offline(tmp_path):
    import csv
    import os

    channel = os.environ.get("EDSL_OFFLINE_BROWSER")
    if not channel:
        pytest.skip("Set EDSL_OFFLINE_BROWSER=chrome to run the installed browser.")
    playwright = pytest.importorskip("playwright.sync_api")
    name = "edsl-interactive-html-pages"
    _install("--target", tmp_path, "--skill", name)
    builder = runpy.run_path(str(tmp_path / name / "scripts" / "answer_shares.py"))
    rows = [["A", "42", 3], ["A", "7", 1], ["B", "8.5", 2], ["B", "7", 1]]
    path = tmp_path / "answers.html"
    path.write_text(builder["build_page"](rows, "Picks", "Prompt", "Test"), encoding="utf-8")
    with playwright.sync_playwright() as p, p.chromium.launch(channel=channel) as browser:
        page = browser.new_page(offline=True)
        page.goto(path.as_uri())
        answers = page.locator("tbody td:first-child")
        assert answers.all_text_contents() == ["42", "7", "8.5"]
        page.select_option("#sort", "name")
        assert answers.all_text_contents() == ["7", "8.5", "42"]
        page.select_option("#group", "A")
        assert answers.all_text_contents() == ["7", "42"]
        assert page.locator(".percent").all_text_contents() == ["25.0%", "75.0%"]

        comparison = tmp_path / "comparison.html"
        comparison.write_text(
            builder["build_page"](
                rows + [["C", "7", 0]], "Picks", "Prompt", "Test", compare=True
            ),
            encoding="utf-8",
        )
        page.goto(comparison.as_uri())
        page.fill("#search", "42")
        assert page.locator("tbody td").all_text_contents() == ["42", "75.0%", "0.0%", "—"]
        with page.expect_download() as download:
            page.click("#download")
        with download.value.path().open(encoding="utf-8", newline="") as stream:
            assert list(csv.reader(stream)) == [
                ["segment", "answer", "n", "total", "share"],
                ["A", "42", "3", "4", "0.75"],
                ["B", "42", "0", "3", "0"],
                ["C", "42", "0", "0", ""],
            ]
        page.fill("#search", "missing")
        assert page.locator("#download").is_disabled()
        page.click("#reset")
        assert page.locator("tbody tr").count() == 3
        page.select_option("#group", "B")
        assert page.locator(".percent").all_text_contents() == ["66.7%", "33.3%"]


def test_installed_self_play_example_learns_winning_moves_without_rust(tmp_path):
    name = "edsl-shared-state-rust"
    result = CliRunner().invoke(
        skills_command, ["install", "--skill", name, "--target", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["status"] == "ok"
    demo = runpy.run_path(str(tmp_path / name / "scripts" / "self_play.py"))
    policy = demo["train"](demo["game"](), episodes=500, seed=7)
    for left in range(1, 11):
        assert 1 <= policy[left] <= min(2, left)
        if left % 3:
            assert (left - policy[left]) % 3 == 0


def test_skills_routing_lists_linked_worked_example_reference():
    result = CliRunner().invoke(skills_command, ["list", "--routing"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    shared_state = next(
        item for item in data["skills"] if item["name"] == "edsl-shared-state"
    )
    path = "references/examples.md"
    assert path in shared_state["references"]
    assert shared_state["reference_commands"][path] == (
        "ep skills show edsl-shared-state --reference " + path
    )


def test_skills_show_fetches_worked_examples_as_a_reference():
    path = "references/examples.md"
    result = CliRunner().invoke(
        skills_command,
        ["show", "edsl-shared-state", "--reference", path, "--json"],
    )

    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    expected = Path("edsl/skills/edsl-shared-state") / path
    assert data["reference"] == path
    assert data["files"][0]["content"] == expected.read_text(encoding="utf-8")


def test_search_accepts_unquoted_terms_with_options():
    runner = CliRunner()
    quoted = runner.invoke(skills_command, ["search", "survey questions", "--snippets", "--limit", "2"])
    separate = runner.invoke(skills_command, ["search", "survey", "--snippets", "questions", "--limit", "2"])
    assert quoted.exit_code == separate.exit_code == 0
    assert json.loads(quoted.stdout) == json.loads(separate.stdout)
    data = json.loads(separate.stdout)["data"]
    assert data["query"] == "survey questions" and data["results"]

    for args in ([], [" "], ["survey", "--unknown-option"]):
        assert runner.invoke(skills_command, ["search", *args]).exit_code == 2


def test_skills_search_indexes_worked_example_references():
    result = CliRunner().invoke(skills_command, ["search", "fold", "--snippets"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    shared_state = next(
        item for item in data["results"] if item["name"] == "edsl-shared-state"
    )
    assert shared_state["match"] == "content"
    assert shared_state["snippet"]["path"] == "references/examples.md"


@pytest.mark.parametrize(
    "query,expected",
    [
        ("process simulation", "edsl-simulations"),
        ("paired experiments", "edsl-simulations"),
        ("compare mechanisms", "edsl-simulations"),
        ("measure saved simulation results", "edsl-simulations"),
        ("joint outcomes", "edsl-simulations"),
        ("GMM", "edsl-simulations"),
        ("cross-validation", "edsl-simulations"),
        ("generative agents", "edsl-simulations"),
        ("structural causal models", "edsl-simulations"),
        ("SimPy", "edsl-simulations"),
        ("discrete events", "edsl-simulations"),
        ("take a survey", "edsl-surveys"),
        ("resume interviews", "edsl-surveys"),
        ("survey quotas", "edsl-shared-state"),
        ("live poll results", "edsl-shared-state"),
        ("compile simulation plans", "edsl-shared-state-rust"),
    ],
)
def test_simulation_and_survey_skill_routing(query, expected):
    result = CliRunner().invoke(skills_command, ["search", query, "--limit", "1"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"]["results"][0]["name"] == expected


def test_process_guide_runs_from_installed_skill(tmp_path):
    runner = CliRunner()
    name = "edsl-simulations"
    result = runner.invoke(
        skills_command, ["install", "--skill", name, "--target", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    bundle = tmp_path / name
    for path in ("SKILL.md", "references/processes.md"):
        guide = (bundle / path).read_text(encoding="utf-8")
        # The first example in each guide is self-contained and needs no Cargo.
        code = guide.split("```python\n", 1)[1].split("```", 1)[0]
        scope = {}
        exec(compile(code, str(bundle / path), "exec"), scope)
        one, two = scope["rows"]
        assert one["rejections"] == two["rejections"] == 0
        assert len(one["abandoned"]) > 0 and not two["abandoned"]
        assert len(one["completed"]) + len(one["abandoned"]) == len(two["completed"])


def test_installed_paired_guide_reproduces_joint_counts(tmp_path, monkeypatch):
    from edsl.__main__ import app
    from edsl.sharedstate import CausalComparison

    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    name = "edsl-simulations"
    installed = runner.invoke(
        skills_command, ["install", "--skill", name, "--target", str(tmp_path)]
    )
    assert installed.exit_code == 0, installed.output
    path = tmp_path / name / "references" / "paired-experiments.md"
    guide = path.read_text(encoding="utf-8")
    pilot = guide.split("```python\n", 1)[1].split("```", 1)[0]
    exec(compile(pilot, str(path), "exec"), {})
    saved = CausalComparison.from_json(Path("comparison.json").read_text())
    command = guide.split("```bash\n")[-1].split("```", 1)[0].replace("\\\n", " ")
    ep, *args = shlex.split(command)
    assert ep == "ep"
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    response = json.loads(result.output)
    assert response["status"] == "ok" and not response["warnings"]
    data = response["data"]
    assert data["seeds"] == len(saved.seeds) == 4
    assert Path("paired.html").is_file()
    patterns = data["patterns"]
    for level in (0.5, 0.75, 1.0):
        for model in ("Simultaneous", "Random order"):
            group = [r for r in patterns if r["model"] == model and r["level"] == level]
            assert sum(r["count"] for r in group) == data["seeds"]
            if model == "Simultaneous":
                assert all(r["directions"]["drift"] == "unchanged" for r in group)


def test_simpy_search_and_installed_plan_guides(tmp_path):
    runner = CliRunner()
    result = runner.invoke(skills_command, ["search", "SimPy", "--snippets"])
    assert result.exit_code == 0, result.output
    hits = {row["name"] for row in json.loads(result.stdout)["data"]["results"]}
    for name, path in [
        ("edsl-simulations", "references/discrete-events.md"),
        ("edsl-shared-state-rust", "references/typed-plans.md"),
    ]:
        assert name in hits
        shown = runner.invoke(skills_command, ["show", name, "--reference", path, "--json"])
        assert shown.exit_code == 0, shown.output
        guide = json.loads(shown.stdout)["data"]["files"][0]["content"]
        installed = runner.invoke(
            skills_command, ["install", "--skill", name, "--target", str(tmp_path)]
        )
        assert installed.exit_code == 0, installed.output
        assert (tmp_path / name / path).read_text(encoding="utf-8") == guide


def test_skills_search_discovers_public_packages_by_method():
    runner = CliRunner()
    for query in ("MaxDiff", "best-worst scaling", "green"):
        result = runner.invoke(skills_command, ["search", query, "--limit", "1", "--snippets"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        package, = data["packages"]
        assert package["name"] == "Green"
        assert package["kind"] == "external_package"
        assert package["guide_command"] == "ep skills guide Green"
        assert package["guide_url"].endswith("/green/docs_content/workflow.md")
        assert "MaxDiff" in package["methods"]
        assert package["repository"] == "https://github.com/expectedparrot/green"
        assert package["readme_url"] == "https://raw.githubusercontent.com/expectedparrot/green/HEAD/README.md"
        assert all(skill["name"] != "Green" for skill in data["results"])

    human = runner.invoke(skills_command, ["search", "MaxDiff", "--human"])
    assert human.exit_code == 0
    assert "Green [external package]" in human.output
    assert package["readme_url"] in human.output
    assert package["guide_command"] in human.output


def test_skills_search_keeps_unrelated_packages_out():
    result = CliRunner().invoke(skills_command, ["search", "edsl-shared-state", "--limit", "1"])
    assert result.exit_code == 0
    data = json.loads(result.output)["data"]
    assert [row["name"] for row in data["results"]] == ["edsl-shared-state"]
    assert data["packages"] == []


def test_directory_catalog_entries_are_unique_and_searchable():
    catalog = json.loads(Path("edsl/skills/packages.json").read_text())
    assert len({p["name"].casefold() for p in catalog}) == len(catalog)
    assert len({p["repository"] for p in catalog}) == len(catalog)
    for entry in catalog:
        assert entry["repository"].startswith("https://github.com/expectedparrot/")
        prefix = entry["repository"].replace("github.com", "raw.githubusercontent.com") + "/HEAD/"
        assert entry["guide_url"].startswith(prefix)
        assert entry["guide_url"].endswith(".md")
        cli = entry["repository"].rsplit("/", 1)[-1]
        assert entry["installed_guide_command"] == f"{cli} guide"
        if "installed_next_command" in entry:
            assert entry["installed_next_command"] == f"{cli} next"
        assert entry["description"]
        assert entry["methods"] and all(entry["methods"])


def test_package_search_recognizes_word_forms_across_research_methods():
    runner = CliRunner()
    for query, expected in (
        ("forecast", {"Predict"}),
        ("forecasts", {"Predict"}),
        ("rank ballots", {"Voting"}),
        ("coded interviews", {"Bewley"}),
        ("review manuscripts", {"Katz"}),
        ("forec", set()),
        ("forecast ballots", set()),
    ):
        result = runner.invoke(skills_command, ["search", query])
        assert result.exit_code == 0, result.output
        assert {p["name"] for p in json.loads(result.output)["data"]["packages"]} == expected


def test_package_search_recovers_supported_partial_matches():
    runner = CliRunner()
    for query, expected in (
        ("forecasting scoring probabilities", ["Predict"]),
        ("staff hiring application database", ["Spence"]),
        ("sensitivity analysis", []),  # "price sensitivity" and "conjoint analysis" are separate methods.
    ):
        result = runner.invoke(skills_command, ["search", query, "--limit", "1"])
        assert result.exit_code == 0, result.output
        assert [p["name"] for p in json.loads(result.output)["data"]["packages"]] == expected


def test_partial_package_search_weights_rare_terms(tmp_path, monkeypatch):
    from edsl.skills import cli

    monkeypatch.setattr(cli, "SKILLS_ROOT", tmp_path)
    catalog = [
        {"name": name, "methods": [], "description": terms}
        for name, terms in [
            ("Alpha", "candidate panel"),
            ("Beta", "candidate attrition"),
            ("Gamma", "candidate panel"),
            ("Delta", "candidate panel"),
        ]
    ]
    (tmp_path / "packages.json").write_text(json.dumps(catalog))
    result = CliRunner().invoke(skills_command, ["search", "candidate panel attrition", "--limit", "2"])
    assert result.exit_code == 0, result.output
    assert [p["name"] for p in json.loads(result.output)["data"]["packages"]] == ["Beta", "Alpha"]


def test_inflected_skill_search_reports_the_source_passage(tmp_path, monkeypatch):
    from edsl.skills import cli

    monkeypatch.setattr(cli, "SKILLS_ROOT", tmp_path)
    (tmp_path / "packages.json").write_text("[]")
    skill = tmp_path / "edsl-demo"
    skill.mkdir()
    (skill / "SKILL.md").write_text("# Methods\n\nAnalysts coded the interviews independently.\n")
    result = CliRunner().invoke(skills_command, ["search", "interview coding", "--snippets"])
    assert result.exit_code == 0, result.output
    hit, = json.loads(result.output)["data"]["results"]
    assert hit["match"] == "content"
    assert hit["snippet"]["path"] == "SKILL.md"
    assert "coded the interviews" in hit["snippet"]["text"]

def test_package_guide_reads_named_package_before_install(monkeypatch):
    guide = "# Étude\n"
    fetch = Mock(return_value=Mock(content=guide.encode("utf-8")))
    monkeypatch.setattr(requests, "get", fetch)
    runner = CliRunner()
    result = runner.invoke(skills_command, ["guide", "zWiLl"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    url = "https://raw.githubusercontent.com/expectedparrot/zwill/HEAD/zwill/guides/agent-workflow.md"
    assert data == {"name": "Zwill", "guide_url": url, "content": guide,
                    "installed_guide_command": "zwill guide", "installed_next_command": "zwill next"}
    fetch.assert_called_once_with(url, timeout=20)
    assert runner.invoke(skills_command, ["guide", "Zwill", "--human"]).output == guide


def test_package_guide_unknown_name_does_not_fetch(monkeypatch):
    fetch = Mock()
    monkeypatch.setattr(requests, "get", fetch)
    result = CliRunner().invoke(skills_command, ["guide", "unknown"])
    assert result.exit_code == 3
    assert json.loads(result.output)["error"]["code"] == "PACKAGE_NOT_FOUND"
    fetch.assert_not_called()


@pytest.mark.parametrize("response", [
    Mock(raise_for_status=Mock(side_effect=requests.HTTPError("404"))),
    Mock(content=b""),
    Mock(content=b"\xff"),
    requests.Timeout("timed out"),
])
def test_package_guide_fetch_failures_include_source(monkeypatch, response):
    fetch = Mock(side_effect=response) if isinstance(response, Exception) else Mock(return_value=response)
    monkeypatch.setattr(requests, "get", fetch)
    result = CliRunner().invoke(skills_command, ["guide", "Zwill"])
    assert result.exit_code == 6
    failure = json.loads(result.output)["error"]
    assert failure["code"] == "REMOTE_ERROR"
    assert "raw.githubusercontent.com/expectedparrot/zwill/" in failure["suggestion"]

def test_stateless_package_uses_readme_and_omits_project_command(monkeypatch):
    monkeypatch.setattr(requests, "get", Mock(return_value=Mock(content=b"# Quick start")))
    result = CliRunner().invoke(skills_command, ["guide", "conversation"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["guide_url"].endswith("/README.md")
    assert data["installed_guide_command"] == "conversation guide"
    assert "installed_next_command" not in data


@pytest.mark.parametrize("name", ["edsl-surveys", "edsl:edsl-surveys"])
def test_guide_returns_just_the_local_overview(name, monkeypatch):
    fetch = Mock()
    monkeypatch.setattr(requests, "get", fetch)
    runner = CliRunner()
    result = runner.invoke(skills_command, ["guide", name])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["name"] == "edsl-surveys"
    assert data["show_command"] == "ep skills show edsl-surveys"
    assert "references/qualtrics-migration.md" in data["content"]
    assert runner.invoke(skills_command, ["guide", name, "--human"]).output == data["content"]
    fetch.assert_not_called()


def test_show_package_uses_existing_guide_and_checks_selectors(monkeypatch):
    fetch = Mock(return_value=Mock(content=b"# Package guide"))
    monkeypatch.setattr(requests, "get", fetch)
    runner = CliRunner()
    for extra in (["--html"], ["--reference", "SKILL.md"], ["--script", "foo"]):
        result = runner.invoke(skills_command, ["show", "Zugunruhe", *extra])
        assert result.exit_code == 2
        assert "ep skills guide Zugunruhe" in json.loads(result.output)["error"]["suggestion"]
    fetch.assert_not_called()
    assert runner.invoke(skills_command, ["show", "zugunruhe"]).output == "# Package guide\n"
    assert runner.invoke(skills_command, ["show", "zugunruhe", "--human"]).output == "# Package guide\n"
    assert fetch.call_count == 2


def test_qualtrics_import_search_surfaces_both_source_workflows():
    runner = CliRunner()
    data = json.loads(runner.invoke(skills_command, ["search", "Qualtrics import", "--snippets"]).output)["data"]
    assert "Zugunruhe" in [row["name"] for row in data["packages"]]
    assert "edsl-surveys" in [row["name"] for row in data["results"]]
    ref = runner.invoke(skills_command, ["show", "edsl:edsl-surveys", "--reference", "references/qualtrics-migration.md"])
    assert ref.exit_code == 0, ref.output
    assert "ChoiceOrder" in ref.output


def test_search_matches_parent_heading_and_text_in_one_section(tmp_path, monkeypatch):
    from edsl.skills import cli

    monkeypatch.setattr(cli, "SKILLS_ROOT", tmp_path)
    (tmp_path / "packages.json").write_text("[]")
    skill = tmp_path / "edsl-notes"
    skill.mkdir()
    (skill / "SKILL.md").write_text("# Methods\n\n[Procedures](procedures.md)\n")
    (skill / "procedures.md").write_text(
        "# Fieldwork\n## Screening\n### Examples\nUse contrasting answers.\n"
        "## Incentives\nEstimate payments.\n"
    )
    runner = CliRunner()
    args = ["search", "fieldwork screening answers"]
    hit, = json.loads(runner.invoke(skills_command, args).output)["data"]["results"]
    assert hit["match"] == "section"
    assert hit["show_command"] == "ep skills show edsl-notes --reference procedures.md"
    hit, = json.loads(runner.invoke(skills_command, [*args, "--snippets"]).output)["data"]["results"]
    assert hit["snippet"]["line"] == 4
    assert hit["snippet"]["path"] == "procedures.md"
    assert not json.loads(runner.invoke(skills_command, ["search", "screening payments"]).output)["data"]["results"]


def test_search_and_link_commands_retrieve_the_identified_resource():
    import shlex

    runner = CliRunner()

    def data(args):
        result = runner.invoke(skills_command, args)
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]

    def fetch(command):
        args = shlex.split(command)
        assert args[:3] == ["ep", "skills", "show"]
        return data([*args[2:], "--json"])

    row = next(row for row in data(["search", "edsl-surveys"])["results"]
               if row["name"] == "edsl-surveys")
    entry = fetch(row["show_command"])
    assert [item["path"] for item in entry["files"]] == ["SKILL.md"]
    for path, command in entry["reference_commands"].items():
        assert fetch(command)["files"][0]["path"] == path
    assert "references/survey-reference.md" in entry["reference_commands"]


def test_item_completion_script_uses_the_exposed_interview(tmp_path):
    import csv
    import subprocess
    import sys

    from edsl import Agent, Model, Question, Results, Scenario, Survey
    from edsl.results.result import Result

    survey = Survey([Question("numerical", question_name="speed", question_text="Rate speed.")])
    def interview(wave, shown, answer):
        return Result(agent=Agent(), scenario=Scenario({"wave": wave}), model=Model("test"),
                      iteration=0, survey=survey, answer={"speed": answer},
                      randomization={"exposure_order": shown})

    results = Results(survey=survey, data=[
        interview(1, ["speed"], 0), interview(2, ["speed"], None), interview(2, [], 4),
        interview(3, [], 9),
    ])
    path = tmp_path / "waves.ep"
    results.git.save(path)
    script = "scripts/item_completion.py"
    reply = CliRunner().invoke(skills_command, ["show", "edsl-results-validation", "--script", script, "--human"])
    assert reply.exit_code == 0, reply.output
    program = tmp_path / "audit.py"
    program.write_text(reply.output)
    output = tmp_path / "coverage.csv"
    subprocess.run([sys.executable, str(program), str(path), "--wave-field", "wave",
                    "--item", "speed", "--min-score", "0", "--max-score", "10",
                    "--output", str(output)], check=True)
    with output.open(newline="") as file:
        assert list(csv.reader(file)) == [
            ["wave", "item", "exposed", "answered", "mean", "completion_rate"],
            ["1", "speed", "1", "1", "0.0", "1.0"],
            ["2", "speed", "1", "0", "", "0.0"],
            ["3", "speed", "0", "0", "", ""],
        ]


def test_show_accepts_qualified_bundle_names_and_returns_canonical_names():
    runner = CliRunner()
    for options in (["--json"], ["--reference", "SKILL.md", "--json"]):
        bare = runner.invoke(skills_command, ["show", "edsl-study-files", *options])
        qualified = runner.invoke(skills_command, ["show", "edsl:edsl-study-files", *options])
        assert bare.exit_code == qualified.exit_code == 0
        assert json.loads(qualified.output) == json.loads(bare.output)
    for name in ("edsl:missing", "ep-agent:edsl-study-files"):
        missing = runner.invoke(skills_command, ["show", name])
        assert missing.exit_code == 3
        assert name in json.loads(missing.output)["error"]["message"]


def _install(*args):
    result = CliRunner().invoke(skills_command, ["install", *map(str, args)])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["data"]


def test_router_description_states_when_to_use_it():
    from edsl.skills.cli import ROUTER, _skills

    router = next(skill for skill in _skills() if skill["name"] == ROUTER)
    assert "Use whenever" in router["description"]
    for topic in ("survey", "label", "classify", "respondents"):
        assert topic in router["description"]


def test_router_copy_preserves_catalog_metadata(tmp_path):
    import yaml

    _install("--target", tmp_path, "--skill", "expectedparrot", "--executable", "/opt/ep/bin/ep")
    installed = (tmp_path / "expectedparrot" / "SKILL.md").read_text(encoding="utf-8")
    header = yaml.safe_load(installed.split("---", 2)[1])
    catalog = CliRunner().invoke(skills_command, ["list", "--routing"])
    skills = json.loads(catalog.stdout)["data"]["skills"]
    router = next(skill for skill in skills if skill["name"] == "expectedparrot")
    assert header["name"] == router["name"]
    assert header["description"] == router["description"]
    assert header["metadata"]["tags"] == router["tags"] == ["edsl", "harness", "routing"]


def test_legacy_router_name_still_shows_the_router():
    result = CliRunner().invoke(skills_command, ["show", "edsl-harness", "--reference", "SKILL.md", "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["name"] == "expectedparrot"


def test_router_copy_replaces_an_earlier_linked_install(tmp_path):
    from edsl.skills.cli import SKILLS_ROOT

    (tmp_path / "edsl-surveys").symlink_to(SKILLS_ROOT / "edsl-surveys", target_is_directory=True)
    (tmp_path / "edsl-harness").symlink_to(SKILLS_ROOT / "edsl-harness", target_is_directory=True)
    (tmp_path / "unrelated").mkdir()
    (tmp_path / "elsewhere").symlink_to(tmp_path / "unrelated", target_is_directory=True)

    data = _install("--target", tmp_path, "--skill", "edsl-harness", "--executable", "/opt/ep/bin/ep")

    assert data["installed"] == [str(tmp_path / "expectedparrot")]
    assert sorted(Path(path).name for path in data["removed"]) == ["edsl-harness", "edsl-surveys"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["elsewhere", "expectedparrot", "unrelated"]
    skill_text = (tmp_path / "expectedparrot" / "SKILL.md").read_text(encoding="utf-8")
    assert skill_text.count("`/opt/ep/bin/ep`") == 1

    _install("--target", tmp_path, "--skill", "expectedparrot", "--executable", "/opt/ep/bin/ep")
    assert (tmp_path / "expectedparrot" / "SKILL.md").read_text(encoding="utf-8") == skill_text


def test_router_copy_removes_only_an_earlier_router_copy(tmp_path):
    old = tmp_path / "edsl-harness"
    old.mkdir()
    (old / "SKILL.md").write_text("---\nname: edsl-harness\n---\n", encoding="utf-8")
    kept = tmp_path / "edsl-harness-notes"
    kept.mkdir()

    data = _install("--target", tmp_path, "--skill", "expectedparrot")

    assert data["removed"] == [str(old)]
    assert kept.is_dir()


def test_executable_cannot_be_recorded_in_links(tmp_path):
    result = CliRunner().invoke(skills_command, ["install", "--target", str(tmp_path), "--link", "--executable", "/x/ep"])

    assert result.exit_code != 0
    assert not any(tmp_path.iterdir())


def test_show_prints_markdown_and_returns_json_on_request():
    runner = CliRunner()
    text = runner.invoke(skills_command, ["show", "edsl-surveys", "--reference", "SKILL.md"])
    assert text.exit_code == 0, text.output
    assert text.output.startswith("# edsl-surveys\n") and "\n## SKILL.md\n" in text.output
    assert runner.invoke(skills_command, ["show", "edsl-surveys", "--reference", "SKILL.md", "--human"]).output == text.output
    envelope = json.loads(runner.invoke(skills_command, ["show", "edsl-surveys", "--json"]).output)
    assert envelope["status"] == "ok" and envelope["data"]["name"] == "edsl-surveys"
    for pair in (["--json", "--human"], ["--json", "--html"], ["--human", "--html"]):
        assert runner.invoke(skills_command, ["show", "edsl-surveys", *pair]).exit_code == 2


def test_claude_forms_hooks_let_the_session_continue_when_the_server_fails(tmp_path):
    from edsl.harnesses.claude_code.configure import configure

    plugin = configure(tmp_path / "plugin", "/opt/ep", tmp_path / "state")
    hooks = json.loads((plugin / "hooks/hooks.json").read_text())["hooks"]
    forms = [hook for entries in hooks.values() for entry in entries
             for hook in entry["hooks"] if hook["type"] == "mcp_tool"]
    assert forms and all(hook["onFailure"] == "continue" for hook in forms)


def test_copy_conflict_preserves_installed_links(tmp_path):
    from edsl.skills.cli import SKILLS_ROOT

    for name in ("edsl-harness", "edsl-surveys"):
        (tmp_path / name).symlink_to(SKILLS_ROOT / name, target_is_directory=True)
    (tmp_path / "expectedparrot").symlink_to(tmp_path / "another-install")
    result = CliRunner().invoke(skills_command, [
        "install", "--target", str(tmp_path), "--skill", "expectedparrot"
    ])
    assert json.loads(result.output)["error"]["code"] == "SKILL_CONFLICT"
    for name in ("edsl-harness", "edsl-surveys"):
        assert (tmp_path / name).readlink() == SKILLS_ROOT / name


def test_top_level_guide_defaults_to_the_router():
    import edsl.__main__ as cli_module

    runner = CliRunner()
    top = runner.invoke(cli_module.app, ["guide"])
    nested = runner.invoke(skills_command, ["guide", "expectedparrot"])

    assert top.exit_code == 0, top.output
    assert json.loads(top.output) == json.loads(nested.output)
    assert json.loads(top.output)["data"]["name"] == "expectedparrot"


def test_top_level_guide_accepts_a_name_and_human_output():
    import edsl.__main__ as cli_module

    runner = CliRunner()
    named = json.loads(runner.invoke(cli_module.app, ["guide", "edsl-shared-state"]).output)
    human = runner.invoke(cli_module.app, ["guide", "--human"])

    assert named["data"]["name"] == "edsl-shared-state"
    assert human.exit_code == 0
    assert human.output.startswith("---\nname: expectedparrot")


def test_top_level_index_lists_guide():
    import edsl.__main__ as cli_module

    index = json.loads(CliRunner().invoke(cli_module.app, []).output)
    assert "guide" in index["data"]["commands"]


@pytest.mark.parametrize("link", [False, True])
def test_install_replaces_links_to_another_edsl(tmp_path, link):
    from edsl.skills.cli import SKILLS_ROOT

    target = tmp_path / "skills"
    target.mkdir()
    # The other environment may be gone, which leaves dangling links.
    other = tmp_path / "old-venv/lib/python3.12/site-packages/edsl/skills"
    for name in ("expectedparrot", "edsl-surveys"):
        (target / name).symlink_to(other / name, target_is_directory=True)
    unrelated = tmp_path / "team/skills/edsl-notes"
    (target / "edsl-notes").symlink_to(unrelated, target_is_directory=True)
    result = CliRunner().invoke(skills_command, [
        "install", "--target", str(target), "--skill", "expectedparrot", *(["--link"] if link else [])
    ])
    assert result.exit_code == 0, result.output
    removed = json.loads(result.output)["data"]["removed_links"]
    # Copying removes the other linked skills too; linking changes only what was asked for.
    expected = ["expectedparrot"] if link else ["edsl-surveys", "expectedparrot"]
    assert removed == {str(target / name): str(other / name) for name in expected}
    assert (target / "expectedparrot/SKILL.md").is_file()
    assert (target / "expectedparrot").is_symlink() is link
    if link:
        assert (target / "expectedparrot").readlink() == SKILLS_ROOT / "expectedparrot"
    assert (target / "edsl-notes").readlink() == unrelated


def test_bundled_skill_links_resolve():
    from edsl.skills.check_links import check

    assert check() == []


def test_link_checker_skips_only_fenced_examples():
    from edsl.skills.check_links import _links

    text = "[a](a.md)\n\n  ```markdown\n  ![x](x.png)\n  ```\n\n[b](b.md)\n"
    assert _links(text) == ["a.md", "b.md"]
