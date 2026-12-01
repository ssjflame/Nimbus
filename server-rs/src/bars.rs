//! Burned-in black bar detection (letterbox / pillarbox) for the native player's display-only crop.
//! Port of ../server/bars.py: same decision rules, same data/bars.json cache, same answers on
//! GET /api/bars?video= and POST /api/bars/playing.
//!
//! Files on a remote library folder are never scanned during playback, so the server scans in the background
//! while nothing is playing and the app picks the answer up the next time the title is opened.
use crate::util::now;
use regex::Regex;
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};
use std::time::Duration;

const VERSION: i64 = 1;
const LIMIT: &str = "0.094";
const MIN_REMOVED: f64 = 0.06;
const TOL: i64 = 8;
const FIRST: [f64; 4] = [0.15, 0.38, 0.62, 0.85];
const IDLE_SECONDS: f64 = 90.0; // the native player reported playback within this long -> wait

/// (w, h, x, y)
pub type Crop = (i64, i64, i64, i64);

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

fn rest() -> Vec<f64> {
    (0..12).map(|i| 0.04 + i as f64 * (0.92 / 11.0)).collect()
}

/// Last `crop=W:H:X:Y` in ffmpeg's cropdetect log (missing / negative = black frame -> None).
pub fn parse_crop_line(text: &str) -> Option<Crop> {
    static RE: OnceLock<Regex> = OnceLock::new();
    let re = RE.get_or_init(|| Regex::new(r"crop=(-?\d+):(-?\d+):(-?\d+):(-?\d+)").expect("regex"));
    let m = re.captures_iter(text).last()?;
    let g = |i: usize| m.get(i).and_then(|x| x.as_str().parse::<i64>().ok());
    let (w, h, x, y) = (g(1)?, g(2)?, g(3)?, g(4)?);
    if w <= 0 || h <= 0 || x < 0 || y < 0 {
        return None;
    }
    Some((w, h, x, y))
}

fn usable(c: Option<Crop>, width: i64, height: i64) -> Option<Crop> {
    c.filter(|c| c.0 > width / 3 && c.1 > height / 3)
}

fn union(samples: &[Crop]) -> Crop {
    let x1 = samples.iter().map(|c| c.2).min().unwrap_or(0);
    let y1 = samples.iter().map(|c| c.3).min().unwrap_or(0);
    let x2 = samples.iter().map(|c| c.2 + c.0).max().unwrap_or(0);
    let y2 = samples.iter().map(|c| c.3 + c.1).max().unwrap_or(0);
    (x2 - x1, y2 - y1, x1, y1)
}

/// mod-2 crop inside the frame (chroma-subsampled video can't start/end on odd lines)
fn even(c: Crop, width: i64, height: i64) -> Crop {
    let (mut w, mut h, mut x, mut y) = c;
    x += x % 2;
    y += y % 2;
    w = (w - (w % 2)).min(width - x);
    h = (h - (h % 2)).min(height - y);
    w -= w % 2;
    h -= h % 2;
    (w, h, x, y)
}

/// Each side that would be cropped must be reached by at least half the samples.
fn edges_agree(samples: &[Crop], u: Crop) -> bool {
    let (w, h, x, y) = u;
    let need = (samples.len() + 1) / 2;
    let count = |f: &dyn Fn(&Crop) -> bool| samples.iter().filter(|c| f(*c)).count() >= need;
    count(&|c| (c.2 - x).abs() <= TOL)
        && count(&|c| ((c.2 + c.0) - (x + w)).abs() <= TOL)
        && count(&|c| (c.3 - y).abs() <= TOL)
        && count(&|c| ((c.3 + c.1) - (y + h)).abs() <= TOL)
}

fn full_frame(c: &Crop, width: i64, height: i64) -> bool {
    c.0 >= width - TOL && c.1 >= height - TOL
}

fn removes_enough(c: Crop, width: i64, height: i64) -> bool {
    (height - c.1) as f64 / height as f64 >= MIN_REMOVED || (width - c.0) as f64 / width as f64 >= MIN_REMOVED
}

/// After the first 4 samples: clearly nothing to crop (a full-frame sample, or the union keeps ~everything).
pub fn quick_reject(samples: &[Crop], width: i64, height: i64) -> bool {
    if samples.is_empty() {
        return true;
    }
    if samples.iter().any(|c| full_frame(c, width, height)) {
        return true;
    }
    !removes_enough(union(samples), width, height)
}

/// Pure decision step.
pub fn decide(samples: &[Crop], width: i64, height: i64) -> Option<Crop> {
    if samples.len() < 12 {
        return None;
    }
    if samples.iter().any(|c| full_frame(c, width, height)) {
        return None;
    }
    let u = union(samples);
    if !edges_agree(samples, u) {
        return None;
    }
    if !removes_enough(u, width, height) {
        return None;
    }
    let u = even(u, width, height);
    if u.0 > 0 && u.1 > 0 {
        Some(u)
    } else {
        None
    }
}

fn mpv_value(c: Crop) -> String {
    format!("{}x{}+{}+{}", c.0, c.1, c.2, c.3)
}

fn find_bin(name: &str) -> Option<PathBuf> {
    let mut dirs: Vec<PathBuf> = std::env::var_os("PATH").map(|p| std::env::split_paths(&p).collect()).unwrap_or_default();
    dirs.extend(["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"].iter().map(PathBuf::from));
    dirs.iter().map(|d| d.join(name)).find(|c| c.is_file())
}

/// One cropdetect sample at `at` seconds. None = unreadable, timed out or aborted.
fn sample(ffmpeg: &Path, path: &Path, at: f64, abort: &dyn Fn() -> bool) -> Option<Crop> {
    let args: Vec<String> = vec![
        "-hide_banner".into(), "-nostdin".into(), "-loglevel".into(), "info".into(), "-ss".into(), format!("{:.1}", at),
        "-i".into(), path.to_string_lossy().into_owned(), "-frames:v".into(), "8".into(), "-an".into(), "-sn".into(), "-dn".into(),
        "-vf".into(), format!("cropdetect=limit={}:round=2:reset=0", LIMIT), "-f".into(), "null".into(), "-".into(),
    ];
    let mut cmd = match find_bin("nice") {
        Some(nice) => {
            let mut c = Command::new(nice);
            c.arg("-n").arg("19").arg(ffmpeg);
            c
        }
        None => Command::new(ffmpeg),
    };
    cmd.args(&args).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::piped());
    let mut child = cmd.spawn().ok()?;
    let mut err = child.stderr.take()?;
    let reader = std::thread::spawn(move || {
        let mut buf = vec![];
        let _ = std::io::Read::read_to_end(&mut err, &mut buf);
        buf
    });
    let until = now() + 20.0;
    loop {
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) => {
                if now() > until || abort() {
                    let _ = child.kill();
                    let _ = child.wait();
                    return None;
                }
                std::thread::sleep(Duration::from_millis(100));
            }
            Err(_) => return None,
        }
    }
    let text = String::from_utf8_lossy(&reader.join().unwrap_or_default()).into_owned();
    parse_crop_line(&text)
}

/// None = gave up (aborted / unreadable), else "none" or "WxH+X+Y". `take(at)` gives one sample.
pub fn detect(width: i64, height: i64, duration: f64, abort: &dyn Fn() -> bool, take: &mut dyn FnMut(f64) -> Option<Crop>) -> Option<String> {
    let mut samples: Vec<Crop> = vec![];
    for f in FIRST {
        if abort() {
            return None;
        }
        if let Some(c) = usable(take(duration * f), width, height) {
            samples.push(c);
        }
    }
    if samples.len() < 3 {
        return None;
    }
    if quick_reject(&samples, width, height) {
        return Some("none".into());
    }
    for f in rest() {
        if abort() {
            return None;
        }
        if let Some(c) = usable(take(duration * f), width, height) {
            samples.push(c);
        }
    }
    Some(decide(&samples, width, height).map(mpv_value).unwrap_or_else(|| "none".into()))
}

struct Inner {
    queue: Vec<String>,
    running: bool,
    state: String,
    cache: Option<Map<String, Value>>,
}

/// One background worker. Results cached in <data>/bars.json keyed by real path + size.
pub struct Scanner {
    file: PathBuf,
    ffmpeg: PathBuf,
    ffprobe: Option<PathBuf>,
    inner: Mutex<Inner>,
    last_play: Mutex<f64>,
}

static SC: OnceLock<Option<Arc<Scanner>>> = OnceLock::new();

/// The scanner of this server; None without ffmpeg.
pub fn scanner(data: &Path) -> Option<Arc<Scanner>> {
    SC.get_or_init(|| {
        let ffmpeg = find_bin("ffmpeg")?;
        Some(Arc::new(Scanner {
            file: data.join("bars.json"),
            ffmpeg,
            ffprobe: find_bin("ffprobe"),
            inner: Mutex::new(Inner { queue: vec![], running: false, state: "idle".into(), cache: None }),
            last_play: Mutex::new(0.0),
        }))
    })
    .clone()
}

fn key(path: &Path) -> Option<String> {
    let size = std::fs::metadata(path).ok()?.len();
    let real = path.canonicalize().ok()?;
    Some(format!("{}|{}|v{}", real.to_string_lossy(), size, VERSION))
}

impl Scanner {
    fn load<'a>(&self, g: &'a mut Inner) -> &'a mut Map<String, Value> {
        if g.cache.is_none() {
            let m = std::fs::read(&self.file).ok().and_then(|b| serde_json::from_slice::<Value>(&b).ok()).and_then(|v| v.as_object().cloned()).unwrap_or_default();
            g.cache = Some(m);
        }
        g.cache.get_or_insert_with(Map::new)
    }

    pub fn cached(&self, path: &Path) -> Option<String> {
        let k = key(path)?;
        let mut g = lock(&self.inner);
        let hit = self.load(&mut g).get(&k).and_then(|v| v.as_str()).map(|s| s.to_string());
        hit
    }

    fn store(&self, path: &Path, value: &str) {
        let Some(k) = key(path) else { return };
        let mut g = lock(&self.inner);
        let c = self.load(&mut g);
        c.insert(k, json!(value));
        if c.len() > 5000 {
            let old: Vec<String> = c.keys().take(c.len() - 5000).cloned().collect();
            for o in old {
                c.remove(&o);
            }
        }
        let mut name = self.file.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
        name.push_str(".tmp");
        let tmp = self.file.with_file_name(name);
        if let Ok(text) = serde_json::to_string(&Value::Object(c.clone())) {
            if std::fs::write(&tmp, text).is_ok() {
                let _ = std::fs::rename(&tmp, &self.file);
            }
        }
    }

    /// The native player pings while a video plays (POST /api/bars/playing).
    pub fn playing(&self) {
        *lock(&self.last_play) = now();
    }

    fn should_wait(&self) -> bool {
        // a conversion in progress needs the disk and the CPU more than a background scan does
        crate::legacystream::busy() || crate::transcode::any_busy() || now() - *lock(&self.last_play) < IDLE_SECONDS
    }

    pub fn enqueue(self: &Arc<Self>, path: &Path) {
        let sp = path.to_string_lossy().into_owned();
        let mut g = lock(&self.inner);
        if g.queue.contains(&sp) {
            return;
        }
        g.queue.push(sp);
        if !g.running {
            g.running = true;
            let me = self.clone();
            std::thread::spawn(move || me.run());
        }
    }

    pub fn status(&self, path: Option<&Path>) -> Value {
        let g = lock(&self.inner);
        let mut st = json!({"queue": g.queue.len(), "state": g.state});
        if let Some(p) = path {
            st["queued"] = json!(g.queue.contains(&p.to_string_lossy().into_owned()));
        }
        st
    }

    /// (width, height, duration, rotation)
    fn probe(&self, path: &Path) -> Option<(i64, i64, f64, i64)> {
        let fp = self.ffprobe.as_ref()?;
        let mut cmd = Command::new(fp);
        cmd.args(["-v", "error", "-select_streams", "v:0", "-show_entries",
                  "stream=width,height:stream_tags=rotate:stream_side_data=rotation:format=duration", "-of", "json"])
            .arg(path)
            .stdin(Stdio::null())
            .stderr(Stdio::null());
        let out = cmd.output().ok()?;
        let d: Value = serde_json::from_slice(&out.stdout).ok()?;
        let s = d.get("streams").and_then(|v| v.as_array()).and_then(|a| a.first()).cloned().unwrap_or_else(|| json!({}));
        let num = |v: Option<&Value>| -> f64 {
            match v {
                Some(Value::Number(n)) => n.as_f64().unwrap_or(0.0),
                Some(Value::String(t)) => t.trim().parse().unwrap_or(0.0),
                _ => 0.0,
            }
        };
        let mut rot = num(s.get("tags").and_then(|t| t.get("rotate"))) as i64;
        if let Some(list) = s.get("side_data_list").and_then(|v| v.as_array()) {
            for sd in list {
                if sd.get("rotation").is_some() {
                    rot = num(sd.get("rotation")) as i64;
                }
            }
        }
        Some((num(s.get("width")) as i64, num(s.get("height")) as i64, num(d.get("format").and_then(|f| f.get("duration"))), rot))
    }

    fn set_state(&self, s: &str) {
        lock(&self.inner).state = s.to_string();
    }

    fn run(&self) {
        loop {
            let path = {
                let mut g = lock(&self.inner);
                match g.queue.first().cloned() {
                    Some(p) => p,
                    None => {
                        g.state = "idle".into();
                        g.running = false;
                        return;
                    }
                }
            };
            // (a None result that wasn't an interruption = unreadable file: dropped, not cached, retried next play)
            while self.should_wait() {
                self.set_state("waiting (playback)");
                std::thread::sleep(Duration::from_secs(5));
            }
            self.set_state("scanning");
            let p = PathBuf::from(&path);
            let mut res: Option<String> = None;
            if self.cached(&p).is_none() && p.is_file() {
                res = match self.probe(&p) {
                    Some((w, h, dur, rot)) if w != 0 && h != 0 && dur > 120.0 => {
                        if rot % 180 != 0 {
                            Some("none".into()) // rotated (phone) video: crop coordinates would be sideways
                        } else {
                            let abort = || self.should_wait();
                            let mut take = |at: f64| sample(&self.ffmpeg, &p, at, &abort);
                            detect(w, h, dur, &abort, &mut take)
                        }
                    }
                    _ => Some("none".into()),
                };
                if let Some(r) = &res {
                    self.store(&p, r);
                }
            }
            let interrupted = res.is_none() && self.should_wait();
            let mut g = lock(&self.inner);
            if interrupted && g.queue.first() == Some(&path) {
                continue; // interrupted by playback: keep it at the front, wait, retry
            }
            g.queue.retain(|q| q != &path);
        }
    }
}

/// GET /api/bars?video=<id> for an already-resolved video file.
pub fn answer(data: &Path, video: &Path) -> Value {
    let sc = scanner(data);
    let hit = sc.as_ref().and_then(|s| s.cached(video));
    if hit.is_none() {
        if let Some(s) = &sc {
            s.enqueue(video);
        }
    }
    let crop = match hit.as_deref() {
        None | Some("none") => Value::Null,
        Some(c) => json!(c),
    };
    let status = match &sc {
        Some(s) => s.status(Some(video)),
        None => json!({"state": "unavailable"}),
    };
    json!({"crop": crop, "known": hit.is_some(), "status": status})
}

/// POST /api/bars/playing
pub fn heartbeat(data: &Path) -> Value {
    if let Some(s) = scanner(data) {
        s.playing();
    }
    json!({"ok": true})
}

/// Plugged into routes::dispatch.
pub fn endpoints(c: &crate::routes::Ctx) -> Option<crate::http::Resp> {
    use crate::http::Resp;
    if c.get() && c.path == "/api/bars" {
        // burned-in black bars for the native player: cached answer, else queued
        return Some(match crate::transcode::video_file(&c.app.lib, &c.q("video")) {
            Ok(f) => Resp::json(&answer(&c.app.data, &f), 200),
            Err(e) => Resp::error(404, &e),
        });
    }
    if c.post() && c.path == "/api/bars/playing" {
        // native player heartbeat: background bar scans wait while a video plays
        return Some(Resp::json(&heartbeat(&c.app.data), 200));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    const W: i64 = 1920;
    const H: i64 = 1080;
    const LB: Crop = (1920, 800, 0, 140);

    fn rep(c: Crop, n: usize) -> Vec<Crop> {
        vec![c; n]
    }

    #[test]
    fn decisions() {
        assert_eq!(decide(&rep(LB, 16), W, H), Some(LB));
        let mut v = rep(LB, 13);
        v.extend(rep((1920, 620, 0, 230), 3));
        assert_eq!(decide(&v, W, H), Some(LB), "dark scenes don't veto");
        let mut v = rep(LB, 12);
        v.extend(rep((1500, 600, 200, 240), 4));
        assert_eq!(decide(&v, W, H), Some(LB), "dark scene narrower too");
        let mut v = rep(LB, 15);
        v.push((1920, 1080, 0, 0));
        assert_eq!(decide(&v, W, H), None, "imax full frame");
        let mut v = rep(LB, 12);
        v.extend(rep((1920, 1010, 0, 35), 4));
        assert_eq!(decide(&v, W, H), None, "imax 1.90 minority");
        assert_eq!(decide(&rep(LB, 8), W, H), None, "too few");
        assert_eq!(decide(&rep((1920, 1040, 0, 20), 16), W, H), None, "tiny bars");
        assert_eq!(decide(&rep((1440, 1080, 240, 0), 16), W, H), Some((1440, 1080, 240, 0)), "pillarbox");
        assert_eq!(decide(&rep((1919, 799, 1, 141), 16), W, H), Some((1918, 798, 2, 142)), "odd coords evened");
        assert_eq!(decide(&rep((1920, 800, 0, 131), 16), W, H), Some((1920, 800, 0, 132)), "asym");
    }

    #[test]
    fn quick_and_parse() {
        assert!(quick_reject(&[LB, LB, (1920, 1080, 0, 0)], W, H));
        assert!(!quick_reject(&[LB, LB, LB, (1920, 600, 0, 240)], W, H));
        assert_eq!(parse_crop_line("crop=-1904:-1072:1912:1080"), None);
        assert_eq!(parse_crop_line("crop=10:10:0:0\n... crop=1920:800:0:140\n"), Some(LB));
    }

    #[test]
    fn detect_with_fake_samples() {
        let never = || false;
        let mut take = |_at: f64| Some(LB);
        assert_eq!(detect(W, H, 7200.0, &never, &mut take), Some("1920x800+0+140".to_string()));
        let mut none = |_at: f64| -> Option<Crop> { None };
        assert_eq!(detect(W, H, 7200.0, &never, &mut none), None);
        let always = || true;
        let mut take = |_at: f64| Some(LB);
        assert_eq!(detect(W, H, 7200.0, &always, &mut take), None);
    }
}
