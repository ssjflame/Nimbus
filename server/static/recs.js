/* Ratings (1-10, replacing 👍) + "Recommendations" settings. Talks to /api/recs/* (server/recs.py).
   app.js calls: NimbusRecs.rateBtn(t) / .openRate(t, btn) / .scoreLine(t, x) / .heroChip(t) /
   .notInterested(t) / .mountSettings(body) / .openPanel(). Uses app.js globals (STATE, PROFILE, toast, …)
   only when they exist. */
(function () {
  const GENRES = ["Action", "Adventure", "Animation", "Comedy", "Crime", "Documentary", "Drama", "Family", "Fantasy",
    "History", "Horror", "Music", "Mystery", "Romance", "Science Fiction", "Thriller", "War", "Western", "Reality", "Talk"];
  const CERTS = [["", "Any"], ["U", "U"], ["PG", "PG"], ["12", "12"], ["12A", "12A"], ["15", "15"], ["18", "18"]];
  const STAR = '<svg viewBox="0 0 24 24"><path d="m12 3.8 2.5 5.1 5.6.8-4 4 .9 5.6-5-2.7-5 2.7.9-5.6-4-4 5.6-.8z"/></svg>';
  const BAN = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/><path d="M6 6l12 12"/></svg>';
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const st = () => (typeof STATE !== "undefined" ? STATE : null);
  const pid = () => (typeof PROFILE !== "undefined" && PROFILE ? PROFILE.id : "");
  const say = (m) => { try { toast(m); } catch (e) {} };
  const q = (path) => path + (path.includes("?") ? "&" : "?") + "p=" + encodeURIComponent(pid());
  async function post(path, body) {
    const r = await fetch(q(path), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Request failed");
    return j;
  }

  /* ---------------------------------------------------------------- ratings */
  const ratingOf = (t) => { const s = st(); return (s && s.ratings && t && s.ratings[t.id]) || 0; };
  const tone = (n) => (n >= 8 ? "hi" : n >= 5 ? "mid" : "lo");
  function btnInner(n) { return n ? `<b class="rt-num rt-${tone(n)}">${n}</b>` : STAR; }
  function rateBtn(t) {
    const n = ratingOf(t);
    return `<button class="round-btn rate-btn${n ? " on" : ""}" data-a="rate" data-tid="${esc(t.id)}" title="${n ? `You rated this ${n} — change` : "Rate this"}" aria-label="${n ? `Your rating: ${n}` : "Rate this"}">${btnInner(n)}</button>`;
  }
  function paintButtons(t) {
    const n = ratingOf(t);
    document.querySelectorAll(`.rate-btn[data-tid="${CSS.escape(t.id)}"]`).forEach((b) => {
      b.innerHTML = btnInner(n);
      b.classList.toggle("on", !!n);
      b.title = n ? `You rated this ${n} — change` : "Rate this";
    });
  }
  async function setRating(t, n) {
    const s = st();
    const before = s && s.ratings ? s.ratings[t.id] : undefined;
    if (s) { s.ratings = { ...(s.ratings || {}) }; if (n) s.ratings[t.id] = n; else delete s.ratings[t.id]; }
    try {
      const j = await post("/api/recs/rate", { id: t.id, rating: n || null, type: t.type, tmdbId: t.tmdbId || null });
      if (s) { s.ratings = j.ratings || s.ratings; if (j.likes) s.likes = j.likes; }
      try { refreshListRow(); } catch (e) {}
      say(n ? `Rated ${n}/10 — your recommendations will follow` : "Rating cleared");
      document.dispatchEvent(new CustomEvent("nimbus:rated", { detail: { id: t.id, rating: n || null } }));
    } catch (e) {
      if (s) { if (before) s.ratings[t.id] = before; else delete s.ratings[t.id]; }
      say("Couldn't save your rating");
    }
    paintButtons(t);
    const line = document.querySelector("#modal .rc-score");
    if (line && lastScore && lastScore.t.id === t.id) line.outerHTML = scoreLine(t, lastScore.x);
  }
  function closeRate() { document.querySelectorAll(".rt-pop").forEach((p) => { p._off && p._off(); p.remove(); }); }
  function openRate(t, btn) {
    const open = btn.parentElement.querySelector(".rt-pop");
    closeRate();
    if (open) return;
    const cur = ratingOf(t);
    const host = btn.parentElement;
    if (getComputedStyle(host).position === "static") host.style.position = "relative";
    const pop = document.createElement("div");
    pop.className = "rt-pop";
    pop.setAttribute("role", "dialog");
    pop.setAttribute("aria-label", "Rate " + (t.title || "this"));
    pop.innerHTML = `<div class="rt-head">${cur ? `Your rating: <b>${cur}</b>` : "How would you rate it?"}</div>
      <div class="rt-row">${Array.from({ length: 10 }, (_, i) => i + 1).map((n) =>
        `<button type="button" class="rt-n rt-${tone(n)}${n === cur ? " sel" : ""}" data-n="${n}" aria-label="${n} out of 10">${n}</button>`).join("")}</div>
      <div class="rt-foot"><span class="rt-hint">1 = not for me · 10 = loved it</span>${cur ? `<button type="button" class="rt-clear">Clear</button>` : ""}</div>`;
    host.append(pop);
    const hr = host.getBoundingClientRect(), br = btn.getBoundingClientRect();
    let left = br.left - hr.left + br.width / 2 - pop.offsetWidth / 2;
    left = Math.max(-hr.left + 8, Math.min(left, innerWidth - hr.left - pop.offsetWidth - 8));
    pop.style.left = left + "px";
    if (br.top - pop.offsetHeight - 10 < 0) pop.classList.add("below");
    requestAnimationFrame(() => pop.classList.add("show"));
    const pick = (n) => { closeRate(); setRating(t, n); };
    pop.addEventListener("click", (e) => {
      e.stopPropagation();
      const b = e.target.closest("[data-n]");
      if (b) return pick(+b.dataset.n);
      if (e.target.closest(".rt-clear")) return pick(0);
    });
    pop.addEventListener("mouseover", (e) => {
      const b = e.target.closest("[data-n]");
      pop.querySelectorAll(".rt-n").forEach((x) => x.classList.toggle("lit", !!b && +x.dataset.n <= +b.dataset.n));
    });
    pop.addEventListener("mouseleave", () => pop.querySelectorAll(".rt-n").forEach((x) => x.classList.remove("lit")));
    const onKey = (e) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeRate(); return; }
      if (/^[0-9]$/.test(e.key) && !e.metaKey && !e.ctrlKey) { e.preventDefault(); e.stopPropagation(); pick(e.key === "0" ? 10 : +e.key); }
    };
    const onDoc = (e) => { if (!pop.contains(e.target) && e.target !== btn && !btn.contains(e.target)) closeRate(); };
    document.addEventListener("keydown", onKey, true);
    setTimeout(() => document.addEventListener("click", onDoc, true), 0);
    pop._off = () => { document.removeEventListener("keydown", onKey, true); document.removeEventListener("click", onDoc, true); };
  }

  /* "You rated 9 · TMDB 8.4" (details window) */
  function scoreLine(t, x) {
    const n = ratingOf(t);
    const tm = +(x && x.rating) || +(t && t.rating) || 0;
    const votes = (x && (x.votes || x.voteCount)) || t.votes || 0;
    if (!n && !tm) return `<div class="rc-score" hidden></div>`;
    const parts = [];
    if (n) parts.push(`<span class="rc-you rt-${tone(n)}">You rated <b>${n}</b></span>`);
    if (tm) parts.push(`<span class="rc-tmdb" title="${votes ? `TMDB ${tm} from ${Number(votes).toLocaleString()} votes` : `TMDB ${tm}`}">TMDB ${tm.toFixed(1)}</span>`);
    let diff = "";
    if (n && tm) {
      const d = Math.round((n - tm) * 10) / 10;
      diff = `<span class="rc-diff ${d >= 0 ? "up" : "down"}" title="Your rating compared with TMDB's">${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(1)} vs TMDB</span>`;
    }
    return `<div class="rc-score" data-tid="${esc(t.id)}">${parts.join('<i class="sep">·</i>')}${diff}</div>`;
  }
  let lastScore = null;
  function bindScore(t, x) { lastScore = { t, x }; }
  function heroChip(t) { const n = ratingOf(t); return n ? `You rated this ${n}` : ""; }

  /* "Not interested" (recommended titles only) */
  async function notInterested(t) {
    const hide = (on) => document.querySelectorAll(`.card[data-tid="${CSS.escape(t.id)}"]`).forEach((c) => {
      const box = c.closest(".tile") || c;
      box.classList.toggle("rc-gone", on);
    });
    hide(true);
    try {
      await post("/api/recs/feedback", { id: t.id, action: "not_interested" });
      showUndo(`We won't recommend ${t.title || "that"} again`, async () => {
        hide(false);
        try { await post("/api/recs/feedback", { id: t.id, action: "undo" }); } catch (e) {}
      });
    } catch (e) { hide(false); say("Couldn't save that"); }
  }
  function showUndo(msg, undo) {
    document.querySelector(".rc-undo")?.remove();
    const el = document.createElement("div");
    el.className = "rc-undo";
    el.innerHTML = `<span>${esc(msg)}</span><button type="button">Undo</button>`;
    el.querySelector("button").onclick = () => { el.remove(); undo(); };
    document.body.append(el);
    requestAnimationFrame(() => el.classList.add("show"));
    setTimeout(() => { el.classList.remove("show"); setTimeout(() => el.remove(), 300); }, 6000);
  }
  const notIntBtn = (t) => (t && t.recommended ? `<button class="round-btn" data-a="notint" title="Not interested">${BAN}</button>` : "");
  const notIntItem = (t) => (t && t.recommended ? `<button type="button" data-a="notint">${BAN}<span>Not interested</span></button>` : "");

  /* ---------------------------------------------------------------- settings */
  function bars(list, label) {
    if (!list || !list.length) return "";
    const max = Math.max(0.01, ...list.map((g) => Math.abs(g.weight)));
    return `<div class="rc-col"><h4>${label}</h4>${list.map((g) => {
      const w = Math.round(Math.abs(g.weight) / max * 100);
      return `<div class="rc-bar${g.weight < 0 ? " neg" : ""}" title="${g.weight > 0 ? "+" : ""}${g.weight}"><span>${esc(g.name)}</span><i style="--w:${w}%"></i></div>`;
    }).join("")}</div>`;
  }
  function render(box, p) {
    const s = p.settings || {};
    const sig = p.signals || {};
    const own = s.ownTitlesPerRow === "all" || s.ownTitlesPerRow == null ? "all" : String(s.ownTitlesPerRow);
    const perTitle = s.ownRowsPerTitle === "all" ? "all" : String(s.ownRowsPerTitle == null ? 2 : s.ownRowsPerTitle);
    const tops = p.top || {};
    const empty = !Object.values(tops).some((l) => l && l.length);
    box.innerHTML = `
      <p class="rc-sig">Built from <b>${sig.ratings || 0}</b> rating${sig.ratings === 1 ? "" : "s"}, <b>${sig.library || 0}</b> library title${sig.library === 1 ? "" : "s"}, <b>${sig.lists || 0}</b> on your lists and <b>${sig.watched || 0}</b> finished.${p.building ? ' <span class="rc-busy">Updating…</span>' : ""}</p>
      ${empty ? `<p class="rc-empty">Rate a few titles (★ on any card) and your tastes will show up here.</p>`
        : `<div class="rc-tastes">${bars(tops.genres, "Genres")}${bars(tops.keywords, "Themes")}${bars(tops.people, "People")}${bars(tops.decades, "Decades")}${bars(tops.languages, "Languages")}</div>`}
      ${(p.recent || []).length ? `<h4 class="rc-h">Recent signals</h4><ul class="rc-recent">${p.recent.map((r) => `<li>${esc(r.text)}</li>`).join("")}</ul>` : ""}
      ${(p.samples || []).length ? `<h4 class="rc-h">Picked for you right now</h4><div class="rc-samples">${p.samples.map((it, i) =>
        `<button type="button" class="rc-sample" data-i="${i}">${it.cardImage || it.backdrop || it.poster ? `<img alt="" loading="lazy" src="${esc(it.cardImage || it.backdrop || it.poster)}">` : `<span class="rc-ph"></span>`}<b>${esc(it.title)}</b><small>${esc(it.reason || "")}</small></button>`).join("")}</div>` : ""}
      <h4 class="rc-h">Controls</h4>
      <div class="rc-ctl">
        <label>Wild cards <output>${Math.round((s.wildcardShare ?? 0.15) * 100)}%</output><input type="range" name="wildcardShare" min="0" max="50" step="5" value="${Math.round((s.wildcardShare ?? 0.15) * 100)}"><small>Acclaimed picks outside your usual taste</small></label>
        ${st()?.prefs?.priorityLists ? `<label>Priority list items <output>${Math.round((s.listPrioWeight ?? 0.85) * 100)}%</output><input type="range" name="listPrioWeight" min="0" max="150" step="5" value="${Math.round((s.listPrioWeight ?? 0.85) * 100)}"><small>★ titles in your priority lists (a 10/10 rating is 150%)</small></label>
        <label>Other priority-list items <output>${Math.round((s.listOtherWeight ?? 0.15) * 100)}%</output><input type="range" name="listOtherWeight" min="0" max="100" step="5" value="${Math.round((s.listOtherWeight ?? 0.15) * 100)}"><small>Non-priority titles in those lists</small></label>` : ""}
        <label>Freshness <output>${Math.round((s.freshness ?? 0.3) * 100)}%</output><input type="range" name="freshness" min="0" max="100" step="10" value="${Math.round((s.freshness ?? 0.3) * 100)}"><small>How much newer titles are favoured</small></label>
        <label>Your titles per row<select name="ownTitlesPerRow">${[["all", "All of them"], ["0", "None — only recommendations"], ["3", "Up to 3"], ["5", "Up to 5"], ["10", "Up to 10"], ["20", "Up to 20"]].map(([v, l]) => `<option value="${v}"${v === own ? " selected" : ""}>${l}</option>`).join("")}</select><small>In “Available + Recommended” mode</small></label>
        <label>Allowed rows per movie/show<select name="ownRowsPerTitle">${[...Array.from({ length: 10 }, (_, i) => [String(i + 1), i ? `${i + 1} rows` : "1 row"]), ["all", "Unlimited"]].map(([v, l]) => `<option value="${v}"${v === perTitle ? " selected" : ""}>${l}</option>`).join("")}</select><small>How many Home rows each of your titles can appear in</small></label>
        <label>Maturity limit<select name="maturityMax">${CERTS.map(([v, l]) => `<option value="${v}"${(s.maturityMax || "") === v ? " selected" : ""}>${l}</option>`).join("")}</select><small>For recommended titles</small></label>
        <label class="rc-check"><input type="checkbox" name="includeAnime"${s.includeAnime === false ? "" : " checked"}> Include anime</label>
      </div>
      <div class="rc-genres"><span>Never recommend:</span>${GENRES.map((g) => `<button type="button" class="rc-chip${(s.excludeGenres || []).includes(g) ? " on" : ""}" data-g="${esc(g)}">${esc(g)}</button>`).join("")}</div>
      <div class="rc-actions"><button type="button" class="rc-reset">Reset taste profile</button><small>Clears “not interested”, controls and cached picks. Your ratings stay.</small></div>`;
    // saved -> Home's "Available + Recommended" rows rebuild in place (app.js listens for nimbus:recs-changed)
    const send = debounce((patch) => post("/api/recs/settings", patch).then(() => { document.dispatchEvent(new CustomEvent("nimbus:recs-changed")); refresh(box, true); }).catch(() => say("Couldn't save")), 400);
    box.querySelectorAll("input[type=range]").forEach((r) => r.addEventListener("input", () => {
      r.previousElementSibling.textContent = r.value + "%";
      send({ [r.name]: +r.value / 100 });
    }));
    box.querySelectorAll("select").forEach((sel) => sel.addEventListener("change", () => {
      send({ [sel.name]: sel.name === "ownTitlesPerRow" || sel.name === "ownRowsPerTitle" ? (sel.value === "all" ? "all" : +sel.value) : (sel.value || null) });
    }));
    box.querySelector("input[name=includeAnime]").addEventListener("change", (e) => send({ includeAnime: e.target.checked }));
    box.querySelectorAll(".rc-chip").forEach((c) => c.addEventListener("click", () => {
      c.classList.toggle("on");
      send({ excludeGenres: [...box.querySelectorAll(".rc-chip.on")].map((x) => x.dataset.g) });
    }));
    box.querySelectorAll(".rc-sample").forEach((b) => b.addEventListener("click", () => {
      const it = p.samples[+b.dataset.i];
      try { document.getElementById("themeSheet")?.remove(); document.getElementById("recsSheet")?.remove(); openModal(it); } catch (e) {}
    }));
    const reset = box.querySelector(".rc-reset");
    reset.addEventListener("click", async () => {
      if (!reset.classList.contains("arm")) {
        reset.classList.add("arm"); reset.textContent = "Click again to reset";
        setTimeout(() => { reset.classList.remove("arm"); reset.textContent = "Reset taste profile"; }, 4000);
        return;
      }
      try { await post("/api/recs/settings", { reset: true }); say("Taste profile reset"); } catch (e) { say("Couldn't reset"); }
      refresh(box, true);
    });
  }
  function debounce(fn, ms) {   // merges the patches of quick successive changes into one POST
    let tm, acc = {};
    return (x) => { Object.assign(acc, x); clearTimeout(tm); tm = setTimeout(() => { const a = acc; acc = {}; fn(a); }, ms); };
  }
  async function refresh(box, quiet) {
    if (!quiet) box.innerHTML = `<p class="rc-loading">Loading your taste profile…</p>`;
    try {
      const r = await fetch(q("/api/recs/profile"), { cache: "no-store" });
      const p = await r.json();
      if (!r.ok || p.error) throw new Error(p.error || "x");
      render(box, p);
      if (p.building) setTimeout(() => box.isConnected && refresh(box, true), 2500);
    } catch (e) {
      box.innerHTML = `<p class="rc-empty">Recommendations need a TMDB key and an internet connection.</p>`;
    }
  }
  function section(open) {
    const sec = document.createElement("details");
    sec.className = "rc-section disc";
    if (open) sec.open = true;
    sec.innerHTML = `<summary><span class="disc-chev" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M9 5.5l6.5 6.5L9 18.5"/></svg></span><span>Recommendations</span></summary><p class="sub">What this profile's picks are based on, and how they're chosen.</p><div class="rc-box"></div>`;
    const box = sec.querySelector(".rc-box");
    let loaded = false;
    sec.addEventListener("toggle", () => { if (sec.open && !loaded) { loaded = true; refresh(box); } });
    if (open) { loaded = true; refresh(box); }
    return sec;
  }
  function mountSettings(body) {
    if (!body || body.querySelector(".rc-section")) return;
    const sec = section(false);
    const theme = body.querySelector(".th-section");
    if (theme && theme.nextSibling) body.insertBefore(sec, theme.nextSibling); else body.append(sec);
  }
  function openPanel() {
    document.getElementById("recsSheet")?.remove();
    const ov = document.createElement("div");
    ov.id = "recsSheet";
    ov.className = "rc-sheet-wrap";
    ov.innerHTML = `<div class="rc-sheet" role="dialog" aria-modal="true" aria-label="Recommendations"><div class="rc-sheet-head"><h2>Recommendations</h2><button type="button" class="rc-close" aria-label="Close">✕</button></div></div>`;
    const sec = section(true);
    ov.querySelector(".rc-sheet").append(sec);
    const close = () => { ov.classList.add("leaving"); setTimeout(() => ov.remove(), 180); document.removeEventListener("keydown", onKey, true); };
    const onKey = (e) => { if (e.key === "Escape" && ![...document.querySelectorAll(".rt-pop")].some((p) => p.isConnected && !p.closest("#preview:not(.show)"))) { e.preventDefault(); e.stopPropagation(); close(); } };
    ov.addEventListener("click", (e) => { if (e.target === ov) close(); });
    ov.querySelector(".rc-close").onclick = close;
    document.addEventListener("keydown", onKey, true);
    document.body.append(ov);
    requestAnimationFrame(() => ov.classList.add("open"));
  }

  window.NimbusRecs = { rateBtn, openRate, closeRate, setRating, ratingOf, scoreLine, bindScore, heroChip,
    notInterested, notIntBtn, notIntItem, mountSettings, openPanel };
})();
