/* Settings → About: which app this is, and which Nimbus the server runs (release + Python or Rust core).
   Everyone signed in sees it; nothing sensitive is shown (no paths, no addresses). */
(function () {
  "use strict";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const PLATFORM = { macos: "Mac", windows: "Windows", linux: "Linux", android: "Android" };
  function parts(v) { const m = /^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?/.exec(String(v || "")); return m ? [+m[1], +(m[2] || 0), +(m[3] || 0)] : null; }
  /** -1: a is clearly older than b, 1: clearly newer, 0: close enough (same major.minor and within two patch releases) or unknown */
  function gap(a, b) {
    const x = parts(a), y = parts(b); if (!x || !y) return 0;
    if (x[0] !== y[0]) return x[0] < y[0] ? -1 : 1;
    if (x[1] !== y[1]) return x[1] < y[1] ? -1 : 1;
    return Math.abs(x[2] - y[2]) <= 2 ? 0 : x[2] < y[2] ? -1 : 1;
  }
  function describe(st, auth, app) {
    const appVer = app && app.native && app.version ? String(app.version) : "";
    const appLine = app && app.native
      ? `Nimbus ${esc(appVer || "")} (${esc(PLATFORM[app.platform] || app.platform || "app")})`.replace("  ", " ")
      : "Nimbus in a web browser";
    const name = (auth && auth.server && auth.server.name) || "This server";
    const rel = st && st.release ? String(st.release) : "";
    const core = st && st.server === "rust" ? "Rust core" : "Python core";
    const relTxt = !st ? "can't be reached right now" : rel === "dev" ? "development build" : rel ? "Nimbus " + rel : "an older Nimbus";
    let hint = "";
    if (st && appVer) {
      const g = rel && rel !== "dev" ? gap(rel, appVer) : rel ? 0 : -1;   // no release field at all: a server from before 0.2.5
      if (g < 0) hint = "Server is older — some features need an update.";
      else if (g > 0) hint = "This app is older than the server — update it to get everything.";
    }
    // the Rust core is the default; a Python server that says "fallback" is only running because Rust couldn't
    const fb = st && st.server !== "rust" && st.fallback ? String(st.fallback) : "";
    return { appLine, serverLine: `${esc(name)} · ${esc(relTxt)}${st ? " · " + core + (fb ? " (fallback)" : "") : ""}`, hint, fallback: fb };
  }
  async function mount(foot) {
    if (!foot || foot.querySelector(".set-about")) return;
    const box = document.createElement("span");
    box.className = "set-about";
    box.innerHTML = `<br><span class="set-about-line">This app: …</span>`;
    foot.append(box);
    let st = null;
    try { const r = await fetch("/api/status", { cache: "no-store" }); if (r.ok) st = await r.json(); } catch (_) { /* shown as unreachable */ }
    const d = describe(st, window.NimbusAccount && window.NimbusAccount.state && window.NimbusAccount.state(), window.NimbusApp);
    box.innerHTML = `<br><span class="set-about-line" data-about="app">This app: ${d.appLine}</span><br><span class="set-about-line" data-about="server">Server: ${d.serverLine}</span>` +
      (d.hint ? `<br><span class="set-about-line set-about-hint" data-about="hint">${esc(d.hint)}</span>` : "") +
      (d.fallback ? `<br><span class="set-about-line set-about-hint" data-about="fallback">Running on the Python fallback: ${esc(d.fallback)}. ` +
        `<a class="link-btn" href="https://github.com/ssjflame/Nimbus/issues/new?title=${encodeURIComponent("Rust core fell back to Python: " + d.fallback)}" target="_blank" rel="noopener">Tell us why</a></span>` : "");
  }
  window.NimbusVersion = { mount, describe, gap };
})();
