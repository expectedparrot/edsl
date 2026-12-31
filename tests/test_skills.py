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
        "edsl-human-survey-paper", "edsl-results",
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
    assert "data.service_inputs" in ref.output
    assert "data.location_maps" in ref.output
    area = runner.invoke(skills_command, ["show", "edsl-human-survey", "--reference", "references/location-maps.md"])
    assert area.exit_code == 0, area.output
    assert "LocationMap(" in area.output


def test_repeated_block_guidance_is_discoverable_without_a_qsf():
    runner = CliRunner()
    result = runner.invoke(skills_command, ["search", "repeated blocks", "--snippets"])
    assert result.exit_code == 0, result.output
    hits = json.loads(result.output)["data"]["results"]
    assert "edsl-surveys" in [hit["name"] for hit in hits]
    ref = runner.invoke(
        skills_command,
        ["show", "edsl-surveys", "--reference", "references/repeated-blocks.md"],
    )
    assert ref.exit_code == 0, ref.output
    content = ref.output
    assert "randomize_block_order" in content
    assert "next_question_with_instructions" in content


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
    assert hit["snippet"]["show_command"] == hit["show_command"]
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


@pytest.mark.parametrize(
    "topic, reference, count",
    [
        ("nested randomizers", "nested-randomizers.md", 2),
        ("conditional arm shuffles", "conditional-arm-shuffles.md", 6),
        ("conditional follow-ups in shuffled blocks", "shuffled-follow-ups.md", 4),
    ],
)
def test_block_randomizer_recipe_is_discoverable_and_executable(tmp_path, topic, reference, count):
    import re
    import shlex
    from edsl.__main__ import app

    runner = CliRunner()
    search = runner.invoke(skills_command, ["search", topic, "--snippets"])
    assert search.exit_code == 0
    assert "edsl-surveys" in [r["name"] for r in json.loads(search.output)["data"]["results"]]
    ref = runner.invoke(
        skills_command,
        ["show", "edsl-surveys", "--reference", f"references/{reference}"],
    )
    assert ref.exit_code == 0, ref.output
    content = ref.output
    recipe = content.split("## Import balanced samples")[0]
    cases = re.search(r"```json\n(.*?)\n```", recipe, re.DOTALL).group(1)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("paths.json").write_text(cases)
        for command in re.findall(r"^ep surveys .*", recipe, re.MULTILINE):
            reply = runner.invoke(app, shlex.split(command)[1:])
            assert reply.exit_code == 0, reply.output
            if command.startswith("ep surveys show "):
                guide = f"ep skills show edsl-surveys --reference references/{reference}"
                assert guide in json.loads(reply.output)["data"]["randomization_guides"]
        assert len(json.loads(reply.output)["data"]["cases"]) == count


def test_retry_recipe_builds_and_checks_both_quizzes(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    brief = "Randomly assign a quiz block with a second attempt after a wrong answer"
    result = runner.invoke(app, ["surveys", "randomization-guides", "--brief", brief])
    guide = json.loads(result.output)["data"]["guides"][0]
    assert guide["design"] == "shuffled-follow-ups"
    result = runner.invoke(app, guide["show_command"].split()[1:])
    content = result.output
    code, = re.findall(r"```python\n(.*?)\n```", content, re.S)
    cases = re.findall(r"```json\n(.*?)\n```", content, re.S)[-1]
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("quiz.py").write_text(code)
        runpy.run_path("quiz.py")
        Path("quiz.json").write_text(cases)
        result = runner.invoke(app, ["surveys", "check-paths", "quiz.ep", "--cases", "quiz.json"])
        assert result.exit_code == 0, result.output
        assert len(json.loads(result.output)["data"]["cases"]) == 4


def test_nested_sampling_recipe_checks_each_selected_topic(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    reply = runner.invoke(skills_command, [
        "show", "edsl-surveys", "--reference", "references/nested-randomizers.md",
    ])
    assert reply.exit_code == 0, reply.output
    content = reply.output
    code, = re.findall(r"```python\n(.*?)\n```", content, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("shopping.py").write_text(code)
        example = runpy.run_path("shopping.py")
        assert len(example["samples"]) == 27
        for filename, outer, inner in (("all_topics.ep", None, 2), ("all_questions.ep", 2, None)):
            reply = runner.invoke(app, ["surveys", "show", filename])
            assert reply.exit_code == 0, reply.output
            saved = json.loads(reply.output)["data"]
            orders = saved["question_order"]["block_order"]
            assert [order.get("sample_size") for order in orders] == [outer, inner, inner, inner]
            assert saved["randomization_guides"][0].endswith("/nested-randomizers.md")
        reply = runner.invoke(app, ["surveys", "show", "shopping.ep"])
        assert reply.exit_code == 0, reply.output
        data = json.loads(reply.output)["data"]
        assert not any(g.endswith("/nested-shuffles.md") for g in data["randomization_guides"])
        assert data["block_order_parents"] == {
            f"{topic}_items": {"parent_order": "sections", "parent_block": topic}
            for topic in ("food", "drinks", "service")
        }


def test_question_draw_within_eligible_sections_keeps_the_sections():
    from edsl.skills.randomization import guides_for_brief

    brief = "Choose two questions from each eligible section and shuffle pages"
    assert "eligible-loop-sample" not in {g["design"] for g in guides_for_brief(brief)}


def test_full_nested_shuffle_rehearses_all_orders(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    reference = "references/nested-shuffles.md"
    result = runner.invoke(skills_command, ["show", "edsl-surveys", "--reference", reference])
    assert result.exit_code == 0, result.output
    content = result.output
    code, = re.findall(r"```python\n(.*?)\n```", content, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("ratings.py").write_text(code)
        example = runpy.run_path("ratings.py")
        assert len(example["orders"]) == 48
        shown = runner.invoke(app, ["surveys", "show", "ratings.ep"])
        assert shown.exit_code == 0, shown.output
        data = json.loads(shown.output)["data"]
        assert data["randomization_guides"][0].endswith(reference)
        assert len(data["block_order_parents"]) == 3


def test_block_sampling_recipes_are_discoverable_from_a_brief():
    for brief, skill in [
        ("show two of three blocks", "edsl-surveys"),
        ("shuffled field assignments", "edsl-surveys"),
        ("balance exposure across respondents", "edsl-shared-state"),
    ]:
        result = CliRunner().invoke(skills_command, ["search", brief, "--snippets"])
        assert result.exit_code == 0, result.output
        assert skill in [item["name"] for item in json.loads(result.output)["data"]["results"]]


def test_qualtrics_even_presentation_finds_import_and_construction_skills():
    result = CliRunner().invoke(
        skills_command, ["search", "Evenly Present Elements", "--snippets"]
    )
    assert result.exit_code == 0, result.output
    matches = {item["name"] for item in json.loads(result.output)["data"]["results"]}
    assert {"edsl-surveys", "edsl-shared-state"} <= matches


def test_balanced_randomizers_recipe_runs_from_saved_survey(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    reference = "references/balanced-randomizers.md"
    response = runner.invoke(
        skills_command, ["show", "edsl-shared-state", "--reference", reference]
    )
    assert response.exit_code == 0, response.output
    content = response.output
    build, rehearse = re.findall(r"```python\n(.*?)\n```", content, re.DOTALL)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("build.py").write_text(build)
        Path("rehearse.py").write_text(rehearse)
        runpy.run_path("build.py")
        response = runner.invoke(app, ["surveys", "show", "balanced.ep"])
        assert response.exit_code == 0, response.output
        data = json.loads(response.output)["data"]
        assert data["block_order_parents"] == {
            "items": {"parent_order": "sections", "parent_block": "products"}
        }
        assert data["randomization_guides"] == [
            "ep skills show edsl-surveys --reference references/nested-randomizers.md",
            "ep skills show edsl-shared-state --reference references/balanced-randomizers.md",
        ]
        draws = data["balanced_allocations"]
        assert {d["question"] for d in draws} == {"topics", "beverages"}
        assert len({d["state_id"] for d in draws}) == 2
        assert all(d["sample_size"] == 2 and len(d["alternatives"]) == 3 for d in draws)
        assert all("seed" not in d for d in draws)
        products = next(b for b in data["question_order"]["blocks"] if b["name"] == "products")
        assert products["questions"] == ["beverages", "tea", "coffee", "juice"]
        runpy.run_path("rehearse.py")


def test_shuffled_choice_recipe_is_discoverable_and_runs(tmp_path):
    import re
    import shlex
    from edsl.__main__ import app

    runner = CliRunner()
    search = runner.invoke(skills_command, ["search", "shuffle choices with repeating labels", "--snippets"])
    assert search.exit_code == 0
    assert "edsl-surveys" in [r["name"] for r in json.loads(search.output)["data"]["results"]]
    ref = runner.invoke(skills_command, [
        "show", "edsl-surveys", "--reference", "references/shuffled-choice-labels.md",
    ])
    assert ref.exit_code == 0, ref.output
    recipe = ref.output
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for command in re.findall(r"^ep surveys .*", recipe, re.MULTILINE):
            reply = runner.invoke(app, shlex.split(command)[1:])
            assert reply.exit_code == 0, reply.output
        shown = json.loads(reply.output)["data"]
        assert "ep skills show edsl-surveys --reference references/shuffled-choice-labels.md" in shown["randomization_guides"]
        assert shown["questions"][0]["option_labels"]["second"] == "{{ scenario.b | verbatim }}"
        assert shown["option_order_check"]["verified_fixed_shuffles"][0]["pinned_slots"] == [
            {"value": "neither", "position": 3}
        ]


def test_answer_review_recipe_is_discoverable_and_executable(tmp_path):
    import re
    import shlex
    from edsl.__main__ import app

    runner = CliRunner()
    search = runner.invoke(skills_command, ["search", "retry a quiz", "--snippets"])
    assert search.exit_code == 0
    assert "edsl-human-survey" in [item["name"] for item in json.loads(search.output)["data"]["results"]]
    ref = runner.invoke(skills_command, [
        "show", "edsl-human-survey", "--reference", "references/humanize-schema.md",
    ])
    assert ref.exit_code == 0, ref.output
    recipe = ref.output.split(
        "### Review an earlier answer"
    )[1].split("### Matrix preselection")[0]
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("review.json").write_text(re.search(r"```json\n(.*?)\n```", recipe, re.DOTALL).group(1))
        for command in re.findall(r"^ep .*", recipe, re.MULTILINE):
            reply = runner.invoke(app, shlex.split(command)[1:])
            assert reply.exit_code == 0, reply.output
        assert json.loads(reply.output)["data"]["review_answers"] == {"review": "East"}


def test_field_shuffle_recipe_round_trip(tmp_path, monkeypatch):
    import re
    import shlex
    from edsl.__main__ import app
    from edsl import QuestionRandom, Survey
    from tests.surveys.test_qsf_stratified_allocation import run

    runner = CliRunner()
    ref = runner.invoke(
        skills_command, ["show", "edsl-surveys", "--reference", "references/field-shuffles.md"]
    )
    assert ref.exit_code == 0, ref.output
    recipe = ref.output
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for command in re.findall(r"^ep surveys .*", recipe, re.MULTILINE):
            reply = runner.invoke(app, shlex.split(command)[1:])
            assert reply.exit_code == 0, reply.output
        survey = Survey.git.load("offers.ep", sync_coop=False)
        for draw, upgrade, expected in [(0.5, None, "standard"), (0.2, 0.1, "express"), (0.2, 0.5, "free")]:
            draws = {"sequence_draw": draw, "upgrade_draw": upgrade}
            calls = []

            def fixed(self, *args, **kwargs):
                calls.append(self.question_name)
                return {"answer": draws[self.question_name]}

            monkeypatch.setattr(QuestionRandom, "answer_question_directly", fixed)
            row, = run(survey, [(expected, "Man", "Older")])
            assert row.answer["final_offer"] == expected
            assert calls == (["sequence_draw"] if upgrade is None else ["sequence_draw", "upgrade_draw"])


def test_contact_input_recipe_builds_both_routes(tmp_path):
    import re
    import shlex
    from edsl.__main__ import app
    from edsl.cli_shared import load_any_object

    runner = CliRunner()
    ref = runner.invoke(
        skills_command, ["show", "edsl-surveys", "--reference", "references/contact-inputs.md"]
    )
    assert ref.exit_code == 0, ref.output
    recipe = ref.output
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("sites.csv").write_text(re.search(r"```csv\n(.*?)\n```", recipe, re.S)[1])
        for command in re.findall(r"^ep .*", recipe, re.MULTILINE):
            result = runner.invoke(app, shlex.split(command)[1:])
            assert result.exit_code == 0, result.output
        job = load_any_object("visits.ep", expected_object_type="Jobs")
        assert [row["site"] for row in job.scenarios] == ["east", "west"]
        for row in [*job.scenarios, {}]:
            value = job.survey["site_code"].answer_question_directly({"scenario": row})["answer"]
            assert value == row.get("site", "")
            next_item = job.survey.next_question("feedback", {"site_code": value})
            assert (getattr(next_item, "question_name", None) == "detail") == (value == "east")


@pytest.mark.parametrize("recipe, survey_file, questions", [
    ("eligible-randomizers", "services.ep", {"assigned"}),
    ("eligible-by-group", "reviews.ep", {"east", "west"}),
])
def test_eligible_randomizer_recipe_reopens_and_runs_all_screening_paths(
    tmp_path, recipe, survey_file, questions
):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    search = runner.invoke(skills_command, ["search", "randomize among eligible blocks", "--snippets"])
    assert search.exit_code == 0, search.output
    matches = {item["name"] for item in json.loads(search.output)["data"]["results"]}
    assert {"edsl-surveys", "edsl-shared-state"} <= matches
    ref = runner.invoke(skills_command, [
        "show", "edsl-shared-state", "--reference", f"references/{recipe}.md",
    ])
    assert ref.exit_code == 0, ref.output
    content = ref.output
    build, rehearse = re.findall(r"```python\n(.*?)\n```", content, re.DOTALL)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("build.py").write_text(build)
        Path("rehearse.py").write_text(rehearse)
        runpy.run_path("build.py")
        shown = runner.invoke(app, ["surveys", "show", survey_file])
        assert shown.exit_code == 0, shown.output
        data = json.loads(shown.output)["data"]
        for command in data["randomization_guides"]:
            guide = runner.invoke(app, command.split()[1:])
            assert guide.exit_code == 0, guide.output
        assert data["randomization_guides"][-1].endswith(f"/{recipe}.md")
        draws = data["balanced_allocations"]
        assert {d["question"] for d in draws} == questions
        assert len({d["state_id"] for d in draws}) == 1
        assert len({d["scope_group"] for d in draws}) == len(draws) == len(questions)
        assert "service-study" not in json.dumps(draws)
        assert all(d["with_eligibility"] and d["eligible_question"] == "pool" for d in draws)
        runpy.run_path("rehearse.py")


@pytest.mark.parametrize("brief, skill, recipe", [
    ("Save the last eligible page in a shuffled survey", "edsl-surveys", "last-eligible-page"),
    ("Record the last block shown in random order", "edsl-surveys", "last-eligible-page"),
    ("nested randomizers sample drinks", "edsl-surveys", "nested-randomizers"),
    ("sample two topics and sample drinks within products", "edsl-surveys", "nested-randomizers"),
    ("balance eligible services by store", "edsl-shared-state", "eligible-by-group"),
    ("sample one prompt and shuffle the rest", "edsl-surveys", "page-slots"),
    ("balance offers within each store", "edsl-shared-state", "stratified-randomizers"),
    ("randomize blocks without repeats", "edsl-shared-state", "distinct-rounds"),
    ("balance only eligible blocks", "edsl-shared-state", "eligible-randomizers"),
    ("randomize among eligible blocks", "edsl-shared-state", "eligible-randomizers"),
    ("randomize among eligible services within each group", "edsl-shared-state", "eligible-by-group"),
    ("balance assignments within groups", "edsl-shared-state", "stratified-randomizers"),
    ("evenly present two of three blocks", "edsl-shared-state", "balanced-randomizers"),
    ("randomly assign a block and set embedded data", "edsl-surveys", "assigned-block-fields"),
])
def test_randomization_brief_finds_runnable_recipe(brief, skill, recipe):
    from edsl.__main__ import app

    runner = CliRunner()
    reply = runner.invoke(skills_command, ["search", brief, "--snippets"])
    assert reply.exit_code == 0, reply.output
    result = json.loads(reply.output)["data"]["results"][0]
    command = result["snippet"]["show_command"]
    assert command == f"ep skills show {skill} --reference references/{recipe}.md"
    catalog = runner.invoke(app, ["surveys", "randomization-guides", "--brief", brief])
    assert catalog.exit_code == 0, catalog.output
    assert json.loads(catalog.output)["data"]["guides"][0]["show_command"] == command
    guide = runner.invoke(skills_command, command.split()[2:])
    assert guide.exit_code == 0, guide.output
    content = guide.output
    expected = "ep surveys create " if recipe == "nested-randomizers" else "```python"
    assert expected in content


def test_fixed_page_slots_recipe_keeps_identical_prompts_separate(tmp_path):
    import re
    import runpy
    import shlex
    from edsl.__main__ import app

    runner = CliRunner()
    command = "ep skills show edsl-surveys --reference references/page-slots.md"
    guide = runner.invoke(app, shlex.split(command)[1:])
    assert guide.exit_code == 0, guide.output
    text = guide.output
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for line in re.findall(r"^ep surveys .*", text, re.MULTILINE):
            result = runner.invoke(app, shlex.split(line)[1:])
            assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert command in data["randomization_guides"]
        block, = data["question_order"]["blocks"]
        assert block["questions"] == ["service_a", "price", "service_b"]
        assert block["fixed_page_slots"] is True
        checks = re.findall(r"```python\n(.*?)\n```", text, re.S)
        assert len(checks) == 4
        for example in checks:
            Path("check.py").write_text(example)
            runpy.run_path("check.py")
        result = runner.invoke(app, ["surveys", "show", "uniform.ep"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert not data.get("balanced_allocations")
        assert command in data["randomization_guides"]
        result = runner.invoke(app, ["surveys", "show", "service.ep"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["balanced_allocations"][0]["question"] == "pick"
        assert command in data["randomization_guides"]


def test_matrix_rows_recipe_pins_a_reference_row(tmp_path):
    import re
    import runpy
    import shlex
    from edsl.__main__ import app

    runner = CliRunner()
    command = "ep skills show edsl-surveys --reference references/matrix-rows.md"
    guide = runner.invoke(app, shlex.split(command)[1:])
    assert guide.exit_code == 0, guide.output
    text = guide.output
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for line in re.findall(r"^ep surveys .*", text, re.MULTILINE):
            result = runner.invoke(app, shlex.split(line)[1:])
            assert result.exit_code == 0, result.output
            if line == "ep surveys show service.ep":
                summary = json.loads(result.output)["data"]
                row, = summary["questions"]
                assert row["items_to_reverse"] == ["Speed", "Care"] and row["consistent_item_reversal"]
                assert summary["scale_direction_randomization"]["method"] == "shared_forward_reverse"
        data = json.loads(result.output)["data"]
        assert command in data["randomization_guides"]
        grid, = data["questions"]
        assert grid["randomize_items"] is True and grid["items_to_pin"] == ["Tuesday"]
        Path("check.py").write_text(re.search(r"```python\n(.*?)\n```", text, re.S)[1])
        runpy.run_path("check.py")


@pytest.mark.parametrize("offer_count", [2, 3])
def test_stratified_randomizers_recipe_balances_within_each_store(tmp_path, offer_count):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    search = runner.invoke(skills_command, ["search", "stratified randomization", "--snippets"])
    assert search.exit_code == 0, search.output
    matches = {item["name"] for item in json.loads(search.output)["data"]["results"]}
    assert {"edsl-surveys", "edsl-shared-state"} <= matches
    command = "ep skills show edsl-shared-state --reference references/stratified-randomizers.md"
    guide = runner.invoke(app, command.split()[1:])
    assert guide.exit_code == 0, guide.output
    content = guide.output
    build, rehearse = re.findall(r"```python\n(.*?)\n```", content, re.DOTALL)
    if offer_count == 3:
        build = build.replace('# "pickup":', '"pickup":')
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("build.py").write_text(build)
        Path("rehearse.py").write_text(rehearse)
        runpy.run_path("build.py")
        shown = runner.invoke(app, ["surveys", "show", "stores.ep"])
        assert shown.exit_code == 0, shown.output
        data = json.loads(shown.output)["data"]
        assert command in data["randomization_guides"]
        assert not any(g.endswith("/eligible-by-group.md") for g in data["randomization_guides"])
        draws = data["balanced_allocations"]
        assert {draw["question"] for draw in draws} == {"east", "west"}
        assert len({draw["state_id"] for draw in draws}) == 2
        example = runpy.run_path("rehearse.py")
        assert len(example["offers"]) == offer_count
        assert len(example["counts"]) == 2 * offer_count


def test_distinct_rounds_recipe_reopens_and_renders_different_shows(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    search = runner.invoke(
        skills_command, ["search", "randomization without repeats across rounds", "--snippets"]
    )
    assert search.exit_code == 0, search.output
    matches = {item["name"] for item in json.loads(search.output)["data"]["results"]}
    assert {"edsl-surveys", "edsl-shared-state"} <= matches
    command = "ep skills show edsl-shared-state --reference references/distinct-rounds.md"
    guide = runner.invoke(app, command.split()[1:])
    assert guide.exit_code == 0, guide.output
    content = guide.output
    build, rehearse = re.findall(r"```python\n(.*?)\n```", content, re.DOTALL)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("build.py").write_text(build)
        Path("rehearse.py").write_text(rehearse)
        runpy.run_path("build.py")
        shown = runner.invoke(app, ["surveys", "show", "shows.ep"])
        assert shown.exit_code == 0, shown.output
        data = json.loads(shown.output)["data"]
        assert command in data["randomization_guides"]
        draws = data["balanced_allocations"]
        assert len({(d["state_id"], d["machine"], d["scope_group"]) for d in draws}) == 1
        assert not any(g.endswith("/stratified-randomizers.md") for g in data["randomization_guides"])
        assert {d["round_id"]: d["uniform"] for d in draws} == {
            "rating": False, "headline": True,
        }
        runpy.run_path("rehearse.py")


def test_interleaved_rounds_recipe_reopens_and_rehearses_retries(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    command = "ep skills show edsl-shared-state --reference references/interleaved-rounds.md"
    guide = runner.invoke(app, command.split()[1:])
    assert guide.exit_code == 0, guide.output
    content = guide.output
    build, rehearse = re.findall(r"```python\n(.*?)\n```", content, re.DOTALL)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for script in (build, rehearse):
            Path("stories.py").write_text(script)
            runpy.run_path("stories.py")
        shown = runner.invoke(app, ["surveys", "show", "stories.ep"])
        assert shown.exit_code == 0, shown.output
        data = json.loads(shown.output)["data"]
        assert data["randomization_guides"][0] == command
        histories = {}
        for draw in data["balanced_allocations"]:
            key = (draw["state_id"], draw["machine"], draw["scope_group"])
            histories.setdefault(key, []).append(draw["round_id"])
        assert len(histories) == 2
        assert all(sorted(ids) == ["headline", "rate"] for ids in histories.values())


@pytest.mark.parametrize("brief", [
    "Let participants select two out of five choices",
    "Display all five answer options in random order",
    "Randomly show two blocks and shuffle the choices",
    "Sample four questions and shuffle their choices",
    "Sample the rows that correspond to earlier checkbox choices",
])
def test_option_sampling_requires_a_draw_of_choices(brief):
    from edsl.skills.randomization import guides_for_brief

    assert "sampled-options" not in {g["design"] for g in guides_for_brief(brief)}


def test_randomization_docs_briefs_find_the_documented_recipe():
    """Exercise the reader's wording, including paraphrases of catalog titles."""
    import re
    from edsl.__main__ import app
    from edsl.skills.randomization import guides_for_brief

    docs = Path(__file__).resolve().parents[1] / "docs/en/latest/guides/survey_randomization.mdx"
    table = docs.read_text(encoding="utf-8").split("| Research brief |", 1)[1].split("\n\n", 1)[0]
    examples = re.findall(r"^\| (.*?) \| `(ep skills show [^`]+)` \|$", table, re.M)
    catalog = {g["show_command"]: g["brief"] for g in guides_for_brief(None)}
    assert {command for _, command in examples} == set(catalog)
    runner = CliRunner()
    for label, command in examples:
        brief = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", label)
        if brief == catalog[command]:
            continue  # Covered by the full catalog test below.
        guides = guides_for_brief(brief)
        assert guides and guides[0]["show_command"] == command, brief
        result = runner.invoke(app, ["skills", "search", brief, "--snippets"])
        assert result.exit_code == 0, result.output
        matches = json.loads(result.output)["data"]["results"]
        assert matches and matches[0]["snippet"]["show_command"] == command, brief


def test_randomization_catalog_routes_each_brief_to_a_fetchable_example():
    import shlex
    from edsl.__main__ import app

    runner = CliRunner()
    result = runner.invoke(app, ["surveys", "randomization-guides"])
    assert result.exit_code == 0, result.output
    guides = json.loads(result.output)["data"]["guides"]
    assert len({g["show_command"] for g in guides}) == len(guides) >= 53
    docs = Path(__file__).resolve().parents[1] / "docs/en/latest/guides/survey_randomization.mdx"
    documented = docs.read_text(encoding="utf-8")
    for guide in guides:
        command = guide["show_command"]
        assert f"`{command}`" in documented, guide
        ranked = runner.invoke(app, ["surveys", "randomization-guides", "--brief", guide["brief"]])
        assert ranked.exit_code == 0, ranked.output
        assert json.loads(ranked.output)["data"]["guides"][0]["show_command"] == command
        hit = runner.invoke(app, ["skills", "search", guide["brief"], "--snippets"])
        assert hit.exit_code == 0, hit.output
        matches = json.loads(hit.output)["data"]["results"]
        assert matches and matches[0]["snippet"]["show_command"] == command, guide
        recipe = runner.invoke(app, shlex.split(command)[1:])
        assert recipe.exit_code == 0, recipe.output
        content = recipe.output
        assert "```python" in content or "ep surveys " in content


@pytest.mark.parametrize("brief, recipe", [
    ("Screen first, then randomly assign eligible respondents to a treatment arm", "screened-draws"),
    ("Only offer one randomly chosen arm to people who pass the screener", "screened-draws"),
    ("Randomly assign eligible participants to one treatment", "screened-draws"),
    ("Randomize participants to one of two groups then shuffle the eligible questions inside the assigned group", "conditional-arm-shuffles"),
    ("Compare earlier numerical answers and draw one qualifying section", "numeric-draws"),
    ("Assign one arm before shuffling the eligible pages", "conditional-arm-shuffles"),
    ("Evenly present two of five blocks and randomly show one question from each", "mixed-nested-draws"),
    ("Balance up to four eligible blocks per volunteer", "eligible-block-samples"),
    ("Evenly present two out of five eligible blocks", "eligible-block-samples"),
    ("Evenly present a subset of eligible sections", "eligible-block-samples"),
    ("Evenly present three of eight questions per respondent", "balanced-question-samples"),
    ("Sample multiple items and balance exposure", "balanced-question-samples"),
    ("Use a balanced question bank", "balanced-question-samples"),
    ("Balance questions within shuffled sections", "balanced-question-samples"),
    ("Shuffle sections and include a balanced question bank", "balanced-question-samples"),
    ("Reassign a treatment after its quota fills", "quota-fallback"),
    ("Balance initial assignments and use a fallback block if the quota fills", "quota-fallback"),
    ("Balance blocks with open quotas", "quota-filtered-draws"),
    ("Balance eligible arms after excluding full quotas", "quota-filtered-draws"),
    ("Balance pictures separately by region", "stratified-images"),
    ("Assign posters evenly within each store", "stratified-images"),
    ("Assign treatments evenly within each region", "stratified-randomizers"),
    ("Randomize the rows of a constant sum question", "shuffled-budgets"),
    ("Shuffle budget options before people allocate points", "shuffled-budgets"),
    ("Assign respondents evenly across conditions within each country", "stratified-randomizers"),
    ("Evenly present one of three conditions within each demographic group", "stratified-randomizers"),
    ("Randomly assign people evenly to arms within each age bracket", "stratified-randomizers"),
    ("Balance treatment assignments by age group", "stratified-randomizers"),
    ("Balance treatment arms then ask for age", "balanced-arms"),
    ("Shuffle sections, shuffle the items inside each, but always end each section with a comment box", "fixed-section-endings"),
    ("Shuffle pages and the questions on each page but keep the last question fixed", "fixed-section-endings"),
    ("Randomize topics and the questions in each, ending each topic with a free text question", "fixed-section-endings"),
    ("Shuffle sections and the questions in each with a comment at the end of the survey", "nested-shuffles"),
    ("Shuffle survey sections and questions in each but keep the last question fixed at the end of each section", "fixed-section-endings"),
    ("Randomize the order of the questions within each block, and the order of blocks", "nested-shuffles"),
    ("Randomly split participants into treatment and control and show follow-up pages in random order depending on answers", "conditional-arm-shuffles"),
    ("Randomly assign participants to one treatment", "assigned-block-fields"),
    ("Balance two treatments among eligible shoppers", "balanced-arms"),
    ("Balance only the treatments for which each participant is eligible", "eligible-randomizers"),
    ("Evenly assign one of three treatments", "balanced-arms"),
    ("Screen first then balance treatment arms across eligible participants", "balanced-arms"),
    ("Screen participants before randomly assigning an arm", "screened-draws"),
    ("Pick a random treatment with the same eligibility condition", "screened-draws"),
    ("Assign one arm then shuffle the eligible pages within it", "conditional-arm-shuffles"),
    ("Pick a section and shuffle its optional questions", "conditional-arm-shuffles"),
    ("Shuffle unchecked rows in a matrix", "selected-matrix-rows"),
    ("Shuffle rows matching a previous matrix cell", "selected-matrix-rows"),
    ("Randomize the grid rows for previously selected choices", "selected-matrix-rows"),
    ("Draw without repeats from independent story pools across shuffled rounds", "interleaved-rounds"),
    ("Draw descriptors from separate pools into embedded fields without repeats", "interleaved-rounds"),
    ("Track a passive timer when question slots are shuffled", "shuffled-timer-slots"),
    ("Randomize blocks and ask a repeated prompt only once in the first eligible block", "first-eligible-section"),
    ("Shuffle blocks and pause after whichever comes first", "between-blocks"),
    ("Give everyone two randomly selected questions from each of two randomly selected sections", "nested-randomizers"),
    ("Randomize sections then ask two random questions in each section", "nested-randomizers"),
    ("Randomly choose two eligible sections, then shuffle pages within each section", "eligible-loop-sample"),
    ("Sample up to two qualifying blocks and shuffle the questions inside each", "eligible-loop-sample"),
    ("Randomly pick two of three sections and shuffle the pages in each", "nested-randomizers"),
    ("Shuffle three sections then shuffle the pages inside each section", "nested-shuffles"),
    ("Assign users evenly to two arms and shuffle questions within each arm", "balanced-section-shuffles"),
    ("Assign respondents evenly to two arms and shuffle the pages in each arm", "balanced-section-shuffles"),
    ("Pick two sections and shuffle all their questions", "nested-randomizers"),
    ("Randomize all questions inside each section and randomize the order of the sections", "nested-shuffles"),
    ("Shuffle blocks and their questions independently", "nested-shuffles"),
    ("Evenly present two blocks and evenly present two questions per block", "balanced-randomizers"),
    ("Balance topics then balance questions within each chosen topic", "balanced-randomizers"),
    ("Show two of three topics equally often across people and shuffle all questions within each topic", "balanced-section-shuffles"),
    ("Give each respondent two items from every category and balance exposure across people", "independent-samples"),
    ("Evenly present two of three items from each category", "independent-samples"),
    ("Run two independent balanced randomizers in random order", "independent-samples"),
    ("Shuffle blocks with an embedded data assignment", "shuffled-page-fields"),
    ("Shuffle two independent balanced draws and set flags", "independent-samples"),
    ("Shuffle pages with a hidden embedded data write", "shuffled-page-fields"),
    ("Randomly order three groups, and shuffle questions within each group", "nested-shuffles"),
    ("Randomize sections and questions within sections", "nested-shuffles"),
    ("Shuffle blocks and shuffle the items in each block", "nested-shuffles"),
    ("Pick two blocks at random then pick two questions per block", "nested-randomizers"),
    ("Draw two sections at random, then draw two questions per section", "nested-randomizers"),
    ("Randomly select two topics, then randomly select one question from each", "nested-randomizers"),
    ("Sample pages and ask a follow up if any repeated notice was displayed", "message-exposure"),
    ("Shuffle numeric rows within a commuting questionnaire and display the running total", "numeric-rows"),
    ("Balance topics and shuffle a random sample of questions", "mixed-nested-draws"),
    ("Balance topics and pick two questions at random", "mixed-nested-draws"),
    ("Balance topic exposure and sample questions at random per topic", "mixed-nested-draws"),
    ("Balance sections and within each section randomly sample two items", "mixed-nested-draws"),
    ("Balance outer and inner draws independently", "balanced-randomizers"),
    ("Balance both the outer and inner randomizers", "balanced-randomizers"),
    ("Balance across topics then shuffle every question in each selected topic", "balanced-section-shuffles"),
    ("Evenly present blocks and shuffle the questions within each block", "balanced-section-shuffles"),
    ("Balance topics and randomly order the items inside each topic", "balanced-section-shuffles"),
    ("Balance topics across respondents and randomly sample items within each topic", "mixed-nested-draws"),
    ("Evenly present two of three blocks and randomly select two questions in each", "mixed-nested-draws"),
    ("Loop and merge and follow up when all slider ratings match", "all-loop-ratings"),
    ("Balance the outer draw and use a uniform sample within each selected section", "mixed-nested-draws"),
    ("Balance topics and take a uniform sample of drinks inside products", "mixed-nested-draws"),
    ("Randomly choose two sections and then two blocks within each section", "nested-randomizers"),
    ("Balance eligible products separately in each city", "eligible-by-group"),
    ("Sample two of the products each person selected and ask follow-up questions about each one", "eligible-loop-sample"),
    ("Sample two of the names entered earlier", "eligible-loop-sample"),
    ("Loop and merge with a random subset of checked items", "eligible-loop-sample"),
    ("Balance offers and pipe the assigned offer into grid labels", "treatment-scales"),
    ("Assign treatments evenly and reuse the vignette wording in the rating scale", "treatment-scales"),
    ("Exit the current block and resume at the next randomized section", "shuffle-exits"),
    ("Compare a numerical answer with a sampled threshold", "sampled-thresholds"),
    ("Branch on a bid versus a sampled cutoff", "sampled-thresholds"),
    ("Branch on a random integer and shuffle pages within each range", "integer-routes"),
    ("Use a random ticket to route people to different blocks", "integer-routes"),
    ("Shuffle blocks and pipe an earlier text answer into the next page", "visit-pipes"),
    ("Loop and merge and reuse a submitted name within each row", "visit-pipes"),
    ("Loop and merge with a live follow up on the same page", "live-loop-rows"),
])
def test_skill_search_partial_match_agrees_with_survey_brief(brief, recipe):
    from edsl.__main__ import app

    runner = CliRunner()
    catalog = runner.invoke(app, ["surveys", "randomization-guides", "--brief", brief])
    assert catalog.exit_code == 0, catalog.output
    guide = json.loads(catalog.output)["data"]["guides"][0]
    assert guide["design"] == recipe
    search = runner.invoke(app, ["skills", "search", brief, "--snippets"])
    assert search.exit_code == 0, search.output
    match = json.loads(search.output)["data"]["results"][0]
    assert match["match"] == "partial"
    assert match["matched_terms"] == guide["matched_terms"]
    assert match["snippet"]["show_command"] == match["show_command"] == guide["show_command"]


@pytest.mark.parametrize("brief", [
    "Balance topics across respondents and randomly order the items inside each topic",
    "Randomly select balanced topics within each region",
    "Balance topic assignments and randomly sample items within each topic evenly",
])
def test_single_balanced_draw_does_not_suggest_uniform_inner_sampling(brief):
    from edsl.skills.randomization import guides_for_brief

    assert "mixed-nested-draws" not in {g["design"] for g in guides_for_brief(brief)}


@pytest.mark.parametrize("brief", [
    "Balance each topic across respondents and shuffle topics",
    "Balance topics and shuffle a random sample of questions",
    "Balance both the outer and inner randomizers",
])
def test_full_shuffle_requires_an_inner_permutation(brief):
    from edsl.skills.randomization import guides_for_brief

    assert "balanced-section-shuffles" not in {g["design"] for g in guides_for_brief(brief)}


@pytest.mark.parametrize("brief", [
    "Shuffle questions within each section",
    "Shuffle pages within each section",
    "Shuffle pages within each block and keep the blocks in order",
    "Randomize questions within each block and keep the blocks in order",
    "Shuffle the answer options for questions in each block",
    "Pick two topics and shuffle questions within each topic",
    "Balance sections and shuffle questions within each section",
])
def test_full_nested_shuffle_requires_both_levels(brief):
    from edsl.skills.randomization import guides_for_brief

    assert "nested-shuffles" not in {g["design"] for g in guides_for_brief(brief)}


@pytest.mark.parametrize("brief", [
    "Balance one of several eligible blocks",
    "Balance up to 1 eligible block",
    "Balance one of two eligible arms",
])
def test_single_assignment_does_not_suggest_eligible_sample(brief):
    from edsl.skills.randomization import guides_for_brief

    assert "eligible-block-samples" not in {g["design"] for g in guides_for_brief(brief)}


@pytest.mark.parametrize("brief", [
    "Balance sections and shuffle questions within each section",
    "Balance topics then balance questions within each chosen topic",
    "Balance my bank account and ask questions",
])
def test_question_bank_requires_balancing_questions(brief):
    from edsl.skills.randomization import guides_for_brief

    assert "balanced-question-samples" not in {g["design"] for g in guides_for_brief(brief)}


def test_unrelated_search_does_not_suggest_randomization():
    result = CliRunner().invoke(skills_command, ["search", "balance my household checkbook"])
    assert result.exit_code == 0, result.output
    assert not json.loads(result.output)["data"]["results"]


def test_matrix_write_in_recipe_reopens_and_tests_both_answers(tmp_path):
    import re
    import runpy

    runner = CliRunner()
    reply = runner.invoke(skills_command, [
        "show", "edsl-surveys", "--reference", "references/matrix-write-ins.md",
    ])
    assert reply.exit_code == 0, reply.output
    recipe = reply.output
    build, check, follow, budget = re.findall(r"```python\n(.*?)\n```", recipe, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for code in (build, check, follow, budget):
            Path("example.py").write_text(code)
            runpy.run_path("example.py")


def test_numeric_row_recipe_reopens_both_files_and_checks_all_orders(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    command = "ep skills show edsl-surveys --reference references/numeric-rows.md"
    reply = runner.invoke(app, command.split()[1:])
    assert reply.exit_code == 0, reply.output
    recipe = reply.output
    build, check, duration = re.findall(r"```python\n(.*?)\n```", recipe, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for code in (build, check, duration):
            Path("example.py").write_text(code)
            runpy.run_path("example.py")
        result = runner.invoke(app, "humanize schema validate --survey duration.ep --schema duration.json".split())
        assert result.exit_code == 0, result.output
        shown = runner.invoke(app, ["surveys", "show", "travel.ep"])
        assert shown.exit_code == 0, shown.output
        assert command in json.loads(shown.output)["data"]["randomization_guides"]
        result = runner.invoke(app, "humanize schema validate --survey travel.ep --schema travel.json".split())
        assert result.exit_code == 0, result.output


@pytest.mark.parametrize("recipe_name, filename", [
    ("all-loop-ratings", "waits.ep"), ("message-exposure", "notice.ep"),
])
def test_recipe_checks_plans_and_served_items(tmp_path, recipe_name, filename):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    command = f"ep skills show edsl-surveys --reference references/{recipe_name}.md"
    response = runner.invoke(app, command.split()[1:])
    assert response.exit_code == 0, response.output
    recipe = response.output
    build, check = re.findall(r"```python\n(.*?)\n```", recipe, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("build.py").write_text(build)
        Path("check.py").write_text(check)
        runpy.run_path("build.py")
        result = runner.invoke(app, ["surveys", "show", filename])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert command in data["randomization_guides"]
        runpy.run_path("check.py")


@pytest.mark.parametrize("recipe, filename, children, sample_size", [
    ("mixed-nested-draws", "mixed.ep", {"items": "products"}, 2),
    ("balanced-section-shuffles", "shop.ep", {
        "food_order": "food", "drinks_order": "drinks", "service_order": "service",
    }, None),
])
def test_balanced_parent_recipes_check_plans_and_served_items(
    tmp_path, recipe, filename, children, sample_size
):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    command = f"ep skills show edsl-shared-state --reference references/{recipe}.md"
    response = runner.invoke(app, command.split()[1:])
    assert response.exit_code == 0, response.output
    recipe = response.output
    build, check = re.findall(r"```python\n(.*?)\n```", recipe, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("build.py").write_text(build)
        Path("check.py").write_text(check)
        runpy.run_path("build.py")
        result = runner.invoke(app, ["surveys", "show", filename])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["randomization_guides"].count(command) == 1
        assert [a["question"] for a in data["balanced_allocations"]] == ["topics"]
        assert {k: v["parent_block"] for k, v in data["block_order_parents"].items()} == children
        assert [d.get("sample_size") for d in data["question_order"]["block_order"]] == [None] + [sample_size] * len(children)
        runpy.run_path("check.py")


def test_uniform_block_field_recipe_reopens_and_rehearses_both_arms(tmp_path):
    import re
    import runpy

    runner = CliRunner()
    reply = runner.invoke(skills_command, [
        "show", "edsl-surveys", "--reference", "references/assigned-block-fields.md",
    ])
    assert reply.exit_code == 0, reply.output
    recipe = reply.output
    build, check = re.findall(r"```python\n(.*?)\n```", recipe, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for code in (build, check):
            Path("example.py").write_text(code)
            runpy.run_path("example.py")


@pytest.mark.parametrize("recipe, package", [
    ("conditional-matrix-rows", "people.ep"),
    ("selected-matrix-rows", "commute.ep"),
    ("last-eligible-page", "travel.ep"),
])
def test_conditional_recipes_run_and_reopen(tmp_path, recipe, package):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    command = f"ep skills show edsl-surveys --reference references/{recipe}.md"
    result = runner.invoke(app, command.split()[1:])
    assert result.exit_code == 0, result.output
    guide = result.output
    scripts = re.findall(r"```python\n(.*?)\n```", guide, re.S)
    assert len(scripts) == {"last-eligible-page": 2, "conditional-matrix-rows": 4}.get(recipe, 3)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for code in scripts:
            Path("people.py").write_text(code)
            runpy.run_path("people.py")
        result = runner.invoke(app, ["surveys", "show", package])
        assert result.exit_code == 0, result.output
        assert command in json.loads(result.output)["data"]["randomization_guides"]


def test_card_sort_recipe_reopens_and_checks_both_routes(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    command = "ep skills show edsl-surveys --reference references/group-rank.md"
    result = runner.invoke(app, command.split()[1:])
    assert result.exit_code == 0, result.output
    guide = result.output
    # The fifth block decodes a QSF import report, which this test does not build.
    build, rehearse, write_in, matching, _numeric_export = re.findall(r"```python\n(.*?)\n```", guide, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for code in (build, rehearse, write_in, matching):
            Path("projects.py").write_text(code)
            scope = runpy.run_path("projects.py")
        model = scope["survey"]["colors"].create_response_model()
        model(answer={"Cool": ["Blue"], "Warm": ["Red"]})
        with pytest.raises(ValueError, match="Check each match"):
            model(answer={"Cool": ["Red"], "Warm": ["Blue"]})
        result = runner.invoke(app, ["surveys", "show", "projects.ep"])
        assert result.exit_code == 0, result.output
        assert command in json.loads(result.output)["data"]["randomization_guides"]


@pytest.mark.parametrize("brief,design", [
    ("Randomly show 3 of 10 options", "sampled-options"),
    ("Show two of five answer choices at random", "sampled-options"),
    ("Give everyone a random subset of the choices for a question", "sampled-options"),
    ("Draw three answer options at random, then branch on the respondent's choice", "sampled-options"),
    ("Pick one block and record its code for each question", "assigned-block-fields"),
    ("Draw three pictures as answer choices", "picture-options"),
    ("Shuffle photos and ask why one picture was ranked first", "image-cards"),
    ("Randomize the order of cards and follow up based on where the participant put one", "group-rank"),
    ("Randomly choose two sections and then two blocks within each section", "nested-randomizers"),
    ("Balance treatments separately for each city", "stratified-randomizers"),
    ("Balance eligible products within each site", "eligible-by-group"),
    ("Balance eligible products separately in each city", "eligible-by-group"),
    ("Draw without replacement across rounds", "distinct-rounds"),
    ("Stop at the quota limit even when sections are shuffled", "moving-quotas"),
    ("Randomize the position of the survey exit", "randomized-endings"),
    ("Loop and merge with a live follow up on the same page", "live-loop-rows"),
    ("Collect an email address", None),
])
def test_find_randomization_guide_from_a_paraphrased_brief(brief, design):
    from edsl.__main__ import app

    result = CliRunner().invoke(app, ["surveys", "randomization-guides", "--brief", brief])
    assert result.exit_code == 0, result.output
    guides = json.loads(result.output)["data"]["guides"]
    if design is None:
        assert guides == []
    else:
        assert guides[0]["design"] == design
        assert guides[0]["matched_terms"]
        assert guides[0]["show_command"].endswith(f"references/{design}.md")


@pytest.mark.parametrize("reference", ["score-based-exits", "score-percentages"])
def test_score_exit_recipe_reopens_and_rehearses_the_threshold(tmp_path, reference):
    import re
    import runpy

    runner = CliRunner()
    reply = runner.invoke(skills_command, [
        "show", "edsl-surveys", "--reference", f"references/{reference}.md",
    ])
    assert reply.exit_code == 0, reply.output
    recipe = reply.output
    build, rehearse = re.findall(r"```python\n(.*?)\n```", recipe, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for code in (build, rehearse):
            Path("quiz.py").write_text(code)
            runpy.run_path("quiz.py")


def test_randomized_ending_guide_rehearses_every_permutation(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    command = "ep skills show edsl-surveys --reference references/randomized-endings.md"
    response = runner.invoke(app, command.split()[1:])
    assert response.exit_code == 0, response.output
    recipe = response.output
    build, check = re.findall(r"```python\n(.*?)\n```", recipe, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for code in [build, check]:
            Path("example.py").write_text(code)
            runpy.run_path("example.py")
        result = runner.invoke(app, ["surveys", "show", "optional.ep"])
        assert result.exit_code == 0, result.output
        assert command in json.loads(result.output)["data"]["randomization_guides"]


def test_moving_quota_recipe_reopens_and_counts_only_completed_buyers(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    command = "ep skills show edsl-shared-state --reference references/moving-quotas.md"
    result = runner.invoke(app, command.split()[1:])
    assert result.exit_code == 0, result.output
    guide = result.output
    code, = re.findall(r"```python\n(.*?)\n```", guide, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("buyers.py").write_text(code)
        runpy.run_path("buyers.py")
        result = runner.invoke(app, ["surveys", "show", "buyers.ep"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert command in data["randomization_guides"]
        assert data["completion_quotas"][0]["record_questions"] == ["receipt"]


def test_live_loop_guide_import_and_authoring(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app
    from tests.surveys.test_qsf_loop_rows import with_live_choice

    runner = CliRunner()
    command = "ep skills show edsl-surveys --reference references/live-loop-rows.md"

    def invoke(*args):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]

    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("input.qsf").write_text(json.dumps(with_live_choice()))
        data = invoke("surveys", "import-qsf", "input.qsf", "--output", "loop.ep")
        plan, = data["loop_rows"]
        assert plan["row_ids"] == ["2", "10"]
        assert plan["live_follow_ups"] == ["loop_2_feedback", "loop_10_feedback"]
        assert data["in_page_sources"]["loop_2_feedback"] == ["loop_2_consent"]
        assert data["randomization_guides"].count(command) == 1
        guide = invoke(*command.split()[1:], "--json")["files"][0]["content"]
        code, = re.findall(r"```python\n(.*?)\n```", guide, re.S)
        Path("drinks.py").write_text(code)
        runpy.run_path("drinks.py")
        assert command in invoke("surveys", "show", "drinks.ep")["randomization_guides"]


@pytest.mark.parametrize("skill, recipe, filename", [
    ("edsl-shared-state", "eligible-block-samples", "routes.ep"),
    ("edsl-shared-state", "multi-page-quotas", "travel.ep"),
    ("edsl-shared-state", "balanced-question-samples", "bank.ep"),
    ("edsl-shared-state", "quota-fallback", "fallback.ep"),
    ("edsl-shared-state", "quota-filtered-draws", "clinics.ep"),
    ("edsl-shared-state", "stratified-images", "posters.ep"),
    ("edsl-shared-state", "treatment-scales", "checkout.ep"),
    ("edsl-shared-state", "balanced-arms", "offers.ep"),
    ("edsl-shared-state", "independent-samples", "menus.ep"),
    ("edsl-surveys", "numeric-draws", "bids.ep"),
    ("edsl-surveys", "sampled-options", "menu.ep"),
    ("edsl-surveys", "numeric-row-counts", "ratings.ep"),
    ("edsl-surveys", "shuffled-page-fields", "campaign.ep"),
    ("edsl-surveys", "shuffled-budgets", "services.ep"),
    ("edsl-surveys", "eligible-loop-sample", "drinks.ep"),
    ("edsl-surveys", "shuffle-exits", "rides.ep"),
    ("edsl-surveys", "sampled-thresholds", "prices.ep"),
    ("edsl-surveys", "integer-routes", "tickets.ep"),
    ("edsl-surveys", "visit-pipes", "visits.ep"),
    ("edsl-surveys", "shuffled-timer-slots", "travel.ep"),
    ("edsl-surveys", "first-eligible-section", "commute.ep"),
    ("edsl-surveys", "between-blocks", "travel.ep"),
])
def test_shuffled_assignment_recipe_from_brief(tmp_path, skill, recipe, filename):
    import re
    import runpy
    import shlex
    from edsl.__main__ import app

    runner = CliRunner()
    command = f"ep skills show {skill} --reference references/{recipe}.md"
    result = runner.invoke(app, shlex.split(command)[1:])
    assert result.exit_code == 0, result.output
    content = result.output
    with runner.isolated_filesystem(temp_dir=tmp_path):
        scope = {}  # later blocks may continue an earlier example
        for lang, code in re.findall(r"```(python|sh)\n(.*?)\n```", content, re.DOTALL):
            if lang == "python":
                Path("example.py").write_text(code)
                scope = runpy.run_path("example.py", init_globals=scope)
            else:
                for line in code.splitlines():
                    result = runner.invoke(app, shlex.split(line)[1:])
                    assert result.exit_code == 0, result.output
        result = runner.invoke(app, ["surveys", "show", filename])
        assert result.exit_code == 0, result.output
        if recipe in ("sampled-options", "sampled-thresholds", "balanced-question-samples", "quota-fallback", "eligible-block-samples", "quota-filtered-draws", "stratified-images", "shuffle-exits", "treatment-scales", "integer-routes", "visit-pipes", "eligible-loop-sample", "shuffled-budgets", "independent-samples", "shuffled-timer-slots", "first-eligible-section", "between-blocks", "balanced-arms"):
            guides = json.loads(result.output)["data"]["randomization_guides"]
            assert guides[0] == command
            if recipe == "eligible-loop-sample":
                nested = runner.invoke(app, ["surveys", "show", "drink_pages.ep"])
                assert nested.exit_code == 0, nested.output
                data = json.loads(nested.output)["data"]
                assert data["randomization_guides"][0] == command
                assert len(data["block_order_parents"]) == 3
            if recipe == "eligible-block-samples":
                draw, = json.loads(result.output)["data"]["balanced_allocations"]
                assert draw["allow_shortfall"] and draw["eligible_question"] == "pool"
                assert draw["sample_size"] == 2
            if recipe == "integer-routes":
                assert not any(g.endswith("/shuffle-exits.md") for g in guides)


@pytest.mark.parametrize("brief", [
    "Assign one eligible arm and shuffle all pages",
    "Choose an arm depending on answers then shuffle every page",
    "Balance two arms and shuffle eligible pages within each",
    "Pick a section then sample two eligible questions and shuffle them",
])
def test_eligible_arm_or_sample_is_not_a_conditional_page_shuffle(brief):
    from edsl.skills.randomization import guides_for_brief

    assert "conditional-arm-shuffles" not in {g["design"] for g in guides_for_brief(brief)}


def test_budget_label_guide_builds_and_rehearses_allocations(tmp_path):
    import re
    import runpy
    import shlex
    from edsl.__main__ import app

    runner = CliRunner()
    guide = "ep skills show edsl-surveys --reference references/budget-labels.md"
    reply = runner.invoke(app, guide.split()[1:])
    assert reply.exit_code == 0, reply.output
    content = reply.output
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for command in re.findall(r"^ep surveys .*", content.replace("\\\n", " "), re.MULTILINE):
            reply = runner.invoke(app, shlex.split(command)[1:])
            assert reply.exit_code == 0, reply.output
            if command == "ep surveys show projects.ep":
                shown = reply
        assert json.loads(shown.output)["data"]["budget_label_guide"] == guide
        checks = re.findall(r"```python\n(.*?)\n```", content, re.S)
        assert len(checks) == 2
        for check in checks:
            Path("check.py").write_text(check)
            runpy.run_path("check.py")


@pytest.mark.parametrize("brief", [
    "Randomly assign participants to an eligible arm",
    "Randomly assign eligible respondents to eligible treatments",
    "Check eligibility for each treatment before randomly drawing an arm",
    "Assign one arm before shuffling the eligible pages",
    "Screen respondents first then balance assignments between treatment arms",
    "Randomly assign an arm then screen participants before the follow-up",
    "Screen everyone before a uniform draw of questions",
    "Screen everyone before a random draw of answer choices",
    "Take a uniform draw then screen respondents",
])
def test_screened_draw_requires_a_common_gate_before_the_lottery(brief):
    from edsl.skills.randomization import guides_for_brief

    assert "screened-draws" not in {g["design"] for g in guides_for_brief(brief)}


def test_screened_draw_recipe_runs_from_brief_and_reopens(tmp_path, monkeypatch):
    import re
    from edsl.__main__ import app

    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    command = ["skills", "show", "edsl-surveys", "--reference", "references/screened-draws.md"]
    result = runner.invoke(app, command)
    content = result.output
    build, rehearse = re.findall(r"```python\n(.*?)\n```", content, re.S)
    exec(build, {})
    show = runner.invoke(app, ["surveys", "show", "shopping.ep"])
    assert show.exit_code == 0, show.output
    assert "ep " + " ".join(command) in json.loads(show.output)["data"]["randomization_guides"]
    exec(rehearse, {})


def test_visit_pipe_guide_on_import_and_reopen(tmp_path):
    from edsl.__main__ import app
    from tests.surveys.test_qsf_loop_rows import visit_text

    runner = CliRunner()
    command = "ep skills show edsl-surveys --reference references/visit-pipes.md"
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("input.qsf").write_text(json.dumps(visit_text()))
        for args in (["import-qsf", "input.qsf", "--output", "visits.ep"], ["show", "visits.ep"]):
            result = runner.invoke(app, ["surveys", *args])
            assert result.exit_code == 0, result.output
            assert json.loads(result.output)["data"]["randomization_guides"][0] == command


@pytest.mark.parametrize("uses_arm", [True, False])
def test_treatment_scale_guide_on_import_and_reopen(tmp_path, uses_arm):
    from edsl.__main__ import app
    from tests.surveys.test_qsf_treatment_prompts import treatment_grid

    data, _ = treatment_grid()
    if not uses_arm:
        for label in data["SurveyElements"][1]["Payload"]["Answers"].values():
            label["Display"] = label["Display"].replace("${e://Field/group}", "the offer")
    runner = CliRunner()
    command = "ep skills show edsl-shared-state --reference references/treatment-scales.md"
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("input.qsf").write_text(json.dumps(data))
        for args in (["import-qsf", "input.qsf", "--output", "grid.ep", "--allocation-scope", "study"],
                     ["show", "grid.ep"]):
            result = runner.invoke(app, ["surveys", *args])
            assert result.exit_code == 0, result.output
            guides = json.loads(result.output)["data"]["randomization_guides"]
            assert (command in guides) == uses_arm
            if uses_arm:
                assert guides[0] == command


def test_drawing_recipe_and_cli(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    guide = "ep skills show edsl-surveys --reference references/drawing.md"
    result = runner.invoke(app, guide.split()[1:])
    assert result.exit_code == 0, result.output
    content = result.output
    code, = re.findall(r"```python\n(.*?)\n```", content, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("drawing.py").write_text(code)
        runpy.run_path("drawing.py")
        shown = runner.invoke(app, ["surveys", "show", "trend.ep"])
        assert shown.exit_code == 0, shown.output
        data = json.loads(shown.output)["data"]
        assert data["drawing_guide"] == guide
        assert data["drawing_questions"] == ["trend"]


def test_image_region_recipe_reopens_and_routes(tmp_path):
    import re
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    guide = "ep skills show edsl-surveys --reference references/image-regions.md"
    result = runner.invoke(app, guide.split()[1:])
    assert result.exit_code == 0, result.output
    content = result.output
    region, distance = re.findall(r"```python\n(.*?)\n```", content, re.S)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("image.py").write_text(region)
        runpy.run_path("image.py")
        Path("distance.py").write_text(distance)
        measurement = runpy.run_path("distance.py")
        assert measurement["survey"].question_names == ["points", "distance"]
        shown = runner.invoke(app, ["surveys", "show", "sides.ep"])
        assert shown.exit_code == 0, shown.output
        data = json.loads(shown.output)["data"]
        assert data["image_click_guide"] == guide
        assert data["image_click_questions"] == [
            dict(question="pick", min_clicks=1, max_clicks=1, required_region_groups=[[0, 1]])
        ]


def test_first_display_and_timing_guides_survive_import(tmp_path):
    from edsl.__main__ import app
    from tests.surveys.test_qsf_first_display import library

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("input.qsf").write_text(json.dumps(library()))
        for args in (["import-qsf", "input.qsf", "--output", "library.ep"], ["show", "library.ep"]):
            result = runner.invoke(app, ["surveys", *args])
            assert result.exit_code == 0, result.output
            data = json.loads(result.output)["data"]
            for name in ("shuffled-timer-slots", "first-eligible-section"):
                assert f"ep skills show edsl-surveys --reference references/{name}.md" in data["randomization_guides"]
            if args[0] == "import-qsf":
                assert len(data["first_eligible_displays"][0]["sources"]) == 3


def test_moving_pages_keep_their_own_closing_question(tmp_path):
    import runpy
    from edsl.__main__ import app

    runner = CliRunner()
    ref = "references/fixed-section-endings.md"
    response = runner.invoke(skills_command, ["show", "edsl-surveys", "--reference", ref])
    text = response.output
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("example.py").write_text(text.split("```python\n")[1].split("```")[0])
        assert len(runpy.run_path("example.py")["orders"]) == 8
        result = runner.invoke(app, ["surveys", "show", "comments.ep"])
        assert result.exit_code == 0, result.output
        assert any(s.endswith(ref) for s in json.loads(result.output)["data"]["randomization_guides"])


def test_start_date_guide_checks_both_sides_of_midnight(tmp_path):
    import runpy

    runner = CliRunner()
    ref = "references/start-date.md"
    response = runner.invoke(skills_command, ["show", "edsl-human-survey", "--reference", ref])
    assert response.exit_code == 0, response.output
    text = response.output
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("start.py").write_text(text.split("```python\n")[1].split("```")[0])
        runpy.run_path("start.py")
        assert Path("weekly.ep").exists()


@pytest.mark.parametrize("design", ["image-cards", "picture-options"])
def test_picture_recipe_reopens_files_and_checks_routes(tmp_path, design):
    import re
    import runpy
    from PIL import Image
    from edsl.__main__ import app

    runner = CliRunner()
    command = f"ep skills show edsl-surveys --reference references/{design}.md"
    result = runner.invoke(app, command.split()[1:])
    assert result.exit_code == 0, result.output
    guide = result.output
    examples = re.findall(r"```python\n(.*?)\n```", guide, re.S)
    assert len(examples) == (3 if design == "picture-options" else 2)
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for name, color in [("a.png", "blue"), ("b.png", "green"), ("c.png", "red")]:
            Image.new("RGB", (3, 2), color).save(name)
        for code in examples:
            Path("pictures.py").write_text(code)
            runpy.run_path("pictures.py")
        result = runner.invoke(app, ["surveys", "show", "pictures.ep"])
        assert result.exit_code == 0, result.output
        assert command in json.loads(result.output)["data"]["randomization_guides"]


def test_matched_rows_guide_saves_one_permutation_for_two_pages(tmp_path):
    import re
    import shlex
    from edsl.__main__ import app

    runner = CliRunner()
    command = "ep skills show edsl-surveys --reference references/matched-rows.md"
    recipe = runner.invoke(app, command.split()[1:]).output
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for line in re.search(r"```sh\n(.*?)\n```", recipe, re.S)[1].splitlines():
            result = runner.invoke(app, shlex.split(line)[1:])
            assert result.exit_code == 0, result.output
        assert command in json.loads(result.output)["data"]["randomization_guides"]
        exec(re.search(r"```python\n(.*?)\n```", recipe, re.S)[1], {})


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
