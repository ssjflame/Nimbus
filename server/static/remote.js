/* Settings → Remote access (server: remote.py). Only shown on the computer running Nimbus. */
window.NimbusRemote = (() => {
  const onHost = () => ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  async function api(path, body) {
    const r = await fetch("/api/remote/" + path, body === undefined ? { cache: "no-store" }
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Couldn't reach Nimbus");
    return j;
  }
  const MODES = [["off", "Off", "Only this computer."],
    ["tailscale", "Tailscale", "Your own devices, anywhere, through the free Tailscale app. Nothing is opened to the internet."],
    ["portforward", "Port forwarding", "Reach Nimbus from anywhere through a rule on your router. Always encrypted (HTTPS)."]];

  function mountSettings(after) {
    if (!onHost() || !after || document.getElementById("remoteSettings")) return;
    const card = h(`<section class="set-card rem-card" id="remoteSettings">
      <h3>Remote access <span class="rem-chip"></span></h3>
      <p class="set-sub">Watch from your phone or another computer. Your server is your account: nothing goes through anyone else.</p>
      <div class="rem-modes" role="radiogroup" aria-label="Remote access">${MODES.map(([v, l]) =>
        `<button type="button" class="rem-mode" role="radio" data-mode="${v}">${l}</button>`).join("")}</div>
      <p class="set-sub rem-mode-sub"></p>
      <label class="rem-check"><input type="checkbox" data-lan> <span>Also allow devices on my home Wi-Fi</span></label>
      <label class="rem-check rem-auto-check" hidden><input type="checkbox" data-automap> <span>Set up my router automatically</span></label>
      <form class="fa-form rem-pf" autocomplete="off" hidden>
        <div class="field"><label for="remHost">Your public address</label>
          <input id="remHost" name="publicHost" type="text" placeholder="203.0.113.7 or home.example.org" spellcheck="false"></div>
        <div class="field"><label for="remPort">HTTPS port</label>
          <input id="remPort" name="port" type="number" min="1024" max="65535"></div>
        <div class="fa-btns"><button class="btn btn-accent" type="submit">Save</button>
          <button class="small-btn ghost" type="button" data-test>Test</button>
          <button class="small-btn ghost" type="button" data-ip>Find my public address</button></div>
      </form>
      <div class="rem-info"></div>
      <p class="set-sub rem-msg" role="status"></p>
    </section>`);
    after.after(card);
    const q = (s) => card.querySelector(s);
    const chip = q(".rem-chip"), info = q(".rem-info"), msg = q(".rem-msg"), pf = q(".rem-pf"), lan = q("[data-lan]"), auto = q("[data-automap]");
    let poll = null;
    let st = null;
    const say = (t, bad) => { msg.textContent = t || ""; msg.classList.toggle("rem-bad", !!bad); };

    function paint(j) {
      st = j;
      card.querySelectorAll(".rem-mode").forEach((b) => { const on = b.dataset.mode === j.mode; b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on)); });
      q(".rem-mode-sub").textContent = MODES.find((m) => m[0] === j.mode)[2];
      lan.checked = !!j.lan;
      pf.hidden = j.mode !== "portforward";
      q(".rem-auto-check").hidden = j.mode !== "portforward";
      auto.checked = j.autoMap !== false;
      const a = j.auto || {};
      // the router conversation takes a few seconds: keep looking until it has an answer
      clearTimeout(poll);
      if (j.mode === "portforward" && j.autoMap !== false && a.state === "off" && card.isConnected) poll = setTimeout(() => api("status").then(paint).catch(() => {}), 1500);
      if (document.activeElement !== pf.elements.publicHost) pf.elements.publicHost.value = j.publicHost || "";
      if (document.activeElement !== pf.elements.port) pf.elements.port.value = j.port;
      chip.innerHTML = j.mode === "off" && !j.lan ? `<span class="chip-na">off</span>` : `<span class="chip-ok">● on</span>`;
      const rows = [];
      (j.errors || []).forEach((e) => rows.push(`<p class="rem-warn">${esc(e)}</p>`));
      if (j.mode === "tailscale" && !j.tailscale.ip) rows.push(`<p class="rem-warn">${j.tailscale.installed
        ? "Tailscale is installed but not connected. Open it and sign in."
        : "Install the free Tailscale app on this computer and on your phone, and sign in to both with the same account."}</p>`);
      if (j.mode === "portforward") {
        if (!j.authEnforced) rows.push(`<p class="rem-warn">Nimbus stays closed to the internet until accounts are set up, so strangers can never browse your library.</p>`);
        const manual = a.state !== "mapped";
        if (a.state === "mapped") rows.push(`<p class="rem-ok"><b>Router configured automatically ✓</b>
          <span>${esc(a.router || "Your router")} now sends port <code>${a.externalPort}</code> to this computer (${esc(a.method)}). Nimbus keeps it renewed and removes it when you turn this off.</span></p>`);
        else if (a.state === "cgnat") rows.push(`<p class="rem-warn"><b>Port forwarding can’t work on this connection.</b>
          ${a.cgnat ? "Your internet provider shares one public address between many homes (carrier-grade NAT)"
            : "Your router sits behind another router (double NAT)"}: its outside address is <code>${esc(a.externalIp)}</code>, which the internet can’t reach.
          <button class="small-btn" type="button" data-use-ts>Use Tailscale instead</button></p>`);
        else if (a.state === "failed") rows.push(`<p class="rem-warn"><b>${a.refused ? "Your router didn’t allow it" : "Your router didn’t answer"} — add this rule manually.</b>
          ${a.refused ? "" : "Automatic setup needs UPnP or NAT-PMP switched on in the router. "}<button class="small-btn ghost" type="button" data-retry>Try again</button></p>`);
        else if (j.autoMap !== false) rows.push(`<p class="set-sub rem-working">Asking your router to open the port…</p>`);
        if (manual && a.state !== "cgnat") rows.push(`<div class="rem-rule"><b>Router rule to add</b>
          <span>Protocol <code>TCP</code></span><span>Outside port <code>${j.rule.externalPort}</code></span>
          <span>Send to <code>${esc(j.rule.internalIp || "this computer")}</code> port <code>${j.rule.internalPort}</code></span></div>
          <p class="set-sub">Look for “Port forwarding” or “Virtual server” in your router’s settings. To check it works, turn Wi-Fi off on your phone and open the address below over mobile data.</p>`);
        if (!manual && !j.publicHost) rows.push(`<p class="set-sub">Home internet addresses can change. If yours does, Nimbus picks up the new one from the router; a free dynamic-DNS name in “Your public address” keeps one address for good.</p>`);
        if (j.publicIp && !j.publicHost) rows.push(`<p class="set-sub">Your public address looks like <code>${esc(j.publicIp)}</code>.</p>`);
      }
      if (j.urls.length) rows.push(`<div class="rem-urls"><b>Addresses for your other devices</b>${j.urls.map((u) =>
        `<span><code>${esc(u.url)}</code> <em>${u.kind === "lan" ? "home Wi-Fi" : u.kind === "tailscale" ? "Tailscale" : "anywhere"}</em></span>`).join("")}</div>`);
      if (j.fingerprint) rows.push(`<p class="set-sub rem-fp">Security fingerprint <code>${esc(j.fingerprint.slice(0, 16).replace(/(.{4})(?=.)/g, "$1 "))}…</code>
        <button class="small-btn ghost" type="button" data-regen>New certificate</button></p>`);
      if (j.test) rows.push(`<p class="${j.test.ok ? "set-sub" : "rem-warn"}">${esc(j.test.detail)}</p>`);
      info.innerHTML = rows.join("");
      const retry = info.querySelector("[data-retry]"), useTs = info.querySelector("[data-use-ts]");
      if (retry) retry.onclick = async () => { say("Asking your router…"); try { paint(await api("automap", {})); say(""); } catch (e) { say(e.message, true); } };
      if (useTs) useTs.onclick = () => save({ mode: "tailscale" });
      const regen = info.querySelector("[data-regen]");
      if (regen) regen.onclick = async () => {
        if (!confirm("Make a new certificate? Devices you've already connected over HTTPS will need to pair again.")) return;
        try { paint(await api("cert", { regenerate: true })); say("New certificate made."); } catch (e) { say(e.message, true); }
      };
    }
    const save = async (body, done) => { try { paint(await api("settings", body)); say(done || "Saved."); } catch (e) { say(e.message, true); api("status").then(paint).catch(() => {}); } };
    card.querySelectorAll(".rem-mode").forEach((b) => { b.onclick = () => save({ mode: b.dataset.mode }); });
    lan.onchange = () => save({ lan: lan.checked });
    auto.onchange = () => save({ autoMap: auto.checked });
    pf.onsubmit = (e) => { e.preventDefault(); save({ publicHost: pf.elements.publicHost.value, port: Number(pf.elements.port.value) }); };
    q("[data-test]").onclick = async () => { say("Testing…"); try { const t = await api("test", {}); paint(await api("status")); say(t.ok ? "Reachable." : ""); } catch (e) { say(e.message, true); } };
    q("[data-ip]").onclick = async () => {
      if (!st.ipLookupUrl) {
        const u = prompt("Nimbus asks a lookup website for your public address. Which one should it use?", "https://api.ipify.org");
        if (!u) return;
        try { paint(await api("settings", { ipLookupUrl: u })); } catch (e) { return say(e.message, true); }
      }
      say("Looking up…");
      try { const r = await api("publicip", {}); if (!pf.elements.publicHost.value) pf.elements.publicHost.value = r.ip; paint(await api("status")); say("Found " + r.ip + ". Press Save to use it."); } catch (e) { say(e.message, true); }
    };
    api("status").then(paint).catch((e) => say(e.message, true));
  }
  return { mountSettings, onHost };
})();
