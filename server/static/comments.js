/* Nimbus — Disqus comments under films, shows and single episodes (the Rust core's comments.rs).
   Nothing is fetched from Disqus until someone presses "Show comments": the thread then loads inside
   /embed/comments, a sandboxed page with no access to Nimbus (see comments.rs). Episodes you haven't watched get a
   spoiler warning first. Thread ids are TMDB ids, so every Nimbus that uses the same Disqus site shares them:
     nimbus-tmdb-movie-<id>   nimbus-tmdb-tv-<id>   nimbus-tmdb-tv-<id>-s<S>e<E>
   Who sees it: the server says (GET /api/comments: off, no shortname, or a limited profile); this profile can switch
   comments off (synced pref "commentsOff"), and so can this device (localStorage). On the Python fallback the
   endpoint is missing: comments are hidden, and admins are told they need the Rust core. */
(function () {
  "use strict";
  const DEV_KEY = "nimbus.comments.deviceOff";
  let cfg = null, cfgAt = 0, cfgQ = "", loading = null;
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const profileQ = () => { try { return (typeof PROFILE !== "undefined" && PROFILE && PROFILE.id) ? "?p=" + encodeURIComponent(PROFILE.id) : ""; } catch (e) { return ""; } };
  const deviceOff = () => { try { return localStorage.getItem(DEV_KEY) === "1"; } catch (e) { return false; } };
  const profileOff = () => { try { return !!(STATE.prefs && STATE.prefs.commentsOff); } catch (e) { return false; } };

  /** The server's answer, cached for a minute. {available, reason, shortname, canChange, ...} or {needsRust:true}. */
  function config(force) {
    const q = profileQ();
    if (!force && cfg && cfgQ === q && Date.now() - cfgAt < 60000) return Promise.resolve(cfg);
    if (loading) return loading;
    loading = fetch("/api/comments" + q, { credentials: "same-origin" }).then(async (r) => {
      if (r.status === 404) return { available: false, reason: "needs-rust", needsRust: true };
      const j = await r.json().catch(() => null);
      return r.ok && j ? j : { available: false, reason: "error" };
    }).catch(() => ({ available: false, reason: "error" })).then((j) => { cfg = j; cfgAt = Date.now(); cfgQ = q; loading = null; return j; });
    return loading;
  }
  const kindOf = (t) => (t && (t.type === "show" || t.type === "tv") ? "tv" : "movie");
  function thread(t, ep) {
    const k = kindOf(t), id = Number(t && t.tmdbId);
    if (!id) return null;
    if (ep && ep.season != null && ep.episode != null) {
      const s = Number(ep.season), e = Number(ep.episode);
      return { id: `nimbus-tmdb-tv-${id}-s${s}e${e}`, url: `https://nimbus.invalid/t/tv/${id}/s${s}e${e}`,
        title: `${t.title || ""} · S${s}:E${e}${ep.title ? " “" + ep.title + "”" : ""}` };
    }
    return { id: `nimbus-tmdb-${k}-${id}`, url: `https://nimbus.invalid/t/${k}/${id}`, title: `${t.title || ""}${t.year ? " (" + t.year + ")" : ""}` };
  }
  function frame(c, th) {
    const f = document.createElement("iframe");
    f.className = "cm-frame";
    f.title = "Comments";
    f.setAttribute("sandbox", "allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms");
    f.setAttribute("referrerpolicy", "origin");
    f.setAttribute("loading", "lazy");
    f.src = "/embed/comments#" + ["s=" + encodeURIComponent(c.shortname), "id=" + encodeURIComponent(th.id),
      "url=" + encodeURIComponent(th.url), "title=" + encodeURIComponent(th.title.slice(0, 200))].join("&");
    const onMsg = (e) => {
      if (!f.isConnected) { window.removeEventListener("message", onMsg); return; }
      if (e.source !== f.contentWindow || !e.data || e.data.nimbusComments !== "height") return;
      const h = Math.max(120, Math.min(20000, Number(e.data.h) || 0));
      f.style.height = h + "px";
    };
    window.addEventListener("message", onMsg);
    return f;
  }
  /** Fill `box` with a "Show comments" button (and a spoiler gate when `spoiler`), or nothing when comments are off. */
  async function fill(box, t, ep, opts) {
    if (!box || !t || !t.tmdbId) return false;
    const c = await config();
    if (!box.isConnected) return false;
    const th = thread(t, ep);
    if (!th) return false;
    if (!c.available) {
      box.innerHTML = "";
      if (c.canChange && c.reason === "no-shortname" && !ep)
        box.append(el(`<p class="cm-hint">Add a Disqus shortname in <a href="#/settings/watching/comments">Settings → Watching → Comments</a> to turn on comments.</p>`));
      else if (c.needsRust && (typeof CAN_ADMIN !== "undefined" && CAN_ADMIN) && !ep)
        box.append(el(`<p class="cm-hint">This needs the Rust core (Settings → This server → Server core).</p>`));
      return false;
    }
    if (profileOff() || deviceOff()) { box.innerHTML = ""; return false; }
    const spoiler = ep && !(opts && opts.watched);
    box.innerHTML = spoiler
      ? `<div class="cm-gate"><p>You haven't watched this episode yet — comments may contain spoilers.</p><button type="button" class="cm-btn">Show anyway</button></div>`
      : `<button type="button" class="cm-btn">${ep ? "Show comments" : "Show comments"}</button><span class="cm-note">Comments are hosted by Disqus.</span>`;
    box.querySelector(".cm-btn").onclick = (e) => {
      e.stopPropagation();
      box.innerHTML = "";
      box.append(frame(c, th));
    };
    return true;
  }
  /** The title page's "Comments" section (films and whole shows). */
  function mountTitle(sec, t) {
    if (!sec) return;
    sec.innerHTML = `<h3>Comments</h3><div class="cm-box"></div>`;
    fill(sec.querySelector(".cm-box"), t, null).then((on) => {
      if (!on && !sec.querySelector(".cm-hint")) sec.style.display = "none";
    });
  }
  /** A small "Comments" button on one episode row; opens that episode's thread under the row. */
  function episodeButton(row, t, ep, opts) {
    if (!row || !t || !t.tmdbId || ep == null) return;
    config().then((c) => {
      if (!c.available || profileOff() || deviceOff() || !row.isConnected) return;
      const host = row.querySelector(".ep-main") || row;
      const b = el(`<button type="button" class="cm-ep-btn" title="Comments on this episode">💬 Comments</button>`);
      b.onclick = (e) => {
        e.stopPropagation();
        let panel = row.nextElementSibling && row.nextElementSibling.classList.contains("cm-ep-panel") ? row.nextElementSibling : null;
        if (panel) { panel.remove(); b.classList.remove("on"); return; }
        panel = el(`<div class="cm-ep-panel"><div class="cm-box"></div></div>`);
        panel.addEventListener("click", (ev) => ev.stopPropagation());
        row.after(panel);
        b.classList.add("on");
        fill(panel.querySelector(".cm-box"), t, ep, opts);
      };
      host.append(b);
    });
  }

  /** Settings → Watching → Comments: everyone gets the profile / device switches; owners and admins set the site. */
  function mountSettings(body) {
    if (!body || body.querySelector(".cm-settings")) return;
    const sec = el(`<section class="cm-settings set-card" id="commentsSettings"></section>`);
    body.appendChild(sec);
    const draw = async (msg) => {
      const c = await config(true);
      const admin = !!c.canChange;
      const admBlock = c.needsRust
        ? `<p class="q-help"><b>This needs the Rust core.</b> ${(typeof CAN_ADMIN !== "undefined" && CAN_ADMIN) ? "Switch in This server → Server core." : "Ask whoever runs this server to switch to it."}</p>`
        : admin ? `
        <label class="q-row"><span><b>Disqus shortname</b><small>From your Disqus site's settings (e.g. <i>my-nimbus</i>). Empty turns comments off.</small></span>
          <input type="text" class="cm-short" spellcheck="false" autocomplete="off" maxlength="80" placeholder="my-nimbus" value="${esc(c.shortname || "")}"></label>
        <label class="q-row"><span><b>Comments</b><small>Show a Comments section on films, shows and episodes</small></span><input type="checkbox" class="cm-on" ${c.enabled ? "checked" : ""}></label>
        <label class="q-row"><span><b>Hide for limited profiles</b><small>Profiles with parental limits never load Disqus</small></span><input type="checkbox" class="cm-kids" ${c.hideRestricted ? "checked" : ""}></label>` : "";
      sec.innerHTML = `<h3>Comments</h3>
        <p class="q-help">Talk about films, shows and single episodes with everyone using the same Disqus site. Comments load only when you press “Show comments”; opening them contacts Disqus, a third-party service that may use cookies and tracking (see its privacy policy).</p>
        ${admBlock}
        ${c.needsRust ? "" : `<label class="q-row"><span><b>Show comments on this profile</b><small>Your choice, on every device</small></span><input type="checkbox" class="cm-prof" ${profileOff() ? "" : "checked"}></label>
        <label class="q-row"><span><b>Show comments on this device</b><small>Only here</small></span><input type="checkbox" class="cm-dev" ${deviceOff() ? "" : "checked"}></label>`}
        <p class="q-msg">${esc(msg || "")}</p>`;
      const save = async (patch) => {
        try {
          const r = await fetch("/api/comments/config", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) });
          const j = await r.json().catch(() => ({}));
          draw(r.ok ? "Saved" : (j.error || "Couldn't save that."));
        } catch (e) { draw("Couldn't reach the server."); }
      };
      const short = sec.querySelector(".cm-short");
      if (short) short.onchange = () => save({ shortname: short.value });
      const on = sec.querySelector(".cm-on"); if (on) on.onchange = () => save({ enabled: on.checked });
      const kids = sec.querySelector(".cm-kids"); if (kids) kids.onchange = () => save({ hideRestricted: kids.checked });
      const prof = sec.querySelector(".cm-prof");
      if (prof) prof.onchange = () => {
        try { STATE.prefs = Object.assign({}, STATE.prefs || {}, { commentsOff: !prof.checked }); queueState({ prefs: { commentsOff: !prof.checked } }); } catch (e) { /* no profile */ }
        draw("Saved for this profile");
      };
      const dev = sec.querySelector(".cm-dev");
      if (dev) dev.onchange = () => { try { localStorage.setItem(DEV_KEY, dev.checked ? "0" : "1"); } catch (e) { /* private mode */ } draw("Saved for this device"); };
    };
    draw();
  }

  window.NimbusComments = { config, mountTitle, episodeButton, mountSettings, thread };
})();
