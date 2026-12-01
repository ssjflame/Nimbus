/* "Keep this device awake" — the same rule on every device that runs a Nimbus library (Mac, Windows, Linux).
   The server decides (GET /api/awake, this device only); the app around it holds the sleep lock.
   Mounted inside the "Keep Nimbus available" card on the Mac, or after "This device" in the Windows / Linux app. */
(function () {
  "use strict";
  const h = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const getJSON = async (u) => { try { const r = await fetch(u, { cache: "no-store" }); return r.ok ? await r.json() : null; } catch (e) { return null; } };
  const postJSON = async (u, body) => {
    try {
      const r = await fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
      const j = await r.json().catch(() => null);
      return r.ok ? j : { error: (j && j.error) || "Couldn't save that." };
    } catch (e) { return { error: "Couldn't reach Nimbus on this device." }; }
  };
  const MODES = [
    ["never", "Never", "Nimbus doesn't control sleep. The device sleeps whenever it normally would."],
    ["big", "Only for big transfers", "Stays awake only while another device still has a lot left to download from this one."],
    ["active", "While someone is watching or downloading", "Any stream, download or conversion for another device."],
    ["always", "Always while Nimbus is sharing", "Never sleeps on its own while other devices can connect."],
  ];
  let timer = null;

  function statusLine(st) {
    if (st.released) return "You let it sleep. The rule applies again once these transfers finish.";
    if (st.hold) return esc(st.line || "Staying awake.");
    if (st.mode === "never") return "Nimbus is leaving sleep alone.";
    if (st.mode === "big" && st.bytesRemaining > 0) return "Not holding it awake: what's left to send is under " + st.thresholdGb + " GB.";
    return "Not holding it awake right now.";
  }

  function build(st) {
    const el = h(`<div class="aw" id="keepAwake"><h4 class="aw-h">Keep this device awake</h4>
      <div class="aw-opts" role="radiogroup" aria-label="Keep this device awake">${MODES.map(([v, t, d]) => `
        <label class="aw-opt"><input type="radio" name="awMode" value="${v}"${st.mode === v ? " checked" : ""}>
          <span><b>${t}</b><small>${d}</small></span></label>${v === "big" ? `
        <label class="aw-gb"${st.mode === "big" ? "" : " hidden"}>Stay awake when more than
          <input type="number" class="aw-num" min="1" max="500" step="1" value="${st.thresholdGb}" inputmode="numeric" aria-label="Size in GB"> GB is left to send</label>` : ""}`).join("")}</div>
      <p class="aw-status" aria-live="polite"></p>
      <button type="button" class="acct-ghost aw-release" hidden>Let it sleep</button>
      <p class="aw-err" role="alert" hidden></p>
      <p class="aw-note">A device that is asleep or switched off can't share. A laptop with its lid closed sleeps whatever is chosen here, unless it is on power with an external display. Only system sleep is held off; the screen still turns off as usual.</p></div>`);
    const status = el.querySelector(".aw-status"), rel = el.querySelector(".aw-release"), err = el.querySelector(".aw-err");
    const gb = el.querySelector(".aw-gb"), num = el.querySelector(".aw-num");
    let last = st.thresholdGb;
    const paint = (s) => {
      if (!s || s.error) { if (s && s.error) { err.textContent = s.error; err.hidden = false; } return; }
      err.hidden = true;
      status.innerHTML = statusLine(s);
      status.classList.toggle("on", !!s.hold);
      rel.hidden = !s.hold;
      gb.hidden = s.mode !== "big";
    };
    paint(st);
    el.querySelectorAll('input[name="awMode"]').forEach((r) => {
      r.onchange = async () => { if (r.checked) paint(await postJSON("/api/awake/settings", { mode: r.value })); };
    });
    num.onchange = async () => {
      const v = Math.round(Number(num.value));
      if (!(v >= 1 && v <= 500)) { err.textContent = "Choose a size between 1 and 500 GB."; err.hidden = false; num.value = last; return; }
      num.value = last = v;
      paint(await postJSON("/api/awake/settings", { thresholdGb: v }));
    };
    rel.onclick = async () => paint(await postJSON("/api/awake/release", {}));
    clearInterval(timer);
    timer = setInterval(async () => {
      if (!document.body.contains(el)) { clearInterval(timer); timer = null; return; }
      paint(await getJSON("/api/awake"));
    }, 15000);
    return el;
  }

  async function mount(slot) {
    if (!slot) return;
    const st = await getJSON("/api/awake");      // 403 on any device that isn't the one running this library
    if (!st || !document.body.contains(slot)) return;
    slot.querySelector("#keepAwake")?.remove();
    slot.append(build(st));
  }

  // Windows / Linux app: there is no "Keep Nimbus available" card, so sit after "This device".
  document.addEventListener("nimbus:account-rendered", (e) => {
    const root = e.detail && e.detail.root;
    const app = window.NimbusApp || {};
    setTimeout(() => {
      if (!root || !document.body.contains(root) || root.querySelector(".ao-awake-slot") || root.querySelector("#keepAwake")) return;
      if (!(app.native || app.desktop || window.__TAURI__)) return;   // a plain browser can't hold a sleep lock
      const slot = h(`<section class="set-card acct-set aw-card"></section>`);
      const dev = root.querySelector("#thisDevice");
      if (dev) dev.after(slot); else root.append(slot);
      mount(slot).then(() => { if (!slot.children.length) slot.remove(); });
    }, 50);
  });

  window.NimbusAwake = { mount };
})();
