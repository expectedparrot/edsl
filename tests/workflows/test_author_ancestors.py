"""Repeated parallel blocks must not enumerate every path through the graph."""

import pytest
import edsl.cli_commands.orchestration_author as author


def test_repeated_parallel_blocks_visit_each_ancestor_once(monkeypatch):
    rows = [{"name": "start", "after": []}]
    previous = ["start"]
    for block in range(20):
        current = []
        for worker in range(4):
            name = f"b{block}-w{worker}"
            rows.append({"name": name, "after": previous})
            current.append(name)
        previous = current
    target = {"name": "next", "after": [], "settled_after": previous}
    original = author.named
    visits = []

    def bounded_named(values, name):
        visits.append(name)
        assert len(visits) <= len(
            rows
        ), "Ancestry traversal revisited shared predecessors"
        return original(values, name)

    monkeypatch.setattr(author, "named", bounded_named)
    assert author.ancestors({"steps": rows}, target) == {r["name"] for r in rows}
    assert len(visits) == len(rows)


def test_long_chain_does_not_depend_on_python_recursion_limit():
    rows = [
        {"name": str(i), "after": ([] if i == 0 else [str(i - 1)])} for i in range(1200)
    ]
    assert len(author.ancestors({"steps": rows}, rows[-1])) == 1199


def test_missing_ancestor_reports_its_name():
    with pytest.raises(ValueError, match="missing"):
        author.ancestors({"steps": []}, {"name": "next", "after": ["missing"]})


def test_cycle_back_to_target_reports_the_cycle():
    row = {"name": "a", "after": ["b"]}
    with pytest.raises(ValueError, match="Cyclic workflow dependency: a"):
        author.ancestors({"steps": [row, {"name": "b", "after": ["a"]}]}, row)
