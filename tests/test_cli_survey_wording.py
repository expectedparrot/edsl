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
        assert data["commands"]["translation_worksheet"] == "ep surveys export-wording --help"
        if command == "show":
            assert data["item_order"] == ["intro", "rating", change.name, "note"]
            assert data["instructions"] == [{"name": "intro", "text": intro.text},
                                            {"name": change.name, "keep": [], "drop": ["intro"]}]


def test_translation_export_quotes_text_and_preserves_source(tmp_path):
    import csv
    from edsl import QuestionMultipleChoice, QuestionMatrix

    first = Instruction("before", "Read, then answer.\nA second line.")
    matrix = QuestionMatrix(question_name="visit", question_text="How was {{ place }}?",
                            question_items=["Desk", "Exit"], question_options=[0, 1],
                            option_labels={1: "Easy", 0: "Hard"})
    last = QuestionMultipleChoice(question_name="next", question_text="Return?",
                                  question_options=['Yes, "soon"', "Later"])
    path = tmp_path / "survey.ep"
    Survey([first, matrix, ChangeInstruction(drop=["before"]), last]).git.save(path, sync_coop=False)
    original = path.read_bytes()
    csv_path = tmp_path / "handoff" / "copy.csv"
    args = ["surveys", "export-wording", str(path), "-o", str(csv_path),
            "--source-heading", "English", "--translation-heading", "Spanish"]
    runner = CliRunner()
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"]["row_count"] == 9
    with csv_path.open(newline="") as f:
        assert list(csv.reader(f)) == [
            ["ID", "Code", "English", "Spanish"],
            ["before", "", first.text, ""], ["visit", "", matrix.question_text, ""],
            ["visit", "", "Desk", ""], ["visit", "", "Exit", ""],
            ["visit", "0", "Hard", ""], ["visit", "1", "Easy", ""],
            ["next", "", last.question_text, ""], ["next", "", 'Yes, "soon"', ""], ["next", "", "Later", ""]]
    previous = csv_path.read_bytes()
    assert runner.invoke(app, [*args, "--source-heading", "ID"]).exit_code == 2
    assert csv_path.read_bytes() == previous and path.read_bytes() == original


def test_dynamic_option_source_is_preserved_and_reported(tmp_path):
    import csv
    from edsl import QuestionMultipleChoice, QuestionMatrix

    question = QuestionMultipleChoice(question_name="route", question_text="Which route?",
                                      question_options="{{ routes }}")
    source = tmp_path / "routes.json"
    matrix = QuestionMatrix(question_name="matrix", question_text="What rating?", question_items=["Platform"],
                            question_options=[1, 2], option_labels="{{ labels }}")
    source.write_text(json.dumps(Survey([question, matrix]).to_dict()))
    path = tmp_path / "routes.csv"
    reply = CliRunner().invoke(app, ["surveys", "export-wording", str(source), "-o", str(path)])
    assert reply.exit_code == 0, reply.output
    envelope = json.loads(reply.stdout)
    assert "route.question_options" in envelope["warnings"][0]
    with path.open(newline="") as f:
        rows = list(csv.reader(f))
        assert ["route", "", "{{ routes }}", ""] in rows
        assert ["matrix", "", "{{ labels }}", ""] in rows
    assert "matrix.option_labels" in envelope["warnings"][1]


def test_export_piped_options_and_items_with_saved_additions(tmp_path):
    import csv
    from edsl import QuestionList, QuestionMatrix, QuestionMultipleChoice

    pool = QuestionList(question_name="pool", question_text="Which places?")
    choice = QuestionMultipleChoice(
        question_name="place", question_text="Choose a place.",
        question_options={"from": "{{ pool.answer }}", "add": ["Other", "Neither"]},
    )
    matrix = QuestionMatrix(
        question_name="ratings", question_text="Rate each place.",
        question_items={"from": "{{ pool.answer }}", "add": ["Town hall"]},
        question_options=[1, 2],
    )
    source, dest = tmp_path / "places.ep", tmp_path / "places.csv"
    Survey([pool, choice, matrix]).git.save(source, sync_coop=False)
    reply = CliRunner().invoke(app, ["surveys", "export-wording", str(source), "-o", str(dest)])
    assert reply.exit_code == 0, reply.output
    warnings = json.loads(reply.stdout)["warnings"]
    assert any("place.question_options" in message for message in warnings)
    assert any("ratings.question_items" in message for message in warnings)
    with dest.open(newline="") as stream:
        rows = list(csv.reader(stream))
    assert [row[2] for row in rows if row[0] == "place"] == [
        "Choose a place.", "{{ pool.answer }}", "Other", "Neither"
    ]
    assert [row[2] for row in rows if row[0] == "ratings"] == [
        "Rate each place.", "{{ pool.answer }}", "Town hall"
    ]


def test_add_sampled_options_and_reject_invalid_sizes_before_saving(tmp_path):
    path = tmp_path / "survey.ep"
    Survey([QuestionFreeText("intro", "Ready?")]).git.save(path, sync_coop=False)
    runner = CliRunner()
    add = ["surveys", "add-question", str(path), "--question-name", "pick",
           "--question-text", "Which one?", "--option", "Mint", "--option", "Ginger",
           "--option", "Lemon", "--option-sample-size"]
    original = path.read_bytes()
    for size, kind in [("0", "multiple_choice"), ("4", "multiple_choice"), ("4", "checkbox"), ("2", "rank")]:
        result = runner.invoke(app, [*add, size, "--question-type", kind])
        assert result.exit_code != 0
        assert json.loads(result.stdout)["status"] == "error"
        assert path.read_bytes() == original
    result = runner.invoke(app, [*add, "2", "--question-type", "multiple_choice"])
    assert result.exit_code == 0, result.output
    for command in ("show", "questions"):
        result = runner.invoke(app, ["surveys", command, str(path)])
        assert result.exit_code == 0, result.output
        intro, pick = json.loads(result.stdout)["data"]["questions"]
        assert "option_sample_size" not in intro
        assert pick["option_sample_size"] == 2
        assert pick["question_options"] == ["Mint", "Ginger", "Lemon"]
