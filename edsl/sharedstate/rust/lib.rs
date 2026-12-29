#![allow(dead_code, unused_variables, unused_mut)]
mod runtime;
use runtime::*;
use serde_json::{json, Value as V};
#[macro_use]
mod session;
pub use session::Worker;
include!("machines.rs");

pub fn run(request: &V) -> R<V> {
    if request["op"] == "execute_many" {
        return session::batch(request);
    }
    run_one(request)
}

pub fn respond(bytes: &[u8]) -> String {
    response(bytes, run)
}

fn response(bytes: &[u8], dispatch: impl FnOnce(&V) -> R<V>) -> String {
    let result = serde_json::from_slice(bytes)
        .map_err(|e| e.to_string())
        .and_then(|v| dispatch(&v));
    match result {
        Ok(data) => json!({"status":"ok", "data":data}),
        Err(error) => json!({"status":"error", "error":error}),
    }
    .to_string()
}

// One exchange buffer per instance. The host writes UTF-8 JSON to prepare(n),
// calls execute(), then reads result_len() bytes at the returned address.
#[cfg(target_arch = "wasm32")]
mod wasm {
    use std::cell::RefCell;
    thread_local! { static BUFFER: RefCell<Vec<u8>> = const { RefCell::new(Vec::new()) }; }

    #[no_mangle]
    pub extern "C" fn prepare(n: usize) -> *mut u8 {
        BUFFER.with_borrow_mut(|b| {
            b.resize(n, 0);
            b.as_mut_ptr()
        })
    }
    #[no_mangle]
    pub extern "C" fn execute() -> *const u8 {
        BUFFER.with_borrow_mut(|b| {
            *b = super::respond(b).into_bytes();
            b.as_ptr()
        })
    }
    #[no_mangle]
    pub extern "C" fn result_len() -> usize {
        BUFFER.with_borrow(Vec::len)
    }
}
