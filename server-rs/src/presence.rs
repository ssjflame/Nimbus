//! Who is using this server right now, and whether this device should stay awake for them
//! (ports of server/presence.py and server/awake.py). Memory only; the keep-awake rule lives in config.json
//! under "awake". main.rs calls `note` once per request after the sign-in gate.
use crate::accounts::Auth;
use crate::http::{Req, Resp};
use crate::routes::Ctx;
use crate::util::{now, read_json, write_json};
use crate::App;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::{Mutex, MutexGuard, OnceLock};

const ACTIVE_S: f64 = 300.0;
const STREAM_S: f64 = 75.0;
const MAX_PEERS: usize = 400;
const LIVE_S: f64 = 75.0;
const MAX_ITEMS: usize = 600;
const GB: f64 = 1e9;
const MODES: [&str; 4] = ["never", "big", "active", "always"];

#[derive(Clone, Default)]
struct Peer {
    name: String,
    user: String,
    platform: String,
    via: String,
    last: f64,
    stream: f64,
    what: String,
}

#[derive(Clone)]
struct Item {
    name: String,
    kind: &'static str,
    remaining: u64,
    queue: Option<u64>,
    last: f64,
}

#[derive(Default)]
struct St {
    peers: HashMap<String, Peer>,
    items: HashMap<(String, String), Item>,
    released: bool,
}

static ST: OnceLock<Mutex<St>> = OnceLock::new();

fn st() -> MutexGuard<'static, St> {
    ST.get_or_init(|| Mutex::new(St::default())).lock().unwrap_or_else(|e| e.into_inner())
}

fn peer_ip(req: &Req) -> String {
    let ip = req.peer.as_str();
    if ip.len() > 7 && ip[..7].eq_ignore_ascii_case("::ffff:") {
        ip[7..].to_string()
    } else {
        ip.split('%').next().unwrap_or("").to_string()
    }
}

fn is_media(path: &str) -> bool {
    path.starts_with("/media/")
        || path.starts_with("/linked/")
        || (path.starts_with("/api/stream/") && !(path.ends_with("/qualities") || path.ends_with("/status") || path.ends_with("/settings")))
}

fn chars(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

fn range_start(v: &str) -> u64 {
    let t = v.trim_start();
    match t.strip_prefix("bytes=") {
        Some(r) => {
            let digits: String = r.chars().take_while(|c| c.is_ascii_digit()).collect();
            if digits.is_empty() || !r[digits.len()..].starts_with('-') {
                0
            } else {
                digits.parse().unwrap_or(0)
            }
        }
        None => 0,
    }
}

fn int_header(req: &Req, name: &str) -> Option<u64> {
    let v: u64 = req.header(name).trim().parse().ok()?;
    if v <= 1_000_000_000_000_000 {
        Some(v)
    } else {
        None
    }
}

/// Once per request, after the sign-in gate. Costs two map updates; never fails.
pub fn note(app: &App, req: &Req, a: &Auth) {
    if a.local {
        return; // this computer itself
    }
    let path = req.path.as_str();
    let ip = peer_ip(req);
    let t = now();
    // ---- who is connected (presence.py) ----
    let via = crate::remote::classify(&ip);
    let who: Option<(String, String, String)> = if let Some(d) = a.device.as_ref() {
        Some((format!("dev:{}", d.id), if d.name.is_empty() { "Device".to_string() } else { d.name.clone() }, d.platform.clone()))
    } else if a.active || via == "loopback" {
        None // accounts are on and nobody is signed in / before accounts: this computer's own pages
    } else {
        Some((format!("ip:{}", ip), ip.clone(), String::new()))
    };
    if let Some((key, name, platform)) = who {
        let media = is_media(path);
        let mut g = st();
        if !g.peers.contains_key(&key) && g.peers.len() >= MAX_PEERS {
            let oldest = g.peers.iter().min_by(|x, y| x.1.last.partial_cmp(&y.1.last).unwrap_or(std::cmp::Ordering::Equal)).map(|x| x.0.clone());
            if let Some(oldest) = oldest {
                g.peers.remove(&oldest);
            }
        }
        let p = g.peers.entry(key).or_default();
        p.name = chars(&name, 60);
        p.user = a.user.as_ref().map(|u| u.name.clone()).unwrap_or_default();
        p.platform = chars(&platform, 20);
        p.via = if via == "private" { "lan".to_string() } else { via.to_string() };
        p.last = t;
        if media {
            p.stream = t;
            p.what = if req.has_header("x-nimbus-download") { "download".into() } else { "stream".into() };
        }
    }
    // ---- what is being transferred (awake.py) ----
    let media = path.starts_with("/media/") || path.starts_with("/linked/");
    let upload = req.method == "POST" && path.starts_with("/api/upload");
    if !media && !upload {
        return;
    }
    let (peer, name) = if let Some(d) = a.device.as_ref() {
        (format!("dev:{}", d.id), if d.name.is_empty() { "a device".to_string() } else { d.name.clone() })
    } else if a.active || crate::accounts::Accounts::is_loopback(req) {
        return;
    } else {
        (format!("ip:{}", req.peer), req.peer.clone())
    };
    let (kind, remaining, queue): (&'static str, u64, Option<u64>) = if upload {
        ("upload", int_header(req, "content-length").unwrap_or(0), None)
    } else {
        let kind = if req.has_header("x-nimbus-download") { "download" } else { "stream" };
        let size = path.strip_prefix("/media/").and_then(|rel| app.lib.resolve(rel)).and_then(|f| std::fs::metadata(f).ok()).filter(|m| m.is_file()).map(|m| m.len());
        let remaining = match size {
            Some(s) if s > 0 => s.saturating_sub(range_start(req.header("range"))),
            _ => 0,
        };
        (kind, remaining, if kind == "download" { int_header(req, "x-nimbus-download-remaining") } else { None })
    };
    let mut g = st();
    if g.items.len() >= MAX_ITEMS {
        let mut keys: Vec<((String, String), f64)> = g.items.iter().map(|(k, v)| (k.clone(), v.last)).collect();
        keys.sort_by(|x, y| x.1.partial_cmp(&y.1).unwrap_or(std::cmp::Ordering::Equal));
        for (k, _) in keys.into_iter().take(MAX_ITEMS / 4) {
            g.items.remove(&k);
        }
    }
    g.items.insert((peer, path.to_string()), Item { name: chars(&name, 60), kind, remaining, queue, last: t });
}

fn reach() -> (String, &'static str) {
    let rs = crate::remote::settings();
    let reach = if matches!(rs.mode.as_str(), "portforward" | "tailscale" | "p2p") {
        "internet"
    } else if rs.lan {
        "lan"
    } else {
        "none"
    };
    (rs.mode, reach)
}

pub fn snapshot(app: &App) -> Value {
    let t = now();
    let mut rows: Vec<Peer> = {
        let mut g = st();
        g.peers.retain(|_, p| t - p.last <= 3600.0);
        g.peers.values().filter(|p| t - p.last <= ACTIVE_S).cloned().collect()
    };
    rows.sort_by(|x, y| y.last.partial_cmp(&x.last).unwrap_or(std::cmp::Ordering::Equal));
    let devices: Vec<Value> = rows
        .iter()
        .map(|p| {
            let streaming = t - p.stream <= STREAM_S;
            json!({"name": p.name, "user": p.user, "platform": p.platform, "via": p.via, "idle": (t - p.last) as i64,
                   "streaming": streaming, "activity": if streaming { p.what.as_str() } else { "" }})
        })
        .collect();
    let conv = crate::transcode::running_count();
    let streaming = rows.iter().filter(|p| t - p.stream <= STREAM_S).count();
    let (mode, reach) = reach();
    json!({"devices": devices, "connected": rows.len(), "streaming": streaming, "converting": conv,
           "busy": streaming > 0 || conv > 0, "reach": reach, "mode": mode, "accounts": app.accounts.is_setup(), "at": t as i64})
}

fn summary(s: &Value) -> String {
    if s["reach"] == "none" {
        return "Not shared with other devices".into();
    }
    let n = s["connected"].as_u64().unwrap_or(0);
    if n == 0 {
        return "Sharing · no devices connected".into();
    }
    let mut line = format!("Sharing · {} device{} connected", n, if n == 1 { "" } else { "s" });
    let w = s["streaming"].as_u64().unwrap_or(0);
    if w > 0 {
        line.push_str(&format!(" · {} watching", w));
    }
    line
}

// ---------------------------------------------------------------- keep awake

fn awake_settings(app: &App) -> (String, i64) {
    let cfg = read_json(&app.config);
    let raw = cfg.get("awake").cloned().unwrap_or(Value::Null);
    let mode = raw.get("mode").and_then(|v| v.as_str()).filter(|m| MODES.contains(m)).unwrap_or("big").to_string();
    let gb = match raw.get("thresholdGb") {
        Some(Value::Number(n)) => n.as_f64().filter(|g| (1.0..=500.0).contains(g)).map(|g| g as i64).unwrap_or(30),
        _ => 30,
    };
    (mode, gb)
}

fn set_awake_settings(app: &App, body: &Value) -> Result<Value, String> {
    if !body.is_object() {
        return Err("Expected the sleep settings.".into());
    }
    let (mut mode, mut gb) = awake_settings(app);
    if let Some(m) = body.get("mode") {
        match m.as_str().filter(|m| MODES.contains(m)) {
            Some(m) => mode = m.to_string(),
            None => return Err("Pick one of: never, big, active, always.".into()),
        }
    }
    if let Some(g) = body.get("thresholdGb") {
        match g {
            Value::Number(n) if n.as_f64().map(|x| (1.0..=500.0).contains(&x)).unwrap_or(false) => gb = n.as_f64().unwrap_or(30.0) as i64,
            _ => return Err("The size limit must be between 1 and 500 GB.".into()),
        }
    }
    let mut cfg = read_json(&app.config);
    if !cfg.is_object() {
        cfg = json!({});
    }
    cfg["awake"] = json!({"mode": mode, "thresholdGb": gb});
    write_json(&app.config, &cfg).map_err(|e| e.to_string())?;
    st().released = false;
    Ok(awake_state(app))
}

fn size_text(n: f64) -> String {
    if n >= 10.0 * GB {
        format!("{} GB", py_round(n / GB))
    } else if n >= GB {
        format!("{:.1} GB", n / GB)
    } else {
        format!("{} MB", std::cmp::max(1, py_round(n / 1e6)))
    }
}

/// Python's round(): halves go to the even neighbour
fn py_round(x: f64) -> i64 {
    let f = x.floor();
    let d = x - f;
    let fi = f as i64;
    if d > 0.5 {
        fi + 1
    } else if d < 0.5 {
        fi
    } else if fi % 2 == 0 {
        fi
    } else {
        fi + 1
    }
}

struct PerPeer {
    name: String,
    bytes: u64,
    queue: Option<u64>,
    stream: bool,
    moving: bool,
}

pub fn awake_state(app: &App) -> Value {
    let t = now();
    let (mode, gb) = awake_settings(app);
    let mut live: Vec<((String, String), Item)> = {
        let mut g = st();
        g.items.retain(|_, it| t - it.last <= LIVE_S);
        g.items.iter().map(|(k, v)| (k.clone(), v.clone())).collect()
    };
    live.sort_by(|x, y| x.1.last.partial_cmp(&y.1.last).unwrap_or(std::cmp::Ordering::Equal));
    let mut order: Vec<String> = Vec::new();
    let mut per: HashMap<String, PerPeer> = HashMap::new();
    for ((peer, _), it) in &live {
        if !per.contains_key(peer) {
            order.push(peer.clone());
        }
        let p = per.entry(peer.clone()).or_insert(PerPeer { name: it.name.clone(), bytes: 0, queue: None, stream: false, moving: false });
        if it.kind == "stream" {
            p.stream = true;
        } else {
            p.moving = true;
            p.bytes += it.remaining;
            if let Some(q) = it.queue {
                p.queue = Some(std::cmp::max(p.queue.unwrap_or(0), q));
            }
        }
    }
    for p in per.values_mut() {
        if let Some(q) = p.queue {
            p.bytes = std::cmp::max(p.bytes, q);
        }
    }
    let total: u64 = per.values().map(|p| p.bytes).sum();
    let converting = crate::transcode::running_count();
    let watching = per.values().filter(|p| p.stream).count();
    let moving: Vec<&PerPeer> = order.iter().filter_map(|k| per.get(k)).filter(|p| p.moving).collect();
    let busy = !per.is_empty() || converting > 0;
    let sharing = reach().1 != "none";
    let mut biggest: Option<&PerPeer> = None;
    for p in moving.iter().copied() {
        if biggest.map(|b| p.bytes > b.bytes).unwrap_or(true) {
            biggest = Some(p);
        }
    }
    let who = match biggest {
        None => "another device".to_string(),
        Some(b) if moving.len() == 1 => b.name.clone(),
        Some(b) => format!("{} and {} more", b.name, moving.len() - 1),
    };
    let sending = format!("sending {} to {}", size_text(total as f64), who);
    let (mut hold, mut reason) = (false, String::new());
    match mode.as_str() {
        "big" => {
            if (total as f64) > gb as f64 * GB {
                hold = true;
                reason = sending;
            }
        }
        "active" => {
            if !moving.is_empty() {
                hold = true;
                reason = sending;
            } else if watching > 0 {
                hold = true;
                reason = format!("{} device{} watching", watching, if watching == 1 { " is" } else { "s are" });
            } else if converting > 0 {
                hold = true;
                reason = "converting a video for another device".into();
            }
        }
        "always" => {
            if sharing {
                hold = true;
                reason = "sharing is on".into();
            }
        }
        _ => {}
    }
    let released = {
        let mut g = st();
        if g.released && !busy {
            g.released = false;
        }
        g.released
    };
    if released && hold {
        hold = false;
        reason = "you let it sleep; the rule comes back after these transfers".into();
    }
    let line = if hold { format!("Staying awake: {}", reason) } else { String::new() };
    json!({"hold": hold, "reason": reason, "bytesRemaining": total, "mode": mode, "thresholdGb": gb,
           "transfers": moving.len(), "watching": watching, "converting": converting, "released": released, "line": line})
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    match (c.method, c.path) {
        ("GET", "/api/presence") => {
            if !c.settings_ok() {
                return Some(Resp::error(403, "Only the owner can see who is connected."));
            }
            let mut snap = snapshot(c.app);
            snap["summary"] = json!(summary(&snap));
            Some(Resp::json(&snap, 200))
        }
        ("GET", "/api/awake") => {
            if !c.local() {
                return Some(Resp::error(403, "Sleep is decided on the device running Nimbus."));
            }
            Some(Resp::json(&awake_state(c.app), 200))
        }
        ("POST", "/api/awake/settings") | ("POST", "/api/awake/release") => {
            if !c.local() || c.req.body.len() > 4096 {
                return Some(Resp::error(403, "Sleep is decided on the device running Nimbus."));
            }
            if c.path.ends_with("/release") {
                st().released = true;
                return Some(Resp::json(&awake_state(c.app), 200));
            }
            if !c.settings_ok() {
                return Some(Resp::error(403, "Only the owner can change when this device stays awake."));
            }
            let body = match c.body(4096) {
                Ok(b) => b,
                Err(e) => return Some(Resp::error(400, &e)),
            };
            Some(crate::routes::ok_json(set_awake_settings(c.app, &body)))
        }
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn sizes_and_ranges() {
        assert_eq!(size_text(3e9), "3.0 GB");
        assert_eq!(size_text(42e9), "42 GB");
        assert_eq!(size_text(5e5), "1 MB");
        assert_eq!(range_start("bytes=100-"), 100);
        assert_eq!(range_start("bytes=-5"), 0);
        assert_eq!(range_start(""), 0);
        assert_eq!(py_round(2.5), 2);
        assert_eq!(py_round(3.5), 4);
    }
}
