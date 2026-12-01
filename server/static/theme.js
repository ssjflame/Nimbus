/* Nimbus colour schemes.
   One base colour → a whole palette (OKLCH maths, so every hue gets the same perceived brightness and text contrast).
   Tokens are CSS custom properties on <html>; style.css / filters.css read them. Netflix-red badges and BBFC
   rating colours are deliberately NOT themed.
   This file loads in <head> (before style.css paints) and applies the last-used theme from localStorage at once,
   so there is no flash of the default colours. app.js later calls NimbusTheme.load(STATE.prefs.theme) when a
   profile is chosen; changes are saved per profile in STATE.prefs.theme (and so are part of backups).
   Logo style (theme.logo = "standard" | "window"; unset = Window inside the macOS app, Standard in a browser):
   the Standard wordmark's sky gradient is hue-rotated towards the accent (--logo-filter), so it always sits in
   the scheme; the Window wordmark is a picture of the sky, so it keeps its real colours (only Mono greys it). */
(function () {
  "use strict";
  const LS_KEY = "nimbus.theme.v1";

  /* ---------------------------------------------------------------- colour maths (sRGB ⇄ OKLab ⇄ OKLCH) */
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const toLin = (c) => { c /= 255; return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); };
  const fromLin = (c) => 255 * (c <= 0.0031308 ? 12.92 * c : 1.055 * Math.pow(c, 1 / 2.4) - 0.055);
  function hexToRgb(hex) {
    let h = String(hex || "").trim().replace(/^#/, "");
    if (h.length === 3) h = h.split("").map((c) => c + c).join("");
    if (!/^[0-9a-f]{6}$/i.test(h)) return null;
    return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
  }
  const rgbToHex = (rgb) => "#" + rgb.map((v) => clamp(Math.round(v), 0, 255).toString(16).padStart(2, "0")).join("");
  function rgbToOklch([r, g, b]) {
    const R = toLin(r), G = toLin(g), B = toLin(b);
    const l = Math.cbrt(0.4122214708 * R + 0.5363325363 * G + 0.0514459929 * B);
    const m = Math.cbrt(0.2119034982 * R + 0.6806995451 * G + 0.1073969566 * B);
    const s = Math.cbrt(0.0883024619 * R + 0.2817188376 * G + 0.6299787005 * B);
    const L = 0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s;
    const A = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s;
    const Bb = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s;
    const C = Math.sqrt(A * A + Bb * Bb);
    let H = (Math.atan2(Bb, A) * 180) / Math.PI; if (H < 0) H += 360;
    return [L, C, H];
  }
  function oklchToRgbRaw(L, C, H) {
    const a = C * Math.cos((H * Math.PI) / 180), b = C * Math.sin((H * Math.PI) / 180);
    const l = Math.pow(L + 0.3963377774 * a + 0.2158037573 * b, 3);
    const m = Math.pow(L - 0.1055613458 * a - 0.0638541728 * b, 3);
    const s = Math.pow(L - 0.0894841775 * a - 1.291485548 * b, 3);
    return [
      4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
      -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
      -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
    ];
  }
  // reduce chroma until the colour fits in sRGB (keeps hue + lightness, like a good colour picker)
  function oklch(L, C, H) {
    let c = C;
    for (let i = 0; i < 24; i++) {
      const lin = oklchToRgbRaw(L, c, H);
      if (lin.every((v) => v >= -0.0005 && v <= 1.0005)) return lin.map(fromLin).map((v) => clamp(v, 0, 255));
      c *= 0.88;
    }
    return oklchToRgbRaw(L, 0, H).map(fromLin).map((v) => clamp(v, 0, 255));
  }
  const lum = (rgb) => { const [r, g, b] = rgb.map(toLin); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const contrast = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);

  /* ---------------------------------------------------------------- presets */
  const PRESETS = [
    { id: "nimbus", name: "Nimbus", base: "#5ab8ff", base2: "#8f8cff" },
    { id: "midnight", name: "Midnight", base: "#6b7cff", base2: "#b06bff" },
    { id: "ocean", name: "Ocean", base: "#2f8fff", base2: "#33d6ff" },
    { id: "teal", name: "Teal", base: "#2ec4b6", base2: "#3fa8ff" },
    { id: "mint", name: "Mint", base: "#5fe3a1", base2: "#2ec4b6" },
    { id: "forest", name: "Forest", base: "#4caf50", base2: "#a5d64c" },
    { id: "gold", name: "Gold", base: "#f5c542", base2: "#ff9f43" },
    { id: "sunset", name: "Sunset", base: "#ff8a4c", base2: "#ff5e8a" },
    { id: "ember", name: "Ember", base: "#ff5a36", base2: "#ffb347" },
    { id: "crimson", name: "Crimson", base: "#e50914", base2: "#ff4f7b" },
    { id: "rose", name: "Rose", base: "#ff4f7b", base2: "#ff8a5c" },
    { id: "sakura", name: "Sakura", base: "#ffa7c4", base2: "#c9a6ff" },
    { id: "plum", name: "Plum", base: "#b05cff", base2: "#ff6bd6" },
    { id: "lavender", name: "Lavender", base: "#b9a6ff", base2: "#8fb8ff" },
    { id: "slate", name: "Slate", base: "#8aa4c8", base2: "#a6b8d8" },
    { id: "mono", name: "Mono", base: "#bdbdbd", base2: "#ffffff" },
  ];
  const DEFAULT = { preset: "nimbus", base: "#5ab8ff", overrides: {}, home: "banner", tint: 0, glow: 1 };
  const NIMBUS_HUE = rgbToOklch(hexToRgb("#5ab8ff"))[2];

  /* ---------------------------------------------------------------- palette generator */
  function generate(theme) {
    const t = normalise(theme);
    const baseRgb = hexToRgb(t.base) || hexToRgb(DEFAULT.base);
    const [, C0, H0] = rgbToOklch(baseRgb);
    const mono = C0 < 0.03 || t.preset === "mono";
    // backgrounds: very low chroma tint of the hue (or of the advanced "background tint" colour)
    const bgSrc = hexToRgb(t.overrides.bg);
    const [, Cb, Hb] = bgSrc ? rgbToOklch(bgSrc) : [0, C0, H0];
    const tintC = mono && !bgSrc ? 0 : bgSrc ? clamp(Cb * 0.5, 0, 0.05) : clamp(C0 * 0.11, 0.006, 0.022);
    const H = bgSrc ? Hb : H0;
    const surf = (L, k = 1) => oklch(L, tintC * k, H);
    const bg = surf(0.183), bgDeep = surf(0.165), bgElev = surf(0.207, 1.1);
    let surface = surf(0.252, 1.15), surface2 = surf(0.29, 1.15), border = surf(0.36, 1);
    const sOv = hexToRgb(t.overrides.surface);
    if (sOv) { const [Ls, Cs, Hs] = rgbToOklch(sOv); surface = sOv; surface2 = oklch(Ls + 0.04, Cs, Hs); border = oklch(Ls + 0.11, Cs * 0.9, Hs); }
    const tOv = hexToRgb(t.overrides.text);
    const textC = mono ? 0 : tintC * 0.6;
    const text = tOv || [255, 255, 255];
    const tl = tOv ? rgbToOklch(tOv) : [1, 0, H];
    const textSoft = oklch(Math.min(tl[0], 1) * 0.92, tOv ? tl[1] : textC, tOv ? tl[2] : H);
    let textDim = oklch(Math.min(tl[0], 1) * 0.77, tOv ? tl[1] * 0.8 : textC * 1.4, tOv ? tl[2] : H);
    let textFaint = oklch(Math.min(tl[0], 1) * 0.64, tOv ? tl[1] * 0.6 : textC * 1.8, tOv ? tl[2] : H);
    // secondary text must stay readable on the darkest surface it sits on (dim ≥ 4.5:1, faint ≥ 3.2:1)
    const lift = (rgb, min) => { let [L, C, Hh] = rgbToOklch(rgb); let out = rgb; for (let i = 0; i < 25 && contrast(out, surface) < min; i++) { L = Math.min(1, L + 0.015); out = oklch(L, C, Hh); } return out; };
    textDim = lift(textDim, 4.5); textFaint = lift(textFaint, 3.2);
    // accent: keep the hue + chroma, lift lightness until it reads on the background (WCAG AA 4.5:1)
    const aSrc = hexToRgb(t.overrides.accent) || baseRgb;
    let [La, Ca, Ha] = rgbToOklch(aSrc);
    if (mono && !t.overrides.accent) Ca = 0;
    Ca = Math.min(Ca, 0.2);
    La = clamp(La, 0.62, 0.9);
    let accent = oklch(La, Ca, Ha);
    for (let i = 0; i < 20 && contrast(accent, bg) < 4.5; i++) { La = Math.min(0.97, La + 0.02); accent = oklch(La, Ca, Ha); }
    // second accent: each preset has a hand-picked partner hue (gradients, progress, chips); custom colours rotate +38°.
    // Matched to the accent's lightness so gradients don't dip, then lifted until it reads on the background (3:1).
    const preset = PRESETS.find((x) => x.id === t.preset);
    const p2 = !t.overrides.accent && preset && preset.base2 && preset.base.toLowerCase() === String(t.base).toLowerCase() ? hexToRgb(preset.base2) : null;
    let L2 = clamp(La - 0.02, 0.6, 0.92), C2 = Ca * 0.9, H2 = (Ha + 38) % 360;
    if (p2) { const [l2, c2, h2] = rgbToOklch(p2); L2 = clamp(Math.max(L2, l2 * 0.96), 0.6, 0.92); C2 = mono ? 0 : Math.min(c2, 0.2); H2 = h2; }
    let accent2 = oklch(L2, C2, H2);
    for (let i = 0; i < 20 && contrast(accent2, bg) < 3; i++) { L2 = Math.min(0.97, L2 + 0.02); accent2 = oklch(L2, C2, H2); }
    const accentSoft = oklch(Math.max(0.86, La), Ca * 0.45, Ha);
    const accentDeep = oklch(clamp(La - 0.14, 0.45, 0.8), Ca, (Ha + 20) % 360);
    // text that sits ON the accent (buttons): black or white, whichever contrasts more
    const onAccent = contrast(accent, [0, 0, 0]) >= contrast(accent, [255, 255, 255]) ? [0, 0, 0] : [255, 255, 255];
    const ambient = oklch(0.3, mono ? 0 : Math.min(C0, 0.06), H0);
    const logoRot = mono ? 0 : ((Ha - NIMBUS_HUE + 540) % 360) - 180;
    const hex = rgbToHex, trip = (c) => c.map((v) => Math.round(v)).join(",");
    return {
      vars: {
        "--bg": hex(bg), "--bg-rgb": trip(bg), "--bg-deep": hex(bgDeep), "--bg-deep-rgb": trip(bgDeep), "--bg-elev": hex(bgElev), "--bg-elev-rgb": trip(bgElev),
        "--surface": hex(surface), "--surface-rgb": trip(surface), "--surface-2": hex(surface2), "--surface-2-rgb": trip(surface2), "--border": hex(border),
        "--text": hex(text), "--text-rgb": trip(text), "--text-soft": hex(textSoft), "--text-dim": hex(textDim), "--text-faint": hex(textFaint),
        "--muted": hex(textDim),
        "--accent": hex(accent), "--accent-rgb": trip(accent), "--accent-2": hex(accent2), "--accent-2-rgb": trip(accent2),
        "--accent-grad": `linear-gradient(135deg, ${hex(accent)} 0%, ${hex(accent2)} 100%)`, "--accent-soft": hex(accentSoft), "--accent-deep": hex(accentDeep), "--on-accent": hex(onAccent),
        "--focus": hex(accentSoft), "--progress": hex(accent), "--chip-on": hex(accent), "--badge-bg": hex(surface2),
        "--amb-fallback": hex(ambient), "--amb-strength": String(t.home === "plain" ? 0 : t.glow),
        "--logo-filter": mono ? "saturate(0) brightness(1.15)" : `hue-rotate(${logoRot.toFixed(0)}deg)`,
        "--logo-filter-window": mono ? "saturate(0) brightness(1.15)" : "none",
      },
      native: { accent: hex(accent), accent2: hex(accent2), bg: hex(bg), bgElev: hex(bgElev), surface: hex(surface), surface2: hex(surface2),
                text: hex(text), textDim: hex(textDim), onAccent: hex(onAccent) },
      ambientRgb: ambient, accentRgb: accent, hue: H0, mono,
      contrast: { accentOnBg: +contrast(accent, bg).toFixed(2), textDimOnBg: +contrast(textDim, bg).toFixed(2), textFaintOnBg: +contrast(textFaint, bg).toFixed(2), accent2OnBg: +contrast(accent2, bg).toFixed(2), textDimOnSurface: +contrast(textDim, surface).toFixed(2), textFaintOnSurface: +contrast(textFaint, surface).toFixed(2) },
    };
  }

  function normalise(theme) {
    const t = Object.assign({}, DEFAULT, theme || {});
    t.overrides = {};
    for (const [k, v] of Object.entries((theme && theme.overrides) || {})) if (["accent", "bg", "surface", "text"].includes(k) && hexToRgb(v)) t.overrides[k] = rgbToHex(hexToRgb(v));
    if (!hexToRgb(t.base)) { const p = PRESETS.find((x) => x.id === t.preset); t.base = p ? p.base : DEFAULT.base; }
    if (!["banner", "theme", "plain"].includes(t.home)) t.home = "banner";
    t.tint = clamp(+t.tint || 0, 0, 1);
    if (t.logo !== "standard" && t.logo !== "window") delete t.logo;
    t.glow = clamp(t.glow === undefined || t.glow === null || isNaN(+t.glow) ? 1 : +t.glow, 0, 1.5);
    return t;
  }

  /* ---------------------------------------------------------------- logo style */
  const inMacApp = () => { try { return !!window.webkit.messageHandlers.nimbus; } catch (e) { return false; } };
  const logoStyle = () => current.logo || (inMacApp() ? "window" : "standard");

  /* ---------------------------------------------------------------- apply / persist */
  let current = normalise(null), currentGen = null;
  function apply(theme) {
    current = normalise(theme);
    currentGen = generate(current);
    const root = document.documentElement;
    for (const [k, v] of Object.entries(currentGen.vars)) root.style.setProperty(k, v);
    root.dataset.theme = current.preset || "custom";
    root.dataset.home = current.home;
    root.dataset.logo = logoStyle();
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", currentGen.vars["--bg"]);
    try { localStorage.setItem(LS_KEY, JSON.stringify(current)); } catch (e) { /* storage can be unavailable */ }
    // re-run the hero ambient with the new tokens (the hook below is read by app.js's setPalette)
    try { if (typeof window.reapplyAmbient === "function") window.reapplyAmbient(); } catch (e) { /* ignore */ }
    listeners.forEach((fn) => { try { fn(current); } catch (e) { /* ignore */ } });
    return current;
  }
  const listeners = [];
  let saveT = null;
  function save(theme) {
    apply(theme);
    clearTimeout(saveT);
    saveT = setTimeout(() => {
      try { if (typeof window.NimbusTheme.persist === "function") window.NimbusTheme.persist(current); } catch (e) { /* ignore */ }
    }, 350);
  }
  function load(theme) { if (theme && typeof theme === "object") apply(theme); else apply(readCache() || DEFAULT); }
  function readCache() { try { return JSON.parse(localStorage.getItem(LS_KEY) || "null"); } catch (e) { return null; } }

  /* ---------------------------------------------------------------- ambient hook for app.js (setPalette)
     Banner mode: the art's colours, optionally pulled towards the theme hue. Theme mode: glows in the theme's own
     hues. Plain: no glow (CSS --amb-strength = 0). Returns an array of five [r,g,b]. */
  function ambient(pal) {
    const g = currentGen || generate(current);
    if (current.home === "theme" || (!pal && current.home !== "plain")) {
      const [, C, H] = rgbToOklch(g.accentRgb);
      const c = g.mono ? 0 : Math.max(0.05, Math.min(C, 0.14));
      return [H - 22, H + 22, H, H - 10, H + 12].map((h) => oklch(0.5, c, (h + 360) % 360));
    }
    if (current.home === "plain") return [0, 1, 2, 3, 4].map(() => g.ambientRgb);
    if (!current.tint) return pal;
    const tgt = oklch(0.5, g.mono ? 0 : 0.1, g.hue);
    return pal.map((rgb) => mix(rgb, tgt, current.tint));
  }

  /* ---------------------------------------------------------------- settings UI */
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  function build() {
    const t = current;
    const sw = PRESETS.map((p) => {
      const gp = generate({ preset: p.id, base: p.base });
      return `<button type="button" class="th-sw${t.preset === p.id ? " on" : ""}" data-preset="${p.id}" title="${esc(p.name)}" aria-label="${esc(p.name)}"
        style="--sw-a:${gp.vars["--accent"]};--sw-b:${gp.vars["--accent-2"]};--sw-bg:${gp.vars["--surface"]}"><span class="th-sw-chip"></span><span class="th-sw-name">${esc(p.name)}</span></button>`;
    }).join("");
    const ov = t.overrides;
    const ovRow = (key, label, fallbackVar) => `<label class="th-ov"><span>${label}</span>
      <input type="color" data-ov="${key}" value="${hexToRgb(ov[key]) ? ov[key] : (currentGen ? currentGen.vars[fallbackVar] : "#5ab8ff")}">
      <button type="button" class="th-ov-reset${ov[key] ? "" : " hidden"}" data-reset="${key}" aria-label="Reset ${label}">Reset</button></label>`;
    const wrap = document.createElement("section");
    wrap.className = "th-panel";
    wrap.innerHTML = `
      <div class="th-grid" role="radiogroup" aria-label="Colour scheme">${sw}</div>
      <div class="th-custom">
        <label class="th-pick"><input type="color" class="th-native" value="${esc(rgbToHex(hexToRgb(t.base) || [90, 184, 255]))}" aria-label="Pick any colour"><span>Pick any colour</span></label>
        <label class="th-hex"><span>#</span><input type="text" class="th-hexin" maxlength="7" spellcheck="false" value="${esc((t.base || "").replace(/^#/, ""))}" aria-label="Colour code"></label>
      </div>
      <div class="th-preview" aria-hidden="true">
        <div class="th-pv-card"><div class="th-pv-art"></div><div class="th-pv-bar"><i></i></div></div>
        <div class="th-pv-side"><span class="th-pv-title">Preview</span><span class="th-pv-sub">Buttons, chips and progress use your colour</span>
          <div class="th-pv-btns"><span class="th-pv-btn">▶ Play</span><span class="th-pv-chip on">Series</span><span class="th-pv-chip">Films</span></div></div>
      </div>
      <div class="th-field th-logo"><span class="th-label">Logo style</span>
        <div class="th-seg" role="radiogroup" aria-label="Logo style">
          <button type="button" data-logo="standard" class="${logoStyle() === "standard" ? "on" : ""}">Standard</button>
          <button type="button" data-logo="window" class="${logoStyle() === "window" ? "on" : ""}">Window</button>
        </div></div>
      <details class="th-adv disc"${t.overrides && Object.keys(t.overrides).length ? " open" : ""}>
        <summary><span class="disc-chev" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M9 5.5l6.5 6.5L9 18.5"/></svg></span>Advanced</summary>
        <div class="th-adv-body">
          <div class="th-ovs">${ovRow("accent", "Accent", "--accent")}${ovRow("bg", "Background tint", "--bg")}${ovRow("surface", "Panels & cards", "--surface")}${ovRow("text", "Text", "--text")}</div>
          <div class="th-field"><span class="th-label">Home background</span>
            <div class="th-seg" role="radiogroup">
              <button type="button" data-home="banner" class="${t.home === "banner" ? "on" : ""}">From banner</button>
              <button type="button" data-home="theme" class="${t.home === "theme" ? "on" : ""}">Theme colours</button>
              <button type="button" data-home="plain" class="${t.home === "plain" ? "on" : ""}">Plain</button>
            </div></div>
          <label class="th-field th-tint${t.home === "banner" ? "" : " hidden"}"><span class="th-label">Pull banner colours towards your theme</span>
            <input type="range" min="0" max="100" step="5" data-range="tint" value="${Math.round(t.tint * 100)}"></label>
          <label class="th-field th-glowf${t.home === "plain" ? " hidden" : ""}"><span class="th-label">Glow intensity</span>
            <input type="range" min="20" max="150" step="5" data-range="glow" value="${Math.round(t.glow * 100)}"></label>
          <button type="button" class="small-btn ghost th-reset">Reset to default</button>
        </div>
      </details>`;
    const set = (patch) => { save(Object.assign({}, current, patch, { overrides: Object.assign({}, current.overrides, patch.overrides || {}) })); refresh(); };
    const refresh = () => {
      wrap.querySelectorAll(".th-sw").forEach((b) => b.classList.toggle("on", b.dataset.preset === current.preset));
      const hx = wrap.querySelector(".th-hexin"); if (document.activeElement !== hx) hx.value = (current.base || "").replace(/^#/, "");
      const nat = wrap.querySelector(".th-native"); if (document.activeElement !== nat) nat.value = rgbToHex(hexToRgb(current.base) || [90, 184, 255]);
      wrap.querySelectorAll("[data-home]").forEach((b) => b.classList.toggle("on", b.dataset.home === current.home));
      wrap.querySelectorAll("[data-logo]").forEach((b) => b.classList.toggle("on", b.dataset.logo === logoStyle()));
      wrap.querySelector(".th-tint").classList.toggle("hidden", current.home !== "banner");
      wrap.querySelector(".th-glowf").classList.toggle("hidden", current.home === "plain");
      // keep the sliders in step with the saved theme (Reset to default used to leave them where they were)
      wrap.querySelectorAll("[data-range]").forEach((r) => {
        if (document.activeElement === r) return;
        const v = r.dataset.range === "tint" ? current.tint : r.dataset.range === "glow" ? current.glow : null;
        if (v !== null && v !== undefined) r.value = String(Math.round(v * 100));
      });
      wrap.querySelectorAll("[data-ov]").forEach((inp) => {
        const k = inp.dataset.ov, has = !!hexToRgb(current.overrides[k]);
        const fb = { accent: "--accent", bg: "--bg", surface: "--surface", text: "--text" }[k];
        if (document.activeElement !== inp) inp.value = has ? current.overrides[k] : currentGen.vars[fb];
        wrap.querySelector(`[data-reset="${k}"]`).classList.toggle("hidden", !has);
      });
    };
    wrap.querySelectorAll(".th-sw").forEach((b) => b.onclick = () => {
      const p = PRESETS.find((x) => x.id === b.dataset.preset);
      set({ preset: p.id, base: p.base, overrides: { accent: null, bg: null, surface: null } });
    });
    const custom = (hex) => { const rgb = hexToRgb(hex); if (!rgb) return; const h = rgbToHex(rgb); const p = PRESETS.find((x) => x.base.toLowerCase() === h); set({ base: h, preset: p ? p.id : "custom", overrides: { accent: null } }); };
    wrap.querySelector(".th-native").addEventListener("input", (e) => custom(e.target.value));
    const hexIn = wrap.querySelector(".th-hexin");
    hexIn.addEventListener("input", () => { const v = hexIn.value.trim(); hexIn.classList.toggle("bad", !hexToRgb(v)); if (hexToRgb(v)) custom(v); });
    hexIn.addEventListener("keydown", (e) => e.stopPropagation());   // don't trigger page shortcuts while typing
    wrap.querySelectorAll("[data-ov]").forEach((inp) => inp.addEventListener("input", () => set({ overrides: { [inp.dataset.ov]: inp.value } })));
    wrap.querySelectorAll("[data-reset]").forEach((b) => b.onclick = () => set({ overrides: { [b.dataset.reset]: null } }));
    wrap.querySelectorAll("[data-home]").forEach((b) => b.onclick = () => set({ home: b.dataset.home }));
    wrap.querySelectorAll("[data-logo]").forEach((b) => b.onclick = () => set({ logo: b.dataset.logo }));
    wrap.querySelectorAll("[data-range]").forEach((r) => r.addEventListener("input", () => set({ [r.dataset.range]: +r.value / 100 })));
    wrap.querySelector(".th-reset").onclick = () => {
      save(Object.assign({}, DEFAULT, { overrides: {}, logo: current.logo }));   // preset, base colour, overrides, home mode, tint and glow (logo style is kept)
      refresh();
      if (typeof window.reapplyAmbient === "function") window.reapplyAmbient();
    };
    return wrap;
  }

  // inline section (Manage → Settings) and a standalone sheet (avatar menu → Appearance)
  function mountSettings(body) {
    if (!body || body.querySelector(".th-section")) return;
    const sec = document.createElement("section");
    sec.className = "th-section";
    sec.innerHTML = `<h3 style="margin:40px 0 6px">Appearance</h3><p class="sub" style="margin-bottom:16px">Pick a colour — the whole app follows. Saved to this profile.</p>`;
    sec.append(build());
    body.append(sec);
  }
  function openPanel() {
    document.getElementById("themeSheet")?.remove();
    const ov = document.createElement("div");
    ov.id = "themeSheet";
    ov.className = "th-sheet-wrap";
    ov.innerHTML = `<div class="th-sheet" role="dialog" aria-modal="true" aria-label="Appearance">
      <div class="th-sheet-head"><h2>Appearance</h2><button type="button" class="th-close" aria-label="Close">✕</button></div>
      <p class="sub">Pick a colour and the whole app follows. Saved to this profile.</p></div>`;
    ov.querySelector(".th-sheet").append(build());
    const close = () => { ov.classList.add("leaving"); setTimeout(() => ov.remove(), 180); document.removeEventListener("keydown", onKey, true); };
    const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); } };
    ov.addEventListener("click", (e) => { if (e.target === ov) close(); });
    ov.querySelector(".th-close").onclick = close;
    document.addEventListener("keydown", onKey, true);
    document.body.append(ov);
    requestAnimationFrame(() => ov.classList.add("open"));
  }

  window.NimbusTheme = {
    PRESETS, DEFAULT, generate, apply, save, load, ambient, mountSettings, openPanel,
    onChange: (fn) => listeners.push(fn),
    get current() { return current; },
    get logoStyle() { return logoStyle(); },
    get tokens() { return currentGen ? Object.assign({}, currentGen.vars) : null; },
    get contrast() { return currentGen ? currentGen.contrast : null; },
    // the accent as #rrggbb (for the native player's checkmarks/progress); honours an accent override
    get accentHex() {
      if (!currentGen) return null;
      const v = String((currentGen.vars || {})["--accent"] || "").trim();
      return /^#[0-9a-f]{6}$/i.test(v) ? v : rgbToHex(currentGen.accentRgb);
    },
    _maths: { hexToRgb, rgbToHex, rgbToOklch, oklch, contrast },
  };

  // macOS app: hand the palette to the native side (player controls, panels, updater, window background) so it
  // follows the scheme too. Sent on every change (deduplicated) and once the page has loaded.
  let lastNative = "";
  function postNative() {
    try {
      const h = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.nimbus;
      if (!h || !currentGen) return;
      const payload = Object.assign({ action: "theme" }, currentGen.native);
      const key = JSON.stringify(payload);
      if (key === lastNative) return;
      lastNative = key; h.postMessage(payload);
    } catch (e) { /* not in the app */ }
  }
  listeners.push(postNative);
  window.NimbusTheme.postNative = () => { lastNative = ""; postNative(); };

  // apply before first paint
  apply(readCache() || DEFAULT);
  postNative();
})();
