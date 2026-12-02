//! Safety nets for people you barely know (port of server/guard.py): a signed-in member can't flood the server or
//! send it huge bodies. Runs after sign-in is settled, before the endpoint. People who may add to the server (owner,
//! admins) and this computer itself are never limited - the limits are for guests.
//!
//!   * writes (POST / PUT / PATCH / DELETE): WRITES per minute per person, then 429 with Retry-After
//!   * /api/activity/log: LOGS per minute per person (the history is shared; a flood would push real history out)
//!   * costly jobs (subtitle auto-sync): `take_job`, a few per minute per person
//!
//! Oversized bodies never get this far: main.rs refuses them with 413 before reading them.
use crate::accounts::{has_perm, Auth};
use crate::http::{Req, Resp};
use std::collections::{HashMap, VecDeque};
use std::sync::{Mutex, OnceLock};

const WINDOW: f64 = 60.0;

fn env_n(name: &str, default: usize) -> usize {
    std::env::var(name).ok().and_then(|v| v.trim().parse::<usize>().ok()).filter(|n| *n > 0).unwrap_or(default)
}

fn writes() -> usize {
    static N: OnceLock<usize> = OnceLock::new();
    *N.get_or_init(|| env_n("NIMBUS_GUARD_WRITES", 600))
}

fn logs() -> usize {
    static N: OnceLock<usize> = OnceLock::new();
    *N.get_or_init(|| env_n("NIMBUS_GUARD_LOGS", 30))
}

type Hits = HashMap<(String, String), VecDeque<f64>>;

fn hits() -> &'static Mutex<Hits> {
    static H: OnceLock<Mutex<Hits>> = OnceLock::new();
    H.get_or_init(|| Mutex::new(HashMap::new()))
}

/// The person to count against; None for callers that are never limited.
fn who(a: &Auth) -> Option<String> {
    if !a.active {
        return None; // no accounts yet: nothing to tell people apart by
    }
    let u = a.user.as_ref()?; // signed-out callers only reach the sign-in API, which has its own limits
    if a.local || has_perm(Some(u), "canAddToServer") {
        return None; // this computer, the owner, admins
    }
    Some(u.id.clone())
}

/// 0 when this hit is allowed, else seconds to wait.
fn take_at(kind: &str, who: &str, limit: usize, now: f64) -> u64 {
    let mut h = hits().lock().unwrap_or_else(|e| e.into_inner());
    let key = (kind.to_string(), who.to_string());
    if !h.contains_key(&key) && h.len() > 4000 {
        h.retain(|_, v| v.back().map(|t| now - *t <= WINDOW).unwrap_or(false));
    }
    let q = h.entry(key).or_default();
    while q.front().map(|t| now - *t >= WINDOW).unwrap_or(false) {
        q.pop_front();
    }
    if q.len() >= limit {
        let first = q.front().copied().unwrap_or(now);
        return std::cmp::max(1, (WINDOW - (now - first)) as i64 + 1) as u64;
    }
    q.push_back(now);
    0
}

fn take(kind: &str, who: &str, limit: usize) -> u64 {
    take_at(kind, who, limit, crate::util::now())
}

/// Some(429) when this person has written too much in the last minute.
pub fn check(req: &Req, a: &Auth) -> Option<Resp> {
    if !matches!(req.method.as_str(), "POST" | "PUT" | "PATCH" | "DELETE") {
        return None;
    }
    let who = who(a)?;
    let mut wait = if req.path == "/api/activity/log" { take("log", &who, logs()) } else { 0 };
    if wait == 0 {
        wait = take("write", &who, writes());
    }
    if wait > 0 {
        return Some(Resp::error(429, &format!("Too many requests. Try again in {} seconds.", wait)).with_header("Retry-After", &wait.to_string()));
    }
    None
}

/// True when this caller may start another costly job of this kind (always for owner / admins / this computer).
pub fn take_job(a: &Auth, kind: &str, per_minute: usize) -> bool {
    match who(a) {
        None => true,
        Some(w) => take(&format!("job:{}", kind), &w, per_minute) == 0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn window_counts_per_person_and_kind() {
        for i in 0..5 {
            assert_eq!(take_at("t-write", "mallory", 5, 1000.0 + i as f64), 0);
        }
        let wait = take_at("t-write", "mallory", 5, 1010.0);
        assert!((1..=61).contains(&wait), "{}", wait);
        assert_eq!(take_at("t-write", "victim", 5, 1010.0), 0); // someone else is not held back
        assert_eq!(take_at("t-log", "mallory", 5, 1010.0), 0); // nor is another kind
        assert_eq!(take_at("t-write", "mallory", 5, 1061.0), 0); // a minute later the oldest hits have left the window
    }
}
