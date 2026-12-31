"""Regression coverage for the response contract used by direct survey entry."""

from typing import Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from edsl import QuestionPydantic, Survey
from edsl.questions.exceptions import QuestionAnswerValidationError


class Author(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    basis: Literal["Stated", "Inferred"]
    source: str = Field(min_length=1)


class Study(BaseModel):
    authors: list[Author] = Field(min_length=1)
    sample_size: int = Field(ge=0)
    status: Literal["planned", "complete"]
    notes: str | None = None


VALID = {
    "authors": [{"name": "Sam", "basis": "Stated", "source": "p.1"}],
    "sample_size": 0,
    "status": "planned",
    "notes": None,
}


def question(model=Study):
    return QuestionPydantic(
        question_name="study", question_text="Describe the study.", pydantic_model=model
    )


def test_package_preserves_nested_contract(tmp_path):
    original = question()
    path = tmp_path / "survey.ep"
    Survey([original]).git.save(path, sync_coop=False)
    saved = Survey.git.load(path, sync_coop=False).get("study")
    assert saved.get_response_schema() == original.get_response_schema()
    assert saved.user_pydantic_model.model_validate(VALID).model_dump() == VALID
    assert saved._validate_answer({"answer": VALID})["answer"] == VALID
    schema = saved.response_model.model_json_schema(mode="validation")
    assert schema["properties"]["answer"]["properties"]["authors"]["items"] == {
        "$ref": "#/$defs/Author"
    }
    assert schema["$defs"]["Author"]["required"] == ["name", "basis", "source"]
    assert saved.to_dict()["pydantic_model_schema"] == original.get_response_schema()


@pytest.mark.parametrize(
    "change",
    [
        {"authors": []},
        {"authors": ["Sam"]},
        {"authors": [{"name": "Sam", "basis": "Stated"}]},
        {"authors": [dict(VALID["authors"][0], basis="Guess")]},
        {"authors": [dict(VALID["authors"][0], source="")]},
        {"authors": [dict(VALID["authors"][0], unexpected=True)]},
        {"status": "invalid"},
        {"sample_size": -1},
        {"notes": 42},
    ],
)
def test_response_model_rejects_invalid_answers_before_and_after_save(change):
    original = question()
    saved = QuestionPydantic.from_dict(original.to_dict())
    for q in (original, saved):
        response = {"answer": {**VALID, **change}}
        with pytest.raises(ValidationError):
            q.response_model.model_validate(response)
        with pytest.raises(QuestionAnswerValidationError):
            q._validate_answer(response)


def test_live_custom_validator_and_original_answer():
    class WithValidator(BaseModel):
        name: str
        optional: str = "default"

        @field_validator("name")
        @classmethod
        def require_name(cls, name):
            if not name.strip():
                raise ValueError("empty name")
            return name.strip()

    response = question(WithValidator).response_model
    with pytest.raises(ValidationError, match="empty name"):
        response.model_validate({"answer": {"name": "  "}})
    raw = {"name": " Sam "}
    assert response.model_validate({"answer": raw}).model_dump()["answer"] == raw


def test_saved_errors_locate_nested_field_and_reject_unresolved_references():
    q = QuestionPydantic.from_dict(question().to_dict())
    invalid = dict(VALID, authors=[dict(VALID["authors"][0], basis="Guess")])
    with pytest.raises(ValidationError) as exc:
        q.response_model.model_validate({"answer": invalid})
    assert exc.value.errors()[0]["loc"] == ("answer", "authors", 0, "basis")

    external = QuestionPydantic(
        question_name="study",
        question_text="Read a study.",
        pydantic_model_schema={"$ref": "urn:unavailable"},
    )
    with pytest.raises(ValidationError, match="Unresolvable schema reference"):
        external.response_model.model_validate({"answer": VALID})


def test_malformed_schema_rejected_at_construction():
    from edsl.questions.exceptions import QuestionInitializationError

    with pytest.raises(
        QuestionInitializationError, match="Invalid Pydantic JSON schema"
    ):
        QuestionPydantic(
            question_name="study",
            question_text="Read a study.",
            pydantic_model_schema={"type": "invalid"},
        )


def test_cli_answer_checks_on_saved_survey(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    path = tmp_path / "survey.ep"
    Survey([question()]).git.save(path, sync_coop=False)
    cases = [
        {"question": "study", "answer": VALID, "expected": "accept"},
        {
            "question": "study",
            "answer": dict(VALID, sample_size=-1),
            "expected": "reject",
        },
        {
            "question": "study",
            "answer": dict(VALID, authors=["Sam"]),
            "expected": "reject",
        },
    ]
    result = CliRunner().invoke(
        app,
        ["surveys", "check-answers", str(path), "--cases", "-"],
        input=json.dumps(cases),
    )
    assert result.exit_code == 0, result.output
    checks = json.loads(result.stdout)["data"]["checks"]
    assert [c["observed"] for c in checks] == ["accept", "reject", "reject"]


def test_recursive_model_round_trip(tmp_path):
    from jsonschema import Draft202012Validator

    class Tree(BaseModel):
        name: str
        children: list["Tree"]

    q = question(Tree)
    answer = {"name": "root", "children": [{"name": "leaf", "children": []}]}
    serialized = q.to_dict()
    assert "additionalProperties" not in serialized["pydantic_model_schema"]
    saved = QuestionPydantic.from_dict(serialized)
    path = tmp_path / "tree.ep"
    Survey([q]).git.save(path, sync_coop=False)
    loaded = Survey.git.load(path, sync_coop=False).get("study")
    for model in (q, saved, loaded):
        schema = model.response_model.model_json_schema()
        Draft202012Validator(schema).validate({"answer": answer})
        assert model._validate_answer({"answer": answer})["answer"] == answer
        with pytest.raises(ValidationError):
            model.response_model.model_validate(
                {"answer": {"name": "root", "children": [{}]}}
            )


@pytest.mark.parametrize("recursive", [False, True])
def test_explicit_root_policy_survives_construction_and_package_reload(
    tmp_path, recursive
):
    # A root restriction applies independently of the referenced definition.
    properties = {"name": {"type": "string"}}
    if recursive:
        properties["children"] = {"type": "array", "items": {"$ref": "#/$defs/Node"}}
    schema = {
        "$defs": {"Node": {"type": "object", "properties": properties}},
        "$ref": "#/$defs/Node",
        "additionalProperties": False,
    }
    original = QuestionPydantic(
        question_name="node",
        question_text="Describe the node.",
        pydantic_model_schema=schema,
    )
    path = tmp_path / "survey.ep"
    Survey([original]).git.save(path, sync_coop=False)
    loaded = Survey.git.load(path, sync_coop=False).get("node")
    for q in (original, QuestionPydantic.from_dict(original.to_dict()), loaded):
        assert q.get_response_schema() == schema
        assert q.to_dict()["pydantic_model_schema"] == schema
        wrapped = q.response_model.model_json_schema()["properties"]["answer"]
        assert wrapped["additionalProperties"] is False
        assert q._validate_answer({"answer": {}})["answer"] == {}
        with pytest.raises(ValidationError):
            q.response_model.model_validate({"answer": {"name": "Sam"}})


def test_omitted_additional_properties_stays_open_when_saved():
    schema = {"type": "object", "properties": {"name": {"type": "string"}}}
    q = QuestionPydantic(
        question_name="person", question_text="Who?", pydantic_model_schema=schema
    )
    answer = {"name": "Sam", "role": "Lead"}
    for model in (q, QuestionPydantic.from_dict(q.to_dict())):
        assert model.get_response_schema() == schema
        assert (
            model.response_model.model_json_schema()["properties"]["answer"] == schema
        )
        assert model._validate_answer({"answer": answer})["answer"] == answer
