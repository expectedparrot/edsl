"""Read-only survey design diagrams, with grouping, policies, and state steps."""

import html
import re
import textwrap
from typing import Optional, TYPE_CHECKING

from edsl.surveys.base import EndOfSurvey
from .flow_structure import StateNodes, add_containers

if TYPE_CHECKING:
    from edsl.surveys.survey import Survey


def _question_label(question, survey):
    text = html.unescape(re.sub(r"<[^>]*>", "", question.question_text or ""))
    text = textwrap.fill(textwrap.shorten(text, width=180, placeholder="…"), width=48)
    name = question.question_name
    label = f"{name}\n{question.question_type.replace('_', ' ').title()}\n{text}"
    if name in survey.questions_to_randomize:
        label += "\nShuffle answer options"
    if name in survey.options_to_pin:
        label += f"\nPinned options: {survey.options_to_pin[name]}"
    count = getattr(question, "option_sample_size", None)
    if count is not None:
        label += f"\nSample {count} answer options"
    if getattr(question, "randomize_items", False):
        label += "\nShuffle matrix rows"
    scale = survey.scale_direction_randomization
    if scale and name in scale["questions"]:
        label += "\nRandomize scale direction"
    return label


class SurveyFlowVisualization:
    """Show authored structure, not a sampled interview or live machine state."""

    def __init__(self, survey: "Survey", scenario=None, agent=None):
        self.survey = survey
        self.scenario = scenario or {}
        self.agent = agent

    def show_flow(self, filename: Optional[str] = None, renderer: Optional[str] = None):
        """Render a design diagram with Mermaid or pydot/Graphviz.

        Page groups, nested order blocks, sampling, routing, and anchored state
        operations are read from the saved Survey. No draws or state commands
        execute. Arrows describe authored order; policies may reorder or omit
        questions at execution time.
        """
        return self.build_graph(renderer=renderer).show(filename=filename)

    def build_graph(self, renderer=None):
        """Build a DiGraph for rendering/export without displaying a window."""
        from edsl.utilities.graph_renderer import DiGraph

        survey = self.survey
        graph = DiGraph(renderer=renderer)
        names = survey.question_names
        ids = {name: f"Q{i}" for i, name in enumerate(names)}
        containers, block_ids = add_containers(graph, survey)
        state = StateNodes(graph, ids)
        before = {}
        after = {}
        for rule in survey.rule_collection.non_default_rules:
            (before if rule.before_rule else after).setdefault(
                rule.current_q, []
            ).append(rule)

        graph.add_node(
            "Start",
            label="Survey design\nAuthored order; policies may shuffle, sample, or skip\nDashed links: policy, data, or shared-state dependency",
            shape="stadium",
            fill_color="lightgrey",
        )
        graph.add_node(
            "EndOfSurvey",
            label="End of Survey",
            shape="stadium",
            fill_color="lightgrey",
        )
        entries, exits = {}, {}
        for index, question in enumerate(survey.questions):
            name, node = question.question_name, ids[question.question_name]
            cluster = containers.get(name)
            chain = []
            if index in before:
                gate = f"Gate{index}"
                graph.add_node(
                    gate,
                    label=f"Before {name}\nCheck skip rules in order",
                    shape="diamond",
                    fill_color="lightyellow",
                    subgraph=cluster,
                )
                chain.append(gate)
            for step in survey._state_before_writes.get(name, []):
                chain.append(state.add(step, "Before question", cluster))
            for step in survey._state_reads.get(name, []):
                chain.append(state.add(step, "Read before question", cluster))
            graph.add_node(
                node,
                label=_question_label(question, survey),
                shape="box",
                subgraph=cluster,
            )
            chain.append(node)
            for step in survey._state_writes.get(name, []):
                chain.append(state.add(step, "After answer", cluster))
            entries[index], exits[index] = chain[0], chain[-1]
            for src, dst in zip(chain, chain[1:]):
                graph.add_edge(
                    src, dst, label="otherwise" if src == f"Gate{index}" else ""
                )

        graph.add_edge("Start", entries.get(0, "EndOfSurvey"))
        randomized = bool(survey.question_order["blocks"] or survey.question_sampling)
        for index in range(len(names)):
            graph.add_edge(
                exits[index],
                entries.get(index + 1, "EndOfSurvey"),
                label="authored next" if randomized else "next",
                color="grey" if randomized else None,
            )

        def target(rule):
            return (
                entries.get(rule.next_q, "EndOfSurvey")
                if rule.next_q != EndOfSurvey
                else "EndOfSurvey"
            )

        for index, rules in before.items():
            for position, rule in enumerate(rules, 1):
                graph.add_edge(
                    f"Gate{index}",
                    target(rule),
                    label=f"Skip {position}: {rule.expression}",
                    color="darkgreen",
                    constraint=False,
                )
        for index, rules in after.items():
            for rule in rules:
                origin = exits[index]
                label = rule.expression
                if rule.block_exit:
                    block = next(
                        (
                            b
                            for b in survey.question_order["blocks"]
                            if b["method"] == "permute"
                            and b["questions"][-1] == names[index]
                        ),
                        None,
                    )
                    if block:
                        origin = block_ids[block["name"]]
                        label = "After last presented block member: " + label
                graph.add_edge(
                    origin, target(rule), label=label, color="blue", constraint=False
                )

        sampling = survey.question_sampling
        if sampling:
            required = sampling["required_questions"]
            label = f"Question sample: {sampling['sample_size']} of {len(sampling['eligible_questions'])}\nWithout replacement"
            label += "\nRequired (included in count): " + (
                ", ".join(required) or "none"
            )
            graph.add_node(
                "Sampling", label=label, shape="hexagon", fill_color="lightyellow"
            )
            for name in sampling["eligible_questions"]:
                graph.add_edge(
                    "Sampling",
                    ids[name],
                    label="required" if name in required else "eligible",
                    style="dotted",
                    color="orange",
                )
        self._add_references(graph, ids)
        return graph

    def _add_references(self, graph, ids):
        """Keep parameter/data dependencies distinct from navigation arrows."""
        params = {}
        for question in self.survey.questions:
            for param in sorted(getattr(question, "detailed_parameters", ())):
                source, _, kind = param.partition(".")
                if source == "shared_state":
                    # The anchored read operation already shows this dependency.
                    continue
                if source in ids:
                    graph.add_edge(
                        ids[source],
                        ids[question.question_name],
                        label=param,
                        style="dashed",
                        color="purple",
                        constraint=False,
                    )
                elif source in {"agent", "scenario", "persona"} or not kind:
                    if param not in params:
                        node = f"Parameter{len(params)}"
                        params[param] = node
                        label = (
                            (
                                "Agent trait"
                                if source in {"agent", "persona"}
                                else "Scenario input"
                            )
                            + "\n"
                            + param
                        )
                        graph.add_node(
                            node,
                            label=label,
                            shape="stadium",
                            fill_color=(
                                "lightpink"
                                if source in {"agent", "persona"}
                                else "lightgrey"
                            ),
                        )
                    graph.add_edge(
                        params[param], ids[question.question_name], style="dotted"
                    )
