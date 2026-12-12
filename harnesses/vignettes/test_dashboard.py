"""Exercise the scored Harbor projection with a synthetic trial."""

import tempfile
from pathlib import Path
import unittest
import dashboard as db


class DashboardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.batch = self.root / "run"
        self.out = self.root / "out"
        self.record = self.batch / "records/example"
        self.job = self.batch / "jobs/vignettes"
        self.trial = self.job / "example__1"
        db.save(self.batch / "plan.json", dict(tasks={"example": "digest"}))
        db.save(
            self.root / "catalog.json",
            dict(capabilities={"Design": ["question"], "Flow": ["branch"]}),
        )
        db.save(self.job / "config.json", {})
        db.save(
            self.job / "result.json",
            dict(n_total_trials=1, stats=dict(evals={"test": {}})),
        )
        db.save(
            self.trial / "result.json",
            dict(
                config={}, agent_result={}, verifier_result={"rewards": {"captured": 1}}
            ),
        )
        db.save(self.trial / "agent/trajectory.json", dict(steps=[]))
        db.save(self.record / "run.json", dict(trial="example__1", duration_seconds=20))
        db.save(
            self.record / "case/case.json",
            dict(intent="draft", capabilities=["branch", "question"]),
        )
        db.save(
            self.record / "summary.json",
            dict(case="example", earned=7, tool_calls=2, tool_errors=1),
        )
        db.save(
            self.record / "score.json",
            dict(
                earned=7,
                possible=10,
                criteria=[
                    dict(earned=7, possible=7, id="one", evidence="ok"),
                    dict(earned=0, possible=3, id="two", evidence="missing"),
                ],
            ),
        )
        db.save(
            self.record / "checks.json",
            {"one": [False, "Local mismatch"], "two": [None, "Manual"]},
        )
        db.save(self.record / "final.md", "</script><script>untrusted()</script>")
        db.save(self.record / "user-messages.jsonl", '{"content":"draft"}\n')

    def test_reward_and_isolation(self):
        for _ in range(2):
            self.assertTrue(
                db.build([self.batch], self.out, self.root, "http://localhost")
            )
        job = self.out / "viewer/run"
        self.assertEqual(
            db.read(job / "result.json")["stats"]["evals"]["test"]["metrics"],
            [{"mean": 0.7}],
        )
        self.assertEqual(
            db.read(job / "example__1/verifier/reward.json"), {"rubric": 0.7}
        )
        self.assertEqual(
            db.read(self.trial / "result.json")["verifier_result"]["rewards"],
            {"captured": 1},
        )
        self.assertNotIn("<script>untrusted()", (self.out / "index.html").read_text())
        self.assertIn("Local mismatch", (self.out / "index.html").read_text())
        self.assertIn("Design, Flow", (self.out / "scores.csv").read_text())

    def test_duplicate_tasks(self):
        with self.assertRaisesRegex(ValueError, "double count"):
            db.build([self.batch, self.batch], self.out, self.root, "http://localhost")
