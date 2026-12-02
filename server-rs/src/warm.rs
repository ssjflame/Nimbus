//! Have the catalogue ready before anyone asks: port of `_catalog_warmer` / `_catalog_warm_once` in server.py.
//! 4 s after start, then every 6 hours: the three pages' rows and hero lists, then the details of every library title
//! and list item (at most 600), then the TMDB disk-cache prune. Everything goes through the normal cached paths, so
//! fresh entries cost nothing. It only works while nobody is using the app (warm_yield) and never when offline,
//! without a TMDB key, in a read-only shadow run, or with NIMBUS_NO_WARM=1.

use crate::App;
use serde_json::Value;
use std::sync::Arc;
use std::time::Duration;

/// _warm_yield: a short pause, then wait (up to ~2 min) until no page answer was built in the last 2 s.
fn warm_yield() {
    std::thread::sleep(Duration::from_millis(150));
    for _ in 0..400 {
        if crate::tmdb::quiet_for(2000) {
            return;
        }
        std::thread::sleep(Duration::from_millis(300));
    }
}

fn detail_keys(app: &App) -> Vec<(String, i64)> {
    let mut keys: Vec<(String, i64)> = vec![];
    let lib = app.lib.scan_shared();
    for t in lib.get("titles").and_then(|v| v.as_array()).map(|a| a.as_slice()).unwrap_or(&[]) {
        let tid = t.get("tmdbId").and_then(|v| v.as_i64().or_else(|| v.as_str().and_then(|s| s.parse().ok())));
        if let Some(tid) = tid.filter(|n| *n > 0) {
            let kind = if t.get("type").and_then(|v| v.as_str()) == Some("show") { "show" } else { "movie" };
            keys.push((kind.into(), tid));
        }
    }
    let mut files: Vec<_> = std::fs::read_dir(app.data.join("state")).map(|d| d.flatten().map(|e| e.path()).collect()).unwrap_or_default();
    files.retain(|p: &std::path::PathBuf| p.extension().and_then(|e| e.to_str()) == Some("json"));
    files.sort();
    for f in files {
        let v: Value = std::fs::read(&f).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or(Value::Null);
        for lst in v.get("lists").and_then(|l| l.as_array()).map(|a| a.as_slice()).unwrap_or(&[]) {
            for it in lst.get("items").and_then(|l| l.as_array()).map(|a| a.as_slice()).unwrap_or(&[]) {
                let key = it.get("key").and_then(|k| k.as_str()).unwrap_or("");
                let parts: Vec<&str> = key.split(':').collect();
                if parts.len() == 3 && parts[0] == "tmdb" && matches!(parts[1], "movie" | "show" | "tv") {
                    if let Ok(tid) = parts[2].parse::<i64>() {
                        keys.push((if parts[1] == "movie" { "movie" } else { "show" }.into(), tid));
                    }
                }
            }
        }
    }
    let mut seen = std::collections::HashSet::new();
    keys.retain(|k| seen.insert(k.clone()));
    keys.truncate(600);
    keys
}

fn warm_once(app: &Arc<App>) {
    if !app.cat.has_key() || !crate::netmon::online() {
        return;
    }
    for page in ["home", "movies", "shows"] {
        warm_yield();
        let _ = app.cat.catalog_rows(page);
    }
    for page in ["home", "movies", "shows"] {
        warm_yield();
        let _ = app.cat.hero_candidates(page, 20);
    }
    for (kind, tid) in detail_keys(app) {
        if !crate::netmon::online() {
            break;
        }
        warm_yield();
        let _ = app.cat.catalog_details(&kind, &tid.to_string());
    }
    let _ = app.cat.tmdb.prune();
}

/// The home rows are what everybody asks for first: start fetching them now (at start, and the moment a TMDB key is
/// saved) rather than when the page asks. Whoever opens Home meanwhile joins the calls already on their way, and a
/// second later finds the rows cached. Not background work: it is the page's own fetch, started early.
pub fn head_start(cat: &Arc<crate::catalog::Catalog>) {
    if std::env::var("NIMBUS_NO_WARM").as_deref() == Ok("1") || crate::util::readonly() || !cat.has_key() {
        return;
    }
    let cat = cat.clone();
    let _ = std::thread::Builder::new().name("catalog-head-start".into()).spawn(move || {
        // the first online probe takes a moment; don't hammer a TMDB that can't be reached
        for _ in 0..40 {
            if crate::netmon::online() {
                let _ = cat.catalog_rows("home");
                return;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
    });
}

pub fn start(app: Arc<App>) {
    if std::env::var("NIMBUS_NO_WARM").as_deref() == Ok("1") || crate::util::readonly() {
        return;
    }
    head_start(&app.cat);
    let _ = std::thread::Builder::new().name("catalog-warmer".into()).spawn(move || {
        crate::tmdb::mark_background();
        std::thread::sleep(Duration::from_secs(4));
        loop {
            warm_once(&app);
            std::thread::sleep(Duration::from_secs(6 * 3600));
        }
    });
}
