// Runs before the page's own scripts in the Nimbus window (Windows / Linux desktop app).
// It gives the web UI the same bridge the Mac app provides (app/BRIDGE.md): window.NimbusApp and
// window.webkit.messageHandlers.nimbus.postMessage(obj). The app fills in the two placeholders below when it starts.
(function () {
  if (window.top !== window) return;              // never inside frames (trailers)
  if (window.__nimbusDesktop) return;
  window.__nimbusDesktop = true;
  var S = __STATE__;

  function invoke(msg) {
    try {
      var t = window.__TAURI_INTERNALS__ || (window.__TAURI__ && window.__TAURI__.core);
      return t.invoke("bridge", { msg: msg });
    } catch (e) { return Promise.reject(e); }
  }
  function apply(r) {
    if (!r || typeof r !== "object") return r;
    if (r.state && typeof r.state === "object") {
      Object.assign(window.NimbusApp, r.state);
      try { document.dispatchEvent(new CustomEvent("nimbus:device")); } catch (e) {}
    }
    if (r.event) { try { document.dispatchEvent(new CustomEvent(r.event, { detail: r.detail || null })); } catch (e) {} }
    return r;
  }
  var handler = { postMessage: function (m) { invoke(m).then(apply).catch(function (e) { console.warn("[Nimbus desktop]", e); }); } };

  window.NimbusApp = Object.assign(window.NimbusApp || {}, {
    native: true, desktop: true, platform: S.platform, version: S.version,
    nativePlayer: !!S.mpv, spatialAudio: false,
    canPlay: S.mpv ? ["truehd", "dts", "dts-hd", "eac3", "ac3", "flac", "mkv", "hevc", "av1", "vp9", "hdr10"] : [],
    canSwitchServer: true, canConnectCode: true, deviceName: S.deviceName, client: S.client, lanServers: [], alsoServe: !!S.alsoServe,
    serverKind: S.serverKind
  });

  // window.webkit.messageHandlers.nimbus — on Linux (WebKitGTK) `window.webkit.messageHandlers` already exists and may
  // refuse new properties, so fall back to a wrapper that passes every other handler straight through.
  try {
    var wk = window.webkit;
    if (!wk || !wk.messageHandlers) {
      window.webkit = { messageHandlers: { nimbus: handler } };
    } else {
      try { wk.messageHandlers.nimbus = handler; } catch (e) {}
      if (wk.messageHandlers.nimbus !== handler) {
        var real = wk.messageHandlers;
        var mh = new Proxy({}, { get: function (_t, k) { return k === "nimbus" ? handler : real[k]; }, has: function (_t, k) { return k === "nimbus" || k in real; } });
        var wrapped = new Proxy({}, { get: function (_t, k) { return k === "messageHandlers" ? mh : wk[k]; }, has: function (_t, k) { return k in wk; } });
        Object.defineProperty(window, "webkit", { value: wrapped, configurable: true, writable: true });
      }
    }
  } catch (e) { console.warn("[Nimbus desktop] bridge", e); }
  window.__nimbusDesktopBridge = handler;

  // small notices (same look in every theme: they use the page's own colour variables when present)
  function toast(id, text, label, action) {
    try {
      if (document.getElementById(id)) return;
      var el = document.createElement("div");
      el.id = id;
      el.setAttribute("role", "status");
      el.style.cssText = "position:fixed;left:20px;bottom:20px;z-index:2147483000;max-width:420px;padding:14px 16px;border-radius:12px;" +
        "background:var(--surface-2,#1b1f2a);color:var(--text,#fff);font:14px/1.45 system-ui,sans-serif;box-shadow:0 12px 40px rgba(0,0,0,.45);" +
        "border:1px solid rgba(255,255,255,.08);display:flex;gap:12px;align-items:flex-start";
      var p = document.createElement("div"); p.textContent = text; p.style.flex = "1";
      el.appendChild(p);
      if (label) {
        var b = document.createElement("button");
        b.type = "button"; b.textContent = label;
        b.style.cssText = "border:0;border-radius:8px;padding:6px 12px;font:600 13px system-ui,sans-serif;cursor:pointer;background:var(--accent,#6aa8ff);color:#0b0d12;white-space:nowrap";
        b.onclick = function () { try { action(); } catch (e) {} el.remove(); };
        el.appendChild(b);
      }
      var x = document.createElement("button");
      x.type = "button"; x.setAttribute("aria-label", "Dismiss"); x.textContent = "×";
      x.style.cssText = "border:0;background:none;color:inherit;font-size:18px;line-height:1;cursor:pointer;opacity:.7;padding:0 2px";
      x.onclick = function () { el.remove(); };
      el.appendChild(x);
      (document.body || document.documentElement).appendChild(el);
    } catch (e) {}
  }
  window.__nimbusDesktopToast = function (text, label, url) {
    toast("nimbusDesktopNote", text, label, function () { handler.postMessage({ action: "openExternal", url: url }); });
  };
  function once(key) {
    try { if (localStorage.getItem(key)) return false; localStorage.setItem(key, "1"); return true; } catch (e) { return true; }
  }
  function notices() {
    if (S.debug) return;
    if (S.serverKind === "rust" && once("nimbus.desktop.preview." + S.version)) {
      toast("nimbusDesktopPreview", "Preview: this computer runs Nimbus on the new Rust core. Not there yet: " + S.missing + ".", "What works", function () {
        handler.postMessage({ action: "openExternal", url: "https://github.com/ssjflame/Nimbus/blob/main/server-rs/COMPAT.md" });
      });
    } else if (!S.mpv && once("nimbus.desktop.mpv." + S.version)) {
      toast("nimbusDesktopMpv", "Install mpv to play every format (TrueHD, DTS, HEVC, HDR) without converting. Until then Nimbus uses the built-in player.", "Get mpv", function () {
        handler.postMessage({ action: "openExternal", url: "https://mpv.io/installation/" });
      });
    }
  }

  function runShim() {
    try {
__SHIM__
    } catch (e) { console.warn("[Nimbus desktop] shim", e); }
  }
  function ready() {
    invoke({ action: "hello" }).then(function (r) {
      apply(r);
      if (S.debug) toast("nimbusDesktopDiag", "bridge ok: " + JSON.stringify(r).slice(0, 160));
    }).catch(function (e) {
      console.warn("[Nimbus desktop] bridge", e);
      if (S.debug) toast("nimbusDesktopDiag", "bridge FAILED: " + String(e && e.message || e).slice(0, 300) + " | internals=" + typeof window.__TAURI_INTERNALS__ + " tauri=" + typeof window.__TAURI__ + " ipc=" + typeof window.ipc + " origin=" + location.origin);
    });
    var tries = 0;
    (function wait() {
      if (typeof window.openPlayer === "function") { runShim(); return; }
      if (++tries < 80) setTimeout(wait, 250);
    })();
    setTimeout(notices, 4000);
  }
  if (document.readyState === "complete") ready(); else window.addEventListener("load", ready);
})();
