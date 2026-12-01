//! Nimbus for Windows and Linux: a Tauri window around the same web UI the Mac app shows, with the Nimbus server
//! running beside it, a tray icon, and mpv for playback. Architecture and limits: ../README.md.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod awake;
mod player;
mod rules;
mod server;

use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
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
}

struct Inner {
    server: Option<server::Running>,
    link: Option<Link>,
    also_serve: bool,
    player_stop: Arc<AtomicBool>,
}

struct Shared {
    data: PathBuf,
    resources: PathBuf,
    mpv: Option<PathBuf>,
    tray: AtomicBool,
    inner: Mutex<Inner>,
}

fn load_prefs(data: &Path) -> (Option<Link>, bool) {
    let v: Value = std::fs::read_to_string(data.join("desktop.json")).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or(Value::Null);
    let link = v.get("link").and_then(|l| {
        let url = rules::server_base(l.get("url")?.as_str()?)?;
        let urls = l.get("urls").and_then(|a| a.as_array()).map(|a| a.iter().filter_map(|x| x.as_str()).filter_map(rules::server_base).collect()).unwrap_or_default();
        Some(Link { url, urls, name: l.get("name").and_then(|x| x.as_str()).unwrap_or("").to_string(), id: l.get("id").and_then(|x| x.as_str()).unwrap_or("").to_string() })
    });
    (link, v.get("alsoServe").and_then(|x| x.as_bool()).unwrap_or(false))
}

fn save_prefs(data: &Path, inner: &Inner) {
    let link = inner.link.as_ref().map(|l| json!({"url": l.url, "urls": l.urls, "name": l.name, "id": l.id}));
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
        Some(l) => json!({"mode": "client", "server": if l.name.is_empty() { l.url.clone() } else { l.name.clone() }, "url": l.url, "pinned": false}),
        None => json!({"mode": "server"}),
    };
    json!({
        "platform": if cfg!(windows) { "windows" } else { "linux" },
        "version": VERSION,
        "mpv": shared.mpv.is_some(),
        "nativePlayer": shared.mpv.is_some(),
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
        "connectedTo": inner.link.as_ref().map(|l| l.url.clone()),
    });
    let _ = std::fs::write(shared.data.join("desktop-state.json"), v.to_string());
}

/// Connect this app to another Nimbus device. Only addresses that answer `/api/ping` like a Nimbus server are saved.
fn connect(shared: &Shared, window: &WebviewWindow, candidates: Vec<String>, hash: &str) -> Value {
    let hash = if hash.starts_with("#/") && hash.len() < 300 && !hash.chars().any(|c| c.is_control()) { hash } else { "#/signin" };
    let mut found: Option<(String, String)> = None;
    for base in &candidates {
        if let Some(body) = http_get(&format!("{}/api/ping", base), None) {
            if let Ok(v) = serde_json::from_str::<Value>(&body) {
                if let Some(id) = v.get("id").and_then(|x| x.as_str()) {
                    found = Some((base.clone(), id.to_string()));
                    break;
                }
            }
        }
    }
    let (base, id) = match found {
        Some(f) => f,
        None => {
            let https = candidates.iter().any(|c| c.starts_with("https://"));
            let why = if https {
                "Couldn't reach that device. This version can't yet connect to a device that uses its own security certificate (port forwarding); use its home Wi-Fi or Tailscale address for now."
            } else {
                "Couldn't reach that device. Check the address, that Nimbus is open there, and that \"home Wi-Fi\" is switched on in its Remote access settings."
            };
            return json!({"ok": false, "error": why, "event": "nimbus:connect-failed", "detail": {"message": why}});
        }
    };
    let name = http_get(&format!("{}/api/auth/state", base), None)
        .and_then(|b| serde_json::from_str::<Value>(&b).ok())
        .and_then(|v| v.get("server").and_then(|s| s.get("name")).and_then(|n| n.as_str()).map(|s| s.to_string()))
        .unwrap_or_default();
    let mut inner = shared.inner.lock().unwrap();
    inner.link = Some(Link { url: base.clone(), urls: candidates, name, id });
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

/// Back to this computer's own library.
fn disconnect(shared: &Shared, window: &WebviewWindow, sign_out: bool) -> Value {
    let mut inner = shared.inner.lock().unwrap();
    if let (true, Some(l)) = (sign_out, inner.link.clone()) {
        if let Some(t) = token_for(window, &l.url) {
            let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(6)).build();
            let _ = agent.post(&format!("{}/api/auth/logout", l.url)).set("Authorization", &format!("Bearer {}", t)).set("Content-Type", "application/json").send_string("{}");
        }
    }
    inner.link = None;
    save_prefs(&shared.data, &inner);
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
    let (trusted_now, link, stop) = {
        let mut inner = shared.inner.lock().unwrap();
        inner.player_stop.store(true, Ordering::SeqCst); // close a player that is still open
        inner.player_stop = Arc::new(AtomicBool::new(false));
        (trusted(&inner), inner.link.clone(), inner.player_stop.clone())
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
    if let Some(l) = &link {
        req.token = token_for(window, &l.url);
    }
    if let (Ok(pos), Ok(size)) = (window.outer_position(), window.outer_size()) {
        req.geometry = Some((size.width, size.height, pos.x, pos.y));
    }
    let data = shared.data.clone();
    let win = window.clone();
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
        player::run(&mpv, &data, req, stop, &report);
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
        "connectServer" => {
            let mut c: Vec<String> = Vec::new();
            c.extend(rules::server_base(&text("url")));
            if let Some(a) = msg.get("urls").and_then(|a| a.as_array()) {
                c.extend(a.iter().filter_map(|x| x.as_str()).filter_map(rules::server_base).take(6));
            }
            if c.is_empty() {
                return json!({"ok": false, "error": "That doesn't look like an address", "event": "nimbus:connect-failed"});
            }
            connect(shared, &window, c, &text("hash"))
        }
        "pairLink" => match rules::parse_pair_link(&text("link")) {
            Some(p) => {
                let hash = if p.code.len() == 6 { format!("#/pair?c={}", p.code) } else { "#/signin".to_string() };
                connect(shared, &window, p.urls, &hash)
            }
            None => json!({"ok": false, "error": "That isn't a Nimbus pairing link", "event": "nimbus:connect-failed"}),
        },
        "switchServer" => disconnect(shared, &window, false),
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
            let r = connect(&shared, &w, p.urls, &hash);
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
    let sep = PredefinedMenuItem::separator(app)?;
    let sep2 = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, "quit", "Quit Nimbus", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &connect_item, &sep, &login, &updates, &sep2, &quit])?;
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

fn main() {
    let args: Vec<String> = std::env::args().collect();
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
            let handle = app.handle().clone();
            let data = server::data_dir();
            let _ = std::fs::create_dir_all(&data);
            let resources = app.path().resource_dir().unwrap_or_else(|_| PathBuf::from("."));
            server::log(&data, &format!("Nimbus desktop {} (build {}) starting; resources at {}", VERSION, BUILD_ID, resources.display()));
            let (link, also_serve) = load_prefs(&data);
            let shared = Shared {
                mpv: player::find_mpv(&resources),
                data,
                resources,
                tray: AtomicBool::new(false),
                inner: Mutex::new(Inner { server: None, link, also_serve, player_stop: Arc::new(AtomicBool::new(false)) }),
            };
            let (script, target) = {
                let mut inner = shared.inner.lock().unwrap();
                if inner.link.is_none() || inner.also_serve {
                    ensure_local_server(&shared, &mut inner);
                }
                write_state_file(&shared, &inner);
                let target = match &inner.link {
                    Some(l) => Some(format!("{}/", l.url)),
                    None => local_origin(&inner).map(|o| format!("{}/", o)),
                };
                (init_script(&shared, &inner), target)
            };
            let url = match target.as_deref().and_then(|t| tauri::Url::parse(t).ok()) {
                Some(u) => WebviewUrl::External(u),
                None => WebviewUrl::App("index.html".into()),
            };
            app.manage(shared);
            {
                // "Keep this device awake": ask this computer's own server every 20 s and hold a system sleep lock (awake.rs)
                let h = handle.clone();
                awake::start(move || h.state::<Shared>().inner.lock().ok().and_then(|inner| local_origin(&inner)));
            }
            let win = WebviewWindowBuilder::new(app, "main", url)
                .title("Nimbus")
                .inner_size(1440.0, 900.0)
                .min_inner_size(820.0, 560.0)
                .visible(!background)
                .initialization_script(&script)
                .build()?;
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
