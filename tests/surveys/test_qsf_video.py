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


RESPONSIVE = (
    '<style>.video-container {position: relative; padding-bottom: 56.25%;} '
    '.video-container iframe {width: 100%; height: 100%;}</style>'
    '<div class = "video-container"><iframe width="560" height="315" '
    'src="https://www.youtube.com/embed/' + VIDEO + '?autoplay=1&amp;controls=0'
    '&amp;disablekb=1&amp;iv_load_policy=3&amp;modestbranding=1" '
    'style="pointer-events: none;" allowfullscreen></iframe></div>'
)


def video_grid():
    data, _ = study(RESPONSIVE)
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionType="Matrix", Selector="Bipolar", Choices=[], ChoiceOrder=[],
        AnswerOrder=["1", "2"], Answers={"1": {"Display": "1"}, "2": {"Display": "2"}},
        Validation={"Settings": {"ForceResponse": "OFF", "Type": "None"}},
    )
    return data, raw


def test_responsive_grid_uses_active_player_only(tmp_path):
    data, raw = video_grid()
    raw["QuestionText_Unsafe"] = FRAME.replace(PIPE, VIDEO[::-1])
    raw["QuestionText"] = RESPONSIVE[:-1]
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, report.humanize_schema)
    assert survey["feedback"].question_type == "survey_message"
    assert survey["feedback"].question_text == URL
    expected = dict(autoplay=True, controls=False, disable_pointer=True,
                    hide_annotations=True, disable_keyboard=True, modest_branding=True)
    assert report.video_settings["feedback"]["youtube_video"] == expected
    path = tmp_path / "grid.qsf"
    path.write_text(json.dumps(data))
    cli = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "grid.ep")
    ])
    summary = json.loads(cli.output)["data"]
    assert summary["matrix_displays"][0]["kind"] == "video"
    assert summary["video_editor_drafts"] == ["QID2"]
    assert summary["youtube_videos"]["feedback"] == expected
    assert not summary["unresolved_video_players"]


@pytest.mark.parametrize("problem", ["rows", "required", "dynamic", "consumer", "hidden", "safe_text"])
def test_response_or_ambiguous_matrix_cannot_become_a_player(problem):
    data, raw = video_grid()
    if problem == "rows":
        raw.update(Choices={"2": {"Display": "Rating"}}, ChoiceOrder=["2"])
    elif problem == "required":
        raw["Validation"]["Settings"]["ForceResponse"] = "ON"
    elif problem == "dynamic":
        raw["DynamicChoices"] = {"Type": "Dynamic"}
    elif problem == "consumer":
        data["SurveyElements"][1]["Payload"]["QuestionText"] = "${q://QID2/ChoiceGroup/SelectedChoices}"
    elif problem == "hidden":
        raw["DataVisibility"] = {"Hidden": True}
    else:
        raw["QuestionText_Safe"] = "Other prompt"
    report = import_qsf(data)
    assert not report.video_settings
    assert not any(r.get("matrix_display") for r in report.questions)


@pytest.mark.parametrize("change", [
    ("youtube.com", "youtube.com.invalid"), ("disablekb=1", "disablekb=1&disablekb=1"),
    ("controls=0", "other=1"), ("allowfullscreen", 'onclick="handler()"'),
    ("pointer-events: none", "pointer-events: auto"),
])
def test_unsupported_responsive_player_never_runs_or_leaks_css(change):
    data, _ = study(RESPONSIVE.replace(*change).replace("</div>", "<br></div>"))
    report = import_qsf(data)
    assert not report.video_settings
    assert any(d.feature == "UnresolvedVideoPlayer" for d in report.diagnostics)
    assert report.survey["feedback"].question_text == "[Video unavailable]"


@pytest.mark.parametrize("extra", ["Caption", "<iframe></iframe>", "<style>x</style>"])
def test_mixed_content_never_becomes_a_video(extra):
    data, _ = study(RESPONSIVE + extra)
    assert not import_qsf(data).video_settings


def test_old_single_embed_preserves_live_player_and_archived_link():
    text = (
        '<embed class="qmedia" height="375" pluginspage="http://adobe.com/flashplayer/" '
        'quality="best" src="https://www.youtube.com/v/' + VIDEO + '" width="500" wmode="transparent" />'
    )
    data, block = study(text)
    live = import_qsf(data)
    assert live.survey["feedback"].question_text == URL
    assert live.video_settings == {"feedback": {"youtube_video": {"allow_fullscreen": False}}}
    block["BlockElements"].pop()
    report = import_qsf(data, include_archived_questions=True)
    record, = report.archived_questions.questions
    assert record["archived_video_url"] == URL
    name, = record["edsl_names"]
    assert report.archived_questions.survey[name].question_text == URL
    assert not report.video_settings


def choice_player():
    data, _, follow = source()
    text = (
        '<embed class="qmedia" height="300" pluginspage="http://adobe.com/flashplayer/" '
        'quality="best" src="https://www.youtube.com/v/' + VIDEO + '&amp;autoplay=1&amp;rel=0" '
        'width="480" wmode="transparent"></embed>'
    )
    follow.update(QuestionType="MC", Selector="SAVR", Choices=[], ChoiceOrder=[],
                  QuestionText=text, QuestionText_Unsafe=text,
                  Validation={"Settings": {"ForceResponse": "OFF"}})
    return data, follow


def test_optional_choice_video_retains_only_id_and_flags():
    data, _ = choice_player()
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, report.humanize_schema)
    assert survey["feedback"].question_type == "survey_message"
    assert survey["feedback"].question_text == URL
    assert report.video_settings["feedback"]["youtube_video"] == dict(
        autoplay=True, rel=False, allow_fullscreen=False
    )


@pytest.mark.parametrize("problem", ["required", "mixed", "unsafe", "host", "attribute", "dynamic", "option"])
def test_choice_video_rejects_other_content_and_response_settings(problem):
    data, raw = choice_player()
    if problem == "required":
        raw["Validation"]["Settings"]["ForceResponse"] = "ON"
    elif problem == "unsafe":
        raw["QuestionText_Unsafe"] = "other content"
    elif problem == "dynamic":
        raw["DynamicChoices"] = {"Source": "QID1"}
    elif problem == "option":
        raw.update(Choices={"1": {"Display": "OK"}}, ChoiceOrder=["1"])
    else:
        old, new = {
            "mixed": ("</embed>", "</embed> more"),
            "host": ("www.youtube.com", "example.org"),
            "attribute": ("<embed ", '<embed onload="x" '),
        }[problem]
        raw["QuestionText"] = raw["QuestionText_Unsafe"] = raw["QuestionText"].replace(old, new)
    assert not import_qsf(data).video_settings


CLIP = "https://media.example.org/File.php?F=F_example"
NATIVE = (
    'Before <video class="qmedia" controls="true" width="640" height="360" preload="auto">'
    '<source src=" ' + CLIP + '" type="video/mp4"><embed class="qmedia" src="old.mov">'
    '</video> After'
)


def test_native_clip_survives_roundtrip_and_cli_replacement(tmp_path):
    data, _ = study(NATIVE)
    report = import_qsf(data)
    reopened = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(reopened, report.humanize_schema)
    player = report.humanize_schema["questions"]["feedback"]["media_player"]
    assert player == dict(kind="video", controls=True, autoplay=False, preload="auto",
                          width=640, height=360, src=CLIP)
    text = reopened["feedback"].question_text
    assert f"[video] [{CLIP}]" in text and "Before" in text and "After" in text
    assert "old.mov" not in text
    path = tmp_path / "study.qsf"
    path.write_text(json.dumps(data))
    mapping = tmp_path / "urls.json"
    new = "https://video.example.org/clip.mp4"
    mapping.write_text(json.dumps({CLIP: new}))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "clip.ep"),
        "--media-urls", str(mapping),
    ])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["media_players"]["feedback"]["src"] == new
    assert new in Survey.git.load(tmp_path / "clip.ep", sync_coop=False)["feedback"].question_text


def test_native_audio_keeps_autoplay_and_no_controls():
    data, _ = study('<audio autoplay="true">\n<source src="' + CLIP + '" type="audio/mp3"></audio>')
    report = import_qsf(data)
    assert report.video_settings["feedback"]["media_player"] == dict(
        kind="audio", src=CLIP, autoplay=True, controls=False,
    )
    assert "[audio] [" + CLIP + "]" in report.survey["feedback"].question_text
    with pytest.raises(ValueError):
        import_qsf(data, media_urls={CLIP: "http://bad.invalid/"})


@pytest.mark.parametrize("text", [
    NATIVE * 2, NATIVE.replace("https:", "http:"),
    NATIVE.replace("<video ", '<video onload="bad" '),
    NATIVE.replace("<source", '<source src="https://example.org/other"><source'),
    NATIVE.replace("controls", "muted"), NATIVE.replace('width="640"', 'width="0"'),
    NATIVE.replace(CLIP, "https://example.org/" + PIPE),
])
def test_ambiguous_players_remain_for_review(text):
    assert not import_qsf(study(text)[0]).video_settings


def test_archived_quicktime_is_an_inert_link_with_an_optional_replacement():
    url = "https://lab.qualtrics.com/CP/File.php?F=F_abc"
    text = (
        '<embed align="middle" autoplay="false" bgcolor="white" class="qmedia" controller="true" '
        'height="260" pluginspage="http://www.apple.com/quicktime/download/" src="' + url +
        '" type="video/quicktime" width="320" />'
    )
    data, block = study(text)
    block["BlockElements"].pop()
    for urls in ({}, {url: CLIP}):
        bank = import_qsf(data, include_archived_questions=True, media_urls=urls).archived_questions
        record, = bank.questions
        name, = record["edsl_names"]
        assert bank.survey[name].question_text == record["archived_video_url"] == urls.get(url, url)
        assert not bank.video_settings


EXTERNAL = (
    '<div class="video-container"><iframe allowfullscreen style="pointer-events: none;" '
    'src="https://provider.invalid/view?sig=private-value&amp;controls=false&amp;autoplay=true">'
    '</iframe></div>'
)
REPLACEMENT = "https://media.example.org/clip.mp4"


def test_external_video_binding_and_report_redaction(tmp_path):
    data, _ = study(EXTERNAL)
    path = tmp_path / "study.qsf"
    path.write_text(json.dumps(data))
    urls = tmp_path / "urls.json"

    def run(target, *extra):
        package = tmp_path / target
        result = CliRunner().invoke(app, [
            "surveys", "import-qsf", str(path), "-o", str(package), *extra,
        ])
        assert result.exit_code == 0, result.output
        doc = (tmp_path / (target + ".qsf-report.json")).read_text()
        assert "private-value" not in doc + result.output
        assert "provider.invalid" not in doc + result.output
        summary = json.loads(result.output)["data"]
        assert summary["video_bindings"] == json.loads(doc)["video_bindings"]
        return summary, Survey.git.load(package, sync_coop=False)

    pending, survey = run("pending.ep")
    binding = pending["video_bindings"]["QID2"]
    assert not binding["applied"] and binding["key"].startswith("video:QID2:")
    assert pending["unresolved_video_players"] == ["QID2"]
    assert survey["feedback"].question_text == "[Video unavailable]"
    urls.write_text(json.dumps({binding["key"]: REPLACEMENT}))
    applied, survey = run("ready.ep", "--media-urls", str(urls))
    assert applied["video_bindings"]["QID2"]["applied"]
    assert not applied["unresolved_video_players"]
    assert survey["feedback"].question_text == f"[video] [{REPLACEMENT}]"
    assert applied["media_players"]["feedback"] == dict(
        kind="video", controls=False, autoplay=True, disable_pointer=True,
        src=REPLACEMENT, responsive=True, preload="none",
    )


def test_binding_is_specific_to_active_frame_and_only_accepts_public_video_files():
    data, _ = study(EXTERNAL)
    key = import_qsf(data).video_bindings["QID2"]["key"]
    for url in ["http://bad.invalid/v.mp4", REPLACEMENT + "?sig=secret",
                REPLACEMENT + "#fragment", "https://example.org/player", "https://me@x.org/v.mp4"]:
        with pytest.raises(ValueError, match="public HTTPS"):
            import_qsf(data, media_urls={key: url})
    changed, _ = study(EXTERNAL.replace(' style="pointer-events: none;"', ''))
    with pytest.raises(ValueError, match="stale"):
        import_qsf(changed, media_urls={key: REPLACEMENT})
    current = import_qsf(changed).video_bindings["QID2"]["key"]
    report = import_qsf(changed, media_urls={current: REPLACEMENT})
    validate_humanize_schema(report.survey, report.humanize_schema)
    assert "disable_pointer" not in report.video_settings["feedback"]["media_player"]


@pytest.mark.parametrize("change", [
    ("autoplay=true", "autoplay=0"), ("autoplay=true", "autoplay=true&autoplay=true"),
    ("autoplay=true", "start=5"), ("sig=private-value", "start=5"),
    ("allowfullscreen", 'onload="bad"'), ("allowfullscreen", ""),
    ("https:", "http:"), ("private-value", PIPE),
])
def test_uncertain_external_settings_do_not_offer_a_replacement(change):
    data, _ = study(EXTERNAL.replace(*change))
    report = import_qsf(data)
    assert not report.video_bindings and not report.video_settings
