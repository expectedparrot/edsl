"""Speculative whole-plan lowering for trusted, fixed-layout simulations.

A layout is a primitive, a homogeneous collection, or a labelled tuple.
A hole represents an initially empty collection. Its first write determines
the element layout. Unsupported plans retain the general Rust scheduler.
"""

import json

from ..dsl import Expr, walk
from ..rust_compiler import _quote
from .plan import Call, Each, Sweep, _source, _steps
from .typed_layout import (
    BOOL,
    FLOAT,
    INT,
    SCALARS,
    TEXT,
    Hole,
    Unsupported,
    Value,
    check,
    columns,
    element,
    literal,
    need,
    pack,
    resolve,
    rust,
    shape,
    unify,
)


def _reference(x, namespace):
    if isinstance(x, Expr) and x.op == "ref" and x.kwargs["namespace"] == namespace:
        return x.kwargs["name"]


def _membership(predicate, item):
    """Find a necessary equality without skipping any fallible tests.

    Only pass over comparisons of plain references or literals. For example,
    a division before the equality must still run for non-matching keys.
    """

    def simple(x):
        return type(x) in SCALARS or (
            isinstance(x, Expr)
            and x.op == "ref"
            and x.kwargs["namespace"] in ("input", "local", "state")
        )

    if not isinstance(predicate, Expr):
        return
    if predicate.op == "and":
        left, right = predicate.args
        match = _membership(left, item)
        if match:
            return match
        if (
            isinstance(left, Expr)
            and left.op in ("equals", "not_equals")
            and all(map(simple, left.args))
        ):
            return _membership(right, item)
    if predicate.op == "equals":
        for lookup, group in (predicate.args, predicate.args[::-1]):
            if (
                isinstance(lookup, Expr)
                and lookup.op in ("indexed_get", "get")
                and lookup.args[2] is None
                and _reference(lookup.args[1], "local") == item
                and simple(group)
                and _reference(group, "local") != item
            ):
                field = _reference(lookup.args[0], "state")
                if field is not None:
                    return field, group


def _queue_update(effect):
    """Match a stable sort of tail(state) followed by optional singleton lists."""
    if effect.op != "set" or effect.options:
        return None
    node = effect.args[0]
    if (
        not isinstance(node, Expr)
        or node.op != "reduce"
        or node.args[0] != "sort_records"
    ):
        return None
    keys = node.kwargs.get("fields")
    if (
        set(node.kwargs) != {"fields"}
        or not isinstance(keys, (list, tuple))
        or not keys
        or not all(isinstance(k, str) for k in keys)
    ):
        return None
    seq = node.args[1]
    additions = []
    while isinstance(seq, Expr) and seq.op == "add":
        seq, change = seq.args
        condition = True
        if isinstance(change, Expr) and change.op == "if":
            condition, change, otherwise = change.args
            if not isinstance(otherwise, (list, tuple)) or otherwise:
                return None
        if not isinstance(change, (list, tuple)) or len(change) != 1:
            return None
        additions.append((condition, change[0]))
    if not (
        isinstance(seq, Expr)
        and seq.op == "drop_first"
        and _reference(seq.args[0], "state") == effect.target
    ):
        return None
    return tuple(keys), list(reversed(additions))


class Lower:
    """Generate one Rust struct per machine, with a vector for its population."""

    def __init__(self, plan, *, widen=False):
        self.widen = widen
        self.plan = plan
        self.serial = 0
        self.tables = {}
        self.fields = {}
        self.slots = {}
        self.decls = []
        self.init = []
        self.params = {}
        self.projections = []
        self.streams = {}
        self.empty_vectors = []
        self.dense = {}
        self.columns = {}
        self.queues = {}

    def fresh(self):
        self.serial += 1
        return f"v{self.serial}"

    def data(self, x):
        if type(x) in SCALARS:
            return literal(x)
        key = id(x)
        if key not in self.tables:
            t = shape(x, table=True)
            payload = (
                {k: pack(v) for k, v in x.items()} if isinstance(x, dict) else pack(x)
            )
            value = Value(t, self.fresh())
            self.tables[key] = (
                value,
                json.dumps(payload, allow_nan=False, separators=(",", ":")),
                x,
            )
        return self.tables[key][0]

    def state(self, name, i):
        fields = {}
        for j, (k, ty) in enumerate(self.fields[name].items()):
            code = f"{self.slots[name]}[{i}].f{j}"
            if (name, k) in self.optional:
                code = f"(*{code}.as_ref()?)"
            fields[k] = Value(ty, code)
        return fields

    def expr(self, x, env):
        if (
            isinstance(x, Expr)
            and x.op in ("let", "seeded_integer", "splitmix_integer", "fold")
            and "cache" in env
        ):
            entry = env["cache"].get(repr(x))
            if entry is not None:
                if not entry:
                    v = self.lower(x, env)
                    name = self.fresh()
                    entry.append((name, v))
                name, v = entry[0]
                return Value(
                    v.ty,
                    f"{{if {name}.is_none() {{ {name}=Some({v.own()}); }} {name}.as_ref()?.clone() }}",
                )
        return self.lower(x, env)

    def lower(self, x, env):
        def emit(y):
            return self.expr(y, env)

        def nested(node, bindings):
            return self.expr(
                node, {**env, **{("local", k): v for k, v in bindings.items()}}
            )

        if isinstance(x, (list, tuple)):
            items = list(map(emit, x))
            t = Hole()
            for v in items:
                unify(t, v.ty)
            return Value(("vec", t), "vec![" + ",".join(v.own() for v in items) + "]")
        if isinstance(x, dict):
            if not x:
                return Value(("map", Hole()), "Dict::default()")
            need(len(x) <= 12)
            items = [(k, emit(y)) for k, y in sorted(x.items())]
            return Value(
                ("record", tuple((k, v.ty) for k, v in items)),
                "(" + "".join(v.own() + "," for _, v in items) + ")",
                owned=True,
            )
        if not isinstance(x, Expr):
            return literal(x)
        op, a, kw = x.op, x.args, x.kwargs
        if op in (
            "map_of",
            "type",
            "neural_network",
            "map_items",
            "decimal_units",
            "first",
            "strip",
            "casefold",
        ):
            raise Unsupported
        if op == "record":
            return emit(kw)
        if op == "ref":
            need(
                "default" not in kw
                or type(kw["default"]) in SCALARS
                or kw["default"] is None
            )
            ns, key = kw["namespace"], kw["name"]
            if ns == "constant":
                data = self.plan.machine(env["name"]).constants
                for part in key.split("."):
                    need(isinstance(data, dict) and part in data)
                    data = data[part]
                return self.data(data)
            if ns == "current":
                need("index" in env)
                need(key in ("seed", "round", "key", "index"))
                if key == "seed":
                    return Value(TEXT, "Text::from(seed.as_str())")
                if key == "round":
                    return Value(INT, "round")
                i = env["index"]
                if key == "index":
                    return Value(INT, f"({i} as i64)")
                return Value(
                    TEXT,
                    f'context_key(round,step,{_quote(env["name"])},{i})',
                )
            need((ns, key) in env)
            v = env[ns, key]
            if ns == "state" and (env["name"], key) in self.queues:
                return Value(v.ty, f"{{{v.code}.snapshot()}}")
            return v
        if op in ("at", "length"):
            key = _reference(a[0], "state")
            if (env["name"], key) in self.queues:
                queue = env["state", key]
                if op == "length":
                    return Value(INT, f"({queue.code}.heap.len() as i64)")
                if type(a[1]) is int and a[1] == 0:
                    return Value(element(queue.ty), f"({queue.code}.heap.peek()?.0)")
        if op == "let":
            v = emit(a[0])
            name = self.fresh()
            body = nested(kw["body"], {kw["name"]: Value(v.ty, f"(*{name})")})
            return Value(body.ty, f"{{let {name}=&({v.code}); {body.own()} }}")
        if op in ("get", "indexed_get"):
            # Project a field through a map lookup with a partial default.
            # The full row type may only be known after the first insertion.
            source = a[0]
            if (
                isinstance(source, Expr)
                and source.op in ("get", "indexed_get")
                and isinstance(source.args[2], dict)
                and isinstance(a[1], str)
                and a[1] in source.args[2]
                and a[2] is None
            ):
                m, key = map(emit, source.args[:2])
                need(resolve(key.ty) == TEXT)
                need(all(type(v) in SCALARS for v in source.args[2].values()))
                default = emit(source.args[2][a[1]])
                field = self.fresh()
                ty = FLOAT if default.ty == INT else default.ty
                self.projections.append((element(m.ty, "map"), a[1], field, ty))
                return Value(
                    ty,
                    f"match ({m.code}).get(&({key.code})) {{Some(row)=>{field}(row),None=>{default.exact_number() if ty==FLOAT else default.own()} }}",
                )
            constant = _reference(a[0], "constant")
            if constant is not None and a[2] is None:
                column = self.constant_column(env["name"], constant)
                if column is not None:
                    key = emit(a[1])
                    need(resolve(key.ty) == TEXT)
                    size, data = column
                    ordinal = f"({key.code}).ordinal()?"
                    if data is None:
                        return Value(
                            INT,
                            f"{{let n={ordinal}; if n>={size} {{return None;}} n as i64}}",
                        )
                    return Value(element(data.ty), f"(*{data.code}.get({ordinal})?)")
            obj = emit(a[0])
            if isinstance(resolve(obj.ty), tuple) and resolve(obj.ty)[0] == "record":
                need(a[2] is None)
                return obj.field(a[1])
            key = emit(a[1])
            need(resolve(key.ty) == TEXT)
            ty = element(obj.ty, "map")
            get = f"({obj.code}).get(&({key.code}))"
            if isinstance(a[1], Expr) and a[1].op == "concat" and len(a[1].args) == 1:
                number = emit(a[1].args[0])
                if resolve(number.ty) == INT:
                    get = f"({obj.code}).get_integer({number.code})"
                    ref = (env["name"], _reference(a[0], "state"))
                    if ref in self.dense and type(a[2]) is int:
                        index, fallback = self.dense[ref]
                        if a[2] == fallback:
                            unify(ty, INT)
                            return Value(
                                INT, f"{index}.read({number.code}, &{obj.code})"
                            )
            # Ordered column reads often follow the same IDs as a table.
            # Use the ordinal only when its key matches, including after deletions.
            if (
                key.code in env.get("ordinals", {})
                and isinstance(a[0], Expr)
                and a[0].op == "ref"
            ):
                pos = env["ordinals"][key.code]
                get = f"at_key(&({obj.code}), {pos}, &({key.code}))"
            if (
                "reads" in env
                and _reference(a[0], "state") is not None
                and _reference(a[1], "input") is not None
            ):
                # The lookup cannot fail until the Option is consumed. Hoist it
                # even through loops and conditions, retaining lazy misses.
                if get not in env["reads"]:
                    env["reads"][get] = self.fresh()
                get = env["reads"][get]
            if a[2] is None:
                return Value(ty, f"(*{get}?)")
            default = emit(a[2])
            unify(ty, default.ty)
            # Borrow a shared empty vector on a miss. Consumers that require
            # ownership (e.g. appending) then clone exactly once.
            if isinstance(a[2], (list, tuple)) and not a[2]:
                empty = self.fresh()
                self.empty_vectors.append((empty, ty))
                return Value(ty, f"(*{get}.unwrap_or(&{empty}))")
            return Value(ty, f"{get}.cloned().unwrap_or({default.own()})")
        if (
            op in ("equals", "not_equals")
            and isinstance(a[0], Expr)
            and a[0].op in ("get", "indexed_get")
            and a[0].args[2] is None
            and isinstance(a[1], str)
        ):
            source = emit(a[0].args[0])
            ty = resolve(source.ty)
            if isinstance(ty, tuple) and ty[0] == "map" and element(ty, "map") == TEXT:
                key = emit(a[0].args[1])
                need(resolve(key.ty) == TEXT)
                test = "==" if op == "equals" else "!="
                return Value(
                    BOOL,
                    f"(({source.code}).get(&({key.code})).map(|x| x.as_str()) {test} Some({_quote(a[1])}))",
                )
        if op == "equals" and a[1] is None and "nullable" in env:
            key, acc, _ = env["nullable"]
            need(
                isinstance(a[0], Expr)
                and a[0].op == "ref"
                and a[0].kwargs == dict(namespace="local", name=key)
            )
            return Value(BOOL, f"{acc}.is_none()")
        if op == "if":
            left = emit(a[1])
            if "nullable" in env and isinstance(resolve(env["nullable"][2]), Hole):
                unify(env["nullable"][2], left.ty)
            cond, right = emit(a[0]), emit(a[2])
            need(resolve(cond.ty) == BOOL)
            if {resolve(left.ty), resolve(right.ty)} == {INT, FLOAT}:
                return Value(
                    FLOAT,
                    f"if {cond.code} {{ {left.exact_number()} }} else {{ {right.exact_number()} }}",
                )
            ty = unify(left.ty, right.ty)
            return Value(
                ty, f"if {cond.code} {{ {left.own()} }} else {{ {right.own()} }}"
            )
        if op in ("filter_items", "map_sequence"):
            return self.sequence(x, env)
        if op == "length" and isinstance(a[0], Expr) and a[0].op == "filter_items":
            return self.sequence(a[0], env, count=True)
        if op == "reduce":
            col = emit(a[1])
            t = element(col.ty)
            if a[0] == "sort_records":
                fields = kw.get("fields")
                need(isinstance(fields, (list, tuple)) and fields)
                descending = kw.get("descending", [False] * len(fields))
                need(
                    isinstance(descending, (list, tuple))
                    and len(descending) == len(fields)
                )
                order = self.sort_order(t, fields, descending)
                return Value(
                    col.ty,
                    f"{{let mut rows={col.own()}; rows.sort_by(|a,b| {order}); rows}}",
                )
            need(not kw)
            if a[0] in ("sum", "mean"):
                need(t in (BOOL, INT, FLOAT))
                if t == BOOL:
                    t = INT
                    total = ".iter().filter(|v| **v).count() as i64"
                else:
                    acc = "acc.checked_add(*val)" if t == INT else "finite(acc+*val)"
                    total = f".iter().try_fold(0{t}, |acc,val| {acc})?"
                if a[0] == "sum":
                    return Value(t, f"({col.code}){total}")
                # An empty mean is null. Delegate the trial to the JSON path.
                return Value(
                    FLOAT,
                    f"{{let xs=&({col.code}); if xs.is_empty() {{return None;}} "
                    f"finite((xs{total} as f64) / xs.len() as f64)?}}",
                )
            if a[0] == "median":
                # Integer medians can return an integer or a float depending on
                # parity. Leave that dynamic result to the general compiler.
                need(t == FLOAT)
                return Value(
                    FLOAT,
                    f"{{let mut xs={col.own()}; if xs.is_empty() {{return None;}} "
                    "xs.sort_by(f64::total_cmp); let mid=xs.len()/2; "
                    "if xs.len()%2==1 {xs[mid]} else {finite((xs[mid-1]+xs[mid])/2.0)?}}",
                )
            need(a[0] == "max" and t in (INT, FLOAT))
            return Value(t, f"({col.code}).iter().copied().reduce({t}::max)?")
        if op == "within_radius":
            ty, iterator = self.nearby(x, env)
            return Value(("vec", ty), f"{{{iterator}.cloned().collect::<Vec<_>>()}}")
        if op == "fold":
            # Fold a map's live values by reference in stable insertion order.
            source = a[0].op if isinstance(a[0], Expr) and a[1] is not None else None
            if source == "within_radius":
                item_type, iterator = self.nearby(a[0], env)
            elif source == "values":
                table = emit(a[0].args[0])
                item_type = element(table.ty, "map")
                iterator = f"({table.code}).values()"
            else:
                seq = emit(a[0])
                item_type = element(seq.ty)
                iterator = f"({seq.code}).iter()"
            acc, var = self.fresh(), self.fresh()
            item = Value(item_type, f"(*{var})")
            if a[1] is None:
                need(kw.get("accumulator_type") is None)
                # A null-initialized fold can select the first maximal item.
                return self.best(kw, seq, item, var, env)
            init = emit(a[1])
            if kw.get("accumulator_type") is not None:
                need(not check(kw["accumulator_type"], init))
            bindings = {
                ("local", kw["item"]): item,
                ("local", kw["accumulator"]): Value(init.ty, acc),
            }
            body = self.fold_update(kw["body"], {**env, **bindings}, acc)
            unify(init.ty, body.ty)
            return Value(
                init.ty,
                f"{{let mut {acc}={init.own()}; for {var} in {iterator} {{ {acc}={body.code}; }} {acc} }}",
            )
        if op == "iterate":
            need(
                kw.get("state_type") is None
                and type(kw["max_steps"]) is int
                and 0 <= kw["max_steps"] <= 100000
            )
            init = emit(a[0])
            var = self.fresh()
            bindings = {kw["state"]: Value(init.ty, var)}
            until = nested(kw["until"], bindings)
            body = nested(kw["step"], bindings)
            need(resolve(until.ty) == BOOL)
            unify(init.ty, body.ty)
            limit = kw["max_steps"]
            return Value(
                init.ty,
                f"{{let mut {var}={init.own()}; for k in 0..={limit} {{ if {until.code} {{break;}} if k=={limit} {{return None;}} {var}={body.own()}; }} {var} }}",
            )
        need(len(a) > 0)
        args = list(map(emit, a))
        v = args[0]
        t = resolve(v.ty)
        left = f"({v.code})"
        if op == "logsumexp":
            need(element(t) in (INT, FLOAT))
            return Value(
                FLOAT,
                f"{{let xs=&{left}; let peak=xs.iter().map(|x| *x as f64).reduce(f64::max)?;"
                "finite(peak+xs.iter().map(|x| (*x as f64 - peak).exp()).sum::<f64>().ln())?}",
            )
        if op == "drop_first":
            element(t)
            return Value(t, f"{{ {left}.iter().skip(1).cloned().collect::<Vec<_>>() }}")
        if op == "length":
            need(isinstance(t, tuple) and t[0] in ("vec", "map"))
            return Value(INT, f"({left}.len() as i64)")
        if op == "values":
            return Value(
                ("vec", element(t, "map")),
                f"{left}.values().cloned().collect::<Vec<_>>()",
            )
        if op == "not":
            need(t == BOOL)
            return Value(BOOL, f"!{left}")
        if op in ("sqrt", "sin", "cos", "exp", "log", "absolute", "floor"):
            if op == "floor":
                return Value(INT, f"floor({v.number()})?")
            if op == "absolute" and t == INT:
                return Value(INT, f"{left}.checked_abs()?")
            fn = {"absolute": "abs", "log": "ln"}.get(op, op)
            return Value(FLOAT, f"finite({v.number()}.{fn}())?")
        if op == "concat":
            if len(a) == 1 and t == INT:
                return Value(TEXT, f"Text::integer({v.code})")
            if len(a) == 3 and t == INT and isinstance(a[1], str) and args[2].ty == INT:
                return Value(TEXT, f"pair_key({v.code},{_quote(a[1])},{args[2].code})")
            need(all(resolve(y.ty) in (TEXT, INT) for y in args))
            return Value(
                TEXT,
                'join(format_args!("'
                + "{}" * len(args)
                + '",'
                + ",".join(y.code for y in args)
                + "))",
            )
        if op in ("splitmix_integer", "splitmix_shuffle"):
            scope, key = emit(kw["scope"]), emit(kw["key"])
            need(scope.ty == key.ty == TEXT)
            shuffle = op == "splitmix_shuffle"
            seed_ref = kw["seed"] if shuffle else a[0]
            seed = emit(seed_ref) if shuffle else v
            need(resolve(seed.ty) == TEXT)
            tag = 2 if shuffle else 1
            if (
                _reference(seed_ref, "current") == "seed"
                and type(kw["scope"]) is str
                and _reference(kw["key"], "current") == "key"
            ):
                # The scope and base seed are invariant throughout the trial.
                label = kw["scope"]
                if (tag, label) not in self.streams:
                    var = self.fresh()
                    self.streams[tag, label] = var
                    self.init.append(
                        f"let {var}=edsl_machine::SplitMix::prefix({tag},&seed,{_quote(label)});"
                    )
                stream = self.streams[tag, label]
                rng = f'{stream}?.for_step(round,step,{_quote(env["name"])},{env["index"]})?'
            else:
                rng = f"edsl_machine::SplitMix::new({tag},&({seed.code}),&({scope.code}),&({key.code}))?"
            if shuffle:
                element(t)
                return Value(
                    t, f"{{let mut items={v.own()}; {rng}.shuffle(&mut items)?; items}}"
                )
            need(args[1].ty == args[2].ty == INT)
            return Value(INT, f"{rng}.integer({args[1].code},{args[2].code})?")
        if op in ("seeded_order", "seeded_integer"):
            scope, key = emit(kw["scope"]), emit(kw["key"])
            need(scope.ty == key.ty == TEXT)
            if op == "seeded_order":
                seed = emit(kw["seed"])
                need(element(t) == seed.ty == TEXT)
                return Value(
                    t, f"shuffle(&{left}, &{seed.code}, &{scope.code}, &{key.code})?"
                )
            need(t == TEXT and args[1].ty == args[2].ty == INT)
            return Value(
                INT,
                f"draw(&{left},{args[1].code},{args[2].code},&{scope.code},&{key.code})?",
            )
        need(len(args) >= 2)
        w = args[1]
        u = resolve(w.ty)
        right = f"({w.code})"
        if op == "at":
            need(u == INT)
            return Value(element(t), f"(*{left}.get({right} as usize)?)")
        if op == "take":
            element(t)
            need(u == INT)
            # Keep the source intact. Negative counts must fail rather than
            # wrapping to a large unsigned integer and returning every item.
            return Value(
                t,
                f"{{let xs=&{left}; let n={right}; if n<0 {{return None;}} "
                "xs.iter().take(n as usize).cloned().collect::<Vec<_>>() }",
            )
        if op in ("and", "or"):
            need(t == u == BOOL)
            return Value(BOOL, f"({left} {'&&' if op=='and' else '||'} {right})")
        compare = {
            "equals": "==",
            "not_equals": "!=",
            "less_than": "<",
            "at_most": "<=",
            "greater_than": ">",
            "at_least": ">=",
        }
        if op in compare:
            if t != u:
                # Avoid lossy comparisons between large integer keys and floats.
                left, right = f"({v.exact_number()})", f"({w.exact_number()})"
            elif t == TEXT and op not in ("equals", "not_equals"):
                left += ".as_str()"
                right += ".as_str()"
            else:
                need(t in (INT, FLOAT, TEXT, BOOL))
            return Value(BOOL, f"({left} {compare[op]} {right})")
        if op == "round_ratio":
            need(
                t == u == INT
                and isinstance(kw.get("rounding"), str)
                and kw["rounding"] == "half_even"
            )
            return Value(INT, f"half_even({left},{right})?")
        if op in ("put_value", "without_key", "contains"):
            need(u == TEXT)
            if op == "put_value" and isinstance(t, tuple) and t[0] == "record":
                field = v.field(a[1])
                unify(field.ty, args[2].ty)
                index = list(dict(t[1])).index(a[1])
                return Value(
                    t, f"{{let mut obj={v.own()}; obj.{index}={args[2].own()}; obj}}"
                )
            item = element(t, "map")
            if op == "contains":
                return Value(BOOL, f"{left}.contains_key(&{right})")
            if op == "put_value":
                unify(item, args[2].ty)
                action = f"obj.insert({w.own()},{args[2].own()});"
            else:
                action = f"obj.shift_remove(&{right});"
            return Value(t, f"{{let mut obj={v.own()}; {action} obj}}")
        if op in ("remove_value", "append_value") or (
            op == "add" and isinstance(t, tuple)
        ):
            ty = element(t)
            if op == "add":
                unify(t, u)
                action = f"xs.extend({w.own()});"
            else:
                unify(ty, u)
                action = (
                    f"xs.push({w.own()});"
                    if op == "append_value"
                    else f"let val={w.own()}; xs.retain(|x| x!=&val);"
                )
            return Value(t, f"{{let mut xs={v.own()}; {action} xs}}")
        if op in ("power", "atan2"):
            fn = "powf" if op == "power" else "atan2"
            return Value(FLOAT, f"finite({v.number()}.{fn}({w.number()}))?")
        if op == "minimum":
            need(t == u and t in (INT, FLOAT) and len(args) == 2)
            return Value(t, f"{left}.min({right})")
        need(op in ("add", "subtract", "multiply", "divide"))
        if t == u == INT and op != "divide":
            fn = {"add": "add", "subtract": "sub", "multiply": "mul"}[op]
            return Value(INT, f"{left}.checked_{fn}({right})?")
        sign = {"add": "+", "subtract": "-", "multiply": "*", "divide": "/"}[op]
        return Value(FLOAT, f"finite({v.number()} {sign} {w.number()})?")

    @staticmethod
    def sort_order(t, fields, descending):
        # Stable sorting preserves insertion order when all keys tie.
        comparisons = []
        for field, reverse in zip(fields, descending):
            need(type(reverse) is bool)
            left = Value(t, "a").field(field)
            right = Value(t, "b").field(field)
            kind = resolve(left.ty)
            need(kind in (INT, FLOAT, TEXT))
            if kind == FLOAT:
                # Typed arithmetic and JSON input only produce finite values.
                comparison = f"{left.code}.partial_cmp(&{right.code}).unwrap()"
            elif kind == TEXT:
                comparison = f"{left.code}.as_str().cmp({right.code}.as_str())"
            else:
                comparison = f"{left.code}.cmp(&{right.code})"
            comparisons.append(comparison + (".reverse()" if reverse else ""))
        return comparisons[0] + "".join(f".then_with(|| {c})" for c in comparisons[1:])

    def prepare_queues(self, name, initial):
        """Prove that every write to a sorted field preserves its ordering."""
        machine = self.plan.machine(name)
        for field, rows in initial.items():
            if (
                not isinstance(rows, (tuple, list))
                or not rows
                or not isinstance(rows[0], dict)
            ):
                continue
            updates = []
            for cmd in machine.commands.values():
                writes = [e for e in cmd.effects if e.target == field]
                if len(writes) > 1:
                    break
                if writes:
                    match = _queue_update(writes[0])
                    if match is None or (updates and match[0] != updates[0][0]):
                        break
                    updates.append(match)
            else:
                if not updates:
                    continue
                keys = updates[0][0]
                ty = self.fields[name][field]
                if check(machine.fields[field].type, Value(ty, "rows")):
                    continue
                item = element(ty)
                order = self.sort_order(item, keys, [False] * len(keys))

                # The initial order is observable even before the first update.
                def rank(row):
                    return tuple(row[key] for key in keys)

                if any(rank(a) > rank(b) for a, b in zip(rows, rows[1:])):
                    continue
                tag = self.fresh()
                self.queues[name, field] = tag
                self.decls.append(
                    f"""
                #[derive(Clone)] struct {tag};
                impl QueueOrder for {tag} {{
                    type Row={rust(item)};
                    fn compare(a:&Self::Row,b:&Self::Row)->std::cmp::Ordering {{ {order} }}
                }}"""
                )

    def constant_column(self, name, path):
        """Read a complete decimal key range as an array, preserving misses.

        Other references to the same constant, such as values(), continue
        to use its original insertion order.
        """
        if (name, path) not in self.columns:
            data = self.plan.machine(name).constants
            for part in path.split("."):
                need(isinstance(data, dict) and part in data)
                data = data[part]
            column = None
            if isinstance(data, dict) and 0 < len(data) <= 10000:
                keys = range(len(data))
                if all(str(i) in data for i in keys):
                    items = [data[str(i)] for i in keys]
                    identity = all(
                        type(x) is int and x == i for i, x in enumerate(items)
                    )
                    column = len(items), None if identity else self.data(items)
            self.columns[name, path] = column
        return self.columns[name, path]

    @staticmethod
    def domain(node):
        kw = node.kwargs
        return (
            float(kw["width"]),
            float(kw["height"]),
            kw["periodic"],
            kw["x_field"],
            kw["y_field"],
        )

    def nearby(self, node, env):
        table = self.expr(node.args[0], env)
        field = _reference(node.args[0], "state")
        index = self.spatial.get((env["name"], field), {}).get(self.domain(node))
        need(index is not None)
        coords = ",".join(self.expr(a, env).number() for a in node.args[1:])
        pos = self.fresh()
        # The only mutation allowed on an indexed map is put. Every bit
        # therefore identifies an occupied slot for the life of the index.
        iterator = f"{index}.query({coords})?.map(|{pos}| &{table.code}.entries[{pos}].as_ref().unwrap().1)"
        return element(table.ty, "map"), iterator

    def spatial_updates(self, name, field, pos):
        code = ""
        for (_, _, _, xf, yf), index in self.spatial.get((name, field), {}).items():
            row = Value(element(self.fields[name][field], "map"), "row")
            code += f"{index}.update({pos},{row.field(xf).number()},{row.field(yf).number()})?;"
        return code

    def prepare_indexes(self, name, initial):
        """Index stable ordered rosters by group, including discrete spatial cells."""
        if self.plan.size(name) != 1:
            return
        machine = self.plan.machine(name)
        effects = [
            effect for cmd in machine.commands.values() for effect in cmd.effects
        ]
        replaced = {effect.target for effect in effects if effect.op != "put"}
        for node in walk([effects, machine.view]):
            if isinstance(node, Expr) and node.op in ("get", "indexed_get"):
                source, key, default = node.args
                field = _reference(source, "state")
                if (
                    field in initial
                    and field not in replaced
                    and isinstance(key, Expr)
                    and key.op == "concat"
                    and len(key.args) == 1
                    and type(default) is int
                    and -(1 << 63) <= default < 1 << 63
                ):
                    self.dense.setdefault((name, field), (self.fresh(), default))
                continue
            if isinstance(node, Expr) and node.op == "within_radius":
                field = _reference(node.args[0], "state")
                if field in initial and field not in replaced:
                    domain = self.domain(node)
                    # Avoid pruning candidates when squared distances can
                    # underflow or overflow across entire cells.
                    if all(1e-140 <= d <= 1e140 for d in domain[:2]):
                        self.spatial.setdefault((name, field), {}).setdefault(
                            domain, self.fresh()
                        )
                continue
            if not isinstance(node, Expr) or node.op != "filter_items":
                continue
            key = _reference(node.args[0], "constant")
            if not key or "." in key:
                continue
            roster = machine.constants.get(key)
            if not isinstance(roster, (list, tuple)) or not roster:
                continue
            match = _membership(node.kwargs["predicate"], node.kwargs["item"])
            if not match:
                continue
            field, group = match
            if field in replaced or field not in initial:
                continue
            mapping = initial[field]
            if not isinstance(mapping, dict) or not all(
                type(v) is str for v in mapping.values()
            ):
                continue
            if not all(type(k) is str and k in mapping for k in roster) or len(
                set(roster)
            ) != len(roster):
                continue
            indexes = self.indexes.setdefault((name, field), {})
            index = indexes.setdefault(key, self.fresh())
            self.filters[name, id(node)] = (index, group)

    def sequence(self, x, env, *, count=False):
        """Fuse iteration with filtering and counting, preserving input order."""
        source = x.args[0]
        kw = x.kwargs
        select = x.op == "filter_items"
        var, idx = self.fresh(), self.fresh()
        before, skip = "", ""
        match = self.filters.get((env["name"], id(x)))
        if match:
            index, group = match
            needle = self.expr(group, env)
            if resolve(needle.ty) != TEXT:
                match = None
        if match:
            ty = TEXT
            iterator = f"{index}.members(&({needle.code}))"
            method = "iter"
        elif isinstance(source, Expr) and source.op == "values":
            table = self.expr(source.args[0], env)
            ty = element(table.ty, "map")
            iterator = f"({table.code})"
            method = "values"
        else:
            if isinstance(source, Expr) and source.op == "remove_value":
                source, excluded = source.args
                excluded = self.expr(excluded, env)
                before = f"let exclude={excluded.own()};"
                skip = f"if *{var}==exclude {{continue;}}"
            col = self.expr(source, env)
            ty = element(col.ty)
            if skip:
                unify(ty, excluded.ty)
            iterator = f"({col.code})"
            method = "iter"
        item = Value(ty, f"(*{var})")
        body = self.expr(
            kw["predicate" if select else "value_expr"],
            {
                **env,
                ("local", kw["item"]): item,
                "ordinals": {**env.get("ordinals", {}), item.code: idx},
            },
        )
        result = item if select else body
        out = (
            "0i64"
            if count
            else ("Vec::new()" if select else "Vec::with_capacity(source.len())")
        )
        action = "out+=1;" if count else f"out.push({result.own()});"
        if select:
            need(resolve(body.ty) == BOOL)
            action = f"if {body.code} {{ {action} }}"
        return Value(
            INT if count else ("vec", result.ty),
            f"{{ {before} let source=&{iterator}; let iter=source.{method}(); let mut out={out}; for ({idx},{var}) in iter.enumerate() {{ {skip} {action} }} out }}",
        )

    def fold_update(self, node, env, acc):
        """Move an unchanged accumulator on tail branches instead of copying it."""
        if isinstance(node, Expr) and node.op == "let":
            bound = self.expr(node.args[0], env)
            var = self.fresh()
            child = {
                **env,
                ("local", node.kwargs["name"]): Value(bound.ty, f"(*{var})"),
            }
            tail = self.fold_update(node.kwargs["body"], child, acc)
            return Value(tail.ty, f"{{ let {var}=&({bound.code}); {tail.code} }}")
        if isinstance(node, Expr) and node.op == "if":
            pred = self.expr(node.args[0], env)
            need(resolve(pred.ty) == BOOL)
            a, b = [self.fold_update(n, env, acc) for n in node.args[1:]]
            if {resolve(a.ty), resolve(b.ty)} == {INT, FLOAT}:
                return Value(
                    FLOAT,
                    f"if {pred.code} {{ {a.exact_number()} }} else {{ {b.exact_number()} }}",
                )
            return Value(
                unify(a.ty, b.ty), f"if {pred.code} {{ {a.code} }} else {{ {b.code} }}"
            )
        v = self.expr(node, env)
        return Value(v.ty, v.code if v.code == acc else v.own())

    def best(self, kw, seq, item, var, env):
        # A fold from null: the first iteration must produce a record.
        # Short-circuiting the null check permits projections in later steps.
        acc = self.fresh()
        ty = Hole()
        bindings = {
            ("local", kw["item"]): item,
            ("local", kw["accumulator"]): Value(ty, f"(*{acc}.as_ref()?)"),
        }
        body = self.expr(
            kw["body"], {**env, **bindings, "nullable": (kw["accumulator"], acc, ty)}
        )
        unify(ty, body.ty)
        return Value(
            ty,
            f"{{let mut {acc}:Option<{rust(ty)}>=None; for {var} in ({seq.code}).iter() {{ {acc}=Some({body.own()}); }} {acc}? }}",
        )

    def context(self, name, i):
        return {
            "name": name,
            "index": i,
            **{("state", k): v for k, v in self.state(name, i).items()},
        }

    def read(self, source, name=None):
        op, a = source.op, source.args
        if op == "literal":
            return self.data(a[0])
        target = a[0]
        if op == "param":
            return self.params[target]
        if op == "complete":
            predicate = self.plan.machine(target).complete_when
            need(predicate is not None)
            ctx = self.context(target, "j")
            ctx.pop("index")
            value = self.expr(predicate, ctx)
            need(value.ty == BOOL)
            return Value(
                BOOL,
                f"{{let mut done=true; for j in 0..{self.plan.size(target)}usize {{ if !({value.code}) {{done=false;break;}} }} done}}",
            )
        if op in ("any", "all"):
            operands = [self.read(v) for v in a]
            need(operands and all(v.ty == BOOL for v in operands))
            join = " || " if op == "any" else " && "
            return Value(BOOL, "(" + join.join(f"({v.code})" for v in operands) + ")")
        if op == "member":
            rows = self.plan.machines[name].members
            need(rows is not None)
            records = self.data(rows)
            return Value(element(records.ty), f"{records.code}[i]").field(target)

        def view(i):
            return self.expr(
                self.plan.machine(target).view[a[1]], self.context(target, i)
            )

        if op == "view":
            return view(a[2] or 0)
        if op in ("views", "gather"):
            if op == "gather":
                records = self.data(self.plan.machines[name].members)
                indices = Value(element(records.ty), f"{records.code}[i]").field(a[2])
                need(element(indices.ty) == INT)
                order = f"({indices.code}).iter().map(|&j| j as usize)"
            else:
                order = f"0..{self.plan.size(target)}usize"
            item = view("j")
            return Value(
                ("vec", item.ty),
                f"{{let indices={order}; let mut vs=Vec::with_capacity(indices.len()); for j in indices {{ if j>={self.plan.size(target)} {{return None;}} vs.push({item.own()}); }} vs}}",
            )
        raise Unsupported

    def removals(self, x, target, env):
        """Return a list of deletions if an expression only removes map keys."""
        if not isinstance(x, Expr):
            return None
        if x.op == "ref" and x.kwargs == {"namespace": "state", "name": target}:
            return "Vec::<Text>::new()"
        if x.op == "without_key":
            base = self.removals(x.args[0], target, env)
            if base is not None:
                key = self.expr(x.args[1], env)
                return f"{{let mut keys={base}; keys.push({key.own()}); keys}}"
        if x.op == "if":
            left, right = [self.removals(y, target, env) for y in x.args[1:]]
            if left is not None and right is not None:
                cond = self.expr(x.args[0], env)
                return f"if {cond.code} {{ {left} }} else {{ {right} }}"
        return None

    def list_edit(self, x, target, key, env):
        """Recognize a read/modify/write of the same map entry."""
        if not isinstance(x, Expr):
            return None
        if x.op == "if":
            left, right = [self.list_edit(a, target, key, env) for a in x.args[1:]]
            if left and right:
                pred = self.expr(x.args[0], env)
                need(resolve(pred.ty) == BOOL)
                return f"if {pred.code} {{ {left} }} else {{ {right} }}"
            return None
        if x.op not in ("append_value", "remove_value"):
            return None
        base, value = x.args
        action = "Append" if x.op == "append_value" else "Remove"
        items = [value]
        if action == "Append" and isinstance(base, Expr) and base.op == "append_value":
            base, first = base.args
            items.insert(0, first)
            action = "AppendTwo"
        if (
            isinstance(base, Expr)
            and base.op in ("get", "indexed_get")
            and _reference(base.args[0], "state") == target
            and repr(base.args[1]) == repr(key)
            and isinstance(base.args[2], (list, tuple))
            and not base.args[2]
        ):
            args = ",".join(self.expr(a, env).own() for a in items)
            return f"ListEdit::{action}({args})"
        return None

    def command(self, name, key, inputs, *, staged=False):
        """Evaluate every effect against the same snapshot before committing.

        Only closed lexical expressions may be shared across effects. Their
        cached values live for one invocation and preserve lazy conditionals.
        """
        cmd = self.plan.machine(name).commands[key]
        need(inputs.keys() == cmd.inputs.keys())
        env = self.context(name, "i")
        env["reads"] = {}
        counts = {}

        def visit(x):
            if isinstance(x, dict):
                return set().union(*(visit(v) for v in x.values()))
            if isinstance(x, (list, tuple)):
                return set().union(*(visit(v) for v in x))
            if not isinstance(x, Expr):
                return set()
            if x.op == "ref" and x.kwargs["namespace"] == "local":
                return {x.kwargs["name"]}
            free = visit(x.args)
            kw = x.kwargs
            names = {
                "let": ["name"],
                "fold": ["item", "accumulator"],
                "iterate": ["state"],
                "filter_items": ["item"],
                "map_sequence": ["item"],
            }.get(x.op, [])
            bound = {kw[k] for k in names}
            free.update(visit(kw) - bound)
            if not free and x.op in (
                "let",
                "seeded_integer",
                "splitmix_integer",
                "fold",
            ):
                key = repr(x)
                counts[key] = counts.get(key, 0) + 1
            return free

        for e in cmd.effects:
            visit([e.args, e.options])
        env["cache"] = {k: [] for k, n in counts.items() if n > 1}
        pre, post = [], []
        for k, v in inputs.items():
            pre.append(check(cmd.inputs[k], v))
            env["input", k] = v
        guard_at = len(pre)
        slot = self.slots[name]
        if staged:
            post.append(f"let mut next={slot}[i].clone();")
        previous = {}
        for ei, effect in enumerate(cmd.effects):
            k = effect.target
            op = effect.op
            if op == "assert" and "when" not in effect.options:
                # A failed assertion must preserve the rejection code and roll
                # back the command. Defer that trial to the general executor.
                guard = self.expr(effect.args[0], env)
                need(resolve(guard.ty) == BOOL)
                pre.append(f"if !({guard.code}) {{return None;}}")
                continue
            need(op in ("put", "set", "append") and not effect.options.get("once"))
            ty = self.fields[name][k]
            pos = list(self.fields[name]).index(k)
            dest = ("next" if staged else f"{slot}[i]") + f".f{pos}"
            if (name, k) in self.queues:
                _, updates = _queue_update(effect)
                post.append(f"{dest}.heap.pop();")
                for condition, row in updates:
                    pred, item = self.expr(condition, env), self.expr(row, env)
                    need(resolve(pred.ty) == BOOL)
                    unify(element(ty), item.ty)
                    b = self.fresh()
                    pre.append(
                        f"let {b}=if {pred.code} {{Some({item.own()})}} else {{None}};"
                    )
                    post.append(f"if let Some(row)={b} {{ {dest}.push(row)?; }}")
                continue
            args = [self.expr(x, env) for x in effect.args]
            b = self.fresh()
            if (
                op == "set"
                and isinstance(resolve(ty), tuple)
                and resolve(ty)[0] == "map"
                and effect.options.get("when") is None
            ):
                deletes = self.removals(effect.args[0], k, env)
                if deletes is not None and not any(
                    e.target == k for e in cmd.effects[:ei]
                ):
                    previous[k] = None
                    pre.append(f"let {b}={deletes};")
                    post.append(f"for key in {b} {{ {dest}.shift_remove(&key); }}")
                    continue
            maintain = ""
            if op == "put":
                need(resolve(args[0].ty) == TEXT)
                unify(element(ty, "map"), args[1].ty)
                maintain = "".join(
                    f"{index}.update(&{dest},&{b}.0,&{b}.1);"
                    for index in self.indexes.get((name, k), {}).values()
                )
                if (name, k) in self.dense:
                    index, _ = self.dense[name, k]
                    maintain += f"{index}.put(&{b}.0,{b}.1);"
                insert = f"{dest}.insert({b}.0,{b}.1);"
                if (name, k) in self.spatial:
                    updates = self.spatial_updates(name, k, "pos")
                    insert = f"{{let pos={insert} let row=&{dest}.entries[pos].as_ref()?.1; {updates}}}"
                write = maintain + insert
            elif op == "append":
                unify(element(ty), args[0].ty)
                write = f"{dest}.push({b}.0);"
            else:
                if (
                    (name, k) in self.blank
                    and isinstance(resolve(args[0].ty), tuple)
                    and resolve(args[0].ty)[0] == "record"
                ):
                    self.optional.add((name, k))
                unify(ty, args[0].ty)
                write = (
                    f"{dest}=Some({b}.0);"
                    if (name, k) in self.optional
                    else f"{dest}={b}.0;"
                )
            val = "(" + "".join(v.own() + "," for v in args) + ")"
            condition = effect.options.get("when")
            # Only primitive element types have the scalar equality
            # semantics required by ListEdit::Remove.
            value_ty = resolve(args[1].ty) if op == "put" else None
            if (
                isinstance(value_ty, tuple)
                and value_ty[0] == "vec"
                and resolve(value_ty[1]) in (INT, FLOAT, BOOL, TEXT)
                and not maintain
                and (name, k) not in self.spatial
            ):
                prior = previous.get(k, [])
                edit = (
                    self.list_edit(effect.args[1], k, effect.args[0], env)
                    if prior is not None
                    else None
                )
                if edit:
                    # Copy only on a key collision. Both puts read the same
                    # pre-command list, even if the first put changed it.
                    original = "None"
                    if prior:
                        test = " || ".join(f"key=={var}.0" for var in prior)
                        src = self.state(name, "i")[k].code
                        original = f"if {test} {{Some({src}.get(&key).cloned().unwrap_or_default())}} else {{None}}"
                    val = f"{{let key={args[0].own()}; let old={original}; (key,{edit},old)}}"
                    write = f"{dest}.edit({b}.0,{b}.1,{b}.2);"
                previous[k] = (
                    prior + [b] if prior is not None and condition is None else None
                )
            else:
                previous[k] = None
            if condition is None:
                pre.append(f"let {b}={val};")
                post.append(write)
            else:
                pred = self.expr(condition, env)
                need(resolve(pred.ty) == BOOL)
                pre.append(f"let {b}=if {pred.code} {{Some({val})}} else {{None}};")
                post.append(f"if let Some({b})={b} {{ {write} }}")
        # Type-check the guard after inferring empty collection layouts
        # from the effects, but emit it before evaluating any effect.
        if cmd.require is not None:
            # An unmet requirement defers to the general runner's no-op handling.
            guard = self.expr(cmd.require, env)
            need(resolve(guard.ty) == BOOL)
            pre.insert(guard_at, f"if !({guard.code}) {{return None;}}")
        for k, f in self.plan.machine(name).fields.items():
            layout = resolve(self.fields[name][k])
            if isinstance(layout, Hole):
                continue
            # A still-empty vector may get its item layout in a later command.
            # There are no elements to check until the first concrete write.
            if (
                isinstance(layout, tuple)
                and layout[0] == "vec"
                and isinstance(element(layout), Hole)
            ):
                continue
            dest = (
                "next" if staged else f"{slot}[i]"
            ) + f".f{list(self.fields[name]).index(k)}"
            post.append(check(f.type, Value(self.fields[name][k], dest)))
        if staged:
            post.append("pending.push(next);")
        cached = [
            f"let mut {n}=None;"
            for entries in env["cache"].values()
            for n, v in entries
        ]
        reads = [f"let {var}={lookup};" for lookup, var in env["reads"].items()]
        return "\n".join(cached + reads + pre + post)

    def schedule(self, steps):
        code = []
        for call in _steps(steps):
            need(isinstance(call, (Call, Sweep)))
            name = call.target
            slot = self.slots[name]
            if isinstance(call, Sweep):
                seq = self.read(call.items)
                cmds = []
                for key in call.commands():
                    inputs = {k: self.read(v) for k, v in call.inputs.items()}
                    inputs[call.item] = Value(element(seq.ty), "item")
                    body = self.command(name, key, inputs)
                    cmds.append(f"{{step+=1; {body} }}")
                code.append(
                    f"{{let i=0usize; for item in {seq.own()} {{ {' '.join(cmds)} }} }}"
                )
                continue
            # A filtered simultaneous update must preserve the skipped slots.
            # Use the general Rust schedule for member-dependent calls.
            need(not isinstance(call, Each) or call.where is None)
            need(all(_source(v).op != "own" for v in call.inputs.values()))
            mode = call.mode if isinstance(call, Each) else "sequential"
            staged = mode == "simultaneous"
            pre = ["step+=1;"]
            local = []
            inputs = {}
            for k, src in call.inputs.items():
                src = _source(src)
                v = self.read(src, name)
                var = self.fresh()
                if src.op in ("member", "gather") or not staged:
                    local.append(f"let {var}=&({v.code});")
                else:
                    # One immutable binding, borrowed by every member.
                    pre.append(f"let {var}=&({v.code});")
                inputs[k] = Value(v.ty, f"(*{var})")
            action = self.command(name, call.command, inputs, staged=staged)
            order = f"0..{self.plan.size(name)}usize"
            if mode == "random":
                order = (
                    f"order({self.plan.size(name)},&seed,{_quote(name)},round,step)?"
                )
            if staged:
                pre.append(
                    f"let mut pending=Vec::with_capacity({self.plan.size(name)});"
                )
            code.append(
                f"""{{ {' '.join(pre)}
                for i in {order} {{ {' '.join(local)} {action} }}
                {slot+'=pending;' if staged else ''}
            }}"""
            )
        return "\n".join(code)

    def generate(self):
        plan = self.plan
        need(not plan.trace and plan.max_rounds < 2**63)
        self.blank = set()
        self.optional = set()
        for k, x in plan.parameters.items():
            t = shape(x)
            if isinstance(t, tuple):
                need(t[0] == "vec" and element(t) == FLOAT and k not in plan.axes)
            else:
                need(t in (FLOAT, INT, TEXT, BOOL))
            if t == FLOAT:
                need(
                    all(
                        type(y) is not int or abs(y) <= 2**53
                        for y in plan.axes.get(k, ())
                    )
                )
            var = self.fresh()
            self.params[k] = Value(t, var)
            self.init.append(
                f"let {var}:{rust(t)}=serde_json::from_value(params[{_quote(k)}].clone()).ok()?;"
            )
        self.indexes, self.filters, self.spatial = {}, {}, {}
        initial = {}
        for n, name in enumerate(plan.machines):
            machine = plan.machine(name)
            self.slots[name] = f"p{n}"
            fields = self.fields[name] = {}
            raw = {}
            for k, f in machine.fields.items():
                x = f.initial
                if isinstance(x, Expr):
                    need(x.op == "ref" and x.kwargs["namespace"] == "constant")
                    data = machine.constants
                    for part in x.kwargs["name"].split("."):
                        need(isinstance(data, dict) and part in data)
                        data = data[part]
                    x = data
                raw[k] = x
                if isinstance(x, dict) and not x:
                    self.blank.add((name, k))
                    v = Value(Hole(), "Dict::default()")
                elif isinstance(x, (list, tuple)) and not x:
                    # JSON decoding interns the empty tuple. Each mutable
                    # field needs its own independently inferred item type.
                    v = Value(("vec", Hole()), self.fresh())
                    self.empty_vectors.append((v.code, v.ty))
                else:
                    v = self.data(x)
                if (
                    self.widen
                    and f.type.args[0] == "number"
                    and v.ty == INT
                    and abs(x) <= 2**53
                ):
                    v = literal(float(x))
                fields[k] = v.ty
                initial[name, k] = v
            self.prepare_indexes(name, raw)
            self.prepare_queues(name, raw)
        setup = self.schedule(plan.setup)
        advance = self.schedule(plan.schedule)
        done = "false"
        if plan.until is not None:
            v = self.read(plan.until)
            need(resolve(v.ty) == BOOL)
            done = v.code
        outputs = {k: self.read(src) for k, src in plan.raw_outputs().items()}
        if plan.measurements:
            env = {"name": None, "index": "0"}
            env.update({("state", k): v for k, v in outputs.items()})
            outputs.update({k: self.expr(x, env) for k, x in plan.measurements.items()})
        output_code, record = columns(outputs)
        self.decls.append(output_code)
        for var, ty in self.empty_vectors:
            self.init.append(f"let {var}:{rust(ty)}=Vec::new();")
        for n, name in enumerate(plan.machines):
            fields, values = [], []
            for j, (k, t) in enumerate(self.fields[name].items()):
                v = initial[name, k]
                ty = rust(t)
                value = v.own()
                if (name, k) in self.queues:
                    ty = f"StableQueue<{self.queues[name,k]}>"
                    value = f"StableQueue::new(&{v.code})"
                if (name, k) in self.optional:
                    ty = f"Option<{ty}>"
                    value = "None"
                fields.append(f"f{j}:{ty}")
                values.append(f"f{j}:{value}")
                self.init.append(check(plan.machine(name).fields[k].type, v))
            self.decls.append(
                f"#[derive(Clone)] struct State{n} {{ {','.join(fields)} }}"
            )
            self.init.append(
                f"let mut p{n}=vec![State{n}{{ {','.join(values)} }};{plan.size(name)}];"
            )
        for (name, field), (index, default) in self.dense.items():
            state = self.state(name, "0")[field]
            need(element(state.ty, "map") == INT)
            self.init.append(
                f"let mut {index}=DenseIntegers::new(&{state.code},{default}i64);"
            )
        for (name, field), domains in self.spatial.items():
            state = self.state(name, "0")[field]
            for (w, h, periodic, _, _), index in domains.items():
                self.init.append(
                    f"let mut {index}=SpatialIndex::new({w}f64,{h}f64,{str(periodic).lower()});"
                )
            updates = self.spatial_updates(name, field, "pos")
            self.init.append(
                f"for (pos,row) in {state.code}.values().enumerate() {{ {updates} }}"
            )
        for (name, field), indexes in self.indexes.items():
            state = self.state(name, "0")[field]
            for key, index in indexes.items():
                roster = self.data(plan.machine(name).constants[key])
                self.init.append(
                    f"let mut {index}=GroupIndex::new({roster.code},&{state.code})?;"
                )
        tables = "\n".join(
            f"static DATA_{i}:std::sync::LazyLock<Option<{rust(v.ty)}>>=std::sync::LazyLock::new(||serde_json::from_str({_quote(data)}).ok()); let {v.code}=DATA_{i}.as_ref()?;"
            for i, (v, data, _) in enumerate(self.tables.values())
        )
        params = _quote(
            json.dumps(
                dict(parameters=plan.parameters, axes=dict(sorted(plan.axes.items()))),
                allow_nan=False,
            )
        )
        code = f"""
        {' '.join(self.decls)}
        fn specialized(opts:&Options)->Option<Tables> {{
            static DESIGN:std::sync::LazyLock<Option<V>>=
                std::sync::LazyLock::new(||serde_json::from_str({params}).ok());
            let design=DESIGN.as_ref()?;
            {tables}
            let parts=batches(opts.workers,|ids| {{
            let mut tables=Tables::default();
            let mut cols=Native::default();
            for id in ids {{
                let (params,mut meta,seed)=trial_parameters(design,id,opts);
                let mut round=0i64;
                let mut step=0u64;
                {' '.join(self.init)}
                {setup}
                loop {{
                    let done={done};
                    let last=done || round as u64==MAX_ROUNDS;
                    if HISTORY || last {{
                        let mut row=if last {{std::mem::take(&mut meta)}} else {{meta.clone()}};
                        row["round"]=V::from(round);
                        row["rejections"]=V::from(0);
                        if last {{cols.finals.push(if HISTORY {{tables.rounds.len()}} else {{tables.runs.len()}});}}
                        {record}
                        save(&mut tables.runs,&mut tables.rounds,row,last,done);
                    }}
                    if last {{break;}}
                    round=round.checked_add(1)?;
                    step=0;
                    {advance}
                }}
            }}
            tables.native=Some(cols);
            Some(tables)
            }});
            Some(merge(parts.into_iter().collect::<Option<_>>()?))
        }}
        """

        for t, k, var, ty in self.projections:
            part = Value(t, "row").field(k)
            unify(part.ty, ty)
            code += f"fn {var}(row:&{rust(t)})->{rust(ty)} {{ {part.own()} }}\n"
        return code


def specialize(plan):
    try:
        return Lower(plan).generate()
    except Unsupported:
        # A number field may start with an integer but receive real-valued
        # updates. First try preserving integer arithmetic throughout.
        if any(
            f.type.args[0] == "number" and type(f.initial) is int
            for name in plan.machines
            for f in plan.machine(name).fields.values()
        ):
            try:
                return Lower(plan, widen=True).generate()
            except Unsupported:
                pass
        return None
