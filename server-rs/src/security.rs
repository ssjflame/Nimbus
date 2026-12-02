//! Account security on top of accounts.rs, ported from server/security.py: two-factor sign-in (TOTP, RFC 6238),
//! one-time recovery codes, "new device signed in" notices, and where each session last connected from.
//!
//! Two-factor is asked for when signing in with a password, never for a device that is already paired (its token
//! is the second factor). The owner can also require it for anyone signing in from the internet.
//! Storage: DATA/security.json (0600), the same file and shape as the Python server.
use crate::accounts::{Accounts, Auth, AuthError};
use crate::http::{Req, Resp};
use crate::util::{hex, now, now_i, py_str, random_bytes, token_hex, truthy};
use serde_json::{json, Map, Value};
use sha1::{Digest as _, Sha1};
use sha2::Sha256;
use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard, OnceLock};

const STEP: i64 = 30;
const DIGITS: usize = 6;
const WINDOW: i64 = 1;
const PENDING_TTL: i64 = 900;
const RECOVERY_CODES: usize = 10;
const NOTICE_KEEP: i64 = 30 * 86400;
const NOTICE_MAX: usize = 40;
const SEEN_WRITE_EVERY: f64 = 300.0;

struct Store {
    file: PathBuf,
    issuer: String,
    cache: Option<Value>,
    dirty_at: f64,
}

static STORE: OnceLock<Mutex<Store>> = OnceLock::new();

pub fn init(data_dir: &std::path::Path, brand: &str) {
    let _ = STORE.set(Mutex::new(Store { file: data_dir.join("security.json"), issuer: brand.to_string(), cache: None, dirty_at: 0.0 }));
}

fn lock() -> Option<MutexGuard<'static, Store>> {
    STORE.get().map(|m| m.lock().unwrap_or_else(|e| e.into_inner()))
}

/// After a backup was restored: read security.json again.
pub fn reload() {
    if let Some(mut s) = lock() {
        s.cache = None;
    }
}

fn blank() -> Value {
    json!({"v": 1, "policy": {"requireInternet2fa": false}, "totp": {}, "notices": {}, "seen": {}})
}

fn load(s: &mut Store) -> &mut Value {
    if s.cache.is_none() {
        let mut d = std::fs::read(&s.file).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).filter(|v| v.is_object()).unwrap_or_else(blank);
        for k in ["policy", "totp", "notices", "seen"] {
            if !d[k].is_object() {
                d[k] = blank()[k].clone();
            }
        }
        if !d["v"].is_number() {
            d["v"] = json!(1);
        }
        s.cache = Some(d);
    }
    s.cache.as_mut().expect("cache")
}

fn save(s: &mut Store) {
    let text = match &s.cache {
        Some(c) => serde_json::to_string(c).unwrap_or_else(|_| "{}".into()),
        None => return,
    };
    if let Some(p) = s.file.parent() {
        let _ = std::fs::create_dir_all(p);
    }
    let tmp = s.file.with_file_name("security.json.tmp");
    if std::fs::write(&tmp, text).is_ok() {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600));
        }
        let _ = std::fs::rename(&tmp, &s.file);
    }
    s.dirty_at = now();
}

// ---------------------------------------------------------------- TOTP (RFC 6238 / RFC 4226)

fn hmac_sha1(key: &[u8], msg: &[u8]) -> [u8; 20] {
    let mut k = [0u8; 64];
    if key.len() > 64 {
        k[..20].copy_from_slice(&Sha1::digest(key));
    } else {
        k[..key.len()].copy_from_slice(key);
    }
    let mut inner = Sha1::new();
    inner.update(k.iter().map(|b| b ^ 0x36).collect::<Vec<u8>>());
    inner.update(msg);
    let mut outer = Sha1::new();
    outer.update(k.iter().map(|b| b ^ 0x5c).collect::<Vec<u8>>());
    outer.update(inner.finalize());
    let mut out = [0u8; 20];
    out.copy_from_slice(&outer.finalize());
    out
}

pub fn hotp(key: &[u8], counter: u64) -> String {
    let mac = hmac_sha1(key, &counter.to_be_bytes());
    let o = (mac[19] & 0x0f) as usize;
    let n = u32::from_be_bytes([mac[o], mac[o + 1], mac[o + 2], mac[o + 3]]) & 0x7fff_ffff;
    format!("{:0width$}", n % 10u32.pow(DIGITS as u32), width = DIGITS)
}

const B32: &[u8; 32] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

fn b32_encode(data: &[u8]) -> String {
    let mut out = String::new();
    let (mut buf, mut bits) = (0u32, 0u32);
    for &b in data {
        buf = (buf << 8) | b as u32;
        bits += 8;
        while bits >= 5 {
            bits -= 5;
            out.push(B32[((buf >> bits) & 31) as usize] as char);
        }
    }
    if bits > 0 {
        out.push(B32[((buf << (5 - bits)) & 31) as usize] as char);
    }
    out
}

fn b32_decode(s: &str) -> Option<Vec<u8>> {
    let mut out = vec![];
    let (mut buf, mut bits) = (0u32, 0u32);
    for c in s.chars().filter(|c| !c.is_whitespace() && *c != '-' && *c != '=') {
        let v = B32.iter().position(|&x| x as char == c.to_ascii_uppercase())? as u32;
        buf = (buf << 5) | v;
        bits += 5;
        if bits >= 8 {
            bits -= 8;
            out.push(((buf >> bits) & 0xff) as u8);
        }
    }
    if out.is_empty() {
        None
    } else {
        Some(out)
    }
}

fn new_secret() -> String {
    b32_encode(&random_bytes(20))
}

fn quote_all(s: &str) -> String {
    let mut o = String::new();
    for &c in s.as_bytes() {
        if c.is_ascii_alphanumeric() || matches!(c, b'_' | b'.' | b'-' | b'~') {
            o.push(c as char);
        } else {
            o.push_str(&format!("%{:02X}", c));
        }
    }
    o
}

fn otpauth_uri(issuer: &str, secret: &str, account: &str) -> String {
    let plus = |s: &str| quote_all(s).replace("%20", "+");
    format!(
        "otpauth://totp/{}?secret={}&issuer={}&algorithm=SHA1&digits={}&period={}",
        quote_all(&format!("{}:{}", issuer, account)),
        plus(secret),
        plus(issuer),
        DIGITS,
        STEP
    )
}

/// The time step this code is valid for (None if wrong). Steps <= `after` were already used: no replays.
fn match_step(secret: &str, code: &str, after: Option<i64>) -> Option<i64> {
    let code: String = code.chars().filter(|c| c.is_ascii_digit()).collect();
    if code.len() != DIGITS {
        return None;
    }
    let key = b32_decode(secret)?;
    let cur = now_i().div_euclid(STEP);
    let mut hit = None;
    for step in (cur - WINDOW)..=(cur + WINDOW) {
        if step >= 0 && crate::util::ct_eq(&hotp(&key, step as u64), &code) && after.map(|a| step > a).unwrap_or(true) {
            hit = Some(step);
        }
    }
    hit
}

fn norm_recovery(code: &str) -> String {
    code.to_lowercase().chars().filter(|c| c.is_ascii_lowercase() || c.is_ascii_digit()).collect()
}

fn recovery_hash(code: &str) -> String {
    hex(&Sha256::digest(format!("nimbus-recovery:{}", norm_recovery(code)).as_bytes()))
}

fn new_recovery() -> (Vec<String>, Vec<String>) {
    const ALPHABET: &[u8] = b"abcdefghjkmnpqrstuvwxyz23456789"; // no 0/o/1/l/i
    let (mut plain, mut hashes) = (vec![], vec![]);
    for _ in 0..RECOVERY_CODES {
        let mut raw = String::new();
        while raw.len() < 10 {
            for b in random_bytes(16) {
                let i = (b & 31) as usize;
                if i < ALPHABET.len() && raw.len() < 10 {
                    raw.push(ALPHABET[i] as char);
                }
            }
        }
        hashes.push(recovery_hash(&raw));
        plain.push(format!("{}-{}", &raw[..5], &raw[5..]));
    }
    (plain, hashes)
}

// ---------------------------------------------------------------- where a request comes from

/// local (this computer) | lan | tailscale | internet - by remote.rs's rules, the same ones the sign-in gate uses.
/// Requests that came through iroh carry a marker address (main.rs P2P_PEER) and always count as the internet.
pub fn via_of(ip: &str) -> &'static str {
    if ip == "192.0.2.1" {
        return "internet";
    }
    match crate::remote::classify(ip) {
        "loopback" => "local",
        "private" => "lan",
        "tailscale" => "tailscale",
        _ => "internet",
    }
}

// ---------------------------------------------------------------- hooks called by accounts.rs

pub struct Refused {
    pub code: u16,
    pub msg: String,
    pub extra: Value,
    /// a wrong code: counts toward the sign-in rate limit
    pub count: bool,
}

/// After the password checked out: is a code needed, and is the one given right?
pub fn second_factor(ip: &str, uid: &str, body: &Map<String, Value>) -> Result<(), Refused> {
    let mut s = match lock() {
        Some(s) => s,
        None => return Ok(()),
    };
    let d = load(&mut s);
    let enabled = truthy(d["totp"][uid].get("enabled"));
    let need_internet = truthy(d["policy"].get("requireInternet2fa"));
    if !enabled {
        if need_internet && via_of(ip) == "internet" {
            return Err(Refused {
                code: 403,
                msg: "This server needs two-factor sign-in from outside the home network. Turn it on in Settings > Account on a device at home, or pair this device with a code instead.".into(),
                extra: json!({"twoFactor": "setup-required"}),
                count: false,
            });
        }
        return Ok(());
    }
    let code = if truthy(body.get("code")) { py_str(body.get("code")) } else { String::new() };
    let recovery = if truthy(body.get("recovery")) { py_str(body.get("recovery")) } else { String::new() };
    if code.is_empty() && recovery.is_empty() {
        return Err(Refused { code: 401, msg: "Enter the 6-digit code from your authenticator app.".into(), extra: json!({"twoFactor": "required"}), count: false });
    }
    let mut ok = false;
    if !code.is_empty() {
        let secret = py_str(d["totp"][uid].get("secret"));
        let after = d["totp"][uid].get("lastStep").and_then(|v| v.as_i64());
        if let Some(step) = match_step(&secret, &code, after) {
            d["totp"][uid]["lastStep"] = json!(step);
            ok = true;
        }
    } else {
        let h = recovery_hash(&recovery);
        let all: Vec<Value> = d["totp"][uid]["recovery"].as_array().cloned().unwrap_or_default();
        let left: Vec<Value> = all.iter().filter(|x| !crate::util::ct_eq(x.as_str().unwrap_or(""), &h)).cloned().collect();
        if left.len() != all.len() {
            d["totp"][uid]["recovery"] = Value::Array(left); // single use
            ok = true;
        }
    }
    if ok {
        save(&mut s);
        return Ok(());
    }
    Err(Refused {
        code: 401,
        msg: if !code.is_empty() { "That code isn't right. Check your authenticator app and try again." } else { "That recovery code isn't valid (each one works once)." }.into(),
        extra: json!({"twoFactor": "required"}),
        count: true,
    })
}

/// A device token was just created (password sign-in, pairing code, invite). Remember it for the notices.
pub fn on_new_device(ip: &str, uid: &str, dev_id: &str, name: &str, platform: &str, how: &str) {
    let mut s = match lock() {
        Some(s) => s,
        None => return,
    };
    let via = via_of(ip);
    let t = now_i();
    let d = load(&mut s);
    d["seen"][dev_id] = json!({"ip": ip, "via": via, "t": t});
    let old: Vec<Value> = d["notices"][uid].as_array().cloned().unwrap_or_default();
    let first = old.is_empty() && platform == "server";
    let mut lst: Vec<Value> = old.into_iter().filter(|n| t - n["t"].as_i64().unwrap_or(0) < NOTICE_KEEP).collect();
    if !first {
        lst.push(json!({"id": token_hex(6), "t": t, "device": dev_id, "name": name, "platform": platform, "ip": ip, "via": via, "how": how, "seen": [dev_id]}));
    }
    if lst.len() > NOTICE_MAX {
        lst.drain(..lst.len() - NOTICE_MAX);
    }
    d["notices"][uid] = Value::Array(lst);
    save(&mut s);
}

/// A paired device made a request: note where from (memory; written to disk at most every few minutes).
pub fn on_seen(ip: &str, dev_id: &str) {
    let mut s = match lock() {
        Some(s) => s,
        None => return,
    };
    let via = via_of(ip);
    let dirty_at = s.dirty_at;
    let d = load(&mut s);
    let had = d["seen"][dev_id].is_object();
    if had && d["seen"][dev_id]["ip"] == ip && d["seen"][dev_id]["via"] == via {
        return;
    }
    d["seen"][dev_id] = json!({"ip": ip, "via": via, "t": now_i()});
    if now() - dirty_at > SEEN_WRITE_EVERY || !had {
        save(&mut s);
    }
}

/// lastIp / via for /api/devices.
pub fn device_extra(dev_id: &str) -> Option<(String, String)> {
    let mut s = lock()?;
    let d = load(&mut s);
    let e = d["seen"].get(dev_id)?;
    if !e.is_object() {
        return None;
    }
    Some((py_str(e.get("ip")), py_str(e.get("via"))))
}

// ---------------------------------------------------------------- routes (/api/auth/2fa*, /api/auth/notices*)

pub fn handles(path: &str) -> bool {
    path == "/api/auth/2fa" || path.starts_with("/api/auth/2fa/") || path == "/api/auth/notices" || path.starts_with("/api/auth/notices/")
}

fn refuse<T>(code: u16, msg: &str) -> Result<T, AuthError> {
    Err(AuthError { code, msg: msg.to_string(), retry: None, extra: None })
}

fn status(a: &Auth) -> Value {
    let uid = a.uid().unwrap_or("").to_string();
    let owner = a.user.as_ref().map(|u| matches!(u.role.as_str(), "owner" | "admin" | "coowner")).unwrap_or(false);
    let mut s = match lock() {
        Some(s) => s,
        None => return json!({"enabled": false, "since": null, "recoveryLeft": 0, "requireInternet": false, "canRequire": owner}),
    };
    let d = load(&mut s);
    let rec = &d["totp"][uid.as_str()];
    let enabled = truthy(rec.get("enabled"));
    json!({"enabled": enabled, "since": rec.get("since").cloned().unwrap_or(Value::Null),
           "recoveryLeft": if enabled { rec["recovery"].as_array().map(|a| a.len()).unwrap_or(0) } else { 0 },
           "requireInternet": truthy(d["policy"].get("requireInternet2fa")), "canRequire": owner})
}

fn with_codes(a: &Auth, plain: Vec<String>) -> Value {
    let mut st = status(a);
    st["recoveryCodes"] = json!(plain);
    st
}

pub fn route(acc: &Accounts, req: &Req, a: &Auth) -> Result<Resp, AuthError> {
    let m = if req.method == "HEAD" { "GET" } else { req.method.as_str() };
    let path = req.path.as_str();
    let ip = req.peer.as_str();
    let body = if m != "GET" { crate::accounts::body(req)? } else { Map::new() };
    let send = |v: Value| Ok(Resp::json(&v, 200));
    if m == "GET" && path == "/api/auth/notices" && (!a.active || a.user.is_none()) {
        return send(json!({"notices": [], "unseen": 0}));
    }
    let user = acc.need_user(a)?.clone();
    let uid = user.id.as_str();
    let need_password = |body: &Map<String, Value>| -> Result<(), AuthError> {
        acc.guard(ip, Some(&user.name))?;
        if !crate::accounts::verify_pw(body.get("password"), user.pw.as_ref()) {
            acc.fail("ip", ip);
            acc.fail("user", &crate::accounts::name_key(&user.name));
            return refuse(403, "Your password is wrong.");
        }
        Ok(())
    };

    if path == "/api/auth/2fa" && m == "GET" {
        return send(status(a));
    }
    if path == "/api/auth/2fa/begin" && m == "POST" {
        need_password(&body)?;
        let secret = new_secret();
        let issuer;
        {
            let mut s = lock().ok_or(AuthError { code: 500, msg: "Not ready".into(), retry: None, extra: None })?;
            issuer = s.issuer.clone();
            let d = load(&mut s);
            if truthy(d["totp"][uid].get("enabled")) {
                return refuse(409, "Two-factor sign-in is already on. Turn it off first to start again.");
            }
            if !d["totp"][uid].is_object() {
                d["totp"][uid] = json!({});
            }
            d["totp"][uid]["pending"] = json!({"secret": secret, "t": now_i()});
            save(&mut s);
        }
        let uri = otpauth_uri(&issuer, &secret, &user.name);
        let pretty: Vec<String> = secret.as_bytes().chunks(4).map(|c| String::from_utf8_lossy(c).into_owned()).collect();
        return send(json!({"secret": secret, "secretPretty": pretty.join(" "), "uri": uri, "qrSvg": crate::qr::svg(&uri).unwrap_or_default()}));
    }
    if path == "/api/auth/2fa/enable" && m == "POST" {
        acc.guard(ip, Some(&user.name))?;
        let plain;
        {
            let mut s = lock().ok_or(AuthError { code: 500, msg: "Not ready".into(), retry: None, extra: None })?;
            let d = load(&mut s);
            if truthy(d["totp"][uid].get("enabled")) {
                return refuse(409, "Two-factor sign-in is already on.");
            }
            let pend = d["totp"][uid]["pending"].clone();
            if !truthy(Some(&pend)) || now_i() - pend["t"].as_i64().unwrap_or(0) > PENDING_TTL {
                return refuse(409, "That setup timed out. Start again.");
            }
            let secret = py_str(pend.get("secret"));
            let code = if truthy(body.get("code")) { py_str(body.get("code")) } else { String::new() };
            match match_step(&secret, &code, None) {
                Some(step) => {
                    let (p, hashes) = new_recovery();
                    d["totp"][uid] = json!({"secret": secret, "enabled": true, "since": now_i(), "lastStep": step, "recovery": hashes});
                    save(&mut s);
                    plain = p;
                }
                None => {
                    drop(s);
                    acc.fail("ip", ip);
                    return refuse(400, "That code isn't right. Check the app shows this server, then try the next code.");
                }
            }
        }
        return send(with_codes(a, plain));
    }
    if path == "/api/auth/2fa/disable" && m == "POST" {
        need_password(&body)?;
        if let Some(mut s) = lock() {
            let d = load(&mut s);
            if let Some(o) = d["totp"].as_object_mut() {
                o.shift_remove(uid);
            }
            save(&mut s);
        }
        return send(status(a));
    }
    if path == "/api/auth/2fa/recovery" && m == "POST" {
        need_password(&body)?;
        let plain;
        {
            let mut s = lock().ok_or(AuthError { code: 500, msg: "Not ready".into(), retry: None, extra: None })?;
            let d = load(&mut s);
            if !truthy(d["totp"][uid].get("enabled")) {
                return refuse(409, "Turn two-factor sign-in on first.");
            }
            let (p, hashes) = new_recovery();
            d["totp"][uid]["recovery"] = json!(hashes);
            save(&mut s);
            plain = p;
        }
        return send(with_codes(a, plain));
    }
    if path == "/api/auth/2fa/policy" && m == "POST" {
        if !matches!(user.role.as_str(), "owner" | "admin" | "coowner") {
            return refuse(403, "Only the server's owner can change this.");
        }
        if let Some(mut s) = lock() {
            let d = load(&mut s);
            if body.contains_key("requireInternet") {
                d["policy"]["requireInternet2fa"] = json!(truthy(body.get("requireInternet")));
            }
            save(&mut s);
        }
        return send(status(a));
    }
    let me = a.device.as_ref().map(|d| d.id.clone()).unwrap_or_else(|| "local".to_string());
    if path == "/api/auth/notices" && m == "GET" {
        let t = now_i();
        let alive = acc.device_ids(uid);
        // only sign-ins after this device joined, never this device itself (same as security.py)
        let since = a.device.as_ref().and_then(|d| d.created).unwrap_or(0);
        let lst: Vec<Value> = match lock() {
            Some(mut s) => load(&mut s)["notices"][uid].as_array().cloned().unwrap_or_default(),
            None => vec![],
        };
        let lst: Vec<Value> = lst.into_iter().filter(|n| t - n["t"].as_i64().unwrap_or(0) < NOTICE_KEEP).collect();
        // kept in sign-in order: everything up to this device's own sign-in came before it joined
        let first = lst.iter().position(|n| py_str(n.get("device")) == me);
        let mut out: Vec<Value> = vec![];
        for (i, n) in lst.iter().enumerate().rev() {
            let before = match first { Some(f) => i <= f, None => n["t"].as_i64().unwrap_or(0) < since };
            let dev = py_str(n.get("device"));
            let active = alive.contains(&dev);
            let seen = n["seen"].as_array().map(|s| s.iter().any(|x| x.as_str() == Some(me.as_str()))).unwrap_or(false);
            out.push(json!({"id": n["id"], "t": n["t"], "device": dev, "name": py_str(n.get("name")), "platform": py_str(n.get("platform")),
                            "ip": py_str(n.get("ip")), "via": py_str(n.get("via")), "how": py_str(n.get("how")), "active": active,
                            "thisDevice": dev == me, "new": !seen && active && dev != me && !before}));
        }
        let unseen = out.iter().filter(|n| n["new"] == true).count();
        return send(json!({"notices": out, "unseen": unseen}));
    }
    if path == "/api/auth/notices/seen" && m == "POST" {
        let ids: Option<Vec<String>> = match body.get("ids") {
            None | Some(Value::Null) => None,
            Some(Value::Array(a)) => Some(a.iter().filter_map(|x| x.as_str().map(|s| s.to_string())).collect()),
            Some(_) => Some(vec![]),
        };
        if let Some(mut s) = lock() {
            let d = load(&mut s);
            if let Some(list) = d["notices"][uid].as_array_mut() {
                for n in list.iter_mut() {
                    let id = py_str(n.get("id"));
                    let wanted = ids.as_ref().map(|i| i.contains(&id)).unwrap_or(true);
                    let mut seen: Vec<Value> = n["seen"].as_array().cloned().unwrap_or_default();
                    if wanted && !seen.iter().any(|x| x.as_str() == Some(me.as_str())) {
                        seen.push(json!(me));
                        if seen.len() > 40 {
                            seen.drain(..seen.len() - 40);
                        }
                        n["seen"] = Value::Array(seen);
                    }
                }
            }
            save(&mut s);
        }
        return send(json!({"ok": true}));
    }
    refuse(404, "Unknown endpoint")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rfc4226_vectors() {
        let key = b"12345678901234567890";
        let want = ["755224", "287082", "359152", "969429", "338314", "254676", "287922", "162583", "399871", "520489"];
        for (i, w) in want.iter().enumerate() {
            assert_eq!(&hotp(key, i as u64), w);
        }
    }

    #[test]
    fn rfc6238_sha1_vectors() {
        // 8-digit values from the RFC, truncated to our 6 digits
        let key = b"12345678901234567890";
        assert_eq!(hotp(key, 59 / 30), "287082");
        assert_eq!(hotp(key, 1111111109 / 30), "081804");
        assert_eq!(hotp(key, 1234567890 / 30), "005924");
        assert_eq!(hotp(key, 20000000000 / 30), "353130");
    }

    #[test]
    fn base32_round_trip() {
        assert_eq!(b32_encode(b"12345678901234567890"), "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ");
        assert_eq!(b32_decode("gezd gnbv-gy3t qojq gezd gnbv gy3t qojq").unwrap(), b"12345678901234567890");
        assert!(b32_decode("!!!").is_none());
    }

    #[test]
    fn where_from() {
        assert_eq!(via_of("127.0.0.1"), "local");
        assert_eq!(via_of("192.168.1.20"), "lan");
        assert_eq!(via_of("100.101.102.103"), "tailscale");
        assert_eq!(via_of("192.0.2.1"), "internet");
        assert_eq!(via_of("8.8.8.8"), "internet");
    }

    #[test]
    fn recovery_codes() {
        let (plain, hashes) = new_recovery();
        assert_eq!(plain.len(), 10);
        assert!(plain.iter().all(|c| c.len() == 11 && c.as_bytes()[5] == b'-'));
        assert_eq!(recovery_hash(&plain[0].to_uppercase()), hashes[0]);
    }
}
