//! Activity log: who watched, downloaded for offline, added to the server or requested what.
//! Port of server/activity.py - append-only JSON lines in DATA_DIR/activity.jsonl (same file, same shape).
#![allow(dead_code)]
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::Write;
use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard, OnceLock};

pub const KINDS: [&str; 6] = ["watch", "download", "add", "request", "security", "storage"];
const MAX_EVENTS: usize = 40000;
const KEEP_EVENTS: usize = 30000;
const WATCH_DEDUPE: f64 = 30.0 * 60.0;

type Key = (String, Option<String>, Option<String>, Option<String>);

struct Store {
    file: Option<PathBuf>,
    count: Option<usize>,
    recent: HashMap<Key, f64>,
}

fn store() -> MutexGuard<'static, Store> {
    static S: OnceLock<Mutex<Store>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(Store { file: None, count: None, recent: HashMap::new() })).lock().unwrap_or_else(|e| e.into_inner())
}

pub fn init(data_dir: &std::path::Path) {
    let mut s = store();
    s.file = Some(data_dir.join("activity.jsonl"));
    s.count = None;
    s.recent.clear();
}

fn clean(s: Option<&str>, limit: usize) -> Value {
    match s {
        None => Value::Null,
        Some("") => Value::Null,
        Some(x) => Value::String(x.chars().map(|c| if (c as u32) < 0x20 { ' ' } else { c }).take(limit).collect()),
    }
}

fn lines(file: &Option<PathBuf>) -> Vec<Value> {
    let f = match file {
        Some(f) if f.exists() => f,
        _ => return vec![],
    };
    let raw = match std::fs::read(f) {
        Ok(b) => b,
        Err(_) => return vec![],
    };
    let text = String::from_utf8_lossy(&raw);
    let mut out = vec![];
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        if let Ok(e) = serde_json::from_str::<Value>(line) {
            if e.is_object() && e.get("kind").and_then(|k| k.as_str()).map(|k| KINDS.contains(&k)).unwrap_or(false) {
                out.push(e);
            }
        }
    }
    out
}

fn compact(file: &PathBuf, events: &[Value]) -> usize {
    let start = events.len().saturating_sub(KEEP_EVENTS);
    let keep = &events[start..];
    let mut name = file.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    name.push_str(".tmp");
    let tmp = file.with_file_name(name);
    let mut text = String::new();
    for e in keep {
        text.push_str(&serde_json::to_string(e).unwrap_or_default());
        text.push('\n');
    }
    if std::fs::write(&tmp, text).is_ok() {
        let _ = std::fs::rename(&tmp, file);
    }
    keep.len()
}

/// Record one event. Returns the event, or None when it was skipped (unknown kind, duplicate, no store).
/// dedupe: None = the default (30 minutes for "watch", none otherwise); Some(seconds) overrides it.
#[allow(clippy::too_many_arguments)]
pub fn log(kind: &str, user: Option<&str>, user_name: Option<&str>, profile: Option<&str>, tid: Option<&str>, title: Option<&str>, detail: Option<&str>, dedupe: Option<f64>) -> Option<Value> {
    let mut s = store();
    if !KINDS.contains(&kind) || s.file.is_none() {
        return None;
    }
    let now = crate::util::now();
    let key: Key = (kind.to_string(), user.map(|x| x.to_string()), profile.map(|x| x.to_string()), tid.map(|x| x.to_string()));
    let window = match dedupe {
        None if kind == "watch" => WATCH_DEDUPE,
        None => 0.0,
        Some(w) => w,
    };
    if window > 0.0 && now - s.recent.get(&key).cloned().unwrap_or(0.0) < window {
        return None;
    }
    s.recent.insert(key, now);
    if s.recent.len() > 5000 {
        let mut all: Vec<(Key, f64)> = s.recent.iter().map(|(k, v)| (k.clone(), *v)).collect();
        all.sort_by(|a, b| a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal));
        for (k, _) in all.into_iter().take(2500) {
            s.recent.remove(&k);
        }
    }
    let e = json!({"t": (now * 1000.0) as i64, "kind": kind, "user": clean(user, 64), "userName": clean(user_name, 64),
                   "profile": clean(profile, 32), "id": clean(tid, 400), "title": clean(title, 160), "detail": clean(detail, 200)});
    let file = s.file.clone()?;
    if let Some(p) = file.parent() {
        let _ = std::fs::create_dir_all(p);
    }
    let mut fh = std::fs::OpenOptions::new().create(true).append(true).open(&file).ok()?;
    let mut line = serde_json::to_string(&e).ok()?;
    line.push('\n');
    fh.write_all(line.as_bytes()).ok()?;
    drop(fh);
    let count = match s.count {
        None => lines(&s.file).len(),
        Some(c) => c + 1,
    };
    s.count = Some(count);
    if count > MAX_EVENTS {
        let all = lines(&s.file);
        s.count = Some(compact(&file, &all));
    }
    Some(e)
}

fn parse_ms(v: Option<&str>) -> Result<Option<i64>, String> {
    match v {
        None => Ok(None),
        Some("") => Ok(None),
        Some(x) => x.trim().parse::<i64>().map(Some).map_err(|_| "since / before are millisecond timestamps".to_string()),
    }
}

/// Newest first. since / before are ms timestamps; limit is capped at 1000.
pub fn query(user: Option<&str>, profile: Option<&str>, kind: Option<&str>, since: Option<&str>, limit: Option<&str>, before: Option<&str>) -> Result<Vec<Value>, String> {
    let limit: i64 = match limit.filter(|l| !l.is_empty()) {
        None => 200,
        Some(l) => l.trim().parse::<i64>().map(|n| n.clamp(1, 1000)).unwrap_or(200),
    };
    let limit = limit as usize;
    let since = parse_ms(since)?;
    let before = parse_ms(before)?;
    let kind = kind.filter(|k| !k.is_empty());
    if let Some(k) = kind {
        if !KINDS.contains(&k) {
            return Err(format!("kind is one of: {}", KINDS.join(", ")));
        }
    }
    let user = user.filter(|u| !u.is_empty());
    let profile = profile.filter(|p| !p.is_empty());
    let mut events = {
        let s = store();
        lines(&s.file)
    };
    let t_of = |e: &Value| e.get("t").and_then(|t| t.as_f64()).unwrap_or(0.0);
    events.sort_by(|a, b| t_of(a).partial_cmp(&t_of(b)).unwrap_or(std::cmp::Ordering::Equal)); // stable: file order breaks ties
    let mut out = vec![];
    for e in events.into_iter().rev() {
        if let Some(u) = user {
            if e.get("user").and_then(|x| x.as_str()) != Some(u) {
                continue;
            }
        }
        if let Some(p) = profile {
            if e.get("profile").and_then(|x| x.as_str()) != Some(p) {
                continue;
            }
        }
        if let Some(k) = kind {
            if e.get("kind").and_then(|x| x.as_str()) != Some(k) {
                continue;
            }
        }
        let t = t_of(&e);
        if let Some(sn) = since {
            if t <= sn as f64 {
                continue;
            }
        }
        if let Some(b) = before {
            if t >= b as f64 {
                continue;
            }
        }
        out.push(e);
        if out.len() >= limit {
            break;
        }
    }
    Ok(out)
}

/// Account deleted: drop its history.
pub fn forget_user(uid: &str) {
    let mut s = store();
    let file = match s.file.clone() {
        Some(f) if f.exists() => f,
        _ => return,
    };
    let events: Vec<Value> = lines(&s.file).into_iter().filter(|e| e.get("user").and_then(|x| x.as_str()) != Some(uid)).collect();
    if events.is_empty() {
        let _ = std::fs::remove_file(&file);
        s.count = Some(0);
    } else {
        s.count = Some(compact(&file, &events));
    }
}
