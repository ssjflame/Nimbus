/* =====================================================================
   Nimbus accounts — first-run welcome, sign-in, device pairing, Settings → Account / Devices / People.
   The server IS the account system (no central service). Talks to /api/auth/*, /api/pair/*, /api/devices,
   /api/users. On a server without those endpoints this whole module stays inert.
   Loaded before app.js; app.js awaits NimbusAccount.gate() at boot.                                        */
(() => {
  "use strict";
  const LS_TOKEN = "nimbus.token", LS_CARD = "nimbus.acctCardDismissed";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const h = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const ls = { get: (k) => { try { return localStorage.getItem(k); } catch { return null; } },
               set: (k, v) => { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch {} } };
  const bridge = () => window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.nimbus;
  const say = (m) => { if (typeof window.toast === "function") window.toast(m); };

  let AUTH = null;        // last /api/auth/state answer
  let ENABLED = false;    // server has the accounts API
  let expiredShown = false;

  /* ------------------------------------------------------------ token + fetch
     Browsers get a cookie; the header covers API calls and the cookie covers <video>/<img> requests. */
  const getToken = () => ls.get(LS_TOKEN) || "";
  function setToken(t) {
    ls.set(LS_TOKEN, t || null);
    try {
      document.cookie = t ? `nimbus_token=${encodeURIComponent(t)}; path=/; max-age=${3600 * 24 * 400}; SameSite=Lax`
                          : "nimbus_token=; path=/; max-age=0; SameSite=Lax";
    } catch {}
  }
  const rawFetch = window.fetch.bind(window);
  const sameOrigin = (u) => { try { return new URL(u, location.href).origin === location.origin; } catch { return false; } };
  window.fetch = function (input, init) {
    const url = typeof input === "string" ? input : (input && input.url) || "";
    const t = getToken();
    if (t && sameOrigin(url)) {
      init = Object.assign({}, init);
      const hd = new Headers(init.headers || (typeof input !== "string" && input.headers) || {});
      if (!hd.has("Authorization")) hd.set("Authorization", "Bearer " + t);
      init.headers = hd;
    }
    const p = rawFetch(input, init);
    if (ENABLED && sameOrigin(url) && /\/api\//.test(url) && !/\/api\/(auth|pair)\//.test(url)) {
      p.then((r) => { if (r.status === 401) sessionExpired(); }).catch(() => {});
    }
    return p;
  };
  async function api(method, path, body) {
    try {
      const r = await fetch(path, { method, cache: "no-store", headers: body ? { "Content-Type": "application/json" } : undefined,
                                    body: body ? JSON.stringify(body) : undefined });
      let j = {};
      try { j = await r.json(); } catch {}
      return { ok: r.ok, status: r.status, j: j || {}, retry: r.headers.get("Retry-After") };
    } catch { return { ok: false, status: 0, j: { error: "Can't reach the server." } }; }
  }
  const errText = (res, fallback) => {
    if (res.status === 429) { const s = parseInt(res.retry || res.j.retryAfter || 0, 10); return `Too many tries. Wait ${s > 60 ? Math.ceil(s / 60) + " minutes" : (s || 60) + " seconds"} and try again.`; }
    if (res.status === 0) return "Can't reach the server. Check the connection and try again.";
    const e = res.j && (res.j.error || res.j.message);
    return (typeof e === "string" && e) || fallback;
  };

  async function load() {
    try {
      const r = await rawFetch("/api/auth/state", { cache: "no-store", headers: getToken() ? { Authorization: "Bearer " + getToken() } : {} });
      if (!r.ok) { ENABLED = false; AUTH = null; return null; }
      const j = await r.json();
      if (!j || typeof j.setup !== "boolean") { ENABLED = false; AUTH = null; return null; }
      ENABLED = true; AUTH = j;
      if (!j.signedIn && getToken() && !j.local) setToken("");   // the token was revoked
    } catch { ENABLED = false; AUTH = null; }
    paintPill();
    return AUTH;
  }
  function sessionExpired() {
    if (expiredShown || document.getElementById("acct")) return;
    expiredShown = true;
    setToken("");
    load().then((a) => { if (a && !a.signedIn && !(a.local && a.setup)) flow("connect", { note: "You were signed out on this device. Sign in again to keep watching." }).then(() => location.reload()); else expiredShown = false; });
  }

  /* ------------------------------------------------------------ small shared bits */
  const WORDMARK = `<img class="wordmark acct-wordmark" src="/nimbus-wordmark.svg" alt="Nimbus" draggable="false">`;
  const ICON = {
    server: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="7" rx="2.2"/><rect x="3" y="13" width="18" height="7" rx="2.2"/><path d="M7 7.5h.01M7 16.5h.01M11 7.5h6M11 16.5h6"/></svg>`,
    link: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="7" y="2.5" width="10" height="19" rx="2.6"/><path d="M10.5 18.5h3"/><path d="M2.5 9.5a6 6 0 0 0 0 5M21.5 9.5a6 6 0 0 1 0 5" opacity=".65"/></svg>`,
    back: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 5l-7 7 7 7"/></svg>`,
    arrow: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg>`,
    check: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>`,
    scan: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 8V6a2 2 0 0 1 2-2h2M16 4h2a2 2 0 0 1 2 2v2M20 16v2a2 2 0 0 1-2 2h-2M8 20H6a2 2 0 0 1-2-2v-2M8 9h3v3H8zM14 9h2M14 13h2v2M8 15h3"/></svg>`,
    eye: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>`,
    x: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>`,
    device: { mac: "M3 5.5A1.5 1.5 0 0 1 4.5 4h15A1.5 1.5 0 0 1 21 5.5V16H3zM1.5 19h21", phone: "M8 2.5h8a2 2 0 0 1 2 2v15a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2v-15a2 2 0 0 1 2-2zM10.5 18.5h3",
              web: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.400-3.800 9c-2.500-2.600-3.800-5.600-3.800-9S9.500 5.600 12 3z" },
  };
  const devIcon = (platform) => {
    const p = String(platform || "").toLowerCase();
    const d = /android|ios|iphone|phone/.test(p) ? ICON.device.phone : /mac|win|linux|desktop/.test(p) ? ICON.device.mac : ICON.device.web;
    return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${d}"/></svg>`;
  };
  function platform() {
    if (window.NimbusApp && window.NimbusApp.native) return "mac";
    const u = navigator.userAgent;
    return /Android/i.test(u) ? "android" : /iPhone|iPad/i.test(u) ? "ios" : "web";
  }
  function deviceName() {
    if (window.NimbusApp && window.NimbusApp.deviceName) return String(window.NimbusApp.deviceName).slice(0, 60);
    const u = navigator.userAgent;
    const os = /Android/i.test(u) ? "Android" : /iPhone/i.test(u) ? "iPhone" : /iPad/i.test(u) ? "iPad" : /Mac/i.test(u) ? "Mac" : /Windows/i.test(u) ? "Windows PC" : /Linux/i.test(u) ? "Linux PC" : "Device";
    const br = window.NimbusApp && window.NimbusApp.native ? "Nimbus app" : /Edg\//.test(u) ? "Edge" : /Chrome\//.test(u) ? "Chrome" : /Firefox\//.test(u) ? "Firefox" : /Safari\//.test(u) ? "Safari" : "browser";
    return `${os} · ${br}`;
  }
  function strength(pw) {
    if (!pw) return { n: 0, label: "" };
    let s = 0;
    if (pw.length >= 8) s++;
    if (pw.length >= 12) s++;
    if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) s++;
    if (/\d/.test(pw) && /[^A-Za-z0-9]/.test(pw)) s++; else if (/\d|[^A-Za-z0-9]/.test(pw) && pw.length >= 10) s++;
    if (pw.length < 8) s = Math.min(s, 1);
    if (/^(.)\1+$/.test(pw) || /^(password|12345678|qwertyui)/i.test(pw)) s = 1;
    s = Math.max(1, Math.min(4, s));
    return { n: s, label: ["", pw.length < 8 ? "Use at least 8 characters" : "Weak — add length or variety", "Okay", "Good", "Strong"][s] };
  }
  const pwField = (name, label, auto) => `<label class="acct-field"><span>${label}</span>
      <div class="acct-pw"><input name="${name}" type="password" autocomplete="${auto}" required minlength="${auto === "new-password" ? 8 : 1}" maxlength="256">
      <button type="button" class="acct-eye" aria-label="Show password" tabindex="-1">${ICON.eye}</button></div></label>`;
  function wirePw(root) {
    root.querySelectorAll(".acct-eye").forEach((b) => (b.onclick = () => {
      const i = b.parentElement.querySelector("input"); i.type = i.type === "password" ? "text" : "password"; b.classList.toggle("on", i.type === "text"); i.focus();
    }));
    const meter = root.querySelector(".acct-meter");
    if (meter) {
      const inp = root.querySelector('input[autocomplete="new-password"]');
      const upd = () => { const s = strength(inp.value); meter.dataset.n = s.n; meter.querySelector("em").textContent = s.label; };
      inp.addEventListener("input", upd); upd();
    }
  }
  const METER = `<div class="acct-meter" data-n="0"><i></i><i></i><i></i><i></i><em></em></div>`;
  function busy(form, on, label) {
    const b = form.querySelector('button[type="submit"]');
    if (!b) return;
    if (on) { b.dataset.label = b.innerHTML; b.disabled = true; b.innerHTML = `<span class="acct-spin"></span>${label || "One moment…"}`; }
    else { b.disabled = false; if (b.dataset.label) b.innerHTML = b.dataset.label; }
  }
  function showErr(root, msg) {
    const e = root.querySelector(".acct-err");
    if (!e) return;
    e.textContent = msg || ""; e.hidden = !msg;
    if (msg) { e.classList.remove("shake"); void e.offsetWidth; e.classList.add("shake"); }
  }
  function normAddr(v) {
    v = String(v || "").trim();
    if (!v) return "";
    if (!/^https?:\/\//i.test(v)) v = "http://" + v;
    try { const u = new URL(v); if (!u.port && u.protocol === "http:" && !/\./.test(u.hostname.replace(/\.local$/, "")) ) u.port = "8000"; return u.origin; } catch { return ""; }
  }

  /* ------------------------------------------------------------ the full-screen flow
     steps: welcome → server (create owner) | connect (code) → signin | invite. Resolves when signed in / set up. */
  function flow(start, opts) {
    window.NimbusSplash?.lift();   // a welcome / sign-in screen is real content: drop the start splash
    opts = opts || {};
    return new Promise((resolve) => {
      document.getElementById("acct")?.remove();
      document.body.classList.add("acct-open");
      const root = h(`<div id="acct" class="acct" role="dialog" aria-modal="true" aria-label="Welcome to Nimbus">
        <div class="acct-bg" aria-hidden="true"><div class="acct-wall">${Array.from({ length: 55 }, (_, i) => `<b style="--h:${(i * 47) % 360};--d:${(i * 13) % 9}"></b>`).join("")}</div><i></i><i></i><i></i></div>
        <header class="acct-top">${WORDMARK}${opts.closable ? `<button type="button" class="acct-x" aria-label="Close">${ICON.x}</button>` : ""}</header>
        <main class="acct-stage"></main>
        <footer class="acct-foot">Your server is your account. Nothing leaves your own devices.</footer></div>`);
      document.body.append(root);
      const stage = root.querySelector(".acct-stage");
      const history = [];
      let current = null;
      const finish = (val) => {
        root.classList.add("leaving");
        document.body.classList.remove("acct-open");
        setTimeout(() => root.remove(), 420);
        resolve(val);
      };
      if (opts.closable) root.querySelector(".acct-x").onclick = () => finish(null);
      const local = !!(AUTH && AUTH.local);
      // a browser on another device over plain http: a pairing code or password typed here crosses the network unencrypted
      // (the apps use the server's https address with its certificate pinned; Tailscale encrypts by itself)
      const plainOverNetwork = () => {
        const h = location.hostname.toLowerCase();
        return location.protocol === "http:" && !(h === "localhost" || h === "[::1]" || h.startsWith("127.") || h.endsWith(".ts.net") || /^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\./.test(h));
      };
      const go = (name, data, isBack) => {
        if (current && !isBack) history.push(current);
        current = { name, data };
        root.classList.toggle("on-welcome", name === "welcome");
        const el = STEPS[name](data || {});
        el.classList.add("acct-step", isBack ? "from-left" : "from-right");
        const old = stage.firstElementChild;
        if (old) { old.classList.add(isBack ? "to-right" : "to-left"); setTimeout(() => old.remove(), 260); }
        stage.append(el);
        const bk = el.querySelector(".acct-back");
        if (bk) { if (history.length) bk.onclick = () => { const p = history.pop(); go(p.name, p.data, true); }; else bk.remove(); }
        wirePw(el);
        el.addEventListener("input", (e) => { if (!e.target.closest(".acct-code")) showErr(el, ""); });
        requestAnimationFrame(() => { el.classList.remove("from-left", "from-right"); const f = el.querySelector("[autofocus]"); if (f) setTimeout(() => f.focus({ preventScroll: true }), 120); });
      };
      const signedIn = async (res) => {
        if (res.j.token && res.made && local) {
          // The server's own screen is trusted without a token; don't leave a stray "device" behind for it.
          try { await rawFetch("/api/auth/logout", { method: "POST", headers: { Authorization: "Bearer " + res.j.token, "Content-Type": "application/json" }, body: "{}" }); } catch {}
          setToken("");
        } else if (res.j.token) setToken(res.j.token);
        await load();
        if (res.made && AUTH && !AUTH.signedIn && res.j.token) { setToken(res.j.token); await load(); }   // server wants sign-in here too
        go("done", { user: res.j.user || (AUTH && AUTH.user) || {}, server: res.j.server || (AUTH && AUTH.server) || {}, made: !!res.made, finish });
      };
      const addrField = (val) => local ? `<label class="acct-field"><span>Server address</span>
          <input name="addr" type="text" inputmode="url" autocapitalize="off" autocorrect="off" spellcheck="false" placeholder="192.168.1.20:8000 or nimbus.example.com" value="${esc(val || "")}" required>
          <small>Shown on the server under Settings → People &amp; devices → Connect a device.</small></label>` : "";
      // Joining another server from this copy of Nimbus: the app switches server natively; a browser just goes there.
      const jump = (addr, hash) => {
        const b = bridge();
        if (b && window.NimbusApp && window.NimbusApp.canSwitchServer) { b.postMessage({ action: "connectServer", url: addr, hash }); return; }
        location.href = addr + "/" + hash;
      };

      const STEPS = {
        welcome: () => {
          const el = h(`<section class="acct-welcome">
            <img class="acct-hero-mark" src="/nimbus-wordmark.svg" alt="Nimbus" draggable="false">
            <p class="acct-lede">Your films and shows, on every screen you own.</p>
            <div class="acct-choices">
              <button type="button" class="acct-primary acct-cta" data-go="server">Set up this device as a server</button>
              <button type="button" class="acct-ghost acct-cta" data-go="connect">Connect to a server</button>
            </div>
            <p class="acct-fine">New here? Set up a server. Already have one? Connect with a code.</p></section>`);
          el.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => go(b.dataset.go)));
          return el;
        },
        server: () => {
          const guess = (window.NimbusApp && window.NimbusApp.deviceName) || "";
          const el = h(`<section class="acct-card"><button type="button" class="acct-back" aria-label="Back">${ICON.back}<span>Back</span></button>
            <p class="acct-kicker">Step 1 of 3 · Your account</p><h2>Set up your server</h2>
            <p class="acct-sub">Create the owner account. You'll use it to sign in on your phone, TV or laptop.</p>
            <form novalidate>
              <label class="acct-field"><span>Server name</span><input name="serverName" type="text" maxlength="40" placeholder="Living room Mac" value="${esc(guess)}" required autofocus></label>
              <label class="acct-field"><span>Your name</span><input name="name" type="text" maxlength="32" autocomplete="username" autocapitalize="off" spellcheck="false" placeholder="Your name" required></label>
              ${pwField("password", "Password", "new-password")}${METER}
              ${AUTH && AUTH.damaged ? `<div class="acct-warn" role="alert"><strong>This server's accounts file is damaged.</strong> Starting fresh creates a new owner; everyone else will need a new invite. The damaged file is kept next to the old one.
                <label class="acct-check"><input type="checkbox" name="replaceDamaged" value="1" required> Start accounts fresh</label></div>` : ""}
              <p class="acct-err" hidden></p>
              <button type="submit" class="acct-primary">Create server${ICON.arrow}</button>
            </form></section>`);
          const f = el.querySelector("form");
          f.onsubmit = async (e) => {
            e.preventDefault();
            const d = Object.fromEntries(new FormData(f));
            d.serverName = d.serverName.trim(); d.name = d.name.trim();
            if (!d.serverName) return showErr(el, "Give your server a name.");
            if (!d.name) return showErr(el, "Enter your name.");
            if (d.password.length < 8) return showErr(el, "Use a password with at least 8 characters.");
            if (AUTH && AUTH.damaged && !d.replaceDamaged) return showErr(el, "Tick “Start accounts fresh” to replace the damaged accounts.");
            showErr(el, ""); busy(f, true, "Creating…");
            const res = await api("POST", "/api/auth/setup", { name: d.name, password: d.password, serverName: d.serverName, deviceName: deviceName(), platform: platform(), replaceDamaged: !!d.replaceDamaged });
            busy(f, false);
            if (!res.ok) return showErr(el, errText(res, "Couldn't create the account. Try again."));
            res.made = true; signedIn(res);
          };
          return el;
        },
        connect: (data) => {
          const canScan = !!(bridge() && window.NimbusApp && (window.NimbusApp.canScanQR || window.NimbusApp.camera));
          // the app can find a server from the code alone, on any network (paircode.rs); a browser needs the address
          const canCode = local && !!(bridge() && window.NimbusApp && window.NimbusApp.canConnectCode);
          const el = h(`<section class="acct-card acct-connect"><button type="button" class="acct-back" aria-label="Back">${ICON.back}<span>Back</span></button>
            <p class="acct-kicker">${local ? "Connect" : esc((AUTH && AUTH.server && AUTH.server.name) || "Nimbus")}</p><h2>Enter the code</h2>
            <p class="acct-sub">${data.note ? esc(data.note) : "On a device that's already signed in, open <b>Settings → People &amp; devices → Connect a device</b>." + (canCode || !local ? " It works from any Wi-Fi or mobile data." : "")}</p>
            <form novalidate>
              <input class="acct-code-one" name="code" type="text" inputmode="numeric" autocomplete="one-time-code" autocapitalize="off" spellcheck="false"
                placeholder="000 000 000" maxlength="13" aria-label="Pairing code"${!local || canCode ? " autofocus" : ""}>
              ${local ? (canCode ? `<details class="acct-addr-opt"${data.addr ? " open" : ""}><summary>Connect by address instead</summary>${addrField(data.addr)}</details>` : addrField(data.addr)) : ""}
              <p class="acct-err" hidden></p>
              ${!local && plainOverNetwork() ? `<p class="acct-plain">This page isn't encrypted, so on shared or public Wi-Fi someone nearby could read the code. At home that's fine; anywhere else, connect with the Nimbus app instead (it encrypts everything).</p>` : ""}
              <button type="submit" class="acct-primary" disabled>Connect${ICON.arrow}</button>
              ${canScan ? `<button type="button" class="acct-ghost acct-scan">${ICON.scan}Scan QR code</button>` : ""}
            </form>
            <div class="acct-alt"><button type="button" data-go="signin">Sign in with a password</button><span>·</span><button type="button" data-go="invite">I have an invite</button></div></section>`);
          const f = el.querySelector("form"), input = f.code, btn = f.querySelector(".acct-primary");
          const code = () => input.value.replace(/\D/g, "");
          const addrTyped = () => !!(f.addr && f.addr.value.trim());
          // 9 digits; 6 still works with an address (servers that haven't been updated make 6-digit codes)
          const ready = () => code().length === 9 || (code().length === 6 && (!local || addrTyped()));
          const upd = () => { btn.disabled = !ready(); };
          const format = () => {
            const d = code().slice(0, 9);
            const v = d.replace(/(\d{3})(?=\d)/g, "$1 ");
            if (input.value !== v) input.value = v;
            upd();
          };
          input.addEventListener("input", () => {
            showErr(el, ""); format();
            if (code().length === 9 && !addrTyped() && (!local || canCode)) f.requestSubmit ? f.requestSubmit() : btn.click();
          });
          f.addr?.addEventListener("input", upd);
          if (data.code) { input.value = String(data.code); format(); if (!local && ready()) setTimeout(() => f.onsubmit(new Event("submit")), 450); }
          let sending = false;
          const failed = (msg) => {
            sending = false; busy(f, false); upd();
            input.focus(); input.select();
            showErr(el, msg);
          };
          f.onsubmit = async (e) => {
            e.preventDefault();
            if (sending || !ready()) return;
            if (local) {
              if (addrTyped()) {
                const addr = normAddr(f.addr.value);
                if (!addr) return showErr(el, "Enter the server's address, like 192.168.1.20:8000.");
                if (addr === location.origin) return showErr(el, "That's this device. Enter the address of the server you want to join.");
                return jump(addr, "#/pair?c=" + code());
              }
              if (!canCode) return showErr(el, "Enter the server's address too.");
              if (code().length !== 9) { el.querySelector(".acct-addr-opt")?.setAttribute("open", ""); return showErr(el, "That's an older 6-digit code: enter the server's address too, or make a new code."); }
              // the app looks the code up and opens the server; this page is replaced when that works
              sending = true; showErr(el, ""); busy(f, true, "Finding your server…");
              const done = new Promise((res) => {
                const on = (ev) => { document.removeEventListener("nimbus:connect-failed", on); res((ev.detail && (ev.detail.error || ev.detail.message)) || "Couldn't find a server with that code. Check it, or make a new one."); };
                document.addEventListener("nimbus:connect-failed", on);
                setTimeout(() => { document.removeEventListener("nimbus:connect-failed", on); res("That's taking too long. Check this device is online and try again."); }, 45000);
              });
              bridge().postMessage({ action: "connectCode", code: code() });
              return failed(await done);
            }
            sending = true; showErr(el, ""); busy(f, true, "Connecting…");
            const res = await api("POST", "/api/pair/claim", { code: code(), deviceName: deviceName(), platform: platform() });
            sending = false; busy(f, false);
            if (!res.ok) {
              input.value = ""; upd(); input.focus();
              return showErr(el, res.status === 404 || res.status === 400 || res.status === 403 || res.status === 410 ? errText(res, "That code isn't right or has expired. Get a fresh one and try again.") : errText(res, "Couldn't connect. Try again."));
            }
            signedIn(res);
          };
          el.querySelector(".acct-scan")?.addEventListener("click", () => bridge().postMessage({ action: "scanPairQR" }));
          el.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => go(b.dataset.go, { addr: f.addr ? f.addr.value : "" })));
          return el;
        },
        signin: (data) => {
          const el = h(`<section class="acct-card"><button type="button" class="acct-back" aria-label="Back">${ICON.back}<span>Back</span></button>
            <p class="acct-kicker">${local ? "Connect" : esc((AUTH && AUTH.server && AUTH.server.name) || "Nimbus")}</p><h2>Sign in</h2>
            <p class="acct-sub">Use the name and password of your account on this server.</p>
            <form novalidate>
              ${addrField(data.addr)}
              <label class="acct-field"><span>Name</span><input name="name" type="text" maxlength="32" autocomplete="username" autocapitalize="off" spellcheck="false" required${local ? "" : " autofocus"}></label>
              ${pwField("password", "Password", "current-password")}
              <p class="acct-err" hidden></p>
              <button type="submit" class="acct-primary">Sign in${ICON.arrow}</button>
            </form>
            <div class="acct-alt"><button type="button" data-go="connect">Use a pairing code</button><span>·</span><button type="button" data-go="invite">I have an invite</button></div></section>`);
          const f = el.querySelector("form");
          f.onsubmit = async (e) => {
            e.preventDefault();
            if (local) { const addr = normAddr(f.addr.value); if (!addr) return showErr(el, "Enter the server's address, like 192.168.1.20:8000."); return jump(addr, "#/signin"); }
            const name = f.name.value.trim(), password = f.password.value;
            if (!name || !password) return showErr(el, "Enter your name and password.");
            showErr(el, ""); busy(f, true, "Signing in…");
            const res = await api("POST", "/api/auth/login", { name, password, deviceName: deviceName(), platform: platform() });
            busy(f, false);
            if (!res.ok) { f.password.value = ""; f.password.focus(); return showErr(el, res.status === 401 || res.status === 403 ? "That name or password isn't right." : errText(res, "Couldn't sign in. Try again.")); }
            signedIn(res);
          };
          el.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => go(b.dataset.go, { addr: f.addr ? f.addr.value : "" })));
          return el;
        },
        invite: (data) => {
          const el = h(`<section class="acct-card"><button type="button" class="acct-back" aria-label="Back">${ICON.back}<span>Back</span></button>
            <p class="acct-kicker">${local ? "Connect" : esc((AUTH && AUTH.server && AUTH.server.name) || "Nimbus")}</p><h2>Join with an invite</h2>
            <p class="acct-sub">The server's owner gave you an invite code. Pick your own name and password.</p>
            <form novalidate>
              ${addrField(data.addr)}
              <label class="acct-field"><span>Invite code</span><input name="code" type="text" maxlength="40" autocapitalize="characters" autocomplete="off" spellcheck="false" value="${esc(data.code || "")}" required${local ? "" : " autofocus"}></label>
              <label class="acct-field"><span>Your name</span><input name="name" type="text" maxlength="32" autocomplete="username" autocapitalize="off" spellcheck="false" value="${esc(data.name || "")}" required></label>
              ${pwField("password", "Password", "new-password")}${METER}
              <p class="acct-err" hidden></p>
              <button type="submit" class="acct-primary">Join${ICON.arrow}</button>
            </form></section>`);
          const f = el.querySelector("form");
          f.onsubmit = async (e) => {
            e.preventDefault();
            const code = f.code.value.trim(), name = f.name.value.trim(), password = f.password.value;
            if (local) { const addr = normAddr(f.addr.value); if (!addr) return showErr(el, "Enter the server's address, like 192.168.1.20:8000."); return jump(addr, "#/invite?c=" + encodeURIComponent(code)); }
            if (!code) return showErr(el, "Enter your invite code.");
            if (!name) return showErr(el, "Pick a name.");
            if (password.length < 8) return showErr(el, "Use a password with at least 8 characters.");
            showErr(el, ""); busy(f, true, "Joining…");
            const res = await api("POST", "/api/auth/invite/accept", { code, name, password, deviceName: deviceName(), platform: platform() });
            busy(f, false);
            if (!res.ok) return showErr(el, errText(res, "That invite isn't valid any more. Ask for a new one."));
            signedIn(res);
          };
          return el;
        },
        unready: () => {
          const el = h(`<section class="acct-card acct-done"><div class="acct-ic acct-ic-lg">${ICON.server}</div>
            <h2>This server isn't set up yet</h2>
            <p class="acct-sub">Open Nimbus on the server itself and create the owner account first. Then come back here to connect.</p>
            <button type="button" class="acct-primary">Try again${ICON.arrow}</button></section>`);
          el.querySelector("button").onclick = () => location.reload();
          return el;
        },
        done: (data) => {
          const el = h(`<section class="acct-card acct-done"><div class="acct-tick">${ICON.check}</div>
            <h2>${data.made ? "Your server is ready" : "You're in"}</h2>
            <p class="acct-sub">${data.made
              ? `<b>${esc(data.server.name || "This device")}</b> is now a Nimbus server. Next: make your profile, then add the folder your films and shows are in.`
              : `Signed in${data.user.name ? ` as <b>${esc(data.user.name)}</b>` : ""}${data.server.name ? ` on <b>${esc(data.server.name)}</b>` : ""}. This device stays signed in.`}</p>
            <button type="button" class="acct-primary" autofocus>${data.made ? "Continue" : "Start watching"}${ICON.arrow}</button></section>`);
          el.querySelector("button").onclick = () => data.finish(true);
          return el;
        },
      };
      root._go = go;
      go(start, opts.data);
    });
  }

  /* ------------------------------------------------------------ boot gate (awaited by app.js before anything loads) */
  function hashRoute() {
    const m = /^#\/(pair|invite|signin)(?:\?(.*))?$/.exec(location.hash || "");
    if (!m) return null;
    const q = new URLSearchParams(m[2] || "");
    try { history.replaceState(null, "", location.pathname + location.search + "#/"); } catch { location.hash = "#/"; }
    return { kind: m[1], code: q.get("c") || "" };
  }
  // resolves once the first-run / sign-in gate is through, so early data fetches don't hit 401 on the sign-in screen
  let gateDone;
  const gated = new Promise((r) => (gateDone = r));
  async function gate() {
    try { await gate1(); } finally { gateDone(); }
  }
  async function gate1() {
    await load();
    if (!ENABLED) return;
    const hr = hashRoute();
    if (AUTH.signedIn) return;
    if (AUTH.local && AUTH.setup) {
      // the server's own screen: straight in, unless the owner asked for sign-in here too
      let locked = false;
      try { locked = (await rawFetch("/api/profiles", { cache: "no-store" })).status === 401; } catch {}
      if (!locked) return;
      await flow("signin", {});
      return;
    }
    if (AUTH.local && !AUTH.setup) {
      let n = 0;
      try { n = ((await (await rawFetch("/api/profiles", { cache: "no-store" })).json()).profiles || []).length; } catch {}
      if (n) { setTimeout(nudgeCard, 6000); return; }      // existing install: never block, just offer
      await flow("welcome", {});
      return;
    }
    if (!AUTH.setup) { await flow("unready", {}); return; }
    const start = hr ? (hr.kind === "pair" ? "connect" : hr.kind) : "connect";
    await flow(start, { data: { code: hr ? hr.code : "" } });
  }
  function nudgeCard() {
    if (!ENABLED || !AUTH || AUTH.setup || ls.get(LS_CARD) || document.getElementById("acctNudge") || document.getElementById("acct")) return;
    const c = h(`<aside id="acctNudge" class="acct-nudge" role="status">
      <button type="button" class="acct-nudge-x" aria-label="Dismiss">${ICON.x}</button>
      <span class="acct-ic">${ICON.link}</span>
      <div><b>Create your account to use Nimbus on other devices</b>
      <p>Takes a minute. Then pair your phone or laptop with a code. Nothing changes on this device.</p>
      <div class="acct-nudge-btns"><button type="button" class="acct-primary sm" data-a="go">Create account</button><button type="button" class="acct-ghost sm" data-a="later">Not now</button></div></div></aside>`);
    const close = () => { ls.set(LS_CARD, "1"); c.classList.add("leaving"); setTimeout(() => c.remove(), 300); };
    c.querySelector(".acct-nudge-x").onclick = close;
    c.querySelector('[data-a="later"]').onclick = close;
    c.querySelector('[data-a="go"]').onclick = () => { close(); createAccount(); };
    // Never in the way: only on browse pages, and tucked away while the player or any window / sheet is open.
    let size = null;   // the card's box while it was last visible (to test for overlaps while it is tucked away)
    const busy = () => {
      if (document.querySelector(".player.open, .modal-wrap.open, .kb-overlay, dialog[open]")) return true;
      if (/^#\/(watch|manage|settings|encode)/.test(location.hash)) return true;
      const vw = innerWidth, vh = innerHeight;
      for (const el of document.elementsFromPoint(vw / 2, vh / 2)) {   // anything big and fixed over the page = an overlay
        for (let n = el; n && n !== document.body && n.nodeType === 1; n = n.parentElement) {
          if (n === c) break;
          if (getComputedStyle(n).position === "fixed") {
            const r = n.getBoundingClientRect();
            if (r.width >= vw * 0.7 && r.height >= vh * 0.7) return true;
            break;
          }
        }
      }
      // sitting on the filter bar's (or the hero's) buttons: step aside until the page scrolls on
      let me = c.getBoundingClientRect();
      if (me.width) size = { w: me.width, h: me.height, gap: innerWidth - me.right };
      else if (size) me = { left: innerWidth - size.gap - size.w, right: innerWidth - size.gap, top: innerHeight - size.gap - size.h, bottom: innerHeight - size.gap, width: size.w };
      if (me.width) {
        for (const e of document.querySelectorAll(".filter-bar button, .filter-bar select, .filter-bar a, .hero button, .hero .btn")) {
          const r = e.getBoundingClientRect();
          if (r.width && r.left < me.right && r.right > me.left && r.top < me.bottom && r.bottom > me.top) return true;
        }
      }
      return false;
    };
    let raf = 0;
    addEventListener("scroll", () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; if (c.isConnected) tuck(); }); }, { passive: true });
    const tuck = () => { if (!c.isConnected) { clearInterval(iv); mo.disconnect(); return; } c.classList.toggle("tucked", busy()); };
    const iv = setInterval(tuck, 400);
    const mo = new MutationObserver((ms) => { if (ms.some((m) => !c.contains(m.target))) tuck(); });   // not our own class flips
    mo.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["class", "open"] });
    document.body.append(c);
    tuck();
  }
  async function createAccount() {
    const ok = await flow("server", { closable: true });
    if (ok) { say("Account created"); refreshMounted(); }
  }

  /* ------------------------------------------------------------ the Kids bubble by the logo */
  let kidsOn = false;
  function paintPill(profile) {
    if (profile !== undefined) kidsOn = !!(profile && profile.kids);
    const on = !!(ENABLED && AUTH && AUTH.local && AUTH.setup);
    document.body.classList.toggle("is-server", on);
    document.body.classList.toggle("is-kids", kidsOn);
    document.body.classList.toggle("acct-member", !!(ENABLED && AUTH && AUTH.user && !perm(AUTH.user, "canAddToServer")));
    const logo = document.getElementById("navLogo");
    if (!logo) return;
    let box = logo.querySelector(".nav-pills");
    if (!kidsOn) { box?.remove(); return; }   // only the small Kids bubble; every device can share, so no "server" label
    if (!box) { box = h(`<span class="nav-pills"></span>`); logo.append(box); }
    box.innerHTML = `<span class="srv-pill kids-pill" title="Kids profile">Kids</span>`;
  }

  /* ------------------------------------------------------------ dialogs */
  function dialog(title, bodyHTML, { wide = false } = {}) {
    document.querySelector(".acct-dlg-wrap")?.remove();
    const w = h(`<div class="acct-dlg-wrap"><div class="acct-dlg${wide ? " wide" : ""}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <div class="acct-dlg-head"><h3>${esc(title)}</h3><button type="button" class="acct-x" aria-label="Close">${ICON.x}</button></div>
      <div class="acct-dlg-body">${bodyHTML}</div></div></div>`);
    const close = () => { w._onclose && w._onclose(); document.removeEventListener("keydown", key, true); w.remove(); };
    const key = (e) => { if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(); } };
    document.addEventListener("keydown", key, true);
    w.addEventListener("mousedown", (e) => { if (e.target === w) close(); });
    w.querySelector(".acct-x").onclick = close;
    document.body.append(w);
    wirePw(w);
    setTimeout(() => w.querySelector("[autofocus]")?.focus(), 60);
    w.close = close;
    return w;
  }
  function pairDialog() {
    const me = (AUTH && AUTH.user) || {};
    const w = dialog("Connect a device", `<p class="acct-pair-who">The device signs in to <b>your account${me.name ? ` (${esc(me.name)})` : ""}</b>: the whole library, your profiles and history. Anyone can make their own profile on it. ${perm(me, "canManageUsers") || me.role === "admin" ? "Want them on a separate account instead? Use <b>Invite someone</b>." : ""}</p>
      <div class="acct-pair">
      <div class="acct-qr"><div class="acct-qr-box"><span class="acct-spin lg"></span></div><small>Scan with the Nimbus app</small></div>
      <div class="acct-pair-side"><p class="acct-pair-or">or type this code on the new device</p>
        <div class="acct-pair-code" aria-live="polite">––– ––– –––</div>
        <div class="acct-pair-time"><i><b></b></i><span></span></div>
        <p class="acct-pair-addr"></p>
        <p class="acct-err" hidden></p></div></div>
      <ol class="acct-pair-steps"><li>Open Nimbus on the other device.</li><li>Choose <b>Connect to a server</b>.</li><li>Type the code (or scan the QR). Any Wi-Fi or mobile data works.</li></ol>`, { wide: true });
    let timer = null, dead = false;
    w._onclose = () => { dead = true; clearInterval(timer); };
    const box = w.querySelector(".acct-qr-box"), codeEl = w.querySelector(".acct-pair-code"), bar = w.querySelector(".acct-pair-time b"), left = w.querySelector(".acct-pair-time span");
    const start = async () => {
      clearInterval(timer);
      const res = await api("POST", "/api/pair/start", {});
      if (dead) return;
      if (!res.ok || !res.j.code) { showErr(w, errText(res, "Couldn't make a pairing code. Try again.")); box.innerHTML = ""; return; }
      showErr(w, "");
      const raw = String(res.j.code).replace(/\D/g, "");
      codeEl.textContent = raw.replace(/(\d{3})(?=\d)/g, "$1 ");
      const img = new Image();
      img.alt = "Pairing QR code"; img.onload = () => { if (!dead) { box.innerHTML = ""; box.append(img); } };
      img.onerror = () => { box.innerHTML = `<small class="acct-qr-na">QR unavailable. Use the code.</small>`; };
      img.src = "/api/pair/qr.svg?code=" + encodeURIComponent(raw) + (getToken() ? "" : "") + "&t=" + Date.now();
      let urls = [];
      try { urls = (new URLSearchParams(String(res.j.qr || "").split("?")[1] || "").get("u") || "").split(",").filter(Boolean); } catch {}
      // the code finds this server from anywhere when the zero-setup tunnel is up; otherwise the address is needed too
      const addr = esc((urls[0] || location.host).replace(/^https?:\/\//, ""));
      w.querySelector(".acct-pair-addr").innerHTML = res.j.anywhere === false
        ? `Remote access is off, so on another network this code needs the server address too: <b>${addr}</b>`
        : res.j.anywhere ? "" : `Server address: <b>${addr}</b>`;
      let exp = res.j.expires ? (res.j.expires > 1e11 ? res.j.expires : res.j.expires * 1000) : Date.now() + 300000;
      if (exp - Date.now() > 3600000 || exp < Date.now()) exp = Date.now() + 300000;
      const total = Math.max(1000, exp - Date.now());
      const tick = () => {
        const ms = exp - Date.now();
        if (ms <= 0) { clearInterval(timer); left.textContent = "Getting a new code…"; return start(); }
        bar.style.width = Math.max(0, (ms / total) * 100) + "%";
        const s = Math.ceil(ms / 1000);
        left.textContent = `New code in ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
      };
      tick(); timer = setInterval(tick, 500);
      // notice when the new device shows up
      const before = await api("GET", "/api/devices");
      const n0 = Array.isArray(before.j) ? before.j.length : (before.j.devices || []).length;
      const poll = setInterval(async () => {
        if (dead) return clearInterval(poll);
        const now = await api("GET", "/api/devices");
        const list = Array.isArray(now.j) ? now.j : now.j.devices || [];
        if (now.ok && list.length > n0) { clearInterval(poll); w.close(); say("Device connected"); refreshMounted(); }
      }, 3000);
      const prev = w._onclose; w._onclose = () => { prev(); clearInterval(poll); };
    };
    start();
  }
  function passwordDialog() {
    const w = dialog("Change password", `<form novalidate>${pwField("current", "Current password", "current-password")}${pwField("next", "New password", "new-password")}${METER}
      <p class="acct-err" hidden></p><div class="acct-dlg-btns"><button type="submit" class="acct-primary sm">Change password</button></div></form>`);
    const f = w.querySelector("form");
    f.current.autofocus = true; f.current.focus();
    f.onsubmit = async (e) => {
      e.preventDefault();
      if (f.next.value.length < 8) return showErr(w, "Use a new password with at least 8 characters.");
      busy(f, true);
      const res = await api("POST", "/api/auth/password", { current: f.current.value, new: f.next.value });
      busy(f, false);
      if (!res.ok) return showErr(w, res.status === 401 || res.status === 403 ? "Your current password isn't right." : errText(res, "Couldn't change the password."));
      if (res.j.token) setToken(res.j.token);
      w.close(); say("Password changed");
    };
  }
  // Type-to-confirm for anything that can't be undone.
  function confirmTyped({ title, html, word, button, password, run }) {
    const w = dialog(title, `<form novalidate><div class="acct-warn">${html}</div>
      <label class="acct-field"><span>Type <b>${esc(word)}</b> to confirm</span><input name="confirm" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" autofocus></label>
      ${password ? pwField("password", "Your password", "current-password") : ""}
      <p class="acct-err" hidden></p><div class="acct-dlg-btns"><button type="submit" class="acct-danger" disabled>${esc(button)}</button></div></form>`);
    const f = w.querySelector("form"), b = f.querySelector(".acct-danger");
    const ok = () => f.confirm.value.trim().toLowerCase() === String(word).toLowerCase() && (!password || f.password.value.length > 0);
    f.addEventListener("input", () => (b.disabled = !ok()));
    f.onsubmit = async (e) => {
      e.preventDefault();
      if (!ok()) return;
      busy(f, true);
      const msg = await run({ confirm: f.confirm.value.trim(), password: password ? f.password.value : "" });
      busy(f, false);
      if (msg) return showErr(w, msg);
      w.close();
    };
  }
  function addUserDialog() {
    const w = dialog("Invite someone", `<form novalidate>
      <p class="acct-pair-who">They get their own account, profiles and history. They can't open yours.</p>
      <label class="acct-field"><span>Name</span><input name="name" type="text" maxlength="32" autocapitalize="off" spellcheck="false" autofocus required></label>
      <div class="acct-field"><span>Role</span><div class="acct-seg" role="radiogroup">${rolesBelow((AUTH && AUTH.user && AUTH.user.role) || "admin").reverse().map((r, i) =>
        `<label><input type="radio" name="role" value="${r}"${i ? "" : " checked"}><span><b>${roleName[r]}</b>${ROLE_HINT[r]}</span></label>`).join("")}</div></div>
      <p class="acct-err" hidden></p><div class="acct-dlg-btns"><button type="submit" class="acct-primary sm">Create invite</button></div></form>`);
    const f = w.querySelector("form");
    f.onsubmit = async (e) => {
      e.preventDefault();
      const name = f.name.value.trim();
      if (!name) return showErr(w, "Enter a name.");
      busy(f, true);
      const res = await api("POST", "/api/users", { name, role: f.role.value });
      busy(f, false);
      if (!res.ok) return showErr(w, res.status === 409 ? "Someone already has that name." : errText(res, "Couldn't add them."));
      const inv = res.j.invite || {};
      w.querySelector(".acct-dlg-body").innerHTML = `<p class="acct-sub">Send <b>${esc(name)}</b> this invite. On their device they choose <b>Connect to a server → I have an invite</b>.</p>
        <div class="acct-invite"><code>${esc(inv.code || "")}</code><button type="button" class="acct-ghost sm" data-a="copy">Copy</button></div>
        <p class="acct-pair-addr">Server address: <b>${esc(location.host)}</b>${inv.expires ? ` · valid until ${esc(new Date(inv.expires > 1e11 ? inv.expires : inv.expires * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }))}` : ""}</p>
        <div class="acct-dlg-btns"><button type="button" class="acct-primary sm" data-a="done">Done</button></div>`;
      if (/^(localhost|127\.|\[::1\])/.test(location.host)) api("GET", "/api/remote/status").then((r) => {   // made on the server itself: "127.0.0.1" is no use to the person invited
        const ip = r.ok && r.j && (r.j.lanIp || (r.j.tailscale && r.j.tailscale.ip)), a = w.querySelector(".acct-pair-addr b");
        if (ip && a) a.textContent = ip + (location.port ? ":" + location.port : "");
      });
      w.querySelector('[data-a="copy"]').onclick = (ev) => { try { navigator.clipboard.writeText(inv.code || ""); ev.target.textContent = "Copied"; } catch {} };
      w.querySelector('[data-a="done"]').onclick = () => w.close();
      refreshMounted();
    };
  }

  /* ------------------------------------------------------------ Settings → Account / Devices / People */
  const mounted = new Set();
  function refreshMounted() { load().then(() => mounted.forEach((el) => { if (document.body.contains(el)) fillAccount(el); else mounted.delete(el); })); }
  const ago = (t) => {
    if (!t) return "never";
    const ms = Date.now() - (t > 1e11 ? t : t * 1000), m = Math.round(ms / 60000);
    return m < 2 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
  };
  const roleName = { owner: "Owner", coowner: "Admin", admin: "Admin", member: "Member" };   // three roles; "coowner" is the old name of admin
  const VIA_NAME = { local: "this computer", lan: "home network", tailscale: "Tailscale", internet: "internet" };   // how a device last connected
  const RANK = { owner: 4, coowner: 3, admin: 3, member: 1 };
  const rank = (r) => RANK[r] || 0;
  const ROLE_HINT = { coowner: "Everything you can do, except change you", admin: "Everything you can do, except change you or other admins", member: "Watches, downloads for offline and requests titles" };
  const rolesBelow = (r) => ["admin", "member"].filter((x) => rank(x) < rank(r));
  const permsOf = (p) => (p && (p.perms || p.permissions)) || null;
  const perm = (p, k) => (permsOf(p) && typeof permsOf(p)[k] === "boolean" ? permsOf(p)[k]
    : k === "canAddToServer" ? rank(p && p.role) >= 2 : rank(p && p.role) >= 3);
  // Other modules (parental controls, activity, requests) fill the [data-acct-mount] slots when this fires.
  const announce = (root, me, users) => document.dispatchEvent(new CustomEvent("nimbus:account-rendered", { detail: { root, me, users: users || null } }));
  async function fillAccount(el) {
    if (!ENABLED || !AUTH) { el.innerHTML = ""; el.hidden = true; return; }
    el.hidden = false;
    if (!AUTH.setup) {
      el.innerHTML = AUTH.local ? `<section class="set-card acct-set"><h3>Account</h3>
        <p class="hint">Create an account to watch on your phone, laptop or TV. This device becomes the server; nothing else changes here.</p>
        <button type="button" class="acct-primary sm" data-a="create">Create account</button></section>` : "";
      el.querySelector('[data-a="create"]')?.addEventListener("click", createAccount);
      return;
    }
    const u = AUTH.user || {}, srv = AUTH.server || {}, boss = perm(u, "canManageUsers"), admin = boss;   // People (/api/users) is for the owner / co-owner
    const hasToken = AUTH.signedIn && (!AUTH.local || !!AUTH.requireLocalSignIn);
    el.innerHTML = `<section class="set-card acct-set"><h3>Account</h3>
        <div class="acct-me">
          <div><b>${esc(u.name || "")}</b><span>${esc(roleName[u.role] || "")}${srv.name ? ` · ${esc(srv.name)}` : ""}</span></div>
          <div class="acct-me-btns"><button type="button" class="acct-ghost sm" data-a="pw">Change password</button>
          ${hasToken ? `<button type="button" class="acct-ghost sm" data-a="out">Sign out</button>` : ""}</div></div>
        <details class="acct-more"><summary>Delete account</summary>
          <p class="hint">Removes your account, your profiles and their watch history from this server. Films and shows stay.</p>
          <button type="button" class="acct-danger sm" data-a="del">Delete my account…</button></details>
        <div class="acct-mount" data-acct-mount="my-parental"></div></section>
      <section class="set-card acct-set"><h3>Devices</h3>
        <p class="hint">Every device signed in to your account. Remove one to sign it out.</p>
        <div class="acct-list acct-devs"><p class="acct-empty">Loading…</p></div>
        <div class="acct-act"><button type="button" class="acct-primary sm" data-a="pair">Connect a device</button>
          <span class="hint">Signs the device in as you${u.name ? ` (${esc(u.name)})` : ""}. ${boss || u.role === "admin" ? "For someone else, use <b>Invite someone</b>." : "For someone else, ask the owner to invite them."}</span></div></section>
      ${admin ? `<section class="set-card acct-set"><h3>People</h3>
        <p class="hint">Others who can sign in to this server. Everyone can watch and download for offline; you choose who can add to the server.</p>
        <div class="acct-list acct-users"><p class="acct-empty">Loading…</p></div>
        ${boss || u.role === "admin" ? `<div class="acct-act"><button type="button" class="acct-ghost sm" data-a="adduser">Invite someone</button>
          <span class="hint">They get their own account, profiles and history. They can't open yours.</span></div>` : ""}</section>
      <div class="acct-mount" data-acct-mount="requests"></div>
      ${boss ? `<div class="acct-mount" data-acct-mount="parental"></div><div class="acct-mount" data-acct-mount="activity"></div>` : ""}` : `<div class="acct-mount" data-acct-mount="requests"></div>`}`;
    announce(el, u, null);
    const on = (a, fn) => el.querySelector(`[data-a="${a}"]`)?.addEventListener("click", fn);
    on("pw", passwordDialog);
    on("pair", pairDialog);
    on("adduser", addUserDialog);
    on("out", async () => { await api("POST", "/api/auth/logout", {}); setToken(""); location.hash = "#/"; location.reload(); });
    on("del", () => confirmTyped({
      title: "Delete your account", word: u.name || "delete", button: "Delete account", password: true,
      html: `<b>This can't be undone.</b> Your account, profiles, lists, ratings and watch history on <b>${esc(srv.name || "this server")}</b> will be removed, and every device will be signed out.`,
      run: async ({ confirm, password }) => {
        const res = await api("DELETE", "/api/auth/account", { password, confirm });
        if (!res.ok) return res.status === 401 || res.status === 403 ? "That password isn't right." : errText(res, "Couldn't delete the account.");
        setToken(""); location.hash = "#/"; location.reload();
      } }));
    // devices
    const devBox = el.querySelector(".acct-devs");
    api("GET", "/api/devices").then((res) => {
      const box = devBox;
      if (!box) return;
      const list = Array.isArray(res.j) ? res.j : res.j.devices || [];
      if (!res.ok) { box.innerHTML = `<p class="acct-empty">Couldn't load devices.</p>`; return; }
      if (!list.length) { box.innerHTML = `<p class="acct-empty">No other devices yet. Add your phone or laptop with a pairing code.</p>`; return; }
      box.innerHTML = "";
      list.forEach((d) => {
        const row = h(`<div class="acct-row"><span class="acct-row-ic">${devIcon(d.platform)}</span>
          <div><b>${esc(d.name || "Device")}</b><span>${[d.current ? "This device" : "Last used " + ago(d.lastSeen), VIA_NAME[d.via] || "", d.lastIp || ""].filter(Boolean).map(esc).join(" · ")}</span></div>
          ${d.current ? `<span class="acct-chip on">current</span>` : `<button type="button" class="acct-ghost sm">Remove</button>`}</div>`);
        row.querySelector("button")?.addEventListener("click", async () => {
          if (window.NimbusPin?.sure && !(await window.NimbusPin.sure(`Sign out ${d.name || "this device"}?`, "It stops working until it's signed in again with your password or a pairing code.", "Sign it out"))) return;
          const r = await api("DELETE", "/api/devices/" + encodeURIComponent(d.id));
          if (r.ok) { row.remove(); say(`${d.name || "Device"} signed out`); } else say(errText(r, "Couldn't remove it."));
        });
        box.append(row);
      });
    });
    const usersBox = el.querySelector(".acct-users");   // found now: Settings moves these cards into its groups, out of `el`
    if (admin) api("GET", "/api/users").then((res) => {
      const box = usersBox;
      if (!box) return;
      const list = Array.isArray(res.j) ? res.j : res.j.users || [];
      if (!res.ok) { box.innerHTML = `<p class="acct-empty">Couldn't load people.</p>`; return; }
      box.innerHTML = "";
      list.forEach((p) => {
        const me = p.id === u.id, fixed = me || !boss || rank(p.role) >= rank(u.role);
        const opts = rolesBelow(u.role);
        const row = h(`<div class="acct-person" data-user-id="${esc(p.id)}"><div class="acct-row">
          <div><b>${esc(p.name)}${me ? " <em>(you)</em>" : ""}</b><span>${p.pending || p.invited ? `Invite not used yet${p.invite && p.invite.code ? ` · <code>${esc(p.invite.code)}</code>` : ""}` : roleName[p.role] || ""}</span></div>
          ${fixed ? `<span class="acct-chip">${esc(roleName[p.role] || "")}</span>` : `<label class="acct-switch" title="Lets them use Prowlarr, upload and edit the library"><input type="checkbox" data-perm="canAddToServer"${perm(p, "canAddToServer") ? " checked" : ""}><i></i><span>Can add to server</span></label>
            <select class="acct-role" aria-label="Role for ${esc(p.name)}">${opts.map((r) => `<option value="${r}"${p.role === r ? " selected" : ""}>${roleName[r]}</option>`).join("")}</select>
            <button type="button" class="acct-ghost sm">Remove</button>`}</div>
          ${me || rank(p.role) >= rank(u.role) ? "" : `<div class="acct-row-extra acct-mount" data-acct-mount="user" data-user-id="${esc(p.id)}"></div>`}</div>`);
        row.querySelector("select")?.addEventListener("change", async (e) => {
          const r = await api("PATCH", "/api/users/" + encodeURIComponent(p.id), { role: e.target.value });
          if (r.ok) { p.role = e.target.value; const sub = row.querySelector(".acct-row > div > span"); if (sub && !(p.pending || p.invited)) sub.textContent = roleName[p.role]; { const fresh = r.j.user || r.j; if (fresh && (fresh.perms || fresh.permissions)) p.perms = fresh.perms || fresh.permissions; else p.perms = null; row.querySelector("[data-perm]").checked = perm(p, "canAddToServer"); } say(`${p.name} is now ${/^[aeiou]/.test(roleName[p.role].toLowerCase()) ? "an" : "a"} ${roleName[p.role].toLowerCase()}`); }
          else { e.target.value = p.role; say(errText(r, "Couldn't change the role.")); }
        });
        row.querySelector("[data-perm]")?.addEventListener("change", async (e) => {
          const r = await api("PATCH", "/api/users/" + encodeURIComponent(p.id), { perms: { canAddToServer: e.target.checked } });
          if (r.ok) { p.perms = Object.assign({}, permsOf(p), { canAddToServer: e.target.checked }); say(e.target.checked ? `${p.name} can add to the server` : `${p.name} can no longer add to the server`); }
          else { e.target.checked = !e.target.checked; say(errText(r, "Couldn't change that.")); }
        });
        row.querySelector("button")?.addEventListener("click", () => confirmTyped({
          title: `Remove ${p.name}`, word: p.name, button: "Remove", html: `<b>${esc(p.name)}</b> will be signed out everywhere, and their profiles and watch history on this server will be removed.`,
          run: async () => { const r = await api("DELETE", "/api/users/" + encodeURIComponent(p.id)); if (!r.ok) return errText(r, "Couldn't remove them."); row.remove(); say(`${p.name} removed`); } }));
        box.append(row);
      });
      announce(el, u, list);
    });
  }
  function section() { const el = document.createElement("div"); el.className = "acct-sections"; mounted.add(el); fillAccount(el); return el; }
  function mountSettings(body) { if (ENABLED) body.prepend(section()); }
  function renderPage(app) {
    const page = h(`<div class="manage fade-in"><h1>Account</h1><p class="sub">Your sign-in, your devices and who else can use this server.</p><div class="tab-body"></div></div>`);
    app.append(page);
    if (ENABLED) page.querySelector(".tab-body").append(section());
    else page.querySelector(".tab-body").append(h(`<section class="set-card"><p class="hint">Accounts aren't available on this server yet. Update Nimbus on the server.</p></section>`));
  }

  // The native app hands over a scanned nimbus://pair link here.
  function claimLink(link) {
    try {
      const q = new URLSearchParams(String(link).split("?")[1] || "");
      const code = q.get("c") || "", urls = (q.get("u") || "").split(",").filter(Boolean);
      const root = document.getElementById("acct");
      if (AUTH && AUTH.local && urls[0]) { location.href = urls[0].replace(/\/$/, "") + "/#/pair?c=" + code; return; }
      if (root && root._go) root._go("connect", { code });
    } catch {}
  }

  window.NimbusAccount = {
    gate, gated, load, mountSettings, renderPage, claimLink, nudgeCard, createAccount, refresh: refreshMounted, paint: (p) => paintPill(p || null),
    enabled: () => ENABLED, state: () => AUTH,
    isMember: () => !!(ENABLED && AUTH && AUTH.user && !perm(AUTH.user, "canAddToServer")),   // "can't add to the server"
    rank, can: (k) => !!(ENABLED && AUTH && AUTH.user && perm(AUTH.user, k)),
    isServer: () => !!(ENABLED && AUTH && AUTH.local && AUTH.setup),
    _flow: flow, _pair: pairDialog, _strength: strength,
  };
})();
