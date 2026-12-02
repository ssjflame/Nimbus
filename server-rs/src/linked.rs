//! Linked devices: several Nimbus servers shown as ONE library. A port of server/linked.py; the wire protocol
//! (signed requests, tickets, the SPAKE2 / DH handshakes in linkpake.rs, the library export) is the same, so a Rust
//! server and a Python server link with each other.
//!
//! What a peer may do here (and nothing else): read this server's OWN library index and fetch the media, subtitles,
//! thumbnails, skip markers, black-bar data and on-the-fly conversions of files in it. Linked files appear under
//! /linked/<peer id>/... on the home server, which passes range requests through to the peer (`Resp` with a
//! streaming body).
//!
//! Hooks: `pre` runs before the sign-in gate (main.rs `handle_sync`), `endpoints` is in `routes::dispatch`,
//! `merge` is applied by `Library::scan`, `after` drops hidden linked titles from JSON answers, and
//! `parental::title_for_ref` asks `title_for_ref` about `linked:` ids.
use crate::accounts::Auth;
use crate::http::{Body, Req, Resp};
use crate::linkpake;
use crate::util::{hex, now, parse_qs, py_str, truthy};
use crate::App;
use regex::Regex;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::io::Read;
use std::path::PathBuf;
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};
use std::time::Duration;

pub const ID_PREFIX: &str = "linked:";
pub const URL_PREFIX: &str = "/linked/";
const URL_HEADS: [&str; 6] = ["/media/", "/subs/", "/api/thumb", "/api/epthumb", "/api/subtrack", "/api/stream/"];
const ID_KEYS: [&str; 5] = ["id", "videoPath", "key", "path", "video_rel"];
const CODE_TTL: f64 = 600.0;
const CODE_TRIES: u32 = 5;
const SKEW: f64 = 300.0;
const TICKET_MAX: f64 = 6.0 * 3600.0;
const MAX_PEERS: usize = 24;
const MAX_PENDING: usize = 8;
const PREV_FOR: f64 = TICKET_MAX + 3600.0;
const REKEY_EVERY: f64 = 30.0 * 86400.0;
const HS_TTL: f64 = 60.0;
const PEER_GET: [&str; 2] = ["/media/", "/subs/"];
const PEER_GET_EXACT: [&str; 9] = ["/api/thumb", "/api/epthumb", "/api/markers", "/api/bars", "/api/subs/list", "/api/subtrack", "/api/mediainfo", "/api/stream/qualities", "/api/subs/syncstatus"];
const PEER_POST_EXACT: [&str; 3] = ["/api/stream/start", "/api/stream/stop", "/api/bars/playing"];
const FORWARD_PARAMS: [&str; 4] = ["video", "id", "v", "path"];
const OLD_VERSION: &str = "Update Nimbus on the other device to the newest version, then link again.";

fn poll() -> f64 {
    std::env::var("NIMBUS_LINK_POLL").ok().and_then(|v| v.trim().parse::<f64>().ok()).filter(|v| *v > 0.0).unwrap_or(30.0)
}
fn online_for() -> f64 {
    (3.0 * poll() + 10.0).max(12.0)
}

fn re(cell: &'static OnceLock<Regex>, pat: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pat).expect("regex"))
}

fn stream_file_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"^/api/stream/([A-Za-z0-9_-]{16,40})/[A-Za-z0-9.-]{1,24}$")
}

// ---------------------------------------------------------------- state
struct Handshake {
    exp: f64,
    key: [u8; 32],
    info: Value,
    secret: String,
    code: String,
    digest: String,
}

#[derive(Clone)]
struct Export {
    etag: String,
    titles: Vec<Value>,
    denied: HashSet<String>,
    index: HashMap<String, String>,
}

#[derive(Default)]
struct St {
    state: Option<Value>,
    codes: HashMap<String, (f64, u32)>,
    handshakes: HashMap<String, Handshake>,
    claim_fail: HashMap<String, Vec<f64>>,
    base_ok: HashMap<String, (String, f64)>,
    seen: HashMap<String, f64>,
    libs: HashMap<String, (String, Vec<Value>)>,
    export: HashMap<String, (f64, Export)>,
    nearby_at: f64,
    nearby: Vec<Value>,
    nearby_busy: bool,
    misses: HashMap<String, u32>,
    polls: u64,
    stream_refs: HashMap<(String, String), String>,
    target_cache: HashMap<String, (f64, Value)>,
    me: Option<(f64, Value)>,
    free: Option<(f64, Option<u64>)>,
}

fn st() -> MutexGuard<'static, St> {
    static S: OnceLock<Mutex<St>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(St::default())).lock().unwrap_or_else(|e| e.into_inner())
}

static APP: OnceLock<Arc<App>> = OnceLock::new();

fn app() -> Option<&'static App> {
    APP.get().map(|a| a.as_ref())
}

fn data_dir() -> PathBuf {
    app().map(|a| a.data.clone()).unwrap_or_else(|| PathBuf::from("data"))
}

fn file() -> PathBuf {
    data_dir().join("linked.json")
}

/// linked.json, loaded on first use (the caller holds the lock)
fn load(s: &mut St) -> &mut Map<String, Value> {
    if s.state.is_none() {
        let mut v = std::fs::read(file()).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).unwrap_or(json!({}));
        if !v.is_object() {
            v = json!({});
        }
        for k in ["peers", "settings"] {
            if !v[k].is_object() {
                v[k] = json!({});
            }
        }
        s.state = Some(v);
    }
    s.state.as_mut().and_then(|v| v.as_object_mut()).expect("state")
}

fn save(s: &St) {
    let Some(v) = &s.state else { return };
    let f = file();
    let tmp = f.with_extension("tmp");
    if std::fs::write(&tmp, serde_json::to_vec(v).unwrap_or_default()).is_ok() {
        let _ = std::fs::rename(&tmp, &f);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(&f, std::fs::Permissions::from_mode(0o600));
        }
    }
}

fn peers_map(s: &mut St) -> &mut Map<String, Value> {
    load(s).get_mut("peers").and_then(|v| v.as_object_mut()).expect("peers")
}

fn lib_dir() -> PathBuf {
    let d = data_dir().join("linked");
    let _ = std::fs::create_dir_all(&d);
    d
}

fn settings() -> Value {
    let mut s = st();
    let x = load(&mut s)["settings"].clone();
    let dt = py_str(x.get("defaultTarget"));
    json!({"hideOffline": truthy(x.get("hideOffline")), "noDownloads": truthy(x.get("noDownloads")),
           "defaultTarget": if dt.is_empty() { "local".to_string() } else { dt }})
}

fn peers(status: Option<&str>) -> Vec<Value> {
    let mut s = st();
    peers_map(&mut s).values().filter(|p| status.map(|w| p["status"] == w).unwrap_or(true)).cloned().collect()
}

/// Whether any linked device is active (when none is, `merge` returns the scan unchanged).
pub fn any_active() -> bool {
    if app().is_none() {
        return false;
    }
    let mut s = st();
    peers_map(&mut s).values().any(active)
}

fn peer(pid: &str) -> Option<Value> {
    let mut s = st();
    peers_map(&mut s).get(pid).cloned()
}

fn s_of<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(|x| x.as_str()).unwrap_or("")
}

fn active(p: &Value) -> bool {
    p["status"] == "active"
}

// ---------------------------------------------------------------- who am I
fn port() -> u16 {
    std::env::var("PORT").ok().and_then(|p| p.parse().ok()).unwrap_or(8080)
}

fn my_info_fresh(fresh: bool) -> Value {
    if !fresh {
        if let Some((at, v)) = &st().me {
            if now() - at < 10.0 {
                return v.clone();
            }
        }
    }
    let info = app().map(|a| a.accounts.server_info()).unwrap_or(json!({}));
    let env_name = std::env::var("NIMBUS_LINK_NAME").unwrap_or_default();
    let name = if !env_name.is_empty() {
        env_name
    } else if truthy(info.get("name")) {
        py_str(info.get("name"))
    } else {
        "Nimbus".into()
    };
    let mut out = json!({"id": py_str(info.get("id")), "name": name, "urls": my_urls(), "v": 1});
    if truthy(info.get("fingerprint")) {
        out["fingerprint"] = info["fingerprint"].clone();
    }
    st().me = Some((now(), out.clone()));
    out
}

fn my_info() -> Value {
    my_info_fresh(false)
}

fn my_id() -> String {
    s_of(&my_info(), "id").to_string()
}

fn my_name() -> String {
    s_of(&my_info(), "name").to_string()
}

fn my_urls() -> Vec<String> {
    let mut out: Vec<String> = crate::remote::urls();
    for u in std::env::var("NIMBUS_LINK_URLS").unwrap_or_default().split(',') {
        if !u.trim().is_empty() {
            out.push(u.trim().to_string());
        }
    }
    out.push(format!("http://127.0.0.1:{}", port()));
    let mut uniq: Vec<String> = vec![];
    for u in out {
        if let Some(u) = clean_url(&u) {
            if !uniq.contains(&u) {
                uniq.push(u);
            }
        }
    }
    uniq.truncate(6);
    uniq
}

/// A peer's address: http(s)://host[:port] and nothing else (no path, query, user info).
fn clean_url(u: &str) -> Option<String> {
    if u.chars().count() > 200 {
        return None;
    }
    let u = u.trim();
    let (scheme, rest) = u.split_once("://")?;
    let scheme = scheme.to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return None;
    }
    if rest.contains('?') || rest.contains('#') || rest.contains('@') {
        return None;
    }
    let (netloc, path) = match rest.find('/') {
        Some(i) => (&rest[..i], &rest[i..]),
        None => (rest, ""),
    };
    if path != "" && path != "/" {
        return None;
    }
    let (host, port) = if let Some(r) = netloc.strip_prefix('[') {
        let (h, tail) = r.split_once(']')?;
        let port = match tail.strip_prefix(':') {
            Some(p) => Some(p),
            None if tail.is_empty() => None,
            None => return None,
        };
        (h.to_string(), port)
    } else {
        match netloc.rsplit_once(':') {
            Some((h, p)) => (h.to_string(), Some(p)),
            None => (netloc.to_string(), None),
        }
    };
    let port: Option<u32> = match port {
        Some("") => None,
        Some(p) => {
            if !p.bytes().all(|c| c.is_ascii_digit()) {
                return None;
            }
            let n: u32 = p.parse().ok()?;
            if n > 65535 {
                return None;
            }
            Some(n)
        }
        None => None,
    };
    let host = host.to_ascii_lowercase();
    static R: OnceLock<Regex> = OnceLock::new();
    if host.is_empty() || !re(&R, r"^[A-Za-z0-9.\-:]{1,120}$").is_match(&host) {
        return None;
    }
    let host = if host.contains(':') { format!("[{}]", host) } else { host };
    Some(match port {
        Some(p) if p != 0 => format!("{}://{}:{}", scheme, host, p),
        _ => format!("{}://{}", scheme, host),
    })
}

fn clean_urls(v: Option<&Value>) -> Vec<String> {
    let mut out: Vec<String> = vec![];
    for u in v.and_then(|x| x.as_array()).cloned().unwrap_or_default() {
        if let Some(u) = u.as_str().and_then(clean_url) {
            if !out.contains(&u) {
                out.push(u);
            }
        }
    }
    out.truncate(6);
    out
}

fn clean_text(s: &str, n: usize) -> String {
    let t: String = s.chars().filter(|c| (*c as u32) >= 0x20 && *c != '<' && *c != '>').collect();
    t.trim().chars().take(n).collect::<String>()
}

fn clean_peer_info(d: Option<&Value>) -> Result<Value, String> {
    let bad = || "That isn't a Nimbus server.".to_string();
    let d = d.filter(|v| v.is_object()).ok_or_else(bad)?;
    let pid = if truthy(d.get("id")) { py_str(d.get("id")) } else { String::new() };
    static R: OnceLock<Regex> = OnceLock::new();
    if !re(&R, r"^[A-Za-z0-9_-]{4,64}$").is_match(&pid) {
        return Err(bad());
    }
    let raw = if truthy(d.get("name")) { py_str(d.get("name")) } else { "Nimbus".into() };
    let mut name = clean_text(&raw, 60);
    if name.is_empty() {
        name = "Nimbus".into();
    }
    let fp = if truthy(d.get("fingerprint")) { py_str(d.get("fingerprint")).to_lowercase() } else { String::new() };
    static F: OnceLock<Regex> = OnceLock::new();
    let fp = if re(&F, r"^[0-9a-f:]{32,128}$").is_match(&fp) { fp } else { String::new() };
    Ok(json!({"id": pid, "name": name, "urls": clean_urls(d.get("urls")), "fingerprint": fp}))
}

/// json.dumps(v, separators=(",", ":")) exactly as Python writes it (non-ASCII as \u escapes)
fn py_json(v: &Value) -> String {
    let s = serde_json::to_string(v).unwrap_or_default();
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        if c.is_ascii() {
            out.push(c);
        } else {
            let mut buf = [0u16; 2];
            for u in c.encode_utf16(&mut buf) {
                out.push_str(&format!("\\u{:04x}", u));
            }
        }
    }
    out
}

fn info_digest(info: &Value) -> String {
    py_json(&json!([info.get("id").cloned().unwrap_or(Value::Null), info.get("name").cloned().unwrap_or(Value::Null),
                    info.get("urls").cloned().unwrap_or(Value::Null), info.get("fingerprint").cloned().unwrap_or(Value::Null)]))
}

// ---------------------------------------------------------------- signing
fn sig(secret: &str, parts: &[&str]) -> String {
    hex(&linkpake::hmac_sha256(secret.as_bytes(), parts.join("|").as_bytes()))
}

/// X-Nimbus-Link (older peers check this one) and X-Nimbus-Link2, which also covers the body: without it someone on
/// the path could swap a request's body (a re-key's public value, a download) under a valid signature. Both carry
/// the same fresh nonce; the receiver accepts each nonce once. Same as linked.py `_auth_headers`.
fn auth_headers(peer: &Value, method: &str, pathq: &str, data: &[u8]) -> (String, String) {
    let ts = (peer_now(s_of(peer, "id")) as i64).to_string();
    let nonce = crate::util::token_hex(8);
    let (me, m, sec) = (my_id(), method.to_uppercase(), s_of(peer, "secret"));
    let bh = hex(&Sha256::digest(data));
    (format!("{}.{}.{}.{}", me, ts, nonce, sig(sec, &["req", &m, pathq, &ts, &nonce])),
     format!("{}.{}.{}.{}", me, ts, nonce, sig(sec, &["req2", &m, pathq, &ts, &nonce, &bh])))
}

/// This device's idea of the time for link signatures and tickets (NIMBUS_TEST_CLOCK_SKEW: tests only, acts as a
/// device whose clock is off).
fn lnow() -> f64 {
    static SKEWED: std::sync::OnceLock<f64> = std::sync::OnceLock::new();
    now() + *SKEWED.get_or_init(|| std::env::var("NIMBUS_TEST_CLOCK_SKEW").ok().and_then(|v| v.trim().parse().ok()).unwrap_or(0.0))
}

/// Peer id -> seconds their clock is ahead of ours (learnt from a "clocks differ" answer).
fn clock_offsets() -> MutexGuard<'static, HashMap<String, f64>> {
    static OFF: std::sync::OnceLock<Mutex<HashMap<String, f64>>> = std::sync::OnceLock::new();
    OFF.get_or_init(Default::default).lock().unwrap_or_else(|e| e.into_inner())
}

fn peer_now(pid: &str) -> f64 {
    lnow() + clock_offsets().get(pid).copied().unwrap_or(0.0)
}

/// Seconds a known peer's signed request is off our clock, when that (and not the signature) is why it failed.
fn skewed(value: &str) -> Option<i64> {
    let parts: Vec<&str> = value.split('.').collect();
    if parts.len() != 4 {
        return None;
    }
    let d = parts[1].trim().parse::<i64>().ok()? as f64 - lnow();
    if d.abs() > SKEW && peer(parts[0]).is_some() { Some(d as i64) } else { None }
}

/// (peer id, nonce) -> when it was used: a signed request is accepted once.
fn nonce_fresh(pid: &str, nonce: &str) -> bool {
    static SEEN: std::sync::OnceLock<std::sync::Mutex<HashMap<(String, String), f64>>> = std::sync::OnceLock::new();
    let mut m = SEEN.get_or_init(Default::default).lock().unwrap_or_else(|e| e.into_inner());
    let t = now();
    if m.len() > 20000 || m.values().any(|&u| t - u > 4.0 * SKEW) {
        m.retain(|_, u| t - *u <= 2.0 * SKEW + 5.0);
    }
    let k = (pid.to_string(), nonce.to_string());
    if m.contains_key(&k) {
        return false;
    }
    m.insert(k, t);
    true
}

fn secrets_of(p: &Value) -> Vec<String> {
    let mut out = vec![];
    if truthy(p.get("secret")) {
        out.push(py_str(p.get("secret")));
    }
    let prev = &p["prev"];
    if prev.is_object() && truthy(prev.get("secret")) && prev["until"].as_f64().unwrap_or(0.0) > now() {
        out.push(py_str(prev.get("secret")));
    }
    out
}

/// The peer a signed request comes from and the key that signed it, or None. `v2` = the X-Nimbus-Link2 value (signs
/// the body too); once a peer has sent one it must always send one. Each nonce is accepted once.
fn check_header(value: &str, method: &str, pathq: &str, body: &[u8], v2: &str) -> Option<(Value, String)> {
    let parts: Vec<&str> = (if v2.is_empty() { value } else { v2 }).split('.').collect();
    if parts.len() != 4 {
        return None;
    }
    let (pid, ts, nonce, sg) = (parts[0], parts[1], parts[2], parts[3]);
    let p = peer(pid)?;
    let t: i64 = ts.trim().parse().ok()?;
    if (lnow() - t as f64).abs() > SKEW || !(8..=64).contains(&nonce.len()) {
        return None;
    }
    if v2.is_empty() && truthy(p.get("v2")) {
        return None; // this peer signs bodies: an unsigned body is someone else
    }
    let bh = hex(&Sha256::digest(body));
    let m = method.to_uppercase();
    for sec in secrets_of(&p) {
        let want = if v2.is_empty() { sig(&sec, &["req", &m, pathq, ts, nonce]) } else { sig(&sec, &["req2", &m, pathq, ts, nonce, &bh]) };
        if crate::util::ct_eq(sg, &want) {
            if !nonce_fresh(pid, nonce) {
                return None;
            }
            if !v2.is_empty() && !truthy(p.get("v2")) {
                let mut s = st();
                if let Some(q) = peers_map(&mut s).get_mut(pid) {
                    q["v2"] = json!(true);
                    save(&s);
                }
            }
            return Some((p, sec));
        }
    }
    None
}

fn make_ticket(p: &Value, path: &str, user: &str) -> String {
    let exp = ((peer_now(s_of(p, "id")) + TICKET_MAX) as i64).to_string();
    let secret = s_of(p, "secret");
    let uh = hex(&Sha256::digest(format!("{}|{}", secret, user).as_bytes()))[..10].to_string();
    let s = sig(secret, &["ticket", path, &exp, &uh]);
    format!("{}.{}.{}.{}", my_id(), exp, uh, &s[..40])
}

fn check_ticket(value: &str, path: &str) -> Option<Value> {
    let parts: Vec<&str> = value.split('.').collect();
    if parts.len() != 4 {
        return None;
    }
    let (pid, exp, uh, sg) = (parts[0], parts[1], parts[2], parts[3]);
    let p = peer(pid)?;
    if !active(&p) {
        return None;
    }
    let e: i64 = exp.trim().parse().ok()?;
    let t = lnow();
    if !(t < e as f64 && (e as f64) <= t + TICKET_MAX + SKEW) {
        return None;
    }
    for sec in secrets_of(&p) {
        if crate::util::ct_eq(sg, &sig(&sec, &["ticket", path, exp, uh])[..40]) {
            return Some(p);
        }
    }
    None
}

// ---------------------------------------------------------------- talking to a peer
/// Accepts exactly the certificate whose SHA-256 the peer gave when linking (self-signed, so no CA to check).
#[derive(Debug)]
struct PinCert {
    want: String,
    provider: Arc<rustls::crypto::CryptoProvider>,
}

impl rustls::client::danger::ServerCertVerifier for PinCert {
    fn verify_server_cert(
        &self,
        end_entity: &rustls::pki_types::CertificateDer<'_>,
        _intermediates: &[rustls::pki_types::CertificateDer<'_>],
        _server_name: &rustls::pki_types::ServerName<'_>,
        _ocsp_response: &[u8],
        _now: rustls::pki_types::UnixTime,
    ) -> Result<rustls::client::danger::ServerCertVerified, rustls::Error> {
        let got = hex(Sha256::digest(end_entity.as_ref()).as_slice());
        if !self.want.is_empty() && crate::util::ct_eq(&self.want, &got) {
            Ok(rustls::client::danger::ServerCertVerified::assertion())
        } else {
            Err(rustls::Error::General("certificate mismatch".into()))
        }
    }
    fn verify_tls12_signature(
        &self,
        message: &[u8],
        cert: &rustls::pki_types::CertificateDer<'_>,
        dss: &rustls::DigitallySignedStruct,
    ) -> Result<rustls::client::danger::HandshakeSignatureValid, rustls::Error> {
        rustls::crypto::verify_tls12_signature(message, cert, dss, &self.provider.signature_verification_algorithms)
    }
    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &rustls::pki_types::CertificateDer<'_>,
        dss: &rustls::DigitallySignedStruct,
    ) -> Result<rustls::client::danger::HandshakeSignatureValid, rustls::Error> {
        rustls::crypto::verify_tls13_signature(message, cert, dss, &self.provider.signature_verification_algorithms)
    }
    fn supported_verify_schemes(&self) -> Vec<rustls::SignatureScheme> {
        self.provider.signature_verification_algorithms.supported_schemes()
    }
}

fn agent(fingerprint: &str, secs: u64) -> ureq::Agent {
    let mut b = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(secs.clamp(1, 8)))
        .timeout_read(Duration::from_secs(secs))
        .timeout_write(Duration::from_secs(secs))
        .redirects(0);
    let want: String = fingerprint.to_lowercase().chars().filter(|c| c.is_ascii_hexdigit()).collect();
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    if let Ok(cfg) = rustls::ClientConfig::builder_with_provider(provider.clone()).with_safe_default_protocol_versions() {
        let cfg = cfg.dangerous().with_custom_certificate_verifier(Arc::new(PinCert { want, provider })).with_no_client_auth();
        b = b.tls_config(Arc::new(cfg));
    }
    b.build()
}

/// A response whatever its status (ureq treats 4xx / 5xx as errors); Err only when nothing answered.
fn send(req: ureq::Request, body: Option<&[u8]>) -> Result<ureq::Response, String> {
    let r = match body {
        Some(b) => req.send_bytes(b),
        None => req.call(),
    };
    match r {
        Ok(r) => Ok(r),
        Err(ureq::Error::Status(_, r)) => Ok(r),
        Err(e) => Err(e.to_string()),
    }
}

fn read_capped(r: ureq::Response, cap: usize) -> Vec<u8> {
    let mut buf = Vec::new();
    let _ = r.into_reader().take(cap as u64 + 1).read_to_end(&mut buf);
    buf
}

/// The server id answering at `base` (GET /api/ping only), or None.
fn probe(base: &str, fingerprint: &str, secs: u64) -> Option<String> {
    let r = send(agent(fingerprint, secs).get(&format!("{}/api/ping", base)).set("Accept", "application/json"), None).ok()?;
    if r.status() != 200 {
        return None;
    }
    let j: Value = serde_json::from_slice(&read_capped(r, 4096)).ok()?;
    Some(if truthy(j.get("id")) { py_str(j.get("id")) } else { String::new() })
}

/// A working address of this peer (checked by id), remembered for a minute.
fn base_of(p: &Value, fresh: bool) -> Option<String> {
    let pid = s_of(p, "id").to_string();
    let urls: Vec<String> = p["urls"].as_array().map(|a| a.iter().filter_map(|u| u.as_str().map(String::from)).collect()).unwrap_or_default();
    if !fresh {
        if let Some((u, at)) = st().base_ok.get(&pid).cloned() {
            if now() - at < 60.0 && urls.contains(&u) {
                return Some(u);
            }
        }
    }
    for u in &urls {
        if probe(u, s_of(p, "fingerprint"), 3).as_deref() == Some(pid.as_str()) {
            st().base_ok.insert(pid.clone(), (u.clone(), now()));
            return Some(u.clone());
        }
    }
    st().base_ok.remove(&pid);
    None
}

fn peer_label(p: &Value) -> String {
    let n = s_of(p, "name");
    if n.is_empty() { "that server".into() } else { n.to_string() }
}

/// Signed request to a peer.
fn open(p: &Value, method: &str, pathq: &str, body: Option<&Value>, headers: &[(String, String)], secs: u64) -> Result<ureq::Response, String> {
    let mut last = String::new();
    for attempt in 0..2 {
        let Some(base) = base_of(p, attempt == 1) else { break };
        let data = body.map(|b| serde_json::to_vec(b).unwrap_or_default());
        let mut res = Err(String::new());
        for clock_try in 0..2 {
            let (h1, h2) = auth_headers(p, method, pathq, data.as_deref().unwrap_or(b""));
            let mut rq = agent(s_of(p, "fingerprint"), secs)
                .request(method, &format!("{}{}", base, pathq))
                .set("X-Nimbus-Link", &h1)
                .set("X-Nimbus-Link2", &h2)
                .set("Accept-Encoding", "identity");
            for (k, v) in headers {
                rq = rq.set(k, v);
            }
            if data.is_some() {
                rq = rq.set("Content-Type", "application/json");
            }
            res = send(rq, data.as_deref());
            if let Ok(r) = &res {
                // their clock is off from ours: sign with their time and try again (once)
                if clock_try == 0 && r.status() == 401 {
                    if let Some(theirs) = r.header("X-Nimbus-Server-Time").and_then(|v| v.trim().parse::<f64>().ok()) {
                        let off = (theirs - lnow()).clamp(-10.0 * 365.0 * 86400.0, 10.0 * 365.0 * 86400.0);
                        clock_offsets().insert(s_of(p, "id").to_string(), off);
                        continue;
                    }
                }
            }
            break;
        }
        match res {
            Ok(r) => return Ok(r),
            Err(e) => {
                last = e;
                st().base_ok.remove(s_of(p, "id"));
            }
        }
    }
    Err(format!("can't reach {}{}", peer_label(p), if last.is_empty() { String::new() } else { format!(": {}", last) }))
}

fn call(p: &Value, method: &str, pathq: &str, body: Option<&Value>, secs: u64, cap: usize) -> Result<(u16, Value), String> {
    let r = open(p, method, pathq, body, &[], secs)?;
    let status = r.status();
    let data = read_capped(r, cap);
    if data.len() > cap {
        return Err("answer too large".into());
    }
    let j = if data.is_empty() { json!({}) } else { serde_json::from_slice(&data).unwrap_or(json!({})) };
    Ok((status, j))
}

fn post_plain(base: &str, path: &str, body: &Value, fingerprint: &str, secs: u64) -> Result<(u16, Value), String> {
    let data = serde_json::to_vec(body).unwrap_or_default();
    let r = send(agent(fingerprint, secs).post(&format!("{}{}", base, path)).set("Content-Type", "application/json"), Some(&data))?;
    let status = r.status();
    let j: Value = serde_json::from_slice(&read_capped(r, 1 << 20)).unwrap_or(json!({}));
    Ok((status, if j.is_object() { j } else { json!({}) }))
}

// ---------------------------------------------------------------- url helpers (Python's quoting)
fn quote_with(s: &str, safe: &[u8], plus: bool) -> String {
    let mut out = String::new();
    for &c in s.as_bytes() {
        if c.is_ascii_alphanumeric() || safe.contains(&c) {
            out.push(c as char);
        } else if plus && c == b' ' {
            out.push('+');
        } else {
            out.push_str(&format!("%{:02X}", c));
        }
    }
    out
}

fn quote_path(s: &str) -> String {
    quote_with(s, b"/%:@!$&'()*+,;=~-._", false)
}

fn quote_plus(s: &str) -> String {
    quote_with(s, b"_.-~", true)
}

/// urllib.parse.quote(s, safe="")
fn quote_all(s: &str) -> String {
    quote_with(s, b"_.-~", false)
}

/// urllib.parse.parse_qsl(q, keep_blank_values=True)
fn parse_qsl(q: &str) -> Vec<(String, String)> {
    let mut out = vec![];
    for part in q.split('&') {
        if part.is_empty() {
            continue;
        }
        let (k, v) = part.split_once('=').unwrap_or((part, ""));
        out.push((crate::util::percent_decode(k, true), crate::util::percent_decode(v, true)));
    }
    out
}

fn urlencode(q: &[(String, String)]) -> String {
    q.iter().map(|(k, v)| format!("{}={}", quote_plus(k), quote_plus(v))).collect::<Vec<_>>().join("&")
}

fn split_id(v: &str) -> Option<(String, String)> {
    let rest = v.strip_prefix(ID_PREFIX)?;
    let (pid, r) = rest.split_once('/')?;
    if pid.is_empty() || r.is_empty() {
        return None;
    }
    Some((pid.to_string(), r.to_string()))
}

// ---------------------------------------------------------------- this server's own library, for peers
fn quality(name: &str) -> String {
    static R: OnceLock<Regex> = OnceLock::new();
    match re(&R, r"(?i)\b(2160p|4k|uhd|1080p|720p|480p)\b").captures(name) {
        None => String::new(),
        Some(c) => {
            let q = c[1].to_lowercase();
            if q == "2160p" || q == "4k" || q == "uhd" { "4K".into() } else { q }
        }
    }
}

fn scope(d: Option<&Value>) -> Value {
    let d = d.filter(|v| v.is_object()).cloned().unwrap_or(json!({}));
    let clean = |v: &Value| -> Vec<Value> {
        v.as_array()
            .map(|a| a.iter().filter(|x| x.as_str().map(|s| !s.is_empty() && s.chars().count() < 600).unwrap_or(false)).take(5000).cloned().collect())
            .unwrap_or_default()
    };
    json!({"mode": if d["mode"] == "only" { "only" } else { "all" }, "exclude": clean(&d["exclude"]), "only": clean(&d["only"])})
}

fn sharing() -> Value {
    let mut s = st();
    let sh = load(&mut s).get("share").filter(|v| v.is_object()).cloned().unwrap_or(json!({}));
    let mut pm = Map::new();
    if let Some(o) = sh["peers"].as_object() {
        for (k, v) in o {
            if v.is_object() {
                pm.insert(k.clone(), scope(Some(v)));
            }
        }
    }
    json!({"all": scope(sh.get("all")), "peers": pm})
}

fn strs(v: &Value) -> Vec<String> {
    v.as_array().map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect()).unwrap_or_default()
}

fn title_ids(t: &Value) -> HashSet<String> {
    let mut ids: HashSet<String> = HashSet::new();
    ids.insert(py_str(t.get("id")));
    ids.extend(strs(&t["copies"]));
    ids.extend(strs(&t["merged"]));
    let roots = if truthy(t.get("roots")) { strs(&t["roots"]) } else { vec![t.get("root").and_then(|r| r.as_str()).unwrap_or("main").to_string()] };
    for r in roots {
        ids.insert(format!("root:{}", r));
    }
    ids.retain(|i| !i.is_empty());
    ids
}

fn allowed_by(sc: &Value, ids: &HashSet<String>) -> bool {
    if sc["mode"] == "only" && !strs(&sc["only"]).iter().any(|i| ids.contains(i)) {
        return false;
    }
    !strs(&sc["exclude"]).iter().any(|i| ids.contains(i))
}

fn is_shared(t: &Value, pid: &str, sh: &Value) -> bool {
    let ids = title_ids(t);
    allowed_by(&sh["all"], &ids) && (sh["peers"].get(pid).is_none() || allowed_by(&sh["peers"][pid], &ids))
}

fn local_titles() -> Vec<Value> {
    app().map(|a| a.lib.scan_local_shared().0["titles"].as_array().cloned().unwrap_or_default()).unwrap_or_default()
}

/// Own titles that have a file and are shared with this peer (never anything merged in from other peers).
fn export(pid: &str) -> Export {
    if let Some((at, v)) = st().export.get(pid) {
        if now() - at < 15.0 {
            return v.clone();
        }
    }
    let sh = sharing();
    let mut titles = vec![];
    let mut denied = HashSet::new();
    let mut index = HashMap::new();
    for t in local_titles() {
        let tid = py_str(t.get("id"));
        if let Some(vp) = t.get("videoPath").and_then(|v| v.as_str()) {
            index.insert(vp.to_string(), tid.clone());
        }
        for e in t["episodes"].as_array().cloned().unwrap_or_default() {
            if let Some(vp) = e.get("videoPath").and_then(|v| v.as_str()) {
                index.insert(vp.to_string(), tid.clone());
            }
        }
        if !truthy(t.get("available")) {
            continue;
        }
        if !is_shared(&t, pid, &sh) {
            denied.extend(title_ids(&t).into_iter().filter(|i| !i.starts_with("root:")));
            continue;
        }
        let mut t = t;
        if let Some(o) = t.as_object_mut() {
            for k in ["copies", "merged", "root", "roots", "rootName", "hiddenEpisodes", "featured"] {
                o.shift_remove(k);
            }
        }
        if t["type"] == "movie" && truthy(t.get("videoPath")) {
            let vp = py_str(t.get("videoPath"));
            if let Some(size) = app().and_then(|a| a.lib.resolve(&vp)).and_then(|p| std::fs::metadata(p).ok()).map(|m| m.len()) {
                t["size"] = json!(size);
            }
            t["quality"] = json!(quality(&vp));
        }
        titles.push(t);
    }
    let body = serde_json::to_vec(&titles).unwrap_or_default();
    let mut h = sha1::Sha1::new();
    sha1::Digest::update(&mut h, &body);
    let etag = hex(&sha1::Digest::finalize(h))[..20].to_string();
    let val = Export { etag, titles, denied, index };
    st().export.insert(pid.to_string(), (now(), val.clone()));
    val
}

/// False when any of these library paths belongs to a title this peer isn't given.
fn path_shared(pid: &str, rels: &[String]) -> bool {
    let ex = export(pid);
    if ex.denied.is_empty() {
        return true;
    }
    for r in rels {
        let r = r.trim_start_matches('/');
        if r.is_empty() {
            continue;
        }
        if ex.index.get(r).map(|i| ex.denied.contains(i)).unwrap_or(false) {
            return false;
        }
        if ex.denied.iter().any(|d| r == d || r.starts_with(&format!("{}/", d.trim_end_matches('/')))) {
            return false;
        }
    }
    true
}

fn request_rels(path: &str, query: &str) -> Vec<String> {
    let mut rels = vec![];
    for head in PEER_GET {
        if let Some(r) = path.strip_prefix(head) {
            rels.push(r.to_string());
        }
    }
    for (k, v) in parse_qsl(query) {
        if FORWARD_PARAMS.contains(&k.as_str()) || k == "title" {
            rels.push(v);
        }
    }
    rels
}

fn set_sharing(body: &Value) -> Result<Value, String> {
    let sc = if truthy(body.get("scope")) { py_str(body.get("scope")) } else { "all".into() };
    {
        let mut s = st();
        let stt = load(&mut s);
        if !stt.get("share").map(|v| v.is_object()).unwrap_or(false) {
            stt.insert("share".into(), json!({}));
        }
        let known = stt["peers"].get(&sc).is_some();
        let sh = stt.get_mut("share").expect("share");
        let mut cur = if sc == "all" {
            scope(sh.get("all"))
        } else {
            if !known {
                return Err("That device isn't linked.".into());
            }
            scope(sh["peers"].get(&sc))
        };
        if truthy(body.get("reset")) {
            cur = scope(None);
        }
        if body["mode"] == "all" || body["mode"] == "only" {
            cur["mode"] = body["mode"].clone();
        }
        for key in ["exclude", "only"] {
            if body[key].is_array() {
                cur[key] = scope(Some(&json!({ key: body[key].clone() })))[key].clone();
            }
        }
        let tgt = if cur["mode"] == "only" && body["list"] != "exclude" { "only" } else { "exclude" };
        if let Some(add) = body.get("add").and_then(|v| v.as_str()).filter(|s| !s.is_empty()) {
            let add: String = add.chars().take(600).collect();
            if !strs(&cur[tgt]).contains(&add) {
                cur[tgt].as_array_mut().expect("list").push(json!(add));
            }
        }
        if let Some(rm) = body.get("remove").and_then(|v| v.as_str()) {
            for key in ["exclude", "only"] {
                let kept: Vec<Value> = strs(&cur[key]).into_iter().filter(|x| x != rm).map(Value::String).collect();
                cur[key] = Value::Array(kept);
            }
        }
        if sc == "all" {
            sh["all"] = cur;
        } else {
            if !sh["peers"].is_object() {
                sh["peers"] = json!({});
            }
            sh["peers"][sc.as_str()] = cur;
        }
        save(&s);
        s.export.clear();
    }
    Ok(sharing_view())
}

fn sharing_view() -> Value {
    let mut names: Map<String, Value> = Map::new();
    for t in local_titles() {
        if truthy(t.get("available")) {
            let id = py_str(t.get("id"));
            names.insert(id.clone(), json!({"id": id, "title": t.get("title"), "type": t.get("type"), "year": t.get("year"),
                                            "root": t.get("root").cloned().unwrap_or(json!("main"))}));
        }
    }
    let mut folders: Map<String, Value> = Map::new();
    if let Some(a) = app() {
        for r in a.lib.roots() {
            let id = format!("root:{}", r.id);
            let name = if r.name.is_empty() { "Library".to_string() } else { r.name.clone() };
            folders.insert(id.clone(), json!({"id": id, "title": name, "type": "folder"}));
        }
    }
    let sh = sharing();
    let lab = |i: &str| -> Value {
        names.get(i).or_else(|| folders.get(i)).cloned().unwrap_or_else(|| json!({"id": i, "title": i.rsplit('/').next().unwrap_or(i), "type": "gone"}))
    };
    let view = |sc: &Value| -> Value {
        json!({"mode": sc["mode"], "exclude": strs(&sc["exclude"]).iter().map(|i| lab(i)).collect::<Vec<_>>(),
               "only": strs(&sc["only"]).iter().map(|i| lab(i)).collect::<Vec<_>>()})
    };
    let mut pv = Map::new();
    if let Some(o) = sh["peers"].as_object() {
        for (k, v) in o {
            pv.insert(k.clone(), view(v));
        }
    }
    let mut titles: Vec<Value> = names.values().cloned().collect();
    titles.sort_by_key(|t| py_str(t.get("title")).to_lowercase());
    json!({"all": view(&sh["all"]), "peers": pv, "titles": titles, "folders": folders.values().cloned().collect::<Vec<_>>()})
}

// ---------------------------------------------------------------- peers' libraries, merged in
fn xform(pid: &str, o: &Value, key: Option<&str>) -> Value {
    match o {
        Value::Object(m) => Value::Object(m.iter().map(|(k, v)| (k.clone(), xform(pid, v, Some(k.as_str())))).collect()),
        Value::Array(a) => Value::Array(a.iter().map(|v| xform(pid, v, key)).collect()),
        Value::String(s) if !s.is_empty() => {
            if URL_HEADS.iter().any(|h| s.starts_with(h)) {
                json!(format!("{}{}{}", URL_PREFIX, pid, s))
            } else if key.map(|k| ID_KEYS.contains(&k)).unwrap_or(false) && !(s.starts_with("http://") || s.starts_with("https://") || s.starts_with('/')) {
                json!(format!("{}{}/{}", ID_PREFIX, pid, s))
            } else {
                o.clone()
            }
        }
        _ => o.clone(),
    }
}

fn xform_urls(pid: &str, o: &Value) -> Value {
    match o {
        Value::Object(m) => Value::Object(m.iter().map(|(k, v)| (k.clone(), xform_urls(pid, v))).collect()),
        Value::Array(a) => Value::Array(a.iter().map(|v| xform_urls(pid, v)).collect()),
        Value::String(s) if URL_HEADS.iter().any(|h| s.starts_with(h)) => json!(format!("{}{}{}", URL_PREFIX, pid, s)),
        _ => o.clone(),
    }
}

fn set_lib(pid: &str, etag: &str, titles: &Value, store: bool) {
    let mut x = vec![];
    for t in titles.as_array().cloned().unwrap_or_default() {
        if t.is_object() && (t["type"] == "movie" || t["type"] == "show") && t["id"].is_string() && truthy(t.get("title")) {
            x.push(xform(pid, &t, None));
        }
    }
    st().libs.insert(pid.to_string(), (etag.to_string(), x));
    if store {
        let _ = std::fs::write(lib_dir().join(format!("{}.json", pid)), serde_json::to_vec(&json!({"etag": etag, "titles": titles})).unwrap_or_default());
    }
}

fn load_lib(pid: &str) {
    if st().libs.contains_key(pid) {
        return;
    }
    match std::fs::read(lib_dir().join(format!("{}.json", pid))).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()) {
        Some(j) => set_lib(pid, &py_str(j.get("etag")), &j["titles"], false),
        None => {
            st().libs.entry(pid.to_string()).or_insert((String::new(), vec![]));
        }
    }
}

fn online(pid: &str) -> bool {
    now() - st().seen.get(pid).copied().unwrap_or(0.0) < online_for()
}

fn src(t: &Value, server: &str, name: &str, on: bool) -> Value {
    let q = if truthy(t.get("quality")) { t["quality"].clone() } else { json!(quality(&py_str(t.get("videoPath")))) };
    json!({"server": server, "name": name, "online": on, "video": t.get("video"), "videoPath": t.get("videoPath"),
           "subtitles": if truthy(t.get("subtitles")) { t["subtitles"].clone() } else { json!([]) }, "native": t.get("native"),
           "quality": q, "size": t.get("size")})
}

fn to_int(v: Option<&Value>) -> Option<i64> {
    match v? {
        Value::Number(n) => n.as_i64().or_else(|| n.as_f64().map(|f| f as i64)),
        Value::String(s) => s.trim().parse().ok(),
        Value::Bool(b) => Some(*b as i64),
        _ => None,
    }
}

fn num(v: Option<&Value>) -> f64 {
    v.and_then(|x| x.as_f64()).unwrap_or(0.0)
}

/// Add every active peer's titles to a library scan result.
pub fn merge(mut val: Value) -> Value {
    if app().is_none() || !val.is_object() {
        return val;
    }
    let act = peers(Some("active"));
    if act.is_empty() {
        return val;
    }
    let me = my_info();
    let (me_id, me_name) = (s_of(&me, "id").to_string(), s_of(&me, "name").to_string());
    let hide = settings()["hideOffline"] == true;
    let hidden_all: HashSet<String> = hidden("all").into_iter().collect();
    let mut titles: Vec<Value> = val["titles"].as_array().cloned().unwrap_or_default();
    let mut by_tmdb: HashMap<(String, i64), usize> = HashMap::new();
    let mut by_name: HashMap<(String, String), Vec<usize>> = HashMap::new();
    let nk = |t: &Value| (py_str(t.get("type")), crate::library::nkey(&py_str(t.get("title"))));
    let index = |titles: &Vec<Value>, i: usize, by_tmdb: &mut HashMap<(String, i64), usize>, by_name: &mut HashMap<(String, String), Vec<usize>>| {
        let t = &titles[i];
        if truthy(t.get("tmdbId")) {
            if let Some(n) = to_int(t.get("tmdbId")) {
                by_tmdb.entry((py_str(t.get("type")), n)).or_insert(i);
            }
        }
        by_name.entry(nk(t)).or_default().push(i);
    };
    for i in 0..titles.len() {
        index(&titles, i, &mut by_tmdb, &mut by_name);
    }
    let find = |titles: &Vec<Value>, t: &Value, by_tmdb: &HashMap<(String, i64), usize>, by_name: &HashMap<(String, String), Vec<usize>>| -> Option<usize> {
        if truthy(t.get("tmdbId")) {
            if let Some(n) = to_int(t.get("tmdbId")) {
                if let Some(&i) = by_tmdb.get(&(py_str(t.get("type")), n)) {
                    return Some(i);
                }
            }
        }
        for &i in by_name.get(&nk(t)).map(|v| v.as_slice()).unwrap_or(&[]) {
            let c = &titles[i];
            if truthy(c.get("tmdbId")) && truthy(t.get("tmdbId")) && py_str(c.get("tmdbId")) != py_str(t.get("tmdbId")) {
                continue;
            }
            if !truthy(t.get("year")) || !truthy(c.get("year")) || py_str(t.get("year")) == py_str(c.get("year")) {
                return Some(i);
            }
        }
        None
    };
    let mut order: Vec<(bool, String, String, Value)> =
        act.iter().map(|p| (!online(s_of(p, "id")), s_of(p, "name").to_lowercase(), s_of(p, "id").to_string(), p.clone())).collect();
    order.sort_by(|a, b| (a.0, &a.1, &a.2).cmp(&(b.0, &b.1, &b.2)));
    for (_, _, pid, p) in order {
        let pname = if s_of(&p, "name").is_empty() { "Nimbus".to_string() } else { s_of(&p, "name").to_string() };
        let on = online(&pid);
        if hide && !on {
            continue;
        }
        if hidden_all.contains(&format!("peer:{}", pid)) {
            continue;
        }
        load_lib(&pid);
        let x = st().libs.get(&pid).map(|l| l.1.clone()).unwrap_or_default();
        for pt in x {
            if hidden_all.contains(&py_str(pt.get("id"))) {
                continue;
            }
            let home = find(&titles, &pt, &by_tmdb, &by_name);
            let Some(hi) = home else {
                let mut t = pt.clone();
                t["linked"] = json!(pid);
                t["servers"] = json!([{"id": pid, "name": pname, "online": on}]);
                if t["type"] == "movie" {
                    t["sources"] = json!([src(&t, &pid, &pname, on)]);
                } else if let Some(eps) = t.get_mut("episodes").and_then(|e| e.as_array_mut()) {
                    for e in eps {
                        e["server"] = json!(pid);
                        if !on {
                            e["offline"] = json!(true);
                        }
                    }
                }
                if !on {
                    t["serverOffline"] = json!(true);
                    t["available"] = json!(false);
                    if t["type"] == "movie" {
                        t["video"] = Value::Null;
                    }
                }
                titles.push(t);
                let i = titles.len() - 1;
                index(&titles, i, &mut by_tmdb, &mut by_name);
                continue;
            };
            let home = &mut titles[hi];
            if home.get("servers").is_none() {
                home["servers"] = if truthy(home.get("linked")) {
                    json!([])
                } else {
                    json!([{"id": me_id, "name": me_name, "online": true, "here": true}])
                };
            }
            if let Some(sv) = home["servers"].as_array_mut() {
                if !sv.iter().any(|s| s["id"] == pid.as_str()) {
                    sv.push(json!({"id": pid, "name": pname, "online": on}));
                }
            }
            if home["type"] == "movie" {
                if !truthy(home.get("sources")) {
                    home["sources"] = if truthy(home.get("video")) { json!([src(home, "local", &me_name, true)]) } else { json!([]) };
                }
                let s = src(&pt, &pid, &pname, on);
                if let Some(a) = home["sources"].as_array_mut() {
                    a.push(s);
                }
                let better = on && (!truthy(home.get("video")) || truthy(home.get("serverOffline")));
                if better {
                    for k in ["video", "videoPath", "subtitles", "native", "altVideos"] {
                        home[k] = pt.get(k).cloned().unwrap_or(Value::Null);
                    }
                    home["available"] = json!(true);
                    if let Some(o) = home.as_object_mut() {
                        o.shift_remove("serverOffline");
                        o.entry("linkedSource").or_insert(json!(pid));
                    }
                }
            } else {
                if !on {
                    continue;
                }
                let have: HashSet<(String, String)> = home["episodes"].as_array().map(|a| a.iter().map(|e| (py_str(e.get("season")), py_str(e.get("episode")))).collect()).unwrap_or_default();
                let mut add: Vec<Value> = pt["episodes"].as_array().map(|a| a.iter().filter(|e| !have.contains(&(py_str(e.get("season")), py_str(e.get("episode"))))).cloned().collect()).unwrap_or_default();
                for e in add.iter_mut() {
                    e["server"] = json!(pid);
                }
                if !add.is_empty() {
                    let mut eps: Vec<Value> = home["episodes"].as_array().cloned().unwrap_or_default();
                    eps.extend(add);
                    eps.sort_by(|a, b| {
                        let ka = (num(a.get("season")), num(a.get("episode")));
                        let kb = (num(b.get("season")), num(b.get("episode")));
                        ka.partial_cmp(&kb).unwrap_or(std::cmp::Ordering::Equal).then_with(|| py_str(a.get("id")).cmp(&py_str(b.get("id"))))
                    });
                    let mut seasons: Vec<Value> = vec![];
                    for e in &eps {
                        if let Some(s) = e.get("season").filter(|s| !s.is_null()) {
                            if !seasons.iter().any(|x| x.as_f64() == s.as_f64() && x == s) {
                                seasons.push(s.clone());
                            }
                        }
                    }
                    seasons.sort_by(|a, b| num(Some(a)).partial_cmp(&num(Some(b))).unwrap_or(std::cmp::Ordering::Equal));
                    home["episodes"] = Value::Array(eps);
                    home["seasons"] = Value::Array(seasons);
                    home["available"] = json!(true);
                    if let Some(o) = home.as_object_mut() {
                        o.shift_remove("serverOffline");
                    }
                    let (ha, pa) = (num(home.get("added")), num(pt.get("added")));
                    home["added"] = if pa > ha { pt["added"].clone() } else if truthy(home.get("added")) { home["added"].clone() } else { json!(0) };
                }
                for k in ["poster", "backdrop", "logo", "description"] {
                    if !truthy(home.get(k)) && truthy(pt.get(k)) {
                        home[k] = pt[k].clone();
                    }
                }
            }
        }
    }
    let rank = |q: &Value| match q.as_str().unwrap_or("") {
        "4K" => 4,
        "1080p" => 3,
        "720p" => 2,
        "480p" => 1,
        _ => 0,
    };
    for t in titles.iter_mut() {
        if t["type"] != "movie" || !truthy(t.get("sources")) {
            continue;
        }
        let mut srcs = t["sources"].as_array().cloned().unwrap_or_default();
        for v in srcs.iter_mut() {
            let q = if truthy(v.get("quality")) { py_str(v.get("quality")) } else { "Original".into() };
            v["label"] = json!(format!("{} · {}", q, py_str(v.get("name"))));
            v["here"] = json!(v["server"] == "local");
        }
        if !srcs.iter().any(|v| v["here"] == true && truthy(v.get("video"))) {
            let mut best: Option<&Value> = None;
            for v in srcs.iter().filter(|v| truthy(v.get("online")) && truthy(v.get("video"))) {
                let k = (rank(&v["quality"]), num(v.get("size")));
                if best.map(|b| { let kb = (rank(&b["quality"]), num(b.get("size"))); k.0 > kb.0 || (k.0 == kb.0 && k.1 > kb.1) }).unwrap_or(true) {
                    best = Some(v);
                }
            }
            if let Some(b) = best {
                if b.get("videoPath") != t.get("videoPath") {
                    for k in ["video", "videoPath", "subtitles", "native"] {
                        t[k] = b.get(k).cloned().unwrap_or(Value::Null);
                    }
                    t["available"] = json!(true);
                    if let Some(o) = t.as_object_mut() {
                        o.shift_remove("serverOffline");
                    }
                }
            }
        }
        for v in srcs.iter_mut() {
            let sel = truthy(v.get("videoPath")) && v.get("videoPath") == t.get("videoPath");
            v["selected"] = json!(sel);
        }
        t["sources"] = Value::Array(srcs.clone());
        t["versions"] = Value::Array(srcs);
    }
    val["titles"] = Value::Array(titles);
    val
}

/// Merged title that owns a linked id / file path (linked:<peer>/...). None when nothing matches.
pub fn title_for_ref(titles: &[Value], reference: &str) -> Option<Value> {
    let r = reference.split("/~show/").next().unwrap_or("").trim_end_matches('/');
    if !r.starts_with(ID_PREFIX) {
        return None;
    }
    let base_of = |c: &str| -> Option<String> {
        let (pid, rest) = split_id(c)?;
        let parts: Vec<&str> = rest.split('/').collect();
        if parts.len() >= 3 { Some(format!("{}{}/{}", ID_PREFIX, pid, parts[..parts.len() - 1].join("/"))) } else { None }
    };
    let mut best: Option<&Value> = None;
    let mut best_len: i64 = -1;
    for t in titles {
        let mut cands: Vec<(String, Option<String>)> = vec![];
        let tid = py_str(t.get("id")).split("/~show/").next().unwrap_or("").to_string();
        if tid.starts_with(ID_PREFIX) {
            cands.push((tid.clone(), Some(tid)));
        }
        for v in t["versions"].as_array().into_iter().flatten().chain(t["episodes"].as_array().into_iter().flatten()) {
            for k in ["videoPath", "id"] {
                if let Some(c) = v.get(k).and_then(|x| x.as_str()).filter(|c| c.starts_with(ID_PREFIX)) {
                    cands.push((c.to_string(), base_of(c)));
                }
            }
        }
        for (exact, base) in cands {
            if exact == r {
                return Some(t.clone());
            }
            if let Some(b) = base {
                if (r == b || r.starts_with(&format!("{}/", b))) && (b.len() as i64) > best_len {
                    best = Some(t);
                    best_len = b.len() as i64;
                }
            }
        }
    }
    best.cloned()
}

// ---------------------------------------------------------------- keeping peers fresh
/// Some(true/false): reached or not; None: they no longer know us.
fn hello(p: &Value) -> Option<bool> {
    let pid = s_of(p, "id").to_string();
    let (code, j) = match call(p, "GET", "/api/link/hello", None, 8, 64 << 20) {
        Ok(x) => x,
        Err(_) => return Some(false),
    };
    if code == 401 || code == 403 {
        return None;
    }
    if code != 200 || j["id"] != pid.as_str() {
        return Some(false);
    }
    let status;
    {
        let mut s = st();
        s.seen.insert(pid.clone(), now());
        let mut changed = false;
        let Some(q) = peers_map(&mut s).get_mut(&pid) else { return Some(true) };
        let urls = clean_urls(j.get("urls"));
        let name = clean_text(&py_str(j.get("name")), 60);
        let fp = py_str(j.get("fingerprint")).to_lowercase();
        if !urls.is_empty() && json!(urls) != q["urls"] {
            q["urls"] = json!(urls);
            changed = true;
        }
        if !name.is_empty() && json!(name) != q["name"] {
            q["name"] = json!(name);
            changed = true;
        }
        static F: OnceLock<Regex> = OnceLock::new();
        if re(&F, r"^[0-9a-f:]{32,128}$").is_match(&fp) && !truthy(q.get("fingerprint")) {
            q["fingerprint"] = json!(fp);
            changed = true;
        }
        if q["status"] == "pending-out" && j["status"] == "active" {
            q["status"] = json!("active");
            changed = true;
        }
        q["lastSeen"] = json!(now() as i64);
        status = py_str(q.get("status"));
        let _ = changed;
        save(&s);
    }
    if status == "active" {
        load_lib(&pid);
        let have = st().libs.get(&pid).map(|l| l.0.clone()).unwrap_or_default();
        if truthy(j.get("rev")) && py_str(j.get("rev")) != have {
            if let Some(q) = peer(&pid) {
                fetch_lib(&q);
            }
        }
    }
    Some(true)
}

fn fetch_lib(p: &Value) -> bool {
    let pid = s_of(p, "id").to_string();
    let etag = st().libs.get(&pid).map(|l| l.0.clone()).unwrap_or_default();
    let (code, j) = match call(p, "GET", &format!("/api/link/library?etag={}", quote_all(&etag)), None, 60, 64 << 20) {
        Ok(x) => x,
        Err(_) => return false,
    };
    if code != 200 || !j.is_object() {
        return false;
    }
    if !truthy(j.get("unchanged")) {
        let titles = if truthy(j.get("titles")) { j["titles"].clone() } else { json!([]) };
        set_lib(&pid, &py_str(j.get("etag")), &titles, true);
    }
    true
}

fn refresh(only: Option<&str>) {
    if only.is_none() {
        st().polls += 1;
    }
    let polls = st().polls;
    for p in peers(None) {
        let pid = s_of(&p, "id").to_string();
        if only.map(|o| o != pid).unwrap_or(false) {
            continue;
        }
        if p["status"] != "active" && p["status"] != "pending-out" {
            continue;
        }
        let miss = st().misses.get(&pid).copied().unwrap_or(0);
        if only.is_none() && miss > 5 && polls % (1u64 << (miss - 5).min(5)).min(20) != 0 {
            continue; // a device that stays off is asked less and less often (at most every 20 polls)
        }
        let r = hello(&p);
        st().misses.insert(pid.clone(), if r == Some(true) { 0 } else { (miss + 1).min(12) });
        if r.is_none() && now() - num(p.get("added")) > 20.0 {
            forget(&pid); // the other side unlinked (or declined)
        }
    }
}

fn forget(pid: &str) {
    {
        let mut s = st();
        if peers_map(&mut s).shift_remove(pid).is_some() {
            save(&s);
        }
        s.libs.remove(pid);
        s.seen.remove(pid);
        s.base_ok.remove(pid);
    }
    let _ = std::fs::remove_file(lib_dir().join(format!("{}.json", pid)));
}

fn kick(pid: &str) {
    let pid = pid.to_string();
    std::thread::spawn(move || refresh(Some(&pid)));
}

/// Started once from main.rs: remembers the app and keeps linked devices fresh in the background.
pub fn start(app: Arc<App>) {
    if APP.set(app).is_err() {
        return;
    }
    for p in peers(Some("active")) {
        load_lib(s_of(&p, "id"));
    }
    std::thread::Builder::new()
        .name("linked-servers".into())
        .spawn(|| loop {
            if !peers(None).is_empty() {
                refresh(None);
                rekey_due();
            }
            std::thread::sleep(Duration::from_secs_f64(poll()));
        })
        .ok();
    std::thread::Builder::new()
        .name("request-sync".into())
        .spawn(|| {
            let every = std::env::var("NIMBUS_REQ_SYNC").ok().and_then(|v| v.parse::<f64>().ok()).filter(|v| *v > 0.0).unwrap_or(30.0);
            loop {
                std::thread::sleep(Duration::from_secs_f64(every));
                crate::titlerequests::sync_outbox();
            }
        })
        .ok();
}

// ---------------------------------------------------------------- finding servers on the home network
/// Output of a command that may never end by itself (dns-sd -B): whatever it printed within `secs`.
fn run_for(exe: &str, args: &[&str], secs: f64) -> String {
    use std::process::{Command, Stdio};
    let Ok(mut child) = Command::new(exe).args(args).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn() else {
        return String::new();
    };
    let mut out = child.stdout.take();
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut b = Vec::new();
        if let Some(o) = out.as_mut() {
            let mut buf = [0u8; 4096];
            loop {
                match o.read(&mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => {
                        b.extend_from_slice(&buf[..n]);
                        let _ = tx.send(b.clone());
                    }
                }
            }
        }
    });
    let end = std::time::Instant::now() + Duration::from_secs_f64(secs);
    let mut last = Vec::new();
    loop {
        if let Ok(Some(_)) = child.try_wait() {
            while let Ok(b) = rx.recv_timeout(Duration::from_millis(200)) {
                last = b;
            }
            break;
        }
        if std::time::Instant::now() > end {
            let _ = child.kill();
            let _ = child.wait();
            while let Ok(b) = rx.try_recv() {
                last = b;
            }
            break;
        }
        while let Ok(b) = rx.try_recv() {
            last = b;
        }
        std::thread::sleep(Duration::from_millis(30));
    }
    String::from_utf8_lossy(&last).into_owned()
}

fn which(name: &str) -> bool {
    crate::remote::which(name).is_some()
}

fn mdns() -> Vec<String> {
    let mut out = vec![];
    if which("dns-sd") {
        static B: OnceLock<Regex> = OnceLock::new();
        static L: OnceLock<Regex> = OnceLock::new();
        static HP: OnceLock<Regex> = OnceLock::new();
        static TP: OnceLock<Regex> = OnceLock::new();
        let mut names: Vec<String> = vec![];
        for line in run_for("dns-sd", &["-B", "_nimbus._tcp", "local"], 2.0).lines() {
            if let Some(m) = re(&B, r"\s_nimbus\._tcp\.\s+(.+?)\s*$").captures(line) {
                if line.contains(" Add ") && !names.contains(&m[1].to_string()) {
                    names.push(m[1].to_string());
                }
            }
        }
        for n in names.iter().take(12) {
            let txt = run_for("dns-sd", &["-L", n, "_nimbus._tcp", "local"], 1.5);
            let Some(m) = re(&L, r"can be reached at\s+(\S+?)\.?:(\d+)").captures(&txt) else { continue };
            let host = m[1].to_string();
            let ip = std::net::ToSocketAddrs::to_socket_addrs(&(host.as_str(), 0)).ok().and_then(|mut a| a.find(|x| x.is_ipv4())).map(|a| a.ip().to_string()).unwrap_or(host);
            if let Some(h) = re(&HP, r"\bhttp=(\d+)").captures(&txt) {
                out.push(format!("http://{}:{}", ip, &h[1]));
            } else if let Some(t) = re(&TP, r"\btls=(\d+)").captures(&txt) {
                out.push(format!("https://{}:{}", ip, &t[1]));
            } else {
                out.push(format!("http://{}:{}", ip, &m[2]));
            }
        }
    } else if which("avahi-browse") {
        static HP: OnceLock<Regex> = OnceLock::new();
        for line in run_for("avahi-browse", &["-rptk", "_nimbus._tcp"], 3.0).lines() {
            let f: Vec<&str> = line.split(';').collect();
            if f.len() >= 9 && f[0] == "=" && f[2] == "IPv4" {
                let txt = if f.len() > 9 { f[9] } else { "" };
                let port = re(&HP, r"http=(\d+)").captures(txt).map(|c| c[1].to_string()).unwrap_or_else(|| f[8].to_string());
                out.push(format!("http://{}:{}", f[7], port));
            }
        }
    }
    out
}

fn info_at(base: &str) -> Option<Value> {
    if !base.starts_with("http://") {
        return None;
    }
    let r = send(agent("", 3).get(&format!("{}/api/link/info", base)).set("Accept", "application/json"), None).ok()?;
    if r.status() != 200 {
        return None;
    }
    let j: Value = serde_json::from_slice(&read_capped(r, 8192)).ok()?;
    if j.is_object() && truthy(j.get("link")) { clean_peer_info(Some(&j)).ok() } else { None }
}

fn discover() {
    let mut urls: Vec<String> = std::env::var("NIMBUS_LINK_DISCOVER").unwrap_or_default().split(',').map(|u| u.trim().to_string()).filter(|u| !u.is_empty()).collect();
    urls.extend(mdns());
    let me = my_id();
    let mut found: Vec<Value> = vec![];
    let mut seen: HashSet<String> = HashSet::new();
    for u in urls {
        let Some(u) = clean_url(&u) else { continue };
        if !seen.insert(u.clone()) {
            continue;
        }
        if let Some(info) = info_at(&u) {
            if info["id"] != me.as_str() && !found.iter().any(|f| f["id"] == info["id"]) {
                found.push(json!({"id": info["id"], "name": info["name"], "url": u}));
            }
        }
    }
    let mut s = st();
    s.nearby_at = now();
    s.nearby = found;
    s.nearby_busy = false;
}

fn nearby(wait: bool) -> Vec<Value> {
    let (start, first) = {
        let mut s = st();
        let stale = now() - s.nearby_at > 20.0;
        let first = s.nearby_at == 0.0;
        let start = stale && !s.nearby_busy;
        if start {
            s.nearby_busy = true;
        }
        (start, first)
    };
    if start {
        let (tx, rx) = std::sync::mpsc::channel::<()>();
        std::thread::spawn(move || {
            discover();
            let _ = tx.send(());
        });
        if wait || first {
            let _ = rx.recv_timeout(Duration::from_secs(if wait { 8 } else { 2 }));
        }
    }
    let known: HashSet<String> = peers(None).iter().map(|p| s_of(p, "id").to_string()).collect();
    st().nearby.iter().filter(|n| !known.contains(s_of(n, "id"))).cloned().collect()
}

// ---------------------------------------------------------------- linking
/// Linking needs the other server to reach this one: turn on home-network access if nothing is listening there.
fn reachable_for_peers() -> bool {
    if !crate::remote::urls().is_empty() {
        return false;
    }
    if !crate::remote::settings().lan {
        return crate::remote::set_settings(&json!({"lan": true})).is_ok();
    }
    false
}

fn new_code() -> Value {
    let opened = reachable_for_peers();
    my_info_fresh(true);
    let t = now();
    let code = {
        let mut s = st();
        s.codes.clear(); // one open code at a time: a claim never says which code it is for
        s.handshakes.clear();
        let mut b = [0u8; 4];
        b.copy_from_slice(&crate::util::random_bytes(4));
        let code = format!("{:06}", u32::from_be_bytes(b) % 1_000_000);
        s.codes.insert(code.clone(), (t + CODE_TTL, 0));
        code
    };
    let me = my_info();
    let urls = strs(&me["urls"]).join(",");
    let mut link = format!("nimbus://link?c={}&s={}&u={}", code, s_of(&me, "id"), quote_all(&urls));
    if truthy(me.get("fingerprint")) {
        link.push_str(&format!("&f={}", s_of(&me, "fingerprint")));
    }
    let mut out = json!({"code": format!("{} {}", &code[..3], &code[3..]), "expires": (t + CODE_TTL) as i64, "link": link, "openedLan": opened});
    if let Some(svg) = crate::qr::svg(&link) {
        out["qr"] = json!(svg);
    }
    out
}

fn limited(s: &mut St, ip: &str) -> bool {
    let t = now();
    let hits: Vec<f64> = s.claim_fail.get(ip).cloned().unwrap_or_default().into_iter().filter(|x| t - x < 300.0).collect();
    let n = hits.len();
    s.claim_fail.insert(ip.to_string(), hits);
    n >= 10
}

fn fail(s: &mut St, ip: &str) {
    s.claim_fail.entry(ip.to_string()).or_default().push(now());
}

/// check=true: linked without a code, so remember the 4-digit number both owners should compare.
fn add_peer(info: &Value, secret: &str, status: &str, check: bool) -> Result<(), String> {
    let me = my_id();
    let pid = s_of(info, "id").to_string();
    let mut s = st();
    let ps = peers_map(&mut s);
    if pid == me {
        return Err("That's this server.".into());
    }
    if !ps.contains_key(&pid) && ps.len() >= MAX_PEERS {
        return Err("That's the most servers you can link.".into());
    }
    let t = now() as i64;
    let mut p = json!({"id": pid, "name": info["name"], "urls": info["urls"], "fingerprint": info["fingerprint"], "secret": secret,
                       "status": status, "added": t, "p2p": "", "rekeyed": t});
    if check {
        p["check"] = json!(linkpake::sas(secret));
    }
    ps.insert(pid.clone(), p);
    save(&s);
    s.base_ok.remove(&pid);
    Ok(())
}

fn open_code(s: &mut St) -> Option<String> {
    let t = now();
    s.codes.retain(|_, v| v.0 >= t && v.1 < CODE_TRIES);
    s.codes.keys().next().cloned()
}

/// Addresses the other server gave, plus the one it actually came from (same port as its first address).
fn with_observed(urls: &[String], ip: &str) -> Vec<String> {
    let mut out = urls.to_vec();
    if let Some(first) = urls.first() {
        let (scheme, rest) = first.split_once("://").unwrap_or(("http", ""));
        let port = rest.rsplit_once(':').map(|x| x.1).filter(|p| p.bytes().all(|c| c.is_ascii_digit()) && !p.is_empty());
        if let (Some(port), false) = (port, ip.is_empty()) {
            let host = if ip.contains(':') { format!("[{}]", ip) } else { ip.to_string() };
            let u = format!("{}://{}:{}", scheme, host, port);
            if !out.contains(&u) {
                out.push(u);
            }
        }
    }
    out.truncate(6);
    out
}

fn bad_req(e: &str) -> (u16, Value) {
    (400, json!({"error": if e.contains("server") { e.to_string() } else { "Bad link request.".to_string() }}))
}

/// Unsigned: another device's owner typed the code this device is showing (SPAKE2, two steps).
fn claim(body: &Value, ip: &str) -> (u16, Value) {
    let wrong = || (403, json!({"error": "That code isn't right, or it has run out."}));
    let (info, secret) = {
        let mut s = st();
        if limited(&mut s, ip) {
            return (429, json!({"error": "Too many tries. Wait a few minutes."}));
        }
        if body.get("v") != Some(&json!(2)) {
            return (400, json!({"error": OLD_VERSION, "update": true}));
        }
        let t = now();
        s.handshakes.retain(|_, h| h.exp >= t);
        if truthy(body.get("hid")) {
            // ---- step 2
            let hs = s.handshakes.remove(&py_str(body.get("hid")));
            let ok = hs.as_ref().map(|h| crate::util::ct_eq(&py_str(body.get("mac")), &linkpake::mac(&h.key, &["client", &h.digest]))).unwrap_or(false);
            let Some(hs) = hs.filter(|_| ok) else {
                fail(&mut s, ip);
                return wrong();
            };
            if !s.codes.contains_key(&hs.code) {
                return wrong();
            }
            s.codes.remove(&hs.code);
            s.handshakes.clear();
            (hs.info, hs.secret)
        } else {
            // ---- step 1
            let Some(code) = open_code(&mut s) else {
                fail(&mut s, ip);
                return wrong();
            };
            if let Some(e) = s.codes.get_mut(&code) {
                e.1 += 1;
            }
            drop(s);
            let mut info = match clean_peer_info(body.get("peer")) {
                Ok(i) => i,
                Err(e) => return bad_req(&e),
            };
            let digest = info_digest(&info);
            info["urls"] = json!(with_observed(&strs(&info["urls"]), ip));
            let me = my_info();
            if info["id"] == me["id"] {
                return bad_req("That's this server.");
            }
            let (key, y) = match linkpake::spake_b(&code, &py_str(body.get("x")), s_of(&info, "id"), s_of(&me, "id")) {
                Ok(x) => x,
                Err(e) => return bad_req(&e),
            };
            let secret = crate::util::token_urlsafe(32);
            let (enc, tag) = linkpake::seal(&key, &secret);
            let hid = crate::util::token_urlsafe(12);
            let mine = clean_peer_info(Some(&me)).unwrap_or(json!({}));
            let mut s = st();
            if s.handshakes.len() >= 8 {
                s.handshakes.clear();
            }
            s.handshakes.insert(hid.clone(), Handshake { exp: t + HS_TTL, key, info, secret, code, digest });
            return (200, json!({"v": 2, "peer": me, "y": y, "hid": hid, "enc": enc, "tag": tag, "mac": linkpake::mac(&key, &["server", &info_digest(&mine)])}));
        }
    };
    if let Err(e) = add_peer(&info, &secret, "active", false) {
        return (400, json!({"error": e}));
    }
    kick(s_of(&info, "id"));
    (200, json!({"ok": true, "peer": my_info()}))
}

/// Unsigned: a device on the home network asks to link (its owner clicked Link). Plain DH + check number.
fn incoming(body: &Value, ip: &str, kind: &str) -> (u16, Value) {
    if !matches!(kind, "loopback" | "private" | "tailscale") {
        return (403, json!({"error": "Link requests only work on your home network. Use a link code instead."}));
    }
    if limited(&mut st(), ip) {
        return (429, json!({"error": "Too many tries. Wait a few minutes."}));
    }
    if body.get("v") != Some(&json!(2)) {
        return (400, json!({"error": OLD_VERSION, "update": true}));
    }
    let mut info = match clean_peer_info(body.get("peer")) {
        Ok(i) => i,
        Err(e) => return bad_req(&e),
    };
    let me = my_info();
    if info["id"] == me["id"] {
        return bad_req("That's this server.");
    }
    let (y, pubv) = linkpake::dh_start();
    let x = py_str(body.get("x"));
    let key = match linkpake::dh_key(&y, &x, "nimbus-link-dh", s_of(&info, "id"), s_of(&me, "id"), &x, &pubv) {
        Ok(k) => k,
        Err(e) => return bad_req(&e),
    };
    let secret = linkpake::secret_from(&key);
    info["urls"] = json!(with_observed(&strs(&info["urls"]), ip));
    let cur = {
        let mut s = st();
        let ps = peers_map(&mut s);
        let cur = ps.get(s_of(&info, "id")).cloned();
        if cur.as_ref().map(active).unwrap_or(false) {
            return (409, json!({"error": "These servers are already linked."}));
        }
        if cur.is_none() && ps.values().filter(|p| p["status"] == "pending-in").count() >= MAX_PENDING {
            fail(&mut s, ip);
            return (429, json!({"error": "Too many link requests are waiting on that server."}));
        }
        cur
    };
    if cur.map(|c| c["status"] == "pending-out").unwrap_or(false) {
        // both owners clicked Link: that's two approvals
        if let Err(e) = add_peer(&info, &secret, "active", true) {
            return bad_req(&e);
        }
        kick(s_of(&info, "id"));
        return (200, json!({"v": 2, "peer": me, "status": "active", "y": pubv}));
    }
    if let Err(e) = add_peer(&info, &secret, "pending-in", true) {
        return bad_req(&e);
    }
    (200, json!({"v": 2, "peer": me, "status": "pending", "y": pubv}))
}

/// This server's owner typed a code (or pasted a link) shown by another server.
fn join(body: &Value) -> Result<Value, String> {
    let text = py_str(body.get("code")).trim().to_string();
    let digits = |s: &str| s.chars().filter(|c| c.is_ascii_digit()).collect::<String>();
    let (mut urls, mut fp, mut want) = (vec![], String::new(), String::new());
    let code;
    if text.contains("nimbus://") || text.contains("?c=") {
        let t = text.replace("nimbus://link", "http://x/");
        let q = t.split_once('?').map(|x| x.1).unwrap_or("");
        let q = q.split('#').next().unwrap_or("");
        let qs = parse_qs(q, false);
        let first = |k: &str| qs.get(k).and_then(|v| v.first().cloned()).unwrap_or_default();
        code = digits(&first("c"));
        urls = clean_urls(Some(&json!(first("u").split(',').collect::<Vec<_>>())));
        fp = first("f");
        want = first("s");
    } else {
        code = digits(&text);
    }
    if code.chars().count() != 6 {
        return Err("Type the 6-digit code the other server is showing.".into());
    }
    reachable_for_peers();
    let me = my_info();
    let my = s_of(&me, "id").to_string();
    let mut tried = false;
    let mut cands = urls.clone();
    cands.extend(nearby(true).iter().map(|n| py_str(n.get("url"))));
    for base in cands {
        match probe(&base, &fp, 3) {
            None => continue,
            Some(id) if id.is_empty() || id == my => continue,
            _ => {}
        }
        tried = true;
        let (state, x) = linkpake::spake_start_a(&code);
        let Ok((code1, j)) = post_plain(&base, "/api/link/claim", &json!({"v": 2, "peer": me, "x": x}), &fp, 8) else { continue };
        if code1 == 400 && truthy(j.get("update")) {
            return Err(OLD_VERSION.into());
        }
        if code1 == 429 {
            return Err(if truthy(j.get("error")) { py_str(j.get("error")) } else { "Too many tries. Wait a few minutes.".into() });
        }
        if code1 != 200 || j.get("v") != Some(&json!(2)) {
            if code1 == 200 {
                return Err(OLD_VERSION.into());
            }
            continue;
        }
        let Ok(mut info) = clean_peer_info(j.get("peer")) else { continue };
        let Ok(key) = linkpake::spake_finish_a(&state, &x, &py_str(j.get("y")), &my, s_of(&info, "id")) else { continue };
        if !crate::util::ct_eq(&py_str(j.get("mac")), &linkpake::mac(&key, &["server", &info_digest(&info)])) {
            continue; // wrong code (or not the device that is showing it)
        }
        let Ok(secret) = linkpake::unseal(&key, &py_str(j.get("enc")), &py_str(j.get("tag"))) else { continue };
        if !want.is_empty() && info["id"] != want.as_str() {
            continue;
        }
        let mine = clean_peer_info(Some(&me)).unwrap_or(json!({}));
        let Ok((code2, _)) = post_plain(&base, "/api/link/claim", &json!({"v": 2, "hid": j.get("hid"), "mac": linkpake::mac(&key, &["client", &info_digest(&mine)])}), &fp, 8) else { continue };
        if code2 != 200 {
            continue;
        }
        let mut iu = strs(&info["urls"]);
        if !iu.contains(&base) {
            iu.insert(0, base.clone());
            iu.truncate(6);
            info["urls"] = json!(iu);
        }
        add_peer(&info, &secret, "active", false)?;
        let pid = s_of(&info, "id").to_string();
        st().seen.insert(pid.clone(), now());
        kick(&pid);
        return Ok(json!({"ok": true, "peer": peer(&pid).map(|p| public_peer(&p))}));
    }
    if !tried {
        return Err("Couldn't find the other server. Make sure both are on the same Wi-Fi with Nimbus open, or paste the link it shows under its code.".into());
    }
    Err("That code isn't right, or it has run out. Get a new one on the other server.".into())
}

/// This server's owner clicked Link on a server found on the home network.
fn connect(pid: &str) -> Result<Value, String> {
    let n = nearby(false).into_iter().find(|x| x["id"] == pid).ok_or("That server isn't on your network any more.")?;
    let (nurl, nname) = (py_str(n.get("url")), py_str(n.get("name")));
    reachable_for_peers();
    let me = my_info();
    let (x, pubv) = linkpake::dh_start();
    let (code, j) = post_plain(&nurl, "/api/link/request", &json!({"v": 2, "peer": me, "x": pubv}), "", 8).map_err(|_| format!("Couldn't reach {}.", nname))?;
    if code == 400 && truthy(j.get("update")) {
        return Err(OLD_VERSION.into());
    }
    if code != 200 {
        return Err(if truthy(j.get("error")) { py_str(j.get("error")) } else { format!("{} didn't accept the request.", nname) });
    }
    if j.get("v") != Some(&json!(2)) {
        return Err(OLD_VERSION.into());
    }
    let mut info = clean_peer_info(j.get("peer"))?;
    if info["id"] != pid {
        return Err("A different device answered. Try again.".into());
    }
    let y = py_str(j.get("y"));
    let key = linkpake::dh_key(&x, &y, "nimbus-link-dh", s_of(&me, "id"), s_of(&info, "id"), &pubv, &y).map_err(|_| format!("{} sent a bad answer.", nname))?;
    let secret = linkpake::secret_from(&key);
    let mut iu = strs(&info["urls"]);
    if !iu.contains(&nurl) {
        iu.insert(0, nurl.clone());
        iu.truncate(6);
        info["urls"] = json!(iu);
    }
    add_peer(&info, &secret, if j["status"] == "active" { "active" } else { "pending-out" }, true)?;
    kick(pid);
    Ok(json!({"ok": true, "peer": peer(pid).map(|p| public_peer(&p))}))
}

// ---------------------------------------------------------------- changing the link key from time to time
fn rekey(pid: &str) -> Result<Value, String> {
    let p = peer(pid).filter(active).ok_or("That device isn't linked.")?;
    let me = my_id();
    let (x, pubv) = linkpake::dh_start();
    let used = py_str(p.get("secret"));
    let (code, j) = call(&p, "POST", "/api/link/rekey", Some(&json!({"x": pubv})), 10, 64 << 20).map_err(|e| format!("Couldn't reach that device ({}).", e))?;
    if code != 200 || !j.is_object() {
        return Err(format!("{} didn't agree a new key (is it up to date?).", if s_of(&p, "name").is_empty() { "That device" } else { s_of(&p, "name") }));
    }
    let y = py_str(j.get("y"));
    let key = linkpake::dh_key(&x, &y, "nimbus-link-rekey", &me, pid, &pubv, &y).map_err(|_| "Bad answer while changing the key.".to_string())?;
    if !crate::util::ct_eq(&py_str(j.get("mac")), &sig(&used, &["rekey", &pubv, &y])) {
        return Err("Bad answer while changing the key.".into());
    }
    set_key(pid, &linkpake::secret_from(&key), &used);
    Ok(json!({"ok": true}))
}

fn set_key(pid: &str, new: &str, old: &str) {
    let mut s = st();
    let Some(p) = peers_map(&mut s).get_mut(pid) else { return };
    if p["secret"] != new {
        if !old.is_empty() && old != new {
            p["prev"] = json!({"secret": old, "until": (now() + PREV_FOR) as i64});
        }
        p["secret"] = json!(new);
    }
    p["rekeyed"] = json!(now() as i64);
    save(&s);
}

fn rekey_answer(p: &Value, used: &str, body: &Value) -> Result<Value, String> {
    let (y, pubv) = linkpake::dh_start();
    let xs = py_str(body.get("x"));
    let key = linkpake::dh_key(&y, &xs, "nimbus-link-rekey", s_of(p, "id"), &my_id(), &xs, &pubv)?;
    set_key(s_of(p, "id"), &linkpake::secret_from(&key), used);
    Ok(json!({"y": pubv, "mac": sig(used, &["rekey", &xs, &pubv])}))
}

fn rekey_due() {
    let me = my_id();
    for p in peers(Some("active")) {
        let pid = s_of(&p, "id").to_string();
        let since = if truthy(p.get("rekeyed")) { num(p.get("rekeyed")) } else { num(p.get("added")) };
        if me.as_str() < pid.as_str() && online(&pid) && now() - since > REKEY_EVERY && rekey(&pid).is_err() {
            let mut s = st();
            if let Some(q) = peers_map(&mut s).get_mut(&pid) {
                q["rekeyed"] = json!((now() - REKEY_EVERY + 86400.0) as i64); // try again tomorrow
                save(&s);
            }
        }
    }
}

fn approve(pid: &str) -> Result<Value, String> {
    {
        let mut s = st();
        let p = peers_map(&mut s).get_mut(pid).filter(|p| p["status"] == "pending-in").ok_or("That request is no longer waiting.")?;
        p["status"] = json!("active");
        save(&s);
    }
    reachable_for_peers();
    kick(pid);
    Ok(json!({"ok": true}))
}

fn remove(pid: &str) -> Result<Value, String> {
    let p = peer(pid).ok_or("That server isn't linked.")?;
    if p["status"] == "active" || p["status"] == "pending-out" {
        let q = p.clone();
        std::thread::spawn(move || {
            let _ = call(&q, "POST", "/api/link/unlink", Some(&json!({})), 6, 1 << 20);
        });
    }
    forget(pid);
    Ok(json!({"ok": true}))
}

fn set_settings(body: &Value) -> Value {
    {
        let mut s = st();
        let x = load(&mut s).get_mut("settings").expect("settings");
        if body.get("hideOffline").is_some() {
            x["hideOffline"] = json!(truthy(body.get("hideOffline")));
        }
        if body.get("noDownloads").is_some() {
            x["noDownloads"] = json!(truthy(body.get("noDownloads")));
        }
        if let Some(d) = body.get("defaultTarget").and_then(|v| v.as_str()) {
            let d: String = d.chars().take(80).collect();
            x["defaultTarget"] = json!(if d.is_empty() { "local".to_string() } else { d });
        }
        save(&s);
    }
    settings()
}

fn public_peer(p: &Value) -> Value {
    let pid = s_of(p, "id").to_string();
    let base = st().base_ok.get(&pid).map(|b| b.0.clone()).unwrap_or_default();
    let mut via = "offline";
    let on = online(&pid);
    if on && active(p) {
        let host = base.split_once("://").map(|x| x.1).unwrap_or("");
        let host = if let Some(h) = host.strip_prefix('[') { h.split(']').next().unwrap_or("").to_string() } else { host.rsplit_once(':').map(|x| x.0).unwrap_or(host).to_string() };
        let kind = if host.is_empty() {
            "public"
        } else {
            match std::net::ToSocketAddrs::to_socket_addrs(&(host.as_str(), 0)).ok().and_then(|mut a| a.next()) {
                Some(a) => crate::remote::classify(&a.ip().to_string()),
                None => "public",
            }
        };
        via = match kind {
            "loopback" | "private" => "lan",
            "tailscale" => "tailscale",
            _ => "internet",
        };
    }
    load_lib(&pid);
    let (films, shows) = {
        let s = st();
        let x = s.libs.get(&pid).map(|l| l.1.as_slice()).unwrap_or(&[]);
        (x.iter().filter(|t| t["type"] == "movie").count(), x.iter().filter(|t| t["type"] == "show").count())
    };
    let g = p.get("grants").filter(|v| v.is_object()).cloned().unwrap_or(json!({}));
    let free = st().target_cache.get(&pid).map(|t| t.1["free"].clone()).unwrap_or(Value::Null);
    let pending = p["status"] == "pending-in" || p["status"] == "pending-out";
    json!({"id": pid, "name": p.get("name"), "status": p.get("status"), "online": on, "via": via,
           "grants": {"add": truthy(g.get("add")), "delete": truthy(g.get("delete")), "users": strs(&g["users"]),
                      "requests": g.get("requests") != Some(&Value::Bool(false))},
           "free": free, "films": films, "shows": shows, "lastSeen": p.get("lastSeen"), "added": p.get("added"),
           "check": if pending { p.get("check").cloned().unwrap_or(Value::Null) } else { Value::Null }})
}

fn status() -> Value {
    let ps: Vec<Value> = peers(None).iter().map(public_peer).collect();
    let info = my_info();
    let mut me = json!({"id": info["id"], "name": info["name"]});
    let mine = local_titles();
    me["films"] = json!(mine.iter().filter(|t| t["type"] == "movie" && truthy(t.get("available"))).count());
    me["shows"] = json!(mine.iter().filter(|t| t["type"] == "show" && truthy(t.get("available"))).count());
    me["free"] = json!(free_space());
    let urls = my_urls();
    json!({"me": me, "activity": activity(),
           "peers": ps.iter().filter(|p| p["status"] == "active" || p["status"] == "pending-out").cloned().collect::<Vec<_>>(),
           "requests": ps.iter().filter(|p| p["status"] == "pending-in").cloned().collect::<Vec<_>>(),
           "nearby": nearby(false), "settings": settings(),
           "reachable": urls.len() > 1 || !std::env::var("NIMBUS_LINK_URLS").unwrap_or_default().is_empty()})
}

fn is_loop_url(u: &str) -> bool {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"^https?://(127\.|localhost|\[::1\])").is_match(u)
}

fn selftest() -> Value {
    let mut checks: Vec<Value> = vec![];
    let mut add = |key: &str, ok: bool, title: String, fix: &str| {
        checks.push(json!({"key": key, "ok": ok, "title": title, "fix": if ok { "" } else { fix }}));
    };
    let rs = crate::remote::settings();
    let lan_on = rs.lan || rs.mode == "tailscale" || rs.mode == "portforward";
    let urls: Vec<String> = my_urls().into_iter().filter(|u| !is_loop_url(u)).collect();
    add("lan", lan_on || !urls.is_empty(), "This device accepts connections from your home Wi-Fi".into(),
        "Turn on “Also allow devices on my home Wi-Fi” under Remote access (linking does this for you when you ask for a code).");
    add("address", !urls.is_empty(), format!("This device has an address other devices can use{}", urls.first().map(|u| format!(": {}", u)).unwrap_or_default()),
        "Connect this device to your Wi-Fi or network cable. If it is connected, quit and reopen Nimbus.");
    let tool = which("dns-sd") || which("avahi-browse");
    add("discovery", tool, "This device can look for others on the network".into(),
        "This system has no network-discovery tool. Link with a code instead and paste the link shown under it.");
    if tool && !urls.is_empty() {
        let found = mdns();
        let port_of = |u: &str| u.rsplit_once(':').map(|x| x.1.to_string()).unwrap_or_default();
        let ports: HashSet<String> = urls.iter().map(|u| port_of(u)).collect();
        let seen_self = found.iter().any(|f| ports.contains(&port_of(f)));
        add("announce", seen_self, "This device is announcing itself on the network".into(),
            "Your Mac's firewall may be blocking Nimbus: System Settings → Network → Firewall → Options → allow incoming connections for Nimbus. Then quit and reopen Nimbus.");
    }
    let others = nearby(true);
    let names: Vec<String> = others.iter().take(3).map(|o| py_str(o.get("name"))).collect();
    add("others", !others.is_empty() || !peers(None).is_empty(),
        format!("Another Nimbus device is visible{}", if names.is_empty() { String::new() } else { format!(": {}", names.join(", ")) }),
        "Open Nimbus on the other device and check both are on the same Wi-Fi (not a guest network, and not one on mobile data or a VPN). Some routers stop devices seeing each other (“client isolation”): link with a code and paste the link shown under it, or use Tailscale.");
    let act = peers(Some("active"));
    if !act.is_empty() {
        let off: Vec<String> = act.iter().filter(|p| !online(s_of(p, "id"))).map(|p| if s_of(p, "name").is_empty() { "A device".to_string() } else { s_of(p, "name").to_string() }).collect();
        let fix = format!("{} {} not answering. Check it is switched on with Nimbus open; its films stay listed and come back by themselves.",
                          off.iter().take(3).cloned().collect::<Vec<_>>().join(", "), if off.len() == 1 { "is" } else { "are" });
        add("peers", off.is_empty(), "Linked devices are answering".into(), &fix);
    }
    let ok = checks.iter().all(|c| c["ok"] == true);
    json!({"ok": ok, "checks": checks})
}

// ---------------------------------------------------------------- hiding linked titles (receiving side)
fn who(a: &Auth) -> String {
    match &a.user {
        Some(u) if !u.id.is_empty() => format!("u:{}", u.id),
        _ => "local".into(),
    }
}

fn hidden(sc: &str) -> Vec<String> {
    let mut s = st();
    strs(&load(&mut s).get("hidden").cloned().unwrap_or(json!({}))[sc])
}

fn set_hidden(sc: &str, body: &Value, on: bool) -> Result<(), String> {
    let key = if let Some(p) = body.get("peer").and_then(|v| v.as_str()).filter(|s| !s.is_empty()) {
        format!("peer:{}", p.chars().take(80).collect::<String>())
    } else if let Some(i) = body.get("id").and_then(|v| v.as_str()).filter(|s| s.starts_with(ID_PREFIX)) {
        i.chars().take(700).collect()
    } else {
        String::new()
    };
    let mut s = st();
    let stt = load(&mut s);
    if !stt.get("hidden").map(|v| v.is_object()).unwrap_or(false) {
        stt.insert("hidden".into(), json!({}));
    }
    let hd = stt.get_mut("hidden").expect("hidden");
    let mut cur = strs(&hd[sc]);
    if !on && truthy(body.get("all")) {
        cur.clear();
    } else if key.is_empty() {
        return Err("Only titles from linked devices can be hidden this way.".into());
    } else if on && !cur.contains(&key) {
        cur.push(key);
    } else if !on {
        cur.retain(|k| *k != key);
    }
    let n = cur.len();
    if n > 3000 {
        cur.drain(..n - 3000);
    }
    hd[sc] = json!(cur);
    save(&s);
    Ok(())
}

fn hidden_view(sc: &str, admin: bool) -> Value {
    let pn: HashMap<String, String> = peers(None).iter().map(|p| (s_of(p, "id").to_string(), s_of(p, "name").to_string())).collect();
    let mut names: HashMap<String, Value> = HashMap::new();
    for (_, (_, x)) in st().libs.iter() {
        for t in x {
            names.insert(py_str(t.get("id")), json!({"title": t.get("title"), "type": t.get("type"), "year": t.get("year")}));
        }
    }
    let view = |keys: Vec<String>| -> Vec<Value> {
        keys.into_iter()
            .map(|k| {
                if let Some(pid) = k.strip_prefix("peer:") {
                    let n = pn.get(pid).filter(|n| !n.is_empty()).cloned().unwrap_or_else(|| "a device that's no longer linked".into());
                    json!({"key": k, "peer": pid, "title": format!("Everything on {}", n), "type": "device"})
                } else {
                    let pid = split_id(&k).map(|x| x.0).unwrap_or_default();
                    let mut v = names.get(&k).cloned().unwrap_or_else(|| json!({"title": k.rsplit('/').next().unwrap_or(&k)}));
                    v["key"] = json!(k);
                    v["id"] = json!(k);
                    v["device"] = json!(pn.get(&pid).cloned().unwrap_or_default());
                    v
                }
            })
            .collect()
    };
    json!({"mine": view(hidden(sc)), "everyone": if admin { view(hidden("all")) } else { vec![] }})
}

/// Runs on every JSON answer: drop linked titles this person has hidden from their own view.
pub fn after(req: &Req, a: &Auth, resp: Resp) -> Resp {
    if !req.path.starts_with("/api/") || req.path.starts_with("/api/link/") || st().state.is_none() && !file().exists() {
        return resp;
    }
    let is_json = resp.headers.iter().any(|(k, v)| k.eq_ignore_ascii_case("content-type") && v.starts_with("application/json"));
    if !is_json {
        return resp;
    }
    let hs: HashSet<String> = hidden(&who(a)).into_iter().collect();
    if hs.is_empty() {
        return resp;
    }
    let Body::Bytes(data) = &resp.body else { return resp };
    let Ok(v) = serde_json::from_slice::<Value>(data) else { return resp };
    fn gone(t: &Value, hs: &HashSet<String>) -> bool {
        t.is_object() && (t["id"].as_str().map(|i| hs.contains(i)).unwrap_or(false) || (truthy(t.get("linked")) && hs.contains(&format!("peer:{}", py_str(t.get("linked"))))))
    }
    fn walk(o: Value, depth: u32, hs: &HashSet<String>) -> Value {
        if depth > 5 {
            return o;
        }
        match o {
            Value::Array(a) => Value::Array(a.into_iter().filter(|x| !gone(x, hs)).map(|x| walk(x, depth + 1, hs)).collect()),
            Value::Object(m) => Value::Object(m.into_iter().map(|(k, v)| (k, if v.is_array() || v.is_object() { walk(v, depth + 1, hs) } else { v })).collect()),
            x => x,
        }
    }
    let out = walk(v, 0, &hs);
    Resp { status: resp.status, headers: resp.headers, body: Body::Bytes(serde_json::to_vec(&out).unwrap_or_default().into()) }
}

// ---------------------------------------------------------------- downloading onto another linked device
fn free_space() -> Option<u64> {
    if let Some((at, v)) = st().free {
        if now() - at < 10.0 {
            return v;
        }
    }
    let root = app().map(|a| a.lib.roots().first().map(|r| r.path.clone()).unwrap_or_default()).unwrap_or_default();
    let v = crate::remote::run_cmd("df", &["-Pk", &root.to_string_lossy()], 5).and_then(|(_, out, _)| {
        out.lines().nth(1).and_then(|l| l.split_whitespace().nth(3)).and_then(|n| n.parse::<u64>().ok()).map(|k| k * 1024)
    });
    st().free = Some((now(), v));
    v
}

fn set_grant(body: &Value) -> Result<Value, String> {
    let pid = py_str(body.get("id"));
    {
        let mut s = st();
        let p = peers_map(&mut s).get_mut(&pid).filter(|p| active(p)).ok_or("That device isn't linked.")?;
        let mut g = p.get("grants").filter(|v| v.is_object()).cloned().unwrap_or(json!({}));
        if let Some(us) = body.get("users").and_then(|v| v.as_array()) {
            let mut seen: Vec<String> = vec![];
            for u in us {
                let u = clean_text(&py_str(Some(u)), 60);
                if !u.is_empty() && !seen.iter().any(|x| x.to_lowercase() == u.to_lowercase()) {
                    seen.push(u);
                }
            }
            seen.truncate(50);
            g["users"] = json!(seen);
        }
        g["add"] = json!(truthy(g.get("users")));
        if let Some(b) = body.get("requests").and_then(|v| v.as_bool()) {
            g["requests"] = json!(b); // may people on that device ask for titles here? (on by default)
        }
        g["delete"] = json!(false); // linked people can never delete or change files here
        p["grants"] = g;
        save(&s);
    }
    Ok(json!({"ok": true, "peer": peer(&pid).map(|p| public_peer(&p))}))
}

fn target_info(p: &Value) -> Value {
    let g = p.get("grants").filter(|v| v.is_object()).cloned().unwrap_or(json!({}));
    let nd = settings()["noDownloads"] == true;
    json!({"name": my_name(), "add": truthy(g.get("users")) && !nd, "delete": false, "users": strs(&g["users"]), "free": free_space(), "noDownloads": nd,
           "requests": takes_requests(p)})
}

/// People on a linked device may ask for titles here unless this device's owner switched that off for it.
/// A request is only a question: nothing reaches the library until someone here approves it.
fn takes_requests(p: &Value) -> bool {
    active(p) && p.get("grants").and_then(|g| g.get("requests")) != Some(&Value::Bool(false))
}

/// This server's name (for "Send to" lists).
pub fn server_name() -> String {
    if app().is_none() {
        return String::new();
    }
    my_name()
}

/// Linked servers this person may send a title request to. Offline ones are listed too: the request waits.
pub fn request_targets() -> Vec<Value> {
    if app().is_none() {
        return vec![];
    }
    let mut out = vec![];
    for p in peers(Some("active")) {
        let pid = s_of(&p, "id").to_string();
        let on = online(&pid);
        let t = if on { peer_target(&p) } else { st().target_cache.get(&pid).map(|x| x.1.clone()).unwrap_or(json!({"requests": true})) };
        if t.get("requests") != Some(&Value::Bool(false)) {
            out.push(json!({"id": pid, "name": if truthy(p.get("name")) { p["name"].clone() } else { json!("Linked server") }, "online": on}));
        }
    }
    out
}

/// (status, json) from a linked server; (0, {}) when it can't be reached.
pub fn peer_call(pid: &str, method: &str, path: &str, body: Option<&Value>) -> (u16, Value) {
    let p = match peer(pid) {
        Some(p) if active(&p) => p,
        _ => return (403, json!({"error": "That device isn't linked any more."})),
    };
    call(&p, method, path, body, 10, 1 << 20).unwrap_or((0, json!({})))
}

fn log(kind: &str, kw: Value) {
    let mut s = st();
    let stt = load(&mut s);
    if !stt.get("activity").map(|v| v.is_array()).unwrap_or(false) {
        stt.insert("activity".into(), json!([]));
    }
    let a = stt.get_mut("activity").and_then(|v| v.as_array_mut()).expect("activity");
    let mut e = kw;
    e["kind"] = json!(kind);
    e["at"] = json!(now() as i64);
    a.push(e);
    let n = a.len();
    if n > 200 {
        a.drain(..n - 200);
    }
    save(&s);
}

fn activity() -> Vec<Value> {
    let mut s = st();
    let a = load(&mut s).get("activity").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    a.into_iter().rev().take(30).collect()
}

fn magnet_ok(m: &str) -> bool {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"^magnet:\?xt=urn:bt(?:ih|mh):[A-Za-z0-9]{20,80}(?:&[^\s\x00-\x1f]{0,4000})?$").is_match(m)
}

/// Give a download to this computer's own torrent app.
fn hand_over(magnet: Option<&str>, torrent: Option<&[u8]>) -> Result<(), String> {
    let target = if let Some(t) = torrent {
        if !t.starts_with(b"d") || !t.windows(6).any(|w| w == b"4:info") || t.len() > 5 * 1024 * 1024 {
            return Err("That isn't a valid .torrent file.".into());
        }
        let folder = data_dir().join("torrents");
        let _ = std::fs::create_dir_all(&folder);
        let mut h = sha1::Sha1::new();
        sha1::Digest::update(&mut h, t);
        let f = folder.join(format!("linked-{}.torrent", &hex(&sha1::Digest::finalize(h))[..16]));
        std::fs::write(&f, t).map_err(|e| e.to_string())?;
        f.to_string_lossy().into_owned()
    } else {
        match magnet.filter(|m| magnet_ok(m)) {
            Some(m) => m.to_string(),
            None => return Err("That isn't a magnet link.".into()),
        }
    };
    if let Ok(test) = std::env::var("NIMBUS_LINK_OPEN_LOG") {
        if !test.is_empty() {
            use std::io::Write;
            let mut fh = std::fs::OpenOptions::new().create(true).append(true).open(test).map_err(|e| e.to_string())?;
            let _ = writeln!(fh, "{}", target);
            return Ok(());
        }
    }
    let opener = if cfg!(target_os = "macos") { "open" } else { "xdg-open" };
    std::process::Command::new(opener).arg(&target).stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null()).spawn().map(|_| ()).map_err(|_| format!("Couldn't open the torrent app on {}.", my_name()))
}

fn receive_grab(p: &Value, body: &Value) -> (u16, Value) {
    let g = p.get("grants").filter(|v| v.is_object()).cloned().unwrap_or(json!({}));
    let user = body.get("user").filter(|v| v.is_object()).cloned().unwrap_or(json!({}));
    let uname: String = {
        let raw = if truthy(user.get("name")) { py_str(user.get("name")) } else { "someone".into() };
        raw.chars().filter(|c| (*c as u32) >= 0x20 && *c != '<' && *c != '>').take(60).collect()
    };
    let title: String = py_str(body.get("title")).chars().filter(|c| (*c as u32) >= 0x20 && *c != '<' && *c != '>').take(200).collect();
    let dev = s_of(p, "name").to_string();
    if !active(p) || !truthy(g.get("users")) {
        log("add-refused", json!({"device": dev, "user": uname, "title": title, "why": "not allowed"}));
        return (403, json!({"error": format!("{} hasn't allowed downloads from this device.", my_name())}));
    }
    if settings()["noDownloads"] == true {
        return (403, json!({"error": format!("{} doesn't store downloads.", my_name())}));
    }
    if !strs(&g["users"]).iter().any(|u| u.to_lowercase() == uname.to_lowercase()) {
        log("add-refused", json!({"device": dev, "user": uname, "title": title, "why": "person not allowed"}));
        return (403, json!({"error": format!("{} only takes downloads from certain people on {}.", my_name(), dev)}));
    }
    let torrent = if truthy(body.get("torrent")) {
        match crate::avatars::b64_strict(&py_str(body.get("torrent"))) {
            Some(b) => Some(b),
            None => return (400, json!({"error": "That isn't a valid .torrent file."})),
        }
    } else {
        None
    };
    let magnet = py_str(body.get("magnet"));
    if let Err(e) = hand_over(if torrent.is_none() { Some(magnet.as_str()) } else { None }, torrent.as_deref()) {
        return (400, json!({"error": e}));
    }
    let role: String = py_str(user.get("role")).chars().take(20).collect();
    log("add", json!({"device": dev, "user": uname, "role": role, "title": title}));
    (200, json!({"ok": true, "device": my_name()}))
}

fn peer_target(p: &Value) -> Value {
    let pid = s_of(p, "id").to_string();
    if let Some((at, v)) = st().target_cache.get(&pid).cloned() {
        if now() - at < 30.0 {
            return v;
        }
    }
    let (code, j) = call(p, "GET", "/api/link/target", None, 6, 1 << 20).unwrap_or((0, json!({})));
    let ok = code == 200;
    let val = json!({"add": ok && truthy(j.get("add")), "free": if ok { j.get("free").cloned().unwrap_or(Value::Null) } else { Value::Null },
                     "users": if ok { strs(&j["users"]).iter().map(|u| u.to_lowercase()).collect::<Vec<_>>() } else { vec![] },
                     "delete": ok && truthy(j.get("delete")),
                     "requests": if ok { j.get("requests") != Some(&Value::Bool(false)) } else { st().target_cache.get(&pid).map(|x| x.1.get("requests") != Some(&Value::Bool(false))).unwrap_or(true) }});
    st().target_cache.insert(pid, (now(), val.clone()));
    val
}

fn user_name(a: &Auth) -> Value {
    match &a.user {
        Some(u) if !u.name.is_empty() => json!({"id": u.id, "name": u.name, "role": u.role}),
        _ => json!({"id": "", "name": "owner", "role": "owner"}),
    }
}

fn targets(c: &crate::routes::Ctx) -> Value {
    let stg = settings();
    let nd = stg["noDownloads"] == true;
    let whoami = user_name(c.a);
    let me_name = py_str(whoami.get("name")).to_lowercase();
    let mut out: Vec<Value> = vec![];
    if c.can_manage && !nd {
        out.push(json!({"id": "local", "name": my_name(), "here": true, "free": free_space()}));
    }
    for p in peers(Some("active")) {
        if !online(s_of(&p, "id")) {
            continue;
        }
        let t = peer_target(&p);
        if t["add"] == true && strs(&t["users"]).contains(&me_name) {
            out.push(json!({"id": p["id"], "name": p.get("name"), "here": false, "free": t["free"]}));
        }
    }
    let dt = py_str(stg.get("defaultTarget"));
    let default = if out.iter().any(|t| t["id"] == dt.as_str()) { dt } else { out.first().map(|t| py_str(t.get("id"))).unwrap_or_default() };
    json!({"targets": out, "default": default, "noDownloads": nd})
}

fn send_grab(c: &crate::routes::Ctx, body: &Value) -> Result<Value, (u16, String)> {
    let pid = py_str(body.get("target"));
    let e400 = |m: &str| (400u16, m.to_string());
    if pid == "local" || !targets(c)["targets"].as_array().map(|a| a.iter().any(|t| t["id"] == pid.as_str())).unwrap_or(false) {
        return Err(e400("You can't save downloads to that device. Its owner has to allow you by name first."));
    }
    let p = peer(&pid).ok_or_else(|| e400("That device isn't linked."))?;
    let title: String = py_str(body.get("title")).chars().take(200).collect();
    let mut out = json!({"user": user_name(c.a), "title": title});
    if let Some(m) = body.get("magnet").and_then(|v| v.as_str()).filter(|s| !s.is_empty()) {
        if !magnet_ok(m) {
            return Err(e400("That isn't a magnet link."));
        }
        out["magnet"] = json!(m);
    } else if body.get("grab").and_then(|v| v.as_str()).map(|s| !s.is_empty()).unwrap_or(false) {
        // a Prowlarr result: the Rust port's grab opens the torrent here, so it can't be passed on yet
        return Err(e400("Couldn't fetch that release."));
    } else {
        return Err(e400("Nothing to download."));
    }
    let label = if s_of(&p, "name").is_empty() { "that device".to_string() } else { s_of(&p, "name").to_string() };
    let (code, j) = call(&p, "POST", "/api/link/grab", Some(&out), 30, 1 << 20).map_err(|_| e400(&format!("Couldn't reach {}.", label)))?;
    if code != 200 {
        if code == 403 {
            st().target_cache.remove(&pid);
            return Err((403, if truthy(j.get("error")) { py_str(j.get("error")) } else { "That device didn't allow it.".into() }));
        }
        return Err(e400(&if truthy(j.get("error")) { py_str(j.get("error")) } else { "That device couldn't take the download.".into() }));
    }
    log("sent", json!({"device": p.get("name"), "user": out["user"]["name"], "title": out["title"]}));
    Ok(json!({"ok": true, "device": p.get("name")}))
}

// ---------------------------------------------------------------- HTTP: before sign-in is checked
fn body_of(req: &Req, cap: usize) -> Result<Value, String> {
    if req.body.is_empty() {
        return Ok(json!({}));
    }
    if req.body.len() > cap {
        return Err("Too large".into());
    }
    let v: Value = serde_json::from_slice(&req.body).map_err(|_| "Bad JSON".to_string())?;
    Ok(if v.is_object() { v } else { json!({}) })
}

fn peer_allowed(method: &str, path: &str) -> bool {
    match method {
        "GET" | "HEAD" => PEER_GET.iter().any(|h| path.starts_with(h)) || PEER_GET_EXACT.contains(&path) || stream_file_re().is_match(path),
        "POST" => PEER_POST_EXACT.contains(&path),
        _ => false,
    }
}

pub enum Pre {
    /// answered here
    Done(Resp),
    /// a linked device's signed request (or an app's ticket) for a file it may have: skip the sign-in gate
    Peer,
    /// not ours: carry on as usual
    No,
}

/// The raw path + query as the client sent it (what requests are signed over); main.rs keeps it in this header.
pub const RAW_PQ: &str = "x-nimbus-raw-pq";

/// First thing for every request (main.rs `handle_sync`), before the sign-in gate.
pub fn pre(app: &App, req: &Req) -> Pre {
    let path = req.path.as_str();
    let method = if req.method == "HEAD" { "GET" } else { req.method.as_str() };
    let sg = req.header("x-nimbus-link");
    let sg2 = req.header("x-nimbus-link2");
    if !sg.is_empty() || !sg2.is_empty() {
        let raw = req.header(RAW_PQ);
        let pq = if raw.is_empty() { if req.query.is_empty() { path.to_string() } else { format!("{}?{}", path, req.query) } } else { raw.to_string() };
        // POST /api/upload arrives spooled to a file (main.rs): sign over it like any small body (Python reads up to 9 MB)
        let spooled: Vec<u8> = match req.header("x-nimbus-spool") {
            f if !f.is_empty() && req.method == "POST" && std::fs::metadata(f).map(|m| m.len() <= 9 * 1024 * 1024).unwrap_or(false) => std::fs::read(f).unwrap_or_default(),
            _ => Vec::new(),
        };
        let body: &[u8] = if req.method != "POST" { b"" } else if req.has_header("x-nimbus-spool") { &spooled } else { &req.body };
        let Some((p, used)) = check_header(sg, method, &pq, body, sg2) else {
            if let Some(d) = skewed(if sg2.is_empty() { sg } else { sg2 }) {
                let t = (lnow() as i64).to_string();
                let mut r = Resp::json(&json!({"error": format!("This device's clock and that one's are {} minutes apart.", d.abs() / 60), "link": "clock", "serverTime": lnow() as i64}), 401);
                r.headers.push(("X-Nimbus-Server-Time".into(), t));
                return Pre::Done(r);
            }
            return Pre::Done(Resp::json(&json!({"error": "These servers aren't linked.", "link": "unknown"}), 401));
        };
        if path == "/api/link/rekey" && method == "POST" && active(&p) {
            return Pre::Done(match body_of(req, 64 * 1024).and_then(|b| rekey_answer(&p, &used, &b)) {
                Ok(v) => Resp::json(&v, 200),
                Err(_) => Resp::error(400, "Bad request."),
            });
        }
        if path.starts_with("/api/link/") {
            return Pre::Done(peer_api(req, &p, method, path));
        }
        if !active(&p) || !peer_allowed(method, path) {
            return Pre::Done(Resp::error(403, "Linked devices can't do that."));
        }
        let mut rels = request_rels(path, &req.query);
        if method == "POST" {
            if let Ok(jb) = serde_json::from_slice::<Value>(&req.body) {
                for k in FORWARD_PARAMS {
                    if let Some(s) = jb.get(k).and_then(|v| v.as_str()) {
                        rels.push(s.to_string());
                    }
                }
            }
        }
        if !path_shared(s_of(&p, "id"), &rels) {
            return Pre::Done(Resp::error(403, "That title isn't shared with this device."));
        }
        return Pre::Peer;
    }
    let q = parse_qs(&req.query, false);
    if let Some(lt) = q.get("lt") {
        let tp = if method == "GET" && path.starts_with("/media/") { check_ticket(&lt[0], path) } else { None };
        let ok = tp.map(|p| path_shared(s_of(&p, "id"), &[path["/media/".len()..].to_string()])).unwrap_or(false);
        if !ok {
            return Pre::Done(Resp::error(403, "That link has run out."));
        }
        return Pre::Peer;
    }
    if path == "/api/link/info" && method == "GET" {
        let me = my_info();
        return Pre::Done(Resp::json(&json!({"id": me["id"], "name": me["name"], "link": true}), 200));
    }
    if method == "POST" && (path == "/api/link/claim" || path == "/api/link/request") {
        let body = match body_of(req, 64 * 1024) {
            Ok(b) => b,
            Err(e) => return Pre::Done(Resp::error(400, &e)),
        };
        let (code, out) = if path == "/api/link/claim" { claim(&body, &req.peer) } else { incoming(&body, &req.peer, crate::remote::classify(&req.peer)) };
        let _ = app;
        return Pre::Done(Resp::json(&out, code));
    }
    Pre::No
}

/// What main.rs passes the sign-in gate for a request `pre` let through.
pub fn peer_auth() -> Auth {
    Auth { active: false, local: false, user: None, device: None, loopback: false }
}

fn peer_api(req: &Req, p: &Value, method: &str, path: &str) -> Resp {
    let pid = s_of(p, "id").to_string();
    if path == "/api/link/hello" && method == "GET" {
        let me = my_info();
        let mut out = json!({"id": me["id"], "name": me["name"], "urls": me["urls"], "fingerprint": me.get("fingerprint").cloned().unwrap_or(json!("")),
                             "status": if active(p) { "active" } else { "pending" }});
        if active(p) {
            out["rev"] = json!(export(&pid).etag);
            st().seen.insert(pid.clone(), now()); // they reached us: they're up
        }
        return Resp::json(&out, 200);
    }
    if path == "/api/link/unlink" && method == "POST" {
        forget(&pid);
        return Resp::json(&json!({"ok": true}), 200);
    }
    if !active(p) {
        return Resp::error(403, "This link hasn't been approved yet.");
    }
    if path == "/api/link/target" && method == "GET" {
        return Resp::json(&target_info(p), 200);
    }
    if path == "/api/link/grab" && method == "POST" {
        let (code, out) = match body_of(req, 8 * 1024 * 1024) {
            Ok(b) => receive_grab(p, &b),
            Err(e) => (400, json!({"error": e})),
        };
        return Resp::json(&out, code);
    }
    if path == "/api/link/treq" && method == "POST" {
        // one of their people asks for a title here / takes it back / asks how it's going
        let b = match body_of(req, 64 * 1024) {
            Ok(b) if b.is_object() => b,
            _ => return Resp::error(400, "Bad request."),
        };
        if b["action"] == "create" && !takes_requests(p) {
            log("request-refused", json!({"device": p.get("name"), "user": clean_text(&py_str(b.get("name")), 60), "title": clean_text(&py_str(b.get("title")), 200)}));
            return Resp::error(403, &format!("{} doesn't take requests from {}.", my_name(), peer_label(p)));
        }
        let (code, out) = match app() {
            Some(a) => crate::titlerequests::peer_receive(a, &pid, &py_str(p.get("name")), &b),
            None => (503, json!({"error": "Not ready."})),
        };
        return Resp::json(&out, code);
    }
    if path == "/api/link/library" && method == "GET" {
        let ex = export(&pid);
        let have = crate::util::qs_first(&req.query, "etag");
        return Resp::json(&if have == ex.etag { json!({"etag": ex.etag, "unchanged": true}) } else { json!({"etag": ex.etag, "titles": ex.titles}) }, 200);
    }
    Resp::error(403, "Linked servers can't do that.")
}

// ---------------------------------------------------------------- HTTP: after sign-in (people using this server)
fn parental_ok(c: &crate::routes::Ctx, reference: &str) -> bool {
    let layers = crate::parental::layers_for(c.app, c.req, c.a);
    crate::parental::ref_allowed(c.app, &layers, Some(reference), None, None)
}

fn deny_parental() -> Resp {
    Resp::json(&json!({"error": "Not available on this profile", "restricted": true}), 403)
}

/// The linked ref a /linked/<peer><rest>?query request is about, or None when it names no file.
fn ref_of_url(pid: &str, rest: &str, query: &str) -> Option<String> {
    if let Some(m) = stream_file_re().captures(rest) {
        return Some(st().stream_refs.get(&(pid.to_string(), m[1].to_string())).cloned().unwrap_or_default());
    }
    for head in PEER_GET {
        if let Some(r) = rest.strip_prefix(head) {
            return Some(format!("{}{}/{}", ID_PREFIX, pid, r));
        }
    }
    let q = parse_qs(query, false);
    for k in FORWARD_PARAMS {
        if let Some(v) = q.get(k).and_then(|v| v.first()).filter(|v| !v.is_empty()) {
            return Some(format!("{}{}/{}", ID_PREFIX, pid, v));
        }
    }
    None
}

fn can_admin(c: &crate::routes::Ctx) -> bool {
    c.settings_ok()
}

fn reach_err(e: &str) -> Resp {
    Resp::error(502, &format!("Couldn't reach the server that has this file ({}).", e))
}

/// Every request after the sign-in gate (`routes::dispatch`).
pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    let path = c.path;
    if c.req.has_header("x-nimbus-link") || c.req.has_header("x-nimbus-link2") || (path.starts_with("/media/") && c.query.contains("lt=")) {
        return None; // a linked device's own request: `pre` checked it, the normal handler answers
    }
    if let Some(after) = path.strip_prefix(URL_PREFIX) {
        if c.a.active && c.a.user.is_none() && !c.a.local {
            return Some(Resp { status: 401, headers: vec![("WWW-Authenticate".into(), "Bearer realm=\"nimbus\"".into())], body: Body::Bytes(Default::default()) });
        }
        let (pid, rest) = after.split_once('/').unwrap_or((after, ""));
        let rest = format!("/{}", rest);
        if rest.split('/').any(|seg| seg == "..") {
            return Some(Resp::error(403, "Linked servers can't do that."));
        }
        if let Some(r) = ref_of_url(pid, &rest, c.query) {
            if !parental_ok(c, &r) {
                return Some(deny_parental());
            }
        }
        return Some(proxy(c, pid, &rest, c.query).unwrap_or_else(|e| reach_err(&e)));
    }
    if path.starts_with("/api/link/") {
        return Some(user_api(c));
    }
    if c.method == "GET" && PEER_GET_EXACT.contains(&path) {
        let mut q = parse_qsl(c.query);
        for i in 0..q.len() {
            if !FORWARD_PARAMS.contains(&q[i].0.as_str()) {
                continue;
            }
            if let Some((pid, rel)) = split_id(&q[i].1) {
                if !parental_ok(c, &q[i].1) {
                    return Some(deny_parental());
                }
                q[i].1 = rel;
                return Some(proxy(c, &pid, path, &urlencode(&q)).unwrap_or_else(|e| reach_err(&e)));
            }
        }
    }
    if c.method == "POST" && PEER_POST_EXACT.contains(&path) {
        return forward_post(c).map(|r| r.unwrap_or_else(|e| reach_err(&e)));
    }
    None
}

/// POST about one video: if it lives on a peer, pass it on.
fn forward_post(c: &crate::routes::Ctx) -> Option<Result<Resp, String>> {
    if c.req.body.is_empty() || c.req.body.len() > 256 * 1024 {
        return None;
    }
    let mut body: Value = serde_json::from_slice(&c.req.body).ok().filter(|v: &Value| v.is_object())?;
    let mut pid: Option<String> = None;
    for k in FORWARD_PARAMS {
        if let Some((p, rel)) = body.get(k).and_then(|v| v.as_str()).and_then(split_id) {
            pid = Some(p);
            body[k] = json!(rel);
        }
    }
    if pid.is_none() {
        if let Some((p, rel)) = body.get("session").and_then(|v| v.as_str()).and_then(split_id) {
            pid = Some(p);
            body["session"] = json!(rel);
        }
    }
    let pid = pid?;
    let Some(p) = peer(&pid).filter(active) else { return Some(Ok(Resp::error(404, "That server isn't linked any more."))) };
    for k in FORWARD_PARAMS {
        if let Some(v) = body.get(k).and_then(|v| v.as_str()).filter(|s| !s.is_empty()) {
            if !parental_ok(c, &format!("{}{}/{}", ID_PREFIX, pid, v)) {
                return Some(Ok(deny_parental()));
            }
        }
    }
    Some((|| {
        let (code, mut j) = call(&p, "POST", c.path, Some(&body), 40, 4 * 1024 * 1024)?;
        if let Some(ses) = j.get("session").and_then(|v| v.as_str()).filter(|s| !s.is_empty()).map(String::from) {
            if c.path == "/api/stream/start" {
                if let Some(v) = body.get("video").and_then(|v| v.as_str()) {
                    let mut s = st();
                    if s.stream_refs.len() > 400 {
                        s.stream_refs.clear();
                    }
                    s.stream_refs.insert((pid.clone(), ses.clone()), format!("{}{}/{}", ID_PREFIX, pid, v));
                }
            }
            j["session"] = json!(format!("{}{}/{}", ID_PREFIX, pid, ses));
        }
        Ok(Resp::json(&xform_urls(&pid, &j), code))
    })())
}

const PASS_REQ: [&str; 4] = ["Range", "If-Range", "If-None-Match", "If-Modified-Since"];
const PASS_RES: [&str; 7] = ["Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "ETag", "Last-Modified", "Cache-Control"];

/// A linked server's Content-Type, unless it is something a browser would render with scripts (HTML, SVG, XML...).
fn safe_ctype(ctype: &str) -> String {
    let base = ctype.split(';').next().unwrap_or("").trim().to_ascii_lowercase();
    let ok = base.starts_with("video/") || base.starts_with("audio/") || matches!(base.as_str(),
        "image/jpeg" | "image/png" | "image/webp" | "image/gif" | "image/avif" | "image/bmp" | "text/vtt"
        | "application/vnd.apple.mpegurl" | "application/x-mpegurl" | "audio/mpegurl" | "application/octet-stream");
    if ok { ctype.to_string() } else { "application/octet-stream".to_string() }
}

fn proxy(c: &crate::routes::Ctx, pid: &str, path: &str, query: &str) -> Result<Resp, String> {
    let Some(p) = peer(pid).filter(active) else { return Ok(Resp::error(404, "That server isn't linked any more.")) };
    if !peer_allowed(c.method, path) {
        return Ok(Resp::error(403, "Linked servers can't do that."));
    }
    let q = parse_qsl(query);
    let token = q.iter().find(|(k, v)| k == "t" && !v.is_empty()).map(|x| x.1.clone()).unwrap_or_default();
    let q: Vec<(String, String)> = q.into_iter().filter(|(k, _)| k != "t" && k != "p" && k != "lt").collect();
    let pathq = format!("{}{}", quote_path(path), if q.is_empty() { String::new() } else { format!("?{}", urlencode(&q)) });
    let hd: Vec<(String, String)> = PASS_REQ.iter().filter_map(|k| {
        let v = c.req.header(&k.to_lowercase());
        if v.is_empty() { None } else { Some((k.to_string(), v.to_string())) }
    }).collect();
    let r = open(&p, "GET", &pathq, None, &hd, 30)?;
    let status = r.status();
    let ctype = r.header("Content-Type").unwrap_or("").to_string();
    if ctype.starts_with("application/json") {
        let data = read_capped(r, 8 * 1024 * 1024);
        let j = serde_json::from_slice::<Value>(&data).map(|v| xform_urls(pid, &v)).unwrap_or(json!({"error": "Bad answer from the linked server."}));
        return Ok(Resp::json(&j, status));
    }
    if !token.is_empty() && status == 200 && ctype.to_lowercase().contains("mpegurl") {
        // a playlist: players that sign in with ?t= (mpv) need it on every address inside it
        let text = String::from_utf8_lossy(&read_capped(r, 8 * 1024 * 1024)).into_owned();
        let add = format!("t={}", quote_all(&token));
        let data = text.split('\n').map(|ln| {
            if !ln.trim().is_empty() && !ln.starts_with('#') { format!("{}{}{}", ln, if ln.contains('?') { "&" } else { "?" }, add) } else { ln.to_string() }
        }).collect::<Vec<_>>().join("\n");
        return Ok(Resp { status: 200, headers: vec![("Content-Type".into(), ctype), ("Cache-Control".into(), "no-store".into()), ("X-Nimbus-Linked".into(), pid.to_string())], body: Body::Bytes(data.into_bytes().into()) });
    }
    let mut headers: Vec<(String, String)> = vec![];
    let safe = safe_ctype(&ctype);
    for k in PASS_RES {
        if let Some(v) = r.header(k) {
            if !v.is_empty() {
                let v = if k == "Content-Type" { safe.clone() } else { v.to_string() };
                headers.push((k.to_string(), v));
            }
        }
    }
    // another server's bytes on THIS server's origin: never a page that could run scripts as the viewer
    headers.push(("Content-Security-Policy".into(), "sandbox; default-src 'none'".into()));
    if safe == "application/octet-stream" && !ctype.is_empty() && ctype.split(';').next().unwrap_or("").trim().to_ascii_lowercase() != safe {
        headers.push(("Content-Disposition".into(), "attachment".into()));
    }
    headers.push(("X-Nimbus-Linked".into(), pid.to_string()));
    let reader: Box<dyn Read + Send> = Box::new(r.into_reader());
    Ok(Resp { status, headers, body: Body::Stream(reader) })
}

/// Where an app can fetch a linked video: through this server (always works) and straight from the peer.
fn play(c: &crate::routes::Ctx, video: &str) -> Resp {
    let Some((pid, rel)) = split_id(video) else { return Resp::error(404, "That video isn't on a linked server.") };
    let Some(p) = peer(&pid).filter(active) else { return Resp::error(404, "That server isn't linked any more.") };
    if !parental_ok(c, video) {
        return deny_parental();
    }
    let path = format!("/media/{}", rel);
    let quoted = crate::util::quote(&path);
    let user = c.a.user.as_ref().map(|u| u.id.clone()).unwrap_or_default();
    let ticket = make_ticket(&p, &path, &user);
    let direct: Vec<Value> = strs(&p["urls"]).iter().filter(|b| !is_loop_url(b)).map(|b| {
        json!({"url": format!("{}{}?lt={}", b, quoted, ticket), "tls": b.starts_with("https://"), "fingerprint": p.get("fingerprint").cloned().unwrap_or(json!(""))})
    }).collect();
    Resp::json(&json!({"server": {"id": pid, "name": p.get("name")}, "online": online(&pid), "proxy": format!("{}{}{}", URL_PREFIX, pid, quoted),
                       "direct": direct, "expires": (now() + TICKET_MAX) as i64}), 200)
}

fn user_api(c: &crate::routes::Ctx) -> Resp {
    let (path, method) = (c.path, c.method);
    if path == "/api/link/play" && method == "GET" {
        return play(c, &c.q("video"));
    }
    // things every signed-in person may do: hide linked titles from their own view, pick where downloads go
    if path == "/api/link/hidden" && method == "GET" {
        return Resp::json(&hidden_view(&who(c.a), can_admin(c)), 200);
    }
    if (path == "/api/link/hide" || path == "/api/link/unhide") && method == "POST" {
        let body = match body_of(c.req, 64 * 1024) {
            Ok(b) => b,
            Err(e) => return Resp::error(400, &e),
        };
        let sc = if truthy(body.get("everyone")) { "all".to_string() } else { who(c.a) };
        if sc == "all" && !can_admin(c) {
            return Resp::error(403, "Only the owner can hide things for everyone.");
        }
        if let Err(e) = set_hidden(&sc, &body, path.ends_with("/hide")) {
            return Resp::error(400, &e);
        }
        return Resp::json(&hidden_view(&who(c.a), can_admin(c)), 200);
    }
    if path == "/api/link/targets" && method == "GET" {
        return Resp::json(&targets(c), 200);
    }
    if path == "/api/link/send" && method == "POST" {
        return match body_of(c.req, 64 * 1024).map_err(|e| (400u16, e)).and_then(|b| send_grab(c, &b)) {
            Ok(v) => Resp::json(&v, 200),
            Err((code, e)) => Resp::error(code, &e),
        };
    }
    if !can_admin(c) {
        return Resp::error(403, "Only the owner of this device can link devices.");
    }
    if method == "GET" {
        return match path {
            "/api/link/status" => Resp::json(&status(), 200),
            "/api/link/sharing" => Resp::json(&sharing_view(), 200),
            "/api/link/selftest" => Resp::json(&selftest(), 200),
            _ => Resp::error(404, "Unknown endpoint"),
        };
    }
    if method != "POST" {
        return Resp::error(405, "Not allowed");
    }
    let body = match body_of(c.req, 64 * 1024) {
        Ok(b) => b,
        Err(e) => return Resp::error(400, &e),
    };
    let id = py_str(body.get("id"));
    let out: Result<Value, String> = match path {
        "/api/link/code" => Ok(new_code()),
        "/api/link/join" => join(&body),
        "/api/link/connect" => connect(&id),
        "/api/link/approve" => approve(&id),
        "/api/link/remove" | "/api/link/decline" => remove(&id),
        "/api/link/settings" => Ok(set_settings(&body)),
        "/api/link/sharing" => set_sharing(&body),
        "/api/link/grant" => set_grant(&body),
        "/api/link/rekey" => rekey(&id),
        "/api/link/refresh" => {
            refresh(None);
            nearby(true);
            Ok(status())
        }
        _ => return Resp::error(404, "Unknown endpoint"),
    };
    match out {
        Ok(v) => Resp::json(&v, 200),
        Err(e) => Resp::error(400, &e),
    }
}
