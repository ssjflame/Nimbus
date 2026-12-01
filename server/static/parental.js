/* Parental controls + activity (server: parental.py, activity.py).
   - every /api request carries the profile in use (X-Nimbus-Profile), so profile limits apply server-side
   - choosing a limited profile locks this device to it; leaving needs its PIN (when one is set)
   - Settings card, profile-editor block, the controls sheet and the Activity timeline
   Other screens mount it with: NimbusParental.mountUser(el, userId) / mountProfile(el, profile) / openActivity({user}) */
window.NimbusParental = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const say = (m) => (typeof toast === "function" ? toast(m) : null);
  const LADDER = ["U", "PG", "12", "15", "18"];
  const HINT = { U: "Suitable for all", PG: "Parental guidance", 12: "12 and over", 15: "15 and over", 18: "Adults only" };
  const badge = (c, size = 22) => (window.NimbusIcons?.rating ? NimbusIcons.rating(c, { size }) : `<b>${esc(c)}</b>`);
  const currentProfile = () => { try { return typeof PROFILE !== "undefined" && PROFILE ? PROFILE.id : null; } catch { return null; } };

  // ---- every same-origin API call says which profile is in use
  const realFetch = window.fetch.bind(window);
  window.fetch = (input, init) => {
    try {
      const url = typeof input === "string" ? input : input && input.url;
      const pid = currentProfile();
      if (pid && typeof url === "string" && (url.startsWith("/api/") || url.startsWith(location.origin + "/api/"))) {
        init = { ...(init || {}) };
        const hd = new Headers(init.headers || (typeof input !== "string" && input.headers) || {});
        if (!hd.has("X-Nimbus-Profile")) hd.set("X-Nimbus-Profile", pid);
        init.headers = hd;
      }
    } catch { /* fall through with the request untouched */ }
    return realFetch(input, init);
  };

  async function call(path, body) {
    const r = await window.fetch(path, body === undefined ? { cache: "no-store" }
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { const e = new Error(j.error || "Couldn't reach Nimbus"); e.status = r.status; e.data = j; throw e; }
    return j;
  }
  let ME = null;
  const me = async (fresh) => { if (!ME || fresh) { try { ME = await call("/api/parental/me"); } catch { ME = { restricted: false, canControl: false, profiles: [] }; } } return ME; };

  // ---- small dialogs
  function sheet(title, sub, wide) {
    document.querySelector(".pc-scrim")?.remove();
    const s = el(`<div class="pc-scrim" role="dialog" aria-modal="true" aria-label="${esc(title)}"><div class="pc-sheet ${wide ? "wide" : ""}">
      <header class="pc-head"><div><h2>${esc(title)}</h2>${sub ? `<p>${esc(sub)}</p>` : ""}</div>
        <button class="pc-x" type="button" aria-label="Close">✕</button></header>
      <div class="pc-body"></div><footer class="pc-foot"></footer></div></div>`);
    const prev = document.activeElement;
    const close = () => { s.remove(); document.removeEventListener("keydown", onKey, true); prev?.focus?.(); };
    const onKey = (e) => {
      if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(); }
      if (e.key === "Tab") {   // keep focus inside
        const f = [...s.querySelectorAll("button, input, select, [tabindex]")].filter((x) => !x.disabled && x.offsetParent !== null);
        if (!f.length) return;
        const first = f[0], last = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener("keydown", onKey, true);
    s.addEventListener("mousedown", (e) => { if (e.target === s) close(); });
    s.querySelector(".pc-x").onclick = close;
    document.body.append(s);
    return { root: s, body: s.querySelector(".pc-body"), foot: s.querySelector(".pc-foot"), close };
  }

  function askPin(title, sub) {
    return new Promise((resolve) => {
      const sh = sheet(title, sub);
      sh.root.classList.add("pc-pin");
      sh.body.innerHTML = `<input class="pc-pin-in" type="password" inputmode="numeric" pattern="[0-9]*" maxlength="8" autocomplete="off" aria-label="PIN" placeholder="••••">
        <p class="pc-err" role="alert"></p>`;
      sh.foot.innerHTML = `<button class="pc-btn ghost" type="button" data-a="cancel">Cancel</button><button class="pc-btn solid" type="button" data-a="ok">Continue</button>`;
      const inp = sh.body.querySelector("input");
      let done = false;
      const finish = (v) => { if (done) return; done = true; sh.close(); resolve(v); };
      sh.foot.querySelector('[data-a="cancel"]').onclick = () => finish(null);
      sh.root.querySelector(".pc-x").onclick = () => finish(null);
      sh.foot.querySelector('[data-a="ok"]').onclick = () => (/^\d{4,8}$/.test(inp.value) ? finish(inp.value) : (sh.body.querySelector(".pc-err").textContent = "A PIN is 4 to 8 digits"));
      inp.onkeydown = (e) => { if (e.key === "Enter") sh.foot.querySelector('[data-a="ok"]').click(); };
      new MutationObserver(() => { if (!document.body.contains(sh.root)) finish(null); }).observe(document.body, { childList: true });
      setTimeout(() => inp.focus(), 30);
    });
  }

  /* Called by selectProfile(): tell the server which profile this device is in. A limited profile locks the
     device to it; leaving a PIN-protected one asks for the PIN. Resolves false when the switch isn't allowed. */
  async function enter(p) {
    if (!p) return true;
    let pin;
    for (let tries = 0; tries < 4; tries++) {
      try {
        const j = await call("/api/parental/enter", pin ? { profile: p.id, pin } : { profile: p.id });
        ME = null;
        if (j.locked) document.body.dataset.pcLocked = j.locked; else delete document.body.dataset.pcLocked;
        return true;
      } catch (e) {
        if (e.status === 403 && /pin|locked|wrong/i.test(e.message)) {
          if (pin) say(e.message);
          pin = await askPin("Enter the PIN", "This device is in a profile with parental controls. Enter its PIN to switch.");
          if (!pin) return false;
          continue;
        }
        if (e.status === 429) { say(e.message); return false; }
        return true;   // parental API unavailable (older server, offline): never block choosing a profile
      }
    }
    return false;
  }

  // ---- title picker (allow / block lists)
  function titlePicker(box, list, onChange, label) {
    const paint = () => {
      box.querySelector(".pc-chips").innerHTML = list.length ? list.map((e, i) =>
        `<span class="pc-chip">${esc(e.title || e.key)}${e.year ? ` <em>${e.year}</em>` : ""}<button type="button" data-rm="${i}" aria-label="Remove ${esc(e.title || e.key)}">✕</button></span>`).join("")
        : `<span class="pc-none">None</span>`;
    };
    box.innerHTML = `<div class="pc-chips"></div><div class="pc-search"><input type="search" placeholder="Search to add a ${label}…" aria-label="Search titles">
      <div class="pc-results" hidden></div></div>`;
    const inp = box.querySelector("input"), res = box.querySelector(".pc-results");
    let timer = 0, seq = 0;
    box.addEventListener("click", (e) => {
      const rm = e.target.closest("[data-rm]");
      if (rm) { list.splice(+rm.dataset.rm, 1); paint(); onChange(); }
      const add = e.target.closest("[data-key]");
      if (add) {
        if (!list.some((x) => x.key === add.dataset.key)) list.push({ key: add.dataset.key, title: add.dataset.title, year: +add.dataset.year || undefined });
        inp.value = ""; res.hidden = true; paint(); onChange();
      }
    });
    inp.addEventListener("input", () => {
      clearTimeout(timer);
      const q = inp.value.trim();
      if (q.length < 2) { res.hidden = true; return; }
      timer = setTimeout(async () => {
        const my = ++seq;
        let items = [];
        try { items = (await (await window.fetch("/api/catalog/search?q=" + encodeURIComponent(q))).json()).results || []; } catch { /* offline */ }
        try {   // library titles too (home videos, unmatched files)
          const ql = q.toLowerCase();
          const lib = typeof LIB !== "undefined" && LIB ? (Array.isArray(LIB) ? LIB : LIB.titles || []) : [];
          items = lib.filter((t) => (t.title || "").toLowerCase().includes(ql)).concat(items);
        } catch { /* no library loaded */ }
        if (my !== seq) return;
        const seen = new Set();
        const rows = [];
        for (const t of items) {
          const key = t.tmdbId ? `${t.type === "show" ? "show" : "movie"}:${t.tmdbId}` : `lib:${t.id}`;
          if (seen.has(key)) continue;
          seen.add(key);
          const c = t.ageRating && t.ageRating.cert;
          rows.push(`<button type="button" data-key="${esc(key)}" data-title="${esc(t.title)}" data-year="${t.year || ""}">
            <span>${esc(t.title)} <em>${t.year || ""} · ${t.type === "show" ? "Show" : "Film"}</em></span>${c ? badge(c, 18) : ""}</button>`);
          if (rows.length >= 8) break;
        }
        res.innerHTML = rows.join("") || `<p class="pc-none">Nothing found</p>`;
        res.hidden = false;
      }, 220);
    });
    paint();
  }

  /* The controls sheet. target = {user: {id,name}} for an account, or {profile: {id,name,kids}} for a profile. */
  async function openControls(target, onSaved) {
    const isProfile = !!target.profile;
    const name = isProfile ? target.profile.name : target.user.name;
    const sh = sheet("Parental controls", isProfile ? `Profile: ${name}` : `Account: ${name} — applies to all of their profiles`, true);
    sh.body.innerHTML = `<p class="pc-load">Loading…</p>`;
    let rules;
    try {
      if (isProfile) {
        const j = await call("/api/parental" + (target.profile.owner && target.asController ? "?user=" + encodeURIComponent(target.profile.owner) : ""));
        rules = (j.profiles.find((p) => p.id === target.profile.id) || {}).rules;
      } else rules = (await call("/api/parental?user=" + encodeURIComponent(target.user.id))).user.rules;
    } catch (e) { sh.body.innerHTML = `<p class="pc-err">${esc(e.message)}</p>`; return; }
    rules = rules || { maxRating: null, kids: false, hideUnrated: null, allow: [], block: [], hasPin: false };
    const st = { maxRating: rules.maxRating, kids: !!rules.kids, hideUnrated: rules.hideUnrated, allow: [...(rules.allow || [])], block: [...(rules.block || [])] };
    sh.body.innerHTML = `
      <section class="pc-sec"><h3>Highest age rating</h3>
        <p class="pc-sub">Anything rated above this is hidden everywhere and can't be opened, even from a link.</p>
        <div class="pc-ladder" role="radiogroup" aria-label="Highest age rating">
          ${LADDER.map((c) => `<button type="button" role="radio" class="pc-step" data-r="${c}" title="${HINT[c]}">${badge(c, 30)}<span>${HINT[c]}</span></button>`).join("")}
          <button type="button" role="radio" class="pc-step none" data-r=""><b>All</b><span>No limit</span></button>
        </div></section>
      <section class="pc-sec pc-switches">
        <label class="pc-switch"><input type="checkbox" data-k="kids"><span><b>Kids mode</b><em>Limits to PG unless you pick a rating above, and hides unrated titles.</em></span></label>
        <label class="pc-switch"><input type="checkbox" data-k="hide"><span><b>Hide titles with no age rating</b><em>Home videos and anything TMDB has no certificate for.</em></span></label>
      </section>
      <section class="pc-sec"><h3>Always allowed</h3><p class="pc-sub">Shown even if their rating is above the limit.</p><div class="pc-pick" data-list="allow"></div></section>
      <section class="pc-sec"><h3>Always blocked</h3><p class="pc-sub">Hidden whatever their rating.</p><div class="pc-pick" data-list="block"></div></section>
      ${isProfile ? `<section class="pc-sec pc-pinsec"><h3>Profile PIN</h3>
        <p class="pc-sub">Needed to leave this profile or change these controls. ${rules.hasPin ? "A PIN is set." : "No PIN yet — without one, anyone can switch to another profile."}</p>
        <div class="pc-pinrow"><input type="password" inputmode="numeric" maxlength="8" autocomplete="new-password" placeholder="${rules.hasPin ? "New PIN" : "Set a PIN (4–8 digits)"}" data-k="pin" aria-label="New PIN">
          ${rules.hasPin ? `<label class="pc-check"><input type="checkbox" data-k="clearpin"> Remove the PIN</label>` : ""}</div></section>` : ""}
      <p class="pc-err" role="alert"></p>`;
    sh.foot.innerHTML = `<span class="pc-summary"></span><button class="pc-btn ghost" type="button" data-a="cancel">Cancel</button><button class="pc-btn solid" type="button" data-a="save">Save</button>`;
    const q = (s) => sh.body.querySelector(s);
    const paint = () => {
      sh.body.querySelectorAll(".pc-step").forEach((b) => { const on = (b.dataset.r || null) === (st.maxRating || null); b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on)); });
      q('[data-k="kids"]').checked = st.kids;
      const hide = st.hideUnrated === null || st.hideUnrated === undefined ? st.kids : st.hideUnrated;
      q('[data-k="hide"]').checked = hide;
      const lim = st.maxRating || (st.kids ? "PG" : null);
      sh.foot.querySelector(".pc-summary").innerHTML = lim ? `Shows up to ${badge(lim, 20)}` : (st.block.length || hide ? "Custom" : "No limits");
    };
    sh.body.querySelector(".pc-ladder").onclick = (e) => { const b = e.target.closest(".pc-step"); if (b) { st.maxRating = b.dataset.r || null; paint(); } };
    q('[data-k="kids"]').onchange = (e) => { st.kids = e.target.checked; paint(); };
    q('[data-k="hide"]').onchange = (e) => { st.hideUnrated = e.target.checked; paint(); };
    titlePicker(q('[data-list="allow"]'), st.allow, paint, "title to allow");
    titlePicker(q('[data-list="block"]'), st.block, paint, "title to block");
    paint();
    sh.foot.querySelector('[data-a="cancel"]').onclick = sh.close;
    sh.foot.querySelector('[data-a="save"]').onclick = async () => {
      const err = q(".pc-err"); err.textContent = "";
      const body = { maxRating: st.maxRating, kids: st.kids, hideUnrated: st.hideUnrated, allow: st.allow, block: st.block };
      const save = async (extra) => {
        if (isProfile) {
          const pin = q('[data-k="pin"]')?.value.trim();
          if (pin) { if (!/^\d{4,8}$/.test(pin)) throw new Error("A PIN is 4 to 8 digits"); body.pin = pin; }
          if (q('[data-k="clearpin"]')?.checked) body.clearPin = true;
          return call("/api/parental/profile", { profile: target.profile.id, ...body, ...extra });
        }
        return call("/api/parental/user", { user: target.user.id, ...body });
      };
      try {
        try { await save({}); }
        catch (e) {
          if (!(isProfile && e.status === 403 && /pin/i.test(e.message))) throw e;
          const cur = await askPin("Enter the current PIN", `Changing the controls on ${name} needs its PIN.`);
          if (!cur) return;
          await save({ currentPin: cur });
        }
        ME = null;
        say("Parental controls saved");
        document.querySelector(".pc-scrim")?.remove();
        onSaved?.();
        try { if (typeof loadLibrary === "function") { await loadLibrary(); if (typeof route === "function") route(true); } } catch { /* page not ready */ }
      } catch (e) { (document.body.contains(err) ? err : { set textContent(v) { say(v); } }).textContent = e.message; }
    };
  }

  // ---- activity
  const KIND = { watch: ["Watched", "▶"], download: ["Downloaded", "↓"], add: ["Added to server", "+"], request: ["Requested", "?"] };
  async function openActivity(opts = {}) {
    const sh = sheet("Activity", "What everyone watched, downloaded, added and asked for.", true);
    sh.root.classList.add("pc-activity");
    const f = { user: opts.user || "", profile: opts.profile || "", kind: "" };
    sh.body.innerHTML = `<div class="pc-filters">
        <select data-f="user" aria-label="Person"><option value="">Everyone</option></select>
        <select data-f="profile" aria-label="Profile"><option value="">All profiles</option></select>
        <div class="pc-kinds" role="tablist"><button type="button" data-kind="" class="on">All</button>${Object.entries(KIND).map(([k, v]) => `<button type="button" data-kind="${k}">${v[0]}</button>`).join("")}</div>
      </div><div class="pc-timeline"><p class="pc-load">Loading…</p></div>`;
    const tl = sh.body.querySelector(".pc-timeline"), us = sh.body.querySelector('[data-f="user"]'), ps = sh.body.querySelector('[data-f="profile"]');
    let meta = null, oldest = null;
    const day = (t) => { const d = new Date(t), n = new Date(); const y = new Date(n - 864e5);
      return d.toDateString() === n.toDateString() ? "Today" : d.toDateString() === y.toDateString() ? "Yesterday" : d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" }); };
    const row = (e, names) => `<li class="pc-ev k-${e.kind}"><span class="pc-ev-ic" aria-hidden="true">${KIND[e.kind][1]}</span>
      <div><b>${esc(e.title || e.id || "Something")}</b>${e.detail ? ` <em>${esc(e.detail)}</em>` : ""}
        <p>${KIND[e.kind][0]}${e.userName ? ` by ${esc(e.userName)}` : ""}${e.profile && names[e.profile] ? ` · ${esc(names[e.profile])}` : ""}</p></div>
      <time>${new Date(e.t).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}</time></li>`;
    async function load(more) {
      const qs = new URLSearchParams({ limit: "100" });
      for (const k of ["user", "profile", "kind"]) if (f[k]) qs.set(k, f[k]);
      if (more && oldest) qs.set("before", oldest);
      let j;
      try { j = await call("/api/activity?" + qs); } catch (e) { tl.innerHTML = `<p class="pc-err">${esc(e.message)}</p>`; return; }
      if (!meta) {
        meta = j;
        us.insertAdjacentHTML("beforeend", (j.users || []).map((u) => `<option value="${esc(u.id)}">${esc(u.name)}</option>`).join(""));
        us.value = f.user; us.hidden = !(j.users || []).length;
      }
      ps.innerHTML = `<option value="">All profiles</option>` + (j.profiles || []).filter((p) => !f.user || p.owner === f.user).map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("");
      ps.value = f.profile;
      if (!more) tl.innerHTML = "";
      tl.querySelector(".pc-more")?.remove();
      if (!j.events.length && !more) { tl.innerHTML = `<p class="pc-empty">Nothing here yet.</p>`; return; }
      let last = tl.querySelector("ul:last-of-type"), lastDay = tl.dataset.day || "";
      for (const e of j.events) {
        const d = day(e.t);
        if (d !== lastDay || !last) { tl.insertAdjacentHTML("beforeend", `<h4>${d}</h4><ul></ul>`); last = tl.querySelector("ul:last-of-type"); lastDay = d; }
        last.insertAdjacentHTML("beforeend", row(e, j.profileNames || {}));
        oldest = e.t;
      }
      tl.dataset.day = lastDay;
      if (j.events.length >= 100) { const b = el(`<button class="pc-btn ghost pc-more" type="button">Show older</button>`); b.onclick = () => load(true); tl.append(b); }
    }
    const reset = () => { oldest = null; tl.dataset.day = ""; load(false); };
    us.onchange = () => { f.user = us.value; f.profile = ""; reset(); };
    ps.onchange = () => { f.profile = ps.value; reset(); };
    sh.body.querySelector(".pc-kinds").onclick = (e) => { const b = e.target.closest("[data-kind]"); if (!b) return;
      f.kind = b.dataset.kind; sh.body.querySelectorAll(".pc-kinds button").forEach((x) => x.classList.toggle("on", x === b)); reset(); };
    sh.foot.remove();
    load(false);
  }

  const limitChip = (r) => (r && r.limit ? `<span class="pc-lim">${badge(r.limit, 18)}</span>` : r && r.active ? `<span class="pc-lim txt">Custom</span>` : `<span class="pc-lim txt off">No limits</span>`);

  /* A row of "name · limit · Edit" for one account (used by the Users screen): mountUser(el, {id, name}) */
  async function mountUser(host, user, opts = {}) {
    if (!host || !user) return;
    host.classList.add("pc-userrow");
    const draw = async () => {
      let j;
      try { j = await call("/api/parental?user=" + encodeURIComponent(user.id)); } catch { host.innerHTML = ""; return; }
      host.innerHTML = `<div class="pc-line"><span class="pc-who">Whole account <small>every profile of ${esc(j.user.name)}</small></span>${limitChip(j.user.rules)}
          ${j.canEditAccount ? `<button class="pc-btn sm" type="button" data-a="acct">Parental controls</button>` : ""}
          ${opts.activity === false ? "" : `<button class="pc-btn sm ghost" type="button" data-a="act">Activity</button>`}</div>
        ${j.profiles.map((p) => `<div class="pc-line sub"><span class="pc-who"><small class="pc-k">Profile</small> ${esc(p.name)}${p.kids ? ` <em>Kids</em>` : ""}</span>${limitChip(p.rules)}${p.rules.hasPin ? `<span class="pc-lim txt">PIN</span>` : ""}
          <button class="pc-btn sm ghost" type="button" data-p="${esc(p.id)}">Edit</button></div>`).join("")}`;
      host.querySelector('[data-a="acct"]')?.addEventListener("click", () => openControls({ user: j.user }, draw));
      host.querySelector('[data-a="act"]')?.addEventListener("click", () => openActivity({ user: user.id }));
      host.querySelectorAll("[data-p]").forEach((b) => (b.onclick = () => {
        const p = j.profiles.find((x) => x.id === b.dataset.p);
        openControls({ profile: { ...p, owner: user.id }, asController: j.canEditAccount }, draw);
      }));
    };
    await draw();
  }

  /* Profile editor block: Kids switch + "Parental controls" button. draft is the editor's working copy. */
  function mountEditor(gate, p, draft) {
    const fields = gate?.querySelector(".ed-fields");
    if (!fields || fields.querySelector(".pc-ed")) return;
    const box = el(`<div class="pc-ed"><div class="ed-label">Parental controls</div>
      <label class="pc-switch slim"><input type="checkbox" ${draft.kids ? "checked" : ""}><span><b>Kids profile</b><em>Only shows titles rated U and PG.</em></span></label>
      ${p ? `<button class="pill-btn pc-more-btn" type="button">Rating limit, allowed titles, PIN…</button>` : `<p class="pc-sub">Save the profile, then edit it to set a rating limit or a PIN.</p>`}</div>`);
    box.querySelector("input").onchange = (e) => { draft.kids = e.target.checked; };
    box.querySelector(".pc-more-btn")?.addEventListener("click", (e) => { e.stopPropagation(); openControls({ profile: p }); });
    fields.append(box);
  }

  /* Settings card: my profiles, the people I look after, and the Activity log. */
  async function mountSettings(after) {
    if (!after || document.getElementById("parentalSettings")) return;
    const m = await me(true);
    const card = el(`<section class="set-card pc-card" id="parentalSettings"><h3>Parental controls <span class="pc-chipwrap"></span></h3>
      <p class="set-sub">Limit what a profile or a person can see by age rating, allow or block single titles, and lock a profile with a PIN. Limits are enforced by the server, on every device.</p>
      <div class="pc-list"></div><div class="pc-people"></div>
      <div class="pc-actions">${m.canControl ? `<button class="small-btn ghost" type="button" data-a="activity">View activity</button>` : ""}</div></section>`);
    if (document.getElementById("parentalSettings")) return;
    after.after(card);
    const list = card.querySelector(".pc-list"), people = card.querySelector(".pc-people");
    const drawMine = async () => {
      const mm = await me(true);
      card.querySelector(".pc-chipwrap").innerHTML = mm.restricted ? `<span class="chip-ok">● this profile is limited</span>` : "";
      list.innerHTML = mm.profiles.length ? `<h4>Your profiles</h4>` + mm.profiles.map((p) => `<div class="pc-line"><span class="pc-who">${esc(p.name)}${p.kids ? ` <em>Kids</em>` : ""}</span>${limitChip(p.rules)}${p.rules.hasPin ? `<span class="pc-lim txt">PIN</span>` : ""}
        <button class="pc-btn sm ghost" type="button" data-p="${esc(p.id)}">Edit</button></div>`).join("") : "";
      list.querySelectorAll("[data-p]").forEach((b) => (b.onclick = () => openControls({ profile: mm.profiles.find((x) => x.id === b.dataset.p) }, drawMine)));
      if (mm.account && mm.account.active) list.insertAdjacentHTML("afterbegin", `<p class="pc-note">Your account is limited${mm.account.limit ? ` to ${badge(mm.account.limit, 18)}` : ""} by the person who runs this server.</p>`);
    };
    await drawMine();
    card.querySelector('[data-a="activity"]')?.addEventListener("click", () => openActivity());
    if (m.canControl && !window.NimbusAccount) {   // people ranked below me (the Account screen shows them when it's there)
      try {
        const r = await window.fetch("/api/users", { cache: "no-store" });
        const users = r.ok ? ((await r.json()).users || []) : [];
        const rank = { owner: 3, coowner: 2, admin: 2, member: 0 };
        let mine = null;
        try { mine = (await (await window.fetch("/api/auth/state", { cache: "no-store" })).json()).user; } catch { /* no accounts */ }
        const below = mine ? users.filter((u) => u.id !== mine.id && (rank[u.role] ?? 0) < (rank[mine.role] ?? 0)) : [];
        if (below.length) {
          people.innerHTML = `<h4>People on this server</h4>`;
          for (const u of below) { const row = el(`<div></div>`); people.append(row); mountUser(row, u); }
        }
      } catch { /* accounts not set up */ }
    }
  }

  // Account screen (account.js) slots: per-person controls under each row (Activity lives on the Parental controls card).
  function fillAccountSlots(root) {
    (root || document).querySelectorAll('[data-acct-mount="user"][data-user-id]:not([data-pc])').forEach((slot) => {
      slot.dataset.pc = "1";
      mountUser(slot, { id: slot.dataset.userId });
    });
  }
  document.addEventListener("nimbus:account-rendered", (e) => {
    const root = e.detail && e.detail.root;
    for (const ms of [0, 700, 2500]) setTimeout(() => fillAccountSlots(root && document.body.contains(root) ? root : document), ms);
  });

  function note(kind, title, detail) {   // e.g. prowlarr.js: something was sent to the torrent app
    try {
      const key = title && title.tmdbId ? `${title.type === "show" ? "show" : "movie"}:${title.tmdbId}` : title && title.id;
      window.fetch("/api/activity/log", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind, id: key || null, title: (title && title.title) || null, detail: detail || null, profile: currentProfile() }) }).catch(() => {});
    } catch { /* never in the way */ }
  }

  return { enter, me, openControls, openActivity, mountUser, mountProfile: (host, p) => { if (host) { const b = el(`<button class="pc-btn sm" type="button">Parental controls</button>`); b.onclick = () => openControls({ profile: p }); host.append(b); } },
    mountEditor, mountSettings, note, askPin };
})();
