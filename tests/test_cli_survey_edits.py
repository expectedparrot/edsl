"""Edit real local packages through the same commands a coding agent runs."""

import json
import pytest

from click.testing import CliRunner

from edsl import QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.__main__ import app
from edsl.base.git_accessor import GitBackedInstanceAccessor


def invoke(*args, success=True):
    result = CliRunner().invoke(app, list(map(str, args)))
    assert (result.exit_code == 0) == success, result.output
    envelope = json.loads(result.output)
    assert envelope["status"] == ("ok" if success else "error")
    return envelope


def test_local_update_preserves_history_routing_and_memory(tmp_path, monkeypatch):
    path = tmp_path / "intake.ep"
    original = Survey.example().set_full_memory_mode()
    initial = original.git.save(path)["commit"]

    def reject_sync(*args, **kwargs):
        raise AssertionError("Local editing contacted Coop")

    monkeypatch.setattr(
        GitBackedInstanceAccessor, "_coop_pull_if_remote_updated", reject_sync
    )
    invoke("surveys", "update-question", path, "q0", "--question-text", "Enjoy school?")
    edited = Survey.git.load(path, sync_coop=False)
    assert edited.memory_plan.to_dict()["survey_question_texts"][0] == "Enjoy school?"
    assert edited.rule_collection.to_dict() == original.rule_collection.to_dict()
    assert (
        edited.questions[0].question_options == original.questions[0].question_options
    )
    assert Survey.git.load(path, ref=initial).questions[0] == original.questions[0]

    before = path.read_bytes()
    invoke(
        "surveys",
        "update-question",
        path,
        "q0",
        "--patch",
        '{"question_name":"other"}',
        success=False,
    )
    assert path.read_bytes() == before


def test_rename_distinguishes_references_and_literals(tmp_path):
    source = tmp_path / "source.ep"
    destination = tmp_path / "edited.ep"
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="method",
                question_text="Method?",
                question_options=["method", "other"],
            ),
            QuestionFreeText(
                question_name="detail",
                question_text="About {{ method.answer | lower }} and {{ scenario.method }}",
            ),
        ]
    )
    survey.add_skip_rule("detail", "{{ method.answer }} == 'method'")
    survey.git.save(source)
    before = source.read_bytes()
    invoke("surveys", "rename-question", source, "method", "mode", "-o", destination)
    edited = Survey.git.load(destination, sync_coop=False)
    assert edited.get("mode").question_options == ["method", "other"]
    assert (
        edited.get("detail").question_text
        == "About {{ mode.answer | lower }} and {{ scenario.method }}"
    )
    assert (
        edited.rule_collection.non_default_rules[0].expression
        == "{{ mode.answer }} == 'method'"
    )
    assert source.read_bytes() == before


def test_insert_group_and_check_both_respondent_paths(tmp_path):
    package = tmp_path / "survey.ep"
    settings = tmp_path / "browser.json"
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="channel",
                question_text="Where?",
                question_options=["Store", "Online"],
            ),
            QuestionFreeText(question_name="notes", question_text="Any notes?"),
        ]
    )
    survey.add_question_group("notes", "notes", "finish")
    survey.git.save(package)
    invoke(
        "surveys",
        "add-question",
        package,
        "--question-type",
        "free_text",
        "--question-name",
        "receipt",
        "--question-text",
        "Receipt number?",
        "--index",
        "1",
    )
    assert Survey.git.load(package, sync_coop=False).question_groups["finish"] == (2, 2)
    invoke(
        "surveys",
        "add-skip-rule",
        package,
        "--question",
        "receipt",
        "--expression",
        "{{ channel.answer }} == 'Online'",
    )
    invoke(
        "surveys",
        "set-groups",
        package,
        "--groups",
        json.dumps(
            {
                "start": ["channel"],
                "details": ["receipt", "receipt"],
                "finish": ["notes", "notes"],
            }
        ),
    )
    before = package.read_bytes()
    invalid = invoke(
        "surveys", "set-groups", package, "--groups",
        '{"valid":["channel"],"invalid":[]}', success=False,
    )
    assert "[only_question]" in invalid["error"]["message"]
    assert package.read_bytes() == before
    base = tmp_path / "original.json"
    base.write_text('{"questions":{"notes":{"optional":true}}}')
    invoke(
        "humanize",
        "schema",
        "create",
        "--survey",
        package,
        "--base-schema",
        base,
        "--presentation",
        "group",
        "--optional",
        "receipt",
        "--output",
        settings,
    )
    assert json.loads(settings.read_text())["questions"]["notes"] == {"optional": True}
    paths = {
        "store": [
            {"page": ["channel"], "answers": {"channel": "Store"}},
            {"page": ["receipt"]},
            {"page": ["notes"]},
        ],
        "online": [
            {"page": ["channel"], "answers": {"channel": "Online"}},
            {"page": ["notes"]},
        ],
    }
    result = invoke(
        "surveys",
        "check-paths",
        package,
        "--schema",
        settings,
        "--paths",
        json.dumps(paths),
    )
    assert result["data"]["passed_paths"] == ["store", "online"]
    paths["store"].pop(1)
    result = invoke(
        "surveys",
        "check-paths",
        package,
        "--schema",
        settings,
        "--paths",
        json.dumps(paths),
        success=False,
    )
    assert "store, page 2" in result["error"]["message"]


def test_compose_modules_preserves_boundaries_and_priors(tmp_path):
    from edsl.instructions import Instruction
    from edsl.surveys.base import EndOfSurvey

    def item(name):
        return QuestionFreeText(question_name=name, question_text=f"Describe {name}.")

    a = Survey(
        [
            Instruction(name="a_prompt", text="First module only."),
            item("consent"),
            item("details"),
        ]
    )
    b = Survey(
        [
            Instruction(name="b_prompt", text="Second module only."),
            item("used"),
            item("when"),
            item("why"),
        ]
    )
    a.add_stop_rule("consent", "{{ consent.answer }} == 'decline'")
    a.add_skip_rule("details", "{{ consent.answer }} == 'brief'")
    b.add_rule("used", "{{ used.answer }} == 'earlier'", "why")
    b.add_question_group("when", "why", "followups")
    b.add_targeted_memory("why", "used")
    path_a, path_b, dest = [
        tmp_path / name for name in ("first.ep", "second.ep", "both.ep")
    ]
    for survey, path in [(a, path_a), (b, path_b)]:
        survey.git.save(path, sync_coop=False)
    originals = [p.read_bytes() for p in (path_a, path_b)]
    response = invoke("surveys", "compose", path_a, path_b, "-o", dest)
    assert response["data"]["question_count"] == 5
    combined = Survey.git.load(dest, sync_coop=False)
    assert combined.question_names == a.question_names + b.question_names
    assert combined.questions == a.questions + b.questions
    assert combined.question_groups == {"followups": (3, 4)}
    assert (
        combined.next_question("consent", {"consent.answer": "decline"}) == EndOfSurvey
    )
    assert combined.next_question("consent", {"consent.answer": "brief"}).name == "used"
    assert combined.next_question("details", {}).name == "used"
    assert combined.next_question("used", {"used.answer": "earlier"}).name == "why"
    assert combined.memory_plan.to_dict()["data"] == {
        "why": {"prior_questions": ["used"]}
    }
    for name in combined.question_names:
        assert [i.name for i in combined._relevant_instructions_dict[name]] == [
            "a_prompt" if name in a.question_names else "b_prompt"
        ]
    assert originals == [p.read_bytes() for p in (path_a, path_b)]


def test_replace_refuses_a_linear_scale_for_a_shuffled_question(tmp_path):
    source = tmp_path / "survey.ep"
    Survey(
        [
            QuestionMultipleChoice(
                question_name="visit",
                question_text="How was it?",
                question_options=["Bad", "Good"],
            )
        ],
        questions_to_randomize=["visit"],
    ).git.save(source, sync_coop=False)
    scale = {"question_type": "linear_scale", "question_options": [1, 2, 3]}
    result = CliRunner().invoke(
        app,
        ["surveys", "replace-question", str(source), "visit",
         "--question-json", json.dumps(scale), "--output", str(tmp_path / "new.ep")],
    )
    assert result.exit_code != 0
    assert "can't be shuffled" in result.output
    assert not (tmp_path / "new.ep").exists()


def test_compose_name_collision_and_input_output_alias(tmp_path):
    source = tmp_path / "survey.ep"
    Survey.example().git.save(source, sync_coop=False)
    alias = tmp_path / "alias.ep"
    alias.symlink_to(source)
    content = source.read_bytes()
    collision = invoke(
        "surveys", "compose", source, alias, "-o", tmp_path / "new.ep", success=False
    )
    assert "rename-question" in collision["error"]["message"]
    assert not (tmp_path / "new.ep").exists()
    conflict = invoke("surveys", "compose", source, source, "-o", alias, success=False)
    assert conflict["error"]["code"] == "USAGE_ERROR"
    assert content == source.read_bytes()


def test_compose_retains_question_scoped_randomization_and_rejects_dual_sample_pools():
    import pytest

    from edsl.surveys.composition import compose_surveys

    def module(prefix):
        return Survey(
            [
                QuestionMultipleChoice(
                    question_name=prefix + suffix,
                    question_text="Pick one.",
                    question_options=["Yes", "No", "Other"],
                )
                for suffix in ("a", "b")
            ]
        )

    first, second = module("left"), module("right")
    second.questions_to_randomize = ["righta"]
    combined = compose_surveys(first, second)
    assert combined.questions_to_randomize == ["righta"]
    assert first.questions_to_randomize == []
    first = first.sample_questions(["lefta", "leftb"], 1)
    second = second.sample_questions(["righta", "rightb"], 1)
    assert (
        compose_surveys(module("plain"), second).question_sampling
        == second.question_sampling
    )
    with pytest.raises(ValueError, match="Both modules define question_sampling"):
        compose_surveys(first, second)


def test_replace_question_type_retains_names_routes_groups_and_memory(tmp_path):
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="rating",
                question_text="How reliable?",
                question_options=["1", "2", "3"],
            ),
            QuestionFreeText(question_name="why", question_text="Why?"),
        ]
    )
    survey.add_skip_rule("why", "{{ rating.answer }} == 3")
    survey.add_question_group("rating", "rating", "trip")
    survey.set_full_memory_mode()
    source, target = tmp_path / "source.ep", tmp_path / "revised.ep"
    survey.git.save(source, sync_coop=False)
    original = source.read_bytes()
    invoke(
        "surveys",
        "replace-question",
        source,
        "rating",
        "--question-json",
        '{"type":"linear_scale","options":[1,2,3]}',
        "-o",
        target,
    )
    invoke(
        "surveys",
        "replace-question",
        target,
        "why",
        "--question-json",
        '{"type":"interview","text":"Follow up","interview_guide":"Explain {{ rating.answer }}"}',
    )
    changed = Survey.git.load(target, sync_coop=False)
    assert changed.question_names == survey.question_names
    assert changed.get("rating").question_type == "linear_scale"
    assert changed.get("rating").question_text == "How reliable?"
    assert changed.get("rating").question_options == [1, 2, 3]
    assert changed.get("why").question_type == "interview"
    assert changed.get("why").interview_guide == "Explain {{ rating.answer }}"
    assert changed.rule_collection.to_dict() == survey.rule_collection.to_dict()
    assert changed.question_groups == survey.question_groups
    assert changed.memory_plan.to_dict()["survey_question_texts"] == [
        "How reliable?",
        "Follow up",
    ]
    assert source.read_bytes() == original
    previous = target.read_bytes()
    for definition in (
        '{"type":"free_text","name":"new_name"}',
        '{"type":"interview"}',
    ):
        invoke(
            "surveys",
            "replace-question",
            target,
            "why",
            "--question-json",
            definition,
            success=False,
        )
    assert target.read_bytes() == previous


def test_inline_radio_options_preserve_schema_and_validate_targets(tmp_path):
    from edsl import QuestionLinearScale

    package = tmp_path / "survey.ep"
    scale = QuestionLinearScale(question_name="recommend", question_text="Recommend?", question_options=list(range(11)))
    choice = QuestionMultipleChoice(question_name="reason", question_text="Main reason?", question_options=["A", "B"])
    note = QuestionFreeText(question_name="note", question_text="Any notes?")
    Survey([scale, choice, note]).git.save(package)
    css = tmp_path / "theme.css"
    css.write_text("body { color: navy }")
    saved = tmp_path / "web.json"
    args = ["humanize", "schema", "create", "--survey", package]
    flags = ["--inline-options", "reason", "--inline-options", "recommend"]
    invoke(*args, "--custom-css", css, *flags, "-o", saved)
    original = saved.read_bytes()
    schema = json.loads(original)
    style = schema["survey"]["custom_css"]
    assert style.startswith(css.read_text())
    assert all(f'data-question-name="{q}"' in style for q in ["reason", "recommend"])
    assert "note" not in style
    assert invoke(*args, "--base-schema", saved, *flags)["data"]["schema"] == schema

    for invalid in [["--inline-options", "missing"], ["--inline-options", "note"],
                    ["--inline-options", "reason", "--format", "reason=dropdown"]]:
        reply = invoke(*args, *invalid, "-o", saved, success=False)
        assert reply["error"]["code"] == "USAGE_ERROR"
        assert saved.read_bytes() == original


def test_append_humanize_styles_in_cascade_order(tmp_path):
    package = tmp_path / "survey.ep"
    Survey.example().git.save(package)
    approved = tmp_path / "approved.json"
    base = {
        "survey": {"custom_css": "p { color: navy }"},
        "questions": {"q0": {"optional": True}},
    }
    approved.write_text(json.dumps(base))
    first = tmp_path / "update.css"
    designer = "p { color: teal }"
    first.write_text(designer, encoding="utf-8-sig")
    second = tmp_path / "phone.css"
    second.write_text("@media(max-width:500px) { p { color: black } }")
    saved = tmp_path / "pilot.json"
    args = ("humanize", "schema", "create", "--survey", package, "--base-schema", approved)
    invoke(*args, "--append-css", first, "--append-css", second, "-o", saved)
    expected = "\n".join([base["survey"]["custom_css"], designer, second.read_text()])
    assert json.loads(saved.read_text()) == {**base, "survey": {"custom_css": expected}}
    assert json.loads(approved.read_text()) == base

    result = invoke(*args, "--custom-css", second, "--append-css", first)
    assert result["data"]["schema"]["survey"]["custom_css"] == second.read_text() + "\n" + designer

    second.write_bytes(b"\xff")
    before = saved.read_bytes()
    failed = invoke(*args, "--append-css", first, "--append-css", second, "-o", saved, success=False)
    assert failed["error"]["code"] == "VALIDATION_ERROR"
    assert saved.read_bytes() == before


def test_edit_interview_from_approved_guide(tmp_path):
    guide = tmp_path / "moderator.md"
    guide.write_bytes("## Départ\r\nAsk about {{ crossing.answer }}.\r\n".encode())
    original = tmp_path / "original.ep"
    revision = tmp_path / "review.ep"
    question_flags = [
        "--question-type",
        "interview",
        "--question-name",
        "debrief",
        "--question-text",
        "Describe the trip.",
        "--interview-guide-file",
        guide,
    ]
    invoke("surveys", "create", *question_flags, "--max-turns", "7", "-o", original)
    before = original.read_bytes()
    invoke(
        "surveys",
        "update-question",
        original,
        "debrief",
        "--interview-guide-file",
        guide,
        "--max-turns",
        "3",
        "--output",
        revision,
    )
    assert original.read_bytes() == before
    for path, turns in [(original, 7), (revision, 3)]:
        (q,) = invoke("surveys", "questions", path)["data"]["questions"]
        assert q["interview_guide"].encode() == guide.read_bytes()
        assert q["question_text"] == "Describe the trip."
        assert q["max_turns"] == turns

    second = tmp_path / "second.ep"
    invoke(
        "surveys",
        "create",
        "--question-type",
        "free_text",
        "--question-name",
        "crossing",
        "--question-text",
        "Which crossing?",
        "-o",
        second,
    )
    invoke("surveys", "add-question", second, *question_flags, "--max-turns", "2")
    stable = second.read_bytes()
    for name, flags in [
        ("debrief", ["--interview-guide-file", tmp_path / "missing.md"]),
        ("crossing", ["--max-turns", "2"]),
        ("debrief", ["--patch", '{"max_turns":8}', "--max-turns", "2"]),
    ]:
        response = invoke(
            "surveys", "update-question", second, name, *flags, success=False
        )
        assert response["error"]["code"] == "USAGE_ERROR"
        assert second.read_bytes() == stable


def test_rename_preserves_jinja_test_names(tmp_path):
    from jinja2 import Template

    text = (
        "{% if defined.answer is defined %}{{ defined.answer }}{% endif %}"
        "{{ defined.missing is not defined }}"
    )
    path = tmp_path / "survey.ep"
    Survey(
        [
            QuestionFreeText(question_name="defined", question_text="Which?"),
            QuestionFreeText(question_name="detail", question_text=text),
        ]
    ).git.save(path)
    invoke("surveys", "rename-question", path, "defined", "response")
    edited = Survey.git.load(path, sync_coop=False)
    assert (
        Template(edited.get("detail").question_text).render(response={"answer": "OK"})
        == "OKTrue"
    )


def test_rename_one_choice_preserves_independent_routes_and_pins(tmp_path):
    source = tmp_path / "pickup.ep"
    out = tmp_path / "spring.ep"
    survey = Survey([
        QuestionMultipleChoice(question_name=n, question_text=n,
                               question_options=["Counter", "Locker", "Porch"])
        for n in ("pickup", "returns", "follow")
    ], questions_to_randomize=["pickup", "returns"],
       options_to_pin={"pickup": ["Counter"], "returns": ["Locker"]})
    survey.add_skip_rule("follow", "{{ pickup.answer }} in ['Café', 'Counter'] and {{ returns.answer }} != 'Counter'")
    survey.git.save(source, sync_coop=False)
    original = source.read_bytes()
    receipt = invoke("surveys", "rename-option", source, "pickup", "Counter", "Staffed desk", "-o", out)
    change = receipt["data"]["option_rename"]
    assert change["updated_pin"] and len(change["updated_rules"]) == 1
    rule = change["updated_rules"][0]
    assert rule["expression"] == "{{ pickup.answer }} in ['Café', 'Staffed desk'] and {{ returns.answer }} != 'Counter'"
    reopened = Survey.git.load(out, sync_coop=False)
    assert reopened.options_to_pin == {"pickup": ["Staffed desk"], "returns": ["Locker"]}
    assert reopened.questions_to_randomize == ["pickup", "returns"]
    assert reopened.get("pickup").question_options == ["Staffed desk", "Locker", "Porch"]
    assert reopened.get("returns").question_options == ["Counter", "Locker", "Porch"]
    assert source.read_bytes() == original

    previous = out.read_bytes()
    error = invoke("surveys", "rename-option", source, "pickup", "Counter", "Porch",
                   "-o", out, success=False)["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert out.read_bytes() == previous


def test_rename_checkbox_membership_and_shared_chained_literal():
    from edsl import QuestionCheckBox
    from edsl.cli_commands.survey_edits import rename_option
    import pytest

    survey = Survey([
        QuestionCheckBox(question_name="uses", question_text="Uses?", question_options=["Bus", "Bike"]),
        QuestionFreeText(question_name="why", question_text="Why?"),
    ], questions_to_randomize=["uses"], options_to_pin={"uses": ["Bus"]})
    survey.add_skip_rule("why", "'Bus' not in {{ uses.answer }}")
    revised, receipt = rename_option(survey, "uses", "Bus", "City bus")
    assert receipt["updated_rules"][0]["expression"] == "'City bus' not in {{ uses.answer }}"
    assert revised.options_to_pin["uses"] == ["City bus"]
    assert survey.options_to_pin["uses"] == ["Bus"]

    from edsl.cli_commands.routing_labels import rename_rule_label
    with pytest.raises(ValueError, match="shared literal"):
        rename_rule_label("{{ a.answer }} == 'Old' == {{ b.answer }}", "a", "multiple_choice", "Old", "New")


def test_rename_option_handles_quoted_piping_but_leaves_computed_rules_for_review():
    from edsl.cli_commands.survey_edits import rename_option

    survey = Survey([
        QuestionMultipleChoice(question_name="gate", question_text="Which?", question_options=["Counter", "Locker"]),
        QuestionFreeText(question_name="one", question_text="First"),
        QuestionFreeText(question_name="two", question_text="Second"),
    ])
    survey.add_skip_rule("one", "\"{{ gate.answer }}\" == 'Counter'")
    computed = "{{ gate.answer }}.strip() == 'Counter'"
    survey.add_skip_rule("two", computed)
    _, receipt = rename_option(survey, "gate", "Counter", "Staffed desk")
    assert receipt["updated_rules"][0]["expression"] == '\"{{ gate.answer }}\" == \'Staffed desk\''
    assert [(r["question"], r["expression"]) for r in receipt["rules_to_review"]] == [("two", computed)]


def test_rename_option_updates_conditions_without_rewriting_approved_copy(tmp_path):
    from edsl import Instruction
    from edsl.cli_commands.humanize_interviews import describe_survey_context

    def choice(name):
        return QuestionMultipleChoice(question_name=name, question_text=name, question_options=["Counter", "Locker"])

    text = "{% if pickup['answer'] == 'Counter' %}Find Counter 4.{% else %}Use the locker.{% endif %}"
    option = "{{ 'Get a slip' if pickup.answer in ['Counter', 'Lobby'] else 'Use the app' }}"
    other = "{{ 'Counter' if returns.answer == 'Counter' else 'By post' }}"
    survey = Survey([
        choice("pickup"), choice("returns"),
        Instruction(name="sign", text="{% if pickup.answer == 'Counter' %}Read the Counter 4 sign.{% endif %}"),
        QuestionFreeText(question_name="signage", question_text=text),
        QuestionMultipleChoice(question_name="method", question_text=other, question_options=[option, "Other"]),
    ])
    source, out = tmp_path / "old.ep", tmp_path / "new.ep"
    survey.git.save(source, sync_coop=False)
    receipt = invoke("surveys", "rename-option", source, "pickup", "Counter", "Desk", "-o", out)
    change = receipt["data"]["option_rename"]
    assert not change["wording_to_review"] and not receipt["warnings"]
    assert {(f["item"], f["field"], f["line"]) for f in change["updated_wording"]} == {
        ("sign", "text", 1),
        ("signage", "question_text", 1),
        ("method", "question_options[0]", 1),
    }
    stored = Survey.git.load(out, sync_coop=False)
    assert stored["signage"].question_text == text.replace("== 'Counter'", "== 'Desk'")
    assert stored.memory_plan.to_dict()["survey_question_texts"][2] == stored["signage"].question_text
    assert stored["method"].question_text == other
    wording, _ = describe_survey_context(stored, {}, {"pickup":"Desk", "returns":"Counter"})
    assert wording["rendered_question_texts"]["signage"] == "Find Counter 4."


def test_rename_option_wording_updates_simple_alias_and_warns_on_transformed_answers():
    from edsl.cli_commands.option_wording import rename_option_wording

    direct = {"question_name": "when", "question_text": "{% set picks = channels.answer %}{% if 'Call' in picks %}Call 4{% endif %}"}
    independent = {**direct, "question_name":"other", "question_text":direct["question_text"].replace("channels.answer", "reminder.answer")}
    transformed = {"question_name": "custom", "question_text": "{{ 'Call' in channels.answer|list }}"}
    changes, pending = rename_option_wording([direct, independent, transformed], "channels", "Call", "Phone", checkbox=True)
    assert changes == [{"item":"when", "field":"question_text", "line":1}]
    assert pending == [{"item":"custom", "field":"question_text", "line":1, "reason":"answer_label_comparison"}]
    assert "'Phone' in picks" in direct["question_text"] and "Call 4" in direct["question_text"]
    assert "'Call' in picks" in independent["question_text"]


def test_option_wording_preserves_literals_whitespace_and_local_bindings():
    from edsl.cli_commands.option_wording import rename_option_wording

    examples = [
        ("quote", """{{ 'Counter' if x.answer == "Counter" else 'Counter' }}\n""", True),
        ("same_line", """{{ x.answer == 'Counter' }} {{ y.answer == 'Counter' }}""", True),
        ("markup", "{% raw %}{{ x.answer == 'Counter' }}{% endraw %}", False),
        ("shadow", "{% for x in items %}{{ x.answer == 'Counter' }}{% endfor %}", False),
        ("alias_shadow", "{% set a = x.answer %}{% for a in items %}{{ a == 'Counter' }}{% endfor %}", False),
        ("chain", "{{ x.answer == 'Counter' == y.answer }}", False),
        ("quoted", "{{ x.answer == 'Counter' }}", True),
        ("broken", "{% if x.answer == 'Counter' %}", False),
    ]
    items = [{"question_name": name, "question_text": text} for name, text, _ in examples]
    changes, pending = rename_option_wording(items, "x", "Counter", "Rae's café", checkbox=False)
    assert {c["item"] for c in changes} == {name for name, _, must_change in examples if must_change}
    assert {w["item"] for w in pending} >= {"shadow", "chain", "broken", "alias_shadow"}
    for item, (_, original, must_change) in zip(items, examples):
        if not must_change:
            assert item["question_text"] == original
    assert items[0]["question_text"].count("'Counter'") == 2 and items[0]["question_text"].endswith("\n")
    assert "y.answer == 'Counter'" in items[1]["question_text"]


@pytest.mark.parametrize("operand", ["picks|list", "picks[:2]", "picks.copy()"])
def test_rename_option_warns_for_transformed_aliases(operand):
    from edsl.cli_commands.option_wording import rename_option_wording

    text = "{% set picks = channels.answer %}{{ 'Call' in " + operand + " }}"
    item = {"question_name": "followup", "question_text": text}
    changes, pending = rename_option_wording([item], "channels", "Call", "Phone", checkbox=True)
    assert not changes and item["question_text"] == text
    assert pending == [{"item": "followup", "field": "question_text", "line": 1,
                        "reason": "possible_alias_comparison"}]


def test_rename_option_warns_for_escaped_old_label_in_computed_rule():
    from edsl.cli_commands.survey_edits import rename_option

    old = "C:" + chr(92) + "Desk"
    survey = Survey([
        QuestionMultipleChoice(question_name="pickup", question_text="Where?", question_options=[old, "Other"]),
        QuestionFreeText(question_name="followup", question_text="Why?"),
    ])
    expression = "{{ pickup.answer }}.strip() == " + repr(old)
    survey.add_skip_rule("followup", expression)
    _, receipt = rename_option(survey, "pickup", old, "Desk")
    assert [entry["expression"] for entry in receipt["rules_to_review"]] == [expression]


def test_bulk_rename_preserves_directional_references_and_original(tmp_path):
    from edsl import Instruction

    source, target = tmp_path / "trips.ep", tmp_path / "field.ep"
    survey = Survey([
        Instruction(name="directions", text="Report Tuesday's trips."),
        QuestionMultipleChoice(question_name="home", question_text="To work?",
                               question_options=["Train", "Bus"]),
        QuestionMultipleChoice(question_name="work", question_text="Going home?",
                               question_options=["Train", "Bus"]),
        QuestionFreeText(question_name="platform", question_text="Which platform?"),
        QuestionFreeText(question_name="note", question_text=(
            "To work: {{ home.answer }}. Back: {{ work.answer }}. Site: {{ scenario.work }}.")),
    ])
    survey.add_rule("work", "{{ home.answer }} != 'Train'", "note")
    survey.add_question_group("home", "work", "trips")
    survey.add_targeted_memory("platform", "home")
    survey.git.save(source, sync_coop=False)
    original = source.read_bytes()
    invoke("surveys", "rename-questions", source, "--rename", "home", "work", "--rename", "work", "home", "-o", target)
    edited = Survey.git.load(target, sync_coop=False)
    assert source.read_bytes() == original
    assert edited.question_names == ["work", "home", "platform", "note"]
    assert edited.question_groups == survey.question_groups
    assert list(edited._instruction_names_to_instructions) == ["directions"]
    assert edited.get("note").question_text == "To work: {{ work.answer }}. Back: {{ home.answer }}. Site: {{ scenario.work }}."
    assert list(edited.memory_plan["platform"]) == ["work"]
    assert edited.rule_collection.non_default_rules[0].expression == "{{ work.answer }} != 'Train'"
    assert edited.rename({"work": "home", "home": "work"}).to_dict() == survey.to_dict()


def test_bulk_rename_rejects_collisions_before_writing(tmp_path):
    source, target = tmp_path / "pilot.ep", tmp_path / "field.ep"
    Survey.example().git.save(source, sync_coop=False)
    before = source.read_bytes()
    target.write_bytes(b"previous handoff")
    for mappings in [("q0", "q2"), ("q0", "new", "q1", "new"), ("q0", "new", "q0", "alternate"),
                     ("absent", "new"), ("q0", "two words")]:
        args = [arg for old, new in zip(mappings[::2], mappings[1::2]) for arg in ("--rename", old, new)]
        response = invoke("surveys", "rename-questions", source, *args, "-o", target, success=False)
        assert response["error"]["code"] in {"USAGE_ERROR", "VALIDATION_ERROR"}
        assert source.read_bytes() == before and target.read_bytes() == b"previous handoff"


def test_survey_rename_applies_cycle_once():
    survey = Survey.example()
    assert survey.rename({"q0":"q1", "q1":"q2", "q2":"q0"}).question_names == ["q1", "q2", "q0"]
    assert survey.rename({"q0":"q0"}).to_dict() == survey.to_dict()


def test_prior_answer_survives_package_and_show(tmp_path):
    package = tmp_path / "prior.ep"
    Survey.example().git.save(package)
    args = ("surveys", "add-skip-rule", package, "--question", "q1", "--prior-answer", "q0")
    before = package.read_bytes()
    invoke(*args, "--expression", "{{ q0.answer }} == 'yes'", success=False)
    assert package.read_bytes() == before
    invoke(*args, "--expression", "{{ q0.answer if q0 else None }} != 'yes'")
    data = invoke("surveys", "show", package)["data"]
    assert [r["prior_answers"] for r in data["rules"] if "prior_answers" in r] == [["q0"]]


def test_pre_question_skip_warns_only_for_its_own_answer(tmp_path):
    path = tmp_path / "form.ep"
    Survey([QuestionFreeText(question_name=name, question_text=name)
            for name in ("gate", "detail")]).git.save(path, sync_coop=False)
    args = ("surveys", "add-skip-rule", path, "--question", "detail", "--expression")
    assert invoke(*args, "{{ gate.answer }} == 'closed'")["warnings"] == []
    result = invoke(*args, "{{ detail.answer }} == 'closed'")
    assert [w["code"] for w in result["warnings"]] == ["SKIP_USES_CURRENT_ANSWER"]
    assert "add-stop-rule" in result["warnings"][0]["suggestion"]
    assert result["data"]["rules"][-1]["before_rule"] is True
