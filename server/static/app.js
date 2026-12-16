/* =====================================================================
   Nimbus – personal streaming front end
   Change the name here if you want your own brand:                    */
const BRAND = "Nimbus";
// Mac app marker: the app also adds this at document start, but the <html> element may not exist yet then.
if (window.NimbusApp && window.NimbusApp.native) document.documentElement.classList.add("in-mac-app");
const APP_VERSION = 12;   // must match APP_VERSION in server.py
const WORDMARK = BRAND.toUpperCase();   // text fallback for the name
/* Brand artwork lives in ONE place: swap these files (or paths) to change the logo everywhere —
   nav, profile screen, intro and the browser-tab icons. */
const BRAND_ASSETS = { wordmark: "/nimbus-wordmark.svg", icon: "/nimbus-icon.svg", favicon32: "/favicon-32.png", touchIcon: "/favicon-180.png" };
const wordmarkImg = () => `<img class="wordmark" src="${BRAND_ASSETS.wordmark}" alt="${BRAND}" draggable="false">`;
function applyBrand() {
  const a = BRAND_ASSETS;
  const set = (sel, href) => { const l = document.querySelector(sel); if (l && href && l.getAttribute("href") !== href) l.href = href; };
  set('link[rel="icon"][type="image/svg+xml"]', a.icon);
  set('link[rel="icon"][type="image/png"]', a.favicon32);
  set('link[rel="apple-touch-icon"]', a.touchIcon);
}
applyBrand();
const SHOW_INTRO = true;          // opening logo animation (once per browser session)
/* ===================================================================== */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const h = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const store = {
  get(k, d) { try { const v = localStorage.getItem("ember." + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("ember." + k, JSON.stringify(v)); } catch {} },
};

/* ---------------------------------------------------------------- icons */
const I = {
  play: '<svg class="fill" viewBox="0 0 24 24"><path d="M6 3.5v17a.5.5 0 0 0 .76.43l14-8.5a.5.5 0 0 0 0-.86l-14-8.5A.5.5 0 0 0 6 3.5z"/></svg>',
  pause: '<svg class="fill" viewBox="0 0 24 24"><rect x="5" y="3" width="5" height="18" rx="1"/><rect x="14" y="3" width="5" height="18" rx="1"/></svg>',
  plus: '<svg viewBox="0 0 24 24"><path d="M12 4v16M4 12h16"/></svg>',
  check: '<svg viewBox="0 0 24 24"><path d="M4 12.5 9.5 18 20 6"/></svg>',
  thumb: '<svg viewBox="0 0 24 24"><path d="M7 10v11H3V10h4zm0 0 4.5-7.5c1.5 0 2.5 1.2 2.2 2.7L13 10h6.3a2 2 0 0 1 2 2.4l-1.6 7a2 2 0 0 1-2 1.6H7"/></svg>',
  thumbOn: '<svg class="fill" viewBox="0 0 24 24"><path d="M2 10h5v12H2zM8.5 21.5V10l4-7.6c1.7 0 2.8 1.4 2.4 3L14 10h5.5a2.2 2.2 0 0 1 2.1 2.7l-1.7 7.1a2.2 2.2 0 0 1-2.1 1.7z"/></svg>',
  down: '<svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>',
  left: '<svg viewBox="0 0 24 24"><path d="m15 5-7 7 7 7"/></svg>',
  right: '<svg viewBox="0 0 24 24"><path d="m9 5 7 7-7 7"/></svg>',
  x: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg>',
  info: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9.5"/><path d="M12 11v6M12 7.5v.5"/></svg>',
  vol: '<svg viewBox="0 0 24 24"><path class="fill" fill="currentColor" stroke="none" d="M3 9h4l5-4v14l-5-4H3z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/></svg>',
  mute: '<svg viewBox="0 0 24 24"><path fill="currentColor" stroke="none" d="M3 9h4l5-4v14l-5-4H3z"/><path d="m16 9 6 6M22 9l-6 6"/></svg>',
  back: '<svg viewBox="0 0 24 24"><path d="M20 12H4M10 5l-7 7 7 7"/></svg>',
  fs: '<svg viewBox="0 0 24 24"><path d="M3 9V3h6M15 3h6v6M21 15v6h-6M9 21H3v-6"/></svg>',
  fsExit: '<svg viewBox="0 0 24 24"><path d="M9 3v6H3M21 9h-6V3M15 21v-6h6M3 15h6v6"/></svg>',
  rew: '<svg viewBox="0 0 24 24"><path d="M3.5 12a8.5 8.5 0 1 0 2.5-6M3 3v4.5h4.5"/></svg>',
  fwd: '<svg viewBox="0 0 24 24"><path d="M20.5 12A8.5 8.5 0 1 1 18 6M21 3v4.5h-4.5"/></svg>',
  next: '<svg viewBox="0 0 24 24"><path class="fill" fill="currentColor" stroke="none" d="M4 4.5v15l11-7.5z"/><path d="M19 4v16" stroke-width="3"/></svg>',
  eps: '<svg viewBox="0 0 24 24"><rect x="3" y="8" width="14" height="12" rx="1.5"/><path d="M7 4.5h13.5V16"/></svg>',
  subs: '<svg viewBox="0 0 24 24"><rect x="2.5" y="4.5" width="19" height="15" rx="2"/><path d="M6 12h3M11 12h7M6 15.5h8M16 15.5h2"/></svg>',
  speed: '<svg viewBox="0 0 24 24"><path d="M4.5 18a9 9 0 1 1 15 0"/><path d="m12 13 4.5-5"/></svg>',
  upload: '<svg viewBox="0 0 24 24"><path d="M12 16V4M6.5 9.5 12 4l5.5 5.5M4 20h16"/></svg>',
  edit: '<svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16z"/></svg>',
  shrink: '<svg viewBox="0 0 24 24"><path d="M4 9h5V4M20 9h-5V4M4 15h5v5M20 15h-5v5"/></svg>',
  artpick: '<svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 16l5-5 4 4 3-3 6 6"/><circle cx="15.5" cy="9.5" r="1.5"/></svg>',
  search: '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/></svg>',
};

// Netflix-style icon set (static/icons.js) replaces the built-in drawings where it has a match
if (window.NimbusIcons?.icon) {
  let HAVE = null; try { HAVE = new Set(window.NimbusIcons.list?.() || []); } catch {}
  // icons.js draws its "info" icon for names it doesn't know, so only swap icons it really has
  const N = (n, o) => { try { if (HAVE && HAVE.size && !HAVE.has(n)) return ""; return window.NimbusIcons.icon(n, o) || ""; } catch { return ""; } };
  const map = { play: "play", pause: "pause", plus: "plus", check: "check", thumb: "thumbsUp", down: "chevronDown", left: "chevronLeft", right: "chevronRight",
    x: "close", info: "info", vol: "unmute", mute: "mute", back: "back", fs: "fullscreen", fsExit: "exitFullscreen", rew: "back10", fwd: "forward10",
    next: "nextEpisode", eps: "episodes", subs: "subtitles", speed: "speed", upload: "download", edit: "edit", search: "search" };
  for (const [k, n] of Object.entries(map)) { const svg = N(n); if (svg) I[k] = svg; }
  const on = N("thumbsUp", { cls: "ni-filled" }); if (on) I.thumbOn = on;
  const up = N("download"); if (up) I.upload = up.replace("<svg", '<svg style="transform:rotate(180deg)"');
}

/* sound effects: removed (user preference). No-op stub so old call sites stay harmless. */
const SFX = new Proxy({ on: false, toggle: () => false }, { get: (o, k) => (k in o ? o[k] : () => {}) });
try { localStorage.removeItem("ember.sfx"); } catch {}

document.addEventListener("error", (e) => {
  const im = e.target;
  if (im.tagName === "IMG" && /\/api\/thumb/.test(im.src)) { im.style.visibility = "hidden"; im.closest(".card, .ep-thumb, .mc-img, .li-img")?.classList.add("thumb-failed"); }
}, true);

/* ---------------------------------------------------------------- state */
let LIB = [];
let BYID = new Map();
let OWNED = new Map();      // "movie:123" -> library title linked to that TMDB id
const CAT = new Map();      // catalog items seen so far, by id ("tmdb:movie:123")
const CAT_ROWS = {};        // cached catalog rows per page
let NO_KEY = false;
let CAT_ERROR = "";
const AVAIL = () => LIB.filter((t) => t.available);
const ownedKey = (t) => `${t.type}:${t.tmdbId}`;
/** a catalog item is replaced by your own copy when you have one (so your edits win) */
function resolve(item) {
  if (!item) return item;
  if (item.catalog) { CAT.set(item.id, item); return OWNED.get(ownedKey(item)) || item; }
  return item;
}
const getAny = (id) => resolve(BYID.get(id) || CAT.get(id));
const catId = (t) => (t.tmdbId ? `tmdb:${t.type}:${t.tmdbId}` : null);
let TMDB = false;
let lastHash = null;
let renderedHash = null;
const heroPick = {};
const autoThumbs = new Map();

/* per-profile state (progress, My List, likes, plays) lives on the server so it
   follows you between devices. Changes are batched and sent every ~1.5 s.      */
let PROFILES = [];
let PROFILE = null;
let STATE = { progress: {}, mylist: [], likes: {}, plays: {}, ratings: {} };
let CAN_MANAGE = false;
let CAN_ADMIN = false, CAN_DELETE = false;   // server settings (owner / co-owner) · bulk delete — from /api/library
const ON_HOST = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);   // the page is open on the computer running Nimbus
let SUBCFG = { os: false, subdl: false, langs: ["en"], auto: false, single: true };
/* boot's first calls, sent together before the sign-in check (see boot) */
const EARLY = {};
let DATA_GEN = 0;   // goes up when the library, the profile or its watch state changes (see PAGEKEEP)
const earlyGet = (u) => fetch(u, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
/* The last library answer is kept on this device (IndexedDB, per server + sign-in + profile) so a reload paints Home at
   once from it while the fresh copy loads; when the fresh one differs the page is redrawn in place. The server still
   decides what anyone may see or do: the kept copy only fills the screen for a moment. */
const LIBKEEP = (() => {
  let dbp = null;
  const db = () => dbp || (dbp = new Promise((res) => {
    try { const r = indexedDB.open("nimbus-cache", 1); r.onupgradeneeded = () => r.result.createObjectStore("kv"); r.onsuccess = () => res(r.result); r.onerror = () => res(null); }
    catch { res(null); }
  }));
  const key = () => {
    let tok = ""; try { tok = localStorage.getItem("nimbus.token") || ""; } catch {}
    let hsh = 0; for (let i = 0; i < tok.length; i++) hsh = (hsh * 31 + tok.charCodeAt(i)) | 0;
    return "lib:" + location.host + ":" + (tok ? hsh.toString(36) : "here") + ":" + (store.get("profile", "") || "");
  };
  const op = async (mode, fn) => { const d = await db(); if (!d) return null; return new Promise((res) => {
    try { const tx = d.transaction("kv", mode); const rq = fn(tx.objectStore("kv")); tx.oncomplete = () => res(rq.result ?? null); tx.onerror = tx.onabort = () => res(null); }
    catch { res(null); } }); };
  return {
    async get() { const k = key(); const v = await Promise.race([op("readonly", (st) => st.get(k)), new Promise((r) => setTimeout(() => r(null), 250))]);
      return v && v.v === APP_VERSION && Date.now() - v.at < 3 * 86400e3 && v.j && Array.isArray(v.j.titles) ? v : null; },
    put(j, sig) { const k = key(); const etag = (j && LIBTAG.get(j)) || ""; op("readwrite", (st) => st.put({ v: APP_VERSION, at: Date.now(), sig, j, etag }, k)); },
  };
})();
/* the server's ETag for a library answer (Rust core): sent back with the next fetch, an unchanged library comes back as a
   bodyless 304 and the kept copy is used — away from home that saves downloading the whole library again */
const LIBTAG = new WeakMap();
const libSig = (j) => { try { return JSON.stringify(j.titles).length + ":" + (j.titles || []).length + ":" + (j.canManage ? 1 : 0) + (j.canAdmin ? 1 : 0) + (j.canDelete ? 1 : 0); } catch { return ""; } };
async function loadSubsConfig() { try { SUBCFG = await (await fetch("/api/subs/config", { cache: "no-store" })).json(); } catch {} }
let pending = {};
let pendingTimer = null;
function queueState(patch) {
  if (!PROFILE) return;
  DATA_GEN++;
  if (patch.progress) pending.progress = { ...(pending.progress || {}), ...patch.progress };
  for (const k of ["mylist", "likes", "plays"]) if (k in patch) pending[k] = patch[k];
  if (patch.prefs) pending.prefs = { ...(pending.prefs || {}), ...patch.prefs };
  if (!pendingTimer) pendingTimer = setTimeout(flushState, 1500);   // throttle, not debounce: keeps saving while playing
}
function flushState(beacon) {
  clearTimeout(pendingTimer);
  pendingTimer = null;
  if (!PROFILE || !Object.keys(pending).length) return;
  const body = JSON.stringify(pending);
  const url = "/api/state?p=" + encodeURIComponent(PROFILE.id);
  if (beacon && navigator.sendBeacon) { pending = {}; navigator.sendBeacon(url, new Blob([body], { type: "application/json" })); return; }
  const sent = pending; pending = {};
  fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body, keepalive: body.length < 60000 })
    .then((r) => {
      if (r.ok) { if (stateFails >= 3) toast("Saved ✓"); stateFails = 0; return; }
      if (r.status === 400 || r.status === 413) { stateFails = 0; return; }   // the server refused this body: don't loop on it
      throw new Error("HTTP " + r.status);
    })
    .catch(() => requeueState(sent));
}
/* A save that didn't reach the server (Wi-Fi blip, server restarting) is put back and sent again, newer changes winning,
   with backoff: 3 s, 6 s, 12 s … up to 60 s. The screen already shows the change (optimistic); after a few misses a quiet
   notice says it'll keep trying, and "Saved ✓" once it lands. */
let stateFails = 0;
function requeueState(sent) {
  if (sent.progress) pending.progress = { ...sent.progress, ...(pending.progress || {}) };
  for (const k of ["mylist", "likes", "plays"]) if (k in sent && !(k in pending)) pending[k] = sent[k];
  if (sent.prefs) pending.prefs = { ...sent.prefs, ...(pending.prefs || {}) };
  stateFails++;
  if (stateFails === 3) toast("Can't reach the server — your changes are kept and will save when it's back");
  clearTimeout(pendingTimer);
  pendingTimer = setTimeout(flushState, Math.min(60000, 3000 * 2 ** (stateFails - 1)));
}
addEventListener("pagehide", () => { if (P.video) saveProgress(); flushState(true); });
document.addEventListener("visibilitychange", () => { if (document.hidden) { if (P.video) saveProgress(); flushState(true); } });

const progressAll = () => STATE.progress;
/* Versions of one film (the same title on linked devices) share ONE watch position: reads take the newest entry
   among the versions, writes go to every version's path. Entries stay keyed by file path, so sync, the Mac player
   and phones need no change. */
const VER_SIBS = new Map();        // video path -> every version's path of that film (only when there are 2+)
function rebuildVersions() {
  VER_SIBS.clear();
  for (const t of LIB) {
    const ps = (t.versions || []).map((v) => v.videoPath).filter(Boolean);
    if (ps.length > 1) ps.forEach((p) => VER_SIBS.set(p, ps));
  }
}
function newestProg(paths) { let best; for (const p of paths) { const e = STATE.progress[p]; if (e && (!best || (e.at || 0) > (best.at || 0))) best = e; } return best; }
const getProg = (path) => { const sib = VER_SIBS.get(path); return sib ? newestProg(sib) : STATE.progress[path]; };
function putProg(path, entry) {    // -> the patch to queue
  const patch = {};
  for (const p of VER_SIBS.get(path) || [path]) { STATE.progress[p] = entry; patch[p] = entry; }
  return patch;
}
function shareVersionProgress() {  // progress saved before two copies were known to be the same film: level it up once
  const patch = {}, seen = new Set();
  for (const sib of VER_SIBS.values()) {
    if (seen.has(sib[0])) continue;
    seen.add(sib[0]);
    const best = newestProg(sib);
    if (best) for (const p of sib) if (STATE.progress[p] !== best && JSON.stringify(STATE.progress[p]) !== JSON.stringify(best)) { STATE.progress[p] = best; patch[p] = best; }
  }
  if (Object.keys(patch).length) queueState({ progress: patch });
}
/* ---- "finished" rules (Netflix-like). Stopping during the credits counts as watched:
   - at/after the detected credits start (/api/markers, cached per file), else
   - films: within the last 8 min AND ≥ 92% in;  episodes: within the last 2.5 min AND ≥ 94% in
     (both conditions, so short episodes/clips don't complete early), or the very end.
   A finished entry is saved as { t: 0, done: true, completedAt } so the next play starts over and it
   leaves Continue Watching (episodes hand over to the next one). Tiny progress (< 2 min or < 3%) is
   treated as an accidental click and not shown. */
const MARK_CACHE = new Map();      // video path → markers json (credits start etc.)
const markFetching = new Set();
function cachedCreditsStart(path) { const c = MARK_CACHE.get(path)?.credits; const s = c && +c.start; return isFinite(s) && s > 0 ? s : null; }
function isEpisodePath(path, titleId) {
  const t = titleId && getAny(titleId);
  if (t) return t.type === "show";
  return LIB.some((x) => x.type === "show" && x.episodes?.some((e) => e.videoPath === path));
}
function reachedEnd(path, t, d, episode) {
  if (!d || !isFinite(d) || !isFinite(t)) return false;
  if (t >= d - 2) return true;
  const cs = cachedCreditsStart(path);
  if (cs && cs < d && cs > d * 0.5 && t >= cs) return true;
  return episode ? (t >= d - 150 && t / d >= 0.94) : (t >= d - 480 && t / d >= 0.92);
}
const tinyProg = (p) => !p || p.done || !p.d || p.t < 120 || p.t / p.d < 0.03
  // Continue Watching needs 2 minutes really watched (half of a short clip; skipping ahead doesn't count). It used to
  // need half the film, which kept almost everything off the row.
  || (typeof p.w === "number" && p.w < Math.min(120, 0.5 * p.d));
/* real watching time between two saves: the position may only move as fast as the clock (plus slack); a jump = a seek */
function watchedDelta(prev, t, now) {
  if (!prev || prev.done || !isFinite(prev.t) || !prev.at) return 0;
  const dt = t - prev.t, wall = (now - prev.at) / 1000;
  return dt > 0 && dt <= wall * 2.2 + 3 ? dt : 0;
}
const cwOff = (t) => !!(t && STATE.prefs?.["cwoff." + t.id]);
function setCwShown(t, on) {
  const k = "cwoff." + t.id;
  STATE.prefs = { ...(STATE.prefs || {}), [k]: on ? "" : "1" };
  queueState({ prefs: { [k]: on ? "" : "1" } });
}
function lazyCredits(path, titleId) {   // near the end with no markers cached: ask once, then re-check
  if (MARK_CACHE.has(path) || markFetching.has(path) || MARKERS_OK === false || !ONLINE) return;
  markFetching.add(path);
  fetch(`/api/markers?id=${encodeURIComponent(path)}`, { cache: "no-store" }).then((r) => r.ok ? r.json() : null).then((j) => {
    if (j && !j.error && !j.pending) MARK_CACHE.set(path, j);
    const p = STATE.progress[path];
    if (p && !p.done && reachedEnd(path, p.t, p.d, isEpisodePath(path, p.title))) markDone(path, p.d, p.title, p.at);
  }).catch(() => {}).finally(() => markFetching.delete(path));
}
function markDone(path, d, titleId, at) {
  const entry = { t: 0, d: d || 0, at: at || Date.now(), title: titleId, done: true, completedAt: Date.now() };
  queueState({ progress: putProg(path, entry) });
  return entry;
}
function setProg(path, t, d, titleId) {
  if (!d || !isFinite(d)) return;
  const prev = getProg(path);
  const now = Date.now();
  const w = Math.min(d, (prev && !prev.done && typeof prev.w === "number" ? prev.w : 0) + watchedDelta(prev, t, now));
  if (reachedEnd(path, t, d, isEpisodePath(path, titleId))) {
    if (prev && prev.done && now - (prev.completedAt || 0) < 60000) return;   // already counted (credits still rolling)
    if (w >= 0.5 * d || (prev && typeof prev.w !== "number")) { markDone(path, d, titleId); return; }
    // skipped to the end without watching half: not finished, not on Continue Watching
  }
  // rewatching a finished title keeps its watched mark until it's finished again
  const entry = { t, d, at: now, title: titleId, w };
  if (prev && (prev.watched || prev.done)) entry.watched = true;
  queueState({ progress: putProg(path, entry) });
  if (t / d >= 0.85) lazyCredits(path, titleId);
}
const isWatched = (path) => { const p = getProg(path); return !!(p && (p.done || p.watched)); };
function setWatched(paths, titleId, on) {
  const patch = {};
  for (const path of paths) {
    const prev = STATE.progress[path];
    const e = on ? { t: 0, d: prev?.d || 0, at: Date.now(), title: titleId, done: true, completedAt: Date.now() }
                 : { t: 0, d: prev?.d || 0, at: prev?.at || Date.now(), title: titleId, dismissed: true };
    STATE.progress[path] = e; patch[path] = e;
  }
  if (Object.keys(patch).length) queueState({ progress: patch });
}
function titlePaths(t) { return t.type === "show" ? (t.episodes || []).map((e) => e.videoPath).filter(Boolean) : (VER_SIBS.get(t.videoPath) || [t.videoPath]).filter(Boolean); }
function removeFromContinue(t) {   // hides it from the row without touching watched marks; new progress brings it back
  const patch = {};
  for (const path of titlePaths(t)) { const p = STATE.progress[path]; if (p && !p.dismissed) { const e = { ...p, dismissed: true }; STATE.progress[path] = e; patch[path] = e; } }
  if (Object.keys(patch).length) queueState({ progress: patch });
}
/* one-time tidy of progress saved before these rules existed (uses whatever markers are cached) */
function sweepFinished() {
  const patch = {};
  for (const [path, p] of Object.entries(STATE.progress || {})) {
    if (!p || p.done || !p.d) continue;
    if (reachedEnd(path, p.t, p.d, isEpisodePath(path, p.title))) {
      const e = { t: 0, d: p.d, at: p.at, title: p.title, done: true, completedAt: p.at || Date.now() };
      STATE.progress[path] = e; patch[path] = e;
    }
  }
  if (Object.keys(patch).length) queueState({ progress: patch });
}
const myList = () => STATE.mylist;
const listIds = () => [...STATE.mylist, ...Object.keys(STATE.likes).filter((k) => STATE.likes[k] && !STATE.mylist.includes(k))];
function myListTitles() {
  const seen = new Set();
  return listIds().map(getAny).filter((t) => t && !seen.has(t.id) && seen.add(t.id));
}
async function resolveIds(ids) {
  const missing = ids.filter((id) => id.startsWith("tmdb:") && !CAT.has(id));
  await Promise.all(missing.map(async (id) => {
    const [, type, tid] = id.split(":");
    const d = await catalogDetails(type, tid);
    if (d) CAT.set(id, d);
  }));
  return missing.length;
}
const inList = (t) => [t.id, catId(t)].some((i) => i && (STATE.mylist.includes(i) || (STATE.lists || []).some((l) => l.items.some((x) => x.key === i))));
function toggleList(t) {
  const ids = [t.id, catId(t)].filter(Boolean);
  const has = ids.some((i) => STATE.mylist.includes(i));
  STATE.mylist = has ? STATE.mylist.filter((x) => !ids.includes(x)) : [t.id, ...STATE.mylist];
  queueState({ mylist: STATE.mylist });
  window.NimbusLists?.syncDefault();   // lists.js: keep the "My List" list in step with the classic array
  toast(has ? "Removed from My List" : "Added to My List ✨");
  has ? SFX.remove() : SFX.add();
  return !has;
}
// "+" buttons: open the lists picker (lists.js) when available, else the classic My List toggle
function listBtn(t, btn, render) {
  if (window.NimbusLists && STATE.lists?.length) return window.NimbusLists.picker(t, btn, (on) => { render(on); refreshListRow(); });
  render(toggleList(t)); refreshListRow();
}
const likes = () => STATE.likes;
function toggleLike(id) {
  STATE.likes = { ...STATE.likes, [id]: !STATE.likes[id] };
  queueState({ likes: STATE.likes });
  STATE.likes[id] ? SFX.add() : SFX.remove();
  toast(STATE.likes[id] ? "Liked — it's in My List now 👍" : "Removed your like");
  return STATE.likes[id];
}
// Trailers always start muted (sound jump-scares people). Unmuting applies to the trailer that is playing;
// every new trailer starts muted again. Not persisted.
let TRAILER_MUTED = true;
const muted = () => TRAILER_MUTED;

async function loadLibrary() {
  const early = EARLY.lib; EARLY.lib = null;   // boot's early copy, used once
  const kept = EARLY.libKept ? await EARLY.libKept : null; EARLY.libKept = null;
  const fetchFresh = () => fetch("/api/library", { cache: "no-store", headers: kept && kept.etag ? { "If-None-Match": kept.etag } : {} })
    .then(async (r) => {
      if (r.status === 304 && kept) { LIBTAG.set(kept.j, kept.etag); return kept.j; }
      const j = await r.json(); const tag = r.headers.get("ETag");
      if (tag && j && typeof j === "object") LIBTAG.set(j, tag);
      return j;
    });
  const live = early ? early.then((pre) => (pre && Array.isArray(pre.titles) ? pre : fetchFresh())) : fetchFresh();
  if (kept) {   // paint from the kept copy if the server doesn't answer in a moment; swap in the fresh one when it lands
    const first = await Promise.race([live.catch(() => null), new Promise((res) => setTimeout(() => res("slow"), 120))]);
    if (first === "slow") {
      applyLibrary(kept.j);
      live.then((j) => {
        if (!j || !Array.isArray(j.titles)) return;
        const sig = libSig(j);
        LIBKEEP.put(j, sig);
        if (sig === kept.sig && JSON.stringify(j.titles) === JSON.stringify(kept.j.titles)) return;
        applyLibrary(j);
        redrawWhenIdle();
      }).catch(() => {});
      return;
    }
    if (first && Array.isArray(first.titles)) { LIBKEEP.put(first, libSig(first)); return applyLibrary(first); }
  }
  const j = await live;
  if (j && Array.isArray(j.titles)) LIBKEEP.put(j, libSig(j));
  applyLibrary(j || {});
}
/* redraw the page you're on with fresh data without losing your place: same scroll position (waiting for rows that
   are still filling in) and every row stays on the card it was showing */
const rowKey = (r) => r.dataset.row || (r.querySelector(".row-title")?.firstChild?.textContent || "").trim();
const pageRows = () => $$("#app section.row").filter((r) => !r.classList.contains("skeleton") && rowKey(r));
async function redrawInPlace() {
  const y = pageY();
  const rows = new Map();
  pageRows().forEach((r) => { if (typeof r._pos === "function") rows.set(rowKey(r), r._pos()); });
  // the row nearest the top of the screen stays exactly where it is on screen, even if something above it changed height
  const top = pageRows().find((r) => r.getBoundingClientRect().bottom > 80);
  const anchorKey = top ? rowKey(top) : null, anchorAt = top ? top.getBoundingClientRect().top : 0;   // its place on screen (same while pinned)
  renderedHash = null;
  await renderPage(location.hash || "#/");
  restoreScroll(y, anchorKey ? () => {
    const r = pageRows().find((x) => rowKey(x) === anchorKey);
    return r ? Math.max(0, r.getBoundingClientRect().top + pageY() - anchorAt) : null;   // page position that puts it back there
  } : null);
  if (rows.size) {   // rows that arrive a little later (catalogue rows) are put back too
    const done = new Set(), t0 = performance.now();
    const put = () => {
      pageRows().forEach((r) => { const k = rowKey(r), i = rows.get(k); if (i && !done.has(k) && typeof r._goto === "function") { done.add(k); r._goto(i); } });
      if (done.size < rows.size && performance.now() - t0 < 3000) setTimeout(put, 200);
    };
    put();
  }
}
/* redraw the current page with fresher data, keeping the scroll position; waits while a window or the player is open */
function redrawWhenIdle() {
  const busy = () => $("#player").classList.contains("open") || $("#modalWrap").classList.contains("open") || document.body.classList.contains("gated") || !PROFILE;
  const go = async () => { if (busy()) return setTimeout(go, 1500); await redrawInPlace(); };
  setTimeout(go, 50);
}
function applyLibrary(j) {
  DATA_GEN++;
  LIB = j.titles || [];
  rebuildVersions();
  if (PROFILE) { try { sweepFinished(); shareVersionProgress(); } catch {} }
  TMDB = !!j.tmdb;
  CAN_MANAGE = !!j.canManage && !window.NimbusAccount?.isMember();   // members only watch (account.js)
  CAN_ADMIN = CAN_MANAGE && (j.canAdmin === undefined ? true : !!j.canAdmin);   // older servers don't send it: same as manage
  CAN_DELETE = CAN_MANAGE && (j.canDelete === undefined ? true : !!j.canDelete);
  if (CAN_MANAGE && j.version !== APP_VERSION) showRestartBanner();
  if (typeof j.online === "boolean") setOnline(j.online);
  if (j.folders) FOLDERS = j.folders;
  if (j.reviewCount) setTimeout(() => reviewNudge(j.reviewCount), 1500);
  document.body.classList.toggle("can-manage", CAN_MANAGE);
  document.body.classList.toggle("can-admin", CAN_ADMIN);
  document.body.classList.toggle("can-delete", CAN_DELETE);
  BYID = new Map(LIB.map((t) => [t.id, t]));
  OWNED = new Map(LIB.filter((t) => t.tmdbId).map((t) => [ownedKey(t), t]));
  for (const k of Object.keys(CAT_ROWS)) CAT_ROWS[k].forEach((r) => (r.items = r.items.map((x) => (x.catalog ? x : CAT.get(catId(x)) || x))));
}

/* ---------------------------------------------------------------- helpers */
function fmtTime(s) {
  s = Math.max(0, Math.floor(s || 0));
  const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = s % 60;
  return hh ? `${hh}:${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}` : `${mm}:${String(ss).padStart(2, "0")}`;
}
const fmtMins = (m) => (m >= 60 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${m}m`);
function lengthLabel(t) {
  if (t.type === "show" && !t.episodes?.length && (t.seasonsCount || t.episodesCount)) {
    if (t.seasonsCount > 1) return `${t.seasonsCount} Seasons`;
    if (t.episodesCount) return `${t.episodesCount} Episode${t.episodesCount === 1 ? "" : "s"}`;
    return "1 Season";
  }
  if (t.type === "show") {
    const n = t.episodes?.length ? t.seasons.length : t.tmdbSeasons?.length || 0;
    if (!n) return t.catalog ? "Series" : "";
    if (t.episodes?.length && n === 1) return `${t.episodes.length} Episode${t.episodes.length === 1 ? "" : "s"}`;
    return n > 1 ? `${n} Seasons` : "1 Season";
  }
  return t.runtime ? fmtMins(t.runtime) : "";
}
const isNew = (t) => Date.now() / 1000 - (t.added || 0) < 14 * 86400;
function hue(str) { let x = 0; for (const c of str) x = (x * 31 + c.charCodeAt(0)) >>> 0; return x % 360; }
function fallbackArt(t, cls = "poster-fallback") {
  const hh = hue(t.title || "x");
  return `<div class="${cls}" style="background:linear-gradient(135deg,hsl(${hh},55%,32%),hsl(${(hh + 40) % 360},60%,12%))">${esc(t.title)}</div>`;
}
function firstEp(t) { return t.type === "show" && t.episodes ? t.episodes.find((e) => e.season > 0) || t.episodes[0] || null : null; }   // Specials (S00) aren't "episode 1"
const seasonName = (s) => (s === 0 ? "Specials" : "Season " + s);
const seasonOrder = (t) => [...t.seasons.filter((s) => s !== 0), ...t.seasons.filter((s) => s === 0)];   // Specials last, like Netflix/Plex
function landscapeImg(t) {
  if (t.backdrop) return t.backdrop;
  if (t.type === "show" && t.episodes) {
    const ep = t.episodes.find((e) => e.thumb);
    if (ep) return ep.thumb;
  }
  return (thumbKey(t) && autoThumbs.get(thumbKey(t))) || t.poster || null;
}
function thumbKey(t) { return t.type === "show" ? firstEp(t)?.videoPath : t.videoPath; }
function previewSource(t) {
  if (!t.available) return null;
  if (t.type === "movie") return t.native === false ? null : { url: t.video, path: t.videoPath };
  const r = resumeInfo(t);
  const ep = r?.ep || firstEp(t);
  return ep && ep.native !== false ? { url: ep.video, path: ep.videoPath } : null;
}
// a second copy of the same episode (or one a double episode already played) isn't "the next episode"
const covers = (a, b) => b.season === a.season && b.episode >= a.episode && b.episode <= (a.episodeEnd || a.episode);
function resumeInfo(t) {
  if (!t.available) return null;
  if (t.type === "movie") {
    const p = getProg(t.videoPath);
    if (!p) return null;
    if (p.done) return { finished: true, at: p.at, dismissed: p.dismissed };
    if (p.d && p.t / p.d > 0.02) return { ep: null, t: p.t, d: p.d, pct: p.t / p.d, at: p.at, tiny: tinyProg(p), dismissed: p.dismissed };
    return { finished: false, at: p.at, tiny: true, dismissed: p.dismissed };
  }
  let latest = null;
  for (const ep of t.episodes) {
    const p = getProg(ep.videoPath);
    if (p && (!latest || p.at > latest.p.at)) latest = { ep, p };
  }
  if (!latest) return null;
  const { ep, p } = latest;
  if (p.done) {
    // next episode that isn't already watched
    const i = t.episodes.indexOf(ep);
    const nxt = t.episodes.slice(i + 1).find((e) => !covers(ep, e) && !isWatched(e.videoPath));
    return nxt ? { ep: nxt, t: 0, d: 0, pct: 0, at: p.at, nextUp: true, dismissed: p.dismissed } : { finished: true, at: p.at, dismissed: p.dismissed };
  }
  return { ep, t: p.t, d: p.d, pct: p.d ? p.t / p.d : 0, at: p.at, tiny: tinyProg(p), dismissed: p.dismissed };
}

function toast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove("show"), 2000);
}

/* ---------------------------------------------------------------- auto thumbnails
   Titles with no artwork get a frame grabbed from the video itself, which is
   then saved next to the file so it only happens once.                     */
const thumbQueue = [];
const thumbRequested = new Set();
let thumbBusy = false;
function needThumb(el, t, ep) {
  if (!ep && !t.available) return;
  const path = ep ? ep.videoPath : thumbKey(t);
  const url = ep ? ep.video : (t.type === "show" ? firstEp(t)?.video : t.video);
  if (!path || !url) return;
  el.dataset.need = path;
  if (autoThumbs.has(path)) return applyThumb(path, autoThumbs.get(path));
  if (thumbRequested.has(path)) return;
  thumbRequested.add(path);
  thumbQueue.push({ path, url });
  pumpThumbs();
}
async function pumpThumbs() {
  if (thumbBusy) return;
  thumbBusy = true;
  while (thumbQueue.length) {
    const job = thumbQueue.shift();
    try {
      const blob = await grabFrame(job.url);
      const local = URL.createObjectURL(blob);
      autoThumbs.set(job.path, local);
      applyThumb(job.path, local);
      artNotify("f:" + job.path);
      fetch("/api/autothumb?video=" + encodeURIComponent(job.path), { method: "POST", body: blob })
        .then((r) => r.json()).then((j) => {
          if (!j.url) return;
          for (const t of LIB) {
            if (t.type === "movie" && t.videoPath === job.path && !t.backdrop) t.backdrop = j.url;
            if (t.type === "show") t.episodes.forEach((e) => { if (e.videoPath === job.path && !e.thumb) e.thumb = j.url; });
          }
        }).catch(() => {});
    } catch { /* unplayable in this browser – keep the gradient art */ }
  }
  thumbBusy = false;
}
function applyThumb(path, url) {
  $$(`[data-need="${CSS.escape(path)}"]`).forEach((el) => {
    const img = document.createElement("img");
    img.src = url; img.alt = "";
    const fb = el.querySelector(".poster-fallback, .ep-fallback");
    if (fb) fb.replaceWith(img); else el.prepend(img);
    el.classList.add("has-img");
    delete el.dataset.need;
  });
}
function grabFrame(url) {
  return new Promise((resolve, reject) => {
    const v = document.createElement("video");
    v.muted = true; v.preload = "auto"; v.playsInline = true;
    let finished = false;
    const end = (fn, arg) => { if (finished) return; finished = true; clearTimeout(to); v.removeAttribute("src"); v.load(); fn(arg); };
    const to = setTimeout(() => end(reject), 20000);
    v.onloadedmetadata = () => { v.currentTime = Math.min((v.duration || 60) * 0.18, 480); };
    v.onseeked = () => {
      if (!v.videoWidth) return end(reject);
      const c = document.createElement("canvas");
      c.width = 640; c.height = Math.round(640 * v.videoHeight / v.videoWidth);
      c.getContext("2d").drawImage(v, 0, 0, c.width, c.height);
      c.toBlob((b) => (b ? end(resolve, b) : end(reject)), "image/jpeg", 0.82);
    };
    v.onerror = () => end(reject);
    v.src = url;
  });
}

/* ---------------------------------------------------------------- intro */
let introZoomed = () => {};
const INTRO_ZOOM = new Promise((res) => { introZoomed = res; });
async function intro() {
  const box = $("#intro");
  $("#navLogo").innerHTML = wordmarkImg();
  document.title = BRAND;
  let seen = false;
  try { seen = sessionStorage.getItem("ember.intro"); sessionStorage.setItem("ember.intro", "1"); } catch {}
  if (!SHOW_INTRO || seen) { box.remove(); introZoomed(); return; }   // boot.js's splash stays up until boot has drawn the page
  const logo = $("#introLogo");
  logo.innerHTML = wordmarkImg();
  window.NimbusSplash?.lift(true);   // the opening animation is branded itself: no splash on top of it
  let skipped = false;
  box.onclick = () => { skipped = true; };
  await sleep(1300);
  introZoomed();   // boot starts drawing the page underneath now (the zoom itself runs on the compositor)
  if (!skipped) { logo.classList.add("zoom"); await sleep(850); }
  box.classList.add("done");
  setTimeout(() => box.remove(), 700);
}

/* ---------------------------------------------------------------- previews (hero / hover / modal) */
const activeVideos = new Set();
function stopPreviews(except) {
  for (const v of activeVideos) if (v !== except) { v.pause(); v.classList.remove("on"); }
}
function startPreview(video, src, { from, onEnd, maxSecs = 60 } = {}) {
  if (!src) return;
  stopPreviews(video);
  activeVideos.add(video);
  video.muted = muted();
  video.playsInline = true;
  video.preload = "auto";
  const go = () => {
    const d = video.duration || 0;
    video.currentTime = from != null ? from : d > 120 ? d * 0.22 : 0;
    video.play().then(() => video.classList.add("on")).catch(() => {});
  };
  video.onloadedmetadata = go;
  video.onerror = () => video.classList.remove("on");
  let started = null;
  video.ontimeupdate = () => {
    if (started == null) started = video.currentTime;
    if (video.currentTime - started > maxSecs) { video.pause(); video.classList.remove("on"); onEnd && onEnd(); }
  };
  video.onended = () => { video.classList.remove("on"); onEnd && onEnd(); };
  if (video.getAttribute("src") !== src.url) video.src = src.url; else go();
}
function killVideo(v) {
  if (!v) return;
  v.pause(); activeVideos.delete(v);
  v.removeAttribute("src"); v.load();
}
function setMuteIcons() {
  $$(".mute-toggle").forEach((b) => (b.innerHTML = muted() ? I.mute : I.vol));
  for (const v of activeVideos) v.muted = muted();
  for (const c of TRAILER_CTLS) { try { c.nt?.mute(muted()); } catch {} }
}
// Safari blocked trailer sound (the YouTube frame was never clicked): fall back to muted, quietly.
let soundToastShown = false;
addEventListener("nimbus-sound-blocked", () => {
  TRAILER_MUTED = true;
  $$(".mute-toggle").forEach((b) => (b.innerHTML = I.mute));
  for (const v of activeVideos) v.muted = true;
  if (!soundToastShown) { soundToastShown = true; toast("Safari blocked trailer sound — press 🔈 on a trailer to turn it on"); }
});
document.addEventListener("click", (e) => {
  const b = e.target.closest?.(".mute-toggle");
  if (!b) return;
  e.stopPropagation();
  TRAILER_MUTED = !TRAILER_MUTED;
  setMuteIcons();
});

/* ---------------------------------------------------------------- online / offline
   The server keeps a cached "is the internet there?" flag (/api/status, also on /api/library). Offline,
   the app is a plain local player: no catalogue rows, franchise or online search, no trailers. */
let ONLINE = true;
function setOnline(on) {
  const was = ONLINE;
  ONLINE = !!on;
  document.body.classList.toggle("offline", !ONLINE);
  if (!ONLINE) killTrailers();
  if (was !== ONLINE && typeof ART_SUBS !== "undefined") for (const k of ART_SUBS.keys()) artNotify(k);   // placeholders waiting for art fall back now
}
async function checkStatus() {
  try {
    const r = await fetch("/api/status", { cache: "no-store" });
    const json = (r.headers.get("content-type") || "").includes("json");
    if (!r.ok || !json) { if (r.status === 404 || !json) showRestartBanner(); return; }   // server.py older than these pages
    const j = await r.json();
    if (typeof j.online === "boolean") setOnline(j.online);
    if (typeof j.imgProxy === "boolean") IMG_PROXY = j.imgProxy;
    if (j.version != null && j.version !== APP_VERSION) showRestartBanner();
  } catch {}
}
setInterval(checkStatus, 60000);
setTimeout(checkStatus, 1500);
addEventListener("online", checkStatus);
addEventListener("offline", () => setOnline(false));
// any picture that fails (offline, moved, deleted) quietly falls back to the title / gradient art
document.addEventListener("error", (e) => {
  const im = e.target;
  if (!(im instanceof HTMLImageElement) || im.dataset.broken || im.classList.contains("art-img") || im.classList.contains("logo-img")) return;
  im.dataset.broken = "1";
  im.classList.add("img-broken");
  im.closest(".card, .hero-frame, .md-hero, .pv-media, .ep-thumb, .mc-img, .hero-title, .md-hero-info h2, .pv-logo, .rv-art")?.classList.add("art-broken");
}, true);

/* ---------------------------------------------------------------- title art (logos + text-free backdrops)
   Fetched lazily, in batches, for cards that come into view: GET /api/art?ids=movie:1,show:2 */
const ART = new Map();          // "movie:603" -> {logo, thumb, backdrop, backdropLarge, backdropText, poster} | NO_ART
const NO_ART = Object.freeze({ none: true });
const ART_Q = new Set(), ART_TRIES = new Map(), ART_SUBS = new Map(), BAD_IMG = new Set();
let artTimer = null, artApi = null;
const artKey = (t) => (t && t.tmdbId ? `${t.type === "show" ? "show" : "movie"}:${t.tmdbId}` : null);
const isTmdbImg = (u) => /\/t\/p\/(w\d+|original)\//.test(u || "");
const isFanart = (u) => /fanart\.tv|\/fanart\//.test(u || "");
const small = (u) => (u || "").replace(/\/w(1280|original)\//, "/w780/");
const big = (u) => (u || "").replace(/\/w(300|500|780)\//, "/w1280/");
function normArt(a0) {
  const bk = a0.backdrop || a0.clean || a0.backdropClean || null;
  return { logo: a0.logo || a0.logoHd || null, thumb: a0.thumb || null, poster: a0.poster || null, backdrop: small(bk) || null,
    backdropLarge: a0.backdropLarge || a0.cleanLarge || a0.backdropCleanLarge || bk || null, backdropText: a0.backdropText || null,
    // the server's own pick (API_NOTES "card fields"), when it sends one
    cardImage: a0.cardImage, cardImageHd: a0.cardImageHd, cardImageKind: a0.cardImageKind, cardLogo: a0.cardLogo, cardNeedsTitle: a0.cardNeedsTitle,
    cardTier: a0.cardTier, cardPinned: a0.cardPinned,
    heroImage: a0.heroImage, heroImageHd: a0.heroImageHd, heroKind: a0.heroKind, heroLogo: a0.heroLogo };
}
const hasArt = (a) => a && (a.logo || a.logoHd || a.backdrop || a.backdropText || a.thumb || a.backdropClean || a.cardImage || a.heroImage);
/* Card pictures never get downgraded: the server sends one persisted choice per title (cardTier, cardPinned).
   When new art arrives for a title that already has a card picture, the card fields only change if the new tier is
   at least as good (or the host pinned a picture), so library, catalogue, hover and modal all keep the same image. */
const CARD_KEYS = ["cardImage", "cardImageHd", "cardImageKind", "cardLogo", "cardNeedsTitle", "cardTier", "cardPinned"];
const cardRank = (a) => (a && a.cardImage ? (a.cardPinned ? 1000 : 0) + (+a.cardTier || 1) : 0);
function artSet(k, next) {
  const cur = ART.get(k);
  if (cur && cur !== NO_ART && next && next !== NO_ART && cur.cardImage && !next.cardPinned && cardRank(cur) > cardRank(next)) {
    for (const f of CARD_KEYS) next[f] = cur[f];
  }
  if (next === NO_ART && cur && cur !== NO_ART) return;   // a failed refresh never wipes art we already have
  ART.set(k, next);
}
/** the art we already know for a title (cache, or what the library/catalogue item carries) */
function artOf(t) {
  const k = artKey(t);
  if (!k) return null;
  const cur = ART.get(k);
  if ((!cur || cur === NO_ART) && hasArt(t.art)) ART.set(k, normArt({ ...t.art, ...pickCard(t) }));
  else if (cur && cur !== NO_ART && t.cardImage && cardRank(t) > cardRank(cur)) Object.assign(cur, pickCard(t));
  const a = ART.get(k);
  return a && a !== NO_ART ? a : null;
}
function pickCard(t) { const o = {}; for (const f of CARD_KEYS) if (t[f] !== undefined) o[f] = t[f]; return o; }
/** true while /api/art may still answer for this title (show a quiet placeholder instead of guessing) */
const artPending = (t) => { const k = artKey(t); return !!k && ONLINE && !ART.has(k) && !hasArt(t.art) && t.artCached !== true; };
const ART_SINCE = new Map();
function requestArt(t) {
  const k = artKey(t);
  if (!k || ART.has(k) || !ONLINE) return;
  if (hasArt(t.art)) { ART.set(k, normArt({ ...t.art, ...pickCard(t) })); return artNotify(k); }
  ART_Q.add(k);
  if (!artTimer) artTimer = setTimeout(flushArt, 40);
}
async function flushArt() {
  artTimer = null;
  const keys = [...ART_Q].slice(0, 40);
  keys.forEach((k) => ART_Q.delete(k));
  if (!keys.length) return;
  let map = null, offline = false, still = new Set();
  for (const url of artApi ? [artApi] : ["/api/art?ids=", "/api/catalog/art?ids="]) {
    try {
      const r = await fetch(url + keys.join(",") + (url.startsWith("/api/art?") ? "&early=1" : ""));
      if (!r.ok || !(r.headers.get("content-type") || "").includes("json")) continue;
      const j = await r.json();
      if (j.offline || j.error === "offline") { offline = true; setOnline(false); break; }
      if (j.error) break;
      map = j.art && typeof j.art === "object" && !Array.isArray(j.art) ? j.art : j;
      still = new Set(Array.isArray(j.pending) ? j.pending : []);
      artApi = url;
      break;
    } catch {}
  }
  for (const k of keys) {
    const a0 = map && (map[k] || map[k.replace(/^show:/, "tv:")]);
    if (a0) { artSet(k, normArt(a0)); artNotify(k); continue; }
    // still being looked up (the server sent the finished cards back without waiting for this one): ask again shortly;
    // that doesn't count as a failed try until it has been ~20 s
    if (still.has(k) || still.has(k.replace(/^show:/, "tv:"))) {
      const t0 = ART_SINCE.get(k) || (ART_SINCE.set(k, Date.now()), Date.now());
      if (Date.now() - t0 < 20000) { setTimeout(() => { if (!ART.has(k)) { ART_Q.add(k); if (!artTimer) artTimer = setTimeout(flushArt, 40); } }, 500); continue; }
    }
    // not ready yet (the server answers after ~6 s with whatever it has): ask again a few times, then give up
    const n = (ART_TRIES.get(k) || 0) + 1;
    ART_TRIES.set(k, n);
    if (!offline && map && n < 4) setTimeout(() => { if (!ART.has(k)) { ART_Q.add(k); if (!artTimer) artTimer = setTimeout(flushArt, 40); } }, [0, 1200, 3500, 8000][n]);
    else { artSet(k, NO_ART); artNotify(k); }
  }
  if (ART_Q.size && !artTimer) artTimer = setTimeout(flushArt, 30);
}
/** repaint everything on screen that shows this title (cards, hover card, hero, modal) */
function artNotify(k) {
  const set = ART_SUBS.get(k);
  if (!set) return;
  for (const host of [...set]) {
    if (!host.isConnected) { set.delete(host); continue; }
    try { host._paint && host._paint(); } catch (e) { console.warn(e); }
  }
}
function artSubscribe(host, keys) {
  (host._artKeys || []).forEach((k) => ART_SUBS.get(k)?.delete(host));
  host._artKeys = keys.filter(Boolean);
  host._artKeys.forEach((k) => { if (!ART_SUBS.has(k)) ART_SUBS.set(k, new Set()); ART_SUBS.get(k).add(host); });
}
setInterval(() => { for (const [k, set] of ART_SUBS) { for (const h of set) if (!h.isConnected) set.delete(h); if (!set.size) ART_SUBS.delete(k); } }, 20000);

/** text-free pictures from the file itself (episode stills, grabbed frames) */
function localStill(t) {
  if (t.type === "show" && t.episodes) { const ep = t.episodes.find((e) => e.thumb && !BAD_IMG.has(e.thumb)); if (ep) return ep.thumb; }
  const k = thumbKey(t);
  return (k && autoThumbs.get(k)) || null;
}
/** a picture the user uploaded for this title (we can't know whether it has a title in it, so it's used as-is) */
const customArt = (t) => (t.backdrop && !isTmdbImg(t.backdrop) && !isFanart(t.backdrop) && !/^blob:/.test(t.backdrop) && !BAD_IMG.has(t.backdrop) ? t.backdrop : null);
const ok = (u) => (u && !BAD_IMG.has(u) ? u : null);
/* Pictures go through the server's local image cache (/img) when it offers one (this computer, LAN, your tailnet):
   a picture seen once then shows instantly, even on bad Wi-Fi. Public Funnel visitors load from TMDB's CDN directly. */
let IMG_PROXY = !/\.ts\.net$/i.test(location.hostname), IMG_PROXY_OK = false;
/* Browsers allow only ~6 parallel connections per host, and the page's own API calls (some wait several seconds for
   artwork) share them. On this computer the pictures are fetched via the other loopback name (localhost <-> 127.0.0.1),
   which the browser treats as a separate host with its own 6 connections. */
const IMG_ORIGIN = location.hostname === "localhost" ? `${location.protocol}//127.0.0.1${location.port ? ":" + location.port : ""}`
  : location.hostname === "127.0.0.1" ? `${location.protocol}//localhost${location.port ? ":" + location.port : ""}` : "";
const px = (u) => (IMG_PROXY && u && /^https?:\/\//i.test(u) && (isTmdbImg(u) || isFanart(u)) ? IMG_ORIGIN + "/img?u=" + encodeURIComponent(u) : u);
const lowRes = (u) => (isTmdbImg(u) ? u.replace(/\/(w\d+|original)\//, "/w300/") : null);
const inView = (el, pad = 0) => {
  if (!el || !el.isConnected) return false;
  const r = el.getBoundingClientRect();
  if (!r.width && !r.height) return false;
  return r.bottom > -pad && r.top < innerHeight + pad && r.right > -pad && r.left < innerWidth + pad;
};
/* Image loading queue. On a slow link, bandwidth is the bottleneck, so: pictures on screen always go first (up to 8
   in parallel); prefetches for cards just off screen get at most 2 and only while nothing visible is waiting; and a
   queued prefetch whose card has been scrolled far away is dropped (the card re-arms and loads when it comes back),
   so a fast scroll past 10 rows doesn't queue 100 pictures in front of the ones you stop on. (On-screen lane: 12 queued into the browser, which runs ~6 per host.) */
const IMGQ = { hi: 0, lo: 0, q: [], active: new Set(), so: 0, th: 0, paused: false };
/* Pictures served by this server (/api/thumb, /img proxy, /media art) share the browser's ~6 connections per server with
   the app's own calls. Keep at most 4 of them in flight (2 for /api/thumb, which the server makes 2 at a time), so a
   slow picture never makes Play, the title window or a row wait for a free connection. */
const IMG_SO_MAX = 4, IMG_TH_MAX = 2;
const imgSameOrigin = (u) => typeof u === "string" && (u.startsWith("/") || u.startsWith(location.origin));
const imgIsThumb = (u) => /\/api\/(?:ep)?thumb\b/.test(u || "");
function pauseImgs(on) {   // the player is open: row pictures wait (and in-flight ones let go) so the video gets the connections
  IMGQ.paused = !!on;
  if (on) { for (const j of [...IMGQ.active]) if (j.host && j.host._lazy && !j.im.complete && imgSameOrigin(j.src)) j.cancel(); }
  else pumpImg();
}
function viewDist(el) {   // 0 = on screen, otherwise distance in screens (vertical, or sideways within a row)
  if (!el || !el.isConnected) return 99;
  const r = el.getBoundingClientRect();
  if (!r.width && !r.height) return 99;
  const dy = r.top > innerHeight ? (r.top - innerHeight) / innerHeight : r.bottom < 0 ? -r.bottom / innerHeight : 0;
  const dx = r.left > innerWidth ? (r.left - innerWidth) / innerWidth : r.right < 0 ? -r.right / innerWidth : 0;
  return dy + dx;
}
function queueImg(im, src, { srcset, sizes, host, prio } = {}) {
  IMGQ.q.push({ im, src, srcset, sizes, host, d: prio === 0 ? 0 : viewDist(host || im) });
  pumpImg();
}
function reprioImg() {
  for (const j of IMGQ.q) j.d = viewDist(j.host || j.im);
  // a picture still downloading for a card you've scrolled well past is cancelled, freeing bandwidth for what's on screen
  for (const j of [...IMGQ.active]) {
    if (j.im.complete || !j.host || !j.host._lazy || viewDist(j.host) <= 2) continue;
    j.cancel();
  }
}
function pumpImg() {
  for (;;) {
    if (!IMGQ.q.length || IMGQ.paused) return;
    let bi = -1;
    for (let i = 0; i < IMGQ.q.length; i++) {   // nearest picture that fits the per-server limits
      const c = IMGQ.q[i];
      if (imgSameOrigin(c.src) && (IMGQ.so >= IMG_SO_MAX || (imgIsThumb(c.src) && IMGQ.th >= IMG_TH_MAX))) continue;
      if (bi < 0 || c.d < IMGQ.q[bi].d) bi = i;
    }
    if (bi < 0) return;
    const j0 = IMGQ.q[bi];
    if (j0.d === 0) { if (IMGQ.hi >= 12) return; }
    else if (IMGQ.lo >= 3 || IMGQ.hi >= 6) return;
    IMGQ.q.splice(bi, 1);
    const j = j0;
    if (j.host && (!j.host.isConnected)) continue;
    if (j.d > 3 && j.host && j.host._lazy) {   // scrolled far away while waiting: drop, re-arm for later
      j.host._near = false; j.host._imgObs = false; j.host._sig = null; j.host._paint();
      continue;
    }
    const lane = j.d === 0 ? "hi" : "lo";
    const so = imgSameOrigin(j.src), th = so && imgIsThumb(j.src);
    IMGQ[lane]++; if (so) IMGQ.so++; if (th) IMGQ.th++;
    IMGQ.active.add(j);
    let done = false;
    const fin = () => { if (done) return; done = true; IMGQ[lane]--; if (so) IMGQ.so--; if (th) IMGQ.th--; IMGQ.active.delete(j); pumpImg(); };
    j.cancel = () => {
      j.im.onload = j.im.onerror = null;
      j.im.removeAttribute("srcset"); j.im.src = "data:,";
      const h = j.host; h._near = false; h._imgObs = false; h._sig = null;
      fin(); h._paint();
    };
    j.im.addEventListener("load", fin, { once: true });
    j.im.addEventListener("error", fin, { once: true });
    setTimeout(fin, 12000);
    try { j.im.fetchPriority = lane === "hi" ? "high" : "low"; } catch {}
    if (j.srcset) { j.im.srcset = j.srcset; j.im.sizes = j.sizes; }
    j.im.src = j.src;
  }
}
/* When the browser is idle (and nothing visible is still loading), warm the first cards of the rows just above and
   below the screen, nearest first, so scrolling a little finds pictures already there. */
let idleT = null;
function idlePrefetch() {
  if (idleT) return;
  const ric = window.requestIdleCallback || ((f) => setTimeout(() => f({ timeRemaining: () => 10 }), 120));
  idleT = ric(() => {
    idleT = null;
    if (document.hidden) return;
    if (IMGQ.hi || IMGQ.q.some((j) => j.d === 0)) { setTimeout(idlePrefetch, 500); return; }
    const vh = innerHeight, rows = new Map();
    for (const h of document.querySelectorAll(".art-pending")) {
      const par = h.parentElement;
      if (!par) continue;
      let i = rows.get(par);
      if (!i) { const r = par.getBoundingClientRect(); i = { d: r.top > vh ? r.top - vh : r.bottom < 0 ? -r.bottom : 0, list: [] }; rows.set(par, i); }
      i.list.push(h);
    }
    const order = [...rows.entries()].filter(([, i]) => i.d < vh * 1.5).sort((a, b) => a[1].d - b[1].d);
    let n = 0;
    for (const [par, info] of order) {
      for (const h of info.list) {
        if (n >= 8) break;
        if (Array.prototype.indexOf.call(par.children, h) < 8) { nearLoad(h); n++; }
      }
      if (n >= 8) break;
    }
    if (n) setTimeout(idlePrefetch, 600);
  }, { timeout: 2000 });
}
addEventListener("scroll", () => {
  clearTimeout(idlePrefetch._s);
  idlePrefetch._s = setTimeout(() => { reprioImg(); pumpImg(); idlePrefetch(); }, 120);
}, { passive: true });
/** what to draw for a title.
    mode: "pending" (art on its way – neutral placeholder), "baked" (the picture already has the title in it: no overlay),
          "logo" (text-free picture + title logo), "text" (text-free picture or our gradient + white title text) */
function artPlan(t, { large = false, card = false } = {}) {
  const a = artOf(t);
  const logo = ok(a?.logo) || ok(t.logo) || ok(t.tmdbLogo);
  const custom = customArt(t);
  if (custom) return { mode: logo ? "logo" : "text", img: custom, logo };
  if (!a && artPending(t)) return { mode: "pending" };
  // 1) the server's recommendation (it knows which pictures have the title painted in)
  const srv = a && (a.cardImage !== undefined || a.heroImage !== undefined) ? a : t.cardImageKind !== undefined || t.cardImage !== undefined ? t : null;
  if (srv) {
    if (large && ok(srv.heroImage)) {
      const lg = ok(srv.heroLogo) || (srv.heroKind !== "text" ? logo : null);
      return { mode: srv.heroKind === "text" ? "baked" : lg ? "logo" : "text", img: srv.heroImage, logo: lg };
    }
    const cu = srv.cardImage && isTmdbImg(srv.cardImage) ? small(srv.cardImage) : srv.cardImage;
    if (ok(cu) && (card || !large)) {
      const kind = srv.cardImageKind;
      const lg = kind === "text" ? null : ok(srv.cardLogo) || (srv.cardNeedsTitle ? null : logo);
      const mode = kind === "text" ? "baked" : lg ? "logo" : srv.cardNeedsTitle === false && kind !== "frame" && kind !== "unknown" ? "baked" : "text";
      return { mode, img: cu, hd: srv.cardImageHd || null, logo: lg, thumb: kind === "text" && isFanart(srv.cardImage) };
    }
  }
  // 2) our own pick from the raw fields
  const clean = ok(a ? (large ? a.backdropLarge || big(a.backdrop) : a.backdrop) : null) || ok(large ? big(t.backdropClean) : small(t.backdropClean));
  if (card && ok(a?.thumb)) return { mode: "baked", img: a.thumb, thumb: true };
  if (logo && clean) return { mode: "logo", img: clean, logo };
  if (ok(a?.backdropText)) return { mode: "baked", img: large ? a.backdropText : small(a.backdropText) };
  if (clean) return { mode: "text", img: clean };
  if (large && ok(a?.thumb)) return { mode: "baked", img: a.thumb, thumb: true };
  // the server's pick failed to load (or none): any backdrop beats an empty card
  const anyBd = ok(large ? big(t.backdrop) : small(t.backdrop));
  if (anyBd) return { mode: logo ? "logo" : "text", img: anyBd, logo };
  const still = ok(localStill(t));
  if (still) return { mode: logo ? "logo" : "text", img: still, logo };
  return { mode: logo ? "logo" : "text", img: null, logo };
}
function wantFrame(t) {
  if (!t.available || localStill(t)) return;
  const path = thumbKey(t), url = t.type === "show" ? firstEp(t)?.video : t.video;
  if (!path || !url || thumbRequested.has(path) || (t.type === "show" ? firstEp(t)?.native === false : t.native === false)) return;
  thumbRequested.add(path);
  thumbQueue.push({ path, url });
  pumpThumbs();
}
const okLandscape = (im) => { const r = im.naturalWidth / Math.max(1, im.naturalHeight); return r >= 1.3 && r <= 2.4; };
/** paints a title's art into host: media = where the picture goes, title = where the logo / text goes.
    Repaints itself whenever better art arrives. Pictures fade in once loaded; nothing flashes. */
/* Card pictures load only when the card is near the screen (Home has ~370 cards; only ~6 per row are visible).
   A card coming into view also loads the next few in its row, so sideways scrolling doesn't pop in. */
const imgIO = "IntersectionObserver" in window
  ? new IntersectionObserver((ents) => ents.forEach((e) => {
      if (!e.isIntersecting) return;
      let s = e.target;
      for (let i = 0; i < 12 && s; i++, s = s.nextElementSibling) nearLoad(s);
    }), { rootMargin: "175% 0px" })
  : null;
function nearLoad(h) {
  if (!h || h._near) return;
  h._near = true;
  imgIO && imgIO.unobserve(h);
  if (h._paint) { h._sig = null; h._paint(); }
}
function paintArt(t, { host, media, title, large = false, card = false, onImg, lazy = false }) {
  host._lazy = lazy && !!imgIO;
  host._paint = () => {
    if (lazy && imgIO && !host._near) {   // not near the screen yet: keep the quiet placeholder, load later
      if (!host._imgObs) { host._imgObs = true; imgIO.observe(host); }
      host.classList.add("art-pending");
      return;
    }
    const p = artPlan(t, { large, card });
    const sig = `${p.mode}|${p.img || ""}|${p.logo || ""}`;
    if (host._sig === sig) return;
    host._sig = sig;
    host.classList.remove("art-pending", "art-baked", "art-logo", "art-text");
    host.classList.add("art-" + p.mode);
    // picture
    const cur = media.querySelector(":scope > img.art-img:not(.out)");
    if (!p.img) {
      if (cur) { cur.classList.add("out"); setTimeout(() => cur.remove(), 400); }
      host.classList.remove("has-img");
    } else if (!cur || cur.getAttribute("src") !== px(p.img)) {
      const im = new Image();
      im.className = "art-img"; im.alt = ""; im.draggable = false; im.decoding = "async";
      let lqT = null;
      im.onload = () => {
        clearTimeout(lqT);
        if (/\/img\?u=/.test(im.currentSrc || im.src)) IMG_PROXY_OK = true;
        if (host._sig !== sig) return;
        if ((card || p.thumb) && !okLandscape(im)) { BAD_IMG.add(p.img); host._sig = null; return host._paint(); }
        // hero / modal / hover pictures: fully decode before swapping, so the old picture stays until the new one is crisp
        if (!lazy && im.decode && !im._decoded) { im._decoded = true; im.decode().catch(() => {}).then(() => im.onload && im.onload()); return; }
        const old = [...media.querySelectorAll(":scope > img.art-img, :scope > .art-blur")].filter((x) => x !== im);
        media.prepend(im);
        // designed-title art must be shown whole: if its shape differs from the box by >2%, contain it over a blurred copy
        if (p.mode === "baked") {
          const box = media.getBoundingClientRect(), br = box.width / Math.max(1, box.height), ir = im.naturalWidth / Math.max(1, im.naturalHeight);
          if (box.width && Math.abs(ir - br) / br > 0.02) {
            im.classList.add("fit-contain");
            const bl = document.createElement("div"); bl.className = "art-blur"; bl.style.backgroundImage = `url("${px(p.img)}")`;
            media.prepend(bl);
          }
        }
        host.classList.add("has-img");
        requestAnimationFrame(() => requestAnimationFrame(() => im.classList.add("in")));
        old.forEach((x) => { x.classList.add("out"); setTimeout(() => x.remove(), 450); });
        onImg && onImg(p.img, im);
      };
      im.onerror = () => {
        clearTimeout(lqT);
        // an older server without the image cache: stop using it and load straight from TMDB instead
        if (/\/img\?u=/.test(im.currentSrc || im.src) && !IMG_PROXY_OK) { IMG_PROXY = false; if (host._sig === sig) { host._sig = null; host._paint(); } return; }
        BAD_IMG.add(p.img); if (host._sig === sig) { host._sig = null; host._paint(); } };
      // 2x screens: the w1280 version when the server (or TMDB's size ladder) has one. Cards are ~20% of the window,
      // so even retina cards pick w780; w1280 is for hover cards / hero / modal.
      const hd = ok(p.hd) || (isTmdbImg(p.img) && /\/w780\//.test(p.img) ? big(p.img) : null);
      const sizes = lazy ? "(min-width: 1400px) 16vw, (min-width: 1100px) 20vw, 34vw" : card ? "30vw" : "100vw";
      const srcset = hd && hd !== p.img ? `${px(p.img)} 780w, ${px(hd)} 1280w` : null;
      if (!lazy) {   // hero / modal / hover card: straight to the network at high priority, never behind row cards
        try { im.fetchPriority = "high"; } catch {}
        if (srcset) { im.srcset = srcset; im.sizes = sizes; }
        im.src = px(p.img);
      } else queueImg(im, px(p.img), { srcset, sizes, host, prio: inView(host) ? 0 : undefined });
      // slow network: a tiny low-res copy shows almost at once and the sharp picture fades in over it
      // (row cards only — the hero, modal and hover card never show a blurry picture)
      const lq = lazy ? lowRes(p.img) : null;
      if (lq && lq !== p.img && !media.querySelector(":scope > img.art-img.in")) {
        lqT = setTimeout(() => {
          if (im.complete && im.naturalWidth) return;
          if (host._sig !== sig || media.querySelector(":scope > .art-lq")) return;
          const q = new Image();
          q.className = "art-lq"; q.alt = ""; q.draggable = false; q.decoding = "async";
          q.onload = () => { if (host._sig === sig && !(im.complete && im.naturalWidth && im.parentNode)) { media.prepend(q); requestAnimationFrame(() => q.classList.add("in")); } };
          try { q.fetchPriority = "high"; } catch {}
          q.src = px(lq);
          const drop = () => { q.classList.add("out"); setTimeout(() => q.remove(), 500); };
          im.addEventListener("load", drop, { once: true });
          im.addEventListener("error", drop, { once: true });
        }, 700);
      }
    }
    // title
    if (title) {
      if (p.mode === "logo") {
        const have = title.querySelector("img.logo-img");
        if (!have || have.getAttribute("src") !== px(p.logo)) {
          const lg = new Image();
          lg.className = "logo-img"; lg.alt = t.title || ""; lg.draggable = false;
          lg.onload = () => { if (host._sig !== sig) return; title.querySelectorAll("img.logo-img").forEach((x) => x.remove()); title.prepend(lg); title.classList.add("has-logo"); };
          lg.onerror = () => { BAD_IMG.add(p.logo); if (host._sig === sig) { host._sig = null; host._paint(); } };
          lg.decoding = "async";
          lg.src = px(p.logo);
        }
      } else {
        title.querySelectorAll("img.logo-img").forEach((x) => x.remove());
        title.classList.remove("has-logo");
      }
    }
    if (!p.img && t.available && p.mode !== "pending") wantFrame(t);
  };
  artSubscribe(host, [artKey(t), thumbKey(t) && "f:" + thumbKey(t)]);
  host._sig = null;
  host._paint();
  if (lazy) idlePrefetch();
  if (artPending(t)) {
    if (lazy && artIO) { host._art = () => requestArt(t); artIO.observe(host); } else requestArt(t);
  }
}
const artIO = "IntersectionObserver" in window
  ? new IntersectionObserver((ents) => ents.forEach((e) => { if (e.isIntersecting) { artIO.unobserve(e.target); e.target._art?.(); } }), { rootMargin: "200% 900px" })
  : null;
/* ---------------------------------------------------------------- maturity + meta helpers */
function maturityCls(m) {
  const s = String(m || "").toUpperCase().replace(/\s+/g, "");
  if (/^(G|TV-Y|TV-Y7|TV-G|U|0|6|7|ALL|AL|PG|TV-Y7-FV)$/.test(s)) return "m-kid";
  if (/^(PG-13|TV-PG|TV-14|12|12A|13|14|15|16|M)$/.test(s)) return "m-teen";
  return "m-adult";
}
const matHTML = (m) => (m ? `<span class="mat ${maturityCls(m)}" title="Maturity rating ${esc(m)}">${esc(m)}</span>` : "");
/** a title's age rating (the server's normalised one when it has it) */
const certOf = (t) => {
  if (!t) return "";
  if (t.ageRating === null) return "";                       // the server looked: no rating anywhere
  if (t.ageRating && typeof t.ageRating === "object") return t.ageRating.cert || "";
  return t.maturity || "";
};
/** Netflix-style rating badge: the icon set's picture when loaded, else a filled circle */
function ratingBadge(cert, cls = "", size) {
  if (!cert) return "";
  try { const svg = window.NimbusIcons?.rating?.(cert, { size: size || (cls.includes("sm") ? 18 : 22) }); if (svg) return `<span class="rating-ic ${cls}" title="Rated ${esc(cert)}">${svg}</span>`; } catch {}
  return `<span class="mat-dot ${maturityCls(cert)} ${cls}" title="Rated ${esc(cert)}">${esc(cert)}</span>`;
}
const HD_BADGE = (t) => {
  if (t && t.hd === false) return ""; try { const s = window.NimbusIcons?.badge?.("HD"); if (s) return s; } catch {} return `<span class="hd">HD</span>`; };
function hoverMeta(t) {
  const bits = [];
  if (isUnreleased(t)) bits.push(`<span class="pv-coming">${esc(comingLabel(t))}</span>`);
  if (t.type === "show") bits.push(`<span>Series</span>`);
  if (certOf(t)) bits.push(ratingBadge(certOf(t)));
  const len = lengthLabel(t);
  if (len && len !== "Series") bits.push(`<span>${esc(len)}</span>`);
  else if (t.year) bits.push(`<span>${esc(t.year)}</span>`);   // library files with no runtime: at least the year
  bits.push(HD_BADGE(t));
  return bits.join("");
}
/** "Social Experiment • Game Show • Korean": moods / genres as plain text */
function tagLine(t, d) {
  const out = [];
  for (const x of [...(d?.moods || []), ...(t.genres || d?.genres || [])]) if (x && !out.some((y) => y.toLowerCase() === x.toLowerCase())) out.push(x);
  if (!out.length) out.push(t.type === "show" ? "Series" : "Film", ...(t.available ? ["In your library"] : []));   // never an empty line
  return out.slice(0, 3).map(esc).join(`<i class="sep">•</i>`);
}
const SVG_SM = (d) => `<svg viewBox="0 0 24 24">${d}</svg>`;
I.finder = SVG_SM('<path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/><path d="M14 13h-6M11 10l-3 3 3 3"/>');
/** "Show in Finder" (the computer running Nimbus only) */
function revealBtn(path, { label = "Show in Finder", cls = "link-btn" } = {}) {
  if (!CAN_MANAGE || !ON_HOST || !path) return "";   // opens Finder on the server: only offered there
  return `<button type="button" class="${cls} reveal-btn" data-reveal="${esc(path)}" title="Show in Finder">${cls.includes("round-btn") ? I.finder : `${I.finder}<span>${esc(label)}</span>`}</button>`;
}
const titleRevealPath = (t) => (!t || !t.available ? "" : titleRel(t));

/* ---------------------------------------------------------------- hover preview card */
const PV = { el: null, timer: null, hideTimer: null, card: null, vidTimer: null, pre: null, scrollUntil: 0, lastX: -1, lastY: -1,
  clearTimer: null, peTimer: null, swipeTrack: null, swipeAt: 0 };
/* Sideways swipes that start over the hover card belong to the row underneath it.
   WebKit detail (why this is more than "forward the event"): a trackpad gesture is *latched* to the node it
   started on — every following event of that gesture, including the inertial "momentum" tail, is dispatched to
   that same node even after it moves or hides. If the card's DOM is emptied (old hidePreview(true)), the latched
   node is detached and the rest of the swipe is silently lost — the row "doesn't scroll". So:
     • hiding never detaches the card's nodes mid-gesture (the content is cleared ~450 ms later instead),
     • the hidden card keeps forwarding sideways events to the row it came from while a gesture is live
       (events < 150 ms apart), and
     • the card gets pointer-events:none at once so *new* gestures land on the row itself. */
const SWIPE_GAP = 150;
function swipeForward(e) {
  const tr = PV.swipeTrack;
  if (!tr?._wheel || !tr.isConnected) return false;
  const now = performance.now();
  const live = now - PV.swipeAt < SWIPE_GAP;
  const sideways = Math.abs(e.deltaX) > Math.abs(e.deltaY) || (e.shiftKey && e.deltaY);
  // momentum tails can end with tiny, noisy deltas: once a sideways gesture is live keep it sideways
  if (!sideways && !(live && Math.abs(e.deltaX) >= Math.abs(e.deltaY))) return false;
  PV.swipeAt = now;
  tr._wheel(e);
  return true;
}
/* Scrolling never gets "stuck" on a hover card: any vertical scroll closes the open card instantly and new cards
   only open once the mouse itself moves again (like Netflix). The card never swallows wheel events. */
(() => {
  const onScrollish = () => {
    PV.scrollUntil = performance.now() + 250;
    clearTimeout(PV.timer); PV.timer = null; clearTimeout(PV.pre);
    if (PV.card || PV.el?.classList.contains("show")) hidePreview(true);
  };
  addEventListener("wheel", (e) => { if (Math.abs(e.deltaY) >= Math.abs(e.deltaX)) onScrollish(); }, { passive: true, capture: true });
  addEventListener("scroll", onScrollish, { passive: true });
  addEventListener("mousemove", (e) => {
    if (e.clientX === PV.lastX && e.clientY === PV.lastY) return;   // synthetic move from scrolling content under a still pointer
    PV.lastX = e.clientX; PV.lastY = e.clientY;
    if (performance.now() < PV.scrollUntil) return;
    PV.moved = performance.now();
  }, { passive: true, capture: true });
})();
function bindHover(cardEl, t, opts = {}) {
  cardEl.addEventListener("mousemove", () => {
    // a card that slid under a still pointer during scrolling opens once the user actually moves the mouse
    if (PV.card === cardEl || PV.timer || performance.now() < PV.scrollUntil) return;
    if (PV.moved && performance.now() - PV.moved < 50) cardEl.dispatchEvent(new Event("mouseenter"));
  }, { passive: true });
  cardEl.addEventListener("mouseenter", () => {
    if (matchMedia("(hover: none)").matches) return;
    if (performance.now() < PV.scrollUntil) return;
    clearTimeout(PV.timer); clearTimeout(PV.hideTimer); clearTimeout(PV.pre);
    const rt = resolve(t);
    if (ONLINE && rt.tmdbId) PV.pre = setTimeout(() => catalogDetails(rt.type, rt.tmdbId), 150);   // hover intent: details (and the trailer key) are ready before the click
    PV.timer = setTimeout(() => { PV.timer = null; if (performance.now() < PV.scrollUntil) return; showPreview(cardEl, t, opts); }, PV.el?.classList.contains("show") ? 120 : 420);
  });
  cardEl.addEventListener("mouseleave", (e) => {
    clearTimeout(PV.timer); PV.timer = null; clearTimeout(PV.pre);
    if (PV.el && PV.el.contains(e.relatedTarget)) return;
    PV.hideTimer = setTimeout(hidePreview, 60);
  });
}
function showPreview(cardEl, t, opts = {}) {
  if (!cardEl.isConnected) return;
  t = resolve(t);
  const pv = (PV.el = $("#preview"));
  hidePreview(true);
  prefetchPlan(t);   // the hover card has a Play button: have its plan ready
  clearTimeout(PV.clearTimer); clearTimeout(PV.peTimer); pv.style.pointerEvents = "";
  PV.card = cardEl;
  const r = cardEl.getBoundingClientRect();
  const pad = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--pad")) || Math.max(14, innerWidth * 0.033);
  const w = Math.min(innerWidth - 16, Math.max(r.width * 1.5, 300));
  // Netflix: grows from the card's centre, but from its left/right edge when the card is the first/last one on screen
  let left = r.left + r.width / 2 - w / 2, origin = "50%";
  if (r.left < pad + r.width * 0.5) { left = Math.max(8, r.left); origin = "0%"; }
  else if (r.right > innerWidth - pad - r.width * 0.5) { left = Math.min(innerWidth - 8 - w, r.right - w); origin = "100%"; }
  const res = resumeInfo(t);
  const liked = likes()[t.id];
  // Meta + tags are painted ONCE with their final values (no "genres, then moods a second later" swap):
  // final now if the server already sent stable tags / the details are cached / there's nothing more to fetch,
  // otherwise a quiet shimmer placeholder until the details arrive (or a short timeout).
  const dKey = t.tmdbId ? `${t.type === "show" ? "show" : "movie"}:${t.tmdbId}` : "";
  const dNow = dKey ? (DETAILS_READY.get(dKey) || DETAILS_READY.get(`tv:${t.tmdbId}`)) : null;
  const willFetch = !!(ONLINE && t.tmdbId && !dNow);
  const merged = (d) => d ? { ...d, ...Object.fromEntries(Object.entries(t).filter(([, v]) => v != null && v !== "" && !(Array.isArray(v) && !v.length))) } : t;
  const stableTags = (x, d) => Array.isArray(x.tags) && x.tags.length && !x.tagsPending ? x.tags.slice(0, 3).map(esc).join(`<i class="sep">•</i>`) : null;
  const tagsNow = stableTags(t) || (dNow ? (stableTags(dNow) || tagLine(merged(dNow), dNow)) : (willFetch ? null : tagLine(t, null)));
  const metaNow = dNow || !willFetch || ("ageRating" in t && lengthLabel(t)) ? hoverMeta(merged(dNow)) : null;
  pv.innerHTML = `
    <div class="pv-media">
      <video playsinline></video>
      <div class="pv-logo"><span class="pv-title">${esc(t.title)}</span></div>
      <button class="round-btn pv-mute mute-toggle" title="Sound">${muted() ? I.mute : I.vol}</button>
    </div>
    <div class="pv-body">
      <div class="pv-btns">
        ${isUnreleased(t)
          ? `<button class="round-btn remind${inList(t) ? " on" : ""}" data-a="remind" title="${inList(t) ? "Reminder set" : "Remind me"}">${inList(t) ? I.check : BELL()}</button>`
          : `<button class="round-btn play" data-a="${t.available ? "play" : "more"}" title="${t.available ? "Play" : "Details"}">${I.play}</button>
        <button class="round-btn" data-a="list" title="${inList(t) ? "Remove from My List" : "Add to My List"}">${inList(t) ? I.check : I.plus}</button>`}
        ${window.NimbusRecs ? NimbusRecs.rateBtn(t) : `<button class="round-btn" data-a="like" title="I like this">${liked ? I.thumbOn : I.thumb}</button>`}
        ${window.NimbusRecs ? NimbusRecs.notIntBtn(t) : ""}
        ${window.NimbusRequests ? NimbusRequests.pvBtn(t) : ""}
        <span class="spacer"></span>
        ${opts.cw ? `<button class="round-btn" data-a="cwremove" title="Remove from Continue Watching">${I.x}</button>` : ""}
        <button class="round-btn" data-a="more" title="More info">${I.down}</button>
      </div>
      ${res && res.pct > 0 ? `<div class="pv-progress"><div class="bar"><i style="width:${res.pct * 100}%"></i></div><span>${res.ep ? `S${res.ep.season}:E${res.ep.episode} · ` : ""}${fmtLeft(res.d - res.t)}</span></div>` : ""}
      <div class="pv-meta${metaNow == null ? " pending" : ""}">${metaNow == null ? `<i class="pv-sk" style="width:58%"></i>` : metaNow}</div>
      ${opts.rec ? `<div class="pv-rec"><span class="card-rec sm">Recommended</span>${esc(opts.rec)}</div>` : ""}
      ${opts.rank ? `<div class="pv-rank"><span class="badge-top10 sm"><b>TOP</b><b>10</b></span>#${opts.rank} in ${esc(opts.rankOf || "Top 10")}</div>` : ""}
      <div class="pv-tags${tagsNow == null ? " pending" : ""}">${tagsNow == null ? `<i class="pv-sk" style="width:72%"></i>` : tagsNow}</div>
    </div>`;
  Object.assign(pv.style, { left: left + scrollX + "px", width: w + "px", top: "0px" });
  const hgt = pv.offsetHeight || w * 9 / 16 + 140;
  // centred vertically on the card, kept on screen
  let top = r.top + r.height / 2 - hgt / 2;
  top = Math.max(76, Math.min(top, innerHeight - hgt - 10));
  pv.style.top = top + scrollY + "px";
  pv.style.transformOrigin = `${origin} ${r.top + r.height / 2 - top}px`;
  pv.style.setProperty("--s0", (r.width / w).toFixed(3));
  requestAnimationFrame(() => pv.classList.add("show"));
  SFX.tick();
  paintArt(t, { host: pv.querySelector(".pv-media"), media: pv.querySelector(".pv-media"), title: pv.querySelector(".pv-logo"), card: true });
  // fill whatever is still pending exactly once
  const fill = (x, d) => {
    if (PV.card !== cardEl) return;
    const meta = pv.querySelector(".pv-meta.pending"), tags = pv.querySelector(".pv-tags.pending");
    if (meta) { meta.innerHTML = hoverMeta(x); meta.classList.remove("pending"); meta.classList.add("pv-in"); }
    if (tags) { tags.innerHTML = stableTags(x) || tagLine(x, d); tags.classList.remove("pending"); tags.classList.add("pv-in"); }
  };
  if (t.tmdbId && !("ageRating" in t) && ONLINE) fetch(`/api/ratings?ids=${t.type === "show" ? "show" : "movie"}:${t.tmdbId}`).then((r) => r.json()).then((j) => {
    const v = j && (j[`${t.type === "show" ? "show" : "movie"}:${t.tmdbId}`] || j[`tv:${t.tmdbId}`]);
    if (v) Object.assign(t, v);   // merged into the one-time fill below; never repaints an already-final line
  }).catch(() => {});
  if (willFetch) {
    const giveUp = setTimeout(() => fill(t, null), 2500);   // offline / slow: settle on what we know, once
    catalogDetails(t.type, t.tmdbId).then((d) => { clearTimeout(giveUp); fill(merged(d), d); });
  }
  pv.onmouseleave = (e) => { if (e.relatedTarget === PV.card || PV.card?.contains(e.relatedTarget)) return; hidePreview(); };
  pv.onmouseenter = () => clearTimeout(PV.hideTimer);
  const rowTrack = cardEl.closest(".track");
  PV.swipeTrack = rowTrack;
  // stays attached after the card hides (see swipeForward): momentum events latched to the card's nodes still arrive here
  pv.onwheel = (e) => { if (PV.swipeTrack === rowTrack) swipeForward(e); };
  pv.onpointerdown = (e) => { if (rowTrack?._grab && !e.target.closest("button")) rowTrack._grab(e); };
  pv.onpointermove = (e) => { if (rowTrack?._dragMove) rowTrack._dragMove(e); };
  pv.onpointerup = pv.onpointercancel = (e) => { if (rowTrack?._dragEnd) rowTrack._dragEnd(e); };
  pv.onclick = (e) => {
    const a = e.target.closest("[data-a]")?.dataset.a;
    if (e.target.closest(".mute-toggle")) return;
    if (a === "play") return playTitle(t);
    if (a === "list") { const b = e.target.closest("button"); listBtn(t, b, (on) => { b.innerHTML = on ? I.check : I.plus; }); return; }
    if (a === "remind") { const b = e.target.closest("button"); const on = toggleList(t); b.innerHTML = on ? I.check : BELL(); b.classList.toggle("on", on); b.title = on ? "Reminder set" : "Remind me"; refreshListRow(); return; }
    if (a === "like") { e.target.closest("button").innerHTML = toggleLike(t.id) ? I.thumbOn : I.thumb; return; }
    if (a === "rate") { window.NimbusRecs?.openRate(t, e.target.closest("button")); return; }   // 1-10 rating popup (recs.js)
    if (a === "notint") { hidePreview(true); window.NimbusRecs?.notInterested(t); return; }
    if (e.target.closest(".rt-pop")) return;
    if (a === "cwremove") { hidePreview(true); removeFromContinue(t); refreshContinueRow(); toast("Removed from Continue Watching"); return; }
    if (a === "more" || e.target.closest(".pv-media")) { hidePreview(); openModal(t); }
  };
  const v = pv.querySelector("video");
  PV.vidTimer = setTimeout(async () => {
    const src = previewSource(t);
    if (src) {
      const p = getProg(src.path);
      return startPreview(v, src, { from: p && p.t / p.d < 0.95 ? p.t : undefined, maxSecs: 90 });
    }
    if (!ONLINE || !t.tmdbId) return;
    const d = await catalogDetails(t.type, t.tmdbId);
    if (PV.card === cardEl && pv.classList.contains("show")) addTrailer(pv.querySelector(".pv-media"), trailerKeys(d), { maxSecs: 90, onShow: () => {
      // key-art cards have the title painted in, but the trailer covers it: show the TMDB logo over the video (Netflix does)
      const a = artOf(t), lg = ok(a?.logo) || ok(t.logo) || ok(t.tmdbLogo), box = pv.querySelector(".pv-logo");
      if (!lg || !box || box.querySelector("img.logo-img")) return;
      const im = new Image(); im.className = "logo-img pv-trailer-logo"; im.alt = t.title || ""; im.draggable = false;
      im.onload = () => { if (PV.card === cardEl) box.prepend(im); };
      im.src = lg;
    } });
  }, 450);
}
function hidePreview(instant) {
  clearTimeout(PV.vidTimer);
  const pv = $("#preview");
  if (!pv) return;
  killVideo(pv.querySelector("video"));
  killTrailers(pv);
  pv.querySelectorAll(".rt-pop").forEach((p) => { p._off && p._off(); p.remove(); });   // a rating popup must not outlive its hover card (it blocked Esc elsewhere)
  const wasShown = pv.classList.contains("show");
  pv.classList.remove("show");
  if (instant && wasShown) {
    // gone at once, but keep the nodes attached for a moment so a latched trackpad gesture isn't lost (WebKit)
    pv.style.pointerEvents = "none";
    clearTimeout(PV.peTimer); PV.peTimer = setTimeout(() => { pv.style.pointerEvents = ""; }, 400);
    clearTimeout(PV.clearTimer);
    PV.clearTimer = setTimeout(() => { if (!pv.classList.contains("show")) pv.innerHTML = ""; }, 450);
  } else if (instant && !pv.classList.contains("show")) {
    clearTimeout(PV.clearTimer); PV.clearTimer = setTimeout(() => { if (!pv.classList.contains("show")) pv.innerHTML = ""; }, 450);
  }
  PV.card = null;
}
function metaHTML(t, full) {
  return [
    full && t.root ? srcChip(t) : "",
    !t.available ? `<span class="chip-na">Not in library</span>` : full ? `<span class="chip-ok">In your library</span>` : "",
    isNew(t) && t.available ? `<span class="new">Recently added</span>` : "",
    t.year ? `<span>${esc(t.year)}</span>` : "",
    lengthLabel(t) ? `<span>${esc(lengthLabel(t))}</span>` : "",
    t.maturity ? matHTML(t.maturity) : "",
    t.available ? `<span class="hd">HD</span>` : "",
    t.rating ? `<span class="rating">★ ${esc(t.rating)}</span>` : "",
  ].join("");
}
/* ---------------------------------------------------------------- cards + rows
   Landscape art, title drawn on the picture (TMDB logo when there is one, otherwise bold text over a
   soft gradient). No captions under cards. */
/* Unreleased titles (server: released:false / releaseDate in the future) — "Coming <date>" instead of Play */
const TODAY_ISO = () => new Date().toISOString().slice(0, 10);
function releaseDateOf(t) { return t && (t.releaseDate || t.release_date || t.first_air_date || "") || ""; }
function isUnreleased(t) {
  if (!t || t.available) return false;
  if (t.released === false) return true;
  if (t.released === true) return false;
  const d = releaseDateOf(t);
  return !!d && d > TODAY_ISO();
}
function comingLabel(t) {
  const d = releaseDateOf(t);
  if (!d) return "Coming soon";
  const dt = new Date(d + "T12:00:00");
  if (isNaN(dt)) return "Coming soon";
  const days = (dt - Date.now()) / 86400000;
  const opts = days > 300 ? { month: "short", year: "numeric" } : { day: "numeric", month: "short" };
  return "Coming " + dt.toLocaleDateString("en-GB", opts);
}
function comingFullLabel(t) {   // details window: "Coming 12 Dec 2026"
  const d = releaseDateOf(t), dt = d ? new Date(d + "T12:00:00") : null;
  return dt && !isNaN(dt) ? "Coming " + dt.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "Coming soon";
}
const BELL = () => window.NimbusIcons?.icon ? window.NimbusIcons.icon("bell") :
  '<svg viewBox="0 0 24 24"><path d="M6 16V11a6 6 0 1 1 12 0v5l1.5 2h-15zM10 20.5a2 2 0 0 0 4 0"/></svg>';
function comingTab(t) { return `<span class="nf-tab coming-tab"><span class="ct-coming">${esc(comingLabel(t))}</span></span>`; }
function cardBadge(t) {
  if (!t.available) return "";
  if (t.type === "show" && t.episodes?.some((e) => e.added && Date.now() / 1000 - e.added < 10 * 86400) && Date.now() / 1000 - (t.added || 0) > 10 * 86400)
    return window.NimbusIcons?.tabSplit ? `<span class="nf-tab">${window.NimbusIcons.tabSplit("New Episode", "Watch Now")}</span>` : `<span class="nf-badge split"><b>New Episode</b><i>Watch Now</i></span>`;
  return isNew(t) ? (window.NimbusIcons?.tabRecent ? `<span class="nf-tab">${window.NimbusIcons.tabRecent("Recently Added")}</span>` : `<span class="nf-badge">Recently Added</span>`) : "";
}
function tileEl(t, opts = {}) {
  const tile = h(`<div class="tile"></div>`);
  tile.append(cardEl(t, opts));
  return tile;
}
function cardEl(t, opts = {}) {
  t = resolve(t);
  const el = h(`<div class="card nf${t.available ? "" : " unavailable"}" tabindex="0" style="--h:${hue(t.title || "x")}" aria-label="${esc(t.title)}"></div>`);
  el.dataset.tid = t.id || "";
  el.innerHTML = `<div class="card-media"></div><div class="card-shade"></div><div class="ct"><span class="ct-text">${esc(t.title)}</span></div>`
    + (opts.top10 ? (window.NimbusIcons?.top10 ? window.NimbusIcons.top10() : `<span class="badge-top10" title="#${opts.rank} in ${esc(opts.rankOf || "Top 10")}"><b>TOP</b><b>10</b></span>`) : "")
    + (isUnreleased(t) ? `<span class="card-coming" title="Not released yet"><i></i>${esc(comingLabel(t))}</span>`
      : opts.runtime && lengthLabel(t) && lengthLabel(t) !== "Series" ? `<span class="card-rt">${esc(lengthLabel(t))}</span>` : "")
    + (opts.rec ? `<span class="card-rec" title="${esc(opts.rec)}">Recommended</span>` : "")
    + (opts.label ? `<span class="card-ep">${esc(opts.label)}</span>` : opts.progress ? "" : isUnreleased(t) ? "" : cardBadge(t));
  if (opts.progress) { el.classList.add("has-progress"); el.insertAdjacentHTML("beforeend", `<div class="progress"><i style="width:${Math.max(3, opts.progress * 100)}%"></i></div>`); }
  paintArt(t, { host: el, media: el.querySelector(".card-media"), title: el.querySelector(".ct"), card: true, lazy: true });
  if (!opts.noOpen) {
    el.addEventListener("click", () => { hidePreview(true); openModal(t); });
    el.addEventListener("keydown", (e) => { if (e.key === "Enter") openModal(t); });
    bindHover(el, t, opts);
  }
  return el;
}
// One window resize listener for every row (each row used to add its own and only drop it on the next resize,
// so every page change leaked a listener plus the whole detached row). Rows that were on the page and have gone are pruned.
const ROW_RESIZE = new Map();
function pruneRowResize() { const now = Date.now(); for (const [f, r] of ROW_RESIZE) { if (r.track.isConnected) r.seen = true; else if (r.seen || now - r.at > 60000) ROW_RESIZE.delete(f); } }
function rowOnResize(track, fn) { pruneRowResize(); ROW_RESIZE.set(fn, { track, seen: track.isConnected, at: Date.now() }); }
addEventListener("resize", () => { pruneRowResize(); for (const [f, r] of ROW_RESIZE) if (r.track.isConnected) f(); });
const cwTitle = () => (PROFILE && PROFILE.name ? `Continue Watching for ${PROFILE.name}` : "Continue Watching");
/* "View more" for rows built in the page (Continue Watching, lists, Available, genres, "Known for"…): the row registers
   how to draw its grid here, and #/browse?local=<id> draws it with the same page as the server rows' "View more". */
const LOCAL_GRIDS = new Map();
const localGridId = (k) => String(k).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "row";
function openLocalGrid(id, spec) { LOCAL_GRIDS.set(id, spec); location.hash = `#/browse?local=${encodeURIComponent(id)}`; }
function rowEl(title, items, opts = {}) {
  if (!items.length) return null;
  const row = h(`
    <section class="row${opts.numbered ? " top10-row" : ""}" ${opts.key ? `data-row="${opts.key}"` : ""}>
      <div class="row-head"><h2 class="row-title">${esc(title)}${opts.more ? `<a class="row-more" href="#/browse?row=${encodeURIComponent(opts.more)}">View more <span>›</span></a>`
        : !opts.numbered && opts.noMore !== true ? `<a class="row-more" href="#/browse?local=${encodeURIComponent(localGridId(opts.key || title))}">View more <span>›</span></a>` : ""}</h2><div class="dots"></div></div>
      <div class="slider">
        <button class="slider-btn left hidden" aria-label="Previous">${I.left}</button>
        <div class="track"></div>
        <button class="slider-btn right" aria-label="Next">${I.right}</button>
      </div>
    </section>`);
  const track = row.querySelector(".track");
  const all = [...items];                   // the row's real titles (grows as more pages load)
  const tileOpts = opts.tileOpts || ((it, i) => opts.numbered ? { top10: true, rank: i + 1, rankOf: title }
    : { progress: it.progress, label: it.label, cw: opts.key === "continue", rec: it.recommended ? (it.reason || "Recommended for you") : null });
  const makeTile = (it, i) => { const el = tileEl(it.t || it, tileOpts(it, i)); el._i = i; opts.decorate?.(el, it, i); return el; };
  all.forEach((it, i) => track.append(makeTile(it, i)));
  // "View more" opens this row as a grid: the row's real titles (never loop copies), same cards, then any pages left
  if (!opts.more && !opts.numbered && opts.noMore !== true) LOCAL_GRIDS.set(localGridId(opts.key || title), {
    title, filters: true,
    items: () => (opts.gridItems ? opts.gridItems() : all),
    tile: (it, i) => { const el = tileEl(it.t || it, { ...tileOpts(it, i), mark: opts.mark }); opts.decorate?.(el, it, i); return el; },
    loadMore: opts.gridMore ? { fn: opts.gridMore, from: () => 1 }
      : opts.loadMore && !opts.gridItems ? { fn: opts.loadMore, from: () => (LP.done ? null : LP.page + 1) } : null,
  });
  const L = row.querySelector(".left"), R = row.querySelector(".right"), dots = row.querySelector(".dots");
  let offset = 0;
  /* Looping rows (opts.loop): once every page is in (opts.loadMore fetches more while you scroll) the row becomes an
     endless carousel — K copies of the last cards go in front, K copies of the first cards go behind, and whenever
     the position drifts into the copies it silently jumps by one full lap (W), which looks identical. */
  const LP = { on: false, K: 0, base: 0, W: 0, moved: false, loading: false, done: !opts.loadMore, page: 1, seen: new Set(all.map((x) => (x.t || x).id)) };
  const pad = () => parseFloat(getComputedStyle(track).paddingLeft) || 0;
  // card pitch averaged over the whole track: offsetLeft is whole pixels, so a two-card difference drifts by up to
  // ~1px per card and a looped row (K cards in front) would rest several px off the page gutter
  const step = () => { const a = track.firstElementChild, z = track.lastElementChild, n = track.children.length;
    return n > 1 ? (z.offsetLeft - a.offsetLeft) / (n - 1) : (a ? a.offsetWidth : 0); };
  const maxOff = () => { const last = track.lastElementChild; return Math.max(0, last.offsetLeft + last.offsetWidth + pad() - track.clientWidth); };
  const view = () => track.clientWidth - pad() * 2;
  const clamp = (o) => LP.on ? o : Math.max(0, Math.min(maxOff(), o));
  const snap = (o) => LP.on ? LP.base + Math.round((o - LP.base) / step()) * step() : clamp(Math.round(o / step()) * step());
  const reflow = () => void track.offsetWidth;
  const measure = () => {       // lap size from the DOM, so cards hidden later ("Not interested") keep the seam exact
    if (!LP.on || !LP.first?.isConnected || !LP.tail?.isConnected) return;
    const w = LP.tail.offsetLeft - LP.first.offsetLeft, b = LP.first.offsetLeft - track.firstElementChild.offsetLeft;
    if (w > 0) { LP.W = w; LP.base = b; }
  };
  const norm = () => {          // back into the real lap; returns the shift so a live drag can follow it
    measure();
    if (!LP.on || !LP.W) return 0;
    let d = 0;
    while (offset + d >= LP.base + LP.W) d -= LP.W;
    while (offset + d < LP.base) d += LP.W;
    if (d) { offset += d; track.style.transition = "none"; track.style.transform = `translateX(${-offset}px)`; reflow(); }
    return d;
  };
  const unloop = () => {
    if (!LP.on) return;
    const st = step(), i = Math.round((offset - LP.base) / st);
    track.querySelectorAll(":scope > .clone").forEach((c) => c.remove());
    LP.on = false; offset = Math.max(0, ((i % all.length) + all.length) % all.length) * st;
  };
  const buildLoop = () => {
    if (!opts.loop || !LP.done || LP.on || all.length < 3 || !track.isConnected) return;
    const st = step(), v = view();
    if (!st || !v || all.length * st < v * 1.3) return;      // fits on (about) one screen: nothing to loop
    const K = Math.min(all.length, Math.ceil(v / st) * 2 + 3);
    const clone = (i) => { const el = makeTile(all[i], i); el.classList.add("clone"); el.setAttribute("aria-hidden", "true"); el.querySelectorAll("[tabindex]").forEach((x) => x.tabIndex = -1); return el; };
    const head = document.createDocumentFragment();
    for (let i = all.length - K; i < all.length; i++) { const c = clone(i); c.classList.add("clone-head"); head.append(c); }
    LP.first = track.firstElementChild;
    for (let i = 0; i < K; i++) track.append(clone(i));
    LP.tail = LP.first; for (let i = 0; i < all.length; i++) LP.tail = LP.tail.nextElementSibling;   // first copy after the real lap
    track.prepend(head);
    LP.on = true; LP.K = K; LP.base = K * st; LP.W = all.length * st;
    measure();                // exact lap/base from the DOM (whole-pixel steps would leave the rest position off the gutter)
    offset += LP.base; apply(false);
  };
  // Rows fetch their extra pages only once they're on (or within a screen of) the screen: a page of 17 rows used to
  // fire ~45 requests and build ~1000 cards the moment it opened, fighting the pictures you're actually looking at.
  let rowNear = !opts.loadMore || !("IntersectionObserver" in window);
  if (!rowNear) {
    const nearIO = new IntersectionObserver((es) => {
      if (!es.some((e) => e.isIntersecting)) return;
      nearIO.disconnect(); rowNear = true;
      if (!LP.done && offset > maxOff() - view() * 2.5) loadMore();
    }, { rootMargin: "70% 0px" });
    nearIO.observe(row);
  }
  const loadMore = async () => {
    if (LP.done || LP.loading || !rowNear) return;
    LP.loading = true;
    try {
      const got = await opts.loadMore(++LP.page);        // an array, or {items, end} when a page can be all duplicates
      const more = Array.isArray(got) ? got : (got?.items || []), end = Array.isArray(got) ? !got.length : !!got?.end;
      const fresh = more.filter((x) => { const id = (x.t || x).id; if (!id || LP.seen.has(id)) return false; LP.seen.add(id); return true; });
      fresh.forEach((it) => { all.push(it); track.append(makeTile(it, all.length - 1)); });
      if (end || all.length >= (opts.target || 60) || LP.page >= (opts.maxPages || 5)) LP.done = true;
    } catch { LP.done = true; }
    LP.loading = false;
    if (!track.isConnected) return;
    if (LP.done) buildLoop();
    apply(false);
    if (!LP.done && offset > maxOff() - view() * 2.5) loadMore();
  };
  const warmAhead = () => {     // cards from the current position to two screens ahead load before you get there
    const st = step() || 1, first = Math.max(0, Math.floor(offset / st) - 1), n = Math.ceil((view() * 2.5) / st) + 2;
    for (let i = first; i < first + n && i < track.children.length; i++) nearLoad(track.children[i]);
    clearTimeout(warmAhead._t); warmAhead._t = setTimeout(() => { reprioImg(); pumpImg(); }, 120);
  };
  const apply = (anim = true) => {
    track.style.transition = anim ? "" : "none";
    track.style.transform = `translateX(${-offset}px)`;
    if (offset > 0) warmAhead();
    if (LP.on) {
      track.classList.toggle("loop-moved", LP.moved);   // until then the copies in front stay invisible (no peeking card)
      L.classList.toggle("hidden", !LP.moved);   // like Netflix: the back arrow appears once you've moved
      R.classList.remove("hidden");
      const v = view() || 1, pages = Math.max(1, Math.ceil(LP.W / v - 0.05));
      const pos = (((offset - LP.base) % LP.W) + LP.W) % LP.W, cur = Math.min(pages - 1, Math.round(pos / v)) % pages;
      dots.innerHTML = pages > 1 ? Array.from({ length: pages }, (_, i) => `<i class="${i === cur ? "on" : ""}"></i>`).join("") : "";
      return;
    }
    const m = maxOff();
    L.classList.toggle("hidden", offset <= 2);
    R.classList.toggle("hidden", offset >= m - 2 && LP.done);
    const pages = m > 2 ? Math.ceil(m / view()) + 1 : 1;
    const cur = Math.min(pages - 1, Math.round(offset / view()));
    dots.innerHTML = pages > 1 ? Array.from({ length: pages }, (_, i) => `<i class="${i === cur ? "on" : ""}"></i>`).join("") : "";
    if (!LP.done && offset > m - view() * 2.5) loadMore();
  };
  const pageBy = (dir) => {
    const per = Math.max(1, Math.floor((view() + 2) / step()));
    if (LP.on) norm();
    else if (dir > 0 && offset >= maxOff() - 2 && !LP.done) { loadMore(); return; }   // still fetching the next page
    LP.moved = true;
    offset = snap(offset + dir * per * step());
    hidePreview(true); SFX.swish(); apply();
  };
  track.addEventListener("transitionend", (e) => { if (e.target === track && LP.on && !drag) { norm(); apply(false); } });
  // keyboard: a card that gets focus is brought into view (the slider itself never scrolls)
  track.addEventListener("focusin", (e) => {
    const tile = e.target.closest(".tile"); if (!tile || tile.classList.contains("clone")) return;
    track.parentElement.scrollLeft = 0;
    const x = tile.offsetLeft - pad(), v = view();
    if (x >= offset - 1 && x + tile.offsetWidth <= offset + v + 1) return;
    LP.moved = true;
    offset = snap(x + tile.offsetWidth <= offset ? x : x > offset + v ? x - v + tile.offsetWidth : x);
    if (!LP.on) offset = clamp(offset);
    apply(true);
  });
  L.onclick = () => pageBy(-1);
  R.onclick = () => pageBy(1);
  // position as a card index (loop copies excluded), so a redraw can put the new row back on the same card
  row._pos = () => { const st = step(); return st ? Math.max(0, Math.round((offset - (LP.on ? LP.base : 0)) / st)) : 0; };
  row._goto = (i) => {
    const t0 = performance.now();
    const go = () => {
      const st = step();
      if (!track.isConnected || !st) { if (performance.now() - t0 < 1500) return setTimeout(go, 60); return; }
      if (!LP.on && i * st > maxOff() + 2 && !LP.done && performance.now() - t0 < 1500) { loadMore(); return setTimeout(go, 120); }
      LP.moved = i > 0 || LP.moved;
      offset = LP.on ? LP.base + i * st : clamp(i * st);
      apply(false);
    };
    requestAnimationFrame(go);
  };
  row.addEventListener("pointerenter", () => { for (let i = 0, c = track.firstElementChild; c && i < 14; i++, c = c.nextElementSibling) nearLoad(c); }, { passive: true });
  requestAnimationFrame(() => { apply(false); buildLoop(); });
  rowOnResize(track, () => {
    if (LP.on) { unloop(); buildLoop(); }
    offset = clamp(offset); apply(false);
  });

  // click-and-drag (mouse) / swipe (touch, pen)
  let drag = null;
  const grab = (e) => {
    if (e.button !== 0) return;
    drag = { x: e.clientX, y: e.clientY, start: offset, moved: false, id: e.pointerId, lx: e.clientX, lt: performance.now(), v: 0 };
  };
  track.addEventListener("pointerdown", grab);
  const dragMove = (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.moved) {
      if (Math.abs(dx) < 6 || Math.abs(dx) < Math.abs(dy)) return;
      drag.moved = true;
      try { track.setPointerCapture(e.pointerId); } catch {}
      track.classList.add("dragging");
      clearTimeout(PV.timer); hidePreview(true);
    }
    let o = drag.start - dx;
    const m = maxOff();
    if (LP.on) { offset = o; drag.start += norm(); offset = drag.start - dx; LP.moved = true; apply(false); }
    else {
      if (o < 0) o = o / 3; else if (o > m) o = m + (o - m) / 3;   // rubber-band at the ends
      offset = o; apply(false);
    }
    const now = performance.now();
    drag.v = (e.clientX - drag.lx) / Math.max(1, now - drag.lt);
    drag.lx = e.clientX; drag.lt = now;
  };
  track.addEventListener("pointermove", dragMove);
  const end = (e) => {
    if (!drag || (e.pointerId !== undefined && e.pointerId !== drag.id)) return;
    if (drag.moved) {
      offset = snap(offset - drag.v * 220);   // a little momentum, then settle on a card
      apply(true);
      track.classList.remove("dragging");
      const eat = (ev) => { ev.stopPropagation(); ev.preventDefault(); };
      track.addEventListener("click", eat, { capture: true, once: true });
      setTimeout(() => track.removeEventListener("click", eat, { capture: true }), 350);
      SFX.swish();
    }
    drag = null;
  };
  track.addEventListener("pointerup", end);
  track.addEventListener("pointercancel", end);
  track.addEventListener("pointerleave", (e) => { if (drag && !drag.moved) drag = null; });
  // two-finger trackpad / shift+wheel scrolling
  let wheelT;
  const wheel = (e) => {
    const dx = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.shiftKey ? e.deltaY : 0;
    if (!dx) return false;
    e.preventDefault();
    PV.scrollUntil = performance.now() + 250; clearTimeout(PV.timer); PV.timer = null;   // no cards popping open mid-swipe
    hidePreview(true);
    offset = clamp(offset + dx); if (LP.on) { norm(); LP.moved = true; } apply(false);
    clearTimeout(wheelT);
    wheelT = setTimeout(() => { offset = snap(offset); apply(true); }, 140);
    return true;
  };
  track.addEventListener("wheel", wheel, { passive: false });
  // the hover card sits on top of the row: it forwards sideways swipes and drags to the row underneath
  track._wheel = wheel; track._grab = grab; track._dragMove = dragMove; track._dragEnd = end;
  row._loop = LP;
  return row;
}
function fmtLeft(s) {
  const m = Math.max(1, Math.round(s / 60));
  return m >= 60 ? `${Math.floor(m / 60)}h ${m % 60}m left` : `${m}m left`;
}
function continueItems() {
  return LIB.map((t) => ({ t, r: resumeInfo(t) }))
    .filter((x) => x.r && !cwOff(x.t) && !x.r.finished && !x.r.dismissed && (x.r.nextUp || (x.r.pct > 0 && !x.r.tiny)))
    .sort((a, b) => b.r.at - a.r.at)
    .map(({ t, r }) => ({
      t, progress: r.pct || 0.001,
      sub: r.nextUp ? `Next: S${r.ep.season}:E${r.ep.episode}` : (r.ep ? `S${r.ep.season}:E${r.ep.episode} · ` : "") + fmtLeft(r.d - r.t),
      label: r.nextUp ? `Next · S${r.ep.season}:E${r.ep.episode}` : r.ep ? `S${r.ep.season}:E${r.ep.episode}` : fmtLeft(r.d - r.t),
    }));
}
const titleWatched = (t) => { const ps = titlePaths(t); return ps.length > 0 && ps.every(isWatched); };
function watchedBtn(t) {
  const on = titleWatched(t);
  const lbl = on ? "Watched — mark as unwatched" : (t.type === "show" ? "Mark all episodes as watched" : "Mark as watched");
  return `<button class="round-btn sm md-watched${on ? " on" : ""}" data-a="watched" title="${lbl}" aria-pressed="${on}">${on ? I.check : '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>'}</button>`;
}
function refreshContinueRow() {
  const old = $('[data-row="continue"]');
  if (!old) return;
  const kind = old.dataset.kind || null;
  const fresh = rowEl(cwTitle(), continueItems().filter((x) => !kind || x.t.type === kind), { key: "continue" });
  if (fresh && kind) fresh.dataset.kind = kind;
  fresh ? old.replaceWith(fresh) : old.remove();
}
function refreshListRow() {
  if (window.NimbusLists) { window.NimbusLists.refreshHome(); window.NimbusLists.refreshPage(); return; }
  const old = $('[data-row="mylist"]');
  const kind = old?.dataset.kind || null;
  const items = myListTitles().filter((t) => !kind || t.type === kind);
  const fresh = rowEl("My List", items, { key: "mylist", mark: true });
  if (fresh && kind) fresh.dataset.kind = kind;
  if (old) { fresh ? old.replaceWith(fresh) : old.remove(); }
  else if (fresh && $(".rows .row-anchor-list")) $(".rows .row-anchor-list").after(fresh);
  window.NimbusLists?.refreshPage();   // redraw the My Lists page if it's open
}
/* ---------------------------------------------------------------- catalog (TMDB) */
const DETAILS = new Map();
const DETAILS_READY = new Map();   // type:id → resolved details (sync lookup, e.g. the hover card's first paint)
function forgetDetails(type, tid) {
  const k = `${type}:${tid}`;
  DETAILS.delete(k); DETAILS_READY.delete(k);
  for (const [id, d] of CAT) if (d && String(d.tmdbId) === String(tid) && (d.type || type) === type) CAT.delete(id);
  window.dispatchEvent(new CustomEvent("nimbus:seasons-changed", { detail: { tmdbId: tid } }));   // missing banner + episode lists drop theirs too
}
async function catalogDetails(type, tid) {
  const k = `${type}:${tid}`;
  if (DETAILS.has(k)) return DETAILS.get(k);
  if (!ONLINE) return Promise.resolve(null);
  const pr = fetch(`/api/catalog/details?type=${type}&id=${encodeURIComponent(tid)}`).then((r) => r.json()).then((d) => {
    if (d.offline || d.error === "offline") { setOnline(false); DETAILS.delete(k); return null; }
    if (d.error) { if (d.error === "no_key") NO_KEY = true; DETAILS.delete(k); return null; }
    CAT.set(d.id, d);
    DETAILS_READY.set(k, d);
    return d;
  }).catch(() => { DETAILS.delete(k); return null; });
  DETAILS.set(k, pr);
  return pr;
}
const CAT_INFLIGHT = {};
function loadCatalog(page) {   // one request per page at a time (the boot prefetch and the page render share it)
  if (CAT_ROWS[page]) return Promise.resolve(CAT_ROWS[page]);
  if (!CAT_INFLIGHT[page]) CAT_INFLIGHT[page] = loadCatalog1(page).finally(() => { delete CAT_INFLIGHT[page]; });
  return CAT_INFLIGHT[page];
}
async function loadCatalog1(page) {
  if (CAT_ROWS[page]) return CAT_ROWS[page];
  if (!ONLINE) return [];
  try {
    const use = (rows) => { rows.forEach((r) => r.items.forEach((it) => CAT.set(it.id, it))); return (CAT_ROWS[page] = rows); };
    const pre = page === "home" ? EARLY.home : null;   // boot's early request (null when it was refused)
    if (pre) EARLY.home = null;
    const fresh = () => fetch("/api/catalog/rows?page=" + page).then((r) => r.json());
    const live = pre ? pre.then((j) => j || fresh()) : fresh();
    // The last answer is kept on this device: when the server takes more than a moment (first launch of the day, a
    // slow link to TMDB) the page is drawn from it at once, and the fresh rows are used from the next visit on.
    const kept = store.get("rows." + page, null);
    if (kept && kept.v === APP_VERSION && Array.isArray(kept.rows) && kept.rows.length && Date.now() - kept.at < 3 * 86400e3) {
      const first = await Promise.race([live.catch(() => null), new Promise((res) => setTimeout(() => res("slow"), 450))]);
      if (first === "slow") {
        live.then((j) => { if (j && Array.isArray(j.rows) && j.rows.length && !j.error) { use(j.rows); store.set("rows." + page, { v: APP_VERSION, at: Date.now(), rows: j.rows }); } }).catch(() => {});
        NO_KEY = false; CAT_ERROR = "";
        return use(kept.rows);
      }
    }
    const j = await live;
    if (j.offline || j.error === "offline") { setOnline(false); CAT_ERROR = ""; return []; }
    if (j.error === "no_key") { NO_KEY = true; CAT_ERROR = ""; return []; }
    if (j.error) { CAT_ERROR = j.error; return []; }
    NO_KEY = false; CAT_ERROR = "";
    if (j.rows.length) store.set("rows." + page, { v: APP_VERSION, at: Date.now(), rows: j.rows });
    return use(j.rows);
  } catch { CAT_ERROR = `Couldn't talk to the ${BRAND} server.`; return []; }
}
/* ---------------------------------------------------------------- trailers (YouTube, Netflix-style)
   The server sends a ranked list of YouTube keys (trailers > teasers > clips, official first). The player
   is created early, hidden and muted; it is only ever visible while YouTube reports PLAYING (it hides at
   once on buffering/pause/end so YouTube's own overlays never show), and the first reveal waits a moment
   for YouTube's title overlay to fade. An embed error (101/150 = embedding disabled, 100 = removed) or
   no playback ~20 s after the player loaded moves on to the next key. */
const TRAILER = { start: 5, heroMax: 50 };
const trailerKeys = (d) => (!d ? [] : Array.isArray(d.trailers) && d.trailers.length ? d.trailers.filter(Boolean) : d.trailer ? [d.trailer] : []);
/* Trailers are played by static/trailer.js (NimbusTrailer): cover-fitted, YouTube's own UI never on screen,
   visible only while really playing. This wrapper keeps the small controller the hero / modal / hover card use. */
const TRAILER_CTLS = new Set();
setInterval(() => {   // keep .has-media in step with what's actually visible (pause / buffer / end hide it)
  for (const c of TRAILER_CTLS) {
    if (!c.box.isConnected) { c.destroy(); continue; }
    const vis = !!c.nt?.visible || !!c.host.querySelector("video.on");
    c.host.classList.toggle("has-media", vis);
  }
}, 250);
function addTrailer(box, keys, opts = {}) {
  keys = (Array.isArray(keys) ? keys : [keys]).filter(Boolean);
  if (!box || !keys.length || !ONLINE || box._trailer || !window.NimbusTrailer) return null;
  const host = box.closest(".hero, #modal, #preview") || box;
  const c = {
    box, host, done: false, held: !!opts.held, everShown: false, nt: null,
    hold() { this.held = true; try { this.nt?.pause(); } catch {} },
    play() { this.held = false; this.notBefore = 0; try { this.nt?.play(); } catch {} },
    playedSecs() { return 0; },
    destroy() {
      this.done = true;
      try { this.nt?.destroy(); } catch {}
      this.nt = null;
      TRAILER_CTLS.delete(this);
      if (box._trailer === this) box._trailer = null;
      if (host._media === this) host.classList.remove("has-trailer");
      if (host._media === this) host._media = null;
      if (!host.querySelector("video.on")) host.classList.remove("has-media");
    },
  };
  if (!TRAILER_MUTED) { TRAILER_MUTED = true; setMuteIcons(); }   // a new trailer always starts muted
  try {
    c.nt = window.NimbusTrailer.create(box, {
      keys, muted: true, autoplay: !c.held, start: TRAILER.start, maxSecs: opts.maxSecs ?? Infinity,
      onShow: () => { c.everShown = true; host.classList.add("has-media"); host.classList.remove("trailer-done"); setPP(host, false); opts.onShow && opts.onShow(c); },
      onEnd: (t, ever) => { c.done = true; host.classList.remove("has-media", "has-trailer"); if (ever) host.classList.add("trailer-done"); opts.onEnd && opts.onEnd(c, ever); },
      onError: () => { c.done = true; host.classList.remove("media-ok", "has-media", "has-trailer"); opts.onEnd && opts.onEnd(c, false); },
    });
  } catch (err) { console.warn("trailer", err); return null; }
  box._trailer = c; host._media = c; TRAILER_CTLS.add(c);
  host.classList.add("has-trailer");   // pause / sound buttons show as soon as a trailer exists (and stay while it's paused)
  if (c.held) setPP(host, true);
  return c;
}
function setPP(host, paused) {
  host?.querySelectorAll(".pp-toggle").forEach((b) => { b.dataset.paused = paused ? "1" : "0"; b.innerHTML = paused ? I.play : I.pause; b.title = paused ? "Play" : "Pause"; });
}
function resetPP(host) { if (!host?._hold) setPP(host, false); }
function killTrailers(scope = document) { for (const c of [...TRAILER_CTLS]) if (scope === document || scope.contains(c.box)) c.destroy(); }
function skeletonRows(n = 3) {
  const w = h(`<div class="sk-wrap"></div>`);
  for (let i = 0; i < n; i++) w.append(h(`<section class="row skeleton"><div class="row-head"><div class="sk-title"></div></div><div class="track">${'<div class="card sk"></div>'.repeat(7)}</div></section>`));
  return w;
}
function keyBanner(err = "") {
  const el = h(`<div class="key-banner">
    <div><h3>✨ Fill ${esc(BRAND)} with every film &amp; show</h3>
    <p>Paste a free TMDB API key and every page fills up with posters, trailers, cast and episode lists. Titles you own play; everything else you can browse, save to My List and add your file to later.
    Get one at <b>themoviedb.org</b> → Settings → API (free, takes a minute).</p>
    <p class="key-err" ${err ? "" : "hidden"}>⚠️ ${esc(err)}</p></div>
    <form><input name="k" placeholder="Paste the API Key or the API Read Access Token" autocomplete="off"><button class="btn btn-accent">Connect</button></form></div>`);
  el.querySelector("form").onsubmit = async (e) => {
    e.preventDefault();
    const btn = e.target.querySelector("button"), errEl = el.querySelector(".key-err");
    btn.disabled = true; btn.textContent = "Checking…";
    try {
      await api("/api/config", { tmdb_api_key: e.target.k.value });
      for (const k in CAT_ROWS) delete CAT_ROWS[k];
      DETAILS.clear(); NO_KEY = false;
      await loadLibrary();
      toast("Connected to TMDB 🎬");
      renderedHash = null; renderPage(location.hash || "#/");
    } catch (err) {
      errEl.hidden = false; errEl.textContent = "⚠️ " + err.message;
      btn.disabled = false; btn.textContent = "Connect";
    }
  };
  return el;
}
const tmdbFooter = () => h(`<footer class="foot">Film &amp; TV details and artwork from TMDB. This product uses the TMDB API but is not endorsed or certified by TMDB.</footer>`);
async function ensureLocal(t) {
  if (!t.catalog) return t.id;
  return (await api("/api/titles", { type: t.type, tmdb_id: t.tmdbId })).id;
}
async function openEditor(t) {
  try {
    const id = await ensureLocal(t);
    if (t.catalog || !BYID.has(id)) await loadLibrary();
    const local = BYID.get(id);
    if (!local) return toast("Couldn't find that title");
    titleEditor(local);
  } catch (e) { toast(e.message); }
}
async function editTitle(t) {
  try {
    const id = await ensureLocal(t);
    await loadLibrary();
    closeModal(true);
    location.hash = "#/manage?tab=library&edit=" + encodeURIComponent(id);
  } catch (e) { toast(e.message); }
}
function addFileFlow(t, btn) {
  if (t.type === "show") {
    ensureLocal(t).then(async (id) => { await loadLibrary(); closeModal(true); location.hash = "#/manage?tab=show&show=" + encodeURIComponent(id); }).catch((e) => toast(e.message));
    return;
  }
  const input = document.createElement("input");
  input.type = "file"; input.accept = VIDEO_ACCEPT;
  input.onchange = async () => {
    const f = input.files[0]; if (!f) return;
    const orig = btn.innerHTML;
    try {
      btn.disabled = true;
      const id = await ensureLocal(t);
      await uploadFile(f, { id, role: "video" }, (p) => (btn.innerHTML = `${I.upload} Uploading ${Math.round(p * 100)}%`));
      btn.innerHTML = "Finishing…";
      await loadLibrary();
      toast(`“${t.title}” is ready to watch 🎉`);
      const local = BYID.get(id) || OWNED.get(ownedKey(t));
      await redrawInPlace();
      if (local) openModal(local, true);
    } catch (e) { toast(e.message); btn.disabled = false; btn.innerHTML = orig; }
  };
  input.click();
}

/* ---------------------------------------------------------------- filters (every tab) */
const GENRES = ["Action", "Adventure", "Animation", "Anime", "Comedy", "Crime", "Documentary", "Drama", "Family", "Fantasy",
  "History", "Horror", "Kids", "Music", "Mystery", "Reality", "Romance", "Sci-Fi", "Thriller", "War", "Western"];
const GENRE_RULES = [["action", "Action"], ["adventure", "Adventure"], ["animat", "Animation"], ["anime", "Anime"], ["comed", "Comedy"],
  ["crime", "Crime"], ["docu", "Documentary"], ["drama", "Drama"], ["family", "Family"], ["fantasy", "Fantasy"], ["histor", "History"],
  ["horror", "Horror"], ["kids", "Kids"], ["music", "Music"], ["myster", "Mystery"], ["reality", "Reality"], ["romance", "Romance"],
  ["romantic", "Romance"], ["sci", "Sci-Fi"], ["thrill", "Thriller"], ["war", "War"], ["western", "Western"]];
function unifyGenres(list) {
  const out = new Set();
  for (const g of list || []) { const l = String(g).toLowerCase(); for (const [k, v] of GENRE_RULES) if (l.includes(k)) out.add(v); }
  return out;
}
const FILTERS = {};
/* "Available" chip — three modes, remembered in prefs (STATE.prefs.availMode), kept when Home/logo resets filters:
   all = normal browsing · have = only your library titles (rows like normal) · rec = your titles + recommendations,
   in themed rows (Home/Shows/Movies; elsewhere it behaves like "have"). f.avail mirrors it ("have" when not all). */
const AVAIL_MODES = ["all", "have", "rec"];
const AVAIL_LABEL = { all: "All", have: "Available", rec: "Available + Recommended" };
const availMode = () => (AVAIL_MODES.includes(STATE.prefs?.availMode) ? STATE.prefs.availMode : "all");
function setAvailMode(m) {
  STATE.prefs = { ...(STATE.prefs || {}), availMode: m };
  queueState({ prefs: { availMode: m } });
  for (const k of Object.keys(FILTERS)) if (FILTERS[k].avail !== "not") FILTERS[k].avail = m === "all" ? "all" : "have";
}
const blankFilter = () => ({ avail: availMode() === "all" ? "all" : "have", type: "all", genres: [], exclude: [], franchise: "", sort: "popular", ...(window.NimbusFilters?.blank() || {}) });
const getFilter = (page) => FILTERS[page] || (FILTERS[page] = blankFilter());
const filterActive = (f) => f.avail === "not" || f.type !== "all" || f.genres.length > 0 || f.exclude.length > 0 || !!f.franchise || f.sort !== "popular" || !!window.NimbusFilters?.active(f);
let FRANCHISES = [];
const franchisesReady = Promise.resolve(window.NimbusAccount && window.NimbusAccount.gated).then(() => fetch("/api/franchises")).then((r) => r.json()).then((j) => (FRANCHISES = j.franchises || [])).catch(() => []);
const frNames = () => store.get("frNames", {});
const franchiseName = (k) => FRANCHISES.find((x) => x.key === k)?.name || frNames()[k] || k;
function rememberFranchise(key, name) {
  store.set("frNames", { ...frNames(), [key]: name });
  store.set("frRecent", [{ key, name }, ...store.get("frRecent", []).filter((x) => x.key !== key)].slice(0, 6));
}
/** franchise popover body: search box (built-ins + live TMDB collections/studios/topics), recents, popular */
function franchisePicker(current, onPick) {
  const el = h(`<div class="frp">
    <label class="frp-search">${I.search}<input type="search" placeholder="Search franchises and studios" autocomplete="off" spellcheck="false" aria-label="Search franchises"></label>
    <div class="frp-list"></div></div>`);
  const input = el.querySelector("input"), list = el.querySelector(".frp-list");
  let timer = null, ctl = null, seq = 0, remote = null, loading = false;
  const item = (x, sub) => {
    const on = current() === x.key;
    return `<button type="button" class="frp-item${on ? " on" : ""}" data-pick="${esc(x.key)}" data-name="${esc(x.name)}">
      ${x.img ? `<img src="${esc(x.img)}" alt="" loading="lazy">` : `<span class="frp-ic">${FICON.film}</span>`}
      <span class="frp-name">${esc(x.name)}</span>${sub ? `<span class="frp-kind">${esc(sub)}</span>` : ""}${on ? `<span class="frp-check">${I.check}</span>` : ""}</button>`;
  };
  const draw = () => {
    const q = input.value.trim().toLowerCase();
    const recent = store.get("frRecent", []);
    let html = "";
    if (!q) {
      if (recent.length) html += `<div class="frp-head">Recently used</div><div class="frp-grid">${recent.map((x) => item(x)).join("")}</div>`;
      html += `<div class="frp-head">Popular</div>` + (FRANCHISES.length ? `<div class="frp-grid">${FRANCHISES.map((x) => item(x)).join("")}</div>` : `<div class="frp-loading"><span class="dot-spin"></span>Loading…</div>`);
    } else {
      const pool = [...recent.filter((x) => !FRANCHISES.some((f) => f.key === x.key)), ...FRANCHISES];
      const local = pool.filter((x) => x.name.toLowerCase().includes(q));
      if (local.length) html += `<div class="frp-head">Suggestions</div><div class="frp-grid">${local.map((x) => item(x)).join("")}</div>`;
      if (q.length < 2) { if (!local.length) html += `<p class="frp-empty">Keep typing to search…</p>`; }
      else if (loading) html += `<div class="frp-head">From TMDB</div><div class="frp-loading"><span class="dot-spin"></span>Searching…</div>`;
      else if (remote) {
        const more = remote.filter((x) => !local.some((l) => l.key === x.key));
        if (more.length) html += `<div class="frp-head">From TMDB</div><div class="frp-grid wide">${more.map((x) => item(x, x.kind)).join("")}</div>`;
        else if (!local.length) html += `<p class="frp-empty">No franchises found</p>`;
      }
    }
    list.innerHTML = html;
  };
  input.addEventListener("input", () => {
    clearTimeout(timer); ctl?.abort(); remote = null;
    const q = input.value.trim();
    const my = ++seq;
    loading = q.length >= 2;
    draw();
    if (!loading) return;
    timer = setTimeout(async () => {
      ctl = new AbortController();
      let res = [];
      try { res = (await (await fetch("/api/franchises/search?q=" + encodeURIComponent(q), { signal: ctl.signal })).json()).results || []; }
      catch (e) { if (e.name === "AbortError") return; }
      if (my !== seq) return;
      remote = res; loading = false; draw();
    }, 320);
  });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); list.querySelector("[data-pick]")?.click(); } });
  list.addEventListener("click", (e) => {
    const b = e.target.closest("[data-pick]"); if (!b) return;
    e.stopPropagation();
    rememberFranchise(b.dataset.pick, b.dataset.name);
    onPick(b.dataset.pick, b.dataset.name);
  });
  el.refresh = draw;
  el.focusSearch = () => setTimeout(() => input.focus({ preventScroll: true }), 60);
  draw();
  return el;
}
function matchLocal(t, f, kind) {
  const type = kind || f.type;
  if (type !== "all" && t.type !== type) return false;
  if (f.avail === "have" && !t.available) return false;
  if (f.avail === "not" && t.available) return false;
  if (f.genres.length || f.exclude.length) {
    const u = unifyGenres(t.genres);
    if (!f.genres.every((g) => u.has(g) || (g === "Anime" && u.has("Animation")))) return false;
    if (f.exclude.some((g) => u.has(g))) return false;
  }
  if (window.NimbusFilters && !NimbusFilters.match(t, f)) return false;   // age rating, year, length… (filters.js)
  return true;
}
function sortLocal(list, sort) {
  const plays = STATE.plays;
  const by = { rated: (a, b) => (b.rating || 0) - (a.rating || 0), new: (a, b) => (b.year || 0) - (a.year || 0),
    az: (a, b) => a.title.localeCompare(b.title), popular: (a, b) => (plays[b.id] || 0) - (plays[a.id] || 0) || (b.added || 0) - (a.added || 0) };
  return list.sort(by[sort] || by.popular);
}
function filterBar(page, { avail = true, type = true, sort = true, franchise = true } = {}, onChange) {
  const f = getFilter(page);
  const bar = h(`<div class="filter-wrap"><div class="filter-bar">
    ${avail ? `<button class="fb-btn avail-chip" data-a="avail" aria-live="polite"><i class="ac-dot"></i><span class="ac-label"></span></button>` : ""}
    ${type ? `<div class="seg" data-k="type"><button data-v="all">Films &amp; Series</button><button data-v="movie">Films</button><button data-v="show">Series</button></div>` : ""}
    <button class="fb-btn" data-a="genres">Genres <span class="fb-count"></span>${I.down}</button>
    ${franchise ? `<button class="fb-btn" data-a="franchise"><span class="fb-fr-label">Franchise</span>${I.down}</button>` : ""}
    ${sort ? `<label class="fb-sort">Sort <select data-k="sort"><option value="popular">Popular</option><option value="rated">Top rated</option><option value="new">Newest</option><option value="az">A–Z</option></select></label>` : ""}
    <button class="fb-clear" data-a="clear">Clear filters</button>
  </div>
  <div class="fb-panel genre-pop" data-panel="genres"><p class="fb-hint">Tap once to include, twice to exclude.</p>${GENRES.map((g) => `<button data-g="${g}"><i class="gi"></i>${g}</button>`).join("")}</div>
  ${franchise ? `<div class="fb-panel fr-pop" data-panel="franchise"></div>` : ""}</div>`);
  let picker = null;
  const fillFranchises = () => {
    const pop = bar.querySelector(".fr-pop"); if (!pop) return;
    if (!picker) {
      picker = franchisePicker(() => f.franchise, (key) => { f.franchise = f.franchise === key ? "" : key; openPanel("franchise"); sync(); onChange(); });
      pop.append(picker);
    }
    picker.refresh();
    sync();
  };
  const sync = () => {
    bar.querySelectorAll(".seg").forEach((sg) => sg.querySelectorAll("button").forEach((b) => b.classList.toggle("on", f[sg.dataset.k] === b.dataset.v)));
    bar.querySelectorAll("[data-g]").forEach((b) => {
      const st = f.genres.includes(b.dataset.g) ? "inc" : f.exclude.includes(b.dataset.g) ? "exc" : "";
      b.classList.toggle("on", st === "inc"); b.classList.toggle("exc", st === "exc");
      b.querySelector(".gi").textContent = st === "inc" ? "✓" : st === "exc" ? "✕" : "";
      b.title = st === "inc" ? "Included — tap to exclude" : st === "exc" ? "Excluded — tap to clear" : "Tap to include";
    });
    const n = f.genres.length + f.exclude.length;
    bar.querySelector(".fb-count").textContent = n ? `· ${n}` : "";
    bar.querySelector('[data-a="genres"]').classList.toggle("on", n > 0);
    bar.querySelectorAll("[data-fr]").forEach((b) => b.classList.toggle("on", f.franchise === b.dataset.fr));
    const frBtn = bar.querySelector('[data-a="franchise"]');
    if (frBtn) { frBtn.classList.toggle("on", !!f.franchise); frBtn.querySelector(".fb-fr-label").textContent = f.franchise ? franchiseName(f.franchise) : "Franchise"; }
    picker?.refresh();
    const sel = bar.querySelector("select"); if (sel) sel.value = f.sort;
    bar.querySelector(".fb-clear").classList.toggle("show", filterActive(f));
    const ac = bar.querySelector(".avail-chip");
    if (ac) {
      const m = availMode(), next = AVAIL_MODES[(AVAIL_MODES.indexOf(m) + 1) % AVAIL_MODES.length];
      ac.dataset.mode = m; ac.querySelector(".ac-label").textContent = AVAIL_LABEL[m];
      ac.classList.toggle("on", m !== "all");
      ac.title = `Showing: ${AVAIL_LABEL[m]} — tap for ${AVAIL_LABEL[next]}`;
    }
    bar._fx?.();   // extra filters (filters.js)
  };
  const openPanel = (name) => {
    const cur = bar.dataset.open === name;
    bar.dataset.open = cur ? "" : name;
    bar.querySelectorAll(".fb-panel").forEach((pn) => pn.classList.toggle("open", !cur && pn.dataset.panel === name));
    bar.querySelectorAll("[data-a=genres], [data-a=franchise]").forEach((b) => b.classList.toggle("expanded", !cur && b.dataset.a === name));
    if (!cur && name === "franchise" && picker) { picker.refresh(); picker.focusSearch(); }
  };
  // the franchise popover closes on an outside click or Escape
  const outside = (e) => { if (!bar.isConnected) return document.removeEventListener("pointerdown", outside, true); if (bar.dataset.open === "franchise" && !bar.contains(e.target)) openPanel("franchise"); };
  document.addEventListener("pointerdown", outside, true);
  bar.addEventListener("keydown", (e) => { if (e.key === "Escape" && bar.dataset.open === "franchise") { e.stopPropagation(); openPanel("franchise"); } });
  bar.addEventListener("click", (e) => {
    const sb = e.target.closest(".seg button"), gb = e.target.closest("[data-g]"), fb = e.target.closest("[data-fr]"), a = e.target.closest("[data-a]")?.dataset.a;
    if (sb) { f[sb.parentElement.dataset.k] = sb.dataset.v; sync(); onChange(); }
    if (gb) {
      const g = gb.dataset.g;
      if (f.genres.includes(g)) { f.genres = f.genres.filter((x) => x !== g); f.exclude = [...f.exclude, g]; }
      else if (f.exclude.includes(g)) f.exclude = f.exclude.filter((x) => x !== g);
      else f.genres = [...f.genres, g];
      sync(); onChange();
    }
    if (fb) { f.franchise = f.franchise === fb.dataset.fr ? "" : fb.dataset.fr; sync(); onChange(); }
    if (a === "genres" || a === "franchise") openPanel(a);
    if (a === "avail") { setAvailMode(AVAIL_MODES[(AVAIL_MODES.indexOf(availMode()) + 1) % AVAIL_MODES.length]); sync(); onChange(); }
    if (a === "clear") { Object.assign(f, blankFilter()); bar.dataset.open = ""; bar.querySelectorAll(".fb-panel.open, .expanded").forEach((x) => x.classList.remove("open", "expanded")); sync(); onChange(); }
  });
  const sel = bar.querySelector("select"); if (sel) sel.onchange = (e) => { f.sort = e.target.value; sync(); onChange(); };
  fillFranchises();
  if (!FRANCHISES.length) franchisesReady.then(fillFranchises);
  window.NimbusFilters?.mount(bar, f, sync, onChange);
  sync();
  return bar;
}
async function fetchJSON(url, ms = 25000) {
  const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), ms);
  try { const r = await fetch(url, { signal: ctl.signal }); return await r.json(); } finally { clearTimeout(timer); }
}
/** grid that keeps loading pages as you scroll (until the source runs out) */
function infiniteGrid(body, { url, grid, seen = new Set(), keep = () => true, onEnd } = {}) {
  const g = grid || h(`<div class="grid"></div>`);
  if (!g.isConnected) body.append(g);
  const foot = h(`<div class="inf-foot"><div class="spinner"></div></div>`);
  body.append(foot);
  let page = 0, busy = false, done = false, empties = 0;
  const add = (list) => list.forEach((t) => { t = resolve(t); if (t && !seen.has(t.id) && keep(t)) { seen.add(t.id); g.append(tileEl(t, { mark: true })); } });
  const near = () => foot.getBoundingClientRect().top < innerHeight + 1400;
  const finish = (msg) => { done = true; io.disconnect(); foot.innerHTML = msg ? `<p class="inf-end">${msg}</p>` : ""; onEnd && onEnd(seen.size); };
  const load = async () => {
    if (busy || done || !document.body.contains(foot)) return;
    busy = true;
    foot.innerHTML = `<div class="spinner"></div>`;
    let j = null;
    for (let attempt = 0; attempt < 2 && !j; attempt++) {
      try { j = await fetchJSON(url(page + 1)); if (j.error && j.error !== "no_key") { j = null; throw 0; } }
      catch { j = null; if (attempt === 0) await sleep(700); }
    }
    busy = false;
    if (!document.body.contains(foot)) return;
    if (!j) {
      foot.innerHTML = `<button class="pill-btn">Couldn't load more — tap to retry</button>`;
      foot.querySelector("button").onclick = load;
      return;
    }
    if (j.error === "no_key") { if (CAN_ADMIN && !body.querySelector(".key-banner")) body.prepend(keyBanner()); return finish(""); }
    page++;
    add(j.results || []);
    empties = (j.results || []).length ? 0 : empties + 1;
    if ((page >= (j.total_pages || 1) && !j.more) || (!(j.results || []).length && (!j.more || empties > 4))) return finish(seen.size ? "That's everything 🎬" : "");
    foot.innerHTML = "";
    requestAnimationFrame(() => { if (near()) load(); });   // keep going if the page still isn't full
  };
  const io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) load(); }, { rootMargin: "0px 0px 1400px 0px" });
  io.observe(foot);
  load();
  return { g, seen };
}
/** grid of everything matching the filters: your titles first, then the TMDB catalogue (infinite) */
async function filteredGrid(body, f, { kind = null, source = "all" } = {}) {
  const g = h(`<div class="grid"></div>`), seen = new Set();
  body.append(g);
  const filmsOnly = kind === "movie" || f.type === "movie";
  const onlySeriesStatus = (f.status || []).length > 0 && (f.status || []).every((s) => s === "ongoing" || s === "ended");
  const empty = h(`<div class="empty-filter"><p>${filmsOnly && onlySeriesStatus ? `No films match — ${(f.status || []).includes("ongoing") ? "“Ongoing”" : "“Ended”"} applies to series.` : "Nothing matches those filters."}</p><button class="pill-btn" data-clear>Clear filters</button></div>`);
  empty.querySelector("[data-clear]").onclick = () => body.closest(".rows")?.querySelector('.filter-bar [data-a="clear"]')?.click();
  const base = source === "list" ? myListTitles() : source === "library" ? AVAIL() : LIB.filter((t) => t.available || f.avail === "not");
  let local = sortLocal(base.filter((t) => matchLocal(t, f, kind)), f.sort);
  if (window.NimbusFilters) local = await NimbusFilters.refineLocal(local, f);   // sub-genres, language, score… (server)
  if (f.franchise && local.length && ONLINE) {
    const ids = local.filter((t) => t.tmdbId).map((t) => `${t.type}:${t.tmdbId}`);
    let ok = [];
    try { if (ids.length) ok = (await fetchJSON(`/api/catalog/franchise-match?key=${encodeURIComponent(f.franchise)}&ids=${encodeURIComponent(ids.join(","))}`)).ids || []; } catch {}
    local = local.filter((t) => t.tmdbId && ok.includes(`${t.type}:${t.tmdbId}`));
  }
  if (!document.body.contains(g)) return;
  local.forEach((t) => { if (!seen.has(t.id)) { seen.add(t.id); g.append(tileEl(t, { mark: true })); } });
  const useCatalog = ONLINE && source === "all" && f.avail !== "have" && !f.onDisk;   // "Downloaded (on this device)" is library-only
  if (!useCatalog) { if (!seen.size) body.append(empty); return; }
  const type = kind || f.type;
  const q = (p) => `/api/catalog/filter?type=${type}&genres=${encodeURIComponent(f.genres.join(","))}&exclude=${encodeURIComponent(f.exclude.join(","))}&franchise=${encodeURIComponent(f.franchise)}&sort=${f.sort}${window.NimbusFilters?.query(f) || ""}&page=${p}`;
  infiniteGrid(body, { url: q, grid: g, seen, keep: (t) => (f.avail !== "not" || !t.available) && matchLocal(t, { ...f, avail: "all", type: "all" }, null), onEnd: (n) => { if (!n) body.append(empty); } });
}
/** Home: one compact "Browse by franchise" control that opens the franchise popover */
function franchiseRow(page) {
  const el = h(`<section class="row fr-row"><div class="fr-control">
    <button class="fb-btn fr-home-btn" type="button">${FICON.film}<span>Browse by franchise</span>${I.down}</button>
    <div class="frp-pop"></div></div></section>`);
  const ctl = el.querySelector(".fr-control"), btn = el.querySelector("button");
  const close = () => { ctl.classList.remove("open"); document.removeEventListener("pointerdown", outside, true); };
  const outside = (e) => { if (!ctl.contains(e.target)) close(); };
  const picker = franchisePicker(() => getFilter(page).franchise, (key) => apply(key));
  el.querySelector(".frp-pop").append(picker);
  if (!FRANCHISES.length) franchisesReady.then(() => picker.refresh());
  btn.onclick = () => {
    if (ctl.classList.toggle("open")) { picker.refresh(); picker.focusSearch(); document.addEventListener("pointerdown", outside, true); }
    else close();
  };
  ctl.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); btn.focus(); } });
  const apply = async (key) => {
    close();
    Object.assign(getFilter(page), { franchise: key });
    renderedHash = null;
    await renderPage(location.hash || "#/");
    const bar = $(".filter-wrap");
    if (bar) scrollTo({ top: bar.getBoundingClientRect().top + scrollY - 100, behavior: "smooth" });
  };
  return el;
}
/** "View more" page for one catalogue row: infinite grid with light filters */
function renderLocalGrid(app, id) {
  const spec = LOCAL_GRIDS.get(id);
  if (!spec) { location.replace("#/"); return; }   // reloaded on a grid whose row no longer exists in memory
  const wrap = h(`<div class="rows page-top fade-in local-grid">
    <div class="browse-top"><button class="round-btn back-btn" title="Back">${I.left}</button><h1 class="page-title">${esc(spec.title)}</h1></div></div>`);
  wrap.querySelector(".back-btn").onclick = () => (history.length > 1 ? history.back() : (location.hash = "#/"));
  const body = h(`<div class="page-body"></div>`);
  // the row already reflects the Available mode (and its Recommended top-ups), so the grid starts from everything in it
  const f = spec.filters ? (FILTERS["local:" + id] || (FILTERS["local:" + id] = { ...blankFilter(), avail: "all" })) : null;
  const fill = () => {
    body.innerHTML = "";
    const g = h(`<div class="grid${spec.gridClass ? " " + spec.gridClass : ""}"></div>`);
    body.append(g);
    const seen = new Set();
    let i = 0;
    const add = (list) => list.forEach((it) => {
      const t = resolve(it.t || it);
      if (!t || seen.has(t.id)) return;
      seen.add(t.id);
      if (f && !matchLocal(t, f, null)) { i++; return; }
      g.append(spec.tile(it, i++));
    });
    add(spec.items());
    const lm = spec.loadMore, start = lm && lm.from();
    const empty = () => { if (!g.children.length) body.append(h(`<div class="empty-filter"><p>${f ? "Nothing here matches those filters." : "Nothing here yet."}</p></div>`)); };
    if (!start) return empty();
    const foot = h(`<div class="inf-foot"><div class="spinner"></div></div>`);
    body.append(foot);
    let page = start, busy = false, done = false;
    const load = async () => {
      if (busy || done || !foot.isConnected) return;
      busy = true;
      let r = null;
      try { r = await lm.fn(page); } catch { r = null; }
      busy = false;
      if (!foot.isConnected) return;
      if (!r) { foot.innerHTML = `<button class="pill-btn">Couldn't load more — tap to retry</button>`; foot.querySelector("button").onclick = load; return; }
      add(r.items || []); page++;
      if (r.end || !(r.items || []).length && page > start + 3) { done = true; io.disconnect(); foot.innerHTML = g.children.length ? `<p class="inf-end">That's everything 🎬</p>` : ""; empty(); return; }
      foot.innerHTML = "";
      requestAnimationFrame(() => { if (foot.getBoundingClientRect().top < innerHeight + 1400) load(); });
    };
    const io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) load(); }, { rootMargin: "0px 0px 1400px 0px" });
    io.observe(foot);
    load();
  };
  if (f) wrap.append(filterBar("local:" + id, { avail: false, sort: false, franchise: false }, fill));
  wrap.append(body);
  app.append(wrap);
  fill();
}
function renderRowPage(app, params) {
  if (params.get("local")) return renderLocalGrid(app, params.get("local"));
  const key = params.get("row") || "";
  const known = Object.values(CAT_ROWS).flat().find((r) => r.key === key);
  const wrap = h(`<div class="rows page-top fade-in">
    <div class="browse-top"><button class="round-btn back-btn" title="Back">${I.left}</button><h1 class="page-title">${esc(known?.title || "")}</h1></div></div>`);
  wrap.querySelector(".back-btn").onclick = () => (history.length > 1 ? history.back() : (location.hash = "#/"));
  const f = getFilter("row:" + key);
  const body = h(`<div class="page-body"></div>`);
  const fill = () => {
    body.innerHTML = "";
    infiniteGrid(body, {
      url: (p) => `/api/catalog/row?key=${encodeURIComponent(key)}&page=${p}`,
      keep: (t) => matchLocal(t, f, null),
      onEnd: (n) => { if (!n) body.append(h(`<div class="empty-filter"><p>Nothing here matches those filters.</p></div>`)); },
    });
  };
  wrap.append(filterBar("row:" + key, { sort: false, franchise: false }, fill), body);
  app.append(wrap);
  if (!known) fetchJSON(`/api/catalog/row?key=${encodeURIComponent(key)}&page=1`).then((j) => { wrap.querySelector(".page-title").textContent = j.title || "Browse"; }).catch(() => {});
  fill();
}
// pause/play for the hero and details trailers/previews. The button is there before anything starts:
// pause first = don't start; play = start right now.
document.addEventListener("click", (e) => {
  const b = e.target.closest?.(".pp-toggle"); if (!b) return;
  e.stopPropagation();
  const host = b.closest(".hero, #modal");
  if (!host) return;
  const wantPause = b.dataset.paused !== "1";
  setPP(host, wantPause);
  host._hold = wantPause;
  const v = [...host.querySelectorAll("video")].find((x) => x.classList.contains("on"));
  const c = host._media && !host._media.done ? host._media : null;
  if (wantPause) { v?.pause(); c?.hold(); clearTimeout(host._heroTimer); return; }
  if (v) v.play().catch(() => {});
  else if (c) c.play();
  else host._begin?.(true);
});
/** overlays (details, review, player) quietly pause the hero underneath and resume it afterwards */
function overlayPauseHero(on) {
  const host = $(".hero-card");
  if (!host) return;
  const v = [...host.querySelectorAll("video")].find((x) => x.classList.contains("on"));
  const c = host._media && !host._media.done ? host._media : null;
  if (on) {
    if (host._ovl) return;
    host._ovl = { v: v && !v.paused ? v : null, c: c && !c.held ? c : null };
    host._ovl.v?.pause(); host._ovl.c?.hold();
    host.classList.add("ovl-paused");
  } else {
    const o = host._ovl; host._ovl = null;
    host.classList.remove("ovl-paused");
    if (!o || host._hold) return;
    if (o.v) o.v.play().catch(() => {});
    if (o.c && !o.c.done) o.c.play();
  }
}
function ytCommand(f, func) { f.contentWindow?.postMessage(JSON.stringify({ event: "command", func, args: [] }), "*"); }

/* ---------------------------------------------------------------- ambient colour (Netflix tints the page around the hero with the art's colours)
   Five regions of the picture (corners + centre) each give a muted colour; CSS layers them as soft radial glows
   around the hero card, fading into #141414. While a trailer plays (YouTube can't be sampled) the palette drifts
   slowly between other stills of the same title. */
const AMB_FALLBACK = [28, 36, 52];   // cloud navy
function rgbToHsl(r, g, b) {
  const mx = Math.max(r, g, b) / 255, mn = Math.min(r, g, b) / 255, l = (mx + mn) / 2, d = mx - mn;
  let hh = 0; const s = d === 0 ? 0 : d / (1 - Math.abs(2 * l - 1));
  if (d) { const R = r / 255, G = g / 255, B = b / 255; hh = mx === R ? ((G - B) / d) % 6 : mx === G ? (B - R) / d + 2 : (R - G) / d + 4; hh = (hh * 60 + 360) % 360; }
  return [hh, s, l];
}
// keep the hue, mute it, and pin the brightness so white text always reads
const mutedHsl = (rgb, light, satCap = 0.34, satMul = 1) => { const [hh, s] = rgbToHsl(...rgb); return `hsl(${hh.toFixed(0)} ${(Math.min(s, satCap) * satMul * 100).toFixed(0)}% ${light}%)`; };
function ambientFrom(r, g, b) { return { peak: mutedHsl([r, g, b], 24, 0.32), low: mutedHsl([r, g, b], 11, 0.32, 0.8) }; }
function setAmbient(target, prefix, rgb) {
  const a = ambientFrom(...rgb);
  target.style.setProperty(prefix, a.peak);
  target.style.setProperty(prefix + "-low", a.low);
}
// region lightness: top corners glow brightest (behind the nav), centre a touch darker, bottom corners darkest
const AMB_REGION_L = [26, 26, 22, 17, 17];
function setPalette(target, prefix, pal) {
  if (window.NimbusTheme) pal = NimbusTheme.ambient(pal);   // colour scheme: banner / theme colours / plain (theme.js)
  if (!pal) pal = [AMB_FALLBACK, AMB_FALLBACK, AMB_FALLBACK, AMB_FALLBACK, AMB_FALLBACK];
  pal.forEach((rgb, i) => target.style.setProperty(`${prefix}${i + 1}`, mutedHsl(rgb, AMB_REGION_L[i], 0.38)));
  setAmbient(target, prefix, pal[2]);   // the centre colour stays available as the single tint (--amb / --mamb)
}
const CORS_OK = (u) => { try { const h = new URL(u, location.href); return h.origin === location.origin || /(^|\.)tmdb\.org$/.test(h.hostname); } catch { return false; } };
/* same-origin copy of a picture (the server's /img cache) so the canvas is never "tainted"; small size is plenty */
const sampleSrc = (u) => {
  if (!u) return null;
  const sm = isTmdbImg(u) ? u.replace(/\/(w\d+|original)\//, "/w300/") : u;
  return IMG_PROXY && /^https?:\/\//i.test(sm) && (isTmdbImg(sm) || isFanart(sm)) ? location.origin + "/img?u=" + encodeURIComponent(sm) : sm;
};
const PALETTES = new Map();   // picture url -> [5 rgb] (or null when it can't be read)
function samplePalette(src, cb) {
  if (!src) return cb(null);
  if (PALETTES.has(src)) return cb(PALETTES.get(src));
  const tryLoad = (url, fallback) => {
    if (!url || !(CORS_OK(url))) return fallback ? tryLoad(fallback, null) : (PALETTES.set(src, null), cb(null));
    const im = new Image();
    im.crossOrigin = "anonymous";
    im.decoding = "async";
    im.onload = () => {
      try {
        const W = 48, H = 27, c = document.createElement("canvas"); c.width = W; c.height = H;
        const x = c.getContext("2d", { willReadFrequently: true }); x.drawImage(im, 0, 0, W, H);
        const d = x.getImageData(0, 0, W, H).data;
        const regions = [[0, 0, 16, 10], [32, 0, 48, 10], [14, 8, 34, 19], [0, 17, 16, 27], [32, 17, 48, 27]];
        const pal = regions.map(([x0, y0, x1, y1]) => {
          let r = 0, g = 0, b = 0, n = 0;
          for (let y = y0; y < y1; y++) for (let xx = x0; xx < x1; xx++) {
            const i = (y * W + xx) * 4;
            const w = 1 + (Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2])) / 48;   // favour coloured pixels
            r += d[i] * w; g += d[i + 1] * w; b += d[i + 2] * w; n += w;
          }
          return [r / n, g / n, b / n];
        });
        PALETTES.set(src, pal); cb(pal);
      } catch { if (fallback) tryLoad(fallback, null); else { PALETTES.set(src, null); cb(null); } }
    };
    im.onerror = () => { if (fallback) tryLoad(fallback, null); else { PALETTES.set(src, null); cb(null); } };
    im.src = url;
  };
  const viaCache = sampleSrc(src), direct = isTmdbImg(src) ? src.replace(/\/(w\d+|original)\//, "/w300/") : src;
  tryLoad(viaCache, viaCache !== direct ? direct : null);
}
// single-colour sampler kept for callers that want one tint
function sampleColor(src, cb) { samplePalette(src, (pal) => cb(pal ? pal[2] : null)); }
let LAST_TINT_SRC = null;
window.reapplyAmbient = () => setTint(LAST_TINT_SRC);   // theme.js calls this when the colour scheme changes
function setTint(src, t) {
  LAST_TINT_SRC = src;
  const root = document.documentElement;
  if (!src) return setPalette(root, "--amb", null);
  samplePalette(src, (pal) => setPalette(root, "--amb", pal));
}
/* while the hero trailer is on screen, drift the page palette between other stills of the same title */
function ambientDrift(el, t) {
  clearInterval(el._drift);
  if (!t || !t.tmdbId) return;
  let i = 0, list = null;
  el._drift = setInterval(async () => {
    if (!document.body.contains(el)) return clearInterval(el._drift);
    if (!el.classList.contains("has-media") || document.hidden) {   // trailer paused / over: back to the hero picture's own colours
      if (el._drifted && el._heroSrc && !document.hidden) { el._drifted = false; setTint(el._heroSrc, t); }
      return;
    }
    if (!list) {
      try { const d = await catalogDetails(t.type, t.tmdbId); list = (d && Array.isArray(d.backdrops) ? d.backdrops : []).filter(Boolean); } catch { list = []; }
      if (el._heroSrc) list = [el._heroSrc, ...list.filter((u) => u !== el._heroSrc)];
    }
    if (list.length < 2) return;
    i = (i + 1) % list.length;
    samplePalette(list[i], (pal) => { if (pal && el.classList.contains("has-media") && document.body.contains(el)) { el._drifted = true; setPalette(document.documentElement, "--amb", pal); } });
  }, 7000);
}
/* ---------------------------------------------------------------- hero (inset rounded billboard) */
function heroMeta(t) {
  const bits = [t.type === "show" ? "Series" : "", (t.genres || [])[0], t.year, lengthLabel(t) !== "Series" ? lengthLabel(t) : ""].filter(Boolean).map(esc);
  if (certOf(t)) bits.push(ratingBadge(certOf(t), "", 24));
  return bits.join(`<i class="dot">•</i>`);
}
const CHIP_ICON = {
  new: '<svg viewBox="0 0 24 24"><path d="M4 14.5V9.5l11-5v15z" fill="currentColor" stroke="none"/><path d="M15 8.5c2 .6 3.5 2 3.5 3.5s-1.5 2.9-3.5 3.5M7 15l1.5 5h3l-1.3-4.6"/></svg>',
  play: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M10 8.5v7l6-3.5z" fill="currentColor" stroke="none"/></svg>',
  lib: '<svg viewBox="0 0 24 24"><path d="M5 19h14M12 4v11M7.5 10.5 12 15l4.5-4.5"/></svg>',
  like: '<svg viewBox="0 0 24 24"><path d="M7 10.5V20H4.5v-9.5zM7 10.5l4-6.5c1.4 0 2.3 1.1 2 2.5l-.7 3H18c1.2 0 2.1 1.1 1.9 2.3l-1.2 6.4c-.2 1-1 1.8-2 1.8H7"/></svg>',
  star: '<svg viewBox="0 0 24 24"><path d="m12 4 2.4 5 5.4.6-4 3.7 1.1 5.3L12 16l-4.9 2.6 1.1-5.3-4-3.7 5.4-.6z" fill="currentColor" stroke="none"/></svg>',
  list: '<svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
};
function heroChips(t) {
  const res = resumeInfo(t);
  const out = [];
  if (t.available && cardBadge(t).includes("New Episode")) out.push(["new", "New episode"]);
  else if (t.available && isNew(t)) out.push(["new", "Recently added"]);
  if (res && res.pct > 0) out.push(["play", "Continue watching"]);
  else if (t.available) out.push(["lib", "In your library"]);
  if (inList(t) && out.length < 2) out.push(["list", "In My List"]);
  const rated = window.NimbusRecs?.heroChip(t);
  if (rated && out.length < 2) out.push(["star", rated]);
  else if (!window.NimbusRecs && likes()[t.id] && out.length < 2) out.push(["like", "You liked this"]);
  if ((+t.rating || 0) >= 7.5 && out.length < 2) out.push(["star", "We think you'll love this!"]);
  if (!t.available && out.length < 2) out.push(["lib", "Not in your library"]);
  return out.slice(0, 2).map(([i, x]) => `<span class="hero-chip">${CHIP_ICON[i]}${esc(x)}</span>`).join("");
}
/* ---- hero choice: mostly what's popular right now, sometimes one of your own titles.
   One decision per page per page load (heroPick), so re-renders while browsing never swap the hero.
   ~72% "popular" (server /api/catalog/hero: trending, released, has a trailer and a hero still; the last answer is
   kept in localStorage so the hero shows instantly next time), ~28% "library" (titles you own that can get art).
   The last 10 heroes per profile are skipped so the same title doesn't keep coming back. */
const HERO_LIB_SHARE = 0.28;
const heroRecentKey = () => "heroRecent." + (PROFILE ? PROFILE.id : "_");
function heroRecent() { return store.get(heroRecentKey(), []); }
function heroRemember(id) {
  const r = heroRecent().filter((x) => x !== id);
  r.unshift(id);
  store.set(heroRecentKey(), r.slice(0, 10));
}
function heroPopCached(page) {
  const items = store.get("heroPool." + page, []);
  items.forEach((it) => { if (it && it.id && !CAT.has(it.id)) CAT.set(it.id, it); });
  return items.filter((it) => it && it.id && !isUnreleased(it));
}
let heroPopReq = {};
function heroPopFetch(page) {   // refreshes the cached pool; resolves to the fresh list ([] on failure)
  if (!ONLINE) return Promise.resolve([]);
  if (!heroPopReq[page]) {
    heroPopReq[page] = fetch("/api/catalog/hero?page=" + page).then((r) => r.json()).then((j) => {
      const items = (j.items || []).filter((it) => it && it.id && it.released !== false && (it.trailers || []).length);
      items.forEach((it) => CAT.set(it.id, it));
      if (items.length) store.set("heroPool." + page, items.map((it) => {
        const { id, tmdbId, type, title, year, description, genres, poster, backdrop, rating, catalog, available,
                hd, releaseDate, released, trailers, trailer, heroImage, heroImageHd, heroKind, heroLogo, logo,
                tags, ageRating, cardImage, cardImageKind, cardLogo } = it;
        return { id, tmdbId, type, title, year, description, genres, poster, backdrop, rating, catalog, available,
                 hd, releaseDate, released, trailers, trailer, heroImage, heroImageHd, heroKind, heroLogo, logo,
                 tags, ageRating, cardImage, cardImageKind, cardLogo };
      }));
      return items;
    }).catch(() => []).finally(() => { setTimeout(() => { delete heroPopReq[page]; }, 60000); });
  }
  return heroPopReq[page];
}
function heroLibPool(avail) {
  const pool = avail.filter((x) => !isUnreleased(resolve(x)));
  const good = pool.filter((x) => { const a = artOf(x); return a && (a.logo || a.cardImage) && a.backdropLarge; });
  const linked = pool.filter((x) => x.tmdbId || customArt(x) || localStill(x));
  return good.length ? good : linked.length ? linked : pool;
}
function heroPickFrom(list, recent) {
  if (!list.length) return null;
  const fresh = list.filter((x) => !recent.includes(x.id));
  const from = fresh.length ? fresh : list;
  // mild bias towards the top of the popular list: pick from the first 2/3 more often
  const i = Math.floor(Math.pow(Math.random(), 1.35) * from.length);
  return from[Math.min(i, from.length - 1)];
}
/** returns the chosen title synchronously when possible, else null and calls later(t) once the popular pool arrives */
function chooseHero(page, avail, later) {
  const prev = heroPick[page] && getAny(heroPick[page]);
  if (prev && !isUnreleased(prev)) return prev;
  const lib = heroLibPool(avail);
  const recent = heroRecent();
  const wantLib = !ONLINE || (lib.length && Math.random() < HERO_LIB_SHARE);
  const settle = (t) => { if (t) { heroPick[page] = t.id; heroRemember(t.id); } return t; };
  if (wantLib && lib.length) { heroPopFetch(page); return settle(heroPickFrom(lib, recent)); }
  const cached = heroPopCached(page);
  const fresh = heroPopFetch(page);
  if (cached.length) return settle(heroPickFrom(cached, recent));
  fresh.then((items) => {
    if (heroPick[page]) return;                     // something else already filled the slot
    const t = heroPickFrom(items, heroRecent()) || heroPickFrom(lib, heroRecent());
    if (t) later(settle(t));
  });
  return null;
}
function heroEl(pool, key) {
  pool = (pool || []).filter((x) => !isUnreleased(resolve(x)));
  if (!pool.length) return null;
  let t = getAny(heroPick[key]);
  if (!t || !pool.some((x) => x.id === t.id)) {
    const featured = pool.filter((x) => x.featured);
    // prefer titles we already know have a clean still + logo, then ones that can get art at all
    const good = pool.filter((x) => { const a = artOf(x); return a && a.logo && a.backdropLarge; });
    const linked = pool.filter((x) => x.tmdbId || customArt(x) || localStill(x));
    const choose = featured.length ? featured : good.length ? good : linked.length ? linked : pool;
    t = choose[Math.floor(Math.random() * choose.length)];
    heroPick[key] = t.id;
  }
  t = resolve(t);
  const res = resumeInfo(t);
  const local = !!previewSource(t);
  const mediaOk = local || (!!t.tmdbId && ONLINE);
  const el = h(`
    <section class="hero hero-card${mediaOk ? " media-ok" : ""}">
      <div class="hero-frame" style="--h:${hue(t.title || "x")}">
        <div class="hero-media"><video playsinline></video></div>
        <div class="hero-shade"></div>
        <div class="hero-brand"><span>${t.type === "show" ? "SERIES" : "FILM"}</span></div>
        <div class="hero-tr">
          <button class="round-btn pp-toggle" title="Pause">${I.pause}</button>
          <button class="round-btn mute-toggle" title="Sound">${muted() ? I.mute : I.vol}</button>
        </div>
        <div class="hero-info">
          <h1 class="hero-title"><span class="ht-text">${esc(t.title)}</span></h1>
          <div class="hero-meta">${heroMeta(t)}</div>
          <p class="hero-desc">${esc(t.description || "")}</p>
          <div class="hero-btns">
            ${t.available ? `<button class="btn btn-white" data-a="play">${I.play}${res && res.pct > 0 ? "Resume" : "Play"}</button>`
              : `<button class="btn btn-white" data-a="list">${inList(t) ? I.check : I.plus}My List</button>`}
            <button class="btn btn-grey" data-a="info">${I.info}More Info</button>
          </div>
        </div>
        <div class="hero-chips">${heroChips(t)}</div>
      </div>
    </section>`);
  const frame = el.querySelector(".hero-frame");
  paintArt(t, { host: frame, media: el.querySelector(".hero-media"), title: el.querySelector(".hero-title"), large: true, onImg: (src) => { el._heroSrc = src; setTint(src, t); } });
  ambientDrift(el, t);
  if (frame.classList.contains("art-pending") || !frame.classList.contains("has-img")) setTint(null, t);
  el.querySelector('[data-a="play"]')?.addEventListener("click", () => playTitle(t));
  el.querySelector('[data-a="list"]')?.addEventListener("click", (e) => { const b = e.currentTarget; listBtn(t, b, (on) => { b.innerHTML = (on ? I.check : I.plus) + "My List"; }); });
  el.querySelector('[data-a="info"]').onclick = () => openModal(t);
  frame.addEventListener("click", (e) => { if (e.target === e.currentTarget || e.target.closest(".hero-media, .hero-shade")) openModal(t); });
  const v = el.querySelector("video");
  const blocked = () => !document.body.contains(el) || $("#modalWrap").classList.contains("open") || $("#player").classList.contains("open") || document.body.classList.contains("gated");
  const begin = async (now) => {
    clearTimeout(el._heroTimer);
    if (el._hold && !now) return;
    if (blocked()) { if (el.isConnected) el._heroTimer = setTimeout(begin, 1200); return; }
    if (local) {
      el.classList.add("playing", "has-media"); resetPP(el);
      startPreview(v, previewSource(t), { maxSecs: 75, onEnd: () => el.classList.remove("playing", "has-media") });
      return;
    }
    if (!t.tmdbId || !ONLINE) return;
    const d = await catalogDetails(t.type, t.tmdbId);
    const keys = trailerKeys(d);
    if (!keys.length) { el.classList.remove("media-ok"); return; }
    if (blocked() || el._media) return;
    // loads straight away (hidden) and shows the moment YouTube reports it's playing
    addTrailer(el.querySelector(".hero-media"), keys, {
      maxSecs: TRAILER.heroMax, held: !!el._hold,
      onShow: () => el.classList.add("playing"),
      onEnd: () => el.classList.remove("playing"),
    });
  };
  el._begin = begin;
  if (t.tmdbId && ONLINE && !local) catalogDetails(t.type, t.tmdbId);   // warm the trailer list now
  el._heroTimer = setTimeout(begin, local ? 1500 : 30);
  new IntersectionObserver(([e]) => {
    if (!e.isIntersecting) { v.pause(); const had = !!el._media?.everShown; el.classList.remove("playing", "has-media"); if (had) el.classList.add("trailer-done"); v.classList.remove("on"); killTrailers(el); el._media = null; }
  }, { threshold: 0.3 }).observe(el);
  return el;
}
/* ---------------------------------------------------------------- pages */
function emptyState() {
  return h(`<section class="hero empty"><div class="empty-state fade-in">
    <h1>Your library is empty</h1>
    <p>Drop video files into <code>library/movies</code> or <code>library/shows</code>, or add them from the browser.</p>
    <a class="btn btn-accent" href="#/manage">${I.plus} Add your first title</a>
  </div></section>`);
}
function genreRows(pool, wrap) {
  const counts = {};
  pool.forEach((t) => t.genres.forEach((g) => (counts[g] = (counts[g] || 0) + 1)));
  Object.entries(counts).sort((a, b) => b[1] - a[1]).forEach(([g]) => {
    const r = rowEl(g, shuffleStable(pool.filter((t) => t.genres.includes(g)), g));
    r && wrap.append(r);
  });
}
function shuffleStable(arr, seed) {
  return [...arr].sort((a, b) => hue(seed + a.id) - hue(seed + b.id));
}
function renderBrowse(app, kind) {
  const page = kind === "show" ? "shows" : kind === "movie" ? "movies" : "home";
  const avail = AVAIL().filter((t) => !kind || t.type === kind);
  let rows;
  let holder = null;   // keeps the hero's space while its pick is still on the way, so the rows never jump down
  const placeHero = (el) => {   // the popular pool arrived after the page rendered: slot the hero in at the top
    if (!el || hero || !document.body.contains(rows)) return;
    hero = el;
    if (holder && holder.isConnected) { hero.classList.add("hero-arrive"); holder.replaceWith(hero); } else rows.before(hero);
    holder = null; rows.classList.remove("page-top"); rows.querySelector(".page-title")?.remove();
  };
  const first = chooseHero(page, avail, (t) => placeHero(heroEl([t], page)));
  let hero = first ? heroEl([first], page) : null;
  if (hero) app.append(hero);
  else if (ONLINE && TMDB) {   // a hero is expected: hold its place (given up after a while if nothing comes)
    holder = h(`<section class="hero hero-card hero-ph" aria-hidden="true"><div class="hero-frame"></div></section>`); app.append(holder);
    setTimeout(() => { if (holder && holder.isConnected && !hero) { holder.remove(); holder = null; if (document.body.contains(rows)) { rows.classList.add("page-top"); if (!rows.querySelector(".page-title")) rows.prepend(pageTitle()); } } }, 9000);
  }
  rows = h(`<div class="rows${hero || holder ? "" : " page-top"}"></div>`);
  app.append(rows);
  const f = getFilter(page);
  if (f.avail !== "not") f.avail = availMode() === "all" ? "all" : "have";   // prefs may have arrived after the filter was made
  const body = h(`<div class="page-body"></div>`);
  let token = 0;
  const fill = () => {
    const my = ++token;
    body.innerHTML = "";
    if (filterActive(f)) return filteredGrid(body, f, { kind });
    const add = (r) => r && body.append(r);
    add(rowEl(cwTitle(), continueItems().filter((x) => !kind || x.t.type === kind), { key: "continue" }));
    if (availMode() !== "all") return availableRows(body, page, kind, availMode(), () => my === token && document.body.contains(body));
    const anchor = h(`<i class="row-anchor-list"></i>`);
    if (kind) anchor.dataset.kind = kind;
    body.append(anchor);
    // lists appear on Home only when switched on in My List ("Show on Home") — lists.js
    (window.NimbusLists?.homeRows(kind) || []).forEach(add);
    const homeKeys = (STATE.lists || []).filter((l) => l.showOnHome).flatMap((l) => l.items.map((x) => x.key));
    if (homeKeys.length) resolveIds(homeKeys).then((n) => { if (n && my === token && document.body.contains(body)) refreshListRow(); });
    add(rowEl("Your Downloads", [...avail].sort((a, b) => b.added - a.added).slice(0, 30), { mark: true, loop: true, gridItems: () => [...avail].sort((a, b) => b.added - a.added) }));
    if (!ONLINE) { genreRows(avail, body); return; }
    const sk = skeletonRows(3);
    body.append(sk);
    loadCatalog(page).then((catRows) => {
      if (my !== token || !document.body.contains(body)) return;
      sk.remove();
      if (!catRows.length) {
        if ((NO_KEY || CAT_ERROR) && CAN_ADMIN && ONLINE) body.prepend(keyBanner(CAT_ERROR));
        genreRows(avail, body);
        if (!avail.length && !CAN_MANAGE && ONLINE) body.append(h(`<p class="search-empty">The catalogue isn't available right now.</p>`));
        return;
      }
      if (!hero) {   // the hero pool hasn't answered yet: fall back to the page's first row (released, has a still)
        setTimeout(() => {
          if (hero || heroPick[page] || !document.body.contains(rows)) return;
          const pool = catRows[0].items.slice(0, 8).filter((x) => x.backdrop && !isUnreleased(x));
          const t = heroPickFrom(pool.length ? pool : catRows[0].items, heroRecent());
          if (t) { heroPick[page] = t.id; heroRemember(t.id); placeHero(heroEl([t], page)); }
        }, 2500);
      }
      const onPage = new Set(catRows.flatMap((r) => r.items.map((x) => x.id)));   // lazy pages never repeat another row's titles
      catRows.forEach((r, i) => {
        add(rowEl(r.title, r.items.map(resolve), { numbered: r.numbered, mark: true, more: r.numbered ? null : r.key, loop: true,
          loadMore: r.numbered ? null : (p) => fetchJSON(`/api/catalog/row?key=${encodeURIComponent(r.key)}&page=${p}`).then((j) => {
            const res = j.results || [];
            res.forEach((it) => CAT.set(it.id, it));
            const fresh = res.filter((x) => !onPage.has(x.id) && !isUnreleased(x) === !j.comingSoon);
            fresh.forEach((x) => onPage.add(x.id));
            return { items: fresh.map(resolve), end: !res.length || p >= (j.total_pages || 1) };
          }) }));
        if (i === 2 && !kind && ONLINE) body.append(franchiseRow(page));
      });
      body.append(tmdbFooter());
    });
  };
  const pageTitle = () => h(`<h1 class="page-title">${kind === "show" ? "Shows" : kind === "movie" ? "Movies" : "Home"}</h1>`);
  if (!hero && !holder) rows.append(pageTitle());
  rows.append(filterBar(page, { avail: true, type: !kind }, fill), body);
  fill();
}
/* Home/Shows/Movies in the Available modes: themed rows (films + shows together) of your own titles; in
   "Available + Recommended" each row is topped up to ~18 with recommendations (GET /api/recs, falling back to the
   server's own picks), tagged "Recommended" with the reason on hover. A recommended title shows in at most 2 rows. */
const AV_ROWS = {};          // page|mode -> {at, sig, rows}
const AV_TTL = 10 * 60e3, AV_LEN = 18;
const avSig = () => [LIB.length, AVAIL().length, (STATE.lists || []).reduce((n, l) => n + (l.items?.length || 0), 0),
  Object.values(STATE.ratings || {}).join(","), Object.keys(likes() || {}).length, STATE.recsTick || 0].join("|");
const avBump = () => { STATE.recsTick = (STATE.recsTick || 0) + 1; };
// ratings (recs.js fires nimbus:rated), Not interested, and the Recommendations settings all rebuild the rows next visit
["nimbus:recs", "nimbus:recs-changed", "nimbus:ratings", "nimbus:rated"].forEach((ev) => { addEventListener(ev, avBump); document.addEventListener(ev, avBump); });
document.addEventListener("click", (e) => { if (e.target.closest?.('[data-a="notint"]')) avBump(); }, true);
document.addEventListener("change", (e) => { if (["ownTitlesPerRow", "ownRowsPerTitle", "wildcardShare", "freshness", "maturityMax", "includeAnime"].includes(e.target?.name) || e.target?.closest?.(".rc-genres, [data-recs-settings]")) avBump(); }, true);
async function availableRowsData(page, mode) {
  const k = page + "|" + mode, hit = AV_ROWS[k], sig = avSig();
  if (hit && hit.sig === sig && Date.now() - hit.at < AV_TTL) return hit.rows;
  const listKeys = (STATE.lists || []).flatMap((l) => (l.items || []).map((x) => x.key)).filter(Boolean);
  const j = await fetchJSON(`/api/catalog/available-rows?page=${page}&own=0&recommend=${mode === "rec" ? 1 : 0}${mode === "rec" && PROFILE ? `&p=${encodeURIComponent(PROFILE.id)}` : ""}&exclude=${encodeURIComponent(listKeys.slice(0, 300).join(","))}`, 45000);
  if (j.error) throw new Error(j.error);
  let rows = (j.rows || []).map((r) => ({ ...r, own: r.own.map((id) => getAny(id)).filter((t) => t && t.available) }));
  if (mode === "rec" && PROFILE) {
    // ask the recommender for each row's picks; any row it can't answer keeps the server's fill
    const used = new Map(), excl = new Set(listKeys);
    let ownCap = null;                       // recs setting "Your titles per row": "all" | 0..40 (comes back with each answer)
    LIB.forEach((t) => { const c = catId(t); if (c) excl.add(c); });
    const recFor = async (r) => {
      const want = AV_LEN;                   // the own-title cap is only known once recs answers, so ask for a full row
      if (!(r.recs || []).length) return null;
      const ex = [...excl, ...r.own.map((t) => catId(t)).filter(Boolean)];
      const lists = await Promise.all(r.recs.map((key) => fetchJSON(`/api/recs?p=${encodeURIComponent(PROFILE.id)}&row=${encodeURIComponent(key)}&count=${want + 4}&exclude=${encodeURIComponent(ex.slice(0, 400).join(","))}`, 20000)
        .then((x) => { if (x && x.ownTitlesPerRow != null) ownCap = x.ownTitlesPerRow; return x && !x.error && Array.isArray(x.items) ? x.items : null; }).catch(() => null)));
      if (lists.every((x) => !x)) return null;
      const out = [], pools = lists.map((x) => [...(x || [])]);
      while (pools.some((pl) => pl.length) && out.length < want * 2) for (const pl of pools) if (pl.length) out.push(pl.shift());
      return out;
    };
    const recs = await Promise.all(rows.map((r) => recFor(r).catch(() => null)));
    if (ownCap !== null && ownCap !== "all" && isFinite(+ownCap)) rows = rows.map((r) => ({ ...r, own: r.own.slice(0, Math.max(0, +ownCap)) }));
    rows = rows.map((r, i) => {
      const src = recs[i] ? [...recs[i], ...r.fill] : r.fill, fill = [], seen = new Set(r.own.map((t) => t.id));   // recs first; the server's picks top up a short row
      for (const it of src) {
        if (r.own.length + fill.length >= AV_LEN) break;
        if (!it || !it.id || seen.has(it.id) || excl.has(it.id) || (used.get(it.id) || 0) >= 2 || OWNED.get(ownedKey(it))) continue;
        seen.add(it.id); used.set(it.id, (used.get(it.id) || 0) + 1);
        CAT.set(it.id, { catalog: true, ...it });
        fill.push({ catalog: true, ...it, recommended: true, reason: it.reason || "Recommended for you" });
      }
      return { ...r, fill };
    }).filter((r) => r.own.length + r.fill.length >= 6);
  } else rows = rows.map((r) => ({ ...r, fill: mode === "rec" ? r.fill.map((it) => (CAT.set(it.id, { catalog: true, ...it }), { catalog: true, ...it })) : [] }))
    .filter((r) => r.own.length + r.fill.length >= (mode === "rec" ? 6 : 1));
  AV_ROWS[k] = { at: Date.now(), sig, rows };
  return rows;
}
/* "View more" on a recommended row never runs dry: after the row's own titles it pages through the row's catalogue
   sources (/api/catalog/row keeps going past a row's own pages — "more"), then what's trending. Titles already in the
   grid are skipped by the grid itself; a page that's all repeats is skipped here (up to 6 fetches per call). */
function endlessRecs(r) {
  const keys = [...new Set([...(r.recs || []), "trending-all"])];
  let ki = 0, pg = 1;
  const shown = new Set([...r.own, ...r.fill].map((t) => t.id));
  return async () => {
    for (let tries = 0; tries < 6 && ki < keys.length; tries++) {
      let j = null;
      try { j = await fetchJSON(`/api/catalog/row?key=${encodeURIComponent(keys[ki])}&page=${pg}`); } catch { return null; }   // null = "tap to retry"
      if (!j || j.error) { ki++; pg = 1; continue; }
      const res = (j.results || []).filter((x) => x && x.id && !isUnreleased(x));
      if ((pg >= (j.total_pages || 1) && !j.more) || !(j.results || []).length) { ki++; pg = 1; } else pg++;
      const fresh = res.filter((x) => !shown.has(x.id));
      fresh.forEach((x) => { shown.add(x.id); CAT.set(x.id, { catalog: true, ...x }); });
      if (fresh.length) return { items: fresh.map((x) => resolve(x) || x), end: false };
    }
    return { items: [], end: ki >= keys.length };
  };
}
function availableRows(body, page, kind, mode, alive) {
  const avail = AVAIL().filter((t) => !kind || t.type === kind);
  const add = (r) => r && body.append(r);
  const note = h(`<p class="avail-note">${mode === "rec" ? "Your titles, topped up with recommendations" : "Only titles in your library"} · <button class="link-btn" data-a="avail-all">Show everything</button></p>`);
  note.querySelector("button").onclick = () => { setAvailMode("all"); renderedHash = null; route(true); };
  body.append(note);
  add(rowEl("Recently Added", [...avail].sort((a, b) => b.added - a.added).slice(0, 30), { mark: true, loop: true, gridItems: () => [...avail].sort((a, b) => b.added - a.added) }));
  if (!ONLINE) { genreRows(avail, body); return; }
  const sk = skeletonRows(3);
  body.append(sk);
  const wrap = h(`<div class="av-rows"></div>`);
  const draw = (rows) => {
    wrap.replaceChildren(...rows.map((r) => rowEl(r.title, [...r.own, ...r.fill], { key: "av-" + r.key, mark: true, loop: true,
      gridMore: mode === "rec" ? endlessRecs(r) : null })).filter(Boolean));
  };
  availableRowsData(page, mode).then((rows) => {
    if (!alive()) return;
    sk.remove();
    if (!rows.length) { genreRows(avail, body); return; }
    body.append(wrap); draw(rows);
    if (mode === "rec") body.append(tmdbFooter());
    // a new rating, "Not interested" or a Recommendations setting rebuilds these rows in place (scroll position kept)
    let t = null, sig = avSig();
    const again = () => {
      if (!alive() || !wrap.isConnected) return stop();
      clearTimeout(t);
      t = setTimeout(() => {
        if (!alive() || !wrap.isConnected) return stop();
        if (avSig() === sig) return;
        sig = avSig();
        const y = scrollY;
        availableRowsData(page, mode).then((r2) => { if (alive() && wrap.isConnected && r2.length) { draw(r2); scrollTo(0, y); } }).catch(() => {});
      }, 900);
    };
    const EVS = ["nimbus:rated", "nimbus:ratings", "nimbus:recs", "nimbus:recs-changed"];
    const stop = () => { clearTimeout(t); EVS.forEach((ev) => { removeEventListener(ev, again); document.removeEventListener(ev, again); }); document.removeEventListener("click", onClick, true); removeEventListener("hashchange", onHash); };
    const onClick = (e) => { if (!alive() || !wrap.isConnected) return stop(); if (e.target.closest?.('[data-a="notint"]')) again(); };
    const onHash = () => setTimeout(() => { if (!alive() || !wrap.isConnected) stop(); }, 0);   // page left: drop these listeners now, not on the next rating
    EVS.forEach((ev) => { addEventListener(ev, again); document.addEventListener(ev, again); });
    document.addEventListener("click", onClick, true);
    addEventListener("hashchange", onHash);
  }).catch(() => { if (!alive()) return; sk.remove(); genreRows(avail, body); });
}
function renderGrid(app, title, items, emptyMsg) {
  const wrap = h(`<div class="rows page-top fade-in"><h1 class="page-title">${esc(title)}</h1></div>`);
  const g = h(`<div class="grid"></div>`);
  const seen = new Set();
  const addItems = (list) => list.map(resolve).forEach((t) => { if (t && !seen.has(t.id)) { seen.add(t.id); g.append(tileEl(t, { mark: true })); } });
  addItems(items);
  wrap.append(g);
  const empty = h(`<p class="search-empty">${emptyMsg}</p>`);
  if (!items.length) wrap.append(empty);
  app.append(wrap);
  return { wrap, addItems: (list) => { addItems(list); if (seen.size) empty.remove(); } };
}
function renderNew(app) {
  const wrap = h(`<div class="rows page-top fade-in"><h1 class="page-title">New &amp; Popular</h1></div>`);
  const f = getFilter("new");
  if (!filterActive(f)) f.sort = "popular";
  const body = h(`<div class="page-body"></div>`);
  let token = 0;
  const fill = () => {
    const my = ++token;
    body.innerHTML = "";
    if (filterActive(f) || f.avail === "have") return filteredGrid(body, f, {});
    const add = (r) => r && body.append(r);
    const avail = AVAIL();
    add(rowEl("New in Your Downloads", [...avail].sort((a, b) => b.added - a.added).slice(0, 20), { mark: true, gridItems: () => [...avail].sort((a, b) => b.added - a.added) }));
    if (!ONLINE) { if (!avail.length) body.append(h(`<div class="empty-filter"><p>Nothing downloaded yet.</p></div>`)); return; }
    const sk = skeletonRows(2); body.append(sk);
    loadCatalog("home").then((rows) => {
      if (my !== token || !document.body.contains(body)) return;
      sk.remove();
      const want = /top 10|new|coming|trending|popular/i;
      rows.filter((r) => want.test(r.title)).forEach((r) => add(rowEl(r.title, r.items.map(resolve), { numbered: r.numbered, mark: true, more: r.numbered ? null : r.key })));
      if (rows.length) body.append(tmdbFooter());
      else if ((NO_KEY || CAT_ERROR) && CAN_ADMIN && ONLINE) body.prepend(keyBanner(CAT_ERROR));
    });
  };
  wrap.append(filterBar("new", {}, fill), body);
  app.append(wrap);
  fill();
}
function suggestionsRow(body, title) {
  loadCatalog("home").then((rows) => {
    if (!document.body.contains(body) || !rows.length) return;
    const r = rowEl(title, rows[0].items.map(resolve), { mark: true });
    if (r) body.append(r);
  });
}
function renderMyList(app) {
  if (window.NimbusLists) return window.NimbusLists.renderPage(app);   // named lists with drag-to-reorder (lists.js)
  const wrap = h(`<div class="rows page-top fade-in"><h1 class="page-title">My List</h1><p class="page-sub">Everything you've saved with ＋ or rated 8 or higher.</p></div>`);
  const f = getFilter("mylist");
  const body = h(`<div class="page-body"></div>`);
  const fill = () => {
    body.innerHTML = "";
    if (!listIds().length) {
      body.append(h(`<div class="empty-filter"><p>Nothing here yet — tap ＋ on anything you want to keep, or rate it 8 or higher.</p></div>`));
      return suggestionsRow(body, "Popular right now");
    }
    filteredGrid(body, f, { source: "list" });
  };
  wrap.append(filterBar("mylist", {}, fill), body);
  app.append(wrap);
  fill();
  resolveIds(listIds()).then((n) => n && fill());
}
function renderDownloads(app) {
  const wrap = h(`<div class="rows page-top fade-in"><h1 class="page-title">Downloads</h1><p class="page-sub">Titles you have a file for — ready to play.</p></div>`);
  const f = getFilter("downloads");
  const body = h(`<div class="page-body"></div>`);
  const fill = () => {
    body.innerHTML = "";
    if (!AVAIL().length) {
      body.append(h(`<div class="empty-filter"><p>No downloads yet. ${CAN_MANAGE ? "Open any title and press <b>Add your file</b>, or add files from the Library page." : ""}</p>
        ${CAN_MANAGE ? `<a class="btn btn-white" href="#/manage">${I.plus} Add files</a>` : ""}</div>`));
      return suggestionsRow(body, "Popular titles you could add");
    }
    filteredGrid(body, f, { source: "library" });
  };
  wrap.append(filterBar("downloads", { avail: false }, fill), body);
  app.append(wrap);
  fill();
  window.NimbusLibDelete?.mountDownloads(wrap, body, fill);   // Select → Delete… (libdelete.js)
}
let MANAGE_PARAMS = new URLSearchParams();
let searchAbort = null;
function renderSearch(app, q) {
  const wrap = h(`<div class="rows page-top fade-in"><h1 class="page-title">${q ? `Results for “${esc(q)}”` : "Search"}</h1></div>`);
  const g = h(`<div class="grid"></div>`);
  const status = h(`<div class="search-status"></div>`);
  wrap.append(status, g);
  app.append(wrap);
  if (!q) { status.innerHTML = `<p class="search-empty">Start typing to search films, shows, cast and genres.</p>`; return; }
  const seen = new Set();
  const add = (list) => list.map(resolve).forEach((t) => { if (t && !seen.has(t.id)) { seen.add(t.id); g.append(tileEl(t, { mark: true })); } });
  add(search(q));                                   // your own titles show instantly
  if (!ONLINE) {
    status.innerHTML = seen.size ? `<p class="search-count">${seen.size} result${seen.size === 1 ? "" : "s"} in your library</p>`
      : `<p class="search-empty">No matches for “${esc(q)}” in your library.</p>`;
    return;
  }
  status.innerHTML = `<div class="searching"><span class="dot-spin"></span>Searching everything…</div>`;
  g.append(...Array.from({ length: seen.size ? 4 : 10 }, () => h(`<div class="tile sk-tile"><div class="card sk"></div></div>`)));
  searchAbort?.abort();
  const ctrl = (searchAbort = new AbortController());
  fetch("/api/catalog/search?q=" + encodeURIComponent(q), { signal: ctrl.signal }).then((r) => r.json()).catch((e) => (e.name === "AbortError" ? null : {}))
    .then((j) => {
      if (!j || ctrl.signal.aborted || !document.body.contains(g)) return;
      g.querySelectorAll(".sk-tile").forEach((x) => x.remove());
      if (j.offline || j.error === "offline") setOnline(false);
      add(j.results || []);
      status.innerHTML = seen.size ? `<p class="search-count">${seen.size} result${seen.size === 1 ? "" : "s"}</p>`
        : `<p class="search-empty">No matches for “${esc(q)}”. Try a different spelling, an actor, or a genre.</p>`;
    });
}
// "amelie" finds "Amélie", "dont look up" finds "Don't Look Up", "spider man" finds "Spider-Man"
const foldText = (s) => String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase()
  .replace(/[’'`]/g, "").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
function search(q) {
  q = foldText(q);
  if (!q) return [];
  return LIB.filter((t) => [t.title, t.description, ...(t.genres || []), ...(t.cast || []).map((c) => c?.name || c), t.year]
    .concat(t.type === "show" ? t.episodes.map((e) => e.title) : [])
    .some((s) => foldText(s).includes(q)));
}

/* ---------------------------------------------------------------- router */
function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [p, qs] = raw.split("?");
  return { parts: p.split("/").filter(Boolean).map(decodeURIComponent), params: new URLSearchParams(qs || "") };
}
async function route(force) {
  if (!force && location.hash === lastHash) return;
  lastHash = location.hash;
  const { parts, params } = parseHash();
  if (parts[0] === "watch") {
    const t = BYID.get(parts[1]);
    if (!t) { location.hash = "#/"; return; }
    if (!$("#app").children.length) await renderPage("#/");
    const ep = t.type === "show" ? t.episodes.find((e) => e.id === params.get("ep")) || resumeInfo(t)?.ep || firstEp(t) : null;
    openPlayer(t, ep);
    return;
  }
  if ($("#player").classList.contains("open")) teardownPlayer();
  await renderPage(location.hash || "#/");
}
const SCROLL = {};
/* Back / Forward to a page you just left puts the same page back (kept off-screen, nothing rebuilt) when nothing it
   shows has changed since: DATA_GEN goes up whenever the library, the profile or its watch state changes. */
let NAV_POP_AT = 0;
addEventListener("popstate", () => { NAV_POP_AT = performance.now(); }, true);
const PAGEKEEP = new Map();
const keepable = (hash) => /^(#?\/?$|#\/(shows|movies|new|mylist|browse|person)(\b|[/?]))/.test(hash || "");
/* scroll back to y, waiting (up to 6 s) for rows that are still filling in to make the page tall enough; gives up as
   soon as you scroll or tap yourself, so it never fights you */
let RESTORE_GEN = 0;
function restoreScroll(y, anchor) {   // anchor(): where the page should be now (follows a row whose position moved), or null
  if (!(y > 0)) return jumpTo(0);
  const want = () => { const a = anchor ? anchor() : null; return a != null ? a : y; };
  const gen = ++RESTORE_GEN, t0 = performance.now();
  let you = false;
  const mine = () => { you = true; };
  const evs = ["wheel", "touchstart", "keydown", "pointerdown"];
  evs.forEach((e) => addEventListener(e, mine, { passive: true, once: true, capture: true }));
  // rows below can finish loading late (pictures, the next page of a row): keep following the page's height until it
  // is tall enough, or 6 s pass, or you scroll yourself
  let ro = null;
  const stop = () => { evs.forEach((e) => removeEventListener(e, mine, { capture: true })); try { ro?.disconnect(); } catch {} ro = null; };
  const tick = () => {
    if (you || gen !== RESTORE_GEN) return stop();
    const w = want();
    if (LOCK_Y != null) { LOCK_Y = w; document.body.style.top = -w + "px"; return stop(); }   // pinned behind a window: unlock puts it back
    jumpTo(w);
    if ((Math.abs(scrollY - w) <= 2 && (!anchor || performance.now() - t0 > 600)) || performance.now() - t0 >= 6000) return stop();
    setTimeout(tick, 80);
  };
  try { ro = new ResizeObserver(() => { if (you || gen !== RESTORE_GEN) return; const w = want(); if (Math.abs(scrollY - w) > 2) jumpTo(w); }); ro.observe(document.body); } catch {}
  tick();
}
/* browser Back/Forward: the app puts the scroll back itself (rows load after the page is drawn, and WebKit restored a
   stale position for the title window's history entry) */
try { if ("scrollRestoration" in history) history.scrollRestoration = "manual"; } catch {}
async function renderPage(hash) {
  const app = $("#app");
  const sameAsBefore = renderedHash === hash;
  const y = pageY();
  const prev = renderedHash;
  if (prev) SCROLL[prev] = y;
  const backFromBrowse = prev && (prev.startsWith("#/browse") || prev.startsWith("#/person")) && !(hash.startsWith("#/browse") && prev.startsWith("#/browse")) && SCROLL[hash] != null;
  const reopen = prev && prev.startsWith("#/person") && RETURN_MODAL[hash] ? RETURN_MODAL[hash] : null;
  if (reopen) delete RETURN_MODAL[hash];
  hidePreview(true);
  stopPreviews();
  $$(".hero").forEach((x) => clearTimeout(x._heroTimer));
  if (prev && !sameAsBefore && keepable(prev) && app.firstChild) {   // keep the page you're leaving for a quick Back
    const frag = document.createDocumentFragment();
    while (app.firstChild) frag.append(app.firstChild);
    PAGEKEEP.delete(prev); PAGEKEEP.set(prev, { frag, y, gen: DATA_GEN, at: Date.now() });
    while (PAGEKEEP.size > 4) PAGEKEEP.delete(PAGEKEEP.keys().next().value);
  } else app.innerHTML = "";
  renderedHash = hash;
  const { parts, params } = parseHash();
  const pageName = parts[0] || "home";
  $$(".links a").forEach((a) => a.classList.toggle("active", a.dataset.route === pageName));
  const isSettings = pageName === "settings" || (pageName === "manage" && params.get("tab") === "settings");
  $(".lib-btn")?.classList.toggle("on", pageName === "manage" && !isSettings);
  $(".set-btn")?.classList.toggle("on", isSettings);
  const bdm = $("#browseDd .bd-menu");
  if (bdm) bdm.querySelectorAll("a").forEach((a) => a.classList.toggle("active", a.dataset.route === pageName));
  if (pageName !== "search") { $("#searchInput").value = ""; if (document.activeElement !== $("#searchInput")) $("#search").classList.remove("open"); }
  const kept = PAGEKEEP.get(hash);
  if (kept) PAGEKEEP.delete(hash);
  if (kept && !sameAsBefore && performance.now() - NAV_POP_AT < 1500 && kept.gen === DATA_GEN && Date.now() - kept.at < 10 * 60e3) {
    app.append(kept.frag);
    restoreScroll(kept.y);
    $$("#app .hero").forEach((x) => { if (x._begin) x._heroTimer = setTimeout(x._begin, 700); });
    if (reopen) setTimeout(() => openModal(reopen.t, false, reopen.scroll), 30);
    app.classList.remove("page-in");
    onScroll();
    return;
  }
  switch (pageName) {
    case "shows": renderBrowse(app, "show"); break;
    case "movies": renderBrowse(app, "movie"); break;
    case "new": renderNew(app); break;
    case "mylist": renderMyList(app); break;
    case "live": if (window.NimbusLive) window.NimbusLive.renderPage(app); else renderBrowse(app, null); break;
    case "requests": if (window.NimbusRequests) window.NimbusRequests.renderPage(app); else renderBrowse(app, null); break;
    case "ratings": if (window.NimbusRatings) window.NimbusRatings.renderPage(app); else renderBrowse(app, null); break;
    case "search": renderSearch(app, params.get("q") || ""); break;
    case "downloads": renderDownloads(app); break;
    case "browse": renderRowPage(app, params); break;
    case "person": renderPerson(app, parts[1] || ""); break;
    case "encoding": if (window.NimbusEncode && CAN_ADMIN) window.NimbusEncode.renderPage(app); else renderBrowse(app, null); break;
    case "account": if (window.NimbusAccount) window.NimbusAccount.renderPage(app); else renderBrowse(app, null); break;
    case "manage": MANAGE_PARAMS = params; renderManage(app, params.get("tab") || "movie"); break;
    case "settings": MANAGE_PARAMS = params; if (parts[1]) MANAGE_PARAMS.set("tab", parts[1]); if (parts[2]) MANAGE_PARAMS.set("card", parts[2]); renderManage(app, "settings"); break;   // #/settings/<group>/<card> (setnav.js)
    default: renderBrowse(app, null);
  }
  const popped = performance.now() - NAV_POP_AT < 1500;   // Back/Forward (the app restores scroll itself: scrollRestoration is manual)
  if (sameAsBefore) restoreScroll(y);   // redrawn in place: same spot, even while rows are still filling in
  else if (backFromBrowse) restoreScroll(SCROLL[hash]);
  else if (popped && SCROLL[hash] != null) restoreScroll(SCROLL[hash]);
  else jumpTo(0);
  if (reopen) setTimeout(() => openModal(reopen.t, false, reopen.scroll), 30);
  app.classList.remove("page-in"); void app.offsetWidth; if (!sameAsBefore) app.classList.add("page-in");
  onScroll();
}

/* ---------------------------------------------------------------- modal */
let modalTitle = null;
let M_PUSHED = false;   // the details modal pushed a history entry so the browser's Back closes it (like Netflix)
let M_BACKING = false;  // closing the window stepped back over that entry; the browser does it a moment later
addEventListener("popstate", () => {
  if (M_BACKING) {   // our own step back has landed. A window opened in the meantime gets its own entry now (never closes itself).
    M_BACKING = false;
    if ($("#modalWrap").classList.contains("open") && !M_PUSHED && !history.state?.modal) { try { history.pushState({ ...(history.state || {}), modal: 1 }, "", location.href); M_PUSHED = true; } catch {} }
    return;
  }
  if (M_PUSHED && !history.state?.modal && $("#modalWrap").classList.contains("open") && !$("#player").classList.contains("open")) { M_PUSHED = false; closeModal(); }
});
/** close every popup sheet (folder picker, review, editor) – on Escape and when the page changes */
function closeOverlays() {
  let any = false;
  $$(".review-wrap").forEach((w) => { any = true; const x = w.querySelector("[data-x]"); if (x) x.click(); else w.remove(); });
  return any;
}
addEventListener("hashchange", () => { closeOverlays(); if ($("#modalWrap").classList.contains("open")) { M_PUSHED = false; closeModal(true); } });
/** lock the page behind an overlay without it jumping (keeps the scrollbar's width and the exact scroll position).
   The page is pinned in place (body position:fixed, top = -scroll) rather than relying on overflow:hidden: WebKit (the
   Mac app's window) and some Chromium builds dropped the scroll position when the root's overflow changed, so closing
   a title window used to land on the top of the page. Unlocking scrolls straight back to where you were. */
let LOCK_Y = null;
const pageY = () => (LOCK_Y != null ? LOCK_Y : scrollY);   // the page's scroll position, also while it's pinned
function jumpTo(y) { try { scrollTo({ top: y, left: 0, behavior: "instant" }); } catch { scrollTo(0, y); } }
function lockScroll(on) {
  const b = document.body;
  if (on) {
    if (b.classList.contains("no-scroll")) return;
    const sb = innerWidth - document.documentElement.clientWidth;
    LOCK_Y = scrollY;
    b.style.paddingRight = sb + "px";
    b.style.top = -LOCK_Y + "px";
    b.classList.add("no-scroll");
    $("#nav").style.paddingRight = `calc(var(--pad) + ${b.style.paddingRight})`;
  } else {
    if (!b.classList.contains("no-scroll")) return;
    const y = LOCK_Y != null ? LOCK_Y : scrollY;
    b.classList.remove("no-scroll"); b.style.paddingRight = ""; b.style.top = ""; $("#nav").style.paddingRight = "";
    LOCK_Y = null;
    jumpTo(y);
  }
}
const SUB_ICON_OLD = '<svg class="md-cc" viewBox="0 0 24 24" aria-label="Subtitles"><rect x="3" y="5" width="18" height="13" rx="2"/><path d="M7 11h4M13 11h4M7 14.5h7M16 14.5h1"/></svg>';
const SUB_ICON = (() => { try { return window.NimbusIcons?.badge?.("CC") || SUB_ICON_OLD; } catch { return SUB_ICON_OLD; } })();
const fmtOf = (t, d) => { const m = (x) => Math.max(0, Math.round(x / 60)); const dm = m(d); return dm >= 60 ? `${m(t)} of ${Math.floor(dm / 60)}h ${dm % 60}m` : `${m(t)} of ${dm}m`; };
const DOTS = '<svg viewBox="0 0 24 24" fill="currentColor"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>';
const EYE = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>';
function watchedToolLabel(t) {
  const on = titleWatched(t);
  return `${on ? I.check : EYE}<span>${on ? "Mark as unwatched" : t.type === "show" ? "Mark all as watched" : "Mark as watched"}</span>`;
}
function cwToggleItem(t) {
  const on = !cwOff(t);
  return `<button type="button" class="tool-switch" data-a="cwtoggle" role="menuitemcheckbox" aria-checked="${on}"><span class="ts-knob${on ? " on" : ""}" aria-hidden="true"></span><span>Show in Continue Watching</span></button>`;
}
/* the actions behind ⋯ — shared by the title window and the right-click menu on cards */
function toolAction(a, t, btn, anchor) {
  if (a && window.NimbusLinked?.handle(a, t, btn)) return true;
  if (a === "edit") openEditor(t);
  else if (a === "prowlarr") window.NimbusProwlarr?.open(t, anchor);
  else if (a === "prowcomplete") window.NimbusProwlarr?.openFinder(t, "episodes", anchor);
  else if (a === "sercomp") window.NimbusSeries?.open(t, anchor);
  else if (a === "fixmatch") openFixMatch(t);
  else if (a === "artpick") openArtPicker(t);
  else if (a === "seasonlayout") openSeasonLayout(t);
  else if (a === "shrink") window.NimbusEncode?.openShrink(t);
  else if (a === "storage") window.NimbusStorage?.openCopy({ title: t });
  else if (a === "notint") { closeModal(); window.NimbusRecs?.notInterested(t); }
  else if (a === "cwtoggle") {
    const on = cwOff(t);
    setCwShown(t, on);
    if (btn) btn.outerHTML = cwToggleItem(t);
    refreshContinueRow();
    toast(on ? "Back on Continue Watching" : "Removed from Continue Watching");
  } else if (a === "watched") {
    const on = !titleWatched(t);
    setWatched(titlePaths(t), t.id, on);
    if (btn) btn.innerHTML = watchedToolLabel(t);
    refreshContinueRow();
    toast(on ? "Marked as watched" : "Marked as unwatched");
  } else return false;
  return true;
}
/* right-click (or long-press) a card: the same menu, without opening the title */
let CTX = null;
function closeCardMenu() { CTX?.remove(); CTX = null; }
function openCardMenu(t, x, y) {
  closeCardMenu();
  const html = mdToolsMenu(t);
  if (!html) return;
  const box = h(`<div class="card-ctx" role="menu"></div>`);
  box.innerHTML = h(html).querySelector(".md-tools").innerHTML;
  document.body.appendChild(box);
  const r = box.getBoundingClientRect();
  box.style.left = Math.max(8, Math.min(x, innerWidth - r.width - 8)) + "px";
  box.style.top = Math.max(8, Math.min(y, innerHeight - r.height - 8)) + "px";
  CTX = box;
  box.addEventListener("click", (e) => {
    const b = e.target.closest("[data-a]");
    if (!b) { if (e.target.closest("[data-reveal]")) setTimeout(closeCardMenu); return; }
    e.stopPropagation();
    const a = b.dataset.a;
    toolAction(a, t, b, box);
    if (a !== "cwtoggle") closeCardMenu();
  });
}
document.addEventListener("contextmenu", (e) => {
  const card = e.target.closest?.(".card[data-tid]");
  if (!card) return;
  const t = getAny(card.dataset.tid);
  if (!t) return;
  e.preventDefault();
  hidePreview?.(true);
  openCardMenu(t, e.clientX, e.clientY);
});
document.addEventListener("click", (e) => { if (CTX && !e.target.closest(".card-ctx")) closeCardMenu(); }, true);
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && CTX) closeCardMenu(); });
addEventListener("scroll", () => CTX && closeCardMenu(), { passive: true });
/** Netflix keeps the action row clean: secondary/host actions live behind one round ⋯ button */
function mdToolsMenu(t) {
  const items = [];
  if (t.available) items.push(`<button type="button" data-a="watched">${watchedToolLabel(t)}</button>`);
  if (t.available) items.push(cwToggleItem(t));
  if (window.NimbusRecs?.notIntItem(t)) items.push(NimbusRecs.notIntItem(t));
  if (window.NimbusLinked?.menuItem(t)) items.push(NimbusLinked.menuItem(t));   // Play from… / Hide from my library (linked.js)
  if (CAN_MANAGE) {
    if (items.length) items.push("<hr>");
    items.push(`<button type="button" data-a="edit">${I.edit}<span>Edit details</span></button>`);
    if (window.NimbusProwlarr?.onHost()) {
      items.push(`<button type="button" data-a="prowlarr">${I.search}<span>Search Prowlarr</span></button>`);
      if (t.type === "show") {
        if (window.NimbusSeries) items.push(`<button type="button" data-a="sercomp">${window.NimbusIcons ? NimbusIcons.icon("download", { size: 18 }) : I.plus}<span>Complete this series…</span></button>`);
        items.push(`<button type="button" data-a="prowcomplete">${I.search}<span>Search releases manually…</span></button>`);
      }
    }
    items.push(`<button type="button" data-a="fixmatch">${I.search}<span>Fix match…</span></button>`);
    if (t.tmdbId) items.push(`<button type="button" data-a="artpick">${I.artpick}<span>Change artwork</span></button>`);
    if (t.type === "show" && t.tmdbId) items.push(`<button type="button" data-a="seasonlayout">${I.edit}<span>Season layout…</span></button>`);
    if (t.available && window.NimbusEncode && CAN_ADMIN) items.push(`<button type="button" data-a="shrink">${I.shrink}<span>Shrink file size</span></button>`);
    if (CAN_ADMIN && window.NimbusStorage?.menuItem(t)) items.push(NimbusStorage.menuItem(t));   // Copy or move to… (storage.js)
    const rp = titleRevealPath(t);
    if (rp && ON_HOST) items.push(`<button type="button" class="reveal-btn" data-reveal="${esc(rp)}">${I.finder}<span>Show in Finder</span></button>`);
  }
  if (!items.length) return "";
  return `<span class="md-more-wrap"><button class="round-btn md-more-btn" data-a="tools" title="More" aria-haspopup="menu">${DOTS}</button><div class="md-tools" role="menu">${items.join("")}</div></span>`;
}
/* Fix match: say what a title really is — any film or series, and for a series optionally which season these files
   are. Works whatever Nimbus (or an earlier answer) had decided; refiling can be undone (POST /api/identify). */
async function openFixMatch(t) {
  closeModal?.(true);
  $("#fixWrap")?.remove();
  const n = t.type === "show" ? (t.episodes || []).length : 1 + (t.versions || []).length;
  const wrap = h(`<div id="fixWrap" class="review-wrap"><div class="review fm">
    <button class="md-close" data-x aria-label="Close">${I.x}</button>
    <h2>What is this really?</h2>
    <p class="rv-sub">Right now it's <b>${esc(t.title || "?")}</b>${t.year ? ` (${t.year})` : ""} · ${t.type === "show" ? "Series" : "Film"}${n > 1 ? ` · ${n} ${t.type === "show" ? "episodes" : "files"}` : ""}. Pick what it should be — Nimbus will remember.</p>
    <div class="rv-search">
      <div class="rv-pill"><svg viewBox="0 0 24 24"><circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5 21 21"/></svg>
        <input placeholder="Search by title (add a year to narrow it)" value="${esc(t.title || "")}"></div>
      <div class="seg fm-kind"><button data-k="movie" class="${t.type !== "show" ? "on" : ""}">Film</button><button data-k="show" class="${t.type === "show" ? "on" : ""}">Series</button></div>
    </div>
    <div class="rv-row fm-row"></div>
    <div class="fm-season" ${t.type === "show" ? "" : "hidden"}>
      <label class="fm-opt"><input type="radio" name="fmS" value="keep" checked> Keep the season and episode numbers from the file names</label>
      <label class="fm-opt"><input type="radio" name="fmS" value="set"> These are all season <input type="number" class="fm-num" min="0" max="200" value="1"></label>
    </div>
    <div class="rv-foot"><span class="fm-msg"></span><span style="flex:1"></span>
      <button class="rv-quiet" data-x>Cancel</button>
      <button class="btn btn-white" data-use disabled>Use this</button></div>
  </div></div>`);
  document.body.append(wrap);
  requestAnimationFrame(() => wrap.classList.add("show"));
  const row = wrap.querySelector(".fm-row"), use = wrap.querySelector("[data-use]"), inp = wrap.querySelector(".rv-pill input");
  const kindNow = () => wrap.querySelector(".fm-kind .on")?.dataset.k || "movie";
  const close = () => { removeEventListener("keydown", onKey, true); wrap.classList.remove("show"); setTimeout(() => wrap.remove(), 300); };
  const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
  addEventListener("keydown", onKey, true);
  wrap.addEventListener("click", (e) => { if (e.target === wrap || e.target.closest("[data-x]")) close(); });
  const card = (c) => `<button class="rv-card${String(c.tmdb_id) === String(t.tmdbId) && c.kind === t.type ? " fm-now" : ""}" data-id="${c.tmdb_id}" data-kind="${c.kind}" data-title="${esc(c.title)}">
      <div class="rv-art">${c.poster ? `<img src="${esc(c.poster)}" alt="" loading="lazy">` : `<span>${esc((c.title || "?")[0])}</span>`}<i class="rv-tick">${I.check}</i></div>
      <b>${esc(c.title)}</b><span class="rv-meta">${c.year || "—"} <i class="rv-chip">${c.kind === "show" ? "Series" : "Film"}</i></span></button>`;
  let seq = 0;
  const search = async () => {
    const q = inp.value.trim(); if (!q) return;
    const my = ++seq;
    row.innerHTML = `<div class="rv-none"><span class="dot-spin"></span> Searching…</div>`; use.disabled = true;
    let j = {}; try { j = await (await fetch(`/api/tidy/search?q=${encodeURIComponent(q)}&kind=${kindNow()}`)).json(); } catch {}
    if (my !== seq) return;
    row.innerHTML = j.results?.length ? j.results.map(card).join("") : `<p class="rv-none">Nothing found for “${esc(q)}”. Try another spelling or add the year.</p>`;
  };
  inp.onkeydown = (e) => { if (e.key === "Enter") search(); };
  wrap.querySelectorAll(".fm-kind button").forEach((b) => (b.onclick = () => {
    wrap.querySelectorAll(".fm-kind button").forEach((x) => x.classList.toggle("on", x === b));
    wrap.querySelector(".fm-season").hidden = b.dataset.k !== "show";
    search();
  }));
  wrap.querySelector(".fm-num").onfocus = () => { wrap.querySelector('input[name="fmS"][value="set"]').checked = true; };
  row.addEventListener("click", (e) => {
    const c = e.target.closest(".rv-card"); if (!c) return;
    row.querySelectorAll(".rv-card.sel").forEach((x) => x.classList.remove("sel"));
    c.classList.add("sel"); use.disabled = false;
  });
  use.onclick = async () => {
    const c = row.querySelector(".rv-card.sel"); if (!c) return;
    const body = { id: t.id, tmdb_id: +c.dataset.id, kind: c.dataset.kind, title: c.dataset.title };
    if (c.dataset.kind === "show" && wrap.querySelector('input[name="fmS"]:checked')?.value === "set") body.season = +wrap.querySelector(".fm-num").value || 0;
    use.disabled = true; use.textContent = "Fixing…"; c.classList.add("picked");
    try {
      const r = await api("/api/identify", body);
      close();
      await loadLibrary(); await redrawInPlace();
      const fresh = BYID.get(r.id) || LIB.find((x) => x.type === c.dataset.kind && String(x.tmdbId) === c.dataset.id);
      const msg = r.moved ? `Filed as “${c.dataset.title}”${r.failed ? ` (${r.failed} file${r.failed === 1 ? "" : "s"} couldn't be moved)` : ""}` : `Now matched to “${c.dataset.title}”`;
      if (r.canUndo) reviewToast(msg, async () => { try { await api("/api/tidy/undo", {}); await loadLibrary(); await redrawInPlace(); toast("Undone"); } catch (err) { toast(err.message); } });
      else toast(msg);
      if (fresh) openModal(fresh);
    } catch (err) {
      use.disabled = false; use.textContent = "Use this"; c.classList.remove("picked");
      const m = /not in the Rust server|404/.test(err.message) ? "Fix match needs the Rust core — update Nimbus on the server." : err.message;
      wrap.querySelector(".fm-msg").textContent = m;
    }
  };
  search();
}
/* Season layout (Rust core): TMDB files some anime as one long season; pick its real seasons (seasonmap.rs) */
async function openSeasonLayout(t) {
  let j;
  try { j = await fetchJSON(`/api/seasonlayout?id=${encodeURIComponent(t.tmdbId)}`); }
  catch { return toast("Season layout needs the Rust core — update Nimbus on the server."); }
  const cur = j.current || "auto";
  const label = (o) => `${esc(o.name || o.id)}${o.seasons ? ` · ${o.seasons} season${o.seasons === 1 ? "" : "s"}` : ""}`;
  const autoName = (j.options || []).find((o) => o.id === j.auto)?.name || "TMDB default";
  const opts = [{ id: "auto", name: `Automatic (${autoName})` }, ...(j.options || [])];
  const box = h(`<div class="sl-wrap" role="dialog" aria-label="Season layout"><div class="sl-card">
      <h3>Season layout</h3><p class="sl-hint">TMDB sometimes lists a long anime as one season. Pick how this show's seasons are split; episodes numbered straight through are sorted into these seasons.</p>
      <div class="sl-opts">${opts.map((o) => `<button type="button" class="sl-opt${o.id === cur ? " on" : ""}" data-id="${esc(o.id)}">${label(o)}</button>`).join("")}</div>
      <div class="sl-foot"><button type="button" class="btn sl-close">Close</button></div></div></div>`);
  const close = () => box.remove();
  box.addEventListener("click", async (e) => {
    if (e.target === box || e.target.closest(".sl-close")) return close();
    const b = e.target.closest(".sl-opt");
    if (!b || !j.canChange) return;
    try {
      await api("/api/seasonlayout", { id: t.tmdbId, layout: b.dataset.id });
      forgetDetails("show", t.tmdbId);   // the seasons just changed: never reuse this session's copy of the details
      close(); toast("Season layout saved");
      try { await loadLibrary(); } catch {}
      const fresh = LIB.find((x) => x.id === t.id) || LIB.find((x) => x.type === "show" && String(x.tmdbId) === String(t.tmdbId)) || t;
      if (fresh === t) t._tmdbSeasons = null;   // the old object still holds the old pills
      openModal(fresh, true);
    } catch (err) { toast(err?.message || "Couldn't save that"); }
  });
  document.body.append(box);
}
let MODAL_OPENER = null;   // the card that opened the title window: focus goes back to it on close (without scrolling)
function openModal(t, keepScroll, scrollTo) {
  t = resolve(t);
  if (!$("#modalWrap").classList.contains("open")) {
    const ae = document.activeElement;
    MODAL_OPENER = ae && ae !== document.body && !ae.closest("#modalWrap") && ae.closest("#app, #nav") ? ae : null;
  }
  hidePreview(true);
  stopPreviews();
  killTrailers();
  modalTitle = t;
  prefetchPlan(t);   // Play starts without waiting for the plan
  const wrap = $("#modalWrap"), m = $("#modal");
  const res = resumeInfo(t);
  const playLabel = res && res.pct > 0 ? "Resume" : res?.nextUp ? `Play S${res.ep.season}:E${res.ep.episode}` : "Play";
  const local = !!previewSource(t);
  m.innerHTML = `
    <div class="md-hero" style="--h:${hue(t.title || "x")}">
      <div class="md-media"><video playsinline></video></div>
      <div class="md-shade"></div>
      <button class="md-close" aria-label="Close">${I.x}</button>
      <div class="md-hero-info">
        <h2 class="md-title"><span class="ht-text">${esc(t.title)}</span></h2>
        ${res && res.pct > 0 && res.d ? `<div class="md-hprog"><div class="bar"><i style="width:${Math.min(100, res.pct * 100)}%"></i></div><span>${fmtOf(res.t, res.d)}</span></div>` : ""}
        <div class="md-actions">
          ${t.available ? `<button class="btn btn-white md-play" data-a="play">${I.play}<span>${esc(playLabel)}</span></button>`
            : isUnreleased(t) ? `<button class="btn btn-white md-play md-remind" data-a="remind">${inList(t) ? I.check : BELL()}<span>${inList(t) ? "Reminder set" : "Remind me"}</span></button>`
            : CAN_MANAGE ? `<button class="btn btn-white md-play" data-a="addfile">${I.upload}<span>${t.type === "show" ? "Add episodes" : "Add your file"}</span></button>`
            : window.NimbusRequests ? NimbusRequests.modalBtn(t) : `<span class="na-pill">Not in library</span>`}
          <button class="round-btn" data-a="list" title="${inList(t) ? "Remove from My List" : "Add to My List"}">${inList(t) ? I.check : I.plus}</button>
          ${window.NimbusRecs ? NimbusRecs.rateBtn(t) : `<button class="round-btn" data-a="like" title="I like this">${likes()[t.id] ? I.thumbOn : I.thumb}</button>`}
          ${mdToolsMenu(t)}
          <span class="md-media-btns"><button class="round-btn pp-toggle" title="Pause">${I.pause}</button>
          <button class="round-btn mute-toggle" title="Sound">${muted() ? I.mute : I.vol}</button></span>
        </div>
      </div>
    </div>
    <div class="md-body"></div>`;
  const hero = m.querySelector(".md-hero");
  paintArt(t, { host: hero, media: m.querySelector(".md-media"), title: m.querySelector(".md-title"), large: true,
    onImg: (src) => samplePalette(src, (pal) => modalTitle === t && setPalette(m, "--mamb", pal)) });
  setPalette(m, "--mamb", null);
  renderModalBody(t, null);
  window.NimbusLinked?.decorateModal(t, m);   // "On Mac · NAS" (linked.js)
  m.onclick = (e) => {
    const btn = e.target.closest("[data-a]");
    const a = btn?.dataset.a;
    const moreWrap = m.querySelector(".md-more-wrap");
    if (a === "tools") { e.stopPropagation(); moreWrap?.classList.toggle("open"); return; }
    if (moreWrap && !e.target.closest(".md-tools")) moreWrap.classList.remove("open");
    if (e.target.closest(".md-tools button")) moreWrap?.classList.remove("open");
    if (a && !["cwtoggle","watched"].includes(a) && window.NimbusLinked?.handle(a, t, btn)) return;
    if (a === "play") playTitle(t);
    if (a === "addfile") addFileFlow(t, btn);
    if (a === "remind") { const on = toggleList(t); btn.innerHTML = `${on ? I.check : BELL()}<span>${on ? "Reminder set" : "Remind me"}</span>`; refreshListRow(); }
    if (a && ["edit","prowlarr","prowcomplete","sercomp","artpick","seasonlayout","shrink","storage","notint","cwtoggle","watched"].includes(a)) {
      if (a === "cwtoggle") moreWrap?.classList.add("open");
      toolAction(a, t, btn, moreWrap?.querySelector(".md-more-btn"));
    }
    if (a === "list") listBtn(t, btn, (on) => { btn.innerHTML = on ? I.check : I.plus; });
    if (a === "like") btn.innerHTML = toggleLike(t.id) ? I.thumbOn : I.thumb;
    if (a === "rate") window.NimbusRecs?.openRate(t, btn);   // 1-10 rating popup (recs.js)
    if (e.target.closest(".md-close")) closeModal();
  };
  if (!wrap.classList.contains("open")) SFX.open();
  overlayPauseHero(true);
  if (!wrap.classList.contains("open") && !M_PUSHED && !M_BACKING) {   // (while M_BACKING the popstate handler adds the entry)
    if (history.state?.modal) M_PUSHED = true;
    else { try { history.pushState({ ...(history.state || {}), modal: 1 }, "", location.href); M_PUSHED = true; } catch {} }
  }
  wrap.classList.add("open");
  lockScroll(true);
  if (!keepScroll) wrap.scrollTop = 0;
  if (scrollTo) setTimeout(() => { if (modalTitle === t) wrap.scrollTop = scrollTo; }, 400);
  requestAnimationFrame(() => requestAnimationFrame(() => wrap.classList.add("visible")));
  const v = m.querySelector("video");
  clearTimeout(openModal._t);
  m._hold = false; m._media = null;
  m.classList.remove("has-media", "trailer-done", "has-trailer");
  m.classList.toggle("media-ok", local || (!!t.tmdbId && ONLINE));
  let details = null;
  const trailer = () => {
    const keys = trailerKeys(details);
    if (modalTitle !== t || !keys.length || m._media) return;
    addTrailer(m.querySelector(".md-media"), keys, { held: m._hold });
  };
  const begin = (now) => {
    clearTimeout(openModal._t);
    if (modalTitle !== t || (m._hold && !now)) return;
    if (local) { m.classList.add("has-media"); resetPP(m); startPreview(v, previewSource(t), { maxSecs: 120, onEnd: () => m.classList.remove("has-media") }); }
    else trailer();
  };
  m._begin = begin;
  if (local) openModal._t = setTimeout(begin, 700);
  if (t.tmdbId) catalogDetails(t.type, t.tmdbId).then((d) => {
    if (modalTitle !== t) return;
    if (d && !d.error) {
      renderModalBody(t, d);
      if (hasArt(d.art) || d.heroImage || d.cardImage) {   // details carry the art too: use it if /api/art hasn't answered yet
        const k = artKey(t);
        { const had = artOf(t); const nx = normArt({ ...(d.art || {}), ...pick(d, ["cardImage", "cardImageHd", "cardImageKind", "cardLogo", "cardNeedsTitle", "cardTier", "cardPinned", "heroImage", "heroImageHd", "heroKind", "heroLogo"]) }); if (!had) { ART.set(k, nx); artNotify(k); } else if (cardRank(nx) > cardRank(had)) { Object.assign(had, pickCard(nx)); artNotify(k); } }
      }
    }
    details = d;
    if (!local) { if (trailerKeys(d).length) trailer(); else m.classList.remove("media-ok"); }
  });
}
const pick = (o, keys) => Object.fromEntries(keys.filter((k) => o[k] !== undefined).map((k) => [k, o[k]]));
function hookLine(t, x, res) {
  if (res?.ep && res.pct > 0) return `Continue S${res.ep.season}:E${res.ep.episode} “${esc(res.ep.title || "Episode " + res.ep.episode)}”`;
  if (res?.nextUp && res.ep) return `Up next: S${res.ep.season}:E${res.ep.episode}`;
  if (t.type === "show" && t.available && cardBadge(t).includes("New Episode")) return "New episode added";
  return x.tagline ? esc(x.tagline) : "";
}
function renderModalBody(t, d) {
  const m = $("#modal"), body = m.querySelector(".md-body");
  if (!body) return;
  const x = { ...(d && !d.error ? d : {}) };
  for (const [k, v] of Object.entries(t)) if (v != null && v !== "" && !(Array.isArray(v) && !v.length)) x[k] = v;
  const res = resumeInfo(t);
  const hasSubs = t.type === "show" ? t.episodes?.some((e) => e.subs?.length) : t.subs?.length;
  const len = lengthLabel(x);
  const line1 = [x.year ? `<span>${esc(x.year)}</span>` : "", len && len !== "Series" ? `<span>${esc(len)}</span>` : "",
    HD_BADGE(x), hasSubs ? SUB_ICON : "",
    isUnreleased(x) ? `<span class="md-coming"><i></i>${esc(comingFullLabel(x))}</span>` : !t.available ? `<span class="md-na">Not in your library</span>` : ""].join("");
  const desc = (x.descriptors || []).length ? x.descriptors.map((s) => s.toLowerCase()).join(", ") : (x.genres || []).slice(0, 3).map((s) => s.toLowerCase()).join(", ");
  const moods = (x.moods || []).length ? x.moods : [];
  const ppl = peopleOf(t, d, x);
  const cast = ppl.cast;
  const hook = hookLine(t, x, res);
  body.innerHTML = `
    <div class="md-grid">
      <div class="md-left">
        <div class="md-line1">${line1}</div>
        ${window.NimbusRecs ? (NimbusRecs.bindScore(t, x), NimbusRecs.scoreLine(t, x)) : ""}
        ${certOf(x) || desc ? `<div class="md-line2">${ratingBadge(certOf(x))}<span>${esc(desc)}</span></div>` : ""}
        ${hook ? `<p class="md-hook">${hook}</p>` : ""}
        <p class="md-desc">${esc(x.description || (d === null && t.tmdbId ? "" : "No description yet."))}</p>
        ${t.root && t.available ? `<div class="md-src">${srcChip(t)}</div>` : ""}
      </div>
      <div class="md-side">
        ${cast.length ? `<p><span class="lbl">Cast:</span> ${cast.slice(0, 3).map(personLink).join(", ")}${cast.length > 3 ? `, <a class="md-more" href="#" data-more="cast"><i>more</i></a>` : ""}</p>` : ""}
        ${ppl.directors.length ? `<p><span class="lbl">${t.type === "show" ? "Created by" : "Director"}:</span> ${ppl.directors.slice(0, 2).map(personLink).join(", ")}</p>` : ""}
        ${x.genres?.length ? `<p><span class="lbl">Genres:</span> ${x.genres.map(esc).join(", ")}</p>` : ""}
        ${moods.length ? `<p><span class="lbl">This ${t.type === "show" ? "show" : "film"} is:</span> ${moods.map(esc).join(", ")}</p>` : ""}
      </div>
    </div>
    ${t.type === "show" ? `<div class="md-section" id="mdEpisodes"></div>` : ""}
    <div class="md-section seq-section" style="display:none"><h3 class="seq-head"></h3><div class="seq-grid"></div></div>
    <div class="md-section more-section" style="display:none"><h3>More Like This</h3><div class="more-grid"></div></div>
    ${t.tmdbId ? `<div class="md-section md-comments" id="mdComments"></div>` : ""}
    <div class="md-section md-about" id="mdAbout">
      <h3>About <b>${esc(x.title)}</b></h3>
      ${ppl.directors.length ? `<p><span class="lbl">${t.type === "show" ? "Creators" : "Director"}:</span> ${ppl.directors.map(personLink).join(", ")}</p>` : ""}
      ${ppl.writers.length ? `<p><span class="lbl">Writers:</span> ${ppl.writers.map(personLink).join(", ")}</p>` : ""}
      ${cast.length ? `<div class="md-people-wrap"><span class="lbl">Cast:</span><div class="md-people">${cast.slice(0, 16).map(personChip).join("")}</div></div>` : ""}
      ${x.genres?.length ? `<p><span class="lbl">Genres:</span> ${x.genres.map(esc).join(", ")}</p>` : ""}
      ${moods.length ? `<p><span class="lbl">This ${t.type === "show" ? "show" : "film"} is:</span> ${moods.map(esc).join(", ")}</p>` : ""}
      ${certOf(x) ? `<p><span class="lbl">Maturity rating:</span> ${ratingBadge(certOf(x), "sm")} ${esc(desc)}</p>` : ""}
    </div>`;
  body.querySelector("[data-more]")?.addEventListener("click", (e) => { e.preventDefault(); $("#mdAbout").scrollIntoView({ behavior: "smooth", block: "start" }); });
  fillModalQuality(t);
  if (t.type === "show") window.NimbusProwlarr?.missingBanner(t, body);   // "N new episodes" banner, inside the modal only
  window.NimbusRequests?.banner(t, body);   // "because you asked" / "X asked for this" (requests.js)
  if (t.type === "show") {
    t._tmdbSeasons = d?.tmdbSeasons || t._tmdbSeasons || null;   // every season TMDB knows, downloaded or not (episode list)
    if (t.episodes?.length) renderEpisodes(t, res?.ep?.season ?? seasonOrder(t)[0]);
    else if (d?.tmdbSeasons?.length) renderCatalogEpisodes(t, d, d.tmdbSeasons[0].season);
    else $("#mdEpisodes").remove();
  }
  fillSequels(body, t, d);
  window.NimbusComments?.mountTitle(body.querySelector("#mdComments"), t);   // Disqus thread for the film / whole show (comments.js)
  const recs = (d?.recommendations || []).map(resolve).filter((r) => r.id !== t.id);
  const more = recs.length ? recs.slice(0, 9) : moreLikeThis(t);
  const mg = body.querySelector(".more-grid");
  if (more.length) body.querySelector(".more-section").style.display = "";
  more.forEach((y) => {
    const c = h(`<div class="more-card${y.available ? "" : " unavailable"}"><div class="mc-img"></div>
      <div class="mc-body"><div class="mc-meta">${ratingBadge(certOf(y), "sm")}${HD_BADGE(y)}<span class="mc-year">${esc(y.year || "")}</span>
        <button class="round-btn mc-add" title="${inList(y) ? "Remove from My List" : "Add to My List"}">${inList(y) ? I.check : I.plus}</button></div>
        <p>${esc((y.description || "").slice(0, 150))}${(y.description || "").length > 150 ? "…" : ""}</p></div></div>`);
    c.querySelector(".mc-img").append(cardEl(y, { noOpen: true, runtime: true }));
    c.querySelector(".mc-add").onclick = (e) => { e.stopPropagation(); const b = e.currentTarget; listBtn(y, b, (on) => { b.innerHTML = on ? I.check : I.plus; }); };
    c.onclick = () => { $("#modalWrap").scrollTo({ top: 0, behavior: "smooth" }); openModal(y, true); };
    mg.append(c);
  });
}
// Previous / next film in the same TMDB collection (films only), above More Like This.
function fillSequels(body, t, d) {
  const sec = body.querySelector(".seq-section"), col = d?.collection;
  if (!sec || t.type === "show" || !col || !(col.prev || col.next)) return;
  sec.querySelector(".seq-head").innerHTML = `${esc(col.name || "Film series")}${col.index && col.total ? ` <span class="seq-pos">· Film ${col.index} of ${col.total}</span>` : ""}`;
  const grid = sec.querySelector(".seq-grid");
  [["Previous", col.prev], ["Next", col.next]].forEach(([label, raw]) => {
    if (!raw) return;
    const y = resolve(raw);
    const when = raw.comingYear ? `Coming ${esc(raw.comingYear)}` : esc(y.year || "");
    const c = h(`<div class="more-card seq-card${y.available ? "" : " unavailable"}"><span class="seq-label">${label}</span><div class="mc-img"></div>
      <div class="mc-body"><p class="seq-title">${esc(y.title || "")}</p>
        <div class="mc-meta">${ratingBadge(certOf(y), "sm")}${HD_BADGE(y)}<span class="mc-year">${when}</span>${y.available ? `<span class="seq-have">In your library</span>` : ""}
        <button class="round-btn mc-add" title="${inList(y) ? "Remove from My List" : "Add to My List"}">${inList(y) ? I.check : I.plus}</button></div>
        <p>${esc((y.description || "").slice(0, 120))}${(y.description || "").length > 120 ? "…" : ""}</p></div></div>`);
    c.querySelector(".mc-img").append(cardEl(y, { noOpen: true, runtime: true }));
    c.querySelector(".mc-add").onclick = (e) => { e.stopPropagation(); const b = e.currentTarget; listBtn(y, b, (on) => { b.innerHTML = on ? I.check : I.plus; }); };
    c.onclick = () => { $("#modalWrap").scrollTo({ top: 0, behavior: "smooth" }); openModal(y, true); };
    grid.append(c);
  });
  if (grid.children.length) sec.style.display = "";
}
function seasonPicker(seasons, cur, onPick) {
  // a scrollable row of season pills (swipe on phones, arrows on desktop) + an "All seasons" list for long-running shows.
  // Each season may carry have/total ("3 of 10 downloaded"): the pill shows a small count or "Not downloaded".
  const name = (s) => s.name || "Season " + s.season;
  const meta = (s) => s.total ? (s.have == null ? `${s.total} ep` : s.have >= s.total ? "" : s.have ? `${s.have}/${s.total}` : "Not downloaded") : "";
  const box = h(`<div class="season-pick${seasons.length < 2 ? " single" : ""}">
    <button type="button" class="sp-arrow sp-l" aria-label="Earlier seasons" tabindex="-1">${I.left}</button>
    <div class="sp-strip" role="tablist" aria-label="Seasons"></div>
    <button type="button" class="sp-arrow sp-r" aria-label="Later seasons" tabindex="-1">${I.right}</button>
    ${seasons.length >= 10 ? `<div class="season-dd"><button class="sd-btn" type="button" aria-label="All seasons"><span>All seasons</span><i>${I.down}</i></button><div class="sd-pop"></div></div>` : ""}
  </div>`);
  const strip = box.querySelector(".sp-strip"), pop = box.querySelector(".sd-pop");
  seasons.forEach((s) => {
    const m = meta(s);
    const b = h(`<button type="button" role="tab" class="sp-pill${s.season === cur ? " on" : ""}${s.have === 0 ? " none" : ""}" aria-selected="${s.season === cur}">
      <span>${esc(name(s))}</span>${m ? `<em>${esc(m)}</em>` : ""}</button>`);
    b.onclick = (e) => { e.stopPropagation(); onPick(s.season); };
    strip.append(b);
    if (pop) {
      const o = h(`<button type="button" class="${s.season === cur ? "on" : ""}">${esc(name(s))}${s.total || s.count ? ` <em>(${s.have != null && s.total ? `${s.have} of ${s.total} downloaded` : `${s.total || s.count} Episode${(s.total || s.count) === 1 ? "" : "s"}`})</em>` : ""}</button>`);
      o.onclick = (e) => { e.stopPropagation(); box.querySelector(".season-dd").classList.remove("open"); onPick(s.season); };
      pop.append(o);
    }
  });
  box.querySelector(".sd-btn")?.addEventListener("click", (e) => { e.stopPropagation(); const dd = box.querySelector(".season-dd"); dd.classList.toggle("open"); dd.querySelector(".on")?.scrollIntoView({ block: "nearest" }); });
  const edges = () => {
    const max = strip.scrollWidth - strip.clientWidth - 2;
    box.classList.toggle("can-l", strip.scrollLeft > 2); box.classList.toggle("can-r", strip.scrollLeft < max);
  };
  strip.addEventListener("scroll", edges, { passive: true });
  box.querySelector(".sp-l").onclick = (e) => { e.stopPropagation(); strip.scrollBy({ left: -strip.clientWidth * 0.8, behavior: "smooth" }); };
  box.querySelector(".sp-r").onclick = (e) => { e.stopPropagation(); strip.scrollBy({ left: strip.clientWidth * 0.8, behavior: "smooth" }); };
  // once it's on the page: bring the current season into view (without moving the page) and set the edge fades
  requestAnimationFrame(() => {
    const on = strip.querySelector(".on");
    if (on) strip.scrollLeft = Math.max(0, on.offsetLeft - (strip.clientWidth - on.offsetWidth) / 2);
    edges();
  });
  return box;
}
async function renderCatalogEpisodes(t, d, season) {
  const box = $("#mdEpisodes");
  if (!box) return;
  box.innerHTML = `<div class="md-section-head"><h3>Episodes</h3></div>
    <div class="md-season-line"></div><div class="ep-list"><div class="episode sk-ep"></div><div class="episode sk-ep"></div></div>`;
  box.querySelector(".md-section-head").append(seasonPicker(d.tmdbSeasons.map((s) => ({ season: s.season, name: s.name, count: s.episodes || s.episodeCount })), season, (s) => renderCatalogEpisodes(t, d, s)));
  const sname = d.tmdbSeasons.find((s) => s.season === season)?.name || `Season ${season}`;
  box.querySelector(".md-season-line").innerHTML = `<b>${esc(sname)}:</b>${ratingBadge(certOf(t) || certOf(d), "sm")}`;
  let j;
  try { j = await (await fetch(`/api/catalog/season?id=${t.tmdbId}&s=${season}`)).json(); } catch { j = { episodes: [] }; }
  if (modalTitle !== t) return;
  const list = box.querySelector(".ep-list");
  list.innerHTML = "";
  (j.episodes || []).forEach((ep) => { const row = h(`<div class="episode unavailable">
      <div class="ep-num">${ep.episode}</div>
      <div class="ep-thumb">${ep.thumb ? `<img loading="lazy" src="${esc(ep.thumb)}" alt="">` : `<div class="poster-fallback" style="background:var(--surface)"></div>`}</div>
      <div class="ep-main"><div class="ep-top"><span>${esc(ep.title)}</span><span class="ep-rt">${ep.runtime ? fmtMins(ep.runtime) : ""}</span></div>
      <div class="ep-desc">${esc(ep.description || "")}</div></div></div>`); list.append(row);
    window.NimbusComments?.episodeButton(row, t, { season, episode: ep.episode, title: ep.title }, { watched: false }); });
  if (!j.episodes?.length) list.innerHTML = `<p class="search-empty" style="padding:0">No episode info yet.</p>`;
  window.NimbusEpGet?.decorate(t, season, box, { owned: [], tmdb: j.episodes || [] });   // "Not downloaded" + Get (epget.js)
}
document.addEventListener("click", () => $$(".season-dd.open, .md-more-wrap.open").forEach((x) => x.classList.remove("open")));
function renderEpisodes(t, season) {
  const box = $("#mdEpisodes");
  const eps = t.episodes.filter((e) => e.season === season);
  const cur = resumeInfo(t)?.ep;
  prefetchMarkers(t, season);
  box.innerHTML = `<div class="md-section-head"><h3>Episodes</h3></div>
    <div class="md-season-line"><b>${seasonName(season)}:</b>${ratingBadge(certOf(t), "sm")}<span class="md-season-src">${srcChip(t, "sm")}</span></div><div class="ep-list"></div>`;
  box.querySelector(".md-section-head").append(seasonPicker(allSeasons(t), season, (s) => renderEpisodes(t, s)));
  const list = box.querySelector(".ep-list");
  eps.forEach((ep) => {
    const p = getProg(ep.videoPath);
    const thumb = ep.thumb || autoThumbs.get(ep.videoPath);
    const row = h(`<div class="episode${cur && cur.id === ep.id ? " current" : ""}">
      <div class="ep-num">${ep.episode}${ep.episodeEnd ? `–${ep.episodeEnd}` : ""}</div>
      <div class="ep-thumb">${thumb ? `<img loading="lazy" src="${esc(thumb)}" alt="">` : `<div class="ep-fallback poster-fallback" style="font-size:12px;background:var(--surface)"></div>`}
        <div class="ep-play">${I.play}</div>
        ${p && p.d ? `<div class="progress${p.done ? " done" : ""}" ${p.done ? 'title="Watched"' : ""}><i style="width:${p.done ? 100 : Math.min(100, (p.t / p.d) * 100)}%"></i></div>` : ""}</div>
      <div class="ep-main"><div class="ep-top"><span>${esc(ep.title)}</span><span class="ep-rt">${ep.runtime ? fmtMins(ep.runtime) : p ? fmtMins(Math.round(p.d / 60)) : ""}</span></div>
        <div class="ep-desc">${esc(ep.description || "")}</div>
        <div class="ep-file" ${absPath(ep.videoPath) ? `title="${esc(absPath(ep.videoPath))}"` : ""}>${folderOf(t)?.remote ? FICON.cloud : FICON.folder}<span class="ep-fn">${esc(ep.file || ep.videoPath.split("/").pop())}</span>${revealBtn(ep.videoPath, { label: "Show in Finder", cls: "link-btn ep-reveal" })}</div></div>
    </div>`);
    if (!thumb) needThumb(row.querySelector(".ep-thumb"), t, ep);
    row.onclick = (e) => { if (e.target.closest(".reveal-btn, [data-copy], .cm-ep-btn")) return; playTitle(t, ep); };
    row.dataset.ep = ep.episode; if (ep.episodeEnd) row.dataset.epEnd = ep.episodeEnd;
    list.append(row);
    window.NimbusComments?.episodeButton(row, t, ep, { watched: !!(p && p.done) });   // this episode's thread (comments.js)
  });
  window.NimbusEpGet?.decorate(t, season, box, { owned: eps });   // missing episodes as "Not downloaded" rows + Get (epget.js)
}
// The seasons you have plus every season TMDB knows (so a show's later seasons show up as "Not downloaded"), Specials last.
function allSeasons(t) {
  const have = new Map(seasonOrder(t).map((s) => [s, t.episodes.filter((e) => e.season === s).reduce((n, e) => n + 1 + Math.max(0, (e.episodeEnd || e.episode) - e.episode), 0)]));
  const tm = new Map((t._tmdbSeasons || []).map((x) => [x.season, x]));
  const all = [...new Set([...have.keys(), ...tm.keys()])].filter((s) => s !== 0 || have.has(0));
  all.sort((a, b) => (a === 0) - (b === 0) || a - b);
  return all.map((s) => {
    const x = tm.get(s), total = x ? (x.episodes || x.episodeCount || 0) : 0;
    return { season: s, name: x?.name && !/^Season \d+$/.test(x.name) ? x.name : seasonName(s), count: have.get(s) || 0,
             have: have.get(s) || 0, total: total ? Math.max(total, have.get(s) || 0) : 0 };
  });
}
function closeModal(instant) {
  const wrap = $("#modalWrap");
  if (!wrap.classList.contains("open")) return;
  if (M_PUSHED) { M_PUSHED = false; if (!instant && history.state?.modal) { try { M_BACKING = true; history.back(); setTimeout(() => { M_BACKING = false; }, 1500); } catch { M_BACKING = false; } } }
  clearTimeout(openModal._t);
  killVideo($("#modal video"));
  killTrailers($("#modal"));
  if (!instant) SFX.close();
  modalTitle = null;
  wrap.classList.remove("visible");
  const opener = MODAL_OPENER; MODAL_OPENER = null;
  const done = () => {
    wrap.classList.remove("open");
    if (!$("#player").classList.contains("open")) {
      lockScroll(false); overlayPauseHero(false);
      if (opener && opener.isConnected && !opener.closest(".clone")) { try { opener.focus({ preventScroll: true }); } catch {} }
    }
  };
  instant ? done() : setTimeout(done, 250);
}
$("#modalWrap").addEventListener("click", (e) => { if (e.target.id === "modalWrap") closeModal(); });

function moreLikeThis(t) {
  const others = AVAIL().filter((x) => x.id !== t.id);
  const score = (x) => x.genres.filter((g) => (t.genres || []).includes(g)).length * 10 + (x.type === t.type ? 1 : 0);
  return others.sort((a, b) => score(b) - score(a) || hue(t.id + a.id) - hue(t.id + b.id)).slice(0, 9);
}
/* ---------------------------------------------------------------- player */
const P = {};
function watchHash(t, ep) { return `#/watch/${encodeURIComponent(t.id)}${ep ? "?ep=" + encodeURIComponent(ep.id) : ""}`; }
function playTitle(t, ep, from) {
  if (!t.available) { hidePreview(true); return openModal(t); }
  if (t.type === "show" && !ep) ep = resumeInfo(t)?.ep || firstEp(t);
  if (t.type === "show" && !ep) return toast("This show has no episodes yet");
  const hash = watchHash(t, ep);
  history.pushState({ player: true }, "", hash);
  lastHash = location.hash;
  P.pushed = true;
  SFX.play();
  openPlayer(t, ep, from);
}
// a film in parts (CD1, CD2, ...): each part plays as the film with that part's file, then the next part follows
function filmParts(t) { const w = t && (t._whole || t); return w && w.type === "movie" && w.parts && w.parts.length > 1 && (!w.versions || !w.versions.length || w.videoPath === w.parts[0].videoPath) ? w.parts : null; }
function filmPart(t, i) {
  const w = t._whole || t, p = w.parts[i];
  return i === 0 ? w : { ...w, video: p.video, videoPath: p.videoPath, subtitles: [], _whole: w, _part: i };
}
function openPlayer(t, ep, from) {
  if (!ep && filmParts(t) && !t._whole && from == null) {   // resume in the part you were watching
    const ps = filmParts(t);
    for (let k = ps.length - 1; k >= 0; k--) {
      const pg = getProg(ps[k].videoPath);
      if (pg && pg.d) { t = filmPart(t, pg.t / pg.d < 0.95 ? k : Math.min(k + 1, ps.length - 1)); break; }
    }
  }
  hidePreview(true);
  stopPreviews();
  closeModal(true);
  if (P.video) saveProgress();
  clearTimers();
  const el = $("#player");
  el.className = "player open loading";
  pauseImgs(true);
  overlayPauseHero(true);
  lockScroll(true);
  P.t = t; P.ep = ep; P.countingDown = false; P.lastMove = performance.now();
  const src = ep ? ep.video : t.video;
  const path = ep ? ep.videoPath : t.videoPath;
  P.path = path;
  const subs = ep ? ep.subtitles : t.subtitles;
  const nxt = nextEp();
  el.innerHTML = `
    <video playsinline preload="auto">${subs.map((s, i) => `<track kind="subtitles" src="${esc(s.url)}" label="${esc(s.label)}" srclang="${esc(s.lang)}" data-i="${i}" data-path="${esc(s.path || "")}" data-offset="${+s.offset || 0}">`).join("")}</video>
    <div class="pl-subs"><div class="pl-subs-inner"></div></div>
    <div class="pl-spinner"></div>
    <div class="pl-center"></div>
    <div class="pl-error"><div><h2 class="pl-err-title">This file can't be played</h2>
      <p class="pl-err-text"></p>
      <button class="btn btn-white" style="margin-top:20px" data-a="close">Go back</button></div></div>
    <div class="pl-top"><button class="pl-back" data-a="close" title="Back to browse">${I.back}</button></div>
    <button class="pl-skip" type="button"><span>Skip Intro</span></button>
    <div class="pl-credits"></div>
    <div class="pl-menu"></div>
    <div class="pl-bottom">
      <div style="display:flex;align-items:center">
        <div class="pl-scrub"><div class="pl-scrub-track"><div class="pl-buffer"></div><div class="pl-played"></div><div class="pl-knob"></div></div><div class="pl-thumb"></div><div class="pl-tip"></div></div>
        <div class="pl-time">0:00</div>
      </div>
      <div class="pl-controls">
        <button class="pl-btn" data-a="toggle" title="Play (space)">${I.play}</button>
        <button class="pl-btn" data-a="rew" title="Back 10s (←)">${I.rew}<span class="num">10</span></button>
        <button class="pl-btn" data-a="fwd" title="Forward 10s (→)">${I.fwd}<span class="num">10</span></button>
        <div class="pl-vol"><button class="pl-btn" data-a="mute" title="Mute (m)">${I.vol}</button><input type="range" min="0" max="1" step="0.02" value="${store.get("volume", 1)}"></div>
        <div class="pl-name">${ep ? `<b>${esc(t.title)}</b><span>S${ep.season}:E${ep.episode} “${esc(ep.title)}”</span>` : `<b>${esc(t.title)}</b>`}</div>
        ${CAN_MANAGE && MARKERS_OK !== false ? `<button class="pl-btn pl-marks-btn" data-a="marks" title="Intro &amp; credits markers">${FLAG_ICON}</button>` : ""}
        <button class="pl-btn" data-a="speed" title="Playback speed">${I.speed}</button>
        <button class="pl-btn" data-a="subs" title="Subtitles">${I.subs}</button>
        ${ep ? `<button class="pl-btn" data-a="eps" title="Episodes (E)">${I.eps}</button>` : ""}
        ${nxt ? `<button class="pl-btn" data-a="next" title="Next episode">${I.next}</button>` : ""}
        ${window.NimbusCast ? NimbusCast.buttonsHtml() : ""}
        <button class="pl-btn" data-a="fs" title="Full screen (f)">${document.fullscreenElement ? I.fsExit : I.fs}</button>
      </div>
    </div>`;
  P.mse?.destroy(); P.mse = null; P.plan = null;
  const v = (P.video = el.querySelector("video"));
  window.NimbusCast?.attach(el, v, { path, title: t.title, subtitle: ep ? `S${ep.season} E${ep.episode} · ${ep.title || ""}` : "", poster: (ep && ep.still) || t.backdrop || t.poster || "" });
  SUBS.track = null; SUBS.el = null; SUBS.offset = 0; SUBS.preview = false;
  applySubStyle();
  v.volume = store.get("volume", 1);
  v.muted = false;
  const prog = getProg(path);
  const start = from != null ? from : prog && prog.t / prog.d < 0.95 ? prog.t : 0;   // resume at the exact second
  setTimeout(() => autoSubs(path, subs), 1500);
  startPlayback(v, path, src, start);
  bumpPlays(t.id);

  const on = (ev, fn) => v.addEventListener(ev, (e) => { if (P.video === v) fn(e); });
  on("waiting", () => el.classList.add("loading"));
  on("playing", () => el.classList.remove("loading"));
  on("canplay", () => el.classList.remove("loading"));
  on("play", () => { setPlayIcon(); wake(); });
  on("pause", () => { setPlayIcon(); saveProgress(); wake(); });
  on("timeupdate", onTime);
  // timeupdate can be as slow as 250 ms+ (and much slower in background tabs): tick the skip / credits rule on our own
  // 250 ms clock too, so the buttons land on the marker rather than up to a second after it
  clearInterval(P.markTick);
  P.markTick = setInterval(() => { if (P.video !== v) return clearInterval(P.markTick); if (!v.paused) onTime(); }, 250);
  on("progress", drawBuffer);
  on("volumechange", () => {
    el.querySelector('[data-a="mute"]').innerHTML = v.muted || v.volume === 0 ? I.mute : I.vol;
    el.querySelector(".pl-vol input").value = v.muted ? 0 : v.volume;
  });
  on("ended", onEnded);
  on("error", () => showPlayError());
  v.addEventListener("click", () => { if (closeMenu()) return; togglePlay(true); });
  v.addEventListener("dblclick", toggleFs);

  el.onclick = (e) => {
    const a = e.target.closest("[data-a]")?.dataset.a;
    if (!a) return;
    if (a === "close") return closePlayer();
    if (a === "toggle") togglePlay();
    if (a === "rew") seekBy(-10);
    if (a === "fwd") seekBy(10);
    if (a === "mute") v.muted = !v.muted;
    if (a === "fs") toggleFs();
    if (a === "cast") window.NimbusCast?.click();
    if (a === "next") goNext();
    if (a === "eps" && window.NimbusPlayerEps) return NimbusPlayerEps.toggle();   // compact side panel (playereps.js)
    if (a === "eps" || a === "subs" || a === "speed" || a === "marks") openMenu(a);
  };
  el.querySelector(".pl-vol input").oninput = (e) => { v.volume = +e.target.value; v.muted = v.volume === 0; store.set("volume", v.volume); };
  el.querySelector(".pl-skip").onclick = (e) => { e.stopPropagation(); doSkip(); };
  P.markers = null; P.markRefetched = false; P.creditsState = null; P.creditsDismissed = false; P.skipTo = null; P.skipShownAt = 0;
  loadMarkers(path);
  el.onmousemove = wake;
  el.ontouchstart = wake;
  bindScrub();
  loadScrubPreviews(path);
  P.saveTimer = setInterval(() => { if (P.video && !P.video.paused) saveProgress(); }, 1000);
  on("seeked", saveProgress);
  wake();
}
/* ---------------------------------------------------------------- play anything
   MP4/WebM play directly. Everything else (MKV, AVI, HEVC, AC3/DTS…) is repackaged by
   ffmpeg on the server into fragmented MP4 and fed to MediaSource here, so seeking,
   resume-to-the-second and the full duration all behave like a normal file. */
const MSClass = window.ManagedMediaSource || window.MediaSource;
const CAPS = (() => {
  const v = document.createElement("video");
  const ms = (c, kind = "video") => { try { return !!MSClass && MSClass.isTypeSupported(`${kind}/mp4; codecs="${c}"`); } catch { return false; } };
  const native = (c) => !!v.canPlayType(`video/mp4; codecs="${c}"`);
  return {
    mse: !!MSClass, h264: ms("avc1.640029") || native("avc1.640029"), hevc: ms("hvc1.1.6.L120.90") || ms("hev1.1.6.L120.90"),
    av1: ms("av01.0.08M.08"), vp9: ms("vp09.00.40.08"), aac: true, opus: ms("opus", "audio"),
    ac3: ms("ac-3", "audio") || native("ac-3"), eac3: ms("ec-3", "audio") || native("ec-3"), flac: ms("flac", "audio"),
  };
})();
function showPlayError(kind) {
  const el = $("#player"); if (!el) return;
  el.classList.remove("loading");
  const plan = P.plan;
  const title = el.querySelector(".pl-err-title"), text = el.querySelector(".pl-err-text");
  if (plan && !plan.ffmpeg) {
    title.textContent = "One quick install needed for this file";
    text.innerHTML = `This is a <b>${esc((P.path || "").split(".").pop().toUpperCase())}</b> file, which browsers can't open by themselves. Install the free <b>ffmpeg</b> tool once and ${esc(BRAND)} will convert it on the fly:<br>
      <code class="pl-code">brew install ffmpeg</code><br>Paste that into Terminal, then restart ${esc(BRAND)}.`;
  } else if (kind === "stream") {
    title.textContent = "Couldn't start this video";
    text.innerHTML = `${esc(BRAND)} couldn't stream this file right now. If it's on Google Drive, check Drive is still connected, then try again.`;
  } else if (kind === "mse") {
    title.textContent = "This browser can't stream this file";
    text.innerHTML = `This browser can't play this file. Open it in the ${esc(BRAND)} app, which plays every format directly.`;
  } else {
    title.textContent = "This file can't be played";
    text.innerHTML = `The file may be damaged or use a very unusual format. Try opening it in the ${esc(BRAND)} app.`;
  }
  el.querySelector(".pl-error").classList.add("show");
}
async function fetchPlan(path, opts = {}) {
  const q = new URLSearchParams({ v: path, caps: JSON.stringify(CAPS) });
  const lang = STATE.prefs?.audioLang; if (lang) q.set("lang", lang);
  if (opts.audio != null) q.set("audio", opts.audio);
  if (opts.vt) q.set("vt", "1");
  if (opts.mse) q.set("mse", "1");   // quality.js: one MediaSource for the whole film, so quality can change without stopping
  const key = q.toString(), hit = PLAN_CACHE.get(key);
  if (hit && Date.now() - hit.at < 30000) { PLAN_CACHE.delete(key); return hit.p; }   // warmed by prefetchPlan: used once
  try { const r = await fetch("/api/play?" + q); return r.ok ? await r.json() : null; } catch { return null; }
}
/* The title window (and a hover card that stays put) asks for the play plan of what Play would start, so pressing Play
   skips that round trip (the server probes the file for it). Used once, forgotten after 30 s. */
const PLAN_CACHE = new Map();
function prefetchPlan(t) {
  try {
    if (!t || !t.available || !window.fetch) return;
    let ep = null;
    if (t.type === "show") ep = resumeInfo(t)?.ep || firstEp(t);
    const path = ep ? ep.videoPath : t.videoPath;
    if (!path) return;
    const opts = MSClass && window.NimbusQuality ? { mse: true } : {};
    const q = new URLSearchParams({ v: path, caps: JSON.stringify(CAPS) });
    const lang = STATE.prefs?.audioLang; if (lang) q.set("lang", lang);
    if (opts.mse) q.set("mse", "1");
    const key = q.toString(), hit = PLAN_CACHE.get(key);
    if (hit && Date.now() - hit.at < 20000) return;
    const p = fetch("/api/play?" + q).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    PLAN_CACHE.set(key, { at: Date.now(), p });
    if (PLAN_CACHE.size > 8) PLAN_CACHE.delete(PLAN_CACHE.keys().next().value);
  } catch {}
}
async function startPlayback(v, path, src, start, opts = {}) {
  const el = $("#player");
  if (MSClass && window.NimbusQuality && opts.mse == null) opts = { ...opts, mse: true };
  const origin = !opts.keepTracks && opts.audio == null ? window.NimbusLang?.loadOrigin(P.t) : null;
  let plan = await fetchPlan(path, opts);
  if (P.video !== v) return;
  if (plan && plan.mode === "stream" && plan.vcopy && MSClass && !MSClass.isTypeSupported(plan.mime)) plan = await fetchPlan(path, { ...opts, vt: true });
  if (P.video !== v) return;
  if (plan && !opts.keepTracks && opts.audio == null && window.NimbusLang) {   // preferred audio language (lang.js)
    await origin;
    if (P.video !== v) return;
    const best = NimbusLang.pick(plan.audio, NimbusLang.wanted(P.t), (a) => a.index);
    if (best != null && best !== plan.audioIdx) {
      const p2 = await fetchPlan(path, { ...opts, audio: best, vt: opts.vt || (plan.vcopy && plan.mode === "stream" && MSClass && !MSClass.isTypeSupported(plan.mime)) });
      if (P.video !== v) return;
      if (p2) plan = p2;
    }
  }
  if (plan && window.NimbusQuality && NimbusQuality.prepare) plan = NimbusQuality.prepare(plan, opts);   // starting quality (Settings → Playback)
  P.plan = plan;
  if (!opts.keepTracks) {
    (plan?.embeddedSubs || []).forEach((sb) => addTrack(sb, false));
    applySubPref();
    pairSubsWithAudio();
  }
  if (!plan || plan.mode === "direct") {
    v.addEventListener("loadedmetadata", () => { if (start > 0) v.currentTime = start; applySubPref(); if (!opts.keepTracks) pairSubsWithAudio(); }, { once: true });
    v.src = src;
    v.play().catch(() => el.classList.add("paused"));
    return;
  }
  if (!MSClass) return showPlayError("mse");
  try {
    P.mse = new MseStream(v, plan, path);
    await P.mse.open(start);
    if (P.video !== v) return;
    applySubPref();
    if (!opts.keepTracks) pairSubsWithAudio();
    v.play().catch(() => el.classList.add("paused"));
  } catch (e) { if (P.video === v) showPlayError(e && e.message === "stream failed" ? "stream" : plan.ffmpeg ? "mse" : null); }
}
class MseStream {
  constructor(video, plan, path) {
    Object.assign(this, { v: video, plan, path, audio: plan.audioIdx, gen: 0, ctrl: null, from: null, retries: 0, dead: false });
    this.sid = Math.random().toString(36).slice(2, 12);
  }
  open(start) {
    return new Promise((resolve, reject) => {
      this.ms = new MSClass();
      this.url = URL.createObjectURL(this.ms);
      if (window.ManagedMediaSource && this.ms instanceof window.ManagedMediaSource) this.v.disableRemotePlayback = true;
      this.ms.addEventListener("sourceopen", () => {
        try {
          this.ms.duration = this.plan.duration || 36000;
          this.sb = this.ms.addSourceBuffer(this.plan.mime);
          this.mime = this.plan.mime;
          this.sb.mode = "segments";
        } catch (e) { return reject(e); }
        this.onSeeking = () => this.ensure(this.v.currentTime);
        this.v.addEventListener("seeking", this.onSeeking);
        this.firstData = { resolve, reject };
        this.load(start, true);
      }, { once: true });
      this.v.src = this.url;
    });
  }
  destroy() {
    this.dead = true; this.gen++;
    try { this.ctrl?.abort(); } catch {}
    if (this.onSeeking) this.v.removeEventListener("seeking", this.onSeeking);
    try { URL.revokeObjectURL(this.url); } catch {}
  }
  ranges() { const out = []; try { const b = this.sb.buffered; for (let i = 0; i < b.length; i++) out.push([b.start(i), b.end(i)]); } catch {} return out; }
  isBuffered(t) { return this.ranges().some(([a, b]) => t >= a - 0.25 && t < b - 0.4); }
  loadedTo() { return this.ranges().reduce((m, [, b]) => Math.max(m, b), 0); }
  ahead() { const t = this.v.currentTime; const r = this.ranges().find(([a, b]) => t >= a - 0.25 && t <= b); return r ? r[1] - t : 0; }
  ensure(t) {
    if (this.dead || this.isBuffered(t)) return;
    // the running stream will reach t soon - don't restart it
    if (this.from != null && t >= this.from - 0.5 && t <= Math.max(this.loadedTo(), this.from) + 25) return;
    this.load(t);
  }
  idle() { return new Promise((r) => { if (!this.sb || !this.sb.updating) return r(); this.sb.addEventListener("updateend", () => r(), { once: true }); }); }
  async evict(hard) {
    const keep = hard ? 8 : 45, t = this.v.currentTime;
    for (const [a, b] of this.ranges()) {
      const end = Math.min(b, t - keep);
      if (end - a > 1) { await this.idle(); try { this.sb.remove(a, end); } catch {} await this.idle(); }
    }
  }
  async append(buf) {
    await this.idle();
    try { this.sb.appendBuffer(buf); }
    catch (e) {
      if (e.name !== "QuotaExceededError") throw e;
      await this.evict(true); await this.idle(); this.sb.appendBuffer(buf);
    }
    await this.idle();
  }
  async setAudio(i, codec) {
    this.audio = i;
    this.plan.acopy = codec === "aac";
    const t = this.v.currentTime;
    this.gen++; try { this.ctrl?.abort(); } catch {}
    await this.idle();
    try { if (this.ms.readyState === "open") this.sb.abort(); this.sb.remove(0, Infinity); } catch {}
    await this.idle();
    this.from = null;
    this.load(t);
  }
  /** quality.js: carry on from ~5 s ahead in another rendition (same SourceBuffer, the picture never stops). */
  async switchLevel(lv) {
    if (this.dead) return;
    const t = this.v.currentTime, end = this.loadedTo();
    const at = this.isBuffered(t) ? Math.min(end, t + 5) : t;
    const mime = lv.mime || this.plan.mime;
    Object.assign(this.plan, { q: lv.q || null, vcopy: lv.vcopy, acopy: lv.acopy, mime });
    this.gen++; try { this.ctrl?.abort(); } catch {}
    await this.idle();
    try {
      if (this.ms.readyState === "open") this.sb.abort();
      if (end > at + 0.1) { this.sb.remove(at, Infinity); await this.idle(); }
      if (mime !== this.mime && this.sb.changeType) this.sb.changeType(mime);
      this.mime = mime;
    } catch {}
    this.switches = (this.switches || []).filter((s) => s.at < at).concat([{ at, level: lv.id }]);
    this.from = null; this.retries = 0;
    this.load(at, !this.started, true);   // switched before the first picture: that load still owes open() its answer
  }
  /** media seconds fetched per wall-clock second while actually downloading (Auto's "can the connection keep up"). */
  rate() { const m = this.meter; if (!m) return null; const secs = (performance.now() - m.t0 - m.idle) / 1000; const r = this.ranges().find(([a, b]) => m.start >= a - 0.5 && m.start <= b); return secs > 3 && r ? (r[1] - m.start) / secs : null; }
  levelAt(t) { let id = null; for (const s of this.switches || []) if (s.at <= t + 0.05) id = s.level; return id; }
  async load(t, first = false, quiet = false) {
    const gen = ++this.gen;
    try { this.ctrl?.abort(); } catch {}
    const ctrl = (this.ctrl = new AbortController());
    this.from = t;
    if (!quiet) $("#player")?.classList.add("loading");
    const q = new URLSearchParams({ v: this.path, start: Math.max(0, t).toFixed(3), sid: this.sid, vc: this.plan.vcopy ? "1" : "0",
      ac: this.plan.acopy ? "1" : "0", audio: this.audio ?? "" });
    if (this.plan.q) q.set("q", this.plan.q);   // quality.js: shrink to 1080p / 720p / 480p / saver as it streams
    let res = null;
    for (let attempt = 0; attempt < 2 && !res; attempt++) {
      try {
        const r = await fetch("/api/stream?" + q, { signal: ctrl.signal });
        if (r.ok) res = r; else if (r.status >= 400 && r.status < 500) break; else await sleep(700);   // a 400 won't fix itself
      } catch (e) { if (ctrl.signal.aborted) return; await sleep(700); }
    }
    if (gen !== this.gen || this.dead) return;
    if (!res) { if (first) this.firstData.reject(new Error("stream failed")); else showPlayError("stream"); return; }
    const realStart = parseFloat(res.headers.get("X-Stream-Start") || t) || 0;
    this.from = realStart;
    await this.idle();
    if (gen !== this.gen) return;
    try { if (this.ms.readyState === "open") this.sb.abort(); this.sb.timestampOffset = realStart; }
    catch (e) { if (first) return this.firstData.reject(e); }
    const reader = res.body.getReader();
    let got = false;
    this.meter = { t0: performance.now(), idle: 0, start: realStart };
    try {
      while (true) {
        const { value, done } = await reader.read();
        if (gen !== this.gen || this.dead) { reader.cancel().catch(() => {}); return; }
        if (done) break;
        if (this.meter) this.meter.bytes = (this.meter.bytes || 0) + value.byteLength;
        await this.append(value);
        if (!got && this.loadedTo() > 0) {
          got = true;
          if (first) { if (t > 0) this.v.currentTime = Math.max(realStart, t); this.started = true; this.firstData.resolve(); }
        }
        while (gen === this.gen && !this.dead && this.ahead() > 100) { const w = performance.now(); await sleep(700); await this.evict(false); if (this.meter) this.meter.idle += performance.now() - w; }  // stay ~100 s ahead
        if (gen !== this.gen || this.dead) { reader.cancel().catch(() => {}); return; }
      }
    } catch (e) {
      if (gen !== this.gen || this.dead || ctrl.signal.aborted) return;
      if (first && !got) return this.firstData.reject(e);
    }
    if (gen !== this.gen || this.dead) return;
    this.meter = null;   // fetched to the end: nothing left to measure
    const dur = this.plan.duration || 0;
    if (dur && this.loadedTo() < dur - 1.5 && this.retries < 3) { this.retries++; return this.load(this.loadedTo()); }  // stream cut short - carry on
    await this.idle();
    try { if (this.ms.readyState === "open") this.ms.endOfStream(); } catch {}
  }
}
async function switchAudio(i) {
  const plan = P.plan, v = P.video; if (!plan || !v) return;
  const a = plan.audio.find((x) => x.index === i); if (!a) return;
  STATE.prefs = { ...(STATE.prefs || {}), audioLang: a.lang };
  queueState({ prefs: { audioLang: a.lang } });
  window.NimbusLang?.rememberShow(P.t, a.lang);   // series memory: the next episodes of this show use it too
  plan.audioIdx = i;
  pairSubsWithAudio(true);
  if (P.mse) { await P.mse.setAudio(i, a.codec); return; }
  // direct-play file: switch to the streamed version with the chosen track
  const t = v.currentTime, wasPaused = v.paused;
  v.pause(); v.removeAttribute("src"); v.load();
  await startPlayback(v, P.path, null, t, { audio: i, keepTracks: true });
  if (wasPaused) v.pause();
}

function nextEp() {
  if (!P.ep) return null;
  const eps = P.t.episodes;
  const i = eps.indexOf(eps.find((e) => e.id === P.ep.id));
  return eps.slice(i + 1).find((e) => !covers(P.ep, e)) || null;
}
function bumpPlays(id) { STATE.plays = { ...STATE.plays, [id]: (STATE.plays[id] || 0) + 1 }; queueState({ plays: STATE.plays }); }
function saveProgress() { const v = P.video; if (v && v.duration && v.currentTime > 1) setProg(P.path, v.currentTime, v.duration, P.t.id); }
function setPlayIcon() { const b = $('#player [data-a="toggle"]'); if (b) b.innerHTML = P.video.paused ? I.play : I.pause; }
function togglePlay(flash) {
  const v = P.video;
  if (window.NimbusCast?.active) { NimbusCast.toggle(); return; }   // casting: this screen is the remote
  v.paused ? v.play() : v.pause();
  if (flash) { const c = $("#player .pl-center"); c.innerHTML = v.paused ? I.pause : I.play; c.classList.remove("flash"); void c.offsetWidth; c.classList.add("flash"); }
}
function seekBy(s) {
  const v = P.video;
  if (window.NimbusCast?.active) NimbusCast.seekBy(s);
  v.currentTime = Math.max(0, Math.min((v.duration || 0) - 0.5, v.currentTime + s));
  const c = $("#player .pl-center");
  c.innerHTML = s < 0 ? I.rew : I.fwd; c.classList.remove("flash"); void c.offsetWidth; c.classList.add("flash");
  wake();
}
function toggleFs() {
  const el = $("#player");
  if (document.fullscreenElement) document.exitFullscreen?.();
  else (el.requestFullscreen || el.webkitRequestFullscreen)?.call(el);
}
document.addEventListener("fullscreenchange", () => { const b = $('#player [data-a="fs"]'); if (b) b.innerHTML = document.fullscreenElement ? I.fsExit : I.fs; });
function cueLift() { /* subtitles are drawn by Nimbus now; the layer lifts via CSS when controls show */ }
function wake() {
  const el = $("#player");
  P.lastMove = performance.now();
  el.querySelector(".pl-skip")?.classList.remove("dim");
  el.classList.remove("idle");
  cueLift(true);
  clearTimeout(P.idleTimer);
  P.idleTimer = setTimeout(() => { if (P.video && !P.video.paused && !$("#player .pl-menu.open")) { el.classList.add("idle"); cueLift(false); } }, 3000);
}
function onTime() {
  const v = P.video, el = $("#player");
  if (!v.duration) return;
  const pct = (v.currentTime / v.duration) * 100;
  el.querySelector(".pl-played").style.width = pct + "%";
  el.querySelector(".pl-knob").style.left = pct + "%";
  el.querySelector(".pl-time").textContent = fmtTime(v.duration - v.currentTime);
  updateSkip(v, el);
  updateCredits(v, el);
}
function drawBuffer() {
  const v = P.video;
  if (!v.duration || !v.buffered.length) return;
  let end = 0;
  for (let i = 0; i < v.buffered.length; i++) if (v.buffered.start(i) <= v.currentTime + 1) end = v.buffered.end(i);
  $("#player .pl-buffer").style.width = (end / v.duration) * 100 + "%";
}
/* Progress-bar previews: a small rounded picture of the moment under the pointer (server: /api/previews, one
   picture every 10 s tiled into sheets). Asked for when the player opens; while they're still being made the bar
   just shows the time, and we look again a little later. */
function loadScrubPreviews(path) {
  P.previews = null; clearTimeout(P.prevPoll);
  const nxt = nextEp();
  let tries = 0;
  const ask = () => fetch(`/api/previews?v=${encodeURIComponent(path)}${nxt && nxt.videoPath ? "&next=" + encodeURIComponent(nxt.videoPath) : ""}`)
    .then((r) => (r.ok ? r.json() : null)).then((j) => {
      if (P.path !== path || !j) return;
      if (j.ready) { P.previews = j; j.sheets.forEach((u) => { const im = new Image(); im.src = u; }); }
      else if (j.pending && ++tries < 90) P.prevPoll = setTimeout(ask, 8000);
    }).catch(() => {});
  ask();
}
function showScrubPreview(p, on) {
  const s = $("#player .pl-scrub"); if (!s) return;
  const th = s.querySelector(".pl-thumb"), pv = P.previews, d = P.video && P.video.duration;
  if (!on || !pv || !d) { th.classList.remove("on"); return; }
  const i = Math.min(pv.count - 1, Math.max(0, Math.floor((p * d) / pv.interval)));
  const per = pv.cols * pv.rows, k = i % per, W = th.offsetWidth || 192, H = th.offsetHeight || 108;
  th.style.backgroundImage = `url("${pv.sheets[Math.floor(i / per)]}")`;
  th.style.backgroundSize = `${pv.cols * W}px ${pv.rows * H}px`;
  th.style.backgroundPosition = `${-(k % pv.cols) * W}px ${-Math.floor(k / pv.cols) * H}px`;
  // keep it on screen at the ends of the bar
  const tw = s.getBoundingClientRect().width, x = Math.max(W / 2, Math.min(tw - W / 2, p * tw));
  th.style.left = x + "px";
  th.style.setProperty("--dx", `${Math.max(-W / 2 + 14, Math.min(W / 2 - 14, p * tw - x))}px`);
  th.classList.add("on");
}
function bindScrub() {
  const s = $("#player .pl-scrub"), tip = s.querySelector(".pl-tip"), track = s.querySelector(".pl-scrub-track");
  const at = (e) => { const r = track.getBoundingClientRect(); return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)); };
  const hover = (p) => { tip.style.left = p * 100 + "%"; tip.textContent = fmtTime(p * (P.video.duration || 0)); showScrubPreview(p, true); };
  s.onmousemove = (e) => hover(at(e));
  s.onmouseleave = () => { if (!s.onpointermove) showScrubPreview(0, false); };
  s.onpointerdown = (e) => {
    s.setPointerCapture(e.pointerId);
    s.classList.add("dragging");
    const move = (ev) => { const p = at(ev); hover(p); P.video.currentTime = p * (P.video.duration || 0); onTime(); };
    move(e);
    s.onpointermove = move;
    s.onpointerup = s.onpointercancel = () => {
      s.onpointermove = null; s.classList.remove("dragging"); showScrubPreview(0, false);
      if (window.NimbusCast?.active) NimbusCast.seek(P.video.currentTime || 0);    // casting: the TV jumps there
    };
  };
}
function onEnded() {
  const v = P.video;
  setProg(P.path, v.duration, v.duration, P.t.id);
  const ps = !P.ep && filmParts(P.t), pi = P.t._part || 0;
  if (ps && pi + 1 < ps.length) { openPlayer(filmPart(P.t, pi + 1), null, 0); return; }   // straight on to the next part
  // never moves on by itself: the card stays until Next Episode is pressed (or the player is closed)
  if (nextEp()) { P.countingDown = true; P.creditsDismissed = false; showCredits(true); }
  else if (P.ep || !P.creditsState) setTimeout(closePlayer, 1200);
  else showCredits(true);
}
function goNext() {
  const nxt = nextEp(); if (!nxt) return;
  clearTimeout(P.nextTimer); clearTimeout(P.markPoll);
  history.replaceState({ player: true }, "", watchHash(P.t, nxt));
  lastHash = location.hash;
  openPlayer(P.t, nxt, 0);
}
function openMenu(kind) {
  const menu = $("#player .pl-menu"), v = P.video;
  if (menu.classList.contains("open") && menu.dataset.kind === kind) return closeMenu();
  menu.dataset.kind = kind;
  menu.className = "pl-menu open" + (kind === "eps" ? " episodes" : "");
  if (kind === "subs") {
    const tracks = [...v.textTracks];
    const on = tracks.indexOf(SUBS.track);
    menu.innerHTML = `<h4>Subtitles</h4><button class="${on < 0 ? "on" : ""}" data-s="-1">Off</button>`
      + tracks.map((t, i) => {
        const p = trackEl(t)?.dataset.path || "";
        const del = CAN_MANAGE && p && !p.startsWith("embedded/");
        const btn = `<button class="${i === on ? "on" : ""}" data-s="${i}">${esc(t.label || t.language || "Track " + (i + 1))}</button>`;
        return del ? `<div class="pl-subrow">${btn}<button class="pl-bin" data-del="${i}" title="Delete this subtitle file" aria-label="Delete subtitle">${BIN}</button></div>` : btn;
      }).join("")
      + `<div class="pl-sep"></div>`
      + ((P.plan?.audio?.length || 0) > 1 ? `<button class="pl-find" data-audio>🔊 Audio <span class="pl-dim">${esc(audioLabel(P.plan.audio.find((a) => a.index === P.plan.audioIdx)))}</span></button>` : "")
      + (SUBS.track && SUBS.el?.dataset.path && SYNCING.has(SUBS.el.dataset.path) ? `<button class="pl-find" disabled><span class="pl-spin"></span> Syncing to the audio…</button>`
        : SUBS.track && AUTOSYNC_OK && SUBS.el?.dataset.path ? `<button class="pl-find" data-autosync-go>✨ Auto-sync to audio</button>` : "")
      + (SUBS.track ? `<button class="pl-find" data-timing>⏱ Timing <span class="pl-dim">${fmtOff(SUBS.offset)}</span></button>` : "")
      + `<button class="pl-find" data-style>Aa Appearance</button>`
      + (CAN_MANAGE ? `<button class="pl-find" data-find>🔎 Find subtitles online</button>`
        : tracks.length ? "" : `<p style="padding:6px 20px 10px;color:#888;font-size:13px;max-width:260px">No subtitles for this one yet.</p>`);
    menu.onclick = async (e) => {
      const bin = e.target.closest("[data-del]");
      if (bin) {
        e.stopPropagation();
        if (!bin.classList.contains("sure")) {
          menu.querySelectorAll(".pl-bin.sure").forEach((x) => { x.classList.remove("sure"); x.innerHTML = BIN; });
          bin.classList.add("sure"); bin.textContent = "Delete?"; return;
        }
        const track = tracks[+bin.dataset.del], path = trackEl(track)?.dataset.path;
        bin.disabled = true; bin.textContent = "…";
        try {
          const r = await api("/api/subs/delete", { path, video: P.path });
          removeSubTracks([path]);
          syncSubs(P.path, r.subtitles);
          toast("Subtitle deleted");
          menu.classList.remove("open"); openMenu("subs");
        } catch (err) { toast(err.message); bin.disabled = false; bin.classList.remove("sure"); bin.innerHTML = BIN; }
        return;
      }
      if (e.target.closest("[data-find]")) return subsOnline(menu);
      if (e.target.closest("[data-style]")) return subsStylePanel(menu);
      if (e.target.closest("[data-audio]")) return audioPanel(menu);
      if (e.target.closest("[data-timing]")) return subsTimingPanel(menu);
      if (e.target.closest("[data-autosync-go]")) { subsTimingPanel(menu); const as = menu.querySelector("[data-autosync]"); if (as) autoSyncSubs(as, menu.querySelector(".pl-autosync-msg")); return; }
      const b = e.target.closest("[data-s]"); if (!b) return;
      const i = +b.dataset.s;
      setSubTrack(i < 0 ? null : tracks[i]);
      store.set("subLabel", i < 0 ? null : tracks[i].label);
      store.set("subOffByUser", i < 0);   // a deliberate "Off" — don't auto-enable subtitles for foreign audio
      closeMenu();
    };
  } else if (kind === "speed") {
    const speeds = [0.5, 0.75, 1, 1.25, 1.5, 2];
    menu.innerHTML = `<h4>Playback Speed</h4>` + speeds.map((s) => `<button class="${v.playbackRate === s ? "on" : ""}" data-r="${s}">${s === 1 ? "1x (Normal)" : s + "x"}</button>`).join("")
      + (MEDIAINFO_OK === false ? "" : `<div class="pl-sep"></div><button class="pl-find" data-tech>ⓘ Technical details</button>`);
    menu.onclick = (e) => {
      if (e.target.closest("[data-tech]")) { e.stopPropagation(); return techPanel(menu); }
      const b = e.target.closest("[data-r]"); if (b) { v.playbackRate = +b.dataset.r; closeMenu(); }
    };
  } else if (kind === "eps") {
    const season = P.ep.season;
    const t = P.t;
    menu.innerHTML = `<h4>${t.seasons.length > 1 ? `<select class="season-select" style="font-size:15px">${seasonOrder(t).map((s) => `<option ${s === season ? "selected" : ""} value="${s}">${seasonName(s)}</option>`).join("")}</select>` : seasonName(season)}</h4><div class="eplist"></div>`;
    const fill = (s) => {
      menu.querySelector(".eplist").innerHTML = t.episodes.filter((e) => e.season === s).map((e) =>
        `<button class="pl-ep ${e.id === P.ep.id ? "on" : ""}" data-ep="${esc(e.id)}"><span>${e.episode}</span><span>${esc(e.title)}</span></button>`).join("");
    };
    fill(season);
    const sel = menu.querySelector("select");
    if (sel) { sel.onclick = (e) => e.stopPropagation(); sel.onchange = () => fill(+sel.value); }
    menu.onclick = (e) => {
      const b = e.target.closest("[data-ep]"); if (!b) return;
      const ep = t.episodes.find((x) => x.id === b.dataset.ep);
      history.replaceState({ player: true }, "", watchHash(t, ep)); lastHash = location.hash;
      openPlayer(t, ep);
    };
  } else if (kind === "marks") {
    renderMarksMenu(menu);
  }
  wake();
}
/* ---------------------------------------------------------------- subtitle renderer
   Nimbus draws subtitles itself (the browser's built-in ones can't be styled much).
   The chosen track runs in "hidden" mode so we get its cues and paint them in .pl-subs. */
const SUBS = { track: null, offset: 0, el: null, preview: false };
let AUTOSYNC_OK = true;   // false once the server says it doesn't have /api/subs/autosync (older server.py)
const SUB_STYLE_DEFAULT = { size: 100, color: "#ffffff", font: "rounded", bold: false, bg: "box", bgOpacity: 55, edge: "shadow", raise: 0 };
const subStyle = () => ({ ...SUB_STYLE_DEFAULT, ...(STATE.prefs?.subStyle || store.get("subStyle", {})) });
const fmtOff = (o) => (o ? `${o > 0 ? "+" : ""}${o.toFixed(1)}s` : "in sync");
function trackEl(track) { return P.video ? [...P.video.querySelectorAll("track")].find((t) => t.track === track) : null; }
function setSubTrack(track) {
  const v = P.video; if (!v) return;
  if (SUBS.track) SUBS.track.oncuechange = null;
  [...v.textTracks].forEach((t) => (t.mode = t === track ? "hidden" : "disabled"));
  SUBS.track = track;
  SUBS.el = track ? trackEl(track) : null;
  SUBS.offset = SUBS.el ? +SUBS.el.dataset.offset || 0 : 0;
  if (track) {
    track.oncuechange = renderSubs;
    const ready = () => { shiftCues(SUBS.offset); renderSubs(); };
    if (track.cues && track.cues.length) ready();
    SUBS.el?.addEventListener("load", ready, { once: true });
  }
  renderSubs();
}
function shiftCues(off) {
  const tr = SUBS.track; if (!tr || !tr.cues) return;
  for (const c of tr.cues) {
    if (c._s0 === undefined) { c._s0 = c.startTime; c._e0 = c.endTime; }
    c.startTime = Math.max(0, c._s0 + off);   // speed (fps) fixes are applied server-side in the subtitle file itself
    c.endTime = Math.max(0.01, c._e0 + off);
  }
}
function cueHTML(text) {
  // keep <i>/<b>/<u>, drop every other tag (VTT voice/class tags, ASS {\an8} codes), escape the rest
  let t = String(text).replace(/\{\\[^}]*\}/g, "");
  t = esc(t).replace(/&lt;(\/?)(i|b|u)&gt;/gi, "<$1$2>").replace(/&lt;[^&]*?&gt;/g, "");
  return t.replace(/\n/g, "<br>");
}
function renderSubs() {
  const box = $("#player .pl-subs-inner"); if (!box) return;
  const cues = SUBS.track && SUBS.track.activeCues ? [...SUBS.track.activeCues] : [];
  let html = cues.map((c) => `<span class="sub-line">${cueHTML(c.text)}</span>`).join("");
  if (!html && SUBS.preview) html = `<span class="sub-line">This is how your subtitles will look.<br><i>Adjust until it's comfy.</i></span>`;
  box.innerHTML = html;
}
function applySubStyle() {
  const layer = $("#player .pl-subs"); if (!layer) return;
  const st = subStyle();
  const fonts = { rounded: '"Nunito", ui-rounded, system-ui, sans-serif', classic: '"Helvetica Neue", Arial, sans-serif',
    serif: 'Georgia, "Times New Roman", serif', mono: 'ui-monospace, Menlo, Consolas, monospace', condensed: '"Arial Narrow", "Roboto Condensed", Arial, sans-serif' };
  const edges = { none: "none", shadow: "0 2px 6px rgba(0,0,0,.9), 0 0 2px rgba(0,0,0,.9)",
    outline: "-2px -2px 0 #000, 2px -2px 0 #000, -2px 2px 0 #000, 2px 2px 0 #000, 0 2px 0 #000, 0 -2px 0 #000, 2px 0 0 #000, -2px 0 0 #000",
    raised: "1px 1px 0 #000, 2px 2px 0 #000, 3px 3px 4px rgba(0,0,0,.6)" };
  const a = st.bgOpacity / 100;
  layer.style.setProperty("--sub-scale", st.size / 100);
  layer.style.setProperty("--sub-color", st.color);
  layer.style.setProperty("--sub-font", fonts[st.font] || fonts.rounded);
  layer.style.setProperty("--sub-weight", st.bold ? 900 : 700);
  layer.style.setProperty("--sub-shadow", edges[st.edge] || edges.shadow);
  layer.style.setProperty("--sub-bg", st.bg === "none" ? "transparent" : `rgba(0,0,0,${a})`);
  layer.style.setProperty("--sub-pad", st.bg === "none" ? "0" : st.bg === "full" ? ".18em .6em" : ".12em .45em");
  layer.style.setProperty("--sub-raise", st.raise + "%");
  layer.classList.toggle("full-bg", st.bg === "full");
}
function saveSubStyle(patch) {
  const st = { ...subStyle(), ...patch };
  STATE.prefs = { ...(STATE.prefs || {}), subStyle: st };
  store.set("subStyle", st);
  queueState({ prefs: { subStyle: st } });
  applySubStyle();
}
let offsetSaveT;
function setSubOffset(off) {
  off = Math.max(-600, Math.min(600, Math.round(off * 10) / 10));
  SUBS.offset = off;
  if (SUBS.el) SUBS.el.dataset.offset = off;
  shiftCues(off);
  renderSubs();
  clearTimeout(offsetSaveT);
  const path = SUBS.el?.dataset.path;
  if (path) offsetSaveT = setTimeout(() => api("/api/subs/offset", { path, offset: off }).then(() => {
    syncOffsetInLib(path, off);
  }).catch(() => {}), 600);
  const lbl = $("#player .pl-off-val"); if (lbl) lbl.textContent = fmtOff(off);
}
function syncOffsetInLib(path, off) {
  for (const t of LIB) {
    (t.subtitles || []).forEach((x) => { if (x.path === path) x.offset = off; });
    (t.episodes || []).forEach((e) => (e.subtitles || []).forEach((x) => { if (x.path === path) x.offset = off; }));
  }
}
function audioPanel(menu) {
  menu.className = "pl-menu open finder";
  const cur = P.plan.audioIdx;
  menu.innerHTML = `<h4 class="pl-find-head"><button class="pl-back-btn" data-back>‹</button> Audio</h4>`
    + P.plan.audio.map((a) => `<button class="${a.index === cur ? "on" : ""}" data-ai="${a.index}">${esc(audioLabel(a))}</button>`).join("");
  menu.onclick = (e) => {
    e.stopPropagation();
    if (e.target.closest("[data-back]")) { menu.className = "pl-menu"; return openMenu("subs"); }
    const b = e.target.closest("[data-ai]"); if (!b) return;
    closeMenu();
    if (+b.dataset.ai !== cur) { switchAudio(+b.dataset.ai); toast(`Audio: ${audioLabel(P.plan.audio.find((a) => a.index === +b.dataset.ai))}`); }
  };
}
const audioLabel = (a) => (!a ? "" : window.NimbusLang ? NimbusLang.trackLabel(a) : a.label || "");
/** Foreign-language audio → turn on full subtitles in your language; audio in your language → forced subs only (lang.js prefs). */
function pairSubsWithAudio(userSwitched) {
  const L = window.NimbusLang, v = P.video, plan = P.plan;
  if (!L || !v || !plan || !(plan.audio || []).length) return;
  const pr = L.prefs(); if (!pr.autoSubs) return;
  const a = plan.audio.find((x) => x.index === plan.audioIdx); const al = L.norm(a && a.lang);
  if (!al) return;
  const tracks = [...v.textTracks], mine = (t) => L.norm(t.language) === pr.subLang, forced = (t) => /forced/i.test(t.label || "");
  if (al !== pr.subLang) {
    if (SUBS.track && !forced(SUBS.track) && !userSwitched) return;   // you already have subtitles on
    if (!userSwitched && store.get("subOffByUser", false)) return;      // you switched subtitles off yourself
    const tr = tracks.find((t) => mine(t) && !forced(t));
    if (tr) setSubTrack(tr);
  } else if (!SUBS.track || (userSwitched && SUBS.track && mine(SUBS.track) && !forced(SUBS.track) && !store.get("subLabel", null))) {
    const tr = tracks.find((t) => mine(t) && forced(t));
    if (tr) setSubTrack(tr); else if (userSwitched && SUBS.track && !store.get("subLabel", null)) setSubTrack(null);
  }
}
function subsTimingPanel(menu) {
  menu.className = "pl-menu open finder timing";
  menu.innerHTML = `<h4 class="pl-find-head"><button class="pl-back-btn" data-back>‹</button> Subtitle timing</h4>
    <div class="pl-timing">
      <div class="pl-off-val">${fmtOff(SUBS.offset)}</div>
      ${AUTOSYNC_OK ? `<button class="pl-autosync" data-autosync>✨ Auto-sync to audio</button><div class="pl-autosync-msg" aria-live="polite"></div>` : ""}
      <div class="pl-off-btns">
        <button data-d="-1">−1s</button><button data-d="-0.1">−0.1s</button><button data-d="0.1">+0.1s</button><button data-d="1">+1s</button>
      </div>
      <p class="pl-note">Words show up <b>before</b> people speak? Press <b>+</b>. <b>After</b>? Press <b>−</b>.<br>
        Shortcut while watching: <b>[</b> and <b>]</b>. The fix is saved for this subtitle file.</p>
      <button class="pl-reset" data-reset>Reset to in sync</button>
    </div>`;
  menu.onclick = (e) => {
    e.stopPropagation();
    if (e.target.closest("[data-back]")) { menu.className = "pl-menu"; return openMenu("subs"); }
    const d = e.target.closest("[data-d]"); if (d) setSubOffset(SUBS.offset + +d.dataset.d);
    if (e.target.closest("[data-reset]")) setSubOffset(0);
    const as = e.target.closest("[data-autosync]"); if (as) autoSyncSubs(as, menu.querySelector(".pl-autosync-msg"));
    wake();
  };
}
/* Auto-sync: the server lines the subtitle up with the film's speech (POST /api/subs/autosync) and returns an
   offset plus a speed factor; we apply both and save them like a manual timing fix. */
async function autoSyncSubs(btn, msg) {
  const path = SUBS.el?.dataset.path, video = P.path;
  if (!path || !video || btn.disabled) return;
  btn.disabled = true; btn.classList.add("busy");
  btn.innerHTML = `<span class="pl-spin"></span> Listening to the audio…`;
  if (msg) msg.textContent = "Usually a few seconds (longer for Google Drive files).";
  let j = null, missing = false;
  try {
    const r = await fetch("/api/subs/autosync", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: video, track: path }) });
    if (r.status === 404 || (r.headers.get("content-type") || "").includes("text/html")) missing = true;
    else j = await r.json().catch(() => null);
  } catch { j = null; }
  if (!btn.isConnected && !j) return;
  btn.disabled = false; btn.classList.remove("busy");
  if (missing) { AUTOSYNC_OK = false; btn.remove(); if (msg) msg.textContent = "Auto-sync needs the newest Nimbus — restart it to use this."; return; }
  if (j && j.ok && j.applied && j.method !== "none") {
    const off = applySyncResult(video, j);
    btn.innerHTML = `✓ Synced (${fmtOff(off)}${j.method === "fps" ? ", speed fixed" : ""})`;
    if (msg) msg.textContent = j.confidence != null && j.confidence < 0.5 ? "Low confidence — fine-tune below if it's still off." : "";
  } else {
    btn.innerHTML = "✨ Try auto-sync again";
    if (msg) msg.textContent = j && j.error ? `Couldn't sync — ${j.error}. Adjust manually below.` : "Couldn't sync — adjust manually below.";
  }
}
/* Apply a server sync result: if the subtitle's URL changed (speed fix baked in server-side) reload the track,
   otherwise just move the cues by the new offset. Returns the offset now in effect. */
function applySyncResult(video, j) {
  if (Array.isArray(j.subtitles)) syncSubs(video, j.subtitles);
  if (P.path !== video) return j.offset || 0;
  const entry = (j.subtitles || []).find((x) => x.path === j.track);
  const cur = P.video ? [...P.video.querySelectorAll("track")].find((t) => t.dataset.path === j.track) : null;
  if (entry && cur && cur.getAttribute("src") !== entry.url) {
    const wasOn = SUBS.track === cur.track;
    removeSubTracks([j.track]);
    addTrack(entry, wasOn);
    return +entry.offset || 0;
  }
  if (cur && SUBS.track === cur.track) setSubOffset(+j.offset || 0);
  else if (cur) cur.dataset.offset = +j.offset || 0;
  return +j.offset || 0;
}
/* After a download the server may sync it in the background: poll and refresh the track when it's done. */
const SYNCING = new Set();
async function watchSync(video, path) {
  if (!path || SYNCING.has(path)) return;
  SYNCING.add(path); refreshSubsMenu();
  let seenRunning = false;
  try {
    for (let i = 0; i < 60; i++) {
      await new Promise((r) => setTimeout(r, i ? 2000 : 800));
      const st = await fetch(`/api/subs/syncstatus?path=${encodeURIComponent(path)}`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
      if (!st) break;
      if (st.state === "running") { seenRunning = true; continue; }
      if (st.state === "done") {
        // the cached result comes back instantly with the fresh subtitle list (incl. any new URL)
        const j = await fetch("/api/subs/autosync", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: video, track: path }) }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
        if (j && j.ok && j.applied && j.method !== "none") { const off = applySyncResult(video, j); if (P.path === video) toast(`Subtitles synced to the audio (${fmtOff(off)})`); }
        break;
      }
      if (st.state === "error" || (st.state === "idle" && (seenRunning || i > 2))) break;
    }
  } finally { SYNCING.delete(path); refreshSubsMenu(); }
}
function refreshSubsMenu() {
  const m = $("#player .pl-menu.open");
  if (m && m.dataset.kind === "subs" && !m.classList.contains("finder")) { m.classList.remove("open"); openMenu("subs"); }
}
function subsStylePanel(menu) {
  const st = subStyle();
  SUBS.preview = true; renderSubs();
  menu.className = "pl-menu open finder styling";
  const seg = (k, opts) => `<div class="pl-seg" data-k="${k}">${opts.map(([v, n]) => `<button data-v="${v}" class="${String(st[k]) === String(v) ? "on" : ""}">${n}</button>`).join("")}</div>`;
  menu.innerHTML = `<h4 class="pl-find-head"><button class="pl-back-btn" data-back>‹</button> Subtitle appearance</h4>
    <div class="pl-style">
      <label>Size <span class="pl-dim" data-show="size">${st.size}%</span></label>
      <input type="range" min="50" max="220" step="5" value="${st.size}" data-r="size">
      <label>Text colour</label>
      <div class="pl-swatches">${["#ffffff", "#ffe14d", "#7ce8ff", "#9dff9d", "#ffb3d9", "#c9c9c9"].map((c) => `<button data-c="${c}" style="background:${c}" class="${st.color === c ? "on" : ""}"></button>`).join("")}</div>
      <label>Background</label>
      ${seg("bg", [["none", "None"], ["box", "Behind text"], ["full", "Full box"]])}
      <label>Background opacity <span class="pl-dim" data-show="bgOpacity">${st.bgOpacity}%</span></label>
      <input type="range" min="0" max="100" step="5" value="${st.bgOpacity}" data-r="bgOpacity">
      <label>Font</label>
      ${seg("font", [["rounded", "Rounded"], ["classic", "Classic"], ["serif", "Serif"], ["mono", "Mono"], ["condensed", "Narrow"]])}
      <label>Edge</label>
      ${seg("edge", [["shadow", "Shadow"], ["outline", "Outline"], ["raised", "Raised"], ["none", "None"]])}
      <label class="pl-check"><input type="checkbox" data-b="bold" ${st.bold ? "checked" : ""}> Extra bold</label>
      <label>Position <span class="pl-dim" data-show="raise">${st.raise ? "+" + st.raise + "%" : "Default"}</span></label>
      <input type="range" min="0" max="40" step="1" value="${st.raise}" data-r="raise">
      <button class="pl-reset" data-reset>Reset to default</button>
    </div>`;
  const show = (k, v) => { const x = menu.querySelector(`[data-show="${k}"]`); if (x) x.textContent = k === "raise" ? (+v ? "+" + v + "%" : "Default") : v + "%"; };
  menu.querySelectorAll("[data-r]").forEach((r) => (r.oninput = () => { saveSubStyle({ [r.dataset.r]: +r.value }); show(r.dataset.r, r.value); }));
  menu.querySelector("[data-b]").onchange = (e) => saveSubStyle({ bold: e.target.checked });
  menu.onclick = (e) => {
    e.stopPropagation();
    if (e.target.closest("[data-back]")) { SUBS.preview = false; renderSubs(); menu.className = "pl-menu"; return openMenu("subs"); }
    const sw = e.target.closest("[data-c]");
    if (sw) { saveSubStyle({ color: sw.dataset.c }); menu.querySelectorAll("[data-c]").forEach((b) => b.classList.toggle("on", b === sw)); }
    const sb = e.target.closest(".pl-seg button");
    if (sb) { saveSubStyle({ [sb.parentElement.dataset.k]: sb.dataset.v }); sb.parentElement.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === sb)); }
    if (e.target.closest("[data-reset]")) { saveSubStyle({ ...SUB_STYLE_DEFAULT }); subsStylePanel(menu); }
    wake();
  };
}

/* ---------------------------------------------------------------- online subtitles (OpenSubtitles + SubDL) */
const SUB_LANG_CHOICES = [["en", "English"], ["es", "Spanish"], ["fr", "French"], ["de", "German"], ["it", "Italian"], ["pt", "Portuguese"],
  ["pt-br", "Portuguese (BR)"], ["ro", "Romanian"], ["nl", "Dutch"], ["pl", "Polish"], ["tr", "Turkish"], ["ar", "Arabic"], ["ru", "Russian"],
  ["ja", "Japanese"], ["ko", "Korean"], ["zh-cn", "Chinese"], ["hi", "Hindi"], ["sv", "Swedish"], ["da", "Danish"], ["no", "Norwegian"],
  ["fi", "Finnish"], ["el", "Greek"], ["he", "Hebrew"], ["hu", "Hungarian"], ["cs", "Czech"], ["uk", "Ukrainian"], ["vi", "Vietnamese"], ["id", "Indonesian"]];
const BIN = '<svg viewBox="0 0 24 24"><path d="M4.5 7h15M9.5 7V4.8c0-.4.3-.8.8-.8h3.4c.5 0 .8.4.8.8V7M6.5 7l.9 12.2c0 .5.5.8 1 .8h7.2c.5 0 .9-.3 1-.8L17.5 7M10 11v5.5M14 11v5.5"/></svg>';
/** take deleted subtitle files out of the running player (switching subtitles off if one was showing) */
function removeSubTracks(paths) {
  const v = P.video; if (!v || !paths?.length) return;
  for (const el of [...v.querySelectorAll("track")]) {
    if (!paths.includes(el.dataset.path)) continue;
    if (SUBS.track === el.track) { setSubTrack(null); store.set("subLabel", null); }
    el.remove();
  }
}
function addTrack(sub, show) {
  const v = P.video; if (!v) return;
  const exists = [...v.querySelectorAll("track")].find((t) => t.getAttribute("src") === sub.url);
  const el = exists || h(`<track kind="subtitles" src="${esc(sub.url)}" label="${esc(sub.label)}" srclang="${esc(sub.lang)}">`);
  if (!exists) v.append(el);
  el.dataset.path = sub.path || ""; el.dataset.offset = +sub.offset || 0;
  if (show) setTimeout(() => { setSubTrack(el.track); store.set("subLabel", sub.label); }, 50);
}
async function subsOnline(menu) {
  const path = P.path;
  const lang = SUBCFG.langs?.[0] || "en";
  const langName = SUB_LANG_CHOICES.find((x) => x[0] === lang)?.[1] || lang;
  let tab = store.get("subTab", "all");
  menu.innerHTML = `<h4 class="pl-find-head"><button class="pl-back-btn" data-back>‹</button> Find ${esc(langName)} subtitles</h4>
    <div class="pl-tabs" role="tablist"></div>
    <div class="pl-results"><div class="pl-spin"></div></div>`;
  menu.classList.add("finder");
  let all = [], errors = [];
  const tabsEl = menu.querySelector(".pl-tabs"), box = menu.querySelector(".pl-results");
  if (!ONLINE) { box.innerHTML = `<p class="pl-note">You're offline — subtitles can be found once you're back online. Subtitle files next to the video still work.</p>`; return; }
  const synced = (r) => (r.hashMatch ? 0 : r.synced ? 1 : 2);
  const ordered = (list) => {
    const os = list.filter((r) => r.provider === "OpenSubtitles"), sd = list.filter((r) => r.provider !== "OpenSubtitles");
    // OpenSubtitles: synced first, then most downloaded. SubDL has no counts: same-release first, otherwise its own order.
    const osS = [...os].sort((a, b) => synced(a) - synced(b) || (b.downloads || 0) - (a.downloads || 0));
    const sdS = sd.map((r, i) => [r, i]).sort((a, b) => synced(a[0]) - synced(b[0]) || a[1] - b[1]).map((x) => x[0]);
    if (tab === "OpenSubtitles") return osS;
    if (tab === "SubDL") return sdS;
    return [...osS, ...sdS].map((r, i) => [r, i]).sort((a, b) => synced(a[0]) - synced(b[0]) || a[1] - b[1]).map((x) => x[0]);
  };
  const draw = () => {
    const n = { all: all.length, OpenSubtitles: all.filter((r) => r.provider === "OpenSubtitles").length, SubDL: all.filter((r) => r.provider === "SubDL").length };
    const tabs = [["all", "All"], ...(SUBCFG.os ? [["OpenSubtitles", "OpenSubtitles"]] : []), ...(SUBCFG.subdl ? [["SubDL", "SubDL"]] : [])];
    if (!tabs.some((t) => t[0] === tab)) tab = "all";
    tabsEl.innerHTML = tabs.length > 2 || tabs.length === 2 ? tabs.map(([k, l]) => `<button class="${k === tab ? "on" : ""}" data-tab="${k}">${l}${all.length ? ` <small>${n[k]}</small>` : ""}</button>`).join("") : "";
    if (!all.length) return;
    const list = ordered(all);
    box.innerHTML = (list.length ? list.map((r) => `<button class="pl-sub" data-sub="${esc(r.id)}" data-lang="${esc(r.lang)}" data-hash="${r.hashMatch ? 1 : 0}">
      <span class="ps-top"><b>${esc(r.language)}</b>${r.hashMatch ? `<i class="ps-tag sync">✓ Synced to your file</i>` : r.synced ? `<i class="ps-tag sync">✓ Same release</i>` : ""}${r.hi ? `<i class="ps-tag">CC</i>` : ""}${r.trusted ? `<i class="ps-tag ok">Trusted</i>` : ""}${r.ai ? `<i class="ps-tag ai">AI</i>` : ""}<i class="ps-src">${esc(r.provider)}</i></span>
      <span class="ps-rel">${esc(r.release || "Untitled release")}</span>
      ${r.provider === "OpenSubtitles" ? `<span class="ps-dl">⬇ ${(r.downloads || 0).toLocaleString()} download${r.downloads === 1 ? "" : "s"}</span>` : ""}</button>`).join("")
      : `<p class="pl-note">Nothing from ${esc(tab)} for this one.</p>`)
      + (errors.length ? `<p class="pl-note">${errors.map(esc).join("<br>")}</p>` : "");
  };
  menu.onclick = (e) => {
    e.stopPropagation();
    if (e.target.closest("[data-back]")) { menu.classList.remove("finder"); menu.classList.remove("open"); return openMenu("subs"); }
    const tb = e.target.closest("[data-tab]");
    if (tb) { tab = tb.dataset.tab; store.set("subTab", tab); box.scrollTop = 0; return draw(); }
    const r = e.target.closest("[data-sub]"); if (!r || r.disabled) return;
    downloadSub(menu, r, path);
  };
  if (!SUBCFG.os && !SUBCFG.subdl) await loadSubsConfig();
  if (!SUBCFG.os && !SUBCFG.subdl) {
    box.innerHTML = `<p class="pl-note">Add a free <b>OpenSubtitles</b> or <b>SubDL</b> key in <b>Settings</b> and subtitles are one click away.</p>`;
    return;
  }
  draw();
  let j = {};
  try { j = await (await fetch(`/api/subs/search?video=${encodeURIComponent(path)}&langs=${encodeURIComponent(lang)}`)).json(); }
  catch { j = { error: "Couldn't reach the server." }; }
  if (P.path !== path || !menu.classList.contains("finder")) return;
  if (j.offline || j.error === "offline" || (Array.isArray(j.errors) && j.errors.length && j.errors.every((x) => /offline|internet|network/i.test(x)) && !(j.results || []).length)) {
    setOnline(false); box.innerHTML = `<p class="pl-note">You're offline — try again once you're back online.</p>`; return;
  }
  if (j.error) { box.innerHTML = `<p class="pl-note err">⚠️ ${esc(j.error)}</p>`; return; }
  if (!(j.results || []).length) { box.innerHTML = `<p class="pl-note">No ${esc(langName)} subtitles found for this one.</p>`; return; }
  all = j.results; errors = j.errors || [];
  draw();
}
async function downloadSub(menu, btn, path) {
  const rel = btn.querySelector(".ps-rel");
  const old = rel.textContent;
  menu.querySelectorAll("[data-sub]").forEach((b) => (b.disabled = true));
  btn.classList.add("busy"); rel.textContent = "Downloading…";
  try {
    const r = await api("/api/subs/download", { video: path, id: btn.dataset.sub, lang: btn.dataset.lang, hashMatch: btn.dataset.hash === "1" });
    const saved = r.subtitles.find((x) => x.url.endsWith(encodeURIComponent(r.saved.split("/").pop()))) || r.subtitles[r.subtitles.length - 1];
    syncSubs(path, r.subtitles);
    if (P.path === path) removeSubTracks(r.removed);
    if (P.path === path && saved) addTrack(saved, true);
    toast(`${saved?.label || "Subtitles"} added ✓`);
    if (saved?.path && AUTOSYNC_OK && btn.dataset.hash !== "1") watchSync(path, saved.path);
    menu.classList.remove("finder"); closeMenu();
  } catch (e) {
    rel.textContent = old; btn.classList.remove("busy");
    menu.querySelectorAll("[data-sub]").forEach((b) => (b.disabled = false));
    let n = menu.querySelector(".pl-note.err");
    if (!n) { n = h(`<p class="pl-note err"></p>`); menu.querySelector(".pl-results").prepend(n); }
    n.textContent = "⚠️ " + e.message;
  }
}
/** keep the in-memory library in step so the new track is there next time without a reload */
function syncSubs(path, subs) {
  for (const t of LIB) {
    if (t.type === "movie" && t.videoPath === path) t.subtitles = subs;
    if (t.type === "show") t.episodes.forEach((e) => { if (e.videoPath === path) e.subtitles = subs; });
  }
  if (P.ep && P.ep.videoPath === path) P.ep.subtitles = subs;
  else if (P.t && P.t.videoPath === path) P.t.subtitles = subs;
}
async function autoSubs(path, hadSubs) {
  if (!CAN_MANAGE || !SUBCFG.auto || !(SUBCFG.os || SUBCFG.subdl)) return;
  const want = (SUBCFG.langs?.[0] || "en").slice(0, 2);
  if (hadSubs.some((s) => (s.lang || "").slice(0, 2) === want)) return;
  try {
    const r = await api("/api/subs/auto", { video: path });
    if (!r.added || P.path !== path) return;
    syncSubs(path, r.subtitles);
    const saved = r.subtitles.find((x) => x.url.endsWith(encodeURIComponent(r.saved.split("/").pop())));
    removeSubTracks(r.removed);
    if (saved) { addTrack(saved, true); toast(`${saved.label} subtitles added ✓`); if (saved.path && AUTOSYNC_OK) watchSync(path, saved.path); }
  } catch (e) { if (/limit/i.test(e.message)) toast(e.message); }
}
function closeMenu() {
  if (SUBS.preview) { SUBS.preview = false; renderSubs(); }
  const m = $("#player .pl-menu.open"); if (m) { m.className = "pl-menu"; return true; } return false;
}
function applySubPref() {
  const want = store.get("subLabel", null);
  const tr = [...P.video.textTracks].find((t) => want && t.label === want) || null;
  setSubTrack(tr);
}
function clearTimers() { clearInterval(P.saveTimer); clearTimeout(P.idleTimer); clearTimeout(P.nextTimer); clearTimeout(P.markPoll); clearInterval(P.markTick); clearTimeout(P.prevPoll); }
function closePlayer() {
  if (P.pushed) { P.pushed = false; history.back(); return; }
  history.replaceState(null, "", "#/");
  route(true);
}
function teardownPlayer() {
  pauseImgs(false);
  saveProgress();
  flushState();
  clearTimers();
  if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
  P.mse?.destroy(); P.mse = null; P.plan = null;
  window.NimbusCast?.detach();
  if (P.video) { P.video.pause(); P.video.removeAttribute("src"); P.video.load(); }
  P.video = null;
  const el = $("#player");
  el.className = "player";
  el.innerHTML = "";
  P.pushed = false;
  if (!$("#modalWrap").classList.contains("open")) { lockScroll(false); overlayPauseHero(false); }
}

/* ---------------------------------------------------------------- skip intro / recap, next episode, credits
   Markers come from the server (/api/markers: detected per episode, or set by the host). A title's own
   skipIntro (set in the editor) is the fallback.                                                         */
let MARKERS_OK = null;   // null = unknown, false = this server has no /api/markers
const markersPrefetched = new Set();
/* Host only, fire-and-forget: ask the server to work out Skip Intro / credits for a season as soon as it's
   opened in the details window, so markers are ready before the first episode starts. */
function prefetchMarkers(t, season) {
  if (!CAN_MANAGE || MARKERS_OK === false || !t || !t.id || !t.episodes?.length) return;
  const key = t.id + "|" + season;
  if (markersPrefetched.has(key)) return;
  markersPrefetched.add(key);
  fetch(`/api/markers/prefetch?title=${encodeURIComponent(t.id)}&season=${encodeURIComponent(season)}`, { cache: "no-store" }).catch(() => {});
}
const FLAG_ICON = '<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 21V4"/><path d="M5 4h11l-2 4 2 4H5"/></svg>';
async function loadMarkers(path, tries = 0) {
  clearTimeout(P.markPoll);
  if (MARKERS_OK === false || !path) return;
  let j = null, failed = false;
  try {
    const r = await fetch(`/api/markers?id=${encodeURIComponent(path)}`, { cache: "no-store" });
    if (r.status === 404 || (r.headers.get("content-type") || "").includes("text/html")) { MARKERS_OK = false; $("#player .pl-marks-btn")?.remove(); return; }
    j = await r.json();
    MARKERS_OK = true;
  } catch { j = null; failed = true; }
  if (P.path !== path) return;
  if (j && !j.error) { P.markers = j; if (!j.pending) MARK_CACHE.set(path, j); }
  // keep asking while the server is still detecting (every 2 s while playing — the intro is often found within
  // seconds and published before the credits), and retry a few network hiccups —
  // a single failed request used to mean no Skip Intro for the whole episode
  const again = j?.pending || (failed && tries < 6);
  if (again) P.markPoll = setTimeout(function poll() {
    if (P.path !== path) return;
    if (P.video && !P.video.paused) loadMarkers(path, failed ? tries + 1 : 0); else P.markPoll = setTimeout(poll, 5000);
  }, failed ? 5000 : 2000);
}
function curMarks() {
  const m = P.markers || {};
  const okRange = (r) => r && isFinite(+r.end) && +r.end > (+r.start || 0);
  const intro = okRange(m.intro) ? m.intro : okRange(P.t?.skipIntro) ? P.t.skipIntro : null;
  const recap = okRange(m.recap) ? m.recap : null;
  const credits = m.credits && isFinite(+m.credits.start) ? m.credits : null;
  return { intro, recap, credits };
}
/* Detected markers tend to land a second or two after the intro / credits really start (the fingerprint only
   matches once the music is loud enough), so the buttons show a little early. Same values as the Mac app,
   Android and API_NOTES.md "Skip Intro / Next Episode timing". */
const MARKER_LEAD = 2.5;
const CREDITS_LEAD = 4;
function updateSkip(v, el) {
  const mk = curMarks(), ct = v.currentTime, btn = el.querySelector(".pl-skip");
  if (!mk.credits && !P.markRefetched && v.duration > 0 && ct / v.duration > 0.8 && P.path) { P.markRefetched = true; loadMarkers(P.path); }
  if (!btn) return;
  let skip = null;
  // MARKER_LEAD: show the button a beat before the marker so it is on screen when the intro actually starts
  // (same rule as the Mac app and API_NOTES.md "Skip Intro / Next Episode timing")
  if (mk.recap && ct >= (+mk.recap.start || 0) - MARKER_LEAD && ct < +mk.recap.end - 0.8) skip = { label: "Skip Recap", to: +mk.recap.end };
  else if (mk.intro && ct >= (+mk.intro.start || 0) - MARKER_LEAD && ct < +mk.intro.end - 0.8) skip = { label: "Skip Intro", to: +mk.intro.end };
  P.skipTo = skip ? skip.to : null;
  if (!skip) { btn.classList.remove("show", "dim"); P.skipShownAt = 0; return; }
  if (!btn.classList.contains("show")) { P.skipShownAt = performance.now(); btn.classList.remove("dim"); }
  btn.querySelector("span").textContent = skip.label;
  btn.classList.add("show");
  // like Netflix: fades back after a few seconds without the mouse moving, but stays clickable while in range
  const quiet = performance.now() - Math.max(P.lastMove || 0, P.skipShownAt || 0);
  btn.classList.toggle("dim", quiet > 6000 && !btn.matches(":hover"));
}
function doSkip() {
  const v = P.video; if (!v || P.skipTo == null) return;
  v.currentTime = Math.min(P.skipTo, (v.duration || P.skipTo) - 0.5);
  $("#player .pl-skip")?.classList.remove("show", "dim");
  wake();
}
function creditsStart(v) {
  const mk = curMarks();
  if (mk.credits) return Math.min(+mk.credits.start - CREDITS_LEAD, v.duration - 1);
  // no marker: the later of "last 60 s" and "92 % through" (as the Mac app)
  return v.duration > 180 ? Math.max(v.duration - 60, v.duration * 0.92) : Infinity;
}
function updateCredits(v, el) {
  const cs = creditsStart(v);
  if (v.currentTime < cs) {
    if (P.creditsState && !P.countingDown) hideCredits();
    P.creditsDismissed = false;
    return;
  }
  if (!P.creditsState && !P.creditsDismissed && !P.countingDown) showCredits(false);
}
function hideCredits() {
  clearTimeout(P.nextTimer);
  const box = $("#player .pl-credits");
  if (box) { box.classList.remove("show"); box.innerHTML = ""; }
  P.creditsState = null;
}
/** credits reached: episodes get the up-next card + a "Next Episode" button (no countdown: it only moves on when
    pressed; Watch Credits just hides the card); films get ways back to browsing */
function showCredits(ended) {
  const box = $("#player .pl-credits"); if (!box) return;
  const nxt = nextEp();
  clearTimeout(P.nextTimer);
  if (nxt) {
    const img = nxt.thumb || autoThumbs.get(nxt.videoPath) || landscapeImg(P.t);
    box.innerHTML = `
      <div class="cr-card">
        <div class="cr-thumb">${img ? `<img src="${esc(img)}" alt="">` : fallbackArt(P.t)}</div>
        <div class="cr-text"><small>Next Episode</small><b>S${nxt.season}:E${nxt.episode} ${esc(nxt.title || "")}</b>
          ${nxt.description ? `<p>${esc(nxt.description.slice(0, 120))}${nxt.description.length > 120 ? "…" : ""}</p>` : ""}</div>
      </div>
      <div class="cr-actions">
        ${ended ? "" : `<button class="cr-credits" type="button" data-cr="watch">Watch Credits</button>`}
        <button class="cr-next" type="button" data-cr="next"><span class="cr-label">${I.next}Next Episode</span></button>
      </div>`;
    P.creditsState = { kind: "next" };
  } else {
    box.innerHTML = `
      <div class="cr-actions">
        ${ended ? "" : `<button class="cr-credits" type="button" data-cr="watch">Watch Credits</button>`}
        <button class="cr-more" type="button" data-cr="more">More Like This</button>
        <button class="cr-next cr-white" type="button" data-cr="browse"><span class="cr-label">${I.back}Back to Browse</span></button>
      </div>`;
    P.creditsState = { kind: "end" };
  }
  box.onclick = (e) => {
    e.stopPropagation();
    const a = e.target.closest("[data-cr]")?.dataset.cr; if (!a) return;
    if (a === "next") goNext();
    if (a === "watch") { P.creditsDismissed = true; hideCredits(); wake(); }
    if (a === "browse") closePlayer();
    if (a === "more") { const t = P.t; closePlayer(); setTimeout(() => { openModal(t); setTimeout(() => $("#modal .more-section")?.scrollIntoView({ block: "start" }), 700); }, 350); }
  };
  box.classList.add("show");
}
function renderMarksMenu(menu) {
  const v = P.video, mk = curMarks();
  const t = (x) => (x == null ? "—" : fmtTime(x));
  menu.innerHTML = `<h4>Intro &amp; credits</h4>
    <p class="pl-dim" style="padding:0 20px 8px;font-size:13px;max-width:280px">Fix the Skip Intro and Next Episode timing for this ${P.ep ? "episode" : "film"}. Now: ${fmtTime(v.currentTime)}</p>
    <button class="pl-find" data-mk="istart">Intro starts here <span class="pl-dim">${t(P.mkDraftStart ?? mk.intro?.start)}</span></button>
    <button class="pl-find" data-mk="iend">Intro ends here <span class="pl-dim">${t(mk.intro?.end)}</span></button>
    <button class="pl-find" data-mk="cstart">Credits start here <span class="pl-dim">${t(mk.credits?.start)}</span></button>
    <div class="pl-sep"></div>
    <button class="pl-find" data-mk="iclear">Clear intro</button>
    <button class="pl-find" data-mk="cclear">Clear credits</button>`;
  menu.onclick = async (e) => {
    const a = e.target.closest("[data-mk]")?.dataset.mk; if (!a) return;
    e.stopPropagation();
    const ct = Math.round(v.currentTime * 10) / 10, cur = curMarks();
    let body = null;
    if (a === "istart") { P.mkDraftStart = ct; if (cur.intro && cur.intro.end > ct) body = { intro: { start: ct, end: +cur.intro.end } }; else { toast(`Intro start set to ${fmtTime(ct)} — now play to its end and press “Intro ends here”`); renderMarksMenu(menu); return; } }
    if (a === "iend") { const st = P.mkDraftStart ?? cur.intro?.start ?? 0; if (ct <= st) return toast("The end has to come after the start"); body = { intro: { start: st, end: ct } }; }
    if (a === "cstart") body = { credits: { start: ct } };
    if (a === "iclear") body = { intro: null };
    if (a === "cclear") body = { credits: null };
    if (!body) return;
    try {
      const r = await api("/api/markers", { id: P.path, ...body });
      P.markers = r && (r.intro !== undefined || r.credits !== undefined) ? r : { ...(P.markers || {}), ...body, source: "manual" };
      P.mkDraftStart = undefined;
      toast("Saved ✓");
      if (P.creditsState && !P.countingDown) hideCredits();
      P.creditsDismissed = false;
      onTime();
      renderMarksMenu(menu);
    } catch (err) { toast(err.message); }
  };
}

/* ---------------------------------------------------------------- real file quality (/api/mediainfo)
   Netflix-style badges from the actual file (4K/HD, Dolby Vision/HDR, Atmos, 5.1/7.1) and a calm
   "Technical details" panel. The server shape is read defensively (field names may vary).            */
let MEDIAINFO_OK = null;
const MI = new Map();
function mediaInfo(path) {
  if (!path || MEDIAINFO_OK === false) return Promise.resolve(null);
  if (MI.has(path)) return MI.get(path);
  const pr = fetch(`/api/mediainfo?id=${encodeURIComponent(path)}&caps=${encodeURIComponent(JSON.stringify(CAPS))}`, { cache: "no-store" }).then(async (r) => {
    if (r.status === 404 && !(r.headers.get("content-type") || "").includes("json")) { MEDIAINFO_OK = false; return null; }
    const j = await r.json().catch(() => null);
    if (r.status === 404 && /unknown endpoint/i.test(j?.error || "")) { MEDIAINFO_OK = false; return null; }
    if (!r.ok || !j || j.error) { MI.delete(path); return null; }
    MEDIAINFO_OK = true;
    return normMI(j.info || j.mediainfo || j);
  }).catch(() => { MI.delete(path); return null; });
  MI.set(path, pr);
  return pr;
}
const LANGS = { eng: "English", en: "English", spa: "Spanish", es: "Spanish", fre: "French", fra: "French", fr: "French", ger: "German", deu: "German", de: "German",
  ita: "Italian", it: "Italian", jpn: "Japanese", ja: "Japanese", kor: "Korean", ko: "Korean", chi: "Chinese", zho: "Chinese", zh: "Chinese", por: "Portuguese", pt: "Portuguese",
  rus: "Russian", ru: "Russian", rum: "Romanian", ron: "Romanian", ro: "Romanian", hin: "Hindi", ara: "Arabic", dut: "Dutch", nld: "Dutch", swe: "Swedish", pol: "Polish", tur: "Turkish" };
const langName = (x) => { const k = String(x || "").toLowerCase(); if (!k || k === "und" || k === "unk") return ""; return LANGS[k] || (k.length <= 3 ? k.toUpperCase() : x); };
const num = (x) => (x == null || x === "" || isNaN(+x) ? null : +x);
function chLabel(a) {
  const lay = String(a.layout || a.channelLayout || a.channel_layout || "");
  const m = /(\d)\.(\d)/.exec(lay); if (m) return `${m[1]}.${m[2]}`;
  const c = num(a.channels); if (!c) return "";
  return c === 1 ? "Mono" : c === 2 ? "Stereo" : c === 6 ? "5.1" : c === 8 ? "7.1" : c === 7 ? "6.1" : `${c} ch`;
}
function hdrOf(v) {
  const s = [v.hdr, v.hdrType, v.hdr_type, v.dynamicRange].filter(Boolean).join(" ");
  if (v.dolbyVision || v.dovi || /dolby\s*vision|dovi|\bdv\b/i.test(s)) return /dolby vision \(/i.test(s) ? s.match(/dolby vision \([^)]*\)/i)[0].replace(/^dolby vision/i, "Dolby Vision") : "Dolby Vision";
  if (v.hdr10plus || /hdr10\+|hdr10plus/i.test(s)) return "HDR10+";
  const tr = v.transfer || v.colorTransfer || v.color_transfer || "";
  if (/hlg|arib-std-b67/i.test(s) || tr === "arib-std-b67") return "HLG";
  if (/hdr|pq|smpte2084/i.test(s) || tr === "smpte2084" || v.hdr === true) return "HDR10";
  return "";
}
const CODEC_NAME = { hevc: "HEVC (H.265)", h265: "HEVC (H.265)", h264: "H.264 (AVC)", avc: "H.264 (AVC)", av1: "AV1", vp9: "VP9", mpeg4: "MPEG-4", mpeg2video: "MPEG-2",
  truehd: "Dolby TrueHD", eac3: "Dolby Digital Plus", ac3: "Dolby Digital", dts: "DTS", "dts-hd ma": "DTS-HD MA", aac: "AAC", flac: "FLAC", opus: "Opus", mp3: "MP3", pcm_s16le: "PCM", pcm_s24le: "PCM" };
const codecName = (c, prof) => { const k = String(c || "").toLowerCase(); if (k === "dts" && /ma|hd/i.test(prof || "")) return /ma/i.test(prof) ? "DTS-HD MA" : "DTS-HD"; return CODEC_NAME[k] || (c ? String(c).toUpperCase() : ""); };
function normMI(j) {
  const v = j.video || (j.streams || []).find((s) => s.type === "video") || {};
  const auds = (j.audio || (j.streams || []).filter((s) => s.type === "audio") || []).map((a) => {
    const atmos = !!(a.atmos || /atmos/i.test([a.profile, a.title, a.label].join(" ")));
    const ch = chLabel(a);
    const name = codecName(a.codec, a.profile);
    return { label: a.label || [name, ch].filter(Boolean).join(" ") + (atmos ? " + Atmos" : ""), lang: langName(a.languageName || a.language || a.lang || ""),
      title: a.title || "", atmos, ch, size: num(a.size ?? a.estBytes ?? a.estSize ?? a.est_size), estimated: !!a.estimated, bitrate: num(a.bitrate), def: !!(a.default || a.isDefault) };
  });
  const subs = (j.subtitles || j.subs || []).map((s) => ({ lang: langName(s.languageName || s.language || s.lang || ""), title: s.title || s.label || "", forced: !!s.forced, codec: s.codec || "", text: s.text !== false }));
  const w = num(v.width), hgt = num(v.height);
  const res = v.label && v.label !== "SD" ? v.label : w >= 3200 || hgt >= 1800 ? "4K" : w >= 1900 || hgt >= 1000 ? "1080p" : w >= 1260 || hgt >= 700 ? "720p" : hgt ? `${hgt}p` : v.label || "";
  return {
    size: num(j.size ?? j.fileSize ?? j.bytes), container: j.containerName || j.container || j.format || "", duration: num(j.duration),
    bitrate: num(j.bitrate ?? j.overallBitrate),
    video: { codec: codecName(v.codec), rawCodec: v.codec || "", profile: v.profile || "", w, h: hgt, res, fps: num(v.fps ?? v.frameRate), bitDepth: num(v.bitDepth ?? v.bit_depth ?? (v.tenbit ? 10 : null)),
      hdr: hdrOf(v), bitrate: num(v.bitrate) },
    audio: auds, subs, playback: j.playback || null, badges: Array.isArray(j.badges) ? j.badges : null, path: j.path || j.file || "",
    remote: !!j.remote, videoBytes: num(j.estVideoBytes),
  };
}
function qBadge(label, cls = "") {
  let svg = "";
  try { if (/^(4K|HD|HDR|HDR10|SD)$/.test(label)) svg = window.NimbusIcons?.badge?.(label) || ""; } catch {}
  if (svg && svg.includes("ni-vbadge")) return svg.replace('class="ni-badge', `class="ni-badge q-b ${cls}`);
  return `<span class="q-badge ${cls}" title="${esc(label)}">${esc(label)}</span>`;
}
function qualityBadges(mi) {
  if (!mi) return [];
  const out = [];
  const res = mi.video.res;
  out.push(res === "4K" ? qBadge("4K") : res === "1080p" || res === "720p" ? qBadge("HD") : "");   // like Netflix: no badge for SD
  const hdr = mi.video.hdr;
  if (/^Dolby Vision/.test(hdr)) out.push(qBadge("DOLBY VISION", "q-dv")); else if (hdr === "HDR10+") out.push(qBadge("HDR10+")); else if (hdr) out.push(qBadge(hdr === "HLG" ? "HLG" : "HDR"));
  if (mi.audio.some((a) => a.atmos)) out.push(qBadge("DOLBY ATMOS", "q-atmos"));
  const best = mi.audio.map((a) => a.ch).find((c) => c === "7.1") || mi.audio.map((a) => a.ch).find((c) => c === "5.1");
  if (best) out.push(qBadge(best));
  return out.filter(Boolean);
}
const miBytes = (b) => (b == null ? "" : b >= 1e9 ? `${(b / 1e9).toFixed(b >= 1e10 ? 1 : 2)} GB` : b >= 1e6 ? `${Math.round(b / 1e6)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`);
const fmtRate = (b) => (b == null ? "" : b >= 1e6 ? `${(b / 1e6).toFixed(1)} Mb/s` : `${Math.round(b / 1e3)} kb/s`);
function playbackNote(plan, mi) {
  if (!plan) return null;
  const vc = mi?.video?.codec || "this video";
  if (plan.mode === "direct") return { head: "Playing the original file", note: "Straight from the file, untouched — full quality." };
  if (plan.work === "remux") return { head: "Repackaging on the fly", note: "Same picture and sound, just rewrapped so your browser can play it — no quality loss." };
  if (plan.work === "audio") return { head: "Converting the audio", note: "The picture plays untouched. The sound is converted to stereo AAC because this browser can't play the original track, so surround sound and Atmos are mixed down." };
  return { head: "Converting the video", note: `This browser can't play ${vc}, so Nimbus converts it on the fly to 1080p H.264. Expect slightly lower quality and more work for your Mac.` };
}
function serverPlayback(pb) {
  if (!pb) return null;
  const head = pb.video === "transcode" ? "Converting the video" : pb.audio === "transcode" ? "Converting the audio" : pb.video === "remux" ? "Repackaging on the fly" : "Playing the original file";
  return { head, note: pb.note || "" };
}
function techDetailsHTML(mi, plan) {
  if (!mi) return `<p class="td-empty">No technical details for this file yet.</p>`;
  const v = mi.video;
  const row = (k, val) => (val ? `<div class="td-row"><span>${esc(k)}</span><b>${val}</b></div>` : "");
  const vid = [v.codec + (v.profile ? ` ${esc(v.profile)}` : ""), v.w && v.h ? `${v.w}×${v.h}${v.res ? ` (${v.res})` : ""}` : "", v.fps ? `${+v.fps.toFixed(3)} fps` : "",
    v.bitDepth ? `${v.bitDepth}-bit` : "", v.hdr || (v.w ? "SDR" : ""), fmtRate(v.bitrate)].filter(Boolean).map(esc).join(" · ");
  const pb = playbackNote(plan, mi) || serverPlayback(mi.playback);
  return `<div class="td">
    ${pb ? `<div class="td-play"><b>${esc(pb.head)}</b><p>${esc(pb.note)}</p></div>` : ""}
    <div class="td-grid">
      ${row("File size", esc(miBytes(mi.size)))}
      ${row("Container", esc(String(mi.container).split(",")[0].replace(/^matroska.*/i, "Matroska (MKV)").replace(/^mov.*|^mp4.*/i, "MP4")))}
      ${row("Overall bitrate", esc(fmtRate(mi.bitrate)))}
      ${row("Video", vid)}
      ${mi.videoBytes ? row("Video stream", esc(`≈ ${miBytes(mi.videoBytes)}`)) : ""}
      ${mi.remote ? row("Stored on", "Google Drive (streamed on demand)") : ""}
    </div>
    ${mi.audio.length ? `<h4 class="td-h">Audio</h4><ul class="td-list">${mi.audio.map((a) => `<li><b>${esc(a.label)}</b><span>${esc([a.lang, a.title && a.title !== a.label ? a.title : "", a.size ? `${a.estimated ? "≈ " : ""}${miBytes(a.size)}` : a.bitrate ? fmtRate(a.bitrate) : "", a.def ? "Default" : ""].filter(Boolean).join(" · "))}</span></li>`).join("")}</ul>` : ""}
    ${mi.subs.length ? `<h4 class="td-h">Subtitles in the file</h4><ul class="td-list">${mi.subs.map((s) => `<li><b>${esc(s.lang || "Unknown")}${s.forced ? " (Forced)" : ""}</b><span>${esc([s.title, s.codec && !s.text ? "image-based" : ""].filter(Boolean).join(" · "))}</span></li>`).join("")}</ul>` : ""}
  </div>`;
}
/** modal: quality badges in the meta line + a Technical details block in About (library films / the current episode) */
function fillModalQuality(t) {
  const path = t.type === "show" ? (resumeInfo(t)?.ep || firstEp(t))?.videoPath : t.videoPath;
  if (!t.available || !path) return;
  mediaInfo(path).then((mi) => {
    if (!mi || modalTitle !== t) return;
    const line = $("#modal .md-line1");
    if (line && !line.querySelector(".q-set")) {
      const hd = line.querySelector(".ni-badge-hd, .hd");
      const html = `<span class="q-set">${qualityBadges(mi).join("")}</span>`;
      if (hd) hd.outerHTML = html; else line.insertAdjacentHTML("beforeend", html);
    }
    const about = $("#mdAbout");
    if (about && !about.querySelector(".td-wrap")) {
      const ep = t.type === "show" ? (resumeInfo(t)?.ep || firstEp(t)) : null;
      about.insertAdjacentHTML("beforeend", `<details class="td-wrap"><summary><span class="lbl">Technical details</span>${ep ? `<em>S${ep.season}:E${ep.episode}</em>` : ""}<i>${I.down}</i></summary>${t.root ? `<div class="td-folder"><span class="lbl">Library folder:</span> ${srcChip(t, "sm")}</div>` : ""}${techDetailsHTML(mi, null)}</details>`);
    }
  });
}
async function techPanel(menu) {
  menu.className = "pl-menu open tech";
  menu.innerHTML = `<h4><button class="pl-back-mini" data-back aria-label="Back">${I.left}</button>Technical details</h4><div class="td-body"><p class="td-empty"><span class="pl-spin"></span> Reading the file…</p></div>`;
  menu.querySelector("[data-back]").onclick = (e) => { e.stopPropagation(); menu.className = "pl-menu"; openMenu("speed"); };
  const path = P.path, mi = await mediaInfo(path);
  if (P.path !== path || !menu.classList.contains("tech")) return;
  menu.querySelector(".td-body").innerHTML = MEDIAINFO_OK === false ? `<p class="td-empty">Restart Nimbus after updating to see technical details.</p>` : techDetailsHTML(mi, P.plan);
}
/* ---------------------------------------------------------------- people */
const RETURN_MODAL = {};   // page hash → the details modal that was open when a person was clicked (reopened on Back)
const asPeople = (list) => (Array.isArray(list) ? list : []).map((p) => (typeof p === "string" ? { name: p } : p)).filter((p) => p && p.name);
/** cast / directors / writers for a title, with TMDB person ids where the details carry them */
function peopleOf(t, d, x) {
  const detCast = asPeople(d?.cast), detCrew = asPeople(d?.crew);
  const idx = new Map();
  [...detCast, ...detCrew, ...asPeople(d?.createdBy || d?.creators)].forEach((p) => { if (p.id && !idx.has(p.name.toLowerCase())) idx.set(p.name.toLowerCase(), p); });
  const enrich = (p) => (p.id ? p : { ...(idx.get(p.name.toLowerCase()) || {}), ...p, id: idx.get(p.name.toLowerCase())?.id });
  const cast = (detCast.some((p) => p.id) ? detCast : asPeople(x.cast)).map(enrich);
  const want = t.type === "show" ? /^(creator|created by)$/i : /^director$/i;
  let directors = detCrew.filter((p) => want.test(p.job || ""));
  if (!directors.length) directors = asPeople(t.type === "show" ? (d?.createdBy || d?.creators || x.directors) : x.directors).map(enrich);
  const seen = new Set();
  directors = directors.filter((p) => !seen.has(p.name) && seen.add(p.name));
  const ws = new Set();
  const writers = detCrew.filter((p) => /^(screenplay|writer|story|novel|teleplay)$/i.test(p.job || "") && !ws.has(p.name) && ws.add(p.name)).slice(0, 4);
  return { cast, directors, writers };
}
const personHref = (p) => (p.id ? `#/person/${encodeURIComponent(p.id)}` : `#/person/name:${encodeURIComponent(p.name)}`);
// people without a TMDB id (e.g. typed into a library title's details) are shown as plain text, not dead links
const personLink = (p) => (p.id ? `<a class="person-link" href="${personHref(p)}">${esc(p.name)}</a>` : esc(p.name));
const personChip = (p) => { const tag = p.id ? "a" : "span"; return `<${tag} class="md-person${p.id ? "" : " no-link"}"${p.id ? ` href="${personHref(p)}"` : ""}><span class="mp-ph">${p.photo ? `<img loading="lazy" src="${esc(p.photo)}" alt="" data-fallback="?">` : `<i>?</i>`}</span><span class="mp-tx"><b>${esc(p.name)}</b>${p.character ? `<small>${esc(p.character)}</small>` : ""}</span></${tag}>`; };
// clicking a person inside the details modal remembers it so Back reopens it where you were
document.addEventListener("click", (e) => {
  const a = e.target.closest?.('a[href^="#/person/"]'); if (!a || e.metaKey || e.ctrlKey) return;
  if ($("#modalWrap").classList.contains("open") && modalTitle) RETURN_MODAL[renderedHash || "#/"] = { t: modalTitle, scroll: $("#modalWrap").scrollTop };
  hidePreview(true);
}, true);

function personCredit(c) {
  const type = c.type === "tv" || c.type === "show" ? "show" : "movie";
  const tid = c.tmdbId || c.id;
  const id = String(c.id || "").startsWith("tmdb:") ? c.id : `tmdb:${type}:${tid}`;
  return resolve({ genres: [], description: "", hd: true, ...c, id, tmdbId: +tid || tid, type, catalog: true, available: false });
}
const DEPTS = [["all", "All"], ["Acting", "Acting"], ["Directing", "Directing"], ["Writing", "Writing"], ["Production", "Producing"]];
function deptOf(c) {
  const d = c.department || (c.character != null || c.role && !c.job ? "Acting" : "");
  if (/act/i.test(d)) return "Acting";
  if (/direct/i.test(d)) return "Directing";
  if (/writ/i.test(d)) return "Writing";
  if (/produc/i.test(d)) return "Production";
  return d || "Acting";
}
function fmtDate(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || ""); if (!m) return s || "";
  return `${+m[3]} ${["January","February","March","April","May","June","July","August","September","October","November","December"][+m[2] - 1]} ${m[1]}`;
}
function ageFrom(b, d) {
  const B = new Date(b), D = d ? new Date(d) : new Date();
  if (isNaN(B)) return null;
  let a = D.getFullYear() - B.getFullYear();
  if (D.getMonth() < B.getMonth() || (D.getMonth() === B.getMonth() && D.getDate() < B.getDate())) a--;
  return a;
}
async function renderPerson(app, rawId) {
  const isName = rawId.startsWith("name:");
  const wrap = h(`<div class="rows person-page page-top fade-in">
    <div class="browse-top"><button class="round-btn back-btn" title="Back">${I.left}</button></div>
    <div class="pp-head">
      <div class="pp-photo sk"></div>
      <div class="pp-info"><div class="sk sk-line" style="width:42%;height:44px"></div><div class="sk sk-line" style="width:60%"></div>
        <div class="sk sk-line" style="width:90%"></div><div class="sk sk-line" style="width:85%"></div><div class="sk sk-line" style="width:70%"></div></div>
    </div>
    <div class="pp-body"></div></div>`);
  wrap.querySelector(".back-btn").onclick = () => (history.length > 1 ? history.back() : (location.hash = "#/"));
  app.append(wrap);
  const myHash = renderedHash;
  const url = isName ? `/api/catalog/person?name=${encodeURIComponent(decodeURIComponent(rawId.slice(5)))}` : `/api/catalog/person?id=${encodeURIComponent(rawId)}`;
  let j = null, status = 0;
  if (ONLINE) {
    try { const r = await fetch(url); status = r.status; j = (r.headers.get("content-type") || "").includes("json") ? await r.json() : null; } catch { j = null; }
  }
  if (renderedHash !== myHash) return;
  const head = wrap.querySelector(".pp-head");
  if (!j || j.error || !j.name) {
    const off = !ONLINE || j?.offline || j?.error === "offline";
    head.innerHTML = `<div class="pp-photo pp-none"><i>?</i></div><div class="pp-info">
      <h1 class="pp-name">${isName ? esc(decodeURIComponent(rawId.slice(5))) : "Unknown person"}</h1>
      <p class="pp-err">${off ? "You're offline — person details need the internet. They'll be here when you're back online."
        : status === 404 && !j?.error ? "This version of Nimbus can't show people yet — restart Nimbus after updating."
        : j?.error === "no_key" ? "Add a TMDB key in Settings to see who's who."
        : "Couldn't load this person right now. Try again in a moment."}</p></div>`;
    return;
  }
  const photo = j.photoHd || j.photo;
  const age = j.age ?? (j.birthday ? ageFrom(j.birthday, j.deathday) : null);
  const meta = [j.knownFor && j.knownFor !== "Acting" ? esc(j.knownFor) : "",
    j.birthday ? `Born ${esc(fmtDate(j.birthday))}` : "", j.placeOfBirth ? esc(j.placeOfBirth) : "",
    j.deathday ? `Died ${esc(fmtDate(j.deathday))}${age != null ? ` (aged ${age})` : ""}` : age != null ? `Age ${age}` : ""].filter(Boolean).join(" · ");
  head.innerHTML = `
    <div class="pp-photo${photo ? "" : " pp-none"}">${photo ? `<img src="${esc(photo)}" alt="${esc(j.name)}">` : `<i>?</i>`}</div>
    <div class="pp-info">
      <h1 class="pp-name">${esc(j.name)}</h1>
      ${meta ? `<p class="pp-meta">${meta}</p>` : ""}
      ${j.bio ? `<div class="pp-bio clamp">${esc(j.bio).split(/\n{2,}/).map((x) => `<p>${x}</p>`).join("")}</div><button class="pp-more link-btn" type="button" hidden>Read more</button>` : `<p class="pp-meta">No biography yet.</p>`}
    </div>`;
  const img = head.querySelector(".pp-photo img");
  if (img) img.onerror = () => { const b = img.parentElement; b.classList.add("pp-none"); b.innerHTML = "<i>?</i>"; };
  const bio = head.querySelector(".pp-bio"), more = head.querySelector(".pp-more");
  if (bio && more) {
    requestAnimationFrame(() => { if (bio.scrollHeight > bio.clientHeight + 4) more.hidden = false; });
    more.onclick = () => { const open = bio.classList.toggle("clamp"); more.textContent = open ? "Read more" : "Show less"; };
  }
  // credits: one entry per title, roles merged
  const byId = new Map();
  (j.credits || []).forEach((c) => {
    if (!c || !(c.tmdbId || c.id)) return;
    const t = personCredit(c);
    const deps = (Array.isArray(c.departments) && c.departments.length ? c.departments.map((x) => deptOf({ department: x })) : [deptOf(c)]);
    const roles = (Array.isArray(c.roles) && c.roles.length ? c.roles : [c.role || c.character || c.job || ""]).filter((r) => r && r !== "TBA");
    const e = byId.get(t.id) || { t, raw: c, depts: new Set(), roles: [], pop: c.popularity || 0 };
    deps.forEach((d) => e.depts.add(d)); roles.forEach((r) => { if (!e.roles.includes(r)) e.roles.push(r); });
    e.pop = Math.max(e.pop, c.popularity || 0, (c.voteCount || c.vote_count || 0) / 1000);
    byId.set(t.id, e);
  });
  const all = [...byId.values()];
  const body = wrap.querySelector(".pp-body");
  const known = (j.knownForCredits?.length ? j.knownForCredits.map(personCredit) : all.slice().sort((a, b) => b.pop - a.pop).slice(0, 10).map((e) => e.t));
  const kr = known.length ? rowEl("Known for", known.filter((t, i, a) => a.findIndex((y) => y.id === t.id) === i)) : null;
  if (kr) body.append(kr);
  if (!all.length) { body.append(h(`<p class="search-empty">No credits listed yet.</p>`)); return; }
  const depts = DEPTS.filter(([k]) => k === "all" || all.some((e) => e.depts.has(k)));
  const sec = h(`<section class="pp-films">
    <div class="pp-films-head"><h2 class="row-title">Filmography</h2>
      <div class="seg pp-tabs">${depts.map(([k, l]) => `<button type="button" class="${k === "all" ? "on" : ""}" data-d="${k}">${l}</button>`).join("")}</div>
      <label class="fb-sort pp-sort">Sort <select><option value="new">Newest</option><option value="old">Oldest</option><option value="pop">Most popular</option></select></label>
    </div>
    <div class="grid pp-grid"></div><div class="pp-more-wrap"><button class="btn btn-grey pp-viewmore" type="button" hidden>View more</button></div></section>`);
  body.append(sec);
  const grid = sec.querySelector(".pp-grid"), vm = sec.querySelector(".pp-viewmore");
  let dept = "all", sort = "new", shown = 0, list = [];
  const yr = (e) => e.t.year || (e.raw.releaseDate || e.raw.year || "").toString().slice(0, 4) || 0;
  const draw = (reset) => {
    if (reset) {
      list = all.filter((e) => dept === "all" || e.depts.has(dept));
      list.sort(sort === "pop" ? (a, b) => b.pop - a.pop : sort === "old" ? (a, b) => (+yr(a) || 9999) - (+yr(b) || 9999) : (a, b) => (+yr(b) || 0) - (+yr(a) || 0));
      grid.innerHTML = ""; shown = 0;
    }
    const next = list.slice(shown, shown + 30);
    next.forEach((e) => {
      const tile = tileEl(e.t, { mark: true });
      const unreleased = e.raw.released === false || isUnreleased(e.t);
      tile.append(h(`<div class="pp-cap"><b>${esc(e.t.title)}</b><span>${[yr(e) || (unreleased ? "Upcoming" : ""), e.t.type === "show" ? "Series" : "Film", e.roles.slice(0, 2).join(" / ")].filter(Boolean).map(esc).join(" · ")}</span></div>`));
      grid.append(tile);
    });
    shown += next.length;
    vm.hidden = shown >= list.length;
  };
  sec.querySelector(".pp-tabs").onclick = (e) => {
    const b = e.target.closest("[data-d]"); if (!b) return;
    sec.querySelectorAll(".pp-tabs button").forEach((x) => x.classList.toggle("on", x === b));
    dept = b.dataset.d; draw(true);
  };
  sec.querySelector("select").onchange = (e) => { sort = e.target.value; draw(true); };
  vm.onclick = () => draw(false);
  draw(true);
}

/* ---------------------------------------------------------------- keyboard */
document.addEventListener("keydown", (e) => {
  if (e.target.id === "searchInput" && e.key === "Escape") {
    e.preventDefault();
    const inp = e.target; inp.value = ""; inp.blur(); $("#search").classList.remove("open");
    if (location.hash.startsWith("#/search")) { if (history.length > 1 && searchFrom) location.hash = searchFrom; else location.hash = "#/"; }
    return;
  }
  if (e.target.matches?.("input, textarea, select")) { if (e.key === "Escape") e.target.blur(); return; }
  if (e.key === "Escape" && !e.defaultPrevented && $(".review-wrap")) { closeOverlays(); return; }
  if ($("#player").classList.contains("open") && P.video) {
    const v = P.video;
    const k = e.key.toLowerCase();
    if (k === " " || k === "k") { e.preventDefault(); togglePlay(true); }
    else if (k === "arrowleft" || k === "j") { e.preventDefault(); seekBy(-10); }
    else if (k === "arrowright" || k === "l") { e.preventDefault(); seekBy(10); }
    else if (k === "arrowup") { e.preventDefault(); v.volume = Math.min(1, v.volume + 0.1); v.muted = false; store.set("volume", v.volume); }
    else if (k === "arrowdown") { e.preventDefault(); v.volume = Math.max(0, v.volume - 0.1); store.set("volume", v.volume); }
    else if (k === "f") toggleFs();
    else if (k === "m") v.muted = !v.muted;
    else if (k === "n") goNext();
    else if (k === "s" && P.skipTo != null) doSkip();
    else if ((k === "[" || k === "]") && SUBS.track) { setSubOffset(SUBS.offset + (k === "]" ? 0.1 : -0.1)); toast(`Subtitles ${fmtOff(SUBS.offset)}`); }
    else if (k === "escape" && !document.fullscreenElement) { if (!closeMenu()) closePlayer(); }
    wake();
    return;
  }
  if (e.key === "Escape") {
    if (!$("#modalWrap").classList.contains("open") && !e.defaultPrevented && location.hash.startsWith("#/browse?")
      && !document.querySelector(".review-wrap, .sheet.open, .menu.open")) { $(".browse-top .back-btn")?.click(); return; }
    closeModal();
  }
});

/* ---------------------------------------------------------------- nav + search */
function resetAllFilters() {
  for (const k of Object.keys(FILTERS)) Object.assign(FILTERS[k], blankFilter());
}
$$(".links a, #navLogo").forEach((a) => a.addEventListener("click", (e) => {
  e.preventDefault();
  const target = a.getAttribute("href");
  closeModal(true);
  if (target === "#/") { resetAllFilters(); delete SCROLL["#/"]; delete SCROLL[""]; scrollTo({ top: 0 }); }
  if (location.hash === target || (target === "#/" && !location.hash)) { renderedHash = null; route(true); }
  else location.hash = target;
}));
let searchFrom = "#/";
// narrow screens: Netflix's "Browse ▾" menu instead of the tab row
(() => {
  const dd = $("#browseDd"); if (!dd) return;
  const menu = dd.querySelector(".bd-menu");
  menu.innerHTML = $$(".links a").map((a) => `<a href="${a.getAttribute("href")}" data-route="${a.dataset.route}"${a.hidden ? " hidden" : ""}>${a.innerHTML}</a>`).join("");
  dd.querySelector(".bd-btn").onclick = (e) => { e.stopPropagation(); dd.classList.toggle("open"); };
  menu.onclick = (e) => {
    const a = e.target.closest("a"); if (!a) return;
    dd.classList.remove("open");
    const real = $(`.links a[data-route="${a.dataset.route}"]`);
    if (real) { e.preventDefault(); real.click(); }
  };
  document.addEventListener("click", () => dd.classList.remove("open"));
})();
function onScroll() { if (LOCK_Y != null) return; $("#nav").classList.toggle("solid", scrollY > 30); }
addEventListener("scroll", onScroll, { passive: true });
(() => {
  const box = $("#search"), input = $("#searchInput");
  let t;
  $("#searchBtn").onclick = () => { box.classList.add("open"); input.focus(); };
  input.oninput = () => {
    if (!location.hash.startsWith("#/search")) searchFrom = location.hash || "#/";
    clearTimeout(t);
    t = setTimeout(() => {
      const q = input.value.trim();
      if (q) { history.replaceState(null, "", "#/search?q=" + encodeURIComponent(q)); route(); }
      else if (location.hash.startsWith("#/search")) { history.replaceState(null, "", "#/"); route(); }
    }, 220);
  };
  input.onblur = () => { if (!input.value) box.classList.remove("open"); };
})();

/* =====================================================================
   MANAGE – add movies / shows from the browser
   ===================================================================== */
function parseFileName(name) {
  let stem = name.replace(/\.[^.]+$/, "");
  const ep = stem.match(/[Ss](\d{1,2})[\s._-]*[Ee](\d{1,3})|(\d{1,2})x(\d{1,3})/);
  let season = null, episode = null, epTitle = "";
  if (ep) {
    season = +(ep[1] || ep[3]); episode = +(ep[2] || ep[4]);
    epTitle = stem.slice(ep.index + ep[0].length).replace(/^[\s.\-_]+/, "").replace(/[._]/g, " ").trim();
    stem = stem.slice(0, ep.index);
  }
  // strip common release junk after the year
  let year = null;
  const ym = stem.match(/^(.*?)[\s._(\[-]+((?:19|20)\d{2})(?:[)\]\s._-]|$)/);
  if (ym) { stem = ym[1]; year = +ym[2]; }
  else stem = stem.replace(/\b(1080p|720p|2160p|4k|bluray|web-?dl|webrip|x264|x265|hevc|hdr)\b.*$/i, "");
  const title = stem.replace(/[._]/g, " ").replace(/\s+/g, " ").replace(/[\s-]+$/, "").trim();
  return { title, year, season, episode, epTitle };
}
function uploadFile(file, params, onProgress) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("POST", "/api/upload?" + new URLSearchParams({ ...params, name: file.name }));
    x.upload.onprogress = (e) => e.lengthComputable && onProgress && onProgress(e.loaded / e.total, e.loaded);
    x.onload = () => { let j = {}; try { j = JSON.parse(x.responseText); } catch {} x.status < 300 ? resolve(j) : reject(new Error(j.error || "Upload failed")); };
    x.onerror = () => reject(new Error("Network error"));
    x.send(file);
  });
}
const RESTART_MSG = `${BRAND} was updated but the old version is still running — close its Terminal window and start it again.`;
async function api(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if ((r.headers.get("content-type") || "").includes("text/html")) { showRestartBanner(); throw new Error(RESTART_MSG); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    if (r.status === 404 && /unknown endpoint/i.test(j.error || "")) { showRestartBanner(); throw new Error(RESTART_MSG); }
    if (r.status === 403) throw new Error(j.error && !/^forbidden$/i.test(j.error) ? j.error : "Only the host can do that");
    throw new Error(j.error || "Request failed");
  }
  return j;
}
/** GET JSON from our own server; an HTML answer means an old server.py is still running */
async function getJSON(path, opts) {
  const r = await fetch(path, opts);
  if ((r.headers.get("content-type") || "").includes("text/html")) { showRestartBanner(); throw new Error(RESTART_MSG); }
  return r.json();
}
function showRestartBanner() {
  if (!CAN_MANAGE || $("#restartBanner")) return;
  const b = h(`<div id="restartBanner" class="restart-banner" role="alert"><b>Restart needed</b> <span>${esc(RESTART_MSG)}</span><button aria-label="Dismiss">${I.x}</button></div>`);
  b.querySelector("button").onclick = () => b.remove();
  document.body.append(b);
}
const fmtBytes = (b) => (b > 1e9 ? (b / 1e9).toFixed(2) + " GB" : (b / 1e6).toFixed(1) + " MB");
function uploadRow(list, label, size) {
  const el = h(`<div class="upl"><div>${esc(label)}</div><div class="st">waiting…</div><div class="bar"><i></i></div></div>`);
  list.append(el);
  const st = el.querySelector(".st"), bar = el.querySelector(".bar i");
  const t0 = Date.now();
  return {
    progress(p, loaded) {
      bar.style.width = p * 100 + "%";
      const secs = (Date.now() - t0) / 1000;
      const rate = loaded / Math.max(secs, 0.1);
      st.textContent = `${Math.round(p * 100)}% · ${fmtBytes(loaded)} / ${fmtBytes(size)} · ${fmtBytes(rate)}/s`;
    },
    status(s) { st.textContent = s; },
    done(s = "Done ✓") { el.classList.add("done"); bar.style.width = "100%"; st.textContent = s; },
    fail(err) { el.classList.add("err"); st.textContent = err; },
  };
}
function dropZone(el, { accept, multiple, onFiles }) {
  const input = el.querySelector("input");
  input.accept = accept; input.multiple = !!multiple;
  el.onclick = (e) => { if (e.target !== input) input.click(); };
  input.onchange = () => { if (input.files.length) onFiles([...input.files]); input.value = ""; };
  el.ondragover = (e) => { e.preventDefault(); el.classList.add("over"); };
  el.ondragleave = () => el.classList.remove("over");
  el.ondrop = (e) => { e.preventDefault(); el.classList.remove("over"); const f = [...e.dataTransfer.files]; if (f.length) onFiles(multiple ? f : [f[0]]); };
}
const VIDEO_ACCEPT = "video/*,.mkv,.m4v,.webm,.mov,.mp4,.avi,.wmv,.ts,.m2ts,.mts,.mpg,.mpeg,.flv,.3gp,.divx,.vob,.ogm,.asf";
const IMAGE_ACCEPT = ".jpg,.jpeg,.png,.webp";
const list = (s) => s.split(",").map((x) => x.trim()).filter(Boolean);

/* Keyboard shortcuts overlay — press ? anywhere (or Settings → Keyboard shortcuts). */
const SHORTCUTS = [
  ["Browsing", [["Esc", "Close a window or menu"], ["?", "Show this list"], [",", "Settings"], ["L", "Library"]]],
  ["Player", [["Space / K", "Play · pause"], ["← / →", "Back · forward 10 s"], ["↑ / ↓", "Volume"], ["F", "Full screen"], ["M", "Mute"],
    ["S", "Skip intro"], ["N", "Next episode"], ["Z", "Fit · Zoom · Fill (app)"], ["Esc", "Close the player"]]],
];
function showShortcuts() {
  if (document.querySelector(".kb-overlay")) return;
  const o = h(`<div class="kb-overlay" role="dialog" aria-label="Keyboard shortcuts"><div class="kb-card">
      <div class="kb-head"><h3>Keyboard shortcuts</h3><button class="round-btn kb-x" aria-label="Close">${I.x}</button></div>
      ${SHORTCUTS.map(([g, rows]) => `<div class="kb-group"><h4>${g}</h4>${rows.map(([k, d]) => `<div class="kb-row"><span>${d}</span><span>${k.split(" / ").map((x) => `<kbd>${esc(x)}</kbd>`).join(" ")}</span></div>`).join("")}</div>`).join("")}
    </div></div>`);
  const close = () => { o.remove(); document.removeEventListener("keydown", onKey, true); };
  const onKey = (e) => { if (e.key === "Escape" || e.key === "?") { e.preventDefault(); e.stopPropagation(); close(); } };
  o.addEventListener("click", (e) => { if (e.target === o || e.target.closest(".kb-x")) close(); });
  document.addEventListener("keydown", onKey, true);
  document.body.append(o);
}
document.addEventListener("keydown", (e) => {
  // , → Settings and L → Library (hosts only; never while typing or watching). ⌘, does the same in the Mac app's menu.
  if ((e.key === "," || e.key === "l" || e.key === "L") && !e.metaKey && !e.ctrlKey && !e.altKey && (CAN_MANAGE || e.key === ",")) {
    const t = e.target; if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    if (location.hash.startsWith("#/watch") || document.querySelector(".kb-overlay, .modal-wrap.open, #player.open") || document.body.classList.contains("gated")) return;
    e.preventDefault(); location.hash = e.key === "," ? "#/settings" : "#/manage?tab=library"; return;
  }
  if (e.key !== "?" || e.metaKey || e.ctrlKey || e.altKey) return;
  const t = e.target; if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
  if (document.querySelector(".kb-overlay")) return;
  e.preventDefault(); showShortcuts();
});

/* Shared "Advanced ▸" disclosure: <details class="disc"> with a round chevron button (styles in style.css). */
const DISC_CHEV = '<svg viewBox="0 0 24 24"><path d="M9 5.5l6.5 6.5L9 18.5"/></svg>';
function discHTML(label, inner, { open = false, hint = "", cls = "" } = {}) {
  return `<details class="disc ${cls}"${open ? " open" : ""}><summary><span class="disc-chev" aria-hidden="true">${DISC_CHEV}</span>${label}${hint ? ` <span class="disc-hint">${hint}</span>` : ""}</summary><div class="disc-body">${inner}</div></details>`;
}
window.NimbusDisc = { html: discHTML, chev: DISC_CHEV };

function renderManage(app, tab) {
  // Two separate pages, each with its own top-right button: Library (#/manage — folders, matching, every title,
  // "Add custom" under Advanced) and Settings (#/settings; old #/manage?tab=settings links still work).
  // Old links (#/manage?tab=movie / show) open Library with "Add custom" expanded on that type.
  const addType = tab === "movie" || tab === "show" ? tab : (MANAGE_PARAMS.get("add") || "");
  if (tab !== "settings") tab = "library";
  if (tab === "library" && !CAN_MANAGE) {
    const acct = window.NimbusAccount?.enabled?.() && window.NimbusAccount.state()?.setup;
    app.append(h(`<section class="hero empty"><div class="empty-state fade-in"><h1>${acct ? "Not for this account 🔒" : "Hosts only 🔒"}</h1>
      <p>${acct ? `Adding and editing titles is for people the owner allows to add to ${esc(BRAND)}. You can still watch everything, and ask for a title with <b>Request</b>.`
        : `Adding and editing titles works on the computer that's running ${esc(BRAND)}. Everyone else can watch!`}</p>
      <a class="btn btn-white" href="#/">${I.play} Back to browsing</a></div></section>`));
    return;
  }
  // Settings is for everyone: "This server" cards (keys, matching, remote access, backups, encoding…) only for
  // the owner / co-owner (CAN_ADMIN); everyone gets their own account, appearance, recommendations and playback.
  const page = h(`<div class="manage fade-in${tab === "settings" && !CAN_ADMIN ? " set-personal" : ""}">
    <h1>${tab === "settings" ? "Settings" : "Library"}</h1>
    <p class="sub">${tab === "settings" ? (CAN_ADMIN ? "You, playback, people and devices, sharing, the library and this server. Search finds any setting." : "You, playback, your devices and how Nimbus looks. Search finds any setting.") : `The folders ${esc(BRAND)} plays from, and everything in them.`}</p>
    <div class="tab-body"></div></div>`);
  app.append(page);
  const body = page.querySelector(".tab-body");
  if (tab !== "settings") { manageLibrary(body, { addType }); return; }
  if (CAN_ADMIN) manageSettings(body);
  else {   // no server cards: just an anchor for the personal ones
    const anchor = h(`<span class="set-anchor" hidden></span>`); body.append(anchor);
    window.NimbusSecurity?.mountSettings(body);   // two-factor, recent sign-ins (security.js)
    window.NimbusParental?.mountSettings(anchor);   // this profile's limits (parental.js)
  }
  window.NimbusTheme?.mountSettings(body);   // Settings → Appearance (theme.js)
  window.NimbusMotion?.mountSettings(body);   // Settings → Appearance → Animations: Full / Subtle / Off (motion.js)
  window.NimbusRecs?.mountSettings(body);   // Settings → Recommendations ▸ (recs.js)
  window.NimbusLists?.mountSettings(body);   // Settings → Lists · priority lists (lists.js)
  window.NimbusComments?.mountSettings(body);   // Settings → Watching → Comments (comments.js)
  if (CAN_ADMIN) window.NimbusFilters?.mountData(body);   // Settings → Data · backups (filters.js) — owner / co-owner
  window.NimbusLang?.mountPlayback(body);   // Settings → Playback · audio language (lang.js)
  window.NimbusQuality?.mountSettings(body);   // Settings → Playback · quality: everyone's own default; the server's conversion settings for admins (quality.js)
  window.NimbusUpscale?.mountSettings(body);   // Settings → Playback · upscaling: this device only (upscale.js)
  if (CAN_ADMIN) window.NimbusEncode?.mountDefaults(body);   // Settings → Shrinking · languages & subtitles (encode.js)
  if (CAN_ADMIN) window.NimbusStorage?.mountSettings(body);   // Settings → Library → Storage (storage.js)
  if (CAN_MANAGE) window.NimbusVPN?.mountSettings(body, MANAGE_PARAMS.get("section") === "vpn");   // Settings → Downloads · VPN (vpnguard.js)
  window.NimbusEpGet?.mountSettings(body);
  if (CAN_MANAGE) window.NimbusProwlarr?.mountSeeders(body);   // Settings → Downloads · minimum seeders (prowlarr.js)   // Settings → Downloads · getting episodes: 3 choices or straight to the confirmation (epget.js)
  window.NimbusAccount?.mountSettings(body);   // first card: Settings → Account · Devices · People (account.js)
  const foot = h(`<p class="set-foot"><button type="button" class="link-btn">Keyboard shortcuts</button> · press <kbd>?</kbd> anywhere · <a class="link-btn" href="/about.html" target="_blank" rel="noopener">About, licences &amp; privacy</a></p>`);
  foot.querySelector("button").onclick = () => showShortcuts();
  body.append(foot);
  window.NimbusVersion?.mount(foot);   // About: this app's version, the server's release and core (version.js)
  window.NimbusSetNav?.mount(page, body, MANAGE_PARAMS);   // group the cards under headings + sticky jump bar (setnav.js)
}

function manageMovie(body) {
  body.innerHTML = `
    <form class="form ac-form" id="movieForm" autocomplete="off">
      <div class="field"><label>Title *</label><input name="title" required></div>
      <div class="field"><label>Save to</label>${saveToSelect("quickRoot", true)}</div>
      <div class="field full"><label>Video file *</label><div class="drop" data-role="video"><input type="file"><div><b>Drop the video</b> or click to choose</div></div></div>
      <div class="field"><label>Year</label><input name="year" inputmode="numeric" maxlength="4"></div>
      <div class="field"><label>Runtime (min)</label><input name="runtime" inputmode="numeric"></div>
      <div class="field"><label>Genres</label><input name="genres" placeholder="Action, Sci-Fi"></div>
      <div class="field"><label>Age rating</label><input name="maturity" placeholder="12A, 15…"></div>
      <div class="field full"><label>Cast</label><input name="cast" placeholder="Comma separated"></div>
      <div class="field full"><label>Description</label><textarea name="description"></textarea></div>
      <div class="field"><label>Subtitles</label><div class="drop" data-role="subtitle"><input type="file"><div><b>.srt / .vtt</b></div></div></div>
      <div class="field"><label>Poster</label><div class="drop" data-role="poster"><input type="file"><div><b>Tall image</b></div></div></div>
      <div class="field"><label>Backdrop</label><div class="drop" data-role="backdrop"><input type="file"><div><b>Wide image</b></div></div></div>
      <label class="check full"><input type="checkbox" name="featured"> Feature on the home banner</label>
      ${TMDB ? `<label class="check full"><input type="checkbox" name="tmdb" checked> Fill in missing details from TMDB</label>` : ""}
      <div class="full"><button class="btn btn-accent" type="submit">${I.plus} Add film</button></div>
    </form>
    <div class="upl-list" id="movieList"></div>`;

  const files = {};
  body.querySelectorAll("#movieForm .drop").forEach((z) => {
    const role = z.dataset.role;
    dropZone(z, {
      accept: role === "video" ? VIDEO_ACCEPT : role === "subtitle" ? ".srt,.vtt" : IMAGE_ACCEPT,
      onFiles: ([f]) => {
        files[role] = f;
        const inner = z.querySelector("div");
        if (role === "poster" || role === "backdrop") inner.innerHTML = `<img class="prev" src="${URL.createObjectURL(f)}">`;
        else inner.innerHTML = `<div class="file-name">${esc(f.name)}</div><small>${fmtBytes(f.size)}</small>`;
        if (role === "video") {
          const form = $("#movieForm"), p = parseFileName(f.name);
          if (!form.title.value) form.title.value = p.title;
          if (!form.year.value && p.year) form.year.value = p.year;
        }
      },
    });
  });

  $("#movieForm").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    if (!files.video) return toast("Add a video file first");
    const btn = f.querySelector("button[type=submit]");
    btn.disabled = true;
    const lst = $("#movieList");
    try {
      const { id } = await api("/api/titles", {
        type: "movie", title: f.title.value, year: f.year.value, description: f.description.value,
        genres: list(f.genres.value), cast: list(f.cast.value), maturity: f.maturity.value,
        runtime: +f.runtime.value || null, featured: f.featured.checked, root: $("#quickRoot")?.value || "main",
      });
      const vrow = uploadRow(lst, files.video.name, files.video.size);
      const up = await uploadFile(files.video, { id, role: "video" }, vrow.progress);
      vrow.done();
      for (const role of ["poster", "backdrop"]) if (files[role]) {
        const r = uploadRow(lst, `${role}: ${files[role].name}`, files[role].size);
        await uploadFile(files[role], { id, role }, r.progress); r.done();
      }
      if (files.subtitle) {
        const r = uploadRow(lst, files.subtitle.name, files.subtitle.size);
        await uploadFile(files.subtitle, { id, role: "subtitle", video: up.path, lang: "en" }, r.progress); r.done();
      }
      if (f.tmdb?.checked) {
        const r = uploadRow(lst, "Fetching details from TMDB", 0);
        try { await api("/api/tmdb", { id }); r.done(); } catch (err) { r.fail(err.message); }
      }
      await loadLibrary();
      toast(`“${f.title.value}” added`);
      f.reset();
      for (const k in files) delete files[k];
      manageMovie(body);
      $("#movieList").append(...lst.children);
    } catch (err) {
      toast(err.message);
      btn.disabled = false;
    }
  };

  if ($("#quickDrop")) dropZone($("#quickDrop"), {
    accept: VIDEO_ACCEPT, multiple: true,
    onFiles: async (fs) => {
      const lst = $("#quickList");
      const added = [];
      for (const file of fs) {
        const p = parseFileName(file.name);
        const row = uploadRow(lst, `${p.title}${p.year ? ` (${p.year})` : ""}`, file.size);
        try {
          const { id } = await api("/api/titles", { type: "movie", title: p.title || file.name, year: p.year || "", root: $("#quickRoot")?.value || "main" });
          const up = await uploadFile(file, { id, role: "video" }, row.progress);
          if (up.path) added.push(up.path);
          row.done(TMDB ? "Uploaded ✓ — matching…" : "Done ✓");
        } catch (err) { row.fail(err.message); }
      }
      await loadLibrary();
      if (TMDB && added.length) runTidy(added, { popup: true });
      else toast(TMDB ? "Library updated" : "Added — connect TMDB to identify and tidy them automatically");
    },
  });
}

function manageShow(body) {
  const shows = LIB.filter((t) => t.type === "show").sort((a, b) => a.title.localeCompare(b.title));
  body.innerHTML = `
    <form class="form ac-form" id="showForm" autocomplete="off">
      <div class="field full"><label>Show</label>
        <select name="existing"><option value="">➕ New show…</option>${shows.map((s) => `<option value="${esc(s.id)}">${esc(s.title)} (${s.episodes.length ? s.episodes.length + " episodes" : "no episodes yet"})</option>`).join("")}</select></div>
      <div class="new-only field"><label>Show title *</label><input name="title"></div>
      <div class="new-only field"><label>Save to</label>${saveToSelect("showRoot", true)}</div>
      <div class="new-only field"><label>Year</label><input name="year" inputmode="numeric" maxlength="4"></div>
      <div class="new-only field"><label>Genres</label><input name="genres" placeholder="Drama, Comedy"></div>
      <div class="new-only field"><label>Age rating</label><input name="maturity" placeholder="12, 15…"></div>
      <div class="new-only field full"><label>Description</label><textarea name="description"></textarea></div>
      <div class="new-only field"><label>Poster</label><div class="drop" data-role="poster"><input type="file"><div><b>Drop image</b></div></div></div>
      <div class="new-only field"><label>Backdrop</label><div class="drop" data-role="backdrop"><input type="file"><div><b>Drop image</b></div></div></div>
      <div class="field full"><label>Episodes *</label>
        <div class="drop" id="epDrop"><input type="file"><div><b>Drop episode files</b> — season &amp; episode are read from the names; fix them below if needed.</div></div></div>
      <div class="field full ep-rows" id="epRows"></div>
      ${TMDB ? `<label class="check full"><input type="checkbox" name="tmdb" checked> Fill in details &amp; episode names from TMDB</label>` : ""}
      <div class="full"><button class="btn btn-accent" type="submit">${I.plus} Add episodes</button></div>
    </form>
    <div class="upl-list" id="showList"></div>`;
  const f = $("#showForm");
  if (MANAGE_PARAMS.get("show")) f.existing.value = MANAGE_PARAMS.get("show");
  const toggleNew = () => body.querySelectorAll(".new-only").forEach((x) => (x.style.display = f.existing.value ? "none" : ""));
  f.existing.onchange = toggleNew; toggleNew();
  const imgs = {};
  body.querySelectorAll(".drop[data-role]").forEach((z) => dropZone(z, {
    accept: IMAGE_ACCEPT, onFiles: ([file]) => { imgs[z.dataset.role] = file; z.querySelector("div").innerHTML = `<img class="prev" src="${URL.createObjectURL(file)}">`; },
  }));
  const eps = [];
  const drawRows = () => {
    const box = $("#epRows");
    box.innerHTML = eps.length ? `<div class="ep-row" style="background:none;color:#888;font-weight:700"><span>File</span><span>Season</span><span>Episode</span><span>Episode title</span><span></span></div>` : "";
    eps.forEach((e, i) => {
      const r = h(`<div class="ep-row"><span class="fname" title="${esc(e.file.name)}">${esc(e.file.name)}</span>
        <input type="number" min="1" value="${e.season}"><input type="number" min="1" value="${e.episode}"><input class="t" value="${esc(e.title)}" placeholder="(optional)"><button type="button" title="Remove">×</button></div>`);
      const [s, n, t] = r.querySelectorAll("input");
      s.oninput = () => (e.season = +s.value || 1); n.oninput = () => (e.episode = +n.value || 1); t.oninput = () => (e.title = t.value);
      r.querySelector("button").onclick = () => { eps.splice(i, 1); drawRows(); };
      box.append(r);
    });
  };
  dropZone($("#epDrop"), {
    accept: VIDEO_ACCEPT, multiple: true,
    onFiles: (fs) => {
      fs.sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true })).forEach((file) => {
        const p = parseFileName(file.name);
        eps.push({ file, season: p.season || 1, episode: p.episode || eps.length + 1, title: p.epTitle });
        if (!f.existing.value && !f.title.value && p.title) f.title.value = p.title;
      });
      drawRows();
    },
  });
  f.onsubmit = async (e) => {
    e.preventDefault();
    if (!eps.length) return toast("Add some episode files");
    if (!f.existing.value && !f.title.value.trim()) return toast("Give the show a title");
    const lst = $("#showList");
    f.querySelector("button[type=submit]").disabled = true;
    try {
      let id = f.existing.value;
      if (!id) {
        id = (await api("/api/titles", { type: "show", title: f.title.value, year: f.year.value, description: f.description.value, genres: list(f.genres.value), maturity: f.maturity.value, root: $("#showRoot")?.value || "main" })).id;
        for (const role of ["poster", "backdrop"]) if (imgs[role]) await uploadFile(imgs[role], { id, role });
      }
      const added = [];
      for (const ep of eps) {
        const r = uploadRow(lst, `S${ep.season}:E${ep.episode} ${ep.title || ep.file.name}`, ep.file.size);
        try { const up = await uploadFile(ep.file, { id, role: "episode", season: ep.season, episode: ep.episode, title: ep.title }, r.progress); if (up.path) added.push(up.path); r.done(); }
        catch (err) { r.fail(err.message); }
      }
      await loadLibrary();
      if (f.tmdb?.checked && added.length) runTidy(added, { popup: true });
      else toast("Episodes added");
      const keep = [...lst.children];
      manageShow(body);
      $("#showList").append(...keep);
    } catch (err) { toast(err.message); f.querySelector("button[type=submit]").disabled = false; }
  };
}

function manageLibrary(body, opts = {}) {
  const items = [...LIB].sort((a, b) => (b.available - a.available) || a.title.localeCompare(b.title));
  body.innerHTML = `<section class="set-card lib-folders-card"><h3>Folders</h3>
      <p class="set-sub">Local folders, external drives or your Google Drive mount.</p>
      <div id="libFolders" class="lf-list"><div class="sk-ep"></div></div></section>
    <h3 class="lib-h">Titles</h3>
    <div style="display:flex;gap:10px;margin-bottom:18px;align-items:center">
      <button class="small-btn" id="rescan">↻ Rescan folders</button>
      <span style="color:#888;font-size:13px">${AVAIL().filter((t) => t.type === "movie").length} films · ${AVAIL().filter((t) => t.type === "show").length} shows ready to watch${LIB.length > AVAIL().length ? ` · ${LIB.length - AVAIL().length} saved without a file` : ""}</span></div>
    <div class="lib-list"></div>`;
  $("#rescan").onclick = async () => { await loadLibrary(); manageLibrary(body); toast("Library rescanned"); };
  const tidyBar = h(`<div class="tidy-bar">
      <button class="small-btn accent" data-t="tidy">✨ Match &amp; tidy library</button>
      <button class="small-btn review-pill" data-t="review" hidden>Needs review <b>0</b></button>
      <button class="small-btn" data-t="undo" hidden>↩ Undo last tidy</button>
      <span class="tidy-note"></span></div>`);
  body.querySelector(".lib-list").before(tidyBar);
  const tidyPanel = h(`<div class="tidy-panel" hidden></div>`);
  tidyBar.after(tidyPanel);
  const refreshTidyBar = async () => {
    let st; try { st = await (await fetch("/api/tidy/status")).json(); } catch { return; }
    const rv = tidyBar.querySelector('[data-t="review"]');
    rv.hidden = !st.review.length; rv.querySelector("b").textContent = st.review.length;
    tidyBar.querySelector('[data-t="undo"]').hidden = !st.canUndo;
    tidyBar.querySelector(".tidy-note").textContent = st.tmdb ? "" : "Connect TMDB (Home page) to identify files automatically.";
  };
  refreshTidyBar();
  tidyBar.onclick = async (e) => {
    const t = e.target.closest("[data-t]")?.dataset.t; if (!t) return;
    if (t === "review") return openReview();
    if (t === "undo") {
      try { const r = await api("/api/tidy/undo", {}); toast(`Undone — ${r.undone} file${r.undone === 1 ? "" : "s"} put back`); await loadLibrary(); manageLibrary(body); }
      catch (err) { toast(err.message); }
    }
    if (t === "tidy") {
      tidyPanel.hidden = false;
      tidyPanel.innerHTML = `<div class="tidy-progress"><span class="dot-spin"></span><b>Looking at your files…</b><span class="tp-count"></span></div>`;
      try {
        const r = await api("/api/tidy", { all: true, preview: true });
        if (!r.job) { tidyPanel.innerHTML = `<p class="tidy-done">✓ ${esc(r.message || "Everything already looks tidy")}</p>`; return; }
        const st = await waitTidy((j) => { const c = tidyPanel.querySelector(".tp-count"); if (c) c.textContent = ` ${j.done}/${j.total}`; });
        renderTidyPreview(tidyPanel, st.job.preview, body);
      } catch (err) { tidyPanel.innerHTML = `<p class="tidy-done err">⚠️ ${esc(err.message)}</p>`; }
    }
  };
  const box = body.querySelector(".lib-list");
  if (!items.length) box.innerHTML = `<p class="search-empty" style="padding:0">No titles yet. ${CAN_ADMIN ? "Add the folder your films and shows are in with <b>Add folder</b> above, or put files in the built-in Library folder and press <b>Rescan folders</b>." : "The owner hasn't added any films or shows yet."}</p>`;
  items.forEach((t) => {
    const img = landscapeImg(t);
    const el = h(`<div class="lib-item">
      <div class="li-img">${img ? `<img src="${esc(img)}" alt="">` : fallbackArt(t)}</div>
      <div><h4>${esc(t.title)} ${t.year ? `<span style="color:#888;font-weight:400">(${esc(t.year)})</span>` : ""} ${t.featured ? `<span class="badge" style="color:var(--accent-2);border-color:var(--accent-2)">FEATURED</span>` : ""}</h4>
        <div class="li-sub">${!t.available ? `<span class="chip-na">No file yet</span> · ` : ""}${srcChip(t, "sm")} ${t.type === "show" ? `Show · ${t.episodes.length} episode${t.episodes.length === 1 ? "" : "s"}` : "Film"} · ${t.genres.length ? esc(t.genres.join(", ")) : "no genres"}</div>
        ${pathLine(titleRel(t))}</div>
      <div class="li-btns">
        ${t.available ? `<button class="small-btn" data-a="play">Play</button>` : `<button class="small-btn" data-a="addfile">${t.type === "show" ? "Add episodes" : "Add file"}</button>`}
        ${TMDB ? `<button class="small-btn" data-a="tmdb">Fetch from TMDB</button>` : ""}
        <button class="small-btn accent" data-a="edit">Edit</button>
      </div></div>`);
    el.dataset.id = t.id;
    if (!img) needThumb(el.querySelector(".li-img"), t);
    el.querySelector('[data-a="play"]')?.addEventListener("click", () => playTitle(t));
    el.querySelector('[data-a="addfile"]')?.addEventListener("click", (e) => addFileFlow(t, e.currentTarget));
    el.querySelector('[data-a="tmdb"]')?.addEventListener("click", async (e) => {
      e.target.textContent = "Fetching…";
      try { await api("/api/tmdb", { id: t.id }); await loadLibrary(); toast("Updated from TMDB"); manageLibrary(body); }
      catch (err) { toast(err.message); e.target.textContent = "Fetch from TMDB"; }
    });
    el.querySelector('[data-a="edit"]').onclick = () => titleEditor(t);
    box.append(el);
    if (MANAGE_PARAMS.get("edit") === t.id) {
      MANAGE_PARAMS.delete("edit");
      setTimeout(() => { el.scrollIntoView({ behavior: "smooth", block: "center" }); titleEditor(t); }, 100);
    }
  });
  renderFolders($("#libFolders"));
  mountAddCustom(body, opts.addType || "");
  window.NimbusLibDelete?.mountLibrary(body, async () => { await loadLibrary(); manageLibrary(body); });   // Select → Delete… (libdelete.js)
}

/* Library → Advanced ▸ → Add custom: one form, Film or Show first, then only that type's fields.
   Everything is optional except the title and the video file(s). */
function mountAddCustom(body, addType) {
  const wrap = h(discHTML("Advanced", `<section class="set-card add-custom">
      <h3>Add custom</h3>
      <p class="set-sub">Add a film or show by hand. Only the title and the video file(s) are required.</p>
      <div class="seg ac-type" role="tablist">
        <button type="button" data-type="movie">Film</button><button type="button" data-type="show">Show</button>
      </div>
      <div class="ac-body"></div></section>`, { open: !!addType, hint: "Add custom" }));
  body.append(wrap);
  const acBody = wrap.querySelector(".ac-body");
  const pick = (type) => {
    wrap.querySelectorAll(".ac-type button").forEach((b) => b.classList.toggle("on", b.dataset.type === type));
    (type === "show" ? manageShow : manageMovie)(acBody);
  };
  wrap.querySelectorAll(".ac-type button").forEach((b) => b.onclick = () => pick(b.dataset.type));
  pick(addType === "show" ? "show" : "movie");
  if (addType) setTimeout(() => wrap.scrollIntoView({ behavior: "smooth", block: "start" }), 120);
}
/* ---------------------------------------------------------------- library folders */
let FOLDERS = [];
async function loadFolders() {
  try { FOLDERS = (await (await fetch("/api/folders", { cache: "no-store" })).json()).folders || []; } catch { FOLDERS = []; }
  return FOLDERS;
}
const KIND_LABEL = { auto: "Films & shows", movies: "Films", shows: "TV shows" };
const FICON = {
  folder: '<svg viewBox="0 0 24 24"><path d="M3 7.5A2.5 2.5 0 0 1 5.5 5H9l2 2.2h7.5A2.5 2.5 0 0 1 21 9.7v7.8A2.5 2.5 0 0 1 18.5 20h-13A2.5 2.5 0 0 1 3 17.5z"/></svg>',
  cloud: '<svg viewBox="0 0 24 24"><path d="M7 18.5h10.5a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.4 9.6 4.5 4.5 0 0 0 7 18.5z"/></svg>',
  home: '<svg viewBox="0 0 24 24"><path d="M3.5 11 12 4l8.5 7M6 9.5V20h12V9.5"/></svg>',
  film: '<svg viewBox="0 0 24 24"><rect x="3.5" y="5" width="17" height="14" rx="2.5"/><path d="M3.5 9.5h17M3.5 14.5h17M8 5v14M16 5v14"/></svg>',
  down: '<svg viewBox="0 0 24 24"><path d="M12 4v11M7 10.5l5 5 5-5M5 20h14"/></svg>',
  desk: '<svg viewBox="0 0 24 24"><rect x="3" y="4.5" width="18" height="12" rx="2"/><path d="M9 20h6M12 16.5V20"/></svg>',
  doc: '<svg viewBox="0 0 24 24"><path d="M7 3.5h7l4 4V20a.5.5 0 0 1-.5.5h-10A.5.5 0 0 1 7 20z"/><path d="M14 3.5V8h4"/></svg>',
  drive: '<svg viewBox="0 0 24 24"><rect x="3.5" y="7" width="17" height="10" rx="2.5"/><path d="M7 12h.01M10.5 12h6"/></svg>',
  lock: '<svg viewBox="0 0 24 24"><rect x="5" y="10.5" width="14" height="9.5" rx="2"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5"/></svg>',
};
/* where a title lives: folder name chip + full path (host computer only) */
const folderOf = (t) => FOLDERS.find((f) => f.id === (t.root || "main"));
const folderLabel = (f) => (f ? (f.main ? "Library" : f.name) : "Library");
function srcName(t) { const f = folderOf(t); return f ? folderLabel(f) : t.rootName && t.root !== "main" ? t.rootName : "Library"; }
function absPath(relPath) {
  if (!relPath || !CAN_MANAGE) return "";
  const m = /^@([^/]+)\/(.*)$/.exec(relPath);
  const f = FOLDERS.find((x) => x.id === (m ? m[1] : "main"));
  if (!f || !f.path) return "";
  const rest = (m ? m[2] : relPath).replace(/^~show\/.*$/, "");
  return (f.path.replace(/\/+$/, "") + (rest ? "/" + rest : ""));
}
const titleRel = (t) => (t.type === "movie" && t.videoPath ? t.videoPath : t.id);
const titlePath = (t) => absPath(titleRel(t));
function srcChip(t, cls = "") {
  const f = folderOf(t), p = titlePath(t);
  return `<span class="src-chip ${cls}${f?.remote ? " cloud" : ""}"${p ? ` title="${esc(p)}"` : ""}>${f?.remote ? FICON.cloud : f && !f.main ? FICON.folder : FICON.home}<span>${esc(srcName(t))}</span></span>`;
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch { const ta = h(`<textarea style="position:fixed;opacity:0"></textarea>`); ta.value = text; document.body.append(ta); ta.select(); document.execCommand("copy"); ta.remove(); }
  toast("Path copied");
}
function pathLine(relPath) {
  const p = absPath(relPath);
  if (!p) return "";
  return `<div class="path-line"><code title="${esc(p)}">${esc(p)}</code><button type="button" class="link-btn" data-copy="${esc(p)}">Copy</button>${ON_HOST ? `<button type="button" class="link-btn" data-reveal="${esc(relPath)}">Show in Finder</button>` : ""}</div>`;
}
document.addEventListener("click", async (e) => {
  if (!e.target.closest) return;   // synthetic events can target document/window
  const c = e.target.closest("[data-copy]"), r = e.target.closest("[data-reveal]");
  if (c) { e.stopPropagation(); copyText(c.dataset.copy); }
  if (r) {
    e.stopPropagation(); e.preventDefault();
    try { const j = await api("/api/reveal", { path: r.dataset.reveal }); if (j && j.error) throw new Error(j.error); toast("Opened in Finder"); }
    catch (err) { toast(/not found|404/i.test(err.message) ? `Couldn't open Finder — restart ${BRAND} after updating.` : err.message || "Couldn't open Finder"); }
  }
});
function saveToSelect(id, compact) {
  const opts = (FOLDERS.length ? FOLDERS : [{ id: "main", name: "Library", status: "ok", main: true }]).filter((f) => f.status === "ok");
  if (opts.length < 2 && !compact) return `<input type="hidden" id="${id}" value="main">`;
  return `${compact ? "" : `<label class="save-to-lbl" for="${id}">Save new files to</label>`}<select id="${id}" class="save-to">${opts.map((f) => `<option value="${esc(f.id)}">${esc(folderLabel(f))}${f.remote ? " (cloud)" : ""}</option>`).join("")}</select>`;
}
function statusChip(f) {
  if (f.status === "missing") return `<span class="lf-status off">Not connected</span>`;
  if (f.status === "denied") return `<span class="lf-status warn">Needs permission</span>`;
  return `<span class="lf-status ok">${f.count} title${f.count === 1 ? "" : "s"}</span>`;
}
async function renderFolders(box) {
  await loadFolders();
  if (!box.isConnected) return;
  box.innerHTML = FOLDERS.map((f) => `
    <div class="lf-row ${f.status !== "ok" ? "dim" : ""}" data-id="${esc(f.id)}">
      <div class="lf-icon">${f.remote ? FICON.cloud : f.main ? FICON.home : FICON.folder}</div>
      <div class="lf-main">
        <div class="lf-name">${esc(folderLabel(f))} <span class="lf-kind">${f.main ? "Built-in" : KIND_LABEL[f.kind] || "Films & shows"}</span> ${statusChip(f)}</div>
        <div class="lf-path" title="${esc(f.path)}">${esc(f.path)}</div>
        ${f.error && f.status !== "ok" ? `<div class="lf-err">${esc(f.error)}</div>` : ""}
      </div>
      ${CAN_ADMIN ? `<label class="lf-toggle" title="When on, ${BRAND} renames and files things here to match TMDB (undoable). When off, files here are never touched.">
        <input type="checkbox" data-rename ${f.rename ? "checked" : ""}><span class="lf-switch"></span><span>Tidy &amp; rename files here</span></label>
      <div class="lf-btns">
        <button class="small-btn" data-rescan>Rescan</button>
        ${f.main ? "" : `<button class="small-btn ghost" data-remove>Remove</button>`}
      </div>` : ""}
    </div>`).join("") + (CAN_ADMIN ? `<button class="lf-add" data-add>${I.plus}<span>Add folder</span></button>` : `<p class="set-sub lf-note">Folders are added and removed by the owner.</p>`);
  box.onclick = async (e) => {
    if (e.target.closest("[data-add]")) return openFolderPicker(() => renderFolders(box));
    const row = e.target.closest(".lf-row"); if (!row) return;
    const id = row.dataset.id;
    const rb = e.target.closest("[data-rescan]"), xb = e.target.closest("[data-remove]");
    if (rb) {
      rb.disabled = true; rb.textContent = "Scanning…";
      try {
        const r = await api("/api/folders", { action: "rescan", id });
        await loadLibrary(); renderFolders(box);
        if (r.job) followTidy(r.job); else toast("Folder rescanned ✓");
      } catch (err) { toast(err.message); rb.disabled = false; rb.textContent = "Rescan"; }
    }
    if (xb) {
      if (!xb.dataset.sure) { xb.dataset.sure = 1; xb.textContent = "Remove from Nimbus?"; xb.classList.add("danger"); return; }
      try { await api("/api/folders", { action: "remove", id }); toast("Removed — the files themselves weren't touched"); await loadLibrary(); renderFolders(box); }
      catch (err) { toast(err.message); }
    }
  };
  box.onchange = async (e) => {
    const cb = e.target.closest("[data-rename]"); if (!cb) return;
    const id = cb.closest(".lf-row").dataset.id;
    try {
      await api("/api/folders", { action: "update", id, rename: cb.checked });
      toast(cb.checked ? "Nimbus may tidy & rename files in this folder (you can undo)" : "Files in this folder will never be renamed");
      loadFolders();
    } catch (err) { toast(err.message); cb.checked = !cb.checked; }
  };
}
async function followTidy(job) {
  const pill = tidyPill("Identifying titles…");
  const st = await waitTidy((j) => { pill.querySelector("span").textContent = `Identifying… ${j.done}/${j.total}`; });
  pill.remove();
  await loadLibrary();
  const j = st.job;
  toast(`${j.applied} title${j.applied === 1 ? "" : "s"} identified${j.review ? ` · ${j.review} need a quick check` : ""}`);
  if (location.hash.startsWith("#/manage")) { renderedHash = null; renderPage(location.hash); }
  if (st.review.length) openReview();
}
const PERM_HINT = (name) => `macOS hasn't let ${BRAND} into “${name}”. Open System Settings → Privacy & Security → Files & Folders (or Full Disk Access), allow Terminal, then restart ${BRAND}.`;
function openFolderPicker(onAdded) {
  $("#pickWrap")?.remove();
  const wrap = h(`<div id="pickWrap" class="review-wrap"><div class="review fp">
    <button class="md-close" data-x aria-label="Close">${I.x}</button>
    <div class="fp-stage"></div></div></div>`);
  const stage = wrap.querySelector(".fp-stage");
  const close = () => { wrap.classList.remove("show"); setTimeout(() => wrap.remove(), 320); };
  wrap.addEventListener("click", (e) => { if (e.target === wrap || e.target.closest("[data-x]")) close(); });
  document.body.append(wrap);
  requestAnimationFrame(() => wrap.classList.add("show"));
  let cur = null;
  const browse = async (path) => {
    stage.querySelector(".fp-list")?.classList.add("loading");
    let d;
    try { d = await getJSON("/api/browse?path=" + encodeURIComponent(path || "")); }
    catch (err) { d = { error: err.message === RESTART_MSG ? RESTART_MSG : `Couldn't reach ${BRAND}.`, dirs: [], crumbs: [], shortcuts: [] }; }
    if (!d.shortcuts || !d.shortcuts.length) d.shortcuts = [["Home", "~", "home"], ["Movies", "~/Movies", "film"], ["Downloads", "~/Downloads", "down"],
      ["Desktop", "~/Desktop", "desk"], ["Documents", "~/Documents", "doc"], ["Google Drive (rclone)", "~/NimbusDrive", "cloud"], ["External drives", "/Volumes", "drive"]]
      .map(([name, path, icon]) => ({ name, path, icon }));
    cur = d;
    stage.innerHTML = `
      <h2>Add a folder</h2>
      <p class="rv-sub">Pick the folder that holds your films or shows — ${BRAND} plays them straight from there.</p>
      <div class="fp-body">
        <aside class="fp-side">${(d.shortcuts || []).map((s) => `<button class="fp-short ${d.path === s.path ? "on" : ""}" data-go="${esc(s.path)}">${FICON[s.icon] || FICON.folder}<span>${esc(s.name)}</span></button>`).join("")}</aside>
        <section class="fp-main">
          <div class="fp-crumbs">${d.parent ? `<button class="fp-up" data-go="${esc(d.parent)}" title="Up">${I.left}</button>` : ""}${(d.crumbs || []).slice(-4).map((c, i, a) => `<button data-go="${esc(c.path)}" class="${i === a.length - 1 ? "on" : ""}">${esc(c.name)}</button>`).join(`<i>›</i>`)}</div>
          <div class="fp-list">
            ${d.error ? `<div class="fp-err">${FICON.lock}<p>${esc(d.error)}</p>${d.hint ? `<p class="fp-hint">${esc(d.hint)}</p>` : d.error !== RESTART_MSG && /permission|not permitted|denied/i.test(d.error) ? `<p class="fp-hint">${esc(PERM_HINT((d.crumbs || []).slice(-1)[0]?.name || "this folder"))}</p>` : ""}</div>` : ""}
            ${(d.dirs || []).map((x) => `<button class="fp-dir ${x.locked ? "locked" : ""}" data-go="${esc(x.path)}"${x.locked ? ` title="${esc(x.hint || PERM_HINT(x.name))}"` : ""}>
                <span class="fp-ic">${x.locked ? FICON.lock : FICON.folder}</span><b>${esc(x.name)}</b>
                <em>${x.locked ? esc(x.hint ? "Needs permission — hover for how" : "Needs permission — hover for how") : [x.dirs ? `${x.dirs} folder${x.dirs === 1 ? "" : "s"}` : "", x.videos ? `${x.videos} video${x.videos === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · ") || "Empty"}</em>
                ${I.right}</button>`).join("")}
            ${!d.error && !(d.dirs || []).length ? `<p class="fp-empty">No folders in here${d.videos ? ` — but there ${d.videos === 1 ? "is 1 video" : `are ${d.videos} videos`}` : ""}.</p>` : ""}
          </div>
        </section>
      </div>
      <div class="fp-foot">
        <div class="fp-here">${FICON.folder}<span><b>${esc((d.crumbs || []).slice(-1)[0]?.name || d.path)}</b>${d.videos ? ` · ${d.videos} video${d.videos === 1 ? "" : "s"} here` : ""}</span></div>
        <button class="btn btn-white" data-use ${d.error ? "disabled" : ""}>Use this folder</button>
      </div>`;
  };
  const step2 = () => {
    const name = (cur.crumbs || []).slice(-1)[0]?.name || "Folder";
    stage.innerHTML = `
      <h2>What's in “${esc(name)}”?</h2>
      <p class="rv-sub fp-path">${esc(cur.path)}</p>
      <div class="fp-kinds">
        <button class="fp-kind on" data-kind="auto">${FICON.folder}<b>A mix</b><span>${BRAND} works out what's a film and what's a show — great for Downloads.</span></button>
        <button class="fp-kind" data-kind="movies">${FICON.film}<b>Films</b><span>Every file or folder is a film.</span></button>
        <button class="fp-kind" data-kind="shows">${FICON.desk}<b>TV shows</b><span>Every folder is a show (seasons inside).</span></button>
      </div>
      <div class="fp-opts">
        <label class="fp-name">Name <input value="${esc(name)}" maxlength="40"></label>
        <label class="lf-toggle"><input type="checkbox" data-rename><span class="lf-switch"></span><span>Tidy &amp; rename files here<small>Off: files are never touched — ${BRAND} still recognises them. On: renames &amp; files them like your library (undoable).</small></span></label>
      </div>
      <div class="fp-foot"><button class="btn btn-grey" data-back>${I.left} Back</button><button class="btn btn-white" data-add>${I.plus} Add folder</button></div>`;
  };
  stage.addEventListener("click", async (e) => {
    const go = e.target.closest("[data-go]");
    if (go) return browse(go.dataset.go);
    if (e.target.closest("[data-use]")) return step2();
    if (e.target.closest("[data-back]")) return browse(cur.path);
    const k = e.target.closest(".fp-kind");
    if (k) { stage.querySelectorAll(".fp-kind").forEach((b) => b.classList.toggle("on", b === k)); return; }
    const add = e.target.closest("[data-add]");
    if (add) {
      add.disabled = true; add.innerHTML = "Scanning…";
      try {
        const r = await api("/api/folders", { action: "add", path: cur.path, kind: stage.querySelector(".fp-kind.on")?.dataset.kind || "auto",
          name: stage.querySelector(".fp-name input").value, rename: stage.querySelector("[data-rename]").checked });
        close();
        toast(`Added “${stage.querySelector(".fp-name input").value}” — ${r.count} title${r.count === 1 ? "" : "s"} found`);
        await loadLibrary();
        onAdded && onAdded(r);
        if (r.job) followTidy(r.job);
      } catch (err) {
        add.disabled = false; add.innerHTML = `${I.plus} Add folder`;
        let n = stage.querySelector(".fp-err2");
        if (!n) { n = h(`<p class="fp-err2"></p>`); stage.querySelector(".fp-opts").after(n); }
        n.textContent = "⚠️ " + err.message;
      }
    }
  });
  browse("");
}

/* ---------------------------------------------------------------- auto-match & tidy */
async function waitTidy(onTick) {
  for (;;) {
    await sleep(900);
    let st; try { st = await (await fetch("/api/tidy/status")).json(); } catch { continue; }
    onTick && onTick(st.job);
    if (st.job.status !== "running") return st;
  }
}
async function runTidy(videos, { popup = false } = {}) {
  const pill = tidyPill(`Identifying ${videos.length} title${videos.length === 1 ? "" : "s"}…`);
  try {
    const r = await api("/api/tidy", { videos });
    if (!r.job) { pill.remove(); return; }
    const st = await waitTidy((j) => { pill.querySelector("span").textContent = `Identifying… ${j.done}/${j.total}`; });
    pill.remove();
    await loadLibrary();
    const j = st.job;
    toast(`${j.applied} title${j.applied === 1 ? "" : "s"} matched & tidied${j.review ? ` · ${j.review} need a quick check` : ""}`);
    if (location.hash.startsWith("#/manage")) { renderedHash = null; renderPage(location.hash); }
    if (popup && st.review.length) openReview();
  } catch (e) { pill.remove(); toast(e.message); }
}
function tidyPill(text) {
  $("#tidyPill")?.remove();
  const p = h(`<div id="tidyPill" class="tidy-pill"><i class="dot-spin"></i><span>${esc(text)}</span></div>`);
  document.body.append(p);
  return p;
}
function renderTidyPreview(panel, items, body) {
  const sure = items.filter((x) => x.pick && x.to && x.to !== x.video);
  const unsure = items.filter((x) => !x.pick);
  const fine = items.filter((x) => x.pick && x.to === x.video);
  const base = (p) => String(p || "").split("/").pop();
  panel.classList.add("tidy-sheet");
  panel.innerHTML = `
    <div class="ts-head">
      <div><h3>Tidy up your library</h3>
        <p>${sure.length ? `${sure.length} title${sure.length === 1 ? "" : "s"} can be renamed to match TMDB` : "Nothing needs renaming"}${unsure.length ? ` · ${unsure.length} need${unsure.length === 1 ? "s" : ""} a quick check` : ""}${fine.length ? ` · ${fine.length} already tidy` : ""}</p></div>
      ${sure.length ? `<label class="ts-all"><input type="checkbox" checked data-all><span class="ts-box"></span>Select all</label>` : ""}
    </div>
    <div class="ts-list">${sure.map((x, i) => `
      <label class="ts-row">
        <input type="checkbox" checked data-i="${i}"><span class="ts-box"></span>
        <div class="ts-thumb">${x.pick.poster ? `<img src="${esc(x.pick.poster)}" alt="" loading="lazy">` : `<span>${esc((x.pick.title || "?")[0])}</span>`}</div>
        <div class="ts-names">
          <div class="ts-new">${esc(x.pick.title)}${x.pick.year ? ` <em>${x.pick.year}</em>` : ""}</div>
          <div class="ts-old" title="${esc(x.video)}">${esc(base(x.video))}</div>
          <div class="ts-to" title="${esc(x.to)}">→ ${esc(x.to)}</div>
        </div>
        <span class="ts-score">${Math.round(x.pick.score * 100)}%</span>
      </label>`).join("")}</div>
    <div class="ts-bar">
      ${unsure.length ? `<button class="pill-btn" data-review>Check the ${unsure.length} unsure one${unsure.length === 1 ? "" : "s"}</button>` : ""}
      <button class="ts-quiet" data-close>Close</button>
      <span style="flex:1"></span>
      ${sure.length ? `<button class="btn btn-white" data-apply>Apply <b class="ts-n">${sure.length}</b> change${sure.length === 1 ? "" : "s"}</button>` : ""}
    </div>`;
  const updateN = () => {
    const n = panel.querySelectorAll("[data-i]:checked").length;
    const b = panel.querySelector("[data-apply]");
    if (b) { b.innerHTML = `Apply <b class="ts-n">${n}</b> change${n === 1 ? "" : "s"}`; b.disabled = !n; }
  };
  panel.querySelector("[data-all]")?.addEventListener("change", (e) => { panel.querySelectorAll("[data-i]").forEach((c) => (c.checked = e.target.checked)); updateN(); });
  panel.querySelectorAll("[data-i]").forEach((c) => c.addEventListener("change", updateN));
  panel.querySelector("[data-close]").onclick = () => { panel.hidden = true; };
  panel.querySelector("[data-review]")?.addEventListener("click", () => openReview(unsure.map((x) => ({ video: x.video, name: base(x.video), parsed: x.parsed, candidates: x.candidates }))));
  panel.querySelector("[data-apply]")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const chosen = [...panel.querySelectorAll("[data-i]:checked")].map((c) => sure[+c.dataset.i]);
    btn.disabled = true; btn.textContent = "Renaming…";
    try {
      const r = await api("/api/tidy/apply", { items: chosen.map((x) => ({ video: x.video, tmdb_id: x.pick.tmdb_id, kind: x.pick.kind, title: x.pick.title, parsed: x.parsed })) });
      const bad = r.results.filter((x) => !x.ok);
      toast(`${r.results.length - bad.length} renamed${bad.length ? ` · ${bad.length} failed` : ""} — you can undo this`);
      await loadLibrary(); manageLibrary(body);
    } catch (err) { toast(err.message); btn.disabled = false; updateN(); }
  });
}
/* Review popup: files that are clearly the same thing (all episodes of one show in one folder, the parts of one
   film) are ONE question. Confirming files the whole group; the server remembers the choice and files any other
   waiting or future files with that name without asking again. */
const rvBase = (p) => String(p || "").split("/").pop();
function reviewGroupKey(it) {
  if (it.group) return it.group;
  const p = it.parsed || {};
  const n = String(p.title || p.hint || rvBase(it.video)).toLowerCase().replace(/&/g, "and").replace(/[’'`]/g, "").replace(/[^a-z0-9]+/g, " ").replace(/\b(the|a|an)\b/g, " ").trim().replace(/\s+/g, " ");
  const dir = it.video.split("/").slice(0, -1).join("/");
  return p.kind === "episode" ? `show|${n}|${it.video.startsWith("@") ? it.video.split("/")[0] : ""}` : `movie|${n}|${p.year || ""}|${dir}`;
}
function groupReview(items) {
  const map = new Map();
  for (const it of items) {
    const k = reviewGroupKey(it);
    if (!map.has(k)) map.set(k, { key: k, items: [] });
    map.get(k).items.push(it);
  }
  return [...map.values()].map((g) => {
    g.items.sort((x, y) => ((x.parsed?.season || 0) - (y.parsed?.season || 0)) || ((x.parsed?.episode || 0) - (y.parsed?.episode || 0)) || x.video.localeCompare(y.video));
    const lead = g.items.find((x) => x.candidates?.length) || g.items[0];
    return { ...g, parsed: lead.parsed, candidates: lead.candidates || [], episodes: lead.parsed?.kind === "episode" };
  });
}
function reviewToast(msg, onUndo) {
  $("#rvToast")?.remove();
  const el = h(`<div id="rvToast" class="rv-toast" role="status"><span>${esc(msg)}</span>${onUndo ? `<button data-undo>Undo</button>` : ""}</div>`);
  document.body.append(el);
  requestAnimationFrame(() => el.classList.add("show"));
  const bye = () => { el.classList.remove("show"); setTimeout(() => el.remove(), 300); };
  const t = setTimeout(bye, 7000);
  el.querySelector("[data-undo]")?.addEventListener("click", async () => { clearTimeout(t); bye(); await onUndo(); });
}
async function openReview(items) {
  if (!items) { try { items = (await (await fetch("/api/tidy/status")).json()).review; } catch { items = []; } }
  $("#reviewWrap")?.remove();
  $("#reviewNudge")?.remove();
  if (!items.length) return toast("Nothing needs checking ✓");
  let groups = groupReview(items);
  let idx = 0, filed = 0, left = 0, changed = false;
  const wrap = h(`<div id="reviewWrap" class="review-wrap"><div class="review">
    <button class="md-close" data-x aria-label="Close">${I.x}</button>
    <div class="rv-stage"></div></div></div>`);
  const stage = wrap.querySelector(".rv-stage");
  const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
  const describe = (g) => {
    const p = g.parsed, n = g.items.length;
    if (!p) return "";
    if (g.episodes) return n > 1 ? `${plural(n, "episode")} that look like “${p.title || p.hint || "?"}”` : `Looks like episode ${p.season}×${String(p.episode).padStart(2, "0")} of “${p.title || "?"}”`;
    return `${n > 1 ? `${n} files of ` : "Looks like "}the film “${p.title || "?"}”${p.year ? ` (${p.year})` : ""}`;
  };
  const posterHTML = (c) => `<button class="rv-card" data-id="${c.tmdb_id}" data-kind="${c.kind}" data-title="${esc(c.title)}">
      <div class="rv-art">${c.poster ? `<img src="${esc(c.poster)}" alt="" loading="lazy">` : `<span>${esc((c.title || "?")[0])}</span>`}<i class="rv-tick">${I.check}</i></div>
      <b>${esc(c.title)}</b>
      <span class="rv-meta">${c.year || "—"} <i class="rv-chip">${c.kind === "show" ? "Series" : "Film"}</i>${c.score ? `<em>${Math.round(c.score * 100)}%</em>` : ""}</span>
    </button>`;
  const dots = () => {
    const total = groups.length;
    if (total < 2) return "";
    if (total > 30) return `<div class="rv-bar"><i style="width:${Math.round((idx / total) * 100)}%"></i></div>`;
    return `<div class="rv-dots">${groups.map((_, i) => `<i class="${i === idx ? "on" : i < idx ? "done" : ""}"></i>`).join("")}</div>`;
  };
  const close = async () => {
    wrap.classList.remove("show"); setTimeout(() => wrap.remove(), 320);
    if (!$("#modalWrap").classList.contains("open") && !$("#player").classList.contains("open")) overlayPauseHero(false);
    if (changed) { await loadLibrary(); if (location.hash.startsWith("#/manage")) { renderedHash = null; renderPage(location.hash); } }
  };
  const finish = () => {
    stage.innerHTML = `<div class="rv-finish">
      <div class="rv-cloud">☁️</div>
      <h2>All sorted ✨</h2>
      <p>${filed ? `${plural(filed, "file")} tidied and filed.` : "Nothing was changed."}${left ? ` ${left} left as ${left === 1 ? "it was" : "they were"}.` : ""}</p>
      <button class="btn btn-white" data-done>Done</button></div>`;
    stage.querySelector("[data-done]").onclick = close;
  };
  // the server just filed other waiting files of the same show/film: drop them from the questions still to come
  const dropFiled = (videos) => {
    const gone = new Set(videos);
    groups = groups.map((g, i) => i <= idx ? g : { ...g, items: g.items.filter((x) => !gone.has(x.video)) }).filter((g, i) => i <= idx || g.items.length);
  };
  const show = (dir = 1) => {
    if (idx >= groups.length) return finish();
    const g = groups[idx], n = g.items.length, many = n > 1;
    const name = g.parsed?.title || g.parsed?.hint || "";
    const files = g.items.slice(0, 3).map((x) => `<span title="${esc(x.video)}">${esc(x.name || rvBase(x.video))}</span>`).join("");
    stage.innerHTML = `<div class="rv-step ${dir < 0 ? "back" : ""}">
      <div class="rv-top">${dots()}<span class="rv-of">${idx + 1} of ${groups.length}</span></div>
      ${many ? `<p class="rv-group">${esc(name || "These files")} · ${plural(n, g.episodes ? "episode" : "file")}</p>` : ""}
      <h2>${many ? (g.episodes ? "Which show is this?" : "Which film is this?") : "Which one is this?"}</h2>
      <p class="rv-file rv-files">${files}${n > 3 ? `<em>and ${n - 3} more</em>` : ""}</p>
      ${g.candidates?.length ? `<p class="rv-hint">${esc(describe(g))}</p>` : ""}
      <div class="rv-row">${g.candidates?.length ? g.candidates.slice(0, 6).map(posterHTML).join("") : `<p class="rv-none">${esc(BRAND)} couldn't find a match${name ? ` for “${esc(name)}”` : ""}. Try searching below.</p>`}</div>
      <button class="rv-more" data-more>${many && g.episodes ? "Pick a different show" : "Not here? Search for it"}</button>
      <div class="rv-search" hidden>
        <div class="rv-pill"><svg viewBox="0 0 24 24"><circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5 21 21"/></svg>
          <input placeholder="Search by title (add a year to narrow it)" value="${esc(name)}"></div>
        <div class="seg rv-kind"><button data-k="movie" class="${!g.episodes ? "on" : ""}">Films</button><button data-k="show" class="${g.episodes ? "on" : ""}">Series</button></div>
      </div>
      <div class="rv-foot">
        <button class="rv-quiet" data-back ${idx ? "" : "disabled"}>${I.left} Back</button>
        <span style="flex:1"></span>
        <button class="rv-quiet" data-keep title="Leave ${many ? "these files and their names" : "the file and its name"} as they are">Keep as is</button>
        <button class="rv-quiet" data-skip title="Decide later">${many ? "Skip all" : "Skip"}</button>
        <button class="btn btn-white rv-use" data-use disabled>${many ? `Use this for all ${n}` : "Use this"}</button>
      </div></div>`;
    const step = stage.querySelector(".rv-step");
    const row = step.querySelector(".rv-row");
    const useBtn = step.querySelector("[data-use]");
    const select = (card) => {
      row.querySelectorAll(".rv-card.sel").forEach((c) => c.classList.remove("sel"));
      if (card) card.classList.add("sel");
      useBtn.disabled = !card;
    };
    const first = row.querySelector(".rv-card");
    if (first && (g.candidates[0]?.score || 0) >= 0.6) select(first);
    const search = async () => {
      const q = step.querySelector(".rv-pill input").value.trim(); if (!q) return;
      const kind = step.querySelector(".rv-kind .on")?.dataset.k || "movie";
      row.innerHTML = `<div class="rv-none"><span class="dot-spin"></span> Searching…</div>`; select(null);
      let j = {}; try { j = await (await fetch(`/api/tidy/search?q=${encodeURIComponent(q)}&kind=${kind}`)).json(); } catch {}
      row.innerHTML = j.results?.length ? j.results.map(posterHTML).join("") : `<p class="rv-none">Nothing found for “${esc(q)}”.</p>`;
    };
    step.querySelector("[data-more]").onclick = (e) => {
      e.currentTarget.hidden = true;
      const box = step.querySelector(".rv-search"); box.hidden = false;
      const inp = box.querySelector("input"); inp.focus(); inp.select();
    };
    step.querySelector(".rv-pill input").onkeydown = (e) => { if (e.key === "Enter") search(); };
    step.querySelectorAll(".rv-kind button").forEach((b) => (b.onclick = () => {
      step.querySelectorAll(".rv-kind button").forEach((x) => x.classList.toggle("on", x === b)); search();
    }));
    const apply = async (card, keep) => {
      if (step.classList.contains("busy")) return;
      step.classList.add("busy");
      if (card) card.classList.add("picked");
      try {
        const payload = g.items.map((it) => keep ? { video: it.video, action: "keep" }
          : { video: it.video, tmdb_id: +card.dataset.id, kind: card.dataset.kind, title: card.dataset.title, parsed: it.parsed ? { ...it.parsed } : null });
        const r = await api("/api/tidy/apply", { items: payload });
        const ok = (r.results || []).filter((x) => x.ok).length;
        if (!ok) throw new Error((r.results || []).find((x) => !x.ok)?.error || "Couldn't apply that");
        changed = true;
        if (keep) left += ok; else filed += ok;
        if (r.auto?.count) {
          filed += r.auto.count;
          dropFiled(r.auto.videos || []);
          const what = r.auto.titles?.length === 1 ? ` of ${r.auto.titles[0]}` : "";
          reviewToast(`Matched ${r.auto.count} more ${r.auto.count === 1 ? "file" : g.episodes ? "episodes" : "files"}${what}`, async () => {
            try { await api("/api/tidy/undo", {}); toast("Undone"); changed = true; } catch (err) { toast(err.message); }
          });
        }
        await sleep(card ? 650 : 150);   // let the tick land before moving on
        idx++; show(1);
      } catch (err) { step.classList.remove("busy"); card?.classList.remove("picked"); toast(err.message); }
    };
    step.onclick = (e) => {
      const card = e.target.closest(".rv-card");
      if (e.target.closest("[data-skip]")) { left += n; idx++; return show(1); }
      if (e.target.closest("[data-back]")) { if (idx) { idx--; show(-1); } return; }
      if (e.target.closest("[data-keep]")) return apply(null, true);
      if (e.target.closest("[data-use]")) { const c = row.querySelector(".rv-card.sel"); if (c) apply(c, false); return; }
      if (card) { if (!many && card.classList.contains("sel")) return apply(card, false); select(card); }
    };
    step.ondblclick = (e) => { const card = e.target.closest(".rv-card"); if (card) apply(card, false); };
  };
  wrap.querySelector("[data-x]").onclick = close;
  wrap.addEventListener("click", (e) => { if (e.target === wrap) close(); });
  wrap.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
  document.body.append(wrap);
  overlayPauseHero(true);
  show(1);
  requestAnimationFrame(() => wrap.classList.add("show"));
}
let reviewNudged = 0;
function reviewNudge(n) {
  if (!CAN_MANAGE || !n || n <= reviewNudged || $("#reviewWrap") || document.body.classList.contains("gated")) return;
  reviewNudged = n;
  $("#reviewNudge")?.remove();
  const p = h(`<div id="reviewNudge" class="rv-nudge nav-nudge" role="button" tabindex="0" title="${n} ${n === 1 ? "title needs" : "titles need"} a quick check">
      <span class="rv-stack"></span>
      <span class="rv-ntext"><b>${n}</b><span> to review</span></span>
      <button class="rv-nx" data-x aria-label="Dismiss">${I.x}</button></div>`);
  p.onclick = (e) => {
    if (e.target.closest("[data-x]")) { p.classList.add("bye"); setTimeout(() => p.remove(), 250); return; }
    p.remove(); openReview();
  };
  ($(".nav-right") || document.body).prepend(p);
  // tiny stack of the pending titles' best-guess posters
  fetch("/api/tidy/status").then((r) => r.json()).then((st) => {
    const posters = (st.review || []).map((x) => x.candidates?.[0]?.poster).filter(Boolean).slice(0, 3);
    p.querySelector(".rv-stack").innerHTML = posters.length ? posters.map((u) => `<img src="${esc(u)}" alt="">`).join("") : `<i>✨</i>`;
  }).catch(() => { p.querySelector(".rv-stack").innerHTML = "<i>✨</i>"; });
}
/* ---------------------------------------------------------------- title editor (details + episodes) */
function titleEditor(t, startTab) {
  $("#edWrap")?.remove();
  const isShow = t.type === "show";
  const f = folderOf(t);
  const virtual = t.id.includes("/~show/");
  const canRename = isShow && !virtual && (!t.root || t.root === "main" || !!f?.rename);
  const si = t.skipIntro || {};
  const eps = isShow ? [
    ...t.episodes.map((e) => ({ videoPath: e.videoPath, season: e.season, episode: e.episode, title: e.title || "", description: e.description || "", thumb: e.thumb || autoThumbs.get(e.videoPath) || "", file: e.file || e.videoPath.split("/").pop(), hidden: false })),
    ...(t.hiddenEpisodes || []).map((e) => ({ videoPath: e.videoPath, season: e.season, episode: e.episode, title: e.title || "", description: "", thumb: "", file: e.videoPath.split("/").pop(), hidden: true })),
  ] : [];
  eps.forEach((e) => (e.orig = { season: e.season, episode: e.episode, title: e.title, description: e.description, hidden: e.hidden }));
  const wrap = h(`<div id="edWrap" class="review-wrap"><form class="review ed" autocomplete="off">
    <button type="button" class="md-close" data-x aria-label="Close">${I.x}</button>
    <div class="ed-head">
      <div class="ed-poster">${t.poster ? `<img src="${esc(t.poster)}" alt="">` : landscapeImg(t) ? `<img src="${esc(landscapeImg(t))}" alt="">` : fallbackArt(t)}</div>
      <div class="ed-headtext"><div class="ed-kicker">${isShow ? "Edit show" : "Edit film"}</div><h2>${esc(t.title)}</h2>
        <div class="ed-src">${srcChip(t)}</div>${pathLine(titleRel(t))}</div>
    </div>
    ${isShow ? `<div class="ed-tabs" role="tablist"><button type="button" data-tab="details">Details</button><button type="button" data-tab="episodes">Episodes <b>${t.episodes.length}</b></button></div>` : ""}
    <div class="ed-pane" data-pane="details">
      <div class="form ed-grid">
        <div class="field"><label>Title</label><input name="title" value="${esc(t.title)}"></div>
        <div class="field"><label>Year</label><input name="year" inputmode="numeric" value="${esc(t.year || "")}"></div>
        <div class="field"><label>Genres</label><input name="genres" value="${esc(t.genres.join(", "))}" placeholder="Drama, Sci-Fi"></div>
        <div class="field"><label>Maturity rating</label><input name="maturity" value="${esc(t.maturity || "")}" placeholder="e.g. 15"></div>
        ${isShow ? "" : `<div class="field"><label>Runtime (minutes)</label><input name="runtime" inputmode="numeric" value="${esc(t.runtime || "")}"></div>`}
        <div class="field${isShow ? "" : ""}"><label>Cast</label><input name="cast" value="${esc((t.cast || []).map((c) => c?.name || c).join(", "))}"></div>
        <div class="field full"><label>Description</label><textarea name="description" rows="4">${esc(t.description || "")}</textarea></div>
        <div class="field"><label>“Skip Intro” from (seconds)${isShow ? " — every episode" : ""}</label><input name="sis" inputmode="decimal" value="${esc(si.start ?? "")}" placeholder="e.g. 30"></div>
        <div class="field"><label>…to (seconds)</label><input name="sie" inputmode="decimal" value="${esc(si.end ?? "")}" placeholder="e.g. 95"></div>
        <div class="field"><label>Poster</label><div class="drop" data-role="poster"><input type="file"><div>${t.poster ? `<img class="prev" src="${esc(t.poster)}">` : "<b>Drop image</b>"}</div></div></div>
        <div class="field"><label>Backdrop</label><div class="drop" data-role="backdrop"><input type="file"><div>${t.backdrop ? `<img class="prev" src="${esc(t.backdrop)}">` : "<b>Drop image</b>"}</div></div></div>
        <div class="field"><label>Logo — transparent PNG (optional)</label><div class="drop" data-role="logo"><input type="file"><div>${t.logo ? `<img class="prev" src="${esc(t.logo)}">` : "<b>Drop PNG</b>"}</div></div></div>
        <div class="field ed-check"><label class="check"><input type="checkbox" name="featured" ${t.featured ? "checked" : ""}> Feature on the home banner</label>
          ${TMDB ? `<button type="button" class="small-btn" data-tmdbtitle>Fetch details from TMDB</button>` : ""}${TMDB ? `<button type="button" class="small-btn" data-fixmatch>Wrong title? Fix match</button>` : ""}</div>
      </div>
    </div>
    ${isShow ? `<div class="ed-pane" data-pane="episodes" hidden>
      <div class="ed-tools">
        ${TMDB ? `<button type="button" class="small-btn" data-tmdbeps>Fetch episode info from TMDB</button>` : ""}
        <label class="check ${canRename ? "" : "disabled"}" title="${canRename ? "Moves files to Season N/S01E02 - Title.ext (undo from Manage → Library)" : virtual ? "These episodes are loose files, so they're left where they are" : `Turn on “Tidy &amp; rename files here” for ${esc(srcName(t))} in Settings to rename files`}">
          <input type="checkbox" name="rename" ${canRename ? "" : "disabled"}> Rename files to match</label>
        <span class="ed-hint">${canRename ? "" : virtual ? "Loose files — names stay as they are." : `Files in ${esc(srcName(t))} are never renamed.`}</span>
      </div>
      <div class="ed-eps"></div>
    </div>` : ""}
    <div class="ed-foot"><span class="ed-msg"></span><button type="button" class="btn btn-grey" data-x>Cancel</button><button type="submit" class="btn btn-accent">Save</button></div>
  </form></div>`);
  const form = wrap.querySelector("form");
  let libDirty = false;   // something was saved straight away (remove/restore, a picture) -> refresh on close
  const snap = () => JSON.stringify([...new FormData(form)].filter(([k, v]) => k !== "rename" && typeof v === "string"));
  const snap0 = snap();
  const unsaved = () => snap() !== snap0 || Object.keys(imgs).length > 0 || eps.some((x) => ["season", "episode", "title", "description"].some((k) => x[k] !== x.orig[k]));
  const close = (force) => {
    if (force !== true && force !== "saved" && unsaved()) {
      const msg = wrap.querySelector(".ed-msg");
      msg.innerHTML = `<span class="ed-unsaved">You have unsaved changes.</span> <button type="button" class="link-btn" data-discard>Discard</button> <button type="button" class="link-btn" data-keep>Keep editing</button>`;
      msg.querySelector("[data-discard]").onclick = () => close(true);
      msg.querySelector("[data-keep]").onclick = () => { msg.textContent = ""; };
      return;
    }
    removeEventListener("keydown", onKey, true); wrap.classList.remove("show"); setTimeout(() => wrap.remove(), 300);
    if (libDirty && force !== "saved") refreshAfter(t.id);
  };
  const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(); } };
  addEventListener("keydown", onKey, true);
  wrap.addEventListener("click", (e) => { if (e.target === wrap || e.target.closest("[data-x]")) close(); });
  const tab = (name) => {
    $$("[data-tab]", wrap).forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
    $$("[data-pane]", wrap).forEach((p) => (p.hidden = p.dataset.pane !== name));
  };
  $$("[data-tab]", wrap).forEach((b) => (b.onclick = () => tab(b.dataset.tab)));
  tab(isShow && startTab === "episodes" ? "episodes" : "details");
  const imgs = {};
  $$(".drop", wrap).forEach((z) => dropZone(z, {
    accept: IMAGE_ACCEPT, onFiles: ([file]) => { imgs[z.dataset.role] = file; z.querySelector("div").innerHTML = `<img class="prev" src="${URL.createObjectURL(file)}">`; },
  }));
  const refreshAfter = async (id, again) => {
    await loadLibrary();
    const fresh = BYID.get(id) || t;
    await redrawInPlace();
    if (modalTitle && (modalTitle.id === t.id || modalTitle.id === id)) openModal(fresh, true);
    if (again) titleEditor(fresh, again);
  };
  wrap.querySelector("[data-fixmatch]")?.addEventListener("click", () => { close(true); openFixMatch(t); });
  wrap.querySelector("[data-tmdbtitle]")?.addEventListener("click", async (e) => {
    e.target.disabled = true; e.target.textContent = "Fetching…";
    try { const r = await api("/api/tmdb", { id: t.id }); close("saved"); await refreshAfter(r.id || t.id, "details"); toast("Updated from TMDB"); }
    catch (err) {
      if (/^Unknown title/.test(err.message)) {   // the files moved since the page loaded (e.g. a tidy of fresh files)
        close(); await refreshAfter(t.id); toast("Library was still updating. It's refreshed now; try again.");
        return;
      }
      toast(err.message); e.target.disabled = false; e.target.textContent = "Fetch details from TMDB";
    }
  });

  // ---- episodes
  const box = wrap.querySelector(".ed-eps");
  const renderEps = () => {
    if (!box) return;
    const vis = eps.filter((e) => !e.hidden).sort((a, b) => a.season - b.season || a.episode - b.episode);
    const gone = eps.filter((e) => e.hidden);
    const seasons = [...new Set(vis.map((e) => e.season))];
    const dupes = new Set();
    const seen = new Map();
    vis.forEach((e) => { const k = `${e.season}x${e.episode}`; if (seen.has(k)) { dupes.add(k); } seen.set(k, 1); });
    box.innerHTML = (vis.length ? "" : `<p class="ed-empty">No episodes left — restore one below.</p>`) + seasons.map((s) => `
      <div class="ed-season"><div class="ed-season-head">Season ${s} <span>${vis.filter((e) => e.season === s).length} episode${vis.filter((e) => e.season === s).length === 1 ? "" : "s"}</span></div>
      ${vis.filter((e) => e.season === s).map((e) => {
        const i = eps.indexOf(e);
        const p = absPath(e.videoPath);
        return `<div class="ed-ep${dupes.has(`${e.season}x${e.episode}`) ? " dupe" : ""}" data-i="${i}">
          <label class="ed-thumb" title="Replace picture">${e.thumb ? `<img src="${esc(e.thumb)}" alt="">` : `<div class="ed-nothumb"></div>`}<span>${I.upload || "↑"} Replace</span><input type="file" accept="${IMAGE_ACCEPT}" data-f="thumb"></label>
          <div class="ed-nums"><label>S<input data-f="season" inputmode="numeric" value="${e.season}"></label><label>E<input data-f="episode" inputmode="numeric" value="${e.episode}"></label></div>
          <div class="ed-text"><input data-f="title" value="${esc(e.title)}" placeholder="Episode title">
            <textarea data-f="description" rows="2" placeholder="Description">${esc(e.description)}</textarea>
            <div class="ed-file"${p ? ` title="${esc(p)}"` : ""}>${folderOf(t)?.remote ? FICON.cloud : FICON.folder}<span>${esc(srcName(t))}</span><span class="ep-fn">${esc(e.file)}</span>${p ? `<button type="button" class="link-btn" data-copy="${esc(p)}">Copy path</button>` : ""}${revealBtn(e.videoPath)}</div></div>
          <button type="button" class="small-btn ghost ed-rm" data-rm title="Hide this episode in ${BRAND}. The file isn't deleted.">Remove from ${BRAND}</button>
        </div>`; }).join("")}</div>`).join("")
      + (gone.length ? `<div class="ed-gone"><div class="ed-season-head">Removed from ${BRAND} <span>files are still on disk</span></div>${gone.map((e) => `<div class="ed-gone-row" data-i="${eps.indexOf(e)}"><span>S${e.season}:E${e.episode} · ${esc(e.title || e.file)}</span><span class="ep-fn">${esc(e.file)}</span><button type="button" class="small-btn" data-restore>Restore</button></div>`).join("")}</div>` : "");
  };
  renderEps();
  box?.addEventListener("input", (e) => {
    const el = e.target.closest("[data-f]"); if (!el || el.type === "file") return;
    const ep = eps[+el.closest("[data-i]").dataset.i];
    ep[el.dataset.f] = el.dataset.f === "season" || el.dataset.f === "episode" ? Math.max(0, parseInt(el.value, 10) || 0) : el.value;
  });
  box?.addEventListener("change", async (e) => {
    const el = e.target.closest("[data-f]"); if (!el) return;
    const ep = eps[+el.closest("[data-i]").dataset.i];
    if (el.dataset.f === "season" || el.dataset.f === "episode") { if (!ep[el.dataset.f]) ep[el.dataset.f] = 1; renderEps(); return; }
    if (el.dataset.f === "thumb" && el.files[0]) {
      const lbl = el.closest(".ed-thumb"); lbl.classList.add("busy");
      try { const r = await uploadFile(el.files[0], { role: "epthumb", id: t.id, video: ep.videoPath }); ep.thumb = r.url + (r.url.includes("?") ? "&" : "?") + "v=" + Date.now(); ep.thumbChanged = true; libDirty = true; renderEps(); toast("Picture updated"); }
      catch (err) { toast(err.message); lbl.classList.remove("busy"); }
    }
  });
  // remove / restore is saved straight away (the file itself is never touched)
  const setHidden = async (ep, hidden, btn) => {
    if (btn) { btn.disabled = true; btn.textContent = hidden ? "Removing…" : "Restoring…"; }
    try {
      await api("/api/episodes", { id: t.id, rename: false, episodes: [{ videoPath: ep.videoPath, season: ep.orig.season, episode: ep.orig.episode, title: ep.orig.title, description: ep.orig.description, hidden }] });
      ep.hidden = ep.orig.hidden = hidden; libDirty = true;
      renderEps();
      const n = eps.filter((x) => !x.hidden).length, tb = wrap.querySelector('[data-tab="episodes"] b'); if (tb) tb.textContent = n;
      toast(hidden ? `Removed from ${BRAND} — the file is still on disk` : "Episode restored");
    } catch (err) { toast(err.message); if (btn) { btn.disabled = false; btn.textContent = hidden ? `Remove from ${BRAND}` : "Restore"; } }
  };
  box?.addEventListener("click", (e) => {
    const row = e.target.closest("[data-i]"); if (!row) return;
    const ep = eps[+row.dataset.i];
    const rm = e.target.closest("[data-rm]"), rs = e.target.closest("[data-restore]");
    if (rm) setHidden(ep, true, rm);
    if (rs) setHidden(ep, false, rs);
  });
  wrap.querySelector("[data-tmdbeps]")?.addEventListener("click", async (e) => {
    e.target.disabled = true; e.target.textContent = "Fetching…";
    try { const r = await api("/api/episodes/tmdb", { id: t.id }); close("saved"); await refreshAfter(t.id, "episodes"); toast(`Episode info updated (${r.updated})`); }
    catch (err) { toast(err.message); e.target.disabled = false; e.target.textContent = "Fetch episode info from TMDB"; }
  });

  // ---- save
  form.onsubmit = async (e) => {
    e.preventDefault();
    const msg = wrap.querySelector(".ed-msg");
    const vis = eps.filter((x) => !x.hidden);
    const keys = vis.map((x) => `${x.season}x${x.episode}`);
    const dup = keys.find((k, i) => keys.indexOf(k) !== i);
    if (dup) { tab("episodes"); const [s, n] = dup.split("x"); msg.textContent = `Two episodes are both S${s}:E${n} — give one a different number.`; return; }
    const btn = form.querySelector('[type="submit"]'); btn.disabled = true; btn.textContent = "Saving…"; msg.textContent = "";
    const fields = {
      title: form.title.value.trim(), year: +form.year.value || null, genres: list(form.genres.value), maturity: form.maturity.value.trim(),
      cast: list(form.cast.value), description: form.description.value.trim(), featured: form.featured.checked || null,
      skipIntro: form.sie.value ? { start: +form.sis.value || 0, end: +form.sie.value } : null,
    };
    if (form.runtime) fields.runtime = +form.runtime.value || null;
    try {
      let id = t.id;
      for (const role of ["poster", "backdrop", "logo"]) if (imgs[role]) await uploadFile(imgs[role], { id, role });
      if (Object.keys(imgs).length) {
        await loadLibrary();
        // a loose film file may have been moved into its own folder by the picture upload
        if (!BYID.has(id) && t.type === "movie") { const moved = LIB.find((x) => x.type === "movie" && x.videoPath?.endsWith(t.videoPath.split("/").pop()) && x.id.startsWith(t.id.replace(/\.[^.\/]+$/, ""))); if (moved) id = moved.id; }
      }
      await api("/api/titles/update", { id, fields });
      let renamed = 0;
      if (isShow) {
        const rename = !!form.rename?.checked;
        const changed = eps.filter((x) => rename && !x.hidden || ["season", "episode", "title", "description"].some((k) => x[k] !== x.orig[k]));
        if (changed.length) {
          const r = await api("/api/episodes", { id, rename, episodes: changed.map((x) => ({ videoPath: x.videoPath, season: x.season, episode: x.episode, title: x.title, description: x.description, hidden: x.hidden })) });
          renamed = r.renamed || 0;
        }
      }
      close("saved");
      await refreshAfter(id);
      toast(renamed ? `Saved · ${renamed} file${renamed === 1 ? "" : "s"} renamed` : "Saved");
    } catch (err) { msg.textContent = err.message; btn.disabled = false; btn.textContent = "Save"; }
  };
  document.body.append(wrap);
  requestAnimationFrame(() => wrap.classList.add("show"));
  return wrap;
}
function editPanel(t, body) {
  const si = t.skipIntro || {};
  const p = h(`<form class="edit-panel form" autocomplete="off">
    <div class="field"><label>Title</label><input name="title" value="${esc(t.title)}"></div>
    <div class="field"><label>Year</label><input name="year" value="${esc(t.year || "")}"></div>
    <div class="field"><label>Genres</label><input name="genres" value="${esc(t.genres.join(", "))}"></div>
    <div class="field"><label>Maturity rating</label><input name="maturity" value="${esc(t.maturity)}"></div>
    ${t.type === "movie" ? `<div class="field"><label>Runtime (minutes)</label><input name="runtime" value="${esc(t.runtime || "")}"></div>` : ""}
    <div class="field"><label>Cast</label><input name="cast" value="${esc((t.cast || []).map((c) => c?.name || c).join(", "))}"></div>
    <div class="field full"><label>Description</label><textarea name="description">${esc(t.description)}</textarea></div>
    <div class="field"><label>“Skip Intro” starts at (seconds)</label><input name="sis" value="${esc(si.start ?? "")}" placeholder="e.g. 30"></div>
    <div class="field"><label>…and ends at (seconds)</label><input name="sie" value="${esc(si.end ?? "")}" placeholder="e.g. 95"></div>
    <div class="field"><label>Replace poster</label><div class="drop" data-role="poster" style="min-height:90px"><input type="file"><div>${t.poster ? `<img class="prev" src="${esc(t.poster)}">` : "<b>Drop image</b>"}</div></div></div>
    <div class="field"><label>Replace backdrop</label><div class="drop" data-role="backdrop" style="min-height:90px"><input type="file"><div>${t.backdrop ? `<img class="prev" src="${esc(t.backdrop)}">` : "<b>Drop image</b>"}</div></div></div>
    <div class="field"><label>Logo image — transparent PNG (optional)</label><div class="drop" data-role="logo" style="min-height:90px"><input type="file"><div>${t.logo ? `<img class="prev" src="${esc(t.logo)}">` : "<b>Drop PNG</b>"}</div></div></div>
    <div class="field" style="align-self:center"><label class="check"><input type="checkbox" name="featured" ${t.featured ? "checked" : ""}> Feature on the home banner</label></div>
    <div class="full" style="display:flex;gap:10px"><button class="btn btn-accent" type="submit">Save</button><button class="btn btn-grey" type="button" data-cancel>Cancel</button></div>
  </form>`);
  const imgs = {};
  p.querySelectorAll(".drop").forEach((z) => dropZone(z, {
    accept: IMAGE_ACCEPT, onFiles: ([f]) => { imgs[z.dataset.role] = f; z.querySelector("div").innerHTML = `<img class="prev" src="${URL.createObjectURL(f)}">`; },
  }));
  p.querySelector("[data-cancel]").onclick = () => p.remove();
  p.onsubmit = async (e) => {
    e.preventDefault();
    const f = p;
    const fields = {
      title: f.title.value.trim(), year: +f.year.value || null, genres: list(f.genres.value), maturity: f.maturity.value.trim(),
      cast: list(f.cast.value), description: f.description.value.trim(), featured: f.featured.checked || null,
      skipIntro: f.sie.value ? { start: +f.sis.value || 0, end: +f.sie.value } : null,
    };
    if (f.runtime) fields.runtime = +f.runtime.value || null;
    try {
      let id = t.id;
      for (const role of ["poster", "backdrop", "logo"]) if (imgs[role]) await uploadFile(imgs[role], { id, role });
      await loadLibrary();
      // a loose file may have been moved into its own folder by the image upload
      if (!BYID.has(id)) { const moved = LIB.find((x) => x.type === "movie" && x.videoPath.endsWith(t.videoPath.split("/").pop()) && x.id.startsWith(t.id.replace(/\.[^.\/]+$/, ""))); if (moved) id = moved.id; }
      await api("/api/titles/update", { id, fields });
      await loadLibrary();
      toast("Saved");
      manageLibrary(body);
    } catch (err) { toast(err.message); }
  };
  return p;
}

function manageSettings(body) {
  body.innerHTML = `
    <section class="set-card"><h3>Catalogue · TMDB</h3>
      <p class="set-sub">A free themoviedb.org key shows every film and show, with posters, trailers and cast.</p>
      <form id="cfg" class="set-row" autocomplete="off">
        <div class="field"><input name="key" placeholder="${TMDB ? "Saved · paste a new key to change" : "TMDB API key or read-access token"}"></div>
        <button class="btn btn-accent" type="submit">Save</button>
      </form></section>
    <section class="set-card"><h3>Artwork · fanart.tv <span class="set-opt">optional</span></h3>
      <p class="set-sub">Adds designed thumbnails. Needs a project key; a personal key is optional. <a href="https://fanart.tv/get-an-api-key/" target="_blank" rel="noopener">Get keys</a></p>
      <form id="fanartCfg" class="fa-form" autocomplete="off">
        <div class="field"><label>Project key <span class="fa-k" data-k="apiKey"></span></label><input name="apiKey" placeholder="Project API key"></div>
        <div class="field"><label>Personal key <span class="fa-k" data-k="clientKey"></span></label><input name="clientKey" placeholder="Personal API key"></div>
        <div class="fa-btns"><button class="btn btn-accent" type="submit">Test &amp; save</button><button class="small-btn ghost" type="button" data-a="fa-clear">Remove keys</button><span class="fa-chip"></span></div>
      </form>
      <p class="fa-msg set-sub"></p></section>
    <section class="set-card"><h3>Matching &amp; renaming</h3>
      <p class="set-sub">New files are identified on TMDB and renamed neatly. Every rename can be undone.</p>
      <form id="tidyCfg" class="form" autocomplete="off">
        <label class="check full"><input type="checkbox" name="auto" checked> Rename files automatically</label>
        <div class="field"><label>Rename on its own when</label><select name="level">
          <option value="high">Very sure (recommended)</option><option value="medium">Fairly sure</option><option value="low">Somewhat sure</option></select></div>
        <div class="field" style="align-self:end"><button class="btn btn-accent" type="submit">Save</button></div>
      </form></section>
    <section class="set-card"><h3>Playback engine</h3>
      <p class="set-sub ff-status">Checking…</p></section>
    <section class="set-card"><h3>Subtitles <span class="set-opt">optional</span></h3>
      <p class="set-sub">Free keys from opensubtitles.com (API consumers) and/or subdl.com add “Find subtitles online”.</p>
      <form id="subsCfg" class="form subs-form" autocomplete="off">
        <div class="field"><label>OpenSubtitles key ${SUBCFG.os ? "<span class='chip-ok'>● saved</span>" : ""}</label><input name="os_api_key" placeholder="${SUBCFG.os ? "Saved · paste a new one to change" : "API key"}"></div>
        <div class="field"><label>SubDL key ${SUBCFG.subdl ? "<span class='chip-ok'>● saved</span>" : ""}</label><input name="subdl_api_key" placeholder="${SUBCFG.subdl ? "Saved · paste a new one to change" : "API key"}"></div>
        <div class="field"><label>OpenSubtitles username ${SUBCFG.osUser ? "<span class='chip-ok'>● connected</span>" : ""}</label><input name="os_username" autocomplete="off" placeholder="Optional · 20 downloads a day, not 5"></div>
        <div class="field"><label>OpenSubtitles password</label><input name="os_password" type="password" autocomplete="new-password" placeholder="Optional"></div>
        <div class="field full"><label>Languages (first is used for auto-download)</label><div class="sub-langs"></div></div>
        <label class="check full"><input type="checkbox" name="sub_auto" ${SUBCFG.auto ? "checked" : ""}> Auto-download when a video has none</label>
        <label class="check full"><input type="checkbox" name="sub_single" ${SUBCFG.single !== false ? "checked" : ""}> Keep one downloaded subtitle per video</label>
        <div class="full"><button class="btn btn-accent" type="submit">Save</button> <span class="subs-msg"></span></div>
      </form></section>
`;
  const fa = body.querySelector("#fanartCfg"), faChip = body.querySelector(".fa-chip"), faMsg = body.querySelector(".fa-msg");
  window.NimbusProwlarr?.mountSettings(fa.closest(".set-card"), MANAGE_PARAMS.get("section") === "prowlarr");
  window.NimbusRemote?.mountSettings(body.querySelector(".set-card:last-of-type"));
  window.NimbusSecurity?.mountSettings(body);   // two-factor, sessions, recent sign-ins (security.js)
  window.NimbusParental?.mountSettings(body.querySelector(".set-card:last-of-type"));
  window.NimbusLinked?.mountSettings(body);     // linked devices: pooled libraries (linked.js)
  window.NimbusDiag?.mountSettings(body);       // Settings → Diagnostics, last card (diag.js)
  window.NimbusCore?.mountSettings(body);       // Settings → Advanced → Server core: Python / Rust (core.js)
  const faState = (j) => {
    faChip.innerHTML = j.fanart ? `<span class="chip-ok">● fanart.tv on</span>` : `<span class="chip-na">off</span>`;
    fa.querySelectorAll(".fa-k").forEach((s) => { s.innerHTML = j[s.dataset.k] ? `<span class="chip-ok">saved</span>` : ""; });
    fa.apiKey.placeholder = j.apiKey ? "Saved · paste a new one to change" : "Project API key";
    fa.clientKey.placeholder = j.clientKey ? "Saved · paste a new one to change" : "Personal API key";
  };
  const faLoad = () => fetch("/api/fanart/config", { cache: "no-store" }).then((r) => r.json()).then(faState)
    .catch(() => fetch("/api/status", { cache: "no-store" }).then((r) => r.json()).then((j) => faState({ fanart: !!j.fanart })).catch(() => faState({})));
  faLoad();
  const faSend = async (payload) => {
    const btn = fa.querySelector("button[type=submit]"); btn.disabled = true; faMsg.textContent = "Testing with fanart.tv…";
    try {
      const r = await fetch("/api/fanart/config", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      if ((r.headers.get("content-type") || "").includes("text/html")) { showRestartBanner(); throw new Error(RESTART_MSG); }
      const j = await r.json().catch(() => ({}));
      if (j.error) {
        let msg = esc(j.error);
        if (j.needsProjectKey) msg = `That's a personal key — fanart.tv also needs a <b>project API key</b> next to it. Request one at <a href="${esc(j.projectKeyUrl || "https://fanart.tv/get-an-api-key/")}" target="_blank" rel="noopener">fanart.tv/get-an-api-key</a>.`;
        else if (j.maybePersonal) msg = `fanart.tv refused that as a project key. It's either mistyped or a personal key — try it in the “Personal key” box.`;
        faMsg.innerHTML = `<span class="err-text">${msg}</span>`;
      } else {
        fa.apiKey.value = ""; fa.clientKey.value = "";
        faMsg.innerHTML = j.fanart === false ? "fanart.tv is off." : `Saved${j.test?.swapped ? " (a key was in the wrong box — moved it)" : ""} — thumbnails update as you browse.${j.warning ? ` <span class="err-text">${esc(j.warning)}</span>` : ""}`;
        ART.clear(); ART_TRIES.clear(); BAD_IMG.clear();
      }
      faLoad();
    } catch (err) { faMsg.innerHTML = `<span class="err-text">${esc(err.message)}</span>`; }
    btn.disabled = false;
  };
  fa.onsubmit = (e) => {
    e.preventDefault();
    const p = {};
    if (fa.apiKey.value.trim()) p.apiKey = fa.apiKey.value.trim();
    if (fa.clientKey.value.trim()) p.clientKey = fa.clientKey.value.trim();
    if (!Object.keys(p).length) { faMsg.textContent = "Paste a key first."; return; }
    faSend(p);
  };
  fa.querySelector('[data-a="fa-clear"]').onclick = () => faSend({ apiKey: "", clientKey: "" });
  const langs = [...(SUBCFG.langs || ["en"])];
  const drawLangs = () => {
    const box = body.querySelector(".sub-langs");
    box.innerHTML = SUB_LANG_CHOICES.map(([c, n]) => {
      const i = langs.indexOf(c);
      return `<button type="button" class="${i >= 0 ? "on" : ""}" data-l="${c}">${i >= 0 ? `<b>${i + 1}</b>` : ""}${n}</button>`;
    }).join("");
  };
  drawLangs();
  body.querySelector(".sub-langs").onclick = (e) => {
    const b = e.target.closest("[data-l]"); if (!b) return;
    const c = b.dataset.l, i = langs.indexOf(c);
    if (i >= 0) { if (langs.length > 1) langs.splice(i, 1); } else langs.push(c);
    drawLangs();
  };
  $("#subsCfg").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target, msg = body.querySelector(".subs-msg"), btn = f.querySelector("button[type=submit]");
    btn.disabled = true; msg.textContent = "Checking…"; msg.className = "subs-msg";
    try {
      const r = await api("/api/subs/config", { os_api_key: f.os_api_key.value, subdl_api_key: f.subdl_api_key.value,
        os_username: f.os_username.value, os_password: f.os_password.value, sub_langs: langs.join(","), sub_auto: f.sub_auto.checked, sub_single: f.sub_single.checked });
      SUBCFG = r.config;
      toast("Subtitle settings saved ✓");
      manageSettings(body);
      setTimeout(() => body.querySelector("#subsCfg")?.scrollIntoView({ block: "center" }), 50);
    } catch (err) { msg.textContent = "⚠️ " + err.message; msg.className = "subs-msg err"; btn.disabled = false; }
  };
  fetch("/api/tidy/status").then((r) => r.json()).then((st) => {
    const f = $("#tidyCfg"); if (!f) return;
    f.auto.checked = st.settings.auto_rename; f.level.value = st.settings.level;
  }).catch(() => {});
  $("#tidyCfg").onsubmit = async (e) => {
    e.preventDefault();
    try { await api("/api/tidy/config", { auto_rename: e.target.auto.checked, match_threshold: e.target.level.value }); toast("Saved ✓"); }
    catch (err) { toast(err.message); }
  };
  fetch("/api/media-info").then((r) => r.json()).then((m) => {
    const el = body.querySelector(".ff-status"); if (!el) return;
    el.innerHTML = m.ffmpeg ? `<span class="chip-ok">● ffmpeg ready</span> Every format plays${m.hw ? " · hardware accelerated" : ""}.`
      : `<span class="chip-na">ffmpeg missing</span> Only MP4/WebM play — run <code>brew install ffmpeg</code> and restart.`;
  }).catch(() => {});
  $("#cfg").onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api("/api/config", { tmdb_api_key: e.target.key.value });
      for (const k in CAT_ROWS) delete CAT_ROWS[k];
      DETAILS.clear(); NO_KEY = false; CAT_ERROR = "";
      await loadLibrary();
      if (TMDB) { toast("Connected to TMDB 🎬 — loading the catalogue"); location.hash = "#/"; }
      else { toast("TMDB key removed"); manageSettings(body); }
    }
    catch (err) { toast(err.message); }
  };
}

/* =====================================================================
   PROFILES – "Who's watching?"
   ===================================================================== */
const AV_COLORS = [
  ["#ff5f6d", "#ffc371"], ["#36d1dc", "#5b86e5"], ["#a18cd1", "#fbc2eb"], ["#43e97b", "#38f9d7"],
  ["#f7971e", "#ffd200"], ["#ee0979", "#ff6a00"], ["#4facfe", "#00f2fe"], ["#b721ff", "#21d4fd"],
];
const AV_FACES = [
  // eyes + mouth drawn in white on the gradient tile
  '<circle cx="35" cy="42" r="6"/><circle cx="65" cy="42" r="6"/><path d="M30 62q20 18 40 0" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round"/>',
  '<circle cx="35" cy="44" r="7"/><circle cx="65" cy="44" r="7"/><ellipse cx="50" cy="66" rx="9" ry="7"/>',
  '<path d="M27 44q8-10 16 0M57 44q8-10 16 0" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round"/><path d="M32 62q18 14 36 0z"/>',
  '<circle cx="35" cy="42" r="6"/><path d="M58 42h14" stroke="#fff" stroke-width="6" stroke-linecap="round"/><path d="M34 64q16 10 32-2" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round"/>',
  '<rect x="24" y="36" width="22" height="14" rx="7"/><rect x="54" y="36" width="22" height="14" rx="7"/><path d="M46 43h8" stroke="#fff" stroke-width="4"/><path d="M36 66h28" stroke="#fff" stroke-width="6" stroke-linecap="round"/>',
  '<circle cx="35" cy="44" r="6"/><circle cx="65" cy="44" r="6"/><circle cx="24" cy="58" r="5" opacity=".45"/><circle cx="76" cy="58" r="5" opacity=".45"/><path d="M40 62q10 8 20 0" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round"/>',
];
function avatarSVG(p) {
  const custom = p && (p.avatar || p._upload) && window.NimbusAvatars ? NimbusAvatars.html(p) : "";   // library avatar or uploaded photo (avatars.js)
  if (custom) return custom;
  const [a, b] = AV_COLORS[(p.color || 0) % AV_COLORS.length];
  const id = "g" + Math.random().toString(36).slice(2, 8);
  // the gradient is both the SVG's own CSS background and an over-sized rect, so it always fills its rounded tile edge to edge
  return `<svg class="av-svg" viewBox="0 0 100 100" preserveAspectRatio="xMidYMid slice" style="background:linear-gradient(135deg,${a},${b})" aria-hidden="true"><defs><linearGradient id="${id}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${a}"/><stop offset="1" stop-color="${b}"/></linearGradient></defs>
    <rect x="-2" y="-2" width="104" height="104" fill="url(#${id})" stroke="none"/><g fill="#fff" stroke="none">${AV_FACES[(p.face || 0) % AV_FACES.length]}</g></svg>`;
}
async function loadProfiles() {
  const pre = EARLY.profiles ? await EARLY.profiles : null;
  EARLY.profiles = null;
  if (pre && Array.isArray(pre.profiles)) { PROFILES = pre.profiles; return; }
  try { PROFILES = (await (await fetch("/api/profiles", { cache: "no-store" })).json()).profiles || []; } catch { PROFILES = []; }
}
let BOOT_STATE = null;
async function selectProfile(p, quiet) {
  if (window.NimbusParental && !(await NimbusParental.enter(p))) return;   // a PIN-locked profile wasn't left
  if (!quiet) SFX.select();
  flushState();
  PROFILE = p;
  DATA_GEN++; PAGEKEEP.clear();
  store.set("profile", p.id);
  try {
    const pre = BOOT_STATE && BOOT_STATE.id === p.id ? BOOT_STATE.req : null;   // boot fetched it during the intro
    BOOT_STATE = null;
    const early = pre ? await pre.catch(() => null) : null;   // an early answer that was refused (sign-in) is asked again
    STATE = early && typeof early === "object" && !early.error ? early : await fetch("/api/state?p=" + encodeURIComponent(p.id), { cache: "no-store" }).then((r) => r.json());
  }
  catch { STATE = { progress: {}, mylist: [], likes: {}, plays: {}, prefs: {} }; }
  STATE.prefs = STATE.prefs || {};
  if (window.NimbusTheme) {   // per-profile colour scheme (theme.js)
    NimbusTheme.persist = (th) => { STATE.prefs = { ...(STATE.prefs || {}), theme: th }; queueState({ prefs: { theme: th } }); };
    NimbusTheme.load(STATE.prefs.theme);
  }
  for (const k of ["progress", "likes", "plays"]) STATE[k] = STATE[k] || {};
  STATE.mylist = STATE.mylist || [];
  STATE.lists = Array.isArray(STATE.lists) ? STATE.lists : [];
  try { sweepFinished(); shareVersionProgress(); } catch (e) { console.warn("sweep", e); }
  $(".avatar").innerHTML = avatarSVG(p);
  window.NimbusAccount?.paint(p);   // "kids" bubble by the logo (account.js)
  $("#gate")?.classList.add("leaving");
  setTimeout(() => $("#gate")?.remove(), 450);
  document.body.classList.remove("gated");
  if (!quiet) toast(`Hi ${p.name}! 👋`);
  await route(true);
}
function showProfileGate(manage = false) {
  hidePreview(true); stopPreviews(); closeModal(true);
  if ($("#player").classList.contains("open")) teardownPlayer();
  $("#gate")?.remove();
  document.body.classList.add("gated");
  const g = h(`<div id="gate" class="gate"><div class="gate-inner">
    <div class="logo gate-logo">${wordmarkImg()}</div>
    <h1>${manage ? "Manage Profiles" : PROFILES.length ? "Who's watching?" : "Make your first profile"}</h1>
    <div class="profiles"></div>
    ${PROFILES.length ? `<button class="pill-btn ${manage ? "on" : ""}" data-a="manage">${manage ? "Done" : "Manage Profiles"}</button>` : ""}
  </div></div>`);
  const box = g.querySelector(".profiles");
  box.classList.toggle("many", PROFILES.length > 4);   // up to 10 (+ Add): tidy centred rows
  PROFILES.forEach((p, i) => {
    const el = h(`<button class="profile" style="animation-delay:${Math.min(i, 8) * 60}ms"><div class="av">${avatarSVG(p)}${manage ? `<div class="edit-ov"><svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16z"/></svg></div>` : ""}</div><span>${esc(p.name)}</span></button>`);
    el.onclick = () => (manage ? profileEditor(p) : selectProfile(p));
    box.append(el);
  });
  if (PROFILES.length < 10) {
    const add = h(`<button class="profile add" style="animation-delay:${PROFILES.length * 70}ms"><div class="av"><svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg></div><span>Add Profile</span></button>`);
    add.onclick = () => profileEditor(null);
    box.append(add);
  }
  g.querySelector('[data-a="manage"]')?.addEventListener("click", () => showProfileGate(!manage));
  document.body.append(g);
}
function profileEditor(p) {
  const draft = p ? { ...p } : { name: "", color: Math.floor(Math.random() * 8), face: Math.floor(Math.random() * 6), kids: false };
  $("#gate")?.remove();
  const g = h(`<div id="gate" class="gate"><div class="gate-inner editor">
    <h1>${p ? "Edit Profile" : "Add Profile"}</h1>
    <p class="gate-sub">${p ? "" : "Everyone gets their own Continue Watching, My List and likes."}</p>
    <div class="ed-row"><div class="av big"></div>
      <div class="ed-fields">
        <input class="ed-name" maxlength="20" placeholder="Name" value="${esc(draft.name)}">
        ${window.NimbusAvatars ? `<div class="ed-avatar-btns"><button type="button" class="pill-btn" data-a="avatar">Choose avatar</button></div>` : ""}
        <div class="ed-label">Colour</div><div class="swatches"></div>
        <div class="ed-label">Face</div><div class="faces"></div>
        <div class="ed-avatar-mount" data-avatar-mount></div>
      </div></div>
    <div class="ed-btns">
      <button class="pill-btn solid" data-a="save">Save</button>
      <button class="pill-btn" data-a="cancel">Cancel</button>
      ${p && CAN_MANAGE ? `<button class="pill-btn danger" data-a="del">Delete Profile</button>` : ""}
    </div></div></div>`);
  const big = g.querySelector(".av.big");
  const draw = () => {
    big.innerHTML = avatarSVG(draft);
    big.classList.remove("pop"); void big.offsetWidth; big.classList.add("pop");
    g.querySelector(".swatches").innerHTML = AV_COLORS.map((c, i) => `<button class="sw ${i === draft.color ? "on" : ""}" data-c="${i}" style="background:linear-gradient(135deg,${c[0]},${c[1]})"></button>`).join("");
    g.querySelector(".faces").innerHTML = AV_FACES.map((_, i) => `<button class="fc ${i === draft.face ? "on" : ""}" data-f="${i}">${avatarSVG({ color: draft.color, face: i })}</button>`).join("");
  };
  draw();
  document.dispatchEvent(new CustomEvent("nimbus:profile-editor", { detail: { root: g, draft, profile: p, redraw: draw } }));   // avatar library / photo upload mount here
  g.onclick = async (e) => {
    const c = e.target.closest("[data-c]"), f = e.target.closest("[data-f]"), a = e.target.closest("[data-a]")?.dataset.a;
    if (c) { draft.color = +c.dataset.c; draft.avatar = ""; delete draft._upload; draw(); }
    if (f) { draft.face = +f.dataset.f; draft.avatar = ""; delete draft._upload; draw(); }
    if (a === "avatar" || (!a && e.target.closest(".av.big") && window.NimbusAvatars)) {
      const sel = await NimbusAvatars.pick(draft);
      if (sel) { delete draft._upload; if (sel.upload) draft._upload = sel.upload; else Object.assign(draft, sel); draw(); }
      return;
    }
    if (a === "cancel") showProfileGate(!!PROFILES.length);
    if (a === "save") {
      draft.name = g.querySelector(".ed-name").value.trim();
      if (!draft.name) { g.querySelector(".ed-name").focus(); return toast("Give it a name first"); }
      const before = new Set(PROFILES.map((x) => x.id));
      try {
        const { _upload, ...fields } = draft;
        const r = await api("/api/profiles", { action: p ? "update" : "create", ...fields });
        PROFILES = r.profiles;
        if (_upload) {   // a cropped photo: sent once the profile exists
          const id = p ? p.id : (PROFILES.find((x) => !before.has(x.id)) || PROFILES[PROFILES.length - 1]).id;
          try { PROFILES = (await NimbusAvatars.upload(id, _upload)).profiles; } catch (err) { toast(err.message); }
        }
        if (!p && PROFILES.length === 1) return selectProfile(PROFILES[0]);
        if (PROFILE && p && PROFILE.id === p.id) { PROFILE = PROFILES.find((x) => x.id === p.id); $(".avatar").innerHTML = avatarSVG(PROFILE); }
        showProfileGate(!!p);
      } catch (err) { toast(err.message); }
    }
    if (a === "del") {
      const btn = e.target.closest("button");
      if (!btn.dataset.sure) { btn.dataset.sure = 1; btn.textContent = "Tap again to delete for good"; return; }
      let r;
      try { r = await api("/api/profiles", { action: "delete", id: p.id }); }
      catch (err) { btn.remove(); return toast(/forbidden|host|403|not allowed|only/i.test(err.message) ? "Only the host can delete profiles" : err.message); }
      PROFILES = r.profiles;
      if (PROFILE?.id === p.id) { PROFILE = null; store.set("profile", null); }
      showProfileGate(!!PROFILES.length);
    }
  };
  g.querySelector(".ed-name").onkeydown = (e) => { if (e.key === "Enter") g.querySelector('[data-a="save"]').click(); };
  document.body.append(g);
  window.NimbusParental?.mountEditor(g, p, draft);   // Kids switch, rating limit, PIN (parental.js)
  setTimeout(() => g.querySelector(".ed-name").focus(), 50);
}
// avatar menu in the nav
(() => {
  const av = $(".avatar");
  av.onclick = (e) => {
    e.stopPropagation();
    let m = $("#profileMenu");
    if (m) return m.remove();
    m = h(`<div id="profileMenu" class="profile-menu"></div>`);
    PROFILES.filter((p) => p.id !== PROFILE?.id).forEach((p) => {
      const b = h(`<button><span class="mini">${avatarSVG(p)}</span>${esc(p.name)}</button>`);
      b.onclick = () => { m.remove(); selectProfile(p); };
      m.append(b);
    });
    const items = [["Manage Profiles", () => showProfileGate(true)], ["Switch Profile", () => showProfileGate(false)]];
    if (window.NimbusTheme) items.push(["Appearance", () => NimbusTheme.openPanel()]);
    if (window.NimbusRecs) items.push(["Recommendations", () => NimbusRecs.openPanel()]);
    if (window.NimbusParty) items.push(["Watch party", () => NimbusParty.open()]);
    if (window.NimbusAccount?.enabled()) items.push(["Account", () => (location.hash = "#/account")]);
    if (CAN_MANAGE) items.push(["Library", () => (location.hash = "#/manage?tab=library")]);
    items.push(["Settings", () => (location.hash = "#/settings")]);
    if (m.children.length) m.append(h(`<hr>`));
    items.forEach(([label, fn]) => { const b = h(`<button>${label}</button>`); b.onclick = () => { m.remove(); fn(); }; m.append(b); });
    $(".nav-right").append(m);
  };
  document.addEventListener("click", () => $("#profileMenu")?.remove());
})();

/* ---------------------------------------------------------------- boot */
addEventListener("hashchange", () => PROFILE && route());
addEventListener("popstate", () => PROFILE && route());
/* The first calls go out together, before the sign-in check finishes, instead of one after another: the library, the
   profiles and (with a saved profile on Home) the home rows. A refused answer (sign-in needed) is simply asked again. */
(async function boot() {
  const introDone = intro();
  // Early copies only when this browser is probably let in (this computer, the app, or a saved sign-in): on a new
  // device they were refused (401) behind the sign-in screen; loadLibrary / loadProfiles fetch after the gate instead.
  let signedHere = false;
  try { signedHere = !!localStorage.getItem("nimbus.token"); } catch {}
  if (signedHere || /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname) || (window.NimbusApp && window.NimbusApp.native)) {
    EARLY.lib = earlyGet("/api/library");
    EARLY.profiles = earlyGet("/api/profiles");
    if (store.get("profile", null)) {
      EARLY.libKept = LIBKEEP.get().catch(() => null);
      const sp = store.get("profile", null);   // the saved profile's watch state, in flight with the library (not after it)
      BOOT_STATE = { id: sp, req: fetch("/api/state?p=" + encodeURIComponent(sp), { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)) };
      BOOT_STATE.req.catch(() => {});
    }
    if (store.get("profile", null) && /^#?\/?$/.test(location.hash || "")) EARLY.home = earlyGet("/api/catalog/rows?page=home");
  }
  if (window.NimbusAccount) { try { await window.NimbusAccount.gate(); } catch (e) { console.warn("account gate", e); } }   // first-run welcome / sign-in (account.js)
  try { await Promise.all([loadLibrary(), loadProfiles()]); } catch { toast("Can't reach the server"); }
  loadSubsConfig();
  const saved = store.get("profile", null);
  const p = PROFILES.find((x) => x.id === saved);
  // fetch the home rows while the intro plays instead of after it (they're the slowest call on a cold start)
  if (p && /^#?\/?$/.test(location.hash || "")) loadCatalog("home").catch(() => {});
  if (p) {   // same for the saved profile's state, the Shows / Movies rows and the hero list: all in flight during the intro
    const pg = { "#/shows": "shows", "#/movies": "movies" }[(location.hash || "").split("?")[0]];
    if (pg) loadCatalog(pg).catch(() => {});
    if (!BOOT_STATE || BOOT_STATE.id !== p.id) {
      BOOT_STATE = { id: p.id, req: fetch("/api/state?p=" + encodeURIComponent(p.id), { cache: "no-store" }).then((r) => r.json()) };
      BOOT_STATE.req.catch(() => {});
    }
    try { if (/^#?\/?$|^#\/(shows|movies)/.test(location.hash || "")) heroPopFetch(pg || "home"); } catch {}
  }
  // a saved profile's page is drawn underneath the last moments of the intro (data was fetched during it), so it's
  // already painted, pictures included, when the intro lifts
  if (p) { await INTRO_ZOOM; const drawn = selectProfile(p, true).catch((e) => console.warn(e)); await introDone; await drawn; }
  else { await introDone; showProfileGate(); }
  window.NimbusSplash?.lift();   // the real page is drawn now (boot.js held the splash until here, 3 s at most)
})();


/* ---------------------------------------------------------------- artwork picker (host only)
   GET /api/art/candidates?key=movie:603 -> every picture that could be the title's card; POST /api/art/pin pins one
   (it then wins everywhere, survives refreshes) or {reset:true} goes back to automatic. */
const apPx = (u) => (typeof px === "function" ? px(u) : u);
async function openArtPicker(t) {
  if (!CAN_MANAGE || !t.tmdbId) return;
  const key = `${t.type === "show" ? "tv" : "movie"}:${t.tmdbId}`, ak = artKey(t);
  document.querySelector(".ap-wrap")?.remove();
  const w = document.createElement("div");
  w.className = "ap-wrap";
  w.innerHTML = `<div class="ap-sheet" role="dialog" aria-label="Change artwork">
    <div class="ap-head"><div><h3>Change artwork</h3><p>${esc(t.title)} — pick the picture its cards use everywhere.</p></div>
      <button class="round-btn sm ap-close" title="Close">${I.x}</button></div>
    <div class="ap-tabs"></div><div class="ap-grid"><div class="ap-msg">Loading pictures…</div></div>
    <div class="ap-foot"><span class="ap-status"></span><button class="small-btn ap-reset" hidden>Reset to automatic</button></div></div>`;
  document.body.appendChild(w);
  requestAnimationFrame(() => w.classList.add("open"));
  const close = () => { w.classList.remove("open"); setTimeout(() => w.remove(), 220); removeEventListener("keydown", onKey, true); };
  const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(); } };
  addEventListener("keydown", onKey, true);
  w.addEventListener("click", (e) => { if (e.target === w || e.target.closest(".ap-close")) close(); });
  let data;
  try {
    const r = await fetch("/api/art/candidates?key=" + encodeURIComponent(key));
    data = await r.json();
    if (!r.ok || data.error) throw new Error(data.error || "failed");
  } catch {
    w.querySelector(".ap-grid").innerHTML = `<div class="ap-msg">Couldn't load pictures for this title${ONLINE ? "" : " — you're offline"}.</div>`;
    return;
  }
  const cur = data.current?.cardImage || artOf(t)?.cardImage || "";
  const groups = [["all", "All"], ["fanart", "fanart.tv"], ["tmdb-keyart", "Key art"], ["tmdb-backdrop", "Stills"]];
  const have = new Set(data.candidates.map((c) => c.source));
  let tab = "all";
  const reset = w.querySelector(".ap-reset");
  reset.hidden = !data.pinned;
  w.querySelector(".ap-status").textContent = data.pinned ? "Using a picture you picked" : "Chosen automatically";
  const tabs = w.querySelector(".ap-tabs");
  tabs.innerHTML = groups.filter(([g]) => g === "all" || have.has(g)).map(([g, l]) => `<button class="pill-btn${g === tab ? " on" : ""}" data-g="${g}">${l}</button>`).join("");
  const draw = () => {
    const list = data.candidates.filter((c) => tab === "all" || c.source === tab);
    const grid = w.querySelector(".ap-grid");
    grid.innerHTML = list.length ? list.map((c, i) => `<button class="ap-item${small(c.url) === small(cur) || c.url === cur ? " current" : ""}" data-i="${data.candidates.indexOf(c)}" title="${esc(c.label)}">
        <span class="ap-img"><img loading="lazy" decoding="async" alt="" src="${esc(apPx(c.url))}">${c.kind === "clean" && data.logo ? `<img class="ap-logo" alt="" src="${esc(apPx(data.logo))}">` : ""}</span>
        <span class="ap-cap"><span>${esc(c.label)}</span>${c.width ? `<span class="ap-dim">${c.width}×${c.height}</span>` : ""}</span></button>`).join("")
      : `<div class="ap-msg">No pictures here.</div>`;
  };
  draw();
  tabs.onclick = (e) => { const b = e.target.closest("[data-g]"); if (!b) return; tab = b.dataset.g; tabs.querySelectorAll(".pill-btn").forEach((x) => x.classList.toggle("on", x === b)); draw(); };
  const apply = (choice, pinned) => {
    const a = artOf(t) || {};
    Object.assign(a, choice, { cardTier: pinned ? 100 : a.cardTier, cardPinned: pinned });
    if (!ART.get(ak) || ART.get(ak) === NO_ART) ART.set(ak, a);
    CARD_KEYS.forEach((f) => { if (choice[f] !== undefined) t[f] = choice[f]; });
    t.cardPinned = pinned;
    artNotify(ak);
  };
  w.querySelector(".ap-grid").onclick = async (e) => {
    const b = e.target.closest(".ap-item"); if (!b) return;
    const c = data.candidates[+b.dataset.i];
    try {
      const r = await fetch("/api/art/pin", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key, url: c.url, urlHd: c.urlHd, kind: c.kind, logo: c.kind === "clean" ? data.logo : null }) });
      const j = await r.json();
      if (!r.ok || !j.ok) throw new Error(j.error || "failed");
      apply(j.choice, true);
      toast("Artwork updated");
      close();
    } catch (err) { toast(String(err.message || "") === "failed" ? "Couldn't change the artwork" : String(err.message)); }
  };
  reset.onclick = async () => {
    try {
      const r = await fetch("/api/art/pin", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key, reset: true }) });
      if (!r.ok) throw new Error();
      ART.delete(ak); t.cardPinned = false; ART_TRIES.delete(ak);
      CARD_KEYS.forEach((f) => { delete t[f]; });
      requestArt({ ...t, art: null, artCached: false });
      toast("Back to automatic artwork");
      close();
    } catch { toast("Couldn't reset the artwork"); }
  };
}

// Late-bound globals for scripts that load before or alongside this one (encode.js); no eval needed, so a strict CSP works.
window.__nimbusGlobals = {
  get BYID() { return BYID; }, get I() { return I; }, get esc() { return esc; },
  get mediaInfo() { return mediaInfo; }, get qualityBadges() { return qualityBadges; }, get toast() { return toast; },
};

// Broken person photos fall back to "?" (an inline onerror would be blocked by the CSP).
document.addEventListener("error", (e) => {
  const img = e.target;
  if (img && img.tagName === "IMG" && img.dataset && img.dataset.fallback) {
    img.replaceWith(Object.assign(document.createElement("i"), { textContent: img.dataset.fallback }));
  }
}, true);
