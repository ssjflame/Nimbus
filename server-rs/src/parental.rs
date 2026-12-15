//! Parental controls. Port of server/parental.py: the pure rules (rating ladder, decide(), JSON scrubber), the
//! small store in DATA_DIR/parental.json (same file, same shape), and the HTTP glue.
//!
//! For other modules:
//!   * every JSON answer is scrubbed automatically (features::after calls filter_json) - return titles as usual;
//!   * endpoints that address ONE title by id / file are refused centrally through the GATES table below - add
//!     your path there (or call `ref_allowed`) when you port a new by-id endpoint;
//!   * `layers_for(app, req, auth)` + `title_allowed` / `check_title` / `filter_titles` for anything custom.
#![allow(dead_code)]
use crate::accounts::Auth;
use crate::http::{Body, Req, Resp};
use crate::util::*;
use crate::App;
use regex::Regex;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard, OnceLock};

// ------------------------------------------------------------------ the ladder
pub const LADDER: [&str; 5] = ["U", "PG", "12", "15", "18"];
pub const KIDS_DEFAULT: &str = "PG";
const MAX_LIST: usize = 500;
const PIN_TRIES: usize = 5;
const PIN_WINDOW: f64 = 300.0;

fn rx(cell: &'static OnceLock<Regex>, pat: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pat).expect("regex"))
}

fn level_of(code: &str) -> Option<i32> {
    match code {
        "U" => Some(0),
        "PG" => Some(1),
        "12A" | "12" => Some(2),
        "15" => Some(3),
        "18" | "R18" => Some(4),
        _ => None,
    }
}

/// 0 (U) .. 4 (18) for a UK certificate as the rest of Nimbus normalises them; None when it isn't one.
pub fn level(cert: Option<&Value>) -> Option<i32> {
    match cert {
        None | Some(Value::Null) => None,
        Some(v) => level_of(&py_str(Some(v)).trim().to_uppercase().replace(' ', "")),
    }
}

/// A limit as stored: one of LADDER, or None for "no limit". 12A is the same step as 12.
pub fn clean_limit(value: Option<&Value>) -> Result<Option<String>, String> {
    match value {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::String(s)) if matches!(s.as_str(), "" | "none" | "None" | "off" | "all") => return Ok(None),
        _ => {}
    }
    let mut v = py_str(value).trim().to_uppercase().replace(' ', "");
    if v == "12A" {
        v = "12".into();
    }
    if v == "R18" {
        v = "18".into();
    }
    if !LADDER.contains(&v.as_str()) {
        return Err("Pick an age rating: U, PG, 12, 15 or 18".into());
    }
    Ok(Some(v))
}

/// Python's int(x) for the JSON values that can reach us.
fn py_int(v: Option<&Value>) -> Option<i64> {
    match v {
        Some(Value::Number(n)) => n.as_i64().or_else(|| n.as_f64().map(|f| f.trunc() as i64)),
        Some(Value::String(s)) => s.trim().parse::<i64>().ok(),
        Some(Value::Bool(b)) => Some(*b as i64),
        _ => None,
    }
}

/// Canonical key used by the allow / block lists.
pub fn title_key(kind: Option<&Value>, tmdb_id: Option<&Value>, lib_id: Option<&str>) -> Option<String> {
    let ks = py_str(kind);
    let k = if matches!(ks.as_str(), "show" | "tv" | "series") { "show" } else { "movie" };
    let skip = match tmdb_id {
        None | Some(Value::Null) => true,
        Some(Value::String(s)) => s.is_empty() || s == "0",
        Some(Value::Number(n)) => n.as_f64() == Some(0.0),
        Some(Value::Bool(b)) => !*b,
        _ => false,
    };
    if !skip {
        if let Some(n) = py_int(tmdb_id) {
            return Some(format!("{}:{}", k, n));
        }
    }
    match lib_id {
        Some(l) if !l.is_empty() => Some(format!("lib:{}", l)),
        _ => None,
    }
}

fn tmdb_ref(s: &str) -> Option<(String, String)> {
    static R: OnceLock<Regex> = OnceLock::new();
    rx(&R, r"^tmdb:(movie|show|tv):(\d+)$").captures(s).map(|c| (c[1].to_string(), c[2].to_string()))
}

/// Key of a title-shaped object ({"id", "type", "tmdbId"?}); None when it isn't one.
pub fn key_of(item: &Value) -> Option<String> {
    if !item.is_object() {
        return None;
    }
    let tid = item.get("id").and_then(|v| v.as_str());
    if let Some(t) = tid {
        if let Some((kind, num)) = tmdb_ref(t) {
            return title_key(Some(&json!(kind)), Some(&json!(num)), None);
        }
    }
    title_key(item.get("type"), item.get("tmdbId"), tid)
}

fn clean_keys(items: Option<&Value>) -> Vec<Value> {
    static KEY: OnceLock<Regex> = OnceLock::new();
    static BAD: OnceLock<Regex> = OnceLock::new();
    let mut out: Vec<Value> = vec![];
    let mut seen: HashSet<String> = HashSet::new();
    let list = match items.and_then(|v| v.as_array()) {
        Some(a) => a,
        None => return out,
    };
    for it in list {
        let obj: Value = match it {
            Value::String(s) => json!({ "key": s }),
            Value::Object(_) => it.clone(),
            _ => continue,
        };
        let key = if truthy(obj.get("key")) { py_str(obj.get("key")) } else { String::new() };
        if !rx(&KEY, r"^(?:(?:movie|show):\d{1,10}|lib:[^\x00-\x1f]{1,400})$").is_match(&key) || seen.contains(&key) {
            continue;
        }
        seen.insert(key.clone());
        let mut e = Map::new();
        e.insert("key".into(), json!(key));
        if truthy(obj.get("title")) {
            let t = rx(&BAD, r"[\x00-\x1f<>]").replace_all(&py_str(obj.get("title")), "").into_owned();
            e.insert("title".into(), json!(truncate_chars(&t, 120)));
        }
        if truthy(obj.get("year")) {
            if let Some(y) = py_int(obj.get("year")) {
                e.insert("year".into(), json!(y));
            }
        }
        out.push(Value::Object(e));
        if out.len() >= MAX_LIST {
            break;
        }
    }
    out
}

/// Any stored / posted record -> a complete, safe one (never fails on junk; bad limits become None).
pub fn normalize(r: Option<&Value>) -> Value {
    let empty = json!({});
    let r = match r {
        Some(v) if v.is_object() => v,
        _ => &empty,
    };
    let limit = clean_limit(r.get("maxRating")).unwrap_or(None);
    let hide = match r.get("hideUnrated") {
        None | Some(Value::Null) => Value::Null,
        other => json!(truthy(other)),
    };
    let pin = match r.get("pin") {
        Some(p) if p.is_object() && truthy(p.get("hash")) && truthy(p.get("salt")) => p.clone(),
        _ => Value::Null,
    };
    json!({"maxRating": limit, "kids": truthy(r.get("kids")), "hideUnrated": hide,
           "allow": clean_keys(r.get("allow")), "block": clean_keys(r.get("block")), "pin": pin})
}

fn present(r: Option<&Value>) -> Option<&Value> {
    r.filter(|v| truthy(Some(*v)))
}

/// Does this record restrict anything at all?
pub fn is_active(r: Option<&Value>) -> bool {
    match present(r) {
        None => false,
        Some(r) => truthy(r.get("maxRating")) || truthy(r.get("kids")) || truthy(r.get("hideUnrated")) || truthy(r.get("block")),
    }
}

/// The rating limit in force: the explicit one, or PG for a Kids record without one. None = no limit.
pub fn effective_limit(r: Option<&Value>) -> Option<String> {
    let r = present(r)?;
    if truthy(r.get("maxRating")) {
        return Some(py_str(r.get("maxRating")));
    }
    if truthy(r.get("kids")) {
        Some(KIDS_DEFAULT.to_string())
    } else {
        None
    }
}

/// Unrated titles are hidden when asked to, and by default in Kids mode.
pub fn hides_unrated(r: Option<&Value>) -> bool {
    match present(r) {
        None => false,
        Some(r) => match r.get("hideUnrated") {
            None | Some(Value::Null) => truthy(r.get("kids")),
            other => truthy(other),
        },
    }
}

fn in_list(r: &Value, list: &str, key: &str) -> bool {
    r.get(list).and_then(|v| v.as_array()).map(|a| a.iter().any(|e| e.get("key").and_then(|k| k.as_str()) == Some(key))).unwrap_or(false)
}

/// One record against one title -> (allowed, reason). Order: block list > allow list > rating limit > unrated
/// rule. Reasons: "open", "allowed", "blocked", "rating", "unrated", "pending", "ok".
/// known = false when the certificate simply hasn't been looked up yet (fail closed while a limit applies).
pub fn decide(key: Option<&str>, cert: Option<&Value>, r: Option<&Value>, known: bool) -> (bool, &'static str) {
    let r = match present(r) {
        None => return (true, "open"),
        Some(r) => r,
    };
    if let Some(k) = key.filter(|k| !k.is_empty()) {
        if in_list(r, "block", k) {
            return (false, "blocked");
        }
        if in_list(r, "allow", k) {
            return (true, "allowed");
        }
    }
    let limit = effective_limit(Some(r));
    let hide = hides_unrated(Some(r));
    if limit.is_none() && !hide {
        return (true, "open");
    }
    let lv = match level(cert) {
        None => {
            if !known {
                return (false, "pending");
            }
            return if hide { (false, "unrated") } else { (true, "ok") };
        }
        Some(l) => l,
    };
    if let Some(lim) = limit {
        if lv > level_of(&lim).unwrap_or(4) {
            return (false, "rating");
        }
    }
    (true, "ok")
}

/// Every layer (account, profile) must allow it. An allow-list entry only overrides its own layer.
pub fn decide_all(key: Option<&str>, cert: Option<&Value>, layers: &[Value], known: bool) -> (bool, &'static str) {
    for r in layers {
        let (ok, why) = decide(key, cert, Some(r), known);
        if !ok {
            return (false, why);
        }
    }
    (true, "ok")
}

/// True when a decision can depend on the certificate (so it is worth looking one up).
pub fn needs_rating(layers: &[Value]) -> bool {
    layers.iter().any(|r| effective_limit(Some(r)).is_some() || hides_unrated(Some(r)))
}

pub fn restricts(layers: &[Value]) -> bool {
    layers.iter().any(|r| is_active(Some(r)))
}

/// The strictest limit across layers (for the UI: "this profile shows up to 12").
pub fn combined_limit(layers: &[Value]) -> Option<String> {
    layers.iter().filter_map(|r| effective_limit(Some(r))).min_by_key(|l| level_of(l).unwrap_or(4))
}

// ------------------------------------------------------------------ scrubbing JSON answers
/// A title card / details object as every Nimbus endpoint shapes them.
pub fn is_title(d: &Value) -> bool {
    d.is_object() && matches!(d.get("type").and_then(|t| t.as_str()), Some("movie") | Some("show")) && d.get("id").map(|i| i.is_string()).unwrap_or(false) && d.get("title").is_some()
}

/// Every title-shaped object anywhere inside a JSON answer.
pub fn collect_titles<'a>(obj: &'a Value, out: &mut Vec<&'a Value>, depth: usize) {
    if depth > 12 {
        return;
    }
    match obj {
        Value::Object(m) => {
            if is_title(obj) {
                out.push(obj);
            }
            for v in m.values() {
                if v.is_object() || v.is_array() {
                    collect_titles(v, out, depth + 1);
                }
            }
        }
        Value::Array(a) => {
            for v in a {
                if v.is_object() || v.is_array() {
                    collect_titles(v, out, depth + 1);
                }
            }
        }
        _ => {}
    }
}

fn or_val<'a>(a: Option<&'a Value>, b: Option<&'a Value>) -> Option<&'a Value> {
    if truthy(a) {
        a
    } else {
        b
    }
}

/// Only drop a row that the scrub emptied (rows that were empty to begin with are left alone).
fn had_items(before_rows: &Value, row: &Value) -> bool {
    let null = Value::Null;
    let key = or_val(row.get("key"), row.get("title")).unwrap_or(&null);
    if let Some(rows) = before_rows.as_array() {
        for b in rows {
            if b.is_object() && or_val(b.get("key"), b.get("title")).unwrap_or(&null) == key {
                return truthy(b.get("items"));
            }
        }
    }
    true
}

fn scrub_inner(obj: &Value, allowed: &dyn Fn(&Value) -> bool, depth: usize) -> Option<Value> {
    if depth > 12 {
        return Some(obj.clone());
    }
    match obj {
        Value::Object(m) => {
            if is_title(obj) && !allowed(obj) {
                return None;
            }
            let mut new = Map::new();
            for (k, v) in m {
                if v.is_object() || v.is_array() {
                    let v2 = match scrub_inner(v, allowed, depth + 1) {
                        None => Value::Null,
                        Some(Value::Array(rows)) if k == "rows" => Value::Array(
                            rows.into_iter()
                                .filter(|r| !(r.is_object() && r.get("items").map(|i| i.as_array().map(|a| a.is_empty()).unwrap_or(false)).unwrap_or(false) && had_items(v, r)))
                                .collect(),
                        ),
                        Some(x) => x,
                    };
                    new.insert(k.clone(), v2);
                } else {
                    new.insert(k.clone(), v.clone());
                }
            }
            Some(Value::Object(new))
        }
        Value::Array(a) => {
            let mut res = Vec::with_capacity(a.len());
            for v in a {
                if v.is_object() || v.is_array() {
                    if let Some(v2) = scrub_inner(v, allowed, depth + 1) {
                        res.push(v2);
                    }
                } else {
                    res.push(v.clone());
                }
            }
            Some(Value::Array(res))
        }
        other => Some(other.clone()),
    }
}

/// A copy of obj without the titles `allowed` refuses: dropped from lists, null as object values. Rows
/// ({"items": [...]} inside a "rows" list) that end up empty are dropped too. None = the whole answer was a
/// refused title.
pub fn scrub(obj: &Value, allowed: &dyn Fn(&Value) -> bool) -> Option<Value> {
    scrub_inner(obj, allowed, 0)
}

// ------------------------------------------------------------------ PINs
fn hmac_states(key: &[u8]) -> (Sha256, Sha256) {
    let mut k = [0u8; 64];
    if key.len() > 64 {
        let d = Sha256::digest(key);
        k[..32].copy_from_slice(&d);
    } else {
        k[..key.len()].copy_from_slice(key);
    }
    let mut inner = Sha256::new();
    let mut outer = Sha256::new();
    let ipad: Vec<u8> = k.iter().map(|b| b ^ 0x36).collect();
    let opad: Vec<u8> = k.iter().map(|b| b ^ 0x5c).collect();
    inner.update(&ipad);
    outer.update(&opad);
    (inner, outer)
}

/// PBKDF2-HMAC-SHA256, 32 bytes out (hashlib.pbkdf2_hmac("sha256", pw, salt, iterations)).
pub fn pbkdf2_sha256(password: &[u8], salt: &[u8], iterations: u32) -> [u8; 32] {
    let (inner0, outer0) = hmac_states(password);
    let prf = |data: &[u8]| -> [u8; 32] {
        let mut i = inner0.clone();
        i.update(data);
        let ih = i.finalize();
        let mut o = outer0.clone();
        o.update(ih);
        let mut out = [0u8; 32];
        out.copy_from_slice(&o.finalize());
        out
    };
    let mut first = salt.to_vec();
    first.extend_from_slice(&[0, 0, 0, 1]);
    let mut u = prf(&first);
    let mut t = u;
    for _ in 1..iterations {
        u = prf(&u);
        for j in 0..32 {
            t[j] ^= u[j];
        }
    }
    t
}

pub fn hash_pin(pin: &str, salt: Option<&str>) -> Result<Value, String> {
    if !(4..=8).contains(&pin.len()) || !pin.bytes().all(|c| c.is_ascii_digit()) {
        return Err("A PIN is 4 to 8 digits".into());
    }
    let salt = match salt {
        Some(s) if !s.is_empty() => s.to_string(),
        _ => token_hex(16),
    };
    let raw = unhex(&salt).ok_or_else(|| "A PIN is 4 to 8 digits".to_string())?;
    Ok(json!({"salt": salt, "hash": hex(&pbkdf2_sha256(pin.as_bytes(), &raw, 120000))}))
}

pub fn check_pin(pin: Option<&Value>, rec: Option<&Value>) -> bool {
    let rec = match rec {
        Some(r) if truthy(r.get("hash")) && truthy(r.get("salt")) => r,
        _ => return false,
    };
    let pin = if truthy(pin) { py_str(pin) } else { String::new() };
    match hash_pin(&pin, rec.get("salt").and_then(|s| s.as_str())) {
        Ok(got) => ct_eq(got["hash"].as_str().unwrap_or(""), rec.get("hash").and_then(|h| h.as_str()).unwrap_or("-")),
        Err(_) => false,
    }
}

// ------------------------------------------------------------------ roles
pub fn role_rank(role: Option<&str>) -> i32 {
    match role.unwrap_or("") {
        "owner" => 4,
        "coowner" | "admin" => 3,
        "member" => 1,
        _ => 0,
    }
}

/// Owners and co-owners set parental controls on anyone ranked strictly below them.
pub fn can_control(actor_role: Option<&str>, target_role: Option<&str>) -> bool {
    matches!(actor_role, Some("owner") | Some("admin") | Some("coowner")) && role_rank(actor_role) > role_rank(target_role)
}

// ------------------------------------------------------------------ the store
struct Store {
    file: Option<PathBuf>,
    cache: Option<Value>,
    fails: HashMap<String, Vec<f64>>,
}

fn store() -> MutexGuard<'static, Store> {
    static S: OnceLock<Mutex<Store>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(Store { file: None, cache: None, fails: HashMap::new() })).lock().unwrap_or_else(|e| e.into_inner())
}

pub fn init(data_dir: &Path) {
    let mut s = store();
    s.file = Some(data_dir.join("parental.json"));
    s.cache = None;
    s.fails.clear();
}

fn load(s: &mut Store) -> &mut Value {
    if s.cache.is_none() {
        let mut d = match &s.file {
            Some(f) if f.exists() => std::fs::read(f).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).unwrap_or(Value::Null),
            _ => Value::Null,
        };
        if !d.is_object() {
            d = json!({"v": 1, "users": {}, "profiles": {}, "locks": {}});
        }
        if !d.get("v").map(|v| v.is_i64() || v.is_u64()).unwrap_or(false) {
            d["v"] = json!(1);
        }
        for k in ["users", "profiles", "locks"] {
            if !d.get(k).map(|v| v.is_object()).unwrap_or(false) {
                d[k] = json!({});
            }
        }
        s.cache = Some(d);
    }
    s.cache.as_mut().expect("cache")
}

fn save(s: &Store) {
    let (file, cache) = match (&s.file, &s.cache) {
        (Some(f), Some(c)) => (f, c),
        _ => return,
    };
    if let Some(p) = file.parent() {
        let _ = std::fs::create_dir_all(p);
    }
    let mut name = file.file_name().map(|x| x.to_string_lossy().into_owned()).unwrap_or_default();
    name.push_str(".tmp");
    let tmp = file.with_file_name(name);
    let text = serde_json::to_string(cache).unwrap_or_else(|_| "{}".into());
    let mut opts = std::fs::OpenOptions::new();
    opts.write(true).create(true).truncate(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(0o600);
    }
    let ok = opts.open(&tmp).and_then(|mut fh| std::io::Write::write_all(&mut fh, text.as_bytes())).is_ok();
    if ok {
        let _ = std::fs::rename(&tmp, file);
    }
}

fn obj_len(v: &Value) -> usize {
    v.as_object().map(|m| m.len()).unwrap_or(0)
}

/// Cheap test used on every request: is anything configured at all?
pub fn any_rules() -> bool {
    let mut s = store();
    let d = load(&mut s);
    obj_len(&d["users"]) > 0 || obj_len(&d["profiles"]) > 0 || obj_len(&d["locks"]) > 0
}

pub fn user_rules(uid: Option<&str>) -> Option<Value> {
    let uid = uid.filter(|u| !u.is_empty())?;
    let mut s = store();
    let r = load(&mut s)["users"].get(uid).cloned();
    present(r.as_ref()).map(|r| normalize(Some(r)))
}

/// Stored rules for a profile; the profile's own Kids switch (profiles.json) turns Kids mode on too.
pub fn profile_rules(pid: Option<&str>, kids_flag: bool) -> Option<Value> {
    let r = match pid.filter(|p| !p.is_empty()) {
        Some(p) => {
            let mut s = store();
            load(&mut s)["profiles"].get(p).cloned()
        }
        None => None,
    };
    let stored = present(r.as_ref());
    if stored.is_none() && !kids_flag {
        return None;
    }
    let mut out = normalize(stored);
    if kids_flag {
        out["kids"] = json!(true);
    }
    Some(out)
}

/// A record as the page may see it: no PIN hash, just whether one is set.
pub fn public(r: Option<&Value>) -> Value {
    let blank = normalize(None);
    let r = present(r).unwrap_or(&blank);
    let mut out = Map::new();
    for k in ["maxRating", "kids", "hideUnrated", "allow", "block"] {
        out.insert(k.into(), r.get(k).cloned().unwrap_or(Value::Null));
    }
    out.insert("hasPin".into(), json!(truthy(r.get("pin"))));
    out.insert("limit".into(), json!(effective_limit(Some(r))));
    out.insert("hidesUnrated".into(), json!(hides_unrated(Some(r))));
    out.insert("active".into(), json!(is_active(Some(r))));
    Value::Object(out)
}

/// Apply the fields present in body onto the stored record.
fn merge(old: Option<&Value>, body: &Value, allow_pin: bool) -> Result<Value, String> {
    let mut new = normalize(old);
    if body.get("maxRating").is_some() {
        new["maxRating"] = json!(clean_limit(body.get("maxRating"))?);
    }
    if body.get("kids").is_some() {
        new["kids"] = json!(truthy(body.get("kids")));
    }
    if let Some(h) = body.get("hideUnrated") {
        new["hideUnrated"] = if h.is_null() { Value::Null } else { json!(truthy(Some(h))) };
    }
    for k in ["allow", "block"] {
        if let Some(v) = body.get(k) {
            if !v.is_array() {
                return Err("Expected a list of titles".into());
            }
            new[k] = json!(clean_keys(Some(v)));
        }
    }
    let blocked: HashSet<String> = new["block"].as_array().map(|a| a.iter().filter_map(|e| e["key"].as_str().map(|s| s.to_string())).collect()).unwrap_or_default();
    let allow: Vec<Value> = new["allow"].as_array().cloned().unwrap_or_default().into_iter().filter(|e| !blocked.contains(e["key"].as_str().unwrap_or(""))).collect();
    new["allow"] = json!(allow); // a title can't be on both lists
    if allow_pin {
        if truthy(body.get("clearPin")) {
            new["pin"] = Value::Null;
        } else {
            match body.get("pin") {
                None | Some(Value::Null) => {}
                Some(Value::String(s)) if s.is_empty() => {}
                p => new["pin"] = hash_pin(&py_str(p), None)?,
            }
        }
    }
    Ok(new)
}

pub fn set_user_rules(uid: &str, body: &Value) -> Result<Value, String> {
    let mut s = store();
    let old = load(&mut s)["users"].get(uid).cloned();
    let mut new = merge(old.as_ref(), body, false)?;
    new["pin"] = Value::Null;
    let keep = is_active(Some(&new)) || truthy(new.get("allow"));
    if let Some(m) = load(&mut s)["users"].as_object_mut() {
        if keep {
            m.insert(uid.to_string(), new.clone());
        } else {
            m.remove(uid);
        }
    }
    save(&s);
    Ok(new)
}

pub fn set_profile_rules(pid: &str, body: &Value) -> Result<Value, String> {
    let mut s = store();
    let old = load(&mut s)["profiles"].get(pid).cloned();
    let new = merge(old.as_ref(), body, true)?;
    let keep = is_active(Some(&new)) || truthy(new.get("allow")) || truthy(new.get("pin"));
    if let Some(m) = load(&mut s)["profiles"].as_object_mut() {
        if keep {
            m.insert(pid.to_string(), new.clone());
        } else {
            m.remove(pid);
        }
    }
    save(&s);
    Ok(new)
}

pub fn forget_user(uid: &str) {
    let mut s = store();
    let hit = load(&mut s)["users"].as_object_mut().map(|m| m.remove(uid).is_some()).unwrap_or(false);
    if hit {
        save(&s);
    }
}

pub fn forget_profile(pid: &str) {
    let mut s = store();
    let d = load(&mut s);
    let mut hit = d["profiles"].as_object_mut().map(|m| m.remove(pid).is_some()).unwrap_or(false);
    if let Some(locks) = d["locks"].as_object_mut() {
        let gone: Vec<String> = locks.iter().filter(|(_, v)| v.get("profile").and_then(|p| p.as_str()) == Some(pid)).map(|(k, _)| k.clone()).collect();
        for k in gone {
            locks.remove(&k);
            hit = true;
        }
    }
    if hit {
        save(&s);
    }
}

// ---- device locks: "this device is in profile X until the PIN is entered"
pub fn locked_profile(device: &str) -> Option<String> {
    if device.is_empty() {
        return None;
    }
    let mut s = store();
    load(&mut s)["locks"].get(device).and_then(|r| r.get("profile")).and_then(|p| p.as_str()).map(|p| p.to_string())
}

pub fn lock(device: &str, pid: &str) {
    let mut s = store();
    let d = load(&mut s);
    if let Some(locks) = d["locks"].as_object_mut() {
        locks.insert(device.to_string(), json!({"profile": pid, "t": now_i()}));
        if locks.len() > 2000 {
            let mut all: Vec<(String, f64)> = locks.iter().map(|(k, v)| (k.clone(), v.get("t").and_then(|t| t.as_f64()).unwrap_or(0.0))).collect();
            all.sort_by(|a, b| a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal));
            let extra = locks.len() - 2000;
            for (k, _) in all.into_iter().take(extra) {
                locks.remove(&k);
            }
        }
    }
    save(&s);
}

/// Leave a locked profile. A profile with a PIN needs it (5 wrong tries -> wait 5 minutes).
/// Err((message, retry_after seconds)).
pub fn unlock(device: &str, pin: Option<&Value>, force: bool) -> Result<(), (String, Option<i64>)> {
    let mut s = store();
    let d = load(&mut s);
    let rec = match d["locks"].get(device) {
        Some(r) => r.clone(),
        None => return Ok(()),
    };
    let prof = rec.get("profile").and_then(|p| p.as_str()).and_then(|p| d["profiles"].get(p)).cloned().unwrap_or(Value::Null);
    let pinrec = prof.get("pin").filter(|p| p.is_object() && truthy(Some(*p))).cloned();
    if let (Some(pinrec), false) = (pinrec, force) {
        let now = now();
        let mut fails: Vec<f64> = s.fails.get(device).cloned().unwrap_or_default().into_iter().filter(|t| now - t < PIN_WINDOW).collect();
        if fails.len() >= PIN_TRIES {
            return Err(("Too many wrong PINs. Try again in a few minutes.".into(), Some((PIN_WINDOW - (now - fails[0])) as i64 + 1)));
        }
        if !check_pin(pin, Some(&pinrec)) {
            fails.push(now);
            s.fails.insert(device.to_string(), fails);
            return Err(("That PIN isn't right".into(), None));
        }
        s.fails.remove(device);
    }
    if let Some(locks) = load(&mut s)["locks"].as_object_mut() {
        locks.remove(device);
    }
    save(&s);
    Ok(())
}

pub fn verify_profile_pin(pid: &str, pin: Option<&Value>) -> bool {
    let rec = {
        let mut s = store();
        load(&mut s)["profiles"].get(pid).and_then(|p| p.get("pin")).cloned()
    };
    check_pin(pin, rec.as_ref())
}

pub fn profile_has_pin(pid: &str) -> bool {
    let mut s = store();
    load(&mut s)["profiles"].get(pid).and_then(|p| p.get("pin")).map(|p| p.is_object() && truthy(p.get("hash"))).unwrap_or(false)
}

// ====================================================================== HTTP glue
/// Where certificates come from. The default reads the ratings cache both servers share (DATA/meta.json); the
/// catalogue module can register a fetcher so unknown titles are looked up instead of staying hidden.
pub struct MetaSource {
    /// (kind "movie"/"show", tmdb id) -> the cached meta object ({"ageRating": {"cert": ..}, ..}) or None
    pub cached: fn(&App, &str, i64) -> Option<Value>,
    /// fetch and cache the meta for these titles now (bounded); may be a no-op
    pub fetch: fn(&App, &[(String, i64)]),
}

static META: OnceLock<MetaSource> = OnceLock::new();

pub fn set_meta_source(m: MetaSource) {
    let _ = META.set(m);
}

struct MetaFile {
    sig: Option<(std::time::SystemTime, u64)>,
    map: Value,
}

fn meta_file_cached(app: &App, kind: &str, tmdb: i64) -> Option<Value> {
    static C: OnceLock<Mutex<MetaFile>> = OnceLock::new();
    let f = app.data.join("meta.json");
    let sig = std::fs::metadata(&f).ok().and_then(|m| m.modified().ok().map(|t| (t, m.len())));
    let mut c = C.get_or_init(|| Mutex::new(MetaFile { sig: None, map: json!({}) })).lock().unwrap_or_else(|e| e.into_inner());
    if c.sig != sig || sig.is_none() {
        c.map = if sig.is_some() { read_json(&f) } else { json!({}) };
        c.sig = sig;
    }
    let key = format!("{}:{}", if kind == "show" || kind == "tv" { "tv" } else { "movie" }, tmdb);
    c.map.get(&key).filter(|m| truthy(Some(*m))).cloned()
}

fn meta_cached(app: &App, kind: &str, tmdb: i64) -> Option<Value> {
    match META.get() {
        Some(m) => (m.cached)(app, kind, tmdb),
        None => meta_file_cached(app, kind, tmdb), // no fetcher here: an old entry is better than hiding the title for good
    }
}

fn lookup(app: &App, pairs: &[(String, i64)]) {
    if let Some(m) = META.get() {
        let mut seen: HashSet<(String, i64)> = HashSet::new();
        let uniq: Vec<(String, i64)> = pairs.iter().filter(|p| seen.insert((*p).clone())).take(80).cloned().collect();
        if !uniq.is_empty() {
            (m.fetch)(app, &uniq);
        }
    }
}

/// What this request is restricted by: its profile (hard = the device is locked to it) and the rule layers.
#[derive(Clone, Default)]
pub struct Ctx {
    pub profile: Option<String>,
    pub hard: bool,
    pub layers: Vec<Value>,
}

/// What a profile lock is tied to: the signed-in device, else "this computer" (per user when accounts are on).
pub fn device_key(req: &Req, a: &Auth) -> String {
    static BAD: OnceLock<Regex> = OnceLock::new();
    if let Some(d) = &a.device {
        if !d.id.is_empty() {
            return format!("dev:{}", d.id);
        }
    }
    if let Some(u) = &a.user {
        return format!("local:{}", u.id);
    }
    if a.local {
        return "local:".into();
    }
    let host = rx(&BAD, r"[^A-Za-z0-9.\-\[\]:]").replace_all(req.header("host"), "").into_owned();
    format!("lan:{}:{}", req.peer, truncate_chars(&host, 80))
}

fn profiles(app: &App) -> Vec<Value> {
    crate::state::load_profiles(&app.data)
}

fn profile(app: &App, pid: Option<&str>) -> Option<Value> {
    let pid = pid.filter(|p| !p.is_empty())?;
    profiles(app).into_iter().find(|p| p.get("id").and_then(|i| i.as_str()) == Some(pid))
}

fn is_pid(s: &str) -> bool {
    s.len() >= 2 && s.len() <= 13 && s.starts_with('p') && s[1..].bytes().all(|c| c.is_ascii_digit())
}

/// (profile id, hard) - hard when this device is locked to it; otherwise whatever the page says it is using.
fn request_profile(app: &App, req: &Req, a: &Auth) -> (Option<String>, bool) {
    let mut locked = locked_profile(&device_key(req, a));
    if let Some(l) = &locked {
        if profile(app, Some(l.as_str())).is_none() {
            forget_profile(l); // the profile was deleted: the lock goes with it
            locked = None;
        }
    }
    if let Some(l) = locked {
        return (Some(l), true);
    }
    let mut pid = req.header("x-nimbus-profile").trim().to_string();
    if pid.is_empty() {
        pid = qs_first(&req.query, "p");
    }
    let mut p = if is_pid(&pid) { profile(app, Some(pid.as_str())) } else { None };
    let foreign = match (&p, &a.user) {
        (Some(pp), Some(u)) => match pp.get("owner") {
            None | Some(Value::Null) => false,
            Some(o) => o.as_str() != Some(u.id.as_str()),
        },
        _ => false,
    };
    if foreign {
        p = None;
    }
    (p.and_then(|p| p.get("id").and_then(|i| i.as_str()).map(|s| s.to_string())), false)
}

fn layers_with(app: &App, a: &Auth, pid: Option<&str>) -> Vec<Value> {
    let mut out: Vec<Value> = vec![];
    let all = profiles(app);
    if any_rules() || all.iter().any(|p| truthy(p.get("kids"))) {
        if let Some(u) = &a.user {
            if let Some(r) = user_rules(Some(u.id.as_str())) {
                if is_active(Some(&r)) || truthy(r.get("allow")) {
                    out.push(r);
                }
            }
        }
        if let Some(pid) = pid {
            let kids = all.iter().find(|p| p.get("id").and_then(|i| i.as_str()) == Some(pid)).map(|p| truthy(p.get("kids"))).unwrap_or(false);
            if let Some(r) = profile_rules(Some(pid), kids) {
                if is_active(Some(&r)) || truthy(r.get("allow")) {
                    out.push(r);
                }
            }
        }
        if !out.iter().any(|r| is_active(Some(r))) {
            out.clear(); // allow-lists alone restrict nothing
        }
    }
    out
}

pub fn ctx_for(app: &App, req: &Req, a: &Auth) -> Ctx {
    let (profile, hard) = request_profile(app, req, a);
    let layers = layers_with(app, a, profile.as_deref());
    Ctx { profile, hard, layers }
}

/// The restriction records in force for this request: the account's, then the profile's. Empty = unrestricted.
pub fn layers_for(app: &App, req: &Req, a: &Auth) -> Vec<Value> {
    ctx_for(app, req, a).layers
}

/// (certificate or None, known?) from the ratings cache and from what the card itself carries - the stricter of
/// the two when they disagree, so nothing is ever shown with a badge above the limit.
fn cert_of(app: &App, kind: Option<&str>, tmdb: Option<i64>, item: Option<&Value>) -> (Option<Value>, bool) {
    let own: Option<Value> = item.and_then(|i| i.get("ageRating")).filter(|ar| ar.is_object()).and_then(|ar| ar.get("cert")).filter(|c| level(Some(*c)).is_some()).cloned();
    let mut cached: Option<Value> = None;
    let mut have = false;
    if let (Some(k), Some(t)) = (kind, tmdb.filter(|t| *t != 0)) {
        if let Some(m) = meta_cached(app, k, t) {
            have = true;
            cached = m.get("ageRating").and_then(|ar| ar.get("cert")).filter(|c| level(Some(*c)).is_some()).cloned();
        }
    }
    match (own, cached) {
        (Some(o), Some(c)) => (Some(if level(Some(&o)) >= level(Some(&c)) { o } else { c }), true),
        (Some(o), None) => (Some(o), true),
        (None, Some(c)) => (Some(c), true),
        (None, None) => {
            if have || tmdb.filter(|t| *t != 0).is_none() {
                (None, true) // looked up and unrated, or an unmatched home video: genuinely unrated
            } else {
                (None, false) // matched on TMDB but not looked up yet
            }
        }
    }
}

fn item_ids(item: &Value) -> (Option<String>, Option<String>, Option<i64>) {
    let key = key_of(item);
    if let Some(k) = &key {
        if !k.starts_with("lib:") {
            let mut parts = k.splitn(2, ':');
            let kind = parts.next().map(|s| s.to_string());
            let tmdb = parts.next().and_then(|s| s.parse::<i64>().ok());
            return (key, kind, tmdb);
        }
    }
    (key, None, None)
}

/// May this request see this title-shaped object?
pub fn title_allowed(app: &App, layers: &[Value], item: &Value) -> bool {
    if layers.is_empty() {
        return true;
    }
    let (key, kind, tmdb) = item_ids(item);
    let (mut cert, mut known) = cert_of(app, kind.as_deref(), tmdb, Some(item));
    if !known && needs_rating(layers) {
        if let (Some(k), Some(t)) = (&kind, tmdb) {
            lookup(app, &[(k.clone(), t)]);
        }
        let again = cert_of(app, kind.as_deref(), tmdb, Some(item));
        cert = again.0;
        known = again.1;
    }
    decide_all(key.as_deref(), cert.as_ref(), layers, known).0
}

/// Same as title_allowed, for callers that think in "check one title".
pub fn check_title(app: &App, layers: &[Value], item: &Value) -> bool {
    title_allowed(app, layers, item)
}

/// Keep only the titles this request may see.
pub fn filter_titles(app: &App, layers: &[Value], items: Vec<Value>) -> Vec<Value> {
    if layers.is_empty() {
        return items;
    }
    items.into_iter().filter(|t| title_allowed(app, layers, t)).collect()
}

/// Strip every title this request may not see from a JSON answer. No-op for unrestricted requests.
pub fn filter_json(app: &App, layers: &[Value], obj: Value) -> Value {
    if layers.is_empty() || !(obj.is_object() || obj.is_array()) {
        return obj;
    }
    let need: Vec<(String, i64)> = {
        let mut titles: Vec<&Value> = vec![];
        collect_titles(&obj, &mut titles, 0);
        if titles.is_empty() {
            return obj;
        }
        let mut need = vec![];
        if needs_rating(layers) {
            for t in titles {
                let (_key, kind, tmdb) = item_ids(t);
                if let (Some(k), Some(id)) = (kind, tmdb.filter(|x| *x != 0)) {
                    if !cert_of(app, Some(k.as_str()), Some(id), Some(t)).1 {
                        need.push((k, id));
                    }
                }
            }
        }
        need
    };
    lookup(app, &need);
    let ok = |t: &Value| -> bool {
        let (key, kind, tmdb) = item_ids(t);
        let (cert, known) = cert_of(app, kind.as_deref(), tmdb, Some(t));
        decide_all(key.as_deref(), cert.as_ref(), layers, known).0
    };
    match scrub(&obj, &ok) {
        Some(v) => v,
        None => json!({"error": "Not available on this profile", "restricted": true}),
    }
}

/// Library title that owns a library id or a file path inside it (longest folder match).
pub fn title_for_ref(app: &App, reference: &str) -> Option<Value> {
    let r = reference.trim_matches('/');
    if r.is_empty() {
        return None;
    }
    let lib = app.lib.scan_shared();
    if r.starts_with(crate::linked::ID_PREFIX) {
        return crate::linked::title_for_ref(lib["titles"].as_array().map(|a| a.as_slice()).unwrap_or(&[]), reference);
    }
    let mut best: Option<&Value> = None;
    let mut best_len: i64 = -1;
    for t in lib["titles"].as_array().map(|a| a.as_slice()).unwrap_or(&[]) {
        let mut ids: Vec<String> = vec![];
        if let Some(i) = t.get("id").and_then(|v| v.as_str()) {
            ids.push(i.to_string());
        }
        for k in ["copies", "merged"] {
            if let Some(a) = t.get(k).and_then(|v| v.as_array()) {
                ids.extend(a.iter().filter_map(|x| x.as_str().map(|s| s.to_string())));
            }
        }
        if let Some(a) = t.get("parts").and_then(|v| v.as_array()) {   // later parts of a split film
            ids.extend(a.iter().filter_map(|p| p.get("videoPath").and_then(|x| x.as_str()).map(|s| s.to_string())));
        }
        for i in ids {
            if i.is_empty() {
                continue;
            }
            if i == r {
                return Some(t.clone());
            }
            let base = i.split("/~show/").next().unwrap_or("").to_string();
            if (r == base || r.starts_with(&format!("{}/", base))) && (base.len() as i64) > best_len {
                best_len = base.len() as i64;
                best = Some(t);
            }
        }
    }
    best.cloned()
}

/// Is a title addressed by library id / file path / TMDB id visible to this request? Unknown refs fail closed.
pub fn ref_allowed(app: &App, layers: &[Value], reference: Option<&str>, kind: Option<&str>, tmdb: Option<&str>) -> bool {
    if layers.is_empty() {
        return true;
    }
    let mut kind = kind.map(|s| s.to_string());
    let mut tmdb = tmdb.filter(|t| !t.is_empty()).map(|s| s.to_string());
    if tmdb.is_none() {
        if let Some((k, n)) = reference.filter(|r| !r.is_empty()).and_then(tmdb_ref) {
            kind = Some(k);
            tmdb = Some(n);
        }
    }
    if let Some(t) = tmdb {
        let n = match t.trim().parse::<i64>() {
            Ok(n) => n,
            Err(_) => return false,
        };
        let k = if matches!(kind.as_deref(), Some("show") | Some("tv")) { "show" } else { "movie" };
        return title_allowed(app, layers, &json!({"id": format!("tmdb:{}:{}", k, n), "type": k, "tmdbId": n, "title": ""}));
    }
    match title_for_ref(app, reference.unwrap_or("")) {
        None => false,
        Some(t) => title_allowed(app, layers, &t),
    }
}

/// path -> how its title is addressed.
enum GateKind {
    Lib(&'static str),
    Tmdb(&'static str, &'static str),
    Any(&'static str, &'static str),
}

fn gate_for(path: &str) -> Option<GateKind> {
    Some(match path {
        "/api/catalog/details" => GateKind::Tmdb("type", "id"),
        "/api/catalog/season" => GateKind::Tmdb("=show", "id"),
        "/api/play" | "/api/stream" | "/api/thumb" | "/api/subtrack" | "/api/previews" | "/api/previews/sheet"
        | "/api/previews/tile" | "/api/cast/start" => GateKind::Lib("v"),
        "/api/mediainfo" | "/api/markers" | "/api/encode/tracks" => GateKind::Lib("id"),
        "/api/bars" | "/api/subs/list" | "/api/subs/search" => GateKind::Lib("video"),
        "/api/subs/syncstatus" => GateKind::Lib("path"),
        "/api/markers/prefetch" => GateKind::Lib("title"),
        "/api/shows/missing" | "/api/prowlarr/episode" | "/api/prowlarr/complete" => GateKind::Any("id", "tmdb"),
        _ => return None,
    })
}

const LOCKED_WRITES: [&str; 5] = ["/api/profiles", "/api/parental/user", "/api/parental/profile", "/api/config", "/api/backup/import"];

fn deny(msg: &str, extra: Option<(&str, Value)>, code: u16) -> Resp {
    let mut out = json!({"error": msg, "restricted": true});
    if let Some((k, v)) = extra {
        out[k] = v;
    }
    Resp::json(&out, code)
}

fn who(a: &Auth) -> (Option<String>, Option<String>) {
    match &a.user {
        Some(u) => (Some(u.id.clone()), Some(u.name.clone())),
        None => (None, None),
    }
}

pub fn note(a: &Auth, ctx: &Ctx, kind: &str, tid: Option<&str>, title: Option<&str>, detail: Option<&str>, profile: Option<&str>) -> Option<Value> {
    let (uid, name) = who(a);
    let profile = profile.map(|p| p.to_string()).or_else(|| ctx.profile.clone());
    crate::activity::log(kind, uid.as_deref(), name.as_deref(), profile.as_deref(), tid, title, detail, None)
}

fn note_play(app: &App, req: &Req, a: &Auth, ctx: &Ctx) {
    if req.method != "GET" || !(req.path == "/api/play" || req.path == "/api/stream") {
        return;
    }
    let reference = qs_first(&req.query, "v");
    let t = match title_for_ref(app, &reference) {
        Some(t) => t,
        None => return,
    };
    let mut detail: Option<String> = None;
    if t.get("type").and_then(|x| x.as_str()) == Some("show") {
        for e in t.get("episodes").and_then(|x| x.as_array()).cloned().unwrap_or_default() {
            let video = e.get("video").and_then(|v| v.as_str()).unwrap_or("");
            if (!reference.is_empty() && video.ends_with(&reference)) || e.get("id").and_then(|i| i.as_str()) == Some(reference.as_str()) {
                detail = Some(format!("S{}E{}", py_str(e.get("season")), py_str(e.get("episode"))));
                break;
            }
        }
    }
    let tid = key_of(&t).or_else(|| t.get("id").and_then(|i| i.as_str()).map(|s| s.to_string()));
    note(a, ctx, "watch", tid.as_deref(), t.get("title").and_then(|x| x.as_str()), detail.as_deref(), None);
}

/// Call after the accounts gate for GET / HEAD / POST. Some(resp) = answered (or refused) here.
pub fn handle(app: &App, req: &Req, a: &Auth, ctx: &Ctx) -> Option<Resp> {
    let path = req.path.as_str();
    let read = req.method == "GET" || req.method == "HEAD";
    if ctx.hard {
        // this device is inside a restricted profile until its PIN is entered
        let pid = ctx.profile.clone().unwrap_or_default();
        let p = qs_first(&req.query, "p");
        if !p.is_empty() && p != pid {
            return Some(deny("This device is locked to a profile. Enter its PIN to switch.", Some(("locked", json!(pid))), 403));
        }
        if !read && LOCKED_WRITES.contains(&path) {
            return Some(deny("This device is locked to a profile. Enter its PIN first.", Some(("locked", json!(pid))), 403));
        }
    }
    if let Some(r) = route(app, req, a, ctx) {
        return Some(r);
    }
    // the gate: one title addressed by id / file
    if ctx.layers.is_empty() {
        note_play(app, req, a, ctx);
        return None;
    }
    let q = |k: &str| qs_first(&req.query, k);
    let mut ok = true;
    if read {
        if let Some(g) = gate_for(path) {
            ok = match g {
                GateKind::Lib(p) => ref_allowed(app, &ctx.layers, Some(q(p).as_str()), None, None),
                GateKind::Tmdb(t, id) => {
                    // /api/catalog/details: show / tv / series are a show, anything else a film (catalog_kind)
                    let kind = match t.strip_prefix('=') {
                        Some(fixed) => fixed.to_string(),
                        None => if matches!(q(t).trim().to_ascii_lowercase().as_str(), "show" | "tv" | "series") { "show".to_string() } else { "movie".to_string() },
                    };
                    ref_allowed(app, &ctx.layers, None, Some(kind.as_str()), Some(q(id).as_str()))
                }
                GateKind::Any(id, tmdb) => ref_allowed(app, &ctx.layers, Some(q(id).as_str()), Some("show"), Some(q(tmdb).as_str())),
            };
        } else if path.starts_with("/media/") || path.starts_with("/subs/") {
            ok = ref_allowed(app, &ctx.layers, Some(path.splitn(3, '/').nth(2).unwrap_or("")), None, None);
        }
    }
    if !ok {
        return Some(deny("Not available on this profile", None, 403));
    }
    note_play(app, req, a, ctx);
    None
}

/// Scrub a finished answer. Call for every response (features::after does).
pub fn filter_resp(app: &App, ctx: &Ctx, resp: Resp) -> Resp {
    if ctx.layers.is_empty() {
        return resp;
    }
    let is_json = resp.headers.iter().any(|(k, v)| k.eq_ignore_ascii_case("content-type") && v.starts_with("application/json"));
    if !is_json {
        return resp;
    }
    let parsed = match &resp.body {
        Body::Bytes(b) => serde_json::from_slice::<Value>(b).ok(),
        Body::File { .. } | Body::Stream(_) => None,
    };
    match parsed {
        Some(v) => {
            let out = filter_json(app, &ctx.layers, v);
            Resp { status: resp.status, headers: resp.headers, body: Body::Bytes(serde_json::to_vec(&out).unwrap_or_else(|_| b"{}".to_vec()).into()) }
        }
        // fail closed: something that says it is JSON but isn't must never leak a filtered title
        None => {
            let empty = matches!(&resp.body, Body::Bytes(b) if b.is_empty());
            if empty {
                resp
            } else {
                Resp::json(&json!({"error": "Parental controls error", "restricted": true}), 500)
            }
        }
    }
}

// ---------------------------------------------------------------- API
enum ApiErr {
    Perm(String),
    Val(String),
}

impl From<String> for ApiErr {
    fn from(s: String) -> ApiErr {
        ApiErr::Val(s)
    }
}

fn perm<T>(msg: &str) -> Result<T, ApiErr> {
    Err(ApiErr::Perm(msg.to_string()))
}

fn val<T>(msg: &str) -> Result<T, ApiErr> {
    Err(ApiErr::Val(msg.to_string()))
}

/// May use the parental screens at all: owner / co-owner with accounts; the host computer without.
fn is_controller(app: &App, req: &Req, a: &Auth) -> bool {
    if let Some(u) = &a.user {
        return matches!(u.role.as_str(), "owner" | "admin" | "coowner");
    }
    if a.active {
        return false;
    }
    crate::features::legacy_manage(app, req)
}

fn may_control_user(a: &Auth, target: Option<&crate::accounts::User>) -> bool {
    match (&a.user, target) {
        (Some(u), Some(t)) => can_control(Some(u.role.as_str()), Some(t.role.as_str())),
        _ => false,
    }
}

fn body_obj(req: &Req, limit: usize) -> Result<Value, ApiErr> {
    if req.body.is_empty() {
        return Ok(json!({}));
    }
    if req.body.len() > limit {
        return val("Too much data");
    }
    match serde_json::from_slice::<Value>(&req.body) {
        Ok(v) if v.is_object() => Ok(v),
        Ok(_) => val("Expected a JSON object"),
        Err(_) => val("Expected JSON"),
    }
}

fn profiles_of(app: &App, uid: Option<&str>) -> Vec<Value> {
    profiles(app)
        .into_iter()
        .filter(|p| match uid {
            Some(u) => p.get("owner").and_then(|o| o.as_str()) == Some(u),
            None => !truthy(p.get("owner")),
        })
        .collect()
}

fn profile_view(p: &Value) -> Value {
    let kids = truthy(p.get("kids"));
    json!({"id": p["id"], "name": p.get("name"), "kids": kids,
           "rules": public(profile_rules(p.get("id").and_then(|i| i.as_str()), kids).as_ref())})
}

fn me(app: &App, req: &Req, a: &Auth, ctx: &Ctx) -> Value {
    let acct = a.user.as_ref().and_then(|u| user_rules(Some(u.id.as_str())));
    let locked = if ctx.hard { ctx.profile.clone() } else { None };
    let account = match &acct {
        Some(r) => json!({"limit": effective_limit(Some(r)), "active": is_active(Some(r))}),
        None => Value::Null,
    };
    json!({"restricted": restricts(&ctx.layers), "limit": combined_limit(&ctx.layers),
           "hidesUnrated": ctx.layers.iter().any(|r| hides_unrated(Some(r))),
           "profile": ctx.profile, "locked": locked,
           "lockedHasPin": ctx.hard && ctx.profile.as_deref().map(profile_has_pin).unwrap_or(false),
           "account": account, "canControl": is_controller(app, req, a), "ladder": LADDER,
           "profiles": profiles_of(app, a.user.as_ref().map(|u| u.id.as_str())).iter().map(profile_view).collect::<Vec<Value>>()})
}

fn get_rules(app: &App, req: &Req, a: &Auth) -> Result<Value, ApiErr> {
    let u = match &a.user {
        None => {
            // no accounts: the host computer manages the profiles
            if !is_controller(app, req, a) {
                return perm("Parental controls are managed on the computer running Nimbus");
            }
            return Ok(json!({"user": null, "profiles": profiles(app).iter().map(profile_view).collect::<Vec<Value>>(), "canEditAccount": false}));
        }
        Some(u) => u,
    };
    let want = qs_first(&req.query, "user");
    let uid = if want.is_empty() { u.id.clone() } else { want };
    let target = if uid == u.id { Some(u.clone()) } else { app.accounts.user_by_id(&uid) };
    let target = match target {
        Some(t) => t,
        None => return val("Unknown user"),
    };
    let mine = target.id == u.id;
    if !mine && !may_control_user(a, Some(&target)) {
        return perm("You can only manage people ranked below you");
    }
    Ok(json!({"user": {"id": target.id, "name": target.name, "role": target.role, "rules": public(user_rules(Some(target.id.as_str())).as_ref())},
              "profiles": profiles_of(app, Some(target.id.as_str())).iter().map(profile_view).collect::<Vec<Value>>(),
              "canEditAccount": !mine && may_control_user(a, Some(&target))}))
}

fn set_user(app: &App, a: &Auth, body: &Value) -> Result<Value, ApiErr> {
    let target = match body.get("user").and_then(|u| u.as_str()).and_then(|u| app.accounts.user_by_id(u)) {
        Some(t) => t,
        None => return val("Unknown user"),
    };
    if !may_control_user(a, Some(&target)) {
        return perm("Only an owner or co-owner can set this, for people ranked below them");
    }
    let new = set_user_rules(&target.id, body)?;
    Ok(json!({"ok": true, "rules": public(Some(&new))}))
}

fn set_profile(app: &App, req: &Req, a: &Auth, body: &Value) -> Result<Value, ApiErr> {
    let p = match profile(app, body.get("profile").and_then(|p| p.as_str())) {
        Some(p) => p,
        None => return val("Unknown profile"),
    };
    let pid = p["id"].as_str().unwrap_or("").to_string();
    let mut controller = false;
    match &a.user {
        None => {
            if !is_controller(app, req, a) {
                return perm("Parental controls are managed on the computer running Nimbus");
            }
        }
        Some(u) => {
            let owner = p.get("owner").and_then(|o| o.as_str());
            if owner != Some(u.id.as_str()) {
                let target = owner.and_then(|o| app.accounts.user_by_id(o));
                if !may_control_user(a, target.as_ref()) {
                    return perm("That profile belongs to someone else");
                }
                controller = true;
            }
        }
    }
    if profile_has_pin(&pid) && !controller {
        let mut ok = verify_profile_pin(&pid, body.get("currentPin"));
        if !ok {
            if let (Some(u), true) = (&a.user, truthy(body.get("password"))) {
                ok = app.accounts.verify_password(&u.id, body.get("password"));
            }
        }
        if !ok {
            return Err(ApiErr::Perm(format!("Enter this profile's PIN{} to change its controls", if a.user.is_some() { " (or your account password)" } else { "" })));
        }
    }
    let mut new = set_profile_rules(&pid, body)?;
    if truthy(p.get("kids")) {
        new["kids"] = json!(true);
    }
    let mut view = profile_view(&p);
    view["rules"] = public(Some(&new));
    Ok(json!({"ok": true, "profile": view}))
}

fn enter(app: &App, req: &Req, a: &Auth, body: &Value) -> Result<Value, ApiErr> {
    let pid = body.get("profile").and_then(|p| p.as_str()).unwrap_or("").to_string();
    let p = match profile(app, Some(pid.as_str())) {
        Some(p) => p,
        None => return val("Unknown profile"),
    };
    if let Some(u) = &a.user {
        if p.get("owner").and_then(|o| o.as_str()) != Some(u.id.as_str()) {
            return perm("That profile belongs to someone else");
        }
    }
    let dev = device_key(req, a);
    if let Some(cur) = locked_profile(&dev) {
        if cur != pid {
            if let Err((msg, _)) = unlock(&dev, body.get("pin"), false) {
                return Err(ApiErr::Perm(msg));
            }
        }
    }
    let r = profile_rules(Some(pid.as_str()), truthy(p.get("kids")));
    let locked = if is_active(r.as_ref()) {
        lock(&dev, &pid);
        Some(pid.clone())
    } else {
        None
    };
    Ok(json!({"ok": true, "locked": locked, "hasPin": locked.is_some() && profile_has_pin(&pid),
              "limit": r.as_ref().and_then(|r| effective_limit(Some(r)))}))
}

fn activity_view(app: &App, req: &Req, a: &Auth) -> Result<Value, ApiErr> {
    if !is_controller(app, req, a) {
        return perm("Only an owner or co-owner can see activity");
    }
    let q = |k: &str| -> Option<String> { Some(qs_first(&req.query, k)).filter(|s| !s.is_empty()) };
    let mut users: Vec<Value> = vec![];
    if let Some(u) = &a.user {
        users = app
            .accounts
            .users_brief()
            .into_iter()
            .filter(|x| x["id"].as_str() == Some(u.id.as_str()) || can_control(Some(u.role.as_str()), x["role"].as_str()))
            .collect();
    }
    let allowed: HashSet<String> = users.iter().filter_map(|x| x["id"].as_str().map(|s| s.to_string())).collect();
    let want = q("user");
    if let (Some(_), Some(w)) = (&a.user, &want) {
        if !allowed.contains(w) {
            return perm("You can only see people ranked below you");
        }
    }
    let mut events = crate::activity::query(want.as_deref(), q("profile").as_deref(), q("kind").as_deref(), q("since").as_deref(), q("limit").as_deref(), q("before").as_deref())?;
    if a.user.is_some() && want.is_none() {
        events.retain(|e| match e.get("user") {
            None | Some(Value::Null) => true,
            Some(Value::String(s)) => allowed.contains(s),
            _ => false,
        });
    }
    let all = profiles(app);
    let mut names = Map::new();
    for p in &all {
        if let Some(id) = p.get("id").and_then(|i| i.as_str()) {
            names.insert(id.to_string(), p.get("name").cloned().unwrap_or(Value::Null));
        }
    }
    let shown: Vec<Value> = all
        .iter()
        .filter(|p| a.user.is_none() || p.get("owner").and_then(|o| o.as_str()).map(|o| allowed.contains(o)).unwrap_or(false))
        .map(|p| json!({"id": p["id"], "name": p.get("name"), "owner": p.get("owner")}))
        .collect();
    Ok(json!({"events": events, "users": users, "profiles": shown, "profileNames": names}))
}

/// Answers /api/parental* and /api/activity*. Some = handled.
fn route(app: &App, req: &Req, a: &Auth, ctx: &Ctx) -> Option<Resp> {
    let path = req.path.as_str();
    if !(path == "/api/parental" || path.starts_with("/api/parental/") || path == "/api/activity" || path.starts_with("/api/activity/")) {
        return None;
    }
    if a.active && a.user.is_none() {
        return Some(Resp::json(&json!({"error": "Sign in first", "auth": "required"}), 401));
    }
    let unknown = || Resp::json(&json!({"error": "Unknown"}), 404);
    let res: Result<Resp, ApiErr> = (|| {
        if req.method == "GET" || req.method == "HEAD" {
            return Ok(match path {
                "/api/parental/me" => Resp::json(&me(app, req, a, ctx), 200),
                "/api/parental" => Resp::json(&get_rules(app, req, a)?, 200),
                "/api/activity" => Resp::json(&activity_view(app, req, a)?, 200),
                _ => unknown(),
            });
        }
        if req.method != "POST" {
            return Ok(unknown());
        }
        let body = body_obj(req, 65536)?;
        Ok(match path {
            "/api/parental/enter" => Resp::json(&enter(app, req, a, &body)?, 200),
            "/api/parental/leave" => match unlock(&device_key(req, a), body.get("pin"), false) {
                Err((msg, retry)) => {
                    let mut out = json!({ "error": msg });
                    if let Some(r) = retry {
                        out["retryAfter"] = json!(r);
                    }
                    Resp::json(&out, if retry.is_some() { 429 } else { 403 })
                }
                Ok(()) => Resp::json(&json!({"ok": true, "locked": null}), 200),
            },
            "/api/parental/user" => Resp::json(&set_user(app, a, &body)?, 200),
            "/api/parental/profile" => Resp::json(&set_profile(app, req, a, &body)?, 200),
            "/api/activity/log" => {
                let kind = body.get("kind").and_then(|k| k.as_str()).unwrap_or("");
                if !matches!(kind, "download" | "watch" | "add") {
                    return val("kind is download, watch or add");
                }
                if kind == "add" && a.user.is_some() && !app.accounts.can_manage(a, req, crate::legacy_local(req)) {
                    return perm("Only people who can add to the server log that"); // "added to the server" is only true of someone who can add
                }
                let prof = body.get("profile").and_then(|p| p.as_str()).filter(|p| profile(app, Some(*p)).is_some());
                let s = |k: &str| -> Option<String> { body.get(k).filter(|v| truthy(Some(*v))).map(|v| py_str(Some(v))) };
                let e = note(a, ctx, kind, s("id").as_deref(), s("title").as_deref(), s("detail").as_deref(), prof);
                Resp::json(&json!({"ok": true, "logged": e.is_some()}), 200)
            }
            _ => unknown(),
        })
    })();
    Some(match res {
        Ok(r) => r,
        Err(ApiErr::Perm(m)) => {
            let msg = if m.is_empty() { "Not allowed".to_string() } else { m };
            Resp::json(&json!({ "error": msg }), 403)
        }
        Err(ApiErr::Val(m)) => Resp::json(&json!({ "error": m }), 400),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rec(v: Value) -> Value {
        normalize(Some(&v))
    }

    #[test]
    fn pbkdf2_matches_python() {
        // hashlib.pbkdf2_hmac("sha256", b"password", b"salt", 1).hex() and with 2 / 4096 rounds (RFC 7914 / 6070 style vectors)
        assert_eq!(hex(&pbkdf2_sha256(b"password", b"salt", 1)), "120fb6cffcf8b32c43e7225256c4f837a86548c92ccc35480805987cb70be17b");
        assert_eq!(hex(&pbkdf2_sha256(b"password", b"salt", 2)), "ae4d0c95af6b46d32d0adff928f06dd02a303f8ef3c251dfd6e2d85a95474c43");
        assert_eq!(hex(&pbkdf2_sha256(b"password", b"salt", 4096)), "c5e478d59288c841aa530db6845c4c8d962893a001ce4e11a4963873aa98134a");
    }

    #[test]
    fn pins() {
        let p = hash_pin("1234", Some("00112233445566778899aabbccddeeff")).unwrap();
        assert!(check_pin(Some(&json!("1234")), Some(&p)));
        assert!(check_pin(Some(&json!(1234)), Some(&p)));
        assert!(!check_pin(Some(&json!("1235")), Some(&p)));
        assert!(hash_pin("12", None).is_err());
        assert!(hash_pin("12345678901", None).is_err());
        assert!(hash_pin("12ab", None).is_err());
    }

    #[test]
    fn ladder() {
        assert_eq!(level(Some(&json!("12A"))), Some(2));
        assert_eq!(level(Some(&json!(" pg "))), Some(1));
        assert_eq!(level(Some(&json!("R18"))), Some(4));
        assert_eq!(level(Some(&json!("NR"))), None);
        assert_eq!(level(None), None);
        assert_eq!(clean_limit(Some(&json!("12a"))).unwrap(), Some("12".to_string()));
        assert_eq!(clean_limit(Some(&json!("off"))).unwrap(), None);
        assert_eq!(clean_limit(Some(&json!(15))).unwrap(), Some("15".to_string()));
        assert!(clean_limit(Some(&json!("X"))).is_err());
    }

    #[test]
    fn keys() {
        assert_eq!(key_of(&json!({"id": "tmdb:tv:1399", "type": "show", "title": "x"})), Some("show:1399".into()));
        assert_eq!(key_of(&json!({"id": "movies/A (2000)", "type": "movie", "tmdbId": 603, "title": "x"})), Some("movie:603".into()));
        assert_eq!(key_of(&json!({"id": "movies/Home", "type": "movie", "title": "x"})), Some("lib:movies/Home".into()));
        assert_eq!(key_of(&json!({"id": "movies/Home", "type": "movie", "tmdbId": 0, "title": "x"})), Some("lib:movies/Home".into()));
        assert_eq!(key_of(&json!("nope")), None);
    }

    #[test]
    fn decide_matrix() {
        // every combination of limit / kids / hideUnrated against every certificate, checked against the rule written out long-hand
        let certs: Vec<Option<&str>> = vec![None, Some("U"), Some("PG"), Some("12A"), Some("12"), Some("15"), Some("18"), Some("R18"), Some("NR")];
        let limits: Vec<Option<&str>> = vec![None, Some("U"), Some("PG"), Some("12"), Some("15"), Some("18")];
        for lim in &limits {
            for kids in [false, true] {
                for hide in [None, Some(false), Some(true)] {
                    let r = rec(json!({"maxRating": lim, "kids": kids, "hideUnrated": hide}));
                    for c in &certs {
                        for known in [true, false] {
                            let cv = c.map(|x| json!(x));
                            let got = decide(Some("movie:1"), cv.as_ref(), Some(&r), known);
                            let eff: Option<i32> = lim.and_then(level_of).or(if kids { Some(1) } else { None });
                            let hides = hide.unwrap_or(kids);
                            let lv = c.and_then(level_of);
                            let want = if eff.is_none() && !hides {
                                (true, "open")
                            } else if lv.is_none() {
                                if !known {
                                    (false, "pending")
                                } else if hides {
                                    (false, "unrated")
                                } else {
                                    (true, "ok")
                                }
                            } else if eff.is_some() && lv.unwrap() > eff.unwrap() {
                                (false, "rating")
                            } else {
                                (true, "ok")
                            };
                            assert_eq!(got, want, "limit {:?} kids {} hide {:?} cert {:?} known {}", lim, kids, hide, c, known);
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn lists_and_layers() {
        let r = rec(json!({"maxRating": "PG", "allow": ["movie:18"], "block": [{"key": "movie:1", "title": "<b>Bad</b>", "year": "1999"}]}));
        assert_eq!(r["block"][0], json!({"key": "movie:1", "title": "bBad/b", "year": 1999}));
        assert_eq!(decide(Some("movie:18"), Some(&json!("18")), Some(&r), true), (true, "allowed"));
        assert_eq!(decide(Some("movie:1"), Some(&json!("U")), Some(&r), true), (false, "blocked"));
        assert_eq!(decide(Some("movie:2"), Some(&json!("15")), Some(&r), true), (false, "rating"));
        assert_eq!(decide(None, None, None, true), (true, "open"));
        // an allow-list entry only overrides its own layer
        let strict = rec(json!({"maxRating": "12"}));
        assert_eq!(decide_all(Some("movie:18"), Some(&json!("18")), &[r.clone(), strict.clone()], true), (false, "rating"));
        assert_eq!(combined_limit(&[r.clone(), strict.clone()]), Some("PG".to_string()));
        assert!(needs_rating(&[strict.clone()]));
        assert!(!restricts(&[rec(json!({"allow": ["movie:1"]}))]));
        assert!(is_active(Some(&rec(json!({"kids": true})))));
        assert_eq!(effective_limit(Some(&rec(json!({"kids": true})))), Some("PG".to_string()));
        assert!(hides_unrated(Some(&rec(json!({"kids": true})))));
        assert!(!hides_unrated(Some(&rec(json!({"kids": true, "hideUnrated": false})))));
        assert!(can_control(Some("owner"), Some("coowner")));
        assert!(!can_control(Some("coowner"), Some("coowner")));
        assert!(can_control(Some("admin"), Some("member")));
    }

    #[test]
    fn scrubbing() {
        let t = |id: &str| json!({"id": id, "type": "movie", "title": id});
        let obj = json!({"rows": [{"key": "a", "items": [t("x"), t("y")]}, {"key": "b", "items": [t("x")]}, {"key": "c", "items": []}],
                         "hero": t("x"), "n": 3, "list": [t("y"), 1, "s"]});
        let out = scrub(&obj, &|d: &Value| d["id"] != json!("x")).unwrap();
        assert_eq!(out["rows"], json!([{"key": "a", "items": [t("y")]}, {"key": "c", "items": []}]));
        assert_eq!(out["hero"], Value::Null);
        assert_eq!(out["list"], json!([t("y"), 1, "s"]));
        assert_eq!(out["n"], json!(3));
        assert!(scrub(&t("x"), &|d: &Value| d["id"] != json!("x")).is_none());
        let mut found = vec![];
        collect_titles(&obj, &mut found, 0);
        assert_eq!(found.len(), 5);
    }
}
