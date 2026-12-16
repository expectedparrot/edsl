"""Standalone video messages retain an ID and a typed player configuration."""

import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from edsl.interop.qsf.video import youtube_message
from tests.surveys.test_qsf_text_piping import PIPE, source

VIDEO = "A1-b2_c3D4e"
URL = "https://www.youtube-nocookie.com/embed/" + VIDEO
FRAME = '<div><iframe title="YouTube video player" src="https://www.youtube.com/embed/' + PIPE + '"></iframe></div>'


def study(text=FRAME):
    data, block, follow = source()
    follow.update(QuestionType="DB", Selector="TB", QuestionText=text)
    return data, block


def test_submitted_id_in_reopened_message_and_cli(tmp_path):
    data, _ = study()
    result = import_qsf(data)
    assert not any(d.feature in ("PipedText", "Media") for d in result.diagnostics)
    survey = Survey.from_dict(result.survey.to_dict())
    validate_humanize_schema(survey, result.humanize_schema)
    key, target = survey.question_names
    assert result.humanize_schema["questions"][target] == {"youtube_video": {}}
    item = survey[target]
    assert item.question_type == "survey_message"
    assert item.render({key: {"answer": VIDEO}}).question_text == URL
    assert item.render({key: {"answer": None}}).question_text == URL[:-11]
    assert item.render({key: {"answer": "{{ x }}"}, "x": VIDEO}).question_text != URL
    path = tmp_path / "clip.qsf"
    path.write_text(json.dumps(data))
    cli = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "clip.ep")
    ])
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.output)["data"]["youtube_videos"] == {target: {}}


def test_static_player_flags():
    data, _ = study(FRAME.replace(PIPE, VIDEO + "?controls=0&amp;rel=0"))
    result = import_qsf(data)
    assert result.survey["feedback"].question_text == URL
    assert result.video_settings["feedback"]["youtube_video"] == dict(controls=False, rel=False)


def test_legacy_player_requires_agreement():
    text = (
        '<object height="300" width="600"><param name="movie" value="//www.youtube-nocookie.com/v/'
        + VIDEO + '&amp;autoplay=1?hl=en_US&amp;version=3&amp;rel=0" />'
        '<param name="allowFullScreen" value="true" /><param name="allowscriptaccess" value="always" />'
        '<embed allowfullscreen="true" allowscriptaccess="always" height="300" src="//www.youtube-nocookie.com/v/'
        + VIDEO + '?hl=en_US&amp;&amp;autoplay=1;version=3&amp;rel=0" '
        'type="application/x-shockwave-flash" width="600"></embed></object>'
    )
    assert youtube_message(text, {}) == (URL, {"autoplay": True, "rel": False})
    assert youtube_message(text.replace(VIDEO, VIDEO[::-1], 1), {}) is None


@pytest.mark.parametrize("text", [
    FRAME.replace("youtube.com", "youtube.com.example.org"),
    FRAME.replace("src=", 'onload="run()" src='),
    FRAME.replace("src=", 'src="other" src='),
    FRAME.replace(PIPE, PIPE + "?autoplay=1&autoplay=0"),
    FRAME.replace(PIPE, PIPE + "?start=120"),
    "Caption" + FRAME, FRAME + FRAME, FRAME.replace("QID1", "QID7"),
])
def test_unresolved_or_mixed_markup_stays_under_review(text):
    data, _ = study(text)
    result = import_qsf(data)
    assert not result.video_settings
    assert any(d.feature == "PipedText" for d in result.diagnostics)


def test_same_page_answer_cannot_supply_id():
    data, block = study()
    block["BlockElements"].pop(1)
    assert not import_qsf(data).video_settings
