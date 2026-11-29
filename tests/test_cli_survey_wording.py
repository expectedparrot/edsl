import json

from click.testing import CliRunner

from edsl import QuestionFreeText, QuestionLinearScale, Survey
from edsl.__main__ import app
from edsl.instructions import ChangeInstruction, Instruction


def test_saved_survey_summary_keeps_anchor_codes_and_instruction_order(tmp_path):
    intro = Instruction("intro", "Answer briefly.")
    first = QuestionLinearScale(question_name="rating", question_text="How comfortable?",
                                question_options=[1, 2, 3], option_labels={1: "Cold", 3: "Warm"})
    change = ChangeInstruction(drop=["intro"])
    last = QuestionFreeText(question_name="note", question_text="Any details?")
    path = tmp_path / "survey.ep"
    Survey([intro, first, change, last]).git.save(path, sync_coop=False)
    runner = CliRunner()
    for command in ("show", "questions"):
        reply = runner.invoke(app, ["surveys", command, str(path)])
        assert reply.exit_code == 0, reply.output
        data = json.loads(reply.stdout)["data"]
        assert data["questions"][0]["option_labels"] == {"1": "Cold", "3": "Warm"}
        assert "option_labels" not in data["questions"][1]
        if command == "show":
            assert data["item_order"] == ["intro", "rating", change.name, "note"]
            assert data["instructions"] == [{"name": "intro", "text": intro.text},
                                            {"name": change.name, "keep": [], "drop": ["intro"]}]
