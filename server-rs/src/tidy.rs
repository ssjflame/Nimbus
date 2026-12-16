//! Auto-match & tidy (TMDB), ported from server/server.py: works out what each file is from its messy name, finds it
//! on TMDB and, when it's sure, renames/moves it to "Title (Year)/Title (Year).ext" or
//! "Show/Season N/Show - S01E02 - Name.ext". Unsure ones wait in a review queue. Every move is logged so a tidy can
//! be undone. Same files as Python: data/rename_log.json, review.json, tidy_seen.json, tidy_kept.json,
//! match_memory.json, and the same answers for POST /api/tidy, /api/tidy/apply, /api/tidy/undo, GET /api/tidy/status.
//! Folders with "Tidy & rename files here" off are never touched: their matches go to Nimbus's overlay files.
use crate::catalog::Catalog;
use crate::http::Resp;
use crate::library::{is_extra_file, is_extra_subdir_name, is_video, is_video_ext, parse_media_full, Library, Root};
use crate::routes::Ctx;
use crate::tmdb::TmdbError;
use crate::titles::{apply_tmdb_cat, norm_title, title_sim, tmdb_candidates_cat, tmdb_msg};
use crate::util::{hex, now, py_str, read_json, truthy, write_json};
use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};
use std::collections::HashSet;
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, OnceLock};

const NOT_HERE: &str = "Adding and editing titles only works on the computer running Nimbus";
const WEEK: f64 = 7.0 * 86400.0;

/// What the tidy needs, without a request (it runs on its own thread).
#[derive(Clone)]
pub struct T {
    lib: Library,
    cat: Arc<Catalog>,
    config: PathBuf,
}

impl T {
    pub fn of(c: &Ctx) -> T {
        T { lib: c.app.lib.clone(), cat: c.app.cat.clone(), config: c.app.config.clone() }
    }
    fn data(&self) -> PathBuf {
        self.lib.data_dir()
    }
    fn cfg(&self) -> Value {
        read_json(&self.config)
    }
    fn has_key(&self) -> bool {
        truthy(self.cfg().get("tmdb_api_key"))
    }
    fn cached(&self, path: &str, params: &[(String, Value)]) -> Result<Value, TmdbError> {
        self.cat.tmdb.cached(path, params, WEEK)
    }
}

fn job() -> &'static Mutex<Value> {
    static J: OnceLock<Mutex<Value>> = OnceLock::new();
    J.get_or_init(|| Mutex::new(json!({"id": null, "status": "idle", "total": 0, "done": 0, "applied": 0, "review": 0, "errors": [], "preview": [], "mode": ""})))
}
fn job_get() -> Value {
    job().lock().unwrap_or_else(|e| e.into_inner()).clone()
}
fn job_edit(f: impl FnOnce(&mut Value)) {
    let mut j = job().lock().unwrap_or_else(|e| e.into_inner());
    f(&mut j)
}
fn job_add(k: &str) {
    job_edit(|j| {
        let n = j[k].as_i64().unwrap_or(0) + 1;
        j[k] = json!(n);
    });
}
fn job_push(k: &str, v: Value) {
    job_edit(|j| {
        if let Some(a) = j[k].as_array_mut() {
            a.push(v)
        }
    });
}
fn running() -> bool {
    job_get()["status"] == "running"
}
/// _tidy_lock in server.py: the rename log is read-modified-written under it.
fn log_lock() -> std::sync::MutexGuard<'static, ()> {
    static L: Mutex<()> = Mutex::new(());
    L.lock().unwrap_or_else(|e| e.into_inner())
}

fn trunc(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}
fn sha10(n: usize) -> String {
    trunc(&hex(Sha1::digest(format!("{}", now()).as_bytes()).as_slice()), n)
}
fn arr(v: &Value) -> Vec<Value> {
    v.as_array().cloned().unwrap_or_default()
}
fn obj(v: Value) -> Map<String, Value> {
    match v {
        Value::Object(m) => m,
        _ => Map::new(),
    }
}
fn name_of(p: &Path) -> String {
    p.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()
}
/// pathlib's (stem, suffix)
fn split_ext(name: &str) -> (String, String) {
    match name.rfind('.') {
        Some(i) if i > 0 && i < name.len() - 1 => (name[..i].to_string(), name[i..].to_string()),
        _ => (name.to_string(), String::new()),
    }
}
fn stem(p: &Path) -> String {
    split_ext(&name_of(p)).0
}
fn suffix_lower(p: &Path) -> String {
    split_ext(&name_of(p)).1.to_lowercase()
}
fn py_int(v: Option<&Value>) -> Result<i64, String> {
    match v {
        Some(Value::Number(n)) => n.as_i64().or_else(|| n.as_f64().map(|f| f as i64)).ok_or_else(|| "bad number".to_string()),
        Some(Value::String(s)) => s.trim().parse::<i64>().map_err(|_| format!("invalid literal for int() with base 10: '{}'", s)),
        Some(Value::Bool(b)) => Ok(*b as i64),
        _ => Err("int() argument must be a string or a number".into()),
    }
}
/// `x or default` for an int field (0 and missing count as unset).
fn int_or(v: Option<&Value>, d: i64) -> i64 {
    if truthy(v) {
        py_int(v).unwrap_or(d)
    } else {
        d
    }
}

// ---------------------------------------------------------------- folders and paths

fn root_dirs(r: &Root) -> (PathBuf, PathBuf) {
    let p = &r.path;
    if r.main || (r.kind == "auto" && (p.join("movies").is_dir() || p.join("shows").is_dir())) {
        return (p.join("movies"), p.join("shows"));
    }
    (p.clone(), p.clone())
}
fn read_only(r: &Root) -> bool {
    !r.main && !r.rename
}
fn main_root(t: &T) -> Root {
    t.lib.roots().into_iter().next().expect("main library")
}
fn root_for(t: &T, p: &Path) -> Root {
    let rel = t.lib.rel_of(p);
    t.lib.root_of_rel(&rel).unwrap_or_else(|| main_root(t))
}
/// lib_path in server.py (ids with ".." in them are refused).
fn lp(t: &T, key: &str) -> Result<PathBuf, String> {
    if Path::new(key).components().any(|c| matches!(c, Component::ParentDir)) {
        return Err("Bad path".into());
    }
    if let Some(rest) = key.trim_start_matches('/').strip_prefix('@') {
        let rid = rest.split('/').next().unwrap_or("");
        if !t.lib.roots().iter().any(|r| r.id == rid) {
            return Err("That library folder isn't connected".into());
        }
    }
    t.lib.path_of(key).ok_or_else(|| "That library folder isn't connected".to_string())
}
/// Path.resolve() without needing the file to exist.
fn resolve(p: &Path) -> PathBuf {
    if let Ok(r) = p.canonicalize() {
        return r;
    }
    match (p.parent(), p.file_name()) {
        (Some(par), Some(n)) => resolve(par).join(n),
        _ => p.to_path_buf(),
    }
}
fn inside_lib(t: &T, p: &Path) -> bool {
    let rp = resolve(p);
    t.lib.roots().iter().any(|r| rp.starts_with(&r.real))
}
fn protected_dirs(t: &T) -> HashSet<PathBuf> {
    let mut out = HashSet::new();
    for r in t.lib.roots() {
        out.insert(r.path.clone());
        if r.path.exists() {
            let (m, s) = root_dirs(&r);
            out.insert(m);
            out.insert(s);
        }
    }
    out
}

/// safe_fs_name in server.py: unsafe characters become spaces, runs of 2+ whitespace become one space.
pub fn safe_fs_name(name: &str) -> String {
    let s: String = name.chars().map(|c| if matches!(c, '\\' | '/' | ':' | '*' | '?' | '"' | '<' | '>' | '|') || (c as u32) < 0x20 { ' ' } else { c }).collect();
    let mut out = String::new();
    let mut run = String::new();
    for c in s.chars() {
        if c.is_whitespace() {
            run.push(c);
            continue;
        }
        if run.chars().count() >= 2 {
            out.push(' ');
        } else {
            out.push_str(&run);
        }
        run.clear();
        out.push(c);
    }
    if run.chars().count() >= 2 {
        out.push(' ');
    } else {
        out.push_str(&run);
    }
    let s = out.trim().trim_matches('.');
    let s: String = s.chars().take(180).collect();
    if s.is_empty() {
        "Untitled".into()
    } else {
        s
    }
}

fn unique_path(p: &Path) -> PathBuf {
    if !p.exists() {
        return p.to_path_buf();
    }
    let (st, suf) = split_ext(&name_of(p));
    let mut n = 2;
    loop {
        let c = p.with_file_name(format!("{} ({}){}", st, n, suf));
        if !c.exists() {
            return c;
        }
        n += 1;
    }
}

/// Subtitles/thumbs/json that belong to a video: same stem + '.' + anything.
fn sidecars(video: &Path) -> Vec<PathBuf> {
    let pre = format!("{}.", stem(video));
    let Some(par) = video.parent() else { return vec![] };
    let mut out: Vec<PathBuf> = std::fs::read_dir(par)
        .map(|rd| rd.flatten().map(|e| e.path()).filter(|f| f != video && f.is_file() && name_of(f).starts_with(&pre) && !is_video_ext(f)).collect())
        .unwrap_or_default();
    out.sort();
    out
}

fn mv(src: &Path, dst: &Path) -> std::io::Result<()> {
    if std::fs::rename(src, dst).is_ok() {
        return Ok(());
    }
    std::fs::copy(src, dst)?;
    std::fs::remove_file(src)
}

// ---------------------------------------------------------------- the undo log

struct Log {
    id: String,
    at: f64,
    kind: String,
    moves: Vec<Value>,
    infos: Vec<Value>,
    deleted: Vec<Value>,
    dirs: Vec<Value>,
}

impl Log {
    fn new(kind: &str) -> Log {
        Log { id: sha10(10), at: now(), kind: kind.into(), moves: vec![], infos: vec![], deleted: vec![], dirs: vec![] }
    }
    fn value(&self) -> Value {
        json!({"id": self.id, "at": self.at, "kind": self.kind, "moves": self.moves, "infos": self.infos, "deleted": self.deleted, "dirs": self.dirs})
    }
}

fn rename_log(t: &T) -> PathBuf {
    t.data().join("rename_log.json")
}

fn save_log(t: &T, log: &Log) {
    if log.moves.is_empty() && log.infos.is_empty() {
        return;
    }
    let _g = log_lock();
    let f = rename_log(t);
    let mut logs = if f.exists() { arr(&read_json(&f)["logs"]) } else { vec![] };
    logs.push(log.value());
    let start = logs.len().saturating_sub(50);
    let _ = std::fs::create_dir_all(t.data());
    let _ = write_json(&f, &json!({"logs": logs[start..]}));
}

fn move_file(t: &T, src: &Path, dst: &Path, log: &mut Log) -> Result<PathBuf, String> {
    if let Some(p) = dst.parent() {
        std::fs::create_dir_all(p).map_err(|e| e.to_string())?;
    }
    let dst = if dst.exists() { unique_path(dst) } else { dst.to_path_buf() };
    let from = t.lib.rel_of(src);
    mv(src, &dst).map_err(|e| e.to_string())?;
    log.moves.push(json!({"from": from, "to": t.lib.rel_of(&dst)}));
    // two copies of the same episode now side by side: keep the better one, the other goes to the Trash
    if t.lib.best_copy_on() && crate::bestcopy::is_video(&dst) {
        let retired = crate::bestcopy::settle_always(&dst);
        if retired.iter().any(|r| r == &dst) {
            log.moves.pop(); // the moved file itself was the worse copy: it's in the Trash, not at `dst`
        }
    }
    Ok(dst)
}

/// Paths in the undo log: library ids, or 'abs:' for Nimbus's own overlay files.
fn log_key(t: &T, p: &Path) -> String {
    let r = t.lib.rel_of(p);
    if r.is_empty() {
        format!("abs:{}", p.to_string_lossy())
    } else {
        r
    }
}

fn log_path(t: &T, key: &str) -> Result<PathBuf, String> {
    if let Some(rest) = key.strip_prefix("abs:") {
        let p = PathBuf::from(rest);
        if !resolve(&p).starts_with(resolve(&t.data())) {
            return Err("Bad undo entry".into());
        }
        return Ok(p);
    }
    lp(t, key)
}

fn write_info_logged(t: &T, path: &Path, info: &Map<String, Value>, log: &mut Log) -> Result<(), String> {
    let before = if path.exists() { std::fs::read_to_string(path).ok().map(Value::String).unwrap_or(Value::Null) } else { Value::Null };
    let k = log_key(t, path);
    if !log.infos.iter().any(|x| x["path"] == json!(k)) {
        log.infos.push(json!({"path": k, "before": before}));
    }
    if let Some(p) = path.parent() {
        let _ = std::fs::create_dir_all(p);
    }
    write_json(path, &Value::Object(info.clone())).map_err(|e| e.to_string())
}

fn remove_if_empty(t: &T, d: &Path, log: &mut Log, extra_ok: &[&str]) {
    if !d.exists() || protected_dirs(t).contains(d) || !inside_lib(t, d) {
        return;
    }
    let Ok(rd) = std::fs::read_dir(d) else { return };
    let left: Vec<PathBuf> = rd.flatten().map(|e| e.path()).filter(|x| !name_of(x).starts_with('.')).collect();
    if !left.iter().all(|x| x.is_file() && extra_ok.contains(&name_of(x).as_str())) {
        return;
    }
    for x in &left {
        let Ok(before) = std::fs::read_to_string(x) else { return };
        log.deleted.push(json!({"path": t.lib.rel_of(x), "content": before}));
        if std::fs::remove_file(x).is_err() {
            return;
        }
    }
    if let Ok(rd) = std::fs::read_dir(d) {
        for x in rd.flatten().map(|e| e.path()) {
            if x.is_file() {
                let _ = std::fs::remove_file(&x);
            }
        }
    }
    if std::fs::remove_dir(d).is_ok() {
        log.dirs.push(json!(t.lib.rel_of(d)));
    }
}

fn undo_last(t: &T) -> Result<Value, String> {
    let (n, errors) = {
        let _g = log_lock();
        let f = rename_log(t);
        let mut logs = if f.exists() { arr(&read_json(&f)["logs"]) } else { vec![] };
        let Some(log) = logs.pop() else { return Err("Nothing to undo".into()) };
        let mut errors: Vec<String> = vec![];
        for d in arr(&log["dirs"]).iter().rev() {
            match lp(t, &py_str(Some(d))) {
                Ok(p) => {
                    if let Err(e) = std::fs::create_dir_all(&p) {
                        errors.push(e.to_string())
                    }
                }
                Err(e) => errors.push(e),
            }
        }
        for x in arr(&log["deleted"]) {
            match lp(t, &py_str(x.get("path"))) {
                Ok(p) => {
                    if let Err(e) = std::fs::write(&p, py_str(x.get("content"))) {
                        errors.push(e.to_string())
                    }
                }
                Err(e) => errors.push(e),
            }
        }
        let moves = arr(&log["moves"]);
        for m in moves.iter().rev() {
            let (to, from) = (py_str(m.get("to")), py_str(m.get("from")));
            let (src, dst) = match (lp(t, &to), lp(t, &from)) {
                (Ok(a), Ok(b)) => (a, b),
                (Err(e), _) | (_, Err(e)) => {
                    errors.push(e);
                    continue;
                }
            };
            if src.exists() {
                if let Some(p) = dst.parent() {
                    let _ = std::fs::create_dir_all(p);
                }
                if let Err(e) = mv(&src, &unique_path(&dst)) {
                    errors.push(format!("{}: {}", to, e));
                }
            }
        }
        let infos = arr(&log["infos"]);
        for inf in &infos {
            match log_path(t, &py_str(inf.get("path"))) {
                Ok(p) => {
                    let r = match inf.get("before") {
                        Some(Value::String(s)) => std::fs::write(&p, s),
                        _ => match std::fs::remove_file(&p) {
                            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
                            r => r,
                        },
                    };
                    if let Err(e) = r {
                        errors.push(e.to_string());
                    }
                }
                Err(e) => errors.push(e),
            }
        }
        // remove folders the tidy created that are now empty
        let keep = protected_dirs(t);
        for m in &moves {
            let Ok(p) = lp(t, &py_str(m.get("to"))) else { continue };
            let mut d = p.parent().map(|x| x.to_path_buf());
            for _ in 0..2 {
                let Some(dir) = d.clone() else { break };
                if dir.exists() && !keep.contains(&dir) {
                    let entries: Vec<PathBuf> = std::fs::read_dir(&dir).map(|rd| rd.flatten().map(|e| e.path()).collect()).unwrap_or_default();
                    if !entries.iter().any(|x| !name_of(x).starts_with('.')) {
                        for x in &entries {
                            let _ = std::fs::remove_file(x);
                        }
                        let _ = std::fs::remove_dir(&dir);
                    }
                }
                d = dir.parent().map(|x| x.to_path_buf());
            }
        }
        let _ = write_json(&f, &json!({"logs": logs}));
        (moves.len() + infos.len(), errors)
    };
    t.lib.invalidate();
    Ok(json!({"ok": true, "undone": n, "errors": errors}))
}

// ---------------------------------------------------------------- review queue, memory, seen/kept lists

fn review_file(t: &T) -> PathBuf {
    t.data().join("review.json")
}
fn load_review(t: &T) -> Vec<Value> {
    let f = review_file(t);
    if f.exists() {
        arr(&read_json(&f)["items"])
    } else {
        vec![]
    }
}
fn save_review(t: &T, items: &[Value]) {
    let _ = std::fs::create_dir_all(t.data());
    let _ = write_json(&review_file(t), &json!({ "items": items }));
}
fn list_file(t: &T, name: &str, key: &str) -> HashSet<String> {
    let f = t.data().join(name);
    if !f.exists() {
        return HashSet::new();
    }
    arr(&read_json(&f)[key]).iter().filter_map(|v| v.as_str().map(|s| s.to_string())).collect()
}
fn kept_set(t: &T) -> HashSet<String> {
    list_file(t, "tidy_kept.json", "kept")
}
fn write_list(t: &T, name: &str, key: &str, set: &HashSet<String>) {
    let mut v: Vec<&String> = set.iter().collect();
    v.sort();
    let _ = std::fs::create_dir_all(t.data());
    let _ = write_json(&t.data().join(name), &json!({ key: v }));
}

fn nt(s: &str) -> String {
    norm_title(s).join(" ")
}

/// Files that are clearly the same thing share one review question.
fn review_group_key(vr: &str, parsed: &Value) -> String {
    let n0 = nt(&py_str(if truthy(parsed.get("title")) { parsed.get("title") } else { parsed.get("hint") }));
    let n = if n0.is_empty() { stem(Path::new(vr)).to_lowercase() } else { n0 };
    let parts: Vec<&str> = vr.split('/').collect();
    if parsed.get("kind").and_then(|v| v.as_str()) == Some("episode") {
        let place = match parts.iter().position(|p| *p == "shows") {
            Some(i) => {
                if parts.len() > i + 2 {
                    parts[..i + 2].join("/")
                } else {
                    parts[..i + 1].join("/")
                }
            }
            None => parts[..parts.len().saturating_sub(1)].join("/"),
        };
        let first = if place.starts_with('@') { place.split('/').next().unwrap_or("").to_string() } else { String::new() };
        return format!("show|{}|{}", n, first);
    }
    let year = if truthy(parsed.get("year")) { py_str(parsed.get("year")) } else { String::new() };
    format!("movie|{}|{}|{}", n, year, parts[..parts.len().saturating_sub(1)].join("/"))
}

fn mem_keys(parsed: &Value) -> Vec<String> {
    if !parsed.is_object() {
        return vec![];
    }
    let kind = if parsed.get("kind").and_then(|v| v.as_str()) == Some("episode") { "show" } else { "movie" };
    let mut keys: Vec<String> = vec![];
    for f in ["title", "hint"] {
        let n = nt(&py_str(parsed.get(f).filter(|v| !v.is_null())));
        if n.is_empty() {
            continue;
        }
        let mut k = format!("{}|{}", kind, n);
        if kind == "movie" && truthy(parsed.get("year")) {
            k.push_str(&format!("|{}", py_str(parsed.get("year"))));
        }
        if !keys.contains(&k) {
            keys.push(k);
        }
    }
    keys
}
fn memory_file(t: &T) -> PathBuf {
    t.data().join("match_memory.json")
}
fn load_memory(t: &T) -> Map<String, Value> {
    let f = memory_file(t);
    if f.exists() {
        obj(read_json(&f).get("matches").cloned().unwrap_or(Value::Null))
    } else {
        Map::new()
    }
}
fn remember_match(t: &T, parsed: &Value, cand: &Value) {
    static L: Mutex<()> = Mutex::new(());
    let keys = mem_keys(parsed);
    if keys.is_empty() || !truthy(cand.get("tmdb_id")) {
        return;
    }
    let _g = L.lock().unwrap_or_else(|e| e.into_inner());
    let mut mem = load_memory(t);
    for k in keys {
        let kind = if truthy(cand.get("kind")) { cand["kind"].clone() } else { json!(if k.starts_with("show|") { "show" } else { "movie" }) };
        mem.insert(k, json!({"tmdb_id": py_int(cand.get("tmdb_id")).unwrap_or(0), "kind": kind, "title": if truthy(cand.get("title")) { cand["title"].clone() } else { json!("") }, "at": now()}));
    }
    let _ = std::fs::create_dir_all(t.data());
    let _ = write_json(&memory_file(t), &json!({ "matches": mem }));
}
fn recall_match(parsed: &Value, mem: &Map<String, Value>) -> Option<Value> {
    for k in mem_keys(parsed) {
        if let Some(m) = mem.get(&k).filter(|m| truthy(Some(m))) {
            return Some(json!({"tmdb_id": m["tmdb_id"], "kind": m["kind"], "title": m.get("title").cloned().unwrap_or(json!("")), "score": 1.0, "memory": true}));
        }
    }
    None
}

/// An episode inside a show folder whose info.json is already linked to TMDB belongs to that show.
fn show_folder_match(t: &T, vr: &str) -> Option<Value> {
    let f = lp(t, vr).ok()?;
    let root = root_for(t, &f);
    let (_m, shows) = root_dirs(&root);
    let par = f.parent()?;
    let sdir = if par.parent() == Some(shows.as_path()) {
        par.to_path_buf()
    } else if par.parent().and_then(|p| p.parent()) == Some(shows.as_path()) {
        par.parent()?.to_path_buf()
    } else {
        return None;
    };
    let ip = sdir.join("info.json");
    let info = if ip.exists() { read_json(&ip) } else { json!({}) };
    if truthy(info.get("tmdb_id")) {
        let title = if truthy(info.get("title")) { info["title"].clone() } else { json!(name_of(&sdir)) };
        return Some(json!({"tmdb_id": py_int(info.get("tmdb_id")).ok()?, "kind": "show", "title": title, "score": 1.0, "folder": true}));
    }
    None
}

// ---------------------------------------------------------------- deciding

fn f(v: &Value, k: &str) -> f64 {
    v.get(k).and_then(|x| x.as_f64()).unwrap_or(0.0)
}

fn decide(cands: &[Value], threshold: f64) -> Option<Value> {
    let top = cands.first()?;
    let second = cands.get(1).map(|c| f(c, "score")).unwrap_or(0.0);
    let twins = cands[1..].iter().any(|c| f(c, "sim") >= f(top, "sim") - 0.02 && f(c, "sim") >= 0.9);
    let (ts, gap) = (f(top, "score"), f(top, "score") - second);
    if ts >= threshold && gap >= 0.08 && !(twins && gap < 0.15) {
        return Some(top.clone());
    }
    None
}

/// Does this show have that SxxEyy on TMDB? Err only for a missing key.
fn episode_exists(t: &T, tmdb_id: i64, season: i64, episode: i64) -> Result<bool, TmdbError> {
    let sd = match t.cached(&format!("/tv/{}/season/{}", tmdb_id, season), &[]) {
        Ok(v) => v,
        Err(TmdbError::NoKey) => return Err(TmdbError::NoKey),
        Err(_) => return Ok(false),
    };
    Ok(arr(&sd["episodes"]).iter().any(|e| e.get("episode_number").and_then(|v| v.as_i64()) == Some(episode)))
}

/// decide() plus tie-breakers: exact title equality, the file's year, whether the show has that episode on TMDB,
/// then a clear popularity lead.
fn decide_smart(t: &T, cands: &[Value], threshold: f64, parsed: &Value) -> Result<Option<Value>, TmdbError> {
    let pick = decide(cands, threshold);
    if pick.is_some() || cands.is_empty() || !parsed.is_object() {
        return Ok(pick);
    }
    let want = nt(&py_str(if truthy(parsed.get("title")) { parsed.get("title") } else { parsed.get("hint") }.filter(|v| !v.is_null())));
    if want.is_empty() {
        return Ok(None);
    }
    let near: Vec<&Value> = cands.iter().take(4).filter(|c| f(c, "score") >= threshold - 0.12).collect();
    let mut exact: Vec<Value> = near.into_iter().filter(|c| nt(&py_str(c.get("title"))) == want).cloned().collect();
    if exact.is_empty() {
        return Ok(None);
    }
    if truthy(parsed.get("year")) {
        let y = parsed["year"].as_i64();
        let same: Vec<&Value> = exact.iter().filter(|c| c.get("year").and_then(|v| v.as_i64()) == y).collect();
        if same.len() == 1 {
            return Ok(Some(same[0].clone()));
        }
    }
    if parsed.get("kind").and_then(|v| v.as_str()) == Some("episode") && truthy(parsed.get("season")) && truthy(parsed.get("episode")) {
        let (s, e) = (int_or(parsed.get("season"), 1), int_or(parsed.get("episode"), 1));
        let mut has = vec![];
        for c in &exact {
            if episode_exists(t, py_int(c.get("tmdb_id")).unwrap_or(0), s, e)? {
                has.push(c.clone());
            }
        }
        if has.len() == 1 {
            return Ok(Some(has[0].clone()));
        }
        if !has.is_empty() {
            exact = has;
        }
    }
    if exact.len() == 1 && f(&exact[0], "score") >= threshold - 0.05 {
        return Ok(Some(exact[0].clone()));
    }
    let votes = |c: &Value| c.get("votes").and_then(|v| v.as_i64()).unwrap_or(0);
    exact.sort_by_key(|c| -votes(c));
    if exact.len() >= 2 && votes(&exact[0]) >= 10 * votes(&exact[1]).max(1) && f(&exact[0], "score") >= threshold - 0.08 {
        return Ok(Some(exact[0].clone()));
    }
    Ok(None)
}

fn candidates(t: &T, parsed: &Value) -> Result<Vec<Value>, TmdbError> {
    let show = parsed.get("kind").and_then(|v| v.as_str()) == Some("episode");
    let title = py_str(parsed.get("title").filter(|v| !v.is_null()));
    let hint = parsed.get("hint").and_then(|v| v.as_str());
    tmdb_candidates_cat(&t.cat, show, &title, parsed.get("year").and_then(|v| v.as_i64()), hint)
}

// ---------------------------------------------------------------- moving one file

/// Where a file should live once matched, plus the TMDB details used.
fn target_for(t: &T, video: &Path, cand: &Value, parsed: &Value) -> Result<(PathBuf, Value, Option<String>), String> {
    let root = root_for(t, video);
    let (movies, shows) = root_dirs(&root);
    let id = py_int(cand.get("tmdb_id"))?;
    let ext = suffix_lower(video);
    let pick = |d: &Value, k: &str| if truthy(d.get(k)) { py_str(d.get(k)) } else { py_str(cand.get("title").filter(|v| !v.is_null())) };
    if cand.get("kind").and_then(|v| v.as_str()) == Some("movie") {
        let d = t.cached(&format!("/movie/{}", id), &[("append_to_response".into(), json!("credits,release_dates"))]).map_err(tmdb_msg)?;
        let title = safe_fs_name(&pick(&d, "title"));
        let date = py_str(d.get("release_date").filter(|v| !v.is_null()));
        let y: String = date.chars().take(4).collect();
        let base = if y.len() == 4 && y.chars().all(|c| c.is_ascii_digit()) { format!("{} ({})", title, y) } else { title };
        return Ok((movies.join(&base).join(format!("{}{}", base, ext)), d, None));
    }
    let d = t.cached(&format!("/tv/{}", id), &[("append_to_response".into(), json!("credits,content_ratings"))]).map_err(tmdb_msg)?;
    let show = safe_fs_name(&pick(&d, "name"));
    let (sn, en) = (int_or(parsed.get("season"), 1), int_or(parsed.get("episode"), 1));
    let mut ep_name = String::new();
    if let Ok(sd) = t.cached(&format!("/tv/{}/season/{}", d.get("id").and_then(|v| v.as_i64()).unwrap_or(id), sn), &[]) {
        if let Some(ep) = arr(&sd["episodes"]).iter().find(|e| e.get("episode_number").and_then(|v| v.as_i64()) == Some(en)) {
            if truthy(ep.get("name")) {
                ep_name = safe_fs_name(&py_str(ep.get("name")));
            }
        }
    }
    let mut fname = format!("{} - S{:02}E{:02}", show, sn, en);
    if !ep_name.is_empty() {
        fname.push_str(&format!(" - {}", ep_name));
    }
    Ok((shows.join(&show).join(format!("Season {}", sn)).join(format!("{}{}", fname, ext)), d, Some(show)))
}

const ART: [&str; 5] = ["poster", "backdrop", "logo", "fanart", "cover"];

fn bring_art(t: &T, from: &Path, to: &Path, log: &mut Log) -> Result<(), String> {
    let items: Vec<PathBuf> = std::fs::read_dir(from).map(|rd| rd.flatten().map(|e| e.path()).collect()).unwrap_or_default();
    for art in items {
        if art.is_file() && ART.contains(&stem(&art).as_str()) && !to.join(name_of(&art)).exists() {
            move_file(t, &art, &to.join(name_of(&art)), log)?;
        }
    }
    Ok(())
}

/// Bonus material beside a title (Blu-ray extras: featurettes, deleted scenes, interviews, trailers…) goes into one
/// "Extras" folder inside the tidy title folder, with its subtitles. Nothing is deleted; every move is in the undo log.
fn bring_extras(t: &T, from: &Path, title_dir: &Path, log: &mut Log) -> Result<(), String> {
    // never sweep a library root or its movies/shows folder: extras there belong to no single title
    if !from.is_dir() || !inside_lib(t, from) || protected_dirs(t).iter().any(|d| resolve(d) == resolve(from)) {
        return Ok(());
    }
    let extras = title_dir.join("Extras");
    let items: Vec<PathBuf> = std::fs::read_dir(from).map(|rd| rd.flatten().map(|e| e.path()).collect()).unwrap_or_default();
    for p in items {
        let n = name_of(&p);
        if n.starts_with('.') {
            continue;
        }
        if p.is_dir() && is_extra_subdir_name(&n) {
            if resolve(&p) == resolve(&extras) {
                continue;
            }
            let files: Vec<PathBuf> = std::fs::read_dir(&p).map(|rd| rd.flatten().map(|e| e.path()).filter(|x| x.is_file()).collect()).unwrap_or_default();
            for f in files {
                if name_of(&f).starts_with('.') {
                    continue;
                }
                move_file(t, &f, &unique_path(&extras.join(name_of(&f))), log)?;
            }
            remove_if_empty(t, &p, log, &[]);
        } else if p.is_file() && is_video_ext(&p) && is_extra_file(&stem(&p)) && !is_specials_dir(from) {
            let side = sidecars(&p);
            let nv = move_file(t, &p, &unique_path(&extras.join(name_of(&p))), log)?;
            let (vst, nst) = (stem(&p), stem(&nv));
            for sc in side {
                let tail = name_of(&sc)[vst.len()..].to_string();
                move_file(t, &sc, &unique_path(&nv.with_file_name(format!("{}{}", nst, tail))), log)?;
            }
        }
    }
    Ok(())
}

fn has_video_below(d: &Path) -> bool {
    let Ok(rd) = std::fs::read_dir(d) else { return false };
    for e in rd.flatten() {
        let p = e.path();
        if p.is_dir() {
            if has_video_below(&p) {
                return true;
            }
        } else if p.is_file() && is_video(&p) {
            return true;
        }
    }
    false
}

/// The title id that holds a video (VIDEO_INDEX in server.py).
fn title_key_for(t: &T, vr: &str) -> String {
    for ti in arr(&t.lib.scan()["titles"]) {
        let hit = ti.get("videoPath").and_then(|v| v.as_str()) == Some(vr)
            || arr(&ti["episodes"]).iter().any(|e| e.get("videoPath").and_then(|v| v.as_str()) == Some(vr))
            || arr(&ti["parts"]).iter().any(|e| e.get("videoPath").and_then(|v| v.as_str()) == Some(vr));
        if hit {
            if let Some(id) = ti["id"].as_str() {
                return id.to_string();
            }
        }
    }
    vr.to_string()
}

fn apply_match(t: &T, vr: &str, cand: &Value, parsed: &Value, log: &mut Log) -> Result<String, String> {
    let video = lp(t, vr)?;
    if !inside_lib(t, &video) || !is_video(&video) {
        return Err("File not found".into());
    }
    let (dst, d, show) = target_for(t, &video, cand, parsed)?;
    let root = root_for(t, &video);
    let (movies, shows) = root_dirs(&root);
    let is_show = cand.get("kind").and_then(|v| v.as_str()) != Some("movie");
    if read_only(&root) {
        // this folder is hands-off: link the title to TMDB in Nimbus's own data, never touch the files
        let key = title_key_for(t, vr);
        let ipath = t.lib.info_path_for(&video, &key);
        let mut info = if ipath.exists() { obj(read_json(&ipath)) } else { Map::new() };
        if !is_show || info.get("tmdb_id") != d.get("id") {
            info.entry("added").or_insert(json!(now()));
            apply_tmdb_cat(&t.cat, &mut info, &d, is_show);
            write_info_logged(t, &ipath, &info, log)?;
        }
        t.lib.invalidate();
        return Ok(vr.to_string());
    }
    let old_dir = video.parent().map(|p| p.to_path_buf()).unwrap_or_default();
    let side = sidecars(&video);
    let new_video = if resolve(&dst) != resolve(&video) {
        let nv = move_file(t, &video, &dst, log)?;
        let (vst, nst) = (stem(&video), stem(&nv));
        for sc in side {
            // keep language suffixes: Old.en.srt -> New.en.srt
            let tail = name_of(&sc)[vst.len()..].to_string();
            move_file(t, &sc, &nv.with_file_name(format!("{}{}", nst, tail)), log)?;
        }
        nv
    } else {
        video.clone()
    };
    let new_dir = new_video.parent().map(|p| p.to_path_buf()).unwrap_or_default();
    if !is_show {
        let ipath = new_dir.join("info.json");
        let moved_out = old_dir != new_dir && old_dir.parent() == Some(movies.as_path());
        let mut info = if moved_out { obj(read_json(&old_dir.join("info.json"))) } else { Map::new() };
        for (k, v) in obj(read_json(&ipath)) {
            info.insert(k, v);
        }
        info.entry("added").or_insert(json!(now()));
        apply_tmdb_cat(&t.cat, &mut info, &d, false);
        write_info_logged(t, &ipath, &info, log)?;
        // bring artwork from the old folder along, then tidy away the empty folder
        if old_dir != new_dir {
            bring_extras(t, &old_dir, &new_dir, log)?;
        }
        bring_extras(t, &new_dir, &new_dir, log)?;
        if moved_out {
            bring_art(t, &old_dir, &new_dir, log)?;
            remove_if_empty(t, &old_dir, log, &["info.json"]);
        }
    } else {
        let sdir = shows.join(show.unwrap_or_default());
        let ipath = sdir.join("info.json");
        let mut info = obj(read_json(&ipath));
        if info.get("tmdb_id") != d.get("id") {
            info.entry("added").or_insert(json!(now()));
            apply_tmdb_cat(&t.cat, &mut info, &d, true);
            write_info_logged(t, &ipath, &info, log)?;
        }
        let op = old_dir.parent().map(|p| p.to_path_buf());
        let old_show = if op.as_deref() == Some(shows.as_path()) {
            Some(old_dir.clone())
        } else if op.as_ref().and_then(|p| p.parent()) == Some(shows.as_path()) {
            op.clone()
        } else {
            None
        };
        let sdir_res = resolve(&sdir);
        if resolve(&old_dir) != sdir_res && old_dir != new_dir {
            bring_extras(t, &old_dir, &sdir, log)?;
        }
        if let Some(os) = old_show.as_ref() {
            if resolve(os) != sdir_res && os != &old_dir {
                bring_extras(t, os, &sdir, log)?;
            }
        }
        if resolve(&new_dir) != sdir_res {
            bring_extras(t, &new_dir, &sdir, log)?;
        }
        bring_extras(t, &sdir, &sdir, log)?;
        let extra: &[&str] = if old_show.as_ref() == Some(&old_dir) { &["info.json"] } else { &[] };
        remove_if_empty(t, &old_dir, log, extra);
        if let Some(os) = old_show {
            if os.exists() && resolve(&os) != resolve(&sdir) {
                // the show was uploaded under another name: bring its artwork across, drop the empty folder
                bring_art(t, &os, &sdir, log)?;
                if !has_video_below(&os) {
                    let subs: Vec<PathBuf> = std::fs::read_dir(&os).map(|rd| rd.flatten().map(|e| e.path()).filter(|x| x.is_dir()).collect()).unwrap_or_default();
                    for sub in subs {
                        remove_if_empty(t, &sub, log, &[]);
                    }
                    remove_if_empty(t, &os, log, &["info.json"]);
                }
            }
        }
    }
    Ok(t.lib.rel_of(&new_video))
}

// ---------------------------------------------------------------- what needs tidying, and the job

fn titles(t: &T) -> Vec<Value> {
    arr(&t.lib.scan()["titles"])
}

/// Episodes dropped straight into shows/ (not in a show folder yet).
fn loose_show_files(t: &T) -> Vec<String> {
    let shows = main_root(t).path.join("shows");
    let mut fs: Vec<PathBuf> = std::fs::read_dir(&shows).map(|rd| rd.flatten().map(|e| e.path()).filter(|p| is_video(p)).collect()).unwrap_or_default();
    fs.sort();
    fs.iter().map(|p| t.lib.rel_of(p)).collect()
}

fn named_like_episode(stem: &str, show: &str) -> bool {
    let Some(rest) = stem.strip_prefix(&format!("{} - S", show)) else { return false };
    let b = rest.as_bytes();
    b.len() >= 5 && b[0].is_ascii_digit() && b[1].is_ascii_digit() && b[2] == b'E' && b[3].is_ascii_digit() && b[4].is_ascii_digit()
}

/// Bonus material sitting loose in a title folder (not yet in its "Extras" folder).
fn is_specials_dir(d: &Path) -> bool {
    let n = name_of(d).to_lowercase();
    n == "specials" || n.trim_start_matches("season").trim_start_matches('s').trim().chars().all(|c| c == '0') && n != "season" && n != "s" && !n.is_empty() && n.chars().any(|c| c == '0')
}

fn has_loose_extras(dir: &Path) -> bool {
    std::fs::read_dir(dir)
        .map(|rd| {
            rd.flatten().map(|e| e.path()).any(|p| {
                let n = name_of(&p);
                !n.starts_with('.')
                    && ((p.is_dir() && is_extra_subdir_name(&n) && n != "Extras" && !matches!(n.to_lowercase().as_str(), "sample" | "samples"))
                        || (p.is_file() && is_video_ext(&p) && is_extra_file(&stem(&p)) && !is_specials_dir(dir)))
            })
        })
        .unwrap_or(false)
}

fn untidy_videos(t: &T) -> Vec<String> {
    let kept = kept_set(t);
    let mut out = loose_show_files(t);
    for ti in titles(t) {
        let id = py_str(ti.get("id"));
        let vp = py_str(ti.get("videoPath").filter(|v| !v.is_null()));
        let is_movie = ti["type"] == "movie";
        let eps: Vec<String> = arr(&ti["episodes"]).iter().map(|e| py_str(e.get("videoPath"))).collect();
        if t.lib.root_of_rel(&id).map(|r| read_only(&r)).unwrap_or(false) {
            if !truthy(ti.get("tmdbId")) {
                if is_movie {
                    if !vp.is_empty() {
                        out.push(vp)
                    }
                } else {
                    out.extend(eps);
                }
            }
            continue;
        }
        if is_movie && !vp.is_empty() {
            let title = py_str(ti.get("title"));
            let want = if truthy(ti.get("year")) { format!("{} ({})", title, py_str(ti.get("year"))) } else { title };
            let loose = lp(t, &vp).ok().and_then(|a| a.parent().map(has_loose_extras)).unwrap_or(false);
            if !truthy(ti.get("tmdbId")) || stem(Path::new(&vp)) != safe_fs_name(&want) || loose {
                out.push(vp);
            }
        } else if ti["type"] == "show" {
            let show = safe_fs_name(&py_str(ti.get("title")));
            let mut queued = false;
            for e in &eps {
                if !truthy(ti.get("tmdbId")) || !named_like_episode(&stem(Path::new(e)), &show) {
                    out.push(e.clone());
                    queued = true;
                }
            }
            // loose extras in the show folder or a season folder: one episode run brings them into Extras
            if !queued {
                if let Some(first) = eps.first() {
                    let ep_dir = lp(t, first).ok().and_then(|a| a.parent().map(|p| p.to_path_buf()));
                    let show_dir = ep_dir.as_ref().and_then(|d| d.parent().map(|p| p.to_path_buf()));
                    if ep_dir.as_deref().map(has_loose_extras).unwrap_or(false) || show_dir.as_deref().map(has_loose_extras).unwrap_or(false) {
                        out.push(first.clone());
                    }
                }
            }
        }
    }
    out.into_iter().filter(|v| !kept.contains(v)).collect()
}

/// mode: auto (apply confident, queue the rest), preview (just plan).
pub fn start_tidy(t: &T, videos: Vec<String>, mode: &str) -> Result<Value, String> {
    if !t.has_key() {
        return Err("Matching needs a TMDB key - add one on the Home page or in Settings.".into());
    }
    let id = sha10(8);
    {
        let mut j = job().lock().unwrap_or_else(|e| e.into_inner());
        if j["status"] == "running" {
            return Err("A tidy is already running".into());
        }
        *j = json!({"id": id, "status": "running", "total": videos.len(), "done": 0, "applied": 0, "review": 0, "errors": [], "preview": [],
                    "mode": mode, "at": now()});
    }
    let (t2, mode2) = (t.clone(), mode.to_string());
    std::thread::spawn(move || tidy_run(&t2, videos, &mode2));
    Ok(json!(id))
}

enum Found {
    Ok(String, Value, Vec<Value>),
    NoKey,
}

fn tidy_run(t: &T, videos: Vec<String>, mode: &str) {
    let st = crate::admin::tidy_settings(&t.cfg());
    let threshold = st["threshold"].as_f64().unwrap_or(0.9);
    let mut log = Log::new("tidy");
    let vset: HashSet<&String> = videos.iter().collect();
    let mut review: Vec<Value> = load_review(t).into_iter().filter(|r| !vset.contains(&py_str(r.get("video")))).collect();
    let mem = load_memory(t);
    let next = AtomicUsize::new(0);
    let stop = AtomicBool::new(false);
    let (tx, rx) = std::sync::mpsc::channel::<Found>();
    std::thread::scope(|s| {
        for _ in 0..4.min(videos.len().max(1)) {
            let tx = tx.clone();
            let (videos, next, stop, mem) = (&videos, &next, &stop, &mem);
            s.spawn(move || loop {
                if stop.load(Ordering::SeqCst) {
                    break;
                }
                let i = next.fetch_add(1, Ordering::SeqCst);
                let Some(vr) = videos.get(i) else { break };
                let parsed = parse_media_full(vr);
                let episode = parsed["kind"] == "episode";
                let known = recall_match(&parsed, mem).or_else(|| if episode { show_folder_match(t, vr) } else { None });
                let cands = match known {
                    Some(k) => vec![k],
                    None => match candidates(t, &parsed) {
                        Ok(c) => {
                            if episode && !c.is_empty() {
                                let _ = decide_smart(t, &c, threshold, &parsed); // warms the season lookups
                            }
                            c
                        }
                        Err(_) => {
                            let _ = tx.send(Found::NoKey);
                            break;
                        }
                    },
                };
                if tx.send(Found::Ok(vr.clone(), parsed, cands)).is_err() {
                    break;
                }
            });
        }
        drop(tx);
        for found in rx.iter() {
            let (vr, parsed, cands) = match found {
                Found::NoKey => {
                    job_push("errors", json!("No TMDB key"));
                    stop.store(true, Ordering::SeqCst);
                    break;
                }
                Found::Ok(a, b, c) => (a, b, c),
            };
            let episode = parsed["kind"] == "episode";
            let known = if episode { show_folder_match(t, &vr).or_else(|| recall_match(&parsed, &mem)) } else { recall_match(&parsed, &mem) };
            let pick = match known {
                Some(k) => Some(k),
                None => decide_smart(t, &cands, threshold, &parsed).unwrap_or(None),
            };
            let vroot = t.lib.root_of_rel(&vr);
            let ro = vroot.as_ref().map(read_only).unwrap_or(false);
            if mode == "preview" {
                let mut to = Value::Null;
                if let (Some(p), false) = (&pick, ro) {
                    if let Ok(path) = lp(t, &vr) {
                        if let Ok((dst, _, _)) = target_for(t, &path, p, &parsed) {
                            to = json!(t.lib.rel_of(&dst));
                        }
                    }
                }
                job_push("preview", json!({"video": vr, "parsed": parsed, "pick": pick, "to": to, "candidates": cands, "linkOnly": ro}));
            } else if pick.is_some() && (ro || vroot.as_ref().map(|r| r.rename).unwrap_or_else(|| truthy(st.get("auto_rename")))) {
                match apply_match(t, &vr, pick.as_ref().unwrap_or(&Value::Null), &parsed, &mut log) {
                    Ok(_) => job_add("applied"),
                    Err(e) => job_push("errors", json!(trunc(&format!("{}: {}", name_of(Path::new(&vr)), e), 200))),
                }
            } else {
                let group = review_group_key(&vr, &parsed);
                review.push(json!({"video": vr, "name": name_of(Path::new(&vr)), "parsed": parsed, "candidates": cands, "at": now(), "group": group}));
                job_add("review");
            }
            job_add("done");
        }
        stop.store(true, Ordering::SeqCst);
        for _ in rx.iter() {}
    });
    save_log(t, &log);
    t.lib.invalidate();
    if mode != "preview" {
        save_review(t, &review);
    }
    let mut seen = list_file(t, "tidy_seen.json", "seen");
    seen.extend(videos.iter().cloned());
    write_list(t, "tidy_seen.json", "seen", &seen);
    job_edit(|j| {
        j["status"] = json!("done");
        j["log"] = json!(log.id);
    });
}

/// Apply chosen matches from the review popup or the tidy preview.
fn apply_choices(t: &T, items: &[Value]) -> Value {
    let mut log = Log::new("manual");
    let mut review = load_review(t);
    let mut results: Vec<Value> = vec![];
    let mut confirmed = 0;
    for it in items {
        let vr = py_str(it.get("video"));
        let r = (|| -> Result<Value, String> {
            let action = it.get("action").and_then(|v| v.as_str()).unwrap_or("");
            if action == "keep" || action == "skip" {
                if action == "keep" {
                    let mut k = kept_set(t);
                    k.insert(vr.clone());
                    write_list(t, "tidy_kept.json", "kept", &k);
                }
                return Ok(json!({"video": vr, "ok": true}));
            }
            let mut parsed = if truthy(it.get("parsed")) { obj(it["parsed"].clone()) } else { obj(parse_media_full(&vr)) };
            if truthy(it.get("season")) {
                parsed.insert("season".into(), json!(py_int(it.get("season"))?));
                let ep = if truthy(it.get("episode")) { py_int(it.get("episode"))? } else { int_or(parsed.get("episode"), 1) };
                parsed.insert("episode".into(), json!(ep));
            }
            let tid = it.get("tmdb_id").ok_or_else(|| "'tmdb_id'".to_string())?;
            let kind = it.get("kind").cloned().unwrap_or(json!("movie"));
            let cand = json!({"tmdb_id": py_int(Some(tid))?, "kind": kind, "title": it.get("title").cloned().unwrap_or(json!(""))});
            if cand["kind"] == "show" && parsed.get("kind").and_then(|v| v.as_str()) != Some("episode") {
                parsed.insert("kind".into(), json!("episode"));
                parsed.insert("season".into(), json!(int_or(parsed.get("season"), 1)));
                parsed.insert("episode".into(), json!(int_or(parsed.get("episode"), 1)));
            }
            let parsed = Value::Object(parsed);
            let new = apply_match(t, &vr, &cand, &parsed, &mut log)?;
            remember_match(t, &parsed, &cand);
            confirmed += 1;
            Ok(json!({"video": vr, "ok": true, "to": new}))
        })();
        match r {
            Ok(v) => {
                results.push(v);
                review.retain(|x| py_str(x.get("video")) != vr);
            }
            Err(e) => results.push(json!({"video": vr, "ok": false, "error": trunc(&e, 200)})),
        }
    }
    // Anything else waiting for review that is clearly the same show/film is filed the same way, no more questions.
    let mut auto: Vec<(String, String, String)> = vec![];
    if confirmed > 0 && !review.is_empty() {
        let mem = load_memory(t);
        for r in review.clone() {
            let rp = r.get("parsed").cloned().unwrap_or(Value::Null);
            let Some(pick) = recall_match(&rp, &mem) else { continue };
            let vr = py_str(r.get("video"));
            let parsed = if truthy(Some(&rp)) { rp } else { parse_media_full(&vr) };
            if pick["kind"] == "show" && parsed.get("kind").and_then(|v| v.as_str()) != Some("episode") {
                continue;
            }
            if let Ok(new) = apply_match(t, &vr, &pick, &parsed, &mut log) {
                auto.push((vr.clone(), new, py_str(pick.get("title"))));
                review.retain(|x| py_str(x.get("video")) != vr);
            }
        }
    }
    save_log(t, &log);
    save_review(t, &review);
    let mut out = json!({"ok": true, "results": results});
    if !auto.is_empty() {
        let mut titles: Vec<String> = auto.iter().map(|a| a.2.clone()).filter(|s| !s.is_empty()).collect::<HashSet<_>>().into_iter().collect();
        titles.sort();
        out["auto"] = json!({"count": auto.len(), "titles": titles, "videos": auto.iter().map(|a| a.0.clone()).collect::<Vec<_>>(), "undo": log.id});
    }
    out
}

fn tidy_status(t: &T) -> Value {
    let mut rv = load_review(t);
    for r in rv.iter_mut() {
        if !truthy(r.get("group")) {
            let g = review_group_key(&py_str(r.get("video")), r.get("parsed").unwrap_or(&Value::Null));
            r["group"] = json!(g);
        }
    }
    let f = rename_log(t);
    let can_undo = f.exists() && truthy(read_json(&f).get("logs"));
    json!({"job": job_get(), "review": rv, "settings": crate::admin::tidy_settings(&t.cfg()), "canUndo": can_undo, "tmdb": t.has_key()})
}

/// The /api/library extras for someone who manages the library: review questions (groups) and files waiting.
pub fn review_counts(c: &Ctx) -> (usize, usize) {
    let t = T::of(c);
    let rv = load_review(&t);
    let groups: HashSet<String> = rv
        .iter()
        .map(|r| if truthy(r.get("group")) { py_str(r.get("group")) } else { review_group_key(&py_str(r.get("video")), r.get("parsed").unwrap_or(&Value::Null)) })
        .collect();
    (groups.len(), rv.len())
}

/// Identify everything in one folder that isn't linked to TMDB yet (renaming only if that folder allows).
pub fn folder_tidy(c: &Ctx, rid: &str) -> Value {
    let t = T::of(c);
    if !t.has_key() || running() {
        return Value::Null;
    }
    let kept = kept_set(&t);
    let pre = format!("@{}/", rid);
    let mut todo: Vec<String> = vec![];
    for ti in titles(&t) {
        let id = py_str(ti.get("id"));
        let mut ids = vec![id.clone()];
        ids.extend(arr(&ti["copies"]).iter().map(|v| py_str(Some(v))));
        ids.extend(arr(&ti["merged"]).iter().map(|v| py_str(Some(v))));
        let linked = truthy(ti.get("tmdbId"));
        if linked && !(!id.starts_with(&pre) && ids.iter().any(|i| i.starts_with(&pre))) {
            continue;
        }
        let vp = py_str(ti.get("videoPath").filter(|v| !v.is_null()));
        if ti["type"] == "movie" && vp.starts_with(&pre) && !linked {
            todo.push(vp);
        }
        for e in arr(&ti["episodes"]) {
            let ev = py_str(e.get("videoPath"));
            if ev.starts_with(&pre) && !linked {
                todo.push(ev);
            }
        }
    }
    todo.retain(|v| !kept.contains(v));
    if todo.is_empty() {
        return Value::Null;
    }
    todo.truncate(400);
    start_tidy(&t, todo, "auto").unwrap_or(Value::Null)
}

/// Files dropped straight into the library get matched in the background (if a key and the setting allow).
pub fn maybe_auto_tidy(c: &Ctx, lib: &Value) {
    static LAST: Mutex<f64> = Mutex::new(0.0);
    let t = T::of(c);
    {
        let mut last = LAST.lock().unwrap_or_else(|e| e.into_inner());
        if now() - *last < 20.0 || running() || !t.has_key() {
            return;
        }
        *last = now();
    }
    let auto = truthy(crate::admin::tidy_settings(&t.cfg()).get("auto_rename"));
    let seen = list_file(&t, "tidy_seen.json", "seen");
    let mut todo: Vec<String> = if auto { loose_show_files(&t).into_iter().filter(|v| !seen.contains(v)).collect() } else { vec![] };
    for ti in arr(&lib["titles"]) {
        if truthy(ti.get("tmdbId")) {
            continue;
        }
        if t.lib.root_of_rel(&py_str(ti.get("id"))).map(|r| r.main).unwrap_or(false) && !auto {
            continue;
        }
        let vp = py_str(ti.get("videoPath").filter(|v| !v.is_null()));
        if ti["type"] == "movie" && !vp.is_empty() && !seen.contains(&vp) {
            todo.push(vp);
        } else if ti["type"] == "show" {
            todo.extend(arr(&ti["episodes"]).iter().map(|e| py_str(e.get("videoPath"))).filter(|v| !seen.contains(v)));
        }
    }
    if !todo.is_empty() {
        todo.truncate(300);
        let _ = start_tidy(&t, todo, "auto");
    }
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if c.get() && c.path == "/api/tidy/status" {
        if !c.can_manage {
            // file names waiting for review are the library manager's business
            return Some(Resp::json(&json!({"job": null, "review": [], "settings": {}, "canUndo": false, "tmdb": true}), 200));
        }
        return Some(Resp::json(&tidy_status(&T::of(c)), 200));
    }
    if c.post() && c.path == "/api/identify" {
        if !c.can_manage {
            return Some(Resp::error(403, NOT_HERE));
        }
        let body = match c.body(100_000) {
            Ok(b) => b,
            Err(e) => return Some(Resp::error(400, &e)),
        };
        let t = T::of(c);
        return Some(crate::routes::ok_json(identify(c, &t, &body)));
    }
    if !(c.post() && matches!(c.path, "/api/tidy" | "/api/tidy/apply" | "/api/tidy/undo")) {
        return None;
    }
    if !c.can_manage {
        return Some(Resp::error(403, NOT_HERE));
    }
    let t = T::of(c);
    let body = match c.body(5_000_000) {
        Ok(b) => b,
        Err(e) => return Some(Resp::error(400, &e)),
    };
    Some(crate::routes::ok_json(match c.path {
        "/api/tidy" => (|| -> Result<Value, String> {
            let given: Vec<String> = arr(&body["videos"]).iter().map(|v| py_str(Some(v))).collect();
            let vids = if !given.is_empty() { given } else if truthy(body.get("all")) { untidy_videos(&t) } else { vec![] };
            let vids: Vec<String> = vids.into_iter().filter(|v| lp(&t, v).map(|p| is_video(&p)).unwrap_or(false)).collect();
            if vids.is_empty() {
                return Ok(json!({"ok": true, "job": null, "message": "Everything already looks tidy"}));
            }
            let n = vids.len();
            let id = start_tidy(&t, vids, if truthy(body.get("preview")) { "preview" } else { "auto" })?;
            Ok(json!({"ok": true, "job": id, "count": n}))
        })(),
        "/api/tidy/apply" => Ok(apply_choices(&t, &arr(&body["items"]))),
        _ => undo_last(&t),
    }))
}

// ------------------------------------------------------------ "Fix match": the person says what a title really is

/// Episode number for a file that is being filed into a chosen season: S01E05 / 1x05 / E05 / "Ep 5", a 3-4 digit
/// "1205" that starts with the season, else the last small number in the name.
fn guess_episode(name: &str, season: i64) -> Option<i64> {
    static R: OnceLock<[regex::Regex; 3]> = OnceLock::new();
    let r = R.get_or_init(|| {
        [
            regex::Regex::new(r"(?i)(?:s\d{1,2}\s*e|\b\d{1,2}x|\bep?(?:isode)?[\s._-]*)(\d{1,3})\b").expect("re"),
            regex::Regex::new(r"\b(\d{3,4})\b").expect("re"),
            regex::Regex::new(r"\b(\d{1,3})\b").expect("re"),
        ]
    });
    let stem = Path::new(name).file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    // leave out resolutions and years so "1080p" or "2008" isn't taken for an episode
    let clean = regex::Regex::new(r"(?i)\b(?:\d{3,4}p|(?:19|20)\d{2}|x26[45]|h26[45]|\d+bit)\b").map(|x| x.replace_all(&stem, " ").into_owned()).unwrap_or(stem);
    if let Some(m) = r[0].captures(&clean) {
        return m[1].parse().ok();
    }
    for m in r[1].captures_iter(&clean) {
        let n = &m[1];
        let ss = season.to_string();
        if n.len() == ss.len() + 2 && n.starts_with(&ss) {
            return n[ss.len()..].parse().ok();
        }
    }
    r[2].captures_iter(&clean).filter_map(|m| m[1].parse::<i64>().ok()).filter(|n| (1..=300).contains(n)).last()
}

/// Forget what Nimbus learnt from an earlier (wrong) answer for files named like this, film or series.
fn forget_match(t: &T, parsed: &Value) {
    let mut p = parsed.clone();
    let mut mem = load_memory(t);
    let mut keys = vec![];
    for kind in ["movie", "episode"] {
        p["kind"] = json!(kind);
        keys.extend(mem_keys(&p));
        if kind == "movie" {
            p["year"] = Value::Null;
            keys.extend(mem_keys(&p));
            p["year"] = parsed.get("year").cloned().unwrap_or(Value::Null);
        }
    }
    let before = mem.len();
    for k in keys {
        mem.remove(&k);
    }
    if mem.len() != before {
        let _ = write_json(&memory_file(t), &json!({ "matches": mem }));
    }
}

/// POST /api/identify {id, tmdb_id, kind: "movie"|"show", title?, season?}: this title (folder or file) is really that
/// film / series. Same kind and no season → just relink it to the right TMDB entry (files stay put). A different kind
/// or a season → every file of it is refiled like a confirmed review answer (undoable with the tidy's Undo).
fn identify(c: &Ctx, t: &T, body: &Value) -> Result<Value, String> {
    let tid = crate::titles::live_title_id(c, &py_str(body.get("id")))?;
    let tm = body.get("tmdb_id").filter(|v| truthy(Some(v))).ok_or("Pick a film or series first")?;
    let kind = if body.get("kind").and_then(|v| v.as_str()) == Some("show") { "show" } else { "movie" };
    let season = if truthy(body.get("season")) { Some(py_int(body.get("season"))?) } else { None };
    if season.map(|s| !(0..=200).contains(&s)).unwrap_or(false) {
        return Err("That season number doesn't look right".into());
    }
    let all = titles(t);
    let ti = all.iter().find(|x| x["id"] == json!(tid)).cloned().ok_or("Unknown title")?;
    let was_show = ti["type"] == "show";
    let mut vids: Vec<String> = vec![];
    for v in std::iter::once(ti.get("videoPath").cloned().unwrap_or(Value::Null))
        .chain(arr(&ti["episodes"]).iter().map(|e| e.get("videoPath").cloned().unwrap_or(Value::Null)))
        .chain(arr(&ti["parts"]).iter().map(|e| e.get("videoPath").cloned().unwrap_or(Value::Null)))
        .chain(arr(&ti["versions"]).iter().map(|e| e.get("videoPath").cloned().unwrap_or(Value::Null)))
    {
        let v = py_str(Some(&v).filter(|v| !v.is_null()));
        if !v.is_empty() && !vids.contains(&v) {
            vids.push(v);
        }
    }
    for v in &vids {
        forget_match(t, &parse_media_full(v));
    }
    let cand = json!({"tmdb_id": py_int(Some(tm))?, "kind": kind, "title": body.get("title").cloned().unwrap_or(json!(""))});
    if (kind == "show") == was_show && season.is_none() {
        let r = crate::titles::tmdb_fetch(c, &tid, Some(tm))?;
        for v in &vids {
            let mut p = parse_media_full(v);
            if kind == "show" {
                p["kind"] = json!("episode");
            }
            remember_match(t, &p, &cand);
        }
        return Ok(json!({"ok": true, "id": r.get("id").cloned().unwrap_or(json!(tid)), "moved": 0}));
    }
    if vids.is_empty() {
        return Err("Nimbus couldn't find the video files of this title".into());
    }
    let root = t.lib.root_of_rel(&tid).ok_or("That library folder isn't connected")?;
    if read_only(&root) {
        return Err(format!(
            "“{}” is set to never move files, so Nimbus can't refile this as a {}. Turn on “Tidy & rename files here” for that folder in Manage → Folders, then try again.",
            root.name, if kind == "show" { "series" } else { "film" }));
    }
    // films: one file is the film, any others are extra copies of it. Series: each file is an episode.
    let mut items = vec![];
    let mut next_ep: i64 = 1;
    let mut used: HashSet<(i64, i64)> = HashSet::new();
    let mut sorted = vids.clone();
    sorted.sort_by_key(|v| v.to_lowercase());
    for v in &sorted {
        let mut parsed = obj(parse_media_full(v));
        if kind == "show" {
            let s = season.unwrap_or_else(|| int_or(parsed.get("season"), 1));
            let name = Path::new(v).file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
            let known = if parsed.get("kind").and_then(|k| k.as_str()) == Some("episode") && season.is_none() { parsed.get("episode").and_then(|e| e.as_i64()) } else { None };
            let mut e = known.or_else(|| guess_episode(&name, s)).unwrap_or(next_ep);
            while used.contains(&(s, e)) {
                e += 1;
            }
            used.insert((s, e));
            next_ep = e + 1;
            parsed.insert("kind".into(), json!("episode"));
            items.push(json!({"video": v, "tmdb_id": cand["tmdb_id"], "kind": "show", "title": cand["title"], "season": s, "episode": e, "parsed": Value::Object(parsed)}));
        } else {
            parsed.insert("kind".into(), json!("movie"));
            parsed.insert("season".into(), Value::Null);
            parsed.insert("episode".into(), Value::Null);
            items.push(json!({"video": v, "tmdb_id": cand["tmdb_id"], "kind": "movie", "title": cand["title"], "parsed": Value::Object(parsed)}));
        }
    }
    // the person's answer wins over "keep as is"
    let mut k = kept_set(t);
    if vids.iter().any(|v| k.remove(v)) {
        write_list(t, "tidy_kept.json", "kept", &k);
    }
    let r = apply_choices(t, &items);
    let res = arr(&r["results"]);
    let ok = res.iter().filter(|x| x["ok"] == json!(true)).count();
    if ok == 0 {
        return Err(res.iter().find_map(|x| x.get("error").map(|e| py_str(Some(e)))).unwrap_or_else(|| "Couldn't refile that".into()));
    }
    t.lib.invalidate();
    let first = res.iter().find(|x| x["ok"] == json!(true)).map(|x| py_str(x.get("to"))).unwrap_or_default();
    let new_id = if first.is_empty() { tid.clone() } else { title_key_for(t, &first) };
    Ok(json!({"ok": true, "id": new_id, "moved": ok, "failed": res.len() - ok, "canUndo": true}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn episode_guesses() {
        assert_eq!(guess_episode("South.Park.S12E05.720p.mkv", 12), Some(5));
        assert_eq!(guess_episode("South Park 1207 - Super Fun Time.avi", 12), Some(7));
        assert_eq!(guess_episode("12x03 Britney's New Look.mkv", 12), Some(3));
        assert_eq!(guess_episode("Episode 9 1080p.mkv", 1), Some(9));
        assert_eq!(guess_episode("JoJo - 14 [1080p].mkv", 1), Some(14));
        assert_eq!(guess_episode("Pilot (2008).mkv", 1), None);
    }

    #[test]
    fn names() {
        assert_eq!(safe_fs_name("Mission: Impossible"), "Mission Impossible");
        assert_eq!(safe_fs_name("a\u{a0}b"), "a\u{a0}b");
        assert_eq!(safe_fs_name("  ..a/b..  "), "a b");
        assert_eq!(safe_fs_name("???"), "Untitled");
        assert!(named_like_episode("Show - S01E02 - Pilot", "Show"));
        assert!(!named_like_episode("Show - S1E2", "Show"));
    }

    #[test]
    fn parse_and_group() {
        let p = parse_media_full("shows/The.Office.S02E03.720p.mkv");
        assert_eq!(p["kind"], "episode");
        assert_eq!(p["season"], 2);
        assert_eq!(p["episode"], 3);
        let m = parse_media_full("movies/The.Matrix.1999.1080p.BluRay.x264-SPARKS.mkv");
        assert_eq!(m["title"], "The Matrix");
        assert_eq!(m["year"], 1999);
        assert_eq!(review_group_key("movies/The.Matrix.1999.mkv", &m), "movie|matrix|1999|movies");
        assert_eq!(mem_keys(&m), vec!["movie|matrix|1999".to_string()]);
    }

    #[test]
    fn deciding() {
        let c = |s: f64, sim: f64| json!({"score": s, "sim": sim});
        assert!(decide(&[c(0.95, 1.0), c(0.5, 0.5)], 0.9).is_some());
        assert!(decide(&[c(0.95, 1.0), c(0.9, 0.99)], 0.9).is_none());
        assert!(decide(&[], 0.9).is_none());
    }
}
