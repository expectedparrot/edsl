"""Structural layouts and scalar guards for the typed simulation emitter."""

from dataclasses import dataclass

from ..rust_compiler import _quote

INT, FLOAT, BOOL, TEXT = "i64", "f64", "bool", "Text"
SCALARS = {int: INT, float: FLOAT, bool: BOOL, str: TEXT}


class Unsupported(Exception):
    """This plan requires the general machine dispatcher."""


def need(ok):
    if not ok:
        raise Unsupported


class Hole:
    value = None


def resolve(t):
    while isinstance(t, Hole) and t.value is not None:
        t = t.value
    return t


def unify(a, b):
    a, b = resolve(a), resolve(b)
    if a == b:
        return a
    if isinstance(b, Hole):
        a, b = b, a
    if isinstance(a, Hole):
        need(not occurs(a, b))
        a.value = b
        return b
    need(isinstance(a, tuple) and isinstance(b, tuple) and a[0] == b[0])
    if a[0] == "record":
        need(list(dict(a[1])) == list(dict(b[1])))
        for (_, x), (_, y) in zip(a[1], b[1]):
            unify(x, y)
    else:
        unify(a[1], b[1])
    return a


def occurs(h, t):
    t = resolve(t)
    if not isinstance(t, tuple):
        return h is t
    if t[0] == "record":
        return any(occurs(h, x) for _, x in t[1])
    return occurs(h, t[1])


def element(t, kind="vec"):
    t = resolve(t)
    if isinstance(t, Hole):
        t = unify(t, (kind, Hole()))
    need(isinstance(t, tuple) and t[0] == kind)
    return resolve(t[1])


def rust(t):
    t = resolve(t)
    if isinstance(t, str):
        return t
    need(isinstance(t, tuple))
    k, x = t
    if k == "record":
        return "(" + "".join(rust(v) + "," for _, v in x) + ")"
    return {"vec": "Vec", "map": "Dict"}[k] + "<" + rust(x) + ">"


def shape(value, *, table=False):
    if type(value) in SCALARS:
        return SCALARS[type(value)]
    if isinstance(value, dict) and not table and value:
        need(len(value) <= 12)
        return ("record", tuple((k, shape(v)) for k, v in sorted(value.items())))
    need(isinstance(value, (dict, tuple, list)) and len(value) <= 10000)
    is_map = isinstance(value, dict)
    item = Hole()
    for v in value.values() if is_map else value:
        unify(item, shape(v))
    return ("map" if is_map else "vec", item)


def pack(x):
    if isinstance(x, dict) and x:
        return [pack(v) for _, v in sorted(x.items())]
    if isinstance(x, (tuple, list)):
        return list(map(pack, x))
    return x


@dataclass(frozen=True)
class Value:
    ty: object
    code: str

    def own(self):
        # A temporary is already owned. Only clone a projection or a binding.
        if resolve(self.ty) in (INT, FLOAT, BOOL) or self.code.startswith(
            ("{", "if ", "vec!", "format!", "shuffle(")
        ):
            return self.code
        return f"({self.code}).clone()"

    def field(self, key):
        t = resolve(self.ty)
        need(isinstance(t, tuple) and t[0] == "record")
        fields = dict(t[1])
        need(isinstance(key, str) and key in fields)
        return Value(fields[key], f"({self.code}).{list(fields).index(key)}")

    def exact_number(self):
        """Guard mixed comparisons and promotions above the binary64 exact range."""
        if resolve(self.ty) == INT:
            return f"{{let n={self.code}; if n.unsigned_abs() > (1u64<<53) {{return None;}} n as f64}}"
        return self.number()

    def number(self):
        need(resolve(self.ty) in (INT, FLOAT))
        return f"({self.code} as f64)" if resolve(self.ty) == INT else f"({self.code})"


def wire(v):
    t = resolve(v.ty)
    if t == TEXT:
        return f"V::from(({v.code}).as_str())"
    if t in (INT, FLOAT, BOOL):
        return f"V::from({v.own()})"
    need(isinstance(t, tuple))
    k, item = t
    if k == "record":
        values = "".join(
            f"out[{_quote(key)}]={wire(Value(ty,f'item.{i}'))};"
            for i, (key, ty) in enumerate(item)
        )
        return f"{{ let item=&({v.code}); let mut out=json!({{}}); {values} out }}"
    body = wire(Value(item, "(*item)"))
    if k == "vec":
        return f"V::Array(({v.code}).iter().map(|item| {body}).collect())"
    need(k == "map")
    return f"V::Object(({v.code}).iter().map(|(k,item)| (k.to_string(), {body})).collect())"


def literal(x):
    if type(x) is str:
        return Value(TEXT, "Text::from(" + _quote(x) + ")")
    if type(x) is bool:
        return Value(BOOL, str(x).lower())
    need(type(x) in (float, int))
    ty = SCALARS[type(x)]
    return Value(ty, f"({x!r}{ty})")


def check(typ, v):
    """Prove simple schemas statically and emit scalar checks for bounds."""
    kind = typ.args[0]
    t = resolve(v.ty)
    kw = typ.kwargs
    if kind == "any":
        return ""
    if kind == "choice":
        options = kw["options"]
        need(
            t == TEXT
            and isinstance(options, (tuple, list))
            and all(type(x) is str for x in options)
        )
        return f"if ![{','.join(map(_quote,options))}].contains(&({v.code}).as_str()) {{return None;}}"
    if kind == "map":
        need(kw["key"].args[0] == "text" and kw["value"].args[0] == "any")
        need(isinstance(t, tuple) and t[0] in ("map", "record"))
        return ""
    if kind == "sequence":
        guard = check(kw["item"], Value(element(t), "(*entry)"))
        return f"for entry in ({v.code}).iter() {{ {guard} }}" if guard else ""
    need(
        t
        in {
            "integer": (INT,),
            "number": (INT, FLOAT),
            "boolean": (BOOL,),
            "text": (TEXT,),
        }.get(kind, ())
    )
    code = ""
    for key, op in [("minimum", "<"), ("maximum", ">")]:
        if kw.get(key) is not None:
            bound = literal(kw[key])
            need(bound.ty == t or t == FLOAT)
            need(bound.ty != INT or t != FLOAT or abs(kw[key]) <= 2**53)
            code += f"if ({v.code}) {op} {bound.number() if t==FLOAT else bound.code} {{return None;}}"
    return code
