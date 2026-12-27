// Each session owns its state. Only the native JSON-lines server retains sessions
// across requests. Stateless batches also work in the library and WebAssembly.
use super::*;
use std::collections::HashMap;

macro_rules! stored_states {
    ($($key:literal => $module:ident),* $(,)?) => {
        #[derive(Clone)]
        #[allow(non_camel_case_types)]
        enum Stored {
            Json(V),
            $($module($module::State),)*
        }

        impl Stored {
            fn decode(machine: &str, value: V) -> Self {
                $(if machine == $key {
                    if let Some(s) = $module::State::from_json(&value) {
                        return Self::$module(s);
                    }
                })*
                Self::Json(value)
            }

            fn snapshot(&self) -> V {
                match self {
                    Self::Json(v) => v.clone(),
                    $(Self::$module(s) => s.to_json(),)*
                }
            }

            fn try_step(&mut self, command: &str, inputs: &V, events: Option<&mut Vec<V>>) -> bool {
                match self {
                    Self::Json(_) => false,
                    $(Self::$module(s) => {
                        let Some(t) = s.execute(command, inputs) else {return false};
                        if let Some(out) = events {out.push(t.event());}
                        *s = t.state;
                        true
                    },)*
                }
            }

            fn query(&self, op: &str) -> Option<V> {
                match self {
                    Self::Json(_) => None,
                    $(Self::$module(s) => match op {
                        "complete" => Some(V::Bool(s.complete()?)),
                        "render_view" => Some(s.render_view()?.to_json()),
                        _ => None,
                    },)*
                }
            }
        }
    };
}

struct Session {
    machine: String,
    state: Stored,
}

impl Session {
    fn new(request: &V) -> R<Self> {
        let machine = machine_name(request)?.to_owned();
        let value = match request.get("state") {
            Some(v) => {
                map(v)?;
                Budget::default().check(v)?;
                v.clone()
            }
            None => run_one(&json!({"machine":machine,"op":"initial_state"}))?,
        };
        Ok(Self {
            state: Stored::decode(&machine, value),
            machine,
        })
    }

    fn apply(&mut self, request: &V) -> R<V> {
        let commands = array(&request["commands"])?;
        let collect = boolean(request.get("events").unwrap_or(&V::Bool(true)))?;
        Budget::default().check(&request["commands"])?;
        let mut events = Vec::new();
        let mut next = self.state.clone();
        for (i, step) in commands.iter().enumerate() {
            let result = self.step(&mut next, step, collect.then_some(&mut events));
            result.map_err(|e| format!("step {i}: {e}"))?;
        }
        self.state = next;
        Ok(V::Array(events))
    }

    fn step(&self, next: &mut Stored, step: &V, events: Option<&mut Vec<V>>) -> R<()> {
        let command = text(&step["command"])?;
        let inputs = &step["inputs"];
        map(inputs)?;
        if let Some(current) = step.get("current") {
            map(current)?;
        }
        let mut events = events;
        if next.try_step(command, inputs, events.as_deref_mut()) {
            return Ok(());
        }
        // Retry the same step on its original snapshot when it exceeds the
        // specialized layout. A subsequent step can become eligible again.
        let mut req = step.clone();
        req["machine"] = V::from(self.machine.as_str());
        req["op"] = V::from("execute");
        req["state"] = next.snapshot();
        let mut result = run_one(&req)?;
        *next = Stored::decode(&self.machine, result["state"].take());
        if let Some(out) = events {
            out.push(result["event"].take());
        }
        Ok(())
    }

    fn handle(&mut self, request: &V) -> R<V> {
        let op = text(&request["op"])?;
        match op {
            "snapshot" => return Ok(self.state.snapshot()),
            "execute_many" => return self.apply(request),
            "render_view" | "complete" | "close_result" => {}
            _ => return Err("unknown session operation".into()),
        }
        Budget::default().check(request)?;
        if let Some(v) = request.get("current") {
            map(v)?;
        }
        if let Some(v) = request.get("closed") {
            boolean(v)?;
        }
        if let Some(v) = self.state.query(op) {
            return Ok(v);
        }
        let mut req = request.clone();
        req["machine"] = V::from(self.machine.as_str());
        req["state"] = self.state.snapshot();
        let mut result = run_one(&req)?;
        if op == "close_result" {
            self.state = Stored::decode(&self.machine, result["state"].take());
            return Ok(result["event"].take());
        }
        Ok(result)
    }
}

pub(super) fn batch(request: &V) -> R<V> {
    let mut session = Session::new(request)?;
    let events = session.apply(request)?;
    Ok(object([
        ("state", session.state.snapshot()),
        ("events", events),
    ]))
}

#[derive(Default)]
pub struct Worker {
    sessions: HashMap<String, Session>,
}

impl Worker {
    pub fn respond(&mut self, bytes: &[u8]) -> String {
        response(bytes, |request| self.request(request))
    }
    fn request(&mut self, request: &V) -> R<V> {
        let Some(key) = request.get("session") else {
            return run(request);
        };
        let id = text(key)?;
        match text(&request["op"])? {
            "open" => {
                ensure(!self.sessions.contains_key(id), "session already exists")?;
                self.sessions.insert(id.to_owned(), Session::new(request)?);
                Ok(V::Null)
            }
            "drop" => {
                self.sessions.remove(id);
                Ok(V::Null)
            }
            _ => self
                .sessions
                .get_mut(id)
                .ok_or("unknown session")?
                .handle(request),
        }
    }
}
