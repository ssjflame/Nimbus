//! Nimbus server (Rust), the default core of every Nimbus app. COMPAT.md tracks parity with the older Python server in
//! ../server, which stays as a fallback and as the oracle the compat suites diff against. ARCHITECTURE.md (repo root)
//! explains how the modules fit together; each module starts with a `//!` line saying what it does.
//!
//! Layout mirrors the Python server so both can run on the same folders:
//!   NIMBUS_DATA_DIR (default ./data), NIMBUS_CONFIG (default ./config.json, or <data>/config.json when the data dir
//!   is set), NIMBUS_LIBRARY or --library (default ./library), NIMBUS_STATIC (default ./static), PORT (default 8080).
mod accounts;
mod livetv;
mod cast;
mod previews;
mod activity;
mod admin;
mod avatars;
mod backup;
mod bars;
mod bestcopy;
mod browse;
mod catalog;
mod encode;
mod dlwatch;
mod epget;
mod episodes;
mod features;
mod guard;
mod handoff;
mod comments;
mod keyshare;
mod http;
mod legacystream;
mod libmeta;
mod limits;
mod libdelete;
mod library;
mod linked;
#[allow(dead_code)]
mod linkpake;
mod markers;
mod memtune;
mod migrate;
mod netmon;
mod media;
mod quietio;
mod reltags;
mod tmdb;
mod p2p;
mod paircode;
mod parental;
mod party;
mod playinfo;
mod portmap;
mod presence;
mod prowlarr;
mod qr;
mod remote;
mod reqlog;
mod routes;
mod security;
mod seasonmap;
mod selfcheck;
mod sercomp;
mod sercomp_plan;
mod state;
mod storage;
mod subs;
mod subsync;
mod sync;
mod titlerequests;
mod tidy;
mod titles;
mod transcode;
mod unported;
mod util;
mod warm;
mod vpnguard;
mod webcache;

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
use util::*;

pub const BRAND: &str = "Nimbus";
const APP_VERSION: i64 = 12;

/// The release this server shipped in ("0.2.4"); "dev" for a checkout. NIMBUS_RELEASE, else static/release.txt
/// (written by the release workflows) - the same rule as server.py's release_name().
fn release_name(static_dir: &std::path::Path) -> String {
    let mut v = std::env::var("NIMBUS_RELEASE").unwrap_or_default().trim().to_string();
    if v.is_empty() {
        v = std::fs::read_to_string(static_dir.join("release.txt")).unwrap_or_default().trim().to_string();
    }
    let v: String = v.chars().take(24).collect();
    if !v.is_empty() && v.chars().all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-' || c == '+') { v } else { "dev".to_string() }
}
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

static RUN_FILE: std::sync::Mutex<Option<PathBuf>> = std::sync::Mutex::new(None);

fn write_run_file(data: &Path, port: u16) {
    let f = data.join("run.json");
    let started = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let v = json!({"pid": std::process::id(), "port": port, "version": APP_VERSION, "started": started,
                   "build": env!("NIMBUS_BUILD_ID"), "core": "rust"});
    if util::write_json(&f, &v).is_ok() {
        *RUN_FILE.lock().unwrap_or_else(|e| e.into_inner()) = Some(f);
    }
}

/// Remove data/run.json if it is still ours (another server may have taken over since).
fn clear_run_file() {
    if let Some(f) = RUN_FILE.lock().unwrap_or_else(|e| e.into_inner()).take() {
        let ours = std::fs::read(&f).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok())
            .and_then(|v| v.get("pid").and_then(|p| p.as_u64())) == Some(std::process::id() as u64);
        if ours {
            let _ = std::fs::remove_file(&f);
        }
    }
}

/// register_drive in server.py: the Google Drive mount becomes the "gdrive" library folder (keeping its saved name,
/// kind and rename switch).
fn register_drive(config: &Path, path: &str) {
    let fp = expand_home(path);
    let mut cfg = load_config(config);
    if !cfg.is_object() {
        cfg = json!({});
    }
    let folders: Vec<Value> = cfg.get("library_folders").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let old = folders.iter().find(|x| x.get("id").and_then(|v| v.as_str()) == Some("gdrive")).cloned().unwrap_or(json!({}));
    let mut keep: Vec<Value> = folders.into_iter().filter(|x| x.get("id").and_then(|v| v.as_str()) != Some("gdrive")).collect();
    keep.push(json!({"id": "gdrive", "path": fp.to_string_lossy(), "name": old.get("name").and_then(|v| v.as_str()).filter(|s| !s.is_empty()).unwrap_or("Google Drive"),
                     "kind": old.get("kind").cloned().unwrap_or(json!("auto")), "rename": old.get("rename").cloned().unwrap_or(json!(true)), "remote": true}));
    cfg["library_folders"] = Value::Array(keep);
    let _ = util::write_json(config, &cfg);
}

fn load_config(path: &Path) -> Value {
    read_json(path)
}

pub(crate) fn mime_for(path: &Path) -> &'static str {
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
    if util::readonly() {
        return false;
    }
    if matches!(std::env::var("NIMBUS_P2P").as_deref(), Ok("0") | Ok("off") | Ok("false")) {
        return false;
    }
    load_config(config)["remote"]["p2p"] != json!(false)
}

/// The answer for an /api/ route the Rust core doesn't have yet. The web app sees "unported": true and tells the
/// user to switch back to the Python core in Settings -> Advanced.
fn unported_resp() -> Resp {
    Resp::json(&json!({"error": "Not available on the Rust core yet - switch back to Python in Settings -> Advanced.", "unported": true}), 404)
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
    let can_manage = app.accounts.can_manage(a, req, legacy_local(req));
    let owner = app.accounts.profile_owner(a);
    let p = qs_first(&req.query, "p");
    let _ = (&owner, &p);

    // every module's endpoints (routes.rs): new endpoints go there, not here
    if let Some(r) = routes::dispatch(&routes::Ctx::new(app, req, a)) {
        return Ok(r);
    }

    if m == "GET" {
        if path == "/api/ping" {
            return Ok(Resp::json(&json!({"id": app.accounts.server_info()["id"]}), 200));
        }
        if path == "/api/status" {
            let cfg = load_config(&app.config);
            let key = cfg.get("tmdb_api_key").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
            let fanart = admin::fanart_status(&cfg)["fanart"].as_bool().unwrap_or(false);
            // pictures through the local cache: on for this computer / LAN / tailnet, off for public Funnel visitors
            let img_proxy = cfg.get("img_cache") != Some(&Value::Bool(false)) && !req.has_header("tailscale-funnel-request");
            let mut out = json!({"online": netmon::online(), "tmdb": !key.is_empty(), "ffmpeg": app.lib.has_ffmpeg(), "fanart": fanart, "version": APP_VERSION,
                                 "imgProxy": img_proxy, "server": "rust", "release": release_name(&app.static_dir),
                                 "build": env!("NIMBUS_BUILD_ID")});
            if can_manage {
                out["dataDir"] = json!(app.data.to_string_lossy());
                out["configPath"] = json!(app.config.to_string_lossy());
            }
            return Ok(Resp::json(&out, 200));
        }
        if path == "/api/prowlarr/config" {
            if !app.accounts.can_use_prowlarr(a, req, legacy_local(req)) {
                return Ok(Resp::error(403, "Prowlarr is available on the computer running Nimbus."));
            }
            let cfg = load_config(&app.config);
            return Ok(Resp::json(&json!({"url": cfg.get("prowlarr_url").and_then(|v| v.as_str()).unwrap_or(""), "configured": truthy(cfg.get("prowlarr_api_key"))}), 200));
        }
        if path.starts_with("/api/") {
            // a Python route with no Rust answer yet -> "unported" (the web app offers the Python core); anything else
            // is unknown on both servers and answers exactly as server.py does
            if unported::level_for("GET", path).is_some() {
                return Ok(unported_resp());
            }
            return Ok(Resp::error(404, &format!("Unknown endpoint - restart {} after updating server.py", BRAND)));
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
        if let Some(r) = webcache::serve(req, &f, &app.static_dir, f == index || (f.ends_with("index.html") && f.parent() == app.static_dir.canonicalize().ok().as_deref())) {   // ETag / versioned scripts (webcache.rs)
            return Ok(r);
        }
        return Ok(Resp::file(f, false));
    }

    if m == "POST" {
        if !can_manage {
            return Ok(Resp::error(403, &format!("Adding and editing titles only works on the computer running {}", BRAND)));
        }
        if unported::level_for("POST", path).is_some() {
            return Ok(unported_resp());
        }
        return Ok(Resp::error(404, "Unknown endpoint"));
    }
    Ok(Resp::error(404, "Unknown endpoint"))
}

fn handle_sync(app: &App, req: &Req) -> Resp {
    // linked devices (linked.rs): a peer's signed request or a link handshake comes before everything else
    let pre = linked::pre(app, req);
    if let linked::Pre::Done(r) = pre {
        return r;
    }
    let peer_req = matches!(pre, linked::Pre::Peer);
    // profile PINs and device limits (limits.rs) come next; they may fill in X-Nimbus-Profile on a limited device
    let filled = if peer_req {
        None
    } else {
        match limits::pre(&app.accounts, req) {
            limits::Pre::Done(r) => return r,
            limits::Pre::Pass(r) => r,
        }
    };
    let req = filled.as_ref().unwrap_or(req);
    let a = if peer_req {
        linked::peer_auth()
    } else {
        match app.accounts.gate(req) {
            Gate::Done(r) => return r,
            Gate::Pass(a) => a,
        }
    };
    if !peer_req {
        // floods from signed-in guests (guard.rs): 600 writes and 30 activity entries a minute per person
        if let Some(r) = guard::check(req, &a) {
            return r;
        }
    }
    presence::note(app, req, &a);
    // parental controls, title requests, avatars... (features.rs): may answer here, and scrubs the final answer
    let (ctx, early) = features::before(app, req, &a);
    let resp = match early {
        Some(r) => r,
        None => match route(app, req, &a) {
            Ok(r) => r,
            Err(e) => Resp::error(400, &e),
        },
    };
    let resp = features::after(app, &ctx, resp);
    let resp = limits::filter_profiles(req, &a, resp);
    linked::after(req, &a, resp)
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
    let file = match tokio::fs::File::open(&path).await {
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
    let given = extra.iter().find(|(k, _)| k.eq_ignore_ascii_case("content-type")).map(|(_, v)| v.clone());
    let extra: Vec<(String, String)> = extra.into_iter().filter(|(k, _)| !k.eq_ignore_ascii_case("content-type")).collect();
    let mut b = Response::builder()
        .status(status)
        .header("Content-Type", given.unwrap_or_else(|| mime_for(&path).to_string()))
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
    let file = file.into_std().await;
    if length <= SMALL_READ {
        // a seek / a thumbnail / a subtitle: one read on a blocking thread, sent as one piece
        let read = tokio::task::spawn_blocking(move || -> std::io::Result<Vec<u8>> {
            use std::io::{Read, Seek};
            let mut f = file;
            if start > 0 {
                f.seek(std::io::SeekFrom::Start(start))?;
            }
            let mut buf = Vec::with_capacity(length as usize);
            f.take(length).read_to_end(&mut buf)?;
            Ok(buf)
        })
        .await;
        return match read {
            Ok(Ok(data)) if data.len() as u64 == length => b.body(AxBody::from(data)).unwrap_or_default(),
            _ => plain_error(500, "Couldn't read that file", head),
        };
    }
    b.body(file_chunks(file, start, length)).unwrap_or_default()
}

/// Range answers up to this size are read in one go.
const SMALL_READ: u64 = 256 * 1024;

/// The chunks of a file on their way to the client.
struct ChunkRx(tokio::sync::mpsc::Receiver<std::io::Result<axum::body::Bytes>>);

impl futures_core::Stream for ChunkRx {
    type Item = std::io::Result<axum::body::Bytes>;
    fn poll_next(mut self: std::pin::Pin<&mut Self>, cx: &mut std::task::Context<'_>) -> std::task::Poll<Option<Self::Item>> {
        self.0.poll_recv(cx)
    }
}

/// Read buffers for file pieces, used again instead of allocated per piece. A fresh 512 KB allocation is mapped and
/// zero-filled by the system every time on macOS (and above glibc's threshold on Linux), so every piece also cost page
/// faults: streaming a whole file ran at about a third of Python's sendfile on macOS. A piece's buffer goes back here
/// when the connection has written it; at most POOL_MAX are kept.
const CHUNK: usize = 512 * 1024;
const POOL_MAX: usize = 32;

fn buf_pool() -> &'static std::sync::Mutex<Vec<Vec<u8>>> {
    static P: std::sync::OnceLock<std::sync::Mutex<Vec<Vec<u8>>>> = std::sync::OnceLock::new();
    P.get_or_init(|| std::sync::Mutex::new(Vec::new()))
}

fn take_buf() -> Vec<u8> {
    buf_pool().lock().unwrap_or_else(|e| e.into_inner()).pop().unwrap_or_else(|| vec![0u8; CHUNK])
}

/// One piece of a file: the bytes sent are `buf[..len]`; dropping it returns `buf` to the pool.
struct Piece {
    buf: Vec<u8>,
    len: usize,
}

impl AsRef<[u8]> for Piece {
    fn as_ref(&self) -> &[u8] {
        &self.buf[..self.len]
    }
}

impl Drop for Piece {
    fn drop(&mut self) {
        let buf = std::mem::take(&mut self.buf);
        if buf.len() == CHUNK {
            let mut p = buf_pool().lock().unwrap_or_else(|e| e.into_inner());
            if p.len() < POOL_MAX {
                p.push(buf);
            }
        }
    }
}

/// A whole file (or a big range of it) as a body. One plain thread reads it ahead in 512 KB pieces into a short queue
/// while the connection sends the pieces before it, so the disk and the network work at the same time; each piece is
/// read straight into a pooled buffer that is sent as it is (no copy, no fresh allocation per piece). A client that is
/// slower than the disk fills the queue and the thread waits; one that hangs up closes the queue and the thread stops
/// at its next piece.
fn file_chunks(file: std::fs::File, start: u64, length: u64) -> AxBody {
    const FIRST: usize = 128 * 1024; // a smaller first piece gets the first bytes to a player sooner
    let (tx, rx) = tokio::sync::mpsc::channel::<std::io::Result<axum::body::Bytes>>(8);
    let spawned = std::thread::Builder::new().name("nimbus-file".into()).stack_size(256 * 1024).spawn(move || {
        use std::io::{Read, Seek};
        let mut f = file;
        if start > 0 {
            if let Err(e) = f.seek(std::io::SeekFrom::Start(start)) {
                let _ = tx.blocking_send(Err(e));
                return;
            }
        }
        let mut left = length;
        let mut want = FIRST;
        while left > 0 {
            let n = std::cmp::min(left, want as u64) as usize;
            want = CHUNK;
            let mut buf = take_buf();
            let mut got = 0;
            let mut failed = None;
            while got < n {
                match f.read(&mut buf[got..n]) {
                    Ok(0) => break,
                    Ok(k) => got += k,
                    Err(e) if e.kind() == std::io::ErrorKind::Interrupted => {}
                    Err(e) => {
                        failed = Some(e);
                        break;
                    }
                }
            }
            if let Some(e) = failed {
                let _ = tx.blocking_send(Err(e));
                return;
            }
            if got == 0 {
                let _ = tx.blocking_send(Err(std::io::Error::new(std::io::ErrorKind::UnexpectedEof, "file got shorter")));
                return;
            }
            left -= got as u64;
            if tx.blocking_send(Ok(axum::body::Bytes::from_owner(Piece { buf, len: got }))).is_err() {
                return; // the client went away
            }
        }
    });
    match spawned {
        Ok(_) => AxBody::from_stream(ChunkRx(rx)),
        Err(_) => AxBody::from_stream(ChunkRx({
            let (tx, rx) = tokio::sync::mpsc::channel(1);
            let _ = tx.try_send(Err(std::io::Error::other("no thread for the file")));
            rx
        })),
    }
}

fn plain(status: u16, headers: Vec<(String, String)>, data: http::Data, head: bool) -> Response {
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
        Body::File { .. } | Body::Stream(_) => plain(500, vec![], Default::default(), head),
    }
}

async fn handler(State(app): State<Arc<App>>, ConnectInfo(addr): ConnectInfo<SocketAddr>, request: Request) -> Response {
    serve_request(app, Some(addr), false, request).await
}

/// Requests that came in through one of remote.rs's extra listeners (HTTPS, the LAN or Tailscale address): the
/// real peer and whether TLS was used are looked up by this internal connection's source port.
async fn handler_extra(State(app): State<Arc<App>>, ConnectInfo(addr): ConnectInfo<SocketAddr>, request: Request) -> Response {
    match remote::extra_peer(addr.port()) {
        Some((ip, tls)) => match ip.parse::<std::net::IpAddr>() {
            Ok(ip) => serve_request(app, Some(SocketAddr::new(ip, 0)), tls, request).await,
            Err(_) => plain_error(400, "Bad request.", false),
        },
        None => serve_request(app, Some(addr), false, request).await,
    }
}

/// Requests that arrived over iroh (p2p.rs pipes them to an internal loopback listener). They count as coming from
/// the internet: never "this computer", always behind the sign-in gate.
async fn handler_p2p(State(app): State<Arc<App>>, request: Request) -> Response {
    serve_request(app, None, false, request).await
}

/// Write a request body to `dest` as it arrives (no size limit; the caller removes the file when done).
async fn spool_body(mut body: AxBody, dest: &std::path::Path) -> Result<u64, ()> {
    use axum::body::HttpBody;
    use tokio::io::AsyncWriteExt;
    let mut f = tokio::fs::File::create(dest).await.map_err(|_| ())?;
    let mut n = 0u64;
    loop {
        match std::future::poll_fn(|cx| std::pin::Pin::new(&mut body).poll_frame(cx)).await {
            None => break,
            Some(Ok(frame)) => {
                if let Ok(data) = frame.into_data() {
                    n += data.len() as u64;
                    f.write_all(&data).await.map_err(|_| ())?;
                }
            }
            Some(Err(_)) => return Err(()),
        }
    }
    f.flush().await.map_err(|_| ())?;
    Ok(n)
}

/// Bodies over the limit but under this are read and discarded before the 413 (see serve_request).
const DRAIN_MAX: u64 = 32 * 1024 * 1024;

/// Read a request body and throw it away, giving up after `cap` bytes or 20 seconds.
async fn drain_body(mut body: AxBody, cap: u64) {
    use axum::body::HttpBody;
    let read = async {
        let mut n = 0u64;
        while let Some(Ok(frame)) = std::future::poll_fn(|cx| std::pin::Pin::new(&mut body).poll_frame(cx)).await {
            if let Ok(data) = frame.into_data() {
                n += data.len() as u64;
                if n > cap {
                    break;
                }
            }
        }
    };
    let _ = tokio::time::timeout(std::time::Duration::from_secs(20), read).await;
}

const P2P_PEER: &str = "192.0.2.1"; // TEST-NET-1: a public-looking address no real device has

async fn serve_request(app: Arc<App>, addr: Option<SocketAddr>, tls: bool, request: Request) -> Response {
    let (parts, body) = request.into_parts();
    let method = parts.method.as_str().to_uppercase();
    let head = method == "HEAD";
    if util::readonly() && method != "GET" && !head {
        return plain_error(403, "Read-only shadow run: changes are disabled.", false);
    }
    let mut headers: HashMap<String, String> = HashMap::new();
    for (k, v) in parts.headers.iter() {
        if let Ok(s) = v.to_str() {
            headers.entry(k.as_str().to_lowercase()).or_insert_with(|| s.to_string());
        }
    }
    headers.remove("x-nimbus-via");
    headers.remove("x-nimbus-tls");
    // what a linked device signed: the path and query exactly as sent (linked.rs)
    headers.insert(linked::RAW_PQ.into(), parts.uri.path_and_query().map(|p| p.as_str().to_string()).unwrap_or_default());
    if tls {
        headers.insert("x-nimbus-tls".into(), "1".into());
    }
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
    // remote access rules first (remote.rs): who may come in from where, and how much an internet peer may send
    let via_p2p = addr.is_none();
    let public = via_p2p || remote::classify(&peer) == "public";
    if let Some((code, msg)) = remote::gate(&peer, tls, via_p2p, &headers) {
        let mut r = plain_error(code, &msg, head);
        r.headers_mut().insert("connection", axum::http::HeaderValue::from_static("close"));
        return r;
    }
    // files added to the library (POST /api/upload) are written to a spool file as they arrive, not held in memory;
    // the route moves it into place (titles.rs) and whatever is left is removed below
    headers.remove("x-nimbus-spool");
    let mut spool: Option<std::path::PathBuf> = None;
    let bytes = if method == "POST" && parts.uri.path() == "/api/upload" {
        let dir = app.lib.data_dir().join("uploads");
        let _ = std::fs::create_dir_all(&dir);
        let f = dir.join(format!("{}.part", rand::random::<u64>()));
        if spool_body(body, &f).await.is_err() {
            let _ = std::fs::remove_file(&f);
            return plain_error(400, "Upload was interrupted", head);
        }
        headers.insert("x-nimbus-spool".into(), f.to_string_lossy().into_owned());
        spool = Some(f);
        Vec::new()
    } else {
        // a backup to restore is the one large upload
        let limit = if parts.uri.path() == "/api/backup/import" { backup::MAX_ZIP + 1024 * 1024 } else { MAX_BODY };
        // refused before it is read: a declared size over the limit never costs memory or time
        let too_big = |head: bool| {
            let mut r = plain_error(413, "That's too large to send.", head);
            r.headers_mut().insert("connection", axum::http::HeaderValue::from_static("close"));
            r
        };
        // a declared size over the limit is never held in memory. A modest one is read and thrown away first, so the
        // client hears the 413 rather than a broken pipe; an absurd one is refused without reading a byte of it.
        if let Some(n) = headers.get("content-length").and_then(|v| v.trim().parse::<u64>().ok()).filter(|n| *n > limit as u64) {
            if n <= DRAIN_MAX {
                drain_body(body, DRAIN_MAX).await;
            }
            return too_big(head);
        }
        match axum::body::to_bytes(body, limit).await {
            Ok(b) => b.to_vec(),
            Err(_) => return too_big(head),
        }
    };
    let range = headers.get("range").cloned();
    let token_in_url = parts.uri.query().map(|q| q.split('&').any(|p| p.starts_with("t="))).unwrap_or(false);
    let accept_enc = headers.get("accept-encoding").cloned().unwrap_or_default();
    let peer_ip = peer.clone();
    // answers that can carry an ETag (see etag_for): the client's tag, kept for after the route has run
    let etag_ask = if method == "GET" && etag_path(parts.uri.path()) { Some(headers.get("if-none-match").cloned().unwrap_or_default()) } else { None };
    let req = Req {
        method,
        path: percent_decode(parts.uri.path(), false),
        query: parts.uri.query().unwrap_or("").to_string(),
        headers,
        peer,
        body: bytes,
    };
    let app2 = app.clone();
    let up_len = req.body.len();
    let running = reqlog::begin(&req.method, &req.path, &peer_ip);
    let req_host = req.header("host").to_string();
    let mut resp = match tokio::task::spawn_blocking(move || handle_sync(&app2, &req)).await {
        Ok(r) => r,
        Err(_) => Resp::error(500, "Something went wrong on the server."),
    };
    running.done(resp.status);
    drop(running);
    memtune::note(up_len.max(match &resp.body { Body::Bytes(b) => b.len(), _ => 0 }));
    if let Some(f) = spool {
        let _ = std::fs::remove_file(f);
    }
    if public && resp.status >= 500 {
        resp = Resp::error(resp.status, "Something went wrong on the server."); // no file paths / internals to internet visitors
    }
    let html_file = matches!(&resp.body, Body::File { path, .. } if path.extension().map(|e| e.eq_ignore_ascii_case("html") || e.eq_ignore_ascii_case("htm")).unwrap_or(false));
    security_headers(&mut resp.headers, token_in_url, html_file);
    // A request addressed to a loopback name came through a pinned-TLS proxy on the visitor's own computer (the
    // Windows/Linux app's): its cookie belongs to that http://127.0.0.1 origin and never leaves that computer, and a
    // Secure cookie would be refused there.
    let via_local_proxy = loopback_host(&req_host);
    if tls && !via_local_proxy {
        for (k, v) in resp.headers.iter_mut() {
            if k.eq_ignore_ascii_case("set-cookie") && !v.contains("Secure") {
                v.push_str("; Secure"); // over https the cookie never travels in the clear
            }
        }
    }
    match resp.body {
        Body::File { path, cache } => send_file(path, cache, range, head, resp.headers).await,
        Body::Bytes(data) => {
            let status = resp.status;
            match etag_ask.as_deref() {
                // this computer too: the Mac app's own window loads over loopback, and a 304 skips building the
                // page's copy of a multi-MB library as well as sending it
                Some(asked) if status == 200 && !head => {
                    let tag = etag_shared(&data);
                    if asked.split(',').any(|t| t.trim() == tag || t.trim() == "*") {
                        // the client already holds exactly this answer: nothing to send
                        let mut b = Response::builder().status(304).header("ETag", tag.as_str());
                        for (k, v) in resp.headers.iter().filter(|(k, _)| !k.eq_ignore_ascii_case("content-type")) {
                            b = b.header(k.as_str(), v.as_str());
                        }
                        return b.body(AxBody::empty()).unwrap_or_default();
                    }
                    resp.headers.push(("ETag".into(), tag));
                }
                _ => {}
            }
            let (headers, data) = if data.len() >= 256 * 1024 && !head {
                // compressing a few MB takes milliseconds: off the async threads, so other requests aren't held up
                let h = resp.headers;
                match tokio::task::spawn_blocking(move || maybe_gzip(status, h, data, head, &accept_enc, &peer_ip)).await {
                    Ok(x) => x,
                    Err(_) => return plain_error(500, "Something went wrong on the server.", head),
                }
            } else {
                maybe_gzip(status, resp.headers, data, head, &accept_enc, &peer_ip)
            };
            plain(status, headers, data, head)
        }
        Body::Stream(reader) => send_stream(resp.status, resp.headers, reader, head),
    }
}

/// The big read-only answers apps keep a copy of (the library, catalogue pages, recommendations) carry an ETag, and a
/// client that sends it back in If-None-Match gets a bodyless 304 when nothing changed: a phone or a computer away
/// from home doesn't download a multi-MB library again to find it's the same. Cache-Control stays no-store - the
/// browser keeps nothing on disk; the apps decide what they keep and ask with the tag themselves.
fn etag_path(path: &str) -> bool {
    path == "/api/library" || path == "/api/library/filter" || path.starts_with("/api/catalog/") || path == "/api/recs" || path.starts_with("/api/recs/")
}

/// A weak tag (the body is the same whether or not it is gzipped on the way) from the bytes of the answer. Fixed
/// hasher keys (DefaultHasher::new), so the tag survives a restart of the same build.
fn etag_for(data: &[u8]) -> String {
    use std::hash::Hasher;
    let mut h = std::collections::hash_map::DefaultHasher::new();
    h.write(data);
    format!("W/\"{:016x}-{:x}\"", h.finish(), data.len())
}

const HTML_CSP: &str = "frame-ancestors 'self'; base-uri 'self'; object-src 'none'; form-action 'self'";

/// On every answer: a file is only ever what its Content-Type says (nosniff); a media URL carrying the device token
/// (?t=) is never forwarded as a Referer; the web app's HTML can't be framed by another site (clickjacking) and gets
/// no <base>/plugin/form-target tricks. Scripts and pictures are left alone (YouTube trailers, TMDB art).
fn security_headers(headers: &mut Vec<(String, String)>, token_in_url: bool, html_file: bool) {
    let has = |h: &Vec<(String, String)>, name: &str| h.iter().any(|(k, _)| k.eq_ignore_ascii_case(name));
    if !has(headers, "x-content-type-options") {
        headers.push(("X-Content-Type-Options".into(), "nosniff".into()));
    }
    if token_in_url && !has(headers, "referrer-policy") {
        headers.push(("Referrer-Policy".into(), "no-referrer".into()));
    }
    let html = html_file || headers.iter().any(|(k, v)| k.eq_ignore_ascii_case("content-type") && v.to_ascii_lowercase().starts_with("text/html"));
    if html {
        if !has(headers, "content-security-policy") {
            headers.push(("Content-Security-Policy".into(), HTML_CSP.into()));
        }
        if !has(headers, "x-frame-options") {
            headers.push(("X-Frame-Options".into(), "SAMEORIGIN".into()));
        }
        if !has(headers, "referrer-policy") {
            headers.push(("Referrer-Policy".into(), "strict-origin-when-cross-origin".into()));
        }
    }
}

/// Big text answers (the library, catalogue rows) are gzipped for any client that accepts it, this computer included
/// (as the Python server does): a 10,000-title library is ~38 MB of JSON and ~1.6 MB compressed, and the Mac app's own
/// window reads it over loopback on every reload. Never twice, never for small answers; the compressed copies of the
/// last few big answers are kept, so an unchanged library costs a hash, not a compression. The body is unchanged.
fn maybe_gzip(status: u16, mut headers: Vec<(String, String)>, data: http::Data, head: bool, accept: &str, peer: &str) -> (Vec<(String, String)>, http::Data) {
    const MIN: usize = 32 * 1024;
    let _ = peer;
    if head || status != 200 || data.len() < MIN {
        return (headers, data);
    }
    let gz_ok = accept.split(',').any(|p| {
        let mut it = p.split(';');
        let name = it.next().unwrap_or("").trim();
        let q0 = it.any(|x| matches!(x.trim().replace(' ', "").as_str(), "q=0" | "q=0.0" | "q=0.00" | "q=0.000"));
        name.eq_ignore_ascii_case("gzip") && !q0
    });
    if !gz_ok {
        return (headers, data);
    }
    let mut textual = false;
    for (k, v) in headers.iter() {
        if k.eq_ignore_ascii_case("content-encoding") {
            return (headers, data);
        }
        if k.eq_ignore_ascii_case("content-type") {
            let v = v.to_ascii_lowercase();
            textual = v.starts_with("application/json") || v.starts_with("text/") || v.starts_with("application/javascript") || v.starts_with("image/svg");
        }
    }
    if !textual {
        return (headers, data);
    }
    match gzip_shared(&data) {
        Some(z) => {
            headers.push(("Content-Encoding".into(), "gzip".into()));
            headers.push(("Vary".into(), "Accept-Encoding".into()));
            (headers, z)
        }
        None => (headers, data),
    }
}

/// The same big answer (the library from its cache) reaches many callers as one shared buffer: its tag and its
/// compressed copy are looked up by that buffer's identity, so a 10,000-title library (tens of MB) is hashed once,
/// not twice per request. Each entry holds a reference to its buffer, so its address can't be reused by another answer
/// while the entry exists; two entries each, so at most a couple of old answers are held past their time.
const SHARED_FROM: usize = 256 * 1024;

fn same_buf(a: &http::Data, b: &http::Data) -> bool {
    a.len() == b.len() && a.as_ptr() == b.as_ptr()
}

fn etag_shared(data: &http::Data) -> String {
    type C = std::sync::Mutex<Vec<(http::Data, String)>>;
    static CACHE: std::sync::OnceLock<C> = std::sync::OnceLock::new();
    if data.len() < SHARED_FROM {
        return etag_for(data);
    }
    let cache = CACHE.get_or_init(|| std::sync::Mutex::new(Vec::new()));
    if let Some((_, t)) = cache.lock().unwrap_or_else(|e| e.into_inner()).iter().find(|(d, _)| same_buf(d, data)) {
        return t.clone();
    }
    let tag = etag_for(data);
    let mut c = cache.lock().unwrap_or_else(|e| e.into_inner());
    if c.len() >= 2 {
        c.remove(0);
    }
    c.push((data.clone(), tag.clone()));
    tag
}

fn gzip_shared(data: &http::Data) -> Option<http::Data> {
    type C = std::sync::Mutex<Vec<(http::Data, Option<http::Data>)>>;
    static CACHE: std::sync::OnceLock<C> = std::sync::OnceLock::new();
    if data.len() < SHARED_FROM {
        return gzip_cached(data);
    }
    let cache = CACHE.get_or_init(|| std::sync::Mutex::new(Vec::new()));
    if let Some((_, z)) = cache.lock().unwrap_or_else(|e| e.into_inner()).iter().find(|(d, _)| same_buf(d, data)) {
        return z.clone();
    }
    let z = gzip_cached(data);
    let mut c = cache.lock().unwrap_or_else(|e| e.into_inner());
    if c.len() >= 2 {
        c.remove(0);
    }
    c.push((data.clone(), z.clone()));
    z
}

/// gzip `data`; None when it doesn't get smaller. Big answers (the library, catalogue rows) are asked for again and
/// again unchanged by phones and other computers, so the compressed copies of the last few are kept: hashing a few MB
/// is several times cheaper than compressing them again.
fn gzip_cached(data: &[u8]) -> Option<http::Data> {
    use std::hash::{BuildHasher, Hash, Hasher};
    use std::io::Write;
    const KEEP_FROM: usize = 256 * 1024;
    type GzCache = std::sync::Mutex<Vec<((u64, usize), Option<http::Data>)>>;
    static CACHE: std::sync::OnceLock<GzCache> = std::sync::OnceLock::new();
    // keyed per process (random SipHash keys), so nobody can line up two different answers on one entry
    static KEYS: std::sync::OnceLock<std::collections::hash_map::RandomState> = std::sync::OnceLock::new();
    let key = if data.len() >= KEEP_FROM {
        let mut h = KEYS.get_or_init(std::collections::hash_map::RandomState::new).build_hasher();
        data.hash(&mut h);
        Some((h.finish(), data.len()))
    } else {
        None
    };
    let cache = CACHE.get_or_init(|| std::sync::Mutex::new(Vec::new()));
    if let Some(k) = key {
        let c = cache.lock().unwrap_or_else(|e| e.into_inner());
        if let Some((_, z)) = c.iter().find(|(kk, _)| *kk == k) {
            return z.clone();
        }
    }
    // Big answers are compressed once and kept, so they get the Python server's level (5; the fast level sent a
    // 10,000-title library as 2.8 MB against Python's 1.7 MB), and one at a time: viewers asking for the same new
    // answer together wait for the first compression instead of each running their own.
    static ONE: std::sync::Mutex<()> = std::sync::Mutex::new(());
    let _one = key.map(|_| ONE.lock().unwrap_or_else(|e| e.into_inner()));
    if let Some(k) = key {
        let c = cache.lock().unwrap_or_else(|e| e.into_inner());
        if let Some((_, z)) = c.iter().find(|(kk, _)| *kk == k) {
            return z.clone();
        }
    }
    let level = if key.is_some() { flate2::Compression::new(5) } else { flate2::Compression::fast() };
    let mut enc = flate2::write::GzEncoder::new(Vec::with_capacity(data.len() / 6), level);
    let z: Option<http::Data> = match enc.write_all(data).ok().and_then(|_| enc.finish().ok()) {
        Some(z) if z.len() < data.len() => Some(z.into()),
        _ => None,
    };
    if let Some(k) = key {
        let mut c = cache.lock().unwrap_or_else(|e| e.into_inner());
        if !c.iter().any(|(kk, _)| *kk == k) {
            if c.len() >= 6 {
                c.remove(0);
            }
            c.push((k, z.clone()));
        }
    }
    z
}

/// A body that is produced as we go. A blocking thread reads the source and writes into a 1 MB in-memory pipe; the
/// response reads the other end. A slow client fills the pipe and the thread waits (so ffmpeg / the upstream server is
/// read no faster than the client takes it); a client that hangs up drops the read end, the next write fails, and the
/// reader is dropped - whatever `Drop` it has stops the source.
fn send_stream(status: u16, headers: Vec<(String, String)>, reader: Box<dyn std::io::Read + Send>, head: bool) -> Response {
    let mut b = Response::builder().status(status);
    for (k, v) in headers {
        b = b.header(k, v);
    }
    if head {
        drop(reader);
        return b.body(AxBody::empty()).unwrap_or_default();
    }
    let (mut tx, rx) = tokio::io::duplex(1024 * 1024);
    let handle = tokio::runtime::Handle::current();
    tokio::task::spawn_blocking(move || {
        use std::io::Read;
        use tokio::io::AsyncWriteExt;
        let mut reader = reader;
        let mut buf = vec![0u8; 256 * 1024];
        loop {
            match reader.read(&mut buf) {
                Ok(0) | Err(_) => break,
                Ok(n) => {
                    if handle.block_on(tx.write_all(&buf[..n])).is_err() {
                        break;
                    }
                }
            }
        }
        let _ = handle.block_on(tx.shutdown());
    });
    b.body(AxBody::from_stream(tokio_util::io::ReaderStream::with_capacity(rx, 256 * 1024))).unwrap_or_default()
}

fn main() {
    // the Mac app asks the bundled binary for its build id to spot an older core still running after an update
    if std::env::args().any(|a| a == "--build-id") {
        println!("{}", env!("NIMBUS_BUILD_ID"));
        return;
    }
    // allocator settings must be in place before tokio starts its threads (memtune.rs)
    memtune::init();
    quietio::init(); // a log file on a full disk must not stop the server (prints would panic)
    // a panic anywhere is written to stderr (the app's log) with where it happened, so a crash can be found later
    std::panic::set_hook(Box::new(|info| {
        let loc = info.location().map(|l| format!("{}:{}", l.file(), l.line())).unwrap_or_default();
        let msg = info.payload().downcast_ref::<&str>().map(|s| s.to_string())
            .or_else(|| info.payload().downcast_ref::<String>().cloned()).unwrap_or_default();
        let thread = std::thread::current().name().unwrap_or("?").to_string();
        eprintln!("[panic] thread '{}' at {}: {}", thread, loc, msg);
    }));
    tokio::runtime::Builder::new_multi_thread().enable_all().build().expect("tokio runtime").block_on(async_main());
}

async fn async_main() {
    let args: Vec<String> = std::env::args().collect();
    let cwd = std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."));
    let (data, mut config) = match env_path("NIMBUS_DATA_DIR") {
        Some(d) => (d.clone(), d.join("config.json")),
        None => (cwd.join("data"), cwd.join("config.json")),
    };
    if let Some(c) = env_path("NIMBUS_CONFIG") {
        config = c;
    }
    // first start after an install that ran from a Nimbus folder: copy its data over before anything reads it
    let _migrate_caches = migrate::run(&data, &config);
    #[cfg(unix)]
    {
        // an existing config.json from an older version may be readable by everyone on this computer
        use std::os::unix::fs::PermissionsExt;
        if let Ok(md) = std::fs::metadata(&config) {
            if md.is_file() && md.permissions().mode() & 0o077 != 0 {
                let _ = std::fs::set_permissions(&config, std::fs::Permissions::from_mode(0o600));
            }
        }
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
    features::init(&data, &static_dir);
    limits::init(&data, &app.accounts);
    handoff::init(&data);
    handoff::migrate(&app.accounts);
    linked::start(app.clone());
    encode::start(app.clone());
    sercomp::start(app.clone());
    storage::start(app.clone());
    if !util::readonly() {
        backup::start_scheduler(data.clone(), config.clone(), APP_VERSION);
    } else {
        println!("  READ-ONLY shadow run: GET/HEAD only, no p2p / port mapping / mDNS / backups");
    }
    // the Mac app passes its pid: quit when it goes away so no orphan server keeps the port
    if let Some(ppid) = std::env::var("NIMBUS_PARENT_PID").ok().and_then(|p| p.parse::<u32>().ok()).filter(|p| *p > 1) {
        #[cfg(unix)]
        std::thread::spawn(move || loop {
            std::thread::sleep(std::time::Duration::from_secs(2));
            if std::os::unix::process::parent_id() != ppid {
                std::process::exit(0);
            }
        });
    }
    // started by drive.command / the Mac app with Google Drive mounted: Drive becomes its own library folder
    if let Some(drive) = std::env::var("NIMBUS_DRIVE_PATH").ok().filter(|s| !s.is_empty()) {
        if !util::readonly() {
            register_drive(&config, &drive);
        }
    }
    netmon::start();
    warm::start(app.clone());
    dlwatch::start(app.clone());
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

    // remote access (remote.rs): HTTPS / LAN / Tailscale listeners pipe into this internal loopback listener
    let mut piped_port = 0u16;
    if let Ok(internal) = tokio::net::TcpListener::bind(("127.0.0.1", 0)).await {
        let internal_port = internal.local_addr().map(|a| a.port()).unwrap_or(0);
        piped_port = internal_port;
        let extra = axum::Router::new().fallback(handler_extra).with_state(app.clone());
        tokio::spawn(async move {
            let _ = axum::serve(internal, extra.into_make_service_with_connect_info::<SocketAddr>()).await;
        });
        let (a1, a2) = (app.clone(), app.clone());
        remote::init(remote::Ctx {
            data: data.clone(),
            config: config.clone(),
            port,
            bound_all: host == "0.0.0.0",
            version: APP_VERSION,
            rt: tokio::runtime::Handle::current(),
            internal_port,
            is_setup: Arc::new(move || a1.accounts.is_setup()),
            server_info: Arc::new(move || a2.accounts.server_info()),
        });
        if !util::readonly() {
            remote::start();
        }
    }
    // on the way out: stop announcing the server and take our port-forward rule off the router
    tokio::spawn(async {
        #[cfg(unix)]
        {
            use tokio::signal::unix::{signal, SignalKind};
            if let (Ok(mut term), Ok(mut int)) = (signal(SignalKind::terminate()), signal(SignalKind::interrupt())) {
                tokio::select! {
                    _ = term.recv() => {}
                    _ = int.recv() => {}
                }
            } else {
                std::future::pending::<()>().await;
            }
        }
        #[cfg(not(unix))]
        {
            let _ = tokio::signal::ctrl_c().await;
        }
        clear_run_file();
        // best effort with a deadline: a router that is slow to answer must not keep the server from quitting
        let _ = tokio::time::timeout(std::time::Duration::from_secs(3), tokio::task::spawn_blocking(remote::shutdown)).await;
        std::process::exit(0);
    });

    let router = axum::Router::new().fallback(handler).with_state(app);
    let listener = match tokio::net::TcpListener::bind((host, port)).await {
        Ok(l) => l,
        Err(e) => {
            eprintln!("Couldn't listen on {}:{} - {}", host, port, e);
            std::process::exit(1);
        }
    };
    // data/run.json, like server.py: lets nimbus.sh / `nimbus stop` find the port and pid; removed again on the way out
    if !util::readonly() {
        write_run_file(&data, port);
    }
    if host == "0.0.0.0" && piped_port != 0 {
        // open to the network (--lan): header deadline, idle cut-off and connection cap for peers, as on the other listeners
        drop(router);
        remote::serve_main(listener, piped_port).await;
        return;
    }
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

    #[test]
    fn gzip_cache_keeps_big_answers_apart() {
        use std::io::Read;
        let unz = |z: &[u8]| {
            let mut back = vec![];
            flate2::read::GzDecoder::new(z).read_to_end(&mut back).unwrap();
            back
        };
        // two big answers that differ in one byte, each asked for twice: every copy decompresses to its own answer
        let a: Vec<u8> = format!("[{}]", vec!["{\"title\":\"Night Orbit\"}"; 20000].join(",")).into_bytes();
        let mut b = a.clone();
        b[100] = b'X';
        for _ in 0..2 {
            assert_eq!(unz(&gzip_cached(&a).unwrap()[..]), a);
            assert_eq!(unz(&gzip_cached(&b).unwrap()[..]), b);
        }
        // something that doesn't shrink stays uncompressed, cached or not
        let noise: Vec<u8> = (0..300_000u32).map(|i| (i.wrapping_mul(2654435761) >> 13) as u8).collect();
        for _ in 0..2 {
            if let Some(z) = gzip_cached(&noise) {
                assert!(z.len() < noise.len());
                assert_eq!(unz(&z[..]), noise);
            }
        }
    }

    #[test]
    fn gzip_only_big_text() {
        let json_h = || vec![("Content-Type".to_string(), "application/json; charset=utf-8".to_string())];
        let big: Vec<u8> = format!("[{}]", vec!["{\"title\":\"Night Orbit\"}"; 4000].join(",")).into_bytes();
        let (h, z) = maybe_gzip(200, json_h(), big.clone().into(), false, "gzip, deflate, br", "192.168.1.20");
        assert!(h.iter().any(|(k, v)| k == "Content-Encoding" && v == "gzip"));
        assert!(z.len() < big.len() / 5);
        use std::io::Read;
        let mut back = vec![];
        flate2::read::GzDecoder::new(&z[..]).read_to_end(&mut back).unwrap();
        assert_eq!(back, big);
        // this computer gets it too (the Mac app's window reads the library over loopback)
        assert!(maybe_gzip(200, json_h(), big.clone().into(), false, "gzip", "127.0.0.1").0.iter().any(|(k, v)| k == "Content-Encoding" && v == "gzip"));
        // small answers, no gzip in Accept-Encoding, gzip;q=0, not text, HEAD: unchanged
        assert_eq!(maybe_gzip(200, json_h(), b"{}".to_vec().into(), false, "gzip", "10.0.0.2").1, b"{}".to_vec());
        assert_eq!(maybe_gzip(200, json_h(), big.clone().into(), false, "br", "10.0.0.2").1, big);
        assert_eq!(maybe_gzip(200, json_h(), big.clone().into(), false, "gzip;q=0", "10.0.0.2").1, big);
        assert_eq!(maybe_gzip(200, vec![("Content-Type".into(), "video/mp4".into())], big.clone().into(), false, "gzip", "10.0.0.2").1, big);
        assert_eq!(maybe_gzip(200, json_h(), big.clone().into(), true, "gzip", "10.0.0.2").1, big);
    }
}

/// A Host header naming this computer's loopback (`localhost`, `127.0.0.1`, `[::1]`, with or without a port).
fn loopback_host(host: &str) -> bool {
    let h = host.trim().to_ascii_lowercase();
    let name = if h.starts_with('[') { h.split(']').next().map(|x| format!("{}]", x)).unwrap_or_default() } else { h.split(':').next().unwrap_or("").to_string() };
    matches!(name.as_str(), "localhost" | "127.0.0.1" | "[::1]")
}
