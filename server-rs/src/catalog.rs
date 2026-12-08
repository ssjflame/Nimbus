//! The TMDB catalogue, ported from server/server.py: list items (norm), ratings + hover-card tags (meta.json, shared
//! with the Python server), page rows, row paging, search, seasons, people and /api/ratings.
//! Card artwork is in catalog/art.rs, the details window and the hero list in catalog/details.rs. Filters and
//! recommendations are ported separately (see COMPAT.md). Dates use UTC where the Python server uses the computer's local time.
use crate::http::{Req, Resp};
use crate::tmdb::{Tmdb, TmdbError};
use crate::util::{now, parse_qs, read_json, truthy, write_json};
use indexmap::IndexMap;
use serde_json::{json, Map, Value};
use std::collections::{HashMap, HashSet, VecDeque};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

mod art;
mod available;
mod details;
mod filter;
mod img;
mod recs;

#[derive(Debug, Clone, PartialEq)]
pub enum CErr {
    NoKey,
    Offline,
    NotFound,
    Msg(String),
}

impl From<TmdbError> for CErr {
    fn from(e: TmdbError) -> CErr {
        match e {
            TmdbError::NoKey => CErr::NoKey,
            TmdbError::Offline => CErr::Offline,
            TmdbError::NotFound => CErr::NotFound,
            TmdbError::Other(m) => CErr::Msg(m),
        }
    }
}

pub type CRes<T> = Result<T, CErr>;

// ---------------------------------------------------------------- small JSON helpers (Python dict semantics)
/// d.get(k) or "" for strings
pub fn gs<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(|x| x.as_str()).unwrap_or("")
}
pub fn gi(v: &Value, k: &str) -> Option<i64> {
    v.get(k).and_then(|x| x.as_i64().or_else(|| x.as_f64().map(|f| f as i64)))
}
pub fn gf(v: &Value, k: &str) -> f64 {
    v.get(k).and_then(|x| x.as_f64()).unwrap_or(0.0)
}
pub fn garr<'a>(v: &'a Value, k: &str) -> &'a [Value] {
    v.get(k).and_then(|x| x.as_array()).map(|a| a.as_slice()).unwrap_or(&[])
}
/// d.get(k, default): the value when the key exists (even null), else the default
pub fn getd(v: &Value, k: &str, default: Value) -> Value {
    match v.get(k) {
        Some(x) => x.clone(),
        None => default,
    }
}
/// d.get(k) or default
pub fn get_or(v: &Value, k: &str, default: Value) -> Value {
    match v.get(k) {
        Some(x) if truthy(Some(x)) => x.clone(),
        _ => default,
    }
}
/// d.get(k) (null when missing)
pub fn getn(v: &Value, k: &str) -> Value {
    v.get(k).cloned().unwrap_or(Value::Null)
}
pub fn params_of(v: &Value) -> Vec<(String, Value)> {
    v.as_object().map(|o| o.iter().map(|(k, x)| (k.clone(), x.clone())).collect()).unwrap_or_default()
}
/// dict(params, key=value)
pub fn with_param(v: &Value, k: &str, x: Value) -> Value {
    let mut o = v.as_object().cloned().unwrap_or_default();
    o.insert(k.to_string(), x);
    Value::Object(o)
}
/// Python round(x, 1) on a rating that may be missing, an int or a float
pub fn round1(v: Option<&Value>) -> Value {
    match v {
        Some(x) if truthy(Some(x)) => {
            if x.is_i64() || x.is_u64() {
                x.clone()
            } else {
                let f = x.as_f64().unwrap_or(0.0);
                json!(format!("{:.1}", f).parse::<f64>().unwrap_or(f))
            }
        }
        _ => json!(0),
    }
}

// ---------------------------------------------------------------- dates (UTC)
pub fn ymd(secs: f64) -> String {
    let days = (secs / 86400.0).floor() as i64;
    let z = days + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    format!("{:04}-{:02}-{:02}", y, m, d)
}
/// time.strftime("%Y-%m-%d"): today's date where the server is (local time, like the Python server), not UTC.
/// Related TMDB sources to keep a list going once its own pages run out: popular / most-voted / best-rated / newest
/// per kind, for the given genre (if any) first, then broad genres. Never adult.
pub fn broad_sources(kinds: &[&'static str], genre: Option<&Value>) -> Vec<(String, Value, Option<&'static str>)> {
    let today = today_str();
    let mut gs: Vec<Option<Value>> = vec![];
    if let Some(g) = genre {
        gs.push(Some(g.clone()));
    }
    gs.push(None);
    for g in ["28", "35", "18", "16", "80", "99", "10751", "878", "9648", "10765", "10759", "27", "53", "10749", "14", "12", "36"] {
        if genre.and_then(|x| x.as_str()) != Some(g) {
            gs.push(Some(json!(g)));
        }
    }
    let mut out = vec![];
    for g in gs.iter() {
        for k in kinds {
            for (sort, min_votes) in [("popularity.desc", 0), ("vote_count.desc", 0), ("vote_average.desc", 150), ("date", 30)] {
                let sort_by = if sort == "date" { if *k == "movie" { "primary_release_date.desc" } else { "first_air_date.desc" } } else { sort };
                let mut p = json!({"sort_by": sort_by, "include_adult": "false"});
                if let Some(g) = g {
                    p["with_genres"] = g.clone();
                }
                if min_votes > 0 {
                    p["vote_count.gte"] = json!(min_votes);
                }
                if sort == "date" {
                    p[if *k == "movie" { "primary_release_date.lte" } else { "first_air_date.lte" }] = json!(today.clone());
                }
                out.push((format!("/discover/{}", k), p, Some(*k)));
            }
        }
    }
    out
}

pub fn today_str() -> String {
    let t = now();
    ymd(t + local_offset(t) as f64)
}

/// Seconds east of UTC for the server's time zone at `t` (0 when unknown).
#[cfg(unix)]
pub fn local_offset(t: f64) -> i64 {
    // struct tm starts the same on Linux and macOS: nine ints, then tm_gmtoff and tm_zone
    #[repr(C)]
    struct Tm {
        f: [std::os::raw::c_int; 9],
        gmtoff: std::os::raw::c_long,
        zone: *const std::os::raw::c_char,
    }
    extern "C" {
        fn localtime_r(t: *const i64, out: *mut Tm) -> *mut Tm;
    }
    let secs = t as i64;
    let mut tm = Tm { f: [0; 9], gmtoff: 0, zone: std::ptr::null() };
    // SAFETY: localtime_r only writes the struct we pass; time_t is 64-bit on the platforms we build for
    let ok = unsafe { !localtime_r(&secs, &mut tm).is_null() };
    if ok && tm.gmtoff.abs() <= 18 * 3600 {
        tm.gmtoff as i64
    } else {
        0
    }
}

#[cfg(not(unix))]
pub fn local_offset(_t: f64) -> i64 {
    0
}
fn first_chars(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}
fn year_of(date: &str) -> Value {
    let y = first_chars(date, 4);
    if !y.is_empty() && y.chars().all(|c| c.is_ascii_digit()) {
        json!(y.parse::<i64>().unwrap_or(0))
    } else {
        Value::Null
    }
}

// ---------------------------------------------------------------- age ratings (UK bands)
const EU_ORDER: [&str; 20] = ["IE", "NL", "DE", "FR", "ES", "IT", "SE", "DK", "NO", "FI", "AT", "CH", "BE", "PT", "PL", "IS", "CZ", "HU", "GR", "LU"];

fn gb_cert(v: &str) -> Option<&'static str> {
    Some(match v {
        "U" | "UC" => "U",
        "PG" => "PG",
        "12A" => "12A",
        "12" => "12",
        "15" => "15",
        "18" | "R18" => "18",
        _ => return None,
    })
}
fn us_movie(v: &str) -> Option<&'static str> {
    Some(match v {
        "G" => "U",
        "PG" => "PG",
        "PG-13" => "12A",
        "R" => "15",
        "NC-17" => "18",
        _ => return None,
    })
}
fn us_tv(v: &str) -> Option<&'static str> {
    Some(match v {
        "TV-Y" | "TV-G" | "G" => "U",
        "TV-Y7" | "TV-Y7-FV" | "TV-PG" | "PG" => "PG",
        "TV-14" | "PG-13" => "12",
        "TV-MA" | "NC-17" => "18",
        "R" => "15",
        _ => return None,
    })
}
fn ie_cert(v: &str) -> Option<&'static str> {
    Some(match v {
        "G" => "U",
        "PG" => "PG",
        "12A" => "12A",
        "12" => "12",
        "15A" | "15" | "16" => "15",
        "18" => "18",
        _ => return None,
    })
}
fn age_to_cert(age: i64, is_show: bool) -> &'static str {
    if age <= 4 {
        "U"
    } else if age <= 9 {
        "PG"
    } else if age <= 14 {
        if is_show {
            "12"
        } else {
            "12A"
        }
    } else if age <= 16 {
        "15"
    } else {
        "18"
    }
}
/// One certificate from any country -> the nearest UK one (U, PG, 12A, 12, 15, 18), or None.
pub fn cert_norm(value: &str, country: &str, is_show: bool) -> Option<&'static str> {
    let v: String = value.trim().to_uppercase().replace(' ', "");
    if v.is_empty() || matches!(v.as_str(), "NR" | "NOTRATED" | "UNRATED" | "N/A" | "-" | "TBC" | "E" | "EXEMPT") {
        return None;
    }
    let tv12 = |c: &'static str| if is_show && c == "12A" { "12" } else { c };
    if country == "GB" {
        return gb_cert(&v).map(|c| tv12(c));
    }
    if country == "US" {
        return if is_show { us_tv(&v) } else { us_movie(&v).or_else(|| us_tv(&v)) };
    }
    if country == "IE" {
        if let Some(c) = ie_cert(&v) {
            return Some(tv12(c));
        }
    }
    if matches!(v.as_str(), "U" | "AL" | "TP" | "A" | "G" | "T" | "BTL" | "ALLE" | "L") {
        return Some("U");
    }
    let digits: String = v.chars().skip_while(|c| !c.is_ascii_digit()).take_while(|c| c.is_ascii_digit()).take(2).collect();
    if digits.is_empty() {
        None
    } else {
        Some(age_to_cert(digits.parse().unwrap_or(0), is_show))
    }
}

/// country -> (certificate, descriptors) from a details payload
fn ratings_by_country(d: &Value, is_show: bool) -> IndexMap<String, (String, Vec<String>)> {
    let mut out: IndexMap<String, (String, Vec<String>)> = IndexMap::new();
    let strs = |v: &Value| -> Vec<String> { v.as_array().map(|a| a.iter().map(|x| x.as_str().map(|s| s.to_string()).unwrap_or_else(|| x.to_string())).collect()).unwrap_or_default() };
    if is_show {
        for r in garr(d.get("content_ratings").unwrap_or(&Value::Null), "results") {
            if truthy(r.get("rating")) {
                out.insert(gs(r, "iso_3166_1").to_string(), (gs(r, "rating").to_string(), strs(r.get("descriptors").unwrap_or(&Value::Null))));
            }
        }
    } else {
        for r in garr(d.get("release_dates").unwrap_or(&Value::Null), "results") {
            let mut rds: Vec<&Value> = garr(r, "release_dates").iter().collect();
            // theatrical (3) / digital (4) / physical (5) first, then any
            rds.sort_by_key(|x| {
                let t = gi(x, "type").unwrap_or(-1);
                (!matches!(t, 3 | 4 | 5 | 2), !truthy(x.get("certification")))
            });
            let certs: Vec<String> = rds.iter().filter(|x| truthy(x.get("certification"))).map(|x| gs(x, "certification").to_string()).collect();
            let mut desc: Vec<String> = vec![];
            for rd in &rds {
                for x in strs(rd.get("descriptors").unwrap_or(&Value::Null)) {
                    if !desc.contains(&x) {
                        desc.push(x);
                    }
                }
            }
            if !certs.is_empty() || !desc.is_empty() {
                out.insert(gs(r, "iso_3166_1").to_string(), (certs.first().cloned().unwrap_or_default(), desc));
            }
        }
    }
    out
}

fn country_order(by: &IndexMap<String, (String, Vec<String>)>) -> Vec<String> {
    let mut order: Vec<String> = vec!["GB".to_string()];
    order.extend(EU_ORDER.iter().map(|s| s.to_string()));
    order.push("US".to_string());
    let mut rest: Vec<String> = by.keys().cloned().collect();
    rest.sort();
    order.extend(rest);
    order
}

/// {"cert": "15", "system": "GB", "source": "GB"|"NL"|…|"US", "original": "16"} or null
pub fn age_rating_of(d: &Value, is_show: bool) -> Value {
    let by = ratings_by_country(d, is_show);
    for c in country_order(&by) {
        if let Some((orig, _)) = by.get(&c) {
            if let Some(cert) = cert_norm(orig, &c, is_show) {
                return json!({"cert": cert, "system": "GB", "source": c, "original": orig});
            }
        }
    }
    Value::Null
}

/// Earliest UK cinema/digital/physical/TV release (YYYY-MM-DD) from a movie's release_dates
pub fn gb_release_date(d: &Value) -> Option<String> {
    for r in garr(d.get("release_dates").unwrap_or(&Value::Null), "results") {
        if gs(r, "iso_3166_1") == "GB" {
            let mut ds: Vec<String> = garr(r, "release_dates")
                .iter()
                .filter(|x| truthy(x.get("release_date")) && matches!(gi(x, "type").unwrap_or(-1), 2 | 3 | 4 | 5 | 6))
                .map(|x| first_chars(gs(x, "release_date"), 10))
                .collect();
            ds.sort();
            return ds.into_iter().next();
        }
    }
    None
}

// ---------------------------------------------------------------- hover-card tags
const MOOD_WORDS: [&str; 60] = [
    "dark", "suspenseful", "exciting", "witty", "romantic", "emotional", "heartfelt", "heartwarming", "feel-good", "inspiring", "inspirational", "whimsical", "quirky", "gritty", "intense",
    "dramatic", "thrilling", "scary", "chilling", "ominous", "imaginative", "mind-bending", "cerebral", "irreverent", "goofy", "silly", "zany", "charming", "hopeful", "bittersweet",
    "melancholy", "nostalgic", "epic", "rousing", "understated", "provocative", "thought-provoking", "offbeat", "absurd", "playful", "tense", "sentimental", "uplifting", "violent", "cynical",
    "mysterious", "eerie", "comforting", "lighthearted", "earnest", "amused", "admiring", "bold", "powerful", "intimate", "joyous", "audacious", "complex", "exhilarated", "sincere",
];

fn genre_mood(g: &str) -> Option<&'static str> {
    Some(match g {
        "Horror" => "Scary",
        "Thriller" => "Suspenseful",
        "Comedy" => "Witty",
        "Action" | "Action & Adventure" | "Adventure" => "Exciting",
        "Drama" => "Emotional",
        "Romance" => "Romantic",
        "Family" | "Kids" => "Feel-Good",
        "Fantasy" | "Sci-Fi & Fantasy" => "Imaginative",
        "Science Fiction" => "Mind-Bending",
        "Crime" | "War" | "War & Politics" | "Western" => "Gritty",
        "Animation" => "Charming",
        "Documentary" => "Thought-Provoking",
        "Mystery" => "Intriguing",
        "Music" => "Rousing",
        "History" => "Epic",
        _ => return None,
    })
}

fn capitalize(w: &str) -> String {
    let mut cs = w.chars();
    match cs.next() {
        Some(c) => c.to_uppercase().collect::<String>() + cs.as_str(),
        None => String::new(),
    }
}

pub fn moods_for(keywords: &[String], genres: &[String]) -> Vec<String> {
    let mut out: Vec<String> = vec![];
    for kw in keywords {
        let w = kw.trim().to_lowercase();
        if MOOD_WORDS.contains(&w.as_str()) {
            out.push(w.split('-').map(capitalize).collect::<Vec<_>>().join("-"));
        }
    }
    for g in genres {
        if let Some(m) = genre_mood(g) {
            if !out.iter().any(|x| x == m) {
                out.push(m.to_string());
            }
        }
    }
    let mut uniq: Vec<String> = vec![];
    for x in out {
        if !uniq.contains(&x) {
            uniq.push(x);
        }
    }
    uniq.truncate(3);
    uniq
}

pub fn keyword_names(d: &Value) -> Vec<String> {
    let kw = d.get("keywords").unwrap_or(&Value::Null);
    let lst = if truthy(kw.get("keywords")) { garr(kw, "keywords") } else { garr(kw, "results") };
    lst.iter().filter(|x| x.is_object() && truthy(x.get("name"))).map(|x| gs(x, "name").to_string()).collect()
}

/// THE hover-card / details tag line (<= 3 words): TMDB tone keywords, filled from genres.
pub fn title_tags(d: &Value, kw: Option<&[String]>) -> Vec<String> {
    let own;
    let kws: &[String] = match kw {
        Some(k) => k,
        None => {
            own = keyword_names(d);
            &own
        }
    };
    let genres: Vec<String> = garr(d, "genres").iter().filter(|g| truthy(g.get("name"))).map(|g| gs(g, "name").to_string()).collect();
    moods_for(kws, &genres)
}

pub fn meta_from_details(d: &Value, is_show: bool) -> Value {
    let mut m = Map::new();
    m.insert("ageRating".into(), age_rating_of(d, is_show));
    m.insert("t".into(), json!(now() as i64));
    if d.get("keywords").map(|k| k.is_object()).unwrap_or(false) {
        m.insert("moods".into(), json!(title_tags(d, None)));
    }
    let by = ratings_by_country(d, is_show);
    let mut found = false;
    for c in country_order(&by) {
        if let Some((_, desc)) = by.get(&c) {
            if !desc.is_empty() {
                m.insert("descriptors".into(), json!(desc.iter().take(6).cloned().collect::<Vec<_>>()));
                m.insert("descriptorsSource".into(), json!(c));
                found = true;
                break;
            }
        }
    }
    if !found {
        m.insert("descriptors".into(), json!([]));
        m.insert("descriptorsSource".into(), Value::Null);
    }
    if is_show {
        let mut sc = get_or(d, "number_of_seasons", Value::Null);
        if sc.is_null() {
            let n = garr(d, "seasons").iter().filter(|x| gi(x, "season_number").unwrap_or(0) > 0).count();
            if n > 0 {
                sc = json!(n);
            }
        }
        m.insert("seasonsCount".into(), sc);
        m.insert("episodesCount".into(), getn(d, "number_of_episodes"));
    } else {
        m.insert("runtime".into(), get_or(d, "runtime", Value::Null));
        if let Some(gb) = gb_release_date(d) {
            m.insert("releaseGB".into(), json!(gb));
        }
    }
    Value::Object(m)
}

fn mkey(kind: &str, tid: i64) -> String {
    format!("{}:{}", if kind == "tv" || kind == "show" { "tv" } else { "movie" }, tid)
}

#[derive(Default)]
struct Warm {
    queue: VecDeque<String>,
    queued: HashSet<String>,
    tried: HashMap<String, f64>,
    running: bool,
    inflight: usize,
}

struct MetaStore {
    map: Option<Map<String, Value>>,
    dirty: u32,
    last_save: f64,
}

pub struct Row {
    pub title: String,
    pub path: String,
    pub params: Value,
    pub kind: Option<&'static str>,
    pub numbered: bool,
}

const MOVIE_GENRE_ROWS: [(&str, i64); 10] = [
    ("Action & Adventure", 28),
    ("Comedies", 35),
    ("Sci-Fi Films", 878),
    ("Thrillers", 53),
    ("Animated Films", 16),
    ("Romantic Films", 10749),
    ("Horror Films", 27),
    ("Documentaries", 99),
    ("Family Favourites", 10751),
    ("Crime Films", 80),
];
const TV_GENRE_ROWS: [(&str, i64); 6] = [("Crime TV", 80), ("Comedy Series", 35), ("Sci-Fi & Fantasy TV", 10765), ("Drama Series", 18), ("Reality TV", 10764), ("Docuseries", 99)];
const COMING_SOON: &str = "upcoming";
const ROW_MIN: usize = 10;
const ROW_LEN: usize = 20;

fn new_row_kind(key: &str) -> Option<Option<&'static str>> {
    match key {
        "new-all" => Some(None),
        "new-movie" => Some(Some("movie")),
        "new-tv" => Some(Some("tv")),
        _ => None,
    }
}

pub struct Catalog {
    pub tmdb: Arc<Tmdb>,
    data: PathBuf,
    config: PathBuf,
    img_base: String,
    pub region: String,
    genres: Mutex<HashMap<i64, String>>,
    meta: Mutex<MetaStore>,
    /// bumped whenever meta.json's cache changes (answers built from it can be reused until then)
    meta_gen: std::sync::atomic::AtomicU64,
    mwarm: Mutex<Warm>,
    /// image brightness measured by the Python server (data/lum.json), read-only here
    lum: Mutex<Option<Map<String, Value>>>,
    art_mem: Mutex<HashMap<String, Map<String, Value>>>,
    art_choice: Mutex<Option<Map<String, Value>>>,
    awarm: Mutex<art::ArtWarm>,
    fanart_agent: ureq::Agent,
    /// page -> (built at, items)
    hero: Mutex<HashMap<String, (f64, Vec<Value>)>>,
    /// sub-genre key -> (TMDB keyword ids, resolved at)
    kw_cache: Mutex<HashMap<String, (Vec<i64>, f64)>>,
    franchise_ids: Mutex<HashMap<String, filter::Franchise>>,
}

impl Catalog {
    /// Forget the genre names (after the TMDB key changes, like `_genres.clear()` in server.py).
    pub fn clear_genres(&self) {
        self.genres.lock().unwrap_or_else(|e| e.into_inner()).clear();
    }

    /// Forget artwork held in memory (after the fanart.tv keys change, like `_art_mem.clear()` in server.py).
    pub fn clear_art_mem(&self) {
        self.art_mem.lock().unwrap_or_else(|e| e.into_inner()).clear();
    }

    pub fn new(data: PathBuf, config: PathBuf) -> Arc<Catalog> {
        let env = |k: &str, d: &str| std::env::var(k).ok().filter(|s| !s.is_empty()).unwrap_or_else(|| d.to_string());
        Arc::new(Catalog {
            tmdb: Tmdb::new(data.clone(), config.clone()),
            data,
            config,
            img_base: env("TMDB_IMG", "https://image.tmdb.org/t/p/"),
            region: env("TMDB_REGION", "GB"),
            genres: Mutex::new(HashMap::new()),
            meta: Mutex::new(MetaStore { map: None, dirty: 0, last_save: 0.0 }),
            meta_gen: std::sync::atomic::AtomicU64::new(0),
            mwarm: Mutex::new(Warm::default()),
            lum: Mutex::new(None),
            art_mem: Mutex::new(HashMap::new()),
            art_choice: Mutex::new(None),
            awarm: Mutex::new(art::ArtWarm::default()),
            fanart_agent: ureq::AgentBuilder::new().timeout(std::time::Duration::from_secs(4)).build(),
            hero: Mutex::new(HashMap::new()),
            kw_cache: Mutex::new(HashMap::new()),
            franchise_ids: Mutex::new(HashMap::new()),
        })
    }

    pub fn has_key(&self) -> bool {
        let cfg = read_json(&self.config);
        !crate::tmdb::clean_key(cfg.get("tmdb_api_key").and_then(|v| v.as_str()).unwrap_or("")).is_empty()
    }

    /// tmdb_cached(path, params, ttl)
    pub fn tc(&self, path: &str, params: &Value, ttl: f64) -> CRes<Value> {
        Ok(self.tmdb.cached(path, &params_of(params), ttl)?)
    }
    pub fn tc12(&self, path: &str, params: &Value) -> CRes<Value> {
        self.tc(path, params, 12.0 * 3600.0)
    }
    /// `tc` without copying the cached document (read-only use)
    pub fn tca(&self, path: &str, params: &Value, ttl: f64) -> CRes<Arc<Value>> {
        Ok(self.tmdb.cached_arc(path, &params_of(params), ttl)?)
    }
    pub fn tca12(&self, path: &str, params: &Value) -> CRes<Arc<Value>> {
        self.tca(path, params, 12.0 * 3600.0)
    }

    pub fn img(&self, path: Option<&Value>, size: &str) -> Value {
        match path.and_then(|p| p.as_str()) {
            Some(p) if !p.is_empty() => json!(format!("{}{}{}", self.img_base, size, p)),
            _ => Value::Null,
        }
    }

    /// Genre names for TMDB genre ids, looked up in place (genre_map copies the whole map; this runs per title).
    fn genre_names(&self, ids: &[Value]) -> Vec<String> {
        {
            let g = self.genres.lock().unwrap_or_else(|e| e.into_inner());
            if !g.is_empty() {
                return ids.iter().filter_map(|x| x.as_i64().and_then(|i| g.get(&i).cloned())).collect();
            }
        }
        let gm = self.genre_map().unwrap_or_default();
        ids.iter().filter_map(|x| x.as_i64().and_then(|i| gm.get(&i).cloned())).collect()
    }

    pub fn genre_map(&self) -> CRes<HashMap<i64, String>> {
        {
            let g = self.genres.lock().unwrap_or_else(|e| e.into_inner());
            if !g.is_empty() {
                return Ok(g.clone());
            }
        }
        let mut found: HashMap<i64, String> = HashMap::new();
        // both lists at once (a cold start waits for TMDB once, not twice)
        let answers: Vec<CRes<Value>> = std::thread::scope(|s| {
            let hs: Vec<_> = ["movie", "tv"].iter().map(|kind| s.spawn(move || self.tc(&format!("/genre/{}/list", kind), &Value::Null, 14.0 * 86400.0))).collect();
            hs.into_iter().map(|h| h.join().unwrap_or(Err(CErr::Offline))).collect()
        });
        for answer in answers {
            match answer {
                Ok(d) => {
                    for g in garr(&d, "genres") {
                        if let Some(id) = gi(g, "id") {
                            found.insert(id, gs(g, "name").to_string());
                        }
                    }
                }
                Err(CErr::Offline) => {}
                Err(e) => return Err(e),
            }
        }
        let mut g = self.genres.lock().unwrap_or_else(|e| e.into_inner());
        if g.is_empty() {
            *g = found;
        }
        Ok(g.clone())
    }

    // ------------------------------------------------------------ meta.json (ratings + tags), shared with Python
    pub fn meta_store(&self, kind: &str, tid: i64, m: &Value) {
        let mut st = self.meta.lock().unwrap_or_else(|e| e.into_inner());
        if st.map.is_none() {
            let v = read_json(&self.data.join("meta.json"));
            st.map = Some(v.as_object().cloned().unwrap_or_default());
        }
        if let Some(map) = st.map.as_mut() {
            map.insert(mkey(kind, tid), m.clone());
        }
        self.meta_gen.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
        st.dirty += 1;
        if st.dirty >= 20 || now() - st.last_save > 3.0 {
            st.dirty = 0;
            st.last_save = now();
            if let Some(map) = st.map.as_ref() {
                let _ = write_json(&self.data.join("meta.json"), &Value::Object(map.clone()));
            }
        }
    }

    pub fn meta_flush(&self) {
        let mut st = self.meta.lock().unwrap_or_else(|e| e.into_inner());
        if st.dirty > 0 {
            st.dirty = 0;
            st.last_save = now();
            if let Some(map) = st.map.as_ref() {
                let _ = write_json(&self.data.join("meta.json"), &Value::Object(map.clone()));
            }
        }
    }

    /// Look at one cached meta entry without copying it (None = not cached or older than 30 days).
    fn meta_ref<R>(&self, kind: &str, tid: i64, f: impl FnOnce(Option<&Value>) -> R) -> R {
        let mut st = self.meta.lock().unwrap_or_else(|e| e.into_inner());
        if st.map.is_none() {
            let v = read_json(&self.data.join("meta.json"));
            st.map = Some(v.as_object().cloned().unwrap_or_default());
        }
        let m = st.map.as_ref().and_then(|m| m.get(&mkey(kind, tid))).filter(|m| truthy(Some(*m)) && now() - gf(m, "t") < 30.0 * 86400.0);
        f(m)
    }

    /// Changes whenever the meta cache does.
    pub fn meta_gen(&self) -> u64 {
        self.meta_gen.load(std::sync::atomic::Ordering::SeqCst)
    }

    pub fn meta_cached(&self, kind: &str, tid: i64) -> Option<Value> {
        self.meta_ref(kind, tid, |m| m.cloned())
    }

    pub fn meta_complete(&self, kind: &str, tid: i64) -> bool {
        self.meta_ref(kind, tid, |m| m.map(|m| m.get("moods").map(|x| !x.is_null()).unwrap_or(false)).unwrap_or(false))
    }

    /// Public hover-card fields from the cache only; empty when not cached yet.
    pub fn meta_fields(&self, kind: &str, tid: i64) -> Map<String, Value> {
        self.meta_ref(kind, tid, |m| {
            let mut out = Map::new();
            let m = match m {
                Some(m) => m,
                None => return out,
            };
            out.insert("ageRating".into(), getn(m, "ageRating"));
            out.insert("descriptors".into(), get_or(m, "descriptors", json!([])));
            if m.get("moods").map(|x| !x.is_null()).unwrap_or(false) {
                out.insert("tags".into(), m["moods"].clone());
            }
            for f in ["runtime", "seasonsCount", "episodesCount"] {
                if m.get(f).map(|x| !x.is_null()).unwrap_or(false) {
                    out.insert(f.into(), m[f].clone());
                }
            }
            out
        })
    }

    pub fn fetch_meta(&self, kind: &str, tid: i64) -> CRes<Value> {
        let is_show = kind == "tv" || kind == "show";
        let k = if is_show { "tv" } else { "movie" };
        let d = self.tca(&format!("/{}/{}", k, tid), &json!({"append_to_response": if is_show { "content_ratings,keywords" } else { "release_dates,keywords" }}), 14.0 * 86400.0)?;
        let m = meta_from_details(&d, is_show);
        self.meta_store(k, tid, &m);
        Ok(m)
    }

    pub fn meta_pending(&self) -> usize {
        let w = self.mwarm.lock().unwrap_or_else(|e| e.into_inner());
        w.queue.len() + w.inflight
    }

    /// Queue (kind, tmdbId) pairs whose meta isn't cached; a background dispatcher fetches up to 6 at a time.
    pub fn warm_meta(self: &Arc<Self>, keys: &[(String, i64)], front: bool) {
        if !self.has_key() {
            return;
        }
        let t = now();
        {
            let mut w = self.mwarm.lock().unwrap_or_else(|e| e.into_inner());
            for (kind, tid) in keys {
                let key = mkey(kind, *tid);
                if w.queued.contains(&key) || t - w.tried.get(&key).copied().unwrap_or(0.0) < 600.0 {
                    continue;
                }
                if self.meta_complete(kind, *tid) {
                    continue;
                }
                w.queued.insert(key.clone());
                if front {
                    w.queue.push_front(key);
                } else {
                    w.queue.push_back(key);
                }
            }
            if w.running || w.queue.is_empty() {
                return;
            }
            w.running = true;
        }
        let me = self.clone();
        std::thread::spawn(move || {
            loop {
                let key = {
                    let mut w = me.mwarm.lock().unwrap_or_else(|e| e.into_inner());
                    if w.inflight >= 6 {
                        None
                    } else {
                        match w.queue.pop_front() {
                            Some(k) => {
                                w.inflight += 1;
                                w.tried.insert(k.clone(), now());
                                Some(k)
                            }
                            None => {
                                if w.inflight == 0 {
                                    w.running = false;
                                    break;
                                }
                                None
                            }
                        }
                    }
                };
                if let Some(key) = key {
                    let me2 = me.clone();
                    std::thread::spawn(move || {
                        crate::tmdb::mark_background();
                        let mut parts = key.splitn(2, ':');
                        let k = parts.next().unwrap_or("movie").to_string();
                        if let Some(tid) = parts.next().and_then(|x| x.parse::<i64>().ok()) {
                            let _ = me2.fetch_meta(&k, tid);
                        }
                        let mut w = me2.mwarm.lock().unwrap_or_else(|e| e.into_inner());
                        w.inflight = w.inflight.saturating_sub(1);
                        w.queued.remove(&key);
                    });
                }
                std::thread::sleep(std::time::Duration::from_millis(60));
            }
            me.meta_flush();
        });
    }

    /// /api/ratings?ids=movie:1,tv:2,show:3 (max 60) -> {id: fields}. Uncached ones are fetched for up to 4 s.
    pub fn batch_ratings(self: &Arc<Self>, ids: &[String]) -> Value {
        let mut uniq: Vec<(String, String, i64)> = vec![];
        for i in ids {
            let mut parts = i.splitn(2, ':');
            let kind = parts.next().unwrap_or("");
            let num = parts.next().unwrap_or("");
            if !matches!(kind, "movie" | "show" | "tv") || num.is_empty() || !num.bytes().all(|b| b.is_ascii_digit()) {
                continue;
            }
            if uniq.iter().any(|(x, _, _)| x == i) {
                continue;
            }
            if let Ok(tid) = num.parse::<i64>() {
                uniq.push((i.clone(), kind.to_string(), tid));
            }
            if uniq.len() >= 60 {
                break;
            }
        }
        let mut out = Map::new();
        let mut todo: Vec<(String, String, i64)> = vec![];
        for (id, kind, tid) in uniq {
            let f = self.meta_fields(&kind, tid);
            if !f.is_empty() {
                out.insert(id, Value::Object(f));
            } else {
                todo.push((id, kind, tid));
            }
        }
        if !todo.is_empty() && self.has_key() {
            let (tx, rx) = std::sync::mpsc::channel::<(String, Map<String, Value>)>();
            let slots = Arc::new(Mutex::new(todo.clone()));
            for _ in 0..std::cmp::min(6, todo.len()) {
                let me = self.clone();
                let tx = tx.clone();
                let slots = slots.clone();
                std::thread::spawn(move || loop {
                    let job = slots.lock().unwrap_or_else(|e| e.into_inner()).pop();
                    let (id, kind, tid) = match job {
                        Some(j) => j,
                        None => break,
                    };
                    if me.fetch_meta(&kind, tid).is_ok() {
                        let _ = tx.send((id, me.meta_fields(&kind, tid)));
                    } else {
                        let _ = tx.send((id, Map::new()));
                    }
                });
            }
            drop(tx);
            let deadline = std::time::Instant::now() + std::time::Duration::from_secs(4);
            let mut got = 0usize;
            while got < todo.len() {
                let left = deadline.saturating_duration_since(std::time::Instant::now());
                if left.is_zero() {
                    break;
                }
                match rx.recv_timeout(left) {
                    Ok((id, f)) => {
                        got += 1;
                        if !f.is_empty() {
                            out.insert(id, Value::Object(f));
                        }
                    }
                    Err(_) => break,
                }
            }
        }
        Value::Object(out)
    }

    // ------------------------------------------------------------ list items
    /// (releaseDate, released) for a raw TMDB item. Films prefer the cached UK release; unknown date = not out.
    pub fn release_info(&self, item: &Value, kind: &str) -> (Value, bool) {
        let mut date = (if kind == "movie" { gs(item, "release_date") } else { gs(item, "first_air_date") }).to_string();
        if kind == "movie" {
            if let Some(id) = gi(item, "id").filter(|i| *i != 0) {
                let m = self.meta_cached("movie", id).unwrap_or(Value::Null);
                if truthy(m.get("releaseGB")) {
                    date = gs(&m, "releaseGB").to_string();
                } else if item.get("release_dates").map(|x| x.is_object()).unwrap_or(false) {
                    if let Some(gb) = gb_release_date(item) {
                        date = gb;
                    }
                }
            }
        }
        let date = first_chars(&date, 10);
        let released = !date.is_empty() && date <= today_str();
        (if date.is_empty() { Value::Null } else { json!(date) }, released)
    }

    pub fn norm(&self, item: &Value, kind: Option<&str>) -> Option<Value> {
        let kind = match kind {
            Some(k) => k.to_string(),
            None => gs(item, "media_type").to_string(),
        };
        if (kind != "movie" && kind != "tv") || !(truthy(item.get("backdrop_path")) || truthy(item.get("poster_path"))) {
            return None;
        }
        let date = if truthy(item.get("release_date")) { gs(item, "release_date") } else { gs(item, "first_air_date") };
        let mut genres: Vec<String> = self.genre_names(garr(item, "genre_ids"));
        if genres.is_empty() {
            genres = garr(item, "genres").iter().map(|g| gs(g, "name").to_string()).collect();
        }
        let t = if kind == "movie" { "movie" } else { "show" };
        let id = gi(item, "id")?;
        let title = if truthy(item.get("title")) { gs(item, "title") } else { gs(item, "name") };
        let (rd, released) = self.release_info(item, &kind);
        let mut o = Map::new();
        o.insert("id".into(), json!(format!("tmdb:{}:{}", t, id)));
        o.insert("tmdbId".into(), json!(id));
        o.insert("type".into(), json!(t));
        o.insert("title".into(), json!(title));
        o.insert("year".into(), year_of(date));
        o.insert("description".into(), getd(item, "overview", json!("")));
        o.insert("genres".into(), json!(genres));
        o.insert("poster".into(), self.img(item.get("poster_path"), "w342"));
        o.insert("backdrop".into(), self.img(item.get("backdrop_path"), "w780"));
        o.insert("rating".into(), round1(item.get("vote_average")));
        o.insert("votes".into(), get_or(item, "vote_count", json!(0)));
        o.insert("catalog".into(), json!(true));
        o.insert("available".into(), json!(false));
        o.insert("hd".into(), json!(true));
        o.insert("releaseDate".into(), rd);
        o.insert("released".into(), json!(released));
        for (k, v) in self.card_from_cache(&kind, id) {
            o.insert(k, v);
        }
        let mf = self.meta_fields(&kind, id);
        let has_tags = mf.contains_key("tags");
        for (k, v) in mf {
            o.insert(k, v);
        }
        if !has_tags {
            o.insert("tagsPending".into(), json!(true));
        }
        Some(Value::Object(o))
    }

    /// released Some(true): only titles already out; Some(false): only upcoming; None: all.
    pub fn norm_list(self: &Arc<Self>, results: Option<&Value>, kind: Option<&str>, limit: usize, released: Option<bool>) -> Vec<Value> {
        let mut out: Vec<Value> = vec![];
        let mut seen: HashSet<String> = HashSet::new();
        for it in results.and_then(|r| r.as_array()).map(|a| a.as_slice()).unwrap_or(&[]) {
            let n = match self.norm(it, kind) {
                Some(n) => n,
                None => continue,
            };
            if let Some(want) = released {
                if n.get("released").and_then(|x| x.as_bool()) != Some(want) {
                    continue;
                }
            }
            let id = gs(&n, "id").to_string();
            if seen.insert(id) {
                out.push(n);
            }
        }
        out.truncate(limit);
        let need: Vec<(String, i64)> = out.iter().filter(|x| x.get("tags").is_none()).filter_map(|x| gi(x, "tmdbId").map(|i| (gs(x, "type").to_string(), i))).collect();
        self.warm_meta(&need, false);
        let art: Vec<(String, i64)> = out.iter().filter(|x| x.get("artCached") == Some(&json!(false))).filter_map(|x| gi(x, "tmdbId").map(|i| (gs(x, "type").to_string(), i))).collect();
        self.warm_art(&art, false);
        out
    }

    // ------------------------------------------------------------ rows
    pub fn row_registry(&self) -> IndexMap<String, Row> {
        let r = json!({"region": self.region});
        let e = json!({});
        let mut reg: IndexMap<String, Row> = IndexMap::new();
        let mut add = |key: &str, title: &str, path: &str, params: Value, kind: Option<&'static str>, numbered: bool| {
            reg.insert(key.to_string(), Row { title: title.to_string(), path: path.to_string(), params, kind, numbered });
        };
        add("trending-all", "Trending Now", "/trending/all/week", e.clone(), None, false);
        add("trending-movie", "Trending Films", "/trending/movie/week", e.clone(), Some("movie"), false);
        add("trending-tv", "Trending TV", "/trending/tv/week", e.clone(), Some("tv"), false);
        add("top10-movie", "Top 10 Films This Week", "/trending/movie/week", e.clone(), Some("movie"), true);
        add("top10-tv", "Top 10 Shows This Week", "/trending/tv/week", e.clone(), Some("tv"), true);
        add("popular-movie", "Popular Films", "/movie/popular", r.clone(), Some("movie"), false);
        add("top-movie", "Critically Acclaimed Films", "/movie/top_rated", r.clone(), Some("movie"), false);
        add("upcoming", "Coming Soon", "/movie/upcoming", r.clone(), None, false);
        add("popular-tv", "Popular Shows", "/tv/popular", e.clone(), Some("tv"), false);
        add("top-tv", "Binge-worthy Shows", "/tv/top_rated", e.clone(), Some("tv"), false);
        add("anime", "Anime", "/discover/tv", json!({"with_genres": 16, "with_original_language": "ja", "sort_by": "popularity.desc"}), Some("tv"), false);
        add("anime-movie", "Anime Films", "/discover/movie", json!({"with_genres": 16, "with_original_language": "ja", "sort_by": "popularity.desc", "vote_count.gte": 50}), Some("movie"), false);
        add("new-all", "New on Nimbus", "", e.clone(), None, false);
        add("new-movie", "New Films", "", e.clone(), Some("movie"), false);
        add("new-tv", "New Shows", "", e.clone(), Some("tv"), false);
        add("hidden-gems", "Hidden Gems", "/discover/movie", json!({"sort_by": "vote_average.desc", "vote_average.gte": 7.3, "vote_count.gte": 300, "vote_count.lte": 2000, "without_genres": "99,10770"}), Some("movie"), false);
        add("award-films", "Award-Winning Films", "/discover/movie", json!({"sort_by": "popularity.desc", "vote_average.gte": 7.8, "vote_count.gte": 2000, "without_genres": "99"}), Some("movie"), false);
        add(
            "feelgood-films",
            "Feel-Good Films",
            "/discover/movie",
            json!({"with_genres": "35|10751", "without_genres": "27,53,80", "sort_by": "popularity.desc", "vote_average.gte": 6.8, "vote_count.gte": 500}),
            Some("movie"),
            false,
        );
        add("korean-tv", "Korean TV Dramas", "/discover/tv", json!({"with_original_language": "ko", "with_genres": 18, "sort_by": "popularity.desc", "vote_count.gte": 30}), Some("tv"), false);
        add("british-crime", "British Crime TV", "/discover/tv", json!({"with_origin_country": "GB", "with_genres": 80, "sort_by": "popularity.desc", "vote_count.gte": 20}), Some("tv"), false);
        add(
            "short-films",
            "Films Under 90 Minutes",
            "/discover/movie",
            json!({"with_runtime.lte": 90, "with_runtime.gte": 60, "sort_by": "popularity.desc", "vote_count.gte": 400, "vote_average.gte": 6.5}),
            Some("movie"),
            false,
        );
        for (t, g) in MOVIE_GENRE_ROWS.iter() {
            add(&format!("genre-movie-{}", g), t, "/discover/movie", json!({"with_genres": g, "sort_by": "popularity.desc", "vote_count.gte": 200}), Some("movie"), false);
        }
        for (t, g) in TV_GENRE_ROWS.iter() {
            add(&format!("genre-tv-{}", g), t, "/discover/tv", json!({"with_genres": g, "sort_by": "popularity.desc", "vote_count.gte": 50}), Some("tv"), false);
        }
        let today = today_str();
        for (_, row) in reg.iter_mut() {
            if row.path.starts_with("/discover/") {
                // ask TMDB for released titles only, so pages stay full
                let dk = if row.path.ends_with("movie") { "primary_release_date.lte" } else { "first_air_date.lte" };
                row.params = with_param(&row.params, dk, json!(today));
            }
        }
        reg
    }

    /// Released in the last ~60 days, most popular first. kind None = films and shows mixed.
    pub fn new_releases(self: &Arc<Self>, page: i64, kind: Option<&str>, limit: usize) -> CRes<(Vec<Value>, i64)> {
        let today = today_str();
        let since = ymd(now() - 60.0 * 86400.0);
        let mut jobs: Vec<(&'static str, &'static str, Value)> = vec![];
        if kind.is_none() || kind == Some("movie") {
            jobs.push((
                "movie",
                "/discover/movie",
                json!({"region": self.region, "page": page, "sort_by": "popularity.desc", "primary_release_date.gte": since, "primary_release_date.lte": today,
                       "with_release_type": "2|3|4|5", "vote_count.gte": 5}),
            ));
        }
        if kind.is_none() || kind == Some("tv") {
            jobs.push(("tv", "/discover/tv", json!({"page": page, "sort_by": "popularity.desc", "first_air_date.gte": since, "first_air_date.lte": today, "vote_count.gte": 3, "without_genres": "10763,10767"})));
        }
        let res = self.run_jobs(&jobs, Some(true))?;
        let mut lists: Vec<VecDeque<Value>> = res.iter().map(|r| r.0.iter().cloned().collect()).collect();
        let mut items: Vec<Value> = vec![];
        while lists.iter().any(|l| !l.is_empty()) {
            for l in lists.iter_mut() {
                if let Some(x) = l.pop_front() {
                    items.push(x);
                }
            }
        }
        items.truncate(limit);
        Ok((items, res.iter().map(|r| r.1).max().unwrap_or(1)))
    }

    /// Run list calls in parallel: (items (max 40), total pages) per job. Offline / unexpected errors give an empty list.
    fn run_jobs(self: &Arc<Self>, jobs: &[(&'static str, &'static str, Value)], released: Option<bool>) -> CRes<Vec<(Vec<Value>, i64)>> {
        let results: Vec<CRes<(Vec<Value>, i64)>> = std::thread::scope(|s| {
            let handles: Vec<_> = jobs
                .iter()
                .map(|(k, path, params)| {
                    s.spawn(move || -> CRes<(Vec<Value>, i64)> {
                        match self.tca12(path, params) {
                            Ok(d) => Ok((self.norm_list(d.get("results"), Some(*k), 40, released), std::cmp::min(gi(&d, "total_pages").filter(|x| *x != 0).unwrap_or(1), 500))),
                            Err(CErr::Offline) | Err(CErr::NotFound) => Ok((vec![], 1)),
                            Err(e) => Err(e),
                        }
                    })
                })
                .collect();
            handles.into_iter().map(|h| h.join().unwrap_or(Ok((vec![], 1)))).collect()
        });
        let mut out = vec![];
        for r in results {
            out.push(r?);
        }
        Ok(out)
    }

    /// Future films and TV premieres, soonest first.
    pub fn coming_soon(self: &Arc<Self>, page: i64, limit: usize) -> CRes<(Vec<Value>, i64)> {
        let tomorrow = ymd(now() + 86400.0);
        let jobs: Vec<(&'static str, &'static str, Value)> = vec![
            ("movie", "/movie/upcoming", json!({"region": self.region, "page": page})),
            ("movie", "/discover/movie", json!({"region": self.region, "page": page, "sort_by": "popularity.desc", "primary_release_date.gte": tomorrow, "with_release_type": "2|3"})),
            ("tv", "/discover/tv", json!({"page": page, "sort_by": "popularity.desc", "first_air_date.gte": tomorrow, "include_null_first_air_dates": "false"})),
        ];
        let res = self.run_jobs(&jobs, Some(false))?;
        let mut seen: HashSet<String> = HashSet::new();
        let mut items: Vec<Value> = vec![];
        for (lst, _) in res.iter() {
            for x in lst {
                if seen.insert(gs(x, "id").to_string()) {
                    items.push(x.clone());
                }
            }
        }
        items.truncate(std::cmp::max(limit, 1) * 2);
        items.sort_by_key(|x| if truthy(x.get("releaseDate")) { gs(x, "releaseDate").to_string() } else { "9999".to_string() });
        items.truncate(limit);
        Ok((items, res.iter().map(|r| r.1).max().unwrap_or(1)))
    }

    pub fn page_keys(page: &str) -> Vec<String> {
        let gm = |n: usize| -> Vec<String> { MOVIE_GENRE_ROWS.iter().take(n).map(|(_, g)| format!("genre-movie-{}", g)).collect() };
        let gt = |n: usize| -> Vec<String> { TV_GENRE_ROWS.iter().take(n).map(|(_, g)| format!("genre-tv-{}", g)).collect() };
        let s = |v: &[&str]| -> Vec<String> { v.iter().map(|x| x.to_string()).collect() };
        match page {
            "home" => {
                let mut films: VecDeque<String> = s(&["popular-movie", "top-movie", "upcoming", "feelgood-films", "hidden-gems"]).into_iter().chain(gm(4)).collect();
                let mut tv: VecDeque<String> = s(&["popular-tv", "top-tv", "anime", "korean-tv", "british-crime"]).into_iter().chain(gt(2)).collect();
                let mut keys = s(&["top10-movie", "top10-tv", "new-all"]);
                while !films.is_empty() || !tv.is_empty() {
                    if let Some(k) = films.pop_front() {
                        keys.push(k);
                    }
                    if let Some(k) = tv.pop_front() {
                        keys.push(k);
                    }
                }
                keys
            }
            "movies" => s(&["top10-movie", "new-movie", "popular-movie", "top-movie", "upcoming", "award-films", "hidden-gems", "feelgood-films", "short-films", "anime-movie"]).into_iter().chain(gm(10)).collect(),
            "shows" => s(&["top10-tv", "new-tv", "popular-tv", "top-tv", "upcoming", "korean-tv", "british-crime", "anime"]).into_iter().chain(gt(6)).collect(),
            _ => vec![],
        }
    }

    fn row_source(self: &Arc<Self>, reg: &IndexMap<String, Row>, page: &str, key: &str, pg: i64) -> CRes<Vec<Value>> {
        let row = &reg[key];
        if key == COMING_SOON {
            let want = match page {
                "movies" => Some("movie"),
                "shows" => Some("show"),
                _ => None,
            };
            return Ok(self.coming_soon(pg, 40)?.0.into_iter().filter(|x| want.map(|w| gs(x, "type") == w).unwrap_or(true)).collect());
        }
        if let Some(k) = new_row_kind(key) {
            return Ok(self.new_releases(pg, k, 40)?.0);
        }
        let params = if pg > 1 { with_param(&row.params, "page", json!(pg)) } else { row.params.clone() };
        let d = self.tca12(&row.path, &params)?;
        Ok(self.norm_list(d.get("results"), row.kind, 40, Some(true)))
    }

    fn row_fetch(self: &Arc<Self>, reg: &IndexMap<String, Row>, page: &str, key: &str, pg: i64) -> CRes<Vec<Value>> {
        match self.row_source(reg, page, key, pg) {
            Ok(v) => Ok(v),
            Err(CErr::Offline) | Err(CErr::NotFound) => Ok(vec![]),
            Err(e) => Err(e),
        }
    }

    fn fetch_many(self: &Arc<Self>, reg: &IndexMap<String, Row>, page: &str, keys: &[String], pg: i64) -> CRes<HashMap<String, Vec<Value>>> {
        let results: Vec<(String, CRes<Vec<Value>>)> = std::thread::scope(|s| {
            let handles: Vec<_> = keys.iter().map(|k| (k.clone(), s.spawn(move || self.row_fetch(reg, page, k, pg)))).collect();
            handles.into_iter().map(|(k, h)| (k, h.join().unwrap_or(Ok(vec![])))).collect()
        });
        let mut out = HashMap::new();
        for (k, r) in results {
            out.insert(k, r?);
        }
        Ok(out)
    }

    /// Rows for a page. A title appears in at most one row per page (Top 10 rows first, then in page order).
    pub fn catalog_rows(self: &Arc<Self>, page: &str) -> CRes<Vec<Value>> {
        let reg = self.row_registry();
        let keys = Catalog::page_keys(page);
        // genre names and the rows are fetched at the same time: a cold start waits for TMDB once, not twice
        // (rows that finish first wait on the same in-flight genre request when they name their genres)
        let (genres, raw) = std::thread::scope(|s| {
            let g = s.spawn(|| self.genre_map());
            let raw = self.fetch_many(&reg, page, &keys, 1);
            (g.join().unwrap_or(Err(CErr::Offline)), raw)
        });
        match genres {
            Ok(_) | Err(CErr::Offline) => {}
            Err(e) => return Err(e),
        }
        let raw = raw?;
        let mut seen: HashSet<String> = HashSet::new();
        let mut rows: HashMap<String, Vec<Value>> = HashMap::new();
        let mut short: Vec<String> = vec![];
        let mut order: Vec<&String> = keys.iter().collect();
        order.sort_by_key(|k| if reg[k.as_str()].numbered { 0 } else { 1 }); // Top 10s claim their titles first
        for key in order {
            let numbered = reg[key.as_str()].numbered;
            let cap = if numbered { 10 } else { ROW_LEN };
            let items: Vec<Value> = raw[key].iter().filter(|x| !seen.contains(gs(x, "id"))).take(cap).cloned().collect();
            for x in &items {
                seen.insert(gs(x, "id").to_string());
            }
            if !numbered && items.len() < ROW_MIN && !raw[key].is_empty() {
                short.push(key.clone());
            }
            rows.insert(key.clone(), items);
        }
        for pg in [2i64, 3] {
            short.retain(|k| rows[k].len() < ROW_MIN);
            if short.is_empty() {
                break;
            }
            if pg == 2 {
                // a row still short after its second page asks for a third: have those on their way already, so a
                // cold start waits for one more TMDB round trip here, not two (unused ones are what "view more" reads)
                let (me, pname, ahead) = (self.clone(), page.to_string(), short.clone());
                std::thread::spawn(move || {
                    let reg = me.row_registry();
                    std::thread::scope(|s| {
                        for k in &ahead {
                            let (me, reg, pname) = (&me, &reg, &pname);
                            s.spawn(move || {
                                let _ = me.row_fetch(reg, pname, k, 3);
                            });
                        }
                    });
                });
            }
            let more = self.fetch_many(&reg, page, &short, pg)?;
            let mut ordered = short.clone();
            ordered.sort_by_key(|k| keys.iter().position(|x| x == k).unwrap_or(0));
            for key in ordered {
                let have = rows[&key].len();
                let extra: Vec<Value> = more[&key].iter().filter(|x| !seen.contains(gs(x, "id"))).take(ROW_LEN.saturating_sub(have)).cloned().collect();
                for x in &extra {
                    seen.insert(gs(x, "id").to_string());
                }
                if let Some(r) = rows.get_mut(&key) {
                    r.extend(extra);
                }
            }
        }
        let mut out: Vec<Value> = vec![];
        for key in &keys {
            let row = &reg[key.as_str()];
            let items = &rows[key];
            if items.is_empty() || (!row.numbered && key != COMING_SOON && items.len() < 6) {
                continue; // a near-empty row looks broken; its titles are elsewhere on the page anyway
            }
            let mut o = json!({"key": key, "title": row.title, "items": items, "numbered": row.numbered});
            if key == COMING_SOON {
                o["comingSoon"] = json!(true);
            }
            out.push(o);
        }
        Ok(out)
    }

    pub fn catalog_row_page(self: &Arc<Self>, key: &str, page: &str) -> CRes<Value> {
        let reg = self.row_registry();
        let row = match reg.get(key) {
            Some(r) => r,
            None => return Err(CErr::Msg("Unknown row".into())),
        };
        let page: i64 = if page.is_empty() { 1 } else { page.trim().parse::<i64>().map_err(|_| CErr::Msg(format!("invalid literal for int() with base 10: '{}'", page)))? };
        let page = std::cmp::max(1, std::cmp::min(if page == 0 { 1 } else { page }, 5000));
        self.genre_map()?;
        if key == COMING_SOON {
            let (items, total) = self.coming_soon(page, 40)?;
            return Ok(json!({"title": row.title, "results": items, "page": page, "total_pages": total, "comingSoon": true}));
        }
        if let Some(k) = new_row_kind(key) {
            let (items, total) = self.new_releases(page, k, 40)?;
            return Ok(json!({"title": row.title, "results": items, "page": page, "total_pages": total}));
        }
        // the row's own source first (total from page 1, which the row asked for before any later page)
        let first = self.tca12(&row.path, &with_param(&row.params, "page", json!(1)))?;
        let total = std::cmp::min(gi(&first, "total_pages").filter(|x| *x != 0).unwrap_or(1), 500);
        let endless = !row.numbered;
        if page <= total {
            let d = if page == 1 { first } else { self.tca12(&row.path, &with_param(&row.params, "page", json!(page)))? };
            if page < total {
                // the page after this one is what the row asks for next: have it cached by then
                self.tmdb.prefetch(&row.path, &params_of(&with_param(&row.params, "page", json!(page + 1))));
            }
            let mut o = json!({"title": row.title, "results": self.norm_list(d.get("results"), row.kind, 40, Some(true)), "page": page, "total_pages": total});
            if endless {
                o["more"] = json!(true); // "View more" keeps going past the row's own pages (row_more below)
            }
            return Ok(o);
        }
        if !endless {
            return Ok(json!({"title": row.title, "results": [], "page": page, "total_pages": total}));
        }
        let (results, more) = self.row_more(row, page - total)?;
        Ok(json!({"title": row.title, "results": results, "page": page, "total_pages": if more { page + 1 } else { page }, "more": more}))
    }

    /// Past a row's own pages: related sources, so "View more" never runs dry — the same kind (and genre, when the
    /// row has one) by popularity, by votes, by score, newest, then what's trending this week and today.
    /// `n` counts pages past the row's own; each source gives at most 500 (TMDB's limit).
    fn row_more(self: &Arc<Self>, row: &Row, n: i64) -> CRes<(Vec<Value>, bool)> {
        let kinds: Vec<&'static str> = match row.kind { Some(k) => vec![k], None => vec!["movie", "tv"] };
        let genre = row.params.get("with_genres").cloned();
        let mut sources = broad_sources(&kinds, genre.as_ref());
        let tk = row.kind.unwrap_or("all");
        for w in ["week", "day"] {
            sources.push((format!("/trending/{}/{}", tk, w), json!({}), row.kind));
        }
        let mut rem = n;
        for (i, (path, params, kind)) in sources.iter().enumerate() {
            let first = match self.tca12(path, &with_param(params, "page", json!(1))) {
                Ok(d) => d,
                Err(_) => continue,
            };
            let t = std::cmp::min(gi(&first, "total_pages").filter(|x| *x != 0).unwrap_or(1), 500);
            if rem > t {
                rem -= t;
                continue;
            }
            let d = if rem == 1 { first } else { self.tca12(path, &with_param(params, "page", json!(rem)))? };
            let items = self.norm_list(d.get("results"), *kind, 40, Some(true));
            let more = rem < t || i + 1 < sources.len();
            return Ok((items, more));
        }
        Ok((vec![], false))
    }

    pub fn catalog_search(self: &Arc<Self>, q: &str) -> CRes<Vec<Value>> {
        let d = self.tca("/search/multi", &json!({"query": q, "include_adult": "false"}), 86400.0)?;
        Ok(self.norm_list(d.get("results"), None, 40, None))
    }

    pub fn catalog_season(&self, tid: &str, season: &str) -> CRes<Value> {
        let bad = |s: &str| CErr::Msg(format!("invalid literal for int() with base 10: '{}'", s));
        let t: i64 = tid.trim().parse().map_err(|_| bad(tid))?;
        let s: i64 = season.trim().parse().map_err(|_| bad(season))?;
        let sd = self.tca(&format!("/tv/{}/season/{}", t, s), &Value::Null, 3.0 * 86400.0)?;
        let eps: Vec<Value> = garr(&sd, "episodes")
            .iter()
            .map(|e| {
                json!({"episode": getn(e, "episode_number"), "season": s, "title": getd(e, "name", json!("")), "description": getd(e, "overview", json!("")),
                       "thumb": self.img(e.get("still_path"), "w300"), "runtime": getn(e, "runtime")})
            })
            .collect();
        Ok(json!({ "episodes": eps }))
    }

    // ------------------------------------------------------------ people
    pub fn catalog_person(self: &Arc<Self>, pid: &str, library: &Value) -> CRes<Value> {
        let pid: i64 = pid.trim().parse().map_err(|_| CErr::Msg("Unknown person".into()))?;
        let d = match self.tc(&format!("/person/{}", pid), &json!({"append_to_response": "combined_credits,images,external_ids"}), 7.0 * 86400.0) {
            Ok(d) => d,
            Err(CErr::NotFound) => return Err(CErr::Msg("We couldn't find that person".into())),
            Err(e) => return Err(e),
        };
        let mut lib: HashMap<(String, i64), String> = HashMap::new();
        for t in garr(library, "titles") {
            if let Some(tm) = gi(t, "tmdbId").filter(|x| *x != 0) {
                let ty = if gs(t, "type") == "show" { "show" } else { "movie" };
                lib.entry((ty.to_string(), tm)).or_insert_with(|| gs(t, "id").to_string());
            }
        }
        struct Merged {
            raw: Value,
            roles: Vec<String>,
            departments: Vec<String>,
        }
        let selfish = regex::Regex::new(r"(?i)\b(self|himself|herself|host|narrator)\b").ok();
        let mut merged: IndexMap<(String, i64), Merged> = IndexMap::new();
        let cc = d.get("combined_credits").cloned().unwrap_or(Value::Null);
        for c in garr(&cc, "cast").iter().chain(garr(&cc, "crew").iter()) {
            let mt = gs(c, "media_type");
            let id = match gi(c, "id").filter(|x| *x != 0) {
                Some(i) => i,
                None => continue,
            };
            if mt != "movie" && mt != "tv" {
                continue;
            }
            if mt == "tv" && truthy(c.get("character")) && selfish.as_ref().map(|r| r.is_match(gs(c, "character"))).unwrap_or(false) && gi(c, "episode_count").unwrap_or(0) <= 2 {
                continue; // one-off talk-show appearances clutter the list
            }
            let role = if truthy(c.get("character")) { gs(c, "character") } else { gs(c, "job") }.to_string();
            let key = (mt.to_string(), id);
            if let Some(m) = merged.get_mut(&key) {
                if !role.is_empty() && !m.roles.contains(&role) {
                    m.roles.push(role);
                }
                let dep = gs(c, "department").to_string();
                if !dep.is_empty() && !m.departments.contains(&dep) {
                    m.departments.push(dep);
                }
                continue;
            }
            let dep = if truthy(c.get("department")) { gs(c, "department").to_string() } else { "Acting".to_string() };
            merged.insert(key, Merged { raw: c.clone(), roles: if role.is_empty() { vec![] } else { vec![role] }, departments: vec![dep] });
        }
        let mut credits: Vec<Value> = vec![];
        for ((mt, tid), m) in merged.iter() {
            let c = &m.raw;
            let mut n = match self.norm(c, Some(mt.as_str())) {
                Some(n) => n,
                None => {
                    // no artwork at all: still list it (the page shows a placeholder)
                    let date = if truthy(c.get("release_date")) { gs(c, "release_date") } else { gs(c, "first_air_date") };
                    let ty = if mt == "movie" { "movie" } else { "show" };
                    let (rd, released) = self.release_info(c, mt);
                    let title = if truthy(c.get("title")) { gs(c, "title") } else { gs(c, "name") };
                    json!({"id": format!("tmdb:{}:{}", ty, tid), "tmdbId": tid, "type": ty, "title": title, "year": year_of(date), "poster": null, "backdrop": null,
                           "rating": round1(c.get("vote_average")), "catalog": true, "available": false, "releaseDate": rd, "released": released})
                }
            };
            let ty = gs(&n, "type").to_string();
            let lid = lib.get(&(ty, *tid)).cloned();
            n["role"] = json!(m.roles.iter().take(3).cloned().collect::<Vec<_>>().join(" / "));
            n["roles"] = json!(m.roles);
            n["department"] = json!(m.departments[0]);
            n["departments"] = json!(m.departments);
            n["inLibrary"] = json!(lid.is_some());
            n["popularity"] = get_or(c, "popularity", json!(0));
            n["voteCount"] = get_or(c, "vote_count", json!(0));
            n["episodeCount"] = getn(c, "episode_count");
            if let Some(l) = lid {
                n["libraryId"] = json!(l);
                n["available"] = json!(true);
            }
            let has_backdrop = truthy(n.get("backdrop"));
            let has_poster = truthy(n.get("poster"));
            if n.get("cardImage").is_none() {
                let ci = if has_backdrop { getn(&n, "backdrop") } else { getn(&n, "poster") };
                n["cardImage"] = ci;
            }
            if n.get("cardImageKind").is_none() {
                let ck = if has_backdrop {
                    json!("clean")
                } else if has_poster {
                    json!("text")
                } else {
                    Value::Null
                };
                n["cardImageKind"] = ck;
            }
            if n.get("cardLogo").is_none() {
                n["cardLogo"] = Value::Null;
            }
            if n.get("cardNeedsTitle").is_none() {
                n["cardNeedsTitle"] = json!(!has_poster);
            }
            credits.push(n);
        }
        credits.sort_by(|a, b| {
            let ya = gi(a, "year").unwrap_or(0);
            let yb = gi(b, "year").unwrap_or(0);
            yb.cmp(&ya).then_with(|| gs(a, "title").cmp(gs(b, "title")))
        });
        let score = |x: &Value| -> f64 { -(gf(x, "voteCount")) * (1.0 + gf(x, "popularity") / 50.0) };
        let mut ranked: Vec<Value> = credits.clone();
        ranked.sort_by(|a, b| score(a).partial_cmp(&score(b)).unwrap_or(std::cmp::Ordering::Equal));
        let known: Vec<Value> = ranked.iter().filter(|x| x.get("released") != Some(&json!(false)) && (truthy(x.get("poster")) || truthy(x.get("backdrop")))).take(8).cloned().collect();
        let need: Vec<(String, i64)> = known.iter().filter(|x| x.get("ageRating").is_none()).filter_map(|x| gi(x, "tmdbId").map(|i| (gs(x, "type").to_string(), i))).collect();
        self.warm_meta(&need, false);
        let art: Vec<(String, i64)> = ranked.iter().take(40).filter(|x| x.get("artCached") == Some(&json!(false))).filter_map(|x| gi(x, "tmdbId").map(|i| (gs(x, "type").to_string(), i))).collect();
        self.warm_art(&art, true);
        let profiles = garr(d.get("images").unwrap_or(&Value::Null), "profiles");
        let photo_path: Value = if truthy(d.get("profile_path")) { d["profile_path"].clone() } else { profiles.first().map(|p| getn(p, "file_path")).unwrap_or(Value::Null) };
        let ext = d.get("external_ids").cloned().unwrap_or(Value::Null);
        let mut links = Map::new();
        let imdb = if truthy(ext.get("imdb_id")) { gs(&ext, "imdb_id") } else { gs(&d, "imdb_id") };
        if !imdb.is_empty() {
            links.insert("imdb".into(), json!(format!("https://www.imdb.com/name/{}", imdb)));
        }
        for (k, base) in [("instagram_id", "https://www.instagram.com/"), ("twitter_id", "https://x.com/"), ("wikidata_id", "https://www.wikidata.org/wiki/")] {
            if truthy(ext.get(k)) {
                links.insert(k.replace("_id", ""), json!(format!("{}{}", base, gs(&ext, k))));
            }
        }
        links.insert("tmdb".into(), json!(format!("https://www.themoviedb.org/person/{}", pid)));
        let aka: Vec<Value> = garr(&d, "also_known_as").iter().take(4).cloned().collect();
        let age = if truthy(d.get("birthday")) { age_of(gs(&d, "birthday"), d.get("deathday").and_then(|x| x.as_str()).filter(|s| !s.is_empty())) } else { Value::Null };
        Ok(json!({"id": pid, "name": getd(&d, "name", json!("")), "photo": self.img(Some(&photo_path), "w342"), "photoHd": self.img(Some(&photo_path), "h632"),
                  "knownFor": get_or(&d, "known_for_department", json!("")), "birthday": getn(&d, "birthday"), "deathday": getn(&d, "deathday"),
                  "placeOfBirth": getn(&d, "place_of_birth"), "age": age, "bio": get_or(&d, "biography", json!("")), "alsoKnownAs": aka, "links": links,
                  "credits": credits, "knownForCredits": known, "artPending": self.art_pending()}))
    }

    pub fn perf(&self) -> Value {
        json!({"tmdb": self.tmdb.timing(), "cacheEntriesInMemory": self.tmdb.mem_len(), "warm": {"runs": 0, "last": 0.0, "secs": 0.0, "details": 0, "busy": 0.0}, "librarySecs": 0.0})
    }
}

fn parse_ymd(s: &str) -> Option<(i64, i64, i64)> {
    let p: Vec<&str> = s.split('-').collect();
    if p.len() != 3 {
        return None;
    }
    Some((p[0].parse().ok()?, p[1].parse().ok()?, p[2].parse().ok()?))
}

fn age_of(birthday: &str, deathday: Option<&str>) -> Value {
    let b = match parse_ymd(birthday) {
        Some(b) => b,
        None => return Value::Null,
    };
    let e = match deathday {
        Some(d) => match parse_ymd(d) {
            Some(e) => e,
            None => return Value::Null,
        },
        None => match parse_ymd(&today_str()) {
            Some(e) => e,
            None => return Value::Null,
        },
    };
    json!(e.0 - b.0 - if (e.1, e.2) < (b.1, b.2) { 1 } else { 0 })
}

fn err_json(e: &CErr) -> Value {
    match e {
        CErr::NoKey => json!({"error": "no_key", "rows": [], "results": []}),
        CErr::Offline => json!({"error": "offline", "offline": true, "rows": [], "results": []}),
        CErr::NotFound => json!({"error": "TMDB doesn't know that title", "rows": [], "results": []}),
        CErr::Msg(m) => json!({"error": m, "rows": [], "results": []}),
    }
}

/// Run `f` over every item on up to `workers` threads; results come back in the items' order.
pub(crate) fn par_map<T: Sync, R: Send>(items: &[T], workers: usize, f: &(dyn Fn(&T) -> R + Sync)) -> Vec<R> {
    let next = std::sync::atomic::AtomicUsize::new(0);
    let out: Mutex<Vec<Option<R>>> = Mutex::new((0..items.len()).map(|_| None).collect());
    std::thread::scope(|s| {
        for _ in 0..workers.min(items.len()) {
            s.spawn(|| loop {
                let i = next.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                if i >= items.len() {
                    break;
                }
                let r = f(&items[i]);
                out.lock().unwrap_or_else(|e| e.into_inner())[i] = Some(r);
            });
        }
    });
    out.into_inner().unwrap_or_else(|e| e.into_inner()).into_iter().flatten().collect()
}

fn all_digits(s: &str) -> bool {
    !s.is_empty() && s.chars().all(|c| c.is_ascii_digit())
}

/// The profile the request is about (?p=), which must exist.
fn recs_pid(c: &crate::routes::Ctx) -> Result<String, String> {
    if !c.p.is_empty() && crate::state::load_profiles(&c.app.data).iter().any(|p| p.get("id").and_then(|v| v.as_str()) == Some(c.p.as_str())) {
        Ok(c.p.clone())
    } else {
        Err("Unknown profile".into())
    }
}

/// Everything this module answers (plugged in through routes.rs).
pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    let cat = &c.app.cat;
    // page answers come first: background TMDB work waits until this one has gone out (see tmdb::foreground)
    let _fg = if c.path.starts_with("/api/catalog") || c.path == "/api/recs" { Some(crate::tmdb::foreground()) } else { None };
    if c.get() {
        match c.path {
            "/api/library" => {
                // answered by the library module; the titles' card art is fetched in the background meanwhile
                static LAST: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
                let t = now() as u64;
                if t.saturating_sub(LAST.swap(t, std::sync::atomic::Ordering::SeqCst)) < 20 {
                    return None; // looked a moment ago
                }
                let lib = c.app.lib.scan_shared();
                let keys: Vec<(String, i64)> = garr(&lib, "titles")
                    .iter()
                    .filter_map(|t| gi(t, "tmdbId").filter(|i| *i != 0).map(|i| (if gs(t, "type") == "show" { "show".to_string() } else { "movie".to_string() }, i)))
                    .filter(|(k, i)| cat.cached_art(k, *i, true).is_none())
                    .collect();
                cat.warm_art(&keys, true);
                return None;
            }
            "/api/art/candidates" => return Some(crate::routes::ok_json(cat.art_candidates(&c.q("key")))),
            "/img" => return Some(cat.img_serve(c.req)),
            "/api/recs" => {
                // ratings-driven recommendations (per profile)
                let pid = match recs_pid(c) {
                    Ok(p) => p,
                    Err(e) => return Some(Resp::error(400, &e)),
                };
                let ex: Vec<String> = c.q("exclude").split(',').filter(|x| !x.is_empty()).take(400).map(|x| x.to_string()).collect();
                let row = c.q("row");
                let row = if row.is_empty() { "for-you".to_string() } else { row };
                let cs = c.q("count");
                let count = match (if cs.is_empty() { "20" } else { cs.as_str() }).trim().parse::<i64>() {
                    Ok(n) => n.clamp(1, 40) as usize,
                    Err(_) => return Some(Resp::error(400, &format!("invalid literal for int() with base 10: '{}'", cs))),
                };
                // how many titles "View more" already shows (exclude is capped at 400; n keeps counting)
                let seen = c.q("n").trim().parse::<usize>().unwrap_or(0).max(ex.len());
                return Some(match cat.recommend_more(&pid, &row, count, &ex, seen, &c.app.lib.scan_shared()) {
                    Ok(v) => Resp::json(&v, 200),
                    Err(recs::RErr::Bad(m)) => Resp::error(400, &m),
                    Err(recs::RErr::C(CErr::NoKey)) => Resp::json(&json!({"error": "no_key", "items": []}), 200),
                    Err(recs::RErr::C(CErr::Offline)) => Resp::json(&json!({"error": "offline", "offline": true, "items": []}), 200),
                    Err(recs::RErr::C(e)) => Resp::error(500, gs(&err_json(&e), "error")),
                });
            }
            "/api/recs/profile" => {
                return Some(match recs_pid(c) {
                    Ok(pid) => Resp::json(&cat.recs_profile_summary(&pid, &c.app.lib.scan_shared()), 200),
                    Err(e) => Resp::error(400, &e),
                });
            }
            "/api/library/filter" => {
                let qs: HashMap<String, String> = parse_qs(c.query, false).into_iter().filter_map(|(k, v)| v.into_iter().next().map(|x| (k, x))).collect();
                return Some(Resp::json(&cat.library_filter(&qs, &c.app.lib.scan_shared()), 200));
            }
            "/api/catalog/available-rows" => {
                let cap = c.q("own");
                let recommend = c.q("recommend") != "0";
                let mut rpt = c.q("perTitle"); // "Allowed rows per movie/show" (0 = unlimited)
                if rpt.is_empty() && !c.p.is_empty() && recommend {
                    // default: the profile's Recommendations setting
                    rpt = match recs_pid(c) {
                        Ok(pid) => match cat.recs_settings(&pid).get("ownRowsPerTitle") {
                            Some(Value::String(s)) if s == "all" => "0".to_string(),
                            Some(Value::Number(n)) => n.as_i64().unwrap_or(2).to_string(),
                            Some(Value::String(s)) if s.trim().parse::<i64>().is_ok() => s.trim().to_string(),
                            _ => "2".to_string(),
                        },
                        Err(_) => "2".to_string(),
                    };
                }
                let own_cap = if all_digits(&cap) { cap.parse::<usize>().unwrap_or(0) } else { 0 };
                let per_title = if all_digits(&rpt) { rpt.parse::<usize>().unwrap_or(10).min(10) } else { 0 };
                let exclude: Vec<String> = c.q("exclude").split(',').filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
                let page = c.q("page");
                let mut v = cat.available_rows(if page.is_empty() { "home" } else { page.as_str() }, own_cap, &exclude, recommend, per_title, &c.app.lib.scan_shared());
                v["ratingPending"] = json!(cat.meta_pending());
                v["artPending"] = json!(cat.art_pending());
                return Some(Resp::json(&v, 200));
            }
            _ => {}
        }
        return route(cat, c.req, &|| c.app.lib.scan(), c.can_manage && c.local());
    }
    if c.post() && c.path == "/api/art/pin" {
        // the host picks the picture a title's cards use
        if !c.can_manage {
            return Some(Resp::error(403, "Only the host can change artwork"));
        }
        return Some(match c.body(100_000) {
            Ok(body) => crate::routes::ok_json(cat.pin_card_art(&body)),
            Err(e) => Resp::error(400, &e),
        });
    }
    if c.post() && matches!(c.path, "/api/recs/rate" | "/api/recs/settings" | "/api/recs/feedback") {
        let body = match c.body(100_000) {
            Ok(b) => b,
            Err(e) => return Some(Resp::error(400, &e)),
        };
        let pid = match recs_pid(c) {
            Ok(p) => p,
            Err(e) => return Some(Resp::error(400, &e)),
        };
        let r = match c.path {
            "/api/recs/rate" => cat.recs_rate(&pid, &body),
            "/api/recs/settings" => cat.recs_set_settings(&pid, &body).map(|s| json!({"ok": true, "settings": s})),
            _ => cat.recs_feedback(&pid, &body),
        };
        return Some(crate::routes::ok_json(r));
    }
    None
}

/// The catalogue's GET endpoints. None = not one of ours.
pub fn route(cat: &Arc<Catalog>, req: &Req, library: &dyn Fn() -> Value, host_admin: bool) -> Option<Resp> {
    let path = req.path.as_str();
    let qs: HashMap<String, String> = parse_qs(&req.query, false).into_iter().filter_map(|(k, v)| v.into_iter().next().map(|x| (k, x))).collect();
    let q = |k: &str| -> String { qs.get(k).cloned().unwrap_or_default() };
    if path == "/api/perf" {
        if !host_admin {
            return Some(Resp::error(403, "Host only"));
        }
        return Some(Resp::json(&cat.perf(), 200));
    }
    if path == "/api/ratings" {
        let ids: Vec<String> = q("ids").split(',').filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
        return Some(Resp::json(&cat.batch_ratings(&ids), 200));
    }
    if path == "/api/genres" {
        return Some(Resp::json(&cat.genre_options(), 200));
    }
    if path == "/api/franchises" {
        return Some(Resp::json(&cat.franchise_list(), 200));
    }
    if path == "/api/franchises/search" {
        return Some(Resp::json(&cat.franchise_search(&q("q")), 200));
    }
    if path == "/api/art" {
        let all = parse_qs(&req.query, false);
        let mut ids: Vec<String> = q("ids").split(',').filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
        for l in all.get("lib").cloned().unwrap_or_default() {
            if !l.is_empty() {
                ids.push(format!("lib:{}", l)); // library ids may contain commas: ?lib=<id>&lib=<id>
            }
        }
        if q("early") == "1" {
            let (art, pend) = cat.batch_art(&ids, 6.0, Some(0.9), library);
            return Some(Resp::json(&json!({"art": art, "pending": pend}), 200));
        }
        return Some(Resp::json(&cat.batch_art(&ids, 6.0, None, library).0, 200));
    }
    let what = path.strip_prefix("/api/catalog/")?;
    let pending = |mut v: Value| -> Value {
        v["ratingPending"] = json!(cat.meta_pending());
        v["artPending"] = json!(cat.art_pending());
        v
    };
    let or = |k: &str, d: &str| -> String { qs.get(k).cloned().unwrap_or_else(|| d.to_string()) };
    let res: CRes<Value> = match what {
        "rows" => cat.catalog_rows(&or("page", "home")).map(|rows| pending(json!({ "rows": rows }))),
        "row" => cat.catalog_row_page(&q("key"), &or("page", "1")).map(|v| pending(v)),
        "search" => cat.catalog_search(&q("q")).map(|r| pending(json!({ "results": r }))),
        "season" => {
            if qs.get("id").map_or(true, |v| v.is_empty()) {
                return Some(Resp::error(400, "Which title?"));
            }
            cat.catalog_season(&q("id"), &or("s", "1"))
        }
        "person" => cat.catalog_person(&q("id"), &library()),
        "details" => {
            if qs.get("id").map_or(true, |v| v.is_empty()) {
                return Some(Resp::error(400, "Which title?"));
            }
            match cat.catalog_details(&or("type", "movie"), &q("id")) {
                Err(CErr::NotFound) => {
                    let what = if details::catalog_kind(&or("type", "movie")).ok() == Some("show") { "show" } else { "film" };
                    return Some(Resp::error(404, &format!("TMDB doesn't have that {}.", what)));
                }
                other => other,
            }
        }
        "filter" => {
            let split = |k: &str| -> Vec<String> { q(k).split(',').filter(|g| !g.is_empty()).map(|g| g.to_string()).collect() };
            cat.catalog_filter(&or("type", "all"), &split("genres"), &split("exclude"), &or("sort", "popular"), &or("page", "1"), &q("franchise"), &filter::parse_extra(&qs)).map(|v| pending(v))
        }
        "franchise-match" => {
            let ids: Vec<String> = q("ids").split(',').filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
            cat.franchise_match(&q("key"), &ids).map(|ids| json!({ "ids": ids }))
        }
        "hero" => cat.hero_candidates(&or("page", "home"), 20).map(|items| json!({ "items": items })),
        "art" => {
            let ids: Vec<String> = q("ids").split(',').filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
            Ok(json!({"art": cat.batch_art(&ids, 6.0, None, library).0}))
        }
        _ => return None,
    };
    Some(match res {
        Ok(v) => Resp::json(&v, 200),
        Err(e) => Resp::json(&err_json(&e), 200),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dates() {
        assert_eq!(ymd(0.0), "1970-01-01");
        assert_eq!(ymd(1_700_000_000.0), "2023-11-14");
        assert_eq!(ymd(951_782_400.0), "2000-02-29");
        assert_eq!(age_of("2000-06-15", Some("2020-06-14")), json!(19));
        assert_eq!(age_of("2000-06-15", Some("2020-06-15")), json!(20));
    }

    #[test]
    fn certificates() {
        assert_eq!(cert_norm("12A", "GB", false), Some("12A"));
        assert_eq!(cert_norm("12A", "GB", true), Some("12"));
        assert_eq!(cert_norm("PG-13", "US", false), Some("12A"));
        assert_eq!(cert_norm("TV-MA", "US", true), Some("18"));
        assert_eq!(cert_norm("TV-14", "US", false), Some("12"));
        assert_eq!(cert_norm("16", "DE", false), Some("15"));
        assert_eq!(cert_norm("FSK 12", "DE", true), Some("12"));
        assert_eq!(cert_norm("AL", "NL", false), Some("U"));
        assert_eq!(cert_norm("NR", "US", false), None);
        assert_eq!(cert_norm("15A", "IE", false), Some("15"));
    }

    #[test]
    fn tags_and_rounding() {
        let kws = vec!["Dark".to_string(), "thought-provoking".to_string(), "heist".to_string()];
        assert_eq!(moods_for(&kws, &["Comedy".to_string(), "Drama".to_string()]), vec!["Dark", "Thought-Provoking", "Witty"]);
        assert_eq!(round1(Some(&json!(7.25))), json!(7.2));
        assert_eq!(round1(Some(&json!(7.349))), json!(7.3));
        assert_eq!(round1(Some(&json!(8))), json!(8));
        assert_eq!(round1(Some(&json!(0.0))), json!(0));
        assert_eq!(round1(None), json!(0));
    }

    #[test]
    fn age_rating_prefers_gb_then_europe_then_us() {
        let d = json!({"release_dates": {"results": [
            {"iso_3166_1": "US", "release_dates": [{"certification": "R", "type": 3}]},
            {"iso_3166_1": "DE", "release_dates": [{"certification": "16", "type": 3, "descriptors": ["Gewalt"]}]}]}});
        assert_eq!(age_rating_of(&d, false), json!({"cert": "15", "system": "GB", "source": "DE", "original": "16"}));
        let m = meta_from_details(&d, false);
        assert_eq!(m["descriptors"], json!(["Gewalt"]));
        assert_eq!(m["descriptorsSource"], json!("DE"));
    }
}
