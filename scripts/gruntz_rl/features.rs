// Observation encoder matching Gruntz value.js. No movement or transition logic.
use edsl_machine::native::State;
use serde_json::Value;
use std::sync::LazyLock;

pub const KEYS: [&str; 27] = [
    "star",
    "matchPoint",
    "turn",
    "initiative",
    "infantry",
    "captain",
    "near",
    "point",
    "pair",
    "formation",
    "approach",
    "threat",
    "guard",
    "flexible",
    "tank",
    "truck",
    "cannon",
    "battery",
    "transport",
    "fighter",
    "bomber",
    "airTarget",
    "flak",
    "armorLeft",
    "gunsLeft",
    "planesLeft",
    "ready",
];
pub type Vector = [f64; KEYS.len()];

fn square(c: &str) -> usize {
    let b = c.as_bytes();
    let f = if b[0] == b'W' {
        0
    } else {
        (b[0] - b'A' + 1) as usize
    };
    f + 9 * ((b[1] - b'0') as usize)
}
struct Route {
    to: usize,
    via: Vec<usize>,
}
static ROUTES: LazyLock<[Vec<Route>; 63]> = LazyLock::new(|| {
    let m: Value = serde_json::from_str(include_str!("../../machine.json")).unwrap();
    let mut routes: [Vec<Route>; 63] = std::array::from_fn(|_| vec![]);
    for (key, rows) in m["constants"]["rays"].as_object().unwrap() {
        for row in rows.as_array().unwrap() {
            routes[square(key)].push(Route {
                to: square(row["to"].as_str().unwrap()),
                via: row["via"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|p| square(p.as_str().unwrap()))
                    .collect(),
            });
        }
    }
    routes
});

pub fn sign(color: &str) -> f64 {
    match color {
        "green" => 1.,
        "blue" => -1.,
        _ => panic!("invalid side {color}"),
    }
}

pub fn dot(a: &Vector, b: &Vector) -> f64 {
    a.iter().zip(b).map(|(x, y)| x * y).sum()
}

pub fn encode(s: &State, project: bool) -> Vector {
    let pos = s.read_position();
    let side = sign(pos.read_side()) * if project { -1. } else { 1. };
    let mut x = [0.; KEYS.len()];
    let mut board = [(0., ""); 63];
    for (k, unit) in pos.read_board().entries() {
        if !unit.is_empty() {
            let (color, kind) = unit.split_once(' ').unwrap();
            board[square(k)] = (sign(color), kind);
        }
    }
    let mut stars = [0.; 2];
    for (color, n) in pos.read_stars().entries() {
        stars[(color == "blue") as usize] = n as f64;
    }
    let mut points = [0i32; 2];
    for (p, &(c, u)) in board.iter().enumerate() {
        if c == 0. {
            continue;
        }
        let file = p % 9;
        let rank = p / 9;
        let hq = if c > 0. { 13 } else { 49 };
        let enemy = 62 - hq;
        if p == hq {
            x[12] += c;
        }
        match u {
            "grunt" | "captain" => {
                let d = rank.abs_diff(3).max(file % 2);
                x[4] += c;
                if d == 0 {
                    x[7] += c;
                    points[(c < 0.) as usize] += 1;
                }
                if d == 1 {
                    x[6] += c;
                    if file == 3 || file == 5 {
                        x[13] += c;
                    }
                }
                if d <= 1 && c == side {
                    x[26] += c;
                }
                if u == "captain" {
                    x[5] += c;
                    for offset in [-10, -9, -8, -1, 1, 8, 9, 10] {
                        if board[(p as i32 + offset) as usize] == (c, "grunt") {
                            x[9] += c;
                        }
                    }
                    if file.abs_diff(4).max(rank.abs_diff(enemy / 9)) <= 2 {
                        x[10] += c;
                        if board[enemy].0 == 0. {
                            x[11] += c;
                        }
                    }
                }
            }
            "fighter" | "bomber" => {
                x[if u == "fighter" { 19 } else { 20 }] += c;
                let target = |q: usize| {
                    let (other, kind) = board[q];
                    other == -c
                        && if u == "fighter" {
                            !kind.starts_with("tank")
                        } else {
                            kind.starts_with("tank") || kind.starts_with("truck")
                        }
                };
                for route in &ROUTES[p] {
                    if board[route.to].0 != 0. && !target(route.to) {
                        continue;
                    }
                    if route
                        .via
                        .iter()
                        .any(|&q| board[q].0 == -c && board[q].1.ends_with("flak"))
                    {
                        continue;
                    }
                    if target(route.to) {
                        x[21] += c;
                    }
                    for &q in &route.via {
                        if target(q) {
                            x[21] += c;
                        }
                    }
                }
            }
            _ => {
                x[if u.starts_with("tank") { 14 } else { 15 }] += c;
                if u.ends_with("cannon") {
                    x[16] += c;
                    if file % 2 == 0 {
                        x[17] += c;
                    }
                } else if u.ends_with("transport") {
                    x[18] += c;
                } else {
                    x[22] += c;
                }
            }
        }
    }
    if project {
        let k = (pos.read_side() == "blue") as usize;
        stars[k] += (points[k] - 1).max(0) as f64;
    }
    x[0] = stars[0] - stars[1];
    x[1] = i32::from(stars[0] >= 2.) as f64 - i32::from(stars[1] >= 2.) as f64;
    x[2] = side;
    x[3] = side * points[(side < 0.) as usize] as f64;
    x[8] = i32::from(points[0] >= 2) as f64 - i32::from(points[1] >= 2) as f64;
    x[23] = x[14];
    x[24] = x[16];
    x[25] = x[19] + x[20];
    for (k, n) in pos.read_reserve().entries() {
        let (color, kind) = k.split_once(' ').unwrap();
        let i = match kind {
            "tank" => 23,
            "cannon" => 24,
            "plane" => 25,
            _ => continue,
        };
        x[i] += sign(color) * n as f64;
    }
    x
}
