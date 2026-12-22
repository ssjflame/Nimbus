//! Ratings-driven taste profile + recommendations (per profile), ported from server/recs.py.
//!
//! Signals (strongest first): 1-10 ratings (<=4 are negative), titles in the library, list membership, finished
//! watches. Each seed title is described by TMDB metadata and folded into a weighted feature vector. Candidates come
//! from TMDB recommendations/similar of the strongest seeds, discover queries for the top keywords / people, the
//! requested row's own source, and an acclaimed "wild card" pool. Storage: data/recs/<profile id>.json, the same
//! file the Python server keeps.
use super::{first_chars, garr, gf, gi, gs, par_map, with_param, CErr, Catalog};
use crate::util::{hex, now, py_str, read_json, truthy, write_json};
use indexmap::IndexMap;
use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};
use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::sync::{Arc, Mutex, OnceLock};

/// (family, name, TMDB id or 0): ("genre", "Drama", 0), ("keyword", "heist", 10051), ("decade", "1990", 0)
type Feat = (&'static str, String, i64);

#[derive(Clone)]
#[allow(dead_code)]
struct Seed {
    tid: String,
    kind: &'static str,
    id: i64,
    w: f64,
    label: String,
}

struct Profile {
    version: String,
    at: f64,
    vec: IndexMap<Feat, f64>,
    seeds: Vec<Seed>,
    titles: HashMap<String, String>,
    /// "movie:1" / "tv:2" of the library's titles
    lib: HashSet<String>,
}

#[derive(Default)]
struct Mem {
    profiles: HashMap<String, Arc<Profile>>,
    /// profile -> title id -> [(row, when)]: a pick appears in at most two other rows
    served: HashMap<String, HashMap<String, Vec<(String, f64)>>>,
}

static MEM: OnceLock<Mutex<Mem>> = OnceLock::new();
static FILE_LOCK: Mutex<()> = Mutex::new(());

fn mem() -> std::sync::MutexGuard<'static, Mem> {
    MEM.get_or_init(|| Mutex::new(Mem::default())).lock().unwrap_or_else(|e| e.into_inner())
}

pub enum RErr {
    /// answered as a 400
    Bad(String),
    C(CErr),
}
impl From<CErr> for RErr {
    fn from(e: CErr) -> RErr {
        RErr::C(e)
    }
}

const CERT_ORDER: [&str; 7] = ["U", "PG", "12", "12A", "15", "18", "R18"];
/// share of a row's picks that change per refresh
const ROTATE: f64 = 0.25;
const CACHE_TTL: f64 = 24.0 * 3600.0;

fn lang_name(code: &str) -> &str {
    match code {
        "en" => "English",
        "ja" => "Japanese",
        "ko" => "Korean",
        "fr" => "French",
        "es" => "Spanish",
        "de" => "German",
        "it" => "Italian",
        "zh" => "Chinese",
        "cn" => "Cantonese",
        "hi" => "Hindi",
        "sv" => "Swedish",
        "da" => "Danish",
        "no" => "Norwegian",
        "pt" => "Portuguese",
        "ru" => "Russian",
        "tr" => "Turkish",
        "th" => "Thai",
        "pl" => "Polish",
        "nl" => "Dutch",
        "fi" => "Finnish",
        "ta" => "Tamil",
        "te" => "Telugu",
        "id" => "Indonesian",
        "ar" => "Arabic",
        other => other,
    }
}

fn lang_adj(code: &str) -> &'static str {
    match code {
        "ja" => "Japanese",
        "ko" => "Korean",
        "fr" => "French",
        "es" => "Spanish",
        "de" => "German",
        "it" => "Italian",
        "zh" => "Chinese",
        "hi" => "Indian",
        "sv" => "Swedish",
        "da" => "Danish",
        "pt" => "Portuguese",
        "tr" => "Turkish",
        "th" => "Thai",
        "pl" => "Polish",
        "no" => "Norwegian",
        _ => "",
    }
}

fn defaults() -> Map<String, Value> {
    let mut m = Map::new();
    m.insert("wildcardShare".into(), json!(0.15));
    m.insert("ownTitlesPerRow".into(), json!("all"));
    m.insert("ownRowsPerTitle".into(), json!(2));
    m.insert("freshness".into(), json!(0.3));
    m.insert("excludeGenres".into(), json!([]));
    m.insert("includeAnime".into(), json!(true));
    m.insert("maturityMax".into(), Value::Null);
    m.insert("listPrioWeight".into(), json!(0.85));
    m.insert("listOtherWeight".into(), json!(0.15));
    m
}

// ---------------------------------------------------------------- small Python look-alikes
/// str.title()
fn py_title(s: &str) -> String {
    let mut out = String::new();
    let mut prev = false;
    for ch in s.chars() {
        if ch.is_alphabetic() {
            if prev {
                out.extend(ch.to_lowercase());
            } else {
                out.extend(ch.to_uppercase());
            }
            prev = true;
        } else {
            out.push(ch);
            prev = false;
        }
    }
    out
}

/// round(x) (halves go to the even neighbour)
fn round_half_even(x: f64) -> i64 {
    let f = x.floor();
    let d = x - f;
    let up = if d > 0.5 {
        true
    } else if d < 0.5 {
        false
    } else {
        (f as i64) % 2 != 0
    };
    f as i64 + if up { 1 } else { 0 }
}

/// round(x, n)
fn round_n(x: f64, n: usize) -> f64 {
    format!("{:.*}", n, x).parse::<f64>().unwrap_or(x)
}

fn py_float(v: Option<&Value>) -> Result<f64, String> {
    match v {
        Some(Value::Number(n)) => Ok(n.as_f64().unwrap_or(0.0)),
        Some(Value::Bool(b)) => Ok(if *b { 1.0 } else { 0.0 }),
        Some(Value::String(s)) => s.trim().parse::<f64>().map_err(|_| format!("could not convert string to float: '{}'", s)),
        _ => Err("Expected a number".into()),
    }
}

fn py_int(v: Option<&Value>) -> Result<i64, String> {
    match v {
        Some(Value::Number(n)) => Ok(n.as_i64().unwrap_or_else(|| n.as_f64().unwrap_or(0.0) as i64)),
        Some(Value::Bool(b)) => Ok(if *b { 1 } else { 0 }),
        Some(Value::String(s)) => s.trim().parse::<i64>().map_err(|_| format!("invalid literal for int() with base 10: '{}'", s)),
        _ => Err("Expected a whole number".into()),
    }
}

/// json.dumps(value) (", " and ": " separators, ASCII only), optionally with sorted keys
fn py_dumps(v: &Value, sort: bool, out: &mut String) {
    match v {
        Value::Array(a) => {
            out.push('[');
            for (i, x) in a.iter().enumerate() {
                if i > 0 {
                    out.push_str(", ");
                }
                py_dumps(x, sort, out);
            }
            out.push(']');
        }
        Value::Object(o) => {
            let mut keys: Vec<&String> = o.keys().collect();
            if sort {
                keys.sort();
            }
            out.push('{');
            for (i, k) in keys.iter().enumerate() {
                if i > 0 {
                    out.push_str(", ");
                }
                py_dumps(&Value::String((*k).clone()), sort, out);
                out.push_str(": ");
                py_dumps(&o[*k], sort, out);
            }
            out.push('}');
        }
        Value::String(_) => {
            for ch in v.to_string().chars() {
                if ch.is_ascii() {
                    out.push(ch);
                } else {
                    let mut buf = [0u16; 2];
                    for u in ch.encode_utf16(&mut buf) {
                        out.push_str(&format!("\\u{:04x}", u));
                    }
                }
            }
        }
        other => out.push_str(&other.to_string()),
    }
}

fn four_digits(date: &str) -> bool {
    let y = first_chars(date, 4);
    !y.is_empty() && y.chars().all(|c| c.is_ascii_digit())
}

fn decade_of(date: &str) -> String {
    format!("{}0", first_chars(date, 3)).parse::<i64>().map(|d| d.to_string()).unwrap_or_default()
}

fn date_of(d: &Value) -> &str {
    if truthy(d.get("release_date")) {
        gs(d, "release_date")
    } else {
        gs(d, "first_air_date")
    }
}

/// ('movie'|'tv', tmdb id) for a catalogue id "tmdb:movie:1" / "tmdb:show:2"
fn key_of_str(t: &str) -> Option<(&'static str, i64)> {
    if !t.starts_with("tmdb:") {
        return None;
    }
    let p: Vec<&str> = t.split(':').collect();
    if p.len() != 3 {
        return None;
    }
    Some((if p[1] == "show" || p[1] == "tv" { "tv" } else { "movie" }, p[2].trim().parse::<i64>().ok()?))
}

/// ... or for a library title
fn key_of_title(t: &Value) -> Option<(&'static str, i64)> {
    if !truthy(t.get("tmdbId")) {
        return None;
    }
    let id = match t.get("tmdbId") {
        Some(Value::String(s)) => s.trim().parse::<i64>().ok()?,
        Some(v) => v.as_i64().or_else(|| v.as_f64().map(|f| f as i64))?,
        None => return None,
    };
    Some((if gs(t, "type") == "show" || gs(t, "type") == "tv" { "tv" } else { "movie" }, id))
}

fn kkey(k: (&str, i64)) -> String {
    format!("{}:{}", k.0, k.1)
}

fn prio_lists_on(state: &Value) -> bool {
    truthy(state.get("prefs").and_then(|p| p.get("priorityLists")))
}

/// Weighted features of one title (name-keyed so they can be shown back to the user).
fn features(d: &Value, kind: &'static str) -> IndexMap<Feat, f64> {
    let mut f: IndexMap<Feat, f64> = IndexMap::new();
    for g in garr(d, "genres") {
        f.insert(("genre", gs(g, "name").to_string(), 0), 1.0);
    }
    let kw = d.get("keywords").cloned().unwrap_or(Value::Null);
    let kws = if truthy(kw.get("keywords")) { garr(&kw, "keywords") } else { garr(&kw, "results") };
    for k in kws.iter().take(12) {
        f.insert(("keyword", gs(k, "name").to_string(), gi(k, "id").unwrap_or(0)), 0.6);
    }
    let cr = d.get("credits").cloned().unwrap_or(Value::Null);
    for c in garr(&cr, "cast").iter().take(5) {
        if truthy(c.get("id")) && truthy(c.get("name")) {
            f.insert(("person", gs(c, "name").to_string(), gi(c, "id").unwrap_or(0)), 0.5);
        }
    }
    for c in garr(&cr, "crew") {
        if gs(c, "job") == "Director" && truthy(c.get("id")) && truthy(c.get("name")) {
            f.insert(("person", gs(c, "name").to_string(), gi(c, "id").unwrap_or(0)), 0.8);
        }
    }
    for c in garr(d, "created_by") {
        f.insert(("person", gs(c, "name").to_string(), gi(c, "id").unwrap_or(0)), 0.8);
    }
    let lang = gs(d, "original_language");
    if !lang.is_empty() {
        f.insert(("language", lang.to_string(), 0), 0.7);
    }
    let date = date_of(d);
    if four_digits(date) {
        f.insert(("decade", decade_of(date), 0), 0.4);
    }
    f.insert(("kind", kind.to_string(), 0), 0.3);
    f
}

struct Spec {
    title: String,
    path: Option<String>,
    params: Value,
    kind: Option<&'static str>,
}

struct Cand {
    raw: Value,
    kind: &'static str,
    id: i64,
    srcs: Vec<(String, Option<String>)>,
    score: f64,
    wildish: bool,
}

impl Cand {
    fn genre_ids(&self) -> Vec<i64> {
        garr(&self.raw, "genre_ids").iter().filter_map(|g| g.as_i64()).collect()
    }
    fn lang(&self) -> &str {
        gs(&self.raw, "original_language")
    }
    fn from_src(&self, tag: &str) -> bool {
        self.srcs.iter().any(|(s, _)| s == tag)
    }
    fn seed_srcs(&self) -> HashSet<&str> {
        self.srcs.iter().filter(|(s, _)| s.starts_with("seed:")).map(|(s, _)| s.as_str()).collect()
    }
}

fn id_set(v: Option<&Value>) -> HashSet<i64> {
    py_str(v).replace('|', ",").split(',').filter_map(|x| x.trim().parse::<i64>().ok()).collect()
}

/// Does a raw TMDB result fit the row's theme (genres / language / kind / quality bounds)?
fn theme_ok(c: &Cand, spec: &Spec) -> bool {
    if let Some(k) = spec.kind {
        if c.kind != k {
            return false;
        }
    }
    let p = &spec.params;
    let mut gids: HashSet<i64> = c.genre_ids().into_iter().collect();
    if gids.is_empty() {
        gids = garr(&c.raw, "genres").iter().filter_map(|g| gi(g, "id")).collect();
    }
    if truthy(p.get("with_genres")) {
        let want = id_set(p.get("with_genres"));
        let s = py_str(p.get("with_genres"));
        if s.contains('|') || !s.contains(',') {
            if !want.iter().any(|g| gids.contains(g)) {
                return false;
            }
        } else if !want.iter().all(|g| gids.contains(g)) {
            return false;
        }
    }
    if truthy(p.get("without_genres")) && id_set(p.get("without_genres")).iter().any(|g| gids.contains(g)) {
        return false;
    }
    if truthy(p.get("with_original_language")) && c.lang() != gs(p, "with_original_language") {
        return false;
    }
    let (va, vc) = (gf(&c.raw, "vote_average"), gf(&c.raw, "vote_count"));
    if truthy(p.get("vote_average.gte")) && va < py_float(p.get("vote_average.gte")).unwrap_or(0.0) - 0.3 {
        return false;
    }
    if truthy(p.get("vote_count.gte")) && vc < py_float(p.get("vote_count.gte")).unwrap_or(0.0).trunc() * 0.5 {
        return false;
    }
    if truthy(p.get("vote_count.lte")) && vc > py_float(p.get("vote_count.lte")).unwrap_or(0.0).trunc() * 2.0 {
        return false;
    }
    true
}

fn quality(c: &Value) -> f64 {
    let (v, n) = (gf(c, "vote_average"), gf(c, "vote_count"));
    let m = 300.0;
    let q = (v * n + 6.6 * m) / (n + m);
    ((q - 5.5) / 3.0).clamp(0.0, 1.0)
}

fn cfeats(c: &Cand, gm: &HashMap<i64, String>) -> IndexMap<Feat, f64> {
    let mut f: IndexMap<Feat, f64> = IndexMap::new();
    for g in c.genre_ids() {
        if let Some(name) = gm.get(&g) {
            f.insert(("genre", name.clone(), 0), 1.0);
        }
    }
    if !c.lang().is_empty() {
        f.insert(("language", c.lang().to_string(), 0), 0.7);
    }
    let date = date_of(&c.raw);
    if four_digits(date) {
        f.insert(("decade", decade_of(date), 0), 0.4);
    }
    f.insert(("kind", c.kind.to_string(), 0), 0.3);
    f
}

fn seed_weights(prof: &Profile) -> HashMap<String, f64> {
    prof.seeds.iter().map(|x| (format!("seed:{}:{}", x.kind, x.id), x.w)).collect()
}

fn sim(prof: &Profile, c: &Cand, gm: &HashMap<i64, String>, seed_w: &HashMap<String, f64>) -> f64 {
    let fs = cfeats(c, gm);
    let mut tot = 0.0;
    for w in fs.values() {
        tot += *w;
    }
    if tot == 0.0 {
        tot = 1.0;
    }
    let mut s = 0.0;
    for (f, w) in fs.iter() {
        s += prof.vec.get(f).copied().unwrap_or(0.0) * *w;
    }
    let s = s / tot;
    let mut boost = 0.0;
    for (src, _) in c.srcs.iter() {
        if src.starts_with("seed:") {
            // negative seeds pull down titles "similar to" things the viewer disliked
            boost += 0.35 * seed_w.get(src).copied().unwrap_or(0.0);
        } else if src.starts_with("kw:") || src.starts_with("person:") {
            boost += 0.25;
        }
    }
    s + boost
}

fn reason_of(prof: &Profile, c: &Cand, gm: &HashMap<i64, String>, wild: bool, seed_w: &HashMap<String, f64>) -> String {
    if wild {
        let lang = lang_adj(c.lang());
        let g = c.genre_ids().iter().find_map(|g| gm.get(g).cloned()).unwrap_or_default();
        let kind = if c.kind == "tv" { "series" } else { "film" };
        let second = if g.is_empty() { kind.to_string() } else { g.to_lowercase() };
        let words: Vec<&str> = [lang, second.as_str()].into_iter().filter(|x| !x.is_empty()).collect();
        return format!("Wild card: acclaimed {}", words.join(" ")).trim().to_string();
    }
    let mut seeds: Vec<(&String, &String)> = c.srcs.iter().filter(|(s, r)| s.starts_with("seed:") && r.as_deref().map(|x| !x.is_empty()).unwrap_or(false)).filter_map(|(s, r)| r.as_ref().map(|r| (s, r))).collect();
    if !seeds.is_empty() {
        seeds.sort_by(|a, b| {
            let (wa, wb) = (seed_w.get(a.0).copied().unwrap_or(0.0), seed_w.get(b.0).copied().unwrap_or(0.0));
            wb.partial_cmp(&wa).unwrap_or(std::cmp::Ordering::Equal)
        });
        return seeds[0].1.clone();
    }
    if let Some(r) = c.srcs.iter().filter_map(|(_, r)| r.as_ref()).find(|r| !r.is_empty()) {
        return r.clone();
    }
    let mut best: Option<(String, f64)> = None;
    for (f, _) in cfeats(c, gm).iter() {
        if f.0 == "genre" {
            let v = prof.vec.get(f).copied().unwrap_or(0.0);
            if best.as_ref().map(|b| v > b.1).unwrap_or(true) {
                best = Some((f.1.clone(), v));
            }
        }
    }
    if let Some((name, v)) = best {
        if v > 0.2 {
            return format!("Fans of {}", name);
        }
    }
    if gf(&c.raw, "vote_count") > 1000.0 {
        "Popular with viewers like you".to_string()
    } else {
        "Picked for you".to_string()
    }
}

/// Greedy MMR: high score, but don't stack near-identical picks (same genres + same seed) next to each other.
fn diverse(cands: Vec<Cand>, n: usize) -> Vec<Cand> {
    let lam = 0.75;
    let mut rest: Vec<(Cand, HashSet<i64>)> = cands
        .into_iter()
        .map(|c| {
            let g: HashSet<i64> = c.genre_ids().into_iter().collect();
            (c, g)
        })
        .collect();
    let mut chosen: Vec<(Cand, HashSet<i64>)> = vec![];
    while !rest.is_empty() && chosen.len() < n {
        let mut best = 0usize;
        let mut bv = -1e9;
        for (i, (c, g)) in rest.iter().enumerate().take(120) {
            let mut s = 0.0f64;
            let from = chosen.len().saturating_sub(8);
            let mine = c.seed_srcs();
            for (x, xg) in chosen[from..].iter() {
                let inter = g.intersection(xg).count() as f64;
                let union = g.union(xg).count();
                let j = inter / (if union == 0 { 1.0 } else { union as f64 });
                let same_seed = x.seed_srcs().iter().any(|t| mine.contains(t));
                s = s.max(j * 0.7 + if same_seed { 0.3 } else { 0.0 });
            }
            let v = lam * c.score - (1.0 - lam) * s;
            if v > bv {
                best = i;
                bv = v;
            }
        }
        let picked = rest.remove(best);
        chosen.push(picked);
    }
    chosen.into_iter().map(|(c, _)| c).collect()
}

fn age_ok(item: &Value, cap: Option<&Value>) -> bool {
    let cap = match cap.and_then(|c| c.as_str()) {
        Some(c) if !c.is_empty() => c,
        _ => return true,
    };
    let a = item.get("ageRating");
    let cert = match a {
        Some(Value::Object(o)) => py_str(o.get("cert")),
        other => py_str(other),
    };
    if cert.is_empty() {
        return true;
    }
    match (CERT_ORDER.iter().position(|x| *x == cert), CERT_ORDER.iter().position(|x| *x == cap)) {
        (Some(a), Some(b)) => a <= b,
        _ => true,
    }
}

/// the profile's strongest features of one family, strongest first
fn top_of<'a>(prof: &'a Profile, fam: &str, min: f64, n: usize) -> Vec<&'a Feat> {
    let mut xs: Vec<(&'a Feat, f64)> = prof.vec.iter().filter(|(f, v)| f.0 == fam && **v > min).map(|(f, v)| (f, *v)).collect();
    xs.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));
    xs.into_iter().take(n).map(|(f, _)| f).collect()
}

fn valid_pid(pid: &str) -> bool {
    !pid.is_empty() && pid.len() <= 64 && pid.chars().all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}

impl Catalog {
    // ------------------------------------------------------------ storage (data/recs/<pid>.json)
    fn recs_file(&self, pid: &str) -> PathBuf {
        self.data.join("recs").join(format!("{}.json", if valid_pid(pid) { pid } else { "_" }))
    }

    fn recs_load(&self, pid: &str) -> Value {
        let v = read_json(&self.recs_file(pid));
        if v.is_object() {
            v
        } else {
            json!({})
        }
    }

    fn recs_save(&self, pid: &str, st: &Value) {
        let f = self.recs_file(pid);
        if let Some(dir) = f.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        let _ = write_json(&f, st);
    }

    pub fn recs_settings(&self, pid: &str) -> Map<String, Value> {
        let mut s = defaults();
        if let Some(Value::Object(o)) = self.recs_load(pid).get("settings") {
            for (k, v) in o {
                s.insert(k.clone(), v.clone());
            }
        }
        s
    }

    pub fn recs_set_settings(&self, pid: &str, body: &Value) -> Result<Value, String> {
        let body = body.as_object().ok_or_else(|| "Expected settings".to_string())?;
        let _l = FILE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let mut st = self.recs_load(pid);
        if truthy(body.get("reset")) {
            st = json!({});
            let mut m = mem();
            m.profiles.remove(pid);
            m.served.remove(pid);
        }
        let mut cur = defaults();
        if let Some(Value::Object(o)) = st.get("settings") {
            for (k, v) in o {
                cur.insert(k.clone(), v.clone());
            }
        }
        let is = |v: &Value, opts: &[&str]| -> bool { v.is_null() || v.as_str().map(|s| opts.contains(&s)).unwrap_or(false) };
        if body.contains_key("wildcardShare") {
            cur.insert("wildcardShare".into(), json!(py_float(body.get("wildcardShare"))?.clamp(0.0, 0.5)));
        }
        if let Some(v) = body.get("ownTitlesPerRow") {
            cur.insert("ownTitlesPerRow".into(), if is(v, &["all", ""]) { json!("all") } else { json!(py_int(Some(v))?.clamp(0, 40)) });
        }
        if let Some(v) = body.get("ownRowsPerTitle") {
            // "Allowed rows per movie/show": 1..10 or "all" (unlimited)
            let zero = v.as_f64() == Some(0.0) || v == &json!(false);
            cur.insert("ownRowsPerTitle".into(), if zero || is(v, &["all", "unlimited", "", "0"]) { json!("all") } else { json!(py_int(Some(v))?.clamp(1, 10)) });
        }
        if body.contains_key("listPrioWeight") {
            // Priority list items: about an 8/10 rating by default (0.85)
            cur.insert("listPrioWeight".into(), json!(round_n(py_float(body.get("listPrioWeight"))?.clamp(0.0, 1.5), 3)));
        }
        if body.contains_key("listOtherWeight") {
            cur.insert("listOtherWeight".into(), json!(round_n(py_float(body.get("listOtherWeight"))?.clamp(0.0, 1.0), 3)));
        }
        if body.contains_key("freshness") {
            cur.insert("freshness".into(), json!(py_float(body.get("freshness"))?.clamp(0.0, 1.0)));
        }
        if body.contains_key("excludeGenres") {
            let g: Vec<String> = garr(&Value::Object(body.clone()), "excludeGenres").iter().take(30).map(|g| first_chars(&py_str(Some(g)), 40)).collect();
            cur.insert("excludeGenres".into(), json!(g));
        }
        if body.contains_key("includeAnime") {
            cur.insert("includeAnime".into(), json!(truthy(body.get("includeAnime"))));
        }
        if let Some(m) = body.get("maturityMax") {
            let ok = m.as_str().map(|s| CERT_ORDER.contains(&s)).unwrap_or(false);
            cur.insert("maturityMax".into(), if ok { m.clone() } else { Value::Null });
        }
        st["settings"] = Value::Object(cur.clone());
        if let Some(o) = st.as_object_mut() {
            o.remove("rows"); // settings change -> rows recompute
        }
        self.recs_save(pid, &st);
        Ok(Value::Object(cur))
    }

    pub fn recs_feedback(&self, pid: &str, body: &Value) -> Result<Value, String> {
        let tid = first_chars(&py_str(body.get("id")), 200);
        let act = gs(body, "action");
        if tid.is_empty() || !["not_interested", "seen", "undo"].contains(&act) {
            return Err("Bad feedback".into());
        }
        let _l = FILE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let mut st = self.recs_load(pid);
        if !st.get("feedback").map(|f| f.is_object()).unwrap_or(false) {
            st["feedback"] = json!({});
        }
        if let Some(fb) = st["feedback"].as_object_mut() {
            if act == "undo" {
                fb.shift_remove(&tid);
            } else {
                fb.insert(tid.clone(), json!(act));
            }
        }
        if let Some(Value::Object(rows)) = st.get_mut("rows") {
            for (_, r) in rows.iter_mut() {
                // drop it from cached rows straight away
                let ids: Vec<Value> = garr(r, "ids").iter().filter(|i| i.as_str() != Some(tid.as_str())).cloned().collect();
                if r.is_object() {
                    r["ids"] = Value::Array(ids);
                }
            }
        }
        self.recs_save(pid, &st);
        Ok(json!({"ok": true}))
    }

    /// POST /api/recs/rate: store a 1-10 rating (or clear it) and keep the old likes in step (>=8 = liked).
    pub fn recs_rate(&self, pid: &str, body: &Value) -> Result<Value, String> {
        let tid = first_chars(&py_str(body.get("id")), 500);
        if tid.is_empty() {
            return Err("Missing id".into());
        }
        let r = match body.get("rating") {
            None | Some(Value::Null) => None,
            v => {
                let r = py_int(v)?;
                if !(1..=10).contains(&r) {
                    return Err("Rating must be 1-10".into());
                }
                Some(r)
            }
        };
        let state = crate::state::get_state(&self.data, pid);
        let mut likes = state.get("likes").and_then(|l| l.as_object()).cloned().unwrap_or_default();
        if r.map(|r| r >= 8).unwrap_or(false) {
            likes.insert(tid.clone(), json!(true));
        } else {
            likes.shift_remove(&tid);
        }
        let mut ratings = Map::new();
        ratings.insert(tid, r.map(|r| json!(r)).unwrap_or(Value::Null));
        crate::state::patch_state(&self.data, pid, &json!({"ratings": ratings, "likes": likes}))?;
        mem().profiles.remove(pid); // taste changes straight away; rows rotate on the next request
        let st = crate::state::get_state(&self.data, pid);
        Ok(json!({"ok": true, "ratings": st["ratings"], "likes": st["likes"]}))
    }

    // ------------------------------------------------------------ taste profile
    /// Seeds from ratings, library, lists and finished watches, strongest signal per title.
    fn recs_seeds(&self, pid: &str, state: &Value, lib: &[Value]) -> Vec<Seed> {
        let lib_by_id: HashMap<&str, &Value> = lib.iter().map(|t| (gs(t, "id"), t)).collect();
        let mut out: IndexMap<String, Seed> = IndexMap::new();
        let mut add = |tid: Option<&str>, w: f64, label: String| {
            let tid = match tid {
                Some(t) => t,
                None => return,
            };
            let k = match lib_by_id.get(tid) {
                Some(t) => key_of_title(t),
                None => key_of_str(tid),
            };
            let k = match k {
                Some(k) => k,
                None => return,
            };
            let key = kkey(k);
            let rated = label.starts_with("rated");
            let next: Option<Seed> = match out.get(&key) {
                None => Some(Seed { tid: tid.to_string(), kind: k.0, id: k.1, w, label }),
                Some(cur) => {
                    if w.abs() > cur.w.abs() || (rated && !cur.label.starts_with("rated")) {
                        Some(Seed { tid: tid.to_string(), kind: k.0, id: k.1, w: if rated { w } else { w.max(cur.w) }, label })
                    } else if w > 0.0 && cur.w > 0.0 {
                        let mut c = cur.clone();
                        c.w = (cur.w + w * 0.25).min(1.5);
                        Some(c)
                    } else {
                        None
                    }
                }
            };
            if let Some(s) = next {
                out.insert(key, s);
            }
        };
        if let Some(Value::Object(r)) = state.get("ratings") {
            for (tid, r) in r {
                let rv = r.as_f64().unwrap_or(5.5);
                // 10 -> 1.5, 8 -> 0.83, 6 -> 0.17, 4 -> -0.5, 1 -> -1.5
                add(Some(tid.as_str()), (rv - 5.5) / 4.5 * 1.5, format!("rated:{}", py_str(Some(r))));
            }
        }
        for t in lib {
            add(t.get("id").and_then(|i| i.as_str()), 0.6, "library".to_string());
        }
        let s = self.recs_settings(pid);
        let w_prio = py_float(s.get("listPrioWeight")).unwrap_or(0.85);
        let w_other = py_float(s.get("listOtherWeight")).unwrap_or(0.15);
        let prio_on = prio_lists_on(state);
        for lst in garr(state, "lists") {
            if truthy(lst.get("noRecs")) {
                continue; // "Exclude from recommendations"
            }
            let name = if truthy(lst.get("title")) { py_str(lst.get("title")) } else { "My List".to_string() };
            for it in garr(lst, "items") {
                let key = it.get("key").and_then(|k| k.as_str());
                if prio_on && truthy(lst.get("prioList")) {
                    // priority list: Priority titles strong, the rest weak
                    if truthy(it.get("prio")) {
                        if w_prio > 0.0 {
                            add(key, w_prio, format!("listprio:{}", name));
                        }
                    } else if w_other > 0.0 {
                        add(key, w_other, format!("list:{}", name));
                    }
                } else {
                    add(key, 0.5, format!("list:{}", name));
                }
            }
        }
        if let Some(Value::Object(p)) = state.get("progress") {
            for (_, e) in p {
                if e.is_object() && truthy(e.get("done")) && truthy(e.get("title")) {
                    add(e.get("title").and_then(|t| t.as_str()), 0.45, "watched".to_string());
                }
            }
        }
        out.into_iter().map(|(_, s)| s).collect()
    }

    fn recs_signal_version(&self, pid: &str, state: &Value, lib: &[Value]) -> String {
        let mut text = String::new();
        py_dumps(&state.get("ratings").filter(|r| truthy(Some(*r))).cloned().unwrap_or(json!({})), true, &mut text);
        let mut ids: Vec<&str> = lib.iter().map(|t| gs(t, "id")).collect();
        ids.sort();
        py_dumps(&json!(ids), false, &mut text);
        let lists: Vec<Value> = garr(state, "lists")
            .iter()
            .map(|l| {
                let mut row = vec![json!(truthy(l.get("prioList"))), json!(truthy(l.get("noRecs")))];
                row.extend(garr(l, "items").iter().map(|i| json!([i.get("key").cloned().unwrap_or(Value::Null), truthy(i.get("prio"))])));
                Value::Array(row)
            })
            .collect();
        py_dumps(&Value::Array(lists), false, &mut text);
        text.push_str(if prio_lists_on(state) { "True" } else { "False" });
        let s = self.recs_settings(pid);
        py_dumps(&json!([s.get("listPrioWeight").cloned().unwrap_or(Value::Null), s.get("listOtherWeight").cloned().unwrap_or(Value::Null)]), false, &mut text);
        let done = state.get("progress").and_then(|p| p.as_object()).map(|p| p.values().filter(|e| e.is_object() && truthy(e.get("done"))).count()).unwrap_or(0);
        text.push_str(&done.to_string());
        let mut h = Sha1::new();
        h.update(text.as_bytes());
        hex(h.finalize().as_slice())[..16].to_string()
    }

    /// Taste vector + seed list, kept in memory per signal version. true = it had to be built from nothing.
    fn recs_profile(self: &Arc<Self>, pid: &str, state: &Value, lib: &[Value]) -> (Arc<Profile>, bool) {
        let seeds = self.recs_seeds(pid, state, lib);
        let ver = self.recs_signal_version(pid, state, lib);
        let cur = mem().profiles.get(pid).cloned();
        if let Some(c) = &cur {
            if c.version == ver {
                return (c.clone(), false);
            }
        }
        let mut top: Vec<Seed> = seeds;
        top.sort_by(|a, b| b.w.abs().partial_cmp(&a.w.abs()).unwrap_or(std::cmp::Ordering::Equal));
        top.truncate(80);
        let dets: Vec<Value> = par_map(&top, 6, &|s: &Seed| -> Value {
            self.tc(&format!("/{}/{}", s.kind, s.id), &json!({"append_to_response": "keywords,credits"}), 14.0 * 86400.0).ok().filter(|d| d.is_object()).unwrap_or_else(|| json!({}))
        });
        let mut vec: IndexMap<Feat, f64> = IndexMap::new();
        let mut titles: HashMap<String, String> = HashMap::new();
        for (s, d) in top.iter().zip(dets.iter()) {
            if !truthy(Some(d)) {
                continue;
            }
            let name = if truthy(d.get("title")) { gs(d, "title") } else { gs(d, "name") };
            titles.insert(kkey((s.kind, s.id)), name.to_string());
            for (feat, fw) in features(d, s.kind) {
                *vec.entry(feat).or_insert(0.0) += fw * s.w;
            }
        }
        // normalise per feature family to -1..1 so one huge family doesn't swamp the others
        let mut norm: HashMap<&'static str, f64> = HashMap::new();
        for (f, v) in vec.iter() {
            let m = norm.entry(f.0).or_insert(0.0);
            if v.abs() > *m {
                *m = v.abs();
            }
        }
        for (f, v) in vec.iter_mut() {
            let n = norm.get(f.0).copied().unwrap_or(0.0);
            *v /= if n == 0.0 { 1.0 } else { n };
        }
        let libset: HashSet<String> = lib.iter().filter(|t| truthy(t.get("tmdbId"))).map(|t| format!("{}:{}", if gs(t, "type") == "show" || gs(t, "type") == "tv" { "tv" } else { "movie" }, py_str(t.get("tmdbId")))).collect();
        let prof = Arc::new(Profile { version: ver, at: now(), vec, seeds: top, titles, lib: libset });
        mem().profiles.insert(pid.to_string(), prof.clone());
        (prof, cur.is_none())
    }

    // ------------------------------------------------------------ candidates + scoring
    /// The row's title and TMDB source; "popular", "trending" and "for-you" are synthetic.
    fn recs_row_spec(&self, row: &str) -> Result<Spec, RErr> {
        let synthetic = |t: &str| Spec { title: t.to_string(), path: None, params: json!({}), kind: None };
        match row {
            "popular" => return Ok(synthetic("Popular")),
            "trending" => return Ok(synthetic("Trending")),
            "for-you" => return Ok(synthetic("Picked for you")),
            _ => {}
        }
        let reg = self.row_registry();
        let r = reg.get(row).ok_or_else(|| RErr::Bad("Unknown row".into()))?;
        Ok(Spec { title: r.title.clone(), path: if r.path.is_empty() { None } else { Some(r.path.clone()) }, params: r.params.clone(), kind: r.kind })
    }

    fn recs_candidates(self: &Arc<Self>, prof: &Profile, spec: &Spec) -> IndexMap<String, Cand> {
        type Job = (String, Value, Option<&'static str>, String, Option<String>);
        let mut jobs: Vec<Job> = vec![];
        let mut pos: Vec<&Seed> = prof.seeds.iter().filter(|s| s.w > 0.3).collect();
        pos.sort_by(|a, b| b.w.partial_cmp(&a.w).unwrap_or(std::cmp::Ordering::Equal));
        for s in pos.iter().take(10) {
            let name = prof.titles.get(&kkey((s.kind, s.id))).filter(|n| !n.is_empty()).cloned().unwrap_or_else(|| "a favourite".to_string());
            let lab = s.label.as_str();
            let why = if lab.starts_with("rated") {
                format!("Because you rated {} {}", name, lab.split(':').nth(1).unwrap_or(""))
            } else if lab == "library" {
                format!("Because you added {}", name)
            } else if lab.starts_with("listprio") {
                format!("Because {} is a priority on your list", name)
            } else if lab.starts_with("list") {
                format!("Because {} is on your list", name)
            } else {
                format!("Because you watched {}", name)
            };
            let tag = format!("seed:{}:{}", s.kind, s.id);
            jobs.push((format!("/{}/{}/recommendations", s.kind, s.id), json!({}), Some(s.kind), tag.clone(), Some(why.clone())));
            jobs.push((format!("/{}/{}/similar", s.kind, s.id), json!({}), Some(s.kind), tag, Some(why)));
        }
        for f in top_of(prof, "keyword", 0.25, 4) {
            for k in ["movie", "tv"] {
                jobs.push((format!("/discover/{}", k), json!({"with_keywords": f.2, "sort_by": "vote_average.desc", "vote_count.gte": 150}), Some(k), format!("kw:{}", f.2), Some(format!("Fans of {}", py_title(&f.1)))));
            }
        }
        for f in top_of(prof, "person", 0.35, 3) {
            jobs.push(("/discover/movie".to_string(), json!({"with_people": f.2, "sort_by": "popularity.desc", "vote_count.gte": 50}), Some("movie"), format!("person:{}", f.2), Some(format!("More with {}", f.1))));
        }
        // nothing to go on yet (a new profile: no ratings, list or history): "Picked for you" starts from what's
        // popular and trending, so the row is never empty; it turns personal as soon as there are signals
        let cold = pos.is_empty() && jobs.is_empty();
        if let Some(path) = &spec.path {
            for page in 1..=3 {
                jobs.push((path.clone(), with_param(&spec.params, "page", json!(page)), spec.kind, "row".to_string(), None));
            }
        } else if cold && spec.title != "Popular" && spec.title != "Trending" {
            for k in ["movie", "tv"] {
                jobs.push((format!("/trending/{}/week", k), json!({ "page": 1 }), Some(k), "row".to_string(), Some("Popular right now".to_string())));
                jobs.push((format!("/{}/popular", k), json!({ "page": 1 }), Some(k), "row".to_string(), Some("Popular right now".to_string())));
            }
        } else if spec.title == "Popular" {
            for page in 1..=2 {
                jobs.push(("/movie/popular".to_string(), json!({ "page": page }), Some("movie"), "row".to_string(), None));
                jobs.push(("/tv/popular".to_string(), json!({ "page": page }), Some("tv"), "row".to_string(), None));
            }
        } else if spec.title == "Trending" {
            for page in 1..=3 {
                jobs.push(("/trending/movie/week".to_string(), json!({ "page": page }), Some("movie"), "row".to_string(), None));
                jobs.push(("/trending/tv/week".to_string(), json!({ "page": page }), Some("tv"), "row".to_string(), None));
            }
        }
        // wild card pool: acclaimed titles, judged "outside the profile" at scoring time
        let wild_page = 1 + ((now() / 86400.0).floor() as i64) % 5;
        for k in ["movie", "tv"] {
            jobs.push((format!("/{}/top_rated", k), json!({ "page": wild_page }), Some(k), "wild".to_string(), None));
        }
        let lists: Vec<Vec<(Value, &'static str)>> = par_map(&jobs, 8, &|j: &Job| -> Vec<(Value, &'static str)> {
            let d = match self.tca12(&j.0, &j.1) {
                Ok(d) => d,
                Err(_) => return vec![],
            };
            let mut out = vec![];
            for r in garr(&d, "results") {
                let k: &'static str = match j.2.unwrap_or_else(|| match gs(r, "media_type") {
                    "movie" => "movie",
                    "tv" => "tv",
                    _ => "",
                }) {
                    "movie" => "movie",
                    "tv" => "tv",
                    _ => continue,
                };
                out.push((r.clone(), k));
            }
            out
        });
        let mut by: IndexMap<String, Cand> = IndexMap::new();
        for (j, lst) in jobs.iter().zip(lists) {
            for (raw, kind) in lst {
                let id = match gi(&raw, "id") {
                    Some(i) => i,
                    None => continue,
                };
                let key = kkey((kind, id));
                match by.get_mut(&key) {
                    Some(c) => c.srcs.push((j.3.clone(), j.4.clone())),
                    None => {
                        by.insert(key, Cand { raw, kind, id, srcs: vec![(j.3.clone(), j.4.clone())], score: 0.0, wildish: false });
                    }
                }
            }
        }
        by
    }

    pub fn recommend(self: &Arc<Self>, pid: &str, row: &str, count: usize, exclude: &[String], library: &Value) -> Result<Value, RErr> {
        self.recommend_more(pid, row, count, exclude, exclude.len(), library)
    }

    /// `recommend` for "View more": `seen` = how many titles the grid already shows (decides how deep the top-up goes).
    pub fn recommend_more(self: &Arc<Self>, pid: &str, row: &str, count: usize, exclude: &[String], seen: usize, library: &Value) -> Result<Value, RErr> {
        let spec = self.recs_row_spec(row)?;
        let state = crate::state::get_state(&self.data, pid);
        let lib = garr(library, "titles");
        let (prof, pending) = self.recs_profile(pid, &state, lib);
        let s = self.recs_settings(pid);
        let st = self.recs_load(pid);
        let fb: HashSet<String> = st.get("feedback").and_then(|f| f.as_object()).map(|f| f.keys().cloned().collect()).unwrap_or_default();
        let gm = self.genre_map()?;
        let excl_genres: HashSet<String> = s.get("excludeGenres").and_then(|g| g.as_array()).map(|a| a.iter().map(|g| py_str(Some(g)).to_lowercase()).collect()).unwrap_or_default();
        let in_lists: HashSet<String> = garr(&state, "lists").iter().flat_map(|l| garr(l, "items").iter()).filter_map(|i| i.get("key").and_then(|k| k.as_str()).map(|k| k.to_string())).collect();
        let list_keys: HashSet<String> = in_lists.iter().filter_map(|x| key_of_str(x)).map(kkey).collect();
        let rated_keys: HashSet<String> = state.get("ratings").and_then(|r| r.as_object()).map(|r| r.keys().filter_map(|t| key_of_str(t)).map(kkey).collect()).unwrap_or_default();
        let exclude: HashSet<&str> = exclude.iter().map(|x| x.as_str()).collect();
        let t_now = now();
        // which other rows each title was served in during the last 15 minutes
        let served: HashMap<String, Vec<(String, f64)>> = {
            let mut m = mem();
            let sv = m.served.entry(pid.to_string()).or_default();
            for (_, v) in sv.iter_mut() {
                v.retain(|(_, t)| t_now - *t < 900.0);
            }
            sv.retain(|_, v| !v.is_empty());
            sv.clone()
        };
        // the app only sends its last 400 ids; past that, titles this row served in the last 15 minutes count as shown
        let older: HashSet<String> = if seen > exclude.len() {
            served.iter().filter(|(_, v)| v.iter().any(|(r, _)| r == row)).map(|(k, _)| k.clone()).collect()
        } else {
            HashSet::new()
        };
        let blocked = |key: &str, item_id: &str| -> bool {
            if prof.lib.contains(key) || list_keys.contains(key) || rated_keys.contains(key) {
                return true;
            }
            if fb.contains(item_id) || exclude.contains(item_id) || in_lists.contains(item_id) || older.contains(item_id) {
                return true;
            }
            let other: HashSet<&str> = served.get(item_id).map(|v| v.iter().filter(|(r, _)| r != row).map(|(r, _)| r.as_str()).collect()).unwrap_or_default();
            other.len() >= 2
        };

        let cands = self.recs_candidates(&prof, &spec);
        let fresh = py_float(s.get("freshness")).unwrap_or(0.3);
        let this_year: f64 = first_chars(&super::today_str(), 4).parse().unwrap_or(2026.0);
        let top_genres: HashSet<&str> = prof.vec.iter().filter(|(f, v)| f.0 == "genre" && **v > 0.35).map(|(f, _)| f.1.as_str()).collect();
        let top_langs: HashSet<&str> = prof.vec.iter().filter(|(f, v)| f.0 == "language" && **v > 0.35).map(|(f, _)| f.1.as_str()).collect();
        let include_anime = s.get("includeAnime").map(|v| truthy(Some(v))).unwrap_or(true);
        let seed_w = seed_weights(&prof);
        let synthetic_popular = spec.title == "Popular" || spec.title == "Trending";
        let mut scored: Vec<Cand> = vec![];
        for (_, mut c) in cands {
            let from_row = c.from_src("row");
            if !from_row && (synthetic_popular || !theme_ok(&c, &spec)) {
                continue; // "Popular" only takes what's actually popular; themed rows need the theme
            }
            let gids = c.genre_ids();
            if !include_anime && c.lang() == "ja" && gids.contains(&16) {
                continue;
            }
            if !excl_genres.is_empty() && gids.iter().any(|g| excl_genres.contains(&gm.get(g).map(|n| n.to_lowercase()).unwrap_or_default())) {
                continue;
            }
            let date = date_of(&c.raw);
            let yr: f64 = if four_digits(date) { first_chars(date, 4).parse().unwrap_or(2000.0) } else { 2000.0 };
            let f = (1.0 - (this_year - yr) / 25.0).max(0.0);
            let q = quality(&c.raw);
            let sm = sim(&prof, &c, &gm, &seed_w);
            c.score = 0.55 * sm.tanh() + 0.30 * q + 0.15 * fresh * f + if from_row && spec.path.is_some() { 0.05 } else { 0.0 };
            let outside = !gids.iter().any(|g| gm.get(g).map(|n| top_genres.contains(n.as_str())).unwrap_or(false)) || !top_langs.contains(c.lang());
            let acclaimed = if truthy(c.raw.get("vote_count")) { q > 0.6 } else { gf(&c.raw, "vote_average") >= 7.0 };
            c.wildish = outside && acclaimed && c.from_src("wild") && c.srcs.len() == 1;
            scored.push(c);
        }
        scored.sort_by(|a, b| b.score.partial_cmp(&a.score).unwrap_or(std::cmp::Ordering::Equal));

        let to_item = |c: &Cand, wild: bool| -> Option<Value> {
            let mut it = self.norm_list(Some(&json!([c.raw])), Some(c.kind), 1, Some(true)).into_iter().next()?;
            if !age_ok(&it, s.get("maturityMax")) {
                return None;
            }
            it["recommended"] = json!(true);
            it["reason"] = json!(reason_of(&prof, c, &gm, wild, &seed_w));
            it["score"] = json!(round_n(c.score, 3));
            Some(it)
        };
        let n_wild = round_half_even(count as f64 * py_float(s.get("wildcardShare")).unwrap_or(0.15)).max(0) as usize;
        let (wild_pool, main_pool): (Vec<Cand>, Vec<Cand>) = scored.into_iter().partition(|c| c.wildish);
        let picks = diverse(main_pool, count * 3);
        let mut wilds = wild_pool;
        wilds.sort_by(|a, b| quality(&b.raw).partial_cmp(&quality(&a.raw)).unwrap_or(std::cmp::Ordering::Equal));

        // stability: keep ~75% of last time's picks (still valid) when signals changed / the cache expired
        let prev = st.get("rows").and_then(|r| r.get(row)).cloned().unwrap_or(Value::Null);
        let mut byid: HashMap<String, Value> = HashMap::new();
        let mut order: Vec<String> = vec![];
        for c in picks.iter() {
            if let Some(it) = to_item(c, false) {
                let id = gs(&it, "id").to_string();
                if !blocked(&kkey((c.kind, c.id)), &id) {
                    byid.insert(id.clone(), it);
                    order.push(id);
                }
            }
        }
        let mut wild_ids: Vec<String> = vec![];
        for c in wilds.iter() {
            if wild_ids.len() >= n_wild {
                break;
            }
            if let Some(it) = to_item(c, true) {
                let id = gs(&it, "id").to_string();
                if !byid.contains_key(&id) && !blocked(&kkey((c.kind, c.id)), &id) {
                    wild_ids.push(id.clone());
                    byid.insert(id, it);
                }
            }
        }
        let prev_at = gf(&prev, "at");
        let fresh_cache = truthy(Some(&prev)) && gs(&prev, "version") == prof.version && t_now - prev_at < CACHE_TTL;
        let keep_ids: Vec<String> = garr(&prev, "ids").iter().filter_map(|i| i.as_str()).filter(|i| byid.contains_key(*i)).map(|i| i.to_string()).collect();
        let mut final_ids: Vec<String> = if fresh_cache && !keep_ids.is_empty() { keep_ids.into_iter().take(count).collect() } else { keep_ids.into_iter().take((count as f64 * (1.0 - ROTATE)) as usize).collect() };
        let is_wild = |byid: &HashMap<String, Value>, i: &String| -> bool { gs(&byid[i], "reason").starts_with("Wild card") };
        for id in wild_ids.iter() {
            if final_ids.len() >= count {
                break;
            }
            let have = final_ids.iter().filter(|i| is_wild(&byid, *i)).count();
            if !final_ids.contains(id) && have < n_wild {
                // spread wild cards through the row rather than bunching them at the end
                let pos = final_ids.len().min(2 + 4 * have);
                final_ids.insert(pos, id.clone());
            }
        }
        for i in order.iter() {
            if final_ids.len() >= count {
                break;
            }
            if !final_ids.contains(i) {
                final_ids.push(i.clone());
            }
        }
        final_ids.truncate(count);
        {
            let _l = FILE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
            let mut st2 = self.recs_load(pid);
            if !st2.get("rows").map(|r| r.is_object()).unwrap_or(false) {
                st2["rows"] = json!({});
            }
            let at = if fresh_cache && prev.get("at").is_some() { prev["at"].clone() } else { json!(t_now) };
            st2["rows"][row] = json!({"ids": final_ids, "version": prof.version, "at": at});
            if st2.get("settings").is_none() && truthy(st.get("settings")) {
                st2["settings"] = st["settings"].clone();
            }
            self.recs_save(pid, &st2);
        }
        {
            let mut m = mem();
            let sv = m.served.entry(pid.to_string()).or_default();
            for i in final_ids.iter() {
                sv.entry(i.clone()).or_default().push((row.to_string(), t_now));
            }
        }
        let mut items: Vec<Value> = final_ids.iter().filter_map(|i| byid.get(i).cloned()).collect();
        // "View more" asks again with everything it already shows in `exclude`: once the scored pool is used up,
        // keep going with what's popular and trending (further pages the more it has seen), so it never runs dry
        // (also on a first ask that came back empty: a row is never blank)
        if items.len() < count && (!exclude.is_empty() || items.is_empty()) {
            let mut have: HashSet<String> = items.iter().filter_map(|x| x.get("id").and_then(|v| v.as_str()).map(String::from)).collect();
            // many related sources (popular / most-voted / best-rated / newest, per kind, broad genres, then trending),
            // walked page by page across all of them: page 1 of every source, then page 2 ... so it never runs dry
            let mut sources = super::broad_sources(&["movie", "tv"], None);
            for w in ["week", "day"] {
                sources.insert(0, (format!("/trending/all/{}", w), json!({}), None));
            }
            let ns = sources.len();
            let mut dead: HashSet<usize> = HashSet::new();
            // where the last ask for this row stopped walking (several sources list the same titles, so pages
            // don't map 1:1 onto titles shown); falls back to an estimate after a restart
            let ck = format!("{}|{}", pid, row);
            let mut v = cursor_for(&ck, seen).unwrap_or(seen / 20);
            let mut fetched = 0;
            while items.len() < count && fetched < 14 && dead.len() < ns && v < ns * 500 {
                let si = v % ns;
                let pg = 1 + v / ns;
                v += 1;
                if dead.contains(&si) {
                    continue;
                }
                let (path, params, kind) = &sources[si];
                fetched += 1;
                let d = match self.tca12(path, &with_param(params, "page", json!(pg))) {
                    Ok(d) => d,
                    Err(_) => {
                        dead.insert(si);
                        continue;
                    }
                };
                let total = d.get("total_pages").and_then(|x| x.as_u64()).unwrap_or(1) as usize;
                if pg >= total.min(500) {
                    dead.insert(si);
                }
                for it in self.norm_list(d.get("results"), *kind, 40, Some(true)) {
                    let id = match it.get("id").and_then(|v| v.as_str()) {
                        Some(x) => x.to_string(),
                        None => continue,
                    };
                    if have.contains(&id) || exclude.contains(id.as_str()) || fb.contains(id.as_str()) || in_lists.contains(id.as_str()) || older.contains(&id) || !age_ok(&it, s.get("maturityMax")) {
                        continue;
                    }
                    have.insert(id);
                    items.push(it);
                    if items.len() >= count {
                        break;
                    }
                }
            }
            remember_cursor(&ck, seen + items.len(), v);
        }
        Ok(json!({
            "row": row,
            "title": spec.title,
            "items": items,
            "ownTitlesPerRow": s.get("ownTitlesPerRow").cloned().unwrap_or(json!("all")),
            "ownRowsPerTitle": s.get("ownRowsPerTitle").cloned().unwrap_or(json!(2)),
            "pending": pending,
        }))
    }

    pub fn recs_profile_summary(self: &Arc<Self>, pid: &str, library: &Value) -> Value {
        let state = crate::state::get_state(&self.data, pid);
        let lib = garr(library, "titles");
        let (prof, _) = self.recs_profile(pid, &state, lib);
        let top = |fam: &str, n: usize| -> Vec<Value> {
            let mut xs: Vec<(&Feat, f64)> = prof.vec.iter().filter(|(f, _)| f.0 == fam).map(|(f, v)| (f, *v)).collect();
            xs.sort_by(|a, b| b.1.abs().partial_cmp(&a.1.abs()).unwrap_or(std::cmp::Ordering::Equal));
            let mut out = vec![];
            for (f, v) in xs.into_iter().take(n) {
                let name = match fam {
                    "keyword" => py_title(&f.1),
                    "decade" => format!("{}s", f.1),
                    "language" => lang_name(&f.1).to_string(),
                    _ => f.1.clone(),
                };
                if !name.is_empty() {
                    out.push(json!({"name": name, "weight": round_n(v, 2)}));
                }
            }
            out
        };
        let lists = garr(&state, "lists");
        let empty = Map::new();
        let rat = state.get("ratings").and_then(|r| r.as_object()).unwrap_or(&empty);
        let at = state.get("ratedAt").and_then(|r| r.as_object()).unwrap_or(&empty);
        let lib_by_id: HashMap<&str, &Value> = lib.iter().map(|t| (gs(t, "id"), t)).collect();
        let mut rated: Vec<(&String, &Value)> = rat.iter().collect();
        rated.sort_by(|a, b| {
            let (ta, tb) = (at.get(a.0).and_then(|x| x.as_f64()).unwrap_or(0.0), at.get(b.0).and_then(|x| x.as_f64()).unwrap_or(0.0));
            tb.partial_cmp(&ta).unwrap_or(std::cmp::Ordering::Equal)
        });
        let mut recent: Vec<Value> = vec![];
        for (tid, r) in rated.into_iter().take(6) {
            let t = lib_by_id.get(tid.as_str());
            let k = match t {
                Some(t) => key_of_title(t),
                None => key_of_str(tid),
            };
            let mut nm = t.map(|t| gs(t, "title").to_string()).unwrap_or_default();
            if nm.is_empty() {
                nm = k.and_then(|k| prof.titles.get(&kkey(k)).cloned()).unwrap_or_default();
            }
            if nm.is_empty() {
                nm = "a title".to_string();
            }
            recent.push(json!({"text": format!("You rated {} {}", nm, py_str(Some(r))), "at": at.get(tid).cloned().unwrap_or(Value::Null)}));
        }
        let samples: Vec<Value> = match self.recommend(pid, "for-you", 6, &[], library) {
            Ok(v) => garr(&v, "items").to_vec(),
            Err(_) => vec![],
        };
        let prio_on = prio_lists_on(&state);
        let open: Vec<&Value> = lists.iter().filter(|l| !truthy(l.get("noRecs"))).collect();
        json!({
            "signals": {
                "ratings": rat.len(),
                "library": lib.len(),
                "lists": open.iter().map(|l| garr(l, "items").len()).sum::<usize>(),
                "listPriority": open.iter().filter(|l| prio_on && truthy(l.get("prioList"))).map(|l| garr(l, "items").iter().filter(|i| truthy(i.get("prio"))).count()).sum::<usize>(),
                "watched": state.get("progress").and_then(|p| p.as_object()).map(|p| p.values().filter(|e| e.is_object() && truthy(e.get("done"))).count()).unwrap_or(0),
            },
            "top": {
                "genres": top("genre", 8),
                "keywords": top("keyword", 8),
                "people": top("person", 6),
                "decades": top("decade", 5),
                "languages": top("language", 5),
            },
            "recent": recent,
            "samples": samples,
            "settings": Value::Object(self.recs_settings(pid)),
            "refreshedAt": prof.at,
            "building": false,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_look_alikes() {
        assert_eq!(py_title("based on novel or book"), "Based On Novel Or Book");
        assert_eq!(py_title("sci-fi o'neil"), "Sci-Fi O'Neil");
        assert_eq!(round_half_even(1.5), 2);
        assert_eq!(round_half_even(2.5), 2);
        assert_eq!(round_half_even(20.0 * 0.15), 3);
        assert_eq!(round_half_even(0.4), 0);
        assert_eq!(round_n(0.123456, 3), 0.123);
        let mut s = String::new();
        py_dumps(&json!({"b": 1, "a": ["x", true, null, "é"]}), true, &mut s);
        assert_eq!(s, "{\"a\": [\"x\", true, null, \"\\u00e9\"], \"b\": 1}");
        assert_eq!(py_int(Some(&json!("7"))), Ok(7));
        assert_eq!(py_int(Some(&json!(7.9))), Ok(7));
        assert!(py_int(Some(&json!("x"))).is_err());
    }

    #[test]
    fn ids_and_features() {
        assert_eq!(key_of_str("tmdb:show:5"), Some(("tv", 5)));
        assert_eq!(key_of_str("tmdb:movie:7"), Some(("movie", 7)));
        assert_eq!(key_of_str("tmdb:movie:x"), None);
        assert_eq!(key_of_str("lib:1"), None);
        assert_eq!(key_of_title(&json!({"type": "show", "tmdbId": 9})), Some(("tv", 9)));
        assert_eq!(key_of_title(&json!({"type": "movie"})), None);
        let d = json!({"genres": [{"id": 18, "name": "Drama"}], "keywords": {"keywords": [{"id": 1, "name": "heist"}]}, "credits": {"cast": [{"id": 3, "name": "A"}], "crew": [{"id": 3, "name": "A", "job": "Director"}]},
                       "original_language": "en", "release_date": "1999-03-31"});
        let f = features(&d, "movie");
        let keys: Vec<&Feat> = f.keys().collect();
        assert_eq!(keys[0], &("genre", "Drama".to_string(), 0));
        assert_eq!(f[&("person", "A".to_string(), 3)], 0.8);
        assert_eq!(f[&("decade", "1990".to_string(), 0)], 0.4);
        assert_eq!(f.len(), 6);
    }

    #[test]
    fn themes_and_quality() {
        let c = Cand { raw: json!({"genre_ids": [35, 18], "original_language": "en", "vote_average": 7.0, "vote_count": 400}), kind: "movie", id: 1, srcs: vec![], score: 0.0, wildish: false };
        let spec = |p: Value, kind: Option<&'static str>| Spec { title: "t".into(), path: Some("/discover/movie".into()), params: p, kind };
        assert!(theme_ok(&c, &spec(json!({"with_genres": 35}), Some("movie"))));
        assert!(!theme_ok(&c, &spec(json!({"with_genres": 35}), Some("tv"))));
        assert!(theme_ok(&c, &spec(json!({"with_genres": "35|10751", "without_genres": "27,53"}), None)));
        assert!(!theme_ok(&c, &spec(json!({"with_genres": "35,10751"}), None)));
        assert!(!theme_ok(&c, &spec(json!({"without_genres": "18"}), None)));
        assert!(!theme_ok(&c, &spec(json!({"vote_average.gte": 7.8}), None)));
        assert!(theme_ok(&c, &spec(json!({"vote_average.gte": 7.3, "vote_count.gte": 500}), None)));
        assert!(!theme_ok(&c, &spec(json!({"vote_count.lte": 150}), None)));
        assert!((quality(&json!({"vote_average": 8.5, "vote_count": 30000})) - 0.9937).abs() < 0.001);
        assert!(age_ok(&json!({"ageRating": {"cert": "12"}}), Some(&json!("15"))));
        assert!(!age_ok(&json!({"ageRating": "18"}), Some(&json!("15"))));
        assert!(age_ok(&json!({"ageRating": "18"}), None));
    }
}

static RECS_CURSORS: std::sync::OnceLock<std::sync::Mutex<HashMap<String, Vec<(usize, usize)>>>> = std::sync::OnceLock::new();

/// The furthest walk position recorded for this row at or below `seen` titles shown (a little slack for titles
/// the app dropped as duplicates).
fn cursor_for(key: &str, seen: usize) -> Option<usize> {
    let m = RECS_CURSORS.get_or_init(Default::default).lock().ok()?;
    m.get(key)?.iter().filter(|(n, _)| *n <= seen + 8).map(|(_, v)| *v).max()
}

fn remember_cursor(key: &str, seen_after: usize, v: usize) {
    if let Ok(mut m) = RECS_CURSORS.get_or_init(Default::default).lock() {
        if m.len() > 2000 {
            m.clear();
        }
        let e = m.entry(key.to_string()).or_default();
        e.retain(|(n, _)| *n != seen_after);
        e.push((seen_after, v));
        if e.len() > 64 {
            e.remove(0);
        }
    }
}
