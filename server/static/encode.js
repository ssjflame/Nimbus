/* Nimbus — "Shrink" (re-encode) sheet, Encoding page (#/encoding) and the nav progress ring.
   Host-only. Talks to the encode engine:
     GET  /api/encode/caps
     POST /api/encode/estimate   {ids, preset, video:{res, sdr}, audio:{mode, keepOriginal}}
     GET  /api/encode/queue      → {current, queue, history, mode, savedBytes}
     POST /api/encode/queue      {ids, preset, video, audio, mode}
     POST /api/encode/control    {action: pause|resume|cancel|remove|move|mode|retry|clear, id?, mode?, dir?|to?}
   Field names are read defensively (norm*) so small server-side naming differences don't break the UI.
   Uses globals from app.js: $, $$, h, esc, I, toast, mediaInfo, qualityBadges, BYID, CAN_MANAGE (read at call time). */
(() => {
  "use strict";
  const g = (name) => { try { return eval(name); } catch { return undefined; } };   // late-bound app.js globals (const/let live in the global lexical scope)
  const escH = (s) => (g("esc") || ((x) => String(x ?? "")))(s);
  const ico = (k) => (g("I") || {})[k] || "";
  const say = (m) => { const t = g("toast"); if (t) t(m); };
  const isHost = () => document.body.classList.contains("can-manage");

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
    { k: "2160", name: "4K", d: "Re-encode at 4K, smaller file. Very slow at best quality." },
    { k: "1080", name: "1080p", d: "Looks great on a laptop and 1080p TVs. About ¾ smaller." },
    { k: "720", name: "720p", d: "For things you won't rewatch soon. Softer on big screens." },
  ];
  const AUDIO = [
    { k: "keep", name: "Keep original", d: "Every bit kept (e.g. TrueHD 7.1 Atmos). Biggest." },
    { k: "transparent71", name: "Transparent 7.1", d: "Sounds identical to the original for almost everyone; drops Atmos height." },
    { k: "streaming51", name: "Streaming 5.1", d: "What Netflix and Disney+ stream — great surround, much smaller." },
    { k: "stereo", name: "Stereo", d: "Ideal for headphones and laptop speakers. Smallest." },
  ];
  const PRESETS = [
    { k: "loved", name: "Loved", d: "Keep everything exactly as it is.", video: "keep", audio: "keep" },
    { k: "fine", name: "Fine", d: "Keep the 4K picture, shrink only the audio.", video: "keep", audio: "transparent71" },
    { k: "mid", name: "Mid", d: "1080p best quality + transparent 7.1 audio.", video: "1080", audio: "transparent71" },
    { k: "archive", name: "Archive", d: "720p + streaming 5.1 for things you won't rewatch for ages.", video: "720", audio: "streaming51" },
    { k: "custom", name: "Custom", d: "Pick picture and sound separately." },
  ];
  const MODES = [
    { k: "background", name: "Background", d: "Quiet & cool — efficiency cores only" },
    { k: "balanced", name: "Balanced", d: "About half your Mac's power" },
    { k: "full", name: "Full speed", d: "Fastest — Mac gets warm" },
  ];
  const presetOf = (k) => PRESETS.find((p) => p.k === k) || PRESETS[2];

  /* ------------------------------------------------------------ normalisers */
  function normEstimate(j) {
    const e = j.estimate || j;
    const cur = num(e.currentBytes ?? e.totalBytes ?? e.sizeBytes ?? e.size ?? e.before);
    const est = num(e.estBytes ?? e.newBytes ?? e.estimatedBytes ?? e.after);
    const saved = num(e.savedBytes ?? e.saving ?? (cur != null && est != null ? cur - est : null));
    const times = e.times || e.eta || e.durations || {};
    const T = (k) => num(times[k] ?? times[k + "Seconds"] ?? e[k + "Seconds"]);
    const notes = [].concat(e.notes || [], e.warnings || []).map((x) => (typeof x === "string" ? x : x?.text || x?.message || "")).filter(Boolean);
    return {
      cur, est, saved, savedPct: num(e.savedPct) ?? (cur && saved != null ? (saved / cur) * 100 : null),
      times: { background: T("background"), balanced: T("balanced"), full: T("full") },
      quality: num(e.quality ?? e.vmaf ?? e.score), needBytes: num(e.needBytes ?? e.diskNeeded ?? e.tempBytes), freeBytes: num(e.freeBytes ?? e.diskFree),
      notes, nothing: !!(e.nothing || e.noop || (est != null && cur != null && Math.abs(cur - est) < 1e6 && !e.sample)),
      items: (e.items || e.files || []).map((i) => ({ id: i.id || i.video, name: i.name || i.title || "", cur: num(i.currentBytes ?? i.sizeBytes ?? i.size), est: num(i.estBytes ?? i.newBytes) })),
    };
  }
  function normJob(j) {
    if (!j) return null;
    if (j._n) return j;
    const status = String(j.status || j.state || "queued").toLowerCase();
    return {
      id: j.id || j.jobId, video: j.video || j.videoId || j.id, titleId: j.titleId || j.title_id || j.libraryId || "",
      name: j.name || j.file || j.title || "", title: j.title || j.titleName || "", ep: j.episodeLabel || j.episode || "",
      status, progress: pct(j.progress ?? j.percent), chunk: num(j.chunk ?? j.chunkIndex ?? j.chunksDone), chunks: num(j.chunks ?? j.chunkCount ?? j.totalChunks),
      fps: num(j.fps ?? j.speedFps), eta: num(j.eta ?? j.etaSeconds ?? j.remaining), cur: num(j.currentBytes ?? j.sizeBytes ?? j.size ?? j.before),
      est: num(j.estBytes ?? j.newBytes), final: num(j.finalBytes ?? j.outBytes ?? j.after), saved: num(j.savedBytes),
      error: j.error || j.message || "", log: j.log || j.logTail || "", preset: j.preset || "", summary: j.summary || j.settingsLabel || "",
      mode: j.mode || "", startedAt: num(j.startedAt), finishedAt: num(j.finishedAt ?? j.doneAt), _n: true,
    };
  }
  function normQueue(j) {
    const all = (j.jobs || []).map(normJob);
    const current = normJob(j.current || j.running) || all.find((x) => x.status === "running" || (x.status === "paused" && x.progress > 0)) || null;
    const queue = (j.queue || j.pending || all.filter((x) => x.status === "queued" || (x.status === "paused" && x !== current))).map(normJob);
    const history = (j.history || j.done || all.filter((x) => /done|failed|error|cancel/.test(x.status))).map(normJob);
    const savedTotal = num(j.savedBytes ?? j.totalSaved ?? j.savedTotalBytes) ?? history.reduce((s, x) => s + (x.status === "done" ? (x.saved ?? (x.cur != null && x.final != null ? x.cur - x.final : 0)) : 0), 0);
    return { current: current && current.id ? current : null, queue: queue.filter((x) => x.id && (!current || x.id !== current.id)), history, mode: j.mode || "background", paused: !!(j.paused || j.globalPaused), savedTotal };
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
    const S = { preset: "mid", video: "1080", sdr: false, audio: "transparent71", keepOrig: false, mode: "background", season: seasons[0], sel: new Set(show ? all.filter((x) => x.season === seasons[0]).map((x) => x.id) : all.map((x) => x.id)), est: null, estFor: "", busy: false };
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
      syncChoices(); changed();
    }));
    $$w('input[name="encv"]').forEach((r) => (r.onchange = () => { S.video = r.value; changed(); }));
    $$w('input[name="enca"]').forEach((r) => (r.onchange = () => { S.audio = r.value; if (S.audio === "keep") S.keepOrig = false; syncChoices(); changed(); }));
    $w(".enc-sdr").onchange = (e) => { S.sdr = e.target.checked; changed(); };
    $w(".enc-keeporig").onchange = (e) => { S.keepOrig = e.target.checked; changed(); };
    $$w(".enc-mode").forEach((b) => (b.onclick = () => { S.mode = b.dataset.m; syncChoices(); drawEst(); }));

    const body = () => ({ ids: [...S.sel], titleId: t.id, preset: S.preset, video: { res: S.video, sdr: S.sdr }, audio: { mode: S.audio, keepOriginal: S.keepOrig } });
    const sig = () => JSON.stringify(body());
    let estTimer = 0, estSeq = 0;
    function changed() {
      S.est = null; $w(".enc-go").disabled = true;
      clearTimeout(estTimer);
      const ids = [...S.sel];
      const box = $w(".enc-est");
      if (!ids.length) { box.innerHTML = `<p class="enc-muted">Pick at least one episode.</p>`; return; }
      if (S.video === "keep" && S.audio === "keep") { box.innerHTML = `<div class="enc-est-noop">${ico("check")}<span>Loved — the file stays exactly as it is. Nothing to do.</span></div>`; return; }
      box.innerHTML = `<div class="enc-est-loading"><span class="enc-spin"></span><span>Estimating — test-encoding a few short samples…</span></div>`;
      estTimer = setTimeout(runEstimate, 500);
    }
    async function runEstimate() {
      const my = ++estSeq, s = sig();
      try {
        const j = await api("POST", "/api/encode/estimate", body());
        if (my !== estSeq || !w.isConnected) return;
        S.est = normEstimate(j); S.estFor = s; drawEst();
      } catch (e) {
        if (my !== estSeq || !w.isConnected) return;
        $w(".enc-est").innerHTML = `<div class="enc-est-err">${escH(e.message)}${e.old ? "" : ` <button class="small-btn enc-retry">Try again</button>`}</div>`;
        $w(".enc-retry")?.addEventListener("click", changed);
      }
    }
    function drawEst() {
      const e = S.est, box = $w(".enc-est"); if (!e || !box) return;
      const lowDisk = e.needBytes != null && e.freeBytes != null && e.needBytes > e.freeBytes;
      box.innerHTML = `
        <div class="enc-est-grid">
          <div class="enc-est-size"><div class="enc-est-k">Size</div>
            <div class="enc-est-v"><span class="enc-old">${GB(e.cur)}</span><span class="enc-arrow">→</span><b>${GB(e.est)}</b></div>
            <div class="enc-est-save">${e.saved != null && e.saved > 0 ? `Saves <b>${GB(e.saved)}</b>${e.savedPct != null ? ` (${Math.round(e.savedPct)}%)` : ""}` : e.saved != null && e.saved < 0 ? `Gets bigger by ${GB(-e.saved)} — try a smaller option` : ""}</div></div>
          <div class="enc-est-time"><div class="enc-est-k">Time</div>
            ${MODES.map((m) => `<div class="enc-t ${m.k === S.mode ? "on" : ""}"><span>${m.name}</span><b>${dur(e.times[m.k])}</b></div>`).join("")}</div>
          ${e.quality != null ? `<div class="enc-est-q"><div class="enc-est-k">Quality kept</div><div class="enc-q"><b>${Math.round(e.quality)}</b><small>/100</small></div>
            <div class="enc-qbar"><i style="width:${Math.max(0, Math.min(100, e.quality))}%"></i></div><small class="enc-muted">${e.quality >= 93 ? "Practically identical" : e.quality >= 85 ? "Very close to the original" : "Noticeably softer"}</small></div>` : ""}
        </div>
        ${e.needBytes != null ? `<div class="enc-disk ${lowDisk ? "bad" : ""}">Needs ${GB(e.needBytes)} free space while working${e.freeBytes != null ? ` · ${GB(e.freeBytes)} free on your Mac` : ""}${lowDisk ? " — not enough space" : ""}</div>` : ""}
        ${e.notes.length ? `<ul class="enc-notes">${e.notes.map((n) => `<li>${escH(n)}</li>`).join("")}</ul>` : ""}`;
      $w(".enc-go").disabled = lowDisk || (e.saved != null && e.saved <= 0 && !(S.video === "keep" && S.audio !== "keep"));
    }
    $w(".enc-go").onclick = async () => {
      if (!S.est || S.estFor !== sig()) return;
      const go = $w(".enc-go"); go.disabled = true; go.textContent = "Adding…";
      try {
        await api("POST", "/api/encode/queue", { ...body(), mode: S.mode });
        say(S.sel.size > 1 ? `Added ${S.sel.size} files to the encoding queue` : "Added to the encoding queue");
        close(); startPolling(true);
      } catch (e) { say(e.message); go.disabled = false; go.textContent = "Add to queue"; }
    };
    syncChoices(); changed();
  }

  /* ------------------------------------------------------------ queue polling (shared by page + nav ring) */
  let Q = null, pollT = 0, pollBusy = false;
  const listeners = new Set();
  async function pollOnce() {
    if (pollBusy || ENC_OK === false || !isHost()) return;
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
    try { await api("POST", "/api/encode/control", { action, ...extra }); await pollOnce(); }
    catch (e) { say(e.message); }
  }

  /* ------------------------------------------------------------ Encoding page */
  function renderPage(app) {
    if (!isHost()) { location.hash = "#/"; return; }
    const page = document.createElement("div");
    page.className = "enc-page";
    page.innerHTML = `<div class="enc-page-head"><div><h1>Encoding</h1><p class="enc-muted">Shrink files you've watched. Jobs run one after another and survive restarts.</p></div>
        <div class="enc-saved"></div></div>
      <div class="enc-current"></div>
      <h2 class="enc-h2">Up next</h2><div class="enc-queue"></div>
      <h2 class="enc-h2">History</h2><div class="enc-history"></div>`;
    app.appendChild(page);
    const draw = (q, err) => {
      if (!page.isConnected) { listeners.delete(draw); return; }
      if (err) { page.querySelector(".enc-current").innerHTML = `<div class="enc-empty">${escH(err.message)}</div>`; return; }
      if (!q) return;
      page.querySelector(".enc-saved").innerHTML = q.savedTotal > 0 ? `<span class="enc-muted">Space saved so far</span><b>${GB(q.savedTotal)}</b>` : "";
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
      box.querySelector(".enc-stop").onclick = () => { if (confirm("Cancel this job? Finished chunks are thrown away; your original file isn't touched.")) control("cancel", { id: j.id }); };
    }
    box.querySelector(".enc-now-title").textContent = j.title || j.name;
    box.querySelector(".enc-now-sub").textContent = [j.ep, j.summary].filter(Boolean).join(" · ") || j.name;
    box.querySelector(".enc-bar i").style.width = `${j.progress}%`;
    box.querySelector(".enc-bar").classList.toggle("paused", paused);
    box.querySelector(".enc-now-stats").innerHTML = [
      `<b>${Math.floor(j.progress)}%</b>`,
      j.chunks ? `chunk ${Math.min(j.chunks, (j.chunk ?? 0) + (paused ? 0 : 1))} of ${j.chunks}` : "",
      j.fps != null && !paused ? `${j.fps.toFixed(j.fps < 10 ? 1 : 0)} fps` : "",
      paused ? "Paused" : j.eta != null ? `about ${dur(j.eta)} left` : "",
      j.cur != null && j.est != null ? `${GB(j.cur)} → ~${GB(j.est)}` : "",
    ].filter(Boolean).join('<span class="enc-dot">·</span>');
    const pp = box.querySelector(".enc-pp");
    pp.textContent = paused ? "Resume" : "Pause";
    pp.onclick = () => control(paused ? "resume" : "pause", { id: j.id });
    const slot = box.querySelector(".enc-mode-slot");
    const mode = j.mode || q.mode;
    if (slot.dataset.m !== mode) { slot.dataset.m = mode; slot.innerHTML = modeButtons(mode); slot.querySelectorAll("[data-mode]").forEach((b) => (b.onclick = () => control("mode", { mode: b.dataset.mode, id: j.id }))); }
  }
  function drawQueue(box, q) {
    if (!q.queue.length) { box.innerHTML = `<p class="enc-muted enc-pad">Nothing waiting.</p>`; return; }
    box.innerHTML = q.queue.map((j, i) => `<div class="enc-row" draggable="true" data-id="${escH(j.id)}">
        <span class="enc-grip" title="Drag to reorder">⋮⋮</span>
        <div class="enc-row-main"><b>${escH(j.title || j.name)}</b><small>${escH([j.ep, j.summary, j.cur != null && j.est != null ? `${GB(j.cur)} → ~${GB(j.est)}` : "", j.status === "paused" ? "paused" : ""].filter(Boolean).join(" · "))}</small></div>
        <div class="enc-row-btns">
          <button class="icon-sm" data-mv="up" title="Move up" ${i === 0 ? "disabled" : ""}>↑</button>
          <button class="icon-sm" data-mv="down" title="Move down" ${i === q.queue.length - 1 ? "disabled" : ""}>↓</button>
          <button class="icon-sm" data-rm title="Remove from queue">✕</button></div></div>`).join("");
    box.querySelectorAll(".enc-row").forEach((row) => {
      const id = row.dataset.id;
      row.querySelector('[data-mv="up"]').onclick = () => control("move", { id, dir: "up" });
      row.querySelector('[data-mv="down"]').onclick = () => control("move", { id, dir: "down" });
      row.querySelector("[data-rm]").onclick = () => control("remove", { id });
      row.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/plain", id); row.classList.add("dragging"); });
      row.addEventListener("dragend", () => row.classList.remove("dragging"));
      row.addEventListener("dragover", (e) => { e.preventDefault(); row.classList.add("drop"); });
      row.addEventListener("dragleave", () => row.classList.remove("drop"));
      row.addEventListener("drop", (e) => {
        e.preventDefault(); row.classList.remove("drop");
        const from = e.dataTransfer.getData("text/plain"); if (!from || from === id) return;
        const to = q.queue.findIndex((x) => x.id === id);
        control("move", { id: from, to });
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
        <div class="enc-row-btns">${j.log ? `<button class="small-btn" data-log>View log</button>` : ""}${!ok && j.status !== "cancelled" ? `<button class="small-btn" data-retry>Retry</button>` : ""}</div></div>`;
    }).join("") + `<div class="enc-hist-foot"><button class="small-btn" data-clear>Clear history</button></div>`;
    box.querySelectorAll("[data-log]").forEach((b) => (b.onclick = () => { const id = b.closest(".enc-row").dataset.id; const j = q.history.find((x) => x.id === id); showLog(j); }));
    box.querySelectorAll("[data-retry]").forEach((b) => (b.onclick = () => control("retry", { id: b.closest(".enc-row").dataset.id })));
    box.querySelector("[data-clear]").onclick = () => control("clear");
  }
  function showLog(j) {
    document.querySelector(".enc-log-wrap")?.remove();
    const w = document.createElement("div");
    w.className = "enc-wrap enc-log-wrap";
    w.innerHTML = `<div class="enc-sheet enc-log"><div class="enc-head"><div><h3>Log</h3><p>${escH(j.title || j.name)}</p></div><button class="round-btn sm enc-close">${ico("x") || "✕"}</button></div>
      <pre class="enc-pre"></pre></div>`;
    w.querySelector(".enc-pre").textContent = typeof j.log === "string" ? j.log : JSON.stringify(j.log, null, 2);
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

  window.NimbusEncode = { openShrink, renderPage, poll: pollOnce, _norm: { normEstimate, normQueue, normJob } };
})();
