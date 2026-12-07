"""Design diagrams preserve policies and state timing without executing a survey."""

import shutil
from pathlib import Path

import pytest

from edsl import QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.interop.qsf import import_qsf
from edsl.surveys.extras.survey_flow_visualization import SurveyFlowVisualization
from edsl.utilities.graph_renderer import DiGraph
from tests.surveys.test_qsf_stratified_allocation import source


def survey(*names):
    return Survey([QuestionFreeText(question_name=n, question_text=n) for n in names])


def build(s, renderer="mermaid"):
    return SurveyFlowVisualization(s).build_graph(renderer)


def edges(g):
    return {(e.src, e.dst) for e in g._edges}


def test_nested_blocks_pages_and_unique_question_membership():
    s = survey("intro", "a1", "a2", "b1", "b2", "c", "end")
    s.randomize_question_order("A", ["a1", "a2"])
    s.randomize_block_order("inner", {"A": ["a1", "a2"], "B": ["b1", "b2"]})
    s.randomize_block_order("sections", {"AB": ["a1", "a2", "b1", "b2"], "C": ["c"]})
    s.question_groups['Page "B" / special'] = (3, 4)
    g = build(s)
    clusters = {c.id: c for c in g._subgraphs}
    q = {n.id: n for n in g._nodes}
    assert len(q) == len(g._nodes)
    page = clusters[q["Q3"].subgraph]
    assert page.label.startswith("Page group:")
    assert clusters[page.parent].label.startswith("Block: B")
    assert len([n for n in g._nodes if n.id.startswith("Q")]) == 7
    assert "Shuffle questions" in g.render().text
    assert "All permutations" in g.render().text
    assert any(c.parent is not None for c in clusters.values())
    assert all(e.label == "authored next" for e in g._edges if e.src == "Q0")
    assert build(Survey.from_dict(s.to_dict())).render().text == g.render().text


def test_crossing_page_is_membership_not_false_containment():
    s = survey("a", "b", "c", "d")
    s.randomize_question_order("pair", ["a", "b"])
    s.question_groups["crossing"] = (1, 2)
    g = build(s)
    assert any("overlapping membership" in n.label for n in g._nodes)
    assert ("page_0", "Q1") in edges(g) and ("page_0", "Q2") in edges(g)
    assert not any(c.id == "cluster_page_0" for c in g._subgraphs)


def test_sampling_and_answer_option_policies():
    q = QuestionMultipleChoice(
        question_name="pick",
        question_text="Pick",
        question_options=["A", "B", "Other"],
        option_sample_size=2,
    )
    s = Survey(
        [q, QuestionFreeText(question_name="other", question_text="Other")],
        questions_to_randomize=["pick"],
        options_to_pin={"pick": ["Other"]},
    )
    s.sample_questions(["pick", "other"], 1, required_questions=["pick"])
    g = build(s)
    labels = "\n".join(n.label for n in g._nodes)
    assert "Question sample: 1 of 2" in labels
    assert "Required (included in count): pick" in labels
    assert "Shuffle answer options" in labels and "Pinned options: ['Other']" in labels
    assert "Sample 2 answer options" in labels
    assert {(e.dst, e.label) for e in g._edges if e.src == "Sampling"} == {
        ("Q0", "required"),
        ("Q1", "eligible"),
    }


def test_first_skip_has_a_gate_and_block_exit_uses_block_header():
    s = survey("a", "b", "c", "end")
    s.add_skip_rule("a", "True")
    g = build(s)
    assert ("Start", "Gate0") in edges(g)
    assert ("Gate0", "Q1") in edges(g)
    assert ("Gate0", "Q0") in edges(g)
    s = survey("a", "b", "c", "end")
    s.randomize_question_order("items", ["a", "b"])
    s.add_block_exit_rule("items", "True", "end")
    g = build(s)
    jump = next(e for e in g._edges if "last presented" in e.label)
    assert jump.src == "block_0" and jump.dst == "Q3"


def test_conditional_allocation_diagram_is_read_only_and_skips_state(monkeypatch):
    s = import_qsf(source(), allocation_scope="diagram-test").as_survey(strict=True)
    original = s.to_dict()

    def forbidden(*args, **kwargs):
        raise AssertionError("Visualization must not draw or access state")

    from edsl.sharedstate import Runtime, SQLiteStateBackend

    monkeypatch.setattr(Survey, "draw_question_plan", forbidden)
    monkeypatch.setattr(Runtime, "execute", forbidden)
    monkeypatch.setattr(SQLiteStateBackend, "__init__", forbidden)
    g = build(s)
    nodes = {n.id: n for n in g._nodes}
    assert len([n for n in nodes if n.startswith("Machine")]) == 3
    assert "definitions, not live values" in g.render().text
    i = s.question_names.index("qsf_assignment")
    gate = f"Gate{i}"
    before = next(e.dst for e in g._edges if e.src == gate and e.label == "otherwise")
    assert "Before question" in nodes[before].label
    read = next(e.dst for e in g._edges if e.src == before and not e.label)
    assert "Read before question" in nodes[read].label
    assert (read, f"Q{i}") in edges(g)
    skip = next(e for e in g._edges if e.src == gate and e.label.startswith("Skip"))
    assert "gender.answer" in skip.label
    assert skip.dst.startswith("Gate") and skip.dst != gate
    assert all(
        not e.constraint for e in g._edges if e.label in ("atomic write", "read view")
    )
    assert "respondent_id ← agent.respondent_id" in nodes[before].label
    assert s.to_dict() == original
    assert build(Survey.from_dict(original)).render().text == g.render().text


@pytest.mark.parametrize("renderer", ["mermaid", "pydot"])
@pytest.mark.parametrize(
    "parents", [("missing", None), ("child", "parent"), ("parent", None)]
)
def test_renderer_rejects_invalid_cluster_trees(renderer, parents):
    if renderer == "pydot":
        pytest.importorskip("pydot")
    g = DiGraph(renderer=renderer)
    g.add_subgraph("parent", parent=parents[0])
    g.add_subgraph("child", parent=parents[1])
    with pytest.raises(ValueError):
        g.render()


def test_render_empty_survey_and_legacy_flat_groups():
    assert ("Start", "EndOfSurvey") in edges(build(Survey([])))
    s = survey("a", "b")
    s.question_groups["page"] = (0, 1)
    text = build(s).render().text
    assert "Page group: page" in text
    assert 'Q0 --->|"next"| Q1' in text


@pytest.mark.skipif(shutil.which("dot") is None, reason="Graphviz is optional")
def test_nested_graphviz_png(tmp_path):
    pytest.importorskip("pydot")
    s = survey("a", "b", "c")
    s.randomize_question_order("items", ["a", "b"])
    s.question_groups["page"] = (0, 1)
    result = build(s, "pydot").render()
    assert Path(result.png_path).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    result.save(str(tmp_path / "design.png"))
    assert (tmp_path / "design.png").stat().st_size > 100


def test_after_answer_writes_dynamic_scope_and_machine_diagram_compatibility():
    from edsl.sharedstate import SharedState, SharedStateMap, current
    from tests.sharedstate.test_state_model import activity_poll, ACTIVITIES
    from edsl.sharedstate.visualization import machine_graph

    machine = activity_poll()
    target = SharedStateMap(SharedState(poll=machine)).by(current.agent.family_id).poll
    q = QuestionMultipleChoice(
        question_name="activity",
        question_text="Choose",
        question_options=list(ACTIVITIES),
    )
    s = Survey(
        [target.read(), q, target.vote(voter=current.agent.name, activity=q.answer)]
    )
    g = build(s)
    nodes = {n.id: n for n in g._nodes}
    assert ("Start", "StateStep0") in edges(g)
    assert ("StateStep0", "Q0") in edges(g)
    assert ("Q0", "StateStep1") in edges(g)
    assert ("StateStep1", "EndOfSurvey") in edges(g)
    assert "After answer" in nodes["StateStep1"].label
    assert "Scope: agent.family_id" in nodes["Machine0"].label
    assert any(e.label == "activity.answer" for e in g._edges)
    assert "vote" in machine_graph(machine).render().text


def test_scale_and_matrix_row_policies():
    from edsl import QuestionLinearScale, QuestionMatrix

    scale = QuestionLinearScale(
        question_name="rating", question_text="Rate", question_options=[1, 2, 3]
    )
    matrix = QuestionMatrix(
        question_name="matrix",
        question_text="Rate each",
        question_options=[1, 2, 3],
        question_items=["A", "B"],
        randomize_items=True,
    )
    s = Survey([scale, matrix]).randomize_scale_direction("rating")
    labels = {n.id: n.label for n in build(s)._nodes}
    assert "Randomize scale direction" in labels["Q0"]
    assert "Shuffle matrix rows" in labels["Q1"]
