/* "Ratings" page (#/ratings): one row of titles you've finished but not rated yet (quick 1-10 buttons, "Not now"),
   then a grid of everything you've rated with your score big on the artwork and TMDB's beside it.
   Uses app.js globals (LIB, STATE, getAny, resolveIds, cardEl, h, esc, titleWatched, titlePaths, queueState,
   catId, renderedHash) and NimbusRecs.setRating (recs.js) so ratings stay in one place. */
(function () {
  const tone = (n) => (n >= 8 ? "hi" : n >= 5 ? "mid" : "lo");
  const SORTS = [["you", "Your rating"], ["recent", "Recently rated"], ["title", "Title"], ["diff", "Vs TMDB"]];
  const KINDS = [["all", "All"], ["movie", "Films"], ["show", "Shows"]];
  const UI = { sort: "you", kind: "all" };
  const ratings = () => (STATE && STATE.ratings) || {};
  const skips = () => (STATE && STATE.prefs && STATE.prefs.rateSkip) || {};
  const tmdbOf = (t) => { const v = +(t && (t.rating || t.vote || t.voteAverage)); return v > 0 && v <= 10 ? v : 0; };
  const keysOf = (t) => [t.id, catId(t)].filter(Boolean);
  const myRating = (t) => { const r = ratings(); for (const k of keysOf(t)) if (r[k]) return r[k]; return 0; };
  const ratedAt = (t) => { const a = (STATE && STATE.ratedAt) || {}; return Math.max(0, ...keysOf(t).map((k) => +a[k] || 0)); };

  /* finished (every file watched, per the Continue Watching rules) and not rated / skipped; newest finish first */
  function toRate() {
    const sk = skips();
    const doneAt = (t) => Math.max(0, ...titlePaths(t).map((p) => { const e = STATE.progress[p]; return (e && (e.completedAt || e.at)) || 0; }));
    return LIB.filter((t) => titleWatched(t) && !myRating(t) && !keysOf(t).some((k) => sk[k]))
      .sort((a, b) => doneAt(b) - doneAt(a));
  }
  /* everything rated, one entry per title (a catalog id you now own resolves to your copy) */
  function rated() {
    const seen = new Set(), out = [];
    for (const [id, n] of Object.entries(ratings())) {
      if (!(n >= 1 && n <= 10)) continue;
      const t = getAny(id);
      if (!t || seen.has(t.id)) continue;
      seen.add(t.id);
      out.push(t);
    }
    return out;
  }
  function sorted(list) {
    const k = UI.kind === "all" ? list : list.filter((t) => t.type === UI.kind);
    const by = {
      you: (a, b) => myRating(b) - myRating(a) || ratedAt(b) - ratedAt(a) || String(a.title).localeCompare(b.title),
      recent: (a, b) => ratedAt(b) - ratedAt(a) || myRating(b) - myRating(a),
      title: (a, b) => String(a.title || "").localeCompare(String(b.title || ""), undefined, { sensitivity: "base" }),
      diff: (a, b) => {
        const d = (t) => (tmdbOf(t) ? myRating(t) - tmdbOf(t) : -99);
        return d(b) - d(a) || myRating(b) - myRating(a);
      },
    }[UI.sort];
    return [...k].sort(by);
  }

  function scoreBadge(t) {
    const n = myRating(t), tm = tmdbOf(t);
    return `<div class="rg-score rt-${tone(n)}" aria-label="Your rating ${n} out of 10${tm ? `, TMDB ${tm.toFixed(1)}` : ""}">
      <b class="rg-n">${n}</b>${tm ? `<span class="rg-tmdb" title="TMDB rating">TMDB ${tm.toFixed(1)}</span>` : ""}</div>`;
  }
  function gridTile(t) {
    const tile = h(`<div class="tile rg-tile"></div>`);
    tile.dataset.tid = t.id;
    tile.append(cardEl(t, {}));
    tile.insertAdjacentHTML("beforeend", scoreBadge(t));
    const tm = tmdbOf(t), n = myRating(t);
    let sub = t.type === "show" ? "Show" : "Film";
    if (t.year) sub += ` · ${esc(t.year)}`;
    if (tm) { const d = Math.round((n - tm) * 10) / 10; sub += ` · <span class="rg-diff ${d >= 0 ? "up" : "down"}">${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(1)} vs TMDB</span>`; }
    tile.insertAdjacentHTML("beforeend", `<div class="rg-cap"><span class="rg-title">${esc(t.title)}</span><span class="rg-sub">${sub}</span></div>`);
    return tile;
  }

  function rateTile(t, onGone) {
    const tile = h(`<div class="rr-tile"></div>`);
    tile.dataset.tid = t.id;
    tile.append(cardEl(t, {}));
    tile.insertAdjacentHTML("beforeend", `<div class="rr-ctl">
      <div class="rr-nums" role="group" aria-label="Rate ${esc(t.title)}">${Array.from({ length: 10 }, (_, i) => i + 1)
        .map((n) => `<button type="button" class="rr-n rt-${tone(n)}" data-n="${n}" aria-label="${n} out of 10">${n}</button>`).join("")}</div>
      <button type="button" class="rr-skip">Not now</button></div>`);
    const nums = tile.querySelector(".rr-nums");
    nums.addEventListener("mouseover", (e) => {
      const b = e.target.closest("[data-n]");
      nums.querySelectorAll(".rr-n").forEach((x) => x.classList.toggle("lit", !!b && +x.dataset.n <= +b.dataset.n));
    });
    nums.addEventListener("mouseleave", () => nums.querySelectorAll(".rr-n").forEach((x) => x.classList.remove("lit")));
    const leave = () => {
      tile.style.width = tile.offsetWidth + "px";
      tile.classList.add("rr-out");
      setTimeout(() => { tile.remove(); onGone(); }, 420);
    };
    nums.addEventListener("click", (e) => {
      const b = e.target.closest("[data-n]"); if (!b) return;
      e.stopPropagation();
      nums.querySelectorAll(".rr-n").forEach((x) => x.classList.toggle("sel", x === b));
      tile.classList.add("rr-done");
      window.NimbusRecs?.setRating(t, +b.dataset.n);
      leave();
    });
    tile.querySelector(".rr-skip").addEventListener("click", (e) => {
      e.stopPropagation();
      const sk = { ...skips() };
      sk[t.id] = Date.now();
      STATE.prefs = { ...(STATE.prefs || {}), rateSkip: sk };
      queueState({ prefs: { rateSkip: sk } });
      leave();
    });
    return tile;
  }

  function rateRow() {
    const list = toRate();
    if (!list.length) return null;
    const sec = h(`<section class="rr-row" aria-label="Rate what you've finished">
      <div class="rr-head"><h2 class="row-title">Rate what you've finished<a class="row-more" href="#/browse?local=rate-finished">View more <span>›</span></a></h2><span class="rr-count"></span></div>
      <div class="rr-slider"><button class="slider-btn left" aria-label="Previous">${I.left}</button>
        <div class="rr-track"></div><button class="slider-btn right" aria-label="Next">${I.right}</button></div></section>`);
    const track = sec.querySelector(".rr-track"), count = sec.querySelector(".rr-count");
    const L = sec.querySelector(".left"), R = sec.querySelector(".right");
    const arrows = () => {
      const max = track.scrollWidth - track.clientWidth - 2;
      L.classList.toggle("hidden", track.scrollLeft <= 2);
      R.classList.toggle("hidden", track.scrollLeft >= max);
    };
    const gone = () => {
      const n = track.children.length;
      if (!n) { sec.classList.add("rr-out-row"); setTimeout(() => sec.remove(), 380); return; }
      count.textContent = `${n} to rate`;
      arrows();
    };
    list.forEach((t) => track.append(rateTile(t, gone)));
    // "View more": the same rate cards as a grid (the shared grid page from app.js)
    if (typeof LOCAL_GRIDS !== "undefined") LOCAL_GRIDS.set("rate-finished", {
      title: "Rate what you've finished", gridClass: "rr-grid",
      items: () => toRate(), tile: (t) => rateTile(t, () => {}),
    });
    count.textContent = `${list.length} to rate`;
    const page = (dir) => track.scrollBy({ left: dir * Math.max(200, track.clientWidth * 0.85), behavior: "smooth" });
    L.onclick = () => page(-1); R.onclick = () => page(1);
    track.addEventListener("scroll", arrows, { passive: true });
    requestAnimationFrame(arrows);
    addEventListener("resize", arrows, { passive: true });
    return sec;
  }

  function controls(onChange) {
    const bar = h(`<div class="rg-bar">
      <div class="seg rg-kind" role="tablist">${KINDS.map(([k, l]) => `<button type="button" data-k="${k}" class="${UI.kind === k ? "on" : ""}">${l}</button>`).join("")}</div>
      <label class="rg-sort"><span>Sort</span><select aria-label="Sort ratings">${SORTS.map(([k, l]) => `<option value="${k}"${UI.sort === k ? " selected" : ""}>${l}</option>`).join("")}</select></label>
      <span class="rg-total"></span></div>`);
    bar.querySelector(".rg-kind").addEventListener("click", (e) => {
      const b = e.target.closest("[data-k]"); if (!b) return;
      UI.kind = b.dataset.k;
      bar.querySelectorAll(".rg-kind button").forEach((x) => x.classList.toggle("on", x === b));
      onChange();
    });
    bar.querySelector("select").addEventListener("change", (e) => { UI.sort = e.target.value; onChange(); });
    return bar;
  }

  let live = null;   // the open page's refresh function
  function renderPage(app) {
    const wrap = h(`<div class="rows page-top fade-in ratings-page"><h1 class="page-title">Ratings</h1>
      <p class="page-sub">Everything you've rated, 1–10. Your ratings shape your recommendations.</p></div>`);
    const top = h(`<div class="rr-host"></div>`);
    const body = h(`<div class="page-body rg-body"></div>`);
    const fillGrid = () => {
      body.innerHTML = "";
      const all = rated();
      if (!all.length) {
        body.append(h(`<div class="empty-filter rg-empty"><p>You haven't rated anything yet. Open any title and press the ☆ button, or rate what you've finished above.</p></div>`));
        bar.hidden = true;
        return;
      }
      bar.hidden = false;
      const list = sorted(all);
      bar.querySelector(".rg-total").textContent = `${list.length} rated`;
      if (!list.length) { body.append(h(`<div class="empty-filter"><p>No ${UI.kind === "show" ? "shows" : "films"} rated yet.</p></div>`)); return; }
      const g = h(`<div class="grid rg-grid"></div>`);
      list.forEach((t) => g.append(gridTile(t)));
      body.append(g);
    };
    const bar = controls(fillGrid);
    const fillTop = () => { top.innerHTML = ""; const r = rateRow(); if (r) top.append(r); };
    wrap.append(top, bar, body);
    app.append(wrap);
    fillTop();
    fillGrid();
    live = { wrap, fillGrid, fillTop };
    const ids = Object.keys(ratings()).filter((id) => id.startsWith("tmdb:"));
    if (ids.length) resolveIds(ids).then((n) => { if (n && wrap.isConnected) fillGrid(); });
  }

  let tmr = 0;
  document.addEventListener("nimbus:rated", (e) => {
    const d = e.detail || {};
    if (d.id) { STATE.ratedAt = { ...(STATE.ratedAt || {}) }; if (d.rating) STATE.ratedAt[d.id] = Math.floor(Date.now() / 1000); else delete STATE.ratedAt[d.id]; }
    if (!live || !live.wrap.isConnected) return;
    clearTimeout(tmr);
    tmr = setTimeout(() => {
      if (!live.wrap.isConnected) return;
      live.fillGrid();
      // a rating changed elsewhere (details window) can add/remove titles from the "finished" row
      const row = live.wrap.querySelector(".rr-track");
      const want = toRate().map((t) => t.id).join("|");
      const have = row ? [...row.children].filter((c) => !c.classList.contains("rr-out")).map((c) => c.dataset.tid).join("|") : "";
      if (want !== have && !(row && row.querySelector(".rr-out"))) live.fillTop();
    }, 450);
  });

  window.NimbusRatings = { renderPage, toRate, rated };
})();
