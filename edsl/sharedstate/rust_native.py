"""Specialize fixed-layout Machine expressions into native Rust operations.

This pass is speculative. Unsupported expressions keep the existing general
lowering. Generated functions return None for a value outside their layout,
so the JSON dispatcher can re-evaluate the entire operation on its snapshot.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .dsl import Expr
from .rust_compiler import _quote


class _Unsupported(Exception):
    pass


def _need(test):
    if not test:
        raise _Unsupported


def _name(key):
    # Only raw identifiers, never unescaped code from a definition.
    _need(isinstance(key, str) and re.fullmatch(r"[A-Za-z][a-zA-Z_0-9]*", key))
    _need(key not in ("self", "Self", "super", "crate"))
    return "r#" + key


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _symbols(machine):
    words = set(_strings(machine.to_dict()))
    # Include intermediate prefixes, e.g. (category + delimiter) + label.
    # Unknown concatenations bail out to the general expression implementation.
    _need(len(words) < 8192 and all(len(w) <= 256 for w in words))
    parts = set()
    for word in words:
        for i in range(1, len(word)):
            if word[i:] in words:
                parts.add(word[:i])
    words.update(parts)
    _need(len(words) < 16384)
    # 0 means null/missing. The empty string is a real, distinct symbol.
    return {s: i for i, s in enumerate(sorted(words), 1)}


@dataclass(frozen=True)
class _Value:
    ty: str
    code: str


S, I, B = "Sym", "i64", "bool"
LIST = "Vec<Sym>"
HITS = "Hits"
SLICE = "&'static ["


def _item(ty):
    if ty.startswith(SLICE):
        return ty[len(SLICE) : -1]
    _need(ty.startswith("Vec<"))
    return ty[4:-1]


def _copy(v):
    if v.ty.startswith("Vec<") and v.code.isidentifier():
        return f"({v.code}).clone()"
    return v.code


class _Layout:
    """Build structural types, fixed key indexes and immutable table columns."""

    def __init__(self, machine):
        self.machine = machine
        self.syms = _symbols(machine)
        self.decls = []
        self.records = {}
        self.maps = {}
        self.rows = {}
        self.tables = {}
        self.constants = {}
        self.serial = 0
        self.indices = {}
        self.joins = {}
        self.elements = 0
        self.needle = None

    def fresh(self, prefix="v"):
        self.serial += 1
        return f"{prefix}{self.serial}"

    def sym(self, word):
        _need(isinstance(word, str) and word in self.syms)
        return f"{self.syms[word]}u16"

    def symbols(self):
        words = ",".join(map(_quote, self.syms))
        return f"""
        type Sym = u16;
        static WORDS: &[&str] = &["", {words}];
        fn intern(value: &V) -> Option<Sym> {{
            static IDS: std::sync::LazyLock<std::collections::HashMap<&str, Sym>> =
                std::sync::LazyLock::new(|| WORDS.iter().enumerate().skip(1)
                    .map(|(i,&s)| (s, i as Sym)).collect());
            IDS.get(value.as_str()?).copied()
        }}
        fn label(s: Sym) -> Option<&'static str> {{
            if s == 0 {{ None }} else {{ WORDS.get(s as usize).copied() }}
        }}
        """

    def join(self, left, right, literal):
        # Generate only possible symbol pairs. For a literal suffix, a single
        # switch replaces formatting, hashing and allocation in the inner loop.
        suffix = literal if isinstance(literal, str) else None
        if suffix not in self.joins:
            name = self.fresh("join")
            self.joins[suffix] = name
            arms = []
            for word, dest in self.syms.items():
                if suffix is not None:
                    prefix = word[: len(word) - len(suffix)]
                    if word.endswith(suffix) and prefix in self.syms:
                        arms.append(f"{self.syms[prefix]}=>Some({dest}),")
                else:
                    for i in range(1, len(word)):
                        a, b = word[:i], word[i:]
                        if a in self.syms and b in self.syms:
                            arms.append(
                                f"({self.syms[a]},{self.syms[b]})=>Some({dest}),"
                            )
            if suffix is None and "" in self.syms:
                # The two identity cases would otherwise produce two match
                # arms per interned string, dwarfing the useful combinations.
                empty = self.sym("")
                arms.append(f"({empty},s)|(s,{empty}) if label(s).is_some()=>Some(s),")
            _need(arms and len(arms) < 16384)
            ty = "Sym" if suffix is not None else "(Sym,Sym)"
            self.decls.append(
                f"""#[inline] fn {name}(x:{ty})->Option<Sym>{{
                match x {{ {"".join(arms)} _=>None }}
            }}"""
            )
        arg = left if suffix is not None else f"({left},{right})"
        return f"{self.joins[suffix]}({arg})?"

    def index(self, keys):
        keys = tuple(keys)
        if keys not in self.indices:
            name = self.fresh("index")
            self.indices[keys] = name
            ids = [self.syms[k] for k in keys]
            low, high = min(ids), max(ids)
            if len(ids) >= 8 and high - low < 16 * len(ids):
                offsets = [0] * (high - low + 1)
                for i, key in enumerate(ids, 1):
                    offsets[key - low] = i
                body = f"""
                static OFFSETS: &[u16] = &{offsets};
                let i = key.wrapping_sub({low}) as usize;
                (*OFFSETS.get(i)? as usize).checked_sub(1)
                """
            else:
                arms = ",".join(f"{k}=>Some({i})" for i, k in enumerate(ids))
                body = f"match key {{ {arms}, _=>None }}"
            self.decls.append(
                f"#[inline] fn {name}(key:Sym)->Option<usize>{{ {body} }}"
            )
        return self.indices[keys]

    def bound(self, value):
        """Resolve direct constant references in scalar validation rules."""
        if not isinstance(value, Expr):
            return value
        _need(value.op == "ref" and value.kwargs["namespace"] == "constant")
        key = value.kwargs["name"]
        _need("." not in key and key in self.machine.constants)
        return self.machine.constants[key]

    def scalar(self, spec):
        kind = spec.args[0]
        if kind == "choice":
            opts = self.bound(spec.kwargs["options"])
            _need(
                isinstance(opts, (list, tuple))
                and opts
                and all(isinstance(o, str) for o in opts)
            )
            return S
        if kind == "integer":
            for value in spec.kwargs.values():
                n = self.bound(value)
                _need(n is None or type(n) is int)
            return I
        _need(kind in ("text", "boolean"))
        return S if kind == "text" else B

    def check(self, spec, x):
        if spec.args[0] == "choice":
            options = self.bound(spec.kwargs["options"])
            return f"matches!({x}, {'|'.join(map(self.sym,options))})"
        if spec.args[0] == "integer":
            tests = []
            for bound, op in (("minimum", ">="), ("maximum", "<=")):
                n = self.bound(spec.kwargs.get(bound))
                if n is not None:
                    tests.append(f"{x}{op}{n}i64")
            return " && ".join(tests) or "true"
        if spec.args[0] == "text":
            return f"label({x}).is_some()"
        return "true"

    @staticmethod
    def read(ty, x):
        if ty == S:
            return f"intern({x})?"
        if ty == I:
            return f"({x}).as_i64()?"
        if ty == B:
            return f"({x}).as_bool()?"
        return f"{ty}::from_json({x})?"

    @staticmethod
    def encode(ty, x):
        if ty == S:
            return f"V::from(WORDS[{x} as usize])"
        if ty in (B, I):
            return f"V::from({x})"
        return f"({x}).to_json()"

    @staticmethod
    def accessor(ty, x):
        """Read validated state without allocating JSON or exposing symbol IDs."""
        if ty == S:
            return "&'static str", f"WORDS[{x} as usize]"
        if ty in (I, B):
            return ty, x
        return f"&{ty}", f"&{x}"

    def state_type(self, spec, initial):
        kind = spec.args[0]
        if kind == "record":
            _need(not spec.kwargs.get("allow_extra") and isinstance(initial, dict))
            return self.record(spec.kwargs["fields"], initial, self.fresh("Record"))
        if kind != "map":
            return self.scalar(spec)
        _need(isinstance(initial, dict) and 0 < len(initial) <= 512)
        key = spec.kwargs["key"]
        _need(self.scalar(key) == S)
        if key.args[0] == "choice":
            _need(set(initial) <= set(self.bound(key.kwargs["options"])))
        value = spec.kwargs["value"]
        ty = self.scalar(value)
        name = self.fresh("Map")
        self.maps[name] = ty
        keys = ",".join(map(_quote, initial))
        index = self.index(initial)
        size = len(initial)
        default = {S: "0", I: "0", B: "false"}[ty]
        item_type, item = self.accessor(ty, "x")
        self.elements += size
        self.decls.append(
            f"""
        #[derive(Clone,Copy,PartialEq,Debug)]
        pub struct {name}([{ty};{size}]);
        impl {name} {{
            const KEYS:[&'static str;{size}]=[{keys}];
            fn from_json(v:&V)->Option<Self>{{
                let m=v.as_object()?;
                if m.len()!={size} {{return None}}
                let mut data=[{default};{size}];
                // values() observes insertion order. Retry other layouts in run().
                for (i,(key,value)) in m.iter().enumerate(){{
                    if key!=Self::KEYS[i] {{return None}}
                    data[i]={self.read(ty,"value")};
                }}
                Some(Self(data))
            }}
            fn valid(&self)->bool{{self.0.iter().all(|&x| {self.check(value,"x")})}}
            #[inline] fn get(&self,key:Sym)->Option<{ty}>{{Some(self.0[{index}(key)?])}}
            #[inline] fn put(mut self,key:Sym,value:{ty})->Option<Self>{{
                self.0[{index}(key)?]=value; Some(self)
            }}
            pub fn entries(&self)->impl Iterator<Item=(&'static str,{item_type})> + '_ {{
                Self::KEYS.into_iter().zip(self.0.iter().map(|&x| {item}))
            }}
            pub fn to_json(&self)->V{{
                V::Object(Self::KEYS.iter().zip(self.0.iter()).map(|(&key,&x)|
                    (key.to_owned(),{self.encode(ty,"x")})).collect())
            }}
        }}"""
        )
        return name

    def record(self, fields, initial, name):
        _need(fields and set(fields) == set(initial))
        types = {}
        init, encode, checks, decl, readers = [], [], [], [], []
        for k, spec in fields.items():
            f = _name(k)
            ty = self.state_type(spec, initial[k])
            types[k] = ty
            decl.append(f"{f}:{ty},")
            init.append(f"{f}:{self.read(ty, f'v.get({_quote(k)})?')},")
            x = f"self.{f}"
            ret, value = self.accessor(ty, x)
            readers.append(f"#[inline] pub fn read_{k}(&self)->{ret}{{{value}}}")
            checks.append(self.check(spec, x) if ty in (I, B, S) else f"{x}.valid()")
            encode.append(f"({_quote(k)},{self.encode(ty,x)}),")
        self.elements += len(fields)
        self.records[name] = types
        self.decls.append(
            f"""
        #[derive(Clone,Copy,PartialEq,Debug)]
        pub struct {name}{{ {"".join(decl)} }}
        impl {name}{{
            {"".join(readers)}
            pub fn from_json(v:&V)->Option<Self>{{
                if v.as_object()?.len()!={len(fields)} {{return None}}
                let result=Self{{ {"".join(init)} }};
                result.valid().then_some(result)
            }}
            #[inline] fn valid(&self)->bool{{ {" && ".join(checks)} }}
            pub fn to_json(&self)->V{{object([{"".join(encode)}])}}
        }}"""
        )
        return name

    def column(self, values):
        """Infer a shared Rust type over a column of constant data."""
        _need(values)
        if all(isinstance(v, str) for v in values):
            return S
        if all(type(v) is bool for v in values):
            return B
        if all(type(v) is int for v in values):
            return I
        if all(isinstance(v, (list, tuple)) for v in values):
            flat = [x for v in values for x in v]
            return SLICE + (self.column(flat) if flat else S) + "]"
        _need(all(isinstance(v, dict) for v in values))
        name = self.fresh("Row")
        keys = sorted(set().union(*(v.keys() for v in values)))
        _need(0 < len(keys) <= 64)
        fields = {}
        decl = []
        for k in keys:
            members = [v[k] for v in values if k in v]
            ty = self.column(members)
            optional = len(members) != len(values)
            fields[k] = (ty, optional)
            decl.append(f"{_name(k)}:{'Option<'+ty+'>' if optional else ty},")
        self.rows[name] = fields
        self.decls.append(
            f"#[derive(Clone,Copy,PartialEq)] struct {name}{{ {''.join(decl)} }}"
        )
        return name

    def data(self, ty, v):
        if ty == S:
            return self.sym(v)
        if ty == I:
            return f"{v}i64"
        if ty == B:
            return str(v).lower()
        if ty.startswith(SLICE):
            return "&[" + ",".join(self.data(_item(ty), x) for x in v) + "]"
        members = []
        for k, (child, optional) in self.rows[ty].items():
            val = self.data(child, v[k]) if k in v else "None"
            if optional and k in v:
                val = f"Some({val})"
            members.append(f"{_name(k)}:{val},")
        return f"{ty}{{{''.join(members)}}}"

    def constant(self, key):
        if key not in self.constants:
            value = self.machine.constants[key]
            name = self.fresh("TABLE")
            if isinstance(value, dict):
                _need(value)
                ty = self.column(list(value.values()))
                self.tables[name] = (ty, self.index(value))
                data = ",".join(self.data(ty, v) for v in value.values())
                self.decls.append(f"static {name}:[{ty};{len(value)}]=[{data}];")
                self.constants[key] = _Value(name, name)
            else:
                ty = self.column([value])
                self.decls.append(f"static {name}:{ty}={self.data(ty,value)};")
                self.constants[key] = _Value(ty, name)
        return self.constants[key]


class _Expressions(_Layout):
    def ref(self, kw, env):
        ns, key = kw["namespace"], kw["name"]
        if ns == "constant":
            _need("." not in key and key in self.machine.constants)
            return self.constant(key)
        if ns == "state":
            v = _Value("State", "self")
            for k in key.split("."):
                _need(v.ty in self.records and k in self.records[v.ty])
                v = _Value(self.records[v.ty][k], f"{v.code}.{_name(k)}")
            return v
        _need((ns, key) in env)
        return env[ns, key]

    def lookup(self, node, env):
        source, key, default = node.args
        v = self.expr(source, env)
        ty = v.ty
        if ty in self.rows:
            _need(isinstance(key, str) and key in self.rows[ty])
            child, optional = self.rows[ty][key]
            member = f"({v.code}).{_name(key)}"
            if not optional:
                _need(default is None)
                return _Value(child, member)
            code = member
        else:
            index = self.as_type(key, env, S)
            if ty in self.tables:
                child, func = self.tables[ty]
                code = f"{func}({index}).map(|i| {v.code}[i])"
            else:
                _need(ty in self.maps)
                child = self.maps[ty]
                code = f"({v.code}).get({index})"
        if default is not None:
            code += f".unwrap_or({self.as_type(default,env,child)})"
        elif child == S:
            code += ".unwrap_or(0)"
        else:
            code += "?"
        return _Value(child, code)

    def as_type(self, node, env, ty):
        v = self.expr(node, env)
        _need(v.ty == ty)
        return v.code

    def extend_fold(self, node, env, var):
        """Accumulate an append-only fold without copying its growing prefix."""
        _need(isinstance(node, Expr))
        op, args, kw = node.op, node.args, node.kwargs
        if op == "let":
            local = self.fresh()
            v = self.expr(args[0], env)
            inner = env | {("local", kw["name"]): _Value(v.ty, local)}
            return f"let {local}={_copy(v)}; {self.extend_fold(kw['body'],inner,var)}"
        if op == "if":
            test = self.as_type(args[0], env, B)
            yes = self.extend_fold(args[1], env, var)
            no = self.extend_fold(args[2], env, var)
            return f"if ({test}) {{ {yes} }} else {{ {no} }}"
        if op == "ref":
            _need(self.ref(kw, env).code == var)
            return ""
        _need(op == "add" and self.expr(args[0], env).code == var)
        # The suffix may observe the old accumulator, so compute it first.
        suffix = self.expr(args[1], env)
        _need(suffix.ty == (HITS if self.needle else LIST))
        if suffix.ty == HITS:
            return f"let suffix={suffix.code}; {var}.extend(suffix)?;"
        return f"let suffix={_copy(suffix)}; extend(&mut {var},&suffix)?;"

    def items(self, node, env, count=False):
        op, kw = node.op, node.kwargs
        source = node.args[0]
        # Both passes have pure bodies. Fuse the predicate and projection
        # while retaining their separate lexical scopes.
        filtered = (
            op == "map_sequence"
            and isinstance(source, Expr)
            and source.op == "filter_items"
        )
        seq = source.args[0] if filtered else source
        if isinstance(seq, Expr) and seq.op == "values":
            v = self.expr(seq.args[0], env)
            _need(v.ty in self.maps)
            coll = _Value(SLICE + self.maps[v.ty] + "]", f"({v.code}).0")
        else:
            coll = self.expr(seq, env)
        child = _item(coll.ty)
        name = self.fresh()
        value = _Value(child, name)
        inner = env | {("local", kw["item"]): value}
        out = self.fresh()
        if op == "fold":
            _need("accumulator_type" not in kw)
            acc = self.expr(node.args[1], env)
            ty, init = acc.ty, _copy(acc)
            inner["local", kw["accumulator"]] = _Value(ty, out)
            if ty in (LIST, HITS):
                step = self.extend_fold(kw["body"], inner, out)
            else:
                _need(not ty.startswith("Vec<") and ty not in self.tables)
                step = f"{out}={self.as_type(kw['body'],inner,ty)};"
        else:
            condition = ""
            if filtered or op == "filter_items":
                options = source.kwargs if filtered else kw
                pred_env = env | {("local", options["item"]): value}
                predicate = self.as_type(options["predicate"], pred_env, B)
                condition = f"if !({predicate}) {{ continue; }}"
            v = value if op == "filter_items" else self.expr(kw["value_expr"], inner)
            _need(
                v.ty != HITS and not v.ty.startswith("Vec<") and v.ty not in self.tables
            )
            ty = I if count else f"Vec<{v.ty}>"
            init = "0i64" if count else "Vec::new()"
            step = condition + (f"{out}+=1;" if count else f"{out}.push({v.code});")
            if self.needle and ty == LIST:
                ty, init = HITS, "Hits::default()"
                step = condition + f"{out}.push({v.code},{self.needle});"
        return _Value(
            ty,
            f"""{{
            let items=&({coll.code});
            work=work.checked_sub(items.len())?;
            if items.len()>10000 {{return None}}
            let mut {out}:{ty}={init};
            for &{name} in items.iter() {{
                {step}
            }} {out}
        }}""",
        )

    def expr(self, node, env):
        if isinstance(node, str):
            return _Value(S, self.sym(node))
        if type(node) is int:
            return _Value(I, f"{node}i64")
        if type(node) is bool:
            return _Value(B, str(node).lower())
        if isinstance(node, (tuple, list)):
            _need(len(node) <= 10_000)
            seq = ",".join(self.as_type(x, env, S) for x in node)
            if self.needle:
                return _Value(
                    HITS,
                    f"Hits{{len:{len(node)},found:[{seq}].contains(&{self.needle})}}",
                )
            return _Value(LIST, f"vec![{seq}]")
        _need(isinstance(node, Expr))
        op, args, kw = node.op, node.args, node.kwargs
        if op == "ref":
            return self.ref(kw, env)
        if op == "get":
            return self.lookup(node, env)
        if op == "let":
            var = self.fresh()
            v = self.expr(args[0], env)
            body = self.expr(
                kw["body"], env | {("local", kw["name"]): _Value(v.ty, var)}
            )
            return _Value(body.ty, f"{{let {var}={_copy(v)}; {_copy(body)} }}")
        if op == "record":
            matching = [
                t for t, fields in self.records.items() if fields.keys() == kw.keys()
            ]
            _need(len(matching) == 1)
            ty = matching[0]
            fields = [
                f"{_name(k)}:{self.as_type(node,env,self.records[ty][k])},"
                for k, node in kw.items()
            ]
            return _Value(ty, ty + "{" + "".join(fields) + "}")
        if op == "if":
            test = self.as_type(args[0], env, B)
            a, b = (self.expr(x, env) for x in args[1:])
            _need(a.ty == b.ty)
            return _Value(a.ty, f"if ({test}) {{ {_copy(a)} }} else {{ {_copy(b)} }}")
        if op in ("fold", "map_sequence", "filter_items"):
            return self.items(node, env)
        if (
            op == "length"
            and isinstance(args[0], Expr)
            and args[0].op == "filter_items"
        ):
            return self.items(args[0], env, count=True)
        if op == "contains" and isinstance(args[0], (tuple, list)):
            opts = ",".join(self.as_type(x, env, S) for x in args[0])
            value = self.as_type(args[1], env, S)
            return _Value(B, f"[{opts}].contains(&({value}))")
        if (
            op == "contains"
            and self.needle is None
            and isinstance(args[1], Expr)
            and args[1].op == "ref"
        ):
            # A list used only for membership can carry its length and one bit.
            # Keep every predicate evaluation, including failures and work limits.
            needle = self.ref(args[1].kwargs, env)
            if needle.ty == S and args[1].kwargs["namespace"] == "input":
                self.needle = needle.code
                try:
                    hits = self.as_type(args[0], env, HITS)
                    return _Value(B, f"({hits}).found")
                except _Unsupported:
                    pass  # e.g. an indexed list needs its actual elements
                finally:
                    self.needle = None
        if op == "minimum":
            parts = [self.as_type(x, env, I) for x in args]
            return _Value(I, f"[{','.join(parts)}].into_iter().min()?")
        _need(args)
        a = self.expr(args[0], env)
        x = f"({a.code})"
        if op == "values":
            _need(a.ty in self.maps)
            return _Value(f"Vec<{self.maps[a.ty]}>", f"{x}.0.to_vec()")
        if op == "put_value":
            _need(a.ty in self.maps)
            key = self.as_type(args[1], env, S)
            val = self.as_type(args[2], env, self.maps[a.ty])
            return _Value(a.ty, f"{x}.put({key},{val})?")
        if op == "length":
            if a.ty == HITS:
                return _Value(I, f"({x}.len as i64)")
            _item(a.ty)
            return _Value(I, f"({x}.len() as i64)")
        if op == "not":
            _need(a.ty == B)
            return _Value(B, f"!{x}")
        if op == "contains" and a.ty in self.rows:
            _need(isinstance(args[1], str) and args[1] in self.rows[a.ty])
            optional = self.rows[a.ty][args[1]][1]
            return _Value(
                B,
                (
                    f"{x}.{_name(args[1])}.is_some()"
                    if optional
                    else f"{{let _={x}; true}}"
                ),
            )
        _need(len(args) == 2)
        b = self.expr(args[1], env)
        y = f"({b.code})"
        if op == "at":
            _need(b.ty == I)
            return _Value(_item(a.ty), f"(*{x}.get(usize::try_from({y}).ok()?)?)")
        if op == "contains":
            _need(_item(a.ty) == b.ty)
            return _Value(B, f"{x}.contains(&{y})")
        _need(a.ty == b.ty)
        if op == "add" and a.ty == S:
            return _Value(S, self.join(x, y, args[1]))
        if op == "add" and a.ty == HITS:
            return _Value(HITS, f"{{let mut a={x}; a.extend({y})?; a}}")
        if op == "add" and a.ty == LIST:
            var = self.fresh()
            return _Value(
                LIST,
                f"{{let mut {var}={_copy(a)}; extend(&mut {var},&{y})?; {var} }}",
            )
        if op in ("add", "subtract"):
            _need(a.ty == I)
            return _Value(I, f"{x}.checked_{'add' if op=='add' else 'sub'}({y})?")
        ops = {
            "equals": "==",
            "not_equals": "!=",
            "and": "&&",
            "or": "||",
            "at_most": "<=",
            "at_least": ">=",
            "less_than": "<",
            "greater_than": ">",
        }
        _need(op in ops)
        if op in ("and", "or"):
            _need(a.ty == B)
        elif op in ("equals", "not_equals"):
            _need(a.ty in (B, I, S))
        else:
            _need(a.ty == I)
        return _Value(B, f"({x} {ops[op]} {y})")


class _Native(_Expressions):
    def command(self, command, spec):
        _need(spec.effects)
        env = {}
        inputs = [f"if inputs.as_object()?.len()!={len(spec.inputs)}{{return None}}"]
        _need(sum(t.args[0] == "text" for t in spec.inputs.values()) <= 1)
        for k, t in spec.inputs.items():
            ty = self.scalar(t)
            name = self.fresh()
            env["input", k] = _Value(ty, name)
            x = f"inputs.get({_quote(k)})?"
            if t.args[0] == "text":
                # A single uninterned input cannot equal a stored symbol. It
                # can be rejected or used for a miss, but cannot enter State.
                inputs.append(
                    f"let raw={x}; raw.as_str()?; let {name}=intern(raw).unwrap_or(u16::MAX);"
                )
            else:
                inputs.append(
                    f"let {name}={self.read(ty,x)}; if !({self.check(t,name)}) {{return None}}"
                )
        effects = []
        outcomes = []
        if spec.require is not None:
            guard = self.as_type(spec.require, env, B)
            effects.append(
                f"""if !({guard}) {{
                return Some(Transition{{state:*self,inputs,command,changed:false,
                    reason_code:None,effects:&[]}});
            }}"""
            )
        for e in spec.effects:
            _need("when" not in e.options)
            if e.op == "assert":
                check = self.as_type(e.args[0], env, B)
                code = _quote(e.options["code"])
                effects.append(
                    f"""if !({check}) {{
                    return Some(Transition{{state:*self,inputs,command,changed:false,
                        reason_code:Some({code}),effects:&[]}});
                }}"""
                )
                outcomes.append('("assert","")')
            else:
                _need(e.op == "set")
                v = self.as_type(e.args[0], env, self.records["State"][e.target])
                effects.append(f"next.{_name(e.target)}={v};")
                outcomes.append(f'("set",{_quote(e.target)})')
        return f"""{_quote(command)}=>{{
            {"".join(inputs)}
            let mut next=*self;
            {"".join(effects)}
            if !next.valid() {{return None}}
            Some(Transition{{state:next,inputs,command,changed:next!=*self,
                reason_code:None,effects:&[{",".join(outcomes)}]}})
        }}"""

    def view(self):
        decl, init, pairs = [], [], []
        for key, expr in self.machine.view.items():
            f = _name(key)
            v = self.expr(expr, {})
            ty = v.ty
            code = v.code
            if ty == LIST:
                ty = "Vec<&'static str>"
                code = f"({code}).into_iter().map(label).collect::<Option<_>>()?"
                json = f"json!(self.{f})"
            elif ty == S:
                ty = "&'static str"
                code = f"label({code})?"
                json = f"V::from(self.{f})"
            else:
                _need(ty in (I, B) or ty in self.records or ty in self.maps)
                if ty not in (I, B) and not code.startswith("self."):
                    code = f"{{let result={code}; result.valid().then_some(result)?}}"
                json = self.encode(ty, f"self.{f}")
            decl.append(f"pub {f}:{ty},")
            init.append(f"{f}:{code},")
            pairs.append(f"({_quote(key)},{json}),")
        return f"""
        pub struct View{{ {"".join(decl)} }}
        impl View {{
            pub fn to_json(&self)->V {{object([{"".join(pairs)}])}}
        }}
        impl State {{
            pub fn render_view(&self)->Option<View>{{
                let mut work=1_000_000usize; Some(View{{ {"".join(init)} }})
            }}
        }}
        """

    def generate(self, name, fallback):
        m = self.machine
        _need(m.commands and not m.close_effects)
        self.record(
            {k: f.type for k, f in m.fields.items()},
            {k: f.initial for k, f in m.fields.items()},
            "State",
        )
        _need(self.elements <= 1024)
        commands = [self.command(k, c) for k, c in m.commands.items()]
        view = self.view()
        complete = (
            self.as_type(m.complete_when, {}, B)
            if m.complete_when is not None
            else "false"
        )
        return f"""
        #[allow(unused_parens,non_upper_case_globals,unused_braces,unused_assignments)]
        pub mod {name} {{
            use super::*;
            {self.symbols()}
            {"".join(self.decls)}
            {view}
            impl State {{
                pub fn initial()->Option<Self>{{
                    Self::from_json(&super::{fallback}::run(&json!({{"op":"initial_state"}})).ok()?)
                }}
                pub fn complete(&self)->Option<bool>{{let mut work=1_000_000usize; Some({complete})}}
                pub fn execute<'a>(&self,command:&'a str,inputs:&'a V)->Option<Transition<'a>>{{
                    let mut work=1_000_000usize; match command {{
                        {" ".join(commands)}
                        _=>None
                    }}
                }}
            }}
            {TRANSITION}
        }}
        """


TRANSITION = """
    #[derive(Clone,Copy,Default)]
    struct Hits {len:usize, found:bool}
    impl Hits {
        fn push(&mut self, value:Sym, needle:Sym) {
            self.len+=1;
            self.found |= value==needle;
        }
        fn extend(&mut self, other:Self)->Option<()> {
            self.len+=other.len;
            self.found |= other.found;
            (self.len<=10_000).then_some(())
        }
    }
    #[inline]
    fn extend(list:&mut Vec<Sym>,other:&[Sym])->Option<()> {
        if list.len()+other.len()>10_000 {return None}
        list.extend_from_slice(other);
        Some(())
    }
    pub struct Transition<'a> {
        pub state: State,
        pub inputs: &'a V,
        pub command: &'a str,
        pub changed: bool,
        pub reason_code: Option<&'static str>,
        pub effects: &'static [(&'static str, &'static str)],
    }
    impl Transition<'_> {
        pub fn status(&self) -> &'static str {
            if self.reason_code.is_some() {"rejected"} else if self.changed {"applied"} else {"noop"}
        }
        pub fn event(&self) -> V {
            let outcomes = if let Some(code) = self.reason_code {
                vec![json!({"status":"rejected","reason_code":code})]
            } else if self.effects.is_empty() {
                vec![json!({"status":"requirement_not_met"})]
            } else {
                self.effects.iter().map(|&(effect,target)|{
                    if effect=="assert" {json!({"effect":effect,"status":"passed"})}
                    else {json!({"effect":effect,"target":target,"status":"applied"})}
                }).collect()
            };
            json!({
                "command":self.command,"inputs":self.inputs,"processed":true,
                "changed":self.changed,"status":self.status(),"reason_code":self.reason_code,
                "outcomes":outcomes
            })
        }
        pub fn to_json(&self) -> V {
            object([("state",self.state.to_json()),("event",self.event())])
        }
    }
    pub(super) fn dispatch(request:&V)->Option<V> {
        if request.get("current").is_some_and(|v| !v.is_object()) {return None}
        let op=request.get("op")?.as_str()?;
        if op=="render_view" && request.get("closed").is_some_and(|v| !v.is_boolean()) {return None}
        Budget::default().check(request).ok()?;
        let state=State::from_json(request.get("state")?)?;
        match op {
            "execute"=>Some(state.execute(request.get("command")?.as_str()?,request.get("inputs")?)?.to_json()),
            "render_view"=>Some(state.render_view()?.to_json()),
            "complete"=>Some(V::Bool(state.complete()?)),
            _=>None,
        }
    }
"""


def specialize(machine, name, fallback):
    """Return a typed module when every reachable expression has a static layout."""
    try:
        return _Native(machine).generate(name, fallback)
    except _Unsupported:
        return None
