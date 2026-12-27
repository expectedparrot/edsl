"""Generate the route table and OpenAPI contract from compiled machines."""

from __future__ import annotations

import hashlib
import json
import re

from .dsl import Expr, Machine


def _record(properties, extra=False):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": extra,
    }


def _schema(node: Expr, constants: dict) -> dict:
    """Describe static constraints. State-dependent expressions run on the server."""
    kind, opts = node.args[0], node.kwargs

    def nested(item):
        return _schema(item, constants)

    def literal(key):
        value = opts.get(key)
        if isinstance(value, Expr):
            if value.op == "ref" and value.kwargs["namespace"] == "constant":
                return constants[value.kwargs["name"]]
            return None
        return value

    if kind == "any":
        return {}
    if kind == "optional":
        return {"anyOf": [nested(opts["item"]), {"type": "null"}]}
    if kind == "sequence":
        return {"type": "array", "items": nested(opts["item"])}
    if kind == "record":
        return _record(
            {k: nested(v) for k, v in opts["fields"].items()}, opts["allow_extra"]
        )
    if kind == "map":
        return {
            "type": "object",
            "propertyNames": nested(opts["key"]),
            "additionalProperties": nested(opts["value"]),
        }
    if kind in ("choice", "rank"):
        options = literal("options")
        static = isinstance(options, (tuple, list)) and not any(
            isinstance(item, Expr) for item in options
        )
        choice = {"enum": options} if static and options else {}
        if kind == "choice":
            return choice
        schema = {"type": "array", "items": choice, "uniqueItems": True}
        if static:
            schema["minItems"] = schema["maxItems"] = len(options)
        return schema
    schema = {"type": "string" if kind == "text" else kind}
    if kind == "integer":
        schema["format"] = "int64"
    for key in ("minimum", "maximum"):
        bound = literal(key)
        if isinstance(bound, (int, float)):
            schema[key] = bound
    return schema


def _content(schema):
    return {"application/json": {"schema": schema}}


def _route_name(name):
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", name):
        raise ValueError(
            f"Unsupported server route name {name!r}. Use letters, digits, _, . or -."
        )
    return name


def openapi(machines: dict[str, Machine]) -> dict:
    """The HTTP server registers only operations declared here."""
    definition = json.dumps({k: v.to_dict() for k, v in machines.items()})
    version = hashlib.sha256(definition.encode()).hexdigest()
    text = {"type": "string"}
    boolean = {"type": "boolean"}
    event = _record(
        {
            "status": {"enum": ["applied", "noop", "rejected"]},
            "reason_code": {"type": ["string", "null"]},
            "changed": boolean,
        }
    )
    error = {
        "description": "Request failed",
        "content": _content(_record({"error": text})),
    }
    paths = {}
    session = "/sessions/{id}"

    def add(method, path, title, schema, *, machine=None, op="create", command=None):
        params = []
        if machine is not None:
            params.append(
                {
                    "name": "id",
                    "in": "path",
                    "required": True,
                    "schema": {"type": "string", "format": "uuid"},
                }
            )
        if op in ("execute", "render_view"):
            params.append(
                {
                    "name": "X-EDSL-Current",
                    "in": "header",
                    "schema": text,
                    "description": "JSON object of trusted current context, e.g. respondent_id.",
                }
            )
        # Names stay stable when new commands are added to an existing machine.
        identifier = op if command is None else f"execute.{command}"
        if machine is not None and len(machines) > 1:
            identifier = f"{machine}.{identifier}"
        operation = {
            "summary": title,
            "operationId": identifier,
            "x-edsl-operation": op,
            "parameters": params,
            "responses": {
                "201" if op == "create" else "200": {
                    "description": title,
                    "content": _content(schema),
                },
                "401": {**error, "description": "Bearer token required"},
                "default": error,
            },
        }
        if machine is not None:
            operation["x-edsl-machine"] = machine
            operation["tags"] = [machine]
            operation["responses"]["404"] = {**error, "description": "Unknown session"}
            operation["responses"]["422"] = {
                **error,
                "description": "Invalid inputs or evaluation failed",
            }
        if op in ("execute", "close_result"):
            operation["responses"]["409"] = {
                **error,
                "description": "Session closed or not ready to finish",
            }
        if command is not None:
            operation["responses"]["415"] = {
                **error,
                "description": "Expected application/json",
            }
            spec = machines[machine]
            cmd = spec.commands[command]
            operation["x-edsl-command"] = command
            inputs = _record(
                {k: _schema(v, spec.constants) for k, v in cmd.inputs.items()}
            )
            operation["requestBody"] = {"required": True, "content": _content(inputs)}
            codes = sorted(
                {e.options["code"] for e in cmd.effects if e.op in ("assert", "reject")}
            )
            operation["description"] = (
                "Check status even on HTTP 200. Dynamic constraints are evaluated at runtime."
            )
            if codes:
                operation["description"] += (
                    " Rejection codes include " + ", ".join(codes) + "."
                )
        paths[path] = {method: operation}

    add(
        "post",
        "/sessions",
        "Create an independent session",
        _record({"id": {"type": "string", "format": "uuid"}}),
    )
    for key, machine in machines.items():
        prefix = (
            session if len(machines) == 1 else f"{session}/machines/{_route_name(key)}"
        )
        add(
            "get",
            prefix + "/view",
            "Read the current view",
            _record({k: {} for k in machine.view}),
            machine=key,
            op="render_view",
        )
        add(
            "get",
            prefix + "/complete",
            "Check completion",
            _record({"complete": boolean, "closed": boolean}),
            machine=key,
            op="complete",
        )
        add(
            "post",
            prefix + "/finish",
            "Run close effects once after completion",
            event,
            machine=key,
            op="close_result",
        )
        for name in machine.commands:
            add(
                "post",
                prefix + "/commands/" + _route_name(name),
                name,
                event,
                machine=key,
                op="execute",
                command=name,
            )
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "EDSL · " + ", ".join(machines),
            "version": version,
            "description": "Trusted host API. Send participant context as JSON in X-EDSL-Current. All session operations require a server token.",
        },
        "security": [{"bearer": []}],
        "components": {
            "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}}
        },
        "paths": paths,
    }
