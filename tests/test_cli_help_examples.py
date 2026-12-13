"""Execute the advertised preview example against a stubbed cloud service."""
import json
import shlex

from click.testing import CliRunner

from edsl import QuestionFreeText, Survey
from edsl.__main__ import app
from edsl.coop import Coop


def test_humanize_help_preview_example(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Survey([QuestionFreeText(question_name="q", question_text="Hello?")]).git.save(
        "survey.ep", sync_coop=False)
    seen = []
    def preview(self, survey, humanize_schema=None):
        seen.append(survey.question_names)
        return "https://example.test/preview"
    monkeypatch.setattr(Coop, "get_survey_preview_url", preview)
    runner = CliRunner()
    help_result = runner.invoke(app, ["humanize", "--help"])
    example = next(line.strip() for line in help_result.output.splitlines()
                   if line.strip().startswith("ep humanize preview "))
    result = runner.invoke(app, shlex.split(example)[1:])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["preview_url"] == "https://example.test/preview"
    assert seen == [["q"]]


def test_positional_schema_lookup():
    runner = CliRunner()
    for name, flag in [("Survey", "--class"), ("likert_five", "--question-type")]:
        positional = runner.invoke(app, ["schema", "show", name])
        flagged = runner.invoke(app, ["schema", "show", flag, name])
        assert positional.exit_code == flagged.exit_code == 0
        left, right = (json.loads(out.output)["data"] for out in (positional, flagged))
        assert left.keys() == right.keys()
        assert left["type"] == right["type"] == name
        assert left.get("constructor_parameters") == right.get("constructor_parameters")
    mixed = runner.invoke(app, ["schema", "show", "Survey", "--question-type", "free_text"])
    assert mixed.exit_code == 2 and json.loads(mixed.output)["error"]["code"] == "USAGE_ERROR"


def test_rating_help_examples(tmp_path, monkeypatch):
    from edsl import Model, ModelList, Results

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EDSL_DATABASE_PATH", f"sqlite:///{tmp_path / 'cache.db'}")
    (tmp_path / "people.csv").write_text("person\n001\n002\n")
    (tmp_path / "items.csv").write_text('item\n"Books, used"\nGames\n')
    ModelList([Model("test", canned_response="4")]).git.save("readers.ep", sync_coop=False)
    runner = CliRunner()
    for group, prefixes in [
        (["surveys", "create"], ("ep surveys create --question-type linear_scale",)),
        (["run"], ('ep run --question "Rate your interest',)),
    ]:
        lines = runner.invoke(app, [*group, "--help"]).output.splitlines()
        for prefix in prefixes:
            cmd = next(line.strip() for line in lines if line.strip().startswith(prefix))
            result = runner.invoke(app, shlex.split(cmd)[1:])
            assert result.exit_code == 0, result.output
    results = Results.load("ratings.ep")
    assert sorted((r.agent.traits["person"], r.scenario["item"]) for r in results) == [
        ("001", "Books, used"), ("001", "Games"), ("002", "Books, used"), ("002", "Games")]
    assert all(r.answer["interest"] == 4 and r.scenario["item"] in str(r["prompt"]["interest_user_prompt"])
               for r in results)


def test_run_rejects_invalid_csv_before_execution(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    path = tmp_path / "rows.csv"
    for flag in ("--agents", "--scenarios"):
        for contents, code in [(None, "FILE_NOT_FOUND"), ("id\n", "INVALID_CSV"),
                               ("id,name\n1\n", "INVALID_CSV")]:
            path.unlink(missing_ok=True)
            if contents is not None:
                path.write_text(contents)
            result = runner.invoke(app, ["run", "--question", "Hello?", flag, str(path),
                                         "--model", "test", "--local", "-o", "results.ep"])
            assert result.exit_code == (3 if contents is None else 5), result.output
            assert json.loads(result.output)["error"]["code"] == code
            assert not (tmp_path / "results.ep").exists()
