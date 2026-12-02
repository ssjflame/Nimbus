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
    let agent = ureq::AgentBuilder::new().timeout(timeout).build();
    let body = agent.get(&format!("{}/api/ping", base)).set("User-Agent", "Nimbus-desktop").set("Accept", "application/json").call().ok()?.into_string().ok()?;
    let v: Value = serde_json::from_str(&body).ok()?;
    v.get("id").and_then(|x| x.as_str()).map(|s| s.to_string())
}

/// Try every address at the same time; the first that answers (as the server with `want_id`, when given) wins.
pub fn probe(cands: &[String], want_id: &str, timeout: Duration) -> Option<(String, String)> {
    if cands.is_empty() {
        return None;
    }
    let (tx, rx) = mpsc::channel();
    for c in cands {
        let (tx, c) = (tx.clone(), c.clone());
        std::thread::spawn(move || {
            let id = ping_id(&c, timeout);
            let _ = tx.send((c, id));
        });
    }
    drop(tx);
    let deadline = Instant::now() + timeout + Duration::from_millis(500);
    loop {
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return None;
        }
        match rx.recv_timeout(left) {
            Ok((c, Some(id))) if want_id.is_empty() || id == want_id => return Some((c, id)),
            Ok(_) => continue,
            Err(_) => return None,
        }
    }
}

/// The server's remote-access id and first relay from `/api/auth/state` (`server.p2p`), when it publishes one.
pub fn learn(base: &str) -> Option<(String, String)> {
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(6)).build();
    let body = agent.get(&format!("{}/api/auth/state", base)).set("User-Agent", "Nimbus-desktop").call().ok()?.into_string().ok()?;
    let v: Value = serde_json::from_str(&body).ok()?;
    let p = v.get("server")?.get("p2p")?;
    let id = crate::rules::clean_p2p_id(p.get("id")?.as_str()?);
    if id.is_empty() {
        return None;
    }
    let relay = p.get("relays").and_then(|r| r.as_array()).and_then(|a| a.iter().filter_map(|x| x.as_str()).find(|r| r.starts_with("https://"))).unwrap_or("").to_string();
    Some((id, relay))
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

pub fn close() {
    let _ = off_thread(Duration::from_secs(8), nimbus_p2p::stop_blocking);
}
