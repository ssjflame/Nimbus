//! The old browser conversion: `GET /api/stream?v=…&start=…&audio=…&vc=1&ac=1&sid=…` pipes one ffmpeg's fragmented
//! MP4 straight to the client (the Python server's `stream_video`). The newer per-quality HLS streams live in
//! transcode.rs; this one is still what `/api/play` plans point at ("remux" / "transcode" modes).
use crate::http::Resp;
use serde_json::Value;
use std::collections::HashMap;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

const MAX_STREAMS: usize = 4;

type Proc = Arc<Mutex<Child>>;

/// sid -> ffmpeg, oldest first (the Python dict's order: a fifth viewer stops the oldest)
fn streams() -> &'static Mutex<Vec<(String, Proc)>> {
    static S: OnceLock<Mutex<Vec<(String, Proc)>>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(Vec::new()))
}

fn kf_cache() -> &'static Mutex<HashMap<(String, i64), f64>> {
    static S: OnceLock<Mutex<HashMap<(String, i64), f64>>> = OnceLock::new();
    S.get_or_init(|| Mutex::new(HashMap::new()))
}

fn lock<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

fn kill(p: &Proc) {
    let mut c = lock(p);
    let _ = c.kill();
    let _ = c.wait();
}

/// Stop the stream with this id, if one is running.
pub fn stop_stream(sid: &str) {
    let old = {
        let mut s = lock(streams());
        match s.iter().position(|(k, _)| k == sid) {
            Some(i) => Some(s.remove(i).1),
            None => None,
        }
    };
    if let Some(p) = old {
        kill(&p);
    }
}

/// true while an old-style conversion is running (bar scans wait for these, like the Python scanner)
pub fn busy() -> bool {
    !lock(streams()).is_empty()
}

/// ffmpeg's stdout as a `Read`. Dropped when the client hangs up or the film ends: ffmpeg is killed and forgotten.
struct Pipe {
    sid: String,
    proc: Proc,
    out: Option<std::process::ChildStdout>,
}

impl Read for Pipe {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        match self.out.as_mut() {
            Some(o) => o.read(buf),
            None => Ok(0),
        }
    }
}

impl Drop for Pipe {
    fn drop(&mut self) {
        self.out.take();
        kill(&self.proc);
        let mut s = lock(streams());
        if let Some(i) = s.iter().position(|(k, p)| k == &self.sid && Arc::ptr_eq(p, &self.proc)) {
            s.remove(i);
        }
    }
}

fn num(v: Option<&Value>) -> f64 {
    match v {
        Some(Value::Number(n)) => n.as_f64().unwrap_or(0.0),
        Some(Value::String(s)) => s.trim().parse().unwrap_or(0.0),
        _ => 0.0,
    }
}

/// Python's float(): what the page sends is plain decimals; "nan"/"inf" parse too and are refused by the caller.
fn py_float(s: &str) -> Option<f64> {
    let t = s.trim();
    if t.is_empty() {
        return None;
    }
    t.replace('_', "").parse::<f64>().ok()
}

/// Python's int() for the ?audio= value.
fn py_int(s: &str) -> Option<i64> {
    let t = s.trim();
    let digits = t.strip_prefix('+').or_else(|| t.strip_prefix('-')).unwrap_or(t);
    if digits.is_empty() || !digits.chars().all(|c| c.is_ascii_digit() || c == '_') {
        return None;
    }
    t.replace('_', "").parse().ok()
}

fn run_text(mut cmd: Command, limit: Duration) -> Result<String, ()> {
    cmd.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null());
    let mut child = cmd.spawn().map_err(|_| ())?;
    let mut out = child.stdout.take().ok_or(())?;
    let reader = std::thread::spawn(move || {
        let mut s = String::new();
        let _ = out.read_to_string(&mut s);
        s
    });
    let t0 = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) => {
                if t0.elapsed() > limit {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err(()); // timeout
                }
                std::thread::sleep(Duration::from_millis(15));
            }
            Err(_) => break,
        }
    }
    Ok(reader.join().unwrap_or_default())
}

/// Copied video can only start on a keyframe: the last one at or before `t` (seconds from the film's start).
fn keyframe_before(ffprobe: Option<&PathBuf>, f: &Path, t: f64, p: &Value) -> Option<f64> {
    let Some(ffprobe) = ffprobe else { return Some(0.0) };
    if t <= 0.3 {
        return Some(0.0);
    }
    let st0 = num(p.get("start"));
    let at = t + st0;
    let ck = crate::media::file_key(f, "kf").map(|k| (k, (t * 10.0).round() as i64));
    if let Some(k) = &ck {
        if let Some(v) = lock(kf_cache()).get(k) {
            return Some(*v);
        }
    }
    // Err(()) = ffprobe timed out; Ok(None) = no keyframe in the window
    let scan = |back: f64| -> Result<Option<f64>, ()> {
        let mut cmd = Command::new(ffprobe);
        cmd.args(["-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,dts_time,flags", "-read_intervals"])
            .arg(format!("{:.3}%{:.3}", (at - back).max(0.0), at + 0.05))
            .args(["-of", "csv=p=0"])
            .arg(f);
        let text = run_text(cmd, Duration::from_secs(40))?;
        let mut best: Option<f64> = None;
        for line in text.lines() {
            let parts: Vec<&str> = line.split(',').collect();
            if parts.len() < 3 || !parts[2].contains('K') {
                continue;
            }
            let src = if parts[0].is_empty() || parts[0] == "N/A" { parts[1] } else { parts[0] };
            let Ok(pt) = src.trim().parse::<f64>() else { continue };
            if pt <= at + 0.001 && best.map(|b| pt > b).unwrap_or(true) {
                best = Some(pt);
            }
        }
        Ok(best)
    };
    let mut best = scan(12.0);
    if matches!(best, Ok(None)) {
        best = scan(32.0);
    }
    let best = match best {
        Ok(Some(b)) => b,
        _ => return None,
    };
    let out = (best - st0).max(0.0);
    if let Some(k) = ck {
        let mut c = lock(kf_cache());
        if c.len() > 4000 {
            c.clear();
        }
        c.insert(k, out);
    }
    Some(out)
}

/// The Python server's STREAM_SIZES: ?q=<size> shrinks the fMP4 stream (web players without HLS).
/// (max width, hardware bitrate, hardware max, x264 crf, x264 max, x264 buffer, audio bitrate)
fn stream_size(q: Option<&str>) -> Option<(u32, &'static str, &'static str, &'static str, &'static str, &'static str, &'static str)> {
    match q? {
        "1080p" => Some((1920, "7M", "9M", "21", "9M", "18M", "192k")),
        "720p" => Some((1280, "3M", "3500k", "23", "3500k", "7M", "160k")),
        "480p" => Some((854, "1100k", "1400k", "24", "1400k", "2800k", "128k")),
        "saver" => Some((1280, "1200k", "1400k", "27", "1400k", "2800k", "96k")),
        _ => None,
    }
}

/// The Python server's ffmpeg_stream_cmd, argument for argument.
fn stream_args(f: &Path, start: f64, audio_idx: Option<i64>, vcopy: bool, acopy: bool, p: &Value, hw: bool) -> Vec<std::ffi::OsString> {
    stream_args_sized(f, start, audio_idx, vcopy, acopy, p, hw, None)
}

#[allow(clippy::too_many_arguments)]
fn stream_args_sized(f: &Path, start: f64, audio_idx: Option<i64>, vcopy: bool, acopy: bool, p: &Value, hw: bool, size: Option<&str>) -> Vec<std::ffi::OsString> {
    let sized = stream_size(size);
    let (w, hb, hm, crf, sm, sb, ab) = sized.unwrap_or((1920, "7M", "9M", "21", "9M", "18M", "192k"));
    let vcopy = vcopy && sized.is_none();
    let acopy = acopy && sized.is_none();
    let mut a: Vec<std::ffi::OsString> = Vec::new();
    let mut add = |xs: &[&str]| {
        for x in xs {
            a.push((*x).into());
        }
    };
    add(&["-hide_banner", "-loglevel", "error", "-nostdin"]);
    if start > 0.0005 {
        add(&["-ss", &format!("{:.6}", start)]);
    }
    add(&["-i"]);
    a.push(f.as_os_str().to_os_string());
    let mut add = |xs: &[&str]| {
        for x in xs {
            a.push((*x).into());
        }
    };
    add(&["-map", "0:v:0"]);
    if let Some(i) = audio_idx {
        add(&["-map", &format!("0:a:{}", i)]);
    }
    if vcopy {
        add(&["-c:v", "copy"]);
        if p.get("video").and_then(|v| v.get("codec")).and_then(|c| c.as_str()) == Some("hevc") {
            add(&["-tag:v", "hvc1"]);
        }
    } else {
        let vf = format!("scale='min({},iw)':-2,format=yuv420p", w);
        let vf = vf.as_str();
        if hw {
            add(&["-vf", vf, "-c:v", "h264_videotoolbox", "-b:v", hb, "-maxrate", hm, "-profile:v", "high", "-allow_sw", "1", "-g", "48"]);
        } else {
            add(&[
                "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-maxrate", sm, "-bufsize", sb, "-profile:v", "high",
                "-level", "4.1", "-g", "48", "-keyint_min", "24",
            ]);
        }
    }
    if audio_idx.is_some() {
        if acopy {
            add(&["-c:a", "copy"]);
        } else {
            add(&["-c:a", "aac", "-ac", "2", "-b:a", ab]);
        }
    }
    add(&[
        "-sn", "-dn", "-map_metadata", "-1", "-f", "mp4", "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-frag_duration",
        "2000000", "pipe:1",
    ]);
    a
}

fn stream_video(c: &crate::routes::Ctx) -> Resp {
    let qs = crate::util::parse_qs(c.query, false);
    let first = |k: &str| qs.get(k).and_then(|v| v.first()).map(|x| x.as_str());
    let tc = crate::transcode::get(&c.app.data, &c.app.config);
    let f = match (tc.ffmpeg_path(), c.app.lib.resolve(first("v").unwrap_or(""))) {
        (Some(_), Some(f)) if crate::library::is_video(&f) => f,
        _ => return Resp::error(404, "Can't stream that"),
    };
    let Some(ffmpeg) = tc.ffmpeg_path() else { return Resp::error(404, "Can't stream that") };
    let Some(p) = tc.probe(&f) else { return Resp::error(415, "Couldn't read that file") };
    let audio_list_len = p.get("audio").and_then(|a| a.as_array()).map(|a| a.len()).unwrap_or(0);
    let start = match first("start") {
        None | Some("") => 0.0,
        Some(s) => match py_float(s) {
            Some(x) => x,
            None => return Resp::error(400, "Bad start/audio value"),
        },
    };
    let mut audio_idx: Option<i64> = None;
    if audio_list_len > 0 {
        audio_idx = match first("audio") {
            None | Some("") | Some("null") => crate::playinfo::default_audio(&p, None),
            Some(a) => match py_int(a) {
                Some(i) => Some(i),
                None => return Resp::error(400, "Bad start/audio value"),
            },
        };
    }
    if !start.is_finite() {
        return Resp::error(400, "Bad start value");
    }
    let dur = match num(p.get("duration")) {
        d if d > 0.0 => d,
        _ => 1e9,
    };
    let start = start.min(dur).max(0.0);
    if let Some(i) = audio_idx {
        audio_idx = Some(i.min(audio_list_len as i64 - 1).max(0));
    }
    let mut sid: String = first("sid").unwrap_or("").chars().filter(|ch| ch.is_ascii_alphanumeric()).take(40).collect();
    if sid.is_empty() {
        sid = "x".into();
    }
    let size = first("q").filter(|q| stream_size(Some(q)).is_some());
    let vcopy = first("vc") == Some("1") && size.is_none();
    let mut real_start = start;
    if vcopy && p.get("video").map(|v| v.is_object()).unwrap_or(false) && start > 0.3 {
        // copied video can only start on a keyframe: restart there
        real_start = keyframe_before(tc.ffprobe_path().as_ref(), &f, start, &p).unwrap_or(start);
    }
    let hw = !vcopy && tc.has_videotoolbox();
    let args = stream_args_sized(&f, real_start + if vcopy && real_start > 0.0 { 0.001 } else { 0.0 }, audio_idx, vcopy, first("ac") == Some("1"), &p, hw, size);
    stop_stream(&sid);
    let (proc, out) = {
        let mut s = lock(streams());
        while s.len() >= MAX_STREAMS {
            // too many viewers / tabs: stop the oldest
            let (_, old) = s.remove(0);
            kill(&old);
        }
        let mut child = match Command::new(&ffmpeg).args(&args).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn() {
            Ok(ch) => ch,
            Err(_) => return Resp::error(404, "Can't stream that"),
        };
        let out = child.stdout.take();
        let proc: Proc = Arc::new(Mutex::new(child));
        s.push((sid.clone(), proc.clone()));
        (proc, out)
    };
    Resp::stream(Box::new(Pipe { sid, proc, out }), "video/mp4")
        .with_header("X-Stream-Start", &format!("{:.6}", real_start))
        .with_header("Access-Control-Expose-Headers", "X-Stream-Start")
}

/// Plugged into routes::dispatch.
pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if c.get() && c.path == "/api/stream" {
        return Some(stream_video(c));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn strs(a: Vec<std::ffi::OsString>) -> Vec<String> {
        a.into_iter().map(|x| x.to_string_lossy().to_string()).collect()
    }

    #[test]
    fn copy_command_matches_python() {
        let p = json!({"video": {"codec": "hevc"}});
        let got = strs(stream_args(Path::new("/x/film.mkv"), 12.5, Some(1), true, true, &p, false));
        let want = "-hide_banner -loglevel error -nostdin -ss 12.500000 -i /x/film.mkv -map 0:v:0 -map 0:a:1 -c:v copy -tag:v hvc1 -c:a copy -sn -dn -map_metadata -1 -f mp4 -movflags frag_keyframe+empty_moov+default_base_moof -frag_duration 2000000 pipe:1";
        assert_eq!(got.join(" "), want);
    }

    #[test]
    fn transcode_command_matches_python() {
        let p = json!({"video": {"codec": "h264"}});
        let got = strs(stream_args(Path::new("f.mkv"), 0.0, None, false, false, &p, false));
        let want = "-hide_banner -loglevel error -nostdin -i f.mkv -map 0:v:0 -vf scale='min(1920,iw)':-2,format=yuv420p -c:v libx264 -preset veryfast -crf 21 -maxrate 9M -bufsize 18M -profile:v high -level 4.1 -g 48 -keyint_min 24 -sn -dn -map_metadata -1 -f mp4 -movflags frag_keyframe+empty_moov+default_base_moof -frag_duration 2000000 pipe:1";
        assert_eq!(got.join(" "), want);
        let hw = strs(stream_args(Path::new("f.mkv"), 0.0, Some(0), false, false, &p, true)).join(" ");
        assert!(hw.contains("-c:v h264_videotoolbox -b:v 7M -maxrate 9M -profile:v high -allow_sw 1 -g 48 -c:a aac -ac 2 -b:a 192k"));
    }

    #[test]
    fn sized_command_matches_python() {
        let p = json!({"video": {"codec": "h264"}});
        let got = strs(stream_args_sized(Path::new("f.mkv"), 0.0, Some(0), true, true, &p, false, Some("720p"))).join(" ");
        assert!(got.contains("-vf scale='min(1280,iw)':-2,format=yuv420p -c:v libx264 -preset veryfast -crf 23 -maxrate 3500k -bufsize 7M"));
        assert!(got.contains("-c:a aac -ac 2 -b:a 160k"));
        assert!(!got.contains("-c:v copy"));
    }

    #[test]
    fn number_parsing_follows_python() {
        assert_eq!(py_float(" 12.5 "), Some(12.5));
        assert_eq!(py_float("abc"), None);
        assert!(py_float("nan").map(|x| x.is_nan()).unwrap_or(false));
        assert_eq!(py_int("2"), Some(2));
        assert_eq!(py_int("-1"), Some(-1));
        assert_eq!(py_int("1.5"), None);
        assert_eq!(py_int(""), None);
    }
}
