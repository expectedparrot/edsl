"""Small authoring notation compiled to data-only WorkflowExpressions.

Python's parser supplies syntax nodes only. Nothing is evaluated as Python;
attributes, arbitrary calls, comprehensions and executable code are rejected.
"""

import ast
import json
from .definition import WorkflowExpression as E


def format_expression(expression):
    """Readable scoring formulas; unsupported syntax keeps its full definition."""
    if not isinstance(expression, E):
        return json.dumps(expression, ensure_ascii=False)
    op, args, options = expression.op, expression.args, expression.options
    if op == "literal" and not options:
        return json.dumps(args[0], ensure_ascii=False)
    symbols = {
        "add": "+",
        "subtract": "-",
        "multiply": "*",
        "divide": "/",
        "equals": "==",
        "at_most": "<=",
        "at_least": ">=",
    }
    if op in symbols and not options:
        return (
            f"({format_expression(args[0])} {symbols[op]} {format_expression(args[1])})"
        )
    if op in {"step_answer", "step_outputs"} and set(options) == {
        "step_name",
        "question_name",
    }:
        name = "answer" if op == "step_answer" else "answers"
        return f'{name}({json.dumps(options["step_name"])}, {json.dumps(options["question_name"])})'
    if op in {"submission_value", "submission_participant"} and not options:
        return "value" if op == "submission_value" else "participant"
    if (
        op in {"seeded_integer", "seeded_uniform"}
        and set(options) == {"key", "dependencies"}
        and options["dependencies"]
    ):
        values = [*args, options["key"], *options["dependencies"]]
        return op + "(" + ", ".join(json.dumps(v) for v in values) + ")"
    if op == "order_statistic" and set(options) == {"rank", "direction"}:
        return f'order_statistic({format_expression(args[0])}, {options["rank"]}, {json.dumps(options["direction"])})'
    if (
        op == "argmin_by"
        and options.get("ties") == "all"
        and set(options) == {"question_name", "ties"}
    ):
        source = args[0]
        if (
            isinstance(source, E)
            and source.op == "step_submissions"
            and set(source.options) == {"step_name"}
        ):
            return f'winners({json.dumps(source.options["step_name"])}, {json.dumps(options["question_name"])}, {format_expression(args[1])})'
    if op == "map_submissions" and set(options) == {"question_name"}:
        source = args[0]
        if (
            isinstance(source, E)
            and source.op == "step_submissions"
            and set(source.options) == {"step_name"}
        ):
            return f'map_answers({json.dumps(source.options["step_name"])}, {json.dumps(options["question_name"])}, {format_expression(args[1])})'
    functions = {
        "sum",
        "mean",
        "median",
        "minimum",
        "maximum",
        "range",
        "all_equal",
        "count_value",
        "if_else",
        "length",
        "contains",
        "absolute",
        "get_item",
    }
    if op in functions and not options:
        return (
            ("abs" if op == "absolute" else op)
            + "("
            + ", ".join(format_expression(a) for a in args)
            + ")"
        )
    return json.dumps(expression.to_dict(), ensure_ascii=False)


def parse_expression(text):
    yes, no = E("literal", (True,)), E("literal", (False,))

    def strings(nodes, count):
        if len(nodes) != count or any(
            not isinstance(n, ast.Constant) or not isinstance(n.value, str)
            for n in nodes
        ):
            raise ValueError("Source names must be quoted strings")
        return [n.value for n in nodes]

    def convert(node, mapped=False):
        if isinstance(node, ast.Name) and node.id in {"true", "false", "null"}:
            return E(
                "literal", ({"true": True, "false": False, "null": None}[node.id],)
            )
        if isinstance(node, ast.List):
            values = [convert(n, mapped) for n in node.elts]
            if any(v.op != "literal" for v in values):
                raise ValueError("Lists must contain literal data")
            return E("literal", ([v.args[0] for v in values],))
        if isinstance(node, ast.Dict):
            if any(
                not isinstance(k, ast.Constant) or not isinstance(k.value, str)
                for k in node.keys
            ):
                raise ValueError("Objects require literal string keys")
            keys = [k.value for k in node.keys]
            values = [convert(v, mapped) for v in node.values]
            if len(set(keys)) != len(keys) or any(v.op != "literal" for v in values):
                raise ValueError("Objects require unique keys and literal values")
            return E("literal", (dict(zip(keys, [v.args[0] for v in values])),))
        if isinstance(node, ast.Constant) and type(node.value) in (
            int,
            float,
            str,
            bool,
        ):
            return E("literal", (node.value,))
        if (
            isinstance(node, ast.Name)
            and node.id in {"value", "participant"}
            and mapped
        ):
            return E(
                "submission_value" if node.id == "value" else "submission_participant"
            )
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            if isinstance(node.operand, ast.Constant) and type(node.operand.value) in (
                int,
                float,
            ):
                return E("literal", (-node.operand.value,))
            return E("subtract", (0, convert(node.operand, mapped)))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return E("if_else", (convert(node.operand, mapped), no, yes))
        if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
            # Compile short-circuit Boolean conditions to existing data operators.
            result = E("if_else", (convert(node.values[-1], mapped), yes, no))
            for value in reversed(node.values[:-1]):
                test = convert(value, mapped)
                result = E(
                    "if_else",
                    (
                        (test, result, no)
                        if isinstance(node.op, ast.And)
                        else (test, yes, result)
                    ),
                )
            return result
        binary = {
            ast.Add: "add",
            ast.Sub: "subtract",
            ast.Mult: "multiply",
            ast.Div: "divide",
        }
        if isinstance(node, ast.BinOp) and type(node.op) in binary:
            return E(
                binary[type(node.op)],
                (convert(node.left, mapped), convert(node.right, mapped)),
            )
        comparisons = {ast.Eq: "equals", ast.LtE: "at_most", ast.GtE: "at_least"}
        negated = {ast.NotEq: "equals", ast.Lt: "at_least", ast.Gt: "at_most"}
        if (
            isinstance(node, ast.Compare)
            and len(node.ops) == 1
            and type(node.ops[0]) in negated
        ):
            comparison = E(
                negated[type(node.ops[0])],
                (convert(node.left, mapped), convert(node.comparators[0], mapped)),
            )
            return E("if_else", (comparison, no, yes))
        if (
            isinstance(node, ast.Compare)
            and len(node.ops) == 1
            and type(node.ops[0]) in comparisons
        ):
            return E(
                comparisons[type(node.ops[0])],
                (convert(node.left, mapped), convert(node.comparators[0], mapped)),
            )
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and not node.keywords
        ):
            name = node.func.id
            if name in {"seeded_integer", "seeded_uniform"} and len(node.args) >= 4:
                bounds = [convert(arg, mapped) for arg in node.args[:2]]
                if any(bound.op != "literal" for bound in bounds):
                    raise ValueError("Draw bounds must be literal numbers")
                key, *dependencies = strings(node.args[2:], len(node.args) - 2)
                if not key.strip() or any(not d.strip() for d in dependencies):
                    raise ValueError(
                        "Draw key and prerequisite steps must be non-empty"
                    )
                if len(set(dependencies)) != len(dependencies):
                    raise ValueError("Draw prerequisite steps must be unique")
                return E(
                    name,
                    tuple(b.args[0] for b in bounds),
                    {"key": key, "dependencies": dependencies},
                )
            if name == "order_statistic" and len(node.args) == 3:
                rank, direction = node.args[1:]
                if (
                    not isinstance(rank, ast.Constant)
                    or type(rank.value) is not int
                    or rank.value < 1
                    or not isinstance(direction, ast.Constant)
                    or direction.value not in {"largest", "smallest"}
                ):
                    raise ValueError(
                        'Use a positive integer rank and "largest" or "smallest"'
                    )
                return E(
                    "order_statistic",
                    (convert(node.args[0], mapped),),
                    {"rank": rank.value, "direction": direction.value},
                )
            if name in {"answer", "answers"}:
                step, question = strings(node.args, 2)
                return E(
                    "step_answer" if name == "answer" else "step_outputs",
                    options={"step_name": step, "question_name": question},
                )
            if name == "winners" and len(node.args) == 3:
                step, question = strings(node.args[:2], 2)
                return E(
                    "argmin_by",
                    (
                        E("step_submissions", options={"step_name": step}),
                        convert(node.args[2], mapped),
                    ),
                    {"question_name": question, "ties": "all"},
                )
            if name == "map_answers" and len(node.args) == 3 and not mapped:
                step, question = strings(node.args[:2], 2)
                return E(
                    "map_submissions",
                    (
                        E("step_submissions", options={"step_name": step}),
                        convert(node.args[2], True),
                    ),
                    {"question_name": question},
                )
            functions = {
                n: n
                for n in (
                    "sum",
                    "mean",
                    "median",
                    "minimum",
                    "maximum",
                    "range",
                    "all_equal",
                    "count_value",
                    "if_else",
                    "length",
                    "contains",
                    "get_item",
                )
            }
            functions["abs"] = "absolute"
            if name in functions:
                return E(functions[name], tuple(convert(n, mapped) for n in node.args))
        raise ValueError(
            f"Unsupported expression syntax: {ast.dump(node, include_attributes=False)}"
        )

    if len(text) > 10000:
        raise ValueError("Expression exceeds 10000 characters")
    try:
        return convert(ast.parse(text, mode="eval").body)
    except SyntaxError as exc:
        raise ValueError(
            f"Invalid expression syntax at line {exc.lineno}, "
            f"column {exc.offset}: {exc.msg}"
        ) from exc
    except RecursionError as exc:
        raise ValueError("Expression nesting is too deep") from exc
