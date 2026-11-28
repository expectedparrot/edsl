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
