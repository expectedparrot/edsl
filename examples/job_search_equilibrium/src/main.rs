//! The market is an EDSL executable. This driver estimates the distribution
//! of competing match surpluses and tests the frozen worker policy on unseen seeds.
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdout, Command, Stdio};
use std::time::Instant;
const ROWS: usize = 10;
const COLS: usize = 81;
const STEP: f64 = 0.0625;
const TRAIN: usize = 2048;
const TEST: usize = 4096;
const TRAIN_SEED: usize = 100_000;
const TEST_SEED: usize = 1_200_000;

#[derive(Deserialize)]
struct Bid {
    worker: usize,
    job: usize,
    chance: f64,
    output: f64,
    wage: f64,
    margin: f64,
}
#[derive(Deserialize)]
struct Market {
    seed: usize,
    stop_reason: String,
    rejections: usize,
    bids: Vec<Bid>,
    sizes: Vec<usize>,
    tasks: Vec<Vec<f64>>,
    hires: Vec<i32>,
    fees: Vec<f64>,
    reserves: Vec<f64>,
    declines: Vec<usize>,
    #[serde(rename = "param.price")]
    price: f64,
}
#[derive(Deserialize)]
struct Tables {
    runs: Vec<Market>,
}
struct Engine {
    offer_target: bool,
    child: Child,
    out: BufReader<ChildStdout>,
    batch: usize,
}
impl Engine {
    fn open(batch: usize, offer_target: bool) -> Self {
        let mut child = Command::new("./market")
            .args(["--worker", "--require-typed"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let out = BufReader::new(child.stdout.take().unwrap());
        Self {
            offer_target,
            child,
            out,
            batch,
        }
    }
    fn run(
        &mut self,
        cdf: &[f64],
        start: usize,
        count: usize,
        probe: i32,
        extra: i32,
        shift: f64,
    ) -> Stats {
        let mut stats = Stats::new(self.offer_target);
        assert_eq!(count % self.batch, 0);
        let mut areas = vec![0.; cdf.len()];
        for i in 1..cdf.len() {
            if i % COLS != 0 {
                areas[i] = areas[i - 1] + STEP * (cdf[i - 1] + cdf[i]) * 0.5;
            }
        }
        for seed in (start..start + count).step_by(self.batch) {
            let req = json!({"seed":seed,"parameters":{"cdf":cdf,"areas":areas,"probe":probe,"extra":extra,"shift":shift}});
            writeln!(self.child.stdin.as_mut().unwrap(), "{req}").unwrap();
            let mut line = String::new();
            self.out.read_line(&mut line).unwrap();
            let tables: Tables = serde_json::from_str(&line)
                .unwrap_or_else(|e| panic!("{e}: {}", &line[..line.len().min(160)]));
            assert_eq!(tables.runs.len(), self.batch);
            for (i, r) in tables.runs.iter().enumerate() {
                assert_eq!(r.seed, seed + i);
                stats.observe(r, cdf, probe, shift);
            }
        }
        stats
    }
}
impl Drop for Engine {
    fn drop(&mut self) {
        drop(self.child.stdin.take());
        let _ = self.child.wait();
    }
}

#[derive(Default, Serialize)]
struct Calibration {
    n: usize,
    predicted: f64,
    first: usize,
    offered: usize,
    hired: usize,
}
struct Stats {
    offer_target: bool,
    counts: [usize; ROWS],
    wins: Vec<f64>,
    cal: [Calibration; 10],
    applications: usize,
    hires: usize,
    offers: usize,
    first: usize,
    rivals: usize,
    views: usize,
    searchers: usize,
    output: f64,
    pay: f64,
    cost: f64,
    forecast: f64,
    brier: f64,
    probe: Vec<(usize, f64)>,
}
fn bin(task: &[f64]) -> usize {
    (((task.iter().sum::<f64>() * 0.5 - 0.625) * 8.).floor() as usize).min(ROWS - 1)
}
fn forecast(cdf: &[f64], g: usize, margin: f64) -> f64 {
    let x = (margin / STEP).min((COLS - 1) as f64);
    let i = (x.floor() as usize).min(COLS - 2);
    let a = cdf[g * COLS + i];
    a + (x - i as f64) * (cdf[g * COLS + i + 1] - a)
}
impl Stats {
    fn new(offer_target: bool) -> Self {
        Self {
            offer_target,
            counts: [0; ROWS],
            wins: vec![0.; ROWS * COLS],
            cal: Default::default(),
            applications: 0,
            hires: 0,
            offers: 0,
            first: 0,
            rivals: 0,
            views: 0,
            searchers: 0,
            output: 0.,
            pay: 0.,
            cost: 0.,
            forecast: 0.,
            brier: 0.,
            probe: vec![],
        }
    }
    fn observe(&mut self, r: &Market, cdf: &[f64], probe: i32, shift: f64) {
        assert!(r.stop_reason == "until" && r.rejections == 0);
        let n = r.sizes.len();
        let mut pools = vec![vec![]; r.tasks.len()];
        let mut net = -r.price * r.sizes[0] as f64;
        for &s in &r.sizes {
            self.searchers += usize::from(s > 0);
            self.views += s;
            self.cost += s as f64 * r.price;
        }
        for b in &r.bids {
            pools[b.job].push(b);
            self.cost += r.fees[b.worker];
            if b.worker == 0 {
                net -= r.fees[0];
            }
        }
        let mut matched = vec![false; n];
        for (j, bids) in pools.iter_mut().enumerate() {
            let g = bin(&r.tasks[j]);
            self.counts[g] += 1;
            bids.sort_by(|a, b| b.margin.total_cmp(&a.margin).then(a.worker.cmp(&b.worker)));
            // Fit to the other 99 workers: worker zero is held out of entry
            // throughout training. A vacant job has no competing threshold.
            let d = r.declines[j];
            let rank = if self.offer_target { d } else { 0 };
            let threshold = bids
                .get(rank)
                .map_or(-1., |b| b.output - r.reserves[b.worker]);
            for l in 0..COLS {
                if (l as f64) * STEP > threshold {
                    self.wins[g * COLS + l] += 1.;
                }
            }
            assert!(d <= bids.len());
            assert_eq!(r.hires[j], bids.get(d).map_or(-1, |b| b.worker as i32));
            for (rank, b) in bids.iter().enumerate() {
                let p = b.chance;
                let declared = (b.output - r.reserves[b.worker])
                    * (if b.worker as i32 == probe {
                        1. + shift
                    } else {
                        1.
                    });
                assert!((p - forecast(cdf, g, declared)).abs() < 1e-9);
                let first = usize::from(rank == 0);
                let offered = usize::from(rank <= d);
                let hired = usize::from(rank == d);
                self.applications += 1;
                self.rivals += bids.len() - 1;
                self.first += first;
                self.offers += offered;
                self.hires += hired;
                self.forecast += p;
                let success = if self.offer_target { offered } else { first };
                self.brier += (p - success as f64).powi(2);
                let cell = &mut self.cal[((p * 10.) as usize).min(9)];
                cell.n += 1;
                cell.predicted += p;
                cell.first += first;
                cell.offered += offered;
                cell.hired += hired;
                if hired == 1 {
                    assert!(!matched[b.worker]);
                    matched[b.worker] = true;
                    self.output += b.output;
                    self.pay += b.wage;
                    if b.worker == 0 {
                        net += b.wage - r.reserves[0];
                    }
                }
            }
        }
        self.probe.push((r.sizes[0], net));
    }
    fn response(&self) -> Vec<f64> {
        self.wins
            .iter()
            .enumerate()
            .map(|(i, x)| {
                let n = self.counts[i / COLS];
                assert!(n > 0);
                x / n as f64
            })
            .collect()
    }
    fn rmse(&self, cdf: &[f64]) -> f64 {
        let n = self.counts.iter().sum::<usize>() as f64;
        (self
            .response()
            .iter()
            .zip(cdf)
            .enumerate()
            .map(|(i, (a, b))| self.counts[i / COLS] as f64 * (a - b).powi(2))
            .sum::<f64>()
            / (n * COLS as f64))
            .sqrt()
    }
    fn summary(&self, cdf: &[f64]) -> Value {
        let n = self.probe.len() as f64;
        let a = self.applications as f64;
        let ece = self
            .cal
            .iter()
            .map(|v| {
                (v.predicted
                    - (if self.offer_target {
                        v.offered
                    } else {
                        v.first
                    }) as f64)
                    .abs()
            })
            .sum::<f64>()
            / a;
        json!({"markets":n,"searchers":self.searchers as f64/n,"views":self.views as f64/n,
       "bids":a/n,"hires":self.hires as f64/n,"output":self.output/n,"labor_earnings":(self.pay-self.cost)/n,
       "wages":self.pay/n,"costs":self.cost/n,"mean_rivals":self.rivals as f64/a,
       "predicted":self.forecast/a,"first":self.first as f64/a,"offered":self.offers as f64/a,
       "hired":self.hires as f64/a,"brier":self.brier/a,"calibration_error":ece,
       "response_rmse":self.rmse(cdf),"job_counts":self.counts})
    }
}
fn save(path: &str, value: &Value) {
    fs::write(path, serde_json::to_string_pretty(value).unwrap()).unwrap()
}

fn solve(target: &str) {
    let plan: Value = serde_json::from_str(&fs::read_to_string("plan.json").unwrap()).unwrap();
    let initial: Vec<f64> = serde_json::from_value(plan["parameters"]["cdf"].clone()).unwrap();
    assert_eq!(initial.len(), ROWS * COLS);
    let mut engine = Engine::open(
        plan["repetitions"].as_u64().unwrap() as usize,
        target == "offer",
    );
    let start = Instant::now();
    let mut cdf = initial.clone();
    let mut trace = vec![];
    let mut stable = 0;
    for step in 0..50 {
        let s = engine.run(&cdf, TRAIN_SEED, TRAIN, 0, -20, 0.);
        assert!(s.probe.iter().all(|(size, _)| *size == 0));
        let response = s.response();
        let err = s.rmse(&cdf);
        let summary = s.summary(&cdf);
        println!(
            "{step:02} residual {err:.5} bids {:.1} predicted {:.4} first {:.4} time {:.2}s",
            summary["bids"].as_f64().unwrap(),
            s.forecast / s.applications as f64,
            s.first as f64 / s.applications as f64,
            start.elapsed().as_secs_f64()
        );
        trace.push(summary);
        stable = if err < 0.005 { stable + 1 } else { 0 };
        save(
            &format!("{target}_training.json"),
            &json!({"trace":trace,"cdf":cdf}),
        );
        if stable >= 3 || step == 49 {
            break;
        }
        // Tiny continuous component keeps margins strictly increasing in
        // surplus even in parts of the distribution with no observed bids.
        for (i, (p, y)) in cdf.iter_mut().zip(response).enumerate() {
            let smooth = 0.9999 * y + 0.0001 * ((i % COLS + 1) as f64 / COLS as f64);
            *p += 0.22 * (smooth - *p);
        }
    }
    let before = engine.run(&initial, TEST_SEED, TEST, -1, 0, 0.);
    let after = engine.run(&cdf, TEST_SEED, TEST, -1, 0, 0.);
    let mut probes = vec![];
    for (label, extra, shift) in [
        ("one_more", 1, 0.),
        ("one_less", -1, 0.),
        ("lower_wage", 0, 0.05),
        ("higher_wage", 0, -0.05),
    ] {
        let other = engine.run(&cdf, TEST_SEED, TEST, 0, extra, shift);
        let mut deltas = vec![];
        for ((s, x), (_, y)) in after.probe.iter().zip(other.probe.iter()) {
            if (extra == 1 && *s < 20) || (extra != 1 && *s > 0) {
                deltas.push(y - x);
            }
        }
        let n = deltas.len() as f64;
        let mean = deltas.iter().sum::<f64>() / n;
        let se = (deltas.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / (n * (n - 1.))).sqrt();
        probes.push(json!({"change":label,"n":n,"mean":mean,"se":se}));
    }
    let report = json!({"target":target,"train_seed":TRAIN_SEED,"test_seed":TEST_SEED,"converged":stable>=3,
   "iterations":trace.len(),"markets":trace.len()*TRAIN+6*TEST,
   "seconds":start.elapsed().as_secs_f64(),"before":before.summary(&initial),"after":after.summary(&cdf),
   "calibration":after.cal,"probes":probes});
    save(&format!("{target}_report.json"), &report);
    println!("{report:#}");
}

fn main() {
    for target in ["first", "offer"] {
        println!("Fitting {target}");
        solve(target);
    }
}
