//! Library scan for the main library folder (LIB/movies, LIB/shows), media paths and subtitles.
//! This is a first, simplified port of the scanner in server/server.py: plain folders and loose files, SxxEyy / 1x02
//! episodes, sidecar posters and subtitles, info.json. Not ported yet: extra library folders ("@id/..."), overlays,
//! tidy/rename, twin copies, anime numbering, TMDB art.
use crate::util::*;
use regex::Regex;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

const VIDEO_EXT: [&str; 19] = ["mp4", "m4v", "webm", "mkv", "mov", "ogv", "avi", "wmv", "ts", "m2ts", "mts", "mpg", "mpeg", "flv", "3gp", "divx", "vob", "ogm", "asf"];
const NATIVE_EXT: [&str; 4] = ["mp4", "m4v", "webm", "mov"];
const IMAGE_EXT: [&str; 4] = ["jpg", "jpeg", "png", "webp"];

fn rx(cell: &'static OnceLock<Regex>, pat: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pat).expect("regex"))
}

fn ext_of(p: &Path) -> String {
    p.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default()
}

fn stem_of(p: &Path) -> String {
    p.file_stem().map(|e| e.to_string_lossy().into_owned()).unwrap_or_default()
}

fn name_of(p: &Path) -> String {
    p.file_name().map(|e| e.to_string_lossy().into_owned()).unwrap_or_default()
}

pub fn is_video_ext(p: &Path) -> bool {
    VIDEO_EXT.contains(&ext_of(p).as_str())
}

pub fn is_video(p: &Path) -> bool {
    static SAMPLE: OnceLock<Regex> = OnceLock::new();
    let n = name_of(p);
    if n.starts_with('.') || !is_video_ext(p) {
        return false;
    }
    if rx(&SAMPLE, r"(?i)(^|[\s._\-\[(])(sample|trailer)([\s._\-\])]|$)").is_match(&stem_of(p)) {
        return false;
    }
    let parent = p.parent().map(name_of).unwrap_or_default().to_lowercase();
    if parent == "sample" || parent == "samples" {
        return false;
    }
    p.is_file()
}

fn undot(s: &str) -> String {
    let mut s = s.to_string();
    if !s.trim().contains(' ') {
        s = s.replace(['.', '_'], " ");
    }
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// "The Matrix (1999)" / "The.Matrix.1999" -> ("The Matrix", Some(1999))
pub fn split_title_year(name: &str) -> (String, Option<i64>) {
    static A: OnceLock<Regex> = OnceLock::new();
    static B: OnceLock<Regex> = OnceLock::new();
    if let Some(c) = rx(&A, r"^(.*?)[\s._-]*[(\[]((?:19|20)\d{2})[)\]]\s*$").captures(name) {
        return (undot(&c[1]), c[2].parse().ok());
    }
    if let Some(c) = rx(&B, r"^(.*?)[\s._-]+((?:19|20)\d{2})$").captures(name) {
        return (undot(&c[1]), c[2].parse().ok());
    }
    (undot(name), None)
}

/// (season, episode, end of the match) from "S01E02", "s1.e2", "1x02".
pub fn parse_episode(stem: &str) -> Option<(i64, i64, usize)> {
    static EP: OnceLock<Regex> = OnceLock::new();
    let c = rx(&EP, r"[Ss](\d{1,2})[\s._-]*[Ee](\d{1,3})|(\d{1,2})x(\d{1,3})").captures(stem)?;
    let whole = c.get(0)?;
    let s = c.get(1).or_else(|| c.get(3))?.as_str().parse().ok()?;
    let e = c.get(2).or_else(|| c.get(4))?.as_str().parse().ok()?;
    Some((s, e, whole.end()))
}

pub fn episode_title(stem: &str, after: Option<usize>, number: i64) -> String {
    static LEAD: OnceLock<Regex> = OnceLock::new();
    static BR: OnceLock<Regex> = OnceLock::new();
    static JUNK: OnceLock<Regex> = OnceLock::new();
    static EMPTY: OnceLock<Regex> = OnceLock::new();
    let mut t = match after {
        Some(i) => rx(&LEAD, r"^(?:[\s._-]*[Ee]\d{1,3})+").replace(&stem[i..], "").into_owned(),
        None => stem.to_string(),
    };
    t = rx(&BR, r"\[[^\]]*\]|\{[^}]*\}").replace_all(&t, " ").into_owned();
    if !t.trim().contains(' ') {
        t = t.replace(['.', '_'], " ");
    }
    let junk = rx(
        &JUNK,
        r"(?i)(?:^|[\s._\-\[(])(?:2160p|1080[pi]|720p|576p|480p|4k|uhd|x\.?26[45]|h\.?26[45]|hevc|avc|web-?dl|web-?rip|webrip|blu-?ray|bdrip|brrip|hdtv|remux|10-?bit|hdr10\+?|dovi|aac\d?|e?ac-?3|ddp?\d|dts|truehd|atmos)(?:$|[\s._\-\])])",
    );
    if let Some(m) = junk.find(&t) {
        t.truncate(m.start());
    }
    t = rx(&EMPTY, r"\(\s*\)").replace_all(&t, " ").into_owned();
    let t = t.split_whitespace().collect::<Vec<_>>().join(" ");
    let t = t.trim_matches(|c| c == ' ' || c == '.' || c == '-' || c == '_').to_string();
    if t.is_empty() {
        format!("Episode {}", number)
    } else {
        t
    }
}

pub struct Library {
    pub root: PathBuf,
}

impl Library {
    pub fn new(root: PathBuf) -> Library {
        Library { root }
    }

    fn rel(&self, p: &Path) -> Option<String> {
        let r = p.strip_prefix(&self.root).ok()?;
        Some(r.components().map(|c| c.as_os_str().to_string_lossy().into_owned()).collect::<Vec<_>>().join("/"))
    }

    fn media_url(&self, p: &Path) -> Value {
        match self.rel(p) {
            Some(r) => json!(format!("/media/{}", quote(&r))),
            None => Value::Null,
        }
    }

    /// Turn an id from a client ("movies/X/film.mkv") into a real path that is inside the library, or None.
    pub fn resolve(&self, rel: &str) -> Option<PathBuf> {
        let rel = rel.trim_start_matches('/');
        if rel.starts_with('@') || rel.split('/').any(|c| c == "..") {
            return None;
        }
        let p = self.root.join(rel);
        let real = p.canonicalize().ok()?;
        let base = self.root.canonicalize().ok()?;
        if real.starts_with(&base) {
            Some(real)
        } else {
            None
        }
    }

    fn find_image(&self, folder: &Path, stems: &[String]) -> Option<PathBuf> {
        for stem in stems {
            for ext in IMAGE_EXT {
                for nm in [format!("{}.{}", stem, ext), format!("{}.{}", stem, ext.to_uppercase())] {
                    let c = folder.join(nm);
                    if c.is_file() {
                        return Some(c);
                    }
                }
            }
        }
        None
    }

    fn subtitles_for(&self, video: &Path) -> Vec<Value> {
        let stem = stem_of(video);
        let mut subs = vec![];
        let mut names: Vec<PathBuf> = match video.parent().and_then(|d| std::fs::read_dir(d).ok()) {
            Some(rd) => rd.filter_map(|e| e.ok().map(|e| e.path())).collect(),
            None => vec![],
        };
        names.sort();
        for f in names {
            let ext = ext_of(&f);
            let name = name_of(&f);
            if (ext != "vtt" && ext != "srt") || !name.starts_with(&stem) {
                continue;
            }
            let rest = &name[stem.len()..];
            if !matches!(rest.chars().next(), Some('.') | Some('-') | Some('_') | Some(' ')) {
                continue;
            }
            let label_raw = &rest[..rest.len() - ext.len() - 1];
            let label = label_raw.trim_matches(|c| c == '.' || c == '-' || c == '_' || c == ' ');
            let label = if label.is_empty() { "Subtitles" } else { label };
            let parts: Vec<&str> = label.split('.').collect();
            let code = parts[0].to_lowercase();
            let mut nice = lang_name(&code).map(|s| s.to_string()).unwrap_or_else(|| label.to_string());
            let lower = label.to_lowercase();
            if lower.contains("forced") {
                nice.push_str(" (Forced)");
            }
            if lower.contains("sdh") || parts.iter().skip(1).any(|x| x.eq_ignore_ascii_case("hi")) {
                nice.push_str(" (SDH)");
            }
            if let Some(n) = parts.iter().skip(1).find(|x| !x.is_empty() && x.chars().all(|c| c.is_ascii_digit())) {
                nice.push_str(&format!(" ({})", n));
            }
            if let Some(r) = self.rel(&f) {
                subs.push(json!({"label": nice, "lang": truncate_chars(&code, 3), "path": r, "offset": 0, "scale": 1.0, "sync": null,
                                 "url": format!("/subs/{}", quote(&r))}));
            }
        }
        subs
    }

    fn mtime(p: &Path) -> f64 {
        p.metadata().ok().and_then(|m| m.modified().ok()).and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok()).map(|d| d.as_secs_f64()).unwrap_or(0.0)
    }

    fn build_movie(&self, node: &Path, video: Option<&Path>, info: &Value, title: String, year: Option<i64>, poster: Option<PathBuf>, backdrop: Option<PathBuf>, logo: Option<PathBuf>) -> Value {
        let or = |a: Value, b: Option<&Value>| if truthy(Some(&a)) { a } else { b.cloned().unwrap_or(Value::Null) };
        let info_or = |k: &str, d: Value| info.get(k).cloned().unwrap_or(d);
        json!({
            "id": self.rel(node),
            "type": "movie",
            "title": if truthy(info.get("title")) { info["title"].clone() } else { json!(title) },
            "year": if truthy(info.get("year")) { info["year"].clone() } else { json!(year) },
            "description": info_or("description", json!("")),
            "genres": info_or("genres", json!([])),
            "maturity": info_or("maturity", json!("")),
            "runtime": info_or("runtime", Value::Null),
            "cast": info_or("cast", json!([])),
            "featured": truthy(info.get("featured")),
            "skipIntro": info_or("skipIntro", Value::Null),
            "poster": or(poster.as_deref().map(|p| self.media_url(p)).unwrap_or(Value::Null), info.get("poster_url")),
            "backdrop": or(backdrop.as_deref().map(|p| self.media_url(p)).unwrap_or(Value::Null), info.get("backdrop_url")),
            "logo": logo.as_deref().map(|p| self.media_url(p)).unwrap_or(Value::Null),
            "native": video.map(|v| NATIVE_EXT.contains(&ext_of(v).as_str())).unwrap_or(false),
            "video": video.map(|v| self.media_url(v)).unwrap_or(Value::Null),
            "videoPath": video.and_then(|v| self.rel(v)),
            "altVideos": [],
            "subtitles": video.map(|v| self.subtitles_for(v)).unwrap_or_default(),
            "added": if truthy(info.get("added")) { info["added"].clone() } else { json!(Self::mtime(video.unwrap_or(node))) },
            "tmdbId": info_or("tmdb_id", Value::Null),
            "rating": info_or("rating", Value::Null),
            "available": video.is_some(),
            "root": "main",
        })
    }

    fn scan_movie_folder(&self, d: &Path) -> Option<Value> {
        let mut videos: Vec<(u64, PathBuf)> = std::fs::read_dir(d).ok()?.filter_map(|e| e.ok().map(|e| e.path())).filter(|p| is_video(p)).map(|p| (p.metadata().map(|m| m.len()).unwrap_or(0), p)).collect();
        videos.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
        let info_file = d.join("info.json");
        let info = if info_file.exists() { read_json(&info_file) } else { json!({}) };
        if videos.is_empty() && !truthy(info.get("tmdb_id")) {
            return None;
        }
        let video = videos.first().map(|v| v.1.clone());
        let (title, year) = split_title_year(&name_of(d));
        let s = |x: &str| x.to_string();
        let poster = self.find_image(d, &[s("poster"), s("cover"), s("folder")]);
        let mut bstems = vec![s("backdrop"), s("fanart"), s("background")];
        if let Some(v) = &video {
            bstems.push(format!("{}.thumb", stem_of(v)));
        }
        let backdrop = self.find_image(d, &bstems);
        let logo = self.find_image(d, &[s("logo")]);
        Some(self.build_movie(d, video.as_deref(), &info, title, year, poster, backdrop, logo))
    }

    fn scan_loose_movie(&self, f: &Path) -> Option<Value> {
        let stem = stem_of(f);
        let parent = f.parent()?;
        let info_file = parent.join(format!("{}.json", stem));
        let info = if info_file.exists() { read_json(&info_file) } else { json!({}) };
        let (title, year) = split_title_year(&stem);
        let poster = self.find_image(parent, &[format!("{}.poster", stem), stem.clone()]);
        let backdrop = self.find_image(parent, &[format!("{}.backdrop", stem), format!("{}.thumb", stem)]);
        Some(self.build_movie(f, Some(f), &info, title, year, poster, backdrop, None))
    }

    fn walk_videos(d: &Path, out: &mut Vec<PathBuf>, depth: usize) {
        if depth == 0 {
            return;
        }
        if let Ok(rd) = std::fs::read_dir(d) {
            for e in rd.flatten() {
                let p = e.path();
                if name_of(&p).starts_with('.') {
                    continue;
                }
                if p.is_dir() {
                    Self::walk_videos(&p, out, depth - 1);
                } else if is_video(&p) {
                    out.push(p);
                }
            }
        }
    }

    fn scan_show(&self, d: &Path) -> Option<Value> {
        static SEASON_DIR: OnceLock<Regex> = OnceLock::new();
        static SPECIALS: OnceLock<Regex> = OnceLock::new();
        static NUM: OnceLock<Regex> = OnceLock::new();
        let info_file = d.join("info.json");
        let info = if info_file.exists() { read_json(&info_file) } else { json!({}) };
        let meta = info.get("episodes").cloned().unwrap_or(json!({}));
        let mut vids = vec![];
        Self::walk_videos(d, &mut vids, 6);
        vids.sort();
        let mut episodes: Vec<Value> = vec![];
        for f in &vids {
            let stem = stem_of(f);
            let parent = f.parent().unwrap_or(d);
            let pname = name_of(parent);
            let parsed = parse_episode(&stem);
            let mut season = parsed.map(|x| x.0);
            let mut number = parsed.map(|x| x.1);
            if season.is_none() && parent != d && rx(&SPECIALS, r"(?i)^\s*(specials?|season\s*0+|s0+)\s*$").is_match(&pname) {
                season = Some(0);
            }
            if season.is_none() {
                season = Some(if parent == d { 1 } else { rx(&SEASON_DIR, r"(?i)(?:season|series|\bs)\s*(\d+)").captures(&pname).and_then(|c| c[1].parse().ok()).unwrap_or(1) });
            }
            if number.is_none() {
                number = Some(rx(&NUM, r"(\d+)").captures(&stem).and_then(|c| c[1].parse().ok()).unwrap_or(episodes.len() as i64 + 1));
            }
            let (season, number) = (season.unwrap_or(1), number.unwrap_or(1));
            let key = format!("S{:02}E{:02}", season, number);
            let em = meta.get(&key).cloned().unwrap_or(json!({}));
            let ep_title = episode_title(&stem, parsed.map(|x| x.2), number).replace('.', " ");
            let thumb = self.find_image(parent, &[stem.clone(), format!("{}.thumb", stem)]);
            let thumb_v = match thumb {
                Some(t) => self.media_url(&t),
                None => em.get("still").cloned().unwrap_or(Value::Null),
            };
            episodes.push(json!({
                "id": self.rel(f),
                "key": key,
                "season": season,
                "episode": number,
                "title": if truthy(em.get("title")) { em["title"].clone() } else { json!(ep_title) },
                "description": em.get("description").cloned().unwrap_or(json!("")),
                "runtime": em.get("runtime").cloned().unwrap_or(Value::Null),
                "thumb": thumb_v,
                "file": name_of(f),
                "native": NATIVE_EXT.contains(&ext_of(f).as_str()),
                "video": self.media_url(f),
                "videoPath": self.rel(f),
                "subtitles": self.subtitles_for(f),
                "added": Self::mtime(f),
            }));
        }
        episodes.sort_by(|a, b| {
            let k = |e: &Value| (e["season"].as_i64().unwrap_or(0), e["episode"].as_i64().unwrap_or(0), e["id"].as_str().unwrap_or("").to_string());
            k(a).cmp(&k(b))
        });
        let (title, year) = split_title_year(&name_of(d));
        let mut seasons: Vec<i64> = episodes.iter().filter_map(|e| e["season"].as_i64()).collect();
        seasons.sort();
        seasons.dedup();
        let added = episodes.iter().filter_map(|e| e["added"].as_f64()).fold(f64::NAN, f64::max);
        let added = if added.is_nan() { Self::mtime(d) } else { added };
        let s = |x: &str| x.to_string();
        let img = |stems: &[String], fallback: &str| match self.find_image(d, stems) {
            Some(p) => self.media_url(&p),
            None => info.get(fallback).cloned().unwrap_or(Value::Null),
        };
        Some(json!({
            "id": self.rel(d),
            "type": "show",
            "title": if truthy(info.get("title")) { info["title"].clone() } else { json!(title) },
            "year": if truthy(info.get("year")) { info["year"].clone() } else { json!(year) },
            "description": info.get("description").cloned().unwrap_or(json!("")),
            "genres": info.get("genres").cloned().unwrap_or(json!([])),
            "maturity": info.get("maturity").cloned().unwrap_or(json!("")),
            "cast": info.get("cast").cloned().unwrap_or(json!([])),
            "featured": truthy(info.get("featured")),
            "skipIntro": info.get("skipIntro").cloned().unwrap_or(Value::Null),
            "poster": img(&[s("poster"), s("cover"), s("folder")], "poster_url"),
            "backdrop": img(&[s("backdrop"), s("fanart"), s("background")], "backdrop_url"),
            "logo": img(&[s("logo")], "__none"),
            "tmdbId": info.get("tmdb_id").cloned().unwrap_or(Value::Null),
            "rating": info.get("rating").cloned().unwrap_or(Value::Null),
            "available": !episodes.is_empty(),
            "seasons": seasons,
            "added": added,
            "hiddenEpisodes": [],
            "episodes": episodes,
            "root": "main",
        }))
    }

    pub fn scan(&self) -> Value {
        let movies = self.root.join("movies");
        let shows = self.root.join("shows");
        let _ = std::fs::create_dir_all(&movies);
        let _ = std::fs::create_dir_all(&shows);
        let mut titles: Vec<Value> = vec![];
        let sorted = |d: &Path| -> Vec<PathBuf> {
            let mut v: Vec<PathBuf> = std::fs::read_dir(d).map(|rd| rd.filter_map(|e| e.ok().map(|e| e.path())).collect()).unwrap_or_default();
            v.sort();
            v
        };
        for entry in sorted(&movies) {
            if name_of(&entry).starts_with('.') {
                continue;
            }
            let t = if entry.is_dir() {
                self.scan_movie_folder(&entry)
            } else if is_video(&entry) {
                self.scan_loose_movie(&entry)
            } else {
                None
            };
            if let Some(t) = t {
                titles.push(t);
            }
        }
        for entry in sorted(&shows) {
            if entry.is_dir() && !name_of(&entry).starts_with('.') {
                if let Some(t) = self.scan_show(&entry) {
                    titles.push(t);
                }
            }
        }
        let count = titles.len();
        json!({
            "titles": titles,
            "folders": [{"id": "main", "name": "Library", "status": "ok", "main": true, "remote": false, "count": count, "error": "",
                         "path": self.root.to_string_lossy()}],
        })
    }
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
    static TS: OnceLock<Regex> = OnceLock::new();
    let text = text.trim_start_matches('\u{feff}').replace("\r\n", "\n").replace('\r', "\n");
    let body = rx(&TS, r"(\d{1,2}:\d{2}:\d{2}),(\d{3})").replace_all(&text, "$1.$2");
    format!("WEBVTT\n\n{}", body)
}

#[cfg(test)]
mod tests {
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
    fn episodes() {
        assert_eq!(parse_episode("Show.S01E02.1080p").map(|x| (x.0, x.1)), Some((1, 2)));
        assert_eq!(parse_episode("show 3x07 title").map(|x| (x.0, x.1)), Some((3, 7)));
        assert_eq!(parse_episode("s10.e14").map(|x| (x.0, x.1)), Some((10, 14)));
        assert!(parse_episode("Episode seven").is_none());
        let (_, _, end) = parse_episode("Fool.Night.S01E01.1080p.WEB.H264").unwrap();
        assert_eq!(episode_title("Fool.Night.S01E01.1080p.WEB.H264", Some(end), 1), "Episode 1");
        let (_, _, end) = parse_episode("Show S01E02-E03 - The Title").unwrap();
        assert_eq!(episode_title("Show S01E02-E03 - The Title", Some(end), 2), "The Title");
        let (_, _, end) = parse_episode("Show.S02E05.Cartoon.Wars.720p.HDTV").unwrap();
        assert_eq!(episode_title("Show.S02E05.Cartoon.Wars.720p.HDTV", Some(end), 5), "Cartoon Wars");
    }

    #[test]
    fn srt_becomes_vtt() {
        let v = srt_to_vtt("1\r\n00:00:01,000 --> 00:00:02,500\r\nHi\r\n");
        assert!(v.starts_with("WEBVTT\n\n1\n00:00:01.000 --> 00:00:02.500\nHi"));
    }
}
