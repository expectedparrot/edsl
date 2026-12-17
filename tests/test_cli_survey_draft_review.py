import json

from click.testing import CliRunner

from edsl.__main__ import app


def test_review_and_edit_draft(tmp_path):
    source = tmp_path / "draft.md"
    source.write_bytes("Intro\r\nA. Café?\r\nB. Often?\r\n".encode())
    args = ["surveys", "review-draft", str(source)]
    runner = CliRunner()
    brief = runner.invoke(app, args)
    assert brief.exit_code == 0
    assert json.loads(brief.stdout)["data"]["instrument"].encode() == source.read_bytes()

    edits = tmp_path / "edits.json"
    edits.write_text(json.dumps([{"original": "B. Often?", "replacement": "B. How often last week?"}]))
    revised = tmp_path / "new.md"
    result = runner.invoke(app, [*args, "--edits", str(edits), "-o", str(revised)])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["data"]["edits_applied"] == 1
    assert revised.read_bytes() == source.read_bytes().replace(b"Often?", b"How often last week?")


def test_invalid_draft_edits_leave_files_intact(tmp_path):
    draft, edits, revised = (tmp_path / name for name in ("survey.txt", "edits.json", "revised.txt"))
    draft.write_text("First item. Second item.")
    revised.write_text("Previous revision")
    args = ["surveys", "review-draft", str(draft), "--edits", str(edits), "-o"]
    runner = CliRunner()
    for passages in (["item"], ["First", "First item"], ["Missing"]):
        edits.write_text(json.dumps([{"original": passage, "replacement": "New"} for passage in passages]))
        result = runner.invoke(app, [*args, str(revised)])
        assert result.exit_code == 5
        assert json.loads(result.stdout)["error"]["code"] == "VALIDATION_ERROR"
        assert revised.read_text() == "Previous revision"
    for input_file in (draft, edits):
        original = input_file.read_bytes()
        assert runner.invoke(app, [*args, str(input_file)]).exit_code == 2
        assert input_file.read_bytes() == original
