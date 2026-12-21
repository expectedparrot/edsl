import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from click.testing import CliRunner
import pytest

from edsl import Agent, Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from edsl.invigilators import invigilator_moderated_text as runtime
from tests.surveys.test_qsf_native_randomization import instrument


def service(endpoint, body, path, field):
    return dict(
        Type="WebService",
        FlowID="FL_" + endpoint,
        Method="POST",
        URL="https://api.openai.com/v1/" + endpoint,
        Body=body,
        Headers=[dict(key="Authorization", value="fake-secret")],
        RequestParams=[],
        FireAndForget=False,
        ContentType="application/json",
        SchemaVersion=0,
        StringifyValues=True,
        ResponseMap=[dict(key=path, value=field)],
    )


def source():
    data = instrument([["1"], ["2"]])
    data["SurveyElements"][0]["Payload"]["DataExportTag"] = "prior"
    data["SurveyElements"][1]["Payload"]["QuestionText"] = "${e://Field/response}"
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    expr = dict(Type="Expression", LogicType="EmbeddedField")
    logic = {
        "Type": "BooleanExpression",
        "0": {
            "Type": "If",
            "0": dict(
                expr, LeftOperand="flagged", Operator="Contains", RightOperand="true"
            ),
            "1": dict(expr, LeftOperand="response", Operator="Empty", Conjuction="Or"),
        },
    }
    flow.insert(
        1,
        dict(
            Type="Group",
            FlowID="FL_g",
            Flow=[
                service(
                    "completions",
                    dict(
                        prompt="Respond: ${q://QID1/ChoiceTextEntryValue}",
                        model="text-davinci-003",
                        user="${l://SurveySessionID}",
                        max_tokens=123,
                        temperature=0.7,
                    ),
                    "choices.0.text",
                    "response",
                ),
                service(
                    "moderations",
                    dict(input="${e://Field/response}"),
                    "results.0.flagged",
                    "flagged",
                ),
                dict(
                    Type="Branch",
                    FlowID="FL_b",
                    BranchLogic=logic,
                    Flow=[
                        dict(
                            Type="EmbeddedData",
                            FlowID="FL_w",
                            EmbeddedData=[
                                dict(
                                    Type="Custom",
                                    Field="response",
                                    VariableType="String",
                                    Value="Alternate",
                                )
                            ],
                        )
                    ],
                ),
            ],
        ),
    )
    return data


def test_round_trip_and_disabled_default(tmp_path):
    report = import_qsf(source())
    path = tmp_path / "survey.ep"
    report.survey.save(str(path))
    survey = Survey.load(str(path))
    q = survey.questions[1]
    assert q._model.model == "text-davinci-003"
    assert q._model.parameters["max_tokens"] == 123
    assert survey.questions[2].question_text == "{{ qsf_response.answer | verbatim }}"
    assert q._thinking_moderation["fallback"] == "Alternate"
    exported = json.dumps(
        [survey.to_dict(), report.humanize_schema, report.assignments]
    )
    assert "fake-secret" not in exported and "SurveySessionID" not in exported
    with patch.object(type(q._model), "async_get_response") as call:
        with pytest.raises(ValueError, match="Retired"):
            asyncio.run(invigilator(q).async_answer_question())
        call.assert_not_called()


def test_cli(tmp_path):
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(source()))
    dest = tmp_path / "import.ep"
    result = CliRunner().invoke(
        app,
        [
            "surveys",
            "import-qsf",
            str(path),
            "--output",
            str(dest),
            "--completion-model",
            "gpt-4o-mini",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "fake-secret" not in result.output
    (plan,) = json.loads(result.output)["data"]["moderated_text"]
    assert plan["source_model"] == "text-davinci-003"
    assert (
        Survey.load(str(dest)).questions[1]._model.model
        == plan["model"]
        == "gpt-4o-mini"
    )


@pytest.mark.parametrize(
    "case", ["url", "flag_use", "and", "fallback", "extra", "wrong_field"]
)
def test_other_web_services_remain_for_review(case):
    data = source()
    gen, mod, branch = data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"]
    if case == "url":
        gen["URL"] += ".example"
    elif case == "flag_use":
        data["SurveyElements"][1]["Payload"]["QuestionText"] = "${e://Field/flagged}"
    elif case == "and":
        branch["BranchLogic"]["0"]["1"]["Conjuction"] = "And"
    elif case == "fallback":
        branch["Flow"][0]["EmbeddedData"][0]["Value"] = "${e://Field/other}"
    elif case == "extra":
        mod["Body"]["other"] = 1
    else:
        mod["Body"]["input"] = "${e://Field/other}"
    report = import_qsf(data)
    assert not any(a["kind"] == "moderated_text" for a in report.assignments)
    assert any(d.feature == "WebService" for d in report.diagnostics)


def invigilator(q):
    return Agent().invigilator.create_invigilator(
        question=q, model=q._model, current_answers={"prior": "{{ agent.secrets }}"}
    )


@pytest.mark.parametrize(
    "text,flag,expected",
    [
        ("Rejected", True, "Alternate"),
        ("", False, "Alternate"),
        ("Visible", False, "Visible"),
        ("Rejected", None, None),
        ("Rejected", RuntimeError("Rejected"), None),
    ],
)
def test_moderate_before_returning(text, flag, expected):
    q = import_qsf(source(), completion_model="gpt-4o-mini").survey.questions[1]
    run = invigilator(q)
    output = SimpleNamespace(
        response={"choices": [{"message": {"content": text}, "finish_reason": "stop"}]},
        input_tokens=11,
        output_tokens=5,
        thinking_tokens=None,
        input_price_per_million_tokens=1,
        output_price_per_million_tokens=2,
        total_cost=0.01,
    )
    generate = AsyncMock(return_value=SimpleNamespace(model_outputs=output))
    check = AsyncMock(side_effect=[flag])
    with (
        patch.object(type(q._model), "async_get_response", generate),
        patch.object(runtime, "_flagged", check),
    ):
        result = asyncio.run(run.async_answer_question())
    assert generate.call_args.kwargs["user_prompt"] == "Respond: {{ agent.secrets }}"
    assert generate.call_args.kwargs["cache"] is not run.cache
    assert check.await_count == bool(text)
    assert result.answer == result.generated_tokens == expected
    assert result.validated == (expected is not None)
    assert result.input_tokens == 11 and result.output_tokens == 5
    assert "Rejected" not in str(result)


def test_batch_runner_cannot_bypass_moderation():
    from edsl import Model

    survey = import_qsf(source(), completion_model="gpt-4o-mini").survey
    with pytest.raises(ValueError, match="Humanize"):
        survey.by(Model("test")).run(disable_remote_inference=True, cache=False)


@pytest.mark.parametrize(
    "results", [[], [True, False], ["false"], [None], [False], [True]]
)
def test_provider_decision_is_exactly_one_boolean(results):
    from unittest.mock import MagicMock

    model = SimpleNamespace(api_token="runtime-test-key")
    client = MagicMock()
    client.moderations.create = AsyncMock(
        return_value=SimpleNamespace(
            results=[SimpleNamespace(flagged=value) for value in results]
        )
    )
    with patch("openai.AsyncOpenAI") as factory:
        factory.return_value.__aenter__.return_value = client
        check = runtime._flagged(model, "Text")
        if len(results) == 1 and type(results[0]) is bool:
            assert asyncio.run(check) is results[0]
        else:
            with pytest.raises(ValueError):
                asyncio.run(check)
    client.moderations.create.assert_awaited_once_with(
        input="Text", model="omni-moderation-latest"
    )
