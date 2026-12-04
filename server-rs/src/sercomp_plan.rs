//! "Complete this series": the planner. Pure logic, standard library only (so it can be unit-tested on its own):
//! given the missing episodes and every release found for the show, pick the fewest downloads that cover them,
//! all matching the person's filters; list what can't be matched and how relaxing one filter would help.
//!
//! sercomp.rs does the searching, the JSON and the sending; this file only decides.
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

pub type Ep = (i64, i64); // (season, episode)

/// What a release is, for planning. Tier: 0 complete series, 1 several seasons / anime batch, 2 one season,
/// 3 single episode (or a double episode file).
#[derive(Debug, Clone, Default)]
pub struct Cand {
    pub tier: u8,
    /// missing episodes this release contains
    pub covers: Vec<Ep>,
    pub seeders: Option<i64>,
    pub size: Option<i64>,
    /// tag key -> labels whose rule matches the name (see reltags.rs)
    pub tags: HashMap<String, Vec<String>>,
    pub remux: bool,
    pub title_lower: String,
    pub indexer: String,
    pub protocol: String,
    /// already in the torrent app (same name): counts as covering its episodes, never sent again
    pub busy: bool,
}

/// The filter object of the shared Prowlarr model (API_NOTES.md). Labels are compared exactly.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Filter {
    /// resolution / source / range / audio / codec / channels / language -> one label ("" or missing = Any)
    pub labels: BTreeMap<String, String>,
    /// "" | "only" | "no"
    pub remux: String,
    /// "" | "Complete series" | "Season pack" | "Single episodes"
    pub pack: String,
    pub indexer: String,
    pub protocol: String,
    /// GB, compared per episode (a pack's size divided by the episodes it covers)
    pub min_size: Option<f64>,
    pub max_size: Option<f64>,
    pub min_seeders: Option<i64>,
    pub include: Vec<String>,
    pub exclude: Vec<String>,
    /// label keys that must match exactly ("strict"); every other set label is a preference: the best release that
    /// exists at or below it is taken, then anything above it, so a series gets "most in 4K, the rest the next best"
    pub strict: BTreeSet<String>,
    /// equal quality: prefer the smaller download (HEVC / AV1 first) over more seeders
    pub smaller: bool,
}

pub const LABEL_KEYS: [&str; 7] = ["resolution", "source", "range", "audio", "codec", "channels", "language"];

impl Filter {
    fn label(&self, k: &str) -> &str {
        self.labels.get(k).map(|s| s.as_str()).unwrap_or("")
    }
    fn tier_ok(&self, tier: u8) -> bool {
        match self.pack.as_str() {
            "Single episodes" => tier == 3,
            "Season pack" => tier == 1 || tier == 2,
            "Complete series" => tier == 0,
            _ => true,
        }
    }
}

/// Size of one episode's worth of this release, in GB (None when the size is unknown).
fn per_episode_gb(c: &Cand, eps_in_release: usize) -> Option<f64> {
    c.size.map(|s| s as f64 / 1e9 / (eps_in_release.max(1) as f64))
}

/// Does a release pass the filter? `eps_in_release` = how many episodes the release holds (for per-episode size).
pub fn matches(c: &Cand, f: &Filter, eps_in_release: usize) -> bool {
    if !f.tier_ok(c.tier) {
        return false;
    }
    if quality(c, f).is_none() {
        return false;
    }
    match f.remux.as_str() {
        "only" if !c.remux => return false,
        "no" if c.remux => return false,
        _ => {}
    }
    if !f.indexer.is_empty() && f.indexer != c.indexer {
        return false;
    }
    if !f.protocol.is_empty() && f.protocol != c.protocol {
        return false;
    }
    if let Some(min) = f.min_size {
        match per_episode_gb(c, eps_in_release) {
            Some(g) if g >= min => {}
            _ => return false,
        }
    }
    if let Some(max) = f.max_size {
        match per_episode_gb(c, eps_in_release) {
            Some(g) if g <= max => {}
            _ => return false,
        }
    }
    if let Some(min) = f.min_seeders {
        match c.seeders {
            Some(s) if s >= min => {}
            _ => return false,
        }
    }
    if !f.include.iter().all(|t| c.title_lower.contains(&t.to_lowercase())) {
        return false;
    }
    if f.exclude.iter().any(|t| c.title_lower.contains(&t.to_lowercase())) {
        return false;
    }
    true
}


/// Best to worst, for the labels that have a natural order. Codec and language have none.
fn order_of(key: &str) -> &'static [&'static str] {
    match key {
        "resolution" => &["2160p / 4K", "1080p", "720p", "SD"],
        "source" => &["Blu-ray", "WEB-DL", "WEBRip", "WEB (unspecified)", "HDTV", "DVD"],
        "range" => &["Dolby Vision", "HDR10+", "HDR10", "Any HDR", "SDR"],
        "audio" => &["Atmos", "TrueHD", "FLAC", "DTS", "DD+ / E-AC-3", "AC-3", "AAC"],
        "channels" => &["7.1", "5.1", "Stereo"],
        _ => &[],
    }
}

/// Which keys count for "is this pack as good as the best singles": what you see. Audio, channels and codec only
/// break ties, so a season pack isn't thrown away for one single episode with a better audio track.
pub const COARSE: usize = 3;
/// The order the quality vector is built in (most important first).
pub const RANK_KEYS: [&str; 7] = ["resolution", "source", "range", "audio", "channels", "codec", "language"];

const HDR_LABELS: [&str; 4] = ["Dolby Vision", "HDR10+", "HDR10", "Any HDR"];

/// How far one release is from what the person asked for, per key (0 = exactly what was asked, or no preference).
/// Higher = worse: first everything below the wanted label, best first, then unknown, then anything above it.
/// None = the release can't be used (a strict key that doesn't match, or a different language only).
pub fn rank(c: &Cand, f: &Filter, key: &str) -> Option<u16> {
    let want = f.label(key);
    let have: &[String] = c.tags.get(key).map(|v| v.as_slice()).unwrap_or(&[]);
    if want.is_empty() {
        // nothing asked: the highest quality there is (best label first; a name that doesn't say comes last)
        let order = order_of(key);
        if order.is_empty() {
            return Some(0);
        }
        return Some(have.iter().filter_map(|x| order.iter().position(|o| o == x)).min().unwrap_or(order.len()) as u16);
    }
    let exact = have.iter().any(|x| x == want) || (key == "range" && want == "Any HDR" && have.iter().any(|x| HDR_LABELS.contains(&x.as_str())));
    if exact {
        return Some(0);
    }
    if f.strict.contains(key) {
        return None;
    }
    // another HDR flavour (Dolby Vision for HDR10+, say) still counts as HDR
    if key == "range" && HDR_LABELS.contains(&want) && have.iter().any(|x| HDR_LABELS.contains(&x.as_str())) {
        return Some(0);
    }
    let order = order_of(key);
    if order.is_empty() {
        // codec: anything else is fine, just not preferred; language: unknown is fine, another language only isn't
        if key == "language" && !have.is_empty() {
            return None;
        }
        return Some(1);
    }
    let n = order.len() as u16;
    let p = order.iter().position(|x| *x == want).unwrap_or(0) as u16;
    let q = have.iter().filter_map(|x| order.iter().position(|o| o == x)).min().map(|v| v as u16).unwrap_or(n);
    Some(if q > p {
        q - p // below what was asked (q == n: the name doesn't say)
    } else {
        n + 1 + (p - q) // above what was asked: still used, but only when nothing at or below exists
    })
}

/// The release's quality vector (smaller = better), or None when it can't be used at all.
pub fn quality(c: &Cand, f: &Filter) -> Option<Vec<u16>> {
    RANK_KEYS.iter().map(|k| rank(c, f, k)).collect()
}

/// How far a release is from what was explicitly asked for (keys left on Any count as 0): what "short" means.
pub fn shortfall(c: &Cand, f: &Filter) -> Option<Vec<u16>> {
    // better than asked (a 4K copy when 1080p was asked) isn't short either
    RANK_KEYS
        .iter()
        .map(|k| {
            let n = order_of(k).len();
            rank(c, f, k).map(|r| if f.label(k).is_empty() || (n > 0 && r as usize > n) { 0 } else { r })
        })
        .collect()
}

/// Did this release fall short of what was asked on any key that counts? (which keys)
pub fn short_keys(q: &[u16]) -> Vec<&'static str> {
    RANK_KEYS.iter().zip(q.iter()).filter(|(_, r)| **r > 0).map(|(k, _)| *k).collect()
}

fn coarse(q: &[u16]) -> &[u16] {
    &q[..COARSE.min(q.len())]
}

/// The picture part used to judge "is this pack as good as the best singles": the resolution always, source and
/// HDR only when the person asked for them (left on Any they only break ties, so a pack isn't thrown away because
/// one single episode's name happens to say HDR).
fn picture(q: &[u16], f: &Filter) -> [u16; 3] {
    [q[0], if f.label("source").is_empty() { 0 } else { q[1] }, if f.label("range").is_empty() { 0 } else { q[2] }]
}

#[derive(Debug, Clone, PartialEq)]
pub struct Pick {
    pub cand: usize,
    /// the missing episodes this download fills (not the ones another pick already fills)
    pub fills: Vec<Ep>,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Plan {
    pub picks: Vec<Pick>,
    /// releases already in the torrent app that cover missing episodes
    pub busy: Vec<Pick>,
    /// episodes no matching release covers (searched, but nothing fits the filters)
    pub unmatched: Vec<Ep>,
    /// episodes skipped on purpose
    pub skipped: Vec<Ep>,
    /// planned episodes whose release falls short of what was asked on a key that counts (picture: resolution,
    /// source, HDR): worth a single-episode search in case a better copy exists
    pub short: Vec<Ep>,
    /// planned episodes worth a single-episode search: short, or covered with a worse picture than the best copy
    /// seen of any episode of the show (a 720p season pack when other episodes exist in 4K)
    pub upgradeable: Vec<Ep>,
}

/// Inputs that don't change between re-plans.
pub struct World<'a> {
    pub missing: &'a [Ep],
    /// season -> how many aired episodes it has (to judge whether a season pack is worth it)
    pub season_size: &'a HashMap<i64, usize>,
    pub cands: &'a [Cand],
    /// how many episodes each candidate holds in total (for per-episode size); same length as cands
    pub release_eps: &'a [usize],
}

/// An override: these episodes use this filter instead of the main one (a relaxation the person accepted).
#[derive(Debug, Clone, PartialEq)]
pub struct Override {
    pub eps: Vec<Ep>,
    pub filter: Filter,
}

/// Better first: has seeders, more seeders, then smaller per-episode size (same quality by filter), then earlier.
fn better(w: &World, f: &Filter, a: usize, b: usize) -> bool {
    let ca = &w.cands[a];
    let cb = &w.cands[b];
    let live = |c: &Cand| c.seeders.map(|s| s > 0).unwrap_or(false);
    if live(ca) != live(cb) {
        return live(ca);
    }
    if f.smaller {
        let za = per_episode_gb(ca, w.release_eps[a]).unwrap_or(f64::MAX);
        let zb = per_episode_gb(cb, w.release_eps[b]).unwrap_or(f64::MAX);
        if (za - zb).abs() > 1e-9 {
            return za < zb;
        }
    }
    let sa = ca.seeders.unwrap_or(0);
    let sb = cb.seeders.unwrap_or(0);
    if sa != sb {
        return sa > sb;
    }
    let za = per_episode_gb(ca, w.release_eps[a]).unwrap_or(f64::MAX);
    let zb = per_episode_gb(cb, w.release_eps[b]).unwrap_or(f64::MAX);
    if (za - zb).abs() > 1e-9 {
        return za < zb;
    }
    a < b
}

/// One planning pass over `todo` with one filter. Returns picks; removes what they fill from `todo`.
/// Quality first: for every episode, the best quality any usable release offers is worked out; a pack is only taken
/// when its picture (resolution, source, HDR) is as good as that for every episode it would fill, otherwise single
/// episodes are taken. Among equally good releases: fewest downloads, then seeders / size.
/// `fallback` = when no single episodes exist, a pack may be used even for a few episodes.
fn pass(w: &World, f: &Filter, todo: &mut BTreeSet<Ep>, used: &HashSet<usize>, fallback: bool) -> Vec<Pick> {
    let mut picks: Vec<Pick> = Vec::new();
    let mut taken: HashSet<usize> = used.clone();
    let qual: Vec<Option<Vec<u16>>> = w.cands.iter().enumerate().map(|(i, c)| if !c.busy && matches(c, f, w.release_eps[i]) { quality(c, f) } else { None }).collect();
    let ok: Vec<bool> = qual.iter().map(|q| q.is_some()).collect();
    // best quality on offer per still-open episode
    let mut best_q: HashMap<Ep, Vec<u16>> = HashMap::new();
    for (i, c) in w.cands.iter().enumerate() {
        if let Some(q) = &qual[i] {
            for e in &c.covers {
                if todo.contains(e) {
                    let slot = best_q.entry(*e).or_insert_with(|| q.clone());
                    if q < slot {
                        *slot = q.clone();
                    }
                }
            }
        }
    }
    let gain = |i: usize, todo: &BTreeSet<Ep>| -> Vec<Ep> { w.cands[i].covers.iter().filter(|e| todo.contains(e)).cloned().collect() };
    // a pack is acceptable for what it would fill when its picture is as good as the best on offer for each of them
    let good_enough = |i: usize, todo: &BTreeSet<Ep>| -> bool {
        let q = match &qual[i] {
            Some(q) => q,
            None => return false,
        };
        gain(i, todo).iter().all(|e| best_q.get(e).map(|b| picture(q, f) <= picture(b, f)).unwrap_or(true))
    };
    let take = |i: usize, todo: &mut BTreeSet<Ep>, picks: &mut Vec<Pick>, taken: &mut HashSet<usize>| {
        let fills = gain(i, todo);
        if fills.is_empty() {
            return;
        }
        for e in &fills {
            todo.remove(e);
        }
        taken.insert(i);
        picks.push(Pick { cand: i, fills });
    };
    let missing_in = |s: i64, todo: &BTreeSet<Ep>| todo.iter().filter(|e| e.0 == s).count();
    let worth_season = |s: i64, todo: &BTreeSet<Ep>| {
        let n = missing_in(s, todo);
        let size = *w.season_size.get(&s).unwrap_or(&n);
        n > 0 && (n * 2 >= size.max(1) || n >= 8)
    };
    // better pack: more filled, then better quality, then better(); a, i are both acceptable
    let pick_better = |a: usize, i: usize, todo: &BTreeSet<Ep>| -> bool {
        let (ga, gi) = (gain(a, todo).len(), gain(i, todo).len());
        if ga != gi {
            return ga > gi;
        }
        if qual[a] != qual[i] {
            return qual[a] < qual[i];
        }
        better(w, f, a, i)
    };

    // 1. a complete-series pack, when half or more of what's missing is in it
    if !todo.is_empty() {
        let total = todo.len();
        let best = (0..w.cands.len())
            .filter(|&i| ok[i] && !taken.contains(&i) && w.cands[i].tier == 0)
            .filter(|&i| gain(i, todo).len() * 2 >= total && good_enough(i, todo))
            .fold(None, |acc: Option<usize>, i| match acc {
                Some(a) if pick_better(a, i, todo) => Some(a),
                _ => Some(i),
            });
        if let Some(i) = best {
            take(i, todo, &mut picks, &mut taken);
        }
    }
    // 2. multi-season packs where every season they hold is worth a pack (most episodes filled first)
    loop {
        let best = (0..w.cands.len())
            .filter(|&i| ok[i] && !taken.contains(&i) && w.cands[i].tier == 1)
            .filter(|&i| {
                let g = gain(i, todo);
                let seasons: BTreeSet<i64> = g.iter().map(|e| e.0).collect();
                !g.is_empty() && seasons.len() >= 2 && seasons.iter().all(|s| worth_season(*s, todo)) && good_enough(i, todo)
            })
            .fold(None, |acc: Option<usize>, i| match acc {
                Some(a) if pick_better(a, i, todo) => Some(a),
                _ => Some(i),
            });
        match best {
            Some(i) => take(i, todo, &mut picks, &mut taken),
            None => break,
        }
    }
    // 3. season packs for seasons where half or more is missing
    let seasons: BTreeSet<i64> = todo.iter().map(|e| e.0).collect();
    for s in seasons {
        if !worth_season(s, todo) {
            continue;
        }
        let best = (0..w.cands.len())
            .filter(|&i| ok[i] && !taken.contains(&i) && (w.cands[i].tier == 2 || w.cands[i].tier == 1))
            .filter(|&i| gain(i, todo).iter().any(|e| e.0 == s) && good_enough(i, todo))
            .fold(None, |acc: Option<usize>, i| {
                let gi = gain(i, todo).iter().filter(|e| e.0 == s).count();
                match acc {
                    Some(a) => {
                        let ga = gain(a, todo).iter().filter(|e| e.0 == s).count();
                        // prefer a plain season pack over a bigger range for the same season
                        let ka = (ga, w.cands[a].tier == 2);
                        let ki = (gi, w.cands[i].tier == 2);
                        if ka > ki || (ka == ki && (qual[a] < qual[i] || (qual[a] == qual[i] && better(w, f, a, i)))) {
                            Some(a)
                        } else {
                            Some(i)
                        }
                    }
                    None => Some(i),
                }
            });
        if let Some(i) = best {
            take(i, todo, &mut picks, &mut taken);
        }
    }
    // 4. single episodes: the best quality first (a double-episode file fills two at once), but only when no pack
    //    offers a better picture for that episode (then step 5 takes the pack)
    let eps: Vec<Ep> = todo.iter().cloned().collect();
    let single_for = |e: Ep, todo: &BTreeSet<Ep>, taken: &HashSet<usize>| -> Option<usize> {
        (0..w.cands.len())
            .filter(|&i| ok[i] && !taken.contains(&i) && w.cands[i].tier == 3 && w.cands[i].covers.contains(&e))
            .fold(None, |acc: Option<usize>, i| match acc {
                Some(a) if qual[a] < qual[i] || (qual[a] == qual[i] && (gain(a, todo).len() > gain(i, todo).len() || (gain(a, todo).len() == gain(i, todo).len() && better(w, f, a, i)))) => Some(a),
                _ => Some(i),
            })
    };
    for e in &eps {
        if !todo.contains(e) {
            continue;
        }
        if let Some(i) = single_for(*e, todo, &taken) {
            let q = qual[i].as_ref().unwrap();
            if best_q.get(e).map(|b| picture(q, f) <= picture(b, f)).unwrap_or(true) {
                take(i, todo, &mut picks, &mut taken);
            }
        }
    }
    // 5. what's still open: the best matching pack that holds it (a whole season for a few episodes beats a worse
    //    picture or nothing)
    if fallback {
        loop {
            let best = (0..w.cands.len())
                .filter(|&i| ok[i] && !taken.contains(&i) && w.cands[i].tier < 3 && !gain(i, todo).is_empty() && good_enough(i, todo))
                .fold(None, |acc: Option<usize>, i| {
                    // fewest wasted episodes per filled episode, then more filled
                    let gi = gain(i, todo).len();
                    let wi = w.release_eps[i].saturating_sub(gi);
                    match acc {
                        Some(a) => {
                            let ga = gain(a, todo).len();
                            let wa = w.release_eps[a].saturating_sub(ga);
                            // compare wa/ga vs wi/gi without division
                            let lhs = wa * gi;
                            let rhs = wi * ga;
                            if lhs < rhs || (lhs == rhs && (ga > gi || (ga == gi && better(w, f, a, i)))) {
                                Some(a)
                            } else {
                                Some(i)
                            }
                        }
                        None => Some(i),
                    }
                });
            match best {
                Some(i) => take(i, todo, &mut picks, &mut taken),
                None => break,
            }
        }
    }
    // 6. still open (no pack allowed or none usable): the best single there is, whatever its picture
    let eps: Vec<Ep> = todo.iter().cloned().collect();
    for e in eps {
        if !todo.contains(&e) {
            continue;
        }
        if let Some(i) = single_for(e, todo, &taken) {
            take(i, todo, &mut picks, &mut taken);
        }
    }
    picks
}

/// Plan everything: busy torrents first, then the main filter, then each override for its own episodes.
pub fn plan(w: &World, f: &Filter, overrides: &[Override], skip: &BTreeSet<Ep>, fallback: bool) -> Plan {
    let mut out = Plan::default();
    let mut todo: BTreeSet<Ep> = w.missing.iter().cloned().filter(|e| !skip.contains(e)).collect();
    out.skipped = w.missing.iter().cloned().filter(|e| skip.contains(e)).collect();
    // already downloading: whatever filter
    for (i, c) in w.cands.iter().enumerate() {
        if !c.busy {
            continue;
        }
        let fills: Vec<Ep> = c.covers.iter().filter(|e| todo.contains(e)).cloned().collect();
        if fills.is_empty() {
            continue;
        }
        for e in &fills {
            todo.remove(e);
        }
        out.busy.push(Pick { cand: i, fills });
    }
    let overridden: BTreeSet<Ep> = overrides.iter().flat_map(|o| o.eps.iter().cloned()).collect();
    let mut main_todo: BTreeSet<Ep> = todo.iter().filter(|e| !overridden.contains(e)).cloned().collect();
    let mut used: HashSet<usize> = HashSet::new();
    let picks = pass(w, f, &mut main_todo, &used, fallback);
    used.extend(picks.iter().map(|p| p.cand));
    out.picks.extend(picks);
    let mut rest: BTreeSet<Ep> = main_todo;
    for o in overrides {
        let mut t: BTreeSet<Ep> = o.eps.iter().filter(|e| todo.contains(e) && !out.picks.iter().any(|p| p.fills.contains(e))).cloned().collect();
        let picks = pass(w, &o.filter, &mut t, &used, fallback);
        used.extend(picks.iter().map(|p| p.cand));
        out.picks.extend(picks);
        rest.extend(t);
    }
    out.unmatched = rest.into_iter().collect();
    // which planned episodes came out below what was asked (on what you see), with whichever filter planned them
    // the best resolution seen for any episode of the show
    let show_best: Option<u16> = w.cands.iter().enumerate().filter(|(i, c)| !c.busy && matches(c, f, w.release_eps[*i])).filter_map(|(_, c)| quality(c, f)).map(|q| q[0]).min();
    for p in &out.picks {
        let filt = overrides.iter().find(|o| p.fills.iter().any(|e| o.eps.contains(e))).map(|o| &o.filter).unwrap_or(f);
        let c = &w.cands[p.cand];
        let short = shortfall(c, filt).map(|q| coarse(&q).iter().any(|r| *r > 0)).unwrap_or(false);
        if short {
            out.short.extend(p.fills.iter().cloned());
        }
        let below_best = match (quality(c, f), show_best) {
            (Some(q), Some(b)) => q[0] > b,
            _ => false,
        };
        if short || below_best {
            out.upgradeable.extend(p.fills.iter().cloned());
        }
    }
    out.short.sort();
    out.upgradeable.sort();
    out
}

/// The plan, kept within `max_total` bytes when a limit is set: the original plan when it fits, otherwise the best
/// option of `storage_options` that does (same quality with smaller files first, then a lower picture). Returns the
/// plan and the filter it was made with (the person's own filter when nothing had to change).
pub fn plan_within(w: &World, f: &Filter, overrides: &[Override], skip: &BTreeSet<Ep>, fallback: bool, max_total: Option<i64>) -> (Plan, Filter) {
    let p = plan(w, f, overrides, skip, fallback);
    let limit = match max_total {
        Some(l) if plan_bytes(w, &p) > l => l,
        _ => return (p, f.clone()),
    };
    for o in storage_options(w, f, overrides, skip, limit) {
        if o.fits {
            return (plan(w, &o.filter, overrides, skip, fallback), o.filter);
        }
    }
    (p, f.clone())
}

/// "Allow X for these episodes -> finds N": for each filter that is set, try the alternatives seen among releases
/// that hold unmatched episodes, and say how many of them each alternative would fill. Best first.
#[derive(Debug, Clone, PartialEq)]
pub struct Suggestion {
    /// which filter to change: a label key, "remux", "pack", "minSeeders", "size", "include", "exclude", "indexer", "protocol"
    pub key: String,
    /// the new value ("" = Any / no limit)
    pub value: String,
    /// unmatched episodes it would fill
    pub finds: Vec<Ep>,
}

pub fn suggestions(w: &World, f: &Filter, unmatched: &[Ep]) -> Vec<Suggestion> {
    if unmatched.is_empty() {
        return vec![];
    }
    let open: BTreeSet<Ep> = unmatched.iter().cloned().collect();
    let relevant: Vec<usize> = (0..w.cands.len()).filter(|&i| !w.cands[i].busy && w.cands[i].covers.iter().any(|e| open.contains(e))).collect();
    let mut out: Vec<Suggestion> = Vec::new();
    let try_filter = |g: &Filter| -> Vec<Ep> {
        let mut todo = open.clone();
        let picks = pass(w, g, &mut todo, &HashSet::new(), true);
        let mut v: Vec<Ep> = picks.into_iter().flat_map(|p| p.fills).collect();
        v.sort();
        v
    };
    let mut push = |key: &str, value: &str, finds: Vec<Ep>| {
        if !finds.is_empty() && !out.iter().any(|s| s.key == key && s.value == value) {
            out.push(Suggestion { key: key.into(), value: value.into(), finds });
        }
    };
    for k in LABEL_KEYS {
        let cur = f.label(k).to_string();
        // only a strict label can leave episodes unmatched; a preferred one already falls back to the next best
        if cur.is_empty() || !f.strict.contains(k) {
            continue;
        }
        {
            let mut g = f.clone();
            g.strict.remove(k);
            push("prefer", k, try_filter(&g));
        }
        // each alternative label seen on a relevant release
        let mut alts: BTreeSet<String> = BTreeSet::new();
        for &i in &relevant {
            if let Some(v) = w.cands[i].tags.get(k) {
                for x in v {
                    if *x != cur {
                        alts.insert(x.clone());
                    }
                }
            }
        }
        for a in alts {
            let mut g = f.clone();
            g.labels.insert(k.to_string(), a.clone());
            push(k, &a, try_filter(&g));
        }
        let mut g = f.clone();
        g.labels.remove(k);
        g.strict.remove(k);
        push(k, "", try_filter(&g));
    }
    if !f.remux.is_empty() {
        let mut g = f.clone();
        g.remux.clear();
        push("remux", "", try_filter(&g));
    }
    if !f.pack.is_empty() {
        let mut g = f.clone();
        g.pack.clear();
        push("pack", "", try_filter(&g));
    }
    if f.min_seeders.is_some() {
        let mut g = f.clone();
        g.min_seeders = None;
        push("minSeeders", "", try_filter(&g));
    }
    if f.min_size.is_some() || f.max_size.is_some() {
        let mut g = f.clone();
        g.min_size = None;
        g.max_size = None;
        push("size", "", try_filter(&g));
    }
    if !f.include.is_empty() {
        let mut g = f.clone();
        g.include.clear();
        push("include", "", try_filter(&g));
    }
    if !f.exclude.is_empty() {
        let mut g = f.clone();
        g.exclude.clear();
        push("exclude", "", try_filter(&g));
    }
    if !f.indexer.is_empty() {
        let mut g = f.clone();
        g.indexer.clear();
        push("indexer", "", try_filter(&g));
    }
    if !f.protocol.is_empty() {
        let mut g = f.clone();
        g.protocol.clear();
        push("protocol", "", try_filter(&g));
    }
    // most episodes found first; a specific alternative before "Any" when they find the same
    out.sort_by(|a, b| {
        b.finds.len().cmp(&a.finds.len()).then_with(|| (b.key == "prefer").cmp(&(a.key == "prefer"))).then_with(|| a.value.is_empty().cmp(&b.value.is_empty()))
    });
    out.truncate(6);
    out
}


/// Bytes a plan would download (releases with no known size count as 0).
pub fn plan_bytes(w: &World, p: &Plan) -> i64 {
    p.picks.iter().filter_map(|x| w.cands[x.cand].size).sum()
}

/// A way to make the plan fit the free space, worked out but never applied unless the person picks it.
#[derive(Debug, Clone, PartialEq)]
pub struct StorageOption {
    /// "smaller" (same quality, smaller files), "resolution" (step the picture down)
    pub kind: String,
    /// the resolution stepped down to (kind "resolution")
    pub value: String,
    pub filter: Filter,
    pub bytes: i64,
    pub fits: bool,
    /// episodes that would no longer be planned with this option (should be none; listed when there are)
    pub lost: usize,
}

/// When the plan doesn't fit in `free` bytes: smaller files at the same quality, then the picture stepped down one
/// or two resolutions; each with what it would download. Options that don't save space are left out.
pub fn storage_options(w: &World, f: &Filter, overrides: &[Override], skip: &BTreeSet<Ep>, free: i64) -> Vec<StorageOption> {
    let now = plan(w, f, overrides, skip, true);
    let bytes = plan_bytes(w, &now);
    if bytes <= free {
        return vec![];
    }
    let planned = |p: &Plan| p.picks.iter().map(|x| x.fills.len()).sum::<usize>();
    let base_n = planned(&now);
    let mut out: Vec<StorageOption> = Vec::new();
    let mut add = |kind: &str, value: &str, g: Filter| {
        let p = plan(w, &g, overrides, skip, true);
        let b = plan_bytes(w, &p);
        if b < bytes && !out.iter().any(|o: &StorageOption| o.bytes == b) {
            out.push(StorageOption { kind: kind.into(), value: value.into(), filter: g, bytes: b, fits: b <= free, lost: base_n.saturating_sub(planned(&p)) });
        }
    };
    let mut g = f.clone();
    g.smaller = true;
    add("smaller", "", g.clone());
    // the best resolution the plan uses now, then each one below it
    let order = order_of("resolution");
    let top = now.picks.iter().filter_map(|x| w.cands[x.cand].tags.get("resolution").and_then(|v| v.iter().filter_map(|l| order.iter().position(|o| o == l)).min())).min();
    if let Some(t) = top {
        for res in order.iter().skip(t + 1).take(2) {
            let mut h = g.clone();
            h.labels.insert("resolution".into(), (*res).into());
            h.strict.remove("resolution");
            add("resolution", res, h);
        }
    }
    out
}

/// "S01E01–E10, S02E03" style label for a list of episodes.
pub fn eps_label(eps: &[Ep]) -> String {
    let mut v: Vec<Ep> = eps.to_vec();
    v.sort();
    v.dedup();
    let mut parts: Vec<String> = Vec::new();
    let mut i = 0;
    while i < v.len() {
        let (s, a) = v[i];
        let mut j = i;
        while j + 1 < v.len() && v[j + 1].0 == s && v[j + 1].1 == v[j].1 + 1 {
            j += 1;
        }
        let b = v[j].1;
        let sp = if s == 0 { "Specials ".to_string() } else { String::new() };
        if a == b {
            parts.push(format!("{}S{:02}E{:02}", sp, s, a));
        } else {
            parts.push(format!("{}S{:02}E{:02}–E{:02}", sp, s, a, b));
        }
        i = j + 1;
    }
    if parts.len() > 6 {
        let more = parts.len() - 5;
        parts.truncate(5);
        parts.push(format!("+{} more", more));
    }
    parts.join(", ")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tags(res: &str, src: &str) -> HashMap<String, Vec<String>> {
        let mut m = HashMap::new();
        if !res.is_empty() {
            m.insert("resolution".to_string(), vec![res.to_string()]);
        }
        if !src.is_empty() {
            m.insert("source".to_string(), vec![src.to_string()]);
        }
        m
    }
    fn cand(tier: u8, covers: Vec<Ep>, seeders: i64, size_gb: f64, res: &str, src: &str) -> Cand {
        Cand { tier, covers, seeders: Some(seeders), size: Some((size_gb * 1e9) as i64), tags: tags(res, src), title_lower: format!("t{}", tier), protocol: "torrent".into(), ..Default::default() }
    }
    fn season(s: i64, n: i64) -> Vec<Ep> {
        (1..=n).map(|e| (s, e)).collect()
    }
    fn world<'a>(missing: &'a [Ep], sizes: &'a HashMap<i64, usize>, cands: &'a [Cand], rel: &'a [usize]) -> World<'a> {
        World { missing, season_size: sizes, cands, release_eps: rel }
    }
    fn f_res(r: &str) -> Filter {
        let mut f = Filter::default();
        if !r.is_empty() {
            f.labels.insert("resolution".into(), r.into());
        }
        f
    }

    #[test]
    fn complete_pack_beats_everything_when_most_is_missing() {
        let missing: Vec<Ep> = [season(1, 10), season(2, 10)].concat();
        let sizes: HashMap<i64, usize> = [(1, 10), (2, 10)].into_iter().collect();
        let cands = vec![
            cand(0, missing.clone(), 50, 40.0, "1080p", "Blu-ray"),
            cand(2, season(1, 10), 90, 10.0, "1080p", "Blu-ray"),
            cand(3, vec![(1, 1)], 300, 1.0, "1080p", "Blu-ray"),
        ];
        let rel = vec![20, 10, 1];
        let p = plan(&world(&missing, &sizes, &cands, &rel), &f_res("1080p"), &[], &BTreeSet::new(), true);
        assert_eq!(p.picks.len(), 1);
        assert_eq!(p.picks[0].cand, 0);
        assert!(p.unmatched.is_empty());
    }

    #[test]
    fn season_packs_then_singles_for_gaps() {
        // season 1: all 8 missing -> pack; season 2: 2 of 10 missing -> singles
        let missing: Vec<Ep> = [season(1, 8), vec![(2, 3), (2, 7)]].concat();
        let sizes: HashMap<i64, usize> = [(1, 8), (2, 10)].into_iter().collect();
        let cands = vec![
            cand(2, season(1, 8), 20, 8.0, "1080p", "WEB-DL"),
            cand(2, vec![(2, 3), (2, 7)], 40, 10.0, "1080p", "WEB-DL"), // season 2 pack (only 2 of its eps are missing)
            cand(3, vec![(2, 3)], 10, 1.0, "1080p", "WEB-DL"),
            cand(3, vec![(2, 7)], 10, 1.0, "1080p", "WEB-DL"),
        ];
        let rel = vec![8, 10, 1, 1];
        let p = plan(&world(&missing, &sizes, &cands, &rel), &f_res("1080p"), &[], &BTreeSet::new(), true);
        let chosen: BTreeSet<usize> = p.picks.iter().map(|x| x.cand).collect();
        assert_eq!(chosen, [0, 2, 3].into_iter().collect());
        assert!(p.unmatched.is_empty());
    }

    #[test]
    fn fallback_pack_when_no_singles_exist() {
        let missing = vec![(2, 3)];
        let sizes: HashMap<i64, usize> = [(2, 10)].into_iter().collect();
        let cands = vec![cand(2, vec![(2, 3)], 40, 10.0, "1080p", "WEB-DL")];
        let rel = vec![10];
        let w = world(&missing, &sizes, &cands, &rel);
        assert_eq!(plan(&w, &f_res("1080p"), &[], &BTreeSet::new(), false).unmatched, vec![(2, 3)]);
        let p = plan(&w, &f_res("1080p"), &[], &BTreeSet::new(), true);
        assert_eq!(p.picks.len(), 1);
    }

    #[test]
    fn overlapping_packs_are_not_both_taken() {
        let missing: Vec<Ep> = [season(1, 6), season(2, 6), season(3, 6)].concat();
        let sizes: HashMap<i64, usize> = [(1, 6), (2, 6), (3, 6)].into_iter().collect();
        let cands = vec![
            cand(1, [season(1, 6), season(2, 6)].concat(), 30, 20.0, "2160p / 4K", "Blu-ray"), // S01-S02
            cand(2, season(2, 6), 80, 10.0, "2160p / 4K", "Blu-ray"),
            cand(2, season(3, 6), 10, 10.0, "2160p / 4K", "Blu-ray"),
        ];
        let rel = vec![12, 6, 6];
        let p = plan(&world(&missing, &sizes, &cands, &rel), &f_res("2160p / 4K"), &[], &BTreeSet::new(), true);
        let chosen: Vec<usize> = p.picks.iter().map(|x| x.cand).collect();
        assert_eq!(chosen, vec![0, 2]);
        let filled: usize = p.picks.iter().map(|x| x.fills.len()).sum();
        assert_eq!(filled, 18);
    }

    #[test]
    fn double_episode_file_fills_two() {
        let missing = vec![(1, 16), (1, 17)];
        let sizes: HashMap<i64, usize> = [(1, 20)].into_iter().collect();
        let cands = vec![cand(3, vec![(1, 16)], 100, 1.0, "1080p", ""), cand(3, vec![(1, 16), (1, 17)], 5, 2.0, "1080p", "")];
        let rel = vec![1, 2];
        let p = plan(&world(&missing, &sizes, &cands, &rel), &f_res("1080p"), &[], &BTreeSet::new(), true);
        assert_eq!(p.picks.len(), 1);
        assert_eq!(p.picks[0].cand, 1);
    }

    #[test]
    fn specials_and_skip() {
        let missing = vec![(0, 1), (0, 2), (1, 1)];
        let sizes: HashMap<i64, usize> = [(0, 2), (1, 1)].into_iter().collect();
        let cands = vec![cand(3, vec![(0, 1)], 3, 1.0, "1080p", ""), cand(3, vec![(1, 1)], 3, 1.0, "1080p", "")];
        let rel = vec![1, 1];
        let skip: BTreeSet<Ep> = [(0, 2)].into_iter().collect();
        let p = plan(&world(&missing, &sizes, &cands, &rel), &f_res("1080p"), &[], &skip, true);
        assert_eq!(p.picks.len(), 2);
        assert!(p.unmatched.is_empty());
        assert_eq!(p.skipped, vec![(0, 2)]);
        assert_eq!(eps_label(&[(0, 1), (0, 2), (1, 1)]), "Specials S00E01–E02, S01E01");
    }

    #[test]
    fn busy_torrents_cover_and_are_not_resent() {
        let missing = season(1, 4);
        let sizes: HashMap<i64, usize> = [(1, 4)].into_iter().collect();
        let mut busy = cand(2, season(1, 4), 1, 4.0, "720p", "");
        busy.busy = true;
        let cands = vec![busy, cand(2, season(1, 4), 50, 4.0, "1080p", "")];
        let rel = vec![4, 4];
        let p = plan(&world(&missing, &sizes, &cands, &rel), &f_res("1080p"), &[], &BTreeSet::new(), true);
        assert!(p.picks.is_empty());
        assert_eq!(p.busy.len(), 1);
    }

    #[test]
    fn no_match_relaxation_suggestions_and_override() {
        // 4K wanted; episodes 3 and 4 only exist in 1080p, episode 5 only as WEB-DL 4K but filter wants Blu-ray
        let missing = season(1, 5);
        let sizes: HashMap<i64, usize> = [(1, 20)].into_iter().collect();
        let cands = vec![
            cand(3, vec![(1, 1)], 9, 5.0, "2160p / 4K", "Blu-ray"),
            cand(3, vec![(1, 2)], 9, 5.0, "2160p / 4K", "Blu-ray"),
            cand(3, vec![(1, 3)], 9, 2.0, "1080p", "Blu-ray"),
            cand(3, vec![(1, 4)], 9, 2.0, "1080p", "Blu-ray"),
            cand(3, vec![(1, 5)], 9, 5.0, "2160p / 4K", "WEB-DL"),
        ];
        let rel = vec![1; 5];
        let mut f = f_res("2160p / 4K");
        f.labels.insert("source".into(), "Blu-ray".into());
        f.strict = ["resolution", "source"].iter().map(|s| s.to_string()).collect();
        let w = world(&missing, &sizes, &cands, &rel);
        let p = plan(&w, &f, &[], &BTreeSet::new(), true);
        assert_eq!(p.unmatched, vec![(1, 3), (1, 4), (1, 5)]);
        let s = suggestions(&w, &f, &p.unmatched);
        assert_eq!((s[0].key.as_str(), s[0].value.as_str()), ("prefer", "resolution"));
        assert_eq!(s[0].finds, vec![(1, 3), (1, 4)]);
        assert!(s.iter().any(|x| x.key == "resolution" && x.value == "1080p" && x.finds == vec![(1, 3), (1, 4)]));
        assert!(s.iter().any(|x| x.key == "source" && x.value == "WEB-DL" && x.finds == vec![(1, 5)]));
        // accept "Allow 1080p for these 2"
        let mut g = f.clone();
        g.labels.insert("resolution".into(), "1080p".into());
        let ov = vec![Override { eps: vec![(1, 3), (1, 4)], filter: g }];
        let p2 = plan(&w, &f, &ov, &BTreeSet::new(), true);
        assert_eq!(p2.unmatched, vec![(1, 5)]);
        assert_eq!(p2.picks.len(), 4);
    }

    #[test]
    fn pack_filter_and_per_episode_size() {
        let missing = season(1, 10);
        let sizes: HashMap<i64, usize> = [(1, 10)].into_iter().collect();
        let mut cands = vec![cand(2, season(1, 10), 50, 30.0, "1080p", "")];
        cands.extend((1..=10).map(|e| cand(3, vec![(1, e)], 5, 1.0, "1080p", "")));
        let rel: Vec<usize> = std::iter::once(10).chain(std::iter::repeat(1).take(10)).collect();
        let w = world(&missing, &sizes, &cands, &rel);
        let mut f = f_res("1080p");
        f.pack = "Single episodes".into();
        assert_eq!(plan(&w, &f, &[], &BTreeSet::new(), true).picks.len(), 10);
        let mut g = f_res("1080p");
        g.max_size = Some(2.0); // the pack is 3 GB per episode: too big
        assert_eq!(plan(&w, &g, &[], &BTreeSet::new(), true).picks.len(), 10);
        let h = f_res("1080p");
        assert_eq!(plan(&w, &h, &[], &BTreeSet::new(), true).picks.len(), 1);
    }

    #[test]
    fn seeders_minimum() {
        let missing = vec![(1, 1)];
        let sizes: HashMap<i64, usize> = [(1, 1)].into_iter().collect();
        let cands = vec![cand(3, vec![(1, 1)], 2, 1.0, "1080p", "")];
        let rel = vec![1];
        let mut f = f_res("");
        f.min_seeders = Some(5);
        let w = world(&missing, &sizes, &cands, &rel);
        let p = plan(&w, &f, &[], &BTreeSet::new(), true);
        assert_eq!(p.unmatched, vec![(1, 1)]);
        assert_eq!(suggestions(&w, &f, &p.unmatched)[0].key, "minSeeders");
    }

    fn f_pref(r: &str) -> Filter {
        f_res(r)
    }

    #[test]
    fn prefer_takes_the_next_best_per_episode() {
        // 4K wanted (a preference): 1, 2 and 5 exist in 4K, 3 and 4 only in 1080p -> everything planned, 3 and 4 marked short
        let missing = season(1, 5);
        let sizes: HashMap<i64, usize> = [(1, 20)].into_iter().collect();
        let cands = vec![
            cand(3, vec![(1, 1)], 9, 5.0, "2160p / 4K", "WEB-DL"),
            cand(3, vec![(1, 1)], 99, 2.0, "1080p", "WEB-DL"),
            cand(3, vec![(1, 2)], 9, 5.0, "2160p / 4K", "WEB-DL"),
            cand(3, vec![(1, 3)], 9, 2.0, "1080p", "WEB-DL"),
            cand(3, vec![(1, 4)], 9, 1.0, "720p", "WEB-DL"),
            cand(3, vec![(1, 4)], 9, 2.0, "1080p", "WEB-DL"),
            cand(3, vec![(1, 5)], 9, 5.0, "2160p / 4K", "WEB-DL"),
        ];
        let rel = vec![1; cands.len()];
        let w = world(&missing, &sizes, &cands, &rel);
        let p = plan(&w, &f_pref("2160p / 4K"), &[], &BTreeSet::new(), true);
        assert!(p.unmatched.is_empty());
        let chosen: BTreeSet<usize> = p.picks.iter().map(|x| x.cand).collect();
        // 4K over a better-seeded 1080p for episode 1; 1080p over 720p for episode 4
        assert_eq!(chosen, [0, 2, 3, 5, 6].into_iter().collect());
        assert_eq!(p.short, vec![(1, 3), (1, 4)]);
    }

    #[test]
    fn worse_pack_loses_to_better_singles() {
        // season 2 (8 episodes, all missing): a 720p season pack, and every episode as a 4K single
        let missing = season(2, 8);
        let sizes: HashMap<i64, usize> = [(2, 8)].into_iter().collect();
        let mut cands = vec![cand(2, season(2, 8), 500, 6.0, "720p", "WEB-DL")];
        cands.extend((1..=8).map(|e| cand(3, vec![(2, e)], 20, 6.0, "2160p / 4K", "WEB-DL")));
        let rel: Vec<usize> = std::iter::once(8).chain(std::iter::repeat(1).take(8)).collect();
        let w = world(&missing, &sizes, &cands, &rel);
        let p = plan(&w, &f_pref("2160p / 4K"), &[], &BTreeSet::new(), true);
        assert_eq!(p.picks.len(), 8);
        assert!(p.picks.iter().all(|x| x.cand != 0));
        assert!(p.short.is_empty());
        // with nothing asked for, the highest quality is the default: the 4K singles still win
        let p = plan(&w, &f_pref(""), &[], &BTreeSet::new(), true);
        assert_eq!(p.picks.len(), 8);
        assert!(p.short.is_empty());
        // asking for 720p makes the pack the best fit (fewest downloads)
        let p = plan(&w, &f_pref("720p"), &[], &BTreeSet::new(), true);
        assert_eq!(p.picks.len(), 1);
        // two episodes have no 4K single: 6 singles, and the pack only for the other 2 (the best there is for them)
        let missing2 = season(2, 8);
        let mut c2 = vec![cand(2, season(2, 8), 500, 6.0, "720p", "WEB-DL")];
        c2.extend((1..=6).map(|e| cand(3, vec![(2, e)], 20, 6.0, "2160p / 4K", "WEB-DL")));
        let rel2: Vec<usize> = std::iter::once(8).chain(std::iter::repeat(1).take(6)).collect();
        let w2 = world(&missing2, &sizes, &c2, &rel2);
        let p = plan(&w2, &f_pref("2160p / 4K"), &[], &BTreeSet::new(), true);
        assert_eq!(p.picks.len(), 7);
        assert!(p.unmatched.is_empty());
        assert_eq!(p.short, vec![(2, 7), (2, 8)]);
    }

    #[test]
    fn equally_good_pack_beats_singles() {
        let missing = season(1, 6);
        let sizes: HashMap<i64, usize> = [(1, 6)].into_iter().collect();
        let mut cands = vec![cand(2, season(1, 6), 30, 12.0, "1080p", "Blu-ray")];
        cands.extend((1..=6).map(|e| cand(3, vec![(1, e)], 90, 2.0, "1080p", "Blu-ray")));
        let rel: Vec<usize> = std::iter::once(6).chain(std::iter::repeat(1).take(6)).collect();
        let p = plan(&world(&missing, &sizes, &cands, &rel), &f_pref("1080p"), &[], &BTreeSet::new(), true);
        assert_eq!(p.picks.len(), 1);
        assert_eq!(p.picks[0].cand, 0);
    }

    #[test]
    fn strict_vs_prefer() {
        let missing = season(1, 2);
        let sizes: HashMap<i64, usize> = [(1, 10)].into_iter().collect();
        let cands = vec![cand(3, vec![(1, 1)], 9, 5.0, "2160p / 4K", ""), cand(3, vec![(1, 2)], 9, 2.0, "1080p", "")];
        let rel = vec![1, 1];
        let w = world(&missing, &sizes, &cands, &rel);
        let mut f = f_res("2160p / 4K");
        assert!(plan(&w, &f, &[], &BTreeSet::new(), true).unmatched.is_empty());
        f.strict.insert("resolution".into());
        assert_eq!(plan(&w, &f, &[], &BTreeSet::new(), true).unmatched, vec![(1, 2)]);
    }

    #[test]
    fn below_the_target_before_above_it() {
        // 1080p wanted: 720p is "the next best", 4K only when nothing at or below exists
        let missing = season(1, 2);
        let sizes: HashMap<i64, usize> = [(1, 10)].into_iter().collect();
        let cands = vec![
            cand(3, vec![(1, 1)], 9, 8.0, "2160p / 4K", ""),
            cand(3, vec![(1, 1)], 9, 1.0, "720p", ""),
            cand(3, vec![(1, 2)], 9, 8.0, "2160p / 4K", ""),
        ];
        let rel = vec![1, 1, 1];
        let p = plan(&world(&missing, &sizes, &cands, &rel), &f_res("1080p"), &[], &BTreeSet::new(), true);
        let chosen: BTreeSet<usize> = p.picks.iter().map(|x| x.cand).collect();
        assert_eq!(chosen, [1, 2].into_iter().collect());
    }

    #[test]
    fn smaller_files_when_asked() {
        let missing = vec![(1, 1)];
        let sizes: HashMap<i64, usize> = [(1, 1)].into_iter().collect();
        let cands = vec![cand(3, vec![(1, 1)], 100, 10.0, "1080p", ""), cand(3, vec![(1, 1)], 20, 3.0, "1080p", "")];
        let rel = vec![1, 1];
        let w = world(&missing, &sizes, &cands, &rel);
        let mut f = f_res("1080p");
        assert_eq!(plan(&w, &f, &[], &BTreeSet::new(), true).picks[0].cand, 0);
        f.smaller = true;
        assert_eq!(plan(&w, &f, &[], &BTreeSet::new(), true).picks[0].cand, 1);
    }

    #[test]
    fn another_language_only_is_not_the_next_best() {
        let missing = season(1, 2);
        let sizes: HashMap<i64, usize> = [(1, 10)].into_iter().collect();
        let mut fr = cand(3, vec![(1, 1)], 99, 2.0, "1080p", "");
        fr.tags.insert("language".into(), vec!["French".into()]);
        let mut en = cand(3, vec![(1, 2)], 9, 2.0, "1080p", "");
        en.tags.insert("language".into(), vec!["English".into(), "French".into()]);
        let unknown = cand(3, vec![(1, 1)], 3, 2.0, "1080p", "");
        let cands = vec![fr, en, unknown];
        let rel = vec![1, 1, 1];
        let mut f = f_res("");
        f.labels.insert("language".into(), "English".into());
        let p = plan(&world(&missing, &sizes, &cands, &rel), &f, &[], &BTreeSet::new(), true);
        let chosen: BTreeSet<usize> = p.picks.iter().map(|x| x.cand).collect();
        assert_eq!(chosen, [1, 2].into_iter().collect());
    }

    #[test]
    fn storage_limited_offers_smaller_and_lower() {
        let missing = season(1, 4);
        let sizes: HashMap<i64, usize> = [(1, 4)].into_iter().collect();
        let mut cands = Vec::new();
        for e in 1..=4 {
            cands.push(cand(3, vec![(1, e)], 90, 10.0, "2160p / 4K", "")); // AVC 4K
            cands.push(cand(3, vec![(1, e)], 10, 6.0, "2160p / 4K", "")); // HEVC 4K, fewer seeders
            cands.push(cand(3, vec![(1, e)], 50, 2.0, "1080p", ""));
            cands.push(cand(3, vec![(1, e)], 50, 1.0, "720p", ""));
        }
        let rel = vec![1; cands.len()];
        let w = world(&missing, &sizes, &cands, &rel);
        let f = f_res("2160p / 4K");
        let now = plan(&w, &f, &[], &BTreeSet::new(), true);
        assert_eq!(plan_bytes(&w, &now), 40_000_000_000);
        // 30 GB free: plenty -> nothing offered
        assert!(storage_options(&w, &f, &[], &BTreeSet::new(), 50_000_000_000).is_empty());
        let o = storage_options(&w, &f, &[], &BTreeSet::new(), 30_000_000_000);
        assert_eq!(o[0].kind, "smaller");
        assert_eq!(o[0].bytes, 24_000_000_000);
        assert!(o[0].fits && o[0].lost == 0);
        assert!(o.iter().any(|x| x.kind == "resolution" && x.value == "1080p" && x.bytes == 8_000_000_000));
        assert!(o.iter().any(|x| x.kind == "resolution" && x.value == "720p" && x.bytes == 4_000_000_000));
        // the plan itself is untouched: never dropped for size unless picked
        assert_eq!(plan_bytes(&w, &plan(&w, &f, &[], &BTreeSet::new(), true)), 40_000_000_000);
    }

    #[test]
    fn upgradeable_when_other_episodes_exist_better() {
        // only a 720p pack found so far for season 2, but season 1 exists in 4K: season 2 is worth single searches
        let missing: Vec<Ep> = [season(1, 2), season(2, 2)].concat();
        let sizes: HashMap<i64, usize> = [(1, 2), (2, 2)].into_iter().collect();
        let cands = vec![cand(2, season(1, 2), 9, 10.0, "2160p / 4K", ""), cand(2, season(2, 2), 9, 2.0, "720p", "")];
        let rel = vec![2, 2];
        let p = plan(&world(&missing, &sizes, &cands, &rel), &f_res(""), &[], &BTreeSet::new(), true);
        assert!(p.short.is_empty());
        assert_eq!(p.upgradeable, season(2, 2));
    }

    #[test]
    fn max_total_picks_the_best_option_that_fits() {
        let missing = season(1, 2);
        let sizes: HashMap<i64, usize> = [(1, 2)].into_iter().collect();
        let mut cands = Vec::new();
        for e in 1..=2 {
            cands.push(cand(3, vec![(1, e)], 90, 10.0, "2160p / 4K", ""));
            cands.push(cand(3, vec![(1, e)], 10, 7.0, "2160p / 4K", ""));
            cands.push(cand(3, vec![(1, e)], 50, 2.0, "1080p", ""));
        }
        let rel = vec![1; cands.len()];
        let w = world(&missing, &sizes, &cands, &rel);
        let f = f_res("");
        let (p, g) = plan_within(&w, &f, &[], &BTreeSet::new(), true, Some(15_000_000_000));
        assert_eq!(plan_bytes(&w, &p), 14_000_000_000);
        assert!(g.smaller);
        let (p, g) = plan_within(&w, &f, &[], &BTreeSet::new(), true, Some(5_000_000_000));
        assert_eq!(plan_bytes(&w, &p), 4_000_000_000);
        assert_eq!(g.labels.get("resolution").map(|s| s.as_str()), Some("1080p"));
        let (p, _) = plan_within(&w, &f, &[], &BTreeSet::new(), true, None);
        assert_eq!(plan_bytes(&w, &p), 20_000_000_000);
    }

    #[test]
    fn another_hdr_flavour_counts_as_hdr() {
        let mut f = Filter::default();
        f.labels.insert("range".into(), "HDR10+".into());
        let mut dv = cand(1, vec![], 10, 1.0, "2160p / 4K", "Blu-ray");
        dv.tags.insert("range".into(), vec!["Any HDR".into(), "Dolby Vision".into()]);
        let sdr = cand(1, vec![], 10, 1.0, "2160p / 4K", "Blu-ray");
        assert_eq!(rank(&dv, &f, "range"), Some(0));
        assert!(rank(&sdr, &f, "range").unwrap() > 0);
        f.strict.insert("range".into());
        assert_eq!(rank(&dv, &f, "range"), None);
    }
}
