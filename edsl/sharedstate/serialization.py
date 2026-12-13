"""Document-scoped shared definitions; standalone state references stay inline.

The tables contain only validated native SharedState data. Context variables keep
nested serialization and concurrent callers isolated, without a process-wide
identity cache that could conceal edits to mutable definition data.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Mapping

from edsl._data_contracts import canonical_data

_writer = ContextVar("edsl_state_definition_writer", default=None)
_reader = ContextVar("edsl_state_definition_reader", default=None)


class DefinitionTable:
    def __init__(self):
        self.definitions = {}
        self.identities = {}
        self.contents = {}

    def encode(self, definition):
        identity = id(definition)
        if identity not in self.identities:
            data = definition.to_dict()
            encoded = canonical_data(data)
            if encoded not in self.contents:
                name = f"state_{len(self.definitions)}"
                self.contents[encoded] = name
                self.definitions[name] = data
            self.identities[identity] = self.contents[encoded]
        return {"$state_definition": self.identities[identity]}


@contextmanager
def writing_definitions(*, inline=False):
    table = DefinitionTable()
    token = _writer.set(None if inline else table)
    try:
        yield table
    finally:
        _writer.reset(token)


def encode_definition(definition):
    table = _writer.get()
    return definition.to_dict() if table is None else table.encode(definition)


class DefinitionReader:
    def __init__(self, definitions):
        if not isinstance(definitions, Mapping) or any(
            not isinstance(name, str) for name in definitions
        ):
            raise ValueError("state_definitions must be a named mapping")
        self.contents = {}
        self.definitions = {
            name: self.inline(data) for name, data in definitions.items()
        }

    def inline(self, data):
        from .model import SharedState

        encoded = canonical_data(data)
        if encoded not in self.contents:
            self.contents[encoded] = SharedState.from_dict(data)
        return self.contents[encoded]


@contextmanager
def reading_definitions(definitions):
    table = DefinitionReader(definitions)
    token = _reader.set(table)
    try:
        yield table
    finally:
        _reader.reset(token)


def decode_definition(data):
    table = _reader.get()
    if isinstance(data, Mapping) and "$state_definition" in data:
        name = data.get("$state_definition")
        if (
            set(data) != {"$state_definition"}
            or not isinstance(name, str)
            or table is None
            or name not in table.definitions
        ):
            raise ValueError("Unknown or invalid shared-state definition reference")
        return table.definitions[name]
    if table is not None:
        return table.inline(data)
    from .model import SharedState

    return SharedState.from_dict(data)
