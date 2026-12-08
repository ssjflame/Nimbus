//! Season layouts for shows TMDB numbers differently from how they're released.
//!
//! TMDB sometimes files a long anime (Re:Zero, One Piece arcs, ...) as ONE giant season, while releases and every
//! other app use real seasons. TMDB keeps those real seasons as an "episode group" (types 7 TV / 6 Production /
//! 1 Original air date). When a show's default list is a single long season, or the owner picked a layout in the
//! title's ⋯ menu, every `/tv/{id}` and `/tv/{id}/season/{n}` answer from the TMDB cache is rewritten to that
//! layout, so the details page, season pills, missing episodes, Complete the series, Get and Prowlarr searches
//! all see the same seasons. The library then maps absolute-numbered files ("Re Zero - 45.mkv" lands in season 1
//! as episode 45) onto those seasons with the per-season episode counts kept in data/season_counts.json.
//!
//!   GET  /api/seasonlayout?id=<tmdb tv id>   {current, auto, options:[{id, name, seasons}]}
//!   POST /api/seasonlayout {id, layout: "auto"|"tmdb"|<group id>}   (people who may edit the library)
//!
//! Overrides live in data/season_layouts.json ({"<tv id>": "tmdb"|"<group id>"}).

use crate::http::Resp;
use crate::routes::Ctx;
use crate::tmdb::Tmdb;
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};

const GROUPS_TTL: f64 = 3.0 * 86400.0;
/// one regular season at least this long is treated as TMDB lumping several seasons together
const GIANT_SEASON: i64 = 30;

fn overrides_path(data: &Path) -> PathBuf {
    data.join("season_layouts.json")
}
fn counts_path(data: &Path) -> PathBuf {
    data.join("season_counts.json")
}

fn overrides(data: &Path) -> Map<String, Value> {
    crate::util::read_json(&overrides_path(data)).as_object().cloned().unwrap_or_default()
}

fn regular_seasons(show: &Value) -> Vec<(i64, i64)> {
    let mut v: Vec<(i64, i64)> = show
        .get("seasons")
        .and_then(|s| s.as_array())
        .map(|a| {
            a.iter()
                .filter_map(|s| Some((s.get("season_number")?.as_i64()?, s.get("episode_count").and_then(|c| c.as_i64()).unwrap_or(0))))
                .filter(|(n, _)| *n > 0)
                .collect()
        })
        .unwrap_or_default();
    v.sort();
    v
}

/// Pick the episode group that best splits a show into seasons: TV first, then Production, then air date,
/// then anything named like seasons. Groups with a single season don't help.
pub fn best_group(list: &Value, total: i64) -> Option<String> {
    let mut best: Option<(i64, i64, String)> = None;
    for g in list.get("results").and_then(|r| r.as_array()).into_iter().flatten() {
        let id = match g.get("id").and_then(|v| v.as_str()) {
            Some(s) if !s.is_empty() => s.to_string(),
            _ => continue,
        };
        let groups = g.get("group_count").and_then(|v| v.as_i64()).unwrap_or(0);
        if groups < 2 {
            continue;
        }
        let ty = g.get("type").and_then(|v| v.as_i64()).unwrap_or(0);
        let name = g.get("name").and_then(|v| v.as_str()).unwrap_or("").to_lowercase();
        // TMDB types: 1 original air date, 2 absolute, 3 DVD, 4 digital, 5 story arc, 6 production, 7 TV.
        // Re:Zero's real seasons are filed as a Digital/DVD group on TMDB, so those count too.
        let mut score = match ty {
            7 => 40,
            6 => 30,
            1 => 25,
            4 => 22,
            3 => 20,
            _ => 5,
        };
        if name.contains("season") {
            score += 15;
        }
        if name.contains("absolute") || ty == 2 || name.contains("arc") || ty == 5 || name.contains("director") || name.contains("recap") {
            score -= 50;
        }
        if score <= 0 {
            continue;
        }
        let eps = g.get("episode_count").and_then(|v| v.as_i64()).unwrap_or(0);
        // a grouping that leaves out most episodes (a "best of", one cour) isn't the show's season layout
        if total > 0 && eps > 0 && eps * 10 < total * 7 {
            continue;
        }
        let miss = if total > 0 { (eps - total).abs() } else { 0 };
        let key = (score, -miss, id);
        if best.as_ref().map(|b| (key.0, key.1) > (b.0, b.1)).unwrap_or(true) {
            best = Some(key);
        }
    }
    best.map(|b| b.2)
}

/// A group's seasons in order: (season number, name, episodes as JSON episode objects, already renumbered).
pub fn group_seasons(detail: &Value) -> Vec<(i64, String, Vec<Value>)> {
    let mut groups: Vec<&Value> = detail.get("groups").and_then(|g| g.as_array()).map(|a| a.iter().collect()).unwrap_or_default();
    groups.sort_by_key(|g| g.get("order").and_then(|v| v.as_i64()).unwrap_or(0));
    let mut out = vec![];
    let mut next = 1;
    for g in groups {
        let name = g.get("name").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let special = name.to_lowercase().contains("special") || name.to_lowercase().contains("extra");
        let sn = if special { 0 } else { next };
        let mut eps: Vec<Value> = g.get("episodes").and_then(|e| e.as_array()).cloned().unwrap_or_default();
        eps.sort_by_key(|e| e.get("order").and_then(|v| v.as_i64()).unwrap_or(0));
        let eps: Vec<Value> = eps
            .into_iter()
            .enumerate()
            .map(|(i, mut e)| {
                let (ts, te) = (e.get("season_number").cloned().unwrap_or(Value::Null), e.get("episode_number").cloned().unwrap_or(Value::Null));
                if let Some(o) = e.as_object_mut() {
                    o.insert("tmdbSeason".into(), ts);
                    o.insert("tmdbEpisode".into(), te);
                    o.insert("season_number".into(), json!(sn));
                    o.insert("episode_number".into(), json!(i as i64 + 1));
                    o.remove("order");
                }
                e
            })
            .collect();
        if eps.is_empty() {
            continue;
        }
        if !special {
            next += 1;
        }
        out.push((sn, name, eps));
    }
    out
}

/// The group a show uses right now: the owner's pick, else automatic (only for one giant season).
fn chosen_group(t: &Arc<Tmdb>, id: i64, raw_show: &Value) -> Option<String> {
    match overrides(&t.data_dir()).get(&id.to_string()).and_then(|v| v.as_str()) {
        Some("tmdb") => return None,
        Some(g) if g != "auto" && !g.is_empty() => return Some(g.to_string()),
        _ => {}
    }
    let regular = regular_seasons(raw_show);
    let giant = regular.len() == 1 && regular[0].1 >= GIANT_SEASON;
    if !giant {
        return None;
    }
    let list = t.cached_arc_raw(&format!("/tv/{}/episode_groups", id), &[], GROUPS_TTL).ok()?;
    best_group(&list, regular[0].1)
}

fn group_detail(t: &Arc<Tmdb>, gid: &str) -> Option<Arc<Value>> {
    if gid.is_empty() || !gid.bytes().all(|b| b.is_ascii_alphanumeric()) {
        return None;
    }
    t.cached_arc_raw(&format!("/tv/episode_group/{}", gid), &[], GROUPS_TTL).ok()
}

static COUNTS: OnceLock<Mutex<HashMap<String, Vec<i64>>>> = OnceLock::new();

/// Remember a show's per-season episode counts for the library (written only when they change).
fn note_counts(data: &Path, id: i64, counts: Vec<i64>) {
    let m = COUNTS.get_or_init(|| {
        let file = crate::util::read_json(&counts_path(data));
        let map = file
            .as_object()
            .map(|o| o.iter().map(|(k, v)| (k.clone(), v.as_array().map(|a| a.iter().filter_map(|x| x.as_i64()).collect()).unwrap_or_default())).collect())
            .unwrap_or_default();
        Mutex::new(map)
    });
    let mut g = m.lock().unwrap_or_else(|e| e.into_inner());
    let k = id.to_string();
    if g.get(&k) == Some(&counts) {
        return;
    }
    g.insert(k, counts);
    let snapshot: Map<String, Value> = g.iter().map(|(k, v)| (k.clone(), json!(v))).collect();
    drop(g);
    let _ = crate::util::write_json(&counts_path(data), &Value::Object(snapshot));
}

fn tv_path(path: &str) -> Option<(i64, Option<i64>)> {
    let rest = path.strip_prefix("/tv/")?;
    let mut parts = rest.split('/');
    let id: i64 = parts.next()?.parse().ok()?;
    match (parts.next(), parts.next(), parts.next()) {
        (None, _, _) => Some((id, None)),
        (Some("season"), Some(n), None) => Some((id, Some(n.parse().ok()?))),
        _ => None,
    }
}

/// Called by the TMDB cache for every answer: Some(rewritten) for `/tv/{id}` and `/tv/{id}/season/{n}` of a show
/// using an episode-group layout; None leaves the answer as TMDB sent it.
pub fn rewrite(t: &Arc<Tmdb>, path: &str, params: &[(String, Value)], v: &Value) -> Option<Value> {
    let (id, season) = tv_path(path)?;
    let raw_show: Arc<Value> = if season.is_none() {
        Arc::new(v.clone())
    } else {
        t.cached_arc_raw(&format!("/tv/{}", id), &[], 12.0 * 3600.0).ok()?
    };
    let gid = chosen_group(t, id, &raw_show);
    let gid = match gid {
        Some(g) => g,
        None => {
            if season.is_none() {
                note_counts(&t.data_dir(), id, regular_seasons(v).into_iter().map(|x| x.1).collect());
            }
            return None;
        }
    };
    let detail = group_detail(t, &gid)?;
    let seasons = group_seasons(&detail);
    if seasons.iter().filter(|s| s.0 > 0).count() < 2 {
        return None;
    }
    let _ = params;
    match season {
        None => {
            let mut out = v.clone();
            let poster = v.get("poster_path").cloned().unwrap_or(Value::Null);
            let originals: Vec<Value> = v.get("seasons").and_then(|s| s.as_array()).cloned().unwrap_or_default();
            let list: Vec<Value> = seasons
                .iter()
                .map(|(sn, name, eps)| {
                    let air = eps.first().and_then(|e| e.get("air_date")).cloned().unwrap_or(Value::Null);
                    let orig = originals.iter().find(|o| o.get("season_number").and_then(|x| x.as_i64()) == Some(*sn));
                    let label = if name.trim().is_empty() || name.to_lowercase().starts_with("season") { format!("Season {}", sn) } else { name.clone() };
                    json!({"season_number": sn, "name": if *sn == 0 { "Specials".to_string() } else { label },
                           "episode_count": eps.len(), "air_date": air, "id": json!(format!("{}-{}", gid, sn)),
                           "poster_path": orig.and_then(|o| o.get("poster_path").cloned()).unwrap_or_else(|| poster.clone()),
                           "overview": ""})
                })
                .collect();
            let regular: Vec<i64> = seasons.iter().filter(|s| s.0 > 0).map(|s| s.2.len() as i64).collect();
            if let Some(o) = out.as_object_mut() {
                o.insert("number_of_seasons".into(), json!(regular.len()));
                o.insert("number_of_episodes".into(), json!(regular.iter().sum::<i64>()));
                o.insert("seasons".into(), json!(list));
                o.insert("nimbusLayout".into(), json!({"group": gid, "name": detail.get("name").cloned().unwrap_or(Value::Null)}));
            }
            note_counts(&t.data_dir(), id, regular);
            Some(out)
        }
        Some(n) => {
            let (sn, name, eps) = seasons.into_iter().find(|s| s.0 == n)?;
            let air = eps.first().and_then(|e| e.get("air_date")).cloned().unwrap_or(Value::Null);
            Some(json!({"season_number": sn, "name": if sn == 0 { "Specials".to_string() } else { format!("Season {}", sn) },
                        "_group_name": name, "air_date": air, "episodes": eps, "id": format!("{}-{}", gid, sn), "overview": ""}))
        }
    }
}

/// Library side: map absolute-numbered episodes ("S01E45" when season 1 has 25) onto real seasons.
/// `counts` = episodes per regular season, in order.
pub fn map_absolute(counts: &[i64], season: i64, episode: i64) -> Option<(i64, i64)> {
    if season != 1 || counts.len() < 2 || counts.iter().any(|c| *c <= 0) || episode <= counts[0] {
        return None;
    }
    let mut left = episode;
    for (i, c) in counts.iter().enumerate() {
        if left <= *c {
            return Some((i as i64 + 1, left));
        }
        left -= c;
    }
    None
}

/// Per-show season counts the library uses (from data/season_counts.json).
pub fn library_counts(data: &Path) -> HashMap<String, Vec<i64>> {
    crate::util::read_json(&counts_path(data))
        .as_object()
        .map(|o| o.iter().map(|(k, v)| (k.clone(), v.as_array().map(|a| a.iter().filter_map(|x| x.as_i64()).collect()).unwrap_or_default())).collect())
        .unwrap_or_default()
}

/// Rewrite a merged library show in place: absolute episodes onto real seasons, then its "seasons" list.
pub fn apply_to_title(t: &mut Value, counts: &HashMap<String, Vec<i64>>) {
    if t.get("type").and_then(|v| v.as_str()) != Some("show") {
        return;
    }
    let id = match t.get("tmdbId") {
        Some(Value::Number(n)) => n.to_string(),
        Some(Value::String(s)) if !s.is_empty() => s.clone(),
        _ => return,
    };
    let c = match counts.get(&id) {
        Some(c) if c.len() >= 2 => c,
        _ => return,
    };
    let mut changed = false;
    if let Some(eps) = t.get_mut("episodes").and_then(|e| e.as_array_mut()) {
        for e in eps.iter_mut() {
            let (s, n) = match (e.get("season").and_then(|v| v.as_i64()), e.get("episode").and_then(|v| v.as_i64())) {
                (Some(s), Some(n)) => (s, n),
                _ => continue,
            };
            if let Some((ns, nn)) = map_absolute(c, s, n) {
                let end = e.get("episodeEnd").and_then(|v| v.as_i64());
                e["season"] = json!(ns);
                e["episode"] = json!(nn);
                e["absolute"] = json!(n);
                if let Some(end) = end {
                    e["episodeEnd"] = json!(nn + (end - n));
                }
                changed = true;
            }
        }
        if changed {
            eps.sort_by(|a, b| (a["season"].as_i64(), a["episode"].as_i64()).cmp(&(b["season"].as_i64(), b["episode"].as_i64())));
        }
    }
    if changed {
        let mut seasons: Vec<i64> = t["episodes"].as_array().map(|a| a.iter().filter_map(|e| e["season"].as_i64()).collect()).unwrap_or_default();
        seasons.sort();
        seasons.dedup();
        t["seasons"] = json!(seasons);
    }
}

// ---------------------------------------------------------------- the ⋯ menu

fn options(c: &Ctx, id: i64) -> Value {
    let t = &c.app.cat.tmdb;
    let raw = t.cached_arc_raw(&format!("/tv/{}", id), &[], 12.0 * 3600.0).ok();
    let regular = raw.as_ref().map(|r| regular_seasons(r)).unwrap_or_default();
    let mut opts = vec![json!({"id": "tmdb", "name": "TMDB default", "seasons": regular.len()})];
    if let Ok(list) = t.cached_arc_raw(&format!("/tv/{}/episode_groups", id), &[], GROUPS_TTL) {
        for g in list.get("results").and_then(|r| r.as_array()).into_iter().flatten() {
            if g.get("group_count").and_then(|v| v.as_i64()).unwrap_or(0) < 2 {
                continue;
            }
            opts.push(json!({"id": g["id"], "name": g["name"], "seasons": g["group_count"], "episodes": g["episode_count"]}));
        }
    }
    let current = overrides(&t.data_dir()).get(&id.to_string()).and_then(|v| v.as_str()).unwrap_or("auto").to_string();
    let auto = raw.as_ref().and_then(|r| {
        let giant = regular.len() == 1 && regular[0].1 >= GIANT_SEASON;
        if !giant {
            return None;
        }
        let list = t.cached_arc_raw(&format!("/tv/{}/episode_groups", id), &[], GROUPS_TTL).ok()?;
        let _ = r;
        best_group(&list, regular[0].1)
    });
    json!({"id": id, "current": current, "auto": auto.unwrap_or_else(|| "tmdb".into()), "options": opts, "canChange": c.can_manage})
}

pub fn endpoints(c: &Ctx) -> Option<Resp> {
    if c.path != "/api/seasonlayout" {
        return None;
    }
    if c.get() {
        let id: i64 = match c.q("id").trim().parse() {
            Ok(n) if n > 0 => n,
            _ => return Some(Resp::error(400, "Which show?")),
        };
        return Some(Resp::json(&options(c, id), 200));
    }
    if c.post() {
        if !c.can_manage {
            return Some(Resp::error(403, "Only people who can edit the library can change a show's seasons."));
        }
        let body = match c.body(2048) {
            Ok(v) => v,
            Err(_) => return Some(Resp::error(400, "Send {id, layout} as JSON.")),
        };
        let id = match body.get("id").and_then(|v| v.as_i64().or_else(|| v.as_str().and_then(|s| s.parse().ok()))) {
            Some(n) if n > 0 => n,
            _ => return Some(Resp::error(400, "Which show?")),
        };
        let layout = body.get("layout").and_then(|v| v.as_str()).unwrap_or("auto").to_string();
        if !(layout == "auto" || layout == "tmdb" || (layout.len() <= 40 && layout.bytes().all(|b| b.is_ascii_alphanumeric()))) {
            return Some(Resp::error(400, "That isn't a season layout."));
        }
        let data = c.app.cat.tmdb.data_dir();
        let mut o = overrides(&data);
        if layout == "auto" {
            o.remove(&id.to_string());
        } else {
            o.insert(id.to_string(), json!(layout));
        }
        if crate::util::write_json(&overrides_path(&data), &Value::Object(o)).is_err() {
            return Some(Resp::error(500, "Couldn't save that."));
        }
        // work out the new per-season counts now (the library maps absolute episodes with them), then rebuild the library
        let _ = c.app.cat.tmdb.cached_arc(&format!("/tv/{}", id), &[], 12.0 * 3600.0);
        c.app.lib.invalidate();
        return Some(Resp::json(&options(c, id), 200));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn absolute_numbers_map_onto_real_seasons() {
        let c = [25, 25, 16];
        assert_eq!(map_absolute(&c, 1, 10), None);
        assert_eq!(map_absolute(&c, 1, 26), Some((2, 1)));
        assert_eq!(map_absolute(&c, 1, 50), Some((2, 25)));
        assert_eq!(map_absolute(&c, 1, 51), Some((3, 1)));
        assert_eq!(map_absolute(&c, 1, 99), None);
        assert_eq!(map_absolute(&c, 2, 30), None);
        assert_eq!(map_absolute(&[66], 1, 45), None);
    }

    #[test]
    fn picks_the_tv_seasons_group() {
        let list = json!({"results": [
            {"id": "abs1", "name": "Absolute", "type": 2, "group_count": 1, "episode_count": 66},
            {"id": "arc1", "name": "Story arcs", "type": 5, "group_count": 6, "episode_count": 66},
            {"id": "prod", "name": "Production", "type": 6, "group_count": 3, "episode_count": 66},
            {"id": "tv01", "name": "Seasons", "type": 7, "group_count": 3, "episode_count": 66}
        ]});
        assert_eq!(best_group(&list, 66).as_deref(), Some("tv01"));
        assert_eq!(best_group(&json!({"results": []}), 66), None);
    }

    #[test]
    fn digital_and_dvd_season_groups_count_partial_ones_dont() {
        // Re:Zero-like: TMDB keeps the real seasons as a Digital group; a director's cut and a one-cour pick don't count
        let list = json!({"results": [
            {"id": "dcut", "name": "Director's Cut", "type": 4, "group_count": 2, "episode_count": 85},
            {"id": "cour", "name": "Season 1 only", "type": 3, "group_count": 2, "episode_count": 25},
            {"id": "digi", "name": "Digital", "type": 4, "group_count": 5, "episode_count": 85}
        ]});
        assert_eq!(best_group(&list, 85).as_deref(), Some("digi"));
        let dvd = json!({"results": [{"id": "dvd1", "name": "DVD", "type": 3, "group_count": 3, "episode_count": 66}]});
        assert_eq!(best_group(&dvd, 66).as_deref(), Some("dvd1"));
    }

    #[test]
    fn group_seasons_renumber_and_keep_tmdb_numbers() {
        let detail = json!({"groups": [
            {"name": "Season 2", "order": 2, "episodes": [{"season_number": 1, "episode_number": 27, "order": 1}, {"season_number": 1, "episode_number": 26, "order": 0}]},
            {"name": "Specials", "order": 0, "episodes": [{"season_number": 0, "episode_number": 1, "order": 0}]},
            {"name": "Season 1", "order": 1, "episodes": [{"season_number": 1, "episode_number": 1, "order": 0}]}
        ]});
        let s = group_seasons(&detail);
        assert_eq!(s.iter().map(|x| x.0).collect::<Vec<_>>(), vec![0, 1, 2]);
        let s2 = &s[2].2;
        assert_eq!(s2[0]["episode_number"], json!(1));
        assert_eq!(s2[0]["tmdbEpisode"], json!(26));
        assert_eq!(s2[1]["season_number"], json!(2));
    }

    #[test]
    fn library_titles_are_remapped() {
        let mut counts = HashMap::new();
        counts.insert("65942".to_string(), vec![25, 25, 16]);
        let mut t = json!({"type": "show", "tmdbId": 65942, "seasons": [1],
            "episodes": [{"season": 1, "episode": 3}, {"season": 1, "episode": 45}, {"season": 1, "episode": 60}]});
        apply_to_title(&mut t, &counts);
        assert_eq!(t["seasons"], json!([1, 2, 3]));
        assert_eq!(t["episodes"][1]["season"], json!(2));
        assert_eq!(t["episodes"][1]["episode"], json!(20));
        assert_eq!(t["episodes"][2]["season"], json!(3));
        assert_eq!(t["episodes"][2]["absolute"], json!(60));
    }
}
