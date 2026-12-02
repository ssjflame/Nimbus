//! "Available" / "Available + Recommended": themed rows of the library's own titles, topped up with titles the
//! library doesn't have yet. Ported from server/server.py (AVAIL_THEMES, available_rows and helpers).
use super::{garr, gf, gi, gs, par_map, today_str, with_param, Catalog};
use crate::util::{py_str, truthy};
use indexmap::IndexMap;
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet, VecDeque};
use std::sync::Arc;

struct Theme {
    key: &'static str,
    title: &'static str,
    /// (kind, TMDB path, params) the top-up titles come from
    srcs: Vec<(&'static str, &'static str, Value)>,
}

const ROW_LEN: usize = 18;
/// rows that are not tied to a genre
const META_THEMES: [&str; 4] = ["trending", "acclaimed", "hidden-gems", "popular"];

fn themes() -> Vec<Theme> {
    let t = |key: &'static str, title: &'static str, srcs: Vec<(&'static str, &'static str, Value)>| Theme { key, title, srcs };
    let dm = "/discover/movie";
    let dt = "/discover/tv";
    vec![
        t("popular", "Popular", vec![("movie", "/movie/popular", json!({})), ("tv", "/tv/popular", json!({}))]),
        t("trending", "Trending", vec![("movie", "/trending/movie/week", json!({})), ("tv", "/trending/tv/week", json!({}))]),
        t("acclaimed", "Critically Acclaimed", vec![("movie", "/movie/top_rated", json!({})), ("tv", "/tv/top_rated", json!({}))]),
        t(
            "hidden-gems",
            "Hidden Gems",
            vec![
                ("movie", dm, json!({"sort_by": "vote_average.desc", "vote_average.gte": 7.3, "vote_count.gte": 300, "vote_count.lte": 2000, "without_genres": "99,10770"})),
                ("tv", dt, json!({"sort_by": "vote_average.desc", "vote_average.gte": 7.6, "vote_count.gte": 150, "vote_count.lte": 1500, "without_genres": "10763,10764,10767,99"})),
            ],
        ),
        t(
            "comedy",
            "Comedies",
            vec![("movie", dm, json!({"with_genres": 35, "sort_by": "popularity.desc", "vote_count.gte": 300})), ("tv", dt, json!({"with_genres": 35, "sort_by": "popularity.desc", "vote_count.gte": 100}))],
        ),
        t(
            "action",
            "Action & Adventure",
            vec![("movie", dm, json!({"with_genres": "28|12", "sort_by": "popularity.desc", "vote_count.gte": 300})), ("tv", dt, json!({"with_genres": 10759, "sort_by": "popularity.desc", "vote_count.gte": 100}))],
        ),
        t(
            "scifi",
            "Sci-Fi & Fantasy",
            vec![("movie", dm, json!({"with_genres": "878|14", "sort_by": "popularity.desc", "vote_count.gte": 300})), ("tv", dt, json!({"with_genres": 10765, "sort_by": "popularity.desc", "vote_count.gte": 100}))],
        ),
        t(
            "thriller",
            "Thrillers & Mysteries",
            vec![("movie", dm, json!({"with_genres": "53|9648", "sort_by": "popularity.desc", "vote_count.gte": 300})), ("tv", dt, json!({"with_genres": 9648, "sort_by": "popularity.desc", "vote_count.gte": 100}))],
        ),
        t(
            "drama",
            "Dramas",
            vec![
                ("movie", dm, json!({"with_genres": 18, "without_genres": 16, "sort_by": "popularity.desc", "vote_count.gte": 300})),
                ("tv", dt, json!({"with_genres": 18, "without_genres": 16, "sort_by": "popularity.desc", "vote_count.gte": 100})),
            ],
        ),
        t(
            "anime",
            "Anime",
            vec![
                ("tv", dt, json!({"with_genres": 16, "with_original_language": "ja", "sort_by": "popularity.desc"})),
                ("movie", dm, json!({"with_genres": 16, "with_original_language": "ja", "sort_by": "popularity.desc", "vote_count.gte": 50})),
            ],
        ),
        t(
            "feelgood",
            "Feel-Good Picks",
            vec![
                ("movie", dm, json!({"with_genres": "35|10751", "without_genres": "27,53,80", "sort_by": "popularity.desc", "vote_average.gte": 6.8, "vote_count.gte": 500})),
                ("tv", dt, json!({"with_genres": "35|10751", "without_genres": "80,9648", "sort_by": "popularity.desc", "vote_average.gte": 7, "vote_count.gte": 100})),
            ],
        ),
        t(
            "crime",
            "Crime",
            vec![("movie", dm, json!({"with_genres": 80, "sort_by": "popularity.desc", "vote_count.gte": 300})), ("tv", dt, json!({"with_genres": 80, "sort_by": "popularity.desc", "vote_count.gte": 100}))],
        ),
        t(
            "animation",
            "Animation",
            vec![
                ("movie", dm, json!({"with_genres": 16, "without_original_language": "ja", "sort_by": "popularity.desc", "vote_count.gte": 300})),
                ("tv", dt, json!({"with_genres": 16, "without_original_language": "ja", "sort_by": "popularity.desc", "vote_count.gte": 100})),
            ],
        ),
        t(
            "korean",
            "Korean Picks",
            vec![
                ("tv", dt, json!({"with_original_language": "ko", "sort_by": "popularity.desc", "vote_count.gte": 30})),
                ("movie", dm, json!({"with_original_language": "ko", "sort_by": "popularity.desc", "vote_count.gte": 100})),
            ],
        ),
        t("horror", "Horror", vec![("movie", dm, json!({"with_genres": 27, "sort_by": "popularity.desc", "vote_count.gte": 300}))]),
        t("romance", "Romance", vec![("movie", dm, json!({"with_genres": 10749, "sort_by": "popularity.desc", "vote_count.gte": 300}))]),
        t(
            "documentary",
            "Documentaries",
            vec![("movie", dm, json!({"with_genres": 99, "sort_by": "popularity.desc", "vote_count.gte": 100})), ("tv", dt, json!({"with_genres": 99, "sort_by": "popularity.desc", "vote_count.gte": 30}))],
        ),
        t(
            "family",
            "Family",
            vec![("movie", dm, json!({"with_genres": 10751, "sort_by": "popularity.desc", "vote_count.gte": 300})), ("tv", dt, json!({"with_genres": "10751|10762", "sort_by": "popularity.desc", "vote_count.gte": 50}))],
        ),
    ]
}

/// which /api/recs row keys feed each theme; films first, then shows
fn theme_recs(key: &str) -> &'static [&'static str] {
    match key {
        "popular" => &["popular"],
        "trending" => &["trending"],
        "acclaimed" => &["top-movie", "top-tv"],
        "hidden-gems" => &["hidden-gems"],
        "comedy" => &["genre-movie-35", "genre-tv-35"],
        "action" => &["genre-movie-28"],
        "scifi" => &["genre-movie-878", "genre-tv-10765"],
        "thriller" => &["genre-movie-53"],
        "drama" => &["genre-tv-18"],
        "anime" => &["anime-movie", "anime"],
        "feelgood" => &["feelgood-films"],
        "crime" => &["genre-movie-80", "genre-tv-80"],
        "animation" => &["genre-movie-16"],
        "korean" => &["korean-tv"],
        "horror" => &["genre-movie-27"],
        "romance" => &["genre-movie-10749"],
        "documentary" => &["genre-movie-99", "genre-tv-99"],
        "family" => &["genre-movie-10751"],
        _ => &[],
    }
}

fn any_of(g: &HashSet<i64>, ids: &[i64]) -> bool {
    ids.iter().any(|i| g.contains(i))
}

/// Does a title (TMDB details `d`, genre ids `g`, kind `k`) belong in the theme?
fn own_fn(key: &str, g: &HashSet<i64>, d: &Value, k: &str) -> bool {
    let (va, vc) = (gf(d, "vote_average"), gf(d, "vote_count"));
    let lang = gs(d, "original_language");
    let movie = k == "movie";
    match key {
        "popular" => true,
        "acclaimed" => va >= 7.8 && vc >= 1000.0,
        "hidden-gems" => va >= 7.3 && (300.0..=2000.0).contains(&vc),
        "comedy" => g.contains(&35),
        "action" => any_of(g, if movie { &[28, 12] } else { &[10759] }),
        "scifi" => any_of(g, if movie { &[878, 14] } else { &[10765] }),
        "thriller" => any_of(g, if movie { &[53, 9648] } else { &[9648] }),
        "drama" => g.contains(&18) && !g.contains(&16),
        "anime" => g.contains(&16) && lang == "ja",
        "feelgood" => any_of(g, &[35, 10751]) && !any_of(g, &[27, 53, 80]),
        "crime" => g.contains(&80),
        "animation" => g.contains(&16) && lang != "ja",
        "korean" => lang == "ko",
        "horror" => g.contains(&27),
        "romance" => g.contains(&10749),
        "documentary" => g.contains(&99),
        "family" => g.contains(&10751) || (k == "tv" && g.contains(&10762)),
        _ => false,
    }
}

fn gids(d: &Value) -> HashSet<i64> {
    let mut s: HashSet<i64> = garr(d, "genres").iter().filter(|g| g.is_object()).filter_map(|g| gi(g, "id")).collect();
    s.extend(garr(d, "genre_ids").iter().filter_map(|g| g.as_i64()));
    s
}

/// How well a title fits a genre theme: the position of the first of its genres (TMDB lists them most relevant
/// first) that makes it qualify; 0 is its main genre. Themes that don't depend on genres score 1.5.
fn theme_fit(key: &str, d: &Value, k: &str) -> f64 {
    let gl: Vec<i64> = garr(d, "genres").iter().filter(|g| g.is_object()).map(|g| gi(g, "id").unwrap_or(-1)).collect();
    let mut set: HashSet<i64> = HashSet::new();
    if own_fn(key, &set, d, k) {
        return 1.5;
    }
    for (i, g) in gl.iter().enumerate() {
        set.insert(*g);
        if own_fn(key, &set, d, k) {
            return i as f64;
        }
    }
    if gl.is_empty() {
        1.0
    } else {
        gl.len() as f64
    }
}

/// matches: title id -> [(fit, theme index)]  =>  theme index -> title ids. Each title goes to at most `per_title`
/// rows (0 = no limit): its best-fitting rows first, ties broken towards the row with fewest titles so far.
fn spread_titles(matches: &IndexMap<String, Vec<(f64, usize)>>, per_title: usize) -> HashMap<usize, Vec<String>> {
    let mut load: HashMap<usize, usize> = HashMap::new();
    let mut out: HashMap<usize, Vec<String>> = HashMap::new();
    let mut order: Vec<&String> = matches.keys().collect();
    order.sort_by_key(|tid| matches[*tid].len()); // titles with fewer possible rows choose first
    for tid in order {
        let mut cands: Vec<(f64, usize, usize)> = matches[tid].iter().map(|(fit, ti)| (*fit, *load.get(ti).unwrap_or(&0), *ti)).collect();
        cands.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal).then(a.1.cmp(&b.1)).then(a.2.cmp(&b.2)));
        if per_title > 0 {
            cands.truncate(per_title);
        }
        for (_fit, _load, ti) in cands {
            let row = out.entry(ti).or_default();
            if !row.contains(tid) {
                row.push(tid.clone());
            }
            *load.entry(ti).or_insert(0) += 1;
        }
    }
    out
}

/// "tmdb:show:1" / "show:1" / "tv:1" -> "tmdb:show:1"
fn norm_id(x: &str) -> String {
    let p: Vec<&str> = x.split(':').collect();
    if p.len() >= 2 {
        format!("tmdb:{}:{}", if p[p.len() - 2] == "show" || p[p.len() - 2] == "tv" { "show" } else { "movie" }, p[p.len() - 1])
    } else {
        x.to_string()
    }
}

fn tmdb_int(t: &Value) -> Option<i64> {
    match t.get("tmdbId") {
        Some(Value::String(s)) => s.trim().parse().ok(),
        Some(v) => v.as_i64().or_else(|| v.as_f64().map(|f| f as i64)),
        None => None,
    }
}

fn kind_of(t: &Value) -> &'static str {
    if gs(t, "type") == "show" {
        "tv"
    } else {
        "movie"
    }
}

impl Catalog {
    pub fn available_rows(self: &Arc<Self>, page: &str, own_cap: usize, exclude: &[String], recommend: bool, rows_per_title: usize, library: &Value) -> Value {
        let kinds: Vec<&str> = match page {
            "movies" => vec!["movie"],
            "shows" => vec!["tv"],
            _ => vec!["movie", "tv"],
        };
        let titles: Vec<&Value> = garr(library, "titles").iter().filter(|t| truthy(t.get("tmdbId")) && kinds.contains(&kind_of(t))).collect();
        let fetched: Vec<Option<Value>> = par_map(&titles, 6, &|t: &&Value| -> Option<Value> {
            let id = tmdb_int(t)?;
            self.tc(&format!("/{}/{}", kind_of(t), id), &json!({"append_to_response": "keywords"}), 7.0 * 86400.0).ok().filter(|d| truthy(Some(d)))
        });
        let dets: Vec<(&Value, &'static str, Value)> = titles.iter().zip(fetched).filter_map(|(t, d)| d.map(|d| (*t, kind_of(t), d))).collect();
        let mut skip: HashSet<String> = titles.iter().map(|t| format!("tmdb:{}:{}", if gs(t, "type") == "show" { "show" } else { "movie" }, py_str(t.get("tmdbId")))).collect();
        skip.extend(exclude.iter().map(|x| norm_id(x)));

        let all = themes();
        let drop = if recommend { "popular" } else { "trending" };
        let themes: Vec<&Theme> = all.iter().filter(|t| t.key != drop).collect();
        // (kind, tmdb id) trending this week: decides which of the library's titles are "Trending"
        let mut trend: HashSet<(&str, i64)> = HashSet::new();
        if recommend {
            for k in ["movie", "tv"] {
                for pg in 1..=3 {
                    match self.tca(&format!("/trending/{}/week", k), &json!({ "page": pg }), 6.0 * 3600.0) {
                        Ok(d) => {
                            for r in garr(&d, "results") {
                                if let Some(id) = gi(r, "id") {
                                    trend.insert((k, id));
                                }
                            }
                        }
                        Err(_) => break,
                    }
                }
            }
        }
        // top-up sources, fetched in parallel
        let mut got: HashMap<(usize, usize), VecDeque<Value>> = HashMap::new();
        if recommend {
            let today = today_str();
            let mut jobs: Vec<(usize, usize, &'static str, &'static str, Value)> = vec![];
            for (ti, th) in themes.iter().enumerate() {
                for (si, (k, path, params)) in th.srcs.iter().enumerate() {
                    if kinds.contains(k) {
                        let p = match *path {
                            "/discover/movie" => with_param(params, "primary_release_date.lte", json!(today)),
                            "/discover/tv" => with_param(params, "first_air_date.lte", json!(today)),
                            _ => params.clone(),
                        };
                        jobs.push((ti, si, *k, *path, p));
                    }
                }
            }
            let lists: Vec<Vec<Value>> = par_map(&jobs, 12, &|j: &(usize, usize, &'static str, &'static str, Value)| -> Vec<Value> {
                match self.tca12(j.3, &j.4) {
                    Ok(d) => self.norm_list(d.get("results"), Some(j.2), 40, Some(true)),
                    Err(_) => vec![],
                }
            });
            for (j, l) in jobs.iter().zip(lists) {
                got.insert((j.0, j.1), l.into_iter().collect());
            }
        }
        let pop: HashMap<&str, f64> = dets.iter().map(|(t, _, d)| (gs(t, "id"), gf(d, "popularity"))).collect();
        let mut matches: IndexMap<String, Vec<(f64, usize)>> = IndexMap::new();
        for (ti, th) in themes.iter().enumerate() {
            for (t, k, d) in dets.iter() {
                let fits = if th.key == "trending" { gi(d, "id").map(|id| trend.contains(&(*k, id))).unwrap_or(false) } else { own_fn(th.key, &gids(d), d, k) };
                if fits {
                    let fit = if th.key == "trending" {
                        0.5 // right after the title's main genre
                    } else if META_THEMES.contains(&th.key) {
                        1.5
                    } else {
                        theme_fit(th.key, d, k)
                    };
                    matches.entry(gs(t, "id").to_string()).or_default().push((fit, ti));
                }
            }
        }
        let placed = spread_titles(&matches, if recommend { rows_per_title } else { 0 });
        let reg = self.row_registry();
        let mut used: HashMap<String, usize> = HashMap::new();
        let mut rows: Vec<Value> = vec![];
        for (ti, th) in themes.iter().enumerate() {
            let mut own: Vec<String> = placed.get(&ti).cloned().unwrap_or_default();
            own.sort_by(|a, b| {
                let (pa, pb) = (pop.get(a.as_str()).copied().unwrap_or(0.0), pop.get(b.as_str()).copied().unwrap_or(0.0));
                pb.partial_cmp(&pa).unwrap_or(std::cmp::Ordering::Equal).then_with(|| a.cmp(b))
            });
            if own_cap > 0 {
                own.truncate(own_cap);
            } else if th.key == "popular" {
                own.truncate(24); // "all" would make Popular simply the whole library: keep the 24 most popular
            }
            let mut fill: Vec<Value> = vec![];
            if recommend && own.len() < ROW_LEN {
                let mut pools: Vec<VecDeque<Value>> = th.srcs.iter().enumerate().filter(|(_, s)| kinds.contains(&s.0)).map(|(si, _)| got.remove(&(ti, si)).unwrap_or_default()).collect();
                let mut mixed: Vec<Value> = vec![];
                while pools.iter().any(|p| !p.is_empty()) {
                    // films and shows take turns so a theme row isn't all one kind
                    for pl in pools.iter_mut() {
                        if let Some(x) = pl.pop_front() {
                            mixed.push(x);
                        }
                    }
                }
                for mut it in mixed {
                    if own.len() + fill.len() >= ROW_LEN {
                        break;
                    }
                    let id = gs(&it, "id").to_string();
                    if skip.contains(&id) || used.get(&id).copied().unwrap_or(0) >= 2 || it.get("released") == Some(&json!(false)) {
                        continue;
                    }
                    *used.entry(id).or_insert(0) += 1;
                    it["recommended"] = json!(true);
                    it["reason"] = json!(match th.key {
                        "trending" => "Trending this week".to_string(),
                        "popular" => "Popular right now".to_string(),
                        _ => format!("Popular in {}", th.title),
                    });
                    fill.push(it);
                }
            }
            if own.len() + fill.len() < (if recommend { 6 } else { 1 }) {
                continue;
            }
            let mut recs: Vec<String> = theme_recs(th.key)
                .iter()
                .filter(|r| **r == "popular" || **r == "trending" || reg.get(**r).map(|row| row.kind.map(|k| kinds.contains(&k)).unwrap_or(false)).unwrap_or(false))
                .map(|r| r.to_string())
                .collect();
            if page == "movies" || page == "shows" {
                for base in ["popular", "trending"] {
                    if recs.len() == 1 && recs[0] == base {
                        recs = vec![format!("{}-{}", base, if page == "movies" { "movie" } else { "tv" })];
                    }
                }
            }
            rows.push(json!({"key": th.key, "title": th.title, "own": own, "fill": fill, "recs": recs}));
        }
        json!({"rows": rows, "libraryPlaced": dets.len(), "libraryTotal": titles.len()})
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn themes_know_their_titles() {
        let d = json!({"genres": [{"id": 18}, {"id": 35}], "original_language": "en", "vote_average": 8.0, "vote_count": 1500});
        let g = gids(&d);
        assert!(own_fn("comedy", &g, &d, "movie"));
        assert!(own_fn("drama", &g, &d, "movie"));
        assert!(own_fn("acclaimed", &g, &d, "movie"));
        assert!(own_fn("hidden-gems", &g, &d, "movie"));
        assert!(!own_fn("anime", &g, &d, "movie"));
        assert_eq!(theme_fit("drama", &d, "movie"), 0.0);
        assert_eq!(theme_fit("comedy", &d, "movie"), 1.0);
        assert_eq!(theme_fit("horror", &d, "movie"), 2.0);
        assert_eq!(theme_fit("korean", &json!({"original_language": "ko"}), "tv"), 1.5);
    }

    #[test]
    fn titles_are_spread_over_their_best_rows() {
        let mut m: IndexMap<String, Vec<(f64, usize)>> = IndexMap::new();
        m.insert("a".into(), vec![(0.0, 1), (1.0, 2), (1.5, 0)]);
        m.insert("b".into(), vec![(0.0, 2)]);
        let out = spread_titles(&m, 2);
        assert_eq!(out[&2], vec!["b".to_string(), "a".to_string()]);
        assert_eq!(out[&1], vec!["a".to_string()]);
        assert!(!out.contains_key(&0));
        assert_eq!(spread_titles(&m, 0)[&0], vec!["a".to_string()]);
        assert_eq!(norm_id("tv:5"), "tmdb:show:5");
        assert_eq!(norm_id("tmdb:movie:7"), "tmdb:movie:7");
        assert_eq!(norm_id("x"), "x");
    }
}
