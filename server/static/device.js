/* "This device" — only inside the Nimbus Mac app (window.NimbusApp.native).
   - Account page: a card saying whether this Mac is the server or connected to one, with Switch server / Sign out /
     "Also use this Mac as a server", or (on the server) a way to connect this Mac to another server instead.
   - Connect screens: servers found on the Wi-Fi appear as chips under the "Server address" box.
   The app keeps `window.NimbusApp.client`, `.lanServers`, `.alsoServe` up to date and fires `nimbus:device`. */
(function () {
  "use strict";
  const app = () => window.NimbusApp || {};
  const native = () => !!(app().native && app().canSwitchServer);
  const post = (m) => { try { window.webkit.messageHandlers.nimbus.postMessage(m); return true; } catch (e) { return false; } };
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const h = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };

  function normAddr(v) {
    v = String(v || "").trim();
    if (!v) return "";
    if (/^nimbus:\/\//i.test(v)) return v;
    if (!/^https?:\/\//i.test(v)) v = "http://" + v;
    try { const u = new URL(v); if (!u.port && u.protocol === "http:" && !/\./.test(u.hostname.replace(/\.local$/, ""))) u.port = "8000"; return u.origin; } catch (e) { return ""; }
  }

  /* ------------------------------------------------------------ the card on the Account page */
  function card() {
    const c = app().client || { mode: "server" };
    if (c.mode === "client") {
      const el = h(`<section class="set-card acct-set dev-card" id="thisDevice"><h3>This device</h3>
        <p class="hint">This Mac is showing <b>${esc(c.server || "another server")}</b>'s library${c.url ? ` at <span class="dev-url">${esc(c.url)}</span>` : ""}.${c.pinned ? " The secure connection is locked to that server." : ""}</p>
        ${c.via === "anywhere" ? `<p class="hint dev-via"><b>${esc(c.label || "Connected · Anywhere")}</b> — you're away from that device's network, so Nimbus is going through its encrypted remote connection. It switches back by itself when you're home.</p>` : ""}
        <label class="dev-row"><input type="checkbox" class="dev-also"${app().alsoServe ? " checked" : ""}><span><b>Also use this Mac as a server</b><small>Keeps this Mac's own library running in the background for other devices.</small></span></label>
        <div class="dev-actions">
          <button type="button" class="acct-ghost sm dev-switch">Switch server</button>
          <button type="button" class="acct-ghost sm dev-out">Sign out of this server</button>
        </div></section>`);
      el.querySelector(".dev-also").onchange = (e) => post({ action: "alsoServe", on: e.target.checked });
      el.querySelector(".dev-switch").onclick = () => { if (confirm("Go back to this Mac's own library? You can reconnect later without signing in again.")) post({ action: "switchServer" }); };
      el.querySelector(".dev-out").onclick = () => { if (confirm(`Sign this Mac out of ${c.server || "the server"}? It will be removed from the server's device list.`)) post({ action: "signOutDevice" }); };
      return el;
    }
    const el = h(`<section class="set-card acct-set dev-card" id="thisDevice"><h3>This device</h3>
      <p class="hint">This device shares its library with the devices you connect. To use it with another Nimbus library instead, enter that device's address.</p>
      <form class="dev-connect" novalidate>
        <input name="addr" type="text" inputmode="url" autocapitalize="off" autocorrect="off" spellcheck="false" placeholder="192.168.1.20:8000" aria-label="Server address">
        <button type="submit" class="acct-primary sm">Connect to that server</button>
      </form>
      <div class="dev-lan"></div><p class="dev-err hint" hidden></p></section>`);
    const f = el.querySelector("form"), err = el.querySelector(".dev-err");
    f.onsubmit = (e) => {
      e.preventDefault();
      const addr = normAddr(f.addr.value);
      err.hidden = true;
      if (!addr) { err.textContent = "Enter the server's address, like 192.168.1.20:8000."; err.hidden = false; return; }
      if (addr === location.origin) { err.textContent = "That's this Mac."; err.hidden = false; return; }
      if (/^nimbus:/i.test(addr)) post({ action: "pairLink", link: addr });
      else post({ action: "connectServer", url: addr, hash: "#/signin" });
    };
    f.addr.addEventListener("focus", () => post({ action: "browseServers" }), { once: true });
    chips(el.querySelector(".dev-lan"), f.addr);
    return el;
  }

  function mount(root) {
    if (!native() || !root) return;
    root.querySelector("#thisDevice")?.remove();
    root.append(card());
  }
  let lastRoot = null;
  document.addEventListener("nimbus:account-rendered", (e) => { lastRoot = e.detail && e.detail.root; mount(lastRoot); });

  /* ------------------------------------------------------------ servers on this Wi-Fi → chips under an address box */
  function chips(box, input) {
    if (!box || !input) return;
    const here = location.origin;
    const list = (app().lanServers || []).filter((s) => s && s.url && s.url !== here);
    box.innerHTML = list.length ? `<span class="dev-lan-label">On this Wi-Fi</span>` + list.map((s, i) =>
      `<button type="button" class="dev-lan-chip" data-i="${i}" title="${esc(s.url)}">${esc(s.name || s.url)}</button>`).join("") : "";
    box.querySelectorAll(".dev-lan-chip").forEach((b) => (b.onclick = () => {
      input.value = list[+b.dataset.i].url.replace(/^http:\/\//, "");
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.focus();
    }));
  }
  // account.js's Connect / Sign in screens (their "Server address" box only exists on the server's own screen)
  function decorateFlow() {
    if (!native()) return;
    document.querySelectorAll(".acct-card input[name=addr]").forEach((input) => {
      let box = input.closest("label")?.parentElement.querySelector(".dev-lan");
      if (!box) {
        box = h(`<div class="dev-lan"></div>`);
        input.closest("label").after(box);
        post({ action: "browseServers" });
      }
      chips(box, input);
    });
  }
  if (app().native) {
    new MutationObserver(() => {
      // Before an account exists, account.js draws its card without announcing it: add ours next to it.
      const set = document.querySelector(".acct-set");
      if (set && set.parentElement && !document.querySelector("#thisDevice")) { lastRoot = set.parentElement; mount(lastRoot); }
 if (document.querySelector(".acct-card input[name=addr]:not([data-dev])")) { document.querySelectorAll(".acct-card input[name=addr]").forEach((i) => (i.dataset.dev = "1")); decorateFlow(); }
    }).observe(document.documentElement, { childList: true, subtree: true });
  }
  document.addEventListener("nimbus:device", () => {
    decorateFlow();
    if (lastRoot && document.body.contains(lastRoot)) mount(lastRoot);
    document.querySelectorAll("#thisDevice .dev-lan").forEach((box) => chips(box, box.closest("section").querySelector("input[name=addr]")));
  });
  document.addEventListener("nimbus:connect-failed", () => {
    const err = document.querySelector("#thisDevice .dev-err");
    if (err) { err.textContent = "Couldn't use that address. Check it and try again."; err.hidden = false; }
  });

  const css = document.createElement("style");
  css.textContent = `
    .dev-card .dev-chip { font-size: 11px; letter-spacing: .06em; text-transform: uppercase; }
    .dev-card .dev-url { color: var(--text, #fff); word-break: break-all; }
    .dev-card .dev-row { display: flex; gap: 10px; align-items: flex-start; margin: 12px 0 4px; cursor: pointer; }
    .dev-card .dev-row input { margin-top: 3px; accent-color: var(--accent, #5ab8ff); }
    .dev-card .dev-row small { display: block; color: var(--muted, #9aa3ad); font-size: 12.5px; margin-top: 2px; }
    .dev-card .dev-actions, .dev-card .dev-connect { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 12px; min-width: 0; }
    .dev-card .dev-connect button, .dev-card .dev-actions button { flex: 0 0 auto; max-width: 100%; white-space: nowrap; }
    .dev-card { overflow-wrap: anywhere; }
    .dev-card .dev-connect input { flex: 1 1 220px; min-width: 0; height: 38px; padding: 0 12px; border-radius: var(--r-md, 8px);
      border: 1px solid var(--border, rgba(255,255,255,.14)); background: var(--bg, #0f1115); color: var(--text, #fff); font: inherit; }
    .dev-card .dev-connect input:focus { outline: 2px solid var(--accent, #5ab8ff); outline-offset: 1px; }
    .dev-lan { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 10px; }
    .dev-lan:empty { display: none; }
    .dev-lan-label { font-size: 12px; color: var(--muted, #9aa3ad); }
    .dev-lan-chip { height: 30px; padding: 0 12px; border-radius: 999px; border: 1px solid var(--border, rgba(255,255,255,.16));
      background: transparent; color: var(--text, #fff); font: inherit; font-size: 13px; cursor: pointer; }
    .dev-lan-chip:hover { border-color: var(--accent, #5ab8ff); color: var(--accent, #5ab8ff); }
    .dev-err { color: var(--danger, #ff6b6b) !important; margin-top: 8px; }`;
  document.head.append(css);

  window.NimbusDevice = { mount, normAddr };
})();
