//! Subtitle auto-sync: line a subtitle file up with the speech in a video. Port of server/subsync.py.
//!
//! ffmpeg prints the loudness of every 100 ms of voice-band audio; that becomes a speech signal, the cues become a
//! +1/-1 signal on the same grid, and the two are cross-correlated over +-60 s for a handful of frame-rate factors.
//! The search is the Python server's pure-Python one (coarse 1 s, then 0.1 s around the best three).
//! Same data/subsync_cache.json as the Python server.
use crate::util::{hex, read_json};
use regex::Regex;
use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};
use std::path::Path;
use std::process::Command;
use std::sync::{Mutex, OnceLock};

const FRAME: f64 = 0.1;
const OFFSET_RANGE: f64 = 60.0;
const FULL_DECODE_MAX: f64 = 30.0 * 60.0;
const HEAD_WINDOW: f64 = 12.0 * 60.0;
const TAIL_WINDOW: f64 = 4.0 * 60.0;
pub const APPLY_CONFIDENCE: f64 = 0.5;

fn scales() -> [f64; 13] {
    [
        1.0,
        25.0 / 23.976, 23.976 / 25.0,
        25.0 / 24.0, 24.0 / 25.0,
        24.0 / 23.976, 23.976 / 24.0,
        29.97 / 23.976, 23.976 / 29.97,
        30.0 / 25.0, 25.0 / 30.0,
        29.97 / 25.0, 25.0 / 29.97,
    ]
}

static CACHE_LOCK: Mutex<()> = Mutex::new(());

/// Python's round(x, n).
pub fn pyround(x: f64, n: usize) -> f64 {
    format!("{:.*}", n, x).parse::<f64>().unwrap_or(x)
}

fn secs(h: Option<&str>, m: &str, s: &str, ms: &str) -> f64 {
    let n = |x: &str| x.parse::<f64>().unwrap_or(0.0);
    n(h.unwrap_or("0")) * 3600.0 + n(m) * 60.0 + n(s) + n(&format!("{:0<3}", ms)) / 1000.0
}

/// [(start, end), ...] from SRT or WebVTT text.
pub fn parse_cues(text: &str) -> Vec<(f64, f64)> {
    static TS: OnceLock<Regex> = OnceLock::new();
    let re = TS.get_or_init(|| {
        Regex::new(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})").expect("regex")
    });
    let mut out = vec![];
    for c in re.captures_iter(text) {
        let g = |i: usize| c.get(i).map(|m| m.as_str());
        let a = secs(g(1), g(2).unwrap_or("0"), g(3).unwrap_or("0"), g(4).unwrap_or("0"));
        let b = secs(g(5), g(6).unwrap_or("0"), g(7).unwrap_or("0"), g(8).unwrap_or("0"));
        if b > a {
            out.push((a, b));
        }
    }
    out.sort_by(|x, y| x.partial_cmp(y).unwrap_or(std::cmp::Ordering::Equal));
    out
}

pub fn last_cue_end(text: &str) -> f64 {
    parse_cues(text).last().map(|c| c.1).unwrap_or(0.0)
}

/// Loudness (dB) of each 100 ms frame of [start, start+dur) (None = digital silence).
fn levels(ffmpeg: &Path, path: &Path, start: f64, dur: f64) -> Result<Vec<Option<f64>>, String> {
    let mut cmd = Command::new(ffmpeg);
    cmd.args(["-hide_banner", "-nostdin", "-loglevel", "error"]);
    if start > 0.0 {
        cmd.args(["-ss", &format!("{:.3}", start)]);
    }
    cmd.arg("-i").arg(path);
    if dur > 0.0 {
        cmd.args(["-t", &format!("{:.3}", dur)]);
    }
    cmd.args([
        "-vn", "-sn", "-dn", "-map", "0:a:0", "-af",
        "aresample=8000,aformat=sample_fmts=fltp:channel_layouts=mono,highpass=f=200,lowpass=f=3000,asetnsamples=n=800:p=0,\
astats=metadata=1:reset=1:measure_overall=RMS_level:measure_perchannel=none,ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-",
        "-f", "null", "-",
    ]);
    let r = cmd.stdin(std::process::Stdio::null()).output().map_err(|e| e.to_string())?;
    if !r.status.success() {
        let e = String::from_utf8_lossy(&r.stderr).to_string();
        let tail: String = { let ch: Vec<char> = e.chars().collect(); ch[ch.len().saturating_sub(300)..].iter().collect() };
        return Err(format!("ffmpeg couldn't read the audio: {}", tail));
    }
    static PTS: OnceLock<Regex> = OnceLock::new();
    static LVL: OnceLock<Regex> = OnceLock::new();
    let pts = PTS.get_or_init(|| Regex::new(r"pts_time:\s*(-?[\d.]+)").expect("regex"));
    let lvl = LVL.get_or_init(|| Regex::new(r"RMS_level=(-?[\d.]+|-inf|inf|nan)").expect("regex"));
    let mut out: Vec<Option<f64>> = vec![];
    let mut t: Option<f64> = None;
    for line in String::from_utf8_lossy(&r.stdout).lines() {
        if line.starts_with("frame:") {
            t = pts.captures(line).and_then(|m| m[1].parse::<f64>().ok());
            continue;
        }
        let Some(m) = lvl.captures(line) else { continue };
        let v = m[1].parse::<f64>().ok().filter(|f| f.is_finite());
        let i: i64 = match t {
            None => out.len() as i64,
            Some(t) => (t / FRAME).round_ties_even() as i64,
        };
        if i < 0 {
            continue;
        }
        let i = i as usize;
        while out.len() < i {
            out.push(None);
        }
        if i == out.len() {
            out.push(v);
        } else {
            out[i] = v;
        }
    }
    Ok(out)
}

/// z-scored dB, clipped to [-2, 2]; silence -> -2; 3-frame smoothing.
fn speech_signal(levels: &[Option<f64>]) -> Vec<f64> {
    let mut vals: Vec<f64> = levels.iter().flatten().copied().collect();
    if vals.len() < 50 {
        return vec![0.0; levels.len()];
    }
    vals.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let n = vals.len();
    let med = vals[n / 2];
    let iqr = (vals[(3 * n) / 4] - vals[n / 4]).max(3.0);
    let out: Vec<f64> = levels
        .iter()
        .map(|v| match v {
            None => -2.0,
            Some(v) => ((v - med) / iqr * 1.35).clamp(-2.0, 2.0),
        })
        .collect();
    let mut sm = out.clone();
    for i in 1..out.len().saturating_sub(1) {
        sm[i] = (out[i - 1] + out[i] + out[i + 1]) / 3.0;
    }
    sm
}

fn audio_windows(ffmpeg: &Path, path: &Path, duration: f64, full_ok: bool) -> Result<Vec<(f64, Vec<f64>)>, String> {
    if duration > 0.0 && ((full_ok && duration <= FULL_DECODE_MAX) || duration <= HEAD_WINDOW + TAIL_WINDOW + 60.0) {
        return Ok(vec![(0.0, speech_signal(&levels(ffmpeg, path, 0.0, 0.0)?))]);
    }
    let mut wins = vec![(0.0, HEAD_WINDOW)];
    if duration > 0.0 {
        wins.push((HEAD_WINDOW.max(duration - TAIL_WINDOW), TAIL_WINDOW));
    }
    let mut out = vec![];
    for (s, d) in wins {
        out.push((s, speech_signal(&levels(ffmpeg, path, s, d)?)));
    }
    Ok(out)
}

/// Python's sum() of floats (compensated since Python 3.12).
fn psum(xs: impl Iterator<Item = f64>) -> f64 {
    let (mut r, mut c) = (0.0f64, 0.0f64);
    for x in xs {
        let t = r + x;
        if r.abs() >= x.abs() {
            c += (r - t) + x;
        } else {
            c += (x - t) + r;
        }
        r = t;
    }
    if c != 0.0 && c.is_finite() {
        r += c;
    }
    r
}

/// Subtitle activity (+1 talking / -1 silent) for the window frames, given video = scale*sub + offset.
fn sub_value(cues: &[(f64, f64)], n: usize, ws: f64, offset: f64, scale: f64, frame: f64) -> Vec<f64> {
    let mut out = vec![-1.0; n];
    for &(a, b) in cues {
        let va = scale * a + offset - ws;
        let vb = scale * b + offset - ws;
        let i0 = ((va / frame).floor() as i64).max(0);
        let i1 = ((vb / frame).ceil() as i64).min(n as i64);
        let mut i = i0;
        while i < i1 {
            out[i as usize] = 1.0;
            i += 1;
        }
    }
    out
}

fn score(windows: &[(f64, Vec<f64>)], cues: &[(f64, f64)], offset: f64, scale: f64, frame: f64) -> f64 {
    let mut tot = 0.0;
    let mut n = 0usize;
    for (ws, sig) in windows {
        let sv = sub_value(cues, sig.len(), *ws, offset, scale, frame);
        tot += psum(sig.iter().zip(&sv).map(|(x, y)| x * y));
        n += sig.len();
    }
    tot / n.max(1) as f64
}

fn tuple_cmp(a: &(f64, f64, f64), b: &(f64, f64, f64)) -> std::cmp::Ordering {
    a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal)
}

/// Best (offset, scale, confidence, details): coarse 1 s steps on 0.5 s frames for every scale, then the best three
/// refined at 0.1 s (the Python server's search when numpy isn't installed, which is how it ships).
pub fn find_offset(windows: &[(f64, Vec<f64>)], cues: &[(f64, f64)]) -> (f64, f64, f64, Map<String, Value>) {
    if cues.is_empty() || windows.is_empty() || !windows.iter().any(|w| !w.1.is_empty()) {
        let mut m = Map::new();
        m.insert("reason".into(), json!("nothing to compare"));
        return (0.0, 1.0, 0.0, m);
    }
    let down = |sig: &[f64]| -> Vec<f64> { sig.chunks(5).map(|c| psum(c.iter().copied()) / c.len() as f64).collect() };
    let coarse: Vec<(f64, Vec<f64>)> = windows.iter().map(|(ws, s)| (*ws, down(s))).collect();
    let mut cand = vec![];
    for sc in scales() {
        for o in -(OFFSET_RANGE as i64)..=(OFFSET_RANGE as i64) {
            cand.push((score(&coarse, cues, o as f64, sc, FRAME * 5.0), o as f64, sc));
        }
    }
    cand.sort_by(|a, b| tuple_cmp(b, a));
    let best_sc0 = cand[0].2;
    let curve: Vec<f64> = cand.iter().filter(|c| c.2 == best_sc0).map(|c| c.0).collect();
    let mut best: Option<(f64, f64, f64)> = None;
    for &(_, o, sc) in cand.iter().take(3) {
        for d in -12i64..=12 {
            let off = o + d as f64 * 0.1;
            let s = score(windows, cues, off, sc, FRAME);
            if best.map(|b| s > b.0).unwrap_or(true) {
                best = Some((s, off, sc));
            }
        }
    }
    let (best_score, best_off, best_sc) = best.unwrap_or((0.0, 0.0, 1.0));
    let mean = psum(curve.iter().copied()) / curve.len() as f64;
    let var = psum(curve.iter().map(|c| (c - mean).powi(2))) / curve.len() as f64;
    let sd = { let s = var.sqrt(); if s == 0.0 { 1e-9 } else { s } };
    let z = (best_score - mean) / sd;
    let mut conf = ((z - 3.0) / 5.0).clamp(0.0, 1.0);
    if best_score <= 0.0 {
        conf = conf.min(0.2);
    }
    let mut info = Map::new();
    info.insert("z".into(), json!(pyround(z, 2)));
    info.insert("score".into(), json!(pyround(best_score, 4)));
    (pyround(best_off, 2), pyround(best_sc, 6), pyround(conf, 3), info)
}

/// Run (or fetch cached) auto-sync: {offset, scale, confidence, method, seconds, ...}.
pub fn sync(ffmpeg: &Path, video: &Path, sub_text: &str, duration: f64, cache_file: &Path, file_key: &str, remote: bool) -> Result<Map<String, Value>, String> {
    let cues = parse_cues(sub_text);
    let inner = hex(Sha1::digest(sub_text.as_bytes()).as_slice());
    let key = hex(Sha1::digest(format!("{}|{}", file_key, inner).as_bytes()).as_slice());
    {
        let _g = CACHE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(Value::Object(hit)) = read_json(cache_file).get(&key) {
            let mut out = hit.clone();
            out.insert("cached".into(), json!(true));
            return Ok(out);
        }
    }
    let t0 = std::time::Instant::now();
    let mut res = Map::new();
    if cues.len() < 10 {
        res.insert("offset".into(), json!(0.0));
        res.insert("scale".into(), json!(1.0));
        res.insert("confidence".into(), json!(0.0));
        res.insert("method".into(), json!("none"));
        res.insert("reason".into(), json!("too few subtitle lines"));
    } else {
        let wins = audio_windows(ffmpeg, video, duration, !remote)?;
        let (off, sc, conf, info) = find_offset(&wins, &cues);
        let method = if conf < 0.05 { "none" } else if (sc - 1.0).abs() < 1e-6 { "audio" } else { "fps" };
        res.insert("offset".into(), json!(off));
        res.insert("scale".into(), json!(sc));
        res.insert("confidence".into(), json!(conf));
        res.insert("method".into(), json!(method));
        res.extend(info);
    }
    res.insert("seconds".into(), json!(pyround(t0.elapsed().as_secs_f64(), 2)));
    let _g = CACHE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let mut cache = match read_json(cache_file) {
        Value::Object(m) => m,
        _ => Map::new(),
    };
    cache.insert(key, Value::Object(res.clone()));
    if cache.len() > 500 {
        cache = cache.into_iter().skip(100).collect();
    }
    if let Some(dir) = cache_file.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let tmp = cache_file.with_extension("tmp");
    if std::fs::write(&tmp, Value::Object(cache).to_string()).is_ok() {
        let _ = std::fs::rename(&tmp, cache_file);
    }
    Ok(res)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cues_and_end() {
        let t = "1\n00:00:01,000 --> 00:00:04,000\nHi\n\n2\n00:00:05,5 --> 00:00:09,000\nYo\n";
        assert_eq!(parse_cues(t), vec![(1.0, 4.0), (5.5, 9.0)]);
        assert_eq!(last_cue_end(t), 9.0);
        assert_eq!(last_cue_end("nothing"), 0.0);
    }

    #[test]
    fn finds_a_known_shift() {
        // speech every few seconds; subtitles are the same pattern 3.7 s early
        let mut cues = vec![];
        let mut sig = vec![-2.0; 3000];
        let mut t = 5.0;
        let mut k = 0;
        while t < 280.0 {
            let len = 1.0 + (k % 4) as f64 * 0.7;
            for i in ((t / FRAME) as usize)..(((t + len) / FRAME) as usize) {
                sig[i] = 2.0;
            }
            cues.push((t - 3.7, t - 3.7 + len));
            t += len + 1.5 + (k % 3) as f64 * 1.3;
            k += 1;
        }
        // expected values: server/subsync.py find_offset without numpy (Python 3.13)
        let (off, sc, conf, info) = find_offset(&[(0.0, sig)], &cues);
        assert_eq!((off, sc, conf), (3.7, 1.0, 0.434));
        assert_eq!((info["z"].as_f64(), info["score"].as_f64()), (Some(5.17), Some(1.968)));
        let sig2: Vec<f64> = (0..2500).map(|i| ((i * 7919) % 23) as f64 / 11.0 - 1.0).collect();
        let (off, sc, conf, info) = find_offset(&[(0.0, sig2.clone()), (100.0, sig2[..700].to_vec())], &cues);
        assert_eq!((off, sc, conf), (38.1, 1.042709, 0.0));
        assert_eq!((info["z"].as_f64(), info["score"].as_f64()), (Some(1.79), Some(0.0076)));
    }

    #[test]
    fn rounding() {
        assert_eq!(pyround(0.125, 2), 0.12);
        assert_eq!(pyround(1.0427083333, 6), 1.042708);
    }
}
