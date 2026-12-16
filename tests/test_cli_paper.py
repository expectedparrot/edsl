import json
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from click.testing import CliRunner

from edsl import (
    QuestionCheckBox,
    QuestionFreeText,
    QuestionInterview,
    QuestionYesNo,
    Survey,
)
from edsl.__main__ import app
from edsl.surveys.paper import render_paper

pytest.importorskip("reportlab")
pypdf = pytest.importorskip("PyPDF2")


def run(*args, fail=False):
    result = CliRunner().invoke(app, [str(x) for x in args])
    assert (result.exit_code != 0) == fail, (result.output, result.exception)
    receipt = json.loads(result.stdout)
    assert receipt["status"] == ("error" if fail else "ok")
    return receipt.get("data", receipt)


def test_schema_and_pdf(tmp_path):
    study = Survey(
        [
            QuestionYesNo(question_name="stay", question_text="Stay?"),
            QuestionCheckBox(
                question_name="topics",
                question_text="Topics?",
                question_options=["A", "B"],
            ),
            QuestionFreeText(question_name="why", question_text="Why?"),
            QuestionFreeText(question_name="next_visit", question_text="Next time?"),
        ]
    )
    src = tmp_path / "survey.json"
    src.write_text(json.dumps(study.to_dict()))
    conf = tmp_path / "settings.json"
    cmd = ["humanize", "schema", "create", "--survey", src, "--paper"]
    run(
        *cmd,
        "--packets",
        3,
        "--phone-upload",
        "--page-size",
        "a4",
        "--paper-mode",
        "next_visit=online",
        "--writing-lines",
        "why=6",
        "-o",
        conf
    )
    settings = json.loads(conf.read_text())
    assert settings["survey"]["paper"]["packets"] == 3
    assert settings["questions"]["why"]["paper"]["writing_lines"] == 6
    run(*cmd, "--paper-mode", "missing=online", fail=True)
    run(*cmd, "--writing-lines", "why=0", fail=True)
    run(*cmd, "--writing-lines", "stay=5", fail=True)
    path = tmp_path / "proof.pdf"
    result = run(
        "surveys", "export-pdf", src, "--schema", conf, "--fillable", "-o", path
    )
    assert result["online"] == ["next_visit"] and not result["registered"]
    proof = pypdf.PdfReader(str(path))
    assert set(proof.get_fields()) == {"stay", "topics.0", "topics.1", "why"}
    assert 595 < float(proof.pages[0].mediabox.width) < 596
    answers = tmp_path / "answers.json"
    answers.write_text(
        json.dumps(
            [
                {"stay": "Yes", "topics": ["A", "B"], "why": "Enjoyed it."},
                {"stay": "No"},
            ]
        )
    )
    dest = tmp_path / "filled.pdf"
    result = run("surveys", "fill-pdf", path, "--answers", answers, "-o", dest)
    assert result["sheets"] == 2
    marked = pypdf.PdfReader(str(dest))
    text = [page.extract_text() for page in marked.pages]
    assert all("TEST COPY" in t for t in text)
    assert "Enjoyed it." in text[0] and "Enjoyed it." not in text[1]
    original = dest.read_bytes()
    answers.write_text('{"stay":"invalid"}')
    run("humanize", "paper", "fill", path, "--answers", answers, "-o", dest, fail=True)
    assert dest.read_bytes() == original


def test_interview_and_online_constraints():
    survey = Survey(
        [
            QuestionYesNo(question_name="stay", question_text="Stay?"),
            QuestionInterview.example(),
        ]
    )
    _, layout = render_paper(survey, code="https://example.org/test", phone_upload=True)
    assert (
        layout["online"] == ["customer_experience"]
        and len(layout["packet_tokens"]) == 1
    )
    assert [f["name"] for f in layout["fields"]] == ["stay"]
    from edsl.coop.coop_humanize_schema import (
        HumanizeSchemaValidationError,
        validate_humanize_schema,
    )

    for setting in [
        {"allow_online_first": True},
        {"modes": {"customer_experience": "paper"}},
    ]:
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(survey, {"survey": {"paper": setting}})


def test_registered_commands(tmp_path, monkeypatch):
    survey, form, batch = [str(uuid4()) for _ in range(3)]
    client = Mock()
    monkeypatch.setattr("edsl.cli_commands.paper._client", lambda: client)

    def create(uid, filename, **kwargs):
        assert (
            uid == survey and kwargs["packets"] == 3 and kwargs["phone_upload"] is None
        )
        Path(filename).write_bytes(b"%PDF")
        return {"uuid": form, "pdf": object(), "warnings": []}

    client.create_paper_form.side_effect = create
    client.list_paper_forms.return_value = [{"uuid": form}]
    client.upload_paper_scan.return_value = {"uuid": batch}
    client.get_paper_batches.side_effect = lambda *args: [
        {
            "uuid": batch,
            "pages": [
                {
                    "status": "review",
                    "answers": {"stay": "Yes"},
                    "issues": {"stay": "verify"},
                }
            ],
        }
    ]
    client.get_paper_preview.return_value = b"preview"
    client.resolve_paper_review.return_value = {"status": "accepted"}

    def paper(command, *args, **kwargs):
        return run("humanize", "paper", command, survey, *args, **kwargs)

    pdf = tmp_path / "out.pdf"
    assert paper("create", "--packets", 3, "-o", pdf)["uuid"] == form
    assert paper("list")["forms"] == [{"uuid": form}]
    assert paper("upload", pdf)["batch"]["uuid"] == batch
    assert paper("status")["batches"][0]["pages"] == [{"status": "review"}]
    assert paper("review")["pending"][0]["answers"] == {"stay": "Yes"}
    selection = ("--batch", batch, "--index", 0)
    preview = tmp_path / "sheet.jpg"
    paper("review", *selection, "-o", preview)
    assert preview.read_bytes() == b"preview"
    answers = tmp_path / "corrected.json"
    answers.write_text('{"stay":"No"}')
    paper("resolve", *selection, "--answers", answers)
    client.resolve_paper_review.assert_called_once_with(
        survey, form, batch, 0, answers={"stay": "No"}, discard=False
    )
    paper("resolve", *selection, "--discard", fail=True)
    assert client.resolve_paper_review.call_count == 1
    client.list_paper_forms.return_value = [{}, {}]
    paper("upload", pdf, fail=True)
    assert client.upload_paper_scan.call_count == 1


def test_card_cli(tmp_path):
    src = tmp_path / "talk.json"
    src.write_text(
        json.dumps(
            Survey(
                [QuestionYesNo(question_name="clear", question_text="Was it clear?")]
            ).to_dict()
        )
    )
    conf = tmp_path / "paper.json"
    run(
        "humanize",
        "schema",
        "create",
        "--survey",
        src,
        "--page-size",
        "4x6",
        "--card-label",
        "Your opinion",
        "--card-note",
        "Thank you.",
        "-o",
        conf,
    )
    assert json.loads(conf.read_text())["survey"]["paper"]["page_size"] == "4x6"
    dest = tmp_path / "card.pdf"
    info = run(
        "surveys",
        "export-pdf",
        src,
        "--schema",
        conf,
        "--page-size",
        "5x7",
        "--phone-upload",
        "-o",
        dest,
    )
    assert info["page_size"] == "5x7" and not info["registered"]
    assert "Scan to submit" in pypdf.PdfReader(str(dest)).pages[0].extract_text()
