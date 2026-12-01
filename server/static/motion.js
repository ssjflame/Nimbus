/* Nimbus motion: the Animations setting (Full / Subtle / Off) and the two things CSS can't do alone.
   Runs in <head> so the page never paints with the wrong setting. Styles: motion.css.
   NimbusMotion.get() / .set(mode) / .mountSettings(body) */
window.NimbusMotion = (() => {
  const KEY = "nimbus.motion", MODES = ["full", "subtle", "off"];
  const root = document.documentElement;
  const sys = () => { try { return matchMedia("(prefers-reduced-motion: reduce)").matches; } catch { return false; } };
  const stored = () => { try { const v = localStorage.getItem(KEY); return MODES.includes(v) ? v : null; } catch { return null; } };
  const get = () => stored() || (sys() ? "off" : "full");
  const apply = () => { root.dataset.motion = get(); };
  function set(mode) {
    if (!MODES.includes(mode)) return;
    try { localStorage.setItem(KEY, mode); } catch {}
    apply();
    try { window.webkit?.messageHandlers?.nimbus?.postMessage({ action: "motion", mode }); } catch {}   // the Mac app may mirror it
  }
  apply();
  try { matchMedia("(prefers-reduced-motion: reduce)").addEventListener("change", apply); } catch {}

  // 1) Title window grows from where you pressed: remember the last press, hand it to the window as its transform origin.
  let last = null;
  addEventListener("pointerdown", (e) => { last = { x: e.clientX, y: e.clientY, t: performance.now() }; }, true);
  addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { const r = document.activeElement?.getBoundingClientRect?.(); if (r && r.width) last = { x: r.left + r.width / 2, y: r.top + r.height / 2, t: performance.now() }; } }, true);
  function originFor(modal) {
    if (!modal) return;
    const fresh = last && performance.now() - last.t < 1500;
    const r = modal.getBoundingClientRect();
    if (!fresh || !r.width) { modal.style.removeProperty("--mo-x"); modal.style.removeProperty("--mo-y"); return; }
    // the window is still scaled while we measure; its layout box is what transform-origin is relative to
    const w = modal.offsetWidth, hgt = modal.offsetHeight, cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    const left = cx - w / 2, top = cy - hgt / 2;
    const px = Math.max(0, Math.min(100, ((last.x - left) / w) * 100)), py = Math.max(-10, Math.min(60, ((last.y - top) / Math.max(1, Math.min(hgt, innerHeight))) * 100));
    modal.style.setProperty("--mo-x", px.toFixed(1) + "%"); modal.style.setProperty("--mo-y", py.toFixed(1) + "%");
  }
  // 2) Stagger only on the first paint after a route change (rows rebuilt in place later must not replay it).
  function watch() {
    const app = document.getElementById("app"), wrap = document.getElementById("modalWrap");
    if (app) {
      let timer = 0;
      const first = () => { app.classList.add("m-first"); clearTimeout(timer); timer = setTimeout(() => app.classList.remove("m-first"), 1100); };
      addEventListener("hashchange", first, true); first();
    }
    if (wrap) new MutationObserver(() => { if (wrap.classList.contains("open") && !wrap.classList.contains("visible")) originFor(wrap.querySelector(".modal")); })
      .observe(wrap, { attributes: true, attributeFilter: ["class"] });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", watch); else watch();

  const LABEL = { full: "Full", subtle: "Subtle", off: "Off" };
  const HINT = { full: "Pages, windows and rows glide into place.", subtle: "Gentle fades only — nothing slides or grows.", off: "No animation. Everything is simply there." };
  function mountSettings(body) {
    const host = body && (body.querySelector(".th-section") || body);
    if (!host || host.querySelector(".m-set")) return;
    const el = document.createElement("div");
    el.className = "m-set";
    el.innerHTML = `<b id="mSetLbl">Animations</b><div class="m-seg" role="radiogroup" aria-labelledby="mSetLbl">${MODES.map((m) => `<button type="button" role="radio" data-m="${m}">${LABEL[m]}</button>`).join("")}</div><p class="m-hint"></p>`;
    const paint = () => { const cur = get(); el.querySelectorAll("button").forEach((b) => { const on = b.dataset.m === cur; b.setAttribute("aria-checked", on); b.tabIndex = on ? 0 : -1; });
      el.querySelector(".m-hint").textContent = HINT[cur] + (!stored() && sys() ? " Following this computer's “Reduce motion” setting." : ""); };
    el.addEventListener("click", (e) => { const b = e.target.closest("[data-m]"); if (b) { set(b.dataset.m); paint(); } });
    el.addEventListener("keydown", (e) => {
      if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
      e.preventDefault(); const i = MODES.indexOf(get()), n = MODES[(i + (e.key === "ArrowRight" ? 1 : MODES.length - 1)) % MODES.length];
      set(n); paint(); el.querySelector(`[data-m="${n}"]`).focus();
    });
    host.append(el); paint();
  }
  return { get, set, mountSettings, MODES };
})();
