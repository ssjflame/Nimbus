//! Host-side Prowlarr search (port of server/prowlarr.py plus the show_missing / show_find glue in server.py).
//! Credentials stay in the server config; the page only ever gets opaque grab ids, never a download URL.
use crate::accounts::Accounts;
use crate::episodes as E;
use crate::http::Resp;
use crate::util::{now, py_str, quote, read_json, truthy, write_json};
use crate::App;
use regex::Regex;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::io::Read;
use std::path::Path;
use std::sync::{Arc, Condvar, Mutex, OnceLock};
use std::time::Duration;

/// Bad request (400) or a problem talking to Prowlarr (502).
#[derive(Debug, Clone, PartialEq)]
pub enum PErr {
    Value(String),
    Upstream(String),
}

fn val<T>(m: &str) -> Result<T, PErr> {
    Err(PErr::Value(m.to_string()))
}
fn up<T>(m: &str) -> Result<T, PErr> {
    Err(PErr::Upstream(m.to_string()))
}

impl PErr {
    pub fn resp(&self) -> Resp {
        match self {
            PErr::Value(m) => Resp::error(400, m),
            PErr::Upstream(m) => Resp::error(502, m),
        }
    }
}

fn re(cell: &'static OnceLock<Regex>, pat: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pat).expect("regex"))
}

// ---------------------------------------------------------------- URLs
/// The parts of an http(s) URL that urllib.parse.urlsplit would give.
#[derive(Debug, Clone, PartialEq)]
pub struct Web {
    pub scheme: String,
    pub netloc: String,
    pub host: String,
    pub port: Option<u32>,
    pub path: String,
    pub query: String,
    pub fragment: String,
}

impl Web {
    pub fn geturl(&self) -> String {
        let mut s = format!("{}://{}{}", self.scheme, self.netloc, self.path);
        if !self.query.is_empty() {
            s.push('?');
            s.push_str(&self.query);
        }
        if !self.fragment.is_empty() {
            s.push('#');
            s.push_str(&self.fragment);
        }
        s
    }
}

/// An absolute http/https URL with a host and no user:password part, else None.
pub fn web_url(value: &str) -> Option<Web> {
    if value.is_empty() || value.chars().any(|c| c.is_whitespace() || (c as u32) < 0x20 || c == '\x7f' || c == '\\') {
        return None;
    }
    let colon = value.find(':')?;
    let scheme = value[..colon].to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return None;
    }
    let rest = value[colon + 1..].strip_prefix("//")?;
    let end = rest.find(|c| c == '/' || c == '?' || c == '#').unwrap_or(rest.len());
    let netloc = &rest[..end];
    let mut tail = &rest[end..];
    let mut fragment = "";
    if let Some(i) = tail.find('#') {
        fragment = &tail[i + 1..];
        tail = &tail[..i];
    }
    let mut query = "";
    if let Some(i) = tail.find('?') {
        query = &tail[i + 1..];
        tail = &tail[..i];
    }
    if netloc.contains('@') {
        return None;
    }
    let (host, port) = if let Some(i) = netloc.find('[') {
        let inner = &netloc[i + 1..];
        let j = inner.find(']')?;
        let after = &inner[j + 1..];
        (&inner[..j], after.find(':').map(|k| &after[k + 1..]).unwrap_or(""))
    } else if netloc.contains(']') {
        return None;
    } else {
        match netloc.find(':') {
            Some(i) => (&netloc[..i], &netloc[i + 1..]),
            None => (netloc, ""),
        }
    };
    if host.is_empty() {
        return None;
    }
    let port = if port.is_empty() {
        None
    } else {
        if !port.bytes().all(|b| b.is_ascii_digit()) || port.len() > 6 {
            return None;
        }
        let p: u32 = port.parse().ok()?;
        if p > 65535 {
            return None;
        }
        Some(p)
    };
    Some(Web { scheme, netloc: netloc.to_string(), host: host.to_lowercase(), port, path: tail.to_string(), query: query.to_string(), fragment: fragment.to_string() })
}

fn same_service(url: &str, base: &str) -> bool {
    match (web_url(url), web_url(base)) {
        (Some(u), Some(b)) => u.scheme == b.scheme && u.host == b.host && u.port == b.port,
        _ => false,
    }
}

/// The URL to fetch for a result's downloadUrl, or None. Links on the configured service are used as they are.
/// Prowlarr's download proxy (<urlBase>/<indexerId>/download?...) is often spelled with another host: it is always
/// sent to the configured base, so a result can never make the server contact any other host.
fn rebase(url: &str, base: &str) -> Option<String> {
    if same_service(url, base) {
        return Some(url.to_string());
    }
    let u = web_url(url)?;
    let b = web_url(base)?;
    let prefix = b.path.trim_end_matches('/');
    let rest = u.path.strip_prefix(prefix)?;
    static R: OnceLock<Regex> = OnceLock::new();
    if !re(&R, r"^/[0-9]{1,9}/download$").is_match(rest) {
        return None;
    }
    let mut s = format!("{}://{}{}", b.scheme, b.netloc, u.path);
    if !u.query.is_empty() {
        s.push('?');
        s.push_str(&u.query);
    }
    Some(s)
}

/// urllib.parse.quote_plus
fn quote_plus(s: &str) -> String {
    let mut out = String::new();
    for &c in s.as_bytes() {
        if c.is_ascii_alphanumeric() || matches!(c, b'_' | b'.' | b'-' | b'~') {
            out.push(c as char);
        } else if c == b' ' {
            out.push('+');
        } else {
            out.push_str(&format!("%{:02X}", c));
        }
    }
    out
}

// ---------------------------------------------------------------- talking to Prowlarr
fn agent() -> &'static ureq::Agent {
    static A: OnceLock<ureq::Agent> = OnceLock::new();
    // never follow a redirect: the key must not travel anywhere but the configured service
    A.get_or_init(|| ureq::AgentBuilder::new().redirects(0).build())
}

struct Fetched {
    status: u16,
    location: String,
    body: Vec<u8>,
}

fn fetch(url: &str, key: &str, accept: &str, secs: u64, max: usize) -> Option<Fetched> {
    let r = agent().get(url).set("X-Api-Key", key).set("Accept", accept).timeout(Duration::from_secs(secs)).call();
    let resp = match r {
        Ok(resp) => resp,
        Err(ureq::Error::Status(_, resp)) => resp,
        Err(_) => return None,
    };
    let status = resp.status();
    let location = resp.header("location").unwrap_or("").to_string();
    let mut body = Vec::new();
    if (200..300).contains(&status) {
        if resp.into_reader().take(max as u64 + 1).read_to_end(&mut body).is_err() {
            return None;
        }
    }
    Some(Fetched { status, location, body })
}

fn api_get(base: &str, key: &str, path: &str, params: &[(&str, String)]) -> Result<Value, PErr> {
    let mut url = format!("{}/api/v1{}", base, path);
    if !params.is_empty() {
        let q: Vec<String> = params.iter().map(|(k, v)| format!("{}={}", quote_plus(k), quote_plus(v))).collect();
        url.push('?');
        url.push_str(&q.join("&"));
    }
    let max = 8 * 1024 * 1024;
    let f = match fetch(&url, key, "application/json", if params.is_empty() { 8 } else { 35 }, max) {
        Some(f) => f,
        None => return up("Could not reach Prowlarr or the request timed out. Check that it is running."),
    };
    if !(200..300).contains(&f.status) {
        return match f.status {
            401 | 403 => up("Prowlarr refused the API key. Check Settings → General."),
            300..=399 => up("Prowlarr redirected the request. Use its final base URL in connection settings."),
            429 => up("Prowlarr is rate limiting requests. Try again shortly."),
            code => Err(PErr::Upstream(format!("Prowlarr returned HTTP {}. Check the URL and indexer settings.", code))),
        };
    }
    if f.body.len() > max {
        return up("Prowlarr returned too much data. Try a more specific search.");
    }
    serde_json::from_slice(&f.body).map_err(|_| PErr::Upstream("Prowlarr did not return valid JSON. Check its base URL.".into()))
}

/// Check a connection the settings page sent: (base url, key) once Prowlarr itself has answered with them.
pub fn connection(body: &Value, current: &Value) -> Result<(String, String), PErr> {
    let base = body.get("url").and_then(|v| v.as_str());
    let key = match body.get("key") {
        None => Some(""),
        Some(v) => v.as_str(),
    };
    let (base, key) = match (base, key) {
        (Some(b), Some(k)) => (b, k),
        _ => return val("Enter a Prowlarr URL and API key."),
    };
    let url = match web_url(base.trim()) {
        Some(u) if u.query.is_empty() && u.fragment.is_empty() => u,
        _ => return val("Enter the Prowlarr HTTP or HTTPS base URL, without an API path or query."),
    };
    let base = url.geturl().trim_end_matches('/').to_string();
    let mut key = key.trim().to_string();
    if key.is_empty() && current.get("prowlarr_url").and_then(|v| v.as_str()) == Some(base.as_str()) {
        key = current.get("prowlarr_api_key").and_then(|v| v.as_str()).unwrap_or("").to_string();
    }
    if key.is_empty() || key.len() > 256 || !key.bytes().all(|b| (b'!'..=b'~').contains(&b)) {
        return val("Enter the API key from Prowlarr → Settings → General.");
    }
    let status = api_get(&base, &key, "/system/status", &[])?;
    let name = status.get("appName").map(|v| py_str(Some(v))).unwrap_or_default();
    if !status.is_object() || name.to_lowercase() != "prowlarr" {
        return up("This URL did not return a Prowlarr status response.");
    }
    Ok((base, key))
}

/// Settings → Downloads → Minimum seeders (per server, default 1). Applies to every Prowlarr search.
pub fn min_seeders(config: &Value) -> i64 {
    match config.get("prowlarr_min_seeders") {
        Some(Value::Number(n)) => n.as_i64().or_else(|| n.as_f64().map(|f| f as i64)).unwrap_or(1).clamp(0, 100_000),
        Some(Value::String(s)) => s.trim().parse::<i64>().map(|n| n.clamp(0, 100_000)).unwrap_or(1),
        _ => 1,
    }
}

/// A torrent with fewer seeders than the minimum is dropped; usenet (no seeders) always passes, and so does a
/// torrent whose indexer reports no seeder count at all (unknown is not zero).
pub fn seeded(raw: &Value, min: i64) -> bool {
    if min <= 0 || raw.get("protocol").and_then(|v| v.as_str()) == Some("usenet") {
        return true;
    }
    match raw.get("seeders").and_then(|v| v.as_f64()) {
        Some(n) => n >= min as f64,
        None => true,
    }
}

fn credentials(config: &Value) -> Result<(String, String), PErr> {
    let base = config.get("prowlarr_url").and_then(|v| v.as_str()).unwrap_or("");
    let key = config.get("prowlarr_api_key").and_then(|v| v.as_str()).unwrap_or("");
    if base.is_empty() || key.is_empty() {
        return val("Connect Prowlarr before searching.");
    }
    Ok((base.to_string(), key.to_string()))
}

fn is_int(v: &Value) -> bool {
    v.is_i64() || v.is_u64()
}

fn config_indexers(config: &Value) -> Vec<Value> {
    match config.get("prowlarr_indexer_ids") {
        Some(Value::Array(a)) => a.clone(),
        _ => vec![],
    }
}

pub fn indexers(config: &Value) -> Result<Value, PErr> {
    let (base, key) = credentials(config)?;
    let response = api_get(&base, &key, "/indexer", &[])?;
    let rows = match response.as_array() {
        Some(a) => a,
        None => return up("Prowlarr returned an unexpected indexer list."),
    };
    let mut available: Vec<(String, Value)> = Vec::new();
    for row in rows {
        if !row.is_object() || !truthy(row.get("enable")) {
            continue;
        }
        if let (Some(id), Some(name)) = (row.get("id").filter(|v| is_int(v)), row.get("name").and_then(|v| v.as_str())) {
            available.push((name.to_lowercase(), json!({"id": id, "name": name})));
        }
    }
    available.sort_by(|a, b| a.0.cmp(&b.0));
    let selected = if truthy(config.get("prowlarr_indexer_ids")) { config["prowlarr_indexer_ids"].clone() } else { json!([]) };
    Ok(json!({"indexers": available.into_iter().map(|x| x.1).collect::<Vec<Value>>(), "selected": selected}))
}

pub fn indexer_selection(config: &Value, ids: Option<&Value>) -> Result<Vec<i64>, PErr> {
    let ids = match ids.and_then(|v| v.as_array()) {
        Some(a) if a.len() <= 200 && a.iter().all(|v| is_int(v) && v.as_i64().map(|n| n > 0).unwrap_or(false)) => a,
        _ => return val("Select valid Prowlarr indexers."),
    };
    let listed = indexers(config)?;
    let available: HashSet<i64> = listed["indexers"].as_array().map(|a| a.iter().filter_map(|r| r["id"].as_i64()).collect()).unwrap_or_default();
    let mut selected: Vec<i64> = ids.iter().filter_map(|v| v.as_i64()).collect();
    selected.sort();
    selected.dedup();
    if !selected.iter().all(|i| available.contains(i)) {
        return val("An indexer is no longer enabled in Prowlarr. Reload Settings and try again.");
    }
    Ok(selected)
}

fn search_releases(base: &str, key: &str, query: &str, category: Option<i64>, indexer_ids: &[Value]) -> Result<Vec<Value>, PErr> {
    let mut params: Vec<(&str, String)> = vec![("query", query.to_string()), ("type", "search".to_string())];
    if let Some(c) = category {
        params.push(("categories", c.to_string()));
    }
    for i in indexer_ids {
        params.push(("indexerIds", py_str(Some(i))));
    }
    let response = api_get(base, key, "/search", &params)?;
    match response {
        Value::Array(a) => Ok(a.into_iter().filter(|r| r.is_object()).collect()),
        _ => up("Prowlarr returned an unexpected search response."),
    }
}

fn has_category(row: &Value, category: i64) -> bool {
    // Prowlarr can supply both standard Torznab ids and indexer-specific ids.
    row.get("categories").and_then(|v| v.as_array()).map(|a| a.iter().any(|item| item.is_object() && item.get("id").filter(|v| is_int(v)).and_then(|v| v.as_i64()).map(|n| category <= n && n < category + 1000).unwrap_or(false))).unwrap_or(false)
}

// ---------------------------------------------------------------- results
/// One result as the page gets it, plus the download link the page never sees.
struct Row {
    v: Map<String, Value>,
    dl: Option<String>,
}

fn count(v: Option<&Value>) -> Value {
    match v {
        Some(x) if is_int(x) && x.as_i64().map(|n| n >= 0).unwrap_or(x.is_u64()) => x.clone(),
        _ => Value::Null,
    }
}

fn magnet_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"(?i)^magnet:\?xt=urn:bt(?:ih|mh):[a-z0-9]+(?:&|$)")
}

/// Magnet link for a result: magnetUrl, else a magnet in guid/downloadUrl (public trackers put it there), else
/// one built from infoHash.
fn magnet(row: &Value, title: &str) -> String {
    for k in ["magnetUrl", "guid", "downloadUrl"] {
        if let Some(v) = row.get(k).and_then(|v| v.as_str()) {
            if magnet_re().is_match(v.trim()) {
                return v.trim().to_string();
            }
        }
    }
    if let Some(h) = row.get("infoHash").and_then(|v| v.as_str()) {
        let h = h.trim();
        let hex40 = h.len() == 40 && h.bytes().all(|b| b.is_ascii_hexdigit());
        let b32 = h.len() == 32 && h.bytes().all(|b| b.is_ascii_alphabetic() || (b'2'..=b'7').contains(&b));
        if hex40 || b32 {
            let name: String = title.trim().chars().take(200).collect();
            return format!("magnet:?xt=urn:btih:{}&dn={}", h.to_lowercase(), quote(&name));
        }
    }
    String::new()
}

fn is_web(v: Option<&Value>) -> bool {
    v.and_then(|x| x.as_str()).map(|s| web_url(s).is_some()).unwrap_or(false)
}

fn result(row: &Value) -> Option<Row> {
    let title = row.get("title").and_then(|v| v.as_str())?;
    if title.trim().is_empty() {
        return None;
    }
    let mut details = row.get("infoUrl");
    if !is_web(details) {
        details = row.get("commentUrl");
    }
    let magnet = magnet(row, title);
    let protocol = row.get("protocol").cloned().unwrap_or(Value::Null);
    let mut v = Map::new();
    v.insert("title".into(), json!(title));
    v.insert("indexer".into(), if truthy(row.get("indexer")) { row["indexer"].clone() } else { json!("") });
    v.insert("protocol".into(), protocol.clone());
    v.insert("size".into(), count(row.get("size")));
    v.insert("seeders".into(), count(row.get("seeders")));
    v.insert("leechers".into(), count(row.get("leechers")));
    v.insert("date".into(), row.get("publishDate").cloned().unwrap_or(Value::Null));
    v.insert("details".into(), if is_web(details) { details.cloned().unwrap_or(json!("")) } else { json!("") });
    v.insert("magnet".into(), json!(magnet));
    // parsed once here so every client and the series planner filter releases the same way
    v.insert("tags".into(), crate::reltags::tags(title));
    let torrent = protocol.is_null() || protocol.as_str() == Some("torrent");
    let dl = if magnet.is_empty() && torrent { row.get("downloadUrl").and_then(|x| x.as_str()).map(|s| s.to_string()) } else { None };
    Some(Row { v, dl })
}

// Short-lived map from an opaque result id to the .torrent link Prowlarr gave us in a search.
const GRAB_TTL: f64 = 6.0 * 3600.0;
const TORRENT_MAX: usize = 5 * 1024 * 1024;

fn grabs() -> &'static Mutex<HashMap<String, (String, f64)>> {
    static G: OnceLock<Mutex<HashMap<String, (String, f64)>>> = OnceLock::new();
    G.get_or_init(|| Mutex::new(HashMap::new()))
}

fn attach(rows: Vec<Row>, base: &str) -> Vec<Value> {
    let t = now();
    let mut g = grabs().lock().unwrap();
    g.retain(|_, v| v.1 >= t);
    let mut out = Vec::with_capacity(rows.len());
    for mut row in rows {
        let mut gid = String::new();
        let mut dl = row.dl.as_deref().and_then(|d| rebase(d, base));
        if dl.is_none() {
            // a magnet result gets an id too, so a device can ask a server to open it
            dl = row.v.get("magnet").and_then(|m| m.as_str()).filter(|m| magnet_re().is_match(m)).map(String::from);
        }
        if let Some(dl) = dl {
            gid = crate::util::token_urlsafe(12);
            g.insert(gid.clone(), (dl, t + GRAB_TTL));
        }
        row.v.insert("grab".into(), json!(gid));
        out.push(Value::Object(row.v));
    }
    out
}

fn open_file(path: &Path) -> Result<(), PErr> {
    let mut cmd = if cfg!(target_os = "macos") {
        let mut c = std::process::Command::new("open");
        c.arg(path);
        c
    } else if cfg!(windows) {
        let mut c = std::process::Command::new("cmd");
        c.args(["/C", "start", ""]).arg(path);
        c
    } else {
        let mut c = std::process::Command::new("xdg-open");
        c.arg(path);
        c
    };
    match cmd.stdin(std::process::Stdio::null()).stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null()).spawn() {
        Ok(mut child) => {
            std::thread::spawn(move || {
                let _ = child.wait();
            });
            Ok(())
        }
        Err(_) => up("Couldn't open your torrent app. Set one as the default for .torrent files."),
    }
}

fn find_sub(hay: &[u8], needle: &[u8]) -> bool {
    hay.windows(needle.len()).any(|w| w == needle)
}

/// Download the .torrent for a search result via Prowlarr and hand it to the default torrent app.
/// Returns {"magnet": ...} when Prowlarr resolves the release to a magnet link instead.
/// The download address a live grab id stands for (None when unknown / expired).
pub fn peek(gid: &str) -> Option<String> {
    grabs().lock().unwrap().get(gid).filter(|e| e.1 >= now()).map(|e| e.0.clone())
}

/// A fresh grab id for a download address kept from an earlier search (a title request's attached release).
pub fn regrab(url: &str) -> String {
    let gid = crate::util::token_urlsafe(12);
    grabs().lock().unwrap().insert(gid.clone(), (url.to_string(), now() + 600.0));
    gid
}

/// Hand a release to THIS server's torrent app: people with "download" here, from a device that isn't limited.
pub fn can_grab_here(c: &crate::routes::Ctx) -> bool {
    if !search_allowed(c) {
        return false;
    }
    if c.a.active {
        c.a.can("download")
    } else {
        crate::features::legacy_manage(c.app, c.req)
    }
}

/// Prowlarr SEARCH: everyone signed in, unless parental controls limit their account or the profile in use.
pub fn search_allowed(c: &crate::routes::Ctx) -> bool {
    if !c.app.accounts.can_use_prowlarr(c.a, c.req, Accounts::is_loopback(c.req)) {
        return false;
    }
    !(c.a.active && crate::parental::restricts(&crate::parental::layers_for(c.app, c.req, c.a)))
}

pub fn grab(config: &Value, gid: &str, folder: &Path) -> Result<Value, PErr> {
    let (base, key) = credentials(config)?;
    let entry = grabs().lock().unwrap().get(gid).cloned();
    let url = match entry {
        Some((url, until)) if until >= now() => url,
        _ => return val("That result has expired. Search again."),
    };
    if url.starts_with("magnet:") {
        return Ok(json!({ "magnet": url }));
    }
    if !same_service(&url, &base) {
        return val("That result no longer matches your Prowlarr connection. Search again.");
    }
    let f = match fetch(&url, &key, "application/x-bittorrent", 30, TORRENT_MAX) {
        Some(f) => f,
        None => return up("Could not reach Prowlarr or the download timed out."),
    };
    if !(200..300).contains(&f.status) {
        if (300..400).contains(&f.status) {
            if magnet_re().is_match(&f.location) {
                return Ok(json!({"magnet": f.location}));
            }
            return up("The indexer redirected the download somewhere Nimbus won't follow.");
        }
        return Err(PErr::Upstream(format!("Prowlarr couldn't fetch the torrent (HTTP {}).", f.status)));
    }
    let data = f.body;
    if data.len() > TORRENT_MAX {
        return up("That torrent file is unexpectedly large.");
    }
    if !data.starts_with(b"d") || !find_sub(&data, b"4:info") {
        return up("Prowlarr didn't return a valid .torrent file.");
    }
    let _ = std::fs::create_dir_all(folder);
    if let Ok(rd) = std::fs::read_dir(folder) {
        // keep the folder tidy: drop files older than a day
        for e in rd.flatten() {
            let p = e.path();
            let old = e.metadata().ok().and_then(|m| m.modified().ok()).and_then(|m| m.elapsed().ok()).map(|d| d.as_secs() > 86400).unwrap_or(false);
            if old && p.extension().map(|x| x == "torrent").unwrap_or(false) {
                let _ = std::fs::remove_file(&p);
            }
        }
    }
    let path = folder.join(format!("{}.torrent", gid));
    if std::fs::write(&path, &data).is_err() {
        return up("Couldn't save the torrent file.");
    }
    open_file(&path)?;
    Ok(json!({"opened": true}))
}

fn category(kind: &str) -> Option<i64> {
    match kind {
        "movie" => Some(2000),
        "show" => Some(5000),
        _ => None,
    }
}

pub fn search_variants(s: &str) -> Vec<String> {
    let plain = E::search_spelling(s);
    static ARTICLE: OnceLock<Regex> = OnceLock::new();
    let shorter = re(&ARTICLE, r"(?i)^the\s+").replace(&plain, "").into_owned();
    dedupe(vec![s.trim().to_string(), plain, shorter]).into_iter()
        .filter(|term| !term.is_empty()).collect()
}

fn dedupe(terms: Vec<String>) -> Vec<String> {
    let mut seen = HashSet::new();
    terms.into_iter().filter(|t| seen.insert(t.clone())).collect()
}

pub fn search(config: &Value, query: &str, kind: &str, year: &str, indexer: Option<i64>) -> Result<Value, PErr> {
    let cat = match category(kind) {
        Some(c) if !query.is_empty() && query.chars().count() <= 240 => c,
        _ => return val("Enter a search title of up to 240 characters."),
    };
    let (base, key) = credentials(config)?;
    let indexer_ids = match indexer {
        Some(i) => vec![json!(i)],
        None => config_indexers(config),
    };
    // Some indexers miss exact TMDB titles with a subtitle separator or leading article.
    let variants = search_variants(query);
    let simpler = variants.last().cloned().unwrap_or_else(|| query.to_string());
    let min = min_seeders(config);
    let mut terms = Vec::new();
    static Y: OnceLock<Regex> = OnceLock::new();
    if kind == "movie" && re(&Y, r"^(?:18|19|20|21)\d{2}$").is_match(year) {
        let in_query = Regex::new(&format!(r"\b{}\b", year)).map(|r| r.is_match(query)).unwrap_or(false);
        let dated = format!("{} {}", simpler, year);
        if !in_query && dated.chars().count() <= 240 {
            terms.push(dated);
        }
    }
    terms.extend(variants);
    for term in dedupe(terms) {
        let rows: Vec<Row> = search_releases(&base, &key, &term, Some(cat), &indexer_ids)?.iter().filter(|r| seeded(r, min)).filter_map(result).collect();
        if !rows.is_empty() {
            return Ok(json!({"query": term, "results": attach(rows, &base)}));
        }
    }
    // Indexers can handle a category-restricted query differently. Retry without sending the category, then keep
    // the requested video type using Prowlarr's returned metadata.
    let rows: Vec<Row> = search_releases(&base, &key, &simpler, None, &indexer_ids)?.iter().filter(|r| has_category(r, cat) && seeded(r, min)).filter_map(result).collect();
    Ok(json!({"query": simpler, "results": attach(rows, &base)}))
}

// ---------------------------------------------------------------- episode + complete finders
// Several targeted searches per request, so: at most 2 in flight to Prowlarr, and identical searches are answered
// from a 30-minute cache instead of hitting the indexers again.
const SEARCH_TTL: f64 = 30.0 * 60.0;
type CacheKey = (String, String, String);

fn search_cache() -> &'static Mutex<HashMap<CacheKey, (f64, Arc<Vec<Value>>)>> {
    static C: OnceLock<Mutex<HashMap<CacheKey, (f64, Arc<Vec<Value>>)>>> = OnceLock::new();
    C.get_or_init(|| Mutex::new(HashMap::new()))
}

fn slots() -> &'static (Mutex<usize>, Condvar) {
    static S: OnceLock<(Mutex<usize>, Condvar)> = OnceLock::new();
    S.get_or_init(|| (Mutex::new(2), Condvar::new()))
}

fn cached_search(base: &str, key: &str, term: &str, indexer_ids: &[Value]) -> Result<Arc<Vec<Value>>, PErr> {
    let ck: CacheKey = (base.to_string(), term.to_lowercase(), Value::Array(indexer_ids.to_vec()).to_string());
    let t = now();
    if let Some(hit) = search_cache().lock().unwrap().get(&ck) {
        if t - hit.0 < SEARCH_TTL {
            return Ok(hit.1.clone());
        }
    }
    let (lock, cv) = slots();
    {
        let mut free = lock.lock().unwrap();
        while *free == 0 {
            free = cv.wait(free).unwrap();
        }
        *free -= 1;
    }
    let rows = search_releases(base, key, term, Some(5000), indexer_ids);
    {
        *lock.lock().unwrap() += 1;
        cv.notify_one();
    }
    let rows = Arc::new(rows?);
    let mut c = search_cache().lock().unwrap();
    if c.len() > 500 {
        let mut ages: Vec<(f64, CacheKey)> = c.iter().map(|(k, v)| (v.0, k.clone())).collect();
        ages.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
        for (_, k) in ages.into_iter().take(250) {
            c.remove(&k);
        }
    }
    c.insert(ck, (t, rows.clone()));
    Ok(rows)
}

/// Run several searches (cached, throttled), keep() each parsed release, de-duplicate.
fn gather(config: &Value, terms: Vec<String>, keep: &dyn Fn(&Map<String, Value>, &E::Info) -> Option<Vec<(&'static str, Value)>>) -> Result<(Vec<Value>, Vec<String>), PErr> {
    let (base, key) = credentials(config)?;
    let indexer_ids = config_indexers(config);
    let min = min_seeders(config);
    let mut seen: HashSet<(String, String)> = HashSet::new();
    let mut out: Vec<Row> = Vec::new();
    let mut errors: Vec<PErr> = Vec::new();
    let mut ran: Vec<String> = Vec::new();
    for term in dedupe(terms.into_iter().filter(|t| !t.is_empty() && t.chars().count() <= 240).collect()) {
        let rows = match cached_search(&base, &key, &term, &indexer_ids) {
            Ok(r) => r,
            Err(e @ PErr::Upstream(_)) => {
                errors.push(e);
                continue;
            }
            Err(e) => return Err(e),
        };
        ran.push(term);
        for raw in rows.iter().filter(|r| seeded(r, min)) {
            let mut row = match result(raw) {
                Some(r) => r,
                None => continue,
            };
            let title = row.v["title"].as_str().unwrap_or("").to_string();
            let ident = (title.to_lowercase(), row.v["indexer"].to_string());
            if seen.contains(&ident) {
                continue;
            }
            let info = E::parse(&title);
            let extra = match keep(&row.v, &info) {
                Some(x) => x,
                None => continue,
            };
            seen.insert(ident);
            for (k, v) in extra {
                row.v.insert(k.to_string(), v);
            }
            out.push(row);
        }
    }
    if ran.is_empty() {
        if let Some(e) = errors.into_iter().next() {
            return Err(e);
        }
    }
    let mut out = attach(out, &base);
    out.sort_by(|a, b| E::rank_key(b).cmp(&E::rank_key(a)));
    Ok((out, ran))
}

fn names_of(titles: &[String]) -> Vec<String> {
    dedupe(titles.iter().flat_map(|title| search_variants(title)).collect())
}

fn too_small(row: &Map<String, Value>, floor: i64) -> bool {
    row.get("size").and_then(|v| v.as_i64()).map(|s| s < floor).unwrap_or(false)
}

/// Targeted searches for one episode (or packs covering it); only releases that really are that episode of that
/// show survive.
pub fn episode_search(config: &Value, titles: &[String], season: i64, episode: i64, absolute: Option<i64>, anime: bool, packs: bool) -> Result<Value, PErr> {
    let names = names_of(titles);
    if names.is_empty() {
        return val("Missing show title or episode.");
    }
    let lead = &names[0];
    let mut terms = Vec::new();
    if packs {
        terms.push(format!("{} S{:02}", lead, season));
        terms.push(format!("{} Season {}", lead, season));
        terms.push(format!("{} complete", lead));
    } else {
        terms.push(format!("{} S{:02}E{:02}", lead, season, episode));
        terms.push(format!("{} {}x{:02}", lead, season, episode));
        if let Some(abs) = absolute.filter(|a| anime && *a != 0) {
            for n in names.iter().take(2) {
                terms.push(format!("{} {:02}", n, abs));
            }
        }
        if names.len() > 1 {
            terms.push(format!("{} S{:02}E{:02}", names[1], season, episode));
        }
    }
    let refs: Vec<&str> = names.iter().map(|s| s.as_str()).collect();
    let keep = |row: &Map<String, Value>, info: &E::Info| -> Option<Vec<(&'static str, Value)>> {
        if !E::title_matches(&info.prefix, &refs) {
            return None;
        }
        let hit = E::episode_match(info, season, episode, if anime { absolute } else { None })?;
        if (packs && hit != "pack") || (!packs && hit != "episode") {
            return None;
        }
        if too_small(row, 40 * 1024 * 1024) {
            return None;
        }
        Some(vec![("match", json!(hit))])
    };
    let (rows, ran) = gather(config, terms, &keep)?;
    Ok(json!({"season": season, "episode": episode, "packs": packs, "queries": ran, "results": rows}))
}

/// Find complete-series / per-season packs, grouped by what each release covers.
pub fn complete_search(config: &Value, titles: &[String], total_seasons: i64, year: &str, season: Option<i64>) -> Result<Value, PErr> {
    let names = names_of(titles);
    if names.is_empty() {
        return val("Missing show title.");
    }
    let lead = &names[0];
    let n = std::cmp::max(total_seasons, 0);
    let season = season.filter(|s| *s != 0);
    let mut terms = Vec::new();
    if let Some(s) = season {
        terms.push(format!("{} S{:02}", lead, s));
        terms.push(format!("{} Season {}", lead, s));
    } else {
        terms.push(format!("{} complete", lead));
        if n > 1 {
            terms.push(format!("{} S01-S{:02}", lead, n));
            terms.push(format!("{} Season 1-{}", lead, n));
        }
        if !year.is_empty() {
            terms.push(format!("{} {}", lead, year));
        }
        for s in 1..=std::cmp::min(n, 8) {
            terms.push(format!("{} S{:02}", lead, s));
        }
    }
    let refs: Vec<&str> = names.iter().map(|s| s.as_str()).collect();
    let keep = |row: &Map<String, Value>, info: &E::Info| -> Option<Vec<(&'static str, Value)>> {
        if !E::title_matches(&info.prefix, &refs) {
            return None;
        }
        let cov = E::coverage(info, n)?;
        if let Some(s) = season {
            if cov.0 != format!("s{}", s) && cov.0 != "all" && !cov.0.starts_with('r') {
                return None;
            }
        }
        if too_small(row, 100 * 1024 * 1024) {
            return None;
        }
        Some(vec![("group", json!(cov.0)), ("groupLabel", json!(cov.1)), ("full", json!(cov.2)), ("chip", json!(cov.3))])
    };
    let (rows, ran) = gather(config, terms, &keep)?;
    let mut order: Vec<String> = Vec::new();
    let mut groups: HashMap<String, Value> = HashMap::new();
    for row in rows {
        let k = row["group"].as_str().unwrap_or("").to_string();
        if !groups.contains_key(&k) {
            order.push(k.clone());
            groups.insert(k.clone(), json!({"key": k, "label": row["groupLabel"], "full": row["full"], "results": []}));
        }
        if let Some(a) = groups.get_mut(&k).and_then(|g| g["results"].as_array_mut()) {
            a.push(row);
        }
    }
    fn rank(k: &str) -> (i64, i64) {
        if k == "all" {
            (0, 0)
        } else if let Some(r) = k.strip_prefix('r') {
            (1, r.split('-').next().and_then(|x| x.parse().ok()).unwrap_or(0))
        } else if let Some(s) = k.strip_prefix('s') {
            (2, s.parse().unwrap_or(0))
        } else {
            (3, 0)
        }
    }
    order.sort_by(|a, b| rank(a).cmp(&rank(b)));
    let groups: Vec<Value> = order.iter().filter_map(|k| groups.remove(k)).collect();
    Ok(json!({"seasons": n, "queries": ran, "groups": groups, "moreSeasons": n > 8 && season.is_none()}))
}

// ---------------------------------------------------------------- shows: what is missing, what to search for
fn digits(s: &str, max: usize) -> bool {
    !s.is_empty() && s.len() <= max && s.bytes().all(|b| b.is_ascii_digit())
}

fn tmdb_cached(app: &App, path: &str, ttl: f64) -> Result<Value, PErr> {
    app.cat.tmdb.cached(path, &[], ttl).map_err(|e| {
        PErr::Value(match e {
            crate::tmdb::TmdbError::NoKey => "No TMDB key".to_string(),
            crate::tmdb::TmdbError::Offline => "You're offline".to_string(),
            crate::tmdb::TmdbError::NotFound => "Not found".to_string(),
            crate::tmdb::TmdbError::Other(m) => m,
        })
    })
}

fn find_title(titles: &[Value], tid: &str) -> Option<Value> {
    let has = |t: &Value, k: &str| t.get(k).and_then(|v| v.as_array()).map(|a| a.iter().any(|x| x.as_str() == Some(tid))).unwrap_or(false);
    titles.iter().find(|t| t.get("id").and_then(|v| v.as_str()) == Some(tid) || has(t, "copies") || has(t, "merged")).cloned()
}

fn tmdb_of(t: &Value) -> String {
    match t.get("tmdbId") {
        Some(v) if truthy(Some(v)) => py_str(Some(v)),
        _ => String::new(),
    }
}

/// (title, TMDB show payload, local (season, episode) pairs) for a show. tid is a library id or a catalogue id
/// ("tmdb:show:123"); tmdb is a TMDB tv id fallback. Shows you don't have get a stand-in title with inLibrary false.
fn show_context(app: &App, tid: &str, tmdb: &str) -> Result<(Value, Option<Value>, Vec<(i64, i64)>), PErr> {
    let mut tid = tid.to_string();
    let mut tmdb = tmdb.to_string();
    static R: OnceLock<Regex> = OnceLock::new();
    if let Some(c) = re(&R, r"^tmdb:(?:show|tv):([0-9]{1,9})$").captures(&tid) {
        tmdb = c[1].to_string();
        tid = String::new();
    }
    if !tmdb.is_empty() && !digits(&tmdb, 9) {
        return val("That show isn't on TMDB.");
    }
    let scan = app.lib.scan_shared();
    let empty = vec![];
    let titles = scan.get("titles").and_then(|v| v.as_array()).unwrap_or(&empty);
    let mut t = if tid.is_empty() { None } else { find_title(titles, &tid) };
    if t.is_none() && !tmdb.is_empty() {
        // catalogue show: use the library copy if you have it, else a stand-in
        t = titles.iter().find(|x| x.get("type").and_then(|v| v.as_str()) == Some("show") && tmdb_of(x) == tmdb).cloned();
        if t.is_none() {
            let id: i64 = tmdb.parse().unwrap_or(0);
            let show = tmdb_cached(app, &format!("/tv/{}", id), 6.0 * 3600.0).unwrap_or(Value::Null);
            if !show.is_object() || !truthy(show.get("name")) {
                return val("Couldn't load this show from TMDB. Try again in a moment.");
            }
            let year: String = show.get("first_air_date").and_then(|v| v.as_str()).unwrap_or("").chars().take(4).collect();
            let stand_in = json!({"id": format!("tmdb:show:{}", id), "type": "show", "title": show["name"], "year": year, "tmdbId": id, "episodes": [], "inLibrary": false});
            return Ok((stand_in, Some(show), vec![]));
        }
    }
    let t = match t {
        Some(t) if t.get("type").and_then(|v| v.as_str()) == Some("show") => t,
        _ => return val("Nimbus couldn't find this show. Refresh the page and try again."),
    };
    // a double episode ("episodeEnd") counts for every number it covers, like server.py
    let local: Vec<(i64, i64)> = t.get("episodes").and_then(|v| v.as_array()).map(|a| a.iter().filter_map(|e| match (e.get("season").filter(|v| is_int(v)).and_then(|v| v.as_i64()), e.get("episode").filter(|v| is_int(v)).and_then(|v| v.as_i64())) {
        (Some(s), Some(n)) => Some((s, n, e.get("episodeEnd").and_then(|v| v.as_i64()).unwrap_or(n).max(n))),
        _ => None,
    }).flat_map(|(s, n, end)| (n..=end).map(move |k| (s, k))).collect()).unwrap_or_default();
    let id = tmdb_of(&t);
    if id.is_empty() {
        return Ok((t, None, local));
    }
    let show = tmdb_cached(app, &format!("/tv/{}", id.parse::<i64>().unwrap_or(0)), 6.0 * 3600.0)?;
    Ok((t, Some(show), local))
}

fn missing_for(app: &App, t: &Value, show: Option<&Value>, local: &[(i64, i64)]) -> Value {
    let in_lib = t.get("inLibrary").map(|v| truthy(Some(v))).unwrap_or(true);
    let show = match show.filter(|s| truthy(Some(s))) {
        Some(s) => s,
        None => return json!({"matched": false, "inLibrary": in_lib, "id": t["id"], "missing": [], "newCount": 0, "missingCount": 0}),
    };
    let today = E::today_days();
    let id: i64 = tmdb_of(t).parse().unwrap_or(0);
    let newest = local.iter().map(|x| x.0).max().unwrap_or(0);
    let mut seasons: BTreeMap<i64, Value> = BTreeMap::new();
    for sn in E::needed_seasons(show, local, today) {
        // the newest season changes weekly; older ones barely ever
        if let Ok(v) = tmdb_cached(app, &format!("/tv/{}/season/{}", id, sn), if sn >= newest { 6.0 * 3600.0 } else { 3.0 * 86400.0 }) {
            seasons.insert(sn, v);
        }
    }
    let mut out = E::missing(show, &seasons, local, today, !in_lib);
    let all: Vec<Value> = out.get("missing").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let fresh: Vec<Value> = all.iter().filter(|m| truthy(m.get("new"))).cloned().collect();
    let label = E::span_label(if fresh.is_empty() { &all } else { &fresh });
    if let Some(o) = out.as_object_mut() {
        o.insert("matched".into(), json!(true));
        o.insert("inLibrary".into(), json!(in_lib));
        o.insert("id".into(), t["id"].clone());
        o.insert("label".into(), json!(label));
    }
    out
}

pub fn show_missing(app: &App, tid: &str, tmdb: &str) -> Result<Value, PErr> {
    let (t, show, mut local) = show_context(app, tid, tmdb)?;
    let names = names_of(&search_names(&t, show.as_ref()));
    let have: HashSet<(i64, i64)> = local.iter().cloned().collect();
    let dl: Vec<(i64, i64)> = crate::dlwatch::downloading(app, &names, show.as_ref()).into_iter().filter(|k| !have.contains(k)).collect();
    local.extend(dl.iter().cloned());
    let mut out = missing_for(app, &t, show.as_ref(), &local);
    if let Some(o) = out.as_object_mut() {
        o.insert("downloadingCount".into(), json!(dl.len()));
        o.insert("downloading".into(), json!(dl.iter().map(|(s, e)| json!({"season": s, "episode": e})).collect::<Vec<_>>()));
    }
    Ok(out)
}

fn search_names(t: &Value, show: Option<&Value>) -> Vec<String> {
    let mut names: Vec<String> = Vec::new();
    for v in [show.and_then(|s| s.get("name")), t.get("title")] {
        if let Some(s) = v.and_then(|x| x.as_str()) {
            names.push(s.to_string());
        }
    }
    // Original titles can be indexed in their native script.
    if let Some(orig) = show.and_then(|s| s.get("original_name")).and_then(|v| v.as_str()) {
        if !orig.is_empty() {
            names.push(orig.to_string());
        }
    }
    dedupe(names.into_iter().filter(|n| !n.is_empty()).collect())
}

fn show_find(app: &App, kind: &str, c: &crate::routes::Ctx) -> Result<Value, PErr> {
    let (t, show, local) = show_context(app, &c.q("id"), &c.q("tmdb"))?;
    let cfg = read_json(&app.config);
    let names = search_names(&t, show.as_ref());
    let mut year: String = show.as_ref().and_then(|s| s.get("first_air_date")).and_then(|v| v.as_str()).unwrap_or("").chars().take(4).collect();
    if year.is_empty() && truthy(t.get("year")) {
        year = py_str(t.get("year"));
    }
    if kind == "complete" {
        let season = c.q("season");
        let mut total = show.as_ref().and_then(|s| s.get("number_of_seasons")).and_then(|v| v.as_i64()).unwrap_or(0);
        if total == 0 {
            total = t.get("seasons").and_then(|v| v.as_array()).map(|a| a.len() as i64).unwrap_or(0);
        }
        return complete_search(&cfg, &names, total, &year, if digits(&season, 18) { season.parse().ok() } else { None });
    }
    let (season, episode) = match (c.q("season").trim().parse::<i64>(), c.q("episode").trim().parse::<i64>()) {
        (Ok(s), Ok(e)) => (s, e),
        _ => return val("Pick a season and episode."),
    };
    let info = if show.is_some() { missing_for(app, &t, show.as_ref(), &local) } else { json!({}) };
    let absolute = info.get("missing").and_then(|v| v.as_array()).and_then(|a| a.iter().find(|m| m["season"].as_i64() == Some(season) && m["episode"].as_i64() == Some(episode))).and_then(|m| m["absolute"].as_i64());
    let packs = matches!(c.q("packs").as_str(), "1" | "true");
    episode_search(&cfg, &names, season, episode, absolute, truthy(info.get("anime")), packs)
}

// ---------------------------------------------------------------- HTTP
fn pj(r: Result<Value, PErr>) -> Resp {
    match r {
        Ok(v) => Resp::json(&v, 200),
        Err(e) => e.resp(),
    }
}

fn json_body(c: &crate::routes::Ctx, limit: usize, what: &str) -> Result<Value, Resp> {
    let ctype = c.req.header("content-type").split(';').next().unwrap_or("").trim().to_lowercase();
    if c.req.body.is_empty() || c.req.body.len() > limit || ctype != "application/json" {
        return Err(Resp::error(400, what));
    }
    serde_json::from_slice(&c.req.body).map_err(|e| Resp::error(400, &e.to_string()))
}

fn save(app: &App, cfg: &Value) {
    let _ = write_json(&app.config, cfg);
    app.lib.invalidate();
}

pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    let app = c.app;
    let path = c.path;
    if path != "/api/shows/missing" && !path.starts_with("/api/prowlarr/") {
        return None;
    }
    let allowed = || search_allowed(c);
    let refused = || Some(Resp::error(403, "Prowlarr is available on the computer running Nimbus."));
    if c.get() {
        if path == "/api/shows/missing" {
            // aired episodes you don't have (banner inside the show modal)
            return Some(pj(show_missing(app, &c.q("id"), &c.q("tmdb"))));
        }
        if path == "/api/prowlarr/episode" || path == "/api/prowlarr/complete" {
            if !allowed() {
                return refused();
            }
            return Some(pj(show_find(app, path.rsplit('/').next().unwrap_or(""), c)));
        }
        if matches!(path, "/api/prowlarr/config" | "/api/prowlarr/search" | "/api/prowlarr/indexers") {
            if !allowed() {
                return refused();
            }
            let cfg = read_json(&app.config);
            if path.ends_with("/config") {
                // the address is a server setting: only people who manage it see it. targets = where a result may go
                let here = can_grab_here(c);
                let targets = if here { json!([{"id": "local", "name": crate::BRAND, "here": true}]) } else { json!([]) };
                let url = if c.settings_ok() { cfg.get("prowlarr_url").and_then(|v| v.as_str()).unwrap_or("") } else { "" };
                return Some(Resp::json(&json!({"url": url, "configured": truthy(cfg.get("prowlarr_api_key")), "canSearch": true,
                                               "targets": targets, "canGrab": here, "canAdmin": c.settings_ok(),
                                               "minSeeders": min_seeders(&cfg)}), 200));
            }
            if path.ends_with("/indexers") {
                return Some(pj(indexers(&cfg)));
            }
            let indexer = c.q("indexer");
            static R: OnceLock<Regex> = OnceLock::new();
            if !indexer.is_empty() && !re(&R, r"^[1-9][0-9]{0,9}$").is_match(&indexer) {
                return Some(Resp::error(400, "Select a valid Prowlarr indexer."));
            }
            return Some(pj(search(&cfg, c.q("q").trim(), &c.q("kind"), &c.q("year"), indexer.parse().ok())));
        }
        return None;
    }
    if !c.post() {
        return None;
    }
    if path == "/api/prowlarr/grab" {
        // .torrent via Prowlarr -> default torrent app (host only)
        if !allowed() {
            return refused();
        }
        let body = match json_body(c, 1024, "Expected a JSON grab request.") {
            Ok(b) => b,
            Err(r) => return Some(r),
        };
        let id = match body.get("id").and_then(|v| v.as_str()) {
            Some(id) if body.is_object() && id.chars().count() <= 64 => id,
            _ => return Some(Resp::error(400, "Expected a result id.")),
        };
        let target = body.get("target").cloned().unwrap_or(Value::Null);
        if !(target.is_null() || target == json!("") || target == json!("local")) {
            // a linked device decides (its grants, its VPN guard): linked devices aren't ported to the Rust server yet
            return Some(Resp::error(400, "Unknown device."));
        }
        if !can_grab_here(c) {
            return Some(Resp::error(403, "You can't add downloads to this server. Request the title, or open it on your own device."));
        }
        if !crate::vpnguard::allow_grab(app, body.get("anyway") == Some(&Value::Bool(true))) {
            // it opens on this computer
            return Some(Resp::json(&json!({"error": "Your VPN isn't connected.", "vpn": true}), 409));
        }
        if target == json!("local") {
            if let Some(m) = peek(id).filter(|u| u.starts_with("magnet:")) {
                let _ = open_file(Path::new(&m)); // the magnet opens in this server's torrent app
                return Some(Resp::json(&json!({"opened": true, "kind": "magnet"}), 200));
            }
        }
        return Some(pj(grab(&read_json(&app.config), id, &app.data.join("torrents"))));
    }
    if path == "/api/prowlarr/config" || path == "/api/prowlarr/indexers" || path == "/api/prowlarr/minseeders" {
        // the connection + defaults are server settings
        if !allowed() || !c.settings_ok() {
            return refused();
        }
        let body = match json_body(c, 4096, "Expected a JSON connection configuration.") {
            Ok(b) => b,
            Err(r) => return Some(r),
        };
        if !body.is_object() {
            return Some(Resp::error(400, "Expected a JSON connection configuration."));
        }
        if path.ends_with("/minseeders") {
            let n = match body.get("value") {
                Some(Value::Number(n)) => n.as_f64(),
                Some(Value::String(t)) => t.trim().parse::<f64>().ok(),
                _ => None,
            };
            let n = match n {
                Some(n) if n.is_finite() && n >= 0.0 && n <= 100_000.0 => n.floor() as i64,
                _ => return Some(Resp::error(400, "Enter a whole number of seeders, 0 or more.")),
            };
            let mut cfg = read_json(&app.config);
            if let Some(o) = cfg.as_object_mut() {
                o.insert("prowlarr_min_seeders".into(), json!(n));
            }
            save(app, &cfg);
            return Some(Resp::json(&json!({"minSeeders": n}), 200));
        }
        if path.ends_with("/indexers") {
            let cfg = read_json(&app.config);
            let selected = match indexer_selection(&cfg, body.get("ids")) {
                Ok(s) => s,
                Err(e) => return Some(e.resp()),
            };
            // Re-read after the upstream call so a concurrent settings save isn't lost.
            let mut latest = read_json(&app.config);
            if ["prowlarr_url", "prowlarr_api_key", "prowlarr_indexer_ids"].iter().any(|k| latest.get(*k) != cfg.get(*k)) {
                return Some(Resp::error(409, "Prowlarr settings changed. Reload Settings and try again."));
            }
            latest["prowlarr_indexer_ids"] = json!(selected);
            save(app, &latest);
            return Some(Resp::json(&json!({"selected": selected}), 200));
        }
        let mut cfg = read_json(&app.config);
        if body.get("clear") == Some(&Value::Bool(true)) {
            if let Some(o) = cfg.as_object_mut() {
                for k in ["prowlarr_url", "prowlarr_api_key", "prowlarr_indexer_ids"] {
                    o.shift_remove(k);
                }
            }
            save(app, &cfg);
            return Some(Resp::json(&json!({"url": "", "configured": false}), 200));
        }
        let (base, key) = match connection(&body, &cfg) {
            Ok(x) => x,
            Err(e) => return Some(e.resp()),
        };
        let mut cfg = read_json(&app.config);
        if let Some(o) = cfg.as_object_mut() {
            if o.get("prowlarr_url").and_then(|v| v.as_str()) != Some(base.as_str()) {
                o.shift_remove("prowlarr_indexer_ids");
            }
            o.insert("prowlarr_url".into(), json!(base));
            o.insert("prowlarr_api_key".into(), json!(key));
        }
        save(app, &cfg);
        return Some(Resp::json(&json!({"url": base, "configured": true}), 200));
    }
    None
}

// ---------------------------------------------------------------- for "Complete this series" (sercomp.rs)
/// One release as sercomp.rs plans with it: what the page may see, plus the download link it never sees.
pub struct Rel {
    pub v: Map<String, Value>,
    pub dl: Option<String>,
}

/// Every show-category release for one search term (cached 30 min, at most 2 searches in flight), unfiltered.
pub fn series_rows(config: &Value, term: &str) -> Result<Vec<Rel>, PErr> {
    let (base, key) = credentials(config)?;
    let indexer_ids = config_indexers(config);
    let rows = cached_search(&base, &key, term, &indexer_ids)?;
    let min = min_seeders(config);
    Ok(rows.iter().filter(|r| seeded(r, min)).filter_map(result).map(|r| {
        let dl = r.dl.as_deref().and_then(|d| rebase(d, &base));
        Rel { v: r.v, dl }
    }).collect())
}

/// (title, TMDB show, local (season, episode) pairs, search names) for a show, exactly as the finders use them.
pub fn series_base(app: &App, tid: &str, tmdb: &str) -> Result<(Value, Option<Value>, Vec<(i64, i64)>, Vec<String>), PErr> {
    // (episodes already in qBittorrent stay in the show's missing list: sercomp shows them as "busy" releases)
    let (t, show, local) = show_context(app, tid, tmdb)?;
    let names = search_names(&t, show.as_ref());
    Ok((t, show, local, names))
}

/// TMDB through the shared cache (for season episode lists).
pub fn tmdb_get(app: &App, path: &str, ttl: f64) -> Result<Value, PErr> {
    tmdb_cached(app, path, ttl)
}

/// What a download link turned out to be.
pub enum Grabbed {
    Magnet(String),
    Torrent(Vec<u8>),
}

/// Resolve a release's link (a magnet, or Prowlarr's .torrent link) without opening anything.
pub fn fetch_link(config: &Value, url: &str) -> Result<Grabbed, PErr> {
    if magnet_re().is_match(url) {
        return Ok(Grabbed::Magnet(url.to_string()));
    }
    let (base, key) = credentials(config)?;
    if !same_service(url, &base) {
        return val("That result no longer matches your Prowlarr connection. Search again.");
    }
    let f = match fetch(url, &key, "application/x-bittorrent", 30, TORRENT_MAX) {
        Some(f) => f,
        None => return up("Could not reach Prowlarr or the download timed out."),
    };
    if !(200..300).contains(&f.status) {
        if (300..400).contains(&f.status) && magnet_re().is_match(&f.location) {
            return Ok(Grabbed::Magnet(f.location));
        }
        return Err(PErr::Upstream(format!("Prowlarr couldn't fetch the torrent (HTTP {}).", f.status)));
    }
    if f.body.len() > TORRENT_MAX || !f.body.starts_with(b"d") || !find_sub(&f.body, b"4:info") {
        return up("Prowlarr didn't return a valid .torrent file.");
    }
    Ok(Grabbed::Torrent(f.body))
}

/// Hand one download to this computer's default torrent app (no Web UI configured).
pub fn open_in_app(folder: &Path, g: &Grabbed, name: &str) -> Result<(), PErr> {
    match g {
        Grabbed::Magnet(m) => open_file(Path::new(m)),
        Grabbed::Torrent(data) => {
            let _ = std::fs::create_dir_all(folder);
            let safe: String = name.chars().map(|c| if c.is_ascii_alphanumeric() { c } else { '-' }).take(60).collect();
            let path = folder.join(format!("series-{}-{}.torrent", safe, crate::util::token_urlsafe(6)));
            if std::fs::write(&path, data).is_err() {
                return up("Couldn't save the torrent file.");
            }
            open_file(&path)
        }
    }
}

/// Register a download link for a short-lived grab id (so a page can still use the normal Download button).
pub fn grab_id_for(url: &str) -> String {
    let gid = crate::util::token_urlsafe(12);
    grabs().lock().unwrap().insert(gid.clone(), (url.to_string(), now() + GRAB_TTL));
    gid
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn urls() {
        assert!(web_url("http://localhost:9696").is_some());
        assert!(web_url("https://Prowlarr.Example/prowlarr/").map(|u| u.host == "prowlarr.example" && u.path == "/prowlarr/").unwrap_or(false));
        for bad in ["", "ftp://x", "http://", "http://user@x", "http://u:p@x", "http://x:99999", "http://x:ab", "http://x y", "http:/x", "x", "http://x\\y", "http://[::1"] {
            assert!(web_url(bad).is_none(), "{}", bad);
        }
        let u = web_url("http://[::1]:9696/a?b=1#c").unwrap();
        assert_eq!((u.host.as_str(), u.port, u.path.as_str(), u.query.as_str(), u.fragment.as_str()), ("::1", Some(9696), "/a", "b=1", "c"));
        assert_eq!(u.geturl(), "http://[::1]:9696/a?b=1#c");
    }

    #[test]
    fn rebasing() {
        let base = "http://127.0.0.1:9696";
        assert_eq!(rebase("http://127.0.0.1:9696/1/download?link=a", base).as_deref(), Some("http://127.0.0.1:9696/1/download?link=a"));
        assert_eq!(rebase("http://localhost:9696/12/download?apikey=k&link=a", base).as_deref(), Some("http://127.0.0.1:9696/12/download?apikey=k&link=a"));
        assert_eq!(rebase("http://evil.example/x.torrent", base), None);
        assert_eq!(rebase("http://evil.example/1/download/extra", base), None);
        assert_eq!(rebase("http://nas:9696/prowlarr/7/download?x=1", "https://p.example/prowlarr/").as_deref(), Some("https://p.example/prowlarr/7/download?x=1"));
        assert_eq!(rebase("http://nas:9696/7/download?x=1", "https://p.example/prowlarr"), None);
        assert!(!same_service("http://a:80/x", "http://a/x"));
        assert!(same_service("http://A/x", "http://a/y"));
    }

    #[test]
    fn rows() {
        assert_eq!(min_seeders(&json!({})), 1);
        assert_eq!(min_seeders(&json!({"prowlarr_min_seeders": 0})), 0);
        assert_eq!(min_seeders(&json!({"prowlarr_min_seeders": "5"})), 5);
        assert!(!seeded(&json!({"protocol": "torrent", "seeders": 0}), 1));
        assert!(seeded(&json!({"protocol": "torrent", "seeders": 0}), 0));
        assert!(seeded(&json!({"protocol": "torrent", "seeders": 5}), 5));
        assert!(!seeded(&json!({"protocol": "torrent", "seeders": 4}), 5));
        assert!(seeded(&json!({"protocol": "usenet"}), 5));
        assert!(seeded(&json!({"protocol": "torrent"}), 5));
        let mut r = result(&json!({"title": "A.Film.2020", "indexer": "Idx", "protocol": "torrent", "size": 5, "seeders": -1, "leechers": true, "downloadUrl": "http://x/1/download", "infoUrl": "nope", "commentUrl": "https://c.example/1"})).unwrap();
        assert_eq!(r.v.remove("tags").map(|t| t["pack"].clone()), Some(json!("")));
        assert_eq!(Value::Object(r.v.clone()), json!({"title": "A.Film.2020", "indexer": "Idx", "protocol": "torrent", "size": 5, "seeders": null, "leechers": null, "date": null, "details": "https://c.example/1", "magnet": ""}));
        assert_eq!(r.dl.as_deref(), Some("http://x/1/download"));
        let r = result(&json!({"title": "B", "protocol": "usenet", "downloadUrl": "http://x/1/download"})).unwrap();
        assert_eq!(r.dl, None);
        let r = result(&json!({"title": " B c ", "infoHash": "ABCDEF0123456789ABCDEF0123456789ABCDEF01", "downloadUrl": "http://x/1/download"})).unwrap();
        assert_eq!(r.v["magnet"], json!("magnet:?xt=urn:btih:abcdef0123456789abcdef0123456789abcdef01&dn=B%20c"));
        assert_eq!(r.dl, None);
        let r = result(&json!({"title": "C", "guid": " magnet:?xt=urn:btih:abc&dn=x "})).unwrap();
        assert_eq!(r.v["magnet"], json!("magnet:?xt=urn:btih:abc&dn=x"));
        assert!(result(&json!({"title": "  "})).is_none());
        assert!(result(&json!({"title": 5})).is_none());
        assert!(has_category(&json!({"categories": [{"id": 5040}]}), 5000));
        assert!(!has_category(&json!({"categories": [{"id": 2040}, {"id": "5000"}]}), 5000));
    }

    #[test]
    fn terms() {
        assert_eq!(search_variants("The Queen’s Gambit"), ["The Queen’s Gambit", "The Queens Gambit", "Queens Gambit"]);
        assert_eq!(search_variants("Pokémon: 日本"), ["Pokémon: 日本", "Pokemon 日本"]);
        assert_eq!(search_variants("Thelma"), ["Thelma"]);
        assert_eq!(names_of(&["The Bear".to_string(), "".to_string(), "The Bear".to_string()]), vec!["The Bear".to_string(), "Bear".to_string()]);
        assert_eq!(quote_plus("a b&c/é"), "a+b%26c%2F%C3%A9");
        assert_eq!(search(&json!({}), "x", "book", "", None), Err(PErr::Value("Enter a search title of up to 240 characters.".into())));
        assert_eq!(search(&json!({}), "x", "movie", "", None), Err(PErr::Value("Connect Prowlarr before searching.".into())));
    }
}
