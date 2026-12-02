//! The details window, trailers, collection neighbours and the hero list, ported from server/server.py.
use super::{garr, get_or, getd, getn, gi, gs, keyword_names, meta_from_details, params_of, title_tags, today_str, with_param, CErr, CRes, Catalog};
use crate::util::{now, read_json, truthy, write_json};
use serde_json::{json, Map, Value};
use std::collections::HashSet;
use std::sync::Arc;

fn lang_name(code: &str) -> String {
    let n = match code {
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
        other => other,
    };
    n.to_string()
}

fn video_type_rank(t: &str) -> i64 {
    match t {
        "Trailer" => 0,
        "Teaser" => 1,
        "Clip" => 2,
        "Featurette" => 3,
        _ => 4,
    }
}

/// YouTube only; official Trailer > Teaser > Clip > Featurette > other; English, then original language, then any.
fn rank_videos(vids: &[Value], orig: &str) -> Vec<Value> {
    let mut v: Vec<Value> = vids.iter().filter(|x| gs(x, "site") == "YouTube" && truthy(x.get("key"))).cloned().collect();
    let lang_rank = |x: &Value| -> i64 {
        match x.get("iso_639_1").and_then(|l| l.as_str()) {
            Some("en") => 0,
            None | Some("") | Some("xx") => 1,
            Some(l) if !orig.is_empty() && l == orig => 1,
            _ => 2,
        }
    };
    v.sort_by_key(|x| (video_type_rank(gs(x, "type")), !truthy(x.get("official")), lang_rank(x), -gi(x, "size").unwrap_or(0)));
    v
}

fn bad_int(s: &str) -> CErr {
    CErr::Msg(format!("invalid literal for int() with base 10: '{}'", s))
}

impl Catalog {
    pub fn maturity_of(&self, d: &Value, is_show: bool) -> String {
        let mut rs: Vec<(String, String)> = vec![];
        if is_show {
            let results = match d.get("content_ratings").and_then(|c| c.get("results")).and_then(|r| r.as_array()) {
                Some(r) => r,
                None => return String::new(),
            };
            for r in results {
                match (r.get("iso_3166_1").and_then(|x| x.as_str()), r.get("rating").and_then(|x| x.as_str())) {
                    (Some(c), Some(rt)) => rs.push((c.to_string(), rt.to_string())),
                    _ => return String::new(),
                }
            }
        } else {
            let results = match d.get("release_dates").and_then(|c| c.get("results")).and_then(|r| r.as_array()) {
                Some(r) => r,
                None => return String::new(),
            };
            for r in results {
                let certs: Vec<&str> = garr(r, "release_dates").iter().filter(|x| truthy(x.get("certification"))).map(|x| gs(x, "certification")).collect();
                if let Some(c) = certs.first() {
                    rs.push((gs(r, "iso_3166_1").to_string(), c.to_string()));
                }
            }
        }
        let find = |c: &str| rs.iter().rev().find(|(k, _)| k == c).map(|(_, v)| v.clone()).filter(|v| !v.is_empty());
        find(&self.region).or_else(|| find("GB")).or_else(|| find("US")).unwrap_or_default()
    }

    /// Up to 6 YouTube keys, best first.
    pub fn trailer_candidates(self: &Arc<Self>, k: &str, tid: i64, d: &Value) -> Vec<String> {
        let orig = gs(d, "original_language").to_string();
        let mut pool: Vec<Value> = garr(d.get("videos").unwrap_or(&Value::Null), "results").to_vec();
        let fetch = |path: &str, langs: &str| -> Vec<Value> {
            let params = if !langs.is_empty() { json!({"include_video_language": langs}) } else { json!({"language": ""}) };
            match self.tca(path, &params, 3.0 * 86400.0) {
                Ok(v) => garr(&v, "results").to_vec(),
                Err(_) => vec![],
            }
        };
        let langs: String = ["en", "null", orig.as_str()].iter().filter(|x| !x.is_empty()).cloned().collect::<Vec<_>>().join(",");
        if rank_videos(&pool, &orig).len() < 3 {
            let path = format!("/{}/{}/videos", k, tid);
            let vp = json!({"include_video_language": langs});
            if !rank_videos(&pool, &orig).is_empty() && !self.tmdb.has(&path, &params_of(&vp)) {
                // one or two trailers are enough to open the details window now; the wider list is fetched for next time
                self.tmdb.prefetch(&path, &params_of(&vp));
            } else {
                pool.extend(fetch(&path, &langs));
            }
        }
        if rank_videos(&pool, &orig).is_empty() {
            pool.extend(fetch(&format!("/{}/{}/videos", k, tid), "")); // any language at all
        }
        if rank_videos(&pool, &orig).is_empty() && k == "tv" {
            let seasons: Vec<i64> = garr(d, "seasons").iter().map(|x| gi(x, "season_number").unwrap_or(0)).filter(|n| *n > 0).collect();
            let mut tries: Vec<i64> = vec![];
            if let Some(m) = seasons.iter().max() {
                tries.push(*m);
            }
            if seasons.last() != Some(&1) {
                tries.push(1);
            }
            for sn in tries {
                pool.extend(fetch(&format!("/tv/{}/season/{}/videos", tid, sn), &langs));
                if !rank_videos(&pool, &orig).is_empty() {
                    break;
                }
            }
        }
        let mut out: Vec<String> = vec![];
        for v in rank_videos(&pool, &orig) {
            let key = gs(&v, "key").to_string();
            if !out.contains(&key) {
                out.push(key);
            }
        }
        out.truncate(6);
        out
    }

    /// {id, name, index, total, prev, next} for a film in a TMDB collection, ordered by release date, or null.
    fn collection_neighbours(self: &Arc<Self>, d: &Value, tid: i64) -> CRes<Value> {
        let bc = match d.get("belongs_to_collection") {
            Some(b) if b.is_object() && gi(b, "id").unwrap_or(0) != 0 => b,
            _ => return Ok(Value::Null),
        };
        let cid = gi(bc, "id").unwrap_or(0);
        let c = self.tc(&format!("/collection/{}", cid), &Value::Null, 7.0 * 86400.0)?;
        let mut seen: HashSet<i64> = HashSet::new();
        let mut uniq: Vec<&Value> = vec![];
        for x in garr(&c, "parts") {
            let id = match gi(x, "id").filter(|i| x.is_object() && *i != 0) {
                Some(i) => i,
                None => continue,
            };
            if !(truthy(x.get("release_date")) || id == tid) {
                continue;
            }
            if seen.insert(id) {
                uniq.push(x);
            }
        }
        uniq.sort_by_key(|x| (if truthy(x.get("release_date")) { gs(x, "release_date").to_string() } else { "9999-99-99".to_string() }, gi(x, "id").unwrap_or(0)));
        let idx = match uniq.iter().position(|x| gi(x, "id") == Some(tid)) {
            Some(i) if uniq.len() >= 2 => i,
            _ => return Ok(Value::Null),
        };
        let today = today_str();
        let one = |x: &Value| -> Value {
            let mut item = x.clone();
            item["media_type"] = json!("movie");
            match self.norm(&item, Some("movie")) {
                Some(mut n) => {
                    let rd = gs(x, "release_date");
                    if rd > today.as_str() {
                        n["comingYear"] = json!(rd.chars().take(4).collect::<String>());
                    }
                    n
                }
                None => Value::Null,
            }
        };
        let prev = if idx > 0 { one(uniq[idx - 1]) } else { Value::Null };
        let next = if idx + 1 < uniq.len() { one(uniq[idx + 1]) } else { Value::Null };
        if prev.is_null() && next.is_null() {
            return Ok(Value::Null);
        }
        let name = if truthy(c.get("name")) { gs(&c, "name") } else { gs(bc, "name") };
        Ok(json!({"id": cid, "name": name, "index": idx + 1, "total": uniq.len(), "prev": prev, "next": next}))
    }

    pub fn catalog_details(self: &Arc<Self>, kind: &str, tid_s: &str) -> CRes<Value> {
        let kind = catalog_kind(kind)?;
        let is_show = kind == "show";
        let k = if is_show { "tv" } else { "movie" };
        let tid: i64 = tid_s.trim().parse().map_err(|_| bad_int(tid_s))?;
        let params = json!({"append_to_response": "credits,videos,recommendations,release_dates,content_ratings,images,keywords",
                            "include_video_language": "en,null", "include_image_language": "en,null"});
        // fanart.tv in parallel with TMDB, not after it
        let fa_rx = if self.fanart_on() && self.fanart_cached(k, tid).is_none() {
            let (tx, rx) = std::sync::mpsc::channel::<Map<String, Value>>();
            let me = self.clone();
            let kk = k.to_string();
            std::thread::spawn(move || {
                let _ = tx.send(me.fanart_art(&kk, tid));
            });
            Some(rx)
        } else {
            None
        };
        let path = format!("/{}/{}", k, tid);
        let d = match self.tc(&path, &params, 3.0 * 86400.0) {
            Ok(d) => d,
            Err(CErr::Offline) => {
                // offline: details cached by an older version (without keywords) still do
                self.tc(&path, &with_param(&params, "append_to_response", json!("credits,videos,recommendations,release_dates,content_ratings,images")), 3.0 * 86400.0)?
            }
            Err(e) => return Err(e),
        };
        if !d.is_object() {
            return Err(CErr::NotFound);
        }
        let d = strip_nulls(d);   // TMDB sends null for missing parts; .get(x, default) must apply (as server.py)
        let mut base = match self.norm(&d, Some(k)) {
            Some(n) => n,
            None => {
                let title = if truthy(d.get("title")) { getn(&d, "title") } else { getd(&d, "name", json!("")) };
                json!({"id": format!("tmdb:{}:{}", kind, tid_s), "tmdbId": tid, "type": kind, "title": title, "genres": [], "catalog": true, "available": false})
            }
        };
        base["backdropLarge"] = self.img(d.get("backdrop_path"), "w1280");
        let credits = d.get("credits").cloned().unwrap_or(Value::Null);
        let cast = garr(&credits, "cast");
        let crew = garr(&credits, "crew");
        let photo = |c: &Value| self.img(c.get("profile_path"), "w185");
        let cast_out: Vec<Value> = cast
            .iter()
            .take(15)
            .filter(|c| truthy(c.get("name")))
            .map(|c| json!({"id": getn(c, "id"), "name": getd(c, "name", json!("")), "character": get_or(c, "character", json!("")), "photo": photo(c)}))
            .collect();
        let cast_names: Vec<Value> = cast_out.iter().take(8).map(|c| c["name"].clone()).collect();
        let dirs: Vec<Value> = crew.iter().filter(|c| gs(c, "job") == "Director").take(3).map(|c| json!({"id": getn(c, "id"), "name": getd(c, "name", json!("")), "job": "Director", "photo": photo(c)})).collect();
        let creators: Vec<Value> = garr(&d, "created_by").iter().take(3).map(|c| json!({"id": getn(c, "id"), "name": getd(c, "name", json!("")), "job": "Creator", "photo": photo(c)})).collect();
        let directors = if !dirs.is_empty() { dirs } else { creators.clone() };
        let director_names: Vec<Value> = directors.iter().map(|c| c["name"].clone()).collect();
        let keyjobs = ["Director", "Screenplay", "Writer", "Novel", "Story", "Creator", "Producer", "Executive Producer", "Original Music Composer", "Director of Photography"];
        let mut seen: HashSet<(String, &str)> = HashSet::new();
        let mut crew_out: Vec<Value> = creators.clone();
        for job in keyjobs {
            for c in crew {
                if gs(c, "job") == job && truthy(c.get("name")) && seen.insert((getn(c, "id").to_string(), job)) {
                    crew_out.push(json!({"id": getn(c, "id"), "name": c["name"], "job": job, "department": get_or(c, "department", json!("")), "photo": photo(c)}));
                }
            }
        }
        crew_out.truncate(24);
        base["cast"] = json!(cast_out);
        base["castNames"] = json!(cast_names);
        base["directors"] = json!(directors);
        base["directorNames"] = json!(director_names);
        base["creators"] = json!(creators);
        base["crew"] = json!(crew_out);
        base["runtime"] = if truthy(d.get("runtime")) {
            d["runtime"].clone()
        } else {
            let ert = garr(&d, "episode_run_time");
            ert.first().cloned().unwrap_or(Value::Null)
        };
        base["maturity"] = json!(self.maturity_of(&d, is_show));
        base["tagline"] = getd(&d, "tagline", json!(""));
        let trailers = self.trailer_candidates(k, tid, &d);
        base["trailer"] = trailers.first().map(|t| json!(t)).unwrap_or(Value::Null);
        base["trailers"] = json!(trailers);
        let images = d.get("images").cloned().unwrap_or(Value::Null);
        let mut art = self.pick_art(&images);
        if !truthy(art.get("logo")) && !truthy(art.get("backdrop")) {
            // details call didn't carry images: use the art cache/endpoint
            for (kx, v) in self.title_art(kind, tid) {
                if truthy(Some(&v)) {
                    art.insert(kx, v);
                }
            }
        }
        if self.fanart_on() {
            let mut fa = self.fanart_cached(k, tid);
            if fa.is_none() {
                if let Some(rx) = fa_rx {
                    // don't hold the details window for a slow fanart.tv
                    fa = rx.recv_timeout(std::time::Duration::from_millis(800)).ok();
                }
            }
            for (kx, v) in fa.unwrap_or_default() {
                if truthy(Some(&v)) {
                    art.insert(kx, v);
                }
            }
        }
        base["logo"] = art.get("logo").cloned().unwrap_or(Value::Null);
        let entry = self.art_entry(Some(&art));
        if truthy(art.get("backdrop")) {
            base["backdropClean"] = art.get("clean").cloned().unwrap_or(Value::Null);
            base["backdropCleanLarge"] = art["backdrop"].clone();
        }
        let cf = self.card_fields(Some(&art), Catalog::art_choice_key(k, tid).as_deref());
        for x in ["heroImage", "heroImageHd", "heroKind", "heroLogo", "cardImage", "cardImageHd", "cardImageKind", "cardLogo", "cardNeedsTitle", "cardTier", "cardPinned"] {
            base[x] = cf.get(x).cloned().unwrap_or(Value::Null);
        }
        base["backdrops"] = entry.get("backdrops").cloned().unwrap_or_else(|| json!([]));
        base["art"] = Value::Object(entry);
        let mut m = meta_from_details(&d, is_show);
        let kw: Vec<String> = if d.get("keywords").map(|x| !x.is_null()).unwrap_or(false) {
            keyword_names(&d)
        } else {
            match self.tc(&format!("/{}/{}/keywords", k, tid), &json!({"language": ""}), 14.0 * 86400.0) {
                Ok(v) => keyword_names(&json!({ "keywords": v })),
                Err(_) => vec![],
            }
        };
        let moods = title_tags(&d, Some(&kw));
        m["moods"] = json!(moods); // identical to what list items / hover cards get from the meta cache
        self.meta_store(k, tid, &m);
        base["ageRating"] = getn(&m, "ageRating");
        base["descriptors"] = getn(&m, "descriptors");
        base["descriptorsSource"] = getn(&m, "descriptorsSource");
        base["hd"] = json!(true);
        if is_show {
            base["seasonsCount"] = getn(&m, "seasonsCount");
            base["episodesCount"] = getn(&m, "episodesCount");
        }
        base["keywords"] = json!(kw.iter().take(6).cloned().collect::<Vec<_>>());
        base["moods"] = json!(moods);
        base["tags"] = json!(moods);
        base["originalLanguage"] = json!(lang_name(gs(&d, "original_language")));
        let spoken: Vec<Value> = garr(&d, "spoken_languages")
            .iter()
            .filter(|x| truthy(x.get("english_name")) || truthy(x.get("name")))
            .map(|x| if truthy(x.get("english_name")) { x["english_name"].clone() } else { x["name"].clone() })
            .collect();
        base["spokenLanguages"] = json!(spoken);
        base["recommendations"] = json!(self.norm_list(d.get("recommendations").and_then(|r| r.get("results")), Some(k), 12, Some(true)));
        if !is_show {
            // previous / next film in its TMDB collection (TV has no reliable sequel data)
            base["collection"] = self.collection_neighbours(&d, tid).unwrap_or(Value::Null);
        } else {
            let seasons: Vec<Value> = garr(&d, "seasons")
                .iter()
                .filter(|s| gi(s, "season_number").unwrap_or(0) > 0)
                .map(|s| json!({"season": s["season_number"], "name": getn(s, "name"), "episodes": getn(s, "episode_count")}))
                .collect();
            base["tmdbSeasons"] = json!(seasons);
        }
        Ok(base)
    }

    /// Popular, released titles that make a good hero: a trailer to play and a hero still. Cached 30 minutes per
    /// page in memory and in data/hero_cache.json (same file as the Python server).
    pub fn hero_candidates(self: &Arc<Self>, page: &str, limit: usize) -> CRes<Vec<Value>> {
        let page = if matches!(page, "home" | "movies" | "shows") { page } else { "home" };
        let t = now();
        let file = self.data.join("hero_cache.json");
        {
            let mut hc = self.hero.lock().unwrap_or_else(|e| e.into_inner());
            if !hc.contains_key(page) {
                let d = read_json(&file);
                if let Some(p) = d.get(page) {
                    if p.is_object() && truthy(p.get("items")) && gs(p, "lang") == self.tmdb.lang() {
                        hc.insert(page.to_string(), (p.get("at").and_then(|x| x.as_f64()).unwrap_or(0.0), garr(p, "items").to_vec()));
                    }
                }
            }
            if let Some((at, items)) = hc.get(page) {
                if !items.is_empty() && t - at < 1800.0 {
                    return Ok(items.clone());
                }
            }
        }
        let (path, kind) = match page {
            "movies" => ("/trending/movie/week", Some("movie")),
            "shows" => ("/trending/tv/week", Some("tv")),
            _ => ("/trending/all/week", None),
        };
        let mut pool: Vec<Value> = vec![];
        for pg in [1i64, 2] {
            let params = if pg > 1 { json!({ "page": pg }) } else { json!({}) };
            match self.tca12(path, &params) {
                Ok(d) => pool.extend(self.norm_list(d.get("results"), kind, 40, Some(true))),
                Err(CErr::Offline) => break,
                Err(e) => return Err(e),
            }
        }
        let mut seen: HashSet<String> = HashSet::new();
        let mut ranked: Vec<Value> = vec![];
        for x in pool {
            // TMDB trending order is already "most popular this week first"
            if seen.contains(gs(&x, "id")) || x.get("released") == Some(&json!(false)) || !truthy(x.get("backdrop")) {
                continue;
            }
            seen.insert(gs(&x, "id").to_string());
            ranked.push(x);
        }
        ranked.truncate(limit + 10);
        let checked: Vec<Option<Value>> = std::thread::scope(|s| {
            let handles: Vec<_> = ranked
                .iter()
                .map(|x| {
                    s.spawn(move || -> Option<Value> {
                        let d = self.catalog_details(if gs(x, "type") == "show" { "show" } else { "movie" }, &gi(x, "tmdbId").unwrap_or(0).to_string()).ok()?;
                        if !truthy(d.get("trailers")) || !truthy(d.get("heroImage")) || d.get("released") == Some(&json!(false)) {
                            return None;
                        }
                        let mut out = x.clone();
                        for k in ["trailers", "trailer", "heroImage", "heroImageHd", "heroKind", "heroLogo", "logo", "tags", "ageRating"] {
                            if let Some(v) = d.get(k) {
                                if !v.is_null() {
                                    out[k] = v.clone();
                                }
                            }
                        }
                        Some(out)
                    })
                })
                .collect();
            handles.into_iter().map(|h| h.join().unwrap_or(None)).collect()
        });
        let mut items: Vec<Value> = checked.into_iter().flatten().collect();
        items.truncate(limit);
        self.hero.lock().unwrap_or_else(|e| e.into_inner()).insert(page.to_string(), (t, items.clone()));
        if !items.is_empty() {
            let mut all = read_json(&file);
            if !all.is_object() {
                all = json!({});
            }
            all[page] = json!({"at": t, "lang": self.tmdb.lang(), "items": items});
            let _ = write_json(&file, &all);
        }
        Ok(items)
    }
}


/// "show" or "movie" from a ?type= value (server.py catalog_kind). TMDB and other clients say "tv"; that used to be
/// read as a film, so /movie/<show id> came back 404 and the details answered 500 (Sherlock 19885, South Park 2190).
pub fn catalog_kind(value: &str) -> CRes<&'static str> {
    let v = value.trim().to_ascii_lowercase();
    match if v.is_empty() { "movie" } else { v.as_str() } {
        "show" | "tv" | "series" => Ok("show"),
        "movie" | "film" => Ok("movie"),
        _ => Err(CErr::Msg("type is show (or tv) or movie".to_string())),
    }
}

/// Top-level null keys dropped; the appended sub-objects (credits, images, ...) dropped unless they are objects,
/// and their own null keys dropped too.
fn strip_nulls(d: Value) -> Value {
    let m = match d {
        Value::Object(m) => m,
        other => return other,
    };
    let mut out = Map::new();
    for (k, v) in m {
        if v.is_null() {
            continue;
        }
        if matches!(k.as_str(), "credits" | "images" | "videos" | "keywords" | "content_ratings" | "release_dates" | "recommendations") {
            if let Value::Object(sub) = v {
                out.insert(k, Value::Object(sub.into_iter().filter(|(_, x)| !x.is_null()).collect()));
            }
            continue;
        }
        out.insert(k, v);
    }
    Value::Object(out)
}

#[cfg(test)]
mod kind_tests {
    use super::*;

    #[test]
    fn kinds_and_nulls() {
        assert_eq!(catalog_kind("tv").ok(), Some("show"));
        assert_eq!(catalog_kind(" Show ").ok(), Some("show"));
        assert_eq!(catalog_kind("").ok(), Some("movie"));
        assert_eq!(catalog_kind("film").ok(), Some("movie"));
        assert!(catalog_kind("podcast").is_err());
        let d = strip_nulls(json!({"name": "Sherlock", "created_by": null, "episode_run_time": [], "credits": {"cast": null, "crew": []}, "images": []}));
        assert_eq!(d, json!({"name": "Sherlock", "episode_run_time": [], "credits": {"crew": []}}));
    }
}
