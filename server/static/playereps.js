/* Player → Episodes side panel (spec: design/PLAYER_EPISODES.md).
   A compact panel on the right edge of the player: season picker, small thumbnails, one-line titles,
   "E3 · 23 min", a two-line synopsis, watched tick / progress, the current episode highlighted.
   E toggles it, ↑/↓ move, Enter plays, Esc closes. The native Mac player draws the same panel in SwiftUI. */
(function () {
  "use strict";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const TICK = `<svg viewBox="0 0 24 24" width="12" height="12" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  const CLOUD = `<svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"><path d="M7 18.5a4.5 4.5 0 0 1-.6-8.96A6 6 0 0 1 18 10.6a4 4 0 0 1-.5 7.9z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>`;
  const CLOSE = `<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg>`;
  let sel = -1;          // keyboard highlight (index into the rows on screen)
  let season = null;

  const player = () => document.getElementById("player");
  const ctx = () => (typeof P !== "undefined" && P && P.t && P.ep && P.t.type === "show" ? P : null);
  const panel = () => player() && player().querySelector(".pl-eps");
  const isOpen = () => !!panel();
  const mins = (ep, pr) => {
    const m = ep.runtime || (pr && pr.d ? Math.round(pr.d / 60) : 0);
    return m ? m + " min" : "";
  };
  const prog = (ep) => { try { return typeof getProg === "function" ? getProg(ep.videoPath) : null; } catch (e) { return null; } };
  const seasons = (t) => (typeof seasonOrder === "function" ? seasonOrder(t) : (t.seasons || []));
  const sName = (s) => (typeof seasonName === "function" ? seasonName(s) : "Season " + s);
  const remote = (t) => { try { const f = typeof folderOf === "function" ? folderOf(t) : null; return !!(f && f.remote); } catch (e) { return false; } };

  function rowsHtml(t, cur, s) {
    const isRemote = remote(t);
    const eps = (t.episodes || []).filter((e) => e.season === s);
    if (!eps.length) return `<p class="ple-empty">No episodes in this season yet.</p>`;
    return eps.map((e) => {
      const pr = prog(e), on = e.id === cur.id;
      const pct = pr && pr.d ? (pr.done ? 100 : Math.min(100, (pr.t / pr.d) * 100)) : 0;
      const meta = ["E" + e.episode, mins(e, pr)].filter(Boolean).join(" · ");
      return `<button type="button" class="ple-row${on ? " on" : ""}" data-ep="${esc(e.id)}" ${on ? 'aria-current="true"' : ""}>
        <span class="ple-thumb">${e.thumb ? `<img loading="lazy" src="${esc(e.thumb)}" alt="">` : `<span class="ep-fallback"></span>`}
          ${pr && pr.done ? `<span class="ple-tick" title="Watched">${TICK}</span>` : ""}
          ${pct > 0 && !(pr && pr.done) ? `<span class="ple-prog"><i style="width:${pct}%"></i></span>` : ""}
          ${on ? `<span class="ple-now"><i></i><i></i><i></i></span>` : ""}</span>
        <span class="ple-main"><span class="ple-title">${esc(e.title || "Episode " + e.episode)}</span>
          <span class="ple-meta">${esc(meta)}${isRemote ? `<span class="ple-src" title="On Google Drive">${CLOUD}</span>` : ""}</span>
          ${e.description ? `<span class="ple-desc">${esc(e.description)}</span>` : ""}</span>
      </button>`;
    }).join("");
  }

  function fill(s) {
    const c = ctx(), el = panel(); if (!c || !el) return;
    season = s; sel = -1;
    const list = el.querySelector(".ple-list");
    list.innerHTML = rowsHtml(c.t, c.ep, s);
    if (typeof needThumb === "function") {
      list.querySelectorAll(".ple-row").forEach((row) => {
        const ep = c.t.episodes.find((x) => x.id === row.dataset.ep);
        if (ep && !ep.thumb) { try { needThumb(row.querySelector(".ple-thumb"), c.t, ep); } catch (e) { /* no thumbnail */ } }
      });
    }
    const cur = list.querySelector(".ple-row.on");
    if (cur) { sel = [...list.children].indexOf(cur); cur.scrollIntoView({ block: "center" }); }
    else list.scrollTop = 0;
  }

  function open() {
    const c = ctx(), root = player(); if (!c || !root || isOpen()) return;
    if (typeof closeMenu === "function") closeMenu();
    const t = c.t, ss = seasons(t);
    const el = document.createElement("aside");
    el.className = "pl-eps";
    el.setAttribute("aria-label", "Episodes");
    el.innerHTML = `<header class="ple-head">
        <span class="ple-h">Episodes</span>
        ${ss.length > 1 ? `<select class="ple-season" aria-label="Season">${ss.map((s) => `<option value="${s}" ${s === c.ep.season ? "selected" : ""}>${esc(sName(s))}</option>`).join("")}</select>`
          : `<span class="ple-one">${esc(sName(c.ep.season))}</span>`}
        <button type="button" class="ple-close" title="Close (Esc)" aria-label="Close episodes">${CLOSE}</button>
      </header><div class="ple-list" role="list"></div>`;
    root.append(el);
    root.classList.add("eps-open");
    root.querySelector('[data-a="eps"]')?.classList.add("on");
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      if (e.target.closest(".ple-close")) return close();
      const row = e.target.closest(".ple-row");
      if (row) play(row.dataset.ep);
    });
    const sl = el.querySelector(".ple-season");
    if (sl) sl.addEventListener("change", () => { fill(+sl.value); sl.blur(); });
    fill(c.ep.season);
    if (typeof wake === "function") wake();
  }

  function close() {
    const el = panel(), root = player(); if (!el) return false;
    el.remove();
    root.classList.remove("eps-open");
    root.querySelector('[data-a="eps"]')?.classList.remove("on");
    return true;
  }
  const toggle = () => (isOpen() ? close() : open());

  function play(id) {
    const c = ctx(); if (!c) return;
    const ep = c.t.episodes.find((x) => x.id === id); if (!ep) return;
    if (ep.id === c.ep.id) return close();
    close();
    try { history.replaceState({ player: true }, "", watchHash(c.t, ep)); lastHash = location.hash; } catch (e) { /* hash is cosmetic */ }
    openPlayer(c.t, ep);      // saves the current episode's position first
  }

  function move(d) {
    const el = panel(); if (!el) return;
    const rows = [...el.querySelectorAll(".ple-row")]; if (!rows.length) return;
    sel = Math.min(rows.length - 1, Math.max(0, (sel < 0 ? rows.findIndex((r) => r.classList.contains("on")) : sel) + d));
    rows.forEach((r, i) => r.classList.toggle("sel", i === sel));
    rows[sel].scrollIntoView({ block: "nearest" });
  }

  // Keys: capture phase, so the player's own handler (↑/↓ = volume, Esc = close player) doesn't also act.
  window.addEventListener("keydown", (e) => {
    const root = player();
    if (!root || !root.classList.contains("open") || !ctx()) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const inField = e.target && e.target.nodeType === 1 && e.target.matches("input, textarea") ;
    if (inField) return;
    const k = e.key;
    if (!isOpen()) {
      if ((k === "e" || k === "E") && !(e.target && e.target.nodeType === 1 && e.target.matches("select"))) { e.preventDefault(); e.stopImmediatePropagation(); open(); }
      return;
    }
    const stop = () => { e.preventDefault(); e.stopImmediatePropagation(); };
    if (k === "Escape" || k === "e" || k === "E") { stop(); close(); }
    else if (k === "ArrowDown") { stop(); move(1); }
    else if (k === "ArrowUp") { stop(); move(-1); }
    else if (k === "Enter") {
      const el = panel(), rows = [...el.querySelectorAll(".ple-row")];
      if (sel >= 0 && rows[sel]) { stop(); play(rows[sel].dataset.ep); }
    }
  }, true);

  // A click on the picture while the panel is open just closes the panel (it doesn't pause).
  document.addEventListener("click", (e) => {
    if (!isOpen()) return;
    const t = e.target;
    if (!t || t.nodeType !== 1 || t.closest(".pl-eps") || t.closest('[data-a="eps"]')) return;
    if (t.tagName === "VIDEO") { e.stopPropagation(); e.preventDefault(); close(); }
    else if (t.closest(".pl-controls, .pl-scrub") == null && t.closest("#player")) close();
  }, true);

  window.NimbusPlayerEps = { open, close, toggle, isOpen };
})();
