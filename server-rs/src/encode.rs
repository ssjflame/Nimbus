//! Shrinking library files ("Convert" in the app): a persistent, resumable encode queue - port of server/encode.py.
//!
//! * One job at a time; unlimited queue persisted in <data>/encode/queue.json (the same file and job shape as the
//!   Python server, so switching cores keeps the queue).
//! * Video is encoded in fixed-length chunks (CHUNK_SECONDS) with an exact frame count each, written as
//!   chunk_NNNN.part.mkv and renamed to chunk_NNNN.mkv when finished -> a crash / quit only loses the chunk in progress.
//! * Audio is one separate (cheap) pass, then everything is muxed with the source's subtitles / chapters / metadata.
//! * Verify (duration, stream counts, clean decode at start + end) BEFORE the original is touched; local originals go to
//!   the Trash, Google Drive originals go to Drive's trash via rclone after the new file was uploaded and checked.
//! * CPU modes: background (taskpolicy + nice 19, few x265 pools), balanced (nice 10, half the cores), full.
//!
//! Endpoints (owner, admins and people with the "convert" permission; saving the track defaults is a server setting):
//!   GET  /api/encode/caps | queue | estimate?key= | defaults | tracks?id=&preset= | log?job=
//!   POST /api/encode/estimate | queue | tracks | defaults | control
use crate::http::Resp;
use crate::util::{now, py_str, read_json, truthy, write_json};
use crate::App;
use regex::Regex;
use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::io::{BufRead, BufReader, Read};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Condvar, Mutex, MutexGuard, OnceLock};
use std::time::{Duration, Instant};

const SAMPLE_COUNT: usize = 4;
const SAMPLE_SECONDS: f64 = 6.0;
const MODES: [&str; 3] = ["background", "balanced", "full"];
const AUDIO_RULES: [&str; 3] = ["smart", "all", "primary"];
const SUB_RULES: [&str; 4] = ["english", "smart", "all", "none"];
const STATES_ACTIVE: [&str; 6] = ["queued", "running", "paused", "verifying", "uploading", "replacing"];
const STATES_DONE: [&str; 3] = ["done", "failed", "cancelled"];
const DEFAULT_KEYS: [&str; 13] = [
    "video", "hdr", "audio", "audioTracks", "keepOriginalAudio", "subs", "audioRule", "audioLangs", "subRule", "subLangs", "subTracks",
    "keepCommentary", "keepForced",
];
const BITMAP_SUBS: [&str; 4] = ["hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"];

fn chunk_seconds() -> f64 {
    std::env::var("NIMBUS_ENCODE_CHUNK").ok().and_then(|v| v.trim().parse::<i64>().ok()).filter(|v| *v != 0).unwrap_or(180) as f64
}

fn mode_factor(m: &str) -> f64 {
    match m {
        "full" => 1.0,
        "balanced" => 0.62,
        _ => 0.30,
    }
}

fn crf(v: &str) -> i64 {
    if v == "1080p" {
        19
    } else {
        20
    }
}

fn target_wh(v: &str) -> (f64, f64) {
    match v {
        "4k" => (3840.0, 2160.0),
        "1080p" => (1920.0, 1080.0),
        _ => (1280.0, 720.0),
    }
}

/// (key, label, kbps, channels)
const AUDIO: [(&str, &str, Option<i64>, Option<i64>); 4] = [
    ("keep", "Original audio", None, None),
    ("opus71", "Transparent 7.1 (Opus 768 kbps)", Some(768), Some(8)),
    ("eac351", "Streaming 5.1 (Dolby Digital Plus 640 kbps)", Some(640), Some(6)),
    ("aac20", "Stereo (AAC 256 kbps)", Some(256), Some(2)),
];
const VIDEO: [(&str, &str); 4] = [
    ("keep", "Keep original video"),
    ("4k", "4K · HEVC 10-bit (x265 slow)"),
    ("1080p", "1080p · HEVC 10-bit (x265 slow)"),
    ("720p", "720p · HEVC 10-bit (x265 slow)"),
];

fn audio_opt(k: &str) -> Option<(&'static str, &'static str, Option<i64>, Option<i64>)> {
    AUDIO.iter().find(|a| a.0 == k).copied()
}

fn presets() -> Value {
    json!([
        {"key": "loved", "name": "Loved", "desc": "Keep everything exactly as it is", "settings": null},
        {"key": "tidy", "name": "Tidy tracks only", "desc": "Remove extra languages & subtitles — no re-encode, lossless",
         "settings": {"video": "keep", "audio": "keep"}},
        {"key": "fine", "name": "Fine", "desc": "Picture untouched, audio to transparent 7.1",
         "settings": {"video": "keep", "audio": "opus71"}},
        {"key": "mid", "name": "Mid", "desc": "1080p best quality, transparent 7.1",
         "settings": {"video": "1080p", "audio": "opus71"}},
        {"key": "archive", "name": "Archive", "desc": "720p, streaming 5.1 — smallest",
         "settings": {"video": "720p", "audio": "eac351"}},
        {"key": "custom", "name": "Custom", "desc": "Pick video and audio yourself", "settings": {}}
    ])
}

fn default_settings() -> Map<String, Value> {
    let mut m = Map::new();
    for (k, v) in [
        ("video", json!("keep")),
        ("hdr", json!("keep")),
        ("audio", json!("keep")),
        ("audioTracks", Value::Null),
        ("keepOriginalAudio", json!(false)),
        ("subs", Value::Null),
        ("audioRule", Value::Null),
        ("audioLangs", Value::Null),
        ("subRule", Value::Null),
        ("subLangs", Value::Null),
        ("subTracks", Value::Null),
        ("keepCommentary", Value::Null),
        ("keepForced", Value::Null),
    ] {
        m.insert(k.to_string(), v);
    }
    m
}

// ---------------------------------------------------------------- shared state
struct Q {
    loaded: bool,
    mode: String,
    paused: bool,
    jobs: Vec<Value>,
}

fn q() -> MutexGuard<'static, Q> {
    static S: OnceLock<Mutex<Q>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(Q { loaded: false, mode: "background".into(), paused: false, jobs: vec![] })).lock().unwrap_or_else(|e| e.into_inner())
}

/// the running ffmpeg / rclone: (pid, job id)
fn proc_slot() -> MutexGuard<'static, Option<(u32, String)>> {
    static S: OnceLock<Mutex<Option<(u32, String)>>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(None)).lock().unwrap_or_else(|e| e.into_inner())
}

fn proc_job() -> Option<String> {
    proc_slot().as_ref().map(|p| p.1.clone())
}

fn est() -> MutexGuard<'static, HashMap<String, Value>> {
    static S: OnceLock<Mutex<HashMap<String, Value>>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(HashMap::new())).lock().unwrap_or_else(|e| e.into_inner())
}

fn caps_cache() -> MutexGuard<'static, (f64, Option<Value>)> {
    static S: OnceLock<Mutex<(f64, Option<Value>)>> = OnceLock::new();
    S.get_or_init(|| Mutex::new((0.0, None))).lock().unwrap_or_else(|e| e.into_inner())
}

fn wake_pair() -> &'static (Mutex<bool>, Condvar) {
    static S: OnceLock<(Mutex<bool>, Condvar)> = OnceLock::new();
    S.get_or_init(|| (Mutex::new(false), Condvar::new()))
}

fn wake() {
    let (m, c) = wake_pair();
    *m.lock().unwrap_or_else(|e| e.into_inner()) = true;
    c.notify_all();
}

fn wait_wake(secs: u64) {
    let (m, c) = wake_pair();
    let g = m.lock().unwrap_or_else(|e| e.into_inner());
    let (mut g, _) = c.wait_timeout_while(g, Duration::from_secs(secs), |w| !*w).unwrap_or_else(|e| e.into_inner());
    *g = false;
}

static APP: OnceLock<Arc<App>> = OnceLock::new();
static DATA: OnceLock<PathBuf> = OnceLock::new();
static WORKER: OnceLock<()> = OnceLock::new();

fn data_dir() -> PathBuf {
    DATA.get().cloned().or_else(|| APP.get().map(|a| a.data.clone())).unwrap_or_else(|| PathBuf::from("data"))
}

/// Called once from main.rs: a job that was running when the server stopped resumes from its last finished chunk.
pub fn start(app: Arc<App>) {
    let _ = DATA.set(app.data.clone());
    if APP.set(app).is_err() {
        return;
    }
    if crate::util::readonly() {
        return;
    }
    {
        let mut g = q();
        load(&mut g);
        for j in g.jobs.iter_mut() {
            if ["running", "verifying", "uploading", "replacing"].contains(&s(j, "state")) {
                j["state"] = json!("queued");
                j["reason"] = json!("Resuming after restart");
            }
        }
        save(&g);
    }
    start_worker();
}

// ---------------------------------------------------------------- small helpers
fn s<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(|x| x.as_str()).unwrap_or("")
}

fn f64v(v: Option<&Value>) -> f64 {
    match v {
        Some(Value::Number(n)) => n.as_f64().unwrap_or(0.0),
        Some(Value::String(t)) => t.trim().parse::<f64>().unwrap_or(0.0),
        Some(Value::Bool(b)) => *b as i64 as f64,
        _ => 0.0,
    }
}

/// Python int(x) for what ffprobe / clients send: numbers (floats truncate), numeric strings, bools.
fn py_int(v: Option<&Value>) -> Option<i64> {
    match v {
        Some(Value::Number(n)) => n.as_i64().or_else(|| n.as_f64().filter(|f| f.is_finite()).map(|f| f.trunc() as i64)),
        Some(Value::String(t)) => t.trim().replace('_', "").parse::<i64>().ok(),
        Some(Value::Bool(b)) => Some(*b as i64),
        _ => None,
    }
}

fn int0(v: Option<&Value>) -> i64 {
    if !truthy(v) {
        return 0;
    }
    py_int(v).unwrap_or(0)
}

fn frac(v: Option<&Value>) -> Option<f64> {
    match v {
        Some(Value::Number(n)) => n.as_f64(),
        Some(Value::String(t)) => {
            let (a, b) = match t.split_once('/') {
                Some((a, b)) => (a, b),
                None => (t.as_str(), ""),
            };
            let a: f64 = a.trim().parse().ok()?;
            let b: f64 = if b.is_empty() { 1.0 } else { b.trim().parse().ok()? };
            if b == 0.0 {
                None
            } else {
                Some(a / b)
            }
        }
        _ => None,
    }
}

/// a frac() that Python would treat as falsy (None or 0.0) -> None
fn frac_t(v: Option<&Value>) -> Option<f64> {
    frac(v).filter(|x| *x != 0.0)
}

/// Python's round(x) (half to even) to an int
fn py_round(x: f64) -> i64 {
    let r = x.round();
    if (x - x.trunc()).abs() == 0.5 {
        let t = x.trunc();
        if (t as i64) % 2 == 0 {
            return t as i64;
        }
        return r as i64;
    }
    r as i64
}

/// Python's round(x, n): correctly rounded on the exact binary value, like Rust's formatting
fn round_n(x: f64, n: usize) -> f64 {
    format!("{:.*}", n, x).parse().unwrap_or(x)
}

fn num(x: f64) -> Value {
    json!(x)
}

fn disp_flag(v: &Value, k: &str) -> bool {
    truthy(v.get("disp").and_then(|d| d.get(k)))
}

fn which_path(name: &str) -> Option<PathBuf> {
    std::env::var_os("PATH").and_then(|p| std::env::split_paths(&p).map(|d| d.join(name)).find(|c| c.is_file()))
}

fn find_bin(name: &str) -> Option<PathBuf> {
    crate::util::find_tool(name)
}

fn ff() -> Option<PathBuf> {
    static S: OnceLock<Option<PathBuf>> = OnceLock::new();
    S.get_or_init(|| find_bin("ffmpeg")).clone()
}

fn fp() -> Option<PathBuf> {
    static S: OnceLock<Option<PathBuf>> = OnceLock::new();
    S.get_or_init(|| find_bin("ffprobe")).clone()
}

fn ffs() -> String {
    ff().map(|p| p.to_string_lossy().into_owned()).unwrap_or_else(|| "ffmpeg".into())
}

fn have_bin(name: &str) -> bool {
    which_path(name).is_some()
}

/// Run a program; (exit code, stdout, stderr). None when it couldn't start or ran past `secs` (then it is killed).
fn run(exe: &str, args: &[String], secs: u64) -> Option<(i32, String, String)> {
    let mut child = Command::new(exe).args(args).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().ok()?;
    let mut so = child.stdout.take()?;
    let mut se = child.stderr.take()?;
    let t1 = std::thread::spawn(move || {
        let mut b = Vec::new();
        let _ = so.read_to_end(&mut b);
        b
    });
    let t2 = std::thread::spawn(move || {
        let mut b = Vec::new();
        let _ = se.read_to_end(&mut b);
        b
    });
    let end = Instant::now() + Duration::from_secs(secs);
    let status = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st,
            Ok(None) => {
                if Instant::now() > end {
                    let _ = child.kill();
                    let _ = child.wait();
                    return None;
                }
                std::thread::sleep(Duration::from_millis(20));
            }
            Err(_) => return None,
        }
    };
    let out = String::from_utf8_lossy(&t1.join().unwrap_or_default()).into_owned();
    let err = String::from_utf8_lossy(&t2.join().unwrap_or_default()).into_owned();
    Some((status.code().unwrap_or(-1), out, err))
}

fn strs(a: &[&str]) -> Vec<String> {
    a.iter().map(|x| x.to_string()).collect()
}

fn cpu_count() -> usize {
    static S: OnceLock<usize> = OnceLock::new();
    *S.get_or_init(|| {
        run("getconf", &strs(&["_NPROCESSORS_ONLN"]), 3)
            .and_then(|(c, o, _)| if c == 0 { o.trim().parse::<usize>().ok() } else { None })
            .filter(|n| *n > 0)
            .unwrap_or_else(|| std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4))
    })
}

fn enc_dir() -> PathBuf {
    let d = data_dir().join("encode");
    let _ = std::fs::create_dir_all(&d);
    d
}

fn work_root() -> PathBuf {
    let d = enc_dir().join("work");
    let _ = std::fs::create_dir_all(&d);
    d
}

fn qfile() -> PathBuf {
    enc_dir().join("queue.json")
}

fn load(g: &mut Q) {
    if g.loaded {
        return;
    }
    if let Ok(t) = std::fs::read_to_string(qfile()) {
        if let Ok(d) = serde_json::from_str::<Value>(&t) {
            let m = s(&d, "mode");
            g.mode = if MODES.contains(&m) { m.to_string() } else { "background".into() };
            g.paused = truthy(d.get("paused"));
            g.jobs = d.get("jobs").and_then(|x| x.as_array()).map(|a| a.iter().filter(|j| j.is_object() && truthy(j.get("id"))).cloned().collect()).unwrap_or_default();
        }
    }
    g.loaded = true;
}

fn save(g: &Q) {
    let f = qfile();
    let tmp = f.with_file_name(format!("queue.json.{}-{:?}.tmp", std::process::id(), std::thread::current().id()).replace(['(', ')'], ""));
    let body = json!({"mode": g.mode, "paused": g.paused, "jobs": g.jobs});
    if std::fs::write(&tmp, serde_json::to_string_pretty(&body).unwrap_or_default()).is_ok() {
        let _ = std::fs::rename(&tmp, &f);
    }
}

fn local_offset() -> i64 {
    static S: OnceLock<i64> = OnceLock::new();
    *S.get_or_init(|| {
        run("date", &strs(&["+%z"]), 3)
            .and_then(|(_, o, _)| {
                let t = o.trim();
                if t.len() == 5 {
                    let sign = if t.starts_with('-') { -1 } else { 1 };
                    let h: i64 = t[1..3].parse().ok()?;
                    let m: i64 = t[3..5].parse().ok()?;
                    Some(sign * (h * 3600 + m * 60))
                } else {
                    None
                }
            })
            .unwrap_or(0)
    })
}

/// "%Y-%m-%d %H:%M:%S" in local time
fn stamp() -> String {
    let t = now() as i64 + local_offset();
    let days = t.div_euclid(86400);
    let secs = t.rem_euclid(86400);
    // civil from days (Howard Hinnant)
    let z = days + 719468;
    let era = z.div_euclid(146097);
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    format!("{:04}-{:02}-{:02} {:02}:{:02}:{:02}", y, m, d, secs / 3600, (secs % 3600) / 60, secs % 60)
}

fn log(job_id: &str, msg: &str) {
    let lf = enc_dir().join("logs");
    let _ = std::fs::create_dir_all(&lf);
    if let Ok(mut fh) = std::fs::OpenOptions::new().create(true).append(true).open(lf.join(format!("{}.log", job_id))) {
        use std::io::Write;
        let _ = writeln!(fh, "{} {}", stamp(), msg.trim_end());
    }
}

fn job_log(job_id: &str) -> Result<String, String> {
    if job_id.len() != 12 || !job_id.chars().all(|c| c.is_ascii_digit() || ('a'..='f').contains(&c)) {
        return Err("Unknown job".into());
    }
    let f = enc_dir().join("logs").join(format!("{}.log", job_id));
    Ok(std::fs::read_to_string(&f).unwrap_or_default())
}

fn cfg() -> Value {
    APP.get().map(|a| read_json(&a.config)).filter(|v| v.is_object()).unwrap_or_else(|| json!({}))
}

fn free_bytes(p: Option<&Path>) -> i64 {
    let p = p.map(|x| x.to_path_buf()).unwrap_or_else(work_root);
    run("df", &["-Pk".to_string(), p.to_string_lossy().into_owned()], 5)
        .and_then(|(_, out, _)| out.lines().nth(1).and_then(|l| l.split_whitespace().nth(3)).and_then(|n| n.parse::<i64>().ok()).map(|k| k * 1024))
        .unwrap_or(0)
}

fn cores() -> Value {
    let total = cpu_count();
    let (mut perf, mut eff) = (Value::Null, Value::Null);
    if let Some((_, out, _)) = run("sysctl", &strs(&["-n", "hw.perflevel0.physicalcpu", "hw.perflevel1.physicalcpu"]), 3) {
        let parts: Vec<&str> = out.split_whitespace().collect();
        if parts.len() == 2 {
            if let (Ok(a), Ok(b)) = (parts[0].parse::<i64>(), parts[1].parse::<i64>()) {
                perf = json!(a);
                eff = json!(b);
            }
        }
    }
    json!({"total": total, "perf": perf, "eff": eff})
}

fn word_in(text: &str, name: &str) -> bool {
    Regex::new(&format!(r"\s{}\s", regex::escape(name))).map(|r| r.is_match(text)).unwrap_or(false)
}

pub fn caps(force: bool) -> Value {
    let t = now();
    {
        let c = caps_cache();
        if !force {
            if let Some(v) = &c.1 {
                if t - c.0 < 60.0 {
                    let mut v = v.clone();
                    v["freeBytes"] = json!(free_bytes(None));
                    return v;
                }
            }
        }
    }
    let ffb = ff();
    let (mut enc, mut filt) = (String::new(), String::new());
    let mut x265v: Option<String> = None;
    if let Some(ffp) = &ffb {
        let e = ffp.to_string_lossy().into_owned();
        if let Some((_, o, _)) = run(&e, &strs(&["-hide_banner", "-encoders"]), 20) {
            enc = o;
            if let Some((_, o2, _)) = run(&e, &strs(&["-hide_banner", "-filters"]), 20) {
                filt = o2;
            }
        }
        if enc.contains(" libx265 ") {
            let r = run(&e, &strs(&["-hide_banner", "-f", "lavfi", "-i", "color=black:s=64x64:d=0.04", "-frames:v", "1", "-c:v", "libx265", "-f", "null", "-"]), 30);
            x265v = Some(match r {
                Some((_, _, err)) => Regex::new(r"x265 \[info\]: HEVC encoder version ([\w.+-]+)")
                    .ok()
                    .and_then(|re| re.captures(&err).map(|c| c[1].to_string()))
                    .unwrap_or_else(|| "yes".into()),
                None => "yes".into(),
            });
        }
    }
    let mut v = json!({
        "available": ffb.is_some() && x265v.is_some(), "ffmpeg": ffb.is_some(),
        "x265": {"ok": x265v.is_some(), "version": x265v},
        "opus": word_in(&enc, "libopus"), "eac3": word_in(&enc, "eac3"), "aac": word_in(&enc, "aac"), "vmaf": word_in(&filt, "libvmaf"),
        "zscale": word_in(&filt, "zscale"), "tonemap": word_in(&filt, "tonemap"), "taskpolicy": have_bin("taskpolicy"),
        "rclone": have_bin("rclone"), "workDir": work_root().to_string_lossy(), "freeBytes": free_bytes(None), "cores": cores(),
        "defaultMode": "background", "presets": presets(), "trackDefaults": track_defaults(),
        "audioRules": AUDIO_RULES, "subRules": SUB_RULES,
        "videoOptions": VIDEO.iter().map(|(k, l)| json!({"key": k, "label": l})).collect::<Vec<_>>(),
        "audioOptions": AUDIO.iter().map(|(k, l, kb, _)| json!({"key": k, "label": l, "kbps": kb})).collect::<Vec<_>>()
    });
    if ffb.is_none() {
        v["reason"] = json!("ffmpeg isn't installed (brew install ffmpeg)");
    } else if x265v.is_none() {
        v["reason"] = json!("This ffmpeg has no x265 encoder");
    }
    *caps_cache() = (t, Some(v.clone()));
    v
}

// ---------------------------------------------------------------- settings
pub fn track_defaults() -> Value {
    let mut d = json!({"audioRule": "smart", "subRule": "english", "keepCommentary": false, "keepForced": true,
                       "extraAudioLangs": [], "extraSubLangs": []});
    let c = cfg();
    if let Some(e) = c.get("encode_defaults").filter(|x| x.is_object()) {
        if AUDIO_RULES.contains(&s(e, "audioRule")) && e["audioRule"].is_string() {
            d["audioRule"] = e["audioRule"].clone();
        }
        if SUB_RULES.contains(&s(e, "subRule")) && e["subRule"].is_string() {
            d["subRule"] = e["subRule"].clone();
        }
        for k in ["keepCommentary", "keepForced"] {
            if let Some(Value::Bool(b)) = e.get(k) {
                d[k] = json!(b);
            }
        }
        for k in ["extraAudioLangs", "extraSubLangs"] {
            if let Some(Value::Array(a)) = e.get(k) {
                let set: BTreeSet<String> = a.iter().map(|x| norm_lang_v(Some(x))).filter(|x| x != "und").collect();
                d[k] = json!(set.into_iter().collect::<Vec<_>>());
            }
        }
    }
    d
}

fn set_track_defaults(new: &Value) -> Result<Value, String> {
    if !new.is_object() {
        return Err("Bad defaults".into());
    }
    let mut cur = track_defaults();
    if let Some(v) = new.get("audioRule") {
        if !v.as_str().map(|x| AUDIO_RULES.contains(&x)).unwrap_or(false) {
            return Err("Unknown audio rule".into());
        }
        cur["audioRule"] = v.clone();
    }
    if let Some(v) = new.get("subRule") {
        if !v.as_str().map(|x| SUB_RULES.contains(&x)).unwrap_or(false) {
            return Err("Unknown subtitle rule".into());
        }
        cur["subRule"] = v.clone();
    }
    for k in ["keepCommentary", "keepForced"] {
        if new.get(k).is_some() {
            cur[k] = json!(truthy(new.get(k)));
        }
    }
    for k in ["extraAudioLangs", "extraSubLangs"] {
        if let Some(v) = new.get(k) {
            let Some(a) = v.as_array() else {
                return Err(format!("{} must be a list of language codes", k));
            };
            let set: BTreeSet<String> = a.iter().map(|x| norm_lang_v(Some(x))).filter(|x| x != "und").collect();
            cur[k] = json!(set.into_iter().take(20).collect::<Vec<_>>());
        }
    }
    let app = APP.get().ok_or("Saving settings isn't available")?;
    if crate::util::readonly() {
        return Err("Saving settings isn't available".into());
    }
    let mut c = cfg();
    c["encode_defaults"] = cur;
    write_json(&app.config, &c).map_err(|e| e.to_string())?;
    app.lib.invalidate();
    caps_cache().0 = 0.0;
    Ok(track_defaults())
}

fn lang_list(v: Option<&Value>, what: &str) -> Result<Option<Vec<String>>, String> {
    match v {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Array(a)) => {
            let mut out: Vec<String> = vec![];
            for x in a {
                let c = norm_lang_v(Some(x));
                if !out.contains(&c) {
                    out.push(c);
                }
            }
            Ok(Some(out))
        }
        _ => Err(format!("{} must be a list of language codes", what)),
    }
}

fn index_actions(v: Option<&Value>, allowed: &[&str], what: &str) -> Result<Option<Vec<Value>>, String> {
    let Some(Value::Array(a)) = v else { return Ok(None) };
    let mut clean = vec![];
    for t in a {
        if !t.is_object() {
            return Err(format!("Bad {} list", what));
        }
        let idx = py_int(t.get("index")).ok_or_else(|| format!("Bad {} list", what))?;
        let act = if truthy(t.get("action")) { py_str(t.get("action")) } else { String::new() };
        if !allowed.contains(&act.as_str()) || idx < 0 {
            return Err(format!("Bad {} action", what));
        }
        clean.push(json!({"index": idx, "action": act}));
    }
    Ok(Some(clean))
}

fn resolve_settings(preset: Option<&Value>, settings: Option<&Value>) -> Result<(String, Map<String, Value>), String> {
    let preset = if truthy(preset) { py_str(preset).to_lowercase() } else { "custom".to_string() };
    if preset == "loved" {
        return Err("“Loved” keeps the file as it is — nothing to do".into());
    }
    let mut base = default_settings();
    let pl = presets();
    let p = pl.as_array().and_then(|a| a.iter().find(|x| s(x, "key") == preset).cloned()).ok_or("Unknown preset")?;
    if let Some(o) = p["settings"].as_object() {
        for (k, v) in o {
            base.insert(k.clone(), v.clone());
        }
    }
    let empty = Map::new();
    let settings: &Map<String, Value> = if truthy(settings) { settings.and_then(|x| x.as_object()).unwrap_or(&empty) } else { &empty };
    for (k, v) in settings {
        if DEFAULT_KEYS.contains(&k.as_str()) {
            base.insert(k.clone(), v.clone());
        }
    }
    let bv = base.get("video").and_then(|x| x.as_str()).unwrap_or("\u{0}").to_string();
    if !VIDEO.iter().any(|(k, _)| *k == bv) {
        return Err("Unknown video option".into());
    }
    let ba = base.get("audio").and_then(|x| x.as_str()).unwrap_or("\u{0}").to_string();
    if audio_opt(&ba).is_none() {
        return Err("Unknown audio option".into());
    }
    let hdr = if base.get("hdr").and_then(|x| x.as_str()) == Some("sdr") { "sdr" } else { "keep" };
    base.insert("hdr".into(), json!(hdr));
    let td = track_defaults();
    // --- audio: per-track list (one file) > language list (season-wide) > rule
    let at = base.get("audioTracks").cloned().unwrap_or(Value::Null);
    if at.is_array() {
        let clean = index_actions(Some(&at), &["keep", "convert", "drop"], "audio track")?.unwrap_or_default();
        if !clean.is_empty() && clean.iter().all(|t| s(t, "action") == "drop") {
            return Err("At least one audio track has to stay".into());
        }
        base.insert("audioTracks".into(), Value::Array(clean));
    } else {
        base.insert("audioTracks".into(), Value::Null);
        if (at.as_str() == Some("all") || at.as_str() == Some("primary")) && !truthy(settings.get("audioRule")) {
            base.insert("audioRule".into(), at.clone());
        }
    }
    let al = lang_list(base.get("audioLangs"), "audioLangs")?;
    if let Some(l) = &al {
        if l.is_empty() {
            return Err("At least one audio language has to stay".into());
        }
    }
    base.insert("audioLangs".into(), al.map(|l| json!(l)).unwrap_or(Value::Null));
    if !base.get("audioRule").and_then(|x| x.as_str()).map(|x| AUDIO_RULES.contains(&x)).unwrap_or(false) {
        base.insert("audioRule".into(), td["audioRule"].clone());
    }
    // --- subtitles
    let st = index_actions(base.get("subTracks"), &["keep", "drop"], "subtitle track")?;
    base.insert("subTracks".into(), st.map(Value::Array).unwrap_or(Value::Null));
    let sl = lang_list(base.get("subLangs"), "subLangs")?;
    base.insert("subLangs".into(), sl.map(|l| json!(l)).unwrap_or(Value::Null));
    let mut sr = base.get("subRule").and_then(|x| x.as_str()).filter(|x| SUB_RULES.contains(x)).map(|x| x.to_string());
    if sr.is_none() {
        let legacy = base.get("subs").and_then(|x| x.as_str()).unwrap_or("");
        sr = Some(if legacy == "none" {
            "none".into()
        } else if legacy == "all" && settings.contains_key("subs") {
            "all".into()
        } else {
            s(&td, "subRule").to_string()
        });
    }
    let sr = sr.unwrap_or_default();
    base.insert("subRule".into(), json!(sr));
    base.remove("subs");
    base.insert("subs".into(), json!(if sr == "none" { "none" } else { "rule" }));
    for (k, dk) in [("keepCommentary", "keepCommentary"), ("keepForced", "keepForced")] {
        let v = match base.get(k) {
            None | Some(Value::Null) => truthy(td.get(dk)),
            x => truthy(x),
        };
        base.insert(k.into(), json!(v));
    }
    base.insert("extraAudioLangs".into(), td["extraAudioLangs"].clone());
    base.insert("extraSubLangs".into(), td["extraSubLangs"].clone());
    let koa = truthy(base.get("keepOriginalAudio")) && ba != "keep";
    base.insert("keepOriginalAudio".into(), json!(koa));
    if bv == "keep" {
        base.insert("hdr".into(), json!("keep"));
    }
    Ok((preset, base))
}

/// json.dumps(v, sort_keys=True) with Python's default separators and ensure_ascii
fn py_dumps(v: &Value, out: &mut String) {
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Number(n) => {
            if let Some(f) = n.as_f64().filter(|_| n.is_f64()) {
                let t = format!("{:?}", f);
                out.push_str(&t);
            } else {
                out.push_str(&n.to_string());
            }
        }
        Value::String(t) => {
            out.push('"');
            for c in t.chars() {
                match c {
                    '"' => out.push_str("\\\""),
                    '\\' => out.push_str("\\\\"),
                    '\n' => out.push_str("\\n"),
                    '\r' => out.push_str("\\r"),
                    '\t' => out.push_str("\\t"),
                    '\u{8}' => out.push_str("\\b"),
                    '\u{c}' => out.push_str("\\f"),
                    c if (c as u32) < 0x20 || (c as u32) > 0x7e => {
                        let mut buf = [0u16; 2];
                        for u in c.encode_utf16(&mut buf) {
                            out.push_str(&format!("\\u{:04x}", u));
                        }
                    }
                    c => out.push(c),
                }
            }
            out.push('"');
        }
        Value::Array(a) => {
            out.push('[');
            for (i, x) in a.iter().enumerate() {
                if i > 0 {
                    out.push_str(", ");
                }
                py_dumps(x, out);
            }
            out.push(']');
        }
        Value::Object(o) => {
            let mut keys: Vec<&String> = o.keys().collect();
            keys.sort();
            out.push('{');
            for (i, k) in keys.iter().enumerate() {
                if i > 0 {
                    out.push_str(", ");
                }
                py_dumps(&Value::String((*k).clone()), out);
                out.push_str(": ");
                py_dumps(&o[*k], out);
            }
            out.push('}');
        }
    }
}

fn settings_key(st: &Map<String, Value>) -> String {
    let mut keys: Vec<&str> = DEFAULT_KEYS.to_vec();
    keys.push("extraAudioLangs");
    keys.push("extraSubLangs");
    let mut m = Map::new();
    for k in keys {
        m.insert(k.to_string(), st.get(k).cloned().unwrap_or(Value::Null));
    }
    let mut out = String::new();
    py_dumps(&Value::Object(m), &mut out);
    out
}

// ---------------------------------------------------------------- languages
const B2T: &[(&str, &str)] = &[
    ("fre", "fra"), ("ger", "deu"), ("chi", "zho"), ("dut", "nld"), ("cze", "ces"), ("gre", "ell"), ("per", "fas"), ("rum", "ron"),
    ("slo", "slk"), ("alb", "sqi"), ("arm", "hye"), ("baq", "eus"), ("bur", "mya"), ("geo", "kat"), ("ice", "isl"), ("mac", "mkd"),
    ("mao", "mri"), ("may", "msa"), ("tib", "bod"), ("wel", "cym"), ("scc", "srp"), ("scr", "hrv"),
];
const TWO_TO_THREE: &[(&str, &str)] = &[
    ("en", "eng"), ("ja", "jpn"), ("ko", "kor"), ("fr", "fra"), ("de", "deu"), ("es", "spa"), ("it", "ita"), ("pt", "por"),
    ("zh", "zho"), ("cn", "zho"), ("ru", "rus"), ("hi", "hin"), ("ar", "ara"), ("nl", "nld"), ("sv", "swe"), ("da", "dan"),
    ("no", "nor"), ("nb", "nob"), ("nn", "nno"), ("fi", "fin"), ("pl", "pol"), ("tr", "tur"), ("th", "tha"), ("id", "ind"),
    ("ms", "msa"), ("vi", "vie"), ("he", "heb"), ("iw", "heb"), ("el", "ell"), ("cs", "ces"), ("hu", "hun"), ("ro", "ron"),
    ("uk", "ukr"), ("ta", "tam"), ("te", "tel"), ("tl", "tgl"), ("fil", "tgl"), ("bn", "ben"), ("fa", "fas"), ("ur", "urd"),
    ("sk", "slk"), ("sl", "slv"), ("hr", "hrv"), ("sr", "srp"), ("bg", "bul"), ("ca", "cat"), ("eu", "eus"), ("gl", "glg"),
    ("is", "isl"), ("lt", "lit"), ("lv", "lav"), ("et", "est"), ("ml", "mal"), ("kn", "kan"), ("mr", "mar"), ("pa", "pan"),
    ("gu", "guj"), ("cy", "cym"), ("ga", "gle"), ("af", "afr"), ("sw", "swa"), ("zu", "zul"),
];
const LANG_NAME: &[(&str, &str)] = &[
    ("eng", "English"), ("jpn", "Japanese"), ("kor", "Korean"), ("fra", "French"), ("deu", "German"), ("spa", "Spanish"),
    ("ita", "Italian"), ("por", "Portuguese"), ("zho", "Chinese"), ("rus", "Russian"), ("hin", "Hindi"), ("ara", "Arabic"),
    ("nld", "Dutch"), ("swe", "Swedish"), ("dan", "Danish"), ("nor", "Norwegian"), ("nob", "Norwegian Bokmål"),
    ("fin", "Finnish"), ("pol", "Polish"), ("tur", "Turkish"), ("tha", "Thai"), ("ind", "Indonesian"), ("msa", "Malay"),
    ("vie", "Vietnamese"), ("heb", "Hebrew"), ("ell", "Greek"), ("ces", "Czech"), ("hun", "Hungarian"), ("ron", "Romanian"),
    ("ukr", "Ukrainian"), ("tam", "Tamil"), ("tel", "Telugu"), ("tgl", "Filipino"), ("ben", "Bengali"), ("fas", "Persian"),
    ("slk", "Slovak"), ("slv", "Slovenian"), ("hrv", "Croatian"), ("srp", "Serbian"), ("bul", "Bulgarian"),
    ("cat", "Catalan"), ("isl", "Icelandic"), ("und", "Unknown language"),
];
const COUNTRY_LANG: &[(&str, &str)] = &[
    ("JP", "jpn"), ("KR", "kor"), ("CN", "zho"), ("TW", "zho"), ("HK", "zho"), ("FR", "fra"), ("DE", "deu"),
    ("ES", "spa"), ("IT", "ita"), ("BR", "por"), ("PT", "por"), ("RU", "rus"), ("IN", "hin"), ("TH", "tha"),
    ("SE", "swe"), ("DK", "dan"), ("NO", "nor"), ("FI", "fin"), ("PL", "pol"), ("TR", "tur"), ("MX", "spa"),
    ("NL", "nld"), ("BE", "nld"), ("ID", "ind"), ("PH", "tgl"), ("VN", "vie"), ("IL", "heb"), ("GR", "ell"),
];

fn lookup(t: &[(&'static str, &'static str)], k: &str) -> Option<&'static str> {
    t.iter().find(|(a, _)| *a == k).map(|(_, b)| *b)
}

/// Python str(code or "") for a JSON value
fn py_str_or(v: Option<&Value>) -> String {
    if truthy(v) {
        py_str(v)
    } else {
        String::new()
    }
}

fn norm_lang_v(v: Option<&Value>) -> String {
    norm_lang(&py_str_or(v))
}

/// Any language tag (eng / en / fre / fra / pt-BR / 'English') -> ISO 639-2/T three-letter code, or 'und'.
pub fn norm_lang(code: &str) -> String {
    let c = code.trim().to_lowercase().replace('_', "-");
    if c.is_empty() {
        return "und".into();
    }
    let c = c.split('-').next().unwrap_or("").to_string();
    let n = c.chars().count();
    if n == 2 || c == "fil" {
        return lookup(TWO_TO_THREE, &c).unwrap_or("und").to_string();
    }
    if n == 3 {
        if ["mis", "mul", "zxx"].contains(&c.as_str()) {
            return "und".into();
        }
        return lookup(B2T, &c).map(|x| x.to_string()).unwrap_or(c);
    }
    for (k, v) in LANG_NAME {
        if v.to_lowercase() == c {
            return k.to_string();
        }
    }
    "und".into()
}

fn lang_name(code: &str) -> String {
    let c = norm_lang(code);
    match lookup(LANG_NAME, &c) {
        Some(n) => n.to_string(),
        None => {
            if c != "und" {
                c.to_uppercase()
            } else {
                "Unknown language".into()
            }
        }
    }
}

fn country_lang(cc: &str) -> Option<&'static str> {
    lookup(COUNTRY_LANG, &cc.to_uppercase())
}

// ---------------------------------------------------------------- source analysis
fn probe_raw(f: &Path) -> Result<Value, String> {
    let exe = fp().map(|p| p.to_string_lossy().into_owned()).unwrap_or_else(|| "ffprobe".into());
    let args = vec![
        "-v".into(), "error".into(), "-print_format".into(), "json".into(), "-show_format".into(), "-show_streams".into(), "-show_chapters".into(),
        f.to_string_lossy().into_owned(),
    ];
    let out = run(&exe, &args, 300).map(|r| r.1).unwrap_or_default();
    let d: Value = serde_json::from_str(if out.trim().is_empty() { "{}" } else { &out }).map_err(|e| e.to_string())?;
    if !truthy(d.get("streams")) {
        return Err("Couldn't read that file (ffprobe)".into());
    }
    Ok(d)
}

/// The first frame's colour transfer, asked only when the stream's tag is missing/"unknown" on a 10/12-bit picture:
/// FFmpeg 8.1 reports the stream as "unknown" when only the bitstream (not the container) says PQ/HLG. Cached per file.
pub fn frame_trc(f: &Path, v: &Value) -> String {
    use std::collections::HashMap;
    use std::sync::{Mutex, OnceLock};
    static MEM: OnceLock<Mutex<HashMap<(String, u64, u64), String>>> = OnceLock::new();
    let trc = py_str_or(v.get("color_transfer")).to_lowercase();
    if !(trc.is_empty() || trc == "unknown") {
        return trc;
    }
    let pix = py_str_or(v.get("pix_fmt"));
    let bits = v.get("bits_per_raw_sample").and_then(|x| x.as_str().and_then(|t| t.parse::<i64>().ok()).or_else(|| x.as_i64())).unwrap_or(0);
    if !(pix.contains("10") || pix.contains("12") || bits >= 10) {
        return trc;
    }
    let Ok(md) = std::fs::metadata(f) else { return trc };
    let mt = md.modified().ok().and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok()).map(|d| d.as_secs()).unwrap_or(0);
    let key = (f.to_string_lossy().into_owned(), md.len(), mt);
    let mem = MEM.get_or_init(|| Mutex::new(HashMap::new()));
    if let Some(got) = mem.lock().unwrap_or_else(|e| e.into_inner()).get(&key).cloned() {
        return if got.is_empty() { trc } else { got };
    }
    let exe = fp().map(|p| p.to_string_lossy().into_owned()).unwrap_or_else(|| "ffprobe".into());
    let mut args = strs(&["-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1", "-show_entries", "frame=color_transfer", "-of", "default=nw=1:nk=1"]);
    args.push(f.to_string_lossy().into_owned());
    let out = run(&exe, &args, 60).map(|r| r.1).unwrap_or_default();
    let got = out.lines().map(|l| l.trim().to_lowercase()).find(|l| !l.is_empty()).unwrap_or_default();
    {
        let mut m = mem.lock().unwrap_or_else(|e| e.into_inner());
        if m.len() > 4096 {
            m.clear();
        }
        m.insert(key, got.clone());
    }
    if got.is_empty() { trc } else { got }
}

fn hdr_meta(f: &Path) -> Value {
    let exe = fp().map(|p| p.to_string_lossy().into_owned()).unwrap_or_else(|| "ffprobe".into());
    let args = strs(&["-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1", "-show_frames", "-show_entries", "frame=side_data_list", "-print_format", "json"]);
    let mut args = args;
    args.push(f.to_string_lossy().into_owned());
    let Some((_, out, _)) = run(&exe, &args, 120) else { return json!({}) };
    let Ok(d) = serde_json::from_str::<Value>(if out.trim().is_empty() { "{}" } else { &out }) else { return json!({}) };
    let mut res = Map::new();
    let frames = d.get("frames").and_then(|x| x.as_array()).cloned().unwrap_or_default();
    let list = frames.first().and_then(|fr| fr.get("side_data_list")).and_then(|x| x.as_array()).cloned().unwrap_or_default();
    for sd in list {
        let t = s(&sd, "side_data_type").to_lowercase();
        if t.contains("mastering display") {
            let keys = ["green_x", "green_y", "blue_x", "blue_y", "red_x", "red_y", "white_point_x", "white_point_y"];
            if keys.iter().chain(["max_luminance", "min_luminance"].iter()).all(|k| sd.get(*k).is_some()) {
                let c = |k: &str| py_round(frac_t(sd.get(k)).unwrap_or(0.0) * 50000.0);
                let l = |k: &str| py_round(frac_t(sd.get(k)).unwrap_or(0.0) * 10000.0);
                res.insert(
                    "master-display".into(),
                    json!(format!(
                        "G({},{})B({},{})R({},{})WP({},{})L({},{})",
                        c("green_x"), c("green_y"), c("blue_x"), c("blue_y"), c("red_x"), c("red_y"),
                        c("white_point_x"), c("white_point_y"), l("max_luminance"), l("min_luminance")
                    )),
                );
            }
        } else if t.contains("content light level") {
            let mc = sd.get("max_content").map(|v| py_int(Some(v))).unwrap_or(Some(0));
            let ma = sd.get("max_average").map(|v| py_int(Some(v))).unwrap_or(Some(0));
            if let (Some(a), Some(b)) = (mc, ma) {
                res.insert("max-cll".into(), json!(format!("{},{}", a, b)));
            }
        }
    }
    Value::Object(res)
}

fn tags_of(st: &Value) -> Map<String, Value> {
    st.get("tags").and_then(|x| x.as_object()).cloned().unwrap_or_default()
}

fn tag_s(st: &Value, k: &str) -> String {
    let t = tags_of(st);
    py_str_or(t.get(k))
}

fn tag_bps(st: &Value) -> i64 {
    for (k, v) in tags_of(st) {
        if k.to_uppercase().starts_with("BPS") {
            if let Some(n) = py_int(Some(&v)) {
                return n;
            }
        }
    }
    0
}

fn tag_num(st: &Value, key: &str) -> Option<i64> {
    for (k, v) in tags_of(st) {
        let u = k.to_uppercase();
        if u == key || u.starts_with(&format!("{}-", key)) {
            if let Some(n) = py_int(Some(&v)) {
                return Some(n);
            }
        }
    }
    None
}

fn stream_bytes(st: &Value, dur: f64, exact: bool) -> Option<i64> {
    if let Some(n) = tag_num(st, "NUMBER_OF_BYTES").filter(|n| *n != 0) {
        return Some(n);
    }
    let bps = tag_num(st, "BPS").filter(|n| *n != 0).unwrap_or_else(|| int0(st.get("bit_rate")));
    if bps != 0 && dur != 0.0 {
        return Some((bps as f64 / 8.0 * dur) as i64);
    }
    if exact {
        return None;
    }
    let mins = dur / 60.0;
    let t = s(st, "codec_type");
    let cn = s(st, "codec_name");
    if t == "subtitle" {
        return Some((mins * if BITMAP_SUBS.contains(&cn) { 150e3 } else { 3e3 }) as i64);
    }
    if t == "audio" {
        let kbps = match cn {
            "truehd" => 4000.0,
            "dts" => 1500.0,
            "flac" => 2000.0,
            "pcm_s24le" => 4600.0,
            "ac3" => 640.0,
            "eac3" => 768.0,
            "aac" => 192.0,
            "opus" => 256.0,
            _ => 640.0,
        };
        return Some((kbps * 1000.0 / 8.0 * dur) as i64);
    }
    Some(0)
}

fn obj_or_empty(v: Option<&Value>) -> Value {
    match v {
        Some(Value::Object(o)) if !o.is_empty() => Value::Object(o.clone()),
        _ => json!({}),
    }
}

fn str_or_null(v: Option<&Value>) -> Value {
    match v {
        Some(Value::String(t)) => json!(t),
        Some(Value::Null) | None => Value::Null,
        Some(x) => x.clone(),
    }
}

fn analyse(f: &Path) -> Result<Value, String> {
    let raw = probe_raw(f)?;
    let streams = raw["streams"].as_array().cloned().unwrap_or_default();
    let v = streams
        .iter()
        .find(|x| s(x, "codec_type") == "video" && !truthy(x.get("disposition").and_then(|d| d.get("attached_pic"))))
        .cloned()
        .ok_or("No video stream in that file")?;
    let audio: Vec<&Value> = streams.iter().filter(|x| s(x, "codec_type") == "audio").collect();
    let subs: Vec<&Value> = streams.iter().filter(|x| s(x, "codec_type") == "subtitle").collect();
    let atts: Vec<&Value> = streams.iter().filter(|x| s(x, "codec_type") == "attachment").collect();
    let fmt = raw.get("format").cloned().unwrap_or_else(|| json!({}));
    let mut dur = if truthy(fmt.get("duration")) { f64v(fmt.get("duration")) } else { 0.0 };
    if dur == 0.0 {
        dur = if truthy(v.get("duration")) { f64v(v.get("duration")) } else { 0.0 };
    }
    let mut fps = frac_t(v.get("avg_frame_rate")).or_else(|| frac_t(v.get("r_frame_rate"))).unwrap_or(24.0);
    if fps == 0.0 || fps > 240.0 || fps < 1.0 {
        fps = 24.0;
    }
    let trc = py_str_or(v.get("color_transfer")).to_lowercase();
    let eff = frame_trc(f, &v);
    let dovi = v.get("side_data_list").and_then(|x| x.as_array()).map(|a| {
        a.iter().any(|sd| {
            let t = py_str_or(sd.get("side_data_type")).to_lowercase();
            t.contains("dovi") || t.contains("dolby vision")
        })
    });
    let hdr: Value = if dovi.unwrap_or(false) {
        json!("dv")
    } else if eff == "smpte2084" {
        json!("hdr10")
    } else if eff == "arib-std-b67" {
        json!("hlg")
    } else {
        Value::Null
    };
    let mut prim = 0usize;
    for (i, a) in audio.iter().enumerate() {
        if truthy(a.get("disposition").and_then(|d| d.get("default"))) {
            prim = i;
            break;
        }
    }
    let atmos = audio.iter().any(|a| format!("{} {}", py_str_or(a.get("profile")), tag_s(a, "title")).to_lowercase().contains("atmos"));
    let alist: Vec<Value> = audio
        .iter()
        .map(|a| {
            let lang = tag_s(a, "language");
            let br = int0(a.get("bit_rate"));
            json!({"codec": str_or_null(a.get("codec_name")), "channels": if truthy(a.get("channels")) { int0(a.get("channels")) } else { 2 },
                   "layout": py_str_or(a.get("channel_layout")), "lang": if lang.is_empty() { "und".to_string() } else { lang },
                   "title": tag_s(a, "title"), "profile": py_str_or(a.get("profile")),
                   "bitrate": if br != 0 { br } else { tag_bps(a) }, "disp": obj_or_empty(a.get("disposition")),
                   "abs": int0(a.get("index")), "bytes": stream_bytes(a, dur, false)})
        })
        .collect();
    let slist: Vec<Value> = subs
        .iter()
        .map(|x| {
            let lang = tag_s(x, "language");
            json!({"abs": int0(x.get("index")), "codec": py_str_or(x.get("codec_name")),
                   "lang": if lang.is_empty() { "und".to_string() } else { lang },
                   "title": tag_s(x, "title"), "disp": obj_or_empty(x.get("disposition")),
                   "bytes": stream_bytes(x, dur, false), "bytesEstimated": stream_bytes(x, dur, true).is_none()})
        })
        .collect();
    let tlist: Vec<Value> = atts
        .iter()
        .map(|x| {
            json!({"abs": int0(x.get("index")), "codec": py_str_or(x.get("codec_name")), "filename": tag_s(x, "filename"),
                   "mimetype": tag_s(x, "mimetype"), "bytes": int0(x.get("extradata_size"))})
        })
        .collect();
    let mut size = int0(fmt.get("size"));
    if size == 0 {
        size = std::fs::metadata(f).map(|m| m.len() as i64).unwrap_or(0);
    }
    Ok(json!({"duration": dur, "fps": fps, "width": int0(v.get("width")), "height": int0(v.get("height")),
              "vcodec": str_or_null(v.get("codec_name")), "pix": py_str_or(v.get("pix_fmt")), "hdr": hdr, "trc": trc,
              "primaries": py_str_or(v.get("color_primaries")), "matrix": py_str_or(v.get("color_space")),
              "audio": alist, "subList": slist, "attachments": tlist,
              "primary": prim, "atmos": atmos, "subs": subs.len(), "size": size,
              "chapters": raw.get("chapters").and_then(|x| x.as_array()).map(|a| a.len()).unwrap_or(0)}))
}

/// The library title's original language (ISO 639-1) from cached TMDB details, else from its origin country.
fn orig_lang(vid: &str) -> Option<String> {
    let app = APP.get()?;
    let scan = app.lib.scan_shared();
    for t in scan.get("titles").and_then(|x| x.as_array())? {
        let hit = s(t, "videoPath") == vid || t.get("episodes").and_then(|e| e.as_array()).map(|a| a.iter().any(|e| s(e, "videoPath") == vid)).unwrap_or(false);
        if !hit {
            continue;
        }
        let tid = py_int(t.get("tmdbId")).filter(|x| *x != 0)?;
        let path = format!("/{}/{}", if s(t, "type") == "show" { "tv" } else { "movie" }, tid);
        let d = app.cat.tmdb.cached(&path, &[], 12.0 * 3600.0).unwrap_or_else(|_| json!({}));
        let ol = s(&d, "original_language");
        if !ol.is_empty() && ol != "xx" && ol != "cn" {
            return Some(ol.to_string());
        }
        if ol == "cn" {
            return Some("zh".into());
        }
        let oc = d.get("origin_country").and_then(|x| x.as_array()).and_then(|a| a.first()).and_then(|x| x.as_str()).filter(|x| !x.is_empty()).map(|x| x.to_string()).or_else(|| {
            d.get("production_countries").and_then(|x| x.as_array()).and_then(|a| a.first()).and_then(|x| x.get("iso_3166_1")).and_then(|x| x.as_str()).map(|x| x.to_string())
        });
        return oc.and_then(|c| country_lang(&c)).map(|x| x.to_string());
    }
    None
}

fn source_info(vid: &str, f: &Path) -> Result<Value, String> {
    let mut src = analyse(f)?;
    if ["hdr10", "dv"].contains(&s(&src, "hdr")) {
        src["hdrMeta"] = hdr_meta(f);
    }
    src["origLang"] = json!(norm_lang(&orig_lang(vid).unwrap_or_default()));
    Ok(src)
}

fn target_dims(src: &Value, video: &str) -> (i64, i64) {
    let sw = int0(src.get("width"));
    let sh = int0(src.get("height"));
    if video == "keep" {
        return (sw, sh);
    }
    let (tw, th) = target_wh(video);
    let w = if sw != 0 { sw as f64 } else { tw };
    let h = if sh != 0 { sh as f64 } else { th };
    let scale = 1.0f64.min(tw / w).min(th / h);
    let nw = py_round(w * scale / 2.0) * 2;
    let nh = py_round(h * scale / 2.0) * 2;
    (nw.max(2), nh.max(2))
}

fn video_label(w: i64, h: i64) -> String {
    if w >= 3000 || h >= 1800 {
        "4K".into()
    } else if w >= 1800 || h >= 1000 {
        "1080p".into()
    } else if w >= 1200 || h >= 700 {
        "720p".into()
    } else {
        format!("{}p", h)
    }
}

fn sub_fmt(c: &str) -> String {
    match c {
        "subrip" | "srt" => "SRT".into(),
        "ass" => "ASS".into(),
        "ssa" => "SSA".into(),
        "hdmv_pgs_subtitle" => "PGS".into(),
        "dvd_subtitle" => "VobSub".into(),
        "dvb_subtitle" => "DVB".into(),
        "mov_text" | "text" => "Text".into(),
        "webvtt" => "WebVTT".into(),
        _ => c.to_uppercase(),
    }
}

fn is_commentary(a: &Value) -> bool {
    disp_flag(a, "comment") || s(a, "title").to_lowercase().contains("commentary")
}

fn is_forced(x: &Value) -> bool {
    disp_flag(x, "forced") || s(x, "title").to_lowercase().contains("forced")
}

fn is_sdh(x: &Value) -> bool {
    let t = s(x, "title").to_lowercase();
    disp_flag(x, "hearing_impaired") || t.contains("sdh") || t.contains("hearing") || t.trim() == "cc"
}

fn original_language(src: &Value) -> String {
    let o = norm_lang_v(src.get("origLang"));
    if o != "und" {
        return o;
    }
    for a in src.get("audio").and_then(|x| x.as_array()).cloned().unwrap_or_default() {
        if norm_lang_v(a.get("lang")) != "und" && !is_commentary(&a) {
            return norm_lang_v(a.get("lang"));
        }
    }
    "und".into()
}

fn arr(v: &Value, k: &str) -> Vec<Value> {
    v.get(k).and_then(|x| x.as_array()).cloned().unwrap_or_default()
}

fn str_set(v: Option<&Value>) -> HashSet<String> {
    v.and_then(|x| x.as_array()).map(|a| a.iter().filter_map(|x| x.as_str().map(|t| t.to_string())).collect()).unwrap_or_default()
}

struct Sel {
    audio: Vec<(usize, String)>,
    subs: Vec<usize>,
    attach: Vec<usize>,
    info: Value,
}

fn alabel(a: &Value) -> String {
    let ch = int0(a.get("channels"));
    let chs = match ch {
        1 => "Mono".to_string(),
        2 => "Stereo".to_string(),
        6 => "5.1".to_string(),
        8 => "7.1".to_string(),
        n => format!("{}ch", n),
    };
    let codec = py_str_or(a.get("codec"));
    let name = match codec.as_str() {
        "truehd" => "Dolby TrueHD".to_string(),
        "eac3" => "Dolby Digital Plus".to_string(),
        "ac3" => "Dolby Digital".to_string(),
        "dts" => "DTS".to_string(),
        "aac" => "AAC".to_string(),
        "opus" => "Opus".to_string(),
        "flac" => "FLAC".to_string(),
        c => c.to_uppercase(),
    };
    let mut lab = format!("{} {}", name, chs);
    if format!("{}{}", s(a, "profile"), s(a, "title")).to_lowercase().contains("atmos") {
        lab.push_str(" + Atmos");
    }
    lab
}

/// Which audio / subtitle / attachment streams survive, and why (see select_tracks in encode.py).
fn select_tracks(src: &Value, st: &Map<String, Value>) -> Sel {
    let audio = arr(src, "audio");
    let subs = arr(src, "subList");
    let atts = arr(src, "attachments");
    let n = audio.len();
    let sa = st.get("audio").and_then(|x| x.as_str()).unwrap_or("keep");
    let default_act = if sa == "keep" { "keep" } else { "convert" };
    let orig = original_language(src);
    let mut keep_a = vec![false; n];
    let mut why_a = vec![String::new(); n];
    let mut acts: HashMap<usize, String> = HashMap::new();
    let keep_comm = truthy(st.get("keepCommentary"));
    let primary = int0(src.get("primary")).max(0) as usize;
    if let Some(Value::Array(list)) = st.get("audioTracks") {
        for t in list {
            acts.insert(int0(t.get("index")).max(0) as usize, s(t, "action").to_string());
        }
        for i in 0..n {
            keep_a[i] = acts.get(&i).map(|x| x.as_str()).unwrap_or(default_act) != "drop";
            why_a[i] = if acts.contains_key(&i) { "chosen".into() } else { "default".into() };
        }
    } else {
        let rule = st.get("audioRule").and_then(|x| x.as_str()).filter(|x| !x.is_empty()).unwrap_or("smart");
        if st.get("audioLangs").map(|x| !x.is_null()).unwrap_or(false) {
            let want = str_set(st.get("audioLangs"));
            for (i, a) in audio.iter().enumerate() {
                let lg = norm_lang_v(a.get("lang"));
                keep_a[i] = want.contains(&lg) && (keep_comm || !is_commentary(a));
                why_a[i] = if keep_a[i] {
                    "language chosen".into()
                } else if is_commentary(a) && want.contains(&lg) {
                    "commentary".into()
                } else {
                    "language not chosen".into()
                };
            }
        } else if rule == "all" {
            keep_a = vec![true; n];
            why_a = vec!["keep all".into(); n];
        } else if rule == "primary" {
            if n > 0 && primary < n {
                keep_a[primary] = true;
                why_a[primary] = "main track".into();
            }
        } else {
            let mut want: HashSet<String> = HashSet::new();
            want.insert("eng".into());
            if orig != "und" {
                want.insert(orig.clone());
            }
            want.extend(str_set(st.get("extraAudioLangs")));
            for (i, a) in audio.iter().enumerate() {
                let lg = norm_lang_v(a.get("lang"));
                if is_commentary(a) && !keep_comm {
                    why_a[i] = "commentary".into();
                    continue;
                }
                if want.contains(&lg) {
                    keep_a[i] = true;
                    why_a[i] = if lg == orig && lg != "eng" {
                        "original language".into()
                    } else if lg == "eng" {
                        "English".into()
                    } else {
                        "extra language".into()
                    };
                }
            }
            if orig != "und" && orig != "eng" && !(0..n).any(|i| keep_a[i] && norm_lang_v(audio[i].get("lang")) == orig) {
                for (i, a) in audio.iter().enumerate() {
                    if norm_lang_v(a.get("lang")) == "und" && !is_commentary(a) {
                        keep_a[i] = true;
                        why_a[i] = "untagged (probably original)".into();
                    }
                }
            }
        }
        if n > 0 && !keep_a.iter().any(|x| *x) && primary < n {
            keep_a[primary] = true;
            why_a[primary] = "main track (nothing else matched)".into();
        }
    }
    let mut plan: Vec<(usize, String)> = vec![];
    for i in 0..n {
        if keep_a[i] {
            let mut act = if !acts.is_empty() { acts.get(&i).cloned().unwrap_or_else(|| default_act.to_string()) } else { default_act.to_string() };
            if act == "convert" && sa == "keep" {
                act = "keep".into();
            }
            plan.push((i, if act == "drop" { "keep".into() } else { act }));
        }
    }
    let kept_langs: HashSet<String> = plan.iter().map(|(i, _)| norm_lang_v(audio[*i].get("lang"))).collect();
    // --- subtitles
    let mut keep_s = vec![false; subs.len()];
    let mut why_s = vec![String::new(); subs.len()];
    let mut sacts: HashMap<usize, String> = HashMap::new();
    if let Some(Value::Array(list)) = st.get("subTracks") {
        for t in list {
            sacts.insert(int0(t.get("index")).max(0) as usize, s(t, "action").to_string());
        }
    }
    let rule = st.get("subRule").and_then(|x| x.as_str()).filter(|x| !x.is_empty()).unwrap_or("english");
    let any_eng = subs.iter().any(|x| norm_lang_v(x.get("lang")) == "eng");
    let keep_forced = truthy(st.get("keepForced"));
    let sub_langs = st.get("subLangs").filter(|x| !x.is_null()).map(|x| str_set(Some(x)));
    let extra_sub = str_set(st.get("extraSubLangs"));
    for (i, x) in subs.iter().enumerate() {
        let lg = norm_lang_v(x.get("lang"));
        if let Some(a) = sacts.get(&i) {
            keep_s[i] = a == "keep";
            why_s[i] = "chosen".into();
            continue;
        }
        let mut ok;
        if let Some(sl) = &sub_langs {
            ok = sl.contains(&lg);
            why_s[i] = if ok { "language chosen".into() } else { "language not chosen".into() };
        } else if rule == "none" {
            ok = false;
            why_s[i] = "subtitles removed".into();
        } else if rule == "all" {
            ok = true;
            why_s[i] = "keep all".into();
        } else {
            ok = lg == "eng" || extra_sub.contains(&lg) || (lg == "und" && !any_eng);
            why_s[i] = if lg == "eng" {
                "English".into()
            } else if ok && lg != "und" {
                "extra language".into()
            } else if ok {
                "untagged (no English track)".into()
            } else {
                "other language".into()
            };
        }
        if !ok && keep_forced && is_forced(x) && (kept_langs.contains(&lg) || lg == "eng") && rule != "none" {
            ok = true;
            why_s[i] = "forced".into();
        }
        keep_s[i] = ok;
    }
    let kept_subs: Vec<usize> = (0..subs.len()).filter(|i| keep_s[*i]).collect();
    let need_fonts = kept_subs.iter().any(|i| ["ass", "ssa"].contains(&s(&subs[*i], "codec")));
    let mut kept_att = vec![];
    let mut why_t = vec![];
    for (i, t) in atts.iter().enumerate() {
        let img = s(t, "mimetype").starts_with("image/");
        let k = img || need_fonts;
        why_t.push(if img {
            "cover image"
        } else if need_fonts {
            "needed for styled subtitles"
        } else {
            "no styled subtitles left"
        });
        if k {
            kept_att.push(i);
        }
    }
    let plan_map: HashMap<usize, String> = plan.iter().cloned().collect();
    let info = json!({
        "originalLanguage": orig, "originalLanguageName": lang_name(&orig),
        "audio": audio.iter().enumerate().map(|(i, a)| {
            let l = py_str_or(a.get("lang"));
            json!({"index": i, "lang": norm_lang(&l), "langName": lang_name(&l), "title": a.get("title").cloned().unwrap_or(Value::Null),
                   "label": alabel(a), "codec": a.get("codec").cloned().unwrap_or(Value::Null), "channels": a.get("channels").cloned().unwrap_or(Value::Null),
                   "bytes": if truthy(a.get("bytes")) { a["bytes"].clone() } else { json!(0) },
                   "commentary": is_commentary(a), "default": disp_flag(a, "default"),
                   "keep": keep_a[i], "action": plan_map.get(&i).cloned().unwrap_or_else(|| "drop".into()), "why": why_a[i]})
        }).collect::<Vec<_>>(),
        "subs": subs.iter().enumerate().map(|(i, x)| {
            let l = py_str_or(x.get("lang"));
            json!({"index": i, "lang": norm_lang(&l), "langName": lang_name(&l), "title": x.get("title").cloned().unwrap_or(Value::Null),
                   "format": sub_fmt(s(x, "codec")), "codec": x.get("codec").cloned().unwrap_or(Value::Null),
                   "forced": is_forced(x), "sdh": is_sdh(x), "bytes": if truthy(x.get("bytes")) { x["bytes"].clone() } else { json!(0) },
                   "bytesEstimated": truthy(x.get("bytesEstimated")), "keep": keep_s[i], "why": why_s[i]})
        }).collect::<Vec<_>>(),
        "attachments": atts.iter().enumerate().map(|(i, t)| {
            json!({"index": i, "filename": py_str_or(t.get("filename")), "mimetype": py_str_or(t.get("mimetype")),
                   "bytes": if truthy(t.get("bytes")) { t["bytes"].clone() } else { json!(0) }, "keep": kept_att.contains(&i), "why": why_t[i]})
        }).collect::<Vec<_>>(),
    });
    Sel { audio: plan, subs: kept_subs, attach: kept_att, info }
}

fn has_changes(src: &Value, st: &Map<String, Value>, sel: &Sel) -> bool {
    if st.get("video").and_then(|x| x.as_str()) != Some("keep") || truthy(st.get("keepOriginalAudio")) {
        return true;
    }
    if sel.audio.iter().any(|(_, a)| a == "convert") {
        return true;
    }
    sel.audio.len() < arr(src, "audio").len() || sel.subs.len() < arr(src, "subList").len() || sel.attach.len() < arr(src, "attachments").len()
}

fn notes_for(src: &Value, st: &Map<String, Value>, caps_: &Value) -> Vec<String> {
    let mut n: Vec<String> = vec![];
    let sa = st.get("audio").and_then(|x| x.as_str()).unwrap_or("keep");
    let sv = st.get("video").and_then(|x| x.as_str()).unwrap_or("keep");
    let shdr = st.get("hdr").and_then(|x| x.as_str()).unwrap_or("keep");
    let hdr = s(src, "hdr");
    if sa != "keep" && truthy(src.get("atmos")) {
        n.push(if sa == "opus71" { "Dolby Atmos height layer will be dropped (the full 7.1 bed is kept)".into() } else { "Dolby Atmos will be dropped".into() });
    }
    if sv != "keep" && hdr == "dv" {
        n.push("Dolby Vision → HDR10 (looks almost identical on most screens)".into());
    }
    if sv != "keep" && shdr == "sdr" && !hdr.is_empty() {
        n.push("HDR will be converted to standard dynamic range".into());
    }
    if sa == "eac351" || sa == "aac20" {
        let lim = audio_opt(sa).and_then(|a| a.3).unwrap_or(2);
        if arr(src, "audio").iter().any(|a| int0(a.get("channels")) > lim) {
            n.push(format!("Surround channels will be mixed down to {}", if sa == "eac351" { "5.1" } else { "stereo" }));
        }
    }
    let sel = select_tracks(src, st);
    let inf = &sel.info;
    let ia = arr(inf, "audio");
    let kept_a: Vec<&Value> = ia.iter().filter(|a| truthy(a.get("keep"))).collect();
    let drop_a: Vec<&Value> = ia.iter().filter(|a| !truthy(a.get("keep"))).collect();
    if !kept_a.is_empty() {
        let set: BTreeSet<String> = kept_a.iter().map(|a| s(a, "langName").to_string()).collect();
        n.push(format!("Audio kept: {}", set.into_iter().collect::<Vec<_>>().join(", ")));
    }
    if !drop_a.is_empty() {
        n.push(format!(
            "{} audio track{} removed ({})",
            drop_a.len(),
            if drop_a.len() == 1 { "" } else { "s" },
            drop_a.iter().map(|a| format!("{}{}", s(a, "langName"), if truthy(a.get("commentary")) { " commentary" } else { "" })).collect::<Vec<_>>().join(", ")
        ));
    }
    let is = arr(inf, "subs");
    let ks: Vec<&Value> = is.iter().filter(|x| truthy(x.get("keep"))).collect();
    let ds = is.len() - ks.len();
    if !is.is_empty() {
        let set: BTreeSet<String> = ks.iter().map(|x| format!("{}{}", s(x, "langName"), if truthy(x.get("forced")) { " (forced)" } else { "" })).collect();
        let j = set.into_iter().collect::<Vec<_>>().join(", ");
        n.push(format!("Subtitles kept: {}", if j.is_empty() { "none".to_string() } else { j }));
    }
    if ds > 0 {
        n.push(format!("{} subtitle track{} removed", ds, if ds == 1 { "" } else { "s" }));
    }
    let dt = arr(inf, "attachments").iter().filter(|t| !truthy(t.get("keep"))).count();
    if dt > 0 {
        n.push(format!("{} font attachment{} removed (no styled subtitles left)", dt, if dt == 1 { "" } else { "s" }));
    }
    let (w, h) = (int0(src.get("width")), int0(src.get("height")));
    if (sv == "1080p" || sv == "720p") && w != 0 {
        let (tw, th) = target_wh(sv);
        if (w as f64) < tw * 0.9 && (h as f64) < th * 0.9 {
            n.push(format!("The file is already {} or smaller — the picture is re-encoded at its own size", video_label(w, h)));
        }
    }
    if sa == "opus71" && !truthy(caps_.get("opus")) {
        n.push("This ffmpeg has no Opus encoder — install a full ffmpeg (brew install ffmpeg)".into());
    }
    n
}

// ---------------------------------------------------------------- ffmpeg command builders
fn x265_params(src: &Value, st: &Map<String, Value>, mode: &str) -> String {
    let mut p: Vec<String> = vec!["log-level=error".into()];
    let sv = st.get("video").and_then(|x| x.as_str()).unwrap_or("keep");
    let shdr = st.get("hdr").and_then(|x| x.as_str()).unwrap_or("keep");
    let hdr = s(src, "hdr");
    if sv != "keep" && shdr == "keep" && (hdr == "hdr10" || hdr == "dv") {
        p.extend(strs(&["hdr10=1", "hdr10-opt=1", "repeat-headers=1", "colorprim=bt2020", "transfer=smpte2084", "colormatrix=bt2020nc"]));
        let meta = src.get("hdrMeta").cloned().unwrap_or_else(|| json!({}));
        if truthy(meta.get("master-display")) {
            p.push(format!("master-display={}", s(&meta, "master-display")));
        }
        if truthy(meta.get("max-cll")) {
            p.push(format!("max-cll={}", s(&meta, "max-cll")));
        }
    } else if sv != "keep" && shdr == "keep" && hdr == "hlg" {
        p.extend(strs(&["repeat-headers=1", "colorprim=bt2020", "transfer=arib-std-b67", "colormatrix=bt2020nc"]));
    } else {
        p.push("repeat-headers=1".into());
    }
    let cores = cpu_count();
    if mode == "background" {
        p.push(format!("pools={}", cores.clamp(1, 4)));
    } else if mode == "balanced" {
        p.push(format!("pools={}", (cores / 2).max(1)));
    }
    p.join(":")
}

fn vfilter(src: &Value, st: &Map<String, Value>) -> String {
    let sv = st.get("video").and_then(|x| x.as_str()).unwrap_or("keep");
    let (w, h) = target_dims(src, sv);
    let mut f: Vec<String> = vec![];
    if st.get("hdr").and_then(|x| x.as_str()) == Some("sdr") && !s(src, "hdr").is_empty() {
        f.push("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv".into());
    }
    if (w, h) != (int0(src.get("width")), int0(src.get("height"))) {
        f.push(format!("scale={}:{}:flags=lanczos", w, h));
    }
    f.push("format=yuv420p10le".into());
    f.join(",")
}

fn video_chunk_cmd(src_path: &Path, src: &Value, st: &Map<String, Value>, start: f64, frames: i64, out: &Path, mode: &str) -> Vec<String> {
    let mut cmd = vec![ffs()];
    cmd.extend(strs(&["-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats"]));
    if start > 0.0 {
        cmd.push("-ss".into());
        cmd.push(format!("{:.6}", start));
    }
    cmd.extend(["-i".to_string(), src_path.to_string_lossy().into_owned()]);
    cmd.extend(strs(&["-map", "0:v:0", "-an", "-sn", "-dn"]));
    if frames != 0 {
        cmd.push("-frames:v".into());
        cmd.push(frames.to_string());
    }
    let sv = st.get("video").and_then(|x| x.as_str()).unwrap_or("keep");
    cmd.extend(["-vf".to_string(), vfilter(src, st), "-c:v".into(), "libx265".into(), "-preset".into(), "slow".into(), "-crf".into(), crf(sv).to_string()]);
    cmd.extend(["-profile:v".to_string(), "main10".into(), "-x265-params".into(), x265_params(src, st, mode)]);
    if st.get("hdr").and_then(|x| x.as_str()) == Some("sdr") && !s(src, "hdr").is_empty() {
        cmd.extend(strs(&["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]));
    }
    cmd.extend(["-f".to_string(), "matroska".into(), out.to_string_lossy().into_owned()]);
    cmd
}

fn audio_codec_args(a: &str, src_ch: i64, o: usize) -> Vec<String> {
    let sel = format!("-c:a:{}", o);
    match a {
        "opus71" => {
            let ch = if src_ch >= 8 {
                8
            } else if src_ch >= 6 {
                6
            } else {
                src_ch.min(2)
            };
            let kb = match ch {
                8 => 768,
                6 => 512,
                2 => 192,
                1 => 96,
                _ => 256,
            };
            let lay = match ch {
                8 => "7.1",
                6 => "5.1",
                2 => "stereo",
                _ => "mono",
            };
            vec![sel, "libopus".into(), format!("-b:a:{}", o), format!("{}k", kb), format!("-mapping_family:a:{}", o), if ch > 2 { "1".into() } else { "0".into() },
                 format!("-filter:a:{}", o), format!("aformat=channel_layouts={}", lay)]
        }
        "eac351" => {
            let ch = if src_ch >= 6 { 6 } else { src_ch.min(2) };
            vec![sel, "eac3".into(), format!("-b:a:{}", o), format!("{}k", if ch == 6 { 640 } else { 256 }), format!("-ac:a:{}", o), ch.to_string()]
        }
        "aac20" => vec![sel, "aac".into(), format!("-b:a:{}", o), "256k".into(), format!("-ac:a:{}", o), "2".into()],
        _ => vec![sel, "copy".into()],
    }
}

fn disposition_args(src: &Value, t: usize, o: usize) -> Vec<String> {
    let a = arr(src, "audio").get(t).cloned().unwrap_or_else(|| json!({}));
    let flags: Vec<&str> = ["default", "forced", "comment", "original", "dub", "visual_impaired", "hearing_impaired"].into_iter().filter(|k| disp_flag(&a, k)).collect();
    vec![format!("-disposition:a:{}", o), if flags.is_empty() { "0".into() } else { flags.join("+") }]
}

fn audio_cmd(src_path: &Path, src: &Value, st: &Map<String, Value>, out: &Path) -> Vec<String> {
    let plan = select_tracks(src, st).audio;
    let audio = arr(src, "audio");
    let sa = st.get("audio").and_then(|x| x.as_str()).unwrap_or("keep");
    let mut cmd = vec![ffs()];
    cmd.extend(strs(&["-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats"]));
    cmd.extend(["-i".to_string(), src_path.to_string_lossy().into_owned()]);
    cmd.extend(strs(&["-vn", "-sn", "-dn"]));
    for (o, (t, act)) in plan.iter().enumerate() {
        cmd.extend(["-map".to_string(), format!("0:a:{}", t)]);
        if act == "convert" {
            cmd.extend(audio_codec_args(sa, int0(audio[*t].get("channels")), o));
        } else {
            cmd.extend([format!("-c:a:{}", o), "copy".into()]);
        }
        cmd.extend(disposition_args(src, *t, o));
    }
    let o = plan.len();
    let primary = int0(src.get("primary")).max(0) as usize;
    let pm: HashMap<usize, String> = plan.iter().cloned().collect();
    if truthy(st.get("keepOriginalAudio")) && !plan.is_empty() && pm.get(&primary).map(|x| x.as_str()) == Some("convert") {
        let title = s(&audio[primary], "title");
        cmd.extend([
            "-map".to_string(), format!("0:a:{}", primary), format!("-c:a:{}", o), "copy".into(), format!("-disposition:a:{}", o), "0".into(),
            format!("-metadata:s:a:{}", o), format!("title={} (original)", if title.is_empty() { "Original" } else { title }),
        ]);
    }
    cmd.extend(["-f".to_string(), "matroska".into(), out.to_string_lossy().into_owned()]);
    cmd
}

// ---------------------------------------------------------------- process running (modes, pause, cancel)
fn prefix(mode: &str) -> Vec<String> {
    let mut pre = vec![];
    if mode == "background" {
        if have_bin("taskpolicy") {
            pre.extend(strs(&["taskpolicy", "-c", "background"]));
        }
        if have_bin("nice") {
            pre.extend(strs(&["nice", "-n", "19"]));
        }
    } else if mode == "balanced" && have_bin("nice") {
        pre.extend(strs(&["nice", "-n", "10"]));
    }
    pre
}

fn apply_mode_to_running(mode: &str) {
    let Some((pid, _)) = proc_slot().clone() else { return };
    let prio = match mode {
        "background" => 19,
        "balanced" => 10,
        _ => 0,
    };
    let _ = run("renice", &[prio.to_string(), "-p".into(), pid.to_string()], 5);
    if have_bin("taskpolicy") {
        let _ = run("taskpolicy", &[if mode == "background" { "-b".into() } else { "-B".into() }, "-p".into(), pid.to_string()], 5);
    }
}

enum Fail {
    /// paused / cancelled mid-step ("pause" | "cancel")
    Stop(String),
    /// the Google Drive mount went away: retried later
    Drive(String),
    Other(String),
}

impl From<String> for Fail {
    fn from(e: String) -> Fail {
        Fail::Other(e)
    }
}

fn stop_of(job_id: &str) -> Option<String> {
    let g = q();
    g.jobs.iter().find(|j| s(j, "id") == job_id).and_then(|j| j.get("_stop")).and_then(|x| x.as_str()).filter(|x| !x.is_empty()).map(|x| x.to_string())
}

/// Run ffmpeg / rclone with the queue's speed mode; parse -progress output; honour pause / cancel.
fn run_job(job_id: &str, cmd: Vec<String>, mut on_progress: Option<&mut dyn FnMut(Option<f64>, Option<f64>)>, timeout: Option<f64>) -> Result<String, Fail> {
    if let Some(k) = stop_of(job_id) {
        return Err(Fail::Stop(k));
    }
    let mode = q().mode.clone();
    let mut full = prefix(&mode);
    full.extend(cmd);
    log(job_id, &format!("$ {}", full.join(" ")));
    let mut child = Command::new(&full[0]).args(&full[1..]).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().map_err(|e| Fail::Other(e.to_string()))?;
    *proc_slot() = Some((child.id(), job_id.to_string()));
    let err_lines: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(vec![]));
    let te = {
        let el = err_lines.clone();
        let se = child.stderr.take();
        std::thread::spawn(move || {
            if let Some(se) = se {
                for line in BufReader::new(se).lines().map_while(Result::ok) {
                    let mut g = el.lock().unwrap_or_else(|e| e.into_inner());
                    g.push(format!("{}\n", line));
                    if g.len() > 200 {
                        g.drain(..100);
                    }
                }
            }
        })
    };
    let started = Instant::now();
    let mut cur: HashMap<String, String> = HashMap::new();
    let over = |st: &Instant| timeout.map(|t| st.elapsed().as_secs_f64() > t).unwrap_or(false);
    if let Some(so) = child.stdout.take() {
        for line in BufReader::new(so).lines().map_while(Result::ok) {
            let line = line.trim();
            if let Some((k, v)) = line.split_once('=') {
                cur.insert(k.to_string(), v.to_string());
                if k == "progress" {
                    if let Some(cb) = on_progress.as_deref_mut() {
                        let t = cur.get("out_time_us").filter(|x| !x.is_empty()).or_else(|| cur.get("out_time_ms").filter(|x| !x.is_empty()))
                            .map(|x| x.trim().parse::<i64>().ok().map(|n| n as f64 / 1e6));
                        let t = match t {
                            Some(Some(x)) => Some(x),
                            Some(None) => None,
                            None => Some(0.0),
                        };
                        let fps = cur.get("fps").and_then(|x| frac_t(Some(&json!(x))));
                        (*cb)(t, fps);
                    }
                }
            }
            if stop_of(job_id).is_some() || over(&started) {
                break;
            }
        }
    }
    if stop_of(job_id).is_some() || over(&started) {
        if cfg!(unix) {
            let _ = Command::new("kill").args(["-TERM", &child.id().to_string()]).stdout(Stdio::null()).stderr(Stdio::null()).status();
        } else {
            let _ = child.kill(); // Windows: no SIGTERM, and a `kill` on PATH would be Git's MSYS one (different pids)
        }
        let t0 = Instant::now();
        loop {
            match child.try_wait() {
                Ok(Some(_)) => break,
                _ if t0.elapsed() > Duration::from_secs(10) => {
                    let _ = child.kill();
                    break;
                }
                _ => std::thread::sleep(Duration::from_millis(50)),
            }
        }
    }
    let rc = child.wait().map(|s| s.code().unwrap_or(-1)).unwrap_or(-1);
    let _ = te.join();
    *proc_slot() = None;
    if let Some(k) = stop_of(job_id) {
        return Err(Fail::Stop(k));
    }
    let lines = err_lines.lock().unwrap_or_else(|e| e.into_inner()).clone();
    if rc != 0 {
        let tail = lines[lines.len().saturating_sub(12)..].concat();
        let msg = tail.trim();
        log(job_id, &format!("exit {}: {}", rc, msg));
        let last = msg.lines().last().map(|l| l.chars().take(300).collect::<String>());
        return Err(Fail::Other(match last {
            Some(l) if !msg.is_empty() => l,
            _ => format!("ffmpeg exited with {}", rc),
        }));
    }
    Ok(lines.concat())
}

// ---------------------------------------------------------------- estimates
fn resolve_path(p: &Path) -> PathBuf {
    if let Ok(r) = p.canonicalize() {
        return r;
    }
    match (p.parent(), p.file_name()) {
        (Some(par), Some(n)) if !par.as_os_str().is_empty() => resolve_path(par).join(n),
        _ => p.to_path_buf(),
    }
}

fn mtime_i(m: &std::fs::Metadata) -> i64 {
    m.modified().ok().and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok()).map(|d| d.as_secs() as i64).unwrap_or(0)
}

fn est_key(f: &Path, st: &Map<String, Value>) -> String {
    let m = std::fs::metadata(f).ok();
    let size = m.as_ref().map(|m| m.len()).unwrap_or(0);
    let mt = m.as_ref().map(mtime_i).unwrap_or(0);
    let raw = format!("{}|{}|{}|{}", resolve_path(f).to_string_lossy(), size, mt, settings_key(st));
    crate::util::hex(Sha1::digest(raw.as_bytes()).as_slice())[..16].to_string()
}

fn est_cache_file(key: &str) -> PathBuf {
    let d = enc_dir().join("estimates");
    let _ = std::fs::create_dir_all(&d);
    d.join(format!("{}.json", key))
}

fn app() -> Result<&'static App, String> {
    APP.get().map(|a| a.as_ref()).ok_or_else(|| "Encoding isn't available".to_string())
}

fn lib_path(vid: &str) -> Result<PathBuf, String> {
    let a = app()?;
    a.lib.path_of(vid.trim_start_matches('/')).ok_or_else(|| "That library folder isn't connected".to_string())
}

fn inside_lib(p: &Path) -> bool {
    let Ok(a) = app() else { return false };
    let rp = resolve_path(p);
    a.lib.roots().iter().any(|r| rp.starts_with(&r.real))
}

fn is_remote(f: &Path) -> bool {
    let Ok(a) = app() else { return false };
    let fs = resolve_path(f).to_string_lossy().into_owned();
    a.lib.roots().iter().any(|r| r.remote && fs.starts_with(&*resolve_path(&r.path).to_string_lossy())) || fs.contains("NimbusDrive")
}

fn title_of(vid: &str) -> String {
    if let Ok(a) = app() {
        let scan = a.lib.scan_shared();
        for t in scan.get("titles").and_then(|x| x.as_array()).cloned().unwrap_or_default() {
            if s(&t, "videoPath") == vid {
                return py_str_or(t.get("title"));
            }
            for e in arr(&t, "episodes") {
                if s(&e, "videoPath") == vid {
                    return format!("{} · S{:02}E{:02}", py_str_or(t.get("title")), int0(e.get("season")), int0(e.get("episode")));
                }
            }
        }
    }
    stem(Path::new(vid))
}

fn stem(p: &Path) -> String {
    p.file_stem().map(|x| x.to_string_lossy().into_owned()).unwrap_or_default()
}

fn suffix(p: &Path) -> String {
    p.extension().map(|x| format!(".{}", x.to_string_lossy())).unwrap_or_default()
}

fn fname(p: &Path) -> String {
    p.file_name().map(|x| x.to_string_lossy().into_owned()).unwrap_or_default()
}

fn start_estimate(vid: &str, preset: Option<&Value>, settings: Option<&Value>) -> Result<Value, String> {
    let (preset, st) = resolve_settings(preset, settings)?;
    let f = lib_path(vid)?;
    if !inside_lib(&f) || !f.is_file() {
        return Err("Unknown video".into());
    }
    let c = caps(false);
    if !truthy(c.get("available")) {
        return Err(c.get("reason").and_then(|x| x.as_str()).filter(|x| !x.is_empty()).unwrap_or("Encoding isn't available").to_string());
    }
    let key = est_key(&f, &st);
    {
        let mut e = est();
        if let Some(x) = e.get(&key) {
            if ["running", "done"].contains(&s(x, "status")) {
                let mut r = x.clone();
                r["key"] = json!(key);
                return Ok(r);
            }
        }
        let cf = est_cache_file(&key);
        if cf.exists() {
            if let Ok(mut res) = std::fs::read_to_string(&cf).map_err(|e| e.to_string()).and_then(|t| serde_json::from_str::<Value>(&t).map_err(|e| e.to_string())) {
                if res.is_object() {
                    res["cached"] = json!(true);
                    let fb = free_bytes(None);
                    res["freeDiskAvailable"] = json!(fb);
                    res["enoughDisk"] = json!(fb as f64 >= f64v(res.get("freeDiskNeeded")));
                    let ent = json!({"status": "done", "progress": 100, "result": res});
                    e.insert(key.clone(), ent.clone());
                    let mut r = ent;
                    r["key"] = json!(key);
                    return Ok(r);
                }
            }
        }
        e.insert(key.clone(), json!({"status": "running", "progress": 0}));
    }
    let (k2, v2) = (key.clone(), vid.to_string());
    let _ = std::thread::Builder::new().name("nimbus-estimate".into()).spawn(move || estimate_worker(&k2, &v2, &f, &preset, &st));
    let mut r = est().get(&key).cloned().unwrap_or_else(|| json!({"status": "running", "progress": 0}));
    r["key"] = json!(key);
    Ok(r)
}

fn get_estimate(key: &str) -> Result<Value, String> {
    let e = est();
    let mut r = e.get(key).cloned().ok_or("Unknown estimate")?;
    r["key"] = json!(key);
    Ok(r)
}

fn estimate_worker(key: &str, vid: &str, f: &Path, preset: &str, st: &Map<String, Value>) {
    let tmp = work_root().join(format!("est-{}", key));
    let r = estimate_inner(key, vid, f, preset, st, &tmp);
    let ent = match r {
        Ok(res) => {
            let _ = std::fs::write(est_cache_file(key), serde_json::to_string(&res).unwrap_or_default());
            json!({"status": "done", "progress": 100, "result": res})
        }
        Err(e) => json!({"status": "error", "progress": 100, "error": e.chars().take(300).collect::<String>()}),
    };
    est().insert(key.to_string(), ent);
    let _ = std::fs::remove_dir_all(&tmp);
}

fn vmaf(enc: &Path, src_path: &Path, pos: f64, frames: i64, src: &Value, st: &Map<String, Value>) -> Option<f64> {
    let (w, h) = target_dims(src, st.get("video").and_then(|x| x.as_str()).unwrap_or("keep"));
    let args = vec![
        "-hide_banner".into(), "-nostdin".into(), "-loglevel".into(), "error".into(), "-i".into(), enc.to_string_lossy().into_owned(), "-ss".into(), format!("{:.6}", pos),
        "-i".into(), src_path.to_string_lossy().into_owned(), "-frames:v".into(), frames.to_string(), "-lavfi".into(),
        format!("[1:v]scale={}:{}:flags=bicubic,format=yuv420p10le[r];[0:v]format=yuv420p10le[d];[d][r]libvmaf=n_threads=4", w, h),
        "-f".into(), "null".into(), "-".into(),
    ];
    let (_, _, err) = run(&ffs(), &args, 1800)?;
    Regex::new(r"VMAF score[:=]\s*([\d.]+)").ok()?.captures(&err).and_then(|c| c[1].parse::<f64>().ok())
}

fn qlabel(q: Option<f64>) -> Value {
    match q {
        None => Value::Null,
        Some(q) => json!(if q >= 95.0 {
            "Visually identical"
        } else if q >= 92.0 {
            "Excellent"
        } else if q >= 88.0 {
            "Very good"
        } else {
            "Good"
        }),
    }
}

fn gb(n: f64) -> String {
    format!("{:.1} GB", n / 1e9)
}

fn estimate_inner(key: &str, vid: &str, f: &Path, preset: &str, st: &Map<String, Value>, tmp: &Path) -> Result<Value, String> {
    let src = source_info(vid, f)?;
    let sel = select_tracks(&src, st);
    if !has_changes(&src, st, &sel) {
        return Err("Nothing to change — this file only has the tracks you're keeping".into());
    }
    let dur = if f64v(src.get("duration")) != 0.0 { f64v(src.get("duration")) } else { 1.0 };
    let mut size = int0(src.get("size")) as f64;
    if size == 0.0 {
        size = std::fs::metadata(f).map(|m| m.len() as f64).unwrap_or(0.0);
    }
    let _ = std::fs::create_dir_all(tmp);
    let c = caps(false);
    let sv = st.get("video").and_then(|x| x.as_str()).unwrap_or("keep").to_string();
    let sa = st.get("audio").and_then(|x| x.as_str()).unwrap_or("keep").to_string();
    let mi = app().ok().and_then(|a| crate::playinfo::media_info(a, vid, None).ok()).filter(|v| v.is_object()).unwrap_or_else(|| json!({}));
    let mi_audio = arr(&mi, "audio");
    let src_audio = arr(&src, "audio");
    let mut audio_src_bytes: f64 = mi_audio.iter().map(|a| int0(a.get("estBytes")) as f64).sum();
    if audio_src_bytes == 0.0 {
        audio_src_bytes = src_audio.iter().map(|a| int0(a.get("bytes")) as f64).sum();
    }
    if audio_src_bytes == 0.0 {
        audio_src_bytes = src_audio.iter().map(|a| int0(a.get("bitrate")) as f64).sum::<f64>() / 8.0 * dur;
    }
    let subl = arr(&src, "subList");
    let attl = arr(&src, "attachments");
    let subs_src_bytes: f64 = subl.iter().map(|x| int0(x.get("bytes")) as f64).sum();
    let att_src_bytes: f64 = attl.iter().map(|x| int0(x.get("bytes")) as f64).sum();
    let mut video_src_bytes = int0(mi.get("estVideoBytes")) as f64;
    if video_src_bytes == 0.0 {
        video_src_bytes = (size - audio_src_bytes - subs_src_bytes - att_src_bytes).max(size * 0.5);
    }
    let mut other_bytes = (size - video_src_bytes - audio_src_bytes - subs_src_bytes - att_src_bytes).max(0.0);
    other_bytes = other_bytes.min(size * 0.02);
    let subs_bytes: f64 = sel.subs.iter().map(|i| int0(subl[*i].get("bytes")) as f64).sum();
    let att_bytes: f64 = sel.attach.iter().map(|i| int0(attl[*i].get("bytes")) as f64).sum();
    let mut quality: Option<f64> = None;
    let mut fps_full: Option<f64> = None;
    let video_bytes;
    let enc_seconds;
    let sfps = f64v(src.get("fps"));
    if sv == "keep" {
        video_bytes = video_src_bytes;
        enc_seconds = 0.0;
    } else {
        let n = SAMPLE_COUNT;
        let seg = SAMPLE_SECONDS.min((dur / (n as f64 * 3.0)).max(1.0));
        let positions: Vec<f64> = [0.15, 0.38, 0.6, 0.82].iter().take(n).map(|p| dur * p).collect();
        let (mut bps, mut fpsv, mut vmafs) = (vec![], vec![], vec![]);
        for (i, pos) in positions.iter().enumerate() {
            let out = tmp.join(format!("s{}.mkv", i));
            let frames = py_round(seg * sfps).max(1);
            let cmd = video_chunk_cmd(f, &src, st, *pos, frames, &out, "full");
            let t0 = Instant::now();
            let r = run(&cmd[0], &cmd[1..], 1800);
            let el = t0.elapsed().as_secs_f64().max(0.05);
            match r {
                Some((0, _, _)) if out.exists() => {}
                other => {
                    let err = other.map(|x| x.2).unwrap_or_default();
                    let e = err.trim();
                    return Err(e.lines().last().map(|l| l.chars().take(300).collect()).filter(|_| !e.is_empty()).unwrap_or_else(|| "sample encode failed".into()));
                }
            }
            let osz = std::fs::metadata(&out).map(|m| m.len() as f64).unwrap_or(0.0);
            bps.push(osz / (frames as f64 / sfps));
            fpsv.push(frames as f64 / el);
            if truthy(c.get("vmaf")) {
                if let Some(v) = vmaf(&out, f, *pos, frames, &src, st) {
                    vmafs.push(v);
                }
            }
            if let Some(e) = est().get_mut(key) {
                e["progress"] = json!((10.0 + 75.0 * (i + 1) as f64 / n as f64) as i64);
            }
        }
        video_bytes = bps.iter().sum::<f64>() / bps.len() as f64 * dur;
        let ff_ = fpsv.iter().sum::<f64>() / fpsv.len() as f64;
        fps_full = Some(ff_);
        enc_seconds = (dur * sfps) / ff_.max(0.01);
        quality = if vmafs.is_empty() { None } else { Some(round_n(vmafs.iter().sum::<f64>() / vmafs.len() as f64, 1)) };
    }
    // --- audio
    let plan = &sel.audio;
    let audio_n = src_audio.len().max(1) as f64;
    let src_track_bytes = |t: usize| -> f64 {
        let a = &src_audio[t];
        let mut b = int0(a.get("bytes")) as f64;
        if b == 0.0 {
            b = int0(a.get("bitrate")) as f64 / 8.0 * dur;
        }
        if b == 0.0 && t < mi_audio.len() {
            b = int0(mi_audio[t].get("estBytes")) as f64;
        }
        if b != 0.0 {
            b
        } else {
            audio_src_bytes / audio_n
        }
    };
    let mut a_bytes = 0.0;
    for (t, act) in plan {
        if act == "keep" {
            a_bytes += src_track_bytes(*t);
        } else {
            let ch = int0(src_audio[*t].get("channels"));
            let kb = match sa.as_str() {
                "opus71" => {
                    if ch >= 8 {
                        768.0
                    } else if ch >= 6 {
                        512.0
                    } else {
                        192.0
                    }
                }
                "eac351" => {
                    if ch >= 6 {
                        640.0
                    } else {
                        256.0
                    }
                }
                _ => 256.0,
            };
            a_bytes += kb * 1000.0 / 8.0 * dur;
        }
    }
    let primary = int0(src.get("primary")).max(0) as usize;
    let pm: HashMap<usize, String> = plan.iter().cloned().collect();
    let koa = truthy(st.get("keepOriginalAudio"));
    if koa && pm.get(&primary).map(|x| x.as_str()) == Some("convert") {
        a_bytes += src_track_bytes(primary);
    }
    let new_size = (video_bytes + a_bytes + subs_bytes + att_bytes + other_bytes) as i64;
    let a_src_total: f64 = (0..src_audio.len()).map(src_track_bytes).sum();
    let dropped_audio: Vec<Value> = (0..src_audio.len())
        .filter(|t| !pm.contains_key(t))
        .map(|t| {
            let l = py_str_or(src_audio[t].get("lang"));
            json!({"label": format!("{} {}", lang_name(&l), alabel(&src_audio[t])), "lang": norm_lang(&l), "bytes": src_track_bytes(t) as i64})
        })
        .collect();
    let split = json!({
        "video": {"before": video_src_bytes as i64, "after": video_bytes as i64, "saved": (video_src_bytes - video_bytes).max(0.0) as i64},
        "audio": {"before": a_src_total as i64, "after": a_bytes as i64, "saved": (a_src_total - a_bytes).max(0.0) as i64, "dropped": dropped_audio},
        "subs": {"before": subs_src_bytes as i64, "after": subs_bytes as i64, "saved": (subs_src_bytes - subs_bytes).max(0.0) as i64,
                 "dropped": subl.len() - sel.subs.len(), "kept": sel.subs.len()},
        "fonts": {"before": att_src_bytes as i64, "after": att_bytes as i64, "saved": (att_src_bytes - att_bytes).max(0.0) as i64,
                  "dropped": attl.len() - sel.attach.len()},
    });
    let conv = plan.iter().any(|(_, a)| a == "convert") || koa;
    let overhead = (if conv { dur / 40.0 } else { 0.0 }) + size.max(new_size as f64) / 3e8 + 20.0;
    let mut tbm = Map::new();
    for m in MODES {
        tbm.insert(m.into(), json!(py_round(enc_seconds / mode_factor(m) + overhead)));
    }
    let remote = is_remote(f);
    let up_mbps = {
        let c = cfg();
        let v = f64v(c.get("upload_mbps"));
        if truthy(c.get("upload_mbps")) && v != 0.0 {
            v
        } else {
            40.0
        }
    };
    let saving = (size - new_size as f64).max(0.0);
    let (w, h) = (int0(src.get("width")), int0(src.get("height")));
    let hdr = s(&src, "hdr");
    let hdr_name = |x: &str| -> Value {
        match x {
            "dv" => json!("Dolby Vision"),
            "hdr10" => json!("HDR10"),
            "hlg" => json!("HLG"),
            _ => Value::Null,
        }
    };
    let target_hdr = if st.get("hdr").and_then(|x| x.as_str()) == Some("sdr") {
        Value::Null
    } else {
        match hdr {
            "dv" => json!(if sv == "keep" { "Dolby Vision" } else { "HDR10" }),
            other => hdr_name(other),
        }
    };
    let fb = free_bytes(None);
    let need = (new_size as f64 * 2.1 + 1e9) as i64;
    let tdims = target_dims(&src, &sv);
    let res = json!({
        "id": vid, "file": fname(f), "size": size as i64, "newSize": new_size, "saving": saving as i64,
        "savingPct": if size != 0.0 { round_n(100.0 * saving / size, 1) } else { 0.0 }, "duration": f64v(src.get("duration")),
        "videoBytes": video_bytes as i64, "audioBytes": a_bytes as i64, "otherBytes": other_bytes as i64,
        "timeByMode": tbm, "uploadSeconds": if remote { json!((new_size as f64 * 8.0 / (up_mbps * 1e6)) as i64) } else { Value::Null },
        "fps": {"full": fps_full.map(|x| round_n(x, 2))}, "quality": quality,
        "qualityLabel": qlabel(quality), "notes": notes_for(&src, st, &c),
        "freeDiskNeeded": need, "freeDiskAvailable": fb,
        "source": {"videoLabel": format!("{} {}", video_label(w, h), py_str_or(src.get("vcodec")).to_uppercase()),
                   "hdr": hdr_name(hdr),
                   "audioLabel": if src_audio.is_empty() { Value::Null } else { json!(alabel(&src_audio[primary.min(src_audio.len() - 1)])) },
                   "sizeLabel": gb(size)},
        "target": {"videoLabel": if sv == "keep" { "Original video".to_string() } else { format!("{} HEVC 10-bit", video_label(tdims.0, tdims.1)) },
                   "hdr": target_hdr,
                   "audioLabel": if conv || sa != "keep" { audio_opt(&sa).map(|a| a.1).unwrap_or("") } else { "Original audio (kept tracks)" }},
        "split": split, "tracks": sel.info, "lossless": sv == "keep" && !conv,
        "settings": Value::Object(st.clone()), "preset": preset, "remote": remote,
        "sampled": if sv != "keep" { SAMPLE_COUNT } else { 0 }, "estimatedAt": now() as i64, "cached": false,
        "enoughDisk": fb >= need
    });
    Ok(res)
}

// ---------------------------------------------------------------- queue API
fn public(j: &Value) -> Value {
    let mut out = Map::new();
    if let Some(o) = j.as_object() {
        for (k, v) in o {
            if !k.starts_with('_') && k != "chunks" && k != "src" {
                out.insert(k.clone(), v.clone());
            }
        }
    }
    Value::Object(out)
}

fn queue_state_g(g: &Q) -> Value {
    let active: Vec<Value> = g.jobs.iter().filter(|j| STATES_ACTIVE.contains(&s(j, "state"))).map(public).collect();
    let done: Vec<Value> = g.jobs.iter().filter(|j| STATES_DONE.contains(&s(j, "state"))).map(public).collect();
    let hist: Vec<Value> = done[done.len().saturating_sub(50)..].iter().rev().cloned().collect();
    let running = active.iter().find(|j| ["running", "verifying", "uploading", "replacing"].contains(&s(j, "state"))).cloned().unwrap_or(Value::Null);
    json!({"mode": g.mode, "paused": g.paused, "running": running, "jobs": active, "history": hist})
}

pub fn queue_state() -> Value {
    let mut g = q();
    load(&mut g);
    queue_state_g(&g)
}

fn add_jobs_ex(ids: &[String], preset: Option<&Value>, settings: Option<&Value>, mode: Option<&Value>) -> Result<Value, String> {
    let (preset, st) = resolve_settings(preset, settings)?;
    let c = caps(false);
    if !truthy(c.get("available")) {
        return Err(c.get("reason").and_then(|x| x.as_str()).filter(|x| !x.is_empty()).unwrap_or("Encoding isn't available").to_string());
    }
    let mut srcs: Vec<(String, Value)> = vec![];
    let mut skipped = vec![];
    for vid in ids {
        let f = lib_path(vid)?;
        if !inside_lib(&f) || !f.is_file() {
            return Err(format!("Unknown video: {}", vid));
        }
        let src = source_info(vid, &f).map_err(|e| format!("Couldn't read {}: {}", fname(&f), e.chars().take(120).collect::<String>()))?;
        let sel = select_tracks(&src, &st);
        if !has_changes(&src, &st, &sel) {
            skipped.push(json!({"video": vid, "file": fname(&f), "reason": "nothing to change"}));
            continue;
        }
        if let Some(e) = srcs.iter_mut().find(|(v, _)| v == vid) {
            e.1 = src;
        } else {
            srcs.push((vid.clone(), src));
        }
    }
    if srcs.is_empty() {
        return Err(if ids.len() == 1 { "Those settings wouldn't change anything".into() } else { "Those settings wouldn't change any of these files".into() });
    }
    let mut out = vec![];
    {
        let mut g = q();
        load(&mut g);
        if let Some(m) = mode.and_then(|x| x.as_str()).filter(|m| MODES.contains(m)) {
            g.mode = m.to_string();
        }
        for (vid, src) in srcs {
            let f = lib_path(&vid)?;
            if let Some(dup) = g.jobs.iter().find(|j| s(j, "video") == vid && STATES_ACTIVE.contains(&s(j, "state"))) {
                out.push(public(dup));
                continue;
            }
            let est_size = std::fs::read_to_string(est_cache_file(&est_key(&f, &st))).ok().and_then(|t| serde_json::from_str::<Value>(&t).ok()).and_then(|v| v.get("newSize").cloned()).unwrap_or(Value::Null);
            let t = title_of(&vid);
            let title = if t.is_empty() { stem(&f) } else { t };
            let id = crate::util::token_hex(6);
            let j = json!({"id": id, "video": vid, "title": title, "file": fname(&f), "preset": preset,
                 "settings": Value::Object(st.clone()), "state": "queued", "reason": null, "error": null, "progress": 0, "phase": null,
                 "chunk": {"done": 0, "total": 0}, "fps": null, "eta": null, "mode": g.mode,
                 "sizes": {"original": std::fs::metadata(&f).map(|m| m.len()).unwrap_or(0), "estimated": est_size, "final": null}, "saved": null,
                 "addedAt": now() as i64, "startedAt": null, "finishedAt": null, "newVideo": null,
                 "remote": is_remote(&f), "chunks": [], "src": src});
            let mut sk = String::new();
            py_dumps(&Value::Object(st.clone()), &mut sk);
            log(&id, &format!("queued {} preset={} settings={}", vid, preset, sk));
            out.push(public(&j));
            g.jobs.push(j);
        }
        save(&g);
    }
    wake();
    start_worker();
    Ok(json!({"jobs": out, "skipped": skipped}))
}

fn tracks_for(vid: Option<&Value>, preset: Option<&Value>, settings: Option<&Value>) -> Result<Value, String> {
    let (_, st) = resolve_settings(preset, settings)?;
    let vid = py_str_or(vid);
    let f = lib_path(&vid)?;
    if !inside_lib(&f) || !f.is_file() {
        return Err("Unknown video".into());
    }
    let src = source_info(&vid, &f)?;
    let sel = select_tracks(&src, &st);
    let changes = has_changes(&src, &st, &sel);
    let mut inf = sel.info;
    inf["id"] = json!(vid);
    inf["file"] = json!(fname(&f));
    inf["size"] = src["size"].clone();
    inf["duration"] = src["duration"].clone();
    inf["changes"] = json!(changes);
    inf["defaults"] = track_defaults();
    let mut sm = Map::new();
    for k in ["audioRule", "audioLangs", "subRule", "subLangs", "keepCommentary", "keepForced"] {
        sm.insert(k.into(), st.get(k).cloned().unwrap_or(Value::Null));
    }
    inf["settings"] = Value::Object(sm);
    Ok(inf)
}

fn control(action: &str, job_id: Option<&Value>, to: Option<&Value>, mode: Option<&Value>) -> Result<Value, String> {
    {
        let mut g = q();
        load(&mut g);
        let jid = job_id.and_then(|x| x.as_str()).filter(|_| truthy(job_id)).map(|x| x.to_string());
        let idx = jid.as_ref().and_then(|id| g.jobs.iter().position(|x| s(x, "id") == id));
        if ["pause", "resume", "cancel", "remove", "move"].contains(&action) && idx.is_none() {
            return Err("Unknown job".into());
        }
        let running_job = proc_job();
        match action {
            "pause" => {
                let j = &mut g.jobs[idx.unwrap_or(0)];
                let stt = s(j, "state").to_string();
                if STATES_ACTIVE.contains(&stt.as_str()) && stt != "paused" {
                    if running_job.as_deref() == Some(s(j, "id")) || stt != "queued" {
                        j["_stop"] = json!("pause");
                    }
                    j["state"] = json!("paused");
                    j["reason"] = json!("Paused");
                }
            }
            "resume" => {
                let j = &mut g.jobs[idx.unwrap_or(0)];
                if s(j, "state") == "paused" {
                    j["state"] = json!("queued");
                    j["reason"] = Value::Null;
                    j["_stop"] = Value::Null;
                }
            }
            "cancel" => {
                let j = &mut g.jobs[idx.unwrap_or(0)];
                let stt = s(j, "state").to_string();
                let id = s(j, "id").to_string();
                if STATES_ACTIVE.contains(&stt.as_str()) {
                    if running_job.as_deref() == Some(id.as_str()) || stt == "running" || stt == "verifying" {
                        j["_stop"] = json!("cancel");
                    }
                    if stt == "uploading" || stt == "replacing" {
                        return Err("It's already swapping the files — let it finish".into());
                    }
                    j["state"] = json!("cancelled");
                    j["reason"] = Value::Null;
                    j["finishedAt"] = json!(now() as i64);
                    if running_job.as_deref() != Some(id.as_str()) {
                        let _ = std::fs::remove_dir_all(work_root().join(&id));
                    }
                }
            }
            "remove" => {
                let i = idx.unwrap_or(0);
                if !STATES_DONE.contains(&s(&g.jobs[i], "state")) {
                    return Err("Only finished jobs can be removed".into());
                }
                g.jobs.remove(i);
            }
            "move" => {
                let i = idx.unwrap_or(0);
                let jid = s(&g.jobs[i], "id").to_string();
                let waiting: Vec<String> = g.jobs.iter().filter(|x| ["queued", "paused"].contains(&s(x, "state")) && s(x, "id") != jid).map(|x| s(x, "id").to_string()).collect();
                let pos = if truthy(to) { py_int(to).ok_or("Bad position")? } else { 0 };
                let pos = pos.clamp(0, waiting.len() as i64) as usize;
                let j = g.jobs.remove(i);
                if pos < waiting.len() {
                    let at = g.jobs.iter().position(|x| s(x, "id") == waiting[pos]).unwrap_or(g.jobs.len());
                    g.jobs.insert(at, j);
                } else {
                    g.jobs.push(j);
                }
            }
            "mode" => {
                let m = mode.and_then(|x| x.as_str()).filter(|m| MODES.contains(m)).ok_or("Unknown mode")?.to_string();
                g.mode = m.clone();
                for x in g.jobs.iter_mut() {
                    if STATES_ACTIVE.contains(&s(x, "state")) {
                        x["mode"] = json!(m);
                    }
                }
                apply_mode_to_running(&m);
            }
            "pauseAll" => g.paused = true,
            "resumeAll" => g.paused = false,
            _ => return Err("Unknown action".into()),
        }
        save(&g);
    }
    wake();
    Ok(queue_state())
}

// ---------------------------------------------------------------- the worker
fn start_worker() {
    if crate::util::readonly() || APP.get().is_none() {
        return;
    }
    if WORKER.set(()).is_err() {
        return;
    }
    let _ = std::thread::Builder::new().name("nimbus-encode".into()).spawn(worker_loop);
}

fn next_job() -> Option<String> {
    let mut g = q();
    load(&mut g);
    if g.paused {
        return None;
    }
    let t = now();
    let i = g.jobs.iter().position(|j| s(j, "state") == "queued" && !(truthy(j.get("retryAt")) && f64v(j.get("retryAt")) > t))?;
    let j = &mut g.jobs[i];
    j["state"] = json!("running");
    j["reason"] = Value::Null;
    j["_stop"] = Value::Null;
    if !truthy(j.get("startedAt")) {
        j["startedAt"] = json!(now() as i64);
    }
    let id = s(j, "id").to_string();
    save(&g);
    Some(id)
}

/// update a job's fields (and save, like _set in encode.py)
fn jset(id: &str, kv: &[(&str, Value)], persist: bool) {
    let mut g = q();
    if let Some(j) = g.jobs.iter_mut().find(|j| s(j, "id") == id) {
        for (k, v) in kv {
            j[*k] = v.clone();
        }
    }
    if persist {
        save(&g);
    }
}

fn jget(id: &str) -> Option<Value> {
    q().jobs.iter().find(|j| s(j, "id") == id).cloned()
}

fn worker_loop() {
    loop {
        let Some(id) = next_job() else {
            wait_wake(15);
            continue;
        };
        let r = process(&id);
        let mut g = q();
        let Some(j) = g.jobs.iter_mut().find(|j| s(j, "id") == id) else { continue };
        match r {
            Ok(()) => continue,
            Err(Fail::Stop(k)) => {
                if k == "cancel" {
                    let _ = std::fs::remove_dir_all(work_root().join(&id));
                    log(&id, "cancelled");
                } else if k == "pause" {
                    log(&id, "paused");
                }
                j["_stop"] = Value::Null;
                j["fps"] = Value::Null;
                j["eta"] = Value::Null;
            }
            Err(Fail::Drive(e)) => {
                let retries = int0(j.get("retries")) + 1;
                let wait = 1800i64.min(60 * (1i64 << (retries - 1).min(5)));
                j["retries"] = json!(retries);
                j["state"] = json!("queued");
                j["retryAt"] = json!(now() + wait as f64);
                j["reason"] = json!(format!("Drive disconnected — retrying in {} min", (wait / 60).max(1)));
                j["fps"] = Value::Null;
                j["eta"] = Value::Null;
                log(&id, &format!("drive problem: {}; retry in {}s", e, wait));
            }
            Err(Fail::Other(e)) => {
                j["state"] = json!("failed");
                j["error"] = json!(e.chars().take(400).collect::<String>());
                j["finishedAt"] = json!(now() as i64);
                j["fps"] = Value::Null;
                j["eta"] = Value::Null;
                log(&id, &format!("FAILED: {}", e));
            }
        }
        save(&g);
    }
}

/// Python's OSError text: "[Errno 2] No such file or directory: '/x'"
fn py_oserr(e: &std::io::Error, p: &Path) -> String {
    let desc = e.to_string();
    let desc = match desc.rfind(" (os error ") {
        Some(i) => desc[..i].to_string(),
        None => desc,
    };
    match e.raw_os_error() {
        Some(n) => format!("[Errno {}] {}: '{}'", n, desc, p.to_string_lossy()),
        None => desc,
    }
}

fn check_source(remote: bool, f: &Path) -> Result<(), Fail> {
    let r = std::fs::File::open(f).and_then(|mut fh| {
        let mut b = [0u8; 4096];
        fh.read(&mut b).map(|_| ())
    });
    match r {
        Ok(()) => Ok(()),
        Err(e) => {
            if remote {
                Err(Fail::Drive(py_oserr(&e, f)))
            } else {
                Err(Fail::Other(format!("Can't read the original file any more: {}", py_oserr(&e, f))))
            }
        }
    }
}

fn st_of(job: &Value) -> Map<String, Value> {
    job.get("settings").and_then(|x| x.as_object()).cloned().unwrap_or_default()
}

fn process(id: &str) -> Result<(), Fail> {
    let job = jget(id).ok_or_else(|| Fail::Other("Unknown job".into()))?;
    let video = s(&job, "video").to_string();
    let remote = truthy(job.get("remote"));
    let f = lib_path(&video)?;
    check_source(remote, &f)?;
    let st = st_of(&job);
    let src = match job.get("src").filter(|x| truthy(Some(*x))) {
        Some(x) => x.clone(),
        None => {
            let x = source_info(&video, &f)?;
            jset(id, &[("src", x.clone())], true);
            x
        }
    };
    let wd = work_root().join(id);
    let _ = std::fs::create_dir_all(&wd);
    let src_size = int0(src.get("size")) as f64;
    let est_sz = job.get("sizes").and_then(|x| x.get("estimated"));
    let need = ((if truthy(est_sz) { f64v(est_sz) } else { src_size * 0.5 }) * 2.1) as i64;
    if (free_bytes(Some(&wd)) as f64) < (need as f64).min(src_size * 2.0) && !truthy(job.get("chunks")) {
        jset(id, &[("state", json!("paused")), ("reason", json!(format!("Not enough free disk (need about {})", gb(need as f64))))], true);
        return Ok(());
    }
    let dur = f64v(src.get("duration"));
    let fps = f64v(src.get("fps"));
    let total_frames: i64 = if dur != 0.0 { py_round(dur * fps) } else { 0 };
    let sv = st.get("video").and_then(|x| x.as_str()).unwrap_or("keep").to_string();
    let sa = st.get("audio").and_then(|x| x.as_str()).unwrap_or("keep").to_string();
    // ---- 1) video chunks
    let mut chunk_list: Vec<PathBuf> = vec![];
    if sv != "keep" {
        let per = py_round(chunk_seconds() * fps).max(1);
        let n = if total_frames != 0 { ((total_frames as f64 / per as f64).ceil() as i64).max(1) } else { 1 };
        let done: HashSet<i64> = job.get("chunks").and_then(|x| x.as_array()).map(|a| a.iter().filter_map(|x| x.as_i64()).collect()).unwrap_or_default();
        jset(id, &[("phase", json!("video")), ("chunk", json!({"done": done.len(), "total": n}))], true);
        for i in 0..n {
            let out = wd.join(format!("chunk_{:04}.mkv", i));
            chunk_list.push(out.clone());
            if done.contains(&i) && out.exists() {
                continue;
            }
            let part = wd.join(format!("chunk_{:04}.part.mkv", i));
            let start = (i * per) as f64 / fps;
            let frames = if i < n - 1 { per } else { 0 };
            check_source(remote, &f)?;
            let base_done = (i * per) as f64;
            let factor = if sa != "keep" { 0.9 } else { 0.95 };
            let idc = id.to_string();
            let mut prog = move |t: Option<f64>, fps_now: Option<f64>| {
                let Some(t) = t else { return };
                let done_frames = base_done + t * fps;
                let pct = (100.0 * done_frames / (total_frames.max(1) as f64)).min(99.0) * factor;
                let remaining = fps_now.map(|spd| (total_frames as f64 - done_frames) / spd);
                jset(&idc, &[("progress", num(round_n(pct, 1))), ("fps", fps_now.map(|x| num(round_n(x, 2))).unwrap_or(Value::Null)),
                             ("eta", remaining.map(|r| json!((r + 60.0) as i64)).unwrap_or(Value::Null))], false);
            };
            let mode = q().mode.clone();
            let pd: &mut dyn FnMut(Option<f64>, Option<f64>) = &mut prog;
            match run_job(id, video_chunk_cmd(&f, &src, &st, start, frames, &part, &mode), Some(pd), None) {
                Ok(_) => {}
                Err(Fail::Other(e)) => {
                    if remote && !f.exists() {
                        return Err(Fail::Drive("source vanished".into()));
                    }
                    return Err(Fail::Other(e));
                }
                Err(e) => return Err(e),
            }
            std::fs::rename(&part, &out).map_err(|e| Fail::Other(py_oserr(&e, &part)))?;
            {
                let mut g = q();
                if let Some(j) = g.jobs.iter_mut().find(|j| s(j, "id") == id) {
                    if !j.get("chunks").map(|x| x.is_array()).unwrap_or(false) {
                        j["chunks"] = json!([]);
                    }
                    if let Some(a) = j["chunks"].as_array_mut() {
                        a.push(json!(i));
                    }
                    let cnt = j["chunks"].as_array().map(|a| a.len()).unwrap_or(0);
                    j["chunk"] = json!({"done": cnt, "total": n});
                }
                save(&g);
            }
            log(id, &format!("chunk {}/{} done", i + 1, n));
        }
    }
    // ---- 2) audio (one pass)
    let audio_out = wd.join("audio.mka");
    let sel = select_tracks(&src, &st);
    let koa = truthy(st.get("keepOriginalAudio"));
    let needs_audio_pass = sel.audio.iter().any(|(_, a)| a == "convert") || koa;
    if needs_audio_pass && !audio_out.exists() && !sel.audio.is_empty() {
        jset(id, &[("phase", json!("audio"))], true);
        let part = wd.join("audio.part.mka");
        check_source(remote, &f)?;
        let (base, span) = if sv != "keep" { (90.0, 5.0) } else { (0.0, 90.0) };
        let idc = id.to_string();
        let mut aprog = move |t: Option<f64>, _f: Option<f64>| {
            if let Some(t) = t {
                if dur != 0.0 {
                    jset(&idc, &[("progress", num(round_n(base + span * (t / dur).min(1.0), 1)))], false);
                }
            }
        };
        let ad: &mut dyn FnMut(Option<f64>, Option<f64>) = &mut aprog;
        run_job(id, audio_cmd(&f, &src, &st, &part), Some(ad), None)?;
        std::fs::rename(&part, &audio_out).map_err(|e| Fail::Other(py_oserr(&e, &part)))?;
    }
    // ---- 3) mux
    jset(id, &[("phase", json!("mux"))], true);
    let final_tmp = wd.join("final.part.mkv");
    let final_ = wd.join("final.mkv");
    let subs = arr(&src, "subList");
    let atts = arr(&src, "attachments");
    let audio = arr(&src, "audio");
    if !final_.exists() {
        let mut cmd = vec![ffs()];
        cmd.extend(strs(&["-hide_banner", "-nostdin", "-y", "-loglevel", "error"]));
        if sv != "keep" {
            let lst = wd.join("chunks.txt");
            let body: String = chunk_list.iter().map(|p| format!("file '{}'\n", fname(p))).collect();
            std::fs::write(&lst, body).map_err(|e| Fail::Other(e.to_string()))?;
            cmd.extend(["-f".to_string(), "concat".into(), "-safe".into(), "0".into(), "-i".into(), lst.to_string_lossy().into_owned()]);
        } else {
            cmd.extend(["-i".to_string(), f.to_string_lossy().into_owned()]);
        }
        let has_audio = audio_out.exists();
        if has_audio {
            cmd.extend(["-i".to_string(), audio_out.to_string_lossy().into_owned()]);
        }
        cmd.extend(["-i".to_string(), f.to_string_lossy().into_owned()]);
        let src_idx = if has_audio { 2 } else { 1 };
        cmd.extend(strs(&["-map", "0:v:0"]));
        if has_audio {
            cmd.extend(strs(&["-map", "1:a"]));
        } else {
            for (t, _) in &sel.audio {
                cmd.extend(["-map".to_string(), format!("{}:{}", src_idx, int0(audio[*t].get("abs")))]);
            }
        }
        for i in &sel.subs {
            cmd.extend(["-map".to_string(), format!("{}:{}", src_idx, int0(subs[*i].get("abs")))]);
        }
        for i in &sel.attach {
            cmd.extend(["-map".to_string(), format!("{}:{}", src_idx, int0(atts[*i].get("abs")))]);
        }
        cmd.extend(["-map_chapters".to_string(), src_idx.to_string(), "-map_metadata".into(), src_idx.to_string(), "-c".into(), "copy".into()]);
        for (o, i) in sel.subs.iter().enumerate() {
            let x = &subs[*i];
            let mut flags: Vec<&str> = ["default", "forced", "hearing_impaired", "comment"].into_iter().filter(|k| disp_flag(x, k)).collect();
            if !flags.contains(&"forced") && is_forced(x) {
                flags.push("forced");
            }
            cmd.extend([format!("-disposition:s:{}", o), if flags.is_empty() { "0".into() } else { flags.join("+") }]);
        }
        if !has_audio {
            for (o, (t, _)) in sel.audio.iter().enumerate() {
                cmd.extend(disposition_args(&src, *t, o));
            }
        }
        cmd.extend(["-f".to_string(), "matroska".into(), final_tmp.to_string_lossy().into_owned()]);
        check_source(remote, &f)?;
        run_job(id, cmd, None, None)?;
        std::fs::rename(&final_tmp, &final_).map_err(|e| Fail::Other(py_oserr(&e, &final_tmp)))?;
    }
    // ---- 4) verify
    jset(id, &[("state", json!("verifying")), ("phase", json!("verify")), ("progress", json!(97))], true);
    let primary = int0(src.get("primary")).max(0) as usize;
    let pm: HashMap<usize, String> = sel.audio.iter().cloned().collect();
    let expect_audio = sel.audio.len() + if koa && pm.get(&primary).map(|x| x.as_str()) == Some("convert") { 1 } else { 0 };
    verify(id, &final_, &src, expect_audio, &sel)?;
    // ---- 5) replace
    let new_size = std::fs::metadata(&final_).map(|m| m.len() as i64).unwrap_or(0);
    if new_size as f64 >= src_size && sv != "keep" {
        log(id, &format!("new file isn't smaller ({} >= {}) - keeping the original", new_size, src_size as i64));
    }
    let new_vid = replace(id, remote, &video, &f, &final_)?;
    {
        let mut g = q();
        if let Some(j) = g.jobs.iter_mut().find(|j| s(j, "id") == id) {
            for (k, v) in [("state", json!("done")), ("phase", Value::Null), ("progress", json!(100)), ("fps", Value::Null), ("eta", Value::Null),
                           ("finishedAt", json!(now() as i64)), ("newVideo", json!(new_vid)), ("reason", Value::Null)] {
                j[k] = v;
            }
            if !j.get("sizes").map(|x| x.is_object()).unwrap_or(false) {
                j["sizes"] = json!({});
            }
            j["sizes"]["final"] = json!(new_size);
            j["saved"] = json!((src_size as i64 - new_size).max(0));
        }
        save(&g);
    }
    let _ = std::fs::remove_dir_all(&wd);
    log(id, &format!("done: {} -> {} ({} -> {})", video, new_vid, gb(src_size), gb(new_size as f64)));
    Ok(())
}

fn verify(id: &str, out: &Path, src: &Value, expect_audio: usize, sel: &Sel) -> Result<(), Fail> {
    let d = probe_raw(out)?;
    let streams = arr(&d, "streams");
    let nv = streams.iter().filter(|x| s(x, "codec_type") == "video" && !truthy(x.get("disposition").and_then(|d| d.get("attached_pic")))).count();
    let na = streams.iter().filter(|x| s(x, "codec_type") == "audio").count();
    let ns = streams.iter().filter(|x| s(x, "codec_type") == "subtitle").count();
    let fmt = d.get("format").cloned().unwrap_or_else(|| json!({}));
    let dur = if truthy(fmt.get("duration")) { f64v(fmt.get("duration")) } else { 0.0 };
    let mut problems: Vec<String> = vec![];
    if nv != 1 {
        problems.push(format!("expected 1 video stream, found {}", nv));
    }
    if na != expect_audio {
        problems.push(format!("expected {} audio tracks, found {}", expect_audio, na));
    }
    if ns != sel.subs.len() {
        problems.push(format!("expected {} subtitle tracks, found {}", sel.subs.len(), ns));
    }
    let nt = streams.iter().filter(|x| s(x, "codec_type") == "attachment").count();
    if nt != sel.attach.len() {
        problems.push(format!("expected {} attachments, found {}", sel.attach.len(), nt));
    }
    let subl = arr(src, "subList");
    let kept_forced = sel.subs.iter().filter(|i| is_forced(&subl[**i])).count();
    let out_forced = streams.iter().filter(|x| s(x, "codec_type") == "subtitle" && truthy(x.get("disposition").and_then(|d| d.get("forced")))).count();
    if out_forced < kept_forced {
        problems.push("forced subtitle flag lost".into());
    }
    let sd = f64v(src.get("duration"));
    if sd != 0.0 && (dur - sd).abs() > 0.5 {
        problems.push(format!("length differs: {:.2}s vs {:.2}s", dur, sd));
    }
    let skip = Regex::new(r"monoton|Non-monotonous DTS|changing to \d+\. This may result").ok();
    for start in [true, false] {
        let mut args = strs(&["-hide_banner", "-nostdin", "-v", "error"]);
        if !start {
            args.extend(strs(&["-sseof", "-10"]));
        }
        args.extend(["-i".to_string(), out.to_string_lossy().into_owned()]);
        if start {
            args.extend(strs(&["-t", "10"]));
        }
        args.extend(strs(&["-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"]));
        let (rc, _, err) = run(&ffs(), &args, 600).unwrap_or((-1, String::new(), String::new()));
        let errt = err.trim();
        let errs: Vec<&str> = errt.lines().filter(|l| !l.trim().is_empty() && !skip.as_ref().map(|r| r.is_match(l)).unwrap_or(false)).collect();
        if rc != 0 || !errs.is_empty() {
            let last = errs.last().copied().or_else(|| errt.lines().last()).unwrap_or("?");
            problems.push(format!("decode errors near the {}: {}", if start { "start" } else { "end" }, last.chars().take(160).collect::<String>()));
        }
    }
    if !problems.is_empty() {
        log(id, &format!("verify failed: {}", problems.join("; ")));
        return Err(Fail::Other(format!("Check failed — the original was left untouched ({})", problems.join("; "))));
    }
    log(id, &format!("verified: {} video, {} audio, {} subs, {:.2}s", nv, na, ns, dur));
    Ok(())
}

// ---------------------------------------------------------------- replacing the original
fn trash_dir() -> PathBuf {
    match std::env::var_os("NIMBUS_TRASH_DIR").filter(|v| !v.is_empty()) {
        Some(t) => PathBuf::from(t),
        None => PathBuf::from(std::env::var_os("HOME").unwrap_or_default()).join(".Trash"),
    }
}

fn unique(p: &Path) -> PathBuf {
    if !p.exists() {
        return p.to_path_buf();
    }
    let mut i = 2;
    loop {
        let c = p.with_file_name(format!("{} {}{}", stem(p), i, suffix(p)));
        if !c.exists() {
            return c;
        }
        i += 1;
    }
}

fn expand_user(p: &str) -> PathBuf {
    if p == "~" {
        return PathBuf::from(std::env::var_os("HOME").unwrap_or_default());
    }
    if let Some(rest) = p.strip_prefix("~/") {
        return PathBuf::from(std::env::var_os("HOME").unwrap_or_default()).join(rest);
    }
    PathBuf::from(p)
}

/// Map a file under the rclone mount to 'gdrive:path' (config drive_mount / drive_remote).
/// The Google Drive mount folder (as configured; nothing on disk is touched).
pub(crate) fn drive_mount_dir() -> PathBuf {
    let c = cfg();
    let env = |k: &str| std::env::var(k).ok().filter(|v| !v.is_empty());
    let mount_s = if truthy(c.get("drive_mount")) { py_str(c.get("drive_mount")) } else { env("NIMBUS_DRIVE_MOUNT").unwrap_or_else(|| "~/NimbusDrive".into()) };
    expand_user(&mount_s)
}

/// True when `f` is on the Google Drive mount and that mount isn't being served right now (rclone not running).
/// Touching a dead mount makes macOS show "The server's connection was interrupted", so callers check this first.
/// Checked without touching the mount; the answer is kept for 15 s.
pub(crate) fn drive_offline(f: &Path) -> bool {
    if !f.starts_with(drive_mount_dir()) {
        return false;
    }
    static UP: OnceLock<Mutex<(f64, bool)>> = OnceLock::new();
    let m = UP.get_or_init(|| Mutex::new((0.0, true)));
    let t = crate::util::now();
    {
        let g = m.lock().unwrap_or_else(|e| e.into_inner());
        if t - g.0 < 15.0 {
            return !g.1;
        }
    }
    let up = if cfg!(unix) {
        let mut cmd = Command::new("pgrep");
        cmd.args(["-f", "rclone (nfs)?mount"]);
        crate::media::run_cmd(cmd, Duration::from_secs(3)).map(|r| r.0).unwrap_or(true)
    } else {
        true
    };
    *m.lock().unwrap_or_else(|e| e.into_inner()) = (t, up);
    !up
}

pub(crate) fn drive_remote_path(f: &Path) -> Option<String> {
    let c = cfg();
    let env = |k: &str| std::env::var(k).ok().filter(|v| !v.is_empty());
    let mount_s = if truthy(c.get("drive_mount")) { py_str(c.get("drive_mount")) } else { env("NIMBUS_DRIVE_MOUNT").unwrap_or_else(|| "~/NimbusDrive".into()) };
    let mount = expand_user(&mount_s);
    let mut remote = if truthy(c.get("drive_remote")) { py_str(c.get("drive_remote")) } else { env("NIMBUS_DRIVE_REMOTE").unwrap_or_else(|| "gdrive:".into()) };
    if !remote.ends_with(':') && !remote.contains(':') {
        remote.push(':');
    }
    let relp = resolve_path(f).strip_prefix(resolve_path(&mount)).map(|p| p.to_path_buf()).ok().or_else(|| f.strip_prefix(&mount).map(|p| p.to_path_buf()).ok())?;
    let sep = if remote.ends_with(':') || remote.ends_with('/') { "" } else { "/" };
    let rel = relp.to_string_lossy().replace('\\', "/");
    Some(format!("{}{}{}", remote, sep, if rel.is_empty() { ".".to_string() } else { rel }))
}

fn same_dev(a: &Path, b_dir: &Path) -> bool {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        match (std::fs::metadata(a), std::fs::metadata(b_dir)) {
            (Ok(x), Ok(y)) => x.dev() == y.dev(),
            _ => false,
        }
    }
    #[cfg(not(unix))]
    {
        let _ = (a, b_dir);
        false
    }
}

/// shutil.move: rename, or copy + delete across disks
fn move_path(a: &Path, b: &Path) -> Result<(), String> {
    if std::fs::rename(a, b).is_ok() {
        return Ok(());
    }
    std::fs::copy(a, b).map_err(|e| py_oserr(&e, a))?;
    std::fs::remove_file(a).map_err(|e| py_oserr(&e, a))
}

fn replace(id: &str, remote: bool, video: &str, orig: &Path, new_file: &Path) -> Result<String, Fail> {
    jset(id, &[("state", json!("replacing")), ("phase", json!("replace")), ("progress", json!(98))], true);
    let mut dest = orig.with_extension("mkv");
    if remote && drive_remote_path(orig).is_some() {
        return replace_drive(id, video, orig, new_file, dest);
    }
    // local: original -> Trash, new file -> original's place (as .mkv)
    if dest != orig && dest.exists() {
        dest = unique(&dest.with_file_name(format!("{} (Nimbus).mkv", stem(&dest))));
    }
    let staged = orig.with_file_name(format!("{}.nimbus-new.mkv", stem(orig)));
    let size = std::fs::metadata(new_file).map(|m| m.len()).unwrap_or(0);
    let parent = orig.parent().map(|p| p.to_path_buf()).unwrap_or_default();
    if !same_dev(new_file, &parent) {
        std::fs::copy(new_file, &staged).map_err(|e| Fail::Other(py_oserr(&e, new_file)))?;
    } else {
        std::fs::rename(new_file, &staged).map_err(|e| Fail::Other(py_oserr(&e, new_file)))?;
    }
    if std::fs::metadata(&staged).map(|m| m.len()).unwrap_or(u64::MAX) != size {
        let _ = std::fs::remove_file(&staged);
        return Err(Fail::Other("Copying the new file into place failed — original untouched".into()));
    }
    let td = trash_dir();
    let _ = std::fs::create_dir_all(&td);
    let tgt = unique(&td.join(fname(orig)));
    move_path(orig, &tgt)?;
    log(id, &format!("original moved to Trash: {}", tgt.to_string_lossy()));
    std::fs::rename(&staged, &dest).map_err(|e| Fail::Other(py_oserr(&e, &staged)))?;
    Ok(finish_ids(id, video, &dest))
}

fn rclone(id: &str, args: &[String], timeout: u64) -> Result<String, Fail> {
    let mut cmd = vec!["rclone".to_string()];
    cmd.extend(args.iter().cloned());
    log(id, &format!("$ {}", cmd.join(" ")));
    match run("rclone", args, timeout) {
        Some((0, out, _)) => Ok(out),
        Some((_, _, err)) => {
            let e = err.trim();
            Err(Fail::Drive(if e.is_empty() { "rclone failed".into() } else { e.lines().last().unwrap_or("").chars().take(300).collect() }))
        }
        None => Err(Fail::Drive("rclone failed".into())),
    }
}

fn replace_drive(id: &str, video: &str, orig: &Path, new_file: &Path, mut dest: PathBuf) -> Result<String, Fail> {
    if !have_bin("rclone") {
        return Err(Fail::Other("rclone isn't installed — can't upload the new file to Google Drive".into()));
    }
    jset(id, &[("state", json!("uploading")), ("phase", json!("upload")), ("progress", json!(98))], true);
    let r_orig = drive_remote_path(orig).unwrap_or_default();
    let mut r_dest = drive_remote_path(&dest).unwrap_or_default();
    let r_tmp = drive_remote_path(&orig.with_file_name(format!("{}.nimbus-new.mkv", stem(orig)))).unwrap_or_default();
    let size = std::fs::metadata(new_file).map(|m| m.len() as i64).unwrap_or(0);
    rclone(id, &[
        "copyto".into(), new_file.to_string_lossy().into_owned(), r_tmp.clone(), "--checksum".into(), "--retries".into(), "5".into(), "--low-level-retries".into(), "20".into(),
    ], 6 * 3600)?;
    let info: Value = serde_json::from_str(&{
        let o = rclone(id, &["lsjson".into(), r_tmp.clone()], 300)?;
        if o.trim().is_empty() {
            "[]".to_string()
        } else {
            o
        }
    }).unwrap_or_else(|_| json!([]));
    let first = info.as_array().and_then(|a| a.first()).cloned();
    if first.map(|x| py_int(x.get("Size")).unwrap_or(-1) != size).unwrap_or(true) {
        return Err(Fail::Other("Upload check failed (size mismatch) — the original on Drive is untouched".into()));
    }
    jset(id, &[("state", json!("replacing")), ("phase", json!("replace"))], true);
    rclone(id, &["deletefile".into(), r_orig.clone(), "--drive-use-trash=true".into()], 600)?;
    log(id, &format!("original moved to Google Drive trash: {}", r_orig));
    if r_dest != r_orig {
        let ex = match rclone(id, &["lsjson".into(), r_dest.clone()], 300) {
            Ok(o) => serde_json::from_str::<Value>(if o.trim().is_empty() { "[]" } else { &o }).unwrap_or_else(|_| json!([])),
            Err(Fail::Drive(_)) => json!([]),
            Err(e) => return Err(e),
        };
        if truthy(Some(&ex)) {
            dest = dest.with_file_name(format!("{} (Nimbus).mkv", stem(&dest)));
            r_dest = drive_remote_path(&dest).unwrap_or_default();
        }
    }
    rclone(id, &["moveto".into(), r_tmp, r_dest], 600)?;
    Ok(finish_ids(id, video, &dest))
}

/// A file was replaced by a re-encode with a different name: move watch progress + manual markers (remap_video_id).
pub(crate) fn remap_video_id(old: &str, new: &str) {
    if old.is_empty() || new.is_empty() || old == new {
        return;
    }
    let data = data_dir();
    {
        let _g = crate::state::lock();
        if let Ok(rd) = std::fs::read_dir(data.join("state")) {
            for e in rd.flatten() {
                let p = e.path();
                let n = fname(&p);
                if !(n.starts_with('p') && n.ends_with(".json")) {
                    continue;
                }
                let mut stv = read_json(&p);
                if let Some(prog) = stv.get_mut("progress").and_then(|x| x.as_object_mut()) {
                    if let Some(v) = prog.remove(old) {
                        prog.insert(new.to_string(), v);
                        let _ = write_json(&p, &stv);
                    }
                }
            }
        }
    }
    crate::markers::remap_manual(&data, old, new);
}

fn finish_ids(id: &str, video: &str, dest: &Path) -> String {
    let a = app().ok();
    let r = a.map(|a| a.lib.rel_of(dest)).unwrap_or_default();
    let new_vid = if r.is_empty() { video.to_string() } else { r };
    if new_vid != video {
        remap_video_id(video, &new_vid);
        log(id, &format!("moved watch progress/markers {} -> {}", video, new_vid));
    }
    if let Some(a) = a {
        a.lib.invalidate();
    }
    new_vid
}

// ---------------------------------------------------------------- endpoints
fn can_convert(c: &crate::routes::Ctx) -> bool {
    if c.a.active {
        c.a.can("convert")
    } else {
        c.settings_ok()
    }
}

fn ids_of(body: &Value) -> Vec<String> {
    let ids = body.get("ids");
    if truthy(ids) {
        return match ids {
            Some(Value::Array(a)) => a.iter().map(|x| py_str_or(Some(x))).collect(),
            Some(Value::String(t)) => t.chars().map(|c| c.to_string()).collect(),
            Some(Value::Object(o)) => o.keys().cloned().collect(),
            _ => vec![],
        };
    }
    if truthy(body.get("id")) {
        return vec![py_str_or(body.get("id"))];
    }
    vec![]
}

fn pj(r: Result<Value, String>) -> Resp {
    crate::routes::ok_json(r)
}

pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if !c.path.starts_with("/api/encode/") {
        return None;
    }
    if c.get() {
        if !can_convert(c) {
            return Some(Resp::error(403, "Only the host can manage encoding"));
        }
        return Some(match c.path {
            "/api/encode/caps" => Resp::json(&caps(false), 200),
            "/api/encode/queue" => Resp::json(&queue_state(), 200),
            "/api/encode/estimate" => pj(get_estimate(&c.q("key"))),
            "/api/encode/defaults" => Resp::json(&track_defaults(), 200),
            "/api/encode/tracks" => {
                let p = c.q("preset");
                let preset = json!(if p.is_empty() { "tidy".to_string() } else { p });
                let id = c.q("id");
                pj(tracks_for(Some(&json!(id)), Some(&preset), None))
            }
            "/api/encode/log" => match job_log(&c.q("job")) {
                Ok(t) => Resp::bytes(t.into_bytes(), "text/plain; charset=utf-8"),
                Err(e) => Resp::error(400, &e),
            },
            _ => Resp::error(404, "Unknown encode endpoint"),
        });
    }
    if !c.post() {
        return None;
    }
    let allowed = if c.path == "/api/encode/defaults" { c.settings_ok() } else { can_convert(c) };
    if !allowed {
        return Some(Resp::error(403, "Only the host can manage encoding"));
    }
    if crate::util::readonly() {
        return Some(Resp::error(403, "Read-only"));
    }
    let body = match c.body(1 << 20) {
        Ok(b) => b,
        Err(e) => return Some(Resp::error(400, &e)),
    };
    if c.path == "/api/encode/defaults" {
        return Some(pj(set_track_defaults(&body)));
    }
    if !body.is_object() {
        return Some(Resp::error(400, &format!("'{}' object has no attribute 'get'", match body { Value::Array(_) => "list", Value::String(_) => "str", Value::Bool(_) => "bool", Value::Number(_) => "int", _ => "NoneType" })));
    }
    Some(match c.path {
        "/api/encode/estimate" => pj(start_estimate(&py_str_or(body.get("id")), body.get("preset"), body.get("settings"))),
        "/api/encode/queue" => {
            let ids = ids_of(&body);
            if ids.is_empty() {
                Resp::error(400, "Nothing to add")
            } else {
                pj(add_jobs_ex(&ids, body.get("preset"), body.get("settings"), body.get("mode")).map(|r| json!({"ok": true, "jobs": r["jobs"], "skipped": r["skipped"]})))
            }
        }
        "/api/encode/tracks" => pj(tracks_for(body.get("id"), body.get("preset"), body.get("settings"))),
        "/api/encode/defaults" => pj(set_track_defaults(&body)),
        "/api/encode/control" => pj(control(&py_str_or(body.get("action")), body.get("jobId"), body.get("to"), body.get("mode"))),
        _ => Resp::error(404, "Unknown encode endpoint"),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn langs() {
        assert_eq!(norm_lang("en"), "eng");
        assert_eq!(norm_lang("fre"), "fra");
        assert_eq!(norm_lang("pt-BR"), "por");
        assert_eq!(norm_lang("English"), "eng");
        assert_eq!(norm_lang("zxx"), "und");
        assert_eq!(norm_lang(""), "und");
        assert_eq!(lang_name("ja"), "Japanese");
        assert_eq!(lang_name("xyz"), "XYZ");
    }

    #[test]
    fn rounding() {
        assert_eq!(py_round(2.5), 2);
        assert_eq!(py_round(3.5), 4);
        assert_eq!(py_round(-0.4), 0);
        assert_eq!(round_n(1.25, 1), 1.2);
        assert_eq!(frac(Some(&json!("24000/1001"))).map(|x| (x * 1000.0).round()), Some(23976.0));
        assert_eq!(frac(Some(&json!("0/0"))), None);
    }

    #[test]
    fn dumps() {
        let mut o = String::new();
        py_dumps(&json!({"b": [1, "é"], "a": null}), &mut o);
        assert_eq!(o, "{\"a\": null, \"b\": [1, \"\\u00e9\"]}");
    }

    #[test]
    fn dims() {
        let src = json!({"width": 3840, "height": 1608});
        assert_eq!(target_dims(&src, "1080p"), (1920, 804));
        assert_eq!(target_dims(&src, "keep"), (3840, 1608));
        assert_eq!(video_label(1920, 804), "1080p");
    }
}
