//! On-the-fly conversion while streaming (HLS). Port of ../server/transcode.py, same HTTP behaviour.
//!
//! A session is one viewer watching one file at one quality. ffmpeg writes ~4 s MPEG-TS segments into a temp
//! folder; the playlist is written up front for the whole film (segment N always covers N*4 .. N*4+4 s), so a
//! player can seek anywhere: asking for a segment that isn't there restarts ffmpeg at that boundary.
//!
//!   POST /api/stream/start   {video, quality, audio, channels, subs: {burn: idx}, start, kbps, client}
//!   GET  /api/stream/<id>/master.m3u8 | video.m3u8 | seg-<n>.ts
//!   POST /api/stream/stop    {session}
//!   Auto (adaptive): the master lists a ladder; each step has v-<name>.m3u8 and s-<name>-<n>.ts and is converted
//!   only while a player is asking for it (all steps cut at the same 4 s boundaries, so players switch cleanly).
//!   GET  /api/stream/qualities?video=   GET|POST /api/stream/settings   GET /api/stream/status
use crate::http::Resp;
use crate::util::{now, quote, read_json, token_urlsafe, truthy, write_json};
use regex::Regex;
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};
use std::time::{Duration, Instant};

const SEG: f64 = 4.0;
const ORDER: [&str; 5] = ["2160p", "1080p", "720p", "480p", "saver"];
const IDLE_KILL: f64 = 45.0; // seconds without a request -> stop ffmpeg (the segments stay)
const IDLE_DROP: f64 = 600.0; // seconds without a request -> forget the session and delete its files
const AHEAD: i64 = 40; // segments ffmpeg may run ahead of the viewer before it is paused (~2.5 min)
const BEHIND: i64 = 15; // segments kept behind the viewer
const GRACE: f64 = 8.0; // adaptive: seconds a step nobody asks for any more keeps converting
const AUTO_STEPS: [&str; 5] = ["saver", "480p", "720p", "1080p", "2160p"];
const PREF_CHOICES: [&str; 9] = ["auto", "highest", "1080p", "720p", "480p", "saver", "datasaver", "original", "2160p"];
const WAIT: f64 = 40.0; // seconds a segment request waits for ffmpeg
const TEXT_SUB_CODECS: [&str; 7] = ["subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"];

/// name -> (max height, video kbit/s, audio kbit/s stereo)
fn ladder(name: &str) -> Option<(i64, i64, i64)> {
    match name {
        "2160p" => Some((2160, 16000, 192)),
        "1080p" => Some((1080, 6000, 160)),
        "720p" => Some((720, 3000, 128)),
        "480p" => Some((480, 1200, 96)),
        "saver" => Some((360, 600, 64)), // "Data saver": 360p at about 0.7 Mbit/s all in
        _ => None,
    }
}

fn label(q: &str) -> &str {
    match q {
        "original" => "Original",
        "2160p" => "4K",
        "1080p" => "1080p",
        "720p" => "720p",
        "480p" => "480p",
        "saver" => "Data saver",
        "auto" => "Auto",
        "highest" => "Highest",
        other => other,
    }
}

fn order_index(name: &str) -> usize {
    ORDER.iter().position(|x| *x == name).unwrap_or(ORDER.len())
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

fn find_bin(name: &str) -> Option<PathBuf> {
    crate::util::find_tool(name)
}

/// Run a command and collect its standard output; give up (and kill it) after `limit`.
fn run_out(mut cmd: Command, limit: Duration) -> Option<String> {
    let mut child = cmd.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn().ok()?;
    let mut out = child.stdout.take()?;
    let reader = std::thread::spawn(move || {
        let mut buf = vec![];
        let _ = std::io::Read::read_to_end(&mut out, &mut buf);
        buf
    });
    let t0 = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(_)) => return Some(String::from_utf8_lossy(&reader.join().unwrap_or_default()).into_owned()),
            Ok(None) if t0.elapsed() > limit => {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
            Ok(None) => std::thread::sleep(Duration::from_millis(30)),
            Err(_) => return None,
        }
    }
}

fn signal(pid: u32, sig: &str) {
    // Unix only: on Windows a `kill` on PATH is Git's MSYS one, which takes MSYS pids, not Windows ones
    if cfg!(not(unix)) {
        let _ = (pid, sig);
        return;
    }
    let _ = Command::new("kill").arg(sig).arg(pid.to_string()).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status();
}

fn even(n: f64) -> i64 {
    let n = n.round_ties_even() as i64;
    n - (n % 2)
}

fn vi(v: Option<&Value>) -> i64 {
    match v {
        Some(Value::Number(n)) => n.as_i64().unwrap_or_else(|| n.as_f64().unwrap_or(0.0) as i64),
        Some(Value::String(s)) => s.trim().parse().unwrap_or(0),
        _ => 0,
    }
}

fn vf(v: Option<&Value>) -> f64 {
    match v {
        Some(Value::Number(n)) => n.as_f64().unwrap_or(0.0),
        Some(Value::String(s)) => s.trim().parse().unwrap_or(0.0),
        _ => 0.0,
    }
}

fn is_json_int(v: &Value) -> Option<i64> {
    match v {
        Value::Number(n) if n.is_i64() || n.is_u64() => n.as_i64(),
        _ => None,
    }
}

fn arr(v: Option<&Value>) -> Vec<Value> {
    v.and_then(|x| x.as_array()).cloned().unwrap_or_default()
}

#[derive(Clone, Default)]
struct Caps {
    ffmpeg: bool,
    h264_videotoolbox: bool,
    libx264: bool,
    zscale: bool,
    tonemap: bool,
}

impl Caps {
    fn json(&self) -> Value {
        json!({"ffmpeg": self.ffmpeg, "h264_videotoolbox": self.h264_videotoolbox, "libx264": self.libx264,
               "zscale": self.zscale, "tonemap": self.tonemap})
    }
}

struct Run {
    proc: Option<Child>,
    run_start: i64,
    want: i64,
    paused: bool,
    prod: i64,
}

struct Session {
    id: String,
    f: PathBuf,
    rel: String,
    quality: String,
    burn: Option<i64>,
    audio: Option<i64>,
    duration: f64,
    probe: Value,
    owner: String,
    client: String,
    count: i64,
    dir: PathBuf,
    w: i64,
    h: i64,
    vb: i64,
    ch: i64,
    ab: i64,
    fps: f64,
    /// "seg-" for a single stream, "s-<step>-" for a step of an adaptive ladder
    prefix: String,
    run: Mutex<Run>,
    last: Mutex<f64>,
}

/// Auto: one viewer, several steps of the same film. Only the step a player is asking for is converted; a step
/// nobody asks for any more is stopped after GRACE seconds. Counts as one conversion.
struct Ladder {
    id: String,
    rel: String,
    owner: String,
    client: String,
    dir: PathBuf,
    names: Vec<String>,
    first: String,
    steps: HashMap<String, Arc<Session>>,
    current: Mutex<String>,
    seen: Mutex<HashMap<String, f64>>,
    last: Mutex<f64>,
}

/// A file path as the value of a quoted ffmpeg filter option (subtitles=filename='…'). Two parsers read it: the filter
/// graph (inside quotes everything is literal, so an apostrophe must leave the quotes: '\\'') and then the option
/// (which wants \\ before : ' , [ ] ; and itself). Without the apostrophe step a name like "It's…" broke the burn-in,
/// and whoever named the file could add filter options of their own.
fn filter_path(p: &str) -> String {
    p.replace('\\', "\\\\").replace(':', "\\:").replace('\'', "\\'\\''").replace(',', "\\,").replace('[', "\\[").replace(']', "\\]").replace(';', "\\;")
}

/// Whose conversion gives way when every slot is being watched: among the people other than `mine` who hold more than
/// one, the one holding the most (first such), and of theirs the least recently used. None when nobody is greedy.
fn greedy_victim(others: &[(String, f64)], mine: &str) -> Option<usize> {
    let mut held: Vec<(&str, Vec<usize>)> = Vec::new();
    for (i, (owner, _)) in others.iter().enumerate() {
        match held.iter_mut().find(|(k, _)| *k == owner.as_str()) {
            Some((_, v)) => v.push(i),
            None => held.push((owner.as_str(), vec![i])),
        }
    }
    let mut best: Option<&Vec<usize>> = None;
    for (k, v) in &held {
        if *k != mine && v.len() > 1 && best.map(|b| v.len() > b.len()).unwrap_or(true) {
            best = Some(v);
        }
    }
    best.and_then(|v| v.iter().copied().min_by(|a, b| others[*a].1.partial_cmp(&others[*b].1).unwrap_or(std::cmp::Ordering::Equal)))
}

/// What the reaper, the concurrency cap and the status list count as one conversion.
#[derive(Clone)]
enum Unit {
    One(Arc<Session>),
    Lad(Arc<Ladder>),
}

impl Unit {
    fn id(&self) -> &str {
        match self {
            Unit::One(s) => &s.id,
            Unit::Lad(l) => &l.id,
        }
    }
    fn owner(&self) -> &str {
        match self {
            Unit::One(s) => &s.owner,
            Unit::Lad(l) => &l.owner,
        }
    }
    fn client(&self) -> &str {
        match self {
            Unit::One(s) => &s.client,
            Unit::Lad(l) => &l.client,
        }
    }
    fn rel(&self) -> &str {
        match self {
            Unit::One(s) => &s.rel,
            Unit::Lad(l) => &l.rel,
        }
    }
    fn last(&self) -> f64 {
        match self {
            Unit::One(s) => s.last(),
            Unit::Lad(l) => l.last(),
        }
    }
    fn touch(&self) {
        match self {
            Unit::One(s) => s.touch(),
            Unit::Lad(l) => *lock(&l.last) = now(),
        }
    }
    fn running(&self) -> bool {
        match self {
            Unit::One(s) => s.running(),
            Unit::Lad(l) => l.steps.values().any(|s| s.running()),
        }
    }
    fn stop_proc(&self) {
        match self {
            Unit::One(s) => s.stop_proc(),
            Unit::Lad(l) => l.stop_proc(),
        }
    }
    fn throttle(&self) {
        match self {
            Unit::One(s) => {
                let mut r = lock(&s.run);
                s.throttle(&mut r);
            }
            Unit::Lad(l) => l.throttle(),
        }
    }
    fn trim(&self) {
        let one = |s: &Arc<Session>| {
            let want = lock(&s.run).want;
            s.trim(want);
        };
        match self {
            Unit::One(s) => one(s),
            Unit::Lad(l) => l.steps.values().for_each(one),
        }
    }
    fn close(&self) {
        match self {
            Unit::One(s) => s.close(),
            Unit::Lad(l) => {
                l.stop_proc();
                let _ = std::fs::remove_dir_all(&l.dir);
            }
        }
    }
    fn public(&self, encoder: &str) -> Value {
        match self {
            Unit::One(s) => s.public(encoder),
            Unit::Lad(l) => l.public(encoder),
        }
    }
}

impl Ladder {
    fn head(&self) -> &Arc<Session> {
        &self.steps[&self.first]
    }
    fn last(&self) -> f64 {
        self.steps.values().map(|s| s.last()).fold(*lock(&self.last), f64::max)
    }
    fn stop_proc(&self) {
        for s in self.steps.values() {
            s.stop_proc();
        }
    }
    fn seen_at(&self, name: &str) -> f64 {
        lock(&self.seen).get(name).copied().unwrap_or(0.0)
    }
    fn throttle(&self) {
        let t = now();
        let current = lock(&self.current).clone();
        for (name, s) in &self.steps {
            if s.running() {
                if *name != current && t - self.seen_at(name) > GRACE {
                    s.stop_proc();
                } else {
                    let mut r = lock(&s.run);
                    s.throttle(&mut r);
                }
            }
        }
    }
    fn master(&self, keep: &str) -> String {
        let q = if keep.is_empty() { String::new() } else { format!("?{}", keep) };
        let mut out: Vec<String> = vec!["#EXTM3U".into(), "#EXT-X-VERSION:3".into(), "#EXT-X-INDEPENDENT-SEGMENTS".into()];
        // players start on the first one listed
        let order = std::iter::once(&self.first).chain(self.names.iter().filter(|n| **n != self.first));
        for name in order {
            let s = &self.steps[name];
            let codecs = if arr(s.probe.get("audio")).is_empty() { "avc1.640028" } else { "avc1.640028,mp4a.40.2" };
            out.push(format!("#EXT-X-STREAM-INF:BANDWIDTH={},AVERAGE-BANDWIDTH={},RESOLUTION={}x{},CODECS=\"{}\"",
                             ((s.vb as f64 * 1.25 + s.ab as f64) * 1000.0) as i64, (s.vb + s.ab) * 1000, s.w, s.h, codecs));
            out.push(format!("v-{}.m3u8{}", name, q));
        }
        out.join("\n") + "\n"
    }
    fn public(&self, encoder: &str) -> Value {
        let f = self.head();
        let renditions: Vec<Value> = self
            .names
            .iter()
            .map(|n| {
                let s = &self.steps[n];
                json!({"id": n, "label": label(n), "width": s.w, "height": s.h, "kbps": s.vb + s.ab, "url": format!("/api/stream/{}/v-{}.m3u8", self.id, n)})
            })
            .collect();
        json!({"session": self.id, "url": format!("/api/stream/{}/master.m3u8", self.id), "quality": "auto", "label": "Auto",
               "adaptive": true, "current": lock(&self.current).clone(), "width": f.w, "height": f.h, "kbps": f.vb + f.ab,
               "duration": f.duration, "segment": SEG, "direct": false, "channels": f.ch, "encoder": encoder,
               "video": self.rel, "renditions": renditions})
    }
}

/// Ladder steps that make sense for a source of this (effective) height, smallest first.
fn auto_steps(eff: i64) -> Vec<String> {
    AUTO_STEPS.iter().filter(|name| **name == "saver" || **name == "480p" || eff == 0 || ladder(name).map(|l| l.0 as f64 <= eff as f64 * 1.12).unwrap_or(false)).map(|s| s.to_string()).collect()
}

/// A profile's Settings choice -> a quality id start() understands, or None.
fn norm_pref(v: Option<&Value>) -> Option<String> {
    let s = v?.as_str()?;
    if !PREF_CHOICES.contains(&s) {
        return None;
    }
    Some(if s == "datasaver" { "saver".into() } else { s.to_string() })
}

fn file_kbps(f: &Path, probe: &Value) -> f64 {
    let dur = vf(probe.get("duration"));
    match std::fs::metadata(f) {
        Ok(m) if dur > 0.0 => m.len() as f64 * 8.0 / 1000.0 / dur,
        _ => 0.0,
    }
}

/// Sound tracks, and picture subtitles (PGS / VobSub / DVB) that can be drawn into a converted picture.
fn tracks_json(probe: &Value, ai: Option<i64>, burn: Option<i64>) -> Value {
    let au = arr(probe.get("audio"));
    let ai = match ai {
        Some(i) if i >= 0 && (i as usize) < au.len() => i,
        _ => 0,
    };
    let lang_of = |v: &Value| v.get("lang").and_then(|l| l.as_str()).filter(|l| !l.is_empty()).unwrap_or("und").to_string();
    let shown = |lang: &str| if lang != "und" { lang.to_uppercase() } else { "Unknown".to_string() };
    let mut audio = vec![];
    for (i, a) in au.iter().enumerate() {
        let lang = lang_of(a);
        let chn = match vi(a.get("channels")) {
            0 => 2,
            c => c,
        };
        let mut lab = format!("{} · {}", shown(&lang), match chn {
            6 => "5.1".to_string(),
            8 => "7.1".to_string(),
            2 => "Stereo".to_string(),
            n => format!("{} ch", n),
        });
        let title = a.get("title").and_then(|v| v.as_str()).unwrap_or("");
        if !title.is_empty() && title.chars().count() < 30 {
            lab.push_str(" · ");
            lab.push_str(title);
        }
        audio.push(json!({"index": i, "lang": lang, "label": lab, "channels": chn, "selected": i as i64 == ai}));
    }
    let mut pics = vec![];
    for (i, sb) in arr(probe.get("subs")).iter().enumerate() {
        if !truthy(sb.get("text")) {
            let lang = lang_of(sb);
            let forced = truthy(sb.get("forced"));
            pics.push(json!({"index": i, "lang": lang, "forced": forced, "label": format!("{}{}", shown(&lang), if forced { " (Forced)" } else { "" }),
                             "selected": burn == Some(i as i64)}));
        }
    }
    json!({"audioTracks": audio, "pictureSubtitles": pics, "burn": burn})
}

fn merge(into: &mut Value, from: Value) {
    if let (Some(a), Value::Object(b)) = (into.as_object_mut(), from) {
        a.extend(b);
    }
}

pub struct Transcoder {
    ffmpeg: Option<PathBuf>,
    ffprobe: Option<PathBuf>,
    data: PathBuf,
    config: PathBuf,
    root: PathBuf,
    sessions: Mutex<HashMap<String, Arc<Session>>>,
    ladders: Mutex<HashMap<String, Arc<Ladder>>>,
    /// (file, subtitle stream) -> the canvas size picture subtitles were drawn for
    canvas: Mutex<HashMap<(String, i64), (i64, i64)>>,
    caps: Mutex<Option<Caps>>,
    hdr: Mutex<HashMap<String, bool>>,
    probes: Mutex<HashMap<String, Value>>,
    watchdog: Mutex<Option<Child>>,
    starting: Mutex<()>,
}

static TC: OnceLock<Arc<Transcoder>> = OnceLock::new();

/// true while any per-quality stream exists (false before the converter was ever used)
pub fn any_busy() -> bool {
    TC.get().map(|t| t.busy()).unwrap_or(false)
}

/// how many conversions have a running ffmpeg right now
pub fn running_count() -> usize {
    TC.get().map(|t| t.units().iter().filter(|u| u.running()).count()).unwrap_or(0)
}

/// The one converter of this server (made on first use; its temp folder is nimbus-stream-<pid>).
pub fn get(data: &Path, config: &Path) -> Arc<Transcoder> {
    TC.get_or_init(|| {
        let root = std::env::temp_dir().join(format!("nimbus-stream-{}", std::process::id()));
        if root.exists() {
            let _ = std::fs::remove_dir_all(&root); // leftovers from a crash
        }
        let t = Arc::new(Transcoder {
            ffmpeg: find_bin("ffmpeg"),
            ffprobe: find_bin("ffprobe"),
            data: data.to_path_buf(),
            config: config.to_path_buf(),
            root,
            sessions: Mutex::new(HashMap::new()),
            ladders: Mutex::new(HashMap::new()),
            canvas: Mutex::new(HashMap::new()),
            caps: Mutex::new(None),
            hdr: Mutex::new(HashMap::new()),
            probes: Mutex::new(HashMap::new()),
            watchdog: Mutex::new(None),
            starting: Mutex::new(()),
        });
        let t2 = t.clone();
        std::thread::spawn(move || t2.reaper());
        t
    })
    .clone()
}

/// loopback | private (your LAN) | tailscale | public — the Python server's remote.classify
pub fn classify(ip: &str) -> &'static str {
    let Ok(addr) = ip.parse::<std::net::IpAddr>() else { return "public" };
    let v4 = match addr {
        std::net::IpAddr::V4(a) => Some(a),
        std::net::IpAddr::V6(a) => a.to_ipv4_mapped(),
    };
    if let Some(a) = v4 {
        let o = a.octets();
        if a.is_loopback() {
            return "loopback";
        }
        if o[0] == 100 && (o[1] & 0xC0) == 64 {
            return "tailscale";
        }
        if a.is_private() || a.is_link_local() {
            return "private";
        }
        return "public";
    }
    if let std::net::IpAddr::V6(a) = addr {
        let s = a.segments();
        if a.is_loopback() {
            return "loopback";
        }
        if s[0] == 0xfd7a && s[1] == 0x115c && s[2] == 0xa1e0 {
            return "tailscale";
        }
        if (s[0] & 0xfe00) == 0xfc00 || (s[0] & 0xffc0) == 0xfe80 {
            return "private";
        }
    }
    "public"
}

impl Transcoder {
    pub fn has_ffmpeg(&self) -> bool {
        self.ffmpeg.is_some()
    }
    pub fn ffmpeg_path(&self) -> Option<PathBuf> {
        self.ffmpeg.clone()
    }
    pub fn ffprobe_path(&self) -> Option<PathBuf> {
        self.ffprobe.clone()
    }
    /// this ffmpeg has Apple's hardware H.264 encoder (the old browser stream uses it whenever it exists)
    pub fn has_videotoolbox(&self) -> bool {
        self.caps().h264_videotoolbox
    }
    /// the library id of the video a stream was started for
    pub fn session_video(&self, sid: &str) -> Option<String> {
        self.find(sid).map(|u| u.rel().to_string())
    }
    /// conversions running right now (bar scans wait for them)
    pub fn busy(&self) -> bool {
        !lock(&self.sessions).is_empty() || !lock(&self.ladders).is_empty()
    }

    // ---- settings
    pub fn settings(&self) -> Value {
        let cfg = read_json(&self.config);
        let mut out = Map::new();
        out.insert("lanDefault".into(), json!("auto"));
        out.insert("remoteDefault".into(), json!("auto"));
        out.insert("maxConcurrent".into(), json!(2));
        out.insert("hardware".into(), json!(true));
        out.insert("maxTempMB".into(), json!(4096));
        if let Some(s) = cfg.get("stream").and_then(|v| v.as_object()) {
            let keys: Vec<String> = out.keys().cloned().collect();
            for k in keys {
                if let Some(v) = s.get(&k) {
                    out.insert(k, v.clone());
                }
            }
        }
        Value::Object(out)
    }

    pub fn set_settings(&self, body: &Value) -> Result<Value, String> {
        let b = body.as_object().ok_or("Expected settings")?;
        let mut cur = self.settings();
        for k in ["lanDefault", "remoteDefault"] {
            if let Some(v) = b.get(k) {
                let ok = v.as_str().map(|s| s == "original" || s == "auto" || s == "highest" || ORDER.contains(&s)).unwrap_or(false);
                if !ok {
                    return Err("Unknown quality".into());
                }
                cur[k] = v.clone();
            }
        }
        if let Some(v) = b.get("maxConcurrent") {
            match is_json_int(v) {
                Some(n) if (1..=8).contains(&n) => cur["maxConcurrent"] = json!(n),
                _ => return Err("Conversions at once must be 1 to 8".into()),
            }
        }
        if let Some(v) = b.get("hardware") {
            cur["hardware"] = json!(truthy(Some(v)));
        }
        if let Some(v) = b.get("maxTempMB") {
            match is_json_int(v) {
                Some(n) if (256..=200000).contains(&n) => cur["maxTempMB"] = json!(n),
                _ => return Err("Temporary space must be 256 MB or more".into()),
            }
        }
        let mut cfg = read_json(&self.config);
        if !cfg.is_object() {
            cfg = json!({});
        }
        cfg["stream"] = cur.clone();
        write_json(&self.config, &cfg).map_err(|e| e.to_string())?;
        Ok(cur)
    }

    fn max_concurrent(&self) -> usize {
        vi(self.settings().get("maxConcurrent")).max(1) as usize
    }

    // ---- what this machine's ffmpeg can do
    fn caps(&self) -> Caps {
        if let Some(c) = lock(&self.caps).clone() {
            return c;
        }
        let mut out = Caps { ffmpeg: self.ffmpeg.is_some(), ..Default::default() };
        if let Some(ff) = &self.ffmpeg {
            let mut a = Command::new(ff);
            a.args(["-hide_banner", "-encoders"]);
            let mut b = Command::new(ff);
            b.args(["-hide_banner", "-filters"]);
            if let (Some(enc), Some(fil)) = (run_out(a, Duration::from_secs(15)), run_out(b, Duration::from_secs(15))) {
                out.h264_videotoolbox = enc.contains("h264_videotoolbox");
                out.libx264 = enc.contains("libx264");
                out.zscale = Regex::new(r"\bzscale\b").map(|r| r.is_match(&fil)).unwrap_or(false);
                out.tonemap = Regex::new(r"\btonemap\b").map(|r| r.is_match(&fil)).unwrap_or(false);
            }
        }
        *lock(&self.caps) = Some(out.clone());
        out
    }

    fn encoder(&self) -> &'static str {
        if truthy(self.settings().get("hardware")) && self.caps().h264_videotoolbox {
            "h264_videotoolbox"
        } else {
            "libx264"
        }
    }

    /// PQ / HLG source? (asks ffprobe once per file)
    fn is_hdr(&self, f: &Path) -> bool {
        let key = f.to_string_lossy().into_owned();
        if let Some(v) = lock(&self.hdr).get(&key) {
            return *v;
        }
        let mut hdr = false;
        if let Some(fp) = &self.ffprobe {
            let mut c = Command::new(fp);
            // the stream's tag and the first frame's: FFmpeg 8.1 reports the stream as "unknown" when only the
            // bitstream (not the container) says PQ, which would skip tone-mapping and wash the picture out
            c.args(["-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
                    "-show_entries", "stream=color_transfer:frame=color_transfer", "-of", "default=nw=1:nk=1"]).arg(f);
            if let Some(out) = run_out(c, Duration::from_secs(120)) {
                hdr = out.lines().any(|l| {
                    let t = l.trim().to_lowercase();
                    t == "smpte2084" || t == "arib-std-b67"
                });
            }
        }
        lock(&self.hdr).insert(key, hdr);
        hdr
    }

    /// ffprobe once per file version; cached in data/probe (the same files the Python server writes).
    pub fn probe(&self, f: &Path) -> Option<Value> {
        let fp = self.ffprobe.as_ref()?;
        let key = crate::media::file_key(f, "")?;
        if let Some(v) = lock(&self.probes).get(&key) {
            return Some(v.clone());
        }
        let cf = self.data.join("probe").join(format!("{}.json", key));
        if cf.exists() {
            let d = read_json(&cf);
            if d.as_object().map(|o| !o.is_empty()).unwrap_or(false) && d.get("v").and_then(|v| v.as_i64()) == Some(PROBE_VERSION) {
                lock(&self.probes).insert(key, d.clone());
                return Some(d);
            }
        }
        let mut c = Command::new(fp);
        c.args(["-v", "error", "-print_format", "json", "-show_format", "-show_streams"]).arg(f);
        let raw: Value = serde_json::from_str(&run_out(c, Duration::from_secs(180))?).ok()?;
        let streams = raw.get("streams").and_then(|v| v.as_array()).filter(|a| !a.is_empty())?;
        let empty = json!({});
        let fmt = raw.get("format").unwrap_or(&empty);
        let mut vid = Value::Null;
        let mut audio: Vec<Value> = vec![];
        let mut subs: Vec<Value> = vec![];
        let mut av = 0.0f64; // how long the picture and sound last (a subtitle track can run past them)
        for st in streams {
            let tags = st.get("tags").filter(|v| v.is_object()).unwrap_or(&empty);
            let disp = st.get("disposition").filter(|v| v.is_object()).unwrap_or(&empty);
            let kind0 = st.get("codec_type").and_then(|v| v.as_str()).unwrap_or("");
            if (kind0 == "video" || kind0 == "audio") && !truthy(disp.get("attached_pic")) {
                av = av.max(stream_seconds(st));
            }
            let lang = tags.get("language").and_then(|v| v.as_str()).filter(|s| !s.is_empty()).unwrap_or("und").to_lowercase();
            let codec = st.get("codec_name").cloned().unwrap_or(Value::Null);
            let title = tags.get("title").and_then(|v| v.as_str()).unwrap_or("");
            match st.get("codec_type").and_then(|v| v.as_str()).unwrap_or("") {
                "video" if !truthy(disp.get("attached_pic")) && vid.is_null() => {
                    let rate = st.get("avg_frame_rate").and_then(|v| v.as_str()).filter(|s| !s.is_empty()).unwrap_or("0/1");
                    let (num, den) = match rate.find('/') {
                        Some(i) => (&rate[..i], &rate[i + 1..]),
                        None => (rate, ""),
                    };
                    let d: f64 = den.parse().unwrap_or(0.0);
                    let fps = if !den.is_empty() && d != 0.0 { json!(((num.parse::<f64>().unwrap_or(0.0) / d) * 1000.0).round() / 1000.0) } else { Value::Null };
                    let pix = st.get("pix_fmt").and_then(|v| v.as_str()).unwrap_or("");
                    let level = st.get("level").filter(|v| truthy(Some(*v))).cloned().unwrap_or(json!(0));
                    vid = json!({"codec": codec, "profile": st.get("profile").and_then(|v| v.as_str()).unwrap_or(""), "level": level,
                                 "pix_fmt": pix, "width": st.get("width").cloned().unwrap_or(Value::Null),
                                 "height": st.get("height").cloned().unwrap_or(Value::Null), "fps": fps,
                                 "tenbit": pix.contains("10") || pix.contains("12")});
                }
                "audio" => {
                    let ch = st.get("channels").filter(|v| truthy(Some(*v))).cloned().unwrap_or(json!(2));
                    audio.push(json!({"index": audio.len(), "codec": codec, "channels": ch, "lang": lang, "title": title,
                                      "default": truthy(disp.get("default"))}));
                }
                "subtitle" => {
                    let text = codec.as_str().map(|c| TEXT_SUB_CODECS.contains(&c)).unwrap_or(false);
                    subs.push(json!({"index": subs.len(), "codec": codec, "lang": lang, "title": title,
                                     "forced": truthy(disp.get("forced")), "default": truthy(disp.get("default")), "text": text}));
                }
                _ => {}
            }
        }
        let mut dur = vf(fmt.get("duration"));
        if av > 0.0 && (dur <= 0.0 || av < dur) {
            dur = av; // the playable length: a longer subtitle track mustn't stretch the converted stream
        }
        let d = json!({"format": fmt.get("format_name").and_then(|v| v.as_str()).unwrap_or(""), "duration": dur,
                       "start": vf(fmt.get("start_time")), "video": vid, "audio": audio, "subs": subs, "v": PROBE_VERSION});
        let _ = write_json(&cf, &d);
        lock(&self.probes).insert(key, d.clone());
        Some(d)
    }

    /// -> 'original' or a ladder name. 'default' follows the settings for where the viewer is;
    /// 'auto' picks the best step the viewer's measured speed (kbit/s) can carry.
    fn resolve_quality(&self, quality: Option<&Value>, src_h: i64, kind: &str, kbps: Option<f64>) -> Result<String, String> {
        let s = self.settings();
        let mut q: String = match quality {
            Some(v) if truthy(Some(v)) => match v.as_str() {
                Some(t) => t.to_string(),
                None => return Err("Unknown quality".into()),
            },
            _ => "default".into(),
        };
        if q == "default" {
            let k = if kind == "loopback" || kind == "private" { "lanDefault" } else { "remoteDefault" };
            q = s.get(k).and_then(|v| v.as_str()).unwrap_or("original").to_string();
        }
        if q == "auto" {
            q = "1080p".into();
            if let Some(k) = kbps {
                q = "saver".into();
                for name in ["2160p", "1080p", "720p", "480p", "saver"] {
                    let (_, vb, ab) = ladder(name).unwrap_or((0, 0, 0));
                    if (vb + ab) as f64 <= 0.7 * k {
                        q = name.into();
                        break;
                    }
                }
            }
        }
        if q == "highest" {
            q = "original".into();
        }
        if q != "original" && ladder(&q).is_none() {
            return Err("Unknown quality".into());
        }
        if ["2160p", "1080p", "720p", "480p"].contains(&q.as_str()) && src_h != 0 {
            // never upscale: fall to the step that fits the source
            for name in ["2160p", "1080p", "720p", "480p"] {
                let mh = ladder(name).map(|l| l.0).unwrap_or(0);
                if order_index(name) >= order_index(&q) && ((mh as f64) <= (src_h.max(480) as f64) * 1.12 || name == "480p") {
                    q = name.into();
                    break;
                }
            }
        }
        Ok(q)
    }

    pub fn qualities(&self, lib: &crate::library::Library, video_rel: &str) -> Result<Value, String> {
        let f = video_file(lib, video_rel)?;
        let p = self.probe(&f).unwrap_or_else(|| json!({}));
        let h = vi(p["video"].get("height"));
        let w = vi(p["video"].get("width"));
        let eff = if w != 0 { h.max(w * 9 / 16) } else { h }; // 3840x1600 scope films still count as 4K
        let mut opts = vec![json!({"id": "original", "label": "Original", "detail": if h != 0 { format!("{}p", h) } else { String::new() }, "direct": true})];
        let can = self.caps().ffmpeg;
        if can {
            for name in ORDER {
                let (mh, vb, ab) = ladder(name).unwrap_or((0, 0, 0));
                if name != "saver" && name != "480p" && eff != 0 && (mh as f64) > (eff as f64) * 1.12 {
                    continue;
                }
                opts.push(json!({"id": name, "label": label(name), "detail": format!("{:.1} Mbit/s", (vb + ab) as f64 / 1000.0), "kbps": vb + ab}));
            }
            opts.push(json!({"id": "auto", "label": "Auto", "detail": "fits your connection"}));
        }
        let mut out = json!({"video": video_rel, "height": h, "width": w, "options": opts, "settings": self.settings(), "canConvert": can});
        merge(&mut out, tracks_json(&p, None, None)); // picture subtitles only show in a converted stream: players offer them here
        Ok(out)
    }

    // ---- sessions
    fn units(&self) -> Vec<Unit> {
        let mut out: Vec<Unit> = lock(&self.sessions).values().cloned().map(Unit::One).collect();
        out.extend(lock(&self.ladders).values().cloned().map(Unit::Lad));
        out
    }

    fn find(&self, sid: &str) -> Option<Unit> {
        if let Some(s) = lock(&self.sessions).get(sid) {
            return Some(Unit::One(s.clone()));
        }
        lock(&self.ladders).get(sid).cloned().map(Unit::Lad)
    }

    fn drop_unit(&self, u: &Unit) {
        lock(&self.sessions).remove(u.id());
        lock(&self.ladders).remove(u.id());
        u.close();
    }

    /// (width, height) the picture-subtitle stream idx was drawn for, or (0, 0) when the file doesn't say.
    fn sub_canvas(&self, f: &Path, idx: i64) -> (i64, i64) {
        let key = (f.to_string_lossy().into_owned(), idx);
        if let Some(wh) = lock(&self.canvas).get(&key) {
            return *wh;
        }
        let mut wh = (0, 0);
        if let Some(fp) = &self.ffprobe {
            let mut cmd = Command::new(fp);
            cmd.args(["-v", "error", "-select_streams", &format!("s:{}", idx), "-show_entries", "stream=width,height", "-of", "csv=p=0"]).arg(f);
            if let Some(out) = run_out(cmd, Duration::from_secs(120)) {
                let mut it = out.trim_start().split(|c: char| !c.is_ascii_digit());
                if let (Some(Ok(w)), Some(Ok(h))) = (it.next().map(|x| x.parse::<i64>()), it.next().map(|x| x.parse::<i64>())) {
                    wh = (w, h);
                }
            }
        }
        lock(&self.canvas).insert(key, wh);
        wh
    }

    /// Filter graph that draws picture subtitles (PGS / VobSub / DVB) onto the finished SDR frame. The video is
    /// shrunk and tone-mapped FIRST, so the subtitle keeps its own colours; the subtitle canvas is fitted to the
    /// frame's width and sits on its bottom edge.
    fn image_graph(&self, s: &Session, burn: i64, start: f64) -> String {
        let v = &s.probe["video"];
        let (sw, sh) = (vi(v.get("width")), vi(v.get("height")));
        let (cw, ch) = self.sub_canvas(&s.f, burn);
        let (tw, th) = if cw <= 0 || ch <= 0 || (cw, ch) == (sw, sh) { (s.w, s.h) } else { (s.w, even(s.w as f64 * ch as f64 / cw as f64).max(2)) };
        format!("[0:v:0]{}[v0];[0:s:{}]scale={}:{}:flags=bilinear[sb];[v0][sb]overlay=x=(W-w)/2:y=H-h:eof_action=pass:format=auto,format=yuv420p[v]",
                self.video_filter(s, start), burn, tw, th)
    }

    /// A tiny helper that outlives a crash / force-quit of the server and removes its ffmpegs and temp files.
    fn ensure_watchdog(&self) {
        // Unix only. On Windows `sh` is Git's MSYS shell when present: its `kill -0` doesn't know Windows pids, so the
        // loop ended at once and `pkill -KILL -f <root>/` killed every conversion the moment it started (empty log,
        // "Conversion stopped unexpectedly"). The desktop app ends the server's children itself there.
        if cfg!(not(unix)) {
            return;
        }
        let mut w = lock(&self.watchdog);
        if let Some(c) = w.as_mut() {
            if matches!(c.try_wait(), Ok(None)) {
                return;
            }
        }
        let script = "while kill -0 \"$1\" 2>/dev/null; do sleep 1; done; pkill -CONT -f \"$2/\"; pkill -KILL -f \"$2/\"; rm -rf \"$2\"";
        let mut cmd = Command::new("sh");
        cmd.arg("-c").arg(script).arg("nimbus-watchdog").arg(std::process::id().to_string()).arg(&self.root);
        cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            cmd.process_group(0);
        }
        *w = cmd.spawn().ok();
    }

    /// Keep at most maxConcurrent ffmpegs: stop one nobody is watching, else refuse.
    fn make_room(&self, me: &str, mine: &str) -> Result<(), String> {
        let limit = self.max_concurrent();
        let mut others: Vec<Unit> = self.units().into_iter().filter(|u| u.id() != me && u.running()).collect();
        while !others.is_empty() && others.len() >= limit {
            others.sort_by(|a, b| a.last().partial_cmp(&b.last()).unwrap_or(std::cmp::Ordering::Equal));
            if now() - others[0].last() < 12.0 {
                // fairness: one person must not hold every slot. If somebody else owns more than one running
                // conversion, their least recently used one makes room for this viewer.
                let held: Vec<(String, f64)> = others.iter().map(|u| (u.owner().to_string(), u.last())).collect();
                if let Some(i) = greedy_victim(&held, mine) {
                    others.remove(i).stop_proc();
                    continue;
                }
            }
            let idle = others.remove(0);
            if now() - idle.last() < 12.0 {
                let n = others.len() + 1;
                return Err(format!("The server is already converting {} other stream{}. Try Original quality, or wait a moment.", n, if n == 1 { "" } else { "s" }));
            }
            idle.stop_proc();
        }
        Ok(())
    }

    /// (Re)start ffmpeg for session `s` at segment n. Err(Busy text) when the server is full.
    fn start_at(&self, s: &Arc<Session>, n: i64) -> Result<(), String> {
        let _one = lock(&self.starting);
        s.stop_proc();
        self.make_room(&s.id, &s.owner)?; // the steps of a ladder share its id: together they are one conversion
        self.ensure_watchdog();
        if let Ok(rd) = std::fs::read_dir(&s.dir) {
            for e in rd.flatten() {
                if e.file_name().to_string_lossy().ends_with(".tmp") {
                    let _ = std::fs::remove_file(e.path());
                }
            }
        }
        let args = self.command(s, n);
        let Some(ff) = &self.ffmpeg else {
            let _ = std::fs::write(s.dir.join("ffmpeg.log"), "ffmpeg isn't installed\n");
            return Ok(());
        };
        let mut cmd = Command::new(ff);
        cmd.args(&args).stdin(Stdio::null()).stdout(Stdio::null());
        match std::fs::OpenOptions::new().create(true).append(true).open(s.dir.join("ffmpeg.log")) {
            Ok(logf) => {
                cmd.stderr(Stdio::from(logf));
            }
            Err(_) => {
                cmd.stderr(Stdio::null());
            }
        }
        let mut r = lock(&s.run);
        r.run_start = n;
        r.prod = n - 1;
        r.paused = false;
        r.proc = match cmd.spawn() {
            Ok(c) => Some(c),
            Err(e) => {
                // say why, instead of "Conversion stopped unexpectedly" with nothing in the log
                let why = format!("couldn't start ffmpeg ({}): {}\n", ff.display(), e);
                eprintln!("[stream] {}", why.trim());
                if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(s.dir.join("ffmpeg.log")) {
                    let _ = std::io::Write::write_all(&mut f, why.as_bytes());
                }
                None
            }
        };
        Ok(())
    }

    fn video_filter(&self, s: &Session, start: f64) -> String {
        let mut chain: Vec<String> = vec![];
        let subs = arr(s.probe.get("subs"));
        let text_burn = s.burn.map(|b| b >= 0 && (b as usize) < subs.len() && truthy(subs[b as usize].get("text"))).unwrap_or(false);
        if text_burn {
            // the subtitles filter reads the file from zero: give frames their real time, draw, then rebase
            let esc = filter_path(&s.f.to_string_lossy());
            chain.push(format!("setpts=PTS+{:.3}/TB", start));
            chain.push(format!("subtitles=filename='{}':si={}", esc, s.burn.unwrap_or(0)));
            chain.push("setpts=PTS-STARTPTS".into());
        }
        // shrink first: tone-mapping a 4K frame in floating point is far slower than doing it at the target size
        chain.push(format!("scale={}:{}:flags=bicubic", s.w, s.h));
        if self.is_hdr(&s.f) {
            let c = self.caps();
            if c.zscale && c.tonemap {
                chain.push("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv".into());
            }
            // else: no zscale in this ffmpeg -> colours come out flat (documented fallback)
        }
        chain.push("format=yuv420p".into());
        chain.join(",")
    }

    fn command(&self, s: &Session, n: i64) -> Vec<String> {
        let start = n as f64 * SEG;
        let enc = self.encoder();
        let au = arr(s.probe.get("audio"));
        let ai = match s.audio {
            Some(i) if i >= 0 && (i as usize) < au.len() => i,
            _ => 0,
        };
        let subs = arr(s.probe.get("subs"));
        let image_burn = s.burn.map(|b| b >= 0 && (b as usize) < subs.len() && !truthy(subs[b as usize].get("text"))).unwrap_or(false);
        let mut cmd: Vec<String> = ["-hide_banner", "-loglevel", "error", "-nostdin", "-y"].iter().map(|x| x.to_string()).collect();
        let mut add = |xs: &[&str]| cmd.extend(xs.iter().map(|x| x.to_string()));
        if enc == "h264_videotoolbox" {
            add(&["-hwaccel", "videotoolbox"]); // on a Mac, let the video chip decode too (4K HEVC is heavy in software)
        }
        // always seek, even to 0: that makes every run (and every step of an adaptive ladder) count time the same way
        add(&["-ss", &format!("{:.3}", start)]);
        add(&["-i", &s.f.to_string_lossy()]);
        if image_burn {
            add(&["-filter_complex", &self.image_graph(s, s.burn.unwrap_or(0), start), "-map", "[v]"]);
        } else {
            add(&["-map", "0:v:0", "-vf", &self.video_filter(s, start)]);
        }
        if !au.is_empty() {
            add(&["-map", &format!("0:a:{}", ai)]);
        }
        let gop = ((s.fps * SEG).round_ties_even() as i64).max(1);
        add(&["-c:v", enc, "-b:v", &format!("{}k", s.vb), "-maxrate", &format!("{}k", (s.vb as f64 * 1.25) as i64),
              "-bufsize", &format!("{}k", s.vb * 2), "-profile:v", "high", "-bf", "0", // no B-frames: nothing is shifted at the start, so steps line up exactly
              "-force_key_frames", "expr:gte(t,n_forced*4)", "-g", &(gop * 2).to_string()]);
        if enc == "libx264" {
            add(&["-preset", "veryfast", "-sc_threshold", "0", "-threads", "0"]);
        } else {
            add(&["-allow_sw", "1", "-realtime", "1"]);
        }
        if self.is_hdr(&s.f) {
            // the frames are SDR now: say so, or players treat them as PQ/HLG (FFmpeg 8.1 copies the source's tags)
            add(&["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]);
        }
        if !au.is_empty() {
            add(&["-c:a", "aac", "-ac", &s.ch.to_string(), "-b:a", &format!("{}k", s.ab), "-ar", "48000"]);
        }
        add(&["-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
              "-max_muxing_queue_size", "2048", "-muxdelay", "0", "-muxpreload", "0",
              "-output_ts_offset", &format!("{:.3}", start),
              "-f", "hls", "-hls_time", "3.5", // cut at every forced keyframe even if the film starts a few frames late
               "-hls_list_size", "0", "-hls_segment_type", "mpegts",
              "-hls_flags", "temp_file+independent_segments", "-start_number", &n.to_string(),
              "-hls_segment_filename", &s.dir.join(format!("{}%d.ts", s.prefix)).to_string_lossy(), &s.dir.join(format!("run-{}.m3u8", n)).to_string_lossy()]);
        cmd
    }

    /// Path of finished segment n (starting / restarting ffmpeg as needed). Ok(None) = past the real end.
    fn segment(&self, s: &Arc<Session>, n: i64) -> Result<Option<PathBuf>, (u16, String)> {
        if n < 0 || n >= s.count {
            return Err((400, "No such segment".into()));
        }
        s.touch();
        let f = s.seg_path(n);
        let need_start = {
            let mut r = lock(&s.run);
            r.want = n;
            if f.exists() {
                false
            } else {
                let running = Session::alive(&mut r);
                let prod = s.produced(&mut r);
                !(running && r.run_start <= n && n <= prod + 4)
            }
        };
        if need_start {
            self.start_at(s, n).map_err(|e| (503, e))?;
        }
        {
            let mut r = lock(&s.run);
            if r.paused {
                s.throttle(&mut r);
            }
        }
        let deadline = now() + WAIT;
        while !f.exists() {
            {
                let mut r = lock(&s.run);
                let (gone, code_ok) = match r.proc.as_mut() {
                    None => (true, None),
                    Some(c) => match c.try_wait() {
                        Ok(Some(st)) => (true, Some(st.success())),
                        Ok(None) => (false, None),
                        Err(_) => (true, Some(false)),
                    },
                };
                if gone {
                    if f.exists() {
                        break;
                    }
                    // ffmpeg ended: the tail of a film can be shorter than the playlist promised
                    if code_ok == Some(true) && n >= r.run_start {
                        return Ok(None);
                    }
                    if s.last_error().is_none() {
                        eprintln!("[stream] ffmpeg ended (ok: {:?}) with nothing in {}", code_ok, s.dir.join("ffmpeg.log").display());
                    }
                    return Err((400, s.last_error().unwrap_or_else(|| "Conversion stopped unexpectedly".into())));
                }
            }
            if now() > deadline {
                return Err((400, "Conversion is taking too long".into()));
            }
            std::thread::sleep(Duration::from_millis(80));
            s.touch();
        }
        {
            let mut r = lock(&s.run);
            s.throttle(&mut r);
            if n % 8 == 0 {
                s.trim(r.want);
            }
        }
        Ok(Some(f))
    }

    fn temp_bytes(&self) -> u64 {
        let mut total = 0;
        if let Ok(rd) = std::fs::read_dir(&self.root) {
            for d in rd.flatten() {
                // <session>/seg-N.ts, and <session>/<step>/s-<step>-N.ts for an adaptive ladder
                let mut dirs = vec![d.path()];
                while let Some(dir) = dirs.pop() {
                    let Ok(inner) = std::fs::read_dir(&dir) else { continue };
                    for e in inner.flatten() {
                        let name = e.file_name().to_string_lossy().into_owned();
                        if name.ends_with(".ts") {
                            total += e.metadata().map(|m| m.len()).unwrap_or(0);
                        } else if dir == d.path() && e.file_type().map(|t| t.is_dir()).unwrap_or(false) {
                            dirs.push(e.path());
                        }
                    }
                }
            }
        }
        total
    }

    fn reaper(&self) {
        loop {
            std::thread::sleep(Duration::from_secs(5));
            let t = now();
            for u in self.units() {
                let idle = t - u.last();
                if idle > IDLE_DROP {
                    self.drop_unit(&u);
                } else if idle > IDLE_KILL && u.running() {
                    u.stop_proc();
                } else if u.running() {
                    u.throttle();
                }
            }
            let cap = (vi(self.settings().get("maxTempMB")).max(1) as u64) * 1024 * 1024;
            if self.temp_bytes() > cap {
                let mut all = self.units();
                all.sort_by(|a, b| a.last().partial_cmp(&b.last()).unwrap_or(std::cmp::Ordering::Equal));
                for u in all {
                    if self.temp_bytes() as f64 <= cap as f64 * 0.8 {
                        break;
                    }
                    if u.running() && t - u.last() < IDLE_KILL {
                        u.trim();
                        continue;
                    }
                    self.drop_unit(&u);
                }
            }
        }
    }

    /// Begin (or re-begin) a stream. 'original' means play the file itself.
    pub fn start(&self, lib: &crate::library::Library, body: &Value, owner: &str, kind: &str) -> Result<Value, (u16, String)> {
        let bad = |m: &str| (400u16, m.to_string());
        if !body.is_object() {
            return Err(bad("Expected a stream request"));
        }
        let video_rel = body.get("video").and_then(|v| v.as_str()).filter(|s| !s.is_empty()).ok_or_else(|| bad("Unknown video"))?;
        let f = video_file(lib, video_rel).map_err(|e| bad(&e))?;
        let probe = self.probe(&f).unwrap_or_else(|| json!({}));
        if !truthy(probe.get("video")) {
            return Err(bad("That file has no video Nimbus can read"));
        }
        let src_h = vi(probe["video"].get("height"));
        let src_w = vi(probe["video"].get("width"));
        let eff = if src_w != 0 { src_h.max(src_w * 9 / 16) } else { src_h };
        let kbps = body.get("kbps").and_then(|v| v.as_f64()).filter(|k| *k > 0.0);
        let mut asked = body.get("quality").filter(|v| truthy(Some(v))).cloned().unwrap_or_else(|| json!("default"));
        if asked == "default" {
            if let Some(p) = norm_pref(body.get("profileQuality")) {
                asked = json!(p); // Settings -> Playback for this profile
            }
        }
        if asked == "default" {
            let k = if kind == "loopback" || kind == "private" { "lanDefault" } else { "remoteDefault" };
            asked = self.settings().get(k).cloned().unwrap_or_else(|| json!("auto"));
        }
        if asked == "datasaver" {
            asked = json!("saver");
        }
        let direct_ok = body.get("direct").and_then(|v| v.as_bool());
        if asked == "highest" {
            asked = json!(if direct_ok != Some(false) { "original" } else { "2160p" });
        }
        let mut auto_direct = false;
        if asked == "auto" && direct_ok == Some(true) && (kind == "loopback" || kind == "private") {
            // Auto at home: the file itself when the line can carry it
            let fk = file_kbps(&f, &probe);
            auto_direct = match kbps {
                None => true,
                Some(k) => fk == 0.0 || k >= 1.5 * fk,
            };
        }
        let adaptive = asked == "auto" && body.get("adaptive") != Some(&Value::Bool(false)) && self.caps().ffmpeg;
        let q = self.resolve_quality(Some(&asked), eff, kind, kbps).map_err(|e| bad(&e))?;
        let client: String = match body.get("client") {
            Some(v) if truthy(Some(v)) => crate::util::py_str(Some(v)).chars().take(80).collect(),
            _ => String::new(),
        };
        if !client.is_empty() {
            // one stream per player: switching quality replaces the old one
            for u in self.units() {
                if u.client() == client && u.owner() == owner {
                    self.drop_unit(&u);
                }
            }
        }
        let start_at = body.get("start").and_then(|v| v.as_f64()).filter(|x| *x > 0.0).unwrap_or(0.0);
        if q == "original" || auto_direct {
            let mut out = json!({"session": null, "url": format!("/media/{}", quote(video_rel)), "quality": "original", "label": "Original",
                                 "width": src_w, "height": src_h, "duration": vf(probe.get("duration")), "direct": true,
                                 "video": video_rel, "start": start_at});
            if auto_direct {
                out["auto"] = json!(true);
                out["label"] = json!("Auto · Original");
                out["fallback"] = json!({"quality": "auto", "direct": false});
            }
            return Ok(out);
        }
        if !self.caps().ffmpeg {
            return Err(bad("Converting needs ffmpeg on the server (brew install ffmpeg)"));
        }
        let audio = body.get("audio").and_then(is_json_int);
        let want6 = body.get("channels").and_then(is_json_int) == Some(6);
        let burn = body.get("subs").and_then(|v| v.as_object()).and_then(|o| o.get("burn")).and_then(is_json_int);
        let sid = token_urlsafe(18);
        // `s` is the stream that starts converting now: the only one, or the first step of an adaptive ladder
        let (unit, s) = if adaptive {
            let names = auto_steps(eff);
            let mut first = if names.contains(&q) { q.clone() } else { names.last().cloned().unwrap_or_else(|| "480p".into()) };
            if kbps.is_none() && names.iter().any(|n| n == "720p") {
                first = "720p".into(); // speed unknown: start in the middle and let the player move
            }
            let mut steps = HashMap::new();
            for name in &names {
                steps.insert(name.clone(), Arc::new(Session::new(&self.root, sid.clone(), f.clone(), video_rel, name, audio, want6, burn, probe.clone(), owner, &client, true)));
            }
            let lad = Arc::new(Ladder {
                id: sid.clone(),
                rel: video_rel.to_string(),
                owner: owner.to_string(),
                client: client.clone(),
                dir: self.root.join(&sid),
                names,
                first: first.clone(),
                steps,
                current: Mutex::new(first.clone()),
                seen: Mutex::new(HashMap::new()),
                last: Mutex::new(now()),
            });
            lock(&self.ladders).insert(sid, lad.clone());
            lock(&lad.seen).insert(first, now());
            let head = lad.head().clone();
            (Unit::Lad(lad), head)
        } else {
            let s = Arc::new(Session::new(&self.root, sid.clone(), f, video_rel, &q, audio, want6, burn, probe, owner, &client, false));
            lock(&self.sessions).insert(sid, s.clone());
            (Unit::One(s.clone()), s)
        };
        let n = (s.count - 1).min((start_at / SEG).floor() as i64);
        lock(&s.run).want = n;
        if let Err(e) = self.start_at(&s, n) {
            // warm-up refused: the server is full
            self.drop_unit(&unit);
            return Err((503, e));
        }
        let mut out = unit.public(self.encoder());
        out["start"] = json!(start_at);
        out["subtitles"] = json!(s.text_subs()); // the converted stream carries no subtitle tracks: add these (WebVTT) beside it
        merge(&mut out, tracks_json(&s.probe, s.audio, s.burn)); // change one by starting again at the position
        Ok(out)
    }

    pub fn stop(&self, sid: &str, owner: &str) -> bool {
        match self.find(sid) {
            Some(u) if u.owner() == owner => {
                self.drop_unit(&u);
                true
            }
            _ => false,
        }
    }

    pub fn status(&self) -> Value {
        let enc = self.encoder();
        let sessions: Vec<Value> = self
            .units()
            .iter()
            .map(|u| {
                let mut p = u.public(enc);
                p["running"] = json!(u.running());
                p["idle"] = json!((now() - u.last()) as i64);
                p["owner"] = json!(u.owner());
                p
            })
            .collect();
        json!({"sessions": sessions, "tempMB": self.temp_bytes() / 1048576, "caps": self.caps().json(), "settings": self.settings()})
    }

    /// One file of a session: the playlists or a segment.
    pub fn serve(&self, sid: &str, name: &str, query: &str) -> Resp {
        let Some(unit) = self.find(sid) else {
            return Resp::error(404, "That stream has ended. Press play again.");
        };
        unit.touch();
        let keep = query.split('&').find(|p| p.starts_with("t=") && p.len() > 2).unwrap_or("");
        let hls = "application/vnd.apple.mpegurl";
        let sent = |r: Result<Option<PathBuf>, (u16, String)>| match r {
            Ok(Some(p)) => match std::fs::read(&p) {
                Ok(raw) => Resp::bytes(raw, "video/mp2t").with_header("Cache-Control", "no-store"),
                Err(_) => Resp::error(404, "Past the end"),
            },
            Ok(None) => Resp::error(404, "Past the end"),
            Err((code, msg)) => Resp::error(code, &msg),
        };
        let s = match unit {
            Unit::One(s) => s,
            Unit::Lad(l) => {
                if name == "master.m3u8" {
                    return Resp::bytes(l.master(keep).into_bytes(), hls).with_header("Cache-Control", "no-store");
                }
                let step_ok = |q: &str| (2..=6).contains(&q.len()) && q.bytes().all(|c| c.is_ascii_digit() || c.is_ascii_lowercase());
                if let Some(q) = name.strip_prefix("v-").and_then(|r| r.strip_suffix(".m3u8")).filter(|q| step_ok(q)) {
                    if let Some(step) = l.steps.get(q) {
                        return Resp::bytes(step.playlist(keep).into_bytes(), hls).with_header("Cache-Control", "no-store");
                    }
                }
                let seg = name.strip_prefix("s-").and_then(|r| r.strip_suffix(".ts")).and_then(|r| r.rsplit_once('-'))
                    .filter(|(q, d)| step_ok(q) && !d.is_empty() && d.len() <= 7 && d.bytes().all(|c| c.is_ascii_digit()));
                let Some((q, d)) = seg else { return Resp::error(400, "Unknown stream file") };
                let Some(step) = l.steps.get(q) else { return Resp::error(400, "Unknown stream file") };
                let t = now();
                *lock(&l.last) = t;
                lock(&l.seen).insert(q.to_string(), t);
                *lock(&l.current) = q.to_string();
                let out = self.segment(step, d.parse().unwrap_or(-1));
                *lock(&l.last) = now();
                for (other, o) in &l.steps {
                    // the step the player left: let it finish its thought, then stop
                    if other != q && o.running() && now() - l.seen_at(other) > GRACE {
                        o.stop_proc();
                    }
                }
                return sent(out);
            }
        };
        if name == "master.m3u8" {
            return Resp::bytes(s.master(keep).into_bytes(), hls).with_header("Cache-Control", "no-store");
        }
        if name == "video.m3u8" {
            return Resp::bytes(s.playlist(keep).into_bytes(), hls).with_header("Cache-Control", "no-store");
        }
        let num = name.strip_prefix("seg-").and_then(|r| r.strip_suffix(".ts")).filter(|d| !d.is_empty() && d.len() <= 7 && d.bytes().all(|c| c.is_ascii_digit()));
        let Some(num) = num else { return Resp::error(400, "Unknown stream file") };
        sent(self.segment(&s, num.parse().unwrap_or(-1)))
    }
}

pub fn video_file(lib: &crate::library::Library, video_rel: &str) -> Result<PathBuf, String> {
    match lib.resolve(video_rel) {
        Some(f) if f.is_file() && crate::library::is_video(&f) => Ok(f),
        _ => Err("Unknown video".into()),
    }
}

impl Session {
    #[allow(clippy::too_many_arguments)]
    fn new(root: &Path, id: String, f: PathBuf, rel: &str, quality: &str, audio: Option<i64>, want6: bool, burn: Option<i64>, probe: Value, owner: &str, client: &str, step: bool) -> Session {
        let duration = vf(probe.get("duration"));
        let count = if duration > 0.0 { ((duration / SEG).ceil() as i64).max(1) } else { 1 };
        // a step of an adaptive ladder lives in <session>/<step>/ and names its segments s-<step>-N.ts
        let dir = if step { root.join(&id).join(quality) } else { root.join(&id) };
        let prefix = if step { format!("s-{}-", quality) } else { "seg-".to_string() };
        let _ = std::fs::create_dir_all(&dir);
        let v = &probe["video"];
        let sw = match vi(v.get("width")) {
            0 => 1920,
            x => x,
        };
        let sh = match vi(v.get("height")) {
            0 => 1080,
            x => x,
        };
        let (mh, vb, ab) = ladder(quality).unwrap_or((720, 3000, 128));
        // fit inside (mh*16/9) x mh, keeping the film's shape; never upscale
        let scale = 1.0f64.min(mh as f64 / sh as f64).min((mh as f64 * 16.0 / 9.0) / sw as f64);
        let au = arr(probe.get("audio"));
        let src_ch = match audio {
            Some(i) if !au.is_empty() && i >= 0 && (i as usize) < au.len() => match vi(au[i as usize].get("channels")) {
                0 => 2,
                c => c,
            },
            _ if !au.is_empty() => match vi(au[0].get("channels")) {
                0 => 2,
                c => c,
            },
            _ => 0,
        };
        let ch = if want6 && src_ch >= 6 { 6 } else { 2 };
        let fps = match vf(v.get("fps")) {
            x if x > 0.0 => x,
            _ => 24.0,
        };
        Session {
            id,
            f,
            rel: rel.to_string(),
            quality: quality.to_string(),
            burn,
            audio,
            duration,
            probe,
            owner: owner.to_string(),
            client: client.to_string(),
            count,
            dir,
            w: even(sw as f64 * scale),
            h: even(sh as f64 * scale),
            vb,
            ch,
            // the same sound on every step of a ladder, so a switch is never heard
            ab: if ch == 6 { 384 } else if step { 128 } else { ab },
            fps,
            prefix,
            run: Mutex::new(Run { proc: None, run_start: 0, want: 0, paused: false, prod: -1 }),
            last: Mutex::new(now()),
        }
    }

    fn last(&self) -> f64 {
        *lock(&self.last)
    }

    fn touch(&self) {
        *lock(&self.last) = now();
    }

    fn alive(r: &mut Run) -> bool {
        match r.proc.as_mut() {
            Some(c) => matches!(c.try_wait(), Ok(None)),
            None => false,
        }
    }

    fn running(&self) -> bool {
        Session::alive(&mut lock(&self.run))
    }

    fn seg_path(&self, n: i64) -> PathBuf {
        self.dir.join(format!("{}{}.ts", self.prefix, n))
    }

    /// Highest finished segment of the current run, or run_start-1.
    fn produced(&self, r: &mut Run) -> i64 {
        let mut n = r.prod.max(r.run_start - 1);
        while self.seg_path(n + 1).exists() {
            n += 1;
        }
        r.prod = n;
        n
    }

    fn throttle(&self, r: &mut Run) {
        if !Session::alive(r) {
            return;
        }
        let ahead = self.produced(r) - r.want;
        let Some(pid) = r.proc.as_ref().map(|c| c.id()) else { return };
        if !r.paused && ahead > AHEAD {
            signal(pid, "-STOP");
            r.paused = true;
        } else if r.paused && ahead < AHEAD / 2 {
            signal(pid, "-CONT");
            r.paused = false;
        }
    }

    fn trim(&self, want: i64) {
        if let Ok(rd) = std::fs::read_dir(&self.dir) {
            for e in rd.flatten() {
                let name = e.file_name().to_string_lossy().into_owned();
                if let Some(k) = name.strip_prefix(self.prefix.as_str()).and_then(|x| x.strip_suffix(".ts")).and_then(|x| x.parse::<i64>().ok()) {
                    if k < want - BEHIND {
                        let _ = std::fs::remove_file(e.path());
                    }
                }
            }
        }
    }

    fn stop_proc(&self) {
        let p = {
            let mut r = lock(&self.run);
            r.paused = false;
            r.proc.take()
        };
        let Some(mut c) = p else { return };
        if matches!(c.try_wait(), Ok(None)) {
            if cfg!(not(unix)) {
                // no SIGTERM on Windows: end it straight away
                let _ = c.kill();
                let _ = c.wait();
                return;
            }
            signal(c.id(), "-CONT");
            signal(c.id(), "-TERM");
            let t0 = Instant::now();
            loop {
                match c.try_wait() {
                    Ok(Some(_)) | Err(_) => break,
                    Ok(None) if t0.elapsed() > Duration::from_secs(3) => {
                        let _ = c.kill();
                        let _ = c.wait();
                        break;
                    }
                    Ok(None) => std::thread::sleep(Duration::from_millis(25)),
                }
            }
        }
    }

    fn close(&self) {
        self.stop_proc();
        let _ = std::fs::remove_dir_all(&self.dir);
    }

    fn last_error(&self) -> Option<String> {
        let raw = std::fs::read(self.dir.join("ffmpeg.log")).ok()?;
        let text = String::from_utf8_lossy(&raw).trim().to_string();
        let line = text.lines().last()?.to_string();
        Some(format!("Conversion failed: {}", line.chars().take(200).collect::<String>()))
    }

    fn playlist(&self, keep: &str) -> String {
        let q = if keep.is_empty() { String::new() } else { format!("?{}", keep) };
        let mut out: Vec<String> = vec!["#EXTM3U".into(), "#EXT-X-VERSION:3".into(), format!("#EXT-X-TARGETDURATION:{}", SEG.ceil() as i64 + 1),
                                        "#EXT-X-MEDIA-SEQUENCE:0".into(), "#EXT-X-PLAYLIST-TYPE:VOD".into(), "#EXT-X-INDEPENDENT-SEGMENTS".into()];
        for i in 0..self.count {
            let d = if i < self.count - 1 { SEG } else { (self.duration - SEG * (self.count - 1) as f64).max(0.1) };
            out.push(format!("#EXTINF:{:.3},", d));
            out.push(format!("{}{}.ts{}", self.prefix, i, q));
        }
        out.push("#EXT-X-ENDLIST".into());
        out.join("\n") + "\n"
    }

    fn master(&self, keep: &str) -> String {
        let q = if keep.is_empty() { String::new() } else { format!("?{}", keep) };
        let bw = ((self.vb as f64 * 1.25 + self.ab as f64) * 1000.0) as i64;
        let codecs = if arr(self.probe.get("audio")).is_empty() { "avc1.640028" } else { "avc1.640028,mp4a.40.2" };
        format!("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-INDEPENDENT-SEGMENTS\n#EXT-X-STREAM-INF:BANDWIDTH={},AVERAGE-BANDWIDTH={},RESOLUTION={}x{},CODECS=\"{}\"\nvideo.m3u8{}\n",
                bw, (self.vb + self.ab) * 1000, self.w, self.h, codecs, q)
    }

    fn text_subs(&self) -> Vec<Value> {
        let mut out = vec![];
        for sb in arr(self.probe.get("subs")) {
            if !truthy(sb.get("text")) {
                continue;
            }
            let lang = sb.get("lang").and_then(|v| v.as_str()).filter(|s| !s.is_empty()).unwrap_or("und").to_string();
            let title = sb.get("title").and_then(|v| v.as_str()).unwrap_or("");
            let forced = truthy(sb.get("forced"));
            let mut lab = if lang != "und" { lang.to_uppercase() } else { "Unknown".to_string() };
            if forced {
                lab.push_str(" (Forced)");
            }
            if !title.is_empty() && title.chars().count() < 30 {
                lab.push_str(" · ");
                lab.push_str(title);
            }
            out.push(json!({"index": sb.get("index").cloned().unwrap_or(Value::Null), "lang": lang, "label": lab, "forced": forced,
                            "url": format!("/api/subtrack?v={}&i={}", quote(&self.rel), vi(sb.get("index")))}));
        }
        out
    }

    fn public(&self, encoder: &str) -> Value {
        json!({"session": self.id, "url": format!("/api/stream/{}/master.m3u8", self.id), "quality": self.quality,
               "label": label(&self.quality), "width": self.w, "height": self.h,
               "kbps": self.vb + self.ab, "duration": self.duration, "segment": SEG, "direct": false,
               "channels": self.ch, "encoder": encoder, "video": self.rel})
    }
}

/// Plugged into routes::dispatch.
pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if !c.path.starts_with("/api/stream/") {
        return None;
    }
    let tc = get(&c.app.data, &c.app.config);
    let admin = c.settings_ok() || (c.a.active && c.a.local);
    // parental controls: converting a film is playing it - same rule, re-checked on every playlist and segment
    let layers = crate::parental::layers_for(c.app, c.req, c.a);
    let blocked = |video: Option<&str>| -> bool {
        !layers.is_empty() && !video.map(|v| crate::parental::ref_allowed(c.app, &layers, Some(v), None, None)).unwrap_or(false)
    };
    let refuse = || Some(Resp::error(403, "Not available on this profile"));
    if c.get() {
        if c.path == "/api/stream/qualities" {
            if blocked(Some(&c.q("video"))) {
                return refuse();
            }
        } else if !matches!(c.path, "/api/stream/settings" | "/api/stream/status") && !layers.is_empty() {
            let sid = c.path["/api/stream/".len()..].split('/').next().unwrap_or("");
            if blocked(tc.session_video(sid).as_deref()) {
                return refuse(); // also when the stream id is unknown: fail closed for restricted viewers
            }
        }
        return route_get(&tc, &c.app.lib, c.path, c.query, admin);
    }
    if c.post() {
        let owner_id = match c.a.uid() {
            Some(u) if c.a.active => format!("u:{}", u),
            _ => format!("ip:{}", c.req.peer),
        };
        let body = match c.body(65_536) {
            Ok(b) => b,
            Err(e) => return Some(Resp::error(400, &e)),
        };
        if c.path == "/api/stream/start" && blocked(body.get("video").and_then(|v| v.as_str())) {
            return refuse();
        }
        let mut body = body;
        if c.path == "/api/stream/start" && body.is_object() {
            let unset = match body.get("quality") {
                None | Some(Value::Null) => true,
                Some(Value::String(q)) => q.is_empty() || q == "default",
                _ => false,
            };
            let pid = body.get("profile").and_then(|v| v.as_str()).unwrap_or("").to_string();
            if unset && crate::state::state_file(&c.app.data, &pid).is_some() {
                // Settings -> Playback
                body["profileQuality"] = crate::state::get_state(&c.app.data, &pid)["prefs"].get("playback.quality").cloned().unwrap_or(Value::Null);
            }
        }
        return route_post(&tc, &c.app.lib, c.path, &body, &owner_id, &c.req.peer, admin);
    }
    None
}

/// GET /api/stream/... -> Some(response) when this module handles the path.
pub fn route_get(tc: &Transcoder, lib: &crate::library::Library, path: &str, query: &str, can_admin: bool) -> Option<Resp> {
    if path == "/api/stream/qualities" {
        return Some(match tc.qualities(lib, &crate::util::qs_first(query, "video")) {
            Ok(v) => Resp::json(&v, 200),
            Err(e) => Resp::error(400, &e),
        });
    }
    if path == "/api/stream/settings" {
        let mut s = tc.settings();
        s["caps"] = tc.caps().json();
        return Some(Resp::json(&s, 200));
    }
    if path == "/api/stream/status" {
        return Some(if can_admin { Resp::json(&tc.status(), 200) } else { Resp::error(403, "Only the host can do that") });
    }
    let rest = path.strip_prefix("/api/stream/")?;
    let (sid, name) = rest.split_once('/')?;
    let id_ok = (16..=40).contains(&sid.len()) && sid.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-');
    let name_ok = (1..=24).contains(&name.len()) && name.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'.' || c == b'-');
    if !id_ok || !name_ok {
        return None;
    }
    Some(tc.serve(sid, name, query))
}

/// POST /api/stream/start|stop|settings -> Some(response) when this module handles the path.
pub fn route_post(tc: &Transcoder, lib: &crate::library::Library, path: &str, body: &Value, owner: &str, peer: &str, can_admin: bool) -> Option<Resp> {
    match path {
        "/api/stream/start" => Some(match tc.start(lib, body, owner, classify(peer)) {
            Ok(v) => Resp::json(&v, 200),
            Err((code, msg)) => Resp::error(code, &msg),
        }),
        "/api/stream/stop" => {
            let sid = body.get("session").and_then(|v| v.as_str()).unwrap_or("");
            Some(Resp::json(&json!({"ok": tc.stop(sid, owner)}), 200))
        }
        "/api/stream/settings" => Some(if !can_admin {
            Resp::error(403, "Only the server's owner can change that setting.")
        } else {
            match tc.set_settings(body) {
                Ok(v) => Resp::json(&v, 200),
                Err(e) => Resp::error(400, &e),
            }
        }),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn filter_path_survives_apostrophes() {
        assert_eq!(filter_path("/lib/It's [a],b;c:d.mkv"), "/lib/It\\'\\''s \\[a\\]\\,b\\;c\\:d.mkv");
        assert_eq!(filter_path("C:\\x"), "C\\:\\\\x");
    }

    #[test]
    fn make_room_one_person_cant_hold_every_slot() {
        let o = |v: &[(&str, f64)]| -> Vec<(String, f64)> { v.iter().map(|(a, b)| (a.to_string(), *b)).collect() };
        // Mallory holds both slots: her least recently used one makes room for the victim
        assert_eq!(greedy_victim(&o(&[("u:mallory", 9.0), ("u:mallory", 10.0)]), "u:victim"), Some(0));
        assert_eq!(greedy_victim(&o(&[("u:mallory", 10.0), ("u:mallory", 9.0)]), "u:victim"), Some(1));
        // two different people watching: nobody is evicted (the caller is told it's busy)
        assert_eq!(greedy_victim(&o(&[("u:mallory", 10.0), ("u:jordan", 10.0)]), "u:victim"), None);
        // her own third conversion doesn't evict anyone
        assert_eq!(greedy_victim(&o(&[("u:mallory", 10.0), ("u:mallory", 10.0)]), "u:mallory"), None);
        // whoever holds the most gives way
        assert_eq!(greedy_victim(&o(&[("a", 1.0), ("a", 2.0), ("b", 0.5), ("b", 3.0), ("b", 4.0)]), "c"), Some(2));
    }

    #[test]
    fn peers() {
        assert_eq!(classify("127.0.0.1"), "loopback");
        assert_eq!(classify("::1"), "loopback");
        assert_eq!(classify("192.168.1.20"), "private");
        assert_eq!(classify("100.101.102.103"), "tailscale");
        assert_eq!(classify("8.8.8.8"), "public");
        assert_eq!(classify("nonsense"), "public");
    }

    #[test]
    fn sizes() {
        assert_eq!(even(853.33), 852);
        assert_eq!(even(1280.0), 1280);
        assert_eq!(ladder("saver"), Some((360, 600, 64)));
        assert_eq!(label("2160p"), "4K");
        assert_eq!(auto_steps(1080), vec!["saver", "480p", "720p", "1080p"]);
        assert_eq!(auto_steps(0).len(), 5);
        assert_eq!(auto_steps(360), vec!["saver", "480p"]);
        assert_eq!(norm_pref(Some(&json!("datasaver"))), Some("saver".to_string()));
        assert_eq!(norm_pref(Some(&json!("8k"))), None);
        let t = tracks_json(&json!({"audio": [{"lang": "en", "channels": 6}, {"channels": 2, "title": "Commentary"}], "subs": [{"text": true}, {"lang": "ro", "forced": true}]}), Some(1), Some(1));
        assert_eq!(t["audioTracks"][0]["label"], "EN · 5.1");
        assert_eq!(t["audioTracks"][1]["label"], "Unknown · Stereo · Commentary");
        assert_eq!(t["audioTracks"][1]["selected"], true);
        assert_eq!(t["pictureSubtitles"], json!([{"index": 1, "lang": "ro", "forced": true, "label": "RO (Forced)", "selected": true}]));
        assert_eq!(tracks_json(&json!({}), None, None), json!({"audioTracks": [], "pictureSubtitles": [], "burn": null}));
    }
}


/// 2: a probe's duration is the picture/sound length, not a longer subtitle track's (PROBE_VERSION in server.py).
const PROBE_VERSION: i64 = 2;

/// A stream's length: ffprobe's duration, else Matroska's DURATION tag ("00:42:10.123000000").
fn stream_seconds(st: &Value) -> f64 {
    let d = vf(st.get("duration"));
    if d > 0.0 {
        return d;
    }
    if let Some(tags) = st.get("tags").and_then(|v| v.as_object()) {
        for (k, v) in tags {
            if k.to_uppercase().starts_with("DURATION") {
                let t = v.as_str().unwrap_or("").trim();
                let p: Vec<&str> = t.split(':').collect();
                if p.len() == 3 {
                    if let (Ok(h), Ok(m), Ok(sec)) = (p[0].parse::<f64>(), p[1].parse::<f64>(), p[2].parse::<f64>()) {
                        if p[1].len() == 2 {
                            return h * 3600.0 + m * 60.0 + sec;
                        }
                    }
                }
            }
        }
    }
    0.0
}
