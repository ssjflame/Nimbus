//! Profiles on devices, profile hand-off and roaming profiles (a port of server/handoff.py, same DATA/handoff.json).
//!
//! 1. Which profiles a DEVICE may use: "all" (its account's profiles plus profiles it was given) or "listed" (only the
//!    listed ones). A newly signed-in device starts "listed" with nothing ("ask"), unless the owner chose "all".
//! 2. Hand-off: a device shows a 6-digit code; a device that already uses the profile, the top two ranks or this
//!    computer approves, and the profile is added to the asking device. Codes live 5 minutes, work once, and die
//!    after 5 wrong guesses (server-wide).
//! 3. Roaming: /api/profiles/export gives a signed bundle (look, picture, ratings, lists, preferences);
//!    /api/profiles/import creates or merges it under the caller's own account.
//!
//! Locking: never call into Accounts while holding this module's lock (migrate() lists devices first, then locks).
use crate::accounts::{rank, Accounts, Auth, Device};
use crate::http::Resp;
use crate::routes::Ctx;
use crate::util::*;
use indexmap::IndexMap;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard, OnceLock};

const REQ_TTL: f64 = 300.0;
const REQ_TRIES: u32 = 5;
const MAX_REQS: usize = 200;
const MAX_BUNDLE_BYTES: usize = 6 * 1024 * 1024;
const MAX_PORTABLE: usize = 20000;
const PORTABLE: [&str; 5] = ["rating/", "like/", "pref/", "list/", "item/"];
const AVATAR_COLORS: i64 = 8;
const AVATAR_FACES: i64 = 6;

struct HReq {
    code: String,
    device: String,
    device_name: String,
    platform: String,
    user: String,
    user_name: String,
    expires: f64,
    tries: u32,
    status: &'static str,
    want: Option<String>,
    profile: Option<String>,
}

struct St {
    file: Option<PathBuf>,
    data: PathBuf,
    cache: Option<Value>,
    reqs: IndexMap<String, HReq>,
}

fn st() -> MutexGuard<'static, St> {
    static S: OnceLock<Mutex<St>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(St { file: None, data: PathBuf::new(), cache: None, reqs: IndexMap::new() }))
        .lock()
        .unwrap_or_else(|e| e.into_inner())
}

pub fn init(data_dir: &Path) {
    let mut s = st();
    s.file = Some(data_dir.join("handoff.json"));
    s.data = data_dir.to_path_buf();
    s.cache = None;
    s.reqs.clear();
}

/// Set up on first use when main() hasn't (unit tests, tools).
fn ensure(acc: &Accounts) {
    let need = st().file.is_none();
    if need {
        init(acc.data_path());
    }
}

fn data_dir() -> PathBuf {
    st().data.clone()
}

fn is_pid(s: &str) -> bool {
    s.len() >= 2 && s.len() <= 13 && s.starts_with('p') && s[1..].bytes().all(|b| b.is_ascii_digit())
}

fn is_uuid(s: &str) -> bool {
    s.len() == 32 && s.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn sid(p: &Value) -> String {
    p.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string()
}

fn owner_of(p: &Value) -> Option<&str> {
    p.get("owner").and_then(|v| v.as_str())
}

impl St {
    fn d(&mut self) -> &mut Value {
        if self.cache.is_none() {
            let got = self.file.as_ref().filter(|f| f.exists()).and_then(|f| std::fs::read(f).ok()).and_then(|b| serde_json::from_slice::<Value>(&b).ok());
            let mut d = match got {
                Some(Value::Object(m)) => Value::Object(m),
                _ => json!({"v": 0, "secret": "", "settings": {"newDevices": "ask", "askSince": 0}, "devices": {}}),
            };
            if !d.get("settings").map(|v| v.is_object()).unwrap_or(false) {
                d["settings"] = json!({});
            }
            let nd = d["settings"].get("newDevices").and_then(|v| v.as_str()).unwrap_or("");
            if nd != "all" && nd != "ask" {
                d["settings"]["newDevices"] = json!("ask");
            }
            if d["settings"].get("askSince").is_none() {
                d["settings"]["askSince"] = json!(0);
            }
            if !d.get("devices").map(|v| v.is_object()).unwrap_or(false) {
                d["devices"] = json!({});
            }
            self.cache = Some(d);
        }
        self.cache.as_mut().expect("cache")
    }
    fn devices(&mut self) -> &mut Map<String, Value> {
        self.d()["devices"].as_object_mut().expect("devices")
    }
    fn save(&mut self) {
        let f = match &self.file {
            Some(f) => f.clone(),
            None => return,
        };
        let text = serde_json::to_string(self.d()).unwrap_or_else(|_| "{}".into());
        let _ = std::fs::create_dir_all(f.parent().unwrap_or(Path::new(".")));
        let tmp = f.with_file_name(format!("handoff.json.{}.{}.tmp", std::process::id(), token_hex(4)));
        if std::fs::write(&tmp, text).is_ok() {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600));
            }
            let _ = std::fs::rename(&tmp, &f);
        }
    }
    fn secret(&mut self) -> Vec<u8> {
        let cur = py_str(self.d().get("secret"));
        if cur.len() == 64 && cur.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) {
            return unhex(&cur).unwrap_or_default();
        }
        let s = token_hex(32);
        self.d()["secret"] = json!(s);
        self.save();
        unhex(&s).unwrap_or_default()
    }
    /// (mode, [pid]) for a device record.
    fn entry(&mut self, dev: &Device) -> (String, Vec<String>) {
        if let Some(Value::Object(e)) = self.devices().get(&dev.id) {
            if let Some(m @ ("all" | "listed")) = e.get("mode").and_then(|v| v.as_str()) {
                let pids = e.get("profiles").and_then(|v| v.as_array()).map(|l| l.iter().filter_map(|x| x.as_str().map(String::from)).collect()).unwrap_or_default();
                return (m.to_string(), pids);
            }
        }
        let s = &self.d()["settings"];
        let ask_since = s.get("askSince").and_then(|v| v.as_f64()).unwrap_or(0.0);
        if s.get("newDevices").and_then(|v| v.as_str()) == Some("ask") && dev.created.unwrap_or(0) as f64 >= ask_since {
            return ("listed".into(), vec![]);
        }
        ("all".into(), vec![])
    }
    fn prune(&mut self) {
        let now = now();
        self.reqs.retain(|_, q| q.expires + 600.0 >= now);
        for q in self.reqs.values_mut() {
            if q.status == "pending" && q.expires < now {
                q.status = "expired";
            }
        }
    }
}

/// Once per data folder (v 2): every device paired now keeps exactly what it can use today; devices signed in from
/// now on start with no profiles (unless someone chose "all" on purpose).
pub fn migrate(acc: &Accounts) {
    ensure(acc);
    if st().d().get("v").and_then(|v| v.as_i64()) == Some(2) {
        return;
    }
    let devs = acc.all_devices();
    if devs.is_empty() {
        // like handoff.py, which only migrates once a device exists: the first device (this computer, made with the
        // owner account) keeps every profile, devices paired after it start empty
        return;
    }
    let mut s = st();
    if s.d().get("v").and_then(|v| v.as_i64()) == Some(2) {
        return;
    }
    let (was_ask, ask_since, explicit) = {
        let d = s.d();
        let set = &d["settings"];
        let since = set.get("askSince").and_then(|v| v.as_f64()).unwrap_or(0.0);
        (d.get("v").and_then(|v| v.as_i64()) == Some(1) && set.get("newDevices").and_then(|v| v.as_str()) == Some("ask") && since > 0.0, since, truthy(set.get("explicit")))
    };
    for x in &devs {
        if s.devices().contains_key(&x.id) {
            continue;
        }
        let mode = if was_ask && x.created.unwrap_or(0) as f64 >= ask_since { "listed" } else { "all" };
        s.devices().insert(x.id.clone(), json!({"mode": mode, "profiles": []}));
    }
    let d = s.d();
    if !explicit {
        d["settings"]["newDevices"] = json!(if std::env::var("NIMBUS_NEW_DEVICES").ok().as_deref() == Some("all") { "all" } else { "ask" });
    }
    d["settings"]["askSince"] = json!(0);
    d["v"] = json!(2);
    s.save();
}

/// (mode, [pid]) for a device record (limits.rs).
pub fn device_set(acc: &Accounts, dev: &Device) -> (String, Vec<String>) {
    if dev.id.is_empty() {
        return ("all".into(), vec![]);
    }
    migrate(acc);
    st().entry(dev)
}

/// (mode, [pid]) without migrating first (limits.rs; main() migrates at start-up).
pub fn entry_of(dev: &Device) -> (String, Vec<String>) {
    if dev.id.is_empty() {
        return ("all".into(), vec![]);
    }
    st().entry(dev)
}

/// Store a device's mode and list as given (limits.rs has already checked it).
pub fn store(device_id: &str, mode: &str, pids: &[String]) {
    let mut s = st();
    s.devices().insert(device_id.to_string(), json!({"mode": mode, "profiles": pids}));
    s.save();
}

/// Record a device's mode and list.
pub fn set_device(acc: &Accounts, device_id: &str, mode: Option<&Value>, profiles: Option<&Value>) -> Result<Value, String> {
    ensure(acc);
    let mode = match mode.and_then(|v| v.as_str()) {
        Some(m @ ("all" | "listed")) => m.to_string(),
        _ => return Err("mode must be all or listed".into()),
    };
    if !acc.all_devices().iter().any(|d| d.id == device_id) {
        return Err("Unknown device".into());
    }
    let known: Vec<String> = crate::state::load_profiles(&data_dir()).iter().map(sid).collect();
    let mut pids: Vec<String> = vec![];
    match profiles {
        None | Some(Value::Null) => {}
        Some(Value::Array(l)) => {
            for p in l {
                match p.as_str() {
                    Some(x) if known.iter().any(|k| k == x) => {
                        if !pids.iter().any(|y| y == x) {
                            pids.push(x.to_string());
                        }
                    }
                    _ => return Err("Unknown profile".into()),
                }
            }
        }
        Some(Value::String(s)) if s.is_empty() => {}
        Some(_) => return Err("Unknown profile".into()),
    }
    if pids.len() > 40 {
        return Err("Too many profiles for one device".into());
    }
    migrate(acc);
    let mut s = st();
    s.devices().insert(device_id.to_string(), json!({"mode": mode, "profiles": pids}));
    s.save();
    Ok(json!({"mode": mode, "profiles": pids}))
}

fn grant(acc: &Accounts, dev: &Device, pid: &str) {
    migrate(acc);
    let mut s = st();
    let (mode, mut pids) = s.entry(dev);
    if !pids.iter().any(|x| x == pid) {
        pids.push(pid.to_string());
    }
    s.devices().insert(dev.id.clone(), json!({"mode": mode, "profiles": pids}));
    s.save();
}

/// The profile records this request may use, each with given=true when it isn't the caller's own.
pub fn usable(acc: &Accounts, a: &Auth, ps: &[Value]) -> Vec<Value> {
    ensure(acc);
    if !a.active {
        return ps.to_vec();
    }
    let uid = match a.uid() {
        Some(u) => u.to_string(),
        None => return vec![],
    };
    let own: Vec<Value> = ps.iter().filter(|p| owner_of(p) == Some(uid.as_str())).cloned().collect();
    let dev = match &a.device {
        None => return own, // this computer acting as the owner
        Some(d) => d,
    };
    migrate(acc);
    let (mode, pids) = st().entry(dev);
    let find = |i: &str| ps.iter().find(|p| sid(p) == i);
    let given = |p: &Value| {
        let mut p = p.clone();
        if owner_of(&p) != Some(uid.as_str()) {
            p["given"] = json!(true);
        }
        p
    };
    if mode == "all" {
        let mut out = own;
        for i in &pids {
            if let Some(p) = find(i) {
                if owner_of(p) != Some(uid.as_str()) {
                    out.push(given(p));
                }
            }
        }
        return out;
    }
    pids.iter().filter_map(|i| find(i)).map(given).collect()
}

/// accounts.gate asks this for every ?p= (and parental controls for X-Nimbus-Profile).
pub fn may_use(acc: &Accounts, a: &Auth, pid: &str) -> bool {
    ensure(acc);
    if !a.active {
        return true;
    }
    if !is_pid(pid) {
        return false;
    }
    usable(acc, a, &crate::state::load_profiles(&data_dir())).iter().any(|p| sid(p) == pid)
}

/// What GET /api/profiles answers with accounts.
pub fn visible(acc: &Accounts, a: &Auth) -> Vec<Value> {
    ensure(acc);
    let ps = crate::state::ensure_uuids(&data_dir());
    usable(acc, a, &ps)
}

fn top_two(a: &Auth) -> bool {
    a.user.is_some() && rank(a.user.as_ref()) >= 2
}

fn is_local(a: &Auth) -> bool {
    a.active && a.local && a.loopback
}

fn may_manage(a: &Auth) -> bool {
    is_local(a) || (a.user.is_some() && a.device.is_some() && top_two(a)) || (a.user.is_some() && a.device.is_none() && a.local)
}

fn sees_all(a: &Auth) -> bool {
    is_local(a) || top_two(a) || (a.device.is_none() && a.local)
}

/// Before POST /api/profiles: a "listed" device may only touch the profiles on its list, and may only create one
/// when it already holds every profile of its account.
pub fn check_profile_action(acc: &Accounts, a: &Auth, body: &Value) -> Result<(), String> {
    let dev = match (&a.device, a.active, a.uid()) {
        (Some(d), true, Some(_)) => d,
        _ => return Ok(()),
    };
    migrate(acc);
    let (mode, pids) = st().entry(dev);
    if mode != "listed" {
        return Ok(());
    }
    match body.get("action").and_then(|v| v.as_str()) {
        Some("create") => {
            let uid = a.uid();
            if crate::state::load_profiles(&data_dir()).iter().any(|p| owner_of(p) == uid && !pids.contains(&sid(p))) {
                return Err("This device can only use the profiles chosen for it. Add your profile from a device that has it.".into());
            }
        }
        Some("update") | Some("delete") => {
            let id = body.get("id").and_then(|v| v.as_str()).unwrap_or("\u{0}");
            if !pids.iter().any(|x| x == id) {
                return Err("This device can't change that profile.".into());
            }
        }
        _ => {}
    }
    Ok(())
}

/// After POST /api/profiles: a profile a "listed" device just made joins its list; the answer lists what the device
/// may use.
pub fn after_profile_action(acc: &Accounts, a: &Auth, body: &Value, mut result: Value, before: &[String]) -> Value {
    if !a.active || a.user.is_none() || !result.is_object() {
        return result;
    }
    if let Some(dev) = &a.device {
        if body.get("action").and_then(|v| v.as_str()) == Some("create") {
            let (mode, _) = st().entry(dev);
            if mode == "listed" {
                let made: Vec<String> = result
                    .get("profiles")
                    .and_then(|v| v.as_array())
                    .map(|l| l.iter().filter(|p| !before.contains(&sid(p)) && owner_of(p) == a.uid()).map(sid).collect())
                    .unwrap_or_default();
                for pid in made {
                    grant(acc, dev, &pid);
                }
            }
        }
    }
    result["profiles"] = json!(visible(acc, a));
    result
}

// ---------------------------------------------------------------- hand-off requests
fn public_profile(p: &Value) -> Value {
    let mut out = Map::new();
    for k in ["id", "name", "color", "face", "kids", "avatar", "uuid"] {
        if let Some(v) = p.get(k) {
            if !v.is_null() {
                out.insert(k.into(), v.clone());
            }
        }
    }
    if truthy(p.get("given")) {
        out.insert("given".into(), json!(true));
    }
    Value::Object(out)
}

fn find_profile(r: Option<&Value>) -> Option<Value> {
    let r = r.and_then(|v| v.as_str())?;
    let ps = crate::state::ensure_uuids(&data_dir());
    if is_pid(r) {
        return ps.into_iter().find(|p| sid(p) == r);
    }
    if is_uuid(r) {
        return ps.into_iter().find(|p| p.get("uuid").and_then(|v| v.as_str()) == Some(r));
    }
    None
}

type R = Result<Value, (u16, String)>;

fn refuse<T>(code: u16, msg: &str) -> Result<T, (u16, String)> {
    Err((code, msg.to_string()))
}

fn fmt_code(c: &str) -> String {
    format!("{} {}", &c[..3], &c[3..])
}

fn six_digits() -> String {
    let b = random_bytes(4);
    let n = u32::from_le_bytes([b[0], b[1], b[2], b[3]]) % 1_000_000;
    format!("{:06}", n)
}

fn req_start(a: &Auth, body: &Value) -> R {
    let dev = match &a.device {
        None => return refuse(400, "This computer already has every profile. Ask from the device that needs one."),
        Some(d) => d,
    };
    let mut want = None;
    if let Some(r) = body.get("profile").filter(|v| !v.is_null()) {
        match find_profile(Some(r)) {
            Some(p) => want = Some(sid(&p)),
            None => return refuse(404, "That profile isn't on this server."),
        }
    }
    let now = now();
    let mut s = st();
    s.prune();
    for q in s.reqs.values_mut() {
        if q.device == dev.id && q.status == "pending" {
            q.status = "expired";
        }
    }
    if s.reqs.len() >= MAX_REQS {
        return refuse(429, "Too many requests are waiting. Try again in a few minutes.");
    }
    let mut code = six_digits();
    while s.reqs.values().any(|q| q.status == "pending" && q.code == code) {
        code = six_digits();
    }
    let rid = format!("h{}", token_hex(8));
    let user = a.user.as_ref().expect("signed in");
    s.reqs.insert(
        rid.clone(),
        HReq {
            code: code.clone(),
            device: dev.id.clone(),
            device_name: if dev.name.is_empty() { "Device".into() } else { dev.name.clone() },
            platform: dev.platform.clone(),
            user: user.id.clone(),
            user_name: user.name.clone(),
            expires: now + REQ_TTL,
            tries: 0,
            status: "pending",
            want,
            profile: None,
        },
    );
    Ok(json!({"id": rid, "code": fmt_code(&code), "expires": (now + REQ_TTL) as i64}))
}

fn req_status(acc: &Accounts, a: &Auth, rid: &str) -> R {
    let (status, expires, pid) = {
        let mut s = st();
        s.prune();
        match (s.reqs.get(rid), &a.device) {
            (Some(q), Some(d)) if q.device == d.id => (q.status, q.expires as i64, q.profile.clone()),
            _ => return refuse(404, "Unknown request"),
        }
    };
    let mut out = json!({"status": status, "expires": expires});
    if status == "approved" {
        if let Some(pid) = pid {
            if let Some(p) = visible(acc, a).into_iter().find(|x| sid(x) == pid) {
                out["profile"] = public_profile(&p);
            }
        }
    }
    Ok(out)
}

fn pending(acc: &Accounts, a: &Auth) -> R {
    let all = sees_all(a);
    let uid = a.uid().unwrap_or("").to_string();
    let rows: Vec<(String, String, String, String, String, i64, Option<String>)> = {
        let mut s = st();
        s.prune();
        s.reqs
            .iter()
            .filter(|(_, q)| q.status == "pending" && (all || q.user == uid) && a.device.as_ref().map(|d| d.id != q.device).unwrap_or(true))
            .map(|(rid, q)| (rid.clone(), q.device_name.clone(), q.platform.clone(), q.user_name.clone(), format!("…{}", &q.code[4..]), q.expires as i64, q.want.clone()))
            .collect()
    };
    let mut out = vec![];
    for (rid, dn, pl, un, hint, exp, want) in rows {
        let mut item = json!({"id": rid, "deviceName": dn, "platform": pl, "userName": un, "hint": hint, "expires": exp});
        if let Some(w) = want {
            if let Some(p) = find_profile(Some(&json!(w))) {
                if may_use(acc, a, &sid(&p)) {
                    item["profile"] = public_profile(&p);
                }
            }
        }
        out.push(item);
    }
    Ok(json!({ "requests": out }))
}

fn approve(acc: &Accounts, a: &Auth, body: &Value) -> R {
    let code: String = py_str(body.get("code").filter(|v| truthy(Some(v)))).chars().filter(|c| c.is_ascii_digit()).collect();
    let all = sees_all(a);
    let uid = a.uid().unwrap_or("").to_string();
    // find the request (without holding the lock while asking about profiles)
    let (rid, want) = {
        let mut s = st();
        s.prune();
        if !code.is_empty() {
            if code.len() != 6 {
                return refuse(400, "Enter the 6-digit code shown on the other device.");
            }
            let hit = s.reqs.iter().find(|(_, q)| q.status == "pending" && ct_eq(&q.code, &code)).map(|(k, q)| (k.clone(), q.want.clone()));
            match hit {
                Some(h) => h,
                None => {
                    for q in s.reqs.values_mut() {
                        if q.status == "pending" {
                            q.tries += 1;
                            if q.tries >= REQ_TRIES {
                                q.status = "expired";
                            }
                        }
                    }
                    return refuse(400, "That code isn't right, or it has expired. Check the other device.");
                }
            }
        } else if let Some(r) = body.get("id").and_then(|v| v.as_str()) {
            match s.reqs.get(r) {
                Some(q) if q.status == "pending" => {
                    if !(all || q.user == uid) {
                        return refuse(403, "Enter the code shown on the other device.");
                    }
                    (r.to_string(), q.want.clone())
                }
                _ => return refuse(404, "That request has expired. Ask again on the other device."),
            }
        } else {
            return refuse(400, "Enter the 6-digit code shown on the other device.");
        }
    };
    let pref = match body.get("profile").filter(|v| !v.is_null()) {
        Some(v) => Some(v.clone()),
        None => want.map(Value::String),
    };
    let p = match pref.as_ref().filter(|v| truthy(Some(v))).and_then(|v| find_profile(Some(v))) {
        Some(p) => p,
        None => return refuse(400, "Choose which profile to add."),
    };
    let pid = sid(&p);
    if !(all || (a.device.is_some() && may_use(acc, a, &pid))) {
        return refuse(403, "Only a device that already has this profile, or the server's owner, can add it.");
    }
    let qdev = st().reqs.get(&rid).map(|q| q.device.clone()).unwrap_or_default();
    let dev = match acc.all_devices().into_iter().find(|d| d.id == qdev) {
        Some(d) => d,
        None => {
            if let Some(q) = st().reqs.get_mut(&rid) {
                q.status = "expired";
            }
            return refuse(404, "That device has been signed out.");
        }
    };
    grant(acc, &dev, &pid);
    let name = {
        let mut s = st();
        match s.reqs.get_mut(&rid) {
            Some(q) => {
                q.status = "approved";
                q.profile = Some(pid.clone());
                q.device_name.clone()
            }
            None => dev.name.clone(),
        }
    };
    Ok(json!({"ok": true, "device": {"id": dev.id, "name": name}, "profile": public_profile(&p)}))
}

fn deny(a: &Auth, body: &Value) -> R {
    let all = sees_all(a);
    let uid = a.uid().unwrap_or("").to_string();
    let mut s = st();
    s.prune();
    let q = match body.get("id").and_then(|v| v.as_str()).and_then(|r| s.reqs.get_mut(r)) {
        Some(q) if q.status == "pending" => q,
        _ => return refuse(404, "That request has expired."),
    };
    let mine = a.device.as_ref().map(|d| d.id == q.device).unwrap_or(false);
    if !(mine || all || q.user == uid) {
        return refuse(403, "Not yours to refuse.");
    }
    q.status = "denied";
    Ok(json!({"ok": true}))
}

// ---------------------------------------------------------------- devices (admin view)
fn devices_view(acc: &Accounts) -> R {
    let devs = acc.all_devices();
    let names: Map<String, Value> = acc.users_brief().iter().map(|u| (py_str(u.get("id")), u.get("name").cloned().unwrap_or(Value::Null))).collect();
    let known: Vec<String> = crate::state::load_profiles(&data_dir()).iter().map(sid).collect();
    migrate(acc);
    let mut s = st();
    let stale: Vec<String> = s.devices().keys().filter(|k| !devs.iter().any(|d| &d.id == *k)).cloned().collect();
    for k in &stale {
        s.devices().remove(k);
    }
    if !stale.is_empty() {
        s.save();
    }
    let mut out = vec![];
    for x in &devs {
        let (mode, pids) = s.entry(x);
        let pids: Vec<String> = pids.into_iter().filter(|p| known.contains(p)).collect();
        let listed = mode == "listed";
        out.push(json!({"id": x.id, "name": x.name, "platform": x.platform, "userId": x.user_id,
                        "userName": names.get(&x.user_id).cloned().unwrap_or(Value::Null), "mode": mode,
                        "profiles": if listed { pids.clone() } else { vec![] }, "extra": if listed { vec![] } else { pids }}));
    }
    let nd = s.d()["settings"]["newDevices"].clone();
    Ok(json!({"devices": out, "newDevices": nd}))
}

fn set_settings(acc: &Accounts, body: &Value) -> R {
    let v = match body.get("newDevices").and_then(|v| v.as_str()) {
        Some(v @ ("all" | "ask")) => v.to_string(),
        _ => return refuse(400, "newDevices must be all or ask"),
    };
    migrate(acc);
    let devs = acc.all_devices();
    let mut s = st();
    if s.d()["settings"]["newDevices"].as_str() != Some(v.as_str()) {
        for x in &devs {
            if !s.devices().contains_key(&x.id) {
                let (mode, pids) = s.entry(x);
                s.devices().insert(x.id.clone(), json!({"mode": mode, "profiles": pids}));
            }
        }
    }
    let d = s.d();
    d["settings"]["newDevices"] = json!(v);
    d["settings"]["explicit"] = json!(true);
    s.save();
    Ok(json!({"ok": true, "newDevices": v}))
}

// ---------------------------------------------------------------- roaming: export / import
pub fn is_portable(k: Option<&Value>) -> bool {
    k.and_then(|v| v.as_str()).map(|k| PORTABLE.iter().any(|p| k.starts_with(p))).unwrap_or(false)
}

fn b64(data: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(data.len().div_ceil(3) * 4);
    for c in data.chunks(3) {
        let n = (c[0] as u32) << 16 | (*c.get(1).unwrap_or(&0) as u32) << 8 | *c.get(2).unwrap_or(&0) as u32;
        out.push(T[(n >> 18) as usize & 63] as char);
        out.push(T[(n >> 12) as usize & 63] as char);
        out.push(if c.len() > 1 { T[(n >> 6) as usize & 63] as char } else { '=' });
        out.push(if c.len() > 2 { T[n as usize & 63] as char } else { '=' });
    }
    out
}

fn sign(bundle: &Value) -> String {
    let mut body = bundle.clone();
    if let Some(o) = body.as_object_mut() {
        o.remove("sig");
    }
    let mut raw = String::new();
    crate::sync::py_dumps_sorted(&body, &mut raw);
    let key = st().secret();
    hex(&crate::linkpake::hmac_sha256(&key, raw.as_bytes()))
}

fn server_ref(acc: &Accounts) -> (String, String) {
    let info = acc.server_info();
    (py_str(info.get("id")), py_str(info.get("name")))
}

fn export_bundle(acc: &Accounts, a: &Auth, pid: &str) -> R {
    let p = match visible(acc, a).into_iter().find(|x| sid(x) == pid) {
        Some(p) => p,
        None => return refuse(403, "Unknown profile"),
    };
    let int = |k: &str| p.get(k).and_then(|v| v.as_i64().or_else(|| v.as_f64().map(|f| f as i64))).unwrap_or(0);
    let (sid_, sname) = server_ref(acc);
    let mut bundle = json!({"v": 1, "kind": "nimbus-profile", "uuid": p["uuid"], "name": py_str(p.get("name").filter(|v| truthy(Some(v)))),
                            "color": int("color"), "face": int("face"), "kids": truthy(p.get("kids")),
                            "exported": (now() * 1000.0) as i64, "source": {"id": sid_, "name": sname}});
    let r = py_str(p.get("avatar").filter(|v| truthy(Some(v))));
    let dir = data_dir();
    if let Some(name) = r.strip_prefix("up:") {
        if let Some(f) = crate::avatars::file_for(&dir, name) {
            if let Ok(data) = std::fs::read(&f) {
                let ext = f.extension().and_then(|e| e.to_str()).unwrap_or("");
                let ty = match ext {
                    "png" => "image/png",
                    "jpg" => "image/jpeg",
                    "webp" => "image/webp",
                    _ => "",
                };
                bundle["avatar"] = json!({"data": b64(&data), "type": ty});
            }
        }
    } else if !r.is_empty() {
        bundle["avatar"] = json!({ "ref": r });
    }
    let mut portable = vec![];
    let mut since = String::new();
    for _ in 0..100 {
        let page = match crate::sync::sync_pull(&dir, pid, &since, 2000) {
            Ok(p) => p,
            Err(_) => break,
        };
        for c in page.get("changes").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
            if is_portable(c.get("k")) && !truthy(c.get("del")) && c.get("v").is_some() {
                portable.push(json!({"k": c["k"], "v": c["v"], "t": c.get("t").filter(|t| truthy(Some(t))).cloned().unwrap_or(json!(0))}));
            }
        }
        since = py_str(page.get("cursor").filter(|v| truthy(Some(v))));
        if !truthy(page.get("more")) {
            break;
        }
    }
    portable.truncate(MAX_PORTABLE);
    bundle["portable"] = json!(portable);
    bundle["sig"] = json!(sign(&bundle));
    Ok(json!({ "bundle": bundle }))
}

struct Clean {
    uuid: String,
    name: String,
    color: i64,
    face: i64,
    kids: bool,
    avatar: Option<Value>,
    portable: Vec<Value>,
}

fn clean_name(v: Option<&Value>) -> String {
    let s = match v {
        None | Some(Value::Null) => String::new(),
        Some(x) => py_str(Some(x)),
    };
    let s: String = s.chars().filter(|c| !((*c as u32) < 0x20 || *c == '<' || *c == '>')).collect();
    truncate_chars(s.trim(), 20)
}

fn clean_bundle(b: &Value) -> Result<Clean, (u16, String)> {
    if !b.is_object() || b.get("kind").and_then(|v| v.as_str()) != Some("nimbus-profile") {
        return refuse(400, "That isn't a Nimbus profile.");
    }
    if b.get("v") != Some(&json!(1)) {
        return refuse(400, "This profile was made by a newer Nimbus. Update this server first.");
    }
    let uuid = py_str(b.get("uuid").filter(|v| truthy(Some(v))));
    if !is_uuid(&uuid) {
        return refuse(400, "That profile is damaged (no id).");
    }
    let name = clean_name(b.get("name"));
    if name.is_empty() {
        return refuse(400, "That profile has no name.");
    }
    let num = |k: &str| -> Option<i64> {
        match b.get(k) {
            None | Some(Value::Null) => Some(0),
            Some(Value::Bool(x)) => Some(*x as i64),
            Some(Value::Number(n)) => n.as_i64().or_else(|| n.as_f64().map(|f| f as i64)),
            Some(Value::String(s)) if s.is_empty() => Some(0),
            Some(Value::String(s)) => s.trim().parse().ok(),
            _ => None,
        }
    };
    let (color, face) = match (num("color"), num("face")) {
        (Some(c), Some(f)) => (c.rem_euclid(AVATAR_COLORS), f.rem_euclid(AVATAR_FACES)),
        _ => (0, 0),
    };
    let items = match b.get("portable") {
        None | Some(Value::Null) => vec![],
        Some(Value::Array(l)) if l.len() <= MAX_PORTABLE => l.clone(),
        _ => return refuse(400, "That profile holds too much to bring over in one go."),
    };
    let mut out = vec![];
    for c in items {
        if !c.is_object() || !is_portable(c.get("k")) || c.get("v").is_none() {
            continue;
        }
        let t = match c.get("t") {
            Some(Value::Number(n)) if n.as_f64().map(|f| f >= 0.0).unwrap_or(false) => n.as_i64().unwrap_or_else(|| n.as_f64().unwrap_or(0.0) as i64),
            _ => 0,
        };
        out.push(json!({"k": c["k"], "v": c["v"], "t": t}));
    }
    out.sort_by_key(|c| if c["k"].as_str().unwrap_or("").starts_with("list/") { 0 } else { 1 });
    Ok(Clean { uuid, name, color, face, kids: truthy(b.get("kids")), avatar: b.get("avatar").cloned(), portable: out })
}

fn avatar_ref(dir: &Path, av: Option<&Value>) -> Result<String, String> {
    let av = match av {
        Some(Value::Object(m)) => m,
        _ => return Ok(String::new()),
    };
    if let Some(Value::String(d)) = av.get("data") {
        let data = crate::avatars::decode_body(&json!({ "data": d }))?;
        return crate::avatars::store(dir, &data);
    }
    if let Some(Value::String(r)) = av.get("ref") {
        if r.starts_with("lib:") {
            return crate::avatars::clean_ref(Some(&json!(r)), "");
        }
    }
    Ok(String::new())
}

fn new_profile_id(everyone: &[Value]) -> String {
    let ms = format!("{}", (now() * 1000.0) as i64);
    let mut pid = format!("p{}", &ms[ms.len().saturating_sub(9)..]);
    while everyone.iter().any(|p| sid(p) == pid) {
        let n: i64 = pid[1..].parse().unwrap_or(0) + 1;
        let s = n.to_string();
        pid = format!("p{}", &s[s.len().saturating_sub(9)..]);
    }
    pid
}

fn import_bundle(acc: &Accounts, a: &Auth, body: &Value) -> R {
    let uid = match a.uid() {
        Some(u) => u.to_string(),
        None => return refuse(401, "Sign in first."),
    };
    let raw = body.get("bundle").cloned().unwrap_or(Value::Null);
    let b = clean_bundle(&raw)?;
    let (me, _) = server_ref(acc);
    let src_id = raw.get("source").filter(|v| v.is_object()).and_then(|s| s.get("id")).cloned();
    if !me.is_empty() && src_id == Some(json!(me)) && !ct_eq(&py_str(raw.get("sig").filter(|v| truthy(Some(v)))), &sign(&raw)) {
        return refuse(400, "That profile was changed on the way. Export it again.");
    }
    let dir = data_dir();
    let into = body.get("into").filter(|v| !v.is_null()).cloned();
    let r = avatar_ref(&dir, b.avatar.as_ref()).map_err(|e| (400u16, e))?;
    let mut created = false;
    let result = {
        let _l = crate::state::lock();
        let mut everyone = crate::state::load_profiles(&dir);
        let mine: Vec<usize> = (0..everyone.len()).filter(|&i| owner_of(&everyone[i]) == Some(uid.as_str())).collect();
        let mut target: Option<usize> = None;
        if let Some(into) = &into {
            target = mine.iter().copied().find(|&i| everyone[i].get("id") == Some(into));
            if target.is_none() {
                return refuse(403, "Unknown profile");
            }
        }
        if target.is_none() {
            target = mine.iter().copied().find(|&i| everyone[i].get("uuid").and_then(|v| v.as_str()) == Some(b.uuid.as_str()));
        }
        match target {
            None => {
                let cap = crate::accounts::MAX_PROFILES_PER_ACCOUNT;
                if mine.len() >= cap {
                    return refuse(400, &format!("You can have up to {} profiles", cap));
                }
                let taken = everyone.iter().any(|p| p.get("uuid").and_then(|v| v.as_str()) == Some(b.uuid.as_str()));
                let pid = new_profile_id(&everyone);
                let mut t = json!({"id": pid, "name": b.name, "color": b.color, "face": b.face, "kids": b.kids, "owner": uid,
                                   "uuid": if taken { token_hex(16) } else { b.uuid.clone() }});
                if !r.is_empty() {
                    t["avatar"] = json!(r);
                }
                everyone.push(t.clone());
                created = true;
                crate::state::save_profiles(&dir, &everyone);
                t
            }
            Some(i) => {
                if b.kids && !truthy(everyone[i].get("kids")) {
                    everyone[i]["kids"] = json!(true); // bringing a kids profile never loosens it
                    crate::state::save_profiles(&dir, &everyone);
                }
                everyone[i].clone()
            }
        }
    };
    let rpid = sid(&result);
    if created {
        if let Some(dev) = &a.device {
            let (mode, _) = st().entry(dev);
            if mode == "listed" {
                grant(acc, dev, &rpid);
            }
        }
    }
    let (mut applied, mut superseded, mut rejected) = (0i64, 0usize, 0usize);
    if !b.portable.is_empty() {
        let tag = &hex(&Sha256::digest(format!("{}:{}", b.uuid, me).as_bytes()))[..10];
        for chunk in b.portable.chunks(2000) {
            let items: Vec<Value> = chunk
                .iter()
                .map(|c| {
                    let k = c["k"].as_str().unwrap_or("");
                    let cid = format!("imp-{}", &hex(&Sha256::digest(format!("{}|{}|{}", tag, k, c["t"]).as_bytes()))[..24]);
                    json!({"id": cid, "k": c["k"], "v": c["v"], "t": c["t"]})
                })
                .collect();
            let out = crate::sync::sync_push(&dir, &rpid, &json!({"device": "import", "changes": items})).map_err(|e| (400u16, e))?;
            applied += out.get("applied").and_then(|v| v.as_i64()).unwrap_or(0);
            superseded += out.get("superseded").and_then(|v| v.as_array()).map(|l| l.len()).unwrap_or(0);
            rejected += out.get("rejected").and_then(|v| v.as_array()).map(|l| l.len()).unwrap_or(0);
        }
    }
    Ok(json!({"ok": true, "profile": public_profile(&result), "created": created,
              "merged": {"applied": applied, "superseded": superseded, "rejected": rejected}}))
}

fn find(acc: &Accounts, a: &Auth, uuid: &str) -> R {
    if !is_uuid(uuid) {
        return refuse(400, "Send the profile's uuid.");
    }
    let ps = crate::state::ensure_uuids(&data_dir());
    let mine_all = usable(acc, a, &ps);
    let p = ps.iter().find(|x| x.get("uuid").and_then(|v| v.as_str()) == Some(uuid));
    let here = mine_all.iter().any(|x| x.get("uuid").and_then(|v| v.as_str()) == Some(uuid));
    Ok(json!({"known": p.is_some(), "here": here, "mine": p.map(|p| a.uid().is_some() && owner_of(p) == a.uid()).unwrap_or(false),
              "canRequest": p.is_some() && !here && a.device.is_some(), "count": mine_all.len()}))
}

// ---------------------------------------------------------------- HTTP
fn handles(path: &str) -> bool {
    path.starts_with("/api/handoff/") || matches!(path, "/api/profiles/export" | "/api/profiles/import" | "/api/profiles/find")
}

fn body(c: &Ctx, limit: usize) -> Result<Value, (u16, String)> {
    if c.req.body.len() > limit {
        return refuse(413, "Too much data.");
    }
    if c.req.body.is_empty() {
        return Ok(json!({}));
    }
    match serde_json::from_slice::<Value>(&c.req.body) {
        Ok(v @ Value::Object(_)) => Ok(v),
        Ok(_) => refuse(400, "Expected a JSON object."),
        Err(_) => refuse(400, "Expected JSON."),
    }
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if !handles(c.path) {
        return None;
    }
    Some(match answer(c) {
        Ok(v) => Resp::json(&v, 200),
        Err((code, msg)) => Resp::error(code, &msg),
    })
}

fn answer(c: &Ctx) -> R {
    let (acc, a, path, m) = (&c.app.accounts, c.a, c.path, c.method);
    ensure(acc);
    if !a.active {
        return refuse(409, "Set up an account on this server first.");
    }
    if a.user.is_none() {
        return refuse(401, "Sign in first.");
    }
    let put = c.req.method == "PUT";
    match (path, m) {
        ("/api/profiles/export", "GET") => export_bundle(acc, a, &c.q("p")),
        ("/api/profiles/import", "POST") => import_bundle(acc, a, &body(c, MAX_BUNDLE_BYTES)?),
        ("/api/profiles/find", "GET") => find(acc, a, &c.q("uuid")),
        ("/api/handoff/me", "GET") => {
            let mode = a.device.as_ref().map(|d| {
                migrate(acc);
                st().entry(d).0
            });
            let profiles: Vec<Value> = visible(acc, a).iter().map(public_profile).collect();
            Ok(json!({"device": a.device.as_ref().map(|d| json!({"id": d.id, "mode": mode})), "profiles": profiles,
                      "canApprove": true, "canManage": may_manage(a)}))
        }
        ("/api/handoff/request", "POST") => req_start(a, &body(c, 2048)?),
        ("/api/handoff/request", "GET") => req_status(acc, a, &c.q("id")),
        ("/api/handoff/pending", "GET") => pending(acc, a),
        ("/api/handoff/approve", "POST") => approve(acc, a, &body(c, 2048)?),
        ("/api/handoff/deny", "POST") => deny(a, &body(c, 2048)?),
        ("/api/handoff/devices", "GET") => {
            if !may_manage(a) {
                return refuse(403, "Only the owner or an admin can see every device's profiles.");
            }
            devices_view(acc)
        }
        ("/api/handoff/settings", "POST") => {
            if !may_manage(a) {
                return refuse(403, "Only the owner or an admin can change this.");
            }
            set_settings(acc, &body(c, 2048)?)
        }
        (p, _) if p.starts_with("/api/handoff/devices/") && (m == "POST" || put) => {
            if !may_manage(a) {
                return refuse(403, "Only the owner or an admin can choose a device's profiles.");
            }
            let b = body(c, 8192)?;
            let id = p.rsplit('/').next().unwrap_or("");
            let mut e = set_device(acc, id, b.get("mode"), b.get("profiles")).map_err(|e| (400u16, e))?;
            e["id"] = json!(id);
            e["ok"] = json!(true);
            Ok(e)
        }
        _ => refuse(404, "Unknown endpoint"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_matches_python() {
        assert_eq!(b64(b""), "");
        assert_eq!(b64(b"f"), "Zg==");
        assert_eq!(b64(b"fo"), "Zm8=");
        assert_eq!(b64(b"foo"), "Zm9v");
        assert_eq!(b64(&[0xff, 0xfe, 0x00, 0x01]), "//4AAQ==");
    }

    #[test]
    fn portable_keys() {
        assert!(is_portable(Some(&json!("rating/x"))));
        assert!(is_portable(Some(&json!("list/a"))));
        assert!(!is_portable(Some(&json!("pos/x"))));
        assert!(!is_portable(None));
    }

    #[test]
    fn ids() {
        assert!(is_pid("p123"));
        assert!(!is_pid("p"));
        assert!(!is_pid("x12"));
        assert!(is_uuid(&"a".repeat(32)));
        assert!(!is_uuid(&"A".repeat(32)));
    }
}
