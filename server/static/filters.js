/* Nimbus — extra filters (age rating, sub-genres, year, length, language/country, score)
   and Settings → Data (backup export/import).
   app.js calls these hooks if present:
     NimbusFilters.blank()            -> extra keys merged into every blank filter
     NimbusFilters.active(f)          -> true if any extra filter is set
     NimbusFilters.match(t, f)        -> local (library) match for the extra filters
     NimbusFilters.query(f)           -> "&cert=…&subgenres=…" appended to /api/catalog/filter
     NimbusFilters.mount(bar, f, sync, onChange) -> adds the controls to a filter bar
     NimbusFilters.mountData(body)    -> adds the Data section to Settings
   Server params (see server/API_NOTES.md "Filters"): cert, sub, subExclude, from, to,
   runtime (lt90|90-120|120-150|gt150 films, lt30|30-60|gt60 TV), lang, country, score.
   Library titles are narrowed with /api/library/filter (NimbusFilters.refineLocal). */
(function () {
  "use strict";
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const DOWN = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>`;
  const X = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M6 6l12 12M18 6 6 18"/></svg>`;
  const SEARCH = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>`;

  const CERTS = ["U", "PG", "12", "15", "18"];
  const DECADES = [2020, 2010, 2000, 1990, 1980, 1970];
  const RUNTIMES = [
    { k: "lt90", label: "Under 90 min", lo: 0, hi: 89, kind: "movie" },
    { k: "90-120", label: "90–120 min", lo: 90, hi: 120, kind: "movie" },
    { k: "120-150", label: "2–2½ hours", lo: 120, hi: 150, kind: "movie" },
    { k: "gt150", label: "Over 2½ hours", lo: 151, hi: 9999, kind: "movie" },
    { k: "lt30", label: "Under 30 min", lo: 0, hi: 29, kind: "tv" },
    { k: "30-60", label: "30–60 min", lo: 30, hi: 60, kind: "tv" },
    { k: "gt60", label: "Over an hour", lo: 61, hi: 9999, kind: "tv" },
  ];
  let LANGS = [["en", "English"], ["ko", "Korean"], ["ja", "Japanese"], ["fr", "French"], ["es", "Spanish"], ["de", "German"],
    ["it", "Italian"], ["hi", "Hindi"], ["zh", "Chinese"], ["pt", "Portuguese"], ["sv", "Swedish"], ["da", "Danish"], ["no", "Norwegian"], ["tr", "Turkish"]];
  let COUNTRIES = [["GB", "UK"], ["US", "USA"], ["KR", "South Korea"], ["JP", "Japan"], ["FR", "France"], ["ES", "Spain"], ["DE", "Germany"], ["IN", "India"]];
  const SHORT_COUNTRY = { "United Kingdom": "UK", "United States": "USA" };
  const SCORES = [0, 6, 7, 8];
  const FALLBACK_SUBS = ["Psychological Thriller", "Crime Thriller", "Heist", "Spy", "Survival", "Dystopian", "Time Travel", "Superhero",
    "Zombie", "Slasher", "Supernatural", "Mystery / Whodunit", "Courtroom", "Coming of Age", "Romantic Comedy", "Dark Comedy", "Satire",
    "Sports", "Martial Arts", "War", "Based on a True Story", "Space", "Cyberpunk", "Post-apocalyptic", "Anime", "Mockumentary",
    "Musical", "Isekai", "Revenge", "Serial Killer"];
  const slug = (s) => String(s).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

  /* ---------- sub-genres, languages and countries (from /api/genres when the server has them) */
  let SUBS = FALLBACK_SUBS.map((n) => ({ key: slug(n), name: n }));
  // wait for the sign-in gate (account.js loads after this file): on a not-yet-signed-in device this was a 401
  const afterGate = () => new Promise((r) => setTimeout(r, 0)).then(() => (window.NimbusAccount && window.NimbusAccount.gated) || null);
  const subsReady = afterGate().then(() => fetch("/api/genres")).then((r) => (r.ok ? r.json() : null)).then((j) => {
    if (!j) return;
    const list = j.subgenres;
    if (Array.isArray(list) && list.length) SUBS = list.map((x) => (typeof x === "string" ? { key: slug(x), name: x } : { key: x.key || slug(x.name), name: x.name || x.key }));
    if (Array.isArray(j.languages) && j.languages.length) LANGS = j.languages.map((x) => [x.code, x.name]);
    if (Array.isArray(j.countries) && j.countries.length) COUNTRIES = j.countries.map((x) => [x.code, SHORT_COUNTRY[x.name] || x.name]);
    document.querySelectorAll(".filter-wrap").forEach((b) => b._fxLists?.());
  }).catch(() => {});
  const subName = (k) => { const n = SUBS.find((x) => x.key === k)?.name || k; return n.startsWith("Mystery / ") ? n.slice(10) : n; };

  /* ---------- state hooks */
  const blank = () => ({ certs: [], subs: [], subsEx: [], yFrom: "", yTo: "", runtime: "", lang: "", country: "", score: 0, status: [], onDisk: false });
  const STATUSES = [["released", "Released"], ["upcoming", "Coming soon"], ["ongoing", "Ongoing series"], ["ended", "Ended series"]];
  const active = (f) => !!f && ((f.certs || []).length > 0 || (f.subs || []).length > 0 || (f.subsEx || []).length > 0 ||
    !!f.yFrom || !!f.yTo || !!f.runtime || !!f.lang || !!f.country || !!f.score || (f.status || []).length > 0 || !!f.onDisk);
  /* "Downloaded (on this device)": library titles whose files sit on this computer's own disks — not titles streamed
     from a remote/cloud library folder (Google Drive etc.). Library-only, decided locally (app.js folderOf). */
  const onThisDevice = (t) => !!t.available && !(typeof folderOf === "function" && folderOf(t)?.remote);   // eslint-disable-line no-undef
  const normCert = (c) => {
    c = String(c || "").toUpperCase().trim();
    if (!c) return "";
    if (c === "12A") return "12";
    if (/^(U|PG|12|15|18)$/.test(c)) return c;
    const map = { G: "U", "TV-Y": "U", "TV-G": "U", "TV-Y7": "PG", "TV-PG": "PG", "PG-13": "12", "TV-14": "12", R: "15", "NC-17": "18", "TV-MA": "18", R18: "18" };
    return map[c] || "";
  };
  const itemCert = (t) => normCert((t.ageRating && t.ageRating.cert) || t.cert || t.maturity);
  const itemTags = (t) => [...(t.subgenres || []), ...(t.keywords || []), ...(t.tags || []), ...(t.moods || [])]
    .map((x) => (typeof x === "string" ? x : x && (x.name || x.key)) || "").map((x) => String(x).toLowerCase());
  function match(t, f) {
    if (!active(f)) return true;
    // lenient: only reject on data we actually have (the server has already filtered catalogue pages,
    // and library titles are narrowed precisely by refineLocal)
    if (f.certs.length) { const c = itemCert(t); if (c && !f.certs.includes(c)) return false; }
    if (f.onDisk && !onThisDevice(t)) return false;
    if ((f.status || []).length) {
      const d = t.releaseDate || t.release_date || t.first_air_date || "";
      const upcoming = !t.available && (t.released === false || (t.released !== true && !!d && d > new Date().toISOString().slice(0, 10)));
      const st = String(t.tvStatus || t.status || "").toLowerCase();
      const isShow = t.type === "show" || t.type === "tv";
      const ok = f.status.some((s) => s === "released" ? !upcoming : s === "upcoming" ? upcoming
        : s === "ongoing" ? isShow && !upcoming && (!st || /returning|production|planned|pilot/.test(st))
        : s === "ended" ? isShow && !upcoming && (!st || /ended|cancel/.test(st)) : true);
      if (!ok) return false;
    }
    const y = parseInt(t.year || (t.releaseDate || t.release_date || t.first_air_date || "").slice(0, 4), 10);
    if (f.yFrom && !(y >= +f.yFrom)) return false;
    if (f.yTo && !(y <= +f.yTo)) return false;
    if (f.runtime) {
      const r = RUNTIMES.find((x) => x.k === f.runtime);
      if (r && (r.kind === "movie") !== (t.type !== "show")) return false;   // a film length hides shows and vice versa
      const m = +(t.type === "show" ? t.episodeRuntime || t.runtime : t.runtime) || 0;
      if (r && m && !(m >= r.lo && m <= r.hi)) return false;
    }
    if (f.lang && t.originalLanguage && t.originalLanguage !== f.lang) return false;
    if (f.lang && !t.originalLanguage && t.original_language && t.original_language !== f.lang) return false;
    if (f.country) { const cs = t.originCountry || t.origin_country || t.countries; if (Array.isArray(cs) && cs.length && !cs.includes(f.country)) return false; }
    if (f.score) { const s = +(t.voteAverage ?? t.vote_average ?? t.rating ?? 0); if (s && s < f.score) return false; }
    if (f.subsEx.length) {   // exclusions we can see locally (sub-genre inclusion is decided by the server)
      const tags = itemTags(t);
      const has = (k) => { const base = subName(k).toLowerCase().split(" / ")[0]; return tags.some((x) => x === k || x === base); };
      if (f.subsEx.some(has)) return false;
    }
    return true;
  }
  function query(f) {
    if (!active(f)) return "";
    const p = [];
    const add = (k, v) => { if (v !== "" && v != null && v !== 0) p.push(`${k}=${encodeURIComponent(v)}`); };
    add("cert", f.certs.join(","));
    add("sub", f.subs.join(","));
    add("subExclude", f.subsEx.join(","));
    add("from", f.yFrom); add("to", f.yTo);
    add("runtime", f.runtime); add("lang", f.lang); add("country", f.country);
    add("score", f.score || "");
    add("status", (f.status || []).join(","));
    return p.length ? "&" + p.join("&") : "";
  }

  /* ---------- filter bar controls */
  const badge = (c) => (window.NimbusIcons && NimbusIcons.rating ? NimbusIcons.rating(c, { size: 22 }) : `<b>${esc(c)}</b>`);
  function mount(bar, f, sync, onChange) {
    Object.assign(f, { ...blank(), ...f });
    const fbar = bar.querySelector(".filter-bar"), clear = fbar.querySelector(".fb-clear");
    const ageBtn = el(`<button class="fb-btn fx-age-btn" data-x="age" type="button">Age rating <span class="fb-count fx-c-age"></span>${DOWN}</button>`);
    const moreBtn = el(`<button class="fb-btn fx-more-btn" data-x="more" type="button">More filters <span class="fb-count fx-c-more"></span>${DOWN}</button>`);
    fbar.insertBefore(ageBtn, clear); fbar.insertBefore(moreBtn, clear);

    const ageRow = `<div class="fx-chips">${CERTS.map((c) => `<button type="button" class="fx-cert" data-cert="${c}" aria-label="Rated ${c}">${badge(c)}<span>${c === "12" ? "12 / 12A" : c}</span></button>`).join("")}</div>`;
    const agePanel = el(`<div class="fb-panel fx-panel" data-xpanel="age"><p class="fb-hint">Show titles rated…</p>${ageRow}</div>`);
    const curY = new Date().getFullYear();
    const morePanel = el(`<div class="fb-panel fx-panel fx-more" data-xpanel="more">
      <section class="fx-sec fx-sec-age"><h4>Age rating</h4>${ageRow}</section>
      <section class="fx-sec"><h4>Year</h4><div class="fx-chips">${DECADES.map((d) => `<button type="button" class="fx-pill" data-decade="${d}">${d}s</button>`).join("")}
        <button type="button" class="fx-pill" data-decade="old">Older</button></div>
        <div class="fx-range"><label>From <input type="number" inputmode="numeric" min="1900" max="${curY + 2}" placeholder="1900" data-y="yFrom"></label>
        <label>To <input type="number" inputmode="numeric" min="1900" max="${curY + 2}" placeholder="${curY}" data-y="yTo"></label></div></section>
      <section class="fx-sec"><h4>Length</h4><div class="fx-chips fx-run-row"><span class="fx-lbl">Films</span>${RUNTIMES.filter((r) => r.kind === "movie").map((r) => `<button type="button" class="fx-pill" data-run="${r.k}">${r.label}</button>`).join("")}</div>
        <div class="fx-chips fx-run-row"><span class="fx-lbl">Episodes</span>${RUNTIMES.filter((r) => r.kind === "tv").map((r) => `<button type="button" class="fx-pill" data-run="${r.k}">${r.label}</button>`).join("")}</div></section>
      <section class="fx-sec"><h4>Language</h4><div class="fx-chips fx-langs"></div></section>
      <section class="fx-sec"><h4>Country</h4><div class="fx-chips fx-countries"></div></section>
      <section class="fx-sec"><h4>Availability</h4><div class="fx-chips"><button type="button" class="fx-pill" data-ondisk title="Titles whose files are on this computer's own drives — not streamed from a cloud folder">Downloaded (on this device)</button></div></section>
      <section class="fx-sec"><h4>Status</h4><div class="fx-chips">${STATUSES.map(([k, n]) => `<button type="button" class="fx-pill" data-status="${k}">${n}</button>`).join("")}</div></section>
      <section class="fx-sec"><h4>Score</h4><div class="fx-chips">${SCORES.map((s) => `<button type="button" class="fx-pill" data-score="${s}">${s ? `★ ${s}+` : "Any"}</button>`).join("")}</div></section>
    </div>`);
    const anchor = bar.querySelector(".genre-pop");
    anchor.after(agePanel, morePanel);
    const drawLists = () => {
      morePanel.querySelector(".fx-langs").innerHTML = LANGS.map(([k, n]) => `<button type="button" class="fx-pill" data-lang="${esc(k)}">${esc(n)}</button>`).join("");
      morePanel.querySelector(".fx-countries").innerHTML = COUNTRIES.map(([k, n]) => `<button type="button" class="fx-pill" data-country="${esc(k)}">${esc(n)}</button>`).join("");
    };
    drawLists();
    bar._fxLists = () => { drawLists(); bar._fx?.(); };

    // ONE combined genre list: the base genres + the sub-genres, merged, de-duplicated and alphabetical
    anchor.classList.add("fx-merged");
    const baseGenres = () => [...anchor.querySelectorAll("button[data-g]")].map((b) => b.dataset.g);
    const mergedList = () => {
      const base = baseGenres(), lower = new Set(base.map((g) => g.toLowerCase()));
      const out = base.map((g) => ({ id: "g:" + g, name: g, g }));
      for (const sg of SUBS) {
        const parts = sg.name.split(" / ").map((x) => x.trim());
        if (lower.has(sg.name.toLowerCase()) || (parts.length === 1 && lower.has(parts[0].toLowerCase()))) continue;   // e.g. Anime, War
        // "Mystery / Whodunit" next to the Mystery genre → just "Whodunit"
        const name = parts.length > 1 && lower.has(parts[0].toLowerCase()) ? parts.slice(1).join(" / ") : sg.name;
        if (lower.has(name.toLowerCase()) || out.some((o) => o.name.toLowerCase() === name.toLowerCase())) continue;
        out.push({ id: "s:" + sg.key, name, s: sg.key });
      }
      return out.sort((a, b) => a.name.localeCompare(b.name));
    };
    const gHead = el(`<div class="fx-gen-head"><p class="fb-hint">Tap once to include, twice to exclude.</p>
      <label class="fx-subs-search">${SEARCH}<input type="search" placeholder="Search genres" aria-label="Search genres" autocomplete="off" spellcheck="false"></label></div>`);
    const gList = el(`<div class="fx-gen-list"></div>`);
    anchor.prepend(gHead); anchor.append(gList);
    const subsInput = gHead.querySelector("input");
    const stateOf = (m) => m.g ? (f.genres.includes(m.g) ? "inc" : f.exclude.includes(m.g) ? "exc" : "")
      : (f.subs.includes(m.s) ? "inc" : f.subsEx.includes(m.s) ? "exc" : "");
    const drawSubs = () => {
      const q = subsInput.value.trim().toLowerCase();
      const items = mergedList().filter((m) => !q || m.name.toLowerCase().includes(q));
      gList.innerHTML = items.length ? items.map((m) => {
        const st = stateOf(m);
        return `<button type="button" data-mg="${esc(m.id)}" class="${st === "inc" ? "on" : st === "exc" ? "exc" : ""}"
          title="${st === "inc" ? "Included — tap to exclude" : st === "exc" ? "Excluded — tap to clear" : "Tap to include"}"><i class="gi">${st === "inc" ? "✓" : st === "exc" ? "✕" : ""}</i>${esc(m.name)}</button>`;
      }).join("") : `<p class="fb-hint">No genres match “${esc(subsInput.value)}”</p>`;
    };
    subsInput.addEventListener("input", drawSubs);
    subsInput.addEventListener("keydown", (e) => e.stopPropagation());
    subsReady.then(drawSubs);

    // active-filter chips
    const chips = el(`<div class="fx-active" aria-label="Active filters"></div>`);
    bar.append(chips);

    const closeMine = () => { bar.querySelectorAll(".fx-panel.open").forEach((p) => p.classList.remove("open")); bar.querySelectorAll("[data-x].expanded").forEach((b) => b.classList.remove("expanded")); };
    const openMine = (name) => {
      const p = bar.querySelector(`[data-xpanel="${name}"]`), was = p.classList.contains("open");
      // close the built-in panels (genres / franchise)
      if (bar.dataset.open) { bar.querySelector(`[data-a="${bar.dataset.open}"]`)?.click(); }
      closeMine();
      if (!was) { p.classList.add("open"); bar.querySelector(`[data-x="${name}"]`).classList.add("expanded"); }
    };
    const changed = () => { sync(); onChange(); };

    bar.addEventListener("click", (e) => {
      if (e.target.closest("[data-a]")) { closeMine(); return; }   // opening a built-in panel closes ours
      const x = e.target.closest("[data-x]"); if (x) { openMine(x.dataset.x); return; }
      const c = e.target.closest("[data-cert]");
      if (c) { const v = c.dataset.cert; f.certs = f.certs.includes(v) ? f.certs.filter((z) => z !== v) : [...f.certs, v]; return changed(); }
      const s = e.target.closest("[data-mg]");
      if (s) {
        e.stopPropagation();
        const [kind, k] = [s.dataset.mg.slice(0, 1), s.dataset.mg.slice(2)];
        const [inc, exc] = kind === "g" ? ["genres", "exclude"] : ["subs", "subsEx"];
        if (f[inc].includes(k)) { f[inc] = f[inc].filter((z) => z !== k); f[exc] = [...f[exc], k]; }
        else if (f[exc].includes(k)) f[exc] = f[exc].filter((z) => z !== k);
        else f[inc] = [...f[inc], k];
        return changed();
      }
      const d = e.target.closest("[data-decade]");
      if (d) {
        const v = d.dataset.decade;
        const [lo, hi] = v === "old" ? ["", "1969"] : [v, String(+v + 9)];
        if (f.yFrom === lo && f.yTo === hi) { f.yFrom = ""; f.yTo = ""; } else { f.yFrom = lo; f.yTo = hi; }
        return changed();
      }
      const r = e.target.closest("[data-run]"); if (r) { f.runtime = f.runtime === r.dataset.run ? "" : r.dataset.run; return changed(); }
      const l = e.target.closest("[data-lang]"); if (l) { f.lang = f.lang === l.dataset.lang ? "" : l.dataset.lang; return changed(); }
      const co = e.target.closest("[data-country]"); if (co) { f.country = f.country === co.dataset.country ? "" : co.dataset.country; return changed(); }
      const stb = e.target.closest("[data-status]");
      if (stb) { const v = stb.dataset.status; f.status = (f.status || []).includes(v) ? f.status.filter((z) => z !== v) : [...(f.status || []), v]; return changed(); }
      if (e.target.closest("[data-ondisk]")) { f.onDisk = !f.onDisk; return changed(); }
      const sc = e.target.closest("[data-score]"); if (sc) { f.score = +sc.dataset.score; return changed(); }
      const rm = e.target.closest("[data-rm]");
      if (rm) {
        const [k, v] = rm.dataset.rm.split(":");
        if (k === "cert") f.certs = f.certs.filter((z) => z !== v);
        else if (k === "sub") { f.subs = f.subs.filter((z) => z !== v); f.subsEx = f.subsEx.filter((z) => z !== v); }
        else if (k === "genre") { f.genres = f.genres.filter((z) => z !== v); f.exclude = f.exclude.filter((z) => z !== v); }
        else if (k === "year") { f.yFrom = ""; f.yTo = ""; }
        else if (k === "franchise") f.franchise = "";
        else if (k === "score") f.score = 0;
        else if (k === "status") f.status = (f.status || []).filter((z) => z !== v);
        else if (k === "onDisk") f.onDisk = false;
        else f[k] = "";
        return changed();
      }
      if (e.target.closest("[data-clearall]")) { bar.querySelector('[data-a="clear"]')?.click(); }
    });
    let yTimer = null;
    morePanel.querySelectorAll("[data-y]").forEach((inp) => {
      inp.addEventListener("keydown", (e) => e.stopPropagation());
      inp.addEventListener("input", () => {
        clearTimeout(yTimer);
        yTimer = setTimeout(() => {
          const v = inp.value.trim();
          if (v && (v.length !== 4 || isNaN(+v))) return;
          f[inp.dataset.y] = v; changed();
        }, 450);
      });
    });
    // outside click / Escape closes our panels
    const outside = (e) => { if (!bar.isConnected) return document.removeEventListener("pointerdown", outside, true); if (!bar.contains(e.target)) closeMine(); };
    document.addEventListener("pointerdown", outside, true);
    bar.addEventListener("keydown", (e) => { if (e.key === "Escape" && bar.querySelector(".fx-panel.open")) { e.stopPropagation(); closeMine(); } });

    const yearLabel = () => (f.yFrom && f.yTo ? (f.yTo - f.yFrom === 9 && f.yFrom % 10 === 0 ? `${f.yFrom}s` : `${f.yFrom}–${f.yTo}`) : f.yFrom ? `From ${f.yFrom}` : `Up to ${f.yTo}`);
    const refresh = () => {
      bar.querySelectorAll("[data-cert]").forEach((b) => b.classList.toggle("on", f.certs.includes(b.dataset.cert)));
      bar.querySelectorAll("[data-decade]").forEach((b) => {
        const v = b.dataset.decade, [lo, hi] = v === "old" ? ["", "1969"] : [v, String(+v + 9)];
        b.classList.toggle("on", f.yFrom === lo && f.yTo === hi);
      });
      bar.querySelectorAll("[data-run]").forEach((b) => b.classList.toggle("on", f.runtime === b.dataset.run));
      bar.querySelectorAll("[data-lang]").forEach((b) => b.classList.toggle("on", f.lang === b.dataset.lang));
      bar.querySelectorAll("[data-country]").forEach((b) => b.classList.toggle("on", f.country === b.dataset.country));
      bar.querySelectorAll("[data-score]").forEach((b) => b.classList.toggle("on", (f.score || 0) === +b.dataset.score));
      bar.querySelectorAll("[data-status]").forEach((b) => b.classList.toggle("on", (f.status || []).includes(b.dataset.status)));
      bar.querySelectorAll("[data-ondisk]").forEach((b) => b.classList.toggle("on", !!f.onDisk));
      morePanel.querySelectorAll("[data-y]").forEach((inp) => { if (document.activeElement !== inp) inp.value = f[inp.dataset.y] || ""; });
      drawSubs();
      const nAge = f.certs.length;
      const nMore = (f.yFrom || f.yTo ? 1 : 0) + (f.runtime ? 1 : 0) + (f.lang ? 1 : 0) + (f.country ? 1 : 0) + (f.score ? 1 : 0) + (f.status || []).length + (f.onDisk ? 1 : 0);
      ageBtn.querySelector(".fx-c-age").textContent = nAge ? `· ${nAge}` : "";
      ageBtn.classList.toggle("on", nAge > 0);
      moreBtn.querySelector(".fx-c-more").textContent = nMore ? `· ${nMore}` : "";
      moreBtn.classList.toggle("on", nMore > 0);
      // the Genres button count includes sub-genres
      const gb = bar.querySelector('[data-a="genres"]');
      if (gb) {
        const n = f.genres.length + f.exclude.length + f.subs.length + f.subsEx.length;
        gb.querySelector(".fb-count").textContent = n ? `· ${n}` : "";
        gb.classList.toggle("on", n > 0);
      }
      // chips
      const list = [];
      const chip = (rm, label, exc) => list.push(`<button type="button" class="fx-chip${exc ? " exc" : ""}" data-rm="${esc(rm)}" title="Remove">${exc ? "Not " : ""}${esc(label)}${X}</button>`);
      f.genres.forEach((g) => chip(`genre:${g}`, g)); f.exclude.forEach((g) => chip(`genre:${g}`, g, true));
      f.subs.forEach((k) => chip(`sub:${k}`, subName(k))); f.subsEx.forEach((k) => chip(`sub:${k}`, subName(k), true));
      f.certs.forEach((c) => chip(`cert:${c}`, `Rated ${c === "12" ? "12/12A" : c}`));
      if (f.yFrom || f.yTo) chip("year:", yearLabel());
      if (f.runtime) chip("runtime:", RUNTIMES.find((r) => r.k === f.runtime)?.label || f.runtime);
      if (f.lang) chip("lang:", LANGS.find(([k]) => k === f.lang)?.[1] || f.lang);
      if (f.country) chip("country:", COUNTRIES.find(([k]) => k === f.country)?.[1] || f.country);
      if (f.score) chip("score:", `★ ${f.score}+`);
      if (f.onDisk) chip("onDisk:", "Downloaded (on this device)");
      (f.status || []).forEach((v) => chip(`status:${v}`, STATUSES.find(([k]) => k === v)?.[1] || v));
      if (f.franchise) chip("franchise:", typeof franchiseName === "function" ? franchiseName(f.franchise) : f.franchise);   // eslint-disable-line no-undef
      chips.innerHTML = list.length ? list.join("") + `<button type="button" class="fx-clearall" data-clearall>Clear all</button>` : "";
      chips.classList.toggle("show", list.length > 0);
    };
    bar._fx = refresh;
    refresh();
  }

  /* ---------- Settings → Data */
  function mountData(body) {
    if (!body || body.querySelector(".fx-data")) return;
    const sec = el(`<section class="fx-data">
      <h3 style="margin:40px 0 10px">Your data</h3>
      <p class="sub fx-data-where" style="margin-bottom:14px">Profiles, progress, My List, likes, subtitle timings and settings.</p>
      <div class="fx-data-row">
        <div class="fx-data-card">
          <h4>Export backup</h4>
          <p class="sub">Download one file with everything except caches — keep it safe or use it to move Nimbus to another computer.</p>
          <label class="check"><input type="checkbox" name="keys"> Include accounts &amp; API keys</label>
          <button class="btn btn-accent" type="button" data-act="export">Export backup</button>
        </div>
        <div class="fx-data-card">
          <h4>Import backup</h4>
          <p class="sub">Restore from a Nimbus backup file. Your current data is backed up automatically first.</p>
          <input type="file" accept=".zip,application/zip" hidden>
          <button class="small-btn ghost" type="button" data-act="import">Choose backup file…</button>
          <p class="sub fx-data-msg" role="status"></p>
        </div>
      </div></section>`);
    body.append(sec);
    fetch("/api/status", { cache: "no-store" }).then((r) => r.json()).then((j) => {
      if (j && j.canManage === false) { sec.remove(); return; }
      if (j && j.dataDir) sec.querySelector(".fx-data-where").innerHTML = `Nimbus stores your data in <code>${esc(j.dataDir)}</code> — profiles, progress, My List, likes, subtitle timings and settings.`;
    }).catch(() => {});
    const msg = sec.querySelector(".fx-data-msg"), file = sec.querySelector("input[type=file]");
    const say = (t, bad) => { msg.textContent = t; msg.classList.toggle("bad", !!bad); };
    sec.querySelector('[data-act="export"]').onclick = async (e) => {
      const btn = e.currentTarget, keys = sec.querySelector('[name="keys"]').checked ? 1 : 0;
      btn.disabled = true; btn.textContent = "Preparing…";
      try {
        const r = await fetch(`/api/backup?keys=${keys}`);
        if (r.status === 404) throw new Error("This Nimbus server is too old for backups — restart Nimbus after updating.");
        if (r.status === 403) throw new Error("Only the host can export backups.");
        if (!r.ok) throw new Error("Couldn't create the backup.");
        const blob = await r.blob();
        const cd = r.headers.get("Content-Disposition") || "";
        const name = (cd.match(/filename="?([^";]+)"?/) || [])[1] || `Nimbus-backup-${new Date().toISOString().slice(0, 10)}.zip`;
        const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name;
        document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
        window.toast && toast(keys ? "Backup downloaded — it includes your API keys, keep it private" : "Backup downloaded");
      } catch (err) { window.toast ? toast(err.message) : alert(err.message); }
      finally { btn.disabled = false; btn.textContent = "Export backup"; }
    };
    sec.querySelector('[data-act="import"]').onclick = () => file.click();
    file.onchange = async () => {
      const f = file.files[0]; file.value = "";
      if (!f) return;
      if (!confirm(`Restore from “${f.name}”?\n\nYour current profiles, progress and settings will be replaced. A backup of them is saved first.`)) return;
      say("Restoring…");
      try {
        const fd = new FormData(); fd.append("file", f, f.name);
        const r = await fetch("/api/backup/import", { method: "POST", body: fd });
        if (r.status === 404) throw new Error("This Nimbus server is too old for backups — restart Nimbus after updating.");
        const j = await r.json().catch(() => ({}));
        if (!r.ok || j.error) throw new Error(j.error || "That file couldn't be restored.");
        const parts = [];
        const nFiles = Array.isArray(j.restored) ? j.restored.length : typeof j.restored === "number" ? j.restored : 0;
        const nProf = Array.isArray(j.profiles) ? j.profiles.length : typeof j.profiles === "number" ? j.profiles : 0;
        if (nProf) parts.push(`${nProf} profile${nProf === 1 ? "" : "s"}`);
        if (nFiles) parts.push(`${nFiles} file${nFiles === 1 ? "" : "s"}`);
        const nSkip = Array.isArray(j.skipped) ? j.skipped.length : 0;
        say(`Restored${parts.length ? " " + parts.join(" · ") : ""}${nSkip ? ` (${nSkip} skipped)` : ""}${j.includedKeys ? " — API keys included" : ""}. Reloading…`);
        setTimeout(() => location.reload(), 1600);
      } catch (err) { say(err.message, true); }
    };
  }

  /** narrow library titles with the server's /api/library/filter (it knows sub-genres, language, score… from cached TMDB details) */
  async function refineLocal(list, f) {
    if (!active(f) || !list.length) return list;
    try {
      const r = await fetch("/api/library/filter?" + query(f).slice(1) + `&type=${encodeURIComponent(f.type || "all")}&genres=${encodeURIComponent((f.genres || []).join(","))}&exclude=${encodeURIComponent((f.exclude || []).join(","))}`);
      if (!r.ok) return list;
      const j = await r.json();
      if (!Array.isArray(j.ids)) return list;
      const ok = new Set(j.ids);
      return list.filter((t) => ok.has(t.id) || (t.copies || []).some((c) => ok.has(c)));
    } catch { return list; }
  }

  window.NimbusFilters = { blank, active, match, query, mount, mountData, normCert, refineLocal };
})();
