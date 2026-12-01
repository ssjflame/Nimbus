//! Accounts: users (scrypt passwords), per-device tokens, roles, invites, 6-digit + QR pairing, and the request gate.
//! A port of server/accounts.py that reads and writes the same DATA/accounts.json, so either server can run on the
//! same data folder. Not ported yet: security.py (two-factor, sign-in notices) and remote.py (TLS fingerprint, urls).
use crate::http::{Body, Req, Resp};
use crate::state;
use crate::util::*;
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard, OnceLock};

pub const PERMS: [&str; 3] = ["canAddToServer", "canDeleteFromServer", "canManageUsers"];
pub const MAX_PROFILES_PER_ACCOUNT: usize = 10;
const TOKEN_COOKIE: &str = "nimbus_token";
const MAX_USERS: usize = 50;
const MAX_DEVICES_PER_USER: usize = 30;
const PAIR_TTL: f64 = 300.0;
const PAIR_TRIES: u32 = 5;
const INVITE_TTL: f64 = 7.0 * 86400.0;
const FAIL_LIMIT: usize = 5;
const FAIL_WINDOW: f64 = 300.0;
const SCRYPT_LOG_N: u8 = 14;
const SCRYPT_R: u32 = 8;
const SCRYPT_P: u32 = 1;
const INVITE_ALPHABET: &[u8] = b"ABCDEFGHJKLMNPQRSTUVWXYZ23456789";

fn is_zero64(n: &u64) -> bool {
    *n == 0
}
fn is_zero32(n: &u32) -> bool {
    *n == 0
}

#[derive(Clone, Serialize, Deserialize, Debug)]
pub struct Pw {
    pub alg: String,
    #[serde(default, skip_serializing_if = "is_zero64")]
    pub n: u64,
    #[serde(default, skip_serializing_if = "is_zero32")]
    pub r: u32,
    #[serde(default, skip_serializing_if = "is_zero32")]
    pub p: u32,
    /// only in "pbkdf2-sha256" records (written by a Python server whose hashlib has no scrypt, e.g. macOS's own)
    #[serde(default, skip_serializing_if = "is_zero64")]
    pub iter: u64,
    pub salt: String,
    pub hash: String,
}

#[derive(Clone, Serialize, Deserialize, Debug)]
pub struct User {
    pub id: String,
    pub name: String,
    pub role: String,
    #[serde(default)]
    pub created: Option<i64>,
    #[serde(default)]
    pub pw: Option<Pw>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub perms: Option<Map<String, Value>>,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

#[derive(Clone, Serialize, Deserialize, Debug)]
#[serde(rename_all = "camelCase")]
pub struct Device {
    pub id: String,
    pub user_id: String,
    pub name: String,
    pub platform: String,
    #[serde(default)]
    pub created: Option<i64>,
    #[serde(default)]
    pub last_seen: Option<i64>,
    pub token_hash: String,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

#[derive(Clone, Serialize, Deserialize, Debug)]
#[serde(rename_all = "camelCase")]
pub struct Invite {
    pub code: String,
    pub user_id: String,
    pub expires: f64,
}

#[derive(Clone, Serialize, Deserialize, Debug)]
pub struct AccFile {
    #[serde(default = "one")]
    pub v: u32,
    #[serde(default)]
    pub server: Map<String, Value>,
    #[serde(default)]
    pub settings: Map<String, Value>,
    pub users: Vec<User>,
    #[serde(default)]
    pub devices: Vec<Device>,
    #[serde(default)]
    pub invites: Vec<Invite>,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

fn one() -> u32 {
    1
}

fn blank() -> AccFile {
    let mut settings = Map::new();
    settings.insert("requireLocalSignIn".into(), Value::Bool(false));
    AccFile { v: 1, server: Map::new(), settings, users: vec![], devices: vec![], invites: vec![], extra: Map::new() }
}

struct Pair {
    user: String,
    expires: f64,
    tries: u32,
}

struct Inner {
    cache: Option<AccFile>,
    broken: bool,
    fails: HashMap<(String, String), Vec<f64>>,
    pairs: HashMap<String, Pair>,
}

pub struct Accounts {
    file: PathBuf,
    data_dir: PathBuf,
    pub brand: String,
    pub version: i64,
    pub port: u16,
    inner: Mutex<Inner>,
}

/// Who is making this request. active = accounts are set up; local = this computer acting as the owner.
#[derive(Clone, Default)]
pub struct Auth {
    pub active: bool,
    pub local: bool,
    pub user: Option<User>,
    pub device: Option<Device>,
    pub loopback: bool,
}

impl Auth {
    pub fn uid(&self) -> Option<&str> {
        self.user.as_ref().map(|u| u.id.as_str())
    }
    /// may add to / edit the library
    pub fn admin(&self) -> bool {
        has_perm(self.user.as_ref(), "canAddToServer")
    }
}

/// What the largest QR code qr.rs makes can hold (version 13, level M, byte mode).
pub const QR_MAX_BYTES: usize = 331;

pub struct AuthError {
    pub code: u16,
    pub msg: String,
    pub retry: Option<i64>,
    /// extra fields for the client, e.g. {"twoFactor": "required"}
    pub extra: Option<Value>,
}

pub(crate) fn err<T>(code: u16, msg: &str) -> Result<T, AuthError> {
    Err(AuthError { code, msg: msg.to_string(), retry: None, extra: None })
}

pub enum Gate {
    Done(Resp),
    Pass(Auth),
}

fn re(cell: &'static OnceLock<Regex>, pat: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pat).expect("regex"))
}

fn loopback_host(host: &str) -> bool {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"(?i)^(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?$").is_match(host)
}

pub fn rank_of(role: &str) -> i32 {
    match role {
        "owner" => 3,
        "coowner" => 2,
        "admin" => 1,
        _ => 0,
    }
}

pub fn rank(user: Option<&User>) -> i32 {
    user.map(|u| rank_of(&u.role)).unwrap_or(-1)
}

pub fn perms(user: Option<&User>) -> Map<String, Value> {
    let mut out = Map::new();
    let u = match user {
        None => {
            for k in PERMS {
                out.insert(k.into(), Value::Bool(false));
            }
            return out;
        }
        Some(u) => u,
    };
    let r = rank(Some(u));
    out.insert("canAddToServer".into(), Value::Bool(r >= 1));
    out.insert("canDeleteFromServer".into(), Value::Bool(r >= 2));
    out.insert("canManageUsers".into(), Value::Bool(r >= 2));
    if r < 3 {
        if let Some(p) = &u.perms {
            for (k, v) in p {
                if out.contains_key(k) && v.is_boolean() {
                    out.insert(k.clone(), v.clone());
                }
            }
        }
        if r < 2 {
            out.insert("canManageUsers".into(), Value::Bool(false));
        }
    }
    out
}

pub fn has_perm(user: Option<&User>, perm: &str) -> bool {
    perms(user).get(perm).and_then(|v| v.as_bool()).unwrap_or(false)
}

fn public_user(u: &User) -> Value {
    json!({"id": u.id, "name": u.name, "role": u.role, "rank": rank(Some(u)), "perms": Value::Object(perms(Some(u)))})
}

fn public_device(d: &Device, current: Option<&Device>) -> Value {
    json!({"id": d.id, "name": d.name, "platform": d.platform, "created": d.created, "lastSeen": d.last_seen,
           "current": current.map(|c| c.id == d.id).unwrap_or(false)})
}

fn clean_name(v: Option<&Value>, limit: usize) -> String {
    let raw = match v {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(other) => other.to_string(),
    };
    let stripped: String = raw.chars().filter(|c| !(c.is_control() && (*c as u32) < 0x20) && *c != '\u{7f}' && *c != '<' && *c != '>').collect();
    let collapsed = stripped.split_whitespace().collect::<Vec<_>>().join(" ");
    truncate_chars(&collapsed, limit)
}

pub(crate) fn fold(s: &str) -> String {
    s.to_lowercase()
}

fn check_password(v: Option<&Value>) -> Result<String, AuthError> {
    match v.and_then(|x| x.as_str()) {
        Some(s) if s.chars().count() >= 8 => {
            if s.chars().count() > 256 {
                return err(400, "That password is too long.");
            }
            Ok(s.to_string())
        }
        _ => err(400, "Use a password of at least 8 characters."),
    }
}

fn scrypt_raw(pw: &[u8], salt: &[u8], log_n: u8, r: u32, p: u32, len: usize) -> Option<Vec<u8>> {
    let params = scrypt::Params::new(log_n, r, p, len).ok()?;
    let mut out = vec![0u8; len];
    scrypt::scrypt(pw, salt, &params, &mut out).ok()?;
    Some(out)
}

fn hash_pw(pw: &str) -> Pw {
    let salt = random_bytes(16);
    let h = scrypt_raw(pw.as_bytes(), &salt, SCRYPT_LOG_N, SCRYPT_R, SCRYPT_P, 32).unwrap_or_default();
    Pw { alg: "scrypt".into(), n: 1u64 << SCRYPT_LOG_N, r: SCRYPT_R, p: SCRYPT_P, iter: 0, salt: hex(&salt), hash: hex(&h) }
}

pub(crate) fn verify_pw(pw: Option<&Value>, rec: Option<&Pw>) -> bool {
    let (pw, rec) = match (pw.and_then(|v| v.as_str()), rec) {
        (Some(p), Some(r)) if r.alg == "scrypt" || r.alg == "pbkdf2-sha256" => (p, r),
        _ => {
            // burn the same time as a real check so a missing user can't be told apart by timing
            let _ = scrypt_raw(b"x", &[b'0'; 16], SCRYPT_LOG_N, SCRYPT_R, SCRYPT_P, 32);
            return false;
        }
    };
    if rec.alg == "pbkdf2-sha256" {
        let (salt, want) = match (unhex(&rec.salt), unhex(&rec.hash)) {
            (Some(s), Some(w)) => (s, w),
            _ => return false,
        };
        if !(10000..=5000000).contains(&rec.iter) || want.is_empty() || want.len() > 32 {
            return false;
        }
        let bytes = pw.as_bytes();
        let bytes = if bytes.len() > 1024 { &bytes[..1024] } else { bytes };
        let h = crate::parental::pbkdf2_sha256(bytes, &salt, rec.iter as u32);
        return ct_eq(&hex(&h[..want.len()]), &hex(&want));
    }
    if rec.n < 2 || !rec.n.is_power_of_two() || rec.n > (1 << 20) || rec.hash.len() < 2 {
        return false;
    }
    let log_n = rec.n.trailing_zeros() as u8;
    let salt = match unhex(&rec.salt) {
        Some(s) => s,
        None => return false,
    };
    let bytes = pw.as_bytes();
    let bytes = if bytes.len() > 1024 { &bytes[..1024] } else { bytes };
    match scrypt_raw(bytes, &salt, log_n, rec.r, rec.p, rec.hash.len() / 2) {
        Some(h) => ct_eq(&hex(&h), &rec.hash),
        None => false,
    }
}

fn token_hash(token: &str) -> String {
    hex(&Sha256::digest(token.as_bytes()))
}

fn new_id(prefix: &str, taken: &[&str]) -> String {
    loop {
        let i = format!("{}{}", prefix, token_hex(5));
        if !taken.contains(&i.as_str()) {
            return i;
        }
    }
}

fn platform(v: Option<&Value>) -> String {
    let s = py_str(v).to_lowercase();
    let s: String = s.chars().filter(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == '_' || *c == '-').take(20).collect();
    if s.is_empty() {
        "unknown".into()
    } else {
        s
    }
}

fn find_user<'a>(d: &'a AccFile, uid: Option<&str>, name: Option<&str>) -> Option<&'a User> {
    d.users.iter().find(|u| uid.map(|x| u.id == x).unwrap_or(false) || name.map(|n| fold(&u.name) == fold(n)).unwrap_or(false))
}

fn find_user_idx(d: &AccFile, uid: &str) -> Option<usize> {
    d.users.iter().position(|u| u.id == uid)
}

fn new_device(d: &mut AccFile, user_id: &str, name: Option<&Value>, plat: Option<&Value>) -> (String, Device) {
    let token = token_urlsafe(32);
    let now = now_i();
    let id = {
        let taken: Vec<&str> = d.devices.iter().map(|x| x.id.as_str()).collect();
        new_id("d", &taken)
    };
    let mut nm = clean_name(name, 40);
    if nm.is_empty() {
        nm = "Device".into();
    }
    let dev = Device {
        id,
        user_id: user_id.to_string(),
        name: nm,
        platform: platform(plat),
        created: Some(now),
        last_seen: Some(now),
        token_hash: token_hash(&token),
        extra: Map::new(),
    };
    loop {
        let mine: Vec<(i64, String)> = d.devices.iter().filter(|x| x.user_id == user_id).map(|x| (x.last_seen.unwrap_or(0), x.id.clone())).collect();
        if mine.len() < MAX_DEVICES_PER_USER {
            break;
        }
        let oldest = mine.iter().min_by_key(|x| x.0).map(|x| x.1.clone()).unwrap_or_default();
        d.devices.retain(|x| x.id != oldest);
    }
    d.devices.push(dev.clone());
    (token, dev)
}

fn cookie(token: &str, clear: bool) -> (String, String) {
    if clear {
        ("Set-Cookie".into(), format!("{}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0", TOKEN_COOKIE))
    } else {
        ("Set-Cookie".into(), format!("{}={}; Path=/; HttpOnly; SameSite=Lax; Max-Age={}", TOKEN_COOKIE, token, 400 * 86400))
    }
}

fn send(v: Value, code: u16, headers: Vec<(String, String)>) -> Resp {
    let mut r = Resp::json(&v, code);
    r.headers.extend(headers);
    r
}

pub(crate) fn body(req: &Req) -> Result<Map<String, Value>, AuthError> {
    if req.body.len() > 4096 {
        return err(400, "Request too large.");
    }
    if req.body.is_empty() {
        return Ok(Map::new());
    }
    match serde_json::from_slice::<Value>(&req.body) {
        Ok(Value::Object(m)) => Ok(m),
        Ok(_) => err(400, "Expected a JSON object."),
        Err(_) => err(400, "Expected JSON."),
    }
}

fn fmt_invite(code: &str) -> String {
    if code.len() > 5 {
        format!("{}-{}", &code[..5], &code[5..])
    } else {
        code.to_string()
    }
}

fn exempt(path: &str, method: &str) -> bool {
    if path.starts_with("/api/") {
        return (method == "GET" || method == "HEAD") && (path == "/api/status" || path == "/api/ping");
    }
    !(path.starts_with("/media/") || path.starts_with("/subs/"))
}

fn lan_ips() -> Vec<String> {
    let mut ips: Vec<String> = Vec::new();
    for target in ["10.255.255.255:1", "192.168.255.255:1", "100.100.100.100:1"] {
        if let Ok(s) = std::net::UdpSocket::bind("0.0.0.0:0") {
            if s.connect(target).is_ok() {
                if let Ok(a) = s.local_addr() {
                    let ip = a.ip().to_string();
                    if !ip.starts_with("127.") && ip != "0.0.0.0" && !ips.contains(&ip) {
                        ips.push(ip);
                    }
                }
            }
        }
    }
    ips
}

impl Accounts {
    pub fn new(data_dir: &Path, brand: &str, version: i64, port: u16) -> Accounts {
        Accounts {
            file: data_dir.join("accounts.json"),
            data_dir: data_dir.to_path_buf(),
            brand: brand.to_string(),
            version,
            port,
            inner: Mutex::new(Inner { cache: None, broken: false, fails: HashMap::new(), pairs: HashMap::new() }),
        }
    }

    fn lock(&self) -> MutexGuard<'_, Inner> {
        self.inner.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn read(path: &Path) -> Option<AccFile> {
        let b = std::fs::read(path).ok()?;
        serde_json::from_slice::<AccFile>(&b).ok()
    }

    fn load<'a>(&self, g: &'a mut Inner) -> &'a mut AccFile {
        if g.cache.is_none() {
            let mut d = None;
            g.broken = false;
            if self.file.exists() {
                d = Self::read(&self.file);
                if d.is_none() {
                    let bak = self.sibling(".bak");
                    d = Self::read(&bak);
                    if d.is_none() {
                        g.broken = true; // never fall open: a damaged file must not silently turn sign-in off
                    }
                }
            }
            let mut d = d.unwrap_or_else(blank);
            if !d.settings.contains_key("requireLocalSignIn") {
                d.settings.insert("requireLocalSignIn".into(), Value::Bool(false));
            }
            g.cache = Some(d);
        }
        g.cache.as_mut().expect("cache")
    }

    fn sibling(&self, suffix: &str) -> PathBuf {
        let mut name = self.file.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
        name.push_str(suffix);
        self.file.with_file_name(name)
    }

    fn write_private(path: &Path, data: &[u8]) -> std::io::Result<()> {
        use std::io::Write;
        let mut opts = std::fs::OpenOptions::new();
        opts.write(true).create(true).truncate(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        let mut f = opts.open(path)?;
        f.write_all(data)
    }

    fn save(&self, g: &mut Inner) {
        if let Some(p) = self.file.parent() {
            let _ = std::fs::create_dir_all(p);
        }
        if g.broken && self.file.exists() {
            let _ = std::fs::rename(&self.file, self.sibling(".damaged"));
        } else if self.file.exists() {
            if let Ok(old) = std::fs::read(&self.file) {
                let _ = Self::write_private(&self.sibling(".bak"), &old);
            }
        }
        g.broken = false;
        let text = match &g.cache {
            Some(c) => serde_json::to_vec(c).unwrap_or_else(|_| b"{}".to_vec()),
            None => return,
        };
        let tmp = self.sibling(".tmp");
        if Self::write_private(&tmp, &text).is_ok() {
            let _ = std::fs::rename(&tmp, &self.file);
        }
    }

    fn default_server_name(&self) -> String {
        let host = std::fs::read_to_string("/etc/hostname").ok().map(|s| s.trim().to_string()).filter(|s| !s.is_empty());
        let host = host.or_else(|| std::env::var("HOSTNAME").ok()).or_else(|| std::env::var("COMPUTERNAME").ok()).unwrap_or_default();
        let host = host.split('.').next().unwrap_or("").to_string();
        truncate_chars(if host.is_empty() { &self.brand } else { &host }, 40)
    }

    pub fn server_info(&self) -> Value {
        let mut g = self.lock();
        let need_save;
        let (id, name) = {
            let d = self.load(&mut g);
            need_save = !truthy(d.server.get("id"));
            if need_save {
                d.server.insert("id".into(), Value::String(token_hex(8)));
                d.server.entry("name").or_insert(Value::String(String::new()));
            }
            (py_str(d.server.get("id")), py_str(d.server.get("name")))
        };
        if need_save {
            self.save(&mut g);
        }
        drop(g);
        let name = if name.is_empty() { self.default_server_name() } else { name };
        let mut out = json!({"id": id, "name": name, "version": self.version});
        // remote access (remote.rs): the HTTPS fingerprint apps pin, and the addresses they should try in order
        let fp = crate::remote::fingerprint();
        if !fp.is_empty() {
            out["fingerprint"] = json!(fp);
        }
        let urls = crate::remote::candidates();
        if !urls.is_empty() {
            out["urls"] = json!(urls);
        }
        if let Some(p) = crate::p2p::public_info() {
            out["p2p"] = p; // zero-setup remote access: the iroh id (and relay) other devices connect to
        }
        out
    }

    /// ids of the devices signed in to this account
    pub(crate) fn device_ids(&self, uid: &str) -> Vec<String> {
        let mut g = self.lock();
        self.load(&mut g).devices.iter().filter(|d| d.user_id == uid).map(|d| d.id.clone()).collect()
    }

    pub fn is_setup(&self) -> bool {
        let mut g = self.lock();
        self.load(&mut g).users.iter().any(|u| u.role == "owner" && u.pw.is_some())
    }

    fn require_local(&self) -> bool {
        let mut g = self.lock();
        truthy(self.load(&mut g).settings.get("requireLocalSignIn"))
    }

    // ---------------------------------------------------------------- rate limiting
    fn limited(&self, kind: &str, key: &str) -> i64 {
        let now = now();
        let mut g = self.lock();
        let k = (kind.to_string(), key.to_string());
        let ts: Vec<f64> = g.fails.get(&k).map(|v| v.iter().cloned().filter(|t| now - t < FAIL_WINDOW).collect()).unwrap_or_default();
        if ts.is_empty() {
            g.fails.remove(&k);
            return 0;
        }
        let wait = if ts.len() >= FAIL_LIMIT { std::cmp::max(1, (FAIL_WINDOW - (now - ts[0])) as i64 + 1) } else { 0 };
        g.fails.insert(k, ts);
        wait
    }

    pub(crate) fn fail(&self, kind: &str, key: &str) {
        let mut g = self.lock();
        g.fails.entry((kind.to_string(), key.to_string())).or_default().push(now());
        if g.fails.len() > 5000 {
            let t = now();
            g.fails.retain(|_, v| v.last().map(|l| t - l <= FAIL_WINDOW).unwrap_or(false));
        }
    }

    fn clear(&self, kind: &str, key: &str) {
        self.lock().fails.remove(&(kind.to_string(), key.to_string()));
    }

    pub(crate) fn guard(&self, ip: &str, name: Option<&str>) -> Result<(), AuthError> {
        let mut wait = self.limited("ip", ip);
        if let Some(n) = name {
            wait = std::cmp::max(wait, self.limited("user", &fold(n)));
        }
        if wait > 0 {
            return Err(AuthError { code: 429, msg: "Too many attempts. Try again in a few minutes.".into(), retry: Some(wait), extra: None });
        }
        Ok(())
    }

    // ---------------------------------------------------------------- identity
    fn request_token(req: &Req) -> String {
        let a = req.header("authorization");
        if a.len() > 7 && a[..7].eq_ignore_ascii_case("bearer ") && !a[7..].trim().is_empty() {
            return a[7..].trim().to_string();
        }
        for part in req.header("cookie").split(';') {
            let part = part.trim();
            if let Some(i) = part.find('=') {
                if &part[..i] == TOKEN_COOKIE && !part[i + 1..].is_empty() {
                    return part[i + 1..].to_string();
                }
            }
        }
        if (req.method == "GET" || req.method == "HEAD") && !req.query.is_empty() {
            let t = qs_first(&req.query, "t");
            if !t.is_empty() {
                return t;
            }
        }
        String::new()
    }

    /// This computer itself: loopback peer, loopback Host, not relayed, and not a cross-site browser request.
    pub fn is_loopback(req: &Req) -> bool {
        if req.has_header("tailscale-funnel-request") || req.has_header("x-forwarded-for") || req.has_header("forwarded") {
            return false;
        }
        if !matches!(req.peer.as_str(), "127.0.0.1" | "::1" | "::ffff:127.0.0.1") {
            return false;
        }
        let host = req.header("host");
        if !loopback_host(host) {
            return false;
        }
        let origin = req.header("origin").to_lowercase();
        let h = host.to_lowercase();
        origin.is_empty() || origin == format!("http://{}", h) || origin == format!("https://{}", h)
    }

    pub fn identify(&self, req: &Req) -> Auth {
        let lp = Self::is_loopback(req);
        let mut g = self.lock();
        let mut touch = false;
        let out = {
            let d = self.load(&mut g);
            let active = d.users.iter().any(|u| u.role == "owner" && u.pw.is_some());
            if !active {
                return Auth { active: false, local: lp, user: None, device: None, loopback: lp };
            }
            let token = Self::request_token(req);
            let mut found: Option<Auth> = None;
            if !token.is_empty() && token.len() <= 200 {
                let th = token_hash(&token);
                if let Some(i) = d.devices.iter().position(|dev| ct_eq(&dev.token_hash, &th)) {
                    let uid = d.devices[i].user_id.clone();
                    let user = d.users.iter().find(|u| u.id == uid && u.pw.is_some()).cloned();
                    if let Some(user) = user {
                        let now = now_i();
                        if now - d.devices[i].last_seen.unwrap_or(0) > 600 {
                            d.devices[i].last_seen = Some(now);
                            touch = true;
                        }
                        crate::security::on_seen(&req.peer, &d.devices[i].id);
                        found = Some(Auth { active: true, local: false, user: Some(user), device: Some(d.devices[i].clone()), loopback: lp });
                    }
                }
            }
            match found {
                Some(a) => a,
                None => {
                    if lp && !truthy(d.settings.get("requireLocalSignIn")) {
                        let owner = d.users.iter().find(|u| u.role == "owner" && u.pw.is_some()).cloned();
                        Auth { active: true, local: true, user: owner, device: None, loopback: true }
                    } else {
                        Auth { active: true, local: false, user: None, device: None, loopback: lp }
                    }
                }
            }
        };
        if touch {
            self.save(&mut g);
        }
        out
    }

    pub fn can_manage(&self, a: &Auth, legacy: bool) -> bool {
        if !a.active {
            legacy
        } else {
            a.admin()
        }
    }

    /// Prowlarr search / grab. Before setup: this computer only. After: also any signed-in user with canAddToServer.
    pub fn can_use_prowlarr(&self, a: &Auth, req: &Req, legacy: bool) -> bool {
        if !a.active {
            return legacy;
        }
        if !a.admin() {
            return false;
        }
        if a.local || a.loopback {
            return legacy;
        }
        let origin = req.header("origin").to_lowercase();
        let host = req.header("host").to_lowercase();
        origin.is_empty() || origin == format!("http://{}", host) || origin == format!("https://{}", host)
    }

    pub fn profile_owner(&self, a: &Auth) -> Option<String> {
        if a.active {
            a.uid().map(|s| s.to_string())
        } else {
            None
        }
    }

    pub fn owns_profile(&self, uid: Option<&str>, pid: &str) -> bool {
        state::load_profiles(&self.data_dir).iter().any(|p| p.get("id").and_then(|v| v.as_str()) == Some(pid) && p.get("owner").and_then(|v| v.as_str()) == uid && uid.is_some())
    }

    fn adopt_profiles(&self, uid: &str) {
        let known: Vec<String> = {
            let mut g = self.lock();
            self.load(&mut g).users.iter().map(|u| u.id.clone()).collect()
        };
        let _l = state::lock();
        let mut profiles = state::load_profiles(&self.data_dir);
        let mut changed = false;
        for p in profiles.iter_mut() {
            let owner = p.get("owner").and_then(|v| v.as_str()).map(|s| s.to_string());
            if !owner.map(|o| known.contains(&o)).unwrap_or(false) {
                if let Some(o) = p.as_object_mut() {
                    o.insert("owner".into(), Value::String(uid.to_string()));
                    changed = true;
                }
            }
        }
        if changed {
            state::save_profiles(&self.data_dir, &profiles);
        }
    }

    fn move_profiles(&self, src: &str, dst: Option<&str>) {
        let _l = state::lock();
        let mut profiles = state::load_profiles(&self.data_dir);
        for p in profiles.iter_mut() {
            if p.get("owner").and_then(|v| v.as_str()) == Some(src) {
                if let Some(o) = p.as_object_mut() {
                    match dst {
                        Some(d) => {
                            o.insert("owner".into(), Value::String(d.to_string()));
                        }
                        None => {
                            o.remove("owner");
                        }
                    }
                }
            }
        }
        state::save_profiles(&self.data_dir, &profiles);
    }

    fn drop_profiles(&self, uid: &str) {
        let ids: Vec<String> = state::load_profiles(&self.data_dir)
            .iter()
            .filter(|p| p.get("owner").and_then(|v| v.as_str()) == Some(uid))
            .filter_map(|p| p.get("id").and_then(|v| v.as_str()).map(|s| s.to_string()))
            .collect();
        for pid in ids {
            state::drop_profile(&self.data_dir, &pid);
        }
    }

    // ---------------------------------------------------------------- pairing
    fn base_urls(&self, req: &Req) -> Vec<String> {
        let got = crate::remote::urls();
        if !got.is_empty() {
            return got;
        }
        let host = req.header("host");
        let mut out: Vec<String> = Vec::new();
        if !host.is_empty() && !loopback_host(host) {
            out.push(format!("http://{}", host));
        }
        for ip in lan_ips() {
            let u = format!("http://{}:{}", ip, self.port);
            if !out.contains(&u) {
                out.push(u);
            }
        }
        out.truncate(6);
        out
    }

    fn pair_link(&self, req: &Req, code: &str) -> String {
        let info = self.server_info();
        let enc = |s: &str| -> String {
            let mut o = String::new();
            for &c in s.as_bytes() {
                if c.is_ascii_alphanumeric() || matches!(c, b'_' | b'.' | b'-' | b'~' | b':' | b'/' | b',') {
                    o.push(c as char);
                } else if c == b' ' {
                    o.push('+');
                } else {
                    o.push_str(&format!("%{:02X}", c));
                }
            }
            o
        };
        // A QR code made by qr.rs holds at most QR_MAX_BYTES. Addresses are listed best first, so when the link
        // would not fit, the least useful ones are left out (the iroh id alone is enough to connect from anywhere).
        let mut urls = self.base_urls(req);
        loop {
            let mut link = format!("nimbus://pair?u={}&c={}&s={}&f={}", enc(&urls.join(",")), enc(code), enc(&py_str(info.get("id"))), enc(&py_str(info.get("fingerprint"))));
            if let Some(n) = crate::p2p::node_id() {
                link.push_str(&format!("&n={}", enc(&n)));
            }
            if link.len() <= QR_MAX_BYTES || urls.len() <= 1 {
                return link;
            }
            urls.pop();
        }
    }

    fn pair_start(&self, req: &Req, uid: &str) -> Value {
        use rand::Rng;
        let now = now();
        let code = {
            let mut g = self.lock();
            g.pairs.retain(|_, p| !(p.expires < now || p.user == uid));
            let code = loop {
                let c = format!("{:06}", rand::rngs::OsRng.gen_range(0..1_000_000u32));
                if !g.pairs.contains_key(&c) {
                    break c;
                }
            };
            g.pairs.insert(code.clone(), Pair { user: uid.to_string(), expires: now + PAIR_TTL, tries: 0 });
            code
        };
        json!({"code": format!("{} {}", &code[..3], &code[3..]), "qr": self.pair_link(req, &code), "expires": (now + PAIR_TTL) as i64,
               "qrSvg": format!("/api/pair/qr.svg?code={}", code)})
    }

    fn pair_claim(&self, req: &Req, b: &Map<String, Value>) -> Result<(String, Value), AuthError> {
        let ip = req.peer.as_str();
        let wait = self.limited("pair", ip);
        if wait > 0 {
            return Err(AuthError { code: 429, msg: "Too many wrong codes. Try again in a few minutes.".into(), retry: Some(wait), extra: None });
        }
        let code: String = py_str(b.get("code")).chars().filter(|c| c.is_ascii_digit()).collect();
        let now = now();
        let invalid = "That code isn't valid any more. Ask for a new one.";
        let (token, user, dev) = {
            let mut g = self.lock();
            g.pairs.retain(|_, p| p.expires >= now);
            let p = if code.len() == 6 { g.pairs.remove(&code) } else { None };
            let p = match p {
                Some(p) => p,
                None => {
                    for v in g.pairs.values_mut() {
                        v.tries += 1;
                    }
                    g.pairs.retain(|_, v| v.tries < PAIR_TRIES);
                    drop(g);
                    self.fail("pair", ip);
                    return err(403, invalid);
                }
            };
            let d = self.load(&mut g);
            let user = match d.users.iter().find(|u| u.id == p.user && u.pw.is_some()).cloned() {
                Some(u) => u,
                None => return err(403, invalid),
            };
            let (token, dev) = new_device(d, &user.id, b.get("deviceName"), b.get("platform"));
            crate::security::on_new_device(req.peer.as_str(), &user.id, &dev.id, &dev.name, &dev.platform, "code");
            self.save(&mut g);
            (token, user, dev)
        };
        let out = json!({"token": token, "user": public_user(&user), "device": public_device(&dev, Some(&dev)), "server": self.server_info()});
        Ok((token, out))
    }

    // ---------------------------------------------------------------- the gate
    /// Call first for every request. Done = fully answered here; Pass = carry on with this identity.
    pub fn gate(&self, req: &Req) -> Gate {
        let a = self.identify(req);
        crate::remote::set_caller(&req.peer, req.header("x-nimbus-via") == "p2p", a.user.is_some());
        let path = req.path.as_str();
        if path.starts_with("/api/auth/") || path.starts_with("/api/pair/") || path == "/api/users" || path.starts_with("/api/users/") || path == "/api/devices" || path.starts_with("/api/devices/") {
            return Gate::Done(match self.route(req, &a) {
                Ok(r) => r,
                Err(e) => {
                    let mut out = json!({ "error": e.msg });
                    if let Some(Value::Object(x)) = &e.extra {
                        for (k, v) in x {
                            out[k.as_str()] = v.clone();
                        }
                    }
                    let mut hd = vec![];
                    if let Some(r) = e.retry {
                        out["retryAfter"] = json!(r);
                        hd.push(("Retry-After".to_string(), r.to_string()));
                    }
                    send(out, e.code, hd)
                }
            });
        }
        let broken = self.lock().broken;
        if broken && !a.loopback && !exempt(path, &req.method) {
            return Gate::Done(Resp::error(503, &format!("This server's accounts file is damaged. Open {} on the computer that runs it to set accounts up again.", self.brand)));
        }
        if !a.active || exempt(path, &req.method) {
            return Gate::Pass(a);
        }
        if a.user.is_none() {
            return Gate::Done(send(json!({"error": format!("Sign in to use this {} server.", self.brand), "auth": "required"}), 401, vec![("WWW-Authenticate".into(), "Bearer realm=\"nimbus\"".into())]));
        }
        if !req.query.is_empty() {
            if let Some(pids) = parse_qs(&req.query, true).get("p") {
                if pids.iter().any(|pid| !self.owns_profile(a.uid(), pid)) {
                    return Gate::Done(Resp::error(403, "Unknown profile"));
                }
            }
        }
        Gate::Pass(a)
    }

    pub(crate) fn need_user<'a>(&self, a: &'a Auth) -> Result<&'a User, AuthError> {
        if !a.active {
            return err(409, "Set up an account on the computer running this server first.");
        }
        match &a.user {
            Some(u) => Ok(u),
            None => err(401, "Sign in first."),
        }
    }

    fn need_manager<'a>(&self, a: &'a Auth) -> Result<&'a User, AuthError> {
        let u = self.need_user(a)?;
        if !has_perm(Some(u), "canManageUsers") {
            return err(403, "Only the server's owner or a co-owner can do that.");
        }
        Ok(u)
    }

    fn state(&self, a: &Auth) -> Value {
        let broken = {
            let mut g = self.lock();
            self.load(&mut g);
            g.broken
        };
        let mut out = json!({"setup": a.active, "damaged": broken, "signedIn": a.user.is_some(), "local": a.local || (!a.active && a.loopback),
                             "server": self.server_info(), "requireLocalSignIn": self.require_local()});
        if let Some(u) = &a.user {
            out["user"] = public_user(u);
        }
        if let Some(d) = &a.device {
            out["device"] = public_device(d, Some(d));
        }
        out
    }

    fn new_invite(d: &mut AccFile, uid: &str) -> Invite {
        use rand::Rng;
        let t = now();
        d.invites.retain(|i| i.user_id != uid && i.expires > t);
        let code: String = (0..10).map(|_| INVITE_ALPHABET[rand::rngs::OsRng.gen_range(0..INVITE_ALPHABET.len())] as char).collect();
        let inv = Invite { code, user_id: uid.to_string(), expires: t + INVITE_TTL };
        d.invites.push(inv.clone());
        inv
    }

    fn route(&self, req: &Req, a: &Auth) -> Result<Resp, AuthError> {
        let m = if req.method == "HEAD" { "GET" } else { req.method.as_str() };
        let path = req.path.as_str();
        let ip = req.peer.as_str();
        let owner_exists = "This server already has an owner. Sign in instead.";
        if crate::security::handles(path) {
            return crate::security::route(self, req, a);
        }

        if path == "/api/auth/state" && m == "GET" {
            return Ok(send(self.state(a), 200, vec![]));
        }

        if path == "/api/auth/setup" && m == "POST" {
            let b = body(req)?;
            if a.active {
                return err(409, owner_exists);
            }
            if !a.loopback {
                return err(403, "Set this server up on the computer that runs it.");
            }
            let name = clean_name(b.get("name"), 32);
            if name.is_empty() {
                return err(400, "Choose a name for your account.");
            }
            let pw = check_password(b.get("password"))?;
            let hashed = hash_pw(&pw);
            let (user, token, dev) = {
                let mut g = self.lock();
                let d = self.load(&mut g);
                if d.users.iter().any(|u| u.role == "owner" && u.pw.is_some()) {
                    return err(409, owner_exists);
                }
                let id = {
                    let taken: Vec<&str> = d.users.iter().map(|u| u.id.as_str()).collect();
                    new_id("u", &taken)
                };
                let user = User { id, name, role: "owner".into(), created: Some(now_i()), pw: Some(hashed), perms: None, extra: Map::new() };
                d.users = vec![user.clone()];
                d.devices.clear();
                d.invites.clear();
                if !truthy(d.server.get("id")) {
                    d.server.insert("id".into(), Value::String(token_hex(8)));
                }
                let sname = clean_name(b.get("serverName"), 40);
                if !sname.is_empty() {
                    d.server.insert("name".into(), Value::String(sname));
                }
                let dn = if truthy(b.get("deviceName")) { b.get("deviceName").cloned() } else { Some(json!("This computer")) };
                let pf = if truthy(b.get("platform")) { b.get("platform").cloned() } else { Some(json!("server")) };
                let (token, dev) = new_device(d, &user.id, dn.as_ref(), pf.as_ref());
                crate::security::on_new_device(req.peer.as_str(), &user.id, &dev.id, &dev.name, &dev.platform, "setup");
                self.save(&mut g);
                (user, token, dev)
            };
            self.adopt_profiles(&user.id);
            return Ok(send(json!({"user": public_user(&user), "token": token, "device": public_device(&dev, Some(&dev)), "server": self.server_info()}), 200, vec![cookie(&token, false)]));
        }

        if path == "/api/auth/login" && m == "POST" {
            let b = body(req)?;
            if !a.active {
                return err(409, "This server has no accounts yet. Set it up on the computer that runs it.");
            }
            let name = clean_name(b.get("name"), 32);
            self.guard(ip, if name.is_empty() { None } else { Some(&name) })?;
            let user = {
                let mut g = self.lock();
                let d = self.load(&mut g);
                if name.is_empty() {
                    None
                } else {
                    find_user(d, None, Some(&name)).cloned()
                }
            };
            let ok = verify_pw(b.get("password"), user.as_ref().and_then(|u| u.pw.as_ref()));
            let user = match (ok, user) {
                (true, Some(u)) => u,
                _ => {
                    self.fail("ip", ip);
                    if !name.is_empty() {
                        self.fail("user", &fold(&name));
                    }
                    return err(401, "Wrong name or password.");
                }
            };
            if let Err(r) = crate::security::second_factor(ip, &user.id, &b) {
                if r.count {
                    self.fail("ip", ip);
                    self.fail("user", &fold(&user.name));
                }
                return Err(AuthError { code: r.code, msg: r.msg, retry: None, extra: Some(r.extra) });
            }
            self.clear("user", &fold(&name));
            let (token, dev, user) = {
                let mut g = self.lock();
                let d = self.load(&mut g);
                let user = match d.users.iter().find(|u| u.id == user.id).cloned() {
                    Some(u) => u,
                    None => return err(401, "Wrong name or password."),
                };
                let (token, dev) = new_device(d, &user.id, b.get("deviceName"), b.get("platform"));
                crate::security::on_new_device(req.peer.as_str(), &user.id, &dev.id, &dev.name, &dev.platform, "password");
                self.save(&mut g);
                (token, dev, user)
            };
            return Ok(send(json!({"token": token, "user": public_user(&user), "device": public_device(&dev, Some(&dev)), "server": self.server_info()}), 200, vec![cookie(&token, false)]));
        }

        if path == "/api/auth/logout" && m == "POST" {
            body(req)?;
            if let Some(dev) = &a.device {
                let mut g = self.lock();
                let d = self.load(&mut g);
                d.devices.retain(|x| x.id != dev.id);
                self.save(&mut g);
            }
            return Ok(send(json!({}), 200, vec![cookie("", true)]));
        }

        if path == "/api/auth/password" && m == "POST" {
            let b = body(req)?;
            let me = self.need_user(a)?;
            self.guard(ip, Some(&me.name))?;
            if !verify_pw(b.get("current"), me.pw.as_ref()) {
                self.fail("ip", ip);
                self.fail("user", &fold(&me.name));
                return err(403, "Your current password is wrong.");
            }
            let pw = check_password(b.get("new"))?;
            let hashed = hash_pw(&pw);
            let mut g = self.lock();
            let d = self.load(&mut g);
            if let Some(i) = find_user_idx(d, &me.id) {
                d.users[i].pw = Some(hashed);
            }
            let keep = a.device.as_ref().map(|x| x.id.clone());
            let uid = me.id.clone();
            d.devices.retain(|x| x.user_id != uid || Some(&x.id) == keep.as_ref());
            self.save(&mut g);
            return Ok(send(json!({"ok": true}), 200, vec![]));
        }

        if path == "/api/auth/settings" && m == "POST" {
            let b = body(req)?;
            let me = self.need_user(a)?;
            if rank(Some(me)) < 2 {
                return err(403, "Only the server's owner or a co-owner can change this.");
            }
            {
                let mut g = self.lock();
                let d = self.load(&mut g);
                if b.contains_key("requireLocalSignIn") {
                    d.settings.insert("requireLocalSignIn".into(), Value::Bool(truthy(b.get("requireLocalSignIn"))));
                }
                if b.contains_key("serverName") {
                    d.server.insert("name".into(), Value::String(clean_name(b.get("serverName"), 40)));
                }
                self.save(&mut g);
            }
            return Ok(send(json!({"ok": true, "requireLocalSignIn": self.require_local(), "server": self.server_info()}), 200, vec![]));
        }

        if path == "/api/auth/account" && m == "DELETE" {
            let b = body(req)?;
            let me = self.need_user(a)?;
            self.guard(ip, Some(&me.name))?;
            if !verify_pw(b.get("password"), me.pw.as_ref()) {
                self.fail("ip", ip);
                self.fail("user", &fold(&me.name));
                return err(403, "Wrong password.");
            }
            if fold(&clean_name(b.get("confirm"), 32)) != fold(&me.name) {
                return err(400, "Type your account name to confirm.");
            }
            let uid = me.id.clone();
            let mut reset = false;
            {
                let mut g = self.lock();
                let d = self.load(&mut g);
                let others = d.users.iter().any(|u| u.id != uid);
                if me.role == "owner" {
                    let heir_id = py_str(b.get("transferTo"));
                    let heir = if heir_id.is_empty() { None } else { d.users.iter().position(|u| u.id == heir_id && u.id != uid && u.pw.is_some()) };
                    if others && heir.is_none() {
                        return err(409, "Other people use this server. Make one of them the owner first, or remove them.");
                    }
                    match heir {
                        Some(i) => d.users[i].role = "owner".into(),
                        None => reset = true,
                    }
                }
                d.users.retain(|u| u.id != uid);
                d.devices.retain(|x| x.user_id != uid);
                d.invites.retain(|i| i.user_id != uid && !reset);
                self.save(&mut g);
            }
            if reset {
                self.move_profiles(&uid, None);
            } else {
                self.drop_profiles(&uid);
            }
            return Ok(send(json!({"ok": true, "setup": !reset}), 200, vec![cookie("", true)]));
        }

        if path == "/api/auth/invite/accept" && m == "POST" {
            let b = body(req)?;
            if !a.active {
                return err(409, "This server has no accounts yet.");
            }
            let wait = self.limited("ip", ip);
            if wait > 0 {
                return Err(AuthError { code: 429, msg: "Too many attempts. Try again in a few minutes.".into(), retry: Some(wait), extra: None });
            }
            let code: String = py_str(b.get("code")).to_uppercase().chars().filter(|c| c.is_ascii_uppercase() || c.is_ascii_digit()).collect();
            let pw = check_password(b.get("password"))?;
            let hashed = hash_pw(&pw);
            let invalid = "That invite isn't valid any more. Ask for a new one.";
            let (token, dev, user) = {
                let mut g = self.lock();
                let d = self.load(&mut g);
                let t = now();
                d.invites.retain(|i| i.expires > t);
                let inv = if code.is_empty() { None } else { d.invites.iter().find(|i| ct_eq(&i.code, &code)).cloned() };
                let ui = inv.as_ref().and_then(|i| find_user_idx(d, &i.user_id));
                let (inv, ui) = match (inv, ui) {
                    (Some(i), Some(u)) if d.users[u].pw.is_none() => (i, u),
                    _ => {
                        drop(g);
                        self.fail("ip", ip);
                        return err(403, invalid);
                    }
                };
                let mut name = clean_name(b.get("name"), 32);
                if name.is_empty() {
                    name = d.users[ui].name.clone();
                }
                let uid = d.users[ui].id.clone();
                if let Some(other) = find_user(d, None, Some(&name)) {
                    if other.id != uid {
                        return err(409, "Someone on this server already uses that name.");
                    }
                }
                d.users[ui].name = name;
                d.users[ui].pw = Some(hashed);
                d.invites.retain(|i| i.code != inv.code);
                let user = d.users[ui].clone();
                let (token, dev) = new_device(d, &uid, b.get("deviceName"), b.get("platform"));
                crate::security::on_new_device(req.peer.as_str(), &uid, &dev.id, &dev.name, &dev.platform, "invite");
                self.save(&mut g);
                (token, dev, user)
            };
            return Ok(send(json!({"token": token, "user": public_user(&user), "device": public_device(&dev, Some(&dev)), "server": self.server_info()}), 200, vec![cookie(&token, false)]));
        }

        if path == "/api/users" && m == "GET" {
            let me = self.need_manager(a)?;
            let mut g = self.lock();
            let d = self.load(&mut g);
            let t = now();
            let mut users = vec![];
            for u in &d.users {
                let mut x = public_user(u);
                x["canEdit"] = json!(rank(Some(u)) < rank(Some(me)));
                x["created"] = json!(u.created);
                x["pending"] = json!(u.pw.is_none());
                x["devices"] = json!(d.devices.iter().filter(|dv| dv.user_id == u.id).count());
                if let Some(inv) = d.invites.iter().find(|i| i.user_id == u.id && i.expires > t) {
                    x["invite"] = json!({"code": fmt_invite(&inv.code), "expires": inv.expires as i64});
                }
                users.push(x);
            }
            return Ok(send(json!({ "users": users }), 200, vec![]));
        }

        if path == "/api/users" && m == "POST" {
            let b = body(req)?;
            let me = self.need_manager(a)?;
            let name = clean_name(b.get("name"), 32);
            let role = if truthy(b.get("role")) { py_str(b.get("role")) } else { "member".to_string() };
            if name.is_empty() {
                return err(400, "Give the person a name.");
            }
            if !matches!(role.as_str(), "coowner" | "admin" | "member") {
                return err(400, "Role must be coowner, admin or member.");
            }
            if rank_of(&role) >= rank(Some(me)) {
                return err(403, "You can only add people below your own role.");
            }
            let mut g = self.lock();
            let d = self.load(&mut g);
            if find_user(d, None, Some(&name)).is_some() {
                return err(409, "Someone on this server already uses that name.");
            }
            if d.users.len() >= MAX_USERS {
                return err(400, &format!("This server has reached its limit of {} accounts.", MAX_USERS));
            }
            let id = {
                let taken: Vec<&str> = d.users.iter().map(|u| u.id.as_str()).collect();
                new_id("u", &taken)
            };
            let mut user = User { id, name, role, created: Some(now_i()), pw: None, perms: None, extra: Map::new() };
            if let Some(Value::Object(p)) = b.get("perms") {
                let filtered: Map<String, Value> = p.iter().filter(|(k, v)| PERMS.contains(&k.as_str()) && v.is_boolean()).map(|(k, v)| (k.clone(), v.clone())).collect();
                user.perms = Some(filtered);
            }
            d.users.push(user.clone());
            let inv = Self::new_invite(d, &user.id);
            self.save(&mut g);
            let mut out = public_user(&user);
            out["pending"] = json!(true);
            return Ok(send(json!({"user": out, "invite": {"code": fmt_invite(&inv.code), "expires": inv.expires as i64}}), 200, vec![]));
        }

        static RU: OnceLock<Regex> = OnceLock::new();
        if let Some(c) = re(&RU, r"^/api/users/(u[0-9a-f]{10})(/invite)?$").captures(path) {
            let uid = c.get(1).map(|x| x.as_str()).unwrap_or("").to_string();
            let sub = c.get(2).is_some();
            let b = if matches!(m, "POST" | "PATCH" | "DELETE") { body(req)? } else { Map::new() };
            let me = self.need_manager(a)?;
            {
                let mut g = self.lock();
                let d = self.load(&mut g);
                let ui = match find_user_idx(d, &uid) {
                    Some(i) => i,
                    None => return err(404, "Unknown user."),
                };
                if rank(Some(&d.users[ui])) >= rank(Some(me)) {
                    return err(403, "You can only change people below your own role.");
                }
                if sub && m == "POST" {
                    if d.users[ui].pw.is_some() {
                        return err(409, "That person has already joined.");
                    }
                    let inv = Self::new_invite(d, &uid);
                    self.save(&mut g);
                    return Ok(send(json!({"invite": {"code": fmt_invite(&inv.code), "expires": inv.expires as i64}}), 200, vec![]));
                }
                if !sub && m == "PATCH" {
                    if let Some(role) = b.get("role").filter(|v| !v.is_null()) {
                        let role = py_str(Some(role));
                        if !matches!(role.as_str(), "coowner" | "admin" | "member") {
                            return err(400, "Role must be coowner, admin or member.");
                        }
                        if rank_of(&role) >= rank(Some(me)) {
                            return err(403, "You can only give roles below your own.");
                        }
                        d.users[ui].role = role;
                    }
                    if let Some(pv) = b.get("perms") {
                        let ok = pv.as_object().map(|o| o.iter().all(|(k, v)| PERMS.contains(&k.as_str()) && v.is_boolean())).unwrap_or(false);
                        if !ok {
                            return err(400, "Unknown permission.");
                        }
                        let mut p = d.users[ui].perms.clone().unwrap_or_default();
                        if let Some(o) = pv.as_object() {
                            for (k, v) in o {
                                p.insert(k.clone(), v.clone());
                            }
                        }
                        d.users[ui].perms = Some(p);
                    }
                    let out = public_user(&d.users[ui]);
                    self.save(&mut g);
                    return Ok(send(json!({ "user": out }), 200, vec![]));
                }
                if !sub && m == "DELETE" {
                    d.users.remove(ui);
                    d.devices.retain(|x| x.user_id != uid);
                    d.invites.retain(|i| i.user_id != uid);
                    self.save(&mut g);
                } else {
                    return err(405, "Method not allowed.");
                }
            }
            self.drop_profiles(&uid);
            return Ok(send(json!({"ok": true}), 200, vec![]));
        }

        if path == "/api/devices" && m == "GET" {
            let me = self.need_user(a)?;
            let mut g = self.lock();
            let d = self.load(&mut g);
            let mut devs: Vec<&Device> = d.devices.iter().filter(|x| x.user_id == me.id).collect();
            let cur = a.device.as_ref();
            devs.sort_by_key(|x| (cur.map(|c| c.id != x.id).unwrap_or(true), -(x.last_seen.unwrap_or(0))));
            let out: Vec<Value> = devs
                .iter()
                .map(|x| {
                    let mut v = public_device(x, cur);
                    if let Some((ip, via)) = crate::security::device_extra(&x.id) {
                        v["lastIp"] = json!(ip);
                        v["via"] = json!(via);
                    }
                    v
                })
                .collect();
            return Ok(send(json!({ "devices": out }), 200, vec![]));
        }

        static RD: OnceLock<Regex> = OnceLock::new();
        if let Some(c) = re(&RD, r"^/api/devices/(d[0-9a-f]{10})$").captures(path) {
            if m == "DELETE" {
                let did = c.get(1).map(|x| x.as_str()).unwrap_or("").to_string();
                body(req)?;
                let me = self.need_user(a)?;
                let mut g = self.lock();
                let d = self.load(&mut g);
                let dev = d.devices.iter().find(|x| x.id == did).cloned();
                let mut mine = dev.as_ref().map(|x| x.user_id == me.id).unwrap_or(false);
                if let (Some(dv), false) = (&dev, mine) {
                    let target = d.users.iter().find(|u| u.id == dv.user_id);
                    mine = has_perm(Some(me), "canManageUsers") && rank(target) < rank(Some(me));
                }
                if dev.is_none() || !mine {
                    return err(404, "Unknown device.");
                }
                d.devices.retain(|x| x.id != did);
                self.save(&mut g);
                let cur = a.device.as_ref().map(|x| x.id == did).unwrap_or(false);
                return Ok(send(json!({"ok": true}), 200, if cur { vec![cookie("", true)] } else { vec![] }));
            }
        }

        if path == "/api/pair/start" && m == "POST" {
            body(req)?;
            let me = self.need_user(a)?;
            return Ok(send(self.pair_start(req, &me.id), 200, vec![]));
        }

        if path == "/api/pair/qr.svg" && m == "GET" {
            let me = self.need_user(a)?;
            let code: String = qs_first(&req.query, "code").chars().filter(|c| c.is_ascii_digit()).collect();
            let ok = {
                let g = self.lock();
                g.pairs.get(&code).map(|p| p.user == me.id && p.expires > now()).unwrap_or(false)
            };
            if !ok {
                return err(404, "That code isn't valid any more.");
            }
            let svg = crate::qr::svg(&self.pair_link(req, &code)).unwrap_or_default();
            return Ok(Resp { status: 200, headers: vec![("Content-Type".into(), "image/svg+xml".into()), ("Cache-Control".into(), "no-store".into())], body: Body::Bytes(svg.into_bytes()) });
        }

        if path == "/api/pair/claim" && m == "POST" {
            let b = body(req)?;
            if !a.active {
                return err(409, "This server has no accounts yet.");
            }
            let (token, out) = self.pair_claim(req, &b)?;
            return Ok(send(out, 200, vec![cookie(&token, false)]));
        }

        if !matches!(m, "GET" | "POST" | "DELETE" | "PATCH") {
            return err(405, "Method not allowed.");
        }
        err(404, "Unknown endpoint.")
    }
}

/// Small read-only helpers for the other modules (parental controls, requests, activity).
impl Accounts {
    pub fn user_by_id(&self, uid: &str) -> Option<User> {
        if uid.is_empty() {
            return None;
        }
        let mut g = self.lock();
        self.load(&mut g).users.iter().find(|u| u.id == uid).cloned()
    }

    /// [{"id", "name", "role"}] for every account.
    pub fn users_brief(&self) -> Vec<Value> {
        let mut g = self.lock();
        self.load(&mut g).users.iter().map(|u| json!({"id": u.id, "name": u.name, "role": u.role})).collect()
    }

    /// After a backup was restored: read accounts.json again and give profiles nobody owns to the owner.
    pub fn reload(&self) {
        let owner = {
            let mut g = self.lock();
            g.cache = None;
            let d = self.load(&mut g);
            d.users.iter().find(|u| u.role == "owner" && u.pw.is_some()).map(|u| u.id.clone())
        };
        if let Some(uid) = owner {
            self.adopt_profiles(&uid);
        }
    }

    pub fn verify_password(&self, uid: &str, pw: Option<&Value>) -> bool {
        let rec = match self.user_by_id(uid) {
            Some(u) => u.pw,
            None => None,
        };
        let text = pw.map(|v| Value::String(py_str(Some(v))));
        rec.is_some() && verify_pw(text.as_ref(), rec.as_ref())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pbkdf2_records_from_python() {
        // hashlib.pbkdf2_hmac("sha256", b"correct horse", bytes(range(16)), 10000, dklen=32).hex()
        let rec: Pw = serde_json::from_value(json!({"alg": "pbkdf2-sha256", "iter": 10000, "salt": "000102030405060708090a0b0c0d0e0f", "hash": "e515070e0353a7db013961984b87babb9edccff4aadff4d081a0cfffc316e8bf"})).unwrap();
        assert!(verify_pw(Some(&json!("correct horse")), Some(&rec)));
        assert!(!verify_pw(Some(&json!("wrong horse")), Some(&rec)));
        assert_eq!(serde_json::to_value(&rec).unwrap().as_object().unwrap().keys().cloned().collect::<Vec<_>>(), vec!["alg", "iter", "salt", "hash"]);
        let s = hash_pw("x");
        assert_eq!(serde_json::to_value(&s).unwrap().as_object().unwrap().keys().cloned().collect::<Vec<_>>(), vec!["alg", "n", "r", "p", "salt", "hash"]);
    }

    #[test]
    fn scrypt_matches_python() {
        // hashlib.scrypt(b"correct horse", salt=bytes(range(16)), n=2**14, r=8, p=1, dklen=32).hex()
        let h = scrypt_raw(b"correct horse", &(0u8..16).collect::<Vec<u8>>(), 14, 8, 1, 32).unwrap();
        assert_eq!(hex(&h), "25b376840366f4d3b0e21e414476676e3cd0e89af4430356a234ce0b65a021b5");
    }

    #[test]
    fn perms_follow_roles() {
        let mk = |role: &str| User { id: "u1".into(), name: "A".into(), role: role.into(), created: None, pw: None, perms: None, extra: Map::new() };
        assert!(has_perm(Some(&mk("owner")), "canManageUsers"));
        assert!(has_perm(Some(&mk("admin")), "canAddToServer"));
        assert!(!has_perm(Some(&mk("admin")), "canDeleteFromServer"));
        assert!(!has_perm(Some(&mk("member")), "canAddToServer"));
        let mut m = mk("member");
        let mut p = Map::new();
        p.insert("canAddToServer".into(), Value::Bool(true));
        p.insert("canManageUsers".into(), Value::Bool(true));
        m.perms = Some(p);
        assert!(has_perm(Some(&m), "canAddToServer"));
        assert!(!has_perm(Some(&m), "canManageUsers"));
    }

    #[test]
    fn names_are_cleaned() {
        assert_eq!(clean_name(Some(&json!("  Al\u{0}bert   B  <x> ")), 32), "Albert B x");
    }
}
