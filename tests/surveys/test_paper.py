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
    with pytest.raises(ValueError, match="500 packets"):
        render_paper(long, code="mock", packets=501)
    with pytest.raises(ValueError, match="500 printed pages"):
        render_paper(long, code="mock", packets=300)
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
        "survey",
        target,
        name="Week 6 course evaluation",
        collection_mode="self_upload",
        packets=5,
        transcribe_handwriting=True,
    )
    assert result["uuid"] == "form" and target.read_bytes() == pdf
    assert send.call_args.kwargs["payload"] == {
        "name": "Week 6 course evaluation",
        "collection_mode": "self_upload",
        "packets": 5,
        "transcribe_handwriting": True,
    }
    assert send.call_args.kwargs["uri"] == "api/v0/human-surveys/survey/paper-forms"
    variants = [{"label": "A", "packets": 2, "questions": [{"name": "q"}]}]
    response.json.return_value = {"uuid": "mixed", "warnings": [], "pdf_base64": base64.b64encode(pdf).decode()}
    client.create_paper_form("survey", target, variants=variants)
    assert send.call_args.kwargs["uri"].endswith("/paper-forms/variants")
    assert send.call_args.kwargs["payload"] == {"variants": variants}
    with pytest.raises(ValueError, match="omit packets"):
        client.create_paper_form("survey", target, packets=1, variants=variants)

    def post(url, files, data, **kwargs):
        assert url.endswith("/human-surveys/survey/paper-scans")
        assert files["file"].read() == pdf
        assert data == expected_data
        return Mock(json=lambda: {"queued": True})

    expected_data = dict(idempotency_key="retry", form_uuid="form")
    monkeypatch.setattr("requests.post", post)
    assert client.upload_paper_scan("survey", "form", target, idempotency_key="retry")[
        "queued"
    ]
    expected_data["transcribe"] = "true"
    assert client.upload_paper_scan(
        "survey", "form", target, idempotency_key="retry", transcribe=True
    )["queued"]
    response.json.return_value = {"name": "Front desk"}
    assert client.rename_paper_form("survey", "form", "Front desk") == {
        "name": "Front desk"
    }
    assert send.call_args.kwargs == {
        "uri": "api/v0/human-surveys/survey/paper-forms/form",
        "method": "PATCH",
        "payload": {"name": "Front desk"},
    }
    response.json.return_value = {"queued": True}
    assert client.request_paper_upload_drafts("survey", "form", "upload")["queued"]
    assert send.call_args.kwargs["method"] == "POST"
    assert send.call_args.kwargs["uri"].endswith(
        "/paper-forms/form/uploads/upload/transcribe"
    )
    response.json.return_value = [{"queued": False}]
    assert client.get_paper_uploads("survey", "form") == [{"queued": False}]
    assert send.call_args.kwargs["uri"].endswith("/paper-forms/form/uploads")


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
                "print_defaults": {
                    "page_size": size,
                    "collection_mode": "self_upload",
                },
                "style": {
                    "card": {"label": "Your feedback", "note": "No name needed."}
                },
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
    settings["survey"]["paper"]["print_defaults"]["collection_mode"] = "proctor"
    pdf, _ = render_paper(study, code="EP1:mock", humanize_schema=settings)
    text = pdf_reader(io.BytesIO(pdf)).pages[0].extract_text()
    assert "Return your card" in text and "Scan to upload" not in text
    settings["questions"] = {"notes": {"paper": {"writing_lines": 20}}}
    with pytest.raises(ValueError, match="exceeds this card"):
        render_paper(study, humanize_schema=settings)


def test_scan_notice_requires_self_upload():
    import io

    reader = pytest.importorskip("PyPDF2").PdfReader
    for size in ("letter", "a4", "4x6"):
        for phone in (True, False):
            paper = {"page_size": size}
            if phone:
                paper["collection_mode"] = "self_upload"
            pdf, _ = render_paper(
                survey(), code="mock", humanize_schema={"survey": {"paper": {"print_defaults": paper}}}
            )
            assert all(
                ("Scan to upload" in page.extract_text()) == phone
                for page in reader(io.BytesIO(pdf)).pages
            )


def test_direct_card_size_leaves_schema_unchanged(tmp_path):
    import copy

    schema = {"survey": {"paper": {"print_defaults": {"page_size": "letter", "collection_mode": "either"}}}}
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
    settings = {"survey": {"paper": {"print_defaults": {"collection_mode": mode, "page_size": size}}}}
    data, layout = render_paper(survey(), humanize_schema=settings)
    text = " ".join(reader(io.BytesIO(data)).pages[0].extract_text().split())
    assert copy in text
    assert "collection_mode" not in layout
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
    assert settings["survey"]["paper"]["print_defaults"]["collection_mode"] == mode


def test_collection_mode_default_and_hybrid():
    import io

    from edsl.coop.coop_humanize_schema import PaperSurveySettings

    reader = pytest.importorskip("PyPDF2").PdfReader
    assert PaperSurveySettings().print_defaults.collection_mode == "proctor"
    for size in ("4x6", "letter"):
        settings = {
            "survey": {
                "paper": {
                    "print_defaults": {
                        "collection_mode": "proctor",
                        "page_size": size,
                        "collection_instructions": "Hand it in at the door.",
                    },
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


def test_checkbox_geometry_includes_wrapped_lines():
    from edsl import QuestionCheckBox

    check = QuestionCheckBox(
        question_name="travel",
        question_text="How did you travel?",
        question_options=[("Local train " * 20).strip(), "Bike"],
    )
    _, layout = render_paper(Survey([check]), code="mock", packets=2)
    field = layout["fields"][0]
    boxes = field["label_boxes"]
    assert len(boxes) > len(field["bubbles"]) == 2
    for left, top, right, bottom in boxes:
        assert 105 < left < right <= 556 and 0 < top < bottom < 735
    assert boxes[0][3] < boxes[1][1]


@pytest.mark.parametrize("size", ["4x6", "letter"])
def test_legible_print_and_unambiguous_choices(size):
    import io

    from edsl import QuestionMultipleChoice

    reader = pytest.importorskip("PyPDF2").PdfReader
    schema = {"survey": {"paper": {"print_defaults": {"page_size": size}}}}

    def render(text, options):
        question = QuestionMultipleChoice(
            question_name="menu", question_text=text, question_options=options
        )
        return render_paper(Survey([question]), code="EP1:mock", humanize_schema=schema)

    data, layout = render("Cafe\u0301\u202fmenu?", ["Sí", "No"])
    assert "Café menu?" in reader(io.BytesIO(data)).pages[0].extract_text()
    assert layout["fields"][0]["options"] == ["Sí", "No"]
    with pytest.raises(ValueError, match="look identical"):
        render("Choose one", ["Café", "Cafe\u0301"])
    with pytest.raises(ValueError, match="cannot print.*menu"):
        render("Choose one", ["😃", "😞"])


@pytest.mark.parametrize("size", ["4x6", "a4"])
@pytest.mark.parametrize(
    "mode,action",
    [
        ("proctor", "return the form"),
        ("self_upload", "upload your answers"),
        ("either", "upload or return the form"),
    ],
)
def test_checkbox_instructions_and_collection_aware_stop(size, mode, action):
    import io

    from edsl import QuestionCheckBox

    reader = pytest.importorskip("PyPDF2").PdfReader
    study = Survey(
        [
            QuestionCheckBox(
                question_name="places",
                question_text="Where?",
                question_options=["East", "West", "None"],
            ),
            QuestionFreeText(question_name="note", question_text="Details?"),
        ]
    ).add_stop_rule("places", "'None' in {{ places.answer }}")
    data, _ = render_paper(
        study,
        code="https://example.org/paper",
        humanize_schema={
            "survey": {"paper": {"print_defaults": {"page_size": size, "collection_mode": mode}}},
            "questions": {
                "places": {"exclusive_options": ["None"]},
                "note": {"optional": True},
            },
        },
    )
    text = " ".join(reader(io.BytesIO(data)).pages[0].extract_text().split())
    assert "only on its own" in text and "Details? (optional)" in text
    assert "If you selected" in text and f"stop here and {action}" in text
    if mode == "self_upload":
        assert "return the form" not in text


def test_card_fits_long_prompt_and_scale_without_smaller_bubbles():
    from edsl import QuestionLikertFive, QuestionLinearScale

    study = Survey(
        [
            QuestionYesNo(
                question_name="attend", question_text="Did you attend the seminar?"
            ),
            QuestionLinearScale(
                question_name="clarity",
                question_text="How clearly did the speaker explain the main finding about data privacy?",
                question_options=[1, 2, 3],
                option_labels={1: "Low", 3: "High"},
            ),
            QuestionLikertFive(
                question_name="examples", question_text="The examples were useful."
            ),
            QuestionYesNo(
                question_name="repeat", question_text="Should we repeat this session?"
            ),
        ]
    )
    study.add_rule("attend", "{{ attend.answer }} == 'No'", "repeat")
    _, layout = render_paper(
        study,
        code="EP1:mock",
        humanize_schema={"survey": {"paper": {"print_defaults": {"page_size": "4x6"}}}},
    )
    fields = layout["fields"]
    assert len(fields) == 4 and layout["page_count"] == 1
    assert len({y for _, y in fields[1]["bubbles"]}) == 1
    assert len({y for _, y in fields[2]["bubbles"]}) == 2


def test_unset_and_empty_text_settings():
    from pydantic import ValidationError

    from edsl.coop.coop_humanize_schema import PaperSurveySettings
    from edsl.surveys.paper import collection_copy

    for blank in ({"name_label": " "}, {"card": {"note": ""}}):
        with pytest.raises(ValidationError):
            PaperSurveySettings.model_validate({"style": blank})
    style = PaperSurveySettings().style
    assert style.name_label is None and style.card.note is None
    standard = "Please return this card to the organizer."
    for unset in (None, ""):
        paper = {"print_defaults": {"collection_instructions": unset}}
        assert collection_copy(paper, "proctor", [], card=True)[1] == standard
    paper = {"print_defaults": {"collection_instructions": "Drop it in the tray."}}
    assert collection_copy(paper, "proctor", [], card=True)[1] == "Drop it in the tray."


def test_card_logo(monkeypatch):
    import io

    from PIL import Image

    from edsl.surveys import paper_card

    jpeg = io.BytesIO()
    Image.new("RGB", (2400, 600), "#923345").save(jpeg, "JPEG")
    logo = paper_card.logo_image(jpeg.getvalue())
    assert max(logo.getSize()) == 800
    with pytest.raises(ValueError, match="PNG, JPEG, WebP or GIF"):
        paper_card.logo_image(b"not an image")

    asset = {"type": "asset", "asset_uuid": "4f1c2a52-8d1e-4c3b-9a07-2b6f0e1d9c11"}
    schema = {
        "survey": {
            "paper": {
                "print_defaults": {"page_size": "4x6"},
                "style": {"card": {"logo": asset}},
            }
        }
    }
    fetched = []

    class Asset:
        url = "https://storage.example/logo"

    class Response:
        content = b"from the library"

        def raise_for_status(self):
            pass

    class Coop:
        def get_human_survey_asset(self, uuid):
            fetched.append(uuid)
            return Asset()

    monkeypatch.setattr("edsl.coop.Coop", Coop)
    monkeypatch.setattr("requests.get", lambda url, timeout: Response())
    assert paper_card.load_card_logo(schema, b"given") == b"given"
    assert fetched == []
    assert paper_card.load_card_logo(schema) == b"from the library"
    assert fetched == [asset["asset_uuid"]]
    # Sheets have no logo, so nothing is fetched for them.
    schema["survey"]["paper"]["print_defaults"]["page_size"] = "letter"
    assert paper_card.load_card_logo(schema) is None and len(fetched) == 1
