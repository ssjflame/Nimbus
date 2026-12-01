//! What the Python server layers on top of the library scan in `/api/library`, from caches only (no network):
//! `library_meta` in server.py — ageRating / descriptors / tags (or tagsPending) / runtime / season and episode counts.
//! Not here yet: the TMDB / fanart art fields (`library_art`: cardImage, backdrops, logos …) and `hd` (ffprobe cache).
use crate::catalog::{cert_norm, moods_for, Catalog};
use serde_json::{json, Map, Value};
use std::collections::HashSet;
use std::sync::Arc;

fn truthy(v: Option<&Value>) -> bool {
    crate::util::truthy(v)
}

/// (kind, tmdb id) of a library title that is linked to TMDB
fn tmdb_of(t: &Value) -> Option<(String, i64)> {
    let id = t.get("tmdbId")?;
    let tid = id.as_i64().or_else(|| id.as_str().and_then(|s| s.trim().parse().ok()))?;
    if tid == 0 {
        return None;
    }
    Some((if t["type"] == "show" { "show".to_string() } else { "movie".to_string() }, tid))
}

pub fn library_meta(cat: &Catalog, t: &Value) -> Map<String, Value> {
    let is_show = t["type"] == "show";
    let linked = tmdb_of(t);
    let mut out = match &linked {
        Some((kind, tid)) => cat.meta_fields(kind, *tid),
        None => Map::new(),
    };
    if !truthy(out.get("ageRating")) && truthy(t.get("maturity")) {
        // the title's own certificate (info.json, usually GB)
        let own = crate::util::py_str(t.get("maturity"));
        if let Some(c) = cert_norm(&own, "GB", is_show).or_else(|| cert_norm(&own, "US", is_show)) {
            out.insert("ageRating".into(), json!({"cert": c, "system": "GB", "source": "library", "original": t["maturity"]}));
        }
    }
    out.entry("ageRating".to_string()).or_insert(Value::Null);
    out.entry("descriptors".to_string()).or_insert(json!([]));
    if !out.contains_key("tags") {
        if linked.is_some() || truthy(t.get("tmdbId")) {
            out.insert("tagsPending".into(), json!(true)); // warmed in the background with the rest of the meta
        } else {
            // not linked to TMDB: genres are all we'll ever have
            let genres: Vec<String> = t["genres"].as_array().map(|a| a.iter().filter_map(|g| g.as_str().map(|s| s.to_string())).collect()).unwrap_or_default();
            out.insert("tags".into(), json!(moods_for(&[], &genres)));
        }
    }
    if is_show {
        let empty = vec![];
        let eps = t["episodes"].as_array().unwrap_or(&empty);
        if !eps.is_empty() {
            // what's actually in the folder
            let seasons: HashSet<String> = eps.iter().map(|e| e.get("season").map(|s| s.to_string()).unwrap_or_else(|| "null".into())).collect();
            out.insert("localSeasonsCount".into(), json!(seasons.len()));
            out.insert("localEpisodesCount".into(), json!(eps.len()));
            out.entry("seasonsCount".to_string()).or_insert(json!(seasons.len()));
            out.entry("episodesCount".to_string()).or_insert(json!(eps.len()));
        }
    } else if truthy(t.get("runtime")) {
        out.insert("runtime".into(), t["runtime"].clone());
    }
    out
}

/// Add the cached meta to every title of a scan, queue what is missing (library titles jump the queue) and
/// return how many look-ups are still waiting ("ratingPending").
pub fn layer(cat: &Arc<Catalog>, lib: &mut Value) -> usize {
    let mut warm: Vec<(String, i64)> = vec![];
    if let Some(titles) = lib.get_mut("titles").and_then(|t| t.as_array_mut()) {
        for t in titles.iter_mut() {
            let extra = library_meta(cat, t);
            if let Some((kind, tid)) = tmdb_of(t) {
                if !cat.meta_complete(&kind, tid) {
                    warm.push((kind, tid));
                }
            }
            if let Some(o) = t.as_object_mut() {
                for (k, v) in extra {
                    o.insert(k, v);
                }
            }
        }
    }
    cat.warm_meta(&warm, true);
    cat.meta_pending()
}
