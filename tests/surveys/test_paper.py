import base64
from unittest.mock import Mock

import pytest

from edsl import Coop, QuestionFreeText, QuestionNumerical, QuestionYesNo, Survey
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
    study = Survey([QuestionNumerical.example()])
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
        assert data == dict(upload_id="retry", form_uuid="form")
        return Mock(json=lambda: {"queued": True})

    monkeypatch.setattr("requests.post", post)
    assert client.upload_paper_scan("survey", "form", target, upload_id="retry")[
        "queued"
    ]
    response.json.return_value = [{"queued": False}]
    assert client.get_paper_batches("survey", "form") == [{"queued": False}]
    assert send.call_args.kwargs["uri"].endswith("/paper-forms/form/batches")
