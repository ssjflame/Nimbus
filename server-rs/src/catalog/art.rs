//! Card and hero artwork, ported from server/server.py: the pick from TMDB's image lists (pick_art), fanart.tv,
//! the persisted card choice (data/artchoice.json), /api/art and the background warm-up.
//! Not ported: brightness measurement (data/lum.json is read when the Python server has written it, never written).
use super::{garr, getn, gf, gi, gs, Catalog};
use crate::util::{now, read_json, truthy, write_json};
use serde_json::{json, Map, Value};
use std::collections::{HashMap, HashSet, VecDeque};
use std::path::PathBuf;
use std::sync::Arc;

const TIER_FANART: i64 = 50;
const TIER_CLEAN_LOGO: i64 = 30;
const TIER_CLEAN: i64 = 20;
const CARD_FIELDS: [&str; 5] = ["cardImage", "cardImageHd", "cardImageKind", "cardLogo", "cardNeedsTitle"];
const FANART_ASSETS: &str = "https://assets.fanart.tv/fanart/";

#[derive(Default)]
pub struct ArtWarm {
    queue: VecDeque<(String, i64)>,
    queued: HashSet<(String, i64)>,
    tried: HashMap<(String, i64), f64>,
    running: bool,
    inflight: usize,
}

fn kk(kind: &str) -> &'static str {
    if kind == "show" || kind == "tv" {
        "tv"
    } else {
        "movie"
    }
}

fn shape(b: &Value) -> f64 {
    let ar = if gf(b, "aspect_ratio") != 0.0 {
        gf(b, "aspect_ratio")
    } else {
        let w = if gf(b, "width") != 0.0 { gf(b, "width") } else { 16.0 };
        let h = if gf(b, "height") != 0.0 { gf(b, "height") } else { 9.0 };
        w / h
    };
    if (ar - 16.0 / 9.0).abs() < 0.03 {
        0.0
    } else if (1.6..=1.9).contains(&ar) {
        1.0
    } else {
        2.0
    }
}

fn pyround(x: f64, digits: usize) -> f64 {
    format!("{:.*}", digits, x).parse::<f64>().unwrap_or(x)
}

fn cmp_keys(a: &[f64], b: &[f64]) -> std::cmp::Ordering {
    for (x, y) in a.iter().zip(b.iter()) {
        match x.partial_cmp(y) {
            Some(std::cmp::Ordering::Equal) | None => continue,
            Some(o) => return o,
        }
    }
    std::cmp::Ordering::Equal
}

fn sorted_by<'a>(items: &[&'a Value], key: &dyn Fn(&Value) -> Vec<f64>) -> Vec<&'a Value> {
    let mut v: Vec<(Vec<f64>, &'a Value)> = items.iter().map(|x| (key(x), *x)).collect();
    v.sort_by(|a, b| cmp_keys(&a.0, &b.0));
    v.into_iter().map(|x| x.1).collect()
}

fn best<'a>(lst: &[&'a Value]) -> Vec<&'a Value> {
    sorted_by(lst, &|x| vec![-gf(x, "vote_average"), -gf(x, "vote_count"), -gf(x, "width")])
}

fn b2f(b: bool) -> f64 {
    if b {
        1.0
    } else {
        0.0
    }
}

/// iso_639_1 as Python sees it: None (missing/null) or the string
fn iso(b: &Value) -> Option<&str> {
    b.get("iso_639_1").and_then(|x| x.as_str())
}

impl Catalog {
    fn lum(&self, fp: &str) -> Option<f64> {
        let mut m = self.lum.lock().unwrap_or_else(|e| e.into_inner());
        if m.is_none() {
            *m = Some(read_json(&self.data.join("lum.json")).as_object().cloned().unwrap_or_default());
        }
        m.as_ref().and_then(|x| x.get(fp)).and_then(|v| v.as_f64())
    }

    fn dark(&self, b: &Value, strict: bool) -> f64 {
        match self.lum(gs(b, "file_path")) {
            Some(v) if v >= 0.0 => {
                if v < 0.12 {
                    2.0
                } else if strict && v < 0.2 {
                    1.0
                } else {
                    0.0
                }
            }
            _ => 0.0,
        }
    }

    /// Best logo, text-free backdrop, key art with the title baked in, hero still and a ranked list of backdrops.
    pub fn pick_art(&self, images: &Value) -> Map<String, Value> {
        let mut out = Map::new();
        for k in ["logo", "backdrop", "backdropText", "poster", "hero", "heroHd"] {
            out.insert(k.into(), Value::Null);
        }
        out.insert("backdrops".into(), json!([]));
        out.insert("_lumWant".into(), json!([]));
        let fp = |v: &Value, size: &str| self.img(v.get("file_path"), size);
        let va = |x: &Value| gf(x, "vote_average");
        let vc = |x: &Value| gf(x, "vote_count");
        let w = |x: &Value| gf(x, "width");
        let small = |x: &Value| b2f((if w(x) != 0.0 { w(x) } else { 1920.0 }) < 1280.0);

        let logos: Vec<&Value> = garr(images, "logos").iter().filter(|l| truthy(l.get("file_path"))).collect();
        let mut en: Vec<&Value> = logos.iter().filter(|l| iso(l) == Some("en")).cloned().collect();
        if en.is_empty() {
            en = logos.iter().filter(|l| matches!(iso(l), None | Some(""))).cloned().collect();
        }
        if !en.is_empty() {
            let en = sorted_by(&en, &|l| {
                let p = gs(l, "file_path").to_lowercase();
                vec![b2f(!(p.ends_with(".png") || p.ends_with(".svg"))), -va(l), -w(l)]
            });
            out.insert("logo".into(), fp(en[0], "w500"));
        }
        let backs: Vec<&Value> = garr(images, "backdrops").iter().filter(|b| truthy(b.get("file_path"))).collect();
        let clean_all: Vec<&Value> = backs.iter().filter(|b| matches!(iso(b), None | Some("") | Some("xx"))).cloned().collect();
        let lum_want: Vec<Value> = sorted_by(&clean_all, &|b| vec![shape(b), -va(b)]).iter().take(4).map(|b| getn(b, "file_path")).collect();
        out.insert("_lumWant".into(), json!(lum_want));
        let clean = sorted_by(&clean_all, &|b| vec![shape(b), self.dark(b, false), small(b), -pyround(va(b), 1), -vc(b), -w(b)]);
        let text_src: Vec<&Value> = backs.iter().filter(|b| !matches!(iso(b), None | Some("") | Some("xx"))).cloned().collect();
        let text = sorted_by(&text_src, &|b| vec![b2f(iso(b) != Some("en")), b2f(w(b) < 1280.0), shape(b), -pyround(va(b), 2), -vc(b), -w(b)]);
        if !clean.is_empty() {
            out.insert("backdrop".into(), fp(clean[0], "w1280"));
            out.insert("clean".into(), fp(clean[0], "w780"));
            out.insert("cleanLarge".into(), fp(clean[0], "w1280"));
            let hero = sorted_by(&clean_all, &|b| vec![shape(b), self.dark(b, true), small(b), -pyround(va(b), 1), -vc(b)]);
            out.insert("hero".into(), fp(hero[0], "w1280"));
            out.insert("heroHd".into(), fp(hero[0], "original"));
            out.insert("backdrops".into(), json!(hero.iter().take(5).map(|b| fp(b, "w1280")).collect::<Vec<_>>()));
        }
        if !text.is_empty() {
            let t0 = text[0];
            out.insert("backdropText".into(), fp(t0, "w1280"));
            out.insert("backdropTextCard".into(), fp(t0, "w780"));
            let tier = (if iso(t0) == Some("en") { 40 } else { 34 }) + (if w(t0) >= 1280.0 { 0 } else { -3 });
            out.insert("backdropTextTier".into(), json!(tier));
        }
        let posters: Vec<&Value> = garr(images, "posters").iter().filter(|x| truthy(x.get("file_path"))).collect();
        let p_en: Vec<&Value> = posters.iter().filter(|x| iso(x) == Some("en")).cloned().collect();
        let p_none: Vec<&Value> = posters.iter().filter(|x| !truthy(x.get("iso_639_1"))).cloned().collect();
        let pen = if !p_en.is_empty() {
            best(&p_en)
        } else if !p_none.is_empty() {
            best(&p_none)
        } else {
            best(&posters)
        };
        if !pen.is_empty() {
            out.insert("poster".into(), fp(pen[0], "w500"));
            out.insert("posterKind".into(), json!(if !truthy(pen[0].get("iso_639_1")) { "clean" } else { "text" }));
        }
        out
    }

    // ------------------------------------------------------------ fanart.tv
    fn cfg_key(&self, name: &str) -> String {
        let cfg = read_json(&self.config);
        crate::tmdb::clean_key(cfg.get(name).and_then(|v| v.as_str()).unwrap_or(""))
    }

    pub fn fanart_on(&self) -> bool {
        !self.cfg_key("fanart_api_key").is_empty() || !self.cfg_key("fanart_client_key").is_empty()
    }

    fn fanart_file(&self, k: &str, tid: i64) -> PathBuf {
        self.data.join("fanart_cache").join(format!("{}_{}.json", k, tid))
    }

    /// {thumb, logoHd}: best English (or no-language) landscape thumb with the title on it, and HD clear logo.
    fn pick_fanart(data: &Value, k: &str) -> Map<String, Value> {
        let best = |field: &str| -> Value {
            let lang = |x: &Value| -> i64 {
                match x.get("lang").and_then(|l| l.as_str()) {
                    Some("en") => 0,
                    Some("") | Some("00") | None => 1,
                    _ => 2,
                }
            };
            let mut lst: Vec<&Value> = garr(data, field).iter().filter(|x| x.is_object() && truthy(x.get("url")) && lang(x) < 2).collect();
            let likes = |x: &Value| -> i64 { x.get("likes").map(|l| l.as_i64().unwrap_or_else(|| l.as_str().and_then(|s| s.parse().ok()).unwrap_or(0))).unwrap_or(0) };
            lst.sort_by_key(|x| (lang(x), -likes(x)));
            match lst.first() {
                Some(x) => {
                    let u = gs(x, "url");
                    json!(if u.starts_with("http") { u.to_string() } else { format!("{}{}", FANART_ASSETS, u.trim_start_matches('/')) })
                }
                None => Value::Null,
            }
        };
        let mut m = Map::new();
        if k == "movie" {
            m.insert("thumb".into(), best("moviethumb"));
            m.insert("logoHd".into(), best("hdmovielogo"));
        } else {
            m.insert("thumb".into(), best("tvthumb"));
            m.insert("logoHd".into(), best("hdtvlogo"));
        }
        m
    }

    pub(super) fn fanart_cached(&self, k: &str, tid: i64) -> Option<Map<String, Value>> {
        let f = self.fanart_file(k, tid);
        let age = f.metadata().and_then(|m| m.modified()).ok().and_then(|t| t.elapsed().ok()).map(|d| d.as_secs_f64())?;
        if age < 14.0 * 86400.0 {
            Some(Catalog::pick_fanart(&read_json(&f), k))
        } else {
            None
        }
    }

    /// fanart.tv picks from the disk cache whatever its age (only the fields that have a picture)
    fn fanart_any(&self, k: &str, tid: i64) -> Map<String, Value> {
        let f = self.fanart_file(k, tid);
        if !f.exists() {
            return Map::new();
        }
        Catalog::pick_fanart(&read_json(&f), k).into_iter().filter(|(_, v)| truthy(Some(v))).collect()
    }

    fn fanart_get(&self, path: &str) -> Result<Value, ()> {
        let (key, ck) = (self.cfg_key("fanart_api_key"), self.cfg_key("fanart_client_key"));
        let mut ps: Vec<(String, Value)> = vec![];
        if !key.is_empty() {
            ps.push(("api_key".into(), json!(key)));
        }
        if !ck.is_empty() {
            ps.push(("client_key".into(), json!(ck)));
        }
        let base = std::env::var("FANART_BASE").ok().filter(|s| !s.is_empty()).unwrap_or_else(|| "https://webservice.fanart.tv/v3".to_string());
        let url = format!("{}{}?{}", base, path, crate::tmdb::urlencode(&ps));
        match self.fanart_agent.get(&url).set("User-Agent", "Nimbus").set("Accept", "application/json").call() {
            Ok(r) => {
                let text = r.into_string().map_err(|_| ())?;
                if text.trim().is_empty() {
                    Ok(json!({}))
                } else {
                    serde_json::from_str(&text).map_err(|_| ())
                }
            }
            Err(ureq::Error::Status(404, _)) => Ok(json!({})),
            Err(_) => Err(()),
        }
    }

    /// fanart.tv art for a TMDB title, cached 14 days. Empty on any error (tried again later).
    pub(super) fn fanart_art(&self, k: &str, tid: i64) -> Map<String, Value> {
        if let Some(hit) = self.fanart_cached(k, tid) {
            return hit;
        }
        let f = self.fanart_file(k, tid);
        let fallback = |f: &PathBuf| if f.exists() { Catalog::pick_fanart(&read_json(f), k) } else { Map::new() };
        let data = if k == "movie" {
            self.fanart_get(&format!("/movies/{}", tid))
        } else {
            match self.tc(&format!("/tv/{}/external_ids", tid), &json!({}), 30.0 * 86400.0) {
                Ok(ext) => match gi(&ext, "tvdb_id").filter(|x| *x != 0) {
                    Some(tv) => self.fanart_get(&format!("/tv/{}", tv)),
                    None => Ok(json!({})),
                },
                Err(_) => Err(()),
            }
        };
        match data {
            Ok(d) => {
                let d = if d.is_object() { d } else { json!({}) };
                let _ = write_json(&f, &d);
                Catalog::pick_fanart(&d, k)
            }
            Err(()) => fallback(&f),
        }
    }

    // ------------------------------------------------------------ art cache
    fn art_mem_get(&self, key: &str) -> Option<Map<String, Value>> {
        self.art_mem.lock().unwrap_or_else(|e| e.into_inner()).get(key).cloned()
    }

    fn art_params() -> Value {
        json!({"include_image_language": "en,null", "language": ""})
    }

    /// Art from the cache only - never touches the network.
    pub fn cached_art(&self, kind: &str, tid: i64, need_fanart: bool) -> Option<Map<String, Value>> {
        let k = kk(kind);
        let key = format!("{}:{}", k, tid);
        if let Some(a) = self.art_mem_get(&key) {
            return Some(a);
        }
        let f = self.tmdb.cache_path(&format!("/{}/{}/images", k, tid), &super::params_of(&Catalog::art_params()));
        if !f.exists() {
            return None;
        }
        let mut a = self.pick_art(&read_json(&f));
        if self.fanart_on() {
            let fa = match self.fanart_cached(k, tid) {
                Some(fa) => fa,
                None => {
                    if need_fanart {
                        return None; // TMDB art cached but fanart.tv not looked up (recently) yet
                    }
                    self.fanart_any(k, tid)
                }
            };
            a.extend(fa);
        } else {
            a.extend(self.fanart_any(k, tid));
        }
        self.art_mem.lock().unwrap_or_else(|e| e.into_inner()).insert(key, a.clone());
        Some(a)
    }

    /// Art for a TMDB title (disk-cached 14 days); empty when TMDB can't be asked.
    pub fn title_art(&self, kind: &str, tid: i64) -> Map<String, Value> {
        let k = kk(kind);
        let im = match self.tc(&format!("/{}/{}/images", k, tid), &Catalog::art_params(), 14.0 * 86400.0) {
            Ok(im) => im,
            Err(_) => return Map::new(),
        };
        let mut a = self.pick_art(&im);
        if self.fanart_on() {
            a.extend(self.fanart_art(k, tid));
        }
        for (x, v) in self.fanart_any(k, tid) {
            if !truthy(a.get(&x)) {
                a.insert(x, v);
            }
        }
        self.art_mem.lock().unwrap_or_else(|e| e.into_inner()).insert(format!("{}:{}", k, tid), a.clone());
        a
    }

    /// Public shape of one title's art (see API_NOTES.md).
    pub fn art_entry(&self, a: Option<&Map<String, Value>>) -> Map<String, Value> {
        let empty = Map::new();
        let a = a.unwrap_or(&empty);
        let g = |k: &str| a.get(k).cloned().unwrap_or(Value::Null);
        let has = |k: &str| truthy(a.get(k));
        let mut out = Map::new();
        for f in ["logo", "backdrop", "backdropText", "poster"] {
            out.insert(f.into(), g(f));
        }
        out.insert("backdropKind".into(), if has("backdrop") { json!("clean") } else { Value::Null });
        out.insert("backdropTextKind".into(), if has("backdropText") { json!("text") } else { Value::Null });
        out.insert("posterKind".into(), if has("poster") { g("posterKind") } else { Value::Null });
        out.insert("heroImage".into(), g("hero"));
        out.insert("heroImageHd".into(), g("heroHd"));
        out.insert(
            "heroKind".into(),
            if has("hero") {
                json!("clean")
            } else if has("backdropText") {
                json!("text")
            } else {
                Value::Null
            },
        );
        out.insert("backdrops".into(), if has("backdrops") { g("backdrops") } else { json!([]) });
        if self.fanart_on() || has("thumb") || has("logoHd") {
            out.insert("thumb".into(), g("thumb"));
            out.insert("logoHd".into(), g("logoHd"));
            out.insert("thumbKind".into(), if has("thumb") { json!("text") } else { Value::Null });
        }
        out
    }

    // ------------------------------------------------------------ the persisted card choice
    fn card_tier(c: &Map<String, Value>, a: &Map<String, Value>) -> i64 {
        let url = c.get("cardImage").and_then(|x| x.as_str()).unwrap_or("");
        if url.is_empty() {
            return 0;
        }
        match c.get("cardImageKind").and_then(|x| x.as_str()) {
            Some("text") => {
                if url.contains("fanart") || a.get("thumb").and_then(|x| x.as_str()) == Some(url) {
                    TIER_FANART
                } else {
                    a.get("backdropTextTier").and_then(|x| x.as_i64()).filter(|x| *x != 0).unwrap_or(38)
                }
            }
            Some("clean") => {
                if truthy(c.get("cardLogo")) {
                    TIER_CLEAN_LOGO
                } else {
                    TIER_CLEAN
                }
            }
            _ => 10,
        }
    }

    fn stable_card(&self, key: Option<&str>, c: &mut Map<String, Value>, a: &Map<String, Value>) {
        let tier = Catalog::card_tier(c, a);
        let key = match key {
            Some(k) => k,
            None => {
                c.insert("cardTier".into(), json!(tier));
                c.insert("cardPinned".into(), json!(false));
                return;
            }
        };
        let mut st = self.art_choice.lock().unwrap_or_else(|e| e.into_inner());
        if st.is_none() {
            *st = Some(read_json(&self.data.join("artchoice.json")).as_object().cloned().unwrap_or_default());
        }
        let d = match st.as_mut() {
            Some(d) => d,
            None => return,
        };
        if let Some(rec) = d.get(key) {
            let rt = gi(rec, "tier").unwrap_or(0);
            if truthy(rec.get("cardImage")) && (truthy(rec.get("pinned")) || rt >= tier) {
                for x in CARD_FIELDS {
                    c.insert(x.into(), getn(rec, x));
                }
                c.insert("cardTier".into(), json!(rt));
                c.insert("cardPinned".into(), json!(truthy(rec.get("pinned"))));
                return;
            }
        }
        c.insert("cardTier".into(), json!(tier));
        c.insert("cardPinned".into(), json!(false));
        let http = c.get("cardImage").and_then(|x| x.as_str()).map(|s| s.starts_with("http")).unwrap_or(false);
        if tier >= TIER_CLEAN && http {
            let mut rec = Map::new();
            for x in CARD_FIELDS {
                rec.insert(x.into(), c.get(x).cloned().unwrap_or(Value::Null));
            }
            rec.insert("tier".into(), json!(tier));
            rec.insert("pinned".into(), json!(false));
            rec.insert("t".into(), json!(now() as i64));
            d.insert(key.to_string(), Value::Object(rec));
            let _ = write_json(&self.data.join("artchoice.json"), &Value::Object(d.clone()));
        }
    }

    pub fn art_choice_key(kind: &str, tid: i64) -> Option<String> {
        if tid == 0 {
            None
        } else {
            Some(format!("{}:{}", kk(kind), tid))
        }
    }

    /// The recommended card + hero picture for a catalogue title (no local library art).
    pub fn card_fields(&self, a: Option<&Map<String, Value>>, key: Option<&str>) -> Map<String, Value> {
        self.card_fields_local(a, None, key)
    }

    /// `local` = the library title (its own logo / backdrop / episode thumbs), used when TMDB has no picture.
    pub fn card_fields_local(&self, a: Option<&Map<String, Value>>, local: Option<&Value>, key: Option<&str>) -> Map<String, Value> {
        let none = Value::Null;
        let local = local.unwrap_or(&none);
        let lget = |k: &str| -> Value { local.get(k).filter(|v| truthy(Some(*v))).cloned().unwrap_or(Value::Null) };
        let empty = Map::new();
        let a = a.unwrap_or(&empty);
        let g = |k: &str| a.get(k).cloned().unwrap_or(Value::Null);
        let has = |k: &str| truthy(a.get(k));
        let logo = if truthy(local.get("logo")) { lget("logo") } else if has("logoHd") { g("logoHd") } else if has("logo") { g("logo") } else { Value::Null };
        let has_logo = truthy(Some(&logo));
        let mut c = Map::new();
        for k in ["cardImage", "cardImageHd", "cardImageKind", "cardLogo"] {
            c.insert(k.into(), Value::Null);
        }
        c.insert("cardNeedsTitle".into(), json!(true));
        for k in ["heroImage", "heroImageHd", "heroKind"] {
            c.insert(k.into(), Value::Null);
        }
        c.insert("heroLogo".into(), logo.clone());
        let clean_or_backdrop = if has("clean") { g("clean") } else { g("backdrop") };
        if has("thumb") {
            c.insert("cardImage".into(), g("thumb"));
            c.insert("cardImageHd".into(), g("thumb"));
            c.insert("cardImageKind".into(), json!("text"));
            c.insert("cardNeedsTitle".into(), json!(false));
        } else if has("backdropText") {
            c.insert("cardImage".into(), if has("backdropTextCard") { g("backdropTextCard") } else { g("backdropText") });
            c.insert("cardImageHd".into(), g("backdropText"));
            c.insert("cardImageKind".into(), json!("text"));
            c.insert("cardNeedsTitle".into(), json!(false));
        } else if has("backdrop") && has_logo {
            c.insert("cardImage".into(), clean_or_backdrop);
            c.insert("cardImageHd".into(), g("backdrop"));
            c.insert("cardImageKind".into(), json!("clean"));
            c.insert("cardLogo".into(), logo.clone());
            c.insert("cardNeedsTitle".into(), json!(false));
        } else if has("backdrop") {
            c.insert("cardImage".into(), clean_or_backdrop);
            c.insert("cardImageHd".into(), g("backdrop"));
            c.insert("cardImageKind".into(), json!("clean"));
        } else {
            let mut lb = lget("backdrop");
            if lb.is_null() && local.get("type").and_then(|t| t.as_str()) == Some("show") {
                lb = garr(local, "episodes").iter().map(|e| e.get("thumb").cloned().unwrap_or(Value::Null)).find(|t| truthy(Some(t))).unwrap_or(Value::Null);
            }
            if !lb.is_null() {
                // a frame grabbed from the video has no title in it; a backdrop image file in the folder is unknown
                let text = crate::util::py_str(Some(&lb));
                let kind = if text.starts_with("/api/thumb") || text.contains("epthumb") { "frame" } else { "unknown" };
                c.insert("cardImage".into(), lb.clone());
                c.insert("cardImageHd".into(), lb);
                c.insert("cardImageKind".into(), json!(kind));
                c.insert("cardLogo".into(), local.get("logo").cloned().unwrap_or(Value::Null));
                c.insert("cardNeedsTitle".into(), json!(!truthy(local.get("logo"))));
            }
        }
        self.stable_card(key, &mut c, a);
        if has("hero") {
            c.insert("heroImage".into(), g("hero"));
            c.insert("heroImageHd".into(), g("heroHd"));
            c.insert("heroKind".into(), json!("clean"));
        } else if has("backdropText") {
            c.insert("heroImage".into(), g("backdropText"));
            c.insert("heroImageHd".into(), g("backdropText"));
            c.insert("heroKind".into(), json!("text"));
            c.insert("heroLogo".into(), Value::Null);
        } else if truthy(local.get("backdrop")) {
            let lb = lget("backdrop");
            let frame = crate::util::py_str(Some(&lb)).starts_with("/api/thumb");
            c.insert("heroImage".into(), lb.clone());
            c.insert("heroImageHd".into(), lb);
            c.insert("heroKind".into(), json!(if frame { "frame" } else { "unknown" }));
        }
        c
    }

    /// Cache-only card fields for a list item. artCached false = not looked up yet (warmed in the background).
    pub fn card_from_cache(&self, kind: &str, tid: i64) -> Map<String, Value> {
        let mut out = Map::new();
        let a = match self.art_mem_get(&format!("{}:{}", kk(kind), tid)).or_else(|| self.cached_art(kind, tid, false)) {
            Some(a) => a,
            None => {
                out.insert("artCached".into(), json!(false));
                return out;
            }
        };
        out.insert("artCached".into(), json!(true));
        if truthy(a.get("backdrop")) {
            out.insert("backdropClean".into(), if truthy(a.get("clean")) { a["clean"].clone() } else { a["backdrop"].clone() });
        }
        let cf = self.card_fields(Some(&a), Catalog::art_choice_key(kind, tid).as_deref());
        for x in ["cardImage", "cardImageHd", "cardImageKind", "cardLogo", "cardNeedsTitle", "cardTier", "cardPinned"] {
            out.insert(x.into(), cf.get(x).cloned().unwrap_or(Value::Null));
        }
        if truthy(a.get("logo")) {
            out.insert("logo".into(), a["logo"].clone());
        }
        out
    }

    pub fn art_pending(&self) -> usize {
        let w = self.awarm.lock().unwrap_or_else(|e| e.into_inner());
        w.queue.len() + w.inflight
    }

    /// Queue titles whose card art isn't cached; a background dispatcher fetches up to 6 at a time.
    pub fn warm_art(self: &Arc<Self>, keys: &[(String, i64)], front: bool) {
        if keys.is_empty() || !self.has_key() {
            return;
        }
        let t = now();
        {
            let mut w = self.awarm.lock().unwrap_or_else(|e| e.into_inner());
            for (kind, tid) in keys {
                let key = (if kind == "show" || kind == "tv" { "show".to_string() } else { "movie".to_string() }, *tid);
                if w.queued.contains(&key) || t - w.tried.get(&key).copied().unwrap_or(0.0) < 600.0 {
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
        std::thread::spawn(move || loop {
            let key = {
                let mut w = me.awarm.lock().unwrap_or_else(|e| e.into_inner());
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
                    let _ = me2.title_art(&key.0, key.1);
                    let mut w = me2.awarm.lock().unwrap_or_else(|e| e.into_inner());
                    w.inflight = w.inflight.saturating_sub(1);
                    w.queued.remove(&key);
                });
            }
            std::thread::sleep(std::time::Duration::from_millis(100));
        });
    }

    /// /api/art: ids like ["movie:603", "show:1399"] (max 40) -> {id: art + card fields}. Cached ones come back at
    /// once; the rest are fetched 16 at a time for up to `wait` seconds (`early`: stop sooner once some are done).
    /// Returns (art, ids still loading). Library ids ("lib:…") get the title's own pictures as a fallback.
    pub fn batch_art(self: &Arc<Self>, ids: &[String], wait: f64, early: Option<f64>, library: &dyn Fn() -> Value) -> (Value, Vec<String>) {
        let mut uniq: Vec<String> = vec![];
        for i in ids {
            if !i.is_empty() && !uniq.contains(i) {
                uniq.push(i.clone());
            }
            if uniq.len() >= 40 {
                break;
            }
        }
        // library ids ("lib:<title id>", also a merged copy's id) -> the title
        let lib_val = if uniq.iter().any(|i| i.starts_with("lib:")) { library() } else { Value::Null };
        let mut lib_titles: Vec<(String, &Value)> = vec![];
        for i in uniq.iter().filter(|i| i.starts_with("lib:")) {
            let tid = &i[4..];
            let listed = |t: &Value, k: &str| garr(t, k).iter().any(|c| c.as_str() == Some(tid));
            if let Some(t) = garr(&lib_val, "titles").iter().find(|t| gs(t, "id") == tid || listed(*t, "copies") || listed(*t, "merged")) {
                lib_titles.push((i.clone(), t));
            }
        }
        let mut want: Vec<(String, String, i64)> = vec![];
        for i in &uniq {
            if let Some((_, t)) = lib_titles.iter().find(|(l, _)| l == i) {
                let tid = match t.get("tmdbId") {
                    Some(Value::String(s)) => s.trim().parse::<i64>().ok(),
                    Some(v) => v.as_i64().or_else(|| v.as_f64().map(|f| f as i64)),
                    None => None,
                };
                if let Some(tid) = tid.filter(|_| truthy(t.get("tmdbId"))) {
                    want.push((i.clone(), if gs(t, "type") == "show" { "show".to_string() } else { "movie".to_string() }, tid));
                }
                continue;
            }
            let mut parts = i.splitn(2, ':');
            let kind = parts.next().unwrap_or("");
            let num = parts.next().unwrap_or("");
            if matches!(kind, "movie" | "show" | "tv") && !num.is_empty() && num.bytes().all(|b| b.is_ascii_digit()) {
                if let Ok(tid) = num.parse::<i64>() {
                    want.push((i.clone(), if kind != "movie" { "show".to_string() } else { "movie".to_string() }, tid));
                }
            }
        }
        let mut out: Map<String, Value> = Map::new();
        let mut todo: Vec<(String, String, i64)> = vec![];
        for (i, kind, tid) in &want {
            match self.cached_art(kind, *tid, true) {
                Some(a) => {
                    out.insert(i.clone(), Value::Object(self.art_entry(Some(&a))));
                }
                None => todo.push((i.clone(), kind.clone(), *tid)),
            }
        }
        let mut pending: Vec<String> = vec![];
        if !todo.is_empty() && self.has_key() {
            let (tx, rx) = std::sync::mpsc::channel::<(String, Map<String, Value>)>();
            let slots = Arc::new(std::sync::Mutex::new(todo.clone()));
            for _ in 0..std::cmp::min(16, todo.len()) {
                let (me, tx, slots) = (self.clone(), tx.clone(), slots.clone());
                std::thread::spawn(move || loop {
                    let job = slots.lock().unwrap_or_else(|e| e.into_inner()).pop();
                    let (id, kind, tid) = match job {
                        Some(j) => j,
                        None => break,
                    };
                    let a = me.title_art(&kind, tid);
                    let _ = tx.send((id, a));
                });
            }
            drop(tx);
            let started = std::time::Instant::now();
            let mut left: HashSet<String> = todo.iter().map(|x| x.0.clone()).collect();
            while !left.is_empty() {
                let el = started.elapsed().as_secs_f64();
                if el >= wait || early.map(|e| el >= e && left.len() < todo.len()).unwrap_or(false) {
                    break;
                }
                let step = (wait - el).min(0.25).max(0.01);
                if let Ok((id, a)) = rx.recv_timeout(std::time::Duration::from_secs_f64(step)) {
                    left.remove(&id);
                    out.insert(id, Value::Object(self.art_entry(Some(&a))));
                }
            }
            pending = todo.iter().map(|x| x.0.clone()).filter(|i| left.contains(i)).collect();
        } else {
            for (i, kind, tid) in &todo {
                if let Some(a) = self.cached_art(kind, *tid, false) {
                    out.insert(i.clone(), Value::Object(self.art_entry(Some(&a))));
                }
            }
        }
        for (i, t) in lib_titles.iter() {
            // library ids also get the recommended card / hero picture
            let w = want.iter().find(|w| &w.0 == i);
            let a = w.and_then(|(_, kind, tid)| self.art_mem_get(&format!("{}:{}", kk(kind), tid)).or_else(|| self.cached_art(kind, *tid, false)));
            let key = w.and_then(|(_, kind, tid)| Catalog::art_choice_key(kind, *tid));
            let mut o = match out.get(i) {
                Some(Value::Object(o)) if !o.is_empty() => o.clone(),
                _ => self.art_entry(None),
            };
            o.insert("tmdbId".into(), t.get("tmdbId").cloned().unwrap_or(Value::Null));
            for (k, v) in self.card_fields_local(a.as_ref(), Some(*t), key.as_deref()) {
                o.insert(k, v);
            }
            for (k, v) in crate::libmeta::library_meta(self, t) {
                o.insert(k, v);
            }
            if !o.contains_key("hd") {
                o.insert("hd".into(), t.get("hd").cloned().unwrap_or(Value::Null)); // null = not measured yet
            }
            out.insert(i.clone(), Value::Object(o));
        }
        for i in uniq.iter().filter(|i| i.starts_with("lib:")) {
            if !lib_titles.iter().any(|(l, _)| l == i) {
                out.insert(i.clone(), json!({"error": "not found"}));
            }
        }
        let mut need: Vec<(String, i64)> = vec![];
        for (i, kind, tid) in &want {
            if i.starts_with("lib:") {
                continue;
            }
            if let Some(Value::Object(o)) = out.get_mut(i) {
                let a = self.art_mem_get(&format!("{}:{}", kk(kind), tid)).or_else(|| self.cached_art(kind, *tid, false));
                for (k, v) in self.card_fields(a.as_ref(), Catalog::art_choice_key(kind, *tid).as_deref()) {
                    o.insert(k, v);
                }
                for (k, v) in self.meta_fields(kind, *tid) {
                    o.insert(k, v);
                }
                o.insert("hd".into(), json!(true));
            }
            if self.meta_cached(kind, *tid).is_none() {
                need.push((kind.clone(), *tid));
            }
        }
        self.warm_meta(&need, false);
        (Value::Object(out), pending)
    }
}

/// "movie:603" / "show:1399" / "tv:1399" -> ("movie" | "tv", id)
fn parse_art_key(key: &str) -> Option<(&'static str, i64)> {
    let (kind, tid) = key.split_once(':')?;
    let tid = tid.trim().parse::<i64>().ok().filter(|t| *t != 0)?;
    Some((if kind == "show" || kind == "tv" { "tv" } else { "movie" }, tid))
}

impl Catalog {
    /// Only TMDB / fanart.tv image URLs (the same hosts the candidates come from) can be pinned.
    fn art_url_ok(&self, u: &str) -> bool {
        let bases = ["https://image.tmdb.org/", "https://assets.fanart.tv/", self.img_base.as_str(), FANART_ASSETS];
        bases.iter().any(|b| !b.is_empty() && u.starts_with(*b)) && u.chars().count() < 600 && !u.chars().any(|c| "\"'<> ".contains(c))
    }

    fn art_choice_with<R>(&self, f: impl FnOnce(&mut Map<String, Value>) -> R) -> R {
        let mut st = self.art_choice.lock().unwrap_or_else(|e| e.into_inner());
        if st.is_none() {
            *st = Some(read_json(&self.data.join("artchoice.json")).as_object().cloned().unwrap_or_default());
        }
        let mut empty = Map::new();
        f(st.as_mut().unwrap_or(&mut empty))
    }

    /// The host picks a picture for a title's cards: {key, url, urlHd?, kind: text|clean, logo?} or {key, reset: true}.
    pub fn pin_card_art(&self, body: &Value) -> Result<Value, String> {
        let (k, tid) = parse_art_key(&crate::util::py_str(body.get("key"))).ok_or_else(|| "Unknown title".to_string())?;
        let key = format!("{}:{}", k, tid);
        let save = |d: &mut Map<String, Value>| {
            let _ = write_json(&self.data.join("artchoice.json"), &Value::Object(d.clone()));
        };
        if truthy(body.get("reset")) {
            self.art_choice_with(|d| {
                d.shift_remove(&key);
                save(d);
            });
            self.art_mem.lock().unwrap_or_else(|e| e.into_inner()).remove(&key);
            return Ok(json!({"ok": true, "reset": true}));
        }
        let text = |f: &str| -> String { body.get(f).filter(|v| truthy(Some(*v))).map(|v| crate::util::py_str(Some(v))).unwrap_or_default() };
        let url = text("url");
        if !self.art_url_ok(&url) {
            return Err("Pick one of the suggested pictures".into());
        }
        let mut hd = text("urlHd");
        if hd.is_empty() || !self.art_url_ok(&hd) {
            hd = url.clone();
        }
        let kind = if body.get("kind").and_then(|x| x.as_str()) == Some("text") { "text" } else { "clean" };
        let logo = Some(text("logo")).filter(|l| !l.is_empty() && self.art_url_ok(l));
        let mut rec = Map::new();
        rec.insert("cardImage".into(), json!(url));
        rec.insert("cardImageHd".into(), json!(hd));
        rec.insert("cardImageKind".into(), json!(kind));
        rec.insert("cardLogo".into(), if kind == "clean" { json!(logo) } else { Value::Null });
        rec.insert("cardNeedsTitle".into(), json!(kind == "clean" && logo.is_none()));
        let mut choice = Map::new();
        for x in CARD_FIELDS {
            choice.insert(x.into(), rec.get(x).cloned().unwrap_or(Value::Null));
        }
        rec.insert("tier".into(), json!(100));
        rec.insert("pinned".into(), json!(true));
        rec.insert("t".into(), json!(now() as i64));
        self.art_choice_with(|d| {
            d.insert(key.clone(), Value::Object(rec));
            save(d);
        });
        Ok(json!({"ok": true, "choice": choice}))
    }

    /// Every picture that could be a title's card, for the host's artwork picker.
    pub fn art_candidates(&self, key: &str) -> Result<Value, String> {
        let (k, tid) = parse_art_key(key).ok_or_else(|| "Unknown title".to_string())?;
        let key = format!("{}:{}", k, tid);
        let mut out: Vec<Value> = vec![];
        let mut seen: HashSet<String> = HashSet::new();
        let mut add = |url: Value, hd: Value, kind: &str, source: &str, label: String, w: Value, h: Value, votes: Value, lang: Value| {
            if let Some(u) = url.as_str().filter(|u| !u.is_empty()) {
                if seen.insert(u.to_string()) {
                    let hd = if truthy(Some(&hd)) { hd } else { url.clone() };
                    out.push(json!({"url": url, "urlHd": hd, "kind": kind, "source": source, "label": label, "width": w, "height": h, "votes": votes, "lang": lang}));
                }
            }
        };
        let path = format!("/{}/{}/images", k, tid);
        let im = match self.tc(&path, &Catalog::art_params(), 14.0 * 86400.0) {
            Ok(v) => v,
            Err(_) => read_json(&self.tmdb.cache_path(&path, &super::params_of(&Catalog::art_params()))),
        };
        let a = self.pick_art(&im);
        let logo = a.get("logo").cloned().unwrap_or(Value::Null);
        if self.fanart_on() {
            let _ = self.fanart_art(k, tid);
        }
        let fa_raw = read_json(&self.fanart_file(k, tid));
        for x in garr(&fa_raw, if k == "movie" { "moviethumb" } else { "tvthumb" }).iter().take(24) {
            let u = gs(x, "url");
            if x.is_object() && !u.is_empty() {
                let u = json!(if u.starts_with("http") { u.to_string() } else { format!("{}{}", FANART_ASSETS, u.trim_start_matches('/')) });
                let likes = match x.get("likes") {
                    Some(Value::String(s)) => s.trim().parse::<i64>().unwrap_or(0),
                    Some(v) => v.as_i64().unwrap_or(0),
                    None => 0,
                };
                add(u.clone(), u, "text", "fanart", "fanart.tv thumbnail".to_string(), json!(1000), json!(562), json!(likes), getn(x, "lang"));
            }
        }
        let backs: Vec<&Value> = garr(&im, "backdrops").iter().filter(|b| truthy(b.get("file_path"))).collect();
        let no_lang = |b: &Value| -> bool { matches!(b.get("iso_639_1"), None | Some(Value::Null)) || matches!(gs(b, "iso_639_1"), "" | "xx") && b.get("iso_639_1").map(|v| v.is_string()).unwrap_or(false) };
        let rank = |x: &&Value, y: &&Value| -> std::cmp::Ordering {
            let o = |f: &str| gf(y, f).partial_cmp(&gf(x, f)).unwrap_or(std::cmp::Ordering::Equal);
            o("vote_average").then(o("vote_count")).then(o("width"))
        };
        let mut texts: Vec<&Value> = backs.iter().copied().filter(|b| !no_lang(*b)).collect();
        texts.sort_by(rank);
        for b in texts.into_iter().take(24) {
            let lang = gs(b, "iso_639_1");
            let label = if lang != "en" { format!("Key art ({})", lang) } else { "Key art".to_string() };
            add(self.img(b.get("file_path"), "w780"), self.img(b.get("file_path"), "w1280"), "text", "tmdb-keyart", label, getn(b, "width"), getn(b, "height"), getn(b, "vote_count"), getn(b, "iso_639_1"));
        }
        let mut cleans: Vec<&Value> = backs.iter().copied().filter(|b| no_lang(*b)).collect();
        cleans.sort_by(rank);
        let label = if truthy(Some(&logo)) { "Still + logo" } else { "Still" };
        for b in cleans.into_iter().take(24) {
            add(self.img(b.get("file_path"), "w780"), self.img(b.get("file_path"), "w1280"), "clean", "tmdb-backdrop", label.to_string(), getn(b, "width"), getn(b, "height"), getn(b, "vote_count"), Value::Null);
        }
        let rec = self.art_choice_with(|d| d.get(&key).cloned()).filter(|r| truthy(Some(r)));
        let current = match &rec {
            Some(r) => {
                let mut c = Map::new();
                for x in CARD_FIELDS {
                    c.insert(x.into(), getn(r, x));
                }
                Value::Object(c)
            }
            None => Value::Null,
        };
        let pinned = rec.as_ref().map(|r| truthy(r.get("pinned"))).unwrap_or(false);
        Ok(json!({"key": key, "logo": logo, "candidates": out, "current": current, "pinned": pinned}))
    }
}


#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn picks_like_the_python_server() {
        let dir = std::env::temp_dir().join(format!("nimbus-arttest-{}", std::process::id()));
        let _ = std::fs::create_dir_all(&dir);
        let cat = Catalog::new(dir.clone(), dir.join("config.json"));
        let images = json!({
            "logos": [{"file_path": "/l1.svg", "iso_639_1": "fr", "vote_average": 9.0}, {"file_path": "/l2.png", "iso_639_1": "en", "vote_average": 5.0, "width": 500},
                      {"file_path": "/l3.jpg", "iso_639_1": "en", "vote_average": 8.0, "width": 900}],
            "backdrops": [{"file_path": "/wide.jpg", "iso_639_1": null, "aspect_ratio": 2.4, "vote_average": 9.0, "width": 3840},
                          {"file_path": "/ok.jpg", "iso_639_1": null, "aspect_ratio": 1.778, "vote_average": 5.2, "vote_count": 3, "width": 1920},
                          {"file_path": "/small.jpg", "aspect_ratio": 1.778, "vote_average": 9.9, "width": 800},
                          {"file_path": "/key-de.jpg", "iso_639_1": "de", "aspect_ratio": 1.778, "vote_average": 9.0, "width": 1920},
                          {"file_path": "/key-en.jpg", "iso_639_1": "en", "aspect_ratio": 1.778, "vote_average": 1.0, "width": 1000}],
            "posters": [{"file_path": "/p-none.jpg", "iso_639_1": null, "vote_average": 9.0}, {"file_path": "/p-en.jpg", "iso_639_1": "en", "vote_average": 2.0}]});
        let a = cat.pick_art(&images);
        let tail = |k: &str| a[k].as_str().unwrap_or("").rsplit('/').next().unwrap_or("").to_string();
        assert_eq!(tail("logo"), "l2.png");
        assert_eq!(tail("backdrop"), "ok.jpg");
        assert_eq!(tail("backdropText"), "key-en.jpg");
        assert_eq!(a["backdropTextTier"], json!(37));
        assert_eq!(tail("poster"), "p-en.jpg");
        assert_eq!(a["posterKind"], json!("text"));
        assert_eq!(a["backdrops"].as_array().map(|x| x.len()), Some(3));
        let c = cat.card_fields(Some(&a), None);
        assert_eq!(c["cardImageKind"], json!("text"));
        assert_eq!(c["cardTier"], json!(37));
        assert_eq!(c["heroKind"], json!("clean"));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
