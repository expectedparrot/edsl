"""Offline checks for graded Hub publication."""

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import private_hub as hub
import run


class PrivateHubTests(unittest.TestCase):
    def test_visible_events_only(self):
        trace = {
            "agent": {"name": "pi", "version": "1", "extra": "hidden"},
            "steps": [{"reasoning_content": "hidden"}],
            "final_metrics": {"total_prompt_tokens": 12, "extra": "hidden"},
        }
        events = [
            dict(role="user", text="Draft it"),
            dict(role="tool_call", id="1", name="shell", args={"command": "ep info"}),
            dict(role="toolResult", id="1", text="ok", error=False),
            dict(role="assistant", text="Done"),
            dict(role="user", text="Revise"),
            dict(role="assistant", text="Revised"),
        ]
        saved = hub.visible_trace(trace, events)
        self.assertNotIn("hidden", json.dumps(saved))
        self.assertEqual([s["step_id"] for s in saved["steps"]], [1, 2, 3, 4, 5])
        self.assertEqual(
            saved["steps"][1]["observation"]["results"][0]["content"], "ok"
        )
        self.assertEqual(saved["steps"][-1]["message"], "Revised")

    def test_scan_nested_files(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("inner.txt", "sensitive test value")
        with self.assertRaises(ValueError):
            hub.scan(data.getvalue(), "test.ep", [b"sensitive test value"])
        with self.assertRaises(ValueError):
            hub.scan(b"Bearer " + b"X" * 24, "file", [])

    def test_verify_private_complete_and_graded(self):
        receipt = dict(trials=2, mean=0.75)
        shares = dict(
            visibility="private",
            owner_organization={"name": "personal"},
            organizations=[],
            users=[],
        )
        overview = dict(
            n_total_trials=2,
            n_completed_trials=2,
            n_errors=0,
            evals={"rows": [dict(n_trials=2, metrics=[dict(rubric=0.75)])]},
        )
        hub.verify(receipt, "personal", shares, overview)
        for wrong in (
            dict(users=["someone"]),
            dict(organizations=["another"]),
            dict(visibility="public"),
            dict(owner_organization={"name": "other"}),
        ):
            with self.assertRaises(ValueError):
                hub.verify(receipt, "personal", shares | wrong, overview)
        for wrong in (
            dict(n_completed_trials=1),
            dict(n_errors=1),
            dict(n_total_trials=3),
        ):
            with self.assertRaises(ValueError):
                hub.verify(receipt, "personal", shares, overview | wrong)
        with self.assertRaises(ValueError):
            hub.verify(receipt | dict(mean=1), "personal", shares, overview)

    def test_local_opt_in(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(run, "HERE", Path(root)),
            patch.object(run.subprocess, "run") as call,
        ):
            runs = Path(root) / "runs"
            runs.mkdir()
            run.upload_graded(runs / "example")
            call.assert_not_called()
            (runs / ".private-hub").write_text("personal\n")
            run.upload_graded(Path(root) / "elsewhere")
            call.assert_not_called()
            run.upload_graded(runs / "example")
            self.assertEqual(
                call.call_args.args[0][-3:],
                ["--org", "personal", str(runs / "example")],
            )

    def test_archive_directory_and_download_integrity(self):
        import hashlib
        import tarfile

        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            file = root / "result.json"
            file.write_text('{"id":"example"}')
            receipt = dict(
                id="example",
                sha256=hashlib.sha256(
                    b"result.json\0" + hashlib.sha256(file.read_bytes()).digest()
                ).hexdigest(),
            )
            archive = root / "job.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(file, arcname="legacy-name/result.json")
            self.assertEqual(
                hub.unpack(archive, root / "ok", receipt).name, "legacy-name"
            )
            with self.assertRaises(ValueError):
                hub.unpack(archive, root / "bad", receipt | dict(sha256="wrong"))
