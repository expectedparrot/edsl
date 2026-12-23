"""No credentials or Docker needed. The original sibling catalog supplies cases."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import run
from collect import snapshot
from review import unpack


class BridgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    @unittest.skipUnless(
        (run.ROOT.parent / "harness-evaluation/catalog.json").exists(),
        "requires sibling harness-evaluation",
    )
    def test_catalog(self):
        ev = run.catalog(run.ROOT.parent / "harness-evaluation")
        names = ev.read(ev.ROOT / "catalog.json")["numbers"]
        self.assertTrue(set(run.AUTHORING) <= set(names))
        for name in names:
            with self.subTest(name=name):
                digest = run.generate(ev, self.work, name)
                task = self.work / "tasks" / name
                private = self.work / "private" / name
                self.assertEqual(ev.case_digest(private), digest)
                self.assertEqual(
                    (private / "grade.py").read_bytes(),
                    (ev.CASES / name / "grade.py").read_bytes(),
                )
                self.assertEqual(
                    ev.messages_for(private)[0]["content"],
                    (task / "instruction.md").read_text().removesuffix("\n"),
                )
                self.assertEqual(
                    ev.messages_for(private),
                    ev.read(self.work / "scripts" / f"{name}.json")["messages"],
                )
                self.assertFalse(any(task.rglob("grade.py")))
                self.assertFalse(any(task.rglob("case.json")))
                expected = {
                    p.relative_to(private / "fixtures"): p.read_bytes()
                    for p in (private / "fixtures").rglob("*")
                    if p.is_file()
                }
                packet = task / "environment/packet"
                late = self.work / "late" / name
                delivered = {
                    p.relative_to(packet): p.read_bytes()
                    for p in packet.rglob("*")
                    if p.is_file()
                }
                for turn in late.glob("*"):
                    for p in turn.rglob("*"):
                        if p.is_file():
                            self.assertNotIn(p.relative_to(turn), delivered)
                            delivered[p.relative_to(turn)] = p.read_bytes()
                self.assertEqual(delivered, expected)
        self.assertTrue(
            (self.work / "late/workshop-blind-signoff/2/pilot.ep").is_file()
        )
        self.assertTrue(
            (
                self.work / "tasks/fare-receipt/environment/service/remote-job.json"
            ).is_file()
        )

    def test_guidance_mounts(self):
        env = self.work / "tasks/example/environment"
        env.mkdir(parents=True)
        compose = env / "docker-compose.yaml"
        compose.write_text((run.HERE / "docker-compose.yaml").read_text())
        hashes = run.mount_guidance(self.work, ["example"], "working")
        self.assertEqual(set(hashes), {"expectedparrot", "edsl-results"})
        for skill, digest in hashes.items():
            expected = (run.ROOT / "edsl/skills" / skill / "SKILL.md").read_bytes()
            self.assertEqual((env / f"{skill}.md").read_bytes(), expected)
            self.assertEqual(hashlib.sha256(expected).hexdigest(), digest)
            self.assertIn(
                f"./{skill}.md:/opt/edsl/edsl/skills/{skill}/SKILL.md:ro",
                compose.read_text(),
            )

    def test_reject_unrelated_session(self):
        messages = [{"role": "user", "content": s} for s in ("draft", "change")]

        def emit(i, thread):
            events = [
                dict(type="thread.started", thread_id=thread),
                dict(
                    type="item.completed",
                    item=dict(id="1", type="agent_message", text=str(i)),
                ),
                dict(type="turn.completed"),
            ]
            (self.work / f"turn-{i}.jsonl").write_text(
                "\n".join(map(json.dumps, events))
            )

        emit(1, "a")
        emit(2, "b")
        with self.assertRaises(ValueError):
            unpack(self.work, messages)
        emit(2, "a")
        _, transcript, final = unpack(self.work, messages)
        self.assertEqual(final, "2")
        self.assertEqual([r["text"] for r in transcript], ["draft", "1", "change", "2"])

    def test_diagnostic_with_quoted_source_line(self):
        events = [
            {"type": "thread.started", "thread_id": "a"},
            "quoted line from a diagnostic",
            {"detail": "untyped diagnostic"},
            {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": "done"},
            },
            {"type": "turn.completed"},
        ]
        (self.work / "turn-1.jsonl").write_text("\n".join(map(json.dumps, events)))
        calls, _, final = unpack(self.work, [{"content": "analyze"}])
        self.assertEqual((calls, final), ([], "done"))

    def test_jsonl_embedded_line_separator(self):
        from review import usage

        def legacy(folder, prices):
            return [
                json.loads(line)
                for line in (folder / "sessions/rollout-test.jsonl")
                .read_text()
                .splitlines()
            ]

        path = self.work / "sessions/rollout-test.jsonl"
        path.parent.mkdir()
        value = {"text": "a\u0085b\u2028c\u2029d"}
        original = json.dumps(value, ensure_ascii=False) + "\n"
        path.write_text(original)
        self.assertEqual(usage(self.work, legacy), [value])
        self.assertEqual(path.read_text(), original)
        path.write_text("{broken")
        with self.assertRaises(json.JSONDecodeError):
            usage(self.work, legacy)

    def test_capture_preserves_execute_bits(self):
        ws = self.work / "workspace"
        ws.mkdir()
        (ws / "script").write_text("#!/bin/sh\n")
        (ws / "script").chmod(0o755)
        (ws / "data").write_text("sample")
        snapshot(ws, self.work / "copy")
        self.assertEqual((self.work / "copy/script").stat().st_mode & 0o111, 0o111)
        self.assertEqual((self.work / "copy/data").stat().st_mode & 0o111, 0)

    def test_capture_ignores_links(self):
        ws = self.work / "ws"
        ws.mkdir()
        (ws / "redirect").symlink_to(self.work)
        (ws / "real").write_text("expected")
        snapshot(ws, self.work / "out")
        self.assertEqual([p.name for p in (self.work / "out").iterdir()], ["real"])
