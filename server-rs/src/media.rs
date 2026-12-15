//! ffmpeg helpers that share the Python server's caches (data/thumbs, data/subcache, data/probe):
//! episode/film thumbnails, embedded subtitle tracks as WebVTT, and the frame-rate fix for subtitle timings.
use crate::util::{hex, read_json};
use regex::Regex;
use sha1::{Digest, Sha1};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant, UNIX_EPOCH};

fn secs(h: &str, m: &str, s: &str, ms: &str) -> f64 {
    let n = |x: &str| x.parse::<f64>().unwrap_or(0.0);
    let ms3 = format!("{:0<3}", ms);
    n(h) * 3600.0 + n(m) * 60.0 + n(s) + n(&ms3) / 1000.0
}

fn stamp(t: f64, sep: &str) -> String {
    let t = t.max(0.0);
    let h = (t / 3600.0).floor();
    let m = ((t % 3600.0) / 60.0).floor();
    let s = t - h * 3600.0 - m * 60.0;
    let mut whole = s.floor() as i64;
    let mut ms = ((s - whole as f64) * 1000.0).round_ties_even() as i64;
    if ms == 1000 {
        whole += 1;
        ms = 0;
    }
    format!("{:02}:{:02}:{:02}{}{:03}", h as i64, m as i64, whole, sep, ms)
}

/// Multiply every SRT/VTT timestamp by `scale` (frame-rate fix from auto-sync). Same output as subsync.scale_text.
pub fn scale_text(text: &str, scale: f64) -> String {
    if (scale - 1.0).abs() < 1e-6 {
        return text.to_string();
    }
    static TS: OnceLock<Regex> = OnceLock::new();
    let re = TS.get_or_init(|| Regex::new(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})").expect("regex"));
    re.replace_all(text, |c: &regex::Captures| {
        let g = |i: usize| c.get(i).map(|m| m.as_str()).unwrap_or("");
        let sep = if g(0).split("-->").next().unwrap_or("").contains(',') { "," } else { "." };
        let a = secs(g(1), g(2), g(3), g(4)) * scale;
        let b = secs(g(5), g(6), g(7), g(8)) * scale;
        format!("{} --> {}", stamp(a, sep), stamp(b, sep))
    })
    .into_owned()
}

/// The Python server's _file_key: one cache entry per version of a file (path, size, whole-second mtime).
pub fn file_key(f: &Path, extra: &str) -> Option<String> {
    let st = f.metadata().ok()?;
    let real = f.canonicalize().ok()?;
    let mt = st.modified().ok()?.duration_since(UNIX_EPOCH).ok()?.as_secs();
    Some(hex(Sha1::digest(format!("{}|{}|{}|{}", real.to_string_lossy(), st.len(), mt, extra).as_bytes()).as_slice()))
}

/// [`run`] for the other modules (previews)
pub fn run_cmd(cmd: Command, limit: Duration) -> Option<(bool, Vec<u8>)> {
    run(cmd, limit)
}

/// Run a command, giving up (and killing it) after `limit`.
fn run(mut cmd: Command, limit: Duration) -> Option<(bool, Vec<u8>)> {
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
            Ok(Some(st)) => return Some((st.success(), reader.join().unwrap_or_default())),
            Ok(None) if t0.elapsed() > limit => {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
            Ok(None) => std::thread::sleep(Duration::from_millis(40)),
            Err(_) => return None,
        }
    }
}

pub fn duration(ffprobe: Option<&Path>, data: &Path, f: &Path) -> f64 {
    if let Some(k) = file_key(f, "") {
        let cached = read_json(&data.join("probe").join(format!("{}.json", k)));
        if let Some(d) = cached.get("duration").and_then(|v| v.as_f64()) {
            return d;
        }
    }
    let Some(ffprobe) = ffprobe else { return 0.0 };
    let mut cmd = Command::new(ffprobe);
    cmd.args(["-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1"]).arg(f);
    run(cmd, Duration::from_secs(180)).and_then(|(_, out)| String::from_utf8_lossy(&out).trim().parse::<f64>().ok()).unwrap_or(0.0)
}

static THUMBS: Mutex<()> = Mutex::new(());
static SUBS: Mutex<()> = Mutex::new(());

/// A still from a video (640 or 1280 wide), made once per file version. None when it can't be made.
pub fn make_thumb(ffmpeg: &Path, ffprobe: Option<&Path>, data: &Path, f: &Path, width: i64) -> Option<PathBuf> {
    let width = if width > 640 { 1280 } else { 640 };
    let dir = data.join("thumbs");
    let key = file_key(f, &format!("thumb{}", width))?;
    let out = dir.join(format!("{}.jpg", key));
    let ready = |p: &Path| p.metadata().map(|m| m.len() > 0).unwrap_or(false);
    if ready(&out) {
        return Some(out);
    }
    let _guard = THUMBS.lock().unwrap_or_else(|e| e.into_inner());
    if ready(&out) {
        return Some(out);
    }
    let dur = duration(ffprobe, data, f);
    let t = if dur > 60.0 { dur * 0.18 } else { dur * 0.3 };
    std::fs::create_dir_all(&dir).ok()?;
    let tmp = dir.join(format!("{}.tmp.jpg", key));
    let mut cmd = Command::new(ffmpeg);
    cmd.args(["-hide_banner", "-loglevel", "error", "-nostdin", "-ss", &format!("{:.2}", t), "-i"]).arg(f);
    cmd.args(["-vf", &format!("thumbnail=40,scale={}:-2", width), "-frames:v", "1", "-q:v", "4", "-y"]).arg(&tmp);
    let mut ok = run(cmd, Duration::from_secs(120)).map(|r| r.0).unwrap_or(false);
    if !ok || !tmp.exists() {
        // no picture at that point (a subtitle/audio track longer than the video, or a .ts that won't decode
        // after a seek): take one from the start instead, like server.py
        let mut cmd = Command::new(ffmpeg);
        cmd.args(["-hide_banner", "-loglevel", "error", "-nostdin", "-i"]).arg(f);
        cmd.args(["-vf", &format!("thumbnail=10,scale={}:-2", width), "-frames:v", "1", "-q:v", "4", "-y"]).arg(&tmp);
        ok = run(cmd, Duration::from_secs(120)).map(|r| r.0).unwrap_or(false);
    }
    if !ok || !tmp.exists() {
        let _ = std::fs::remove_file(&tmp);
        return None;
    }
    std::fs::rename(&tmp, &out).ok()?;
    Some(out)
}

/// Text subtitle track number `idx` inside a video, as a WebVTT file in data/subcache.
pub fn extract_sub(ffmpeg: &Path, data: &Path, f: &Path, idx: i64) -> Result<PathBuf, String> {
    let dir = data.join("subcache");
    let key = file_key(f, &format!("sub{}", idx)).ok_or("Unknown video")?;
    let out = dir.join(format!("{}.vtt", key));
    if out.exists() {
        return Ok(out);
    }
    let _guard = SUBS.lock().unwrap_or_else(|e| e.into_inner());
    if out.exists() {
        return Ok(out);
    }
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let tmp = dir.join(format!("{}.tmp.vtt", key));
    let mut cmd = Command::new(ffmpeg);
    cmd.args(["-hide_banner", "-loglevel", "error", "-nostdin", "-i"]).arg(f);
    cmd.args(["-map", &format!("0:s:{}", idx), "-f", "webvtt", "-y"]).arg(&tmp);
    let ok = run(cmd, Duration::from_secs(900)).map(|r| r.0).unwrap_or(false);
    if !ok || !tmp.exists() {
        let _ = std::fs::remove_file(&tmp);
        return Err("Couldn't read that subtitle track".into());
    }
    std::fs::rename(&tmp, &out).map_err(|e| e.to_string())?;
    Ok(out)
}


// ---- HTTP endpoints (plugged in through routes.rs) ----

pub fn endpoints(c: &crate::routes::Ctx) -> Option<crate::http::Resp> {
    if !(c.get() && (matches!(c.path, "/api/thumb" | "/api/subs/list" | "/api/subtrack") || c.path.starts_with("/media/") || c.path.starts_with("/subs/"))) {
        return None;
    }
    Some(crate::routes::ok(endpoints_inner(c)))
}

#[allow(unused_variables, clippy::all)]
fn endpoints_inner(c: &crate::routes::Ctx) -> Result<crate::http::Resp, String> {
    #[allow(unused_imports)]
    use crate::util::*;
    #[allow(unused_imports)]
    use serde_json::{json, Value};
    use crate::http::Resp;
    let (app, req, a, path, can_manage) = (c.app, c.req, c.a, c.path, c.can_manage);
    let (owner, p) = (c.owner.clone(), c.p.clone());
    if c.get() {
        if path == "/api/thumb" {
            let w = crate::util::qs_first(&req.query, "w");
            let width = if !w.is_empty() && w.chars().all(|c| c.is_ascii_digit()) { w.parse().unwrap_or(640) } else { 640 };
            return Ok(match app.lib.make_thumb(&crate::util::qs_first(&req.query, "v"), width) {
                Some(f) => Resp::file(f, true),
                None => Resp::error(404, "No thumbnail"),
            });
        }
        if path == "/api/subs/list" {
            // subtitle files kept next to a video (the native player's fresh copy)
            return Ok(Resp::json(&json!({"subtitles": app.lib.subtitles_list(&crate::util::qs_first(&req.query, "video"))}), 200));
        }
        if path == "/api/subtrack" {
            let v = crate::util::qs_first(&req.query, "v");
            let i = crate::util::qs_first(&req.query, "i");
            let idx: i64 = if i.is_empty() {
                0
            } else {
                match i.trim().parse() {
                    Ok(n) => n,
                    Err(_) => return Ok(Resp::error(404, "Unknown subtitle track")), // the Python server answers 404 here too
                }
            };
            return Ok(match app.lib.extract_sub(&v, idx) {
                Ok(f) => {
                    let raw = std::fs::read(&f).map_err(|e| e.to_string())?;
                    match app.lib.sub_scale(&format!("embedded/{}#{}", v, idx)) {
                        Some(sc) => Resp::bytes(scale_text(&String::from_utf8_lossy(&raw), sc).into_bytes(), "text/vtt; charset=utf-8"),
                        None => Resp::bytes(raw, "text/vtt; charset=utf-8"),
                    }
                }
                Err(e) => Resp::error(404, &e),
            });
        }
        if let Some(rel) = path.strip_prefix("/media/") {
            return Ok(match app.lib.resolve(rel) {
                Some(f) if f.is_file() && media_served(&f) => {
                    let cache = crate::library::is_video_ext(&f);
                    let ext = f.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default();
                    // subtitles are text: never rendered as a page on this server's origin
                    let shown = cache || !matches!(ext.as_str(), "vtt" | "srt" | "ass" | "ssa");
                    let r = Resp::file(f, cache).with_header("Content-Security-Policy", "sandbox; default-src 'none'");
                    if shown { r } else { r.with_header("Content-Type", "application/octet-stream").with_header("Content-Disposition", "attachment") }
                }
                _ => Resp::error(404, "Not found"),
            });
        }
        if let Some(rel) = path.strip_prefix("/subs/") {
            return Ok(match app.lib.resolve(rel) {
                Some(f) if f.is_file() && sub_served(&f) => {
                    let raw = std::fs::read(&f).map_err(|e| e.to_string())?;
                    // older .srt files are often Windows-1252 / UTF-16, not UTF-8 (server.py decode_sub)
                    let mut text = crate::subs::decode_sub(&raw).replace("\r\n", "\n").replace('\r', "\n");
                    if let Some(sc) = app.lib.sub_scale(rel.trim_start_matches('/')) {
                        text = scale_text(&text, sc);   // frame-rate fix from auto-sync (the offset is applied by the player)
                    }
                    if f.extension().map(|e| e.to_string_lossy().to_lowercase()) == Some("srt".to_string()) {
                        text = crate::library::srt_to_vtt(&text);
                    }
                    Resp::bytes(text.into_bytes(), "text/vtt; charset=utf-8")
                }
                _ => Resp::error(404, "Not found"),
            });
        }
    }
    Err("Unknown endpoint".into())
}

/// What /media/ hands out (server.py MEDIA_SERVE_EXT): a library folder can be any folder on this computer, so
/// everything else in it (documents, keys, an .html that came with a download) stays private even to viewers.
fn media_served(f: &std::path::Path) -> bool {
    let ext = f.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default();
    crate::library::is_video_ext(f) || matches!(ext.as_str(),
        "mp3" | "m4a" | "aac" | "flac" | "ogg" | "opus" | "wav" | "mka"
        | "jpg" | "jpeg" | "png" | "webp" | "gif" | "avif" | "bmp" | "vtt" | "srt" | "ass" | "ssa")
}

/// /subs/ reads the whole file: subtitle files only, never bigger than 16 MB (server.py SUB_SERVE_EXT / SUB_SERVE_MAX).
fn sub_served(f: &std::path::Path) -> bool {
    let ext = f.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default();
    matches!(ext.as_str(), "vtt" | "srt" | "ass" | "ssa") && f.metadata().map(|m| m.len() <= 16 * 1024 * 1024).unwrap_or(false)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn timestamps_scale_like_python() {
        // expected values from server/subsync.py scale_text
        assert_eq!(scale_text("1\n00:00:10,000 --> 00:00:12,500\nHi\n", 1.04271), "1\n00:00:10,427 --> 00:00:13,034\nHi\n");
        assert_eq!(scale_text("00:59.5 --> 01:00:00.250", 0.959), "00:00:57.060 --> 00:57:32.640");
        assert_eq!(scale_text("00:00:01,000 --> 00:00:02,000", 1.0), "00:00:01,000 --> 00:00:02,000");
    }
}
