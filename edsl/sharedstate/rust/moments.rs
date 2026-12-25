// Small dense moment systems. Models and all trial execution stay in the
// ordinary compiled simulation or equilibrium solver.
mod moments {
    use super::equilibrium::{column, number, vector, Solver, Values};
    use super::*;
    type Matrix = Vec<Vec<f64>>;
    fn transpose(a: &Matrix) -> Matrix {
        (0..a[0].len())
            .map(|j| a.iter().map(|row| row[j]).collect())
            .collect()
    }
    fn dot(a: &[f64], b: &[f64]) -> f64 {
        a.iter().zip(b).map(|(x, y)| x * y).sum()
    }
    fn mul(a: &Matrix, b: &Matrix) -> Matrix {
        let bt = transpose(b);
        a.iter()
            .map(|row| bt.iter().map(|col| dot(row, col)).collect())
            .collect()
    }
    fn identity(n: usize) -> Matrix {
        let mut a = vec![vec![0.; n]; n];
        for i in 0..n {
            a[i][i] = 1.;
        }
        a
    }
    fn finite_matrix(a: &Matrix) -> bool {
        a.iter().flatten().all(|v| v.is_finite())
    }

    // Diagonally equilibrated Cholesky. Reject numerically singular systems
    // instead of implicitly changing the user's weighting or parameter set.
    fn inverse(a: &Matrix) -> Option<Matrix> {
        let n = a.len();
        let d: Vec<_> = (0..n).map(|i| a[i][i].sqrt()).collect();
        if d.iter().any(|x| !x.is_finite() || *x == 0.) {
            return None;
        }
        let mut l = vec![vec![0.; n]; n];
        for i in 0..n {
            for j in 0..=i {
                let r = a[i][j] / d[i] / d[j] - dot(&l[i][..j], &l[j][..j]);
                if !r.is_finite() || (i == j && r <= 1e-12) {
                    return None;
                }
                l[i][j] = if i == j { r.sqrt() } else { r / l[j][j] };
            }
        }
        let mut v = identity(n);
        for j in 0..n {
            for i in j..n {
                let sub: f64 = (j..i).map(|k| l[i][k] * v[k][j]).sum();
                v[i][j] = (v[i][j] - sub) / l[i][i];
            }
        }
        for row in &mut v {
            for (x, scale) in row.iter_mut().zip(&d) {
                *x /= scale;
            }
        }
        let result = mul(&transpose(&v), &v);
        finite_matrix(&result).then_some(result)
    }
    fn left_inverse(j: &Matrix, w: &Matrix) -> Option<Matrix> {
        let a = mul(&transpose(j), w);
        Some(mul(&inverse(&mul(&a, j))?, &a))
    }

    #[derive(Clone)]
    struct Sample {
        mean: Vec<f64>,
        covariance: Matrix,
        n: usize,
    }
    impl Sample {
        fn loss(&self, w: &Matrix) -> R<f64> {
            let q: f64 = w
                .iter()
                .zip(&self.mean)
                .map(|(row, x)| x * dot(row, &self.mean))
                .sum();
            if q.is_finite() {
                Ok(q.max(0.))
            } else {
                Err("Nonfinite GMM criterion".into())
            }
        }
    }

    struct Condition {
        output: String,
        instrument: Option<String>,
        index: Option<usize>,
        target: V,
    }
    impl Condition {
        fn read(spec: &V) -> Self {
            Self {
                output: spec["output"].as_str().unwrap().into(),
                instrument: spec["instrument"].as_str().map(String::from),
                index: spec["index"].as_u64().map(|i| i as usize),
                target: spec["target"].clone(),
            }
        }
        fn values(&self, t: &Tables) -> R<(usize, Vec<f64>)> {
            let out = column(t, &self.output)?;
            let z = self.instrument.as_ref().map(|k| column(t, k)).transpose()?;
            let mut values = Vec::new();
            let mut width = 0;
            for (i, v) in out.iter().enumerate() {
                let x = match self.index {
                    Some(k) => vec![number(&v[k])?],
                    None => vector(v)?,
                };
                if x.is_empty() || (i > 0 && x.len() != width) {
                    return Err(format!(
                        "Inconsistent observation count for {}",
                        self.output
                    ));
                }
                width = x.len();
                let aligned = |v: &V| -> R<Vec<f64>> {
                    if !v.is_array() {
                        return Ok(vec![number(v)?; width]);
                    }
                    if let Some(k) = self.index {
                        return Ok(vec![number(&v[k])?]);
                    }
                    if v.as_array().unwrap().len() != width {
                        return Err(format!(
                            "Misaligned target or instrument for {}",
                            self.output
                        ));
                    }
                    vector(v)
                };
                let y = aligned(&self.target)?;
                let instrument = match &z {
                    Some(z) => aligned(&z[i])?,
                    None => vec![1.; width],
                };
                for j in 0..width {
                    values.push((x[j] - y[j]) * instrument[j]);
                }
            }
            Ok((width, values))
        }
    }

    struct Fit {
        solver: Solver,
        names: Vec<String>,
        bounds: Vec<(f64, f64)>,
        conditions: Vec<Condition>,
        weights: Matrix,
        tolerance: f64,
        limit: u64,
        path: Vec<V>,
        evaluations: usize,
        width: Option<usize>,
    }
    impl Fit {
        fn parameters(&self, x: &[f64]) -> Values {
            self.names
                .iter()
                .cloned()
                .zip(x.iter().map(|v| json!(v)))
                .collect()
        }
        fn sample(&mut self, x: &[f64], seed: u64) -> R<Sample> {
            self.evaluations += 1;
            let t = self.solver.sample(&self.parameters(x), seed)?;
            let mut cols = Vec::new();
            for cond in &self.conditions {
                let (w, col) = cond.values(&t)?;
                if *self.width.get_or_insert(w) != w {
                    return Err("Moment columns must have the same observation count across parameters and repetitions".into());
                }
                cols.push(col);
            }
            let n = cols[0].len();
            let mut mean = Vec::new();
            for col in &mut cols {
                let avg = col.iter().sum::<f64>() / n as f64;
                if !avg.is_finite() {
                    return Err("Nonfinite moment".into());
                }
                mean.push(avg);
                for v in col {
                    *v -= avg;
                }
            }
            let covariance: Matrix = cols
                .iter()
                .map(|a| cols.iter().map(|b| dot(a, b) / n as f64).collect())
                .collect();
            if !finite_matrix(&covariance) {
                return Err("Moment covariance overflow".into());
            }
            Ok(Sample {
                mean,
                covariance,
                n,
            })
        }

        // Poll both sides of every coordinate. Secants supply a simultaneous
        // Gauss-Newton proposal, useful when parameters are highly correlated.
        // A poll can still improve the fit on nonsmooth simulation objectives.
        fn poll(&mut self, x: &[f64], base: &Sample, radius: f64) -> R<(Matrix, Vec<f64>, Sample)> {
            let mut j = Vec::new();
            let mut best = x.to_vec();
            let mut value = base.clone();
            for k in 0..x.len() {
                let (lo, hi) = self.bounds[k];
                let h = radius * (hi - lo);
                let low = (x[k] - h).max(lo);
                let high = (x[k] + h).min(hi);
                if high <= low {
                    return Err("Search interval below floating point resolution".into());
                }
                let mut sides = Vec::new();
                for a in [low, high] {
                    let mut y = x.to_vec();
                    y[k] = a;
                    let obs = if a == x[k] {
                        base.clone()
                    } else {
                        self.sample(&y, SEED)?
                    };
                    sides.push(obs.mean.clone());
                    if obs.loss(&self.weights)? < value.loss(&self.weights)? {
                        best = y;
                        value = obs;
                    }
                }
                j.push(
                    sides[1]
                        .iter()
                        .zip(&sides[0])
                        .map(|(a, b)| (a - b) / (high - low))
                        .collect(),
                );
            }
            let jac = transpose(&j);
            if !finite_matrix(&jac) {
                return Err("Nonfinite numerical derivatives".into());
            }
            Ok((jac, best, value))
        }
        fn optimize(&mut self, stage: usize, x: &mut Vec<f64>, base: &mut Sample) -> R<bool> {
            let mut radius = 0.125f64.max(self.tolerance);
            for iteration in 1..=self.limit {
                let (jac, mut best, mut value) = self.poll(x, base, radius)?;
                let mut joint = false;
                if let Some(b) = left_inverse(&jac, &self.weights) {
                    let mut y: Vec<_> = b
                        .iter()
                        .enumerate()
                        .map(|(k, row)| {
                            let (lo, hi) = self.bounds[k];
                            (x[k] - dot(row, &base.mean)).clamp(lo, hi)
                        })
                        .collect();
                    // In curved valleys the full linearized step can overshoot
                    // even though its direction reduces the criterion.
                    for _ in 0..12 {
                        if y == *x || !y.iter().all(|v| v.is_finite()) {
                            break;
                        }
                        let proposal = self.sample(&y, SEED)?;
                        if proposal.loss(&self.weights)? < value.loss(&self.weights)? {
                            best = y;
                            value = proposal;
                            joint = true;
                            break;
                        }
                        if self
                            .bounds
                            .iter()
                            .enumerate()
                            .all(|(k, (lo, hi))| (x[k] - y[k]).abs() <= self.tolerance * (hi - lo))
                        {
                            break;
                        }
                        for (v, origin) in y.iter_mut().zip(x.iter()) {
                            *v = origin + (*v - origin) * 0.5;
                        }
                    }
                }
                let moved = best != *x;
                *x = best;
                *base = value;
                let q = base.loss(&self.weights)?;
                self.path.push(json!({"stage":stage,"iteration":iteration,"radius":radius,
                    "parameters":self.parameters(x),"objective":q,"mean":base.mean,"evaluations":self.evaluations}));
                if q == 0. || (!moved && radius <= self.tolerance) {
                    return Ok(true);
                }
                if !moved || joint {
                    radius = (radius * 0.25).max(self.tolerance);
                }
            }
            Ok(false)
        }
    }

    pub(super) fn solve(workers: Option<usize>) -> R<()> {
        let spec: V = serde_json::from_str(SOLVER_SPEC).map_err(|e| e.to_string())?;
        let config = &spec["estimation"];
        let params = design()["parameters"].clone();
        let mut names = Vec::new();
        let mut bounds = Vec::new();
        let mut x = Vec::new();
        for (name, pair) in config["bounds"].as_object().unwrap() {
            names.push(name.clone());
            bounds.push((number(&pair[0])?, number(&pair[1])?));
            x.push(number(&params[name])?);
        }
        let conditions: Vec<_> = config["moments"]
            .as_array()
            .unwrap()
            .iter()
            .map(Condition::read)
            .collect();
        let weights = if config["weights"].is_null() {
            identity(conditions.len())
        } else {
            serde_json::from_value(config["weights"].clone()).map_err(|e| e.to_string())?
        };
        inverse(&weights).ok_or("Weights must be positive definite")?;
        let mut fit = Fit {
            solver: Solver::new(&spec, workers)?,
            names,
            bounds,
            conditions,
            weights,
            tolerance: number(&config["tolerance"])?,
            limit: config["max_iterations"].as_u64().unwrap(),
            path: Vec::new(),
            evaluations: 0,
            width: None,
        };
        let mut train = fit.sample(&x, SEED)?;
        let mut stages = Vec::new();
        let mut converged = false;
        for stage in 1..=if config["two_step"] == true { 2 } else { 1 } {
            if stage == 2 {
                let mut s = train.covariance.clone();
                for i in 0..s.len() {
                    s[i][i] += number(&config["ridge"])?;
                }
                fit.weights=inverse(&s).ok_or("Singular moment covariance. Check redundant moments or specify a positive ridge")?;
            }
            let initial = train.loss(&fit.weights)?;
            converged = fit.optimize(stage, &mut x, &mut train)?;
            stages.push(json!({"stage":stage,"initial_objective":initial,"objective":train.loss(&fit.weights)?,
                "parameters":fit.parameters(&x),"weights":fit.weights,"converged":converged}));
            if !converged {
                break;
            }
        }

        // Heteroskedasticity-robust sandwich for independent observation rows.
        let (jac, _, _) = fit.poll(&x, &train, 1e-5)?;
        let map = left_inverse(&jac, &fit.weights);
        let boundary: Vec<_> = fit
            .bounds
            .iter()
            .enumerate()
            .filter_map(|(k, (lo, hi))| {
                let eps = fit.tolerance * (hi - lo);
                (x[k] - lo <= eps || hi - x[k] <= eps).then(|| fit.names[k].clone())
            })
            .collect();
        let status = if !converged {
            "max_iterations"
        } else if map.is_none() {
            "rank_deficient"
        } else {
            "converged"
        };
        let mut se = V::Null;
        let mut covariance = V::Null;
        if let Some(b) = map {
            if converged && boundary.is_empty() && train.n > x.len() {
                let mut sandwich = mul(&mul(&b, &train.covariance), &transpose(&b));
                for v in sandwich.iter_mut().flatten() {
                    *v /= train.n as f64;
                }
                if !finite_matrix(&sandwich) {
                    return Err("Parameter covariance overflow".into());
                }
                se = json!(fit.parameters(
                    &(0..x.len())
                        .map(|k| sandwich[k][k].max(0.).sqrt())
                        .collect::<Vec<_>>()
                ));
                covariance = json!(sandwich);
            }
        }
        let validation_seed = SEED + REPETITIONS as u64;
        let validation = fit.sample(&x, validation_seed)?;
        let moments:Vec<_>=train.mean.iter().enumerate().map(|(i,v)|json!({"index":i,"output":config["moments"][i]["output"],
            "instrument":config["moments"][i]["instrument"],"training":v,"validation":validation.mean[i]})).collect();
        let results = json!({"status":status,"converged":status=="converged","estimates":fit.parameters(&x),
            "parameter_order":fit.names,"boundary":boundary,"standard_errors":se,"covariance":covariance,
            "jacobian":jac,"moment_covariance":train.covariance,"observations":train.n,
            "seed":SEED,"validation_seed":validation_seed,"evaluations":fit.evaluations,"trials":fit.solver.trials(),
            "stages":stages,"iterations":fit.path,"moments":moments,"objective":train.loss(&fit.weights)?,
            "validation_objective":validation.loss(&fit.weights)?});
        serde_json::to_writer(io::stdout().lock(), &results).map_err(|e| e.to_string())
    }
}
