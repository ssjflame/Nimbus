//! Small helpers shared by every module: JSON files, query strings, quoting, random ids.
use rand::RngCore;
use serde_json::Value;
use std::collections::HashMap;
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

/// NIMBUS_READONLY=1: a shadow/inspection run. Only GET/HEAD are served, nothing is written into library folders,
/// and nothing reaches out (p2p, port mapping, mDNS, scheduled backups are all off).
pub fn readonly() -> bool {
    matches!(std::env::var("NIMBUS_READONLY").as_deref(), Ok("1") | Ok("true") | Ok("yes"))
}

pub fn now() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

pub fn now_i() -> i64 {
    now() as i64
}

pub fn hex(bytes: &[u8]) -> String {
    let mut s = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        s.push_str(&format!("{:02x}", b));
    }
    s
}

pub fn unhex(s: &str) -> Option<Vec<u8>> {
    if s.len() % 2 != 0 || !s.is_ascii() {
        return None;
    }
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len() / 2);
    let mut i = 0;
    while i < b.len() {
        let v = u8::from_str_radix(&s[i..i + 2], 16).ok()?;
        out.push(v);
        i += 2;
    }
    Some(out)
}

pub fn random_bytes(n: usize) -> Vec<u8> {
    let mut v = vec![0u8; n];
    rand::rngs::OsRng.fill_bytes(&mut v);
    v
}

pub fn token_hex(n: usize) -> String {
    hex(&random_bytes(n))
}

/// Python's secrets.token_urlsafe: base64url without padding.
pub fn token_urlsafe(n: usize) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let data = random_bytes(n);
    let mut out = String::new();
    for chunk in data.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = if chunk.len() > 1 { chunk[1] as u32 } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as u32 } else { 0 };
        let v = (b0 << 16) | (b1 << 8) | b2;
        out.push(T[((v >> 18) & 63) as usize] as char);
        out.push(T[((v >> 12) & 63) as usize] as char);
        if chunk.len() > 1 {
            out.push(T[((v >> 6) & 63) as usize] as char);
        }
        if chunk.len() > 2 {
            out.push(T[(v & 63) as usize] as char);
        }
    }
    out
}

pub fn ct_eq(a: &str, b: &str) -> bool {
    let (a, b) = (a.as_bytes(), b.as_bytes());
    if a.len() != b.len() {
        return false;
    }
    let mut d = 0u8;
    for i in 0..a.len() {
        d |= a[i] ^ b[i];
    }
    d == 0
}

pub fn percent_decode(s: &str, plus_space: bool) -> String {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' && i + 2 < b.len() {
            let h = std::str::from_utf8(&b[i + 1..i + 3]).ok().and_then(|x| u8::from_str_radix(x, 16).ok());
            if let Some(v) = h {
                out.push(v);
                i += 3;
                continue;
            }
        }
        if plus_space && b[i] == b'+' {
            out.push(b' ');
        } else {
            out.push(b[i]);
        }
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// urllib.parse.quote(s) with safe="/"
pub fn quote(s: &str) -> String {
    let mut out = String::new();
    for &c in s.as_bytes() {
        if c.is_ascii_alphanumeric() || matches!(c, b'_' | b'.' | b'-' | b'~' | b'/') {
            out.push(c as char);
        } else {
            out.push_str(&format!("%{:02X}", c));
        }
    }
    out
}

/// urllib.parse.parse_qs: key -> values. Blank values are dropped unless keep_blank.
pub fn parse_qs(q: &str, keep_blank: bool) -> HashMap<String, Vec<String>> {
    let mut out: HashMap<String, Vec<String>> = HashMap::new();
    for part in q.split('&') {
        if part.is_empty() {
            continue;
        }
        let (k, v) = match part.find('=') {
            Some(i) => (&part[..i], &part[i + 1..]),
            None => (part, ""),
        };
        if v.is_empty() && !keep_blank {
            continue;
        }
        out.entry(percent_decode(k, true)).or_default().push(percent_decode(v, true));
    }
    out
}

pub fn qs_first(q: &str, key: &str) -> String {
    parse_qs(q, false).get(key).and_then(|v| v.first().cloned()).unwrap_or_default()
}

pub fn read_json(path: &Path) -> Value {
    if let Some(v) = json_cache_get(path) {
        return v;
    }
    let md = std::fs::metadata(path).ok();
    match std::fs::read(path) {
        Ok(b) => {
            let v: Value = serde_json::from_slice(&b).unwrap_or(Value::Object(Default::default()));
            if let Some(m) = md {
                json_cache_put(path, &m, b.len(), &v);
            }
            v
        }
        Err(_) => Value::Object(Default::default()),
    }
}

// Parsed JSON files, reused while the file is unchanged: state, profiles, settings and sync files are read on almost
// every request. A file counts as unchanged only if its inode, size, modification and change times are all the same
// AND it was last changed more than 2 s ago (so filesystems with coarse timestamps can't hide a quick rewrite).
// Files over 4 MB are never kept; the whole cache stays under ~24 MB of source text.
#[derive(PartialEq, Eq, Clone, Copy)]
struct FileId {
    ino: u64,
    len: u64,
    mtime: i128,
    ctime: i128,
}

fn file_id(m: &std::fs::Metadata) -> Option<FileId> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let mtime = m.mtime() as i128 * 1_000_000_000 + m.mtime_nsec() as i128;
        let ctime = m.ctime() as i128 * 1_000_000_000 + m.ctime_nsec() as i128;
        let newest = mtime.max(ctime) as f64 / 1e9;
        if now() - newest < 2.0 {
            return None;
        }
        Some(FileId { ino: m.ino(), len: m.len(), mtime, ctime })
    }
    #[cfg(not(unix))]
    {
        let _ = m;
        None
    }
}

type JsonCache = HashMap<std::path::PathBuf, (FileId, usize, Value)>;

fn json_cache() -> &'static std::sync::Mutex<JsonCache> {
    static C: std::sync::OnceLock<std::sync::Mutex<JsonCache>> = std::sync::OnceLock::new();
    C.get_or_init(|| std::sync::Mutex::new(HashMap::new()))
}

const JSON_CACHE_FILE_MAX: usize = 4 * 1024 * 1024;
const JSON_CACHE_TOTAL_MAX: usize = 24 * 1024 * 1024;

fn json_cache_get(path: &Path) -> Option<Value> {
    let m = std::fs::metadata(path).ok()?;
    let id = file_id(&m)?;
    let c = json_cache().lock().unwrap_or_else(|e| e.into_inner());
    match c.get(path) {
        Some((cid, _, v)) if *cid == id => Some(v.clone()),
        _ => None,
    }
}

fn json_cache_put(path: &Path, m: &std::fs::Metadata, len: usize, v: &Value) {
    let mut c = json_cache().lock().unwrap_or_else(|e| e.into_inner());
    let id = match file_id(m) {
        Some(id) if len <= JSON_CACHE_FILE_MAX && id.len == len as u64 => id,
        _ => {
            c.remove(path);
            return;
        }
    };
    let total: usize = c.iter().filter(|(p, _)| p.as_path() != path).map(|(_, e)| e.1).sum();
    if total + len > JSON_CACHE_TOTAL_MAX {
        c.clear();
    }
    c.insert(path.to_path_buf(), (id, len, v.clone()));
}

/// Same shape the Python server writes (indent 2, non-ASCII kept), via a temp file + rename.
/// Bumped by every write_json, so caches derived from JSON files (library folders) can tell a same-second rewrite.
pub static JSON_WRITES: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

pub fn write_json(path: &Path, v: &Value) -> std::io::Result<()> {
    if let Some(p) = path.parent() {
        std::fs::create_dir_all(p)?;
    }
    // a temp name of its own per write (as in server.py): two requests saving the same file at once used to share
    // "<name>.tmp", so one could rename the other's half-written file into place or fail with "No such file"
    static SEQ: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let mut name = path.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    name.push_str(&format!(".tmp{}-{}", std::process::id(), SEQ.fetch_add(1, std::sync::atomic::Ordering::Relaxed)));
    let tmp = path.with_file_name(name);
    let text = serde_json::to_string_pretty(v).unwrap_or_else(|_| "{}".to_string());
    if let Err(e) = std::fs::write(&tmp, text) {
        let _ = std::fs::remove_file(&tmp);
        return Err(e);
    }
    #[cfg(unix)]
    {
        // API keys (TMDB, OpenSubtitles, Prowlarr, fanart) live in config.json: readable by this user only
        use std::os::unix::fs::PermissionsExt;
        if path.file_name().map(|n| n == "config.json").unwrap_or(false) {
            let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600));
        }
    }
    json_cache().lock().unwrap_or_else(|e| e.into_inner()).remove(path);
    let r = std::fs::rename(&tmp, path);
    if r.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    JSON_WRITES.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    r
}

/// Python truthiness for a JSON value.
pub fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64().map(|x| x != 0.0).unwrap_or(true),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// Python's str(value) for the simple cases the API cares about.
pub fn py_str(v: Option<&Value>) -> String {
    match v {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Bool(true)) => "True".into(),
        Some(Value::Bool(false)) => "False".into(),
        Some(other) => other.to_string(),
    }
}

pub fn truncate_chars(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// Folders an app ships ffmpeg/ffprobe in, checked before PATH: NIMBUS_FFMPEG_DIR (the desktop app sets it), then
/// next to this binary's folder: Nimbus.app/Contents/Resources/server-rs/nimbus-server -> Resources/ffmpeg, and the
/// desktop app's <data>/bin/nimbus-server -> <data>/bin/ffmpeg.
pub fn bundled_tool_dirs() -> Vec<std::path::PathBuf> {
    let mut v = vec![];
    if let Some(d) = std::env::var_os("NIMBUS_FFMPEG_DIR").filter(|d| !d.is_empty()) {
        v.push(std::path::PathBuf::from(d));
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            v.push(dir.join("ffmpeg"));
            if let Some(up) = dir.parent() {
                v.push(up.join("ffmpeg"));
            }
        }
    }
    v.into_iter().filter(|d| d.is_dir()).collect()
}

fn exe_file(dir: &Path, name: &str) -> Option<std::path::PathBuf> {
    let cands: Vec<String> = if cfg!(windows) && !name.ends_with(".exe") { vec![format!("{}.exe", name), name.to_string()] } else { vec![name.to_string()] };
    cands.into_iter().map(|n| dir.join(n)).find(|c| c.is_file())
}

/// A command-line tool: the app's own ffmpeg/ffprobe first, then PATH (with .exe on Windows), then the usual
/// Homebrew / system folders that an app started from Finder doesn't have on its PATH.
pub fn find_tool(name: &str) -> Option<std::path::PathBuf> {
    if name == "ffmpeg" || name == "ffprobe" || name == "rclone" {
        if let Some(p) = bundled_tool_dirs().iter().find_map(|d| exe_file(d, name)) {
            return Some(p);
        }
    }
    let mut dirs: Vec<std::path::PathBuf> = std::env::var_os("PATH").map(|p| std::env::split_paths(&p).collect()).unwrap_or_default();
    dirs.extend(["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"].iter().map(std::path::PathBuf::from));
    dirs.iter().find_map(|d| exe_file(d, name))
}

/// Which ffmpeg the server uses, for Settings -> Diagnostics: path, first line of `-version`, shipped with the app?
pub fn ffmpeg_info() -> Value {
    static INFO: std::sync::OnceLock<Value> = std::sync::OnceLock::new();
    INFO.get_or_init(|| {
        let ff = find_tool("ffmpeg");
        let version = ff
            .as_ref()
            .and_then(|f| std::process::Command::new(f).args(["-hide_banner", "-version"]).output().ok())
            .map(|o| String::from_utf8_lossy(&o.stdout).lines().next().unwrap_or("").trim().to_string())
            .unwrap_or_default();
        let bundled = ff.as_ref().and_then(|f| f.parent().map(|p| p.to_path_buf())).map_or(false, |p| {
            let p = p.canonicalize().unwrap_or(p);
            bundled_tool_dirs().iter().any(|d| d.canonicalize().map_or(false, |d| d == p))
        });
        let s = |p: Option<std::path::PathBuf>| p.map(|p| p.to_string_lossy().into_owned()).unwrap_or_default();
        serde_json::json!({"path": s(ff), "version": version, "bundled": bundled, "ffprobe": s(find_tool("ffprobe"))})
    })
    .clone()
}
