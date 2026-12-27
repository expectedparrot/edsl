// Shared primitives for generated code. No machine definition is parsed at runtime.
use serde_json::{json, Map, Value as V};
use sha2::{Digest, Sha256};
use std::{cell::Cell, cmp::Ordering, collections::HashMap};
use unicode_casefold::UnicodeCaseFold;

pub type R<T> = Result<T, String>;
pub fn ensure(ok: bool, message: &str) -> R<()> {
    if ok {
        Ok(())
    } else {
        Err(message.into())
    }
}

pub fn object<const N: usize>(pairs: [(&str, V); N]) -> V {
    V::Object(pairs.into_iter().map(|(k, v)| (k.to_owned(), v)).collect())
}
pub fn map(v: &V) -> R<&Map<String, V>> {
    v.as_object().ok_or_else(|| "expected map".into())
}
pub fn array(v: &V) -> R<&Vec<V>> {
    v.as_array().ok_or_else(|| "expected sequence".into())
}
pub fn text(v: &V) -> R<&str> {
    v.as_str().ok_or_else(|| "expected text".into())
}
pub fn boolean(v: &V) -> R<bool> {
    v.as_bool().ok_or_else(|| "expected boolean".into())
}
pub fn integer(v: &V) -> R<i64> {
    v.as_i64()
        .ok_or_else(|| "expected signed 64-bit integer".into())
}
fn number(v: &V) -> R<f64> {
    v.as_f64().ok_or_else(|| "expected number".into())
}
fn finite(n: f64) -> R<V> {
    ensure(n.is_finite(), "non-finite result")?;
    Ok(V::from(n))
}
fn checked(n: Option<i64>) -> R<V> {
    n.map(V::from).ok_or_else(|| "integer overflow".into())
}

// Independent per-request limits. Work units differ from the Python interpreter.
#[derive(Default)]
pub struct Budget(Cell<usize>);
impl Budget {
    fn charge(&self) -> R<()> {
        self.charge_by(1)
    }
    fn charge_by(&self, cost: usize) -> R<()> {
        let steps = self.0.get() + cost;
        ensure(steps <= 1_000_000, "operation budget exceeded")?;
        self.0.set(steps);
        Ok(())
    }
    pub fn check(&self, v: &V) -> R<()> {
        let mut nodes = 0;
        let mut bytes = 0;
        self.visit(v, 0, &mut nodes, &mut bytes)
    }
    fn visit(&self, v: &V, depth: usize, nodes: &mut usize, bytes: &mut usize) -> R<()> {
        self.charge()?;
        *nodes += 1;
        *bytes += 2;
        ensure(depth <= 80 && *nodes <= 100_000, "value tree too large")?;
        match v {
            V::Object(o) => {
                ensure(o.len() <= 10_000, "map too large")?;
                for (k, x) in o {
                    *bytes += k.len();
                    self.visit(x, depth + 1, nodes, bytes)?;
                }
            }
            V::Array(a) => {
                ensure(a.len() <= 10_000, "sequence too large")?;
                for x in a {
                    self.visit(x, depth + 1, nodes, bytes)?;
                }
            }
            V::String(s) => *bytes += s.len(),
            V::Number(n) if !n.is_i64() && !n.is_f64() => return Err("integer overflow".into()),
            _ => {}
        }
        ensure(*bytes <= 8_000_000, "value byte limit exceeded")
    }
}

// Cache only immutable schemas. Reuse must charge exactly the same work as
// constructing the schema, even when multiple threads race to initialize it.
pub type Schema = std::sync::OnceLock<(V, usize)>;

#[derive(Clone)]
pub struct Context<'a> {
    constants: &'a V,
    state: &'a V,
    pub inputs: &'a V,
    current: &'a V,
    locals: HashMap<&'static str, &'a V>,
    budget: &'a Budget,
}
impl<'a> Context<'a> {
    pub fn new(
        constants: &'a V,
        state: &'a V,
        inputs: &'a V,
        current: &'a V,
        budget: &'a Budget,
    ) -> Self {
        Self {
            constants,
            state,
            inputs,
            current,
            budget,
            locals: HashMap::new(),
        }
    }
    pub fn tick(&self) -> R<()> {
        self.budget.charge()
    }
    pub fn schema(&self, slot: &'static Schema, build: impl FnOnce() -> R<V>) -> R<&'static V> {
        if let Some((value, cost)) = slot.get() {
            self.budget.charge_by(*cost)?;
            return Ok(value);
        }
        let start = self.budget.0.get();
        let value = build()?;
        let cost = self.budget.0.get() - start;
        Ok(&slot.get_or_init(|| (value, cost)).0)
    }
    pub fn check(&self, v: &V) -> R<()> {
        self.budget.check(v)
    }
    pub fn with_state(&self, state: &'a V) -> Self {
        Self {
            state,
            ..self.clone()
        }
    }
    pub fn for_inputs(&self) -> Self {
        static EMPTY: std::sync::LazyLock<V> = std::sync::LazyLock::new(|| json!({}));
        Self {
            state: &EMPTY,
            current: &EMPTY,
            ..self.clone()
        }
    }
    pub fn bind(&self, key: &'static str, value: &'a V) -> Self {
        let mut next = self.clone();
        next.locals.insert(key, value);
        next
    }
    pub fn lookup<'b>(&'b self, namespace: &str, name: &str, default: &'b V) -> R<&'b V> {
        let mut path = name.split('.');
        let mut v = match namespace {
            "constant" => self.constants,
            "state" => self.state,
            "input" => self.inputs,
            "current" => self.current,
            "local" => *self
                .locals
                .get(path.next().unwrap_or_default())
                .ok_or("missing local")?,
            _ => return Err("invalid namespace".into()),
        };
        for k in path {
            match v.get(k) {
                Some(x) => v = x,
                None if namespace == "current" => return Ok(default),
                None => return Err(format!("missing {namespace}.{name}")),
            }
        }
        Ok(v)
    }
    // A get on a direct reference can borrow the container, while still
    // charging the same work and tree checks as a standalone reference.
    pub fn checked_ref(&self, namespace: &str, name: &str) -> R<&V> {
        self.tick()?;
        let v = self.lookup(namespace, name, &V::Null)?;
        self.check(v)?;
        Ok(v)
    }
}

pub fn fields(v: &V, types: &V, extra: bool) -> R<()> {
    let members = map(types)?;
    let values = map(v)?;
    ensure(extra || values.len() == members.len(), "fields mismatch")?;
    for (k, t) in members {
        validate(
            values.get(k).ok_or_else(|| format!("missing field {k}"))?,
            t,
        )
        .map_err(|e| format!("{k}: {e}"))?;
    }
    Ok(())
}
pub fn validate(v: &V, t: &V) -> R<()> {
    let opts = &t["options"];
    match text(&t["kind"])? {
        "any" => {}
        "boolean" => {
            boolean(v)?;
        }
        "text" => {
            text(v)?;
        }
        kind @ ("number" | "integer") => {
            if kind == "integer" {
                integer(v)?;
            } else {
                number(v)?;
            }
            if !opts["minimum"].is_null() {
                ensure(compare(v, &opts["minimum"])?.is_ge(), "below minimum")?;
            }
            if !opts["maximum"].is_null() {
                ensure(compare(v, &opts["maximum"])?.is_le(), "above maximum")?;
            }
        }
        "choice" => ensure(
            array(&opts["options"])?.iter().any(|x| equal(x, v)),
            "invalid choice",
        )?,
        "rank" => {
            let choices = array(&opts["options"])?;
            let ranked = array(v)?;
            ensure(
                choices.len() == ranked.len()
                    && choices
                        .iter()
                        .all(|x| ranked.iter().filter(|y| equal(x, y)).count() == 1),
                "invalid rank",
            )?;
        }
        "optional" => {
            if !v.is_null() {
                validate(v, &opts["item"])?;
            }
        }
        "sequence" => {
            for x in array(v)? {
                validate(x, &opts["item"])?;
            }
        }
        "record" => fields(v, &opts["fields"], boolean(&opts["allow_extra"])?)?,
        "map" => {
            for (k, x) in map(v)? {
                validate(&V::from(k.as_str()), &opts["key"])?;
                validate(x, &opts["value"])?;
            }
        }
        _ => return Err("unknown type".into()),
    }
    Ok(())
}

pub struct Transaction<'a> {
    before: &'a V,
    command: &'a str,
    inputs: &'a V,
    pub next: V,
    pub outcomes: Vec<V>,
}
impl<'a> Transaction<'a> {
    pub fn new(before: &'a V, command: &'a str, inputs: &'a V) -> Self {
        Self {
            before,
            command,
            inputs,
            next: before.clone(),
            outcomes: Vec::new(),
        }
    }
    pub fn outcome(&mut self, effect: &str, target: &str, status: &str) {
        self.outcomes
            .push(json!({"effect":effect,"target":target,"status":status}));
    }
    pub fn set(&mut self, target: &str, value: V) -> R<()> {
        self.next[target] = value;
        self.outcome("set", target, "applied");
        Ok(())
    }
    pub fn set_once(&mut self, target: &str, value: V) -> R<()> {
        let apply = self.next[target].is_null();
        if apply {
            self.next[target] = value;
        }
        self.outcome(
            "set_once",
            target,
            if apply { "applied" } else { "unchanged" },
        );
        Ok(())
    }
    pub fn put(&mut self, target: &str, key: V, value: V, once: bool) -> R<()> {
        let k = text(&key)?;
        let m = self.next[target].as_object_mut().ok_or("expected map")?;
        let apply = !once || !m.contains_key(k);
        if apply {
            m.insert(k.to_owned(), value);
        }
        self.outcome("put", target, if apply { "applied" } else { "unchanged" });
        Ok(())
    }
    pub fn append(&mut self, target: &str, value: V) -> R<()> {
        self.next[target]
            .as_array_mut()
            .ok_or("expected sequence")?
            .push(value);
        self.outcome("append", target, "applied");
        Ok(())
    }
    fn result(self, status: &str, reason: Option<&str>) -> V {
        let event = object([
            ("command", V::from(self.command)),
            ("inputs", self.inputs.clone()),
            ("processed", V::Bool(true)),
            ("changed", V::Bool(status == "applied")),
            ("status", V::from(status)),
            ("reason_code", V::from(reason)),
            ("outcomes", V::Array(self.outcomes)),
        ]);
        object([("state", self.next), ("event", event)])
    }
    pub fn rejected(mut self, code: &str) -> V {
        self.next = self.before.clone();
        self.outcomes = vec![json!({"status":"rejected","reason_code":code})];
        self.result("rejected", Some(code))
    }
    pub fn unmet(mut self) -> V {
        self.outcomes = vec![json!({"status":"requirement_not_met"})];
        self.result("noop", None)
    }
    pub fn finish(self) -> V {
        let status = if equal(self.before, &self.next) {
            "noop"
        } else {
            "applied"
        };
        self.result(status, None)
    }
}

pub fn truth(v: &V) -> bool {
    match v {
        V::Null => false,
        V::Bool(b) => *b,
        V::Number(n) => n.as_f64() != Some(0.0),
        V::String(s) => !s.is_empty(),
        V::Array(a) => !a.is_empty(),
        V::Object(m) => !m.is_empty(),
    }
}
fn numeric(v: &V) -> bool {
    v.is_number() || v.is_boolean()
}
fn int_value(v: &V) -> Option<i64> {
    v.as_i64().or_else(|| v.as_bool().map(i64::from))
}
pub fn equal(a: &V, b: &V) -> bool {
    match (a, b) {
        (V::Array(x), V::Array(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(l, r)| equal(l, r))
        }
        (V::Object(x), V::Object(y)) => {
            x.len() == y.len() && x.iter().all(|(k, v)| y.get(k).is_some_and(|w| equal(v, w)))
        }
        _ if numeric(a) && numeric(b) => compare(a, b) == Ok(Ordering::Equal),
        _ => a == b,
    }
}
pub fn compare(a: &V, b: &V) -> R<Ordering> {
    if let (V::Array(x), V::Array(y)) = (a, b) {
        // Python skips equal items even when they have no ordering (e.g. maps).
        for (left, right) in x.iter().zip(y) {
            if !equal(left, right) {
                return compare(left, right);
            }
        }
        return Ok(x.len().cmp(&y.len()));
    }
    if let (Some(x), Some(y)) = (a.as_str(), b.as_str()) {
        return Ok(x.cmp(y));
    }
    match (int_value(a), int_value(b)) {
        (Some(x), Some(y)) => Ok(x.cmp(&y)),
        (Some(x), None) => {
            let f = number(b)?;
            let order = (x as i128).cmp(&(f as i128));
            Ok(if order == Ordering::Equal {
                0.0_f64.partial_cmp(&f.fract()).ok_or("invalid number")?
            } else {
                order
            })
        }
        (None, Some(_)) => Ok(compare(b, a)?.reverse()),
        _ => number(a)?
            .partial_cmp(&number(b)?)
            .ok_or_else(|| "invalid number".into()),
    }
}
pub fn add(a: V, b: V) -> R<V> {
    match (a, b) {
        (V::String(mut x), V::String(y)) => {
            x.push_str(&y);
            Ok(V::String(x))
        }
        (V::Array(mut x), V::Array(y)) => {
            x.extend(y);
            Ok(V::Array(x))
        }
        (x, y) => match (x.as_i64(), y.as_i64()) {
            (Some(i), Some(j)) => checked(i.checked_add(j)),
            _ => finite(number(&x)? + number(&y)?),
        },
    }
}
pub fn subtract(a: V, b: V) -> R<V> {
    match (a.as_i64(), b.as_i64()) {
        (Some(i), Some(j)) => checked(i.checked_sub(j)),
        _ => finite(number(&a)? - number(&b)?),
    }
}
pub fn multiply(a: V, b: V) -> R<V> {
    match (a.as_i64(), b.as_i64()) {
        (Some(i), Some(j)) => checked(i.checked_mul(j)),
        _ => finite(number(&a)? * number(&b)?),
    }
}
pub fn divide(a: V, b: V) -> R<V> {
    finite(number(&a)? / number(&b)?)
}
pub fn absolute(a: V) -> R<V> {
    if let Some(i) = a.as_i64() {
        checked(i.checked_abs())
    } else {
        finite(number(&a)?.abs())
    }
}
pub struct DenseLayer {
    pub weights: &'static [f64],
    pub bias: &'static [f64],
    pub activation: &'static str,
}

pub fn neural_network(c: &Context, features: &[V], layers: &[DenseLayer]) -> R<V> {
    let mut values = features.iter().map(number).collect::<R<Vec<_>>>()?;
    let mut outputs = Vec::new();
    for layer in layers {
        c.budget.charge_by(layer.weights.len() + layer.bias.len())?;
        // The compiler checks the dimensions before generating these slices.
        outputs.clear();
        for (row, bias) in layer.weights.chunks_exact(values.len()).zip(layer.bias) {
            let mut z = *bias;
            for (x, w) in values.iter().zip(row) {
                z += x * w;
            }
            ensure(z.is_finite(), "non-finite neural network result")?;
            outputs.push(match layer.activation {
                "relu" => z.max(0.0),
                "sigmoid" => {
                    let e = (-z.abs()).exp();
                    (if z >= 0.0 { 1.0 } else { e }) / (1.0 + e)
                }
                "tanh" => z.tanh(),
                "softmax" | "linear" => z,
                _ => return Err("unknown neural network activation".into()),
            });
        }
        if layer.activation == "softmax" {
            let high = outputs.iter().copied().fold(f64::NEG_INFINITY, f64::max);
            let mut total = 0.0;
            for x in &mut outputs {
                *x = (*x - high).exp();
                total += *x;
            }
            for x in &mut outputs {
                *x /= total;
            }
        }
        std::mem::swap(&mut values, &mut outputs);
    }
    if values.len() == 1 {
        finite(values[0])
    } else {
        values
            .into_iter()
            .map(finite)
            .collect::<R<Vec<_>>>()
            .map(V::Array)
    }
}

pub fn sqrt(a: V) -> R<V> {
    finite(number(&a)?.sqrt())
}
pub fn log(a: V) -> R<V> {
    finite(number(&a)?.ln())
}
pub fn sin(a: V) -> R<V> {
    finite(number(&a)?.sin())
}
pub fn cos(a: V) -> R<V> {
    finite(number(&a)?.cos())
}
pub fn atan2(y: V, x: V) -> R<V> {
    finite(number(&y)?.atan2(number(&x)?))
}
pub fn power(a: V, b: V) -> R<V> {
    finite(number(&a)?.powf(number(&b)?))
}
pub fn floor(a: V) -> R<V> {
    let n = number(&a)?.floor();
    ensure(
        (-9223372036854775808.0..9223372036854775808.0).contains(&n),
        "floor outside i64",
    )?;
    Ok(V::from(n as i64))
}
pub fn exp(a: V) -> R<V> {
    finite(number(&a)?.exp())
}
pub fn logsumexp(a: V) -> R<V> {
    let values = array(&a)?.iter().map(number).collect::<R<Vec<_>>>()?;
    let max = values
        .iter()
        .copied()
        .reduce(f64::max)
        .ok_or("empty logsumexp")?;
    finite(max + values.iter().map(|x| (x - max).exp()).sum::<f64>().ln())
}
pub fn minimum(values: Vec<V>) -> R<V> {
    let mut iter = values.into_iter();
    let mut v = iter.next().ok_or("minimum needs arguments")?;
    for x in iter {
        if compare(&x, &v)?.is_lt() {
            v = x;
        }
    }
    Ok(v)
}
pub fn strip(v: V) -> R<V> {
    Ok(V::from(text(&v)?.trim_matches(|c: char| {
        c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
    })))
}
pub fn casefold(v: V) -> R<V> {
    Ok(V::String(text(&v)?.case_fold().collect()))
}
pub fn concat(values: Vec<V>) -> R<V> {
    let mut s = String::new();
    for x in values {
        match x {
            V::String(t) => s.push_str(&t),
            V::Number(n) => s.push_str(&n.to_string()),
            V::Bool(b) => s.push_str(if b { "True" } else { "False" }),
            V::Null => s.push_str("None"),
            _ => return Err("concat requires scalar values".into()),
        }
    }
    Ok(V::String(s))
}
pub fn length(v: V) -> R<V> {
    Ok(V::from(match v {
        V::Array(a) => a.len(),
        V::Object(o) => o.len(),
        V::String(s) => s.chars().count(),
        _ => return Err("expected collection".into()),
    }))
}
pub fn at(v: V, index: V) -> R<V> {
    let items = array(&v)?;
    let i = integer(&index)?;
    let pos = if i < 0 { i + items.len() as i64 } else { i };
    items
        .get(pos as usize)
        .filter(|_| pos >= 0 && pos < items.len() as i64)
        .cloned()
        .ok_or_else(|| "index out of bounds".into())
}
pub fn first(v: V, default: V) -> R<V> {
    Ok(array(&v)?.first().cloned().unwrap_or(default))
}
pub fn take(mut v: V, n: V) -> R<V> {
    let count = integer(&n)?;
    ensure(count >= 0, "negative take")?;
    v.as_array_mut()
        .ok_or("expected sequence")?
        .truncate(usize::try_from(count).unwrap_or(usize::MAX));
    Ok(v)
}
pub fn drop_first(v: V) -> R<V> {
    Ok(V::Array(array(&v)?.iter().skip(1).cloned().collect()))
}
pub fn append_value(mut v: V, x: V) -> R<V> {
    v.as_array_mut().ok_or("expected sequence")?.push(x);
    Ok(v)
}
pub fn remove_value(mut v: V, x: V) -> R<V> {
    v.as_array_mut()
        .ok_or("expected sequence")?
        .retain(|item| !equal(item, &x));
    Ok(v)
}
pub fn contains(v: V, x: V) -> R<V> {
    Ok(V::Bool(match v {
        V::Array(a) => a.iter().any(|i| equal(i, &x)),
        V::Object(m) => x.as_str().is_some_and(|k| m.contains_key(k)),
        V::String(s) => s.contains(text(&x)?),
        _ => return Err("expected collection".into()),
    }))
}
pub fn get(v: &V, key: V, default: V) -> R<V> {
    let m = map(v)?;
    Ok(key
        .as_str()
        .and_then(|k| m.get(k))
        .cloned()
        .unwrap_or(default))
}
pub fn values(v: V) -> R<V> {
    Ok(V::Array(map(&v)?.values().cloned().collect()))
}
pub fn without_key(mut v: V, key: V) -> R<V> {
    v.as_object_mut()
        .ok_or("expected map")?
        .shift_remove(text(&key)?);
    Ok(v)
}
pub fn put_value(mut v: V, key: V, x: V) -> R<V> {
    map(&v)?;
    v[text(&key)?] = x;
    Ok(v)
}
pub fn map_of(pairs: Vec<V>) -> R<V> {
    let mut out = Map::new();
    for pair in pairs {
        ensure(array(&pair)?.len() == 2, "invalid pair")?;
        out.insert(text(&pair[0])?.to_owned(), pair[1].clone());
    }
    Ok(V::Object(out))
}
pub fn count_by(v: V, _: V) -> R<V> {
    let mut out = Map::new();
    for x in array(&v)? {
        let count = out.entry(text(x)?).or_insert(json!(0));
        *count = V::from(integer(count)? + 1);
    }
    Ok(V::Object(out))
}
pub fn count_equal(v: V, opts: V) -> R<V> {
    Ok(V::from(
        array(&v)?
            .iter()
            .filter(|x| equal(x, &opts["value"]))
            .count(),
    ))
}
// Boolean indicators count as 0 or 1, so their mean is a share.
fn indicator(value: &V) -> V {
    match value {
        V::Bool(b) => V::from(i64::from(*b)),
        _ => value.clone(),
    }
}
pub fn sum(v: V, _: V) -> R<V> {
    array(&v)?.iter().map(indicator).try_fold(json!(0), add)
}
pub fn mean(c: &Context, v: V, _: V) -> R<V> {
    let n = array(&v)?.len();
    if n == 0 {
        return Ok(V::Null);
    }
    c.budget.charge_by(n)?;
    divide(sum(v, V::Null)?, V::from(n))
}
pub fn median(c: &Context, v: V, _: V) -> R<V> {
    let n = array(&v)?.len();
    if n == 0 {
        return Ok(V::Null);
    }
    // Reuse the bounded stable sort, including exact mixed numeric comparison.
    let sorted = sort_items(c, v, false, |value| Ok(indicator(value)))?;
    let mid = n / 2;
    if n % 2 == 1 {
        return Ok(sorted[mid].clone());
    }
    let pair = add(indicator(&sorted[mid - 1]), indicator(&sorted[mid]))?;
    divide(pair, V::from(2))
}
pub fn max(v: V, _: V) -> R<V> {
    let mut best = None;
    for x in array(&v)? {
        if let Some(previous) = best {
            if !compare(x, previous)?.is_gt() {
                continue;
            }
        }
        best = Some(x);
    }
    Ok(best.cloned().unwrap_or(V::Null))
}

pub fn ranked_ballot_results(v: V, opts: V) -> R<V> {
    let candidates = array(&opts["candidates"])?;
    let ballots = map(&v)?;
    let n = candidates.len();
    ensure(
        n > 0 && n.saturating_mul(n).saturating_mul(1 + ballots.len()) <= 1_000_000,
        "invalid or excessive ballot dimensions",
    )?;
    let mut indices = HashMap::new();
    for (i, c) in candidates.iter().enumerate() {
        ensure(indices.insert(text(c)?, i).is_none(), "duplicate candidate")?;
    }
    // Accumulate head-to-head votes by candidate index in one pass per ballot.
    let mut votes = vec![0usize; n * n];
    let mut plurality = Map::new();
    let mut borda = Map::new();
    for ballot in ballots.values() {
        let ranking = array(ballot)?;
        ensure(ranking.len() == n, "incomplete ballot")?;
        let mut seen = vec![false; n];
        let mut prior = Vec::with_capacity(n);
        for (rank, candidate) in ranking.iter().enumerate() {
            let name = text(candidate)?;
            let &i = indices.get(name).ok_or("unknown candidate")?;
            ensure(!seen[i], "duplicate vote")?;
            seen[i] = true;
            for &j in &prior {
                votes[j * n + i] += 1;
            }
            prior.push(i);
            if rank == 0 {
                let score = plurality.entry(name).or_insert(V::from(0));
                *score = V::from(integer(score)? + 1);
            }
            let score = borda.entry(name).or_insert(V::from(0));
            *score = V::from(integer(score)? + (n - rank - 1) as i64);
        }
    }
    let winner = |scores: &Map<String, V>| {
        // max_by_key takes the last tied entry. Earlier candidates win ties.
        candidates
            .iter()
            .rev()
            .max_by_key(|c| {
                scores
                    .get(c.as_str().unwrap())
                    .and_then(V::as_i64)
                    .unwrap_or(0)
            })
            .unwrap()
            .clone()
    };
    let condorcet = (0..n).find(|&i| (0..n).all(|j| i == j || votes[i * n + j] > votes[j * n + i]));
    let plurality_winner = winner(&plurality);
    let borda_winner = winner(&borda);
    Ok(object([
        ("plurality_scores", V::Object(plurality)),
        ("plurality_winner", plurality_winner),
        ("borda_scores", V::Object(borda)),
        ("borda_winner", borda_winner),
        (
            "condorcet_winner",
            condorcet.map(|i| candidates[i].clone()).unwrap_or(V::Null),
        ),
    ]))
}
pub fn latest_by(v: V, opts: V) -> R<V> {
    let field = text(&opts["field"])?;
    let mut out = Map::new();
    for x in array(&v)? {
        out.insert(text(&x[field])?.to_owned(), x.clone());
    }
    Ok(V::Object(out))
}
// A list key can compare with the first row but fail against a later one.
// Use a stable merge sort so we can propagate that error immediately. Returning
// Equal on error in slice::sort_by can violate its total-order contract and panic.
fn sort_field(rows: &mut [V], scratch: &mut [V], field: &str, reverse: bool) -> R<()> {
    let n = rows.len();
    if n < 2 {
        return Ok(());
    }
    let (left, right) = rows.split_at_mut(n / 2);
    sort_field(left, scratch, field, reverse)?;
    sort_field(right, scratch, field, reverse)?;
    let (mut i, mut j) = (0, 0);
    for slot in &mut scratch[..n] {
        let take_left = match (left.get(i), right.get(j)) {
            (Some(a), Some(b)) => {
                let order = compare(&a[field], &b[field])?;
                if reverse {
                    order.is_ge()
                } else {
                    order.is_le()
                }
            }
            (None, _) => false,
            (_, None) => true,
        };
        if take_left {
            *slot = left[i].take();
            i += 1;
        } else {
            *slot = right[j].take();
            j += 1;
        }
    }
    rows.swap_with_slice(&mut scratch[..n]);
    Ok(())
}
// Evaluate each key once and validate its entire shape before comparing.
// Keep the key collection under the same aggregate limits as other values.
pub fn sort_items(c: &Context, mut items: V, reverse: bool, key: impl Fn(&V) -> R<V>) -> R<V> {
    let rows = items
        .as_array_mut()
        .ok_or("sort_items requires a sequence")?;
    let mut keys = Vec::with_capacity(rows.len());
    let mut nodes = 0;
    let mut bytes = 0;
    let mut signature = None;
    let mut width = 1;
    for row in rows.iter() {
        let k = key(row)?;
        c.budget.visit(&k, 1, &mut nodes, &mut bytes)?;
        let parts = match &k {
            V::Array(a) => a.as_slice(),
            _ => std::slice::from_ref(&k),
        };
        ensure(!parts.is_empty(), "sort_items key lists must be nonempty")?;
        ensure(
            parts.iter().all(|x| x.is_number() || x.is_string()),
            "sort_items keys must be numbers or text",
        )?;
        let shape = (
            k.is_array(),
            parts.iter().map(V::is_string).collect::<Vec<_>>(),
        );
        width = parts.len();
        ensure(
            signature.get_or_insert_with(|| shape.clone()) == &shape,
            "sort_items keys must all have the same shape",
        )?;
        keys.push(k);
    }
    c.budget
        .charge_by(rows.len() * rows.len().max(1).ilog2().saturating_add(1) as usize * width)?;
    let mut decorated: Vec<_> = keys
        .into_iter()
        .zip(rows.iter_mut())
        .map(|(k, v)| object([("key", k), ("value", v.take())]))
        .collect();
    sort_field(
        &mut decorated,
        &mut vec![V::Null; rows.len()],
        "key",
        reverse,
    )?;
    for (slot, mut pair) in rows.iter_mut().zip(decorated) {
        *slot = pair["value"].take();
    }
    Ok(items)
}
pub fn sort_records(mut v: V, opts: V) -> R<V> {
    let rows = v.as_array_mut().ok_or("expected sequence")?;
    let keys = array(&opts["fields"])?;
    let descending = opts.get("descending").map(array).transpose()?;
    let mut scratch = vec![V::Null; rows.len()];
    for (i, k) in keys.iter().enumerate().rev() {
        let field = text(k)?;
        let reverse = if let Some(d) = descending {
            if i >= d.len() {
                continue;
            }
            boolean(&d[i])?
        } else {
            false
        };
        ensure(
            rows.iter().all(|row| row.get(field).is_some()),
            "missing sort field",
        )?;
        sort_field(rows, &mut scratch, field, reverse)?;
    }
    Ok(v)
}

// Version 1 portable primitives, matching edsl/sharedstate/portable.py.
fn component(hash: &mut Sha256, s: &str) -> R<()> {
    ensure(!s.is_empty(), "empty random text component")?;
    hash.update((s.len() as u32).to_be_bytes());
    hash.update(s.as_bytes());
    Ok(())
}
fn prefix(op: &str, seed: &str, scope: &str, key: &str) -> R<Sha256> {
    let mut hash = Sha256::new();
    hash.update(b"edsl.machine.");
    hash.update(op.as_bytes());
    hash.update(b"@1\0");
    for part in [seed, scope, key] {
        component(&mut hash, part)?;
    }
    Ok(hash)
}
// Explicit simulation operators. The existing keyed SHA draws and
// order-independent assignment protocol never enter this code.
#[derive(Clone, Copy)]
pub struct SplitMix(u64);
impl SplitMix {
    #[inline]
    fn feed(mut self, bytes: &[u8]) -> Self {
        for &byte in bytes {
            self.0 = (self.0 ^ u64::from(byte)).wrapping_mul(1099511628211);
        }
        self
    }
    fn component(self, value: &str) -> Option<Self> {
        if value.is_empty() {
            return None;
        }
        Some(
            self.feed(&u32::try_from(value.len()).ok()?.to_be_bytes())
                .feed(value.as_bytes()),
        )
    }
    pub fn prefix(tag: u64, seed: &str, scope: &str) -> Option<Self> {
        Self(14695981039346656037u64 ^ tag)
            .component(seed)?
            .component(scope)
    }
    pub fn new(tag: u64, seed: &str, scope: &str, key: &str) -> Option<Self> {
        Self::prefix(tag, seed, scope)?.component(key)
    }
    // Feed the standard "round:step:machine:index" key without allocating
    // or revalidating its UTF-8 on every draw.
    #[inline]
    pub fn for_step(self, round: i64, step: u64, machine: &str, index: usize) -> Option<Self> {
        let (mut a, mut b, mut c) = (
            itoa::Buffer::new(),
            itoa::Buffer::new(),
            itoa::Buffer::new(),
        );
        let (r, s, i) = (a.format(round), b.format(step), c.format(index));
        let length = u32::try_from(r.len() + s.len() + machine.len() + i.len() + 3).ok()?;
        Some(
            self.feed(&length.to_be_bytes())
                .feed(r.as_bytes())
                .feed(b":")
                .feed(s.as_bytes())
                .feed(b":")
                .feed(machine.as_bytes())
                .feed(b":")
                .feed(i.as_bytes()),
        )
    }
    #[inline]
    fn below(&mut self, width: u64) -> Option<u64> {
        for _ in 0..1_000_000 {
            self.0 = self.0.wrapping_add(0x9e3779b97f4a7c15);
            let mut x = self.0;
            x = (x ^ (x >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
            x = (x ^ (x >> 27)).wrapping_mul(0x94d049bb133111eb);
            let product = (x ^ (x >> 31)) as u128 * width as u128;
            let low = product as u64;
            if low >= width || low >= width.wrapping_neg() % width {
                return Some((product >> 64) as u64);
            }
        }
        None
    }

    #[inline]
    pub fn integer(&mut self, lo: i64, hi: i64) -> Option<i64> {
        if hi <= lo {
            return None;
        }
        Some(lo.wrapping_add(self.below(hi.wrapping_sub(lo) as u64)? as i64))
    }

    pub fn shuffle<T>(&mut self, items: &mut [T]) -> Option<()> {
        for i in (1..items.len()).rev() {
            let j = self.below((i + 1) as u64)? as usize;
            items.swap(i, j);
        }
        Some(())
    }
}
pub fn splitmix_integer(seed: V, lo: V, hi: V, opts: V) -> R<V> {
    let mut rng = SplitMix::new(1, text(&seed)?, text(&opts["scope"])?, text(&opts["key"])?)
        .ok_or("invalid random components")?;
    Ok(V::from(
        rng.integer(integer(&lo)?, integer(&hi)?)
            .ok_or("invalid random bounds")?,
    ))
}
pub fn splitmix_shuffle(mut items: V, opts: V) -> R<V> {
    let mut rng = SplitMix::new(
        2,
        text(&opts["seed"])?,
        text(&opts["scope"])?,
        text(&opts["key"])?,
    )
    .ok_or("invalid random components")?;
    rng.shuffle(items.as_array_mut().ok_or("expected sequence")?)
        .ok_or("shuffle budget exhausted")?;
    Ok(items)
}

pub fn permutation(items: &[&str], seed: &str, scope: &str, key: &str) -> R<Vec<usize>> {
    let base = prefix("seeded_order", seed, scope, key)?;
    let mut ranked = Vec::with_capacity(items.len());
    let mut seen = std::collections::HashSet::with_capacity(items.len());
    for (i, &id) in items.iter().enumerate() {
        let mut hash = base.clone();
        component(&mut hash, id)?;
        ensure(seen.insert(id), "duplicate ID")?;
        ranked.push((hash.finalize(), id, i));
    }
    ranked.sort_unstable();
    Ok(ranked.into_iter().map(|(_, _, i)| i).collect())
}
pub fn seeded_order(v: V, opts: V) -> R<V> {
    let items = array(&v)?.iter().map(text).collect::<R<Vec<_>>>()?;
    let order = permutation(
        &items,
        text(&opts["seed"])?,
        text(&opts["scope"])?,
        text(&opts["key"])?,
    )?;
    Ok(V::Array(
        order.into_iter().map(|i| V::from(items[i])).collect(),
    ))
}
pub fn seeded_integer(seed: V, lo: V, hi: V, opts: V) -> R<V> {
    draw(
        text(&seed)?,
        integer(&lo)?,
        integer(&hi)?,
        text(&opts["scope"])?,
        text(&opts["key"])?,
    )
    .map(V::from)
}
pub fn draw(seed: &str, lo: i64, hi: i64, scope: &str, key: &str) -> R<i64> {
    let low = lo as i128;
    let width = hi as i128 - low;
    ensure(width > 0, "invalid random bounds")?;
    let width = width as u128;
    let base = prefix("seeded_integer", seed, scope, key)?;
    // The rejected tail is shorter than 2^64, so only its low word can vary.
    // The width fits in u64. Each remainder therefore leaves 64 bits
    // free in u128 for the next big-endian word.
    let tail = if width.is_power_of_two() {
        0
    } else {
        (0..4).fold(1u128, |r, _| (r << 64) % width)
    };
    for i in 0..1_000_000u64 {
        let bytes = base.clone().chain_update(i.to_be_bytes()).finalize();
        let low_word = u64::from_be_bytes(bytes[24..].try_into().unwrap()) as u128;
        if width.is_power_of_two() {
            return Ok((low + (low_word & (width - 1)) as i128) as i64);
        }
        if low_word >= (1u128 << 64) - tail && bytes[..24].iter().all(|b| *b == 255) {
            continue;
        }
        let offset = bytes.chunks_exact(8).fold(0u128, |r, word| {
            ((r << 64) + u64::from_be_bytes(word.try_into().unwrap()) as u128) % width
        });
        return Ok((low + offset as i128) as i64);
    }
    Err("random draw budget exhausted".into())
}
fn round(negative: bool, whole: i128, nonzero: bool, half: Ordering, opts: &V) -> R<V> {
    let up = match text(&opts["rounding"])? {
        "toward_zero" => false,
        "floor" => negative && nonzero,
        "ceiling" => !negative && nonzero,
        "half_up" => half.is_ge(),
        "half_even" => half.is_gt() || (half.is_eq() && whole % 2 == 1),
        _ => return Err("unknown rounding mode".into()),
    };
    let magnitude = whole + i128::from(up);
    checked(i64::try_from(if negative { -magnitude } else { magnitude }).ok())
}
pub fn round_ratio(n: V, d: V, opts: V) -> R<V> {
    let num = integer(&n)? as i128;
    let den = integer(&d)? as i128;
    ensure(den > 0, "expected positive denominator")?;
    let rem = num.abs() % den;
    round(
        num < 0,
        num.abs() / den,
        rem != 0,
        (2 * rem).cmp(&den),
        &opts,
    )
}
pub fn decimal_units(v: V, opts: V) -> R<V> {
    let s = text(&v)?;
    let unsigned = s.strip_prefix(['+', '-']).unwrap_or(s);
    let (whole, frac) = unsigned.split_once('.').unwrap_or((unsigned, ""));
    ensure(
        !whole.is_empty()
            && !unsigned.ends_with('.')
            && whole
                .bytes()
                .chain(frac.bytes())
                .all(|b| b.is_ascii_digit()),
        "invalid decimal text",
    )?;
    let places = integer(&opts["places"])? as usize;
    let (kept, tail) = frac.split_at(places.min(frac.len()));
    let digits = format!("{whole}{kept:0<places$}");
    let units = digits.parse::<u64>().map_err(|_| "integer overflow")?;
    let half = match tail.as_bytes().first() {
        Some(b'5') if tail[1..].bytes().any(|b| b != b'0') => Ordering::Greater,
        Some(b) => b.cmp(&b'5'),
        None => Ordering::Less,
    };
    round(
        s.starts_with('-'),
        units as i128,
        tail.bytes().any(|b| b != b'0'),
        half,
        &opts,
    )
}

// Rescale near the limits of binary64 to avoid comparing two infinities
// or treating a tiny nonzero displacement as an exact match.
#[inline]
pub fn in_radius(dx: f64, dy: f64, r: f64) -> bool {
    let limit = r * r;
    if limit.is_normal() {
        dx * dx + dy * dy <= limit
    } else if r == 0. {
        dx == 0. && dy == 0.
    } else {
        let (u, v) = (dx / r, dy / r);
        u * u + v * v <= 1.
    }
}

pub fn within_radius(table: V, x: V, y: V, r: V, opts: V) -> R<V> {
    let (w, h) = (number(&opts["width"])?, number(&opts["height"])?);
    let (xf, yf) = (text(&opts["x_field"])?, text(&opts["y_field"])?);
    let periodic = boolean(&opts["periodic"])?;
    let coord = |v: &V, extent: f64| -> R<f64> {
        let n = number(v)?;
        ensure(
            n >= 0. && n < extent,
            "within_radius coordinate outside domain",
        )?;
        Ok(n)
    };
    let (x, y, r) = (coord(&x, w)?, coord(&y, h)?, number(&r)?);
    ensure(r >= 0., "within_radius requires nonnegative radius")?;
    let mut result = vec![];
    for row in map(&table)?.values() {
        let mut dx = (coord(&row[xf], w)? - x).abs();
        let mut dy = (coord(&row[yf], h)? - y).abs();
        if periodic {
            dx = dx.min(w - dx);
            dy = dy.min(h - dy);
        }
        if in_radius(dx, dy, r) {
            result.push(row.clone());
        }
    }
    Ok(V::Array(result))
}
