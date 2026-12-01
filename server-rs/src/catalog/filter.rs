//! The catalogue filter (genres, franchises, sub-genres, UK age rating, years, runtime, language, score, status),
//! ported from server/server.py (catalog_filter and friends) and server/filters.py.
use super::{garr, gf, gi, gs, today_str, ymd, CErr, CRes, Catalog};
use crate::util::{now, truthy};
use serde_json::{json, Map, Value};
use std::collections::{HashMap, HashSet};
use std::sync::Arc;

/// name, film genre ids, TV genre ids, pinned original language
static UNIFIED_GENRES: [(&str, &[i64], &[i64], Option<&str>); 21] = [
    ("Action", &[28], &[10759], None),
    ("Adventure", &[12], &[10759], None),
    ("Animation", &[16], &[16], None),
    ("Anime", &[16], &[16], Some("ja")),
    ("Comedy", &[35], &[35], None),
    ("Crime", &[80], &[80], None),
    ("Documentary", &[99], &[99], None),
    ("Drama", &[18], &[18], None),
    ("Family", &[10751], &[10751], None),
    ("Fantasy", &[14], &[10765], None),
    ("History", &[36], &[], None),
    ("Horror", &[27], &[], None),
    ("Kids", &[], &[10762], None),
    ("Music", &[10402], &[], None),
    ("Mystery", &[9648], &[9648], None),
    ("Reality", &[], &[10764], None),
    ("Romance", &[10749], &[], None),
    ("Sci-Fi", &[878], &[10765], None),
    ("Thriller", &[53], &[], None),
    ("War", &[10752], &[10768], None),
    ("Western", &[37], &[37], None),
];

/// key, name, companies, collections, keywords (resolved to TMDB ids by name at runtime)
static FRANCHISES: [(&str, &str, &[&str], &[&str], &[&str]); 26] = [
    ("marvel", "Marvel", &["Marvel Studios"], &[], &[]),
    ("dc", "DC", &["DC Entertainment", "DC Films", "DC Studios", "DC Comics"], &[], &[]),
    ("star-wars", "Star Wars", &[], &["Star Wars Collection"], &["star wars"]),
    ("wizarding-world", "Harry Potter", &[], &["Harry Potter Collection", "Fantastic Beasts Collection"], &[]),
    ("middle-earth", "Lord of the Rings", &[], &["The Lord of the Rings Collection", "The Hobbit Collection"], &[]),
    ("bond", "James Bond", &[], &["James Bond Collection"], &[]),
    ("fast", "Fast & Furious", &[], &["The Fast and the Furious Collection"], &[]),
    ("jurassic", "Jurassic Park", &[], &["Jurassic Park Collection"], &[]),
    ("mission", "Mission: Impossible", &[], &["Mission: Impossible Collection"], &[]),
    ("john-wick", "John Wick", &[], &["John Wick Collection"], &[]),
    ("transformers", "Transformers", &[], &["Transformers Collection"], &[]),
    ("x-men", "X-Men", &[], &["X-Men Collection"], &[]),
    ("pirates", "Pirates of the Caribbean", &[], &["Pirates of the Caribbean Collection"], &[]),
    ("hunger-games", "Hunger Games", &[], &["The Hunger Games Collection"], &[]),
    ("matrix", "The Matrix", &[], &["The Matrix Collection"], &[]),
    ("indiana-jones", "Indiana Jones", &[], &["Indiana Jones Collection"], &[]),
    ("apes", "Planet of the Apes", &[], &["Planet of the Apes (Reboot) Collection", "Planet of the Apes (Original) Collection"], &[]),
    ("godzilla", "Godzilla & MonsterVerse", &[], &["MonsterVerse Collection"], &["godzilla"]),
    ("star-trek", "Star Trek", &[], &[], &["star trek"]),
    ("pokemon", "Pokémon", &[], &[], &["pokémon"]),
    ("pixar", "Pixar", &["Pixar"], &[], &[]),
    ("disney-animation", "Disney Animation", &["Walt Disney Animation Studios"], &[], &[]),
    ("dreamworks", "DreamWorks", &["DreamWorks Animation"], &[], &[]),
    ("illumination", "Illumination", &["Illumination"], &[], &[]),
    ("ghibli", "Studio Ghibli", &["Studio Ghibli"], &[], &[]),
    ("a24", "A24", &["A24"], &[], &[]),
];

/// key, name, TMDB keyword names, has fallback genres, fallback genre ids for films, for TV (used when no keyword resolves)
type Sub = (&'static str, &'static str, &'static [&'static str], bool, &'static [i64], &'static [i64]);
static SUBGENRES: [Sub; 30] = [
    ("psychological-thriller", "Psychological Thriller", &["psychological thriller"], true, &[53], &[9648]),
    ("crime-thriller", "Crime Thriller", &["crime thriller"], true, &[80, 53], &[80]),
    ("heist", "Heist", &["heist"], false, &[], &[]),
    ("spy", "Spy", &["spy", "espionage"], false, &[], &[]),
    ("survival", "Survival", &["survival"], false, &[], &[]),
    ("dystopian", "Dystopian", &["dystopia"], false, &[], &[]),
    ("time-travel", "Time Travel", &["time travel"], false, &[], &[]),
    ("superhero", "Superhero", &["superhero"], false, &[], &[]),
    ("zombie", "Zombie", &["zombie"], false, &[], &[]),
    ("slasher", "Slasher", &["slasher"], false, &[], &[]),
    ("supernatural", "Supernatural", &["supernatural"], false, &[], &[]),
    ("whodunit", "Mystery / Whodunit", &["whodunit", "murder mystery"], true, &[9648], &[9648]),
    ("courtroom", "Courtroom", &["courtroom", "legal drama"], false, &[], &[]),
    ("coming-of-age", "Coming of Age", &["coming of age"], false, &[], &[]),
    ("romcom", "Romantic Comedy", &["romantic comedy"], true, &[10749, 35], &[35]),
    ("dark-comedy", "Dark Comedy", &["dark comedy", "black comedy"], false, &[], &[]),
    ("satire", "Satire", &["satire"], false, &[], &[]),
    ("sports", "Sports", &["sports", "sport"], false, &[], &[]),
    ("martial-arts", "Martial Arts", &["martial arts"], false, &[], &[]),
    ("war", "War", &["war"], true, &[10752], &[10768]),
    ("true-story", "Based on a True Story", &["based on true story", "based on a true story"], false, &[], &[]),
    ("space", "Space", &["space", "outer space"], false, &[], &[]),
    ("cyberpunk", "Cyberpunk", &["cyberpunk"], false, &[], &[]),
    ("post-apocalyptic", "Post-apocalyptic", &["post-apocalyptic future", "post-apocalyptic"], false, &[], &[]),
    ("anime", "Anime", &["anime"], false, &[], &[]),
    ("mockumentary", "Mockumentary", &["mockumentary"], false, &[], &[]),
    ("musical", "Musical", &["musical"], true, &[10402], &[]),
    ("isekai", "Isekai", &["isekai"], false, &[], &[]),
    ("revenge", "Revenge", &["revenge"], false, &[], &[]),
    ("serial-killer", "Serial Killer", &["serial killer"], false, &[], &[]),
];

static CERTS: [&str; 5] = ["U", "PG", "12", "15", "18"];
static LANGUAGES: [(&str, &str); 23] = [
    ("en", "English"), ("ja", "Japanese"), ("ko", "Korean"), ("es", "Spanish"), ("fr", "French"), ("de", "German"), ("it", "Italian"), ("hi", "Hindi"),
    ("zh", "Chinese (Mandarin)"), ("cn", "Cantonese"), ("pt", "Portuguese"), ("ro", "Romanian"), ("ru", "Russian"), ("tr", "Turkish"), ("sv", "Swedish"),
    ("da", "Danish"), ("no", "Norwegian"), ("nl", "Dutch"), ("pl", "Polish"), ("th", "Thai"), ("ta", "Tamil"), ("te", "Telugu"), ("ar", "Arabic"),
];
static COUNTRIES: [(&str, &str); 21] = [
    ("GB", "United Kingdom"), ("US", "United States"), ("JP", "Japan"), ("KR", "South Korea"), ("FR", "France"), ("DE", "Germany"), ("ES", "Spain"),
    ("IT", "Italy"), ("IN", "India"), ("CN", "China"), ("HK", "Hong Kong"), ("CA", "Canada"), ("AU", "Australia"), ("IE", "Ireland"), ("SE", "Sweden"),
    ("DK", "Denmark"), ("NO", "Norway"), ("RO", "Romania"), ("BR", "Brazil"), ("MX", "Mexico"), ("TR", "Turkey"),
];

#[derive(Debug, Clone, Default)]
pub struct Extra {
    pub subgenres: Vec<String>,
    pub sub_exclude: Vec<String>,
    pub certs: Vec<String>,
    pub year_from: Option<i64>,
    pub year_to: Option<i64>,
    pub runtime: String,
    pub langs: Vec<String>,
    pub countries: Vec<String>,
    pub score: Option<f64>,
    pub status: Vec<String>,
}

#[derive(Debug, Clone, Default)]
pub struct Franchise {
    pub companies: Vec<i64>,
    pub collections: Vec<i64>,
    pub keywords: Vec<i64>,
}

fn unified(name: &str) -> Option<&'static (&'static str, &'static [i64], &'static [i64], Option<&'static str>)> {
    UNIFIED_GENRES.iter().find(|g| g.0 == name)
}

fn subgenre_key(v: &str) -> Option<&'static str> {
    let v = v.trim();
    if let Some(s) = SUBGENRES.iter().find(|s| s.0 == v) {
        return Some(s.0);
    }
    let low = v.to_lowercase();
    SUBGENRES.iter().find(|s| s.1.to_lowercase() == low).map(|s| s.0)
}

fn four_digits(s: &str) -> Option<i64> {
    if s.len() == 4 && s.bytes().all(|b| b.is_ascii_digit()) {
        s.parse().ok()
    } else {
        None
    }
}

fn parse_years(qs: &HashMap<String, String>) -> (Option<i64>, Option<i64>) {
    let (mut lo, mut hi): (Option<i64>, Option<i64>) = (None, None);
    for v in qs.get("decade").map(|s| s.as_str()).unwrap_or("").split(',') {
        let t = v.trim();
        let t = t.strip_suffix('s').unwrap_or(t);
        if let Some(y) = four_digits(t) {
            let d = y / 10 * 10;
            lo = Some(lo.map(|l| l.min(d)).unwrap_or(d));
            hi = Some(hi.map(|h| h.max(d + 9)).unwrap_or(d + 9));
        }
    }
    if let Some(y) = four_digits(qs.get("from").map(|s| s.trim()).unwrap_or("")) {
        lo = Some(lo.map(|l| l.max(y)).unwrap_or(y));
    }
    if let Some(y) = four_digits(qs.get("to").map(|s| s.trim()).unwrap_or("")) {
        hi = Some(hi.map(|h| h.min(y)).unwrap_or(y));
    }
    if let (Some(l), Some(h)) = (lo, hi) {
        if l > h {
            return (Some(h), Some(l));
        }
    }
    (lo, hi)
}

fn parse_certs(v: &str) -> Vec<String> {
    let mut out: Vec<String> = vec![];
    for c in v.replace('|', ",").split(',') {
        let mut c = c.trim().to_uppercase();
        if c == "12A" {
            c = "12".into();
        }
        if CERTS.contains(&c.as_str()) && !out.contains(&c) {
            out.push(c);
        }
    }
    out
}

fn parse_codes(v: &str, upper: bool) -> Vec<String> {
    let mut out: Vec<String> = vec![];
    for c in v.replace('|', ",").split(',') {
        let c = c.trim();
        let c = if upper { c.to_uppercase() } else { c.to_lowercase() };
        if c.len() == 2 && c.bytes().all(|b| b.is_ascii_alphabetic()) && !out.contains(&c) {
            out.push(c);
        }
    }
    out
}

fn parse_status(v: &str) -> Vec<String> {
    let mut out: Vec<String> = vec![];
    for s in v.split(',') {
        let s = s.trim().to_lowercase();
        if matches!(s.as_str(), "released" | "upcoming" | "ongoing" | "ended") && !out.contains(&s) {
            out.push(s);
        }
    }
    out
}

pub fn parse_extra(qs: &HashMap<String, String>) -> Extra {
    let g = |k: &str| qs.get(k).map(|s| s.as_str()).unwrap_or("");
    let (lo, hi) = parse_years(qs);
    let subs = |v: &str| -> Vec<String> { v.split(',').filter_map(subgenre_key).map(|s| s.to_string()).collect() };
    let score = g("score").trim().parse::<f64>().ok().filter(|s| *s > 0.0 && *s <= 10.0);
    Extra {
        subgenres: subs(g("sub")),
        sub_exclude: subs(g("subExclude")),
        certs: parse_certs(g("cert")),
        year_from: lo,
        year_to: hi,
        runtime: g("runtime").to_string(),
        langs: parse_codes(g("lang"), false),
        countries: parse_codes(g("country"), true),
        score,
        status: parse_status(g("status")),
    }
}

fn has(status: &[String], s: &str) -> bool {
    status.iter().any(|x| x == s)
}

/// Union of the requested runtime buckets for one kind: Some((lo, hi)) with None = open end
fn runtime_range(v: &str, k: &str) -> Option<(Option<i64>, Option<i64>)> {
    let bucket = |b: &str| -> Option<(Option<i64>, Option<i64>)> {
        if k == "movie" {
            match b {
                "lt90" => Some((None, Some(89))),
                "90-120" => Some((Some(90), Some(120))),
                "120-150" => Some((Some(120), Some(150))),
                "gt150" => Some((Some(151), None)),
                _ => None,
            }
        } else {
            match b {
                "lt30" => Some((None, Some(29))),
                "30-60" => Some((Some(30), Some(60))),
                "gt60" => Some((Some(61), None)),
                _ => None,
            }
        }
    };
    let rngs: Vec<(Option<i64>, Option<i64>)> = v.split(',').filter_map(|b| bucket(b.trim())).collect();
    if rngs.is_empty() {
        return None;
    }
    let lo = if rngs.iter().any(|r| r.0.is_none()) { None } else { rngs.iter().filter_map(|r| r.0).min() };
    let hi = if rngs.iter().any(|r| r.1.is_none()) { None } else { rngs.iter().filter_map(|r| r.1).max() };
    Some((lo, hi))
}

fn cmp_vals(a: &Value, b: &Value) -> std::cmp::Ordering {
    match (a.as_f64(), b.as_f64()) {
        (Some(x), Some(y)) => x.partial_cmp(&y).unwrap_or(std::cmp::Ordering::Equal),
        _ => {
            let (x, y) = (a.as_str().map(|s| s.to_string()).unwrap_or_else(|| a.to_string()), b.as_str().map(|s| s.to_string()).unwrap_or_else(|| b.to_string()));
            x.cmp(&y)
        }
    }
}

/// Merge discover params: vote/score floors keep the larger, date/runtime bounds keep the tighter one.
fn merge_params(base: &mut Map<String, Value>, extra: Map<String, Value>) {
    for (key, v) in extra {
        let cur = match base.get(&key) {
            Some(c) => c.clone(),
            None => {
                base.insert(key, v);
                continue;
            }
        };
        if matches!(key.as_str(), "vote_count.gte" | "vote_average.gte" | "with_runtime.gte") || key.ends_with("date.gte") {
            if cmp_vals(&v, &cur) == std::cmp::Ordering::Greater {
                base.insert(key, v);
            }
        } else if key == "with_runtime.lte" || key.ends_with("date.lte") {
            if cmp_vals(&v, &cur) == std::cmp::Ordering::Less {
                base.insert(key, v);
            }
        } else if key == "with_genres" {
            let s = |x: &Value| x.as_str().map(|s| s.to_string()).unwrap_or_else(|| x.to_string());
            let mut ids: Vec<String> = s(&cur).split(',').filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
            for x in s(&v).split(',') {
                if !x.is_empty() && !ids.iter().any(|i| i == x) {
                    ids.push(x.to_string());
                }
            }
            base.insert(key, json!(ids.join(",")));
        } else {
            base.insert(key, v);
        }
    }
}

fn obj(v: Value) -> Map<String, Value> {
    v.as_object().cloned().unwrap_or_default()
}

fn sort_params(sort: &str, k: &str) -> Map<String, Value> {
    let date_key = if k == "movie" { "primary_release_date" } else { "first_air_date" };
    obj(match sort {
        "rated" => json!({"sort_by": "vote_average.desc", "vote_count.gte": 300}),
        "new" => {
            let mut m = Map::new();
            m.insert("sort_by".into(), json!(format!("{}.desc", date_key)));
            m.insert(format!("{}.lte", date_key), json!(today_str()));
            m.insert("vote_count.gte".into(), json!(20));
            Value::Object(m)
        }
        "az" => json!({"sort_by": format!("{}.asc", if k == "movie" { "title" } else { "name" }), "vote_count.gte": 200}),
        _ => json!({"sort_by": "popularity.desc", "vote_count.gte": 30}),
    })
}

fn year_params(lo: Option<i64>, hi: Option<i64>, k: &str, today: &str, released: bool, upcoming: bool) -> Map<String, Value> {
    let key = if k == "movie" { "primary_release_date" } else { "first_air_date" };
    let (released, upcoming) = if !released && !upcoming { (true, false) } else { (released, upcoming) };
    let mut gte: Option<String> = lo.map(|l| format!("{:04}-01-01", l));
    let mut lte: Option<String> = hi.map(|h| format!("{:04}-12-31", h));
    if released && !upcoming {
        lte = Some(match lte {
            Some(x) if x.as_str() < today => x,
            _ => today.to_string(),
        });
    } else if upcoming && !released {
        let tomorrow = ymd(now() + 86400.0);
        gte = Some(match gte {
            Some(x) if x > tomorrow => x,
            _ => tomorrow,
        });
    }
    let mut p = Map::new();
    if let Some(g) = gte {
        p.insert(format!("{}.gte", key), json!(g));
    }
    if let Some(l) = lte {
        p.insert(format!("{}.lte", key), json!(l));
    }
    p
}

fn cert_band(cert: &str) -> Option<String> {
    let c = cert.to_uppercase();
    match c.as_str() {
        "12A" | "12" => Some("12".into()),
        "R18" => Some("18".into()),
        x if CERTS.contains(&x) => Some(c.clone()),
        _ => None,
    }
}

/// Some(true/false) when the title's rating is known, None when unknown
fn cert_matches(age_rating: Option<&Value>, certs: &[String]) -> Option<bool> {
    if certs.is_empty() {
        return Some(true);
    }
    let cert = age_rating.filter(|a| a.is_object()).map(|a| gs(a, "cert")).filter(|c| !c.is_empty())?;
    Some(cert_band(cert).map(|b| certs.contains(&b)).unwrap_or(false))
}

fn join_ids(ids: &[i64], sep: &str) -> String {
    ids.iter().map(|i| i.to_string()).collect::<Vec<_>>().join(sep)
}

/// (genre ids, pinned language) for the included genres on one kind; None = this kind can't have one of them
fn genre_ids_for(names: &[String], k: &str) -> Option<(Vec<i64>, Option<&'static str>)> {
    let mut ids: Vec<i64> = vec![];
    let mut lang: Option<&'static str> = None;
    for g in names {
        let spec = match unified(g) {
            Some(s) => s,
            None => continue,
        };
        let mine: &[i64] = if k == "movie" { spec.1 } else { spec.2 };
        if mine.is_empty() {
            return None;
        }
        for i in mine {
            if !ids.contains(i) {
                ids.push(*i);
            }
        }
        if spec.3.is_some() {
            lang = spec.3;
        }
    }
    Some((ids, lang))
}

fn exclude_ids_for(names: &[String], k: &str) -> Vec<i64> {
    let mut ids: Vec<i64> = vec![];
    for g in names {
        if let Some(spec) = unified(g) {
            if spec.3.is_none() {
                // excluding "Anime" isn't expressible by genre id alone
                for i in if k == "movie" { spec.1 } else { spec.2 } {
                    if !ids.contains(i) {
                        ids.push(*i);
                    }
                }
            }
        }
    }
    ids
}

fn best_named<'a>(results: &'a [Value], name: &str) -> Option<&'a Value> {
    let want = name.to_lowercase().trim().to_string();
    let field = |r: &Value| -> String { r.get("name").map(|n| n.as_str().map(|s| s.to_string()).unwrap_or_else(|| n.to_string())).unwrap_or_default().to_lowercase() };
    if let Some(r) = results.iter().find(|r| field(r).trim() == want) {
        return Some(r);
    }
    let words: Vec<String> = want.split(|c: char| !(c.is_alphanumeric() || c == '_')).filter(|w| !w.is_empty() && *w != "collection").map(|w| w.to_string()).collect();
    results.iter().find(|r| {
        let got = field(r);
        words.iter().all(|w| got.contains(w.as_str()))
    })
}

fn part_ok(p: &Value, f: &Extra) -> bool {
    let date: String = gs(p, "release_date").chars().take(10).collect();
    let y4: String = date.chars().take(4).collect();
    let y: Option<i64> = if !y4.is_empty() && y4.chars().all(|c| c.is_ascii_digit()) { y4.parse().ok() } else { None };
    if let Some(lo) = f.year_from {
        if y.map(|y| y < lo).unwrap_or(true) {
            return false;
        }
    }
    if let Some(hi) = f.year_to {
        if y.map(|y| y > hi).unwrap_or(true) {
            return false;
        }
    }
    if !f.langs.is_empty() && !f.langs.iter().any(|l| l == gs(p, "original_language")) {
        return false;
    }
    if let Some(s) = f.score {
        if gf(p, "vote_average") < s {
            return false;
        }
    }
    true
}

impl Catalog {
    /// Keyword ids for one sub-genre (cached in memory for 30 days; TMDB answers are cached on disk too).
    fn resolve_subgenre(&self, key: &str, fetch: bool) -> Vec<i64> {
        let key = match subgenre_key(key) {
            Some(k) => k,
            None => return vec![],
        };
        {
            let c = self.kw_cache.lock().unwrap_or_else(|e| e.into_inner());
            if let Some((ids, at)) = c.get(key) {
                if (!fetch) || (now() - at < 30.0 * 86400.0 && !ids.is_empty()) {
                    return ids.clone();
                }
            } else if !fetch {
                return vec![];
            }
        }
        let terms = SUBGENRES.iter().find(|s| s.0 == key).map(|s| s.2).unwrap_or(&[]);
        let mut ids: Vec<i64> = vec![];
        for term in terms {
            let res = self.tc("/search/keyword", &json!({ "query": term }), 30.0 * 86400.0).unwrap_or(Value::Null);
            for r in garr(&res, "results") {
                let name = r.get("name").map(|n| n.as_str().map(|s| s.to_string()).unwrap_or_else(|| n.to_string())).unwrap_or_default();
                if name.trim().to_lowercase() == *term {
                    if let Some(id) = gi(r, "id").filter(|i| *i != 0) {
                        if !ids.contains(&id) {
                            ids.push(id);
                        }
                    }
                }
            }
        }
        self.kw_cache.lock().unwrap_or_else(|e| e.into_inner()).insert(key.to_string(), (ids.clone(), now()));
        ids
    }

    /// [{key, name, ids}] for the filter UI
    pub fn subgenre_options(&self) -> Vec<Value> {
        let fetch = self.has_key();
        SUBGENRES.iter().map(|s| json!({"key": s.0, "name": s.1, "ids": self.resolve_subgenre(s.0, fetch)})).collect()
    }

    /// (params, extra genre ids, impossible)
    fn subgenre_params(&self, include: &[String], exclude: &[String], k: &str) -> (Map<String, Value>, Vec<i64>, bool) {
        let mut params = Map::new();
        let mut extra: Vec<i64> = vec![];
        let mut inc_ids: Vec<Vec<i64>> = vec![];
        for key in include {
            let ids = self.resolve_subgenre(key, true);
            if !ids.is_empty() {
                inc_ids.push(ids);
                continue;
            }
            let fb = match subgenre_key(key).and_then(|k2| SUBGENRES.iter().find(|s| s.0 == k2)).filter(|s| s.3) {
                Some(fb) => fb,
                None => continue, // unresolved and no fallback: ignore rather than return nothing
            };
            let mine: &[i64] = if k == "movie" { fb.4 } else { fb.5 };
            if mine.is_empty() {
                return (Map::new(), vec![], true); // e.g. Musical for TV: nothing can match
            }
            for g in mine {
                if !extra.contains(g) {
                    extra.push(*g);
                }
            }
        }
        if inc_ids.len() == 1 {
            params.insert("with_keywords".into(), json!(join_ids(&inc_ids[0], "|")));
        } else if !inc_ids.is_empty() {
            params.insert("with_keywords".into(), json!(inc_ids.iter().map(|i| i[0].to_string()).collect::<Vec<_>>().join(",")));
        }
        let mut exc_ids: Vec<i64> = vec![];
        for key in exclude {
            for i in self.resolve_subgenre(key, true) {
                if !exc_ids.contains(&i) {
                    exc_ids.push(i);
                }
            }
        }
        if !exc_ids.is_empty() {
            params.insert("without_keywords".into(), json!(join_ids(&exc_ids, ",")));
        }
        (params, extra, false)
    }

    pub fn resolve_franchise(&self, key: &str) -> CRes<Franchise> {
        if let Some(f) = self.franchise_ids.lock().unwrap_or_else(|e| e.into_inner()).get(key) {
            return Ok(f.clone());
        }
        // a franchise picked from search: "collection:2150", "company:521", "keyword:9715"
        if let Some((kind, num)) = key.split_once(':') {
            if matches!(kind, "company" | "collection" | "keyword") && !num.is_empty() && num.len() <= 9 && num.bytes().all(|b| b.is_ascii_digit()) {
                let id: i64 = num.parse().unwrap_or(0);
                let mut f = Franchise::default();
                match kind {
                    "company" => f.companies.push(id),
                    "collection" => f.collections.push(id),
                    _ => f.keywords.push(id),
                }
                return Ok(f);
            }
        }
        let spec = match FRANCHISES.iter().find(|f| f.0 == key) {
            Some(s) => s,
            None => return Err(CErr::Msg("Unknown franchise".into())),
        };
        let month = 30.0 * 86400.0;
        let mut out = Franchise::default();
        for (names, path, into) in [(spec.2, "/search/company", 0), (spec.3, "/search/collection", 1), (spec.4, "/search/keyword", 2)] {
            for name in names {
                let d = self.tc(path, &json!({ "query": name }), month)?;
                if let Some(id) = best_named(garr(&d, "results"), name).and_then(|r| gi(r, "id")) {
                    match into {
                        0 => out.companies.push(id),
                        1 => out.collections.push(id),
                        _ => out.keywords.push(id),
                    }
                }
            }
        }
        self.franchise_ids.lock().unwrap_or_else(|e| e.into_inner()).insert(key.to_string(), out.clone());
        Ok(out)
    }

    /// Live franchise search: TMDB collections, companies and keywords matching what was typed.
    pub fn franchise_search(&self, q: &str) -> Value {
        let q: String = q.trim().chars().take(60).collect();
        if q.chars().count() < 2 {
            return json!({"results": []});
        }
        let want = q.to_lowercase();
        let name_of = |r: &Value| -> String { r.get("name").map(|n| n.as_str().map(|s| s.to_string()).unwrap_or_else(|| n.to_string())).unwrap_or_default().to_lowercase() };
        let mut out: Vec<Value> = vec![];
        let paths = ["/search/collection", "/search/company", "/search/keyword"];
        let found: Vec<Vec<Value>> = std::thread::scope(|s| {
            let hs: Vec<_> = paths
                .iter()
                .map(|path| {
                    let q = &q;
                    s.spawn(move || self.tc(path, &json!({ "query": q }), 7.0 * 86400.0).map(|d| garr(&d, "results").to_vec()).unwrap_or_default())
                })
                .collect();
            hs.into_iter().map(|h| h.join().unwrap_or_default()).collect()
        });
        for (i, (kind, limit, label)) in [("collection", 6usize, "Film series"), ("company", 5, "Studio"), ("keyword", 3, "Topic")].iter().enumerate() {
            let mut rows: Vec<&Value> = found[i].iter().collect();
            rows.sort_by_key(|r| {
                let n = name_of(r);
                let a = if n == want || n == format!("{} collection", want) {
                    0
                } else if n.starts_with(&want) {
                    1
                } else if n.contains(&want) {
                    2
                } else {
                    3
                };
                let b = if truthy(r.get("logo_path")) || truthy(r.get("poster_path")) || truthy(r.get("backdrop_path")) { 0 } else { 1 };
                (a, b, n.chars().count())
            });
            if *kind == "keyword" {
                rows.retain(|r| name_of(r).contains(&want));
            }
            for r in rows.into_iter().take(*limit) {
                let pic = if truthy(r.get("logo_path")) { r.get("logo_path") } else { r.get("poster_path") };
                let name = if truthy(r.get("name")) { r["name"].clone() } else { json!("?") };
                out.push(json!({"key": format!("{}:{}", kind, gi(r, "id").unwrap_or(0)), "name": name, "kind": label,
                                "img": if truthy(pic) { self.img(pic, "w92") } else { Value::Null }}));
            }
        }
        json!({ "results": out })
    }

    fn collection_parts(&self, fr: &Franchise, include: &[String], exclude: &[String], sort: &str) -> Vec<Value> {
        let mut parts: Vec<Value> = vec![];
        for cid in &fr.collections {
            if let Ok(c) = self.tc(&format!("/collection/{}", cid), &Value::Null, 7.0 * 86400.0) {
                parts.extend(garr(&c, "parts").iter().cloned());
            }
        }
        let inc = match genre_ids_for(include, "movie") {
            Some((i, _)) => i,
            None => return vec![],
        };
        let exc = exclude_ids_for(exclude, "movie");
        let mut out: Vec<Value> = parts
            .into_iter()
            .filter(|p| {
                let g: Vec<i64> = garr(p, "genre_ids").iter().filter_map(|x| x.as_i64()).collect();
                inc.iter().all(|i| g.contains(i)) && !exc.iter().any(|e| g.contains(e))
            })
            .collect();
        let fcmp = |a: f64, b: f64| a.partial_cmp(&b).unwrap_or(std::cmp::Ordering::Equal);
        match sort {
            "rated" => out.sort_by(|a, b| fcmp(-gf(a, "vote_average"), -gf(b, "vote_average"))),
            "new" => out.sort_by(|a, b| gs(b, "release_date").cmp(gs(a, "release_date"))),
            "az" => out.sort_by(|a, b| gs(a, "title").cmp(gs(b, "title"))),
            _ => out.sort_by(|a, b| fcmp(-gf(a, "popularity"), -gf(b, "popularity"))),
        }
        out
    }

    /// Films and/or shows matching ALL included genres, NONE of the excluded ones, optionally one franchise, plus
    /// the extra filters. Released titles only unless the status filter says otherwise.
    #[allow(clippy::too_many_arguments)]
    pub fn catalog_filter(self: &Arc<Self>, kind: &str, include: &[String], exclude: &[String], sort: &str, page: &str, franchise: &str, f: &Extra) -> CRes<Value> {
        let kinds: Vec<&str> = if kind == "all" { vec!["movie", "tv"] } else { vec![if kind == "show" { "tv" } else { "movie" }] };
        let include: Vec<String> = include.iter().filter(|g| unified(g).is_some()).cloned().collect();
        let exclude: Vec<String> = exclude.iter().filter(|g| unified(g).is_some() && !include.contains(g)).cloned().collect();
        let page: i64 = if page.is_empty() { 1 } else { page.trim().parse::<i64>().map_err(|_| CErr::Msg(format!("invalid literal for int() with base 10: '{}'", page)))? };
        let page = std::cmp::max(1, std::cmp::min(if page == 0 { 1 } else { page }, 500));
        let fr = if franchise.is_empty() { None } else { Some(self.resolve_franchise(franchise)?) };
        self.genre_map()?;
        let today = today_str();
        let (rel, upc, ong, end) = (has(&f.status, "released"), has(&f.status, "upcoming"), has(&f.status, "ongoing"), has(&f.status, "ended"));
        let series_only = (ong || end) && !(rel || upc);
        let mut jobs: Vec<(&str, Value)> = vec![];
        for k in &kinds {
            let k = *k;
            if k == "movie" && series_only {
                continue; // e.g. "Ongoing" picked on films: series-only status -> no films
            }
            let (inc, lang) = match genre_ids_for(&include, k) {
                Some(x) => x,
                None => continue,
            };
            if let Some(fr) = &fr {
                if fr.companies.is_empty() && fr.keywords.is_empty() {
                    continue; // collection-only franchise: handled below (films)
                }
            }
            let (sub_p, sub_genres, impossible) = self.subgenre_params(&f.subgenres, &f.sub_exclude, k);
            if impossible {
                continue;
            }
            let rng = runtime_range(&f.runtime, k);
            if !f.runtime.is_empty() && rng.is_none() {
                continue; // only buckets for the other kind were picked
            }
            let mut langs = f.langs.clone();
            if let Some(l) = lang {
                // the Anime genre pins the language: keep it only if the language filter allows it
                if !langs.is_empty() && !langs.iter().any(|x| x == l) {
                    continue;
                }
                langs = vec![l.to_string()];
            }
            let mut params = Map::new();
            params.insert("page".into(), json!(page));
            params.insert("include_adult".into(), json!("false"));
            params.extend(sort_params(sort, k));
            merge_params(&mut params, year_params(f.year_from, f.year_to, k, &today, rel, upc));
            if k == "tv" && (ong || end) {
                let ids: Vec<&str> = [("ongoing", "0|1|2|5", ong), ("ended", "3|4", end)].iter().filter(|x| x.2).map(|x| x.1).collect();
                params.insert("with_status".into(), json!(ids.join("|")));
            }
            let mut ids = inc.clone();
            for g in &sub_genres {
                if !ids.contains(g) {
                    ids.push(*g);
                }
            }
            if !ids.is_empty() {
                params.insert("with_genres".into(), json!(join_ids(&ids, ",")));
            }
            let exc = exclude_ids_for(&exclude, k);
            if !exc.is_empty() {
                params.insert("without_genres".into(), json!(join_ids(&exc, ",")));
            }
            if !langs.is_empty() {
                params.insert("with_original_language".into(), json!(langs.join("|")));
            }
            if !f.countries.is_empty() {
                params.insert("with_origin_country".into(), json!(f.countries.join("|")));
            }
            if exclude.iter().any(|g| g == "Anime") && !params.contains_key("with_original_language") && !params.contains_key("without_original_language") {
                params.insert("without_original_language".into(), json!("ja"));
            }
            if let Some((lo, hi)) = rng {
                let mut rp = Map::new();
                if let Some(l) = lo {
                    rp.insert("with_runtime.gte".into(), json!(l));
                }
                if let Some(h) = hi {
                    rp.insert("with_runtime.lte".into(), json!(h));
                }
                merge_params(&mut params, rp);
            }
            if let Some(s) = f.score {
                merge_params(&mut params, obj(json!({"vote_average.gte": s, "vote_count.gte": if k == "movie" { 200 } else { 100 }})));
            }
            if k == "movie" && !f.certs.is_empty() {
                let mut vals: Vec<&str> = vec![];
                for c in &f.certs {
                    let opts: &[&str] = match c.as_str() {
                        "U" => &["U"],
                        "PG" => &["PG"],
                        "12" => &["12A", "12"],
                        "15" => &["15"],
                        _ => &["18", "R18"],
                    };
                    for o in opts {
                        if !vals.contains(o) {
                            vals.push(*o);
                        }
                    }
                }
                params.insert("certification_country".into(), json!("GB"));
                params.insert("certification".into(), json!(vals.join("|")));
            }
            params.extend(sub_p);
            if let Some(fr) = &fr {
                params.remove("vote_count.gte");
                if !fr.companies.is_empty() {
                    params.insert("with_companies".into(), json!(join_ids(&fr.companies, "|")));
                }
                if !fr.keywords.is_empty() {
                    let kws = join_ids(&fr.keywords, "|");
                    let old = params.get("with_keywords").and_then(|x| x.as_str()).unwrap_or("").to_string();
                    params.insert("with_keywords".into(), json!(if old.is_empty() { kws } else { format!("{},{}", kws, old) }));
                }
            }
            jobs.push((k, Value::Object(params)));
        }
        let want: Option<bool> = if rel && upc {
            None
        } else if upc && !rel {
            Some(false)
        } else {
            Some(true)
        };
        let results: Vec<CRes<(Vec<Value>, i64)>> = std::thread::scope(|s| {
            let hs: Vec<_> = jobs
                .iter()
                .map(|(k, params)| {
                    s.spawn(move || -> CRes<(Vec<Value>, i64)> {
                        let d = self.tc12(&format!("/discover/{}", k), params)?;
                        Ok((self.norm_list(d.get("results"), Some(*k), 20, want), std::cmp::min(gi(&d, "total_pages").filter(|x| *x != 0).unwrap_or(1), 500)))
                    })
                })
                .collect();
            hs.into_iter().map(|h| h.join().unwrap_or(Err(CErr::Offline))).collect()
        });
        let mut lists: Vec<Vec<Value>> = vec![];
        let mut total: i64 = 0;
        for r in results {
            let (l, t) = r?;
            total = total.max(t);
            lists.push(l);
        }
        if let Some(fr) = &fr {
            if !fr.collections.is_empty() && kinds.contains(&"movie") {
                let parts: Vec<Value> = self.collection_parts(fr, &include, &exclude, sort).into_iter().filter(|p| part_ok(p, f)).collect();
                let per = 20usize;
                let start = ((page - 1) as usize).saturating_mul(per).min(parts.len());
                let stop = (start + per).min(parts.len());
                let chunk = self.norm_list(Some(&json!(parts[start..stop].to_vec())), Some("movie"), per, Some(true));
                total = total.max(((parts.len() + per - 1) / per) as i64);
                lists.insert(0, chunk);
            }
        }
        let longest = lists.iter().map(|l| l.len()).max().unwrap_or(0);
        let mut seen: HashSet<String> = HashSet::new();
        let mut out: Vec<Value> = vec![];
        let mut cert_pending = 0;
        let coll = fr.as_ref().map(|f| !f.collections.is_empty()).unwrap_or(false);
        for i in 0..longest {
            for lst in &lists {
                let x = match lst.get(i) {
                    Some(x) => x,
                    None => continue,
                };
                if !seen.insert(gs(x, "id").to_string()) {
                    continue;
                }
                if !f.certs.is_empty() && (gs(x, "type") == "show" || coll) {
                    // TV can't be discovered by certificate
                    match cert_matches(x.get("ageRating"), &f.certs) {
                        None => {
                            cert_pending += 1;
                            continue;
                        }
                        Some(false) => continue,
                        Some(true) => {}
                    }
                }
                out.push(x.clone());
            }
        }
        let mut resp = json!({"results": out, "page": page, "total_pages": total});
        if !f.certs.is_empty() {
            resp["certPending"] = json!(cert_pending); // shows whose rating isn't cached yet: ask again later
        }
        Ok(resp)
    }

    /// Which of the given library titles ('movie:123' / 'show:45') belong to a franchise.
    pub fn franchise_match(&self, key: &str, ids: &[String]) -> CRes<Vec<String>> {
        let fr = self.resolve_franchise(key)?;
        let mut coll: HashSet<i64> = HashSet::new();
        for cid in &fr.collections {
            if let Ok(c) = self.tc(&format!("/collection/{}", cid), &Value::Null, 7.0 * 86400.0) {
                coll.extend(garr(&c, "parts").iter().filter_map(|p| gi(p, "id")));
            }
        }
        let mut out: Vec<String> = vec![];
        for item in ids {
            let parts: Vec<&str> = item.split(':').collect();
            if parts.len() != 2 {
                continue;
            }
            let tid: i64 = match parts[1].trim().parse() {
                Ok(t) => t,
                Err(_) => continue,
            };
            let k = if parts[0] == "show" { "tv" } else { "movie" };
            if k == "movie" && coll.contains(&tid) {
                out.push(item.clone());
                continue;
            }
            if fr.companies.is_empty() && fr.keywords.is_empty() {
                continue;
            }
            let d = match self.tc(&format!("/{}/{}", k, tid), &json!({"append_to_response": "keywords"}), 7.0 * 86400.0) {
                Ok(d) => d,
                Err(_) => continue,
            };
            let comp: Vec<i64> = garr(&d, "production_companies").iter().filter_map(|c| gi(c, "id")).collect();
            let kw = d.get("keywords").cloned().unwrap_or(Value::Null);
            let kws: Vec<i64> = garr(&kw, "keywords").iter().chain(garr(&kw, "results").iter()).filter_map(|x| gi(x, "id")).collect();
            if comp.iter().any(|c| fr.companies.contains(c)) || kws.iter().any(|x| fr.keywords.contains(x)) {
                out.push(item.clone());
            }
        }
        Ok(out)
    }

    /// /api/genres: the option lists of the filter bar
    pub fn genre_options(&self) -> Value {
        let year: i64 = today_str().chars().take(4).collect::<String>().parse().unwrap_or(2026);
        let decades: Vec<String> = (0..).map(|i| 1950 + i * 10).take_while(|d| *d <= year / 10 * 10).map(|d| format!("{}s", d)).collect();
        json!({
            "genres": UNIFIED_GENRES.iter().map(|g| g.0).collect::<Vec<_>>(),
            "subgenres": self.subgenre_options(),
            "certs": CERTS,
            "runtime": {"movie": [{"key": "lt90", "name": "Under 90 min"}, {"key": "90-120", "name": "90–120 min"}, {"key": "120-150", "name": "2–2½ hours"}, {"key": "gt150", "name": "Over 2½ hours"}],
                        "tv": [{"key": "lt30", "name": "Under 30 min episodes"}, {"key": "30-60", "name": "30–60 min episodes"}, {"key": "gt60", "name": "Over an hour per episode"}]},
            "decades": decades,
            "languages": LANGUAGES.iter().map(|(c, n)| json!({"code": c, "name": n})).collect::<Vec<_>>(),
            "countries": COUNTRIES.iter().map(|(c, n)| json!({"code": c, "name": n})).collect::<Vec<_>>(),
            "scores": [6, 7, 8],
            "statuses": [{"key": "released", "name": "Released"}, {"key": "upcoming", "name": "Coming soon"}, {"key": "ongoing", "name": "Ongoing series"}, {"key": "ended", "name": "Ended series"}],
        })
    }

    pub fn franchise_list(&self) -> Value {
        json!({"franchises": FRANCHISES.iter().map(|f| json!({"key": f.0, "name": f.1})).collect::<Vec<_>>()})
    }
}

impl Catalog {
    /// Library titles matching the same filters as the catalogue filter: {"ids": [...], "pending": n}. Local fields
    /// first, then cached TMDB details; titles whose data isn't known yet are left out and counted in pending.
    pub fn library_filter(self: &Arc<Self>, qs: &HashMap<String, String>, library: &Value) -> Value {
        let split = |k: &str| -> Vec<String> { qs.get(k).map(|v| v.split(',').filter(|g| !g.is_empty()).map(|g| g.to_string()).collect()).unwrap_or_default() };
        let include: Vec<String> = split("genres").into_iter().filter(|g| unified(g).is_some()).collect();
        let exclude: Vec<String> = split("exclude").into_iter().filter(|g| unified(g).is_some() && !include.contains(g)).collect();
        let kind = qs.get("type").map(|s| s.as_str()).unwrap_or("all");
        let f = parse_extra(qs);
        let gm = self.genre_map().unwrap_or_default();
        let titles: Vec<&Value> = garr(library, "titles").iter().filter(|t| kind == "all" || (kind == "show") == (gs(t, "type") == "show")).collect();
        let (rel, upc) = (has(&f.status, "released"), has(&f.status, "upcoming"));
        let series = has(&f.status, "ongoing") || has(&f.status, "ended");
        let need_tmdb = !f.subgenres.is_empty() || !f.sub_exclude.is_empty() || !f.langs.is_empty() || !f.countries.is_empty() || f.score.map(|s| s != 0.0).unwrap_or(false) || series;
        let mut details: HashMap<&str, Value> = HashMap::new();
        let mut sub_ids: HashMap<&str, HashSet<i64>> = HashMap::new();
        if need_tmdb {
            let linked: Vec<&Value> = titles.iter().filter(|t| truthy(t.get("tmdbId"))).copied().collect();
            let got: Vec<Option<Value>> = super::par_map(&linked, 6, &|t: &&Value| -> Option<Value> {
                let id = match t.get("tmdbId") {
                    Some(Value::String(s)) => s.trim().parse::<i64>().ok()?,
                    Some(v) => v.as_i64().or_else(|| v.as_f64().map(|x| x as i64))?,
                    None => return None,
                };
                self.tc(&format!("/{}/{}", if gs(t, "type") == "show" { "tv" } else { "movie" }, id), &json!({"append_to_response": "keywords"}), 7.0 * 86400.0).ok().filter(|d| truthy(Some(d)))
            });
            for (t, d) in linked.iter().copied().zip(got) {
                if let Some(d) = d {
                    details.insert(gs(t, "id"), d);
                }
            }
            for key in f.subgenres.iter().chain(f.sub_exclude.iter()) {
                sub_ids.insert(key.as_str(), self.resolve_subgenre(key, true).into_iter().collect());
            }
        }
        let names_of = |g: &str, k: &str| -> Vec<String> {
            let spec = unified(g);
            let ids: &[i64] = match spec {
                Some(s) => {
                    if k == "movie" {
                        s.1
                    } else {
                        s.2
                    }
                }
                None => &[],
            };
            ids.iter().filter_map(|i| gm.get(i).cloned()).collect()
        };
        let mut out: Vec<Value> = vec![];
        let mut pending = 0;
        for t in titles.iter() {
            let k = if gs(t, "type") == "movie" { "movie" } else { "tv" };
            let names: HashSet<&str> = garr(t, "genres").iter().filter_map(|g| g.as_str()).collect();
            let mut ok = true;
            for g in include.iter() {
                if !names_of(g, k).iter().any(|n| names.contains(n.as_str())) && !names.contains(g.as_str()) {
                    ok = false;
                }
            }
            for g in exclude.iter() {
                if names_of(g, k).iter().any(|n| names.contains(n.as_str())) {
                    ok = false;
                }
            }
            if !f.status.is_empty() {
                if k == "movie" && series && !(rel || upc) {
                    continue; // series-only status: no films
                }
                if upc && !rel {
                    continue; // library titles are files you have: they're out
                }
            }
            let y = gi(t, "year").filter(|y| *y != 0);
            if let Some(lo) = f.year_from {
                if y.map(|y| y < lo).unwrap_or(true) {
                    ok = false;
                }
            }
            if let Some(hi) = f.year_to {
                if y.map(|y| y > hi).unwrap_or(true) {
                    ok = false;
                }
            }
            if !ok {
                continue;
            }
            let mut unknown = false;
            let meta = if !f.certs.is_empty() || !f.runtime.is_empty() { crate::libmeta::library_meta(self, t) } else { Map::new() };
            if !f.certs.is_empty() {
                match cert_matches(meta.get("ageRating"), &f.certs) {
                    None => unknown = true,
                    Some(false) => ok = false,
                    Some(true) => {}
                }
            }
            if !f.runtime.is_empty() {
                match runtime_range(&f.runtime, k) {
                    None => ok = false,
                    Some((lo, hi)) => {
                        let mins: Option<f64> = if k == "movie" {
                            meta.get("runtime").and_then(|m| m.as_f64())
                        } else {
                            details.get(gs(t, "id")).and_then(|d| garr(d, "episode_run_time").first().and_then(|m| m.as_f64()))
                        };
                        match mins.filter(|m| *m != 0.0) {
                            None => unknown = true,
                            Some(m) => {
                                if lo.map(|lo| m < lo as f64).unwrap_or(false) || hi.map(|hi| m > hi as f64).unwrap_or(false) {
                                    ok = false;
                                }
                            }
                        }
                    }
                }
            }
            if need_tmdb {
                match details.get(gs(t, "id")) {
                    None => unknown = true,
                    Some(d) => {
                        if !f.langs.is_empty() && !f.langs.iter().any(|l| l == gs(d, "original_language")) {
                            ok = false;
                        }
                        if !f.countries.is_empty() {
                            let mut oc: HashSet<&str> = garr(d, "origin_country").iter().filter_map(|c| c.as_str()).collect();
                            oc.extend(garr(d, "production_countries").iter().map(|c| gs(c, "iso_3166_1")));
                            if !f.countries.iter().any(|c| oc.contains(c.as_str())) {
                                ok = false;
                            }
                        }
                        if let Some(score) = f.score {
                            if score != 0.0 && gf(d, "vote_average") < score {
                                ok = false;
                            }
                        }
                        if series && k == "tv" {
                            let n = crate::util::py_str(d.get("status")).trim().to_lowercase();
                            if n.is_empty() {
                                unknown = true;
                            } else {
                                let ongoing = matches!(n.as_str(), "returning series" | "planned" | "in production" | "pilot");
                                let ended = matches!(n.as_str(), "ended" | "canceled" | "cancelled");
                                if !((has(&f.status, "ongoing") && ongoing) || (has(&f.status, "ended") && ended)) {
                                    ok = false;
                                }
                            }
                        }
                        let kwl = d.get("keywords").cloned().unwrap_or(Value::Null);
                        let kws: HashSet<i64> = garr(&kwl, "keywords").iter().chain(garr(&kwl, "results").iter()).filter_map(|x| gi(x, "id")).collect();
                        for key in f.subgenres.iter() {
                            if let Some(ids) = sub_ids.get(key.as_str()) {
                                if !ids.is_empty() && !ids.iter().any(|i| kws.contains(i)) {
                                    ok = false;
                                }
                            }
                        }
                        for key in f.sub_exclude.iter() {
                            if sub_ids.get(key.as_str()).map(|ids| ids.iter().any(|i| kws.contains(i))).unwrap_or(false) {
                                ok = false;
                            }
                        }
                    }
                }
            }
            if !ok {
                continue;
            }
            if unknown {
                pending += 1;
                continue;
            }
            out.push(t.get("id").cloned().unwrap_or(Value::Null));
        }
        json!({"ids": out, "pending": pending})
    }
}


#[cfg(test)]
mod tests {
    use super::*;

    fn qs(pairs: &[(&str, &str)]) -> HashMap<String, String> {
        pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect()
    }

    #[test]
    fn parses_like_filters_py() {
        let f = parse_extra(&qs(&[("decade", "1990s, 2000"), ("from", "1995"), ("cert", "12a|18,x"), ("lang", "EN,xx1,ja"), ("country", "gb"), ("score", "7"), ("sub", "Heist,spy,nope"), ("status", "Ended,released,zz")]));
        assert_eq!((f.year_from, f.year_to), (Some(1995), Some(2009)));
        assert_eq!(f.certs, vec!["12", "18"]);
        assert_eq!(f.langs, vec!["en", "ja"]);
        assert_eq!(f.countries, vec!["GB"]);
        assert_eq!(f.score, Some(7.0));
        assert_eq!(f.subgenres, vec!["heist", "spy"]);
        assert_eq!(f.status, vec!["ended", "released"]);
        assert_eq!(parse_extra(&qs(&[("score", "11"), ("from", "2001"), ("to", "1999")])).score, None);
        assert_eq!(parse_years(&qs(&[("from", "2001"), ("to", "1999")])), (Some(1999), Some(2001)));
    }

    #[test]
    fn ranges_and_merging() {
        assert_eq!(runtime_range("lt90,90-120", "movie"), Some((None, Some(120))));
        assert_eq!(runtime_range("lt90", "tv"), None);
        assert_eq!(runtime_range("30-60,gt60", "tv"), Some((Some(30), None)));
        let mut base = obj(json!({"vote_count.gte": 30, "primary_release_date.lte": "2020-01-01", "with_genres": "28"}));
        merge_params(&mut base, obj(json!({"vote_count.gte": 200, "primary_release_date.lte": "2019-12-31", "with_genres": "28,12", "x": 1})));
        assert_eq!(Value::Object(base), json!({"vote_count.gte": 200, "primary_release_date.lte": "2019-12-31", "with_genres": "28,12", "x": 1}));
        assert_eq!(cert_matches(Some(&json!({"cert": "12A"})), &["12".to_string()]), Some(true));
        assert_eq!(cert_matches(None, &["12".to_string()]), None);
        assert_eq!(genre_ids_for(&["Horror".to_string()], "tv"), None);
        assert_eq!(genre_ids_for(&["Anime".to_string(), "Action".to_string()], "tv"), Some((vec![16, 10759], Some("ja"))));
    }
}
