//! Episodes of a show that are already in qBittorrent (downloading, or finished but not scanned yet), so the
//! missing-episodes banner, Complete the series, the season finder and Get never queue them a second time.
//! Rust core only. Works from torrent names: "Show.S02E05…", "Show S02E05E06", "Show S01-S03", "Show Season 2",
//! "Show S02 1080p" (a season pack) and "Show Complete Series".

use crate::http::Resp;
use crate::util::{now, read_json, truthy, write_json};
use crate::App;
use regex::Regex;
use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::sync::{Mutex, OnceLock};

fn norm(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut space = true;
    for ch in s.to_lowercase().chars() {
        if ch.is_alphanumeric() {
            out.push(ch);
            space = false;
        } else if !space {
            out.push(' ');
            space = true;
        }
    }
    out.trim().to_string()
}

/// What one torrent name says about a show: explicit episodes, whole seasons, or the complete series.
#[derive(Debug, Default, PartialEq)]
pub struct Hit {
    pub eps: Vec<(i64, i64)>,
    pub seasons: Vec<i64>,
    pub all: bool,
}

fn re(cell: &'static OnceLock<Regex>, pat: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pat).unwrap())
}

/// Does this torrent name belong to one of the show's names, and which episodes does it cover?
pub fn parse(torrent: &str, names: &[String]) -> Option<Hit> {
    let t = norm(torrent);
    let starts = names.iter().map(|n| norm(n)).filter(|n| !n.is_empty()).any(|n| t == n || t.starts_with(&format!("{} ", n)));
    if !starts {
        return None;
    }
    let mut hit = Hit::default();
    static EP: OnceLock<Regex> = OnceLock::new();
    static RANGE: OnceLock<Regex> = OnceLock::new();
    static SEASON_WORD: OnceLock<Regex> = OnceLock::new();
    static SEASON_TAG: OnceLock<Regex> = OnceLock::new();
    // S02E05, S02E05E06, S02E05 E06, S02E05-E07
    for c in re(&EP, r"\bs(\d{1,2}) ?e(\d{1,3})(?:(?: ?-? ?e)(\d{1,3}))?\b").captures_iter(&t) {
        let s: i64 = c[1].parse().unwrap_or(0);
        let a: i64 = c[2].parse().unwrap_or(0);
        let b: i64 = c.get(3).and_then(|m| m.as_str().parse().ok()).unwrap_or(a).max(a);
        for e in a..=b.min(a + 50) {
            hit.eps.push((s, e));
        }
    }
    if hit.eps.is_empty() {
        if let Some(c) = re(&RANGE, r"\bs(\d{1,2}) (?:to )?s(\d{1,2})\b").captures(&t) {
            let a: i64 = c[1].parse().unwrap_or(0);
            let b: i64 = c[2].parse().unwrap_or(a).max(a);
            hit.seasons.extend(a..=b.min(a + 60));
        } else if let Some(c) = re(&SEASON_WORD, r"\bseasons? (\d{1,2})(?: ?(?:-|to) ?(\d{1,2}))?\b").captures(&t) {
            let a: i64 = c[1].parse().unwrap_or(0);
            let b: i64 = c.get(2).and_then(|m| m.as_str().parse().ok()).unwrap_or(a).max(a);
            hit.seasons.extend(a..=b.min(a + 60));
        } else {
            for c in re(&SEASON_TAG, r"\bs(\d{1,2})\b").captures_iter(&t) {
                hit.seasons.push(c[1].parse().unwrap_or(0));
            }
        }
        if hit.seasons.is_empty() && (t.contains("complete") || t.contains("full series") || t.contains("all seasons")) {
            hit.all = true;
        }
    }
    if hit.eps.is_empty() && hit.seasons.is_empty() && !hit.all {
        return None;
    }
    Some(hit)
}

/// Every (season, episode) the show's torrents cover. Season and complete packs are expanded with the show's TMDB
/// season sizes; without TMDB data only explicit episodes count.
pub fn covered(torrents: &[String], names: &[String], show: Option<&Value>) -> BTreeSet<(i64, i64)> {
    let sizes: Vec<(i64, i64)> = show
        .and_then(|s| s.get("seasons"))
        .and_then(|v| v.as_array())
        .map(|a| a.iter().filter_map(|s| Some((s.get("season_number")?.as_i64()?, s.get("episode_count").and_then(|v| v.as_i64()).unwrap_or(0)))).collect())
        .unwrap_or_default();
    let mut out = BTreeSet::new();
    for name in torrents {
        let hit = match parse(name, names) {
            Some(h) => h,
            None => continue,
        };
        out.extend(hit.eps.iter().cloned());
        for (s, n) in &sizes {
            if hit.all && *s > 0 || hit.seasons.contains(s) {
                for e in 1..=*n {
                    out.insert((*s, e));
                }
            }
        }
    }
    out
}

/// qBittorrent's torrent names, cached for 20 s (the episode list asks often). Empty when qBittorrent isn't set up.
fn torrent_names(app: &App) -> Vec<String> {
    static CACHE: OnceLock<Mutex<(f64, Vec<String>)>> = OnceLock::new();
    let cell = CACHE.get_or_init(|| Mutex::new((0.0, vec![])));
    {
        let g = cell.lock().unwrap();
        if now() - g.0 < 20.0 {
            return g.1.clone();
        }
    }
    let names: Vec<String> = crate::vpnguard::qbt_torrents(app)
        .unwrap_or_default()
        .iter()
        .filter_map(|t| t.get("name").and_then(|v| v.as_str()).map(String::from))
        .collect();
    *cell.lock().unwrap() = (now(), names.clone());
    names
}

/// Forget the cached list (after Nimbus itself adds torrents, so the next look sees them at once).
pub fn forget() {
    FORGET.store(true, std::sync::atomic::Ordering::Relaxed);
}

static FORGET: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// The show's episodes already in qBittorrent.
pub fn downloading(app: &App, names: &[String], show: Option<&Value>) -> BTreeSet<(i64, i64)> {
    if FORGET.swap(false, std::sync::atomic::Ordering::Relaxed) {
        // fall through to a fresh fetch by bypassing the cache once
        let fresh: Vec<String> = crate::vpnguard::qbt_torrents(app)
            .unwrap_or_default()
            .iter()
            .filter_map(|t| t.get("name").and_then(|v| v.as_str()).map(String::from))
            .collect();
        return covered(&fresh, names, show);
    }
    covered(&torrent_names(app), names, show)
}

/// "Add finished downloads to the library" (Settings → Downloads; owner/admin): on unless switched off.
fn adds_downloads(app: &App) -> bool {
    read_json(&app.config).get("downloads_to_library").map(|v| truthy(Some(v))).unwrap_or(true)
}

/// When qBittorrent saves outside every library folder, add its save folder as a library folder ("Downloads"), so
/// finished episodes and films show up without anyone moving them. Nothing happens when the setting is off, the folder
/// is already inside (or holds) a library folder, or it's somewhere Nimbus never lists. Returns the added folder's id.
pub fn ensure_download_folder(app: &App) -> Option<String> {
    if crate::util::readonly() || !adds_downloads(app) {
        return None;
    }
    let raw = crate::vpnguard::qbt_save_path(app)?;
    let path = std::path::PathBuf::from(&raw);
    if !path.is_dir() {
        return None;
    }
    let real = path.canonicalize().unwrap_or_else(|_| path.clone());
    for r in app.lib.roots() {
        if real.starts_with(&r.real) || (r.real.starts_with(&real) && !r.main) {
            return None;
        }
    }
    if crate::admin::folder_refusal(&real, &app.data, &app.config).is_some() {
        return None;
    }
    let mut cfg = match read_json(&app.config) {
        Value::Object(m) => m,
        _ => serde_json::Map::new(),
    };
    let mut folders: Vec<Value> = cfg.get("library_folders").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let used: BTreeSet<String> = folders.iter().filter_map(|f| f.get("id").and_then(|v| v.as_str()).map(String::from)).collect();
    let mut id = "downloads".to_string();
    let mut n = 2;
    while used.contains(&id) || id == "main" {
        id = format!("downloads-{}", n);
        n += 1;
    }
    folders.push(json!({"id": id, "path": path.to_string_lossy(), "name": "Downloads", "kind": "auto", "rename": false, "remote": false, "fromDownloads": true}));
    cfg.insert("library_folders".into(), Value::Array(folders));
    write_json(&app.config, &Value::Object(cfg)).ok()?;
    app.lib.invalidate();
    eprintln!("Added qBittorrent's download folder to the library: {}", real.display());
    Some(id)
}

/// Checks the download folder once shortly after start and then every 30 minutes (qBittorrent's save path can change).
pub fn start(app: std::sync::Arc<App>) {
    if crate::util::readonly() {
        return;
    }
    std::thread::spawn(move || {
        std::thread::sleep(std::time::Duration::from_secs(30));
        loop {
            let _ = ensure_download_folder(&app);
            std::thread::sleep(std::time::Duration::from_secs(1800));
        }
    });
}

/// GET/POST /api/downloads/library {on}: the "Add finished downloads to the library" switch (owner/admin).
pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if c.path != "/api/downloads/library" {
        return None;
    }
    if !c.settings_ok() {
        return Some(Resp::error(403, "Only the server's owner or an admin can change this."));
    }
    if c.post() {
        let body = match c.body(10_000) {
            Ok(b) => b,
            Err(e) => return Some(Resp::error(400, &e)),
        };
        let on = body.get("on").map(|v| truthy(Some(v))).unwrap_or(true);
        let mut cfg = match read_json(&c.app.config) {
            Value::Object(m) => m,
            _ => serde_json::Map::new(),
        };
        cfg.insert("downloads_to_library".into(), json!(on));
        if let Err(e) = write_json(&c.app.config, &Value::Object(cfg)) {
            return Some(Resp::error(500, &e.to_string()));
        }
        let added = if on { ensure_download_folder(c.app) } else { None };
        return Some(Resp::json(&json!({"ok": true, "on": on, "added": added}), 200));
    }
    if !c.get() {
        return Some(Resp::error(405, "Use GET or POST."));
    }
    Some(Resp::json(&json!({"on": adds_downloads(c.app), "savePath": crate::vpnguard::qbt_save_path(c.app)}), 200))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn n() -> Vec<String> {
        vec!["Rick and Morty".into()]
    }

    #[test]
    fn names_and_episodes() {
        assert_eq!(parse("Rick.and.Morty.S07E02.1080p.WEB.x265", &n()).unwrap().eps, vec![(7, 2)]);
        assert_eq!(parse("Rick and Morty S03E05E06 [1080p]", &n()).unwrap().eps, vec![(3, 5), (3, 6)]);
        assert_eq!(parse("Rick and Morty (2013) - S02E01-E03", &n()).unwrap().eps, vec![(2, 1), (2, 2), (2, 3)]);
        assert_eq!(parse("Rick.and.Morty.S02.1080p.BluRay", &n()).unwrap().seasons, vec![2]);
        assert_eq!(parse("Rick and Morty Season 4 Complete 720p", &n()).unwrap().seasons, vec![4]);
        assert_eq!(parse("Rick and Morty S01-S05 2160p", &n()).unwrap().seasons, vec![1, 2, 3, 4, 5]);
        assert!(parse("Rick and Morty Complete Series 1080p", &n()).unwrap().all);
        // another show, or no episode information, is ignored
        assert!(parse("Rick.Steves.Europe.S01E01", &n()).is_none());
        assert!(parse("Morty and Rick S01E01", &n()).is_none());
        assert!(parse("Rick and Morty Behind The Scenes", &n()).is_none());
    }

    #[test]
    fn packs_expand_with_season_sizes() {
        let show = json!({"seasons": [{"season_number": 0, "episode_count": 3}, {"season_number": 1, "episode_count": 2}, {"season_number": 2, "episode_count": 3}]});
        let got = covered(&["Rick.and.Morty.S02.1080p".into(), "Rick and Morty S01E01".into()], &n(), Some(&show));
        assert_eq!(got.into_iter().collect::<Vec<_>>(), vec![(1, 1), (2, 1), (2, 2), (2, 3)]);
        let all = covered(&["Rick and Morty Complete Series".into()], &n(), Some(&show));
        assert_eq!(all.len(), 5, "a complete pack covers every numbered season, not specials");
    }
}
