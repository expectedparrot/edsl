// Helpers for generated trusted simulations. None requests a clean restart
// in the general engine. No external decisions can occur on this path.
type Dict<T> = indexmap::IndexMap<Text, T, foldhash::fast::RandomState>;

fn finite(x: f64) -> Option<f64> {
    x.is_finite().then_some(x)
}

fn floor(x: f64) -> Option<i64> {
    let n = x.floor();
    (-9223372036854775808.0..9223372036854775808.0)
        .contains(&n)
        .then_some(n as i64)
}

fn half_even(a: i64, b: i64) -> Option<i64> {
    edsl_machine::round_ratio(V::from(a), V::from(b), json!({"rounding":"half_even"}))
        .ok()?
        .as_i64()
}

// Short identifiers, grid coordinates and labels can be copied without
// allocating in an inner loop. Longer strings share immutable storage.
#[derive(Clone, PartialEq, Eq, Hash)]
enum Text {
    Short([u8; 15], u8),
    Long(std::sync::Arc<str>),
}
impl From<&str> for Text {
    fn from(s: &str) -> Self {
        if s.len() > 15 {
            return Self::Long(s.into());
        }
        let mut bytes = [0; 15];
        bytes[..s.len()].copy_from_slice(s.as_bytes());
        Self::Short(bytes, s.len() as u8)
    }
}
impl Text {
    fn as_str(&self) -> &str {
        match self {
            Self::Short(b, n) => std::str::from_utf8(&b[..*n as usize]).unwrap(),
            Self::Long(s) => s,
        }
    }
}
impl std::ops::Deref for Text {
    type Target = str;
    fn deref(&self) -> &str {
        self.as_str()
    }
}
impl std::fmt::Display for Text {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self)
    }
}
impl std::fmt::Write for Text {
    fn write_str(&mut self, s: &str) -> std::fmt::Result {
        if let Self::Short(b, n) = self {
            let start = *n as usize;
            if start + s.len() <= b.len() {
                b[start..start + s.len()].copy_from_slice(s.as_bytes());
                *n += s.len() as u8;
                return Ok(());
            }
        }
        *self = Self::Long(format!("{self}{s}").into());
        Ok(())
    }
}
impl<'de> serde::Deserialize<'de> for Text {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        String::deserialize(d).map(|s| Text::from(s.as_str()))
    }
}
fn join(parts: std::fmt::Arguments<'_>) -> Text {
    let mut out = Text::from("");
    std::fmt::write(&mut out, parts).unwrap();
    out
}
fn draw(seed: &str, low: i64, high: i64, scope: &str, key: &str) -> Option<i64> {
    edsl_machine::draw(seed, low, high, scope, key).ok()
}
fn shuffle(items: &[Text], seed: &str, scope: &str, key: &str) -> Option<Vec<Text>> {
    let ids = items.iter().map(Text::as_str).collect::<Vec<_>>();
    let indices = edsl_machine::permutation(&ids, seed, scope, key).ok()?;
    Some(indices.into_iter().map(|i| items[i].clone()).collect())
}
fn order(n: usize, seed: &str, scope: &str, round: i64, step: u64) -> Option<Vec<usize>> {
    let labels = (0..n).map(|i| i.to_string()).collect::<Vec<_>>();
    let ids = labels.iter().map(String::as_str).collect::<Vec<_>>();
    edsl_machine::permutation(&ids, seed, scope, &format!("{round}:{step}")).ok()
}

fn pair_key(a: i64, separator: &str, b: i64) -> Text {
    use std::fmt::Write;
    let mut key = Text::from(itoa::Buffer::new().format(a));
    key.write_str(separator).unwrap();
    key.write_str(itoa::Buffer::new().format(b)).unwrap();
    key
}

fn at_key<'a, T>(map: &'a Dict<T>, index: usize, key: &Text) -> Option<&'a T> {
    match map.get_index(index) {
        Some((k, v)) if k == key => Some(v),
        _ => map.get(key),
    }
}

impl serde::Serialize for Text {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        s.serialize_str(self.as_str())
    }
}

fn context_key(round: i64, step: u64, machine: &str, index: usize) -> Text {
    use std::fmt::Write;
    let mut key = Text::from(itoa::Buffer::new().format(round));
    for part in [
        ":",
        itoa::Buffer::new().format(step),
        ":",
        machine,
        ":",
        itoa::Buffer::new().format(index),
    ] {
        key.write_str(part).unwrap();
    }
    key
}

// Reverse a text-valued map over a fixed roster. Each bucket retains the
// source order even after moves, so seeded selections see the same sequence.
struct GroupIndex {
    rank: Dict<usize>,
    groups: Dict<Vec<Text>>,
}
impl GroupIndex {
    fn new(roster: &[Text], assignments: &Dict<Text>) -> Option<Self> {
        let mut result = Self {
            rank: Dict::default(),
            groups: Dict::default(),
        };
        for (i, id) in roster.iter().enumerate() {
            result.rank.insert(id.clone(), i);
            result
                .groups
                .entry(assignments.get(id)?.clone())
                .or_default()
                .push(id.clone());
        }
        Some(result)
    }
    fn members(&self, group: &Text) -> &[Text] {
        self.groups.get(group).map_or(&[], Vec::as_slice)
    }
    fn update(&mut self, assignments: &Dict<Text>, id: &Text, new: &Text) {
        let Some(&pos) = self.rank.get(id) else {
            return;
        };
        let old = &assignments[id];
        if old == new {
            return;
        }
        let previous = self.groups.get_mut(old).unwrap();
        previous.retain(|v| v != id);
        if previous.is_empty() {
            self.groups.swap_remove(old);
        }
        let next = self.groups.entry(new.clone()).or_default();
        let at = next.partition_point(|v| self.rank[v] < pos);
        next.insert(at, id.clone());
    }
}
