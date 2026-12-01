/* Nimbus — named lists ("My List", "MCU", "Watch soon"…), the "+" picker, and drag-to-reorder rows.
   Lists live on the My List page; a list shows as a row on Home only when its showOnHome flag is on.
   Loaded before app.js; uses app.js globals (STATE, PROFILE, rowEl, getAny, resolveIds, catId, h, esc, I, toast,
   hidePreview, PV, route) only at call time. Server API: GET/POST /api/lists (see API_NOTES.md). */
(() => {
  const DEFAULT = "mylist";
  const lists = () => (Array.isArray(STATE.lists) ? STATE.lists : []);
  const byId = (id) => lists().find((l) => l.id === id);
  const keysOf = (t) => [t.id, typeof catId === "function" ? catId(t) : null].filter(Boolean);
  const has = (l, t) => { const ks = keysOf(t); return l.items.some((x) => ks.includes(x.key)); };
  const anyHas = (t) => lists().some((l) => has(l, t));

  async function api(body) {
    if (!PROFILE) throw new Error("No profile");
    const r = await fetch("/api/lists?p=" + encodeURIComponent(PROFILE.id), {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || j.error) throw new Error(j.error || "Couldn't save that");
    if (Array.isArray(j.lists)) { STATE.lists = j.lists; STATE.mylist = j.mylist || STATE.mylist; }
    return j;
  }
  const fail = (e) => toast(e?.message || "Couldn't save that");

  // app.js changed STATE.mylist the classic way (e.g. the Remind me bell): mirror it in the default list
  function syncDefault() {
    const d = byId(DEFAULT);
    if (!d) return;
    const old = new Map(d.items.map((x) => [x.key, x]));
    const now = Math.floor(Date.now() / 1000);
    d.items = STATE.mylist.map((k) => old.get(k) || { key: k, added: now });
  }

  // ---------------------------------------------------------------- the "+" picker
  let pop = null;
  function closePicker() {
    if (!pop) return;
    pop.remove(); pop = null;
    document.removeEventListener("pointerdown", outside, true);
    document.removeEventListener("keydown", onKey, true);
  }
  const outside = (e) => { if (pop && !pop.contains(e.target) && !pop._anchor?.contains(e.target)) closePicker(); };
  const onKey = (e) => { if (e.key === "Escape" && pop) { e.stopPropagation(); e.preventDefault(); closePicker(); } };

  function picker(t, anchor, onChange) {
    if (pop && pop._anchor === anchor) return closePicker();
    closePicker();
    pop = h(`<div class="ls-pop" role="dialog" aria-label="Save to a list"><div class="ls-pop-h">Save to…</div><div class="ls-pop-list"></div>
      <button class="ls-pop-new" type="button">${I.plus}<span>New list…</span></button></div>`);
    pop._anchor = anchor;
    const box = pop.querySelector(".ls-pop-list");
    const paint = () => {
      box.innerHTML = "";
      lists().forEach((l) => {
        const on = has(l, t);
        const row = h(`<label class="ls-pop-item"><input type="checkbox" ${on ? "checked" : ""}><span class="ls-check" aria-hidden="true">${I.check}</span>
          <span class="ls-pop-name">${esc(l.title)}${l.subtitle ? `<small>${esc(l.subtitle)}</small>` : ""}</span></label>`);
        row.querySelector("input").onchange = async (e) => {
          const want = e.target.checked;
          try {
            if (want) await api({ action: "add", id: l.id, key: t.id });
            else for (const k of keysOf(t)) if (l.items.some((x) => x.key === k)) await api({ action: "remove", id: l.id, key: k });
            toast(want ? `Added to ${l.title} ✨` : `Removed from ${l.title}`);
            onChange?.(anyHas(t));
          } catch (err) { e.target.checked = !want; fail(err); }
        };
        box.append(row);
      });
    };
    paint();
    pop.querySelector(".ls-pop-new").onclick = () => {
      const f = h(`<form class="ls-pop-form"><input name="title" maxlength="40" placeholder="List name, e.g. MCU" required>
        <input name="subtitle" maxlength="80" placeholder="Subtitle (optional)"><div class="ls-pop-actions">
        <button type="button" class="ls-btn ghost">Cancel</button><button type="submit" class="ls-btn">Create</button></div></form>`);
      pop.querySelector(".ls-pop-new").replaceWith(f);
      f.title.focus();
      f.querySelector(".ghost").onclick = () => { f.replaceWith(pop.querySelector(".ls-pop-new") || h(`<span></span>`)); closePicker(); };
      f.onsubmit = async (e) => {
        e.preventDefault();
        try {
          await api({ action: "create", title: f.title.value, subtitle: f.subtitle.value, key: t.id });
          toast(`Created “${f.title.value.trim()}” ✨`);
          onChange?.(true);
          closePicker();
        } catch (err) { fail(err); }
      };
    };
    document.body.append(pop);
    const r = anchor.getBoundingClientRect(), pw = pop.offsetWidth, ph = pop.offsetHeight;
    let x = r.left + r.width / 2 - pw / 2, y = r.bottom + 8;
    if (y + ph > innerHeight - 8) y = Math.max(8, r.top - ph - 8);
    x = Math.max(8, Math.min(innerWidth - pw - 8, x));
    pop.style.left = x + "px"; pop.style.top = y + "px";
    requestAnimationFrame(() => pop?.classList.add("in"));
    setTimeout(() => {
      document.addEventListener("pointerdown", outside, true);
      document.addEventListener("keydown", onKey, true);
    });
  }
  addEventListener("scroll", () => closePicker(), { passive: true });
  addEventListener("hashchange", () => closePicker());

  // ---------------------------------------------------------------- rows
  const titlesOf = (l, kind) => {
    const seen = new Set();
    return l.items.map((x) => { const t = getAny(x.key); return t ? { t, key: x.key } : null; })
      .filter((x) => x && !seen.has(x.t.id) && seen.add(x.t.id) && (!kind || x.t.type === kind));
  };
  function listRow(l, kind, { reorder = false, empty = "" } = {}) {
    const items = titlesOf(l, kind);
    let row = items.length ? rowEl(l.title, items.map((x) => x.t), { key: "list-" + l.id, mark: true }) : null;
    if (!row) {
      if (!empty) return null;
      row = h(`<section class="row ls-empty-row" data-row="list-${esc(l.id)}"><div class="row-head"><h2 class="row-title">${esc(l.title)}</h2></div>
        <div class="ls-empty">${empty}</div></section>`);
    }
    row.dataset.list = l.id;
    if (l.subtitle) row.querySelector(".row-title").insertAdjacentHTML("beforeend", `<span class="ls-sub">${esc(l.subtitle)}</span>`);
    const track = row.querySelector(".track");
    if (track) {
      [...track.children].forEach((tile, i) => { tile.dataset.key = items[i].key; });
      if (reorder) enableReorder(row, track, l);
    }
    return row;
  }

  // Home: only lists the user switched on ("Show on Home"), in their list order, right after Continue Watching
  function homeRows(kind) {
    return lists().filter((l) => l.showOnHome).map((l) => {
      const row = listRow(l, kind);
      if (!row) return null;
      row.classList.add("ls-home-row");
      row.querySelector(".row-title").insertAdjacentHTML("beforeend", `<a class="row-more" href="#/mylist">View more <span>›</span></a>`);
      if (kind) row.dataset.kind = kind;
      return row;
    }).filter(Boolean);
  }
  // redraw the Home list rows in place (after a list changes)
  function refreshHome() {
    const anchor = document.querySelector(".rows .row-anchor-list");
    if (!anchor) return;
    const kind = anchor.dataset.kind || null;
    document.querySelectorAll(".rows .ls-home-row").forEach((r) => r.remove());
    let after = anchor;
    homeRows(kind).forEach((r) => { after.after(r); after = r; });
  }

  function refreshPage() {
    const page = document.querySelector(".ls-page");
    if (page?._fill) page._fill();
  }

  // ---------------------------------------------------------------- drag to reorder (My List page)
  function enableReorder(row, track, l) {
    row.classList.add("ls-reorder");
    let d = null;
    const tiles = () => [...track.children];
    const local = (x) => x - track.getBoundingClientRect().left;   // pointer x inside the (scrolled) track
    const down = (e) => {
      if (e.button !== 0 || e.target.closest("button")) return;
      const tile = e.target.closest(".tile");
      if (!tile) return;
      e.stopImmediatePropagation();          // the row's own drag-to-scroll must not start: we reorder instead
      d = { tile, id: e.pointerId, x0: e.clientX, y0: e.clientY, lx0: local(e.clientX), moved: false };
    };
    const startDrag = () => {
      const ts = tiles();
      d.from = ts.indexOf(d.tile);
      d.slots = ts.map((t) => t.offsetLeft);
      d.step = ts.length > 1 ? ts[1].offsetLeft - ts[0].offsetLeft : d.tile.offsetWidth;
      d.to = d.from;
      d.moved = true;
      try { track.setPointerCapture(d.id); } catch {}
      clearTimeout(PV.timer); PV.timer = null; PV.scrollUntil = Infinity; hidePreview(true);
      row.classList.add("ls-dragging");
      d.tile.classList.add("ls-lifted");
    };
    const layout = () => {
      const ts = tiles();
      ts.forEach((t, i) => {
        if (t === d.tile) return;
        let shift = 0;
        if (d.from < d.to && i > d.from && i <= d.to) shift = -d.step;
        if (d.from > d.to && i >= d.to && i < d.from) shift = d.step;
        t.style.transform = shift ? `translateX(${shift}px)` : "";
      });
    };
    const follow = (clientX) => {
      const dx = local(clientX) - d.lx0;
      d.tile.style.transform = `translateX(${dx}px) scale(1.06)`;
      const centre = d.slots[d.from] + dx + d.tile.offsetWidth / 2;
      const to = Math.max(0, Math.min(tiles().length - 1, Math.floor((centre - d.slots[0]) / d.step)));
      if (to !== d.to) { d.to = to; layout(); }
    };
    const autoScroll = () => {
      if (!d?.moved) return;
      const r = row.querySelector(".slider").getBoundingClientRect(), edge = 80;
      const v = d.cx < r.left + edge ? -Math.ceil((r.left + edge - d.cx) / 6) : d.cx > r.right - edge ? Math.ceil((d.cx - (r.right - edge)) / 6) : 0;
      if (v && track._wheel) { track._wheel({ deltaX: v, deltaY: 0, shiftKey: false, preventDefault() {} }); follow(d.cx); }
      d.raf = requestAnimationFrame(autoScroll);
    };
    const move = (e) => {
      if (!d || e.pointerId !== d.id) return;
      d.cx = e.clientX;
      if (!d.moved) {
        if (Math.hypot(e.clientX - d.x0, e.clientY - d.y0) < 6) return;
        startDrag();
        d.raf = requestAnimationFrame(autoScroll);
      }
      e.preventDefault();
      follow(e.clientX);
    };
    const finish = (cancel) => {
      const st = d; d = null;
      cancelAnimationFrame(st.raf);
      PV.scrollUntil = performance.now() + 300;
      row.classList.remove("ls-dragging");
      const to = cancel ? st.from : st.to;
      st.tile.style.transform = `translateX(${st.slots[to] - st.slots[st.from]}px)`;   // glide into its slot
      setTimeout(() => {
        const ts = tiles();
        ts.forEach((t) => { t.style.transition = "none"; t.style.transform = ""; });
        st.tile.classList.remove("ls-lifted");
        if (!cancel && to !== st.from) {
          const ref = ts.filter((t) => t !== st.tile)[to];
          ref ? track.insertBefore(st.tile, ref) : track.append(st.tile);
          commitMove(l, st.tile.dataset.key, to);
        }
        requestAnimationFrame(() => ts.forEach((t) => { t.style.transition = ""; }));
      }, 180);
      const eat = (ev) => { ev.stopPropagation(); ev.preventDefault(); };
      track.addEventListener("click", eat, { capture: true, once: true });
      setTimeout(() => track.removeEventListener("click", eat, { capture: true }), 400);
    };
    const up = (e) => {
      if (!d || (e.pointerId !== undefined && e.pointerId !== d.id)) return;
      if (d.moved) finish(e.type === "pointercancel"); else d = null;
    };
    track.addEventListener("pointerdown", down, { capture: true });
    track.addEventListener("pointermove", move, { capture: true });
    track.addEventListener("pointerup", up, { capture: true });
    track.addEventListener("pointercancel", up, { capture: true });
    const onEsc = (e) => {
      if (!row.isConnected) return document.removeEventListener("keydown", onEsc, true);   // row gone: drop the listener (and the row)
      if (e.key === "Escape" && d?.moved) { e.stopPropagation(); e.preventDefault(); finish(true); }
    };
    document.addEventListener("keydown", onEsc, true);
    // keyboard: focus a card, Alt+← / Alt+→ moves it
    track.addEventListener("keydown", (e) => {
      if (!e.altKey || (e.key !== "ArrowLeft" && e.key !== "ArrowRight")) return;
      const tile = e.target.closest(".tile");
      if (!tile) return;
      e.preventDefault(); e.stopPropagation();
      const ts = tiles(), from = ts.indexOf(tile), to = from + (e.key === "ArrowLeft" ? -1 : 1);
      if (to < 0 || to >= ts.length) return;
      e.key === "ArrowLeft" ? track.insertBefore(tile, ts[to]) : ts[to].after(tile);
      tile.querySelector(".card")?.focus();
      commitMove(l, tile.dataset.key, to);
    });
  }
  async function commitMove(l, key, to) {
    const it = l.items.find((x) => x.key === key);       // optimistic: local order first, then the server
    if (it) { l.items.splice(l.items.indexOf(it), 1); l.items.splice(Math.min(to, l.items.length), 0, it); }
    try { await api({ action: "move", id: l.id, key, to }); } catch (e) { fail(e); route?.(); }
  }

  // ---------------------------------------------------------------- My List page
  function renderPage(app) {
    const wrap = h(`<div class="rows page-top fade-in ls-page"><div class="ls-page-head"><div><h1 class="page-title">My Lists</h1>
      <p class="page-sub">Save anything into your own lists. Drag cards to rearrange them.</p></div>
      <button class="ls-btn ls-create" type="button">${I.plus}<span>Create list</span></button></div><div class="page-body"></div></div>`);
    const body = wrap.querySelector(".page-body");
    const fill = () => {
      body.innerHTML = "";
      lists().forEach((l, i) => {
        const row = listRow(l, null, { reorder: true, empty: i === 0 ? "Nothing here yet — tap ＋ on anything you want to keep." : "Empty for now — tap ＋ on a title and tick this list." });
        const head = row.querySelector(".row-head");
        head.querySelector(".row-title").insertAdjacentHTML("beforeend", `<span class="ls-count">${l.items.length}</span>` +
          (l.showOnHome ? `<span class="ls-home-badge" title="Shown on Home"><svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"><path d="M3 11.5 12 4l9 7.5M5.5 9.8V20h13V9.8" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>On Home</span>` : ""));
        const menuBtn = h(`<button class="ls-menu-btn" type="button" aria-label="List options">⋯</button>`);
        head.append(menuBtn);
        menuBtn.onclick = (e) => { e.stopPropagation(); listMenu(l, menuBtn, i, fill); };
        body.append(row);
      });
      const liked = Object.keys(STATE.likes || {}).filter((k) => STATE.likes[k]).map(getAny).filter(Boolean);
      const lr = liked.length ? rowEl("Rated 8+", liked, { key: "liked", mark: true }) : null;
      if (lr) body.append(lr);
    };
    wrap._fill = fill;
    wrap.querySelector(".ls-create").onclick = () => editDialog(null, fill);
    app.append(wrap);
    fill();
    const ids = [...lists().flatMap((l) => l.items.map((x) => x.key)), ...Object.keys(STATE.likes || {})];
    if (typeof resolveIds === "function") resolveIds(ids).then((n) => { if (n && document.body.contains(wrap)) fill(); });
    // pull the server copy too, in case another device changed the lists
    if (PROFILE) fetch("/api/lists?p=" + encodeURIComponent(PROFILE.id), { cache: "no-store" }).then((r) => r.json())
      .then((j) => { if (Array.isArray(j.lists) && JSON.stringify(j.lists) !== JSON.stringify(STATE.lists)) { STATE.lists = j.lists; if (document.body.contains(wrap)) fill(); } }).catch(() => {});
  }

  function listMenu(l, anchor, index, refill) {
    document.querySelector(".ls-menu")?.remove();
    const last = index === lists().length - 1;
    const m = h(`<div class="ls-menu" role="menu">
      <button data-m="edit">Rename / edit subtitle</button>
      <button data-m="home">${l.showOnHome ? "Hide from Home" : "Show on Home"}</button>
      ${index > 1 ? `<button data-m="up">Move list up</button>` : ""}
      ${index > 0 && !last ? `<button data-m="down">Move list down</button>` : ""}
      ${l.id !== DEFAULT ? `<button data-m="delete" class="danger">Delete list</button>` : ""}</div>`);
    document.body.append(m);
    const r = anchor.getBoundingClientRect();
    m.style.top = (r.bottom + 6) + "px";
    m.style.left = Math.max(8, Math.min(innerWidth - m.offsetWidth - 8, r.right - m.offsetWidth)) + "px";
    const close = () => { m.remove(); document.removeEventListener("pointerdown", away, true); };
    const away = (e) => { if (!m.contains(e.target)) close(); };
    setTimeout(() => document.addEventListener("pointerdown", away, true));
    m.onclick = async (e) => {
      const a = e.target.closest("[data-m]")?.dataset.m;
      if (!a) return;
      close();
      try {
        if (a === "edit") return editDialog(l, refill);
        if (a === "home") {
          const on = !l.showOnHome;
          await api({ action: "home", id: l.id, on });
          toast(on ? `“${l.title}” now shows on Home` : `“${l.title}” hidden from Home`);
        }
        if (a === "up" || a === "down") {
          const ids = lists().slice(1).map((x) => x.id), i = ids.indexOf(l.id), j = a === "up" ? i - 1 : i + 1;
          if (i < 0 || j < 0 || j >= ids.length) return;
          [ids[i], ids[j]] = [ids[j], ids[i]];
          await api({ action: "reorderLists", ids });
        }
        if (a === "delete") {
          if (!confirm(`Delete “${l.title}”? The titles stay in your library — only this list goes.`)) return;
          await api({ action: "delete", id: l.id });
          toast("List deleted");
        }
        refill();
      } catch (err) { fail(err); }
    };
  }

  function editDialog(l, refill) {
    const dlg = h(`<div class="ls-dialog-wrap"><form class="ls-dialog"><h3>${l ? "Edit list" : "New list"}</h3>
      <label>Name<input name="title" maxlength="40" required value="${esc(l?.title || "")}" placeholder="e.g. MCU, Watch soon"></label>
      <label>Subtitle <span>(optional)</span><input name="subtitle" maxlength="80" value="${esc(l?.subtitle || "")}" placeholder="e.g. In release order"></label>
      <div class="ls-pop-actions"><button type="button" class="ls-btn ghost">Cancel</button><button type="submit" class="ls-btn">${l ? "Save" : "Create"}</button></div></form></div>`);
    const f = dlg.querySelector("form");
    const close = () => dlg.remove();
    dlg.addEventListener("pointerdown", (e) => { if (e.target === dlg) close(); });
    dlg.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } });
    f.querySelector(".ghost").onclick = close;
    f.onsubmit = async (e) => {
      e.preventDefault();
      try {
        if (l) await api({ action: "update", id: l.id, title: f.title.value, subtitle: f.subtitle.value });
        else await api({ action: "create", title: f.title.value, subtitle: f.subtitle.value });
        close(); refill();
      } catch (err) { fail(err); }
    };
    document.body.append(dlg);
    f.title.focus();
  }

  window.NimbusLists = { picker, closePicker, refreshPage, refreshHome, homeRows, renderPage, syncDefault, lists };
})();
