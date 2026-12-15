//! Preview pictures for the progress bar ("trickplay"): while dragging or hovering the bar every player shows a
//! small rounded picture of that moment, so skimming through a film no longer means loading the video to see where
//! you are.
//!
//! One picture every [`INTERVAL`] seconds, [`TW`]×[`TH`], tiled [`COLS`]×[`ROWS`] into JPEG sheets kept in
//! data/previews/<file key>/ (the key changes when the file does). Made by one background worker, keyframes only
//! (`-skip_frame nokey`), so a 45-minute episode takes seconds, not minutes; asked for the first time a video is
//! opened, plus the next episode, so it is usually ready before anyone reaches for the bar.
//!
//!   GET /api/previews?v=<video>        → {ready:true, interval, cols, rows, w, h, count, sheets:[url…]}
//!                                          or {ready:false, pending} (and it gets queued)
//!   GET /api/previews/sheet?v=&n=      → sheet n (JPEG)
//!   GET /api/previews/tile?v=&i=       → picture i as raw premultiplied BGRA, corners already rounded
//!                                          (the Windows/Linux player draws it straight onto mpv's screen)
//!
//! Picture i covers i*interval … (i+1)*interval; it is sheet i / (cols*rows), column i % cols, row (i / cols) % rows.

use crate::http::Resp;
use crate::routes::Ctx;
use crate::util::quote;
use serde_json::{json, Value};
use std::collections::{HashSet, VecDeque};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::{Condvar, Mutex, OnceLock};
use std::time::Duration;

pub const INTERVAL: f64 = 10.0;
pub const COLS: u32 = 10;
pub const ROWS: u32 = 10;
pub const TW: u32 = 320;
pub const TH: u32 = 180;
/// corner radius of the rounded pictures (same as the clients draw: soft, like the rest of the app)
pub const RADIUS: u32 = 18;

struct Job {
    ffmpeg: PathBuf,
    ffprobe: Option<PathBuf>,
    data: PathBuf,
    file: PathBuf,
}

struct Queue {
    jobs: VecDeque<Job>,
    queued: HashSet<PathBuf>,
}

fn queue() -> &'static (Mutex<Queue>, Condvar) {
    static Q: OnceLock<(Mutex<Queue>, Condvar)> = OnceLock::new();
    Q.get_or_init(|| {
        std::thread::Builder::new()
            .name("previews".into())
            .spawn(worker)
            .ok();
        (Mutex::new(Queue { jobs: VecDeque::new(), queued: HashSet::new() }), Condvar::new())
    })
}

fn worker() {
    loop {
        let job = {
            let (m, cv) = queue();
            let mut q = m.lock().unwrap_or_else(|e| e.into_inner());
            loop {
                if let Some(j) = q.jobs.pop_front() {
                    break j;
                }
                q = cv.wait(q).unwrap_or_else(|e| e.into_inner());
            }
        };
        let _ = make(&job);
        let (m, _) = queue();
        m.lock().unwrap_or_else(|e| e.into_inner()).queued.remove(&job.file);
    }
}

fn dir_for(data: &Path, f: &Path) -> Option<PathBuf> {
    Some(data.join("previews").join(crate::media::file_key(f, "previews1")?))
}

/// The saved description of a finished set, if there is one.
fn info(data: &Path, f: &Path) -> Option<Value> {
    let d = dir_for(data, f)?;
    let v: Value = serde_json::from_slice(&std::fs::read(d.join("info.json")).ok()?).ok()?;
    if v.get("count").and_then(|c| c.as_u64()).unwrap_or(0) == 0 {
        return None;
    }
    Some(v)
}

fn failed(data: &Path, f: &Path) -> bool {
    dir_for(data, f).map(|d| d.join("failed").exists()).unwrap_or(true)
}

fn enqueue(job: Job) -> bool {
    let (m, cv) = queue();
    let mut q = m.lock().unwrap_or_else(|e| e.into_inner());
    if q.queued.contains(&job.file) {
        return true;
    }
    if q.jobs.len() >= 200 {
        return false;
    }
    q.queued.insert(job.file.clone());
    q.jobs.push_back(job);
    cv.notify_one();
    true
}

fn make(job: &Job) -> Option<()> {
    let d = dir_for(&job.data, &job.file)?;
    if info(&job.data, &job.file).is_some() {
        return Some(());
    }
    let dur = crate::media::duration(job.ffprobe.as_deref(), &job.data, &job.file);
    if dur <= 1.0 {
        let _ = std::fs::create_dir_all(&d);
        let _ = std::fs::write(d.join("failed"), b"no duration");
        return None;
    }
    let tmp = d.with_extension("tmp");
    let _ = std::fs::remove_dir_all(&tmp);
    std::fs::create_dir_all(&tmp).ok()?;
    let filter = format!(
        "fps=1/{iv},scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,tile={c}x{r}",
        iv = INTERVAL, w = TW, h = TH, c = COLS, r = ROWS
    );
    let mut cmd = Command::new(&job.ffmpeg);
    // keyframes only: a whole film in seconds (the picture for 10:00 is the keyframe nearest it, close enough for a
    // preview). Two threads so it never gets in the way of anyone watching.
    cmd.args(["-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "2", "-skip_frame", "nokey", "-i"])
        .arg(&job.file)
        .args(["-an", "-sn", "-dn", "-vf", &filter, "-fps_mode", "vfr", "-q:v", "6", "-threads", "2", "-y"])
        .arg(tmp.join("sheet_%03d.jpg"));
    let ok = crate::media::run_cmd(cmd, Duration::from_secs(45 * 60)).map(|r| r.0).unwrap_or(false);
    let mut sheets: Vec<String> = std::fs::read_dir(&tmp)
        .ok()?
        .filter_map(|e| e.ok().map(|e| e.file_name().to_string_lossy().to_string()))
        .filter(|n| n.starts_with("sheet_") && n.ends_with(".jpg"))
        .collect();
    sheets.sort();
    if !ok || sheets.is_empty() {
        let _ = std::fs::remove_dir_all(&tmp);
        let _ = std::fs::create_dir_all(&d);
        let _ = std::fs::write(d.join("failed"), b"ffmpeg");
        return None;
    }
    let per = (COLS * ROWS) as usize;
    let count = ((dur / INTERVAL).ceil() as usize).clamp(1, sheets.len() * per);
    let meta = json!({"interval": INTERVAL, "cols": COLS, "rows": ROWS, "w": TW, "h": TH, "radius": RADIUS,
                      "count": count, "sheets": sheets.len(), "duration": dur});
    std::fs::write(tmp.join("info.json"), serde_json::to_vec(&meta).ok()?).ok()?;
    let _ = std::fs::remove_dir_all(&d);
    std::fs::rename(&tmp, &d).ok()?;
    Some(())
}

/// Ask for the previews of `rel` (and of what plays after it) to be made, if they aren't yet.
pub fn want(c: &Ctx, rel: &str) {
    let Some((ffmpeg, ffprobe, data)) = c.app.lib.ffmpeg_tools() else { return };
    let Some(f) = c.app.lib.video(rel) else { return };
    if info(&data, &f).is_none() && !failed(&data, &f) {
        enqueue(Job { ffmpeg, ffprobe, data, file: f });
    }
}

fn answer(c: &Ctx, rel: &str) -> Value {
    let Some((ffmpeg, ffprobe, data)) = c.app.lib.ffmpeg_tools() else { return json!({"ready": false, "reason": "no ffmpeg"}) };
    let Some(f) = c.app.lib.video(rel) else { return json!({"ready": false, "reason": "unknown video"}) };
    if let Some(mut v) = info(&data, &f) {
        let n = v.get("sheets").and_then(|s| s.as_u64()).unwrap_or(0);
        let urls: Vec<String> = (0..n).map(|i| format!("/api/previews/sheet?v={}&n={}", quote(rel), i)).collect();
        v["sheets"] = json!(urls);
        v["ready"] = json!(true);
        return v;
    }
    if failed(&data, &f) {
        return json!({"ready": false, "reason": "couldn't make previews for this file"});
    }
    let queued = enqueue(Job { ffmpeg, ffprobe, data, file: f });
    json!({"ready": false, "pending": queued})
}

/// one picture as raw premultiplied BGRA with rounded corners, cut out of its sheet
fn tile(data: &Path, ffmpeg: &Path, f: &Path, i: usize) -> Option<Vec<u8>> {
    let d = dir_for(data, f)?;
    let v = info(data, f)?;
    let count = v.get("count").and_then(|c| c.as_u64()).unwrap_or(0) as usize;
    let i = i.min(count.saturating_sub(1));
    let per = (COLS * ROWS) as usize;
    let sheet = d.join(format!("sheet_{:03}.jpg", i / per + 1));
    let k = i % per;
    let (x, y) = ((k as u32 % COLS) * TW, (k as u32 / COLS) * TH);
    let cache = d.join(format!("tile_{}.bgra", i));
    if let Ok(b) = std::fs::read(&cache) {
        if b.len() == (TW * TH * 4) as usize {
            return Some(b);
        }
    }
    // alpha: 1 inside the rounded rectangle, a one-pixel soft edge on the corners; colours premultiplied
    let r = RADIUS as f64;
    let dx = format!("max(max({r}-X,X-(W-1-{r})),0)", r = r);
    let dy = format!("max(max({r}-Y,Y-(H-1-{r})),0)", r = r);
    let a = format!("clip({r}+0.5-hypot({dx},{dy}),0,1)", r = r, dx = dx, dy = dy);
    let vf = format!(
        "crop={w}:{h}:{x}:{y},format=rgba,geq=r='r(X,Y)*{a}':g='g(X,Y)*{a}':b='b(X,Y)*{a}':a='255*{a}'",
        w = TW, h = TH, x = x, y = y, a = a
    );
    let mut cmd = Command::new(ffmpeg);
    cmd.args(["-hide_banner", "-loglevel", "error", "-nostdin", "-i"])
        .arg(&sheet)
        .args(["-vf", &vf, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgra", "pipe:1"]);
    let (ok, out) = crate::media::run_cmd(cmd, Duration::from_secs(20))?;
    if !ok || out.len() != (TW * TH * 4) as usize {
        return None;
    }
    let _ = std::fs::write(&cache, &out);
    Some(out)
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if !c.get() || !c.path.starts_with("/api/previews") {
        return None;
    }
    let rel = c.q("v");
    if rel.is_empty() {
        return Some(Resp::error(400, "Which video?"));
    }
    match c.path {
        "/api/previews" => {
            let v = answer(c, &rel);
            // the next episode too, so its previews are ready by the time it plays
            let next = c.q("next");
            if !next.is_empty() {
                want(c, &next);
            }
            Some(Resp::json(&v, 200))
        }
        "/api/previews/sheet" => {
            let (Some((_, _, data)), Some(f)) = (c.app.lib.ffmpeg_tools(), c.app.lib.video(&rel)) else {
                return Some(Resp::error(404, "No previews"));
            };
            let n: usize = c.q("n").parse().unwrap_or(usize::MAX);
            let file = dir_for(&data, &f).map(|d| d.join(format!("sheet_{:03}.jpg", n.saturating_add(1))));
            Some(match file {
                Some(p) if n != usize::MAX && p.is_file() => Resp::file(p, true),
                _ => Resp::error(404, "No previews"),
            })
        }
        "/api/previews/tile" => {
            let (Some((ffmpeg, _, data)), Some(f)) = (c.app.lib.ffmpeg_tools(), c.app.lib.video(&rel)) else {
                return Some(Resp::error(404, "No previews"));
            };
            let i: usize = c.q("i").parse().unwrap_or(0);
            Some(match tile(&data, &ffmpeg, &f, i) {
                Some(b) => Resp::bytes(b, "application/octet-stream")
                    .with_header("X-Preview-Size", &format!("{}x{}", TW, TH))
                    .with_header("Cache-Control", "private, max-age=86400"),
                None => Resp::error(404, "No previews"),
            })
        }
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn makes_sheets_for_a_real_video() {
        let Some(ffmpeg) = which("ffmpeg") else { return };
        let dir = std::env::temp_dir().join(format!("nimbus-previews-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let film = dir.join("film.mp4");
        let ok = Command::new(&ffmpeg)
            .args(["-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=24", "-t", "65",
                   "-g", "48", "-pix_fmt", "yuv420p", "-y"])
            .arg(&film)
            .status()
            .map(|s| s.success())
            .unwrap_or(false);
        if !ok {
            return;
        }
        let job = Job { ffmpeg: ffmpeg.clone(), ffprobe: which("ffprobe"), data: dir.clone(), file: film.clone() };
        make(&job).expect("previews made");
        let v = info(&dir, &film).expect("info saved");
        assert_eq!(v["count"], json!(7), "65 s at one every 10 s");
        assert_eq!(v["sheets"], json!(1));
        let t = tile(&dir, &ffmpeg, &film, 3).expect("a tile");
        assert_eq!(t.len(), (TW * TH * 4) as usize);
        assert_eq!(t[3], 0, "the top-left corner is rounded off (transparent)");
        let mid = (((TH / 2) * TW + TW / 2) * 4 + 3) as usize;
        assert_eq!(t[mid], 255, "the middle is solid");
        let _ = std::fs::remove_dir_all(&dir);
    }

    fn which(name: &str) -> Option<PathBuf> {
        std::env::var_os("PATH")?.to_str()?.split(':').map(|d| Path::new(d).join(name)).find(|p| p.is_file())
    }
}
