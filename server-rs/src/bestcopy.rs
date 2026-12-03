//! Two files for the same episode or film (a season pack that re-downloads episodes you had, a copy on Drive and one
//! here): which one is better. One ranking for the library (which copy plays), Tidy, Storage copy/move and finished
//! downloads, read from the file name with the same release-name rules as Prowlarr results (reltags), then size.
//! Owner setting "Keep only the best copy of each episode" (config `bestCopyOnly`, on by default): when on, the worse
//! copy goes to the Trash (or a `.nimbus-replaced` folder where there is no Trash), never deleted for good.
use crate::http::Resp;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

/// Higher is better, compared field by field: resolution, source, HDR, efficient codec at the same resolution,
/// audio, then size (a bigger file of the same kind usually has the higher bitrate).
pub type Score = (u8, u8, u8, u8, u8, u64);

fn has(v: &Value, key: &str, label: &str) -> bool {
    v.get(key).and_then(|a| a.as_array()).map(|a| a.iter().any(|x| x.as_str() == Some(label))).unwrap_or(false)
}

pub fn score(name: &str, size: u64) -> Score {
    let t = crate::reltags::tags(name);
    let res = if has(&t, "resolution", "2160p / 4K") {
        4
    } else if has(&t, "resolution", "1080p") {
        3
    } else if has(&t, "resolution", "720p") {
        2
    } else if has(&t, "resolution", "SD") {
        1
    } else {
        0
    };
    let remux = t.get("remux").and_then(|v| v.as_bool()).unwrap_or(false);
    let src = if remux {
        6
    } else if has(&t, "source", "Blu-ray") {
        5
    } else if has(&t, "source", "WEB-DL") {
        4
    } else if has(&t, "source", "WEB (unspecified)") {
        3
    } else if has(&t, "source", "WEBRip") {
        2
    } else if has(&t, "source", "HDTV") {
        1
    } else {
        0
    };
    let hdr = if has(&t, "range", "Dolby Vision") {
        3
    } else if has(&t, "range", "HDR10+") {
        2
    } else if has(&t, "range", "Any HDR") {
        1
    } else {
        0
    };
    let codec = if has(&t, "codec", "AV1") {
        3
    } else if has(&t, "codec", "HEVC / H.265") {
        2
    } else if has(&t, "codec", "AVC / H.264") {
        1
    } else {
        0
    };
    let audio = if has(&t, "audio", "Atmos") || has(&t, "audio", "TrueHD") {
        4
    } else if has(&t, "audio", "DTS") || has(&t, "audio", "DD+ / E-AC-3") || has(&t, "channels", "7.1") {
        3
    } else if has(&t, "audio", "AC-3") || has(&t, "channels", "5.1") || has(&t, "audio", "FLAC") {
        2
    } else if has(&t, "audio", "AAC") {
        1
    } else {
        0
    };
    (res, src, hdr, codec, audio, size)
}

pub fn score_path(p: &Path) -> Score {
    let name = p.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
    score(&name, std::fs::metadata(p).map(|m| m.len()).unwrap_or(0))
}

/// "Show S01E02 …" / "1x02" → (1, 2). Films have none.
pub fn ep_key(name: &str) -> Option<(i64, i64)> {
    use std::sync::OnceLock;
    static R: OnceLock<regex::Regex> = OnceLock::new();
    let r = R.get_or_init(|| regex::Regex::new(r"(?i)(?:^|[^a-z0-9])s(\d{1,3})[ ._-]?e(\d{1,4})|(?:^|[^0-9])(\d{1,2})x(\d{2,3})(?:[^0-9]|$)").unwrap());
    let c = r.captures(name)?;
    let (s, e) = match (c.get(1), c.get(2)) {
        (Some(s), Some(e)) => (s.as_str(), e.as_str()),
        _ => (c.get(3)?.as_str(), c.get(4)?.as_str()),
    };
    Some((s.parse().ok()?, e.parse().ok()?))
}

pub const VIDEO: &[&str] = &["mkv", "mp4", "m4v", "avi", "mov", "ts", "m2ts", "webm", "wmv"];

pub fn is_video(p: &Path) -> bool {
    p.extension().map(|e| VIDEO.contains(&e.to_string_lossy().to_lowercase().as_str())).unwrap_or(false)
}

/// Other videos in `dir` that are the same episode as `name` (not `name` itself).
pub fn same_episode_in(dir: &Path, name: &str) -> Vec<PathBuf> {
    let Some(k) = ep_key(name) else { return vec![] };
    let Ok(rd) = std::fs::read_dir(dir) else { return vec![] };
    rd.flatten()
        .map(|e| e.path())
        .filter(|p| p.is_file() && is_video(p))
        .filter(|p| p.file_name().map(|n| n.to_string_lossy() != name && ep_key(&n.to_string_lossy()) == Some(k)).unwrap_or(false))
        .collect()
}

pub fn enabled(app: &crate::App) -> bool {
    crate::util::read_json(&app.config).get("bestCopyOnly").and_then(|v| v.as_bool()).unwrap_or(true)
}

/// Put the worse copy somewhere it can be recovered: the Trash on this disk, else `.nimbus-replaced` beside the
/// library folder it was in (Drive mounts and other places with no Trash). Never deletes.
pub fn retire(p: &Path) -> Result<String, String> {
    if crate::libdelete::trash_one(p).is_ok() {
        return Ok("Trash".into());
    }
    let parent = p.parent().ok_or("no folder")?;
    let dir = parent.join(".nimbus-replaced");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let name = p.file_name().ok_or("no name")?;
    let mut dst = dir.join(name);
    let mut n = 1;
    while dst.exists() {
        dst = dir.join(format!("{} ({})", name.to_string_lossy(), n));
        n += 1;
    }
    std::fs::rename(p, &dst).map_err(|e| e.to_string())?;
    Ok(dst.to_string_lossy().to_string())
}

fn log(kept: &Path, retired: &Path, place: &str) {
    let detail = format!(
            "Kept the better copy {} and moved {} to {}",
            kept.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default(),
            retired.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default(),
            if place == "Trash" { "the Trash" } else { "a .nimbus-replaced folder" }
        );
    crate::activity::log("library", None, None, None, None, None, Some(&detail), None);
}

/// A new file just landed next to other copies of the same episode: keep the best one, retire the rest.
/// Returns the paths retired. Does nothing when the setting is off.
pub fn settle(app: &crate::App, newfile: &Path) -> Vec<PathBuf> {
    if !enabled(app) {
        return vec![];
    }
    settle_always(newfile)
}

/// `settle` without the setting check (tests, and callers that already checked).
pub fn settle_always(newfile: &Path) -> Vec<PathBuf> {
    if !is_video(newfile) {
        return vec![];
    }
    let Some(dir) = newfile.parent() else { return vec![] };
    let name = newfile.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
    let mut all = same_episode_in(dir, &name);
    if all.is_empty() {
        return vec![];
    }
    all.push(newfile.to_path_buf());
    all.sort_by_key(|p| std::cmp::Reverse(score_path(p)));
    let best = all.remove(0);
    let mut out = vec![];
    for p in all {
        if let Ok(place) = retire(&p) {
            log(&best, &p, &place);
            out.push(p);
        }
    }
    out
}

/// GET/POST /api/library/bestcopy {on: bool} — owner/admin.
pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if c.path != "/api/library/bestcopy" {
        return None;
    }
    if !c.settings_ok() {
        return Some(Resp::error(403, "Only the owner or an admin can change this."));
    }
    if c.method == "POST" {
        let body = match c.body(10_000) {
            Ok(b) => b,
            Err(e) => return Some(Resp::error(400, &e)),
        };
        let on = body.get("on").and_then(|v| v.as_bool()).unwrap_or(true);
        let mut cfg = crate::util::read_json(&c.app.config);
        if !cfg.is_object() {
            cfg = json!({});
        }
        cfg["bestCopyOnly"] = json!(on);
        if let Err(e) = crate::util::write_json(&c.app.config, &cfg) {
            return Some(Resp::error(500, &e.to_string()));
        }
    }
    Some(Resp::json(&json!({"on": enabled(c.app)}), 200))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ranking() {
        assert!(score("Show.S01E01.2160p.WEB-DL.mkv", 1) > score("Show.S01E01.1080p.BluRay.REMUX.mkv", 9));
        assert!(score("Show.S01E01.1080p.BluRay.REMUX.mkv", 1) > score("Show.S01E01.1080p.BluRay.x264.mkv", 9));
        assert!(score("Show.S01E01.1080p.BluRay.mkv", 1) > score("Show.S01E01.1080p.WEB-DL.mkv", 9));
        assert!(score("Show.S01E01.1080p.WEB-DL.mkv", 1) > score("Show.S01E01.1080p.WEBRip.mkv", 9));
        assert!(score("Show.S01E01.1080p.WEBRip.mkv", 1) > score("Show.S01E01.1080p.HDTV.mkv", 9));
        assert!(score("Show.S01E01.1080p.WEB-DL.DV.mkv", 1) > score("Show.S01E01.1080p.WEB-DL.mkv", 9));
        assert!(score("Show.S01E01.720p.mkv", 2) > score("Show.S01E01.720p.mkv", 1), "size breaks a tie");
    }
    #[test]
    fn keys() {
        assert_eq!(ep_key("Rick and Morty (2013) - S07E02 - The Jerrick Trap"), Some((7, 2)));
        assert_eq!(ep_key("Show.1x05.720p"), Some((1, 5)));
        assert_eq!(ep_key("Film (1999) 1080p"), None);
    }
    #[test]
    fn season_pack_overlap() {
        // a season pack lands next to two episodes you already had: the better copy of each stays
        let d = std::env::temp_dir().join(format!("bestcopy-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        let w = |n: &str, len: usize| {
            let p = d.join(n);
            std::fs::write(&p, vec![0u8; len]).unwrap();
            p
        };
        let old1 = w("Show S02E01 720p HDTV.mkv", 10);
        let old2 = w("Show S02E02 2160p WEB-DL.mkv", 10);
        let new1 = w("Show.S02E01.1080p.BluRay.x265.mkv", 10);
        let new2 = w("Show.S02E02.1080p.BluRay.x265.mkv", 10);
        std::env::set_var("NIMBUS_TRASH_DIR", d.join("Trash"));
        settle_always(&new1);
        settle_always(&new2);
        assert!(new1.exists() && !old1.exists(), "the BluRay 1080p beats the 720p HDTV");
        assert!(old2.exists() && !new2.exists(), "the 4K you had beats the pack's 1080p");
        let _ = std::fs::remove_dir_all(&d);
    }
}
