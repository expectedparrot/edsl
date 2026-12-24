// Helpers for generated trusted simulations. None requests a clean restart
// in the general engine. No external decisions can occur on this path.
// Store values once in insertion order. A removal leaves a hole until
// compaction, so erasing many keys doesn't repeatedly move the entire tail.
// Canonical decimal keys use lazily allocated pages. Arbitrary names, large
// integers and strings with leading zeros retain exact text identity.
type Named<T> = indexmap::IndexMap<Text, T, foldhash::fast::RandomState>;
const PAGE: usize = 256;
const INDEX_LIMIT: usize = 1 << 20;
#[derive(Clone)]
struct Dict<T> {
    entries: Vec<Option<(Text, T)>>,
    pages: Vec<Option<Box<[usize; PAGE]>>>,
    named: Named<usize>,
    removed: usize,
}
impl<T> Default for Dict<T> {
    fn default() -> Self {
        Self {
            entries: Vec::new(),
            pages: Vec::new(),
            named: Named::default(),
            removed: 0,
        }
    }
}
impl Text {
    #[inline]
    fn ordinal(&self) -> Option<usize> {
        match self {
            Self::Short(_, _, id) if *id < INDEX_LIMIT as u32 => Some(*id as usize),
            _ => None,
        }
    }
    fn parse_ordinal(bytes: &[u8]) -> u32 {
        if bytes.is_empty() || bytes.len() > 7 || (bytes.len() > 1 && bytes[0] == b'0') {
            return u32::MAX;
        }
        let mut i = 0;
        for &b in bytes {
            let d = b.wrapping_sub(b'0');
            if d > 9 {
                return u32::MAX;
            }
            i = i * 10 + d as u32;
        }
        i
    }
    fn integer(n: i64) -> Self {
        Self::from(itoa::Buffer::new().format(n))
    }
}
impl<T> Dict<T> {
    fn len(&self) -> usize {
        self.entries.len() - self.removed
    }

    #[inline]
    fn numeric_pos(&self, i: usize) -> Option<usize> {
        let page = self.pages.get(i / PAGE)?.as_ref()?;
        page[i % PAGE].checked_sub(1)
    }

    #[inline]
    fn position(&self, key: &Text) -> Option<usize> {
        match key.ordinal() {
            Some(i) => self.numeric_pos(i),
            None => self.named.get(key).copied(),
        }
    }
    #[inline]
    fn get_integer(&self, n: i64) -> Option<&T> {
        if !(0..INDEX_LIMIT as i64).contains(&n) {
            return self.get(&Text::integer(n));
        }
        Some(&self.entries[self.numeric_pos(n as usize)?].as_ref()?.1)
    }
    #[inline]
    fn get(&self, key: &Text) -> Option<&T> {
        Some(&self.entries[self.position(key)?].as_ref()?.1)
    }
    fn contains_key(&self, key: &Text) -> bool {
        self.position(key).is_some()
    }

    fn insert(&mut self, key: Text, value: T) {
        if let Some(pos) = self.position(&key) {
            self.entries[pos] = Some((key, value));
            return;
        }
        let pos = self.entries.len();
        if let Some(i) = key.ordinal() {
            if i / PAGE >= self.pages.len() {
                self.pages.resize_with(i / PAGE + 1, || None);
            }
            let page = self.pages[i / PAGE].get_or_insert_with(|| Box::new([0; PAGE]));
            page[i % PAGE] = pos + 1;
        } else {
            self.named.insert(key.clone(), pos);
        }
        self.entries.push(Some((key, value)));
    }
    fn shift_remove(&mut self, key: &Text) {
        let Some(pos) = self.position(key) else {
            return;
        };
        self.entries[pos] = None;
        if let Some(i) = key.ordinal() {
            self.pages[i / PAGE].as_mut().unwrap()[i % PAGE] = 0;
        } else {
            self.named.swap_remove(key);
        }
        self.removed += 1;
        if self.removed > 32 && self.removed > self.len() / 2 {
            self.entries.retain(Option::is_some);
            for (j, (name, _)) in self.entries.iter().flatten().enumerate() {
                if let Some(i) = name.ordinal() {
                    self.pages[i / PAGE].as_mut().unwrap()[i % PAGE] = j + 1;
                } else {
                    *self.named.get_mut(name).unwrap() = j;
                }
            }
            self.removed = 0;
        }
    }
    fn iter(&self) -> impl Iterator<Item = (&Text, &T)> {
        self.entries.iter().flatten().map(|(k, v)| (k, v))
    }
    fn values(&self) -> impl Iterator<Item = &T> {
        self.entries.iter().flatten().map(|(_, v)| v)
    }
}
impl<'de, T: serde::Deserialize<'de>> serde::Deserialize<'de> for Dict<T> {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        let map = Named::<T>::deserialize(d)?;
        let mut out = Self::default();
        out.entries.reserve(map.len());
        for (k, v) in map {
            out.insert(k, v);
        }
        Ok(out)
    }
}
impl<T: serde::Serialize> serde::Serialize for Dict<T> {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        s.collect_map(self.iter())
    }
}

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
    Short([u8; 15], u8, u32),
    Long(std::sync::Arc<str>),
}
impl From<&str> for Text {
    fn from(s: &str) -> Self {
        if s.len() > 15 {
            return Self::Long(s.into());
        }
        let mut bytes = [0; 15];
        bytes[..s.len()].copy_from_slice(s.as_bytes());
        Self::Short(bytes, s.len() as u8, Self::parse_ordinal(s.as_bytes()))
    }
}
impl Text {
    fn as_str(&self) -> &str {
        match self {
            Self::Short(b, n, _) => std::str::from_utf8(&b[..*n as usize]).unwrap(),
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
        if let Self::Short(b, n, id) = self {
            let start = *n as usize;
            if start + s.len() <= b.len() {
                b[start..start + s.len()].copy_from_slice(s.as_bytes());
                *n += s.len() as u8;
                *id = Self::parse_ordinal(&b[..*n as usize]);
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
    match map.entries.get(index).and_then(Option::as_ref) {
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
    rank: Named<usize>,
    groups: Named<Vec<Text>>,
}
impl GroupIndex {
    fn new(roster: &[Text], assignments: &Dict<Text>) -> Option<Self> {
        let mut result = Self {
            rank: Named::default(),
            groups: Named::default(),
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
        let old = assignments.get(id).unwrap();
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
