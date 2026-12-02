/* VPN guard for downloads (server: vpnguard.py).
   - NimbusVPN.before(kind) is called by the Prowlarr Download button before a release goes to the torrent app.
   - A small "VPN on / off" pill sits in the Prowlarr sheets.
   - Settings → Downloads · VPN (only on the computer running Nimbus). */
window.NimbusVPN = (() => {
  const onHost = () => ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const say = (m) => { if (typeof toast === "function") toast(m); };
  const SHIELD = `<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="M12 3l7 3v5c0 4.6-2.9 8.3-7 10-4.1-1.7-7-5.4-7-10V6l7-3z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>`;
  const X = `<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg>`;
  let last = null;        // last status seen (for the pill and the "Switching on …" text)
  let allowed = false;    // "ask" mode: the person already answered this session

  async function api(path, body) {
    const r = await fetch("/api/vpn/" + path, body === undefined ? { cache: "no-store" }
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { const e = new Error(j.error || "Couldn't reach Nimbus"); e.status = r.status; throw e; }
    return j;
  }
  /* What happened when Nimbus tried to switch the VPN on, in plain words (server: connect() -> outcome). */
  function why(st) {
    const t = st.tried, app = st.targetApp, secs = st.wait || 25;
    if (!t) return "";
    if (st.outcome === "no-effect") return app
      ? `Nimbus asked macOS to connect ${t.name}, but ${app} kept it off. Open ${app} and press Connect there, then try again. To make this automatic, switch on auto-connect in ${app}’s own settings.`
      : `Nimbus asked macOS to connect “${t.name}” and nothing happened. Connect it in System Settings → VPN, then try again.`;
    if (st.outcome === "failed" || !st.started) return app && app !== t.name
      ? `macOS wouldn’t start ${t.name}. Open ${app} and connect there, then try again.`
      : `Nimbus couldn’t switch on ${t.name}. Connect it yourself, then try again.`;
    if (t.kind === "app") return `Nimbus opened ${t.name}, but it didn’t connect within ${secs} seconds. Press Connect in ${t.name}, then try again. To make this automatic, switch on auto-connect in ${t.name}’s own settings.`;
    return `${t.name} started connecting but wasn’t ready within ${secs} seconds. Give it a moment, then try again.`;
  }
  /* What Nimbus sees right now, for the Settings chip. */
  function found(j) {
    if (j.active) return label(j) + (j.interface ? " · " + j.interface : "");
    const t = j.target;
    if (!t) return j.meshOn ? `VPN off · ${j.meshOn} doesn’t count` : "VPN off · none found";
    return `VPN off · ${t.name} ${t.kind === "app" ? "installed, not connected" : (j.targetState || "not connected").toLowerCase()}`;
  }
  const label = (st) => st && st.active ? `VPN on${st.name ? " · " + st.name : ""}` : "VPN off";
  function remember(st) {
    if (!st || typeof st.active !== "boolean") return;
    last = Object.assign({}, last, st);
    document.querySelectorAll(".vpn-pill").forEach(paintPill);
  }
  async function refresh() { try { remember(await api("status")); } catch (e) { if (e.status === 403) last = null; } return last; }

  // ---------------------------------------------------------------- pill in the Prowlarr sheets
  let pillBusy = false;
  const canTap = () => !!(last && !last.active && last.canConnect && onHost());
  function paintPill(p) {
    if (!last || last.mode === "off" && !last.active) { p.hidden = true; return; }
    p.hidden = false;
    p.classList.toggle("on", !!last.active);
    p.classList.toggle("busy", pillBusy);
    p.classList.toggle("tap", !pillBusy && canTap());
    p.disabled = pillBusy || !canTap();
    p.innerHTML = `${SHIELD}<span>${pillBusy ? "Connecting…" : esc(label(last))}</span>`;
    p.title = last.active ? "Downloads go out through your VPN."
      : canTap() ? `Your VPN is off. Click to switch on ${last.target ? last.target.name : "your VPN"}.`
      : "Your VPN is off. Nimbus checks it again when you press Download.";
    p.setAttribute("aria-label", p.title);
  }
  async function tapPill() {
    if (pillBusy || !canTap()) return;
    pillBusy = true; document.querySelectorAll(".vpn-pill").forEach(paintPill);
    try {
      const j = await api("connect", {});
      pillBusy = false; remember(j);
      if (!j.active) say(j.tried ? why(j) : "No VPN is connected.");
    } catch (e) { say(e.message); }
    finally { pillBusy = false; document.querySelectorAll(".vpn-pill").forEach(paintPill); }
  }
  function addPill(sheet) {
    const h2 = sheet.querySelector(".prow-head h2");
    if (!h2 || sheet.querySelector(".vpn-pill")) return;
    const p = el(`<button type="button" class="vpn-pill" aria-live="polite" hidden></button>`);
    p.addEventListener("click", tapPill);
    h2.after(p);
    paintPill(p);
    refresh();
  }
  new MutationObserver((list) => {
    for (const m of list) for (const n of m.addedNodes) {
      if (n.nodeType !== 1) continue;
      const s = n.matches?.(".prow-sheet") ? n : n.querySelector?.(".prow-sheet");
      if (s) addPill(s);
    }
  }).observe(document.documentElement, { childList: true, subtree: true });

  // ---------------------------------------------------------------- the check before a download
  function sheet() {
    document.querySelector(".vpn-wrap")?.remove();
    const opener = document.activeElement;
    const wrap = el(`<div class="review-wrap vpn-wrap"><section class="review vpn-sheet" role="alertdialog" aria-modal="true" aria-labelledby="vpn-title" aria-describedby="vpn-text">
      <button class="md-close" type="button" data-x aria-label="Close">${X}</button>
      <div class="vpn-icon">${SHIELD}</div>
      <h2 id="vpn-title"></h2>
      <p class="rv-sub" id="vpn-text"></p>
      <div class="vpn-actions"></div></section></div>`);
    let done = null;
    const result = new Promise((res) => { done = res; });
    const close = (v) => { wrap.classList.remove("show"); document.removeEventListener("keydown", onKey, true); setTimeout(() => wrap.remove(), 220); opener?.focus?.(); done(v); };
    const onKey = (e) => {
      if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close({ go: false }); }
      if (e.key === "Tab") {
        const f = [...wrap.querySelectorAll("button:not([disabled]), a[href]")].filter((x) => x.offsetParent !== null);
        if (!f.length) return;
        const first = f[0], end = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); end.focus(); }
        else if (!e.shiftKey && document.activeElement === end) { e.preventDefault(); first.focus(); }
        else if (!wrap.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener("keydown", onKey, true);
    wrap.addEventListener("click", (e) => { if (e.target === wrap || e.target.closest("[data-x]")) close({ go: false }); });
    document.body.append(wrap);
    requestAnimationFrame(() => wrap.classList.add("show"));
    const q = (s) => wrap.querySelector(s);
    return {
      wrap, result, close,
      busy(text) {
        q("#vpn-title").textContent = text;
        q("#vpn-text").textContent = "This can take a few seconds.";
        q(".vpn-actions").innerHTML = `<span class="vpn-wait"><span class="dot-spin"></span> Waiting for the VPN…</span>`;
        wrap.classList.add("vpn-busy");
      },
      ask(st, onConnect) {
        wrap.classList.remove("vpn-busy");
        const name = st.target?.name || st.name || "";
        q("#vpn-title").textContent = "Your VPN isn’t connected";
        const app = onHost() ? st.targetApp || "" : "";
        q("#vpn-text").textContent = st.tried ? why(st)
          : st.canConnect ? `Nothing has been sent to your torrent app. Nimbus can switch on ${name} first.`
          : "Nothing has been sent to your torrent app. Connect your VPN, then try again.";
        const acts = q(".vpn-actions");
        acts.innerHTML = `<button type="button" class="btn btn-accent" data-connect>${st.canConnect ? "Connect VPN & retry" : "Check again"}</button>
          ${app ? `<button type="button" class="small-btn" data-open>Open ${esc(app)}</button>` : ""}
          <button type="button" class="small-btn" data-anyway>Download anyway once</button>
          ${onHost() ? `<a class="link-btn" href="#/settings?section=vpn" data-settings>Settings</a>` : ""}`;
        acts.querySelector("[data-connect]").onclick = onConnect;
        acts.querySelector("[data-anyway]").onclick = () => close({ go: true, anyway: true });
        const opn = acts.querySelector("[data-open]");
        if (opn) opn.onclick = async () => {
          try { await api("open", { app }); q("#vpn-text").textContent = `${app} is open. Press Connect there, then come back and press “${st.canConnect ? "Connect VPN & retry" : "Check again"}”.`; }
          catch (e) { q("#vpn-text").textContent = e.message; }
        };
        acts.querySelector("[data-settings]")?.addEventListener("click", () => { document.querySelectorAll(".review-wrap").forEach((w) => w !== wrap && w.remove()); close({ go: false }); });
        acts.querySelector("[data-connect]").focus();
      },
    };
  }

  /* Resolves {go, anyway}. go=false means nothing was sent. Never blocks a download because the check itself broke. */
  async function before(kind) {
    let ui = null, slow = null;
    const call = async (connect) => {
      const p = api("ensure", { kind, connect });
      const name = last?.target?.name || last?.name;
      const willConnect = connect || (last && last.mode === "require" && !last.active && last.canConnect);
      slow = setTimeout(() => { ui = ui || sheet(); ui.busy(willConnect && name ? `Switching on ${name}…` : "Checking your VPN…"); }, ui ? 0 : 450);
      try { return await p; } finally { clearTimeout(slow); }
    };
    let st;
    try { st = await call(false); } catch (e) { ui?.close({ go: true }); return { go: true }; }
    remember(st);
    if (st.ok || !st.applies) {
      if (ui) { ui.close({ go: true }); if (st.active) say(label(st)); }
      return { go: true };
    }
    if (st.mode === "ask" && allowed) { ui?.close({ go: true }); return { go: true, anyway: true }; }
    ui = ui || sheet();
    const retry = async () => {
      let again;
      try { again = await call(true); } catch (e) { ui.close({ go: true }); return; }
      remember(again);
      if (again.ok) { say(label(again)); ui.close({ go: true }); } else ui.ask(again, retry);
    };
    ui.ask(st, retry);
    const res = await ui.result;
    if (res.go && res.anyway && st.mode === "ask") allowed = true;
    return res;
  }

  // ---------------------------------------------------------------- Settings card
  const MODES = [["require", "Always", "Nimbus switches your VPN on before a download. If it can’t, nothing is sent."],
    ["ask", "Ask", "If your VPN is off, Nimbus asks what to do (once each time you open the app)."],
    ["off", "Off", "Downloads go to your torrent app without checking."]];

  function mountSettings(body, jump) {
    if (!onHost() || !body || document.getElementById("vpnSettings")) return;
    const card = el(`<section class="set-card vpn-card" id="vpnSettings">
      <h3>Downloads · VPN <span class="vpn-chip"></span></h3>
      <p class="set-sub">Check that a VPN is on before anything goes to your torrent app.</p>
      <div class="rem-modes vpn-modes" role="radiogroup" aria-label="VPN check">${MODES.map(([v, l]) =>
        `<button type="button" class="rem-mode" role="radio" data-mode="${v}">${l}</button>`).join("")}</div>
      <p class="set-sub vpn-mode-sub"></p>
      <div class="fa-form vpn-form">
        <div class="field"><label for="vpnTarget">VPN to switch on</label><select id="vpnTarget"></select></div>
        <div class="field"><label for="vpnWait">Wait up to</label><select id="vpnWait">${[10, 15, 25, 40, 60, 90].map((n) => `<option value="${n}">${n} seconds</option>`).join("")}</select></div>
      </div>
      <p class="set-sub vpn-hint"></p>
      <div class="vpn-row"><button type="button" class="small-btn" data-test>Connect now</button><button type="button" class="small-btn ghost" data-open hidden></button><span class="vpn-msg" role="status"></span></div>
      <details class="vpn-qbt">
        <summary>Stop downloads if the VPN drops <span class="vpn-qbt-chip"></span></summary>
        <p class="set-sub">Tie qBittorrent to the VPN’s network interface. If the VPN disconnects, qBittorrent has no connection at all until it’s back.</p>
        <ol class="vpn-steps"><li>qBittorrent → Settings → <b>Advanced</b>.</li><li><b>Network interface</b>: choose your VPN’s interface<span class="vpn-if"></span>.</li><li>Apply, then restart qBittorrent.</li></ol>
        <p class="set-sub">Or let Nimbus do it. In qBittorrent switch on Settings → <b>Web UI</b>, then fill this in:</p>
        <form class="fa-form vpn-qform" autocomplete="off">
          <div class="field"><label for="qbtUrl">qBittorrent Web UI address</label><input id="qbtUrl" name="url" type="url" placeholder="http://localhost:8080" spellcheck="false"></div>
          <div class="field"><label for="qbtUser">User name</label><input id="qbtUser" name="user" type="text" autocomplete="off" spellcheck="false"></div>
          <div class="field"><label for="qbtPass">Password</label><input id="qbtPass" name="pass" type="password" autocomplete="new-password"></div>
          <label class="rem-check vpn-keep"><input type="checkbox" name="keepBound"> <span>Keep it tied whenever I download (the interface name can change)</span></label>
          <div class="fa-btns vpn-qbtns"><button class="btn btn-accent" type="submit">Save</button>
            <button class="small-btn" type="button" data-bind>Bind qBittorrent to the VPN interface</button>
            <button class="small-btn ghost" type="button" data-unbind hidden>Undo</button>
            <button class="small-btn ghost" type="button" data-forget hidden>Forget</button></div>
        </form>
        <p class="set-sub vpn-qmsg" role="status"></p>
      </details>
    </section>`);
    const anchor = document.getElementById("prowlarrSettings");
    if (anchor) anchor.after(card); else body.append(card);
    const q = (s) => card.querySelector(s);
    const msg = q(".vpn-msg"), qmsg = q(".vpn-qmsg"), target = q("#vpnTarget"), wait = q("#vpnWait"), form = q(".vpn-qform");
    const tell = (node, t, bad) => { node.textContent = t || ""; node.classList.toggle("vpn-bad", !!bad); };
    let st = null;

    function paint(j) {
      st = j; remember(j);
      card.querySelectorAll(".rem-mode").forEach((b) => { const on = b.dataset.mode === j.mode; b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on)); });
      q(".vpn-mode-sub").textContent = MODES.find((m) => m[0] === j.mode)[2];
      q(".vpn-chip").innerHTML = j.active ? `<span class="chip-ok">● ${esc(label(j))}</span>` : `<span class="chip-na">${esc(found(j))}</span>`;
      const opts = [`<option value="">Automatic${j.target ? ` (${esc(j.target.name)})` : ""}</option>`]
        .concat(j.services.map((s) => `<option value="service:${esc(s.name)}">${esc(s.name)} · system VPN</option>`))
        .concat(j.apps.map((a) => `<option value="app:${esc(a)}">${esc(a)} · app</option>`));
      target.innerHTML = opts.join("");
      target.value = j.service ? "service:" + j.service : j.app ? "app:" + j.app : "";
      wait.value = String([10, 15, 25, 40, 60, 90].includes(j.wait) ? j.wait : 25);
      const off = j.mode === "off";
      q(".vpn-form").hidden = off; q(".vpn-row").hidden = off;
      const hint = q(".vpn-hint");
      hint.hidden = off;
      hint.textContent = j.platform !== "mac" ? "On this computer Nimbus can check the VPN but can’t switch it on."
        : !j.canConnect ? "No VPN found on this Mac. Install one, or add it under System Settings → VPN, and it will appear here."
        : j.target.kind === "app" ? `Nimbus opens ${j.target.name} and waits for it to connect. In ${j.target.name}’s own settings, switch on “connect when the app starts” so that happens by itself.`
        : j.targetApp ? `“${j.target.name}” is ${j.targetApp}’s VPN. Nimbus asks macOS to connect it, then opens ${j.targetApp} if that does nothing. ${j.targetApp} has the last word: if it stays off, press Connect in ${j.targetApp}, or switch on auto-connect in its settings.`
        : `Nimbus connects “${j.target.name}” from System Settings → VPN.`;
      if (!j.active && j.meshOn) hint.textContent += ` ${j.meshOn} is on, but it links your own devices and doesn’t hide downloads, so it doesn’t count.`;
      const ob = q("[data-open]"), oapp = j.targetApp || "";
      ob.hidden = off || j.active || !oapp; ob.textContent = oapp ? `Open ${oapp}` : "";
      q("[data-test]").textContent = j.active ? "Check again" : j.canConnect ? "Connect now" : "Check again";
      q(".vpn-if").textContent = j.interface ? ` (right now: ${j.interface})` : "";
      if (document.activeElement !== form.elements.url) form.elements.url.value = j.qbt.url || "";
      if (document.activeElement !== form.elements.user) form.elements.user.value = j.qbt.user || "";
      form.elements.pass.placeholder = j.qbt.hasPassword ? "saved" : "";
      form.elements.keepBound.checked = !!j.qbt.keepBound;
      q("[data-forget]").hidden = !j.qbt.configured;
      if (j.qbt.configured) qbt();
    }
    async function qbt() {
      try {
        const s = await api("qbt");
        const chip = q(".vpn-qbt-chip");
        chip.innerHTML = s.bound ? `<span class="chip-ok">● tied to ${esc(s.interface)}</span>` : "";
        q("[data-unbind]").hidden = !s.interface;
        if (!s.configured) return;
        tell(qmsg, s.error ? s.error : s.bound ? `qBittorrent only uses ${s.interface} (your VPN).`
          : s.interface ? `qBittorrent is tied to ${s.interface}, which isn’t your VPN right now${s.vpnInterface ? ` (${s.vpnInterface})` : ""}.`
          : "qBittorrent is reachable. It isn’t tied to the VPN yet.", !!s.error);
      } catch (e) { tell(qmsg, e.message, true); }
    }
    const save = (patch, node) => api("settings", patch).then((j) => { paint(j); return j; }).catch((e) => { tell(node || msg, e.message, true); throw e; });

    card.querySelector(".vpn-modes").addEventListener("click", (e) => {
      const b = e.target.closest(".rem-mode"); if (!b) return;
      tell(msg, ""); save({ mode: b.dataset.mode }).catch(() => {});
    });
    target.onchange = () => save({ target: target.value }).catch(() => api("status").then(paint));
    wait.onchange = () => save({ wait: Number(wait.value) }).catch(() => {});
    q("[data-test]").onclick = async (e) => {
      const b = e.currentTarget; b.disabled = true;
      tell(msg, st && !st.active && st.canConnect ? `Switching on ${st.target.name}…` : "Checking…");
      try {
        const j = await api("connect", {});
        paint(j);
        tell(msg, j.active ? `${label(j)}${j.interface ? " · " + j.interface : ""}` : j.tried ? why(j) : "No VPN is connected.", !j.active);
      } catch (err) { tell(msg, err.message, true); } finally { b.disabled = false; }
    };
    q("[data-open]").onclick = async () => {
      try { const r = await api("open", { app: st?.targetApp }); tell(msg, `${r.opened} is open. Press Connect there, then “Check again”.`); }
      catch (err) { tell(msg, err.message, true); }
    };
    form.onsubmit = async (e) => {
      e.preventDefault();
      const f = form.elements;
      try {
        await save({ qbt: { url: f.url.value, user: f.user.value, pass: f.pass.value, keepBound: f.keepBound.checked } }, qmsg);
        f.pass.value = ""; tell(qmsg, "Saved."); qbt();
      } catch (err) { /* shown */ }
    };
    form.elements.keepBound.onchange = () => { if (st?.qbt.configured) save({ qbt: { keepBound: form.elements.keepBound.checked } }, qmsg).catch(() => {}); };
    const bind = async (unbind, b) => {
      b.disabled = true; tell(qmsg, unbind ? "Undoing…" : "Tying qBittorrent to your VPN…");
      try {
        if (!st?.qbt.configured) await save({ qbt: { url: form.elements.url.value || "http://localhost:8080", user: form.elements.user.value, pass: form.elements.pass.value, keepBound: form.elements.keepBound.checked } }, qmsg);
        await api("qbt/bind", { unbind });
        await qbt();
        if (unbind) tell(qmsg, "qBittorrent can use any connection again.");
      } catch (err) { tell(qmsg, err.message, true); } finally { b.disabled = false; }
    };
    q("[data-bind]").onclick = (e) => bind(false, e.currentTarget);
    q("[data-unbind]").onclick = (e) => bind(true, e.currentTarget);
    q("[data-forget]").onclick = () => save({ qbt: { clear: true } }, qmsg).then(() => { tell(qmsg, "Forgotten."); q(".vpn-qbt-chip").innerHTML = ""; q("[data-unbind]").hidden = true; }).catch(() => {});

    api("status").then(paint).catch((e) => { tell(msg, e.message, true); });
    if (jump) requestAnimationFrame(() => card.scrollIntoView({ block: "start", behavior: "smooth" }));
  }

  return { before, mountSettings, refresh, status: () => last };
})();
