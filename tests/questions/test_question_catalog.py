import json

from click.testing import CliRunner

from edsl import Question
from edsl.__main__ import app


def schema(*args):
    result = CliRunner().invoke(app, ["schema", *args])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["data"]


def test_python_and_cli_catalogs_use_the_same_registry():
    listed = Question.list_question_types()
    examples = Question.available().to_dicts()
    names = [row["question_type"] for row in examples]
    assert listed == names == sorted(Question.available(show_class_names=True))
    assert listed == [item["name"] for item in schema("list")["question_types"]]
    budget, = [row for row in examples if row["question_type"] == "budget"]
    assert budget["example_question"] == Question.example("budget")._eval_repr_()


def test_search_and_show_share_the_class_summary():
    data = schema("list", "--search", "PRICES quantity")
    match, = data["question_types"]
    assert match["name"] == "demand" and data["object_types"] == []
    show = schema("show", "--question-type", "demand")
    assert match["description"] == show["description"] and show["example"]["prices"]
    assert schema("show", "--question_type", "demand")["type"] == "demand"
    assert schema("list", "--search", "no-such-kind") == {"question_types": [], "object_types": []}


def test_builder_points_to_the_complete_catalog_before_and_after_a_bad_guess(tmp_path):
    runner = CliRunner()
    for command in ("create", "add-question"):
        help_text = runner.invoke(app, ["surveys", command, "--help"]).output
        assert "ep schema list" in " ".join(help_text.split())
    result = runner.invoke(app, [
        "surveys", "create", "--question-type", "no_such_type", "--question-name", "q",
        "--question-text", "Question?", "--output", str(tmp_path / "survey.ep"),
    ])
    diagnostic = json.loads(result.output)["error"]
    assert diagnostic["code"] == "UNKNOWN_QUESTION_TYPE" and "ep schema list" in diagnostic["suggestion"]
    assert not (tmp_path / "survey.ep").exists()


def test_question_schema_points_to_registered_variants():
    related = schema("show", "--question-type", "numerical")["related_question_types"]
    assert [item["name"] for item in related] == ["numerical_range"]
    assert "interval" in related[0]["description"]
    reverse = schema("show", "--question-type", "numerical_range")["related_question_types"]
    assert [item["name"] for item in reverse] == ["numerical"]
    assert "related_question_types" not in schema("show", "--class", "Survey")


def test_matrix_variants_explain_selections_per_row():
    for kind, other, phrase in [
        ("checkbox_matrix", "matrix", "one choice per row"),
        ("matrix", "checkbox_matrix", "multiple selections per row"),
    ]:
        related = schema("show", "--question-type", kind)["related_question_types"]
        assert any(item["name"] == other and phrase in item["description"] for item in related)


def test_schema_shows_omitted_settings_and_they_work_on_a_saved_question(tmp_path):
    from edsl import QuestionList, Survey

    runner = CliRunner()
    src = tmp_path / "ideas.ep"
    Survey(
        [QuestionList(question_name="suggestions", question_text="What should we try?")]
    ).git.save(src, sync_coop=False)
    args = ["surveys", "questions", str(src)]
    question = json.loads(runner.invoke(app, args).output)["data"]
    assert "min_list_items" in question["optional_parameters"]
    assert "question_name" not in question["optional_parameters"]
    command = question["commands"]["question_schema"].split()
    show = schema(*command[2:])
    fields = show["constructor_parameters"]
    assert "min_list_items" not in show["example"]
    assert (
        fields["question_name"]["required"] and "default" not in fields["question_name"]
    )
    assert (
        fields["min_list_items"]["default"] is None
        and not fields["min_list_items"]["required"]
    )
    assert "int" in fields["min_list_items"]["annotation"]
    patch = '{"min_list_items":2,"max_list_items":4}'
    edited = runner.invoke(
        app, ["surveys", "update-question", str(src), "suggestions", "--patch", patch]
    )
    assert edited.exit_code == 0, edited.output
    saved = json.loads(runner.invoke(app, [*args, "--question", "suggestions"]).output)[
        "data"
    ]["questions"][0]
    assert (saved["min_list_items"], saved["max_list_items"]) == (2, 4)
    assert "constructor_parameters" not in schema("show", "--class", "Survey")
    assert (
        "kwargs"
        not in schema("show", "--question-type", "dropdown")["constructor_parameters"]
    )
