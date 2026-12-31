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


def test_numeric_picture_caption_preserves_zero_and_reacts_to_edits():
    from edsl.runner.question_resolution import resolve_question_data

    content = {"photo": [{"field": "poster"}, "$", {"numeric_answer": "bid"}], "cash": ["Cash"]}
    question = QuestionMultipleChoice("pick", "Choose", list(content), option_content=content)
    assert "bid" in question.parameters
    assert list(question.option_image_fields()) == ["poster"]
    for value, text, expected in (
        (0, "0.00", "0.00"), (1.5, "+01.50", "+01.50"), (2, "1.50", "2"),
        (2, "{{ x }}", "2"), (None, "3", ""), (True, "1", ""), (float("inf"), None, ""),
    ):
        rendered = question.render({"bid": {"answer": value, "entered_text": text}})
        assert rendered.option_content["photo"] == [{"field": "poster"}, "$", expected]
        assert question.option_content == content
    data = resolve_question_data(question.to_dict(), {"bid": 0}, None, ["cash", "photo"])
    assert data["option_content"]["photo"][-1] == "0"
    assert data["question_options"] == ["cash", "photo"]


@pytest.mark.parametrize("part", [
    {"numeric_answer": "_secret"}, {"numeric_answer": "a.answer"}, {"numeric_answer": 2},
    {"numeric_answer": "price", "field": "img"}, {"numeric_answer": "x", "extra": "unsupported"},
])
def test_numeric_answer_parts_accept_only_a_question_name(part):
    with pytest.raises(QuestionValueError):
        QuestionMultipleChoice("pick", "Choose", ["a", "b"], option_content={"a": ["$", part], "b": ["B"]})


def test_llm_sees_submitted_price_with_the_same_picture(tmp_path):
    from edsl import QuestionNumerical
    from PIL import Image

    path = tmp_path / "obj.png"
    Image.new("RGB", (4, 3), "blue").save(path)
    photo = FileStore(str(path))
    bank = {"item": [{"field": "poster"}, " $", {"numeric_answer": "bid"}], "cash": ["Cash"]}
    survey = Survey([
        QuestionNumerical("bid", "Your price?"),
        QuestionMultipleChoice("pick", "Which?", list(bank), option_content=bank),
    ], questions_to_randomize=["pick"])
    seen = []

    def reply(user_prompt, system_prompt, files_list):
        if "Your price?" in user_prompt:
            return "4.25"
        seen.append(user_prompt)
        assert "item: <see file poster> $4.25" in user_prompt, user_prompt
        assert len(files_list) == 1 and files_list[0].base64_string == photo.base64_string
        return "item"

    row, = survey.by(Scenario({"poster": photo})).by(Model("test", func=reply)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exceptions=True
    )
    assert len(seen) == 1 and row.answer["pick"] == "item"
    assert survey["pick"].option_content == bank


def test_matrix_rows_attach_scenario_pictures_and_survive_reload(tmp_path):
    from PIL import Image
    from edsl import QuestionMatrix

    pictures = {}
    for key, color in [("map_a", "red"), ("map_b", "blue")]:
        path = tmp_path / (key + ".png")
        Image.new("RGB", (6, 4), color).save(path)
        pictures[key] = FileStore(str(path))
    parts = {"a": ["Map ", {"field": "map_a", "width": 80}], "b": ["Map ", {"field": "map_b"}]}
    question = QuestionMatrix(
        question_name="ratings", question_text="Is the map readable?",
        question_items=["a", "b"], question_options=["Yes", "No"],
        item_content=parts, randomize_items=True,
    )
    parts["a"][1]["width"] = 2
    survey = Survey.from_dict(Survey([question]).to_dict())
    assert survey["ratings"].item_content["a"][1]["width"] == 80
    assert set(survey["ratings"].option_image_fields()) == set(pictures)
    assert "map_a" in survey["ratings"]._all_text()
    seen = []

    def reply(user_prompt, system_prompt, files_list):
        assert len(files_list) == 2
        assert {f.base64_string for f in files_list} == {f.base64_string for f in pictures.values()}
        order = sorted(pictures, key=lambda k: user_prompt.index("Map <see file " + k + ">"))
        seen.extend(order)
        return {"0": "0", "1": "1"}

    row, = survey.by(Scenario(pictures)).by(Model("test", func=reply)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exceptions=True
    )
    assert row.answer["ratings"] == {seen[0][-1]: "Yes", seen[1][-1]: "No"}


@pytest.mark.parametrize("parts", [
    {}, {"a": ["A"], "c": ["C"]}, {"a": ["A"], "b": [{"field": "_hidden"}]},
    {"a": [{"numeric_answer": "cost"}], "b": ["B"]},
    {"a": ["{{ template }}"], "b": ["B"]}, {"a": ["A"], "b": [{"field": "pic", "width": -1}]},
])
def test_matrix_rejects_invalid_row_media(parts):
    from edsl import QuestionMatrix
    from edsl.questions.exceptions import QuestionErrors

    with pytest.raises(QuestionErrors):
        QuestionMatrix("grid", "Rate", ["a", "b"], ["Yes", "No"], item_content=parts)
    with pytest.raises(QuestionErrors):
        QuestionMatrix("grid", "Rate", ["a", "b"], ["Yes", "No"],
                       item_content={"a": ["A"], "b": ["B"]}, item_labels={"a": "A", "b": "B"})
