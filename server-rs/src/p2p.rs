//! Zero-setup remote access over iroh: phones reach this server from anywhere without port forwarding or a VPN.
//!
//! The server runs an iroh endpoint with a key kept in DATA/p2p.key, so its id never changes. A client (the
//! `nimbus-p2p` crate in ../p2p-client) connects to that id, directly when the routers allow it and through a relay
//! otherwise; either way the traffic is encrypted end to end. Every stream the client opens is piped to an internal
//! loopback listener that serves the normal HTTP API, with one difference: requests arriving this way are treated
//! as coming from the internet, so they need the same sign-in tokens as any other remote device.
use iroh::endpoint::{presets, Connection, RecvStream, RelayMode, SendStream};
use iroh::{Endpoint, RelayUrl, SecretKey};
use serde_json::{json, Value};
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use tokio::io::AsyncWriteExt;

pub const ALPN: &[u8] = b"nimbus/http/1";

struct Client {
    n: u64,
    id: String,
    since: f64,
    conn: Connection,
}

struct Running {
    endpoint: Endpoint,
    id: String,
    custom_relays: Vec<String>,
    clients: Mutex<Vec<Client>>,
}

static RUNNING: OnceLock<Running> = OnceLock::new();
static LAST_ERROR: Mutex<String> = Mutex::new(String::new());
static COUNTER: AtomicU64 = AtomicU64::new(1);

fn load_or_create_key(data: &Path) -> Result<SecretKey, String> {
    let f = data.join("p2p.key");
    if let Ok(text) = std::fs::read_to_string(&f) {
        if let Some(bytes) = crate::util::unhex(text.trim()) {
            if let Ok(arr) = <[u8; 32]>::try_from(bytes.as_slice()) {
                return Ok(SecretKey::from_bytes(&arr));
            }
        }
        return Err(format!("{} is damaged. Delete it to get a new server id (devices will need to pair again).", f.display()));
    }
    let key = SecretKey::generate();
    std::fs::write(&f, crate::util::hex(&key.to_bytes())).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&f, std::fs::Permissions::from_mode(0o600));
    }
    Ok(key)
}

/// {id, relays} for /api/auth/state and the pairing QR, once the endpoint is up.
pub fn public_info() -> Option<Value> {
    let r = RUNNING.get()?;
    let mut relays: Vec<String> = r.endpoint.addr().relay_urls().map(|u| u.to_string()).collect();
    if relays.is_empty() {
        relays = r.custom_relays.clone();
    }
    Some(json!({"id": r.id, "relays": relays, "alpn": String::from_utf8_lossy(ALPN)}))
}

pub fn node_id() -> Option<String> {
    RUNNING.get().map(|r| r.id.clone())
}

/// config.json "remote": {"p2pRelays": [...]}: relays the owner chose (used from the next start).
fn configured_relays() -> Vec<String> {
    crate::remote::config_value()["remote"]["p2pRelays"]
        .as_array()
        .map(|a| a.iter().filter_map(|x| x.as_str().map(|s| s.to_string())).collect())
        .unwrap_or_default()
}

/// For the owner: is it running, and how is each device connected right now?
pub fn status(enabled: bool) -> Value {
    let r = match RUNNING.get() {
        Some(r) => r,
        None => {
            // same shape as the Python server's p2p_status(): the helper is built in here, so always "available"
            let mut err = LAST_ERROR.lock().map(|e| e.clone()).unwrap_or_default();
            if err.is_empty() && enabled && !crate::remote::auth_enforced() {
                err = "Turns on by itself once the owner account exists.".into();
            }
            return json!({"enabled": enabled, "running": false, "customRelays": configured_relays(), "available": true,
                          "error": err, "clients": []});
        }
    };
    let clients: Vec<Value> = r
        .clients
        .lock()
        .map(|cs| {
            cs.iter()
                .map(|c| {
                    let mut path = "connecting";
                    let mut rtt = Value::Null;
                    let paths = c.conn.paths();
                    for p in paths.iter() {
                        if p.is_selected() {
                            path = if p.is_relay() { "relay" } else { "direct" };
                            rtt = json!(p.rtt().as_millis() as u64);
                        }
                    }
                    json!({"id": c.id, "since": c.since as i64, "path": path, "rttMs": rtt})
                })
                .collect()
        })
        .unwrap_or_default();
    let info = public_info().unwrap_or(json!({}));
    json!({"enabled": enabled, "running": true, "id": r.id, "relays": info["relays"], "customRelays": r.custom_relays,
           "available": true, "error": "", "clients": clients})
}

async fn tunnel(mut send: SendStream, mut recv: RecvStream, port: u16) {
    let tcp = match tokio::net::TcpStream::connect(("127.0.0.1", port)).await {
        Ok(t) => t,
        Err(_) => return,
    };
    let (mut r, mut w) = tcp.into_split();
    let up = async {
        let _ = tokio::io::copy(&mut recv, &mut w).await;
        let _ = w.shutdown().await;
    };
    let down = async {
        let _ = tokio::io::copy(&mut r, &mut send).await;
        let _ = send.finish();
    };
    tokio::join!(up, down);
}

/// Start the endpoint and keep accepting devices. `internal_port` is the loopback listener whose requests count as
/// "from the internet"; `allowed` is asked before every stream (false while no owner account exists).
pub async fn start(data: &Path, relays: Vec<String>, internal_port: u16, allowed: Arc<dyn Fn() -> bool + Send + Sync>) -> Result<String, String> {
    if let Some(r) = RUNNING.get() {
        return Ok(r.id.clone());
    }
    let res = start_inner(data, relays, internal_port, allowed).await;
    if let Err(e) = &res {
        if let Ok(mut l) = LAST_ERROR.lock() {
            *l = e.clone();
        }
    }
    res
}

/// A `nimbus-p2p-gateway` left behind by the Python core on this data folder (it uses the same DATA/p2p.key): stop
/// it before our own endpoint comes up, so the same id is never online twice. Only a process whose status file is
/// fresh and whose command line is the gateway on this folder is touched.
fn stop_stale_gateway(data: &Path) {
    let file = data.join("p2p-status.json");
    let st: serde_json::Value = match std::fs::read_to_string(&file).ok().and_then(|t| serde_json::from_str(&t).ok()) {
        Some(v) => v,
        None => return,
    };
    let pid = st.get("pid").and_then(|p| p.as_u64()).unwrap_or(0);
    let t = st.get("t").and_then(|t| t.as_f64()).unwrap_or(0.0);
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0);
    if pid == 0 || pid == std::process::id() as u64 || (now - t).abs() > 30.0 {
        return;
    }
    if is_gateway(pid, data) {
        eprintln!("p2p: stopping a leftover nimbus-p2p-gateway (pid {}) on this data folder", pid);
        kill(pid);
        std::thread::sleep(std::time::Duration::from_millis(300));
    }
    let _ = std::fs::remove_file(&file);
}

#[cfg(unix)]
fn is_gateway(pid: u64, data: &Path) -> bool {
    let out = std::process::Command::new("ps").args(["-o", "command=", "-p", &pid.to_string()]).output();
    let cmd = out.map(|o| String::from_utf8_lossy(&o.stdout).into_owned()).unwrap_or_default();
    cmd.contains("nimbus-p2p-gateway") && cmd.contains(&*data.to_string_lossy())
}

#[cfg(windows)]
fn is_gateway(pid: u64, _data: &Path) -> bool {
    let out = std::process::Command::new("tasklist").args(["/FI", &format!("PID eq {}", pid), "/FO", "CSV", "/NH"]).output();
    out.map(|o| String::from_utf8_lossy(&o.stdout).to_ascii_lowercase().contains("nimbus-p2p-gateway")).unwrap_or(false)
}

#[cfg(unix)]
fn kill(pid: u64) {
    let _ = std::process::Command::new("kill").args(["-TERM", &pid.to_string()]).status();
}

#[cfg(windows)]
fn kill(pid: u64) {
    let _ = std::process::Command::new("taskkill").args(["/PID", &pid.to_string(), "/F"]).status();
}

async fn start_inner(data: &Path, relays: Vec<String>, internal_port: u16, allowed: Arc<dyn Fn() -> bool + Send + Sync>) -> Result<String, String> {
    stop_stale_gateway(data);
    let key = load_or_create_key(data)?;
    let mut builder = Endpoint::builder(presets::N0).secret_key(key).alpns(vec![ALPN.to_vec()]);
    let mut custom: Vec<RelayUrl> = vec![];
    for r in &relays {
        custom.push(r.parse::<RelayUrl>().map_err(|_| format!("'{}' is not a relay address (expected https://…)", r))?);
    }
    if !custom.is_empty() {
        builder = builder.relay_mode(RelayMode::custom(custom));
    }
    let endpoint = builder.bind().await.map_err(|e| format!("Couldn't start the direct-connection service: {}", e))?;
    let id = endpoint.id().to_string();
    let _ = RUNNING.set(Running { endpoint: endpoint.clone(), id: id.clone(), custom_relays: relays, clients: Mutex::new(vec![]) });
    tokio::spawn(async move {
        while let Some(incoming) = endpoint.accept().await {
            let allowed = allowed.clone();
            tokio::spawn(async move {
                let conn = match incoming.await {
                    Ok(c) => c,
                    Err(_) => return,
                };
                let n = COUNTER.fetch_add(1, Ordering::Relaxed);
                if let Some(r) = RUNNING.get() {
                    if let Ok(mut cs) = r.clients.lock() {
                        cs.push(Client { n, id: conn.remote_id().to_string(), since: crate::util::now(), conn: conn.clone() });
                    }
                }
                while let Ok((send, recv)) = conn.accept_bi().await {
                    if !allowed() {
                        break;
                    }
                    tokio::spawn(tunnel(send, recv, internal_port));
                }
                if let Some(r) = RUNNING.get() {
                    if let Ok(mut cs) = r.clients.lock() {
                        cs.retain(|c| c.n != n);
                    }
                }
            });
        }
    });
    Ok(id)
}

// ---- HTTP endpoints (plugged in through routes.rs) ----

pub fn endpoints(c: &crate::routes::Ctx) -> Option<crate::http::Resp> {
    if !((c.get() && c.path == "/api/p2p/status") || (c.post() && c.path == "/api/p2p/settings")) {
        return None;
    }
    Some(crate::routes::ok(endpoints_inner(c)))
}

#[allow(unused_variables, clippy::all)]
fn endpoints_inner(c: &crate::routes::Ctx) -> Result<crate::http::Resp, String> {
    #[allow(unused_imports)]
    use crate::util::*;
    #[allow(unused_imports)]
    use serde_json::{json, Value};
    use crate::http::Resp;
    // Python's can_admin(): owner / admin (before accounts: this computer) - not members granted add rights
    let (app, req, a, path, can_manage) = (c.app, c.req, c.a, c.path, if c.a.active { c.settings_ok() } else { c.can_manage });
    let (owner, p) = (c.owner.clone(), c.p.clone());
    // server.py can_admin(): the settings permission once accounts exist (owner / admins), before that can_manage
    let can_manage = if a.active { a.can("settings") } else { can_manage };
    if c.get() {
        if path == "/api/p2p/status" {
            if !can_manage {
                return Ok(Resp::error(403, "Only the owner can see this."));
            }
            return Ok(Resp::json(&status(crate::p2p_enabled(&app.config)), 200));
        }
    }
    if c.post() {
        if path == "/api/p2p/settings" {
            // {enabled?, relays?}: saved to config.json; takes effect the next time the server starts
            if !can_manage || req.header("x-nimbus-via") == "p2p" {
                return Ok(Resp::error(403, "Only the owner can change this, on the server's own network."));
            }
            let body = crate::body_json(req, 10_000)?;
            let mut cfg = crate::load_config(&app.config);
            if !cfg.is_object() {
                cfg = json!({});
            }
            if !cfg["remote"].is_object() {
                cfg["remote"] = json!({});
            }
            if let Some(b) = body.get("enabled").and_then(|v| v.as_bool()) {
                cfg["remote"]["p2p"] = json!(b);
            }
            if let Some(Value::Array(a)) = body.get("relays") {
                let mut out: Vec<String> = vec![];
                for r in a.iter().take(8) {
                    let r = r.as_str().unwrap_or("").trim().to_string();
                    if !(r.starts_with("https://") || r.starts_with("http://")) || r.len() > 200 {
                        return Err("Relay addresses look like https://relay.example.com".into());
                    }
                    out.push(r);
                }
                cfg["remote"]["p2pRelays"] = json!(out);
            }
            crate::util::write_json(&app.config, &cfg).map_err(|e| e.to_string())?;
            let mut out = status(crate::p2p_enabled(&app.config));
            out["restartNeeded"] = json!(true);
            return Ok(Resp::json(&out, 200));
        }
    }
    Err("Unknown endpoint".into())
}
