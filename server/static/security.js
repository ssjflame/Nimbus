/* Account security (server: security.py): two-factor sign-in, recovery codes, "new device signed in" notices and
   where each session connects from. Mounts into Settings; account.js can also call NimbusSecurity.mount(el). */
window.NimbusSecurity = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  async function api(path, body, method) {
    const r = await fetch("/api/" + path, body === undefined && !method ? { cache: "no-store" }
      : { method: method || "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { const e = new Error(j.error || "Couldn't reach Nimbus"); e.data = j; throw e; }
    return j;
  }
  const VIA = { local: "this computer", lan: "home network", tailscale: "Tailscale", internet: "internet" };
  const HOW = { password: "signed in with the password", code: "paired with a code", invite: "joined with an invite", setup: "set up the server" };
  const PLAT = { android: "Android", androidtv: "Android TV", ios: "iPhone", mac: "Mac", windows: "Windows", linux: "Linux", web: "Browser", server: "Server", unknown: "Device" };
  const plat = (p) => PLAT[p] || (p ? p[0].toUpperCase() + p.slice(1) : "Device");
  function ago(t) {
    const s = Math.max(0, Date.now() / 1000 - t);
    if (s < 90) return "just now";
    if (s < 3600) return Math.round(s / 60) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    return new Date(t * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  }

  /* ------------------------------------------------------------ Settings card */
  async function mount(host) {
    if (!host || host.querySelector("#securitySettings")) return;
    let state;
    try { state = await api("auth/state"); } catch (e) { return; }
    if (!state.setup || !state.signedIn) return;          // no accounts yet: nothing to secure
    // The Account screen's Devices card is the one list of signed-in devices; only show ours when it isn't there.
    const oneList = !!window.NimbusAccount?.enabled?.();
    const card = el(`<section class="set-card sec-card" id="securitySettings">
      <h3>Sign-in security <span class="sec-chip"></span></h3>
      <p class="set-sub">Extra protection for <b>${esc(state.user.name)}</b>’s account. Devices you’ve already connected stay signed in.</p>
      <div class="sec-2fa"></div>
      ${oneList ? "" : `<h4 class="sec-h">Where you’re signed in</h4>
      <div class="sec-list sec-devices"></div>`}
      <h4 class="sec-h">Recent sign-ins</h4>
      <div class="sec-list sec-notices"></div>
      <p class="set-sub sec-msg" role="status"></p>
    </section>`);
    host.append(card);
    const q = (s) => card.querySelector(s);
    const say = (t, bad) => { q(".sec-msg").textContent = t || ""; q(".sec-msg").classList.toggle("sec-bad", !!bad); };

    function paint2fa(j) {
      q(".sec-chip").innerHTML = j.enabled ? `<span class="chip-ok">● two-factor on</span>` : `<span class="chip-na">two-factor off</span>`;
      const box = q(".sec-2fa");
      box.innerHTML = j.enabled
        ? `<p class="sec-line">Signing in with your password also asks for a 6-digit code from your authenticator app.
             <span class="sec-dim">${j.recoveryLeft} recovery code${j.recoveryLeft === 1 ? "" : "s"} left.</span></p>
           <div class="sec-btns"><button class="small-btn ghost" type="button" data-a="recovery">New recovery codes</button>
             <button class="small-btn ghost" type="button" data-a="off">Turn off</button></div>`
        : `<p class="sec-line">Add a second step when signing in with your password: a 6-digit code from an authenticator app
             (Google Authenticator, 1Password, Aegis…). Recommended if this server is reachable from the internet.</p>
           <div class="sec-btns"><button class="btn btn-accent" type="button" data-a="on">Turn on two-factor</button></div>`;
      if (j.canRequire) box.append(el(`<label class="rem-check sec-policy"><input type="checkbox" ${j.requireInternet ? "checked" : ""}>
        <span>Require two-factor for everyone who signs in from the internet <em class="sec-dim">(pairing with a code still works)</em></span></label>`));
      const pol = box.querySelector(".sec-policy input");
      if (pol) pol.onchange = async () => { try { paint2fa(await api("auth/2fa/policy", { requireInternet: pol.checked })); say("Saved."); } catch (e) { say(e.message, true); pol.checked = !pol.checked; } };
      box.querySelectorAll("[data-a]").forEach((b) => { b.onclick = () => ({ on: enrol, off: turnOff, recovery: newCodes }[b.dataset.a])(); });
    }
    function withPassword(title, text, cta, fn) {
      const d = sheet(`<h3>${esc(title)}</h3><p class="set-sub">${esc(text)}</p>
        <form autocomplete="off"><div class="field"><label for="secPw">Your Nimbus password</label>
          <input id="secPw" type="password" autocomplete="current-password" required></div>
          <p class="sec-err" role="alert"></p>
          <div class="sec-btns"><button class="btn btn-accent" type="submit">${esc(cta)}</button><button class="small-btn ghost" type="button" data-x>Cancel</button></div></form>`);
      const pw = d.box.querySelector("#secPw"), err = d.box.querySelector(".sec-err");
      pw.focus();
      d.box.querySelector("form").onsubmit = async (e) => {
        e.preventDefault();
        err.textContent = "";
        try { await fn(pw.value, d); } catch (ex) { if (err.isConnected) { err.textContent = ex.message; pw.select(); } }
      };
    }
    function showCodes(d, codes, done) {
      d.box.innerHTML = `<h3>Save your recovery codes</h3>
        <p class="set-sub">If you lose your phone, each of these signs you in once instead of the 6-digit code. Keep them somewhere safe: they won’t be shown again.</p>
        <div class="sec-codes">${codes.map((c) => `<code>${esc(c)}</code>`).join("")}</div>
        <div class="sec-btns"><button class="small-btn ghost" type="button" data-copy>Copy</button><button class="btn btn-accent" type="button" data-done>I’ve saved them</button></div>`;
      d.box.querySelector("[data-copy]").onclick = (e) => { navigator.clipboard?.writeText(codes.join("\n")); e.target.textContent = "Copied"; };
      d.box.querySelector("[data-done]").onclick = () => { d.close(); done && done(); };
    }
    const enrol = () => withPassword("Turn on two-factor sign-in", "First, confirm it’s you.", "Continue", async (pw, d) => {
      const b = await api("auth/2fa/begin", { password: pw });
      d.box.innerHTML = `<h3>Scan with your authenticator app</h3>
        <div class="sec-enrol"><div class="sec-qr">${b.qrSvg}</div>
          <div><p class="set-sub">Can’t scan? Enter this key by hand:</p><code class="sec-key">${esc(b.secretPretty)}</code>
            <form autocomplete="off"><div class="field"><label for="secCode">6-digit code from the app</label>
              <input id="secCode" inputmode="numeric" pattern="[0-9 ]*" maxlength="7" autocomplete="one-time-code" placeholder="123 456" required></div>
              <p class="sec-err" role="alert"></p>
              <div class="sec-btns"><button class="btn btn-accent" type="submit">Turn on</button><button class="small-btn ghost" type="button" data-x>Cancel</button></div></form></div></div>`;
      d.box.querySelector("[data-x]").onclick = d.close;
      const inp = d.box.querySelector("#secCode"); inp.focus();
      d.box.querySelector("form").onsubmit = async (e) => {
        e.preventDefault();
        try { const r = await api("auth/2fa/enable", { code: inp.value }); paint2fa(r); showCodes(d, r.recoveryCodes, () => say("Two-factor sign-in is on.")); }
        catch (err) { d.box.querySelector(".sec-err").textContent = err.message; inp.select(); }
      };
    });
    const turnOff = () => withPassword("Turn off two-factor sign-in", "Your password alone will be enough to sign in again.", "Turn off",
      async (pw, d) => { paint2fa(await api("auth/2fa/disable", { password: pw })); d.close(); say("Two-factor sign-in is off."); });
    const newCodes = () => withPassword("New recovery codes", "Your old recovery codes stop working.", "Make new codes",
      async (pw, d) => { const r = await api("auth/2fa/recovery", { password: pw }); paint2fa(r); showCodes(d, r.recoveryCodes); });

    async function revoke(id, name) {
      if (!confirm(`Sign ${name} out of Nimbus? It will need to pair or sign in again.`)) return;
      try { await api("devices/" + encodeURIComponent(id), undefined, "DELETE"); say(name + " was signed out."); lists(); window.NimbusAccount?.refresh?.(); } catch (e) { say(e.message, true); }
    }
    async function lists() {
      try {
        const dj = await api("devices"); const devs = Array.isArray(dj) ? dj : (dj.devices || []);
        if (q(".sec-devices")) q(".sec-devices").innerHTML = devs.length ? devs.sort((a, b) => (b.lastSeen || 0) - (a.lastSeen || 0)).map((d) => `<div class="sec-row">
            <div><b>${esc(d.name)}</b>${d.current ? ` <span class="chip-ok">this device</span>` : ""}<span class="sec-dim">${esc(plat(d.platform))} · active ${ago(d.lastSeen || d.created || 0)}</span></div>
            <div class="sec-where">${d.via ? `<span class="sec-via sec-via-${esc(d.via)}">${esc(VIA[d.via] || d.via)}</span>` : ""}${d.lastIp ? `<code>${esc(d.lastIp)}</code>` : ""}</div>
            ${d.current ? "<span></span>" : `<button class="small-btn ghost" type="button" data-rev="${esc(d.id)}" data-name="${esc(d.name)}">Sign out</button>`}</div>`).join("")
          : `<p class="set-sub">No other devices yet.</p>`;
        const nj = await api("auth/notices");
        q(".sec-notices").innerHTML = nj.notices.length ? nj.notices.slice(0, 12).map((n) => `<div class="sec-row${n.new ? " sec-new" : ""}">
            <div><b>${esc(n.name || "Device")}</b>${n.thisDevice ? ` <span class="chip-ok">this device</span>` : ""}<span class="sec-dim">${esc(plat(n.platform))} · ${esc(HOW[n.how] || "signed in")} · ${ago(n.t)}</span></div>
            <div class="sec-where"><span class="sec-via sec-via-${esc(n.via)}">${esc(VIA[n.via] || n.via || "")}</span>${n.ip ? `<code>${esc(n.ip)}</code>` : ""}</div>
            ${n.active && !n.thisDevice ? `<button class="small-btn ghost" type="button" data-rev="${esc(n.device)}" data-name="${esc(n.name || "that device")}">Not you? Sign it out</button>` : `<span class="sec-dim">${n.active ? "" : "signed out"}</span>`}</div>`).join("")
          : `<p class="set-sub">Nothing yet. New sign-ins to your account show up here and on your other devices.</p>`;
        card.querySelectorAll("[data-rev]").forEach((b) => { b.onclick = () => revoke(b.dataset.rev, b.dataset.name); });
        if (nj.unseen) api("auth/notices/seen", {}).catch(() => {});
      } catch (e) { say(e.message, true); }
    }
    api("auth/2fa").then(paint2fa).catch((e) => say(e.message, true));
    lists();
  }
  function sheet(html, onCancel) {
    const wrap = el(`<div class="sec-sheet" role="dialog" aria-modal="true"><div class="sec-box">${html}</div></div>`);
    const close = () => { wrap.remove(); document.removeEventListener("keydown", key, true); };
    const cancel = () => { close(); onCancel && onCancel(); };
    const key = (e) => { if (e.key === "Escape") { e.stopPropagation(); cancel(); } };
    document.addEventListener("keydown", key, true);
    wrap.addEventListener("mousedown", (e) => { if (e.target === wrap) cancel(); });
    document.body.append(wrap);
    const x = wrap.querySelector("[data-x]"); if (x) x.onclick = cancel;
    return { box: wrap.querySelector(".sec-box"), close };
  }
  const mountSettings = (body) => { if (body) mount(document.getElementById("accountSecurity") || body); };

  /* ------------------------------------------------------------ "new sign-in" toast on your other devices */
  let shown = new Set(), timer = null;
  async function checkNotices() {
    let j;
    try { j = await api("auth/notices"); } catch (e) { return; }      // not signed in / no accounts: stay quiet
    const fresh = (j.notices || []).filter((n) => n.new && !shown.has(n.id));
    if (!fresh.length || document.querySelector(".sec-toast")) return;
    const n = fresh[0]; fresh.forEach((x) => shown.add(x.id));
    const more = fresh.length > 1 ? ` (+${fresh.length - 1} more)` : "";
    const t = el(`<div class="sec-toast" role="alert"><div><b>New sign-in to your account${more}</b>
      <span>${esc(n.name || "A device")} · ${esc(plat(n.platform))} · ${esc(VIA[n.via] || n.via || "")}${n.ip ? " · " + esc(n.ip) : ""} · ${ago(n.t)}</span></div>
      <button class="small-btn" type="button" data-rev>Not me — sign it out</button><button class="small-btn ghost" type="button" data-ok>It was me</button></div>`);
    const done = () => { t.remove(); api("auth/notices/seen", { ids: fresh.map((x) => x.id) }).catch(() => {}); };
    t.querySelector("[data-ok]").onclick = done;
    t.querySelector("[data-rev]").onclick = async () => {
      try { await api("devices/" + encodeURIComponent(n.device), undefined, "DELETE"); t.querySelector("span").textContent = "Signed out. If that wasn’t you, change your password too."; t.querySelector("[data-rev]").remove(); t.querySelector("[data-ok]").textContent = "OK"; }
      catch (e) { t.querySelector("span").textContent = e.message; }
    };
    document.body.append(t);
    // Goes away on its own (the sign-in stays under Settings → Sign-in security, still marked new); waits while you're on it.
    let left = 20;
    const tick = setInterval(() => {
      if (!t.isConnected) return clearInterval(tick);
      if (t.matches(":hover") || t.contains(document.activeElement)) return;
      if (--left <= 0) { clearInterval(tick); t.classList.add("leaving"); setTimeout(() => t.remove(), 260); }
    }, 1000);
  }
  function watch() {
    if (timer) return;
    setTimeout(checkNotices, 4000);
    timer = setInterval(() => { if (!document.hidden) checkNotices(); }, 60000);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", watch); else watch();
  return { mount, mountSettings, checkNotices };
})();
