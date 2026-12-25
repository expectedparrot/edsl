"""Memory for individual machines, lowered into ordinary EDSL expressions."""

from dataclasses import dataclass
import math

from ..dsl import (
    StateType as T,
    append,
    choose,
    exp,
    field,
    fold,
    local,
    map_sequence,
    record,
    state_field,
)


@dataclass(frozen=True)
class MemoryStream:
    """An append-only field with topical retrieval and traceable reflections.

    Times use the simulation's own units. Give every entry an importance
    between zero and ten. IDs are zero-based positions in this machine's log.
    """

    name: str = "memories"

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.isidentifier():
            raise ValueError("Use an identifier for the memory field")

    def state(self):
        entry = T.record(
            dict(
                id=T.integer(minimum=0),
                time=T.number(minimum=0),
                text=T.text(),
                topic=T.text(),
                importance=T.number(minimum=0, maximum=10),
                kind=T.text(),
                sources=T.sequence(T.integer(minimum=0)),
            )
        )
        return state_field(T.sequence(entry), [])

    def remember(
        self, text, *, at, topic, importance=1, kind="observation", evidence=None
    ):
        """Return an append effect. Evidence is a selection of prior entries."""
        sources = (
            []
            if evidence is None
            else map_sequence(
                evidence,
                item="memory_source",
                value_expr=local("memory_source").get("id"),
            )
        )
        return append(
            self.name,
            record(
                id=field(self.name).length(),
                time=at,
                text=text,
                topic=topic,
                importance=importance,
                kind=kind,
                sources=sources,
            ),
        )

    def recall(self, topic, *, now, limit=5, half_life=24.0):
        """Return top entries by topic match + importance/10 + time decay.

        Recency halves every half_life time units since creation. The view is
        pure, so reading it for diagnostics cannot affect subsequent choices.
        """
        if type(limit) is not int or limit <= 0:
            raise ValueError("Specify a positive integer memory limit")
        if type(half_life) not in (int, float) or not 0 < half_life < math.inf:
            raise ValueError("Specify a finite positive memory half-life")
        entry = local("memory_entry")
        recency = exp((entry.get("time") - now) * (math.log(2) / half_life))
        score = (
            choose(entry.get("topic") == topic, 1.0, 0.0)
            + entry.get("importance") / 10.0
            + recency
        )
        return (
            field(self.name)
            .sorted_by(item="memory_entry", key=score, descending=True)
            .taken(limit)
        )

    def pending_importance(self):
        """Total importance accumulated since the last reflection."""
        item = local("memory_entry")
        return fold(
            field(self.name),
            0.0,
            item="memory_entry",
            accumulator="total",
            accumulator_type=T.number(),
            body=choose(
                item.get("kind") == "reflection",
                0.0,
                local("total") + item.get("importance"),
            ),
        )
