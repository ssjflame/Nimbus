//! Storage: copy or move library titles to cloud storage (through rclone), drives and other folders.
//!
//! Destinations: every library folder; cloud storage (rclone remotes, found with `rclone listremotes` or added with
//! the wizard); local folders, external drives and mounted network shares.
//!
//! Jobs run here, one at a time, so a phone can start one and close the app. A job copies every file of a title,
//! checks each copy (size and a sampled hash locally; cloud uploads are hash-checked by rclone itself and then
//! compared by size) and, for a move, only then removes the originals. Nothing is ever overwritten: a different file
//! already at the target stops the job. Secrets never leave this computer: rclone's own config keeps them, clients
//! only see remote names and types. Owner / admins only. Rust core only (the Python fallback answers 404).
use crate::http::Resp;
use crate::libdelete::{self, Planner, Sel};
use crate::util::{read_json, write_json};
use crate::App;
use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};
use std::collections::{HashMap, HashSet};
use std::io::{BufRead, BufReader, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Condvar, Mutex, MutexGuard, OnceLock};
use std::time::{Duration, Instant};

static APP: OnceLock<Arc<App>> = OnceLock::new();

#[derive(Default)]
struct State {
    jobs: Vec<Value>,
    paused: bool,
    bwlimit: String,
    loaded: bool,
}

#[derive(Default)]
struct Cur {
    job: Option<String>,
    stop: Option<&'static str>,
    child: Option<Arc<Mutex<Child>>>,
}

struct Session {
    child: Arc<Mutex<Child>>,
    name: String,
    typ: String,
    state: String,
    error: String,
    local: Option<String>,
    at: Instant,
}

fn st() -> MutexGuard<'static, State> {
    static S: OnceLock<Mutex<State>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(State { bwlimit: "0".into(), ..Default::default() })).lock().unwrap_or_else(|e| e.into_inner())
}

fn cur() -> MutexGuard<'static, Cur> {
    static C: OnceLock<Mutex<Cur>> = OnceLock::new();
    C.get_or_init(|| Mutex::new(Cur::default())).lock().unwrap_or_else(|e| e.into_inner())
}

fn sessions() -> MutexGuard<'static, HashMap<String, Session>> {
    static S: OnceLock<Mutex<HashMap<String, Session>>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(HashMap::new())).lock().unwrap_or_else(|e| e.into_inner())
}

fn wake() -> &'static (Mutex<bool>, Condvar) {
    static W: OnceLock<(Mutex<bool>, Condvar)> = OnceLock::new();
    W.get_or_init(|| (Mutex::new(false), Condvar::new()))
}

fn poke() {
    let (m, c) = wake();
    *m.lock().unwrap_or_else(|e| e.into_inner()) = true;
    c.notify_all();
}

fn now() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

fn s<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(|x| x.as_str()).unwrap_or("")
}

fn u(v: &Value, k: &str) -> u64 {
    v.get(k).and_then(|x| x.as_u64()).unwrap_or(0)
}

fn rand_hex(n: usize) -> String {
    use rand::Rng;
    let mut r = rand::thread_rng();
    (0..n).map(|_| format!("{:x}", r.gen_range(0..16u8))).collect()
}

const PROVIDERS: &str = r#"[
 {"id":"drive","name":"Google Drive","oauth":true},
 {"id":"onedrive","name":"OneDrive","oauth":true},
 {"id":"dropbox","name":"Dropbox","oauth":true},
 {"id":"box","name":"Box","oauth":true},
 {"id":"pcloud","name":"pCloud","oauth":true},
 {"id":"mega","name":"MEGA","oauth":false,"fields":[{"key":"user","label":"Email"},{"key":"pass","label":"Password","secret":true}]},
 {"id":"s3","name":"S3-compatible (Amazon, Backblaze, Wasabi, Cloudflare R2…)","oauth":false,"fields":[
   {"key":"provider","label":"Service","choices":["AWS","Cloudflare","Wasabi","Minio","Other"]},
   {"key":"access_key_id","label":"Access key"},{"key":"secret_access_key","label":"Secret key","secret":true},
   {"key":"endpoint","label":"Endpoint (leave empty for Amazon)","optional":true},{"key":"region","label":"Region","optional":true}]},
 {"id":"webdav","name":"WebDAV (Nextcloud, ownCloud…)","oauth":false,"fields":[
   {"key":"url","label":"Address"},{"key":"vendor","label":"Server","choices":["nextcloud","owncloud","other"]},
   {"key":"user","label":"User name","optional":true},{"key":"pass","label":"Password","secret":true,"optional":true}]},
 {"id":"sftp","name":"SFTP (another computer or NAS)","oauth":false,"fields":[
   {"key":"host","label":"Computer or NAS address"},{"key":"user","label":"User name"},
   {"key":"pass","label":"Password","secret":true},{"key":"port","label":"Port","optional":true}]},
 {"id":"smb","name":"Windows share / NAS (SMB)","oauth":false,"fields":[
   {"key":"host","label":"Computer or NAS address"},{"key":"user","label":"User name","optional":true},
   {"key":"pass","label":"Password","secret":true,"optional":true}]}
]"#;

fn providers_list() -> Vec<Value> {
    serde_json::from_str::<Value>(PROVIDERS).ok().and_then(|v| v.as_array().cloned()).unwrap_or_default()
}

fn type_name(t: &str) -> Option<&'static str> {
    Some(match t {
        "drive" => "Google Drive",
        "onedrive" => "OneDrive",
        "dropbox" => "Dropbox",
        "box" => "Box",
        "pcloud" => "pCloud",
        "mega" => "MEGA",
        "s3" => "S3",
        "webdav" => "WebDAV",
        "sftp" => "SFTP",
        "smb" => "SMB share",
        "crypt" => "Encrypted",
        _ => return None,
    })
}

const TOP: [&str; 5] = ["movies", "films", "shows", "tv", "series"];

// ------------------------------------------------------------------ setup
/// Called once from main.rs.
pub fn start(app: Arc<App>) {
    if APP.set(app).is_err() {
        return;
    }
    load_state();
    if crate::util::readonly() {
        return;
    }
    std::thread::Builder::new().name("storage".into()).spawn(worker).ok();
}

fn app() -> Option<&'static Arc<App>> {
    APP.get()
}

fn jobs_file() -> PathBuf {
    app().map(|a| a.data.join("storage_jobs.json")).unwrap_or_else(|| PathBuf::from("storage_jobs.json"))
}

fn load_state() {
    let v = read_json(&jobs_file());
    let mut g = st();
    if g.loaded {
        return;
    }
    g.loaded = true;
    g.jobs = v.get("jobs").and_then(|x| x.as_array()).map(|a| a.iter().filter(|j| !s(j, "id").is_empty()).cloned().collect()).unwrap_or_default();
    g.paused = v.get("paused").and_then(|x| x.as_bool()).unwrap_or(false);
    g.bwlimit = clean_bw(v.get("bwlimit").and_then(|x| x.as_str()).unwrap_or("0")).unwrap_or_else(|_| "0".into());
    for j in g.jobs.iter_mut() {
        // a restart mid-copy: run it again (finished files are skipped)
        if ["running", "verifying", "waiting"].contains(&s(j, "state")) {
            j["state"] = json!("queued");
            j["speed"] = json!(0);
        }
    }
}

fn save() {
    let mut g = st();
    let done = |j: &Value| ["done", "failed", "cancelled"].contains(&s(j, "state"));
    let mut active: Vec<Value> = g.jobs.iter().filter(|j| !done(j)).cloned().collect();
    let hist: Vec<Value> = g.jobs.iter().filter(|j| done(j)).cloned().collect();
    let keep = hist.len().saturating_sub(50);
    active.extend(hist.into_iter().skip(keep));
    active.sort_by(|a, b| a.get("created").and_then(|x| x.as_f64()).unwrap_or(0.0).partial_cmp(&b.get("created").and_then(|x| x.as_f64()).unwrap_or(0.0)).unwrap_or(std::cmp::Ordering::Equal));
    g.jobs = active;
    let v = json!({"jobs": g.jobs, "paused": g.paused, "bwlimit": g.bwlimit});
    drop(g);
    let _ = write_json(&jobs_file(), &v);
}

fn clean_bw(v: &str) -> Result<String, String> {
    let v = v.trim().to_uppercase();
    if v.is_empty() || v == "0" || v == "OFF" || v == "NONE" {
        return Ok("0".into());
    }
    let re = regex::Regex::new(r"^\d{1,5}(\.\d{1,2})?[KMG]?$").unwrap();
    if !re.is_match(&v) {
        return Err("Speed limit looks like 0 (none), 500K, 5M or 1G (bytes per second)".into());
    }
    Ok(v)
}

fn bw_bytes(v: &str) -> u64 {
    if v == "0" || v.is_empty() {
        return 0;
    }
    let mult: f64 = match v.chars().last() {
        Some('K') => 1024.0,
        Some('M') => 1024.0 * 1024.0,
        Some('G') => 1024.0 * 1024.0 * 1024.0,
        _ => 1.0,
    };
    v.trim_end_matches(|c| c == 'K' || c == 'M' || c == 'G').parse::<f64>().map(|n| (n * mult) as u64).unwrap_or(0)
}

// ------------------------------------------------------------------ rclone
fn rclone_path() -> Option<PathBuf> {
    if let Some(p) = std::env::var_os("NIMBUS_RCLONE").filter(|p| !p.is_empty()) {
        return Some(PathBuf::from(p));
    }
    crate::util::find_tool("rclone")
}

fn rclone_error(line: &str) -> String {
    let re = regex::Regex::new(r"^\S+ \S+ (ERROR|NOTICE|INFO|CRITICAL)\s*:\s*").unwrap();
    let line = re.replace(line.trim(), "").to_string();
    let low = line.to_lowercase();
    if line.contains("didn't find section in config file") || low.contains("not found in config") {
        return "That cloud storage isn't set up on this computer any more".into();
    }
    if line.contains("couldn't fetch token") || line.contains("invalid_grant") || low.contains("token expired") {
        return "The sign-in for that cloud storage has expired — connect it again in Settings → Library → Storage".into();
    }
    if low.contains("quota") {
        return "That cloud storage is full".into();
    }
    line.chars().take(300).collect()
}

/// Run rclone and return stdout; Err(the last stderr line, made readable) when it fails.
fn rclone(args: &[&str], timeout: u64) -> Result<String, String> {
    let rc = rclone_path().ok_or("Cloud storage needs rclone, which isn't on this computer")?;
    let mut child = Command::new(&rc).args(args).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().map_err(|e| format!("rclone didn't start: {}", e))?;
    let mut out = child.stdout.take();
    let mut err = child.stderr.take();
    let t_out = std::thread::spawn(move || {
        let mut s = String::new();
        if let Some(o) = out.as_mut() {
            let _ = o.read_to_string(&mut s);
        }
        s
    });
    let t_err = std::thread::spawn(move || {
        let mut s = String::new();
        if let Some(e) = err.as_mut() {
            let _ = e.read_to_string(&mut s);
        }
        s
    });
    let t0 = Instant::now();
    let status = loop {
        match child.try_wait() {
            Ok(Some(s)) => break Some(s),
            Ok(None) if t0.elapsed() > Duration::from_secs(timeout) => {
                let _ = child.kill();
                let _ = child.wait();
                break None;
            }
            Ok(None) => std::thread::sleep(Duration::from_millis(20)),
            Err(_) => break None,
        }
    };
    let stdout = t_out.join().unwrap_or_default();
    let stderr = t_err.join().unwrap_or_default();
    match status {
        Some(s) if s.success() => Ok(stdout),
        Some(_) => {
            let last = stderr.lines().filter(|l| !l.trim().is_empty()).last().unwrap_or("rclone failed").to_string();
            Err(rclone_error(&last))
        }
        None => Err("rclone took too long".into()),
    }
}

fn rclone_info() -> Value {
    let Some(rc) = rclone_path() else { return json!({"rclone": false, "path": "", "version": "", "bundled": false}) };
    static VER: OnceLock<Mutex<HashMap<PathBuf, String>>> = OnceLock::new();
    let mut cache = VER.get_or_init(|| Mutex::new(HashMap::new())).lock().unwrap_or_else(|e| e.into_inner());
    let version = cache
        .entry(rc.clone())
        .or_insert_with(|| {
            Command::new(&rc).arg("version").stdin(Stdio::null()).output().ok().map(|o| String::from_utf8_lossy(&o.stdout).lines().next().unwrap_or("").trim().to_string()).unwrap_or_default()
        })
        .clone();
    let bundled = rc.parent().map(|p| {
        let p = p.canonicalize().unwrap_or_else(|_| p.to_path_buf());
        crate::util::bundled_tool_dirs().iter().any(|d| d.canonicalize().map(|d| d == p).unwrap_or(false))
    }).unwrap_or(false);
    json!({"rclone": true, "path": rc.to_string_lossy(), "version": version, "bundled": bundled})
}

/// name -> type from `rclone listremotes --long` (names and types only, never the settings behind them).
fn remotes(force: bool) -> Vec<(String, String)> {
    static CACHE: OnceLock<Mutex<(f64, Vec<(String, String)>)>> = OnceLock::new();
    let c = CACHE.get_or_init(|| Mutex::new((0.0, vec![])));
    {
        let g = c.lock().unwrap_or_else(|e| e.into_inner());
        if !force && now() - g.0 < 30.0 {
            return g.1.clone();
        }
    }
    let mut out = vec![];
    if rclone_path().is_some() {
        if let Ok(txt) = rclone(&["listremotes", "--long"], 20) {
            for ln in txt.lines() {
                if let Some((name, rest)) = ln.split_once(':') {
                    let name = name.trim();
                    if !name.is_empty() {
                        let t = rest.split_whitespace().next().unwrap_or("other");
                        out.push((name.to_string(), if t.is_empty() { "other".into() } else { t.to_string() }));
                    }
                }
            }
        }
    }
    out.sort();
    *c.lock().unwrap_or_else(|e| e.into_inner()) = (now(), out.clone());
    out
}

fn remote_type(name: &str) -> Option<String> {
    remotes(false).into_iter().find(|(n, _)| n == name).map(|(_, t)| t)
}

/// remote name -> (sub path, local mount path) for rclone remotes mounted here, plus the Drive folder config.
fn mounts() -> HashMap<String, (String, PathBuf)> {
    let mut out = HashMap::new();
    let names: HashSet<String> = remotes(false).into_iter().map(|(n, _)| n).collect();
    if let Ok(o) = Command::new("mount").stdin(Stdio::null()).output() {
        let txt = String::from_utf8_lossy(&o.stdout).to_string();
        let re = regex::Regex::new(r"^([^:\s]+):(\S*) on (.+?) (\(|type )").unwrap();
        for ln in txt.lines() {
            if let Some(m) = re.captures(ln) {
                let name = m[1].to_string();
                if names.contains(&name) && (ln.contains("rclone") || ln.contains("fuse") || ln.contains("nfs")) {
                    out.insert(name, (m[2].trim_matches('/').to_string(), PathBuf::from(&m[3])));
                }
            }
        }
    }
    if let Some(a) = app() {
        let cfg = read_json(&a.config);
        let mount = cfg.get("drive_mount").and_then(|v| v.as_str()).map(|x| x.to_string()).or_else(|| std::env::var("NIMBUS_DRIVE_MOUNT").ok()).unwrap_or_else(|| "~/NimbusDrive".into());
        let mount = expand(&mount);
        let remote = cfg.get("drive_remote").and_then(|v| v.as_str()).map(|x| x.to_string()).or_else(|| std::env::var("NIMBUS_DRIVE_REMOTE").ok()).unwrap_or_else(|| "gdrive:".into());
        let (name, sub) = remote.split_once(':').unwrap_or((remote.as_str(), ""));
        if !name.is_empty() && !out.contains_key(name) && mount.is_dir() {
            out.insert(name.to_string(), (sub.trim_matches('/').to_string(), mount));
        }
    }
    out
}

fn expand(p: &str) -> PathBuf {
    if let Some(rest) = p.strip_prefix("~/") {
        if let Some(h) = std::env::var_os("HOME").or_else(|| std::env::var_os("USERPROFILE")) {
            return PathBuf::from(h).join(rest);
        }
    }
    PathBuf::from(p)
}

fn is_cloud_target(t: &str) -> bool {
    let b = t.as_bytes();
    let drive_letter = b.len() >= 3 && b[0].is_ascii_alphabetic() && b[1] == b':' && (b[2] == b'\\' || b[2] == b'/');
    t.contains(':') && !drive_letter && !t.starts_with('/')
}

// ------------------------------------------------------------------ destinations
fn root_for_local(app: &App, p: &Path) -> Option<String> {
    let real = p.canonicalize().ok().or_else(|| Some(p.to_path_buf()))?;
    let mut best: Option<(usize, String)> = None;
    for r in app.lib.roots() {
        if real.starts_with(&r.real) {
            let n = r.real.to_string_lossy().len();
            if best.as_ref().map(|b| n > b.0).unwrap_or(true) {
                best = Some((n, r.id.clone()));
            }
        }
    }
    best.map(|b| b.1)
}

/// Where files written to `target` appear on this computer (cloud: through a mount), or None.
fn local_of_target(target: &str) -> Option<PathBuf> {
    if !is_cloud_target(target) {
        return Some(PathBuf::from(target));
    }
    let (name, sub) = target.split_once(':')?;
    let ms = mounts();
    let (msub, mpath) = ms.get(name)?;
    let mut sub = sub.trim_matches('/').to_string();
    if !msub.is_empty() {
        if sub == *msub {
            sub = String::new();
        } else if let Some(r) = sub.strip_prefix(&format!("{}/", msub)) {
            sub = r.to_string();
        } else {
            return None;
        }
    }
    Some(if sub.is_empty() { mpath.clone() } else { mpath.join(sub) })
}

fn did(text: &str) -> String {
    let mut h = Sha1::new();
    h.update(text.as_bytes());
    h.finalize().iter().take(5).map(|b| format!("{:02x}", b)).collect()
}

fn drives() -> Vec<PathBuf> {
    let mut cands: Vec<PathBuf> = vec![];
    let list = |d: &str| -> Vec<PathBuf> { std::fs::read_dir(d).map(|rd| rd.flatten().map(|e| e.path()).collect()).unwrap_or_default() };
    if cfg!(target_os = "macos") {
        cands = list("/Volumes");
    } else if cfg!(windows) {
        let sysd = std::env::var("SystemDrive").unwrap_or_else(|_| "C:".into()).to_uppercase();
        for c in "DEFGHIJKLMNOPQRSTUVWXYZ".chars() {
            let d = format!("{}:\\", c);
            if format!("{}:", c) != sysd && Path::new(&d).exists() {
                cands.push(PathBuf::from(d));
            }
        }
    } else {
        let user = std::env::var("USER").unwrap_or_default();
        for base in [format!("/media/{}", user), format!("/run/media/{}", user), "/media".into(), "/mnt".into()] {
            for p in list(&base) {
                if p.is_dir() && p != Path::new(&format!("/media/{}", user)) {
                    cands.push(p);
                }
            }
        }
    }
    let root_dev = std::fs::metadata("/").ok().map(|m| dev_of(&m));
    let mut seen = HashSet::new();
    let mut out = vec![];
    for p in cands {
        let name = p.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
        let Ok(real) = p.canonicalize() else { continue };
        if real == Path::new("/") || !p.is_dir() || name.starts_with('.') || !seen.insert(real) {
            continue;
        }
        if cfg!(target_os = "macos") {
            if let (Some(rd), Ok(m)) = (root_dev, std::fs::metadata(&p)) {
                if dev_of(&m) == rd {
                    continue; // the startup disk's own entry in /Volumes
                }
            }
        }
        out.push(p);
    }
    out
}

#[cfg(unix)]
fn dev_of(m: &std::fs::Metadata) -> u64 {
    use std::os::unix::fs::MetadataExt;
    m.dev()
}
#[cfg(not(unix))]
fn dev_of(_m: &std::fs::Metadata) -> u64 {
    0
}

fn saved(app: &App) -> Vec<Value> {
    read_json(&app.config).get("storage_destinations").and_then(|v| v.as_array()).map(|a| a.iter().filter(|d| !s(d, "id").is_empty() && !s(d, "target").is_empty()).cloned().collect()).unwrap_or_default()
}

fn provider_of_target(target: &str, rms: &[(String, String)]) -> String {
    if is_cloud_target(target) {
        let name = target.split(':').next().unwrap_or("");
        let t = rms.iter().find(|(n, _)| n == name).map(|(_, t)| t.as_str()).unwrap_or("other");
        return if type_name(t).is_some() { t.to_string() } else { "other".into() };
    }
    let b = target.as_bytes();
    let other_drive = b.len() >= 2 && b[1] == b':' && (b[0].to_ascii_uppercase() as char) >= 'D';
    if ["/Volumes/", "/media/", "/run/media/", "/mnt/"].iter().any(|p| target.starts_with(p)) || other_drive {
        return "external".into();
    }
    "local".into()
}

fn dest_view(app: &App, d: &Value) -> Value {
    let target = s(d, "target").to_string();
    let kind = s(d, "kind").to_string();
    let (root, can) = if kind == "library" {
        (Some(s(d, "root").to_string()), true)
    } else {
        let r = local_of_target(&target).and_then(|p| root_for_local(app, &p));
        let c = r.is_some();
        (r, c)
    };
    json!({"id": s(d, "id"), "kind": kind, "provider": if s(d, "provider").is_empty() { "other" } else { s(d, "provider") },
           "name": if s(d, "name").is_empty() { target.as_str() } else { s(d, "name") }, "target": target,
           "detected": d.get("detected").and_then(|v| v.as_bool()).unwrap_or(false),
           "saved": d.get("saved").and_then(|v| v.as_bool()).unwrap_or(false),
           "subfolders": d.get("subfolders").and_then(|v| v.as_bool()).unwrap_or(true),
           "libraryRoot": root, "canKeepInLibrary": can})
}

fn destinations(app: &App) -> Vec<Value> {
    let rms = remotes(false);
    let mut out: Vec<Value> = vec![];
    let roots = app.lib.roots();
    for r in &roots {
        out.push(json!({"id": format!("lib:{}", r.id), "kind": "library", "provider": if r.remote { "drive" } else { "local" },
                        "name": if r.main { "Library".to_string() } else if r.name.is_empty() { r.id.clone() } else { r.name.clone() },
                        "target": r.path.to_string_lossy(), "root": r.id, "subfolders": r.main || r.kind == "auto",
                        "detected": false, "saved": false}));
    }
    let sv = saved(app);
    let mut used: HashSet<String> = HashSet::new();
    for d in &sv {
        let mut d2 = d.clone();
        d2["saved"] = json!(true);
        d2["detected"] = json!(false);
        if s(d, "provider").is_empty() {
            d2["provider"] = json!(provider_of_target(s(d, "target"), &rms));
        }
        used.insert(s(d, "target").trim_end_matches('/').to_string());
        out.push(d2);
    }
    for r in &roots {
        used.insert(r.path.to_string_lossy().trim_end_matches('/').to_string());
    }
    let mnt = mounts();
    for (name, typ) in &rms {
        // When a library folder already lives on this remote (a mounted Drive, say), upload straight into it so the
        // copy shows up in the library; otherwise use a "Nimbus" folder at the top of the remote.
        let in_lib = mnt.get(name).and_then(|(sub, mp)| {
            let mreal = mp.canonicalize().unwrap_or_else(|_| mp.clone());
            roots.iter().find_map(|r| {
                let rreal = r.path.canonicalize().unwrap_or_else(|_| r.path.clone());
                let rel = rreal.strip_prefix(&mreal).ok()?;
                let mut parts: Vec<String> = sub.split('/').filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
                parts.extend(rel.components().map(|c| c.as_os_str().to_string_lossy().to_string()));
                Some(format!("{}:{}", name, parts.join("/")))
            })
        });
        let tgt = in_lib.unwrap_or_else(|| format!("{}:Nimbus", name));
        if used.contains(&tgt) || used.contains(&format!("{}:", name)) {
            continue;
        }
        let tn = type_name(typ).map(|x| x.to_string()).unwrap_or_else(|| if typ.is_empty() { "Cloud".into() } else { typ.clone() });
        out.push(json!({"id": format!("rc:{}", name), "kind": "cloud", "provider": if type_name(typ).is_some() { typ.as_str() } else { "other" },
                        "name": format!("{} ({})", tn, name), "target": tgt, "subfolders": true, "detected": true, "saved": false}));
    }
    for p in drives() {
        let ps = p.to_string_lossy().to_string();
        if used.contains(ps.trim_end_matches('/')) {
            continue;
        }
        out.push(json!({"id": format!("dir:{}", did(&ps)), "kind": "folder", "provider": "external",
                        "name": p.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_else(|| ps.clone()),
                        "target": ps, "subfolders": true, "detected": true, "saved": false}));
    }
    out.iter().map(|d| dest_view(app, d)).collect()
}

fn dest_by_id(app: &App, id: &str) -> Result<Value, String> {
    destinations(app).into_iter().find(|d| s(d, "id") == id).ok_or_else(|| "That place isn't available any more".to_string())
}

const SYSTEM: [&str; 21] = ["/", "/System", "/usr", "/bin", "/sbin", "/etc", "/var", "/private", "/dev", "/proc", "/sys", "/opt", "/Library",
                            "/Applications", "/boot", "/root", "/tmp", "C:\\", "C:\\Windows", "C:\\Program Files", "C:\\Users"];
const PRIVATE: [&str; 10] = [".ssh", ".gnupg", ".aws", ".config", ".kube", ".docker", "Library", "AppData", ".local", ".password-store"];

fn check_folder_target(app: &App, t: &str) -> Result<String, String> {
    let p = expand(t);
    if !p.is_absolute() {
        return Err("Pick a whole folder path, like /Volumes/Films".into());
    }
    let real = p.canonicalize().map_err(|_| "That folder doesn't exist (is the drive plugged in?)".to_string())?;
    if !real.is_dir() {
        return Err("That folder doesn't exist (is the drive plugged in?)".into());
    }
    let home = std::env::var_os("HOME").or_else(|| std::env::var_os("USERPROFILE")).map(PathBuf::from).map(|h| h.canonicalize().unwrap_or(h));
    let mut bad: Vec<PathBuf> = SYSTEM.iter().map(PathBuf::from).collect();
    if let Some(h) = &home {
        bad.push(h.clone());
        if let Some(p) = h.parent() {
            bad.push(p.to_path_buf());
        }
        for sub in PRIVATE {
            if real.starts_with(h.join(sub)) {
                return Err("That folder holds private settings".into());
            }
        }
    }
    if bad.iter().any(|b| *b == real) || real.components().count() <= 1 {
        return Err("Pick a folder for your films, not a system or home folder".into());
    }
    let data = app.data.canonicalize().unwrap_or_else(|_| app.data.clone());
    if real.starts_with(&data) {
        return Err("That folder holds Nimbus's own data".into());
    }
    Ok(real.to_string_lossy().to_string())
}

fn check_cloud_target(t: &str) -> Result<String, String> {
    let (name, sub) = t.split_once(':').unwrap_or((t, ""));
    if !remotes(true).iter().any(|(n, _)| n == name) {
        return Err(format!("No cloud storage called “{}” is set up on this computer", name));
    }
    let parts: Vec<&str> = sub.split(|c| c == '/' || c == '\\').filter(|x| !x.is_empty()).collect();
    if parts.iter().any(|x| *x == "." || *x == "..") || sub.contains('\0') {
        return Err("That folder name isn't allowed".into());
    }
    Ok(format!("{}:{}", name, parts.join("/")))
}

fn norm_target(app: &App, t: &str) -> Result<(&'static str, String), String> {
    let t = t.trim();
    if t.is_empty() {
        return Err("Choose where to copy to".into());
    }
    if is_cloud_target(t) {
        Ok(("cloud", check_cloud_target(t)?))
    } else {
        Ok(("folder", check_folder_target(app, t)?))
    }
}

fn save_dests(app: &App, lst: Vec<Value>) -> Result<(), String> {
    let mut cfg = match read_json(&app.config) {
        Value::Object(m) => m,
        _ => Map::new(),
    };
    cfg.insert("storage_destinations".into(), Value::Array(lst));
    write_json(&app.config, &Value::Object(cfg)).map_err(|e| e.to_string())
}

fn destination_action(app: &App, body: &Value) -> Result<Value, String> {
    let mut lst: Vec<Value> = read_json(&app.config).get("storage_destinations").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    match s(body, "action") {
        "add" => {
            let (kind, target) = norm_target(app, s(body, "target"))?;
            if lst.iter().any(|d| s(d, "target") == target) {
                return Err("That place is already in the list".into());
            }
            let fallback = target.trim_end_matches('/').rsplit('/').next().unwrap_or(&target).to_string();
            let name: String = { let n = s(body, "name").trim(); if n.is_empty() { fallback } else { n.to_string() } }.chars().take(40).collect();
            lst.push(json!({"id": format!("d{}", rand_hex(8)), "kind": kind, "name": name, "target": target,
                            "subfolders": body.get("subfolders").and_then(|v| v.as_bool()).unwrap_or(true)}));
        }
        "update" => {
            let id = s(body, "id").to_string();
            let i = lst.iter().position(|d| s(d, "id") == id).ok_or("Unknown place")?;
            if let Some(n) = body.get("name").and_then(|v| v.as_str()) {
                if !n.trim().is_empty() {
                    lst[i]["name"] = json!(n.trim().chars().take(40).collect::<String>());
                }
            }
            if let Some(b) = body.get("subfolders").and_then(|v| v.as_bool()) {
                lst[i]["subfolders"] = json!(b);
            }
            if body.get("target").is_some() {
                let (k, t) = norm_target(app, s(body, "target"))?;
                lst[i]["kind"] = json!(k);
                lst[i]["target"] = json!(t);
            }
        }
        "remove" => {
            // forgets the place; files there are left alone
            let id = s(body, "id").to_string();
            if !lst.iter().any(|d| s(d, "id") == id) {
                return Err("Unknown place".into());
            }
            lst.retain(|d| s(d, "id") != id);
        }
        _ => return Err("Unknown action".into()),
    }
    save_dests(app, lst)?;
    Ok(json!({"ok": true, "destinations": destinations(app)}))
}

fn space(app: &App, id: &str) -> Result<Value, String> {
    static CACHE: OnceLock<Mutex<HashMap<String, (f64, Value)>>> = OnceLock::new();
    let d = dest_by_id(app, id)?;
    let c = CACHE.get_or_init(|| Mutex::new(HashMap::new()));
    if let Some((t, v)) = c.lock().unwrap_or_else(|e| e.into_inner()).get(id) {
        if now() - t < 60.0 {
            return Ok(v.clone());
        }
    }
    let mut v = json!({"free": null, "total": null});
    if s(&d, "kind") == "cloud" {
        let name = s(&d, "target").split(':').next().unwrap_or("").to_string();
        if let Ok(out) = rclone(&["about", &format!("{}:", name), "--json"], 25) {
            if let Ok(j) = serde_json::from_str::<Value>(&out) {
                v = json!({"free": j.get("free").cloned().unwrap_or(Value::Null), "total": j.get("total").cloned().unwrap_or(Value::Null)});
            }
        }
    } else {
        let mut p = PathBuf::from(s(&d, "target"));
        while !p.exists() {
            match p.parent() {
                Some(q) => p = q.to_path_buf(),
                None => break,
            }
        }
        if let Some((free, total)) = disk_space(&p) {
            v = json!({"free": free, "total": total});
        }
    }
    c.lock().unwrap_or_else(|e| e.into_inner()).insert(id.to_string(), (now(), v.clone()));
    Ok(v)
}

/// (free, total) bytes of the disk holding p: `df -kP` on Unix, PowerShell on Windows.
fn disk_space(p: &Path) -> Option<(u64, u64)> {
    if cfg!(windows) {
        let drive = p.to_string_lossy().chars().next()?;
        let o = Command::new("powershell").args(["-NoProfile", "-Command", &format!("$d=Get-PSDrive {}; \"$($d.Free) $($d.Used)\"", drive)]).stdin(Stdio::null()).output().ok()?;
        let t = String::from_utf8_lossy(&o.stdout).to_string();
        let mut it = t.split_whitespace();
        let free: u64 = it.next()?.parse().ok()?;
        let used: u64 = it.next()?.parse().ok()?;
        return Some((free, free + used));
    }
    let o = Command::new("df").arg("-kP").arg(p).stdin(Stdio::null()).output().ok()?;
    let t = String::from_utf8_lossy(&o.stdout).to_string();
    let ln = t.lines().nth(1)?;
    let f: Vec<&str> = ln.split_whitespace().collect();
    let total: u64 = f.get(1)?.parse().ok()?;
    let free: u64 = f.get(3)?.parse().ok()?;
    Some((free * 1024, total * 1024))
}

fn clean_parts(rel: &str) -> Result<Vec<String>, String> {
    let parts: Vec<String> = rel.split(|c| c == '/' || c == '\\').filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
    if parts.iter().any(|x| x == "." || x == ".." || x.contains('\0')) {
        return Err("That folder name isn't allowed".into());
    }
    Ok(parts)
}

fn browse(app: &App, id: &str, rel: &str) -> Result<Value, String> {
    let d = dest_by_id(app, id)?;
    let parts = clean_parts(rel)?;
    let mut out: Vec<Value> = vec![];
    if s(&d, "kind") == "cloud" {
        let name = s(&d, "target").split(':').next().unwrap_or("").to_string();
        match rclone(&["lsjson", "--dirs-only", &format!("{}:{}", name, parts.join("/"))], 40) {
            Ok(txt) => {
                for e in serde_json::from_str::<Value>(&txt).ok().and_then(|v| v.as_array().cloned()).unwrap_or_default() {
                    let n = s(&e, "Name").to_string();
                    let mut p = parts.clone();
                    p.push(n.clone());
                    out.push(json!({"name": n, "path": p.join("/")}));
                }
            }
            Err(e) if e.to_lowercase().contains("not found") => {}
            Err(e) => return Err(e),
        }
    } else {
        let mut base = PathBuf::from(s(&d, "target"));
        for p in &parts {
            base.push(p);
        }
        let mut names: Vec<String> = std::fs::read_dir(&base).map(|rd| rd.flatten().filter(|e| e.file_type().map(|t| t.is_dir()).unwrap_or(false)).map(|e| e.file_name().to_string_lossy().to_string()).filter(|n| !n.starts_with('.')).collect()).unwrap_or_default();
        names.sort_by_key(|n| n.to_lowercase());
        for n in names {
            let mut p = parts.clone();
            p.push(n.clone());
            out.push(json!({"name": n, "path": p.join("/")}));
        }
    }
    out.truncate(500);
    Ok(json!({"path": parts.join("/"), "folders": out}))
}

// ------------------------------------------------------------------ connecting cloud storage (rclone config)
fn new_remote_name(base: &str) -> String {
    let base: String = base.to_lowercase().chars().filter(|c| c.is_ascii_alphanumeric() || *c == '_' || *c == '-').collect();
    let base = if base.is_empty() { "cloud".to_string() } else { base };
    let rms: HashSet<String> = remotes(true).into_iter().map(|(n, _)| n).collect();
    let (mut name, mut n) = (base.clone(), 2);
    while rms.contains(&name) {
        name = format!("{}{}", base, n);
        n += 1;
    }
    name
}

fn add_default_dest(app: &App, name: &str, typ: &str) {
    let mut lst: Vec<Value> = read_json(&app.config).get("storage_destinations").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let tgt = format!("{}:Nimbus", name);
    if !lst.iter().any(|d| s(d, "target") == tgt) {
        lst.push(json!({"id": format!("d{}", rand_hex(8)), "kind": "cloud", "name": type_name(typ).unwrap_or(name), "target": tgt, "subfolders": true}));
        let _ = save_dests(app, lst);
    }
}

fn connect(app: &App, body: &Value, here: bool) -> Result<Value, String> {
    match s(body, "action") {
        "start" => {
            let provs = providers_list();
            let prov = provs.iter().find(|p| s(p, "id") == s(body, "provider")).ok_or("Pick a kind of cloud storage")?.clone();
            let want = s(body, "name").trim().to_string();
            if !want.is_empty() {
                let re = regex::Regex::new(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,39}$").unwrap();
                if !re.is_match(&want) {
                    return Err("Names use letters, numbers, spaces, dots and dashes".into());
                }
            }
            let name = new_remote_name(if want.is_empty() { s(&prov, "id") } else { &want });
            let typ = s(&prov, "id").to_string();
            if !prov.get("oauth").and_then(|v| v.as_bool()).unwrap_or(false) {
                let empty = json!({});
                let fields = body.get("fields").unwrap_or(&empty);
                let mut args: Vec<String> = vec!["config".into(), "create".into(), name.clone(), typ.clone()];
                for f in prov.get("fields").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
                    let key = s(&f, "key").to_string();
                    let val = match fields.get(&key) {
                        Some(Value::String(x)) => x.clone(),
                        Some(Value::Number(n)) => n.to_string(),
                        _ => String::new(),
                    };
                    if val.is_empty() {
                        if !f.get("optional").and_then(|v| v.as_bool()).unwrap_or(false) {
                            return Err(format!("{} is needed", s(&f, "label")));
                        }
                        continue;
                    }
                    if val.len() > 2000 || val.contains('\n') {
                        return Err(format!("{} is too long", s(&f, "label")));
                    }
                    args.push(format!("{}={}", key, val));
                }
                if typ == "sftp" {
                    args.push("shell_type=unix".into());
                }
                args.push("--non-interactive".into());
                args.push("--obscure".into());
                let refs: Vec<&str> = args.iter().map(|x| x.as_str()).collect();
                rclone(&refs, 60)?;
                remotes(true);
                add_default_dest(app, &name, &typ);
                return Ok(json!({"done": true, "remote": name, "destinations": destinations(app)}));
            }
            oauth_start(name, typ, here)
        }
        "finish" => oauth_finish(app, s(body, "session"), s(body, "address")),
        "cancel" => {
            if let Some(sess) = sessions().remove(s(body, "session")) {
                let _ = sess.child.lock().unwrap_or_else(|e| e.into_inner()).kill();
            }
            Ok(json!({"ok": true}))
        }
        _ => Err("Unknown action".into()),
    }
}

fn oauth_start(name: String, typ: String, here: bool) -> Result<Value, String> {
    {
        // one sign-in at a time: rclone listens on a fixed port
        let mut g = sessions();
        for (_, sess) in g.drain() {
            let _ = sess.child.lock().unwrap_or_else(|e| e.into_inner()).kill();
        }
    }
    let rc = rclone_path().ok_or("Cloud storage needs rclone, which isn't on this computer")?;
    let mut child = Command::new(&rc).args(["authorize", &typ, "--auth-no-open-browser"]).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().map_err(|e| format!("rclone didn't start: {}", e))?;
    let out = child.stdout.take();
    let err = child.stderr.take();
    let sid = rand_hex(32);
    let child = Arc::new(Mutex::new(child));
    sessions().insert(sid.clone(), Session { child: child.clone(), name: name.clone(), typ: typ.clone(), state: "waiting".into(), error: String::new(), local: None, at: Instant::now() });
    let text = Arc::new(Mutex::new(String::new()));
    let mut readers = vec![];
    for stream in [out.map(|o| Box::new(o) as Box<dyn Read + Send>), err.map(|e| Box::new(e) as Box<dyn Read + Send>)].into_iter().flatten() {
        let text = text.clone();
        let sid2 = sid.clone();
        readers.push(std::thread::spawn(move || {
            let re = regex::Regex::new(r"(http://127\.0\.0\.1:\d+/auth\?state=[A-Za-z0-9_-]+)").unwrap();
            for ln in BufReader::new(stream).lines().map_while(Result::ok) {
                text.lock().unwrap_or_else(|e| e.into_inner()).push_str(&format!("{}\n", ln));
                if let Some(m) = re.captures(&ln) {
                    if let Some(sess) = sessions().get_mut(&sid2) {
                        if sess.local.is_none() {
                            sess.local = Some(m[1].to_string());
                        }
                    }
                }
            }
        }));
    }
    {
        let sid2 = sid.clone();
        let child2 = child.clone();
        std::thread::spawn(move || {
            for r in readers {
                let _ = r.join();
            }
            let status = loop {
                let mut c = child2.lock().unwrap_or_else(|e| e.into_inner());
                match c.try_wait() {
                    Ok(Some(st)) => break Some(st),
                    Ok(None) => {}
                    Err(_) => break None,
                }
                drop(c);
                std::thread::sleep(Duration::from_millis(100));
            };
            let txt = text.lock().unwrap_or_else(|e| e.into_inner()).clone();
            oauth_done(&sid2, status.map(|s| s.success()).unwrap_or(false), &txt);
        });
    }
    let t0 = Instant::now();
    let local = loop {
        let l = sessions().get(&sid).and_then(|x| x.local.clone());
        if l.is_some() || t0.elapsed() > Duration::from_secs(15) {
            break l;
        }
        std::thread::sleep(Duration::from_millis(100));
    };
    let Some(local) = local else {
        if let Some(sess) = sessions().remove(&sid) {
            let _ = sess.child.lock().unwrap_or_else(|e| e.into_inner()).kill();
        }
        return Err("rclone didn't start the sign-in — try again".into());
    };
    // rclone's local page only redirects to the provider: hand that address out
    let mut url = local.clone();
    let agent = ureq::AgentBuilder::new().redirects(0).timeout(Duration::from_secs(10)).build();
    if let Ok(r) = agent.get(&local).call() {
        if let Some(loc) = r.header("Location") {
            if loc.starts_with("https://") {
                url = loc.to_string();
            }
        }
    }
    let help = if here { "Sign in and allow access." } else { "Sign in and allow access. Your browser then shows a page that can't load — copy that page's address and paste it here." };
    Ok(json!({"done": false, "session": sid, "url": url, "here": here, "help": help}))
}

fn oauth_done(sid: &str, ok: bool, txt: &str) {
    let (name, typ, state) = match sessions().get(sid) {
        Some(x) => (x.name.clone(), x.typ.clone(), x.state.clone()),
        None => return,
    };
    if state != "waiting" {
        return;
    }
    let mut tok = String::new();
    if let (Some(a), Some(b)) = (txt.find("Paste the following into your remote machine --->"), txt.find("<---End paste")) {
        let start = a + "Paste the following into your remote machine --->".len();
        if b > start {
            tok = txt[start..b].trim().to_string();
        }
    }
    let result = if ok && !tok.is_empty() {
        let arg = if tok.starts_with('{') { format!("token={}", tok) } else { format!("config_token={}", tok) };
        rclone(&["config", "create", &name, &typ, &arg, "--non-interactive"], 60).map(|_| ())
    } else {
        Err("The sign-in was cancelled or timed out".to_string())
    };
    if result.is_ok() {
        remotes(true);
        if let Some(a) = app() {
            add_default_dest(a, &name, &typ);
        }
    }
    if let Some(sess) = sessions().get_mut(sid) {
        match result {
            Ok(()) => sess.state = "done".into(),
            Err(e) => {
                sess.state = "failed".into();
                sess.error = e;
            }
        }
    }
}

fn connect_state(app: &App, sid: &str) -> Value {
    let mut g = sessions();
    let Some(sess) = g.get_mut(sid) else { return json!({"state": "failed", "error": "That sign-in has ended — start again"}) };
    if sess.state == "waiting" && sess.at.elapsed() > Duration::from_secs(600) {
        let _ = sess.child.lock().unwrap_or_else(|e| e.into_inner()).kill();
        sess.state = "failed".into();
        sess.error = "The sign-in timed out".into();
    }
    let mut out = json!({"state": sess.state});
    if !sess.error.is_empty() {
        out["error"] = json!(sess.error);
    }
    if sess.state == "done" {
        out["remote"] = json!(sess.name);
        drop(g);
        out["destinations"] = json!(destinations(app));
    }
    out
}

fn oauth_finish(app: &App, sid: &str, address: &str) -> Result<Value, String> {
    let (state, local, name) = match sessions().get(sid) {
        Some(x) => (x.state.clone(), x.local.clone().unwrap_or_default(), x.name.clone()),
        None => return Err("That sign-in has ended — start again".into()),
    };
    if state == "done" {
        return Ok(json!({"done": true, "remote": name, "destinations": destinations(app)}));
    }
    if state != "waiting" {
        return Err("That sign-in has ended — start again".into());
    }
    let port_of = |u: &str| -> Option<(String, u16, String, String)> {
        let rest = u.trim().strip_prefix("http://")?;
        let (hostport, tail) = rest.split_once('/').map(|(a, b)| (a, format!("/{}", b))).unwrap_or((rest, "/".into()));
        let (host, port) = hostport.rsplit_once(':')?;
        let (path, query) = tail.split_once('?').map(|(a, b)| (a.to_string(), b.to_string())).unwrap_or((tail.clone(), String::new()));
        Some((host.to_string(), port.parse().ok()?, path, query))
    };
    let bad = "Paste the whole address of the page that couldn't load (it starts with http://127.0.0.1)";
    let (host, port, path, query) = port_of(address).ok_or(bad)?;
    let (_, lport, _, _) = port_of(&local).ok_or(bad)?;
    if !(host == "127.0.0.1" || host == "localhost") || port != lport || query.is_empty() {
        return Err(bad.into());
    }
    let has = |k: &str| query.split('&').any(|kv| kv.split('=').next() == Some(k));
    if !has("code") || !has("state") {
        return Err("That address doesn't have the sign-in code in it — copy it again from the address bar".into());
    }
    let target = format!("http://127.0.0.1:{}{}?{}", lport, if path.is_empty() { "/" } else { path.as_str() }, query);
    let _ = ureq::AgentBuilder::new().timeout(Duration::from_secs(20)).build().get(&target).call();
    let t0 = Instant::now();
    loop {
        let (st2, err) = match sessions().get(sid) {
            Some(x) => (x.state.clone(), x.error.clone()),
            None => ("failed".into(), String::new()),
        };
        if st2 == "done" {
            return Ok(json!({"done": true, "remote": name, "destinations": destinations(app)}));
        }
        if st2 == "failed" || t0.elapsed() > Duration::from_secs(30) {
            return Err(if err.is_empty() { "rclone didn't accept that sign-in — start again".into() } else { err });
        }
        std::thread::sleep(Duration::from_millis(200));
    }
}

// ------------------------------------------------------------------ planning
struct FileSel {
    src: PathBuf,
    rest: Vec<String>,
    bytes: u64,
    video: bool,
}

struct TitleSel {
    t: Value,
    what: &'static str,
    label: String,
    units: Vec<(PathBuf, bool)>,
    files: Vec<FileSel>,
}

fn select(app: &App, items: Option<&Value>) -> Result<Vec<TitleSel>, String> {
    let wanted = libdelete::norm_items(items)?;
    if wanted.is_empty() {
        return Err("Nothing selected.".into());
    }
    if wanted.len() > 2000 {
        return Err("Too many items at once.".into());
    }
    let scan = app.lib.scan_shared();
    let none = vec![];
    let titles = scan.get("titles").and_then(|v| v.as_array()).unwrap_or(&none);
    let planner = Planner::new(app, titles);
    let mut out = vec![];
    for (tid, sel) in &wanted {
        let t = libdelete::find_title(titles, tid).ok_or("Unknown title")?;
        let is_show = s(t, "type") == "show";
        let eps: Vec<&Value> = t.get("episodes").and_then(|v| v.as_array()).map(|a| a.iter().collect()).unwrap_or_default();
        let season_of = |e: &Value| e.get("season").and_then(|v| v.as_i64());
        let (mut what, mut label) = ("title", String::new());
        let mut chosen: Option<Vec<&Value>> = None;
        if let (Some(sel), true) = (sel, is_show) {
            let picked: Vec<&Value> = eps.iter().cloned().filter(|e| sel.iter().any(|x| match x {
                Sel::Season(n) => season_of(e) == Some(*n),
                Sel::Episode(p) => s(e, "videoPath") == p.as_str() || s(e, "id") == p.as_str(),
            })).collect();
            if picked.is_empty() {
                return Err("Those episodes aren't in the library any more.".into());
            }
            if picked.len() < eps.len() {
                let mut ss: Vec<i64> = picked.iter().filter_map(|e| season_of(e)).collect();
                ss.sort();
                ss.dedup();
                let is_picked = |x: &Value| picked.iter().any(|p| std::ptr::eq(*p, x));
                let whole = ss.iter().all(|sn| eps.iter().filter(|x| season_of(x) == Some(*sn)).all(|x| is_picked(x)));
                what = if whole { "season" } else { "episodes" };
                label = if whole { format!("Season {}", ss.iter().map(|x| x.to_string()).collect::<Vec<_>>().join(", ")) } else { format!("{} episodes", picked.len()) };
                chosen = Some(picked);
            }
        }
        let units = match &chosen {
            None => planner.title_units(t),
            Some(c) => planner.episode_units(c),
        };
        let mut files = vec![];
        let mut seen = HashSet::new();
        let mut kept_units = vec![];
        for (p, is_folder) in &units {
            let (root, real) = planner.anchor(p).ok_or("Refusing to touch something outside the library folders.")?;
            let root_real = root.real.clone();
            kept_units.push((real.clone(), *is_folder));
            let flist = if *is_folder { libdelete::walk(&real) } else { vec![real.clone()] };
            for f in flist {
                let name = f.file_name().map(|n| n.to_string_lossy().to_lowercase()).unwrap_or_default();
                if libdelete::JUNK.contains(&name.as_str()) || !seen.insert(f.clone()) {
                    continue;
                }
                let rest: Vec<String> = f.strip_prefix(&root_real).map(|r| r.components().map(|c| c.as_os_str().to_string_lossy().to_string()).collect()).unwrap_or_default();
                let bytes = std::fs::metadata(&f).map(|m| m.len()).unwrap_or_else(|_| libdelete::lsize(&f));
                files.push(FileSel { video: crate::library::is_video_ext(&f), src: f, rest, bytes });
            }
        }
        out.push(TitleSel { t: t.clone(), what, label, units: kept_units, files });
    }
    Ok(out)
}

fn safe_name(x: &str) -> String {
    let re = regex::Regex::new(r#"[\\/:*?"<>|\x00-\x1f]+"#).unwrap();
    let n = re.replace_all(x, " ").trim_matches(|c| c == ' ' || c == '.').to_string();
    let n: String = n.chars().take(120).collect();
    if n.is_empty() { "Untitled".into() } else { n }
}

fn dest_parts(t: &Value, rest: &[String], subfolders: bool) -> Vec<String> {
    let mut rest: Vec<String> = rest.iter().filter(|x| !x.is_empty() && *x != "." && *x != "..").cloned().collect();
    if rest.first().map(|f| TOP.contains(&f.to_lowercase().as_str())).unwrap_or(false) {
        rest.remove(0);
    }
    let is_show = s(t, "type") == "show";
    if is_show && rest.len() == 1 {
        rest.insert(0, safe_name(if s(t, "title").is_empty() { "Show" } else { s(t, "title") }));
    }
    if subfolders {
        rest.insert(0, if is_show { "shows".into() } else { "movies".into() });
    }
    rest
}

fn join_target(dest: &Value, parts: &[String]) -> Result<String, String> {
    let target = s(dest, "target");
    if s(dest, "kind") == "cloud" {
        let base = target.trim_end_matches('/');
        let sep = if base.ends_with(':') { "" } else { "/" };
        return Ok(format!("{}{}{}", base, sep, parts.join("/")));
    }
    let mut p = PathBuf::from(target);
    for x in parts {
        if x == ".." || x == "." {
            return Err("Refusing to write outside that folder".into());
        }
        p.push(x);
    }
    Ok(p.to_string_lossy().to_string())
}

fn where_of(dest: &Value) -> String {
    if s(dest, "kind") == "cloud" {
        let sub = s(dest, "target").split_once(':').map(|x| x.1).unwrap_or("");
        if sub.is_empty() { s(dest, "name").to_string() } else { format!("{} › {}", s(dest, "name"), sub) }
    } else {
        format!("{} › {}", s(dest, "name"), s(dest, "target"))
    }
}

fn plan(app: &App, body: &Value) -> Result<Value, String> {
    let dest = dest_by_id(app, s(body, "dest"))?;
    let op = if s(body, "op").is_empty() { "copy" } else { s(body, "op") };
    if op != "copy" && op != "move" {
        return Err("Choose copy or move".into());
    }
    let sel = select(app, body.get("items"))?;
    let nbytes: u64 = sel.iter().flat_map(|x| x.files.iter()).map(|f| f.bytes).sum();
    let nfiles: usize = sel.iter().map(|x| x.files.len()).sum();
    if nfiles == 0 {
        return Err("There are no files to copy for that selection.".into());
    }
    let subf = dest.get("subfolders").and_then(|v| v.as_bool()).unwrap_or(true);
    for x in &sel {
        for f in &x.files {
            let tgt = join_target(&dest, &dest_parts(&x.t, &f.rest, subf))?;
            if s(&dest, "kind") != "cloud" {
                let a = Path::new(&tgt).canonicalize().ok();
                if a.is_some() && a == f.src.canonicalize().ok() {
                    return Err("Those files are already there".into());
                }
            }
        }
    }
    let sp = space(app, s(&dest, "id"))?;
    let free = sp.get("free").and_then(|v| v.as_u64());
    let fits = free.map(|fr| fr as f64 >= nbytes as f64 * 1.02 + 50.0 * 1048576.0);
    let items: Vec<Value> = sel.iter().map(|x| json!({"id": s(&x.t, "id"), "title": if s(&x.t, "title").is_empty() { s(&x.t, "id") } else { s(&x.t, "title") },
                                                      "what": x.what, "label": x.label, "files": x.files.len(),
                                                      "bytes": x.files.iter().map(|f| f.bytes).sum::<u64>()})).collect();
    Ok(json!({"titles": sel.len(), "files": nfiles, "bytes": nbytes, "free": free, "fits": fits,
              "canKeepInLibrary": dest.get("canKeepInLibrary").and_then(|v| v.as_bool()).unwrap_or(false),
              "where": where_of(&dest), "op": op, "items": items}))
}

// ------------------------------------------------------------------ jobs
fn pub_job(j: &Value) -> Value {
    let mut out = Map::new();
    for k in ["id", "title", "titleId", "op", "state", "files", "filesDone", "bytes", "bytesDone", "speed", "eta", "error", "note", "created", "started", "finished", "keepInLibrary", "where", "replaced"] {
        if let Some(v) = j.get(k).filter(|v| !v.is_null()) {
            out.insert(k.into(), v.clone());
        }
    }
    out.insert("dest".into(), json!({"id": j["dest"]["id"], "name": j["dest"]["name"]}));
    Value::Object(out)
}

fn queue_state() -> Value {
    let g = st();
    let running = g.jobs.iter().find(|j| ["running", "verifying", "waiting"].contains(&s(j, "state"))).map(pub_job);
    let queue: Vec<Value> = g.jobs.iter().filter(|j| ["queued", "paused"].contains(&s(j, "state"))).map(pub_job).collect();
    let hist: Vec<&Value> = g.jobs.iter().filter(|j| ["done", "failed", "cancelled"].contains(&s(j, "state"))).collect();
    let skip = hist.len().saturating_sub(30);
    let history: Vec<Value> = hist.into_iter().skip(skip).rev().map(pub_job).collect();
    json!({"running": running, "queue": queue, "history": history, "paused": g.paused})
}

fn state_view(app: &App, here: bool) -> Value {
    let bw = st().bwlimit.clone();
    json!({"available": true, "engine": rclone_info(), "destinations": destinations(app), "jobs": queue_state(),
           "settings": {"bwlimit": bw}, "here": here})
}

fn cancel_note(j: &Value) -> String {
    if s(j, "op") == "move" && u(j, "filesDone") > 0 {
        format!("Stopped. The originals are untouched; {} file(s) were already copied there.", u(j, "filesDone"))
    } else {
        "Stopped. The originals are untouched.".into()
    }
}

fn stop_current(why: &'static str) {
    let mut c = cur();
    c.stop = Some(why);
    if let Some(ch) = c.child.clone() {
        let _ = ch.lock().unwrap_or_else(|e| e.into_inner()).kill();
    }
}

fn jobs_action(app: &App, body: &Value, who: Option<String>) -> Result<Value, String> {
    let act = s(body, "action");
    match act {
        "add" => {
            let dest = dest_by_id(app, s(body, "dest"))?;
            let op = if s(body, "op").is_empty() { "copy".to_string() } else { s(body, "op").to_string() };
            if op != "copy" && op != "move" {
                return Err("Choose copy or move".into());
            }
            if s(&dest, "kind") == "cloud" && rclone_path().is_none() {
                return Err("Cloud storage needs rclone, which isn't on this computer".into());
            }
            let keep = body.get("keepInLibrary").and_then(|v| v.as_bool()).unwrap_or(false) && dest.get("canKeepInLibrary").and_then(|v| v.as_bool()).unwrap_or(false);
            let subf = dest.get("subfolders").and_then(|v| v.as_bool()).unwrap_or(true);
            let sel = select(app, body.get("items"))?;
            let loc_base = if keep { if s(&dest, "kind") == "library" { Some(PathBuf::from(s(&dest, "target"))) } else { local_of_target(s(&dest, "target")) } } else { None };
            let mut ids = vec![];
            let mut t = now();
            let mut new_jobs = vec![];
            for x in &sel {
                if x.files.is_empty() {
                    continue;
                }
                let mut files = vec![];
                for f in &x.files {
                    let parts = dest_parts(&x.t, &f.rest, subf);
                    let tgt = join_target(&dest, &parts)?;
                    let local = loc_base.as_ref().map(|b| {
                        let mut p = b.clone();
                        for q in &parts {
                            p.push(q);
                        }
                        p.to_string_lossy().to_string()
                    });
                    let old_id = if f.video { Some(app.lib.rel_of(&f.src)).filter(|r| !r.is_empty()) } else { None };
                    files.push(json!({"src": f.src.to_string_lossy(), "dst": tgt, "local": local, "bytes": f.bytes, "done": false, "oldId": old_id}));
                }
                let mut label = if s(&x.t, "title").is_empty() { s(&x.t, "id").to_string() } else { s(&x.t, "title").to_string() };
                if !x.label.is_empty() {
                    label = format!("{} · {}", label, x.label);
                }
                let id = rand_hex(12);
                let total: u64 = files.iter().map(|f| u(f, "bytes")).sum();
                let units: Vec<Value> = x.units.iter().map(|(p, f)| json!([p.to_string_lossy(), f])).collect();
                new_jobs.push(json!({"id": id, "title": label, "titleId": s(&x.t, "id"), "op": op, "state": "queued",
                    "dest": {"id": s(&dest, "id"), "name": s(&dest, "name"), "kind": s(&dest, "kind"), "target": s(&dest, "target")},
                    "where": where_of(&dest), "files": files.len(), "filesDone": 0, "bytes": total, "bytesDone": 0, "speed": 0,
                    "eta": null, "created": t, "keepInLibrary": keep, "items": files, "units": units, "tries": 0, "by": who}));
                ids.push(id);
                t += 0.001;
            }
            st().jobs.extend(new_jobs);
            save();
            poke();
            Ok(json!({"ok": true, "jobs": ids, "queue": queue_state()}))
        }
        "pauseAll" | "resumeAll" => {
            st().paused = act == "pauseAll";
            if act == "pauseAll" {
                stop_current("pause");
            }
            save();
            poke();
            Ok(json!({"ok": true, "queue": queue_state()}))
        }
        "clearHistory" => {
            st().jobs.retain(|j| !["done", "failed", "cancelled"].contains(&s(j, "state")));
            save();
            Ok(json!({"ok": true, "queue": queue_state()}))
        }
        "pause" | "resume" | "cancel" | "retry" | "remove" => {
            let id = s(body, "id").to_string();
            {
                let mut g = st();
                let i = g.jobs.iter().position(|j| s(j, "id") == id).ok_or("Unknown job")?;
                let state = s(&g.jobs[i], "state").to_string();
                let active = ["running", "verifying", "waiting"].contains(&state.as_str());
                match act {
                    "pause" => {
                        if state == "queued" {
                            g.jobs[i]["state"] = json!("paused");
                        } else if active {
                            drop(g);
                            stop_current("pause");
                            g = st();
                        }
                    }
                    "resume" => {
                        if state == "paused" {
                            g.jobs[i]["state"] = json!("queued");
                        }
                    }
                    "cancel" => {
                        if state == "queued" || state == "paused" {
                            let note = cancel_note(&g.jobs[i]);
                            g.jobs[i]["state"] = json!("cancelled");
                            g.jobs[i]["finished"] = json!(now());
                            g.jobs[i]["note"] = json!(note);
                        } else if active {
                            drop(g);
                            stop_current("cancel");
                            g = st();
                        }
                    }
                    "retry" => {
                        if state == "failed" || state == "cancelled" {
                            let j = &mut g.jobs[i];
                            j["state"] = json!("queued");
                            j["error"] = Value::Null;
                            j["note"] = Value::Null;
                            j["tries"] = json!(0);
                            j["finished"] = Value::Null;
                        }
                    }
                    _ => {
                        if active {
                            return Err("Cancel it first".into());
                        }
                        g.jobs.remove(i);
                    }
                }
            }
            save();
            poke();
            Ok(json!({"ok": true, "queue": queue_state()}))
        }
        _ => Err("Unknown action".into()),
    }
}

fn settings_action(body: &Value) -> Result<Value, String> {
    if let Some(v) = body.get("bwlimit") {
        let txt = match v {
            Value::String(x) => x.clone(),
            Value::Number(n) => n.to_string(),
            _ => "0".into(),
        };
        st().bwlimit = clean_bw(&txt)?;
    }
    save();
    let bw = st().bwlimit.clone();
    Ok(json!({"ok": true, "settings": {"bwlimit": bw}}))
}

// ------------------------------------------------------------------ the worker
enum Fail {
    Stop,
    Retry(String),
    Fatal(String),
}

fn worker() {
    loop {
        {
            let (m, c) = wake();
            let mut g = m.lock().unwrap_or_else(|e| e.into_inner());
            if !*g {
                g = c.wait_timeout(g, Duration::from_secs(5)).map(|r| r.0).unwrap_or_else(|e| e.into_inner().0);
            }
            *g = false;
        }
        loop {
            let id = {
                let mut g = st();
                if g.paused {
                    break;
                }
                let Some(j) = g.jobs.iter_mut().find(|j| s(j, "state") == "queued") else { break };
                j["state"] = json!("running");
                if j.get("started").map(|v| v.is_null()).unwrap_or(true) {
                    j["started"] = json!(now());
                }
                j["error"] = Value::Null;
                j["speed"] = json!(0);
                s(j, "id").to_string()
            };
            {
                let mut c = cur();
                c.job = Some(id.clone());
                c.stop = None;
                c.child = None;
            }
            save();
            let r = run(&id);
            let stop = cur().stop;
            let mut requeued = false;
            let mut to_log: Option<Value> = None;
            {
                let mut g = st();
                if let Some(j) = g.jobs.iter_mut().find(|j| s(j, "id") == id) {
                    match r {
                        Ok(()) => {}
                        Err(Fail::Stop) => {
                            if stop == Some("cancel") {
                                let note = cancel_note(j);
                                j["state"] = json!("cancelled");
                                j["finished"] = json!(now());
                                j["note"] = json!(note);
                            } else {
                                j["state"] = json!("paused");
                            }
                            j["speed"] = json!(0);
                            j["eta"] = Value::Null;
                        }
                        Err(e) => {
                            let (msg, fatal) = match e {
                                Fail::Retry(m) => (m, false),
                                Fail::Fatal(m) => (m, true),
                                Fail::Stop => (String::new(), true),
                            };
                            let tries = u(j, "tries") + 1;
                            j["tries"] = json!(tries);
                            j["speed"] = json!(0);
                            if tries < 3 && !fatal && stop.is_none() {
                                j["state"] = json!("queued");
                                j["note"] = json!(format!("Trying again: {}", msg));
                                requeued = true;
                                std::thread::spawn(move || {
                                    std::thread::sleep(Duration::from_secs(15 * tries));
                                    poke();
                                });
                            } else {
                                j["state"] = json!("failed");
                                j["error"] = json!(msg.chars().take(300).collect::<String>());
                                j["finished"] = json!(now());
                                j["eta"] = Value::Null;
                                if s(j, "op") == "move" {
                                    j["note"] = json!("The originals are untouched.");
                                }
                                to_log = Some(j.clone());
                            }
                        }
                    }
                }
            }
            if let Some(jc) = to_log {
                log_activity(&jc, true);
            }
            {
                let mut c = cur();
                c.job = None;
                c.child = None;
                c.stop = None;
            }
            save();
            if requeued {
                break;
            }
        }
    }
}

fn job_get(id: &str) -> Option<Value> {
    st().jobs.iter().find(|j| s(j, "id") == id).cloned()
}

fn job_set(id: &str, f: impl FnOnce(&mut Value)) {
    let mut g = st();
    if let Some(j) = g.jobs.iter_mut().find(|j| s(j, "id") == id) {
        f(j);
    }
}

fn stopped() -> bool {
    cur().stop.is_some()
}

fn run(id: &str) -> Result<(), Fail> {
    let Some(j) = job_get(id) else { return Ok(()) };
    let dest = j["dest"].clone();
    let cloud = s(&dest, "kind") == "cloud";
    let bw = bw_bytes(&st().bwlimit.clone());
    let n = j["items"].as_array().map(|a| a.len()).unwrap_or(0);
    for i in 0..n {
        if stopped() {
            return Err(Fail::Stop);
        }
        let f = j["items"][i].clone();
        if f.get("done").and_then(|v| v.as_bool()).unwrap_or(false) {
            continue;
        }
        let src = PathBuf::from(s(&f, "src"));
        if !src.exists() {
            let name = src.file_name().map(|x| x.to_string_lossy().to_string()).unwrap_or_default();
            return Err(Fail::Fatal(format!("A file is missing from the library: {}", name)));
        }
        if cloud {
            copy_cloud(id, i, &f, &src)?;
        } else {
            copy_local(id, i, &f, &src, bw)?;
        }
        job_set(id, |j| {
            j["items"][i]["done"] = json!(true);
            let items = j["items"].as_array().cloned().unwrap_or_default();
            j["filesDone"] = json!(items.iter().filter(|x| x.get("done").and_then(|v| v.as_bool()).unwrap_or(false)).count());
            j["bytesDone"] = json!(items.iter().filter(|x| x.get("done").and_then(|v| v.as_bool()).unwrap_or(false)).map(|x| u(x, "bytes")).sum::<u64>());
            j["note"] = Value::Null;
        });
        save();
    }
    if stopped() {
        return Err(Fail::Stop);
    }
    let keep = j.get("keepInLibrary").and_then(|v| v.as_bool()).unwrap_or(false);
    if keep {
        wait_visible(id, cloud)?;
    }
    if s(&j, "op") == "move" {
        finish_move(id);
    } else if keep {
        if let Some(a) = app() {
            a.lib.invalidate();
        }
    }
    job_set(id, |j| {
        j["state"] = json!("done");
        j["finished"] = json!(now());
        j["speed"] = json!(0);
        j["eta"] = Value::Null;
        j["bytesDone"] = j["bytes"].clone();
        j["filesDone"] = j["files"].clone();
    });
    if let Some(jc) = job_get(id) {
        log_activity(&jc, false);
    }
    Ok(())
}

fn progress(id: &str, i: usize, cur_bytes: u64, speed: f64) {
    job_set(id, |j| {
        let items = j["items"].as_array().cloned().unwrap_or_default();
        let before: u64 = items.iter().enumerate().filter(|(k, x)| *k != i && x.get("done").and_then(|v| v.as_bool()).unwrap_or(false)).map(|(_, x)| u(x, "bytes")).sum();
        let total = u(j, "bytes");
        let done = (before + cur_bytes).min(total);
        j["bytesDone"] = json!(done);
        j["speed"] = json!(speed as u64);
        j["eta"] = if speed > 0.0 { json!(((total - done) as f64 / speed) as u64) } else { Value::Null };
    });
}

fn sample(p: &Path, size: u64) -> std::io::Result<String> {
    let mut f = std::fs::File::open(p)?;
    let mut h = Sha1::new();
    let chunk: u64 = 4 << 20;
    for off in [0u64, (size / 2).saturating_sub(2 << 20), size.saturating_sub(chunk)] {
        f.seek(SeekFrom::Start(off))?;
        let mut buf = vec![0u8; chunk as usize];
        let mut got = 0usize;
        loop {
            let n = f.read(&mut buf[got..])?;
            if n == 0 {
                break;
            }
            got += n;
            if got == buf.len() {
                break;
            }
        }
        h.update(&buf[..got]);
    }
    Ok(h.finalize().iter().map(|b| format!("{:02x}", b)).collect())
}

fn same_file(a: &Path, b: &Path, size: u64) -> bool {
    match (sample(a, size), sample(b, size)) {
        (Ok(x), Ok(y)) => x == y,
        _ => false,
    }
}

/// The destination already had a copy at least as good: keep it, set the incoming one aside (never deleted).
fn note_kept(id: &str, i: usize, kept: &Path, incoming: &Path) {
    let name = |p: &Path| p.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
    job_set(id, |j| {
        j["items"][i]["kept"] = json!(name(kept));
        let mut r = j["replaced"].as_array().cloned().unwrap_or_default();
        r.push(json!({"kept": name(kept), "skipped": name(incoming)}));
        j["replaced"] = json!(r);
    });
    // moving: the worse incoming copy would otherwise be deleted with the other originals — put it in the Trash instead
    if job_get(id).map(|j| s(&j, "op") == "move").unwrap_or(false) && incoming.exists() {
        let _ = crate::bestcopy::retire(incoming);
    }
}

/// A worse copy was set aside to make room for a better one.
fn note_replaced(id: &str, i: usize, worse: &Path, place: &str) {
    let name = worse.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
    job_set(id, |j| {
        j["items"][i]["replacedWorse"] = json!(name.clone());
        let mut r = j["replaced"].as_array().cloned().unwrap_or_default();
        r.push(json!({"replaced": name, "to": place}));
        j["replaced"] = json!(r);
    });
}

fn copy_local(id: &str, i: usize, f: &Value, src: &Path, bw: u64) -> Result<(), Fail> {
    let dst = PathBuf::from(s(f, "dst"));
    let size = std::fs::metadata(src).map(|m| m.len()).map_err(|e| Fail::Retry(e.to_string()))?;
    let best = app().map(|a| crate::bestcopy::enabled(a)).unwrap_or(false);
    let mut replace = false;
    if dst.exists() {
        if std::fs::metadata(&dst).map(|m| m.len()).unwrap_or(u64::MAX) == size && same_file(&dst, src, size) {
            return Ok(()); // already there (an earlier run got this far)
        }
        if !best {
            return Err(Fail::Fatal(format!("A different file is already at {} — Nimbus won't overwrite it", dst.display())));
        }
        // "Keep only the best copy": a different copy of the same file is already there — keep the better one
        if crate::bestcopy::score_path(src) <= crate::bestcopy::score_path(&dst) {
            note_kept(id, i, &dst, src);
            return Ok(());
        }
        replace = true;
    }
    if let Some(p) = dst.parent() {
        std::fs::create_dir_all(p).map_err(|e| Fail::Retry(format!("Couldn't make the folder: {}", e)))?;
    }
    let name = dst.file_name().map(|x| x.to_string_lossy().to_string()).unwrap_or_default();
    let part = dst.with_file_name(format!(".{}.nimbus-part", name));
    let res = (|| -> Result<(), Fail> {
        let mut fi = std::fs::File::open(src).map_err(|e| Fail::Retry(e.to_string()))?;
        let mut fo = std::fs::File::create(&part).map_err(|e| Fail::Retry(format!("Couldn't write there: {}", e)))?;
        let mut buf = vec![0u8; 4 << 20];
        let t0 = Instant::now();
        let mut done: u64 = 0;
        let mut last = t0;
        loop {
            if stopped() {
                return Err(Fail::Stop);
            }
            let n = fi.read(&mut buf).map_err(|e| Fail::Retry(e.to_string()))?;
            if n == 0 {
                break;
            }
            fo.write_all(&buf[..n]).map_err(|e| Fail::Retry(format!("Couldn't write there: {}", e)))?;
            done += n as u64;
            let el = t0.elapsed().as_secs_f64();
            if bw > 0 && el > 0.0 && done as f64 / el > bw as f64 {
                std::thread::sleep(Duration::from_secs_f64((done as f64 / bw as f64 - el).min(2.0)));
            }
            if last.elapsed() > Duration::from_millis(500) {
                last = Instant::now();
                progress(id, i, done, done as f64 / t0.elapsed().as_secs_f64().max(0.001));
            }
        }
        fo.flush().map_err(|e| Fail::Retry(e.to_string()))?;
        fo.sync_all().map_err(|e| Fail::Retry(e.to_string()))?;
        drop(fo);
        job_set(id, |j| j["state"] = json!("verifying"));
        let psize = std::fs::metadata(&part).map(|m| m.len()).unwrap_or(0);
        let srcname = src.file_name().map(|x| x.to_string_lossy().to_string()).unwrap_or_default();
        if psize != size || !same_file(&part, src, size) {
            return Err(Fail::Retry(format!("The copy of {} didn't match the original", srcname)));
        }
        if dst.exists() {
            if !replace {
                return Err(Fail::Fatal(format!("A different file is already at {} — Nimbus won't overwrite it", dst.display())));
            }
            let place = crate::bestcopy::retire(&dst).map_err(|e| Fail::Retry(format!("Couldn't set the worse copy aside: {}", e)))?;
            note_replaced(id, i, &dst, &place);
        }
        std::fs::rename(&part, &dst).map_err(|e| Fail::Retry(e.to_string()))?;
        if best {
            // other names for the same episode in that folder (a season pack next to episodes you had)
            for p in crate::bestcopy::settle_always(&dst) {
                note_replaced(id, i, &p, "Trash");
            }
        }
        Ok(())
    })();
    job_set(id, |j| {
        if s(j, "state") == "verifying" {
            j["state"] = json!("running");
        }
    });
    if res.is_err() {
        let _ = std::fs::remove_file(&part);
    }
    res
}

fn remote_stat(target: &str) -> Result<Option<Value>, String> {
    match rclone(&["lsjson", "--stat", target], 60) {
        Ok(out) => Ok(serde_json::from_str::<Value>(&out).ok().filter(|v| v.is_object())),
        Err(e) => {
            let l = e.to_lowercase();
            if l.contains("not found") || l.contains("doesn't exist") {
                Ok(None)
            } else {
                Err(e)
            }
        }
    }
}

fn copy_cloud(id: &str, i: usize, f: &Value, src: &Path) -> Result<(), Fail> {
    let size = std::fs::metadata(src).map(|m| m.len()).map_err(|e| Fail::Retry(e.to_string()))?;
    let final_dst = s(f, "dst").to_string();
    let best = app().map(|a| crate::bestcopy::enabled(a)).unwrap_or(false);
    let srcname = src.file_name().map(|x| x.to_string_lossy().to_string()).unwrap_or_default();
    let mut replace = false;
    if let Some(ex) = remote_stat(&final_dst).map_err(Fail::Retry)? {
        if ex.get("Size").and_then(|v| v.as_i64()) == Some(size as i64) {
            return Ok(()); // already uploaded by an earlier run
        }
        if !best {
            return Err(Fail::Fatal(format!("A different file is already at {} — Nimbus won't overwrite it", final_dst)));
        }
        let theirs = crate::bestcopy::score(&srcname, ex.get("Size").and_then(|v| v.as_u64()).unwrap_or(0));
        if crate::bestcopy::score(&srcname, size) <= theirs {
            note_kept(id, i, Path::new(&final_dst), src);
            return Ok(());
        }
        replace = true;
    }
    // other names for the same episode already in that folder: keep the better one
    let mut worse_there: Vec<String> = vec![];
    if best && crate::bestcopy::is_video(src) {
        if let Some((dir, _)) = final_dst.rsplit_once('/') {
            for (name, sz) in remote_same_episode(dir, &srcname) {
                if crate::bestcopy::score(&name, sz) >= crate::bestcopy::score(&srcname, size) {
                    note_kept(id, i, Path::new(&name), src);
                    return Ok(());
                }
                worse_there.push(format!("{}/{}", dir, name));
            }
        }
    }
    // upload under a temporary name when something must be replaced, so the old copy stays until the new one is checked
    let dst = if replace { format!("{}.nimbus-part", final_dst) } else { final_dst.clone() };
    let rc = rclone_path().ok_or_else(|| Fail::Fatal("Cloud storage needs rclone, which isn't on this computer".into()))?;
    let mut args: Vec<String> = vec!["copyto".into(), src.to_string_lossy().to_string(), dst.clone(), "--retries".into(), "3".into(),
                                     "--low-level-retries".into(), "10".into(), "--use-json-log".into(), "--stats".into(), "1s".into(),
                                     "--stats-log-level".into(), "NOTICE".into()];
    let bw = st().bwlimit.clone();
    if bw != "0" {
        args.push("--bwlimit".into());
        args.push(bw);
    }
    let mut child = Command::new(&rc).args(&args).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::piped()).spawn().map_err(|e| Fail::Retry(format!("rclone didn't start: {}", e)))?;
    let err = child.stderr.take();
    let child = Arc::new(Mutex::new(child));
    cur().child = Some(child.clone());
    let mut errs: Vec<String> = vec![];
    if let Some(err) = err {
        for ln in BufReader::new(err).lines().map_while(Result::ok) {
            let ln = ln.trim().to_string();
            if ln.is_empty() {
                continue;
            }
            match serde_json::from_str::<Value>(&ln) {
                Ok(e) => {
                    if let Some(stt) = e.get("stats").filter(|x| x.is_object()) {
                        progress(id, i, stt.get("bytes").and_then(|v| v.as_u64()).unwrap_or(0), stt.get("speed").and_then(|v| v.as_f64()).unwrap_or(0.0));
                    } else if ["error", "critical"].contains(&s(&e, "level")) {
                        errs.push(s(&e, "msg").to_string());
                    }
                }
                Err(_) => errs.push(ln),
            }
        }
    }
    let status = child.lock().unwrap_or_else(|e| e.into_inner()).wait();
    cur().child = None;
    if stopped() {
        return Err(Fail::Stop);
    }
    match status {
        Ok(st2) if st2.success() => {}
        _ => return Err(Fail::Retry(rclone_error(errs.last().map(|x| x.as_str()).unwrap_or("the upload failed")))),
    }
    job_set(id, |j| j["state"] = json!("verifying"));
    let ex = remote_stat(&dst);
    job_set(id, |j| j["state"] = json!("running"));
    let ex = ex.map_err(Fail::Retry)?;
    if ex.and_then(|e| e.get("Size").and_then(|v| v.as_i64())) != Some(size as i64) {
        let name = src.file_name().map(|x| x.to_string_lossy().to_string()).unwrap_or_default();
        return Err(Fail::Retry(format!("The uploaded copy of {} didn't match the original", name)));
    }
    if replace {
        set_aside_remote(&final_dst).map_err(|e| Fail::Retry(format!("Couldn't set the worse copy aside: {}", e)))?;
        note_replaced(id, i, Path::new(&final_dst), ".nimbus-replaced");
        rclone(&["moveto", &dst, &final_dst], 600).map_err(|e| Fail::Retry(rclone_error(&e)))?;
    }
    for w in worse_there {
        if set_aside_remote(&w).is_ok() {
            note_replaced(id, i, Path::new(&w), ".nimbus-replaced");
        }
    }
    Ok(())
}

/// Videos in a remote folder that are the same episode as `name`: (file name, size).
fn remote_same_episode(dir: &str, name: &str) -> Vec<(String, u64)> {
    let Some(k) = crate::bestcopy::ep_key(name) else { return vec![] };
    let out = match rclone(&["lsjson", "--files-only", dir], 120) {
        Ok(o) => o,
        Err(_) => return vec![],
    };
    let arr: Vec<Value> = serde_json::from_str(&out).unwrap_or_default();
    arr.iter()
        .filter_map(|e| {
            let n = e.get("Name")?.as_str()?.to_string();
            let sz = e.get("Size").and_then(|v| v.as_u64()).unwrap_or(0);
            (n != name && crate::bestcopy::is_video(Path::new(&n)) && crate::bestcopy::ep_key(&n) == Some(k)).then_some((n, sz))
        })
        .collect()
}

/// Move a remote file into a `.nimbus-replaced` folder beside it (never deleted; works on every rclone backend).
fn set_aside_remote(target: &str) -> Result<(), String> {
    let (dir, name) = target.rsplit_once('/').ok_or("bad path")?;
    let aside = format!("{}/.nimbus-replaced/{}", dir, name);
    let aside = if remote_stat(&aside).ok().flatten().is_some() { format!("{}.{}", aside, now()) } else { aside };
    rclone(&["moveto", target, &aside], 600).map(|_| ())
}

/// Keeping it in the library: wait until the copies show up where the library looks (a cloud mount can lag).
fn wait_visible(id: &str, cloud: bool) -> Result<(), Fail> {
    let Some(j) = job_get(id) else { return Ok(()) };
    let locs: Vec<PathBuf> = j["items"].as_array().map(|a| a.iter().filter_map(|f| f.get("local").and_then(|v| v.as_str()).map(PathBuf::from)).collect()).unwrap_or_default();
    if locs.is_empty() {
        return Ok(());
    }
    job_set(id, |j| {
        j["state"] = json!("waiting");
        j["note"] = json!("Waiting for the files to appear in your library…");
    });
    save();
    let limit = Instant::now() + Duration::from_secs(if cloud { 600 } else { 30 });
    while Instant::now() < limit {
        if stopped() {
            return Err(Fail::Stop);
        }
        if locs.iter().all(|p| p.exists()) {
            break;
        }
        std::thread::sleep(Duration::from_secs(3));
    }
    let all = locs.iter().all(|p| p.exists());
    let name = s(&j["dest"], "name").to_string();
    job_set(id, |j| {
        j["state"] = json!("running");
        j["note"] = if all { Value::Null } else { json!(format!("Copied and checked. It will show up in your library when {} refreshes.", name)) };
    });
    Ok(())
}

/// Every copy is checked: move watch progress to the new copy (when kept in the library), then remove originals.
fn finish_move(id: &str) {
    let Some(j) = job_get(id) else { return };
    let Some(a) = app() else { return };
    let items = j["items"].as_array().cloned().unwrap_or_default();
    if j.get("keepInLibrary").and_then(|v| v.as_bool()).unwrap_or(false) {
        a.lib.invalidate();
        for f in &items {
            let (old, local) = (s(f, "oldId"), s(f, "local"));
            if !old.is_empty() && !local.is_empty() && Path::new(local).exists() {
                let new = a.lib.rel_of(Path::new(local));
                if !new.is_empty() {
                    crate::encode::remap_video_id(old, &new);
                }
            }
        }
    }
    let scan = a.lib.scan_shared();
    let none = vec![];
    let titles = scan.get("titles").and_then(|v| v.as_array()).unwrap_or(&none);
    let planner = Planner::new(a, titles);
    let srcs: HashSet<String> = items.iter().map(|f| s(f, "src").to_string()).collect();
    let mut parents: HashSet<PathBuf> = HashSet::new();
    for unit in j["units"].as_array().cloned().unwrap_or_default() {
        let p = PathBuf::from(unit.get(0).and_then(|v| v.as_str()).unwrap_or(""));
        let is_folder = unit.get(1).and_then(|v| v.as_bool()).unwrap_or(false);
        if p.as_os_str().is_empty() || planner.anchor(&p).is_none() || !(p.exists() || libdelete::is_symlink(&p)) {
            continue;
        }
        if is_folder && !libdelete::is_symlink(&p) {
            let all = libdelete::walk(&p);
            let left = all.iter().any(|x| {
                let n = x.file_name().map(|n| n.to_string_lossy().to_lowercase()).unwrap_or_default();
                !libdelete::JUNK.contains(&n.as_str()) && !srcs.contains(&x.to_string_lossy().to_string())
            });
            if left {
                // something new appeared inside: remove only what was copied
                for x in all {
                    if srcs.contains(&x.to_string_lossy().to_string()) && std::fs::remove_file(&x).is_ok() {
                        if let Some(par) = x.parent() {
                            parents.insert(par.to_path_buf());
                        }
                    }
                }
                continue;
            }
        }
        if libdelete::remove(&p).is_ok() {
            if let Some(par) = p.parent() {
                parents.insert(par.to_path_buf());
            }
        }
    }
    for d in parents {
        libdelete::prune(&planner, &d);
    }
    a.lib.invalidate();
}

fn log_activity(j: &Value, failed: bool) {
    let dn = s(&j["dest"], "name").to_string();
    let detail = if failed {
        format!("Couldn't {} to {}: {}", s(j, "op"), dn, s(j, "error"))
    } else {
        format!("{} to {}", if s(j, "op") == "move" { "Moved" } else { "Copied" }, dn)
    };
    let by = j.get("by").and_then(|v| v.as_str());
    crate::activity::log("storage", by, None, None, Some(s(j, "titleId")), Some(s(j, "title")), Some(&detail), None);
}

// ------------------------------------------------------------------ routes
fn may(c: &crate::routes::Ctx) -> bool {
    if c.a.active {
        c.settings_ok()
    } else {
        // Before accounts exist, only this computer may copy or move files: a relayed request
        // (reverse proxy, Funnel) is refused even when its peer looks local.
        crate::features::legacy_manage(c.app, c.req)
            && (crate::util::truthy(crate::util::read_json(&c.app.config).get("allow_remote_manage"))
                || crate::accounts::Accounts::is_loopback(c.req))
    }
}

pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if !(c.path == "/api/storage" || c.path.starts_with("/api/storage/")) {
        return None;
    }
    if !may(c) {
        return Some(Resp::error(403, "Only the server's owner or an admin can copy files to other places."));
    }
    let app: &App = c.app;
    if c.get() {
        let r: Result<Value, String> = match c.path {
            "/api/storage" => Ok(state_view(app, c.local())),
            "/api/storage/space" => space(app, &c.q("id")),
            "/api/storage/browse" => browse(app, &c.q("id"), &c.q("path")),
            "/api/storage/providers" => Ok(json!({"providers": providers_list(), "rclone": rclone_path().is_some()})),
            "/api/storage/connect" => Ok(connect_state(app, &c.q("session"))),
            _ => return Some(Resp::error(404, "Unknown endpoint")),
        };
        return Some(crate::routes::ok_json(r));
    }
    if !c.post() {
        return Some(Resp::error(405, "Method not allowed"));
    }
    let body = match c.body(2_000_000) {
        Ok(b) => b,
        Err(e) => return Some(Resp::error(400, &e)),
    };
    if !body.is_object() {
        return Some(Resp::error(400, "Expected a JSON object."));
    }
    let who = c.a.user.as_ref().map(|u| u.id.clone());
    let r = match c.path {
        "/api/storage/destination" => destination_action(app, &body),
        "/api/storage/connect" => connect(app, &body, c.local()),
        "/api/storage/plan" => plan(app, &body),
        "/api/storage/jobs" => jobs_action(app, &body, who),
        "/api/storage/settings" => settings_action(&body),
        _ => return Some(Resp::error(404, "Unknown endpoint")),
    };
    Some(crate::routes::ok_json(r))
}
