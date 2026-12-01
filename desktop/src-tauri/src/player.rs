//! Native playback, version 1: mpv runs as its own process in a borderless window placed over the Nimbus window and
//! is driven through its JSON IPC (a unix socket on Linux, a named pipe on Windows). mpv plays the original file
//! (TrueHD, DTS-HD, HEVC 10-bit, HDR…), so nothing is converted. See ../README.md for what is not done yet.
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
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
}

#[derive(Clone, Debug, Default)]
pub struct Request {
    pub title_id: String,
    pub start: f64,
    pub current: usize,
    pub items: Vec<Item>,
    pub token: Option<String>,          // device token when connected to another server
    pub geometry: Option<(u32, u32, i32, i32)>, // w, h, x, y of the Nimbus window
}

/// What the page is told: `event` is "progress" | "ended" | "closed".
pub struct Progress<'a> {
    pub item: &'a Item,
    pub title_id: &'a str,
    pub position: f64,
    pub duration: f64,
    pub event: &'a str,
}

pub fn parse_request(msg: &Value) -> Option<Request> {
    fn s(v: &Value, k: &str) -> String {
        v.get(k).and_then(|x| x.as_str()).unwrap_or("").to_string()
    }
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
        Some(Item { id: if id.is_empty() { path.clone() } else { id }, path, url, title: s(v, "title"), subtitle: s(v, "subtitle"), subs })
    }
    let mut items: Vec<Item> = msg.get("items").and_then(|a| a.as_array()).map(|a| a.iter().filter_map(item).collect()).unwrap_or_default();
    if items.is_empty() {
        items.extend(item(msg)); // the simple one-item form
    }
    if items.is_empty() {
        return None;
    }
    let current = msg.get("current").and_then(|c| c.as_u64()).unwrap_or(0) as usize;
    Some(Request {
        title_id: s(msg, "titleId"),
        start: msg.get("start").and_then(|x| x.as_f64()).unwrap_or(0.0).max(0.0),
        current: current.min(items.len() - 1),
        items,
        token: None,
        geometry: None,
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

fn ipc_path(data: &Path) -> String {
    if cfg!(windows) {
        format!("\\\\.\\pipe\\nimbus-mpv-{}", std::process::id())
    } else {
        data.join("mpv.sock").to_string_lossy().to_string()
    }
}

pub fn mpv_args(mpv_ipc: &str, req: &Request, item: &Item, start: f64) -> Vec<String> {
    let mut a = vec![
        format!("--input-ipc-server={}", mpv_ipc),
        "--force-window=immediate".into(),
        "--no-terminal".into(),
        "--keep-open=no".into(),
        "--save-position-on-quit=no".into(),
        "--hwdec=auto-safe".into(),
        "--sub-ass-override=scale".into(),
        "--sub-auto=no".into(),
        "--osd-bar=yes".into(),
        "--cursor-autohide=1500".into(),
        "--no-border".into(),
        "--ontop".into(),
        format!("--title={}", if item.subtitle.is_empty() { item.title.clone() } else { format!("{} · {}", item.title, item.subtitle) }),
        format!("--force-media-title={}", if item.subtitle.is_empty() { item.title.clone() } else { format!("{} · {}", item.title, item.subtitle) }),
    ];
    if start > 1.0 {
        a.push(format!("--start={:.1}", start));
    }
    if let Some((w, h, x, y)) = req.geometry {
        if w >= 320 && h >= 200 {
            a.push(format!("--geometry={}x{}{:+}{:+}", w, h, x, y));
        }
    }
    for (u, _) in &item.subs {
        a.push(format!("--sub-file={}", u));
    }
    if req.token.is_some() {
        // Connected to another server: mpv starts idle and is told the address over its private IPC channel after
        // the sign-in header is set, so the token is never on a command line other programs could read.
        a.push("--idle=once".into());
    } else {
        a.push("--".into());
        a.push(item.url.clone());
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
}

impl Ipc {
    fn connect(path: &str, child: &mut Child) -> Option<Ipc> {
        let began = Instant::now();
        while began.elapsed() < Duration::from_secs(15) {
            if let Ok(Some(_)) = child.try_wait() {
                return None;
            }
            #[cfg(unix)]
            {
                if let Ok(s) = std::os::unix::net::UnixStream::connect(path) {
                    let _ = s.set_read_timeout(Some(Duration::from_millis(1500)));
                    if let Ok(r) = s.try_clone() {
                        return Some(Ipc { reader: BufReader::new(r), writer: s, next: 1 });
                    }
                }
            }
            #[cfg(windows)]
            {
                if let Ok(f) = std::fs::OpenOptions::new().read(true).write(true).open(path) {
                    if let Ok(r) = f.try_clone() {
                        return Some(Ipc { reader: BufReader::new(r), writer: f, next: 1 });
                    }
                }
            }
            std::thread::sleep(Duration::from_millis(150));
        }
        None
    }

    /// Send one command and wait for its answer (events in between are skipped).
    fn command(&mut self, args: Value) -> Option<Value> {
        let id = self.next;
        self.next += 1;
        let line = format!("{}\n", json!({ "command": args, "request_id": id }));
        self.writer.write_all(line.as_bytes()).ok()?;
        let _ = self.writer.flush();
        for _ in 0..200 {
            let mut buf = String::new();
            match self.reader.read_line(&mut buf) {
                Ok(0) => return None,
                Ok(_) => {
                    if let Ok(v) = serde_json::from_str::<Value>(buf.trim()) {
                        if v.get("request_id").and_then(|r| r.as_u64()) == Some(id) {
                            return Some(v);
                        }
                    }
                }
                Err(_) => return None,
            }
        }
        None
    }

    fn number(&mut self, prop: &str) -> Option<f64> {
        self.command(json!(["get_property", prop])).and_then(|v| v.get("data").and_then(|d| d.as_f64()))
    }
}

/// Plays the request to the end (or until the user closes mpv), reporting progress about every 5 seconds.
/// `stop` lets the app close the player (a new play request, quitting).
pub fn run(mpv: &Path, data: &Path, mut req: Request, stop: Arc<AtomicBool>, report: &dyn Fn(Progress)) {
    let pipe = ipc_path(data);
    let mut index = req.current;
    let mut start = req.start;
    loop {
        let item = match req.items.get(index) {
            Some(i) => i.clone(),
            None => break,
        };
        #[cfg(unix)]
        let _ = std::fs::remove_file(&pipe);
        let mut cmd = Command::new(mpv);
        cmd.args(mpv_args(&pipe, &req, &item, start)).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x0800_0000);
        }
        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                crate::server::log(data, &format!("mpv did not start: {}", e));
                break;
            }
        };
        let mut ipc = Ipc::connect(&pipe, &mut child);
        if ipc.is_none() && req.token.is_some() {
            let _ = child.kill(); // idle with nothing to play and no way to tell it
        }
        if let Some(i) = ipc.as_mut() {
            if let Some(t) = &req.token {
                let _ = i.command(json!(["set_property", "http-header-fields", format!("Authorization: Bearer {}", t)]));
                let _ = i.command(json!(["loadfile", item.url]));
            }
            let _ = i.command(json!(["keybind", "ESC", "quit"]));
            if let Some((_, off)) = item.subs.first() {
                if off.abs() > 0.001 {
                    let _ = i.command(json!(["set_property", "sub-delay", off]));
                }
            }
        }
        let (mut pos, mut dur) = (start, 0.0f64);
        let mut last = Instant::now() - Duration::from_secs(10);
        let ended;
        loop {
            if stop.load(Ordering::SeqCst) {
                let _ = child.kill();
            }
            if let Ok(Some(_)) = child.try_wait() {
                ended = dur > 0.0 && pos >= dur - 3.0;
                break;
            }
            if last.elapsed() >= Duration::from_secs(5) {
                last = Instant::now();
                if let Some(i) = ipc.as_mut() {
                    if let Some(p) = i.number("time-pos") {
                        pos = p;
                    }
                    if let Some(d) = i.number("duration") {
                        dur = d;
                    }
                    if dur > 0.0 {
                        report(Progress { item: &item, title_id: &req.title_id, position: pos, duration: dur, event: "progress" });
                    }
                }
            }
            std::thread::sleep(Duration::from_millis(300));
        }
        let _ = child.wait();
        #[cfg(unix)]
        let _ = std::fs::remove_file(&pipe);
        let more = ended && index + 1 < req.items.len() && !stop.load(Ordering::SeqCst);
        if dur > 0.0 {
            report(Progress { item: &item, title_id: &req.title_id, position: if ended { dur } else { pos }, duration: dur, event: if ended { "ended" } else { "closed" } });
        }
        if !more {
            if ended && dur > 0.0 {
                report(Progress { item: &item, title_id: &req.title_id, position: dur, duration: dur, event: "closed" });
            }
            break;
        }
        index += 1; // next episode
        start = 0.0;
        req.current = index;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_a_show_request() {
        let msg = json!({"action": "play", "titleId": "show:x", "start": 12.5, "current": 1, "items": [
            {"id": "a.mkv", "path": "a.mkv", "url": "http://127.0.0.1:8317/media/a.mkv", "title": "X", "subtitle": "S1:E1"},
            {"id": "b.mkv", "path": "b.mkv", "url": "http://127.0.0.1:8317/media/b.mkv", "title": "X", "subtitle": "S1:E2",
             "subtitles": [{"url": "http://127.0.0.1:8317/subs/b.srt", "offset": -1.5}]}
        ]});
        let r = parse_request(&msg).unwrap();
        assert_eq!(r.items.len(), 2);
        assert_eq!(r.current, 1);
        assert_eq!(r.start, 12.5);
        assert_eq!(r.items[1].subs, vec![("http://127.0.0.1:8317/subs/b.srt".to_string(), -1.5)]);
    }

    #[test]
    fn parses_the_simple_form_and_rejects_empty() {
        let r = parse_request(&json!({"action": "play", "id": "a", "path": "a.mkv", "url": "http://h/media/a.mkv", "start": -4})).unwrap();
        assert_eq!(r.items.len(), 1);
        assert_eq!(r.start, 0.0);
        assert!(parse_request(&json!({"action": "play", "items": []})).is_none());
        let r = parse_request(&json!({"action": "play", "current": 9, "items": [{"url": "http://h/a"}]})).unwrap();
        assert_eq!(r.current, 0);
    }

    #[test]
    fn mpv_command_line() {
        let item = Item { url: "http://127.0.0.1:8317/media/a.mkv".into(), title: "Film".into(), subs: vec![("http://127.0.0.1:8317/subs/a.srt".into(), 0.0)], ..Default::default() };
        let mut req = Request { geometry: Some((1280, 720, -10, 40)), items: vec![item.clone()], ..Default::default() };
        let a = mpv_args("/tmp/x.sock", &req, &item, 90.0);
        assert!(a.contains(&"--start=90.0".to_string()));
        assert!(a.contains(&"--geometry=1280x720-10+40".to_string()));
        assert!(a.contains(&"--sub-file=http://127.0.0.1:8317/subs/a.srt".to_string()));
        assert_eq!(a[a.len() - 2], "--");
        assert_eq!(a[a.len() - 1], item.url);
        req.token = Some("secret-token".into());
        let a = mpv_args("/tmp/x.sock", &req, &item, 90.0);
        assert!(a.contains(&"--idle=once".to_string()));
        assert!(!a.iter().any(|x| x.contains("secret-token") || x.contains("/media/")), "neither the token nor the address may be on the command line");
    }

    #[test]
    fn only_trusted_addresses_play() {
        let trusted = vec!["http://127.0.0.1:8317".to_string()];
        assert!(playable_url("http://127.0.0.1:8317/media/a.mkv", &trusted));
        assert!(!playable_url("http://evil.example/a.mkv", &trusted));
        assert!(!playable_url("file:///etc/passwd", &trusted));
        assert!(!playable_url("--script=/tmp/x.lua", &trusted));
    }
}
