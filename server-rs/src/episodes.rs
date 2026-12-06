//! Missing-episode detection and release-name coverage parsing for shows (pure logic, no I/O).
//! Port of server/episodes.py; the unit tests at the bottom are the Python test corpus (qa-ef/test_parse.py).
#![allow(dead_code)]
use fancy_regex::Regex as FRegex;
use regex::Regex;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::OnceLock;

pub const NEW_DAYS: i64 = 14;

macro_rules! re {
    ($name:ident, $pat:expr) => {
        fn $name() -> &'static Regex {
            static R: OnceLock<Regex> = OnceLock::new();
            R.get_or_init(|| Regex::new($pat).expect("regex"))
        }
    };
}
macro_rules! fre {
    ($name:ident, $pat:expr) => {
        fn $name() -> &'static FRegex {
            static R: OnceLock<FRegex> = OnceLock::new();
            R.get_or_init(|| FRegex::new($pat).expect("regex"))
        }
    };
}

re!(re_latin_marks, r"([A-Za-z])\p{M}+");
re!(re_dots, r"[._]+");
re!(re_ws, r"\s+");
re!(re_res, r"(?i)\b(2160p|4k|1080[pi]|720p|576p|480p)\b");
re!(re_res_start, r"(?i)^(2160p|4k|1080[pi]|720p|576p|480p)\b");
re!(re_complete, r"(?i)\b(?:complete|full[ -]series|all[ -]seasons|integrale|the[ -]whole[ -]series)\b");
re!(re_complete_cut, r"(?i)\b(?:the\s)?(?:complete|full[ -]series|all[ -]seasons|integrale)\b");
re!(re_sxe, r"(?i)\bS(\d{1,2})[ ._-]?E(\d{1,4})(?:(?:[ ._-]?-?[ ._-]?E|-)(\d{1,4}))*");
re!(re_enum, r"(?i)(?:E|-)(\d{1,4})");
re!(re_nxn, r"(?i)\b(\d{1,2})x(\d{2,3})\b");
fre!(re_range_s, r"(?i)\bS(\d{1,2})\s?(?:-|~|to)\s?S?(\d{1,2})\b(?!\s?E\d)");
re!(re_range_word, r"(?i)\bSeasons?\s?(\d{1,2})\s?(?:-|~|to|&|and)\s?(?:Season\s?)?(\d{1,2})\b");
fre!(re_single_s, r"(?i)\bS(\d{1,2})\b(?!\s?E\d)");
re!(re_single_word, r"(?i)\bSeason\s?(\d{1,2})\b");
re!(re_batch, r"(?:^|\s|\()(\d{1,4})\s?(?:-|~)\s?(\d{1,4})(?:\)|\s|$)");
re!(re_year_full, r"^(?:19|20)\d{2}$");
fre!(re_anime_single, r"\s-\s(\d{1,4})(?:v\d)?(?=\s|$|\[|\()");
re!(re_lead_group, r"^\s*(?:\[[^\]]*\]|\([^)]*\))\s*");
re!(re_trail_group, r"\s*(?:\[[^\]]*\]|\([^)]*\))\s*$");
re!(re_title_rest, r"^(?:(?:19|20)\d{2}|us|uk|au|nz|ca)+$");

/// Spelling used by indexers that strip punctuation and Latin accents, while keeping other scripts intact.
pub fn search_spelling(text: &str) -> String {
    let nfd = icu_normalizer::DecomposingNormalizerBorrowed::new_nfd().normalize(text);
    let latin_folded = re_latin_marks().replace_all(&nfd, "$1");
    let folded = icu_normalizer::ComposingNormalizerBorrowed::new_nfc().normalize(&latin_folded);
    let plain: String = folded.chars().filter_map(|c| match c {
        '\'' | '’' | '‘' | '`' | 'ʼ' => None,
        c => Some(if c.is_alphanumeric() { c } else { ' ' }),
    }).collect();
    plain.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Comparable form of a title: lower-case alphanumerics, '&' -> 'and', leading 'the' dropped.
pub fn norm(text: &str) -> String {
    let t = search_spelling(&text.to_lowercase().replace('&', " and "));
    t.strip_prefix("the ").unwrap_or(&t).replace(' ', "")
}

// ---------------------------------------------------------------- dates (no chrono: days since 1970-01-01)
fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = (if y >= 0 { y } else { y - 399 }) / 400;
    let yoe = y - era * 400;
    let mp = (m + 9) % 12;
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146097 + doe - 719468
}

fn is_leap(y: i64) -> bool {
    (y % 4 == 0 && y % 100 != 0) || y % 400 == 0
}

/// "YYYY-MM-DD…" -> (days since epoch, "YYYY-MM-DD"). None for anything else (like Python's date.fromisoformat).
pub fn parse_date(v: Option<&Value>) -> Option<(i64, String)> {
    let s = v?.as_str()?;
    let head: String = s.chars().take(10).collect();
    let b = head.as_bytes();
    if b.len() != 10 || b[4] != b'-' || b[7] != b'-' {
        return None;
    }
    let digits = |r: std::ops::Range<usize>| -> Option<i64> {
        let part = &head[r];
        if part.bytes().all(|c| c.is_ascii_digit()) {
            part.parse().ok()
        } else {
            None
        }
    };
    let (y, m, d) = (digits(0..4)?, digits(5..7)?, digits(8..10)?);
    if y < 1 || !(1..=12).contains(&m) || d < 1 {
        return None;
    }
    let dim = match m {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        _ => {
            if is_leap(y) {
                29
            } else {
                28
            }
        }
    };
    if d > dim {
        return None;
    }
    Some((days_from_civil(y, m, d), head))
}

pub fn today_days() -> i64 {
    // local time would need the tz database; UTC is at most a day off, which only shifts "aired today"
    (crate::util::now_i()).div_euclid(86400)
}

fn int_of(v: Option<&Value>) -> Option<i64> {
    match v {
        Some(Value::Number(n)) if n.is_i64() || n.is_u64() => n.as_i64(),
        _ => None,
    }
}

fn num_or_zero(v: Option<&Value>) -> f64 {
    v.and_then(|x| x.as_f64()).unwrap_or(0.0)
}

fn arr(v: Option<&Value>) -> Vec<Value> {
    v.and_then(|x| x.as_array()).cloned().unwrap_or_default()
}

// ---------------------------------------------------------------- missing episodes
/// show: TMDB /tv/{id} payload. seasons: {season_number: TMDB /tv/{id}/season/{n} payload}.
/// local_eps: (season, episode) on disk. Returns the summary the page shows.
pub fn missing(show: &Value, seasons: &BTreeMap<i64, Value>, local_eps: &[(i64, i64)], today: i64, all_aired: bool) -> Value {
    let have: BTreeSet<(i64, i64)> = local_eps.iter().cloned().collect();
    let have_seasons: BTreeSet<i64> = have.iter().map(|x| x.0).collect();
    let newest: Option<(i64, i64)> = have.iter().next_back().cloned();
    let show_seasons: Vec<Value> = arr(show.get("seasons"));
    // absolute (anime-style) numbers from the per-season episode counts in the show payload
    let mut offsets: HashMap<i64, i64> = HashMap::new();
    let mut running: i64 = 0;
    let mut sorted_seasons: Vec<&Value> = show_seasons.iter().filter(|x| x.is_object()).collect();
    sorted_seasons.sort_by(|a, b| num_or_zero(a.get("season_number")).partial_cmp(&num_or_zero(b.get("season_number"))).unwrap_or(std::cmp::Ordering::Equal));
    for s in sorted_seasons {
        if let Some(sn) = int_of(s.get("season_number")) {
            if sn > 0 {
                offsets.insert(sn, running);
                let count = int_of(s.get("episode_count")).filter(|c| *c != 0).unwrap_or_else(|| seasons.get(&sn).map(|p| arr(p.get("episodes")).len() as i64).unwrap_or(0));
                running += count;
            }
        }
    }
    struct Aired {
        sn: i64,
        en: i64,
        name: String,
        day: i64,
        iso: String,
    }
    let mut aired: Vec<Aired> = vec![];
    let mut absolute: HashMap<(i64, i64), i64> = HashMap::new();
    for (sn, payload) in seasons.iter() {
        let sn = *sn;
        if sn == 0 && !have_seasons.contains(&0) {
            continue;
        }
        let mut eps = arr(payload.get("episodes"));
        eps.sort_by(|a, b| num_or_zero(a.get("episode_number")).partial_cmp(&num_or_zero(b.get("episode_number"))).unwrap_or(std::cmp::Ordering::Equal));
        for ep in eps.iter() {
            let en = match int_of(ep.get("episode_number")) {
                Some(e) => e,
                None => continue,
            };
            if sn > 0 {
                if let Some(off) = offsets.get(&sn) {
                    absolute.insert((sn, en), off + en);
                }
            }
            if let Some((day, iso)) = parse_date(ep.get("air_date")) {
                if day <= today {
                    aired.push(Aired { sn, en, name: ep.get("name").and_then(|v| v.as_str()).unwrap_or("").to_string(), day, iso });
                }
            }
        }
    }
    let mut out: Vec<(i64, i64, Value)> = vec![];
    let mut earlier: BTreeSet<i64> = BTreeSet::new();
    for a in aired.iter() {
        if have.contains(&(a.sn, a.en)) {
            continue;
        }
        let after_newest = match newest {
            Some(n) => (a.sn, a.en) > n,
            None => false,
        };
        let in_owned = have_seasons.contains(&a.sn);
        if !(after_newest || in_owned || all_aired) {
            earlier.insert(a.sn);
            continue;
        }
        let is_new = after_newest || (today - a.day) <= NEW_DAYS;
        out.push((a.sn, a.en, json!({"season": a.sn, "episode": a.en, "title": a.name, "airDate": a.iso,
                                      "absolute": absolute.get(&(a.sn, a.en)), "new": is_new})));
    }
    out.sort_by(|a, b| (b.0, b.1).cmp(&(a.0, a.1)));
    for s in show_seasons.iter() {
        if !s.is_object() {
            continue;
        }
        if let (Some(sn), Some((d, _))) = (int_of(s.get("season_number")), parse_date(s.get("air_date"))) {
            if sn > 0 && !seasons.contains_key(&sn) && !have_seasons.contains(&sn) && d <= today {
                if let Some(n) = newest {
                    if sn < n.0 {
                        earlier.insert(sn);
                    }
                }
            }
        }
    }
    let empty = json!({});
    let nxt = match show.get("next_episode_to_air") {
        Some(v) if v.is_object() => v,
        _ => &empty,
    };
    let status = show.get("status").and_then(|v| v.as_str()).unwrap_or("").to_string();
    let mut langs: HashSet<String> = HashSet::new();
    langs.insert(show.get("original_language").and_then(|v| v.as_str()).unwrap_or("").to_string());
    for l in arr(show.get("languages")) {
        if let Some(s) = l.as_str() {
            langs.insert(s.to_string());
        }
    }
    let animation = arr(show.get("genres")).iter().any(|g| g.is_object() && int_of(g.get("id")) == Some(16));
    let real_seasons = show_seasons
        .iter()
        .filter(|s| s.is_object() && num_or_zero(s.get("season_number")) > 0.0 && parse_date(s.get("air_date")).map(|(d, _)| d <= today).unwrap_or(false))
        .count();
    let seasons_aired: Value = if real_seasons > 0 {
        json!(real_seasons)
    } else if crate::util::truthy(show.get("number_of_seasons")) {
        show.get("number_of_seasons").cloned().unwrap_or(json!(0))
    } else {
        json!(0)
    };
    let missing_list: Vec<Value> = out.into_iter().map(|x| x.2).collect();
    let new_count = missing_list.iter().filter(|m| m["new"] == json!(true)).count();
    let missing_count = missing_list.len();
    let next = if crate::util::truthy(nxt.get("episode_number")) {
        json!({"season": nxt.get("season_number"), "episode": nxt.get("episode_number"), "airDate": nxt.get("air_date"),
               "title": nxt.get("name").and_then(|v| v.as_str()).unwrap_or("")})
    } else {
        Value::Null
    };
    json!({
        "status": status,
        "ongoing": crate::util::truthy(show.get("in_production")) || status == "Returning Series" || status == "In Production",
        "anime": langs.contains("ja") && animation,
        "missing": missing_list,
        "newCount": new_count,
        "missingCount": missing_count,
        "earlierSeasons": earlier.into_iter().collect::<Vec<i64>>(),
        "seasonsAired": seasons_aired,
        "next": next,
    })
}

/// 'S02E05–E07' / 'S02E05–S03E01' style label for a banner.
pub fn span_label(items: &[Value]) -> String {
    if items.is_empty() {
        return String::new();
    }
    let mut eps: Vec<(i64, i64)> = items.iter().map(|m| (m["season"].as_i64().unwrap_or(0), m["episode"].as_i64().unwrap_or(0))).collect();
    eps.sort();
    let (s0, e0) = eps[0];
    let (s1, e1) = eps[eps.len() - 1];
    if eps.len() == 1 {
        return format!("S{:02}E{:02}", s0, e0);
    }
    if s0 == s1 {
        return format!("S{:02}E{:02}–E{:02}", s0, e0, e1);
    }
    format!("S{:02}E{:02}–S{:02}E{:02}", s0, e0, s1, e1)
}

// ---------------------------------------------------------------- release-name parsing
#[derive(Debug, Clone, PartialEq)]
pub struct Info {
    pub seasons: Option<Vec<i64>>,
    pub episodes: Option<Vec<i64>>,
    pub absolute: Option<Vec<i64>>,
    pub complete: bool,
    /// 'episode', 'season', 'range', 'complete', 'batch' or 'unknown'
    pub kind: &'static str,
    pub prefix: String,
}

fn cut(t: &str, start: usize) -> String {
    t[..start].trim_end_matches(|c: char| c == ' ' || c == '-' || c == '[' || c == '(').to_string()
}

fn range_vec(a: i64, b: i64) -> Vec<i64> {
    (a..=b).collect()
}

fn pi(s: &str) -> i64 {
    s.parse().unwrap_or(0)
}

/// What a release name covers.
pub fn parse(name: &str) -> Info {
    let t = re_dots().replace_all(name, " ").into_owned();
    let t = re_ws().replace_all(&t, " ").trim().to_string();
    let complete = re_complete().is_match(&t);
    let mut info = Info { seasons: None, episodes: None, absolute: None, complete, kind: "unknown", prefix: t.clone() };

    // S01E01, S01E01-E03, S01E01E02, S01E01-03
    if let Some(c) = re_sxe().captures(&t) {
        let m = c.get(0).expect("match");
        let s = pi(&c[1]);
        let g0 = m.as_str();
        let idx = g0.to_ascii_uppercase().find('E').unwrap_or(0);
        let nums: Vec<i64> = re_enum().captures_iter(&g0[idx..]).map(|x| pi(&x[1])).collect();
        let lo = nums.iter().cloned().min().unwrap_or(0);
        let mut hi = nums.iter().cloned().max().unwrap_or(0);
        if hi - lo > 60 {
            hi = lo;
        }
        info.prefix = cut(&t, m.start());
        info.seasons = Some(vec![s]);
        info.episodes = Some(range_vec(lo, hi));
        info.kind = "episode";
        return info;
    }
    // 2x05
    if let Some(c) = re_nxn().captures(&t) {
        info.prefix = cut(&t, c.get(0).expect("match").start());
        info.seasons = Some(vec![pi(&c[1])]);
        info.episodes = Some(vec![pi(&c[2])]);
        info.kind = "episode";
        return info;
    }
    // Season ranges: S01-S05, S01-05, S01 - S05, Season 1-5, Seasons 1 to 5, S1-S5, Season 1 & 2
    let mut range: Option<(usize, i64, i64)> = None;
    if let Ok(Some(c)) = re_range_s().captures(&t) {
        if let (Some(m), Some(a), Some(b)) = (c.get(0), c.get(1), c.get(2)) {
            range = Some((m.start(), pi(a.as_str()), pi(b.as_str())));
        }
    }
    if range.is_none() {
        if let Some(c) = re_range_word().captures(&t) {
            range = Some((c.get(0).expect("match").start(), pi(&c[1]), pi(&c[2])));
        }
    }
    if let Some((start, a, b)) = range {
        if 0 < a && a <= b && b <= 60 {
            info.prefix = cut(&t, start);
            info.seasons = Some(range_vec(a, b));
            info.kind = "range";
            return info;
        }
    }
    // Single season pack: S01, S01 COMPLETE, Season 1, Season 01
    let mut single: Option<(usize, i64)> = None;
    if let Ok(Some(c)) = re_single_s().captures(&t) {
        if let (Some(m), Some(a)) = (c.get(0), c.get(1)) {
            single = Some((m.start(), pi(a.as_str())));
        }
    }
    if single.is_none() {
        if let Some(c) = re_single_word().captures(&t) {
            single = Some((c.get(0).expect("match").start(), pi(&c[1])));
        }
    }
    if let Some((start, s)) = single {
        if (0..=60).contains(&s) {
            info.prefix = cut(&t, start);
            info.seasons = Some(vec![s]);
            info.kind = "season";
            return info;
        }
    }
    // Anime batch: [Group] Title (01-24) / Title 01-24 / Title 01~12 [Batch]
    if let Some(c) = re_batch().captures(&t) {
        if !re_year_full().is_match(&c[1]) {
            let (a, b) = (pi(&c[1]), pi(&c[2]));
            if 0 < a && a < b && b <= 2000 && b - a < 500 {
                info.prefix = cut(&t, c.get(0).expect("match").start());
                info.absolute = Some(range_vec(a, b));
                info.kind = "batch";
                return info;
            }
        }
    }
    // Anime single: [Group] Title - 17 (1080p) / Title - 017v2
    if let Ok(Some(c)) = re_anime_single().captures(&t) {
        if let (Some(m), Some(n)) = (c.get(0), c.get(1)) {
            if !re_res_start().is_match(&format!("{}p", n.as_str())) {
                info.prefix = cut(&t, m.start());
                info.absolute = Some(vec![pi(n.as_str())]);
                info.kind = "episode";
                return info;
            }
        }
    }
    if complete {
        if let Some(m) = re_complete_cut().find(&t) {
            info.prefix = cut(&t, m.start());
        }
        info.kind = "complete";
    }
    info
}

fn strip_prefix(prefix: &str) -> String {
    let p = re_lead_group().replace(prefix, "").into_owned();
    re_trail_group().replace(&p, "").into_owned()
}

/// True when the text before the season/episode marker is the show's title (allowing a year, a country tag
/// like US/UK, or 'The').
pub fn title_matches(prefix: &str, titles: &[&str]) -> bool {
    let p = norm(&strip_prefix(prefix));
    if p.is_empty() {
        return false;
    }
    for title in titles {
        let n = norm(title);
        if n.is_empty() {
            continue;
        }
        if p == n {
            return true;
        }
        if let Some(rest) = p.strip_prefix(n.as_str()) {
            if re_title_rest().is_match(rest) {
                return true;
            }
        }
    }
    false
}

/// Does a parsed release contain exactly this episode (or a pack covering it)? "episode", "pack" or None.
pub fn episode_match(info: &Info, season: i64, episode: i64, absolute: Option<i64>) -> Option<&'static str> {
    if info.kind == "episode" {
        if info.seasons.as_deref() == Some(&[season][..]) {
            if let Some(eps) = &info.episodes {
                if !eps.is_empty() && eps.contains(&episode) {
                    return Some("episode");
                }
            }
        }
        if let (Some(abs_list), Some(abs)) = (&info.absolute, absolute) {
            if !abs_list.is_empty() && abs != 0 && info.seasons.is_none() && abs_list.contains(&abs) {
                return Some("episode");
            }
        }
        return None;
    }
    if info.kind == "season" || info.kind == "range" {
        if let Some(s) = &info.seasons {
            if s.contains(&season) {
                return Some("pack");
            }
        }
    }
    if info.kind == "batch" {
        if let (Some(abs_list), Some(abs)) = (&info.absolute, absolute) {
            if abs != 0 && abs_list.contains(&abs) {
                return Some("pack");
            }
        }
    }
    None
}

/// Group key + label for the Complete finder: (key, label, full, chip).
pub fn coverage(info: &Info, total_seasons: i64) -> Option<(String, String, bool, String)> {
    let seasons = info.seasons.clone().unwrap_or_default();
    if info.kind == "complete" || (info.kind == "batch" && info.complete) {
        let chip = if total_seasons != 0 { format!("S01–S{:02} · complete", std::cmp::max(total_seasons, 1)) } else { "Complete".to_string() };
        return Some(("all".into(), "Complete series".into(), true, chip));
    }
    if info.kind == "range" && !seasons.is_empty() {
        let (a, b) = (seasons[0], seasons[seasons.len() - 1]);
        let full = a <= 1 && total_seasons != 0 && b >= total_seasons;
        if full {
            return Some(("all".into(), "Complete series".into(), true, format!("S{:02}–S{:02} · complete", a, b)));
        }
        return Some((format!("r{}-{}", a, b), format!("Seasons {}–{}", a, b), false, format!("S{:02}–S{:02} · partial", a, b)));
    }
    if info.kind == "season" && !seasons.is_empty() {
        let s = seasons[0];
        if total_seasons == 1 && s == 1 {
            return Some(("all".into(), "Complete series".into(), true, "S01 · complete".into()));
        }
        return Some((format!("s{}", s), format!("Season {}", s), true, format!("S{:02}{}", s, if info.complete { " · complete" } else { "" })));
    }
    if info.kind == "batch" {
        if let Some(abs) = &info.absolute {
            if !abs.is_empty() {
                let (a, b) = (abs[0], abs[abs.len() - 1]);
                return Some((format!("b{}-{}", a, b), format!("Episodes {}–{}", a, b), false, format!("Ep {}–{} · batch", a, b)));
            }
        }
    }
    None
}

pub fn quality_score(name: &str) -> i64 {
    let r = re_res().captures(name).map(|c| c[1].to_lowercase()).unwrap_or_default();
    match r.as_str() {
        "2160p" | "4k" => 3,
        "1080p" => 4,
        "1080i" => 3,
        "720p" => 2,
        _ => 1,
    }
}

/// Higher is better: live swarm first, then quality, then seeders.
pub fn rank_key(row: &Value) -> (i64, i64, i64) {
    let seeds = row.get("seeders").and_then(|v| v.as_i64()).unwrap_or(0);
    (if seeds > 0 { 1 } else { 0 }, quality_score(row.get("title").and_then(|v| v.as_str()).unwrap_or("")), seeds)
}

/// Season numbers worth fetching episode lists for: the ones you have, plus every aired season from your newest
/// one onwards (that's where new episodes appear).
pub fn needed_seasons(show: &Value, local_eps: &[(i64, i64)], today: i64) -> Vec<i64> {
    let have: BTreeSet<i64> = local_eps.iter().map(|x| x.0).collect();
    let newest = have.iter().next_back().cloned().unwrap_or(0);
    let mut out: BTreeSet<i64> = have.iter().cloned().filter(|x| *x >= 0).collect();
    for s in arr(show.get("seasons")) {
        if !s.is_object() {
            continue;
        }
        if let (Some(sn), Some((d, _))) = (int_of(s.get("season_number")), parse_date(s.get("air_date"))) {
            if sn > 0 && sn >= newest && d <= today {
                out.insert(sn);
            }
        }
    }
    out.into_iter().collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn r(a: i64, b: i64) -> Option<Vec<i64>> {
        Some((a..=b).collect())
    }

    #[test]
    fn parse_corpus() {
        let cases: Vec<(&str, &str, Option<Vec<i64>>, Option<Vec<i64>>, Option<Vec<i64>>)> = vec![
            ("Fool.Night.S01E05.1080p.WEB.H264-GRP", "episode", Some(vec![1]), Some(vec![5]), None),
            ("The.Bear.S03E01E02.2160p.HULU.WEB-DL.DDP5.1.HDR.H.265", "episode", Some(vec![3]), Some(vec![1, 2]), None),
            ("Severance S02E01-E03 1080p ATVP WEB-DL", "episode", Some(vec![2]), Some(vec![1, 2, 3]), None),
            ("Show.Name.2x05.HDTV.x264", "episode", Some(vec![2]), Some(vec![5]), None),
            ("Breaking.Bad.S01-S05.COMPLETE.1080p.BluRay.x265-RARBG", "range", r(1, 5), None, None),
            ("Breaking Bad Season 1-5 Complete 720p", "range", r(1, 5), None, None),
            ("Sherlock.S01-04.1080p.BluRay.x264", "range", r(1, 4), None, None),
            ("The.Office.US.Seasons.1.to.9.1080p", "range", r(1, 9), None, None),
            ("Fool.Night.S01.COMPLETE.1080p.WEB.H264", "season", Some(vec![1]), None, None),
            ("Arcane.S02.2160p.NF.WEB-DL.DDP5.1.Atmos.DV.HDR.H.265", "season", Some(vec![2]), None, None),
            ("Chernobyl Season 1 1080p BluRay x265", "season", Some(vec![1]), None, None),
            ("Sherlock.Complete.Series.1080p.BluRay.x264", "complete", None, None, None),
            ("[SubsPlease] Frieren - 17 (1080p) [ABCD1234].mkv", "episode", None, None, Some(vec![17])),
            ("[Judas] Frieren (01-28) [1080p][HEVC x265 10bit][Batch]", "batch", None, None, r(1, 28)),
            ("[EMBER] Dandadan - 012v2 [1080p]", "episode", None, None, Some(vec![12])),
        ];
        for (name, kind, seasons, eps, abs) in cases {
            let i = parse(name);
            assert_eq!((i.kind, &i.seasons, &i.episodes, &i.absolute), (kind, &seasons, &eps, &abs), "{} -> {:?}", name, i);
        }
    }

    #[test]
    fn prefixes() {
        assert!(title_matches(&parse("Fool.Night.S01E05.1080p").prefix, &["Fool Night"]));
        assert!(title_matches(&parse("The.Office.US.S05E01.720p").prefix, &["The Office"]));
        assert!(title_matches(&parse("Doctor.Who.2005.S01E01").prefix, &["Doctor Who"]));
        assert!(!title_matches(&parse("Fool.Night.Returns.S01E05").prefix, &["Fool Night"]));
        assert!(title_matches(&parse("[SubsPlease] Frieren - 17 (1080p)").prefix, &["Frieren", "Sousou no Frieren"]));
        assert!(title_matches(&parse("Law.and.Order.S01E01").prefix, &["Law & Order"]));
    }

    #[test]
    fn episode_matching() {
        assert_eq!(episode_match(&parse("Fool.Night.S01E05.1080p"), 1, 5, None), Some("episode"));
        assert_eq!(episode_match(&parse("Fool.Night.S01E06.1080p"), 1, 5, None), None);
        assert_eq!(episode_match(&parse("Fool.Night.S02E05.1080p"), 1, 5, None), None);
        assert_eq!(episode_match(&parse("Fool.Night.S01E04E05"), 1, 5, None), Some("episode"));
        assert_eq!(episode_match(&parse("Fool.Night.S01.1080p"), 1, 5, None), Some("pack"));
        assert_eq!(episode_match(&parse("Fool.Night.S01-S03"), 2, 5, None), Some("pack"));
        assert_eq!(episode_match(&parse("[X] Frieren - 17 [1080p]"), 1, 17, Some(17)), Some("episode"));
        assert_eq!(episode_match(&parse("[X] Frieren (01-28) [Batch]"), 1, 17, Some(17)), Some("pack"));
    }

    #[test]
    fn coverage_groups() {
        let c = coverage(&parse("Breaking.Bad.S01-S05.COMPLETE"), 5).unwrap();
        assert!(c.0 == "all" && c.2);
        let c = coverage(&parse("Breaking.Bad.S01-S03"), 5).unwrap();
        assert!(c.0 == "r1-3" && !c.2);
        assert_eq!(coverage(&parse("Breaking.Bad.S02.1080p"), 5).unwrap().0, "s2");
        assert_eq!(coverage(&parse("Sherlock.Complete.Series"), 4).unwrap().0, "all");
        assert_eq!(coverage(&parse("Chernobyl S01 1080p"), 1).unwrap().0, "all");
        assert!(coverage(&parse("Show.S01E01"), 3).is_none());
    }

    fn ep(n: i64, d: &str) -> Value {
        json!({"episode_number": n, "air_date": d, "name": format!("Ep {}", n)})
    }

    #[test]
    fn missing_episodes() {
        let today = parse_date(Some(&json!("2026-12-01"))).unwrap().0;
        let show = json!({"status": "Returning Series", "in_production": true, "original_language": "en", "genres": [],
            "seasons": [{"season_number": 1, "air_date": "2024-01-01"}, {"season_number": 2, "air_date": "2026-11-01"}, {"season_number": 3, "air_date": "2027-05-01"}],
            "next_episode_to_air": {"season_number": 2, "episode_number": 6, "air_date": "2026-12-08", "name": "Six"}});
        let mut seasons: BTreeMap<i64, Value> = BTreeMap::new();
        seasons.insert(1, json!({"episodes": (1..6).map(|i| ep(i, &format!("2024-01-{:02}", i))).collect::<Vec<Value>>()}));
        seasons.insert(2, json!({"episodes": [ep(1, "2026-11-01"), ep(2, "2026-11-08"), ep(3, "2026-11-15"), ep(4, "2026-11-22"), ep(5, "2026-11-29"), ep(6, "2026-12-08")]}));
        let local = vec![(1, 1), (1, 2), (1, 4), (1, 5), (2, 1), (2, 2)];
        let m = missing(&show, &seasons, &local, today, false);
        let list = m["missing"].as_array().unwrap().clone();
        let got: Vec<(i64, i64)> = list.iter().map(|x| (x["season"].as_i64().unwrap(), x["episode"].as_i64().unwrap())).collect();
        assert_eq!(got, vec![(2, 5), (2, 4), (2, 3), (1, 3)]);
        assert_eq!(m["newCount"], json!(3));
        assert_eq!(list.iter().find(|x| x["season"] == json!(1)).unwrap()["new"], json!(false));
        assert_eq!(m["ongoing"], json!(true));
        assert_eq!(m["next"]["episode"], json!(6));
        assert_eq!(list.iter().find(|x| x["season"] == json!(2) && x["episode"] == json!(3)).unwrap()["absolute"], json!(8));
        let m2 = missing(&show, &seasons, &[(2, 1), (2, 2)], today, false);
        assert_eq!(m2["earlierSeasons"], json!([1]));
        assert!(m2["missing"].as_array().unwrap().iter().all(|x| x["season"] == json!(2)));
        assert_eq!(m["seasonsAired"], json!(2));
        assert_eq!(span_label(&list[..3]), "S02E03–E05");
        let mut anime = show.clone();
        anime["original_language"] = json!("ja");
        anime["genres"] = json!([{"id": 16}]);
        assert_eq!(missing(&anime, &seasons, &local, today, false)["anime"], json!(true));
    }

    #[test]
    fn dates() {
        assert_eq!(parse_date(Some(&json!("1970-01-01"))).unwrap().0, 0);
        assert_eq!(parse_date(Some(&json!("2000-03-01"))).unwrap().0, 11017);
        assert!(parse_date(Some(&json!("2023-02-30"))).is_none());
        assert!(parse_date(Some(&json!(""))).is_none());
        assert!(parse_date(None).is_none());
    }
}
