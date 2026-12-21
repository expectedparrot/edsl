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


ASSET = "4f1c2a52-8d1e-4c3b-9a07-2b6f0e1d9c11"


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
    cmd = ["humanize", "schema", "create", "--survey", src]
    run(
        *cmd,
        "--packets",
        300,
        "--collection-mode",
        "self_upload",
        "--page-size",
        "a4",
        "--paper-mode",
        "next_visit=online",
        "--writing-lines",
        "why=6",
        "--paper-layout",
        "why=grid",
        "-o",
        conf
    )
    settings = json.loads(conf.read_text())
    assert settings["survey"]["paper"] == {
        "modes": {"next_visit": "online"},
        "print_defaults": {
            "packets": 300,
            "page_size": "a4",
            "collection_mode": "self_upload",
        },
    }
    invalid = CliRunner().invoke(app, [*map(str, cmd), "--packets", "501"])
    assert invalid.exit_code == 2 and "500" in invalid.output
    assert settings["questions"]["why"]["paper"]["writing_lines"] == 6
    run(*cmd, "--paper-mode", "missing=online", fail=True)
    assert settings["questions"]["why"]["paper"]["layout"] == "grid"
    run(*cmd, "--paper-layout", "why=histogram", fail=True)
    run(*cmd, "--paper-layout", "why", fail=True)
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
    _, layout = render_paper(survey, code="https://example.org/test")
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
    survey, form, upload = [str(uuid4()) for _ in range(3)]
    client = Mock()
    monkeypatch.setattr("edsl.cli_commands.paper._client", lambda: client)

    def create(uid, filename, **kwargs):
        assert (
            uid == survey
            and kwargs["packets"] == 3
            and kwargs["name"] is None
            and kwargs["collection_mode"] is None
        )
        Path(filename).write_bytes(b"%PDF")
        return {"uuid": form, "pdf": object(), "warnings": []}

    client.create_paper_form.side_effect = create
    client.list_paper_forms.return_value = [{"uuid": form}]
    client.upload_paper_scan.return_value = {"uuid": upload}
    client.get_paper_uploads.side_effect = lambda *args: [
        {
            "uuid": upload,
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
    client.rename_paper_form.return_value = {"name": "Front desk"}
    assert paper("rename", "Front desk") == {"uuid": form, "name": "Front desk"}
    client.rename_paper_form.assert_called_once_with(survey, form, "Front desk")
    assert paper("upload", pdf)["upload"]["uuid"] == upload
    assert client.upload_paper_scan.call_args.kwargs["transcribe"] is False
    paper("upload", pdf, "--transcribe", fail=True)
    paper("upload", pdf, "--form", form, "--transcribe")
    assert client.upload_paper_scan.call_args.kwargs["transcribe"] is True
    assert paper("status")["uploads"][0]["pages"] == [{"status": "review"}]
    assert paper("review")["pending"][0]["answers"] == {"stay": "Yes"}
    pages = [
        {"status": "review", "answers": {}, "issues": {}, "drafting": True},
        {"status": "accepted"},
        {"status": "review", "answers": {"stay": "No"}, "issues": {}},
    ]
    client.get_paper_uploads.side_effect = lambda *args: [
        {"uuid": upload, "queued": True, "pages": pages},
        {"uuid": str(uuid4()), "queued": True, "pages": []},
    ]
    # A page that has its drafts is listed while others in the upload wait for theirs.
    assert [p["index"] for p in paper("review")["pending"]] == [2]
    selection = ("--upload", upload, "--index", 0)
    client.request_paper_draft.return_value = {"draft": "Nice", "charged_minicredits": 3}
    missing = CliRunner().invoke(
        app, ["humanize", "paper", "transcribe", survey, "--upload", upload,
              "--index", "0", "--question", "why"]
    )
    assert missing.exit_code != 0 and "--form" in missing.output
    for args in [(), ("--index", 0), ("--question", "why"), ("--all", "--index", 0), ("--all", "--question", "why")]:
        paper("transcribe", "--form", form, "--upload", upload, *args, fail=True)
    client.request_paper_upload_drafts.assert_not_called()
    client.request_paper_upload_drafts.return_value = {"uuid": upload, "queued": True}
    assert paper("transcribe", "--form", form, "--upload", upload, "--all")["queued"]
    client.request_paper_upload_drafts.assert_called_once_with(survey, form, upload)
    client.request_paper_draft.assert_not_called()
    assert paper("transcribe", *selection, "--form", form, "--question", "why")["draft"] == "Nice"
    client.request_paper_draft.assert_called_once_with(survey, form, upload, 0, question_name="why")
    client.resolve_paper_review.assert_not_called()
    preview = tmp_path / "sheet.jpg"
    paper("review", *selection, "-o", preview)
    assert preview.read_bytes() == b"preview"
    answers = tmp_path / "corrected.json"
    answers.write_text('{"stay":"No"}')
    paper("resolve", *selection, "--answers", answers)
    client.resolve_paper_review.assert_called_once_with(
        survey, form, upload, 0, answers={"stay": "No"}, discard=False
    )
    paper("resolve", *selection, "--discard", fail=True)
    assert client.resolve_paper_review.call_count == 1
    client.list_paper_forms.return_value = [{}, {}]
    paper("rename", "Lobby", fail=True)
    # A reply that has the uuid too, as creating and listing forms do.
    client.rename_paper_form.return_value = {"uuid": form, "name": "Lobby"}
    assert paper("rename", "Lobby", "--form", form) == {"uuid": form, "name": "Lobby"}
    client.rename_paper_form.assert_called_with(survey, form, "Lobby")
    assert client.rename_paper_form.call_count == 2
    paper("upload", pdf, fail=True)
    assert client.upload_paper_scan.call_count == 2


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
    assert json.loads(conf.read_text())["survey"]["paper"]["print_defaults"]["page_size"] == "4x6"
    dest = tmp_path / "card.pdf"
    info = run(
        "surveys",
        "export-pdf",
        src,
        "--schema",
        conf,
        "--page-size",
        "5x7",
        "--collection-mode",
        "self_upload",
        "-o",
        dest,
    )
    assert info["page_size"] == "5x7" and not info["registered"]
    assert "Scan to upload" in pypdf.PdfReader(str(dest)).pages[0].extract_text()


def test_branded_cards_and_cut_sheets(tmp_path):
    from PIL import Image

    survey = Survey(
        [QuestionYesNo(question_name="clear", question_text="Was it clear?")]
    )
    src = tmp_path / "talk.json"
    src.write_text(json.dumps(survey.to_dict()))
    base = tmp_path / "base.json"
    schema = tmp_path / "template.json"
    cmd = ["humanize", "schema", "create", "--survey", src]
    run(
        *cmd,
        "--page-size",
        "4x6",
        "--collection-mode",
        "self_upload",
        "--card-label",
        "Seminar",
        "-o",
        base
    )
    logo = tmp_path / "mark.png"
    Image.new("RGBA", (42, 24), "#923345").save(logo)
    run(
        *cmd,
        "--base-schema",
        base,
        "--card-logo-asset",
        ASSET,
        "--card-accent",
        "#923345",
        "--card-font",
        "sans",
        "--collection-instructions",
        "Show all four marks.",
        "-o",
        schema
    )
    settings = json.loads(schema.read_text())
    card = settings["survey"]["paper"]["style"]["card"]
    assert card["logo"] == {"type": "asset", "asset_uuid": ASSET}
    assert card["accent"] == "#923345" and card["label"] == "Seminar"
    assert card["font"] == "sans"
    print_defaults = settings["survey"]["paper"]["print_defaults"]
    assert print_defaults["collection_instructions"] == "Show all four marks."
    run(*cmd, "--card-accent", "red", fail=True)
    run(*cmd, "--card-logo-asset", "mark.png", fail=True)
    proof = tmp_path / "proof.pdf"
    # A file given here is printed instead of fetching the schema's asset.
    run("surveys", "export-pdf", src, "--schema", schema, "--card-logo", logo, "-o", proof)
    page = pypdf.PdfReader(str(proof)).pages[0]
    assert "Show all four marks." in page.extract_text()
    assert "/XObject" in page["/Resources"]
    dest = tmp_path / "sheets.pdf"
    result = run(
        "surveys", "print-sheets", proof, "--stock", "a4", "--copies", 3, "-o", dest
    )
    assert result["cards"] == 3 and result["sheets"] == result["per_sheet"] == 2
    pages = pypdf.PdfReader(str(dest)).pages
    assert [p.extract_text().count("Scan to upload") for p in pages] == [2, 1]
    assert float(pages[0].mediabox.width) == pytest.approx(595.276, abs=0.01)
    numbered = tmp_path / "numbered.pdf"
    pdf, _ = render_paper(
        survey, code="https://example.org/test", packets=3, humanize_schema=settings
    )
    numbered.write_bytes(pdf)
    cmd = ["humanize", "paper", "print-sheets", numbered]
    live = run(*cmd, "-o", tmp_path / "registered.pdf")
    assert live["cards"] == 3 and live["sheets"] == 2 and live["registered"]
    run(*cmd, "--copies", 3, "-o", tmp_path / "duplicate.pdf", fail=True)
    run(*cmd, "-o", numbered, fail=True)
    run("surveys", "print-sheets", dest, "-o", tmp_path / "again.pdf", fail=True)


def test_collection_modes_and_overrides(tmp_path, monkeypatch):
    study = Survey([QuestionYesNo(question_name="stay", question_text="Did you stay?")])
    src = tmp_path / "survey.json"
    src.write_text(json.dumps(study.to_dict()))
    base = tmp_path / "base.json"
    base.write_text(json.dumps({"survey": {"paper": {"print_defaults": {"collection_mode": "proctor"}}}}))
    conf = tmp_path / "either.json"
    cmd = ["humanize", "schema", "create", "--survey", src]
    run(*cmd, "--base-schema", base, "--collection-mode", "either", "-o", conf)
    assert json.loads(conf.read_text())["survey"]["paper"]["print_defaults"] == {
        "collection_mode": "either"
    }
    run(*cmd, "--collection-instructions", "a" * 101, fail=True)
    proof = tmp_path / "test.pdf"
    opts = [
        "--collection-mode",
        "proctor",
        "--collection-instructions",
        "Leave it at the door.",
    ]
    receipt = run("surveys", "export-pdf", src, "--schema", conf, *opts, "-o", proof)
    assert receipt["collection_mode"] == "proctor"
    text = pypdf.PdfReader(str(proof)).pages[0].extract_text()
    assert "Leave it at the door." in text and "upload" not in text.lower()
    client = Mock()
    monkeypatch.setattr("edsl.cli_commands.paper._client", lambda: client)

    def create(uid, path, **kwargs):
        assert kwargs["collection_mode"] == "proctor"
        assert kwargs["collection_instructions"] == "Leave it at the door."
        Path(path).write_bytes(b"registered")
        return {
            "uuid": str(uuid4()),
            "pdf": object(),
            "collection_mode": "proctor",
            "warnings": [],
        }

    client.create_paper_form.side_effect = create
    assert (
        run("humanize", "paper", "create", uuid4(), *opts, "-o", tmp_path / "live.pdf")[
            "collection_mode"
        ]
        == "proctor"
    )


def test_bracket_layout(tmp_path):
    from edsl import QuestionNumericalRange
    q=QuestionNumericalRange(question_name="window",question_text="Which hours?",min_value=8,max_value=20)
    src=tmp_path/"hours.json"
    src.write_text(json.dumps(Survey([q]).to_dict()))
    conf=tmp_path/"settings.json"
    run("humanize","schema","create","--survey",src,"--paper-layout","window=bracket","-o",conf)
    proof=tmp_path/"bracket.pdf"
    run("surveys","export-pdf",src,"--schema",conf,"--fillable","-o",proof)
    reader=pypdf.PdfReader(str(proof))
    assert set(reader.get_fields())=={"window.1","window.2"}
    assert "Draw a bracket" in reader.pages[0].extract_text()


def test_register_mixed_print_run(tmp_path, monkeypatch):
    client = Mock()
    monkeypatch.setattr("edsl.cli_commands.paper._client", lambda: client)
    plans = [{"label": "A", "packets": 1, "questions": [{"name": "one"}]}]
    source = tmp_path / "variants.json"
    source.write_text(json.dumps(plans))
    def create(uid, path, **kwargs):
        assert kwargs["variants"] == plans and kwargs["packets"] is None
        assert kwargs["name"] == "Week 6 course evaluation"
        Path(path).write_bytes(b"%PDF")
        return {"uuid": "print-run", "pdf": object(), "warnings": []}
    client.create_paper_form.side_effect = create
    args = ("humanize", "paper", "create", uuid4(), "--variants", source, "--name", "Week 6 course evaluation", "-o", tmp_path / "run.pdf")
    run(*args, "--packets", 2, fail=True)
    assert not client.create_paper_form.called
    assert run(*args)["uuid"] == "print-run"
