/* Episode list: every season and episode TMDB knows, with the ones not on the server clearly marked "Not downloaded",
   and a one-tap "Get" (episode) / "Get season" (missing episodes, season pack preferred):
     space check → Prowlarr search with your saved filters → 3 quick choices (or the best one, if you turned choices off)
     → "Download S02E05 (1080p WEB-DL, 1.4 GB) to <This server ▾>?" → torrent app (or another device) → "Downloading 42%".
   Searching and sending reuse /api/prowlarr/episode and /api/prowlarr/grab (same permissions + VPN guard);
   /api/epget/space and /api/epget/progress are Rust-core only. */
window.NimbusEpGet = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const gb = (b) => (b >= 1e9 ? (b / 1e9).toFixed(b >= 1e10 ? 0 : 1) + " GB" : Math.max(1, Math.round(b / 1e6)) + " MB");
  const code = (s, e) => `S${String(s).padStart(2, "0")}${e != null ? `E${String(e).padStart(2, "0")}` : ""}`;
  const profileId = () => { try { return (typeof PROFILE !== "undefined" && PROFILE && PROFILE.id) || "_"; } catch { return "_"; } };
  const say = (m) => (typeof toast === "function" ? toast(m) : null);
  const icon = (n, size = 16) => (window.NimbusIcons ? NimbusIcons.icon(n, { size }) : "");
  const today = () => new Date().toISOString().slice(0, 10);

  /* ------------------------------------------------------------ who may Get, settings */
  let cfgP = null;
  function config() {
    if (!cfgP) cfgP = fetch("/api/prowlarr/config", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    return cfgP;
  }
  setInterval(() => { cfgP = null; }, 60000);
  const CHOICES_KEY = () => "nimbus.epget.choices." + profileId();
  const showChoices = () => { try { return localStorage.getItem(CHOICES_KEY()) !== "0"; } catch { return true; } };
  const setChoices = (on) => { try { localStorage.setItem(CHOICES_KEY(), on ? "1" : "0"); } catch {} };
  // the shared Prowlarr filter (prow-filters): remembered per profile on this device
  function savedFilter() {
    try { const f = JSON.parse(localStorage.getItem("nimbus.prowlarr.filters." + profileId()) || "null"); if (f && typeof f === "object") return f; } catch {}
    return {};
  }

  /* ------------------------------------------------------------ release names → tags (same rules as prowlarr.js) */
  const RES = [["2160p / 4K", /\b(?:2160p|4k|uhd)\b/i, 4], ["1080p", /\b1080[pi]\b/i, 3], ["720p", /\b720p\b/i, 2], ["SD", /\b(?:480[pi]|576[pi]|sd)\b/i, 1]];
  const SRC = [["Blu-ray", /\b(?:blu[ ._-]?ray|uhd[ ._-]?bd|bd[ ._-]?(?:rip|remux)|brrip|bdrmx|remux)\b/i, 5], ["WEB-DL", /\bweb[ ._-]?dl\b/i, 4], ["WEBRip", /\bweb[ ._-]?rip\b/i, 3],
               ["WEB", /\bweb\b/i, 3], ["HDTV", /\bhdtv\b/i, 2], ["DVD", /\b(?:dvd|dvdrip|dvdr)\b/i, 1]];
  const HDR = /\b(?:hdr(?:10)?\+?|hdr10plus|dv|dovi|dolby[ ._-]?vision|hlg)\b/i;
  function tagsOf(row) {
    const t = (row.title || "").replace(/_/g, ".");
    const res = RES.find(([, r]) => r.test(t)), src = SRC.find(([, r]) => r.test(t));
    return { res: res ? res[0] : "", resRank: res ? res[2] : 0, src: src ? src[0] : "", srcRank: src ? src[2] : 0, hdr: HDR.test(t) };
  }
  function passes(row, f) {
    if (window.NimbusProwlarr?.matches) {
      try { return NimbusProwlarr.matches(row, Object.assign({ include: "", exclude: "" }, f)); } catch {}
    }
    const t = tagsOf(row);
    if (f.resolution && !(t.res === f.resolution || (f.resolution.startsWith("2160") && t.res.startsWith("2160")))) return false;
    if (f.source && !(t.src === f.source || (f.source.startsWith("WEB (") && t.src === "WEB"))) return false;
    if (f.minSeeders && !(row.seeders >= +f.minSeeders)) return false;
    if (f.maxSize && !(row.size != null && row.size <= +f.maxSize * 1e9)) return false;
    if (f.minSize && !(row.size != null && row.size >= +f.minSize * 1e9)) return false;
    return true;
  }
  const filterWords = (f) => ["resolution", "source", "range", "audio", "codec", "channels", "language"].map((k) => f[k]).filter(Boolean).map((x) => x.replace(/ \/.*$/, "")).join(" · ");
  const usable = (r) => (r.magnet || r.grab) && (r.seeders == null || r.seeders > 0);

  /* The 3 quick choices: the best match for your filters (the quality you asked for, else the next best), the
     best-seeded, and the smallest healthy one — each with a one-line reason. Ranking is prowlarr.js's (same as the
     Rust series planner). */
  function pick3(rows, f) {
    if (!rows.length) return [];
    f = f || savedFilter();
    const P = window.NimbusProwlarr;
    const bySeed = [...rows].sort((a, b) => (b.seeders || 0) - (a.seeders || 0));
    const healthy = rows.filter((r) => (r.seeders || 0) >= 3);
    const pool = healthy.length ? healthy : rows;
    let best;
    if (P?.quality) {
      const q = new Map(pool.map((r) => [r, P.quality(r, f) || [99]]));
      best = [...pool].sort((a, b) => P.cmpQ(q.get(a), q.get(b)) || (b.seeders || 0) - (a.seeders || 0))[0];
    } else {
      const q = (r) => { const t = tagsOf(r); return t.resRank * 10 + t.srcRank + (t.hdr ? 0.5 : 0); };
      best = [...pool].sort((a, b) => q(b) - q(a) || (b.seeders || 0) - (a.seeders || 0))[0];
    }
    const small = [...pool].filter((r) => r.size != null).sort((a, b) => a.size - b.size)[0];
    const out = [];
    const add = (r, why) => { if (r && !out.some((x) => x.r === r)) out.push({ r, why }); };
    const miss = P?.missOf && best ? P.missOf(best, f) : [];
    add(best, miss.length ? `Closest to your filters (${miss.join(", ")})` : "Best match for your filters");
    add(bySeed[0], "Most people sharing it: fastest to download");
    add(small, "Smallest download");
    for (const r of bySeed) { if (out.length >= 3) break; add(r, "Well seeded"); }
    return out.slice(0, 3);
  }

  /* ------------------------------------------------------------ pending downloads + progress on the rows */
  const PEND_KEY = "nimbus.epget.pending";
  const pending = () => { try { const p = JSON.parse(localStorage.getItem(PEND_KEY) || "{}"); const cut = Date.now() - 3 * 864e5; for (const k in p) if (p[k].at < cut) delete p[k]; return p; } catch { return {}; } };
  const setPending = (p) => { try { localStorage.setItem(PEND_KEY, JSON.stringify(p)); } catch {} };
  const keyOf = (t, s, e) => `${t.tmdbId || t.id}:${s}:${e == null ? "all" : e}`;
  const norm = (s) => String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, "");
  let torrents = null, polled = 0, poller = null;
  async function progress() {
    if (Date.now() - polled < 8000) return torrents;
    polled = Date.now();
    try { const r = await fetch("/api/epget/progress", { cache: "no-store" }); torrents = r.ok ? (await r.json()).torrents || [] : null; } catch { torrents = null; }
    return torrents;
  }
  function torrentFor(release) {
    if (!torrents || !release) return null;
    const n = norm(release);
    return torrents.find((t) => { const m = norm(t.name); return m && (m === n || m.startsWith(n) || n.startsWith(m)); }) || null;
  }
  // Compact state shown in place of the Get button: a thin progress bar while downloading, "Queued" otherwise.
  function stateHtml(p) {
    const t = torrentFor(p.release);
    if (!t) return `<span class="eg-queued">${p.where && p.where !== "local" ? `Queued on ${esc(p.whereName || "another device")}` : "Queued"}</span>`;
    if (t.progress >= 1) return `<span class="eg-prog done"><i style="--p:100%"></i><b>Finishing…</b></span>`;
    const pc = Math.max(0, Math.min(99, Math.floor(t.progress * 100)));
    return `<span class="eg-prog"><i style="--p:${pc}%"></i><b>Downloading ${pc}%</b></span>`;
  }
  function paintPending(box, t, season) {
    const p = pending();
    box.querySelectorAll(".episode[data-get-ep]").forEach((row) => {
      const e = +row.dataset.getEp, k = keyOf(t, season, e), ks = keyOf(t, season, null);
      const hit = p[k] || p[ks];
      const st = row.querySelector(".eg-state");
      if (!st) return;
      if (hit) {
        st.innerHTML = stateHtml(hit);
        row.classList.add("eg-pending");
        row.querySelector(".eg-get")?.setAttribute("hidden", "");
        row.querySelector(".eg-chip")?.setAttribute("hidden", "");
      }
    });
    // Season line: no torrent wording, just a small muted "+N downloading" after "7 of 10 downloaded".
    const n = box.querySelectorAll(".episode.eg-pending").length;
    const sum = box.querySelector(".eg-sum");
    if (sum) {
      let d = sum.querySelector(".eg-dl");
      if (n) { if (!d) { d = document.createElement("span"); d.className = "eg-dl"; sum.append(d); } d.textContent = ` · +${n} downloading`; }
      else d?.remove();
    }
    const sb = box.querySelector(".eg-season-get");
    // nothing left to get once every missing, aired episode is already on its way
    const left = [...box.querySelectorAll(".episode.eg-missing .eg-get")].filter((b) => !b.hasAttribute("hidden")).length;
    if (sb && (p[keyOf(t, season, null)] || (n && !left))) sb.setAttribute("hidden", "");
  }
  function watch(box, t, season) {
    clearInterval(poller);
    const tick = async () => {
      if (!box.isConnected) return clearInterval(poller);
      const p = pending();
      if (!Object.keys(p).some((k) => k.startsWith(`${t.tmdbId || t.id}:${season}:`))) return;
      await progress();
      paintPending(box, t, season);
    };
    tick();
    poller = setInterval(tick, 10000);
  }

  /* ------------------------------------------------------------ decorate an episode list */
  const SEASON_CACHE = new Map();
  window.addEventListener("nimbus:seasons-changed", (e) => { const id = String(e.detail?.tmdbId ?? ""); for (const k of [...SEASON_CACHE.keys()]) if (!id || k.startsWith(id + ":")) SEASON_CACHE.delete(k); });
  async function tmdbSeason(t, season) {
    const k = `${t.tmdbId}:${season}`;
    if (!SEASON_CACHE.has(k)) SEASON_CACHE.set(k, fetch(`/api/catalog/season?id=${encodeURIComponent(t.tmdbId)}&s=${season}`).then((r) => (r.ok ? r.json() : { episodes: [] })).then((j) => j.episodes || []).catch(() => []));
    return SEASON_CACHE.get(k);
  }
  async function decorate(t, season, box, opts) {
    if (!t || t.type !== "show" || !t.tmdbId || !box) return;
    opts = opts || {};
    const owned = opts.owned || [];
    const [eps, cfg] = await Promise.all([opts.tmdb ? Promise.resolve(opts.tmdb) : tmdbSeason(t, season), config()]);
    if (!box.isConnected || (typeof modalTitle !== "undefined" && modalTitle && modalTitle !== t)) return;
    const covered = new Set();
    owned.forEach((e) => { for (let n = e.episode; n <= (e.episodeEnd || e.episode); n++) covered.add(n); });
    const list = box.querySelector(".ep-list");
    if (!list) return;
    const canGet = !!(cfg && cfg.configured && cfg.canGrab);
    const canAsk = !canGet && !!window.NimbusRequests?.openSheet;
    const missing = eps.filter((e) => !covered.has(e.episode));
    const aired = missing.filter((e) => !e.airDate || e.airDate <= today());
    // catalogue rows (show not in the library): the rows are already there, in TMDB order
    const catalogRows = !owned.length ? [...list.querySelectorAll(".episode.unavailable")] : null;
    missing.forEach((ep, i) => {
      const future = ep.airDate && ep.airDate > today();
      let row = catalogRows ? catalogRows[eps.indexOf(ep)] : null;
      if (!row) {
        row = el(`<div class="episode unavailable">
          <div class="ep-num">${ep.episode}</div>
          <div class="ep-thumb">${ep.thumb ? `<img loading="lazy" src="${esc(ep.thumb)}" alt="">` : `<div class="poster-fallback" style="background:var(--surface)"></div>`}</div>
          <div class="ep-main"><div class="ep-top"><span>${esc(ep.title || `Episode ${ep.episode}`)}</span><span class="ep-rt">${ep.runtime ? (typeof fmtMins === "function" ? fmtMins(ep.runtime) : ep.runtime + "m") : ""}</span></div>
          <div class="ep-desc">${esc(ep.description || "")}</div></div></div>`);
        row.dataset.getEp = ep.episode;
        const before = [...list.children].find((r) => r.matches(".episode") && +(r.dataset.ep || r.dataset.getEp || 1e9) > ep.episode);
        if (before) list.insertBefore(row, before); else list.append(row);
      }
      row.classList.add("eg-missing"); row.dataset.getEp = ep.episode;
      const main = row.querySelector(".ep-main");
      if (!main || main.querySelector(".eg-line")) return;
      const line = el(`<div class="eg-line"><span class="eg-chip">${future ? `Coming ${esc(new Date(ep.airDate + "T12:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }))}` : "Not downloaded"}</span><span class="eg-state" aria-live="polite"></span>
        ${!future && canGet ? `<button type="button" class="btn btn-accent eg-get">${icon("download")}<span>Get</span></button>` : ""}
        ${!future && canAsk ? `<button type="button" class="btn btn-grey eg-ask"><span>Request</span></button>` : ""}</div>`);
      line.querySelector(".eg-get")?.addEventListener("click", (e) => { e.stopPropagation(); get(t, season, ep, e.currentTarget, box); });
      line.querySelector(".eg-ask")?.addEventListener("click", (e) => { e.stopPropagation(); NimbusRequests.openSheet(t, e.currentTarget); });
      main.append(line);
      row.onclick = null;
      row.addEventListener("click", (e) => { if (!e.target.closest("button")) e.stopPropagation(); });
    });
    // the season line: "3 of 10 downloaded" + Get season
    const sl = box.querySelector(".md-season-line");
    if (sl && eps.length && !sl.querySelector(".eg-sum")) {
      const have = eps.length - missing.length;
      sl.append(el(`<span class="eg-sum${have === 0 ? " none" : have >= eps.length ? " all" : ""}">${have >= eps.length ? "All downloaded" : have === 0 ? "Not downloaded" : `${have} of ${eps.length} downloaded`}</span>`));
      if (canGet && aired.length) {
        const b = el(`<button type="button" class="btn btn-accent eg-season-get">${icon("download")}<span>${have === 0 ? "Get season" : `Get ${aired.length} missing`}</span></button>`);
        b.onclick = (e) => { e.stopPropagation(); get(t, season, null, b, box, aired); };
        sl.append(b);
      }
    }
    paintPending(box, t, season);
    watch(box, t, season);
  }

  /* ------------------------------------------------------------ the Get flow */
  let sheet = null;
  function closeSheet() { sheet?.remove(); sheet = null; document.removeEventListener("keydown", onKey, true); }
  function onKey(e) { if (e.key === "Escape") { e.stopPropagation(); closeSheet(); } }
  function openSheet(titleHtml, sub) {
    closeSheet();
    sheet = el(`<div class="eg-wrap" role="dialog" aria-modal="true" aria-labelledby="eg-h"><section class="eg-sheet">
      <button type="button" class="md-close eg-x" aria-label="Close">${typeof I !== "undefined" ? I.x : "✕"}</button>
      <h3 id="eg-h">${titleHtml}</h3><p class="eg-sub">${sub || ""}</p><div class="eg-body"></div></section></div>`);
    sheet.querySelector(".eg-x").onclick = closeSheet;
    sheet.addEventListener("click", (e) => { if (e.target === sheet) closeSheet(); });
    document.addEventListener("keydown", onKey, true);
    document.body.append(sheet);
    requestAnimationFrame(() => sheet?.classList.add("open"));
    return sheet.querySelector(".eg-body");
  }
  const skeleton = () => `<div class="eg-choice eg-sk"></div><div class="eg-choice eg-sk"></div><div class="eg-choice eg-sk"></div>`;
  function describe(r) {
    const t = tagsOf(r);
    return [t.res.replace(/ \/.*$/, ""), t.src, t.hdr ? "HDR" : ""].filter(Boolean).join(" ") || "Unknown quality";
  }

  async function get(t, season, ep, btn, box, airedList) {
    const what = ep ? code(season, ep.episode) : (season === 0 ? "Specials" : `Season ${season}`);
    const body = openSheet(`Get ${esc(what)}`, `${esc(t.title)}${ep && ep.title ? ` · ${esc(ep.title)}` : ""}`);
    body.innerHTML = `<p class="eg-status">Checking space and searching…</p>${skeleton()}`;
    const ref = { id: t.id, tmdb: t.tmdbId, season };
    const params = ep ? Object.assign({ episode: ep.episode }, ref) : Object.assign({ episode: (airedList && airedList[0] ? airedList[0].episode : 1), packs: 1 }, ref);
    const spaceP = fetch("/api/epget/space", { cache: "no-store" }).then(async (r) => ({ ok: r.ok, status: r.status, j: await r.json().catch(() => ({})) })).catch(() => ({ ok: false, status: 0, j: {} }));
    const searchP = fetch(`/api/prowlarr/episode?${new URLSearchParams(params)}`, { cache: "no-store" }).then(async (r) => { const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || "Prowlarr search failed."); return j; });
    let space, res;
    try { [space, res] = await Promise.all([spaceP, searchP]); }
    catch (e) { if (sheet) body.innerHTML = `<p class="eg-status eg-err">${esc(e.message)}</p>`; return; }
    if (!sheet) return;
    if (space.status === 404) { body.innerHTML = `<p class="eg-status eg-err">Getting episodes from here needs the Rust core. Turn it on in Settings → This server → Server core, or use Find episodes.</p>`; return; }
    const free = space.ok && typeof space.j.freeBytes === "number" ? space.j.freeBytes : null;
    const where = space.ok ? space.j.where || "this server" : "this server";
    const all = (res.results || []).filter(usable);
    const f = savedFilter(); let fw = filterWords(f);
    let rows = all.filter((r) => passes(r, f));
    const render = (list, relaxed) => {
      const fits = (r) => free == null || r.size == null || r.size + 5e8 < free;
      const choices = pick3(list, relaxed ? {} : f);
      if (!choices.length) {
        body.innerHTML = `<p class="eg-status">${all.length ? `Nothing matches your filters${fw ? ` (${esc(fw)})` : ""}.` : `No release of ${esc(what)} found yet. Indexers can lag a few hours after airing.`}</p>
          <div class="eg-actions">${all.length && !relaxed ? `<button type="button" class="btn btn-accent eg-any">Show any quality</button>` : ""}
          <button type="button" class="btn btn-grey eg-full">Open full search</button></div>`;
        body.querySelector(".eg-any")?.addEventListener("click", () => render(all, true));
        body.querySelector(".eg-full").onclick = () => { closeSheet(); window.NimbusProwlarr?.openFinder(t, ep ? "episodes" : "complete", btn); };
        return;
      }
      if (!showChoices() && !relaxed) { const c = choices.find((x) => fits(x.r)) || choices[0]; return confirmIt(c.r); }
      body.innerHTML = `<p class="eg-status">${relaxed ? "Any quality" : fw ? `Matching your filters: ${esc(fw)}` : "Best matches"}${free != null ? ` · ${esc(gb(free))} free on ${esc(where)}` : ""}</p>
        <div class="eg-choices" role="list"></div>
        <div class="eg-foot"><button type="button" class="link-btn eg-filters">Filters</button><button type="button" class="link-btn eg-full">More results</button></div>`;
      // the same quick choices as the series sheet and the finder: picking one saves it as your filters
      const presets = window.NimbusProwlarr?.PRESETS || [];
      if (presets.length && !relaxed) {
        const act = presets.find((p) => NimbusProwlarr.samePreset(f, p.filter));
        const row = el(`<div class="sc-presets eg-presets" role="group" aria-label="Quick choices">${presets.map((p) => `<button type="button" class="sc-preset${act === p ? " on" : ""}" data-p="${esc(p.id)}" aria-pressed="${act === p}"><b>${esc(p.label)}</b><small>${esc(p.hint)}</small></button>`).join("")}</div>`);
        body.querySelector(".eg-status").after(row);
        row.querySelectorAll(".sc-preset").forEach((b) => {
          b.onclick = () => {
            const p = presets.find((x) => x.id === b.dataset.p);
            const keep = { sort: f.sort, pack: f.pack };
            Object.keys(f).forEach((k) => delete f[k]);
            Object.assign(f, p.filter); if (keep.sort) f.sort = keep.sort; if (keep.pack) f.pack = keep.pack;
            try { localStorage.setItem("nimbus.prowlarr.filters." + profileId(), JSON.stringify(f)); } catch {}
            fw = filterWords(f);
            rows = all.filter((r) => passes(r, f));
            render(rows, false);
          };
        });
      }
      const box3 = body.querySelector(".eg-choices");
      choices.forEach(({ r, why }, i) => {
        const ok = fits(r);
        const c = el(`<button type="button" role="listitem" class="eg-choice${ok ? "" : " nofit"}" ${ok ? "" : "disabled"}>
          <span class="eg-q">${esc(describe(r))}</span>
          <span class="eg-meta">${r.size != null ? esc(gb(r.size)) : "Size unknown"} · ${r.seeders != null ? `${r.seeders} seeders` : "seeders unknown"}</span>
          <span class="eg-why">${ok ? esc(why) : `Won't fit: ${esc(gb(r.size))} needed, ${esc(gb(free))} free`}</span>
          <span class="eg-name" title="${esc(r.title)}">${esc(r.title)}</span></button>`);
        c.onclick = () => confirmIt(r);
        box3.append(c);
        if (i === 0 && ok) requestAnimationFrame(() => c.focus());
      });
      body.querySelector(".eg-full").onclick = () => { closeSheet(); window.NimbusProwlarr?.openFinder(t, ep ? "episodes" : "complete", btn); };
      body.querySelector(".eg-filters").onclick = () => { closeSheet(); window.NimbusProwlarr?.open?.(t, btn); };
    };
    async function confirmIt(r) {
      if (free != null && r.size != null && r.size + 5e8 >= free) {
        body.innerHTML = `<p class="eg-status eg-err">Not enough space on ${esc(where)}: this needs ${esc(gb(r.size))} and only ${esc(gb(free))} is free. Free some space, or pick a smaller release.</p>
          <div class="eg-actions"><button type="button" class="btn btn-grey eg-back">Back</button></div>`;
        body.querySelector(".eg-back").onclick = () => render(rows.length ? rows : all, !rows.length);
        return;
      }
      let targets = [{ id: "local", name: "This server", here: true }];
      try { const tj = await (await fetch("/api/link/targets", { cache: "no-store" })).json(); if (tj && Array.isArray(tj.targets) && tj.targets.length) targets = tj.targets.map((x) => (x.here ? Object.assign({}, x, { id: "local", name: x.name || "This server" }) : x)); } catch {}
      const onServer = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
      if (!onServer && r.magnet) targets.push({ id: "device", name: "This device", device: true });
      const label = (x) => (x.id === "local" ? `${x.name || "This server"}` : x.device ? "This device (its own torrent app)" : x.name) + (x.free != null ? ` · ${gb(x.free)} free` : "");
      body.innerHTML = `<p class="eg-confirm">Download <b>${esc(what)}</b> (${esc(describe(r))}${r.size != null ? `, ${esc(gb(r.size))}` : ""}) to
          <label class="eg-dest"><span class="eg-dest-v">${esc(label(targets[0]))}</span><select aria-label="Where to download it">${targets.map((x) => `<option value="${esc(x.id)}">${esc(label(x))}</option>`).join("")}</select>${typeof I !== "undefined" ? I.down : ""}</label>?</p>
        <p class="eg-name eg-name-c">${esc(r.title)}</p>
        <div class="eg-actions"><button type="button" class="btn btn-grey eg-back">Back</button><button type="button" class="btn btn-accent eg-go">${icon("download")}<span>Download</span></button></div>`;
      const sel = body.querySelector("select");
      sel.onchange = () => { const x = targets.find((y) => y.id === sel.value); body.querySelector(".eg-dest-v").textContent = x ? label(x) : ""; };
      body.querySelector(".eg-back").onclick = () => render(rows.length ? rows : all, !rows.length);
      const go = body.querySelector(".eg-go");
      requestAnimationFrame(() => go.focus());
      go.onclick = async () => {
        const dest = sel.value, tgt = targets.find((x) => x.id === dest) || targets[0];
        go.disabled = true; go.classList.add("busy");
        try {
          if (dest === "device") { openLocal(r.magnet); }
          else if (dest !== "local") {
            const resp = await fetch("/api/link/send", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ target: dest, magnet: r.magnet || "", grab: r.grab || "", title: r.title }) });
            const j = await resp.json().catch(() => ({})); if (!resp.ok) throw new Error(j.error || "Couldn't send it there.");
          } else {
            let gate = { go: true };
            if (window.NimbusVPN) gate = await NimbusVPN.before(r.grab ? "grab" : "magnet");
            if (!gate.go) { go.disabled = false; go.classList.remove("busy"); return; }
            const resp = await fetch("/api/prowlarr/grab", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(Object.assign({ id: r.grab, target: "local" }, gate.anyway ? { anyway: true } : {})) });
            const j = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(j.error || "Couldn't send that release to the torrent app.");
            if (j.magnet) openLocal(j.magnet);
          }
          const p = pending(); p[keyOf(t, season, ep ? ep.episode : null)] = { release: r.title, at: Date.now(), where: dest, whereName: tgt.name }; setPending(p);
          window.NimbusParental?.note?.("add", null, `${t.title} ${what}`);
          closeSheet();
          say(dest === "local" ? `${what} is on its way to ${tgt.name || "the server"}` : dest === "device" ? "Opened in this device's torrent app" : `Sent to ${tgt.name}`);
          if (box && box.isConnected) { polled = 0; paintPending(box, t, season); watch(box, t, season); }
        } catch (e) { go.disabled = false; go.classList.remove("busy"); say(e.message || "Couldn't start that download."); }
      };
    }
    render(rows, false);
  }
  function openLocal(magnet) {
    const bridge = window.webkit?.messageHandlers?.nimbus;
    if (bridge) { bridge.postMessage({ action: "openMagnet", url: magnet }); return; }
    const a = document.createElement("a"); a.href = magnet; a.rel = "noopener"; a.style.display = "none"; document.body.append(a); a.click(); a.remove();
  }

  /* ------------------------------------------------------------ Settings → Downloads · getting episodes */
  async function mountSettings(body) {
    const cfg = await config();
    if (!cfg || !cfg.canGrab || !body?.isConnected || body.querySelector(".eg-settings")) return;
    const card = el(`<section class="set-card eg-settings"><h3>Downloads · getting episodes</h3>
      <p class="set-desc set-desc-p">What happens when you press Get on an episode or season that isn't downloaded yet.</p>
      <label class="eg-toggle"><input type="checkbox" ${showChoices() ? "checked" : ""}><span><b>Show 3 choices before downloading</b><br>
        <small>Off: Nimbus picks the best match for your filters and goes straight to the “Download … to …?” check.</small></span></label></section>`);
    card.querySelector("input").onchange = (e) => { setChoices(e.target.checked); say(e.target.checked ? "You'll see 3 choices first" : "Get picks the best match for you"); };
    body.append(card);
  }

  return { decorate, mountSettings, pick3, tagsOf };
})();
