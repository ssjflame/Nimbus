/* Settings is long: group its cards under six headings with a sticky jump bar (nothing is hidden, so every card is
   still one scroll or one click away and Ctrl-F finds everything). Deep links: #/settings?tab=<group>.
   Cards are mounted by a dozen modules, some a moment later; whatever arrives is filed into its group.
   NimbusSetNav.mount(page, body, params) */
window.NimbusSetNav = (() => {
  const GROUPS = [["account", "Account & people"], ["devices", "Devices & sharing"], ["library", "Library"], ["playback", "Playback"], ["appearance", "Appearance"], ["advanced", "Advanced"]];
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const title = (n) => (n.querySelector(":scope > h3, :scope > summary")?.textContent || "").trim();
  function groupOf(n) {
    if (n.matches("#remoteSettings, #linkedSettings, #thisDevice, #alwaysOn") || n.querySelector(":scope > .acct-devs")) return "devices";
    if (n.matches(".acct-sections, #securitySettings, #parentalSettings")) return "account";
    if (n.matches(".th-section")) return "appearance";
    if (n.matches(".nl-audio, .q-settings, .enc-defaults") || /^Playback/.test(title(n))) return "playback";
    if (n.matches(".fx-data, .set-foot, #diagSettings, #coreSettings")) return "advanced";
    return "library";
  }
  const keyOf = (n) => n.id || (n.querySelector(":scope > .acct-devs") ? "acct-devices" : "");
  const isBlock = (n) => n.nodeType === 1 && !n.matches(".set-group, .set-gh, .set-anchor, script, style");

  function mount(page, body, params) {
    if (!page || !body || body.querySelector(":scope > .set-group")) return;
    const nav = el(`<nav class="set-nav" aria-label="Settings sections">${GROUPS.map(([g, name]) => `<button type="button" data-g="${g}">${name}</button>`).join("")}</nav>`);
    const slot = el(`<div class="set-nav-slot"></div>`);   // keeps the bar's place while it rides along at the top
    body.before(slot); slot.append(nav);
    const topH = () => document.getElementById("nav")?.offsetHeight || 64;
    const pin = () => {
      const r = slot.getBoundingClientRect(), stuck = r.top < topH();
      if (stuck) { slot.style.height = nav.offsetHeight + "px"; nav.style.left = r.left + "px"; nav.style.width = r.width + "px"; nav.style.top = topH() + "px"; }
      else { slot.style.height = ""; nav.style.left = nav.style.width = nav.style.top = ""; }
      nav.classList.toggle("stuck", stuck);
    };
    const box = {};
    for (const [g, name] of GROUPS) { box[g] = el(`<div class="set-group" data-g="${g}" hidden><h2 class="set-gh">${name}</h2></div>`); }
    const loose = [...body.children];
    body.append(...GROUPS.map(([g]) => box[g]));
    let filing = false;
    const file = (n) => {
      if (!isBlock(n)) return;
      const g = groupOf(n), k = keyOf(n);
      if (k) { body.querySelectorAll(`.set-group > [data-set-key="${k}"]`).forEach((old) => { if (old !== n) old.remove(); }); n.dataset.setKey = k; }
      if (n.parentElement === box[g]) return;
      if (n.matches(".acct-sections") || k === "acct-devices") box[g].querySelector(".set-gh").after(n);   // the account / device list lead their groups
      else if (n.matches(".set-foot")) box[g].append(n);
      else { const foot = box[g].querySelector(":scope > .set-foot"); if (foot) foot.before(n); else box[g].append(n); }
    };
    const tidy = () => {
      for (const [g] of GROUPS) {
        const has = [...box[g].children].some((c) => !c.matches(".set-gh") && !c.hidden && (c.childElementCount || c.textContent.trim()));
        box[g].hidden = !has; nav.querySelector(`[data-g="${g}"]`).hidden = !has;
      }
    };
    const sweep = () => {
      if (filing) return; filing = true;
      try {
        [...body.children].forEach(file);                                                             // late arrivals appended to the page
        for (const [g] of GROUPS) [...box[g].children].forEach((c) => { if (isBlock(c) && groupOf(c) !== g) file(c); });   // …or dropped next to another card
        body.querySelectorAll(".acct-sections > section").forEach((c) => { if (groupOf(c) === "devices") file(c); });
        tidy();
      } finally { filing = false; }
    };
    filing = true; loose.forEach(file); filing = false; sweep();
    const mo = new MutationObserver(() => { if (!body.isConnected) return mo.disconnect(); sweep(); });
    mo.observe(body, { childList: true, subtree: true });

    // jump bar: click scrolls, scrolling highlights
    const calm = () => document.documentElement.dataset.motion === "off";
    const go = (g, smooth) => { if (box[g] && !box[g].hidden) box[g].scrollIntoView({ block: "start", behavior: smooth && !calm() ? "smooth" : "auto" }); };
    const mark = (g) => nav.querySelectorAll("button").forEach((b) => { const on = b.dataset.g === g; b.classList.toggle("on", on); if (on) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
      if (on && nav.scrollWidth > nav.clientWidth + 2) { const br = b.getBoundingClientRect(), nr = nav.getBoundingClientRect(); nav.scrollLeft += (br.left + br.width / 2) - (nr.left + nr.width / 2); } });
    // narrow screens: the bar scrolls sideways, so fade the edge that has more chips behind it
    const edges = () => { const m = nav.scrollWidth - nav.clientWidth; nav.classList.toggle("more-r", nav.scrollLeft < m - 2); nav.classList.toggle("more-l", nav.scrollLeft > 2); };
    nav.addEventListener("scroll", edges, { passive: true }); addEventListener("resize", edges); setTimeout(edges, 0);
    let quiet = 0;
    nav.addEventListener("click", (e) => {
      const b = e.target.closest("[data-g]"); if (!b) return;
      mark(b.dataset.g); quiet = Date.now() + 900; go(b.dataset.g, true);
      try { history.replaceState(history.state, "", "#/settings?tab=" + b.dataset.g); } catch {}
    });
    const spy = () => {
      if (!body.isConnected) { removeEventListener("scroll", spy); removeEventListener("resize", spy); return; }
      pin();
      if (Date.now() < quiet) return;
      const line = nav.getBoundingClientRect().bottom + 24;
      let cur = null;
      for (const [g] of GROUPS) { if (box[g].hidden) continue; if (!cur || box[g].getBoundingClientRect().top <= line) cur = g; }
      if (innerHeight + scrollY >= document.documentElement.scrollHeight - 4) cur = [...GROUPS].reverse().map(([g]) => g).find((g) => !box[g].hidden) || cur;
      mark(cur);
    };
    addEventListener("scroll", spy, { passive: true }); addEventListener("resize", spy);
    const want = params && GROUPS.some(([g]) => g === params.get("tab")) ? params.get("tab") : ({ vpn: "library", prowlarr: "library" })[params && params.get("section")] || null;
    if (want && !(params && params.get("section"))) {   // cards keep arriving for a moment: land on the group once things settle
      mark(want); quiet = Date.now() + 2600;
      for (const ms of [0, 350, 900, 1800, 2500]) setTimeout(() => { if (body.isConnected && Date.now() < quiet + 100) { go(want, false); pin(); } }, ms);
    } else spy();
  }
  return { mount, GROUPS };
})();
