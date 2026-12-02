/* Nimbus "Transparent" theme (Settings → Appearance).
   The window itself turns see-through so the desktop shows behind the app, like a translucent browser window. It is a
   setting of THIS device (localStorage), not of the profile: one person may want it on the laptop and not on the TV.

   How it works:
   - The colour scheme (theme.js) writes solid colours into --bg, --bg-elev, --surface…; when Transparent is on, this file
     rewrites those same tokens with an alpha, so every panel that already uses them turns translucent without touching
     each stylesheet. Text, posters, artwork and video stay solid.
   - In the Nimbus apps (Mac, Windows, Linux) the page posts {action:"glass", on, opacity, blur} over the bridge and the
     app makes its window transparent (with the system's blur behind it where there is one). The app answers with a
     "nimbus:glass" event saying whether real transparency is available ({real, note}).
   - In a plain browser a page can't see the desktop, so the look is emulated: frosted panels over the page's own
     colours (html[data-glass="emulated"]).
   This file loads in <head> right after theme.js, so the first paint already has the right look. */
(function () {
  "use strict";
  const KEY = "nimbus.glass.v1";
  const DEF = { on: false, opacity: 0.65, blur: true };
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const inApp = () => !!(window.NimbusApp && window.NimbusApp.native);
  let st = read();
  let hostInfo = null;   // last answer from the app: {real:boolean, note?:string, restart?:boolean}

  function read() {
    try {
      const v = JSON.parse(localStorage.getItem(KEY) || "null") || {};
      return { on: !!v.on, opacity: clamp(+v.opacity || DEF.opacity, 0.4, 0.85), blur: v.blur !== false };
    } catch (e) { return Object.assign({}, DEF); }
  }
  function write() { try { localStorage.setItem(KEY, JSON.stringify(st)); } catch (e) { /* storage unavailable */ } }

  // theme.js keeps the solid colours in --x-rgb; rebuild the colour tokens from those with an alpha.
  const TOKENS = [["--bg", "--bg-rgb", "page"], ["--bg-deep", "--bg-deep-rgb", "page"], ["--bg-elev", "--bg-elev-rgb", "panel"],
                  ["--surface", "--surface-rgb", "panel"], ["--surface-2", "--surface-2-rgb", "panel2"]];
  function apply() {
    const root = document.documentElement;
    if (!st.on) {
      delete root.dataset.glass;
      root.style.removeProperty("--glass-page-a"); root.style.removeProperty("--glass-panel-a"); root.style.removeProperty("--glass-blur");
      // put the solid colours back (theme.js owns them)
      try { if (window.NimbusTheme && window.NimbusTheme.tokens) for (const [k, v] of Object.entries(window.NimbusTheme.tokens)) root.style.setProperty(k, v); } catch (e) { /* ignore */ }
      return;
    }
    const mode = inApp() && !(hostInfo && hostInfo.real === false) ? "real" : "emulated";
    root.dataset.glass = mode;
    root.dataset.glassBlur = st.blur ? "1" : "0";
    // page = the window background; panels sit a little more solid so their text always has something behind it
    const page = mode === "real" ? st.opacity : clamp(st.opacity + 0.2, 0.6, 0.95);
    const panel = clamp(st.opacity + 0.15, 0.55, 0.92), panel2 = clamp(st.opacity + 0.22, 0.6, 0.95);
    const a = { page, panel, panel2 };
    const cs = getComputedStyle(root);
    for (const [tok, rgbTok, kind] of TOKENS) {
      const rgb = (root.style.getPropertyValue(rgbTok) || cs.getPropertyValue(rgbTok) || "").trim();
      if (/^\d+\s*,\s*\d+\s*,\s*\d+$/.test(rgb)) root.style.setProperty(tok, `rgba(${rgb},${a[kind].toFixed(3)})`);
    }
    root.style.setProperty("--glass-page-a", page.toFixed(3));
    root.style.setProperty("--glass-panel-a", panel.toFixed(3));
    root.style.setProperty("--glass-blur", st.blur ? "22px" : "0px");
  }

  let lastPost = "";
  function postApp(force) {
    if (!inApp()) return;
    try {
      const h = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.nimbus;
      if (!h) return;
      const m = { action: "glass", on: st.on, opacity: +st.opacity.toFixed(2), blur: st.blur };
      const k = JSON.stringify(m);
      if (!force && k === lastPost) return;
      lastPost = k; h.postMessage(m);
    } catch (e) { /* not in the app */ }
  }

  function set(patch) {
    st = Object.assign({}, st, patch);
    st.opacity = clamp(+st.opacity || DEF.opacity, 0.4, 0.85);
    write(); apply(); postApp(); refreshUI();
  }

  // the app tells us whether the window can really be see-through here (e.g. Linux without a compositor can't)
  document.addEventListener("nimbus:glass", (e) => {
    hostInfo = (e && e.detail) || null;
    apply(); refreshUI();
  });
  // theme.js rewrites the solid tokens on every scheme change: re-apply the alpha on top
  function hookTheme() {
    if (window.NimbusTheme && typeof window.NimbusTheme.onChange === "function" && !hookTheme.done) {
      hookTheme.done = true;
      window.NimbusTheme.onChange(() => apply());
    }
  }

  /* ------------------------------------------------------------------ settings UI (Appearance) */
  const uis = new Set();
  function controls() {
    const box = document.createElement("div");
    box.className = "gl-field th-field";
    box.innerHTML = `
      <div class="gl-head"><span class="th-label">Transparent</span>
        <label class="gl-switch"><input type="checkbox" class="gl-on" aria-label="Transparent"><span></span></label></div>
      <p class="gl-note sub"></p>
      <div class="gl-more">
        <label class="gl-row"><span>Background opacity <b class="gl-val"></b></span>
          <input type="range" class="gl-op" min="40" max="85" step="5" aria-label="Background opacity"></label>
        <label class="gl-row gl-blur-row"><span>Blur what's behind</span>
          <label class="gl-switch"><input type="checkbox" class="gl-blur" aria-label="Blur what's behind"><span></span></label></label>
      </div>`;
    box.querySelector(".gl-on").addEventListener("change", (e) => set({ on: e.target.checked }));
    box.querySelector(".gl-op").addEventListener("input", (e) => set({ opacity: +e.target.value / 100 }));
    box.querySelector(".gl-blur").addEventListener("change", (e) => set({ blur: e.target.checked }));
    uis.add(box); refreshUI();
    return box;
  }
  function note() {
    if (!inApp()) return "Frosted panels in this browser. Full transparency, with your desktop showing through, works in the Nimbus apps.";
    if (hostInfo && hostInfo.real === false) return hostInfo.note || "This computer can't show windows see-through, so Nimbus uses frosted panels instead.";
    if (hostInfo && hostInfo.restart) return "Your desktop shows through the Nimbus window. Restart Nimbus to finish switching.";
    return "Your desktop shows through the Nimbus window. Saved on this device only.";
  }
  function refreshUI() { for (const u of [...uis]) { if (!u.isConnected && u.dataset.mounted) uis.delete(u); else { if (u.isConnected) u.dataset.mounted = "1"; refreshOne(u); } } }
  function refreshOne(ui) {
    const on = ui.querySelector(".gl-on"), op = ui.querySelector(".gl-op"), bl = ui.querySelector(".gl-blur");
    on.checked = st.on;
    if (document.activeElement !== op) op.value = String(Math.round(st.opacity * 100));
    ui.querySelector(".gl-val").textContent = Math.round(st.opacity * 100) + "%";
    bl.checked = st.blur;
    ui.querySelector(".gl-more").classList.toggle("hidden", !st.on);
    ui.querySelector(".gl-blur-row").classList.toggle("hidden", !inApp() || (hostInfo && hostInfo.blur === false));
    ui.querySelector(".gl-note").textContent = note();
  }

  window.NimbusGlass = { controls, get state() { return Object.assign({}, st); }, set, apply, get host() { return hostInfo; } };

  // first paint: theme.js has already written the solid tokens
  hookTheme(); apply();
  document.addEventListener("DOMContentLoaded", () => { hookTheme(); apply(); postApp(true); });
  // the Mac app re-sends its state after a reload/navigation; ask again once the bridge is surely up
  window.addEventListener("load", () => postApp(true));
})();
