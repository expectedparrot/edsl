"""Regression checks for repeated disclosure experiments. All model calls are local stubs."""

import json

import pytest

from examples.multi_agent_experiments import repetitions
from examples.multi_agent_experiments.panel_analysis import (
    analyze,
    same_board,
    variation,
)
from examples.multi_agent_experiments.participants import baseline
from examples.multi_agent_experiments.runner import read, save


def test_disagreement_counts_are_within_problem():
    counts = variation(["A", "A", None], ["B", "B", "B"])
    assert counts["open"] == {"different": 2, "comparisons": 3}
    assert counts["sealed"] == {"different": 0, "comparisons": 3}
    assert counts["across"] == {"different": 9, "comparisons": 9}
    assert variation(["A", "B"], ["A", "B"])["across"]["different"] == 2


def test_same_board_groups_only_ordered_disclosures_within_each_problem_and_policy():
    row = dict(
        problem="0001",
        policy="open",
        round1="ABC",
        round2="ABD",
        ballots="AAA",
        winner="A",
    )
    rows = [
        row,
        dict(row, ballots="AAB"),
        dict(row, ballots="ABC", winner=None),
        dict(row, round2="BAD"),
        dict(row, problem="0002"),
        dict(row, policy="sealed"),
    ]
    assert same_board(rows) == {
        "matches": 3,
        "changed_ballots": 3,
        "changed_outcomes": 2,
    }


def test_resuming_partial_panel_and_replaying(tmp_path, monkeypatch):
    root = tmp_path / "out"
    calls = []

    def reply(driver, packet, model):
        if len(calls) == 4:
            raise RuntimeError("stop the first time")
        calls.append(packet)
        return json.dumps(baseline(packet))

    monkeypatch.setattr(repetitions, "model_action", reply)
    config = dict(
        problems=2, repeats=3, seed=42, driver="codex", model="stub", workers=1
    )
    with pytest.raises(RuntimeError, match="stop the first time"):
        repetitions.run_panel(root, **config)
    assert len(calls) == 4
    prefix = read(root / "repeat-01" / "disclosure" / "0000" / "open.json")
    assert len(prefix["events"]) == 4
    with pytest.raises(ValueError, match="original plan"):
        repetitions.run_panel(root, resume=True, **dict(config, seed=1))
    calls.append(None)
    repetitions.run_panel(root, resume=True, **dict(config, workers=2))
    assert len(calls) - 1 == 108
    repetitions.run_panel(root, resume=True, **config)
    assert len(calls) - 1 == 108
    assert (
        read(root / "repeat-01" / "disclosure" / "0000" / "open.json")["events"][:4]
        == prefix["events"]
    )
    summary = analyze(root)
    assert summary["attempts"] == 108
    assert summary["disagreement"]["open"] == {"different": 0, "comparisons": 6}
    assert summary["disagreement"]["across"]["comparisons"] == 18
    assert summary["identical_packets"]["round1"]["matches"] == 36
    sealed = summary["by_policy"]["sealed"]
    assert sealed["round1_all_favorites"] == 6
    assert sealed["round1_optimum_disclosures"] == 0
    assert sealed["later_speakers_reporting_favorite"] == 12
    assert sealed["identical_boards"]["matches"] == 6
    assert len((root / "committees.csv").read_text().splitlines()) == 13
    assert "__PANEL__" not in (root / "index.html").read_text()
    path = root / "repeat-02" / "disclosure" / "0001" / "sealed.json"
    log = read(path)
    log["events"][0]["request"]["view"]["private"]["A"] = 123
    save(path, log)
    with pytest.raises(ValueError, match="view mismatch"):
        analyze(root)
    with pytest.raises(ValueError, match="Input mismatch"):
        repetitions.run_panel(root, resume=True, **config)
    assert len(calls) - 1 == 108
