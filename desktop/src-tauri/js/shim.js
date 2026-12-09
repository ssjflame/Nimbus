// Copied from app/Sources/Nimbus/Web/BridgeScripts.swift (the Mac app's fallback shim) — keep the two in step.
(function () {
  if (window.__nimbusNativeShim) return;
  window.__nimbusNativeShim = true;
  var N = window.NimbusNative = window.NimbusNative || {};
  function post(m) { try { window.webkit.messageHandlers.nimbus.postMessage(m); return true; } catch (e) { return false; } }
  N.post = post;
  if (typeof N.onProgress !== "function") {
    N.onProgress = function (p) {
      try {
        if (p && p.path && p.duration > 0 && typeof setProg === "function") setProg(p.path, p.position, p.duration, p.titleId);
        if (p && (p.event === "closed" || p.event === "ended" || p.event === "pause") && typeof flushState === "function") flushState(true);
      } catch (e) { console.warn("[Nimbus app] progress", e); }
    };
  }
  if (typeof N.onAudioChosen !== "function") {
    N.onAudioChosen = function (c) {
      try {
        if (!c || !c.lang || !window.NimbusLang) return;
        var t = (typeof LIB !== "undefined" && LIB || []).find(function (x) { return x.id === c.titleId; });
        if (t) window.NimbusLang.rememberShow(t, c.lang);
      } catch (e) { console.warn("[Nimbus app] audio choice", e); }
    };
  }
  if (typeof N.onClosed !== "function") {
    N.onClosed = function () {
      try {
        if (typeof overlayPauseHero === "function") overlayPauseHero(false);
        if (location.hash.indexOf("#/watch") === 0) history.back();
        else if (typeof route === "function") route(true);
      } catch (e) {}
    };
  }
  // Keep the Mac awake only while the main web player (#player) is playing a library video —
  // hero trailers, hover previews and modal trailers live outside #player and are ignored.
  (function () {
    var awake = false;
    function mainVideoPlaying() {
      var vs = document.querySelectorAll("#player video");
      for (var i = 0; i < vs.length; i++) { var v = vs[i]; if (!v.paused && !v.ended) return true; }
      return false;
    }
    function sync() {
      var p = mainVideoPlaying();
      if (p !== awake) { awake = p; post({ action: "playback", playing: p }); }
    }
    ["play", "playing", "pause", "ended", "emptied", "abort", "error"].forEach(function (ev) {
      document.addEventListener(ev, function (e) {
        var t = e.target;
        if (t && t.tagName === "VIDEO" && t.closest && t.closest("#player")) setTimeout(sync, 0);
      }, true);
    });
    // The player can be torn down without a pause event (closing it removes the <video>).
    setInterval(function () { if (awake) sync(); }, 5000);
    window.addEventListener("pagehide", function () { if (awake) { awake = false; post({ action: "playback", playing: false }); } });
  })();
  function enabled() { return !!(window.NimbusApp && window.NimbusApp.nativePlayer) && !N.handlesBridge; }
  function abs(u) { if (!u) return null; try { return new URL(u, location.href).href; } catch (e) { return u; } }
  function mediaUrl(path) { return location.origin + "/media/" + path.split("/").map(encodeURIComponent).join("/"); }
  function subs(x) {
    return ((x && x.subtitles) || []).map(function (s) {
      return { url: abs(s.url), label: s.label || s.lang || "Subtitles", lang: s.lang || "", offset: +s.offset || 0, path: s.path || "" };
    });
  }
  function epProgress(path) {
    try {
      var pr = typeof getProg === "function" ? getProg(path) : null;
      return pr && pr.d ? { t: +pr.t || 0, d: +pr.d || 0, done: !!pr.done } : null;
    } catch (e) { return null; }
  }
  function isRemote(t) {
    try { var f = typeof folderOf === "function" ? folderOf(t) : null; return !!(f && f.remote); } catch (e) { return false; }
  }
  function item(t, e) {
    var path = e ? e.videoPath : t.videoPath;
    if (!path) return null;
    var raw = e ? e.video : t.video;
    return {
      id: path, path: path,
      url: raw && raw.indexOf("/media/") === 0 ? abs(raw) : mediaUrl(path),
      title: t.title || "",
      subtitle: e ? ("S" + e.season + ":E" + e.episode + (e.title ? " “" + e.title + "”" : "")) : (t.year ? String(t.year) : ""),
      season: e ? e.season : null, episode: e ? e.episode : null, episodeTitle: e ? (e.title || null) : null,
      thumb: e && e.thumb ? abs(e.thumb) : null,
      localPath: (e ? e.localPath : t.localPath) || null,
      overview: e ? (e.description || null) : null, runtime: e ? (e.runtime || null) : null,
      progress: epProgress(path), remote: isRemote(t),
      skipIntro: (e && e.skipIntro) || t.skipIntro || null,
      subtitles: subs(e || t)
    };
  }
  function subStyleNow() {
    try {
      var s = (typeof STATE !== "undefined" && STATE && STATE.prefs && STATE.prefs.subStyle) || null;
      if (!s) s = JSON.parse(localStorage.getItem("ember.subStyle") || "null");
      return s && typeof s === "object" ? s : null;
    } catch (e) { return null; }
  }
  function build(t, ep, from) {
    var items = [], current = 0;
    if (t.type === "show") {
      var eps = (t.episodes || []).filter(function (e) { return e && e.videoPath; });
      eps.forEach(function (e, i) { var it = item(t, e); if (it) { if (ep && e.videoPath === ep.videoPath) current = items.length; items.push(it); } });
    } else {
      var it = item(t, null); if (it) items.push(it);
    }
    if (!items.length) return null;
    var path = items[current].path, start = 0;
    if (from != null) start = +from || 0;
    else if (typeof getProg === "function") { var pr = getProg(path); if (pr && pr.d && pr.t / pr.d < 0.95) start = pr.t; }
    return { action: "play", v: 1, titleId: t.id, title: t.title || "", type: t.type, start: start, current: current, items: items,
             backdrop: abs(t.backdrop || null), logo: abs(t.logo || null), subStyle: subStyleNow(),
             audioPrefs: (window.NimbusLang && window.NimbusLang.bridgePrefs(t)) || null,
             themeAccent: (window.NimbusTheme && window.NimbusTheme.accentHex) || null,
             // desktop player (Windows / Linux): the device's quality default, upscaling settings, subtitle style mode
             quality: (window.NimbusQuality && window.NimbusQuality.deviceDefault && window.NimbusQuality.deviceDefault()) || null,
             upscale: upscaleNow(), subMode: lsGet("nimbus.subMode") === "nimbus" ? "nimbus" : "original",
             animated: (t.genres || []).some(function (g) { return /^(animation|anime)$/i.test(String(g && g.name || g)); }),
             profile: (function () { try { return (typeof PROFILE !== "undefined" && PROFILE && PROFILE.id) || null; } catch (e) { return null; } })() };
  }
  function lsGet(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  // Upscaling (device setting, schema in API_NOTES "Upscaling settings schema"): phones default to "only while charging".
  function upscaleNow() {
    var U = window.NimbusUpscale && window.NimbusUpscale.settings && window.NimbusUpscale.settings();
    if (U && U.mode) return { mode: U.mode, preset: U.preset || "auto", when: U.when || "always" };
    return { mode: lsGet("nimbus.upscale.mode") || "auto", preset: lsGet("nimbus.upscale.preset") || "auto", when: lsGet("nimbus.upscale.when") || "always" };
  }
  var orig = window.openPlayer;
  if (typeof orig !== "function") return;
  var last = null;
  // the native player couldn't play it (broken install, unsupported address): fall back to the web player
  N.onFailed = function (info) {
    try {
      console.warn("[Nimbus app] native player failed — using the web player", info);
      if (last) { var a = last; last = null; window.__nimbusSkipNative = true; try { window.openPlayer.apply(window, a); } finally { window.__nimbusSkipNative = false; } }
    } catch (e) {}
  };
  window.openPlayer = function (t, ep, from) {
    try {
      // in a watch party everyone uses the web player, whose clock the party keeps in sync (party.js)
      if (enabled() && !window.__nimbusSkipNative && !(window.NimbusParty && window.NimbusParty.active) && t && t.available) {
        last = [t, ep, from];
        var req = build(t, ep, from);
        if (req && post(req)) {
          try { if (typeof hidePreview === "function") hidePreview(true); } catch (e) {}
          try { if (typeof stopPreviews === "function") stopPreviews(); } catch (e) {}
          try { if (typeof closeModal === "function") closeModal(true); } catch (e) {}
          try { if (typeof overlayPauseHero === "function") overlayPauseHero(true); } catch (e) {}
          try { if (typeof bumpPlays === "function") bumpPlays(t.id); } catch (e) {}
          return;
        }
      }
    } catch (e) { console.warn("[Nimbus app] native player unavailable — using the web player", e); }
    return orig.apply(this, arguments);
  };
})();

