import inspect

import pytest

from edsl import Question, QuestionCheckBox, Survey
from edsl.questions.exceptions import QuestionAnswerValidationError
from edsl.questions.question_base import QuestionBase
from edsl.questions.register_questions_meta import RegisterQuestionsMeta


@pytest.mark.parametrize(
    "kind",
    [name for name, cls in RegisterQuestionsMeta.question_types_to_classes().items()
     if "permissive" in inspect.signature(cls.__init__).parameters],
)
def test_permissive_constructor_setting_roundtrips(kind):
    strict = Question.example(kind)
    data = strict.to_dict()
    # Reading a legacy dictionary without the setting still constructs a strict question.
    assert not QuestionBase.from_dict({k: v for k, v in data.items() if k != "permissive"}).permissive
    permissive = QuestionBase.from_dict({**data, "permissive": True})
    assert permissive.permissive
    assert permissive.to_dict()["permissive"] is True
    assert QuestionBase.from_dict(permissive.to_dict()).permissive
    assert permissive != strict


def test_apply_text_function_preserves_permissive_setting():
    q = Question("multiple_choice", question_name="color", question_text="Color?",
                 question_options=["red", "blue"], permissive=True)
    transformed = q.apply_function(str.upper)
    assert transformed.question_text == "COLOR?"
    assert transformed.question_options == ["RED", "BLUE"]
    assert transformed.permissive is True


def test_saving_survey_edit_preserves_advisory_and_enforced_limits(tmp_path):
    def checkbox(name):
        return QuestionCheckBox(question_name=name, question_text="Pick two.",
                                question_options=["A", "B", "C"],
                                min_selections=2, max_selections=2, permissive=True)

    path = tmp_path / "original.ep"
    Survey([checkbox("sessions"), checkbox("wishlist")]).git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey["sessions"].response_model.model_validate({"answer": []}).answer == []

    survey["sessions"].permissive = False
    edited = tmp_path / "revised.ep"
    survey.git.save(edited, sync_coop=False)
    revised = Survey.git.load(edited, sync_coop=False)
    from click.testing import CliRunner
    from edsl.__main__ import app
    import json

    for command in ("questions", "show"):
        result = CliRunner().invoke(app, ["surveys", command, str(edited)])
        assert result.exit_code == 0, result.output
        summary = json.loads(result.output)["data"]["questions"]
        assert [(q["min_selections"], q["permissive"]) for q in summary] == [(2, False), (2, True)]
    assert "permissive" not in revised["sessions"].to_dict()
    assert revised["sessions"].response_model.model_validate({"answer": ["A", "B"]}).answer == ["A", "B"]
    for answer in ([], ["A", "B", "C"]):
        with pytest.raises(QuestionAnswerValidationError):
            revised["sessions"].response_model.model_validate({"answer": answer})
        assert revised["wishlist"].response_model.model_validate({"answer": answer}).answer == answer
