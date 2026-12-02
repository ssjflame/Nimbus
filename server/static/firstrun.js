/* First run: an owner whose library is still empty gets one clear next step on Home (add a folder), with the scan's
   progress, instead of a Home that only shows titles they don't have. Members never see it. */
(() => {
  "use strict";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const isHome = () => { const h = (location.hash || "#/").replace(/\?.*$/, ""); return h === "#/" || h === "#" || h === "" || h === "#/home"; };
  const empty = () => { try { return Array.isArray(LIB) && LIB.length === 0 && !!PROFILE; } catch { return false; } };
  const canAdd = () => document.body.classList.contains("can-admin");
  let timer = null, busy = false;

  function banner() {
    const el = document.createElement("section");
    el.className = "fr-banner"; el.setAttribute("role", "status");
    el.innerHTML = `<div class="fr-ic" aria-hidden="true"><svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M12 11v5M9.5 13.5h5"/></svg></div>
      <div class="fr-text"><h2>Add your films and shows</h2>
        <p class="fr-sub">Your library is empty. Pick the folder they live in and Nimbus finds everything inside it. Nothing is moved or changed.</p></div>
      <a class="btn btn-white fr-go" href="#/manage?tab=library&pick=1">Add a folder</a>`;
    return el;
  }
  function setProgress(el, job) {
    const sub = el.querySelector(".fr-sub"), h = el.querySelector("h2"), go = el.querySelector(".fr-go");
    if (job && (job.status === "running" || job.status === "queued")) {
      h.textContent = "Looking through your folder…";
      sub.textContent = job.total ? `${job.done || 0} of ${job.total} files checked. Titles appear here as they're found.` : "Titles appear here as they're found.";
      go.hidden = true; el.classList.add("fr-busy");
    } else { go.hidden = false; el.classList.remove("fr-busy"); }
  }
  async function poll() {
    if (busy || document.hidden) return;
    const el = document.querySelector("#app > .fr-banner"); if (!el) return stop();
    busy = true;
    try {
      const st = await fetch("/api/tidy/status", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
      setProgress(el, st && st.job);
      const lib = await fetch("/api/library", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
      if (lib && Array.isArray(lib.titles) && lib.titles.length) {   // found something: hand over to the normal Home
        stop();
        try { applyLibrary(lib); redrawWhenIdle(); } catch { location.reload(); }
      }
    } finally { busy = false; }
  }
  function stop() { clearInterval(timer); timer = null; }
  function check() {
    const app = document.getElementById("app"); if (!app) return;
    const have = app.querySelector(":scope > .fr-banner");
    const want = isHome() && empty() && canAdd() && app.firstElementChild && !document.body.classList.contains("gated");
    if (want) { if (!have) app.prepend(banner()); if (!timer) { timer = setInterval(poll, 4000); poll(); } }   // a kept Home page comes back with its card: restart the check
    else if (!want && have) { have.remove(); stop(); }
  }
  /* "#/manage?tab=library&pick=1" (the card's button) opens the folder picker straight away */
  function autoAdd() {
    if (!/[?&]pick=1\b/.test(location.hash)) return;
    let tries = 0;
    const t = setInterval(() => {
      const b = document.querySelector(".lf-add[data-add]");
      if (b || ++tries > 40) clearInterval(t);
      if (!b) return;
      try { history.replaceState(null, "", location.pathname + location.search + location.hash.replace(/[?&]pick=1\b/, "")); } catch {}
      b.click();
    }, 150);
  }
  function start() {
    const app = document.getElementById("app"); if (!app) return;
    let raf = 0;
    const later = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(check); };
    new MutationObserver(later).observe(app, { childList: true });
    new MutationObserver(later).observe(document.body, { attributes: true, attributeFilter: ["class"] });
    addEventListener("hashchange", () => { later(); autoAdd(); });
    later(); autoAdd();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
  window.NimbusFirstRun = { check };
})();
