/* Convert-on-the-fly quality (server: transcode.py, /api/stream/*).
   - Web player: a "Quality" button where the browser plays HLS itself (Safari); the native Mac player has its own Quality tab.
   - Settings → Playback: "Streaming quality" card (defaults for home / away, conversions at once, hardware encoding). */
(function () {
  "use strict";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const CLIENT = "web-" + Math.random().toString(36).slice(2, 12);
  const ICON = `<svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true"><path d="M4 6h16v12H4z M8 10v4 M8 12h2.5 M10.5 10v4 M14 10v4h1.2a2 2 0 0 0 0-4z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  const post = (path, body) => fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
    .then(async (r) => { const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || "That didn't work"); return j; });
  const nativeHls = () => { const v = document.createElement("video"); return !!v.canPlayType && v.canPlayType("application/vnd.apple.mpegurl") !== ""; };
  const state = { path: null, quality: "original", session: null, audio: null, burn: null };

  function player() { return typeof P !== "undefined" ? P : null; }
  function versions() { const p = player(); return p && p.t && !p.ep && window.NimbusLinked && window.NimbusLinked.versionsOf ? window.NimbusLinked.versionsOf(p.t) : []; }

  // q: a quality id. extra: {audio: index} / {burn: index | null} to change the sound track or draw a picture subtitle
  // (both mean converting: the stream starts again at the same position).
  async function choose(q, extra) {
    const p = player(); if (!p || !p.video) return;
    const v = p.video, at = v.currentTime || 0, path = p.path;
    if (state.path !== path) { state.audio = null; state.burn = null; }
    if (extra && "audio" in extra) state.audio = extra.audio;
    if (extra && "burn" in extra) state.burn = extra.burn;
    if (q === "original") { state.audio = null; state.burn = null; }
    const body = { video: path, quality: q, start: at, client: CLIENT };
    if (state.audio != null) body.audio = state.audio;
    if (state.burn != null) body.subs = { burn: state.burn };
    try {
      const j = await post("/api/stream/start", body);
      if (player().video !== v || player().path !== path) return;
      try { p.mse && p.mse.destroy(); } catch (e) { /* gone already */ }
      p.mse = null;
      state.path = path; state.quality = j.quality; state.session = j.session;
      if (j.direct && j.url === v.currentSrc.replace(location.origin, "")) return;
      v.addEventListener("loadedmetadata", () => { if (at > 1) v.currentTime = at; v.play().catch(() => {}); }, { once: true });
      v.src = j.url;
      v.load();
      if (typeof toast === "function") toast(j.direct ? "Original quality" : "Quality: " + j.label);
    } catch (e) {
      if (typeof toast === "function") toast(e.message);
    }
  }

  async function openMenu(btn) {
    const menu = document.querySelector("#player .pl-menu"), p = player();
    if (!menu || !p) return;
    if (menu.classList.contains("open") && menu.dataset.kind === "quality") { menu.className = "pl-menu"; return; }
    menu.dataset.kind = "quality";
    menu.className = "pl-menu open";
    menu.innerHTML = `<h4>Quality</h4><div class="q-note">Loading…</div>`;
    // Versions = the same film on linked devices (linked.js). Picking one plays THAT file; "Convert to" below
    // shrinks whichever version is playing.
    const vers = versions(), title = p.t;
    const verHtml = vers.length > 1 ? `<h4>Version</h4>` + vers.map((v, i) =>
      `<button class="${v.videoPath === p.path ? "on" : ""}" data-ver="${i}"><span>${esc(v.label || v.quality || "Version")}</span><small class="q-detail">${v.here ? "the copy on this device" : "plays that copy"}</small></button>`).join("") : "";
    const pickVersion = (e) => {
      const b = e.target.closest("[data-ver]"); if (!b) return false;
      menu.className = "pl-menu";
      const v = vers[+b.dataset.ver];
      if (v && v.videoPath !== p.path) window.NimbusLinked.playVersion(title.id, v.videoPath);
      return true;
    };
    if (!nativeHls()) {        // this browser can't play converted streams: versions only
      menu.innerHTML = verHtml + `<div class="q-note">Each version is a separate copy of the film. Your place is kept when you switch.</div>`;
      menu.onclick = pickVersion;
      return;
    }
    let j;
    try { j = await fetch("/api/stream/qualities?video=" + encodeURIComponent(p.path), { cache: "no-store" }).then((r) => r.json()); }
    catch (e) { j = { options: [] }; }
    if (menu.dataset.kind !== "quality") return;
    const cur = state.path === p.path ? state.quality : "original";
    const same = state.path === p.path, pics = j.pictureSubtitles || [], sounds = j.audioTracks || [];
    const burn = same ? state.burn : null, snd = same && state.audio != null ? state.audio : 0;
    menu.innerHTML = verHtml + `<h4>${verHtml ? "Convert to" : "Quality"}</h4>` + (j.options || []).map((o) =>
      `<button class="${o.id === cur ? "on" : ""}" data-q="${esc(o.id)}"><span>${esc(o.label)}</span><small class="q-detail">${esc(o.id === "auto" ? "changes with your connection as you watch" : o.detail || "")}</small></button>`).join("")
      + (pics.length && j.canConvert !== false ? `<h4>Picture subtitles</h4><button class="${burn == null ? "on" : ""}" data-burn="off"><span>Off</span></button>`
        + pics.map((s) => `<button class="${burn === s.index ? "on" : ""}" data-burn="${s.index}"><span>${esc(s.label)}</span><small class="q-detail">drawn into the picture</small></button>`).join("") : "")
      + (sounds.length > 1 && cur !== "original" ? `<h4>Sound while converting</h4>`
        + sounds.map((s) => `<button class="${snd === s.index ? "on" : ""}" data-snd="${s.index}"><span>${esc(s.label)}</span></button>`).join("") : "")
      + `<div class="q-note">${j.canConvert === false ? "Install ffmpeg on the server to convert while streaming." : "Smaller sizes are converted by the server as you watch. Your file is never changed."}</div>`;
    menu.onclick = (e) => {
      if (pickVersion(e)) return;
      const b = e.target.closest("[data-q],[data-burn],[data-snd]"); if (!b) return;
      menu.className = "pl-menu";
      const conv = cur === "original" ? "1080p" : cur;       // these two need a converted stream
      if (b.dataset.burn != null) return choose(b.dataset.burn === "off" && cur === "original" ? "original" : conv, { burn: b.dataset.burn === "off" ? null : +b.dataset.burn });
      if (b.dataset.snd != null) return choose(conv, { audio: +b.dataset.snd });
      choose(b.dataset.q);
    };
  }

  function addButton() {
    const speed = document.querySelector('#player .pl-btn[data-a="speed"]');
    if (!speed || speed.parentNode.querySelector(".pl-quality-btn")) return;
    if (!nativeHls() && versions().length < 2) return;      // nothing to choose in this browser
    const b = document.createElement("button");
    b.className = "pl-btn pl-quality-btn"; b.type = "button"; b.title = "Quality"; b.innerHTML = ICON;
    b.addEventListener("click", (e) => { e.stopPropagation(); openMenu(b); });
    speed.parentNode.insertBefore(b, speed);
    state.path = null; state.quality = "original";
  }

  function watch() {
    if (window.NimbusApp) return;   // the Mac app plays in its own native player
    const root = document.getElementById("player") || document.body;
    new MutationObserver(addButton).observe(root, { childList: true, subtree: true });
    addButton();
  }

  /* ---- Settings → Playback */
  const NAMES = [["original", "Original (no conversion)"], ["auto", "Auto (fits the connection)"], ["2160p", "4K"], ["1080p", "1080p"], ["720p", "720p"], ["480p", "480p"], ["saver", "Data saver"]];
  function mountSettings(body) {
    if (!body || body.querySelector(".q-settings")) return;
    const sec = document.createElement("section");
    sec.className = "q-settings set-card";
    const after = body.querySelector(".nl-audio");
    if (after && after.nextSibling) body.insertBefore(sec, after.nextSibling); else body.prepend(sec);
    const sel = (key, val) => `<select data-k="${key}">${NAMES.map(([id, n]) => `<option value="${id}" ${id === val ? "selected" : ""}>${n}</option>`).join("")}</select>`;
    const draw = (s, msg) => {
      const c = s.caps || {};
      sec.innerHTML = `
        <h3>Playback · streaming quality ${c.ffmpeg === false ? `<span class="chip-na">needs ffmpeg</span>` : ""}</h3>
        <p class="q-help">The server can shrink a film as it streams, so it plays smoothly away from home or on mobile data. Every player also has a Quality menu to switch at any time.</p>
        <label class="q-row"><span><b>On this computer and home Wi-Fi</b><small>Original plays the file untouched</small></span>${sel("lanDefault", s.lanDefault)}</label>
        <label class="q-row"><span><b>Away from home</b><small>Over the internet or Tailscale</small></span>${sel("remoteDefault", s.remoteDefault)}</label>
        <label class="q-row"><span><b>Conversions at once</b><small>More needs a faster server</small></span>
          <select data-k="maxConcurrent">${[1, 2, 3, 4, 6, 8].map((n) => `<option ${n === s.maxConcurrent ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <label class="q-row q-check"><span><b>Hardware encoding</b><small>${c.h264_videotoolbox ? "Uses the Mac's video chip: fast and cool" : "Not available on this server — the processor does the work"}</small></span>
          <input type="checkbox" data-k="hardware" ${s.hardware ? "checked" : ""} ${c.h264_videotoolbox ? "" : "disabled"}></label>
        <p class="q-msg">${esc(msg || "")}</p>`;
    };
    const load = () => fetch("/api/stream/settings", { cache: "no-store" }).then((r) => r.json()).then((s) => { if (s && s.lanDefault) draw(s); else sec.remove(); }).catch(() => sec.remove());
    sec.addEventListener("change", (e) => {
      const el = e.target.closest("[data-k]"); if (!el) return;
      const k = el.dataset.k, val = k === "hardware" ? el.checked : k === "maxConcurrent" ? parseInt(el.value, 10) : el.value;
      post("/api/stream/settings", { [k]: val }).then(() => fetch("/api/stream/settings", { cache: "no-store" }).then((r) => r.json()).then((s) => draw(s, "Saved")))
        .catch((err) => { const m = sec.querySelector(".q-msg"); if (m) m.textContent = err.message; });
    });
    load();
  }

  window.NimbusQuality = { mountSettings, choose, state };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", watch); else watch();
})();
