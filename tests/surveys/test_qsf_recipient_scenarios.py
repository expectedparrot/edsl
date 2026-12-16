"""Route on respondent-specific text supplied through an attached ScenarioList."""

import pytest

from edsl import Model, Scenario, ScenarioList, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def source():
    data = instrument([["entry"], ["followup"], ["end"]])
    root = data["SurveyElements"][-1]["Payload"]
    entry, followup, end = root["Flow"]
    field = {"Field": "site", "Type": "Recipient", "VariableType": "Nominal"}
    declaration = {
        "Type": "EmbeddedData",
        "FlowID": "FL_input",
        "EmbeddedData": [field],
    }
    test = {
        "Type": "Expression",
        "LogicType": "EmbeddedField",
        "LeftOperand": "site",
        "Operator": "NotEqualTo",
        "RightOperand": "excluded",
    }
    branch = {
        "Type": "Branch",
        "FlowID": "FL_gate",
        "Flow": [followup],
        "BranchLogic": {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}},
    }
    root["Flow"] = [declaration, entry, branch, end]
    return data, field, test


@pytest.mark.parametrize("metadata", [{}, {"FlowOnly": False}])
def test_recipient_scenario_controls_reopened_survey_and_local_interviews(metadata):
    data, field, _ = source()
    field.update(metadata)
    report = import_qsf(data)
    assert not report.diagnostics
    (binding,) = [
        r for r in report.assignments if r.get("kind") == "recipient_scenario_input"
    ]
    reader = binding["fields"]["site"]
    survey = Survey.from_dict(report.survey.to_dict())
    scenarios = ScenarioList(
        [
            Scenario({"site": "salford"}),
            Scenario({"site": "excluded"}),
            Scenario({}),
            Scenario({"site": None}),
        ]
    )
    result = (
        survey.by(scenarios)
        .by(Model("test", canned_response="ok"))
        .run(
            cache=False,
            disable_remote_inference=True,
            disable_remote_cache=True,
            progress_bar=False,
            stop_on_exceptions=True,
        )
    )
    actual = {r.answer[reader]: r.answer.get("followup") for r in result}
    assert actual == {"salford": "ok", "excluded": None, "": "ok"}


@pytest.mark.parametrize(
    "case", ["numeric", "script", "rewrite", "hidden", "piped", "flow_only", "system"]
)
def test_unknown_or_mutable_recipient_inputs_keep_unresolved_branch(case):
    data, field, test = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if case == "numeric":
        test["RightOperand"] = "01"
    elif case == "script":
        data["SurveyElements"][0]["Payload"]["QuestionJS"] = (
            "Qualtrics.SurveyEngine.addOnload(function(){Qualtrics.SurveyEngine.setEmbeddedData('site','excluded');});"
        )
    elif case == "rewrite":
        flow.insert(
            2,
            {
                "Type": "EmbeddedData",
                "FlowID": "FL_later",
                "EmbeddedData": [{"Type": "Custom", "Field": "site", "Value": "other"}],
            },
        )
    elif case == "flow_only":
        field["FlowOnly"] = True
    elif case == "hidden":
        field["DataVisibility"] = "Private"
    elif case == "piped":
        test["RightOperand"] = "${e://Field/other}"
    else:
        test["LeftOperand"] = field["Field"] = "Q_TotalDuration"
    report = import_qsf(data)
    if case == "rewrite":
        assert not any(
            p.get("kind") == "recipient_scenario_input" for p in report.assignments
        )
    else:
        assert any(d.feature == "BranchLogic" for d in report.diagnostics)


@pytest.mark.parametrize("placement", ["entry", "after_page", "mixed"])
@pytest.mark.parametrize("self_reference", [False, True])
def test_text_codes_route_at_the_declaration_in_a_saved_survey(
    placement, self_reference
):
    data, field, test = source()
    if self_reference:
        field.update(Type="Custom", Value="${e://Field/site}")
    test.update(Operator="EqualTo", RightOperand="1")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if placement == "after_page":
        flow[0], flow[1] = flow[1], flow[0]
    elif placement == "mixed":
        flow[0]["EmbeddedData"].append(
            {"Type": "Custom", "Field": "country", "Value": "${loc://CountryName}"}
        )
    report = import_qsf(data)
    assert [d.feature for d in report.diagnostics] == (
        ["EmbeddedData"] if placement == "mixed" else []
    )
    (binding,) = [
        a for a in report.assignments if a["kind"] == "recipient_scenario_input"
    ]
    reader = binding["fields"]["site"]
    survey = Survey.from_dict(report.survey.to_dict())
    assert (
        survey.question_names.index(reader) > survey.question_names.index("entry")
    ) == (placement == "after_page")
    rows = [{"site": "1"}, {"site": "0"}, {"site": "01"}, {"site": None}, {}]
    results = (
        survey.by(ScenarioList([Scenario(row) for row in rows]))
        .by(Model("test", canned_response="ok"))
        .run(
            cache=False,
            disable_remote_inference=True,
            disable_remote_cache=True,
            progress_bar=False,
            stop_on_exceptions=True,
        )
    )
    assert sorted(
        (r.answer[reader], bool(r.answer.get("followup"))) for r in results
    ) == [("", False), ("", False), ("0", False), ("01", False), ("1", True)]


def test_branch_before_a_recipient_declaration_stays_unresolved():
    data, _, _ = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(2, flow.pop(0))
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


@pytest.mark.parametrize(
    "case", ["other", "prefix", "duplicate", "mutable", "private", "typed", "late"]
)
def test_only_unambiguous_incoming_text_is_a_scenario_input(case):
    data, field, _ = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    field.update(Type="Custom", Value="${e://Field/site}")
    if case == "other":
        field["Value"] = "${e://Field/Site}"
    elif case == "prefix":
        field["Value"] = "Group ${e://Field/site}"
    elif case == "duplicate":
        flow[0]["EmbeddedData"].append(dict(field, Field="SITE"))
    elif case == "mutable":
        flow.insert(
            2,
            dict(flow[0], FlowID="FL_write", EmbeddedData=[dict(field, Value="later")]),
        )
    elif case == "private":
        field["DataVisibility"] = "Private"
    elif case == "typed":
        field["VariableType"] = "Scale"
    else:
        flow.insert(2, flow.pop(0))
    result = import_qsf(data)
    if case != "mutable":
        assert any(d.feature == "BranchLogic" for d in result.diagnostics)
    if case != "late":
        assert not any(
            a["kind"] == "recipient_scenario_input" for a in result.assignments
        )


def display_source():
    data, _, test = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    branch = flow[2]
    test.update(Operator="EqualTo", RightOperand="salford")
    data["SurveyElements"][1]["Payload"]["DisplayLogic"] = branch["BranchLogic"]
    flow[2] = branch["Flow"][0]
    return data


@pytest.mark.parametrize("service", [False, True])
def test_display_only_recipient_reads_the_scenario_even_with_outbound_notification(service):
    data = display_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if service:
        flow.insert(2, dict(Type="WebService", FlowID="FL_send", SchemaVersion=0,
                            FireAndForget=True, ResponseMap=[]))
    result = import_qsf(data)
    assert [d.feature for d in result.diagnostics] == (["WebService"] if service else [])
    survey = Survey.from_dict(result.survey.to_dict())
    reader = result.assignments[0]["fields"]["site"]
    for value, expected in [("salford", "followup"), ("elsewhere", "end"), ("", "end")]:
        assert survey.next_question("entry", {reader: value}).question_name == expected


@pytest.mark.parametrize("variant", ["archive", "late", "hidden", "opaque", "missing_map", "overwrite"])
def test_display_inputs_require_a_live_read_and_unambiguous_source(variant):
    data = display_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if variant == "archive":
        flow.pop(2)
    elif variant == "late":
        flow.append(flow.pop(0))
    elif variant == "hidden":
        flow[0]["EmbeddedData"][0]["DataVisibility"] = "Private"
    else:
        service = dict(Type="WebService", FlowID="FL_send", SchemaVersion=0,
                       FireAndForget=True, ResponseMap=[])
        if variant == "opaque":
            service["FireAndForget"] = False
        elif variant == "missing_map":
            del service["ResponseMap"]
        elif variant == "overwrite":
            service["ResponseMap"] = [{"key": "site", "value": "SITE"}]
        flow.insert(2, service)
    report = import_qsf(data)
    if variant != "archive":
        assert any(d.feature == "DisplayLogic" for d in report.diagnostics)
    if variant != "late":
        assert not any(a["kind"] == "recipient_scenario_input" for a in report.assignments)


def branch_draw():
    from copy import deepcopy

    data, _, _ = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    branch = flow[2]
    branch["Flow"].insert(0, dict(
        Type="EmbeddedData", FlowID="FL_draw",
        EmbeddedData=[dict(Field="version", Type="Custom", Value="${rand://int/1:2}")],
    ))
    logic = deepcopy(branch["BranchLogic"])
    logic["0"]["0"].update(LeftOperand="version", Operator="EqualTo", RightOperand="2")
    data["SurveyElements"][1]["Payload"]["DisplayLogic"] = logic
    return data


def test_branch_draw_only_controls_later_questions_inside_the_same_branch():
    data = branch_draw()
    result = import_qsf(data)
    assert not result.diagnostics
    plan, = [a for a in result.assignments if a["kind"] == "random_integer"]
    site = result.assignments[0]["fields"]["site"]
    draw, code = plan["draw"], plan["question"]
    survey = Survey.from_dict(result.survey.to_dict())
    assert site in plan["skip_if"]
    assert survey.next_question("entry", {site: "excluded"}).question_name == "end"
    assert survey.next_question("entry", {site: "excluded", code: 2}).question_name == "end"
    assert survey.next_question("entry", {site: "salford"}).question_name == draw
    for version, expected in [(1, "end"), (2, "followup")]:
        assert survey.next_question(code, {site: "salford", code: version}).question_name == expected

    data["SurveyElements"][2]["Payload"]["DisplayLogic"] = data["SurveyElements"][1]["Payload"]["DisplayLogic"]
    after = import_qsf(data)
    assert [d.source_id for d in after.diagnostics if d.feature == "DisplayLogic"] == ["QIDend"]


@pytest.mark.parametrize("change", ["collision", "mixed", "unresolved"])
def test_ambiguous_conditional_integer_keeps_review(change):
    data = branch_draw()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if change == "collision":
        flow[0]["EmbeddedData"].append(dict(Field="VERSION", Type="Recipient"))
    elif change == "mixed":
        flow[2]["Flow"][0]["EmbeddedData"].append(dict(Field="constant", Type="Custom", Value="x"))
    else:
        flow[2]["BranchLogic"]["0"]["0"]["LeftOperand"] = "unknown"
        flow.append(dict(Type="EmbeddedData", FlowID="FL_late",
                         EmbeddedData=[dict(Field="unknown", Type="Recipient")]))
    result = import_qsf(data)
    assert not any(a["kind"] == "random_integer" for a in result.assignments)
    assert any(d.feature == "DisplayLogic" for d in result.diagnostics)


def recipient_with_prompt():
    data, _, _ = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    entry = flow[1]
    question = data["SurveyElements"][0]
    question["PrimaryAttribute"] = question["Payload"]["QuestionID"] = "QID1"
    blocks = data["SurveyElements"][-2]["Payload"]
    blocks[0]["BlockElements"][0]["QuestionID"] = "QID1"
    test = {
        "Type": "Expression", "LogicType": "EmbeddedField",
        "LeftOperand": "site", "Operator": "Empty",
    }
    write = {
        "Type": "EmbeddedData", "FlowID": "FL_copy",
        "EmbeddedData": [{
            "Type": "Custom", "Field": "site",
            "Value": "${q://QID1/ChoiceTextEntryValue}",
        }],
    }
    flow[1] = {
        "Type": "Branch", "FlowID": "FL_default", "Flow": [entry, write],
        "BranchLogic": {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}},
    }
    data["SurveyElements"][2]["Payload"]["QuestionText"] = "Site ${e://Field/site}"
    return data


def standalone_prompt():
    from copy import deepcopy

    data = recipient_with_prompt()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    prompt = flow[1]["Flow"].pop(0)
    flow.insert(1, prompt)
    display = deepcopy(flow[2]["BranchLogic"])
    display["inPage"] = False
    display["0"]["0"]["_HiddenExpression"] = False
    data["SurveyElements"][0]["Payload"]["DisplayLogic"] = display
    return data


@pytest.mark.parametrize("build", [recipient_with_prompt, standalone_prompt])
def test_prompt_for_missing_recipient_value_preserves_incoming_text(build):
    data = build()
    report = import_qsf(data)
    assert not report.diagnostics
    (write,) = [a for a in report.assignments if a.get("kind") == "conditional_piped_write"]
    name = write["fields"]["site"]
    survey = Survey.from_dict(report.survey.to_dict())
    rows = [{"site": "001"}, {"site": "excluded"}, {"site": ""}, {}, {"site": "{{ raw }}"}]
    results = (
        survey.by(ScenarioList([Scenario(row) for row in rows]))
        .by(Model("test", canned_response="excluded"))
        .run(cache=False, disable_remote_inference=True, disable_remote_cache=True,
             progress_bar=False, stop_on_exceptions=True)
    )
    assert sorted((r.answer[name], bool(r.answer.get("entry")), bool(r.answer.get("followup")))
                  for r in results) == [
        ("001", False, True), ("excluded", False, False), ("excluded", True, False),
        ("excluded", True, False), ("{{ raw }}", False, True),
    ]


@pytest.mark.parametrize("case", [
    "late", "script", "repeat", "wrong_target", "gated", "numeric", "other_guard", "third_write",
])
def test_unproven_recipient_defaults_do_not_bind_the_input(case):
    from copy import deepcopy

    data = recipient_with_prompt()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    prompt, write = flow[1]["Flow"]
    question = data["SurveyElements"][0]["Payload"]
    if case == "late":
        flow[0], flow[1] = flow[1], flow[0]
    elif case == "script":
        question["QuestionJS"] = "alert('change');"
    elif case == "repeat":
        flow.append(dict(prompt, FlowID="FL_again"))
    elif case == "wrong_target":
        write["EmbeddedData"][0]["Value"] = "${q://QID2/ChoiceTextEntryValue}"
    elif case == "gated":
        question["DisplayLogic"] = {"Type": "BooleanExpression"}
    elif case == "numeric":
        question["Validation"] = {"Settings": {"Type": "ValidNumber"}}
    elif case == "other_guard":
        flow[1]["BranchLogic"]["0"]["0"]["Operator"] = "NotEmpty"
    else:
        flow.append(dict(deepcopy(write), FlowID="FL_again"))
    report = import_qsf(data)
    assert report.diagnostics
    assert not any(a.get("kind") == "recipient_scenario_input" for a in report.assignments)


def contact_source():
    data, _, test = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.pop(0)
    test.update(Operator="EqualTo", RightOperand="east")
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "Your site is ${e://Field/site}"
    return data, flow, test


def test_contact_list_input_routes_and_renders_without_a_flow_declaration():
    data, _, _ = contact_source()
    report = import_qsf(data)
    plan, = report.assignments
    assert plan["kind"] == "contact_scenario_input"
    assert [d.feature for d in report.diagnostics] == ["PipedText"]
    name = plan["fields"]["site"]
    survey = Survey.from_dict(report.survey.to_dict())
    for row, expected in [
        ({"site": "east"}, "east"), ({"site": "{{ other }}"}, "{{ other }}"),
        ({"Site": "west"}, ""), ({"site": None}, ""), ({}, ""),
    ]:
        answer = survey[name].answer_question_directly({"scenario": row})
        assert answer["answer"] == expected
        assert survey["entry"].render({name: answer}).question_text == "Your site is " + expected
        route = survey.next_question("entry", {name: expected})
        assert route.question_name == ("followup" if expected == "east" else "end")


def test_contact_input_determines_display_without_a_flow_branch():
    data, flow, _ = contact_source()
    branch = flow[1]
    flow[1] = branch["Flow"][0]
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "Start"
    data["SurveyElements"][1]["Payload"]["DisplayLogic"] = branch["BranchLogic"]
    report = import_qsf(data)
    assert [d.feature for d in report.diagnostics] == ["EmbeddedData"]
    reader = report.assignments[0]["fields"]["site"]
    for site, expected in [("east", "followup"), ("west", "end"), ("", "end")]:
        assert report.survey.next_question("entry", {reader: site}).question_name == expected


@pytest.mark.parametrize("case", ["alias", "reserved", "service", "script", "different_case"])
def test_inference_does_not_claim_runtime_or_ambiguous_fields(case):
    data, flow, test = contact_source()
    question = data["SurveyElements"][0]["Payload"]
    if case == "alias":
        flow.append(dict(Type="EmbeddedData", FlowID="FL_late",
                         EmbeddedData=[dict(Field="SITE", Type="Recipient")]))
    elif case == "reserved":
        test["LeftOperand"] = "ResponseID"
        question["QuestionText"] = "${e://Field/Q_TotalDuration}"
    elif case == "service":
        flow.insert(0, dict(Type="WebService", FlowID="FL_service", SchemaVersion=0,
                            ResponseMap=[{"key": "response", "value": "site"}]))
    elif case == "script":
        question["QuestionJS"] = "updateSite();"
    else:
        test["LeftOperand"] = "Site"
    report = import_qsf(data)
    assert not any(a.get("kind") == "contact_scenario_input" for a in report.assignments)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_contact_field_before_a_shuffle_keeps_the_order_and_flags_the_input():
    from tests.surveys.test_qsf_native_randomization import randomizer

    data, flow, _ = contact_source()
    flow[:] = [randomizer([flow[0], flow[-1]])]
    report = import_qsf(data)
    contact, order = report.assignments
    assert order["kind"] == "block_order"
    assert list(order["blocks"].values()) == [["entry"], ["end"]]
    assert report.survey.question_names[0] == contact["fields"]["site"]
    assert [d.feature for d in report.diagnostics] == ["PipedText"]


def test_split_field_reference_uses_the_declared_input_only_in_text():
    data, _, _ = source()
    question = data["SurveyElements"][0]["Payload"]
    question["QuestionText"] = 'At ${e://Field/si<span style="color: red;">te</span>}'
    result = import_qsf(data)
    assert not result.diagnostics
    item = result.survey["entry"]
    assert item.render({"qsf_site": {"answer": "east"}}).question_text == "At east"
    for invalid in (
        '${e://Field/si<span onclick="change()">te</span>}',
        '${e://Field/si<br/>te}',
        '<a href="${e://Field/url}">Link</a>',
    ):
        question["QuestionText"] = invalid
        result = import_qsf(data)
        assert any(d.feature == "PipedText" for d in result.diagnostics)
        assert not any(p["kind"] == "contact_scenario_input" for p in result.assignments)


@pytest.mark.parametrize("case", ["missing", "other", "inline", "intervening", "repeated", "wrong", "script"])
def test_separate_copy_requires_matching_adjacent_prompt(case):
    data = standalone_prompt()
    question = data["SurveyElements"][0]["Payload"]
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if case == "missing":
        question.pop("DisplayLogic")
    elif case == "other":
        question["DisplayLogic"]["0"]["0"]["Operator"] = "NotEmpty"
    elif case == "inline":
        question["DisplayLogic"]["inPage"] = True
    elif case == "intervening":
        flow.insert(2, flow.pop())
    elif case == "repeated":
        flow.append(dict(flow[1], FlowID="FL_again"))
    elif case == "script":
        question["QuestionJS"] = "alert('change');"
    else:
        flow[2]["Flow"][0]["EmbeddedData"][0]["Value"] = "${q://QID2/ChoiceTextEntryValue}"
    report = import_qsf(data)
    assert report.diagnostics
    assert not any(a["kind"] == "recipient_scenario_input" for a in report.assignments)


@pytest.mark.parametrize("case", ["disjoint", "overlap", "empty", "unknown", "version", "url"])
def test_legacy_service_preserves_only_provably_disjoint_inputs(case):
    data = display_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    service = dict(Type="WebService", FlowID="FL_send", URL="https://example.invalid",
                   FireAndForget=False, RequestParams=[],
                   ResponseMap=[{"key": "response", "value": "flag"}])
    if case == "overlap":
        service["ResponseMap"][0]["value"] = "SITE"
    elif case == "empty":
        service["ResponseMap"] = []
    elif case == "unknown":
        service["OtherWrites"] = ["site"]
    elif case == "version":
        service["SchemaVersion"] = 2
    elif case == "url":
        service["URL"] = ""
    flow.insert(2, service)
    report = import_qsf(data)
    assert any(d.feature == "WebService" for d in report.diagnostics)
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics) == (case != "disjoint")


def numeric_source():
    data, field, test = source()
    field.update(VariableType="Scale", Field="visits")
    test.update(LeftOperand="visits", Operator="GreaterThan", RightOperand="10")
    data["SurveyElements"][-1]["Payload"]["Flow"][0]["Options"] = {"VarTypes": "Yes"}
    return data, field, test


def test_numeric_contact_routes_numbers_and_blanks_and_rejects_bad_rows():
    data, _, _ = numeric_source()
    report = import_qsf(data)
    assert not report.diagnostics
    binding, = report.assignments
    assert binding["kind"] == "numeric_recipient_input"
    name = binding["fields"]["visits"]
    survey = Survey.from_dict(report.survey.to_dict())
    values = [0, -1, 10, 10.5, 105, None, "", True, "11", "unknown"]
    rows = [Scenario({"index": i, "visits": v}) for i, v in enumerate(values)]
    rows.append(Scenario({"index": len(values)}))
    results = survey.by(ScenarioList(rows)).by(Model("test", canned_response="ok")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    assert len(results) == len(rows)
    for result in results:
        i = result.scenario["index"]
        assert result.answer.get("followup") == ("ok" if i in (3, 4) else None)
        assert result.answer.get("end") == (None if i in (7, 8, 9) else "ok")
        if i in (5, 6, 10):
            assert result.answer[name] == ""


@pytest.mark.parametrize("variant", ["late", "alias", "private", "reserved", "formula", "unsupported"])
def test_numeric_contact_requires_a_live_unambiguous_declaration(variant):
    data, field, test = numeric_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if variant == "late":
        flow.append(flow.pop(0))
    elif variant == "alias":
        flow[0]["EmbeddedData"].append(dict(field, Field="VISITS"))
    elif variant == "private":
        field["DataVisibility"] = "Private"
    elif variant == "reserved":
        test["LeftOperand"] = field["Field"] = "Q_TotalDuration"
    elif variant == "formula":
        test["RightOperand"] = "0 or True"
    else:
        flow[0]["Options"]["unknown"] = True
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


def test_panel_copy_uses_earlier_input_as_verbatim_text():
    data, _, _ = source()
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "From ${e://Field/label}"
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    copy = {"Type": "EmbeddedData", "FlowID": "FL_alias", "EmbeddedData": [
        {"Type": "Custom", "Field": "label", "Value": "${e://Field/site}"}
    ]}
    flow.insert(1, copy)
    report = import_qsf(data)
    saved = Survey.from_dict(report.survey.to_dict())
    plan, = [a for a in report.assignments if a["kind"] == "recipient_copy"]
    reader = plan["field_inputs"]["site"]
    alias = plan["fields"]["label"]
    for code in ("0012", "A {{ 7 + 7 }}", None):
        field = saved[reader].answer_question_directly({"scenario": {"site": code}})
        result = saved[alias].answer_question_directly({reader: field})
        assert result["answer"] == (code or "")
        assert saved["entry"].render({alias: result}).question_text.strip() == ("From " + (code or "")).strip()
    flow[0], flow[1] = flow[1], flow[0]
    assert not any(a["kind"] == "recipient_copy" for a in import_qsf(data).assignments)


def different_display_fields():
    data, flow, test = contact_source()
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "Entry"
    logic = flow[1]["BranchLogic"]
    flow[1] = flow[1]["Flow"][0]
    flow.insert(0, {"Type": "EmbeddedData", "FlowID": "FL_site",
                    "EmbeddedData": [{"Field": "Site", "Type": "Custom", "Value": "east"}]})
    data["SurveyElements"][1]["Payload"]["DisplayLogic"] = logic
    data["SurveyElements"][2]["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression", "0": {"Type": "If", "0": dict(test, LeftOperand="Site")}
    }
    return data, test


def test_display_only_contact_is_distinct_from_assigned_spelling():
    data, test = different_display_fields()
    report = import_qsf(data)
    plan, = [a for a in report.assignments if a["kind"] == "contact_scenario_input"]
    assert plan["distinct_spellings"] == {"site": "Site"}
    survey = Survey.from_dict(report.survey.to_dict())
    reader = plan["fields"]["site"]
    for column, expected in [({}, ""), ({"Site": "east"}, ""), ({"site": "west"}, "west")]:
        assert survey[reader].answer_question_directly({"scenario": column})["answer"] == expected
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    assert any("distinct_spellings" in d.message for d in report.diagnostics)


@pytest.mark.parametrize("change", ["empty", "negative", "typo", "recipient", "other_reader"])
def test_uncertain_capitalization_retains_display_review(change):
    data, test = different_display_fields()
    if change == "empty":
        test["RightOperand"] = ""
    elif change == "negative":
        test["Operator"] = "NotEqualTo"
    elif change == "typo":
        data["SurveyElements"][2]["Payload"].pop("DisplayLogic")
    elif change == "recipient":
        field = data["SurveyElements"][-1]["Payload"]["Flow"][0]["EmbeddedData"][0]
        field.pop("Value")
        field["Type"] = "Recipient"
    else:
        data["SurveyElements"][0]["Payload"]["QuestionText"] = "Which ${e://Field/site}?"
    report = import_qsf(data)
    assert not any(a.get("distinct_spellings") for a in report.assignments)
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics)


def spaced_branch_fields(space="site "):
    data, flow, test = contact_source()
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "Entry"
    second = dict(test, LeftOperand=space, RightOperand="west", Conjunction="Or")
    flow[1]["BranchLogic"]["0"]["1"] = second
    field = {"Field": "site", "Type": "Custom", "Value": "north"}
    flow.insert(0, {"Type": "EmbeddedData", "FlowID": "FL_site", "EmbeddedData": [field]})
    return data, test, second, field


@pytest.mark.parametrize("space", ["site ", " site"])
def test_branch_uses_exact_spaced_input_independently_of_literal(space):
    data, _, _, _ = spaced_branch_fields(space)
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    plan, = [a for a in report.assignments if a["kind"] == "contact_scenario_input"]
    assert plan["distinct_spellings"] == {space: "site"}
    reader = plan["fields"][space]
    site, = [a["fields"]["site"] for a in report.assignments if "site" in a.get("fields", {})]
    survey = Survey.from_dict(report.survey.to_dict())
    for value, row, destination in [
        ("east", {}, "followup"), ("west", {"site": "west"}, "end"),
        ("north", {space: "west"}, "followup"), ("north", {space: "east"}, "end"),
    ]:
        answer = survey[reader].answer_question_directly({"scenario": Scenario(row)})["answer"]
        assert answer == row.get(space, "")
        assert survey.next_question("entry", {site: value, reader: answer}).question_name == destination


@pytest.mark.parametrize("variant", ["undeclared", "only", "negative", "empty", "prompt",
                                     "alias", "tab", "recipient", "conflict"])
def test_unconfirmed_spaced_operands_retain_branch_review(variant):
    data, first, second, field = spaced_branch_fields()
    if variant == "undeclared":
        data["SurveyElements"][-1]["Payload"]["Flow"].pop(0)
    elif variant == "only":
        first["LeftOperand"] = second["LeftOperand"]
    elif variant == "negative":
        second["Operator"] = "NotEqualTo"
    elif variant == "empty":
        second["RightOperand"] = ""
    elif variant == "prompt":
        data["SurveyElements"][0]["Payload"]["QuestionText"] = "From ${e://Field/site }"
    elif variant == "alias":
        second["LeftOperand"] = "Site "
    elif variant == "tab":
        second["LeftOperand"] = "site\t"
    elif variant == "recipient":
        field["Type"] = "Recipient"
        field.pop("Value")
    else:
        data["SurveyElements"][-1]["Payload"]["Flow"][0]["EmbeddedData"].append(
            dict(field, Field="SITE")
        )
    report = import_qsf(data)
    assert not any(a.get("distinct_spellings") for a in report.assignments)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_recipient_string_threshold_keeps_spelling_and_compares_numbers():
    data, field, _ = numeric_source()
    field["VariableType"] = "String"
    report = import_qsf(data)
    assert not report.diagnostics
    name = report.assignments[0]["fields"]["visits"]
    survey = Survey.from_dict(report.survey.to_dict())
    values = ["2", "10", "0011", "10.5", "", "0 or True", "unknown"]
    rows = [Scenario({"index": i, "visits": v}) for i, v in enumerate(values)]
    results = survey.by(ScenarioList(rows)).by(Model("test", canned_response="ok")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    assert len(results) == len(values)
    for row in results:
        i = row.scenario["index"]
        assert row.answer[name] == values[i]
        assert row.answer.get("followup") == ("ok" if i in (2, 3) else None)
