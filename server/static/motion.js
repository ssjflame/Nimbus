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

  // 3) Dialog manners, the same for every sheet in the app: focus moves into it when it opens, Tab stays inside,
  //    and focus goes back to where it was when it closes. (Each sheet keeps its own Esc / click-outside handling.)
  const SHEETS = ".acct-dlg-wrap, .avp-ov, .enc-wrap, .ls-dialog-wrap, .pc-scrim, .rq-sheet, .sec-sheet, .ap-wrap, .kb-overlay, .th-sheet-wrap, .rc-sheet-wrap, .review-wrap";
  const FOCUSABLE = 'button:not([disabled]), [href], input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
  const focusables = (root) => [...root.querySelectorAll(FOCUSABLE)].filter((x) => x.getClientRects().length);
  const topSheet = () => { const all = [...document.querySelectorAll(SHEETS)].filter((x) => x.isConnected && x.getClientRects().length); return all[all.length - 1] || null; };
  function manners() {
    const back = new WeakMap();
    new MutationObserver((muts) => {
      for (const m of muts) {
        for (const n of m.addedNodes) {
          if (n.nodeType !== 1 || !n.matches(SHEETS)) continue;
          back.set(n, document.activeElement);
          setTimeout(() => {   // after the sheet's own autofocus, if it has one
            if (!n.isConnected || n.contains(document.activeElement)) return;
            const f = focusables(n);
            const pick = f.find((x) => /^(INPUT|SELECT|TEXTAREA)$/.test(x.tagName)) || f.find((x) => !/close|✕/i.test((x.getAttribute("aria-label") || "") + x.textContent)) || f[0];
            if (pick) pick.focus({ preventScroll: true });
          }, 90);
        }
        for (const n of m.removedNodes) {
          if (n.nodeType !== 1 || !back.has(n)) continue;
          const prev = back.get(n);
          if (prev && prev.isConnected && (document.activeElement === document.body || !document.activeElement)) { try { prev.focus({ preventScroll: true }); } catch {} }
        }
      }
    }).observe(document.body, { childList: true });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Tab") return;
      const s = topSheet(); if (!s) return;
      const f = focusables(s); if (!f.length) return;
      const first = f[0], last = f[f.length - 1], cur = document.activeElement;
      if (!s.contains(cur)) { e.preventDefault(); first.focus(); }
      else if (e.shiftKey && cur === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && cur === last) { e.preventDefault(); first.focus(); }
    });
  }
  if (document.body) manners(); else document.addEventListener("DOMContentLoaded", manners);

  // 4) Corner notices never sit on top of a primary button or the field you're typing in: try bottom-right (home),
  //    then top-right, then bottom-left, and take the first corner that's clear.
  const CORNER = ".sec-toast, .acct-nudge", BLOCKERS = ".acct-primary, .btn-accent, .btn-white, button[type=submit], .small-btn.accent";
  function corners() {
    const notes = [...document.querySelectorAll(CORNER)].filter((n) => n.getClientRects().length);
    if (!notes.length) return;
    const ae = document.activeElement;
    const obstacles = [...document.querySelectorAll(BLOCKERS)].concat(ae && /^(INPUT|TEXTAREA|SELECT)$/.test(ae.tagName) ? [ae] : [])
      .filter((o) => !o.closest(CORNER) && !o.closest("#player, .hero, .track")).map((o) => o.getBoundingClientRect()).filter((r) => r.width && r.bottom > 0 && r.top < innerHeight);
    for (const n of notes) {
      const { width: w, height: hh } = n.getBoundingClientRect(), m = 22, navH = (document.getElementById("nav")?.offsetHeight || 64) + 12;
      const spots = [["", innerWidth - m - w, innerHeight - m - hh], ["m-up", innerWidth - m - w, navH], ["m-left", m, innerHeight - m - hh], ["m-up m-left", m, navH]];
      // how much of each corner is taken (0 = clear): the first clear corner wins, else the least covered one
      const taken = ([, x, y]) => obstacles.reduce((sum, r) => sum + Math.max(0, Math.min(r.right + 8, x + w) - Math.max(r.left - 8, x)) * Math.max(0, Math.min(r.bottom + 8, y + hh) - Math.max(r.top - 8, y)), 0);
      const scored = spots.map((sp) => [taken(sp), sp[0]]);
      const pick = (scored.find(([t]) => t === 0) || scored.slice().sort((a, b) => a[0] - b[0])[0])[1];
      n.classList.toggle("m-up", pick.includes("m-up")); n.classList.toggle("m-left", pick.includes("m-left"));
    }
  }
  let cq = 0;
  const cornersSoon = () => { if (!cq) cq = requestAnimationFrame(() => { cq = 0; corners(); }); };
  function watchCorners() {
    new MutationObserver((muts) => { if (muts.some((m) => [...m.addedNodes].some((n) => n.nodeType === 1 && n.matches(CORNER)))) cornersSoon(); }).observe(document.body, { childList: true });
    addEventListener("scroll", cornersSoon, { passive: true }); addEventListener("resize", cornersSoon); addEventListener("hashchange", () => setTimeout(cornersSoon, 400));
    document.addEventListener("focusin", cornersSoon);
  }
  if (document.body) watchCorners(); else document.addEventListener("DOMContentLoaded", watchCorners);

  // 5) Press feedback: everything you can press gives under the pointer (or Enter / Space) — quick dip down, soft
  //    spring back up. Done with the Web Animations API on the separate `scale` property, so it never fights an
  //    element's own CSS transitions or transforms. Small controls dip more than wide rows and cards.
  const PRESS = 'button, [role="button"], [role="tab"], [role="switch"], [role="option"], [role="menuitem"], [role="radio"], [role="checkbox"], a.btn, a.card, .card, summary, .chip, .profile, .md-person';
  const NO_PRESS = 'input, textarea, select, [role="slider"], .no-press, .no-press *, [contenteditable=""], [contenteditable="true"]';
  const canScale = (() => { try { return CSS.supports("scale", "1"); } catch { return false; } })();
  const live = new Map();   // element -> { t, anim }
  function pressTarget(t) {
    if (!t || t.nodeType !== 1 || t.closest(NO_PRESS)) return null;
    let el = t.closest(PRESS);
    if (!el) {   // anything else drawn as clickable (cursor: pointer): the outermost block in that pointer run
      let n = t, top = null;
      while (n && n !== document.body && n.nodeType === 1) {
        const cs = getComputedStyle(n);
        if (cs.cursor !== "pointer") break;
        if (cs.display !== "inline") top = n;
        n = n.parentElement;
      }
      el = top;
    }
    if (!el || el.disabled || el.getAttribute("aria-disabled") === "true") return null;
    const r = el.getBoundingClientRect();
    if (!r.width || r.width > innerWidth * .8 || r.height > innerHeight * .7) return null;   // never shrink a whole panel
    return el;
  }
  const depth = (el) => { const r = el.getBoundingClientRect(), a = r.width * r.height;
    return a > 60000 || r.width > 420 ? .985 : el.matches(".card, a.card, .profile") ? .975 : .955; };
  function down(el) {
    if (!canScale || root.dataset.motion === "off" || live.has(el)) return;
    const to = root.dataset.motion === "subtle" ? 1 - (1 - depth(el)) / 2 : depth(el);
    const anim = el.animate([{ scale: 1 }, { scale: to }], { duration: 90, easing: "cubic-bezier(.2,.8,.2,1)", fill: "forwards" });
    live.set(el, { t: performance.now(), anim });
  }
  function up(el) {
    const p = live.get(el); if (!p) return;
    live.delete(el);
    const go = () => {
      let cur = "1"; try { cur = getComputedStyle(el).scale; } catch {}
      p.anim.cancel();
      if (!el.isConnected || cur === "none" || cur === "1") return;
      el.animate([{ scale: cur }, { scale: 1 }], { duration: 190, easing: "cubic-bezier(.34,1.56,.64,1)" });
    };
    const held = performance.now() - p.t;
    if (held < 80) setTimeout(go, 80 - held); else go();   // a quick click still shows the whole dip
  }
  const releaseAll = () => { for (const el of [...live.keys()]) up(el); };
  let pd = null;
  addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || e.isPrimary === false) return;
    const el = pressTarget(e.target); if (!el) return;
    pd = { x: e.clientX, y: e.clientY }; down(el);
  }, { passive: true, capture: true });
  addEventListener("pointermove", (e) => { if (pd && live.size && Math.hypot(e.clientX - pd.x, e.clientY - pd.y) > 10) { pd = null; releaseAll(); } }, { passive: true, capture: true });
  for (const ev of ["pointerup", "pointercancel", "dragstart"]) addEventListener(ev, () => { pd = null; releaseAll(); }, { passive: true, capture: true });
  addEventListener("blur", (e) => { if (e.target === window) { pd = null; releaseAll(); } });
  document.addEventListener("visibilitychange", releaseAll);
  addEventListener("keydown", (e) => {
    if ((e.key !== "Enter" && e.key !== " ") || e.repeat) return;
    const ae = document.activeElement, el = ae && ae !== document.body ? pressTarget(ae) : null;
    if (el === ae) down(el);
  }, true);
  addEventListener("keyup", (e) => { if (e.key === "Enter" || e.key === " ") releaseAll(); }, true);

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
