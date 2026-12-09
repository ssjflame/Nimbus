//! Profile PINs, trusted devices and per-device limits (a port of server/limits.py, same DATA/limits.json).
//!
//! - Profile PIN: needed to OPEN a profile on a device. Owner / admin profiles need one by default (requirePinForAdmins).
//! - Trusted device: "this is my personal device - don't ask here".
//! - Device limits (owner / admins only): allowedProfiles, noUpdate, noSettings, kidsDevice.
//!   Effective rights = account rights AND device limits (accounts::device_perms calls perms_filter).
//!
//! main.rs calls pre() before accounts.gate() on every request.
//! Locking: never call into Accounts while holding this module's lock (Accounts calls perms_filter under its own).
use crate::accounts::{rank, Accounts, Auth, Device, User};
use crate::http::{Req, Resp};
use crate::util::*;
use regex::Regex;
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard, OnceLock};

const GRANT_TTL: i64 = 12 * 3600;
const PIN_TRIES: usize = 5;
const PIN_WINDOW: f64 = 300.0;
const PIN_ALL_TRIES: usize = 20; // one profile's PIN across ALL devices (a new sign-in is a new device)
const PIN_ALL_WINDOW: f64 = 900.0;
const LIMIT_KEYS: [&str; 3] = ["noUpdate", "noSettings", "kidsDevice"];

struct St {
    file: Option<PathBuf>,
    data_dir: PathBuf,
    cache: Option<Value>,
    fails: HashMap<String, Vec<f64>>,
}

fn st() -> MutexGuard<'static, St> {
    static S: OnceLock<Mutex<St>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(St { file: None, data_dir: PathBuf::new(), cache: None, fails: HashMap::new() }))
        .lock()
        .unwrap_or_else(|e| e.into_inner())
}

fn blank() -> Value {
    json!({"v": 1, "pins": {}, "devices": {}, "localTrusted": {}, "settings": {"requirePinForAdmins": true, "strictPinSetup": false},
           "grants": {}, "current": {}})
}

fn same_type(a: &Value, b: &Value) -> bool {
    std::mem::discriminant(a) == std::mem::discriminant(b)
}

impl St {
    fn d(&mut self) -> &mut Value {
        if self.cache.is_none() {
            let got = self.file.as_ref().and_then(|f| std::fs::read(f).ok()).and_then(|b| serde_json::from_slice::<Value>(&b).ok());
            let mut base = blank();
            if let Some(Value::Object(d)) = got {
                if let Value::Object(bm) = &mut base {
                    for (k, v) in bm.iter_mut() {
                        if let Some(x) = d.get(k) {
                            if same_type(x, v) {
                                *v = x.clone();
                            }
                        }
                    }
                }
            }
            self.cache = Some(base);
        }
        self.cache.as_mut().expect("cache")
    }
    fn save(&mut self) {
        if crate::util::readonly() {
            return;
        }
        let (file, data) = match (&self.file, &self.cache) {
            (Some(f), Some(c)) => (f.clone(), serde_json::to_vec(c).unwrap_or_default()),
            _ => return,
        };
        if let Some(p) = file.parent() {
            let _ = std::fs::create_dir_all(p);
        }
        let tmp = PathBuf::from(format!("{}.{}.{:?}.tmp", file.display(), std::process::id(), std::thread::current().id()).replace(|c: char| c == '(' || c == ')', ""));
        let mut opts = std::fs::OpenOptions::new();
        opts.write(true).create(true).truncate(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        let ok = opts.open(&tmp).and_then(|mut f| std::io::Write::write_all(&mut f, &data)).is_ok();
        if !ok || std::fs::rename(&tmp, &file).is_err() {
            let _ = std::fs::remove_file(&tmp);
        }
    }
    fn map(&mut self, key: &str) -> &mut Map<String, Value> {
        let d = self.d();
        if !d.get(key).map(|v| v.is_object()).unwrap_or(false) {
            d[key] = json!({});
        }
        d.get_mut(key).and_then(|v| v.as_object_mut()).expect("object")
    }
    fn throttled(&mut self, key: &str) -> i64 {
        self.throttled_by(key, PIN_TRIES, PIN_WINDOW)
    }
    fn throttled_by(&mut self, key: &str, tries: usize, window: f64) -> i64 {
        let now = now();
        let fails: Vec<f64> = self.fails.get(key).map(|v| v.iter().copied().filter(|t| now - t < window).collect()).unwrap_or_default();
        let wait = if fails.len() >= tries { (window - (now - fails[0])) as i64 + 1 } else { 0 };
        self.fails.insert(key.to_string(), fails);
        wait
    }
    fn fail(&mut self, key: &str) -> usize {
        self.fails.entry(key.to_string()).or_default().push(now());
        if self.fails.len() > 5000 {
            let ks: Vec<String> = self.fails.keys().take(2500).cloned().collect();
            for k in ks {
                self.fails.remove(&k);
            }
        }
        PIN_TRIES.saturating_sub(self.fails.get(key).map(|v| v.len()).unwrap_or(0))
    }
}

/// Wire up. Devices that already exist the first time this runs are trusted (nobody is locked out by an update).
pub fn init(data_dir: &Path, accounts: &Accounts) {
    let file = data_dir.join("limits.json");
    let first = !file.exists();
    let devs = if first { accounts.all_devices() } else { vec![] };
    let mut s = st();
    s.file = Some(file);
    s.data_dir = data_dir.to_path_buf();
    s.cache = None;
    s.fails.clear();
    s.d();
    if first && !crate::util::readonly() {
        let m = s.map("devices");
        for dev in devs {
            m.insert(dev.id.clone(), json!({"trusted": true, "c": dev.created.unwrap_or(0)}));
        }
        s.save();
    }
}

fn data_dir() -> PathBuf {
    st().data_dir.clone()
}

fn profiles() -> Vec<Value> {
    let dir = data_dir();
    if dir.as_os_str().is_empty() {
        return vec![];
    }
    crate::state::load_profiles(&dir)
}

fn profiles_of(uid: Option<&str>) -> Vec<Value> {
    profiles().into_iter().filter(|p| p.get("owner").and_then(|o| o.as_str()) == uid && uid.is_some()).collect()
}

/// Every profile record this device could name: its account's own, plus the ones handed to it (handoff.rs).
fn device_profiles(a: &Auth) -> Vec<Value> {
    let own = profiles_of(a.uid());
    let given: Vec<String> = match &a.device {
        Some(d) if !d.id.is_empty() => crate::handoff::entry_of(d).1,
        _ => return own,
    };
    let extra: Vec<Value> = profiles().into_iter().filter(|p| given.contains(&pid_of(p)) && !own.iter().any(|o| pid_of(o) == pid_of(p))).collect();
    own.into_iter().chain(extra).collect()
}

fn pid_of(p: &Value) -> String {
    py_str(p.get("id"))
}

fn is_kids(p: &Value) -> bool {
    if truthy(p.get("kids")) {
        return true;
    }
    let pid = pid_of(p);
    crate::parental::profile_rules(Some(pid.as_str()), false).map(|r| truthy(r.get("kids"))).unwrap_or(false)
}

/// Owner or admin (the second rank).
pub fn admin_level(user: Option<&User>) -> bool {
    user.map(|u| matches!(u.role.as_str(), "owner" | "coowner" | "admin")).unwrap_or(false)
}

// ------------------------------------------------------------------ PINs
/// Profile PINs are switched off for now (the owner asked): nothing asks for one, nothing can set one, and PINs
/// already stored are left alone but ignored. Device limits, trust and parental controls are unaffected.
/// NIMBUS_PINS=1 turns them back on (the pins compat suite runs that way so the code stays tested).
fn pins_on() -> bool {
    std::env::var("NIMBUS_PINS").map(|v| v == "1").unwrap_or(false)
}

fn pins_off_err() -> (u16, Value) {
    (410, json!({"error": "Profile PINs are turned off.", "pin": "off"}))
}

fn hash_pin(pin: &str) -> Result<Value, String> {
    crate::parental::hash_pin(pin, None).map_err(|_| "A PIN is 4 to 8 digits.".to_string())
}

fn pin_text(v: Option<&Value>) -> String {
    match v {
        None | Some(Value::Null) => String::new(),
        Some(x) => py_str(Some(x)),
    }
}

fn check_pin(pin: Option<&Value>, rec: Option<&Value>) -> bool {
    let t = pin_text(pin);
    crate::parental::check_pin(Some(&Value::String(t)), rec)
}

fn empty(v: Option<&Value>) -> bool {
    matches!(v, None | Some(Value::Null)) || v.and_then(|x| x.as_str()) == Some("")
}

pub fn has_pin(pid: &str) -> bool {
    if !pins_on() {
        return false;
    }
    let mut s = st();
    s.map("pins").get(pid).map(|r| truthy(r.get("hash"))).unwrap_or(false)
}

fn password_ok(app_acc: &Accounts, a: &Auth, pw: Option<&Value>) -> bool {
    match (a.uid(), pw) {
        (Some(uid), Some(Value::String(p))) if !p.is_empty() => app_acc.verify_password(uid, pw),
        _ => false,
    }
}

// ------------------------------------------------------------------ devices
fn devkey(a: &Auth) -> String {
    match &a.device {
        Some(d) if !d.id.is_empty() => format!("dev:{}:{}", d.id, d.created.unwrap_or(0)),
        _ => format!("local:{}", a.uid().unwrap_or("")),
    }
}

/// The stored record for this device, or {} - a record made for an earlier device with the same id doesn't count.
fn rec_of(s: &mut St, dev: &Device) -> Map<String, Value> {
    match s.map("devices").get(&dev.id) {
        Some(Value::Object(r)) if r.get("c").and_then(|c| c.as_i64()) == Some(dev.created.unwrap_or(0)) => r.clone(),
        _ => Map::new(),
    }
}

#[derive(Clone, Default)]
pub struct Limits {
    /// the device's list when an owner / admin LOCKED it to chosen profiles (a "limited" device), else None
    pub allowed: Option<Vec<String>>,
    /// the profiles handoff.rs lets the device use at all (None = no narrowing); a newly signed-in device has an
    /// empty list without being "limited"
    pub usable: Option<Vec<String>>,
    pub no_update: bool,
    pub no_settings: bool,
    pub kids: bool,
}

impl Limits {
    fn limited(&self) -> bool {
        self.allowed.is_some() || self.no_update || self.no_settings || self.kids
    }
    fn json(&self) -> Value {
        json!({"allowedProfiles": self.allowed, "noUpdate": self.no_update, "noSettings": self.no_settings, "kidsDevice": self.kids})
    }
}

fn norm(rec: &Map<String, Value>) -> Limits {
    Limits {
        allowed: rec.get("allowedProfiles").and_then(|v| v.as_array()).map(|l| l.iter().map(|x| py_str(Some(x))).collect()),
        no_update: truthy(rec.get("noUpdate")),
        no_settings: truthy(rec.get("noSettings")),
        kids: truthy(rec.get("kidsDevice")),
        usable: None,
    }
}

/// A list stored here by the first version of this module moves into handoff.rs, once. Call with the lock held.
fn migrate_allowed(s: &mut St, dev: &Device, rec: &mut Map<String, Value>) {
    let ap: Vec<String> = match rec.get("allowedProfiles").and_then(|v| v.as_array()) {
        Some(l) => l.iter().map(|x| py_str(Some(x))).collect(),
        None => return,
    };
    crate::handoff::store(&dev.id, "listed", &ap);
    rec.remove("allowedProfiles");
    rec.insert("lockProfiles".into(), Value::Bool(true));
    rec.insert("c".into(), json!(dev.created.unwrap_or(0)));
    s.map("devices").insert(dev.id.clone(), Value::Object(rec.clone()));
    s.save();
}

/// The limits of a device record, with the profile list from handoff.rs (THE one place that stores it).
fn norm_dev(rec: &Map<String, Value>, dev: &Device) -> Limits {
    let mut l = norm(rec);
    let (mode, pids) = crate::handoff::entry_of(dev);
    l.usable = if mode == "listed" { Some(pids) } else { None };
    l.allowed = if truthy(rec.get("lockProfiles")) { l.usable.clone() } else { None };
    l
}

fn limits_of_dev(dev: &Device) -> Limits {
    let r = {
        let mut s = st();
        let mut r = rec_of(&mut s, dev);
        if r.get("allowedProfiles").map(|v| v.is_array()).unwrap_or(false) {
            migrate_allowed(&mut s, dev, &mut r);
        }
        r
    };
    norm_dev(&r, dev)
}

fn limits_of(a: &Auth) -> Limits {
    match &a.device {
        Some(d) if !d.id.is_empty() => limits_of_dev(d),
        _ => Limits::default(), // this computer is never limited
    }
}

fn trusted(a: &Auth) -> bool {
    let mut s = st();
    match &a.device {
        Some(d) if !d.id.is_empty() => truthy(rec_of(&mut s, d).get("trusted")),
        _ => {
            let uid = a.uid().unwrap_or("").to_string();
            s.map("localTrusted").get(&uid).map(|v| truthy(Some(v))).unwrap_or(true) // this computer: trusted unless switched off
        }
    }
}

/// "update" | "settings": false when the calling device's limits take that right away.
pub fn device_allows(a: &Auth, what: &str) -> bool {
    if !a.active || a.device.is_none() {
        return true;
    }
    let l = limits_of(a);
    if what == "settings" {
        !l.no_settings
    } else {
        !l.no_update
    }
}

/// accounts::device_perms hook: what this device's limits leave of the person's permissions.
pub fn perms_filter(device: &Device, mut perms: Map<String, Value>) -> Map<String, Value> {
    if device.id.is_empty() {
        return perms;
    }
    let l = {
        let mut s = st();
        if s.file.is_none() {
            return perms;
        }
        let r = rec_of(&mut s, device);
        norm(&r)
    };
    if l.no_update {
        for k in ["download", "upload", "editLibrary", "approveRequests", "convert", "delete"] {
            if perms.contains_key(k) {
                perms.insert(k.into(), Value::Bool(false));
            }
        }
    }
    if l.no_settings {
        for k in ["settings", "users"] {
            if perms.contains_key(k) {
                perms.insert(k.into(), Value::Bool(false));
            }
        }
    }
    perms
}

/// {trusted, limited, limits}: added to every public device record.
pub fn device_summary(dev: &Device) -> Map<String, Value> {
    if st().file.is_none() {
        return Map::new();
    }
    let l = limits_of_dev(dev);
    let r = {
        let mut s = st();
        rec_of(&mut s, dev)
    };
    let mut m = Map::new();
    m.insert("trusted".into(), Value::Bool(truthy(r.get("trusted"))));
    m.insert("limited".into(), Value::Bool(l.limited()));
    m.insert("limits".into(), l.json());
    m
}

/// A profile was deleted.
pub fn forget_profile(pid: &str) {
    let mut s = st();
    let mut hit = s.map("pins").remove(pid).is_some();
    let suffix = format!("|{}", pid);
    let g = s.map("grants");
    let before = g.len();
    g.retain(|k, _| !k.ends_with(&suffix));
    hit |= g.len() != before;
    let c = s.map("current");
    let before = c.len();
    c.retain(|_, v| v.as_str() != Some(pid));
    hit |= c.len() != before;
    if hit {
        s.save();
    }
}

// ------------------------------------------------------------------ open / access
fn is_open(key: &str, pid: &str) -> bool {
    let mut s = st();
    s.map("grants").get(&format!("{}|{}", key, pid)).and_then(|v| v.as_f64()).map(|e| e > now()).unwrap_or(false)
}

fn grant(key: &str, pid: &str) -> i64 {
    let mut s = st();
    let n = now();
    s.map("grants").retain(|_, v| v.as_f64().map(|e| e > n).unwrap_or(false));
    let exp = (n as i64) + GRANT_TTL;
    s.map("grants").insert(format!("{}|{}", key, pid), json!(exp));
    let c = s.map("current");
    c.insert(key.to_string(), json!(pid));
    if c.len() > 4000 {
        let ks: Vec<String> = c.keys().take(2000).cloned().collect();
        for k in ks {
            c.remove(&k);
        }
    }
    s.save();
    exp
}

fn needs_setup(owner: Option<&User>) -> bool {
    if !pins_on() || !admin_level(owner) {
        return false;
    }
    let mut s = st();
    s.map("settings").get("requirePinForAdmins").map(|v| truthy(Some(v))).unwrap_or(true)
}

/// The client says it knows the PIN flow (X-Nimbus-Caps: pins), or the owner asked for strict mode.
fn aware(req: &Req) -> bool {
    let caps = req.header("x-nimbus-caps").to_lowercase();
    if caps.split(',').any(|c| c.trim() == "pins") {
        return true;
    }
    let mut s = st();
    truthy(s.map("settings").get("strictPinSetup"))
}

/// None when this device may use profile p now, else the refusal body (always a 403).
fn access(a: &Auth, p: &Value, lim: &Limits, trusted: bool, aware: bool) -> Option<Value> {
    let pid = pid_of(p);
    if let Some(al) = &lim.usable {
        if !al.contains(&pid) {
            return Some(json!({"error": "This device can't use that profile.", "limit": "profile", "profile": pid}));
        }
    }
    if lim.kids && !is_kids(p) {
        return Some(json!({"error": "This device is set up for kids profiles only.", "limit": "kids", "profile": pid}));
    }
    if trusted {
        return None;
    }
    if has_pin(&pid) {
        if is_open(&devkey(a), &pid) {
            return None;
        }
        return Some(json!({"error": "Enter this profile's PIN.", "pin": "required", "profile": pid}));
    }
    if aware && needs_setup(a.user.as_ref()) && !a.local {
        return Some(json!({"error": "Set a PIN for this profile first. Update Nimbus on this device if you can't see where.",
                           "pin": "setup-required", "profile": pid}));
    }
    None
}

/// GET /api/profiles on a limited device only lists the profiles it may use.
pub fn filter_profiles(req: &Req, a: &Auth, resp: Resp) -> Resp {
    if req.path != "/api/profiles" || !a.active || a.device.is_none() || resp.status != 200 {
        return resp;
    }
    let lim = limits_of(a);
    if lim.allowed.is_none() && !lim.kids {
        return resp;
    }
    let mut v = match &resp.body {
        crate::http::Body::Bytes(b) => match serde_json::from_slice::<Value>(b) {
            Ok(v) => v,
            Err(_) => return resp,
        },
        _ => return resp,
    };
    let list = match v.get("profiles").and_then(|x| x.as_array()) {
        Some(l) => l.clone(),
        None => return resp,
    };
    let keep: Vec<Value> = list
        .into_iter()
        .filter(|p| p.is_object() && lim.allowed.as_ref().map(|al| al.contains(&pid_of(p))).unwrap_or(true) && (!lim.kids || is_kids(p)))
        .collect();
    v["profiles"] = Value::Array(keep);
    Resp { status: resp.status, headers: resp.headers, body: crate::http::Body::Bytes(serde_json::to_vec(&v).unwrap_or_default().into()) }
}

// ------------------------------------------------------------------ the pre-gate
pub enum Pre {
    Done(Resp),
    /// go on; Some(req) = the request with X-Nimbus-Profile filled in (every request on a limited device is that profile's)
    Pass(Option<Req>),
}

fn refuse(body: Value) -> Pre {
    Pre::Done(Resp::json(&body, 403))
}

const CHOOSE_OK: [&str; 5] = ["/api/profiles", "/api/avatars", "/api/library", "/api/status", "/api/ping"];

/// Call before accounts.gate() for every request.
pub fn pre(acc: &Accounts, req: &Req) -> Pre {
    let path = req.path.as_str();
    let is_api = path.starts_with("/api/");
    if !is_api && !(path.starts_with("/media/") || path.starts_with("/subs/") || path.starts_with("/linked/")) {
        return Pre::Pass(None);
    }
    if path == "/api/status" || path == "/api/ping" || !acc.is_setup() {
        return Pre::Pass(None);
    }
    if st().file.is_none() {
        return Pre::Pass(None);
    }
    let a = acc.identify(req);
    if !a.active || a.user.is_none() {
        return Pre::Pass(None); // accounts.gate answers 401
    }
    // hand-off's one-time migration runs on the first signed-in request, as in Python (limits -> handoff.device_set):
    // the devices that exist then (this computer) keep every profile, devices paired later start empty
    crate::handoff::migrate(acc);
    if path == "/api/limits" || path.starts_with("/api/limits/") {
        return Pre::Done(route(acc, req, &a));
    }
    let lim = limits_of(&a);
    let write = !matches!(req.method.as_str(), "GET" | "HEAD");
    static SW: OnceLock<Regex> = OnceLock::new();
    let sw = SW.get_or_init(|| Regex::new(r"^/api/(?:users(?:/.*)?|devices(?:/.*)?|auth/(?:settings|password|account|2fa.*|invite.*)|pair/start)$").expect("re"));
    if lim.no_settings && write && sw.is_match(path) {
        return refuse(json!({"error": "This device can't change settings.", "limit": "settings"}));
    }
    let limited_profiles = lim.allowed.is_some() || lim.kids;
    if limited_profiles && write && (path == "/api/profiles" || path.starts_with("/api/profiles/") || path.starts_with("/api/parental/")) {
        return refuse(json!({"error": "Profiles can't be changed from this device.", "limit": "profile"}));
    }
    if path.starts_with("/api/auth/") || path.starts_with("/api/pair/") {
        return Pre::Pass(None);
    }
    let mut pids: Vec<String> = parse_qs(&req.query, true).remove("p").unwrap_or_default();
    let hp = req.header("x-nimbus-profile").trim().to_string();
    if !hp.is_empty() {
        pids.push(hp);
    }
    let mine = device_profiles(&a);
    let named: Vec<&Value> = pids.iter().filter_map(|x| mine.iter().find(|p| pid_of(p) == *x)).collect();
    if !named.is_empty() {
        let tr = trusted(&a);
        let aw = aware(req);
        for p in named {
            if let Some(no) = access(&a, p, &lim, tr, aw) {
                return refuse(no);
            }
        }
        return Pre::Pass(None);
    }
    if limited_profiles && pids.is_empty() {
        let key = devkey(&a);
        let cur = st().map("current").get(&key).and_then(|v| v.as_str()).map(String::from);
        if let Some(cur) = cur {
            if let Some(p) = mine.iter().find(|p| pid_of(p) == cur) {
                if access(&a, p, &lim, trusted(&a), aware(req)).is_none() {
                    let mut headers = req.headers.clone();
                    headers.insert("x-nimbus-profile".into(), cur);
                    return Pre::Pass(Some(Req { method: req.method.clone(), path: req.path.clone(), query: req.query.clone(), headers, peer: req.peer.clone(), body: req.body.clone() }));
                }
            }
        }
        if CHOOSE_OK.contains(&path) || path.starts_with("/api/avatars/") {
            return Pre::Pass(None);
        }
        return refuse(json!({"error": "Choose a profile on this device first.", "profile": "choose"}));
    }
    Pre::Pass(None)
}

// ------------------------------------------------------------------ API
type R = Result<Value, (u16, Value)>;

fn bad(msg: &str, code: u16) -> (u16, Value) {
    (code, json!({ "error": msg }))
}

fn log(a: &Auth, detail: &str, profile: Option<&str>) {
    let name = a.user.as_ref().map(|u| u.name.clone());
    crate::activity::log("security", a.uid(), name.as_deref(), profile, None, None, Some(detail), None);
}

fn own_profile(a: &Auth, pid: Option<&Value>) -> Result<Value, (u16, Value)> {
    let want = py_str(pid);
    profiles_of(a.uid()).into_iter().find(|p| pid_of(p) == want && !matches!(pid, None | Some(Value::Null))).ok_or_else(|| bad("Unknown profile", 404))
}

fn settings_view() -> Value {
    let mut s = st();
    let m = s.map("settings");
    json!({"requirePinForAdmins": m.get("requirePinForAdmins").map(|v| truthy(Some(v))).unwrap_or(true), "strictPinSetup": truthy(m.get("strictPinSetup"))})
}

fn state(a: &Auth) -> Value {
    let lim = limits_of(a);
    let key = devkey(a);
    let tr = trusted(a);
    let ns = needs_setup(a.user.as_ref());
    let mut out = vec![];
    for p in profiles_of(a.uid()) {
        let pid = pid_of(&p);
        let no = access(a, &p, &lim, tr, true);
        let hp = has_pin(&pid);
        let allowed = !no.as_ref().map(|n| truthy(n.get("limit"))).unwrap_or(false);
        out.push(json!({"id": pid, "name": p.get("name"), "kids": is_kids(&p), "hasPin": hp,
                        "pinRequired": !tr && (hp || (ns && !a.local)), "needsSetup": !hp && ns, "open": no.is_none(), "allowed": allowed}));
    }
    let cur = st().map("current").get(&key).and_then(|v| v.as_str()).map(String::from);
    let cur_ok = cur.as_ref().map(|c| out.iter().any(|x| x["id"].as_str() == Some(c) && x["open"] == json!(true))).unwrap_or(false);
    json!({"device": {"id": a.device.as_ref().map(|d| d.id.clone()), "local": a.local, "trusted": tr, "limits": lim.json()},
           "profiles": out.into_iter().filter(|x| x["allowed"] == json!(true)).collect::<Vec<_>>(),
           "current": if cur_ok { json!(cur) } else { Value::Null },
           "settings": settings_view(), "canSetLimits": admin_level(a.user.as_ref()) && !lim.limited(), "pins": pins_on()})
}

fn open(a: &Auth, b: &Value) -> R {
    let p = own_profile(a, b.get("profile"))?;
    let pid = pid_of(&p);
    let lim = limits_of(a);
    let tr = trusted(a);
    let no = access(a, &p, &lim, tr, true);
    if let Some(n) = &no {
        if truthy(n.get("limit")) {
            return Err((403, n.clone()));
        }
    }
    let key = devkey(a);
    if tr {
    } else if has_pin(&pid) {
        let fk = format!("pin|{}|{}", key, pid);
        let all = format!("pinall|{}", pid);
        let mut s = st();
        let wait = std::cmp::max(s.throttled(&fk), s.throttled_by(&all, PIN_ALL_TRIES, PIN_ALL_WINDOW));
        if wait > 0 {
            return Err((429, json!({"error": "Too many wrong PINs. Try again in a few minutes.", "retryAfter": wait})));
        }
        if empty(b.get("pin")) {
            return Err((403, json!({"error": "Enter this profile's PIN.", "pin": "required", "profile": pid})));
        }
        let rec = s.map("pins").get(&pid).cloned();
        if !check_pin(b.get("pin"), rec.as_ref()) {
            let left = s.fail(&fk);
            s.fail(&all);
            return Err((403, json!({"error": "That PIN isn't right.", "pin": "wrong", "triesLeft": left, "profile": pid})));
        }
        s.fails.remove(&fk);
    } else if let Some(n) = no {
        return Err((403, n)); // setup-required
    }
    Ok(json!({"ok": true, "profile": pid, "expires": grant(&key, &pid)}))
}

fn close(a: &Auth, b: &Value) -> R {
    let key = devkey(a);
    let pid = if truthy(b.get("profile")) { Some(py_str(b.get("profile"))) } else { None };
    let mut s = st();
    let pre = format!("{}|", key);
    s.map("grants").retain(|g, _| !(g.starts_with(&pre) && pid.as_ref().map(|p| *g == format!("{}{}", pre, p)).unwrap_or(true)));
    let c = s.map("current");
    if pid.is_none() || c.get(&key).and_then(|v| v.as_str()) == pid.as_deref() {
        c.remove(&key);
    }
    s.save();
    Ok(json!({"ok": true}))
}

/// The caller knows the current PIN or the account password (this computer may set a first PIN without).
fn prove(acc: &Accounts, a: &Auth, pid: &str, b: &Value) -> Result<(), (u16, Value)> {
    let key = format!("prove|{}|{}", devkey(a), pid);
    let rec = {
        let mut s = st();
        let wait = s.throttled(&key);
        if wait > 0 {
            return Err((429, json!({"error": "Too many wrong tries. Try again in a few minutes.", "retryAfter": wait})));
        }
        s.map("pins").get(pid).cloned().filter(|r| r.as_object().map(|o| !o.is_empty()).unwrap_or(false))
    };
    if rec.is_some() && !empty(b.get("currentPin")) && check_pin(b.get("currentPin"), rec.as_ref()) {
        st().fails.remove(&key);
        return Ok(());
    }
    if password_ok(acc, a, b.get("password")) {
        st().fails.remove(&key);
        return Ok(());
    }
    if rec.is_none() && a.local {
        return Ok(());
    }
    if empty(b.get("currentPin")) && empty(b.get("password")) {
        return Err((403, json!({"error": "Enter the current PIN or your account password.", "proof": "required"})));
    }
    st().fail(&key);
    Err((403, json!({"error": "That PIN or password isn't right.", "proof": "wrong"})))
}

fn set_pin(acc: &Accounts, a: &Auth, b: &Value) -> R {
    if !pins_on() {
        return Err(pins_off_err());
    }
    let p = own_profile(a, b.get("profile"))?;
    let pid = pid_of(&p);
    if limits_of(a).no_settings {
        return Err((403, json!({"error": "This device can't change settings.", "limit": "settings"})));
    }
    let removing = empty(b.get("pin"));
    let new = if removing { None } else { Some(hash_pin(&pin_text(b.get("pin"))).map_err(|e| bad(&e, 400))?) };
    prove(acc, a, &pid, b)?;
    let key = devkey(a);
    match new {
        None => {
            if needs_setup(a.user.as_ref()) {
                return Err((409, json!({"error": "Owner and admin profiles need a PIN. Turn that rule off in Settings first.", "pin": "required-for-admins"})));
            }
            {
                let mut s = st();
                s.map("pins").remove(&pid);
                s.save();
            }
            log(a, "Profile PIN removed", Some(&pid));
            Ok(json!({"ok": true, "hasPin": false}))
        }
        Some(h) => {
            {
                let mut s = st();
                s.map("pins").insert(pid.clone(), h);
                let mine = format!("{}|{}", key, pid);
                let suffix = format!("|{}", pid);
                s.map("grants").retain(|g, _| !(g.ends_with(&suffix) && *g != mine)); // every other device has to enter the new PIN
                s.save();
            }
            let exp = grant(&key, &pid);
            log(a, "Profile PIN set", Some(&pid));
            Ok(json!({"ok": true, "hasPin": true, "expires": exp}))
        }
    }
}

fn reset_pin(acc: &Accounts, a: &Auth, b: &Value) -> R {
    if !pins_on() {
        return Err(pins_off_err());
    }
    let pid = if truthy(b.get("profile")) { py_str(b.get("profile")) } else { String::new() };
    let p = profiles().into_iter().find(|x| pid_of(x) == pid).ok_or_else(|| bad("Unknown profile", 404))?;
    if limits_of(a).no_settings {
        return Err((403, json!({"error": "This device can't change settings.", "limit": "settings"})));
    }
    let owner = p.get("owner").and_then(|o| o.as_str()).map(String::from);
    if owner.is_some() && owner.as_deref() == a.uid() {
        let key = format!("prove|{}|{}", devkey(a), pid);
        let wait = st().throttled(&key);
        if wait > 0 {
            return Err((429, json!({"error": "Too many wrong tries. Try again in a few minutes.", "retryAfter": wait})));
        }
        if !password_ok(acc, a, b.get("password")) {
            if !empty(b.get("password")) {
                st().fail(&key);
            }
            return Err((403, json!({"error": "Enter your account password to reset this PIN.", "proof": "required"})));
        }
        st().fails.remove(&key);
    } else {
        let target = owner.as_deref().and_then(|o| acc.user_by_id(o));
        if !(admin_level(a.user.as_ref()) && target.is_some() && rank(a.user.as_ref()) > rank(target.as_ref())) {
            return Err((403, json!({"error": "Only the owner or an admin can reset someone else's PIN."})));
        }
    }
    {
        let mut s = st();
        s.map("pins").remove(&pid);
        let suffix = format!("|{}", pid);
        s.map("grants").retain(|g, _| !g.ends_with(&suffix));
        s.save();
    }
    log(a, "Profile PIN reset", Some(&pid));
    Ok(json!({"ok": true, "hasPin": false}))
}

fn trust(acc: &Accounts, a: &Auth, b: &Value) -> R {
    if !(a.local || trusted(a)) {
        return Err((403, json!({"error": "Do this from a device you already trust, or on the computer that runs Nimbus.", "trust": "untrusted"})));
    }
    let on = truthy(b.get("trusted"));
    let target = b.get("device");
    if empty(target) {
        if !a.local {
            return Err(bad("Name the device to trust.", 400));
        }
        let mut s = st();
        s.map("localTrusted").insert(a.uid().unwrap_or("").to_string(), Value::Bool(on));
        s.save();
    } else {
        let t = py_str(target);
        let dev = acc.all_devices().into_iter().find(|x| x.id == t);
        let dev = match dev {
            Some(d) if Some(d.user_id.as_str()) == a.uid() => d,
            _ => return Err(bad("Unknown device", 404)),
        };
        let mut s = st();
        let mut r = rec_of(&mut s, &dev);
        r.insert("trusted".into(), Value::Bool(on));
        r.insert("c".into(), json!(dev.created.unwrap_or(0)));
        s.map("devices").insert(dev.id.clone(), Value::Object(r));
        s.save();
    }
    log(a, if on { "Device trusted" } else { "Device no longer trusted" }, None);
    Ok(json!({"ok": true, "trusted": on}))
}

fn devices(acc: &Accounts, a: &Auth) -> R {
    let every = admin_level(a.user.as_ref());
    let names: HashMap<String, Value> = acc.users_brief().into_iter().map(|u| (py_str(u.get("id")), u.get("name").cloned().unwrap_or(Value::Null))).collect();
    let cur = a.device.as_ref().map(|d| d.id.clone());
    let mut out = vec![];
    for dev in acc.all_devices() {
        if !every && Some(dev.user_id.as_str()) != a.uid() {
            continue;
        }
        let mut row = json!({"id": dev.id, "userId": dev.user_id, "userName": names.get(&dev.user_id).cloned().unwrap_or(Value::Null),
                             "name": dev.name, "platform": dev.platform, "lastSeen": dev.last_seen, "current": Some(&dev.id) == cur.as_ref()});
        for (k, v) in device_summary(&dev) {
            row[k] = v;
        }
        out.push(row);
    }
    Ok(json!({ "devices": out }))
}

fn need_setter(a: &Auth) -> Result<(), (u16, Value)> {
    if !admin_level(a.user.as_ref()) {
        return Err((403, json!({"error": "Only the owner or an admin can do that."})));
    }
    if limits_of(a).limited() {
        return Err((403, json!({"error": "This device has limits, so it can't change them.", "limit": "settings"})));
    }
    Ok(())
}

fn set_device(acc: &Accounts, a: &Auth, b: &Value) -> R {
    need_setter(a)?;
    let want = if truthy(b.get("device")) { py_str(b.get("device")) } else { String::new() };
    let dev = acc.all_devices().into_iter().find(|x| x.id == want).ok_or_else(|| bad("Unknown device", 404))?;
    let target = acc.user_by_id(&dev.user_id);
    let is_owner = a.user.as_ref().map(|u| u.role == "owner").unwrap_or(false);
    if Some(dev.user_id.as_str()) != a.uid() && !is_owner && !(rank(a.user.as_ref()) > rank(target.as_ref())) {
        return Err((403, json!({"error": "You can only limit devices of people ranked below you."})));
    }
    let own: Vec<String> = profiles_of(Some(&dev.user_id)).iter().map(pid_of).collect();
    let bo = b.as_object().cloned().unwrap_or_default();
    // the profile list itself is stored by handoff.rs (one source of truth); here only "locked or not"
    let mut lock_change: Option<Option<Vec<String>>> = None;
    if bo.contains_key("allowedProfiles") {
        match bo.get("allowedProfiles") {
            Some(Value::Null) | None => {
                let (_, pids) = crate::handoff::entry_of(&dev);
                crate::handoff::store(&dev.id, "all", &pids.into_iter().filter(|x| !own.contains(x)).collect::<Vec<_>>());
                lock_change = Some(None);
            }
            Some(Value::Array(l)) if l.len() <= 20 => {
                let mut ap: Vec<String> = l.iter().map(|x| py_str(Some(x))).collect();
                if ap.iter().any(|x| !own.contains(x)) {
                    return Err(bad("Those profiles don't belong to this device's account.", 400));
                }
                ap.sort();
                ap.dedup();
                crate::handoff::store(&dev.id, "listed", &ap);
                lock_change = Some(Some(ap));
            }
            _ => return Err(bad("allowedProfiles is a list of profile ids, or null.", 400)),
        }
    }
    let mut s = st();
    let mut r = rec_of(&mut s, &dev);
    r.insert("c".into(), json!(dev.created.unwrap_or(0)));
    if let Some(lc) = &lock_change {
        r.remove("allowedProfiles");
        if lc.is_none() {
            r.remove("lockProfiles");
        } else {
            r.insert("lockProfiles".into(), Value::Bool(true));
        }
    }
    for k in LIMIT_KEYS {
        if let Some(v) = bo.get(k) {
            match v {
                Value::Bool(true) => {
                    r.insert(k.into(), Value::Bool(true));
                }
                Value::Bool(false) => {
                    r.remove(k);
                }
                _ => return Err(bad(&format!("{} is true or false.", k), 400)),
            }
        }
    }
    let lim = norm_dev(&r, &dev);
    s.map("devices").insert(dev.id.clone(), Value::Object(r));
    let key = format!("dev:{}:{}", dev.id, dev.created.unwrap_or(0));
    let c = s.map("current");
    if let (Some(cur), Some(al)) = (c.get(&key).and_then(|v| v.as_str()).map(String::from), &lim.usable) {
        if !al.contains(&cur) {
            c.remove(&key);
        }
    }
    s.save();
    drop(s);
    log(a, &format!("Device limits changed: {}", if dev.name.is_empty() { &dev.id } else { &dev.name }), None);
    let mut out = json!({"ok": true, "device": dev.id});
    for (k, v) in device_summary(&dev) {
        out[k] = v;
    }
    Ok(out)
}

fn settings(acc: &Accounts, a: &Auth, b: &Value) -> R {
    need_setter(a)?;
    if let (Some(Value::Bool(sp)), false) = (b.get("strictPinSetup"), b.get("requirePinForAdmins").is_some()) {
        let mut s = st();
        s.map("settings").insert("strictPinSetup".into(), Value::Bool(*sp));
        s.save();
        return Ok(json!({"ok": true, "strictPinSetup": sp}));
    }
    let on = match b.get("requirePinForAdmins") {
        Some(Value::Bool(v)) => *v,
        _ => return Err(bad("requirePinForAdmins is true or false.", 400)),
    };
    if !on {
        let key = format!("prove|{}|settings", devkey(a));
        let wait = st().throttled(&key);
        if wait > 0 {
            return Err((429, json!({"error": "Too many wrong tries. Try again in a few minutes.", "retryAfter": wait})));
        }
        if b.get("iUnderstand") != Some(&Value::Bool(true)) {
            return Err((400, json!({"error": "Confirm that you understand the risk.", "confirm": "required"})));
        }
        if !password_ok(acc, a, b.get("password")) {
            if !empty(b.get("password")) {
                st().fail(&key);
            }
            return Err((403, json!({"error": "Enter your account password to turn this off.", "proof": "required"})));
        }
        st().fails.remove(&key);
    }
    {
        let mut s = st();
        s.map("settings").insert("requirePinForAdmins".into(), Value::Bool(on));
        s.save();
    }
    log(a, &format!("PIN for owner and admin profiles: {}", if on { "required" } else { "TURNED OFF" }), None);
    Ok(json!({"ok": true, "requirePinForAdmins": on}))
}

fn route(acc: &Accounts, req: &Req, a: &Auth) -> Resp {
    let path = req.path.as_str();
    let res: R = match req.method.as_str() {
        "GET" | "HEAD" => match path {
            "/api/limits/state" => Ok(state(a)),
            "/api/limits/devices" => devices(acc, a),
            "/api/limits/settings" => Ok(settings_view()),
            _ => Err(bad("Unknown endpoint", 404)),
        },
        "POST" => {
            if req.body.len() > 8192 {
                return Resp::json(&json!({"error": "Too big."}), 413);
            }
            let body: Value = if req.body.is_empty() {
                json!({})
            } else {
                match serde_json::from_slice::<Value>(&req.body) {
                    Ok(v) if v.is_object() => v,
                    _ => return Resp::json(&json!({"error": "Expected JSON."}), 400),
                }
            };
            let known = ["/api/limits/open", "/api/limits/close", "/api/limits/pin", "/api/limits/pin/reset", "/api/limits/trust", "/api/limits/device", "/api/limits/settings"];
            if !known.contains(&path) {
                return Resp::json(&json!({"error": "Unknown endpoint"}), 404);
            }
            let origin = req.header("origin").to_lowercase();
            let host = req.header("host").to_lowercase();
            if !origin.is_empty() && origin != format!("http://{}", host) && origin != format!("https://{}", host) {
                return Resp::json(&json!({"error": "Cross-site request refused."}), 403);
            }
            match path {
                "/api/limits/open" => open(a, &body),
                "/api/limits/close" => close(a, &body),
                "/api/limits/pin" => set_pin(acc, a, &body),
                "/api/limits/pin/reset" => reset_pin(acc, a, &body),
                "/api/limits/trust" => trust(acc, a, &body),
                "/api/limits/device" => set_device(acc, a, &body),
                _ => settings(acc, a, &body),
            }
        }
        _ => Err(bad("Method not allowed", 405)),
    };
    match res {
        Ok(v) => Resp::json(&v, 200),
        Err((code, body)) => {
            let ra = body.get("retryAfter").and_then(|v| v.as_i64()).filter(|n| *n > 0);
            let r = Resp::json(&body, code);
            match ra {
                Some(n) => r.with_header("Retry-After", &n.to_string()),
                None => r,
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn limits_normalise() {
        let mut r = Map::new();
        r.insert("allowedProfiles".into(), json!(["a", 2]));
        r.insert("noUpdate".into(), json!(true));
        let l = norm(&r);
        assert_eq!(l.allowed, Some(vec!["a".to_string(), "2".to_string()]));
        assert!(l.no_update && !l.no_settings && l.limited());
        assert!(!Limits::default().limited());
    }
}
