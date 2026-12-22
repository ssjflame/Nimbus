//! Nimbus for Windows and Linux: a Tauri window around the same web UI the Mac app shows, with the Nimbus server
//! running beside it, a tray icon, and mpv for playback. Architecture and limits: ../README.md.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod anywhere;
mod glass;
mod netperm;
mod pinproxy;
mod awake;
mod player;
mod rules;
mod server;

use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
/// The main window was created see-through (Transparent appearance was on at start; see glass.rs).
static GLASS_WINDOW: AtomicBool = AtomicBool::new(false);
/// The main window starts hidden and is shown once its page has something real on screen (the page's boot.js /
/// the start page post "ready"), or after 2 s at the latest, so it never opens on an empty white or skeleton page.
/// Shown once only: a later page load must not pop a window the person hid (or one started hidden at login).
static WINDOW_SHOWN: AtomicBool = AtomicBool::new(false);

fn show_main_once(app: &AppHandle) {
    if WINDOW_SHOWN.swap(true, Ordering::SeqCst) {
        return;
    }
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.set_focus();
    }
}
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, RunEvent, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_autostart::ManagerExt as _;
use tauri_plugin_opener::OpenerExt as _;

const VERSION: &str = match option_env!("NIMBUS_VERSION") {
    Some(v) => v,
    None => env!("CARGO_PKG_VERSION"),
};
const BUILD_ID: &str = match option_env!("NIMBUS_BUILD_ID") {
    Some(v) => v,
    None => "dev",
};
const RELEASES_API: &str = "https://api.github.com/repos/ssjflame/Nimbus/releases/latest";
const RELEASES_PAGE: &str = "https://github.com/ssjflame/Nimbus/releases/latest";
/// Shown once when the Rust core is in use (kept short; the link goes to server-rs/COMPAT.md, the full list).
const RUST_MISSING: &str = "Prowlarr search, online subtitles, shrinking files, tidy and review, backups, bulk delete, linked devices and remote-access setup";

#[derive(Clone)]
struct Link {
    url: String,
    urls: Vec<String>,
    name: String,
    id: String,
    /// The server's remote-access id and relay (from the pairing link or its /api/auth/state): the way in from
    /// anywhere when none of `url` / `urls` answers. Empty when the server doesn't offer it.
    p2p: String,
    relay: String,
    /// SHA-256 of the server's home-network certificate (pairing link `f=` or `server.fingerprint`): https addresses
    /// are reached through a local proxy that accepts only this certificate.
    fp: String,
    /// Once the server has answered over https, plain http is never used for it again (except this computer and
    /// Tailscale, which are already encrypted).
    secure: bool,
}

/// The address the window is using right now for the connected server: one of its own addresses, or the local
/// end of the remote-access tunnel.
#[derive(Clone, PartialEq)]
struct Active {
    base: String,
    tunnel: bool,
    /// The server's own address behind `base` (the https address a pinned proxy carries to, or `base` itself);
    /// empty for the tunnel.
    upstream: String,
}

struct Inner {
    server: Option<server::Running>,
    link: Option<Link>,
    active: Option<Active>,
    also_serve: bool,
    player_stop: Arc<AtomicBool>,
    player_ctl: Option<std::sync::mpsc::Sender<player::Control>>,
    party_watch: bool,
}

struct Shared {
    data: PathBuf,
    resources: PathBuf,
    mpv: Option<PathBuf>,
    conf: player::Conf,
    tray: AtomicBool,
    inner: Mutex<Inner>,
}

fn load_prefs(data: &Path) -> (Option<Link>, bool) {
    let v: Value = std::fs::read_to_string(data.join("desktop.json")).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or(Value::Null);
    let link = v.get("link").and_then(|l| {
        let url = rules::server_base(l.get("url")?.as_str()?)?;
        let urls = l.get("urls").and_then(|a| a.as_array()).map(|a| a.iter().filter_map(|x| x.as_str()).filter_map(rules::server_base).collect()).unwrap_or_default();
        let s = |k: &str| l.get(k).and_then(|x| x.as_str()).unwrap_or("").to_string();
        Some(Link { url, urls, name: s("name"), id: s("id"), p2p: rules::clean_p2p_id(&s("p2p")), relay: s("relay"), fp: rules::clean_fp(&s("fp")), secure: l.get("secure").and_then(|x| x.as_bool()).unwrap_or(false) })
    });
    (link, v.get("alsoServe").and_then(|x| x.as_bool()).unwrap_or(false))
}

fn save_prefs(data: &Path, inner: &Inner) {
    let link = inner.link.as_ref().map(|l| json!({"url": l.url, "urls": l.urls, "name": l.name, "id": l.id, "p2p": l.p2p, "relay": l.relay, "fp": l.fp, "secure": l.secure}));
    let text = serde_json::to_string_pretty(&json!({"link": link, "alsoServe": inner.also_serve})).unwrap_or_default();
    let tmp = data.join("desktop.json.tmp");
    if std::fs::write(&tmp, text).is_ok() {
        let _ = std::fs::rename(&tmp, data.join("desktop.json"));
    }
}

fn local_origin(inner: &Inner) -> Option<String> {
    inner.server.as_ref().map(|s| format!("http://127.0.0.1:{}", s.port))
}

/// The origins whose pages may talk to the app right now: this computer's server and the connected server.
fn trusted(inner: &Inner) -> Vec<String> {
    let mut t = Vec::new();
    match &inner.link {
        Some(l) => {
            t.push(l.url.clone());
            t.extend(l.urls.iter().cloned());
            if let Some(a) = &inner.active {
                t.push(a.base.clone());
            }
        }
        None => t.extend(local_origin(inner)),
    }
    t
}

fn device_name() -> String {
    std::env::var("COMPUTERNAME").or_else(|_| std::env::var("HOSTNAME")).ok().filter(|s| !s.trim().is_empty()).or_else(|| std::fs::read_to_string("/etc/hostname").ok().map(|s| s.trim().to_string())).unwrap_or_else(|| "This computer".into())
}

fn state_json(shared: &Shared, inner: &Inner) -> Value {
    let client = match &inner.link {
        Some(l) => {
            let tunnel = inner.active.as_ref().map(|a| a.tunnel).unwrap_or(false);
            json!({
                "mode": "client", "server": if l.name.is_empty() { l.url.clone() } else { l.name.clone() },
                "url": inner.active.as_ref().map(|a| a.base.clone()).unwrap_or_else(|| l.url.clone()), "pinned": inner.active.as_ref().map(|a| a.upstream.starts_with("https://")).unwrap_or(false),
                "via": if tunnel { "anywhere" } else { "home" },
                "label": if tunnel { "Connected · Anywhere" } else { "Connected" },
                "anywhere": !l.p2p.is_empty(),
            })
        }
        None => json!({"mode": "server"}),
    };
    json!({
        "platform": if cfg!(windows) { "windows" } else { "linux" },
        "version": VERSION,
        "mpv": shared.mpv.is_some(),
        "nativePlayer": shared.mpv.is_some(),
        "playerControls": if shared.conf.uosc { "uosc" } else { "mpv" },
        "nativeUpscale": shared.conf.dir.as_ref().map(|d| d.join("shaders").join("presets.json").is_file()).unwrap_or(false),
        "deviceName": device_name(),
        "client": client,
        "alsoServe": inner.also_serve,
        "serverKind": inner.server.as_ref().map(|s| s.kind.name()).unwrap_or("none"),
        "missing": RUST_MISSING,
        "debug": std::env::var("NIMBUS_DESKTOP_DEBUG").map(|v| v == "1").unwrap_or(false),
    })
}

fn init_script(shared: &Shared, inner: &Inner) -> String {
    include_str!("../js/init.js").replace("__STATE__", &state_json(shared, inner).to_string()).replace("__SHIM__", include_str!("../js/shim.js"))
}

fn eval(window: &WebviewWindow, js: String) {
    let _ = window.eval(&js);
}

fn go(window: &WebviewWindow, url: &str) {
    eval(window, format!("location.replace({})", rules::js_str(url)));
}

fn http_get(url: &str, token: Option<&str>) -> Option<String> {
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(7)).build();
    let mut req = agent.get(url).set("User-Agent", "Nimbus-desktop").set("Accept", "application/json");
    if let Some(t) = token {
        req = req.set("Authorization", &format!("Bearer {}", t));
    }
    req.call().ok()?.into_string().ok()
}

fn token_for(window: &WebviewWindow, base: &str) -> Option<String> {
    let u = tauri::Url::parse(base).ok()?;
    let cookies = window.cookies_for_url(u).ok()?;
    cookies.iter().find(|c| c.name() == "nimbus_token").map(|c| c.value().to_string())
}

fn ensure_local_server(shared: &Shared, inner: &mut Inner) -> bool {
    if inner.server.is_none() {
        inner.server = server::start(&shared.resources, &shared.data, BUILD_ID);
        write_state_file(shared, inner);
    }
    inner.server.is_some()
}

fn stop_local_server(shared: &Shared, inner: &mut Inner) {
    if let Some(mut s) = inner.server.take() {
        server::stop(&mut s, &shared.data);
    }
    write_state_file(shared, inner);
}

/// For the CI smoke test and for support: what is running right now.
fn write_state_file(shared: &Shared, inner: &Inner) {
    let v = json!({
        "pid": std::process::id(), "version": VERSION, "build": BUILD_ID,
        "port": inner.server.as_ref().map(|s| s.port), "server": inner.server.as_ref().map(|s| s.kind.name()),
        "mpv": shared.mpv.as_ref().map(|p| p.to_string_lossy().to_string()),
        "mpvConfig": shared.conf.dir.as_ref().map(|p| p.to_string_lossy().to_string()),
        "uosc": shared.conf.uosc,
        "connectedTo": inner.link.as_ref().map(|l| l.url.clone()),
    });
    let _ = std::fs::write(shared.data.join("desktop-state.json"), v.to_string());
}

/// Copy this app's sign-in for the connected server from one of its origins to another (e.g. from its home
/// address to the tunnel's `http://127.0.0.1:<port>`), so switching between them never asks to sign in again.
fn carry_token(window: &WebviewWindow, from: &str, to: &str) {
    if from == to || token_for(window, to).is_some() {
        return;
    }
    let (Some(t), Ok(u)) = (token_for(window, from), tauri::Url::parse(to)) else { return };
    let Some(host) = u.host_str().map(|h| h.to_string()) else { return };
    let c = tauri::webview::Cookie::build(("nimbus_token".to_string(), t)).domain(host).path("/").http_only(true).build();
    let _ = window.set_cookie(c);
}

/// The ways into a server from its addresses: each https address through a local proxy pinned to its certificate
/// (skipped while the fingerprint is unknown - the system can't check a self-signed certificate), each plain
/// address as it is unless the server has been seen over https (then only this computer and Tailscale). https first.
fn ways_in(cands: &[String], fp: &str, secure: bool) -> Vec<(String, String)> {
    let mut tls = Vec::new();
    let mut plain = Vec::new();
    for c in cands {
        if c.starts_with("https://") {
            if let Some(local) = pinproxy::origin_for(c, fp) {
                tls.push((local, c.clone()));
            }
        } else if !secure || rules::plain_ok(c) {
            plain.push((c.clone(), c.clone()));
        }
    }
    tls.extend(plain);
    tls
}

fn link_candidates(link: &Link) -> Vec<String> {
    let mut cands: Vec<String> = vec![link.url.clone()];
    for u in &link.urls {
        if !cands.contains(u) {
            cands.push(u.clone());
        }
    }
    cands.retain(|c| !c.starts_with("http://127.0.0.1:47") && !c.starts_with("http://127.0.0.1:48")); // an old tunnel / proxy address is never a home address
    cands
}

/// The way to the server right now: the first of its addresses that answers (https preferred), else the tunnel.
fn resolve(link: &Link, direct_wait: Duration) -> Option<Active> {
    let ways = ways_in(&link_candidates(link), &link.fp, link.secure);
    if let Some((base, upstream, _)) = anywhere::probe_ways(&ways, &link.id, direct_wait) {
        return Some(Active { base, tunnel: false, upstream });
    }
    if link.p2p.is_empty() {
        return None;
    }
    let base = anywhere::open(&link.p2p, &link.relay).ok()?;
    let id = anywhere::ping_id(&base, Duration::from_secs(10))?;
    if !link.id.is_empty() && id != link.id {
        return None;
    }
    Some(Active { base, tunnel: true, upstream: String::new() })
}

/// Connect this app to another Nimbus device. Every address is tried at once and only one that answers
/// `/api/ping` like a Nimbus server is used; when none does and the server has a remote-access id (`p2p`, from
/// its pairing link), the app goes through the tunnel instead.
fn connect(shared: &Shared, window: &WebviewWindow, candidates: Vec<String>, hash: &str, p2p: &str, fp: &str) -> Value {
    let hash = if hash.starts_with("#/") && hash.len() < 300 && !hash.chars().any(|c| c.is_control()) { hash } else { "#/signin" };
    let p2p = rules::clean_p2p_id(p2p);
    let mut fp = rules::clean_fp(fp);
    let ways = ways_in(&candidates, &fp, false);
    let log = |line: &str| server::log(&shared.data, &format!("connect: {}", line));
    log(&format!("trying {} address(es): {} (certificate pin: {}, remote-access id: {})", candidates.len(), candidates.join(", "), if fp.is_empty() { "none" } else { "yes" }, if p2p.is_empty() { "none" } else { "yes" }));
    let https_skipped: Vec<&String> = candidates.iter().filter(|c| c.starts_with("https://") && !ways.iter().any(|(_, u)| &u == c)).collect();
    for c in &https_skipped {
        log(&format!("{}: skipped — no certificate fingerprint to check it against", c));
    }
    let mut reasons: Vec<(String, String)> = vec![];
    let mut found: Option<(Active, String)> = match anywhere::probe_ways_explain(&ways, "", Duration::from_secs(5)) {
        Ok((base, upstream, id)) => {
            log(&format!("{} answered (server {})", upstream, id));
            Some((Active { base, tunnel: false, upstream }, id))
        }
        Err(why) => {
            for (u, r) in &why {
                log(&format!("{}: {}", u, r));
            }
            reasons = why;
            None
        }
    };
    let mut tunnel_err = String::new();
    if found.is_none() && !p2p.is_empty() {
        log("no address answered; trying the connection from anywhere");
        match anywhere::open(&p2p, "") {
            Ok(base) => match anywhere::ping_detail(&base, Duration::from_secs(10)) {
                Ok(id) => found = Some((Active { base, tunnel: true, upstream: String::new() }, id)),
                Err(e) => tunnel_err = format!("the connection opened but the server didn't answer: {}", e),
            },
            Err(e) => tunnel_err = e,
        }
        if !tunnel_err.is_empty() {
            log(&format!("from anywhere: {}", tunnel_err));
        }
    }
    let (mut active, id) = match found {
        Some(f) => f,
        None => {
            let https_only = !candidates.is_empty() && candidates.iter().all(|c| c.starts_with("https://"));
            let detail: Vec<String> = reasons.iter().take(3).map(|(u, r)| format!("{} — {}", u, r)).collect();
            let detail = if detail.is_empty() { String::new() } else { format!(" What happened: {}.", detail.join("; ")) };
            let why = if !p2p.is_empty() {
                format!("Couldn't reach that device from here. Check that Nimbus is open on it and that it's online.{} From anywhere: {}.", detail, tunnel_err)
            } else if https_only && fp.is_empty() {
                "Couldn't check that device's security certificate. Connect with its pairing QR code or link (it carries the certificate), or use its home Wi-Fi address.".to_string()
            } else {
                format!("Couldn't reach that device. Check the address, that Nimbus is open there, and that \"home Wi-Fi\" is switched on in its Remote access settings.{}", detail)
            };
            log(&format!("failed: {}", why));
            let why = format!("{} (Full details: tray icon → Show log.)", why);
            return json!({"ok": false, "error": why, "event": "nimbus:connect-failed", "detail": {"message": why}});
        }
    };
    let state_v = http_get(&format!("{}/api/auth/state", active.base), None).and_then(|b| serde_json::from_str::<Value>(&b).ok());
    let name = state_v.as_ref().and_then(|v| v.get("server").and_then(|s| s.get("name")).and_then(|n| n.as_str()).map(|s| s.to_string())).unwrap_or_default();
    let learned = anywhere::learn(&active.base).unwrap_or_default();
    let (p2p, relay) = if learned.p2p.is_empty() { (p2p, String::new()) } else { (learned.p2p.clone(), learned.relay.clone()) };
    if fp.is_empty() {
        fp = learned.fp.clone();
    }
    let mut urls = candidates.clone();
    for u in &learned.urls {
        if !urls.contains(u) {
            urls.push(u.clone());
        }
    }
    // reached over plain http but the server has a pinned https address: move to it before the page loads
    if !active.tunnel && !active.upstream.starts_with("https://") && !fp.is_empty() {
        let tls: Vec<(String, String)> = ways_in(&urls, &fp, false).into_iter().filter(|(_, u)| u.starts_with("https://")).collect();
        if let Some((base, upstream, _)) = anywhere::probe_ways(&tls, &id, Duration::from_secs(3)) {
            active = Active { base, tunnel: false, upstream };
        }
    }
    if !active.tunnel {
        anywhere::close(); // a tunnel to a previous server is no longer needed
    }
    let base = active.base.clone();
    let secure = active.upstream.starts_with("https://");
    let mut inner = shared.inner.lock().unwrap();
    let url = if active.tunnel { candidates.first().cloned().unwrap_or_else(|| base.clone()) } else { active.upstream.clone() };
    inner.link = Some(Link { url, urls, name, id, p2p, relay, fp, secure });
    inner.active = Some(active);
    save_prefs(&shared.data, &inner);
    if !inner.also_serve {
        stop_local_server(shared, &mut inner);
    }
    write_state_file(shared, &inner);
    let state = state_json(shared, &inner);
    drop(inner);
    go(window, &format!("{}/{}", base, hash));
    json!({"ok": true, "state": state})
}

/// Move the window to another way into the same server (home address <-> tunnel), keeping the page and sign-in.
fn switch_to(shared: &Shared, window: &WebviewWindow, link_id: &str, new: Active) {
    let old = {
        let mut inner = shared.inner.lock().unwrap();
        match &inner.link {
            Some(l) if l.id == link_id => {}
            _ => return, // connected somewhere else meanwhile
        }
        if inner.active.as_ref() == Some(&new) {
            return;
        }
        let old = inner.active.replace(new.clone());
        if new.upstream.starts_with("https://") {
            if let Some(l) = inner.link.as_mut() {
                if !l.secure {
                    l.secure = true;
                    save_prefs(&shared.data, &inner);
                }
            }
        }
        write_state_file(shared, &inner);
        old
    };
    let page = window.url().ok();
    if let Some(o) = &old {
        carry_token(window, &o.base, &new.base);
    } else if let Some(p) = page.as_ref().and_then(|u| rules::origin_of(u.as_str())) {
        carry_token(window, &p, &new.base);
    }
    let frag = page.as_ref().and_then(|u| u.fragment().map(|f| f.to_string())).filter(|f| f.starts_with('/')).unwrap_or_else(|| "/".into());
    server::log(&shared.data, &format!("connection: now {} ({})", new.base, if new.tunnel { "anywhere".to_string() } else if new.upstream.starts_with("https://") { format!("home address {} over pinned https", new.upstream) } else { "home address".to_string() }));
    go(window, &format!("{}/#{}", new.base, frag));
}

/// The saved connection, looked for in the background while the "Connecting to …" screen shows: its home address
/// when one answers (2.5 s), else the tunnel. Found → the library loads; not found → the screen offers Try again /
/// Choose another server, and `watch_connection` keeps looking every 15 s.
fn connect_saved(app: AppHandle) {
    std::thread::spawn(move || {
        let Some(window) = app.get_webview_window("main") else { return };
        let shared = app.state::<Shared>();
        let Some(link) = shared.inner.lock().ok().and_then(|i| i.link.clone()) else { return };
        match resolve(&link, Duration::from_millis(2500)) {
            Some(a) => {
                carry_token(&window, &link.url, &a.base);
                switch_to(&shared, &window, &link.id, a);
            }
            None => {
                server::log(&shared.data, "connection: the connected device didn't answer at startup; trying again every 15 s");
                eval(&window, "window.__nimbusConnectFailed&&window.__nimbusConnectFailed()".into());
            }
        }
    });
}

/// Every 15 s while connected to another device: if the current way in stopped answering, find another (a home
/// address, else the tunnel); while on the tunnel, go back to a home address as soon as one answers. The tunnel
/// itself is left running, so a film already playing through it carries on.
fn watch_connection(app: AppHandle) {
    std::thread::spawn(move || {
        let mut fails = 0u32;
        loop {
            std::thread::sleep(Duration::from_secs(15));
            let Some(window) = app.get_webview_window("main") else { continue };
            let shared = app.state::<Shared>();
            let (link, active) = {
                let inner = shared.inner.lock().unwrap();
                (inner.link.clone(), inner.active.clone())
            };
            let Some(link) = link else {
                fails = 0;
                continue;
            };
            match &active {
                Some(a) if !a.tunnel => {
                    if anywhere::ping_id(&a.base, Duration::from_secs(4)).is_some() {
                        fails = 0;
                        // on a plain home address while the server also listens with its pinned certificate: move over
                        if !a.upstream.starts_with("https://") && !link.fp.is_empty() && !rules::plain_ok(&a.base) {
                            let tls: Vec<(String, String)> = ways_in(&link_candidates(&link), &link.fp, false).into_iter().filter(|(_, u)| u.starts_with("https://")).collect();
                            if let Some((base, upstream, _)) = anywhere::probe_ways(&tls, &link.id, Duration::from_secs(2)) {
                                switch_to(&shared, &window, &link.id, Active { base, tunnel: false, upstream });
                            }
                        }
                        continue;
                    }
                    fails += 1;
                    if fails < 2 {
                        continue;
                    }
                }
                Some(_) => {
                    let ways = ways_in(&link_candidates(&link), &link.fp, link.secure);
                    if let Some((base, upstream, _)) = anywhere::probe_ways(&ways, &link.id, Duration::from_secs(2)) {
                        switch_to(&shared, &window, &link.id, Active { base, tunnel: false, upstream });
                    }
                    continue;
                }
                None => {}
            }
            if let Some(new) = resolve(&link, Duration::from_secs(3)) {
                fails = 0;
                switch_to(&shared, &window, &link.id, new);
            }
        }
    });
}

/// Back to this computer's own library.
fn disconnect(shared: &Shared, window: &WebviewWindow, sign_out: bool) -> Value {
    let mut inner = shared.inner.lock().unwrap();
    if let (true, Some(l)) = (sign_out, inner.link.clone()) {
        let base = inner.active.as_ref().map(|a| a.base.clone()).unwrap_or_else(|| l.url.clone());
        if let Some(t) = token_for(window, &base).or_else(|| token_for(window, &l.url)) {
            let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(6)).build();
            let _ = agent.post(&format!("{}/api/auth/logout", base)).set("Authorization", &format!("Bearer {}", t)).set("Content-Type", "application/json").send_string("{}");
        }
    }
    inner.link = None;
    inner.active = None;
    save_prefs(&shared.data, &inner);
    anywhere::close();
    let up = ensure_local_server(shared, &mut inner);
    write_state_file(shared, &inner);
    let state = state_json(shared, &inner);
    let target = local_origin(&inner);
    drop(inner);
    match target {
        Some(o) if up => {
            go(window, &format!("{}/", o));
            json!({"ok": true, "state": state})
        }
        _ => json!({"ok": false, "state": state, "error": "Nimbus couldn't start its own library on this computer. Details are in logs/desktop.log in the Nimbus data folder."}),
    }
}

/// One path segment, percent-encoded the way a URL needs it.
fn enc_segment(p: &str) -> String {
    let mut u = match tauri::Url::parse("http://x/") {
        Ok(u) => u,
        Err(_) => return String::new(),
    };
    if let Ok(mut segs) = u.path_segments_mut() {
        segs.push(p);
    }
    u.path().trim_start_matches('/').to_string()
}

fn play(app: &AppHandle, shared: &Shared, window: &WebviewWindow, page: &str, msg: &Value) -> Value {
    let mpv = match &shared.mpv {
        Some(m) => m.clone(),
        None => return json!({"ok": false, "error": "mpv isn't installed"}),
    };
    let mut req = match player::parse_request(msg) {
        Some(r) => r,
        None => return json!({"ok": false, "error": "Nothing to play"}),
    };
    let (ctl_tx, ctl_rx) = std::sync::mpsc::channel();
    let (trusted_now, link, stop) = {
        let mut inner = shared.inner.lock().unwrap();
        inner.player_stop.store(true, Ordering::SeqCst); // close a player that is still open
        inner.player_stop = Arc::new(AtomicBool::new(false));
        if inner.party_watch {
            let _ = ctl_tx.send(player::Control::Party("watch".into(), Value::Bool(true)));
        }
        inner.player_ctl = Some(ctl_tx);
        let base = inner.active.as_ref().map(|a| a.base.clone()).or_else(|| inner.link.as_ref().map(|l| l.url.clone()));
        (trusted(&inner), base, inner.player_stop.clone())
    };
    let origin = rules::origin_of(page).unwrap_or_default();
    for it in req.items.iter_mut() {
        if it.url.is_empty() {
            let enc: Vec<String> = it.path.split('/').map(enc_segment).collect();
            it.url = format!("{}/media/{}", origin, enc.join("/"));
        } else if it.url.starts_with('/') {
            it.url = format!("{}{}", origin, it.url);
        }
        it.subs.retain(|(u, _)| player::playable_url(u, &trusted_now));
    }
    if req.items.iter().any(|it| !player::playable_url(&it.url, &trusted_now)) {
        return json!({"ok": false, "error": "That address isn't part of this Nimbus library"});
    }
    req.origin = origin.clone();
    req.token = token_for(window, &origin).or_else(|| link.as_ref().and_then(|b| token_for(window, b)));
    if let (Ok(pos), Ok(size)) = (window.outer_position(), window.outer_size()) {
        req.geometry = Some((size.width, size.height, pos.x, pos.y));
    }
    req.fullscreen = window.is_fullscreen().unwrap_or(false);
    let data = shared.data.clone();
    let conf = shared.conf.clone();
    let win = window.clone();
    let win2 = window.clone();
    let win3 = window.clone();
    let win4 = window.clone();
    let _ = app;
    std::thread::spawn(move || {
        let report = |p: player::Progress| {
            let payload = json!({"id": p.item.id, "path": p.item.path, "titleId": p.title_id, "position": p.position, "duration": p.duration, "event": p.event});
            let mut js = format!("(function(){{var N=window.NimbusNative;if(N&&typeof N.onProgress==='function')N.onProgress({});", payload);
            if p.event == "closed" {
                js.push_str(&format!("if(N&&typeof N.onClosed==='function')N.onClosed({});", json!({"titleId": p.title_id, "path": p.item.path})));
            }
            js.push_str("})()");
            let _ = win.eval(&js);
        };
        let failed = |why: &str| {
            let _ = win2.eval(&format!("(function(){{var N=window.NimbusNative;if(N&&typeof N.onFailed==='function')N.onFailed({});}})()", json!({"message": why})));
        };
        let setting = |k: &str, v: &str| {
            let key = format!("nimbus.{}", k); // web Settings (upscale.js) keeps these as nimbus.upscale.*
            let _ = win3.eval(&format!("try{{localStorage.setItem({},{})}}catch(e){{}}", rules::js_str(&key), rules::js_str(v)));
        };
        let party = |v: Value| {
            let _ = win4.eval(&format!("window.NimbusNativePlayer&&NimbusNativePlayer.onState({})", v));
        };
        player::run(&mpv, &conf, &data, req, stop, ctl_rx, &report, &failed, &setting, &party);
    });
    json!({"ok": true})
}

/// Every message from a Nimbus page arrives here (js/init.js → `invoke("bridge", {msg})`).
#[tauri::command(async)]
fn bridge(app: AppHandle, window: WebviewWindow, msg: Value) -> Value {
    let shared = app.state::<Shared>();
    let shared: &Shared = &shared;
    let page = window.url().map(|u| u.to_string()).unwrap_or_default();
    let bundled = rules::is_bundled_page(&page);
    let (ok_origin, on_local) = {
        let inner = shared.inner.lock().unwrap();
        (rules::origin_allowed(&page, &trusted(&inner)), inner.link.is_none() && local_origin(&inner).map(|o| rules::origin_allowed(&page, &[o])).unwrap_or(false))
    };
    if !ok_origin && !bundled {
        return json!({"ok": false, "error": "This page may not talk to the Nimbus app"});
    }
    let action = msg.get("action").and_then(|a| a.as_str()).unwrap_or("");
    let text = |k: &str| msg.get(k).and_then(|x| x.as_str()).unwrap_or("").to_string();
    match action {
        "ready" => {
            show_main_once(&app);
            json!({"ok": true})
        }
        "hello" => {
            server::log(&shared.data, &format!("bridge: hello from {}", rules::origin_of(&page).unwrap_or_else(|| "the start page".into())));
            let inner = shared.inner.lock().unwrap();
            json!({"ok": true, "state": state_json(shared, &inner)})
        }
        "log" => {
            server::log(&shared.data, &format!("page: {}", text("message").chars().take(2000).collect::<String>()));
            json!({"ok": true})
        }
        "openExternal" | "openLink" => match rules::safe_web_link(&text("url")) {
            Some(u) => json!({"ok": app.opener().open_url(u, None::<&str>).is_ok()}),
            None => json!({"ok": false, "error": "Only web links can be opened"}),
        },
        "openMagnet" => {
            let m = if text("url").is_empty() { text("magnet") } else { text("url") };
            if !bundled && rules::safe_magnet(&m) {
                json!({"ok": app.opener().open_url(m, None::<&str>).is_ok()})
            } else {
                json!({"ok": false, "error": "That isn't a magnet link"})
            }
        }
        "revealInFinder" => {
            // only for this computer's own library, never at the request of another server's pages
            let p = PathBuf::from(text("path"));
            if on_local && p.is_absolute() && p.exists() {
                json!({"ok": app.opener().reveal_item_in_dir(&p).is_ok()})
            } else {
                json!({"ok": false})
            }
        }
        "play" if !bundled => play(&app, shared, &window, &page, &msg),
        // watch party (party.js): the mpv player stays in use and is kept in sync from the page
        "partyCmd" if !bundled => {
            let cmd = text("cmd");
            let v = msg.get("value").cloned().unwrap_or(Value::Null);
            let mut inner = shared.inner.lock().unwrap();
            if cmd == "watch" {
                inner.party_watch = v.as_bool().unwrap_or(false);
            }
            let sent = inner.player_ctl.as_ref().map(|t| t.send(player::Control::Party(cmd, v)).is_ok()).unwrap_or(false);
            json!({"ok": sent})
        }
        // the upscaling settings changed in Settings while a film plays: apply them live
        "playerUpscale" if !bundled => {
            let u = msg.get("upscale").cloned().unwrap_or(Value::Null);
            let inner = shared.inner.lock().unwrap();
            let sent = u.is_object() && inner.player_ctl.as_ref().map(|t| t.send(player::Control::Upscale(u)).is_ok()).unwrap_or(false);
            json!({"ok": sent})
        }
        // shader files (by name, from the bundled mpv/shaders folder only) — the hook for upscaling presets
        "playerShaders" if !bundled => {
            let dir = shared.conf.dir.as_ref().map(|d| d.join("shaders"));
            let names: Vec<String> = msg.get("shaders").and_then(|a| a.as_array()).map(|a| a.iter().filter_map(|x| x.as_str().map(|s| s.to_string())).collect()).unwrap_or_default();
            let files: Option<Vec<String>> = dir.map(|d| {
                names.iter().filter(|n| rules::plain_file_name(n)).map(|n| d.join(n)).filter(|p| p.is_file()).map(|p| p.to_string_lossy().to_string()).collect()
            });
            let inner = shared.inner.lock().unwrap();
            match (files, inner.player_ctl.as_ref()) {
                (Some(f), Some(t)) if f.len() == names.len() => json!({"ok": t.send(player::Control::Shaders(f)).is_ok()}),
                _ => json!({"ok": false, "error": "Those shaders aren't part of this app"}),
            }
        }
        "connectServer" => {
            let mut c: Vec<String> = Vec::new();
            c.extend(rules::server_base(&text("url")));
            if let Some(a) = msg.get("urls").and_then(|a| a.as_array()) {
                c.extend(a.iter().filter_map(|x| x.as_str()).filter_map(rules::server_base).take(6));
            }
            if c.is_empty() {
                return json!({"ok": false, "error": "That doesn't look like an address", "event": "nimbus:connect-failed"});
            }
            connect(shared, &window, c, &text("hash"), &text("p2p"), &text("fp"))
        }
        // just the 9-digit pairing code: find the server from its published record, then reach it from anywhere
        "connectCode" => {
            let digits: String = text("code").chars().filter(|c| c.is_ascii_digit()).collect();
            if digits.len() != 9 {
                let e = "A pairing code has 9 digits.";
                return json!({"ok": false, "error": e, "event": "nimbus:connect-failed", "detail": {"message": e}});
            }
            match anywhere::lookup_code(&digits) {
                Ok(id) => connect(shared, &window, vec![], &format!("#/pair?c={}", digits), &id, ""),
                Err(e) => json!({"ok": false, "error": e, "event": "nimbus:connect-failed", "detail": {"message": e}}),
            }
        }
        "pairLink" => match rules::parse_pair_link(&text("link")) {
            Some(p) => {
                let hash = if p.code.len() == 6 || p.code.len() == 9 { format!("#/pair?c={}", p.code) } else { "#/signin".to_string() };
                connect(shared, &window, p.urls, &hash, &p.p2p, &p.fingerprint)
            }
            None => json!({"ok": false, "error": "That isn't a Nimbus pairing link", "event": "nimbus:connect-failed"}),
        },
        "switchServer" => disconnect(shared, &window, false),
        // the "Connecting to …" screen: look again now
        "retryConnect" if bundled => {
            connect_saved(app.clone());
            json!({"ok": true})
        }
        "signOutDevice" => disconnect(shared, &window, true),
        "alsoServe" => {
            let on = msg.get("on").and_then(|x| x.as_bool()).unwrap_or(false);
            let mut inner = shared.inner.lock().unwrap();
            inner.also_serve = on;
            save_prefs(&shared.data, &inner);
            if inner.link.is_some() {
                if on {
                    ensure_local_server(shared, &mut inner);
                } else {
                    stop_local_server(shared, &mut inner);
                }
            }
            json!({"ok": true, "state": state_json(shared, &inner)})
        }
        "getLoginItem" => json!({"ok": true, "on": app.autolaunch().is_enabled().unwrap_or(false)}),
        "setLoginItem" => {
            let on = msg.get("on").and_then(|x| x.as_bool()).unwrap_or(false);
            let r = if on { app.autolaunch().enable() } else { app.autolaunch().disable() };
            json!({"ok": r.is_ok(), "on": app.autolaunch().is_enabled().unwrap_or(false)})
        }
        // accepted and ignored in this version (see README: no sleep guard, no Wi-Fi discovery, no QR camera)
        "glass" => {
            // glass.js: the Transparent appearance (this device). Saved for the next start; the system blur follows at once.
            let g = glass::from_value(&msg, glass::load(&shared.data));
            glass::save(&shared.data, &g);
            glass::apply_effects(&window, &g);
            json!({"ok": true, "event": "nimbus:glass", "detail": glass::host_info(&g, GLASS_WINDOW.load(Ordering::Relaxed))})
        }
        "playback" | "theme" | "browseServers" | "scanPairQR" => json!({"ok": true}),
        _ => json!({"ok": false, "error": "Unknown action"}),
    }
}

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

/// `nimbus://pair?…` given on the command line (how Windows and Linux deliver links to a running app).
fn handle_args(app: &AppHandle, args: &[String]) {
    if let Some(link) = args.iter().find(|a| a.starts_with("nimbus://")) {
        if let (Some(p), Some(w)) = (rules::parse_pair_link(link), app.get_webview_window("main")) {
            let shared = app.state::<Shared>();
            let hash = if p.code.len() == 6 { format!("#/pair?c={}", p.code) } else { "#/signin".to_string() };
            let r = connect(&shared, &w, p.urls, &hash, &p.p2p, &p.fingerprint);
            if r.get("ok").and_then(|x| x.as_bool()) != Some(true) {
                let why = r.get("error").and_then(|x| x.as_str()).unwrap_or("Couldn't connect").to_string();
                eval(&w, format!("window.__nimbusDesktopToast&&window.__nimbusDesktopToast({},null,null)", rules::js_str(&why)));
            }
        }
    }
}

fn check_updates(app: AppHandle, tell_when_current: bool) {
    std::thread::spawn(move || {
        if !tell_when_current {
            std::thread::sleep(Duration::from_secs(25));
        }
        let latest = http_get(RELEASES_API, None).and_then(|b| serde_json::from_str::<Value>(&b).ok()).and_then(|v| v.get("tag_name").and_then(|t| t.as_str()).map(|s| s.to_string()));
        let w = match app.get_webview_window("main") {
            Some(w) => w,
            None => return,
        };
        match latest {
            Some(tag) if rules::is_newer(&tag, VERSION) => {
                let text = format!("Nimbus {} is available (you have {}).", tag.trim_start_matches('v'), VERSION);
                eval(&w, format!("window.__nimbusDesktopToast&&window.__nimbusDesktopToast({},'Download',{})", rules::js_str(&text), rules::js_str(RELEASES_PAGE)));
            }
            Some(_) if tell_when_current => eval(&w, format!("window.__nimbusDesktopToast&&window.__nimbusDesktopToast({},null,null)", rules::js_str(&format!("You have the latest Nimbus ({}).", VERSION)))),
            None if tell_when_current => eval(&w, format!("window.__nimbusDesktopToast&&window.__nimbusDesktopToast({},'Open page',{})", rules::js_str("Couldn't check for updates just now."), rules::js_str(RELEASES_PAGE))),
            _ => {}
        }
    });
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "Open Nimbus", true, None::<&str>)?;
    let login = CheckMenuItem::with_id(app, "login", "Open at login", true, app.autolaunch().is_enabled().unwrap_or(false), None::<&str>)?;
    let connect_item = MenuItem::with_id(app, "connect", "Connect to a Device…", true, None::<&str>)?;
    let updates = MenuItem::with_id(app, "updates", "Check for Updates…", true, None::<&str>)?;
    let showlog = MenuItem::with_id(app, "log", "Show log", true, None::<&str>)?;
    let sep = PredefinedMenuItem::separator(app)?;
    let sep2 = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, "quit", "Quit Nimbus", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &connect_item, &sep, &login, &updates, &showlog, &sep2, &quit])?;
    let mut tray = TrayIconBuilder::with_id("nimbus").tooltip("Nimbus").menu(&menu);
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.on_menu_event(move |app, event| match event.id.as_ref() {
        "open" => show_main(app),
        "connect" => {
            show_main(app);
            if let Some(w) = app.get_webview_window("main") {
                eval(&w, "if(location.protocol.indexOf('http')===0&&location.hostname!=='tauri.localhost')location.hash='#/account'".to_string());
            }
        }
        "login" => {
            let on = app.autolaunch().is_enabled().unwrap_or(false);
            let _ = if on { app.autolaunch().disable() } else { app.autolaunch().enable() };
            let _ = login.set_checked(app.autolaunch().is_enabled().unwrap_or(false));
        }
        "updates" => {
            show_main(app);
            check_updates(app.clone(), true);
        }
        "log" => {
            let f = server::data_dir().join("logs").join("desktop.log");
            if !f.exists() {
                server::log(&server::data_dir(), "log opened from the tray");
            }
            let _ = tauri_plugin_opener::open_path(f.to_string_lossy().to_string(), None::<&str>);
        }
        "quit" => app.exit(0),
        _ => {}
    })
    .on_tray_icon_event(|tray, event| {
        if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event {
            show_main(tray.app_handle());
        }
    })
    .build(app)?;
    Ok(())
}

/// `Nimbus --diagnose <address or nimbus://pair link> [--no-tunnel]`: check every step of connecting to another Nimbus
/// device without opening a window, print what happened and keep it in logs/connect-check.txt. Exit code 0 = it works.
fn diagnose(target: &str, tunnel: bool) -> i32 {
    let data = server::data_dir();
    let mut out: Vec<String> = vec![format!("Nimbus desktop {} — connection check for {}", VERSION, target)];
    let (cands, mut fp, p2p) = if target.starts_with("nimbus://") {
        match rules::parse_pair_link(target) {
            Some(p) => (p.urls, rules::clean_fp(&p.fingerprint), rules::clean_p2p_id(&p.p2p)),
            None => {
                out.push("FAIL: that isn't a Nimbus pairing link".into());
                return finish_diag(&data, out, 1);
            }
        }
    } else {
        match rules::server_base(target) {
            Some(b) => (vec![b], String::new(), String::new()),
            None => {
                out.push("FAIL: that doesn't look like an address".into());
                return finish_diag(&data, out, 1);
            }
        }
    };
    out.push(format!("addresses: {}", cands.join(", ")));
    let ways = ways_in(&cands, &fp, false);
    let mut ok: Option<(String, String)> = None;
    match anywhere::probe_ways_explain(&ways, "", Duration::from_secs(6)) {
        Ok((base, upstream, id)) => {
            out.push(format!("ok: {} answered as server {}", upstream, id));
            ok = Some((base, upstream));
        }
        Err(why) => {
            for (u, r) in why {
                out.push(format!("no: {} — {}", u, r));
            }
        }
    }
    if let Some((base, upstream)) = &ok {
        match anywhere::learn(base) {
            Some(l) => {
                out.push(format!("auth/state: certificate pin {}, https addresses {}, remote-access id {}", if l.fp.is_empty() { "missing" } else { "present" },
                    l.urls.iter().filter(|u| u.starts_with("https://")).count(), if l.p2p.is_empty() { "missing" } else { "present" }));
                if fp.is_empty() {
                    fp = l.fp.clone();
                }
                if !upstream.starts_with("https://") && !fp.is_empty() {
                    let tls: Vec<(String, String)> = ways_in(&l.urls, &fp, false).into_iter().filter(|(_, u)| u.starts_with("https://")).collect();
                    match anywhere::probe_ways_explain(&tls, "", Duration::from_secs(4)) {
                        Ok((_, u, _)) => out.push(format!("ok: encrypted home connection works ({})", u)),
                        Err(why) => {
                            for (u, r) in why {
                                out.push(format!("warn: {} — {} (plain home connection still works)", u, r));
                            }
                        }
                    }
                }
            }
            None => out.push("warn: the server answered /api/ping but not /api/auth/state — it may need updating".into()),
        }
    }
    if ok.is_none() && tunnel && !p2p.is_empty() {
        match anywhere::open(&p2p, "").and_then(|b| anywhere::ping_detail(&b, Duration::from_secs(10))) {
            Ok(id) => {
                out.push(format!("ok: reached server {} from anywhere (tunnel)", id));
                ok = Some((String::new(), String::new()));
            }
            Err(e) => out.push(format!("no: from anywhere — {}", e)),
        }
    }
    let code = if ok.is_some() { 0 } else { 1 };
    out.push(if code == 0 { "RESULT: OK".into() } else { "RESULT: FAILED".into() });
    finish_diag(&data, out, code)
}

fn finish_diag(data: &Path, out: Vec<String>, code: i32) -> i32 {
    let text = out.join("\n");
    println!("{}", text);
    let _ = std::fs::create_dir_all(data.join("logs"));
    let _ = std::fs::write(data.join("logs").join("connect-check.txt"), format!("{}\n", text));
    for l in &out {
        server::log(data, &format!("diagnose: {}", l));
    }
    code
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if let Some(i) = args.iter().position(|a| a == "--diagnose") {
        let target = args.get(i + 1).cloned().unwrap_or_default();
        std::process::exit(diagnose(&target, !args.iter().any(|a| a == "--no-tunnel")));
    }
    let background = args.iter().any(|a| a == "--background");
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, argv, _cwd| {
            show_main(app);
            handle_args(app, &argv);
        }))
        .plugin(tauri_plugin_autostart::init(tauri_plugin_autostart::MacosLauncher::LaunchAgent, Some(vec!["--background"])))
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_deep_link::init())
        .invoke_handler(tauri::generate_handler![bridge])
        .setup(move |app| {
            netperm::request();   // watch parties: the network prompt now, not mid-party
            let handle = app.handle().clone();
            let data = server::data_dir();
            let _ = std::fs::create_dir_all(&data);
            let resources = app.path().resource_dir().unwrap_or_else(|_| PathBuf::from("."));
            server::log(&data, &format!("Nimbus desktop {} (build {}) starting; resources at {}", VERSION, BUILD_ID, resources.display()));
            let (link, also_serve) = load_prefs(&data);
            let shared = Shared {
                mpv: player::find_mpv(&resources),
                conf: player::find_conf(&resources),
                data,
                resources,
                tray: AtomicBool::new(false),
                inner: Mutex::new(Inner { server: None, link, active: None, also_serve, player_stop: Arc::new(AtomicBool::new(false)), player_ctl: None, party_watch: false }),
            };
            let (script, target) = {
                let mut inner = shared.inner.lock().unwrap();
                if inner.link.is_none() || inner.also_serve {
                    ensure_local_server(&shared, &mut inner);
                }
                // a saved connection is looked for AFTER the window is up (it can take up to ~35 s through the
                // tunnel): the window opens at once on the "Connecting to …" screen (ui/index.html?connecting=1)
                write_state_file(&shared, &inner);
                let target = match &inner.link {
                    Some(_) => None,
                    None => local_origin(&inner).map(|o| format!("{}/", o)),
                };
                (init_script(&shared, &inner), target)
            };
            let connecting = shared.inner.lock().map(|i| i.link.is_some()).unwrap_or(false);
            let url = match target.as_deref().and_then(|t| tauri::Url::parse(t).ok()) {
                Some(u) => WebviewUrl::External(u),
                None if connecting => WebviewUrl::App("index.html?connecting=1".into()),
                None => WebviewUrl::App("index.html".into()),
            };
            app.manage(shared);
            {
                // "Keep this device awake": ask this computer's own server every 20 s and hold a system sleep lock (awake.rs)
                let h = handle.clone();
                awake::start(move || h.state::<Shared>().inner.lock().ok().and_then(|inner| local_origin(&inner)));
            }
            let nav = handle.clone();
            // Transparent appearance (glass.rs): a window can only be see-through if it is created that way
            let glass_now = glass::load(&server::data_dir());
            let see_through = glass_now.on && glass::supported();
            GLASS_WINDOW.store(see_through, Ordering::Relaxed);
            let win = WebviewWindowBuilder::new(app, "main", url)
                // The window only ever shows the start page, this computer's server or the connected server. A
                // script, form or redirect trying to take it to any other site is refused (links to other sites go
                // through the bridge's openExternal into the normal browser). Trailers are iframes from YouTube.
                .on_navigation(move |u| {
                    let trusted_now = nav.try_state::<Shared>().and_then(|sh| sh.inner.lock().ok().map(|i| trusted(&i))).unwrap_or_default();
                    let ok = rules::navigation_allowed(u.as_str(), &trusted_now);
                    if !ok {
                        if let Some(sh) = nav.try_state::<Shared>() {
                            server::log(&sh.data, &format!("navigation refused: {}", rules::origin_of(u.as_str()).unwrap_or_else(|| u.scheme().to_string())));
                        }
                    }
                    ok
                })
                .title("Nimbus")
                .inner_size(1440.0, 900.0)
                .min_inner_size(820.0, 560.0)
                .visible(false)
                .initialization_script(&script)
                .transparent(see_through)
                .background_color(if see_through { tauri::window::Color(0, 0, 0, 0) } else { tauri::window::Color(11, 13, 18, 255) })
                .build()?;
            if background {
                WINDOW_SHOWN.store(true, Ordering::SeqCst);   // started hidden at login: stays in the tray
            } else {
                let h = handle.clone();
                std::thread::spawn(move || {
                    std::thread::sleep(Duration::from_secs(2));
                    show_main_once(&h);
                });
            }
            glass::apply_effects(&win, &glass_now);
            // never open larger than the screen (small laptops, 1024x768 virtual machines)
            if let Ok(Some(m)) = win.current_monitor() {
                let sf = m.scale_factor().max(0.5);
                let (mw, mh) = (m.size().width as f64 / sf, m.size().height as f64 / sf);
                if mw < 1480.0 || mh < 960.0 {
                    let _ = win.set_size(tauri::LogicalSize::new((mw - 40.0).clamp(820.0, 1440.0), (mh - 90.0).clamp(560.0, 900.0)));
                    let _ = win.center();
                }
            }
            let tray_ok = build_tray(&handle).is_ok();
            handle.state::<Shared>().tray.store(tray_ok, Ordering::SeqCst);
            let h2 = handle.clone();
            let w2 = win.clone();
            win.on_window_event(move |event| {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    // with a tray icon, closing the window keeps Nimbus sharing in the background (Quit is in the tray)
                    if h2.state::<Shared>().tray.load(Ordering::SeqCst) {
                        api.prevent_close();
                        let _ = w2.hide();
                    }
                }
            });
            #[cfg(target_os = "linux")]
            {
                use tauri_plugin_deep_link::DeepLinkExt as _;
                let _ = app.deep_link().register_all();
            }
            let startup_args: Vec<String> = std::env::args().collect();
            let h3 = handle.clone();
            std::thread::spawn(move || {
                std::thread::sleep(Duration::from_secs(2));
                handle_args(&h3, &startup_args);
            });
            if connecting {
                connect_saved(handle.clone());
            }
            watch_connection(handle.clone());
            check_updates(handle, false);
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Nimbus could not start");
    app.run(|app, event| {
        if let RunEvent::Exit = event {
            let shared = app.state::<Shared>();
            let mut inner = shared.inner.lock().unwrap();
            inner.player_stop.store(true, Ordering::SeqCst);
            stop_local_server(&shared, &mut inner);
        }
    });
}
