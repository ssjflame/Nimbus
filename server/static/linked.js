/* Linked devices (server: linked.py): pool several Nimbus libraries into one.
   Settings card, the "On: Mac · NAS" chip + "Play from…" / "Hide from my library" in a title's ⋯ menu,
   and the "Save to" picker for downloads. */
window.NimbusLinked = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const say = (m) => (typeof toast === "function" ? toast(m) : null);
  async function api(path, body) {
    const r = await fetch("/api/link/" + path, body === undefined ? { cache: "no-store" }
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Couldn't reach Nimbus");
    return j;
  }
  const size = (b) => (b == null ? "" : b >= 1e12 ? (b / 1e12).toFixed(1) + " TB" : b >= 1e9 ? (b / 1e9).toFixed(b >= 1e10 ? 0 : 1) + " GB" : Math.max(1, Math.round(b / 1e6)) + " MB");
  const counts = (d) => [d.films ? `${d.films} film${d.films === 1 ? "" : "s"}` : "", d.shows ? `${d.shows} show${d.shows === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · ") || "Nothing shared yet";
  const VIA = { lan: ["ok", "Same Wi-Fi"], tailscale: ["ok", "Tailscale"], internet: ["ok", "Internet"], offline: ["off", "Offline"] };
  const reload = async () => { try { if (typeof loadLibrary === "function") { await loadLibrary(); if (typeof route === "function" && !/^#\/(settings|manage|account)/.test(location.hash)) route(true); } } catch {} };

  const DIAGRAM = `<svg class="lk-diagram" viewBox="0 0 260 70" aria-hidden="true">
    <rect x="4" y="14" width="62" height="40" rx="8"/><rect x="194" y="14" width="62" height="40" rx="8"/>
    <rect class="lk-d-lib" x="99" y="6" width="62" height="58" rx="12"/>
    <path d="M66 34h33M161 34h33"/><circle cx="82" cy="34" r="3"/><circle cx="178" cy="34" r="3"/>
    <text x="35" y="38">Mac</text><text x="225" y="38">NAS</text><text x="130" y="31">One</text><text x="130" y="46">library</text></svg>`;

  /* ------------------------------------------------------------ Settings card */
  function mountSettings(body) {
    if (!body || document.getElementById("linkedSettings")) return;
    const card = el(`<section class="set-card lk-card" id="linkedSettings">
      <h3>Linked devices <span class="lk-chip"></span></h3>
      <div class="lk-intro">${DIAGRAM}<p class="set-sub">Link devices to pool their libraries, even across cities. Everything shows up as one library, and each film plays from whichever device has it. Nothing is copied or moved.</p></div>
      <div class="lk-me"></div>
      <div class="lk-requests"></div>
      <div class="lk-devices"></div>
      <div class="lk-nearby"></div>
      <div class="lk-add">
        <form class="lk-join" autocomplete="off">
          <label for="lkCode">Link with a code</label>
          <div class="lk-join-row"><input id="lkCode" inputmode="numeric" maxlength="120" placeholder="6-digit code from the other device" spellcheck="false">
          <button class="btn btn-accent" type="submit">Link</button>
          <button class="small-btn ghost" type="button" data-showcode>Show this device's code</button></div>
        </form>
        <div class="lk-code" hidden></div>
      </div>
      <p class="set-sub lk-msg" role="status"></p>
      <details class="lk-more"><summary>What this device shares</summary><div class="lk-sharing"></div></details>
      <details class="lk-more"><summary>Hidden from this library</summary><div class="lk-hidden"></div></details>
      <details class="lk-more"><summary>Downloads</summary><div class="lk-downloads"></div></details>
      <details class="lk-more lk-help"><summary>Can't see your other device?</summary><div class="lk-selftest"></div></details>
    </section>`);
    const anchor = document.getElementById("remoteSettings") || body.querySelector(".set-card:last-of-type");
    if (anchor) anchor.after(card); else body.append(card);
    const q = (s) => card.querySelector(s);
    const msg = (t, bad) => { const m = q(".lk-msg"); m.textContent = t || ""; m.classList.toggle("lk-bad", !!bad); };
    let st = null, timer = null, codeTimer = null;
    const act = async (fn, okText) => { try { msg(""); const r = await fn(); if (okText) msg(okText); await refresh(); return r; } catch (e) { msg(e.message, true); } };

    function paint(j) {
      st = j;
      const n = j.peers.filter((p) => p.status === "active").length;
      q(".lk-chip").innerHTML = n ? `<span class="chip-ok">● ${n} linked</span>` : `<span class="chip-na">none yet</span>`;
      q(".lk-me").innerHTML = `<div class="lk-dev lk-this"><span class="lk-dot ok"></span><div class="lk-dev-main"><b>${esc(j.me.name)}</b> <em>This device</em>
        <span class="lk-dev-sub">${esc(counts(j.me))}${j.me.free != null ? ` · ${size(j.me.free)} free` : ""}</span></div></div>`;
      q(".lk-requests").innerHTML = j.requests.map((p) => `<div class="lk-dev lk-req" data-id="${esc(p.id)}"><span class="lk-dot wait"></span>
        <div class="lk-dev-main"><b>${esc(p.name)}</b> wants to link with this device<span class="lk-dev-sub">You'll each see the other's films and shows. You can unlink at any time.</span>
          ${p.check ? `<span class="lk-check" title="Both devices work this number out from the link itself. If they differ, something on the network is getting in between: decline.">Check that ${esc(p.name)} shows <b>${esc(p.check)}</b> too</span>` : ""}</div>
        <div class="lk-dev-btns"><button class="btn btn-accent" data-approve>Approve</button><button class="small-btn ghost" data-decline>Decline</button></div></div>`).join("");
      q(".lk-devices").innerHTML = j.peers.map((p) => {
        const pend = p.status !== "active";
        const [dot, via] = pend ? ["wait", "Waiting for approval on that device"] : VIA[p.via] || VIA.offline;
        return `<div class="lk-dev" data-id="${esc(p.id)}"><span class="lk-dot ${dot}"></span>
          <div class="lk-dev-main"><b>${esc(p.name)}</b> <em>${via}</em>
            <span class="lk-dev-sub">${pend ? `Open Nimbus there and press Approve.${p.check ? ` It should show the number <b>${esc(p.check)}</b>.` : ""}` : esc(counts(p)) + (p.free != null ? ` · ${size(p.free)} free` : "")}</span>
            ${pend ? "" : `<form class="lk-grant" data-grantform><label>People on ${esc(p.name)} who may save new downloads to this device</label>
              <div class="lk-join-row"><input name="users" value="${esc((p.grants.users || []).join(", "))}" placeholder="Nobody. Type their Nimbus names, separated by commas" spellcheck="false"><button class="small-btn ghost" type="submit">Save</button></div>
              <span class="lk-dev-sub">Everyone on ${esc(p.name)} can watch and download what you share. Nobody there can delete or change your files.</span></form>`}</div>
          <div class="lk-dev-btns">${pend ? "" : `<button class="small-btn ghost" data-hidepeer>Hide its library</button>`}<button class="small-btn ghost" data-unlink>${pend ? "Cancel" : "Unlink"}</button></div></div>`;
      }).join("") || "";
      q(".lk-nearby").innerHTML = j.nearby.length ? `<h4>Found on your Wi-Fi</h4>` + j.nearby.map((p) => `<div class="lk-dev" data-id="${esc(p.id)}"><span class="lk-dot new"></span>
        <div class="lk-dev-main"><b>${esc(p.name)}</b><span class="lk-dev-sub">Not linked yet</span></div>
        <div class="lk-dev-btns"><button class="btn btn-accent" data-connect>Link</button></div></div>`).join("") : "";
      paintDownloads(j);
    }
    function paintDownloads(j) {
      const d = q(".lk-downloads");
      if (d.dataset.busy) return;
      d.innerHTML = `<label class="lk-check"><input type="checkbox" data-nodl ${j.settings.noDownloads ? "checked" : ""}> <span>Don't store downloads on this device</span></label>
        <label class="lk-check"><input type="checkbox" data-hideoff ${j.settings.hideOffline ? "checked" : ""}> <span>Hide titles from devices that are offline</span></label>
        <div class="lk-target"><label for="lkTarget">Save new downloads to</label> <select id="lkTarget"></select></div>
        ${j.activity && j.activity.length ? `<h4>Recent</h4><ul class="lk-activity">${j.activity.slice(0, 6).map((a) => `<li>${esc(a.kind === "sent" ? `Sent “${a.title || "a download"}” to ${a.device}` : a.kind === "add" ? `${a.user} on ${a.device} saved “${a.title || "a download"}” here` : `Refused a download from ${a.user} on ${a.device}`)}</li>`).join("")}</ul>` : ""}`;
      api("targets").then((t) => {
        const sel = d.querySelector("#lkTarget");
        if (!sel) return;
        sel.innerHTML = t.targets.map((x) => `<option value="${esc(x.id)}" ${x.id === t.default ? "selected" : ""}>${esc(x.name)}${x.here ? " (this device)" : ""}${x.free != null ? ` — ${size(x.free)} free` : ""}</option>`).join("") || `<option value="">Nowhere yet</option>`;
        sel.disabled = t.targets.length < 2;
      }).catch(() => {});
    }
    async function refresh() {
      try { paint(await api("status")); } catch (e) { msg(e.message, true); }
    }
    async function paintSharing() {
      const box = q(".lk-sharing");
      let v;
      try { v = await api("sharing"); } catch (e) { box.textContent = e.message; return; }
      const scopes = [["all", "Every linked device", v.all]].concat((st ? st.peers : []).filter((p) => p.status === "active").map((p) => [p.id, "Only " + p.name, v.peers[p.id] || { mode: "all", exclude: [], only: [] }]));
      const opts = v.folders.map((f) => `<option value="${esc(f.id)}">Folder: ${esc(f.title)}</option>`).join("") + v.titles.map((t) => `<option value="${esc(t.id)}">${esc(t.title)}${t.year ? ` (${t.year})` : ""}${t.type === "show" ? " — show" : ""}</option>`).join("");
      box.innerHTML = `<p class="set-sub">Everything on this device is shared with linked devices unless you leave something out. Left-out titles never appear on the other device and can't be played from it.</p>` + scopes.map(([id, label, sc]) => {
        const list = sc.mode === "only" ? sc.only : sc.exclude;
        return `<div class="lk-scope" data-scope="${esc(id)}"><div class="lk-scope-head"><b>${esc(label)}</b>
          <select data-mode aria-label="What to share"><option value="all" ${sc.mode === "all" ? "selected" : ""}>Share everything except…</option><option value="only" ${sc.mode === "only" ? "selected" : ""}>Share only…</option></select></div>
          <ul class="lk-list">${list.map((x) => `<li><span>${esc(x.title)}${x.type === "folder" ? " <em>folder</em>" : x.type === "show" ? " <em>show</em>" : ""}</span><button class="small-btn ghost" data-undo="${esc(x.id)}">${sc.mode === "only" ? "Remove" : "Share again"}</button></li>`).join("") || `<li class="lk-empty">${sc.mode === "only" ? "Nothing picked yet, so nothing is shared." : "Nothing left out."}</li>`}</ul>
          <div class="lk-pick"><select data-pick aria-label="Pick a title or folder"><option value="">${sc.mode === "only" ? "Add a title or folder to share…" : "Leave out a title, show or folder…"}</option>${opts}</select>
          ${list.length || sc.mode === "only" ? `<button class="small-btn ghost" data-reset>Share everything again</button>` : ""}</div></div>`;
      }).join("");
    }
    async function paintHidden() {
      const box = q(".lk-hidden");
      let v;
      try { v = await api("hidden"); } catch (e) { box.textContent = e.message; return; }
      const row = (x, every) => `<li><span>${esc(x.title)}${x.device ? ` <em>${esc(x.device)}</em>` : ""}${every ? " <em>for everyone</em>" : ""}</span><button class="small-btn ghost" data-restore='${esc(JSON.stringify(x.peer ? { peer: x.peer } : { id: x.id }))}' ${every ? "data-every" : ""}>Restore</button></li>`;
      const all = v.mine.map((x) => row(x)).concat(v.everyone.map((x) => row(x, true)));
      box.innerHTML = `<p class="set-sub">Titles from linked devices you've hidden with “Hide from my library”. Nothing is deleted and the other device isn't told.</p>
        <ul class="lk-list">${all.join("") || `<li class="lk-empty">Nothing hidden.</li>`}</ul>${all.length ? `<button class="small-btn ghost" data-restoreall>Restore everything</button>` : ""}`;
    }

    card.addEventListener("click", async (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      const id = b.closest("[data-id]")?.dataset.id;
      const name = b.closest("[data-id]")?.querySelector("b")?.textContent || "that device";
      if (b.dataset.approve !== undefined) { await act(() => api("approve", { id }), `Linked with ${name}.`); reload(); }
      else if (b.dataset.decline !== undefined) await act(() => api("decline", { id }));
      else if (b.dataset.connect !== undefined) { b.disabled = true; await act(() => api("connect", { id }), `Asked ${name}. Open Nimbus there and press Approve.`); }
      else if (b.dataset.unlink !== undefined) {
        if (b.dataset.sure === undefined) { b.dataset.sure = ""; b.textContent = "Really unlink?"; setTimeout(() => { if (b.isConnected) { delete b.dataset.sure; b.textContent = "Unlink"; } }, 4000); return; }
        await act(() => api("remove", { id }), `Unlinked ${name}. Its films and shows are no longer listed here.`); reload();
      }
      else if (b.dataset.hidepeer !== undefined) { await act(() => api("hide", { peer: id }), `Hidden. Restore it under “Hidden from this library”.`); paintHidden(); reload(); }
      else if (b.dataset.showcode !== undefined) showCode();
      else if (b.dataset.undo !== undefined) { await act(() => api("sharing", { scope: b.closest("[data-scope]").dataset.scope, remove: b.dataset.undo })); paintSharing(); }
      else if (b.dataset.reset !== undefined) { await act(() => api("sharing", { scope: b.closest("[data-scope]").dataset.scope, reset: true }), "Sharing everything again."); paintSharing(); }
      else if (b.dataset.restore !== undefined) { await act(() => api("unhide", Object.assign(JSON.parse(b.dataset.restore), b.dataset.every !== undefined ? { everyone: true } : {}))); paintHidden(); reload(); }
      else if (b.dataset.restoreall !== undefined) { await act(async () => { await api("unhide", { all: true }); try { await api("unhide", { all: true, everyone: true }); } catch {} }, "Everything is back."); paintHidden(); reload(); }
    });
    card.addEventListener("change", async (e) => {
      const t = e.target;
      if (t.dataset.nodl !== undefined) await act(() => api("settings", { noDownloads: t.checked }));
      else if (t.dataset.hideoff !== undefined) { await act(() => api("settings", { hideOffline: t.checked })); reload(); }
      else if (t.id === "lkTarget") await act(() => api("settings", { defaultTarget: t.value }), "Saved.");
      else if (t.dataset.mode !== undefined) { await act(() => api("sharing", { scope: t.closest("[data-scope]").dataset.scope, mode: t.value })); paintSharing(); }
      else if (t.dataset.pick !== undefined && t.value) { await act(() => api("sharing", { scope: t.closest("[data-scope]").dataset.scope, add: t.value })); paintSharing(); }
    });
    card.addEventListener("submit", async (e) => {
      const f = e.target.closest("[data-grantform]");
      if (!f) return;
      e.preventDefault();
      const users = f.elements.users.value.split(",").map((x) => x.trim()).filter(Boolean);
      await act(() => api("grant", { id: f.closest("[data-id]").dataset.id, users }), users.length ? `${users.join(", ")} can now save downloads here.` : "Nobody from that device can save downloads here.");
    });
    q(".lk-join").addEventListener("submit", async (e) => {
      e.preventDefault();
      const inp = q("#lkCode"), btn = q(".lk-join button[type=submit]");
      if (!inp.value.trim()) { msg("Type the 6-digit code shown on the other device.", true); inp.focus(); return; }
      btn.disabled = true; msg("Looking for the other device…");
      try { const r = await api("join", { code: inp.value }); inp.value = ""; msg(`Linked with ${r.peer.name}. Its films and shows are joining your library now.`); await refresh(); setTimeout(reload, 1500); }
      catch (err) { msg(err.message, true); }
      btn.disabled = false;
    });
    async function showCode() {
      const box = q(".lk-code");
      try {
        const c = await api("code", {});
        box.hidden = false;
        box.innerHTML = `<div class="lk-code-qr">${c.qr || ""}</div><div class="lk-code-txt"><span>On the other device, open Settings → Devices &amp; sharing → Linked devices and type</span>
          <b class="lk-digits">${esc(c.code)}</b><span class="lk-left"></span>
          <button class="small-btn ghost" type="button" data-copy>Copy link instead</button>${c.openedLan ? `<span class="lk-note">Turned on “home Wi-Fi” access so the other device can reach this one.</span>` : ""}</div>`;
        box.querySelector("[data-copy]").onclick = () => { navigator.clipboard?.writeText(c.link).then(() => say("Link copied. Paste it into the code box on the other device.")).catch(() => {}); };
        clearInterval(codeTimer);
        const tick = () => { const s = Math.max(0, c.expires - Math.floor(Date.now() / 1000)); const l = box.querySelector(".lk-left"); if (l) l.textContent = s ? `Good for ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "Run out. Press the button again for a new code."; if (!s || !box.isConnected) clearInterval(codeTimer); };
        tick(); codeTimer = setInterval(tick, 1000);
      } catch (e) { msg(e.message, true); }
    }
    async function paintSelftest() {
      const box = q(".lk-selftest");
      box.innerHTML = `<p class="set-sub">Checking this device…</p>`;
      let v;
      try { v = await api("selftest"); } catch (e) { box.textContent = e.message; return; }
      box.innerHTML = `<ol>${v.checks.map((c) => `<li class="${c.ok ? "ok" : "bad"}">${c.ok ? "✓" : "✕"} ${esc(c.title)}${c.fix ? `<span class="lk-fix">${esc(c.fix)}</span>` : ""}</li>`).join("")}</ol>
        <p class="set-sub">${v.ok ? "This device looks fine. Run the same check on the other device, or link with a code: it also works when the two can't see each other, if you paste the link shown under the code." : "Fix the lines marked ✕, then check again."}</p>
        <button type="button" class="small-btn ghost" data-recheck>Check again</button>`;
      box.querySelector("[data-recheck]").onclick = (e) => { e.stopPropagation(); paintSelftest(); };
    }
    card.querySelectorAll(".lk-more").forEach((d, i) => d.addEventListener("toggle", () => { if (d.open) [paintSharing, paintHidden, () => st && paintDownloads(st), paintSelftest][i](); }));
    refresh();
    timer = setInterval(() => { if (!card.isConnected) return clearInterval(timer); if (!document.hidden && !card.querySelector("select:focus, input:focus")) refresh(); }, 4000);
  }

  /* ------------------------------------------------------------ title details: chip + ⋯ menu */
  const playable = (t) => (t.versions || t.sources || []).filter((s) => s.video && s.online !== false);
  const useVersion = (t, s) => { Object.assign(t, { video: s.video, videoPath: s.videoPath, subtitles: s.subtitles || [], native: s.native }); (t.versions || []).forEach((v) => (v.selected = v === s)); };
  /* Switch the film that is playing (or about to play) to another copy, at the same position. Used by the web
     player's Quality menu and by the Mac player's Quality tab (through the bridge). */
  function playVersion(titleId, path) {
    const t = typeof getAny === "function" ? getAny(titleId) : null;
    const v = t && (t.versions || []).find((x) => x.videoPath === path);
    if (!v || !v.video || v.online === false) { say("That version isn't reachable right now."); return false; }
    let at;
    try { if (typeof P !== "undefined" && P.video && P.t === t) { if (typeof saveProgress === "function") saveProgress(); at = P.video.currentTime || undefined; } } catch {}
    useVersion(t, v);
    if (typeof openPlayer === "function") openPlayer(t, null, at);
    say(`Playing the ${v.label} version`);
    return true;
  }
  const versionsOf = (t) => (t && t.type === "movie" ? (t.versions || []).filter((v) => v.video && v.online !== false) : []);
  function menuItem(t) {
    const out = [];
    if (String(t.id || "").startsWith("linked:")) out.push(`<button type="button" data-a="hidelinked">${(window.I && I.x) || ""}<span>Hide from my library</span></button>`);
    return out.join("");
  }
  function decorateModal(t, m) {
    m.querySelector(".lk-on")?.remove();
    const sv = t.servers || [];
    if (!sv.length) return;
    const vs = t.type === "movie" ? playable(t) : [];
    const chip = el(`<div class="lk-on">${t.serverOffline ? `<span class="lk-off">Device offline</span>` : ""}
      ${vs.length > 1 ? `<label class="lk-ver" title="Each copy of this film is a version. Pick which one plays."><span>Version</span><select aria-label="Version">${vs.map((v, i) => `<option value="${i}" ${v.selected ? "selected" : ""}>${esc(v.label)}${v.here ? " (this device)" : ""}${v.size ? " · " + size(v.size) : ""}</option>`).join("")}</select></label>`
        : `<span title="Which of your linked devices has this">On ${sv.map((s) => `<b class="${s.online === false ? "off" : ""}">${esc(s.name)}</b>`).join(" · ")}</span>`}</div>`);
    (m.querySelector(".md-actions") || m.querySelector(".md-hero-info"))?.before(chip);
    const sel = chip.querySelector("select");
    if (sel) sel.onchange = () => { const v = vs[+sel.value]; useVersion(t, v); say(`Playing the ${v.label} version`); };
    chip.addEventListener("click", (e) => e.stopPropagation());
  }
  function handle(a, t, btn) {
    if (a === "hidelinked") {
      api("hide", { id: t.id }).then(async () => { if (typeof closeModal === "function") closeModal(); say("Hidden from your library. Restore it from your Account page."); await reload(); }).catch((e) => say(e.message));
      return true;
    }
    if (a !== "playfrom") return false;
    document.querySelector(".lk-pop")?.remove();
    const pop = el(`<div class="lk-pop" role="menu"><h4>Play from</h4>${playable(t).map((s, i) => `<button type="button" role="menuitem" data-i="${i}"><b>${esc(s.name)}</b><span>${[s.server === "local" ? "This device" : "", s.quality, size(s.size)].filter(Boolean).join(" · ")}</span></button>`).join("")}</div>`);
    document.body.append(pop);
    const r = (btn.closest(".md-more-wrap") || btn).getBoundingClientRect();
    pop.style.top = Math.min(innerHeight - pop.offsetHeight - 12, r.bottom + 8) + "px";
    pop.style.left = Math.max(12, Math.min(innerWidth - pop.offsetWidth - 12, r.left)) + "px";
    const close = (e) => { if (!e || !pop.contains(e.target)) { pop.remove(); document.removeEventListener("pointerdown", close, true); document.removeEventListener("keydown", key, true); } };
    const key = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
    setTimeout(() => { document.addEventListener("pointerdown", close, true); document.addEventListener("keydown", key, true); });
    pop.onclick = (e) => {
      const b = e.target.closest("[data-i]");
      if (!b) return;
      const s = playable(t)[+b.dataset.i];
      close();
      useVersion(t, s);
      if (typeof playTitle === "function") playTitle(t);
    };
    pop.querySelector("button")?.focus();
    return true;
  }

  /* ------------------------------------------------------------ "Save to" for downloads (prowlarr.js) */
  let tcache = null;
  async function targets() {
    if (tcache && Date.now() - tcache.at < 20000) return tcache.v;
    try { tcache = { at: Date.now(), v: await api("targets") }; } catch { tcache = { at: Date.now(), v: { targets: [], default: "" } }; }
    return tcache.v;
  }
  /* Resolves "local" (carry on as before), a device id (already sent there -> true), or null (cancelled). */
  async function chooseTarget(btn, payload) {
    const t = await targets();
    const others = t.targets.filter((x) => !x.here);
    if (!others.length) return "local";
    return new Promise((done) => {
      document.querySelector(".lk-pop")?.remove();
      const pop = el(`<div class="lk-pop" role="menu"><h4>Save to</h4>${t.targets.map((x) => `<button type="button" role="menuitem" data-id="${esc(x.id)}" class="${x.id === t.default ? "on" : ""}"><b>${esc(x.name)}</b><span>${[x.here ? "This device" : "Linked device", x.free != null ? size(x.free) + " free" : ""].filter(Boolean).join(" · ")}</span></button>`).join("")}</div>`);
      document.body.append(pop);
      const r = btn.getBoundingClientRect();
      pop.style.top = Math.max(12, Math.min(innerHeight - pop.offsetHeight - 12, r.bottom + 6)) + "px";
      pop.style.left = Math.max(12, Math.min(innerWidth - pop.offsetWidth - 12, r.right - pop.offsetWidth)) + "px";
      let settled = false;
      const finish = (v) => { if (settled) return; settled = true; pop.remove(); document.removeEventListener("pointerdown", out, true); document.removeEventListener("keydown", key, true); done(v); };
      const out = (e) => { if (!pop.contains(e.target)) finish(null); };
      const key = (e) => { if (e.key === "Escape") { e.stopPropagation(); finish(null); } };
      setTimeout(() => { document.addEventListener("pointerdown", out, true); document.addEventListener("keydown", key, true); });
      pop.onclick = async (e) => {
        const b = e.target.closest("[data-id]");
        if (!b) return;
        const id = b.dataset.id;
        if (id === "local") return finish("local");
        b.classList.add("busy");
        try { const res = await api("send", Object.assign({ target: id }, payload)); say(`Sent to ${res.device}`); finish(true); }
        catch (err) { say(err.message || "Couldn't send it there."); finish(null); }
      };
      (pop.querySelector(".on") || pop.querySelector("button"))?.focus();
    });
  }
  /* ------------------------------------------------------------ "Hidden from my library" on the Account page.
     Everyone can hide linked titles from their own view; this is where they get them back (members can't open Settings). */
  async function mountAccount(root) {
    if (!root || !root.isConnected) return;
    let v;
    try { v = await api("hidden"); } catch { return; }
    root.querySelector(".lk-acct")?.remove();
    if (!v || !v.mine || !v.mine.length) return;
    const card = el(`<section class="set-card acct-set lk-acct"><h3>Hidden from my library</h3>
      <p class="hint">Titles from linked devices you've hidden. Nothing was deleted, and the other device isn't told.</p>
      <ul class="lk-list">${v.mine.map((x) => `<li><span>${esc(x.title)}${x.device ? ` <em>${esc(x.device)}</em>` : ""}</span><button type="button" class="small-btn ghost" data-restore='${esc(JSON.stringify(x.peer ? { peer: x.peer } : { id: x.id }))}'>Restore</button></li>`).join("")}</ul>
      ${v.mine.length > 1 ? `<button type="button" class="small-btn ghost" data-restoreall>Restore everything</button>` : ""}</section>`);
    card.addEventListener("click", async (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      b.disabled = true;
      try {
        await api("unhide", b.dataset.restoreall !== undefined ? { all: true } : JSON.parse(b.dataset.restore));
        say(b.dataset.restoreall !== undefined ? "Everything is back." : "Back in your library.");
        await reload();
      } catch (err) { say(err.message || "Couldn't restore that."); }
      mountAccount(root);
    });
    const first = root.querySelector("section.set-card");
    if (first) first.after(card); else root.append(card);
  }
  // (the account screen announces itself just before it is put on the page: wait a tick, or the card is skipped)
  document.addEventListener("nimbus:account-rendered", (e) => { const root = e.detail && e.detail.root; setTimeout(() => mountAccount(root), 0); });

  return { mountSettings, menuItem, decorateModal, handle, chooseTarget, mountAccount, playVersion, versionsOf };
})();
