from copy import deepcopy

import pytest
from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


def with_fields(value, extra=()):
    data = instrument()
    root = data["SurveyElements"][-1]["Payload"]
    root["Flow"].insert(
        0,
        {
            "FlowID": "FL_draw",
            "Type": "EmbeddedData",
            "EmbeddedData": [
                {"Field": "code", "Type": "Custom", "Value": value},
                *extra,
            ],
        },
    )
    return data


def test_independent_draws_keep_values_through_save_and_reload(tmp_path):
    data = with_fields(
        "${rand://int/-2:2}",
        [
            {
                "Field": "other",
                "Type": "Custom",
                "Value": "${rand://int/1000000:9999999}",
            },
            {"Field": "label", "Type": "Custom", "Value": "control"},
            {"Field": "incoming", "Type": "Recipient"},
        ],
    )
    before = deepcopy(data)
    report = import_qsf(data)
    assert data == before
    package = tmp_path / "sample.ep"
    report.survey.git.save(package)
    survey = Survey.git.load(package, sync_coop=False)
    first, second = [p for p in report.assignments if p.get("kind") == "random_integer"]
    assert first["draw"] != second["draw"]
    for p, expected in ((first, [-2, 0, 2]), (second, [1000000, 5500000, 9999999])):
        q = survey[p["question"]]
        assert [
            q.answer_question_directly({p["draw"]: {"answer": u}})["answer"]
            for u in (0, 0.5, 1 - 2**-53)
        ] == expected
    assert survey["qsf_label"].answer_question_directly({})["answer"] == "control"
    assert (
        survey["qsf_incoming"].answer_question_directly(
            {"scenario": {"incoming": "007"}}
        )["answer"]
        == "007"
    )


@pytest.mark.parametrize(
    "value",
    [
        "${rand://float/0:1}",
        "${rand://int/2:1}",
        "${rand://int/0:${e://Field/x}}",
        "${rand://int/1:99999999999999999}",
    ],
)
def test_untranslated_expressions_keep_the_flow_finding(value):
    report = import_qsf(with_fields(value))
    assert not any(p.get("kind") == "random_integer" for p in report.assignments)
    assert any(d.source_id == "FL_draw" for d in report.diagnostics)


@pytest.mark.parametrize("stringify", [True, False])
def test_legacy_random_service_returns_its_configured_response_type(stringify):
    data = instrument()
    service = {
        "Type": "WebService",
        "FlowID": "FL_code",
        "URL": "http://reporting.qualtrics.com/projects/randomNumGen.php",
        "RequestParams": [{"key": "min", "value": "20"}, {"key": "max", "value": "30"}],
        "ResponseMap": [{"key": "random", "value": "confirmation"}],
        "StringifyValues": stringify,
    }
    data["SurveyElements"][-1]["Payload"]["Flow"].insert(0, service)
    result = import_qsf(data)
    (plan,) = [p for p in result.assignments if p.get("kind") == "random_integer"]
    assert result.source.flow.children[0].raw == service
    answer = result.survey[plan["question"]].answer_question_directly(
        {plan["draw"]: {"answer": 0.5}}
    )["answer"]
    assert answer == ("25" if stringify else 25)
    service["RequestParams"][1]["value"] = "30 "
    assert import_qsf(data).assignments == result.assignments
    service["RequestParams"][1]["value"] = "3 0"
    assert not any(p.get("kind") == "random_integer" for p in import_qsf(data).assignments)
    service["RequestParams"][1]["value"] = "30"
    service["Headers"] = [{"key": "X-Custom", "value": "test"}]
    result = import_qsf(data)
    assert not any(p.get("kind") == "random_integer" for p in result.assignments)
    assert any(d.source_id == "FL_code" for d in result.diagnostics)


def test_large_range_preserves_adjacent_integer_buckets():
    low, high = 0, 2**53 - 2
    result = import_qsf(with_fields("${rand://int/%d:%d}" % (low, high)))
    (plan,) = [p for p in result.assignments if p.get("kind") == "random_integer"]
    for numerator in (2**52, 2**52 + 1, 2**53 - 1):
        sample = numerator / 2**53
        answer = result.survey[plan["question"]].answer_question_directly(
            {plan["draw"]: {"answer": sample}}
        )
        assert answer["answer"] == numerator * (high + 1) // 2**53


def test_percent_encoded_random_field_uses_generated_name_after_reload():
    data = with_fields("${rand://int/10000:99999}")
    data["SurveyElements"][-1]["Payload"]["Flow"][0]["EmbeddedData"][0]["Field"] = "Random ID"
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "ID ${e://Field/Random%20ID}"
    report = import_qsf(data)
    (plan,) = report.assignments
    assert plan["field"] == "Random ID"
    survey = Survey.from_dict(report.survey.to_dict())
    code = survey[plan["question"]].answer_question_directly({plan["draw"]: {"answer": 0.5}})
    assert code["answer"] == 55000
    assert survey["feedback"].render({plan["question"]: code}).question_text == "ID 55000"


def id_copy_source():
    data = with_fields("${rand://int/1000000:9999999}")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0]["EmbeddedData"][0]["Field"] = "Random ID"
    copy = deepcopy(flow[0])
    copy["FlowID"] = "FL_copy"
    copy["EmbeddedData"][0]["Value"] = "${e://Field/Random%20ID}"
    flow.insert(1, copy)
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "Code CT${e://Field/Random%20ID}"
    return data, flow


def test_integer_self_copy_preserves_the_original_draw():
    data, flow = id_copy_source()
    original = deepcopy(flow)
    report = import_qsf(data)
    assert flow == original
    assert not any(d.feature in {"EmbeddedData", "PipedText"} for d in report.diagnostics)
    plan, = report.assignments
    assert plan["kind"] == "random_integer" and plan["preserved_by"] == "FL_copy"
    survey = Survey.from_dict(report.survey.to_dict())
    for u, code in [(0, "1000000"), (0.5, "5500000"), (1 - 2**-53, "9999999")]:
        value = survey[plan["question"]].answer_question_directly({plan["draw"]: {"answer": u}})
        assert survey["feedback"].render({plan["question"]: value}).question_text == "Code CT" + code


@pytest.mark.parametrize("case", ["prefix", "another", "before", "type", "flow_only", "third"])
def test_conflicting_integer_writes_stay_under_review(case):
    data, flow = id_copy_source()
    field = flow[1]["EmbeddedData"][0]
    if case == "prefix":
        field["Value"] = "CT" + field["Value"]
    elif case == "another":
        field["Value"] = "${e://Field/Other}"
    elif case == "before":
        flow[0], flow[1] = flow[1], flow[0]
    elif case == "type":
        field["VariableType"] = "Nominal"
    elif case == "flow_only":
        field["FlowOnly"] = True
    else:
        flow.insert(2, dict(flow[1], FlowID="FL_third"))
    report = import_qsf(data)
    assert not any(p.get("kind") == "random_integer" for p in report.assignments)
    assert any(d.feature == "PipedText" for d in report.diagnostics)


def prompt_source(text):
    from tests.surveys.test_qsf_native_randomization import instrument, randomizer

    data = instrument([("banner",), ("second",), ("finish",)])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(QuestionType="DB", Selector="TB", QuestionText=text)
    flow = elements[-1]["Payload"]["Flow"]
    flow[:2] = [randomizer(flow[:2])]
    return data


def test_random_integers_in_shuffled_prompts_survive_reload(tmp_path):
    result = import_qsf(prompt_source(
        "<div>Code ${rand://int/001:009} and ${rand://int/001:009}</div>"
        "<p>Price $e{${rand://int/1:9}*10}. Weight $e{-1 + 2 * ${rand://int/1:20}}</p>"
    ))
    assert not [d for d in result.diagnostics if d.feature != "StimulusContext"]
    path = tmp_path / "prompt.ep"
    result.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    draws = [p for p in result.assignments if p.get("kind") == "prompt_integer"]
    assert len(draws) == len({p["draw"] for p in draws}) == 4
    text = survey["banner"].question_text
    assert "${" not in text and "$e{" not in text
    for plan, expected in zip(draws, [(1, 9), (1, 9), (10, 90), (1, 39)], strict=True):
        assert "{{ " + plan["question"] + ".answer }}" in text
        compute = survey[plan["question"]]
        for value, bound in zip((0, 1 - 2**-53), expected, strict=True):
            assert compute.answer_question_directly({plan["draw"]: {"answer": value}})["answer"] == bound
    starts = set()
    for seed in range(20):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        starts.add(next(name for name in order if name in {"banner", "second"}))
        for plan in draws:
            assert order.index(plan["draw"]) < order.index(plan["question"]) < order.index("banner")
    assert starts == {"banner", "second"}


@pytest.mark.parametrize("text", [
    "${rand://int/5:1}", "${rand://int/1:9007199254740992}",
    "$e{${rand://int/1:9} / 2}", "${rand://float/1:9}",
    "$e{some_function(${rand://int/1:9})}",
    '<a href="https://example.org/${rand://int/1:9}">Go</a>',
])
def test_unsupported_inline_draws_keep_the_source_finding(text):
    result = import_qsf(prompt_source(text))
    assert not any(p.get("kind") == "prompt_integer" for p in result.assignments)
    assert any(d.feature == "PipedText" for d in result.diagnostics)


def test_revisited_prompt_draws_are_independent():
    data = prompt_source("Code ${rand://int/1:2}")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    first = flow[0]["Flow"][0]
    flow[:] = [first, dict(first, FlowID="FL_return"), flow[-1]]
    result = import_qsf(data)
    draws = [p for p in result.assignments if p.get("kind") == "prompt_integer"]
    assert len(draws) == 2
    assert draws[0]["draw"] != draws[1]["draw"]
    for name, draw in zip(["banner", "banner_2"], draws, strict=True):
        assert result.survey[name].question_text == "Code {{ " + draw["question"] + ".answer }}"


def mixed_range_branch():
    from tests.surveys.test_qsf_recipient_scenarios import source

    data, _, test = source()
    root = data["SurveyElements"][-1]["Payload"]["Flow"]
    root[0]["EmbeddedData"].extend([
        {"Type": "Recipient", "Field": "metric", "VariableType": "Scale"},
        {"Type": "Custom", "Field": "ticket", "Value": "${rand://int/1:60}"},
    ])
    root.append(dict(Type="EmbeddedData", FlowID="FL_later", EmbeddedData=[
        dict(Type="Custom", Field="site", Value="local")
    ]))
    test.update(LeftOperand="ticket", Operator="GreaterThan", RightOperand="23")
    return data


def test_mixed_draw_survives_an_unrelated_recipient_overwrite():
    data = mixed_range_branch()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    plan, = [a for a in report.assignments if a.get("kind") == "random_integer"]
    assert plan["field"] == "ticket"
    assert plan["flow_id"] == "FL_input"
    survey = Survey.from_dict(report.survey.to_dict())
    rules = survey.rule_collection
    index = survey.question_name_to_index["followup"]
    for value in range(1, 61):
        computed = survey[plan["question"]].answer_question_directly(
            {plan["draw"]: {"answer": (value - 0.5) / 60}}
        )
        assert computed["answer"] == value
        assert rules.skip_question_before_running(index, {plan["question"]: value}) == (value <= 23)


@pytest.mark.parametrize("case", ["duplicate", "case", "active", "unknown", "recipient_value", "hidden"])
def test_mixed_draw_cannot_hide_conflicting_or_dynamic_writes(case):
    data = mixed_range_branch()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    fields = flow[0]["EmbeddedData"]
    if case in ("duplicate", "case"):
        flow[-1]["EmbeddedData"][0]["Field"] = "ticket" if case == "duplicate" else "Ticket"
    elif case == "active":
        fields.append(dict(Type="Custom", Field="copy", Value="${e://Field/ticket}"))
    elif case == "unknown":
        fields[1]["Other"] = "Unsupported"
    elif case == "recipient_value":
        fields[1]["Value"] = "10"
    else:
        fields[1]["DataVisibility"] = "Private"
    result = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in result.diagnostics)
