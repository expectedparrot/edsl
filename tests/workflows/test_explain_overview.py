"""Chain contraction preserves boundaries and never infers game semantics."""

from edsl.workflows.explain import explain_data, render_html
from edsl.workflows.explain_overview import chain_groups, render_overview
from edsl.workflows.templates import load_template


def row(name, parents=(), assigned=("A",), settled=()):
    return dict(
        name=name,
        after=list(parents),
        settled_after=list(settled),
        assigned=list(assigned),
        condition=None,
        writes=[],
        questions=[],
        metadata={},
    )


def test_fanout_fanin_and_assignment_changes_are_boundaries():
    steps = [
        row("start"),
        row("a", ["start"]),
        row("b", ["start"], ("B",)),
        row("aa", ["a"]),
        row("bb", ["b"], ("B",)),
        row("join", ["aa"], settled=["bb"]),
        row("other", ["join"], ("B",)),
    ]
    groups, edges = chain_groups(steps)
    assert groups == [["start"], ["a", "aa"], ["b", "bb"], ["join"], ["other"]]
    assert edges == [
        (0, 1, "after"),
        (0, 2, "after"),
        (1, 3, "after"),
        (2, 3, "settled_after"),
        (3, 4, "after"),
    ]


def test_definition_order_need_not_be_topological_and_conditions_are_retained():
    steps = [row("last", ["middle"]), row("first"), row("middle", ["first"])]
    steps[0]["condition"] = {"type": "expression"}
    assert chain_groups(steps) == ([["first", "middle", "last"]], [])


def test_cross_link_prevents_hiding_an_external_entry_to_a_chain():
    steps = [row("a"), row("b", ["a"]), row("c", ["b"], settled=["a"])]
    assert chain_groups(steps)[0] == [["a"], ["b"], ["c"]]


def test_continuous_market_overview_partitions_all_steps_and_keeps_edges():
    exp = load_template("continuous-asset-market").expand()
    before = exp.to_dict()
    steps = explain_data(exp)["steps"]
    groups, edges = chain_groups(steps)
    assert len(steps) == 246
    assert len(groups) == 18
    assert sorted(name for group in groups for name in group) == sorted(
        s["name"] for s in steps
    )
    owner = {name: i for i, group in enumerate(groups) for name in group}
    for s in steps:
        for kind in ("after", "settled_after"):
            for parent in s[kind]:
                source, target = owner[parent], owner[s["name"]]
                if source != target:
                    assert (source, target, kind) in edges
                else:
                    assert (
                        groups[target].index(s["name"])
                        == groups[source].index(parent) + 1
                    )
    html = render_html(exp)
    assert html.count('class="chain-link"') == 18
    assert html.count('class="chain-step-link"') == 246
    assert html.count('class="flow-link"') == 246
    assert 'id="full-flow"' in html
    assert exp.to_dict() == before


def test_small_and_uncompressible_workflows_keep_existing_ledger():
    assert render_overview([row("only")]) == ""
    assert render_overview([row(str(i), assigned=(str(i),)) for i in range(50)]) == ""


def test_chain_names_are_escaped_even_in_template_attributes():
    steps = [row("start", assigned=("everyone",))]
    bad = '<img src=x onerror="alert(1)">'
    for lane in ["A", "B"]:
        parent = "start"
        for i in range(20):
            name = lane + str(i) + bad
            steps.append(row(name, [parent], (lane,)))
            parent = name
    steps.append(row("end", [steps[20]["name"], steps[40]["name"]], ("everyone",)))
    html = render_overview(steps)
    assert 'class="chain-overview"' in html
    assert "<img" not in html
    assert "&lt;img" in html
    assert "&quot;alert(1)&quot;" in html


def test_join_followed_by_fork_remains_two_visible_junctions():
    steps = [
        row("a"),
        row("b"),
        row("join", ["a", "b"]),
        row("fork", ["join"]),
        row("c", ["fork"]),
        row("d", ["fork"]),
    ]
    assert chain_groups(steps)[0] == [[s["name"]] for s in steps]


def test_state_sources_use_portable_references_and_keep_definitions_once():
    exp = load_template("continuous-asset-market").expand({"action_limit": 4})
    original = exp.to_dict()
    data = explain_data(exp)
    assert data["state_definitions"] == original["workflow"]["state_definitions"]
    for step, portable in zip(data["steps"], original["workflow"]["steps"]):
        assert step["source"] == portable
        assert step["reads"] == portable["reads"]
        assert step["writes"] == portable["writes"]
        for op in step["reads"] + step["writes"]:
            assert set(op["definition"]) == {"$state_definition"}
            assert op["definition"]["$state_definition"] in data["state_definitions"]
    html = render_html(exp)
    assert "Shared definitions referenced by $state_definition" in html
    # Guard against re-embedding the complete machine for each operation.
    import json

    assert len(html.encode()) < 10 * len(json.dumps(original).encode())
    assert exp.to_dict() == original
