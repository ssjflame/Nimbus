/* Server core: Rust (the default) or Python (the fallback, kept for one more release).
   - Settings → Advanced "Server core" card, only in the Nimbus Mac app on the Mac that runs the library. The app keeps
     `window.NimbusApp.serverCore` ({chosen, active, rustAvailable, override?, fallback?}) up to date and fires
     `nimbus:servercore`; the card posts {action: "setServerCore", core} and the app restarts the server with it.
   - Anywhere: a route the Rust core doesn't have yet answers 404 {"unported": true}; the user gets one friendly
     message per feature instead of a broken page.
   NimbusCore.mountSettings(body) */
window.NimbusCore = (() => {
  "use strict";
  const app = () => window.NimbusApp || {};
  const info = () => app().serverCore || null;
  const isServer = () => !app().client || app().client.mode !== "client";
  const post = (m) => { try { window.webkit.messageHandlers.nimbus.postMessage(m); return true; } catch (e) { return false; } };
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const say = (msg) => { if (typeof window.toast === "function") window.toast(msg); else console.warn(msg); };

  /* ------------------------------------------------------------ "not on the Rust core yet" */
  const told = new Set();
  const rawFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    const p = rawFetch(input, init);
    p.then((r) => {
      if (r.status !== 404 || !(r.headers.get("content-type") || "").includes("json")) return;
      let path = "";
      try { path = new URL(typeof input === "string" ? input : input.url, location.href).pathname; } catch (e) { return; }
      if (!path.startsWith("/api/")) return;
      r.clone().json().then((j) => {
        if (!j || !j.unported) return;
        const key = path.split("/").slice(0, 3).join("/");   // one message per feature, not per request
        if (told.has(key)) return;
        told.add(key);
        say(info() && info().active === "rust"
          ? "This isn't on the Rust core yet — Python is still there for now: Settings → This server → Server core."
          : "This isn't available on this server yet.");
      }).catch(() => {});
    }).catch(() => {});
    return p;
  };

  /* ------------------------------------------------------------ Settings → Advanced card */
  let body = null;
  function cardHTML(c) {
    const active = c.active === "rust" ? "Rust" : c.fallback ? "Python (fallback)" : "Python";
    const lock = c.override ? ` disabled` : "";
    const noRust = !c.rustAvailable;
    return `<section class="set-card core-card" id="coreSettings"><h3>Server core</h3>
      <p class="set-sub">The engine that runs this Mac's library. Rust is the default: faster and lighter. Python is the older engine, kept for one
        more release as a safety net. If the Rust core won't start or keeps stopping, Nimbus switches to Python by itself and says why.</p>
      <label class="ao-row"><input type="radio" name="nimbusCore" value="rust"${c.chosen === "rust" ? " checked" : ""}${lock}${noRust ? " disabled" : ""}>
        <span><b>Rust</b><small>${noRust ? "Not included in this build." : "Recommended. Same library, same data, much faster."}</small></span></label>
      <label class="ao-row"><input type="radio" name="nimbusCore" value="python"${c.chosen !== "rust" ? " checked" : ""}${lock}>
        <span><b>Python</b><small>The older engine. Going away once Rust has proved itself.</small></span></label>
      <p class="set-sub core-now">Running now: <b>${esc(active)}</b>${c.override ? ` · set by NIMBUS_CORE=${esc(c.override)}` : ""}</p>
      ${c.fallback ? `<p class="ao-warn">Running on the Python fallback: ${esc(c.fallback)}. Choose Rust again to retry, and please <a class="link-btn" href="https://github.com/ssjflame/Nimbus/issues/new?title=${encodeURIComponent("Rust core fell back to Python: " + c.fallback)}" target="_blank" rel="noopener">tell us why</a>.</p>` : ""}
      </section>`;
  }
  function render() {
    if (!body || !document.body.contains(body)) return;
    const old = document.getElementById("coreSettings");
    const c = info();
    if (!c || !app().native || !isServer() || !c.bundled) { if (old) old.remove(); return; }
    const card = el(cardHTML(c));
    card.querySelectorAll('input[name="nimbusCore"]').forEach((r) => {
      r.onchange = () => {
        if (!r.checked) return;
        card.querySelector(".core-now").innerHTML = `Restarting the server with the <b>${r.value === "rust" ? "Rust" : "Python"}</b> core…`;
        post({ action: "setServerCore", core: r.value });
      };
    });
    if (old) old.replaceWith(card); else body.append(card);
  }
  function mountSettings(b) {
    body = b;
    if (info()) render(); else post({ action: "getServerCore" });
  }

  let warned = false;
  document.addEventListener("nimbus:servercore", () => {
    render();
    const c = info();
    if (c && c.fallback && !warned) { warned = true; say("The Rust core had a problem, so Nimbus is using Python for now."); }
  });
  if (app().native) post({ action: "getServerCore" });
  return { mountSettings };
})();
