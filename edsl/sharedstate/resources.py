"""Deterministic interpreter quotas, independent of host wall-clock speed.

These bound DSL work and JSON trees, not arbitrary registered Python callbacks.
"""

from contextvars import ContextVar
from dataclasses import dataclass, fields, is_dataclass
from functools import wraps


class ResourceLimitError(ValueError):
    """An operation exhausted a configured interpreter resource quota."""


@dataclass(frozen=True)
class ExecutionLimits:
    max_steps: int = 1_000_000
    max_ast_nodes: int = 100_000
    max_depth: int = 80
    max_collection_items: int = 10_000
    max_value_nodes: int = 100_000
    max_value_bytes: int = 8_000_000
    max_integer_bits: int = 4096

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{field.name} must be a positive integer")


class Budget:
    def __init__(self, limits):
        self.limits = limits
        self.steps = 0

    def check(self, resource, actual):
        maximum = getattr(self.limits, resource)
        if actual > maximum:
            raise _exceeded(resource, maximum)

    def charge(self, count=1):
        self.steps += count
        self.check("max_steps", self.steps)

    def tree(self, value, *, ast=False, start_depth=0):
        """Iterative walk: reject excessive depth before recursive interpreter work.

        JSON byte accounting is a conservative upper bound (including escaping),
        not a measurement of Python heap usage. Repeated references count again.

        This runs over every value an operation takes and returns, so the limits
        are read once and the checks are written inline. Each node is still
        checked against the same limits in the same order as ``charge`` and
        ``check`` would: steps, depth, node count, the node's own limit, bytes.
        """
        limits = self.limits
        max_steps = limits.max_steps
        max_depth = limits.max_depth
        nodes_limit = "max_ast_nodes" if ast else "max_value_nodes"
        max_nodes = getattr(limits, nodes_limit)
        max_items = limits.max_collection_items
        max_bits = limits.max_integer_bits
        max_bytes = limits.max_value_bytes
        pending = [(value, start_depth)]
        pop = pending.pop
        count = size = 0
        steps = self.steps
        try:
            while pending:
                item, depth = pop()
                count += 1
                steps += 1
                if steps > max_steps:
                    raise _exceeded("max_steps", max_steps)
                if depth > max_depth:
                    raise _exceeded("max_depth", max_depth)
                if count > max_nodes:
                    raise _exceeded(nodes_limit, max_nodes)
                if isinstance(item, str):
                    size += 2 + 6 * len(item)
                elif isinstance(item, bool) or item is None:
                    size += 5
                elif isinstance(item, int):
                    bits = item.bit_length()
                    if bits > max_bits:
                        raise _exceeded("max_integer_bits", max_bits)
                    size += max(1, bits) + 1
                elif isinstance(item, float):
                    size += 32
                elif isinstance(item, dict):
                    length = len(item)
                    if length > max_items:
                        raise _exceeded("max_collection_items", max_items)
                    size += 2 + 2 * length
                    depth += 1
                    pending.extend(
                        (child, depth) for pair in item.items() for child in pair
                    )
                elif isinstance(item, (tuple, list)):
                    length = len(item)
                    if length > max_items:
                        raise _exceeded("max_collection_items", max_items)
                    size += 2 + length
                    depth += 1
                    pending.extend((child, depth) for child in item)
                elif is_dataclass(item):
                    depth += 1
                    pending.extend(
                        (getattr(item, name), depth) for name in _field_names(item)
                    )
                if size > max_bytes:
                    raise _exceeded("max_value_bytes", max_bytes)
        finally:
            # As with charge(): the steps taken count even when a limit stops the walk.
            self.steps = steps
        return count, size


def _exceeded(resource, maximum):
    return ResourceLimitError(
        f"Machine resource limit {resource} exceeded ({maximum})"
    )


_FIELD_NAMES = {}


def _field_names(item):
    """The dataclass field names of item, remembered per class."""
    cls = type(item)
    if cls is type or isinstance(item, type):
        # A dataclass class rather than an instance: no caching, as before.
        return tuple(f.name for f in fields(item))
    names = _FIELD_NAMES.get(cls)
    if names is None:
        names = _FIELD_NAMES[cls] = tuple(f.name for f in fields(item))
    return names


_active_budget = ContextVar("machine_execution_budget", default=None)


def bounded_operation(method):
    """Nested interpreter calls share the outer budget; parallel calls do not."""

    @wraps(method)
    def run(self, *args, **kwargs):
        if _active_budget.get() is not None:
            return method(self, *args, **kwargs)
        budget = Budget(self.limits)
        token = _active_budget.set(budget)
        try:
            # Check all external trees before deepcopy, recursion or JSON encoding.
            for index, arg in enumerate(args):
                budget.tree(
                    arg,
                    ast=is_dataclass(arg)
                    or (method.__name__ == "_evaluate_standalone" and index == 0),
                )
            for name, arg in kwargs.items():
                budget.tree(
                    arg,
                    ast=is_dataclass(arg)
                    or (method.__name__ == "_evaluate_standalone" and name == "value"),
                )
            result = method(self, *args, **kwargs)
            budget.tree(result)
            return result
        finally:
            _active_budget.reset(token)

    return run


def check_machine_tree(machine):
    """Guard Machine.validate before serialization and recursive AST checks."""
    Budget(ExecutionLimits()).tree(machine, ast=True)


class BoundedCollection:
    """Account for a growing result before retaining each newly computed value."""

    def __init__(self, *, mapping=False):
        self.budget = _active_budget.get()
        self.value = {} if mapping else []
        self.nodes, self.size = 1, 2
        self.members = {}

    def _include(self, item, previous=(0, 0)):
        nodes, size = self.budget.tree(item, start_depth=1)
        self.nodes += nodes - previous[0]
        self.size += size - previous[1]
        self.budget.check("max_value_nodes", self.nodes)
        self.budget.check("max_value_bytes", self.size)
        return nodes, size

    def append(self, item):
        self.budget.check("max_collection_items", len(self.value) + 1)
        self._include((item,))  # Also accounts conservatively for separators.
        self.value.append(item)

    def put(self, key, item):
        self.budget.check(
            "max_collection_items", len(self.value) + (key not in self.value)
        )
        self.members[key] = self._include((key, item), self.members.get(key, (0, 0)))
        self.value[key] = item
