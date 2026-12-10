"""CLI notation for native state expressions and types; no Python evaluation."""

import ast
import math
from . import dsl


CONSTRUCTORS = {
    name: getattr(dsl, name)
    for name in (
        "field",
        "arg",
        "constant",
        "current",
        "local",
        "record",
        "map_of",
        "choose",
        "reduce",
        "map_items",
        "filter_items",
        "map_sequence",
        "let",
        "fold",
        "iterate",
        "take",
        "seeded_integer",
        "seeded_order",
        "decimal_units",
        "round_ratio",
        "exp",
        "logsumexp",
        "decode_matrix",
    )
}
TYPES = {
    name: getattr(dsl.StateType, name)
    for name in (
        "any",
        "boolean",
        "text",
        "integer",
        "number",
        "choice",
        "rank",
        "optional",
        "sequence",
        "record",
        "map",
    )
}
OPERATORS = {
    "get",
    "at",
    "values",
    "length",
    "contains",
    "first",
    "drop_first",
    "append_value",
    "remove_value",
    "put_value",
    "strip",
    "casefold",
    "minimum",
    "concat",
}

AGGREGATES = {"sum": "sum", "mean": "mean", "maximum": "max"}

# Direct operators have no Python function signature to enforce their arity.
# Reject missing/ignored operands here instead of accepting a malformed machine
# and failing only when a participant reaches the affected transition.
OPERATOR_ARITIES = {
    "get": (2, 3),
    "at": (2, 2),
    "values": (1, 1),
    "length": (1, 1),
    "contains": (2, 2),
    "first": (2, 2),
    "drop_first": (1, 1),
    "append_value": (2, 2),
    "remove_value": (2, 2),
    "put_value": (3, 3),
    "strip": (1, 1),
    "casefold": (1, 1),
    "minimum": (2, None),
    "concat": (0, None),
}


def parse_expression(source, *, type_only=False):
    binary = {
        ast.Add: "add",
        ast.Sub: "subtract",
        ast.Mult: "multiply",
        ast.Div: "divide",
    }
    compares = {
        ast.Eq: "equals",
        ast.NotEq: "not_equals",
        ast.Lt: "less_than",
        ast.LtE: "at_most",
        ast.Gt: "greater_than",
        ast.GtE: "at_least",
    }

    def convert(node, type_context=False):
        if isinstance(node, ast.Constant) and type(node.value) in (
            str,
            int,
            float,
            bool,
            type(None),
        ):
            if isinstance(node.value, float) and not math.isfinite(node.value):
                raise ValueError("Numbers must be finite")
            return node.value
        if isinstance(node, ast.Name):
            if node.id in {"true", "false", "null"}:
                return {"true": True, "false": False, "null": None}[node.id]
            if type_context and node.id in {
                "any",
                "boolean",
                "text",
                "integer",
                "number",
            }:
                return TYPES[node.id]()
        if isinstance(node, (ast.List, ast.Tuple)):
            return [convert(v, type_context) for v in node.elts]
        if isinstance(node, ast.Dict):
            keys = [convert(k, False) for k in node.keys]
            if any(not isinstance(k, str) for k in keys) or len(set(keys)) != len(keys):
                raise ValueError("Objects require unique string keys")
            return dict(zip(keys, [convert(v, type_context) for v in node.values]))
        if (
            isinstance(node, ast.UnaryOp)
            and isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant)
            and type(node.operand.value) in (int, float)
        ):
            # Negative bounds and choice values are literals in the type grammar.
            return -convert(node.operand, type_context)
        if not type_context:
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
                value = convert(node.operand)
                return (
                    -value
                    if type(value) in (int, float)
                    else dsl.expr("subtract", 0, value)
                )
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
                return dsl.expr("not", convert(node.operand))
            if isinstance(node, ast.BinOp) and type(node.op) in binary:
                return dsl.expr(
                    binary[type(node.op)], convert(node.left), convert(node.right)
                )
            if (
                isinstance(node, ast.Compare)
                and len(node.ops) == 1
                and type(node.ops[0]) in compares
            ):
                return dsl.expr(
                    compares[type(node.ops[0])],
                    convert(node.left),
                    convert(node.comparators[0]),
                )
            if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
                op = "and" if isinstance(node.op, ast.And) else "or"
                values = [convert(v) for v in node.values]
                result = values[0]
                for value in values[1:]:
                    result = dsl.expr(op, result, value)
                return result
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name = node.func.id
            if any(k.arg is None for k in node.keywords):
                raise ValueError("Keyword unpacking is not supported")
            if len({k.arg for k in node.keywords}) != len(node.keywords):
                raise ValueError("Duplicate keyword")
            args = [convert(v, type_context) for v in node.args]
            kwargs = {k.arg: convert(k.value, type_context) for k in node.keywords}
            allowed = (
                {**TYPES, "constant": dsl.constant} if type_context else CONSTRUCTORS
            )
            if name in allowed:
                return allowed[name](*args, **kwargs)
            if not type_context and name in OPERATORS and not kwargs:
                low, high = OPERATOR_ARITIES[name]
                if len(args) < low or (high is not None and len(args) > high):
                    count = (
                        f"at least {low}"
                        if high is None
                        else str(low) if low == high else f"{low} or {high}"
                    )
                    hint = (
                        "; use minimum(a, b) for scalars; maximum(sequence) takes a sequence"
                        if name == "minimum"
                        else ""
                    )
                    raise ValueError(
                        f"{name} expects {count} positional arguments, got {len(args)}{hint}"
                    )
                if name == "get" and len(args) == 2:
                    args.append(None)
                return dsl.expr(name, *args)
            if (
                not type_context
                and name in AGGREGATES
                and len(args) == 1
                and not kwargs
            ):
                return dsl.reduce(AGGREGATES[name], args[0])
        raise ValueError(
            f"Unsupported state expression syntax: {ast.dump(node, include_attributes=False)}"
        )

    if len(source) > 20000:
        raise ValueError("Expression exceeds 20000 characters")
    try:
        value = convert(ast.parse(source, mode="eval").body, type_only)
    except SyntaxError as exc:
        raise ValueError(
            f"Invalid state expression syntax at line {exc.lineno}, "
            f"column {exc.offset}: {exc.msg}"
        ) from exc
    except RecursionError as exc:
        raise ValueError("State expression nesting is too deep") from exc
    if type_only and (not isinstance(value, dsl.Expr) or value.op != "type"):
        raise ValueError("Expected a state type such as number(minimum=0)")
    return value
