//! What the server is doing right now, for when something "just hangs": every request is noted while its handler
//! runs. Written to the log (stderr, which the apps capture into server.log):
//!   [slow]  a request whose handler took 2 s or longer (method, path, status, ms)
//!   [stuck] a request still running after 10 s, once, with the TMDB gate's state at that moment
//! `NIMBUS_REQLOG=1` logs every request. `GET /api/diag/inflight` (this computer, owner / admin) lists what is
//! running now. Paths only: never the query string (it can carry tokens).
use crate::http::Resp;
use crate::routes::Ctx;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

const SLOW_MS: u128 = 2000;
const STUCK: Duration = Duration::from_secs(10);

struct Open {
    started: Instant,
    what: String,
    warned: bool,
}

static NEXT: AtomicU64 = AtomicU64::new(1);

fn open() -> &'static Mutex<HashMap<u64, Open>> {
    static M: OnceLock<Mutex<HashMap<u64, Open>>> = OnceLock::new();
    static WATCH: OnceLock<()> = OnceLock::new();
    let m = M.get_or_init(|| Mutex::new(HashMap::new()));
    WATCH.get_or_init(|| {
        std::thread::spawn(watch);
    });
    m
}

fn all() -> bool {
    static A: OnceLock<bool> = OnceLock::new();
    *A.get_or_init(|| std::env::var("NIMBUS_REQLOG").map(|v| v == "1").unwrap_or(false))
}

fn watch() {
    loop {
        std::thread::sleep(Duration::from_secs(5));
        let mut late: Vec<(String, u64)> = Vec::new();
        {
            let mut m = open().lock().unwrap_or_else(|e| e.into_inner());
            for o in m.values_mut() {
                if !o.warned && o.started.elapsed() >= STUCK {
                    o.warned = true;
                    late.push((o.what.clone(), o.started.elapsed().as_secs()));
                }
            }
        }
        for (what, secs) in late {
            eprintln!("[stuck] {} still running after {} s; tmdb {}", what, secs, crate::tmdb::gate_state());
        }
    }
}

/// Held while a request's handler runs; dropping it (the handler finished, or the client went away) forgets the request.
pub struct Guard {
    id: u64,
    what: String,
    started: Instant,
}

pub fn begin(method: &str, path: &str, peer: &str) -> Guard {
    let id = NEXT.fetch_add(1, Ordering::Relaxed);
    let mut p: String = path.chars().take(160).collect();
    if p.len() < path.len() {
        p.push('…');
    }
    let what = format!("{} {} from {}", method, p, peer);
    open().lock().unwrap_or_else(|e| e.into_inner()).insert(id, Open { started: Instant::now(), what: what.clone(), warned: false });
    Guard { id, what, started: Instant::now() }
}

impl Guard {
    /// The handler answered: log it when it was slow (or when every request is logged).
    pub fn done(&self, status: u16) {
        let ms = self.started.elapsed().as_millis();
        if ms >= SLOW_MS {
            eprintln!("[slow] {} -> {} in {} ms", self.what, status, ms);
        } else if all() {
            eprintln!("[req] {} -> {} in {} ms", self.what, status, ms);
        }
    }
}

impl Drop for Guard {
    fn drop(&mut self) {
        open().lock().unwrap_or_else(|e| e.into_inner()).remove(&self.id);
    }
}

/// What is running now, longest first.
pub fn snapshot() -> Value {
    let mut v: Vec<(u128, String)> = open().lock().unwrap_or_else(|e| e.into_inner()).values().map(|o| (o.started.elapsed().as_millis(), o.what.clone())).collect();
    v.sort_by(|a, b| b.0.cmp(&a.0));
    json!({"requests": v.iter().map(|(ms, what)| json!({"what": what, "ms": *ms as u64})).collect::<Vec<Value>>(), "tmdb": crate::tmdb::gate_state()})
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if !c.get() || c.path != "/api/diag/inflight" {
        return None;
    }
    if !c.local() || !c.settings_ok() {
        return Some(Resp::error(403, "Diagnostics are only shown on the computer running Nimbus"));
    }
    Some(Resp::json(&snapshot(), 200))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_running_request_is_listed_and_forgotten_when_done() {
        let g = begin("GET", "/api/catalog/row", "192.168.1.20");
        let listed = |s: &Value| s["requests"].as_array().map(|a| a.iter().any(|r| r["what"] == "GET /api/catalog/row from 192.168.1.20")).unwrap_or(false);
        assert!(listed(&snapshot()));
        g.done(200);
        drop(g);
        assert!(!listed(&snapshot()));
    }
}
