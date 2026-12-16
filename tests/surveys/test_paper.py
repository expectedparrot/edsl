import base64
from unittest.mock import Mock

import pytest

from edsl import Coop, QuestionFreeText, QuestionInterview, QuestionYesNo, Survey
from edsl.surveys.paper import directions, render_paper

pytest.importorskip("reportlab")


def survey():
    return Survey(
        [
            QuestionYesNo(question_name="attended", question_text="Did you stay?"),
            QuestionFreeText(question_name="why", question_text="Why?"),
            QuestionYesNo(question_name="again", question_text="Would you come again?"),
        ]
    )


def test_local_preview_and_registered_form(tmp_path):
    study = survey().add_rule("attended", "{{ attended.answer }} == 'No'", "again")
    before = study.to_dict()
    target = tmp_path / "proof.pdf"
    proof = study.to_pdf(target)
    assert proof.suffix == "pdf"
    assert target.read_bytes().startswith(b"%PDF")
    assert directions(study)[0][0] == [
        (False, "If your answer is No, go to question 3.")
    ]
    pdf, layout = render_paper(study, code="EP1:mock")
    assert layout["fields"][0]["options"] == ["No", "Yes"]
    assert len(layout["fields"][0]["bubbles"]) == 2
    assert "box" in layout["fields"][1]
    assert study.to_dict() == before
    assert pdf != target.read_bytes()


def test_skip_stop_and_fallback():
    study = survey().add_skip_rule("why", "{{ attended.answer }} == 'No'")
    study.add_stop_rule("attended", "{{ attended.answer }} == 'Yes'")
    hints, warnings = directions(study)
    assert hints[1] == [(True, "If your answer to question 1 is No, go to question 3.")]
    assert "stop here" in hints[0][0][1]
    assert not warnings
    study = survey().add_rule("attended", "{{ attended.answer }} in ['No']", "again")
    with pytest.warns(UserWarning, match="skip instructions"):
        study.to_pdf()


def test_preview_only_and_page_limit():
    study = Survey([QuestionInterview.example()])
    with pytest.warns(UserWarning, match="write-in"):
        study.to_pdf()
    with pytest.raises(ValueError, match="preview only"):
        render_paper(study, code="mock")
    long = Survey(
        [
            QuestionFreeText(question_name=f"q{i}", question_text="Write here")
            for i in range(12)
        ]
    )
    assert long.to_pdf().suffix == "pdf"
    _, layout = render_paper(long, code="mock")
    assert layout["version"] == 2 and len(layout["packet_tokens"]) == 1
    assert layout["page_count"] >= 2
    assert len({field["page"] for field in layout["fields"]}) == layout["page_count"]
    _, multiple = render_paper(long, code="mock", packets=3)
    assert len(set(multiple["packet_tokens"])) == 3
    assert layout["fields"] == multiple["fields"]
    with pytest.raises(ValueError, match="100 packets"):
        render_paper(long, code="mock", packets=101)
    with pytest.raises(ValueError, match="must fit"):
        render_paper(
            Survey([QuestionYesNo(question_name="big", question_text="Huge " * 2000)]),
            code="mock",
        )


def test_coop_paper_methods(monkeypatch, tmp_path):
    client = Coop(api_key="test", url="http://localhost")
    pdf, _ = render_paper(survey(), code="mock")
    response = Mock()
    response.json.return_value = {
        "uuid": "form",
        "warnings": [],
        "pdf_base64": base64.b64encode(pdf).decode(),
    }
    send = Mock(return_value=response)
    monkeypatch.setattr(client, "_send_server_request", send)
    monkeypatch.setattr(client, "_resolve_server_response", Mock())
    target = tmp_path / "live.pdf"
    result = client.create_paper_form(
        "survey", target, phone_upload=True, packets=5, transcribe_handwriting=True
    )
    assert result["uuid"] == "form" and target.read_bytes() == pdf
    assert send.call_args.kwargs["payload"] == {
        "phone_upload": True,
        "packets": 5,
        "transcribe_handwriting": True,
    }
    assert send.call_args.kwargs["uri"] == "api/v0/human-surveys/survey/paper-forms"

    def post(url, files, data, **kwargs):
        assert url.endswith("/human-surveys/survey/paper-scans")
        assert files["file"].read() == pdf
        assert data == expected_data
        return Mock(json=lambda: {"queued": True})

    expected_data = dict(upload_id="retry", form_uuid="form")
    monkeypatch.setattr("requests.post", post)
    assert client.upload_paper_scan("survey", "form", target, upload_id="retry")[
        "queued"
    ]
    expected_data["transcribe"] = "true"
    assert client.upload_paper_scan(
        "survey", "form", target, upload_id="retry", transcribe=True
    )["queued"]
    response.json.return_value = {"queued": True}
    assert client.request_paper_batch_drafts("survey", "form", "batch")["queued"]
    assert send.call_args.kwargs["method"] == "POST"
    assert send.call_args.kwargs["uri"].endswith("/paper-forms/form/batches/batch/transcribe")
    response.json.return_value = [{"queued": False}]
    assert client.get_paper_batches("survey", "form") == [{"queued": False}]
    assert send.call_args.kwargs["uri"].endswith("/paper-forms/form/batches")


@pytest.mark.parametrize(
    "size,dimensions",
    [
        ("4x6", (288, 432)),
        ("5x7", (360, 504)),
        ("half-letter", (396, 612)),
        ("a5", (419.53, 595.28)),
    ],
)
def test_feedback_cards(size, dimensions):
    import io

    from edsl import QuestionLinearScale

    pdf_reader = pytest.importorskip("PyPDF2").PdfReader
    study = Survey(
        [
            QuestionLinearScale(
                question_name=f"q{i}",
                question_text=text,
                question_options=[1, 2, 3, 4, 5],
                option_labels={1: "Disagree", 5: "Agree"},
            )
            for i, text in enumerate(("Clear.", "Well argued.", "Relevant."))
        ]
        + [QuestionFreeText(question_name="notes", question_text="What could improve?")]
    )
    settings = {
        "survey": {
            "paper": {
                "page_size": size,
                "phone_upload": True,
                "card_label": "Your feedback",
                "card_note": "No name needed.",
            }
        }
    }
    pdf, layout = render_paper(
        study, "Post-talk feedback", humanize_schema=settings, fillable=True
    )
    doc = pdf_reader(io.BytesIO(pdf))
    box = doc.pages[0].mediabox
    assert (float(box.width), float(box.height)) == pytest.approx(dimensions, abs=0.02)
    text = doc.pages[0].extract_text()
    assert (
        "Scan to upload" in text
        and "PREVIEW ONLY" in text
        and "No name needed." in text
    )
    assert text.count("DISAGREE") == 1
    assert set(doc.get_fields()) == set(study.question_names)
    assert layout["fields"][0]["bubbles"][2][0] == layout["fields"][2]["bubbles"][2][0]
    assert layout["qr_box"][1] > layout["fields"][-1]["box"][-1]
    pdf, _ = render_paper(study, code="EP1:mock", humanize_schema=settings)
    text = pdf_reader(io.BytesIO(pdf)).pages[0].extract_text()
    assert "Return your card" in text and "Scan to upload" not in text
    settings["questions"] = {"notes": {"paper": {"writing_lines": 20}}}
    with pytest.raises(ValueError, match="exceeds this card"):
        render_paper(study, humanize_schema=settings)


def test_scan_notice_requires_phone_upload():
    import io

    reader = pytest.importorskip("PyPDF2").PdfReader
    for size in ("letter", "a4", "4x6"):
        settings = {"survey": {"paper": {"page_size": size}}}
        for phone in (True, False):
            pdf, _ = render_paper(
                survey(), code="mock", phone_upload=phone, humanize_schema=settings
            )
            assert all(
                ("Scan to upload" in page.extract_text()) == phone
                for page in reader(io.BytesIO(pdf)).pages
            )


def test_direct_card_size_leaves_schema_unchanged(tmp_path):
    import copy

    schema = {"survey": {"paper": {"page_size": "letter", "phone_upload": True}}}
    original = copy.deepcopy(schema)
    dest = tmp_path / "card.pdf"
    survey().to_pdf(dest, page_size="4x6", humanize_schema=schema)
    assert schema == original
    box = pytest.importorskip("PyPDF2").PdfReader(str(dest)).pages[0].mediabox
    assert (box.width, box.height) == (288, 432)


@pytest.mark.parametrize("size", ["letter", "a4", "4x6", "5x7", "a5", "half-letter"])
@pytest.mark.parametrize(
    "mode,copy",
    [
        ("proctor", "Please return this"),
        ("self_upload", "Scan to upload"),
        ("either", "Scan to upload a photo or give"),
    ],
)
def test_collection_mode_printing(tmp_path, size, mode, copy):
    import io

    reader = pytest.importorskip("PyPDF2").PdfReader
    settings = {"survey": {"paper": {"collection_mode": mode, "page_size": size}}}
    data, layout = render_paper(survey(), humanize_schema=settings)
    text = " ".join(reader(io.BytesIO(data)).pages[0].extract_text().split())
    assert copy in text
    assert layout["collection_mode"] == mode
    x1, _, x2, _ = layout["qr_box"]
    assert (x2 - x1 < 70) == (mode == "proctor")
    if mode == "proctor":
        assert "upload" not in text.lower()
    proof = tmp_path / "custom.pdf"
    survey().to_pdf(
        proof,
        humanize_schema=settings,
        collection_mode="proctor",
        collection_instructions="Leave in the box.",
    )
    assert "Leave in the box." in reader(str(proof)).pages[0].extract_text()
    assert settings["survey"]["paper"]["collection_mode"] == mode


def test_collection_mode_compatibility_and_hybrid():
    import io

    from edsl.coop.coop_humanize_schema import PaperSurveySettings

    reader = pytest.importorskip("PyPDF2").PdfReader
    assert PaperSurveySettings().collection_mode == "proctor"
    assert PaperSurveySettings(phone_upload=True).collection_mode == "self_upload"
    assert PaperSurveySettings(collection_mode="either").phone_upload
    with pytest.raises(ValueError, match="conflicts"):
        PaperSurveySettings(collection_mode="proctor", phone_upload=True)
    for size in ("4x6", "letter"):
        settings = {
            "survey": {
                "paper": {
                    "collection_mode": "proctor",
                    "page_size": size,
                    "collection_instructions": "Hand it in at the door.",
                    "modes": {"again": "online"},
                }
            }
        }
        data, layout = render_paper(
            survey(), code="https://example.org/test", humanize_schema=settings
        )
        assert layout["online"] == ["again"] and len(layout["packet_tokens"]) == 1
        assert layout["qr_box"][2] - layout["qr_box"][0] >= 78
        text = " ".join(reader(io.BytesIO(data)).pages[0].extract_text().split())
        assert "Hand it in at the door." in text and "Save the QR link" in text
        assert "upload" not in text.lower()
