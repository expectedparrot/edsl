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
        let mut buffer = itoa::Buffer::new();
        let s = buffer.format(n);
        if s.len() > 15 {
            return Self::Long(s.into());
        }
        let mut bytes = [0; 15];
        bytes[..s.len()].copy_from_slice(s.as_bytes());
        // Identical representation to parse_ordinal, without reparsing.
        let ordinal = if (0..10_000_000).contains(&n) {
            n as u32
        } else {
            u32::MAX
        };
        Self::Short(bytes, s.len() as u8, ordinal)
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

    fn insert(&mut self, key: Text, value: T) -> usize {
        if let Some(pos) = self.position(&key) {
            self.entries[pos] = Some((key, value));
            return pos;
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
        pos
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
// A uniform grid over a bounded 2D domain. Cell masks use stable storage
// positions, so visiting set bits preserves the map's insertion order even
// when a record crosses a boundary. Only used for maps without deletions.
#[derive(Default)]
struct SpatialCell {
    bits: Vec<u64>,
}

struct SpatialIndex {
    width: f64,
    height: f64,
    periodic: bool,
    cells: Vec<SpatialCell>,
    points: Vec<(f64, f64)>,
}

impl SpatialIndex {
    const N: usize = 16;
    fn new(width: f64, height: f64, periodic: bool) -> Self {
        Self {
            width,
            height,
            periodic,
            points: vec![],
            cells: (0..Self::N * Self::N)
                .map(|_| SpatialCell::default())
                .collect(),
        }
    }
    #[inline]
    fn cell(pos: f64, extent: f64) -> usize {
        ((pos / extent * Self::N as f64) as usize).min(Self::N - 1)
    }
    fn valid(&self, x: f64, y: f64) -> bool {
        x >= 0. && y >= 0. && x < self.width && y < self.height
    }
    fn update(&mut self, i: usize, x: f64, y: f64) -> Option<()> {
        if !self.valid(x, y) {
            return None;
        }
        let bucket = Self::cell(x, self.width) * Self::N + Self::cell(y, self.height);
        let bit = 1u64 << (i % 64);
        let w = i / 64;
        if i == self.points.len() {
            self.points.push((x, y));
        } else {
            let (ox, oy) = std::mem::replace(self.points.get_mut(i)?, (x, y));
            let old = Self::cell(ox, self.width) * Self::N + Self::cell(oy, self.height);
            if old == bucket {
                return Some(());
            }
            self.cells[old].bits[w] &= !bit;
        }
        let bits = &mut self.cells[bucket].bits;
        if bits.len() <= w {
            bits.resize(w + 1, 0);
        }
        bits[w] |= bit;
        Some(())
    }

    // Include edge cells on both sides of an exact boundary. A wide query
    // visits each cell at most once, even on a torus.
    fn span(&self, pos: f64, extent: f64, r: f64) -> std::ops::Range<usize> {
        let center = Self::cell(pos, extent);
        let reach = ((r / extent * Self::N as f64) as usize).min(Self::N) + 1;
        if self.periodic {
            if reach * 2 + 1 >= Self::N {
                return 0..Self::N;
            }
            let start = center + Self::N - reach;
            start..start + reach * 2 + 1
        } else {
            center.saturating_sub(reach)..(center + reach + 1).min(Self::N)
        }
    }

    fn query(&self, x: f64, y: f64, r: f64) -> Option<impl Iterator<Item = usize> + '_> {
        if !self.valid(x, y) || !(r >= 0.) {
            return None;
        }
        let mut mask = vec![0u64; self.points.len().div_ceil(64)];
        let ys = self.span(y, self.height, r);
        for a in self.span(x, self.width, r) {
            for b in ys.clone() {
                let cell = &self.cells[(a % Self::N) * Self::N + b % Self::N];
                for (word, bits) in mask.iter_mut().zip(&cell.bits) {
                    *word |= *bits;
                }
            }
        }
        Some(
            mask.into_iter()
                .enumerate()
                .flat_map(|(w, mut bits)| {
                    std::iter::from_fn(move || {
                        if bits == 0 {
                            return None;
                        }
                        let i = bits.trailing_zeros() as usize;
                        bits &= bits - 1;
                        Some(w * 64 + i)
                    })
                })
                .filter(move |&i| {
                    let (u, v) = self.points[i];
                    let mut dx = (u - x).abs();
                    let mut dy = (v - y).abs();
                    if self.periodic {
                        dx = dx.min(self.width - dx);
                        dy = dy.min(self.height - dy);
                    }
                    edsl_machine::in_radius(dx, dy, r)
                }),
        )
    }
}

// A compact projection for integer-valued maps often read by decimal
// index with one literal default. The ordered map still owns the keys.
// Noncanonical and out-of-range keys continue to use ordinary lookups.
struct DenseIntegers {
    data: Vec<i64>,
    default: i64,
}
impl DenseIntegers {
    fn new(map: &Dict<i64>, default: i64) -> Self {
        let mut index = Self {
            data: vec![],
            default,
        };
        for (key, n) in map.iter() {
            index.put(key, *n);
        }
        index
    }
    fn put(&mut self, key: &Text, n: i64) {
        if let Some(i) = key.ordinal() {
            if i >= self.data.len() {
                self.data.resize(i + 1, self.default);
            }
            self.data[i] = n;
        }
    }
    #[inline]
    fn read(&self, i: i64, map: &Dict<i64>) -> i64 {
        let pos = i as usize;
        if let Some(&n) = self.data.get(pos) {
            return n;
        }
        if pos < INDEX_LIMIT {
            return self.default;
        }
        map.get_integer(i).copied().unwrap_or(self.default)
    }
}

// Capture arguments against the command snapshot, then reuse the buffer
// in the commit phase. The source collection is never exposed by reference.
enum ListEdit<T> {
    Append(T),
    AppendTwo(T, T),
    Remove(T),
}
impl<T: PartialEq> Dict<Vec<T>> {
    fn edit(&mut self, key: Text, op: ListEdit<T>, original: Option<Vec<T>>) {
        let pos = match self.position(&key) {
            Some(pos) => pos,
            None => self.insert(key, Vec::new()),
        };
        let values = &mut self.entries[pos].as_mut().unwrap().1;
        if let Some(snapshot) = original {
            *values = snapshot;
        }
        match op {
            ListEdit::Append(x) => values.push(x),
            ListEdit::AppendTwo(x, y) => {
                values.push(x);
                values.push(y);
            }
            ListEdit::Remove(x) => values.retain(|v| v != &x),
        }
    }
}

// A sorted sequence with head-only removal and stable insertion. Heap layout
// stays private; arbitrary sequence expressions see a sorted snapshot.
trait QueueOrder: Clone {
    type Row: Clone;
    fn compare(a: &Self::Row, b: &Self::Row) -> std::cmp::Ordering;
}

#[derive(Clone)]
struct Queued<Q: QueueOrder>(Q::Row, u64);

impl<Q: QueueOrder> Ord for Queued<Q> {
    fn cmp(&self, other: &Self) -> std::cmp::Ordering {
        // BinaryHeap pops the greatest entry. Earlier insertions win ties.
        Q::compare(&other.0, &self.0).then_with(|| other.1.cmp(&self.1))
    }
}
impl<Q: QueueOrder> PartialOrd for Queued<Q> {
    fn partial_cmp(&self, other: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(other))
    }
}
impl<Q: QueueOrder> PartialEq for Queued<Q> {
    fn eq(&self, other: &Self) -> bool {
        self.cmp(other).is_eq()
    }
}
impl<Q: QueueOrder> Eq for Queued<Q> {}

#[derive(Clone)]
struct StableQueue<Q: QueueOrder> {
    heap: std::collections::BinaryHeap<Queued<Q>>,
    next: u64,
}

impl<Q: QueueOrder> StableQueue<Q> {
    fn new(rows: &[Q::Row]) -> Self {
        let heap = rows
            .iter()
            .enumerate()
            .map(|(i, row)| Queued(row.clone(), i as u64))
            .collect();
        Self {
            heap,
            next: rows.len() as u64,
        }
    }
    fn push(&mut self, row: Q::Row) -> Option<()> {
        self.heap.push(Queued(row, self.next));
        self.next = self.next.checked_add(1)?;
        Some(())
    }
    fn snapshot(&self) -> Vec<Q::Row> {
        self.heap
            .clone()
            .into_sorted_vec()
            .into_iter()
            .rev()
            .map(|x| x.0)
            .collect()
    }
}
