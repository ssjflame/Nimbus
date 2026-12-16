//! Adding and editing library titles: "Fix match" / fetch from TMDB (POST /api/tmdb, GET /api/tidy/search), new
//! entries (POST /api/titles, from the catalogue or typed in), metadata edits (POST /api/titles/update), the episode
//! editor (POST /api/episodes, /api/episodes/tmdb), uploads into the library (POST /api/upload, /api/autothumb) and
//! custom episode pictures (GET /api/epthumb). Ported from server/server.py with the same files (info.json, File.json
//! beside a loose film, data/overlay for folders Nimbus may not write to, data/epthumbs) and the same answers.
use crate::http::Resp;
use crate::library::{is_video, split_title_year};
use crate::routes::Ctx;
use crate::tmdb::TmdbError;
use crate::util::{hex, now, py_str, read_json, truthy, write_json};
use regex::Regex;
use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

const NOT_HERE: &str = "Adding and editing titles only works on the computer running Nimbus";
const IMAGE_EXT: [&str; 4] = [".jpg", ".jpeg", ".png", ".webp"];
const VIDEO_EXT: [&str; 19] = [".mp4", ".m4v", ".webm", ".mkv", ".mov", ".ogv", ".avi", ".wmv", ".ts", ".m2ts", ".mts", ".mpg", ".mpeg",
                               ".flv", ".3gp", ".divx", ".vob", ".ogm", ".asf"];
const DETAILS: &str = "credits,release_dates,content_ratings";

pub fn tmdb_msg(e: TmdbError) -> String {
    match e {
        TmdbError::NoKey => "No TMDB key".into(),
        TmdbError::Offline => "You're offline".into(),
        TmdbError::NotFound => "HTTP Error 404: Not Found".into(),
        TmdbError::Other(m) => m,
    }
}

fn obj(v: Value) -> Map<String, Value> {
    match v {
        Value::Object(m) => m,
        _ => Map::new(),
    }
}

fn is_virtual(key: &str) -> bool {
    key.contains("/~show/")
}

fn base_of(tid: &str) -> &str {
    tid.split("/~show/").next().unwrap_or("")
}

/// Python's int(x) for an id from a client.
fn py_int(v: &Value) -> Result<i64, String> {
    match v {
        Value::Number(n) => n.as_i64().or_else(|| n.as_f64().map(|f| f as i64)).ok_or_else(|| format!("invalid literal for int() with base 10: '{}'", n)),
        Value::Bool(b) => Ok(*b as i64),
        Value::String(s) => s.trim().parse::<i64>().map_err(|_| format!("invalid literal for int() with base 10: '{}'", s)),
        other => Err(format!("int() argument must be a string, a bytes-like object or a real number, not '{}'", if other.is_null() { "NoneType" } else { "list" })),
    }
}

fn need<'a>(body: &'a Value, k: &str) -> Result<&'a Value, String> {
    body.get(k).ok_or_else(|| format!("'{}'", k))
}

/// safe_name in server.py.
pub fn safe_name(name: &str) -> String {
    let s: String = name.chars().filter(|c| !matches!(c, '\\' | '/' | ':' | '*' | '?' | '"' | '<' | '>' | '|') && (*c as u32) > 0x1f).collect();
    let s: String = s.trim().trim_matches('.').chars().take(150).collect();
    if s.is_empty() {
        "Untitled".into()
    } else {
        s
    }
}

/// Path(name).suffix.lower()
fn py_suffix(name: &str) -> String {
    let n = name.rsplit('/').next().unwrap_or("");
    match n.rfind('.') {
        Some(i) if i > 0 && i + 1 < n.len() => n[i..].to_lowercase(),
        _ => String::new(),
    }
}

fn stem(p: &Path) -> String {
    let n = p.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    match n.rfind('.') {
        Some(i) if i > 0 && i + 1 < n.len() => n[..i].to_string(),
        _ => n,
    }
}

fn ep_key(s: i64, e: i64) -> String {
    format!("S{:02}E{:02}", s, e)
}

/// A library path for an id, when it is inside a library folder and exists (lib_path + inside_lib in server.py).
fn node_of(c: &Ctx, rel: &str) -> Option<PathBuf> {
    let p = c.app.lib.resolve(rel)?;
    if p.exists() {
        Some(p)
    } else {
        None
    }
}

fn find_title(titles: &[Value], tid: &str) -> Option<Value> {
    let has = |t: &Value, k: &str| t.get(k).and_then(|v| v.as_array()).map(|a| a.iter().any(|x| x.as_str() == Some(tid))).unwrap_or(false);
    titles.iter().find(|t| t.get("id").and_then(|v| v.as_str()) == Some(tid) || has(t, "copies") || has(t, "merged")).cloned()
}

fn titles(c: &Ctx) -> Vec<Value> {
    c.app.lib.scan_shared()["titles"].as_array().cloned().unwrap_or_default()
}

/// follow_moves in server.py: a title id a page still holds after a tidy moved its files -> the title holding them now.
pub fn follow_moves(c: &Ctx, tid: &str) -> Option<String> {
    if tid.is_empty() {
        return None;
    }
    let log = c.app.lib.data_dir().join("rename_log.json");
    if !log.exists() {
        return None;
    }
    let base = base_of(tid);
    let logs = read_json(&log).get("logs").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let start = logs.len().saturating_sub(20);
    let mut all: Option<Vec<Value>> = None;
    for l in logs[start..].iter().rev() {
        for mv in l.get("moves").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
            let (src, dst) = (py_str(mv.get("from")), py_str(mv.get("to")));
            if dst.is_empty() || !(src == base || src.starts_with(&format!("{}/", base))) {
                continue;
            }
            let ts = all.get_or_insert_with(|| titles(c));
            let mut best: Option<(&Value, usize)> = None;
            for t in ts.iter() {
                let i = base_of(t["id"].as_str().unwrap_or(""));
                if (dst == i || dst.starts_with(&format!("{}/", i))) && best.map(|b| i.len() > b.1).unwrap_or(true) {
                    best = Some((t, i.len()));
                }
            }
            if let Some((t, _)) = best {
                return t["id"].as_str().map(|s| s.to_string());
            }
        }
    }
    None
}

/// live_title_id in server.py.
pub(crate) fn live_title_id(c: &Ctx, tid: &str) -> Result<String, String> {
    let rel = if is_virtual(tid) { base_of(tid) } else { tid };
    if node_of(c, rel).is_some() {
        return Ok(tid.to_string());
    }
    follow_moves(c, tid).ok_or_else(|| "Unknown title".to_string())
}

/// show_node in server.py.
fn show_node(c: &Ctx, tid: &str) -> Result<PathBuf, String> {
    let tid = live_title_id(c, tid)?;
    let rel = if is_virtual(&tid) { base_of(&tid).to_string() } else { tid };
    node_of(c, &rel).ok_or_else(|| "Unknown title".to_string())
}

fn can_rename_title(c: &Ctx, tid: &str) -> bool {
    !is_virtual(tid) && c.app.lib.root_of_rel(tid).map(|r| r.main || r.rename).unwrap_or(false)
}

fn load_info(c: &Ctx, node: &Path, key: &str) -> (PathBuf, Map<String, Value>) {
    let ipath = c.app.lib.info_path_for(node, key);
    let info = if ipath.exists() { obj(read_json(&ipath)) } else { obj(c.app.lib.title_info(node, key)) };
    (ipath, info)
}

fn save_info(ipath: &Path, info: &Map<String, Value>) -> Result<(), String> {
    if let Some(p) = ipath.parent() {
        let _ = std::fs::create_dir_all(p);
    }
    write_json(ipath, &Value::Object(info.clone())).map_err(|e| e.to_string())
}

fn mv(src: &Path, dst: &Path) -> std::io::Result<()> {
    if std::fs::rename(src, dst).is_ok() {
        return Ok(());
    }
    std::fs::copy(src, dst)?;
    std::fs::remove_file(src)
}

/// ensure_folder in server.py: a loose film file moves into its own folder (with its sidecar files).
fn ensure_folder(node: &Path) -> Result<PathBuf, String> {
    if node.is_dir() {
        return Ok(node.to_path_buf());
    }
    let st = stem(node);
    let folder = node.with_file_name(&st);
    let _ = std::fs::create_dir(&folder);
    let parent = node.parent().map(|p| p.to_path_buf()).unwrap_or_default();
    let prefix = format!("{}.", st);
    for sib in std::fs::read_dir(&parent).map_err(|e| e.to_string())?.flatten().map(|e| e.path()).collect::<Vec<_>>() {
        let name = sib.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        if !sib.is_file() || !name.starts_with(&prefix) || sib == node {
            continue;
        }
        let rest = &name[st.len()..];
        let ext = sib.extension().map(|e| format!(".{}", e.to_string_lossy())).unwrap_or_default();
        let target = if rest == ".json" {
            folder.join("info.json")
        } else if rest.starts_with(".poster") {
            folder.join(format!("poster{}", ext))
        } else if rest.starts_with(".backdrop") {
            folder.join(format!("backdrop{}", ext))
        } else {
            folder.join(&name)
        };
        mv(&sib, &target).map_err(|e| e.to_string())?;
    }
    mv(node, &folder.join(node.file_name().unwrap_or_default())).map_err(|e| e.to_string())?;
    Ok(folder)
}

fn img(c: &Ctx, d: &Value, k: &str, size: &str) -> Value {
    c.app.cat.img(d.get(k), size)
}

/// apply_tmdb in server.py: TMDB details -> info.json fields (episode names and pictures for shows).
fn apply_tmdb(c: &Ctx, info: &mut Map<String, Value>, d: &Value, is_show: bool) {
    apply_tmdb_cat(&c.app.cat, info, d, is_show)
}

/// apply_tmdb without a request (the tidy runs in the background).
pub fn apply_tmdb_cat(cat: &crate::catalog::Catalog, info: &mut Map<String, Value>, d: &Value, is_show: bool) {
    let img = |d: &Value, k: &str, size: &str| cat.img(d.get(k), size);
    let pick = |a: &str, b: &str| -> Option<Value> { [d.get(a), d.get(b)].into_iter().flatten().find(|v| truthy(Some(v))).cloned() };
    let title = pick("title", "name").or_else(|| info.get("title").cloned()).unwrap_or(Value::Null);
    info.insert("title".into(), title);
    let date = [d.get("release_date"), d.get("first_air_date")].into_iter().flatten().find(|v| truthy(Some(v))).map(|v| py_str(Some(v))).unwrap_or_default();
    let y: String = date.chars().take(4).collect();
    if y.len() == 4 && y.chars().all(|ch| ch.is_ascii_digit()) {
        info.insert("year".into(), json!(y.parse::<i64>().unwrap_or(0)));
    }
    let desc = if truthy(d.get("overview")) { d["overview"].clone() } else { info.get("description").cloned().unwrap_or(json!("")) };
    info.insert("description".into(), desc);
    let genres: Vec<Value> = d.get("genres").and_then(|v| v.as_array()).map(|a| a.iter().map(|g| g["name"].clone()).collect()).unwrap_or_default();
    let genres = if genres.is_empty() { info.get("genres").cloned().unwrap_or(json!([])) } else { json!(genres) };
    info.insert("genres".into(), genres);
    let cast: Vec<Value> = d.get("credits").and_then(|c| c.get("cast")).and_then(|v| v.as_array()).map(|a| a.iter().take(8).map(|p| p["name"].clone()).collect()).unwrap_or_default();
    info.insert("cast".into(), json!(cast));
    if truthy(d.get("runtime")) {
        info.insert("runtime".into(), d["runtime"].clone());
    }
    let m = cat.maturity_of(d, is_show);
    if !m.is_empty() {
        info.insert("maturity".into(), json!(m));
    }
    info.insert("tmdb_id".into(), d.get("id").cloned().unwrap_or(Value::Null));
    let rating = match d.get("vote_average").and_then(|v| v.as_f64()) {
        Some(v) if v != 0.0 => json!((v * 10.0).round() / 10.0),
        _ => json!(0),
    };
    info.insert("rating".into(), rating);
    info.insert("votes".into(), if truthy(d.get("vote_count")) { d["vote_count"].clone() } else { json!(0) });
    if truthy(d.get("poster_path")) {
        info.insert("poster_url".into(), img(d, "poster_path", "w500"));
    }
    if truthy(d.get("backdrop_path")) {
        info.insert("backdrop_url".into(), img(d, "backdrop_path", "w1280"));
    }
    if is_show {
        let id = d.get("id").and_then(|v| v.as_i64()).unwrap_or(0);
        let seasons: Vec<i64> = d.get("seasons").and_then(|v| v.as_array()).map(|a| {
            a.iter().filter(|x| x.get("season_number").and_then(|n| n.as_i64()).unwrap_or(0) > 0).filter_map(|x| x["season_number"].as_i64()).take(20).collect()
        }).unwrap_or_default();
        let mut eps = info.get("episodes").cloned().map(obj).unwrap_or_default();
        // seasons regrouped from one giant TMDB season (seasonmap.rs): files numbered absolutely ("- 26") are still
        // season 1 here, before the library moves them, so their names are also filed under that absolute number
        let regrouped = d.get("nimbusLayout").is_some();
        let mut before = 0i64;
        for s in seasons {
            let sd = match cat.tmdb.cached(&format!("/tv/{}/season/{}", id, s), &[], 3.0 * 86400.0) {
                Ok(v) => v,
                Err(_) => continue,
            };
            for e in sd.get("episodes").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
                let key = ep_key(s, e.get("episode_number").and_then(|v| v.as_i64()).unwrap_or(0));
                let mut cur = eps.get(&key).cloned().map(obj).unwrap_or_default();
                cur.entry("title").or_insert_with(|| e.get("name").cloned().unwrap_or(Value::Null));
                cur.entry("description").or_insert_with(|| e.get("overview").cloned().unwrap_or(json!("")));
                if truthy(e.get("still_path")) {
                    cur.insert("still".into(), img(&e, "still_path", "w780"));
                }
                if truthy(e.get("runtime")) {
                    cur.entry("runtime").or_insert_with(|| e["runtime"].clone());
                }
                let n = e.get("episode_number").and_then(|v| v.as_i64()).unwrap_or(0);
                if regrouped && s > 1 && n > 0 {
                    eps.entry(ep_key(1, before + n)).or_insert_with(|| Value::Object(cur.clone()));
                }
                eps.insert(key, Value::Object(cur));
            }
            before += sd.get("episodes").and_then(|v| v.as_array()).map(|a| a.len() as i64).unwrap_or(0);
        }
        info.insert("episodes".into(), Value::Object(eps));
        info.insert("stills_v".into(), json!(1));
    }
}

fn details(c: &Ctx, kind: &str, tid: i64) -> Result<Value, String> {
    c.app.cat.tmdb.cached(&format!("/{}/{}", kind, tid), &[("append_to_response".into(), json!(DETAILS))], 86400.0).map_err(tmdb_msg)
}

/// tmdb_fetch in server.py: fill a library title's info.json from TMDB (search by name unless an id is known).
pub(crate) fn tmdb_fetch(c: &Ctx, title_id: &str, tmdb_id: Option<&Value>) -> Result<Value, String> {
    let mut title_id = live_title_id(c, title_id)?;
    let ts = titles(c);
    let t = find_title(&ts, &title_id);
    let virt = is_virtual(&title_id);
    let rel = if virt { base_of(&title_id).to_string() } else { title_id.clone() };
    let mut node = node_of(c, &rel).ok_or("Unknown title")?;
    let is_show = match &t {
        Some(t) => t["type"] == json!("show"),
        None => title_id.starts_with("shows/"),
    };
    if !is_show && !virt && !c.app.lib.read_only_rel(&title_id) {
        node = ensure_folder(&node)?;
        title_id = c.app.lib.rel_of(&node);
    }
    let (ipath, mut info) = load_info(c, &node, &title_id);
    let kind = if is_show { "tv" } else { "movie" };
    let given = tmdb_id.filter(|v| truthy(Some(v))).cloned().or_else(|| info.get("tmdb_id").filter(|v| truthy(Some(v))).cloned());
    let tid = match given {
        Some(v) => py_int(&v)?,
        None => {
            let (mut title, mut year) = match &t {
                Some(t) => (py_str(t.get("title")), t.get("year").cloned().unwrap_or(Value::Null)),
                None => {
                    let (n, y) = split_title_year(&node.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default());
                    (n, y.map(|y| json!(y)).unwrap_or(Value::Null))
                }
            };
            if truthy(info.get("title")) {
                title = py_str(info.get("title"));
            }
            if truthy(info.get("year")) {
                year = info["year"].clone();
            }
            let mut q: Vec<(String, Value)> = vec![("query".into(), json!(title))];
            if truthy(Some(&year)) {
                q.push((if is_show { "first_air_date_year" } else { "year" }.into(), year.clone()));
            }
            let path = format!("/search/{}", kind);
            let results = |q: &[(String, Value)]| -> Result<Vec<Value>, String> {
                Ok(c.app.cat.tmdb.get(&path, q).map_err(tmdb_msg)?.get("results").and_then(|v| v.as_array()).cloned().unwrap_or_default())
            };
            let mut res = results(&q)?;
            if res.is_empty() && truthy(Some(&year)) {
                res = results(&[("query".into(), json!(title))])?;
            }
            match res.first() {
                Some(r) => py_int(&r["id"])?,
                None => return Err(format!("No TMDB match for '{}'", title)),
            }
        }
    };
    let d = details(c, kind, tid)?;
    apply_tmdb(c, &mut info, &d, is_show);
    save_info(&ipath, &info)?;
    c.app.lib.invalidate();
    Ok(json!({"ok": true, "info": info, "id": title_id}))
}

fn main_dir(c: &Ctx) -> PathBuf {
    c.app.lib.roots().into_iter().find(|r| r.main).map(|r| r.path).unwrap_or_default()
}

/// create_from_tmdb in server.py: a library entry (no video yet) for a catalogue title, or the one already there.
fn create_from_tmdb(c: &Ctx, kind: &str, tid: &Value) -> Result<String, String> {
    let tid = py_int(tid)?;
    for t in titles(c) {
        if t.get("tmdbId").and_then(|v| v.as_i64()) == Some(tid) && t["type"] == json!(kind) {
            return Ok(py_str(t.get("id")));
        }
    }
    let is_show = kind == "show";
    let d = details(c, if is_show { "tv" } else { "movie" }, tid)?;
    let raw = [d.get("title"), d.get("name")].into_iter().flatten().find(|v| truthy(Some(v))).map(|v| py_str(Some(v))).unwrap_or_else(|| "Untitled".into());
    let title = safe_name(&raw);
    let date = [d.get("release_date"), d.get("first_air_date")].into_iter().flatten().find(|v| truthy(Some(v))).map(|v| py_str(Some(v))).unwrap_or_default();
    let y: String = date.chars().take(4).collect();
    let folder = if is_show {
        main_dir(c).join("shows").join(&title)
    } else if y.len() == 4 && y.chars().all(|ch| ch.is_ascii_digit()) {
        main_dir(c).join("movies").join(format!("{} ({})", title, y))
    } else {
        main_dir(c).join("movies").join(&title)
    };
    std::fs::create_dir_all(&folder).map_err(|e| e.to_string())?;
    let mut info = obj(read_json(&folder.join("info.json")));
    info.entry("added").or_insert_with(|| json!(now()));
    apply_tmdb(c, &mut info, &d, is_show);
    write_json(&folder.join("info.json"), &Value::Object(info)).map_err(|e| e.to_string())?;
    c.app.lib.invalidate();
    Ok(c.app.lib.rel_of(&folder))
}

fn empty_ish(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => true,
        Some(Value::String(s)) => s.is_empty(),
        Some(Value::Array(a)) => a.is_empty(),
        _ => false,
    }
}

/// create_title in server.py: a typed-in film or show (folder + info.json).
fn create_title(c: &Ctx, body: &Value) -> Result<Value, String> {
    let kind = body.get("type").map(|v| py_str(Some(v))).unwrap_or_else(|| "movie".into());
    let title = safe_name(&body.get("title").map(|v| if v.is_null() { "None".to_string() } else { py_str(Some(v)) }).unwrap_or_else(|| "Untitled".into()));
    let year = if truthy(body.get("year")) { py_str(body.get("year")).trim().to_string() } else { String::new() };
    let digits = !year.is_empty() && year.chars().all(|ch| ch.is_ascii_digit());
    let rid = if truthy(body.get("root")) { py_str(body.get("root")) } else { "main".into() };
    let roots = c.app.lib.roots();
    let root = roots.iter().find(|r| r.id == rid).or_else(|| roots.iter().find(|r| r.main)).ok_or("Unknown folder")?;
    if !root.path.is_dir() {
        return Err(format!("“{}” isn't connected right now", root.name));
    }
    let p = &root.path;
    let (mdir, sdir) = if root.main || (root.kind == "auto" && (p.join("movies").is_dir() || p.join("shows").is_dir())) {
        (p.join("movies"), p.join("shows"))
    } else {
        (p.clone(), p.clone())
    };
    let name = if digits && kind == "movie" { format!("{} ({})", title, year) } else { title };
    let folder = if kind == "show" { sdir } else { mdir }.join(name);
    std::fs::create_dir_all(&folder).map_err(|e| e.to_string())?;
    let mut info = obj(read_json(&folder.join("info.json")));
    for k in ["title", "description", "maturity", "genres", "cast", "runtime", "featured"] {
        if !empty_ish(body.get(k)) {
            info.insert(k.into(), body[k].clone());
        }
    }
    if digits {
        info.insert("year".into(), json!(year.parse::<i64>().unwrap_or(0)));
    }
    info.entry("added").or_insert_with(|| json!(now()));
    write_json(&folder.join("info.json"), &Value::Object(info)).map_err(|e| e.to_string())?;
    c.app.lib.invalidate();
    Ok(json!({"ok": true, "id": c.app.lib.rel_of(&folder)}))
}

/// update_title in server.py: the edit-details window.
fn update_title(c: &Ctx, body: &Value) -> Result<Value, String> {
    let tid = live_title_id(c, &py_str(Some(need(body, "id")?)))?;
    let rel = if is_virtual(&tid) { base_of(&tid).to_string() } else { tid.clone() };
    let node = node_of(c, &rel).ok_or("Unknown title")?;
    let (ipath, mut info) = load_info(c, &node, &tid);
    if let Some(f) = body.get("fields").and_then(|v| v.as_object()) {
        for (k, v) in f {
            if ["title", "year", "description", "genres", "maturity", "runtime", "cast", "featured", "skipIntro", "episodes"].contains(&k.as_str()) {
                if empty_ish(Some(v)) {
                    info.remove(k);
                } else {
                    info.insert(k.clone(), v.clone());
                }
            }
        }
    }
    save_info(&ipath, &info)?;
    c.app.lib.invalidate();
    Ok(json!({"ok": true}))
}

fn py_float(v: Option<&Value>) -> Result<f64, String> {
    match v {
        None | Some(Value::Null) => Ok(0.0),
        Some(Value::Number(n)) => Ok(n.as_f64().unwrap_or(0.0)),
        Some(Value::Bool(b)) => Ok(*b as i64 as f64),
        Some(Value::String(s)) => s.trim().parse::<f64>().map_err(|_| format!("could not convert string to float: '{}'", s)),
        Some(_) => Err("float() argument must be a string or a real number".into()),
    }
}

/// edit_episodes in server.py: numbers, titles, descriptions, hide / restore, skip-intro. File renames are not
/// ported yet: `rename` is accepted and nothing is moved (renamed: 0).
fn edit_episodes(c: &Ctx, body: &Value) -> Result<Value, String> {
    let tid = py_str(Some(need(body, "id")?));
    let node = show_node(c, &tid)?;
    let (ipath, mut info) = load_info(c, &node, &tid);
    let mut meta = info.get("episodes").cloned().map(obj).unwrap_or_default();
    let mut epfiles = info.get("epfiles").cloned().map(obj).unwrap_or_default();
    if let Some(si) = body.get("skipIntro") {
        if truthy(Some(si)) && truthy(si.get("end")) {
            info.insert("skipIntro".into(), json!({"start": py_float(si.get("start").filter(|v| truthy(Some(v))))?, "end": py_float(si.get("end"))?}));
        } else {
            info.remove("skipIntro");
        }
    }
    let node_real = node.canonicalize().unwrap_or_else(|_| node.clone()).to_string_lossy().into_owned();
    for e in body.get("episodes").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
        let vp = py_str(Some(need(&e, "videoPath")?));
        let ok = c.app.lib.resolve(&vp).filter(|f| f.is_file() && f.to_string_lossy().starts_with(&node_real));
        if ok.is_none() {
            return Err("That episode isn't part of this show".into());
        }
        let num = |k: &str| -> Result<i64, String> { if truthy(e.get(k)) { py_int(&e[k]) } else { Ok(1) } };
        let (s_, n_) = (num("season")?, num("episode")?);
        let key = ep_key(s_, n_);
        let mut cur = meta.get(&key).cloned().map(obj).unwrap_or_default();
        if let Some(t) = e.get("title") {
            let t = if truthy(Some(t)) { py_str(Some(t)).trim().to_string() } else { String::new() };
            cur.insert("title".into(), if t.is_empty() { Value::Null } else { json!(t) });
        }
        if let Some(d) = e.get("description") {
            cur.insert("description".into(), json!(if truthy(Some(d)) { py_str(Some(d)).trim().to_string() } else { String::new() }));
        }
        cur.retain(|_, v| !v.is_null());
        meta.insert(key, Value::Object(cur));
        let mut ov = epfiles.get(&vp).cloned().map(obj).unwrap_or_default();
        ov.insert("season".into(), json!(s_));
        ov.insert("episode".into(), json!(n_));
        if let Some(h) = e.get("hidden") {
            if truthy(Some(h)) {
                ov.insert("hidden".into(), json!(true));
            } else {
                ov.remove("hidden");
            }
        }
        if truthy(e.get("clearThumb")) {
            ov.remove("thumb");
        }
        epfiles.insert(vp, Value::Object(ov));
    }
    epfiles.retain(|_, v| truthy(Some(v)));
    info.insert("episodes".into(), Value::Object(meta));
    info.insert("epfiles".into(), Value::Object(epfiles));
    save_info(&ipath, &info)?;
    c.app.lib.invalidate();
    Ok(json!({"ok": true, "renamed": 0, "canRename": can_rename_title(c, &tid)}))
}

/// episodes_from_tmdb in server.py: titles, descriptions and pictures for every season the show has (overwritten).
fn episodes_from_tmdb(c: &Ctx, tid: &str) -> Result<Value, String> {
    let node = show_node(c, tid)?;
    let (ipath, mut info) = load_info(c, &node, tid);
    if !truthy(info.get("tmdb_id")) {
        tmdb_fetch(c, tid, None)?;
        info = load_info(c, &node, tid).1;
    }
    if !truthy(info.get("tmdb_id")) {
        return Err("Couldn't find this show on TMDB".into());
    }
    let show = py_int(&info["tmdb_id"])?;
    let t = find_title(&titles(c), tid).unwrap_or(json!({}));
    let mut seasons: std::collections::BTreeSet<i64> = std::collections::BTreeSet::new();
    for k in ["episodes", "hiddenEpisodes"] {
        for e in t.get(k).and_then(|v| v.as_array()).cloned().unwrap_or_default() {
            if let Some(s) = e.get("season").and_then(|v| v.as_i64()) {
                seasons.insert(s);
            }
        }
    }
    if seasons.is_empty() {
        seasons.insert(1);
    }
    let mut eps = info.get("episodes").cloned().map(obj).unwrap_or_default();
    let mut n = 0;
    for sn in seasons {
        let sd = match c.app.cat.tmdb.cached(&format!("/tv/{}/season/{}", show, sn), &[], 3600.0) {
            Ok(v) => v,
            Err(_) => continue,
        };
        for e in sd.get("episodes").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
            let k = ep_key(sn, e.get("episode_number").and_then(|v| v.as_i64()).unwrap_or(0));
            let mut cur = eps.get(&k).cloned().map(obj).unwrap_or_default();
            let title = if truthy(e.get("name")) { e["name"].clone() } else { cur.get("title").cloned().unwrap_or(Value::Null) };
            cur.insert("title".into(), title);
            let desc = if truthy(e.get("overview")) { e["overview"].clone() } else { cur.get("description").cloned().unwrap_or(json!("")) };
            cur.insert("description".into(), desc);
            if truthy(e.get("runtime")) {
                cur.insert("runtime".into(), e["runtime"].clone());
            }
            if truthy(e.get("still_path")) {
                cur.insert("still".into(), img(c, &e, "still_path", "w780"));
            }
            eps.insert(k, Value::Object(cur));
            n += 1;
        }
    }
    info.insert("episodes".into(), Value::Object(eps));
    info.insert("stills_v".into(), json!(1));
    write_json(&ipath, &Value::Object(info)).map_err(|e| e.to_string())?;
    c.app.lib.invalidate();
    Ok(json!({"ok": true, "updated": n}))
}

/// The uploaded bytes: main.rs writes POST /api/upload bodies to a spool file (header x-nimbus-spool).
fn spool(c: &Ctx) -> Option<PathBuf> {
    let s = c.req.header("x-nimbus-spool");
    if s.is_empty() {
        None
    } else {
        Some(PathBuf::from(s))
    }
}

fn body_len(c: &Ctx) -> u64 {
    match spool(c) {
        Some(p) => std::fs::metadata(p).map(|m| m.len()).unwrap_or(0),
        None => c.req.body.len() as u64,
    }
}

fn body_bytes(c: &Ctx) -> Vec<u8> {
    match spool(c) {
        Some(p) => std::fs::read(p).unwrap_or_default(),
        None => c.req.body.clone(),
    }
}

/// save_episode_thumb in server.py.
fn save_episode_thumb(c: &Ctx, tid: &str, vp: &str, data: &[u8], ext: &str) -> Result<Value, String> {
    let node = show_node(c, tid)?;
    let f = c.app.lib.resolve(vp).filter(|f| f.is_file()).ok_or("Unknown episode")?;
    let (ipath, mut info) = load_info(c, &node, tid);
    let mut epfiles = info.get("epfiles").cloned().map(obj).unwrap_or_default();
    let mut ov = epfiles.get(vp).cloned().map(obj).unwrap_or_default();
    let url;
    if can_rename_title(c, tid) {
        let st = stem(&f);
        for e in IMAGE_EXT.iter().chain([".thumb.jpg"].iter()) {
            let old = f.with_file_name(format!("{}{}", st, e));
            if old.exists() {
                let _ = std::fs::remove_file(&old);
            }
        }
        let dest = f.with_file_name(format!("{}{}", st, ext));
        std::fs::write(&dest, data).map_err(|e| e.to_string())?;
        ov.remove("thumb");
        url = c.app.lib.media_url(&dest);
    } else {
        let dir = c.app.lib.data_dir().join("epthumbs");
        let _ = std::fs::create_dir_all(&dir);
        let h = hex(Sha1::digest(format!("{}{}", vp, now()).as_bytes()).as_slice());
        let name = format!("{}{}", &h[..20], ext);
        std::fs::write(dir.join(&name), data).map_err(|e| e.to_string())?;
        url = json!(format!("/api/epthumb?f={}", name));
        ov.insert("thumb".into(), url.clone());
    }
    if ov.is_empty() {
        epfiles.remove(vp);
    } else {
        epfiles.insert(vp.to_string(), Value::Object(ov));
    }
    info.insert("epfiles".into(), Value::Object(epfiles));
    write_json(&ipath, &Value::Object(info)).map_err(|e| e.to_string())?;
    c.app.lib.invalidate();
    Ok(json!({"ok": true, "url": url}))
}

fn qd(c: &Ctx, k: &str, d: &str) -> String {
    let v = c.q(k);
    if v.is_empty() {
        d.to_string()
    } else {
        v
    }
}

fn q_int(c: &Ctx, k: &str) -> Result<i64, String> {
    let v = c.q(k);
    if v.is_empty() {
        return Ok(1);
    }
    v.trim().parse::<i64>().map_err(|_| format!("invalid literal for int() with base 10: '{}'", v))
}

/// upload in server.py: a poster / backdrop / logo, a film, an episode or a subtitle file into the library.
fn upload(c: &Ctx) -> Result<Value, String> {
    let role = qd(c, "role", "video");
    if role == "epthumb" {
        let ext = py_suffix(&safe_name(&qd(c, "name", "x.jpg")));
        if !IMAGE_EXT.contains(&ext.as_str()) {
            return Err("Images must be jpg, png or webp".into());
        }
        if body_len(c) > 15 * 1024 * 1024 {
            return Err("That picture is too big".into());
        }
        return save_episode_thumb(c, &c.q("id"), &c.q("video"), &body_bytes(c), &ext);
    }
    let id = c.q("id");
    if is_virtual(&id) {
        return Err("Turn on “Tidy & rename files here” for that folder to add files to this show".into());
    }
    let found = if id.is_empty() { None } else { node_of(c, &id) };
    let mut node = found.ok_or("Unknown title")?;
    let orig = safe_name(&qd(c, "name", "file"));
    let ext = py_suffix(&orig);
    let dest = match role.as_str() {
        "poster" | "backdrop" | "logo" => {
            if !IMAGE_EXT.contains(&ext.as_str()) {
                return Err("Images must be jpg, png or webp".into());
            }
            if node.is_file() {
                node = ensure_folder(&node)?;
            }
            for e in IMAGE_EXT {
                let old = node.join(format!("{}{}", role, e));
                if old.exists() {
                    let _ = std::fs::remove_file(old);
                }
            }
            node.join(format!("{}{}", role, ext))
        }
        "video" => {
            if !VIDEO_EXT.contains(&ext.as_str()) {
                return Err(format!("Unsupported video type {}", ext));
            }
            node.join(&orig)
        }
        "episode" => {
            if !VIDEO_EXT.contains(&ext.as_str()) {
                return Err(format!("Unsupported video type {}", ext));
            }
            let (s, e) = (q_int(c, "season")?, q_int(c, "episode")?);
            let t = if c.q("title").is_empty() { String::new() } else { safe_name(&c.q("title")) };
            let season_dir = node.join(format!("Season {}", s));
            let _ = std::fs::create_dir(&season_dir);
            season_dir.join(format!("{}{}{}", ep_key(s, e), if t.is_empty() { String::new() } else { format!(" - {}", t) }, ext))
        }
        "subtitle" => {
            if ext != ".srt" && ext != ".vtt" {
                return Err("Subtitles must be .srt or .vtt".into());
            }
            let video = c.app.lib.resolve(&c.q("video")).filter(|v| v.is_file()).ok_or("Unknown video")?;
            let lang = safe_name(&qd(c, "lang", "en"));
            video.with_file_name(format!("{}.{}{}", stem(&video), lang, ext))
        }
        _ => return Err("Unknown role".into()),
    };
    let tmp = dest.with_file_name(format!("{}.part", dest.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()));
    let res = match spool(c) {
        Some(sp) => mv(&sp, &tmp),
        None => std::fs::write(&tmp, &c.req.body),
    };
    if let Err(e) = res {
        let _ = std::fs::remove_file(&tmp);
        return Err(e.to_string());
    }
    std::fs::rename(&tmp, &dest).map_err(|e| e.to_string())?;
    c.app.lib.invalidate();
    Ok(json!({"ok": true, "path": c.app.lib.rel_of(&dest)}))
}

/// autothumb in server.py: a frame the browser grabbed becomes the video's thumbnail (never replaces one).
fn autothumb(c: &Ctx) -> Result<Value, String> {
    let video = c.app.lib.resolve(&c.q("video")).filter(|v| is_video(v)).ok_or("Unknown video")?;
    let dest = video.with_file_name(format!("{}.thumb.jpg", stem(&video)));
    let data = &c.req.body;
    if !dest.exists() && data.len() >= 2 && data[0] == 0xff && data[1] == 0xd8 {
        std::fs::write(&dest, data).map_err(|e| e.to_string())?;
    }
    Ok(json!({"ok": true, "url": c.app.lib.media_url(&dest)}))
}

// ---------------------------------------------------------------- matching a name to TMDB (tidy search)

pub fn norm_title(t: &str) -> Vec<String> {
    static R: OnceLock<[Regex; 3]> = OnceLock::new();
    let r = R.get_or_init(|| [Regex::new(r"[’'`]").expect("re"), Regex::new(r"[^a-z0-9]+").expect("re"), Regex::new(r"\b(the|a|an)\b").expect("re")]);
    let t = t.to_lowercase().replace('&', "and");
    let t = r[0].replace_all(&t, "");
    let t = r[1].replace_all(&t, " ");
    let t = r[2].replace_all(&t, " ");
    t.split_whitespace().map(|s| s.to_string()).collect()
}

/// difflib.SequenceMatcher(None, a, b).ratio() for short strings (no autojunk below 200 characters).
pub fn seq_ratio(a: &str, b: &str) -> f64 {
    let a: Vec<char> = a.chars().collect();
    let b: Vec<char> = b.chars().collect();
    let total = a.len() + b.len();
    if total == 0 {
        return 1.0;
    }
    let mut b2j: std::collections::HashMap<char, Vec<usize>> = std::collections::HashMap::new();
    for (j, ch) in b.iter().enumerate() {
        b2j.entry(*ch).or_default().push(j);
    }
    if b.len() >= 200 {
        let ntest = b.len() / 100 + 1;
        b2j.retain(|_, v| v.len() <= ntest);
    }
    let longest = |alo: usize, ahi: usize, blo: usize, bhi: usize| -> (usize, usize, usize) {
        let (mut bi, mut bj, mut bs) = (alo, blo, 0usize);
        let mut j2len: std::collections::HashMap<usize, usize> = std::collections::HashMap::new();
        for i in alo..ahi {
            let mut new: std::collections::HashMap<usize, usize> = std::collections::HashMap::new();
            if let Some(js) = b2j.get(&a[i]) {
                for &j in js {
                    if j < blo {
                        continue;
                    }
                    if j >= bhi {
                        break;
                    }
                    let k = if j > 0 { j2len.get(&(j - 1)).copied().unwrap_or(0) } else { 0 } + 1;
                    new.insert(j, k);
                    if k > bs {
                        bi = i + 1 - k;
                        bj = j + 1 - k;
                        bs = k;
                    }
                }
            }
            j2len = new;
        }
        (bi, bj, bs)
    };
    let mut matched = 0;
    let mut queue = vec![(0, a.len(), 0, b.len())];
    while let Some((alo, ahi, blo, bhi)) = queue.pop() {
        let (i, j, k) = longest(alo, ahi, blo, bhi);
        if k > 0 {
            matched += k;
            if alo < i && blo < j {
                queue.push((alo, i, blo, j));
            }
            if i + k < ahi && j + k < bhi {
                queue.push((i + k, ahi, j + k, bhi));
            }
        }
    }
    2.0 * matched as f64 / total as f64
}

/// title_sim in server.py.
pub fn title_sim(a: &str, b: &str) -> f64 {
    let (na, nb) = (norm_title(a).join(" "), norm_title(b).join(" "));
    if na.is_empty() || nb.is_empty() {
        return 0.0;
    }
    if na == nb {
        return 1.0;
    }
    let ratio = seq_ratio(&na, &nb);
    let sa: std::collections::HashSet<&str> = na.split(' ').collect();
    let sb: std::collections::HashSet<&str> = nb.split(' ').collect();
    let jacc = sa.intersection(&sb).count() as f64 / sa.union(&sb).count() as f64;
    ratio.max(jacc) * if ratio < 1.0 { 0.97 } else { 1.0 }
}

fn round3(x: f64) -> f64 {
    (x * 1000.0).round() / 1000.0
}

/// tmdb_candidates in server.py: up to six TMDB results for a parsed name, best first. Err only for a missing key.
pub fn tmdb_candidates(c: &Ctx, show: bool, title: &str, year: Option<i64>, hint: Option<&str>) -> Result<Vec<Value>, TmdbError> {
    tmdb_candidates_cat(&c.app.cat, show, title, year, hint)
}

/// tmdb_candidates without a request (the tidy runs in the background).
pub fn tmdb_candidates_cat(cat: &crate::catalog::Catalog, show: bool, title: &str, year: Option<i64>, hint: Option<&str>) -> Result<Vec<Value>, TmdbError> {
    let kind = if show { "tv" } else { "movie" };
    let mut queries: Vec<String> = vec![];
    for q in [Some(title), hint].into_iter().flatten() {
        if !q.is_empty() && !queries.iter().any(|x| x == q) {
            queries.push(q.to_string());
        }
    }
    let mut found: Vec<(i64, Value, String)> = vec![];
    for q in &queries {
        let mut attempts: Vec<Vec<(String, Value)>> = vec![];
        if let Some(y) = year {
            attempts.push(vec![("query".into(), json!(q)), (if show { "first_air_date_year" } else { "year" }.into(), json!(y))]);
        }
        attempts.push(vec![("query".into(), json!(q))]);
        for mut params in attempts {
            params.push(("include_adult".into(), json!("false")));
            let res = match cat.tmdb.cached(&format!("/search/{}", kind), &params, 7.0 * 86400.0) {
                Ok(v) => v.get("results").and_then(|v| v.as_array()).cloned().unwrap_or_default(),
                Err(TmdbError::NoKey) => return Err(TmdbError::NoKey),
                Err(_) => vec![],
            };
            for r in res.into_iter().take(10) {
                let id = r.get("id").and_then(|v| v.as_i64()).unwrap_or(0);
                if !found.iter().any(|f| f.0 == id) {
                    found.push((id, r, q.clone()));
                }
            }
        }
    }
    let mut out: Vec<Value> = vec![];
    for (id, r, q) in found {
        let name = [r.get("title"), r.get("name")].into_iter().flatten().find(|v| truthy(Some(v))).map(|v| py_str(Some(v))).unwrap_or_default();
        let date = [r.get("release_date"), r.get("first_air_date")].into_iter().flatten().find(|v| truthy(Some(v))).map(|v| py_str(Some(v))).unwrap_or_default();
        let y4: String = date.chars().take(4).collect();
        let ryear = if y4.len() == 4 && y4.chars().all(|ch| ch.is_ascii_digit()) { y4.parse::<i64>().ok() } else { None };
        let orig = [r.get("original_title"), r.get("original_name")].into_iter().flatten().find(|v| truthy(Some(v))).map(|v| py_str(Some(v))).unwrap_or_default();
        let mut sim = title_sim(&q, &name).max(title_sim(&q, &orig));
        let main = name.split(" - ").next().unwrap_or("").split(':').next().unwrap_or("").to_string();
        let main = {
            // re.split(r":| - ", name)[0]: whichever separator comes first
            let a = name.find(':');
            let b = name.find(" - ");
            match (a, b) {
                (Some(x), Some(y)) => name[..x.min(y)].to_string(),
                (Some(x), None) => name[..x].to_string(),
                (None, Some(y)) => name[..y].to_string(),
                (None, None) => main,
            }
        };
        if main != name {
            sim = sim.max(title_sim(&q, &main) * 0.96);
        }
        let mut yb = 0.0;
        if let (Some(py), Some(ry)) = (year, ryear) {
            let d = (py - ry).abs();
            yb = if d == 0 { 0.12 } else if d == 1 { 0.05 } else { -0.25 };
        }
        let votes = r.get("vote_count").and_then(|v| v.as_i64()).unwrap_or(0);
        let pop = (((votes + 1) as f64).log10() / 4.0).min(1.0);
        let score = (sim * 0.88 + yb + pop * 0.06).clamp(0.0, 1.0);
        let overview: String = py_str(r.get("overview")).chars().take(220).collect();
        out.push(json!({"tmdb_id": id, "kind": if show { "show" } else { "movie" }, "title": name, "year": ryear, "overview": overview,
                        "poster": cat.img(r.get("poster_path"), "w185"), "score": round3(score), "sim": round3(sim), "votes": votes}));
    }
    out.sort_by(|a, b| b["score"].as_f64().unwrap_or(0.0).partial_cmp(&a["score"].as_f64().unwrap_or(0.0)).unwrap_or(std::cmp::Ordering::Equal));
    out.truncate(6);
    Ok(out)
}

fn tidy_search(c: &Ctx) -> Value {
    static YEAR: OnceLock<Regex> = OnceLock::new();
    let q = c.q("q");
    let show = c.q("kind") == "show";
    let mut title = q.clone();
    let mut year = None;
    if let Some(m) = YEAR.get_or_init(|| Regex::new(r"\b((?:19|20)\d{2})\b").expect("re")).captures(&q) {
        let y = m.get(1).map(|g| g.as_str()).unwrap_or("");
        year = y.parse::<i64>().ok();
        title = q.replace(y, "").trim().to_string();
    }
    match tmdb_candidates(c, show, &title, year, None) {
        Ok(r) => json!({ "results": r }),
        Err(_) => json!({"results": [], "error": "no_key"}),
    }
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if c.get() {
        return match c.path {
            "/api/epthumb" => {
                static NAME: OnceLock<Regex> = OnceLock::new();
                let name = c.q("f");
                let f = c.app.lib.data_dir().join("epthumbs").join(Path::new(&name).file_name().unwrap_or_default());
                if !NAME.get_or_init(|| Regex::new(r"^[0-9a-f]{20}\.(jpg|jpeg|png|webp)$").expect("re")).is_match(&name) || !f.is_file() {
                    return Some(Resp::error(404, "Not found"));
                }
                let ctype = if name.ends_with("png") { "image/png" } else if name.ends_with("webp") { "image/webp" } else { "image/jpeg" };
                let mut r = Resp::bytes(std::fs::read(&f).unwrap_or_default(), ctype);
                r.headers.push(("Cache-Control".into(), "max-age=86400".into()));
                Some(r)
            }
            "/api/tidy/search" => {
                if !c.can_manage {
                    return Some(Resp::error(403, "Only people who manage the library can do that"));
                }
                Some(Resp::json(&tidy_search(c), 200))
            }
            _ => None,
        };
    }
    if !c.post() || !matches!(c.path, "/api/tmdb" | "/api/titles" | "/api/titles/update" | "/api/episodes" | "/api/episodes/tmdb" | "/api/upload" | "/api/autothumb") {
        return None;
    }
    if !c.can_manage {
        return Some(Resp::error(403, NOT_HERE));
    }
    c.app.lib.invalidate();
    let r = match c.path {
        "/api/upload" => upload(c),
        "/api/autothumb" => autothumb(c),
        _ => {
            let body = match c.body(4_000_000) {
                Ok(b) => b,
                Err(e) => return Some(Resp::error(400, &e)),
            };
            match c.path {
                "/api/tmdb" => need(&body, "id").and_then(|id| tmdb_fetch(c, &py_str(Some(id)), body.get("tmdb_id"))),
                "/api/titles" => {
                    if truthy(body.get("tmdb_id")) {
                        let kind = body.get("type").map(|v| py_str(Some(v))).unwrap_or_else(|| "movie".into());
                        create_from_tmdb(c, &kind, &body["tmdb_id"]).map(|id| json!({"ok": true, "id": id}))
                    } else {
                        create_title(c, &body)
                    }
                }
                "/api/titles/update" => update_title(c, &body),
                "/api/episodes" => edit_episodes(c, &body),
                _ => need(&body, "id").and_then(|id| episodes_from_tmdb(c, &py_str(Some(id)))),
            }
        }
    };
    Some(crate::routes::ok_json(r))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names() {
        assert_eq!(safe_name(" a/b:c?. "), "abc");
        assert_eq!(safe_name("..."), "Untitled");
        assert_eq!(py_suffix("Film.MKV"), ".mkv");
        assert_eq!(py_suffix(".hidden"), "");
        assert_eq!(stem(Path::new("/x/Film.2010.mkv")), "Film.2010");
    }

    #[test]
    fn similarity_matches_difflib() {
        // values from Python's difflib / title_sim
        assert!((seq_ratio("abcd", "bcde") - 0.75).abs() < 1e-9);
        assert!((seq_ratio("frieren", "frieren beyond journeys end") - 0.4117647058823529).abs() < 1e-9);
        assert_eq!(title_sim("The Matrix", "Matrix"), 1.0);
        assert_eq!(title_sim("", "x"), 0.0);
        assert_eq!(norm_title("Tom & Jerry's"), vec!["tom", "and", "jerrys"]);
    }
}
