/* "Complete this series": every missing episode of a show, found on Prowlarr with your filters, planned into the
   fewest downloads (complete series → season packs → single episodes) and added to qBittorrent with one button.
   Rust core only (server-rs/src/sercomp.rs); on the Python fallback it says so instead of failing.
   Opened from the show page's ⋯ menu and the "missing episodes" banner. */
window.NimbusSeries = (() => {
  // remembered per profile on this device
  const KEY = () => "nimbus.sercomp.filters." + (typeof PROFILE !== "undefined" && PROFILE ? PROFILE.id : "_");
  const LABEL = { resolution: "Resolution", source: "Source", range: "HDR", audio: "Audio", codec: "Codec", channels: "Channels", language: "Language" };
  const QUICK = ["resolution", "source", "range", "audio"];
  const MORE = ["codec", "channels", "language"];
  // Same sort choices and extra filters as the Search Prowlarr bar (prowlarr.js filterBar).
  const SORT_TEXT = { "": "Best match", seeds: "Most seeders", newest: "Newest", smallest: "Smallest", largest: "Largest", indexer: "Indexer order" };
  const EXTRA = ["remux", "indexer", "protocol", "minSize", "minSeeders", "maxSize", "include", "exclude", "maxTotal"];
  const PACK_TEXT = { "": "Best mix", "Complete series": "Complete series only", "Season pack": "Season packs only", "Single episodes": "Single episodes only" };
  const ic = (name, size = 16) => (window.NimbusIcons ? NimbusIcons.icon(name, { size }) : "");
  const DL = () => ic("download") || I.down;
  const gb = (b) => (b == null ? "—" : b >= 1e12 ? (b / 1e12).toFixed(2) + " TB" : b >= 1e9 ? (b / 1e9).toFixed(b >= 1e11 ? 0 : 1) + " GB" : Math.max(1, Math.round(b / 1e6)) + " MB");
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
  let optionsP = null;

  async function getJ(path, signal) {
    const r = await fetch(path, { cache: "no-store", signal });
    const j = await r.json().catch(() => ({}));
    if (r.status === 404) { const e = new Error("rust"); e.rust = true; throw e; }
    if (!r.ok) throw new Error(j.error || "Something went wrong.");
    return j;
  }
  async function post(path, body) {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (r.status === 404 && !j.job && /unknown endpoint|not ported/i.test(j.error || "")) { const e = new Error("rust"); e.rust = true; throw e; }
    if (!r.ok) { const e = new Error(j.error || "Something went wrong."); e.status = r.status; e.body = j; throw e; }
    return j;
  }
  const options = () => (optionsP ||= getJ("/api/sercomp/options").catch((e) => { optionsP = null; throw e; }));
  const loadFilter = () => { try { return JSON.parse(localStorage.getItem(KEY()) || localStorage.getItem("nimbus.sercomp.filters") || "null") || {}; } catch { return {}; } };
  const saveFilter = (f) => { try { localStorage.setItem(KEY(), JSON.stringify(f)); } catch {} };

  function pill(name, label, values, current, texts) {
    const best = ["resolution", "source", "range", "audio"].includes(name) ? "Best available" : "Any";
    const opts = [["", best], ...values.map((v) => [v, (texts && texts[v]) || v])];
    if (texts && texts[""]) opts[0][1] = texts[""];
    return `<label class="prow-pill${current ? " is-set" : ""}"><span class="prow-pill-k">${esc(label)}</span><span class="prow-pill-v">${esc((opts.find((o) => o[0] === (current || "")) || opts[0])[1])}</span>
      <select name="${name}" aria-label="${esc(label)}">${opts.map(([v, t]) => `<option value="${esc(v)}"${v === (current || "") ? " selected" : ""}>${esc(t)}</option>`).join("")}</select>${I.down}</label>`;
  }

  function open(t, sourceButton) {
    if (!t || t.type !== "show") return;
    const wrap = h(`<div class="review-wrap"><section class="review prow-sheet sc-sheet" role="dialog" aria-modal="true" aria-labelledby="sc-title">
      <button class="md-close" type="button" data-x aria-label="Close">${I.x}</button>
      <div class="prow-head">
        <h2 id="sc-title">Complete this series</h2>
        <p class="rv-sub">${esc(t.title)}${t.year ? ` · ${esc(t.year)}` : ""}</p>
        <form class="prow-filters sc-filters" hidden></form>
      </div>
      <div class="prow-body sc-body" aria-live="polite"><p class="prow-status is-loading">Loading…</p></div>
      <footer class="sc-foot" hidden></footer>
    </section></div>`);
    const form = wrap.querySelector(".sc-filters"), body = wrap.querySelector(".sc-body"), foot = wrap.querySelector(".sc-foot");
    let state = null, timer = 0, closed = false, starting = false, filter = loadFilter(), specials = false, searchTitle = "", labels = null, packs = [], askedFor = "";
    const close = () => { closed = true; clearTimeout(timer); wrap.remove(); sourceButton?.focus(); };
    wrap.querySelector("[data-x]").onclick = close;
    wrap.onclick = (e) => { if (e.target === wrap) close(); };
    wrap.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); } });
    document.body.append(wrap);
    requestAnimationFrame(() => wrap.classList.add("show"));
    wrap.querySelector("[data-x]").focus();
    const ref = () => Object.assign({ id: t.id }, t.tmdbId ? { tmdb: t.tmdbId } : {});

    function needsRust() {
      form.hidden = true; foot.hidden = true;
      body.innerHTML = `<div class="sc-empty">${ic("info", 22)}<div><b>This needs the Rust core</b>
        <p>Completing a whole series runs on Nimbus's Rust server. Switch it on in Settings → This server → Server core, then try again.</p></div></div>`;
    }
    function fail(msg) { body.innerHTML = `<p class="prow-status is-error">${I.info}<span>${esc(msg)}</span></p>`; }

    function paintFilters() {
      const more = MORE.filter((k) => filter[k]).length + EXTRA.filter((k) => filter[k] != null && filter[k] !== "").length + (specials ? 1 : 0) + (filter.strict || []).length;
      const idxs = [...new Set([...body.querySelectorAll(".prow-idx")].map((x) => x.textContent.trim()).filter(Boolean))];
      if (filter.indexer && !idxs.includes(filter.indexer)) idxs.push(filter.indexer);
      const presets = window.NimbusProwlarr?.PRESETS || [];
      const active = presets.find((p) => window.NimbusProwlarr.samePreset(filter, p.filter));
      form.innerHTML = `<div class="sc-presets" role="group" aria-label="Quick choices">${presets.map((p) => `<button type="button" class="sc-preset${active === p ? " on" : ""}" data-preset="${esc(p.id)}" aria-pressed="${active === p}"><b>${esc(p.label)}</b><small>${esc(p.hint)}</small></button>`).join("")}</div>
        <div class="prow-pills">${QUICK.map((k) => pill(k, LABEL[k], labels[k] || [], filter[k])).join("")}
        ${pill("pack", "Downloads", packs, filter.pack, PACK_TEXT)}
        ${pill("sort", "Sort", Object.keys(SORT_TEXT).filter(Boolean), filter.sort, SORT_TEXT)}
        <button type="button" class="prow-pill prow-more-f" data-n="${more || ""}" aria-expanded="false">More filters ${I.down}</button>
        <button type="button" class="prow-reset" ${Object.keys(filter).length ? "" : "hidden"}>Reset</button></div>
        <div class="sc-search-title"><label class="field"><span>Search title</span><input name="searchTitle" maxlength="200" value="${esc(searchTitle)}" placeholder="${esc(t.title)}"></label>
          <button type="button" class="small-btn ghost sc-search-title-go" hidden>Search with this title</button></div>
        <div class="sc-more" hidden>
          <div class="prow-pills">${MORE.map((k) => pill(k, LABEL[k], labels[k] || [], filter[k])).join("")}</div>
          <div class="sc-more-grid">
            <label class="field"><span>Remux</span><select name="remux">${[["", "Include"], ["only", "Only remux"], ["no", "Exclude remux"]].map(([v, l]) => `<option value="${v}"${(filter.remux || "") === v ? " selected" : ""}>${l}</option>`).join("")}</select></label>
            <label class="field"><span>Result indexer</span><select name="indexer"><option value="">Any</option>${idxs.map((v) => `<option value="${esc(v)}"${filter.indexer === v ? " selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
            <label class="field"><span>Protocol</span><select name="protocol">${[["", "Any"], ["torrent", "torrent"], ["usenet", "usenet"]].map(([v, l]) => `<option value="${v}"${(filter.protocol || "") === v ? " selected" : ""}>${l}</option>`).join("")}</select></label>
            <label class="field"><span>Min GB</span><input type="number" name="minSize" min="0" step="0.1" inputmode="decimal" value="${esc(filter.minSize ?? "")}"></label>
            <label class="field"><span>At least this many seeders</span><input type="number" name="minSeeders" min="0" step="1" inputmode="numeric" value="${esc(filter.minSeeders ?? "")}"></label>
            <label class="field"><span>Largest size per episode (GB)</span><input type="number" name="maxSize" min="0" step="0.5" inputmode="decimal" value="${esc(filter.maxSize ?? "")}"></label>
            <label class="field"><span>Largest total download (GB)</span><input type="number" name="maxTotal" min="0" step="5" inputmode="decimal" value="${esc(filter.maxTotal ?? "")}" placeholder="No limit"></label>
            <label class="field"><span>Name must include</span><input name="include" placeholder="e.g. AMZN" value="${esc(filter.include || "")}"></label>
            <label class="field"><span>Leave out names with</span><input name="exclude" placeholder="e.g. HDTV CAM" value="${esc(filter.exclude || "")}"></label>
          </div>
          <fieldset class="sc-strict"><legend>Must match exactly</legend>
            <p class="sc-note">Off: Nimbus takes the next best quality for an episode that doesn't exist in what you picked (most in 4K, the rest in 1080p). On: episodes without an exact match are left for you to decide.</p>
            ${[...QUICK, ...MORE].map((k) => `<label class="sc-check"><input type="checkbox" data-strict="${k}"${(filter.strict || []).includes(k) ? " checked" : ""}> ${esc(LABEL[k])}</label>`).join("")}
          </fieldset>
          <label class="sc-check"><input type="checkbox" name="specials"${specials ? " checked" : ""}> Include specials (season 0)</label>
        </div>`;
      form.hidden = false;
      form.onsubmit = (e) => {
        e.preventDefault();
        if (!["searching", "sending"].includes(state?.phase)) restart();
      };
      form.querySelector(".sc-search-title-go").onclick = restart;
      updateSearchTitleControl();
      const moreBtn = form.querySelector(".prow-more-f"), morePanel = form.querySelector(".sc-more");
      moreBtn.onclick = () => { morePanel.hidden = !morePanel.hidden; moreBtn.classList.toggle("on", !morePanel.hidden); moreBtn.setAttribute("aria-expanded", String(!morePanel.hidden)); };
      form.querySelector(".prow-reset").onclick = () => { filter = {}; saveFilter(filter); paintFilters(); changed(); };
      form.querySelectorAll(".sc-preset").forEach((b) => {
        b.onclick = () => {
          const p = presets.find((x) => x.id === b.dataset.preset);
          filter = Object.assign({}, p.filter); saveFilter(filter); paintFilters(); changed();
        };
      });
      form.onchange = (e) => {
        const el = e.target;
        if (el.name === "searchTitle") { searchTitle = el.value.trim(); return; }
        if (el.name === "specials") { specials = el.checked; if (state) restart(); return; }
        if (el.dataset.strict) {
          const set = new Set(filter.strict || []);
          if (el.checked) set.add(el.dataset.strict); else set.delete(el.dataset.strict);
          if (set.size) filter.strict = [...set]; else delete filter.strict;
          saveFilter(filter); changed(); return;
        }
        const v = el.type === "number" ? (el.value === "" ? "" : Number(el.value)) : el.value.trim();
        if (v === "" || v == null) delete filter[el.name]; else filter[el.name] = v;
        saveFilter(filter);
        if (el.tagName === "SELECT") {
          const p = el.closest(".prow-pill");
          if (p) p.querySelector(".prow-pill-v").textContent = el.options[el.selectedIndex].textContent;
          if (p) p.classList.toggle("is-set", !!el.value);
        }
        form.querySelector(".prow-reset").hidden = !Object.keys(filter).length;
        const act = presets.find((p) => window.NimbusProwlarr.samePreset(filter, p.filter));
        form.querySelectorAll(".sc-preset").forEach((b) => { const on = !!act && act.id === b.dataset.preset; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
        changed();
      };
    }

    // a filter change re-plans instantly from what was already found (no new searches)
    let planBusy = null;
    async function changed() {
      if (!state || !state.job) return;
      const mine = (planBusy = {});
      try {
        const st = await post("/api/sercomp/plan", { job: state.job, filter, overrides: [] });
        if (mine === planBusy && !closed) show(st);
      } catch (e) { if (!closed) toastMsg(e.message); }
    }
    const toastMsg = (m) => (typeof toast === "function" ? toast(m) : null);

    function updateSearchTitleControl() {
      const button = form.querySelector(".sc-search-title-go");
      if (button) button.hidden = starting || !state?.job || ["searching", "sending"].includes(state.phase);
    }

    async function restart() {
      if (closed || starting || ["searching", "sending"].includes(state?.phase)) return;
      starting = true;
      updateSearchTitleControl();
      searchTitle = form.elements.searchTitle?.value.trim() || "";
      wrap.querySelector(".sc-pop")?.remove();
      body.innerHTML = `<p class="prow-status is-loading">Checking which episodes you're missing…</p>`;
      foot.hidden = true;
      try {
        const st = await post("/api/sercomp/start", Object.assign(ref(), { filter, specials, searchTitle }));
        if (st.complete) { body.innerHTML = `<div class="sc-empty">${ic("check", 22)}<div><b>You have every aired episode</b><p>Nothing to complete. New episodes show up in the banner when they air.</p></div></div>`; return; }
        show(st);
      } catch (e) { if (e.rust) needsRust(); else fail(e.message); }
      finally { starting = false; updateSearchTitleControl(); }
    }

    function intro(info) {
      foot.hidden = true;
      body.innerHTML = `<div class="sc-intro">
        <p>Nimbus looks for every episode you're missing${info ? ` (<b>${info}</b>)` : ""} with the filters above: a complete-series pack when that's best, season packs for whole seasons, then single episodes for the gaps. You'll see the plan before anything is downloaded.</p>
        <button type="button" class="btn btn-accent sc-go">${I.search}<span>Find every missing episode</span></button></div>`;
      body.querySelector(".sc-go").onclick = restart;
    }

    function poll() {
      clearTimeout(timer);
      if (closed || !state || !["searching", "sending"].includes(state.phase)) return;
      timer = setTimeout(async () => {
        try { show(await getJ(`/api/sercomp/job?job=${encodeURIComponent(state.job)}`)); }
        catch (e) { if (!closed) timer = setTimeout(poll, 3000); }
      }, 1000);
    }

    function show(st) {
      if (closed) return;
      state = st;
      if (st.filter) { filter = st.filter; saveFilter(filter); }
      if (typeof st.specials === "boolean") specials = st.specials;
      if (form.hidden && labels) paintFilters();
      updateSearchTitleControl();
      if (st.phase === "searching") return searching(st);
      if (st.phase === "sending") return sending(st);
      plan(st);
      poll();
    }

    function bar(done, total, label, cancelText) {
      const pct = total ? Math.round((100 * done) / total) : 0;
      return `<div class="sc-progress"><div class="sc-progress-top"><b>${esc(label || "Working…")}</b><span>${total ? `${done} of ${total}` : ""}</span></div>
        <div class="sc-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><i style="width:${pct}%"></i></div>
        ${cancelText ? `<button type="button" class="small-btn ghost sc-cancel">${esc(cancelText)}</button>` : ""}</div>`;
    }
    function querySummary(st) {
      const queries = [...new Set(st.recentQueries || [])];
      if (!queries.length) return "";
      return `<p class="sc-note"><b>Recent Prowlarr queries</b> · ${queries.map((q) => `“${esc(q)}”`).join(" · ")}</p>`;
    }

    function searching(st) {
      foot.hidden = true;
      body.innerHTML = bar(st.progress.done, st.progress.total, st.progress.label || "Searching Prowlarr", "Stop searching")
        + `<p class="sc-note">${st.plan && st.plan.counts ? plural(st.plan.counts.missing, "missing episode") + " · " : ""}${plural(st.searches || 0, "search", "searches")} so far. You can close this; the search carries on and the plan is here when you come back.</p>`;
      body.insertAdjacentHTML("beforeend", querySummary(st));
      body.querySelector(".sc-cancel").onclick = async () => { try { await post("/api/sercomp/cancel", { job: st.job }); } catch {} };
      poll();
    }
    function sending(st) {
      foot.hidden = true;
      const s = st.send || {};
      body.innerHTML = bar(s.at || s.sent || 0, s.total || 0, "Adding downloads…", "Stop");
      body.querySelector(".sc-cancel").onclick = async () => { try { await post("/api/sercomp/cancel", { job: st.job }); } catch {} };
      poll();
    }

    function tagBadges(tags) {
      return ["resolution", "source", "range", "codec", "audio"].flatMap((k) => (tags?.[k] || []).slice(0, k === "range" ? 1 : 1))
        .map((v) => `<span class="q-badge">${esc(v.replace(" / 4K", "").replace("Any HDR", "HDR"))}</span>`).join("");
    }

    function plan(st) {
      const p = st.plan, c = p.counts, done = st.phase === "done";
      const chunks = [querySummary(st)];
      if (st.interrupted) chunks.push(`<p class="prow-status">${I.info}<span>Nimbus restarted while this was running. The plan below is what was found; <button type="button" class="linkish sc-resume">search the rest</button>.</span></p>`);
      if (st.error) chunks.push(`<p class="prow-status is-error">${I.info}<span>${esc(st.error)}</span></p>`);
      const summary = `${plural(p.torrents, "download")} · ${gb(p.totalSize)} · fills ${c.planned} of ${c.missing} missing episode${c.missing === 1 ? "" : "s"}`
        + (c.busy ? ` · ${c.busy} already downloading` : "") + (c.skipped ? ` · ${c.skipped} skipped` : "");
      const space = st.freeSpace != null ? `<span class="sc-space${p.totalSize > st.freeSpace ? " warn" : ""}">${p.totalSize > st.freeSpace ? "Not enough space: " : ""}${gb(st.freeSpace)} free</span>` : "";
      chunks.push(`<div class="sc-summary"><b>${summary}</b>${space}
        ${st.skip?.length ? '<button type="button" class="small-btn ghost sc-restore">Restore skipped episodes</button>' : ""}
        ${!done && (c.unmatched || st.error) ? '<button type="button" class="small-btn ghost sc-again">Check again</button>' : ""}</div>`);
      if (p.quality && p.quality.text && (p.quality.groups.length > 1 || c.unmatched || p.quality.groups.some((g) => g.short))) chunks.push(qualityBlock(st));
      if (p.limited) chunks.push(`<p class="prow-status sc-limited">${ic("info", 16) || I.info}<span>${esc(p.limited.text)} (largest total ${esc(String(p.limited.maxTotal))} GB).</span></p>`);
      if (p.storage && p.storage.fits === false) chunks.push(storageBlock(st));
      if (done) {
        const s = st.send || {};
        chunks.push(`<div class="sc-done">${ic("check", 20)}<div><b>Added ${plural(s.sent || 0, "download")}${s.via === "qbittorrent" ? " to qBittorrent" : " to your torrent app"}.</b>
          <p>New episodes appear in your library as they finish downloading.</p>
          ${(s.failed || []).length ? `<p class="sc-fail">${plural(s.failed.length, "download")} couldn't be added:</p><ul class="sc-faillist">${s.failed.map((f) => `<li><b>${esc(f.title)}</b> — ${esc(f.error)}</li>`).join("")}</ul>` : ""}</div></div>`);
      }
      if (c.unmatched) chunks.push(unmatchedBlock(st));
      for (const s of p.seasons) {
        const picks = s.picks.map((i) => p.picks[i]).filter(Boolean);
        const head = `${s.season === 0 ? "Specials" : `Season ${s.season}`}`;
        const sub = `${plural(s.missing, "missing episode")} · ${s.filled === s.missing ? "all covered" : `${s.filled} covered`}`;
        chunks.push(`<section class="prow-group sc-season"><header class="prow-ghead"><div><h3>${esc(head)}</h3><p>${esc(sub)}</p></div></header>
          <div class="prow-glist">${picks.length ? picks.map((x) => `<div class="prow-result sc-pick">
            <div class="prow-main"><span class="prow-name">${esc(x.title)}</span>
              <span class="prow-tags"><span class="prow-cov${x.tier < 3 ? "" : " single"}">${esc(x.kind)}</span><span class="sc-covers">${esc(x.covers)}</span>${tagBadges(x.tags)}${(x.short || []).length ? `<span class="q-badge sc-nextbest" title="No better copy found for these episodes">Next best</span>` : ""}</span></div>
            <span class="prow-size">${gb(x.size)}</span><span class="prow-seeds">${x.seeders ?? "—"}</span><span class="prow-idx">${esc(x.indexer || "")}</span><span></span></div>`).join("")
          : `<p class="prow-gempty">Nothing planned for this season yet.</p>`}</div></section>`);
      }
      if (p.busy.length) chunks.push(`<section class="prow-group"><header class="prow-ghead"><div><h3>Already downloading</h3><p>In qBittorrent now, so not added again</p></div></header>
        <div class="prow-glist">${p.busy.map((b) => `<div class="prow-result"><div class="prow-main"><span class="prow-name">${esc(b.title)}</span><span class="prow-tags"><span class="sc-covers">${esc(b.covers)}</span></span></div></div>`).join("")}</div></section>`);
      body.innerHTML = chunks.join("");
      body.querySelector(".sc-resume")?.addEventListener("click", searchMore);
      body.querySelector(".sc-again")?.addEventListener("click", restart);
      body.querySelector(".sc-restore")?.addEventListener("click", async (e) => {
        const button = e.currentTarget;
        button.disabled = true;
        try { show(await post("/api/sercomp/plan", { job: st.job, skip: [] })); }
        catch (e) { toastMsg(e.message); }
        finally { button.disabled = false; }
      });
      wireUnmatched(st);
      wireQuality(st);
      // footer: the one button
      foot.hidden = false;
      if (done) {
        foot.innerHTML = `<button type="button" class="btn sc-again">${I.search}<span>Check again</span></button><button type="button" class="btn btn-accent sc-close">Done</button>`;
        foot.querySelector(".sc-close").onclick = close;
        foot.querySelector(".sc-again").onclick = restart;
        return;
      }
      const qbt = st.qbt?.ready;
      foot.innerHTML = `<p class="sc-foot-note">${qbt ? "Goes straight into qBittorrent." : "Each download opens in your torrent app. Connect qBittorrent's Web UI in Settings → Downloads to add them all silently."}</p>
        <button type="button" class="btn btn-accent sc-send" ${p.torrents ? "" : "disabled"}>${DL()}<span>${p.torrents ? `Add all<span class="sc-to"> to ${qbt ? "qBittorrent" : "your torrent app"}</span> (${plural(p.torrents, "torrent")}, ${gb(p.totalSize)})` : "Nothing matches yet"}</span></button>`;
      foot.querySelector(".sc-send").onclick = () => confirmSend(st);
      // the popup, once per plan, when something can't be matched
      const short = (p.quality?.groups || []).some((g) => g.short);
      const key = `${st.job}|${c.unmatched}|${c.short || 0}|${JSON.stringify(st.filter)}|${(st.overrides || []).length}|${(st.skip || []).length}`;
      if ((c.unmatched || short) && askedFor !== key && !wrap.querySelector(".sc-pop") && st.phase === "ready") { askedFor = key; popup(st); }
    }


    // "38 episodes in 4K, 4 in 1080p (no 4K found), 1 not found" — each group can be skipped
    function qualityBlock(st) {
      const q = st.plan.quality;
      return `<section class="sc-quality"><p class="sc-qtext">${esc(q.text)}</p><ul class="sc-qgroups">${q.groups.map((g, i) => `<li class="${g.short ? "short" : ""}">
          <span class="q-badge">${esc(g.label.replace(" / 4K", " 4K"))}</span><span><b>${plural(g.count, "episode")}</b>${g.why ? ` · ${esc(g.why)}` : ""}<br><small>${esc(g.covers)}</small></span>
          ${g.short ? `<button type="button" class="small-btn ghost sc-qskip" data-g="${i}">Skip these</button>` : ""}</li>`).join("")}</ul></section>`;
    }
    function storageBlock(st) {
      const s = st.plan.storage;
      return `<section class="sc-storage"><header><b>This needs ${gb(s.needs)} and ${gb(s.free)} is free</b></header>
        <p class="sc-note">Nothing is changed unless you pick one:</p>
        <div class="sc-sugs">${s.options.map((o, i) => `<button type="button" class="sc-sug sc-store" data-i="${i}"><span>${esc(o.text)}</span><b>${gb(o.bytes)}${o.fits ? " · fits" : ""}${o.lost ? ` · ${plural(o.lost, "episode")} fewer` : ""}</b></button>`).join("")
          || `<p class="sc-note">No smaller copies were found. Free some space, or skip a season.</p>`}</div>
        <p class="sc-note">Or download somewhere else: Settings → Library → Storage.</p></section>`;
    }
    function wireQuality(st) {
      const skipGroup = async (g) => {
        const skip = (st.skip || []).concat(g.episodes);
        try { show(await post("/api/sercomp/plan", { job: st.job, skip })); } catch (e) { toastMsg(e.message); }
      };
      body.querySelectorAll(".sc-qskip").forEach((b) => { b.onclick = () => skipGroup(st.plan.quality.groups[Number(b.dataset.g)]); });
      body.querySelectorAll(".sc-store").forEach((b) => {
        b.onclick = async () => {
          const o = st.plan.storage.options[Number(b.dataset.i)];
          filter = o.filter; saveFilter(filter); paintFilters();
          try { show(await post("/api/sercomp/plan", { job: st.job, filter })); } catch (e) { toastMsg(e.message); }
        };
      });
      return skipGroup;
    }

    function unmatchedBlock(st) {
      const p = st.plan, c = p.counts;
      const eps = p.unmatched.slice(0, 40).map((u) => `<li>${esc(`S${String(u.season).padStart(2, "0")}E${String(u.episode).padStart(2, "0")}`)}${u.title ? ` · ${esc(u.title)}` : ""}${u.searched ? "" : ` <em>not searched yet</em>`}</li>`).join("");
      return `<section class="sc-unmatched"><header><b>${plural(c.unmatched, "episode")} without a release matching your filters</b>
        <button type="button" class="small-btn ghost sc-fix">Fix this</button></header><ul>${eps}${p.unmatched.length > 40 ? `<li>…and ${p.unmatched.length - 40} more</li>` : ""}</ul></section>`;
    }
    function wireUnmatched(st) { body.querySelector(".sc-fix")?.addEventListener("click", () => popup(st)); }

    function popup(st) {
      const p = st.plan, n = p.counts.unmatched;
      wrap.querySelector(".sc-pop")?.remove();
      const groups = (p.quality?.groups || []);
      const shortGroups = groups.map((g, i) => [g, i]).filter(([g]) => g.short);
      const pop = h(`<div class="sc-pop" role="alertdialog" aria-modal="true" aria-labelledby="sc-pop-t"><div class="sc-pop-card">
        <h3 id="sc-pop-t">${esc(p.quality?.text || `${plural(n, "episode")} not found`)}</h3>
        ${shortGroups.length ? `<p>Where your pick doesn't exist, Nimbus took the next best copy:</p>
          <ul class="sc-qgroups">${shortGroups.map(([g, i]) => `<li class="short"><span class="q-badge">${esc(g.label.replace(" / 4K", " 4K"))}</span><span><b>${plural(g.count, "episode")}</b> · ${esc(g.why)}<br><small>${esc(g.covers)}</small></span>
            <button type="button" class="small-btn ghost sc-pskip" data-g="${i}">Skip these</button></li>`).join("")}</ul>` : ""}
        ${n ? `<p><b>${plural(n, "episode")} ${n === 1 ? "has" : "have"} no release${(p.quality?.strict || []).length ? " matching your must-match filters" : ""}.</b> Pick a change that works for ${n === 1 ? "it" : "them"}:</p>` : ""}
        <div class="sc-sugs">${p.suggestions.map((s, i) => `<button type="button" class="sc-sug" data-i="${i}"><span>${esc(s.text)}</span><b>finds ${s.finds} of ${s.of}</b></button>`).join("")
          || (n ? `<p class="sc-note">No release of ${n === 1 ? "it" : "them"} was found with any filter.</p>` : "")}</div>
        ${p.unsearched ? `<button type="button" class="btn sc-search">${I.search}<span>Search the ${plural(p.unsearched, "episode")} not searched yet</span></button>` : ""}
        <div class="sc-pop-acts">${n ? `<button type="button" class="btn sc-skip">Skip the ${plural(n, "missing one")}</button>` : ""}<button type="button" class="btn sc-edit">Change filters</button><button type="button" class="btn btn-accent sc-keep">${shortGroups.length ? "Looks good" : "Keep as is"}</button></div>
      </div></div>`);
      wrap.querySelector(".sc-sheet").append(pop);
      const shut = () => pop.remove();
      pop.querySelector(".sc-keep").onclick = shut;
      pop.querySelector(".sc-edit").onclick = () => { shut(); form.querySelector("select, input")?.focus(); };
      pop.querySelectorAll(".sc-pskip").forEach((b) => {
        b.onclick = async () => {
          shut();
          const skip = (st.skip || []).concat(groups[Number(b.dataset.g)].episodes);
          try { show(await post("/api/sercomp/plan", { job: st.job, skip })); } catch (e) { toastMsg(e.message); }
        };
      });
      pop.querySelector(".sc-skip")?.addEventListener("click", async () => {
        shut();
        const skip = (st.skip || []).concat(p.unmatched.map((u) => [u.season, u.episode]));
        try { show(await post("/api/sercomp/plan", { job: st.job, skip })); } catch (e) { toastMsg(e.message); }
      });
      pop.querySelector(".sc-search")?.addEventListener("click", () => { shut(); searchMore(); });
      pop.querySelectorAll(".sc-sug").forEach((b) => {
        b.onclick = async () => {
          const s = p.suggestions[Number(b.dataset.i)];
          shut();
          const overrides = (st.overrides || []).concat([{ eps: s.episodes, filter: s.filter }]);
          try { show(await post("/api/sercomp/plan", { job: st.job, overrides })); } catch (e) { toastMsg(e.message); }
        };
      });
      (pop.querySelector(".sc-sug") || pop.querySelector(".sc-keep")).focus();
    }

    async function searchMore() {
      try { show(await post("/api/sercomp/search", { job: state.job })); } catch (e) { toastMsg(e.message); }
    }

    async function confirmSend(st) {
      const p = st.plan, qbt = st.qbt?.ready;
      const ok = await new Promise((resolve) => {
        const pop = h(`<div class="sc-pop" role="alertdialog" aria-modal="true" aria-labelledby="sc-conf-t"><div class="sc-pop-card">
          <h3 id="sc-conf-t">Add ${plural(p.torrents, "download")}?</h3>
          <p>${gb(p.totalSize)} for ${plural(p.counts.planned, "episode")} of ${esc((st.show && st.show.title) || t.title)}${qbt ? ", straight into qBittorrent" : ". Each one opens in your torrent app"}.${st.freeSpace != null && p.totalSize > st.freeSpace ? ` <b>That's more than the ${gb(st.freeSpace)} free.</b>` : ""}</p>
          <div class="sc-pop-acts"><button type="button" class="btn sc-no">Cancel</button><button type="button" class="btn btn-accent sc-yes">${DL()}<span>Add them all</span></button></div></div></div>`);
        wrap.querySelector(".sc-sheet").append(pop);
        pop.querySelector(".sc-no").onclick = () => { pop.remove(); resolve(false); };
        pop.querySelector(".sc-yes").onclick = () => { pop.remove(); resolve(true); };
        pop.querySelector(".sc-yes").focus();
      });
      if (!ok) return;
      let gate = { go: true };
      try { if (window.NimbusVPN) gate = await NimbusVPN.before("grab"); } catch {}
      if (!gate.go) return;
      try { show(await post("/api/sercomp/send", gate.anyway ? { job: st.job, anyway: true } : { job: st.job })); }
      catch (e) { toastMsg(e.body?.vpn ? "Your VPN isn't connected." : e.message); }
    }

    // start: options (also tells us the Rust core is there), then any plan already made for this show
    (async () => {
      try {
        const o = await options();
        labels = o.labels; packs = o.packs;
        const q = `/api/sercomp/job?id=${encodeURIComponent(t.id)}${t.tmdbId ? `&tmdb=${encodeURIComponent(t.tmdbId)}` : ""}`;
        const st = await getJ(q);
        // a plan made earlier keeps the filters it was made with
        if (st && st.job && st.filter && typeof st.filter === "object") { filter = Object.assign({}, st.filter); specials = !!st.specials; }
        searchTitle = st?.searchTitle || "";
        paintFilters();
        if (st && st.job) show(st);
        else {
          const info = await window.NimbusProwlarr?.missingInfo?.(t).catch(() => null);
          intro(info && info.matched && !info.earlierSeasons?.length && info.inLibrary !== false ? plural(info.missingCount, "missing episode") : "");
        }
      } catch (e) { if (e.rust) needsRust(); else fail(e.message); }
    })();
  }

  return { open };
})();
