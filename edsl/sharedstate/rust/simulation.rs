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
use std::io::{self, Write};
type R<T> = Result<T, String>;

include!("plan.rs");

#[derive(Default)]
struct Tables {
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

    fn pairs(&mut self, name: &'static str, left: &str, right: &str) -> R<Vec<(usize, usize)>> {
        let (mut a, mut b) = (Vec::new(), Vec::new());
        for i in self.order(name)? {
            match (
                boolean(self.view(name, i, left)?)?,
                boolean(self.view(name, i, right)?)?,
            ) {
                (true, true) => return Err("Pair selectors must be disjoint Boolean views".into()),
                (true, false) => a.push(i),
                (false, true) => b.push(i),
                _ => {}
            }
        }
        Ok(a.into_iter().zip(b).collect())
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

fn trial_parameters(design: &V, id: usize) -> (V, V, String) {
    let replicate = id % REPETITIONS;
    let seed = SEED + replicate as u64;
    let mut cell = id / REPETITIONS;
    let mut params = design["parameters"].clone();
    // Least significant axis varies fastest, like itertools.product.
    for (key, axis) in design["axes"].as_object().unwrap().iter().rev() {
        let n = axis.as_array().unwrap().len();
        params[key] = axis[cell % n].clone();
        cell /= n;
    }
    let mut meta = json!({"run_id":id,"replicate":replicate,"seed":seed});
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

fn simulate() -> R<Tables> {
    if let Some(tables) = specialized() {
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
    let mut tables = Tables::default();
    for id in 0..RUNS {
        let (params, meta, seed) = trial_parameters(&design, id);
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
}

fn main() -> R<()> {
    let start = std::time::Instant::now();
    let tables = simulate()?;
    if std::env::args().any(|arg| arg == "--timing") {
        eprintln!("{}", start.elapsed().as_secs_f64());
    }
    let mut out = io::BufWriter::new(io::stdout().lock());
    let mut result = json!({});
    result["runs"] = V::Array(tables.runs);
    result["rounds"] = V::Array(tables.rounds);
    result["events"] = V::Array(tables.events);
    serde_json::to_writer(&mut out, &result).map_err(|e| e.to_string())?;
    out.flush().map_err(|e| e.to_string())
}
