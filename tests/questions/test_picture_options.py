import pytest

from edsl import FileStore, Model, QuestionMultipleChoice, Scenario, Survey
from edsl.questions.exceptions import QuestionValueError


@pytest.mark.parametrize("size", [None, 2])
def test_option_draw_attaches_only_served_pictures(tmp_path, size):
    from PIL import Image
    pool = ["alpha", "beta", "gamma"]
    pictures = {}
    for i, key in enumerate(pool):
        path = tmp_path / f"{key}.png"
        Image.new("RGB", (3, 2), (i, 20, 6)).save(path)
        pictures[key] = FileStore(str(path))
    content = {key: ["Try ", {"field": key}, " or ", {"field": key}] for key in pool}
    question = QuestionMultipleChoice("pick", "Choose one.", pool, option_content=content, option_sample_size=size)
    survey = Survey([question], questions_to_randomize=[] if size else ["pick"])
    survey = Survey.from_dict(survey.to_dict())
    seen = []

    def reply(user_prompt, system_prompt, files_list):
        offered = [key for key in pool if f"{key}: Try <see file {key}> or <see file {key}>" in user_prompt]
        assert len(offered) == (size or 3), user_prompt
        assert len(files_list) == len(offered)
        assert {f.base64_string for f in files_list} == {pictures[key].base64_string for key in offered}
        seen.append(offered)
        return offered[0]

    results = survey.by(Scenario(pictures)).by(Model("test", func=reply)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exceptions=True
    )
    row, = results
    assert sorted(row["randomization"]["option_orders"]["pick"]) == seen[0]
    assert row.answer["pick"] == seen[0][0]
    assert survey["pick"].option_content == content


@pytest.mark.parametrize("part", [
    {"field": "_private"}, {"field": "a", "width": False}, {"field": "x", "src": "x"},
    {"field": "all"}, "{{ scenario.secret }}", "  ", None,
])
def test_invalid_option_parts(part):
    with pytest.raises(QuestionValueError):
        QuestionMultipleChoice("pick", "Choose", ["a", "b"], option_content={"a": [part], "b": ["B"]})


def test_prior_draw_limits_picture_attachments(tmp_path):
    from PIL import Image
    from edsl import QuestionFreeText

    files = {}
    for key in ("aa", "bb", "cc"):
        path = tmp_path / f"{key}.png"
        Image.new("RGB", (2, 3), "yellow").save(path)
        files[key] = FileStore(str(path))
    q = QuestionMultipleChoice(
        "pick", "Choose one.", ['{{ draw.answer.split("|")[1] }}', '{{ draw.answer.split("|")[2] }}'],
        option_content={k: [{"field": k}] for k in files},
    )

    def reply(user_prompt, system_prompt, files_list):
        if "Which pair" in user_prompt:
            return "|bb|aa|"
        assert "<see file bb>" in user_prompt and "<see file aa>" in user_prompt
        assert "<see file cc>" not in user_prompt and len(files_list) == 2
        return "bb"

    results = Survey([QuestionFreeText("draw", "Which pair?"), q]).by(Scenario(files)).by(
        Model("test", func=reply)
    ).run(disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exceptions=True)
    assert results[0].answer["pick"] == "bb"


@pytest.mark.parametrize("multiple", [False, True])
def test_picture_write_in_uses_key_in_prompt_and_answer(tmp_path, multiple):
    from PIL import Image
    from edsl.questions import QuestionMultipleChoiceWithOther, QuestionCheckBoxWithOther

    options = ["alpha", "beta"]
    files = {}
    for i, key in enumerate(options):
        path = tmp_path / f"{key}.png"
        Image.new("RGB", (3, 2), (i, 20, 6)).save(path)
        files[key] = FileStore(str(path))
    cls = QuestionCheckBoxWithOther if multiple else QuestionMultipleChoiceWithOther
    q = cls(
        "pick", "Which picture?", options, other_option_text="beta",
        option_content={k: [{"field": k}] for k in options}, write_in_options={"beta": "required"},
    )
    survey = Survey.from_dict(Survey([q], questions_to_randomize=["pick"]).to_dict())
    seen = []

    def reply(user_prompt, system_prompt, files_list):
        assert "alpha: <see file alpha>" in user_prompt
        assert "beta: <see file beta> [required text]" in user_prompt
        assert {f.base64_string for f in files_list} == {f.base64_string for f in files.values()}
        seen.append(user_prompt)
        return '["beta: stripes"]' if multiple else "beta: stripes"

    results = survey.by(Scenario(files)).by(Model("test", func=reply)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exceptions=True
    )
    assert seen
    assert results[0].answer["pick"] == (["beta: stripes"] if multiple else "beta: stripes")
