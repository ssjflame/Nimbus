/* Nimbus — live AI upscaling settings (device-local).
   The picture is sharpened by the device's own graphics chip while it plays: the Mac player (mpv shaders), the
   Windows / Linux app's mpv player and the Android app. The browser's own video element can't run these shaders, so
   in a plain browser the setting is shown but switched off.
   Schema (shared with the Mac, desktop and Android apps — see API_NOTES "Upscaling settings schema"):
     upscale.mode   off | auto | always        (auto: only when the file is much smaller than the picture on screen)
     upscale.preset auto | natural | sharp | animation   (auto: animation for animated titles, natural otherwise)
     upscale.when   always | charging          (phones default to "charging"; computers to "always")
   Saved in this device's localStorage only — a phone and a TV keep their own choices. */
(function () {
  "use strict";
  const KEY = { mode: "nimbus.upscale.mode", preset: "nimbus.upscale.preset", when: "nimbus.upscale.when" };
  const MODES = [["off", "Off"], ["auto", "Auto", "Only when the file is much smaller than your screen"], ["always", "Always"]];
  const PRESETS = [["auto", "Auto", "Animation for animated titles, Natural for everything else"],
    ["natural", "Natural", "Live action: cleaner edges, no painted look"],
    ["sharp", "Sharp", "Lighter and cheaper: crisp edges, easy on battery"],
    ["animation", "Animation", "Anime and cartoons: clean lines (Anime4K)"]];
  const WHENS = [["always", "Always"], ["charging", "Only when charging"]];

  function native() {
    try { if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.nimbus) return "mac"; } catch (e) { /* not the Mac app */ }
    if (window.__TAURI__ || (window.app && window.app.desktop)) return "desktop";
    return null;
  }
  const phoneLike = () => /Android|iPhone|iPad|Mobile/i.test(navigator.userAgent || "");
  function read(k, list, dflt) {
    try { const v = localStorage.getItem(KEY[k]); return list.some((x) => x[0] === v) ? v : dflt; } catch (e) { return dflt; }
  }
  function write(k, v) { try { localStorage.setItem(KEY[k], v); } catch (e) { /* private mode */ } }

  function settings() {
    return {
      mode: read("mode", MODES, "auto"),
      preset: read("preset", PRESETS, "auto"),
      when: read("when", WHENS, phoneLike() ? "charging" : "always"),
    };
  }
  /** True for animated films / shows (genre "Animation" / "Anime"): Auto picks the Animation preset for them. */
  function isAnimated(t) {
    const g = (t && (t.genres || [])) || [];
    return g.some((x) => /animat|anime/i.test(String((x && x.name) || x))) || !!(t && (t.anime || (t.genreIds || []).includes(16)));
  }
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  function mountSettings(body) {
    if (!body || body.querySelector(".up-settings")) return;
    const sec = document.createElement("section");
    sec.className = "up-settings set-card";
    const after = body.querySelector(".q-settings");
    if (after && after.nextSibling) body.insertBefore(sec, after.nextSibling); else body.appendChild(sec);
    const sel = (k, list, val, dis) => `<select data-up="${k}" ${dis ? "disabled" : ""}>${list.map(([id, n]) => `<option value="${id}" ${id === val ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>`;
    const draw = (msg) => {
      const s = settings(), on = !!native(), dis = !on;
      const pr = PRESETS.find((p) => p[0] === s.preset) || PRESETS[0];
      sec.innerHTML = `
        <h3>Playback · upscaling ${on ? "" : `<span class="chip-na">app only</span>`}</h3>
        <p class="q-help">${on ? "Sharpens smaller files live on this device's graphics chip, so 720p looks closer to your screen. Your files are never changed. Each player's Quality menu changes it for one film."
          : "Available in the Mac, Windows, Linux and Android apps — a browser's video player can't run the upscalers."}</p>
        <label class="q-row"><span><b>Upscaling</b><small>${esc((MODES.find((m) => m[0] === s.mode) || [])[2] || (s.mode === "off" ? "Never" : "Every film"))}</small></span>${sel("mode", MODES, s.mode, dis)}</label>
        <label class="q-row"><span><b>Style</b><small>${esc(pr[2])}</small></span>${sel("preset", PRESETS, s.preset, dis || s.mode === "off")}</label>
        <label class="q-row"><span><b>When</b><small>${s.when === "charging" ? "Saves battery: only while this device is plugged in" : "On battery too"}</small></span>${sel("when", WHENS, s.when, dis || s.mode === "off")}</label>
        <p class="q-msg">${esc(msg || "")}</p>`;
    };
    sec.addEventListener("change", (e) => {
      const el = e.target.closest("[data-up]"); if (!el) return;
      write(el.dataset.up, el.value);
      draw("Saved for this device");
      // The Mac app applies a change to an open player straight away.
      try { window.webkit?.messageHandlers?.nimbus?.postMessage({ action: "upscale", settings: settings() }); } catch (err) { /* browser */ }
    });
    draw();
  }

  window.NimbusUpscale = { settings, isAnimated, mountSettings, native };
})();
