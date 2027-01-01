import datetime
import decimal
import numbers
import uuid
from collections.abc import Mapping, Sequence, Set

from RestrictedPython import compile_restricted, safe_globals
from RestrictedPython.Guards import (
    safe_builtins,
    safer_getattr,
    guarded_iter_unpack_sequence,
)


def guarded_iter(obj, allowed_types=(list, tuple, set, dict, range)):
    """Ensures iteration is only performed on safe, allowable types."""
    if not isinstance(obj, allowed_types):
        raise TypeError(f"Iteration over {type(obj).__name__} not allowed.")
    return iter(obj)


class FunctionAForbiddenAttributeException(Exception):
    """Exception for errors during function execution when forbidden key is used."""


# A restricted function (QuestionFunctional, agent source-code answering
# methods, dynamic-traits functions) runs attacker-controllable code stored in a
# survey or agent. RestrictedPython blocks import/open/dunder, but the function
# is handed real objects (the scenario, traits, prior answers). Those objects
# have public methods that do file or network I/O - scenario.from_file(path)
# reads any file, scenario.save(path) writes one, .push() uploads - none of
# which start with "_", so RestrictedPython's own guard lets them through.
#
# Two layers stop this:
#   * to_plain_data() hands the function ISOLATED COPIES built only from plain
#     data: mappings/sequences are copied, prior answers and agents become small
#     read-only views exposing a fixed set of data fields, and everything else
#     (FileStore, live Scenario/Agent, ...) is dropped. No live object, and no
#     shared container, reaches the code - so it cannot call a dangerous method,
#     mutate shared state, or bypass the attribute guard through item access.
#   * the attribute/item guards below are the backstop: on anything that is not
#     an exact built-in they allow reading data but never calling a method
#     (beyond a few safe read-only container methods), and never returning a
#     callable through item access.
SAFE_ACCESS_TYPES = frozenset(
    {
        dict,
        list,
        tuple,
        set,
        frozenset,
        str,
        bytes,
        bytearray,
        int,
        float,
        bool,
        complex,
        range,
        type(None),
        # Immutable values with no I/O methods.
        datetime.date,
        datetime.datetime,
        datetime.time,
        datetime.timedelta,
        decimal.Decimal,
        uuid.UUID,
    }
)

# Read-only container methods that stay callable on the views below.
SAFE_OBJECT_METHODS = frozenset({"get", "keys", "values", "items"})

# Data fields read off a question and an agent, besides a question's own ``data``
# and an agent's traits. Values are copied as plain data; callables are skipped.
_QUESTION_FIELDS = (
    "question_name",
    "question_text",
    "question_type",
    "question_options",
    "answer",
    "comment",
    "generated_tokens",
)
_AGENT_FIELDS = ("name", "instruction", "codebook", "traits_presentation_template")

_MAX_DEPTH = 50

_SENSITIVE_KEYS = frozenset(
    {
        "__dict__",
        "__class__",
        "__module__",
        "__bases__",
        "__mro__",
        "__subclasses__",
        "__func__",
        "__self__",
        "__closure__",
        "__code__",
        "__globals__",
        "__call__",
        "__getattr__",
        "__getattribute__",
        "__delattr__",
        "__setattr__",
    }
)


class PlainRecord(dict):
    """A plain-data copy of a mapping whose keys also read as attributes, as they
    do on a Scenario (``scenario.age`` and ``scenario["age"]``)."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)


class ReadOnlyData:
    """An inert, read-only record of plain-data fields.

    Prior answers and agents reach restricted code as one of these instead of the
    live object, so ``scenario["q0"].answer`` and ``scenario["q0"]["answer"]``
    keep working while there is no method to call and no shared state to mutate.
    """

    __slots__ = ("_fields",)

    def __init__(self, fields):
        object.__setattr__(self, "_fields", dict(fields))

    def __getattr__(self, name):
        try:
            return object.__getattribute__(self, "_fields")[name]
        except KeyError:
            raise AttributeError(name)

    def __getitem__(self, key):
        fields = object.__getattribute__(self, "_fields")
        if key not in fields:
            raise KeyError(key)
        return fields[key]

    def get(self, key, default=None):
        return object.__getattribute__(self, "_fields").get(key, default)

    def keys(self):
        return object.__getattribute__(self, "_fields").keys()

    def values(self):
        return object.__getattribute__(self, "_fields").values()

    def items(self):
        return object.__getattribute__(self, "_fields").items()

    def __contains__(self, key):
        return key in object.__getattribute__(self, "_fields")

    def __repr__(self):
        return f"ReadOnlyData({object.__getattribute__(self, '_fields')!r})"


def _plain_scalar(obj):
    """``(True, value)`` with ``obj`` as an exact built-in, or ``(False, None)``."""
    if type(obj) in SAFE_ACCESS_TYPES and not isinstance(
        obj, (dict, list, tuple, set, frozenset, bytearray)
    ):
        return True, obj
    if isinstance(obj, str):
        return True, str.__getitem__(obj, slice(None))
    if isinstance(obj, (bytes, bytearray)):
        return True, bytes(obj)
    # Covers int/float subclasses and numpy scalars.
    if isinstance(obj, numbers.Integral):
        return True, int(obj)
    if isinstance(obj, numbers.Real):
        return True, float(obj)
    return False, None


def _plain_key(key):
    """A mapping key as plain data, keeping distinct keys (1 and "1") distinct."""
    if isinstance(key, tuple):
        return tuple(_plain_key(k) for k in key)
    ok, value = _plain_scalar(key)
    return value if ok else repr(key)


def to_plain_data(obj, _depth=0):
    """An isolated copy of ``obj`` built only from plain data and inert views.

    The type is decided by class, never by which attributes an object answers to:
    Scenario and Agent resolve their own keys and traits as attributes, so a
    column or trait named ``answer`` would otherwise change how they are read.
    """
    if _depth > _MAX_DEPTH:
        raise ValueError("Data passed to a restricted function is nested too deeply.")
    ok, value = _plain_scalar(obj)
    if ok:
        return value

    from ..agents import Agent
    from ..questions.question_base import QuestionBase

    depth = _depth + 1
    if isinstance(obj, Mapping):
        copied = {_plain_key(k): to_plain_data(obj[k], depth) for k in obj}
        return copied if type(obj) is dict else PlainRecord(copied)
    if isinstance(obj, tuple):
        return tuple(to_plain_data(v, depth) for v in obj)
    if isinstance(obj, Set):
        items = [to_plain_data(v, depth) for v in obj]
        try:
            return set(items)
        except TypeError:  # an element became an unhashable copy
            return items
    if isinstance(obj, Sequence):
        return [to_plain_data(v, depth) for v in obj]
    if isinstance(obj, Agent):
        traits = to_plain_data(dict(obj.traits), depth)
        # Traits also read as attributes of an agent; its own fields win.
        fields = {**traits, **_plain_fields(obj, _AGENT_FIELDS, depth)}
        fields["traits"] = traits
        return ReadOnlyData(fields)
    if isinstance(obj, QuestionBase):
        fields = to_plain_data(dict(obj.data), depth)
        fields.update(_plain_fields(obj, _QUESTION_FIELDS, depth))
        return ReadOnlyData(fields)
    # Any other object carrying an answer, e.g. a stand-in for a prior question.
    fields = _plain_fields(obj, _QUESTION_FIELDS, depth)
    return ReadOnlyData(fields) if fields else None


def _plain_fields(obj, names, depth):
    fields = {}
    for name in names:
        try:
            value = getattr(obj, name)
        except Exception:
            continue
        if not callable(value):
            fields[name] = to_plain_data(value, depth)
    return fields


def default_guarded_getattr(ob, name, *args):
    """Read data off anything, but only call safe methods.

    Restricted code only ever sees plain data and ``ReadOnlyData`` views, so this
    is the backstop. On an exact built-in every non-dunder attribute is allowed;
    on anything else a data attribute is allowed but a callable is blocked unless
    it is a safe read-only container method or inherited from a built-in base
    type. ``safer_getattr`` applies its own rules (dunder names, ``format``)
    first.
    """
    value = safer_getattr(ob, name, *args)
    if type(ob) in SAFE_ACCESS_TYPES:
        return value
    if not callable(value):
        return value
    if name in SAFE_OBJECT_METHODS:
        return value
    for base in (str, bytes, bytearray, dict):
        if isinstance(ob, base) and hasattr(base, name):
            return value
    raise FunctionAForbiddenAttributeException(
        f"Calling method {name!r} on {type(ob).__name__!r} is not allowed in a "
        "restricted function."
    )


def default_guarded_getitem(ob, key):
    """Item access, with the same safety as attribute access: block sensitive
    dunder keys and never return a live object's callable through a subscript."""
    if isinstance(key, str) and key in _SENSITIVE_KEYS:
        raise FunctionAForbiddenAttributeException(
            f"Access denied for attribute: {key}"
        )
    value = ob.get(key) if isinstance(ob, dict) else ob[key]
    if type(ob) not in SAFE_ACCESS_TYPES and callable(value):
        raise FunctionAForbiddenAttributeException(
            f"Item {key!r} of {type(ob).__name__!r} is not accessible in a "
            "restricted function."
        )
    return value


def create_restricted_function(function_name, source_code, loop_activated=True):
    """Activate the function using RestrictedPython with basic restrictions."""
    safe_env = safe_globals.copy()
    safe_env["__builtins__"] = {**safe_builtins}
    safe_env["_getitem_"] = default_guarded_getitem
    safe_env["_getattr_"] = default_guarded_getattr

    if loop_activated:
        safe_env["_getiter_"] = guarded_iter
        safe_env["_iter_unpack_sequence_"] = guarded_iter_unpack_sequence

    tmp_source_code = source_code.split("def ")
    if len(tmp_source_code) >= 2:
        source_code = "def " + tmp_source_code[1]

    byte_code = compile_restricted(source_code, "<string>", "exec")
    loc = {}
    try:
        exec(byte_code, safe_env, loc)
        func = loc[function_name]
    except Exception as e:
        print("Creating restricted function error:", e)
        raise e

    def guarded(*args, **kwargs):
        # Every restricted function, on whichever path created it, receives
        # isolated plain-data copies - never live Scenario/Agent/Question or
        # shared containers. See to_plain_data and the module docstring above.
        return func(
            *(to_plain_data(a) for a in args),
            **{k: to_plain_data(v) for k, v in kwargs.items()},
        )

    guarded.__name__ = getattr(func, "__name__", function_name)
    guarded.__wrapped__ = func
    return guarded
