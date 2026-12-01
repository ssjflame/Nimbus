//! Skip-intro / next-episode markers. Port of ../server/intros.py (the detector) and the marker half of
//! server.py (get_markers / set_markers / prefetch / background precompute).
//!
//! Same cache files as the Python server, so either binary picks up the other's work:
//!   data/markers/<sha1(realpath|size|mtime|v2)>.json   result per file version
//!   data/markers/fp/<key>-s.json / <key>-e.json        fingerprint hash lists of the start / end windows
//!   data/markers/manual.json                            host corrections, per library id
//!
//! Routes: GET /api/markers?id=, GET /api/markers/status, GET /api/markers/prefetch?title=&season=, POST /api/markers.
use crate::http::Resp;
use crate::util::{now, now_i, read_json, write_json};
use regex::Regex;
use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};
use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};
use std::time::Duration;

const FPS: f64 = 8.0;
const NBANDS: usize = 17;
const DECODE_SR: i64 = 5512;
const INTRO_MIN: f64 = 15.0;
const INTRO_MAX: f64 = 150.0;
const CREDITS_MIN: f64 = 10.0;
const START_WIN: f64 = 600.0;
const END_WIN: f64 = 360.0;
const START_WIN_REMOTE: f64 = 300.0;
const END_WIN_REMOTE: f64 = 240.0;
const MAX_PAIR_PARTNERS: usize = 4;
const VERSION: i64 = 2;

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

/// Python's round(x, 2) (both round the exact binary value half-to-even)
fn r2(x: f64) -> f64 {
    format!("{:.2}", x).parse().unwrap_or(x)
}

fn find_bin(name: &str) -> Option<PathBuf> {
    let mut dirs: Vec<PathBuf> = std::env::var_os("PATH").map(|p| std::env::split_paths(&p).collect()).unwrap_or_default();
    dirs.extend(["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"].iter().map(PathBuf::from));
    dirs.iter().map(|d| d.join(name)).find(|c| c.is_file())
}

/// Run a tool under `nice -n 15` (like intros._cmd); (stdout, stderr), None when it couldn't start or timed out.
fn run(args: &[String], timeout: f64) -> Option<(Vec<u8>, Vec<u8>)> {
    static NICE: OnceLock<Option<PathBuf>> = OnceLock::new();
    let mut cmd = match NICE.get_or_init(|| find_bin("nice")) {
        Some(n) => {
            let mut c = Command::new(n);
            c.arg("-n").arg("15").args(args);
            c
        }
        None => {
            let mut c = Command::new(&args[0]);
            c.args(&args[1..]);
            c
        }
    };
    cmd.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());
    let mut child = cmd.spawn().ok()?;
    let mut so = child.stdout.take()?;
    let mut se = child.stderr.take()?;
    let ro = std::thread::spawn(move || {
        let mut b = vec![];
        let _ = std::io::Read::read_to_end(&mut so, &mut b);
        b
    });
    let re = std::thread::spawn(move || {
        let mut b = vec![];
        let _ = std::io::Read::read_to_end(&mut se, &mut b);
        b
    });
    let until = now() + timeout;
    loop {
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) => {
                if now() > until {
                    let _ = child.kill();
                    let _ = child.wait();
                    return None;
                }
                std::thread::sleep(Duration::from_millis(50));
            }
            Err(_) => return None,
        }
    }
    Some((ro.join().unwrap_or_default(), re.join().unwrap_or_default()))
}

// ---------------------------------------------------------------- chapters
fn rx(cell: &'static OnceLock<Regex>, pat: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pat).expect("regex"))
}
fn intro_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    rx(&R, r"(?i)\b(intro|opening|op|opening (credits|titles)|title sequence|main titles?|theme( song)?)\b")
}
fn recap_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    rx(&R, r"(?i)\b(recap|previously( on)?|last time|story so far)\b")
}
fn credits_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    rx(&R, r"(?i)\b(credits?|ending|ed|outro|end titles?|closing( credits)?)\b")
}
fn preview_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    rx(&R, r"(?i)\b(preview|next (episode|time)|coming up)\b")
}

fn num(v: Option<&Value>) -> Option<f64> {
    match v? {
        Value::Number(n) => n.as_f64(),
        Value::String(s) => s.trim().parse().ok(),
        _ => None,
    }
}

/// [(start, end, title)] from the container, [] when none.
pub fn chapters(ffprobe: Option<&Path>, path: &Path) -> Vec<(f64, f64, String)> {
    let Some(fp) = ffprobe else { return vec![] };
    let args: Vec<String> = vec![fp.to_string_lossy().into(), "-v".into(), "error".into(), "-print_format".into(), "json".into(), "-show_chapters".into(), path.to_string_lossy().into()];
    // ffprobe is not niced in intros.py; spawn it directly
    let mut c = Command::new(&args[0]);
    c.args(&args[1..]).stdin(Stdio::null()).stderr(Stdio::null());
    let out = match c.output() {
        Ok(o) => o.stdout,
        Err(_) => return vec![],
    };
    let raw: Value = serde_json::from_slice(&out).unwrap_or(json!({}));
    let mut res = vec![];
    for ch in raw.get("chapters").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
        if let (Some(s), Some(e)) = (num(ch.get("start_time")), num(ch.get("end_time"))) {
            let t = ch.get("tags").and_then(|t| t.get("title")).and_then(|t| t.as_str()).unwrap_or("").to_string();
            res.push((s, e, t));
        }
    }
    res
}

/// Named chapters -> {intro, recap, credits} (any may be null).
pub fn markers_from_chapters(chs: &[(f64, f64, String)], duration: Option<f64>) -> (Value, Value, Value) {
    let (mut intro, mut recap, mut credits) = (Value::Null, Value::Null, Value::Null);
    for (start, end, title) in chs {
        let (start, end) = (*start, *end);
        let t = title.trim();
        if t.is_empty() || preview_re().is_match(t) {
            continue;
        }
        if recap_re().is_match(t) && recap.is_null() && end > start {
            recap = json!({"start": r2(start), "end": r2(end)});
        } else if intro_re().is_match(t) && intro.is_null() && end > start && (end - start) <= 300.0 {
            intro = json!({"start": r2(start), "end": r2(end)});
        } else if credits_re().is_match(t) && duration.map(|d| start >= d * 0.5).unwrap_or(true) {
            let earlier = credits.get("start").and_then(|v| v.as_f64()).map(|c| start < c).unwrap_or(true);
            if earlier {
                credits = json!({"start": r2(start)});
            }
        }
    }
    (intro, recap, credits)
}

// ---------------------------------------------------------------- fingerprints
pub fn band_filter() -> String {
    let mut parts = vec![format!(
        "[0:a:0]aresample={},aformat=sample_fmts=flt:channel_layouts=mono,asplit={}{}",
        DECODE_SR,
        NBANDS,
        (0..NBANDS).map(|i| format!("[a{}]", i)).collect::<String>()
    )];
    for i in 0..NBANDS {
        let f = 150.0 * (2600.0f64 / 150.0).powf(i as f64 / (NBANDS - 1) as f64);
        parts.push(format!(
            "[a{i}]bandpass=f={f:.0}:width_type=q:w=3,aeval=abs(val(0)):c=same,lowpass=f=3,aresample={fps}:filter_size=1:linear_interp=0,aformat=sample_fmts=flt:channel_layouts=mono:sample_rates={fps}[b{i}]",
            i = i,
            f = f,
            fps = FPS as i64
        ));
    }
    parts.push(format!("{}amerge=inputs={}[o]", (0..NBANDS).map(|i| format!("[b{}]", i)).collect::<String>(), NBANDS));
    parts.join(";")
}

type Frame = [f64; NBANDS];

/// Per-frame band energies (log scale) for [start, start+dur). None = ffmpeg timed out / couldn't start.
fn band_energies(ffmpeg: &Path, path: &Path, start: f64, dur: f64) -> Option<Vec<Frame>> {
    let mut args: Vec<String> = vec![ffmpeg.to_string_lossy().into(), "-hide_banner".into(), "-nostdin".into(), "-loglevel".into(), "error".into()];
    if start > 0.0 {
        args.extend(["-ss".into(), format!("{:.3}", start)]);
    }
    args.extend(["-t".into(), format!("{:.3}", dur), "-i".into(), path.to_string_lossy().into(), "-vn".into(), "-sn".into(), "-dn".into()]);
    args.extend(["-filter_complex".into(), band_filter(), "-map".into(), "[o]".into(), "-f".into(), "f32le".into(), "-".into()]);
    let (out, _) = run(&args, 600.0)?;
    Some(frames_from_bytes(&out))
}

pub fn frames_from_bytes(out: &[u8]) -> Vec<Frame> {
    let usable = out.len() - out.len() % (4 * NBANDS);
    out[..usable]
        .chunks(4 * NBANDS)
        .map(|ch| {
            let mut f = [0.0f64; NBANDS];
            for (b, v) in ch.chunks(4).enumerate() {
                let x = f32::from_le_bytes([v[0], v[1], v[2], v[3]]) as f64;
                f[b] = (1e-7 + x.abs()).ln();
            }
            f
        })
        .collect()
}

fn fsum(f: &Frame) -> f64 {
    f.iter().fold(0.0, |a, b| a + b)
}

/// 16-bit hash per frame; -1 marks near-silent frames (they never match).
pub fn hashes_from_energies(frames: &[Frame]) -> Vec<i64> {
    if frames.is_empty() {
        return vec![];
    }
    let mut tot: Vec<f64> = frames.iter().map(fsum).collect();
    tot.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let floor = tot[((tot.len() as f64 * 0.05) as usize).min(tot.len() - 1)] + 0.5 * NBANDS as f64;
    let mut out = vec![-1i64];
    for n in 1..frames.len() {
        let (cur, prev) = (&frames[n], &frames[n - 1]);
        if fsum(cur) < floor {
            out.push(-1);
            continue;
        }
        let mut h = 0i64;
        for b in 0..NBANDS - 1 {
            if (cur[b] - cur[b + 1]) - (prev[b] - prev[b + 1]) > 0.0 {
                h |= 1 << b;
            }
        }
        out.push(h);
    }
    out
}

/// Longest shared segment of two hash lists -> (a_start, a_end, b_start, b_end) in frames, or None.
pub fn longest_common(ha: &[i64], hb: &[i64], min_len: f64, max_len: f64, max_ham: u32, max_gap: i64) -> Option<(f64, f64, f64, f64)> {
    if ha.is_empty() || hb.is_empty() {
        return None;
    }
    let mut index: HashMap<i64, Vec<i64>> = HashMap::new();
    for (i, &h) in ha.iter().enumerate() {
        if h >= 0 {
            index.entry(h).or_default().push(i as i64);
        }
    }
    // votes in first-seen order (Python dict), so equal counts sort the same way
    let mut order: Vec<i64> = vec![];
    let mut votes: HashMap<i64, i64> = HashMap::new();
    for (j, &h) in hb.iter().enumerate() {
        if h < 0 {
            continue;
        }
        let Some(is) = index.get(&h) else { continue };
        if is.len() > 40 {
            continue; // hashes all over the place (tones, hum)
        }
        for &i in is {
            let s = i - j as i64;
            let e = votes.entry(s).or_insert(0);
            if *e == 0 {
                order.push(s);
            }
            *e += 1;
        }
    }
    if order.is_empty() {
        return None;
    }
    let mut cands = order.clone();
    cands.sort_by_key(|s| -votes[s]);
    let mut shifts: Vec<i64> = vec![];
    for s in cands.iter().take(6) {
        for x in [s - 1, *s, s + 1] {
            if !shifts.contains(&x) {
                shifts.push(x);
            }
        }
    }
    shifts.sort();
    let (la, lb) = (ha.len() as i64, hb.len() as i64);
    let mut best: Option<(i64, i64, i64, i64, i64)> = None;
    for s in shifts {
        let (j0, j1) = ((-s).max(0), lb.min(la - s));
        let mut run_start: Option<i64> = None;
        let mut last_hit = 0i64;
        let mut j = j0;
        while j < j1 {
            let (a, b) = (ha[(j + s) as usize], hb[j as usize]);
            if a >= 0 && b >= 0 && (a ^ b).count_ones() <= max_ham {
                if run_start.is_none() || j - last_hit > max_gap {
                    run_start = Some(j);
                }
                last_hit = j;
                let rs = run_start.unwrap_or(j);
                let ln = last_hit - rs + 1;
                if best.map(|b| ln > b.0).unwrap_or(true) {
                    best = Some((ln, rs + s, last_hit + s, rs, last_hit));
                }
            }
            j += 1;
        }
    }
    let b = best?;
    let ln = b.0 as f64;
    if ln < min_len {
        return None;
    }
    if ln > max_len {
        return Some((b.1 as f64, b.1 as f64 + max_len - 1.0, b.3 as f64, b.3 as f64 + max_len - 1.0));
    }
    Some((b.1 as f64, b.2 as f64, b.3 as f64, b.4 as f64))
}

// ---------------------------------------------------------------- black frames / silence (credits heuristic)
fn black_segments(ffmpeg: &Path, path: &Path, start: f64, dur: f64) -> Vec<(f64, f64)> {
    let mut args: Vec<String> = vec![ffmpeg.to_string_lossy().into(), "-hide_banner".into(), "-nostdin".into(), "-loglevel".into(), "info".into(), "-skip_frame".into(), "nokey".into()];
    if start > 0.0 {
        args.extend(["-ss".into(), format!("{:.3}", start)]);
    }
    args.extend(["-t".into(), format!("{:.3}", dur), "-copyts".into(), "-i".into(), path.to_string_lossy().into(), "-an".into(), "-sn".into(), "-dn".into()]);
    args.extend(["-vf".into(), "scale=96:-2,blackdetect=d=0:pix_th=0.12:pic_th=0.95".into(), "-f".into(), "null".into(), "-".into()]);
    let Some((_, err)) = run(&args, 300.0) else { return vec![] };
    parse_black(&String::from_utf8_lossy(&err))
}

pub fn parse_black(text: &str) -> Vec<(f64, f64)> {
    static R: OnceLock<Regex> = OnceLock::new();
    let re = rx(&R, r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)");
    re.captures_iter(text).filter_map(|m| Some((m[1].parse().ok()?, m[2].parse().ok()?))).collect()
}

fn silence_segments(ffmpeg: &Path, path: &Path, start: f64, dur: f64) -> Vec<(f64, f64)> {
    let mut args: Vec<String> = vec![ffmpeg.to_string_lossy().into(), "-hide_banner".into(), "-nostdin".into(), "-loglevel".into(), "info".into()];
    if start > 0.0 {
        args.extend(["-ss".into(), format!("{:.3}", start)]);
    }
    args.extend(["-t".into(), format!("{:.3}", dur), "-i".into(), path.to_string_lossy().into(), "-vn".into(), "-sn".into(), "-dn".into()]);
    args.extend(["-af".into(), "aresample=8000,silencedetect=n=-45dB:d=0.6".into(), "-f".into(), "null".into(), "-".into()]);
    let Some((_, err)) = run(&args, 300.0) else { return vec![] };
    parse_silence(&String::from_utf8_lossy(&err), start)
}

pub fn parse_silence(text: &str, start: f64) -> Vec<(f64, f64)> {
    static RS: OnceLock<Regex> = OnceLock::new();
    static RE: OnceLock<Regex> = OnceLock::new();
    let (rs, re) = (rx(&RS, r"silence_start:\s*(-?[\d.]+)"), rx(&RE, r"silence_end:\s*([\d.]+)"));
    let mut out = vec![];
    let mut cur: Option<f64> = None;
    for line in text.lines() {
        if let Some(m) = rs.captures(line) {
            if let Ok(v) = m[1].parse::<f64>() {
                cur = Some(v + start);
                continue;
            }
        }
        if let (Some(m), Some(c)) = (re.captures(line), cur) {
            if let Ok(v) = m[1].parse::<f64>() {
                out.push((c, v + start));
                cur = None;
            }
        }
    }
    out
}

fn credits_heuristic(ffmpeg: Option<&Path>, path: &Path, duration: f64, is_episode: bool, remote: bool) -> (Value, &'static str) {
    if !(duration >= 120.0) {
        return (Value::Null, "none");
    }
    let win = (duration * 0.5).min(if is_episode { 300.0 } else { 600.0 });
    let (lo, hi) = if is_episode { (15.0, 240.0) } else { (60.0, 600.0) };
    let pick = |good: Vec<f64>| -> Option<f64> {
        if good.is_empty() {
            None
        } else if is_episode {
            good.into_iter().reduce(f64::max)
        } else {
            good.into_iter().reduce(f64::min)
        }
    };
    if let (Some(ff), false) = (ffmpeg, remote) {
        let segs = black_segments(ff, path, (duration - win).max(0.0), win);
        let good: Vec<f64> = segs.iter().map(|x| x.1).filter(|e| lo <= duration - e && duration - e <= hi).collect();
        if let Some(p) = pick(good) {
            return (json!({"start": r2(p)}), "heuristic");
        }
        // no black frame: the credits music usually starts after a pause in the dialogue
        let sil = silence_segments(ff, path, (duration - win).max(0.0), win);
        let good: Vec<f64> = sil.iter().filter(|(s, e)| lo <= duration - e && duration - e <= hi && e - s >= 0.6).map(|x| x.1).collect();
        if let Some(p) = pick(good) {
            return (json!({"start": r2(p)}), "heuristic");
        }
    }
    if is_episode {
        return (json!({"start": r2((duration * 0.8).max(duration - 60.0))}), "heuristic");
    }
    (json!({"start": r2(duration - 600.0f64.min(150.0f64.max(duration * 0.06)))}), "heuristic")
}

fn consensus_interval(items: &[(f64, f64)]) -> Option<(f64, f64)> {
    let tol = 2.5;
    let mut best: Option<Vec<(f64, f64)>> = None;
    for &(s, _) in items {
        let cl: Vec<(f64, f64)> = items.iter().copied().filter(|(s2, _)| (s2 - s).abs() <= tol).collect();
        if best.as_ref().map(|b| cl.len() > b.len()).unwrap_or(true) {
            best = Some(cl);
        }
    }
    let best = best?;
    let mut ss: Vec<f64> = best.iter().map(|x| x.0).collect();
    let mut es: Vec<f64> = best.iter().map(|x| x.1).collect();
    ss.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    es.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let (mut s, e) = (ss[ss.len() / 2], es[es.len() / 2]);
    s = s.min(ss[0] + 1.0);
    if e - s < INTRO_MIN - 1.0 {
        return None;
    }
    Some((r2(s), r2(e)))
}

fn consensus_point(points: &[f64]) -> Option<f64> {
    let mut best: Option<Vec<f64>> = None;
    for &p in points {
        let cl: Vec<f64> = points.iter().copied().filter(|q| (q - p).abs() <= 3.0).collect();
        if best.as_ref().map(|b| cl.len() > b.len()).unwrap_or(true) {
            best = Some(cl);
        }
    }
    let mut b = best?;
    b.sort_by(|a, c| a.partial_cmp(c).unwrap_or(std::cmp::Ordering::Equal));
    Some(b[b.len() / 2])
}

// ---------------------------------------------------------------- the detector
#[derive(Clone, Debug)]
pub struct Ep {
    pub id: String,
    pub path: PathBuf,
    pub duration: f64,
    pub remote: bool,
}

struct Job {
    key: String,
    eps: Vec<Ep>,
    episode: bool,
    background: bool,
}

#[derive(Default)]
struct State {
    queue: Vec<Job>,
    queued: HashSet<String>,
    running: Option<String>,
    running_job: Option<(String, Vec<String>, bool)>,
    pending: HashSet<String>,
    done: i64,
    paused: bool,
    alive: bool,
}

pub struct Detector {
    dir: PathBuf,
    fpdir: PathBuf,
    ffmpeg: Option<PathBuf>,
    ffprobe: Option<PathBuf>,
    data: PathBuf,
    config: PathBuf,
    st: Mutex<State>,
    mem: Mutex<HashMap<String, Value>>,
}

struct Fp {
    start: f64,
    hashes: Vec<i64>,
}

impl Detector {
    fn file_key(path: &Path) -> Option<String> {
        crate::media::file_key(path, &format!("v{}", VERSION))
    }

    fn busy(&self) -> bool {
        crate::legacystream::busy() || crate::transcode::get(&self.data, &self.config).busy()
    }

    pub fn cached(&self, path: &Path) -> Option<Value> {
        let k = Self::file_key(path)?;
        if let Some(v) = lock(&self.mem).get(&k) {
            return Some(v.clone());
        }
        let b = std::fs::read(self.dir.join(format!("{}.json", k))).ok()?;
        let d: Value = serde_json::from_slice(&b).ok()?;
        lock(&self.mem).insert(k, d.clone());
        Some(d)
    }

    pub fn store(&self, path: &Path, result: Value) {
        let Some(k) = Self::file_key(path) else { return };
        let _ = std::fs::create_dir_all(&self.dir);
        let tmp = self.dir.join(format!("{}.tmp", k));
        if std::fs::write(&tmp, serde_json::to_string(&result).unwrap_or_default()).is_ok() {
            let _ = std::fs::rename(&tmp, self.dir.join(format!("{}.json", k)));
        }
        lock(&self.mem).insert(k, result);
    }

    fn fp(&self, path: &Path, which: &str, start: f64, dur: f64) -> Option<Fp> {
        let k = Self::file_key(path)?;
        let f = self.fpdir.join(format!("{}-{}.json", k, which));
        if let Ok(b) = std::fs::read(&f) {
            if let Ok(d) = serde_json::from_slice::<Value>(&b) {
                let hashes = d.get("hashes").and_then(|h| h.as_array()).map(|a| a.iter().map(|x| x.as_i64().unwrap_or(-1)).collect()).unwrap_or_default();
                return Some(Fp { start: d.get("start").and_then(|v| v.as_f64()).unwrap_or(0.0), hashes });
            }
        }
        let frames = band_energies(self.ffmpeg.as_deref()?, path, start, dur)?;
        let hashes = hashes_from_energies(&frames);
        let _ = std::fs::create_dir_all(&self.fpdir);
        let _ = std::fs::write(&f, serde_json::to_string(&json!({"start": start, "hashes": hashes})).unwrap_or_default());
        Some(Fp { start, hashes })
    }

    /// Chapters only (fast): a result or None when chapters don't name anything useful.
    pub fn quick(&self, path: &Path, duration: Option<f64>) -> Option<Map<String, Value>> {
        let (intro, recap, credits) = markers_from_chapters(&chapters(self.ffprobe.as_deref(), path), duration);
        if intro.is_null() && recap.is_null() && credits.is_null() {
            return None;
        }
        let mut sources = Map::new();
        for (k, v) in [("intro", &intro), ("recap", &recap), ("credits", &credits)] {
            if !v.is_null() {
                sources.insert(k.into(), json!("chapters"));
            }
        }
        let mut m = Map::new();
        m.insert("intro".into(), intro);
        m.insert("recap".into(), recap);
        m.insert("credits".into(), credits);
        m.insert("source".into(), json!("chapters"));
        m.insert("sources".into(), Value::Object(sources));
        Some(m)
    }

    pub fn enqueue(self: &Arc<Self>, key: &str, eps: Vec<Ep>, is_episode: bool, front: bool, background: bool) {
        let mut st = lock(&self.st);
        for e in &eps {
            st.pending.insert(e.id.clone());
        }
        if st.running.as_deref() == Some(key) {
            return;
        }
        if st.queued.contains(key) {
            if front {
                if let Some(i) = st.queue.iter().position(|j| j.key == key) {
                    let mut j = st.queue.remove(i);
                    j.background = false;
                    st.queue.insert(0, j);
                }
            }
            return;
        }
        let job = Job { key: key.to_string(), eps, episode: is_episode, background: background && !front };
        st.queued.insert(key.to_string());
        if front {
            st.queue.insert(0, job);
        } else {
            st.queue.push(job);
        }
        if !st.alive {
            st.alive = true;
            let me = self.clone();
            std::thread::Builder::new().name("intro-markers".into()).spawn(move || me.run_loop()).ok();
        }
    }

    pub fn is_pending(&self, vid: &str) -> bool {
        lock(&self.st).pending.contains(vid)
    }

    /// 0 = being worked on now, 1.. = jobs ahead + 1, None = not queued.
    pub fn queue_position(&self, vid: &str) -> Option<usize> {
        let st = lock(&self.st);
        if let Some((_, ids, _)) = &st.running_job {
            if ids.iter().any(|x| x == vid) {
                return Some(0);
            }
        }
        st.queue.iter().position(|j| j.eps.iter().any(|e| e.id == vid)).map(|i| i + 1)
    }

    pub fn status(&self) -> Value {
        let st = lock(&self.st);
        let cur = st.running_job.as_ref().map(|(k, ids, bg)| json!({"key": k.chars().take(120).collect::<String>(), "episodes": ids.len(), "background": bg}));
        json!({"queue": st.queue.len(), "running": cur.is_some(), "paused": st.paused, "done": st.done,
               "current": cur, "pendingFiles": st.pending.len()})
    }

    fn wait_if_busy(&self, background: bool) {
        if !background {
            return;
        }
        while self.busy() {
            let urgent = {
                let mut st = lock(&self.st);
                st.paused = true;
                st.queue.first().map(|j| !j.background).unwrap_or(false)
            };
            if urgent {
                break;
            }
            std::thread::sleep(Duration::from_secs(2));
        }
        lock(&self.st).paused = false;
    }

    fn run_loop(self: Arc<Self>) {
        loop {
            let job = {
                let mut st = lock(&self.st);
                if st.queue.is_empty() {
                    st.running = None;
                    st.alive = false;
                    return;
                }
                let job = st.queue.remove(0);
                st.queued.remove(&job.key);
                st.running = Some(job.key.clone());
                st.running_job = Some((job.key.clone(), job.eps.iter().map(|e| e.id.clone()).collect(), job.background));
                job
            };
            let me = self.clone();
            let ids: Vec<String> = job.eps.iter().map(|e| e.id.clone()).collect();
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| me.process(&job)));
            let mut st = lock(&self.st);
            st.running_job = None;
            st.done += 1;
            let still: HashSet<String> = st.queue.iter().flat_map(|j| j.eps.iter().map(|e| e.id.clone())).collect();
            for id in ids {
                if !still.contains(&id) {
                    st.pending.remove(&id);
                }
            }
        }
    }

    fn process(&self, job: &Job) {
        let eps = &job.eps;
        if !job.episode {
            for e in eps {
                self.finish_single(e, false);
            }
            return;
        }
        let mut prints: HashMap<String, (Fp, Fp)> = HashMap::new();
        for e in eps {
            if self.ffmpeg.is_none() || e.duration == 0.0 {
                continue;
            }
            self.wait_if_busy(job.background);
            let sw = (if e.remote { START_WIN_REMOTE } else { START_WIN }).min(e.duration * 0.45);
            let ew = (if e.remote { END_WIN_REMOTE } else { END_WIN }).min(e.duration * 0.35);
            let Some(s) = self.fp(&e.path, "s", 0.0, sw) else { continue };
            let Some(en) = self.fp(&e.path, "e", (e.duration - ew).max(0.0), ew) else { continue };
            prints.insert(e.id.clone(), (s, en));
        }
        let ids: Vec<String> = eps.iter().map(|e| e.id.clone()).filter(|i| prints.contains_key(i)).collect();
        let mut cand_intro: HashMap<String, Vec<(f64, f64)>> = ids.iter().map(|i| (i.clone(), vec![])).collect();
        let mut cand_credits: HashMap<String, Vec<f64>> = ids.iter().map(|i| (i.clone(), vec![])).collect();
        let n = ids.len();
        for (x, a) in ids.iter().enumerate() {
            for d in 1..n.min(MAX_PAIR_PARTNERS + 1) {
                let b = &ids[(x + d) % n];
                if b == a {
                    continue;
                }
                let (sa, ea) = &prints[a];
                let (sb, eb) = &prints[b];
                if let Some(m) = longest_common(&sa.hashes, &sb.hashes, INTRO_MIN * FPS, INTRO_MAX * FPS, 3, 6) {
                    cand_intro.get_mut(a).unwrap().push((sa.start + m.0 / FPS, sa.start + (m.1 + 1.0) / FPS));
                    cand_intro.get_mut(b).unwrap().push((sb.start + m.2 / FPS, sb.start + (m.3 + 1.0) / FPS));
                }
                if let Some(m) = longest_common(&ea.hashes, &eb.hashes, CREDITS_MIN * FPS, 1e6, 3, 6) {
                    cand_credits.get_mut(a).unwrap().push(ea.start + m.0 / FPS);
                    cand_credits.get_mut(b).unwrap().push(eb.start + m.2 / FPS);
                }
            }
        }
        // (start, end, verified-by-neighbour)
        let mut found: HashMap<String, Option<(f64, f64, bool)>> = ids.iter().map(|i| (i.clone(), consensus_interval(&cand_intro[i]).map(|(s, e)| (s, e, false)))).collect();
        // second chance: look for any found intro's audio inside this episode with looser thresholds
        let refs: Vec<(String, (f64, f64))> = ids.iter().filter_map(|i| found[i].map(|(s, e, _)| (i.clone(), (s, e)))).collect();
        let pos = |id: &str| ids.iter().position(|x| x == id).unwrap_or(0) as i64;
        for i in &ids {
            if found[i].is_some() || refs.is_empty() {
                continue;
            }
            let sa = &prints[i].0;
            let mut near = refs.clone();
            near.sort_by_key(|r| (pos(&r.0) - pos(i)).abs());
            for (j, (is, ie)) in near.into_iter().take(6) {
                let sb = &prints[&j].0;
                let b0 = ((is - sb.start) * FPS).round_ties_even() as i64;
                let b1 = ((ie - sb.start) * FPS).round_ties_even() as i64;
                let (lo, hi) = ((b0.max(0) as usize).min(sb.hashes.len()), (b1.max(0) as usize).min(sb.hashes.len()));
                let seg: &[i64] = if lo < hi { &sb.hashes[lo..hi] } else { &[] };
                if (seg.len() as f64) < 8.0 * FPS {
                    continue;
                }
                if let Some(m) = longest_common(&sa.hashes, seg, (8.0 * FPS).max(seg.len() as f64 * 0.45), INTRO_MAX * FPS, 4, 10) {
                    let a_start = sa.start + (m.0 - m.2) / FPS;
                    let ln = ie - is;
                    if a_start >= -1.0 {
                        let st = a_start.max(0.0);
                        found.insert(i.clone(), Some((r2(st), r2(st + ln), true)));
                        break;
                    }
                }
            }
        }
        for e in eps {
            let res = self.cached(&e.path).unwrap_or(json!({}));
            if res.get("source").and_then(|v| v.as_str()) == Some("chapters") {
                continue;
            }
            let intro = found.get(&e.id).copied().flatten();
            let cstart = consensus_point(cand_credits.get(&e.id).map(|v| v.as_slice()).unwrap_or(&[]));
            let mut sources = Map::new();
            if intro.is_some() {
                sources.insert("intro".into(), json!("fingerprint"));
            }
            let credits = match cstart {
                Some(c) if e.duration != 0.0 && c >= e.duration * 0.5 => {
                    sources.insert("credits".into(), json!("fingerprint"));
                    json!({"start": r2(c)})
                }
                _ => {
                    let (cr, src) = credits_heuristic(self.ffmpeg.as_deref(), &e.path, e.duration, true, e.remote);
                    if !cr.is_null() {
                        sources.insert("credits".into(), json!(src));
                    }
                    cr
                }
            };
            let source = sources.get("intro").or_else(|| sources.get("credits")).cloned().unwrap_or(json!("none"));
            let intro_v = intro.map(|(s, e, _)| json!({"start": s, "end": e})).unwrap_or(Value::Null);
            self.store(&e.path, json!({"intro": intro_v, "recap": null, "credits": credits, "source": source,
                                       "sources": sources, "peers": ids.len(), "at": now_i()}));
        }
    }

    fn finish_single(&self, e: &Ep, is_episode: bool) {
        let (credits, src) = credits_heuristic(self.ffmpeg.as_deref(), &e.path, e.duration, is_episode, e.remote);
        let has = !credits.is_null();
        self.store(&e.path, json!({"intro": null, "recap": null, "credits": credits, "source": if has { src } else { "none" },
                                   "sources": if has { json!({"credits": src}) } else { json!({}) }, "peers": 0, "at": now_i()}));
    }
}

// ---------------------------------------------------------------- server side (server.py get_markers & co)
#[derive(Clone)]
struct Env {
    data: PathBuf,
    config: PathBuf,
    lib: crate::library::Library,
}

static ENV: OnceLock<Env> = OnceLock::new();
static DET: OnceLock<Arc<Detector>> = OnceLock::new();

fn env(app: &crate::App) -> &'static Env {
    ENV.get_or_init(|| Env { data: app.data.clone(), config: app.config.clone(), lib: app.lib.clone() })
}

impl Env {
    fn tc(&self) -> Arc<crate::transcode::Transcoder> {
        crate::transcode::get(&self.data, &self.config)
    }
    fn ffmpeg(&self) -> Option<PathBuf> {
        self.tc().ffmpeg_path()
    }
    fn det(&self) -> Arc<Detector> {
        DET.get_or_init(|| {
            let tc = self.tc();
            let dir = self.data.join("markers");
            Arc::new(Detector {
                fpdir: dir.join("fp"),
                dir,
                ffmpeg: tc.ffmpeg_path(),
                ffprobe: tc.ffprobe_path(),
                data: self.data.clone(),
                config: self.config.clone(),
                st: Mutex::new(State::default()),
                mem: Mutex::new(HashMap::new()),
            })
        })
        .clone()
    }
    fn remote_roots(&self) -> HashMap<String, bool> {
        self.lib.roots().into_iter().map(|r| (r.id, r.remote)).collect()
    }
    fn video(&self, vid: &str) -> Result<PathBuf, String> {
        crate::transcode::video_file(&self.lib, vid)
    }
    fn duration(&self, f: &Path) -> Option<f64> {
        self.tc().probe(f).and_then(|p| p.get("duration").and_then(|d| d.as_f64()))
    }
    fn job_entry(&self, vid: &str, roots: &HashMap<String, bool>) -> Option<Ep> {
        let f = self.lib.resolve(vid)?;
        let duration = self.duration(&f).unwrap_or(0.0);
        Some(Ep { id: vid.to_string(), path: f, duration, remote: is_remote(roots, vid) })
    }
}

fn root_prefix(vid: &str) -> &str {
    if vid.starts_with('@') {
        vid.split('/').next().unwrap_or("")
    } else {
        ""
    }
}

fn is_remote(roots: &HashMap<String, bool>, vid: &str) -> bool {
    let id = if let Some(r) = vid.strip_prefix('@') { r.split('/').next().unwrap_or("") } else { "main" };
    roots.get(id).copied().unwrap_or(false)
}

fn vpath(e: &Value) -> String {
    e.get("videoPath").and_then(|v| v.as_str()).unwrap_or("").to_string()
}

/// (is_episode, episode ids of the season this video belongs to)
fn season_peers(titles: &[Value], vid: &str) -> (bool, Vec<String>) {
    for t in titles {
        if t.get("type").and_then(|v| v.as_str()) == Some("show") {
            let eps = t.get("episodes").and_then(|v| v.as_array()).map(|a| a.as_slice()).unwrap_or(&[]);
            if let Some(me) = eps.iter().find(|e| vpath(e) == vid) {
                let prefix = root_prefix(vid);
                let ns = Value::Null;
                let season = me.get("season").unwrap_or(&ns);
                let same = eps.iter().filter(|e| e.get("season").unwrap_or(&ns) == season && root_prefix(&vpath(e)) == prefix).map(vpath).collect();
                return (true, same);
            }
        } else if t.get("videoPath").and_then(|v| v.as_str()) == Some(vid) {
            return (false, vec![]);
        }
    }
    (true, vec![])
}

fn titles_of(scan: &Value) -> Vec<Value> {
    scan.get("titles").and_then(|v| v.as_array()).cloned().unwrap_or_default()
}

fn manual_file(data: &Path) -> PathBuf {
    data.join("markers").join("manual.json")
}

fn manual_markers(data: &Path) -> Map<String, Value> {
    let f = manual_file(data);
    if !f.exists() {
        return Map::new();
    }
    read_json(&f).as_object().cloned().unwrap_or_default()
}

fn get_markers(env: &Env, vid: &str, kick: bool) -> Result<Value, String> {
    let f = env.video(vid)?;
    let det = env.det();
    let titles = titles_of(&env.lib.scan());
    let (is_ep, peers) = season_peers(&titles, vid);
    let mut res = det.cached(&f);
    if res.is_none() {
        if let Some(mut q) = det.quick(&f, env.duration(&f)) {
            q.insert("peers".into(), json!(0));
            q.insert("at".into(), json!(now_i()));
            det.store(&f, Value::Object(q));
            res = det.cached(&f);
        }
    }
    let roots = env.remote_roots();
    let local_peers = peers.iter().filter(|p| !is_remote(&roots, p)).count() as i64;
    let stale = match &res {
        Some(r) => {
            is_ep
                && r.get("source").and_then(|v| v.as_str()) != Some("chapters")
                && !crate::util::truthy(r.get("intro"))
                && local_peers > r.get("peers").and_then(|v| v.as_i64()).unwrap_or(0)
                && local_peers >= 2
        }
        None => false,
    };
    let mut out = Map::new();
    for k in ["intro", "recap", "credits"] {
        out.insert(k.into(), Value::Null);
    }
    out.insert("source".into(), json!("none"));
    out.insert("pending".into(), json!(false));
    if let Some(r) = &res {
        for k in ["intro", "recap", "credits", "source"] {
            out.insert(k.into(), r.get(k).cloned().unwrap_or(Value::Null));
        }
        let s = r.get("sources").filter(|v| crate::util::truthy(Some(*v))).cloned().unwrap_or(json!({}));
        out.insert("sources".into(), s);
    }
    if (res.is_none() || stale) && kick && env.ffmpeg().is_some() {
        kick_markers(env, vid, is_ep, &peers, &roots);
    }
    let pending = det.is_pending(vid) && (res.is_none() || stale);
    out.insert("pending".into(), json!(pending));
    out.insert("queuePosition".into(), if pending { json!(det.queue_position(vid)) } else { Value::Null });
    if let Some(man) = manual_markers(&env.data).get(vid).and_then(|v| v.as_object()) {
        if !man.is_empty() {
            let mut srcs = out.get("sources").and_then(|v| v.as_object()).cloned().unwrap_or_default();
            for k in ["intro", "credits"] {
                if let Some(v) = man.get(k) {
                    out.insert(k.into(), v.clone());
                    srcs.insert(k.into(), json!("manual"));
                }
            }
            out.insert("sources".into(), Value::Object(srcs));
            out.insert("source".into(), json!("manual"));
        }
    }
    Ok(Value::Object(out))
}

fn entries(env: &Env, ids: &[String], roots: &HashMap<String, bool>) -> Option<Vec<Ep>> {
    ids.iter().map(|x| env.job_entry(x, roots)).collect()
}

fn season_key(eps: &[Ep]) -> String {
    let mut ids: Vec<&str> = eps.iter().map(|e| e.id.as_str()).collect();
    ids.sort();
    format!("season:{}", ids.join("|"))
}

/// Mirrors server.py _kick_markers (any failure = nothing queued, like its bare `except`).
fn kick_markers(env: &Env, vid: &str, is_ep: bool, peers: &[String], roots: &HashMap<String, bool>) {
    let det = env.det();
    let remote = is_remote(roots, vid);
    if !is_ep || peers.is_empty() {
        if let Some(e) = env.job_entry(vid, roots) {
            det.enqueue(&format!("file:{}", vid), vec![e], is_ep && !peers.is_empty(), true, false);
        }
        return;
    }
    let ids = peers;
    let i = ids.iter().position(|x| x == vid).unwrap_or(0);
    let sl = |a: usize, b: usize| -> Vec<String> { ids[a.min(ids.len())..b.min(ids.len())].to_vec() };
    if !remote && ids.len() > 3 {
        // urgent mini-job: this episode + the next two (+ the previous one so a season finale still has a partner)
        let mut pick = if sl(i, i + 3).len() >= 2 { sl(i, i + 3) } else { sl(i.saturating_sub(1), i + 2) };
        if i > 0 && pick.len() < 3 {
            pick.insert(0, ids[i - 1].clone());
        }
        let Some(eps) = entries(env, &pick, roots) else { return };
        det.enqueue(&format!("urgent:{}", pick.join("|")), eps, true, true, false);
    }
    let eps = if remote {
        // Drive & co: only this episode and its neighbours (each fingerprint reads a few minutes of the file)
        let mut pick = sl(i.saturating_sub(1), i + 2);
        if pick.len() < 2 {
            pick = sl(0, 2);
        }
        entries(env, &pick, roots)
    } else {
        let order: Vec<String> = ids[i..].iter().chain(ids[..i].iter()).take(40).cloned().collect();
        entries(env, &order, roots)
    };
    let Some(eps) = eps else { return };
    det.enqueue(&season_key(&eps), eps, true, true, false);
}

// ---- background precompute: markers ready before you press play
static PRECOMP: Mutex<(Option<String>, f64)> = Mutex::new((None, 0.0));

fn schedule_precompute(env: &Env, titles: Vec<Value>, force: bool) {
    if env.ffmpeg().is_none() {
        return;
    }
    {
        let mut all: Vec<String> = titles
            .iter()
            .filter(|t| t.get("type").and_then(|v| v.as_str()) == Some("show"))
            .flat_map(|t| t.get("episodes").and_then(|v| v.as_array()).cloned().unwrap_or_default())
            .map(|e| vpath(&e))
            .collect();
        all.sort();
        let sig = crate::util::hex(Sha1::digest(all.join("|").as_bytes()).as_slice());
        let mut p = lock(&PRECOMP);
        if !force && p.0.as_deref() == Some(sig.as_str()) && now() - p.1 < 600.0 {
            return;
        }
        *p = (Some(sig), now());
    }
    let env = env.clone();
    std::thread::Builder::new()
        .name("marker-precompute".into())
        .spawn(move || {
            let det = env.det();
            let roots = env.remote_roots();
            for t in &titles {
                if t.get("type").and_then(|v| v.as_str()) != Some("show") {
                    continue;
                }
                // (season, root prefix) -> ids, in first-seen order
                let mut seasons: Vec<((Value, String), Vec<String>)> = vec![];
                for e in t.get("episodes").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
                    let vp = vpath(&e);
                    if vp.is_empty() || is_remote(&roots, &vp) {
                        continue; // Drive & co: only when opened / played
                    }
                    let k = (e.get("season").cloned().unwrap_or(Value::Null), root_prefix(&vp).to_string());
                    match seasons.iter_mut().find(|(sk, _)| *sk == k) {
                        Some((_, v)) => v.push(vp),
                        None => seasons.push((k, vec![vp])),
                    }
                }
                for (_, vids) in seasons {
                    if vids.len() < 2 {
                        continue;
                    }
                    let missing = vids.iter().any(|vp| env.lib.resolve(vp).map(|f| det.cached(&f).is_none()).unwrap_or(false));
                    if !missing {
                        continue;
                    }
                    let Some(mut eps) = entries(&env, &vids, &roots) else { continue };
                    eps.truncate(40);
                    det.enqueue(&season_key(&eps), eps, true, false, true);
                }
            }
        })
        .ok();
}

/// After a library scan (library.rs): queue seasons with no markers yet (at most every 10 minutes unless it changed).
pub fn on_scan(titles: &[Value]) {
    if let Some(env) = ENV.get() {
        schedule_precompute(env, titles.to_vec(), false);
    }
}

/// A video started playing (/api/play): work out its season's markers in the background.
pub fn prefetch(app: &crate::App, vid: &str) {
    let env = env(app).clone();
    if env.ffmpeg().is_none() || env.video(vid).is_err() {
        return;
    }
    let vid = vid.to_string();
    std::thread::spawn(move || {
        let _ = get_markers(&env, &vid, true);
    });
}

fn season_str(v: Option<&Value>) -> String {
    match v {
        None | Some(Value::Null) => "None".into(),
        Some(Value::String(s)) => s.clone(),
        Some(o) => o.to_string(),
    }
}

/// The details window opened on a show: get its season(s) ready.
fn prefetch_title(env: &Env, title_id: &str, season: &str) -> Value {
    let titles = titles_of(&env.lib.scan());
    for t in &titles {
        let mut ids: Vec<String> = vec![t.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string()];
        for k in ["copies", "merged"] {
            ids.extend(t.get(k).and_then(|v| v.as_array()).cloned().unwrap_or_default().iter().filter_map(|x| x.as_str().map(String::from)));
        }
        if !ids.iter().any(|x| x == title_id) || t.get("type").and_then(|v| v.as_str()) != Some("show") {
            continue;
        }
        let eps: Vec<Value> = t
            .get("episodes")
            .and_then(|v| v.as_array())
            .cloned()
            .unwrap_or_default()
            .into_iter()
            .filter(|e| season.is_empty() || season_str(e.get("season")) == season)
            .collect();
        // seasons in order, unnumbered last
        let mut by: Vec<(Value, Vec<Value>)> = vec![];
        for e in eps {
            let sn = e.get("season").cloned().unwrap_or(Value::Null);
            match by.iter_mut().find(|(k, _)| *k == sn) {
                Some((_, v)) => v.push(e),
                None => by.push((sn, vec![e])),
            }
        }
        by.sort_by(|a, b| {
            let ka = (a.0.is_null(), a.0.as_f64().unwrap_or(0.0));
            let kb = (b.0.is_null(), b.0.as_f64().unwrap_or(0.0));
            ka.partial_cmp(&kb).unwrap_or(std::cmp::Ordering::Equal)
        });
        let roots = env.remote_roots();
        for (_, list) in &by {
            let first = vpath(&list[0]);
            let (is_ep, peers) = season_peers(&titles, &first);
            if is_ep && peers.len() >= 2 {
                kick_markers(env, &first, true, &peers, &roots);
            }
            if season.is_empty() {
                break; // without a season: only the first season urgently; the rest via background precompute
            }
        }
        schedule_precompute(env, titles.clone(), true);
        return json!({"ok": true});
    }
    json!({"ok": false, "error": "Unknown show"})
}

fn set_markers(env: &Env, body: &Value) -> Result<Value, String> {
    let vid = crate::util::py_str(body.get("id"));
    env.video(&vid)?;
    let mut allm = manual_markers(&env.data);
    let mut cur = allm.get(&vid).and_then(|v| v.as_object()).cloned().unwrap_or_default();
    let t = |x: Option<&Value>| -> Result<f64, String> {
        let v = num(x).ok_or("Bad time")?;
        if !v.is_finite() || !(0.0..=86400.0).contains(&v) {
            return Err("Bad time".into());
        }
        Ok(r2(v))
    };
    if let Some(it) = body.get("intro") {
        if it.is_null() {
            cur.insert("intro".into(), Value::Null);
        } else {
            let (s, e) = (t(it.get("start"))?, t(it.get("end"))?);
            if e <= s {
                return Err("The intro has to end after it starts".into());
            }
            cur.insert("intro".into(), json!({"start": s, "end": e}));
        }
    }
    if let Some(c) = body.get("credits") {
        cur.insert("credits".into(), if c.is_null() { Value::Null } else { json!({"start": t(c.get("start"))?}) });
    }
    if crate::util::truthy(body.get("reset")) {
        cur.clear();
    }
    if cur.is_empty() {
        allm.remove(&vid);
    } else {
        allm.insert(vid.clone(), Value::Object(cur));
    }
    write_json(&manual_file(&env.data), &Value::Object(allm)).map_err(|e| e.to_string())?;
    let mut out = get_markers(env, &vid, false)?;
    out["ok"] = json!(true);
    Ok(out)
}

/// A file was replaced by a re-encode with a new name (encode.rs): move its manual markers along.
pub fn remap_manual(data: &Path, old: &str, new: &str) {
    let mut allm = manual_markers(data);
    if let Some(v) = allm.remove(old) {
        allm.insert(new.to_string(), v);
        let _ = write_json(&manual_file(data), &Value::Object(allm));
    }
}

pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if !c.path.starts_with("/api/markers") {
        return None;
    }
    let env = env(c.app);
    if c.get() {
        return match c.path {
            "/api/markers" => Some(match get_markers(env, &c.q("id"), true) {
                Ok(v) => Resp::json(&v, 200),
                Err(e) => Resp::error(404, &e),
            }),
            "/api/markers/status" => {
                let ff = env.ffmpeg().is_some();
                let mut st = if ff { env.det().status() } else { json!({"queue": 0, "running": false, "paused": false}) };
                st["ffmpeg"] = json!(ff);
                Some(Resp::json(&st, 200))
            }
            "/api/markers/prefetch" => Some(Resp::json(&prefetch_title(env, &c.q("title"), &c.q("season")), 200)),
            _ => None,
        };
    }
    if c.post() && c.path == "/api/markers" {
        if !c.can_manage {
            return Some(Resp::error(403, "Only the host can change intro and credits times"));
        }
        return Some(crate::routes::ok_json(c.body(1 << 20).and_then(|b| set_markers(env, &b))));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chapter_rules() {
        let chs = vec![
            (0.0, 30.0, "Previously on".to_string()),
            (30.0, 120.0, "Opening".to_string()),
            (1000.0, 1100.0, "Preview".to_string()),
            (1200.0, 1300.0, "Ending".to_string()),
            (1150.0, 1200.0, "End Credits".to_string()),
            (100.0, 200.0, "Credits".to_string()),
        ];
        let (i, r, c) = markers_from_chapters(&chs, Some(1320.0));
        assert_eq!(i, json!({"start": 30.0, "end": 120.0}));
        assert_eq!(r, json!({"start": 0.0, "end": 30.0}));
        assert_eq!(c, json!({"start": 1150.0}));
        let (i, _, _) = markers_from_chapters(&[(0.0, 400.0, "Intro".into())], None);
        assert!(i.is_null(), "intro longer than 5 minutes");
        let (i, _, _) = markers_from_chapters(&[(0.0, 40.0, "Opera".into())], None);
        assert!(i.is_null(), "word bounded");
    }

    #[test]
    fn filter_graph() {
        let g = band_filter();
        assert!(g.starts_with("[0:a:0]aresample=5512,aformat=sample_fmts=flt:channel_layouts=mono,asplit=17[a0][a1]"));
        assert!(g.contains("[a0]bandpass=f=150:width_type=q:w=3,"));
        assert!(g.contains("[a16]bandpass=f=2600:width_type=q:w=3,"));
        assert!(g.ends_with("[b15][b16]amerge=inputs=17[o]"));
    }

    #[test]
    fn matching() {
        // a shared run of 200 frames placed at different offsets
        let mut x: u64 = 12345;
        let mut rnd = || {
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            (x & 0xffff) as i64
        };
        let shared: Vec<i64> = (0..200).map(|_| rnd()).collect();
        let mut a: Vec<i64> = (0..100).map(|_| rnd()).collect();
        a.extend(&shared);
        a.extend((0..50).map(|_| rnd()));
        let mut b: Vec<i64> = (0..30).map(|_| rnd()).collect();
        b.extend(&shared);
        b.extend((0..80).map(|_| rnd()));
        let m = longest_common(&a, &b, 120.0, 1200.0, 3, 6).expect("match");
        assert_eq!(m.0 - m.2, 70.0);
        assert!(m.0 <= 100.0 && m.1 >= 299.0 && m.1 - m.0 < 215.0, "{:?}", m);
        let m = longest_common(&a, &b, 120.0, 150.0, 3, 6).expect("capped");
        assert_eq!(m.1 - m.0, 149.0);
        assert!(longest_common(&a, &b, 300.0, 1200.0, 3, 6).is_none());
    }

    #[test]
    fn consensus() {
        assert_eq!(consensus_interval(&[(10.0, 100.0), (11.0, 101.0), (50.0, 70.0)]), Some((11.0, 101.0)));
        assert_eq!(consensus_interval(&[(10.0, 100.0), (11.5, 101.0), (12.0, 99.0)]), Some((11.0, 100.0)));
        assert_eq!(consensus_interval(&[(10.0, 20.0)]), None);
        assert_eq!(consensus_point(&[100.0, 101.0, 102.5, 300.0]), Some(101.0));
    }

    #[test]
    fn hashing() {
        let mut f = vec![[0.0f64; NBANDS]; 3];
        f[1][0] = 5.0;
        f[2][1] = 5.0;
        let h = hashes_from_energies(&f);
        assert_eq!(h[0], -1);
        assert_eq!(h.len(), 3);
        assert_eq!(parse_black("[blackdetect @ 0x] black_start:1290.5 black_end:1292.25 black_duration:1.75"), vec![(1290.5, 1292.25)]);
        assert_eq!(parse_silence("silence_start: 10.5\nfoo\nsilence_end: 12 | silence_duration: 1.5\n", 100.0), vec![(110.5, 112.0)]);
    }
}
