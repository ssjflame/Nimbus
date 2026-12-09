"use strict";
/* Profile PINs in the page: the number pad shown when a profile with a PIN is opened, "set a PIN first" for the
   owner's and admins' profiles on a shared device, the PIN section in the profile editor, and the "profiles need a
   PIN" switch with its warning. The server decides everything (limits.py, /api/limits/*); this file only asks.
   Loaded after parental.js: it wraps NimbusParental.enter, which selectProfile() calls.
   Every request from the page carries "X-Nimbus-Caps: pins", which tells the server this client knows the flow. */
(() => {
  if (window._nimbusCaps) return;
  window._nimbusCaps = true;
  const real = window.fetch.bind(window);
  window.fetch = (input, init) => {
    try {
      const url = typeof input === "string" ? input : (input && input.url) || "";
      if (typeof input === "string" && (url.startsWith("/") && !url.startsWith("//"))) {
        init = Object.assign({}, init);
        const hd = new Headers(init.headers || {});
        if (!hd.has("X-Nimbus-Caps")) hd.set("X-Nimbus-Caps", "pins");
        init.headers = hd;
      }
    } catch {}
    const p = real(input, init);
    const url = typeof input === "string" ? input : "";
    if (!url.startsWith("/api/") || url.startsWith("/api/limits/") || url.startsWith("/api/auth/")) return p;
    /* Any endpoint can answer 403 {pin: "required"} once the 12-hour unlock has run out: ask again, then retry once. */
    return p.then(async (r) => {
      if (r.status !== 403 || !window.NimbusPin) return r;
      let j = null; try { j = await r.clone().json(); } catch {}
      if (!j || (j.pin !== "required" && j.pin !== "setup-required")) return r;
      const ok = await window.NimbusPin.reopen();
      return ok ? real(input, init) : r;
    });
  };
})();
window.NimbusPin = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const say = (m) => (typeof window.toast === "function" ? window.toast(m) : null);
  const A = () => window.NimbusAccount || {};
  const auth = () => (A().state && A().state()) || {};
  async function api(method, path, body) {
    try {
      const r = await fetch(path, { method, cache: "no-store", headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined });
      let j = {}; try { j = await r.json(); } catch {}
      return { ok: r.ok, status: r.status, j: j || {} };
    } catch { return { ok: false, status: 0, j: { error: "Can't reach the server. Check your connection and try again." } }; }
  }
  const BACK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 5H9l-6 7 6 7h12a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1z"/><path d="m17 9-6 6M11 9l6 6"/></svg>`;
  const LOCK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2.2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>`;

  /* The number pad. opts: {title, sub, check?: async (pin) => true | "error text", min: 4, max: 8, confirm?: bool}
     Resolves the PIN (after check passes) or null when closed. With confirm, the PIN is typed twice. */
  function pad(opts) {
    return new Promise((resolve) => {
      document.querySelector(".pin-wrap")?.remove();
      const min = opts.min || 4, max = opts.max || 8;
      const w = el(`<div class="pin-wrap" role="dialog" aria-modal="true" aria-label="${esc(opts.title)}"><div class="pin-card">
        <div class="pin-ic">${LOCK}</div><h3>${esc(opts.title)}</h3><p class="pin-sub">${esc(opts.sub || "")}</p>
        <div class="pin-dots" aria-hidden="true"></div><p class="pin-err" role="alert"></p>
        <div class="pin-keys">${[1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => `<button type="button" data-k="${n}">${n}</button>`).join("")}
          <button type="button" class="pin-quiet" data-k="cancel">Cancel</button><button type="button" data-k="0">0</button>
          <button type="button" class="pin-quiet" data-k="back" aria-label="Delete">${BACK}</button></div>
        <button type="button" class="acct-primary pin-ok" disabled>${esc(opts.button || "Continue")}</button>
        ${opts.forgot ? `<button type="button" class="pin-forgot">${esc(opts.forgot)}</button>` : ""}</div></div>`);
      let val = "", first = null, busy = false, done = false;
      const dots = w.querySelector(".pin-dots"), err = w.querySelector(".pin-err"), ok = w.querySelector(".pin-ok"), sub = w.querySelector(".pin-sub");
      const paint = () => {
        dots.innerHTML = Array.from({ length: Math.max(min, val.length) }, (_, i) => `<i class="${i < val.length ? "on" : ""}"></i>`).join("");
        ok.disabled = busy || val.length < min;
      };
      const finish = (v) => { if (done) return; done = true; document.removeEventListener("keydown", key, true); w.classList.add("out"); setTimeout(() => w.remove(), 160); resolve(v); };
      const fail = (msg) => { err.textContent = msg; val = ""; paint(); const c = w.querySelector(".pin-card"); c.classList.remove("shake"); void c.offsetWidth; c.classList.add("shake"); };
      const submit = async () => {
        if (busy || val.length < min) return;
        if (opts.confirm && first === null) { first = val; val = ""; err.textContent = ""; sub.textContent = "Type it once more to be sure."; paint(); return; }
        if (opts.confirm && first !== val) { first = null; sub.textContent = opts.sub || ""; fail("Those two didn't match. Start again."); return; }
        if (!opts.check) return finish(val);
        busy = true; paint();
        const r = await opts.check(val);
        busy = false;
        if (r === true) return finish(val);
        if (r === null) return finish(null);
        first = null; fail(typeof r === "string" ? r : "That PIN isn't right");
      };
      const press = (k) => {
        if (busy) return;
        if (k === "cancel") return finish(null);
        if (k === "back") { val = val.slice(0, -1); err.textContent = ""; return paint(); }
        if (val.length >= max) return;
        val += k; err.textContent = ""; paint();
      };
      const key = (e) => {
        if (!document.body.contains(w)) return;
        e.stopPropagation();
        if (/^\d$/.test(e.key)) { e.preventDefault(); press(e.key); }
        else if (e.key === "Backspace") { e.preventDefault(); press("back"); }
        else if (e.key === "Enter") { e.preventDefault(); submit(); }
        else if (e.key === "Escape") { e.preventDefault(); finish(null); }
      };
      w.addEventListener("click", (e) => { const b = e.target.closest("[data-k]"); if (b) press(b.dataset.k); });
      ok.onclick = submit;
      w.querySelector(".pin-forgot")?.addEventListener("click", () => { finish(null); opts.onForgot && opts.onForgot(); });
      document.addEventListener("keydown", key, true);
      document.body.append(w);
      paint();
    });
  }

  // ---- opening a profile (POST /api/limits/open)
  const refusal = (r) => (r.status === 429 ? (r.j.error || "Too many wrong PINs. Try again in a few minutes.")
    : r.j.pin === "wrong" ? `That PIN isn't right${typeof r.j.triesLeft === "number" ? ` (${r.j.triesLeft} ${r.j.triesLeft === 1 ? "try" : "tries"} left)` : ""}` : r.j.error || "That PIN isn't right");
  const LIMIT_WORDS = { profile: "This device isn't allowed to use that profile. The owner or an admin can change that.", kids: "This is a Kids device, so only Kids profiles open here." };
  let STATE = null;
  async function state(fresh) {
    if (STATE && !fresh) return STATE;
    const r = await api("GET", "/api/limits/state");
    STATE = r.ok ? r.j : null;
    return STATE;
  }
  const info = (st, id) => ((st && st.profiles) || []).find((x) => x.id === id) || null;
  const openHere = (p, pin) => api("POST", "/api/limits/open", pin ? { profile: p.id, pin } : { profile: p.id });

  /* "Set a PIN first": the account password proves it's you (not needed on the computer that runs Nimbus). */
  async function setupPin(p) {
    const local = !!auth().local;
    let password;
    if (!local) {
      password = await askPassword(`Set a PIN for ${p.name}`, `<b>${esc(p.name)}</b> can change this server, so it needs a PIN before it opens on a device that isn't marked as your own. First, your account password.`, "Continue");
      if (!password) return false;
    }
    let done = false;
    await pad({
      title: `Set a PIN for ${p.name}`, button: "Set PIN", confirm: true, sub: "4 to 8 digits. You'll type it whenever this profile is opened on a shared device.",
      check: async (v) => {
        const r = await api("POST", "/api/limits/pin", { profile: p.id, pin: v, password });
        if (r.ok) { done = true; return true; }
        return r.j.error || "Couldn't save the PIN.";
      },
    });
    if (done) { STATE = null; say("PIN saved"); }
    return done;
  }

  /* true = the profile is open on this device; false = stay where you are; undefined = this server has no profile PINs. */
  async function open(p) {
    if (!p || !p.id) return undefined;
    const first = await openHere(p);
    if (first.ok) return true;
    if (first.status === 404 || first.status === 0 || first.status === 401) return undefined;
    if (first.status === 429) { say(refusal(first)); return false; }
    if (first.j.limit) { say(LIMIT_WORDS[first.j.limit] || first.j.error || "This device can't open that profile."); return false; }
    if (first.j.pin === "setup-required") return setupPin(p);
    if (first.j.pin !== "required" && first.j.pin !== "wrong") return undefined;
    let entered = false;
    await pad({
      title: `${p.name}'s PIN`, sub: "Enter the PIN to open this profile.", button: "Open",
      forgot: auth().user ? "Forgot the PIN?" : "", onForgot: () => forgot(p),
      check: async (v) => {
        const r = await openHere(p, v);
        if (r.ok) { entered = true; return true; }
        if (r.j.limit) { say(LIMIT_WORDS[r.j.limit] || r.j.error); return null; }
        return refusal(r);
      },
    });
    return entered;
  }

  function askPassword(title, html, button) {
    return new Promise((resolve) => {
      const w = dialog(title, `<form class="pin-form" novalidate><p class="ppl-note">${html}</p>
        <label class="acct-field"><span>Account password</span><div class="acct-pw"><input name="password" type="password" autocomplete="current-password" maxlength="256" autofocus></div></label>
        <div class="ppl-foot"><button type="button" class="acct-ghost" data-a="cancel">Cancel</button><button type="submit" class="acct-primary">${esc(button || "Continue")}</button></div></form>`);
      let v = null;
      w._onclose = () => resolve(v);
      w.querySelector('[data-a="cancel"]').onclick = w.close;
      w.querySelector("form").addEventListener("submit", (e) => { e.preventDefault(); const x = e.target.password.value; if (!x) return; v = x; w.close(); });
    });
  }

  function forgot(p) {
    const w = dialog("Forgot the PIN?", `<form class="pin-form" novalidate>
      <p class="ppl-note">Enter your account password to remove the PIN from <b>${esc(p.name)}</b>. You can set a new one afterwards in the profile's settings.
        If this isn't your account, ask the server's owner or an admin to reset it.</p>
      <label class="acct-field"><span>Account password</span><div class="acct-pw"><input name="password" type="password" autocomplete="current-password" maxlength="256" autofocus></div></label>
      <p class="acct-err" hidden></p>
      <div class="ppl-foot"><button type="button" class="acct-ghost" data-a="cancel">Cancel</button><button type="submit" class="acct-primary">Remove the PIN</button></div></form>`);
    const f = w.querySelector("form"), err = w.querySelector(".acct-err");
    w.querySelector('[data-a="cancel"]').onclick = w.close;
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const r = await api("POST", "/api/limits/pin/reset", { profile: p.id, password: f.password.value });
      if (!r.ok) { err.textContent = r.j.pin === "required-for-admins" ? "Your profiles must keep a PIN while the PIN rule is on. Set a new one instead." : r.j.error || "That password isn't right."; err.hidden = false; return; }
      STATE = null; w.close(); say(`${p.name} no longer has a PIN`);
    });
  }

  // ---- small dialog (same look as account.js's)
  function dialog(title, bodyHTML, wide) {
    const w = el(`<div class="acct-dlg-wrap ppl-dlg"><div class="acct-dlg${wide ? " wide" : ""}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <div class="acct-dlg-head"><h3>${esc(title)}</h3><button type="button" class="acct-x" aria-label="Close"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6 6 18"/></svg></button></div>
      <div class="acct-dlg-body">${bodyHTML}</div></div></div>`);
    const close = () => { if (!document.body.contains(w)) return; w._onclose && w._onclose(); document.removeEventListener("keydown", key, true); w.remove(); };
    const key = (e) => { if (e.key === "Escape" && [...document.querySelectorAll(".ppl-dlg, .pin-wrap, .pin-risk")].pop() === w) { e.stopPropagation(); e.preventDefault(); close(); } };
    document.addEventListener("keydown", key, true);
    w.addEventListener("mousedown", (e) => { if (e.target === w) close(); });
    w.querySelector(".acct-x").onclick = close;
    document.body.append(w);
    setTimeout(() => w.querySelector("[autofocus]")?.focus(), 60);
    w.close = close;
    return w;
  }

  // ---- profile editor: the PIN section
  document.addEventListener("nimbus:profile-editor", async (e) => {
    const { root, profile: p } = e.detail || {};
    if (!root || !p || !p.id || root.querySelector(".pin-edit")) return;
    const host = root.querySelector(".ed-btns");
    if (!host) return;
    const box = el(`<div class="pin-edit"><div class="pin-edit-ic">${LOCK}</div><div class="pin-edit-txt"><b>Profile PIN</b><span></span></div><div class="pin-edit-btns"></div></div>`);
    host.before(box);
    const st = await state(true);
    if (!st || st.pins === false) { box.remove(); return; }  // a server without profile PINs, or PINs switched off
    let me = info(st, p.id) || { hasPin: false, needsSetup: false };
    const mustKeep = () => !!(me.needsSetup || (me.hasPin && st.settings && st.settings.requirePinForAdmins && (auth().user || {}).role !== "member" && auth().user));
    const paint = () => {
      box.querySelector("span").textContent = me.hasPin ? "Asked for whenever this profile is opened on a device that isn't marked as your own."
        : me.needsSetup ? "This profile needs a PIN before it can be opened on shared devices." : "Optional. Stops other people on your devices opening this profile.";
      box.querySelector(".pin-edit-btns").innerHTML = me.hasPin ? `<button type="button" class="pill-btn" data-p="change">Change</button><button type="button" class="pill-btn" data-p="remove">Remove</button>`
        : `<button type="button" class="pill-btn" data-p="set">Set a PIN</button>`;
    };
    const refresh = async () => { const s2 = await state(true); me = info(s2, p.id) || me; paint(); };
    box.addEventListener("click", async (ev) => {
      const what = ev.target.closest("[data-p]")?.dataset.p;
      if (!what) return;
      ev.stopPropagation();
      let currentPin, password;
      if (me.hasPin) { currentPin = await pad({ title: `${p.name}'s current PIN`, sub: "Enter the PIN this profile has now.", button: "Continue", forgot: auth().user ? "Forgot the PIN?" : "", onForgot: () => forgot(p) }); if (!currentPin) return; }
      else if (!auth().local && auth().user) { password = await askPassword("Set a PIN", `Your account password, so only you can put a PIN on <b>${esc(p.name)}</b>.`); if (!password) return; }
      if (what === "remove") {
        const r = await api("POST", "/api/limits/pin", { profile: p.id, pin: "", currentPin });
        if (!r.ok) return say(r.j.pin === "required-for-admins" ? "Owner and admin profiles keep a PIN while the PIN rule is on. Turn the rule off under Account first." : r.j.pin === "wrong" ? "That PIN isn't right." : r.j.error || "Couldn't remove the PIN.");
        await refresh(); return say("PIN removed");
      }
      let saved = false;
      await pad({
        title: me.hasPin ? "New PIN" : `Set a PIN for ${p.name}`, sub: "4 to 8 digits. You'll need it to open this profile.", button: "Save PIN", confirm: true,
        check: async (v) => { const r = await api("POST", "/api/limits/pin", { profile: p.id, pin: v, currentPin, password }); if (r.ok) { saved = true; return true; } return r.j.pin === "wrong" ? "The current PIN wasn't right. Start again." : r.j.error || "Couldn't save the PIN."; },
      });
      if (saved) { await refresh(); say("PIN saved"); }
    });
    void mustKeep;
    paint();
  });

  // ---- "Profiles need a PIN" (owner and admins): on by default; off only behind a clear warning + password
  function riskScreen(onDone) {
    document.querySelector(".pin-risk")?.remove();
    const local = !!auth().local;
    const w = el(`<div class="pin-risk" role="alertdialog" aria-modal="true" aria-label="Turn off profile PINs"><div class="pin-risk-card">
      <div class="pin-risk-ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3 2.5 20h19L12 3z"/><path d="M12 10v4.5M12 17.5v.1"/></svg></div>
      <h2>This is a highly risky idea</h2>
      <p>Your profiles can change this server. Without a PIN, <b>anyone holding one of your devices</b> — a shared TV, a tablet on the sofa, a phone you lend — can:</p>
      <ul><li>open your profile and see everything you've watched</li><li>add to, edit and delete from the library</li>
        <li>change server settings and who is allowed in</li><li>switch off parental controls for other people</li></ul>
      <p class="pin-risk-tip">A safer choice: keep PINs on and mark your own phone or laptop as a <b>personal device</b>, so only shared devices ask.</p>
      <form novalidate>
        ${local ? "" : `<label class="acct-field"><span>Your account password</span><div class="acct-pw"><input name="password" type="password" autocomplete="current-password" maxlength="256"></div></label>`}
        <label class="pin-risk-check"><input type="checkbox" name="sure"> I understand the risk</label>
        <p class="acct-err" hidden></p>
        <div class="pin-risk-foot"><button type="button" class="acct-primary" data-a="keep" autofocus>Keep PINs on</button><button type="submit" class="pin-risk-off" disabled>Turn off anyway</button></div>
      </form></div></div>`);
    const f = w.querySelector("form"), err = w.querySelector(".acct-err"), off = w.querySelector(".pin-risk-off");
    const close = (v) => { document.removeEventListener("keydown", key, true); w.remove(); onDone(v); };
    const key = (e) => { if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(false); } };
    document.addEventListener("keydown", key, true);
    f.sure.onchange = () => { off.disabled = !f.sure.checked; };
    w.querySelector('[data-a="keep"]').onclick = () => close(false);
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      off.disabled = true;
      const r = await api("POST", "/api/limits/settings", { requirePinForAdmins: false, iUnderstand: true, password: f.password ? f.password.value : undefined });
      off.disabled = !f.sure.checked;
      if (!r.ok) { err.textContent = f.password && !f.password.value ? "Enter your account password to turn this off." : r.status === 401 || /password/i.test(r.j.error || "") ? "That password isn't right." : r.j.error || "Couldn't change that."; err.hidden = false; return; }
      close(true);
    });
    document.body.append(w);
    setTimeout(() => w.querySelector("[autofocus]")?.focus(), 50);
  }

  /* The switch itself, for the Account page (people.js mounts it). Owner and admins: their profiles need a PIN. */
  function requirementRow() {
    const row = el(`<label class="ppl-opt pin-req"><div><b>Owner and admin profiles need a PIN</b><span>Asked on every device that isn't marked as that person's own. Recommended.</span></div>
      <span class="acct-switch"><input type="checkbox" checked disabled><i></i></span></label>`);
    const box = row.querySelector("input");
    state(true).then((st) => { if (st && st.pins === false) row.remove(); });   // PINs switched off on this server
    api("GET", "/api/limits/settings").then((r) => { if (!r.ok) { row.remove(); return; } box.checked = r.j.requirePinForAdmins !== false; box.disabled = false; });
    box.addEventListener("change", async () => {
      if (box.checked) {
        const r = await api("POST", "/api/limits/settings", { requirePinForAdmins: true });
        if (!r.ok) { box.checked = false; return say(r.j.error || "Couldn't change that."); }
        STATE = null; return say("Owner and admin profiles ask for a PIN again");
      }
      box.checked = true;   // stays on until the warning is confirmed
      riskScreen((offNow) => { if (offNow) { box.checked = false; STATE = null; say("Profile PINs are no longer required"); } });
    });
    return row;
  }

  /* "This is my personal device": profiles open here without a PIN. Only from a device already trusted, or the server itself. */
  async function trust(deviceId, on) {
    const r = await api("POST", "/api/limits/trust", deviceId ? { device: deviceId, trusted: !!on } : { trusted: !!on });
    if (!r.ok) say(r.j.trust === "untrusted" ? "Do this from a device you've already marked as your own, or on the computer that runs Nimbus." : r.j.error || "Couldn't change that.");
    else STATE = null;
    return r.ok;
  }

  /* The profile in use needs its PIN again. One prompt at a time, however many requests were refused. */
  let reopening = null;
  function reopen() {
    if (reopening) return reopening;
    reopening = (async () => {
      const st = await state(true);
      const cur = st && info(st, st.current);
      if (!cur) return false;
      return (await open(cur)) === true;
    })().finally(() => { setTimeout(() => { reopening = null; }, 400); });
    return reopening;
  }

  // ---- hook into selectProfile() through parental.js
  function wrap() {
    const P = window.NimbusParental;
    if (!P || P._pinWrapped) return;
    const inner = P.enter;
    P.enter = async (p) => {
      let r;
      try { r = await open(p); } catch { r = undefined; }
      if (r === false) return false;
      return inner(p);   // also records whether the device is now locked to this profile
    };
    P._pinWrapped = true;
  }
  wrap();
  document.addEventListener("DOMContentLoaded", wrap);

  /* "Are you sure?" for actions that can't be undone in one click: resolves true / false */
  function sure(title, text, button) {
    return new Promise((resolve) => {
      const w = dialog(title, `<p class="ppl-note">${esc(text)}</p>
        <div class="ppl-foot"><button type="button" class="acct-ghost" data-a="cancel">Cancel</button><button type="button" class="acct-primary" data-a="ok" autofocus>${esc(button || "OK")}</button></div>`);
      let v = false;
      w._onclose = () => resolve(v);
      w.querySelector('[data-a="cancel"]').onclick = w.close;
      w.querySelector('[data-a="ok"]').onclick = () => { v = true; w.close(); };
    });
  }
  return { pad, open, reopen, dialog, requirementRow, riskScreen, trust, state, askPassword, sure, _api: api };
})();
