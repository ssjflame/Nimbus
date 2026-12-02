/* Library → Select → Delete…  (and the same on Downloads).
   Pick films, shows, seasons or episodes, see exactly what will be removed and from where, then type a phrase to confirm.
   scope "server": removes files from the server for everyone (host only). scope "device": a client app passes its own
   getPlan/run to NimbusLibDelete.openSheet() and the same sheet removes only that device's offline copy. */
window.NimbusLibDelete = (() => {
  const TRASH = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M9.5 7V4.8h5V7M6.5 7l.9 12.2h9.2L17.500 7M10 11v5M14 11v5"/></svg>';
  const CHECK = '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  const WARN = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4 2.8 19.5h18.4zM12 10v4.5M12 17.3v.2"/></svg>';
  const size = (b) => (b >= 1e9 ? (b / 1e9).toFixed(b >= 1e10 ? 1 : 2) + " GB" : b >= 1e6 ? (b / 1e6).toFixed(0) + " MB" : b > 0 ? Math.max(1, Math.round(b / 1e3)) + " KB" : "0 MB");
  const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
  const norm = (s) => String(s || "").trim().replace(/\s+/g, " ").toLowerCase();

  /* ------------------------------------------------------------ selection model */
  const sel = new Map();      // title id -> true (whole title) | Set(videoPath)
  let SIZES = {};             // title id -> {bytes, files:{videoPath: bytes}|null, remote}
  let sizesAt = 0;
  async function loadSizes(force) {
    if (!force && Date.now() - sizesAt < 15000) return SIZES;
    try { const r = await fetch("/api/library/sizes", { cache: "no-store" }); if (r.ok) { SIZES = (await r.json()).sizes || {}; sizesAt = Date.now(); } } catch { /* totals just show counts */ }
    return SIZES;
  }
  const titleOf = (id) => LIB.find((t) => t.id === id);
  /* Only files on THIS device can be deleted here: titles that live on a linked device are never selectable. */
  const mine = (t) => !!t && !!t.available && !t.linked && !t.linkedSource && !String(t.id || "").startsWith("linked:");
  function totals() {
    let titles = 0, eps = 0, bytes = 0, known = true;
    sel.forEach((v, id) => {
      const s = SIZES[id];
      if (v === true) { titles++; if (s) bytes += s.bytes; else known = false; }
      else { eps += v.size; v.forEach((p) => { if (s && s.files && s.files[p] != null) bytes += s.files[p]; else known = false; }); }
    });
    return { titles, eps, bytes, known, any: titles + eps > 0 };
  }
  function items() {
    const out = [];
    sel.forEach((v, id) => out.push(v === true ? { id } : { id, episodes: [...v] }));
    return out;
  }
  function setTitle(id, on) { if (on) sel.set(id, true); else sel.delete(id); }
  function setEpisodes(t, paths, on) {
    let cur = sel.get(t.id);
    const all = t.episodes.map((e) => e.videoPath);
    let set = cur === true ? new Set(all) : cur || new Set();
    paths.forEach((p) => (on ? set.add(p) : set.delete(p)));
    if (!set.size) sel.delete(t.id);
    else if (set.size === all.length) sel.set(t.id, true);
    else sel.set(t.id, set);
  }
  const titleState = (id) => { const v = sel.get(id); return v === true ? "on" : v ? "part" : "off"; };
  const epOn = (t, p) => { const v = sel.get(t.id); return v === true || !!(v && v.has(p)); };

  /* ------------------------------------------------------------ the floating action bar */
  let bar = null, barCtx = null;
  function showBar(ctx) {
    barCtx = ctx;
    if (!bar) {
      bar = h(`<div class="ld-bar" role="toolbar" aria-label="Selection">
        <div class="ld-bar-sum"><b class="ld-bar-count">Nothing selected</b><span class="ld-bar-size"></span></div>
        <button type="button" class="small-btn ghost" data-b="all">Select all</button>
        <button type="button" class="small-btn ghost" data-b="none">Clear</button>
        <button type="button" class="small-btn" data-b="copy" disabled hidden>Copy or move…</button>
        <button type="button" class="small-btn ld-danger" data-b="del" disabled>${TRASH}<span>Delete…</span></button>
        <button type="button" class="small-btn" data-b="done">Done</button></div>`);
      bar.onclick = (e) => {
        const b = e.target.closest("[data-b]")?.dataset.b; if (!b || !barCtx) return;
        if (b === "all") barCtx.selectAll();
        if (b === "none") { sel.clear(); barCtx.paint(); }
        if (b === "done") barCtx.exit();
        if (b === "del") openSheet({ scope: "server", items: items(), onDone: barCtx.done });
        if (b === "copy") window.NimbusStorage?.openCopy({ items: items(), onDone: barCtx.done });   // storage.js
        paintBar();
      };
    }
    document.body.append(bar);
    requestAnimationFrame(() => bar.classList.add("show"));
    paintBar();
  }
  function hideBar() { if (bar) { bar.classList.remove("show"); bar.remove(); } barCtx = null; }
  function paintBar() {
    if (!bar) return;
    const t = totals();
    const bits = [];
    if (t.titles) bits.push(plural(t.titles, "title"));
    if (t.eps) bits.push(plural(t.eps, "episode"));
    bar.querySelector(".ld-bar-count").textContent = bits.length ? bits.join(" · ") + " selected" : "Nothing selected";
    bar.querySelector(".ld-bar-size").textContent = t.any && t.bytes ? (t.known ? "" : "about ") + size(t.bytes) : "";
    bar.querySelector('[data-b="del"]').disabled = !t.any;
    const cp = bar.querySelector('[data-b="copy"]'); cp.hidden = !(window.NimbusStorage && typeof CAN_ADMIN !== "undefined" && CAN_ADMIN && barCtx && barCtx.server !== false); cp.disabled = !t.any;
  }
  // leaving the page ends select mode
  window.addEventListener("hashchange", () => { if (barCtx) barCtx.exit(true); });

  /* ------------------------------------------------------------ Library page */
  function mountLibrary(body, refresh) {
    if (typeof CAN_DELETE !== "undefined" ? !CAN_DELETE : (typeof CAN_MANAGE !== "undefined" && !CAN_MANAGE)) return;   // bulk delete needs canDeleteFromServer
    const list = body.querySelector(".lib-list"); const rescan = body.querySelector("#rescan");
    if (!list || !rescan || body.querySelector(".ld-select")) return;
    const btn = h(`<button class="small-btn ld-select" type="button">Select</button>`);
    rescan.after(btn);
    const rows = () => [...list.querySelectorAll(".lib-item[data-id]")];
    let last = null, on = false;
    const paintRow = (el) => {
      const st = titleState(el.dataset.id);
      el.classList.toggle("ld-on", st === "on"); el.classList.toggle("ld-part", st === "part");
      const cb = el.querySelector(".ld-check"); if (cb) cb.setAttribute("aria-checked", st === "on" ? "true" : st === "part" ? "mixed" : "false");
      const t = titleOf(el.dataset.id); const pane = el.nextElementSibling;
      if (t && pane && pane.classList.contains("ld-eps")) {
        pane.querySelectorAll("[data-ep]").forEach((x) => x.classList.toggle("ld-on", epOn(t, x.dataset.ep)));
        pane.querySelectorAll("[data-season]").forEach((x) => {
          const eps = t.episodes.filter((e) => String(e.season) === x.dataset.season);
          const n = eps.filter((e) => epOn(t, e.videoPath)).length;
          x.classList.toggle("ld-on", n === eps.length); x.classList.toggle("ld-part", n > 0 && n < eps.length);
        });
      }
    };
    const paint = () => { rows().forEach(paintRow); paintBar(); };
    const epPane = (el, t) => {
      const next = el.nextElementSibling;
      if (next && next.classList.contains("ld-eps")) { next.remove(); el.classList.remove("ld-open"); return; }
      const s = SIZES[t.id] || {};
      const seasons = [...new Set(t.episodes.map((e) => e.season))].sort((a, b) => a - b);
      const pane = h(`<div class="ld-eps">${seasons.map((n) => {
        const eps = t.episodes.filter((e) => e.season === n);
        const bytes = eps.reduce((a, e) => a + ((s.files || {})[e.videoPath] || 0), 0);
        return `<div class="ld-season"><button type="button" class="ld-srow" data-season="${n}"><span class="ld-check" aria-hidden="true">${CHECK}</span>
            <b>${n === 0 ? "Specials" : "Season " + n}</b><span class="ld-dim">${plural(eps.length, "episode")}${bytes ? " · " + size(bytes) : ""}</span></button>
          <div class="ld-eprow">${eps.map((e) => `<button type="button" class="ld-ep" data-ep="${esc(e.videoPath)}" title="${esc(e.title || "")}">
            <span class="ld-check" aria-hidden="true">${CHECK}</span><span>E${String(e.episode).padStart(2, "0")}</span>${(s.files || {})[e.videoPath] ? `<span class="ld-dim">${size(s.files[e.videoPath])}</span>` : ""}</button>`).join("")}</div></div>`;
      }).join("")}</div>`);
      pane.onclick = (ev) => {
        const sb = ev.target.closest("[data-season]"); const eb = ev.target.closest("[data-ep]");
        if (sb) { const eps = t.episodes.filter((e) => String(e.season) === sb.dataset.season).map((e) => e.videoPath); setEpisodes(t, eps, !eps.every((p) => epOn(t, p))); }
        else if (eb) setEpisodes(t, [eb.dataset.ep], !epOn(t, eb.dataset.ep));
        else return;
        paint();
      };
      el.after(pane); el.classList.add("ld-open"); paintRow(el);
    };
    const decorate = () => rows().forEach((el) => {
      const t = titleOf(el.dataset.id);
      if (!t || el.querySelector(".ld-check")) return;
      el.classList.toggle("ld-na", !mine(t));
      if (!mine(t)) { if (t.linked || t.linkedSource) el.title = "On a linked device — it can only be deleted there"; return; }
      el.prepend(h(`<span class="ld-check" role="checkbox" tabindex="0" aria-checked="false" aria-label="Select ${esc(t.title)}">${CHECK}</span>`));
      const s = SIZES[t.id];
      const sub = el.querySelector(".li-sub");
      if (sub && s && s.bytes) sub.insertAdjacentHTML("beforeend", ` <span class="ld-size"> · ${size(s.bytes)}</span>`);
      if (t.type === "show" && t.episodes.length > 1) {
        const b = h(`<button type="button" class="small-btn ghost ld-pick">Seasons &amp; episodes</button>`);
        b.onclick = (e) => { e.stopPropagation(); epPane(el, t); };
        el.querySelector(".li-btns")?.prepend(b);
      }
    });
    const undecorate = () => {
      list.querySelectorAll(".ld-check, .ld-pick, .ld-size, .ld-eps").forEach((x) => x.remove());
      rows().forEach((el) => el.classList.remove("ld-on", "ld-part", "ld-na", "ld-open"));
    };
    const onClick = (e) => {
      if (!on) return;
      const el = e.target.closest(".lib-item[data-id]"); if (!el || !list.contains(el)) return;
      if (e.target.closest(".ld-pick")) return;
      e.preventDefault(); e.stopPropagation();
      const t = titleOf(el.dataset.id); if (!mine(t)) return;
      const want = titleState(t.id) !== "on";
      const all = rows().filter((r) => !r.classList.contains("ld-na"));
      if (e.shiftKey && last && all.includes(last)) {
        const a = all.indexOf(last), b = all.indexOf(el);
        all.slice(Math.min(a, b), Math.max(a, b) + 1).forEach((r) => setTitle(r.dataset.id, want));
      } else setTitle(t.id, want);
      last = el; paint();
    };
    const onKey = (e) => { if (on && (e.key === " " || e.key === "Enter") && e.target.classList?.contains("ld-check")) { e.preventDefault(); e.target.click(); } };
    const exit = (silent) => {
      on = false; sel.clear(); body.classList.remove("ld-selecting"); btn.textContent = "Select"; btn.classList.remove("accent");
      list.removeEventListener("click", onClick, true); list.removeEventListener("keydown", onKey);
      undecorate(); hideBar(); if (!silent) btn.focus();
    };
    const enter = async () => {
      on = true; sel.clear(); last = null; body.classList.add("ld-selecting"); btn.textContent = "Selecting…"; btn.classList.add("accent");
      list.addEventListener("click", onClick, true); list.addEventListener("keydown", onKey);
      showBar({ paint, exit, selectAll: () => { rows().forEach((r) => { const t = titleOf(r.dataset.id); if (mine(t)) sel.set(t.id, true); }); paint(); },
        done: async () => { exit(true); sizesAt = 0; await refresh(); } });
      await loadSizes(); if (on) { decorate(); paint(); }
    };
    btn.onclick = () => (on ? exit() : enter());
  }

  /* ------------------------------------------------------------ Downloads page (title cards) */
  function mountDownloads(wrap, body, refill) {
    if (typeof CAN_DELETE !== "undefined" ? !CAN_DELETE : (typeof CAN_MANAGE !== "undefined" && !CAN_MANAGE)) return;   // bulk delete needs canDeleteFromServer
    const head = wrap.querySelector(".page-title"); if (!head || wrap.querySelector(".ld-select")) return;
    const btn = h(`<button class="small-btn ld-select ld-select-page" type="button">Select</button>`);
    head.append(btn);
    let on = false, last = null;
    const tiles = () => [...body.querySelectorAll(".tile")].filter((x) => x.querySelector(".card[data-tid]"));
    const idOf = (tile) => tile.querySelector(".card[data-tid]")?.dataset.tid;
    const paint = () => {
      tiles().forEach((tile) => {
        const t = titleOf(idOf(tile));
        if (!tile.querySelector(".ld-tick")) tile.append(h(`<span class="ld-tick" aria-hidden="true">${CHECK}</span>`));
        tile.classList.toggle("ld-na", !mine(t));
        tile.classList.toggle("ld-on", !!t && titleState(t.id) !== "off");
      });
      paintBar();
    };
    const mo = new MutationObserver(() => { if (on) { mo.disconnect(); paint(); mo.observe(body, { childList: true, subtree: true }); } });
    const onClick = (e) => {
      if (!on) return;
      const tile = e.target.closest(".tile"); if (!tile || !body.contains(tile)) return;
      e.preventDefault(); e.stopPropagation();
      const t = titleOf(idOf(tile)); if (!mine(t)) return;
      const want = titleState(t.id) === "off";
      const all = tiles().filter((x) => !x.classList.contains("ld-na"));
      if (e.shiftKey && last && all.includes(last)) {
        const a = all.indexOf(last), b = all.indexOf(tile);
        all.slice(Math.min(a, b), Math.max(a, b) + 1).forEach((x) => setTitle(idOf(x), want));
      } else setTitle(t.id, want);
      last = tile; paint();
    };
    const exit = (silent) => {
      on = false; sel.clear(); mo.disconnect(); body.classList.remove("ld-selecting", "ld-grid"); btn.textContent = "Select"; btn.classList.remove("accent");
      body.removeEventListener("click", onClick, true);
      body.querySelectorAll(".ld-tick").forEach((x) => x.remove());
      body.querySelectorAll(".tile").forEach((x) => x.classList.remove("ld-on", "ld-na"));
      hideBar(); if (!silent) btn.focus();
    };
    const enter = async () => {
      if (typeof hidePreview === "function") hidePreview(true);
      on = true; sel.clear(); last = null; body.classList.add("ld-selecting", "ld-grid"); btn.textContent = "Selecting…"; btn.classList.add("accent");
      body.addEventListener("click", onClick, true);
      showBar({ paint, exit, selectAll: () => { tiles().forEach((x) => { const t = titleOf(idOf(x)); if (mine(t)) sel.set(t.id, true); }); paint(); },
        done: async () => { exit(true); sizesAt = 0; await loadLibrary(); refill(); } });
      paint(); mo.observe(body, { childList: true, subtree: true });
      await loadSizes(); if (on) paintBar();
    };
    btn.onclick = () => (on ? exit() : enter());
  }

  /* ------------------------------------------------------------ the confirmation sheet */
  const COPY = {
    server: { h: "Delete from the server?", note: "Removes it from the server for everyone. Watch history, ratings and lists are kept.", done: "Deleted from the server" },
    device: { h: "Remove downloads from this device?", note: "Removes the download from this device only. It stays on the server and you can download it again.", done: "Removed from this device" },
  };
  const serverPlan = (its) => api("/api/library/delete", { scope: "server", items: its, dryRun: true });
  async function serverRun(its, plan, confirm) {
    const r = await fetch("/api/library/delete", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scope: "server", items: its, dryRun: false, confirm, token: plan.token }) });
    const j = await r.json().catch(() => ({}));
    if (r.status === 409 && j.plan) return j;
    if (!r.ok) throw new Error(r.status === 403 ? "Only the computer running Nimbus can delete from the server." : j.error === "Unknown title" ? "One of those titles isn't in the library any more. Close this and try again." : j.error || "Couldn't delete.");
    return j;
  }
  function openSheet({ scope = "server", items: its, getPlan = serverPlan, run = serverRun, onDone } = {}) {
    document.querySelector(".ld-wrap")?.remove();
    const copy = COPY[scope] || COPY.server;
    const opener = document.activeElement;
    const wrap = h(`<div class="review-wrap ld-wrap"><section class="review ld-sheet" role="dialog" aria-modal="true" aria-labelledby="ld-title">
      <button class="md-close" type="button" data-x aria-label="Close">${I.x}</button>
      <div class="ld-head"><h2 id="ld-title">${copy.h}</h2><p class="rv-sub">${copy.note}</p><div class="ld-sum"></div></div>
      <div class="ld-body"><div class="ld-loading"><span class="dot-spin"></span> Checking exactly what would be removed…</div></div>
      <div class="ld-foot" hidden>
        <label class="ld-type"><span></span><input type="text" autocomplete="off" autocapitalize="off" spellcheck="false" aria-describedby="ld-title"></label>
        <div class="ld-actions"><button type="button" class="small-btn" data-x>Cancel</button>
          <button type="button" class="small-btn ld-danger ld-go" disabled>${TRASH}<span>Delete</span></button></div>
      </div></section></div>`);
    let plan = null, busy = false;
    const close = () => { if (busy) return; wrap.classList.remove("show"); document.removeEventListener("keydown", onKey, true); setTimeout(() => wrap.remove(), 220); opener?.focus?.(); };
    const onKey = (e) => {
      if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(); }
      if (e.key === "Tab") {
        const f = [...wrap.querySelectorAll("button:not([disabled]), input, summary")].filter((x) => x.offsetParent !== null);
        if (!f.length) return;
        const first = f[0], lastEl = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); lastEl.focus(); }
        else if (!e.shiftKey && document.activeElement === lastEl) { e.preventDefault(); first.focus(); }
        else if (!wrap.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener("keydown", onKey, true);
    wrap.addEventListener("click", (e) => { if (e.target === wrap || e.target.closest("[data-x]")) close(); });
    const body = wrap.querySelector(".ld-body"), foot = wrap.querySelector(".ld-foot"), sum = wrap.querySelector(".ld-sum");
    const input = foot.querySelector("input"), go = foot.querySelector(".ld-go");
    const where = (l) => l.mode === "delete"
      ? `<span class="ld-loc ld-loc-perm" title="${esc(l.folder || "")}">${WARN}<b>${esc(l.name)}</b> · deleted for good</span>`
      : `<span class="ld-loc" title="${esc(l.folder || "")}"><b>${esc(l.name)}</b> · ${scope === "device" ? "removed from this device" : "moves to the Trash"}</span>`;
    const render = (notice) => {
      const t = plan.totals;
      const bits = [];
      if (t.titles) bits.push(plural(t.titles, "title"));
      if (t.episodes) bits.push(plural(t.episodes, "episode"));
      sum.innerHTML = `<span class="ld-chip">${bits.join(" · ") || "Nothing"}</span><span class="ld-chip">${plural(t.files, "file")}</span><span class="ld-chip ld-chip-size">${size(t.bytes)}</span>`;
      const perm = t.permanent && t.permanent.files;
      body.innerHTML = (notice ? `<p class="ld-notice">${esc(notice)}</p>` : "")
        + (perm ? `<p class="ld-warn">${WARN}<span><b>${plural(t.permanent.files, "file")} (${size(t.permanent.bytes)}) will be deleted permanently.</b> They live on a remote folder such as Google Drive, which has no Trash here. This can't be undone.</span></p>` : "")
        + (t.trash && t.trash.files && scope === "server" ? `<p class="ld-info">${plural(t.trash.files, "file")} (${size(t.trash.bytes)}) on this computer's disks go to the Trash, so you can still put them back until you empty it.</p>` : "")
        + `<div class="ld-list">${plan.items.map((i) => `<details class="ld-item"><summary>
            <span class="ld-item-t"><b>${esc(i.title)}</b>${i.year ? ` <span class="ld-dim">(${esc(i.year)})</span>` : ""}
              <span class="ld-what">${i.what === "title" ? (i.type === "show" ? `Whole show${i.episodes ? " · " + plural(i.episodes, "episode") : ""}` : "Film") : esc(i.label || plural(i.episodes || 0, "episode"))}</span></span>
            <span class="ld-item-n">${plural(i.files, "file")}</span><span class="ld-item-s">${size(i.bytes)}</span>
            <span class="ld-item-w">${i.locations.map(where).join("")}</span></summary>
            <ul class="ld-paths">${i.locations.flatMap((l) => l.paths).map((p) => `<li>${esc(p)}</li>`).join("")}</ul></details>`).join("")}</div>`;
      foot.hidden = false;
      foot.querySelector(".ld-type span").innerHTML = `Type <b>${esc(plan.phrase)}</b> to confirm`;
      input.placeholder = plan.phrase; input.value = ""; go.disabled = true;
      go.querySelector("span").textContent = perm ? "Delete permanently" : scope === "device" ? "Remove" : "Delete";
      setTimeout(() => input.focus(), 30);
    };
    input.addEventListener("input", () => { go.disabled = busy || !plan || norm(input.value) !== norm(plan.phrase); });
    input.addEventListener("paste", (e) => e.preventDefault());           // typing it is the point
    input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !go.disabled) go.click(); });
    go.onclick = async () => {
      if (go.disabled || busy) return;
      busy = true; go.disabled = true; input.disabled = true; go.querySelector("span").textContent = "Deleting…";
      let r;
      try { r = await run(its, plan, input.value); }
      catch (err) { busy = false; input.disabled = false; render(err.message); return; }
      busy = false; input.disabled = false;
      if (r.changed && r.plan) { plan = r.plan; render("The library changed while this was open. Check the list again."); return; }
      const n = (r.deleted || []).length;
      if (r.failed && r.failed.length) {
        foot.hidden = true; sum.innerHTML = "";
        wrap.querySelector("#ld-title").textContent = n ? "Some things couldn't be deleted" : "Nothing was deleted";
        body.innerHTML = `<p class="ld-warn">${WARN}<span><b>${plural(r.failed.length, "item")} couldn't be removed</b>${n ? ` · ${plural(n, "selection")} removed, ${size(r.freed || 0)} freed` : ""}. Nothing else was touched.</span></p>
          <ul class="ld-paths ld-failed">${r.failed.map((f) => `<li><b>${esc(f.title || "")}</b> ${esc(f.path || "")}<br><span class="ld-dim">${esc(f.error || "")}</span></li>`).join("")}</ul>
          <div class="ld-actions"><button type="button" class="small-btn accent" data-x>Close</button></div>`;
        if (n && onDone) onDone(r);
        return;
      }
      close();
      toast(`${copy.done} · ${size(r.freed || 0)} freed${r.trashed ? " · in the Trash" : ""}`);
      if (onDone) onDone(r);
    };
    document.body.append(wrap);
    requestAnimationFrame(() => wrap.classList.add("show"));
    Promise.resolve().then(() => getPlan(its)).then((p) => { plan = p; render(); })
      .catch((err) => { body.innerHTML = `<p class="ld-warn">${WARN}<span>${esc(/unknown title/i.test(err.message) ? "One of those titles isn't in the library any more. Close this and try again." : err.message)}</span></p><div class="ld-actions"><button type="button" class="small-btn" data-x>Close</button></div>`; });
    return wrap;
  }

  return { mountLibrary, mountDownloads, openSheet };
})();
