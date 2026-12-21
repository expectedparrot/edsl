"""Exercise the non-Codex trajectory adapters without calling a provider."""

import json
import tempfile
from pathlib import Path
import unittest

import panel_review
import report


class PanelTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.plan = dict(candidate="pi", candidate_provider="openai", model="test")
        self.messages = [{"content": "Make a table"}]
        self.trace = dict(
            steps=[
                dict(source="user", message="Make a table"),
                dict(
                    source="agent",
                    model_name="openai/test",
                    message="",
                    tool_calls=[
                        dict(
                            tool_call_id="a",
                            function_name="bash",
                            arguments=dict(command="ep skills show expectedparrot"),
                        ),
                        dict(
                            tool_call_id="b",
                            function_name="read",
                            arguments=dict(path="data.csv"),
                        ),
                    ],
                    observation=dict(
                        results=[
                            dict(
                                source_call_id="b",
                                content="missing",
                                extra=dict(is_error=True),
                            ),
                            dict(
                                source_call_id="a",
                                content=json.dumps(
                                    dict(status="ok", data=dict(name="expectedparrot"))
                                ),
                            ),
                        ]
                    ),
                ),
                dict(
                    source="agent",
                    model_name="test",
                    message="Finished",
                    reasoning_content="private",
                ),
            ],
            final_metrics=dict(
                total_prompt_tokens=40,
                total_cached_tokens=10,
                total_completion_tokens=5,
            ),
        )

    def read(self):
        (self.path / "trajectory.json").write_text(json.dumps(self.trace))
        return panel_review.read_trial(self.path, self.messages, self.plan)

    def test_parallel_calls_match_by_id(self):
        calls, transcript, final, models, tokens = self.read()
        self.assertEqual([c["error"] for c in calls], [False, True])
        self.assertEqual(final, "Finished")
        self.assertEqual(models, {"test"})
        self.assertEqual(tokens["totalTokens"], 45)
        self.assertNotIn("private", json.dumps(transcript))
        (self.path / "tool-calls.json").write_text(json.dumps(calls))
        (self.path / "transcript.jsonl").write_text(
            "\n".join(map(json.dumps, transcript))
        )
        self.assertTrue(report.router_first(self.path))

    def test_historical_router(self):
        self.trace = json.loads(json.dumps(self.trace).replace("expectedparrot", "edsl-harness"))
        calls, transcript, *_ = self.read()
        (self.path / "tool-calls.json").write_text(json.dumps(calls))
        (self.path / "transcript.jsonl").write_text("\n".join(map(json.dumps, transcript)))
        self.assertTrue(report.router_first(self.path))

    def test_router_counts_when_shown_as_markdown(self):
        result = self.trace["steps"][1]["observation"]["results"][1]
        result["content"] = "# expectedparrot\n\nExpected Parrot (EDSL) for research..."
        calls, transcript, *_ = self.read()
        (self.path / "tool-calls.json").write_text(json.dumps(calls))
        (self.path / "transcript.jsonl").write_text(
            "\n".join(map(json.dumps, transcript))
        )
        self.assertTrue(report.router_first(self.path))

    def test_resumed_session(self):
        self.messages.append({"content": "Revise"})
        self.trace["steps"].extend(
            [
                dict(source="user", message="Revise"),
                dict(source="agent", model_name="test", message="Revised"),
            ]
        )
        _, transcript, final, _, tokens = self.read()
        self.assertEqual(final, "Revised")
        self.assertEqual(
            [m["text"] for m in transcript if m.get("stop_reason")],
            ["Finished", "Revised"],
        )
        self.assertEqual(tokens["totalTokens"], 45)
        self.trace["steps"].pop(-3)
        with self.assertRaises(ValueError):
            self.read()

    def test_opencode_separate_turns(self):
        self.plan["candidate"] = "opencode"
        self.messages.append({"content": "Revise"})
        (self.path / "turn-1-trajectory.json").write_text(json.dumps(self.trace))
        for prefix in ["turn-1-", ""]:
            (self.path / (prefix + "opencode-v2.txt")).write_text("")
        self.trace["steps"] = [
            dict(source="user", message="Revise"),
            dict(source="agent", model_name="test", message="Revised"),
        ]
        calls, transcript, final, _, tokens = self.read()
        self.assertEqual(len(calls), 2)
        self.assertEqual(final, "Revised")
        self.assertEqual(tokens["totalTokens"], 90)
        self.assertEqual(sum(m["role"] == "user" for m in transcript), 2)

    def test_claude_skill_expansion_is_not_a_researcher_turn(self):
        self.plan["candidate"] = "claude"
        call = self.trace["steps"][1]["tool_calls"][0]
        call.update(function_name="Skill", arguments=dict(skill="edsl-surveys"))
        expansion = dict(
            source="user",
            message="Base directory for this skill: /logs/agent/sessions/skills/edsl-surveys\nBody",
        )
        self.trace["steps"].insert(2, expansion)
        transcript = self.read()[1]
        self.assertEqual(sum(m["role"] == "user" for m in transcript), 1)
        expansion["message"] += "!"
        call["arguments"]["skill"] = "different"
        with self.assertRaises(ValueError):
            self.read()

    def test_claude_error(self):
        self.plan["candidate"] = "claude"
        step = self.trace["steps"][1]
        step["tool_calls"][0]["function_name"] = "Bash"
        step["observation"]["results"][1]["extra"] = {"tool_result_is_error": True}
        calls = self.read()[0]
        self.assertTrue(calls[0]["error"])
        self.assertEqual(calls[0]["name"], "command_execution")

    def test_opencode_exit_status(self):
        self.plan["candidate"] = "opencode"
        part = dict(
            id="a", state=dict(status="completed", metadata=dict(metadata=dict(exit=2)))
        )
        (self.path / "opencode-v2.txt").write_text(
            json.dumps(dict(type="tool_use", part=part))
        )
        self.assertTrue(self.read()[0][0]["error"])

    def test_reject_wrong_model_or_prompt(self):
        self.plan["model"] = "other"
        with self.assertRaises(ValueError):
            self.read()
        self.plan["model"] = "test"
        self.messages[0]["content"] = "Different"
        with self.assertRaises(ValueError):
            self.read()


def test_panel_case_selection():
    import csv
    import run

    with (run.HERE / "history/2026-12-12-computation.csv").open() as stream:
        control = [
            row["case"]
            for row in csv.DictReader(stream)
            if row["round"] == "1" and row["variant"] == "control"
        ]
    assert sorted(control) == sorted(run.RESULTS_PANEL)
    assert len(set(control)) == 12
