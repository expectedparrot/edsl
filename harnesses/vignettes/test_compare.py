import csv
from pathlib import Path
import unittest

import compare
import paired


class ComparisonTest(unittest.TestCase):
    def test_pairing(self):
        a = dict(protocol="a", possible=10, earned=5, calls=8, errors=1, missed="count")
        b = dict(a, earned=10, calls=6, errors=0, missed="")
        (row,) = compare.compare({"count": a}, {"count": b})
        self.assertEqual(row["delta"], 5)
        self.assertEqual(row["missed_before"], "count")
        for other in ({}, {"else": b}, {"count": dict(b, protocol="b")}):
            with self.assertRaises(ValueError):
                compare.compare({"count": a}, other)

    def test_pair_repeats_preserve_case(self):
        a = dict(protocol="a", possible=10, earned=5, calls=8, errors=1, missed="count")
        b = dict(a, earned=10)
        old = [{"one": a, "two": b}, {"one": b, "two": a}]
        new = old[::-1]
        rows = paired.paired(old, new)
        self.assertEqual(len(rows), 4)
        self.assertEqual(paired.interval(rows, draws=100), (0, 0))
        with self.assertRaises(ValueError):
            paired.paired(old, new[:1])
        with self.assertRaises(ValueError):
            paired.paired([old[0], {"other": a}], [new[0], {"other": b}])

    def test_baseline_review_covers_every_loss_and_tool_error(self):
        history = Path(__file__).parent / "history"

        def rows(kind):
            with (history / f"2026-12-12-{kind}.csv").open() as f:
                return list(csv.DictReader(f))

        review = rows("review")
        cases = {
            r["case"]: r
            for r in rows("full")
            if int(r["tool_errors"]) or r["earned"] != r["possible"]
        }
        self.assertCountEqual([r["case"] for r in review], list(cases))
        for r in review:
            s = cases[r["case"]]
            self.assertEqual(int(r["lost"]), int(s["possible"]) - int(s["earned"]))
            self.assertEqual(bool(r["primary"] and r["finding"]), bool(int(r["lost"])))
            self.assertEqual(len(r["tool_events"].split()), int(s["tool_errors"]))
