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
