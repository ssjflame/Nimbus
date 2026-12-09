/* Quality while playing (server: /api/play?mse=1 + /api/stream?q=…, transcode.py for the native players).
   - Web player (and the Windows/Linux app, which uses it): a Quality badge in the control bar (right group, next to
     subtitles) and in the top-right corner, both opening one compact menu: Version (linked copies), Auto ·
     <live step>, Highest available, the sizes the file allows, Data saver, and a link to the default in Settings.
   - Every film plays through ONE MediaSource (app.js MseStream), so a quality change appends the new rendition from
     a few seconds ahead of the playhead: the picture never pauses and no loading screen appears.
   - Auto is adaptive bitrate whose job is to stop buffering: it watches how fast the stream arrives compared with
     real time and how much is buffered ahead, steps down quickly when it can't keep up and up slowly when it can.
   - Settings → Playback: "Quality" (Auto by default), the profile's prefs["playback.quality"] (synced); the Mac
     player gets it in the bridge play request. Plus the server's conversion settings (home / away defaults for
     native players on other servers, conversions at once, hardware encoding). */
(function () {
  "use strict";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const post = (path, body) => fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
    .then(async (r) => { const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || "That didn't work"); return j; });

  /* ---- the device default */
  // Saved as the profile's Settings choice, prefs["playback.quality"] (auto | highest | 1080p | 720p | 480p | datasaver),
  // which the servers also use when a native player starts without a quality. Inside the player: max / saver.
  const TO_PREF = { max: "highest", saver: "datasaver" }, FROM_PREF = { highest: "max", datasaver: "saver" };
  // Optional override for this device only (localStorage), e.g. "Data saver" on a phone: beats the profile's choice.
  const DEVKEY = "nimbus.quality.device";
  function deviceOverride() { try { const v = localStorage.getItem(DEVKEY); return CHOICES.some((c) => c[0] === v) ? v : null; } catch (e) { return null; } }
  function setDeviceOverride(v) { try { if (v) localStorage.setItem(DEVKEY, v); else localStorage.removeItem(DEVKEY); } catch (e) { /* private mode */ } }
  const CHOICES = [["auto", "Auto", "Changes with the connection so it never buffers"], ["max", "Highest available", "The file itself when this device can play it"],
    ["1080p", "1080p", "About 7 Mbit/s"], ["720p", "720p", "About 3 Mbit/s"], ["480p", "480p", "About 1.2 Mbit/s"], ["saver", "Data saver", "360p at about 0.7 Mbit/s"]];
  function profileDefault() {
    let v = null;
    try { v = (typeof STATE !== "undefined" && STATE.prefs && STATE.prefs["playback.quality"]) || null; } catch (e) { v = null; }
    v = FROM_PREF[v] || v;
    return CHOICES.some((c) => c[0] === v) ? v : "auto";
  }
  function deviceDefault() { return deviceOverride() || profileDefault(); }
  function setDeviceDefault(v) {
    if (typeof STATE === "undefined") return;
    const pv = TO_PREF[v] || v;
    STATE.prefs = { ...(STATE.prefs || {}), "playback.quality": pv };
    if (typeof queueState === "function") queueState({ prefs: { "playback.quality": pv } });
  }

  function player() { return typeof P !== "undefined" ? P : null; }
  function versions() { const p = player(); return p && p.t && !p.ep && window.NimbusLinked && window.NimbusLinked.versionsOf ? window.NimbusLinked.versionsOf(p.t) : []; }
  const resLabel = (h) => !h ? "" : h >= 1600 ? "4K" : h >= 1000 ? "1080p" : h >= 700 ? "720p" : h + "p";
  const local = () => { const h = location.hostname; return h === "localhost" || h === "127.0.0.1" || h === "[::1]" || /^(10|192\.168|172\.(1[6-9]|2\d|3[01]))\./.test(h) || h.endsWith(".local"); };

  /* ---- levels of the film playing (highest first). Original = the file's own video, copied (when this browser decodes it). */
  function levels(plan) {
    if (!plan || plan.mode !== "stream") return [];
    const h = plan.height || 0, b = plan.base || plan, out = [];
    const avc = 'video/mp4; codecs="avc1.640029' + ((plan.audio || []).length ? ', mp4a.40.2"' : '"');
    if (b.vcopy) out.push({ id: "original", label: resLabel(h) || "Original", vcopy: true, acopy: b.acopy, mime: b.mime, q: null, h: h || 9999 });
    for (const id of ["1080p", "720p", "480p"]) {
      const hh = parseInt(id, 10);
      if (h && hh > h + 40) continue;                                   // never bigger than the file
      if (b.vcopy && h && Math.abs(hh - h) <= 40) continue;             // the same size as the original: the original wins
      out.push({ id, label: id, vcopy: false, acopy: false, mime: avc, q: id, h: hh });
    }
    if (!out.length) out.push({ id: "1080p", label: "1080p", vcopy: false, acopy: false, mime: avc, q: "1080p", h: 1080 });
    return out;
  }
  const saverLevel = (plan) => ({ id: "saver", label: "Data saver", vcopy: false, acopy: false, mime: levels(plan).slice(-1)[0].mime, q: "saver", h: 360 });
  function levelFor(plan, mode) {
    const L = levels(plan); if (!L.length) return null;
    if (mode === "saver") return saverLevel(plan);
    if (mode === "max" || mode === "auto") return L[0];
    const want = parseInt(mode, 10) || 1080;
    return L.find((l) => l.h <= want + 40 && (l.id !== "original" || l.h <= want + 40)) || L[L.length - 1];
  }
  const levelById = (plan, id) => id === "saver" ? saverLevel(plan) : levels(plan).find((l) => l.id === id) || null;

  /* ---- controller state for the player that's open */
  const ctl = { path: null, mode: "auto", level: null, lastSwitch: 0, stalls: [], ceiling: null, ceilingUntil: 0, timer: null, video: null };

  // app.js asks before it starts a film: put the starting rendition into the plan.
  function prepare(plan, opts) {
    const p = player();
    if (!plan || plan.mode !== "stream") return plan;
    if (!plan.base) plan.base = { vcopy: plan.vcopy, acopy: plan.acopy, mime: plan.mime };
    const path = p && p.path;
    if (ctl.path !== path) { Object.assign(ctl, { path, mode: deviceDefault(), level: null, lastSwitch: 0, stalls: [], ceiling: null, ceilingUntil: 0 }); }
    let lv = (ctl.level && levelById(plan, ctl.level)) || null;      // same film again (sound track change): keep the step
    if (!lv) {
      if (ctl.mode === "auto") {
        const L = levels(plan);
        // Auto starts high on the home network and at a safe step elsewhere, then adapts.
        const dl = navigator.connection && navigator.connection.downlink;   // Mbit/s, Chromium only
        lv = local() ? L[0] : dl ? (L.find((l) => (l.id === "original" ? 25 : l.h >= 1000 ? 8 : l.h >= 700 ? 4 : 1.6) < dl * 0.7) || L[L.length - 1])
          : (L.find((l) => l.h <= 760) || L[L.length - 1]);
      } else lv = levelFor(plan, ctl.mode);
    }
    if (lv) { Object.assign(plan, { q: lv.q, vcopy: lv.vcopy, acopy: lv.acopy, mime: lv.mime }); ctl.level = lv.id; }
    setTimeout(paintBadges, 0);
    return plan;
  }

  function playingLevel() {
    const p = player(); if (!p || !p.mse) return null;
    return p.mse.levelAt(p.video ? p.video.currentTime : 0) || ctl.level;
  }

  function switchTo(id, why) {
    const p = player(); if (!p || !p.mse || !p.plan) return false;
    const lv = levelById(p.plan, id); if (!lv) return false;
    if (id === ctl.level) return true;
    if (!(p.mse.switches || []).length) p.mse.switches = [{ at: 0, level: ctl.level }];
    ctl.level = id; ctl.lastSwitch = Date.now();
    p.mse.switchLevel(lv);
    paintBadges();
    if (why && typeof toast === "function") toast(why);
    return true;
  }

  /* ---- Auto: step down fast when it can't keep up, step up slowly when it clearly can */
  function tick() {
    const p = player(), v = p && p.video;
    if (!p || !v || !p.mse || !p.plan || ctl.path !== p.path) return;
    paintBadges();
    if (ctl.mode !== "auto") return;
    const now = Date.now(), ahead = p.mse.ahead(), rate = p.mse.rate();
    // stuck = nothing to play (at the start, after a jump, or mid-film); a pause by the viewer isn't
    const starving = v.readyState < 3 && ahead < 2;
    ctl.stuckSince = starving ? ctl.stuckSince || now : 0;
    if (v.paused && !starving) return;
    const L = levels(p.plan); if (L.length < 2) return;
    const i = L.findIndex((l) => l.id === ctl.level); if (i < 0) return;
    ctl.stalls = ctl.stalls.filter((t) => now - t < 60000);
    const since = now - ctl.lastSwitch;
    const struggling = (ctl.stuckSince && now - ctl.stuckSince > 6000) || (rate != null && rate < 1.15 && ahead < 25) || (ctl.stalls.length >= 2 && ahead < 12);
    if (struggling && i < L.length - 1 && since > 6000) {
      ctl.ceiling = ctl.level; ctl.ceilingUntil = now + 5 * 60000;      // don't climb back to this step for 5 min
      // a long way behind (rate < 0.6): skip a step
      const step = rate != null && rate < 0.6 && i < L.length - 2 ? 2 : 1;
      return switchTo(L[i + step].id);
    }
    const blocked = ctl.ceiling && now < ctl.ceilingUntil && L.findIndex((l) => l.id === ctl.ceiling) <= i - 1;
    const roomy = ahead > 45 && (rate == null || rate > 2.2);
    if (i > 0 && roomy && !blocked && !ctl.stalls.length && since > 30000) return switchTo(L[i - 1].id);
  }
  function watchVideo(v) {
    if (!v || ctl.video === v) return;
    ctl.video = v;
    v.addEventListener("waiting", () => { if (!v.seeking && v.currentTime > 1) { ctl.stalls.push(Date.now()); tick(); } });
    ["loadedmetadata", "resize"].forEach((ev) => v.addEventListener(ev, paintBadges));
    v.addEventListener("seeking", () => {   // a jump outside what's buffered reloads in the current step
      const p = player(); if (p && p.mse && p.video === v && !p.mse.isBuffered(v.currentTime)) p.mse.switches = [{ at: 0, level: ctl.level }];
    });
    clearInterval(ctl.timer);
    ctl.timer = setInterval(() => { if (!v.isConnected) { clearInterval(ctl.timer); return; } tick(); }, 2000);
  }

  /* ---- the badge */
  function badgeText() {
    const p = player();
    const plan = p && p.plan, id = playingLevel(), lv = plan && id ? levelById(plan, id) : null;
    const h = (p && p.video && p.video.videoHeight) || (plan && plan.height) || 0;
    const name = lv ? (lv.id === "original" ? resLabel(h) || "Original" : lv.label) : resLabel(h);
    if (ctl.mode === "auto" && p && p.mse) return { text: "Auto" + (name ? " · " + name : ""), conv: !!lv && lv.id !== "original" };
    return { text: name || "Quality", conv: !!lv && lv.id !== "original" };
  }
  function paintBadges() {
    const b = badgeText();
    document.querySelectorAll("#player .pl-qbadge").forEach((el) => {
      const t = el.querySelector(".pl-qtext"); if (t && t.textContent !== b.text) t.textContent = b.text;
      el.classList.toggle("conv", b.conv);
      el.title = b.conv ? b.text + " (converting) — Quality" : "Quality";
    });
  }

  // a choice from the menu: auto | max | 1080p | 720p | 480p | saver
  function choose(mode) {
    const p = player(); if (!p) return;
    if (!p.mse || !p.plan) { if (typeof toast === "function") toast("This file plays as it is here — quality can't change"); return; }
    ctl.mode = mode; ctl.ceiling = null; ctl.stalls = [];
    const lv = mode === "auto" ? null : levelFor(p.plan, mode);
    if (lv && lv.id !== ctl.level) switchTo(lv.id);
    paintBadges();
    if (typeof toast === "function") toast(mode === "auto" ? "Quality: Auto" : mode === "max" ? "Highest available" : "Quality: " + (lv ? lv.label : mode));
  }

  function goSettings() {
    const menu = document.querySelector("#player .pl-menu"); if (menu) menu.className = "pl-menu";
    if (typeof closePlayer === "function") closePlayer();
    setTimeout(() => { location.hash = "#/settings/playback/quality"; }, 50);
  }

  function openMenu(anchor) {
    const menu = document.querySelector("#player .pl-menu"), p = player();
    if (!menu || !p) return;
    if (menu.classList.contains("open") && menu.dataset.kind === "quality") { menu.className = "pl-menu"; return; }
    menu.dataset.kind = "quality";
    menu.className = "pl-menu open q-menu" + (anchor === "top" ? " q-top" : "");
    // Versions = the same film on linked devices (linked.js): picking one plays THAT file.
    const vers = versions(), title = p.t;
    const verHtml = vers.length > 1 ? `<h4>Version</h4>` + vers.map((v, i) =>
      `<button class="${v.videoPath === p.path ? "on" : ""}" data-ver="${i}"><span>${esc(v.label || v.quality || "Version")}</span><small class="q-detail">${v.here ? "this device" : "linked"}</small></button>`).join("") : "";
    const plan = p.plan, L = p.mse && plan ? levels(plan) : [];
    const live = playingLevel(), liveLv = plan && live ? levelById(plan, live) : null;
    const h = (p.video && p.video.videoHeight) || (plan && plan.height) || 0;
    const top = L[0];
    let rows = "";
    if (L.length) {
      const on = (m) => (ctl.mode === m ? "on" : "");
      rows += `<button class="${on("auto")}" data-q="auto"><span>Auto${ctl.mode === "auto" && liveLv ? " · " + esc(liveLv.id === "original" ? resLabel(h) || "Original" : liveLv.label) : ""}</span><small class="q-detail">never buffers</small></button>`;
      rows += `<button class="${on("max")}" data-q="max"><span>Highest available</span><small class="q-detail">${esc(top.id === "original" ? (resLabel(h) || "the file") + " · the file itself" : top.label)}</small></button>`;
      L.filter((l) => l.id !== "original").forEach((l) => { rows += `<button class="${on(l.id)}" data-q="${l.id}"><span>${l.label}</span><small class="q-detail">${esc((CHOICES.find((c) => c[0] === l.id) || [])[2] || "")}</small></button>`; });
      rows += `<button class="${on("saver")}" data-q="saver"><span>Data saver</span><small class="q-detail">360p · about 0.7 Mbit/s</small></button>`;
    } else {
      rows = `<div class="q-note">${plan && plan.mode === "direct" ? "This file plays as it is in this browser." : "Install ffmpeg on the server to change quality while streaming."}</div>`;
    }
    menu.innerHTML = verHtml + `<h4>${verHtml ? "Convert to" : "Quality"}</h4>` + rows
      + `<h4>Upscaling</h4><div class="q-note">Available in the Mac, Windows, Linux and Android apps</div>`
      + `<div class="q-foot"><a href="#" class="q-dev" data-dev>Default in Settings: ${esc((CHOICES.find((c) => c[0] === deviceDefault()) || CHOICES[0])[1])} ›</a></div>`;
    menu.onclick = (e) => {
      if (e.target.closest("[data-dev]")) { e.preventDefault(); return goSettings(); }
      const vb = e.target.closest("[data-ver]");
      if (vb) {
        menu.className = "pl-menu";
        const v = vers[+vb.dataset.ver];
        if (v && v.videoPath !== p.path) window.NimbusLinked.playVersion(title.id, v.videoPath);
        return;
      }
      const b = e.target.closest("[data-q]"); if (!b) return;
      menu.className = "pl-menu";
      choose(b.dataset.q);
    };
  }

  const badge = (cls) => {
    const b = document.createElement("button");
    b.className = cls + " pl-qbadge"; b.type = "button"; b.title = "Quality";
    b.innerHTML = `<span class="pl-qtext">Quality</span><svg class="pl-qconv" viewBox="0 0 24 24" width="12" height="12" aria-hidden="true"><path d="M20 12a8 8 0 0 1-14 5.3M4 12a8 8 0 0 1 14-5.3M18 3v4h-4M6 21v-4h4" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
    return b;
  };

  function addButton() {
    const root = document.getElementById("player"), p = player();
    if (p && p.video) watchVideo(p.video);
    const subs = root && root.querySelector('.pl-controls .pl-btn[data-a="subs"]');
    if (!subs || subs.parentNode.querySelector(".pl-quality-btn")) return;
    // right group: Quality · subtitles · Episodes · next · full screen (always far right)
    const b = badge("pl-btn pl-quality-btn");
    b.addEventListener("click", (e) => { e.stopPropagation(); openMenu("bottom"); });
    subs.parentNode.insertBefore(b, subs);
    const top = root.querySelector(".pl-top");
    if (top && !top.querySelector(".pl-qtop")) {
      const t = badge("pl-qtop");
      t.addEventListener("click", (e) => { e.stopPropagation(); openMenu("top"); });
      top.appendChild(t);
    }
    paintBadges();
  }

  function watch() {
    if (window.NimbusApp) return;   // the Mac app plays in its own native player
    const root = document.getElementById("player") || document.body;
    new MutationObserver(addButton).observe(root, { childList: true, subtree: true });
    addButton();
  }

  /* ---- Settings → Playback */
  const NAMES = [["auto", "Auto (fits the connection)"], ["highest", "Highest available"], ["original", "Original (no conversion)"], ["2160p", "4K"], ["1080p", "1080p"], ["720p", "720p"], ["480p", "480p"], ["saver", "Data saver"]];
  function mountSettings(body) {
    if (!body || body.querySelector(".q-settings")) return;
    const sec = document.createElement("section");
    sec.className = "q-settings set-card";
    const after = body.querySelector(".nl-audio");
    if (after && after.nextSibling) body.insertBefore(sec, after.nextSibling); else body.prepend(sec);
    const sel = (key, val) => `<select data-k="${key}">${NAMES.map(([id, n]) => `<option value="${id}" ${id === val ? "selected" : ""}>${n}</option>`).join("")}</select>`;
    const devRow = () => `
        <label class="q-row q-dev-row"><span><b>Quality</b><small>${esc((CHOICES.find((c) => c[0] === profileDefault()) || CHOICES[0])[2])}. For this profile on every device; each player's Quality menu changes it for one film.</small></span>
          <select data-dev-default>${CHOICES.map(([id, n]) => `<option value="${id}" ${id === profileDefault() ? "selected" : ""}>${n}${id === "auto" ? " (default)" : ""}</option>`).join("")}</select></label>
        <label class="q-row q-dev-row"><span><b>On this device</b><small>${deviceOverride() ? "Used here instead of the profile's choice" : "Follows the profile's choice"}</small></span>
          <select data-dev-override><option value="">Same as profile</option>${CHOICES.map(([id, n]) => `<option value="${id}" ${id === deviceOverride() ? "selected" : ""}>${n}</option>`).join("")}</select></label>`;
    const draw = (s, msg) => {
      const c = (s && s.caps) || {};
      sec.innerHTML = `
        <h3>Playback · quality ${s && c.ffmpeg === false ? `<span class="chip-na">needs ffmpeg</span>` : ""}</h3>
        <p class="q-help">Auto changes the quality with your connection so films don't stop to buffer. The server converts as it streams; your files are never changed.</p>
        ${devRow()}
        ${s ? `
        <label class="q-row"><span><b>Native players on home Wi-Fi</b><small>The Mac and phone apps connected to this server · Original plays the file untouched</small></span>${sel("lanDefault", s.lanDefault)}</label>
        <label class="q-row"><span><b>Native players away from home</b><small>Over the internet or Tailscale</small></span>${sel("remoteDefault", s.remoteDefault)}</label>
        <label class="q-row"><span><b>Conversions at once</b><small>More needs a faster server</small></span>
          <select data-k="maxConcurrent">${[1, 2, 3, 4, 6, 8].map((n) => `<option ${n === s.maxConcurrent ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <label class="q-row q-check"><span><b>Hardware encoding</b><small>${c.h264_videotoolbox ? "Uses the Mac's video chip: fast and cool" : "Not available on this server — the processor does the work"}</small></span>
          <input type="checkbox" data-k="hardware" ${s.hardware && c.h264_videotoolbox ? "checked" : ""} ${c.h264_videotoolbox ? "" : "disabled"}></label>` : ""}
        <p class="q-msg">${esc(msg || "")}</p>`;
    };
    let last = null;
    const admin = typeof CAN_ADMIN !== "undefined" && CAN_ADMIN;   // the server's conversion settings: owner / admins only
    const load = () => !admin ? Promise.resolve() : fetch("/api/stream/settings", { cache: "no-store" }).then((r) => r.json()).then((s) => { last = s && s.lanDefault ? s : null; draw(last); }).catch(() => draw(null));
    sec.addEventListener("change", (e) => {
      const d = e.target.closest("[data-dev-default]");
      if (d) { setDeviceDefault(d.value); draw(last, "Saved"); return; }
      const o = e.target.closest("[data-dev-override]");
      if (o) { setDeviceOverride(o.value || null); draw(last, "Saved for this device"); return; }
      const el = e.target.closest("[data-k]"); if (!el) return;
      const k = el.dataset.k, val = k === "hardware" ? el.checked : k === "maxConcurrent" ? parseInt(el.value, 10) : el.value;
      post("/api/stream/settings", { [k]: val }).then(() => fetch("/api/stream/settings", { cache: "no-store" }).then((r) => r.json()).then((s) => { last = s; draw(s, "Saved"); }))
        .catch((err) => { const m = sec.querySelector(".q-msg"); if (m) m.textContent = err.message; });
    });
    draw(null); load();
  }

  window.NimbusQuality = { mountSettings, choose, prepare, deviceDefault, profileDefault, setDeviceDefault, setDeviceOverride, openMenu, levels, state: ctl };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", watch); else watch();
})();
