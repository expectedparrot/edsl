import json

from click.testing import CliRunner

from edsl import QuestionFreeText, Survey
from edsl.__main__ import app


def test_assistant_page_protocol_checks_use_effective_settings(tmp_path):
    path = tmp_path / "station.ep"
    settings = tmp_path / "browser.json"
    survey = Survey(
        [
            QuestionFreeText(question_name=n, question_text=n)
            for n in ("first", "sign", "confidence")
        ]
    )
    survey.add_question_group("first", "first", "welcome")
    survey.add_question_group("sign", "confidence", "check")
    survey.git.save(path, sync_coop=False)
    helper = {
        "enabled": True,
        "presentation": {"type": "sidebar"},
        "question_overrides": {
            "sign": {"chat": False},
            "confidence": {"context": False},
        },
    }
    schema = {"survey": {"presentation": "group", "assistant": helper}}
    settings.write_text(json.dumps(schema))
    args = [
        "humanize",
        "schema",
        "validate",
        "--survey",
        str(path),
        "--schema",
        str(settings),
        "--expect-assistant-page",
        "1",
        "shown",
        "included",
        "--expect-assistant-page",
        "2",
        "hidden",
        "excluded",
    ]
    runner = CliRunner()
    ok = runner.invoke(app, args)
    assert ok.exit_code == 0, ok.output
    checks = json.loads(ok.stdout)["data"]["assistant_page_checks"]
    assert [c["group"] for c in checks] == ["welcome", "check"]
    assert all(c["matches"] for c in checks)

    helper["question_overrides"]["confidence_old"] = helper["question_overrides"].pop(
        "confidence"
    )
    settings.write_text(json.dumps(schema))
    bad = runner.invoke(
        app, args + ["--expect-assistant-page", "3", "shown", "included"]
    )
    assert bad.exit_code == 5, bad.output
    detail = json.loads(bad.stdout)["error"]["details"][0]
    assert "confidence_old" in detail["schema_warnings"][0]
    ok_page, leak, missing = detail["assistant_page_checks"]
    assert ok_page["matches"]
    assert leak["actual"] == {"chat": False, "context": True}
    assert not leak["matches"]
    assert missing["actual"] is None and not missing["matches"]
    helper["enabled"] = False
    settings.write_text(json.dumps(schema))
    disabled = runner.invoke(app, args)
    assert disabled.exit_code == 5
    detail = json.loads(disabled.stdout)["error"]["details"][0]
    assert detail["assistant_enabled"] is False
    assert all(c["actual"] is None for c in detail["assistant_page_checks"])
