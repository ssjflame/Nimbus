//! VPN guard for downloads (port of server/vpnguard.py): is a VPN up on this computer, and can the server switch
//! one on before handing a release to the torrent app? Generic through the operating system, no per-vendor APIs.
//!
//! macOS: `scutil --nc list`, `route -n get <public ip>`, `scutil --nwi` as a fallback; switching on with
//!        `scutil --nc start <service>` or `open -g -a <VPN app>`.
//! Linux: `ip route get <public ip>`; switching on is not attempted (status only).
//! Every command is a fixed argument list (no shell). Optional: bind qBittorrent to the VPN interface through its
//! local Web API so traffic stops if the VPN drops.
use crate::accounts::Accounts;
use crate::http::{Req, Resp};
use crate::util::{now, read_json, truthy, write_json};
use crate::App;
use regex::Regex;
use serde_json::{json, Map, Value};
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

const MODES: [&str; 3] = ["require", "ask", "off"];
// two halves of the address space: WireGuard-style 0/1 + 128/1 routes
const PROBE_IPS: [&str; 2] = ["1.1.1.1", "129.134.0.1"];
// Common VPN apps, recognised only by their bundle being installed. Tailscale is deliberately absent.
const KNOWN_APPS: [&str; 22] = [
    "ProtonVPN", "Proton VPN", "Mullvad VPN", "NordVPN", "ExpressVPN", "Surfshark", "WireGuard", "Windscribe", "Private Internet Access", "CyberGhost VPN", "IVPN",
    "AirVPN", "Eddie", "Viscosity", "Tunnelblick", "OpenVPN Connect", "TunnelBear", "Hide.me VPN", "Mozilla VPN", "IPVanish VPN", "PureVPN", "AdGuard VPN",
];
const FALLBACK_DIRS: [&str; 4] = ["/usr/sbin", "/sbin", "/usr/bin", "/bin"];

/// Bad request (400) or qBittorrent trouble (502).
#[derive(Debug, Clone, PartialEq)]
pub enum VErr {
    Value(String),
    Qbt(String),
}

fn val<T>(m: &str) -> Result<T, VErr> {
    Err(VErr::Value(m.to_string()))
}
fn qerr<T>(m: &str) -> Result<T, VErr> {
    Err(VErr::Qbt(m.to_string()))
}

fn re(cell: &'static OnceLock<Regex>, pat: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pat).expect("regex"))
}
fn vpn_iface_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"(?i)^(utun|ipsec|ppp|tun|tap|wg|proton|nordlynx|mullvad|wgpia|vpn|tailscale)")
}
/// mesh networks, not privacy VPNs
fn not_privacy_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"(?i)tailscale|zerotier")
}

// ------------------------------------------------------------------ helpers
fn platform() -> String {
    match std::env::var("NIMBUS_VPN_PLATFORM") {
        Ok(p) if !p.is_empty() => p,
        _ => (if cfg!(target_os = "macos") {
            "mac"
        } else if cfg!(target_os = "linux") {
            "linux"
        } else {
            "other"
        })
        .to_string(),
    }
}

#[cfg(unix)]
fn is_exec(p: &Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    p.metadata().map(|m| m.is_file() && m.permissions().mode() & 0o111 != 0).unwrap_or(false)
}
#[cfg(not(unix))]
fn is_exec(p: &Path) -> bool {
    p.is_file()
}

fn find_bin(name: &str) -> Option<PathBuf> {
    if let Some(path) = std::env::var_os("PATH") {
        for d in std::env::split_paths(&path) {
            let c = d.join(name);
            if is_exec(&c) {
                return Some(c);
            }
        }
    }
    FALLBACK_DIRS.iter().map(|d| Path::new(d).join(name)).find(|c| is_exec(c))
}

/// Run a fixed command; returns (exit code or None, stdout).
fn run(args: &[&str], timeout: u64) -> (Option<i32>, String) {
    let exe = match find_bin(args[0]) {
        Some(e) => e,
        None => return (None, String::new()),
    };
    let child = std::process::Command::new(exe).args(&args[1..]).stdin(std::process::Stdio::null()).stdout(std::process::Stdio::piped()).stderr(std::process::Stdio::null()).spawn();
    let mut child = match child {
        Ok(c) => c,
        Err(_) => return (None, String::new()),
    };
    let mut out = child.stdout.take();
    let reader = std::thread::spawn(move || {
        let mut s = Vec::new();
        if let Some(o) = out.as_mut() {
            let _ = o.read_to_end(&mut s);
        }
        String::from_utf8_lossy(&s).into_owned()
    });
    let deadline = Instant::now() + Duration::from_secs(timeout);
    loop {
        match child.try_wait() {
            Ok(Some(st)) => return (st.code(), reader.join().unwrap_or_default()),
            Ok(None) => {
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return (None, String::new());
                }
                std::thread::sleep(Duration::from_millis(15));
            }
            Err(_) => return (None, String::new()),
        }
    }
}

fn obj(v: Option<&Value>) -> Map<String, Value> {
    v.and_then(|x| x.as_object()).cloned().unwrap_or_default()
}

fn settings(app: &App) -> Map<String, Value> {
    obj(read_json(&app.config).get("vpn"))
}

/// qBittorrent connection: address/user under vpn.qbt, the password as top-level qbt_password (redacted in backups).
fn qbt_cfg(app: &App) -> Map<String, Value> {
    let cfg = read_json(&app.config);
    let mut q = obj(obj(cfg.get("vpn")).get("qbt"));
    q.shift_remove("pass");
    if let Some(p) = cfg.get("qbt_password").and_then(|v| v.as_str()) {
        if !p.is_empty() {
            q.insert("pass".into(), json!(p));
        }
    }
    q
}

fn sget<'a>(m: &'a Map<String, Value>, k: &str) -> &'a str {
    m.get(k).and_then(|v| v.as_str()).unwrap_or("")
}

fn clean_name(s: &str) -> bool {
    let n = s.chars().count();
    n > 0 && n <= 120 && !s.chars().any(|c| (c as u32) < 0x20 || c == '\x7f') && !s.starts_with('-')
}

// ------------------------------------------------------------------ detection
#[derive(Debug, Clone, PartialEq)]
pub struct Service {
    pub name: String,
    pub state: String,
    pub connected: bool,
    pub kind: String,
}

/// One line of `scutil --nc list`.
pub fn parse_nc_line(line: &str) -> Option<Service> {
    static R: OnceLock<Regex> = OnceLock::new();
    let m = re(&R, r#"^\*?\s*\((?P<state>[^)]*)\)\s+(?P<id>[0-9A-Fa-f-]{8,})\s+(?P<kind>.*?)\s*"(?P<name>[^"]+)"\s*(?:\[(?P<tag>[^\]]*)\])?"#).captures(line.trim())?;
    let name = m.name("name").map(|x| x.as_str()).unwrap_or("").trim().to_string();
    let kind = format!("{} {}", m.name("tag").map(|x| x.as_str()).unwrap_or(""), m.name("kind").map(|x| x.as_str()).unwrap_or("")).trim().to_string();
    if !clean_name(&name) || not_privacy_re().is_match(&name) || not_privacy_re().is_match(&kind) {
        return None;
    }
    let state = m.name("state").map(|x| x.as_str()).unwrap_or("").trim().to_string();
    Some(Service { connected: state.to_lowercase() == "connected", name, state, kind })
}

/// System VPN configurations (System Settings -> VPN), macOS only.
fn services() -> Vec<Service> {
    if platform() != "mac" {
        return vec![];
    }
    let (_, out) = run(&["scutil", "--nc", "list"], 6);
    out.lines().filter_map(parse_nc_line).collect()
}

fn app_dirs() -> Vec<PathBuf> {
    match std::env::var_os("NIMBUS_APPS_DIRS") {
        Some(env) => std::env::split_paths(&env).filter(|d| !d.as_os_str().is_empty()).collect(),
        None => {
            let home = std::env::var("HOME").unwrap_or_default();
            vec![PathBuf::from("/Applications"), PathBuf::from(home).join("Applications")]
        }
    }
}

/// Installed VPN apps from the known list (by bundle presence only).
fn apps() -> Vec<String> {
    if platform() != "mac" {
        return vec![];
    }
    let dirs = app_dirs();
    KNOWN_APPS.iter().filter(|name| dirs.iter().any(|d| d.join(format!("{}.app", name)).is_dir())).map(|s| s.to_string()).collect()
}

fn route_iface(ip: &str) -> Option<String> {
    static M: OnceLock<Regex> = OnceLock::new();
    static L: OnceLock<Regex> = OnceLock::new();
    match platform().as_str() {
        "mac" => {
            let (_, out) = run(&["route", "-n", "get", ip], 6);
            re(&M, r"(?m)^\s*interface:\s*(\S+)").captures(&out).map(|c| c[1].to_string())
        }
        "linux" => {
            let (_, out) = run(&["ip", "route", "get", ip], 6);
            re(&L, r"\bdev\s+(\S+)").captures(&out).map(|c| c[1].to_string())
        }
        _ => None,
    }
}

fn nwi_iface() -> Option<String> {
    let (_, out) = run(&["scutil", "--nwi"], 6);
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"Network interfaces:\s*(.+)").captures(&out).and_then(|c| c[1].split_whitespace().next().map(|s| s.to_string()))
}

fn is_vpn_iface(name: Option<&str>) -> bool {
    match name {
        Some(n) if !n.is_empty() && vpn_iface_re().is_match(n) => !not_privacy_re().is_match(n),
        _ => false,
    }
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Detected {
    pub active: bool,
    pub method: String,
    pub name: Option<String>,
    pub interface: Option<String>,
}

fn cache() -> &'static Mutex<(f64, Option<Detected>)> {
    static C: OnceLock<Mutex<(f64, Option<Detected>)>> = OnceLock::new();
    C.get_or_init(|| Mutex::new((0.0, None)))
}

/// Is internet traffic on this computer going through a VPN?
fn detect(app: &App, fresh: bool) -> Detected {
    if !fresh {
        let c = cache().lock().unwrap();
        if let Some(v) = &c.1 {
            if now() - c.0 < 3.0 {
                return v.clone();
            }
        }
    }
    let mut res = Detected { active: false, method: "none".into(), name: None, interface: None };
    let plat = platform();
    if plat == "other" {
        res.method = "unsupported".into();
    } else {
        let svc: Vec<Service> = services().into_iter().filter(|s| s.connected).collect();
        let mut iface: Option<String> = None;
        for ip in PROBE_IPS {
            let cand = route_iface(ip);
            if is_vpn_iface(cand.as_deref()) {
                iface = cand;
                break;
            }
        }
        let mut method = "route";
        if iface.is_none() && plat == "mac" && find_bin("route").is_none() {
            let cand = nwi_iface();
            if is_vpn_iface(cand.as_deref()) {
                iface = cand;
                method = "nwi";
            }
        }
        if let Some(s) = svc.first() {
            res = Detected { active: true, method: "service".into(), name: Some(s.name.clone()), interface: iface };
        } else if iface.is_some() {
            let s = settings(app);
            let mut guess = [sget(&s, "app"), sget(&s, "service")].iter().find(|x| !x.is_empty()).map(|x| x.to_string());
            if guess.is_none() {
                // exactly one VPN on this computer: it is almost certainly that one
                let mut both: Vec<String> = services().into_iter().map(|x| x.name).collect();
                both.extend(apps());
                let mut uniq = both.clone();
                uniq.sort();
                uniq.dedup();
                if uniq.len() == 1 {
                    guess = both.into_iter().next();
                }
            }
            res = Detected { active: true, method: method.into(), name: guess, interface: iface };
        }
    }
    *cache().lock().unwrap() = (now(), Some(res.clone()));
    res
}

// ------------------------------------------------------------------ settings + status
fn mode_of(s: &Map<String, Value>, have: Option<bool>) -> String {
    let m = sget(s, "mode");
    if MODES.contains(&m) {
        return m.to_string();
    }
    let have = have.unwrap_or_else(|| !services().is_empty() || !apps().is_empty());
    // default: insist when there is something the server can switch on
    (if have { "require" } else { "ask" }).to_string()
}

fn py_int(v: Option<&Value>) -> Option<i64> {
    match v {
        Some(Value::Number(n)) => n.as_i64().or_else(|| n.as_f64().map(|f| f.trunc() as i64)),
        Some(Value::String(s)) => s.trim().parse().ok(),
        Some(Value::Bool(b)) => Some(*b as i64),
        _ => None,
    }
}

fn wait_of(s: &Map<String, Value>) -> i64 {
    match s.get("wait") {
        None => 25,
        v => py_int(v).map(|n| n.clamp(5, 90)).unwrap_or(25),
    }
}

/// What "Connect VPN" would switch on: ("service"|"app", name).
fn target(s: &Map<String, Value>, svcs: &[Service], found: &[String]) -> Option<(&'static str, String)> {
    let (service, app) = (sget(s, "service"), sget(s, "app"));
    if !service.is_empty() && svcs.iter().any(|x| x.name == service) {
        return Some(("service", service.to_string()));
    }
    if !app.is_empty() && found.iter().any(|x| x == app) {
        return Some(("app", app.to_string()));
    }
    // the chosen one has gone: fall through to automatic
    if let Some(x) = svcs.first() {
        return Some(("service", x.name.clone()));
    }
    found.first().map(|x| ("app", x.clone()))
}

fn status(app: &App, fresh: bool) -> Value {
    let s = settings(app);
    let (svcs, found) = (services(), apps());
    let d = detect(app, fresh);
    let tgt = target(&s, &svcs, &found);
    let mut out = Map::new();
    out.insert("active".into(), json!(d.active));
    out.insert("method".into(), json!(d.method));
    out.insert("platform".into(), json!(platform()));
    out.insert("mode".into(), json!(mode_of(&s, Some(!svcs.is_empty() || !found.is_empty()))));
    out.insert("modeIsDefault".into(), json!(!MODES.contains(&sget(&s, "mode"))));
    out.insert("services".into(), json!(svcs.iter().map(|x| json!({"name": x.name, "connected": x.connected})).collect::<Vec<Value>>()));
    out.insert("apps".into(), json!(found));
    out.insert("service".into(), json!(sget(&s, "service")));
    out.insert("app".into(), json!(sget(&s, "app")));
    out.insert("wait".into(), json!(wait_of(&s)));
    out.insert("canConnect".into(), json!(tgt.is_some()));
    out.insert("target".into(), tgt.map(|(k, n)| json!({"kind": k, "name": n})).unwrap_or(Value::Null));
    if let Some(n) = d.name.filter(|n| !n.is_empty()) {
        out.insert("name".into(), json!(n));
    }
    if let Some(i) = d.interface.filter(|n| !n.is_empty()) {
        out.insert("interface".into(), json!(i));
    }
    let q = qbt_cfg(app);
    out.insert("qbt".into(), json!({"configured": truthy(q.get("url")), "url": sget(&q, "url"), "user": sget(&q, "user"), "hasPassword": truthy(q.get("pass")), "keepBound": truthy(q.get("keepBound"))}));
    Value::Object(out)
}

fn set_settings(app: &App, body: &Value) -> Result<Value, VErr> {
    let body = match body.as_object() {
        Some(b) => b,
        None => return val("Expected VPN settings."),
    };
    let mut cfg = read_json(&app.config);
    if !cfg.is_object() {
        cfg = json!({});
    }
    let mut s = obj(cfg.get("vpn"));
    if let Some(m) = body.get("mode") {
        match m {
            Value::String(x) if MODES.contains(&x.as_str()) => {
                s.insert("mode".into(), m.clone());
            }
            Value::Null => {
                s.shift_remove("mode");
            }
            Value::String(x) if x.is_empty() || x == "auto" => {
                s.shift_remove("mode");
            }
            _ => return val("Choose Require, Ask or Off."),
        }
    }
    if let Some(t) = body.get("target") {
        // "" = automatic, "service:<name>" or "app:<name>"
        s.shift_remove("service");
        s.shift_remove("app");
        if truthy(Some(t)) {
            let text = crate::util::py_str(Some(t));
            let (kind, name) = match text.find(':') {
                Some(i) => (&text[..i], &text[i + 1..]),
                None => (text.as_str(), ""),
            };
            if kind == "service" && services().iter().any(|x| x.name == name) {
                s.insert("service".into(), json!(name));
            } else if kind == "app" && apps().iter().any(|x| x == name) {
                s.insert("app".into(), json!(name));
            } else {
                return val("That VPN isn't on this computer any more.");
            }
        }
    }
    if body.contains_key("wait") {
        match py_int(body.get("wait")) {
            Some(n) => {
                s.insert("wait".into(), json!(n.clamp(5, 90)));
            }
            None => return val("Wait time must be a number of seconds."),
        }
    }
    if let Some(q) = body.get("qbt") {
        let old = obj(s.get("qbt"));
        let qo = q.as_object().filter(|m| !m.is_empty() && m.get("clear") != Some(&Value::Bool(true)));
        match qo {
            None => {
                s.shift_remove("qbt");
                if let Some(o) = cfg.as_object_mut() {
                    o.shift_remove("qbt_password");
                }
            }
            Some(q) => {
                let mut new: Map<String, Value> = old.into_iter().filter(|(k, _)| k != "pass").collect();
                if let Some(u) = q.get("url") {
                    new.insert("url".into(), json!(qbt_url(Some(u))?));
                }
                if let Some(u) = q.get("user") {
                    let user = u.as_str().unwrap_or("");
                    if user.chars().count() > 120 {
                        return val("That user name is too long.");
                    }
                    new.insert("user".into(), json!(user));
                }
                if let Some(p) = q.get("pass").and_then(|v| v.as_str()).filter(|p| !p.is_empty()) {
                    if p.chars().count() > 256 {
                        return val("That password is too long.");
                    }
                    cfg["qbt_password"] = json!(p);
                }
                if let Some(k) = q.get("keepBound") {
                    new.insert("keepBound".into(), json!(truthy(Some(k))));
                }
                if !truthy(new.get("url")) {
                    return val("Enter qBittorrent's Web UI address, e.g. http://localhost:8080");
                }
                s.insert("qbt".into(), Value::Object(new));
            }
        }
    }
    cfg["vpn"] = Value::Object(s);
    let _ = write_json(&app.config, &cfg);
    app.lib.invalidate();
    Ok(status(app, true))
}

// ------------------------------------------------------------------ switching on
fn start(kind: &str, name: &str) -> bool {
    if !clean_name(name) {
        return false;
    }
    match kind {
        "service" => run(&["scutil", "--nc", "start", name], 10).0 == Some(0),
        "app" => run(&["open", "-g", "-a", name], 10).0 == Some(0),
        _ => false,
    }
}

fn connect_lock() -> &'static Mutex<()> {
    static L: OnceLock<Mutex<()>> = OnceLock::new();
    L.get_or_init(|| Mutex::new(()))
}

/// Try to switch the VPN on and wait for it. Returns status() plus {tried, started}.
fn connect(app: &App) -> Value {
    let _g = connect_lock().lock().unwrap_or_else(|e| e.into_inner());
    let d = detect(app, true);
    let mut tried = Value::Null;
    let mut started = false;
    if !d.active && platform() == "mac" {
        let s = settings(app);
        if let Some((kind, name)) = target(&s, &services(), &apps()) {
            tried = json!({"kind": kind, "name": name});
            started = start(kind, &name);
            if started {
                let deadline = now() + wait_of(&s) as f64;
                while now() < deadline {
                    std::thread::sleep(Duration::from_secs(1));
                    if detect(app, true).active {
                        break;
                    }
                }
            }
        }
    }
    let mut out = status(app, true);
    out["tried"] = tried;
    out["started"] = json!(started);
    if truthy(out.get("active")) {
        keep_bound(app, &out);
    }
    out
}

/// Before a download is handed to the torrent app. kind "magnet" is opened by the device that clicked; kind "grab"
/// opens the .torrent on this computer. -> {ok, applies, mode, active, ask?, canConnect, name?, ...}
fn ensure(app: &App, kind: &str, local: bool, connect_now: bool) -> Value {
    let m = mode_of(&settings(app), None);
    if (kind == "magnet" && !local) || m == "off" {
        // opens on someone else's device: their own VPN is theirs to check
        return json!({"ok": true, "applies": false, "mode": m, "active": false});
    }
    let d = detect(app, true);
    if d.active {
        let mut st = status(app, false);
        keep_bound(app, &st);
        st["ok"] = json!(true);
        st["applies"] = json!(true);
        return st;
    }
    if m == "require" || connect_now {
        let mut st = connect(app);
        st["ok"] = json!(truthy(st.get("active")));
        st["applies"] = json!(true);
        return st;
    }
    let mut st = status(app, false);
    st["ok"] = json!(false);
    st["applies"] = json!(true);
    st["ask"] = json!(true);
    st
}

/// Server-side gate for /api/prowlarr/grab (the .torrent opens on this computer). True = go ahead.
pub fn allow_grab(app: &App, anyway: bool) -> bool {
    if anyway || mode_of(&settings(app), None) == "off" {
        return true;
    }
    detect(app, false).active
}

// ------------------------------------------------------------------ qBittorrent (optional, local Web API only)
fn qbt_url(value: Option<&Value>) -> Result<String, VErr> {
    let text = value.and_then(|v| v.as_str()).map(|s| s.trim()).unwrap_or("");
    if text.is_empty() {
        return val("Enter qBittorrent's Web UI address, e.g. http://localhost:8080");
    }
    let u = match crate::prowlarr::web_url(text) {
        Some(u) if matches!(u.host.as_str(), "localhost" | "127.0.0.1" | "::1") && u.query.is_empty() && u.fragment.is_empty() => u,
        _ => return val("Use qBittorrent's address on this computer, e.g. http://localhost:8080"),
    };
    let host = if u.host == "::1" { "[::1]".to_string() } else { u.host.clone() };
    let port = u.port.filter(|p| *p != 0).map(|p| format!(":{}", p)).unwrap_or_default();
    Ok(format!("{}://{}{}{}", u.scheme, host, port, u.path.trim_end_matches('/')))
}

fn form(data: &[(&str, String)]) -> String {
    let enc = |s: &str| {
        let mut out = String::new();
        for &c in s.as_bytes() {
            if c.is_ascii_alphanumeric() || matches!(c, b'_' | b'.' | b'-' | b'~') {
                out.push(c as char);
            } else if c == b' ' {
                out.push('+');
            } else {
                out.push_str(&format!("%{:02X}", c));
            }
        }
        out
    };
    data.iter().map(|(k, v)| format!("{}={}", enc(k), enc(v))).collect::<Vec<_>>().join("&")
}

struct Qbt {
    base: String,
    agent: ureq::Agent,
    cookies: Vec<String>,
}

impl Qbt {
    fn open(q: &Map<String, Value>) -> Result<Qbt, VErr> {
        let base = qbt_url(q.get("url"))?;
        let mut s = Qbt { base, agent: ureq::AgentBuilder::new().redirects(0).timeout(Duration::from_secs(6)).build(), cookies: vec![] };
        if truthy(q.get("user")) || truthy(q.get("pass")) {
            let ans = s.call("auth/login", Some(&[("username", sget(q, "user").to_string()), ("password", sget(q, "pass").to_string())]))?;
            if String::from_utf8_lossy(&ans).trim() != "Ok." {
                return qerr("qBittorrent refused the sign-in. Check the user name and password.");
            }
        }
        Ok(s)
    }

    fn call(&mut self, path: &str, data: Option<&[(&str, String)]>) -> Result<Vec<u8>, VErr> {
        let url = format!("{}/api/v2/{}", self.base, path);
        let mut r = match data {
            Some(_) => self.agent.post(&url),
            None => self.agent.get(&url),
        };
        r = r.set("Referer", &self.base).set("Origin", &self.base);
        if !self.cookies.is_empty() {
            r = r.set("Cookie", &self.cookies.join("; "));
        }
        let resp = match data {
            Some(d) => r.set("Content-Type", "application/x-www-form-urlencoded").send_string(&form(d)),
            None => r.call(),
        };
        let resp = match resp {
            Ok(resp) => resp,
            Err(ureq::Error::Status(_, resp)) => resp,
            Err(_) => return qerr("Couldn't reach qBittorrent. Is it open, with Web UI switched on?"),
        };
        match resp.status() {
            200..=299 => {}
            401 | 403 => return qerr("qBittorrent refused the sign-in. Check the user name and password."),
            code => return Err(VErr::Qbt(format!("qBittorrent answered HTTP {}.", code))),
        }
        for c in resp.all("set-cookie") {
            if let Some(pair) = c.split(';').next().map(|p| p.trim()).filter(|p| p.contains('=')) {
                let name = pair.split('=').next().unwrap_or("").to_string();
                self.cookies.retain(|x| x.split('=').next() != Some(name.as_str()));
                self.cookies.push(pair.to_string());
            }
        }
        let mut body = Vec::new();
        if resp.into_reader().take(2 * 1024 * 1024).read_to_end(&mut body).is_err() {
            return qerr("Couldn't reach qBittorrent. Is it open, with Web UI switched on?");
        }
        Ok(body)
    }
}

/// {configured, reachable, interface, bound, vpnInterface?, error?} - never fails.
fn qbt_status(app: &App) -> Value {
    let q = qbt_cfg(app);
    let d = detect(app, false);
    let mut out = Map::new();
    out.insert("configured".into(), json!(truthy(q.get("url"))));
    out.insert("reachable".into(), json!(false));
    out.insert("interface".into(), json!(""));
    out.insert("bound".into(), json!(false));
    let vpn_iface = d.interface.clone().filter(|i| !i.is_empty());
    if let Some(i) = &vpn_iface {
        out.insert("vpnInterface".into(), json!(i));
    }
    if !truthy(q.get("url")) {
        return Value::Object(out);
    }
    let strange = "qBittorrent sent an answer Nimbus didn't understand.";
    let prefs = Qbt::open(&q).and_then(|mut s| s.call("app/preferences", None));
    match prefs {
        Ok(body) => match serde_json::from_slice::<Value>(&body) {
            Ok(p) if p.is_object() => {
                let iface = match p.get("current_network_interface") {
                    Some(v) if truthy(Some(v)) => crate::util::py_str(Some(v)),
                    _ => String::new(),
                };
                out.insert("reachable".into(), json!(true));
                out.insert("bound".into(), json!(!iface.is_empty() && Some(&iface) == vpn_iface.as_ref()));
                out.insert("interface".into(), json!(iface));
            }
            _ => {
                out.insert("error".into(), json!(strange));
            }
        },
        Err(VErr::Qbt(m)) => {
            out.insert("error".into(), json!(m));
        }
        Err(VErr::Value(_)) => {
            out.insert("error".into(), json!(strange));
        }
    }
    Value::Object(out)
}

/// qBittorrent's torrent list (name, progress 0..1, state, size), for the episode list's "Downloading 42%".
/// None when qBittorrent isn't set up in Settings → Downloads · VPN or can't be reached.
pub fn qbt_torrents(app: &App) -> Option<Vec<Value>> {
    let q = qbt_cfg(app);
    if !truthy(q.get("url")) {
        return None;
    }
    let body = Qbt::open(&q).and_then(|mut s| s.call("torrents/info", None)).ok()?;
    let list: Value = serde_json::from_slice(&body).ok()?;
    Some(
        list.as_array()?
            .iter()
            .map(|t| json!({"name": t.get("name").cloned().unwrap_or(json!("")), "progress": t.get("progress").cloned().unwrap_or(json!(0)),
                             "state": t.get("state").cloned().unwrap_or(json!("")), "size": t.get("size").cloned().unwrap_or(Value::Null)}))
            .collect(),
    )
}

/// Point qBittorrent at the VPN's network interface (or back at "any" with unbind).
fn qbt_bind(app: &App, unbind: bool) -> Result<Value, VErr> {
    let q = qbt_cfg(app);
    if !truthy(q.get("url")) {
        return val("Add qBittorrent's Web UI address first.");
    }
    let mut iface = String::new();
    if !unbind {
        let d = detect(app, true);
        iface = d.interface.clone().unwrap_or_default();
        if !d.active || iface.is_empty() {
            return val("Connect your VPN first, so Nimbus can see which network interface it uses.");
        }
        if iface.len() > 32 || !iface.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b':' | b'-')) {
            return val("Unexpected interface name.");
        }
    }
    let mut s = Qbt::open(&q)?;
    let prefs = json!({"current_network_interface": iface, "current_interface_address": ""});
    s.call("app/setPreferences", Some(&[("json", prefs.to_string())]))?;
    Ok(qbt_status(app))
}

/// macOS can give the VPN a different interface name after reconnecting: follow it when asked to.
fn keep_bound(app: &App, st: &Value) {
    let q = qbt_cfg(app);
    let iface = st.get("interface").and_then(|v| v.as_str()).unwrap_or("");
    if !(truthy(q.get("url")) && truthy(q.get("keepBound")) && !iface.is_empty()) {
        return;
    }
    let cur = qbt_status(app);
    if truthy(cur.get("reachable")) && cur.get("interface").and_then(|v| v.as_str()) != Some(iface) {
        let _ = qbt_bind(app, false);
    }
}

// ------------------------------------------------------------------ HTTP
/// Strictly this computer: a loopback peer, not relayed by Tailscale Funnel or a proxy.
fn local_host(req: &Req) -> bool {
    if req.has_header("tailscale-funnel-request") || req.has_header("x-forwarded-for") || req.header("x-nimbus-via") == "p2p" {
        return false;
    }
    matches!(req.peer.as_str(), "127.0.0.1" | "::1" | "::ffff:127.0.0.1")
}

fn pick(st: &Value, keys: &[&str]) -> Value {
    let mut out = Map::new();
    for k in keys {
        if let Some(v) = st.get(*k) {
            out.insert(k.to_string(), v.clone());
        }
    }
    Value::Object(out)
}

fn vj(r: Result<Value, VErr>) -> Resp {
    match r {
        Ok(v) => Resp::json(&v, 200),
        Err(VErr::Value(m)) => Resp::error(400, &m),
        Err(VErr::Qbt(m)) => Resp::error(502, &m),
    }
}

pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    let (app, path) = (c.app, c.path);
    if !path.starts_with("/api/vpn/") {
        return None;
    }
    let allowed = app.accounts.can_use_prowlarr(c.a, c.req, Accounts::is_loopback(c.req));
    let refused = || Some(Resp::error(403, "The VPN check belongs to people who can add to the server."));
    // Python's is_this_computer(): a loopback peer that also addressed us as localhost (not a proxy relaying a device)
    let local = local_host(c.req) && Accounts::is_loopback(c.req);
    if c.get() {
        if path != "/api/vpn/status" && path != "/api/vpn/qbt" {
            return None;
        }
        if !allowed {
            return refused();
        }
        if path.ends_with("/qbt") {
            return Some(Resp::json(&if local { qbt_status(app) } else { json!({"configured": false}) }, 200));
        }
        let mut st = status(app, true);
        if !local {
            // other devices: just whether the server's VPN is on
            st = pick(&st, &["active", "mode", "name", "canConnect", "platform"]);
        }
        return Some(Resp::json(&st, 200));
    }
    if !c.post() {
        return None;
    }
    if !allowed || c.req.body.len() > 4096 {
        return refused();
    }
    let body: Value = if c.req.body.is_empty() {
        json!({})
    } else {
        match serde_json::from_slice(&c.req.body) {
            Ok(v) => v,
            Err(e) => return Some(Resp::error(400, &e.to_string())),
        }
    };
    if !body.is_object() {
        return Some(Resp::error(400, "Expected a JSON object."));
    }
    if path == "/api/vpn/ensure" {
        let kind = if body.get("kind").and_then(|v| v.as_str()) == Some("magnet") { "magnet" } else { "grab" };
        let mut st = ensure(app, kind, local, body.get("connect") == Some(&Value::Bool(true)));
        if !local {
            st = pick(&st, &["ok", "applies", "ask", "active", "mode", "name", "canConnect", "target", "wait"]);
        }
        return Some(Resp::json(&st, 200));
    }
    if !local {
        // settings and qBittorrent: only on the computer running the server
        return Some(Resp::error(403, "VPN settings are changed on the computer running Nimbus."));
    }
    Some(match path {
        "/api/vpn/settings" => vj(set_settings(app, &body)),
        "/api/vpn/connect" => Resp::json(&connect(app), 200),
        "/api/vpn/qbt/bind" => vj(qbt_bind(app, body.get("unbind") == Some(&Value::Bool(true)))),
        _ => Resp::error(404, "Unknown VPN endpoint"),
    })
}

// ------------------------------------------------------------------ qBittorrent for "Complete this series" (sercomp.rs)
fn verr_text(e: VErr) -> String {
    match e {
        VErr::Value(m) | VErr::Qbt(m) => m,
    }
}

impl Qbt {
    /// POST multipart/form-data (torrents/add with .torrent files).
    fn call_multipart(&mut self, path: &str, fields: &[(&str, String)], files: &[(String, Vec<u8>)]) -> Result<Vec<u8>, VErr> {
        let boundary = format!("----nimbus{}", crate::util::token_urlsafe(12).replace(['-', '_'], "x"));
        let mut body: Vec<u8> = Vec::new();
        for (k, v) in fields {
            body.extend_from_slice(format!("--{}\r\nContent-Disposition: form-data; name=\"{}\"\r\n\r\n{}\r\n", boundary, k, v).as_bytes());
        }
        for (name, data) in files {
            let safe: String = name.chars().filter(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_')).take(80).collect();
            body.extend_from_slice(format!("--{}\r\nContent-Disposition: form-data; name=\"torrents\"; filename=\"{}.torrent\"\r\nContent-Type: application/x-bittorrent\r\n\r\n", boundary, if safe.is_empty() { "nimbus".to_string() } else { safe }).as_bytes());
            body.extend_from_slice(data);
            body.extend_from_slice(b"\r\n");
        }
        body.extend_from_slice(format!("--{}--\r\n", boundary).as_bytes());
        let url = format!("{}/api/v2/{}", self.base, path);
        let mut r = self.agent.post(&url).set("Referer", &self.base).set("Origin", &self.base).set("Content-Type", &format!("multipart/form-data; boundary={}", boundary));
        if !self.cookies.is_empty() {
            r = r.set("Cookie", &self.cookies.join("; "));
        }
        let resp = match r.send_bytes(&body) {
            Ok(resp) => resp,
            Err(ureq::Error::Status(_, resp)) => resp,
            Err(_) => return qerr("Couldn't reach qBittorrent. Is it open, with Web UI switched on?"),
        };
        match resp.status() {
            200..=299 => {}
            401 | 403 => return qerr("qBittorrent refused the sign-in. Check the user name and password."),
            415 => return qerr("qBittorrent couldn't read one of the torrent files."),
            code => return Err(VErr::Qbt(format!("qBittorrent answered HTTP {}.", code))),
        }
        let mut out = Vec::new();
        let _ = resp.into_reader().take(64 * 1024).read_to_end(&mut out);
        Ok(out)
    }
}

/// Is qBittorrent's Web UI set up in Settings → Downloads (so downloads can be added silently)?
pub fn qbt_ready(app: &App) -> bool {
    truthy(qbt_cfg(app).get("url"))
}

/// Names of the torrents already in qBittorrent (lower-case), to skip releases that are already downloading.
pub fn qbt_names(app: &App) -> Result<Vec<String>, String> {
    let q = qbt_cfg(app);
    if !truthy(q.get("url")) {
        return Ok(vec![]);
    }
    let body = Qbt::open(&q).and_then(|mut s| s.call("torrents/info", None)).map_err(verr_text)?;
    let v: Value = serde_json::from_slice(&body).map_err(|_| "qBittorrent sent an answer Nimbus didn't understand.".to_string())?;
    Ok(v.as_array().map(|a| a.iter().filter_map(|t| t.get("name").and_then(|n| n.as_str())).map(|n| n.to_lowercase()).collect()).unwrap_or_default())
}

/// Add downloads through qBittorrent's Web UI: magnets in one call, .torrent files in another.
/// `category` / `savepath` are optional (empty = qBittorrent's defaults).
pub fn qbt_add(app: &App, magnets: &[String], torrents: &[(String, Vec<u8>)], category: &str, savepath: &str) -> Result<(), String> {
    let q = qbt_cfg(app);
    if !truthy(q.get("url")) {
        return Err("Add qBittorrent's Web UI address in Settings first.".into());
    }
    let mut s = Qbt::open(&q).map_err(verr_text)?;
    let mut extra: Vec<(&str, String)> = Vec::new();
    if !category.is_empty() {
        extra.push(("category", category.to_string()));
    }
    if !savepath.is_empty() {
        extra.push(("savepath", savepath.to_string()));
    }
    if !magnets.is_empty() {
        let mut f = vec![("urls", magnets.join("\n"))];
        f.extend(extra.iter().cloned());
        let ans = s.call("torrents/add", Some(f.as_slice())).map_err(verr_text)?;
        if String::from_utf8_lossy(&ans).trim().eq_ignore_ascii_case("fails.") {
            return Err("qBittorrent didn't accept the magnet links.".into());
        }
    }
    if !torrents.is_empty() {
        let ans = s.call_multipart("torrents/add", &extra, torrents).map_err(verr_text)?;
        if String::from_utf8_lossy(&ans).trim().eq_ignore_ascii_case("fails.") {
            return Err("qBittorrent didn't accept the torrent files.".into());
        }
    }
    // the next missing-episodes look sees these at once, and finished files land in the library
    crate::dlwatch::forget();
    crate::dlwatch::ensure_download_folder(app);
    Ok(())
}

/// Where qBittorrent saves finished downloads: Nimbus's own save path setting, else qBittorrent's default.
/// None when qBittorrent isn't set up or can't be reached.
pub fn qbt_save_path(app: &App) -> Option<String> {
    let q = qbt_cfg(app);
    if !truthy(q.get("url")) {
        return None;
    }
    let own = sget(&q, "savepath").trim().to_string();
    if !own.is_empty() {
        return Some(own);
    }
    let body = Qbt::open(&q).and_then(|mut s| s.call("app/defaultSavePath", None)).ok()?;
    let p = String::from_utf8_lossy(&body).trim().to_string();
    if p.is_empty() || p.starts_with('<') || p.starts_with('{') {
        None
    } else {
        Some(p)
    }
}

/// The category / save path for downloads Nimbus adds (Settings → Downloads → qBittorrent), if any.
pub fn qbt_target(app: &App) -> (String, String) {
    let q = qbt_cfg(app);
    (sget(&q, "category").to_string(), sget(&q, "savepath").to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nc_lines() {
        let s = parse_nc_line(r#"* (Disconnected)   2A2B3C4D-1111-2222-3333-444455556666 VPN (com.protonvpn.mac) "ProtonVPN"   [VPN:com.protonvpn.mac]"#).unwrap();
        assert_eq!((s.name.as_str(), s.state.as_str(), s.connected), ("ProtonVPN", "Disconnected", false));
        assert_eq!(s.kind, "VPN:com.protonvpn.mac VPN (com.protonvpn.mac)");
        let s = parse_nc_line(r#"* (Connected)      11111111-2222-3333-4444-555555555555 IPSec              "Work VPN"                       [IPSec]"#).unwrap();
        assert!(s.connected && s.name == "Work VPN");
        assert!(parse_nc_line(r#"* (Connected) 11111111-2222-3333-4444-555555555555 VPN (io.tailscale.ipn.macos) "Tailscale" [VPN:io.tailscale.ipn.macos]"#).is_none());
        assert!(parse_nc_line("Available network connection services in the current set (*=enabled):").is_none());
    }

    #[test]
    fn interfaces() {
        for ok in ["utun4", "wg0", "tun0", "ppp0", "nordlynx", "proton0", "ipsec0"] {
            assert!(is_vpn_iface(Some(ok)), "{}", ok);
        }
        for no in ["en0", "eth0", "tailscale0", "lo", ""] {
            assert!(!is_vpn_iface(Some(no)), "{}", no);
        }
        assert!(!is_vpn_iface(None));
    }

    #[test]
    fn qbt_urls() {
        assert_eq!(qbt_url(Some(&json!(" http://LOCALHOST:8080/ "))), Ok("http://localhost:8080".to_string()));
        assert_eq!(qbt_url(Some(&json!("https://127.0.0.1/qbt/"))), Ok("https://127.0.0.1/qbt".to_string()));
        assert_eq!(qbt_url(Some(&json!("http://[::1]:9"))), Ok("http://[::1]:9".to_string()));
        for bad in ["http://example.com:8080", "ftp://localhost", "http://localhost/?a=1", "http://u:p@localhost"] {
            assert!(matches!(qbt_url(Some(&json!(bad))), Err(VErr::Value(m)) if m.contains("this computer")), "{}", bad);
        }
        assert!(matches!(qbt_url(Some(&json!(""))), Err(VErr::Value(m)) if m.starts_with("Enter")));
        assert!(matches!(qbt_url(None), Err(VErr::Value(_))));
    }

    #[test]
    fn numbers_and_modes() {
        assert_eq!(py_int(Some(&json!(6))), Some(6));
        assert_eq!(py_int(Some(&json!(6.9))), Some(6));
        assert_eq!(py_int(Some(&json!(" 12 "))), Some(12));
        assert_eq!(py_int(Some(&json!("x"))), None);
        assert_eq!(py_int(Some(&json!(null))), None);
        let mut s = Map::new();
        assert_eq!(wait_of(&s), 25);
        s.insert("wait".into(), json!(200));
        assert_eq!(wait_of(&s), 90);
        s.insert("mode".into(), json!("off"));
        assert_eq!(mode_of(&s, Some(true)), "off");
        s.insert("mode".into(), json!("weird"));
        assert_eq!(mode_of(&s, Some(true)), "require");
        assert_eq!(mode_of(&s, Some(false)), "ask");
        let svcs = vec![Service { name: "A".into(), state: "".into(), connected: false, kind: "".into() }];
        let found = vec!["Mullvad VPN".to_string()];
        assert_eq!(target(&s, &svcs, &found), Some(("service", "A".to_string())));
        s.insert("app".into(), json!("Mullvad VPN"));
        assert_eq!(target(&s, &svcs, &found), Some(("app", "Mullvad VPN".to_string())));
        s.insert("service".into(), json!("gone"));
        assert_eq!(target(&s, &[], &[]), None);
        assert_eq!(form(&[("json", "{\"a\": \"b c\"}".to_string())]), "json=%7B%22a%22%3A+%22b+c%22%7D");
    }
}
