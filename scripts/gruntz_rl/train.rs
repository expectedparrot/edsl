// Executable example linked directly against the generated EDSL machine.
mod features;
use edsl_machine::native::State;
use features::{dot, encode, sign, Vector, KEYS};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    io::{self, BufRead, Write},
    path::Path,
    time::Instant,
};

const GAMMA: f64 = 0.985;
const LAMBDA: f64 = 0.85;
const LIMIT: i64 = 60;
const BATCH: usize = 96;
const SEED: u64 = 370105;

struct Rng(u64);
impl Rng {
    fn uniform(&mut self) -> f64 {
        self.0 = self.0.wrapping_add(0x9e3779b97f4a7c15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d049bb133111eb);
        ((z ^ (z >> 31)) >> 11) as f64 / ((1u64 << 53) as f64)
    }
    fn pick<T: Copy>(&mut self, items: &[T]) -> T {
        items[(self.uniform() * items.len() as f64) as usize]
    }
}

fn play(s: &State, order: &str) -> State {
    let inputs =
        json!({"actor":s.read_position().read_side(),"revision":s.read_revision(),"order":order});
    let t = s
        .execute("play", &inputs)
        .unwrap_or_else(|| panic!("unsupported transition {inputs}"));
    assert_eq!(t.status(), "applied", "{inputs} {:?}", t.reason_code);
    t.state
}
fn starts() -> [State; 2] {
    let green = State::initial().unwrap();
    let mut blue = green.to_json();
    blue["position"]["first"] = json!("blue");
    blue["position"]["side"] = json!("blue");
    [green, State::from_json(&blue).unwrap()]
}

// Pick starting deployments from the actual legal menu. The attacker's
// non-cannon truck excludes the preset opening pairs used by the JS arena.
fn setup(mut s: State, rng: &mut Rng) -> State {
    for i in 0..6 {
        let legal = s.render_view().unwrap().legal;
        let infantry = rng.uniform() < 0.55;
        let subset: Vec<_> = legal
            .iter()
            .copied()
            .filter(|a| {
                if i == 0 {
                    a.starts_with("DEPLOY TRUCK ") && !a.contains("CANNON")
                } else {
                    !infantry || a.starts_with("DEPLOY GRUNT ") || a.starts_with("DEPLOY CAPTAIN ")
                }
            })
            .collect();
        s = play(&s, rng.pick(&subset));
    }
    assert!(!s.read_position().read_setup());
    s
}

// One-order lookahead, from the acting side's perspective. When deployment
// is optional compare the best movement to staying put before ranking drops.
fn choose(s: &State, w: &Vector, rng: &mut Rng, noise: f64) -> (&'static str, State) {
    let actor = s.read_position().read_side();
    let sign = sign(actor);
    let legal = s.render_view().expect("view").legal;
    let mut best = None;
    let mut high = f64::NEG_INFINITY;
    let mut has_drop = false;
    for &a in &legal {
        if a.starts_with("DEPLOY ") {
            has_drop = true;
            continue;
        }
        let t = play(s, a);
        if t.complete().unwrap() {
            return (a, t);
        }
        let v = sign * dot(&encode(&t, t.read_position().read_side() == actor), w)
            + noise * (rng.uniform() - 0.5);
        if v > high {
            high = v;
            best = Some((a, t));
        }
    }
    if !has_drop || high > sign * dot(&encode(s, true), w) + 0.08 {
        return best.expect("legal action");
    }
    high = f64::NEG_INFINITY;
    for &a in &legal {
        if !a.starts_with("DEPLOY ") {
            continue;
        }
        let t = play(s, a);
        // All deployments within the same turn share the same scoring points.
        if t.complete().unwrap() {
            return (a, t);
        }
        let v = sign * dot(&encode(&t, t.read_position().read_side() == actor), w)
            + noise * (rng.uniform() - 0.5);
        if v > high {
            high = v;
            best = Some((a, t));
        }
    }
    best.expect("legal deployment")
}

struct Episode {
    grad: Vector,
    turns: usize,
    orders: i64,
    result: i32,
    mse: f64,
}
fn episode(initial: &[State; 2], id: usize, w: &Vector) -> Episode {
    let mut rng = Rng(SEED ^ (id as u64).wrapping_mul(0xd1342543de82ef95));
    let mut s = setup(initial[id % 2], &mut rng);
    let mut history = Vec::with_capacity(LIMIT as usize);
    let noise = 0.08 + 0.30 * rng.uniform();
    while !s.complete().unwrap() && s.read_position().read_turn() <= LIMIT {
        let actor = s.read_position().read_side();
        let x = encode(&s, false);
        history.push((x, dot(&x, w).tanh()));
        while !s.complete().unwrap() && s.read_position().read_side() == actor {
            s = choose(&s, w, &mut rng, noise).1;
        }
    }
    let result = if s.complete().unwrap() {
        sign(s.read_position().read_winner()) as i32
    } else {
        0
    };
    // Global Green perspective. Each record is one full turn, never one
    // command, since consecutive commands frequently belong to the same side.
    let mut target = result as f64;
    let mut grad = [0.; 27];
    let mut mse = 0.;
    for (x, v) in history.iter().rev() {
        let err = target - v;
        mse += err * err;
        for j in 0..27 {
            grad[j] += err * (1. - v * v) * x[j];
        }
        target = GAMMA * ((1. - LAMBDA) * v + LAMBDA * target);
    }
    Episode {
        grad,
        turns: history.len(),
        orders: s.read_revision(),
        result,
        mse,
    }
}
fn fingerprint() -> String {
    format!("{:x}", Sha256::digest(include_bytes!("../machine.json")))
}
fn save(path: &Path, v: &Value) {
    let tmp = path.with_extension("tmp");
    fs::write(&tmp, serde_json::to_vec_pretty(v).unwrap()).unwrap();
    fs::rename(tmp, path).unwrap();
}
fn train(dir: &Path, batches: usize, workers: usize, resume: Option<&String>) {
    assert!(batches > 0 && (1..=BATCH).contains(&workers));
    fs::create_dir_all(dir).unwrap();
    let initial = starts();
    let mut w = [0.; 27];
    let mut m = w;
    let mut v = w;
    let mut turns: usize = 0;
    let mut orders: i64 = 0;
    let mut outcomes = [0usize; 3];
    let mut log: Vec<Value> = Vec::new();
    let mut offset = 0.;
    if let Some(file) = resume {
        let data: Value = serde_json::from_slice(&fs::read(file).unwrap()).unwrap();
        assert_eq!(data["machine_sha256"], fingerprint());
        assert_eq!(data["seed"], SEED);
        assert_eq!(data["batch_size"], BATCH);
        w = serde_json::from_value(data["w"].clone()).unwrap();
        m = serde_json::from_value(data["m"].clone()).unwrap();
        v = serde_json::from_value(data["v"].clone()).unwrap();
        outcomes = serde_json::from_value(data["outcomes"].clone()).unwrap();
        log = serde_json::from_value(data["history"].clone()).unwrap();
        assert!(batches > log.len(), "Specify a larger total batch count");
        let last = log.last().unwrap();
        turns = last["turns"].as_u64().unwrap() as usize;
        orders = last["orders"].as_i64().unwrap();
        offset = last["seconds"].as_f64().unwrap();
    }
    let start = Instant::now();
    for b in log.len() + 1..=batches {
        let episodes = std::thread::scope(|scope| {
            let weights = &w;
            let states = &initial;
            let handles = (0..workers)
                .map(|i| {
                    scope.spawn(move || {
                        let base = (b - 1) * BATCH;
                        (base + i * BATCH / workers..base + (i + 1) * BATCH / workers)
                            .map(|id| episode(states, id, weights))
                            .collect::<Vec<_>>()
                    })
                })
                .collect::<Vec<_>>();
            handles
                .into_iter()
                .flat_map(|h| h.join().unwrap())
                .collect::<Vec<_>>()
        });
        let n = episodes.iter().map(|e| e.turns).sum::<usize>();
        let mut grad = [0.; 27];
        let mut mse = 0.;
        let mut decided = 0;
        for e in episodes {
            mse += e.mse;
            for j in 0..27 {
                grad[j] += e.grad[j];
            }
            orders += e.orders;
            outcomes[(e.result + 1) as usize] += 1;
            if e.result != 0 {
                decided += 1;
            }
        }
        turns += n;
        for j in 0..27 {
            let g = grad[j] / (n as f64);
            m[j] = 0.9 * m[j] + 0.1 * g;
            v[j] = 0.99 * v[j] + 0.01 * g * g;
            let eta = 0.012 / (1. + b as f64 / 50.).sqrt();
            w[j] += eta * m[j]
                / (1. - 0.9f64.powi(b as i32))
                / ((v[j] / (1. - 0.99f64.powi(b as i32))).sqrt() + 1e-7);
            assert!(w[j].is_finite());
        }
        let row = json!({"batch":b,"games":b*BATCH,"turns":turns,"orders":orders,"decided_in_batch":decided,
            "td_mse":mse/(n as f64),"seconds":offset+start.elapsed().as_secs_f64()});
        log.push(row.clone());
        if b == 1 || b % 10 == 0 || b == batches {
            println!("{row}");
            let weights: serde_json::Map<String, Value> = KEYS
                .iter()
                .zip(w)
                .map(|(&k, x)| (k.to_owned(), json!(x)))
                .collect();
            let checkpoint = json!({"machine_sha256":fingerprint(),"method":"TD(lambda) self-play","init":"zero","seed":SEED,"gamma":GAMMA,
                "lambda":LAMBDA,"games":b*BATCH,"turns":turns,"orders":orders,"turn_limit":LIMIT,
                "green":outcomes[2],"blue":outcomes[0],"limit":outcomes[1],"weights":weights});
            save(&dir.join("model.json"), &checkpoint);
            save(&dir.join("history.json"), &json!(log));
            save(
                &dir.join("training-state.json"),
                &json!({
                    "machine_sha256": fingerprint(), "seed":SEED, "batch_size":BATCH,
                    "w":w,"m":m,"v":v,"history":log,"outcomes":outcomes
                }),
            );
            if b % 50 == 0 {
                save(&dir.join(format!("checkpoint-{b}.json")), &checkpoint);
            }
        }
    }
}

fn weights(path: &str) -> Vector {
    let model: Value = serde_json::from_slice(&fs::read(path).unwrap()).unwrap();
    assert_eq!(model["machine_sha256"], fingerprint());
    std::array::from_fn(|i| model["weights"][KEYS[i]].as_f64().unwrap())
}

fn duel(start: State, w: &Vector, request: &Value) -> Value {
    let mut s = start;
    let side = request["side"].as_str().unwrap();
    let mut rng = Rng(request["seed"].as_u64().unwrap());
    let opposite = request
        .get("opponent")
        .map(|values| std::array::from_fn(|i| values[i].as_f64().unwrap()));
    let mut orders = Vec::new();
    while !s.complete().unwrap() && s.read_position().read_turn() <= LIMIT {
        let (order, next) = if s.read_position().read_side() == side {
            choose(&s, w, &mut rng, 0.)
        } else if let Some(ref other) = opposite {
            choose(&s, other, &mut rng, 0.)
        } else {
            let order = rng.pick(&s.render_view().unwrap().legal);
            (order, play(&s, order))
        };
        orders.push(order);
        s = next;
    }
    json!({"orders":orders,"final":s.to_json()})
}

fn main() {
    let a = env::args().collect::<Vec<_>>();
    match a.get(1).map(String::as_str) {
        Some("train") => train(
            Path::new(&a[2]),
            a[3].parse().unwrap(),
            a[4].parse().unwrap(),
            a.get(5),
        ),
        Some("inspect") | Some("play") | Some("duel") => {
            let w = if a[1] != "inspect" {
                Some(weights(&a[2]))
            } else {
                None
            };
            let mut stdout = io::stdout().lock();
            for line in io::stdin().lock().lines() {
                let mut value: Value = serde_json::from_str(&line.unwrap()).unwrap();
                // The generated Gruntz layout comes from canonical Machine JSON.
                // Accept externally authored snapshots with another key order.
                value.sort_all_objects();
                let input = if a[1] == "duel" {
                    &value["state"]
                } else {
                    &value
                };
                let s = State::from_json(input)
                    .expect("expected a Gruntz state in machine field order");
                let reply = if a[1] == "duel" {
                    duel(s, w.as_ref().unwrap(), &value)
                } else if let Some(ref weights) = w {
                    assert!(!s.complete().unwrap());
                    let (order, t) = choose(&s, weights, &mut Rng(0), 0.);
                    json!({"order":order,"state":t.to_json()})
                } else {
                    json!({"x":encode(&s,false),"project":encode(&s,true),"keys":KEYS,"legal":s.render_view().unwrap().legal})
                };
                writeln!(stdout, "{reply}").unwrap();
            }
        }
        _ => panic!(
            "train DIR TOTAL_BATCHES WORKERS [TRAINING_STATE] | inspect | play MODEL | duel MODEL"
        ),
    }
}
