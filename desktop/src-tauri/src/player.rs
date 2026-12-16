//! Native playback on Windows and Linux: mpv in a borderless window over the Nimbus window, with the uosc control bar
//! and `mpv/scripts/nimbus.lua` (Quality / Episodes / Skip intro / Next episode / subtitle style / upscaling).
//!
//! One mpv per play request, started idle, driven over its JSON IPC (a unix socket on Linux, a named pipe on Windows).
//! Two IPC connections: one for commands and their answers, one only read by a thread for the script's messages
//! (`script-message nimbus-*` arrives as a `client-message` event on every connection). Two connections because a
//! Windows pipe handle can't be read and written at the same time from two threads.
//!
//! Quality (same rules as the Mac player and server/API_NOTES.md):
//! - Auto: ask the server (`POST /api/stream/start {quality:"auto", direct:true}`); at home that answers "play the
//!   file", and nimbus.lua asks for the server's ladder if playback stalls. Away it answers with the adaptive ladder:
//!   mpv plays its master playlist and every step change is an mpv `vid` switch (no reload, no pause).
//! - Highest / Original file: the file itself (mpv decodes anything).
//! - A fixed step: the ladder with that step pinned. Old servers without a ladder get the single step they offer.
//! - Episodes play one after another; nimbus.lua's Next episode / Episodes menu ask the app for the item.
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{channel, Receiver, Sender};
use std::sync::Arc;
use std::time::{Duration, Instant};

#[derive(Clone, Debug, Default)]
pub struct Item {
    pub id: String,
    pub path: String,
    pub url: String,
    pub title: String,
    pub subtitle: String,
    pub subs: Vec<(String, f64)>, // (url, offset seconds)
    pub skip_intro: Value,        // the page's marker, if it had one (null otherwise)
    pub resume: f64,              // where this episode was left (0 = from the start)
}

#[derive(Clone, Debug, Default)]
pub struct Request {
    pub title_id: String,
    pub kind: String,
    pub start: f64,
    pub current: usize,
    pub items: Vec<Item>,
    pub token: Option<String>,                  // sign-in token for the server (cookie of the page's origin)
    pub geometry: Option<(u32, u32, i32, i32)>, // w, h, x, y of the Nimbus window
    pub fullscreen: bool,
    pub origin: String,                         // the server the page came from (http://127.0.0.1:8317, …)
    pub quality: String,                        // auto | max | original | 2160p | 1080p | 720p | 480p | saver
    pub sub_style: Value,
    pub sub_mode: String,                       // original ("File's own") | nimbus
    pub upscale: Value,                         // {mode, preset, when} (device setting, see API_NOTES)
    pub animated: bool,
    pub profile: String,
}

/// What the page is told: `event` is "progress" | "ended" | "closed".
/// nimbus.lua says "finished" when an episode reaches its end with another one queued: it is saved as watched and
/// the player stays on the last frame with Next episode up (the next episode never starts by itself).
pub struct Progress<'a> {
    pub item: &'a Item,
    pub title_id: &'a str,
    pub position: f64,
    pub duration: f64,
    pub event: &'a str,
}

/// Messages the app sends to a running player (bridge actions from the page).
pub enum Control {
    Upscale(Value),
    Shaders(Vec<String>),
    /// watch party (party.js): "watch" true/false, "play", "pause", "seek" secs, "rate" x, "close"
    Party(String, Value),
}

fn s(v: &Value, k: &str) -> String {
    v.get(k).and_then(|x| x.as_str()).unwrap_or("").to_string()
}

pub fn normalize_quality(q: &str) -> String {
    match q {
        "highest" => "max".into(),
        "datasaver" => "saver".into(),
        "auto" | "max" | "original" | "2160p" | "1080p" | "720p" | "480p" | "saver" => q.into(),
        _ => "auto".into(),
    }
}

pub fn parse_request(msg: &Value) -> Option<Request> {
    fn item(v: &Value) -> Option<Item> {
        let url = s(v, "url");
        let path = s(v, "path");
        if url.is_empty() && path.is_empty() {
            return None;
        }
        let subs = v
            .get("subtitles")
            .and_then(|a| a.as_array())
            .map(|a| a.iter().filter_map(|x| x.get("url").and_then(|u| u.as_str()).map(|u| (u.to_string(), x.get("offset").and_then(|o| o.as_f64()).unwrap_or(0.0)))).collect())
            .unwrap_or_default();
        let id = s(v, "id");
        let resume = v
            .get("progress")
            .filter(|p| !p.get("done").and_then(|d| d.as_bool()).unwrap_or(false))
            .and_then(|p| {
                let t = p.get("t").and_then(|x| x.as_f64())?;
                let d = p.get("d").and_then(|x| x.as_f64())?;
                if d > 0.0 && t / d < 0.95 && t > 5.0 { Some(t) } else { None }
            })
            .unwrap_or(0.0);
        Some(Item {
            id: if id.is_empty() { path.clone() } else { id },
            path,
            url,
            title: s(v, "title"),
            subtitle: s(v, "subtitle"),
            subs,
            skip_intro: v.get("skipIntro").cloned().unwrap_or(Value::Null),
            resume,
        })
    }
    let mut items: Vec<Item> = msg.get("items").and_then(|a| a.as_array()).map(|a| a.iter().filter_map(item).collect()).unwrap_or_default();
    if items.is_empty() {
        items.extend(item(msg)); // the simple one-item form
    }
    if items.is_empty() {
        return None;
    }
    let current = msg.get("current").and_then(|c| c.as_u64()).unwrap_or(0) as usize;
    let upscale = msg.get("upscale").filter(|u| u.is_object()).cloned().unwrap_or_else(|| json!({}));
    Some(Request {
        title_id: s(msg, "titleId"),
        kind: s(msg, "type"),
        start: msg.get("start").and_then(|x| x.as_f64()).unwrap_or(0.0).max(0.0),
        current: current.min(items.len() - 1),
        items,
        quality: normalize_quality(&s(msg, "quality")),
        sub_style: msg.get("subStyle").filter(|x| x.is_object()).cloned().unwrap_or(Value::Null),
        sub_mode: if s(msg, "subMode") == "nimbus" { "nimbus".into() } else { "original".into() },
        upscale,
        animated: msg.get("animated").and_then(|x| x.as_bool()).unwrap_or(false),
        profile: s(msg, "profile").chars().filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_').take(64).collect(),
        ..Default::default()
    })
}

/// Only http(s) addresses on an origin the app trusts are ever given to mpv.
pub fn playable_url(u: &str, trusted: &[String]) -> bool {
    crate::rules::origin_allowed(u, trusted)
}

pub fn find_mpv(resources: &Path) -> Option<PathBuf> {
    let name = if cfg!(windows) { "mpv.exe" } else { "mpv" };
    let bundled = resources.join("bin").join("mpv").join(name);
    if bundled.is_file() {
        return Some(bundled);
    }
    if let Ok(p) = std::env::var("NIMBUS_MPV") {
        let p = PathBuf::from(p);
        if p.is_file() {
            return Some(p);
        }
    }
    if let Some(paths) = std::env::var_os("PATH") {
        for dir in std::env::split_paths(&paths) {
            let c = dir.join(name);
            if c.is_file() {
                return Some(c);
            }
        }
    }
    #[cfg(windows)]
    {
        for base in ["ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"] {
            if let Ok(b) = std::env::var(base) {
                for sub in ["mpv", "mpv.net", "Programs\\mpv"] {
                    let c = PathBuf::from(&b).join(sub).join(name);
                    if c.is_file() {
                        return Some(c);
                    }
                }
            }
        }
    }
    None
}

/// The bundled player configuration (`mpv/` in the app's resources): mpv.conf, input.conf, scripts/nimbus.lua,
/// and uosc (scripts/uosc + fonts) when CI bundled it.
#[derive(Clone, Debug, Default)]
pub struct Conf {
    pub dir: Option<PathBuf>,
    pub uosc: bool,
}

pub fn find_conf(resources: &Path) -> Conf {
    let mut cands = vec![resources.join("mpv")];
    if let Ok(p) = std::env::var("NIMBUS_MPV_CONF") {
        cands.insert(0, PathBuf::from(p));
    }
    cands.push(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("mpv")); // cargo tauri dev / tests
    for d in cands {
        if d.join("scripts").join("nimbus.lua").is_file() {
            let uosc = d.join("scripts").join("uosc").join("main.lua").is_file();
            return Conf { dir: Some(d), uosc };
        }
    }
    Conf::default()
}

fn ipc_path(data: &Path) -> String {
    if cfg!(windows) {
        format!("\\\\.\\pipe\\nimbus-mpv-{}", std::process::id())
    } else {
        data.join("mpv.sock").to_string_lossy().to_string()
    }
}

/// uosc's control bar for this playback: Quality, subtitles/audio, for shows Episodes and Next episode, then full
/// screen — always at the far right, like the other players.
pub fn uosc_controls(series: bool) -> String {
    let mut c = String::from("menu,space,command:high_quality:script-message-to nimbus quality-menu?Quality,gap,subtitles,<has_many_audio>audio");
    if series {
        c.push_str(",gap,command:video_library:script-message-to nimbus episodes-menu?Episodes,command:skip_next:script-message nimbus-next?Next episode");
    }
    c.push_str(",gap,fullscreen");
    c
}

/// mpv's command line. It starts idle: nothing to play, no address and no token on the command line (other programs
/// can read command lines); files are loaded over the private IPC channel.
pub fn mpv_args(mpv_ipc: &str, req: &Request, conf: &Conf) -> Vec<String> {
    let mut a = vec![format!("--input-ipc-server={}", mpv_ipc)];
    match &conf.dir {
        Some(d) => {
            a.push(format!("--config-dir={}", d.to_string_lossy()));
            a.push("--config=yes".into());
            if conf.uosc {
                a.push(format!("--script-opts-append=uosc-controls={}", uosc_controls(req.items.len() > 1)));
            } else {
                a.push("--osc=yes".into()); // no uosc in this build: mpv's own controls
            }
        }
        None => {
            a.push("--no-config".into());
            a.push("--osc=yes".into());
            a.push("--force-window=immediate".into());
            a.push("--hwdec=auto-safe".into());
            a.push("--no-border".into());
            a.push("--sub-auto=no".into());
            a.push("--save-position-on-quit=no".into());
        }
    }
    a.extend([
        "--idle=yes".to_string(),
        "--keep-open=no".to_string(),
        "--no-terminal".to_string(),
        "--ontop".to_string(),
        format!("--title={}", if req.title_id.is_empty() { "Nimbus".to_string() } else { "Nimbus · ${media-title}".to_string() }),
    ]);
    if req.fullscreen {
        a.push("--fs".into());
    }
    if let Some((w, h, x, y)) = req.geometry {
        if w >= 320 && h >= 200 {
            a.push(format!("--geometry={}x{}{:+}{:+}", w, h, x, y));
        }
    }
    a
}

struct Ipc {
    #[cfg(unix)]
    reader: BufReader<std::os::unix::net::UnixStream>,
    #[cfg(unix)]
    writer: std::os::unix::net::UnixStream,
    #[cfg(windows)]
    reader: BufReader<std::fs::File>,
    #[cfg(windows)]
    writer: std::fs::File,
    next: u64,
    closed: bool, // mpv closed this connection (it is quitting)
}

impl Ipc {
    fn connect(path: &str, child: &mut Child, wait: Duration) -> Option<Ipc> {
        let began = Instant::now();
        while began.elapsed() < wait {
            if let Ok(Some(_)) = child.try_wait() {
                return None;
            }
            #[cfg(unix)]
            {
                if let Ok(s) = std::os::unix::net::UnixStream::connect(path) {
                    let _ = s.set_read_timeout(Some(Duration::from_millis(1500)));
                    if let Ok(r) = s.try_clone() {
                        return Some(Ipc { reader: BufReader::new(r), writer: s, next: 1, closed: false });
                    }
                }
            }
            #[cfg(windows)]
            {
                if let Ok(f) = std::fs::OpenOptions::new().read(true).write(true).open(path) {
                    if let Ok(r) = f.try_clone() {
                        return Some(Ipc { reader: BufReader::new(r), writer: f, next: 1, closed: false });
                    }
                }
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        None
    }

    /// Send one command and wait for its answer (events in between are skipped: the event connection has them).
    fn command(&mut self, args: Value) -> Option<Value> {
        let id = self.next;
        self.next += 1;
        let line = format!("{}\n", json!({ "command": args, "request_id": id }));
        if self.writer.write_all(line.as_bytes()).is_err() {
            self.closed = true;
            return None;
        }
        let _ = self.writer.flush();
        for _ in 0..400 {
            let mut buf = String::new();
            match self.reader.read_line(&mut buf) {
                Ok(0) => {
                    self.closed = true;
                    return None;
                }
                Ok(_) => {
                    if let Ok(v) = serde_json::from_str::<Value>(buf.trim()) {
                        if v.get("request_id").and_then(|r| r.as_u64()) == Some(id) {
                            return Some(v);
                        }
                    }
                }
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock || e.kind() == std::io::ErrorKind::TimedOut => return None,
                Err(_) => {
                    self.closed = true;
                    return None;
                }
            }
        }
        None
    }

    fn number(&mut self, prop: &str) -> Option<f64> {
        self.command(json!(["get_property", prop])).and_then(|v| v.get("data").and_then(|d| d.as_f64()))
    }

    fn script(&mut self, name: &str, value: &Value) {
        let _ = self.command(json!(["script-message-to", "nimbus", name, value.to_string()]));
    }

    /// The event connection: a thread reads it and passes on the script's `nimbus-*` messages.
    fn into_events(self) -> Receiver<(String, Value)> {
        let (tx, rx) = channel();
        let mut reader = self.reader;
        #[cfg(unix)]
        let _ = reader.get_ref().set_read_timeout(None); // this connection only waits for events
        let _keep = self.writer;
        std::thread::spawn(move || {
            let _keep = _keep;
            let mut buf = String::new(); // kept across timeouts: a timeout may leave half a line in it
            loop {
                match reader.read_line(&mut buf) {
                    Ok(0) => break,
                    Ok(_) => {
                        let parsed = parse_client_message(buf.trim());
                        buf.clear();
                        if let Some((name, v)) = parsed {
                            if tx.send((name, v)).is_err() {
                                break;
                            }
                        }
                    }
                    Err(e) if e.kind() == std::io::ErrorKind::WouldBlock || e.kind() == std::io::ErrorKind::TimedOut => continue,
                    Err(_) => break,
                }
            }
        });
        rx
    }
}

/// `{"event":"client-message","args":["nimbus-load","{…}"]}` → ("load", {…})
pub fn parse_client_message(line: &str) -> Option<(String, Value)> {
    let v: Value = serde_json::from_str(line).ok()?;
    if v.get("event").and_then(|e| e.as_str()) != Some("client-message") {
        return None;
    }
    let args = v.get("args")?.as_array()?;
    let name = args.first()?.as_str()?.strip_prefix("nimbus-")?.to_string();
    let payload = args.get(1).and_then(|a| a.as_str()).and_then(|t| serde_json::from_str(t).ok()).unwrap_or(Value::Null);
    Some((name, payload))
}

/// Only these settings may be written back to the page from the player.
pub fn valid_setting(k: &str, v: &str) -> bool {
    match k {
        "upscale.mode" => matches!(v, "off" | "auto" | "always"),
        "upscale.preset" => matches!(v, "auto" | "natural" | "sharp" | "animation"),
        "upscale.when" => matches!(v, "always" | "charging"),
        _ => false,
    }
}

/// Is this computer on mains power? (Upscaling can be limited to "only while charging".)
pub fn charging() -> bool {
    #[cfg(windows)]
    {
        #[repr(C)]
        struct Sps {
            ac: u8,
            flag: u8,
            percent: u8,
            saver: u8,
            life: u32,
            full: u32,
        }
        extern "system" {
            fn GetSystemPowerStatus(s: *mut Sps) -> i32;
        }
        let mut st = Sps { ac: 255, flag: 0, percent: 0, saver: 0, life: 0, full: 0 };
        let ok = unsafe { GetSystemPowerStatus(&mut st) };
        // 0 = on battery, 1 = plugged in, 255 = unknown (desktops): only "on battery" counts as not charging
        return ok == 0 || st.ac != 0;
    }
    #[cfg(not(windows))]
    {
        let dir = match std::fs::read_dir("/sys/class/power_supply") {
            Ok(d) => d,
            Err(_) => return true,
        };
        let mut any_battery = false;
        for e in dir.flatten() {
            let p = e.path();
            let kind = std::fs::read_to_string(p.join("type")).unwrap_or_default();
            match kind.trim() {
                "Mains" | "USB" => {
                    if std::fs::read_to_string(p.join("online")).map(|s| s.trim() == "1").unwrap_or(false) {
                        return true;
                    }
                }
                "Battery" => any_battery = true,
                _ => {}
            }
        }
        !any_battery // a computer without a battery is always "plugged in"
    }
}

fn agent() -> ureq::Agent {
    ureq::AgentBuilder::new().timeout_connect(Duration::from_secs(4)).timeout(Duration::from_secs(20)).build()
}

fn with_profile(url: String, profile: &str) -> String {
    if profile.is_empty() {
        url
    } else {
        format!("{}{}p={}", url, if url.contains('?') { "&" } else { "?" }, profile)
    }
}

fn post_json(req: &Request, path: &str, body: &Value) -> Result<Value, u16> {
    let url = with_profile(format!("{}{}", req.origin, path), &req.profile);
    let mut r = agent().post(&url).set("Content-Type", "application/json").set("User-Agent", "Nimbus-desktop");
    if let Some(t) = &req.token {
        r = r.set("Authorization", &format!("Bearer {}", t));
    }
    match r.send_string(&body.to_string()) {
        Ok(resp) => resp.into_string().ok().and_then(|t| serde_json::from_str(&t).ok()).ok_or(0),
        Err(ureq::Error::Status(code, _)) => Err(code),
        Err(_) => Err(0),
    }
}

fn get_json(req: &Request, path: &str) -> Option<Value> {
    let url = with_profile(format!("{}{}", req.origin, path), &req.profile);
    let mut r = agent().get(&url).set("User-Agent", "Nimbus-desktop").set("Accept", "application/json");
    if let Some(t) = &req.token {
        r = r.set("Authorization", &format!("Bearer {}", t));
    }
    r.call().ok()?.into_string().ok().and_then(|t| serde_json::from_str(&t).ok())
}

/// Preview pictures saved for the player are a cache: folders not touched for 3 days go.
fn prune_previews(data: &Path) {
    let Ok(rd) = std::fs::read_dir(data.join("previews")) else { return };
    for e in rd.flatten() {
        let old = e.metadata().and_then(|m| m.modified()).ok().and_then(|t| t.elapsed().ok()).map(|d| d > Duration::from_secs(3 * 86400)).unwrap_or(false);
        if old {
            let _ = std::fs::remove_dir_all(e.path());
        }
    }
}

fn get_bytes(req: &Request, path: &str) -> Option<Vec<u8>> {
    let url = with_profile(format!("{}{}", req.origin, path), &req.profile);
    let mut r = agent().get(&url).set("User-Agent", "Nimbus-desktop");
    if let Some(t) = &req.token {
        r = r.set("Authorization", &format!("Bearer {}", t));
    }
    let mut buf = vec![];
    std::io::Read::read_to_end(&mut std::io::Read::take(r.call().ok()?.into_reader(), 4 << 20), &mut buf).ok()?;
    Some(buf)
}

fn enc_query(s: &str) -> String {
    let mut out = String::new();
    for b in s.bytes() {
        if b.is_ascii_alphanumeric() || b"-_.~".contains(&b) {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{:02X}", b));
        }
    }
    out
}

/// What to play for an item: the file, or a stream the server converts.
#[derive(Clone, Debug, PartialEq)]
pub struct Plan {
    pub url: String,
    pub ladder: bool,
    pub session: Option<String>,
    pub renditions: Value,
    pub current: Option<String>,
    pub source_height: Option<f64>,
}

/// Read a `/api/stream/start` answer. `direct: true` (Auto at home) = play the file.
pub fn plan_from_answer(origin: &str, file_url: &str, v: &Value) -> Plan {
    let direct = v.get("direct").and_then(|d| d.as_bool()).unwrap_or(false);
    let url = v.get("url").and_then(|u| u.as_str()).unwrap_or("");
    if direct || url.is_empty() {
        return Plan { url: file_url.to_string(), ladder: false, session: None, renditions: Value::Null, current: None, source_height: v.get("height").and_then(|h| h.as_f64()) };
    }
    let abs = if url.starts_with("http://") || url.starts_with("https://") { url.to_string() } else { format!("{}/{}", origin.trim_end_matches('/'), url.trim_start_matches('/')) };
    let mut renditions = v.get("renditions").cloned().unwrap_or(Value::Null);
    if !renditions.is_array() {
        // an older server: one converted step
        renditions = json!([{ "id": v.get("quality").and_then(|q| q.as_str()).unwrap_or("auto"), "label": v.get("label").cloned().unwrap_or(Value::Null),
                               "height": v.get("height").cloned().unwrap_or(Value::Null), "kbps": v.get("kbps").cloned().unwrap_or(Value::Null) }]);
    }
    Plan {
        url: abs,
        ladder: true,
        session: v.get("session").and_then(|x| x.as_str()).map(|x| x.to_string()),
        renditions,
        current: v.get("current").and_then(|x| x.as_str()).map(|x| x.to_string()),
        source_height: None,
    }
}

/// Decide and (for conversions) ask the server. `fallback`: Auto at home stalled → the ladder.
fn plan_item(req: &Request, item: &Item, quality: &str, start: f64, fallback: bool, client: &str) -> Plan {
    let file = Plan { url: item.url.clone(), ladder: false, session: None, renditions: Value::Null, current: None, source_height: None };
    if item.path.is_empty() || req.origin.is_empty() {
        return file;
    }
    if matches!(quality, "max" | "original") {
        return file;
    }
    let body = if quality == "auto" {
        json!({"video": item.path, "quality": "auto", "direct": !fallback, "start": start, "client": client})
    } else {
        // a fixed step: the whole ladder, so later changes are track switches; nimbus.lua pins the step
        json!({"video": item.path, "quality": "auto", "direct": false, "start": start, "client": client})
    };
    match post_json(req, "/api/stream/start", &body) {
        Ok(v) => {
            let p = plan_from_answer(&req.origin, &item.url, &v);
            let adaptive = v.get("adaptive").and_then(|a| a.as_bool()).unwrap_or(false);
            if quality == "auto" && !fallback && p.ladder && !adaptive && v.get("auto").is_none() {
                // a server from before Auto (≤ 0.2.2) converts "auto" to one step even at home: play the file instead
                if let Some(sess) = p.session.clone() {
                    let _ = post_json(req, "/api/stream/stop", &json!({"session": sess}));
                }
                return file;
            }
            // an old server that answered one step instead of a ladder: ask for the step that was picked
            if p.ladder && quality != "auto" && !adaptive {
                let q = if quality == "saver" { "saver" } else { quality };
                if let Ok(v2) = post_json(req, "/api/stream/start", &json!({"video": item.path, "quality": q, "start": start, "client": client})) {
                    return plan_from_answer(&req.origin, &item.url, &v2);
                }
            }
            p
        }
        Err(_) => file, // no conversion on this server (old version, ffmpeg missing, busy): the file always works in mpv
    }
}

struct Player<'a> {
    req: Request,
    data: &'a Path,
    cmd: Ipc,
    index: usize,
    quality: String,
    plan: Option<Plan>,
    pos: f64,
    dur: f64,
    client: String,
    markers_rx: Receiver<(usize, Value)>,
    markers_tx: Sender<(usize, Value)>,
    markers_pending: bool,
    markers_next: Instant,
    markers_late_done: bool,
    next_step: Option<String>, // a ladder step nimbus.lua wants on screen after this load
    // progress-bar previews (server /api/previews; drawn by mpv/scripts/thumbfast.lua where uosc asks)
    prev_tx: Sender<(usize, Value)>,
    prev_rx: Receiver<(usize, Value)>,
    prev_pending: bool,
    prev_next: Instant,
    prev_tries: u32,
    prev_dir: Option<PathBuf>,
}

impl<'a> Player<'a> {
    fn item(&self) -> Item {
        self.req.items.get(self.index).cloned().unwrap_or_default()
    }

    fn stop_session(&mut self) {
        if let Some(sess) = self.plan.as_ref().and_then(|p| p.session.clone()) {
            let req = self.req.clone();
            std::thread::spawn(move || {
                let _ = post_json(&req, "/api/stream/stop", &json!({"session": sess}));
            });
        }
    }

    fn load(&mut self, index: usize, start: f64, quality: &str, fallback: bool) {
        let item = match self.req.items.get(index) {
            Some(i) => i.clone(),
            None => return,
        };
        let plan = plan_item(&self.req, &item, quality, start, fallback, &self.client);
        if self.plan.as_ref().and_then(|p| p.session.clone()) != plan.session {
            self.stop_session();
        }
        let changed_item = index != self.index || self.plan.is_none();
        self.index = index;
        self.quality = quality.to_string();
        let markers = if changed_item { item.skip_intro.as_object().map(|o| json!({"intro": o})).unwrap_or(Value::Null) } else { Value::Null };
        self.cmd.script(
            "item",
            &json!({
                "index": index, "mode": if plan.ladder { "ladder" } else { "direct" }, "renditions": plan.renditions,
                "current": plan.current, "step": self.next_step.take(), "quality": quality, "sourceHeight": plan.source_height, "fallbackDone": fallback,
                "markers": if markers.is_null() { Value::Null } else { markers },
            }),
        );
        let _ = self.cmd.command(json!(["set_property", "start", if start > 1.0 { format!("{:.1}", start) } else { "none".to_string() }]));
        let _ = self.cmd.command(json!(["loadfile", plan.url, "replace"]));
        self.plan = Some(plan);
        self.pos = start;
        self.dur = 0.0;
        if changed_item {
            self.markers_pending = true;
            self.markers_next = Instant::now();
            self.markers_late_done = false;
            self.prev_pending = true;
            self.prev_next = Instant::now() + Duration::from_secs(1);
            self.prev_tries = 0;
            self.prev_dir = None;
            let _ = self.cmd.command(json!(["script-message-to", "thumbfast", "nimbus-previews", "null"]));
        }
    }

    /// Ask the server for this video's progress-bar previews (and the next episode's, so they're ready in time).
    fn fetch_previews(&mut self) {
        self.prev_pending = false;
        let item = self.item();
        if item.path.is_empty() || self.req.origin.is_empty() || self.prev_tries >= 180 {
            return;
        }
        self.prev_tries += 1;
        let req = self.req.clone();
        let tx = self.prev_tx.clone();
        let index = self.index;
        let next = self.req.items.get(self.index + 1).map(|i| i.path.clone()).unwrap_or_default();
        std::thread::spawn(move || {
            let mut q = format!("/api/previews?v={}", enc_query(&item.path));
            if !next.is_empty() {
                q.push_str(&format!("&next={}", enc_query(&next)));
            }
            let _ = tx.send((index, get_json(&req, &q).unwrap_or(json!({"ready": false}))));
        });
    }

    /// One preview picture (raw BGRA, corners rounded by the server) saved where thumbfast.lua will draw it from.
    fn fetch_tile(&self, i: u64) {
        let (Some(dir), item) = (self.prev_dir.clone(), self.item()) else { return };
        let req = self.req.clone();
        let tx = self.prev_tx.clone();
        let index = self.index;
        std::thread::spawn(move || {
            let file = dir.join(format!("{}.bgra", i));
            if !file.exists() {
                let Some(bytes) = get_bytes(&req, &format!("/api/previews/tile?v={}&i={}", enc_query(&item.path), i)) else { return };
                let tmp = dir.join(format!("{}.part", i));
                if std::fs::write(&tmp, &bytes).is_err() || std::fs::rename(&tmp, &file).is_err() {
                    return;
                }
            }
            let _ = tx.send((index, json!({"tile": i})));
        });
    }

    fn after_file_loaded(&mut self) {
        let item = self.item();
        for (u, _) in &item.subs {
            let _ = self.cmd.command(json!(["sub-add", u, "auto"]));
        }
        if let Some((_, off)) = item.subs.first() {
            if off.abs() > 0.001 {
                let _ = self.cmd.command(json!(["set_property", "sub-delay", off]));
            }
        }
    }

    fn fetch_markers(&mut self) {
        let item = self.item();
        if item.path.is_empty() || self.req.origin.is_empty() {
            self.markers_pending = false;
            return;
        }
        let req = self.req.clone();
        let tx = self.markers_tx.clone();
        let index = self.index;
        std::thread::spawn(move || {
            if let Some(v) = get_json(&req, &format!("/api/markers?id={}", enc_query(&item.path))) {
                let _ = tx.send((index, v));
            } else {
                let _ = tx.send((index, json!({"pending": false, "unavailable": true})));
            }
        });
        self.markers_next = Instant::now() + Duration::from_secs(2);
    }
}

/// Plays the request until the user closes the player, reporting progress about every 5 seconds.
/// `stop` lets the app close it (a new play request, quitting); `controls` carries bridge actions while it plays.
#[allow(clippy::too_many_arguments)]
pub fn run(mpv: &Path, conf: &Conf, data: &Path, req: Request, stop: Arc<AtomicBool>, controls: Receiver<Control>, report: &dyn Fn(Progress), failed: &dyn Fn(&str), setting: &dyn Fn(&str, &str), party: &dyn Fn(Value)) {
    let pipe = ipc_path(data);
    #[cfg(unix)]
    let _ = std::fs::remove_file(&pipe);
    let mut cmd = Command::new(mpv);
    cmd.args(mpv_args(&pipe, &req, conf)).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000);
    }
    let began = Instant::now();
    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            crate::server::log(data, &format!("mpv did not start: {}", e));
            failed("The video player didn't start");
            return;
        }
    };
    // keep mpv's own warnings in the desktop log (bounded) — first thing to read when playback misbehaves
    if let Some(err) = child.stderr.take() {
        let data2 = data.to_path_buf();
        std::thread::spawn(move || {
            let r = BufReader::new(err);
            for (n, line) in r.lines().map_while(Result::ok).enumerate() {
                if n < 400 && (line.contains("rror") || line.contains("arn") || line.contains("nimbus")) {
                    crate::server::log(&data2, &format!("mpv: {}", line.chars().take(300).collect::<String>()));
                }
            }
        });
    }
    let cmd_ipc = Ipc::connect(&pipe, &mut child, Duration::from_secs(15));
    let mut cmd_ipc = match cmd_ipc {
        Some(i) => i,
        None => {
            let _ = child.kill();
            let _ = child.wait();
            crate::server::log(data, "mpv started but its control channel never answered");
            failed("The video player didn't start");
            return;
        }
    };
    let events = Ipc::connect(&pipe, &mut child, Duration::from_secs(5)).map(|e| e.into_events());
    if events.is_none() {
        crate::server::log(data, "mpv: no event channel (Next episode / Quality menu won't answer)");
    }
    if let Some(t) = &req.token {
        let _ = cmd_ipc.command(json!(["set_property", "http-header-fields", format!("Authorization: Bearer {}", t)]));
    }
    // wait (briefly) for nimbus.lua to say it's listening, then tell it what's playing
    let mut early: VecDeque<(String, Value)> = VecDeque::new();
    if let Some(rx) = &events {
        let t0 = Instant::now();
        while t0.elapsed() < Duration::from_secs(4) {
            match rx.recv_timeout(Duration::from_millis(100)) {
                Ok((n, _)) if n == "ready" => break,
                Ok(other) => early.push_back(other),
                Err(_) => {}
            }
        }
    }
    let shader_dir = conf.dir.as_ref().map(|d| d.join("shaders").to_string_lossy().to_string()).unwrap_or_default();
    let init = json!({
        "items": req.items.iter().map(|i| json!({"title": i.title, "subtitle": i.subtitle})).collect::<Vec<_>>(),
        "index": req.current, "type": req.kind, "animated": req.animated, "quality": req.quality,
        "subStyle": req.sub_style, "subMode": req.sub_mode, "upscale": req.upscale, "charging": charging(),
        "shaderDir": shader_dir, "uosc": conf.uosc,
    });
    cmd_ipc.script("init", &init);
    let (mtx, mrx) = channel();
    let (ptx, prx) = channel();
    {
        let d = data.to_path_buf();
        std::thread::spawn(move || prune_previews(&d));
    }
    let mut p = Player {
        index: req.current,
        quality: req.quality.clone(),
        client: format!("desktop-{}", std::process::id()),
        req,
        data,
        cmd: cmd_ipc,
        plan: None,
        pos: 0.0,
        dur: 0.0,
        markers_rx: mrx,
        markers_tx: mtx,
        markers_pending: true,
        markers_next: Instant::now(),
        markers_late_done: false,
        next_step: None,
        prev_tx: ptx,
        prev_rx: prx,
        prev_pending: true,
        prev_next: Instant::now() + Duration::from_secs(1),
        prev_tries: 0,
        prev_dir: None,
    };
    let q = p.quality.clone();
    let start = p.req.start;
    p.load(p.req.current, start, &q, false);

    let mut last_report = Instant::now();
    let mut last_poll = Instant::now() - Duration::from_secs(5);
    let mut party_on = false;
    let mut last_power = Instant::now();
    let mut power = charging();
    let mut loaded_index: Option<usize> = None;
    let mut ended_last = false;
    let mut ever_played = false;
    loop {
        if stop.load(Ordering::SeqCst) {
            let _ = p.cmd.command(json!(["quit"]));
            let _ = child.kill();
        }
        if let Ok(Some(_)) = child.try_wait() {
            break;
        }
        // mpv closed its control channel: it is quitting. Some builds (uosc on mpv 0.34) then never exit by themselves,
        // so give it a moment and end it.
        if p.cmd.closed {
            let t0 = Instant::now();
            while t0.elapsed() < Duration::from_secs(2) {
                if let Ok(Some(_)) = child.try_wait() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(100));
            }
            let _ = child.kill();
            break;
        }
        // the script's requests
        let mut msgs: Vec<(String, Value)> = early.drain(..).collect();
        if let Some(rx) = &events {
            while let Ok(m) = rx.try_recv() {
                msgs.push(m);
            }
        }
        for (name, v) in msgs {
            let at = v.get("start").and_then(|x| x.as_f64()).unwrap_or(p.pos);
            match name.as_str() {
                "load" => {
                    let q = normalize_quality(v.get("quality").and_then(|x| x.as_str()).unwrap_or("auto"));
                    p.next_step = v.get("step").and_then(|x| x.as_str()).map(|x| x.to_string());
                    let i = p.index;
                    // the script's own "this mpv can't switch variants live" reload keeps the ladder (no new start)
                    p.load(i, at, &q, p.plan.as_ref().map(|pl| pl.ladder).unwrap_or(false) && q == "auto");
                }
                "fallback" => {
                    let i = p.index;
                    crate::server::log(p.data, &format!("player: Auto moved to the server's ladder at {:.0} s (stalls)", at));
                    p.load(i, at, "auto", true);
                }
                "preview-tile" => {
                    if let Some(i) = v.get("i").and_then(|i| i.as_u64()) {
                        p.fetch_tile(i);
                    }
                }
                "finished" => {
                    if p.dur > 0.0 {
                        let cur = p.item();
                        report(Progress { item: &cur, title_id: &p.req.title_id, position: p.dur, duration: p.dur, event: "ended" });
                    }
                }
                "next" | "episode" | "ended" => {
                    let cur = p.item();
                    if p.dur > 0.0 {
                        let done = name == "ended";
                        report(Progress { item: &cur, title_id: &p.req.title_id, position: if done { p.dur } else { p.pos }, duration: p.dur, event: if done { "ended" } else { "progress" } });
                    }
                    let target = match name.as_str() {
                        "episode" => v.as_u64().map(|x| x as usize).or_else(|| v.get("index").and_then(|x| x.as_u64()).map(|x| x as usize)),
                        _ => Some(p.index + 1),
                    };
                    match target.filter(|t| *t < p.req.items.len()) {
                        Some(t) => {
                            let resume = if name == "episode" { p.req.items[t].resume } else { 0.0 };
                            let q = p.quality.clone();
                            p.load(t, resume, &q, false);
                            loaded_index = None;
                        }
                        None if name == "ended" => {
                            ended_last = true;
                            let _ = p.cmd.command(json!(["quit"]));
                        }
                        None => {}
                    }
                }
                "setting" => {
                    // upscaling choices made in the player are kept on this device (the page's localStorage)
                    if let (Some(k), Some(val)) = (v.get("key").and_then(|x| x.as_str()), v.get("value").and_then(|x| x.as_str())) {
                        if valid_setting(k, val) {
                            setting(k, val);
                        }
                    }
                }
                _ => {}
            }
        }
        for c in controls.try_iter() {
            match c {
                Control::Upscale(u) => p.cmd.script("upscale", &u),
                Control::Shaders(list) => p.cmd.script("set-shaders", &json!(list)),
                Control::Party(c, v) => match c.as_str() {
                    "watch" => party_on = v.as_bool().unwrap_or(false),
                    "play" | "pause" => {
                        let _ = p.cmd.command(json!(["set_property", "pause", c == "pause"]));
                    }
                    "seek" => {
                        if let Some(x) = v.as_f64() {
                            let _ = p.cmd.command(json!(["seek", format!("{:.3}", x.max(0.0)), "absolute+exact"]));
                        }
                    }
                    "rate" => {
                        if let Some(x) = v.as_f64().filter(|x| (0.2..=3.5).contains(x)) {
                            let _ = p.cmd.command(json!(["set_property", "speed", x]));
                        }
                    }
                    "close" => {
                        let _ = p.cmd.command(json!(["quit"]));
                    }
                    _ => {}
                },
            }
        }
        // a watch party is on: report the playhead about 4 times a second so party.js keeps it in sync
        if party_on {
            let pos = p.cmd.number("time-pos");
            let flag = |cmd: &mut Ipc, k: &str| cmd.command(json!(["get_property", k])).and_then(|v| v.get("data").and_then(|d| d.as_bool())).unwrap_or(false);
            let paused = flag(&mut p.cmd, "pause");
            let buffering = flag(&mut p.cmd, "paused-for-cache");
            let rate = p.cmd.number("speed").unwrap_or(1.0);
            if let Some(pos) = pos {
                // what mpv really has buffered (a made-up figure said "ready" before there was any picture)
                let ahead = if buffering || p.dur <= 0.0 { 0.0 } else { p.cmd.number("demuxer-cache-duration").unwrap_or(0.0) };
                party(json!({"pos": pos, "dur": p.dur, "paused": paused, "rate": rate, "buffering": buffering, "ahead": ahead}));
            }
        }
        // position, duration, file changes
        if last_poll.elapsed() >= Duration::from_millis(1000) {
            last_poll = Instant::now();
            if let Some(x) = p.cmd.number("time-pos") {
                p.pos = x;
                ever_played = true;
            }
            if let Some(d) = p.cmd.number("duration") {
                p.dur = d;
            }
            let idle = p.cmd.command(json!(["get_property", "idle-active"])).and_then(|v| v.get("data").and_then(|d| d.as_bool())).unwrap_or(false);
            if !idle && loaded_index != Some(p.index) && p.dur > 0.0 {
                loaded_index = Some(p.index);
                p.after_file_loaded();
            }
            if !ever_played && idle && began.elapsed() > Duration::from_secs(25) && p.plan.is_some() {
                // never managed to play anything (unsupported address, broken mpv build)
                crate::server::log(p.data, "mpv: nothing played in 25 s; handing back to the web player");
                failed("The video player couldn't open this video");
                let _ = p.cmd.command(json!(["quit"]));
            }
            // markers: as soon as the item is known, every 2 s while the server is still working them out, once more at 80 %
            if p.markers_pending && Instant::now() >= p.markers_next {
                p.fetch_markers();
            } else if !p.markers_late_done && p.dur > 0.0 && p.pos > p.dur * 0.8 {
                p.markers_late_done = true;
                p.fetch_markers();
            }
        }
        if p.prev_pending && Instant::now() >= p.prev_next {
            p.fetch_previews();
        }
        while let Ok((i, v)) = p.prev_rx.try_recv() {
            if i != p.index {
                continue;
            }
            if let Some(t) = v.get("tile").and_then(|t| t.as_u64()) {
                let _ = p.cmd.command(json!(["script-message-to", "thumbfast", "nimbus-tile", t.to_string()]));
            } else if v.get("ready").and_then(|r| r.as_bool()) == Some(true) {
                // a folder per video for its pictures (they're small: 320×180)
                let key: String = p.item().path.bytes().fold(0xcbf29ce484222325u64, |h, b| (h ^ b as u64).wrapping_mul(0x100000001b3)).to_string();
                let dir = p.data.join("previews").join(key);
                if std::fs::create_dir_all(&dir).is_ok() {
                    p.prev_dir = Some(dir.clone());
                    let info = json!({"interval": v["interval"], "count": v["count"], "w": v["w"], "h": v["h"], "dir": dir.to_string_lossy()});
                    let _ = p.cmd.command(json!(["script-message-to", "thumbfast", "nimbus-previews", info.to_string()]));
                }
            } else if v.get("pending").and_then(|x| x.as_bool()) == Some(true) {
                p.prev_pending = true;
                p.prev_next = Instant::now() + Duration::from_secs(8);
            }
        }
        while let Ok((i, v)) = p.markers_rx.try_recv() {
            if i == p.index {
                p.markers_pending = v.get("pending").and_then(|x| x.as_bool()).unwrap_or(false);
                p.cmd.script("markers", &v);
            }
        }
        if last_power.elapsed() >= Duration::from_secs(30) {
            last_power = Instant::now();
            let now = charging();
            if now != power {
                power = now;
                let _ = p.cmd.command(json!(["script-message-to", "nimbus", "charging", if now { "true" } else { "false" }]));
            }
        }
        if last_report.elapsed() >= Duration::from_secs(5) && p.dur > 0.0 {
            last_report = Instant::now();
            let it = p.item();
            report(Progress { item: &it, title_id: &p.req.title_id, position: p.pos, duration: p.dur, event: "progress" });
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    let crashed = child.wait().map(|st| !st.success()).unwrap_or(true);
    #[cfg(unix)]
    let _ = std::fs::remove_file(&pipe);
    p.stop_session();
    if party_on {
        party(json!({"closed": true}));
    }
    let it = p.item();
    if p.dur > 0.0 {
        let pos = if ended_last { p.dur } else { p.pos };
        report(Progress { item: &it, title_id: &p.req.title_id, position: pos, duration: p.dur, event: "closed" });
    } else if !ever_played && crashed && !stop.load(Ordering::SeqCst) {
        crate::server::log(p.data, "mpv exited with an error before playing anything");
        failed("The video player closed with an error");
    } else {
        report(Progress { item: &it, title_id: &p.req.title_id, position: 0.0, duration: 0.0, event: "closed" });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_a_show_request() {
        let msg = json!({"action": "play", "titleId": "show:x", "type": "show", "start": 12.5, "current": 1, "quality": "highest", "items": [
            {"id": "a.mkv", "path": "a.mkv", "url": "http://127.0.0.1:8317/media/a.mkv", "title": "X", "subtitle": "S1:E1", "progress": {"t": 600, "d": 1200}},
            {"id": "b.mkv", "path": "b.mkv", "url": "http://127.0.0.1:8317/media/b.mkv", "title": "X", "subtitle": "S1:E2",
             "skipIntro": {"start": 30, "end": 60},
             "subtitles": [{"url": "http://127.0.0.1:8317/subs/b.srt", "offset": -1.5}]}
        ]});
        let r = parse_request(&msg).unwrap();
        assert_eq!(r.items.len(), 2);
        assert_eq!(r.current, 1);
        assert_eq!(r.start, 12.5);
        assert_eq!(r.kind, "show");
        assert_eq!(r.quality, "max");
        assert_eq!(r.items[0].resume, 600.0);
        assert_eq!(r.items[1].resume, 0.0);
        assert_eq!(r.items[1].skip_intro["end"], 60);
        assert_eq!(r.items[1].subs, vec![("http://127.0.0.1:8317/subs/b.srt".to_string(), -1.5)]);
    }

    #[test]
    fn parses_the_simple_form_and_rejects_empty() {
        let r = parse_request(&json!({"action": "play", "id": "a", "path": "a.mkv", "url": "http://h/media/a.mkv", "start": -4})).unwrap();
        assert_eq!(r.items.len(), 1);
        assert_eq!(r.start, 0.0);
        assert_eq!(r.quality, "auto");
        assert!(parse_request(&json!({"action": "play", "items": []})).is_none());
        let r = parse_request(&json!({"action": "play", "current": 9, "quality": "nonsense", "items": [{"url": "http://h/a"}]})).unwrap();
        assert_eq!(r.current, 0);
        assert_eq!(r.quality, "auto");
    }

    #[test]
    fn mpv_command_line_never_carries_addresses_or_tokens() {
        let item = Item { url: "http://127.0.0.1:8317/media/a.mkv".into(), title: "Film".into(), ..Default::default() };
        let req = Request { geometry: Some((1280, 720, -10, 40)), items: vec![item], token: Some("secret-token".into()), fullscreen: true, ..Default::default() };
        let conf = Conf { dir: Some(PathBuf::from("/opt/nimbus/mpv")), uosc: true };
        let a = mpv_args("/tmp/x.sock", &req, &conf);
        assert!(a.contains(&"--geometry=1280x720-10+40".to_string()));
        assert!(a.contains(&"--config-dir=/opt/nimbus/mpv".to_string()));
        assert!(a.contains(&"--idle=yes".to_string()));
        assert!(a.contains(&"--fs".to_string()));
        assert!(!a.contains(&"--osc=yes".to_string()), "uosc draws the controls");
        let c = a.iter().find(|x| x.starts_with("--script-opts-append=uosc-controls=")).unwrap();
        assert!(!c.contains("nimbus-next"), "a film has no Next episode");
        let show = Request { items: vec![Item::default(), Item::default()], ..Default::default() };
        let a = mpv_args("/tmp/x.sock", &show, &conf);
        let c = a.iter().find(|x| x.starts_with("--script-opts-append=uosc-controls=")).unwrap();
        assert!(c.ends_with(",gap,fullscreen"), "full screen is the last button: {}", c);
        assert!(c.find("nimbus-next").unwrap() < c.find("fullscreen").unwrap(), "Next episode just before it");
        assert!(c.find("episodes-menu").unwrap() < c.find("nimbus-next").unwrap(), "Episodes just before it");
        assert!(!a.iter().any(|x| x.contains("secret-token") || x.contains("/media/")), "neither the token nor the address may be on the command line");
        let a = mpv_args("/tmp/x.sock", &req, &Conf { dir: Some(PathBuf::from("/x")), uosc: false });
        assert!(a.contains(&"--osc=yes".to_string()), "no uosc: mpv's own controls");
        let a = mpv_args("/tmp/x.sock", &req, &Conf::default());
        assert!(a.contains(&"--no-config".to_string()));
    }

    #[test]
    fn only_trusted_addresses_play() {
        let trusted = vec!["http://127.0.0.1:8317".to_string()];
        assert!(playable_url("http://127.0.0.1:8317/media/a.mkv", &trusted));
        assert!(!playable_url("http://evil.example/a.mkv", &trusted));
        assert!(!playable_url("file:///etc/passwd", &trusted));
        assert!(!playable_url("--script=/tmp/x.lua", &trusted));
    }

    #[test]
    fn script_messages() {
        let (n, v) = parse_client_message(r#"{"event":"client-message","args":["nimbus-load","{\"quality\":\"720p\",\"start\":12.5}"]}"#).unwrap();
        assert_eq!(n, "load");
        assert_eq!(v["quality"], "720p");
        assert!(parse_client_message(r#"{"event":"client-message","args":["uosc-thing","x"]}"#).is_none());
        assert!(parse_client_message(r#"{"event":"property-change","name":"pause"}"#).is_none());
        let (n, v) = parse_client_message(r#"{"event":"client-message","args":["nimbus-ready"]}"#).unwrap();
        assert_eq!(n, "ready");
        assert!(v.is_null());
    }

    #[test]
    fn stream_answers() {
        let file = "http://127.0.0.1:8317/media/a.mkv";
        let p = plan_from_answer("http://127.0.0.1:8317", file, &json!({"direct": true, "quality": "original", "auto": true, "height": 2160}));
        assert!(!p.ladder);
        assert_eq!(p.url, file);
        assert_eq!(p.source_height, Some(2160.0));
        let p = plan_from_answer("http://127.0.0.1:8317", file, &json!({"adaptive": true, "session": "s1", "url": "/api/stream/s1/master.m3u8", "current": "720p",
            "renditions": [{"id": "1080p", "height": 1080, "kbps": 7000}, {"id": "720p", "height": 720, "kbps": 3000}]}));
        assert!(p.ladder);
        assert_eq!(p.url, "http://127.0.0.1:8317/api/stream/s1/master.m3u8");
        assert_eq!(p.session.as_deref(), Some("s1"));
        assert_eq!(p.current.as_deref(), Some("720p"));
        assert_eq!(p.renditions.as_array().unwrap().len(), 2);
        // an old server: a single step, no renditions
        let p = plan_from_answer("http://h:1", file, &json!({"session": "s2", "url": "api/stream/s2/video.m3u8", "quality": "720p", "height": 720}));
        assert!(p.ladder);
        assert_eq!(p.url, "http://h:1/api/stream/s2/video.m3u8");
        assert_eq!(p.renditions[0]["id"], "720p");
    }

    #[test]
    fn bundled_config_is_found_in_the_source_tree() {
        let c = find_conf(Path::new("/nonexistent"));
        assert!(c.dir.is_some(), "mpv/scripts/nimbus.lua must be in the source tree");
    }

    #[test]
    fn settings_whitelist() {
        assert!(valid_setting("upscale.mode", "always"));
        assert!(!valid_setting("upscale.mode", "x\"); alert(1)//"));
        assert!(!valid_setting("nimbus.token", "a"));
    }

    #[test]
    fn query_encoding() {
        assert_eq!(enc_query("shows/X Y/S01E01 é.mkv"), "shows%2FX%20Y%2FS01E01%20%C3%A9.mkv");
        assert_eq!(with_profile("http://h/api/x".into(), ""), "http://h/api/x");
        assert_eq!(with_profile("http://h/api/x?a=1".into(), "p1"), "http://h/api/x?a=1&p=p1");
    }
}
