/* NimbusTrailer — seamless YouTube trailers with none of YouTube's own UI on screen.
   ─────────────────────────────────────────────────────────────────────────────
   Load with <script src="/trailer.js"></script> before app.js. No dependencies.

   const t = NimbusTrailer.create(container, {
     keys:      ["abc123", "def456"],   // ranked YouTube keys; it falls back to the next on an embed error
     poster:    "https://…/backdrop.jpg", // optional: shown under the video while it's hidden
     muted:     true,                    // start muted (the iframe always loads muted; sound only while visible)
     autoplay:  true,                    // false = load hidden and paused; call t.play() later to start at once
     loop:      false,                   // replay from `start` instead of ending
     start:     5,                       // seconds in (skips studio logos / black intro)
     maxSecs:   Infinity,                // stop after this many seconds on screen (e.g. 50 for the hero)
     onState:   (state, t) => {},        // "loading" | "playing" | "paused" | "ended" | "error"
     onShow:    (t) => {},               // the first time the video becomes visible
     onEnd:     (t, everShown) => {},    // finished (ended, maxSecs or gave up after being shown)
     onError:   (t) => {},               // no key could play; the poster/backdrop stays (hide your mute button)
   });
   t.play()  t.pause()  t.mute(true|false)  t.isMuted()  t.destroy()  t.fit()
   t.state  // as above.  t.visible  // true while the video is on screen
   NimbusTrailer.muteAll()  NimbusTrailer.pauseAll()  NimbusTrailer.preconnect()  NimbusTrailer.CFG

   How YouTube's UI is kept off screen:
   • The iframe is always rendered at a fixed internal size (960×540) and scaled with a CSS transform, so
     YouTube's title bar/channel avatar is a constant fraction of the frame. The frame is cover-fitted (never
     letterboxed) and positioned so at least the top `titleCrop` and bottom `bottomCrop` are outside the visible
     crop; extra zoom is added only when the container shape doesn't crop that much already.
   • The video layer is transparent until YouTube reports PLAYING *and* its clock has advanced
     `revealAfter` seconds *and* `revealDelay` ms have passed — so the loading spinner, black first frames and
     "tap to unmute" never show. It fades in over `fade` ms.
   • It fades out *before* anything YouTube would draw: `endGuard` s before the end (end screen / "More videos"),
     before a pause command is actually sent (pause overlay), and immediately on buffering or errors.
   • The iframe never receives the mouse (pointer-events:none + a shield), so hover controls never appear.
   • Sound is only on while the video is visible, and only one trailer is audible at a time. Hidden tab → pause.
*/
(function () {
  "use strict";
  const CFG = {
    embed: "https://www.youtube-nocookie.com/embed/",
    embeds: ["https://www.youtube-nocookie.com/embed/", "https://www.youtube.com/embed/"],  // tried in order per key (Safari ITP can break nocookie)
    start: 5,
    vw: 960, vh: 540,            // internal iframe size (16:9). 960 wide stays below YouTube's "big mode" UI.
    titleCrop: 0.14,             // fraction of the frame always hidden at the top (title bar + avatar)
    bottomCrop: 0.15,            // fraction always hidden at the bottom (watermark / "More videos" / progress)
    revealAfter: 0.3,            // s of real playback before showing
    revealDelay: 250,            // ms after PLAYING before showing (on top of revealAfter)
    resumeAfter: 0.15,           // s of playback before re-showing after a pause/buffer
    fade: 400,                   // ms crossfade in
    fadeOut: 300,                // ms planned fade out (pause / end)
    quickOut: 0,                 // ms unplanned fade out (buffering / error)
    endGuard: 2.0,               // s before the end to hide
    giveUp: 15000,               // ms after the iframe loaded with no playback → next key
    nudge: 4000,                 // ms with no PLAYING → mute + playVideo again (Safari)
    hostSwitch: 8000,            // ms with no PLAYING → try the next embed host for the same key
    silence: 500,                // ms without any infoDelivery while visible → hide (state messages can be lost)
    stall: 1000,                 // ms of currentTime not advancing while visible → hide (silent pause / end screen)
    hiddenOpacity: 0.01,         // never fully transparent: Safari won't autoplay media it considers invisible
    cmdGuard: 700,               // ms the cover stays up after any play/pause/seek/unmute command or state change
                                 // (YouTube flashes its centre ▶/❚❚ "bezel" for ~500 ms after those)
  };
  const YT_ORIGIN = /^https:\/\/www\.youtube(-nocookie)?\.com$/;
  const REG = new Set();
  // Safari refuses sound in a cross-origin YouTube frame the user never clicked: unmuting there makes the
  // player pause itself (black frame + YouTube's ❚❚). We detect that, re-mute, resume, and stay muted
  // until the user presses a sound button again.
  const SAFARI = /^((?!chrome|chromium|android|crios|fxios|edg).)*safari/i.test(navigator.userAgent);
  const SOUND = { blocked: false };
  function soundBlocked(c) {
    if (SOUND.blocked) return;
    SOUND.blocked = true;
    for (const o of REG) { o._muted = true; o._sentMute = null; o._mute(true); }
    if (c && c._wantPlay) setTimeout(() => { if (c._wantPlay && !c._done) c._send("playVideo"); }, 120);
    try { window.dispatchEvent(new CustomEvent("nimbus-sound-blocked")); } catch {}
  }
  const BEZEL = new Set(["playVideo", "pauseVideo", "seekTo", "stopVideo", "unMute"]);

  // ── one-time setup: CSS + preconnect ────────────────────────────────────────
  function css() {
    if (document.getElementById("nt-css")) return;
    const s = document.createElement("style");
    s.id = "nt-css";
    s.textContent = `
.nt-host{overflow:hidden}
.nt-layer{position:absolute;inset:0;overflow:hidden;pointer-events:none;z-index:1;border-radius:inherit}
.nt-poster{position:absolute;inset:0;background:center/cover no-repeat;z-index:0}
.nt-video{position:absolute;inset:0;opacity:var(--nt-hidden-op,0.01);transition:opacity var(--nt-fade,400ms) ease;will-change:opacity;z-index:1}
.nt-video.nt-on{opacity:1}
.nt-video iframe{position:absolute;left:0;top:0;border:0;pointer-events:none!important;transform-origin:0 0;background:transparent}
.nt-shield{position:absolute;inset:0;z-index:2;background:transparent;pointer-events:none}`;
    document.head.appendChild(s);
  }
  let preconnected = false;
  function preconnect() {
    if (preconnected || !document.head) return;
    preconnected = true;
    for (const href of ["https://www.youtube-nocookie.com", "https://www.youtube.com", "https://i.ytimg.com",
                        "https://www.google.com", "https://googleads.g.doubleclick.net", "https://static.doubleclick.net",
                        "https://jnn-pa.googleapis.com", "https://rr1---sn-aigl6nze.googlevideo.com"]) {
      const l = document.createElement("link");
      l.rel = "preconnect"; l.href = href; l.crossOrigin = "";
      document.head.appendChild(l);
    }
    const d = document.createElement("link");
    d.rel = "dns-prefetch"; d.href = "https://redirector.googlevideo.com";
    document.head.appendChild(d);
  }

  // ── messages from players ───────────────────────────────────────────────────
  addEventListener("message", (e) => {
    if (!REG.size) return;
    let c = null;
    for (const x of REG) if (x._f && x._f.contentWindow === e.source) { c = x; break; }
    if (!c) return;
    const extra = window.NIMBUS_YT_ORIGIN;   // tests / custom embed hosts
    if (!(YT_ORIGIN.test(e.origin) || e.origin === location.origin || (extra && e.origin === extra))) return;
    let d = e.data;
    if (typeof d === "string") { try { d = JSON.parse(d); } catch { return; } }
    if (d && typeof d === "object") c._msg(d);
  });

  document.addEventListener("visibilitychange", () => {
    for (const c of REG) {
      if (document.hidden) { if (c._wantPlay) { c._tabPaused = true; c._pauseNow(); } }
      else if (c._tabPaused) { c._tabPaused = false; c.play(); }
    }
  });

  // Safari: autoplay may be refused until the page has had a user gesture, or while the frame is offscreen.
  const kick = () => { for (const c of REG) if (c._wantPlay && c._ps !== 1) c._nudge(true); };
  for (const ev of ["pointerdown", "keydown", "touchstart"]) addEventListener(ev, kick, { capture: true, passive: true });
  const io = "IntersectionObserver" in window ? new IntersectionObserver((ents) => {
    for (const e of ents) for (const c of REG) if (c._layer === e.target) { c._inView = e.isIntersecting; if (c._inView && c._wantPlay && c._ps !== 1) c._nudge(true); }
  }, { threshold: 0.2 }) : null;

  function create(container, opts = {}) {
    css(); preconnect();
    const keys = (Array.isArray(opts.keys) ? opts.keys : [opts.keys]).filter(Boolean);
    if (!container) return null;
    const start = opts.start ?? CFG.start;
    if (getComputedStyle(container).position === "static") container.style.position = "relative";
    container.classList.add("nt-host");

    const layer = document.createElement("div"); layer.className = "nt-layer";
    const poster = document.createElement("div"); poster.className = "nt-poster";
    if (opts.poster) poster.style.backgroundImage = `url("${String(opts.poster).replace(/"/g, "%22")}")`; else poster.hidden = true;
    const video = document.createElement("div"); video.className = "nt-video";
    const shield = document.createElement("div"); shield.className = "nt-shield";
    layer.append(poster, video, shield);
    container.appendChild(layer);

    let f = null, idx = -1, host = 0;
    const c = {
      state: "loading", visible: false, everShown: false,
      _wantPlay: opts.autoplay !== false, _muted: opts.muted !== false, _tabPaused: false,
      _ps: -1, _t: 0, _tAt: 0, _dur: 0, _playSince: 0, _playT0: 0, _resumed: false,
      _heard: false, _done: false, _shownMs: 0, _shownAt: 0, _timers: {},
      get _f() { return f; },
      _layer: layer, _inView: true, _lastInfo: 0, _lastAdv: 0, _advT: -1, _infoGap: 0, _infoN: 0, _loadedAt: 0, _nudged: 0,
      _lastCmd: 0, _lastSt: 0, _sentMute: true, _unmuteAt: 0,

      _send(func, args = []) {
        if (BEZEL.has(func)) {
          if (this.visible) this._hide(CFG.quickOut);   // never let YouTube draw its ▶/❚❚ bezel on screen
          this._lastCmd = performance.now();
        }
        try { f && f.contentWindow && f.contentWindow.postMessage(JSON.stringify({ event: "command", func, args }), "*"); } catch {}
      },
      _mute(m) {   // deduplicated sound commands
        if (this._sentMute === m) return;
        this._sentMute = m;
        if (m) this._send("mute"); else { this._unmuteAt = performance.now(); this._send("unMute"); this._send("setVolume", [100]); }
      },
      _listen() {
        try { f && f.contentWindow && f.contentWindow.postMessage(JSON.stringify({ event: "listening", id: idx + 1, channel: "widget" }), "*"); } catch {}
        this._send("addEventListener", ["onStateChange"]); this._send("addEventListener", ["onError"]);
      },
      _setState(s) { if (this.state === s) return; this.state = s; opts.onState && opts.onState(s, c); },
      _now() { return this._ps === 1 ? this._t + (performance.now() - this._tAt) / 1000 : this._t; },

      _load(sameKey) {
        if (sameKey) host++; else { idx++; host = 0; }
        clearTimeout(this._timers.giveUp);
        this._hide(0);
        if (f) { const old = f; f = null; try { old.remove(); } catch {} }
        if (idx >= keys.length) return this._fail();
        this._ps = -1; this._heard = false; this._t = 0; this._dur = 0; this._resumed = false;
        this._lastInfo = 0; this._lastAdv = 0; this._advT = -1; this._infoGap = 0; this._infoN = 0; this._nudged = 0; this._loadedAt = performance.now();
        this._lastCmd = 0; this._lastSt = 0; this._sentMute = true;   // iframe always loads with mute=1
        const q = new URLSearchParams({
          autoplay: this._wantPlay ? 1 : 0, mute: 1, controls: 0, disablekb: 1, fs: 0, modestbranding: 1, rel: 0,
          playsinline: 1, iv_load_policy: 3, cc_load_policy: 0, showinfo: 0, enablejsapi: 1, start,
          origin: location.origin, widget_referrer: location.origin,
        });
        if (opts.loop) { q.set("loop", 1); q.set("playlist", keys[idx]); }
        f = document.createElement("iframe");
        const hosts = window.NIMBUS_YT_EMBEDS || (window.NIMBUS_YT_EMBED ? [window.NIMBUS_YT_EMBED] : CFG.embeds);
        f.src = hosts[Math.min(host, hosts.length - 1)] + encodeURIComponent(keys[idx]) + "?" + q;
        this._hosts = hosts.length;
        f.setAttribute("allow", "autoplay; encrypted-media; picture-in-picture");
        f.setAttribute("referrerpolicy", "strict-origin-when-cross-origin");   // YouTube error 153 without a referrer
        f.setAttribute("frameborder", "0"); f.tabIndex = -1; f.setAttribute("aria-hidden", "true"); f.title = "";
        f.width = CFG.vw; f.height = CFG.vh;
        f.style.width = CFG.vw + "px"; f.style.height = CFG.vh + "px";
        video.appendChild(f);
        this.fit();
        const me = f;
        f.addEventListener("load", () => {
          if (f !== me) return;
          this._loadedAt = performance.now();
          this._listen();
          if (this._wantPlay) setTimeout(() => { if (f === me && this._ps !== 1 && this._wantPlay) this._nudge(); }, 600);
        });
      },

      fit() {
        if (!f) return;
        const cw = layer.clientWidth, ch = layer.clientHeight;
        if (!cw || !ch) return;
        const vw = CFG.vw, vh = CFG.vh, t = CFG.titleCrop, b = CFG.bottomCrop;
        let s = Math.max(cw / vw, ch / vh);
        let fy = ch / (vh * s);
        const need = 1 - t - b;
        if (fy > need) { s *= fy / need; fy = need; }
        const crop = 1 - fy;
        const top = Math.min(Math.max(crop / 2, t), crop - b);
        const tx = (cw - vw * s) / 2, ty = -top * vh * s;
        f.style.transform = `translate(${tx.toFixed(2)}px,${ty.toFixed(2)}px) scale(${s.toFixed(5)})`;
      },

      _msg(d) {
        if (!this._heard) { this._heard = true; this._listen(); }
        if (d.event === "onError") return this._load();
        if (d.event === "onReady") {
          this._listen();
          if (this._wantPlay) { if (this._ps !== 1) this._send("playVideo"); setTimeout(() => { if (this._ps !== 1 && this._wantPlay) this._nudge(); }, 500); }
          else this._send("pauseVideo");
          return;
        }
        let st = null, info = d.info;
        if (d.event === "onStateChange") st = +(info && typeof info === "object" ? info.playerState : info);
        else if (d.event === "infoDelivery" && info) {
          const now = performance.now();
          if (this._lastInfo) { const gap = now - this._lastInfo; if (gap < 3000) { this._infoN++; this._infoGap = this._infoGap ? this._infoGap * 0.8 + gap * 0.2 : gap; } }
          this._lastInfo = now;
          if (typeof info.duration === "number" && info.duration > 0) this._dur = info.duration;
          if (typeof info.currentTime === "number") {
            if (info.currentTime > this._advT + 0.01 || info.currentTime < this._advT - 0.5) { this._advT = info.currentTime; this._lastAdv = now; }
            this._t = info.currentTime; this._tAt = now;
          }
          if (typeof info.playerState === "number") st = info.playerState;
          if (typeof info.muted === "boolean" && info.muted !== this._sentMute) {
            // player disagrees with what we last sent: re-assert (only "mute" is safe while visible)
            if (info.muted === false && this._shouldMute()) { this._sentMute = null; this._mute(true); }
            else if (info.muted === true && !this._shouldMute() && !this.visible) { this._sentMute = null; this._mute(false); }
          }
        }
        if (st !== null && !Number.isNaN(st)) this._onPlayerState(st);
      },

      _onPlayerState(st) {
        if (st === this._ps) return;
        const prev = this._ps;
        this._ps = st;
        this._lastSt = performance.now();
        if (st === 1) {
          clearTimeout(this._timers.giveUp);
          this._tAt = performance.now();
          if (!this._wantPlay) { this._send("pauseVideo"); return; }
          this._playSince = performance.now(); this._playT0 = this._t;
          this._setState("playing");
        } else {
          // anything that isn't PLAYING: YouTube may draw a spinner / overlay → hide right away
          this._hide(CFG.quickOut);
          if (st === 0) return this._ended();
          if (st === 2 && prev === 1 && this._wantPlay && this._soundJustOn()) return soundBlocked(this);
          if (st === 2 && this._wantPlay && prev === 1) this._send("playVideo");   // YouTube paused on its own
          if (st === 2 && !this._wantPlay) this._setState("paused");
        }
      },

      _nudge(force) {
        if (!f || this._done || !this._wantPlay || this._ps === 1) return;
        const t = performance.now();
        if (!force && t - this._nudged < 1500) return;
        this._nudged = t;
        this._listen(); this._mute(true); this._send("playVideo");
      },
      // How long YouTube may stay quiet before we assume the picture isn't really playing any more.
      _quietLimit() { return Math.max(CFG.silence, this._infoN >= 3 ? this._infoGap * 2.5 : 0); },
      _stallLimit() { return Math.max(CFG.stall, this._infoN >= 3 ? this._infoGap * 3 : 0); },
      _live() {   // fresh evidence the video is moving right now
        const t = performance.now();
        if (!this._lastInfo) return false;   // no progress reports at all → can't prove YouTube's UI is off screen
        return t - this._lastInfo <= this._quietLimit() && t - this._lastAdv <= this._stallLimit();
      },

      _tick() {
        if (this._done || !f) return;
        if (!this._heard && f) this._listen();
        const pnow = performance.now();
        // Not playing yet: nudge (Safari), then try the other embed host, then the next key — only while on screen.
        if (this._wantPlay && this._ps !== 1 && !this.everShown && this._loadedAt && !document.hidden && this._inView) {
          const waited = pnow - this._loadedAt;
          if (waited > CFG.nudge && pnow - this._nudged > CFG.nudge / 2) this._nudge();
          if (waited > CFG.hostSwitch && host + 1 < (this._hosts || 1)) return this._load(true);
          if (waited > CFG.giveUp) return this._load();
        } else if (this._ps === 1 || !this._wantPlay || document.hidden || !this._inView) {
          if (!this._inView || document.hidden || !this._wantPlay) this._loadedAt = pnow;   // don't count offscreen time
        }
        if (this._ps === 1 && this._soundJustOn() && this._sentMute === false && this._lastAdv && pnow - this._lastAdv > 900 && pnow - this._unmuteAt > 900) {
          this._hide(CFG.quickOut); soundBlocked(this);
        }
        // Visible but YouTube went quiet or the clock stopped: something of YouTube's may be on screen → cover it.
        if (this.visible && !this._live()) this._hide(CFG.quickOut);
        if (this.visible && this._ps !== 1) this._hide(CFG.quickOut);
        const now = this._now();
        if (this._ps === 1 && this._wantPlay) {
          const after = this.everShown ? CFG.resumeAfter : CFG.revealAfter;
          const delay = this.everShown ? 60 : CFG.revealDelay;
          const nearEnd = this._dur > 0 && now >= this._dur - CFG.endGuard;
          const pn = performance.now();
          const ready = !this.visible && !nearEnd && this._live() && this._lastAdv && now - this._playT0 >= after && pn - this._playSince >= delay && this._tAt;
          if (ready && !this._muted && this._sentMute !== false) this._mute(false);   // unmute under the cover, then wait out the bezel
          if (ready && pn - this._lastCmd >= CFG.cmdGuard && pn - this._lastSt >= CFG.cmdGuard) this._show();
          if (nearEnd) this._endSoon();
          if (this.visible && opts.maxSecs && this._shown() >= opts.maxSecs) this._endSoon(true);
        }
      },
      _shown() { return (this._shownMs + (this.visible ? performance.now() - this._shownAt : 0)) / 1000; },

      _show() {
        if (this.visible || this._done) return;
        this.visible = true; this._shownAt = performance.now();
        video.style.setProperty("--nt-fade", CFG.fade + "ms");
        video.classList.add("nt-on");
        this._applySound();
        if (!this.everShown) { this.everShown = true; opts.onShow && opts.onShow(c); }
      },
      _hide(ms) {
        if (this.visible) { this._shownMs += performance.now() - this._shownAt; this.visible = false; }
        video.style.setProperty("--nt-fade", (ms || 0) + "ms");
        video.classList.remove("nt-on");
        this._applySound();
      },
      _endSoon(force) {
        if (this._ending) return;
        this._ending = true;
        this._hide(CFG.fadeOut);
        setTimeout(() => {
          this._ending = false;
          if (this._done) return;
          if (opts.loop && !force) { this._send("seekTo", [start, true]); this._playT0 = start; this._t = start; this._tAt = performance.now(); this._playSince = performance.now(); return; }
          this._send("pauseVideo");
          this._ended();
        }, CFG.fadeOut + 20);
      },
      _ended() {
        if (opts.loop && !this._done && this._ps === 0) { this._send("seekTo", [start, true]); this._send("playVideo"); return; }
        this._finish();
      },
      _finish() {
        if (this._done) return;
        this._hide(CFG.fadeOut);
        this._done = true; this._wantPlay = false;
        this._setState("ended");
        this._cleanup(true);
        opts.onEnd && opts.onEnd(c, this.everShown);
      },
      _fail() {
        this._done = true; this._wantPlay = false;
        this._setState("error");
        this._cleanup(true);
        if (this.everShown) opts.onEnd && opts.onEnd(c, true);
        opts.onError && opts.onError(c);
      },

      _shouldMute() { return this._muted || !this.visible || (SAFARI && SOUND.blocked); },
      _soundJustOn() { return SAFARI && this._unmuteAt && performance.now() - this._unmuteAt < 3500; },
      _applySound() {
        if (this._shouldMute()) return this._mute(true);
        for (const o of REG) if (o !== c && !o._muted) { o._muted = true; o._applySound(); }
        if (this._sentMute !== false) {
          // unmuting while on screen: send it raw (a user's own mute toggle) without hiding the picture
          this._sentMute = false; this._unmuteAt = performance.now();
          try { f && f.contentWindow && f.contentWindow.postMessage(JSON.stringify({ event: "command", func: "unMute", args: [] }), "*"); } catch {}
          this._send("setVolume", [100]);
        }
      },

      // ── public ──
      play() {
        if (this._done) return;
        this._wantPlay = true;
        if (!f) return;
        if (this._ps === 1) { this._playSince = performance.now(); this._playT0 = this._now(); this._setState("playing"); }
        else this._send("playVideo");
      },
      _pauseNow() { this._wantPlay = false; this._hide(CFG.quickOut); this._send("pauseVideo"); this._setState("paused"); },
      pause() {
        if (this._done) return;
        this._wantPlay = false;
        this._setState("paused");
        if (!this.visible) { this._send("pauseVideo"); return; }
        this._hide(CFG.fadeOut);
        clearTimeout(this._timers.pause);
        this._timers.pause = setTimeout(() => { if (!this._wantPlay) this._send("pauseVideo"); }, CFG.fadeOut + 20);
      },
      mute(m) { if (!m) SOUND.blocked = false; this._muted = !!m; this._applySound(); },   // a user's own unmute retries sound
      isMuted() { return this._muted; },
      destroy() { this._done = true; this._wantPlay = false; this._cleanup(false); },

      _cleanup(fadeFirst) {
        clearInterval(this._timers.tick); clearTimeout(this._timers.giveUp); clearTimeout(this._timers.pause);
        ro.disconnect(); REG.delete(c); if (io) io.unobserve(layer);
        const old = f, lay = layer;
        f = null;
        const kill = () => { try { old && old.contentWindow && old.contentWindow.postMessage(JSON.stringify({ event: "command", func: "stopVideo", args: [] }), "*"); } catch {} old && old.remove(); if (!fadeFirst) lay.remove(); };
        if (fadeFirst) setTimeout(kill, CFG.fadeOut + 50); else kill();
      },
    };

    REG.add(c);
    if (io) io.observe(layer);
    const ro = new ResizeObserver(() => { if (!container.isConnected) return c.destroy(); c.fit(); });
    ro.observe(layer);
    c._timers.tick = setInterval(() => c._tick(), 50);
    if (!keys.length) { setTimeout(() => c._fail(), 0); return c; }
    c._load();
    return c;
  }

  window.NimbusTrailer = {
    create, preconnect, CFG, SAFARI,
    get soundBlocked() { return SOUND.blocked; },
    muteAll() { for (const c of REG) c.mute(true); },
    pauseAll() { for (const c of REG) c.pause(); },
    get active() { return [...REG]; },
  };
  if (document.head) preconnect(); else document.addEventListener("DOMContentLoaded", preconnect);
})();
