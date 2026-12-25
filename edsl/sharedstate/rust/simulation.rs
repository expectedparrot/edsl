// Standalone simulation executable. The compiler emits the schedule in plan.rs.
#![allow(
    dead_code,
    unused_variables,
    unused_mut,
    unused_parens,
    unused_assignments
)]
use serde_json::{json, Value as V};
use std::collections::HashMap;
use std::io::{self, BufRead, Write};
use std::ops::Range;
type R<T> = Result<T, String>;

include!("plan.rs");

#[derive(Default)]
struct Tables {
    native: Option<Native>,
    runs: Vec<V>,
    rounds: Vec<V>,
    events: Vec<V>,
}

struct Trial<'a> {
    params: V,
    seed: String,
    id: usize,
    round: u64,
    step: u64,
    rejections: u64,
    states: HashMap<String, Vec<V>>,
    views: HashMap<(&'static str, usize), V>,
    pending: Vec<(&'static str, usize, V)>,
    events: &'a mut Vec<V>,
    members: &'a V,
}

fn boolean(v: V) -> R<bool> {
    v.as_bool()
        .ok_or_else(|| "Expected a Boolean condition".into())
}

impl Trial<'_> {
    fn context(&self, name: &str, i: usize) -> V {
        json!({"index":i,"round":self.round,"seed":self.seed,
            "key":format!("{}:{}:{name}:{i}", self.round,self.step)})
    }

    fn view(&mut self, name: &'static str, i: usize, key: &str) -> R<V> {
        if !self.views.contains_key(&(name, i)) {
            let view = edsl_machine::run(&json!({"op":"render_view","machine":name,
                "state":self.states[name][i],"current":self.context(name,i)}))?;
            self.views.insert((name, i), view);
        }
        Ok(self.views[&(name, i)][key].clone())
    }

    fn views(&mut self, name: &'static str, key: &str) -> R<V> {
        (0..self.states[name].len())
            .map(|i| self.view(name, i, key))
            .collect::<R<Vec<_>>>()
            .map(V::Array)
    }

    fn complete(&self, name: &str) -> R<bool> {
        for state in &self.states[name] {
            if !boolean(edsl_machine::run(
                &json!({"op":"complete","machine":name,"state":state}),
            )?)? {
                return Ok(false);
            }
        }
        Ok(true)
    }

    fn order(&self, name: &str) -> R<Vec<usize>> {
        let ids = (0..self.states[name].len())
            .map(|i| V::from(i.to_string()))
            .collect();
        let ordered = edsl_machine::seeded_order(
            V::Array(ids),
            json!({
                "seed":self.seed,"scope":name,"key":format!("{}:{}", self.round,self.step)
            }),
        )?;
        Ok(ordered
            .as_array()
            .unwrap()
            .iter()
            .map(|x| x.as_str().unwrap().parse().unwrap())
            .collect())
    }

    fn lookup_index(&mut self, target: &'static str, by: &str) -> R<HashMap<String, usize>> {
        let mut index = HashMap::new();
        for j in 0..self.states[target].len() {
            match self.view(target, j, by)? {
                V::Null => continue,
                V::String(key) if !index.contains_key(&key) => {
                    index.insert(key, j);
                }
                _ => return Err(format!("Lookup needs unique text keys in {target}.{by}")),
            }
        }
        Ok(index)
    }

    fn lookup(
        &mut self,
        source: &'static str,
        i: usize,
        match_key: &str,
        target: &'static str,
        key: &str,
        index: &HashMap<String, usize>,
    ) -> R<V> {
        let value = self.view(source, i, match_key)?;
        if value.is_null() {
            return Ok(V::Null);
        }
        let j = value
            .as_str()
            .and_then(|k| index.get(k))
            .ok_or("Lookup needs a matching text key")?;
        self.view(target, *j, key)
    }

    fn gather(
        &mut self,
        source: &str,
        i: usize,
        indices: &str,
        target: &'static str,
        key: &str,
    ) -> R<V> {
        let members = self.members;
        let neighbors = members[source][i][indices]
            .as_array()
            .ok_or("Missing indices")?;
        neighbors
            .iter()
            .map(|j| self.view(target, j.as_u64().ok_or("Invalid index")? as usize, key))
            .collect::<R<Vec<_>>>()
            .map(V::Array)
    }

    fn pairs(
        &mut self,
        name: &'static str,
        left: &str,
        right: &str,
        by: Option<&str>,
    ) -> R<Vec<(usize, usize)>> {
        // Iterate groups in first-seen order for identical Python/Rust traces.
        let mut indices = HashMap::new();
        let mut groups: Vec<(Vec<usize>, Vec<usize>)> = Vec::new();
        for i in self.order(name)? {
            let a = boolean(self.view(name, i, left)?)?;
            let b = boolean(self.view(name, i, right)?)?;
            if a && b {
                return Err("Pair selectors must be disjoint Boolean views".into());
            }
            if !a && !b {
                continue;
            }
            let key = match by {
                Some(view) => self
                    .view(name, i, view)?
                    .as_str()
                    .ok_or("Pair.by requires text values")?
                    .to_owned(),
                None => String::new(),
            };
            let group = *indices.entry(key).or_insert_with(|| {
                groups.push((Vec::new(), Vec::new()));
                groups.len() - 1
            });
            if a {
                groups[group].0.push(i)
            } else {
                groups[group].1.push(i)
            }
        }
        Ok(groups
            .into_iter()
            .flat_map(|(a, b)| a.into_iter().zip(b))
            .collect())
    }

    fn begin(&mut self) {
        self.step += 1;
        self.views.clear();
    }

    // An Ask suspends this trial. Only the explicit scenario and decision
    // identity cross the process boundary. State commits still happen in Rust.
    fn ask(&self, name: &str, i: usize, spec: &str, scenario: V) -> R<V> {
        if std::env::args().nth(1).as_deref() != Some("--edsl-host") {
            return Err("Ask requires an EDSL host. Use plan.run(backend=\"rust\").".into());
        }
        let spec: V = serde_json::from_str(spec).map_err(|e| e.to_string())?;
        let request = json!({"ask":{"spec":spec,"scenario":scenario,"run_id":self.id,"seed":self.seed.parse::<u64>().unwrap(),
            "round":self.round,"step":self.step,"machine":name,"index":i}});
        writeln!(io::stdout(), "{request}").map_err(|e| e.to_string())?;
        io::stdout().flush().map_err(|e| e.to_string())?;
        let mut line = String::new();
        io::stdin()
            .read_line(&mut line)
            .map_err(|e| e.to_string())?;
        let mut reply: V = serde_json::from_str(&line).map_err(|e| e.to_string())?;
        reply
            .get_mut("answer")
            .map(V::take)
            .ok_or("Missing EDSL answer".into())
    }

    fn execute(
        &mut self,
        name: &'static str,
        i: usize,
        command: &str,
        inputs: V,
        staged: bool,
    ) -> R<()> {
        let mut request = json!({"op":"execute","machine":name,"command":command,
            "current":self.context(name,i),"state":self.states[name][i]});
        request["inputs"] = inputs;
        let mut result =
            edsl_machine::run(&request).map_err(|e| format!("{name}[{i}].{command}: {e}"))?;
        let event = &result["event"];
        if event["status"] == "rejected" {
            self.rejections += 1;
        }
        if TRACE {
            self.events
                .push(json!({"run_id":self.id,"round":self.round,"step":self.step,
                "machine":name,"index":i,"command":command,"inputs":event["inputs"],
                "status":event["status"],"reason_code":event["reason_code"]}));
        }
        let state = result["state"].take();
        if staged {
            self.pending.push((name, i, state));
        } else {
            self.states.get_mut(name).unwrap()[i] = state;
            self.views.remove(&(name, i));
        }
        Ok(())
    }

    fn commit(&mut self) {
        for (name, i, state) in self.pending.drain(..) {
            self.states.get_mut(name).unwrap()[i] = state;
        }
        self.views.clear();
    }
}

fn trial_parameters(design: &V, id: usize, opts: &Options) -> (V, V, String) {
    let replicate = id % REPETITIONS;
    let seed = opts.seed + replicate as u64;
    let mut cell = id / REPETITIONS;
    let mut meta = json!({"run_id":id,"replicate":replicate,"seed":seed});
    if SOLVING {
        // Solver profiles already contain every parameter and axis. Save them
        // once per solution instead of copying them into every output row.
        return (V::Object(opts.parameters.clone()), meta, seed.to_string());
    }
    let mut params = design["parameters"].clone();
    for (key, value) in &opts.parameters {
        params[key] = value.clone();
    }
    // Least significant axis varies fastest, like itertools.product.
    for (key, axis) in design["axes"].as_object().unwrap().iter().rev() {
        let n = axis.as_array().unwrap().len();
        params[key] = axis[cell % n].clone();
        cell /= n;
    }
    for (key, value) in params.as_object().unwrap() {
        meta[format!("param.{key}")] = value.clone();
    }

    (params, meta, seed.to_string())
}

fn save(runs: &mut Vec<V>, rounds: &mut Vec<V>, mut row: V, last: bool, done: bool) {
    if last {
        if HISTORY {
            rounds.push(row.clone());
        }
        row["stop_reason"] = V::from(if done { "until" } else { "max_rounds" });
        runs.push(row);
    } else {
        rounds.push(row);
    }
}

struct Options {
    parameters: serde_json::Map<String, V>,
    seed: u64,
    workers: usize,
    columns: bool,
}

fn options(seed: u64, workers: Option<usize>, columns: bool) -> R<Options> {
    if seed > (1u64 << 63) - REPETITIONS as u64 {
        return Err("Seed range exceeds signed 64-bit integers".into());
    }
    if workers == Some(0) {
        return Err("Expected a positive worker count".into());
    }
    if HAS_ASK && workers.unwrap_or(1) > 1 {
        return Err("Ask requires sequential execution".into());
    }
    let workers = if HAS_ASK || RUNS == 1 || workers == Some(1) {
        1
    } else {
        let available = std::thread::available_parallelism().map_or(1, |n| n.get());
        workers.unwrap_or(available).min(available).min(RUNS)
    };
    Ok(Options {
        parameters: Default::default(),
        seed,
        workers,
        columns,
    })
}

// Each contiguous range owns its output. Joining in range order preserves
// ordering even when trials stop early and the workers finish out of order.
fn batches<T: Send>(workers: usize, run: impl Fn(Range<usize>) -> T + Sync) -> Vec<T> {
    if workers == 1 {
        return vec![run(0..RUNS)];
    }
    std::thread::scope(|scope| {
        let mut handles = Vec::with_capacity(workers);
        let mut start = 0;
        for worker in 0..workers {
            let end = start + RUNS / workers + usize::from(worker < RUNS % workers);
            let task = &run;
            handles.push(scope.spawn(move || task(start..end)));
            start = end;
        }
        handles.into_iter().map(|h| h.join().unwrap()).collect()
    })
}

fn merge(mut parts: Vec<Tables>) -> Tables {
    if parts.len() == 1 {
        return parts.pop().unwrap();
    }
    let mut out = Tables::default();
    for mut part in parts {
        if let Some(cols) = part.native {
            let offset = if HISTORY {
                out.rounds.len()
            } else {
                out.runs.len()
            };
            out.native
                .get_or_insert_with(Native::default)
                .extend(cols, offset);
        }
        out.runs.append(&mut part.runs);
        out.rounds.append(&mut part.rounds);
        out.events.append(&mut part.events);
    }
    out
}

fn simulate(opts: &Options) -> R<Tables> {
    if let Some(tables) = specialized(opts) {
        return Ok(tables);
    }
    if std::env::args().any(|s| s == "--require-typed") {
        return Err("Plan requires the general scheduler".into());
    }

    let design = design();
    let mut initial = HashMap::new();
    for (name, size) in design["sizes"].as_object().unwrap() {
        let state = edsl_machine::run(&json!({"machine":name,"op":"initial_state"}))?;
        initial.insert(name.clone(), vec![state; size.as_u64().unwrap() as usize]);
    }
    let parts = batches(opts.workers, |ids| -> R<Tables> {
        let mut tables = Tables::default();
        for id in ids {
            let (params, meta, seed) = trial_parameters(&design, id, opts);
            let mut s = Trial {
                params,
                seed,
                id,
                round: 0,
                step: 0,
                rejections: 0,
                states: initial.clone(),
                views: HashMap::new(),
                pending: Vec::new(),
                events: &mut tables.events,
                members: &design["members"],
            };
            setup(&mut s).map_err(|e| format!("Run {id} setup: {e}"))?;
            loop {
                let done = finished(&mut s)?;
                let last = done || s.round == MAX_ROUNDS;
                if HISTORY || last {
                    let mut row = meta.clone();
                    row["round"] = V::from(s.round);
                    row["rejections"] = V::from(s.rejections);
                    record(&mut s, &mut row)?;
                    save(&mut tables.runs, &mut tables.rounds, row, last, done);
                    if last {
                        break;
                    }
                }
                s.round += 1;
                s.step = 0;
                s.views.clear();
                advance(&mut s)
                    .map_err(|e| format!("Run {id} round {} step {}: {e}", s.round, s.step))?;
            }
        }
        Ok(tables)
    });
    Ok(merge(parts.into_iter().collect::<R<_>>()?))
}

// Both output shapes stream the same typed buffers. The final observation
// is shared between runs and rounds, and metadata remains small JSON rows.
struct Table<'a> {
    rows: &'a [V],
    native: Option<&'a Native>,
    finals: bool,
    columns: bool,
}
struct Row<'a>(&'a Table<'a>, usize);
struct Column<'a>(&'a Table<'a>, usize);
struct Cell<'a>(&'a Table<'a>, usize, usize);

impl Table<'_> {
    fn keys(&self) -> impl Iterator<Item = &str> {
        let meta = self
            .rows
            .first()
            .and_then(V::as_object)
            .into_iter()
            .flat_map(|m| m.keys().map(String::as_str));
        let names = if self.rows.is_empty() || self.native.is_none() {
            &[][..]
        } else {
            Native::NAMES
        };
        // The ordinary row interface puts stop_reason after recorded fields.
        let final_row = self.finals && !names.is_empty();
        meta.filter(move |k| !final_row || *k != "stop_reason")
            .chain(names.iter().copied())
            .chain(final_row.then_some("stop_reason"))
    }
}
impl serde::Serialize for Cell<'_> {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        let Self(table, row, col) = *self;
        let meta = table.rows[row].as_object().unwrap();
        let split = meta.len() - usize::from(table.finals && table.native.is_some());
        if col < split {
            return meta.iter().nth(col).unwrap().1.serialize(s);
        }
        let native = table.native.unwrap();
        let i = if table.finals {
            native.finals[row]
        } else {
            row
        };
        if col == split + Native::NAMES.len() {
            return meta["stop_reason"].serialize(s);
        }
        native.cell(col - split, i, s)
    }
}
impl serde::Serialize for Row<'_> {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        if self.0.native.is_none() {
            return self.0.rows[self.1].serialize(s);
        }
        s.collect_map(
            self.0
                .keys()
                .enumerate()
                .map(|(j, k)| (k, Cell(self.0, self.1, j))),
        )
    }
}
impl serde::Serialize for Column<'_> {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        s.collect_seq((0..self.0.rows.len()).map(|i| Cell(self.0, i, self.1)))
    }
}
impl serde::Serialize for Table<'_> {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        if self.columns {
            s.collect_map(self.keys().enumerate().map(|(i, k)| (k, Column(self, i))))
        } else {
            s.collect_seq((0..self.rows.len()).map(|i| Row(self, i)))
        }
    }
}

fn emit(tables: Tables, columns: bool, out: &mut impl Write) -> R<()> {
    use serde::ser::SerializeMap;
    use serde::Serializer;
    let mut s = serde_json::Serializer::new(out);
    let mut result = s.serialize_map(Some(3)).map_err(|e| e.to_string())?;
    let native = tables.native.as_ref();
    for (key, table) in [
        (
            "runs",
            Table {
                rows: &tables.runs,
                native,
                finals: true,
                columns,
            },
        ),
        (
            "rounds",
            Table {
                rows: &tables.rounds,
                native,
                finals: false,
                columns,
            },
        ),
        (
            "events",
            Table {
                rows: &tables.events,
                native: None,
                finals: false,
                columns,
            },
        ),
    ] {
        result
            .serialize_entry(key, &table)
            .map_err(|e| e.to_string())?;
    }
    result.end().map_err(|e| e.to_string())
}

// The compiled plan fixes layouts and the Cartesian product. A request can
// replace numeric inputs with the same layout, never change the grid.
fn compatible(default: &V, value: &V) -> bool {
    let real = |v: &V| v.is_f64() && v.as_f64().is_some_and(f64::is_finite);
    match (default, value) {
        (V::Array(a), V::Array(b)) => {
            !a.is_empty() && a.len() == b.len() && a.iter().all(real) && b.iter().all(real)
        }
        _ => (default.is_i64() && value.is_i64()) || (real(default) && real(value)),
    }
}

fn request(line: &str) -> R<Options> {
    let obj: V = serde_json::from_str(line).map_err(|e| e.to_string())?;
    let seed = obj["seed"].as_u64().ok_or("Expected seed")?;
    let workers = if obj["workers"].is_null() {
        None
    } else {
        Some(obj["workers"].as_u64().ok_or("Expected worker count")? as usize)
    };
    let mut opts = options(seed, workers, obj["columns"].as_bool().unwrap_or(false))?;
    if let Some(values) = obj.get("parameters") {
        static DESIGN: std::sync::LazyLock<V> = std::sync::LazyLock::new(design);
        for (k, v) in values.as_object().ok_or("Expected a parameter map")? {
            if DESIGN["axes"].get(k).is_some() || !compatible(&DESIGN["parameters"][k], v) {
                return Err(format!("Invalid parameter override: {k}"));
            }
            opts.parameters.insert(k.clone(), v.clone());
        }
    }
    Ok(opts)
}

fn simulation_main() -> R<()> {
    let mut out = io::BufWriter::new(io::stdout().lock());
    let args: Vec<_> = std::env::args().skip(1).collect();
    let flag = |name: &str| args.iter().any(|s| s == name);
    if flag("--worker") {
        if HAS_ASK {
            return Err("Ask requires an EDSL host".into());
        }
        for line in io::stdin().lock().lines() {
            let line = line.map_err(|e| e.to_string())?;
            match request(&line).and_then(|opts| simulate(&opts).map(|t| (opts, t))) {
                Ok((opts, tables)) => emit(tables, opts.columns, &mut out)?,
                Err(e) => serde_json::to_writer(&mut out, &json!({"error":e}))
                    .map_err(|e| e.to_string())?,
            }
            writeln!(out)
                .and_then(|_| out.flush())
                .map_err(|e| e.to_string())?;
        }
        return Ok(());
    }
    let workers = args
        .iter()
        .position(|x| x == "--workers")
        .map(|i| {
            args.get(i + 1)
                .and_then(|s| s.parse::<usize>().ok())
                .ok_or("Expected worker count")
        })
        .transpose()?;
    let seed = args
        .iter()
        .position(|x| x == "--seed")
        .map(|i| {
            args.get(i + 1)
                .and_then(|s| s.parse::<u64>().ok())
                .ok_or("Expected a nonnegative seed")
        })
        .transpose()?
        .unwrap_or(SEED);
    let opts = options(seed, workers, flag("--columns"))?;
    let start = std::time::Instant::now();
    let tables = simulate(&opts)?;
    if flag("--timing") {
        eprintln!("{}", start.elapsed().as_secs_f64());
    }
    emit(tables, opts.columns, &mut out)?;
    out.flush().map_err(|e| e.to_string())
}
