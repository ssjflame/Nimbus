/* "Keep Nimbus available" — only inside the Nimbus Mac app, on the Mac that runs the library.
   - A one-time step after the owner account exists: open at login + keep sharing in the background (on by default,
     one tap to decline).
   - A card on the Account page: Open at login, Keep sharing when the window is closed, Stay awake while another
     device is watching, and who is connected right now (GET /api/presence).
   The app keeps `window.NimbusApp.alwaysOn` up to date and fires `nimbus:alwayson`. */
(function () {
  "use strict";
  const app = () => window.NimbusApp || {};
  const ao = () => app().alwaysOn || null;
  const isServer = () => !app().client || app().client.mode !== "client";
  const usable = () => !!(app().native && ao() && ao().available && isServer());
  const post = (m) => { try { window.webkit.messageHandlers.nimbus.postMessage(m); return true; } catch (e) { return false; } };
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const h = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const getJSON = async (u) => { try { const r = await fetch(u, { cache: "no-store" }); return r.ok ? await r.json() : null; } catch (e) { return null; } };

  /* ------------------------------------------------------------ who is connected right now */
  const VIA = { lan: "Same Wi-Fi", tailscale: "Tailscale", public: "Internet", loopback: "This Mac" };
  function ago(s) { return s < 45 ? "just now" : s < 3600 ? Math.round(s / 60) + " min ago" : "a while ago"; }
  function presenceHTML(p) {
    if (!p) return `<p class="ao-none">Couldn't check who is connected.</p>`;
    const head = p.reach === "none"
      ? `<p class="ao-none">Other devices can't reach this Mac yet. Turn on <b>Remote access</b> in Settings to share on your Wi-Fi or away from home.</p>`
      : "";
    if (!p.devices.length) return head + `<p class="ao-none">${p.reach === "none" ? "" : "No other devices are connected right now."}</p>`;
    return head + `<ul class="ao-list">` + p.devices.map((d) => `<li class="ao-dev${d.streaming ? " on" : ""}">
        <span class="ao-dot" aria-hidden="true"></span>
        <span class="ao-dev-main"><b>${esc(d.name)}</b>${d.user ? `<em>${esc(d.user)}</em>` : ""}
          <small>${esc(VIA[d.via] || d.via || "")} · ${d.streaming ? (d.activity === "download" ? "downloading now" : "watching now") : "active " + ago(d.idle)}</small></span>
      </li>`).join("") + `</ul>`;
  }

  /* ------------------------------------------------------------ the card on the Account page */
  let pollTimer = null;
  function card() {
    const a = ao();
    const approval = a.loginItemStatus === "needsApproval";
    const el = h(`<section class="set-card acct-set ao-card" id="alwaysOn"><h3>Keep Nimbus available</h3>
      <p class="hint">Other devices can only use this library while Nimbus is running on this Mac.</p>
      <label class="ao-row"><input type="checkbox" class="ao-login"${a.loginItem ? " checked" : ""}>
        <span><b>Open at login</b><small>Starts quietly in the menu bar when you log in to this Mac.</small></span></label>
      <p class="ao-warn" ${approval ? "" : "hidden"}>macOS is waiting for your OK: open <b>System Settings → General → Login Items</b> and allow Nimbus.</p>
      <label class="ao-row"><input type="checkbox" class="ao-keep"${a.keepSharing ? " checked" : ""}>
        <span><b>Keep sharing when the window is closed</b><small>Nimbus stays in the menu bar. Choose Quit Nimbus there to stop sharing.</small></span></label>
      <label class="ao-row"><input type="checkbox" class="ao-awake"${a.stayAwake ? " checked" : ""}>
        <span><b>Stay awake while another device is watching</b><small>Only while a stream, download or conversion is running. An idle Mac sleeps as usual.</small></span></label>
      <p class="ao-note">A Mac that is asleep, shut down or has its lid closed can't share. For a laptop, keep it plugged in with the lid open, or turn on <b>Wake for network access</b> in System Settings → Battery → Options.</p>
      <h4 class="ao-h">Connected right now</h4>
      <div class="ao-now" aria-live="polite"><p class="ao-none">Checking…</p></div></section>`);
    el.querySelector(".ao-login").onchange = (e) => post({ action: "setLoginItem", on: e.target.checked });
    el.querySelector(".ao-keep").onchange = (e) => post({ action: "setBackgroundMode", keepSharing: e.target.checked });
    el.querySelector(".ao-awake").onchange = (e) => post({ action: "setBackgroundMode", stayAwake: e.target.checked });
    const now = el.querySelector(".ao-now");
    const refresh = async () => {
      if (!document.body.contains(el)) { clearInterval(pollTimer); pollTimer = null; return; }
      now.innerHTML = presenceHTML(await getJSON("/api/presence"));
    };
    clearInterval(pollTimer);
    pollTimer = setInterval(refresh, 15000);
    setTimeout(refresh, 0);   // after the card is in the page
    return el;
  }

  let lastRoot = null;
  function mount(root) {
    if (!root) return;
    root.querySelector("#alwaysOn")?.remove();
    if (!usable()) return;
    const c = card();
    const dev = root.querySelector("#thisDevice");
    if (dev) dev.after(c); else root.append(c);
  }
  document.addEventListener("nimbus:account-rendered", (e) => {
    lastRoot = e.detail && e.detail.root;
    // only people who run the server see this (owner / co-owner, or before accounts exist)
    const me = e.detail && e.detail.me;
    if (me && me.role && !/^(owner|coowner)$/.test(me.role)) { lastRoot && lastRoot.querySelector("#alwaysOn")?.remove(); return; }
    mount(lastRoot);
    setTimeout(maybeAsk, 1500);
  });

  /* ------------------------------------------------------------ the one-time step */
  let asking = false;
  function blocked() {   // never on top of the player, a title window, another sheet or the sign-in screens
    if (document.querySelector(".player.open, .modal-wrap.open, .kb-overlay, dialog[open], #acct, .ao-ask")) return true;
    for (const el of document.elementsFromPoint(innerWidth / 2, innerHeight / 2)) {   // anything big and fixed over the page
      for (let n = el; n && n !== document.body && n.nodeType === 1; n = n.parentElement) {
        if (getComputedStyle(n).position === "fixed") {
          const r = n.getBoundingClientRect();
          if (r.width >= innerWidth * 0.7 && r.height >= innerHeight * 0.7) return true;
          break;
        }
      }
    }
    return false;
  }
  async function maybeAsk() {
    if (asking || !usable() || ao().asked || ao().loginItem) return;
    asking = true;
    const st = await getJSON("/api/auth/state");
    asking = false;
    // ask once an owner account exists on this Mac (that is when other devices start depending on it)
    if (!st || !st.setup || !st.local || !usable() || ao().asked) return;
    if (blocked()) { setTimeout(maybeAsk, 8000); return; }
    show();
  }
  function show() {
    if (document.querySelector(".ao-ask")) return;
    const el = h(`<div class="ao-ask" role="dialog" aria-modal="true" aria-labelledby="aoAskT"><div class="ao-ask-card">
      <p class="ao-kicker">One more thing</p>
      <h2 id="aoAskT">Keep Nimbus available</h2>
      <p class="ao-ask-sub">Your phone, TV and the people you share with can only reach this library while Nimbus is running on this Mac.</p>
      <label class="ao-row ao-ask-row"><input type="checkbox" class="ao-ask-on" checked>
        <span><b>Open at login and keep sharing in the background</b><small>Nimbus starts quietly in the menu bar and keeps running when you close the window. It only keeps the Mac awake while someone is watching.</small></span></label>
      <div class="ao-ask-btns">
        <button type="button" class="acct-primary ao-ask-ok">Continue</button>
        <button type="button" class="acct-ghost ao-ask-no">Not now</button>
      </div>
      <p class="ao-ask-foot">You can change this any time in Settings → Account → Keep Nimbus available.</p></div></div>`);
    const close = () => { el.classList.add("out"); setTimeout(() => el.remove(), 180); document.removeEventListener("keydown", onKey, true); };
    const decline = () => { post({ action: "setBackgroundMode", asked: true }); close(); };
    const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); decline(); } };
    el.querySelector(".ao-ask-ok").onclick = () => {
      if (el.querySelector(".ao-ask-on").checked) {
        post({ action: "setBackgroundMode", keepSharing: true, asked: true });
        post({ action: "setLoginItem", on: true });
      } else post({ action: "setBackgroundMode", asked: true });
      close();
    };
    el.querySelector(".ao-ask-no").onclick = decline;
    document.addEventListener("keydown", onKey, true);
    document.body.append(el);
    requestAnimationFrame(() => el.classList.add("in"));
    el.querySelector(".ao-ask-ok").focus();
  }

  document.addEventListener("nimbus:alwayson", () => { if (lastRoot && document.body.contains(lastRoot)) mount(lastRoot); setTimeout(maybeAsk, 1200); });
  document.addEventListener("nimbus:device", () => { if (lastRoot && document.body.contains(lastRoot)) mount(lastRoot); });
  document.addEventListener("nimbus:auth-changed", () => setTimeout(maybeAsk, 1500));
  window.addEventListener("hashchange", () => setTimeout(maybeAsk, 1500));
  if (ao()) setTimeout(maybeAsk, 2500); else post({ action: "getBackgroundMode" });

  window.NimbusAlwaysOn = { mount, maybeAsk, show };
})();
