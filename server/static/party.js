/* Watch parties (server: party.rs). Host from the profile menu → 6-digit code → friends join and watch in sync.
   Sync: a shared clock (min-RTT offset to the server), every action scheduled at a common future instant, buffer-aware
   starts (wait for everyone), and a 250 ms drift loop (rate nudges under 0.3 s, hard seek beyond). Target < 100 ms. */
(() => {
  const TK = "nimbus.party";
  const S = { token: "", view: null, version: 0, off: 0, rtt: 1e9, samples: [], applying: 0, readySeq: 0, openedAt: 0, expect: { play: 0, pause: 0, seeking: 0 }, expectT: 0, nudge: 0, timers: [], loopT: 0, startT: 0, myOpen: 0 };
  const $ = (s, r = document) => r.querySelector(s);
  const h = (html) => { const d = document.createElement("div"); d.innerHTML = html.trim(); return d.firstElementChild; };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const say = (m) => (typeof toast === "function" ? toast(m) : console.log(m));
  const sNow = () => Date.now() + S.off;   // server time, ms
  // the player we keep in sync: the page's <video>, or the app's native player when one is open (see NATIVE below)
  const V = () => (NATIVE.open ? NATIVE : P.video);
  const curKey = () => (NATIVE.open ? NATIVE.key : P.video && P.t ? P.t.id + "|" + (P.ep?.id || "") : "");

  /* The apps' own player (Mac: native mpv window, Windows/Linux: mpv) stays in use during a party, so it looks the
     same as everyday playback. The bridge reports its state to NimbusNativePlayer.onState and takes "partyCmd"
     messages; this object makes it look like a <video> so the sync code below drives both the same way. */
  function nativeCmd(cmd, value) {
    try { window.webkit.messageHandlers.nimbus.postMessage({ action: "partyCmd", v: 1, cmd, value: value == null ? null : value }); return true; } catch (e) { return false; }
  }
  const NATIVE = {
    open: false, key: "", want: "", st: { pos: 0, dur: 0, paused: true, rate: 1, buffering: false, ahead: 0 }, at: 0, cmdT: 0, seekT: 0, rateT: 0,
    now() { const s = this.st; return s.pos + (s.paused || s.buffering ? 0 : ((performance.now() - this.at) / 1000) * s.rate); },
    get currentTime() { return this.now(); },
    set currentTime(x) { this.st.pos = x; this.at = performance.now(); this.seekT = Date.now(); nativeCmd("seek", x); this.fire("seeking"); },
    get paused() { return this.st.paused; },
    get playbackRate() { return this.st.rate; },
    set playbackRate(r) { if (Math.abs(r - this.st.rate) < 1e-4) return; this.st.pos = this.now(); this.at = performance.now(); this.st.rate = r; this.rateT = Date.now(); nativeCmd("rate", r); this.fire("ratechange"); },
    get duration() { return this.st.dur || NaN; },
    get ended() { return false; },
    get seeking() { return Date.now() - this.seekT < 700; },
    get readyState() { return this.st.buffering ? 2 : 4; },
    // what the app says it really has buffered (not a made-up 2 s: that told the party a player was ready before it
    // had any picture, so the others started without it)
    get buffered() { const s = this.st, a = s.buffering ? 0 : (s.ahead || 0); return { length: 1, start: () => s.pos - 1, end: () => s.pos + a }; },
    play() { if (this.st.paused) { this.st.paused = false; this.at = performance.now(); this.cmdT = Date.now(); nativeCmd("play"); this.fire("play"); } return Promise.resolve(); },
    pause() { if (!this.st.paused) { this.st.pos = this.now(); this.st.paused = true; this.cmdT = Date.now(); nativeCmd("pause"); this.fire("pause"); } },
    fire(type) { try { onMedia({ type, target: NATIVE }); } catch (e) {} },
    // a report from the app: anything that changed without us asking was the user (its own controls)
    state(r) {
      if (!r) return;
      if (r.closed) { const was = this.open && this.key; this.open = false; this.key = ""; if (was) nativeClosed(was); return; }
      if (!this.open) { this.open = true; this.key = this.want || this.key; this.st.pos = +r.pos || 0; this.at = performance.now(); this.st.paused = !!r.paused; }
      const s = this.st, n = Date.now(), pred = this.now();
      s.dur = +r.dur || s.dur; s.buffering = !!r.buffering; s.ahead = +r.ahead || 0;
      const userPause = n - this.cmdT > 1500 && !!r.paused !== s.paused;
      const userSeek = n - this.seekT > 1500 && Math.abs((+r.pos || 0) - pred) > 1.5;
      const userRate = n - this.rateT > 1500 && r.rate && Math.abs(r.rate - s.rate) > 0.01;
      if (n - this.seekT > 400) { s.pos = +r.pos || 0; this.at = performance.now(); }
      if (n - this.cmdT > 1500) s.paused = !!r.paused;
      if (userRate) s.rate = +r.rate;
      if (userSeek) this.fire("seeking");
      if (userPause) this.fire(s.paused ? "pause" : "play");
      if (userRate) this.fire("ratechange");
    },
  };
  window.NimbusNativePlayer = { onState: (r) => NATIVE.state(r) };

  async function call(path, body) {
    const opt = body === undefined ? { cache: "no-store" } : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token: S.token, ...body }) };
    const r = await fetch("/api/party/" + path, opt);
    const j = await r.json().catch(() => ({}));
    if (r.status === 410) { ended(j.reason); throw new Error(j.reason || "The party has ended."); }
    if (!r.ok) throw new Error(j.error || "Something went wrong.");
    return j;
  }

  /* ------------------------------------------------------------- shared clock */
  async function sample() {
    const t0 = Date.now();
    const j = await call("clock").catch(() => null);
    const t1 = Date.now();
    if (!j) return;
    S.samples.push({ rtt: t1 - t0, off: j.t - (t0 + t1) / 2 });
    if (S.samples.length > 10) S.samples.shift();
    const best = S.samples.reduce((a, b) => (b.rtt < a.rtt ? b : a));
    S.off = best.off; S.rtt = best.rtt;
  }
  async function syncClock() { for (let i = 0; i < 5; i++) await sample(); }

  /* ------------------------------------------------------------- lifecycle */
  async function start(j) {
    S.token = j.token; S.version = 0;
    try { sessionStorage.setItem(TK, S.token); } catch (e) {}
    hook();
    nativeCmd("watch", true);
    await syncClock();
    apply(j);
    poll();
    clearInterval(S.beatT); S.beatT = setInterval(beat, 2000);
    clearInterval(S.clockT); S.clockT = setInterval(sample, 10000);
    clearInterval(S.loopT); S.loopT = setInterval(drift, 500);
  }
  function ended(reason) {
    if (!S.token) return;
    S.token = ""; S.view = null;
    try { sessionStorage.removeItem(TK); } catch (e) {}
    [S.beatT, S.clockT, S.loopT].forEach(clearInterval);
    clearTimeout(S.startT);
    $("#partyStrip")?.remove(); $("#partyWait")?.remove(); $("#partyDlg")?.remove();
    const v = P.video; if (v) { v.playbackRate = 1; }
    if (NATIVE.open && NATIVE.st.rate !== 1) NATIVE.playbackRate = 1;
    nativeCmd("watch", false); S.optOut = ""; S.schedKey = "";
    say(reason || "You left the watch party.");
  }
  async function poll() {
    const tok = S.token;
    while (S.token === tok) {
      try {
        const j = await call(`events?token=${encodeURIComponent(tok)}&since=${S.version}`);
        if (S.token === tok) apply(j);
      } catch (e) {
        if (!S.token) return;
        await new Promise((r) => setTimeout(r, 1500));
      }
    }
  }
  async function beat() {
    if (!S.token) return;
    checkReady();
    try { const j = await call("beat", { ready: S.readySeq }); apply(j); } catch (e) {}
  }

  /* ------------------------------------------------------------- applying party state */
  const findTitle = (id) => (typeof LIB !== "undefined" ? LIB.find((t) => t.id === id) : null);
  function apply(j) {
    if (!j || !S.token || j.version < S.version) return;
    S.version = j.version;
    const prev = S.view; S.view = j;
    strip();
    if ($("#partyDlg")) render();
    const p = j.play;
    if (!p.titleId) {
      // the leader closed the player: close ours too
      if (prev?.play.titleId && curKey().split("|")[0] === prev.play.titleId) {
        waitBox(""); closeMine();
        if (!j.host) say("The party leader stopped playback.");
      }
      S.optOut = ""; S.schedKey = "";
      return;
    }
    const mkey = p.titleId + "|" + (p.epId || "");
    if (S.optOut && S.optOut !== mkey) S.optOut = "";   // something new is on: join in again
    if (S.optOut) return;                                 // we closed this one ourselves; the party carries on
    if (j.blocked) { waitBox("This title isn't available on your profile, so it won't play for you."); if (P.video) vPause(P.video); return; }
    // a new title / episode: open it here too
    if (curKey() !== mkey && !(S.opening === mkey && Date.now() - S.openingT < 8000)) {
      const t = findTitle(p.titleId);
      if (!t) { waitBox("Getting this title…"); return; }
      const ep = p.epId && t.episodes ? t.episodes.find((e) => e.id === p.epId) : null;
      S.readySeq = 0; S.schedKey = ""; S.opening = mkey; S.openingT = Date.now(); NATIVE.want = mkey;
      S.myOpen++;
      try { history.pushState({ player: true }, "", typeof watchHash === "function" ? watchHash(t, ep) : location.hash); P.pushed = true; } catch (e) {}
      window.openPlayer(t, ep, p.pos);
      S.myOpen--;
      // after the player's own automatic subtitle pick, use the party's
      setTimeout(() => { const q = S.view?.play; if (q) { applySubs(q.subs); applyAudio(q.audio); } }, 2200);
    }
    if (prev && JSON.stringify(prev.play.subs) !== JSON.stringify(p.subs)) applySubs(p.subs);
    if (prev && JSON.stringify(prev.play.audio) !== JSON.stringify(p.audio)) applyAudio(p.audio);
    // only act when the playback record changed: heartbeats and member updates must not touch the video
    const key = [p.seq, p.state, p.ref, p.pos, p.rate, (p.waiting || []).length].join("|");
    if (key !== S.schedKey) { S.schedKey = key; schedule(); }
  }
  function closeMine() { if (NATIVE.open) { NATIVE.open = false; NATIVE.key = ""; nativeCmd("close"); } else if (typeof closePlayer === "function") closePlayer(); }
  function nativeClosed(key) { const p = S.view?.play; if (S.token && p && p.titleId + "|" + (p.epId || "") === key && !S.optOut) playerClosed(); }
  // our own play / pause / seek: remember the media event each one will fire, so onMedia doesn't take it for the user's
  const E = S.expect;
  function expect(kind) { E[kind]++; S.expectT = Date.now(); }
  function vPause(v) { if (!v.paused) { expect("pause"); v.pause(); } }
  function vPlay(v, rate) { v.playbackRate = rate; if (v.paused) { expect("play"); v.play().catch(blockedAutoplay); } }
  function vSeek(v, to) { expect("seeking"); v.currentTime = to; }
  function target(p, now) { return p.state === "playing" && now > p.ref ? p.pos + ((now - p.ref) / 1000) * p.rate : p.pos; }
  function schedule() {
    const v = V(), p = S.view?.play; if (!v || !p) return;
    clearTimeout(S.startT);
    if (p.state === "loading") {
      vPause(v); if (Math.abs(v.currentTime - p.pos) > 0.25) vSeek(v, p.pos);
      checkReady();
    } else if (p.state === "paused") {
      const at = Math.max(0, p.ref - sNow());
      S.startT = setTimeout(() => { vPause(v); if (Math.abs(v.currentTime - p.pos) > 0.05) vSeek(v, p.pos); }, at);
    } else if (p.state === "playing") {
      const wait = p.ref - sNow();
      // already playing about there (e.g. we pressed play or seeked ourselves): never stop it, the drift loop trims it
      if (!v.paused && Math.abs(v.currentTime - p.pos - Math.max(0, -wait) / 1000 * p.rate) < 1) vPlay(v, p.rate);
      else if (!S.view.host && Math.abs(v.currentTime - target(p, Math.max(sNow(), p.ref))) > 1) joinAt(v, p);   // far off (a seek): catch up
      else if (wait > 0) {
        vPause(v); if (Math.abs(v.currentTime - p.pos) > 0.1) vSeek(v, p.pos);
        S.startT = setTimeout(() => vPlay(v, p.rate), wait);
      } else vPlay(v, p.rate);
    }
    waitBox(p.state === "loading" ? (p.waiting.length ? `Waiting for ${p.waiting.slice(0, 3).join(", ")}${p.waiting.length > 3 ? "…" : ""}…` : "Starting…") : "");
  }
  // Catch up with a running party without making anyone wait: pause, jump to where the party will be a moment from
  // now (time to buffer), and start exactly when the clock gets there.
  function joinAt(v, p, lead = 1500) {
    clearTimeout(S.startT);
    const at = Math.max(sNow() + lead, p.ref);
    vPause(v); vSeek(v, target(p, at)); S.nudge = 0; v.playbackRate = p.rate; S.seekedAt = Date.now();
    S.startT = setTimeout(() => { const q = S.view?.play; if (q && q.seq === p.seq && q.state === "playing") vPlay(v, q.rate); }, Math.max(0, at - sNow()));
  }
  function blockedAutoplay() { waitBox("Tap to join the party's playback", () => { waitBox(""); schedule(); }); }
  // ready = this seq's position is buffered a little ahead
  function checkReady() {
    const v = V(), p = S.view?.play; if (!v || !p || S.readySeq >= p.seq) return;
    if (p.state !== "loading") return;
    let ahead = 0;
    for (let i = 0; i < v.buffered.length; i++) if (v.buffered.start(i) <= p.pos + 0.3 && v.buffered.end(i) > p.pos) ahead = v.buffered.end(i) - p.pos;
    if (v.readyState >= 3 && (ahead >= 2 || ahead + p.pos >= (v.duration || 1e9) - 0.5)) {
      S.readySeq = p.seq;
      call("beat", { ready: p.seq }).then(apply).catch(() => {});
    }
  }
  // drift correction, every 500 ms. Gentle: small speed nudges, a hard seek only when more than a second off, and
  // nothing at all while the video is seeking or buffering (correcting then just makes it stutter more).
  // The leader is the reference people follow, so it gets a wider dead band and only seeks when really lost.
  function drift() {
    const v = V(), p = S.view?.play; if (!v || !p || !p.titleId || S.view.blocked || S.optOut) return;
    if (p.state === "loading") { vPause(v); return checkReady(); }   // a new title or a seek: everyone waits
    if (p.state === "playing" && v.paused && (sNow() < p.ref - 50 || Date.now() - (S.seekedAt || 0) < 3000)) return;   // a start is scheduled
    if (p.state !== "playing" || v.paused) { if (S.nudge) { S.nudge = 0; v.playbackRate = p.rate; } return; }
    if (v.seeking || v.readyState < 3) return;
    const lead = !!S.view.host;
    const d = v.currentTime - target(p, sNow());
    S.lastDrift = d;
    if (Math.abs(d) > (lead ? 1.5 : 1.0)) {
      if (Date.now() - (S.seekedAt || 0) < 4000) return;    // give the last hard seek time to land
      if (lead) { S.seekedAt = Date.now(); vSeek(v, target(p, sNow() + 400)); S.nudge = 0; v.playbackRate = p.rate; }
      else joinAt(v, p, 1200);
      return;
    }
    // a few fixed speed steps with hysteresis: every playbackRate change can cost the decoder a hiccup
    const a = Math.abs(d), dead = lead ? 0.08 : 0.04;
    // guests catch up briskly (a few seconds at up to 10 %, pitch kept); the leader only ever drifts a hair
    const step = a > 0.25 ? (lead ? 0.04 : 0.1) : a > 0.12 ? (lead ? 0.03 : 0.05) : a > (S.nudge ? 0.015 : dead) ? 0.02 : 0;
    const want = step ? -Math.sign(d) * step : 0;
    if (want !== S.nudge) { S.nudge = want; v.playbackRate = p.rate * (1 + want); }
    else if (!want && Math.abs(v.playbackRate - p.rate) > 1e-3) v.playbackRate = p.rate;
  }

  function applySubs(val) {
    const v = P.video; if (!v || NATIVE.open || typeof setSubTrack !== "function") return;
    S.applying++;
    try {
      if (!val || val.i == null || val.i < 0) ORIG.setSubTrack(null);
      else {
        const el = v.querySelector(`track[data-i="${val.i}"]`);
        if (el && el.track !== SUBS.track) ORIG.setSubTrack(el.track);
        if (typeof val.off === "number" && val.off !== SUBS.offset) ORIG.setSubOffset(val.off);
      }
    } catch (e) {} finally { S.applying--; }
  }
  function applyAudio(val) {
    if (!val || val.i == null || !P.plan || P.plan.audioIdx === val.i) return;
    S.applying++; Promise.resolve(ORIG.switchAudio(val.i)).finally(() => { S.applying--; schedule(); });
  }

  /* ------------------------------------------------------------- hooks: local actions → party */
  const ORIG = {};
  function canCtl() { return S.view && S.view.canControl; }
  function act(body) { return call("act", body).then(apply).catch((e) => { say(e.message); schedule(); }); }
  function hook() {
    if (ORIG.done) return; ORIG.done = true;
    ["openPlayer", "setSubTrack", "setSubOffset", "switchAudio", "teardownPlayer"].forEach((k) => (ORIG[k] = window[k]));
    // closing the player: the leader stops it for everyone, anyone else just steps out (the party carries on)
    if (ORIG.teardownPlayer) window.teardownPlayer = function () {
      const p = S.view?.play, mine = S.token && p && p.titleId && !NATIVE.open && P.t?.id === p.titleId && !S.optOut;
      const r = ORIG.teardownPlayer.apply(this, arguments);
      if (mine) playerClosed();
      return r;
    };
    window.openPlayer = function (t, ep, from) {
      S.openedAt = Date.now();
      if (!S.token || S.myOpen) return ORIG.openPlayer.apply(this, arguments);
      const p = S.view?.play;
      if (p && p.titleId === t.id && (p.epId || "") === (ep?.id || "")) return ORIG.openPlayer.apply(this, arguments);
      if (!S.view?.canPick) { say("Only the party leader picks what to watch."); return; }
      call("act", { action: "media", titleId: t.id, epId: ep?.id || "", at: from != null ? +from || 0 : 0 }).then(apply).catch((e) => say(e.message));
    };
    window.setSubTrack = function (track) {
      const r = ORIG.setSubTrack.apply(this, arguments);
      if (S.token && !S.applying && canCtl() && Date.now() - S.openedAt > 4000) { const el = track && typeof trackEl === "function" ? trackEl(track) : null; act({ action: "subs", value: { i: el ? +el.dataset.i : -1, off: SUBS.offset } }); }
      return r;
    };
    window.setSubOffset = function (off) {
      const r = ORIG.setSubOffset.apply(this, arguments);
      if (S.token && !S.applying && canCtl()) { clearTimeout(S.subT); S.subT = setTimeout(() => act({ action: "subs", value: { i: SUBS.el ? +SUBS.el.dataset.i : -1, off: SUBS.offset } }), 300); }
      return r;
    };
    window.switchAudio = function (i) {
      if (S.token && !S.applying && Date.now() - S.openedAt > 4000) { if (!canCtl()) { say("Only the party leader controls playback."); return; } act({ action: "audio", value: { i } }); }
      return ORIG.switchAudio.apply(this, arguments);
    };
    // play / pause / seek / speed from any control (buttons, keys, scrub bar, remote) arrive as media events
    document.addEventListener("play", onMedia, true);
    document.addEventListener("pause", onMedia, true);
    document.addEventListener("seeking", onMedia, true);
    document.addEventListener("ratechange", onMedia, true);
  }
  function playerClosed() {
    const p = S.view?.play; if (!S.token || !p || !p.titleId) return;
    clearTimeout(S.startT); waitBox("");
    if (S.view.host || canCtl()) { call("act", { action: "stop" }).then(apply).catch(() => {}); return; }
    S.optOut = p.titleId + "|" + (p.epId || "");
    say("You stepped out — the party keeps watching. Open the party to rejoin.");
  }
  function onMedia(e) {
    const v = e.target, p = S.view?.play;
    if (!S.token || v !== V() || !p || !p.titleId || S.view.blocked || S.optOut) return;
    if (Date.now() - S.expectT > 3000) E.play = E.pause = E.seeking = 0;   // a promised event that never came
    if (E[e.type] > 0) { E[e.type]--; return; }
    if (S.applying) return;
    // our own speed nudges (up to 10 %) also fire ratechange: never take those for the user
    if (e.type === "ratechange" && Math.abs(v.playbackRate / p.rate - 1) <= 0.11) return;
    if (!canCtl()) { schedule(); if (e.type !== "ratechange") say("Only the party leader controls playback."); return; }
    // already playing here: the server starts everyone LEAD s from now, so say where we'll be by then
    const lead = S.view.lead ?? 0.5;
    if (e.type === "play" && (p.state === "paused" || (p.state === "loading" && p.resume === "paused"))) act({ action: "play", pos: v.currentTime + lead * (v.playbackRate || 1) });
    else if (e.type === "pause" && !v.ended && (p.state === "playing" || (p.state === "loading" && p.resume === "playing"))) act({ action: "pause", pos: v.currentTime });
    // a seek is a sync point: everyone (us too) holds right here until all have buffered, then starts together
    else if (e.type === "seeking" && Math.abs(v.currentTime - target(p, sNow())) > 1) act({ action: "seek", pos: v.currentTime });
    else if (e.type === "ratechange") act({ action: "rate", rate: v.playbackRate });
  }

  /* ------------------------------------------------------------- UI */
  const avatar = (m) => `<span class="pt-av${m.stale ? " stale" : ""}" title="${esc(m.name)}${m.host ? " (leader)" : ""}">${typeof avatarSVG === "function" ? avatarSVG(m.look || {}) : esc(m.name[0] || "?")}${m.host ? '<i class="pt-crown">★</i>' : ""}</span>`;
  function strip() {
    const j = S.view; if (!j) return;
    let s = $("#partyStrip");
    if (!s) { s = h(`<div id="partyStrip" class="party-strip" role="button" tabindex="0" title="Watch party"></div>`); s.onclick = open; document.body.append(s); }
    s.innerHTML = j.members.map(avatar).join("") + (j.host ? `<button class="pt-set" title="Party settings">⚙</button>` : "");
  }
  function waitBox(msg, onTap) {
    let w = $("#partyWait");
    if (!msg) return w?.remove();
    if (!w) { w = h(`<div id="partyWait" class="party-wait"></div>`); document.body.append(w); }
    w.textContent = msg;
    w.onclick = onTap || null;
    w.classList.toggle("tap", !!onTap);
  }
  function open() {
    $("#partyDlg")?.remove();
    const d = h(`<div id="partyDlg" class="party-dlg" role="dialog" aria-modal="true"><div class="pd-card"></div></div>`);
    d.onclick = (e) => { if (e.target === d) d.remove(); };
    document.body.append(d);
    render();
  }
  function render() {
    const c = $("#partyDlg .pd-card"); if (!c) return;
    const j = S.view;
    if (!S.token || !j) {
      c.innerHTML = `<h2>Watch party</h2><p class="pd-sub">Watch together, in sync, with up to 6 people.</p>
        <button class="btn btn-white pd-host">Start a party</button>
        <div class="pd-or">or join a friend's party with their code</div>
        <input class="pd-code" inputmode="numeric" autocomplete="one-time-code" maxlength="7" placeholder="000000" aria-label="6-digit party code">
        <p class="pd-err"></p>`;
      const err = (m) => ($(".pd-err", c).textContent = m);
      $(".pd-host", c).onclick = async () => { try { start(await call("host", {})); } catch (e) { err(e.message); } };
      const inp = $(".pd-code", c);
      inp.oninput = async () => {
        const code = inp.value.replace(/\D/g, "");
        if (code.length !== 6) return err("");
        inp.disabled = true;
        try { await start(await call("join", { code })); say("You joined the watch party"); }
        catch (e) { err(e.message); inp.disabled = false; inp.select(); }
      };
      setTimeout(() => inp.focus(), 50);
      return;
    }
    const me = j.me;
    c.innerHTML = `<h2>${j.host ? "Party settings" : "Watch party"}</h2>
      ${j.host ? `<div class="pd-codebig" title="Share this code">${esc(j.code.slice(0, 3))} ${esc(j.code.slice(3))}</div><p class="pd-sub">Friends enter this code from their profile menu → Watch party.</p>` : ""}
      <ul class="pd-members">${j.members.map((m) => `<li>${avatar(m)}<span class="pd-name">${esc(m.name)}${m.id === me ? " (you)" : ""}${m.host ? " · leader" : ""}${m.blocked ? " · can't watch this" : ""}</span>
        ${j.host && m.id !== me ? `<button class="pd-mini" data-lead="${esc(m.id)}">Make leader</button><button class="pd-mini" data-kick="${esc(m.id)}">Remove</button>` : ""}</li>`).join("")}</ul>
      ${j.host ? `<label class="pd-row"><input type="checkbox" data-s="anyoneControl" ${j.settings.anyoneControl ? "checked" : ""}> Anyone can control playback</label>
        <label class="pd-row"><input type="checkbox" data-s="guestsPick" ${j.settings.guestsPick ? "checked" : ""}> Guests can pick what to watch</label>
        <button class="btn pd-end">End party</button>` : `<button class="btn pd-leave">Leave party</button>`}
      ${S.optOut ? `<button class="btn btn-white pd-rejoin">Rejoin playback</button>` : ""}`;
    const manage = (body) => call("manage", body).then((r) => (r.ended ? ended("You ended the watch party.") : apply(r))).catch((e) => say(e.message));
    c.querySelectorAll("[data-s]").forEach((x) => (x.onchange = () => manage({ action: "settings", [x.dataset.s]: x.checked })));
    c.querySelectorAll("[data-lead]").forEach((x) => (x.onclick = () => manage({ action: "transfer", who: x.dataset.lead })));
    c.querySelectorAll("[data-kick]").forEach((x) => (x.onclick = () => manage({ action: "kick", who: x.dataset.kick })));
    const end = $(".pd-end", c); if (end) end.onclick = () => manage({ action: "end" });
    const rj = $(".pd-rejoin", c); if (rj) rj.onclick = () => { S.optOut = ""; S.schedKey = ""; $("#partyDlg")?.remove(); const v = S.view; S.view = null; S.version = 0; apply(v); };
    const leave = $(".pd-leave", c); if (leave) leave.onclick = () => call("leave", {}).finally(() => ended("You left the watch party."));
  }

  // resume after a reload
  (async () => {
    let tok = ""; try { tok = sessionStorage.getItem(TK) || ""; } catch (e) {}
    if (!tok) return;
    for (let i = 0; i < 40 && (typeof LIB === "undefined" || !LIB.length); i++) await new Promise((r) => setTimeout(r, 250));
    S.token = tok;
    try { const j = await call("mine?token=" + encodeURIComponent(tok)); S.token = ""; start({ ...j, token: tok }); } catch (e) { S.token = ""; try { sessionStorage.removeItem(TK); } catch (_) {} }
  })();

  window.NimbusParty = { get active() { return !!S.token; }, open, get state() { return S.view; }, get drift() { return S.lastDrift; }, get offset() { return S.off; } };
})();
