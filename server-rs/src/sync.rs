//! Per-profile sync, ported from server/sync.py: same sidecar file (DATA/sync/<pid>.json), same keys, same merge
//! rules, so the Python and the Rust server can take turns on one data folder.
//!
//! The profile's state file stays the single source of truth. The sidecar gives every key a sequence number, a
//! timestamp and a hash; whatever writes the state file is picked up by `reconcile`, which diffs the state against
//! the hashes. Pulls return keys past the caller's cursor (deletes are tombstones); pushes are merged key by key:
//!   * progress: across devices the furthest position wins, unless a newer change finishes, dismisses or resets it
//!   * list titles are separate keys, so two devices adding different titles to one list both survive
//!   * everything else: last writer wins by timestamp (ties broken by value hash, so every order agrees)
use crate::state;
use crate::util::{now, py_str, read_json, truncate_chars, truthy};
use indexmap::IndexMap;
use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};
use std::collections::{HashMap, HashSet};
use std::path::Path;

pub const MAX_KEYS: usize = 60000;
pub const MAX_KEY_LEN: usize = 700;
pub const MAX_VALUE_BYTES: usize = 64 * 1024;
pub const MAX_PUSH: usize = 5000;
pub const MAX_PAGE: i64 = 2000;
pub const SEEN_IDS: usize = 6000;
pub const TOMB_KEEP_MS: i64 = 90 * 24 * 3600 * 1000;
pub const TOMB_MAX: usize = 8000;
pub const FUTURE_CLAMP_MS: i64 = 24 * 3600 * 1000;
pub const MAX_LISTS: usize = 50;
pub const MAX_LIST_ITEMS: usize = 2000;
pub const DEFAULT_LIST: &str = "mylist";
pub const LOCAL_DEV: &str = "server";
const PREFIXES: [&str; 7] = ["progress/", "rating/", "like/", "play/", "pref/", "list/", "item/"];

// ---------------------------------------------------------------- Python-compatible hashing

/// repr() of a Python float, so hashes match the Python server's.
fn py_float(f: f64) -> String {
    let s = format!("{:?}", f);
    match s.find('e') {
        Some(i) => {
            let (m, e) = s.split_at(i);
            let e = &e[1..];
            let (sign, digits) = match e.strip_prefix('-') {
                Some(d) => ("-", d),
                None => ("+", e),
            };
            let m = m.strip_suffix(".0").unwrap_or(m);
            format!("{}e{}{:0>2}", m, sign, digits)
        }
        None => s,
    }
}

/// json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
pub(crate) fn py_dumps_sorted(v: &Value, out: &mut String) {
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Number(n) => {
            if n.is_f64() {
                out.push_str(&py_float(n.as_f64().unwrap_or(0.0)));
            } else {
                out.push_str(&n.to_string());
            }
        }
        Value::String(s) => out.push_str(&serde_json::to_string(s).unwrap_or_else(|_| "\"\"".into())),
        Value::Array(a) => {
            out.push('[');
            for (i, x) in a.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                py_dumps_sorted(x, out);
            }
            out.push(']');
        }
        Value::Object(o) => {
            let mut keys: Vec<&String> = o.keys().collect();
            keys.sort();
            out.push('{');
            for (i, k) in keys.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                out.push_str(&serde_json::to_string(k.as_str()).unwrap_or_else(|_| "\"\"".into()));
                out.push(':');
                py_dumps_sorted(&o[k.as_str()], out);
            }
            out.push('}');
        }
    }
}

pub fn value_hash(v: &Value) -> String {
    let mut s = String::new();
    py_dumps_sorted(v, &mut s);
    let digest = Sha1::digest(s.as_bytes());
    crate::util::hex(&digest)[..12].to_string()
}

/// Python's ==, where 1 == 1.0.
fn py_eq(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => {
            if x.is_f64() || y.is_f64() {
                x.as_f64() == y.as_f64()
            } else {
                x == y
            }
        }
        (Value::Array(x), Value::Array(y)) => x.len() == y.len() && x.iter().zip(y).all(|(p, q)| py_eq(p, q)),
        (Value::Object(x), Value::Object(y)) => x.len() == y.len() && x.iter().all(|(k, p)| y.get(k).map(|q| py_eq(p, q)).unwrap_or(false)),
        _ => a == b,
    }
}

fn is_num(v: Option<&Value>) -> bool {
    matches!(v, Some(Value::Number(_)))
}

fn is_int(v: &Value) -> bool {
    v.is_i64() || v.is_u64()
}

fn num(v: Option<&Value>) -> f64 {
    match v {
        Some(Value::Number(n)) => n.as_f64().unwrap_or(0.0),
        _ => 0.0,
    }
}

fn fnum(f: f64) -> Value {
    serde_json::Number::from_f64(f).map(Value::Number).unwrap_or(json!(0.0))
}

// ---------------------------------------------------------------- the sidecar

#[derive(Clone, Debug)]
pub struct Entry {
    pub s: i64,
    pub t: i64,
    pub h: String,
    pub d: bool,
    pub dev: Option<String>,
    pub p: Option<f64>,
}

pub struct Meta {
    pub epoch: String,
    pub seq: i64,
    pub floor: i64,
    pub e: IndexMap<String, Entry>,
    pub ids: Vec<String>,
    pub sig: Option<String>,
}

pub fn new_meta() -> Meta {
    Meta { epoch: crate::util::token_hex(6), seq: 0, floor: 0, e: IndexMap::new(), ids: vec![], sig: None }
}

pub fn ensure_meta(v: &Value) -> Meta {
    let ok = v.get("e").map(|e| e.is_object()).unwrap_or(false) && v.get("seq").map(is_int).unwrap_or(false) && truthy(v.get("epoch"));
    if !ok {
        return new_meta();
    }
    let mut e = IndexMap::new();
    if let Some(Value::Object(m)) = v.get("e") {
        for (k, x) in m {
            let s = match x.get("s").and_then(|n| n.as_i64()) {
                Some(s) => s,
                None => continue,
            };
            e.insert(
                k.clone(),
                Entry {
                    s,
                    t: x.get("t").and_then(|n| n.as_f64()).unwrap_or(0.0) as i64,
                    h: x.get("h").and_then(|h| h.as_str()).unwrap_or("").to_string(),
                    d: truthy(x.get("d")),
                    dev: x.get("dev").and_then(|d| d.as_str()).filter(|d| !d.is_empty()).map(|d| d.to_string()),
                    p: x.get("p").and_then(|p| p.as_f64()),
                },
            );
        }
    }
    let ids = match v.get("ids") {
        Some(Value::Array(a)) => a.iter().filter_map(|x| x.as_str().map(|s| s.to_string())).collect(),
        _ => vec![],
    };
    Meta {
        epoch: py_str(v.get("epoch")),
        seq: v.get("seq").and_then(|n| n.as_i64()).unwrap_or(0),
        floor: v.get("floor").and_then(|n| n.as_i64()).unwrap_or(0),
        e,
        ids,
        sig: v.get("sig").and_then(|s| s.as_str()).map(|s| s.to_string()),
    }
}

pub fn meta_value(meta: &Meta) -> Value {
    let mut e = Map::new();
    for (k, x) in &meta.e {
        let mut o = Map::new();
        o.insert("s".into(), json!(x.s));
        o.insert("t".into(), json!(x.t));
        o.insert("h".into(), json!(x.h));
        if x.d {
            o.insert("d".into(), json!(1));
        }
        if let Some(dev) = &x.dev {
            o.insert("dev".into(), json!(dev));
        }
        if let Some(p) = x.p {
            o.insert("p".into(), fnum(p));
        }
        e.insert(k.clone(), Value::Object(o));
    }
    let mut m = Map::new();
    m.insert("v".into(), json!(1));
    m.insert("epoch".into(), json!(meta.epoch));
    m.insert("seq".into(), json!(meta.seq));
    m.insert("floor".into(), json!(meta.floor));
    m.insert("e".into(), Value::Object(e));
    m.insert("ids".into(), json!(meta.ids));
    if let Some(sig) = &meta.sig {
        m.insert("sig".into(), json!(sig));
    }
    Value::Object(m)
}

pub fn cursor_of(meta: &Meta) -> String {
    format!("{}:{}", meta.epoch, meta.seq)
}

/// Sequence number the caller has seen, or None when it must start over.
fn parse_cursor(meta: &Meta, cur: &str) -> Option<i64> {
    let parts: Vec<&str> = cur.split(':').collect();
    if parts.len() != 2 {
        return None;
    }
    let seq: i64 = parts[1].trim().parse().ok()?;
    if parts[0] != meta.epoch || seq < 0 || seq > meta.seq || seq < meta.floor {
        return None;
    }
    Some(seq)
}

// ---------------------------------------------------------------- state <-> keys

fn item_key(lid: &str, key: &str) -> String {
    format!("item/{}/{}", lid, key)
}

fn split_item(k: &str) -> (String, String) {
    let rest = k.get(5..).unwrap_or("");
    match rest.find('/') {
        Some(i) => (rest[..i].to_string(), rest[i + 1..].to_string()),
        None => (rest.to_string(), String::new()),
    }
}

fn or_empty(v: Option<&Value>) -> Value {
    if truthy(v) {
        v.cloned().unwrap_or(json!(""))
    } else {
        json!("")
    }
}

fn list_meta_value(l: &Value, order: Value) -> Value {
    let mut m = Map::new();
    m.insert("title".into(), or_empty(l.get("title")));
    m.insert("subtitle".into(), or_empty(l.get("subtitle")));
    m.insert("showOnHome".into(), json!(l.get("showOnHome") == Some(&Value::Bool(true))));
    m.insert("order".into(), order);
    for flag in ["prioList", "noRecs"] {
        if l.get(flag) == Some(&Value::Bool(true)) {
            m.insert(flag.into(), json!(true));
        }
    }
    Value::Object(m)
}

fn increasing(v: &[f64]) -> bool {
    v.windows(2).all(|w| w[1] > w[0])
}

/// pos for every title in a list: keeps the stored numbers while they still match the order, so adding or
/// removing one title changes one key rather than renumbering the whole list.
fn positions(lid: &str, keys: &[String], entries: &IndexMap<String, Entry>) -> Vec<f64> {
    let n = keys.len();
    let renumber = || (0..n).map(|i| i as f64).collect::<Vec<f64>>();
    let stored: Vec<Option<f64>> = keys
        .iter()
        .map(|k| match entries.get(&item_key(lid, k)) {
            Some(e) if !e.d => e.p,
            _ => None,
        })
        .collect();
    let known: Vec<f64> = stored.iter().filter_map(|p| *p).collect();
    if !increasing(&known) {
        return renumber();
    }
    let mut out: Vec<f64> = Vec::with_capacity(n);
    let mut i = 0;
    while i < n {
        if let Some(p) = stored[i] {
            out.push(p);
            i += 1;
            continue;
        }
        let mut j = i;
        while j < n && stored[j].is_none() {
            j += 1;
        }
        let lo = out.last().copied();
        let hi = if j < n { stored[j] } else { None };
        let gap = j - i;
        match (lo, hi) {
            (None, None) => out.extend((0..gap).map(|x| x as f64)),
            (None, Some(hi)) => out.extend((0..gap).map(|x| hi - (gap - x) as f64)),
            (Some(lo), None) => out.extend((0..gap).map(|x| lo + 1.0 + x as f64)),
            (Some(lo), Some(hi)) => {
                let step = (hi - lo) / (gap as f64 + 1.0);
                out.extend((0..gap).map(|x| lo + step * (x as f64 + 1.0)));
            }
        }
        i = j;
    }
    if !increasing(&out) {
        return renumber();
    }
    out
}

/// {key: value} for everything in a profile's state.
pub fn flatten(st: &Value, meta: &Meta) -> IndexMap<String, Value> {
    let mut out: IndexMap<String, Value> = IndexMap::new();
    if let Some(Value::Object(p)) = st.get("progress") {
        for (k, v) in p {
            if !k.is_empty() && v.is_object() {
                out.insert(format!("progress/{}", k), v.clone());
            }
        }
    }
    if let Some(Value::Object(r)) = st.get("ratings") {
        for (k, v) in r {
            if is_int(v) && (1..=10).contains(&v.as_i64().unwrap_or(0)) {
                out.insert(format!("rating/{}", k), v.clone());
            }
        }
    }
    for (name, pre) in [("likes", "like/"), ("plays", "play/"), ("prefs", "pref/")] {
        if let Some(Value::Object(d)) = st.get(name) {
            for (k, v) in d {
                if !k.is_empty() {
                    out.insert(format!("{}{}", pre, k), v.clone());
                }
            }
        }
    }
    if let Some(Value::Array(lists)) = st.get("lists") {
        for (i, l) in lists.iter().enumerate() {
            if !l.is_object() {
                continue;
            }
            let lid = if truthy(l.get("id")) { py_str(l.get("id")) } else { String::new() };
            if lid.is_empty() || lid.contains('/') {
                continue;
            }
            out.insert(format!("list/{}", lid), list_meta_value(l, json!(i)));
            let items: Vec<&Value> = match l.get("items") {
                Some(Value::Array(a)) => a.iter().filter(|it| it.is_object() && truthy(it.get("key"))).collect(),
                _ => vec![],
            };
            let keys: Vec<String> = items.iter().map(|it| py_str(it.get("key"))).collect();
            let pos = positions(&lid, &keys, &meta.e);
            for ((it, key), p) in items.iter().zip(&keys).zip(pos) {
                let mut m = Map::new();
                m.insert("added".into(), if truthy(it.get("added")) { it["added"].clone() } else { json!(0) });
                m.insert("pos".into(), fnum(p));
                if it.get("prio") == Some(&Value::Bool(true)) {
                    m.insert("prio".into(), json!(true));
                }
                out.insert(item_key(&lid, key), Value::Object(m));
            }
        }
    }
    out.retain(|k, _| k.chars().count() <= MAX_KEY_LEN);
    out
}

/// When a change found by diffing probably happened (the state often records it).
fn hint_ms(st: &Value, k: &str, v: &Value, now: i64) -> i64 {
    let t: Option<f64> = if k.starts_with("progress/") {
        match v.get("at") {
            Some(Value::Number(n)) => n.as_f64(),
            _ => None,
        }
    } else if let Some(key) = k.strip_prefix("rating/") {
        match st.get("ratedAt").and_then(|r| r.get(key)) {
            Some(Value::Number(n)) => n.as_f64().map(|x| x * 1000.0),
            _ => Some(0.0),
        }
    } else {
        None
    };
    match t {
        Some(t) if t > 0.0 && t <= now as f64 => t as i64,
        _ => now,
    }
}

fn put(meta: &mut Meta, k: &str, t: i64, h: String, dev: Option<&str>, pos: Option<f64>, dele: bool) {
    meta.seq += 1;
    let e = Entry { s: meta.seq, t, h, d: dele, dev: dev.filter(|d| !d.is_empty() && *d != LOCAL_DEV).map(|d| d.to_string()), p: pos };
    meta.e.insert(k.to_string(), e);
}

fn item_pos(k: &str, v: &Value) -> Option<f64> {
    if k.starts_with("item/") {
        v.get("pos").and_then(|p| p.as_f64())
    } else {
        None
    }
}

/// Record anything the state file has that the sidecar doesn't know yet. Returns the number of keys noted.
pub fn reconcile(st: &Value, meta: &mut Meta, now: i64, keep_t: bool) -> usize {
    let flat = flatten(st, meta);
    let mut n = 0;
    for (k, v) in &flat {
        let e = meta.e.get(k).cloned();
        let h = value_hash(v);
        if let Some(e) = &e {
            if !e.d && e.h == h {
                continue;
            }
        }
        let mut t = hint_ms(st, k, v, now);
        if let Some(e) = &e {
            if keep_t && !e.d {
                put(meta, k, e.t, h, e.dev.as_deref(), item_pos(k, v), false);
                n += 1;
                continue;
            }
            if t <= e.t {
                t = if e.d || t < e.t { now.max(e.t + 1) } else { e.t + 1 };
            }
        }
        put(meta, k, t, h, Some(LOCAL_DEV), item_pos(k, v), false);
        n += 1;
    }
    let gone: Vec<(String, i64)> = meta.e.iter().filter(|(k, e)| !e.d && !flat.contains_key(k.as_str())).map(|(k, e)| (k.clone(), e.t)).collect();
    for (k, t) in gone {
        put(meta, &k, now.max(t + 1), String::new(), Some(LOCAL_DEV), None, true);
        n += 1;
    }
    if n > 0 {
        compact(meta, now);
    }
    n
}

/// Drop old tombstones (and keep the sidecar bounded). Devices further behind than `floor` start over.
pub fn compact(meta: &mut Meta, now: i64) {
    let mut tombs: Vec<(i64, String)> = meta.e.iter().filter(|(_, e)| e.d).map(|(k, e)| (e.s, k.clone())).collect();
    tombs.sort();
    let mut drop: Vec<(i64, String)> = tombs.iter().filter(|(_, k)| now - meta.e[k.as_str()].t > TOMB_KEEP_MS).cloned().collect();
    let keep = tombs.len() - drop.len();
    let over = (keep as i64 - TOMB_MAX as i64).max(meta.e.len() as i64 - drop.len() as i64 - MAX_KEYS as i64).max(0) as usize;
    if over > 0 {
        let gone: HashSet<String> = drop.iter().map(|(_, k)| k.clone()).collect();
        let extra: Vec<(i64, String)> = tombs.iter().filter(|(_, k)| !gone.contains(k)).take(over).cloned().collect();
        drop.extend(extra);
    }
    for (s, k) in drop {
        meta.floor = meta.floor.max(s);
        meta.e.shift_remove(&k);
    }
    if meta.ids.len() > SEEN_IDS {
        let cut = meta.ids.len() - SEEN_IDS;
        meta.ids.drain(..cut);
    }
}

// ---------------------------------------------------------------- pull

pub fn pull(st: &Value, meta: &mut Meta, since: &str, now: i64, limit: i64, settled: bool) -> Value {
    if !settled {
        reconcile(st, meta, now, false);
    }
    let parsed = parse_cursor(meta, since);
    let reset = parsed.is_none();
    let seq = parsed.unwrap_or(0);
    if seq == meta.seq {
        return json!({"cursor": cursor_of(meta), "changes": [], "more": false, "serverTime": now});
    }
    let flat = flatten(st, meta);
    let mut todo: Vec<(i64, &String)> = meta.e.iter().filter(|(_, e)| e.s > seq && !(reset && e.d)).map(|(k, e)| (e.s, k)).collect();
    todo.sort();
    let limit = (if limit == 0 { MAX_PAGE } else { limit }).min(MAX_PAGE).max(1) as usize;
    let more = todo.len() > limit;
    let page = &todo[..todo.len().min(limit)];
    let mut changes: Vec<Value> = Vec::with_capacity(page.len());
    for (_, k) in page {
        let e = &meta.e[k.as_str()];
        let mut c = Map::new();
        c.insert("k".into(), json!(k));
        c.insert("t".into(), json!(e.t));
        if e.d {
            c.insert("del".into(), json!(true));
        } else {
            c.insert("v".into(), flat.get(k.as_str()).cloned().unwrap_or(Value::Null));
        }
        changes.push(Value::Object(c));
    }
    let upto = if more { page.last().map(|p| p.0).unwrap_or(meta.seq) } else { meta.seq };
    let mut out = json!({"cursor": format!("{}:{}", meta.epoch, upto), "changes": changes, "more": more, "serverTime": now});
    if reset {
        out["reset"] = json!(true);
    }
    out
}

// ---------------------------------------------------------------- push

fn explicit(p: &Value) -> bool {
    truthy(p.get("done")) || truthy(p.get("dismissed"))
}

fn with_watched(v: &Value) -> Value {
    let mut v = v.clone();
    if let Some(o) = v.as_object_mut() {
        o.insert("watched".into(), json!(true));
    }
    v
}

/// -> Some((value to store, timestamp)) or None to keep the current value. See the module comment.
fn merge_progress(cur: Option<&Value>, e: &Entry, inc: &Value, t: i64, dev: &str, reset: bool) -> Option<(Value, i64)> {
    let newer = t >= e.t;
    let cur = match cur {
        Some(c) if !e.d => c,
        _ => return if newer { Some((inc.clone(), t)) } else { None },
    };
    if reset || (!dev.is_empty() && e.dev.as_deref().unwrap_or(LOCAL_DEV) == dev) {
        return if newer { Some((inc.clone(), t)) } else { None };
    }
    if newer {
        if explicit(inc) {
            return Some((inc.clone(), t));
        }
        if explicit(cur) {
            if truthy(cur.get("done")) || truthy(cur.get("watched")) {
                return Some((with_watched(inc), t));
            }
            return Some((inc.clone(), t));
        }
        if num(inc.get("t")) >= num(cur.get("t")) {
            if truthy(cur.get("watched")) && !truthy(inc.get("watched")) {
                return Some((with_watched(inc), t));
            }
            return Some((inc.clone(), t));
        }
        return None;
    }
    // an older change arriving late (it was queued offline)
    if truthy(inc.get("done")) && !(truthy(cur.get("done")) || truthy(cur.get("watched"))) {
        return Some((with_watched(cur), e.t + 1));
    }
    if explicit(cur) || explicit(inc) {
        return None;
    }
    if num(inc.get("t")) > num(cur.get("t")) {
        let v = if truthy(cur.get("watched")) { with_watched(inc) } else { inc.clone() };
        return Some((v, e.t + 1));
    }
    None
}

fn has_prefix(k: &str) -> bool {
    PREFIXES.iter().any(|p| k.starts_with(p))
}

fn clean_change(c: &Value) -> Result<(String, Option<Value>, bool), &'static str> {
    if !c.is_object() {
        return Err("bad_change");
    }
    let k = match c.get("k").and_then(|k| k.as_str()) {
        Some(k) => k,
        None => return Err("bad_key"),
    };
    if !has_prefix(k) || k.chars().count() > MAX_KEY_LEN || k.chars().any(|ch| (ch as u32) < 32 || ch as u32 == 127) {
        return Err("bad_key");
    }
    if k.ends_with('/') && k.matches('/').count() == 1 {
        return Err("bad_key");
    }
    let dele = c.get("del") == Some(&Value::Bool(true));
    if dele {
        return Ok((k.to_string(), None, true));
    }
    let v = match c.get("v") {
        Some(Value::Null) | None => return Err("bad_value"),
        Some(v) => v.clone(),
    };
    if serde_json::to_string(&v).map(|s| s.len()).unwrap_or(usize::MAX) > MAX_VALUE_BYTES {
        return Err("too_big");
    }
    Ok((k.to_string(), Some(v), false))
}

fn check_value(k: &str, v: &Value) -> Result<(), &'static str> {
    if k.starts_with("progress/") {
        let ok = v.is_object() && ["t", "d"].iter().all(|f| matches!(v.get(*f), None | Some(Value::Number(_))));
        if !ok {
            return Err("bad_value");
        }
    } else if k.starts_with("rating/") {
        if !(is_int(v) && (1..=10).contains(&v.as_i64().unwrap_or(0))) {
            return Err("bad_value");
        }
    } else if k.starts_with("list/") {
        if !v.is_object() || k[5..].contains('/') {
            return Err("bad_value");
        }
    } else if k.starts_with("item/") {
        let (lid, key) = split_item(k);
        if !v.is_object() || lid.is_empty() || key.is_empty() {
            return Err("bad_value");
        }
    }
    Ok(())
}

fn obj_mut<'a>(st: &'a mut Value, name: &str) -> &'a mut Map<String, Value> {
    if !st.get(name).map(|v| v.is_object()).unwrap_or(false) {
        st[name] = json!({});
    }
    st.get_mut(name).and_then(|v| v.as_object_mut()).expect("object")
}

fn find_list(lists: &[Value], id: &str) -> Option<usize> {
    lists.iter().position(|l| py_str(l.get("id")) == id)
}

fn cid_of(c: &Value) -> Option<String> {
    match c.get("id") {
        Some(Value::String(s)) if !s.is_empty() => Some(truncate_chars(s, 80)),
        _ => None,
    }
}

/// Merge a device's queued changes into `st` (mutated in place). -> (response, state_changed)
pub fn push(st: &mut Value, meta: &mut Meta, body: &Value, now: i64) -> Result<(Value, bool), String> {
    if !st.is_object() {
        *st = json!({});
    }
    reconcile(st, meta, now, false);
    let changes = match body.get("changes") {
        Some(Value::Array(a)) if a.len() <= MAX_PUSH => a,
        _ => return Err(format!("Send up to {} changes at a time", MAX_PUSH)),
    };
    let dev = if truthy(body.get("device")) { truncate_chars(&py_str(body.get("device")), 64) } else { String::new() };
    // a device whose clock is off sends its own "now": every timestamp is shifted by the difference
    let mut shift: i64 = match body.get("clientTime") {
        Some(Value::Number(n)) if n.as_f64().unwrap_or(0.0) > 0.0 => now - n.as_f64().unwrap_or(0.0) as i64,
        _ => 0,
    };
    if shift.abs() < 5000 {
        shift = 0;
    }
    let mut seen: HashSet<String> = meta.ids.iter().cloned().collect();
    let mut flat = flatten(st, meta);
    let mut lists: Vec<Value> = match st.get("lists") {
        Some(Value::Array(a)) => a.clone(),
        _ => vec![],
    };
    let mut pos: HashMap<String, f64> = flat.iter().filter(|(k, _)| k.starts_with("item/")).map(|(k, v)| (k.clone(), num(v.get("pos")))).collect();
    let mut order: HashMap<String, Value> = HashMap::new();
    for l in &lists {
        let lid = py_str(l.get("id"));
        if let Some(v) = flat.get(&format!("list/{}", lid)) {
            order.insert(lid, v.get("order").cloned().unwrap_or(json!(0)));
        }
    }
    let mut touched: HashSet<String> = HashSet::new();
    let mut relist = false;
    let (mut applied, mut duplicate) = (0i64, 0i64);
    let mut superseded: Vec<Value> = vec![];
    let mut rejected: Vec<Value> = vec![];
    let mut dirty = false;

    fn lost(c: &Value, k: &str, meta: &Meta, flat: &IndexMap<String, Value>) -> Value {
        let mut r = Map::new();
        r.insert("k".into(), json!(k));
        r.insert("t".into(), json!(meta.e.get(k).map(|e| e.t).unwrap_or(0)));
        if let Some(Value::String(id)) = c.get("id") {
            r.insert("id".into(), json!(truncate_chars(id, 80)));
        }
        match flat.get(k) {
            Some(v) => r.insert("v".into(), v.clone()),
            None => r.insert("del".into(), json!(true)),
        };
        Value::Object(r)
    }
    fn rej(c: &Value, why: &str, flat: &IndexMap<String, Value>) -> Value {
        let mut r = Map::new();
        r.insert("reason".into(), json!(why));
        if c.is_object() {
            for f in ["id", "k"] {
                if let Some(Value::String(s)) = c.get(f) {
                    r.insert(f.into(), json!(truncate_chars(s, MAX_KEY_LEN)));
                }
            }
            if let Some(Value::String(k)) = c.get("k") {
                if has_prefix(k) {
                    match flat.get(k.as_str()) {
                        Some(v) => r.insert("v".into(), v.clone()),
                        None => r.insert("del".into(), json!(true)),
                    };
                }
            }
        }
        Value::Object(r)
    }

    for c in changes {
        macro_rules! reject {
            ($why:expr) => {{
                rejected.push(rej(c, $why, &flat));
                continue;
            }};
        }
        macro_rules! remember {
            ($cid:expr) => {{
                if let Some(id) = &$cid {
                    seen.insert(id.clone());
                    meta.ids.push(id.clone());
                }
            }};
        }
        let (k, v, dele) = match clean_change(c) {
            Ok(x) => x,
            Err(why) => reject!(why),
        };
        let cid = cid_of(c);
        if dele && k == format!("list/{}", DEFAULT_LIST) {
            reject!("default_list");
        }
        if let Some(id) = &cid {
            if seen.contains(id) {
                // sent before (the reply got lost): don't apply twice, but say so if something else has won since
                duplicate += 1;
                let differs = match (&v, flat.get(&k)) {
                    (Some(v), Some(f)) => !py_eq(f, v),
                    (Some(_), None) => true,
                    _ => false,
                };
                if flat.contains_key(&k) == dele || (!dele && differs) {
                    superseded.push(lost(c, &k, meta, &flat));
                }
                continue;
            }
        }
        let t = match c.get("t") {
            Some(Value::Number(n)) if n.as_f64().unwrap_or(0.0) > 0.0 => n.as_f64().unwrap_or(0.0) as i64,
            _ => reject!("bad_time"),
        };
        let t = t + shift;
        if t > now + FUTURE_CLAMP_MS {
            reject!("future");
        }
        let t = t.min(now);
        if let Some(v) = &v {
            if let Err(why) = check_value(&k, v) {
                reject!(why);
            }
        }
        let e = meta.e.get(&k).cloned();
        let mut store: Value = v.clone().unwrap_or(Value::Null);
        let mut when = t;
        if k.starts_with("progress/") && !dele && e.is_some() {
            let en = e.as_ref().expect("entry");
            match merge_progress(flat.get(&k), en, &store, t, &dev, c.get("reset") == Some(&Value::Bool(true))) {
                Some((s, w)) => {
                    store = s;
                    when = w;
                }
                None => {
                    superseded.push(lost(c, &k, meta, &flat));
                    remember!(cid);
                    continue;
                }
            }
        } else if let Some(en) = &e {
            let h = if dele { String::new() } else { value_hash(&store) };
            if t < en.t || (t == en.t && h <= en.h) {
                if !(t == en.t && h == en.h) {
                    superseded.push(lost(c, &k, meta, &flat));
                } else {
                    duplicate += 1;
                }
                remember!(cid);
                continue;
            }
        } else if meta.e.len() >= MAX_KEYS {
            reject!("full");
        }
        // ---- apply to the state
        let (kind, rest) = match k.find('/') {
            Some(i) => (&k[..i], &k[i + 1..]),
            None => (k.as_str(), ""),
        };
        match kind {
            "progress" => {
                let d = obj_mut(st, "progress");
                if dele {
                    d.shift_remove(rest);
                } else {
                    d.insert(rest.to_string(), store.clone());
                }
            }
            "rating" => {
                if dele {
                    obj_mut(st, "ratings").shift_remove(rest);
                    obj_mut(st, "ratedAt").shift_remove(rest);
                } else {
                    obj_mut(st, "ratings").insert(rest.to_string(), store.clone());
                    obj_mut(st, "ratedAt").insert(rest.to_string(), json!(when.div_euclid(1000)));
                }
            }
            "like" | "play" | "pref" => {
                let name = match kind {
                    "like" => "likes",
                    "play" => "plays",
                    _ => "prefs",
                };
                let d = obj_mut(st, name);
                if dele {
                    d.shift_remove(rest);
                } else {
                    d.insert(rest.to_string(), store.clone());
                }
            }
            "list" => {
                let found = find_list(&lists, rest);
                if dele {
                    if let Some(i) = found {
                        lists.remove(i);
                        let gone: Vec<String> = pos.keys().filter(|x| split_item(x).0 == rest).cloned().collect();
                        for ik in gone {
                            pos.remove(&ik);
                            flat.shift_remove(&ik);
                        }
                    }
                } else {
                    let i = match found {
                        Some(i) => i,
                        None => {
                            if lists.len() >= MAX_LISTS {
                                reject!("full");
                            }
                            lists.push(json!({"id": rest, "items": []}));
                            lists.len() - 1
                        }
                    };
                    let count = lists.len();
                    let l = &mut lists[i];
                    let title = if truthy(store.get("title")) { truncate_chars(&py_str(store.get("title")), 40) } else { String::new() };
                    l["title"] = json!(if title.is_empty() { "Untitled list".to_string() } else { title });
                    l["subtitle"] = json!(if truthy(store.get("subtitle")) { truncate_chars(&py_str(store.get("subtitle")), 80) } else { String::new() });
                    l["showOnHome"] = json!(store.get("showOnHome") == Some(&Value::Bool(true)));
                    for flag in ["prioList", "noRecs"] {
                        if store.get(flag) == Some(&Value::Bool(true)) {
                            l[flag] = json!(true);
                        } else if let Some(o) = l.as_object_mut() {
                            o.shift_remove(flag);
                        }
                    }
                    let ord = if store.get("order").is_some() {
                        fnum(num(store.get("order")))
                    } else {
                        order.get(rest).cloned().unwrap_or_else(|| fnum(count as f64))
                    };
                    order.insert(rest.to_string(), ord.clone());
                    store = list_meta_value(&lists[i], ord);
                }
                relist = true;
            }
            _ => {
                // item/<list>/<title>
                let (lid, key) = split_item(&k);
                let li = match find_list(&lists, &lid) {
                    Some(i) => i,
                    None => {
                        let le = meta.e.get(&format!("list/{}", lid));
                        if dele || le.map(|le| le.d && le.t >= t).unwrap_or(false) {
                            // the list was deleted: nothing to add to / remove from
                            superseded.push(lost(c, &k, meta, &flat));
                            remember!(cid);
                            continue;
                        }
                        reject!("no_list");
                    }
                };
                if !lists[li].get("items").map(|x| x.is_array()).unwrap_or(false) {
                    lists[li]["items"] = json!([]);
                }
                let items = lists[li]["items"].as_array_mut().expect("items");
                let old = items.iter().position(|i| i.get("key").and_then(|x| x.as_str()) == Some(key.as_str()));
                if dele {
                    if let Some(o) = old {
                        items.remove(o);
                    }
                    pos.remove(&k);
                } else {
                    if old.is_none() && items.len() >= MAX_LIST_ITEMS {
                        reject!("full");
                    }
                    let mut added = num(store.get("added")) as i64;
                    if added == 0 {
                        added = when.div_euclid(1000);
                    }
                    let prio = store.get("prio") == Some(&Value::Bool(true));
                    let mut it = Map::new();
                    it.insert("key".into(), json!(key));
                    it.insert("added".into(), json!(added));
                    if prio {
                        it.insert("prio".into(), json!(true));
                    }
                    match old {
                        Some(o) => items[o] = Value::Object(it),
                        None => items.push(Value::Object(it)),
                    }
                    let p = if is_num(store.get("pos")) {
                        num(store.get("pos"))
                    } else {
                        items.iter().map(|i| pos.get(&item_key(&lid, &py_str(i.get("key")))).copied().unwrap_or(0.0)).fold(f64::INFINITY, f64::min) - 1.0
                    };
                    pos.insert(k.clone(), p);
                    let mut s = Map::new();
                    s.insert("added".into(), json!(added));
                    s.insert("pos".into(), fnum(p));
                    if prio {
                        s.insert("prio".into(), json!(true));
                    }
                    store = Value::Object(s);
                }
                touched.insert(lid);
            }
        }
        if dele {
            flat.shift_remove(&k);
            put(meta, &k, when, String::new(), Some(&dev), None, true);
        } else {
            let p = if kind == "item" { store.get("pos").and_then(|p| p.as_f64()) } else { None };
            let h = value_hash(&store);
            flat.insert(k.clone(), store);
            put(meta, &k, when, h, Some(&dev), p, false);
        }
        applied += 1;
        dirty = true;
        remember!(cid);
    }

    // put the titles in pos order (ties: key, so everyone agrees)
    for lid in &touched {
        if let Some(i) = find_list(&lists, lid) {
            if let Some(items) = lists[i]["items"].as_array_mut() {
                items.sort_by(|a, b| {
                    let (ka, kb) = (py_str(a.get("key")), py_str(b.get("key")));
                    let (pa, pb) = (pos.get(&item_key(lid, &ka)).copied().unwrap_or(0.0), pos.get(&item_key(lid, &kb)).copied().unwrap_or(0.0));
                    pa.partial_cmp(&pb).unwrap_or(std::cmp::Ordering::Equal).then(ka.cmp(&kb))
                });
            }
        }
    }
    if relist {
        // "My List" first, the rest by order
        lists.sort_by(|a, b| {
            let (ia, ib) = (py_str(a.get("id")), py_str(b.get("id")));
            let (oa, ob) = (order.get(&ia).map(|v| num(Some(v))).unwrap_or(1e9), order.get(&ib).map(|v| num(Some(v))).unwrap_or(1e9));
            (ia != DEFAULT_LIST).cmp(&(ib != DEFAULT_LIST)).then(oa.partial_cmp(&ob).unwrap_or(std::cmp::Ordering::Equal)).then(ia.cmp(&ib))
        });
    }
    st["lists"] = Value::Array(lists);
    if dirty {
        reconcile(st, meta, now, true); // cascades (titles of a deleted list, renumbering)
    }
    compact(meta, now);
    Ok((
        json!({"ok": true, "head": cursor_of(meta), "applied": applied, "superseded": superseded,
               "duplicate": duplicate, "rejected": rejected, "serverTime": now}),
        dirty,
    ))
}

// ---------------------------------------------------------------- files + locking

fn file_sig(f: &Path) -> String {
    match std::fs::metadata(f) {
        Ok(m) => {
            let ns = m.modified().ok().and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok()).map(|d| d.as_nanos()).unwrap_or(0);
            format!("{}:{}", ns, m.len())
        }
        Err(_) => String::new(),
    }
}

enum Op<'a> {
    Pull(&'a str, i64),
    Push(&'a Value),
}

fn run(data: &Path, pid: &str, op: Op) -> Result<Value, String> {
    let f = match state::state_file(data, pid) {
        Some(f) if state::load_profiles(data).iter().any(|p| p.get("id").and_then(|v| v.as_str()) == Some(pid)) => f,
        _ => return Err("Unknown profile".into()),
    };
    let dir = data.join("sync");
    let mf = dir.join(format!("{}.json", pid));
    let now_ms = (now() * 1000.0) as i64;
    let _l = state::lock();
    let mut st = state::get_state(data, pid);
    // the parsed sidecar is kept between requests (20k keys take longer to parse than to answer an idle pull);
    // it is used only if the file is exactly what we last wrote or read
    let msig = file_sig(&mf);
    let kept = meta_cache().lock().unwrap_or_else(|e| e.into_inner()).remove(&mf);
    let mut meta = match kept {
        Some((sig, m)) if !msig.is_empty() && sig == msig => m,
        _ => ensure_meta(&if mf.exists() { read_json(&mf) } else { Value::Null }),
    };
    let before = (meta.seq, meta.floor, meta.ids.len());
    let was = meta.sig.clone();
    let settled = was.is_some() && was.as_deref() == Some(file_sig(&f).as_str());
    let (out, dirty) = match op {
        Op::Pull(since, limit) => (pull(&st, &mut meta, since, now_ms, limit, settled), false),
        Op::Push(body) => push(&mut st, &mut meta, body, now_ms)?,
    };
    if dirty {
        state::save_synced_state(data, pid, &mut st).map_err(|e| e.to_string())?;
    }
    meta.sig = Some(file_sig(&f));
    if dirty || meta.sig != was || before != (meta.seq, meta.floor, meta.ids.len()) || !mf.exists() {
        let _ = std::fs::create_dir_all(&dir);
        let tmp = dir.join(format!("{}.json.tmp", pid));
        let text = serde_json::to_string(&meta_value(&meta)).unwrap_or_else(|_| "{}".into());
        // writing a big sidecar (and the state file beside it) churns several MB of heap that no answer accounts for:
        // let memtune give it back like it does after a big answer
        crate::memtune::note(text.len() * 2);
        if std::fs::write(&tmp, text).is_ok() {
            let _ = std::fs::rename(&tmp, &mf);
        }
    }
    let sig = file_sig(&mf);
    if !sig.is_empty() {
        meta_cache().lock().unwrap_or_else(|e| e.into_inner()).insert(mf, (sig, meta));
    }
    Ok(out)
}

fn meta_cache() -> &'static std::sync::Mutex<std::collections::HashMap<std::path::PathBuf, (String, Meta)>> {
    static C: std::sync::OnceLock<std::sync::Mutex<std::collections::HashMap<std::path::PathBuf, (String, Meta)>>> = std::sync::OnceLock::new();
    C.get_or_init(|| std::sync::Mutex::new(std::collections::HashMap::new()))
}

pub fn sync_pull(data: &Path, pid: &str, since: &str, limit: i64) -> Result<Value, String> {
    run(data, pid, Op::Pull(since, limit))
}

pub fn sync_push(data: &Path, pid: &str, body: &Value) -> Result<Value, String> {
    if !body.is_object() {
        return Err("Expected {changes: [...]}".into());
    }
    run(data, pid, Op::Push(body))
}


// ---- HTTP endpoints (plugged in through routes.rs) ----

pub fn endpoints(c: &crate::routes::Ctx) -> Option<crate::http::Resp> {
    if !(c.path == "/api/sync" && (c.get() || c.post())) {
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
    let (app, req, a, path, can_manage) = (c.app, c.req, c.a, c.path, c.can_manage);
    let (owner, p) = (c.owner.clone(), c.p.clone());
    if c.get() {
        if path == "/api/sync" {
            // other devices: what changed since my cursor?
            let lim = qs_first(&req.query, "limit");
            let lim: i64 = if lim.is_empty() { 0 } else { lim.trim().parse().map_err(|_| "limit must be a number".to_string())? };
            let mut out = sync_pull(&app.data, &p, &qs_first(&req.query, "since"), lim)?;
            if qs_first(&req.query, "portable") == "1" {
                // roaming profiles: only what travels between servers (server/handoff.py is_portable)
                if let Some(ch) = out.get("changes").and_then(|v| v.as_array()).cloned() {
                    out["changes"] = Value::Array(ch.into_iter().filter(|c| crate::handoff::is_portable(c.get("k"))).collect());
                }
                out["portable"] = json!(true);
            }
            return Ok(Resp::json(&out, 200));
        }
    }
    if c.post() {
        if path == "/api/sync" {
            // other devices: here is what I changed (maybe offline)
            if req.body.len() > 4_000_000 {
                return Err("Too big".into());
            }
            return Ok(Resp::json(&sync_push(&app.data, &p, &crate::body_json(req, 4_000_000)?)?, 200));
        }
    }
    Err("Unknown endpoint".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hashes_match_python() {
        // values from server/sync.py's _h()
        assert_eq!(value_hash(&json!({"t": 1.5, "d": 10, "at": 123})), "3fc154076a59");
        assert_eq!(value_hash(&json!(7)), "902ba3cda188");
        assert_eq!(value_hash(&json!({"added": 5, "pos": 0.0, "prio": true})), "a11a08c40721");
        assert_eq!(value_hash(&json!({"title": "Später ✓", "subtitle": "", "showOnHome": false, "order": 1})), "302e05ef821b");
        assert_eq!(value_hash(&json!([1e16, 1.5e-5, 0.0001, 123456789.125, "a\"b\n"])), "5e4db7a93e4a");
    }

    #[test]
    fn python_float_repr() {
        assert_eq!(py_float(1.0), "1.0");
        assert_eq!(py_float(0.5), "0.5");
        assert_eq!(py_float(1e16), "1e+16");
        assert_eq!(py_float(1.5e-5), "1.5e-05");
        assert_eq!(py_float(-2.5e20), "-2.5e+20");
    }

    #[test]
    fn progress_furthest_wins_across_devices() {
        let mut st = json!({"lists": [{"id": "mylist", "title": "My List", "items": []}]});
        let mut meta = new_meta();
        let now = 1_800_000_000_000i64;
        let a = json!({"device": "a", "changes": [{"id": "1", "k": "progress/x.mkv", "v": {"t": 500, "d": 1000, "at": now - 2000}, "t": now - 2000}]});
        let (r, dirty) = push(&mut st, &mut meta, &a, now).unwrap();
        assert!(dirty && r["applied"] == 1);
        let b = json!({"device": "b", "changes": [{"id": "2", "k": "progress/x.mkv", "v": {"t": 100, "d": 1000, "at": now - 1000}, "t": now - 1000}]});
        let (r, _) = push(&mut st, &mut meta, &b, now).unwrap();
        assert_eq!(r["applied"], 0);
        assert_eq!(r["superseded"][0]["v"]["t"], 500);
        assert_eq!(st["progress"]["x.mkv"]["t"], 500);
        // replay is a duplicate
        let (r, _) = push(&mut st, &mut meta, &a, now).unwrap();
        assert_eq!(r["duplicate"], 1);
    }

    #[test]
    fn two_devices_adding_to_one_list_both_survive() {
        let mut st = json!({"lists": [{"id": "mylist", "title": "My List", "items": []}]});
        let mut meta = new_meta();
        let now = 1_800_000_000_000i64;
        for (dev, key) in [("a", "tmdb:movie:1"), ("b", "tmdb:movie:2")] {
            let body = json!({"device": dev, "changes": [{"k": format!("item/mylist/{}", key), "v": {"added": 5}, "t": now - 10}]});
            let (r, _) = push(&mut st, &mut meta, &body, now).unwrap();
            assert_eq!(r["applied"], 1, "{}", r);
        }
        assert_eq!(st["lists"][0]["items"].as_array().unwrap().len(), 2);
        let out = pull(&st, &mut meta, "", now, 0, false);
        assert_eq!(out["reset"], true);
        assert!(out["changes"].as_array().unwrap().iter().any(|c| c["k"] == "item/mylist/tmdb:movie:2"));
    }
}
