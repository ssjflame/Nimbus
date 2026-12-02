/* Nimbus — "Shrink" (re-encode) sheet, Encoding page (#/encoding) and the nav progress ring.
   Host-only. Talks to the encode engine:
     GET  /api/encode/caps
     POST /api/encode/estimate   {id, preset, settings} → {key,status,progress,result}; poll GET ?key=
     GET  /api/encode/queue      → {mode, paused, running, jobs, history}
     POST /api/encode/queue      {ids, preset, settings, mode}
     POST /api/encode/control    {action: pause|resume|pauseAll|resumeAll|cancel|remove|move|mode, jobId?, to?, mode?}
     GET  /api/encode/log?job=   (text)
   settings = {video: keep|4k|1080p|720p, hdr: keep|sdr, audio: keep|opus71|eac351|aac20, keepOriginalAudio, audioTracks}
   Field names are read defensively (norm*) so small server-side naming differences don't break the UI.
   Uses globals from app.js: $, $$, h, esc, I, toast, mediaInfo, qualityBadges, BYID, CAN_MANAGE (read at call time). */
(() => {
  "use strict";
  const g = (name) => { try { return window.__nimbusGlobals ? window.__nimbusGlobals[name] : undefined; } catch { return undefined; } };   // late-bound app.js globals (exposed by app.js; no eval, so a strict CSP works)
  const escH = (s) => (g("esc") || ((x) => String(x ?? "")))(s);
  const ico = (k) => (g("I") || {})[k] || "";
  const say = (m) => { const t = g("toast"); if (t) t(m); };
  const isHost = () => document.body.classList.contains("can-admin");   // /api/encode/* is owner / co-owner only

  /* ------------------------------------------------------------ formatting */
  const num = (x) => (x == null || x === "" || isNaN(+x) ? null : +x);
  const GB = (b) => (b == null ? "—" : b >= 1e12 ? `${(b / 1e12).toFixed(2)} TB` : b >= 1e9 ? `${(b / 1e9).toFixed(b >= 1e11 ? 0 : 1)} GB` : `${Math.max(1, Math.round(b / 1e6))} MB`);
  function dur(s) {
    s = num(s); if (s == null || s < 0) return "—";
    if (s < 90) return `${Math.max(1, Math.round(s))} s`;
    const m = Math.round(s / 60); if (m < 60) return `${m} min`;
    const hh = Math.floor(m / 60), mm = m % 60;
    if (hh < 24) return mm ? `${hh} h ${mm} min` : `${hh} h`;
    const d = Math.floor(hh / 24), rh = hh % 24; return rh ? `${d} d ${rh} h` : `${d} d`;
  }
  const pct = (p) => { p = num(p); if (p == null) return 0; return Math.max(0, Math.min(100, p <= 1 ? p * 100 : p)); };

  /* ------------------------------------------------------------ API */
  let ENC_OK = null;   // false once the server says the endpoints don't exist (old server)
  async function api(method, path, body) {
    const r = await fetch(path, { method, cache: "no-store", headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined });
    const ct = r.headers.get("content-type") || "";
    const j = ct.includes("json") ? await r.json().catch(() => null) : null;
    if (r.status === 404 && (!j || /unknown endpoint|not found/i.test(j.error || ""))) { ENC_OK = false; throw Object.assign(new Error("This Nimbus server doesn't support shrinking yet — update Nimbus."), { old: true }); }
    if (r.status === 403) throw new Error("Only the host can do that");
    if (!r.ok || !j || j.error) throw new Error((j && (j.message || j.error)) || `Server error (${r.status})`);
    ENC_OK = true;
    return j;
  }

  /* ------------------------------------------------------------ presets & choices */
  const VIDEO = [
    { k: "keep", name: "Keep picture", d: "Untouched — copied bit-for-bit, no quality change." },
    { k: "4k", name: "4K", d: "Re-encode at 4K, smaller file. Very slow at best quality." },
    { k: "1080p", name: "1080p", d: "Looks great on a laptop and 1080p TVs. About ¾ smaller." },
    { k: "720p", name: "720p", d: "For things you won't rewatch soon. Softer on big screens." },
  ];
  const AUDIO = [
    { k: "keep", name: "Keep original", d: "Every bit kept (e.g. TrueHD 7.1 Atmos). Biggest." },
    { k: "opus71", name: "Transparent 7.1", d: "Sounds identical to the original for almost everyone; drops Atmos height." },
    { k: "eac351", name: "Streaming 5.1", d: "What Netflix and Disney+ stream — great surround, much smaller." },
    { k: "aac20", name: "Stereo", d: "Ideal for headphones and laptop speakers. Smallest." },
  ];
  const PRESETS = [
    { k: "loved", name: "Loved", d: "Keep everything exactly as it is.", video: "keep", audio: "keep" },
    { k: "tidy", name: "Tidy tracks", d: "Remove extra languages & subtitles only — lossless, takes minutes.", video: "keep", audio: "keep" },
    { k: "fine", name: "Fine", d: "Keep the 4K picture, shrink only the audio.", video: "keep", audio: "opus71" },
    { k: "mid", name: "Mid", d: "1080p best quality + transparent 7.1 audio.", video: "1080p", audio: "opus71" },
    { k: "archive", name: "Archive", d: "720p + streaming 5.1 for things you won't rewatch for ages.", video: "720p", audio: "eac351" },
    { k: "custom", name: "Custom", d: "Pick picture and sound separately." },
  ];
  const MODES = [
    { k: "background", name: "Background", d: "Quiet & cool — efficiency cores only" },
    { k: "balanced", name: "Balanced", d: "About half your Mac's power" },
    { k: "full", name: "Full speed", d: "Fastest — Mac gets warm" },
  ];
  const presetOf = (k) => PRESETS.find((p) => p.k === k) || PRESETS[2];

  /* ------------------------------------------------------------ normalisers */
  const VLAB = { keep: "Original picture", "4k": "4K", "1080p": "1080p", "720p": "720p" };
  const ALAB = { keep: "original sound", opus71: "Transparent 7.1", eac351: "Streaming 5.1", aac20: "Stereo" };
  function settingsLabel(st, preset) {
    if (!st && preset) { const p = presetOf(preset); if (p.video) st = { video: p.video, audio: p.audio }; }
    if (!st) return preset ? presetOf(preset).name : "";
    return [VLAB[st.video] || st.video, st.hdr === "sdr" ? "SDR" : "", ALAB[st.audio] || st.audio].filter(Boolean).join(" · ");
  }
  /** one estimate result (per file) */
  function normResult(r) {
    r = r || {};
    const tm = r.timeByMode || r.times || {};
    return {
      cur: num(r.size ?? r.currentBytes), est: num(r.newSize ?? r.estBytes), saved: num(r.saving ?? r.savedBytes),
      times: { background: num(tm.background), balanced: num(tm.balanced), full: num(tm.full) }, upload: num(r.uploadSeconds),
      quality: num(r.quality), qualityLabel: r.qualityLabel || "", notes: (r.notes || []).map((x) => (typeof x === "string" ? x : x?.text || "")).filter(Boolean),
      needBytes: num(r.freeDiskNeeded ?? r.needBytes), freeBytes: num(r.freeDiskAvailable ?? r.freeBytes), enough: r.enoughDisk !== false,
      split: r.split || null, lossless: !!r.lossless,
    };
  }
  /** add up per-file savings splits (video / audio / subtitles / fonts) */
  function sumSplits(list, k) {
    const out = { video: { saved: 0 }, audio: { saved: 0, dropped: [] }, subs: { saved: 0, dropped: 0 }, fonts: { saved: 0, dropped: 0 } };
    let any = false;
    list.forEach((sp) => { if (!sp) return; any = true;
      ["video", "audio", "subs", "fonts"].forEach((x) => { out[x].saved += (sp[x]?.saved || 0) * k; });
      out.subs.dropped += (sp.subs?.dropped || 0); out.fonts.dropped += (sp.fonts?.dropped || 0);
      (sp.audio?.dropped || []).forEach((d) => { const e = out.audio.dropped.find((y) => y.label === d.label); if (e) e.bytes += d.bytes * k; else out.audio.dropped.push({ label: d.label, bytes: d.bytes * k }); });
    });
    return any ? out : null;
  }
  function splitLine(sp) {
    if (!sp) return "";
    const parts = [];
    if (sp.video.saved > 1e6) parts.push(`Video −${GB(sp.video.saved)}`);
    if (sp.audio.saved > 1e5) parts.push(`Audio −${GB(sp.audio.saved)}${sp.audio.dropped.length ? ` <small>(dropped ${sp.audio.dropped.map((d) => `${escH(d.label)}, ${GB(d.bytes)}`).join("; ")})</small>` : ""}`);
    if (sp.subs.dropped) parts.push(`Subtitles −${GB(sp.subs.saved)} <small>(${sp.subs.dropped} track${sp.subs.dropped > 1 ? "s" : ""})</small>`);
    if (sp.fonts.dropped) parts.push(`Fonts −${GB(sp.fonts.saved)}`);
    return parts.length ? `<div class="enc-split">${parts.join(" <span>·</span> ")}</div>` : "";
  }
  function normJob(j) {
    if (!j) return null;
    if (j._n) return j;
    const status = String(j.state || j.status || "queued").toLowerCase();
    const ch = j.chunk && typeof j.chunk === "object" ? j.chunk : null;
    const sz = j.sizes || {};
    const name = j.file ? String(j.file).split("/").pop() : j.name || "";
    const t = titleById(j.titleId || "") ;
    return {
      id: j.id || j.jobId, video: j.video || j.id, titleId: j.titleId || "", name, title: j.title || (t && t.title) || name,
      ep: j.episodeLabel || "", status, reason: j.reason || "", phase: j.phase || "",
      progress: pct(j.progress), chunk: ch ? num(ch.done) : num(j.chunk), chunks: ch ? num(ch.total) : num(j.chunks),
      fps: num(j.fps), eta: num(j.eta), cur: num(sz.original ?? j.currentBytes), est: num(sz.estimated ?? j.estBytes), final: num(sz.final ?? j.finalBytes),
      saved: num(j.saved ?? j.savedBytes), error: j.error || "", preset: j.preset || "", settings: j.settings || null,
      summary: settingsLabel(j.settings, j.preset), mode: j.mode || "", _n: true,
    };
  }
  const WORKING = /running|verifying|uploading|replacing/;
  function normQueue(j) {
    const jobs = (j.jobs || []).map(normJob);
    const current = normJob(j.running || j.current) || jobs.find((x) => WORKING.test(x.status)) || null;
    const queue = jobs.filter((x) => !current || x.id !== current.id);
    const history = (j.history || []).map(normJob);
    const savedTotal = history.reduce((s, x) => s + (x.status === "done" ? (x.saved ?? (x.cur != null && x.final != null ? x.cur - x.final : 0)) : 0), 0);
    return { current, queue, history, mode: j.mode || "background", paused: !!j.paused, savedTotal };
  }

  /* ------------------------------------------------------------ helpers about library titles */
  function targetsOf(t) {
    if (!t) return [];
    if (t.type === "show") return (t.episodes || []).filter((e) => e.videoPath).map((e) => ({ id: e.videoPath, season: e.season, episode: e.episode, label: `S${e.season}:E${e.episode}${e.title ? ` · ${e.title}` : ""}` }));
    return t.videoPath ? [{ id: t.videoPath, label: t.title }] : [];
  }
  const titleById = (id) => { const m = g("BYID"); return m && m.get ? m.get(id) : null; };
  function jobArt(job) {
    const t = titleById(job.titleId);
    if (!t) return "";
    return t.backdrop || t.cardImage || t.poster || "";
  }

  /* ------------------------------------------------------------ the Shrink sheet */
  async function openShrink(t) {
    if (!isHost() || !t) return;
    const all = targetsOf(t);
    if (!all.length) { say("There's no file to shrink for this title yet"); return; }
    document.querySelector(".enc-wrap")?.remove();
    const show = t.type === "show";
    const seasons = show ? [...new Set(all.map((x) => x.season))].sort((a, b) => a - b) : [];
    const S = { preset: "mid", video: "1080p", sdr: false, audio: "opus71", tr: null, rules: null, aKeep: null, sKeep: null, langsOpen: false, keepOrig: false, mode: "background", season: seasons[0], sel: new Set(show ? all.filter((x) => x.season === seasons[0]).map((x) => x.id) : all.map((x) => x.id)), est: null, estFor: "", busy: false };
    const w = document.createElement("div");
    w.className = "enc-wrap";
    w.innerHTML = `<div class="enc-sheet" role="dialog" aria-label="Shrink ${escH(t.title)}">
      <div class="enc-head"><div><h3>Shrink</h3><p>${escH(t.title)} — make the file smaller. Nothing changes until it's finished and checked.</p></div>
        <button class="round-btn sm enc-close" title="Close">${ico("x") || "✕"}</button></div>
      <div class="enc-body">
        <section class="enc-facts"><div class="enc-facts-line">Reading the file…</div></section>
        ${show ? `<section class="enc-sec enc-eps"><div class="enc-sec-h"><h4>Episodes</h4>
            <div class="enc-eps-tools"><select class="enc-season">${seasons.map((s) => `<option value="${s}">Season ${s}</option>`).join("")}</select>
            <button class="small-btn" data-eps="all">Whole season</button><button class="small-btn" data-eps="none">None</button></div></div>
          <div class="enc-eps-list"></div></section>` : ""}
        <section class="enc-sec"><h4>How much do you care about it?</h4><div class="enc-presets">${PRESETS.map((p) => `<button class="enc-preset" data-p="${p.k}"><b>${p.name}</b><span>${escH(p.d)}</span></button>`).join("")}</div></section>
        <section class="enc-sec enc-custom" hidden>
          <div class="enc-col"><h4>Picture</h4><div class="enc-opts" data-g="video">${VIDEO.map((o) => `<label class="enc-opt"><input type="radio" name="encv" value="${o.k}"><span><b>${o.name}</b><small>${escH(o.d)}</small></span></label>`).join("")}</div>
            <label class="enc-toggle"><input type="checkbox" class="enc-sdr"><span>Convert HDR to normal colour (SDR)</span></label></div>
          <div class="enc-col"><h4>Sound</h4><div class="enc-opts" data-g="audio">${AUDIO.map((o) => `<label class="enc-opt"><input type="radio" name="enca" value="${o.k}"><span><b>${o.name}</b><small>${escH(o.d)}</small></span></label>`).join("")}</div>
            <label class="enc-toggle"><input type="checkbox" class="enc-keeporig"><span>Also keep the original sound track</span></label></div>
        </section>
        <section class="enc-sec enc-langs" hidden>
          <div class="enc-sec-h"><h4>Languages &amp; subtitles</h4><button class="small-btn enc-langs-more" aria-expanded="false">Change ▸</button></div>
          <p class="enc-langs-sum enc-muted">Reading the tracks…</p>
          <div class="enc-langs-body" hidden>
            <div class="enc-langs-quick"><button class="small-btn" data-q="smart">English + original only</button><button class="small-btn" data-q="all">Keep all</button></div>
            <div class="enc-langs-cols"><div><h5>Audio</h5><div class="enc-langs-audio"></div></div>
              <div><h5>Subtitles</h5><div class="enc-langs-subs"></div></div></div>
            <p class="enc-langs-fonts enc-muted"></p>
          </div>
        </section>
        <section class="enc-sec enc-est" aria-live="polite"></section>
      </div>
      <div class="enc-foot">
        <div class="enc-modes">${MODES.map((m) => `<button class="enc-mode" data-m="${m.k}" title="${escH(m.d)}">${m.name}</button>`).join("")}</div>
        <div class="enc-foot-r"><button class="small-btn enc-cancel">Cancel</button><button class="btn btn-white enc-go" disabled>Add to queue</button></div>
      </div></div>`;
    document.body.appendChild(w);
    requestAnimationFrame(() => w.classList.add("open"));
    const $w = (s) => w.querySelector(s), $$w = (s) => [...w.querySelectorAll(s)];
    const close = () => { w.classList.remove("open"); setTimeout(() => w.remove(), 220); removeEventListener("keydown", onKey, true); clearTimeout(estTimer); };
    const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(); } };
    addEventListener("keydown", onKey, true);
    $w(".enc-close").onclick = close; $w(".enc-cancel").onclick = close;
    w.addEventListener("mousedown", (e) => { if (e.target === w) close(); });

    // facts about the (first) file
    const mi = g("mediaInfo");
    const firstId = [...S.sel][0] || all[0].id;
    (mi ? mi(firstId) : Promise.resolve(null)).then((info) => {
      const box = $w(".enc-facts"); if (!box) return;
      if (!info) { box.innerHTML = `<div class="enc-facts-line">${all.length > 1 ? `${all.length} files` : "1 file"}</div>`; return; }
      const qb = g("qualityBadges"); const badges = qb ? qb(info).join("") : "";
      const a = info.audio.find((x) => x.def) || info.audio[0];
      const v = info.video;
      box.innerHTML = `<div class="enc-facts-line"><span class="enc-size">${GB(info.size)}</span>${badges}</div>
        <div class="enc-facts-sub">${escH([v.res, v.codec, v.bitDepth ? `${v.bitDepth}-bit` : "", v.hdr].filter(Boolean).join(" · "))}${a ? ` &nbsp;·&nbsp; ${escH(a.label)}${info.audio.length > 1 ? ` (+${info.audio.length - 1} more)` : ""}` : ""}${show ? ` &nbsp;·&nbsp; first selected episode` : ""}</div>`;
    });

    // episodes
    function drawEps() {
      if (!show) return;
      const list = $w(".enc-eps-list");
      list.innerHTML = all.filter((x) => x.season === S.season).map((x) => `<label class="enc-ep"><input type="checkbox" value="${escH(x.id)}" ${S.sel.has(x.id) ? "checked" : ""}><span>${escH(x.label)}</span></label>`).join("") || `<p class="enc-muted">No files in this season.</p>`;
      list.querySelectorAll("input").forEach((c) => (c.onchange = () => { c.checked ? S.sel.add(c.value) : S.sel.delete(c.value); changed(); }));
    }
    if (show) {
      $w(".enc-season").onchange = (e) => { S.season = +e.target.value; S.sel = new Set(all.filter((x) => x.season === S.season).map((x) => x.id)); drawEps(); changed(); };
      $w('[data-eps="all"]').onclick = () => { all.filter((x) => x.season === S.season).forEach((x) => S.sel.add(x.id)); drawEps(); changed(); };
      $w('[data-eps="none"]').onclick = () => { all.filter((x) => x.season === S.season).forEach((x) => S.sel.delete(x.id)); drawEps(); changed(); };
      drawEps();
    }

    // presets & custom choices
    function syncChoices() {
      $$w(".enc-preset").forEach((b) => b.classList.toggle("on", b.dataset.p === S.preset));
      $w(".enc-custom").hidden = S.preset !== "custom";
      $$w('input[name="encv"]').forEach((r) => (r.checked = r.value === S.video));
      $$w('input[name="enca"]').forEach((r) => (r.checked = r.value === S.audio));
      $w(".enc-sdr").checked = S.sdr; $w(".enc-keeporig").checked = S.keepOrig;
      $w(".enc-keeporig").disabled = S.audio === "keep";
      $$w(".enc-mode").forEach((b) => b.classList.toggle("on", b.dataset.m === S.mode));
    }
    $$w(".enc-preset").forEach((b) => (b.onclick = () => {
      S.preset = b.dataset.p;
      const p = presetOf(S.preset);
      if (p.video) { S.video = p.video; S.audio = p.audio; S.sdr = false; S.keepOrig = false; }
      syncChoices(); drawTracks(); changed();
    }));
    $$w('input[name="encv"]').forEach((r) => (r.onchange = () => { S.video = r.value; changed(); }));
    $$w('input[name="enca"]').forEach((r) => (r.onchange = () => { S.audio = r.value; if (S.audio === "keep") S.keepOrig = false; syncChoices(); drawTracks(); changed(); }));
    $w(".enc-sdr").onchange = (e) => { S.sdr = e.target.checked; changed(); };
    $w(".enc-keeporig").onchange = (e) => { S.keepOrig = e.target.checked; changed(); };
    $$w(".enc-mode").forEach((b) => (b.onclick = () => { S.mode = b.dataset.m; syncChoices(); drawEst(); }));

    /* ---- languages & subtitles: the server says which tracks its rules keep (POST /api/encode/tracks); the user can
       untick/tick. One file → per-track choices (by index). Several files (a season) → per-language choices, because
       track numbers differ between episodes. */
    const multi = () => S.sel.size > 1;
    const LANGQ = (x) => x.langName || x.lang || "Unknown language";
    async function loadTracks() {
      const id = [...S.sel][0] || all[0].id;
      const sum = $w(".enc-langs-sum");
      try {
        const st = S.rules ? { audioRule: S.rules.audio, subRule: S.rules.sub } : {};
        const tr = await api("POST", "/api/encode/tracks", { id, preset: "tidy", settings: st });
        if (!w.isConnected) return;
        S.tr = tr; S.aKeep = null; S.sKeep = null;
        drawTracks(); changed();
      } catch (e) { if (sum) sum.textContent = e.old ? "Update Nimbus to choose languages." : "Couldn't read this file's tracks."; }
    }
    function langGroups(list) {   // [{lang, name, n, bytes, keep}] aggregated by language
      const m = new Map();
      list.forEach((x) => { const k = x.lang || "und"; const g0 = m.get(k) || { lang: k, name: LANGQ(x), n: 0, bytes: 0, keep: false, forcedOnly: true };
        g0.n++; g0.bytes += x.bytes || 0; g0.keep = g0.keep || x.keep; if (!x.forced) g0.forcedOnly = false; m.set(k, g0); });
      return [...m.values()].sort((a, b) => (b.keep - a.keep) || (a.lang === "eng" ? -1 : b.lang === "eng" ? 1 : a.name.localeCompare(b.name)));
    }
    function keptA() { return S.aKeep || new Set((multi() ? langGroups(S.tr.audio).filter((g0) => g0.keep).map((g0) => g0.lang) : S.tr.audio.filter((a) => a.keep).map((a) => a.index))); }
    function keptS() { return S.sKeep || new Set((multi() ? langGroups(S.tr.subs).filter((g0) => g0.keep).map((g0) => g0.lang) : S.tr.subs.filter((x) => x.keep).map((x) => x.index))); }
    function drawTracks() {
      const box = $w(".enc-langs");
      box.hidden = S.preset === "loved";
      if (!S.tr) return;
      const A = keptA(), Sx = keptS();
      const aList = S.tr.audio, sList = S.tr.subs;
      const aKeptItems = multi() ? langGroups(aList).filter((g0) => A.has(g0.lang)) : aList.filter((a) => A.has(a.index));
      const sKeptItems = multi() ? langGroups(sList).filter((g0) => Sx.has(g0.lang)) : sList.filter((x) => Sx.has(x.index));
      const dropA = aList.length - (multi() ? aList.filter((a) => A.has(a.lang)).length : aKeptItems.length);
      const dropS = sList.length - (multi() ? sList.filter((x) => Sx.has(x.lang)).length : sKeptItems.length);
      const names = (arr) => { const u = [...new Set(arr.map((x) => (x.name || LANGQ(x)) + (x.forced && !multi() ? " (forced)" : "")))];
        return u.length > 6 ? `${u.slice(0, 5).join(", ")} + ${u.length - 5} more` : u.join(", "); };
      $w(".enc-langs-sum").innerHTML = `Audio: <b>${escH(names(aKeptItems) || "—")}</b>${dropA ? ` <span class="enc-drop">· ${dropA} removed</span>` : ""} &nbsp;·&nbsp; Subtitles: <b>${escH(names(sKeptItems) || "none")}</b>${dropS ? ` <span class="enc-drop">· ${dropS} removed</span>` : ""}${multi() ? `<br><small>Applies by language to all ${S.sel.size} files.</small>` : ""}`;
      $w(".enc-langs-body").hidden = !S.langsOpen;
      $w(".enc-langs-more").textContent = S.langsOpen ? "Done ▾" : "Change ▸";
      $w(".enc-langs-more").setAttribute("aria-expanded", String(S.langsOpen));
      if (!S.langsOpen) return;
      const row = (kind, key, on, title, sub, bytes) => `<label class="enc-lrow ${on ? "" : "off"}"><input type="checkbox" data-k="${kind}" value="${escH(String(key))}" ${on ? "checked" : ""}>
        <span class="enc-lrow-t"><b>${escH(title)}</b>${sub ? `<small>${escH(sub)}</small>` : ""}</span><span class="enc-lrow-s">${bytes ? GB(bytes) : ""}</span></label>`;
      if (multi()) {
        $w(".enc-langs-audio").innerHTML = langGroups(aList).map((g0) => row("a", g0.lang, A.has(g0.lang), g0.name, `${g0.n} track${g0.n > 1 ? "s" : ""} in the first file`, g0.bytes)).join("");
        $w(".enc-langs-subs").innerHTML = langGroups(sList).map((g0) => row("s", g0.lang, Sx.has(g0.lang), g0.name, `${g0.n} track${g0.n > 1 ? "s" : ""}${g0.forcedOnly ? " · forced only" : ""}`, g0.bytes)).join("") || `<p class="enc-muted">No subtitles in this file.</p>`;
      } else {
        $w(".enc-langs-audio").innerHTML = aList.map((a) => row("a", a.index, A.has(a.index), `${LANGQ(a)} · ${a.label}`, [a.title, a.commentary ? "Commentary" : "", a.default ? "Default" : ""].filter(Boolean).join(" · "), a.bytes)).join("");
        $w(".enc-langs-subs").innerHTML = sList.map((x) => row("s", x.index, Sx.has(x.index), LANGQ(x) + (x.forced ? " (forced)" : x.sdh ? " (SDH)" : ""), [x.format, x.title].filter(Boolean).join(" · "), x.bytes)).join("") || `<p class="enc-muted">No subtitles in this file.</p>`;
      }
      const atts = S.tr.attachments || [];
      const assLeft = multi() ? true : sList.some((x) => Sx.has(x.index) && /^(ass|ssa)$/i.test(x.codec || ""));
      $w(".enc-langs-fonts").textContent = atts.length ? (assLeft ? `${atts.length} font${atts.length > 1 ? "s" : ""} kept — the styled subtitles need them.` : `${atts.length} font${atts.length > 1 ? "s" : ""} removed — no styled subtitles left (${GB(atts.reduce((a, b) => a + (b.bytes || 0), 0))}).`) : "";
      $$w(".enc-lrow input").forEach((c) => (c.onchange = () => {
        const isA = c.dataset.k === "a", set = new Set(isA ? keptA() : keptS());
        const key = multi() ? c.value : +c.value;
        if (c.checked) set.add(key); else set.delete(key);
        if (isA && !set.size) { c.checked = true; say("Keep at least one audio track"); return; }
        if (isA) S.aKeep = set; else S.sKeep = set;
        drawTracks(); changed();
      }));
    }
    $w(".enc-langs-more").onclick = () => { S.langsOpen = !S.langsOpen; drawTracks(); };
    $$w(".enc-langs-quick button").forEach((b) => (b.onclick = () => {
      S.rules = b.dataset.q === "all" ? { audio: "all", sub: "all" } : { audio: "smart", sub: "english" };
      $$w(".enc-langs-quick button").forEach((x) => x.classList.toggle("on", x === b));
      loadTracks();
    }));
    const settings = () => {
      const st = { video: S.video, hdr: S.sdr ? "sdr" : "keep", audio: S.audio, keepOriginalAudio: S.keepOrig };
      if (S.rules) { st.audioRule = S.rules.audio; st.subRule = S.rules.sub; }
      if (S.tr && S.aKeep) {
        if (multi()) st.audioLangs = [...S.aKeep];
        else st.audioTracks = S.tr.audio.map((a) => ({ index: a.index, action: S.aKeep.has(a.index) ? (S.audio === "keep" ? "keep" : "convert") : "drop" }));
      }
      if (S.tr && S.sKeep) {
        if (multi()) st.subLangs = [...S.sKeep];
        else st.subTracks = S.tr.subs.map((x) => ({ index: x.index, action: S.sKeep.has(x.index) ? "keep" : "drop" }));
      }
      return st;
    };
    const body = () => ({ ids: [...S.sel], titleId: t.id, preset: S.preset === "custom" ? "custom" : S.preset, settings: settings() });
    const sig = () => JSON.stringify(body());
    let estTimer = 0, estSeq = 0;
    function changed() {
      S.est = null; $w(".enc-go").disabled = true;
      clearTimeout(estTimer);
      const ids = [...S.sel];
      const box = $w(".enc-est");
      if (!ids.length) { box.innerHTML = `<p class="enc-muted">Pick at least one episode.</p>`; return; }
      if (S.preset === "loved") { box.innerHTML = `<div class="enc-est-noop">${ico("check")}<span>Loved — the file stays exactly as it is. Nothing to do.</span></div>`; drawTracks(); return; }
      if (multi() !== S.multiWas) { S.multiWas = multi(); S.aKeep = null; S.sKeep = null; drawTracks(); }
      if (S.tr && S.tr.id !== ids[0] && !S.loadingTr) { S.loadingTr = true; loadTracks().finally(() => (S.loadingTr = false)); return; }
      const quick = S.video === "keep";
      box.innerHTML = `<div class="enc-est-loading"><span class="enc-spin"></span><span>${quick ? "Working out the savings…" : "Estimating — test-encoding a few short samples…"}</span></div>`;
      estTimer = setTimeout(runEstimate, 500);
    }
    /** estimate one file: POST starts (or returns cached), then poll GET ?key= until done */
    async function estimateOne(id, my, onProg) {
      let j = await api("POST", "/api/encode/estimate", { id, preset: S.preset === "custom" ? undefined : S.preset, settings: settings() });
      const t0 = Date.now();
      while (j.status === "running" || (!j.result && !j.error && j.key && j.status !== "error" && j.status !== "done")) {
        if (my !== estSeq || !w.isConnected) throw Object.assign(new Error("stale"), { stale: true });
        onProg(num(j.progress) || 0);
        if (Date.now() - t0 > 6 * 60 * 1000) throw new Error("The estimate is taking too long — try again later");
        await new Promise((r) => setTimeout(r, 1300));
        j = await api("GET", `/api/encode/estimate?key=${encodeURIComponent(j.key)}`);
      }
      if (j.status === "error" || j.error) throw new Error(j.error || "Couldn't estimate this file");
      return normResult(j.result || j);
    }
    async function runEstimate() {
      const my = ++estSeq, s = sig();
      const ids = [...S.sel];
      // sample at most 3 files (first / middle / last) and scale by the others' sizes
      const pick = ids.length <= 3 ? ids : [ids[0], ids[Math.floor(ids.length / 2)], ids[ids.length - 1]];
      const box = $w(".enc-est");
      const prog = new Array(pick.length).fill(0);
      const show = () => { if (my === estSeq && w.isConnected && box.querySelector(".enc-est-loading span:last-child")) box.querySelector(".enc-est-loading span:last-child").textContent = `Estimating — test-encoding short samples… ${Math.round(prog.reduce((a, b) => a + b, 0) / pick.length)}%${pick.length > 1 ? ` (${pick.length} of ${ids.length} files sampled)` : ""}`; };
      try {
        const res = await Promise.all(pick.map((id, i) => estimateOne(id, my, (p) => { prog[i] = p; show(); })));
        if (my !== estSeq || !w.isConnected) return;
        const sum = (f) => res.reduce((a, r) => a + (r[f] || 0), 0);
        let cur = sum("cur"), est = sum("est");
        const times = { background: 0, balanced: 0, full: 0 };
        MODES.forEach((m) => (times[m.k] = res.reduce((a, r) => a + (r.times[m.k] || 0), 0)));
        let upload = res.some((r) => r.upload != null) ? sum("upload") : null;
        const notes = [...new Set(res.flatMap((r) => r.notes))];
        if (ids.length > pick.length) {
          const mi = g("mediaInfo");
          const sizes = mi ? await Promise.all(ids.map((id) => mi(id).then((x) => x?.size ?? null).catch(() => null))) : [];
          const known = sizes.filter((x) => x != null);
          const total = known.length === ids.length ? known.reduce((a, b) => a + b, 0) : (cur / pick.length) * ids.length;
          const k = cur ? total / cur : ids.length / pick.length;
          est *= k; MODES.forEach((m) => (times[m.k] *= k)); if (upload != null) upload *= k; cur = total;
          notes.unshift(`Based on ${pick.length} of ${ids.length} files — the rest are scaled by size.`);
        }
        if (my !== estSeq || !w.isConnected) return;
        const qs = res.map((r) => r.quality).filter((x) => x != null);
        const kSplit = ids.length > pick.length && cur ? cur / res.reduce((a, r) => a + (r.cur || 0), 0) : 1;
        S.est = { split: sumSplits(res.map((r) => r.split), kSplit), lossless: res.every((r) => r.lossless),
          cur, est, saved: cur - est, savedPct: cur ? ((cur - est) / cur) * 100 : null, times, upload,
          quality: qs.length ? Math.min(...qs) : null, qualityLabel: res.find((r) => r.qualityLabel)?.qualityLabel || "",
          needBytes: Math.max(...res.map((r) => r.needBytes || 0)) || null, freeBytes: res.find((r) => r.freeBytes != null)?.freeBytes ?? null,
          enough: res.every((r) => r.enough), notes,
        };
        S.estFor = s; drawEst();
      } catch (e) {
        if (e.stale || my !== estSeq || !w.isConnected) return;
        if (/nothing to change|wouldn't change/i.test(e.message)) { box.innerHTML = `<div class="enc-est-noop">${ico("check")}<span>${S.video === "keep" && S.audio === "keep" ? "Already tidy — this file only has the tracks you're keeping." : escH(e.message)}</span></div>`; return; }
        box.innerHTML = `<div class="enc-est-err">${escH(e.message)}${e.old ? "" : ` <button class="small-btn enc-retry">Try again</button>`}</div>`;
        $w(".enc-retry")?.addEventListener("click", changed);
      }
    }
    function drawEst() {
      const e = S.est, box = $w(".enc-est"); if (!e || !box) return;
      const lowDisk = !e.enough || (e.needBytes != null && e.freeBytes != null && e.needBytes > e.freeBytes);
      box.innerHTML = `
        <div class="enc-est-grid">
          <div class="enc-est-size"><div class="enc-est-k">Size</div>
            <div class="enc-est-v"><span class="enc-old">${GB(e.cur)}</span><span class="enc-arrow">→</span><b>${GB(e.est)}</b></div>
            <div class="enc-est-save">${e.saved > 0 ? `Saves <b>${GB(e.saved)}</b>${e.savedPct != null ? ` (${Math.round(e.savedPct)}%)` : ""}` : `Gets bigger by ${GB(-e.saved)} — try a smaller option`}</div></div>
          <div class="enc-est-time"><div class="enc-est-k">Time</div>
            ${MODES.map((m) => `<div class="enc-t ${m.k === S.mode ? "on" : ""}"><span>${m.name}</span><b>${dur(e.times[m.k] || null)}</b></div>`).join("")}
            ${e.upload ? `<div class="enc-t"><span>+ upload to Drive</span><b>~${dur(e.upload)}</b></div>` : ""}</div>
          ${e.quality != null ? `<div class="enc-est-q"><div class="enc-est-k">Quality kept</div><div class="enc-q"><b>${Math.round(e.quality)}</b><small>/100</small></div>
            <div class="enc-qbar"><i style="width:${Math.max(0, Math.min(100, e.quality))}%"></i></div><small class="enc-muted">${escH(e.qualityLabel || (e.quality >= 93 ? "Visually identical" : e.quality >= 85 ? "Very good" : "Noticeably softer"))}</small></div>`
            : S.video === "keep" ? `<div class="enc-est-q"><div class="enc-est-k">Picture</div><div class="enc-q"><b>Untouched</b></div><small class="enc-muted">Copied bit-for-bit</small></div>` : ""}
        </div>
        ${splitLine(e.split)}
        ${e.needBytes != null ? `<div class="enc-disk ${lowDisk ? "bad" : ""}">Needs ${GB(e.needBytes)} free space while working${e.freeBytes != null ? ` · ${GB(e.freeBytes)} free on your Mac` : ""}${lowDisk ? " — not enough space" : ""}</div>` : ""}
        ${e.notes.length ? `<ul class="enc-notes">${e.notes.map((n) => `<li>${escH(n)}</li>`).join("")}</ul>` : ""}`;
      $w(".enc-go").disabled = lowDisk || !(e.saved > 0);
    }
    $w(".enc-go").onclick = async () => {
      if (!S.est || S.estFor !== sig()) return;
      const go = $w(".enc-go"); go.disabled = true; go.textContent = "Adding…";
      try {
        const r = await api("POST", "/api/encode/queue", { ...body(), mode: S.mode });
        const nAdded = (r.jobs || []).length, nSkip = (r.skipped || []).length;
        say(nAdded > 1 ? `Added ${nAdded} files to the encoding queue${nSkip ? ` (${nSkip} already tidy)` : ""}` : `Added to the encoding queue${nSkip ? ` (${nSkip} already tidy)` : ""}`);
        close(); startPolling(true);
      } catch (e) { say(e.message); go.disabled = false; go.textContent = "Add to queue"; }
    };
    // caps: tell the user up front if encoding can't run on this Mac
    api("GET", "/api/encode/caps").then((c) => {
      if (c && c.available === false && w.isConnected) $w(".enc-est").innerHTML = `<div class="enc-est-err">${escH(c.reason || "Encoding isn't available on this Mac.")}</div>`;
    }).catch(() => {});
    S.multiWas = multi();
    syncChoices(); changed(); loadTracks();
  }

  /* ------------------------------------------------------------ queue polling (shared by page + nav ring) */
  let Q = null, pollT = 0, pollBusy = false;
  const listeners = new Set();
  async function pollOnce() {
    if (ENC_OK === false) { listeners.forEach((f) => f(null, { message: "This Nimbus server doesn't support shrinking yet — update Nimbus.", old: true })); return; }
    if (pollBusy || !isHost()) return;
    pollBusy = true;
    try { Q = normQueue(await api("GET", "/api/encode/queue")); listeners.forEach((f) => f(Q)); }
    catch (e) { if (e.old) listeners.forEach((f) => f(null, e)); }
    finally { pollBusy = false; }
  }
  function startPolling(now) {
    clearTimeout(pollT);
    const tick = async () => {
      await pollOnce();
      const onPage = location.hash.startsWith("#/encoding");
      const active = Q && (Q.current || Q.queue.length);
      const ms = document.hidden ? 30000 : onPage ? 2000 : active ? 6000 : 60000;
      if (ENC_OK !== false) pollT = setTimeout(tick, ms);
    };
    if (now) tick(); else pollT = setTimeout(tick, 400);
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden && isHost()) startPolling(true); });
  addEventListener("hashchange", () => { if (location.hash.startsWith("#/encoding")) startPolling(true); });

  async function control(action, extra) {
    try {
      const j = await api("POST", "/api/encode/control", { action, ...extra });
      if (j && (j.jobs || j.running !== undefined)) { Q = normQueue(j); listeners.forEach((f) => f(Q)); } else await pollOnce();
    } catch (e) { say(e.message); }
  }

  /* ------------------------------------------------------------ Encoding page */
  function renderPage(app) {
    if (!isHost()) { location.hash = "#/"; return; }
    const page = document.createElement("div");
    page.className = "enc-page";
    page.innerHTML = `<div class="enc-page-head"><div><h1>Encoding</h1><p class="enc-muted">Shrink files you've watched. Jobs run one after another and survive restarts.</p></div>
        <div class="enc-head-r"><div class="enc-saved"></div><button class="small-btn enc-pauseall" hidden></button></div></div>
      <div class="enc-current"></div>
      <h2 class="enc-h2">Up next</h2><div class="enc-queue"></div>
      <h2 class="enc-h2">History</h2><div class="enc-history"></div>`;
    app.appendChild(page);
    const draw = (q, err) => {
      if (!page.isConnected) { listeners.delete(draw); return; }
      if (err) { page.querySelector(".enc-current").innerHTML = `<div class="enc-empty">${escH(err.message)}</div>`; return; }
      if (!q) return;
      page.querySelector(".enc-saved").innerHTML = q.savedTotal > 0 ? `<span class="enc-muted">Space saved so far</span><b>${GB(q.savedTotal)}</b>` : "";
      const pa = page.querySelector(".enc-pauseall");
      pa.hidden = !(q.current || q.queue.length); pa.textContent = q.paused ? "Resume queue" : "Pause queue";
      pa.onclick = () => control(q.paused ? "resumeAll" : "pauseAll");
      drawCurrent(page.querySelector(".enc-current"), q);
      drawQueue(page.querySelector(".enc-queue"), q);
      drawHistory(page.querySelector(".enc-history"), q);
    };
    listeners.add(draw);
    page.querySelector(".enc-current").innerHTML = `<div class="enc-empty"><span class="enc-spin"></span> Loading…</div>`;
    if (Q) draw(Q);
    startPolling(true);
  }
  function modeButtons(cur) {
    return `<div class="enc-modes">${MODES.map((m) => `<button class="enc-mode ${m.k === cur ? "on" : ""}" data-mode="${m.k}" title="${escH(m.d)}">${m.name}</button>`).join("")}</div>`;
  }
  function drawCurrent(box, q) {
    const j = q.current;
    if (!j) {
      box.innerHTML = q.queue.length ? `<div class="enc-empty">Starting the next job…</div>`
        : `<div class="enc-empty enc-empty-big"><div class="enc-empty-ico">${ico("check")}</div><b>Nothing encoding</b><span>Open any title you have, then press <b>Shrink</b> to make it smaller.</span></div>`;
      return;
    }
    const art = jobArt(j);
    const paused = j.status === "paused" || q.paused;
    const phaseTxt = { verifying: "Checking the new file", uploading: "Uploading to Google Drive", replacing: "Swapping in the new file" }[j.status] || "";
    const sig = `${j.id}|${art}`;
    if (box.dataset.sig !== sig) {
      box.dataset.sig = sig;
      box.innerHTML = `<div class="enc-job-now">
        <div class="enc-art" ${art ? `style="background-image:url('${art.replace(/'/g, "%27")}')"` : ""}></div>
        <div class="enc-now-info">
          <div class="enc-now-title"></div><div class="enc-now-sub"></div>
          <div class="enc-bar"><i></i></div>
          <div class="enc-now-stats"></div>
          <div class="enc-now-ctrl"><div class="enc-mode-slot"></div>
            <div class="enc-now-btns"><button class="small-btn enc-pp"></button><button class="small-btn enc-stop">Cancel</button></div></div>
        </div></div>`;
      box.querySelector(".enc-stop").onclick = () => { if (confirm("Cancel this job? Finished chunks are thrown away; your original file isn't touched.")) control("cancel", { jobId: j.id }); };
    }
    box.querySelector(".enc-now-title").textContent = j.title || j.name;
    box.querySelector(".enc-now-sub").textContent = [j.ep, j.summary].filter(Boolean).join(" · ") || j.name;
    box.querySelector(".enc-bar i").style.width = `${j.progress}%`;
    box.querySelector(".enc-bar").classList.toggle("paused", paused);
    box.querySelector(".enc-now-stats").innerHTML = [
      `<b>${Math.floor(j.progress)}%</b>`,
      j.chunks ? `chunk ${Math.min(j.chunks, (j.chunk ?? 0) + (paused ? 0 : 1))} of ${j.chunks}` : "",
      j.fps != null && !paused ? `${j.fps.toFixed(j.fps < 10 ? 1 : 0)} fps` : "",
      paused ? escH(j.reason || (q.paused ? "Queue paused" : "Paused")) : phaseTxt || (j.eta != null ? `about ${dur(j.eta)} left` : ""),
      j.cur != null && j.est != null ? `${GB(j.cur)} → ~${GB(j.est)}` : "",
    ].filter(Boolean).join('<span class="enc-dot">·</span>');
    const pp = box.querySelector(".enc-pp");
    pp.textContent = paused ? "Resume" : "Pause";
    pp.onclick = () => (q.paused ? control("resumeAll") : control(paused ? "resume" : "pause", { jobId: j.id }));
    const slot = box.querySelector(".enc-mode-slot");
    const mode = j.mode || q.mode;
    if (slot.dataset.m !== mode) { slot.dataset.m = mode; slot.innerHTML = modeButtons(mode); slot.querySelectorAll("[data-mode]").forEach((b) => (b.onclick = () => control("mode", { mode: b.dataset.mode }))); }
  }
  function drawQueue(box, q) {
    if (!q.queue.length) { box.innerHTML = `<p class="enc-muted enc-pad">Nothing waiting.</p>`; return; }
    box.innerHTML = q.queue.map((j, i) => `<div class="enc-row" draggable="true" data-id="${escH(j.id)}">
        <span class="enc-grip" title="Drag to reorder">⋮⋮</span>
        <div class="enc-row-main"><b>${escH(j.title || j.name)}</b><small>${escH([j.ep, j.summary, j.cur != null && j.est != null ? `${GB(j.cur)} → ~${GB(j.est)}` : "", j.status === "paused" ? "paused" : ""].filter(Boolean).join(" · "))}</small></div>
        <div class="enc-row-btns">
          <button class="icon-sm" data-mv="up" title="Move up" ${i === 0 ? "disabled" : ""}>↑</button>
          <button class="icon-sm" data-mv="down" title="Move down" ${i === q.queue.length - 1 ? "disabled" : ""}>↓</button>
          <button class="icon-sm" data-rm title="Remove from the queue">✕</button></div></div>`).join("");
    box.querySelectorAll(".enc-row").forEach((row) => {
      const id = row.dataset.id;
      const idx = q.queue.findIndex((x) => x.id === id);
      row.querySelector('[data-mv="up"]').onclick = () => control("move", { jobId: id, to: Math.max(0, idx - 1) });
      row.querySelector('[data-mv="down"]').onclick = () => control("move", { jobId: id, to: idx + 1 });
      row.querySelector("[data-rm]").onclick = () => control("cancel", { jobId: id });
      row.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/plain", id); row.classList.add("dragging"); });
      row.addEventListener("dragend", () => row.classList.remove("dragging"));
      row.addEventListener("dragover", (e) => { e.preventDefault(); row.classList.add("drop"); });
      row.addEventListener("dragleave", () => row.classList.remove("drop"));
      row.addEventListener("drop", (e) => {
        e.preventDefault(); row.classList.remove("drop");
        const from = e.dataTransfer.getData("text/plain"); if (!from || from === id) return;
        const to = q.queue.findIndex((x) => x.id === id);
        control("move", { jobId: from, to });
      });
    });
  }
  function drawHistory(box, q) {
    if (!q.history.length) { box.innerHTML = `<p class="enc-muted enc-pad">Finished jobs show up here.</p>`; return; }
    box.innerHTML = q.history.slice(0, 50).map((j) => {
      const ok = j.status === "done";
      const saved = j.saved ?? (j.cur != null && j.final != null ? j.cur - j.final : null);
      return `<div class="enc-row enc-hist ${ok ? "ok" : "bad"}" data-id="${escH(j.id)}">
        <span class="enc-st">${ok ? ico("check") || "✓" : "!"}</span>
        <div class="enc-row-main"><b>${escH(j.title || j.name)}</b><small>${escH([j.ep, j.summary,
          ok && saved != null ? `saved ${GB(saved)}${j.cur ? ` (${Math.round((saved / j.cur) * 100)}%)` : ""}` : "",
          !ok ? (j.status === "cancelled" ? "Cancelled" : j.error || "Failed") : ""].filter(Boolean).join(" · "))}</small></div>
        <div class="enc-row-btns"><button class="small-btn" data-log>View log</button>${!ok ? `<button class="small-btn" data-retry>Retry</button>` : ""}<button class="icon-sm" data-rmh title="Remove from history">✕</button></div></div>`;
    }).join("") + `<div class="enc-hist-foot"><button class="small-btn" data-clear>Clear history</button></div>`;
    box.querySelectorAll("[data-log]").forEach((b) => (b.onclick = () => { const id = b.closest(".enc-row").dataset.id; const j = q.history.find((x) => x.id === id); showLog(j); }));
    box.querySelectorAll("[data-retry]").forEach((b) => (b.onclick = async () => {
      const j = q.history.find((x) => x.id === b.closest(".enc-row").dataset.id); if (!j) return;
      try { await api("POST", "/api/encode/queue", { id: j.video, preset: j.preset || undefined, settings: j.settings || undefined }); say("Added back to the queue"); pollOnce(); } catch (e) { say(e.message); }
    }));
    box.querySelectorAll("[data-rmh]").forEach((b) => (b.onclick = () => control("remove", { jobId: b.closest(".enc-row").dataset.id })));
    box.querySelector("[data-clear]").onclick = async () => { for (const j of q.history) await api("POST", "/api/encode/control", { action: "remove", jobId: j.id }).catch(() => {}); pollOnce(); };
  }
  function showLog(j) {
    document.querySelector(".enc-log-wrap")?.remove();
    const w = document.createElement("div");
    w.className = "enc-wrap enc-log-wrap";
    w.innerHTML = `<div class="enc-sheet enc-log"><div class="enc-head"><div><h3>Log</h3><p>${escH(j.title || j.name)}</p></div><button class="round-btn sm enc-close">${ico("x") || "✕"}</button></div>
      <pre class="enc-pre"></pre></div>`;
    const pre = w.querySelector(".enc-pre");
    pre.textContent = "Loading…";
    fetch(`/api/encode/log?job=${encodeURIComponent(j.id)}`, { cache: "no-store" }).then((r) => (r.ok ? r.text() : Promise.reject(new Error(`(${r.status})`))))
      .then((t) => (pre.textContent = t || "(empty log)")).catch((e) => (pre.textContent = j.log ? String(j.log) : `Couldn't load the log ${e.message}`));
    document.body.appendChild(w);
    requestAnimationFrame(() => w.classList.add("open"));
    const close = () => { w.classList.remove("open"); setTimeout(() => w.remove(), 200); };
    w.querySelector(".enc-close").onclick = close;
    w.addEventListener("mousedown", (e) => { if (e.target === w) close(); });
  }

  /* ------------------------------------------------------------ nav progress ring (host only) */
  function mountNav() {
    if (document.querySelector(".enc-nav")) return;
    const right = document.querySelector("#nav .nav-right"); if (!right) return;
    const a = document.createElement("a");
    a.className = "enc-nav"; a.href = "#/encoding"; a.hidden = true; a.title = "Encoding";
    a.innerHTML = `<svg viewBox="0 0 36 36" class="enc-ring"><circle cx="18" cy="18" r="15" class="bg"/><circle cx="18" cy="18" r="15" class="fg" pathLength="100" stroke-dasharray="0 100"/></svg>
      <svg viewBox="0 0 24 24" class="enc-nav-ico"><path d="M12 4v10M8 10l4 4 4-4M5 19h14"/></svg>`;
    right.insertBefore(a, right.querySelector(".add-btn") || right.firstChild);
    listeners.add((q) => {
      if (!q) { a.hidden = true; return; }
      const j = q.current;
      const active = !!(j || q.queue.length);
      a.hidden = !active && !location.hash.startsWith("#/encoding");
      const p = j ? j.progress : 0;
      a.querySelector(".fg").setAttribute("stroke-dasharray", `${p.toFixed(1)} 100`);
      a.classList.toggle("paused", !!(j && (j.status === "paused" || q.paused)));
      a.title = j ? `Encoding ${j.title || j.name} — ${Math.floor(p)}%${q.queue.length ? ` · ${q.queue.length} waiting` : ""}` : q.queue.length ? `${q.queue.length} waiting to encode` : "Encoding";
    });
  }
  function boot() {
    if (!isHost()) return;
    mountNav();
    startPolling(false);
  }
  // CAN_MANAGE is known after /api/status → body.can-manage; react when it appears
  new MutationObserver(() => { if (isHost() && !document.querySelector(".enc-nav")) boot(); }).observe(document.body, { attributes: true, attributeFilter: ["class"] });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();

  /* ------------------------------------------------------------ Settings → Shrinking: which tracks to keep (host-wide) */
  async function mountDefaults(body) {
    if (!isHost() || !body || body.querySelector(".enc-defaults")) return;
    const sec = document.createElement("section");
    sec.className = "enc-defaults set-card";
    sec.innerHTML = `<h3>Shrinking · languages &amp; subtitles</h3><p class="enc-muted">What Shrink keeps by default. You can still change it for each title.</p><div class="enc-def-body enc-muted">Loading…</div>`;
    body.appendChild(sec);
    let d;
    try { d = await api("GET", "/api/encode/defaults"); } catch (e) { sec.querySelector(".enc-def-body").textContent = e.old ? "Update Nimbus to use this." : e.message; return; }
    const AR = [["smart", "English + original language", "Japanese anime keeps Japanese and English; English films keep English."], ["all", "Every language", "Nothing removed."], ["primary", "Main track only", "Just the default audio track."]];
    const SR = [["english", "English only", "Full, SDH and forced English tracks."], ["smart", "English + forced", "Also forced tracks in the kept audio languages."], ["all", "All subtitles", "Nothing removed."], ["none", "No subtitles", "Remove every built-in subtitle."]];
    const radio = (name, opts, cur) => opts.map(([k, n, h]) => `<label class="enc-opt"><input type="radio" name="${name}" value="${k}" ${k === cur ? "checked" : ""}><span><b>${n}</b><small>${escH(h)}</small></span></label>`).join("");
    const b = sec.querySelector(".enc-def-body");
    b.classList.remove("enc-muted");
    b.innerHTML = `<div class="enc-def-cols"><div><h5>Audio</h5><div class="enc-opts">${radio("encdefa", AR, d.audioRule)}</div>
        <label class="enc-toggle"><input type="checkbox" class="enc-def-comm" ${d.keepCommentary ? "checked" : ""}><span>Keep commentary tracks</span></label>
        <label class="enc-field"><span>Also keep these audio languages</span><input type="text" class="enc-def-xa" placeholder="e.g. fr, de" value="${escH((d.extraAudioLangs || []).join(", "))}"></label></div>
      <div><h5>Subtitles</h5><div class="enc-opts">${radio("encdefs", SR, d.subRule)}</div>
        <label class="enc-toggle"><input type="checkbox" class="enc-def-forced" ${d.keepForced ? "checked" : ""}><span>Always keep forced subtitles (signs &amp; foreign lines)</span></label>
        <label class="enc-field"><span>Also keep these subtitle languages</span><input type="text" class="enc-def-xs" placeholder="e.g. es" value="${escH((d.extraSubLangs || []).join(", "))}"></label></div></div>
      <div class="enc-def-foot"><button class="btn btn-white enc-def-save">Save</button><span class="enc-muted enc-def-msg"></span></div>`;
    const codes = (v) => v.split(/[,\s]+/).map((x) => x.trim()).filter(Boolean);
    b.querySelector(".enc-def-save").onclick = async () => {
      const msg = b.querySelector(".enc-def-msg");
      try {
        const r = await api("POST", "/api/encode/defaults", {
          audioRule: b.querySelector('input[name="encdefa"]:checked')?.value, subRule: b.querySelector('input[name="encdefs"]:checked')?.value,
          keepCommentary: b.querySelector(".enc-def-comm").checked, keepForced: b.querySelector(".enc-def-forced").checked,
          extraAudioLangs: codes(b.querySelector(".enc-def-xa").value), extraSubLangs: codes(b.querySelector(".enc-def-xs").value) });
        b.querySelector(".enc-def-xa").value = (r.extraAudioLangs || []).join(", ");
        b.querySelector(".enc-def-xs").value = (r.extraSubLangs || []).join(", ");
        msg.textContent = "Saved"; setTimeout(() => (msg.textContent = ""), 2000);
      } catch (e) { msg.textContent = e.message; }
    };
  }

  window.NimbusEncode = { openShrink, renderPage, mountDefaults, poll: pollOnce, _norm: { normResult, normQueue, normJob } };
})();
