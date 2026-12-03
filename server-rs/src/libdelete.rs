//! Bulk delete of library titles / seasons / episodes (port of server/libdelete.py), always as "show me the plan,
//! then confirm by typing".
//!
//! Safety: every path is checked to live strictly inside a library folder (the folder itself and its movies/ shows/
//! sub-folders can never be removed), symlinks are never followed (a link is unlinked, its target is left alone),
//! local disks go to the Trash, remote folders (Google Drive mounts) are deleted for good. Watch history, ratings
//! and lists are kept.
use crate::http::Resp;
use crate::library::Root;
use crate::util::{hex, py_str, truthy};
use crate::App;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};

pub(crate) const JUNK: [&str; 4] = [".ds_store", "thumbs.db", "desktop.ini", ".localized"];
const BIG: usize = 5; // more than this many titles -> the phrase carries the count

fn fmt(n: usize, word: &str) -> String {
    format!("{} {}{}", n, word, if n == 1 { "" } else { "s" })
}

pub(crate) fn is_symlink(p: &Path) -> bool {
    p.symlink_metadata().map(|m| m.file_type().is_symlink()).unwrap_or(false)
}

fn lexists(p: &Path) -> bool {
    p.symlink_metadata().is_ok()
}

pub(crate) fn lsize(p: &Path) -> u64 {
    p.symlink_metadata().map(|m| m.len()).unwrap_or(0)
}

fn name_of(p: &Path) -> String {
    p.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()
}

fn show(p: &Path) -> String {
    p.to_string_lossy().into_owned()
}

/// os.path.splitext on a file name.
fn splitext(n: &str) -> (&str, &str) {
    let lead = n.len() - n.trim_start_matches('.').len();
    match n[lead..].rfind('.') {
        Some(i) => n.split_at(lead + i),
        None => (n, ""),
    }
}

/// Every file under d without following symlinks (a symlink counts as one file).
pub(crate) fn walk(d: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    let Ok(rd) = std::fs::read_dir(d) else { return out };
    for e in rd.flatten() {
        let p = e.path();
        if e.file_type().map(|t| t.is_dir()).unwrap_or(false) {
            out.extend(walk(&p));
        } else {
            out.push(p);
        }
    }
    out
}

pub(crate) struct Planner {
    roots: Vec<Root>,
    protected: HashSet<PathBuf>,
    /// video id -> id of the (un-merged) title it belongs to
    index: HashMap<String, String>,
}

/// Path.resolve(): symlinks followed where the path exists, the rest kept as written.
fn resolve(p: &Path) -> PathBuf {
    if let Ok(r) = p.canonicalize() {
        return r;
    }
    match (p.parent(), p.file_name()) {
        (Some(parent), Some(name)) if !parent.as_os_str().is_empty() => resolve(parent).join(name),
        _ => p.to_path_buf(),
    }
}

impl Planner {
    pub(crate) fn new(app: &App, titles: &[Value]) -> Planner {
        let roots = app.lib.roots();
        let mut protected = HashSet::new();
        for r in &roots {
            protected.insert(resolve(&r.path));
            if r.path.exists() {
                // where films and shows go inside a folder
                let split = r.main || (r.kind == "auto" && (r.path.join("movies").is_dir() || r.path.join("shows").is_dir()));
                if split {
                    protected.insert(resolve(&r.path.join("movies")));
                    protected.insert(resolve(&r.path.join("shows")));
                }
            }
        }
        let mut index = HashMap::new();
        for t in titles {
            let id = t.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
            if t.get("type").and_then(|v| v.as_str()) == Some("movie") {
                if let Some(vp) = t.get("videoPath").and_then(|v| v.as_str()).filter(|s| !s.is_empty()) {
                    index.insert(vp.to_string(), id.clone());
                }
            }
            for e in t.get("episodes").and_then(|v| v.as_array()).map(|a| a.as_slice()).unwrap_or(&[]) {
                if let Some(vp) = e.get("videoPath").and_then(|v| v.as_str()) {
                    index.insert(vp.to_string(), id.clone());
                }
            }
        }
        Planner { roots, protected, index }
    }

    /// (root, real path) with the last component NOT followed, or None when outside every folder.
    pub(crate) fn anchor(&self, p: &Path) -> Option<(&Root, PathBuf)> {
        let name = p.file_name()?;
        if name == "." || name == ".." {
            return None;
        }
        let real = p.parent()?.canonicalize().ok()?.join(name);
        let mut best: Option<&Root> = None;
        for r in &self.roots {
            match real.strip_prefix(&r.real) {
                Ok(rest) if !rest.as_os_str().is_empty() => {}
                _ => continue,
            }
            if best.map(|b| show(&r.real).len() > show(&b.real).len()).unwrap_or(true) {
                best = Some(r);
            }
        }
        let best = best?;
        if self.protected.contains(&real) {
            return None;
        }
        Some((best, real))
    }

    /// An id from a client ("movies/X", "@downloads/Y.mkv") as a path (not resolved, not checked).
    fn lib_path(&self, rel: &str) -> Option<PathBuf> {
        let rel = rel.trim_start_matches('/');
        if let Some(rest) = rel.strip_prefix('@') {
            let (rid, tail) = rest.split_once('/').unwrap_or((rest, ""));
            let root = self.roots.iter().find(|r| r.id == rid)?;
            return Some(if tail.is_empty() { root.path.clone() } else { root.path.join(tail) });
        }
        let main = self.roots.iter().find(|r| r.main)?;
        Some(if rel.is_empty() { main.path.clone() } else { main.path.join(rel) })
    }

    /// The id of a path inside a library folder.
    pub(crate) fn rel(&self, p: &Path) -> Option<String> {
        let mut roots: Vec<&Root> = self.roots.iter().collect();
        roots.sort_by_key(|r| std::cmp::Reverse(show(&r.path).len()));
        let mut found: Option<(&Root, PathBuf)> = None;
        'outer: for r in roots.iter().copied() {
            for base in [&r.path, &r.real] {
                if let Ok(rest) = p.strip_prefix(base) {
                    found = Some((r, rest.to_path_buf()));
                    break 'outer;
                }
            }
        }
        if found.is_none() {
            let rp = resolve(p);
            found = roots.iter().find_map(|r| rp.strip_prefix(&r.real).ok().map(|rest| (*r, rest.to_path_buf())));
        }
        let (r, rest) = found?;
        let s = rest.components().map(|c| c.as_os_str().to_string_lossy().into_owned()).collect::<Vec<_>>().join("/");
        Some(if r.main {
            s
        } else if s.is_empty() {
            format!("@{}", r.id)
        } else {
            format!("@{}/{}", r.id, s)
        })
    }

    /// The video plus what belongs to it next to it: subtitles, File.json, File.poster.jpg, same-named copies.
    fn sidecars(&self, video: &Path) -> Vec<PathBuf> {
        let mut out = vec![video.to_path_buf()];
        let vname = name_of(video);
        let stem = splitext(&vname).0.to_string();
        let Some(parent) = video.parent() else { return out };
        let mut names: Vec<String> = match std::fs::read_dir(parent) {
            Ok(rd) => rd.flatten().map(|e| e.file_name().to_string_lossy().into_owned()).collect(),
            Err(_) => return out,
        };
        names.sort();
        for n in names {
            if n == vname || n.starts_with('.') || !n.starts_with(&stem) {
                continue;
            }
            if !n[stem.len()..].starts_with('.') {
                continue;
            }
            let f = parent.join(&n);
            if f.is_dir() && !is_symlink(&f) {
                continue;
            }
            if crate::library::is_video_ext(Path::new(&n)) && splitext(&n).0 != stem {
                continue; // "Film.Part2.mkv" next to "Film.mkv" is another video, not a sidecar
            }
            out.push(f);
        }
        out
    }

    /// A folder may go as one piece only if no video inside belongs to some other title.
    fn whole_folder_ok(&self, d: &Path, ids: &HashSet<String>) -> bool {
        if is_symlink(d) || !d.is_dir() {
            return false;
        }
        for f in walk(d) {
            if crate::library::is_video_ext(&f) && !name_of(&f).starts_with('.') {
                let Some(rel) = self.rel(&f) else { return false };
                if let Some(owner) = self.index.get(&rel) {
                    if !ids.contains(owner) {
                        return false;
                    }
                }
            }
        }
        true
    }

    /// Delete units for a whole title: [(path, is_folder)].
    pub(crate) fn title_units(&self, t: &Value) -> Vec<(PathBuf, bool)> {
        let strs = |k: &str| -> Vec<String> { t.get(k).and_then(|v| v.as_array()).map(|a| a.iter().filter_map(|x| x.as_str().map(|s| s.to_string())).collect()).unwrap_or_default() };
        let mut ids = vec![t.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string()];
        ids.extend(strs("copies"));
        ids.extend(strs("merged"));
        let idset: HashSet<String> = ids.iter().cloned().collect();
        let mut units: Vec<(PathBuf, bool)> = Vec::new();
        let mut seen: HashSet<PathBuf> = HashSet::new();
        let mut add = |units: &mut Vec<(PathBuf, bool)>, p: PathBuf, folder: bool| {
            if seen.insert(p.clone()) {
                units.push((p, folder));
            }
        };
        for tid in &ids {
            if tid.contains("/~show/") {
                continue;
            }
            let Some(node) = self.lib_path(tid) else { continue };
            if is_symlink(&node) {
                add(&mut units, node, false);
            } else if node.is_dir() {
                if self.whole_folder_ok(&node, &idset) && self.anchor(&node).is_some() {
                    add(&mut units, node, true);
                }
            } else if node.exists() {
                for f in self.sidecars(&node) {
                    add(&mut units, f, false);
                }
            }
        }
        let covered: Vec<String> = units.iter().filter(|u| u.1).map(|u| format!("{}{}", show(&u.0), std::path::MAIN_SEPARATOR)).collect();
        let vids: Vec<String> = if t.get("type").and_then(|v| v.as_str()) == Some("show") {
            t.get("episodes").and_then(|v| v.as_array()).map(|a| a.iter().filter_map(|e| e.get("videoPath").and_then(|v| v.as_str()).map(|s| s.to_string())).collect()).unwrap_or_default()
        } else {
            let mut v: Vec<String> = t.get("videoPath").and_then(|v| v.as_str()).map(|s| vec![s.to_string()]).unwrap_or_default();
            v.extend(strs("altVideos"));
            v
        };
        for vp in vids {
            if vp.is_empty() {
                continue;
            }
            let Some(v) = self.lib_path(&vp) else { continue };
            let vs = show(&v);
            if covered.iter().any(|c| vs.starts_with(c.as_str())) || !(v.exists() || is_symlink(&v)) {
                continue;
            }
            if self.anchor(&v).is_none() {
                continue; // reached through a linked folder: only the link goes, never its target
            }
            for f in self.sidecars(&v) {
                add(&mut units, f, false);
            }
        }
        units
    }

    pub(crate) fn episode_units(&self, eps: &[&Value]) -> Vec<(PathBuf, bool)> {
        let mut units = Vec::new();
        for e in eps {
            let Some(v) = e.get("videoPath").and_then(|v| v.as_str()).and_then(|vp| self.lib_path(vp)) else { continue };
            if v.exists() || is_symlink(&v) {
                units.extend(self.sidecars(&v).into_iter().map(|f| (f, false)));
            }
        }
        units
    }
}

#[derive(Debug, Clone, PartialEq)]
pub(crate) enum Sel {
    Season(i64),
    Episode(String),
}

/// Collapse the request into [(title id, None (whole) | selections)] keeping order.
pub(crate) fn norm_items(items: Option<&Value>) -> Result<Vec<(String, Option<Vec<Sel>>)>, String> {
    let mut out: Vec<(String, Option<Vec<Sel>>)> = Vec::new();
    let list: &[Value] = match items {
        Some(Value::Array(a)) => a,
        Some(v) if truthy(Some(v)) => return Err("Each item needs a title id.".into()),
        _ => &[],
    };
    for it in list {
        let tid = match it.get("id").and_then(|v| v.as_str()) {
            Some(s) if it.is_object() && !s.is_empty() => s,
            _ => return Err("Each item needs a title id.".into()),
        };
        let i = match out.iter().position(|x| x.0 == tid) {
            Some(i) => i,
            None => {
                out.push((tid.to_string(), Some(Vec::new())));
                out.len() - 1
            }
        };
        let Some(sel) = out[i].1.as_mut() else { continue };
        let given = |k: &str| it.get(k).filter(|v| !v.is_null());
        if let Some(s) = given("season") {
            let n = match s {
                Value::Number(n) => n.as_i64().or_else(|| n.as_f64().map(|f| f.trunc() as i64)),
                Value::String(x) => x.trim().parse().ok(),
                Value::Bool(b) => Some(*b as i64),
                _ => None,
            };
            sel.push(Sel::Season(n.ok_or("Season must be a number.")?));
        } else if let Some(e) = given("episode") {
            sel.push(Sel::Episode(e.as_str().ok_or("Episode must be its file id.")?.to_string()));
        } else if let Some(e) = given("episodes") {
            let bad = "Episodes must be a list of file ids.";
            for x in e.as_array().ok_or(bad)? {
                sel.push(Sel::Episode(x.as_str().ok_or(bad)?.to_string()));
            }
        } else {
            out[i].1 = None;
        }
    }
    Ok(out)
}

#[derive(Debug, Clone)]
struct Entry {
    path: String,
    mode: &'static str,
    files: u64,
    bytes: u64,
}

struct Plan {
    /// the public plan (what the page gets)
    public: Value,
    /// per item: its delete entries
    entries: Vec<Vec<Entry>>,
}

pub(crate) fn find_title<'a>(titles: &'a [Value], tid: &str) -> Option<&'a Value> {
    let has = |t: &Value, k: &str| t.get(k).and_then(|v| v.as_array()).map(|a| a.iter().any(|x| x.as_str() == Some(tid))).unwrap_or(false);
    titles.iter().find(|t| t.get("id").and_then(|v| v.as_str()) == Some(tid) || has(t, "copies") || has(t, "merged"))
}

fn build_plan(app: &App, items: Option<&Value>, scope: &Value) -> Result<Plan, String> {
    match scope.as_str() {
        Some("device") => return Err("Downloads on a device are removed by the app on that device, not by the server.".into()),
        Some("server") => {}
        _ => return Err("Unknown scope.".into()),
    }
    let wanted = norm_items(items)?;
    if wanted.is_empty() {
        return Err("Nothing selected.".into());
    }
    if wanted.len() > 5000 {
        return Err("Too many items at once.".into());
    }
    let scan = app.lib.scan_shared();
    let none = vec![];
    let titles = scan.get("titles").and_then(|v| v.as_array()).unwrap_or(&none);
    let planner = Planner::new(app, titles);
    let mut plan_items: Vec<(Value, Vec<Entry>)> = Vec::new();
    let mut all_paths: HashSet<String> = HashSet::new();
    let (mut n_titles, mut n_eps) = (0usize, 0usize);
    for (tid, sel) in &wanted {
        let t = find_title(titles, tid).ok_or("Unknown title")?;
        let is_show = t.get("type").and_then(|v| v.as_str()) == Some("show");
        let eps: Vec<&Value> = t.get("episodes").and_then(|v| v.as_array()).map(|a| a.iter().collect()).unwrap_or_default();
        let season_of = |e: &Value| e.get("season").and_then(|v| v.as_i64());
        let (mut what, mut label) = ("title", String::new());
        let mut chosen: Option<Vec<&Value>> = None;
        if let (Some(sel), true) = (sel, is_show) {
            let picked: Vec<&Value> = eps.iter().cloned().filter(|e| sel.iter().any(|s| match s {
                Sel::Season(n) => season_of(e) == Some(*n),
                Sel::Episode(p) => e.get("videoPath").and_then(|v| v.as_str()) == Some(p.as_str()) || e.get("id").and_then(|v| v.as_str()) == Some(p.as_str()),
            })).collect();
            if picked.is_empty() {
                return Err("Those episodes aren't in the library any more.".into());
            }
            if picked.len() < eps.len() {
                let is_picked = |x: &Value| picked.iter().any(|p| std::ptr::eq(*p, x));
                let mut full: Vec<i64> = picked.iter().filter_map(|e| season_of(e)).filter(|s| eps.iter().filter(|x| season_of(x) == Some(*s)).all(|x| is_picked(x))).collect();
                full.sort();
                full.dedup();
                let loose: Vec<&Value> = picked.iter().cloned().filter(|e| !season_of(e).map(|s| full.contains(&s)).unwrap_or(false)).collect();
                let mut bits = Vec::new();
                if !full.is_empty() {
                    bits.push(if full.len() < 4 { format!("Season {}", full.iter().map(|s| s.to_string()).collect::<Vec<_>>().join(", ")) } else { fmt(full.len(), "season") });
                }
                if !loose.is_empty() {
                    let keys: Vec<String> = loose.iter().take(4).map(|e| e.get("key").and_then(|v| v.as_str()).filter(|k| !k.is_empty()).unwrap_or("?").to_string()).collect();
                    bits.push(format!("{}{}", keys.join(", "), if loose.len() > 4 { format!(" +{} more", loose.len() - 4) } else { String::new() }));
                }
                what = if !full.is_empty() && loose.is_empty() { "season" } else { "episodes" };
                label = bits.join(" · ");
                chosen = Some(picked);
            }
        }
        let (units, ep_count) = match &chosen {
            None => {
                n_titles += 1;
                (planner.title_units(t), eps.len())
            }
            Some(c) => {
                n_eps += c.len();
                (planner.episode_units(c), c.len())
            }
        };
        let mut locs: Vec<Value> = Vec::new();
        let (mut files_n, mut bytes_n) = (0u64, 0u64);
        let mut entries = Vec::new();
        for (p, is_folder) in units {
            let (root, real) = planner.anchor(&p).ok_or("Refusing to touch something outside the library folders.")?;
            let key = show(&real);
            if !all_paths.insert(key.clone()) {
                continue;
            }
            let flist = if is_folder { walk(&real) } else { vec![real.clone()] };
            let size: u64 = flist.iter().map(|f| lsize(f)).sum();
            let nfiles = flist.iter().filter(|f| !JUNK.contains(&name_of(f).to_lowercase().as_str())).count() as u64;
            let mode = if root.remote { "delete" } else { "trash" };
            entries.push(Entry { path: key.clone(), mode, files: nfiles, bytes: size });
            let i = match locs.iter().position(|l| l["root"].as_str() == Some(root.id.as_str())) {
                Some(i) => i,
                None => {
                    let name = if root.main { "Library".to_string() } else if root.name.is_empty() { root.id.clone() } else { root.name.clone() };
                    locs.push(json!({"root": root.id, "name": name, "remote": root.remote, "mode": mode, "files": 0, "bytes": 0, "folder": show(&root.path), "paths": []}));
                    locs.len() - 1
                }
            };
            let loc = &mut locs[i];
            loc["files"] = json!(loc["files"].as_u64().unwrap_or(0) + nfiles);
            loc["bytes"] = json!(loc["bytes"].as_u64().unwrap_or(0) + size);
            if let Some(paths) = loc["paths"].as_array_mut() {
                if paths.len() < 200 {
                    paths.push(json!(key));
                }
            }
            files_n += nfiles;
            bytes_n += size;
        }
        let id = t.get("id").cloned().unwrap_or(Value::Null);
        let ep_json = if is_show { json!(ep_count) } else { Value::Null };
        let (year, kind) = (t.get("year").cloned().unwrap_or(Value::Null), t.get("type").cloned().unwrap_or(Value::Null));
        let title = if truthy(t.get("title")) { t["title"].clone() } else { id.clone() };
        plan_items.push((json!({"id": id, "title": title, "year": year, "type": kind,
            "what": what, "label": label, "episodes": ep_json, "files": files_n, "bytes": bytes_n, "locations": locs}), entries));
    }
    if plan_items.iter().any(|i| !i.1.is_empty()) {
        plan_items.retain(|i| !i.1.is_empty());
    }
    let all: Vec<&Entry> = plan_items.iter().flat_map(|i| i.1.iter()).collect();
    if all.is_empty() {
        return Err("There are no files to delete for that selection.".into());
    }
    let sum = |mode: Option<&str>, files: bool| -> u64 { all.iter().filter(|e| mode.map(|m| e.mode == m).unwrap_or(true)).map(|e| if files { e.files } else { e.bytes }).sum() };
    let totals = json!({"titles": n_titles, "episodes": n_eps, "files": sum(None, true), "bytes": sum(None, false),
        "trash": {"files": sum(Some("trash"), true), "bytes": sum(Some("trash"), false)},
        "permanent": {"files": sum(Some("delete"), true), "bytes": sum(Some("delete"), false)}});
    let phrase = if n_titles > BIG || n_eps > 25 || sum(Some("delete"), true) > 0 {
        if n_titles > 0 && n_eps > 0 {
            format!("delete {} and {}", fmt(n_titles, "title"), fmt(n_eps, "episode"))
        } else if n_titles > 0 {
            format!("delete {}", fmt(n_titles, "title"))
        } else {
            format!("delete {}", fmt(n_eps, "episode"))
        }
    } else {
        "I am sure".to_string()
    };
    let mut lines: Vec<String> = all.iter().map(|e| format!("{}|{}|{}", e.path, e.mode, e.bytes)).collect();
    lines.sort();
    let token = hex(&Sha256::digest(lines.join("\n").as_bytes()))[..32].to_string();
    let (items, entries): (Vec<Value>, Vec<Vec<Entry>>) = plan_items.into_iter().unzip();
    Ok(Plan { public: json!({"scope": "server", "items": items, "totals": totals, "phrase": phrase, "token": token,
        "note": "Removes it from the server for everyone. Watch history, ratings and lists are kept."}), entries })
}

// ------------------------------------------------------------------ moving to the Trash
fn trash_env() -> Option<PathBuf> {
    std::env::var_os("NIMBUS_TRASH_DIR").filter(|v| !v.is_empty()).map(PathBuf::from)
}

fn trash_dir() -> PathBuf {
    if let Some(d) = trash_env() {
        return d;
    }
    let home = PathBuf::from(std::env::var_os("HOME").unwrap_or_default());
    if cfg!(target_os = "macos") {
        return home.join(".Trash");
    }
    std::env::var_os("XDG_DATA_HOME").filter(|v| !v.is_empty()).map(PathBuf::from).unwrap_or_else(|| home.join(".local").join("share")).join("Trash").join("files")
}

fn free_name(d: &Path, name: &str) -> Result<PathBuf, String> {
    let cand = d.join(name);
    if !lexists(&cand) {
        return Ok(cand);
    }
    let (stem, ext) = splitext(name);
    let secs = crate::util::now_i().rem_euclid(86400);
    let stamp = format!("{:02}.{:02}.{:02}", secs / 3600, secs % 3600 / 60, secs % 60);
    for i in 1..1000 {
        let cand = d.join(format!("{} {}{}{}", stem, stamp, if i == 1 { String::new() } else { format!(" {}", i) }, ext));
        if !lexists(&cand) {
            return Ok(cand);
        }
    }
    Err("Couldn't find a free name in the Trash".into())
}

fn os_text(e: &std::io::Error) -> String {
    let s = e.to_string();
    match s.find(" (os error ") {
        Some(i) => s[..i].to_string(),
        None => s,
    }
}

const JXA: &str = "ObjC.import(\"Foundation\");function run(a){var e=$();var ok=$.NSFileManager.defaultManager.trashItemAtURLResultingItemURLError($.NSURL.fileURLWithPath(a[0]),null,e);if(!ok){throw new Error(e.isNil()?\"failed\":ObjC.unwrap(e.localizedDescription));}return \"ok\";}";

/// For bestcopy: the Trash on this disk, Err when there is none.
pub(crate) fn trash_one(p: &Path) -> Result<(), String> {
    to_trash(p)
}

/// Move one file or folder to the Trash. Err when it can't (the item is left where it was).
fn to_trash(p: &Path) -> Result<(), String> {
    if cfg!(target_os = "macos") && trash_env().is_none() {
        // the system call Finder uses: works on every volume, gives "Put Back", needs no Finder permission
        let r = std::process::Command::new("/usr/bin/osascript").args(["-l", "JavaScript", "-e", JXA]).arg(p).stdin(std::process::Stdio::null()).stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null()).status();
        if r.map(|s| s.success()).unwrap_or(false) && !lexists(p) {
            return Ok(());
        }
    }
    let td = trash_dir();
    std::fs::create_dir_all(&td).map_err(|e| os_text(&e))?;
    let dest = free_name(&td, &name_of(p))?;
    std::fs::rename(p, &dest).map_err(|e| {
        if trash_env().is_some() {
            return os_text(&e);
        }
        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            let dev = |x: &Path| x.metadata().map(|m| m.dev()).ok();
            if p.parent().and_then(dev).is_some() && p.parent().and_then(dev) == dev(&td) {
                return os_text(&e);
            }
        }
        "Couldn't move it to the Trash on this drive".to_string()
    })
}

pub(crate) fn remove(p: &Path) -> Result<(), String> {
    if is_symlink(p) || !p.is_dir() {
        std::fs::remove_file(p).map_err(|e| os_text(&e))
    } else {
        std::fs::remove_dir_all(p).map_err(|e| os_text(&e))
    }
}

/// Remove now-empty folders upwards (ignoring .DS_Store), never a library folder or its movies/shows folder.
pub(crate) fn prune(planner: &Planner, start: &Path) {
    let mut d = start.to_path_buf();
    for _ in 0..6 {
        if planner.anchor(&d).is_none() || is_symlink(&d) || !d.is_dir() {
            return;
        }
        let names: Vec<String> = match std::fs::read_dir(&d) {
            Ok(rd) => rd.flatten().map(|e| e.file_name().to_string_lossy().into_owned()).collect(),
            Err(_) => return,
        };
        if names.iter().any(|n| !JUNK.contains(&n.to_lowercase().as_str())) {
            return;
        }
        for n in &names {
            if std::fs::remove_file(d.join(n)).is_err() {
                return;
            }
        }
        if std::fs::remove_dir(&d).is_err() {
            return;
        }
        d = match d.parent() {
            Some(p) => p.to_path_buf(),
            None => return,
        };
    }
}

/// (answer, status)
fn execute(app: &App, items: Option<&Value>, confirm: Option<&Value>, token: Option<&Value>, scope: &Value) -> Result<(Value, u16), String> {
    let plan = build_plan(app, items, scope)?;
    if token != Some(&plan.public["token"]) {
        return Ok((json!({"ok": false, "changed": true, "error": "The library changed since you looked. Check the list again.", "plan": plan.public}), 409));
    }
    let phrase = plan.public["phrase"].as_str().unwrap_or("").to_string();
    let typed = if truthy(confirm) { py_str(confirm) } else { String::new() };
    if typed.split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase() != phrase.to_lowercase() {
        return Err(format!("Type \"{}\" to confirm.", phrase));
    }
    let scan = app.lib.scan_shared();
    let planner = Planner::new(app, scan.get("titles").and_then(|v| v.as_array()).map(|a| a.as_slice()).unwrap_or(&[]));
    let (mut done, mut failed): (Vec<Value>, Vec<Value>) = (Vec::new(), Vec::new());
    let (mut freed, mut trashed, mut removed) = (0u64, 0u64, 0u64);
    let none = vec![];
    for (item, entries) in plan.public["items"].as_array().unwrap_or(&none).iter().zip(plan.entries.iter()) {
        let mut okc = 0;
        for e in entries {
            let p = PathBuf::from(&e.path);
            // re-check right before touching anything
            let inside = planner.anchor(&p).map(|(_, real)| show(&real) == e.path).unwrap_or(false);
            if !inside {
                failed.push(json!({"title": item["title"], "path": e.path, "error": "Skipped: not inside a library folder"}));
                continue;
            }
            if !lexists(&p) {
                continue;
            }
            let r = if e.mode == "trash" && !is_symlink(&p) {
                to_trash(&p).map(|_| trashed += e.files)
            } else {
                remove(&p).map(|_| removed += e.files)
            };
            match r {
                Ok(()) => {
                    freed += e.bytes;
                    okc += 1;
                    if let Some(parent) = p.parent() {
                        prune(&planner, parent);
                    }
                }
                // report and carry on with the rest
                Err(err) => failed.push(json!({"title": item["title"], "path": e.path, "error": if err.is_empty() { "Couldn't delete".to_string() } else { err }})),
            }
        }
        if okc > 0 {
            done.push(json!({"id": item["id"], "title": item["title"], "what": item["what"], "label": item["label"]}));
            if item["what"].as_str() == Some("title") {
                if let Some(id) = item["id"].as_str() {
                    use sha1::Sha1;
                    let h = hex(Sha1::digest(id.as_bytes()).as_slice());
                    let _ = std::fs::remove_file(app.data.join("overlay").join(format!("{}.json", &h[..24])));
                }
            }
        }
    }
    app.lib.invalidate();
    Ok((json!({"ok": failed.is_empty(), "deleted": done, "failed": failed, "freed": freed, "trashed": trashed, "removed": removed}), 200))
}

pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if !(c.post() && c.path == "/api/library/delete") {
        return None;
    }
    // bulk delete: dry-run plan first, then type-to-confirm
    if c.req.body.len() > 2_000_000 {
        return Some(Resp::error(400, "Too big"));
    }
    let body: Value = if c.req.body.is_empty() {
        json!({})
    } else {
        match serde_json::from_slice(&c.req.body) {
            Ok(v) => v,
            Err(e) => return Some(Resp::error(400, &e.to_string())),
        }
    };
    let body: &Map<String, Value> = match body.as_object() {
        Some(b) => b,
        None => return Some(Resp::error(400, "Expected a JSON object.")),
    };
    let may = if c.a.active { c.a.can("delete") } else { crate::features::legacy_manage(c.app, c.req) };
    if !may {
        return Some(Resp::error(403, "Your account isn't allowed to delete from the server."));
    }
    let scope = match body.get("scope") {
        Some(s) if truthy(Some(s)) => s.clone(),
        _ => json!("server"),
    };
    if body.get("dryRun") != Some(&Value::Bool(false)) {
        return Some(match build_plan(c.app, body.get("items"), &scope) {
            Ok(p) => Resp::json(&p.public, 200),
            Err(e) => Resp::error(400, &e),
        });
    }
    Some(match execute(c.app, body.get("items"), body.get("confirm"), body.get("token"), &scope) {
        Ok((v, status)) => Resp::json(&v, status),
        Err(e) => Resp::error(400, &e),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn selections() {
        assert_eq!(norm_items(Some(&json!([{"id": "a"}, {"id": "b", "season": 2}, {"id": "b", "episode": "x.mkv"}, {"id": "a", "season": 1}, {"id": "c", "episodes": ["1", "2"]}, {"id": "b", "season": "3"}]))).unwrap(),
            vec![("a".to_string(), None), ("b".to_string(), Some(vec![Sel::Season(2), Sel::Episode("x.mkv".into()), Sel::Season(3)])), ("c".to_string(), Some(vec![Sel::Episode("1".into()), Sel::Episode("2".into())]))]);
        assert_eq!(norm_items(Some(&json!([{"id": "b", "season": 2}, {"id": "b"}, {"id": "b", "season": 1}]))).unwrap(), vec![("b".to_string(), None)]);
        assert_eq!(norm_items(Some(&json!([]))).unwrap(), vec![]);
        assert_eq!(norm_items(None).unwrap(), vec![]);
        for bad in [json!([{"season": 1}]), json!([{"id": ""}]), json!(["x"]), json!([{"id": "a", "season": "x"}]), json!([{"id": "a", "episode": 5}]), json!([{"id": "a", "episodes": [5]}]), json!([{"id": "a", "episodes": "x"}])] {
            assert!(norm_items(Some(&bad)).is_err(), "{}", bad);
        }
    }

    #[test]
    fn names() {
        assert_eq!(splitext("Film.2012.mkv"), ("Film.2012", ".mkv"));
        assert_eq!(splitext(".hidden"), (".hidden", ""));
        assert_eq!(splitext("noext"), ("noext", ""));
        assert_eq!(fmt(1, "title"), "1 title");
        assert_eq!(fmt(7, "title"), "7 titles");
    }

    #[test]
    fn trash_names_and_removal() {
        let dir = std::env::temp_dir().join(format!("nimbus-libdelete-test-{}", crate::util::token_hex(6)));
        std::fs::create_dir_all(dir.join("a/b")).unwrap();
        std::fs::write(dir.join("a/b/x.mkv"), b"12345").unwrap();
        std::fs::write(dir.join("outside.txt"), b"keep").unwrap();
        #[cfg(unix)]
        std::os::unix::fs::symlink(dir.join("outside.txt"), dir.join("a/link.txt")).unwrap();
        assert_eq!(free_name(&dir, "new.mkv").unwrap(), dir.join("new.mkv"));
        let other = free_name(&dir, "outside.txt").unwrap();
        assert!(other != dir.join("outside.txt") && name_of(&other).starts_with("outside ") && name_of(&other).ends_with(".txt"));
        assert_eq!(walk(&dir.join("a")).len(), if cfg!(unix) { 2 } else { 1 });
        #[cfg(unix)]
        {
            remove(&dir.join("a/link.txt")).unwrap();
            assert!(dir.join("outside.txt").exists());
        }
        remove(&dir.join("a")).unwrap();
        assert!(!dir.join("a").exists() && dir.join("outside.txt").exists());
        let _ = std::fs::remove_dir_all(&dir);
    }
}
