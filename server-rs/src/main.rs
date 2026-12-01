//! Nimbus server, Rust port (experimental). See COMPAT.md for what is ported; ../server (Python) is the real server.
//!
//! Layout mirrors the Python server so both can run on the same folders:
//!   NIMBUS_DATA_DIR (default ./data), NIMBUS_CONFIG (default ./config.json, or <data>/config.json when the data dir
//!   is set), NIMBUS_LIBRARY or --library (default ./library), NIMBUS_STATIC (default ./static), PORT (default 8080).
mod accounts;
mod catalog;
mod http;
mod library;
mod media;
mod tmdb;
mod p2p;
mod qr;
mod security;
mod state;
mod sync;
mod util;

use accounts::{Accounts, Auth, Gate};
use axum::body::Body as AxBody;
use axum::extract::{ConnectInfo, Request, State};
use axum::response::Response;
use http::{Body, Req, Resp};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use tokio::io::{AsyncReadExt, AsyncSeekExt};
use util::*;

const BRAND: &str = "Nimbus";
const APP_VERSION: i64 = 12;
const MAX_BODY: usize = 4_100_000;

pub struct App {
    data: PathBuf,
    config: PathBuf,
    static_dir: PathBuf,
    lib: library::Library,
    accounts: Accounts,
    cat: Arc<catalog::Catalog>,
}

fn env_path(name: &str) -> Option<PathBuf> {
    std::env::var(name).ok().map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).map(|s| expand_home(&s))
}

fn expand_home(s: &str) -> PathBuf {
    if let Some(rest) = s.strip_prefix("~/") {
        if let Ok(h) = std::env::var("HOME") {
            return Path::new(&h).join(rest);
        }
    }
    PathBuf::from(s)
}

fn load_config(path: &Path) -> Value {
    read_json(path)
}

fn mime_for(path: &Path) -> &'static str {
    match path.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default().as_str() {
        "html" | "htm" => "text/html",
        "js" | "mjs" => "application/javascript",
        "css" => "text/css",
        "json" => "application/json",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "webp" => "image/webp",
        "gif" => "image/gif",
        "ico" => "image/vnd.microsoft.icon",
        "woff" => "font/woff",
        "woff2" => "font/woff2",
        "ttf" => "font/ttf",
        "txt" => "text/plain",
        "vtt" => "text/vtt",
        "srt" => "application/x-subrip",
        "mp4" | "m4v" => "video/mp4",
        "webm" => "video/webm",
        "mkv" => "video/x-matroska",
        "mov" => "video/quicktime",
        "avi" => "video/x-msvideo",
        "ts" => "video/mp2t",
        "mpg" | "mpeg" => "video/mpeg",
        "mp3" => "audio/mpeg",
        "wav" => "audio/x-wav",
        "xml" => "application/xml",
        _ => "application/octet-stream",
    }
}

/// The old host-only rule used before accounts exist: this computer itself.
fn p2p_enabled(config: &Path) -> bool {
    if matches!(std::env::var("NIMBUS_P2P").as_deref(), Ok("0") | Ok("off") | Ok("false")) {
        return false;
    }
    load_config(config)["remote"]["p2p"] != json!(false)
}

fn legacy_local(req: &Req) -> bool {
    Accounts::is_loopback(req)
}

fn body_json(req: &Req, limit: usize) -> Result<Value, String> {
    if req.body.len() > limit {
        return Err("Too big".into());
    }
    if req.body.is_empty() {
        return Ok(json!({}));
    }
    serde_json::from_slice(&req.body).map_err(|e| e.to_string())
}

fn route(app: &App, req: &Req, a: &Auth) -> Result<Resp, String> {
    let path = req.path.as_str();
    let m = if req.method == "HEAD" { "GET" } else { req.method.as_str() };
    let can_manage = app.accounts.can_manage(a, legacy_local(req));
    let owner = app.accounts.profile_owner(a);
    let p = qs_first(&req.query, "p");

    if m == "GET" {
        if path == "/api/ping" {
            return Ok(Resp::json(&json!({"id": app.accounts.server_info()["id"]}), 200));
        }
        if path == "/api/status" {
            let cfg = load_config(&app.config);
            let key = cfg.get("tmdb_api_key").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
            let mut out = json!({"online": true, "tmdb": !key.is_empty(), "ffmpeg": false, "fanart": false, "version": APP_VERSION,
                                 "imgProxy": false, "server": "rust"});
            if can_manage {
                out["dataDir"] = json!(app.data.to_string_lossy());
                out["configPath"] = json!(app.config.to_string_lossy());
            }
            return Ok(Resp::json(&out, 200));
        }
        if path == "/api/profiles" {
            let profiles: Vec<Value> = state::load_profiles(&app.data).into_iter().filter(|p| owner.is_none() || p.get("owner").and_then(|v| v.as_str()) == owner.as_deref()).collect();
            return Ok(Resp::json(&json!({ "profiles": profiles }), 200));
        }
        if path == "/api/state" {
            return Ok(Resp::json(&state::get_state(&app.data, &p), 200));
        }
        if path == "/api/lists" {
            return Ok(Resp::json(&json!({"lists": state::get_state(&app.data, &p)["lists"]}), 200));
        }
        if path == "/api/p2p/status" {
            if !can_manage {
                return Ok(Resp::error(403, "Only the owner can see this."));
            }
            return Ok(Resp::json(&p2p::status(p2p_enabled(&app.config)), 200));
        }
        if path == "/api/sync" {
            // other devices: what changed since my cursor?
            let lim = qs_first(&req.query, "limit");
            let lim: i64 = if lim.is_empty() { 0 } else { lim.trim().parse().map_err(|_| "limit must be a number".to_string())? };
            return Ok(Resp::json(&sync::sync_pull(&app.data, &p, &qs_first(&req.query, "since"), lim)?, 200));
        }
        if path == "/api/library" {
            let mut lib = app.lib.scan();
            lib["artPending"] = json!(0);
            lib["ratingPending"] = json!(0);
            lib["canManage"] = json!(can_manage);
            lib["version"] = json!(APP_VERSION);
            lib["online"] = json!(true);
            if !can_manage {
                // visitors get folder names, never paths on this computer
                let slim: Vec<Value> = lib["folders"].as_array().cloned().unwrap_or_default().iter()
                    .map(|f| json!({"id": f["id"], "name": f["name"], "status": f["status"], "main": f["main"], "remote": f["remote"]})).collect();
                lib["folders"] = json!(slim);
            } else {
                lib["reviewCount"] = json!(0);
                lib["reviewFiles"] = json!(0);
            }
            return Ok(Resp::json(&lib, 200));
        }
        if path == "/api/library/sizes" {
            // per-title / per-episode file sizes for Library -> Select
            if !can_manage {
                return Ok(Resp::error(403, "Only the host can do that"));
            }
            let lib = app.lib.scan();
            let mut out = serde_json::Map::new();
            let size = |rel: Option<&str>| rel.and_then(|r| app.lib.resolve(r)).and_then(|f| f.metadata().ok()).map(|m| m.len()).unwrap_or(0);
            for t in lib["titles"].as_array().cloned().unwrap_or_default() {
                if !truthy(t.get("available")) {
                    continue;
                }
                let id = match t["id"].as_str() {
                    Some(i) => i.to_string(),
                    None => continue,
                };
                if t["type"] == "show" {
                    let mut per = serde_json::Map::new();
                    let mut total = 0u64;
                    for e in t["episodes"].as_array().cloned().unwrap_or_default() {
                        if let Some(vp) = e["videoPath"].as_str() {
                            let n = size(Some(vp));
                            total += n;
                            per.insert(vp.to_string(), json!(n));
                        }
                    }
                    out.insert(id, json!({"bytes": total, "files": per, "remote": false}));
                } else {
                    out.insert(id, json!({"bytes": size(t["videoPath"].as_str()), "files": null, "remote": false}));
                }
            }
            return Ok(Resp::json(&json!({ "titles": out }), 200));
        }
        if path == "/api/browse" {
            // folder picker for server settings: this computer before accounts exist, then owner / co-owner only
            let settings_ok = if a.active { accounts::rank(a.user.as_ref()) >= 2 } else { legacy_local(req) };
            if !settings_ok {
                return Ok(Resp::error(403, &format!("Only on the computer running {}", BRAND)));
            }
            let home = std::env::var("HOME").unwrap_or_else(|_| "/".into());
            let want = qs_first(&req.query, "path");
            let cur = if want.trim().is_empty() { PathBuf::from(&home) } else { expand_home(want.trim()) };
            let mut dirs: Vec<Value> = vec![];
            if let Ok(rd) = std::fs::read_dir(&cur) {
                let mut names: Vec<PathBuf> = rd.flatten().map(|e| e.path()).filter(|p| p.is_dir()).collect();
                names.sort();
                for d in names {
                    let n = d.file_name().map(|x| x.to_string_lossy().into_owned()).unwrap_or_default();
                    if !n.starts_with('.') {
                        dirs.push(json!({"name": n, "path": d.to_string_lossy()}));
                    }
                }
            }
            return Ok(Resp::json(&json!({"path": cur.to_string_lossy(), "parent": cur.parent().map(|p| p.to_string_lossy().into_owned()),
                                         "dirs": dirs, "shortcuts": [{"name": "Home", "path": home, "icon": "home"}]}), 200));
        }
        if path == "/api/prowlarr/config" {
            if !app.accounts.can_use_prowlarr(a, req, legacy_local(req)) {
                return Ok(Resp::error(403, "Prowlarr is available on the computer running Nimbus."));
            }
            let cfg = load_config(&app.config);
            return Ok(Resp::json(&json!({"url": cfg.get("prowlarr_url").and_then(|v| v.as_str()).unwrap_or(""), "configured": truthy(cfg.get("prowlarr_api_key"))}), 200));
        }
        if path == "/api/thumb" {
            let w = qs_first(&req.query, "w");
            let width = if !w.is_empty() && w.chars().all(|c| c.is_ascii_digit()) { w.parse().unwrap_or(640) } else { 640 };
            return Ok(match app.lib.make_thumb(&qs_first(&req.query, "v"), width) {
                Some(f) => Resp::file(f, true),
                None => Resp::error(404, "No thumbnail"),
            });
        }
        if path == "/api/subs/list" {
            // subtitle files kept next to a video (the native player's fresh copy)
            return Ok(Resp::json(&json!({"subtitles": app.lib.subtitles_list(&qs_first(&req.query, "video"))}), 200));
        }
        if path == "/api/subtrack" {
            let v = qs_first(&req.query, "v");
            let i = qs_first(&req.query, "i");
            let idx: i64 = if i.is_empty() { 0 } else { i.trim().parse().map_err(|_| "Unknown video".to_string())? };
            return Ok(match app.lib.extract_sub(&v, idx) {
                Ok(f) => {
                    let raw = std::fs::read(&f).map_err(|e| e.to_string())?;
                    match app.lib.sub_scale(&format!("embedded/{}#{}", v, idx)) {
                        Some(sc) => Resp::bytes(media::scale_text(&String::from_utf8_lossy(&raw), sc).into_bytes(), "text/vtt; charset=utf-8"),
                        None => Resp::bytes(raw, "text/vtt; charset=utf-8"),
                    }
                }
                Err(e) => Resp::error(404, &e),
            });
        }
        if let Some(rel) = path.strip_prefix("/media/") {
            return Ok(match app.lib.resolve(rel) {
                Some(f) if f.is_file() => {
                    let cache = library::is_video_ext(&f);
                    Resp::file(f, cache)
                }
                _ => Resp::error(404, "Not found"),
            });
        }
        if let Some(rel) = path.strip_prefix("/subs/") {
            return Ok(match app.lib.resolve(rel) {
                Some(f) if f.is_file() => {
                    let raw = std::fs::read(&f).map_err(|e| e.to_string())?;
                    let mut text = String::from_utf8_lossy(&raw).into_owned();
                    if let Some(sc) = app.lib.sub_scale(rel.trim_start_matches('/')) {
                        text = media::scale_text(&text, sc);   // frame-rate fix from auto-sync (the offset is applied by the player)
                    }
                    if f.extension().map(|e| e.to_string_lossy().to_lowercase()) == Some("srt".to_string()) {
                        text = library::srt_to_vtt(&text);
                    }
                    Resp::bytes(text.into_bytes(), "text/vtt; charset=utf-8")
                }
                _ => Resp::error(404, "Not found"),
            });
        }
        if let Some(r) = catalog::route(&app.cat, req, &|| app.lib.scan(), can_manage && legacy_local(req)) {
            return Ok(r);
        }
        if path.starts_with("/api/") {
            return Ok(Resp::error(404, "Unknown endpoint - not ported to the Rust server yet (see server-rs/COMPAT.md)"));
        }
        // static files (single-page app: unknown paths -> index.html)
        let index = app.static_dir.join("index.html");
        let mut f = index.clone();
        if path != "/" && !path.split('/').any(|c| c == "..") {
            let cand = app.static_dir.join(path.trim_start_matches('/'));
            if let (Ok(real), Ok(base)) = (cand.canonicalize(), app.static_dir.canonicalize()) {
                if real.starts_with(&base) && real.is_file() {
                    f = real;
                }
            }
        }
        if !f.is_file() {
            return Ok(Resp::error(404, "The web app's files are missing. Set NIMBUS_STATIC to the server/static folder."));
        }
        return Ok(Resp::file(f, false));
    }

    if m == "POST" {
        if path == "/api/profiles" {
            let body = body_json(req, 10_000)?;
            if body.get("action").and_then(|v| v.as_str()) == Some("delete") && owner.is_none() && !can_manage {
                return Ok(Resp::error(403, &format!("Profiles can only be deleted on the computer running {}", BRAND)));
            }
            return Ok(Resp::json(&state::profile_action(&app.data, &body, owner.as_deref())?, 200));
        }
        if path == "/api/state" {
            return Ok(Resp::json(&state::patch_state(&app.data, &p, &body_json(req, 2_000_000)?)?, 200));
        }
        if path == "/api/lists" {
            return Ok(Resp::json(&state::list_action(&app.data, &p, &body_json(req, 100_000)?)?, 200));
        }
        if path == "/api/p2p/settings" {
            // {enabled?, relays?}: saved to config.json; takes effect the next time the server starts
            if !can_manage || req.header("x-nimbus-via") == "p2p" {
                return Ok(Resp::error(403, "Only the owner can change this, on the server's own network."));
            }
            let body = body_json(req, 10_000)?;
            let mut cfg = load_config(&app.config);
            if !cfg.is_object() {
                cfg = json!({});
            }
            if !cfg["remote"].is_object() {
                cfg["remote"] = json!({});
            }
            if let Some(b) = body.get("enabled").and_then(|v| v.as_bool()) {
                cfg["remote"]["p2p"] = json!(b);
            }
            if let Some(Value::Array(a)) = body.get("relays") {
                let mut out: Vec<String> = vec![];
                for r in a.iter().take(8) {
                    let r = r.as_str().unwrap_or("").trim().to_string();
                    if !(r.starts_with("https://") || r.starts_with("http://")) || r.len() > 200 {
                        return Err("Relay addresses look like https://relay.example.com".into());
                    }
                    out.push(r);
                }
                cfg["remote"]["p2pRelays"] = json!(out);
            }
            write_json(&app.config, &cfg).map_err(|e| e.to_string())?;
            let mut out = p2p::status(p2p_enabled(&app.config));
            out["restartNeeded"] = json!(true);
            return Ok(Resp::json(&out, 200));
        }
        if path == "/api/sync" {
            // other devices: here is what I changed (maybe offline)
            if req.body.len() > 4_000_000 {
                return Err("Too big".into());
            }
            return Ok(Resp::json(&sync::sync_push(&app.data, &p, &body_json(req, 4_000_000)?)?, 200));
        }
        if !can_manage {
            return Ok(Resp::error(403, &format!("Adding and editing titles only works on the computer running {}", BRAND)));
        }
        return Ok(Resp::error(404, "Unknown endpoint - not ported to the Rust server yet (see server-rs/COMPAT.md)"));
    }
    Ok(Resp::error(404, "Unknown endpoint"))
}

fn handle_sync(app: &App, req: &Req) -> Resp {
    let a = match app.accounts.gate(req) {
        Gate::Done(r) => return r,
        Gate::Pass(a) => a,
    };
    match route(app, req, &a) {
        Ok(r) => r,
        Err(e) => Resp::error(400, &e),
    }
}

fn parse_range(header: &str, size: u64) -> Result<Option<(u64, u64)>, ()> {
    let h = header.trim();
    let spec = match h.strip_prefix("bytes=") {
        Some(s) => s,
        None => return Ok(None),
    };
    let spec = spec.split(',').next().unwrap_or("");
    let (a, b) = match spec.find('-') {
        Some(i) => (&spec[..i], &spec[i + 1..]),
        None => return Ok(None),
    };
    if (!a.is_empty() && !a.bytes().all(|c| c.is_ascii_digit())) || (!b.is_empty() && !b.bytes().all(|c| c.is_ascii_digit())) {
        return Ok(None);
    }
    let start: u64;
    let mut end = size.saturating_sub(1);
    if a.is_empty() && !b.is_empty() {
        let n: u64 = b.parse().map_err(|_| ())?;
        start = size.saturating_sub(n);
    } else {
        start = if a.is_empty() { 0 } else { a.parse().map_err(|_| ())? };
        if !b.is_empty() {
            end = std::cmp::min(b.parse::<u64>().map_err(|_| ())?, size.saturating_sub(1));
        }
    }
    if start > end || start >= size {
        return Err(());
    }
    Ok(Some((start, end)))
}

async fn send_file(path: PathBuf, cache: bool, range: Option<String>, head: bool, extra: Vec<(String, String)>) -> Response {
    let mut file = match tokio::fs::File::open(&path).await {
        Ok(f) => f,
        Err(_) => return plain_error(404, "Not found", head),
    };
    let size = file.metadata().await.map(|m| m.len()).unwrap_or(0);
    let mut status = 200u16;
    let (mut start, mut end) = (0u64, size.saturating_sub(1));
    if let Some(r) = range {
        match parse_range(&r, size) {
            Ok(Some((s, e))) => {
                start = s;
                end = e;
                status = 206;
            }
            Ok(None) => {}
            Err(()) => {
                return Response::builder().status(416).header("Content-Range", format!("bytes */{}", size)).header("Content-Length", "0").body(AxBody::empty()).unwrap_or_default();
            }
        }
    }
    let length = if size == 0 { 0 } else { end - start + 1 };
    let mut b = Response::builder()
        .status(status)
        .header("Content-Type", mime_for(&path))
        .header("Accept-Ranges", "bytes")
        .header("Content-Length", length.to_string())
        .header("Cache-Control", if cache { "max-age=3600" } else { "no-cache" });
    if status == 206 {
        b = b.header("Content-Range", format!("bytes {}-{}/{}", start, end, size));
    }
    for (k, v) in extra {
        b = b.header(k, v);
    }
    if head || length == 0 {
        return b.body(AxBody::empty()).unwrap_or_default();
    }
    if start > 0 && file.seek(std::io::SeekFrom::Start(start)).await.is_err() {
        return plain_error(500, "Couldn't read that file", head);
    }
    let stream = tokio_util::io::ReaderStream::with_capacity(file.take(length), 256 * 1024);
    b.body(AxBody::from_stream(stream)).unwrap_or_default()
}

fn plain(status: u16, headers: Vec<(String, String)>, data: Vec<u8>, head: bool) -> Response {
    let mut b = Response::builder().status(status).header("Content-Length", data.len().to_string());
    for (k, v) in headers {
        b = b.header(k, v);
    }
    b.body(if head { AxBody::empty() } else { AxBody::from(data) }).unwrap_or_default()
}

fn plain_error(status: u16, msg: &str, head: bool) -> Response {
    let r = Resp::error(status, msg);
    match r.body {
        Body::Bytes(d) => plain(r.status, r.headers, d, head),
        Body::File { .. } => plain(500, vec![], vec![], head),
    }
}

async fn handler(State(app): State<Arc<App>>, ConnectInfo(addr): ConnectInfo<SocketAddr>, request: Request) -> Response {
    serve_request(app, Some(addr), request).await
}

/// Requests that arrived over iroh (p2p.rs pipes them to an internal loopback listener). They count as coming from
/// the internet: never "this computer", always behind the sign-in gate.
async fn handler_p2p(State(app): State<Arc<App>>, request: Request) -> Response {
    serve_request(app, None, request).await
}

const P2P_PEER: &str = "192.0.2.1"; // TEST-NET-1: a public-looking address no real device has

async fn serve_request(app: Arc<App>, addr: Option<SocketAddr>, request: Request) -> Response {
    let (parts, body) = request.into_parts();
    let method = parts.method.as_str().to_uppercase();
    let head = method == "HEAD";
    let mut headers: HashMap<String, String> = HashMap::new();
    for (k, v) in parts.headers.iter() {
        if let Ok(s) = v.to_str() {
            headers.entry(k.as_str().to_lowercase()).or_insert_with(|| s.to_string());
        }
    }
    headers.remove("x-nimbus-via");
    let peer = match addr.map(|a| a.ip()) {
        Some(std::net::IpAddr::V6(v6)) => match v6.to_ipv4_mapped() {
            Some(v4) => v4.to_string(),
            None => v6.to_string(),
        },
        Some(std::net::IpAddr::V4(v4)) => v4.to_string(),
        None => {
            headers.insert("x-nimbus-via".into(), "p2p".into());
            P2P_PEER.to_string()
        }
    };
    let bytes = match axum::body::to_bytes(body, MAX_BODY).await {
        Ok(b) => b.to_vec(),
        Err(_) => return plain_error(400, "Request too large.", head),
    };
    let range = headers.get("range").cloned();
    let req = Req {
        method,
        path: percent_decode(parts.uri.path(), false),
        query: parts.uri.query().unwrap_or("").to_string(),
        headers,
        peer,
        body: bytes,
    };
    let app2 = app.clone();
    let resp = match tokio::task::spawn_blocking(move || handle_sync(&app2, &req)).await {
        Ok(r) => r,
        Err(_) => Resp::error(500, "Something went wrong on the server."),
    };
    match resp.body {
        Body::File { path, cache } => send_file(path, cache, range, head, resp.headers).await,
        Body::Bytes(data) => plain(resp.status, resp.headers, data, head),
    }
}

#[tokio::main]
async fn main() {
    let args: Vec<String> = std::env::args().collect();
    let cwd = std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."));
    let (data, mut config) = match env_path("NIMBUS_DATA_DIR") {
        Some(d) => (d.clone(), d.join("config.json")),
        None => (cwd.join("data"), cwd.join("config.json")),
    };
    if let Some(c) = env_path("NIMBUS_CONFIG") {
        config = c;
    }
    let lib_arg = args.iter().position(|a| a == "--library").and_then(|i| args.get(i + 1)).map(|s| expand_home(s));
    let lib = lib_arg
        .or_else(|| env_path("NIMBUS_LIBRARY"))
        .or_else(|| load_config(&config).get("library_path").and_then(|v| v.as_str()).filter(|s| !s.is_empty()).map(expand_home))
        .unwrap_or_else(|| cwd.join("library"));
    let static_dir = env_path("NIMBUS_STATIC").unwrap_or_else(|| {
        let here = cwd.join("static");
        if here.is_dir() {
            here
        } else {
            cwd.join("../server/static")
        }
    });
    let port: u16 = std::env::var("PORT").ok().and_then(|p| p.parse().ok()).unwrap_or(8080);
    let host = if args.iter().any(|a| a == "--lan") || std::env::var("NIMBUS_LAN").is_ok() { "0.0.0.0" } else { "127.0.0.1" };
    let _ = std::fs::create_dir_all(&data);

    security::init(&data, BRAND);
    let app = Arc::new(App { cat: catalog::Catalog::new(data.clone(), config.clone()), accounts: Accounts::new(&data, BRAND, APP_VERSION, port), lib: library::Library::new(lib.clone(), data.clone(), config.clone()), data: data.clone(), config: config.clone(), static_dir: static_dir.clone() });
    println!("{} (Rust port, experimental) on http://{}:{}", BRAND, host, port);
    println!("  data:    {}", data.display());
    println!("  library: {}", lib.display());
    println!("  static:  {}", static_dir.display());

    // zero-setup remote access (iroh): on by default once an owner account exists; "remote": {"p2p": false} in
    // config.json or NIMBUS_P2P=0 turns it off, "p2pRelays": ["https://…"] uses your own relay servers.
    if p2p_enabled(&config) {
        let app2 = app.clone();
        let data2 = data.clone();
        let cfg = load_config(&config);
        let relays: Vec<String> = cfg["remote"]["p2pRelays"].as_array().map(|a| a.iter().filter_map(|x| x.as_str().map(|s| s.to_string())).collect()).unwrap_or_default();
        tokio::spawn(async move {
            let internal = match tokio::net::TcpListener::bind(("127.0.0.1", 0)).await {
                Ok(l) => l,
                Err(_) => return,
            };
            let internal_port = internal.local_addr().map(|a| a.port()).unwrap_or(0);
            let router = axum::Router::new().fallback(handler_p2p).with_state(app2.clone());
            tokio::spawn(async move {
                let _ = axum::serve(internal, router.into_make_service()).await;
            });
            let app3 = app2.clone();
            let allowed: Arc<dyn Fn() -> bool + Send + Sync> = Arc::new(move || app3.accounts.is_setup());
            loop {
                if app2.accounts.is_setup() {
                    match p2p::start(&data2, relays.clone(), internal_port, allowed.clone()).await {
                        Ok(id) => {
                            println!("  direct connections (iroh): server id {}", id);
                            break;
                        }
                        Err(e) => eprintln!("  direct connections (iroh) not available: {}", e),
                    }
                    tokio::time::sleep(std::time::Duration::from_secs(55)).await;
                }
                tokio::time::sleep(std::time::Duration::from_secs(5)).await;
            }
        });
    }

    let router = axum::Router::new().fallback(handler).with_state(app);
    let listener = match tokio::net::TcpListener::bind((host, port)).await {
        Ok(l) => l,
        Err(e) => {
            eprintln!("Couldn't listen on {}:{} - {}", host, port, e);
            std::process::exit(1);
        }
    };
    if let Err(e) = axum::serve(listener, router.into_make_service_with_connect_info::<SocketAddr>()).await {
        eprintln!("Server stopped: {}", e);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ranges() {
        assert_eq!(parse_range("bytes=0-99", 1000), Ok(Some((0, 99))));
        assert_eq!(parse_range("bytes=500-", 1000), Ok(Some((500, 999))));
        assert_eq!(parse_range("bytes=-100", 1000), Ok(Some((900, 999))));
        assert_eq!(parse_range("bytes=0-5000", 1000), Ok(Some((0, 999))));
        assert_eq!(parse_range("bytes=1000-", 1000), Err(()));
        assert_eq!(parse_range("items=0-1", 1000), Ok(None));
    }
}
