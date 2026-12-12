"""Retired PDF sources fail clearly; original PDF attachments remain portable."""

import base64

import pytest

from edsl import FileStore, Model, QuestionFreeText, Scenario, ScenarioList
from edsl.scenarios import from_any
from edsl.scenarios.exceptions import UnsupportedSourceTypeError
from edsl.scenarios.scenario_factory import ScenarioFactory
from edsl.scenarios.scenario_source import ScenarioSource
from edsl.scenarios.sources import Source


@pytest.mark.parametrize("owner", [Scenario, ScenarioList, ScenarioFactory])
@pytest.mark.parametrize("method", ["from_pdf", "from_pdf_to_image"])
def test_extraction_constructors_are_no_longer_exposed(owner, method):
    assert not hasattr(owner, method)


@pytest.mark.parametrize("source_type", ["pdf", "pdf_to_image"])
@pytest.mark.parametrize(
    "factory", [ScenarioSource.from_source, ScenarioList.from_source]
)
def test_explicit_pdf_sources_provide_migration_before_io(
    source_type, factory, monkeypatch
):
    def unexpected_get(*args, **kwargs):
        pytest.fail("Removed PDF sources must not fetch files")

    monkeypatch.setattr("requests.get", unexpected_get)
    assert source_type not in Source.get_registered_types()
    with pytest.raises(UnsupportedSourceTypeError, match="FileStore") as error:
        factory(source_type, "https://example.test/document.pdf")
    assert "external PDF library" in str(error.value)


@pytest.mark.parametrize("factory", [from_any, ScenarioList.from_source])
@pytest.mark.parametrize("options", [{}, {"as_image": True}, {"to_image": True}])
def test_local_pdf_inference_gives_migration(tmp_path, factory, options):
    path = tmp_path / "document.PDF"
    path.write_bytes(b"%PDF-1.4\n%%EOF\n")
    with pytest.raises(UnsupportedSourceTypeError, match="removed"):
        factory(path, **options)


@pytest.mark.parametrize("suffix", [".pdf", ".PDF?download=1", ".pdf#page=2"])
def test_pdf_url_inference_does_not_fall_through_to_web_text(monkeypatch, suffix):
    def unexpected_get(*args, **kwargs):
        pytest.fail("Removed PDF sources must not fetch binary data as web text")

    monkeypatch.setattr("requests.get", unexpected_get)
    with pytest.raises(UnsupportedSourceTypeError, match="FileStore"):
        from_any("https://example.test/document" + suffix)


@pytest.mark.parametrize("use_from_file", [False, True])
def test_pdf_attachment_round_trip_and_prompt_without_extracted_text(
    tmp_path, monkeypatch, use_from_file
):
    from edsl.runner.render import RenderService
    from edsl.runner.storage import InMemoryStorage

    # FileStore may optionally extract text, but attachment use must work when
    # there is no extractor/text. It must not need the retired Scenario helpers.
    monkeypatch.setattr(FileStore, "extract_text", lambda self: None)
    content = b"%PDF-1.4\n% Original document bytes\n%%EOF\n"
    path = tmp_path / "document.pdf"
    path.write_bytes(content)
    scenario = (
        Scenario.from_file(str(path), field_name="doc")
        if use_from_file
        else Scenario({"doc": FileStore(str(path))})
    )
    package = tmp_path / "documents.ep"
    ScenarioList([scenario]).git.save(package)
    path.unlink()
    restored = ScenarioList.git.load(package, sync_coop=False)[0]
    assert restored["doc"].mime_type == "application/pdf"
    assert base64.b64decode(restored["doc"].base64_string) == content

    question = QuestionFreeText(
        question_name="summary", question_text="Summarize {{ scenario.doc }}."
    )
    rendered = RenderService(InMemoryStorage())._render_with_edsl(
        scenario_data=restored.to_dict(),
        agent_data={},
        model_data=Model("test").to_dict(),
        question_data=question.to_dict(),
        current_answers={},
    )
    assert len(rendered["files_list"]) == 1
    assert base64.b64decode(rendered["files_list"][0].base64_string) == content
