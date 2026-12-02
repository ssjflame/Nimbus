//! Subtitles: timing fixes and removal (GET /api/subs/syncstatus, POST /api/subs/offset, /api/subs/delete), finding
//! them online (GET /api/subs/search, POST /api/subs/download, /api/subs/auto, the POST /api/subs/config settings) and
//! lining them up with the speech (POST /api/subs/autosync, see subsync.rs).
//! Same sub_offsets.json / sub_scales.json / config keys and the same OpenSubtitles / SubDL calls as the Python server.
use crate::http::Resp;
use crate::util::{read_json, write_json};
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};
use std::sync::Mutex;

static STATE_LOCK: Mutex<()> = Mutex::new(());
const SUB_EXT: [&str; 2] = ["vtt", "srt"];
const NOT_HERE: &str = "Adding and editing titles only works on the computer running Nimbus";

fn obj(path: &Path) -> Map<String, Value> {
    match read_json(path) {
        Value::Object(m) => m,
        _ => Map::new(),
    }
}

fn is_sub_file(f: &Path) -> bool {
    let ext = f.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default();
    SUB_EXT.contains(&ext.as_str()) && f.is_file()
}

/// Python's str(): what a JSON value looks like once the page's value is turned into text.
fn py_str(v: Option<&Value>) -> String {
    match v {
        None => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Null) => "None".into(),
        Some(Value::Bool(true)) => "True".into(),
        Some(Value::Bool(false)) => "False".into(),
        Some(v) => v.to_string(),
    }
}

/// Python's float() on a JSON value: numbers, numeric text; anything else is an error.
fn py_float(v: Option<&Value>) -> Result<f64, String> {
    match v {
        None => Ok(0.0),
        Some(Value::Number(n)) => n.as_f64().ok_or_else(|| "Bad offset".to_string()),
        Some(Value::Bool(b)) => Ok(if *b { 1.0 } else { 0.0 }),
        Some(Value::String(s)) => s.trim().parse::<f64>().map_err(|_| format!("could not convert string to float: '{}'", s)),
        Some(_) => Err("float() argument must be a string or a number".into()),
    }
}

/// round(x, 2) the way Python does it for the values a slider sends (ties are vanishingly rare in practice).
fn round2(x: f64) -> f64 {
    let r = (x * 100.0).round() / 100.0;
    // Python rounds the true decimal value: 0.125 -> 0.12, 0.135 -> 0.14 (binary 0.13500000000000000888)
    let s = format!("{:.2}", x);
    s.parse::<f64>().unwrap_or(r)
}

fn set_offset(c: &crate::routes::Ctx, body: &Value) -> Result<Resp, String> {
    let sp = py_str(body.get("path"));
    if let Some(rest) = sp.strip_prefix("embedded/") {
        let video = rest.rsplit_once('#').map(|(a, _)| a).unwrap_or(rest);
        match c.app.lib.resolve(video) {
            Some(f) if crate::library::is_video(&f) => {}
            _ => return Err("Unknown subtitle track".into()),
        }
    } else {
        match c.app.lib.resolve(&sp) {
            Some(f) if is_sub_file(&f) => {}
            _ => return Err("Unknown subtitle file".into()),
        }
    }
    let off = py_float(body.get("offset"))?;
    if !off.is_finite() {
        return Err("Bad offset".into());
    }
    let off = round2(off).min(600.0).max(-600.0);
    if !c.can_manage {
        // the saved timing is shared by everyone: a guest's nudge stays on their own player
        return Ok(Resp::json(&json!({"ok": true, "offset": off, "saved": false}), 200));
    }
    let _g = STATE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let file = c.app.data.join("sub_offsets.json");
    let mut offs = obj(&file);
    if off != 0.0 {
        offs.insert(sp, json!(off));
    } else {
        offs.remove(&sp);
    }
    let _ = std::fs::create_dir_all(&c.app.data);
    write_json(&file, &Value::Object(offs)).map_err(|e| e.to_string())?;
    c.app.lib.invalidate();
    Ok(Resp::json(&json!({"ok": true, "offset": off}), 200))
}

/// delete_subtitle: a downloaded/external subtitle file (never embedded tracks) and its timing fix.
fn delete_file(c: &crate::routes::Ctx, sub_rel: &str) -> Result<(), String> {
    let f = match c.app.lib.resolve(sub_rel) {
        Some(f) if is_sub_file(&f) => f,
        _ => return Err("Unknown subtitle file".into()),
    };
    let key = c.app.lib.rel_of(&f);
    std::fs::remove_file(&f).map_err(|e| e.to_string())?;
    {
        let _g = STATE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        for name in ["sub_offsets.json", "sub_scales.json"] {
            let file = c.app.data.join(name);
            let mut m = obj(&file);
            if m.remove(&key).is_some() {
                write_json(&file, &Value::Object(m)).map_err(|e| e.to_string())?;
            }
        }
        status().remove(&key);
    }
    c.app.lib.invalidate();
    Ok(())
}

fn delete(c: &crate::routes::Ctx, body: &Value) -> Result<Resp, String> {
    delete_file(c, &py_str(body.get("path")))?;
    let subs = c.app.lib.subtitles_list(&py_str(body.get("video")));
    Ok(Resp::json(&json!({"ok": true, "subtitles": subs}), 200))
}

// ---------------------------------------------------------------- finding subtitles online

const UA: &str = "Nimbus v1.0";

fn env_or(name: &str, def: &str) -> String {
    std::env::var(name).unwrap_or_else(|_| def.to_string())
}
fn os_env() -> String {
    env_or("OS_BASE", "https://api.opensubtitles.com/api/v1")
}
fn subdl_base() -> String {
    env_or("SUBDL_BASE", "https://api.subdl.com/api/v1")
}
fn subdl_dl() -> String {
    env_or("SUBDL_DL", "https://dl.subdl.com")
}

/// The OpenSubtitles login (token, base_url, when) kept for 20 hours.
struct OsToken {
    token: Option<String>,
    base: Option<String>,
    at: f64,
}
static OS_TOKEN: Mutex<OsToken> = Mutex::new(OsToken { token: None, base: None, at: 0.0 });

fn token() -> std::sync::MutexGuard<'static, OsToken> {
    OS_TOKEN.lock().unwrap_or_else(|e| e.into_inner())
}

/// Auto-sync progress per subtitle path (what /api/subs/syncstatus reports).
static STATUS: Mutex<Option<Map<String, Value>>> = Mutex::new(None);

struct StatusGuard(std::sync::MutexGuard<'static, Option<Map<String, Value>>>);
impl StatusGuard {
    fn map(&mut self) -> &mut Map<String, Value> {
        self.0.get_or_insert_with(Map::new)
    }
    fn remove(&mut self, k: &str) {
        self.map().remove(k);
    }
    fn set(&mut self, k: &str, v: Value) {
        self.map().insert(k.to_string(), v);
    }
    fn get(&mut self, k: &str) -> Option<Value> {
        self.map().get(k).cloned()
    }
}
/// The auto-sync state of one subtitle (null when it was never synced since the server started).
pub fn sync_status(key: &str) -> Value {
    status().get(key).unwrap_or(Value::Null)
}

fn status() -> StatusGuard {
    StatusGuard(STATUS.lock().unwrap_or_else(|e| e.into_inner()))
}

enum HErr {
    /// an HTTP error answer: code, reason text, the JSON body ({} when it isn't JSON)
    Status(u16, String, Value),
    /// any other failure, already worded
    Other(String),
}

fn agent(secs: u64) -> ureq::Agent {
    ureq::AgentBuilder::new().timeout(std::time::Duration::from_secs(secs)).build()
}

/// Python's http_json: JSON in, JSON out; an unreachable service is a ValueError with this wording.
fn http_json(url: &str, method: &str, headers: &[(&str, String)], body: Option<&Value>) -> Result<Value, HErr> {
    let mut req = agent(20).request(method, url).set("Accept", "application/json").set("User-Agent", UA);
    if body.is_some() {
        req = req.set("Content-Type", "application/json");
    }
    for (k, v) in headers {
        req = req.set(k, v);
    }
    let r = match body {
        Some(b) => req.send_string(&b.to_string()),
        None => req.call(),
    };
    match r {
        Ok(resp) => {
            let text = resp.into_string().map_err(|e| HErr::Other(e.to_string()))?;
            if text.is_empty() {
                return Ok(json!({}));
            }
            serde_json::from_str(&text).map_err(|e| HErr::Other(e.to_string()))
        }
        Err(ureq::Error::Status(code, resp)) => {
            let reason = resp.status_text().to_string();
            let v = resp.into_string().ok().and_then(|t| serde_json::from_str::<Value>(&t).ok()).unwrap_or(json!({}));
            Err(HErr::Status(code, reason, v))
        }
        Err(e) => Err(HErr::Other(format!("Couldn't reach the subtitle service ({})", transport_reason(&e)))),
    }
}

fn transport_reason(e: &ureq::Error) -> String {
    match e {
        ureq::Error::Transport(t) => t.message().map(|m| m.to_string()).unwrap_or_else(|| t.kind().to_string()),
        other => other.to_string(),
    }
}

fn http_bytes(url: &str) -> Result<Vec<u8>, String> {
    match agent(30).get(url).set("User-Agent", UA).call() {
        Ok(resp) => {
            let mut buf = vec![];
            std::io::Read::read_to_end(&mut resp.into_reader(), &mut buf).map_err(|e| e.to_string())?;
            Ok(buf)
        }
        Err(ureq::Error::Status(code, resp)) => Err(format!("HTTP Error {}: {}", code, resp.status_text())),
        Err(e) => Err(format!("<urlopen error {}>", transport_reason(&e))),
    }
}

fn cfg(cp: &Path) -> Map<String, Value> {
    obj(cp)
}
fn cfg_str(m: &Map<String, Value>, k: &str) -> String {
    match m.get(k) {
        None | Some(Value::Null) => String::new(),
        Some(v) => py_str(Some(v)),
    }
}

fn os_base() -> String {
    let t = token();
    match &t.base {
        Some(b) if !b.is_empty() && std::env::var("OS_BASE").is_err() => format!("https://{}/api/v1", b),
        _ => os_env(),
    }
}

fn os_login(cp: &Path, force: bool) -> Result<Option<String>, String> {
    let conf = cfg(cp);
    if !crate::util::truthy(conf.get("os_username")) {
        return Ok(None);
    }
    {
        let t = token();
        if !force && t.token.is_some() && crate::util::now() - t.at < 20.0 * 3600.0 {
            return Ok(t.token.clone());
        }
    }
    let body = json!({"username": conf.get("os_username").cloned().unwrap_or(Value::Null), "password": conf.get("os_password").cloned().unwrap_or(json!(""))});
    let r = match http_json(&format!("{}/login", os_env()), "POST", &[("Api-Key", cfg_str(&conf, "os_api_key"))], Some(&body)) {
        Ok(r) => r,
        Err(HErr::Status(400 | 401, ..)) => return Err("OpenSubtitles rejected that username/password.".into()),
        Err(HErr::Status(code, ..)) => return Err(format!("OpenSubtitles login failed ({}).", code)),
        Err(HErr::Other(m)) => return Err(m),
    };
    let mut t = token();
    t.token = r.get("token").and_then(|v| v.as_str()).map(|s| s.to_string());
    t.base = r.get("base_url").and_then(|v| v.as_str()).map(|s| s.to_string());
    t.at = crate::util::now();
    Ok(t.token.clone())
}

fn os_headers(cp: &Path, auth: bool) -> Result<Vec<(&'static str, String)>, String> {
    let conf = cfg(cp);
    let mut h = vec![("Api-Key", cfg_str(&conf, "os_api_key"))];
    if auth && crate::util::truthy(conf.get("os_username")) {
        if let Some(tok) = os_login(cp, false)? {
            h.push(("Authorization", format!("Bearer {}", tok)));
        }
    }
    Ok(h)
}

fn lang_names(code: &str) -> Option<&'static str> {
    crate::playinfo::lang_name(code)
}

const TWO_LETTER: [&str; 34] = [
    "en", "es", "fr", "de", "it", "pt", "ro", "ja", "ko", "zh", "ru", "ar", "nl", "pl", "tr", "hi", "sv", "da", "no", "fi", "el", "he",
    "hu", "cs", "th", "vi", "id", "ms", "uk", "bg", "hr", "sr", "fa", "pb",
];

fn subdl_name(raw_lower: &str) -> Option<&'static str> {
    TWO_LETTER.iter().copied().find(|k| lang_names(k).map(|n| n.to_lowercase() == raw_lower).unwrap_or(false))
}

/// Python's str.title().
fn py_title(s: &str) -> String {
    let mut out = String::new();
    let mut prev_letter = false;
    for ch in s.chars() {
        if ch.is_alphabetic() {
            if prev_letter {
                out.extend(ch.to_lowercase());
            } else {
                out.extend(ch.to_uppercase());
            }
            prev_letter = true;
        } else {
            out.push(ch);
            prev_letter = false;
        }
    }
    out
}

fn first_chars(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// What is this file? -> title, year, tmdb id, and season/episode for shows.
fn video_context(c: &crate::routes::Ctx, video_rel: &str) -> Result<Map<String, Value>, String> {
    let lib = c.app.lib.scan_shared();
    let g = |t: &Value, k: &str| t.get(k).cloned().unwrap_or(Value::Null);
    for t in lib.get("titles").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
        let kind = t.get("type").and_then(|v| v.as_str()).unwrap_or("");
        if kind == "movie" && t.get("videoPath").and_then(|v| v.as_str()) == Some(video_rel) {
            let mut m = Map::new();
            m.insert("kind".into(), json!("movie"));
            m.insert("title".into(), g(&t, "title"));
            m.insert("year".into(), g(&t, "year"));
            m.insert("tmdb".into(), g(&t, "tmdbId"));
            return Ok(m);
        }
        if kind == "show" {
            for e in t.get("episodes").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
                if e.get("videoPath").and_then(|v| v.as_str()) == Some(video_rel) {
                    let mut m = Map::new();
                    m.insert("kind".into(), json!("episode"));
                    m.insert("title".into(), g(&t, "title"));
                    m.insert("year".into(), g(&t, "year"));
                    m.insert("tmdb".into(), g(&t, "tmdbId"));
                    m.insert("season".into(), g(&e, "season"));
                    m.insert("episode".into(), g(&e, "episode"));
                    return Ok(m);
                }
            }
        }
    }
    Err("Unknown video".into())
}

/// OpenSubtitles 'moviehash': size + the first and last 64 KB as little-endian u64s.
fn os_hash(path: &Path) -> Option<String> {
    use std::io::{Read, Seek, SeekFrom};
    let size = path.metadata().ok()?.len();
    if size < 131072 {
        return None;
    }
    let mut f = std::fs::File::open(path).ok()?;
    let mut head = vec![0u8; 65536];
    f.read_exact(&mut head).ok()?;
    f.seek(SeekFrom::Start(size - 65536)).ok()?;
    let mut tail = vec![0u8; 65536];
    f.read_exact(&mut tail).ok()?;
    let mut h = size;
    for chunk in [head, tail] {
        for q in chunk.chunks_exact(8) {
            h = h.wrapping_add(u64::from_le_bytes(q.try_into().unwrap_or([0; 8])));
        }
    }
    Some(format!("{:016x}", h))
}

fn tokens(s: &str) -> std::collections::BTreeSet<String> {
    const NOISE: [&str; 11] = ["mp4", "mkv", "avi", "srt", "the", "and", "a", "of", "en", "eng", "english"];
    let low = s.to_lowercase();
    let mut out = std::collections::BTreeSet::new();
    let mut cur = String::new();
    for ch in low.chars().chain(std::iter::once(' ')) {
        if ch.is_ascii_lowercase() || ch.is_ascii_digit() {
            cur.push(ch);
        } else if !cur.is_empty() {
            if !NOISE.contains(&cur.as_str()) {
                out.insert(cur.clone());
            }
            cur.clear();
        }
    }
    out
}

/// How much a subtitle's release name looks like your file name (0..1). None = Python's integer 0.
fn release_score(release: &str, filename: &str) -> Option<f64> {
    const KEY: [&str; 27] = [
        "bluray", "bdrip", "brrip", "web", "webrip", "webdl", "dl", "hdtv", "dvdrip", "remux", "1080p", "720p", "2160p", "480p", "x264",
        "x265", "h264", "h265", "hevc", "amzn", "nf", "dsnp", "hmax", "atvp", "proper", "repack", "extended",
    ];
    let a = tokens(release);
    let b = tokens(filename);
    if a.is_empty() || b.is_empty() {
        return None;
    }
    let common: Vec<&String> = a.intersection(&b).collect();
    let mut score = common.len() as f64 / b.len().max(1) as f64;
    let bk = b.iter().filter(|x| KEY.contains(&x.as_str())).count();
    if bk > 0 {
        let ck = common.iter().filter(|x| KEY.contains(&x.as_str())).count();
        score += 0.5 * ck as f64 / bk as f64;
    }
    let last = |s: &str| s.rsplit(|c| c == '-' || c == '.').next().unwrap_or("").to_lowercase();
    let group_a = if release.contains('-') { last(release.trim()) } else { String::new() };
    let stem = Path::new(filename).file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    let group_b = if filename.contains('-') { last(&stem) } else { String::new() };
    if !group_a.is_empty() && group_a == group_b {
        score += 0.5;
    }
    Some((score / 1.5).min(1.0))
}

fn empty(v: Option<&Value>) -> bool {
    matches!(v, None | Some(Value::Null)) || v == Some(&json!(""))
}

fn os_search(cp: &Path, ctx: &Map<String, Value>, langs: &[String]) -> Result<Vec<Map<String, Value>>, String> {
    let set: std::collections::BTreeSet<&String> = langs.iter().collect();
    let mut params: Vec<(String, Value)> = vec![("languages".into(), json!(set.into_iter().cloned().collect::<Vec<_>>().join(",")))];
    let g = |k: &str| ctx.get(k).cloned().unwrap_or(Value::Null);
    let t = |k: &str| crate::util::truthy(ctx.get(k));
    if t("hash") {
        params.push(("moviehash".into(), g("hash")));
    }
    let episode = ctx.get("kind") != Some(&json!("movie"));
    if !episode {
        params.push(("type".into(), json!("movie")));
        if t("tmdb") {
            params.push(("tmdb_id".into(), g("tmdb")));
        } else {
            params.push(("query".into(), g("title")));
            if t("year") {
                params.push(("year".into(), g("year")));
            }
        }
    } else {
        params.push(("type".into(), json!("episode")));
        params.push(("season_number".into(), g("season")));
        params.push(("episode_number".into(), g("episode")));
        if t("tmdb") {
            params.push(("parent_tmdb_id".into(), g("tmdb")));
        } else {
            params.push(("query".into(), g("title")));
        }
    }
    let url = format!("{}/subtitles?{}", os_base(), crate::tmdb::urlencode(&params));
    let r = match http_json(&url, "GET", &os_headers(cp, false)?, None) {
        Ok(r) => r,
        Err(HErr::Status(401 | 403, ..)) => return Err("OpenSubtitles says the API key isn't valid.".into()),
        Err(HErr::Status(code, ..)) => return Err(format!("OpenSubtitles search failed ({}).", code)),
        Err(HErr::Other(m)) => return Err(m),
    };
    let mut out = vec![];
    let null = json!({});
    for item in r.get("data").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
        let a = item.get("attributes").unwrap_or(&null);
        let files = match a.get("files").and_then(|v| v.as_array()) {
            Some(f) if !f.is_empty() => f.clone(),
            _ => continue,
        };
        let lang = a.get("language").and_then(|v| v.as_str()).unwrap_or("").to_lowercase();
        let fd = a.get("feature_details").filter(|v| crate::util::truthy(Some(*v))).unwrap_or(&null);
        if episode {
            let sn = fd.get("season_number");
            let en = fd.get("episode_number");
            if (!empty(sn) && py_str(sn) != py_str(ctx.get("season"))) || (!empty(en) && py_str(en) != py_str(ctx.get("episode"))) {
                continue;
            }
        }
        let f0 = &files[0];
        let or = |v: Option<&Value>, d: Value| if crate::util::truthy(v) { v.cloned().unwrap_or(Value::Null) } else { d };
        let mut m = Map::new();
        m.insert("id".into(), json!(format!("os:{}", py_str(f0.get("file_id")))));
        m.insert("provider".into(), json!("OpenSubtitles"));
        m.insert("lang".into(), json!(lang));
        m.insert("language".into(), json!(lang_names(&lang).map(|s| s.to_string()).unwrap_or_else(|| lang.to_uppercase())));
        m.insert("release".into(), or(a.get("release"), or(f0.get("file_name"), json!(""))));
        m.insert("downloads".into(), or(a.get("download_count"), json!(0)));
        m.insert("hi".into(), json!(crate::util::truthy(a.get("hearing_impaired"))));
        m.insert("ai".into(), json!(crate::util::truthy(a.get("ai_translated")) || crate::util::truthy(a.get("machine_translated"))));
        m.insert("trusted".into(), json!(crate::util::truthy(a.get("from_trusted"))));
        m.insert("hashMatch".into(), json!(crate::util::truthy(a.get("moviehash_match"))));
        m.insert("fps".into(), a.get("fps").cloned().unwrap_or(Value::Null));
        out.push(m);
    }
    Ok(out)
}

fn subdl_search(cp: &Path, ctx: &Map<String, Value>, langs: &[String]) -> Result<Vec<Map<String, Value>>, String> {
    let conf = cfg(cp);
    let g = |k: &str| ctx.get(k).cloned().unwrap_or(Value::Null);
    let t = |k: &str| crate::util::truthy(ctx.get(k));
    let mut params: Vec<(String, Value)> = vec![
        ("api_key".into(), conf.get("subdl_api_key").cloned().unwrap_or(json!(""))),
        ("languages".into(), json!(langs.iter().map(|l| l.split('-').next().unwrap_or("").to_uppercase()).collect::<Vec<_>>().join(","))),
        ("subs_per_page".into(), json!(30)),
    ];
    if t("tmdb") {
        params.push(("tmdb_id".into(), g("tmdb")));
    } else {
        params.push(("film_name".into(), g("title")));
        if t("year") {
            params.push(("year".into(), g("year")));
        }
    }
    let episode = ctx.get("kind") != Some(&json!("movie"));
    if !episode {
        params.push(("type".into(), json!("movie")));
    } else {
        params.push(("type".into(), json!("tv")));
        params.push(("season_number".into(), g("season")));
        params.push(("episode_number".into(), g("episode")));
    }
    let r = match http_json(&format!("{}/subtitles?{}", subdl_base(), crate::tmdb::urlencode(&params)), "GET", &[], None) {
        Ok(r) => r,
        Err(HErr::Status(code, ..)) => return Err(format!("SubDL search failed ({}).", code)),
        Err(HErr::Other(m)) => return Err(m),
    };
    if r.get("status") == Some(&json!(false)) {
        let e = r.get("error");
        let err = if crate::util::truthy(e) { py_str(e) } else { String::new() }.to_lowercase();
        if err.contains("api") && err.contains("key") {
            return Err("SubDL says the API key isn't valid.".into());
        }
        return Ok(vec![]);
    }
    let mut out = vec![];
    for sub in r.get("subtitles").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
        let raw = if crate::util::truthy(sub.get("language")) {
            py_str(sub.get("language"))
        } else if crate::util::truthy(sub.get("lang")) {
            py_str(sub.get("lang"))
        } else {
            String::new()
        };
        let low = raw.to_lowercase();
        let lang = if raw.chars().count() <= 3 { low.clone() } else { subdl_name(&low).map(|s| s.to_string()).unwrap_or_else(|| first_chars(&low, 2)) };
        if episode {
            let skip = |k: &str, want: &str| {
                let v = sub.get(k);
                !empty(v) && v != ctx.get(want) && py_str(v) != py_str(ctx.get(want))
            };
            if skip("episode", "episode") || skip("season", "season") {
                continue;
            }
        }
        let or = |v: Option<&Value>, d: Value| if crate::util::truthy(v) { v.cloned().unwrap_or(Value::Null) } else { d };
        let mut m = Map::new();
        m.insert("id".into(), json!(format!("subdl:{}", py_str(Some(&sub.get("url").cloned().unwrap_or(json!("")))))));
        m.insert("provider".into(), json!("SubDL"));
        m.insert("lang".into(), json!(lang));
        m.insert("language".into(), json!(lang_names(&lang).map(|s| s.to_string()).unwrap_or_else(|| py_title(&raw))));
        m.insert("release".into(), or(sub.get("release_name"), or(sub.get("name"), json!(""))));
        m.insert("downloads".into(), json!(0));
        m.insert("hi".into(), json!(crate::util::truthy(sub.get("hi"))));
        m.insert("ai".into(), json!(false));
        m.insert("trusted".into(), json!(false));
        m.insert("hashMatch".into(), json!(false));
        out.push(m);
    }
    Ok(out)
}

fn has_providers(conf: &Value) -> (bool, bool) {
    (conf["os"] == json!(true), conf["subdl"] == json!(true))
}

fn num(v: Option<&Value>) -> f64 {
    match v {
        Some(Value::Number(n)) => n.as_f64().unwrap_or(0.0),
        Some(Value::Bool(b)) => *b as i64 as f64,
        _ => 0.0,
    }
}

fn subs_search(c: &crate::routes::Ctx, video_rel: &str, langs: Option<Vec<String>>) -> Result<Value, String> {
    let conf = crate::admin::subs_config(&read_json(&c.app.config));
    let (os, subdl) = has_providers(&conf);
    if !os && !subdl {
        return Err("Add a free OpenSubtitles or SubDL key in Add → Settings & Help first.".into());
    }
    let langs: Vec<String> = match langs {
        Some(l) => l,
        None => conf["langs"].as_array().map(|a| a.iter().map(|x| py_str(Some(x))).collect()).unwrap_or_default(),
    }
    .into_iter()
    .map(|l| l.to_lowercase())
    .collect();
    let mut ctx = video_context(c, video_rel)?;
    let hash = c.app.lib.resolve(video_rel).and_then(|f| os_hash(&f));
    ctx.insert("hash".into(), hash.map(Value::String).unwrap_or(Value::Null));
    let fname = Path::new(video_rel).file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    let (mut results, mut errors) = (vec![], vec![]);
    let cp: &Path = &c.app.config;
    std::thread::scope(|s| {
        let a = if os { Some(s.spawn(|| os_search(cp, &ctx, &langs))) } else { None };
        let b = if subdl { Some(s.spawn(|| subdl_search(cp, &ctx, &langs))) } else { None };
        for (name, h) in [("OpenSubtitles", a), ("SubDL", b)] {
            if let Some(h) = h {
                match h.join() {
                    Ok(Ok(r)) => results.extend(r),
                    Ok(Err(e)) => errors.push(format!("{}: {}", name, e)),
                    Err(_) => errors.push(format!("{}: search failed", name)),
                }
            }
        }
    });
    let mut order = std::collections::HashMap::new();
    for (i, l) in langs.iter().enumerate() {
        order.insert(l.clone(), i);
    }
    for r in results.iter_mut() {
        let rel = py_str(r.get("release"));
        let m = match release_score(&rel, &fname) {
            None => json!(0),
            Some(x) => json!(round2(x)),
        };
        let mv = m.as_f64().unwrap_or(0.0);
        let synced = r["hashMatch"] == json!(true) || mv >= 0.75;
        r.insert("match".into(), m);
        r.insert("synced".into(), json!(synced));
    }
    let key = |r: &Map<String, Value>| {
        let lang = py_str(r.get("lang"));
        let o = order.get(&lang).or_else(|| order.get(&first_chars(&lang, 2))).copied().unwrap_or(99);
        let m = num(r.get("match"));
        (
            o,
            r["hashMatch"] != json!(true),
            if m >= 0.5 { -m } else { 0.0 },
            r["ai"] == json!(true),
            r["trusted"] != json!(true),
            -num(r.get("downloads")),
        )
    };
    results.sort_by(|x, y| key(x).partial_cmp(&key(y)).unwrap_or(std::cmp::Ordering::Equal));
    if results.is_empty() && !errors.is_empty() {
        return Err(errors.join(" · "));
    }
    results.truncate(60);
    Ok(json!({"results": results, "errors": errors, "context": ctx}))
}

fn cp1252(b: u8) -> Option<char> {
    const HI: [u32; 32] = [
        0x20AC, 0, 0x201A, 0x0192, 0x201E, 0x2026, 0x2020, 0x2021, 0x02C6, 0x2030, 0x0160, 0x2039, 0x0152, 0, 0x017D, 0, 0, 0x2018,
        0x2019, 0x201C, 0x201D, 0x2022, 0x2013, 0x2014, 0x02DC, 0x2122, 0x0161, 0x203A, 0x0153, 0, 0x017E, 0x0178,
    ];
    if (0x80..0xA0).contains(&b) {
        let u = HI[(b - 0x80) as usize];
        if u == 0 { None } else { char::from_u32(u) }
    } else {
        Some(b as char)
    }
}

pub fn decode_sub(data: &[u8]) -> String {
    let d = data.strip_prefix(b"\xef\xbb\xbf").unwrap_or(data);
    if let Ok(s) = std::str::from_utf8(d) {
        return s.to_string();
    }
    if data.len() >= 2 && (data[..2] == *b"\xff\xfe" || data[..2] == *b"\xfe\xff") && data.len() % 2 == 0 {
        let le = data[..2] == *b"\xff\xfe";
        let units: Vec<u16> = data[2..].chunks_exact(2).map(|c| if le { u16::from_le_bytes([c[0], c[1]]) } else { u16::from_be_bytes([c[0], c[1]]) }).collect();
        if let Ok(s) = String::from_utf16(&units) {
            return s;
        }
    }
    if let Some(s) = data.iter().map(|&b| cp1252(b)).collect::<Option<String>>() {
        return s;
    }
    data.iter().map(|&b| b as char).collect()
}

fn pick_from_zip(data: &[u8], ctx: &Map<String, Value>) -> Result<(String, String), String> {
    let mut z = zip::ZipArchive::new(std::io::Cursor::new(data)).map_err(|_| "File is not a zip file".to_string())?;
    let mut names: Vec<String> = (0..z.len())
        .filter_map(|i| z.by_index_raw(i).ok().and_then(|f| f.name().ok().map(|n| n.to_string())))
        .filter(|n| {
            let l = n.to_lowercase();
            (l.ends_with(".srt") || l.ends_with(".vtt")) && !n.starts_with("__MACOSX")
        })
        .collect();
    if names.is_empty() {
        return Err("That subtitle download didn't contain an .srt file.".into());
    }
    if ctx.get("kind") == Some(&json!("episode")) && names.len() > 1 {
        let s = py_str(ctx.get("season"));
        let e = py_str(ctx.get("episode"));
        let pat = format!(r"[Ss]0?{}[ ._-]*[Ee]0?{}(?!\d)|\b0?{}x0?{}\b", fancy_regex::escape(&s), fancy_regex::escape(&e), fancy_regex::escape(&s), fancy_regex::escape(&e));
        if let Ok(re) = fancy_regex::Regex::new(&pat) {
            let hits: Vec<String> = names.iter().filter(|n| re.is_match(n).unwrap_or(false)).cloned().collect();
            if !hits.is_empty() {
                names = hits;
            }
        }
    }
    names.sort_by_key(|n| (!n.to_lowercase().ends_with(".srt"), n.chars().count()));
    let name = names[0].clone();
    let mut buf = vec![];
    {
        let mut f = z.by_name(&name).map_err(|e| e.to_string())?;
        std::io::Read::read_to_end(&mut f, &mut buf).map_err(|e| e.to_string())?;
    }
    let ext = Path::new(&name).extension().map(|e| format!(".{}", e.to_string_lossy().to_lowercase())).unwrap_or_default();
    Ok((decode_sub(&buf), ext))
}

fn sub_length_mismatch(c: &crate::routes::Ctx, video: &Path, text: &str) -> Option<String> {
    let dur = c.app.lib.video_duration(video);
    let end = crate::subsync::last_cue_end(text);
    if dur == 0.0 || end == 0.0 {
        return None;
    }
    if end > dur + 90.0 {
        return Some(format!(
            "Those subtitles run {} min past the end of this video - probably a different version.",
            ((end - dur) / 60.0).floor() as i64 + 1
        ));
    }
    if dur > 600.0 && end < dur * 0.6 {
        return Some("Those subtitles stop long before the video ends - probably a different version or episode.".into());
    }
    None
}

/// A subtitle file as text: UTF-8 / UTF-16 / Windows-1252 (server.py decode_sub), universal newlines.
fn read_text(p: &Path) -> String {
    let b = std::fs::read(p).unwrap_or_default();
    decode_sub(&b).replace("\r\n", "\n").replace('\r', "\n")
}

fn subs_download(c: &crate::routes::Ctx, video_rel: &str, sub_id: &str, lang: Option<&Value>, hash_match: bool, check_length: bool) -> Result<Value, String> {
    let video = c.app.lib.video(video_rel).ok_or("Unknown video")?;
    let ctx = video_context(c, video_rel)?;
    let mut ext = ".srt".to_string();
    let text = if let Some(id) = sub_id.strip_prefix("os:") {
        let fid: i64 = id.trim().parse().map_err(|_| format!("invalid literal for int() with base 10: '{}'", id))?;
        let headers = os_headers(&c.app.config, true)?;
        let r = match http_json(&format!("{}/download", os_base()), "POST", &headers, Some(&json!({"file_id": fid, "sub_format": "srt"}))) {
            Ok(r) => r,
            Err(HErr::Status(code, _, p)) => {
                let p = if p.is_object() { p } else { json!({}) };
                if code == 406 || p.get("remaining").is_some() {
                    let tr = |k: &str| if crate::util::truthy(p.get(k)) { Some(py_str(p.get(k))) } else { None };
                    let reset = tr("reset_time").or_else(|| tr("reset_time_utc")).unwrap_or_else(|| "tomorrow".into());
                    let more = if crate::util::truthy(cfg(&c.app.config).get("os_username")) {
                        ""
                    } else {
                        " Add your free OpenSubtitles username & password in Settings to get 20 a day."
                    };
                    return Err(format!("OpenSubtitles daily download limit reached (resets {}).{}", reset, more));
                }
                if code == 401 {
                    {
                        let mut t = token();
                        t.token = None;
                    }
                    return Err("OpenSubtitles needs you to log in again — check the username/password in Settings.".into());
                }
                if crate::util::truthy(p.get("message")) {
                    return Err(py_str(p.get("message")));
                }
                return Err(format!("OpenSubtitles download failed ({}).", code));
            }
            Err(HErr::Other(m)) => return Err(m),
        };
        let link = r.get("link").ok_or("'link'")?;
        decode_sub(&http_bytes(&py_str(Some(link)))?)
    } else if let Some(url) = sub_id.strip_prefix("subdl:") {
        let full = if url.starts_with('/') { format!("{}{}", subdl_dl(), url) } else { url.to_string() };
        let data = http_bytes(&full)?;
        if data.starts_with(b"PK") {
            let (t, e) = pick_from_zip(&data, &ctx)?;
            ext = e;
            t
        } else {
            decode_sub(&data)
        }
    } else {
        return Err("Unknown subtitle".into());
    };
    if !text.contains("-->") {
        return Err("The downloaded file doesn't look like subtitles.".into());
    }
    if check_length {
        if let Some(bad) = sub_length_mismatch(c, &video, &text) {
            return Err(bad);
        }
    }
    let lang_in = if crate::util::truthy(lang) { py_str(lang) } else { "en".into() };
    let mut lang: String = lang_in.to_lowercase().chars().filter(|ch| ch.is_ascii_lowercase() || *ch == '-').take(6).collect();
    if lang.is_empty() {
        lang = "en".into();
    }
    let conf = crate::admin::subs_config(&read_json(&c.app.config));
    let mut removed = vec![];
    if conf["single"] == json!(true) {
        for old in c.app.lib.subtitles_list(video_rel) {
            let p = py_str(old.get("path"));
            if p.starts_with("embedded/") {
                continue;
            }
            if delete_file(c, &p).is_ok() {
                removed.push(p);
            }
        }
    }
    let stem = video.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    let mut dest = video.with_file_name(format!("{}.{}{}", stem, lang, ext));
    let mut n = 2;
    while dest.exists() {
        if read_text(&dest).trim() == text.trim() {
            break;
        }
        dest = video.with_file_name(format!("{}.{}.{}{}", stem, lang, n, ext));
        n += 1;
    }
    std::fs::write(&dest, text.replace("\r\n", "\n")).map_err(|e| e.to_string())?;
    c.app.lib.invalidate();
    let saved = c.app.lib.rel_of(&dest);
    let sync = !hash_match && c.app.lib.ffmpeg_bin().is_some();   // not timed against this exact file: line it up in the background
    if sync {
        status().set(&saved, json!({"state": "running", "at": crate::util::now()}));
    }
    let out = json!({"ok": true, "saved": saved, "removed": removed, "subtitles": c.app.lib.subtitles_list(video_rel)});
    if sync {
        start_autosync(c, &video, &saved);
    }
    Ok(out)
}

fn subs_auto(c: &crate::routes::Ctx, video_rel: &str) -> Result<Value, String> {
    let conf = crate::admin::subs_config(&read_json(&c.app.config));
    let (os, subdl) = has_providers(&conf);
    let subs = || c.app.lib.subtitles_list(video_rel);
    if conf["auto"] != json!(true) || !(os || subdl) || c.app.lib.video(video_rel).is_none() {
        return Ok(json!({"ok": true, "added": false, "subtitles": subs()}));
    }
    let have: std::collections::HashSet<String> = subs().iter().map(|s| first_chars(&py_str(s.get("lang")), 2)).collect();
    let want = conf["langs"].get(0).map(|v| py_str(Some(v))).unwrap_or_else(|| "en".into());
    let w2 = first_chars(&want, 2);
    if have.contains(&w2) {
        return Ok(json!({"ok": true, "added": false, "subtitles": subs()}));
    }
    let res = subs_search(c, video_rel, Some(vec![want.clone()]))?;
    let all: Vec<Value> = res["results"].as_array().cloned().unwrap_or_default();
    let same = |r: &Value| first_chars(&py_str(r.get("lang")), 2) == w2;
    let mut pick: Vec<Value> = all.iter().filter(|r| same(r) && r["ai"] != json!(true)).cloned().collect();
    if pick.is_empty() {
        pick = all.iter().filter(|r| same(r)).cloned().collect();
    }
    for r in pick.iter().take(4) {
        let hm = r["hashMatch"] == json!(true);
        match subs_download(c, video_rel, &py_str(r.get("id")), r.get("lang"), hm, !hm) {
            Ok(mut out) => {
                out["added"] = json!(true);
                return Ok(out);
            }
            Err(e) => {
                if e.to_lowercase().contains("limit") {
                    return Err(e);
                }
            }
        }
    }
    Ok(json!({"ok": true, "added": false, "subtitles": subs()}))
}

fn save_subs_config(c: &crate::routes::Ctx, body: &Value) -> Result<Value, String> {
    let b = body.as_object().cloned().unwrap_or_default();
    let tr = |k: &str| crate::util::truthy(b.get(k));
    let mut conf = cfg(&c.app.config);
    for k in ["os_api_key", "os_username", "os_password", "subdl_api_key"] {
        if let Some(v) = b.get(k).filter(|v| !v.is_null()) {
            let mut v = py_str(Some(v)).trim().to_string();
            if k.ends_with("api_key") {
                v = crate::tmdb::clean_key(&v);
            }
            if !v.is_empty() || tr(&format!("clear_{}", k)) {
                conf.insert(k.into(), json!(v));
            }
        }
    }
    if let Some(v) = b.get("sub_langs") {
        let l: Vec<String> = py_str(Some(v)).split(',').map(|x| x.trim().to_lowercase()).filter(|x| !x.is_empty()).collect();
        conf.insert("sub_langs".into(), json!(if l.is_empty() { "en".to_string() } else { l.join(",") }));
    }
    for k in ["sub_auto", "sub_single"] {
        if b.contains_key(k) {
            conf.insert(k.into(), json!(tr(k)));
        }
    }
    write_json(&c.app.config, &Value::Object(conf.clone())).map_err(|e| e.to_string())?;
    {
        let mut t = token();
        t.token = None;
        t.base = None;
        t.at = 0.0;
    }
    let mut msgs: Vec<String> = vec![];
    let ct = |k: &str| crate::util::truthy(conf.get(k));
    if ct("os_api_key") && tr("os_api_key") {
        match http_json(&format!("{}/infos/formats", os_env()), "GET", &[("Api-Key", cfg_str(&conf, "os_api_key"))], None) {
            Err(HErr::Status(401 | 403, ..)) => {
                return Err("OpenSubtitles says that API key isn't valid. Copy it again from opensubtitles.com → API consumers.".into())
            }
            Err(HErr::Other(m)) => return Err(m),
            _ => {}
        }
    }
    if ct("os_username") && (tr("os_username") || tr("os_password")) {
        os_login(&c.app.config, true)?;
        msgs.push("OpenSubtitles account connected".into());
    }
    if ct("subdl_api_key") && tr("subdl_api_key") {
        let params: Vec<(String, Value)> = vec![
            ("api_key".into(), json!(cfg_str(&conf, "subdl_api_key"))),
            ("tmdb_id".into(), json!(603)),
            ("type".into(), json!("movie")),
            ("languages".into(), json!("EN")),
        ];
        match http_json(&format!("{}/subtitles?{}", subdl_base(), crate::tmdb::urlencode(&params)), "GET", &[], None) {
            Ok(r) => {
                if r.get("status") == Some(&json!(false)) && py_str(Some(&r.get("error").cloned().unwrap_or(json!("")))).to_lowercase().contains("key") {
                    return Err("SubDL says that API key isn't valid.".into());
                }
            }
            Err(HErr::Status(..)) => {}
            Err(HErr::Other(m)) => return Err(m),
        }
    }
    Ok(json!({"ok": true, "config": crate::admin::subs_config(&read_json(&c.app.config)), "messages": msgs}))
}

// ---------------------------------------------------------------- auto-sync

fn video_for_id(c: &crate::routes::Ctx, vid: &str) -> Result<PathBuf, String> {
    if let Some(f) = c.app.lib.video(vid) {
        if f.is_file() {
            return Ok(f);
        }
    }
    let lib = c.app.lib.scan_shared();
    for t in lib.get("titles").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
        let vp = t.get("videoPath").and_then(|v| v.as_str()).unwrap_or("");
        if t.get("id").and_then(|v| v.as_str()) == Some(vid) && t.get("type").and_then(|v| v.as_str()) == Some("movie") && !vp.is_empty() {
            return c.app.lib.video(vp).ok_or_else(|| "Unknown video".to_string());
        }
        for e in t.get("episodes").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
            if e.get("id").and_then(|v| v.as_str()) == Some(vid) || e.get("key").and_then(|v| v.as_str()) == Some(vid) {
                let ep = e.get("videoPath").and_then(|v| v.as_str()).unwrap_or("");
                return c.app.lib.video(ep).ok_or_else(|| "Unknown video".to_string());
            }
        }
    }
    Err("Unknown video".into())
}

fn sub_text(lib: &crate::library::Library, sp: &str) -> Result<String, String> {
    if let Some(rest) = sp.strip_prefix("embedded/") {
        let (vrel, idx) = rest.rsplit_once('#').ok_or("not enough values to unpack (expected 2, got 1)")?;
        let i: i64 = idx.trim().parse().map_err(|_| format!("invalid literal for int() with base 10: '{}'", idx))?;
        let p = lib.extract_sub(vrel, i)?;
        return Ok(String::from_utf8_lossy(&std::fs::read(&p).map_err(|e| e.to_string())?).replace("\r\n", "\n"));
    }
    match lib.resolve(sp) {
        Some(f) if is_sub_file(&f) => Ok(read_text(&f)),
        _ => Err("Unknown subtitle file".into()),
    }
}

fn is_remote(lib: &crate::library::Library, f: &Path) -> bool {
    let fs = f.canonicalize().unwrap_or_else(|_| f.to_path_buf());
    fs.to_string_lossy().contains("NimbusDrive")
        || lib.roots().iter().any(|r| r.remote && fs.starts_with(r.path.canonicalize().unwrap_or_else(|_| r.path.clone())))
}

fn apply_sync(data: &Path, sp: &str, offset: f64, scale: f64) -> Result<(), String> {
    let _g = STATE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let _ = std::fs::create_dir_all(data);
    let f = data.join("sub_offsets.json");
    let mut offs = obj(&f);
    if offset.abs() >= 0.05 {
        offs.insert(sp.into(), json!(round2(offset.clamp(-600.0, 600.0))));
    } else {
        offs.remove(sp);
    }
    write_json(&f, &Value::Object(offs)).map_err(|e| e.to_string())?;
    let f = data.join("sub_scales.json");
    let mut scs = obj(&f);
    if (scale - 1.0).abs() > 1e-6 {
        scs.insert(sp.into(), json!(scale));
    } else {
        scs.remove(sp);
    }
    write_json(&f, &Value::Object(scs)).map_err(|e| e.to_string())
}

/// Measure the subtitle's offset (and frame-rate scale) against the video's speech; save it if confident enough.
fn run_autosync(lib: &crate::library::Library, data: &Path, video: &Path, sp: &str, apply: bool, min_conf: f64) -> Result<Map<String, Value>, String> {
    let ffmpeg = lib.ffmpeg_bin().ok_or("Auto-sync needs ffmpeg (brew install ffmpeg).")?;
    status().set(sp, json!({"state": "running", "at": crate::util::now()}));
    let run = || -> Result<Map<String, Value>, String> {
        let text = sub_text(lib, sp)?;
        let key = crate::media::file_key(video, "subsync2").unwrap_or_default();
        let res = crate::subsync::sync(&ffmpeg, video, &text, lib.video_duration(video), &data.join("subsync_cache.json"), &key, is_remote(lib, video))?;
        let method = py_str(res.get("method"));
        let conf = num(res.get("confidence"));
        let (off, sc) = (num(res.get("offset")), num(res.get("scale")));
        let applied = apply && method != "none" && conf >= min_conf;
        if applied {
            apply_sync(data, sp, off, sc)?;
        }
        let keep = applied || !apply;
        let mut out = Map::new();
        out.insert("ok".into(), json!(true));
        out.insert("offset".into(), if keep { res.get("offset").cloned().unwrap_or(json!(0.0)) } else { json!(0.0) });
        out.insert("scale".into(), if keep { res.get("scale").cloned().unwrap_or(json!(1.0)) } else { json!(1.0) });
        out.insert("confidence".into(), res.get("confidence").cloned().unwrap_or(json!(0.0)));
        out.insert("method".into(), if keep { json!(method) } else { json!("none") });
        out.insert("measured".into(), json!({"offset": res.get("offset").cloned().unwrap_or(Value::Null), "scale": res.get("scale").cloned().unwrap_or(Value::Null)}));
        out.insert("applied".into(), json!(applied));
        out.insert("seconds".into(), res.get("seconds").cloned().unwrap_or(Value::Null));
        Ok(out)
    };
    match run() {
        Ok(out) => {
            let mut st = out.clone();
            st.insert("state".into(), json!("done"));
            st.insert("at".into(), json!(crate::util::now()));
            status().set(sp, Value::Object(st));
            lib.invalidate();
            Ok(out)
        }
        Err(e) => {
            status().set(sp, json!({"state": "error", "error": e, "at": crate::util::now()}));
            Err(e)
        }
    }
}

/// Background auto-sync after a download: applied only when clearly confident.
fn start_autosync(c: &crate::routes::Ctx, video: &Path, sp: &str) {
    let (lib, data, video, sp) = (c.app.lib.clone(), c.app.data.clone(), video.to_path_buf(), sp.to_string());
    std::thread::spawn(move || {
        let _ = run_autosync(&lib, &data, &video, &sp, true, crate::subsync::APPLY_CONFIDENCE);
    });
}

fn subs_autosync(c: &crate::routes::Ctx, body: &Value) -> Result<Value, String> {
    let pick = |a: &str, b: &str| {
        if crate::util::truthy(body.get(a)) {
            py_str(body.get(a))
        } else if crate::util::truthy(body.get(b)) {
            py_str(body.get(b))
        } else {
            String::new()
        }
    };
    let video = video_for_id(c, &pick("id", "video"))?;
    let track = pick("track", "path");
    let sp = if !track.is_empty() {
        track
    } else {
        let vrel = c.app.lib.rel_of(&video);
        c.app
            .lib
            .subtitles_list(&vrel)
            .into_iter()
            .map(|s| py_str(s.get("path")))
            .find(|p| !p.starts_with("embedded/"))
            .ok_or("This video has no downloaded subtitles to sync.")?
    };
    let mut out = run_autosync(&c.app.lib, &c.app.data, &video, &sp, true, 0.15)?;
    out.insert("track".into(), json!(sp));
    out.insert("subtitles".into(), json!(c.app.lib.subtitles_list(&c.app.lib.rel_of(&video))));
    Ok(Value::Object(out))
}

fn body_str(body: &Value, k: &str) -> Result<String, String> {
    match body.get(k) {
        None => Err(format!("'{}'", k)),
        Some(v) => Ok(py_str(Some(v))),
    }
}

/// Plugged into routes::dispatch.
pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if c.get() && c.path == "/api/subs/syncstatus" {
        let sp = c.q("path");
        let offs = obj(&c.app.data.join("sub_offsets.json"));
        let scales = obj(&c.app.data.join("sub_scales.json"));
        let mut st = match status().get(&sp) {
            Some(Value::Object(m)) => m,
            _ => {
                let mut m = Map::new();
                m.insert("state".into(), json!("idle"));
                m
            }
        };
        st.insert("offset".into(), offs.get(&sp).cloned().unwrap_or(json!(0)));
        st.insert("scale".into(), scales.get(&sp).cloned().unwrap_or(json!(1.0)));
        st.insert("path".into(), json!(sp));
        return Some(Resp::json(&Value::Object(st), 200));
    }
    if c.get() && c.path == "/api/subs/search" {
        if !c.can_manage {
            return Some(Resp::error(403, "Finding subtitles works on the computer running Nimbus"));
        }
        let langs: Vec<String> = c.q("langs").split(',').filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
        let langs = if langs.is_empty() { None } else { Some(langs) };
        return Some(match subs_search(c, &c.q("video"), langs) {
            Ok(v) => Resp::json(&v, 200),
            Err(e) => Resp::json(&json!({"error": e, "results": []}), 200),
        });
    }
    if !c.post() {
        return None;
    }
    match c.path {
        "/api/subs/offset" | "/api/subs/delete" | "/api/subs/download" | "/api/subs/auto" | "/api/subs/config" | "/api/subs/autosync" => {}
        _ => return None,
    }
    if matches!(c.path, "/api/subs/delete" | "/api/subs/download" | "/api/subs/auto" | "/api/subs/config") && !c.can_manage {
        return Some(Resp::error(403, NOT_HERE));
    }
    if c.path == "/api/subs/config" && !c.settings_ok() {
        return Some(Resp::error(403, "Only the server's owner can change that setting."));
    }
    if c.path == "/api/subs/autosync" && !c.can_manage && !crate::guard::take_job(c.a, "autosync", 6) {
        return Some(Resp::error(429, "Too many subtitle fixes at once. Try again in a minute.")); // each one is ffmpeg work
    }
    let body = match c.body(1024 * 1024) {
        Ok(b) => b,
        Err(e) => return Some(Resp::error(400, &e)),
    };
    let r: Result<Resp, String> = match c.path {
        "/api/subs/offset" => set_offset(c, &body),
        "/api/subs/delete" => delete(c, &body),
        "/api/subs/download" => (|| {
            let video = body_str(&body, "video")?;
            let id = body_str(&body, "id")?;
            let v = subs_download(c, &video, &id, body.get("lang"), crate::util::truthy(body.get("hashMatch")), false)?;
            Ok(Resp::json(&v, 200))
        })(),
        "/api/subs/auto" => body_str(&body, "video").and_then(|v| subs_auto(c, &v)).map(|v| Resp::json(&v, 200)),
        "/api/subs/config" => save_subs_config(c, &body).map(|v| Resp::json(&v, 200)),
        _ => subs_autosync(c, &body).map(|v| Resp::json(&v, 200)),
    };
    Some(crate::routes::ok(r))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rounding_like_python() {
        assert_eq!(round2(1.234), 1.23);
        assert_eq!(round2(-0.456), -0.46);
        assert_eq!(round2(2.0), 2.0);
        assert_eq!(round2(0.135), 0.14);
        assert_eq!(round2(0.125), 0.12);
    }

    #[test]
    fn floats_like_python() {
        assert_eq!(py_float(Some(&json!("1.5"))), Ok(1.5));
        assert_eq!(py_float(Some(&json!(2))), Ok(2.0));
        assert!(py_float(Some(&json!("x"))).is_err());
        assert_eq!(py_float(None), Ok(0.0));
    }
}

#[cfg(test)]
mod online_tests {
    use super::*;

    #[test]
    fn release_scores_like_python() {
        // values from server.py release_score
        assert_eq!(release_score("Some.Film.2020.1080p.WEB-GRP", "Some Film (2020).mkv").map(round2), Some(0.67));
        assert_eq!(release_score("", "x.mkv"), None);
        assert_eq!(release_score("Some.Release.1.1080p.WEB", "Plain (2020).mp4").map(round2), Some(0.0));
    }

    #[test]
    fn titles_and_decoding() {
        assert_eq!(py_title("brazillian portuguese"), "Brazillian Portuguese");
        assert_eq!(py_title("farsi_persian"), "Farsi_Persian");
        assert_eq!(decode_sub(b"\xef\xbb\xbfhi"), "hi");
        assert_eq!(decode_sub(b"caf\xe9 \x80"), "café €");
        assert_eq!(decode_sub(b"\x81"), "\u{81}");
        assert_eq!(decode_sub(b"\xff\xfeh\x00i\x00"), "hi");
        assert_eq!(subdl_name("english"), Some("en"));
        assert_eq!(subdl_name("portuguese (br)"), Some("pb"));
    }
}
