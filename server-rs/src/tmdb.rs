//! TMDB client with the Python server's on-disk cache (data/tmdb_cache/<sha1>.json), so both servers share one cache.
//! Same rules as tmdb_cached in server/server.py: fresh entries are served from memory/disk; an expired entry (up to
//! 30 days old) is served at once and refreshed in the background; when TMDB can't be reached the old copy is used.
//! Used by catalog.rs.
#![allow(dead_code)]
use crate::util::{hex, now, py_str, read_json};
use serde_json::Value;
use sha1::{Digest, Sha1};
use std::collections::{HashMap, HashSet, VecDeque};
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, UNIX_EPOCH};

#[derive(Debug, Clone, PartialEq)]
pub enum TmdbError {
    /// no TMDB key in the settings
    NoKey,
    /// TMDB could not be reached
    Offline,
    /// TMDB answered 404 for this path
    NotFound,
    /// anything else, with the message the Python server shows
    Other(String),
}

/// json.dumps(str) with ensure_ascii (what Python uses for the cache key).
fn py_json_str(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c if c.is_ascii() => out.push(c),
            c => {
                let mut buf = [0u16; 2];
                for u in c.encode_utf16(&mut buf) {
                    out.push_str(&format!("\\u{:04x}", u));
                }
            }
        }
    }
    out.push('"');
}

/// json.dumps(params, sort_keys=True) for the flat string/number/bool dictionaries TMDB calls use.
fn py_json_sorted(params: &[(String, Value)]) -> String {
    let mut ps: Vec<&(String, Value)> = params.iter().collect();
    ps.sort_by(|a, b| a.0.cmp(&b.0));
    let mut out = String::from("{");
    for (i, (k, v)) in ps.iter().enumerate() {
        if i > 0 {
            out.push_str(", ");
        }
        py_json_str(k, &mut out);
        out.push_str(": ");
        match v {
            Value::String(s) => py_json_str(s, &mut out),
            other => out.push_str(&other.to_string()),
        }
    }
    out.push('}');
    out
}

/// The cache file name (without ".json") for a TMDB call.
pub fn cache_key(path: &str, params: &[(String, Value)], lang: &str) -> String {
    hex(Sha1::digest(format!("{}{}{}", path, py_json_sorted(params), lang).as_bytes()).as_slice())
}

/// urllib.parse.urlencode for the same dictionaries (quote_plus on every key and value).
pub fn urlencode(params: &[(String, Value)]) -> String {
    let q = |s: &str| {
        let mut out = String::new();
        for &b in s.as_bytes() {
            if b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'-' | b'~') {
                out.push(b as char);
            } else if b == b' ' {
                out.push('+');
            } else {
                out.push_str(&format!("%{:02X}", b));
            }
        }
        out
    };
    params.iter().map(|(k, v)| format!("{}={}", q(k), q(&py_str(Some(v))))).collect::<Vec<_>>().join("&")
}

/// Accept the key however it was pasted: quotes, "Bearer " prefix, spaces or line breaks.
pub fn clean_key(key: &str) -> String {
    let k: String = key.chars().filter(|c| !c.is_whitespace()).collect();
    let k = k.trim_matches(|c| c == '"' || c == '\'');
    if k.len() >= 6 && k[..6].eq_ignore_ascii_case("bearer") {
        k[6..].to_string()
    } else {
        k.to_string()
    }
}

// ---------------------------------------------------------------- foreground first
// Background work (meta / art warming, prefetching the next page, refreshing stale entries) waits until no page
// answer is being built and none was sent in the last QUIET_MS, for at most BG_MAX_WAIT: a cold home page then gets
// TMDB to itself instead of queueing behind dozens of enrichment calls (Python's GIL had the same effect).
thread_local! {
    static BACKGROUND: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}
static FG: AtomicUsize = AtomicUsize::new(0);
static FG_LAST: AtomicU64 = AtomicU64::new(0);
const QUIET_MS: u64 = 150;
const BG_MAX_WAIT: Duration = Duration::from_secs(3);

fn now_ms() -> u64 {
    std::time::SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as u64).unwrap_or(0)
}

/// Mark the current thread as background work (its TMDB misses wait for a quiet moment).
pub fn mark_background() {
    BACKGROUND.with(|b| b.set(true));
}

fn is_background() -> bool {
    BACKGROUND.with(|b| b.get())
}

/// Held while a page answer is being built; background TMDB calls wait until it (and QUIET_MS after it) is over.
pub struct Foreground(());

impl Drop for Foreground {
    fn drop(&mut self) {
        FG_LAST.store(now_ms(), Ordering::SeqCst);
        FG.fetch_sub(1, Ordering::SeqCst);
    }
}

pub fn foreground() -> Foreground {
    FG.fetch_add(1, Ordering::SeqCst);
    Foreground(())
}

/// True when no page answer is being built and none finished in the last `ms` milliseconds.
pub fn quiet_for(ms: u64) -> bool {
    FG.load(Ordering::SeqCst) == 0 && now_ms().saturating_sub(FG_LAST.load(Ordering::SeqCst)) >= ms
}

/// Wait (at most BG_MAX_WAIT) until no foreground work is running or was running in the last QUIET_MS.
pub fn wait_quiet() {
    let start = std::time::Instant::now();
    while start.elapsed() < BG_MAX_WAIT {
        if FG.load(Ordering::SeqCst) == 0 && now_ms().saturating_sub(FG_LAST.load(Ordering::SeqCst)) >= QUIET_MS {
            return;
        }
        std::thread::sleep(Duration::from_millis(25));
    }
}

/// Calls on their way to TMDB at once. A page somebody is waiting for may use FG_CONNS (a cold home page is ~30 list
/// calls: at 6 at a time it waited five round trips, now under two); background warming keeps to BG_CONNS so it never
/// looks like a burst to TMDB. A burst of brand-new connections can overflow a small listen backlog (each dropped SYN
/// costs a 1 s retransmit), so past BURST calls in flight the next ones start STAGGER (2 ms) apart instead of all at once.
const FG_CONNS: usize = 24;
const BG_CONNS: usize = 6;
const BURST: usize = 6;
const STAGGER: Duration = Duration::from_millis(2);
/// (calls in flight, earliest moment the next call past BURST may start)
static CONNS: Mutex<(usize, Option<std::time::Instant>)> = Mutex::new((0, None));
static CONNS_CV: Condvar = Condvar::new();

struct Slot;

impl Slot {
    fn take(background: bool) -> Slot {
        let cap = if background { BG_CONNS } else { FG_CONNS };
        let wait = {
            let mut n = CONNS.lock().unwrap_or_else(|e| e.into_inner());
            while n.0 >= cap {
                n = CONNS_CV.wait(n).unwrap_or_else(|e| e.into_inner());
            }
            n.0 += 1;
            let now = std::time::Instant::now();
            if n.0 > BURST {
                let at = n.1.filter(|t| *t > now).unwrap_or(now);
                n.1 = Some(at + STAGGER);
                at.saturating_duration_since(now)
            } else {
                Duration::ZERO
            }
        };
        if !wait.is_zero() {
            std::thread::sleep(wait);
        }
        Slot
    }
}

impl Drop for Slot {
    fn drop(&mut self) {
        CONNS.lock().unwrap_or_else(|e| e.into_inner()).0 -= 1;
        CONNS_CV.notify_all();
    }
}

/// For the log when a request seems stuck: calls on their way to TMDB (of FG_CONNS) and page answers being built.
pub fn gate_state() -> String {
    let n = CONNS.lock().unwrap_or_else(|e| e.into_inner()).0;
    format!("calls {}/{} pageAnswers {}", n, FG_CONNS, FG.load(Ordering::SeqCst))
}

/// One call on its way: its result once it lands, and whether its leader is background work.
type Gate = Arc<(Mutex<Option<Result<Arc<Value>, TmdbError>>>, Condvar, bool)>;

pub struct Tmdb {
    data: PathBuf,
    config: PathBuf,
    base: String,
    lang: String,
    agent: ureq::Agent,
    /// same pool settings, but gives up on a TCP connect after 350 ms (see get)
    quick: ureq::Agent,
    /// answers kept in memory; shared so a hit costs one copy (the caller's), not two
    mem: Mutex<HashMap<String, (f64, Arc<Value>)>>,
    refreshing: Mutex<HashSet<String>>,
    /// calls on their way to TMDB: a second caller for the same answer waits for the first instead of asking again
    inflight: Mutex<HashMap<String, Gate>>,
    /// (calls, total ms, recent calls) for /api/perf
    timing: Mutex<(u64, f64, VecDeque<Value>)>,
}

const MEM_MAX: usize = 4000;

impl Tmdb {
    pub fn new(data: PathBuf, config: PathBuf) -> Arc<Tmdb> {
        let env = |k: &str, d: &str| std::env::var(k).ok().filter(|s| !s.is_empty()).unwrap_or_else(|| d.to_string());
        let t = Arc::new(Tmdb {
            data,
            config,
            base: env("TMDB_BASE", "https://api.themoviedb.org/3"),
            lang: env("TMDB_LANG", "en-GB"),
            agent: ureq::AgentBuilder::new().timeout(Duration::from_secs(8)).max_idle_connections(32).max_idle_connections_per_host(24).build(),
            quick: ureq::AgentBuilder::new()
                .timeout_connect(Duration::from_millis(350))
                .timeout(Duration::from_secs(8))
                .max_idle_connections(32)
                .max_idle_connections_per_host(24)
                .build(),
            mem: Mutex::new(HashMap::new()),
            refreshing: Mutex::new(HashSet::new()),
            inflight: Mutex::new(HashMap::new()),
            timing: Mutex::new((0, 0.0, VecDeque::new())),
        });
        // keep the disk cache bounded: a few minutes after start, then four times a day
        let weak = Arc::downgrade(&t);
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_secs(240));
            while let Some(t) = weak.upgrade() {
                let _ = t.prune();
                drop(t);
                std::thread::sleep(Duration::from_secs(6 * 3600));
            }
        });
        t
    }

    /// Drop cache entries not refreshed for 4 months, then the oldest until the cache fits (config "tmdb_cache_mb",
    /// 300 by default, at least 20). Returns (files kept, bytes kept, files removed).
    pub fn prune(&self) -> (usize, u64, usize) {
        let cfg = read_json(&self.config);
        let mb = cfg.get("tmdb_cache_mb").and_then(|v| v.as_i64().or_else(|| v.as_str().and_then(|s| s.trim().parse().ok()))).unwrap_or(300).max(20) as u64;
        self.prune_to(mb * 1024 * 1024, 120.0 * 86400.0)
    }

    pub fn prune_to(&self, max_bytes: u64, max_age: f64) -> (usize, u64, usize) {
        let rd = match std::fs::read_dir(self.data.join("tmdb_cache")) {
            Ok(r) => r,
            Err(_) => return (0, 0, 0),
        };
        let t = now();
        let mut ents: Vec<(f64, u64, PathBuf, String)> = vec![];
        for e in rd.flatten() {
            let name = e.file_name().to_string_lossy().to_string();
            let md = match e.metadata() {
                Ok(m) if m.is_file() => m,
                _ => continue,
            };
            let mt = md.modified().ok().and_then(|m| m.duration_since(UNIX_EPOCH).ok()).map(|d| d.as_secs_f64()).unwrap_or(t);
            if name.contains(".tmp") {
                if t - mt > 3600.0 {
                    let _ = std::fs::remove_file(e.path()); // a write that never finished
                }
                continue;
            }
            if let Some(h) = name.strip_suffix(".json") {
                ents.push((mt, md.len(), e.path(), h.to_string()));
            }
        }
        ents.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal).then_with(|| a.2.cmp(&b.2)));
        let mut total: u64 = ents.iter().map(|x| x.1).sum();
        let mut removed = 0usize;
        for (mt, size, path, h) in ents.iter() {
            if total <= max_bytes && t - *mt < max_age {
                break;
            }
            if std::fs::remove_file(path).is_err() {
                continue;
            }
            self.mem.lock().unwrap_or_else(|e| e.into_inner()).remove(h);
            total = total.saturating_sub(*size);
            removed += 1;
        }
        (ents.len() - removed, total, removed)
    }

    fn cache_file(&self, h: &str) -> PathBuf {
        self.data.join("tmdb_cache").join(format!("{}.json", h))
    }

    fn remember(&self, h: &str, at: f64, data: &Value) {
        self.remember_arc(h, at, Arc::new(data.clone()));
    }

    fn remember_arc(&self, h: &str, at: f64, data: Arc<Value>) {
        let mut m = self.mem.lock().unwrap_or_else(|e| e.into_inner());
        if m.len() >= MEM_MAX {
            let mut by_age: Vec<(String, f64)> = m.iter().map(|(k, v)| (k.clone(), v.0)).collect();
            by_age.sort_by(|a, b| a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal));
            for (k, _) in by_age.into_iter().take(MEM_MAX / 4) {
                m.remove(&k);
            }
        }
        m.insert(h.to_string(), (at, data));
    }

    /// One uncached call to TMDB.
    pub fn get(&self, path: &str, params: &[(String, Value)]) -> Result<Value, TmdbError> {
        let cfg = read_json(&self.config);
        let key = clean_key(cfg.get("tmdb_api_key").and_then(|v| v.as_str()).unwrap_or(""));
        if key.is_empty() {
            return Err(TmdbError::NoKey);
        }
        let mut ps: Vec<(String, Value)> = params.to_vec();
        if !ps.iter().any(|(k, _)| k == "language") {
            ps.push(("language".into(), Value::String(self.lang.clone())));
        }
        let bearer = key.len() > 40; // v4 "read access token"
        if !bearer {
            ps.push(("api_key".into(), Value::String(key.clone())));
        }
        let url = format!("{}{}?{}", self.base, path, urlencode(&ps));
        let build = |agent: &ureq::Agent| {
            let mut req = agent.get(&url).set("Accept", "application/json");
            if bearer {
                req = req.set("Authorization", &format!("Bearer {}", key));
            }
            req
        };
        let _fg = if is_background() { None } else { Some(foreground()) };
        let _slot = Slot::take(is_background());
        let started = std::time::Instant::now();
        // A burst of new connections can have a SYN dropped (a full listen queue somewhere on the way); the kernel only
        // tries again after a full second. A connect that hasn't finished in 350 ms is abandoned and made again at
        // once instead, with the patient agent, so a slow network still gets its normal 8 s.
        let mut answer = build(&self.quick).call();
        if matches!(&answer, Err(ureq::Error::Transport(_))) && started.elapsed() < Duration::from_millis(700) {
            answer = build(&self.agent).call();
        }
        {
            let ms = started.elapsed().as_secs_f64() * 1000.0;
            let mut t = self.timing.lock().unwrap_or_else(|e| e.into_inner());
            t.0 += 1;
            t.1 += ms;
            if t.2.len() >= 200 {
                t.2.pop_front();
            }
            t.2.push_back(serde_json::json!([(now() * 100.0).round() / 100.0, ms.round() as i64, path, "new"]));
        }
        match answer {
            Ok(resp) => {
                let text = resp.into_string().map_err(|_| TmdbError::Offline)?;
                serde_json::from_str(&text).map_err(|_| TmdbError::Other("TMDB returned an error (bad JSON). Try again in a minute.".into()))
            }
            Err(ureq::Error::Status(401, _)) => Err(TmdbError::Other(
                "TMDB says that key isn't valid. Copy the API Key or the API Read Access Token again from themoviedb.org → Settings → API.".into(),
            )),
            Err(ureq::Error::Status(404, _)) => Err(TmdbError::NotFound),
            Err(ureq::Error::Status(code, _)) => Err(TmdbError::Other(format!("TMDB returned an error ({}). Try again in a minute.", code))),
            Err(_) => Err(TmdbError::Offline),
        }
    }

    fn fetch_store(&self, path: &str, params: &[(String, Value)], h: &str) -> Result<Value, TmdbError> {
        let data = self.get(path, params)?;
        let f = self.cache_file(h);
        if let Some(dir) = f.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        let tmp = f.with_extension(format!("tmp{:?}", std::thread::current().id()).replace(['(', ')'], ""));
        if std::fs::write(&tmp, serde_json::to_string(&data).unwrap_or_default()).is_ok() {
            let _ = std::fs::rename(&tmp, &f);
        }
        self.remember(h, now(), &data);
        Ok(data)
    }

    /// fetch_store, once per answer: callers that ask while the same call is on its way share its result.
    fn fetch_once(&self, path: &str, params: &[(String, Value)], h: &str) -> Result<Value, TmdbError> {
        let (gate, leader) = {
            let mut m = self.inflight.lock().unwrap_or_else(|e| e.into_inner());
            match m.get(h) {
                Some(g) => (g.clone(), false),
                None => {
                    let g: Gate = Arc::new((Mutex::new(None), Condvar::new(), is_background()));
                    m.insert(h.to_string(), g.clone());
                    (g, true)
                }
            }
        };
        let (lock, cv, bg_leader) = &*gate;
        if !leader && *bg_leader && !is_background() {
            // A page somebody is waiting for never queues behind background warming: that leader is held to BG_CONNS
            // and may still be waiting for a slot. Ask TMDB directly (one duplicate call) instead of sharing its wait.
            return self.fetch_store(path, params, h);
        }
        if !leader {
            let deadline = std::time::Instant::now() + Duration::from_secs(10);
            let mut slot = lock.lock().unwrap_or_else(|e| e.into_inner());
            while slot.is_none() {
                let left = deadline.saturating_duration_since(std::time::Instant::now());
                if left.is_zero() {
                    break;
                }
                slot = cv.wait_timeout(slot, left).unwrap_or_else(|e| e.into_inner()).0;
            }
            return match slot.as_ref() {
                Some(Ok(v)) => Ok((**v).clone()),
                Some(Err(e)) => Err(e.clone()),
                None => {
                    drop(slot);
                    self.fetch_store(path, params, h)
                }
            };
        }
        let r = self.fetch_store(path, params, h);
        *lock.lock().unwrap_or_else(|e| e.into_inner()) = Some(match &r {
            Ok(v) => Ok(Arc::new(v.clone())),
            Err(e) => Err(e.clone()),
        });
        cv.notify_all();
        self.inflight.lock().unwrap_or_else(|e| e.into_inner()).remove(h);
        r
    }

    /// A TMDB answer from the cache when it is younger than `ttl` seconds, else stale-while-revalidate (see the top).
    pub fn cached(self: &Arc<Self>, path: &str, params: &[(String, Value)], ttl: f64) -> Result<Value, TmdbError> {
        self.cached_arc(path, params, ttl).map(|a| Arc::try_unwrap(a).unwrap_or_else(|a| (*a).clone()))
    }

    /// `cached` without copying the answer: the cached document itself, shared. Read-only callers on hot paths
    /// (catalogue rows, seasons, search) use this; a big TMDB document is otherwise deep-copied on every hit.
    pub fn cached_arc(self: &Arc<Self>, path: &str, params: &[(String, Value)], ttl: f64) -> Result<Arc<Value>, TmdbError> {
        // shows TMDB files as one giant season (or a layout the owner picked): see seasonmap.rs
        let tv = path.starts_with("/tv/") && !path.starts_with("/tv/episode_group");
        // a regrouped season ("/tv/1/season/3" when TMDB itself has one 66-episode season) comes from the group,
        // so try it before asking TMDB, which answers 404 for seasons it doesn't have
        if tv && path.contains("/season/") {
            if let Some(r) = crate::seasonmap::rewrite(self, path, params, &Value::Null) {
                return Ok(Arc::new(r));
            }
        }
        let v = self.cached_arc_raw(path, params, ttl)?;
        if tv && !path.contains("/season/") {
            if let Some(r) = crate::seasonmap::rewrite(self, path, params, &v) {
                return Ok(Arc::new(r));
            }
        }
        Ok(v)
    }

    /// The data folder (next to config.json).
    pub fn data_dir(&self) -> std::path::PathBuf {
        self.data.clone()
    }

    /// `cached_arc` exactly as TMDB answered (no season-layout rewrite).
    pub fn cached_arc_raw(self: &Arc<Self>, path: &str, params: &[(String, Value)], ttl: f64) -> Result<Arc<Value>, TmdbError> {
        let h = cache_key(path, params, &self.lang);
        let mut hit: Option<(f64, Arc<Value>)> = self.mem.lock().unwrap_or_else(|e| e.into_inner()).get(&h).cloned();
        if hit.is_none() {
            let f = self.cache_file(&h);
            if f.exists() {
                let data = read_json(&f);
                let empty = data.as_object().map(|o| o.is_empty()).unwrap_or(false);
                if !empty {
                    let at = f.metadata().and_then(|m| m.modified()).ok().and_then(|t| t.duration_since(UNIX_EPOCH).ok()).map(|d| d.as_secs_f64()).unwrap_or(0.0);
                    let data = Arc::new(data);
                    self.remember_arc(&h, at, data.clone());
                    hit = Some((at, data));
                }
            }
        }
        if let Some((at, data)) = &hit {
            let age = now() - at;
            if age < ttl {
                return Ok(data.clone());
            }
            if age < 30.0 * 86400.0 {
                let go = self.refreshing.lock().unwrap_or_else(|e| e.into_inner()).insert(h.clone());
                if go {
                    let me = self.clone();
                    let (p, ps, hh) = (path.to_string(), params.to_vec(), h.clone());
                    std::thread::spawn(move || {
                        mark_background();
                        wait_quiet();
                        let _ = me.fetch_once(&p, &ps, &hh);
                        me.refreshing.lock().unwrap_or_else(|e| e.into_inner()).remove(&hh);
                    });
                }
                return Ok(data.clone());
            }
        }
        if is_background() {
            wait_quiet();
        }
        match self.fetch_once(path, params, &h) {
            Ok(v) => Ok(Arc::new(v)),
            Err(TmdbError::NoKey) => Err(TmdbError::NoKey),
            Err(e @ TmdbError::Other(_)) => Err(e),
            Err(e) => match hit {
                Some((_, data)) => Ok(data), // offline (or 404 now): serve the old copy
                None => Err(e),
            },
        }
    }

    /// {"calls", "avgMs", "recent"} like the Python server's /api/perf
    pub fn timing(&self) -> Value {
        let t = self.timing.lock().unwrap_or_else(|e| e.into_inner());
        let recent: Vec<Value> = t.2.iter().rev().take(60).rev().cloned().collect();
        serde_json::json!({"calls": t.0, "avgMs": (t.1 / std::cmp::max(1, t.0) as f64).round() as i64, "recent": recent})
    }

    /// where a call's answer is cached on disk
    pub fn cache_path(&self, path: &str, params: &[(String, Value)]) -> PathBuf {
        self.cache_file(&cache_key(path, params, &self.lang))
    }

    pub fn lang(&self) -> &str {
        &self.lang
    }

    pub fn mem_len(&self) -> usize {
        self.mem.lock().unwrap_or_else(|e| e.into_inner()).len()
    }

    /// Fetch into the cache in the background (no-op when it is already there; never fails).
    pub fn prefetch(self: &Arc<Self>, path: &str, params: &[(String, Value)]) {
        if self.has(path, params) {
            return;
        }
        let h = cache_key(path, params, &self.lang);
        if !self.refreshing.lock().unwrap_or_else(|e| e.into_inner()).insert(h.clone()) {
            return;
        }
        let me = self.clone();
        let (p, ps) = (path.to_string(), params.to_vec());
        std::thread::spawn(move || {
            mark_background();
            wait_quiet();
            let _ = me.fetch_once(&p, &ps, &h);
            me.refreshing.lock().unwrap_or_else(|e| e.into_inner()).remove(&h);
        });
    }

    pub fn has(&self, path: &str, params: &[(String, Value)]) -> bool {
        let h = cache_key(path, params, &self.lang);
        self.mem.lock().unwrap_or_else(|e| e.into_inner()).contains_key(&h) || self.cache_file(&h).exists()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn p(v: Value) -> Vec<(String, Value)> {
        v.as_object().unwrap().iter().map(|(k, x)| (k.clone(), x.clone())).collect()
    }

    #[test]
    fn cache_names_match_the_python_server() {
        // values printed by server/server.py's tmdb_cached key (sha1 of path + json.dumps(params, sort_keys=True) + language)
        assert_eq!(cache_key("/movie/603", &[], "en-GB"), "56d64b102aeb53613b8fd05e712380f4195acbff");
        assert_eq!(cache_key("/search/movie", &p(json!({"query": "Amélie 🎬 \"x\"\\", "year": 2001, "include_adult": "false"})), "en-GB"), "f739caa488520d438d7b615f9a67bbb2ce0365ca");
        assert_eq!(cache_key("/discover/tv", &p(json!({"with_genres": "16,35", "page": 2, "sort_by": "popularity.desc", "flag": true})), "en-GB"), "a377e84d3e9ad18937dd6147b21069b5bf1dba68");
    }

    #[test]
    fn query_strings_and_keys() {
        let ps = vec![("query".to_string(), json!("Amélie & co/2 ~x*")), ("page".to_string(), json!(2)), ("language".to_string(), json!("en-GB"))];
        assert_eq!(urlencode(&ps), "query=Am%C3%A9lie+%26+co%2F2+~x%2A&page=2&language=en-GB");
        assert_eq!(clean_key(" \"Bearer abc\n123\" "), "abc123");
        assert_eq!(clean_key("'k e y'"), "key");
    }

    #[test]
    fn serves_what_the_python_server_cached() {
        let dir = std::env::temp_dir().join(format!("nimbus-tmdbtest-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("tmdb_cache")).unwrap();
        std::fs::write(dir.join("tmdb_cache").join("56d64b102aeb53613b8fd05e712380f4195acbff.json"), r#"{"id":603,"title":"The Matrix"}"#).unwrap();
        let t = Tmdb::new(dir.clone(), dir.join("config.json"));
        assert!(t.has("/movie/603", &[]));
        assert_eq!(t.cached("/movie/603", &[], 3600.0).unwrap()["title"], "The Matrix");
        assert_eq!(t.cached("/movie/604", &[], 3600.0), Err(TmdbError::NoKey));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn prune_drops_old_then_oldest() {
        let dir = std::env::temp_dir().join(format!("nimbus-tmdbprune-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let c = dir.join("tmdb_cache");
        std::fs::create_dir_all(&c).unwrap();
        let t0 = std::time::SystemTime::now();
        for (name, age_days) in [("a.json", 200u64), ("b.json", 2), ("c.json", 1), ("d.json", 0), ("x.json.tmp", 1), ("keep.txt", 300)] {
            std::fs::write(c.join(name), vec![b'x'; 100]).unwrap();
            let f = std::fs::File::options().write(true).open(c.join(name)).unwrap();
            f.set_modified(t0 - Duration::from_secs(age_days * 86400 + 5)).unwrap();
        }
        let t = Tmdb::new(dir.clone(), dir.join("config.json"));
        assert_eq!(t.prune_to(250, 120.0 * 86400.0), (2, 200, 2)); // "a" is too old, "b" is the oldest of what's left
        assert!(!c.join("a.json").exists() && !c.join("b.json").exists() && c.join("c.json").exists() && c.join("d.json").exists());
        assert!(!c.join("x.json.tmp").exists() && c.join("keep.txt").exists());
        assert_eq!(t.prune_to(250, 120.0 * 86400.0), (2, 200, 0));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
