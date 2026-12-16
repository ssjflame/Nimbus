/* "Live" page (#/live): TV channels from an HDHomeRun tuner or an M3U playlist, what's on now and next from an
   XMLTV guide, watching, and recording (one programme or every episode) into the library. Server: livetv.rs.

   Watching: /api/live/watch?ch= answers one long fragmented-MP4 response; it's fed into MediaSource as it arrives
   (ManagedMediaSource on iPhone / iPad), so it plays in every browser and in the Mac / Windows / Linux apps' pages.
   Closing the player aborts the request, which ends ffmpeg on the server and frees the tuner.
   Uses app.js globals ($, h, esc, toast). */
(function () {
  "use strict";
  const MS = () => window.ManagedMediaSource || window.MediaSource;
  const L = { data: null, guide: null, rec: null, view: "channels", timer: 0, player: null };
  const hm = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const day = (t) => { const d = new Date(t * 1000), n = new Date(); return d.toDateString() === n.toDateString() ? "Today" : d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" }); };
  const pct = (p) => { const n = Date.now() / 1000; return Math.max(0, Math.min(100, ((n - p.start) / (p.stop - p.start)) * 100)); };
  const say = (m) => (window.toast ? window.toast(m) : alert(m));
  const hue = (s) => { let h = 0; for (const ch of String(s || "")) h = (h * 31 + ch.charCodeAt(0)) % 360; return h; };

  async function get(path) {
    const r = await fetch(path);
    if (r.status === 404) { const j = await r.json().catch(() => ({})); if (/unknown endpoint/i.test(j.error || "") || !j.error) return { missing: true }; }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Couldn't load Live TV");
    return j;
  }
  async function post(path, body) {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "That didn't work");
    return j;
  }

  /* the Live link in the top bar: shown when there are channels, or to someone who can add them */
  async function navLink() {
    const a = document.querySelector('.links a[data-route="live"]');
    if (!a) return;
    try {
      const j = await get("/api/live");
      a.hidden = !!j.missing || (!(j.channels || []).length && !j.canManage);
      const m = document.querySelector('#browseDd .bd-menu a[data-route="live"]');   // the narrow-screen menu too
      if (m) m.hidden = a.hidden;
    } catch (e) { a.hidden = true; const m = document.querySelector('#browseDd .bd-menu a[data-route="live"]'); if (m) m.hidden = true; }
  }

  // ------------------------------------------------------------------------------------------------ page

  async function renderPage(app) {
    clearInterval(L.timer);
    app.innerHTML = `<div class="live-page"><div class="live-head"><h1>Live</h1><div class="live-tabs"></div></div><div class="live-body"><div class="live-empty">Loading channels…</div></div></div>`;
    const body = app.querySelector(".live-body");
    let j;
    try { j = await get("/api/live"); } catch (e) { body.innerHTML = `<div class="live-empty">${esc(e.message)}</div>`; return; }
    if (j.missing) { body.innerHTML = `<div class="live-empty"><b>Live TV needs the Rust core.</b><br>Turn it on in Settings → Server.</div>`; return; }
    L.data = j;
    if (!(j.channels || []).length) return setup(body, j);
    tabs(app.querySelector(".live-tabs"), body);
    draw(body);
    // what's on moves on: refresh now / next every minute while the page is open
    L.timer = setInterval(async () => {
      if (!document.body.contains(body)) return clearInterval(L.timer);
      try { L.data = await get("/api/live"); if (L.view === "channels") refreshCards(body); } catch (e) {}
    }, 60000);
  }

  function tabs(el, body) {
    const items = [["channels", "Channels"], ["guide", "Guide"], ["recordings", "Recordings"]];
    if (L.data.canManage) items.push(["setup", "Set up"]);
    el.innerHTML = items.map(([k, n]) => `<button type="button" data-v="${k}" class="${L.view === k ? "on" : ""}">${n}</button>`).join("");
    el.onclick = (e) => {
      const b = e.target.closest("button[data-v]"); if (!b) return;
      L.view = b.dataset.v;
      el.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
      draw(body);
    };
  }

  function draw(body) {
    if (L.view === "guide") return drawGuide(body);
    if (L.view === "recordings") return drawRecordings(body);
    if (L.view === "setup") return setup(body, L.data, true);
    const chans = L.data.channels || [];
    const groups = {};
    for (const c of chans) (groups[c.group || ""] = groups[c.group || ""] || []).push(c);
    const keys = Object.keys(groups);
    // a big playlist has hundreds of channels: draw them a screenful at a time as you scroll, so the page stays quick
    const order = keys.flatMap((g) => groups[g].map((c, i) => ({ c, head: i === 0 && keys.length > 1 && g ? g : "" })));
    body.innerHTML = (L.data.errors || []).map((e) => `<div class="live-warn">${esc(e)}</div>`).join("") + `<div class="live-list"></div><div class="live-more"></div>`;
    const list = body.querySelector(".live-list"), more = body.querySelector(".live-more");
    let shown = 0, grid = null;
    const step = () => {
      const html = [];
      for (const { c, head } of order.slice(shown, shown + 36)) {
        if (head || !grid) { if (html.length) { grid.insertAdjacentHTML("beforeend", html.join("")); html.length = 0; }
          if (head) list.insertAdjacentHTML("beforeend", `<h2 class="live-group">${esc(head)}</h2>`);
          list.insertAdjacentHTML("beforeend", `<div class="live-grid"></div>`); grid = list.lastElementChild; }
        html.push(card(c));
      }
      if (html.length) grid.insertAdjacentHTML("beforeend", html.join(""));
      shown = Math.min(order.length, shown + 36);
      if (shown >= order.length) { L.more?.disconnect(); more.remove(); }
    };
    L.more?.disconnect();
    L.more = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) step(); }, { rootMargin: "600px" });
    step();
    if (shown < order.length) L.more.observe(more);
    body.onclick = (e) => { const c = e.target.closest("[data-ch]"); if (c) play(c.dataset.ch); };
  }

  /* the minute refresh: only what's on changes, so update that text in place (no redraw, no pictures reloaded) */
  function refreshCards(body) {
    const by = new Map((L.data.channels || []).map((c) => [c.id, c]));
    body.querySelectorAll(".live-card[data-ch]").forEach((el) => {
      const c = by.get(el.dataset.ch); if (!c) return;
      const tmp = document.createElement("div"); tmp.innerHTML = card(c);
      const fresh = tmp.firstElementChild;
      el.querySelectorAll(".lc-now,.lc-bar,.lc-times,.lc-next").forEach((x) => x.remove());
      fresh.querySelectorAll(".lc-now,.lc-bar,.lc-times,.lc-next").forEach((x) => el.append(x));
    });
  }

  /* a card: a recent picture from the channel (server grabs one every 15 min; tuners have none), the channel's logo
     on it, then what's on. With no picture: the logo big on a soft gradient, or the channel's initials. */
  function card(c) {
    const n = c.now, nx = c.next;
    const initials = esc((c.name || "?").replace(/\(.*?\)/g, "").trim().split(/\s+/).slice(0, 2).map((w) => w[0] || "").join("").toUpperCase().replace(/[^A-Z0-9]/g, ""));
    return `<button type="button" class="live-card" data-ch="${esc(c.id)}">
      <div class="lc-pic" style="--hue:${hue(c.name)}">
        <div class="lc-ph">${c.logo ? `<img class="lc-biglogo" src="${esc(c.logo)}" alt="" loading="lazy" onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'lc-init',textContent:'${initials}'}))">` : `<span class="lc-init">${initials}</span>`}</div>
        ${c.still ? `<img class="lc-still" src="${esc(c.still)}" alt="" loading="lazy" onload="this.classList.add('on')" onerror="NimbusLive.stillRetry(this)">` : ""}
        ${c.logo ? `<img class="lc-logo" src="${esc(c.logo)}" alt="" loading="lazy" onerror="this.remove()">` : ""}
        <span class="lc-live">LIVE</span>
      </div>
      <div class="lc-top"><span class="lc-num">${esc(c.number)}</span><span class="lc-name">${esc(c.name)}</span></div>
      ${n ? `<div class="lc-now">${esc(n.title)}</div><div class="lc-bar"><i style="width:${pct(n)}%"></i></div><div class="lc-times">${hm(n.start)} – ${hm(n.stop)}</div>` : ""}
      ${nx ? `<div class="lc-next"><span>Next</span> ${hm(nx.start)} ${esc(nx.title)}</div>` : ""}
    </button>`;
  }

  // ---- guide: one row per channel, what's on for the next 12 hours, record buttons for owners / admins

  async function drawGuide(body) {
    body.innerHTML = `<div class="live-empty">Loading the guide…</div>`;
    try { L.guide = await get("/api/live/guide?hours=12"); } catch (e) { body.innerHTML = `<div class="live-empty">${esc(e.message)}</div>`; return; }
    const by = Object.fromEntries((L.guide.channels || []).map((c) => [c.id, c.programmes]));
    const any = Object.values(by).some((p) => p.length);
    if (!any) {
      body.innerHTML = `<div class="live-empty">No guide yet.${L.data.canManage ? " Add a TV guide (XMLTV) address in <b>Set up</b>." : ""}${L.data.guide && L.data.guide.loading ? " The guide is still loading." : ""}</div>`;
      return;
    }
    body.innerHTML = `<div class="live-guide">${(L.data.channels || []).map((c) => `
      <div class="lg-row"><button class="lg-ch" type="button" data-ch="${esc(c.id)}"><span class="lc-num">${esc(c.number)}</span>${esc(c.name)}</button>
        <div class="lg-progs">${(by[c.id] || []).map((p) => `<div class="lg-prog${p.start <= Date.now() / 1000 && p.stop > Date.now() / 1000 ? " on" : ""}" title="${esc(p.desc || "")}">
          <div class="lg-t">${day(p.start) !== "Today" ? esc(day(p.start)) + " " : ""}${hm(p.start)}</div><div class="lg-title">${esc(p.title)}</div>${p.sub ? `<div class="lg-sub">${esc(p.sub)}</div>` : ""}
          ${L.data.canManage ? `<div class="lg-rec"><button type="button" data-rec="${esc(c.id)}" data-start="${p.start}" data-stop="${p.stop}" data-title="${esc(p.title)}" data-sub="${esc(p.sub || "")}">Record</button><button type="button" data-series="${esc(c.id)}" data-title="${esc(p.title)}">Every episode</button></div>` : ""}
        </div>`).join("") || `<div class="lg-prog dim">No guide for this channel</div>`}</div></div>`).join("")}</div>`;
    body.onclick = async (e) => {
      const r = e.target.closest("[data-rec]"), s = e.target.closest("[data-series]"), ch = e.target.closest(".lg-ch");
      try {
        if (r) { await post("/api/live/record", { ch: r.dataset.rec, start: +r.dataset.start, stop: +r.dataset.stop, title: r.dataset.title, sub: r.dataset.sub }); say(`Recording "${r.dataset.title}"`); r.textContent = "✓ Recording"; r.disabled = true; }
        else if (s) { await post("/api/live/record", { ch: s.dataset.series, title: s.dataset.title, series: true }); say(`Recording every episode of "${s.dataset.title}"`); s.textContent = "✓ Every episode"; s.disabled = true; }
        else if (ch) play(ch.dataset.ch);
      } catch (err) { say(err.message); }
    };
  }

  // ---- recordings

  async function drawRecordings(body) {
    body.innerHTML = `<div class="live-empty">Loading…</div>`;
    let j;
    try { j = await get("/api/live/recordings"); } catch (e) { body.innerHTML = `<div class="live-empty">${esc(e.message)}</div>`; return; }
    const recs = (j.recordings || []).slice().sort((a, b) => (a.status === "done") - (b.status === "done") || b.start - a.start);
    const rules = j.rules || [];
    const label = { scheduled: "Scheduled", recording: "● Recording", done: "Saved to your library", failed: "Didn't record", missed: "Missed" };
    body.innerHTML = (rules.length ? `<h2 class="live-group">Every episode</h2><div class="live-list">${rules.map((r) => `<div class="ll-row"><div><b>${esc(r.title)}</b><span>${esc(r.channel || "")}</span></div>${L.data.canManage ? `<button type="button" class="btn btn-ghost" data-cancel="${esc(r.id)}">Stop</button>` : ""}</div>`).join("")}</div>` : "")
      + `<h2 class="live-group">Recordings</h2>`
      + (recs.length ? `<div class="live-list">${recs.map((r) => `<div class="ll-row ${esc(r.status)}"><div><b>${esc(r.title)}${r.sub ? " · " + esc(r.sub) : ""}</b><span>${esc(r.channel || "")} · ${esc(day(r.start))} ${hm(r.start)} – ${hm(r.stop)} · ${esc(label[r.status] || r.status)}</span></div>
          ${L.data.canManage && (r.status === "scheduled" || r.status === "recording") ? `<button type="button" class="btn btn-ghost" data-cancel="${esc(r.id)}">${r.status === "recording" ? "Stop" : "Cancel"}</button>` : ""}</div>`).join("")}</div>`
        : `<div class="live-empty">Nothing recorded yet. Pick a programme in the <b>Guide</b>, or press record while watching.</div>`);
    body.onclick = async (e) => {
      const b = e.target.closest("[data-cancel]"); if (!b) return;
      try { await post("/api/live/record/cancel", { id: b.dataset.cancel }); drawRecordings(body); } catch (err) { say(err.message); }
    };
  }

  // ---- set up: tuners, playlists, guide

  function setup(body, j, inTab) {
    if (!j.canManage) { body.innerHTML = `<div class="live-empty">No channels yet. The owner can add a TV tuner or a channel list here.</div>`; return; }
    body.innerHTML = `<div class="live-setup">
      ${inTab ? "" : `<p class="ls-lede">Watch and record live TV: an <b>HDHomeRun</b> tuner on your network (with an aerial), or an <b>M3U</b> channel list. Nothing to sign up for.</p>`}
      <section><h3>TV tuner</h3><p>An HDHomeRun on your home network is found by itself.</p>
        <div class="ls-row"><button type="button" class="btn btn-white" data-a="find">Find tuners</button><input type="text" placeholder="…or its address, like 192.168.1.40" data-in="hd"><button type="button" class="btn btn-ghost" data-a="addhd">Add</button></div>
        <div class="ls-found"></div></section>
      <section><h3>Channel list (M3U)</h3><p>The address of an M3U playlist, or a file on the computer running Nimbus.</p>
        <div class="ls-row"><input type="text" placeholder="https://…/channels.m3u" data-in="m3u"><button type="button" class="btn btn-ghost" data-a="addm3u">Add</button></div></section>
      <section><h3>TV guide (XMLTV)</h3><p>Optional: what's on now and next, and recording by programme. An XMLTV address (.xml or .xml.gz).</p>
        <div class="ls-row"><input type="text" placeholder="https://…/guide.xml.gz" data-in="guide" value="${esc(j.guideUrl || "")}"><button type="button" class="btn btn-ghost" data-a="guide">Save</button></div>
        ${j.guide ? `<div class="ls-note">${j.guide.loading ? "Loading the guide…" : j.guide.error ? "Guide: " + esc(j.guide.error) : j.guide.loaded ? `${j.guide.programmes} programmes in the guide` : ""}</div>` : ""}</section>
      ${(j.sources || []).length ? `<section><h3>Added</h3>${j.sources.map((s) => `<div class="ls-src"><div><b>${esc(s.name)}</b><span>${esc(s.kind === "hdhomerun" ? "Tuner" : "Channel list")} · ${esc(s.url)}</span></div><button type="button" class="btn btn-ghost" data-rm="${esc(s.id)}">Remove</button></div>`).join("")}</section>` : ""}
      ${(j.errors || []).map((e) => `<div class="live-warn">${esc(e)}</div>`).join("")}
    </div>`;
    const val = (k) => body.querySelector(`[data-in="${k}"]`).value.trim();
    const again = async () => { const k = await get("/api/live"); L.data = k; if ((k.channels || []).length && !inTab) renderPage($("#app")); else setup(body, k, inTab); };
    body.onclick = async (e) => {
      const b = e.target.closest("button"); if (!b) return;
      const a = b.dataset.a;
      const busy = (on) => { b.disabled = on; };
      try {
        if (a === "find") {
          busy(true); b.textContent = "Looking…";
          const f = await post("/api/live/discover");
          busy(false); b.textContent = "Find tuners";
          const box = body.querySelector(".ls-found");
          box.innerHTML = (f.tuners || []).length ? f.tuners.map((t) => `<div class="ls-src"><div><b>${esc(t.name)}</b><span>${esc(t.model || "")} ${t.tuners ? "· " + t.tuners + " tuners" : ""} · ${esc(t.url)}</span></div><button type="button" class="btn btn-white" data-addfound="${esc(t.url)}" data-name="${esc(t.name)}">Add</button></div>`).join("")
            : `<div class="ls-note">No tuner answered. Check it's on and on the same network, or type its address.</div>`;
        } else if (b.dataset.addfound) {
          busy(true); await post("/api/live/sources", { action: "add", kind: "hdhomerun", url: b.dataset.addfound, name: b.dataset.name }); say("Tuner added"); await again();
        } else if (a === "addhd") {
          if (!val("hd")) return; busy(true); await post("/api/live/sources", { action: "add", kind: "hdhomerun", url: val("hd") }); say("Tuner added"); await again();
        } else if (a === "addm3u") {
          if (!val("m3u")) return; busy(true); await post("/api/live/sources", { action: "add", kind: "m3u", url: val("m3u") }); say("Channel list added"); await again();
        } else if (a === "guide") {
          busy(true); await post("/api/live/guide", { url: val("guide") }); say(val("guide") ? "Loading the guide…" : "Guide removed"); setTimeout(again, 4000); busy(false);
        } else if (b.dataset.rm) {
          busy(true); await post("/api/live/sources", { action: "remove", id: b.dataset.rm }); await again();
        }
      } catch (err) { busy(false); if (a === "find") b.textContent = "Find tuners"; say(err.message); }
    };
  }

  // ------------------------------------------------------------------------------------------------ player

  function play(id) {
    const chans = (L.data && L.data.channels) || [];
    const i = chans.findIndex((c) => c.id === id);
    if (i < 0) return;
    stop();
    const c = chans[i];
    const el = h(`<div class="live-player" tabindex="-1">
      <video playsinline autoplay></video>
      <div class="lp-spin"></div>
      <div class="lp-top"><button type="button" class="lp-close" data-a="close" aria-label="Close">✕</button>
        <div class="lp-title"><span class="lc-num">${esc(c.number)}</span> <b>${esc(c.name)}</b>${c.now ? `<span>${esc(c.now.title)} · ${hm(c.now.start)} – ${hm(c.now.stop)}</span>` : ""}</div>
        <div class="lp-btns">
          <button type="button" data-a="prev" title="Previous channel (↑)">▲</button><button type="button" data-a="next" title="Next channel (↓)">▼</button>
          ${L.data.canManage ? `<button type="button" data-a="rec" title="Record what's on">● Record</button>${c.now ? `<button type="button" data-a="series" title="Record every episode">Every episode</button>` : ""}` : ""}
          <button type="button" data-a="fs" title="Full screen">⛶</button>
        </div></div>
      <div class="lp-msg"></div>
    </div>`);
    document.body.append(el);
    const v = el.querySelector("video");
    const ctrl = new AbortController();
    L.player = { el, v, ctrl, id, ms: null };
    let idle = 0;
    const wake = () => { el.classList.add("show"); clearTimeout(idle); idle = setTimeout(() => el.classList.remove("show"), 3500); };
    el.onmousemove = wake; el.ontouchstart = wake; wake();
    el.onclick = async (e) => {
      const a = e.target.closest("[data-a]")?.dataset.a;
      if (a === "close") return stop();
      if (a === "prev" || a === "next") return play(chans[(i + (a === "next" ? 1 : -1) + chans.length) % chans.length].id);
      if (a === "fs") return document.fullscreenElement ? document.exitFullscreen() : el.requestFullscreen?.();
      try {
        if (a === "rec") {
          const n = c.now, t = Date.now() / 1000;
          await post("/api/live/record", n ? { ch: c.id, start: t, stop: n.stop, title: n.title, sub: n.sub || "" } : { ch: c.id, start: t, stop: t + 3600, title: c.name });
          say(n ? `Recording "${n.title}" until ${hm(n.stop)}` : "Recording the next hour");
        }
        if (a === "series" && c.now) { await post("/api/live/record", { ch: c.id, title: c.now.title, series: true }); say(`Recording every episode of "${c.now.title}"`); }
      } catch (err) { say(err.message); }
      if (!a && e.target === v) v.paused ? v.play() : v.pause();
    };
    el.onkeydown = (e) => {
      if (e.key === "Escape") stop();
      if (e.key === "ArrowUp") play(chans[(i - 1 + chans.length) % chans.length].id);
      if (e.key === "ArrowDown") play(chans[(i + 1) % chans.length].id);
    };
    el.focus();
    const fail = (e) => {
      if (ctrl.signal.aborted) return;
      el.classList.add("failed");
      el.querySelector(".lp-msg").textContent = e && e.told ? e.message : "This channel isn't playing. It may be off air, or every tuner may be busy.";
    };
    const viaServer = () => stream(v, "/api/live/watch?ch=" + encodeURIComponent(id), ctrl.signal, el).catch(fail);
    // an HLS channel on Safari / the Mac app: play it natively (no ffmpeg in between); fall back to the server if it won't
    if (c.hls && v.canPlayType("application/vnd.apple.mpegurl")) {
      let done = false, t = 0;
      const giveUp = () => {
        if (done || ctrl.signal.aborted) return; done = true; clearTimeout(t);
        try { v.removeAttribute("src"); v.load(); } catch (x) {}
        viaServer();
      };
      
      t = setTimeout(giveUp, 15000);
      v.addEventListener("playing", () => { if (!done) { done = true; clearTimeout(t); el.classList.add("playing"); } }, { once: true });
      v.addEventListener("error", giveUp, { once: true });
      v.src = c.hls;
      v.play().catch(() => {});
    } else viaServer();
  }

  function stop() {
    const p = L.player; if (!p) return;
    L.player = null;
    try { p.ctrl.abort(); } catch (e) {}
    try { p.v.pause(); p.v.removeAttribute("src"); p.v.load(); } catch (e) {}
    if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
    p.el.remove();
  }

  /* one long fMP4 response → MediaSource, staying near the live edge and keeping ~1 minute behind it */
  async function stream(v, url, signal, el) {
    const Src = MS();
    if (!Src) throw new Error("no MediaSource");
    const ms = new Src();
    if (window.ManagedMediaSource && ms instanceof window.ManagedMediaSource) v.disableRemotePlayback = true;
    v.src = URL.createObjectURL(ms);
    await new Promise((r) => ms.addEventListener("sourceopen", r, { once: true }));
    const res = await fetch(url, { signal });
    if (!res.ok || !res.body) { const j = await res.json().catch(() => ({})); throw Object.assign(new Error(j.error || "stream failed"), { told: !!j.error }); }
    const mime = res.headers.get("X-Live-Mime") || 'video/mp4; codecs="avc1.640028,mp4a.40.2"';
    const sb = ms.addSourceBuffer(mime);
    sb.mode = "segments";
    const idle = () => new Promise((r) => (sb.updating ? sb.addEventListener("updateend", r, { once: true }) : r()));
    const reader = res.body.getReader();
    let pending = [], size = 0, started = false;
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      pending.push(value); size += value.length;
      if (size < 32768 && started) continue;
      const buf = new Uint8Array(size); let o = 0;
      for (const p of pending) { buf.set(p, o); o += p.length; }
      pending = []; size = 0;
      await idle();
      try { sb.appendBuffer(buf); } catch (e) {
        if (e.name !== "QuotaExceededError") throw e;
        await idle(); try { sb.remove(0, Math.max(0, v.currentTime - 10)); } catch (x) {} await idle(); sb.appendBuffer(buf);
      }
      await idle();
      const b = sb.buffered;
      if (!b.length) continue;
      const end = b.end(b.length - 1);
      if (!started && end - b.start(0) > 1.5) { started = true; v.currentTime = b.start(0); v.play().catch(() => {}); el.classList.add("playing"); }
      // fell far behind (a slow moment): jump to near the live edge
      if (started && !v.paused && end - v.currentTime > 12) v.currentTime = end - 3;
      // keep about a minute behind the playhead
      if (v.currentTime - b.start(0) > 90) { await idle(); try { sb.remove(b.start(0), v.currentTime - 60); } catch (e) {} await idle(); }
    }
    if (!started) throw new Error("no picture");   // the channel sent nothing (off air, tuners busy)
  }

  /* the server grabs channel pictures in the background: ask again a couple of times before giving up */
  function stillRetry(img) {
    const n = +(img.dataset.tries || 0);
    if (n >= 3 || !img.isConnected) return img.remove();
    img.dataset.tries = n + 1;
    setTimeout(() => { if (img.isConnected) img.src = img.src.replace(/([?&])r=\d+/, "").replace(/$/, (img.src.includes("?") ? "&" : "?") + "r=" + (n + 1)); }, 20000 + n * 25000);
  }

  window.NimbusLive = { renderPage, navLink, stop, stillRetry };
  window.addEventListener("hashchange", () => { if (!/^#\/live/.test(location.hash)) clearInterval(L.timer); });
  document.addEventListener("DOMContentLoaded", () => setTimeout(navLink, 1500));
})();
