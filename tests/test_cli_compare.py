import gzip
import json

from click.testing import CliRunner

from edsl import Agent, AgentList, Scenario, ScenarioList, Survey
from edsl.__main__ import app
from edsl.base.git_accessor import GitBackedInstanceAccessor


def compare(*args, code=0):
    result = CliRunner().invoke(app, ["compare", *map(str, args)])
    assert result.exit_code == code, result.output
    return json.loads(result.stdout)


def test_complete_objects_across_histories_and_formats(tmp_path, monkeypatch):
    def forbid_sync(*args, **kwargs):
        raise AssertionError("Compared a remote copy")

    monkeypatch.setattr(
        GitBackedInstanceAccessor, "_coop_pull_if_remote_updated", forbid_sync
    )
    names = ["007", "07", "K9", "K19"]

    def panel(template):
        return AgentList(
            [
                Agent(
                    name=name,
                    traits={"role": "pilot", "desk": "A"},
                    traits_presentation_template=(
                        template if name == "K19" else "{{ role }}"
                    ),
                )
                for name in names
            ]
        )

    reference, identical, changed = (
        tmp_path / n for n in ("master.ep", "copy.ep", "other.json.gz")
    )
    approved = panel("{{ role }}")
    revised = panel("{{ desk }}")
    approved.git.save(reference, sync_coop=False)
    revised.git.save(identical, sync_coop=False)
    approved.git.save(identical, sync_coop=False)
    assert reference.read_bytes() != identical.read_bytes()
    with gzip.open(changed, "wt") as f:
        json.dump(revised.to_dict(), f)
    inputs = [p.read_bytes() for p in (reference, identical, changed)]
    report = compare(reference, identical, changed)["data"]
    assert not report["all_match"]
    same, different = report["comparisons"]
    assert same["matches"] and same["difference_count"] == 0
    expected = {
        "path": ["agent_list", 3, "traits_presentation_template"],
        "agent_names": {"reference": "K19", "candidate": "K19"},
        "before": "{{ role }}",
        "after": "{{ desk }}",
    }
    assert expected in different["differences"]
    assert not different["matches"] and not different["truncated"]
    assert different["path"] == str(changed)
    assert [p.read_bytes() for p in (reference, identical, changed)] == inputs


def test_counts_types_missing_keys_and_order(tmp_path):
    a = tmp_path / "approved.json"
    b = tmp_path / "partner.json"
    left = [{"flag": True, "label": None, "order": ["A", "B"]}, {"long": "a" * 300}]
    right = [{"order": ["B", "A"], "flag": 1, "extra": None}, {"long": "a" * 299 + "b"}]
    for rows, path in [(left, a), (right, b)]:
        path.write_text(json.dumps(ScenarioList([Scenario(r) for r in rows]).to_dict()))
    one = compare(a, b, "--max-differences", 1)["data"]["comparisons"][0]
    assert (
        one["difference_count"] == 6
        and len(one["differences"]) == 1
        and one["truncated"]
    )
    failed = compare(a, b, "--require-match", "--max-differences", 0, code=5)["error"]
    bounded = failed["details"][0]["comparisons"][0]
    assert failed["code"] == "DEFINITION_MISMATCH" and bounded["differences"] == []
    assert bounded["difference_count"] == 6 and bounded["truncated"]
    changes = compare(a, b)["data"]["comparisons"][0]["differences"]
    assert any(
        c["path"][-1] == "extra" and c["after"] is None and "before" not in c
        for c in changes
    )
    assert any(
        c["path"][-1] == "label" and c["before"] is None and "after" not in c
        for c in changes
    )
    assert any(
        c["path"][-1] == "flag" and c["before"] is True and type(c["after"]) is int
        for c in changes
    )
    large = next(c for c in changes if c["path"][-1] == "long")
    assert large["before"]["length"] == 300 and len(large["before"]["preview"]) < 300
    assert compare(a, a, "--require-match")["data"]["all_match"]


def test_different_classes_and_malformed_input(tmp_path):
    first, other = tmp_path / "survey.ep", tmp_path / "agents.ep"
    Survey.example().git.save(first, sync_coop=False)
    AgentList([]).git.save(other, sync_coop=False)
    check = compare(first, other)["data"]["comparisons"][0]
    assert not check["matches"] and check["difference_count"] == 1
    assert check["differences"][0] == {
        "path": [],
        "before_type": "Survey",
        "after_type": "AgentList",
    }
    other.write_bytes(b"not an EDSL package")
    assert compare(first, other, code=5)["error"]["code"] == "COMPARE_INPUT_ERROR"
