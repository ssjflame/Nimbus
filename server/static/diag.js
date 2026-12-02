/* Diagnostics (server: diag.py)
   1. If an OLD Nimbus server is answering this (new) page - it was left running through an update - say so plainly
      and reload when the new one is up, instead of letting pages fail with "Unknown endpoint".
   2. Unexpected server errors (HTTP 500 with "details") get a toast with a "Copy details" button.
   3. Settings -> Diagnostics: what this computer's Python / TLS / tools can do, with Copy. Host only. */
window.NimbusDiag = (() => {
  const onHost = () => ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const copy = async (text) => { try { await navigator.clipboard.writeText(text); return true; } catch {
    const ta = document.createElement("textarea"); ta.value = text; ta.style.cssText = "position:fixed;opacity:0"; document.body.append(ta);
    ta.select(); let ok = false; try { ok = document.execCommand("copy"); } catch {} ta.remove(); return ok; } };
  const rawFetch = window.fetch.bind(window);

  /* ---- 1. old server behind a new page ---- */
  let overlay = null, polling = false;
  function showRestarting() {
    if (overlay) return;
    overlay = el(`<div class="diag-restart" role="alertdialog" aria-live="assertive" aria-label="Nimbus is restarting">
      <div class="diag-restart-box"><div class="diag-spin" aria-hidden="true"></div>
      <h2>Nimbus is restarting its server…</h2>
      <p>An update was installed. This takes a few seconds and the page reloads by itself.</p>
      <p class="diag-restart-late" hidden>Still waiting. Quit Nimbus completely (⌘Q, and the <b>n</b> in the menu bar), then open it again.</p></div></div>`);
    document.body.append(overlay);
    setTimeout(() => { const l = overlay && overlay.querySelector(".diag-restart-late"); if (l) l.hidden = false; }, 25000);
  }
  async function checkServer() {
    try {
      const r = await rawFetch("/api/status", { cache: "no-store" });
      const j = await r.json();
      return !!(j && (j.build || j.server === "rust"));  // servers from before this check have no build id
    } catch { return null; }                           // not answering right now
  }
  async function watchOldServer() {
    if (polling) return; polling = true;
    let ok = await checkServer();
    if (ok !== false) { polling = false; return; }
    showRestarting();
    try { window.webkit?.messageHandlers?.nimbus?.postMessage({ action: "serverStale" }); } catch {}
    for (;;) {
      await new Promise((r) => setTimeout(r, 1500));
      ok = await checkServer();
      if (ok === true) { location.reload(); return; }
    }
  }

  /* ---- 2. unexpected errors: plain words + Copy details ---- */
  let lastToast = 0;
  function errorToast(j, url) {
    if (Date.now() - lastToast < 4000) return; lastToast = Date.now();
    document.querySelector(".diag-toast")?.remove();
    const text = [j.details || j.error, j.ref ? "ref " + j.ref : "", "at " + url, "page " + location.hash, navigator.userAgent].filter(Boolean).join("\n");
    const t = el(`<div class="diag-toast" role="alert"><div><b>${esc(j.error || "Something went wrong.")}</b>
      ${j.ref ? `<span class="diag-ref">${esc(j.ref)}</span>` : ""}</div>
      <button type="button" class="small-btn ghost" data-copy>Copy details</button><button type="button" class="diag-x" aria-label="Dismiss">×</button></div>`);
    t.querySelector("[data-copy]").onclick = async (e) => { e.target.textContent = (await copy(text)) ? "Copied" : "Couldn't copy"; };
    t.querySelector(".diag-x").onclick = () => t.remove();
    document.body.append(t);
    setTimeout(() => t.remove(), 20000);
  }
  window.fetch = async (...args) => {
    const r = await rawFetch(...args);
    try {
      const url = typeof args[0] === "string" ? args[0] : args[0]?.url || "";
      if (url.startsWith("/api/") || url.startsWith(location.origin + "/api/")) {
        if (r.status === 500) r.clone().json().then((j) => { if (j && j.details) errorToast(j, url.split("?")[0]); }).catch(() => {});
        else if (r.status === 404 && onHost()) r.clone().json().then((j) => { if (j && !j.unported && !/not ported/.test(String(j.error || "")) && String(j.error || "").startsWith("Unknown endpoint")) watchOldServer(); }).catch(() => {});
      }
    } catch {}
    return r;
  };

  /* ---- 3. Settings -> Diagnostics ---- */
  const yes = (b) => (b ? "yes" : "no");
  function report(j) {
    const t = j.tools || {};
    return [
      `Nimbus build ${j.build} (API v${j.version ?? "?"})${j.stale ? " - files changed on disk, restart pending" : ""}`,
      `${j.python?.implementation === "Rust" ? "Rust server" : "Python"} ${j.python?.version} (${j.python?.executable})`,
      `System: ${j.os?.system} ${j.os?.mac || j.os?.release} ${j.os?.machine}`,
      `TLS library: ${j.tls?.library} | TLS 1.3: ${yes(j.tls?.tls13)} | minimum_version: ${yes(j.tls?.minimumVersion)}`,
      `Features: scrypt ${yes(j.features?.scrypt)}, pbkdf2 ${yes(j.features?.pbkdf2)}, sendfile ${yes(j.features?.sendfile)}`,
      `openssl command: ${j.openssl?.version || "missing"} (${j.openssl?.path || "-"})`,
      `ffmpeg: ${yes(j.ffmpeg)} | ffprobe: ${yes(j.ffprobe)}${j.ffmpegInfo?.version ? ` | ${j.ffmpegInfo.version} (${j.ffmpegInfo.bundled ? "shipped with the app" : j.ffmpegInfo.path})` : ""}`,
      `Tools: ` + Object.keys(t).map((k) => `${k} ${t[k] ? "yes" : "no"}`).join(", "),
      `Data folder: ${j.dataDir || "-"}`,
      `Log: ${j.log || "-"}`,
      ...(j.problems?.length ? ["Problems:", ...j.problems.map((p) => " - " + p)] : ["Problems: none found"]),
      ...(j.recentErrors?.length ? ["Recent errors:", ...j.recentErrors.map((e) => ` - ${e.ref} ${new Date(e.at * 1000).toLocaleTimeString()} ${e.where}: ${e.error}`)] : []),
    ].join("\n");
  }
  function mountSettings(body) {
    if (!onHost() || !body || document.getElementById("diagSettings")) return;
    const card = el(`<section class="set-card diag-card" id="diagSettings">
      <h3>Diagnostics</h3>
      <p class="set-sub">What this computer can do. If something isn't working, copy this and send it along.</p>
      <ul class="diag-problems" hidden></ul>
      <pre class="diag-pre" tabindex="0">Checking…</pre>
      <div class="fa-btns"><button class="btn btn-accent" type="button" data-copy>Copy</button>
        <button class="small-btn ghost" type="button" data-again>Check again</button><span class="set-sub diag-msg" role="status"></span></div>
    </section>`);
    body.append(card);
    const pre = card.querySelector(".diag-pre"), msg = card.querySelector(".diag-msg"), probs = card.querySelector(".diag-problems");
    const load = async () => {
      pre.textContent = "Checking…";
      try {
        const r = await rawFetch("/api/selfcheck", { cache: "no-store" });
        const j = await r.json();
        if (!r.ok) throw new Error(j.error || "Couldn't run the check");
        pre.textContent = report(j);
        probs.hidden = !(j.problems || []).length;
        probs.innerHTML = (j.problems || []).map((p) => `<li>${esc(p)}</li>`).join("");
      } catch (e) { pre.textContent = e.message === "Unknown endpoint" ? "Nimbus needs restarting to show this." : String(e.message || e); }
    };
    card.querySelector("[data-copy]").onclick = async () => { msg.textContent = (await copy(pre.textContent)) ? "Copied" : "Couldn't copy - select the text instead"; setTimeout(() => (msg.textContent = ""), 3000); };
    card.querySelector("[data-again]").onclick = load;
    load();
  }

  if (onHost()) (document.readyState === "loading" ? document.addEventListener("DOMContentLoaded", watchOldServer) : watchOldServer());
  return { mountSettings, checkServer, report };
})();
