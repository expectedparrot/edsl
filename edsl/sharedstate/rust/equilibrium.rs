// Compiled alongside the simulation. The embedded specification is validated
// before code generation. Simulated outcomes still need runtime checks.
mod equilibrium {
    use super::*;
    pub(super) type Values = serde_json::Map<String, V>;

    pub(super) fn number(x: &V) -> R<f64> {
        x.as_f64()
            .filter(|x| x.is_finite())
            .ok_or_else(|| "Expected finite numeric observations".into())
    }
    pub(super) fn vector(v: &V) -> R<Vec<f64>> {
        match v.as_array() {
            Some(xs) => xs.iter().map(number).collect(),
            None => Ok(vec![number(v)?]),
        }
    }
    fn product(axes: &V, mut visit: impl FnMut(&Values) -> R<()>) -> R<()> {
        let map = axes.as_object().unwrap();
        let mut indexes = vec![0; map.len()];
        loop {
            let cell = map
                .iter()
                .zip(&indexes)
                .map(|((k, v), &i)| (k.clone(), v[i].clone()))
                .collect();
            visit(&cell)?;
            let mut carry = true;
            for (i, v) in indexes.iter_mut().zip(map.values()).rev() {
                *i += 1;
                if *i < v.as_array().unwrap().len() {
                    carry = false;
                    break;
                }
                *i = 0;
            }
            if carry {
                return Ok(());
            }
        }
    }

    // Read only the requested final column. In particular, candidate trials
    // never export complete histories or repeat large parameter vectors.
    pub(super) fn column(t: &Tables, key: &str) -> R<Vec<V>> {
        if let Some(cols) = &t.native {
            let j = Native::NAMES
                .iter()
                .position(|&k| k == key)
                .ok_or_else(|| format!("Unknown output {key}"))?;
            let table = Table {
                rows: &t.runs,
                native: Some(cols),
                finals: true,
                columns: false,
            };
            let index = t.runs[0].as_object().unwrap().len() - 1 + j;
            (0..t.runs.len())
                .map(|i| serde_json::to_value(Cell(&table, i, index)).map_err(|e| e.to_string()))
                .collect()
        } else {
            Ok(t.runs.iter().map(|row| row[key].clone()).collect())
        }
    }

    fn estimate(b: &V, t: &Tables, size: usize) -> R<Vec<f64>> {
        let name = b["observation"].as_str().unwrap();
        let data = column(t, name)?;
        let mut sums = vec![0.; size];
        if let Some(points) = b["points"].as_u64() {
            let width = points as usize;
            let step = number(&b["step"])?;
            let knots: Vec<_> = (0..width).map(|k| k as f64 * step).collect();
            let groups = b["group"].as_str().map(|key| column(t, key)).transpose()?;
            let mut counts = vec![0usize; size / width];
            for (i, row) in data.iter().enumerate() {
                let xs = vector(row)?;
                let labels = match &groups {
                    Some(g) => vector(&g[i])?,
                    None => vec![0.; xs.len()],
                };
                if labels.len() != xs.len() {
                    return Err(format!("Misaligned group labels for {name}"));
                }
                for (x, g) in xs.into_iter().zip(labels) {
                    if g < 0. || g.fract() != 0. || g as usize >= counts.len() {
                        return Err(format!("Invalid group for {name}"));
                    }
                    let group = g as usize;
                    counts[group] += 1;
                    // Increment the first knot strictly above the observation.
                    let k = knots.partition_point(|&cut| cut <= x);
                    if k < width {
                        sums[group * width + k] += 1.;
                    }
                }
            }
            for (row, n) in sums.chunks_mut(width).zip(counts) {
                if n == 0 {
                    return Err(format!("Empty group for {name}"));
                }
                let mut total = 0.;
                for x in row {
                    total += *x;
                    *x = total / n as f64;
                }
            }
        } else {
            for row in data {
                let xs = vector(&row)?;
                if xs.len() != size {
                    return Err(format!("Wrong observation size for {name}"));
                }
                for (x, v) in sums.iter_mut().zip(xs) {
                    *x += v / REPETITIONS as f64;
                }
            }
        }
        Ok(sums)
    }

    fn integrate(b: &V, profile: &mut Values) -> R<()> {
        if let Some(key) = b["integral"].as_str() {
            let xs = vector(&profile[b["parameter"].as_str().unwrap()])?;
            let width = b["points"].as_u64().unwrap() as usize;
            let step = number(&b["step"])?;
            let mut area = vec![0.; xs.len()];
            for i in 1..xs.len() {
                if i % width != 0 {
                    area[i] = area[i - 1] + step * (xs[i - 1] + xs[i]) * 0.5;
                }
            }
            if area.iter().any(|v| !v.is_finite()) {
                return Err("CDF integral overflow".into());
            }
            profile.insert(key.into(), json!(area));
        }
        Ok(())
    }

    fn member(role: &V) -> Option<usize> {
        role["member"].as_u64().map(|i| i as usize)
    }
    fn payoff(t: &Tables, role: &V) -> R<Vec<f64>> {
        column(t, role["payoff"].as_str().unwrap())?
            .iter()
            .map(|v| {
                number(match member(role) {
                    Some(i) => &v[i],
                    None => v,
                })
            })
            .collect()
    }

    fn policy(profile: &Values, role: &V) -> Values {
        role["choices"]
            .as_object()
            .unwrap()
            .keys()
            .map(|k| {
                let v = &profile[k];
                (
                    k.clone(),
                    match member(role) {
                        Some(i) => v[i].clone(),
                        None => v.clone(),
                    },
                )
            })
            .collect()
    }

    fn apply(profile: &mut Values, role: &V, action: &Values) {
        for (k, v) in action {
            if let Some(i) = member(role) {
                profile[k][i] = v.clone();
            } else {
                profile.insert(k.clone(), v.clone());
            }
        }
    }

    #[derive(Default)]
    struct Output {
        solutions: Vec<V>,
        iterations: Vec<V>,
        responses: Vec<V>,
        evaluations: usize,
    }

    pub(super) struct Solver {
        defaults: Values,
        roles: Vec<V>,
        report: Vec<String>,
        updates: Vec<V>,
        workers: Option<usize>,
        until: bool,
        limit: u64,
        tolerance: f64,
        residual_tolerance: f64,
        out: Output,
    }
    impl Solver {
        pub(super) fn new(spec: &V, workers: Option<usize>) -> R<Self> {
            let stop = &spec["convergence"];
            Ok(Solver {
                defaults: design()["parameters"].as_object().unwrap().clone(),
                report: serde_json::from_value(spec["report"].clone())
                    .map_err(|e| e.to_string())?,
                roles: spec["strategies"].as_array().unwrap().clone(),
                updates: spec["updates"].as_array().unwrap().clone(),
                workers,
                until: spec["until"] == true,
                limit: stop["max_iterations"].as_u64().unwrap(),
                tolerance: number(&stop["tolerance"])?,
                residual_tolerance: number(&stop["residual_tolerance"])?,
                out: Output::default(),
            })
        }
        pub(super) fn trials(&self) -> usize {
            self.out.evaluations
        }
        pub(super) fn sample(&mut self, env: &Values, seed: u64) -> R<Tables> {
            self.out.iterations.clear();
            self.out.responses.clear();
            self.solve_cell(env, seed, true)
        }

        fn evaluate(&mut self, params: &Values, seed: u64) -> R<Tables> {
            let mut opts = options(seed, self.workers, false)?;
            opts.parameters = params.clone();
            let t = if SOLVER_TYPED {
                specialized(&opts)
                    .ok_or("Typed evaluation failed; no scheduler fallback in this solve")?
            } else {
                simulate(&opts)?
            };
            if t.runs.len() != REPETITIONS
                || t.runs
                    .iter()
                    .any(|r| r["rejections"] != 0 || (self.until && r["stop_reason"] != "until"))
            {
                return Err("A trial rejected a command or missed its stopping condition".into());
            }
            self.out.evaluations += REPETITIONS;
            Ok(t)
        }

        fn solve_cell(&mut self, env: &Values, start: u64, nested: bool) -> R<Tables> {
            let cell = self.out.solutions.len();
            let begin = self.out.evaluations;
            let mut profile = self.defaults.clone();
            profile.extend(env.clone());
            if self.updates.is_empty() && self.roles.is_empty() {
                return self.evaluate(&profile, start);
            }
            for b in &self.updates {
                integrate(b, &mut profile)?;
            }
            let mut seen = std::collections::HashSet::new();
            let mut train_reason = "";
            let mut train_regret = 0.;
            let mut train_residual = 0.;
            let mut step = 0;
            loop {
                let validation = !train_reason.is_empty();
                let phase = if validation { "validation" } else { "training" };
                let seed = if validation {
                    start + REPETITIONS as u64
                } else {
                    step += 1;
                    start
                };
                let repeated =
                    !validation && !seen.insert(serde_json::to_string(&profile).unwrap());
                let base = self.evaluate(&profile, seed)?;
                let mut next = profile.clone();
                let mut residual = 0f64;
                let mut errors = Values::new();
                for b in &self.updates {
                    let k = b["parameter"].as_str().unwrap();
                    let old = vector(&profile[k])?;
                    let observed = estimate(b, &base, old.len())?;
                    let mut new = Vec::new();
                    let mut gap = 0f64;
                    for (x, y) in old.into_iter().zip(observed) {
                        gap = gap.max((x - y).abs());
                        new.push(x + number(&b["rate"])? * (y - x));
                    }
                    if !gap.is_finite() {
                        return Err("Nonfinite fixed-point residual".into());
                    }
                    errors.insert(k.into(), json!(gap));
                    residual = residual.max(gap);
                    next.insert(
                        k.into(),
                        if profile[k].is_array() {
                            json!(new)
                        } else {
                            json!(new[0])
                        },
                    );
                    integrate(b, &mut next)?;
                }
                // Freeze updates during deviations. If updates are still moving,
                // re-estimate them before paying for a full response search.
                let settled = residual <= self.residual_tolerance;
                let check = !self.roles.is_empty()
                    && (settled || validation || step == self.limit || repeated);
                let mut regret = 0f64;
                let mut change = None;
                let mut policies = Values::new();
                let mut payoffs = Values::new();
                for index in 0..self.roles.len() {
                    let role = self.roles[index].clone();
                    let who = role["name"].as_str().unwrap();
                    let incumbent = policy(&profile, &role);
                    policies.insert(who.into(), json!(incumbent));
                    let pay = payoff(&base, &role)?;
                    let avg = pay.iter().sum::<f64>() / REPETITIONS as f64;
                    if !avg.is_finite() {
                        return Err("Nonfinite payoff mean".into());
                    }
                    payoffs.insert(who.into(), json!(avg));
                    if !check {
                        continue;
                    }
                    product(&role["choices"], |action| {
                        let mut candidate = profile.clone();
                        apply(&mut candidate, &role, action);
                        let trial = if action == &incumbent {
                            pay.clone()
                        } else {
                            payoff(&self.evaluate(&candidate, seed)?, &role)?
                        };
                        let (mut gain, mut ss) = (0., 0.);
                        for (i, (x, y)) in trial.iter().zip(&pay).enumerate() {
                            let d = x - y;
                            let offset = d - gain;
                            gain += offset / (i + 1) as f64;
                            ss += offset * (d - gain);
                        }
                        if !gain.is_finite() || !ss.is_finite() {
                            return Err("Nonfinite payoff difference".into());
                        }
                        let se = (REPETITIONS > 1)
                            .then(|| (ss / (REPETITIONS - 1) as f64 / REPETITIONS as f64).sqrt());
                        self.out.responses.push(
                            json!({"cell":cell,"phase":phase,"iteration":step,"role":who,
                            "strategy":action,"gain":gain,"se":se,"incumbent":action==&incumbent}),
                        );
                        if gain > regret {
                            regret = gain;
                            change = Some((index, action.clone()));
                        }
                        Ok(())
                    })?;
                }
                let passed = settled && regret <= self.tolerance;
                // An outer estimator owns the holdout. Never let its seeds
                // influence the training objective or accept an unfinished solve.
                if nested {
                    if passed {
                        return Ok(base);
                    }
                    if repeated || step == self.limit {
                        return Err(format!("Inner equilibrium failed at {env:?} after {step} iterations (residual {residual}, regret {regret})"));
                    }
                }
                self.out.iterations.push(
                    json!({"cell":cell,"phase":phase,"iteration":step,"seed":seed,
                  "policies":policies,"payoffs":payoffs,"residuals":errors,"residual":residual,
                  "regret":check.then_some(regret)}),
                );
                if validation {
                    let converged = train_reason == "converged" && passed;
                    let status = if train_reason == "converged" && !passed {
                        "validation_failed"
                    } else {
                        train_reason
                    };
                    let mut report = Values::new();
                    for key in &self.report {
                        report.insert(key.clone(), V::Array(column(&base, key)?));
                    }
                    self.out.solutions.push(
                        json!({"cell":cell,"environment":env,"report":report,"parameters":profile,
                        "status":status,"converged":converged,"iterations":step,
                        "train_regret":check.then_some(train_regret),"train_residual":train_residual,
                        "regret":check.then_some(regret),"residual":residual,"payoffs":payoffs,
                        "trials":self.out.evaluations-begin}),
                    );
                    return Ok(base);
                }
                if passed || repeated || step == self.limit {
                    train_reason = if passed {
                        "converged"
                    } else if repeated {
                        "cycle"
                    } else {
                        "max_iterations"
                    };
                    train_regret = regret;
                    train_residual = residual;
                } else if !settled {
                    profile = next;
                } else {
                    let (index, action) = change.unwrap();
                    apply(&mut profile, &self.roles[index], &action);
                }
            }
        }
    }
    pub(super) fn solve(workers: Option<usize>) -> R<()> {
        let spec: V = serde_json::from_str(SOLVER_SPEC).map_err(|e| e.to_string())?;
        let mut s = Solver::new(&spec, workers)?;
        product(&spec["axes"], |env| {
            s.solve_cell(env, SEED, false).map(drop)
        })?;
        serde_json::to_writer(
            io::stdout().lock(),
            &json!({"solutions":s.out.solutions,
            "iterations":s.out.iterations,"responses":s.out.responses}),
        )
        .map_err(|e| e.to_string())
    }
}

fn solver_workers() -> R<Option<usize>> {
    let mut args = std::env::args().skip(1);
    let workers = match args.next().as_deref() {
        None => None,
        Some("--workers") => Some(
            args.next()
                .ok_or("Missing worker count")?
                .parse()
                .map_err(|_| "Invalid worker count")?,
        ),
        _ => return Err("Expected --workers N".into()),
    };
    if args.next().is_some() {
        return Err("Unexpected argument".into());
    }
    Ok(workers)
}
