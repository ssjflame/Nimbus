//! Remote access: who may reach the server from where, the HTTPS listener, and local-network discovery.
//! A port of server/remote.py with the same config keys and the same files in DATA/tls (cert.pem, key.pem), so the
//! certificate fingerprint devices pinned survives switching between the Python and the Rust server.
//!
//! Modes (config.json -> "remote"):
//!   off          only this computer (plus whatever --lan already allowed)
//!   tailscale    your own tailnet devices (plain HTTP on the Tailscale address; WireGuard already encrypts)
//!   portforward  the open internet through a router port-forward: HTTPS only, self-signed certificate whose
//!                SHA-256 fingerprint travels in the pairing QR so the apps pin it
//!
//! Extra listeners (HTTPS, the LAN address, the Tailscale address) accept connections here, apply the deadlines
//! remote peers get, and pipe the bytes to an internal loopback listener that serves the normal API. The real peer
//! address and whether TLS was used travel in a table keyed by the internal connection's source port.
use crate::portmap;
use crate::util::*;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr, ToSocketAddrs};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex, MutexGuard, OnceLock};
use std::time::{Duration, Instant};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};

pub const MODES: [&str; 3] = ["off", "tailscale", "portforward"];
pub const DEFAULT_TLS_PORT: u16 = 8443;
/// seconds a remote peer gets to send its first request line + headers (slowloris)
pub const HEADER_TIMEOUT: u64 = 20;
/// seconds a remote connection may sit with nothing moving in either direction
pub const REMOTE_IO_TIMEOUT: u64 = 300;
pub const MAX_REMOTE_BODY: u64 = 8 * 1024 * 1024;
const MAX_EXTRA_CONNS: usize = 200;

type Key = (String, u16, bool); // (host, port, tls)

pub struct Ctx {
    pub data: PathBuf,
    pub config: PathBuf,
    pub port: u16,
    /// the main listener is on every interface (--lan)
    pub bound_all: bool,
    pub version: i64,
    pub rt: tokio::runtime::Handle,
    /// the loopback listener extra connections are piped to
    pub internal_port: u16,
    pub is_setup: Arc<dyn Fn() -> bool + Send + Sync>,
    pub server_info: Arc<dyn Fn() -> Value + Send + Sync>,
}

#[derive(Clone, Default)]
struct Ts {
    installed: bool,
    ip: String,
    name: String,
}

#[derive(Default)]
struct St {
    listeners: BTreeMap<Key, tokio::task::JoinHandle<()>>,
    errors: BTreeMap<Key, String>,
    adv: Option<(std::process::Child, Vec<String>)>,
    last_test: Option<Value>,
    public_ip: String,
    ts: Option<(Instant, String, Ts)>,
    kick: Option<mpsc::Sender<bool>>,
    started: bool,
}

static CTX: OnceLock<Ctx> = OnceLock::new();
static ST: OnceLock<Mutex<St>> = OnceLock::new();
static APPLY: Mutex<()> = Mutex::new(());
static CERT: Mutex<()> = Mutex::new(());
static PEERS: OnceLock<Mutex<HashMap<u16, (String, bool)>>> = OnceLock::new();
static CONNS: OnceLock<Arc<tokio::sync::Semaphore>> = OnceLock::new();
/// home-network HTTPS moves up a port (at most 5) when another app already has it
static TLS_SHIFT: std::sync::atomic::AtomicU16 = std::sync::atomic::AtomicU16::new(0);

thread_local! {
    /// (the caller is on the internet, the caller is signed in) for the request this thread is answering
    static CALLER: std::cell::Cell<(bool, bool)> = std::cell::Cell::new((false, true));
}

fn st() -> MutexGuard<'static, St> {
    ST.get_or_init(|| Mutex::new(St::default())).lock().unwrap_or_else(|e| e.into_inner())
}

fn peers() -> MutexGuard<'static, HashMap<u16, (String, bool)>> {
    PEERS.get_or_init(|| Mutex::new(HashMap::new())).lock().unwrap_or_else(|e| e.into_inner())
}

pub fn init(ctx: Ctx) {
    let _ = CTX.set(ctx);
}

/// config.json as a value (for p2p.rs, which keeps its keys in the same "remote" object).
pub fn config_value() -> Value {
    cfg()
}

fn cfg() -> Value {
    match CTX.get() {
        Some(c) => {
            let v = read_json(&c.config);
            if v.is_object() {
                v
            } else {
                json!({})
            }
        }
        None => json!({}),
    }
}

pub fn auth_enforced() -> bool {
    CTX.get().map(|c| (c.is_setup)()).unwrap_or(false)
}

/// accounts.rs tells us who is asking before it answers, so an internet visitor who hasn't signed in only learns
/// the public address.
pub fn set_caller(peer: &str, p2p: bool, signed_in: bool) {
    let public = p2p || classify(peer) == "public";
    CALLER.with(|c| c.set((public, signed_in)));
}

// ---------------------------------------------------------------- small helpers
fn py_int(v: Option<&Value>) -> Option<i64> {
    match v {
        Some(Value::Number(n)) => n.as_i64().or_else(|| n.as_f64().map(|f| f.trunc() as i64)),
        Some(Value::String(s)) => s.trim().parse::<i64>().ok(),
        Some(Value::Bool(b)) => Some(*b as i64),
        _ => None,
    }
}

fn port_ok(v: Option<&Value>, default: u16) -> u16 {
    match py_int(v) {
        Some(n) if (1024..=65535).contains(&n) => n as u16,
        _ => default,
    }
}

fn is_exec(p: &Path) -> bool {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        p.is_file() && p.metadata().map(|m| m.permissions().mode() & 0o111 != 0).unwrap_or(false)
    }
    #[cfg(not(unix))]
    {
        p.is_file()
    }
}

pub fn which(name: &str) -> Option<String> {
    let path = std::env::var("PATH").unwrap_or_default();
    for d in path.split(':') {
        if d.is_empty() {
            continue;
        }
        let p = Path::new(d).join(name);
        if is_exec(&p) {
            return Some(p.to_string_lossy().into_owned());
        }
    }
    None
}

/// Run a command with a deadline. (success, stdout, stderr), or None when it couldn't start or ran out of time.
pub fn run_cmd(exe: &str, args: &[&str], secs: u64) -> Option<(bool, String, String)> {
    use std::io::Read;
    use std::process::{Command, Stdio};
    let mut child = Command::new(exe).args(args).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().ok()?;
    let mut so = child.stdout.take()?;
    let mut se = child.stderr.take()?;
    let t1 = std::thread::spawn(move || {
        let mut b = Vec::new();
        let _ = so.read_to_end(&mut b);
        b
    });
    let t2 = std::thread::spawn(move || {
        let mut b = Vec::new();
        let _ = se.read_to_end(&mut b);
        b
    });
    let end = Instant::now() + Duration::from_secs(secs);
    let status = loop {
        match child.try_wait() {
            Ok(Some(s)) => break s,
            Ok(None) => {
                if Instant::now() > end {
                    let _ = child.kill();
                    let _ = child.wait();
                    return None;
                }
                std::thread::sleep(Duration::from_millis(15));
            }
            Err(_) => return None,
        }
    };
    let out = t1.join().unwrap_or_default();
    let err = t2.join().unwrap_or_default();
    Some((status.success(), String::from_utf8_lossy(&out).into_owned(), String::from_utf8_lossy(&err).into_owned()))
}

pub(crate) fn hostname() -> String {
    if let Ok(s) = std::fs::read_to_string("/etc/hostname") {
        let s = s.trim().to_string();
        if !s.is_empty() {
            return s;
        }
    }
    if let Some((true, out, _)) = run_cmd("hostname", &[], 2) {
        let s = out.trim().to_string();
        if !s.is_empty() {
            return s;
        }
    }
    std::env::var("HOSTNAME").unwrap_or_default()
}

fn host_re() -> &'static regex::Regex {
    static R: OnceLock<regex::Regex> = OnceLock::new();
    R.get_or_init(|| regex::Regex::new(r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$").unwrap())
}

/// A bare public host name or IP for the router's outside address ("" if it isn't one).
pub fn clean_host(v: &str) -> String {
    let v = v.trim().to_lowercase();
    let v = v.trim_end_matches('.').to_string();
    if v.is_empty() || v.len() > 253 {
        return String::new();
    }
    if let Ok(ip) = v.trim_matches(|c| c == '[' || c == ']').parse::<IpAddr>() {
        return ip.to_string();
    }
    if host_re().is_match(&v) {
        return v;
    }
    String::new()
}

fn clean_lookup(v: &str) -> Result<String, String> {
    let v = v.trim();
    if v.is_empty() {
        return Ok(String::new());
    }
    let bad = || "The public address lookup must be an https:// URL.".to_string();
    let rest = v.strip_prefix("https://").ok_or_else(bad)?;
    let auth = rest.split(|c| c == '/' || c == '?' || c == '#').next().unwrap_or("");
    let host = auth.rsplit_once(':').map(|(h, p)| if p.bytes().all(|c| c.is_ascii_digit()) { h } else { auth }).unwrap_or(auth);
    if host.is_empty() || auth.contains('@') || v.len() > 300 {
        return Err(bad());
    }
    Ok(v.to_string())
}

// ---------------------------------------------------------------- settings
#[derive(Clone)]
pub struct Settings {
    pub mode: String,
    pub lan: bool,
    pub public_host: String,
    pub port: u16,
    pub tls: bool,
    pub ip_lookup: String,
    pub auto_map: bool,
}

pub fn settings() -> Settings {
    let c = cfg();
    let r = c.get("remote").filter(|v| v.is_object()).cloned().unwrap_or_else(|| json!({}));
    let mode = r.get("mode").and_then(|v| v.as_str()).filter(|m| MODES.contains(m)).unwrap_or("off").to_string();
    // HTTPS is on unless switched off: on the home network too, so sign-in tokens and pairing codes never cross
    // Wi-Fi in the clear (apps pin the certificate's fingerprint; browsers keep using http)
    // Versions before HTTPS-by-default wrote "tls": false whenever any remote setting was saved, so a bare false
    // is not a choice: only a false the person set on purpose since then (marked "tlsChosen") keeps HTTPS off.
    let chosen = matches!(r.get("tlsChosen"), Some(Value::Bool(true)));
    let tls = if mode == "portforward" { true } else { !(chosen && matches!(r.get("tls"), Some(Value::Bool(false)))) };
    Settings {
        lan: truthy(r.get("lan")),
        public_host: clean_host(&py_str(r.get("publicHost"))),
        port: port_ok(r.get("port"), DEFAULT_TLS_PORT),
        tls,
        ip_lookup: r.get("ipLookupUrl").filter(|v| truthy(Some(*v))).map(|v| py_str(Some(v))).unwrap_or_default(),
        auto_map: r.get("autoMap") != Some(&Value::Bool(false)),
        mode,
    }
}

pub fn set_settings(body: &Value) -> Result<Value, String> {
    let ctx = CTX.get().ok_or("Remote access isn't available.")?;
    let b = body.as_object().ok_or("Expected remote access settings.")?;
    let mut cur = settings();
    if let Some(m) = b.get("mode") {
        match m.as_str().filter(|m| MODES.contains(m)) {
            Some(m) => cur.mode = m.to_string(),
            None => return Err("Remote access mode must be off, tailscale or portforward.".into()),
        }
    }
    if b.contains_key("lan") {
        cur.lan = truthy(b.get("lan"));
    }
    let tls_chosen = b.contains_key("tls");
    if tls_chosen {
        cur.tls = truthy(b.get("tls"));
    }
    if b.contains_key("autoMap") {
        cur.auto_map = truthy(b.get("autoMap"));
    }
    if b.contains_key("port") {
        let p = py_int(b.get("port")).ok_or("The HTTPS port must be a number.")?;
        if !(1024..=65535).contains(&p) || p == ctx.port as i64 {
            return Err("Pick an HTTPS port between 1024 and 65535 that Nimbus isn't already using.".into());
        }
        cur.port = p as u16;
    }
    if b.contains_key("publicHost") {
        let raw = if truthy(b.get("publicHost")) { py_str(b.get("publicHost")) } else { String::new() };
        let raw = raw.trim().to_string();
        let host = clean_host(&raw);
        if !raw.is_empty() && host.is_empty() {
            return Err("Enter just the address (like 203.0.113.7 or home.example.org), without http:// or a port.".into());
        }
        cur.public_host = host;
    }
    if b.contains_key("ipLookupUrl") {
        let raw = if truthy(b.get("ipLookupUrl")) { py_str(b.get("ipLookupUrl")) } else { String::new() };
        cur.ip_lookup = clean_lookup(&raw)?;
    }
    if cur.mode == "portforward" {
        cur.tls = true;
    }
    let mut c = cfg();
    if !c["remote"].is_object() {
        c["remote"] = json!({});
    }
    // only our own keys are replaced: the Rust server keeps its iroh settings ("p2p", "p2pRelays") in the same object
    c["remote"]["mode"] = json!(cur.mode);
    c["remote"]["lan"] = json!(cur.lan);
    c["remote"]["publicHost"] = json!(cur.public_host);
    c["remote"]["port"] = json!(cur.port);
    c["remote"]["tls"] = json!(cur.tls);
    if tls_chosen {
        c["remote"]["tlsChosen"] = json!(true);
    }
    c["remote"]["ipLookupUrl"] = json!(cur.ip_lookup);
    c["remote"]["autoMap"] = json!(cur.auto_map);
    write_json(&ctx.config, &c).map_err(|e| e.to_string())?;
    apply();
    if cur.mode != "portforward" || !cur.auto_map {
        port_mapping(false); // leaving port-forward mode: take our rule off the router right away
    } else {
        kick(); // the router conversation takes a few seconds: the keeper loop does it
    }
    Ok(status())
}

pub fn server_id() -> String {
    CTX.get().map(|c| py_str((c.server_info)().get("id"))).unwrap_or_default()
}

pub fn server_name() -> String {
    let n = CTX.get().map(|c| py_str((c.server_info)().get("name"))).unwrap_or_default();
    let n = n.trim();
    if !n.is_empty() {
        return truncate_chars(n, 60);
    }
    let h = hostname();
    let h = h.split('.').next().unwrap_or("");
    if h.is_empty() {
        "Nimbus".into()
    } else {
        truncate_chars(h, 60)
    }
}

// ---------------------------------------------------------------- who is calling
/// What Python's ipaddress module calls "private" for IPv4 (documentation, benchmarking and reserved ranges count).
pub(crate) fn py_private_v4(a: Ipv4Addr) -> bool {
    let o = a.octets();
    let n = u32::from(a);
    o[0] == 0
        || o[0] == 10
        || o[0] == 127
        || (o[0] == 169 && o[1] == 254)
        || (o[0] == 172 && (o[1] & 0xf0) == 16)
        || ((n & 0xffff_ff00) == 0xc000_0000 && n != 0xc000_0009 && n != 0xc000_000a)
        || (o[0] == 192 && o[1] == 0 && o[2] == 2)
        || (o[0] == 192 && o[1] == 168)
        || (o[0] == 198 && (o[1] & 0xfe) == 18)
        || (o[0] == 198 && o[1] == 51 && o[2] == 100)
        || (o[0] == 203 && o[1] == 0 && o[2] == 113)
        || o[0] >= 240
}

pub(crate) fn py_private_v6(a: Ipv6Addr) -> bool {
    let s = a.segments();
    a.is_loopback()
        || a.is_unspecified()
        || (s[0] == 0 && s[1] == 0 && s[2] == 0 && s[3] == 0 && s[4] == 0 && s[5] == 0xffff)
        || (s[0] == 0x100 && s[1] == 0 && s[2] == 0 && s[3] == 0)
        || (s[0] == 0x2001 && s[1] < 0x200)
        || (s[0] == 0x2001 && s[1] == 0xdb8)
        || (s[0] == 0x2001 && (s[1] & 0xfff0) == 0x10)
        || (s[0] & 0xfe00) == 0xfc00
        || (s[0] & 0xffc0) == 0xfe80
}

pub(crate) fn parse_ip(ip: &str) -> Option<IpAddr> {
    let ip = ip.split('%').next().unwrap_or("");
    match ip.parse::<IpAddr>().ok()? {
        IpAddr::V6(v6) => Some(v6.to_ipv4_mapped().map(IpAddr::V4).unwrap_or(IpAddr::V6(v6))),
        v4 => Some(v4),
    }
}

/// loopback | private (your LAN) | tailscale | public
pub fn classify(ip: &str) -> &'static str {
    match parse_ip(ip) {
        None => "public",
        Some(IpAddr::V4(a)) => {
            let o = a.octets();
            if a.is_loopback() {
                "loopback"
            } else if o[0] == 100 && (o[1] & 0xc0) == 64 {
                "tailscale"
            } else if py_private_v4(a) {
                "private"
            } else {
                "public"
            }
        }
        Some(IpAddr::V6(a)) => {
            let s = a.segments();
            if a.is_loopback() {
                "loopback"
            } else if s[0] == 0xfd7a && s[1] == 0x115c && s[2] == 0xa1e0 {
                "tailscale"
            } else if py_private_v6(a) {
                "private"
            } else {
                "public"
            }
        }
    }
}

/// None to carry on, or (http status, message) to refuse. Called once the headers are known, before anything else.
/// Requests that came through iroh (p2p) have their own rule in p2p.rs and are not judged here.
pub fn gate(peer: &str, tls: bool, p2p: bool, headers: &HashMap<String, String>) -> Option<(u16, String)> {
    if p2p || classify(peer) != "public" {
        return None;
    }
    let s = settings();
    if s.mode != "portforward" {
        return Some((403, "Remote access over the internet is turned off on this Nimbus server.".into()));
    }
    if !tls {
        return Some((403, "Use the secure (https) address of this Nimbus server.".into()));
    }
    if !auth_enforced() {
        return Some((403, "This Nimbus server has no accounts yet, so it isn't open to the internet.".into()));
    }
    if let Some(cl) = headers.get("content-length") {
        match cl.trim().parse::<i64>() {
            Err(_) => return Some((400, "Bad request.".into())),
            Ok(n) if n < 0 || n as u64 > MAX_REMOTE_BODY => return Some((413, "That upload is too large to send over the internet.".into())),
            Ok(_) => {}
        }
    }
    if headers.get("transfer-encoding").map(|v| !v.is_empty()).unwrap_or(false) {
        return Some((400, "Bad request.".into()));
    }
    None
}

// ---------------------------------------------------------------- addresses
/// This computer's address on the local network ("" when offline). No packet is sent.
pub fn lan_ip() -> String {
    for target in ["192.168.0.1:9", "10.255.255.255:9", "8.8.8.8:9"] {
        if let Ok(s) = std::net::UdpSocket::bind("0.0.0.0:0") {
            if s.connect(target).is_ok() {
                if let Ok(a) = s.local_addr() {
                    let ip = a.ip().to_string();
                    if classify(&ip) == "private" {
                        return ip;
                    }
                }
            }
        }
    }
    String::new()
}

const TS_APP: &str = "/Applications/Tailscale.app/Contents/MacOS/Tailscale";

/// The Tailscale command, or None. A real command-line tool is preferred over the Mac app's own binary: that one is
/// also the app, and started without a terminal it can come up as the app (and send the browser to its sign-in page)
/// unless TAILSCALE_BE_CLI is set, which `tailscale()` always does.
fn tailscale_cli() -> Option<String> {
    if let Some(p) = which("tailscale") {
        return Some(p);
    }
    for c in ["/usr/local/bin/tailscale", "/opt/homebrew/bin/tailscale", "/usr/bin/tailscale", TS_APP] {
        if is_exec(Path::new(c)) {
            return Some(c.to_string());
        }
    }
    None
}

/// `tailscale status --json`, read-only, as a command-line tool (never the app), with a 4 s deadline.
fn tailscale_status(cli: &str) -> Option<String> {
    use std::io::Read;
    use std::process::{Command, Stdio};
    let mut child = Command::new(cli).args(["status", "--json"]).env("TAILSCALE_BE_CLI", "1").stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn().ok()?;
    let mut so = child.stdout.take()?;
    let t = std::thread::spawn(move || {
        let mut b = Vec::new();
        let _ = so.read_to_end(&mut b);
        b
    });
    let end = Instant::now() + Duration::from_secs(4);
    loop {
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) if Instant::now() < end => std::thread::sleep(Duration::from_millis(20)),
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
        }
    }
    t.join().ok().map(|b| String::from_utf8_lossy(&b).into_owned())
}

/// {installed, ip, name}: this computer's tailnet address and MagicDNS name, when Tailscale is up.
///
/// Passive unless remote access is set to Tailscale: the address comes from the routing table and nothing is run.
/// Only in Tailscale mode is the one read-only `tailscale status --json` asked for the MagicDNS name, at most once a
/// minute. Nimbus never runs anything else of Tailscale's and never opens it or a browser.
fn tailscale(_fresh: bool) -> Ts {
    static REFRESHING: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
    let mode = settings().mode;
    let stale = match &st().ts {
        Some((t, m, v)) if *m == mode => {
            if t.elapsed() < Duration::from_secs(60) {
                return v.clone();
            }
            Some(v.clone())
        }
        _ => None,
    };
    if let Some(v) = stale {
        // older than a minute: answer with what we know and ask again off the request (the CLI can take seconds)
        if !REFRESHING.swap(true, std::sync::atomic::Ordering::SeqCst) {
            std::thread::spawn(move || {
                tailscale_probe(mode);
                REFRESHING.store(false, std::sync::atomic::Ordering::SeqCst);
            });
        }
        return v;
    }
    tailscale_probe(mode)
}

fn tailscale_probe(mode: String) -> Ts {
    let mut out = Ts::default();
    if let Some(cli) = tailscale_cli() {
        out.installed = true;
        if mode == "tailscale" {
            if let Some(stdout) = tailscale_status(&cli) {
            if let Ok(j) = serde_json::from_str::<Value>(&stdout) {
                let me = &j["Self"];
                if let Some(ips) = me["TailscaleIPs"].as_array() {
                    for ip in ips.iter().filter_map(|x| x.as_str()) {
                        if classify(ip) == "tailscale" && !ip.contains(':') {
                            out.ip = ip.to_string();
                            break;
                        }
                    }
                }
                let name = py_str(me.get("DNSName")).trim_end_matches('.').to_lowercase();
                let online = me.get("Online").map(|v| truthy(Some(v))).unwrap_or(true);
                if !name.is_empty() && !clean_host(&name).is_empty() && online {
                    out.name = name;
                }
            }
            }
        }
    }
    if out.ip.is_empty() {
        // no CLI (App Store build): the route to Tailscale's resolver tells us our own address
        if let Ok(s) = std::net::UdpSocket::bind("0.0.0.0:0") {
            if s.connect("100.100.100.100:53").is_ok() {
                if let Ok(a) = s.local_addr() {
                    let ip = a.ip().to_string();
                    if classify(&ip) == "tailscale" {
                        out.ip = ip;
                        out.installed = true;
                    }
                }
            }
        }
    }
    st().ts = Some((Instant::now(), mode, out.clone()));
    out
}

// ---------------------------------------------------------------- certificate
fn tls_dir() -> PathBuf {
    CTX.get().map(|c| c.data.join("tls")).unwrap_or_else(|| PathBuf::from("tls"))
}

fn cert_files() -> (PathBuf, PathBuf) {
    let d = tls_dir();
    (d.join("cert.pem"), d.join("key.pem"))
}

fn san_entries() -> Vec<String> {
    let mut names: Vec<String> = vec!["localhost".into()];
    let mut ips: Vec<String> = vec!["127.0.0.1".into()];
    let hn = hostname().to_lowercase();
    if !hn.is_empty() {
        let short = hn.split('.').next().unwrap_or("").to_string();
        let label = regex::Regex::new(r"^[a-z0-9-]{1,63}$").unwrap();
        for n in [hn.clone(), short.clone(), format!("{}.local", short)] {
            if !clean_host(&n).is_empty() || label.is_match(&n) {
                names.push(n);
            }
        }
    }
    let ts = tailscale(false);
    for v in [lan_ip(), ts.ip.clone()] {
        if !v.is_empty() {
            ips.push(v);
        }
    }
    for v in [ts.name.clone(), settings().public_host] {
        if v.is_empty() {
            continue;
        }
        match v.parse::<IpAddr>() {
            Ok(ip) => ips.push(ip.to_string()),
            Err(_) => names.push(v),
        }
    }
    let mut out: Vec<String> = Vec::new();
    for (kind, vals) in [("DNS", names), ("IP", ips)] {
        for v in vals {
            let e = format!("{}:{}", kind, v);
            if !v.is_empty() && !out.contains(&e) {
                out.push(e);
            }
        }
    }
    out
}

fn server_config(cert: &Path, key: &Path) -> Result<rustls::ServerConfig, String> {
    let mut cr = std::io::BufReader::new(std::fs::File::open(cert).map_err(|e| e.to_string())?);
    let certs: Vec<rustls::pki_types::CertificateDer<'static>> = rustls_pemfile::certs(&mut cr).collect::<Result<Vec<_>, _>>().map_err(|e| e.to_string())?;
    if certs.is_empty() {
        return Err("no certificate in cert.pem".into());
    }
    let mut kr = std::io::BufReader::new(std::fs::File::open(key).map_err(|e| e.to_string())?);
    let key = rustls_pemfile::private_key(&mut kr).map_err(|e| e.to_string())?.ok_or("no private key in key.pem")?;
    rustls::ServerConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
        .with_safe_default_protocol_versions()
        .map_err(|e| e.to_string())?
        .with_no_client_auth()
        .with_single_cert(certs, key)
        .map_err(|e| e.to_string())
}

fn make_with_openssl(exe: &str, san: &[String], dir: &Path, tmp_c: &Path, tmp_k: &Path) -> Result<(), String> {
    let cnf = dir.join("openssl.cnf");
    let text = format!(
        "[req]\ndistinguished_name=dn\nx509_extensions=v3\nprompt=no\n[dn]\nCN=Nimbus\n[v3]\nsubjectAltName={}\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n",
        san.join(",")
    );
    std::fs::write(&cnf, text).map_err(|e| e.to_string())?;
    let k = tmp_k.to_string_lossy().into_owned();
    let c = tmp_c.to_string_lossy().into_owned();
    let cf = cnf.to_string_lossy().into_owned();
    let cmds: [Vec<&str>; 2] = [
        vec!["ecparam", "-genkey", "-name", "prime256v1", "-noout", "-out", &k],
        vec!["req", "-new", "-x509", "-key", &k, "-config", &cf, "-sha256", "-days", "3650", "-out", &c],
    ];
    let mut res = Ok(());
    for cmd in cmds.iter() {
        match run_cmd(exe, cmd, 30) {
            Some((true, _, _)) => {}
            Some((false, _, err)) => {
                let e = err.trim();
                let tail: String = e.chars().rev().take(200).collect::<Vec<char>>().into_iter().rev().collect();
                res = Err(format!("openssl couldn't make the certificate: {}", tail));
                break;
            }
            None => {
                res = Err("openssl didn't finish making the certificate.".to_string());
                break;
            }
        }
    }
    let _ = std::fs::remove_file(&cnf);
    res
}

fn make_with_rcgen(san: &[String], tmp_c: &Path, tmp_k: &Path) -> Result<(), String> {
    let names: Vec<String> = san.iter().filter_map(|s| s.split_once(':').map(|(_, v)| v.to_string())).filter(|s| !s.is_empty()).collect();
    let mut params = rcgen::CertificateParams::new(names).map_err(|e| e.to_string())?;
    let mut dn = rcgen::DistinguishedName::new();
    dn.push(rcgen::DnType::CommonName, "Nimbus");
    params.distinguished_name = dn;
    params.not_after = rcgen::date_time_ymd(2036, 1, 1);
    let key = rcgen::KeyPair::generate().map_err(|e| e.to_string())?;
    let cert = params.self_signed(&key).map_err(|e| e.to_string())?;
    std::fs::write(tmp_k, key.serialize_pem()).map_err(|e| e.to_string())?;
    std::fs::write(tmp_c, cert.pem()).map_err(|e| e.to_string())?;
    Ok(())
}

fn chmod(p: &Path, mode: u32) {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(p, std::fs::Permissions::from_mode(mode));
    }
    #[cfg(not(unix))]
    {
        let _ = (p, mode);
    }
}

/// Make (or keep) the self-signed certificate and return its fingerprint. Regenerating changes the fingerprint, so
/// paired devices must pair again: only ever done on request. Uses the openssl command exactly like the Python
/// server when it exists, and makes the certificate itself otherwise (a NAS may not have openssl).
pub fn ensure_cert(regenerate: bool) -> Result<String, String> {
    let _g = CERT.lock().unwrap_or_else(|e| e.into_inner());
    let (cert, key) = cert_files();
    if cert.exists() && key.exists() && !regenerate {
        return Ok(fingerprint());
    }
    let d = tls_dir();
    std::fs::create_dir_all(&d).map_err(|e| format!("Couldn't make the HTTPS certificate: {}", e))?;
    chmod(&d, 0o700);
    let (tmp_c, tmp_k) = (d.join("cert.tmp"), d.join("key.tmp"));
    let san = san_entries();
    let made = match which("openssl").or_else(|| if is_exec(Path::new("/usr/bin/openssl")) { Some("/usr/bin/openssl".to_string()) } else { None }) {
        Some(exe) => make_with_openssl(&exe, &san, &d, &tmp_c, &tmp_k).or_else(|_| make_with_rcgen(&san, &tmp_c, &tmp_k)),
        None => make_with_rcgen(&san, &tmp_c, &tmp_k),
    };
    let res = made.and_then(|_| {
        chmod(&tmp_k, 0o600);
        server_config(&tmp_c, &tmp_k).map(|_| ()) // sanity: the pair must load before it replaces the old one
    })
    .and_then(|_| std::fs::rename(&tmp_k, &key).and_then(|_| std::fs::rename(&tmp_c, &cert)).map_err(|e| e.to_string()));
    for f in [&tmp_c, &tmp_k, &d.join("openssl.cnf")] {
        let _ = std::fs::remove_file(f);
    }
    match res {
        Ok(()) => Ok(fingerprint()),
        Err(e) => Err(format!("Couldn't make the HTTPS certificate: {}", truncate_chars(&e, 200))),
    }
}

/// SHA-256 of the certificate (hex, lower case): what the apps pin. "" when there is no certificate.
pub fn fingerprint() -> String {
    use sha2::{Digest, Sha256};
    let (cert, _) = cert_files();
    let f = match std::fs::File::open(&cert) {
        Ok(f) => f,
        Err(_) => return String::new(),
    };
    let mut r = std::io::BufReader::new(f);
    let first = rustls_pemfile::certs(&mut r).next();
    match first {
        Some(Ok(der)) => hex(Sha256::digest(der.as_ref()).as_slice()),
        _ => String::new(),
    }
}

// ---------------------------------------------------------------- extra listeners
fn find_sub(hay: &[u8], needle: &[u8]) -> bool {
    hay.windows(needle.len()).any(|w| w == needle)
}

fn mono() -> u64 {
    static T0: OnceLock<Instant> = OnceLock::new();
    T0.get_or_init(Instant::now).elapsed().as_secs()
}

async fn copy_stream<R: AsyncRead + Unpin, W: AsyncWrite + Unpin>(r: &mut R, w: &mut W, last: &AtomicU64) {
    let mut buf = vec![0u8; 64 * 1024];
    loop {
        match r.read(&mut buf).await {
            Ok(0) | Err(_) => return,
            Ok(n) => {
                last.store(mono(), Ordering::Relaxed);
                if w.write_all(&buf[..n]).await.is_err() {
                    return;
                }
                last.store(mono(), Ordering::Relaxed);
            }
        }
    }
}

async fn pipe<S: AsyncRead + AsyncWrite + Unpin>(client: S, ip: String, tls: bool, local: bool, internal_port: u16) {
    let (mut cr, mut cw) = tokio::io::split(client);
    let mut first: Vec<u8> = Vec::new();
    if !local {
        // remote peers get a deadline for their first request line + headers (loopback keeps none)
        let deadline = tokio::time::Instant::now() + Duration::from_secs(HEADER_TIMEOUT);
        let mut buf = [0u8; 8192];
        loop {
            if find_sub(&first, b"\r\n\r\n") || first.len() > 65536 {
                break;
            }
            match tokio::time::timeout_at(deadline, cr.read(&mut buf)).await {
                Ok(Ok(n)) if n > 0 => first.extend_from_slice(&buf[..n]),
                _ => {
                    let _ = cw.shutdown().await;
                    return;
                }
            }
        }
    }
    let upstream = match tokio::net::TcpStream::connect(("127.0.0.1", internal_port)).await {
        Ok(u) => u,
        Err(_) => return,
    };
    let _ = upstream.set_nodelay(true);
    let lport = match upstream.local_addr() {
        Ok(a) => a.port(),
        Err(_) => return,
    };
    peers().insert(lport, (ip, tls));
    let (mut ur, mut uw) = upstream.into_split();
    let last = AtomicU64::new(mono());
    {
        let c2s = async {
            if !first.is_empty() && uw.write_all(&first).await.is_err() {
                return;
            }
            copy_stream(&mut cr, &mut uw, &last).await;
            let _ = uw.shutdown().await;
            std::future::pending::<()>().await // the answer may still be on its way back
        };
        let s2c = async {
            copy_stream(&mut ur, &mut cw, &last).await;
            let _ = cw.shutdown().await;
        };
        let watchdog = async {
            if local {
                std::future::pending::<()>().await;
            }
            loop {
                tokio::time::sleep(Duration::from_secs(5)).await;
                if mono().saturating_sub(last.load(Ordering::Relaxed)) > REMOTE_IO_TIMEOUT {
                    break;
                }
            }
        };
        tokio::select! {
            _ = s2c => {}
            _ = c2s => {}
            _ = watchdog => {}
        }
    }
    peers().remove(&lport);
}

async fn serve_conn(sock: tokio::net::TcpStream, addr: SocketAddr, acceptor: Option<tokio_rustls::TlsAcceptor>, internal_port: u16) {
    let ip = match addr.ip() {
        IpAddr::V6(v6) => v6.to_ipv4_mapped().map(|v| v.to_string()).unwrap_or_else(|| v6.to_string()),
        IpAddr::V4(v4) => v4.to_string(),
    };
    let local = classify(&ip) == "loopback";
    let _ = sock.set_nodelay(true);
    match acceptor {
        Some(acc) => {
            // the handshake has its own deadline on this connection's own task, so a silent client never stalls others
            let tls = match tokio::time::timeout(Duration::from_secs(10), acc.accept(sock)).await {
                Ok(Ok(s)) => s,
                _ => return,
            };
            pipe(tls, ip, true, local, internal_port).await
        }
        None => pipe(sock, ip, false, local, internal_port).await,
    }
}

async fn accept_loop(listener: tokio::net::TcpListener, acceptor: Option<tokio_rustls::TlsAcceptor>, internal_port: u16) {
    let sem = CONNS.get_or_init(|| Arc::new(tokio::sync::Semaphore::new(MAX_EXTRA_CONNS))).clone();
    loop {
        let (sock, addr) = match listener.accept().await {
            Ok(x) => x,
            Err(_) => {
                tokio::time::sleep(Duration::from_millis(50)).await;
                continue;
            }
        };
        let permit = match sem.clone().try_acquire_owned() {
            Ok(p) => p,
            Err(_) => continue, // too many remote connections: drop this one
        };
        let acc = acceptor.clone();
        tokio::spawn(async move {
            let _permit = permit;
            serve_conn(sock, addr, acc, internal_port).await;
        });
    }
}

/// The main port when it is open to the network (--lan): its connections take the same guarded path as the other
/// listeners, so a network peer that never finishes its headers is cut off (slowloris), a silent one is dropped and
/// their number is capped. This computer's own connections keep no deadline and are never counted.
pub async fn serve_main(listener: tokio::net::TcpListener, internal_port: u16) {
    let sem = CONNS.get_or_init(|| Arc::new(tokio::sync::Semaphore::new(MAX_EXTRA_CONNS))).clone();
    loop {
        let (sock, addr) = match listener.accept().await {
            Ok(x) => x,
            Err(_) => {
                tokio::time::sleep(Duration::from_millis(50)).await;
                continue;
            }
        };
        let permit = if addr.ip().to_canonical().is_loopback() {
            None
        } else {
            match sem.clone().try_acquire_owned() {
                Ok(p) => Some(p),
                Err(_) => continue, // too many network connections: drop this one
            }
        };
        tokio::spawn(async move {
            let _permit = permit;
            serve_conn(sock, addr, None, internal_port).await;
        });
    }
}

/// The real peer of a connection that reached the internal listener: (address, came over TLS).
pub fn extra_peer(internal_source_port: u16) -> Option<(String, bool)> {
    peers().get(&internal_source_port).cloned()
}

fn open_listener(ctx: &Ctx, key: &Key) -> Result<tokio::task::JoinHandle<()>, String> {
    let (host, port, tls) = key;
    let acceptor = if *tls {
        ensure_cert(false)?;
        let (c, k) = cert_files();
        let cfg = match server_config(&c, &k) {
            Ok(cfg) => cfg,
            Err(e) => {
                // a certificate another program made (or an old one) that rustls can't load: make a fresh one rather
                // than leave the home network without HTTPS. Paired apps re-learn the fingerprint from the server.
                eprintln!("[remote] HTTPS certificate couldn't be loaded ({}); making a new one", e);
                ensure_cert(true)?;
                server_config(&c, &k)?
            }
        };
        Some(tokio_rustls::TlsAcceptor::from(Arc::new(cfg)))
    } else {
        None
    };
    let addr: SocketAddr = format!("{}:{}", host, port).parse().map_err(|_| "Bad listen address.".to_string())?;
    let mut std_l = None;
    let mut last_err = String::new();
    for _ in 0..20 {
        match std::net::TcpListener::bind(addr) {
            Ok(l) => {
                std_l = Some(l);
                break;
            }
            Err(e) if e.kind() == std::io::ErrorKind::AddrInUse => {
                // a listener we just closed may need a moment to let go of the port
                last_err = format!("Port {} is already in use by another app.", port);
                std::thread::sleep(Duration::from_millis(50));
            }
            Err(e) => return Err(truncate_chars(&e.to_string(), 200)),
        }
    }
    let std_l = std_l.ok_or(last_err)?;
    std_l.set_nonblocking(true).map_err(|e| e.to_string())?;
    let internal = ctx.internal_port;
    Ok(ctx.rt.spawn(async move {
        if let Ok(l) = tokio::net::TcpListener::from_std(std_l) {
            accept_loop(l, acceptor, internal).await;
        }
    }))
}

fn wanted() -> BTreeSet<Key> {
    let mut want = BTreeSet::new();
    let ctx = match CTX.get() {
        Some(c) => c,
        None => return want,
    };
    let s = settings();
    let tls_on = s.mode == "portforward" || (s.tls && (s.mode == "tailscale" || s.lan || ctx.bound_all));
    if tls_on {
        // a router rule names the port, so port-forward mode never moves; on the home network apps learn the port
        // from the server, so a busy 8443 mustn't leave Wi-Fi traffic unencrypted
        let shift = if s.mode == "portforward" { 0 } else { TLS_SHIFT.load(std::sync::atomic::Ordering::Relaxed) };
        want.insert(("0.0.0.0".to_string(), s.port.saturating_add(shift), true));
    }
    if !ctx.bound_all {
        if s.lan {
            let ip = lan_ip();
            if !ip.is_empty() {
                want.insert((ip, ctx.port, false));
            }
        }
        if s.mode == "tailscale" {
            let ip = tailscale(false).ip;
            if !ip.is_empty() {
                want.insert((ip, ctx.port, false));
            }
        }
    }
    want
}

fn apply_locked(ctx: &Ctx) {
    let want = wanted();
    {
        let mut s = st();
        let gone: Vec<Key> = s.listeners.keys().filter(|k| !want.contains(*k)).cloned().collect();
        for k in gone {
            if let Some(h) = s.listeners.remove(&k) {
                h.abort();
            }
        }
        s.errors.retain(|k, _| want.contains(k));
    }
    let have: Vec<Key> = st().listeners.keys().cloned().collect();
    for key in want.iter().filter(|k| !have.contains(*k)) {
        match open_listener(ctx, key) {
            Ok(h) => {
                eprintln!("[remote] listening on {}:{}{}", key.0, key.1, if key.2 { " (https)" } else { "" });
                let mut s = st();
                s.errors.remove(key);
                s.listeners.insert(key.clone(), h);
            }
            Err(e) => {
                let busy = e.contains("already in use");
                let shift = TLS_SHIFT.load(std::sync::atomic::Ordering::Relaxed);
                if busy && key.2 && shift < 5 && settings().mode != "portforward" {
                    TLS_SHIFT.store(shift + 1, std::sync::atomic::Ordering::Relaxed);
                    return apply_locked(ctx); // try the next port right away
                }
                eprintln!("[remote] couldn't listen on {}:{}{}: {}", key.0, key.1, if key.2 { " (https)" } else { "" }, e);
                st().errors.insert(key.clone(), e);
            }
        }
    }
    advertise();
}

/// Start / stop the extra listeners so they match the settings and this computer's current addresses.
pub fn apply() {
    if let Some(ctx) = CTX.get() {
        let _g = APPLY.lock().unwrap_or_else(|e| e.into_inner());
        apply_locked(ctx);
    }
}

/// After a new certificate: bring the HTTPS listener back up with it.
pub fn restart_tls() -> Value {
    if let Some(ctx) = CTX.get() {
        let _g = APPLY.lock().unwrap_or_else(|e| e.into_inner());
        {
            let mut s = st();
            let tls_keys: Vec<Key> = s.listeners.keys().filter(|k| k.2).cloned().collect();
            for k in tls_keys {
                if let Some(h) = s.listeners.remove(&k) {
                    h.abort();
                }
            }
        }
        apply_locked(ctx);
    }
    status()
}

fn kick() {
    let tx = st().kick.clone();
    if let Some(tx) = tx {
        let _ = tx.send(true);
    }
}

/// Called once from main() after init(): bring listeners up and keep them matched to changing addresses.
pub fn start() {
    {
        let mut s = st();
        if s.started {
            return;
        }
        s.started = true;
    }
    let (tx, rx) = mpsc::channel::<bool>();
    st().kick = Some(tx);
    let _ = std::thread::Builder::new().name("remote-listeners".into()).spawn(move || {
        let mut forced = false;
        loop {
            apply();
            let _ = tailscale(false); // kept warm here, so /api/remote/status never waits for the Tailscale CLI
            port_mapping(forced);
            forced = match rx.recv_timeout(Duration::from_secs(30)) {
                Ok(_) => {
                    while rx.try_recv().is_ok() {}
                    true
                }
                Err(mpsc::RecvTimeoutError::Timeout) => false,
                Err(mpsc::RecvTimeoutError::Disconnected) => {
                    std::thread::sleep(Duration::from_secs(30));
                    false
                }
            };
        }
    });
}

/// On the way out: stop announcing the server and take our rule off the router.
pub fn shutdown() {
    stop_advertising();
    portmap::release();
}

fn tls_up() -> bool {
    st().listeners.keys().any(|k| k.2)
}

/// Keep (or remove) the router's automatic port forward so it matches the settings. Slow when the router has to
/// be asked, so only the keeper loop calls it with work to do.
fn port_mapping(force: bool) -> Value {
    let s = settings();
    let on = s.mode == "portforward" && s.auto_map && tls_up();
    let lip = if on { lan_ip() } else { String::new() };
    portmap::tick(on, s.port, &lip, force)
}

/// The Settings card's "Try again" button.
pub fn retry_port_mapping() -> Value {
    port_mapping(true);
    status()
}

/// (host, port) other devices should use from the internet. The address you typed wins; otherwise the outside
/// address the router reported when it accepted the automatic rule.
fn public_endpoint() -> Option<(String, u16)> {
    let s = settings();
    if s.mode != "portforward" {
        return None;
    }
    let ext = portmap::external();
    let host = if !s.public_host.is_empty() { s.public_host.clone() } else { ext.as_ref().map(|e| e.0.clone()).unwrap_or_default() };
    if host.is_empty() {
        return None;
    }
    Some((host, ext.map(|e| e.1).unwrap_or(s.port)))
}

// ---------------------------------------------------------------- endpoints
/// /api/remote/*: status for the owner / a co-owner (this computer before accounts exist); changes only ever
/// from this computer itself.
pub fn endpoints(c: &crate::routes::Ctx) -> Option<crate::http::Resp> {
    use crate::http::Resp;
    let refused = || Some(Resp::error(403, "Remote access is set up on the computer running Nimbus."));
    if c.get() && c.path == "/api/remote/status" {
        if !c.settings_ok() {
            return refused();
        }
        return Some(Resp::json(&status(), 200));
    }
    if c.post() && c.path.starts_with("/api/remote/") {
        let admin_ok = if c.a.active { crate::accounts::rank(c.a.user.as_ref()) >= 2 } else { true };
        if !c.local() || !admin_ok || c.req.body.len() > 4096 {
            return refused();
        }
        let body = match c.body(4096) {
            Ok(b) => b,
            Err(e) => return Some(Resp::error(400, &e)),
        };
        return Some(match c.path {
            "/api/remote/settings" => crate::routes::ok_json(set_settings(&body)),
            "/api/remote/cert" => match ensure_cert(truthy(body.get("regenerate"))) {
                Ok(_) => Resp::json(&restart_tls(), 200),
                Err(e) => Resp::error(400, &e),
            },
            "/api/remote/publicip" => crate::routes::ok_json(lookup_public_ip()),
            "/api/remote/automap" => Resp::json(&retry_port_mapping(), 200),
            "/api/remote/test" => Resp::json(&test_reachable(), 200),
            _ => Resp::error(404, "Unknown remote endpoint"),
        });
    }
    None
}

// ---------------------------------------------------------------- LAN discovery (_nimbus._tcp)
/// Announce the server on the local network with the system's own mDNS tool (dns-sd on macOS, avahi-publish on
/// Linux). Only when a non-loopback listener exists.
fn advertise() {
    let ctx = match CTX.get() {
        Some(c) => c,
        None => return,
    };
    let (mut plain, tls_ports): (Vec<u16>, Vec<u16>) = {
        let s = st();
        (s.listeners.keys().filter(|k| !k.2).map(|k| k.1).collect(), s.listeners.keys().filter(|k| k.2).map(|k| k.1).collect())
    };
    plain.sort();
    if ctx.bound_all {
        plain.insert(0, ctx.port);
    }
    let port = plain.first().or_else(|| tls_ports.first()).cloned();
    let mut args: Option<Vec<String>> = None;
    if let Some(port) = port {
        let name = server_name();
        let fp = fingerprint();
        let txt = vec![
            format!("id={}", server_id()),
            format!("name={}", name),
            format!("v={}", ctx.version),
            format!("tls={}", tls_ports.first().map(|p| p.to_string()).unwrap_or_default()),
            format!("fp={}", if tls_ports.is_empty() { "" } else { &fp[..fp.len().min(16)] }),
            format!("http={}", plain.first().map(|p| p.to_string()).unwrap_or_default()),
        ];
        if which("dns-sd").is_some() {
            let mut a = vec!["dns-sd".to_string(), "-R".into(), name, "_nimbus._tcp".into(), "local".into(), port.to_string()];
            a.extend(txt);
            args = Some(a);
        } else if which("avahi-publish").is_some() {
            let mut a = vec!["avahi-publish".to_string(), "-s".into(), name, "_nimbus._tcp".into(), port.to_string()];
            a.extend(txt);
            args = Some(a);
        }
    }
    {
        let mut s = st();
        let same = match (&mut s.adv, &args) {
            (Some((child, cur)), Some(a)) => &*cur == a && matches!(child.try_wait(), Ok(None)),
            (None, None) => true,
            _ => false,
        };
        if same {
            return;
        }
    }
    stop_advertising();
    if let Some(a) = args {
        use std::process::{Command, Stdio};
        if let Ok(child) = Command::new(&a[0]).args(&a[1..]).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn() {
            st().adv = Some((child, a));
        }
    }
}

fn stop_advertising() {
    let adv = st().adv.take();
    if let Some((mut child, _)) = adv {
        let _ = child.kill();
        let _ = child.wait();
    }
}

// ---------------------------------------------------------------- status / helpers for the Settings card
/// Every address another device could use. Used by the Settings card and the pairing QR.
pub fn base_urls() -> Vec<Value> {
    let ctx = match CTX.get() {
        Some(c) => c,
        None => return vec![],
    };
    let s = settings();
    let mut urls = Vec::new();
    let keys: Vec<Key> = st().listeners.keys().cloned().collect();
    // where HTTPS really listens
    let (port, tport) = (ctx.port, keys.iter().find(|k| k.2).map(|k| k.1).unwrap_or(s.port));
    let tls_up = keys.iter().any(|k| k.2);
    let lip = lan_ip();
    if !lip.is_empty() && (ctx.bound_all || keys.contains(&(lip.clone(), port, false))) {
        urls.push(json!({"kind": "lan", "url": format!("http://{}:{}", lip, port), "tls": false}));
    }
    if !lip.is_empty() && tls_up {
        urls.push(json!({"kind": "lan", "url": format!("https://{}:{}", lip, tport), "tls": true}));
    }
    if s.mode == "tailscale" {
        let ts = tailscale(false);
        for host in [ts.name.clone(), ts.ip.clone()] {
            if !host.is_empty() && (ctx.bound_all || keys.contains(&(ts.ip.clone(), port, false))) {
                urls.push(json!({"kind": "tailscale", "url": format!("http://{}:{}", host, port), "tls": false}));
            }
        }
    }
    if tls_up {
        if let Some((h, p)) = public_endpoint() {
            let h = if h.contains(':') { format!("[{}]", h) } else { h };
            urls.push(json!({"kind": "public", "url": format!("https://{}:{}", h, p), "tls": true}));
        }
    }
    urls
}

fn ordered() -> Vec<Value> {
    let mut out = base_urls();
    let rank = |u: &Value| -> (i32, bool) {
        let kind = u["kind"].as_str().unwrap_or("");
        let tls = u["tls"].as_bool().unwrap_or(false);
        let k = match kind {
            "lan" => 0,
            "public" => 1,
            "tailscale" => 2,
            _ => 9,
        };
        (k, !tls) // https before http, always
    };
    out.sort_by_key(rank);
    out
}

/// Ordered addresses an app should try: home network first, then the direct internet address, then Tailscale.
/// A caller from the internet who hasn't signed in only learns the public address (it already knows that one).
pub fn candidates() -> Vec<Value> {
    let mut out = ordered();
    let (public, signed_in) = CALLER.with(|c| c.get());
    if public && !signed_in {
        out.retain(|u| u["kind"] == "public");
    }
    out.truncate(6);
    out
}

/// Plain list of base URLs for the pairing QR, in the order apps should try them. Capped so the QR stays scannable.
pub fn urls() -> Vec<String> {
    let mut out: Vec<String> = ordered().iter().filter_map(|u| u["url"].as_str().map(|s| s.to_string())).collect();
    out.truncate(4);
    out
}

pub fn status() -> Value {
    let s = settings();
    let ts = tailscale(false);
    let lip = lan_ip();
    let (keys, errors, advertising, last_test, public_ip) = {
        let mut g = st();
        let adv = match &mut g.adv {
            Some((child, _)) => matches!(child.try_wait(), Ok(None)),
            None => false,
        };
        (g.listeners.keys().cloned().collect::<Vec<Key>>(), g.errors.values().cloned().collect::<Vec<String>>(), adv, g.last_test.clone(), g.public_ip.clone())
    };
    let tls_up = keys.iter().any(|k| k.2);
    let auto = portmap::state();
    let mut out = json!({
        "mode": s.mode, "lan": s.lan, "tls": s.tls, "port": s.port, "publicHost": s.public_host,
        "ipLookupUrl": s.ip_lookup, "urls": base_urls(), "fingerprint": if tls_up { fingerprint() } else { String::new() },
        "lanIp": lip, "tailscale": {"installed": ts.installed, "ip": ts.ip, "name": ts.name},
        "authEnforced": auth_enforced(), "openssl": true,
        "serverId": server_id(), "name": server_name(), "advertising": advertising,
        "listeners": keys.iter().map(|(h, p, t)| json!({"host": h, "port": p, "tls": t})).collect::<Vec<Value>>(),
        "errors": errors,
        "rule": {"protocol": "TCP", "externalPort": s.port, "internalIp": lip, "internalPort": s.port},
        "publicIp": public_ip, "autoMap": s.auto_map, "auto": auto.clone(),
        "p2p": crate::p2p::status(CTX.get().map(|c| crate::p2p_enabled(&c.config)).unwrap_or(false)),
    });
    let ext = auto.get("externalIp").and_then(|v| v.as_str()).unwrap_or("");
    if out["publicIp"].as_str().unwrap_or("").is_empty() && portmap::kind_of(ext) == "public" {
        out["publicIp"] = json!(ext); // the router told us; no lookup website needed
    }
    if let Some(p) = auto.get("externalPort").and_then(|v| v.as_u64()).filter(|p| *p > 0) {
        out["rule"]["externalPort"] = json!(p);
    }
    if let Some(t) = last_test {
        out["reachable"] = t["ok"].clone();
        out["test"] = t;
    }
    out
}

/// Ask the lookup service the owner configured (nothing is contacted unless they set one and press the button).
pub fn lookup_public_ip() -> Result<Value, String> {
    use std::io::Read;
    let url = settings().ip_lookup;
    if url.is_empty() {
        return Err("Set an address lookup service first (for example https://api.ipify.org).".into());
    }
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(6)).redirects(2).build();
    let resp = agent.get(&url).set("User-Agent", "Nimbus").set("Accept", "text/plain").call().map_err(|_| "The lookup service didn't answer.".to_string())?;
    let mut buf = Vec::new();
    let _ = resp.into_reader().take(256).read_to_end(&mut buf);
    let text = String::from_utf8_lossy(&buf).trim().to_string();
    let ip: IpAddr = text.parse().map_err(|_| "The lookup service didn't return an address.".to_string())?;
    if classify(&ip.to_string()) != "public" {
        return Err("The lookup service returned a private address.".into());
    }
    st().public_ip = ip.to_string();
    Ok(json!({"ip": ip.to_string()}))
}

#[derive(Debug)]
struct AnyCert(Arc<rustls::crypto::CryptoProvider>);

impl rustls::client::danger::ServerCertVerifier for AnyCert {
    fn verify_server_cert(
        &self,
        _end_entity: &rustls::pki_types::CertificateDer<'_>,
        _intermediates: &[rustls::pki_types::CertificateDer<'_>],
        _server_name: &rustls::pki_types::ServerName<'_>,
        _ocsp_response: &[u8],
        _now: rustls::pki_types::UnixTime,
    ) -> Result<rustls::client::danger::ServerCertVerified, rustls::Error> {
        // the caller compares the certificate's fingerprint itself
        Ok(rustls::client::danger::ServerCertVerified::assertion())
    }
    fn verify_tls12_signature(
        &self,
        message: &[u8],
        cert: &rustls::pki_types::CertificateDer<'_>,
        dss: &rustls::DigitallySignedStruct,
    ) -> Result<rustls::client::danger::HandshakeSignatureValid, rustls::Error> {
        rustls::crypto::verify_tls12_signature(message, cert, dss, &self.0.signature_verification_algorithms)
    }
    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &rustls::pki_types::CertificateDer<'_>,
        dss: &rustls::DigitallySignedStruct,
    ) -> Result<rustls::client::danger::HandshakeSignatureValid, rustls::Error> {
        rustls::crypto::verify_tls13_signature(message, cert, dss, &self.0.signature_verification_algorithms)
    }
    fn supported_verify_schemes(&self) -> Vec<rustls::SignatureScheme> {
        self.0.signature_verification_algorithms.supported_schemes()
    }
}

/// The SHA-256 of whatever certificate answers at host:port (None when nothing speaks TLS there).
fn peer_cert_sha256(host: &str, port: u16) -> Option<String> {
    use sha2::{Digest, Sha256};
    let addr = (host, port).to_socket_addrs().ok()?.next()?;
    let mut sock = std::net::TcpStream::connect_timeout(&addr, Duration::from_secs(6)).ok()?;
    let _ = sock.set_read_timeout(Some(Duration::from_secs(6)));
    let _ = sock.set_write_timeout(Some(Duration::from_secs(6)));
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let cfg = rustls::ClientConfig::builder_with_provider(provider.clone())
        .with_safe_default_protocol_versions()
        .ok()?
        .dangerous()
        .with_custom_certificate_verifier(Arc::new(AnyCert(provider)))
        .with_no_client_auth();
    let name = rustls::pki_types::ServerName::try_from("nimbus.invalid".to_string()).ok()?;
    let mut conn = rustls::ClientConnection::new(Arc::new(cfg), name).ok()?;
    let mut rounds = 0;
    while conn.is_handshaking() {
        conn.complete_io(&mut sock).ok()?;
        rounds += 1;
        if rounds > 50 {
            return None;
        }
    }
    let der = conn.peer_certificates()?.first()?.clone();
    Some(hex(Sha256::digest(der.as_ref()).as_slice()))
}

/// Try our own public address. A router that can't loop back ("hairpin") fails this even when the outside world
/// gets through, so a failure here is a hint, not proof.
pub fn test_reachable() -> Value {
    let mut res = json!({"ok": false, "t": now_i()});
    match public_endpoint() {
        None => res["detail"] = json!("Turn on port forwarding and enter your public address first."),
        Some(_) if !tls_up() => res["detail"] = json!("The HTTPS listener isn't running."),
        Some((host, port)) => match peer_cert_sha256(&host, port) {
            Some(fp) if !fp.is_empty() && fp == fingerprint() => {
                res["ok"] = json!(true);
                res["detail"] = json!("Reached this Nimbus server at its public address.");
            }
            Some(_) => res["detail"] = json!("Something answered at that address, but it isn't this Nimbus server. Check the router rule."),
            None => {
                res["detail"] = json!("Couldn't reach the public address from inside your network. Many routers block that even when the rule works: try from mobile data to be sure.")
            }
        },
    }
    st().last_test = Some(res.clone());
    res
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn classify_matches_python() {
        for (ip, want) in [
            ("127.0.0.1", "loopback"),
            ("::1", "loopback"),
            ("::ffff:127.0.0.1", "loopback"),
            ("192.168.1.20", "private"),
            ("10.0.0.5", "private"),
            ("172.16.9.9", "private"),
            ("169.254.3.3", "private"),
            ("fe80::1", "private"),
            ("fe80::1%en0", "private"),
            ("100.101.102.103", "tailscale"),
            ("fd7a:115c:a1e0::1", "tailscale"),
            ("8.8.8.8", "public"),
            ("203.0.113.9", "private"),
            ("2001:4860:4860::8888", "public"),
            ("::ffff:8.8.4.4", "public"),
            ("junk", "public"),
            ("100.63.255.255", "public"),
            ("172.32.0.1", "public"),
        ] {
            assert_eq!(classify(ip), want, "{}", ip);
        }
    }

    #[test]
    fn hosts_and_lookups() {
        assert_eq!(clean_host("Home.Example.org."), "home.example.org");
        assert_eq!(clean_host("203.0.113.7"), "203.0.113.7");
        assert_eq!(clean_host("http://me.example.org"), "");
        assert_eq!(clean_host("a b"), "");
        assert_eq!(clean_host("me.example.org:8443"), "");
        assert!(clean_lookup("http://plain.example").is_err());
        assert!(clean_lookup("https://u:p@x.example").is_err());
        assert_eq!(clean_lookup("https://api.ipify.org").unwrap(), "https://api.ipify.org");
        assert_eq!(clean_lookup("").unwrap(), "");
    }

    #[test]
    fn pairing_link_limit_is_what_a_qr_code_holds() {
        let fits = "a".repeat(crate::accounts::QR_MAX_BYTES);
        assert!(crate::qr::matrix(&fits).is_some());
        assert!(crate::qr::matrix(&format!("{}a", fits)).is_none());
    }

    #[test]
    fn gate_without_a_server_refuses_the_internet() {
        let h = HashMap::new();
        assert!(gate("127.0.0.1", false, false, &h).is_none());
        assert!(gate("192.168.1.5", false, false, &h).is_none());
        assert!(gate("100.100.1.1", false, false, &h).is_none());
        assert_eq!(gate("8.8.8.8", true, false, &h).map(|d| d.0), Some(403));
        assert!(gate("8.8.8.8", false, true, &h).is_none());
    }
}
