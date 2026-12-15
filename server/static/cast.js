/* Casting from the web player: Chromecast (Chrome, through Google's Cast SDK) and AirPlay (Safari).
 *
 * Chromecast: the TV fetches the video itself, so the server hands out a short-lived address on the home network
 * (POST /api/cast/start → /cast/<ticket>/…, see server-rs/src/cast.rs). While casting, this player stays on screen
 * as the remote: play / pause / skip / the progress bar control the TV, and "Stop casting" carries on here from
 * where the TV was.
 * AirPlay: Safari does it all; we only show its button when an AirPlay device is around.
 *
 * app.js calls NimbusCast.attach(el, video, info) when the player opens, and asks NimbusCast.active before its own
 * play / pause / seek, handing them over with toggle() / seek(t) while casting.
 */
(function () {
  "use strict";
  const ICON = '<svg viewBox="0 0 24 24"><path d="M3 18.5a2.5 2.5 0 0 1 2.5 2.5M3 14.5a6.5 6.5 0 0 1 6.5 6.5M3 10.5A10.5 10.5 0 0 1 13.5 21M3 7V5.5A1.5 1.5 0 0 1 4.5 4h15A1.5 1.5 0 0 1 21 5.5v13a1.5 1.5 0 0 1-1.5 1.5H17"/></svg>';
  const AIRPLAY = '<svg viewBox="0 0 24 24"><path d="M6 17H4.5A1.5 1.5 0 0 1 3 15.5v-10A1.5 1.5 0 0 1 4.5 4h15A1.5 1.5 0 0 1 21 5.5v10a1.5 1.5 0 0 1-1.5 1.5H18M12 15l5 6H7z"/></svg>';
  const S = { sdk: null, ready: false, devices: false, active: false, ticket: null, player: null, ctl: null, info: null, el: null, v: null, timer: 0 };

  function chromeCastPossible() {
    return !!window.chrome && window.isSecureContext !== false && !/Edg\//.test(navigator.userAgent) && !window.__TAURI__ && !window.webkit?.messageHandlers?.nimbus;
  }

  function loadSdk() {
    if (S.sdk || !chromeCastPossible()) return S.sdk;
    S.sdk = new Promise((resolve) => {
      window.__onGCastApiAvailable = (ok) => {
        if (!ok || !window.cast?.framework) return resolve(false);
        const ctx = cast.framework.CastContext.getInstance();
        ctx.setOptions({ receiverApplicationId: chrome.cast.media.DEFAULT_MEDIA_RECEIVER_APP_ID, autoJoinPolicy: chrome.cast.AutoJoinPolicy.ORIGIN_SCOPED });
        S.player = new cast.framework.RemotePlayer();
        S.ctl = new cast.framework.RemotePlayerController(S.player);
        const upd = () => { S.devices = ctx.getCastState() !== cast.framework.CastState.NO_DEVICES_AVAILABLE; buttons(); };
        ctx.addEventListener(cast.framework.CastContextEventType.CAST_STATE_CHANGED, upd);
        ctx.addEventListener(cast.framework.CastContextEventType.SESSION_STATE_CHANGED, (e) => {
          const st = cast.framework.SessionState;
          if (e.sessionState === st.SESSION_ENDED || e.sessionState === st.SESSION_START_FAILED) stopped();
        });
        S.ready = true; upd(); resolve(true);
      };
      const s = document.createElement("script");
      s.src = "https://www.gstatic.com/cv/js/sender/v1/cast_sender.js?loadCastFramework=1";
      s.async = true;
      s.onerror = () => resolve(false);
      document.head.append(s);
    });
    return S.sdk;
  }

  function buttons() {
    if (!S.el) return;
    const b = S.el.querySelector('[data-a="cast"]');
    if (b) b.hidden = !(S.ready && S.devices) && !S.active;
  }

  function overlay(on, name) {
    if (!S.el) return;
    let o = S.el.querySelector(".pl-casting");
    if (!on) { o?.remove(); S.el.classList.remove("casting"); return; }
    if (!o) {
      o = document.createElement("div");
      o.className = "pl-casting";
      S.el.append(o);
    }
    S.el.classList.add("casting");
    o.innerHTML = `<div class="pl-casting-card">${ICON}<div><b>Playing on ${esc(name || "your TV")}</b><span>This screen is the remote.</span></div><button class="btn btn-white" type="button">Stop casting</button></div>`;
    o.querySelector("button").onclick = () => stop();
  }
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  async function start() {
    if (!(await loadSdk())) return;
    const ctx = cast.framework.CastContext.getInstance();
    try { if (!ctx.getCurrentSession()) await ctx.requestSession(); } catch (e) { return; }   // closed the picker
    const sess = ctx.getCurrentSession(); if (!sess || !S.info) return;
    const v = S.v, at = v.currentTime || 0;
    let j;
    try {
      const r = await fetch("/api/cast/start?v=" + encodeURIComponent(S.info.path), { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      j = await r.json();
      if (!r.ok) throw new Error(j.error || "Couldn't cast this");
    } catch (e) { toastMsg(e.message); return; }
    const mi = new chrome.cast.media.MediaInfo(j.url, j.contentType);
    mi.streamType = chrome.cast.media.StreamType.BUFFERED;
    const md = new chrome.cast.media.MovieMediaMetadata();
    md.title = S.info.title || "";
    if (S.info.subtitle) md.subtitle = S.info.subtitle;
    if (S.info.poster) md.images = [new chrome.cast.Image(new URL(S.info.poster, location.href).href)];
    mi.metadata = md;
    const req = new chrome.cast.media.LoadRequest(mi);
    req.currentTime = at; req.autoplay = true;
    try { await sess.loadMedia(req); } catch (e) { toastMsg("The TV couldn't play this video"); return; }
    S.active = true; S.ticket = j.ticket;
    v.pause(); v.muted = true;
    overlay(true, sess.getCastDevice()?.friendlyName);
    buttons();
    clearInterval(S.timer);
    // the progress bar here follows the TV
    S.timer = setInterval(() => {
      if (!S.active || !S.player) return;
      const t = S.player.currentTime;
      if (Math.abs((S.v.currentTime || 0) - t) > 1.5) { try { S.v.currentTime = t; } catch (e) {} }
      S.el?.querySelector('[data-a="toggle"]')?.classList.toggle("remote-paused", !!S.player.isPaused);
    }, 1000);
  }

  function stopped() {
    if (!S.active) return;
    const t = S.player?.currentTime || S.v?.currentTime || 0;
    S.active = false; clearInterval(S.timer);
    if (S.ticket) fetch("/api/cast/stop", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ticket: S.ticket }) }).catch(() => {});
    S.ticket = null;
    overlay(false);
    if (S.v) { S.v.muted = false; try { S.v.currentTime = t; } catch (e) {} }
    buttons();
  }

  function stop() {
    try { cast.framework.CastContext.getInstance().endCurrentSession(true); } catch (e) {}
    stopped();
  }

  function toastMsg(m) { (window.toast || window.alert)(m); }

  function airplay(v) {
    const b = S.el && S.el.querySelector('[data-a="airplay"]');
    if (!b || !window.WebKitPlaybackTargetAvailabilityEvent) return;
    v.addEventListener("webkitplaybacktargetavailabilitychanged", (e) => { b.hidden = e.availability !== "available"; });
    b.onclick = (e) => { e.stopPropagation(); v.webkitShowPlaybackTargetPicker(); };
  }

  window.NimbusCast = {
    get active() { return S.active; },
    /** the buttons for the controls bar (hidden until a device is found) */
    buttonsHtml() {
      return `<button class="pl-btn" data-a="cast" title="Cast to a TV" hidden>${ICON}</button>`
        + (window.WebKitPlaybackTargetAvailabilityEvent ? `<button class="pl-btn" data-a="airplay" title="AirPlay" hidden>${AIRPLAY}</button>` : "");
    },
    attach(el, v, info) {
      if (S.active && S.info && S.info.path !== info.path) stop();
      S.el = el; S.v = v; S.info = info;
      buttons(); airplay(v);
      loadSdk();
      if (S.active) overlay(true);
    },
    detach() { if (S.active) stop(); S.el = null; S.v = null; },
    click() { S.active ? stop() : start(); },
    toggle() { if (S.ctl) S.ctl.playOrPause(); },
    seek(t) { if (S.player && S.ctl) { S.player.currentTime = Math.max(0, t); S.ctl.seek(); } },
    seekBy(d) { if (S.player) this.seek((S.player.currentTime || 0) + d); },
  };
})();
