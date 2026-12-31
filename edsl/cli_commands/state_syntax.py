"""Discover the installed CLI expression vocabulary without constructing a game."""

import inspect
import click
from edsl.cli_shared import output, error, EXIT_USAGE
from edsl.sharedstate.expression_syntax import (
    CONSTRUCTORS,
    TYPES,
    OPERATORS,
    AGGREGATES,
)
from edsl.sharedstate.capabilities import REDUCERS

# These positional operators are interpreted directly, without Python constructors.
POSITIONAL = {
    "get": (
        "get(mapping, key, default=null)",
        "Map lookup; use at for sequence indexing.",
    ),
    "at": (
        "at(sequence, index)",
        "Zero-based sequence indexing; fails out of bounds. Guard with choose and length.",
    ),
    "first": (
        "first(sequence, default)",
        "First item, or default for an empty sequence.",
    ),
    "drop_first": ("drop_first(sequence)", "Sequence after its first item."),
    "values": ("values(mapping)", "Sequence of map values."),
    "length": ("length(collection)", "Number of items."),
    "contains": ("contains(collection, value)", "Membership; checks keys for a map."),
    "append_value": (
        "append_value(sequence, value)",
        "New sequence with value appended.",
    ),
    "remove_value": (
        "remove_value(sequence, value)",
        "New sequence without matching values.",
    ),
    "put_value": (
        "put_value(mapping, key, value)",
        "New map with the key inserted or replaced.",
    ),
    "strip": ("strip(text)", "Trim surrounding whitespace."),
    "casefold": ("casefold(text)", "Normalize text case."),
    "minimum": (
        "minimum(a, b, ...)",
        "Minimum of two or more scalar values; maximum instead accepts a sequence.",
    ),
    "concat": ("concat(...)", "Concatenate the text representations of all arguments."),
}
EXAMPLES = {
    "get": 'get({"A":12},"A",0)',
    "at": "at([12,8],1)",
    "first": "first([],null)",
    "let": 'let("bids",[12,8],maximum(local("bids")))',
    "map_items": 'map_items({"A":12},key="slot",value="bid",key_expr=local("slot"),value_expr=local("bid")*2)',
    "map_sequence": 'map_sequence([12,8],item="bid",value_expr=local("bid")*2)',
    "choose": "choose(length([])>0,at([],0),null)",
    "minimum": "minimum(12,8)",
    "maximum": "maximum([12,8])",
    "sort_records": 'reduce("sort_records",[{"bid":8,"slot":"B"},{"bid":12,"slot":"A"}],fields=["bid","slot"],descending=[true,false])',
    "seeded_integer": 'seeded_integer("demo",0,101,scope="group-1/round-1",key="value")',
    "choice": 'choice(["Accept","Reject"])',
}


def signature(name, function):
    sig = inspect.signature(function)
    # Annotations describe Python internals; the CLI accepts serializable expressions.
    sig = sig.replace(
        parameters=[
            p.replace(annotation=inspect.Parameter.empty)
            for p in sig.parameters.values()
        ],
        return_annotation=inspect.Signature.empty,
    )
    return (
        (name + str(sig))
        .replace("None", "null")
        .replace("True", "true")
        .replace("False", "false")
    )


def catalog():
    rows = []
    for kind, functions in (("expression", CONSTRUCTORS), ("type", TYPES)):
        for name, function in functions.items():
            rows.append(
                {"kind": kind, "name": name, "syntax": signature(name, function)}
            )
    for name in OPERATORS:
        syntax, note = POSITIONAL[name]
        rows.append(
            {"kind": "expression", "name": name, "syntax": syntax, "note": note}
        )
    for name, reducer in AGGREGATES.items():
        rows.append(
            {
                "kind": "expression",
                "name": name,
                "syntax": f"{name}(sequence)",
                "reducer": reducer,
            }
        )
    for name in REDUCERS:
        rows.append(
            {
                "kind": "reducer",
                "name": name,
                "syntax": f'reduce("{name}", collection, ...)',
                "note": "Reducer-specific keyword arguments may be required; this lists availability, not its full schema.",
            }
        )
    for row in rows:
        if row["name"] in EXAMPLES:
            row["example"] = EXAMPLES[row["name"]]
    return sorted(rows, key=lambda row: (row["kind"], row["name"]))


def register(state):
    @state.command("syntax")
    @click.option(
        "--name", help="Exact constructor, positional operator, type or reducer name."
    )
    @click.option("--kind", type=click.Choice(["expression", "type", "reducer"]))
    def syntax(name, kind):
        """List installed state-expression syntax, signatures and selected examples."""
        rows = [
            row
            for row in catalog()
            if (name is None or row["name"] == name)
            and (kind is None or row["kind"] == kind)
        ]
        if not rows:
            error(
                "USAGE_ERROR",
                "No matching state syntax entry",
                suggestion="Run ep state syntax without filters to list supported names.",
                exit_code=EXIT_USAGE,
            )
        output(
            {
                "entries": rows,
                "notes": [
                    "State expressions are serialized data parsed by an allowlist; no Python evaluation.",
                    "Signatures show parameter structure. Use literal JSON values or state expressions, never Python callbacks or argument unpacking.",
                    "Arithmetic + - * /, comparisons == != < <= > >=, and/or/not, and literal objects/lists are also supported.",
                    "Effects all read the pre-command snapshot. let binds local values within one expression.",
                    "choose evaluates only the selected branch. Guard empty sequences before at.",
                    "Native seeded_integer has an exclusive upper bound; workflow scoring has different syntax and draw semantics.",
                    "This catalog is for native state expressions, not workflow answer expressions.",
                ],
            }
        )
