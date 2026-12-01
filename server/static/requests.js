/* Title requests (#/requests): ask for a film or show the server doesn't have yet.
   - "Request" button in the title window (where Play would be) and on hover cards, for people who can't add files.
   - Requests page: your own requests with their status; people who can add to the server see everyone's, grouped
     by status, with Approve / Decline / Find with Prowlarr.
   - When a requested title arrives in the library you get a toast and a "because you asked" banner.
   Uses app.js globals (PROFILE, CAN_MANAGE, h, esc, $, $$, I, getAny, resolveIds, catalogDetails, openModal,
   isUnreleased, playTitle) and NimbusProwlarr (prowlarr.js). Server: /api/requests (titlerequests.py). */
(function () {
  const ST = { list: [], canApprove: false, pending: 0, limit: 10, open: 0, loaded: false, profile: undefined };
  const LABEL = { pending: "Requested", approved: "Approved", declined: "Declined", available: "Available", sending: "Waiting to send", cancelled: "Cancelled" };
  const label = (st) => LABEL[st] || "Requested";   // never show a raw or unknown status
  const OPEN = (st) => st === "pending" || st === "approved" || st === "sending";
  const ICON = {
    ask: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5.5h16v10.5h-7l-4.5 4v-4H4z"/><path d="M12 8.2v5M9.5 10.7h5"/></svg>',
    clock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></svg>',
    spark: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 2.5l1.9 5.6 5.6 1.9-5.6 1.9L12 17.5l-1.9-5.6L4.5 10l5.6-1.9z"/><path d="M18.5 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/></svg>',
  };
  const pq = () => (typeof PROFILE !== "undefined" && PROFILE ? "?p=" + encodeURIComponent(PROFILE.id) : "");
  const keyOf = (t) => (t && t.tmdbId ? `tmdb:${t.type === "show" ? "show" : "movie"}:${t.tmdbId}` : null);
  const mineFor = (t) => { const k = keyOf(t); return k ? ST.list.find((r) => r.key === k && r.mine && r.status !== "available") : null; };
  const when = (ms) => {
    if (!ms) return "";
    const d = (Date.now() - ms) / 86400000;
    if (d < 1 / 24) return "just now";
    if (d < 1) return Math.max(1, Math.round(d * 24)) + "h ago";
    if (d < 7) return Math.round(d) + "d ago";
    return new Date(ms).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  };
  const seasonsText = (r) => (r.kind !== "show" ? "" : !r.seasons ? "All seasons" : r.seasons.length === 1 ? "Season " + r.seasons[0] : "Seasons " + r.seasons.join(", "));

  async function api(method, path, body) {
    const sep = path.includes("?") ? "&" : "?";
    const q = pq();
    const r = await fetch("/api/requests" + path + (q ? sep + q.slice(1) : ""), {
      method, cache: "no-store", headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined });
    let j = {};
    try { j = await r.json(); } catch {}
    if (!r.ok) { const e = new Error(j.error || "That didn't work. Try again."); e.status = r.status; throw e; }
    return j;
  }

  /* Take a request back. A server from before per-server cancel (v0.2.0 and older) has no /cancel and reads the call as
     an approval ("Unknown status." / "Only people who can add…"): there, withdrawing is the old DELETE. */
  async function cancelReq(id, body) {
    try { return await api("POST", "/" + encodeURIComponent(id) + "/cancel", body); }
    catch (e) {
      const old = e.status === 404 || e.status === 405 || (e.status === 400 && /unknown status/i.test(e.message)) || (e.status === 403 && /answer requests/i.test(e.message));
      if (!old) throw e;
      if (body && body.targets && body.targets.some((t) => t !== "local")) throw new Error("This server needs updating to cancel on other servers. Update Nimbus on it, or cancel everywhere.");
      try { return await api("DELETE", "/" + encodeURIComponent(id)); }
      catch (e2) { throw new Error("Couldn't cancel: " + e2.message + " Updating Nimbus on the server may fix this."); }
    }
  }

  let refreshing = null;
  function refresh() {
    if (refreshing) return refreshing;
    if (typeof PROFILE === "undefined" || !PROFILE) return Promise.resolve();
    refreshing = api("GET", "").then((j) => {
      Object.assign(ST, { list: j.requests || [], canApprove: !!j.canApprove, pending: j.pending || 0, limit: j.limit || 10, open: j.open || 0, loaded: true });
      const sig = JSON.stringify([j.requests, j.canApprove, j.limit]);
      const changed = sig !== ST.sig;
      ST.sig = sig;
      paintNav(); syncButtons(); news();
      if (changed && !document.querySelector(".rq-decline:not([hidden])")) rerender();   // keep an open page current (not mid-typing)
      document.dispatchEvent(new CustomEvent("nimbus:requests-changed"));
    }).catch(() => {}).finally(() => { refreshing = null; });
    return refreshing;
  }

  /* ---------------------------------------------------------------- nav link (only when it's useful) */
  function paintNav() {
    const show = ST.loaded;   // anyone who can ask sees it (the page explains how), not only after their first request
    const badge = ST.canApprove && ST.pending ? `<span class="rq-badge" aria-label="${ST.pending} waiting">${ST.pending > 99 ? "99+" : ST.pending}</span>` : "";
    const html = `Requests${badge}`;
    [[$(".links"), 'a[data-route="ratings"]'], [$("#browseDd .bd-menu"), 'a[data-route="ratings"]']].forEach(([host, afterSel]) => {
      if (!host) return;
      let a = host.querySelector('a[data-route="requests"]');
      if (!show) { a?.remove(); return; }
      if (!a) {
        a = document.createElement("a");
        a.href = "#/requests"; a.dataset.route = "requests"; a.className = "rq-nav";
        const after = host.querySelector(afterSel);
        if (after) after.after(a); else host.append(a);
        if ((location.hash || "").startsWith("#/requests")) a.classList.add("active");
      }
      if (a.innerHTML !== html) a.innerHTML = html;
    });
  }

  /* ---------------------------------------------------------------- buttons inside app.js markup */
  const NOPE = new Set();   // titles the server refused for this profile (parental limits): "movie:603"
  const canAsk = (t) => !!(t && !t.available && t.tmdbId && ST.loaded && !(typeof isUnreleased === "function" && isUnreleased(t)));
  function btnInner(t) {
    const r = mineFor(t);
    if (!r) return `${ICON.ask}<span>Request</span>`;
    if (r.status === "pending") return `${ICON.clock}<span>Requested</span>`;
    if (r.status === "approved") return `${I.check}<span>Approved · on its way</span>`;
    return `${ICON.ask}<span>Declined · ask again</span>`;
  }
  /** the big button in the title window where Play would be (people who can't add files themselves) */
  function modalBtn(t) {
    if (!canAsk(t) || ST.canApprove) return `<span class="na-pill" data-rqslot="${esc(t.id)}">Not in library</span>`;
    if (NOPE.has(keyOf(t))) return `<span class="na-pill rq-nope" data-rqslot="${esc(t.id)}" title="This profile's parental controls don't allow it">Not available for this profile</span>`;
    const r = mineFor(t);
    return `<button class="btn ${r && r.status !== "declined" ? "btn-grey rq-on" : "btn-white"} md-play rq-btn" type="button" data-rq="${esc(t.id)}" data-rqs="${r ? r.status : ""}">${btnInner(t)}</button>`;
  }
  /** round button on the hover card */
  function pvBtn(t) {
    if (!canAsk(t) || ST.canApprove || NOPE.has(keyOf(t))) return "";
    const r = mineFor(t);
    const tip = !r ? "Request this" : r.status === "pending" ? "Requested" : r.status === "approved" ? "Approved · on its way" : "Declined · ask again";
    return `<button class="round-btn rq-round${r && r.status !== "declined" ? " on" : ""}" type="button" data-rq="${esc(t.id)}" title="${tip}">${!r || r.status === "declined" ? ICON.ask : r.status === "pending" ? ICON.clock : I.check}</button>`;
  }
  function syncButtons() {
    $$(".rq-btn[data-rq], [data-rqslot]").forEach((b) => {
      const t = getAny(b.dataset.rq || b.dataset.rqslot); if (!t) return;
      const n = h(modalBtn(t));
      if (n.outerHTML !== b.outerHTML) b.replaceWith(n);
    });
    $$(".rq-round[data-rq]").forEach((b) => {
      const t = getAny(b.dataset.rq); if (!t) return;
      const fresh = pvBtn(t);
      if (fresh) { const n = h(fresh); if (n.outerHTML !== b.outerHTML) b.replaceWith(n); } else b.remove();
    });
    $$(".rq-banner").forEach((b) => { const t = getAny(b.dataset.rq); const host = b.parentElement; b.remove(); if (t && host) banner(t, host); });
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest && e.target.closest("[data-rq]");
    if (!b || b.closest(".rq-sheet") || b.classList.contains("rq-banner") || typeof getAny !== "function") return;
    const t = getAny(b.dataset.rq);
    if (!t) return;
    e.preventDefault(); e.stopPropagation();
    openSheet(t, b);
  }, true);

  /* ---------------------------------------------------------------- banner inside the title window */
  function banner(t, body) {
    const key = keyOf(t);
    if (!key || !body) return;
    body.querySelector(".rq-banner")?.remove();
    let el = null;
    const got = ST.list.find((r) => r.key === key && r.status === "available" && r.mine && r.fresh);
    if (got && t.available) {
      el = h(`<div class="rq-banner rq-b-new" data-rq="${esc(t.id)}">${ICON.spark}<div><b>New on Nimbus because you asked</b><span>Added ${esc(when(got.availableAt))}${got.seasons ? " · " + esc(seasonsText(got)) : ""}</span></div></div>`);
    } else if (ST.canApprove && !t.available) {
      const r = ST.list.find((x) => x.key === key && (x.status === "pending" || x.status === "approved"));
      if (r) {
        const names = r.by.map((b) => b.name);
        const who = names.length > 2 ? `${names[0]}, ${names[1]} and ${names.length - 2} more` : names.join(" and ");
        el = h(`<div class="rq-banner rq-b-ask" data-rq="${esc(t.id)}">${ICON.ask}<div><b>${esc(who || "Someone")} asked for this</b><span>${r.status === "approved" ? "Approved" : "Waiting for an answer"}${r.seasons ? " · " + esc(seasonsText(r)) : ""}</span></div>
          <a class="small-btn" href="#/requests">Open requests</a></div>`);
        el.querySelector("a").addEventListener("click", () => { try { closeModal(true); } catch {} });
      }
    }
    if (el) body.prepend(el);
  }

  /* ---------------------------------------------------------------- the request sheet */
  let sheet = null;
  function closeSheet() {
    if (!sheet) return;
    const s = sheet; sheet = null;
    document.removeEventListener("keydown", s._key, true);
    s.classList.remove("show");
    setTimeout(() => s.remove(), 180);
    try { s._from?.focus({ preventScroll: true }); } catch {}
  }
  function openSheet(t, from) {
    closeSheet();
    const mine = mineFor(t);
    const isShow = t.type === "show";
    const active = mine && OPEN(mine.status);
    const poster = t.poster || (mine && mine.poster) || "";
    sheet = h(`<div class="rq-sheet" role="dialog" aria-modal="true" aria-label="Request ${esc(t.title)}">
      <div class="rq-card">
        <button class="rq-x" type="button" aria-label="Close">${I.x}</button>
        <div class="rq-head">
          ${poster ? `<img class="rq-poster" src="${esc(poster)}" alt="" loading="lazy">` : `<div class="rq-poster rq-noposter"></div>`}
          <div>
            <div class="rq-kicker">${active ? esc(label(mine.status)) + " · " + esc(when(mine.updated)) : "Request"}</div>
            <h3>${esc(t.title)}</h3>
            <div class="rq-sub">${isShow ? "Show" : "Film"}${t.year ? " · " + esc(t.year) : ""}</div>
            ${mine && mine.status === "declined" ? `<p class="rq-reason"><b>Declined${mine.reason ? ":" : "."}</b> ${esc(mine.reason || "")}</p>` : ""}
            ${active && mine.others ? `<p class="rq-also">Also wanted by ${mine.others} other${mine.others === 1 ? "" : "s"}</p>` : ""}
          </div>
        </div>
        ${isShow ? `<div class="rq-field"><div class="rq-label">Which seasons?</div><div class="rq-seasons"><button type="button" class="rq-chip on" data-s="all">All seasons</button></div></div>` : ""}
        <div class="rq-field rq-to" hidden><div class="rq-label">Send to</div><div class="rq-targets"></div><p class="rq-tohint"></p></div>
        <label class="rq-field"><div class="rq-label">Note <span>(optional)</span></div>
          <textarea class="rq-note" maxlength="280" rows="2" placeholder="Anything they should know — e.g. “the extended cut”">${esc((mine && mine.by.find((b) => b.me)?.note) || "")}</textarea></label>
        <p class="rq-msg" role="status"></p>
        <div class="rq-actions">
          ${active ? `<button type="button" class="rq-ghost" data-act="withdraw">Cancel request</button>` : `<span class="rq-quota">${ST.canApprove ? "" : `${Math.max(0, ST.limit - ST.open)} of ${ST.limit} requests left`}</span>`}
          <button type="button" class="btn btn-accent rq-send" data-act="send">${ICON.ask}<span>${active ? "Update request" : mine ? "Ask again" : "Send request"}</span></button>
        </div>
      </div></div>`);
    sheet._from = from;
    const s = sheet, msg = s.querySelector(".rq-msg"), send = s.querySelector(".rq-send");
    const chosen = new Set(mine && mine.seasons ? mine.seasons : []);
    const seasonsBox = s.querySelector(".rq-seasons");
    const paintSeasons = () => seasonsBox && seasonsBox.querySelectorAll(".rq-chip").forEach((c) => c.classList.toggle("on", c.dataset.s === "all" ? !chosen.size : chosen.has(+c.dataset.s)));
    if (seasonsBox) {
      const add = (n) => { for (let i = 1; i <= n; i++) seasonsBox.append(h(`<button type="button" class="rq-chip" data-s="${i}">S${i}</button>`)); paintSeasons(); };
      const known = t.seasonsCount || (t.tmdbSeasons && t.tmdbSeasons.length);
      if (known) add(Math.min(known, 40));
      else if (typeof catalogDetails === "function") catalogDetails("show", t.tmdbId).then((d) => { if (sheet === s && d) add(Math.min(d.seasonsCount || (d.tmdbSeasons || []).length || 0, 40)); });
      seasonsBox.addEventListener("click", (e) => {
        const c = e.target.closest(".rq-chip"); if (!c) return;
        if (c.dataset.s === "all") chosen.clear(); else if (chosen.has(+c.dataset.s)) chosen.delete(+c.dataset.s); else chosen.add(+c.dataset.s);
        paintSeasons();
      });
      paintSeasons();
    }
    // where it goes: this server is ticked; linked servers that take requests are offered but never ticked for you
    const toBox = s.querySelector(".rq-to"), toList = s.querySelector(".rq-targets"), toHint = s.querySelector(".rq-tohint");
    const picked = new Set(["local"]);
    let targets = [];
    const sentTo = new Map(((mine && mine.targets) || []).map((x) => [x.id, x]));
    if (active) { picked.clear(); sentTo.forEach((x, id) => { if (OPEN(x.status)) picked.add(id); }); if (!sentTo.size) picked.add("local"); }
    const paintTargets = () => {
      toList.innerHTML = targets.map((x) => {
        const was = sentTo.get(x.id);
        const st = was && was.status !== "cancelled" ? `<em class="rq-ts rq-s-${esc(was.status)}">${esc(label(was.status))}</em>` : "";
        return `<button type="button" class="rq-chip rq-tgt${picked.has(x.id) ? " on" : ""}" data-t="${esc(x.id)}" aria-pressed="${picked.has(x.id)}">
          <span>${esc(x.here ? x.name + " (this server)" : x.name)}</span>${!x.online ? `<small>offline</small>` : ""}${st}</button>`;
      }).join("");
      const off = targets.filter((x) => picked.has(x.id) && !x.online);
      toHint.textContent = !picked.size ? "Pick at least one server." : off.length ? `${off.map((x) => x.name).join(", ")} ${off.length === 1 ? "is" : "are"} offline — it'll be sent when ${off.length === 1 ? "it's" : "they're"} back.` : "";
      send.disabled = !picked.size;
    };
    api("GET", "/targets").then((j) => {
      if (sheet !== s) return;
      targets = j.targets || [];
      sentTo.forEach((x, id) => { if (!targets.some((y) => y.id === id)) targets.push({ id, name: x.name, online: true, gone: true }); });
      if (targets.length > 1) { toBox.hidden = false; paintTargets(); }
    }).catch(() => {});
    toList.addEventListener("click", (e) => {
      const c = e.target.closest(".rq-tgt"); if (!c) return;
      const id = c.dataset.t;
      if (picked.has(id)) picked.delete(id); else picked.add(id);
      paintTargets();
    });
    const busy = (on) => { s.querySelectorAll("button[data-act]").forEach((b) => (b.disabled = on)); };
    s.addEventListener("click", async (e) => {
      if (e.target === s || e.target.closest(".rq-x")) return closeSheet();
      const act = e.target.closest("[data-act]")?.dataset.act;
      if (!act) return;
      if (act === "withdraw" && !(await confirmIn(e.target.closest("[data-act]"), "Cancel everywhere?"))) return;
      busy(true); msg.textContent = ""; msg.classList.remove("err");
      try {
        if (act === "withdraw") {
          await cancelReq(mine.id, { all: true });
          flash("Request cancelled");
        } else {
          const tg = targets.length > 1 ? [...picked] : null;
          if (active && tg) {   // servers you unticked: take it back there
            const drop = [...sentTo.keys()].filter((id) => OPEN(sentTo.get(id).status) && !picked.has(id));
            if (drop.length) await cancelReq(mine.id, { targets: drop });
          }
          const res = await api("POST", "", { tmdbId: +t.tmdbId, kind: isShow ? "show" : "movie", title: t.title, year: t.year || null, poster: t.poster || null,
            seasons: isShow && chosen.size ? [...chosen].sort((a, b) => a - b) : null, note: s.querySelector(".rq-note").value, ...(tg ? { targets: tg } : {}) });
          const refused = Object.entries(res.sent || {}).filter(([, v]) => v === "declined").map(([id]) => (targets.find((x) => x.id === id) || {}).name || "A server");
          flash(refused.length ? `${refused.join(", ")} didn't take the request` : active ? "Request updated" : `Requested “${t.title}”`);
        }
        closeSheet();
        await refresh();
        if ((location.hash || "").startsWith("#/requests")) rerender();
      } catch (err) {
        if (err.status === 403 && /this profile/i.test(err.message)) {   // parental limits: say so once, then show it on the button
          NOPE.add(keyOf(t)); closeSheet(); flash("Not available for this profile"); syncButtons(); return;
        }
        msg.textContent = err.message; msg.classList.add("err"); busy(false);
      }
    });
    s._key = (e) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeSheet(); }
      if (e.key === "Tab") {
        const f = [...s.querySelectorAll("button, textarea")].filter((x) => !x.disabled);
        if (!f.length) return;
        const first = f[0], last = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
        else if (!s.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener("keydown", s._key, true);
    document.body.append(s);
    requestAnimationFrame(() => { s.classList.add("show"); send.focus({ preventScroll: true }); });
  }

  /* An inline "are you sure?" in place of the button: resolves true on Yes, false on No / click away / Esc. */
  function confirmIn(btn, question) {
    return new Promise((resolve) => {
      if (!btn || btn._confirming) return resolve(false);
      btn._confirming = true;
      const box = h(`<span class="rq-confirm" role="group" aria-label="${esc(question)}"><span>${esc(question)}</span>
        <button type="button" class="small-btn accent rq-yes">Yes, cancel</button><button type="button" class="small-btn rq-no">Keep it</button></span>`);
      btn.hidden = true;
      btn.after(box);
      const done = (v) => { document.removeEventListener("keydown", esc_, true); box.remove(); btn.hidden = false; btn._confirming = false; if (!v) btn.focus({ preventScroll: true }); resolve(v); };
      const esc_ = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(false); } };
      document.addEventListener("keydown", esc_, true);
      box.querySelector(".rq-yes").onclick = (e) => { e.stopPropagation(); done(true); };
      box.querySelector(".rq-no").onclick = (e) => { e.stopPropagation(); done(false); };
      box.querySelector(".rq-no").focus({ preventScroll: true });
    });
  }

  /* ---------------------------------------------------------------- toasts */
  function flash(text, onClick, ms) {
    document.querySelector(".rq-toast")?.remove();
    const el = h(`<button type="button" class="rq-toast">${onClick ? ICON.spark : ""}<span>${esc(text)}</span></button>`);
    el.onclick = () => { el.remove(); onClick && onClick(); };
    document.body.append(el);
    requestAnimationFrame(() => el.classList.add("show"));
    setTimeout(() => { el.classList.remove("show"); setTimeout(() => el.remove(), 300); }, ms || 2600);
  }
  const told = new Set();
  function news() {
    const fresh = ST.list.filter((r) => r.status === "available" && r.mine && r.unseen && !told.has(r.id));
    if (!fresh.length) return;
    fresh.forEach((r) => told.add(r.id));
    // the page's copy of the library doesn't have the new arrival yet: fetch it so the title opens with Play
    try { if (typeof loadLibrary === "function") Promise.resolve(loadLibrary()).then(syncButtons).catch(() => {}); } catch {}
    const first = fresh[0];
    const text = fresh.length === 1 ? `“${first.title}” is now on Nimbus — you asked for it` : `${fresh.length} titles you asked for are now on Nimbus`;
    flash(text, () => (fresh.length === 1 ? openTitle(first) : (location.hash = "#/requests")), 7000);
    api("POST", "/seen", { ids: fresh.map((r) => r.id) }).then(() => fresh.forEach((r) => (r.unseen = false))).catch(() => {});
  }
  async function openTitle(r) {
    try { await resolveIds([r.key]); } catch {}
    let t = getAny(r.key);
    if (r.status === "available" && t && !t.available && typeof loadLibrary === "function") {   // arrived since this page loaded
      try { await loadLibrary(); } catch {}
      t = getAny(r.key);
    }
    if (t) openModal(t);
  }

  /* ---------------------------------------------------------------- page */
  let pageHost = null;
  function rerender() { if (pageHost && document.body.contains(pageHost)) fill(pageHost); }
  const ORDER = [["pending", "Waiting for an answer"], ["approved", "Approved · on the way"], ["available", "Now on Nimbus"], ["declined", "Declined"]];
  const SECTION = { sending: "pending", cancelled: "pending" };
  function targetsHTML(r) {
    const ts = r.targets || [];
    if (!r.mine || (ts.length <= 1 && !r.remote)) return "";
    return `<ul class="rq-where" aria-label="Where you sent it">${ts.map((x) => `<li><span class="rq-wn">${esc(x.id === "local" ? x.name + " (here)" : x.name)}</span>
      <span class="rq-ws rq-s-${esc(x.status)}">${esc(label(x.status))}${x.syncing && x.status === "cancelled" ? " · syncing" : x.status === "sending" ? " · offline" : ""}</span>
      ${x.reason ? `<q>${esc(x.reason)}</q>` : ""}
      ${OPEN(x.status) ? `<button type="button" class="rq-wx" data-ra="cancel1" data-t="${esc(x.id)}" aria-label="Cancel on ${esc(x.name)}" title="Cancel on ${esc(x.name)}">${I.x}</button>` : ""}</li>`).join("")}</ul>`;
  }
  function rowHTML(r) {
    const approver = ST.canApprove && !r.remote;   // a request that only went to linked servers is theirs to answer
    const people = r.by.map((b) => `<li><b>${esc(b.me ? "You" : b.name)}</b><span>${esc(when(b.t))}</span>${b.note ? `<q>${esc(b.note)}</q>` : ""}</li>`).join("");
    const also = !approver && r.others ? `<span class="rq-plus">+${r.others} also want${r.others === 1 ? "s" : ""} this</span>` : approver && r.wanted > 1 ? `<span class="rq-plus">Wanted by ${r.wanted}</span>` : "";
    const acts = [];
    const prowl = approver && window.NimbusProwlarr && NimbusProwlarr.onHost && NimbusProwlarr.onHost();
    if (approver && r.status === "pending") acts.push(`<button class="small-btn accent" data-ra="approved">Approve</button>`, `<button class="small-btn" data-ra="decline">Decline</button>`);
    if (approver && r.status === "declined") acts.push(`<button class="small-btn" data-ra="pending">Reopen</button>`);
    if (prowl && (r.status === "pending" || r.status === "approved")) acts.push(`<button class="small-btn rq-find" data-ra="find">${I.search}<span>Find with Prowlarr</span></button>`);
    if (approver && r.status === "approved") acts.push(`<button class="small-btn" data-ra="available">Mark available</button>`);
    if (r.status === "available") acts.push(`<button class="small-btn accent" data-ra="open">${r.mine && r.fresh ? "Watch" : "Open"}</button>`);
    if (!approver && r.status === "declined") acts.push(`<button class="small-btn accent" data-ra="again">Ask again</button>`);
    if (r.mine && OPEN(r.status)) acts.push(`<button class="small-btn" data-ra="withdraw">${(r.targets || []).filter((x) => OPEN(x.status)).length > 1 ? "Cancel everywhere" : "Cancel request"}</button>`);
    if (approver) acts.push(`<button class="small-btn rq-rm" data-ra="remove" title="Remove this request for everyone" aria-label="Remove this request for everyone">${I.x}</button>`);
    return `<article class="rq-row" data-id="${esc(r.id)}" data-status="${r.status}">
      <button type="button" class="rq-art" data-ra="open" aria-label="Open ${esc(r.title)}">${r.poster ? `<img src="${esc(r.poster)}" alt="" loading="lazy">` : ""}</button>
      <div class="rq-main">
        <div class="rq-titleline"><button type="button" class="rq-title" data-ra="open">${esc(r.title)}</button><span class="rq-status rq-s-${r.status}">${esc(label(r.status))}</span>
          ${r.status === "available" && r.mine && r.fresh ? `<span class="rq-asked">${ICON.spark}Because you asked</span>` : ""}</div>
        <div class="rq-meta">${r.kind === "show" ? "Show" : "Film"}${r.year ? " · " + esc(r.year) : ""}${r.kind === "show" ? " · " + esc(seasonsText(r)) : ""} ${also}</div>
        ${r.remote ? "" : `<ul class="rq-people">${people}</ul>`}
        ${targetsHTML(r)}
        ${r.status === "declined" && r.reason ? `<p class="rq-reason"><b>Why:</b> ${esc(r.reason)}</p>` : ""}
        ${approver && r.decidedBy && r.status !== "pending" ? `<p class="rq-by">${esc(label(r.status))} by ${esc(r.decidedBy)} · ${esc(when(r.updated))}</p>` : ""}
        <form class="rq-decline" hidden><input type="text" maxlength="280" placeholder="Reason (optional) — they'll see this" aria-label="Reason"><button class="small-btn accent" type="submit">Decline</button><button class="small-btn" type="button" data-ra="cancel">Cancel</button></form>
      </div>
      <div class="rq-acts">${acts.join("")}</div>
    </article>`;
  }
  function fill(wrap) {
    const body = wrap.querySelector(".page-body");
    const approver = ST.canApprove;
    wrap.querySelector(".page-sub").textContent = approver
      ? "What people have asked for. Approve it, then add it to the library — it's marked available by itself when it arrives."
      : "Ask for films and shows that aren't in the library yet. You'll see here when they've been answered.";
    const tools = wrap.querySelector(".rq-tools");
    tools.innerHTML = approver ? `<label class="rq-limit">Each person can have <input type="number" min="1" max="100" value="${ST.limit}" aria-label="Requests waiting per person"> requests waiting</label>`
      : `<span class="rq-quota">${Math.max(0, ST.limit - ST.open)} of ${ST.limit} requests left</span>`;
    tools.querySelector("input")?.addEventListener("change", async (e) => {
      const v = Math.max(1, Math.min(100, Math.round(+e.target.value || 10)));
      e.target.value = v;
      try { await api("POST", "/settings", { limit: v }); ST.limit = v; flash("Saved"); } catch (err) { flash(err.message); }
    });
    if (!ST.loaded) { body.innerHTML = `<div class="rq-empty"><p>Loading…</p></div>`; return; }
    if (!ST.list.length) {
      body.innerHTML = `<div class="rq-empty">${ICON.ask}<h3>${approver ? "No requests yet" : "Nothing requested yet"}</h3>
        <p>${approver ? "When someone asks for a film or show, it shows up here." : "Open any film or show that isn't in the library and press <b>Request</b>."}</p>
        ${approver ? "" : `<a class="btn btn-accent" href="#/new">Browse what's popular</a>`}</div>`;
      return;
    }
    body.innerHTML = ORDER.map(([st, label]) => {
      const rows = ST.list.filter((r) => (SECTION[r.status] || r.status) === st);
      return rows.length ? `<section class="rq-sec" data-sec="${st}"><h2>${esc(label)}<span>${rows.length}</span></h2>${rows.map(rowHTML).join("")}</section>` : "";
    }).join("");
  }
  async function act(row, a, btn) {
    const r = ST.list.find((x) => x.id === row.dataset.id);
    if (!r) return;
    const form = row.querySelector(".rq-decline");
    if (a === "open") return openTitle(r);
    if (a === "decline") { form.hidden = false; form.querySelector("input").focus(); return; }
    if (a === "cancel") { form.hidden = true; return; }
    if (a === "again") { await resolveIds([r.key]).catch(() => {}); const t = getAny(r.key); if (t) openSheet(t, btn); return; }
    if (a === "find") {
      await resolveIds([r.key]).catch(() => {});
      const t = getAny(r.key);
      if (!t) return flash("Couldn't load that title right now.");
      if (r.kind === "show") NimbusProwlarr.openFinder(t, "complete", btn); else NimbusProwlarr.open(t, btn);
      return;
    }
    if (a === "withdraw" || a === "cancel1" || a === "remove") {
      const where = a === "cancel1" ? (r.targets || []).find((x) => x.id === btn.dataset.t) : null;
      const q = a === "remove" ? "Remove it for everyone?" : where ? `Cancel on ${where.name}?` : (r.targets || []).filter((x) => OPEN(x.status)).length > 1 ? "Cancel everywhere?" : "Cancel this request?";
      if (!(await confirmIn(btn, q))) return;
    }
    try {
      if (a === "withdraw") await cancelReq(r.id, { all: true });
      else if (a === "cancel1") await cancelReq(r.id, { targets: [btn.dataset.t] });
      else if (a === "remove") await api("DELETE", "/" + encodeURIComponent(r.id));
      else await api("PATCH", "/" + encodeURIComponent(r.id), { status: a });
      await refresh(); rerender();
    } catch (err) { flash(err.message); try { await refresh(); rerender(); } catch {} }   // show what the server now says
  }
  function renderPage(app) {
    const wrap = h(`<div class="rows page-top fade-in rq-page"><div class="rq-pagehead"><div><h1 class="page-title">Requests</h1><p class="page-sub"></p></div><div class="rq-tools"></div></div><div class="page-body"></div></div>`);
    pageHost = wrap;
    wrap.addEventListener("click", (e) => {
      const b = e.target.closest("[data-ra]"); if (!b) return;
      const row = b.closest(".rq-row"); if (!row) return;
      e.preventDefault();
      act(row, b.dataset.ra, b);
    });
    wrap.addEventListener("submit", async (e) => {
      const form = e.target.closest(".rq-decline"); if (!form) return;
      e.preventDefault();
      const row = form.closest(".rq-row");
      try { await api("PATCH", "/" + encodeURIComponent(row.dataset.id), { status: "declined", reason: form.querySelector("input").value }); await refresh(); rerender(); }
      catch (err) { flash(err.message); }
    });
    app.append(wrap);
    fill(wrap);
    refresh().then(() => { if (document.body.contains(wrap)) fill(wrap); });
  }

  /* ---------------------------------------------------------------- keep fresh */
  const ready = () => typeof $ === "function" && typeof h === "function" && typeof getAny === "function";   // app.js loads after this file
  setInterval(() => {
    if (!ready()) return;
    const pid = typeof PROFILE !== "undefined" && PROFILE ? PROFILE.id : null;
    if (pid !== ST.profile) {
      ST.profile = pid;
      Object.assign(ST, { list: [], canApprove: false, pending: 0, loaded: false });
      paintNav();
      if (pid) refresh();
    }
  }, 700);
  setInterval(() => { if (!document.hidden && ST.profile && ready()) refresh(); }, 60000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden && ST.profile && ready()) refresh(); });

  window.NimbusRequests = { modalBtn, pvBtn, banner, renderPage, refresh, openSheet, state: ST };
})();
