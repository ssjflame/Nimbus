//! Zero-setup remote access for the desktop app when it shows another device's library.
//!
//! Every known address of the server is tried at once; the first that answers like that server wins. When none
//! answers (mobile hotspot, another Wi-Fi, a café) and the server has a remote-access id, the app starts the iroh
//! client from `server-rs/p2p-client` inside its own process: a local proxy on `http://127.0.0.1:<port>` that tunnels
//! every request to the server, encrypted end to end, directly when the routers allow it and through a relay
//! otherwise. The window then loads the library through that port; nothing has to be set up on either side.
use serde_json::Value;
use std::sync::mpsc;
use std::time::{Duration, Instant};

/// `/api/ping`'s server id, or None when the address doesn't answer like a Nimbus server in time.
pub fn ping_id(base: &str, timeout: Duration) -> Option<String> {
    ping_detail(base, timeout).ok()
}

/// `/api/ping`'s server id, or a short plain-English reason why this address didn't answer like a Nimbus server.
pub fn ping_detail(base: &str, timeout: Duration) -> Result<String, String> {
    let agent = ureq::AgentBuilder::new().timeout(timeout).build();
    let pinned = base.starts_with("http://127.0.0.1:") && !base.ends_with(":0");
    let resp = agent.get(&format!("{}/api/ping", base)).set("User-Agent", "Nimbus-desktop").set("Accept", "application/json").call();
    let body = match resp {
        Ok(r) => r.into_string().map_err(|_| "the answer was cut off".to_string())?,
        Err(ureq::Error::Status(502, _)) if pinned => return Err("its security certificate didn't match the one in the pairing link (or it couldn't be reached over https)".into()),
        Err(ureq::Error::Status(code, _)) => return Err(format!("it answered with error {} — it may not be a Nimbus server, or it needs updating", code)),
        Err(ureq::Error::Transport(t)) => return Err(transport_reason(&t)),
    };
    let v: Value = serde_json::from_str(&body).map_err(|_| "it answered, but not like a Nimbus server".to_string())?;
    v.get("id").and_then(|x| x.as_str()).map(|s| s.to_string()).ok_or_else(|| "it answered, but not like a Nimbus server (no server id)".to_string())
}

fn transport_reason(t: &ureq::Transport) -> String {
    let msg = t.to_string().to_lowercase();
    if msg.contains("timed out") || msg.contains("timeout") {
        "no answer in time (wrong address, the other device asleep, or a firewall blocking it)".into()
    } else if msg.contains("refused") {
        "the connection was refused (Nimbus isn't running there, or that port is wrong)".into()
    } else if msg.contains("dns") || msg.contains("resolve") || msg.contains("lookup") {
        "that name couldn't be found on this network".into()
    } else if msg.contains("certificate") || msg.contains("tls") {
        "the secure connection failed (certificate)".into()
    } else if msg.contains("unreachable") || msg.contains("no route") {
        "that address can't be reached from this network".into()
    } else {
        format!("couldn't connect ({})", t.kind())
    }
}

/// What a server says about itself in `/api/auth/state` that the app keeps: its remote-access id and first relay
/// (`server.p2p`), the fingerprint of its home-network certificate (`server.fingerprint`) and its addresses
/// (`server.urls`, https first).
#[derive(Default)]
pub struct Learned {
    pub p2p: String,
    pub relay: String,
    pub fp: String,
    pub urls: Vec<String>,
}

pub fn learn(base: &str) -> Option<Learned> {
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(6)).build();
    let body = agent.get(&format!("{}/api/auth/state", base)).set("User-Agent", "Nimbus-desktop").call().ok()?.into_string().ok()?;
    let v: Value = serde_json::from_str(&body).ok()?;
    let srv = v.get("server")?;
    let mut out = Learned::default();
    if let Some(p) = srv.get("p2p") {
        out.p2p = crate::rules::clean_p2p_id(p.get("id").and_then(|x| x.as_str()).unwrap_or(""));
        if !out.p2p.is_empty() {
            out.relay = p.get("relays").and_then(|r| r.as_array()).and_then(|a| a.iter().filter_map(|x| x.as_str()).find(|r| r.starts_with("https://"))).unwrap_or("").to_string();
        }
    }
    out.fp = crate::rules::clean_fp(srv.get("fingerprint").and_then(|x| x.as_str()).unwrap_or(""));
    if let Some(a) = srv.get("urls").and_then(|a| a.as_array()) {
        out.urls = a.iter().filter_map(|x| x.as_str()).filter_map(crate::rules::server_base).take(12).collect();
    }
    Some(out)
}

/// Like `probe`, for ways in given as (address to ask, the server's own address) pairs, preferring the encrypted
/// ones: an https way in that answers wins straight away; a plain one wins only if no https one answers within
/// 400 ms of it. Returns (address to use, the server's own address, server id).
pub fn probe_ways(ways: &[(String, String)], want_id: &str, timeout: Duration) -> Option<(String, String, String)> {
    probe_ways_explain(ways, want_id, timeout).ok()
}

/// `probe_ways`, but when nothing answers it says why for each address: (the server's own address, reason).
pub fn probe_ways_explain(ways: &[(String, String)], want_id: &str, timeout: Duration) -> Result<(String, String, String), Vec<(String, String)>> {
    if ways.is_empty() {
        return Err(vec![]);
    }
    let (tx, rx) = mpsc::channel();
    for (base, upstream) in ways {
        let (tx, base, upstream) = (tx.clone(), base.clone(), upstream.clone());
        std::thread::spawn(move || {
            let id = ping_detail(&base, timeout);
            let _ = tx.send((base, upstream, id));
        });
    }
    drop(tx);
    let deadline = Instant::now() + timeout + Duration::from_millis(500);
    let mut plain: Option<(String, String, String)> = None;
    let mut grace: Option<Instant> = None;
    let mut why: Vec<(String, String)> = vec![];
    loop {
        let until = match grace {
            Some(g) => g.min(deadline),
            None => deadline,
        };
        let left = until.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return plain.ok_or(why);
        }
        match rx.recv_timeout(left) {
            Ok((base, upstream, Ok(id))) if want_id.is_empty() || id == want_id => {
                if upstream.starts_with("https://") {
                    return Ok((base, upstream, id));
                }
                if plain.is_none() {
                    plain = Some((base, upstream, id));
                    grace = Some(Instant::now() + Duration::from_millis(400));
                }
            }
            Ok((_, upstream, Ok(_))) => why.push((upstream, "a different Nimbus server answered there".into())),
            Ok((_, upstream, Err(e))) => why.push((upstream, e)),
            Err(mpsc::RecvTimeoutError::Timeout) => {
                if plain.is_none() {
                    for (_, up) in ways {
                        if !why.iter().any(|(u, _)| u == up) {
                            why.push((up.clone(), "no answer in time".into()));
                        }
                    }
                }
                return plain.ok_or(why);
            }
            Err(_) => return plain.ok_or(why),
        }
    }
}

/// Run `f` on a plain thread (the p2p client has its own runtime and must not be started from inside Tauri's),
/// giving up after `timeout`.
fn off_thread<T: Send + 'static>(timeout: Duration, f: impl FnOnce() -> T + Send + 'static) -> Option<T> {
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        let _ = tx.send(f());
    });
    rx.recv_timeout(timeout).ok()
}

/// Start (or restart) the tunnel to the server with this id. Returns the local origin, e.g. `http://127.0.0.1:47321`.
pub fn open(p2p: &str, relay: &str) -> Result<String, String> {
    let (id, relay) = (p2p.to_string(), relay.to_string());
    let r = off_thread(Duration::from_secs(25), move || {
        let mut port = nimbus_p2p::start_blocking(&id, &relay, crate::rules::tunnel_port(&id));
        if port < 0 && !relay.is_empty() {
            port = nimbus_p2p::start_blocking(&id, "", crate::rules::tunnel_port(&id)); // the relay may have moved
        }
        if port < 0 {
            port = nimbus_p2p::start_blocking(&id, "", 0); // the usual port is taken
        }
        if port < 0 {
            Err(nimbus_p2p::last_error())
        } else {
            Ok(port)
        }
    });
    match r {
        Some(Ok(port)) => Ok(format!("http://127.0.0.1:{}", port)),
        Some(Err(e)) => Err(if e.is_empty() { "Couldn't reach the server from here.".into() } else { e }),
        None => Err("Couldn't reach the server from here (it took too long).".into()),
    }
}

/// The server behind a 9-digit pairing code (its remote-access id), looked up from the record the server
/// published for it (server-rs/src/paircode.rs).
pub fn lookup_code(code: &str) -> Result<String, String> {
    let code = code.to_string();
    let out = off_thread(Duration::from_secs(30), move || nimbus_p2p::lookup_code_json(&code))
        .ok_or_else(|| "Looking up that code took too long. Check this computer is online and try again.".to_string())?;
    let v: serde_json::Value = serde_json::from_str(&out).map_err(|e| e.to_string())?;
    match v.get("id").and_then(|x| x.as_str()) {
        Some(id) if !crate::rules::clean_p2p_id(id).is_empty() => Ok(id.to_string()),
        _ => Err(v.get("error").and_then(|x| x.as_str()).unwrap_or("Couldn't find a server with that code.").to_string()),
    }
}

pub fn close() {
    let _ = off_thread(Duration::from_secs(8), nimbus_p2p::stop_blocking);
}
