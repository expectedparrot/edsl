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
    }
)

# Read-only container methods that stay callable on the views below.
SAFE_OBJECT_METHODS = frozenset({"get", "keys", "values", "items"})

# Data fields lifted off a prior-answer question and an agent. Only these are
# exposed to restricted code, and only as plain data.
_ANSWER_FIELDS = (
    "answer",
    "comment",
    "question_name",
    "question_text",
    "generated_tokens",
)
_AGENT_FIELDS = ("name",)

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


def _plain_key(k):
    """A dict key as a plain built-in, preserving distinct int/str keys."""
    if type(k) in (str, int, float, bool):
        return k
    if isinstance(k, str):
        return str.__getitem__(k, slice(None))
    if isinstance(k, (bool, int, float)):
        return type(k).__base__(k) if type(k).__base__ in (int, float) else k
    return repr(k)


def to_plain_data(obj, _depth=0):
    """An isolated copy of ``obj`` built only from plain data and inert views.

    Mappings/sequences are copied, prior-answer questions and agents become
    read-only ``ReadOnlyData`` views, built-in subclasses (e.g. Prompt(str)) are
    reduced to their base type, and anything else (FileStore, live objects) is
    dropped. Depth-limited to stop cycles and pathological nesting.
    """
    if _depth > 25:
        return None
    if obj is None:
        return None
    t = type(obj)
    if t in (bool, int, float, str, bytes):
        return obj
    # Built-in scalar subclasses -> exact base type (no subclass methods ride in).
    if isinstance(obj, bool):
        return bool(obj)
    if isinstance(obj, int):
        return int(obj)
    if isinstance(obj, float):
        return float(obj)
    if isinstance(obj, str):
        return str.__getitem__(obj, slice(None))
    if isinstance(obj, (bytes, bytearray)):
        return bytes(obj)
    # Mapping-like (dict, Scenario, AgentTraits, UserDict, ...).
    if _is_mapping(obj):
        try:
            return {
                _plain_key(k): to_plain_data(v, _depth + 1)
                for k, v in dict(obj).items()
            }
        except Exception:
            return None
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [to_plain_data(v, _depth + 1) for v in obj]
    # A prior-answer question: expose only its data fields.
    if _looks_like_answer(obj):
        return ReadOnlyData(
            {
                name: to_plain_data(getattr(obj, name), _depth + 1)
                for name in _ANSWER_FIELDS
                if _has_plain_attr(obj, name)
            }
        )
    # An agent: expose its traits and name, nothing callable.
    if _looks_like_agent(obj):
        fields = {
            name: to_plain_data(getattr(obj, name), _depth + 1)
            for name in _AGENT_FIELDS
            if _has_plain_attr(obj, name)
        }
        fields["traits"] = to_plain_data(getattr(obj, "traits", {}), _depth + 1)
        return ReadOnlyData(fields)
    # Anything else (FileStore, unknown objects) is dropped, never handed in.
    return None


def _is_mapping(obj):
    items = getattr(type(obj), "items", None)
    keys = getattr(type(obj), "keys", None)
    return callable(items) and callable(keys) and not _looks_like_answer(obj)


def _looks_like_answer(obj):
    # A prior answer piped into the scenario, or the current question handed to a
    # dynamic-traits function. Inclusive on purpose: anything carrying answer- or
    # question-shaped data is exposed as a read-only view of its data fields only
    # (no methods, no shared state), so a false positive is still safe and a false
    # negative would silently drop a prior answer the function needs. Checked on
    # the instance - these are per-instance attributes. Mappings are handled
    # first, so a dict-like value never reaches here.
    return (
        _safe_hasattr(obj, "answer")
        or _safe_hasattr(obj, "question_name")
        or _safe_hasattr(obj, "question_text")
    )


def _looks_like_agent(obj):
    # Reached only after mapping and question checks, so anything left carrying
    # ``traits`` is an agent-like object; expose its traits and name only.
    return _safe_hasattr(obj, "traits")


def _safe_hasattr(obj, name):
    try:
        getattr(obj, name)
        return True
    except Exception:
        return False


def _has_plain_attr(obj, name):
    try:
        return not callable(getattr(obj, name))
    except Exception:
        return False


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
    for base in (str, bytes, bytearray):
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
