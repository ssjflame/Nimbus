/* Settings: one layout on every device, grouped by what people are trying to do.
   You · Playback · Watching · Appearance · People & devices · Library · Downloads · This server,
   then a separate Danger zone. A sticky bar holds a search box (finds any setting by name or by a word people
   actually use: "2fa", "4k", "proton", "sleep"…) and one chip per group.
   Cards are mounted by a dozen modules, some a moment later; whatever arrives is filed into its group, in the order
   of CARDS below, so the modules don't need to know about this layout. Everything about connecting lives in one
   group, People & devices: your devices, what this device is connected to, people, remote access, combined libraries. People only see cards they can change (each module decides that).
   Deep links: #/settings/<group>/<card> (also #/settings?tab=<group>&card=<card>; old ?tab= / ?section= links work).
   NimbusSetNav.mount(page, body, params) · NimbusSetNav.link(group, card) */
window.NimbusSetNav = (() => {
  const GROUPS = [["you", "You"], ["playback", "Playback"], ["watching", "Watching"], ["appearance", "Appearance"],
    ["people", "People & devices"], ["library", "Library"], ["downloads", "Downloads"],
    ["server", "This server"], ["danger", "Danger zone"]];
  const OLD_TABS = { account: "you", devices: "people", sharing: "people", advanced: "server", data: "server" };
  const OLD_SECTIONS = { vpn: ["downloads", "vpn"], prowlarr: ["downloads", "prowlarr"], remote: ["people", "remote"], linked: ["people", "linked"],
    quality: ["playback", "quality"], upscaling: ["playback", "upscaling"], security: ["you", "security"], parental: ["watching", "parental"] };
  // every card Nimbus mounts: which group it lives in, a one-line description for cards that don't carry their own,
  // and the words people search with
  const CARDS = [
    { key: "account", g: "you", is: (n) => n.matches("section.acct-set") && /^Account/.test(title(n)), desc: "Who you're signed in as on this server. Change your password or sign out here.",
      words: "account name password sign out log out email me my" },
    { key: "security", g: "you", is: (n) => n.matches("#securitySettings"), words: "two-factor 2fa two factor authenticator otp code totp sessions sign-ins logins security recovery" },
    { key: "audio", g: "playback", is: (n) => n.matches(".nl-audio"), words: "audio language dub dubbed original japanese anime sound track subtitles foreign" },
    { key: "quality", g: "playback", is: (n) => n.matches(".q-settings"), words: "quality resolution 4k 2160p 1080p 720p 480p hd buffering bitrate data saver mobile data convert transcode stream hardware encoding" },
    { key: "upscaling", g: "playback", is: (n) => n.matches(".up-settings"), words: "upscaling upscale ai sharpen sharper anime4k super resolution enhance low resolution battery charging" },
    { key: "parental", g: "watching", is: (n) => n.matches("#parentalSettings"), words: "parental controls kids children age rating certificate pg 12 15 18 block allow pin lock" },
    { key: "recs", g: "watching", is: (n) => n.matches(".rc-section"), desc: "What Home recommends, and how often one film or show may appear in its rows.",
      words: "recommendations algorithm rows home suggestions genres allowed rows per movie show not interested" },
    { key: "lists", g: "watching", is: (n) => n.matches(".ls-settings"), words: "lists my list priority priorities download later watchlist" },
    { key: "hidden", g: "watching", is: (n) => n.matches(".lk-acct"), words: "hidden hide restore linked titles library" },
    { key: "comments", g: "watching", is: (n) => n.matches("#commentsSettings"), words: "comments disqus discussion talk chat reviews spoilers community" },
    { key: "appearance", g: "appearance", is: (n) => n.matches(".th-section"), words: "appearance theme colour color accent dark light background tint animations motion reduce motion" },
    { key: "devices", g: "people", is: (n) => !!n.querySelector(":scope > .acct-devs"), words: "devices phone tv laptop sign out remove pair add device connect a device code girlfriend partner family personal device trusted" },
    { key: "thisdevice", g: "people", is: (n) => n.matches("#thisDevice"), words: "this device server address connect switch server code join another server other library" },
    { key: "people", g: "people", is: (n) => !!n.querySelector(":scope > .acct-users"), words: "people users invite family friends roles admin member owner permissions download upload delete pin" },
    { key: "remote", g: "people", is: (n) => n.matches("#remoteSettings"), words: "remote access anywhere outside home mobile data 4g 5g tailscale port forwarding internet away https certificate" },
    { key: "linked", g: "people", is: (n) => n.matches("#linkedSettings"), words: "combine libraries linked devices link pool nas another server merge library save to share" },
    { key: "library-page", g: "library", is: (n) => n.matches(".set-libjump"), words: "folders add folder library scan rescan titles drive" },
    { key: "tmdb", g: "library", is: (n) => n.matches("section.set-card") && /^Catalogue/.test(title(n)), words: "tmdb themoviedb api key catalogue metadata posters artwork trailers cast" },
    { key: "fanart", g: "library", is: (n) => n.matches("section.set-card") && /^Artwork/.test(title(n)), words: "fanart artwork thumbnails logos api key" },
    { key: "matching", g: "library", is: (n) => n.matches("section.set-card") && /^Matching/.test(title(n)), words: "matching renaming rename tidy organise organize identify files" },
    { key: "subtitles", g: "library", is: (n) => n.matches("section.set-card") && /^Subtitles/.test(title(n)), words: "subtitles subs captions opensubtitles subdl download languages srt auto-download" },
    { key: "storage", g: "library", is: (n) => n.matches(".st-settings"), words: "storage copy move cloud google drive onedrive dropbox box pcloud mega s3 nas external drive usb rclone free up space backup transfer upload" },
    { key: "shrink", g: "library", is: (n) => n.matches(".enc-defaults"), words: "shrink shrinking compress encode re-encode convert smaller files space hevc x265 audio subtitles keep" },
    { key: "prowlarr", g: "downloads", is: (n) => n.matches("#prowlarrSettings"), words: "prowlarr indexers torrents search find releases api key" },
    { key: "getting", g: "downloads", is: (n) => n.matches(".eg-settings"), words: "get episode episodes season download choices three 3 quick best match automatic torrent missing not downloaded" },
    { key: "vpn", g: "downloads", is: (n) => n.matches("#vpnSettings"), words: "vpn protonvpn proton mullvad nord torrent qbittorrent bind privacy kill switch downloads" },
    { key: "engine", g: "server", is: (n) => n.matches("section.set-card") && /^Playback engine/.test(title(n)), words: "ffmpeg engine formats codecs" },
    { key: "core", g: "server", is: (n) => n.matches("#coreSettings"), words: "core rust python server engine preview" },
    { key: "always", g: "server", is: (n) => n.matches("#alwaysOn"), words: "keep available login item start at login always on background" },
    { key: "awake", g: "server", is: (n) => n.matches(".aw-card"), words: "awake sleep caffeinate lid keep awake" },
    { key: "diagnostics", g: "server", is: (n) => n.matches("#diagSettings"), words: "diagnostics logs bug report version build python tls troubleshoot" },
    { key: "about", g: "server", is: (n) => n.matches("#aboutSettings, .about-card"), words: "about version build number release update rust python core which version" },   // slot for the version card (id aboutSettings)
    { key: "data", g: "server", is: (n) => n.matches(".fx-data"), words: "data backup export import restore move computer" },
    { key: "acct-slots", g: "you", is: (n) => n.matches(".acct-sections"), words: "" },   // account.js's container, once its cards have moved out
    { key: "danger", g: "danger", is: (n) => n.matches(".set-danger"), words: "delete account remove danger" },
  ];
  const DEVICE_ONLY = new Set(["awake", "always", "core", "upscaling", "thisdevice"]);   // only shown inside the Nimbus apps
  const BY_KEY = Object.fromEntries(CARDS.map((c) => [c.key, c]));
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const title = (n) => (n.querySelector(":scope > h3, :scope > summary")?.textContent || "").trim();
  const norm = (s) => String(s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[‘’'`]/g, "").replace(/[^a-z0-9+]+/g, " ").trim();
  const cardOf = (n) => CARDS.find((c) => { try { return c.is(n); } catch { return false; } });
  function groupOf(n) {
    const c = cardOf(n);
    if (c) return c.g;
    if (/^Playback/.test(title(n))) return "playback";
    return "library";
  }
  const keyOf = (n) => cardOf(n)?.key || n.id || "";
  const isBlock = (n) => n.nodeType === 1 && !n.matches(".set-group, .set-gh, .set-anchor, .set-empty, script, style");
  const canonical = (g) => { g = OLD_TABS[g] || g; return GROUPS.some(([x]) => x === g) ? g : null; };
  const link = (g, card) => "#/settings/" + g + (card ? "/" + card : "");

  // "Playback · quality" sitting under the Playback heading reads twice: drop the group's word from the card title
  function tidyTitle(n, g) {
    const h = n.querySelector(":scope > h3"); if (!h) return;
    const t = h.firstChild; if (!t || t.nodeType !== 3) return;
    const re = { playback: /^Playback · /, downloads: /^Downloads · / }[g];
    if (re && re.test(t.nodeValue)) { const rest = t.nodeValue.replace(re, ""); t.nodeValue = rest.charAt(0).toUpperCase() + rest.slice(1); }
  }
  function addDesc(n, c) {   // a one-line plain description for cards that open without one
    if (!c || !c.desc || n.querySelector(".set-desc")) return;
    const s = n.querySelector(":scope > summary");
    if (s && !s.querySelector(".disc-hint")) s.append(el(`<span class="disc-hint set-desc">${c.desc}</span>`));
    const h3 = !s && n.querySelector(":scope > h3");   // plain cards: the line goes right under the title, unless the card opens with its own
    if (h3 && !(h3.nextElementSibling && h3.nextElementSibling.matches("p, .hint, .muted, .set-sub"))) h3.after(el(`<p class="set-desc set-desc-p">${c.desc}</p>`));
  }

  function mount(page, body, params) {
    if (!page || !body || body.querySelector(":scope > .set-group")) return;
    params = params || new URLSearchParams();
    const nav = el(`<nav class="set-nav set-nav2" aria-label="Settings sections">
      <label class="set-search"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/></svg>
        <input type="search" placeholder="Search settings" aria-label="Search settings" autocomplete="off" spellcheck="false" enterkeyhint="search">
        <button type="button" class="set-search-x" aria-label="Clear search" hidden>✕</button></label>
      <div class="set-chips">${GROUPS.filter(([g]) => g !== "danger").map(([g, name]) => `<button type="button" data-g="${g}">${name}</button>`).join("")}</div>
      <span class="set-count" aria-live="polite"></span></nav>`);
    const chips = nav.querySelector(".set-chips"), input = nav.querySelector("input"), clear = nav.querySelector(".set-search-x"), count = nav.querySelector(".set-count");
    const slot = el(`<div class="set-nav-slot"></div>`);   // keeps the bar's place while it rides along at the top
    body.before(slot); slot.append(nav);
    const empty = el(`<div class="set-empty" hidden><b>No settings match “<span></span>”.</b><p class="set-elsewhere" hidden></p><p>Try another word, like <a href="#" data-q="quality">quality</a>, <a href="#" data-q="pin">PIN</a> or <a href="#" data-q="remote">remote</a>.</p></div>`);
    const topH = () => document.getElementById("nav")?.offsetHeight || 64;
    const pin = () => {
      const r = slot.getBoundingClientRect(), stuck = r.top < topH();
      if (stuck) { slot.style.height = nav.offsetHeight + "px"; nav.style.left = r.left + "px"; nav.style.width = r.width + "px"; nav.style.top = topH() + "px"; }
      else { slot.style.height = ""; nav.style.left = nav.style.width = nav.style.top = ""; }
      nav.classList.toggle("stuck", stuck);
    };
    const box = {};
    for (const [g, name] of GROUPS) { box[g] = el(`<div class="set-group${g === "danger" ? " set-group-danger" : ""}" data-g="${g}" id="set-${g}" hidden><h2 class="set-gh">${name}</h2></div>`); }
    const loose = [...body.children];
    body.append(...GROUPS.map(([g]) => box[g]), empty);

    // Library's folders and titles live on their own page: a signpost so nobody hunts for them here
    if (typeof CAN_MANAGE !== "undefined" && CAN_MANAGE) {
      loose.push(el(`<section class="set-card set-libjump"><h3>Folders &amp; titles</h3>
        <p class="set-sub">Add folders, scan for new files, fix a title or look through everything in the library.</p>
        <a class="btn btn-accent" href="#/manage">Open Library</a></section>`));
    }
    // Danger zone: things that can't be undone, away from everyday switches. The buttons stay owned by the
    // module that made them (it may redraw); this card just presses the real one, which still asks to confirm.
    const danger = el(`<section class="set-card set-danger"><h3>Delete my account</h3>
      <p class="set-sub">Removes your account, your profiles and their watch history from this server, and signs out every device. Films and shows stay. You'll be asked to type your name and password first.</p>
      <button type="button" class="acct-danger sm" data-proxy='[data-a="del"]'>Delete my account…</button></section>`);
    danger.querySelector("button").addEventListener("click", (e) => {
      const real = body.querySelector(e.currentTarget.dataset.proxy);
      if (real) real.click(); else window.toast?.("Accounts aren't set up on this server.");
    });
    loose.push(danger);

    let filing = false;
    const file = (n) => {
      if (!isBlock(n)) return;
      if (n.matches(".set-foot")) { if (n !== body.lastElementChild) body.append(n); return; }   // About · keyboard shortcuts: under everything, in no group
      const g = groupOf(n), k = keyOf(n), c = cardOf(n);
      if (k) { body.querySelectorAll(`.set-group > [data-set-key="${k}"]`).forEach((old) => { if (old !== n) old.remove(); }); n.dataset.setKey = k; }
      tidyTitle(n, g); addDesc(n, c);
      if (n.parentElement === box[g]) return;
      // in CARDS order (cards Settings doesn't know go last, in the order they arrived)
      const rank = (x) => { const i = CARDS.indexOf(cardOf(x)); return i < 0 ? CARDS.length : i; };
      const r = rank(n), next = [...box[g].children].find((x) => !x.matches(".set-gh") && isBlock(x) && rank(x) > r);
      if (next) next.before(n); else box[g].append(n);
    };
    const tidy = () => {
      const dangerReal = !!body.querySelector('[data-a="del"]');
      for (const [g] of GROUPS) {
        let has = [...box[g].children].some((c) => !c.matches(".set-gh") && !c.hidden && (c.childElementCount || c.textContent.trim()));
        if (g === "danger") has = has && dangerReal;
        box[g].hidden = !has || box[g].classList.contains("set-nohit");
        const chip = chips.querySelector(`[data-g="${g}"]`); if (chip) chip.hidden = !has;
      }
    };
    // the Account card carries the "owner and admin profiles need a PIN" rule: it's about people, so it moves next to People
    const settleAccount = () => {
      const peopleCard = body.querySelector('[data-set-key="people"]'), rule = body.querySelector('[data-set-key="account"] .pin-req');
      if (peopleCard && rule && !peopleCard.contains(rule)) peopleCard.querySelector(".acct-users")?.after(rule);
      body.querySelectorAll('[data-set-key="account"] > details.acct-more').forEach((d) => (d.hidden = true));   // Delete lives in the Danger zone
    };
    const sweep = () => {
      if (filing) return; filing = true;
      try {
        [...body.children].forEach(file);                                                             // late arrivals appended to the page
        for (const [g] of GROUPS) [...box[g].children].forEach((c) => { if (isBlock(c) && groupOf(c) !== g) file(c); });   // …or dropped next to another card
        body.querySelectorAll(".acct-sections > section").forEach(file);                              // account.js draws Account, Devices and People together
        settleAccount();
        for (const [g] of GROUPS) for (const c of box[g].children) if (isBlock(c)) tidyTitle(c, g);   // cards that redrew their own heading
        if (query) apply(query);
        tidy();
      } finally { filing = false; }
    };

    // ---- search
    let query = "";
    const synonymsHit = (key, words) => { const c = BY_KEY[key]; if (!c) return false; const w = norm(c.words); return words.every((x) => w.includes(x)); };
    function apply(q) {
      const words = norm(q).split(" ").filter(Boolean);
      body.querySelectorAll(".set-hit").forEach((x) => x.classList.remove("set-hit"));
      let shown = 0;
      for (const [g] of GROUPS) {
        let any = false;
        for (const c of box[g].children) {
          if (c.matches(".set-gh")) continue;
          if (!words.length) { c.classList.remove("set-miss"); continue; }
          const text = norm(c.textContent), groupName = norm(GROUPS.find((x) => x[0] === g)[1]);
          const ok = words.every((w) => text.includes(w) || groupName.includes(w)) || synonymsHit(c.dataset.setKey, words);
          c.classList.toggle("set-miss", !ok);
          if (ok) {
            any = true; shown++;
            // point at the exact rows that matched, and open folded sections that hold them
            c.querySelectorAll("label, .field > label, h4, .check, .ls-switch b, .set-sub, summary").forEach((r) => {
              if (words.every((w) => norm(r.textContent).includes(w))) { r.classList.add("set-hit"); const d = r.closest("details"); if (d && d !== r.parentElement) d.open = true; }
            });
            if (c.matches("details") && words.length) c.open = true;
          }
        }
        box[g].classList.toggle("set-nohit", !!words.length && !any);
      }
      empty.hidden = !words.length || shown > 0;
      // a setting that exists but isn't on this page: say where it lives instead of a bare "no match"
      const away = !empty.hidden && CARDS.find((c) => c.words && !body.querySelector(`[data-set-key="${c.key}"]`) && words.every((x) => norm(c.words).includes(x)));
      const ew = empty.querySelector(".set-elsewhere");
      const ewText = !away ? "" : DEVICE_ONLY.has(away.key)
        ? "That setting is in the Nimbus app on the device it applies to, not in a web browser."
        : "That setting can only be changed by the owner or an admin of this server.";
      if (ew.hidden !== !away) ew.hidden = !away;   // only when it changed: writes here re-run this filter
      if (ew.textContent !== ewText) ew.textContent = ewText;
      const qs = empty.querySelector("span"); if (qs.textContent !== q) qs.textContent = q;   // only when it changed: this box sits inside the observed page
      count.textContent = words.length ? (shown ? `${shown} ${shown === 1 ? "match" : "matches"}` : "") : "";
      nav.classList.toggle("searching", !!words.length);
      clear.hidden = !q;
    }
    let tmr = 0;
    input.addEventListener("input", () => { clearTimeout(tmr); tmr = setTimeout(() => { query = input.value; filing = true; try { apply(query); tidy(); } finally { filing = false; } if (query) scrollTo({ top: Math.max(0, slot.offsetTop - topH() - 8), behavior: "auto" }); }, 90); });
    input.addEventListener("keydown", (e) => { if (e.key === "Escape" && input.value) { e.stopPropagation(); input.value = ""; input.dispatchEvent(new Event("input")); } });
    clear.addEventListener("click", () => { input.value = ""; input.dispatchEvent(new Event("input")); input.focus(); });
    empty.addEventListener("click", (e) => { const a = e.target.closest("[data-q]"); if (!a) return; e.preventDefault(); input.value = a.dataset.q; input.dispatchEvent(new Event("input")); });

    filing = true; loose.forEach(file); filing = false; sweep();
    const mo = new MutationObserver(() => { if (!body.isConnected) return mo.disconnect(); sweep(); });
    mo.observe(body, { childList: true, subtree: true });

    // ---- jump bar: click scrolls, scrolling highlights
    const calm = () => document.documentElement.dataset.motion === "off" || matchMedia("(prefers-reduced-motion: reduce)").matches;
    const go = (g, smooth) => { if (box[g] && !box[g].hidden) box[g].scrollIntoView({ block: "start", behavior: smooth && !calm() ? "smooth" : "auto" }); };
    const mark = (g) => chips.querySelectorAll("button").forEach((b) => { const on = b.dataset.g === g; b.classList.toggle("on", on); if (on) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
      if (on && chips.scrollWidth > chips.clientWidth + 2) { const br = b.getBoundingClientRect(), nr = chips.getBoundingClientRect(); chips.scrollLeft += (br.left + br.width / 2) - (nr.left + nr.width / 2); } });
    const edges = () => { const m = chips.scrollWidth - chips.clientWidth; chips.classList.toggle("more-r", chips.scrollLeft < m - 2); chips.classList.toggle("more-l", chips.scrollLeft > 2); };
    chips.addEventListener("scroll", edges, { passive: true }); addEventListener("resize", edges); setTimeout(edges, 0);
    let quiet = 0;
    chips.addEventListener("click", (e) => {
      const b = e.target.closest("[data-g]"); if (!b) return;
      if (query) { input.value = ""; query = ""; apply(""); tidy(); }
      mark(b.dataset.g); quiet = Date.now() + 900; go(b.dataset.g, true);
      try { history.replaceState(history.state, "", link(b.dataset.g)); } catch {}
    });
    const spy = () => {
      if (!body.isConnected) { removeEventListener("scroll", spy); removeEventListener("resize", spy); return; }
      pin();
      if (Date.now() < quiet) return;
      // the group you're reading is the one crossing a line a third of the way down the screen (not the one whose last
      // few rows are still tucked under the bar while the next group's heading is already in front of you)
      const line = Math.max(nav.getBoundingClientRect().bottom + 24, innerHeight * 0.38);
      let cur = null;
      for (const [g] of GROUPS) { if (box[g].hidden || g === "danger") continue; if (!cur || box[g].getBoundingClientRect().top <= line) cur = g; }
      if (innerHeight + scrollY >= document.documentElement.scrollHeight - 4) cur = [...GROUPS].reverse().map(([g]) => g).find((g) => g !== "danger" && !box[g].hidden) || cur;
      mark(cur);
    };
    addEventListener("scroll", spy, { passive: true }); addEventListener("resize", spy);
    try { const ro = new ResizeObserver(() => spy()); ro.observe(body); } catch {}   // cards that arrive late move every group below them

    // ---- deep links: land on the group (and flash the card) once the late cards have arrived
    const sec = OLD_SECTIONS[params.get("section")];
    const wantG = canonical(params.get("tab")) || (sec && sec[0]) || (params.get("card") && BY_KEY[params.get("card")]?.g) || null;
    const wantCard = params.get("card") || (sec && sec[1]) || null;
    if (params.get("q")) { input.value = params.get("q"); query = input.value; sweep(); }
    else if (wantG) {
      mark(wantG); quiet = Date.now() + 2600;
      let flashed = false;
      const land = () => {
        if (!body.isConnected || Date.now() > quiet + 100) return;
        const card = wantCard && body.querySelector(`.set-group > [data-set-key="${CSS.escape(wantCard)}"]`);
        if (card && !card.hidden) {
          card.style.scrollMarginTop = (topH() + nav.offsetHeight + 16) + "px";   // land below the sticky bars, not under them
          card.scrollIntoView({ block: "start", behavior: "auto" });
          if (!flashed) { flashed = true; card.classList.add("set-flash"); setTimeout(() => card.classList.remove("set-flash"), 2200); if (card.matches("details")) card.open = true; }
        } else go(wantG, false);
        pin();
      };
      for (const ms of [0, 350, 900, 1800, 2500]) setTimeout(land, ms);
    } else spy();
  }
  return { mount, GROUPS, CARDS, link };
})();
