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
        # Only enabled during one prepared, callback-free operation.
        self.read_sizes = None
        self._retained_nodes = self._retained_bytes = 0
        self._last = None

    def check(self, resource, actual):
        maximum = getattr(self.limits, resource)
        if actual > maximum:
            raise _exceeded(resource, maximum)

    def charge(self, count=1):
        self.steps += count
        self.check("max_steps", self.steps)

    def replay(self, steps):
        """Charge a previously checked walk up to the first excess step."""
        self.steps += steps
        if self.steps > self.limits.max_steps:
            self.steps = self.limits.max_steps + 1
            raise _exceeded("max_steps", self.limits.max_steps)

    def evaluated(self, value):
        """Account for a read-only expression result, charging every use."""
        sizes = self.read_sizes
        if sizes is None:
            self.tree(value)
            return
        if type(value) not in (list, dict, tuple):
            self._last = (value, *self._measure(value))
            return
        key = id(value)
        known = sizes.get(key)
        if known is not None:
            self.replay(known[1])
            self._last = known
            return
        nodes, size, depth = self._measure(value)
        # A fold can create many temporary lists. Bound the amount kept
        # alive for reuse, even if the final accumulator is tiny.
        if (
            self._retained_nodes + nodes > self.limits.max_value_nodes
            or self._retained_bytes + size > self.limits.max_value_bytes
        ):
            sizes.clear()
            self._retained_nodes = self._retained_bytes = 0
        self._last = sizes[key] = (value, nodes, size, depth)
        self._retained_nodes += nodes
        self._retained_bytes += size

    def entry(self, pair):
        """Reuse a measured value inside an append or put. Fall back to the
        full walk near any limit to preserve failure order and step count.
        """
        # The collection builder normally inserts the value just evaluated.
        if self._last is not None and self._last[0] is pair[-1]:
            _, nodes, size, depth = self._last
            width = len(pair)
            if width == 1 or (width == 2 and type(pair[0]) is str):
                nodes += width
                size += 3 if width == 1 else 6 + 6 * len(pair[0])
                limits = self.limits
                if (
                    depth + 2 <= limits.max_depth
                    and width <= limits.max_collection_items
                    and nodes <= limits.max_value_nodes
                    and size <= limits.max_value_bytes
                    and self.steps + nodes <= limits.max_steps
                ):
                    self.steps += nodes
                    return nodes, size
        return self.tree(pair, start_depth=1)

    def tree(self, value, *, ast=False, start_depth=0):
        nodes, size, _ = self._measure(value, ast=ast, start_depth=start_depth)
        return nodes, size

    def _measure(self, value, *, ast=False, start_depth=0):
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
        count = size = deepest = 0
        steps = self.steps
        try:
            while pending:
                item, depth = pop()
                if depth > deepest:
                    deepest = depth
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
        return count, size, deepest


def _exceeded(resource, maximum):
    return ResourceLimitError(f"Machine resource limit {resource} exceeded ({maximum})")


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
                if index == 0 and (cached := self._prepared.get(id(arg))) is not None:
                    # The private machine snapshot was checked against these
                    # limits at preparation. Dynamic arguments are still walked.
                    budget.replay(cached[1])
                    budget.read_sizes = {}
                    continue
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
        nodes, size = self.budget.entry(item)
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
