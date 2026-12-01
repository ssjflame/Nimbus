//! Title requests: anyone signed in can ask for a film or show the server doesn't have yet.
//! Port of server/titlerequests.py - same DATA/requests.json, same answers.
#![allow(dead_code)]
use crate::accounts::Auth;
use crate::http::{Req, Resp};
use crate::util::*;
use crate::App;
use regex::Regex;
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard, OnceLock};

const STATUSES: [&str; 4] = ["pending", "approved", "declined", "available"];
const DEFAULT_LIMIT: i64 = 10;
const MAX_LIMIT: i64 = 100;
const MAX_REQUESTS: usize = 2000;
const NEWS_DAYS: f64 = 14.0;

struct RequestError {
    code: u16,
    msg: String,
}

fn fail<T>(code: u16, msg: &str) -> Result<T, RequestError> {
    Err(RequestError { code, msg: msg.to_string() })
}

/// Title, year and poster for a requested title ({"title", "year", "poster"}), from the TMDB cache. The catalogue
/// module registers this; without it the page's own title / year / poster are used (as when TMDB can't be reached).
pub type DetailsFn = fn(&App, &str, i64) -> Option<Value>;
static DETAILS: OnceLock<DetailsFn> = OnceLock::new();

pub fn set_details(f: DetailsFn) {
    let _ = DETAILS.set(f);
}

/// Straight from the shared TMDB cache (what the Python server's _request_details does).
fn default_details(app: &App, kind: &str, tid: i64) -> Option<Value> {
    static T: OnceLock<std::sync::Arc<crate::tmdb::Tmdb>> = OnceLock::new();
    let t = T.get_or_init(|| crate::tmdb::Tmdb::new(app.data.clone(), app.config.clone()));
    let d = t.cached(&format!("/{}/{}", if kind == "show" { "tv" } else { "movie" }, tid), &[], 7.0 * 86400.0).ok()?;
    if !d.is_object() || !truthy(d.get("id")) {
        return None;
    }
    let date = [d.get("release_date"), d.get("first_air_date")].into_iter().flatten().filter_map(|v| v.as_str()).find(|s| !s.is_empty()).unwrap_or("").to_string();
    let head: String = date.chars().take(4).collect();
    let year: Option<i64> = if head.len() == 4 && head.bytes().all(|c| c.is_ascii_digit()) { head.parse().ok() } else { None };
    let title = [d.get("title"), d.get("name")].into_iter().flatten().filter_map(|v| v.as_str()).find(|s| !s.is_empty()).unwrap_or("").to_string();
    let base = std::env::var("TMDB_IMG").ok().filter(|s| !s.is_empty()).unwrap_or_else(|| "https://image.tmdb.org/t/p/".to_string());
    let poster: Option<String> = d.get("poster_path").and_then(|p| p.as_str()).filter(|p| !p.is_empty()).map(|p| format!("{}w342{}", base, p));
    Some(json!({"title": title, "year": year, "poster": poster, "adult": truthy(d.get("adult"))}))
}

struct Store {
    file: Option<PathBuf>,
    mtime: Option<std::time::SystemTime>,
    data: Option<Value>,
}

fn store() -> MutexGuard<'static, Store> {
    static S: OnceLock<Mutex<Store>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(Store { file: None, mtime: None, data: None })).lock().unwrap_or_else(|e| e.into_inner())
}

pub fn init(data_dir: &std::path::Path) {
    let mut s = store();
    s.file = Some(data_dir.join("requests.json"));
    s.mtime = None;
    s.data = None;
}

fn blank() -> Value {
    json!({"requests": [], "settings": {"limit": DEFAULT_LIMIT}, "seq": 0, "outbox": []})
}

fn mtime_of(s: &Store) -> Option<std::time::SystemTime> {
    s.file.as_ref().and_then(|f| std::fs::metadata(f).ok()).and_then(|m| m.modified().ok())
}

fn load(s: &mut Store) -> &mut Value {
    let m = mtime_of(s);
    if s.data.is_none() || s.mtime != m {
        let mut d = blank();
        if let (Some(_), Some(f)) = (m, &s.file) {
            if let Some(raw) = std::fs::read(f).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()) {
                if raw.is_object() {
                    let reqs: Vec<Value> = raw.get("requests").and_then(|r| r.as_array()).cloned().unwrap_or_default().into_iter().filter(|r| r.is_object() && truthy(r.get("id"))).collect();
                    d["requests"] = json!(reqs);
                    if let Some(st) = raw.get("settings").and_then(|x| x.as_object()) {
                        for (k, v) in st {
                            d["settings"][k.as_str()] = v.clone();
                        }
                    }
                    d["seq"] = json!(raw.get("seq").and_then(|x| x.as_i64()).unwrap_or(0));
                    let ob: Vec<Value> = raw.get("outbox").and_then(|r| r.as_array()).cloned().unwrap_or_default().into_iter().filter(|o| o.is_object() && truthy(o.get("id")) && o.get("targets").map(|t| t.is_object()).unwrap_or(false)).collect();
                    d["outbox"] = json!(ob);
                }
            }
        }
        s.mtime = m;
        s.data = Some(d);
    }
    s.data.as_mut().expect("data")
}

fn num(v: Option<&Value>) -> f64 {
    v.and_then(|x| x.as_f64()).unwrap_or(0.0)
}

fn status_of(r: &Value) -> &str {
    r.get("status").and_then(|s| s.as_str()).unwrap_or("")
}

fn save(s: &mut Store) {
    let file = match &s.file {
        Some(f) => f.clone(),
        None => return,
    };
    if let Some(d) = s.data.as_mut() {
        let total = d["requests"].as_array().map(|a| a.len()).unwrap_or(0);
        if total > MAX_REQUESTS {
            let mut closed: Vec<(f64, String)> = d["requests"]
                .as_array()
                .map(|a| a.iter().filter(|r| matches!(status_of(r), "declined" | "available")).map(|r| (num(r.get("updated")), py_str(r.get("id")))).collect())
                .unwrap_or_default();
            closed.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
            let drop: HashSet<String> = closed.into_iter().take(total - MAX_REQUESTS).map(|x| x.1).collect();
            if let Some(a) = d["requests"].as_array_mut() {
                a.retain(|r| !drop.contains(&py_str(r.get("id"))));
            }
        }
        let mut name = file.file_name().map(|x| x.to_string_lossy().into_owned()).unwrap_or_default();
        name.push_str(".tmp");
        let tmp = file.with_file_name(name);
        if let Some(p) = file.parent() {
            let _ = std::fs::create_dir_all(p);
        }
        if std::fs::write(&tmp, serde_json::to_string(&*d).unwrap_or_else(|_| "{}".into())).is_ok() {
            let _ = std::fs::rename(&tmp, &file);
        }
    }
    s.mtime = mtime_of(s);
}

fn limit_of(d: &Value) -> i64 {
    match d["settings"].get("limit") {
        Some(Value::Number(n)) => {
            let v = n.as_i64().or_else(|| n.as_f64().map(|f| f.trunc() as i64)).unwrap_or(0);
            (if v == 0 { DEFAULT_LIMIT } else { v }).clamp(1, MAX_LIMIT)
        }
        Some(Value::String(s)) if !s.is_empty() => s.trim().parse::<i64>().map(|v| v.clamp(1, MAX_LIMIT)).unwrap_or(DEFAULT_LIMIT),
        _ => DEFAULT_LIMIT,
    }
}

// ---------------------------------------------------------------- who is asking
/// May this request approve / decline (i.e. add things to the server)?
pub fn can_approve(app: &App, req: &Req, a: &Auth) -> bool {
    if !a.active {
        return crate::features::legacy_manage(app, req);
    }
    // like Python: the account's approveRequests permission on this device (owner / admin, or granted to a member)
    a.user.is_some() && a.can("approveRequests")
}

/// (key, display name) for the requester.
fn who(app: &App, a: &Auth, pid: &str) -> Result<(String, String), RequestError> {
    if a.active {
        return match &a.user {
            None => fail(401, "Sign in first."),
            Some(u) => Ok((format!("u:{}", u.id), if u.name.is_empty() { "Someone".to_string() } else { u.name.clone() })),
        };
    }
    let prof = crate::state::load_profiles(&app.data).into_iter().find(|p| !pid.is_empty() && p.get("id").and_then(|i| i.as_str()) == Some(pid));
    match prof {
        None => fail(400, "Pick a profile first."),
        Some(p) => {
            let name = if truthy(p.get("name")) { py_str(p.get("name")) } else { "Someone".to_string() };
            Ok((format!("p:{}", py_str(p.get("id"))), name))
        }
    }
}

// ---------------------------------------------------------------- library matching
type Owned = HashMap<(String, i64), BTreeSet<i64>>;

fn int_strict(v: Option<&Value>) -> Option<i64> {
    match v {
        Some(Value::Number(n)) if n.is_i64() || n.is_u64() => n.as_i64(),
        _ => None,
    }
}

fn int_loose(v: Option<&Value>) -> Option<i64> {
    match v {
        Some(Value::Number(n)) => n.as_i64().or_else(|| n.as_f64().map(|f| f.trunc() as i64)),
        Some(Value::String(s)) => s.trim().parse::<i64>().ok(),
        _ => None,
    }
}

/// {(kind, tmdbId): seasons you have (empty for films)} for everything playable in the library.
fn owned(titles: &[Value]) -> Owned {
    let mut out: Owned = HashMap::new();
    for t in titles {
        if !truthy(t.get("tmdbId")) || t.get("available") == Some(&Value::Bool(false)) {
            continue;
        }
        let kind = if t.get("type").and_then(|x| x.as_str()) == Some("show") { "show" } else { "movie" };
        if kind == "show" && !(truthy(t.get("episodes")) || truthy(t.get("seasons"))) {
            continue;
        }
        let tid = match int_loose(t.get("tmdbId")) {
            Some(n) => n,
            None => continue,
        };
        let seasons = out.entry((kind.to_string(), tid)).or_default();
        if kind == "show" {
            if truthy(t.get("seasons")) {
                for s in t.get("seasons").and_then(|x| x.as_array()).cloned().unwrap_or_default() {
                    if let Some(n) = int_strict(Some(&s)) {
                        seasons.insert(n);
                    }
                }
            } else {
                for e in t.get("episodes").and_then(|x| x.as_array()).cloned().unwrap_or_default() {
                    if let Some(n) = int_strict(e.get("season")) {
                        seasons.insert(n);
                    }
                }
            }
        }
    }
    out
}

fn seasons_list(r: &Value) -> Option<Vec<i64>> {
    r.get("seasons").and_then(|s| s.as_array()).map(|a| a.iter().filter_map(|x| x.as_i64()).collect())
}

fn fulfilled(r: &Value, own: &Owned) -> bool {
    let key = (py_str(r.get("kind")), r.get("tmdbId").and_then(|x| x.as_i64()).unwrap_or(0));
    let have = match own.get(&key) {
        Some(h) => h,
        None => return false,
    };
    match seasons_list(r) {
        None => true,
        Some(want) => want.is_empty() || want.iter().all(|s| have.contains(s)),
    }
}

fn now_ms() -> i64 {
    (now() * 1000.0) as i64
}

/// Library scan hook: flip open requests to "available" when their title (and wanted seasons) are in the library.
pub fn on_scan(titles: &[Value]) -> usize {
    let mut s = store();
    let d = load(&mut s);
    let any_open = d["requests"].as_array().map(|a| a.iter().any(|r| matches!(status_of(r), "pending" | "approved"))).unwrap_or(false);
    if !any_open {
        return 0;
    }
    let own = owned(titles);
    let t = now_ms();
    let mut n = 0;
    if let Some(a) = d["requests"].as_array_mut() {
        for r in a.iter_mut() {
            if matches!(status_of(r), "pending" | "approved") && fulfilled(r, &own) {
                r["status"] = json!("available");
                r["updated"] = json!(t);
                r["availableAt"] = json!(t);
                r["seen"] = json!([]);
                n += 1;
            }
        }
    }
    if n > 0 {
        save(&mut s);
    }
    n
}

fn library_titles(app: &App) -> Vec<Value> {
    app.lib.scan_shared()["titles"].as_array().cloned().unwrap_or_default()
}

fn reconcile(app: &App) {
    let open = {
        let mut s = store();
        load(&mut s)["requests"].as_array().map(|a| a.iter().any(|r| matches!(status_of(r), "pending" | "approved"))).unwrap_or(false)
    };
    if open {
        on_scan(&library_titles(app));
    }
}

// ---------------------------------------------------------------- views
fn by_list(r: &Value) -> Vec<Value> {
    r.get("by").and_then(|b| b.as_array()).cloned().unwrap_or_default()
}

fn asked_by(r: &Value, who: &str) -> bool {
    by_list(r).iter().any(|b| b.get("who").and_then(|w| w.as_str()) == Some(who))
}

fn public(r: &Value, who: &str, approver: bool) -> Value {
    let by_all = by_list(r);
    let mine = asked_by(r, who);
    let by: Vec<Value> = by_all
        .iter()
        .filter(|b| approver || b.get("who").and_then(|w| w.as_str()) == Some(who))
        .map(|b| json!({"name": b.get("name"), "note": b.get("note").cloned().unwrap_or(json!("")), "t": b.get("t"), "me": b.get("who").and_then(|w| w.as_str()) == Some(who)}))
        .collect();
    let tid = r.get("tmdbId").and_then(|x| x.as_i64()).unwrap_or(0);
    let kind = py_str(r.get("kind"));
    let status = status_of(r).to_string();
    let wanted = by_all.len() as i64;
    let others = wanted - if mine { 1 } else { 0 };
    let mut out = json!({"id": r.get("id"), "key": format!("tmdb:{}:{}", kind, tid), "tmdbId": r.get("tmdbId"), "kind": kind,
        "title": r.get("title").cloned().unwrap_or(json!("")), "year": r.get("year"), "poster": r.get("poster"), "seasons": r.get("seasons"),
        "status": status, "created": r.get("created"), "updated": r.get("updated"), "mine": mine,
        "by": by, "wanted": wanted, "others": others});
    if truthy(r.get("reason")) {
        out["reason"] = r["reason"].clone();
    }
    if let Some(rel) = r.get("release").filter(|x| x.is_object()) {
        // a release the requester picked in Prowlarr: approvers can send it in one click
        let mut o = json!({"title": rel.get("title").cloned().unwrap_or(json!("")), "size": rel.get("size"), "seeders": rel.get("seeders"),
            "indexer": rel.get("indexer").cloned().unwrap_or(json!(""))});
        if approver {
            o["magnet"] = rel.get("magnet").cloned().unwrap_or(json!(""));
            o["hasFile"] = json!(truthy(rel.get("dl")));
            o["by"] = rel.get("by").cloned().unwrap_or(json!(""));
        }
        out["release"] = o;
    }
    if approver && truthy(r.get("decidedBy")) {
        out["decidedBy"] = r["decidedBy"].clone();
    }
    if status == "available" && mine {
        let at = if truthy(r.get("availableAt")) { num(r.get("availableAt")) } else { num(r.get("updated")) };
        out["availableAt"] = if truthy(r.get("availableAt")) { r["availableAt"].clone() } else if truthy(r.get("updated")) { r["updated"].clone() } else { json!(0) };
        out["fresh"] = json!((now() * 1000.0 - at) < NEWS_DAYS * 86400.0 * 1000.0);
        let seen = r.get("seen").and_then(|x| x.as_array()).map(|a| a.iter().any(|w| w.as_str() == Some(who))).unwrap_or(false);
        out["unseen"] = json!(!seen);
    }
    out
}

fn listing(app: &App, req: &Req, a: &Auth, pid: &str) -> Result<Value, RequestError> {
    reconcile(app);
    let approver = can_approve(app, req, a);
    let who_key = match who(app, a, pid) {
        Ok((w, _)) => w,
        Err(e) => {
            if !approver {
                return Err(e);
            }
            String::new()
        }
    };
    let mut s = store();
    let d = load(&mut s);
    let all: Vec<Value> = d["requests"].as_array().cloned().unwrap_or_default();
    let mut rows: Vec<&Value> = all.iter().filter(|r| approver || asked_by(r, &who_key)).collect();
    rows.sort_by(|x, y| num(y.get("updated")).partial_cmp(&num(x.get("updated"))).unwrap_or(std::cmp::Ordering::Equal));
    let mut out: Vec<Value> = rows.iter().map(|r| public(r, &who_key, approver)).collect();
    if !who_key.is_empty() {
        // where my requests went: this server and / or linked servers
        let mut boxes: Vec<Value> = d["outbox"].as_array().map(|a| a.iter().filter(|o| o["who"] == json!(who_key)).cloned().collect()).unwrap_or_default();
        for (row, r) in out.iter_mut().zip(rows.iter()) {
            if row["mine"] == json!(true) {
                let pos = boxes.iter().position(|o| o["kind"] == r["kind"] && o["tmdbId"] == r["tmdbId"]);
                let o = pos.map(|i| boxes.remove(i));
                *row = out_public(o.as_ref(), Some(row.clone()));
            }
        }
        let mut extra: Vec<Value> = boxes.iter().map(|o| out_public(Some(o), None)).collect();
        extra.sort_by(|x, y| num(y.get("updated")).partial_cmp(&num(x.get("updated"))).unwrap_or(std::cmp::Ordering::Equal));
        extra.extend(out);
        out = extra;
    }
    let mine_open = all.iter().filter(|r| status_of(r) == "pending" && asked_by(r, &who_key)).count();
    let pending = if approver { out.iter().filter(|r| r["status"] == json!("pending")).count() } else { 0 };
    Ok(json!({"requests": out, "canApprove": approver, "limit": limit_of(d), "open": mine_open, "pending": pending}))
}

// ---------------------------------------------------------------- actions
fn seasons_arg(v: Option<&Value>) -> Result<Option<Vec<i64>>, RequestError> {
    match v {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::String(s)) if s.is_empty() || s == "all" => return Ok(None),
        Some(Value::Array(a)) if a.is_empty() => return Ok(None),
        _ => {}
    }
    let list = match v.and_then(|x| x.as_array()) {
        Some(a) if a.len() <= 100 => a,
        _ => return fail(400, "Pick the seasons you want."),
    };
    let set: BTreeSet<i64> = list.iter().filter_map(|x| int_strict(Some(x))).filter(|n| (0..=999).contains(n)).collect();
    if set.is_empty() {
        return fail(400, "Pick the seasons you want.");
    }
    Ok(Some(set.into_iter().collect()))
}

fn text(v: Option<&Value>, n: usize) -> String {
    static CTRL: OnceLock<Regex> = OnceLock::new();
    static WS: OnceLock<Regex> = OnceLock::new();
    let raw = if truthy(v) { py_str(v) } else { String::new() };
    let a = CTRL.get_or_init(|| Regex::new(r"[\x00-\x1f\x7f]+").expect("regex")).replace_all(&raw, "").into_owned();
    let b = WS.get_or_init(|| Regex::new(r"\s+").expect("regex")).replace_all(&a, " ").trim().to_string();
    truncate_chars(&b, n)
}

/// None means "everything"; asking for everything wins.
fn merge_seasons(a: Option<Vec<i64>>, b: Option<Vec<i64>>) -> Option<Vec<i64>> {
    match (a, b) {
        (Some(x), Some(y)) => {
            let set: BTreeSet<i64> = x.into_iter().chain(y).collect();
            Some(set.into_iter().collect())
        }
        _ => None,
    }
}

fn find_idx(d: &Value, rid: &str) -> Result<usize, RequestError> {
    match d["requests"].as_array().and_then(|a| a.iter().position(|x| x.get("id").and_then(|i| i.as_str()) == Some(rid))) {
        Some(i) => Ok(i),
        None => fail(404, "That request is gone."),
    }
}

fn create(app: &App, req: &Req, a: &Auth, pid: &str, body: &Value) -> Result<Value, RequestError> {
    static POSTER: OnceLock<Regex> = OnceLock::new();
    if !body.is_object() {
        return fail(400, "Expected a request.");
    }
    let kraw = if truthy(body.get("kind")) { body.get("kind") } else { body.get("type") };
    let kind = match kraw.and_then(|k| k.as_str()) {
        Some("show") | Some("tv") => "show",
        Some("movie") => "movie",
        _ => return fail(400, "That title can't be requested."),
    };
    let tid = match int_strict(body.get("tmdbId")) {
        Some(n) if n > 0 && n < 1_000_000_000 => n,
        _ => return fail(400, "That title can't be requested."),
    };
    let seasons = if kind == "show" { seasons_arg(body.get("seasons"))? } else { None };
    let note = text(body.get("note"), 280);
    let (who_key, name) = who(app, a, pid)?;
    let approver = can_approve(app, req, a);

    let det: Option<Value> = match DETAILS.get() {
        Some(f) => f(app, kind, tid),
        None => default_details(app, kind, tid),
    };
    let det_title = det.as_ref().and_then(|d| d.get("title")).filter(|t| truthy(Some(*t)));
    let title = text(det_title.or_else(|| body.get("title")), 200);
    if title.is_empty() {
        return fail(400, "That title can't be requested right now.");
    }
    let det_year = det.as_ref().and_then(|d| d.get("year")).filter(|y| truthy(Some(*y)));
    let year = int_strict(det_year.or_else(|| body.get("year"))).filter(|y| (1870..=2200).contains(y));
    let mut poster: Option<String> = det.as_ref().and_then(|d| d.get("poster")).filter(|p| truthy(Some(*p))).map(|p| py_str(Some(p)));
    if poster.is_none() {
        if let Some(p) = body.get("poster").and_then(|p| p.as_str()) {
            let re = POSTER.get_or_init(|| Regex::new(r#"^(https://image\.tmdb\.org/|/)[^\s"'<>]*$"#).expect("regex"));
            if p.chars().count() < 400 && re.is_match(p) && !p.ends_with('\n') {
                poster = Some(p.to_string());
            }
        }
    }
    let (local, out_peers) = targets_arg(req, a, body)?;
    let mut res: Option<Value> = None;
    if local {
        res = Some(create_local(app, &who_key, &name, approver, kind, tid, seasons.clone(), &note, &title, year, poster.clone(), release_arg(body, &name))?);
    }
    let mut sent = json!({});
    if !out_peers.is_empty() {
        let oid = queue_out(&who_key, &name, kind, tid, seasons.clone(), &note, &title, year, poster.clone(), &out_peers);
        for p in &out_peers {
            flush_one(&oid, &py_str(p.get("id")));
        }
        let mut s = store();
        let d = load(&mut s);
        if let Some(o) = d["outbox"].as_array().and_then(|a| a.iter().find(|x| x["id"] == json!(oid))).cloned() {
            if let Some(m) = o["targets"].as_object() {
                for (k, v) in m {
                    sent[k.as_str()] = v.get("status").cloned().unwrap_or(Value::Null);
                }
            }
            res = Some(match res {
                None => json!({"request": out_public(Some(&o), None), "merged": false}),
                Some(mut r) => {
                    r["request"] = out_public(Some(&o), Some(r["request"].clone()));
                    r
                }
            });
        }
    }
    let mut res = res.unwrap_or_else(|| json!({"request": Value::Null, "merged": false}));
    res["sent"] = sent;
    Ok(res)
}

/// The Prowlarr result a requester attached: {title, size, seeders, indexer, magnet?, grab?}. The grab id is swapped
/// for the download address it stands for (kept server-side, never shown) so it outlives the search.
fn release_arg(body: &Value, name: &str) -> Option<Value> {
    static MAGNET: OnceLock<Regex> = OnceLock::new();
    let rel = body.get("release").filter(|r| r.is_object())?;
    let title = text(rel.get("title"), 300);
    if title.is_empty() {
        return None;
    }
    let num = |v: Option<&Value>| -> Value {
        match v.and_then(|x| if x.is_boolean() { None } else { x.as_i64() }) {
            Some(i) if (0..1_000_000_000_000_000).contains(&i) => json!(i),
            _ => Value::Null,
        }
    };
    let mut out = json!({"title": title, "size": num(rel.get("size")), "seeders": num(rel.get("seeders")),
                         "indexer": text(rel.get("indexer"), 80), "by": name, "t": now_ms()});
    if let Some(m) = rel.get("magnet").and_then(|m| m.as_str()) {
        let re = MAGNET.get_or_init(|| Regex::new(r#"(?i)^magnet:\?xt=urn:bt(?:ih|mh):[a-z0-9]+(?:&[^\s"'<>]*)?$"#).expect("regex"));
        if m.chars().count() <= 4000 && re.is_match(m) && !m.ends_with('\n') {
            out["magnet"] = json!(m);
        }
    }
    if let Some(g) = rel.get("grab").and_then(|g| g.as_str()) {
        if !g.is_empty() && g.chars().count() <= 64 {
            if let Some(dl) = crate::prowlarr::peek(g) {
                out["dl"] = json!(dl);
            }
        }
    }
    if out.get("magnet").is_some() || out.get("dl").is_some() {
        Some(out)
    } else {
        None
    }
}

#[allow(clippy::too_many_arguments)]
fn create_local(app: &App, who_key: &str, name: &str, approver: bool, kind: &str, tid: i64, seasons: Option<Vec<i64>>, note: &str, title: &str, year: Option<i64>, poster: Option<String>, release: Option<Value>) -> Result<Value, RequestError> {
    let (who_key, name, note) = (who_key.to_string(), name.to_string(), note.to_string());
    let own = owned(&library_titles(app));
    if fulfilled(&json!({"kind": kind, "tmdbId": tid, "seasons": seasons}), &own) {
        return fail(409, "That's already in the library.");
    }

    let t = now_ms();
    let mut s = store();
    let found = {
        let d = load(&mut s);
        d["requests"].as_array().and_then(|arr| arr.iter().position(|x| x.get("kind").and_then(|k| k.as_str()) == Some(kind) && x.get("tmdbId").and_then(|i| i.as_i64()) == Some(tid) && status_of(x) != "available"))
    };
    if let Some(i) = found {
        let (mine, status) = {
            let r = &load(&mut s)["requests"][i];
            (asked_by(r, &who_key), status_of(r).to_string())
        };
        if mine && (status == "pending" || status == "approved") {
            let mut changed = false;
            {
                let r = &mut load(&mut s)["requests"][i];
                if let Some(by) = r["by"].as_array_mut() {
                    if let Some(me) = by.iter_mut().find(|b| b.get("who").and_then(|w| w.as_str()) == Some(who_key.as_str())) {
                        if !note.is_empty() && me.get("note").and_then(|n| n.as_str()) != Some(note.as_str()) {
                            me["note"] = json!(note);
                            changed = true;
                        }
                    }
                }
                if kind == "show" {
                    let before = seasons_list(r);
                    let merged = merge_seasons(before.clone(), seasons.clone());
                    if merged != before {
                        r["seasons"] = json!(merged);
                        changed = true;
                    }
                }
                if let Some(rel) = &release {
                    r["release"] = rel.clone();
                    changed = true;
                }
                if changed {
                    r["updated"] = json!(t);
                }
            }
            if changed {
                save(&mut s);
            }
            let r = load(&mut s)["requests"][i].clone();
            return Ok(json!({"request": public(&r, &who_key, approver), "merged": true}));
        }
    }
    if !approver {
        let d = load(&mut s);
        let mine_open = d["requests"].as_array().map(|arr| arr.iter().filter(|x| status_of(x) == "pending" && asked_by(x, &who_key)).count()).unwrap_or(0) as i64;
        if mine_open >= limit_of(d) {
            return Err(RequestError { code: 429, msg: format!("You already have {} requests waiting. Wait for one to be answered first.", mine_open) });
        }
    }
    let entry = json!({"who": who_key, "name": name, "note": note, "t": t});
    if let Some(i) = found {
        // someone else already asked (or it was declined before): join it
        {
            let r = &mut load(&mut s)["requests"][i];
            let mut by: Vec<Value> = by_list(r).into_iter().filter(|b| b.get("who").and_then(|w| w.as_str()) != Some(who_key.as_str())).collect();
            by.push(entry);
            r["by"] = json!(by);
            if kind == "show" {
                let merged = merge_seasons(seasons_list(r), seasons.clone());
                r["seasons"] = json!(merged);
            }
            if status_of(r) == "declined" {
                let prev = r.get("reason").cloned().unwrap_or(json!(""));
                if let Some(m) = r.as_object_mut() {
                    m.remove("reason");
                }
                r["status"] = json!("pending");
                r["prevReason"] = prev;
                r["decidedBy"] = Value::Null;
            }
            if let Some(rel) = &release {
                r["release"] = rel.clone();
            }
            r["updated"] = json!(t);
        }
        save(&mut s);
        let r = load(&mut s)["requests"][i].clone();
        return Ok(json!({"request": public(&r, &who_key, approver), "merged": true}));
    }
    let r = {
        let d = load(&mut s);
        let seq = d.get("seq").and_then(|x| x.as_i64()).unwrap_or(0) + 1;
        d["seq"] = json!(seq);
        let mut r = json!({"id": format!("r{}", seq), "kind": kind, "tmdbId": tid, "title": title, "year": year, "poster": poster,
                       "seasons": seasons, "status": "pending", "by": [entry], "created": t, "updated": t});
        if let Some(rel) = &release {
            r["release"] = rel.clone();
        }
        if let Some(arr) = d["requests"].as_array_mut() {
            arr.push(r.clone());
        }
        r
    };
    save(&mut s);
    Ok(json!({"request": public(&r, &who_key, approver), "merged": false}))
}

/// Approver: {status: approved|declined|available|pending, reason}.
fn decide(app: &App, req: &Req, a: &Auth, pid: &str, rid: &str, body: &Value) -> Result<Value, RequestError> {
    if !can_approve(app, req, a) {
        return fail(403, "Only people who can add to the server can answer requests.");
    }
    let status = match body.get("status").and_then(|s| s.as_str()) {
        Some(s) if STATUSES.contains(&s) => s.to_string(),
        _ => return fail(400, "Unknown status."),
    };
    let reason = text(body.get("reason"), 280);
    let (who_key, name) = who(app, a, pid).unwrap_or_else(|_| (String::new(), "Host".to_string()));
    let t = now_ms();
    let mut s = store();
    let i = find_idx(load(&mut s), rid)?;
    {
        let r = &mut load(&mut s)["requests"][i];
        r["status"] = json!(status);
        r["updated"] = json!(t);
        r["decidedBy"] = json!(name);
        if status == "declined" {
            r["reason"] = json!(reason);
        } else if let Some(m) = r.as_object_mut() {
            m.remove("reason");
        }
        if status == "available" {
            r["availableAt"] = json!(t);
            r["seen"] = json!([]);
        }
    }
    save(&mut s);
    let r = load(&mut s)["requests"][i].clone();
    Ok(json!({"request": public(&r, &who_key, true)}))
}

/// Approver, one click: approve the request and send its attached release on (Python titlerequests.download).
/// A magnet link goes back to the approver's own device; a .torrent link is fetched through Prowlarr and opened in this
/// server's torrent app (download right here, VPN guard), as Python's _request_grab_url.
fn download(c: &crate::routes::Ctx, pid: &str, rid: &str, body: &Value) -> Result<(u16, Value), RequestError> {
    let (app, req, a) = (c.app, c.req, c.a);
    if !can_approve(app, req, a) {
        return fail(403, "Only people who can approve requests can do that.");
    }
    if a.active && !a.can("download") {
        return fail(403, "You can approve requests, but not send downloads to this server.");
    }
    let rel = {
        let mut s = store();
        let i = find_idx(load(&mut s), rid)?;
        load(&mut s)["requests"][i].get("release").cloned().unwrap_or(Value::Null)
    };
    let magnet = rel.get("magnet").and_then(|v| v.as_str()).unwrap_or("").to_string();
    let dl = rel.get("dl").and_then(|v| v.as_str()).unwrap_or("").to_string();
    if magnet.is_empty() && dl.is_empty() {
        return fail(409, "This request has no release attached. Use Find with Prowlarr.");
    }
    let mut out = json!({});
    if !magnet.is_empty() {
        out["magnet"] = json!(magnet);
    } else {
        if !crate::prowlarr::can_grab_here(c) {
            return fail(403, "You can't add downloads to this server.");
        }
        if !crate::vpnguard::allow_grab(app, body.get("anyway") == Some(&Value::Bool(true))) {
            return Ok((409, json!({"error": "Your VPN isn't connected.", "vpn": true, "request": null})));
        }
        let gid = crate::prowlarr::regrab(&dl);
        match crate::prowlarr::grab(&read_json(&app.config), &gid, &app.data.join("torrents")) {
            Ok(Value::Object(m)) => {
                for (k, v) in m {
                    out[k] = v;
                }
            }
            Ok(_) => {}
            Err(crate::prowlarr::PErr::Value(m)) | Err(crate::prowlarr::PErr::Upstream(m)) => {
                return fail(502, if m.is_empty() { "Couldn't fetch that release. Use Find with Prowlarr." } else { &m });
            }
        }
    }
    let dec = decide(app, req, a, pid, rid, &json!({"status": "approved"}))?;
    out["request"] = dec["request"].clone();
    out["ok"] = json!(true);
    Ok((200, out))
}

/// POST /api/requests/<id>/download needs the whole request context (download rights, VPN guard); the rest is route().
pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    let path = c.req.path.as_str();
    if c.req.method == "POST" && path.starts_with("/api/requests/") && path.trim_end_matches('/').ends_with("/download") {
        if c.req.body.len() > 8192 {
            return Some(Resp::error(413, "Too much data."));
        }
        let body: Value = if c.req.body.is_empty() {
            json!({})
        } else {
            match serde_json::from_slice::<Value>(&c.req.body) {
                Ok(v) => v,
                Err(_) => return Some(Resp::json(&json!({"error": "Expected JSON."}), 400)),
            }
        };
        let rest = path["/api/requests/".len()..].trim_end_matches('/');
        let rid = rest[..rest.len() - "download".len()].trim_matches('/').to_string();
        let pid = qs_first(&c.req.query, "p");
        return Some(match download(c, &pid, &rid, &body) {
            Ok((code, v)) => Resp::json(&v, code),
            Err(e) => Resp::json(&json!({ "error": e.msg }), e.code),
        });
    }
    route(c.app, c.req, c.a)
}

/// Requester takes their own ask back (the request goes when nobody wants it any more); approvers can remove it.
fn withdraw(app: &App, req: &Req, a: &Auth, pid: &str, rid: &str) -> Result<Value, RequestError> {
    withdraw_as(app, req, a, pid, rid, false)
}

/// own_only: only ever take this person's own ask back, even for an approver (cancel from "My requests").
fn withdraw_as(app: &App, req: &Req, a: &Auth, pid: &str, rid: &str, own_only: bool) -> Result<Value, RequestError> {
    let approver = can_approve(app, req, a);
    let who_key = match who(app, a, pid) {
        Ok((w, _)) => w,
        Err(e) => {
            if !approver {
                return Err(e);
            }
            String::new()
        }
    };
    let mut s = store();
    let i = find_idx(load(&mut s), rid)?;
    let empty = {
        let r = &mut load(&mut s)["requests"][i];
        let by = by_list(r);
        let mine = asked_by(r, &who_key);
        if mine && (by.len() > 1 || !approver || own_only) {
            let rest: Vec<Value> = by.into_iter().filter(|b| b.get("who").and_then(|w| w.as_str()) != Some(who_key.as_str())).collect();
            r["by"] = json!(rest);
        } else if approver && !own_only {
            r["by"] = json!([]);
        } else {
            return fail(403, "That isn't your request.");
        }
        let empty = by_list(r).is_empty();
        if !empty {
            r["updated"] = json!(now_ms());
        }
        empty
    };
    if empty {
        if let Some(arr) = load(&mut s)["requests"].as_array_mut() {
            arr.remove(i);
        }
    }
    save(&mut s);
    Ok(json!({"ok": true}))
}

fn seen(app: &App, a: &Auth, pid: &str, body: &Value) -> Result<Value, RequestError> {
    let ids: HashSet<String> = match body.get("ids").and_then(|i| i.as_array()) {
        Some(list) => list.iter().take(500).map(|i| py_str(Some(i))).collect(),
        None => return fail(400, "Expected ids."),
    };
    let (who_key, _) = who(app, a, pid)?;
    let mut s = store();
    let mut n = 0;
    if let Some(arr) = load(&mut s)["requests"].as_array_mut() {
        for r in arr.iter_mut() {
            if ids.contains(&py_str(r.get("id"))) && status_of(r) == "available" && asked_by(r, &who_key) {
                if !r.get("seen").map(|x| x.is_array()).unwrap_or(false) {
                    r["seen"] = json!([]);
                }
                if let Some(list) = r["seen"].as_array_mut() {
                    if !list.iter().any(|w| w.as_str() == Some(who_key.as_str())) {
                        list.push(json!(who_key));
                        n += 1;
                    }
                }
            }
        }
    }
    if n > 0 {
        save(&mut s);
    }
    Ok(json!({"ok": true, "seen": n}))
}

fn set_settings(app: &App, req: &Req, a: &Auth, body: &Value) -> Result<Value, RequestError> {
    if !can_approve(app, req, a) {
        return fail(403, "Only people who can add to the server can change this.");
    }
    let v = match int_strict(body.get("limit")) {
        Some(n) if (1..=MAX_LIMIT).contains(&n) => n,
        _ => return Err(RequestError { code: 400, msg: format!("Pick a limit between 1 and {}.", MAX_LIMIT) }),
    };
    let mut s = store();
    load(&mut s)["settings"]["limit"] = json!(v);
    save(&mut s);
    Ok(json!({ "limit": v }))
}

// ---------------------------------------------------------------- sending requests to linked servers
// Same as titlerequests.py: a request can go to this server ("local") and / or linked servers that take requests from
// this device. What went where lives in requests.json "outbox" (per person and title, a status per server); sends and
// cancels that can't get through stay queued ("op") and are retried by sync_outbox (called from linked.rs).
const OPEN_TARGET: [&str; 3] = ["sending", "pending", "approved"];

fn server_name() -> String {
    let n = crate::linked::server_name();
    if n.is_empty() { "This server".to_string() } else { n }
}

/// Servers this person can send a request to: this one first, then linked servers that take requests.
fn link_targets() -> Vec<Value> {
    let mut out = vec![json!({"id": "local", "name": server_name(), "here": true, "online": true})];
    for t in crate::linked::request_targets() {
        out.push(json!({"id": t["id"], "name": t["name"], "here": false, "online": t["online"]}));
    }
    out
}

fn targets_arg(_req: &Req, _a: &Auth, body: &Value) -> Result<(bool, Vec<Value>), RequestError> {
    let want = match body.get("targets") {
        None | Some(Value::Null) => return Ok((true, vec![])),
        Some(Value::Array(w)) if !w.is_empty() && w.len() <= 32 => w.iter().map(|x| py_str(Some(x))).collect::<Vec<String>>(),
        _ => return fail(400, "Pick where to send the request."),
    };
    let avail = link_targets();
    let mut peers: Vec<Value> = vec![];
    for t in &want {
        let hit = match avail.iter().find(|x| x["id"] == json!(t)) {
            Some(h) => h.clone(),
            None => return fail(403, "You can't send requests to that server."),
        };
        if t != "local" && !peers.iter().any(|p| p["id"] == json!(t)) {
            peers.push(hit);
        }
    }
    Ok((want.iter().any(|t| t == "local"), peers))
}

fn outbox_pos(d: &Value, oid: &str) -> Option<usize> {
    d["outbox"].as_array().and_then(|a| a.iter().position(|x| x["id"] == json!(oid)))
}

#[allow(clippy::too_many_arguments)]
fn queue_out(who_key: &str, name: &str, kind: &str, tid: i64, seasons: Option<Vec<i64>>, note: &str, title: &str, year: Option<i64>, poster: Option<String>, peers: &[Value]) -> String {
    let t = now_ms();
    let mut s = store();
    let d = load(&mut s);
    let pos = d["outbox"].as_array().and_then(|a| a.iter().position(|x| x["who"] == json!(who_key) && x["kind"] == json!(kind) && x["tmdbId"] == json!(tid)));
    let i = match pos {
        Some(i) => {
            let o = &mut d["outbox"][i];
            if kind == "show" {
                let merged = merge_seasons(seasons_list(o), seasons.clone());
                o["seasons"] = json!(merged);
            }
            if !note.is_empty() {
                o["note"] = json!(note);
            }
            i
        }
        None => {
            let seq = d.get("seq").and_then(|x| x.as_i64()).unwrap_or(0) + 1;
            d["seq"] = json!(seq);
            let o = json!({"id": format!("o{}", seq), "who": who_key, "name": name, "kind": kind, "tmdbId": tid, "title": title,
                           "year": year, "poster": poster, "seasons": seasons, "note": note, "created": t, "targets": {}});
            if !d["outbox"].is_array() {
                d["outbox"] = json!([]);
            }
            let arr = d["outbox"].as_array_mut().expect("outbox");
            arr.push(o);
            arr.len() - 1
        }
    };
    {
        let o = &mut d["outbox"][i];
        for p in peers {
            let pid = py_str(p.get("id"));
            let cur = o["targets"].get(&pid).cloned();
            let open = cur.as_ref().map(|c| OPEN_TARGET.contains(&status_of(c)) && c["op"] != json!("cancel")).unwrap_or(false);
            if open {
                o["targets"][pid.as_str()]["op"] = json!("send");
            } else {
                let rid = cur.as_ref().filter(|c| c["op"] == json!("cancel")).and_then(|c| c.get("rid").cloned()).unwrap_or(Value::Null);
                o["targets"][pid.as_str()] = json!({"name": p["name"], "status": "sending", "op": "send", "t": t, "rid": rid});
            }
        }
        o["updated"] = json!(t);
    }
    let oid = py_str(d["outbox"][i].get("id"));
    save(&mut s);
    oid
}

/// Push one queued send / cancel to its server. Network outside the lock; result applied under it.
fn flush_one(oid: &str, pid: &str) {
    let (op, payload) = {
        let mut s = store();
        let d = load(&mut s);
        let i = match outbox_pos(d, oid) { Some(i) => i, None => return };
        let o = &d["outbox"][i];
        let t = match o["targets"].get(pid) { Some(t) if t["op"].is_string() => t.clone(), _ => return };
        let op = py_str(t.get("op"));
        let payload = if op == "cancel" {
            json!({"action": "cancel", "rid": t.get("rid"), "who": o["who"]})
        } else {
            json!({"action": "create", "who": o["who"], "name": o["name"], "kind": o["kind"], "tmdbId": o["tmdbId"], "title": o["title"],
                   "year": o.get("year"), "poster": o.get("poster"), "seasons": o.get("seasons"), "note": o.get("note").cloned().unwrap_or(json!(""))})
        };
        (op, payload)
    };
    let (code, j) = crate::linked::peer_call(pid, "POST", "/api/link/treq", Some(&payload));
    if code == 0 {
        return; // offline: stays queued
    }
    let mut s = store();
    let d = load(&mut s);
    let i = match outbox_pos(d, oid) { Some(i) => i, None => return };
    let t = now_ms();
    {
        let o = &mut d["outbox"][i];
        let cur = match o["targets"].get(pid) { Some(c) if c["op"] == json!(op) => c.clone(), _ => return };
        if op == "cancel" {
            if [200, 401, 403, 404].contains(&code) {
                if let Some(m) = o["targets"].as_object_mut() { m.remove(pid); }
            } else {
                return;
            }
        } else if code == 200 {
            let mut c = cur;
            c["status"] = json!(if truthy(j.get("status")) { py_str(j.get("status")) } else { "pending".to_string() });
            c["rid"] = j.get("rid").cloned().unwrap_or(Value::Null);
            c["op"] = Value::Null;
            c["t"] = json!(t);
            if let Some(m) = c.as_object_mut() { m.remove("error"); }
            o["targets"][pid] = c;
        } else if [401, 403, 409, 429].contains(&code) {
            let mut c = cur;
            c["status"] = json!(if code == 409 { "available" } else { "declined" });
            c["op"] = Value::Null;
            c["t"] = json!(t);
            let e = if truthy(j.get("error")) { py_str(j.get("error")) } else { "That server didn't take the request.".to_string() };
            c["error"] = json!(truncate_chars(&e, 200));
            o["targets"][pid] = c;
        } else {
            return;
        }
        o["updated"] = json!(t);
    }
    if d["outbox"][i]["targets"].as_object().map(|m| m.is_empty()).unwrap_or(true) {
        if let Some(a) = d["outbox"].as_array_mut() { a.remove(i); }
    }
    save(&mut s);
}

/// Retry queued sends / cancels and ask linked servers how open requests are doing.
pub fn sync_outbox() {
    let (todo, ask) = {
        let mut s = store();
        if s.file.is_none() {
            return;
        }
        let d = load(&mut s);
        let mut todo: Vec<(String, String)> = vec![];
        let mut ask: HashMap<String, Vec<Value>> = HashMap::new();
        for o in d["outbox"].as_array().cloned().unwrap_or_default() {
            for (pid, t) in o["targets"].as_object().cloned().unwrap_or_default() {
                if t["op"].is_string() {
                    todo.push((py_str(o.get("id")), pid));
                } else if truthy(t.get("rid")) && matches!(status_of(&t), "pending" | "approved") {
                    ask.entry(pid).or_default().push(t["rid"].clone());
                }
            }
        }
        (todo, ask)
    };
    for (oid, pid) in todo {
        flush_one(&oid, &pid);
    }
    for (pid, rids) in ask {
        let rids: Vec<Value> = rids.into_iter().take(500).collect();
        let (code, j) = crate::linked::peer_call(&pid, "POST", "/api/link/treq", Some(&json!({"action": "status", "rids": rids})));
        let stmap = match j.get("status").and_then(|x| x.as_object()) { Some(m) if code == 200 => m.clone(), _ => continue };
        let mut s = store();
        let d = load(&mut s);
        let mut changed = false;
        if let Some(arr) = d["outbox"].as_array_mut() {
            for o in arr.iter_mut() {
                let t = match o["targets"].get_mut(&pid) { Some(t) => t, None => continue };
                if t["op"].is_string() {
                    continue;
                }
                let rid = py_str(t.get("rid"));
                let st = match stmap.get(&rid).and_then(|x| x.as_str()) { Some(x) => if x == "gone" { "declined" } else { x }, None => continue };
                if STATUSES.contains(&st) && status_of(t) != st {
                    t["status"] = json!(st);
                    t["t"] = json!(now_ms());
                    if st == "declined" {
                        if let Some(r) = j.get("reasons").and_then(|x| x.get(&rid)).filter(|r| truthy(Some(*r))) {
                            t["reason"] = json!(text(Some(r), 280));
                        }
                    }
                    changed = true;
                }
            }
        }
        if changed {
            save(&mut s);
        }
    }
}

fn target_view(pid: &str, t: &Value) -> Value {
    let syncing = t["op"].is_string();
    let mut out = json!({"id": pid, "name": if truthy(t.get("name")) { t["name"].clone() } else { json!("Linked server") },
                         "status": if t["op"] == json!("cancel") { json!("cancelled") } else { t.get("status").cloned().unwrap_or(Value::Null) },
                         "syncing": syncing});
    if truthy(t.get("reason")) {
        out["reason"] = t["reason"].clone();
    } else if truthy(t.get("error")) {
        out["reason"] = t["error"].clone();
    }
    out
}

/// One "my requests" row: the local request (if any) plus where else it went.
fn out_public(o: Option<&Value>, local: Option<Value>) -> Value {
    let is_local = local.is_some();
    let (mut row, mut targets) = match local {
        Some(l) => {
            let here = json!({"id": "local", "name": server_name(), "status": l["status"], "syncing": false});
            (l, vec![here])
        }
        None => {
            let o = o.expect("outbox row");
            let kind = py_str(o.get("kind"));
            (json!({"id": o["id"], "key": format!("tmdb:{}:{}", kind, o["tmdbId"].as_i64().unwrap_or(0)), "tmdbId": o["tmdbId"], "kind": kind,
                    "title": o.get("title").cloned().unwrap_or(json!("")), "year": o.get("year"), "poster": o.get("poster"), "seasons": o.get("seasons"),
                    "created": o.get("created"), "updated": o.get("updated"), "mine": true, "by": [], "wanted": 1, "others": 0}), vec![])
        }
    };
    if let Some(m) = o.and_then(|o| o["targets"].as_object()) {
        for (pid, t) in m {
            targets.push(target_view(pid, t));
        }
    }
    if !is_local {
        let sts: Vec<String> = targets.iter().map(|t| py_str(t.get("status"))).collect();
        let st = ["available", "approved", "pending", "sending", "declined", "cancelled"].into_iter().find(|s| sts.iter().any(|x| x == s)).unwrap_or("pending");
        row["status"] = json!(st);
        row["remote"] = json!(true);
    }
    row["targets"] = json!(targets);
    row
}

/// Requester takes back their request on some or all servers it went to: {targets: [...]} or {all: true}.
fn cancel(app: &App, req: &Req, a: &Auth, pid: &str, rid: &str, body: &Value) -> Result<Value, RequestError> {
    let (who_key, _) = who(app, a, pid)?;
    let every = body.get("all") == Some(&Value::Bool(true)) || body.get("targets").map(|v| v.is_null()).unwrap_or(true);
    let want: HashSet<String> = body.get("targets").and_then(|v| v.as_array()).map(|a| a.iter().map(|x| py_str(Some(x))).collect()).unwrap_or_default();
    let (oid, peers, local_id) = {
        let mut s = store();
        let d = load(&mut s);
        let reqs = d["requests"].as_array().cloned().unwrap_or_default();
        let mut local = reqs.iter().find(|x| x["id"] == json!(rid)).cloned();
        let mut opos = outbox_pos(d, rid);
        if let (Some(l), None) = (&local, opos) {
            opos = d["outbox"].as_array().and_then(|a| a.iter().position(|x| x["who"] == json!(who_key) && x["kind"] == l["kind"] && x["tmdbId"] == l["tmdbId"]));
        }
        if let Some(i) = opos {
            if d["outbox"][i]["who"] != json!(who_key) {
                return fail(403, "That isn't your request.");
            }
            if local.is_none() {
                let o = &d["outbox"][i];
                local = reqs.iter().find(|x| x["kind"] == o["kind"] && x["tmdbId"] == o["tmdbId"] && asked_by(x, &who_key)).cloned();
            }
        }
        if local.is_none() && opos.is_none() {
            return fail(404, "That request is gone.");
        }
        if opos.is_none() && !local.as_ref().map(|l| asked_by(l, &who_key)).unwrap_or(false) {
            return fail(403, "That isn't your request.");
        }
        let mut peers: Vec<String> = vec![];
        let mut oid = None;
        if let Some(i) = opos {
            oid = Some(py_str(d["outbox"][i].get("id")));
            let keys: Vec<String> = d["outbox"][i]["targets"].as_object().map(|m| m.keys().cloned().collect()).unwrap_or_default();
            for p in keys {
                if !(every || want.contains(&p)) {
                    continue;
                }
                let t = d["outbox"][i]["targets"][p.as_str()].clone();
                if !truthy(t.get("rid")) && t["op"] == json!("send") && t["status"] == json!("sending") {
                    if let Some(m) = d["outbox"][i]["targets"].as_object_mut() { m.remove(&p); } // never got there
                } else {
                    d["outbox"][i]["targets"][p.as_str()]["op"] = json!("cancel");
                    peers.push(p);
                }
            }
            if d["outbox"][i]["targets"].as_object().map(|m| m.is_empty()).unwrap_or(true) {
                if let Some(arr) = d["outbox"].as_array_mut() { arr.remove(i); }
            }
            save(&mut s);
        }
        let local_id = local.filter(|l| (every || want.contains("local")) && asked_by(l, &who_key)).map(|l| py_str(l.get("id")));
        (oid, peers, local_id)
    };
    if let Some(l) = &local_id {
        withdraw_as(app, req, a, pid, l, true)?;
    }
    if let Some(o) = &oid {
        for p in &peers {
            flush_one(o, p);
        }
    }
    let mut done: Vec<String> = if local_id.is_some() { vec!["local".to_string()] } else { vec![] };
    done.extend(peers);
    Ok(json!({"ok": true, "cancelled": done}))
}

/// A linked server relays one of its people's requests (signed; linked.rs checked this device may ask).
pub fn peer_receive(app: &App, peer_id: &str, peer_name: &str, body: &Value) -> (u16, Value) {
    let action = py_str(body.get("action"));
    if action == "status" {
        let rids: HashSet<String> = body.get("rids").and_then(|v| v.as_array()).map(|a| a.iter().take(500).map(|x| py_str(Some(x))).collect()).unwrap_or_default();
        let pre = format!("l:{}:", peer_id);
        let mut s = store();
        let d = load(&mut s);
        let mut out = serde_json::Map::new();
        for r in &rids {
            out.insert(r.clone(), json!("gone"));
        }
        let mut reasons = serde_json::Map::new();
        for r in d["requests"].as_array().cloned().unwrap_or_default() {
            let id = py_str(r.get("id"));
            if rids.contains(&id) && by_list(&r).iter().any(|b| b.get("who").and_then(|w| w.as_str()).map(|w| w.starts_with(&pre)).unwrap_or(false)) {
                out.insert(id.clone(), json!(status_of(&r)));
                if truthy(r.get("reason")) {
                    reasons.insert(id, r["reason"].clone());
                }
            }
        }
        return (200, json!({"status": out, "reasons": reasons}));
    }
    let who_key = format!("l:{}:{}", peer_id, text(body.get("who"), 80));
    if action == "cancel" {
        let rid = py_str(body.get("rid"));
        let mut s = store();
        let d = load(&mut s);
        let i = match d["requests"].as_array().and_then(|a| a.iter().position(|x| x["id"] == json!(rid) && asked_by(x, &who_key))) {
            Some(i) => i,
            None => return (404, json!({"error": "That request is gone."})),
        };
        let rest: Vec<Value> = by_list(&d["requests"][i]).into_iter().filter(|b| b.get("who").and_then(|w| w.as_str()) != Some(who_key.as_str())).collect();
        if rest.is_empty() {
            if let Some(a) = d["requests"].as_array_mut() { a.remove(i); }
        } else {
            d["requests"][i]["by"] = json!(rest);
            d["requests"][i]["updated"] = json!(now_ms());
        }
        save(&mut s);
        return (200, json!({"ok": true}));
    }
    if action != "create" {
        return (400, json!({"error": "Unknown action."}));
    }
    let kind = match body.get("kind").and_then(|k| k.as_str()) {
        Some("show") => "show",
        Some("movie") => "movie",
        _ => return (400, json!({"error": "That title can't be requested."})),
    };
    let tid = match int_strict(body.get("tmdbId")) {
        Some(n) if n > 0 && n < 1_000_000_000 => n,
        _ => return (400, json!({"error": "That title can't be requested."})),
    };
    let seasons = if kind == "show" {
        match seasons_arg(body.get("seasons")) { Ok(s) => s, Err(e) => return (e.code, json!({"error": e.msg})) }
    } else {
        None
    };
    let det: Option<Value> = match DETAILS.get() {
        Some(f) => f(app, kind, tid),
        None => default_details(app, kind, tid),
    };
    let det_title = det.as_ref().and_then(|d| d.get("title")).filter(|t| truthy(Some(*t)));
    let title = text(det_title.or_else(|| body.get("title")), 200);
    if title.is_empty() {
        return (400, json!({"error": "That title can't be requested right now."}));
    }
    let det_year = det.as_ref().and_then(|d| d.get("year")).filter(|y| truthy(Some(*y)));
    let year = int_strict(det_year.or_else(|| body.get("year"))).filter(|y| (1870..=2200).contains(y));
    let poster: Option<String> = det.as_ref().and_then(|d| d.get("poster")).filter(|p| truthy(Some(*p))).map(|p| py_str(Some(p)));
    let who_name = text(body.get("name"), 60);
    let pn = text(Some(&json!(peer_name)), 60);
    let name = format!("{} ({})", if who_name.is_empty() { "Someone".to_string() } else { who_name }, if pn.is_empty() { "linked server".to_string() } else { pn });
    match create_local(app, &who_key, &name, false, kind, tid, seasons, &text(body.get("note"), 280), &title, year, poster, None) {
        Ok(r) => (200, json!({"rid": r["request"]["id"], "status": r["request"]["status"]})),
        Err(e) => (e.code, json!({"error": e.msg})),
    }
}

// ---------------------------------------------------------------- HTTP
pub fn handles(path: &str) -> bool {
    path == "/api/requests" || path.starts_with("/api/requests/")
}

/// GET lists; POST creates / answers; PATCH = approve / decline; DELETE = withdraw.
pub fn route(app: &App, req: &Req, a: &Auth) -> Option<Resp> {
    if !handles(&req.path) {
        return None;
    }
    if req.body.len() > 8192 {
        return Some(Resp::error(413, "Too much data."));
    }
    let pid = qs_first(&req.query, "p");
    let method = req.method.as_str();
    let rest = req.path["/api/requests".len()..].trim_matches('/').to_string();
    let res: Result<Value, RequestError> = (|| {
        if method == "GET" || method == "HEAD" {
            if rest == "targets" {
                return Ok(json!({"targets": link_targets()}));
            }
            if !rest.is_empty() {
                return fail(404, "Unknown endpoint");
            }
            return listing(app, req, a, &pid);
        }
        let body: Value = if method == "DELETE" || req.body.is_empty() {
            json!({})
        } else {
            match serde_json::from_slice::<Value>(&req.body) {
                Ok(v) => v,
                Err(_) => return fail(400, "Expected JSON."),
            }
        };
        if method == "POST" {
            if rest.is_empty() {
                return create(app, req, a, &pid, &body);
            }
            if rest == "seen" {
                return seen(app, a, &pid, &body);
            }
            if rest == "settings" {
                return set_settings(app, req, a, &body);
            }
            if let Some(id) = rest.strip_suffix("/cancel") {
                // requester: take it back here and / or on linked servers
                return cancel(app, req, a, &pid, id.trim_matches('/'), &body);
            }
            if body.get("withdraw") == Some(&Value::Bool(true)) {
                // for clients that can't send DELETE
                return withdraw(app, req, a, &pid, &rest);
            }
            return decide(app, req, a, &pid, &rest, &body);
        }
        if method == "PATCH" && !rest.is_empty() {
            return decide(app, req, a, &pid, &rest, &body);
        }
        if method == "DELETE" && !rest.is_empty() {
            return withdraw(app, req, a, &pid, &rest);
        }
        fail(404, "Unknown endpoint")
    })();
    Some(match res {
        Ok(v) => Resp::json(&v, 200),
        Err(e) => Resp::json(&json!({ "error": e.msg }), e.code),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn seasons_and_text() {
        assert!(seasons_arg(None).ok().flatten().is_none());
        assert!(seasons_arg(Some(&json!("all"))).ok().flatten().is_none());
        assert_eq!(seasons_arg(Some(&json!([3, 1, 1, true, 2.5, 1000]))).ok().flatten(), Some(vec![1, 3]));
        assert!(seasons_arg(Some(&json!(["x"]))).is_err());
        assert!(seasons_arg(Some(&json!(5))).is_err());
        assert_eq!(text(Some(&json!("  a\tb\n  c \u{7f} ")), 10), "ab c");
        assert_eq!(merge_seasons(Some(vec![1, 2]), Some(vec![2, 5])), Some(vec![1, 2, 5]));
        assert_eq!(merge_seasons(None, Some(vec![2])), None);
    }

    #[test]
    fn owned_and_fulfilled() {
        let titles = vec![
            json!({"type": "movie", "tmdbId": 603, "available": true}),
            json!({"type": "movie", "tmdbId": 604, "available": false}),
            json!({"type": "show", "tmdbId": "1399", "episodes": [{"season": 1}, {"season": 2}]}),
            json!({"type": "show", "tmdbId": 5, "episodes": []}),
        ];
        let own = owned(&titles);
        assert!(fulfilled(&json!({"kind": "movie", "tmdbId": 603, "seasons": null}), &own));
        assert!(!fulfilled(&json!({"kind": "movie", "tmdbId": 604}), &own));
        assert!(fulfilled(&json!({"kind": "show", "tmdbId": 1399, "seasons": [1, 2]}), &own));
        assert!(!fulfilled(&json!({"kind": "show", "tmdbId": 1399, "seasons": [1, 3]}), &own));
        assert!(fulfilled(&json!({"kind": "show", "tmdbId": 1399, "seasons": null}), &own));
        assert!(!fulfilled(&json!({"kind": "show", "tmdbId": 5}), &own));
    }
}
