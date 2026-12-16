//! Library scan: a port of the scanner in server/server.py (scan_library and friends).
//! The main library (LIB/movies, LIB/shows) plus every extra folder from config "library_folders" ("@id/..." ids),
//! sidecar posters/subtitles, info.json and overlay metadata, twin copies, season packs, loose episodes, anime
//! numbering, and merging pieces of the same show. compat/lib_diff.py compares /api/library with the Python server.
use crate::util::*;
use fancy_regex::Regex;
use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::sync::{Arc, Mutex, OnceLock};

const VIDEO_EXT: [&str; 19] = ["mp4", "m4v", "webm", "mkv", "mov", "ogv", "avi", "wmv", "ts", "m2ts", "mts", "mpg", "mpeg", "flv", "3gp", "divx", "vob", "ogm", "asf"];
const NATIVE_EXT: [&str; 4] = ["mp4", "m4v", "webm", "mov"];
const IMAGE_EXT: [&str; 4] = ["jpg", "jpeg", "png", "webp"];
const SCAN_SLOW: f64 = 0.25;

macro_rules! re {
    ($pat:expr) => {{
        static R: OnceLock<Regex> = OnceLock::new();
        R.get_or_init(|| Regex::new($pat).expect("regex"))
    }};
}

fn is_match(r: &Regex, s: &str) -> bool {
    r.is_match(s).unwrap_or(false)
}

fn find(r: &Regex, s: &str) -> Option<(usize, usize)> {
    r.find(s).ok().flatten().map(|m| (m.start(), m.end()))
}

fn caps<'t>(r: &Regex, s: &'t str) -> Option<fancy_regex::Captures<'t>> {
    r.captures(s).ok().flatten()
}

fn sub(r: &Regex, s: &str, rep: &str) -> String {
    r.replace_all(s, rep).into_owned()
}

fn grp_i(c: &fancy_regex::Captures, a: usize, b: usize) -> Option<i64> {
    let pick = |i: usize| c.get(i).map(|m| m.as_str()).filter(|s| !s.is_empty());
    pick(a).or_else(|| if b > 0 { pick(b) } else { None }).and_then(|s| s.parse().ok())
}

fn junk() -> &'static Regex {
    re!(r"(?i)\b(2160p|1080p|1080i|720p|576p|480p|4k|uhd|hd|fhd|hevc|avc|x\.?26[45]|h\.?26[45]|10\.?bit|8bit|hdr10\+?|hdr|dv|dovi|dolby(\s?vision)?|sdr|blu-?ray|bdrip|brrip|bdremux|remux|web-?dl|webrip|web|hdtv|hdrip|dvdrip|dvdscr|dvd|cam|ts|hc|aac(2\.0)?|ac-?3|e-?ac-?3|ddp?(5\.1|7\.1|2\.0)?|dts(-?hd)?(-?ma)?|truehd|atmos|flac|opus|mp3|5\.1|7\.1|2\.0|proper|repack|rerip|extended|unrated|uncut|directors?\.?cut|theatrical|imax|internal|limited|multi|dual(\s?audio)?|subs?|esubs?|amzn|nf|dsnp|hmax|atvp|pcok|hulu|max|yts|yify|rarbg|psa|qxr|tigole|galaxyrg|sparks|ettv|eztv)\b")
}

fn ep_re() -> &'static Regex {
    re!(r"[Ss](\d{1,2})[\s._-]*[Ee](\d{1,3})|(\d{1,2})x(\d{1,3})")
}

fn anime_ep() -> &'static Regex {
    re!(r"\s-\s(\d{1,3})(?:v\d)?(?:\s|$|\[|\()")
}

fn season_only() -> &'static Regex {
    re!(r"(?i)(?:\b[Ss](\d{1,2})\b|season[\s._-]*(\d{1,2}))")
}

fn season_ep() -> [&'static Regex; 3] {
    [
        re!(r"[Ss](\d{1,2})[\s._-]*[Ee](\d{1,3})(?:[\s._-]*[Ee]?\d{1,3})?"),
        re!(r"(?<![A-Za-z0-9])(\d{1,2})x(\d{2,3})(?![0-9])"),
        re!(r"(?i)season[\s._-]*(\d{1,2})[\s._-]*(?:episode|ep)[\s._-]*(\d{1,3})"),
    ]
}

fn name_of(p: &Path) -> String {
    p.file_name().map(|e| e.to_string_lossy().into_owned()).unwrap_or_default()
}

/// pathlib's (stem, suffix): "a.b.mkv" -> ("a.b", ".mkv"); ".hidden" and "name." have no suffix.
fn split_ext(name: &str) -> (&str, &str) {
    match name.rfind('.') {
        Some(i) if i > 0 && i < name.len() - 1 => (&name[..i], &name[i..]),
        _ => (name, ""),
    }
}

fn stem_of(p: &Path) -> String {
    let n = name_of(p);
    split_ext(&n).0.to_string()
}

/// lower-case extension without the dot ("" when there is none)
fn ext_of(p: &Path) -> String {
    let n = name_of(p);
    split_ext(&n).1.trim_start_matches('.').to_lowercase()
}

pub fn is_video_ext(p: &Path) -> bool {
    VIDEO_EXT.contains(&ext_of(p).as_str())
}

fn is_native(p: &Path) -> bool {
    NATIVE_EXT.contains(&ext_of(p).as_str())
}

/// A playable video: skips hidden/AppleDouble files, samples and trailers.
pub fn is_video(p: &Path) -> bool {
    let n = name_of(p);
    if n.starts_with('.') || !is_video_ext(p) {
        return false;
    }
    if is_match(re!(r"(?i)(^|[\s._\-\[(])(sample|trailer)([\s._\-\])]|$)"), split_ext(&n).0) {
        return false;
    }
    let parent = p.parent().map(name_of).unwrap_or_default().to_lowercase();
    if parent == "sample" || parent == "samples" {
        return false;
    }
    // a "Season 0"/"Specials" folder holds specials, which are episodes even when named like bonus material
    let specials = parent == "specials" || is_match(re!(r"^(season|s)\s*0+$"), &parent);
    if !specials && is_extra_file(&split_ext(&n).0) {
        return false;
    }
    is_file_fast(p)
}

/// Folder names that hold a film's or show's bonus material (Blu-ray extras, Plex/Jellyfin extra folders).
/// Always extras, wherever they sit.
pub fn is_extra_dir_name(n: &str) -> bool {
    matches!(
        n.trim().to_lowercase().as_str(),
        "extras" | "extra" | "featurettes" | "featurette" | "behind the scenes" | "behindthescenes" | "deleted scenes"
            | "deletedscenes" | "bonus features" | "special features" | "trailers" | "sample" | "samples"
    )
}

/// Extra names that only count inside a title's own folder (a top-level "Shorts" may be a real collection).
pub fn is_extra_subdir_name(n: &str) -> bool {
    is_extra_dir_name(n)
        || matches!(n.trim().to_lowercase().as_str(), "other" | "others" | "scenes" | "shorts" | "deleted" | "interviews" | "interview" | "bonus")
}

/// A video name that's bonus material: Plex's "-featurette"-style suffixes or the usual words, unless it's numbered
/// like an episode (an episode called "The Interview" stays an episode).
pub fn is_extra_file(stem: &str) -> bool {
    if is_match(re!(r"(?i)\bS\d{1,3}\s*[ ._-]?\s*E\d{1,4}\b|\b\d{1,2}x\d{2,3}\b"), stem) {
        return false;
    }
    is_match(re!(r"(?i)-(behindthescenes|deleted|featurette|interview|scene|short|trailer|other)$"), stem)
        || is_match(re!(r"(?i)(^|[\s._\-\[(])(featurettes?|behind[\s._-]the[\s._-]scenes|making[\s._-]of|deleted[\s._-]scenes?|gag[\s._-]reel|bloopers?|teaser)([\s._\-\])]|$)"), stem)
}

fn undot(s: &str) -> String {
    let mut s = s.to_string();
    if !s.trim().contains(' ') {
        s = s.replace(['.', '_'], " ");
    }
    sub(re!(r"\s{2,}"), &s, " ").trim().to_string()
}

/// 'Pokémon' in either Unicode form -> 'Pokemon' (server.py _fold_accents, same table): drops combining marks and
/// maps the precomposed Latin-1 / Latin Extended-A letters to their base letter.
pub fn fold_accents(s: &str) -> String {
    const SRC: &str = "ÀÁÂÃÄÅÇÈÉÊËÌÍÎÏÑÒÓÔÕÖÙÚÛÜÝàáâãäåçèéêëìíîïñòóôõöùúûüýÿĀāĂăĄąĆćĈĉĊċČčĎďĒēĔĕĖėĘęĚěĜĝĞğĠġĢģĤĥĨĩĪīĬĭĮįİĴĵĶķĹĺĻļĽľŃńŅņŇňŌōŎŏŐőŔŕŖŗŘřŚśŜŝŞşŠšŢţŤťŨũŪūŬŭŮůŰűŲųŴŵŶŷŸŹźŻżŽž";
    const DST: &str = "AAAAAACEEEEIIIINOOOOOUUUUYaaaaaaceeeeiiiinooooouuuuyyAaAaAaCcCcCcCcDdEeEeEeEeEeGgGgGgGgHhIiIiIiIiIJjKkLlLlLlNnNnNnOoOoOoRrRrRrSsSsSsSsTtTtUuUuUuUuUuUuWwYyYZzZzZz";
    s.chars()
        .filter(|c| !('\u{300}'..='\u{36f}').contains(c))
        .map(|c| match SRC.chars().position(|x| x == c) {
            Some(i) => DST.chars().nth(i).unwrap_or(c),
            None => c,
        })
        .collect()
}

/// "The Matrix (1999)" / "The.Matrix.1999" -> ("The Matrix", Some(1999))
pub fn split_title_year(name: &str) -> (String, Option<i64>) {
    // Plex / Jellyfin names: "Dune (2021) {tmdb-438631}", "Heat [1995] [imdbid-tt0113277]", "{edition-Director's Cut}"
    let stripped = sub(
        re!(r"(?i)\s*(?:\{(?:tmdb|tmdbid|imdb|imdbid|tvdb|tvdbid|edition)[-=][^}]*\}|\[(?:tmdb|tmdbid|imdb|imdbid|tvdb|tvdbid)[-=][^\]]*\])"),
        name,
        "",
    );
    let stripped = stripped.trim();
    let name = if stripped.is_empty() { name } else { stripped };
    if let Some(c) = caps(re!(r"^(.*?)[\s._-]*[(\[]((?:19|20)\d{2})[)\]]\s*$"), name) {
        return (undot(c.get(1).map(|m| m.as_str()).unwrap_or("")), grp_i(&c, 2, 0));
    }
    if let Some(c) = caps(re!(r"^(.*?)[\s._-]+((?:19|20)\d{2})$"), name) {
        return (undot(c.get(1).map(|m| m.as_str()).unwrap_or("")), grp_i(&c, 2, 0));
    }
    // "Old.Movie.1999.DVDRip" / "Title (2015) [1080p]": a year followed only by release words
    if let Some(c) = caps(re!(r"^(.+?)[\s._-]*[(\[]?((?:19|20)\d{2})[)\]]?[\s._-]+(.+)$"), name) {
        let title = undot(c.get(1).map(|m| m.as_str()).unwrap_or(""));
        let rest = sub(re!(r"^[\s._\-(\[]+"), c.get(3).map(|m| m.as_str()).unwrap_or(""), "");
        if !title.is_empty() && matches!(find(junk(), &rest), Some((0, _))) {
            return (title.trim_matches(|ch| ch == ' ' || ch == '-').to_string(), grp_i(&c, 2, 0));
        }
    }
    (undot(name), None)
}

/// 'The.Matrix.1999.1080p.BluRay.x264-SPARKS' -> ("The Matrix", Some(1999))
pub fn clean_title(text: &str) -> (String, Option<i64>) {
    let mut t = sub(re!(r"\[[^\]]*\]"), text, " ");
    t = sub(re!(r"\((?!(?:19|20)\d{2}\))[^)]*\)"), &t, " ");
    t = sub(re!(r"\{[^}]*\}"), &t, " ");
    t = sub(re!(r"(?<=[A-Za-z0-9])[._](?=[A-Za-z0-9(])|_"), &t, " ");
    let mut year = None;
    let ym: Vec<(usize, i64)> = re!(r"(?:^|(?<=[\s(\[]))((?:19|20)\d{2})(?=[)\]\s]|$)")
        .find_iter(&t)
        .filter_map(|m| m.ok())
        .filter_map(|m| m.as_str().parse().ok().map(|y| (m.start(), y)))
        .collect();
    if !ym.is_empty() {
        let last = ym[ym.len() - 1];
        let m = if ym.len() > 1 && last.0 > 0 { last } else { ym[0] };
        if m.0 > 0 {
            year = Some(m.1);
            t.truncate(m.0);
        }
    }
    if let Some((s, _)) = find(junk(), &t) {
        if s > 0 {
            t.truncate(s);
        }
    }
    t = sub(re!(r"[\s\-–:,.(\[]+$"), &t, "");
    let t = t.trim_matches(|c| c == ' ' || c == '-' || c == '.' || c == '_').to_string();
    (sub(re!(r"\s{2,}"), &t, " "), year)
}

/// Season packs lose the season bit: "Show.Name.S02.1080p" -> "Show Name".
pub fn pretty_name(name: &str, show: bool) -> (String, Option<i64>) {
    let mut name = name;
    if show {
        if let Some((s, _)) = find(season_only(), name) {
            if s > 0 {
                name = &name[..s];
            }
        }
    }
    let (t, y) = clean_title(name);
    (if t.is_empty() { name.to_string() } else { t }, y)
}

pub struct Parsed {
    pub episode: bool,
    pub title: String,
    pub hint: Option<String>,
}

/// Guess what a file is from its library id (parent folders are hints). Only what the scanner needs.
pub fn parse_media_name(path: &str) -> Parsed {
    let parts: Vec<&str> = path.split('/').filter(|s| !s.is_empty()).collect();
    let file = parts.last().copied().unwrap_or("");
    let stem = split_ext(file).0;
    let dirs = &parts[..parts.len().saturating_sub(1)];
    let mut parents: Vec<&str> = dirs.iter().rev().copied().collect();
    parents.push("");
    parents.truncate(3);
    let mut se: Option<usize> = None;
    for rx in season_ep() {
        if let Some((s, _)) = find(rx, stem) {
            se = Some(s);
            break;
        }
    }
    let mut show_hint: Option<String> = None;
    let mut season_hint = false;
    for par in &parents {
        if matches!(*par, "movies" | "shows" | "library" | "") || par.starts_with('@') {
            break;
        }
        let sm = find(season_only(), par);
        let starts_season = is_match(re!(r"(?i)^\s*season"), par);
        if let Some((s, _)) = sm {
            if !starts_season {
                let c = clean_title(&par[..s]).0;
                if !c.is_empty() {
                    show_hint = Some(c);
                }
            }
            season_hint = true;
        } else if show_hint.is_none() && !is_match(re!(r"(?i)^\s*(season|series|s\d)"), par) {
            let c = clean_title(par).0;
            show_hint = if c.is_empty() { None } else { Some(c) };
        }
    }
    let in_shows = dirs.iter().any(|d| *d == "shows");
    let or_hint = |t: String| if t.is_empty() { show_hint.clone().unwrap_or_default() } else { t };
    if let Some(s) = se {
        return Parsed { episode: true, title: or_hint(clean_title(&stem[..s]).0), hint: show_hint.clone() };
    }
    if in_shows || season_hint {
        if let Some((s, _)) = find(anime_ep(), stem) {
            return Parsed { episode: true, title: or_hint(clean_title(&stem[..s]).0), hint: show_hint.clone() };
        }
        if is_match(re!(r"(?:^|\D)(\d{1,3})(?:\D|$)"), stem) {
            let t = show_hint.clone().filter(|h| !h.is_empty()).unwrap_or_else(|| clean_title(stem).0);
            return Parsed { episode: true, title: t, hint: show_hint.clone() };
        }
    }
    let (mut title, _) = clean_title(stem);
    if (title.is_empty() || matches!(title.to_lowercase().as_str(), "movie" | "film" | "video")) && show_hint.as_deref().map(|h| !h.is_empty()).unwrap_or(false) {
        title = clean_title(parents[0]).0;
    }
    Parsed { episode: false, title, hint: show_hint }
}

/// parse_media_name in server.py, the whole answer (what the tidy keeps in its review queue):
/// {"kind": "movie"|"episode", "title", "year", "season", "episode", "hint"}.
pub fn parse_media_full(path: &str) -> Value {
    let parts: Vec<&str> = path.split('/').filter(|s| !s.is_empty()).collect();
    let file = parts.last().copied().unwrap_or("");
    let stem = split_ext(file).0;
    let dirs = &parts[..parts.len().saturating_sub(1)];
    let mut parents: Vec<&str> = dirs.iter().rev().copied().collect();
    parents.push("");
    parents.truncate(3);
    let mut se: Option<(i64, i64, usize)> = None;
    for rx in season_ep() {
        if let Some(c) = caps(rx, stem) {
            let start = c.get(0).map(|m| m.start()).unwrap_or(0);
            se = Some((grp_i(&c, 1, 0).unwrap_or(0), grp_i(&c, 2, 0).unwrap_or(0), start));
            break;
        }
    }
    let mut show_hint: Option<String> = None;
    let mut season_hint: Option<i64> = None;
    for par in &parents {
        if matches!(*par, "movies" | "shows" | "library" | "") || par.starts_with('@') {
            break;
        }
        if let Some(c) = caps(season_only(), par) {
            let n = grp_i(&c, 1, 2).filter(|n| *n != 0);
            if !is_match(re!(r"(?i)^\s*season"), par) {
                let start = c.get(0).map(|m| m.start()).unwrap_or(0);
                let t = clean_title(&par[..start]).0;
                if !t.is_empty() {
                    show_hint = Some(t);
                }
            }
            season_hint = n;
        } else if show_hint.is_none() && !is_match(re!(r"(?i)^\s*(season|series|s\d)"), par) {
            let t = clean_title(par).0;
            show_hint = if t.is_empty() { None } else { Some(t) };
        }
    }
    let in_shows = dirs.iter().any(|d| *d == "shows");
    let or_hint = |t: String| if t.is_empty() { show_hint.clone().unwrap_or_default() } else { t };
    if let Some((s, e, pos)) = se {
        let (t, y) = clean_title(&stem[..pos]);
        return json!({"kind": "episode", "title": or_hint(t), "year": y, "season": s, "episode": e, "hint": show_hint});
    }
    if in_shows || season_hint.is_some() {
        if let Some(c) = caps(anime_ep(), stem) {
            let start = c.get(0).map(|m| m.start()).unwrap_or(0);
            let (t, y) = clean_title(&stem[..start]);
            return json!({"kind": "episode", "title": or_hint(t), "year": y, "season": season_hint.unwrap_or(1),
                          "episode": grp_i(&c, 1, 0).unwrap_or(0), "hint": show_hint});
        }
        if let Some(c) = caps(re!(r"(?:^|\D)(\d{1,3})(?:\D|$)"), stem) {
            let t = show_hint.clone().filter(|h| !h.is_empty()).unwrap_or_else(|| clean_title(stem).0);
            return json!({"kind": "episode", "title": t, "year": null, "season": season_hint.unwrap_or(1),
                          "episode": grp_i(&c, 1, 0).unwrap_or(0), "hint": show_hint});
        }
    }
    let (mut title, mut year) = clean_title(stem);
    if (title.is_empty() || matches!(title.to_lowercase().as_str(), "movie" | "film" | "video")) && show_hint.as_deref().map(|h| !h.is_empty()).unwrap_or(false) {
        let (t, y) = clean_title(parents[0]);
        title = t;
        year = y;
    }
    json!({"kind": "movie", "title": title, "year": year, "season": null, "episode": null, "hint": show_hint})
}

pub fn nkey(t: &str) -> String {
    let t = t.to_lowercase().replace('&', "and");
    let t = sub(re!(r"[’'`]"), &t, "");
    let t = sub(re!(r"[^a-z0-9]+"), &t, " ");
    sub(re!(r"\b(the|a|an)\b"), &t, " ").split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Episode title = the text after "S01E01 - " (or the whole name), minus "-E03" and release junk.
/// `after_ep` = end of the SxxEyy match, `after_anime` = end of the " - 07 " match.
pub fn episode_title(stem: &str, after_ep: Option<usize>, after_anime: Option<usize>, number: i64) -> String {
    let mut t = match (after_ep, after_anime) {
        (Some(i), _) => sub(re!(r"^(?:[\s._-]*[Ee]\d{1,3})+"), &stem[i..], ""),
        (None, Some(i)) => stem[i..].to_string(),
        _ => stem.to_string(),
    };
    t = sub(re!(r"\[[^\]]*\]|\{[^}]*\}"), &t, " ");
    if !t.trim().contains(' ') {
        t = t.replace(['.', '_'], " ");
    }
    t = sub(re!(r"(?i)^(?:[\s._-]*(?:proper|repack|rerip|real|internal)(?=$|[\s._-]))+"), &t, "");   // "S01E05.PROPER.720p"
    let j = re!(r"(?i)(?:^|[\s._\-\[(])(?:2160p|1080[pi]|720p|576p|480p|4k|uhd|x\.?26[45]|h\.?26[45]|hevc|avc|web-?dl|web-?rip|webrip|blu-?ray|bdrip|brrip|hdtv|remux|10-?bit|hdr10\+?|dovi|aac\d?|e?ac-?3|ddp?\d|dts|truehd|atmos)(?=$|[\s._\-\])])");
    if let Some((s, _)) = find(j, &t) {
        t.truncate(s);
    }
    t = sub(re!(r"\(\s*\)"), &t, " ");
    t = sub(re!(r"\s{2,}"), &t, " ");
    let t = t.trim().trim_matches(|c| c == ' ' || c == '.' || c == '-' || c == '_').to_string();
    if t.is_empty() {
        format!("Episode {}", number)
    } else {
        t
    }
}

fn mtime(p: &Path) -> f64 {
    p.metadata().and_then(|m| m.modified()).ok().and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok()).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

fn fsize(p: &Path) -> u64 {
    p.metadata().map(|m| m.len()).unwrap_or(0)
}

thread_local! {
    /// While a scan runs on this thread: each listed entry's type as the directory read reported it (d_type), so
    /// telling files from folders costs no stat() per entry. Stats are much dearer on macOS (APFS) than on Linux -
    /// they made the first scan of a 2,000-title library 1.8x slower than server.py's os.scandir there.
    static ENTRY_TYPES: std::cell::RefCell<Option<HashMap<PathBuf, std::fs::FileType>>> = const { std::cell::RefCell::new(None) };
}

/// Turns the entry-type cache on for the current scan; it is cleared when the guard drops.
struct EntryTypes;
impl EntryTypes {
    fn start() -> EntryTypes {
        ENTRY_TYPES.with(|c| *c.borrow_mut() = Some(HashMap::new()));
        EntryTypes
    }
}
impl Drop for EntryTypes {
    fn drop(&mut self) {
        ENTRY_TYPES.with(|c| *c.borrow_mut() = None);
    }
}

fn list_dir(d: &Path) -> Vec<PathBuf> {
    let Ok(rd) = std::fs::read_dir(d) else { return vec![] };
    ENTRY_TYPES.with(|c| {
        let mut c = c.borrow_mut();
        let mut out = vec![];
        for e in rd.flatten() {
            let p = e.path();
            if let (Some(map), Ok(ft)) = (c.as_mut(), e.file_type()) {
                map.insert(p.clone(), ft);
            }
            out.push(p);
        }
        out
    })
}

fn cached_type(p: &Path) -> Option<std::fs::FileType> {
    ENTRY_TYPES.with(|c| c.borrow().as_ref().and_then(|m| m.get(p).copied()))
}

/// Path::is_dir (follows symlinks), from the scan's entry types when known.
fn is_dir_fast(p: &Path) -> bool {
    match cached_type(p) {
        Some(ft) if !ft.is_symlink() => ft.is_dir(),
        _ => p.is_dir(),
    }
}

/// Path::is_file (follows symlinks), from the scan's entry types when known.
fn is_file_fast(p: &Path) -> bool {
    match cached_type(p) {
        Some(ft) if !ft.is_symlink() => ft.is_file(),
        _ => p.is_file(),
    }
}

/// A real folder, not a symlink to one (symlink_metadata().is_dir()), from the scan's entry types when known.
fn is_real_dir_fast(p: &Path) -> bool {
    match cached_type(p) {
        Some(ft) => ft.is_dir(),
        None => p.symlink_metadata().map(|m| m.is_dir()).unwrap_or(false),
    }
}

/// "Movie - CD2" -> ("movie", 2): a film split into parts (part_of in server.py).
fn part_of(stem: &str) -> Option<(String, u32)> {
    let c = caps(re!(r"(?i)^(.*?)[\s._\-\[(]*(?:cd|disc|disk|part|pt)[\s._-]*([1-9])[\])]?$"), stem)?;
    let base = c.get(1).map(|m| m.as_str()).unwrap_or("").trim_matches(|ch: char| " ._-".contains(ch)).to_string();
    if base.is_empty() {
        return None;
    }
    Some((base.to_lowercase(), c.get(2)?.as_str().parse().ok()?))
}

/// The name before the part marker ("Movie - CD1" -> "Movie").
fn part_base(stem: &str) -> String {
    caps(re!(r"(?i)^(.*?)[\s._\-\[(]*(?:cd|disc|disk|part|pt)[\s._-]*([1-9])[\])]?$"), stem)
        .and_then(|c| c.get(1).map(|m| m.as_str().trim_matches(|ch: char| " ._-".contains(ch)).to_string()))
        .unwrap_or_else(|| stem.to_string())
}

fn sorted_ci(mut v: Vec<PathBuf>) -> Vec<PathBuf> {
    v.sort_by_key(|p| name_of(p).to_lowercase());
    v
}

/// Videos inside a folder, a few levels deep (torrent folders often nest), skipping hidden/sample folders.
fn videos_in(d: &Path, depth: usize, out: &mut Vec<PathBuf>) {
    for p in list_dir(d) {
        let n = name_of(&p);
        if n.starts_with('.') {
            continue;
        }
        let real_dir = is_real_dir_fast(&p);
        if real_dir {
            if depth > 1 && !is_extra_subdir_name(&n) && !matches!(n.to_lowercase().as_str(), "subs" | "subtitles") {
                videos_in(&p, depth - 1, out);
            }
        } else if is_video(&p) {
            out.push(p);
        }
    }
}

/// Every video under a show folder (pathlib's rglob: any depth, symlinked folders are not followed).
fn rglob_videos(d: &Path, out: &mut Vec<PathBuf>) {
    for p in list_dir(d) {
        if is_video(&p) {
            out.push(p);
        } else if is_real_dir_fast(&p) && !is_extra_subdir_name(&name_of(&p)) {
            rglob_videos(&p, out);
        }
    }
}

fn overlay_path(data: &Path, key: &str) -> PathBuf {
    let h = hex(Sha1::digest(key.as_bytes()).as_slice());
    data.join("overlay").join(format!("{}.json", &h[..24]))
}

fn is_virtual(key: &str) -> bool {
    key.contains("/~show/")
}

fn find_bin(name: &str) -> Option<PathBuf> {
    crate::util::find_tool(name)
}

/// Python's `a or b` on JSON values.
fn or_v(a: Option<&Value>, b: Value) -> Value {
    if truthy(a) {
        a.cloned().unwrap_or(Value::Null)
    } else {
        b
    }
}

/// dict.get(key, default)
fn get_d(o: &Value, k: &str, d: Value) -> Value {
    o.get(k).cloned().unwrap_or(d)
}

fn to_int(v: &Value) -> Option<i64> {
    match v {
        Value::Number(n) => n.as_i64().or_else(|| n.as_f64().map(|f| f as i64)),
        Value::String(s) => s.trim().parse().ok(),
        Value::Bool(b) => Some(*b as i64),
        _ => None,
    }
}

fn s_of<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(|x| x.as_str()).unwrap_or("")
}

fn root_id(t: &Value) -> String {
    t.get("root").and_then(|x| x.as_str()).unwrap_or("main").to_string()
}

#[derive(Clone, Debug)]
pub struct Root {
    pub id: String,
    pub path: PathBuf,
    pub real: PathBuf,
    pub name: String,
    pub kind: String,
    pub rename: bool,
    pub main: bool,
    pub remote: bool,
}

type RootCache = HashMap<(String, PathBuf, String), (f64, Vec<Value>, Value)>;

#[derive(Default)]
struct Cache {
    at: f64,
    /// shared, never mutated once stored: readers take an `Arc` instead of deep-copying thousands of titles
    val: Option<Arc<Value>>,
    /// bumped every time `val` is replaced (lets answers built from a scan be cached until the next one)
    stamp: u64,
    secs: f64,
    gen: u64,
    bg: bool,
    bg_at: f64,
    roots: RootCache,
}

struct Inner {
    root: PathBuf,
    data: PathBuf,
    config: PathBuf,
    ffmpeg: bool,
    ffmpeg_bin: Option<PathBuf>,
    ffprobe_bin: Option<PathBuf>,
    cache: Mutex<Cache>,
}

#[derive(Clone)]
pub struct Library {
    inner: Arc<Inner>,
}

fn expand_user(s: &str) -> PathBuf {
    if s == "~" {
        return PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| "/".into()));
    }
    if let Some(rest) = s.strip_prefix("~/") {
        return PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| "/".into())).join(rest);
    }
    PathBuf::from(s)
}

impl Inner {
    fn load_config(&self) -> Value {
        read_json(&self.config)
    }

    /// Library folders, cached for a few seconds and dropped as soon as config.json changes: every /media/ range
    /// request resolves through here, and canonicalizing each folder (a Google Drive mount especially) cost ~10 ms.
    fn roots(&self) -> Vec<Root> {
        static CACHE: Mutex<Option<(PathBuf, (Option<(std::time::SystemTime, u64)>, u64), std::time::Instant, Vec<Root>)>> = Mutex::new(None);
        let mtime = (std::fs::metadata(&self.config).ok().and_then(|m| m.modified().ok().map(|t| (t, m.len()))),
                     crate::util::JSON_WRITES.load(std::sync::atomic::Ordering::SeqCst));
        if let Ok(g) = CACHE.lock() {
            if let Some((cfg, mt, at, roots)) = g.as_ref() {
                if *cfg == self.config && *mt == mtime && at.elapsed() < std::time::Duration::from_secs(10) {
                    return roots.clone();
                }
            }
        }
        let out = self.roots_uncached();
        if let Ok(mut g) = CACHE.lock() {
            *g = Some((self.config.clone(), mtime, std::time::Instant::now(), out.clone()));
        }
        out
    }

    fn roots_uncached(&self) -> Vec<Root> {
        let cfg = self.load_config();
        let auto_rename = cfg.get("auto_rename").map(|v| truthy(Some(v))).unwrap_or(true);
        let mut out = vec![Root { id: "main".into(), path: self.root.clone(), real: self.root.clone(), name: "Library".into(), kind: "auto".into(), rename: auto_rename, main: true, remote: false }];
        if let Some(fs) = cfg.get("library_folders").and_then(|v| v.as_array()) {
            for f in fs {
                let (Some(pv), Some(idv)) = (f.get("path"), f.get("id")) else { continue };
                let path = expand_user(&py_str(Some(pv)));
                let id = py_str(Some(idv));
                let name = match f.get("name") {
                    Some(n) if truthy(Some(n)) => py_str(Some(n)),
                    _ => name_of(&path),
                };
                let remote = truthy(f.get("remote")) || id == "gdrive" || path.to_string_lossy().contains("NimbusDrive");
                out.push(Root { id, real: path.clone(), path, name, kind: f.get("kind").and_then(|k| k.as_str()).unwrap_or("auto").to_string(), rename: truthy(f.get("rename")), main: false, remote });
            }
        }
        for r in out.iter_mut() {
            if let Ok(real) = r.path.canonicalize() {
                r.real = real;
            }
        }
        out
    }

    /// An id from a client -> the path it names (not yet checked to be inside a library folder).
    fn lib_path(&self, roots: &[Root], rel: &str) -> Option<PathBuf> {
        let rel = rel.trim_start_matches('/');
        if let Some(rest) = rel.strip_prefix('@') {
            let (rid, tail) = rest.split_once('/').unwrap_or((rest, ""));
            let root = roots.iter().find(|r| r.id == rid)?;
            return Some(if tail.is_empty() { root.path.clone() } else { root.path.join(tail) });
        }
        Some(self.root.join(rel))
    }

    fn new_scan(&self) -> Scan<'_> {
        let sub_file = |n: &str| {
            let p = self.data.join(n);
            if p.exists() {
                read_json(&p)
            } else {
                json!({})
            }
        };
        Scan { lib: self, roots: self.roots(), dirs: HashMap::new(), offs: sub_file("sub_offsets.json"), scales: sub_file("sub_scales.json"), twins: HashMap::new() }
    }

    fn do_scan(&self, root_cache: &mut RootCache) -> Value {
        let movies = self.root.join("movies");
        let shows = self.root.join("shows");
        if !crate::util::readonly() {
            let _ = std::fs::create_dir_all(&movies);
            let _ = std::fs::create_dir_all(&shows);
        }
        let _types = EntryTypes::start();
        let mut sc = self.new_scan();
        let roots = sc.roots.clone();
        let mut titles: Vec<Value> = vec![];
        let mut ents = list_dir(&movies);
        ents.sort();
        for e in ents {
            if name_of(&e).starts_with('.') {
                continue;
            }
            let t = if is_dir_fast(&e) {
                sc.scan_movie_folder(&e, false, false)
            } else if is_video(&e) {
                sc.scan_loose_movie(&e, false)
            } else {
                None
            };
            titles.extend(t);
        }
        let mut ents = list_dir(&shows);
        ents.sort();
        for e in ents {
            if is_dir_fast(&e) && !name_of(&e).starts_with('.') {
                titles.push(sc.scan_show(&e, None, None, None, false));
            }
        }
        for t in titles.iter_mut() {
            t["root"] = json!("main");
        }
        let mut status: HashMap<String, Value> = HashMap::new();
        status.insert("main".into(), json!({"status": "ok", "count": titles.len(), "error": ""}));
        for r in roots.iter().filter(|r| !r.main) {
            let k = (r.id.clone(), r.path.clone(), r.kind.clone());
            let ttl = if r.remote { 12.0 } else { 5.0 };
            let hit = root_cache.get(&k).filter(|h| now() - h.0 < ttl).map(|h| (h.1.clone(), h.2.clone()));
            let (ts, st) = match hit {
                Some(h) => h,
                None => {
                    let (ts, st) = sc.scan_root(r);
                    root_cache.insert(k, (now(), ts.clone(), st.clone()));
                    (ts, st)
                }
            };
            status.insert(r.id.clone(), st);
            titles.extend(ts);
        }
        let best = crate::util::read_json(&self.config).get("bestCopyOnly").and_then(|v| v.as_bool()).unwrap_or(true);
        let mut titles = merge_titles_q(titles, &roots, best);
        // anime numbered straight through ("Re Zero - 45") onto TMDB's real seasons (seasonmap.rs)
        let season_counts = crate::seasonmap::library_counts(&self.data);
        for t in titles.iter_mut() {
            crate::seasonmap::apply_to_title(t, &season_counts);
        }
        for t in titles.iter_mut() {
            let rid = root_id(t);
            t["rootName"] = json!(roots.iter().find(|r| r.id == rid).map(|r| r.name.clone()).unwrap_or_default());
        }
        let folders: Vec<Value> = roots
            .iter()
            .map(|r| {
                let st = status.get(&r.id).cloned().unwrap_or_else(|| json!({"status": if r.path.exists() { "ok" } else { "missing" }, "count": 0, "error": ""}));
                json!({"id": r.id, "name": r.name, "path": r.path.to_string_lossy(), "kind": r.kind, "rename": r.rename, "main": r.main, "remote": r.remote,
                       "status": st["status"], "count": get_d(&st, "count", json!(0)), "error": get_d(&st, "error", json!(""))})
            })
            .collect();
        json!({"titles": titles, "tmdb": truthy(self.load_config().get("tmdb_api_key")), "folders": folders})
    }
}

impl Library {
    /// "Keep only the best copy of each episode" (config bestCopyOnly, on by default).
    pub fn best_copy_on(&self) -> bool {
        crate::util::read_json(&self.inner.config).get("bestCopyOnly").and_then(|v| v.as_bool()).unwrap_or(true)
    }

    pub fn new(root: PathBuf, data: PathBuf, config: PathBuf) -> Library {
        let ffmpeg = find_bin("ffmpeg").is_some();
        Library::with_ffmpeg(root, data, config, ffmpeg)
    }

    /// `ffmpeg` = whether thumbnails can be made (decides if "/api/thumb?..." urls are offered as pictures).
    pub fn with_ffmpeg(root: PathBuf, data: PathBuf, config: PathBuf, ffmpeg: bool) -> Library {
        Library { inner: Arc::new(Inner { root, data, config, ffmpeg, ffmpeg_bin: find_bin("ffmpeg"), ffprobe_bin: find_bin("ffprobe"), cache: Mutex::new(Cache::default()) }) }
    }

    /// ffmpeg was found on this computer (what /api/status reports)
    pub fn has_ffmpeg(&self) -> bool {
        self.inner.ffmpeg_bin.is_some()
    }

    /// The ffmpeg program, when there is one.
    pub fn ffmpeg_bin(&self) -> Option<PathBuf> {
        self.inner.ffmpeg_bin.clone()
    }

    /// A video's length in seconds (ffprobe, cached like Python's probe); 0 when unknown.
    pub fn video_duration(&self, f: &Path) -> f64 {
        if self.inner.ffprobe_bin.is_none() {
            return 0.0;
        }
        crate::media::duration(self.inner.ffprobe_bin.as_deref(), &self.inner.data, f)
    }

    /// The whole library. Reused for 3 s; when a walk is slow (big or cloud-mounted library) requests get the last
    /// result at once and a background scan brings it up to date (same rules as scan_library in server.py).
    pub fn scan(&self) -> Value {
        // linked devices' titles merged in (linked.rs); `scan_local` is this server's own library only
        crate::linked::merge(self.scan_local())
    }

    /// The same as `scan`, without copying: with no linked device online it is the cached scan itself. Read-only.
    pub fn scan_shared(&self) -> Arc<Value> {
        let (v, _) = self.scan_shared_stamped();
        v
    }

    /// `scan_shared` plus a stamp that changes whenever the answer may have (a new scan, or linked devices online).
    /// `None` stamp = not cacheable (titles from linked devices merged in).
    pub fn scan_shared_stamped(&self) -> (Arc<Value>, Option<u64>) {
        let (v, stamp) = self.scan_local_shared();
        if crate::linked::any_active() {
            return (Arc::new(crate::linked::merge((*v).clone())), None);
        }
        (v, Some(stamp))
    }

    /// This server's own library, without linked devices' titles (what linked devices are given).
    pub fn scan_local(&self) -> Value {
        (*self.scan_local_shared().0).clone()
    }

    /// `scan_local` without copying, with the scan's stamp.
    pub fn scan_local_shared(&self) -> (Arc<Value>, u64) {
        let mut c = self.inner.cache.lock().unwrap_or_else(|e| e.into_inner());
        let t = now();
        if let Some(v) = &c.val {
            if t - c.at < 3.0 {
                return (v.clone(), c.stamp);
            }
            if c.secs > SCAN_SLOW {
                let v = v.clone();
                if !c.bg && t - c.bg_at > (10.0 * c.secs).max(3.0).min(120.0) {
                    c.bg = true;
                    let inner = self.inner.clone();
                    let gen = c.gen;
                    let mut rc = c.roots.clone();
                    std::thread::spawn(move || {
                        let t0 = now();
                        let val = inner.do_scan(&mut rc);
                        crate::titlerequests::on_scan(val["titles"].as_array().map(|a| a.as_slice()).unwrap_or(&[]));
                        crate::markers::on_scan(val["titles"].as_array().map(|a| a.as_slice()).unwrap_or(&[]));
                        let mut c = inner.cache.lock().unwrap_or_else(|e| e.into_inner());
                        if c.gen == gen {
                            c.at = now();
                            c.secs = now() - t0;
                            c.val = Some(Arc::new(val));
                            c.stamp += 1;
                            c.roots = rc;
                        }
                        c.bg = false;
                        c.bg_at = now();
                    });
                }
                return (v, c.stamp);
            }
        }
        let mut rc = std::mem::take(&mut c.roots);
        let val = self.inner.do_scan(&mut rc);
        // requested titles that have arrived become "available"
        crate::titlerequests::on_scan(val["titles"].as_array().map(|a| a.as_slice()).unwrap_or(&[]));
        crate::markers::on_scan(val["titles"].as_array().map(|a| a.as_slice()).unwrap_or(&[]));
        c.roots = rc;
        c.at = now();
        c.secs = now() - t;
        let val = Arc::new(val);
        c.val = Some(val.clone());
        c.stamp += 1;
        (val, c.stamp)
    }

    /// Forget the cached scan (after anything that adds, edits or renames files).
    #[allow(dead_code)]
    pub fn invalidate(&self) {
        sizes_invalidate();
        let mut c = self.inner.cache.lock().unwrap_or_else(|e| e.into_inner());
        c.at = 0.0;
        c.val = None;
        c.stamp += 1;
        c.roots.clear();
        c.gen += 1;
    }

    #[allow(dead_code)]
    pub fn roots(&self) -> Vec<Root> {
        self.inner.roots()
    }

    /// Turn an id from a client ("movies/X/film.mkv", "@downloads/Y.mkv") into a real path inside a library folder.
    pub fn resolve(&self, rel: &str) -> Option<PathBuf> {
        let roots = self.inner.roots();
        let real = self.inner.lib_path(&roots, rel)?.canonicalize().ok()?;
        if roots.iter().any(|r| real.starts_with(&r.real)) {
            Some(real)
        } else {
            None
        }
    }

    /// The path for a video id, when it is a playable video inside a library folder.
    /// Where an id points, without touching the disk (safe even when a network drive has gone away).
    pub fn path_of(&self, rel: &str) -> Option<PathBuf> {
        self.inner.lib_path(&self.inner.roots(), rel)
    }

    pub fn video(&self, rel: &str) -> Option<PathBuf> {
        let p = self.inner.lib_path(&self.inner.roots(), rel)?;
        if self.resolve(rel).is_some() && is_video(&p) {
            Some(p)
        } else {
            None
        }
    }

    /// Nimbus's data folder (next to config.json).
    pub fn data_dir(&self) -> PathBuf {
        self.inner.data.clone()
    }

    /// lib_path in server.py: the path an id names, not yet checked to be inside a library folder.
    pub fn path_of(&self, rel: &str) -> Option<PathBuf> {
        self.inner.lib_path(&self.inner.roots(), rel)
    }

    /// root_of_rel in server.py: the folder an id belongs to ("@id/…" or the main library).
    pub fn root_of_rel(&self, rel: &str) -> Option<Root> {
        let id = match rel.strip_prefix('@') {
            Some(rest) => rest.split('/').next().unwrap_or(""),
            None => "main",
        };
        self.inner.roots().into_iter().find(|r| r.id == id)
    }

    /// A folder with "Tidy & rename files here" off: Nimbus keeps that folder's metadata in its own data folder.
    pub fn read_only_rel(&self, rel: &str) -> bool {
        self.root_of_rel(rel).map(|r| !r.main && !r.rename).unwrap_or(false)
    }

    /// info_path_for in server.py: folder/info.json, File.json beside a loose file, or the overlay in data/overlay.
    pub fn info_path_for(&self, node: &Path, key: &str) -> PathBuf {
        if is_virtual(key) || self.read_only_rel(key) {
            let _ = std::fs::create_dir_all(self.inner.data.join("overlay"));
            return overlay_path(&self.inner.data, key);
        }
        if node.is_dir() {
            node.join("info.json")
        } else {
            node.with_file_name(format!("{}.json", stem_of(node)))
        }
    }

    /// A title's info.json with Nimbus's overlay on top (title_info in server.py).
    pub fn title_info(&self, node: &Path, key: &str) -> Value {
        self.inner.new_scan().title_info(node, Some(key))
    }

    /// media_url in server.py.
    pub fn media_url(&self, p: &Path) -> Value {
        self.inner.new_scan().media_url(Some(p))
    }

    /// The library id of a file inside one of the folders ("" when outside).
    pub fn rel_of(&self, p: &Path) -> String {
        self.inner.new_scan().rel(p)
    }

    /// Subtitle files kept next to a video (what /api/subs/list answers).
    pub fn subtitles_list(&self, rel: &str) -> Vec<Value> {
        let Some(p) = self.video(rel) else { return vec![] };
        self.inner.new_scan().subtitles_for(&p)
    }

    /// The frame-rate fix saved for a subtitle ("movies/X/x.en.srt" or "embedded/<video>#<n>"), when there is one.
    pub fn sub_scale(&self, key: &str) -> Option<f64> {
        let f = self.inner.data.join("sub_scales.json");
        let v = if f.exists() { read_json(&f) } else { return None };
        v.get(key).and_then(|x| x.as_f64()).filter(|s| *s != 0.0 && (s - 1.0).abs() > 1e-6)
    }

    /// A still picture for a video (made with ffmpeg once per file version, kept in data/thumbs).
    /// (ffmpeg, ffprobe, data folder) for work on the video files (progress-bar previews); None without ffmpeg
    pub fn ffmpeg_tools(&self) -> Option<(PathBuf, Option<PathBuf>, PathBuf)> {
        Some((self.inner.ffmpeg_bin.clone()?, self.inner.ffprobe_bin.clone(), self.inner.data.clone()))
    }

    pub fn make_thumb(&self, rel: &str, width: i64) -> Option<PathBuf> {
        let ffmpeg = self.inner.ffmpeg_bin.as_ref()?;
        let f = self.video(rel)?;
        crate::media::make_thumb(ffmpeg, self.inner.ffprobe_bin.as_deref(), &self.inner.data, &f, width)
    }

    /// Subtitle track `idx` inside a video, as a WebVTT file (kept in data/subcache).
    pub fn extract_sub(&self, rel: &str, idx: i64) -> Result<PathBuf, String> {
        let ffmpeg = self.inner.ffmpeg_bin.as_ref().ok_or("Unknown video")?;
        let f = self.video(rel).ok_or("Unknown video")?;
        crate::media::extract_sub(ffmpeg, &self.inner.data, &f, idx)
    }
}

struct Scan<'a> {
    lib: &'a Inner,
    roots: Vec<Root>,
    dirs: HashMap<PathBuf, Rc<Vec<String>>>,
    offs: Value,
    scales: Value,
    twins: HashMap<PathBuf, BTreeSet<PathBuf>>,
}

impl<'a> Scan<'a> {
    fn root_of(&self, p: &Path) -> Option<(&Root, PathBuf)> {
        let mut order: Vec<&Root> = self.roots.iter().collect();
        order.sort_by_key(|r| std::cmp::Reverse(r.path.to_string_lossy().chars().count()));
        for r in &order {
            for base in [&r.path, &r.real] {
                if let Ok(rest) = p.strip_prefix(base) {
                    return Some((r, rest.to_path_buf()));
                }
            }
        }
        let rp = p.canonicalize().ok()?;
        for r in &order {
            if let Ok(rest) = rp.strip_prefix(&r.real) {
                return Some((r, rest.to_path_buf()));
            }
        }
        None
    }

    /// The library id of a path ("movies/X (2010)", "@downloads/Some.Film.mkv"); "" when it is outside every folder.
    fn rel(&self, p: &Path) -> String {
        let Some((r, rest)) = self.root_of(p) else { return String::new() };
        let s = rest.components().map(|c| c.as_os_str().to_string_lossy().into_owned()).collect::<Vec<_>>().join("/");
        if r.main {
            s
        } else if s.is_empty() {
            format!("@{}", r.id)
        } else {
            format!("@{}/{}", r.id, s)
        }
    }

    fn media_url(&self, p: Option<&Path>) -> Value {
        match p {
            Some(p) => json!(format!("/media/{}", quote(&self.rel(p)))),
            None => Value::Null,
        }
    }

    fn thumb_url(&self, video: &Path, width: u32) -> Value {
        if self.lib.ffmpeg {
            json!(format!("/api/thumb?v={}&w={}", quote(&self.rel(video)), width))
        } else {
            Value::Null
        }
    }

    /// Names of the files in a folder, listed once per scan.
    fn dir_files(&mut self, folder: &Path) -> Rc<Vec<String>> {
        if let Some(v) = self.dirs.get(folder) {
            return v.clone();
        }
        let names: Vec<String> = list_dir(folder).into_iter().filter(|p| is_file_fast(p)).map(|p| name_of(&p)).collect();
        let rc = Rc::new(names);
        self.dirs.insert(folder.to_path_buf(), rc.clone());
        rc
    }

    fn find_image(&mut self, folder: &Path, stems: &[String]) -> Option<PathBuf> {
        let names = self.dir_files(folder);
        for stem in stems {
            for ext in IMAGE_EXT {
                for nm in [format!("{}.{}", stem, ext), format!("{}.{}", stem, ext.to_uppercase())] {
                    if names.iter().any(|n| *n == nm) {
                        return Some(folder.join(nm));
                    }
                }
            }
        }
        None
    }

    fn subtitles_for(&mut self, video: &Path) -> Vec<Value> {
        let stem = stem_of(video);
        let fstem = fold_accents(&stem);
        let Some(parent) = video.parent() else { return vec![] };
        let mut names: Vec<String> = self.dir_files(parent).iter().cloned().collect();
        names.sort();
        let mut subs = vec![];
        for name in names {
            let (_, suffix) = split_ext(&name);
            let ext = suffix.to_lowercase();
            if ext != ".vtt" && ext != ".srt" {
                continue;
            }
            // the video's name in either Unicode form (macOS: decomposed "e + U+0301" vs a browser's composed "é")
            let folded;
            let rest: &str = if let Some(r) = name.strip_prefix(stem.as_str()) {
                r
            } else {
                folded = fold_accents(&name);
                match folded.strip_prefix(fstem.as_str()) {
                    Some(r) if fstem != stem => r,
                    _ => continue,
                }
            };
            if !matches!(rest.chars().next(), Some('.') | Some('-') | Some('_') | Some(' ')) {
                continue;
            }
            let label_raw = &rest[..rest.len() - suffix.len()];
            let label = label_raw.trim_matches(|c| c == '.' || c == '-' || c == '_' || c == ' ');
            let label = if label.is_empty() { "Subtitles" } else { label };
            let parts: Vec<&str> = label.split('.').collect();
            let code = parts[0].to_lowercase();
            let mut nice = lang_name(&code).map(|s| s.to_string()).unwrap_or_else(|| label.to_string());
            let lower = label.to_lowercase();
            if lower.contains("forced") {
                nice.push_str(" (Forced)");
            }
            if lower.contains("sdh") || parts.iter().skip(1).any(|x| x.to_lowercase() == "hi") {
                nice.push_str(" (SDH)");
            }
            if let Some(n) = parts.iter().skip(1).find(|x| !x.is_empty() && x.chars().all(|c| c.is_numeric())) {
                nice.push_str(&format!(" ({})", n));
            }
            let r = self.rel(&parent.join(&name));
            let scale = self.scales.get(&r).cloned();
            let q = match scale.as_ref().and_then(|v| v.as_f64()) {
                Some(s) if s != 0.0 && (s - 1.0).abs() > 1e-6 => format!("?s={}", scale.as_ref().map(|v| v.to_string()).unwrap_or_default()),
                _ => String::new(),
            };
            subs.push(json!({"label": nice, "lang": truncate_chars(&code, 3), "path": r, "offset": self.offs.get(&r).cloned().unwrap_or(json!(0)),
                             "scale": scale.unwrap_or(json!(1.0)), "sync": crate::subs::sync_status(&r), "url": format!("/subs/{}{}", quote(&r), q)}));
        }
        subs
    }

    /// If 'Film.mkv' and 'Film.mp4' both exist, keep the original (non-MP4, then larger) as the one that plays.
    fn prefer_native(&mut self, files: Vec<PathBuf>) -> Vec<PathBuf> {
        let rank = |f: &Path| (!is_native(f), fsize(f));
        let key = |f: &Path| (f.parent().map(|p| p.to_path_buf()).unwrap_or_default(), stem_of(f));
        let mut best: HashMap<(PathBuf, String), PathBuf> = HashMap::new();
        for f in &files {
            let k = key(f);
            let better = match best.get(&k) {
                None => true,
                Some(cur) => rank(f) > rank(cur),
            };
            if better {
                best.insert(k, f.clone());
            }
        }
        for f in &files {
            if let Some(b) = best.get(&key(f)) {
                if b != f {
                    self.twins.entry(b.clone()).or_default().insert(f.clone());
                }
            }
        }
        files.into_iter().filter(|f| best.get(&key(f)) == Some(f)).collect()
    }

    fn twin_copies(&self, video: &Path) -> Vec<String> {
        let mut out: Vec<String> = self.twins.get(video).map(|s| s.iter().filter(|o| o.exists()).map(|o| o.to_string_lossy().into_owned()).collect()).unwrap_or_default();
        out.sort();
        out.iter().map(|o| self.rel(Path::new(o))).filter(|r| !r.is_empty()).collect()
    }

    /// info.json (if any) with Nimbus's overlay for that title layered on top.
    fn title_info(&self, node: &Path, key: Option<&str>) -> Value {
        let key = key.map(|k| k.to_string()).unwrap_or_else(|| self.rel(node));
        let mut info = Map::new();
        if !is_virtual(&key) {
            let real = if is_dir_fast(node) { node.join("info.json") } else { node.with_file_name(format!("{}.json", stem_of(node))) };
            if real.exists() {
                if let Value::Object(o) = read_json(&real) {
                    info = o;
                }
            }
        }
        let ov = overlay_path(&self.lib.data, &key);
        if ov.exists() {
            if let Value::Object(o) = read_json(&ov) {
                for (k, v) in o {
                    info.insert(k, v);
                }
            }
        }
        Value::Object(info)
    }

    fn scan_movie_folder(&mut self, d: &Path, pretty: bool, deep: bool) -> Option<Value> {
        let mut found: Vec<PathBuf> = list_dir(d).into_iter().filter(|f| is_video(f)).collect();
        if found.is_empty() && deep {
            videos_in(d, 3, &mut found);
        }
        let mut videos = self.prefer_native(found);
        videos.sort_by_key(|f| std::cmp::Reverse(fsize(f)));
        let info = self.title_info(d, None);
        if videos.is_empty() && !truthy(info.get("tmdb_id")) {
            return None;
        }
        let mut firsts: Vec<PathBuf> = videos.iter().filter(|f| part_of(&stem_of(f)).map(|p| p.1) == Some(1)).cloned().collect();
        firsts.sort_by_key(|f| name_of(f).to_lowercase());
        let parts = firsts.first().map(|f| self.film_parts(f, &videos)).unwrap_or_default();
        // a film in parts (CD1, CD2, ...): play part 1, then the rest in order; else the biggest file is the movie
        let video = if !parts.is_empty() { firsts.first().cloned() } else { videos.first().cloned() };
        let dname = name_of(d);
        let (title, year) = if pretty { pretty_name(&dname, false) } else { split_title_year(&dname) };
        let poster = self.find_image(d, &["poster".to_string(), "cover".to_string(), "folder".to_string()]);
        let mut stems = vec!["backdrop".to_string(), "fanart".to_string(), "background".to_string()];
        if let Some(v) = &video {
            stems.push(format!("{}.thumb", stem_of(v)));
        }
        let backdrop = self.find_image(d, &stems);
        let logo = self.find_image(d, &["logo".to_string()]);
        let mut m = self.build_movie(d, video.as_deref(), &info, title, year, poster, backdrop, logo);
        if !parts.is_empty() {
            m["parts"] = json!(parts);
        }
        Some(m)
    }

    /// The parts of a split film that `video` (part 1) starts, in order; empty when it isn't one.
    fn film_parts(&mut self, video: &Path, siblings: &[PathBuf]) -> Vec<Value> {
        let p = match part_of(&stem_of(video)) {
            Some(p) if p.1 == 1 => p,
            _ => return vec![],
        };
        let mut found: std::collections::BTreeMap<u32, PathBuf> = std::collections::BTreeMap::new();
        found.insert(1, video.to_path_buf());
        for f in siblings {
            if let Some(q) = part_of(&stem_of(f)) {
                if q.0 == p.0 && !found.contains_key(&q.1) {
                    found.insert(q.1, f.clone());
                }
            }
        }
        if found.len() < 2 {
            return vec![];
        }
        found.iter().map(|(n, f)| json!({"part": n, "video": self.media_url(Some(f.as_path())), "videoPath": self.rel(f)})).collect()
    }

    fn scan_loose_movie(&mut self, f: &Path, pretty: bool) -> Option<Value> {
        let own = ext_of(f);
        let stem = stem_of(f);
        let mut twins = vec![f.to_path_buf()];
        for e in VIDEO_EXT {
            if e != own {
                let t = f.with_file_name(format!("{}.{}", stem, e));
                if t.exists() && is_video(&t) {
                    twins.push(t);
                }
            }
        }
        if twins.len() > 1 && !self.prefer_native(twins).iter().any(|x| x == f) {
            return None;
        }
        let parent = f.parent().unwrap_or(Path::new("")).to_path_buf();
        let p = part_of(&stem);
        let sibs: Vec<PathBuf> = if p.is_some() { list_dir(&parent).into_iter().filter(|s| s != f && is_video(s)).collect() } else { vec![] };
        if let Some((base, n)) = &p {
            if *n > 1 && sibs.iter().any(|s| part_of(&stem_of(s)) == Some((base.clone(), 1))) {
                return None; // a later part of a split film: part 1 carries it
            }
        }
        let parts = if p.is_some() { self.film_parts(f, &sibs) } else { vec![] };
        let info = self.title_info(f, None);
        let name = if parts.is_empty() { stem.clone() } else { part_base(&stem) };
        let (title, year) = if pretty { pretty_name(&name, false) } else { split_title_year(&name) };
        let poster = self.find_image(&parent, &[format!("{}.poster", stem), stem.clone()]);
        let backdrop = self.find_image(&parent, &[format!("{}.backdrop", stem), format!("{}.thumb", stem)]);
        let mut m = self.build_movie(f, Some(f), &info, title, year, poster, backdrop, None);
        if !parts.is_empty() {
            m["parts"] = json!(parts);
        }
        Some(m)
    }

    #[allow(clippy::too_many_arguments)]
    fn build_movie(&mut self, node: &Path, video: Option<&Path>, info: &Value, title: String, year: Option<i64>, poster: Option<PathBuf>, backdrop: Option<PathBuf>, logo: Option<PathBuf>) -> Value {
        let backdrop_v = {
            let a = self.media_url(backdrop.as_deref());
            if truthy(Some(&a)) {
                a
            } else if truthy(info.get("backdrop_url")) {
                info["backdrop_url"].clone()
            } else {
                video.map(|v| self.thumb_url(v, 1280)).unwrap_or(Value::Null)
            }
        };
        let poster_v = or_v(Some(&self.media_url(poster.as_deref())), info.get("poster_url").cloned().unwrap_or(Value::Null));
        let subs = video.map(|v| self.subtitles_for(v)).unwrap_or_default();
        json!({
            "id": self.rel(node),
            "type": "movie",
            "title": or_v(info.get("title"), json!(title)),
            "year": or_v(info.get("year"), json!(year)),
            "description": get_d(info, "description", json!("")),
            "genres": get_d(info, "genres", json!([])),
            "maturity": get_d(info, "maturity", json!("")),
            "runtime": get_d(info, "runtime", Value::Null),
            "cast": get_d(info, "cast", json!([])),
            "featured": truthy(info.get("featured")),
            "skipIntro": get_d(info, "skipIntro", Value::Null),
            "poster": poster_v,
            "backdrop": backdrop_v,
            "logo": self.media_url(logo.as_deref()),
            "native": video.map(is_native).unwrap_or(false),
            "video": self.media_url(video),
            "videoPath": video.map(|v| json!(self.rel(v))).unwrap_or(Value::Null),
            "altVideos": video.map(|v| self.twin_copies(v)).unwrap_or_default(),
            "subtitles": subs,
            "added": or_v(info.get("added"), json!(mtime(video.unwrap_or(node)))),
            "tmdbId": get_d(info, "tmdb_id", Value::Null),
            "rating": get_d(info, "rating", Value::Null),
            "available": video.is_some(),
        })
    }

    /// A show folder (or, with files/key/name, a group of loose episode files).
    fn scan_show(&mut self, d: &Path, files: Option<Vec<PathBuf>>, key: Option<String>, name: Option<String>, pretty: bool) -> Value {
        let tkey = key.unwrap_or_else(|| self.rel(d));
        let info = self.title_info(d, Some(&tkey));
        let no = json!({});
        let meta = info.get("episodes").filter(|v| v.is_object()).unwrap_or(&no);
        let epfiles = info.get("epfiles").filter(|v| v.is_object()).unwrap_or(&no);
        let grouped = files.is_some();
        let mut vids = match files {
            Some(f) => f,
            None => {
                let mut v = vec![];
                rglob_videos(d, &mut v);
                v
            }
        };
        vids.sort();
        let dname = name_of(d);
        let mut episodes: Vec<Value> = vec![];
        let mut hidden: Vec<Value> = vec![];
        for f in self.prefer_native(vids) {
            let relf = self.rel(&f);
            let ov = epfiles.get(&relf).filter(|v| v.is_object()).unwrap_or(&no);
            let stem = stem_of(&f);
            let parent = f.parent().unwrap_or(d).to_path_buf();
            let pname = name_of(&parent);
            let mut season: Option<i64> = None;
            let mut number: Option<i64> = None;
            let mut after_ep = None;
            let mut after_anime = None;
            let mut s_form = false;
            if let Some(c) = caps(ep_re(), &stem) {
                season = grp_i(&c, 1, 3);
                number = grp_i(&c, 2, 4);
                after_ep = c.get(0).map(|m| m.end());
                s_form = c.get(1).is_some();
            } else if let Some(c) = caps(anime_ep(), &stem) {
                number = grp_i(&c, 1, 0);
                after_anime = c.get(0).map(|m| m.end());
            }
            if season.is_none() && parent != d && is_match(re!(r"(?i)^\s*(specials?|season\s*0+|s0+)\s*$"), &pname) {
                season = Some(0);
            }
            if season.is_none() {
                season = if parent == d && !grouped {
                    Some(caps(season_only(), &dname).and_then(|c| grp_i(&c, 1, 2)).unwrap_or(1))
                } else {
                    Some(caps(re!(r"(?i)(?:season|series|\bs)\s*(\d+)"), &pname).and_then(|c| grp_i(&c, 1, 0)).unwrap_or(1))
                };
            }
            if number.is_none() {
                number = Some(caps(re!(r"(\d+)"), &stem).and_then(|c| grp_i(&c, 1, 0)).unwrap_or(episodes.len() as i64 + 1));
            }
            let mut season = season.unwrap_or(1);
            let mut number = number.unwrap_or(1);
            let ep_title = episode_title(&stem, after_ep, after_anime, number);
            // a double episode ("S01E16-E17"): the file also covers number+1..=end (server.py _episode_end)
            let mut ep_end: Option<i64> = None;
            if let (true, Some(a)) = (s_form, after_ep) {
                if let Some(c) = caps(re!(r"^(?:[\s._-]*[Ee](\d{1,3}))+"), &stem[a..]) {
                    if let Some(end) = grp_i(&c, 1, 0) {
                        if end > number && end <= number + 5 {
                            ep_end = Some(end);
                        }
                    }
                }
            }
            if let Some(v) = ov.get("season").filter(|v| !v.is_null()).and_then(to_int) {
                season = v;
            }
            if let Some(v) = ov.get("episode").filter(|v| !v.is_null()).and_then(to_int) {
                if v != number {
                    ep_end = None;
                }
                number = v;
            }
            let key = format!("S{:02}E{:02}", season, number);
            let em = meta.get(&key).filter(|v| v.is_object()).unwrap_or(&no);
            let title = or_v(em.get("title"), json!(ep_title.replace('.', " ")));
            if truthy(ov.get("hidden")) {
                hidden.push(json!({"videoPath": relf, "season": season, "episode": number, "key": key, "title": title}));
                continue;
            }
            let thumb = self.find_image(&parent, &[stem.clone(), format!("{}.thumb", stem)]);
            let thumb_v = {
                let m = self.media_url(thumb.as_deref());
                if truthy(ov.get("thumb")) {
                    ov["thumb"].clone()
                } else if truthy(Some(&m)) {
                    m
                } else if truthy(em.get("still")) {
                    em["still"].clone()
                } else {
                    self.thumb_url(&f, 640)
                }
            };
            let subs = self.subtitles_for(&f);
            episodes.push(json!({
                "id": relf,
                "key": key,
                "season": season,
                "episode": number,
                "title": title,
                "description": get_d(em, "description", json!("")),
                "runtime": get_d(em, "runtime", Value::Null),
                "thumb": thumb_v,
                "file": name_of(&f),
                "native": is_native(&f),
                "video": self.media_url(Some(&f)),
                "videoPath": relf,
                "subtitles": subs,
                "added": mtime(&f),
            }));
            if let (Some(end), Some(last)) = (ep_end, episodes.last_mut()) {
                last["episodeEnd"] = json!(end);
            }
        }
        sort_episodes(&mut episodes);
        // a season pack dropped in as the show folder ("Breaking.Bad.S02.1080p.BluRay-GRP") reads like the extra folders
        let season_pack = matches!(find(season_only(), &dname), Some((s, _)) if s > 0);
        let (title, year) = match name {
            Some(n) => (n, None),
            None if pretty || season_pack => pretty_name(&dname, true),
            None => split_title_year(&dname),
        };
        let art = |me: &mut Self, stems: &[&str]| -> Value {
            if grouped {
                Value::Null
            } else {
                let stems: Vec<String> = stems.iter().map(|s| s.to_string()).collect();
                let p = me.find_image(d, &stems);
                me.media_url(p.as_deref())
            }
        };
        let poster = art(self, &["poster", "cover", "folder"]);
        let backdrop = art(self, &["backdrop", "fanart", "background"]);
        let logo = art(self, &["logo"]);
        let seasons: BTreeSet<i64> = episodes.iter().filter_map(|e| e["season"].as_i64()).collect();
        let added = episodes.iter().filter_map(|e| e["added"].as_f64()).fold(None, |a: Option<f64>, b| Some(a.map_or(b, |x| x.max(b)))).unwrap_or_else(|| mtime(d));
        json!({
            "id": tkey,
            "type": "show",
            "title": or_v(info.get("title"), json!(title)),
            "year": or_v(info.get("year"), json!(year)),
            "description": get_d(&info, "description", json!("")),
            "genres": get_d(&info, "genres", json!([])),
            "maturity": get_d(&info, "maturity", json!("")),
            "cast": get_d(&info, "cast", json!([])),
            "featured": truthy(info.get("featured")),
            "skipIntro": get_d(&info, "skipIntro", Value::Null),
            "poster": or_v(Some(&poster), get_d(&info, "poster_url", Value::Null)),
            "backdrop": or_v(Some(&backdrop), get_d(&info, "backdrop_url", Value::Null)),
            "logo": logo,
            "tmdbId": get_d(&info, "tmdb_id", Value::Null),
            "rating": get_d(&info, "rating", Value::Null),
            "available": !episodes.is_empty(),
            "episodes": episodes,
            "hiddenEpisodes": hidden,
            "seasons": seasons.into_iter().collect::<Vec<_>>(),
            "added": added,
        })
    }

    fn movie_entry(&mut self, e: &Path, titles: &mut Vec<Value>) {
        let t = if is_dir_fast(&e) {
            self.scan_movie_folder(e, true, true)
        } else if is_video(e) {
            self.scan_loose_movie(e, true)
        } else {
            None
        };
        titles.extend(t);
    }

    fn show_dir_entries(&mut self, d: &Path, titles: &mut Vec<Value>, loose: &mut Vec<PathBuf>) {
        for e in sorted_ci(list_dir(d)) {
            if name_of(&e).starts_with('.') {
                continue;
            }
            if is_dir_fast(&e) {
                let t = self.scan_show(&e, None, None, None, true);
                if t["episodes"].as_array().map(|a| !a.is_empty()).unwrap_or(false) || truthy(t.get("tmdbId")) {
                    titles.push(t);
                }
            } else if is_video(&e) {
                loose.push(e);
            }
        }
    }

    fn classify(&mut self, e: &Path, titles: &mut Vec<Value>, loose: &mut Vec<PathBuf>) {
        if is_dir_fast(&e) {
            let n = name_of(e);
            if is_extra_dir_name(&n) {
                return;
            }
            let mut vids = vec![];
            videos_in(e, 3, &mut vids);
            if vids.is_empty() {
                if e.join("info.json").exists() || overlay_path(&self.lib.data, &self.rel(e)).exists() {
                    self.movie_entry(e, titles);
                }
                return;
            }
            let season_dir = list_dir(e).iter().any(|x| is_dir_fast(x) && is_match(re!(r"(?i)^\s*(season|series|s)[\s._-]*\d{1,2}\b"), &name_of(x)));
            let ep_named = vids.iter().any(|v| {
                let s = stem_of(v);
                is_match(ep_re(), &s) || season_ep().iter().any(|rx| is_match(rx, &s))
            });
            if season_dir || ep_named || (is_match(season_only(), &n) && vids.len() > 1) {
                let t = self.scan_show(e, None, None, None, true);
                titles.push(t);
            } else {
                self.movie_entry(e, titles);
            }
        } else if is_video(e) {
            if parse_media_name(&self.rel(e)).episode {
                loose.push(e.to_path_buf());
            } else {
                self.movie_entry(e, titles);
            }
        }
    }

    /// Scan one extra library folder. Returns (titles, status).
    fn scan_root(&mut self, root: &Root) -> (Vec<Value>, Value) {
        let p = root.path.clone();
        if !p.is_dir() {
            return (vec![], json!({"status": "missing", "count": 0, "error": "Not connected - the folder isn't there (is the drive mounted?)"}));
        }
        let entries = match std::fs::read_dir(&p) {
            Ok(rd) => {
                drop(rd);
                sorted_ci(list_dir(&p).into_iter().filter(|x| !name_of(x).starts_with('.')).collect())
            }
            Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => {
                return (vec![], json!({"status": "denied", "count": 0, "error": "macOS needs to allow Terminal to access this folder - click Allow on the prompt, or open System Settings → Privacy & Security → Files and Folders (or Full Disk Access) and turn on Terminal."}));
            }
            Err(e) => return (vec![], json!({"status": "missing", "count": 0, "error": e.to_string()})),
        };
        let mut titles: Vec<Value> = vec![];
        let mut loose: Vec<PathBuf> = vec![];
        match root.kind.as_str() {
            "movies" => {
                for e in &entries {
                    self.movie_entry(e, &mut titles);
                }
            }
            "shows" => self.show_dir_entries(&p, &mut titles, &mut loose),
            _ => {
                let mut done: Vec<&str> = vec![];
                if p.join("movies").is_dir() {
                    for e in sorted_ci(list_dir(&p.join("movies"))) {
                        if !name_of(&e).starts_with('.') {
                            self.movie_entry(&e, &mut titles);
                        }
                    }
                    done.push("movies");
                }
                if p.join("shows").is_dir() {
                    self.show_dir_entries(&p.join("shows"), &mut titles, &mut loose);
                    done.push("shows");
                }
                for e in &entries {
                    if !done.contains(&name_of(e).as_str()) {
                        self.classify(e, &mut titles, &mut loose);
                    }
                }
            }
        }
        // loose episode files (no show folder) are grouped by show name
        let mut groups: Vec<(String, String, Vec<PathBuf>)> = vec![];
        for f in loose {
            let pm = parse_media_name(&self.rel(&f));
            let name = if !pm.title.is_empty() { pm.title } else { pm.hint.filter(|h| !h.is_empty()).unwrap_or_else(|| "Unknown show".to_string()) };
            let nk = nkey(&name);
            let k = if nk.is_empty() { name.to_lowercase() } else { nk };
            match groups.iter_mut().find(|g| g.0 == k) {
                Some(g) => g.2.push(f),
                None => groups.push((k, name, vec![f])),
            }
        }
        for (k, name, files) in groups {
            let key = format!("@{}/~show/{}", root.id, quote(&k));
            let t = self.scan_show(&p, Some(files), Some(key), Some(name), false);
            titles.push(t);
        }
        for t in titles.iter_mut() {
            t["root"] = json!(root.id);
        }
        let n = titles.len();
        (titles, json!({"status": "ok", "count": n, "error": ""}))
    }
}

fn sort_episodes(eps: &mut [Value]) {
    eps.sort_by(|a, b| {
        (a["season"].as_i64(), a["episode"].as_i64(), a["id"].as_str().unwrap_or("")).cmp(&(b["season"].as_i64(), b["episode"].as_i64(), b["id"].as_str().unwrap_or("")))
    });
}

/// Pieces of the same show or film become one title, whichever library folders they're in (Rust core only: server.py
/// kept each folder apart). Same TMDB id = same title; unmatched pieces join by title (+year) only when that's
/// unambiguous. A show's episodes are unioned per (season, episode): the best copy plays (this computer's main folder,
/// then other local folders, then remote ones like Google Drive; then the higher resolution in the file name) and the
/// other copies' ids are listed in the episode's "copies". Every folded-in title id is kept in "merged" / "copies" so
/// old ids (watch progress, links, lists) still resolve.
fn merge_titles(titles: Vec<Value>, roots: &[Root]) -> Vec<Value> {
    merge_titles_q(titles, roots, false)
}

/// `best_first`: "Keep only the best copy of each episode" — across folders the higher-quality copy plays.
fn merge_titles_q(titles: Vec<Value>, roots: &[Root], best_first: bool) -> Vec<Value> {
    let rank = |t: &Value| -> (i32, bool) {
        let rid = root_id(t);
        let r = roots.iter().find(|r| r.id == rid).map(|r| if r.main { 0 } else if r.remote { 2 } else { 1 }).unwrap_or(3);
        (r, !truthy(t.get("available")))
    };
    let year_of = |t: &Value| t.get("year").filter(|v| truthy(Some(v))).and_then(to_int);
    struct Bucket {
        tmdb: Option<(String, String, i64)>,
        items: Vec<Value>,
    }
    let mut buckets: Vec<Bucket> = vec![];
    let mut by_tmdb: HashMap<(String, String, i64), usize> = HashMap::new();
    let mut rest: Vec<Value> = vec![];
    for t in titles {
        if truthy(t.get("tmdbId")) {
            let k = (String::new(), s_of(&t, "type").to_string(), t.get("tmdbId").and_then(to_int).unwrap_or(0));
            match by_tmdb.get(&k) {
                Some(&i) => buckets[i].items.push(t),
                None => {
                    by_tmdb.insert(k.clone(), buckets.len());
                    buckets.push(Bucket { tmdb: Some(k), items: vec![t] });
                }
            }
        } else {
            rest.push(t);
        }
    }
    let mut by_name: HashMap<(String, String, String), Vec<usize>> = HashMap::new();
    for t in rest {
        let nk = (String::new(), s_of(&t, "type").to_string(), nkey(&py_str(t.get("title"))));
        let ty = year_of(&t);
        let mut target: Option<usize> = None;
        // an unmatched piece joins a matched title of the same name only when exactly one fits (two shows called the
        // same thing from different years stay apart unless the piece's year picks one)
        let fits: Vec<usize> = buckets.iter().enumerate().filter(|(_, b)| match &b.tmdb {
            Some(k) if k.1 == nk.1 => {
                let head = &b.items[0];
                let hy = year_of(head);
                nkey(&py_str(head.get("title"))) == nk.2 && (ty.is_none() || hy.is_none() || (ty.unwrap_or(0) - hy.unwrap_or(0)).abs() <= 1)
            }
            _ => false,
        }).map(|(i, _)| i).collect();
        // same folder first (as server.py did), else another folder's title when it's the only one that fits
        let here = root_id(&t);
        if let Some(&i) = fits.iter().find(|&&i| root_id(&buckets[i].items[0]) == here) {
            target = Some(i);
        } else if fits.len() == 1 {
            target = Some(fits[0]);
        }
        if target.is_none() {
            if let Some(list) = by_name.get(&nk) {
                let fit: Vec<usize> = list.iter().copied().filter(|&i| {
                    let head = &buckets[i].items[0];
                    !truthy(t.get("year")) || !truthy(head.get("year")) || t.get("year") == head.get("year")
                }).collect();
                if let Some(&i) = fit.iter().find(|&&i| root_id(&buckets[i].items[0]) == here) {
                    target = Some(i);
                } else if fit.len() == 1 {
                    target = Some(fit[0]);
                }
            }
        }
        match target {
            Some(i) => buckets[i].items.push(t),
            None => {
                by_name.entry(nk).or_default().push(buckets.len());
                buckets.push(Bucket { tmdb: None, items: vec![t] });
            }
        }
    }
    let mut out = vec![];
    for b in buckets {
        let mut group = b.items;
        if group.len() == 1 {
            out.push(group.remove(0));
            continue;
        }
        group.sort_by_key(|t| rank(t));
        let meta_i = group.iter().position(|g| truthy(g.get("tmdbId"))).unwrap_or(0);
        let mut roots_in: Vec<String> = group.iter().map(root_id).collect::<BTreeSet<_>>().into_iter().collect();
        roots_in.sort();
        if s_of(&group[0], "type") == "movie" {
            let prim_i = group.iter().position(|g| truthy(g.get("available"))).unwrap_or(0);
            let mut prim = group[prim_i].clone();
            if !truthy(prim.get("tmdbId")) && meta_i != prim_i {
                for f in ["title", "year", "description", "genres", "maturity", "runtime", "cast", "poster", "backdrop", "tmdbId", "rating"] {
                    if truthy(group[meta_i].get(f)) {
                        prim[f] = group[meta_i][f].clone();
                    }
                }
            }
            let pid = prim["id"].clone();
            prim["copies"] = json!(group.iter().filter(|g| g["id"] != pid).map(|g| g["id"].clone()).collect::<Vec<_>>());
            prim["roots"] = json!(roots_in);
            out.push(prim);
        } else {
            let mut base = if truthy(group[meta_i].get("tmdbId")) { group[meta_i].clone() } else { group[0].clone() };
            // every copy of each (season, episode), best first: the group is already in folder order (main, local,
            // remote; available first); within a folder rank, the higher resolution in the file name wins
            // (one folder only: the first copy wins and nothing extra is recorded, exactly as server.py did)
            let cross = roots_in.len() > 1;
            let mut by_key: BTreeMap<(i64, i64), Vec<(crate::bestcopy::Score, i32, i64, Value)>> = BTreeMap::new();
            let mut order: Vec<(i64, i64)> = vec![];
            for g in &group {
                let gr = rank(g).0;
                for e in g.get("episodes").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
                    let k = (e["season"].as_i64().unwrap_or(0), e["episode"].as_i64().unwrap_or(0));
                    let h = if cross { name_height(&py_str(e.get("file"))) } else { 0 };
                    let slot = by_key.entry(k).or_insert_with(|| {
                        order.push(k);
                        vec![]
                    });
                    // "Keep only the best copy": the higher-quality copy plays wherever it lives; else folder order
                    let q = if best_first && cross { crate::bestcopy::score(&py_str(e.get("file")), e.get("size").and_then(|v| v.as_u64()).unwrap_or(0)) } else { (0, 0, 0, 0, 0, 0) };
                    slot.push((q, gr, -h, e));
                }
            }
            let mut eps: Vec<Value> = vec![];
            for k in order {
                let mut copies = by_key.remove(&k).unwrap_or_default();
                copies.sort_by(|a, b| b.0.cmp(&a.0).then((a.1, a.2).cmp(&(b.1, b.2))));
                let mut it = copies.into_iter();
                let mut best = it.next().map(|c| c.3).unwrap_or(Value::Null);
                let others: Vec<Value> = it.map(|c| c.3["id"].clone()).filter(|v| *v != best["id"]).collect();
                if cross && !others.is_empty() {
                    best["copies"] = json!(others);
                }
                eps.push(best);
            }
            sort_episodes(&mut eps);
            let seasons: BTreeSet<i64> = eps.iter().filter_map(|e| e["season"].as_i64()).collect();
            base["seasons"] = json!(seasons.into_iter().collect::<Vec<_>>());
            base["available"] = json!(!eps.is_empty());
            base["episodes"] = json!(eps);
            base["added"] = json!(group.iter().map(|g| g.get("added").and_then(|v| v.as_f64()).unwrap_or(0.0)).fold(0.0_f64, f64::max));
            for f in ["poster", "backdrop"] {
                if !truthy(base.get(f)) {
                    base[f] = group.iter().map(|g| g.get(f)).find(|v| truthy(*v)).flatten().cloned().unwrap_or(Value::Null);
                }
            }
            let bid = base["id"].clone();
            base["merged"] = json!(group.iter().filter(|g| g["id"] != bid).map(|g| g["id"].clone()).collect::<Vec<_>>());
            base["roots"] = json!(roots_in);
            out.push(base);
        }
    }
    out
}

/// The vertical resolution a file name advertises (2160p / 4K / 1080p / 720p / 480p), 0 when it doesn't say.
fn name_height(name: &str) -> i64 {
    let n = name.to_lowercase();
    for (tag, h) in [("2160p", 2160), ("4k", 2160), ("uhd", 2160), ("1440p", 1440), ("1080p", 1080), ("1080i", 1080), ("720p", 720), ("576p", 576), ("480p", 480)] {
        if n.contains(tag) {
            return h;
        }
    }
    0
}

fn lang_name(code: &str) -> Option<&'static str> {
    Some(match code {
        "en" | "eng" => "English",
        "es" | "spa" => "Spanish",
        "fr" | "fre" => "French",
        "de" | "ger" => "German",
        "it" => "Italian",
        "pt" => "Portuguese",
        "ro" | "rum" => "Romanian",
        "ja" | "jpn" => "Japanese",
        "ko" | "kor" => "Korean",
        "zh" => "Chinese",
        "ru" => "Russian",
        "ar" => "Arabic",
        "nl" => "Dutch",
        "pl" => "Polish",
        "tr" => "Turkish",
        "hi" => "Hindi",
        "sv" => "Swedish",
        "da" => "Danish",
        "no" => "Norwegian",
        "fi" => "Finnish",
        "el" => "Greek",
        "he" => "Hebrew",
        "hu" => "Hungarian",
        "cs" => "Czech",
        "th" => "Thai",
        "vi" => "Vietnamese",
        "id" => "Indonesian",
        "ms" => "Malay",
        "uk" => "Ukrainian",
        "bg" => "Bulgarian",
        "hr" => "Croatian",
        "sr" => "Serbian",
        "fa" => "Persian",
        "pb" | "pt-br" => "Portuguese (BR)",
        "zh-cn" => "Chinese (Simplified)",
        "zh-tw" => "Chinese (Traditional)",
        _ => return None,
    })
}

/// SubRip -> WebVTT (what browsers and the players expect from /subs/).
pub fn srt_to_vtt(text: &str) -> String {
    let text = text.replace("\r\n", "\n");
    let text = text.trim_start_matches('\u{feff}');
    format!("WEBVTT\n\n{}", sub(re!(r"(\d{2}:\d{2}:\d{2}),(\d{3})"), text, "$1.$2"))
}


// ---- HTTP endpoints (plugged in through routes.rs) ----

/// What a serialised /api/library answer depends on.
#[derive(Clone, PartialEq, Eq)]
struct LibKey {
    stamp: u64,
    meta: u64,
    pending: usize,
    slot: u64,
    can_manage: bool,
    can_admin: bool,
    can_delete: bool,
}

type LibCache = Mutex<Vec<(LibKey, f64, crate::http::Data)>>;

fn lib_cache() -> &'static LibCache {
    static C: OnceLock<LibCache> = OnceLock::new();
    C.get_or_init(|| Mutex::new(Vec::new()))
}

/// While a big library's ratings / tags are being looked up, the meta layer changes many times a second, and an exact
/// key would rebuild (copy, layer and serialise every title) on every request: a 10,000-title library spent ~0.65 s
/// per answer doing that. An answer for the same scan and the same rights made under a second ago is reused even if
/// the meta moved since - a newly cached rating shows a moment later, never a changed file list.
const META_GRACE: f64 = 1.0;

fn lib_build_lock() -> &'static Mutex<()> {
    static L: OnceLock<Mutex<()>> = OnceLock::new();
    L.get_or_init(|| Mutex::new(()))
}

fn lib_cache_get(k: &LibKey) -> Option<crate::http::Data> {
    let c = lib_cache().lock().unwrap_or_else(|e| e.into_inner());
    if let Some((_, _, b)) = c.iter().find(|(kk, _, _)| kk == k) {
        return Some(b.clone());
    }
    let t = now();
    c.iter()
        .filter(|(kk, at, _)| kk.stamp == k.stamp && kk.can_manage == k.can_manage && kk.can_admin == k.can_admin && kk.can_delete == k.can_delete && t - at < META_GRACE)
        .max_by(|a, b| a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal))
        .map(|(_, _, b)| b.clone())
}

fn lib_cache_put(k: LibKey, b: crate::http::Data) {
    let mut c = lib_cache().lock().unwrap_or_else(|e| e.into_inner());
    // only answers for the current scan are worth keeping (recent ones of another meta serve the grace above)
    let t = now();
    c.retain(|(kk, at, _)| kk.stamp == k.stamp && kk != &k && (kk.meta == k.meta && kk.slot == k.slot || t - at < META_GRACE));
    c.truncate(7);
    // a 10,000-title answer is tens of MB: keep the kept copies together under 64 MB (always at least the new one)
    let mut total: usize = b.len();
    let mut keep = Vec::new();
    for e in c.drain(..).rev() {
        if total + e.2.len() <= 64 << 20 {
            total += e.2.len();
            keep.push(e);
        }
    }
    keep.reverse();
    *c = keep;
    c.push((k, t, b));
}

/// /api/library/sizes answer and when it was made (generation, time, bytes); see the endpoint.
fn sizes_cache() -> &'static Mutex<(u64, f64, Option<crate::http::Data>)> {
    static C: OnceLock<Mutex<(u64, f64, Option<crate::http::Data>)>> = OnceLock::new();
    C.get_or_init(|| Mutex::new((0, 0.0, None)))
}

fn sizes_cache_get() -> Option<crate::http::Data> {
    let c = sizes_cache().lock().unwrap_or_else(|e| e.into_inner());
    if now() - c.1 < 20.0 {
        c.2.clone()
    } else {
        None
    }
}

fn sizes_cache_put(b: crate::http::Data) {
    let mut c = sizes_cache().lock().unwrap_or_else(|e| e.into_inner());
    c.1 = now();
    c.2 = Some(b);
}

/// libdelete.invalidate in the Python server: forget the cached file sizes
pub fn sizes_invalidate() {
    let mut c = sizes_cache().lock().unwrap_or_else(|e| e.into_inner());
    c.0 += 1;
    c.1 = 0.0;
    c.2 = None;
}

pub fn endpoints(c: &crate::routes::Ctx) -> Option<crate::http::Resp> {
    if !(c.get() && matches!(c.path, "/api/library" | "/api/library/sizes")) {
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
        if path == "/api/library" {
            let can_admin = if a.active { a.can("settings") } else { can_manage }; // accounts.py can_admin: perms["settings"] (device limits apply)
            let can_delete = if a.active { a.can("delete") } else { can_manage };
            let (scan, stamp) = app.lib.scan_shared_stamped();
            // The answer only changes with a new scan, new cached ratings/tags, or the caller's rights: reuse the
            // serialised bytes until one of those changes (and at least every 10 s, so missing ratings get queued
            // again). Saves a deep copy, the meta layer and serialising thousands of titles on every request.
            let key = stamp.map(|st| LibKey { stamp: st, meta: app.cat.meta_gen(), pending: app.cat.meta_pending(), slot: (now() / 10.0) as u64, can_manage, can_admin, can_delete });
            if let Some(k) = &key {
                if let Some(b) = lib_cache_get(k) {
                    return Ok(Resp { status: 200, headers: Resp::json(&Value::Null, 200).headers, body: crate::http::Body::Bytes(b) });
                }
            }
            // One build at a time: a miss copies every title (hundreds of MB at 10,000 titles) and serialises tens of
            // MB, and many viewers missing together each did it (the 32-viewer bench peaked at 2.7 GB on Linux and
            // 3.4 GB on macOS, against Python's 1.9 / 1.6). Whoever waited usually finds the answer just made.
            let _one = lib_build_lock().lock().unwrap_or_else(|e| e.into_inner());
            if let Some(k) = &key {
                if let Some(b) = lib_cache_get(k) {
                    return Ok(Resp { status: 200, headers: Resp::json(&Value::Null, 200).headers, body: crate::http::Body::Bytes(b) });
                }
            }
            let mut lib = (*scan).clone();
            drop(scan);
            lib["artPending"] = json!(0);
            // cached age ratings / tags / counts on top of the scan, as the Python server does (libmeta.rs)
            let pending = crate::libmeta::layer(&app.cat, &mut lib);
            lib["ratingPending"] = json!(pending);
            lib["canManage"] = json!(can_manage);
            // server settings (owner / co-owner once accounts exist) and deleting from the library
            lib["canAdmin"] = json!(can_admin);
            lib["canDelete"] = json!(can_delete);
            lib["version"] = json!(crate::APP_VERSION);
            lib["online"] = json!(true);
            if !can_manage {
                // visitors get folder names, never paths on this computer
                let slim: Vec<Value> = lib["folders"].as_array().cloned().unwrap_or_default().iter()
                    .map(|f| json!({"id": f["id"], "name": f["name"], "status": f["status"], "main": f["main"], "remote": f["remote"]})).collect();
                lib["folders"] = json!(slim);
            } else {
                crate::tidy::maybe_auto_tidy(c, &lib);
                let (groups, files) = crate::tidy::review_counts(c);
                lib["reviewCount"] = json!(groups);
                lib["reviewFiles"] = json!(files);
            }
            let resp = Resp::json(&lib, 200);
            if let (Some(mut k), crate::http::Body::Bytes(b)) = (key, &resp.body) {
                // the meta layer may have just queued look-ups (pending changed): key on the state after it
                k.meta = app.cat.meta_gen();
                k.pending = app.cat.meta_pending();
                lib_cache_put(k, b.clone());
            }
            return Ok(resp);
        }
        if path == "/api/library/sizes" {
            // per-title / per-episode file sizes for Library -> Select
            if !can_manage {
                return Ok(Resp::error(403, "Only the host can do that"));
            }
            // reused for 20 s and dropped by any add / delete / rename (Library::invalidate), like libdelete.sizes in
            // the Python server: one stat per video file is slow on a cloud mount
            if let Some(b) = sizes_cache_get() {
                return Ok(Resp { status: 200, headers: Resp::json(&Value::Null, 200).headers, body: crate::http::Body::Bytes(b) });
            }
            let lib = app.lib.scan_shared();
            let mut out = serde_json::Map::new();
            let roots = app.lib.roots();
            // one stat per file, as libdelete._size does (the ids come from the scan, so no realpath / folder check)
            let size = |rel: Option<&str>| {
                rel.and_then(|r| app.lib.inner.lib_path(&roots, r)).and_then(|f| f.metadata().or_else(|_| f.symlink_metadata()).ok()).map(|m| m.len()).unwrap_or(0)
            };
            // the folder a title id lives in ("@gdrive/..." -> that folder, anything else -> the main library)
            let remote_of = |id: &str| -> bool {
                let first = id.split("/~show/").next().unwrap_or("");
                match first.strip_prefix('@') {
                    Some(rest) => roots.iter().find(|r| r.id == rest.split('/').next().unwrap_or("")).map(|r| r.remote).unwrap_or(false),
                    None => false,
                }
            };
            let empty: Vec<Value> = Vec::new();
            for t in lib["titles"].as_array().unwrap_or(&empty) {
                if !truthy(t.get("available")) {
                    continue;
                }
                let id = match t["id"].as_str() {
                    Some(i) => i.to_string(),
                    None => continue,
                };
                if t["type"] == "show" {
                    let mut per = serde_json::Map::new();
                    let mut total = 0u64;
                    for e in t["episodes"].as_array().unwrap_or(&empty) {
                        if let Some(vp) = e["videoPath"].as_str() {
                            let n = size(Some(vp));
                            total += n;
                            per.insert(vp.to_string(), json!(n));
                        }
                    }
                    let remote = remote_of(&id);
                    out.insert(id, json!({"bytes": total, "files": per, "remote": remote}));
                } else {
                    let remote = remote_of(&id);
                    out.insert(id, json!({"bytes": size(t["videoPath"].as_str()), "files": null, "remote": remote}));
                }
            }
            let resp = Resp::json(&json!({ "sizes": out }), 200);
            if let crate::http::Body::Bytes(b) = &resp.body {
                sizes_cache_put(b.clone());
            }
            return Ok(resp);
        }
    }
    Err("Unknown endpoint".into())
}

#[cfg(test)]
mod tests {
    #[test]
    fn extras_are_recognised() {
        for n in ["Making of The Matrix", "The.Matrix.1999-deleted", "Gag Reel", "Behind.The.Scenes", "Bloopers", "Film-featurette", "Teaser 2"] {
            assert!(super::is_extra_file(n), "{n}");
        }
        for n in ["The.Matrix.1999.1080p", "Show - S02E05 - The Interview", "Show 2x05 Making Of", "Inception (2010)"] {
            assert!(!super::is_extra_file(n), "{n}");
        }
        assert!(super::is_extra_dir_name("Behind The Scenes") && super::is_extra_dir_name("Extras"));
        assert!(!super::is_extra_dir_name("Shorts") && super::is_extra_subdir_name("Shorts"));
        assert!(!super::is_extra_subdir_name("Season 1") && !super::is_extra_subdir_name("Specials"));
    }

    use super::*;

    #[test]
    fn titles_and_years() {
        assert_eq!(split_title_year("The Matrix (1999)"), ("The Matrix".to_string(), Some(1999)));
        assert_eq!(split_title_year("The.Matrix.1999"), ("The Matrix".to_string(), Some(1999)));
        assert_eq!(split_title_year("Kill Bill Vol. 1 [2003]"), ("Kill Bill Vol. 1".to_string(), Some(2003)));
        assert_eq!(split_title_year("Mr. Robot"), ("Mr. Robot".to_string(), None));
        assert_eq!(split_title_year("Blade_Runner"), ("Blade Runner".to_string(), None));
    }

    #[test]
    fn release_names() {
        assert_eq!(clean_title("The.Matrix.1999.1080p.BluRay.x264-SPARKS"), ("The Matrix".to_string(), Some(1999)));
        assert_eq!(clean_title("1917"), ("1917".to_string(), None));
        assert_eq!(clean_title("[Group] Some Show (2021) [1080p]"), ("Some Show".to_string(), Some(2021)));
        assert_eq!(pretty_name("Show.Name.S02.1080p.WEB", true), ("Show Name".to_string(), None));
        assert_eq!(nkey("The Lord of the Rings & Friends"), "lord of rings and friends");
        let p = parse_media_name("@dl/Fool.Night.S01E03.1080p.WEB.mkv");
        assert!(p.episode);
        assert_eq!(p.title, "Fool Night");
        let p = parse_media_name("@dl/Dune.Part.Two.2024.2160p.mkv");
        assert!(!p.episode);
        assert_eq!(p.title, "Dune Part Two");
    }

    fn ep_end(stem: &str) -> Option<usize> {
        caps(ep_re(), stem).and_then(|c| c.get(0).map(|m| m.end()))
    }

    #[test]
    fn episodes() {
        let s = "Fool.Night.S01E01.1080p.WEB.H264";
        assert_eq!(episode_title(s, ep_end(s), None, 1), "Episode 1");
        let s = "Show S01E02-E03 - The Title";
        assert_eq!(episode_title(s, ep_end(s), None, 2), "The Title");
        let s = "Show.S02E05.Cartoon.Wars.720p.HDTV";
        assert_eq!(episode_title(s, ep_end(s), None, 5), "Cartoon Wars");
        assert!(ep_end("Episode seven").is_none());
        assert!(caps(anime_ep(), "[Group] Show - 07 (1080p)").is_some());
    }

    #[test]
    fn srt_becomes_vtt() {
        let v = srt_to_vtt("1\r\n00:00:01,000 --> 00:00:02,500\r\nHi\r\n");
        assert!(v.starts_with("WEBVTT\n\n1\n00:00:01.000 --> 00:00:02.500\nHi"));
    }
    // ---- the whole scanner against the Python scanner's answer for the same tree (compat/lib_fixture.py golden)
    fn build_fixture(dest: &Path, man: &Value) {
        for f in man["files"].as_array().unwrap() {
            let p = dest.join(f[0].as_str().unwrap());
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            let spec = &f[1];
            if let Some(n) = spec.get("size").and_then(|v| v.as_u64()) {
                std::fs::File::create(&p).unwrap().set_len(n).unwrap();
            } else if let Some(j) = spec.get("json") {
                std::fs::write(&p, serde_json::to_string(j).unwrap()).unwrap();
            } else {
                std::fs::write(&p, spec["text"].as_str().unwrap()).unwrap();
            }
        }
        std::fs::create_dir_all(dest.join("data")).unwrap();
        let folders: Vec<Value> = man["folders"]
            .as_array()
            .unwrap()
            .iter()
            .map(|f| {
                let mut f = f.clone();
                f["path"] = json!(dest.join(f["path"].as_str().unwrap()).to_string_lossy());
                f
            })
            .collect();
        std::fs::write(dest.join("config.json"), serde_json::to_string(&json!({ "library_folders": folders })).unwrap()).unwrap();
    }

    fn normalise(v: &Value, key: &str, root: &str) -> Value {
        match v {
            Value::Object(o) => Value::Object(o.iter().map(|(k, x)| (k.clone(), normalise(x, k, root))).collect()),
            Value::Array(a) => Value::Array(a.iter().map(|x| normalise(x, "", root)).collect()),
            Value::Number(n) if key == "added" && n.as_f64().map(|f| f > 1e9 && f != 1700000000.0).unwrap_or(false) => json!(0),
            Value::String(s) if s.starts_with(root) => json!(format!("<ROOT>{}", &s[root.len()..])),
            other => other.clone(),
        }
    }

    fn differences(path: &str, a: &Value, b: &Value, out: &mut Vec<String>) {
        match (a, b) {
            (Value::Object(x), Value::Object(y)) => {
                let keys: BTreeSet<&String> = x.keys().chain(y.keys()).collect();
                for k in keys {
                    match (x.get(k.as_str()), y.get(k.as_str())) {
                        (Some(p), Some(q)) => differences(&format!("{}.{}", path, k), p, q, out),
                        (p, q) => out.push(format!("{}.{}: rust {:?} / python {:?}", path, k, p, q)),
                    }
                }
            }
            (Value::Array(x), Value::Array(y)) => {
                if x.len() != y.len() {
                    out.push(format!("{}: rust has {} items, python {}\n      rust   {}\n      python {}", path, x.len(), y.len(), a, b));
                } else {
                    for (i, (p, q)) in x.iter().zip(y.iter()).enumerate() {
                        differences(&format!("{}[{}]", path, i), p, q, out);
                    }
                }
            }
            (Value::Number(x), Value::Number(y)) => {
                if (x.as_f64().unwrap_or(0.0) - y.as_f64().unwrap_or(0.0)).abs() > 1e-9 {
                    out.push(format!("{}: rust {} / python {}", path, x, y));
                }
            }
            _ => {
                if a != b {
                    out.push(format!("{}: rust {} / python {}", path, a, b));
                }
            }
        }
    }

    #[test]
    fn best_copy_plays_across_folders() {
        let root = |id: &str, main: bool, remote: bool| Root { id: id.into(), path: PathBuf::from(id), real: PathBuf::from(id), name: id.into(), kind: "auto".into(), rename: false, main, remote };
        let roots = vec![root("main", true, false), root("gdrive", false, true)];
        let ep = |id: &str, e: i64, file: &str| json!({"id": id, "season": 1, "episode": e, "file": file});
        let titles = vec![
            json!({"id": "@gdrive/Show", "type": "show", "title": "Show", "root": "gdrive", "tmdbId": 42, "available": true,
                   "episodes": [ep("g1", 1, "Show S01E01 2160p WEB-DL.mkv"), ep("g2", 2, "Show S01E02 720p HDTV.mkv")]}),
            json!({"id": "shows/Show", "type": "show", "title": "Show", "root": "main", "tmdbId": 42, "available": true,
                   "episodes": [ep("m1", 1, "Show S01E01 720p.mkv"), ep("m2", 2, "Show S01E02 1080p BluRay.mkv")]}),
        ];
        let out = merge_titles_q(titles, &roots, true);
        let eps = out[0]["episodes"].as_array().unwrap();
        assert_eq!(eps[0]["id"], "g1", "Drive's 4K beats this computer's 720p");
        assert_eq!(eps[0]["copies"], json!(["m1"]));
        assert_eq!(eps[1]["id"], "m2", "this computer's BluRay beats Drive's HDTV");
    }

    #[test]
    fn one_show_across_folders() {
        let root = |id: &str, main: bool, remote: bool| Root { id: id.into(), path: PathBuf::from(id), real: PathBuf::from(id), name: id.into(), kind: "auto".into(), rename: false, main, remote };
        let roots = vec![root("main", true, false), root("dl", false, false), root("gdrive", false, true)];
        let ep = |id: &str, s: i64, e: i64, file: &str| json!({"id": id, "season": s, "episode": e, "file": file});
        let titles = vec![
            json!({"id": "@gdrive/Show", "type": "show", "title": "Show", "root": "gdrive", "tmdbId": 42, "available": true,
                   "episodes": [ep("g1", 1, 1, "Show S01E01 2160p.mkv"), ep("g2", 1, 2, "Show S01E02.mkv"), ep("g5", 2, 1, "Show S02E01.mkv")]}),
            json!({"id": "shows/Show", "type": "show", "title": "Show", "root": "main", "tmdbId": 42, "available": true,
                   "episodes": [ep("m1", 1, 1, "Show S01E01 720p.mkv"), {"id": "m3", "season": 1, "episode": 3, "episodeEnd": 4, "file": "Show S01E03E04.mkv"}]}),
            // an unmatched copy in the downloads folder, same name: the only title that fits, so it joins
            json!({"id": "@dl/Show.S02.1080p", "type": "show", "title": "Show", "root": "dl", "available": true,
                   "episodes": [ep("d5", 2, 1, "Show.S02E01.1080p.mkv"), ep("d6", 2, 2, "Show.S02E02.1080p.mkv")]}),
            // a different show with the same name from another year stays apart
            json!({"id": "@dl/Other", "type": "show", "title": "Other", "root": "dl", "year": 1999, "tmdbId": 7, "available": true, "episodes": []}),
        ];
        let out = merge_titles(titles, &roots);
        let shows: Vec<&Value> = out.iter().filter(|t| t["title"] == "Show").collect();
        assert_eq!(shows.len(), 1, "one Show across three folders: {:?}", out);
        let t = shows[0];
        assert_eq!(t["id"], "shows/Show", "the main folder's copy leads");
        let merged: BTreeSet<String> = t["merged"].as_array().unwrap().iter().map(|v| v.as_str().unwrap().to_string()).collect();
        assert_eq!(merged, ["@gdrive/Show", "@dl/Show.S02.1080p"].iter().map(|s| s.to_string()).collect());
        assert_eq!(t["roots"], json!(["dl", "gdrive", "main"]));
        let eps = t["episodes"].as_array().unwrap();
        let keys: Vec<(i64, i64)> = eps.iter().map(|e| (e["season"].as_i64().unwrap(), e["episode"].as_i64().unwrap())).collect();
        assert_eq!(keys, vec![(1, 1), (1, 2), (1, 3), (2, 1), (2, 2)]);
        // S01E01: this computer's copy plays even though Drive's is 4K; Drive's is kept as a copy
        assert_eq!(eps[0]["id"], "m1");
        assert_eq!(eps[0]["copies"], json!(["g1"]));
        // S02E01: the local downloads copy beats Drive's
        assert_eq!(eps[3]["id"], "d5");
        assert_eq!(eps[3]["copies"], json!(["g5"]));
        assert_eq!(eps[2]["episodeEnd"], 4);
        assert_eq!(t["seasons"], json!([1, 2]));
        assert!(out.iter().any(|t| t["id"] == "@dl/Other"));
    }

    #[test]
    fn same_name_different_years_stay_apart_across_folders() {
        let root = |id: &str, main: bool| Root { id: id.into(), path: PathBuf::from(id), real: PathBuf::from(id), name: id.into(), kind: "auto".into(), rename: false, main, remote: false };
        let roots = vec![root("main", true), root("dl", false)];
        let titles = vec![
            json!({"id": "a", "type": "show", "title": "Same", "root": "main", "year": 2005, "tmdbId": 1, "episodes": []}),
            json!({"id": "b", "type": "show", "title": "Same", "root": "main", "year": 2019, "tmdbId": 2, "episodes": []}),
            json!({"id": "c", "type": "show", "title": "Same", "root": "dl", "episodes": [{"id": "c1", "season": 1, "episode": 1}]}),
        ];
        let out = merge_titles(titles, &roots);
        assert_eq!(out.len(), 3, "an unmatched copy with no year can't tell which Same it is: {:?}", out);
    }

    #[test]
    fn scan_matches_the_python_scanner() {
        let man: Value = serde_json::from_str(include_str!("../compat/lib_manifest.json")).unwrap();
        let golden: Value = serde_json::from_str(include_str!("../compat/lib_golden.json")).unwrap();
        let tmp = std::env::temp_dir().join(format!("nimbus-libtest-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        std::fs::create_dir_all(&tmp).unwrap();
        let dest = tmp.canonicalize().unwrap().join("fx");
        build_fixture(&dest, &man);
        let lib = Library::with_ffmpeg(dest.join("library"), dest.join("data"), dest.join("config.json"), true);
        let got = normalise(&lib.scan(), "", &dest.to_string_lossy());
        // Deliberate difference: the same show/film in several folders is one title in Rust (server.py kept them
        // apart). Those are checked against the Python pieces they absorbed; everything else must match exactly.
        let gt = golden["titles"].as_array().unwrap();
        let mut absorbed: HashMap<String, Value> = HashMap::new();
        let mut cross: BTreeSet<String> = BTreeSet::new();
        for r in got["titles"].as_array().unwrap() {
            let mut ids: Vec<String> = vec![r["id"].as_str().unwrap_or("").to_string()];
            for k in ["merged", "copies"] {
                ids.extend(r[k].as_array().cloned().unwrap_or_default().iter().filter_map(|v| v.as_str().map(String::from)));
            }
            let roots_of: BTreeSet<String> = gt.iter().filter(|p| ids.iter().any(|i| p["id"] == json!(i))).map(|p| p["root"].as_str().unwrap_or("main").to_string()).collect();
            if roots_of.len() > 1 {
                cross.insert(ids[0].clone());
                for i in ids {
                    absorbed.insert(i, r.clone());
                }
            }
        }
        let ids = |v: &Value, skip: &dyn Fn(&str) -> bool| v["titles"].as_array().unwrap().iter().map(|t| t["id"].as_str().unwrap_or("").to_string()).filter(|i| !skip(i)).collect::<Vec<_>>();
        let mut out = vec![];
        let (a, b) = (ids(&got, &|i| cross.contains(i)), ids(&golden, &|i| absorbed.contains_key(i)));
        if a != b {
            out.push(format!("titles (order matters):\n  rust   {:?}\n  python {:?}", a, b));
        }
        for t in gt {
            let id = t["id"].as_str().unwrap();
            if let Some(r) = absorbed.get(id) {
                let have: BTreeSet<(i64, i64)> = r["episodes"].as_array().cloned().unwrap_or_default().iter().map(|e| (e["season"].as_i64().unwrap_or(-1), e["episode"].as_i64().unwrap_or(-1))).collect();
                for e in t["episodes"].as_array().cloned().unwrap_or_default() {
                    let k = (e["season"].as_i64().unwrap_or(-1), e["episode"].as_i64().unwrap_or(-1));
                    if !have.contains(&k) {
                        out.push(format!("{}: merged title {} lacks {:?}", id, r["id"], k));
                    }
                }
                continue;
            }
            match got["titles"].as_array().unwrap().iter().find(|x| x["id"] == id) {
                Some(g) => differences(id, g, t, &mut out),
                None => out.push(format!("{}: missing from the rust scan", id)),
            }
        }
        differences("folders", &got["folders"], &golden["folders"], &mut out);
        differences("tmdb", &got["tmdb"], &golden["tmdb"], &mut out);
        let _ = std::fs::remove_dir_all(&tmp);
        for d in &out {
            eprintln!("DIFF {}", d);
        }
        assert!(out.is_empty(), "{} differences from the Python scanner (see DIFF lines above)", out.len());
    }
}
