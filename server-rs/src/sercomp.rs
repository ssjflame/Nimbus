//! "Complete this series" (Rust core only; the Python fallback answers 404 and the apps say "This needs the Rust core").
//!
//! For a show: every aired episode you don't have -> searches Prowlarr (complete packs, season packs, then the single
//! episodes nothing else covers; cached, at most 2 searches in flight) -> a plan of the fewest downloads that match the
//! filters (sercomp_plan.rs) -> one button that adds them all to qBittorrent (its Web UI, or the default torrent app).
//! The job lives on the server, so closing the page doesn't stop it; it is saved under data/sercomp/ and survives a
//! restart (an interrupted search can be continued). Download links are never sent to a page or saved to disk.
//!
//! Endpoints (all need Prowlarr search + the download permission on this device, same as the Download button):
//!   GET  /api/sercomp/options                  -> {labels, packs}
//!   POST /api/sercomp/start   {id, tmdb?, filter, specials}  -> job state (an unfinished job for the show is reused)
//!   GET  /api/sercomp/job?job=ID  |  ?id=<title id>&tmdb=   -> job state (null job when there is none)
//!   POST /api/sercomp/plan    {job, filter?, overrides?, skip?} -> job state, re-planned instantly (no new searches)
//!   POST /api/sercomp/search  {job}            -> search the episodes still unsearched (after a filter change)
//!   POST /api/sercomp/cancel  {job}            -> stop searching / sending; a finished plan is forgotten
//!   POST /api/sercomp/send    {job, anyway?}   -> add every planned download (VPN guard first, like Download)
use crate::episodes as E;
use crate::http::Resp;
use crate::prowlarr::{self as P, PErr};
use crate::reltags;
use crate::sercomp_plan as SP;
use crate::util::{now, read_json, truthy, write_json};
use crate::App;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;

type Ep = SP::Ep;

/// Most single-episode searches one job runs (a 564-episode gap is mostly covered by packs).
const MAX_EP_SEARCHES: usize = 900;
const FLOOR_PER_EP: i64 = 40 * 1024 * 1024;

#[derive(Clone)]
struct Rel {
    v: Map<String, Value>,
    /// magnet or Prowlarr's .torrent link: in memory only
    url: Option<String>,
    /// the search that found it (to find the link again after a restart)
    term: String,
    tier: u8,
    covers: Vec<Ep>,
    release_eps: usize,
    tags: HashMap<String, Vec<String>>,
    remux: bool,
    kind_label: String,
}

struct Job {
    id: String,
    owner: String,
    show_id: String,
    tmdb: i64,
    title: String,
    year: String,
    names: Vec<String>,
    search_title: String,
    anime: bool,
    missing: Vec<Ep>,
    ep_info: BTreeMap<Ep, (String, String)>,
    season_size: HashMap<i64, usize>,
    absolute: HashMap<i64, Ep>,
    total_seasons: i64,
    rels: Vec<Rel>,
    seen: HashSet<(String, String)>,
    searched_eps: HashSet<Ep>,
    searched_seasons: HashSet<i64>,
    queries: Vec<String>,
    filter: Value,
    overrides: Vec<Value>,
    skip: BTreeSet<Ep>,
    specials: bool,
    phase: String,
    progress: (usize, usize, String),
    error: String,
    interrupted: bool,
    busy_names: HashSet<String>,
    send: Value,
    cancel: Arc<AtomicBool>,
    updated: f64,
    /// cached plan for the current filter / overrides / skip / releases
    cached: Option<(String, Value)>,
}

type JobRef = Arc<Mutex<Job>>;

static APP: OnceLock<Arc<App>> = OnceLock::new();

fn jobs() -> &'static Mutex<HashMap<String, JobRef>> {
    static J: OnceLock<Mutex<HashMap<String, JobRef>>> = OnceLock::new();
    J.get_or_init(|| Mutex::new(HashMap::new()))
}

/// Called once from main.rs.
pub fn start(app: Arc<App>) {
    let _ = APP.set(app);
}

fn dir(app: &App) -> std::path::PathBuf {
    app.data.join("sercomp")
}

fn lock(j: &JobRef) -> std::sync::MutexGuard<'_, Job> {
    j.lock().unwrap_or_else(|e| e.into_inner())
}

// ---------------------------------------------------------------- filters
fn num(v: Option<&Value>) -> Option<f64> {
    match v {
        Some(Value::Number(n)) => n.as_f64(),
        Some(Value::String(s)) if !s.trim().is_empty() => s.trim().parse::<f64>().ok(),
        _ => None,
    }
    .filter(|x| x.is_finite() && *x >= 0.0)
}

fn words(v: Option<&Value>) -> Vec<String> {
    v.and_then(|x| x.as_str()).unwrap_or("").split_whitespace().take(20).map(|w| w.chars().take(40).collect::<String>().to_lowercase()).collect()
}

/// The pack kinds of the shared filter model (`pack` on every result row).
const PACK_LABELS: [&str; 3] = ["Complete series", "Season pack", "Single episodes"];

fn s_of(v: &Value, k: &str) -> String {
    v.get(k).and_then(|x| x.as_str()).unwrap_or("").chars().take(80).collect()
}

/// The shared filter object (API_NOTES.md) -> the planner's Filter. Unknown labels are dropped.
fn to_filter(v: &Value) -> SP::Filter {
    let labels = reltags::labels();
    let mut f = SP::Filter::default();
    for k in SP::LABEL_KEYS {
        let want = s_of(v, k);
        if !want.is_empty() && labels[k].as_array().map(|a| a.iter().any(|x| x == want.as_str())).unwrap_or(false) {
            f.labels.insert(k.to_string(), want);
        }
    }
    let remux = s_of(v, "remux");
    if remux == "only" || remux == "no" {
        f.remux = remux;
    }
    let pack = s_of(v, "pack");
    if PACK_LABELS.contains(&pack.as_str()) {
        f.pack = pack;
    }
    f.indexer = s_of(v, "indexer");
    f.protocol = s_of(v, "protocol");
    f.min_size = num(v.get("minSize"));
    f.max_size = num(v.get("maxSize"));
    f.min_seeders = num(v.get("minSeeders")).map(|x| x as i64);
    f.include = words(v.get("include"));
    f.exclude = words(v.get("exclude"));
    f.strict = strict_of(v).into_iter().collect();
    f.smaller = v.get("smaller").and_then(|x| x.as_bool()).unwrap_or(false);
    f
}

/// `strict`: the label keys that must match exactly (an array, or "resolution,source"); everything else is a preference.
fn strict_of(v: &Value) -> Vec<String> {
    let raw: Vec<String> = match v.get("strict") {
        Some(Value::Array(a)) => a.iter().filter_map(|x| x.as_str().map(String::from)).collect(),
        Some(Value::String(s)) => s.split(',').map(|x| x.trim().to_string()).collect(),
        _ => vec![],
    };
    let mut out: Vec<String> = raw.into_iter().filter(|k| SP::LABEL_KEYS.contains(&k.as_str())).collect();
    out.sort();
    out.dedup();
    out
}

/// Keep only the filter keys we understand (what gets saved and echoed back).
fn clean_filter(v: &Value) -> Value {
    let mut m = Map::new();
    for k in SP::LABEL_KEYS.iter().chain(["remux", "pack", "indexer", "protocol", "minSize", "maxSize", "maxTotal", "minSeeders", "include", "exclude", "sort", "preset"].iter()) {
        if let Some(x) = v.get(*k) {
            match x {
                Value::String(s) if !s.is_empty() => {
                    m.insert(k.to_string(), json!(s.chars().take(120).collect::<String>()));
                }
                Value::Number(_) => {
                    m.insert(k.to_string(), x.clone());
                }
                _ => {}
            }
        }
    }
    let strict = strict_of(v);
    if !strict.is_empty() {
        m.insert("strict".into(), json!(strict));
    }
    if v.get("smaller").and_then(|x| x.as_bool()).unwrap_or(false) {
        m.insert("smaller".into(), json!(true));
    }
    Value::Object(m)
}

fn ep_of(v: &Value) -> Option<Ep> {
    let a = v.as_array()?;
    if a.len() != 2 {
        return None;
    }
    Some((a[0].as_i64()?, a[1].as_i64()?)).filter(|(s, e)| (0..=200).contains(s) && (0..=5000).contains(e))
}

fn eps_of(v: Option<&Value>, max: usize) -> Vec<Ep> {
    v.and_then(|x| x.as_array()).map(|a| a.iter().take(max).filter_map(ep_of).collect()).unwrap_or_default()
}

fn ep_json(e: &Ep) -> Value {
    json!([e.0, e.1])
}

// ---------------------------------------------------------------- the show: what's missing
fn aired(v: Option<&Value>, today: i64) -> bool {
    E::parse_date(v).map(|(d, _)| d <= today).unwrap_or(false)
}

struct ShowFacts {
    title: String,
    year: String,
    tmdb: i64,
    names: Vec<String>,
    anime: bool,
    missing: Vec<Ep>,
    ep_info: BTreeMap<Ep, (String, String)>,
    season_size: HashMap<i64, usize>,
    absolute: HashMap<i64, Ep>,
    total_seasons: i64,
}

fn show_facts(app: &App, tid: &str, tmdb: &str, specials: bool) -> Result<(String, ShowFacts), PErr> {
    let (t, show, local, names) = P::series_base(app, tid, tmdb)?;
    let show = match show {
        Some(s) if s.is_object() => s,
        _ => return Err(PErr::Value("Match this show on TMDB first, so Nimbus knows which episodes exist.".into())),
    };
    if names.is_empty() {
        return Err(PErr::Value("Missing show title.".into()));
    }
    let id = show.get("id").and_then(|v| v.as_i64()).or_else(|| t.get("tmdbId").and_then(|v| v.as_i64())).unwrap_or(0);
    let today = E::today_days();
    let have: HashSet<Ep> = local.iter().cloned().collect();
    let mut seasons: Vec<(i64, i64)> = show.get("seasons").and_then(|v| v.as_array()).map(|a| a.iter().filter_map(|s| {
        let n = s.get("season_number").and_then(|v| v.as_i64())?;
        let count = s.get("episode_count").and_then(|v| v.as_i64()).unwrap_or(0);
        Some((n, count))
    }).collect()).unwrap_or_default();
    seasons.sort();
    let newest = seasons.iter().filter(|(n, _)| *n > 0).map(|(n, _)| *n).max().unwrap_or(0);
    let mut out = ShowFacts {
        title: show.get("name").and_then(|v| v.as_str()).unwrap_or("").to_string(),
        year: show.get("first_air_date").and_then(|v| v.as_str()).unwrap_or("").chars().take(4).collect(),
        tmdb: id,
        names,
        anime: false,
        missing: vec![],
        ep_info: BTreeMap::new(),
        season_size: HashMap::new(),
        absolute: HashMap::new(),
        total_seasons: 0,
    };
    let langs: HashSet<String> = std::iter::once(show.get("original_language").and_then(|v| v.as_str()).unwrap_or("").to_string())
        .chain(show.get("languages").and_then(|v| v.as_array()).map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect::<Vec<_>>()).unwrap_or_default())
        .collect();
    let animation = show.get("genres").and_then(|v| v.as_array()).map(|a| a.iter().any(|g| g.get("id").and_then(|v| v.as_i64()) == Some(16))).unwrap_or(false);
    out.anime = langs.contains("ja") && animation;
    let mut running = 0i64;
    for (n, count) in &seasons {
        if *n > 0 {
            out.total_seasons += 1;
        }
        if *n == 0 && !specials {
            continue;
        }
        let ttl = if *n >= newest { 6.0 * 3600.0 } else { 3.0 * 86400.0 };
        let payload = match P::tmdb_get(app, &format!("/tv/{}/season/{}", id, n), ttl) {
            Ok(p) => p,
            Err(_) => continue,
        };
        let eps = payload.get("episodes").and_then(|v| v.as_array()).cloned().unwrap_or_default();
        let mut aired_count = 0usize;
        for ep in &eps {
            let en = match ep.get("episode_number").and_then(|v| v.as_i64()) {
                Some(e) => e,
                None => continue,
            };
            if *n > 0 {
                out.absolute.insert(running + en, (*n, en));
            }
            if !aired(ep.get("air_date"), today) {
                continue;
            }
            aired_count += 1;
            let key = (*n, en);
            if !have.contains(&key) {
                out.missing.push(key);
                let name = ep.get("name").and_then(|v| v.as_str()).unwrap_or("").chars().take(120).collect();
                let air = ep.get("air_date").and_then(|v| v.as_str()).unwrap_or("").chars().take(10).collect();
                out.ep_info.insert(key, (name, air));
            }
        }
        if *n > 0 {
            running += if *count > 0 { *count } else { eps.len() as i64 };
        }
        out.season_size.insert(*n, aired_count);
    }
    out.missing.sort();
    let tid_out = t.get("id").and_then(|v| v.as_str()).unwrap_or(tid).to_string();
    Ok((tid_out, out))
}

// ---------------------------------------------------------------- releases
fn tier_and_covers(job: &Job, info: &E::Info) -> Option<(u8, Vec<Ep>, usize, String)> {
    let season_eps = |s: i64| -> Vec<Ep> { job.absolute.values().filter(|e| e.0 == s).cloned().collect::<Vec<_>>() };
    let all_seasons: Vec<i64> = job.season_size.keys().filter(|s| **s > 0).cloned().collect();
    let size_of = |s: i64| *job.season_size.get(&s).unwrap_or(&0);
    match info.kind {
        "episode" => {
            if let (Some(ss), Some(es)) = (&info.seasons, &info.episodes) {
                let s = *ss.first()?;
                let v: Vec<Ep> = es.iter().map(|e| (s, *e)).collect();
                let n = v.len();
                return Some((3, v, n, if n > 1 { "Double episode".into() } else { "Episode".into() }));
            }
            if let Some(abs) = &info.absolute {
                let v: Vec<Ep> = abs.iter().filter_map(|a| job.absolute.get(a).cloned()).collect();
                if v.is_empty() {
                    return None;
                }
                let n = v.len();
                return Some((3, v, n, "Episode".into()));
            }
            None
        }
        "season" => {
            let s = *info.seasons.as_ref()?.first()?;
            let mut v = season_eps(s);
            if s == 0 {
                v = job.missing.iter().filter(|e| e.0 == 0).cloned().collect();
            }
            let n = size_of(s).max(v.len());
            let tier = if job.total_seasons == 1 && s == 1 { 0 } else { 2 };
            Some((tier, v, n, if s == 0 { "Specials".into() } else { format!("Season {}", s) }))
        }
        "range" => {
            let ss = info.seasons.as_ref()?;
            let (a, b) = (*ss.first()?, *ss.last()?);
            let v: Vec<Ep> = ss.iter().flat_map(|s| season_eps(*s)).collect();
            let n: usize = ss.iter().map(|s| size_of(*s)).sum::<usize>().max(v.len());
            let full = a <= 1 && b >= job.total_seasons && job.total_seasons > 0;
            Some((if full { 0 } else { 1 }, v, n, if full { "Complete series".into() } else { format!("Seasons {}–{}", a, b) }))
        }
        "complete" => {
            let v: Vec<Ep> = all_seasons.iter().flat_map(|s| season_eps(*s)).collect();
            let n: usize = all_seasons.iter().map(|s| size_of(*s)).sum::<usize>().max(v.len());
            Some((0, v, n, "Complete series".into()))
        }
        "batch" => {
            if info.complete {
                let v: Vec<Ep> = all_seasons.iter().flat_map(|s| season_eps(*s)).collect();
                let n = v.len();
                return Some((0, v, n, "Complete series".into()));
            }
            let abs = info.absolute.as_ref()?;
            let v: Vec<Ep> = abs.iter().filter_map(|a| job.absolute.get(a).cloned()).collect();
            if v.is_empty() {
                return None;
            }
            let n = abs.len();
            Some((1, v, n, format!("Episodes {}–{}", abs.first()?, abs.last()?)))
        }
        _ => None,
    }
}

/// Add one search's releases to the job (only real releases of this show, de-duplicated).
fn absorb(job: &mut Job, term: &str, rows: Vec<P::Rel>, ep: Option<Ep>, season: Option<i64>) -> bool {
    let mut found = false;
    let names: Vec<&str> = job.names.iter().map(|s| s.as_str()).collect();
    let missing: HashSet<Ep> = job.missing.iter().cloned().collect();
    for r in rows {
        let title = r.v.get("title").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let ident = (title.to_lowercase(), r.v.get("indexer").map(|v| v.to_string()).unwrap_or_default());
        if title.is_empty() {
            continue;
        }
        let info = E::parse(&title);
        if !E::title_matches(&info.prefix, &names) {
            continue;
        }
        let (tier, covers_all, release_eps, kind_label) = match tier_and_covers(job, &info) {
            Some(x) => x,
            None => continue,
        };
        if let Some(size) = r.v.get("size").and_then(|v| v.as_i64()) {
            if size / (release_eps.max(1) as i64) < FLOOR_PER_EP {
                continue;
            }
        }
        let covers: Vec<Ep> = covers_all.into_iter().filter(|e| missing.contains(e)).collect();
        found |= covers.iter().any(|e| ep.is_none_or(|wanted| *e == wanted) && season.is_none_or(|wanted| e.0 == wanted));
        if covers.is_empty() || !job.seen.insert(ident) {
            continue;
        }
        let tv = reltags::tags(&title);
        let remux = tv.get("remux").and_then(|x| x.as_bool()).unwrap_or(false);
        let tags: HashMap<String, Vec<String>> = SP::LABEL_KEYS.iter().map(|k| {
            (k.to_string(), tv.get(*k).and_then(|a| a.as_array()).map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect()).unwrap_or_default())
        }).collect();
        let url = r.dl.clone().or_else(|| r.v.get("magnet").and_then(|m| m.as_str()).filter(|m| !m.is_empty()).map(String::from));
        job.rels.push(Rel { v: r.v, url, term: term.to_string(), tier, covers, release_eps, tags, remux, kind_label });
    }
    job.cached = None;
    found
}

/// Torrents already in qBittorrent for this show that the searches didn't turn up (another indexer, added by hand):
/// they become busy releases too, so their episodes are shown as already downloading and never planned again.
fn add_busy_torrents(job: &mut Job) {
    let known: HashSet<String> = job.rels.iter().map(|r| r.v.get("title").and_then(|v| v.as_str()).unwrap_or("").to_lowercase()).collect();
    let missing: HashSet<Ep> = job.missing.iter().cloned().collect();
    let mut names: Vec<String> = job.busy_names.iter().filter(|n| !known.contains(*n)).cloned().collect();
    names.sort();
    for name in names {
        let hit = match crate::dlwatch::parse(&name, &job.names) {
            Some(h) => h,
            None => continue,
        };
        let mut covers: Vec<Ep> = hit.eps.clone();
        for (s, n) in &job.season_size {
            if (hit.all && *s > 0) || hit.seasons.contains(s) {
                covers.extend((1..=*n as i64).map(|e| (*s, e)));
            }
        }
        covers.retain(|e| missing.contains(e));
        covers.sort();
        covers.dedup();
        if covers.is_empty() {
            continue;
        }
        let mut v = Map::new();
        v.insert("title".into(), json!(name));
        let kind = if hit.all { "Complete series" } else if !hit.seasons.is_empty() { "Season pack" } else { "Episode" };
        job.rels.push(Rel { v, url: None, term: String::new(), tier: 3, release_eps: covers.len(), covers, tags: HashMap::new(), remux: false, kind_label: kind.into() });
    }
}

fn cands(job: &Job) -> (Vec<SP::Cand>, Vec<usize>) {
    let c = job.rels.iter().map(|r| SP::Cand {
        tier: r.tier,
        covers: r.covers.clone(),
        seeders: r.v.get("seeders").and_then(|v| v.as_i64()),
        size: r.v.get("size").and_then(|v| v.as_i64()),
        tags: r.tags.clone(),
        remux: r.remux,
        title_lower: r.v.get("title").and_then(|v| v.as_str()).unwrap_or("").to_lowercase(),
        indexer: r.v.get("indexer").and_then(|v| v.as_str()).unwrap_or("").to_string(),
        protocol: r.v.get("protocol").and_then(|v| v.as_str()).unwrap_or("").to_string(),
        busy: job.busy_names.contains(&r.v.get("title").and_then(|v| v.as_str()).unwrap_or("").to_lowercase()),
    }).collect();
    (c, job.rels.iter().map(|r| r.release_eps).collect())
}

fn overrides_of(job: &Job) -> Vec<SP::Override> {
    job.overrides.iter().map(|o| SP::Override { eps: eps_of(o.get("eps"), 3000), filter: to_filter(o.get("filter").unwrap_or(&Value::Null)) }).collect()
}

/// The total-size limit ("maxTotal", GB) of a filter object, in bytes.
fn max_total(v: &Value) -> Option<i64> {
    num(v.get("maxTotal")).filter(|g| *g > 0.0).map(|g| (g * 1e9) as i64)
}

fn compute(job: &Job, fallback: bool) -> SP::Plan {
    compute_with(job, fallback).0
}

/// The plan and the filter it was actually made with (a total-size limit may have needed smaller files or a lower
/// picture; then that filter, not the person's, is returned).
fn compute_with(job: &Job, fallback: bool) -> (SP::Plan, SP::Filter) {
    let (c, rel) = cands(job);
    let w = SP::World { missing: &job.missing, season_size: &job.season_size, cands: &c, release_eps: &rel };
    SP::plan_within(&w, &to_filter(&job.filter), &overrides_of(job), &job.skip, fallback, max_total(&job.filter))
}

// ---------------------------------------------------------------- what the page sees
fn key_name(k: &str) -> &'static str {
    match k {
        "resolution" => "resolution",
        "source" => "source",
        "range" => "HDR",
        "audio" => "audio",
        "codec" => "codec",
        "channels" => "channels",
        "language" => "language",
        _ => "",
    }
}

fn suggestion_json(s: &SP::Suggestion, base: &Value, of: usize) -> Value {
    let mut f = base.as_object().cloned().unwrap_or_default();
    let n = s.finds.len();
    let these = if n == 1 { "this episode".to_string() } else { format!("these {}", n) };
    let text = match s.key.as_str() {
        "prefer" => {
            if let Some(Value::Array(a)) = f.get_mut("strict") {
                a.retain(|x| x.as_str() != Some(s.value.as_str()));
            }
            format!("Take the next best {} for {}", key_name(&s.value), these)
        }
        k if !key_name(k).is_empty() => {
            if let Some(Value::Array(a)) = f.get_mut("strict") {
                a.retain(|x| x.as_str() != Some(k));
            }
            if s.value.is_empty() {
                f.remove(k);
                format!("Allow any {} for {}", key_name(k), these)
            } else {
                f.insert(k.to_string(), json!(s.value));
                format!("Allow {} for {}", s.value, these)
            }
        }
        "remux" => {
            f.remove("remux");
            format!("Allow remux or not for {}", these)
        }
        "pack" => {
            f.remove("pack");
            format!("Allow any kind of pack for {}", these)
        }
        "minSeeders" => {
            f.remove("minSeeders");
            format!("Allow fewer seeders for {}", these)
        }
        "size" => {
            f.remove("minSize");
            f.remove("maxSize");
            format!("Drop the size limit for {}", these)
        }
        "include" => {
            f.remove("include");
            format!("Drop the \"must include\" words for {}", these)
        }
        "exclude" => {
            f.remove("exclude");
            format!("Drop the \"leave out\" words for {}", these)
        }
        "indexer" => {
            f.remove("indexer");
            format!("Use any indexer for {}", these)
        }
        "protocol" => {
            f.remove("protocol");
            format!("Allow torrent or usenet for {}", these)
        }
        _ => String::new(),
    };
    json!({"key": s.key, "value": s.value, "text": text, "finds": n, "of": of, "label": SP::eps_label(&s.finds),
           "episodes": s.finds.iter().map(ep_json).collect::<Vec<_>>(), "filter": Value::Object(f)})
}


/// "38 episodes in 2160p / 4K, 4 in 1080p (no 2160p / 4K found), 1 not found": the plan grouped by the picture it
/// gives, with each group's episodes so the page can skip a group or change it.
fn quality_summary(job: &Job, p: &SP::Plan, base: &SP::Filter, cands: &[SP::Cand]) -> Value {
    let order = ["2160p / 4K", "1080p", "720p", "SD"];
    let mut groups: BTreeMap<(usize, String, Vec<&'static str>), Vec<Ep>> = BTreeMap::new();
    for x in &p.picks {
        let c = &cands[x.cand];
        let res = c.tags.get("resolution").and_then(|v| v.iter().filter_map(|l| order.iter().position(|o| o == l)).min());
        let label = res.map(|i| order[i].to_string()).unwrap_or_else(|| "Unknown quality".to_string());
        let short: Vec<&'static str> = SP::shortfall(c, base).map(|q| SP::short_keys(&q[..SP::COARSE])).unwrap_or_default();
        groups.entry((res.unwrap_or(order.len()), label, short)).or_default().extend(x.fills.iter().cloned());
    }
    let want = |k: &str| base.labels.get(k).cloned().unwrap_or_default();
    let mut parts: Vec<String> = Vec::new();
    let mut out: Vec<Value> = Vec::new();
    for ((_, label, short), mut eps) in groups {
        eps.sort();
        let why: Vec<String> = short.iter().map(|k| format!("no {} found", want(k))).collect();
        let n = eps.len();
        let noun = if parts.is_empty() { if n == 1 { "episode in" } else { "episodes in" } } else { "in" };
        parts.push(if why.is_empty() { format!("{} {} {}", n, noun, label) } else { format!("{} {} {} ({})", n, noun, label, why.join(", ")) });
        out.push(json!({"label": label, "count": n, "short": !short.is_empty(), "keys": short, "why": why.join(", "),
                        "covers": SP::eps_label(&eps), "episodes": eps.iter().map(ep_json).collect::<Vec<_>>()}));
    }
    if !p.unmatched.is_empty() {
        parts.push(format!("{} not found", p.unmatched.len()));
    }
    let _ = job;
    json!({"text": parts.join(", "), "groups": out, "target": want("resolution"), "strict": base.strict.iter().collect::<Vec<_>>()})
}

/// What a total-size limit changed: "Kept under 40 GB: smaller files" / "…: 1080p instead of the best".
fn limit_text(base: &SP::Filter, used: &SP::Filter) -> String {
    let res = used.labels.get("resolution").filter(|r| base.labels.get("resolution") != Some(*r));
    match res {
        Some(r) => format!("To stay under your size limit: {} with smaller files", r),
        None => "To stay under your size limit: same quality, smaller files".to_string(),
    }
}

fn storage_option_json(o: &SP::StorageOption, base: &Value) -> Value {
    let mut f = base.as_object().cloned().unwrap_or_default();
    let text = match o.kind.as_str() {
        "smaller" => {
            f.insert("smaller".into(), json!(true));
            "Same quality, smaller files (HEVC / AV1 first)".to_string()
        }
        _ => {
            f.insert("smaller".into(), json!(true));
            f.insert("resolution".into(), json!(o.value));
            if let Some(Value::Array(a)) = f.get_mut("strict") {
                a.retain(|x| x.as_str() != Some("resolution"));
            }
            format!("Step the picture down to {}", o.value)
        }
    };
    json!({"kind": o.kind, "value": o.value, "text": text, "bytes": o.bytes, "fits": o.fits, "lost": o.lost, "filter": Value::Object(f)})
}

fn pick_json(job: &Job, p: &SP::Pick, base: &SP::Filter, cands: &[SP::Cand]) -> Value {
    let r = &job.rels[p.cand];
    let short: Vec<&str> = SP::shortfall(&cands[p.cand], base).map(|q| SP::short_keys(&q[..SP::COARSE])).unwrap_or_default();
    let mut tags = serde_json::to_value(&r.tags).unwrap_or(json!({}));
    if let Some(o) = tags.as_object_mut() {
        o.insert("remux".into(), json!(r.remux));
        o.insert("pack".into(), json!(match r.tier { 0 => "Complete series", 1 | 2 => "Season pack", _ => "Single episodes" }));
    }
    json!({
        "title": r.v.get("title"), "size": r.v.get("size"), "seeders": r.v.get("seeders"), "indexer": r.v.get("indexer"),
        "protocol": r.v.get("protocol"), "details": r.v.get("details"), "date": r.v.get("date"),
        "kind": r.kind_label, "tier": r.tier, "fills": p.fills.len(), "covers": SP::eps_label(&p.fills),
        "episodes": p.fills.iter().map(ep_json).collect::<Vec<_>>(), "tags": tags, "short": short,
    })
}

fn free_space(app: &App) -> Option<i64> {
    let root = app.lib.roots().into_iter().find(|r| r.kind == "shows" || r.kind == "mixed").or_else(|| app.lib.roots().into_iter().next())?;
    let out = std::process::Command::new("df").arg("-Pk").arg(&root.real).output().ok()?;
    String::from_utf8_lossy(&out.stdout).lines().nth(1)?.split_whitespace().nth(3)?.parse::<i64>().ok().map(|k| k * 1024)
}

fn state(app: &App, job: &mut Job) -> Value {
    let key = format!("{}|{}|{:?}|{}", job.filter, Value::Array(job.overrides.clone()), job.skip, job.rels.len());
    let hit = match &job.cached {
        Some((k, v)) if *k == key && job.phase != "searching" => Some(v.clone()),
        _ => None,
    };
    let plan_v = match hit {
        Some(v) => v,
        None => {
            let fallback = true;
            let (p, used) = compute_with(job, fallback);
            let (c, rel) = cands(job);
            let w = SP::World { missing: &job.missing, season_size: &job.season_size, cands: &c, release_eps: &rel };
            let base = to_filter(&job.filter);
            let limited = used != base;
            let searched: HashSet<Ep> = job.searched_eps.clone();
            let open: Vec<Ep> = p.unmatched.clone();
            let sugg: Vec<Value> = SP::suggestions(&w, &base, &open).iter().map(|s| suggestion_json(s, &job.filter, open.len())).collect();
            let picks: Vec<Value> = p.picks.iter().map(|x| pick_json(job, x, &base, &c)).collect();
            let quality = quality_summary(job, &p, &base, &c);
            let storage = match free_space(app) {
                Some(free) => {
                    let opts = SP::storage_options(&w, &base, &overrides_of(job), &job.skip, free);
                    let wanted = SP::plan_bytes(&w, &p);
                    json!({"free": free, "needs": wanted, "fits": wanted <= free,
                           "options": opts.iter().map(|o| storage_option_json(o, &job.filter)).collect::<Vec<_>>()})
                }
                None => Value::Null,
            };
            let total_size: i64 = p.picks.iter().filter_map(|x| job.rels[x.cand].v.get("size").and_then(|v| v.as_i64())).sum();
            let mut by_season: BTreeMap<i64, (usize, usize, Vec<usize>, Vec<Value>)> = BTreeMap::new();
            for e in &job.missing {
                by_season.entry(e.0).or_default().0 += 1;
            }
            for (i, x) in p.picks.iter().enumerate() {
                let mut seen: BTreeSet<i64> = BTreeSet::new();
                for e in &x.fills {
                    let s = by_season.entry(e.0).or_default();
                    s.1 += 1;
                    if seen.insert(e.0) {
                        s.2.push(i);
                    }
                }
            }
            let unmatched: Vec<Value> = p.unmatched.iter().map(|e| {
                let (name, air) = job.ep_info.get(e).cloned().unwrap_or_default();
                by_season.entry(e.0).or_default().3.push(ep_json(e));
                json!({"season": e.0, "episode": e.1, "title": name, "airDate": air, "searched": searched.contains(e) || job.rels.iter().any(|r| r.covers.contains(e))})
            }).collect();
            let unsearched = p.unmatched.iter().filter(|e| !searched.contains(e) && !job.rels.iter().any(|r| r.covers.contains(e))).count()
                + p.upgradeable.iter().filter(|e| !searched.contains(e)).count();
            let busy: Vec<Value> = p.busy.iter().map(|x| json!({"title": job.rels[x.cand].v.get("title"), "covers": SP::eps_label(&x.fills), "fills": x.fills.len()})).collect();
            let seasons: Vec<Value> = by_season.into_iter().map(|(s, (m, f, ps, un))| json!({"season": s, "missing": m, "filled": f, "picks": ps, "unmatched": un})).collect();
            let v = json!({
                "torrents": picks.len(), "totalSize": total_size, "picks": picks, "seasons": seasons, "busy": busy,
                "unmatched": unmatched, "unsearched": unsearched, "suggestions": sugg, "quality": quality, "storage": storage,
                "limited": if limited { json!({"text": limit_text(&base, &used), "maxTotal": job.filter.get("maxTotal")}) } else { Value::Null },
                "counts": {"missing": job.missing.len(), "planned": p.picks.iter().map(|x| x.fills.len()).sum::<usize>(),
                           "busy": p.busy.iter().map(|x| x.fills.len()).sum::<usize>(), "unmatched": p.unmatched.len(), "skipped": p.skipped.len(),
                           "short": p.short.len()},
            });
            if job.phase != "searching" {
                job.cached = Some((key, v.clone()));
            }
            v
        }
    };
    json!({
        "job": job.id, "show": {"id": job.show_id, "title": job.title, "year": job.year, "tmdb": job.tmdb},
        "phase": job.phase, "progress": {"done": job.progress.0, "total": job.progress.1, "label": job.progress.2},
        "interrupted": job.interrupted, "error": job.error,
        "filter": job.filter, "specials": job.specials, "overrides": job.overrides,
        "skip": job.skip.iter().map(ep_json).collect::<Vec<_>>(),
        "plan": plan_v, "freeSpace": free_space(app), "qbt": {"ready": crate::vpnguard::qbt_ready(app)},
        "send": job.send, "searches": job.queries.len(), "searchTitle": job.search_title,
        "recentQueries": job.queries.iter().rev().take(5).collect::<Vec<_>>(),
    })
}

// ---------------------------------------------------------------- saving
fn save(app: &App, job: &Job) {
    if crate::util::readonly() {
        return;
    }
    let rels: Vec<Value> = job.rels.iter().map(|r| json!({
        "v": Value::Object(r.v.iter().filter(|(k, _)| k.as_str() != "magnet").map(|(k, v)| (k.clone(), v.clone())).collect()),
        "term": r.term, "tier": r.tier, "covers": r.covers.iter().map(ep_json).collect::<Vec<_>>(),
        "eps": r.release_eps, "tags": r.tags, "remux": r.remux, "kind": r.kind_label,
    })).collect();
    let v = json!({
        "id": job.id, "owner": job.owner, "showId": job.show_id, "tmdb": job.tmdb, "title": job.title, "year": job.year,
        "names": job.names, "searchTitle": job.search_title, "anime": job.anime, "missing": job.missing.iter().map(ep_json).collect::<Vec<_>>(),
        "epInfo": job.ep_info.iter().map(|(e, (n, a))| json!([e.0, e.1, n, a])).collect::<Vec<_>>(),
        "seasonSize": job.season_size.iter().map(|(s, n)| json!([s, n])).collect::<Vec<_>>(),
        "absolute": job.absolute.iter().map(|(a, e)| json!([a, e.0, e.1])).collect::<Vec<_>>(),
        "totalSeasons": job.total_seasons, "rels": rels,
        "searchedEps": job.searched_eps.iter().map(ep_json).collect::<Vec<_>>(),
        "searchedSeasons": job.searched_seasons.iter().cloned().collect::<Vec<_>>(), "queries": job.queries,
        "filter": job.filter, "overrides": job.overrides, "skip": job.skip.iter().map(ep_json).collect::<Vec<_>>(),
        "specials": job.specials, "phase": job.phase, "send": job.send, "updated": job.updated,
    });
    let d = dir(app);
    let _ = std::fs::create_dir_all(&d);
    let _ = write_json(&d.join(format!("{}.json", job.id)), &v);
}

fn load(app: &App, id: &str) -> Option<JobRef> {
    if !id.chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_') || id.is_empty() || id.len() > 40 {
        return None;
    }
    let v = read_json(&dir(app).join(format!("{}.json", id)));
    // a missing or unreadable file reads as {}: only a saved plan (it always has its id) counts
    if v.get("id").and_then(|x| x.as_str()) != Some(id) {
        return None;
    }
    let pairs = |k: &str| -> Vec<Value> { v.get(k).and_then(|x| x.as_array()).cloned().unwrap_or_default() };
    let mut job = Job {
        id: id.to_string(),
        owner: s_of(&v, "owner"),
        show_id: v.get("showId").and_then(|x| x.as_str()).unwrap_or("").to_string(),
        tmdb: v.get("tmdb").and_then(|x| x.as_i64()).unwrap_or(0),
        title: s_of(&v, "title"),
        year: s_of(&v, "year"),
        names: v.get("names").and_then(|x| x.as_array()).map(|a| a.iter().filter_map(|n| n.as_str().map(String::from)).collect()).unwrap_or_default(),
        search_title: s_of(&v, "searchTitle"),
        anime: truthy(v.get("anime")),
        missing: eps_of(v.get("missing"), 100000),
        ep_info: pairs("epInfo").iter().filter_map(|x| Some(((x[0].as_i64()?, x[1].as_i64()?), (x[2].as_str()?.to_string(), x[3].as_str()?.to_string())))).collect(),
        season_size: pairs("seasonSize").iter().filter_map(|x| Some((x[0].as_i64()?, x[1].as_u64()? as usize))).collect(),
        absolute: pairs("absolute").iter().filter_map(|x| Some((x[0].as_i64()?, (x[1].as_i64()?, x[2].as_i64()?)))).collect(),
        total_seasons: v.get("totalSeasons").and_then(|x| x.as_i64()).unwrap_or(0),
        rels: vec![],
        seen: HashSet::new(),
        searched_eps: eps_of(v.get("searchedEps"), 100000).into_iter().collect(),
        searched_seasons: v.get("searchedSeasons").and_then(|x| x.as_array()).map(|a| a.iter().filter_map(|s| s.as_i64()).collect()).unwrap_or_default(),
        queries: v.get("queries").and_then(|x| x.as_array()).map(|a| a.iter().filter_map(|q| q.as_str().map(String::from)).collect()).unwrap_or_default(),
        filter: clean_filter(v.get("filter").unwrap_or(&Value::Null)),
        overrides: v.get("overrides").and_then(|x| x.as_array()).cloned().unwrap_or_default(),
        skip: eps_of(v.get("skip"), 100000).into_iter().collect(),
        specials: truthy(v.get("specials")),
        phase: s_of(&v, "phase"),
        progress: (0, 0, String::new()),
        error: String::new(),
        interrupted: false,
        busy_names: HashSet::new(),
        send: v.get("send").cloned().unwrap_or(Value::Null),
        cancel: Arc::new(AtomicBool::new(false)),
        updated: v.get("updated").and_then(|x| x.as_f64()).unwrap_or(0.0),
        cached: None,
    };
    for r in pairs("rels") {
        let vmap = r.get("v").and_then(|x| x.as_object()).cloned().unwrap_or_default();
        let title = vmap.get("title").and_then(|t| t.as_str()).unwrap_or("").to_lowercase();
        job.seen.insert((title, vmap.get("indexer").map(|x| x.to_string()).unwrap_or_default()));
        job.rels.push(Rel {
            v: vmap,
            url: None,
            term: s_of(&r, "term"),
            tier: r.get("tier").and_then(|x| x.as_u64()).unwrap_or(3) as u8,
            covers: eps_of(r.get("covers"), 100000),
            release_eps: r.get("eps").and_then(|x| x.as_u64()).unwrap_or(1) as usize,
            tags: serde_json::from_value(r.get("tags").cloned().unwrap_or(json!({}))).unwrap_or_default(),
            remux: truthy(r.get("remux")),
            kind_label: s_of(&r, "kind"),
        });
    }
    // a search or a send that was running when the server stopped: the plan is still there, the rest can continue
    if job.phase == "searching" || job.phase == "sending" {
        job.interrupted = true;
        job.phase = "ready".into();
    }
    let j = Arc::new(Mutex::new(job));
    jobs().lock().unwrap_or_else(|e| e.into_inner()).insert(id.to_string(), j.clone());
    Some(j)
}

fn find(app: &App, id: &str) -> Option<JobRef> {
    let hit = jobs().lock().unwrap_or_else(|e| e.into_inner()).get(id).cloned();
    hit.or_else(|| load(app, id))
}

/// The newest job for a show + person (in memory or on disk).
fn find_for_show(app: &App, owner: &str, show_id: &str, tmdb: i64) -> Option<JobRef> {
    let same = |j: &Job| j.owner == owner && ((!show_id.is_empty() && j.show_id == show_id) || (tmdb != 0 && j.tmdb == tmdb));
    let mem: Vec<JobRef> = jobs().lock().unwrap_or_else(|e| e.into_inner()).values().cloned().collect();
    let mut best: Option<(f64, JobRef)> = None;
    for j in mem {
        let g = lock(&j);
        if same(&g) && best.as_ref().map(|(t, _)| g.updated > *t).unwrap_or(true) {
            let t = g.updated;
            drop(g);
            best = Some((t, j));
        }
    }
    if best.is_none() {
        if let Ok(rd) = std::fs::read_dir(dir(app)) {
            for e in rd.flatten() {
                let name = e.file_name().to_string_lossy().trim_end_matches(".json").to_string();
                if jobs().lock().unwrap_or_else(|e| e.into_inner()).contains_key(&name) {
                    continue;
                }
                let v = read_json(&e.path());
                let owner_ok = v.get("owner").and_then(|x| x.as_str()) == Some(owner);
                let show_ok = (!show_id.is_empty() && v.get("showId").and_then(|x| x.as_str()) == Some(show_id)) || (tmdb != 0 && v.get("tmdb").and_then(|x| x.as_i64()) == Some(tmdb));
                let t = v.get("updated").and_then(|x| x.as_f64()).unwrap_or(0.0);
                if owner_ok && show_ok && best.as_ref().map(|(b, _)| t > *b).unwrap_or(true) {
                    if let Some(j) = load(app, &name) {
                        best = Some((t, j));
                    }
                }
            }
        }
    }
    best.map(|(_, j)| j)
}

// ---------------------------------------------------------------- searching
fn lead(job: &Job) -> String {
    if !job.search_title.is_empty() {
        return job.search_title.clone();
    }
    job.names.first().cloned().unwrap_or_default()
}

/// Run a list of search terms (2 at a time), adding what they find. Stops early when cancelled.
fn run_terms(app: &App, jr: &JobRef, terms: Vec<(String, Option<Ep>, Option<i64>)>, label: &str) {
    let cfg = read_json(&app.config);
    let (cancel, lead, titles) = {
        let mut g = lock(jr);
        g.progress.1 += terms.len();
        g.progress.2 = label.to_string();
        let lead = lead(&g);
        let mut titles = P::search_variants(&lead);
        if g.search_title.is_empty() {
            for alias in &g.names {
                for candidate in P::search_variants(alias) {
                    if titles.len() < 4 && !titles.iter().any(|title| title.eq_ignore_ascii_case(&candidate)) {
                        titles.push(candidate);
                    }
                }
            }
        }
        (g.cancel.clone(), lead, titles)
    };
    let queue = Arc::new(Mutex::new(terms.into_iter().collect::<std::collections::VecDeque<_>>()));
    let errors = Arc::new(Mutex::new(Vec::<String>::new()));
    let ok_count = Arc::new(Mutex::new(0usize));
    std::thread::scope(|sc| {
        for _ in 0..2 {
            let queue = queue.clone();
            let errors = errors.clone();
            let ok_count = ok_count.clone();
            let cancel = cancel.clone();
            let (cfg, lead, titles) = (&cfg, &lead, &titles);
            sc.spawn(move || loop {
                if cancel.load(Ordering::SeqCst) {
                    return;
                }
                let next = queue.lock().unwrap_or_else(|e| e.into_inner()).pop_front();
                let (term, ep, season) = match next {
                    Some(x) => x,
                    None => return,
                };
                let suffix = term.strip_prefix(lead.as_str()).unwrap_or("");
                let mut answered = false;
                for title in titles {
                    if cancel.load(Ordering::SeqCst) {
                        return;
                    }
                    let query = format!("{}{}", title, suffix);
                    if query.chars().count() > 240 {
                        continue;
                    }
                    let res = P::series_rows(cfg, &query);
                    let mut g = lock(jr);
                    g.queries.push(query.clone());
                    match res {
                        Ok(rows) => {
                            answered = true;
                            if absorb(&mut g, &query, rows, ep, season) {
                                break;
                            }
                        }
                        Err(PErr::Value(m)) | Err(PErr::Upstream(m)) => {
                            errors.lock().unwrap_or_else(|e| e.into_inner()).push(m);
                            // A service error (including rate limiting) isn't evidence that the spelling is wrong.
                            break;
                        }
                    }
                }
                let mut g = lock(jr);
                if answered {
                    *ok_count.lock().unwrap_or_else(|e| e.into_inner()) += 1;
                    if let Some(e) = ep {
                        g.searched_eps.insert(e);
                    }
                    if let Some(s) = season {
                        g.searched_seasons.insert(s);
                    }
                }
                g.progress.0 += 1;
                g.updated = now();
            });
        }
    });
    let errs = errors.lock().unwrap_or_else(|e| e.into_inner()).clone();
    if *ok_count.lock().unwrap_or_else(|e| e.into_inner()) == 0 {
        if let Some(e) = errs.first() {
            lock(jr).error = e.clone();
        }
    }
}

/// Single-episode searches for what no matching release covers yet (in seasons too sparse for a pack).
fn episode_terms(job: &Job) -> Vec<(String, Option<Ep>, Option<i64>)> {
    let lead = lead(job);
    let p = compute(job, false);
    let mut out = Vec::new();
    // what nothing covers yet, then what's only covered below what was asked (a pack in 720p when 4K was asked
    // for): a single-episode search may find the better copy
    let mut want: Vec<Ep> = p.unmatched.clone();
    want.extend(p.upgradeable.iter().cloned());
    want.sort();
    want.dedup();
    for e in want.iter().filter(|e| !job.searched_eps.contains(e)).take(MAX_EP_SEARCHES) {
        if e.0 == 0 {
            continue;
        }
        out.push((format!("{} S{:02}E{:02}", lead, e.0, e.1), Some(*e), None));
        if job.anime {
            if let Some((abs, _)) = job.absolute.iter().find(|(_, v)| *v == e) {
                out.push((format!("{} {:02}", lead, abs), Some(*e), None));
            }
        }
    }
    out
}

fn search_job(app: &Arc<App>, jr: JobRef, first: bool) {
    let app = app.clone();
    std::thread::spawn(move || {
        {
            let mut g = lock(&jr);
            g.phase = "searching".into();
            g.progress = (0, 0, String::new());
            g.error.clear();
            g.interrupted = false;
            g.cancel.store(false, Ordering::SeqCst);
            g.busy_names = crate::vpnguard::qbt_names(&app).unwrap_or_default().into_iter().collect();
        }
        if first {
            let terms: Vec<(String, Option<Ep>, Option<i64>)> = {
                let g = lock(&jr);
                let lead = lead(&g);
                let mut t = vec![(format!("{} complete", lead), None, None)];
                if g.total_seasons > 1 {
                    t.push((format!("{} S01-S{:02}", lead, g.total_seasons), None, None));
                }
                let seasons: BTreeSet<i64> = g.missing.iter().map(|e| e.0).filter(|s| !g.searched_seasons.contains(s)).collect();
                for s in seasons {
                    t.push((if s == 0 { format!("{} specials", lead) } else { format!("{} S{:02}", lead, s) }, None, Some(s)));
                }
                t
            };
            run_terms(&app, &jr, terms, "Looking for complete series and season packs");
        }
        let cancelled = lock(&jr).cancel.load(Ordering::SeqCst);
        add_busy_torrents(&mut lock(&jr));
        if !cancelled {
            let terms = episode_terms(&lock(&jr));
            if !terms.is_empty() {
                run_terms(&app, &jr, terms, "Searching single episodes");
            }
        }
        let mut g = lock(&jr);
        g.phase = if g.cancel.load(Ordering::SeqCst) { "cancelled".into() } else { "ready".into() };
        g.progress.2.clear();
        g.updated = now();
        g.cached = None;
        save(&app, &g);
    });
}

// ---------------------------------------------------------------- sending
fn send_job(app: &Arc<App>, jr: JobRef) {
    let app = app.clone();
    std::thread::spawn(move || {
        let (picks, cancel) = {
            let mut g = lock(&jr);
            let p = compute(&g, true);
            g.phase = "sending".into();
            g.cancel.store(false, Ordering::SeqCst);
            g.send = json!({"state": "sending", "sent": 0, "total": p.picks.len(), "failed": []});
            (p.picks.iter().map(|x| x.cand).collect::<Vec<_>>(), g.cancel.clone())
        };
        let cfg = read_json(&app.config);
        let qbt = crate::vpnguard::qbt_ready(&app);
        let (category, savepath) = crate::vpnguard::qbt_target(&app);
        let mut failed: Vec<Value> = Vec::new();
        let mut sent = 0usize;
        let mut batch_m: Vec<String> = Vec::new();
        let mut batch_t: Vec<(String, Vec<u8>)> = Vec::new();
        let mut batch_titles: Vec<String> = Vec::new();
        let flush = |bm: &mut Vec<String>, bt: &mut Vec<(String, Vec<u8>)>, titles: &mut Vec<String>, sent: &mut usize, failed: &mut Vec<Value>| {
            if bm.is_empty() && bt.is_empty() {
                return;
            }
            match crate::vpnguard::qbt_add(&app, bm, bt, &category, &savepath) {
                Ok(()) => *sent += titles.len(),
                Err(e) => failed.extend(titles.iter().map(|t| json!({"title": t, "error": e}))),
            }
            bm.clear();
            bt.clear();
            titles.clear();
        };
        for (n, i) in picks.iter().enumerate() {
            if cancel.load(Ordering::SeqCst) {
                break;
            }
            let (title, url, term) = {
                let g = lock(&jr);
                let r = &g.rels[*i];
                (r.v.get("title").and_then(|v| v.as_str()).unwrap_or("").to_string(), r.url.clone(), r.term.clone())
            };
            // after a restart the link isn't kept: find the same release again
            let url = url.or_else(|| {
                P::series_rows(&cfg, &term).ok()?.into_iter().find(|r| r.v.get("title").and_then(|v| v.as_str()) == Some(title.as_str()))
                    .and_then(|r| r.dl.or_else(|| r.v.get("magnet").and_then(|m| m.as_str()).filter(|m| !m.is_empty()).map(String::from)))
            });
            let url = match url {
                Some(u) => u,
                None => {
                    failed.push(json!({"title": title, "error": "This release isn't on your indexers any more. Search again."}));
                    continue;
                }
            };
            match P::fetch_link(&cfg, &url) {
                Ok(g) => {
                    if qbt {
                        match g {
                            P::Grabbed::Magnet(m) => batch_m.push(m),
                            P::Grabbed::Torrent(d) => batch_t.push((title.clone(), d)),
                        }
                        batch_titles.push(title.clone());
                        if batch_titles.len() >= 20 {
                            flush(&mut batch_m, &mut batch_t, &mut batch_titles, &mut sent, &mut failed);
                        }
                    } else {
                        match P::open_in_app(&app.data.join("torrents"), &g, &title) {
                            Ok(()) => sent += 1,
                            Err(PErr::Value(e)) | Err(PErr::Upstream(e)) => failed.push(json!({"title": title, "error": e})),
                        }
                        std::thread::sleep(Duration::from_millis(400));
                    }
                }
                Err(PErr::Value(e)) | Err(PErr::Upstream(e)) => failed.push(json!({"title": title, "error": e})),
            }
            let mut g = lock(&jr);
            g.send = json!({"state": "sending", "sent": sent, "total": picks.len(), "failed": failed, "at": n + 1});
        }
        flush(&mut batch_m, &mut batch_t, &mut batch_titles, &mut sent, &mut failed);
        let mut g = lock(&jr);
        let all_failed = sent == 0 && !failed.is_empty();
        g.send = json!({"state": if all_failed { "failed" } else { "done" }, "sent": sent, "total": picks.len(), "failed": failed, "via": if qbt { "qbittorrent" } else { "app" }});
        g.phase = if all_failed { "ready".into() } else { "done".into() };
        g.updated = now();
        save(&app, &g);
        if sent > 0 {
            let detail = format!("{} downloads for {} missing episodes", sent, g.missing.len());
            let _ = crate::activity::log("add", None, None, None, Some(g.show_id.as_str()), Some(g.title.as_str()), Some(detail.as_str()), None);
        }
    });
}

// ---------------------------------------------------------------- HTTP
fn owner_key(c: &crate::routes::Ctx) -> String {
    c.a.uid().map(|s| s.to_string()).unwrap_or_else(|| "local".into())
}

fn body(c: &crate::routes::Ctx) -> Result<Value, Resp> {
    let ctype = c.req.header("content-type").split(';').next().unwrap_or("").trim().to_lowercase();
    if c.req.body.len() > 256 * 1024 || ctype != "application/json" {
        return Err(Resp::error(400, "Expected a JSON request."));
    }
    let v: Value = serde_json::from_slice(&c.req.body).map_err(|_| Resp::error(400, "Expected a JSON request."))?;
    if !v.is_object() {
        return Err(Resp::error(400, "Expected a JSON request."));
    }
    Ok(v)
}

fn owned(c: &crate::routes::Ctx, j: &JobRef) -> bool {
    let g = lock(j);
    g.owner == owner_key(c) || c.settings_ok()
}

fn job_from(c: &crate::routes::Ctx, b: &Value) -> Result<JobRef, Resp> {
    let id = b.get("job").and_then(|v| v.as_str()).unwrap_or("");
    match find(c.app, id) {
        Some(j) if owned(c, &j) => Ok(j),
        _ => Err(Resp::error(404, "That plan isn't here any more. Start again.")),
    }
}

fn reply(c: &crate::routes::Ctx, j: &JobRef) -> Resp {
    let mut g = lock(j);
    Resp::json(&state(c.app, &mut g), 200)
}

pub fn endpoints(c: &crate::routes::Ctx) -> Option<Resp> {
    if !c.path.starts_with("/api/sercomp/") {
        return None;
    }
    if !P::search_allowed(c) || !P::can_grab_here(c) {
        return Some(Resp::error(403, "You can't add downloads to this server."));
    }
    let app_arc = match APP.get() {
        Some(a) => a.clone(),
        None => return Some(Resp::error(503, "Nimbus is still starting.")),
    };
    let app = c.app;
    if c.get() {
        return match c.path {
            "/api/sercomp/options" => Some(Resp::json(&json!({"labels": reltags::labels(), "packs": PACK_LABELS, "core": "rust"}), 200)),
            "/api/sercomp/job" => {
                let job = c.q("job");
                let j = if !job.is_empty() {
                    find(app, &job).filter(|j| owned(c, j))
                } else {
                    let show = c.q("id");
                    let tmdb: i64 = c.q("tmdb").parse().unwrap_or(0);
                    if show.is_empty() && tmdb == 0 {
                        return Some(Resp::error(400, "Which show?"));
                    }
                    find_for_show(app, &owner_key(c), &show, tmdb)
                };
                Some(match j {
                    Some(j) => reply(c, &j),
                    None => Resp::json(&json!({"job": null}), 200),
                })
            }
            _ => None,
        };
    }
    if !c.post() {
        return None;
    }
    if crate::util::readonly() {
        return Some(Resp::error(403, "Nimbus is running read-only."));
    }
    let b = match body(c) {
        Ok(b) => b,
        Err(r) => return Some(r),
    };
    match c.path {
        "/api/sercomp/start" => {
            let tid = b.get("id").and_then(|v| v.as_str()).unwrap_or("").chars().take(600).collect::<String>();
            let tmdb = match b.get("tmdb") {
                Some(Value::Number(n)) => n.to_string(),
                Some(Value::String(s)) => s.chars().take(12).collect(),
                _ => String::new(),
            };
            if tid.is_empty() && tmdb.is_empty() {
                return Some(Resp::error(400, "Which show?"));
            }
            if !truthy(read_json(&app.config).get("prowlarr_api_key")) {
                return Some(Resp::error(400, "Connect Prowlarr in Settings first."));
            }
            let specials = truthy(b.get("specials"));
            let search_title = b.get("searchTitle").and_then(Value::as_str).unwrap_or("").trim();
            if search_title.chars().count() > 200 || search_title.chars().any(char::is_control) {
                return Some(Resp::error(400, "Enter a search title of up to 200 characters."));
            }
            let owner = owner_key(c);
            // a search already running for this show: show that instead of starting another
            if let Some(j) = find_for_show(app, &owner, &tid, tmdb.parse().unwrap_or(0)) {
                let running = matches!(lock(&j).phase.as_str(), "searching" | "sending");
                if running {
                    return Some(reply(c, &j));
                }
            }
            let (show_id, mut facts) = match show_facts(app, &tid, &tmdb, specials) {
                Ok(x) => x,
                Err(PErr::Value(m)) => return Some(Resp::error(400, &m)),
                Err(PErr::Upstream(m)) => return Some(Resp::error(502, &m)),
            };
            if facts.missing.is_empty() {
                return Some(Resp::json(&json!({"job": null, "complete": true, "show": {"id": show_id, "title": facts.title}}), 200));
            }
            if !search_title.is_empty() && !facts.names.iter().any(|name| name.eq_ignore_ascii_case(search_title)) {
                facts.names.push(search_title.to_string());
            }
            let job = Job {
                id: crate::util::token_urlsafe(12).replace(['-', '_'], "x"),
                owner,
                show_id,
                tmdb: facts.tmdb,
                title: facts.title,
                year: facts.year,
                names: facts.names,
                search_title: search_title.to_string(),
                anime: facts.anime,
                missing: facts.missing,
                ep_info: facts.ep_info,
                season_size: facts.season_size,
                absolute: facts.absolute,
                total_seasons: facts.total_seasons,
                rels: vec![],
                seen: HashSet::new(),
                searched_eps: HashSet::new(),
                searched_seasons: HashSet::new(),
                queries: vec![],
                filter: clean_filter(b.get("filter").unwrap_or(&Value::Null)),
                overrides: vec![],
                skip: BTreeSet::new(),
                specials,
                phase: "searching".into(),
                progress: (0, 0, String::new()),
                error: String::new(),
                interrupted: false,
                busy_names: HashSet::new(),
                send: Value::Null,
                cancel: Arc::new(AtomicBool::new(false)),
                updated: now(),
                cached: None,
            };
            let id = job.id.clone();
            let jr = Arc::new(Mutex::new(job));
            jobs().lock().unwrap_or_else(|e| e.into_inner()).insert(id, jr.clone());
            save(app, &lock(&jr));
            search_job(&app_arc, jr.clone(), true);
            Some(reply(c, &jr))
        }
        "/api/sercomp/plan" => {
            let jr = match job_from(c, &b) {
                Ok(j) => j,
                Err(r) => return Some(r),
            };
            {
                let mut g = lock(&jr);
                if let Some(f) = b.get("filter") {
                    g.filter = clean_filter(f);
                }
                if let Some(o) = b.get("overrides").and_then(|v| v.as_array()) {
                    g.overrides = o.iter().take(50).filter(|x| x.is_object()).map(|x| json!({"eps": eps_of(x.get("eps"), 3000).iter().map(ep_json).collect::<Vec<_>>(), "filter": clean_filter(x.get("filter").unwrap_or(&Value::Null))})).collect();
                }
                if let Some(s) = b.get("skip") {
                    g.skip = eps_of(Some(s), 100000).into_iter().collect();
                }
                if g.phase == "done" || g.phase == "cancelled" {
                    g.phase = "ready".into();
                    g.send = Value::Null;
                }
                g.cached = None;
                g.updated = now();
                save(app, &g);
            }
            Some(reply(c, &jr))
        }
        "/api/sercomp/search" => {
            let jr = match job_from(c, &b) {
                Ok(j) => j,
                Err(r) => return Some(r),
            };
            if matches!(lock(&jr).phase.as_str(), "searching" | "sending") {
                return Some(reply(c, &jr));
            }
            // first-phase searches that never ran (interrupted job) run again too
            let first = {
                let g = lock(&jr);
                g.missing.iter().any(|e| !g.searched_seasons.contains(&e.0))
            };
            lock(&jr).phase = "searching".into();
            search_job(&app_arc, jr.clone(), first);
            Some(reply(c, &jr))
        }
        "/api/sercomp/cancel" => {
            let jr = match job_from(c, &b) {
                Ok(j) => j,
                Err(r) => return Some(r),
            };
            let g = lock(&jr);
            g.cancel.store(true, Ordering::SeqCst);
            if g.phase == "searching" || g.phase == "sending" {
                return Some(Resp::json(&json!({"job": g.id, "phase": "cancelling"}), 200));
            }
            let id = g.id.clone();
            drop(g);
            jobs().lock().unwrap_or_else(|e| e.into_inner()).remove(&id);
            let _ = std::fs::remove_file(dir(app).join(format!("{}.json", id)));
            Some(Resp::json(&json!({"job": null, "forgotten": true}), 200))
        }
        "/api/sercomp/send" => {
            let jr = match job_from(c, &b) {
                Ok(j) => j,
                Err(r) => return Some(r),
            };
            {
                let g = lock(&jr);
                if g.phase != "ready" {
                    return Some(Resp::error(409, if g.phase == "searching" { "Still searching. Wait for the plan, then add it." } else { "This plan was already added." }));
                }
                if compute(&g, true).picks.is_empty() {
                    return Some(Resp::error(400, "Nothing to add: no release matches your filters yet."));
                }
            }
            if !crate::vpnguard::allow_grab(app, b.get("anyway") == Some(&Value::Bool(true))) {
                return Some(Resp::json(&json!({"error": "Your VPN isn't connected.", "vpn": true}), 409));
            }
            send_job(&app_arc, jr.clone());
            // let the thread flip the phase so the answer already says "sending"
            std::thread::sleep(Duration::from_millis(50));
            Some(reply(c, &jr))
        }
        _ => None,
    }
}
