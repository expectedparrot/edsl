"""Exercise named placement, per-item inference and prompt inspection on disk."""

import json
from click.testing import CliRunner
import pytest

from edsl import Instruction, QuestionMultipleChoice, Survey
from edsl.__main__ import app


def invoke(*args, ok=True):
    proc = CliRunner().invoke(app, ["surveys", *map(str, args)])
    assert (proc.exit_code == 0) == ok, proc.output
    envelope = json.loads(proc.output)
    assert envelope["status"] == ("ok" if ok else "error")
    return envelope.get("data", envelope.get("error"))


def choice(name, text):
    return QuestionMultipleChoice(
        question_name=name, question_text=text, question_options=["A", "B"]
    )


def test_insert_into_existing_group(tmp_path):
    path = tmp_path / "survey.ep"
    s = Survey(
        [
            choice("mode", "Mode?"),
            Instruction("units", "Report dollars."),
            choice("fare", "Fare?"),
            choice("tip", "Tip?"),
        ]
    )
    s.add_question_group("mode", "mode", "travel")
    s.add_question_group("fare", "tip", "cost")
    s.set_full_memory_mode()
    s.add_stop_rule("tip", "{{ tip.answer }} == 'A'")
    head = s.git.save(path)["commit"]
    args = [
        "add-instruction",
        path,
        "--name",
        "direction",
        "--text",
        "Use the most recent trip.",
        "--before",
        "fare",
    ]
    invoke(*args)
    assert invoke("show", path)["item_order"] == [
        "mode",
        "units",
        "direction",
        "fare",
        "tip",
    ]
    edited = Survey.git.load(path, sync_coop=False)
    page = edited.next_group(current_group="travel", answers={"mode.answer": "A"})
    assert [item.name for item in page["items"]] == [
        "units",
        "direction",
        "fare",
        "tip",
    ]
    assert edited.rule_collection.to_dict() == s.rule_collection.to_dict()
    assert edited.memory_plan.to_dict() == s.memory_plan.to_dict()
    assert (
        "direction"
        not in Survey.git.load(
            path, ref=head, sync_coop=False
        )._instruction_names_to_instructions
    )
    saved = path.read_bytes()
    invoke(*args, ok=False)
    invoke(
        "add-instruction",
        path,
        "--name",
        "new",
        "--text",
        "x",
        "--before",
        "missing",
        ok=False,
    )
    assert path.read_bytes() == saved


@pytest.mark.parametrize("extension", ["ep", "json"])
def test_independent_model_preview_and_clear(tmp_path, extension):
    path = tmp_path / ("survey." + extension)
    s = Survey(
        [
            choice("delivery", "Which speed?"),
            choice("audit", "Review {{ delivery.answer }} for {{ region }}."),
        ]
    )
    if extension == "ep":
        s.git.save(path)
    else:
        path.write_text(json.dumps(s.to_dict()))
    args = [
        "set-question-model",
        path,
        "audit",
        "--model",
        "gpt-4o-mini",
        "--service",
        "openai",
        "--system-prompt",
        "Independent auditor.",
    ]
    invoke(*args)
    info = invoke("questions", path)["questions"][1]
    assert info["question_options"] == ["A", "B"]
    assert info["model_override"] == {
        "model": "gpt-4o-mini",
        "service": "openai",
        "system_prompt": "Independent auditor.",
    }
    for answer in ["overnight", "standard"]:
        p = invoke(
            "preview-prompt",
            path,
            "audit",
            "--answers",
            json.dumps({"delivery": answer}),
            "--traits",
            '{"role":"SHOPPER"}',
            "--scenario",
            '{"region":"Iceland"}',
        )
        assert p["system_prompt"] == "Independent auditor."
        assert answer in p["user_prompt"] and "Iceland" in p["user_prompt"]
        assert p["model_override"] == info["model_override"]
    before = path.read_bytes()
    invoke("preview-prompt", path, "audit", "--answers", '{"audit":"future"}', ok=False)
    invoke("set-question-model", path, "audit", "--model", "test", ok=False)
    assert path.read_bytes() == before
    invoke("set-question-model", path, "audit", "--clear")
    assert "model_override" not in invoke("questions", path)["questions"][1]
    assert invoke("preview-prompt", path, "audit")["model_override"] is None


def test_preview_includes_only_configured_memory(tmp_path):
    path = tmp_path / "recall.ep"
    survey = Survey([choice("prior", "Choose."), choice("review", "Evaluate it.")])
    survey.git.save(path)
    args = ("preview-prompt", path, "review", "--answers", '{"prior":"SAMPLE_ANSWER"}')
    assert "SAMPLE_ANSWER" not in invoke(*args)["user_prompt"]
    invoke("set-memory", path, "--target", "review=prior")
    assert "SAMPLE_ANSWER" in invoke(*args, "--expect-text", "SAMPLE_ANSWER", "--forbid-text", "SECRET")["user_prompt"]
    mismatch = invoke(*args, "--expect-text", "ABSENT", "--forbid-text", "SAMPLE_ANSWER", ok=False)
    assert mismatch["code"] == "PROMPT_TEXT_MISMATCH"
    assert mismatch["details"][0]["missing_text"] == ["ABSENT"]
    assert mismatch["details"][0]["forbidden_text_found"] == ["SAMPLE_ANSWER"]


def test_instruction_order_with_existing_change_instruction(tmp_path):
    from edsl.instructions import ChangeInstruction

    path = tmp_path / "directions.ep"
    survey = Survey(
        [
            Instruction("intro", "First part."),
            choice("first", "First?"),
            ChangeInstruction(drop=["intro"]),
            choice("second", "Second?"),
        ]
    )
    survey.git.save(path)
    invoke(
        "add-instruction",
        path,
        "--name",
        "extra",
        "--text",
        "Context.",
        "--before",
        "second",
    )
    details = invoke("show", path)
    assert details["item_order"][-2:] == ["extra", "second"]
    assert any(entry.get("drop") == ["intro"] for entry in details["instructions"])


def test_selective_memory_edit_roundtrip(tmp_path):
    source = tmp_path / "original.ep"
    output = tmp_path / "revised.ep"
    survey = Survey([choice(name, name + "?") for name in ("code", "note", "other", "pick")])
    survey.set_full_memory_mode().git.save(source)
    original = source.read_bytes()
    options = (
        "--clear-for", "note", "--clear-for", "other", "--target", "other=note",
        "--forget", "pick=code",
    )
    receipt = invoke("set-memory", source, *options, "--output", output)
    expected = {"other": ["note"], "pick": ["note", "other"]}
    assert receipt["memory_plan"] == invoke("show", output)["memory_plan"] == expected
    assert source.read_bytes() == original
    sample = json.dumps({"code": "PRIVATE_SENTINEL", "note": "FIRST_NOTE", "other": "SECOND_NOTE"})
    rendered = invoke("preview-prompt", output, "pick", "--answers", sample)["user_prompt"]
    assert "PRIVATE_SENTINEL" not in rendered
    assert all(note in rendered for note in ("FIRST_NOTE", "SECOND_NOTE"))
    assert invoke("set-memory", output, *options)["memory_plan"] == expected
    saved = output.read_bytes()
    for bad in [
        ("--clear-for", "unknown"),
        ("--forget", "other=unknown"),
        ("--forget", "note=pick"),
        ("--forget", "pick"),
    ]:
        invoke("set-memory", output, "--clear-for", "pick", *bad, ok=False)
        assert output.read_bytes() == saved

    # Reapplying full recall to an existing plan and declaring existing targets
    # should work in one request, including on retry.
    args = ("--full", "--forget", "pick=code", "--target", "pick=note")
    for _ in range(2):
        plan = invoke("set-memory", output, *args)["memory_plan"]
        assert plan["pick"] == ["note", "other"]
        assert plan["other"] == ["code", "note"]


def test_instruction_scope_survives_reopening_and_preserves_blind_questions(tmp_path):
    from edsl.instructions import ChangeInstruction

    qs = [choice(f"q{i}", f"Rating {i}?") for i in range(6)]
    survey = Survey(
        [
            Instruction(name="general", text="Use your own experience."),
            *qs[:2],
            ChangeInstruction(drop=["general"]),
            *qs[2:],
        ]
    )
    survey.add_targeted_memory("q4", "q0")
    source = tmp_path / "source.ep"
    revised = tmp_path / "pilot.ep"
    survey.git.save(source, sync_coop=False)
    original = source.read_bytes()
    result = invoke(
        "add-instruction",
        source,
        "--name",
        "budget",
        "--text",
        "Use a lunch budget.",
        "--for-question",
        "q5",
        "--for-question",
        "q1",
        "--for-question",
        "q4",
        "--for-question",
        "q1",
        "--output",
        revised,
    )
    assert result["instruction_questions"] == ["q1", "q4", "q5"]
    saved = Survey.git.load(revised, sync_coop=False)
    assert [q.to_dict() for q in saved.questions] == [q.to_dict() for q in qs]
    assert saved.memory_plan.to_dict() == survey.memory_plan.to_dict()
    assert [[i.name for i in saved._relevant_instructions(q)] for q in qs] == [
        ["general"],
        ["general", "budget"],
        [],
        [],
        ["budget"],
        ["budget"],
    ]
    saved.add_question(choice("later", "New question?"))
    assert not list(saved._relevant_instructions("later"))
    assert source.read_bytes() == original
    before = revised.read_bytes()
    for name, flags in (
        ("cue", ["--for-question", "missing"]),
        ("cue", ["--for-question", "q0", "--before", "q1"]),
        ("change_instruction_0", ["--for-question", "q1"]),
    ):
        invoke(
            "add-instruction",
            source,
            "--name",
            name,
            "--text",
            "Cue",
            *flags,
            "--output",
            revised,
            ok=False,
        )
        assert revised.read_bytes() == before


def test_rolling_memory_replaces_the_old_plan_and_renders_exceptions(tmp_path):
    survey = Survey([choice(n, n.capitalize() + "?") for n in ("opening", "entry", "level", "exit", "relief")])
    survey.set_full_memory_mode()
    source, dest = tmp_path / "radio.ep", tmp_path / "rehearsal.ep"
    survey.git.save(source, sync_coop=False)
    untouched = source.read_bytes()
    args = ["--lags", "2", "--clear-for", "relief", "--target", "relief=opening", "--target", "relief=exit"]
    receipt = invoke("set-memory", source, *args, "--output", dest)
    assert receipt["memory_plan"] == {
        "entry": ["opening"], "level": ["opening", "entry"],
        "exit": ["entry", "level"], "relief": ["opening", "exit"],
    }
    assert invoke("set-memory", dest, *args)["memory_plan"] == receipt["memory_plan"]
    assert source.read_bytes() == untouched
    answers = {name: f"MARK_{i}" for i, name in enumerate(survey.question_names)}
    for question, previous in [("exit", ["entry", "level"]), ("relief", ["opening", "exit"])]:
        earlier = survey.question_names[:survey.question_names.index(question)]
        history = {name: answers[name] for name in earlier}
        prompt = invoke("preview-prompt", dest, question, "--answers", json.dumps(history))["user_prompt"]
        assert [name for name, marker in answers.items() if marker in prompt] == previous
    # The window for exit is entry and level. If entry was skipped, opening stays outside it.
    incomplete = {"opening": answers["opening"], "level": answers["level"]}
    prompt = invoke("preview-prompt", dest, "exit", "--answers", json.dumps(incomplete))["user_prompt"]
    assert answers["level"] in prompt and answers["opening"] not in prompt

    saved = dest.read_bytes()
    for invalid in (["--full", "--lags", "2"], ["--lags", "-1"], ["--lags", "1", "--target", "entry=unknown"]):
        invoke("set-memory", dest, *invalid, ok=False)
        assert dest.read_bytes() == saved
    assert invoke("set-memory", dest, "--lags", "0")["memory_plan"] == {}


def test_memory_mode_switches_are_idempotent_and_validate_before_replacing():
    survey = Survey.example()
    original_plan = survey.memory_plan
    survey.set_full_memory_mode()
    survey.set_lagged_memory(1).set_lagged_memory(1)
    assert dict(original_plan) == {"q1": ["q0"], "q2": ["q1"]}
    with pytest.raises(ValueError):
        survey.set_lagged_memory(-1)
    assert dict(original_plan) == {"q1": ["q0"], "q2": ["q1"]}
    survey.set_full_memory_mode().set_full_memory_mode()
    assert dict(original_plan) == {"q1": ["q0"], "q2": ["q0", "q1"]}
    assert dict(survey.set_lagged_memory(20).memory_plan) == {"q1": ["q0"], "q2": ["q0", "q1"]}
    assert survey.set_lagged_memory(0).memory_plan == {}


@pytest.mark.parametrize("policy", ["sample", "shuffle"])
def test_memory_edits_validate_randomization_before_writing(tmp_path, policy):
    survey = Survey([choice(name, name) for name in ("a", "b", "c")])
    if policy == "sample":
        survey.sample_questions(["a", "b"], sample_size=1)
    else:
        survey.randomize_question_order("block", ["a", "b"])
    path = tmp_path / "policy.ep"
    survey.git.save(path, sync_coop=False)
    original = path.read_bytes()
    problem = invoke("set-memory", path, "--lags", "1", ok=False)
    assert problem["code"] == "VALIDATION_ERROR"
    assert path.read_bytes() == original
    edited = invoke("set-memory", path, "--lags", "1", "--clear-for", "b", "--clear-for", "c")
    assert invoke("show", path)["memory_plan"] == edited["memory_plan"] == {}


def test_update_instruction_reuses_name_and_preserves_other_scopes(tmp_path):
    from edsl import ChangeInstruction

    a, b, c, d = [choice(name, name.upper()) for name in "abcd"]
    source = tmp_path / "source.ep"
    destination = tmp_path / "updated.ep"
    cue = Instruction("period", "Monthly.", preamble="Recall window")
    survey = Survey([
        Instruction("units", "Use litres."), a, b, cue, c,
        ChangeInstruction(drop=["period", "units"]), d,
    ])
    survey.add_targeted_memory("d", "b")
    survey.add_stop_rule("a", "{{ a.answer }} == 'No'")
    survey.git.save(source, sync_coop=False)
    source_bytes = source.read_bytes()
    receipt = invoke("update-instruction", source, "period", "--text", "Weekly.",
                     "--for-question", "c", "--for-question", "a", "-o", destination)
    assert receipt["instruction_questions"] == ["a", "c"]
    revised = Survey.git.load(destination, sync_coop=False)
    assert list(revised._instruction_names_to_instructions).count("period") == 1
    for question, names in zip("abcd", [["units", "period"], ["units"], ["units", "period"], []]):
        assert [i.name for i in revised._relevant_instructions(question)] == names
    assert revised._instruction_names_to_instructions["period"].preamble == "Recall window"
    assert revised.memory_plan.to_dict() == survey.memory_plan.to_dict()
    assert revised.rule_collection.to_dict() == survey.rule_collection.to_dict()
    assert source.read_bytes() == source_bytes

    # Scope-only edits are safe to repeat and never append another marker chain.
    before = revised.to_dict()
    invoke("update-instruction", destination, "period", "--for-question", "a", "--for-question", "c")
    assert Survey.git.load(destination, sync_coop=False).to_dict() == before


def test_wording_only_update_preserves_placement_and_rejects_invalid_edits(tmp_path):
    from edsl import ChangeInstruction

    source = tmp_path / "source.ep"
    path = tmp_path / "wording.txt"
    path.write_text("Use seven days.")
    cue = Instruction("period", "Use a month.")
    survey = Survey([cue, choice("a", "A"), ChangeInstruction(drop=["period"]), choice("b", "B"),
                     ChangeInstruction(keep=["period"]), choice("c", "C")])
    survey.git.save(source, sync_coop=False)
    receipt = invoke("update-instruction", source, "period", "--text", path, "--preamble", "Period")
    assert receipt["instruction_questions"] == ["a", "c"]
    expected = survey.to_dict()
    expected["questions"][0].update(text="Use seven days.", preamble="Period")
    assert Survey.git.load(source, sync_coop=False).to_dict() == expected
    saved = source.read_bytes()
    for args in [("a", "--text", "oops"), ("period",), ("period", "--for-question", "unknown")]:
        invoke("update-instruction", source, *args, ok=False)
        assert source.read_bytes() == saved
