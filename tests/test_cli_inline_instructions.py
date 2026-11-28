import json
from pathlib import Path

from click.testing import CliRunner
import pytest

from edsl import AgentList, Survey
from edsl.__main__ import app
from edsl.cli_shared import read_text_or_value


def invoke(*args):
    result = CliRunner().invoke(app, list(map(str, args)))
    assert result.exit_code == 0, result.output
    envelope = json.loads(result.output)
    assert envelope["status"] == "ok"
    return envelope["data"]


@pytest.mark.parametrize("from_file", [False, True])
def test_long_instructions_survive_agent_and_survey_packages(tmp_path, from_file):
    text = "Speak only for yourself. " * 18 + "\nKeep café names unchanged."
    path = tmp_path / "instructions with spaces.txt"
    path.write_text(text, encoding="utf-8")
    arg = path if from_file else text
    csv = tmp_path / "panel.csv"
    panel = tmp_path / "panel.ep"
    survey = tmp_path / "survey.ep"
    csv.write_text("region\nEast\nWest\n", encoding="utf-8")
    receipt = invoke(
        "agents", "create", "--from-csv", csv, "--instructions", arg, "-o", panel
    )
    assert receipt["respondent_instructions"] == {"default_count": 0, "custom_count": 2}
    assert [a.instruction for a in AgentList.git.load(panel, sync_coop=False)] == [
        text,
        text,
    ]
    invoke(
        "surveys",
        "create",
        "--question-type",
        "free_text",
        "--question-name",
        "note",
        "--question-text",
        "Notes?",
        "--answering-instructions",
        arg,
        "--question-presentation",
        arg,
        "--output",
        survey,
    )
    invoke("surveys", "add-instruction", survey, "--name", "voice", "--text", arg)
    saved = Survey.git.load(survey, sync_coop=False)
    assert saved._instruction_names_to_instructions["voice"].text == text
    assert str(saved.get("note").answering_instructions) == text
    assert str(saved.get("note").question_presentation) == text


def test_file_errors_are_reported(monkeypatch, tmp_path):
    path = tmp_path / "brief.txt"
    path.touch()

    def denied(self, **kwargs):
        raise PermissionError("permission denied")

    monkeypatch.setattr(Path, "read_text", denied)
    with pytest.raises(PermissionError):
        read_text_or_value(str(path))


def test_agent_creation_reports_default_instructions(tmp_path):
    csv = tmp_path / "people.csv"
    csv.write_text("city\nEast\nWest\n")
    receipt = invoke(
        "agents", "create", "--from-csv", csv, "-o", tmp_path / "people.json"
    )
    assert receipt["respondent_instructions"] == {"default_count": 2, "custom_count": 0}
