"use strict";
/* People and devices on the Account page: the three roles (Owner / Admin / Member), what each person may do on
   this server, every device for the owner and admins, putting a profile on another device (with approval), and the
   "is your profile already somewhere?" start for people who are new to a server.
   Mounts into account.js's slots ("nimbus:account-rendered") and uses pinlock.js for dialogs and the number pad.
   The server (accounts.py) enforces all of it; nothing here is trusted. */
window.NimbusPeople = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const say = (m) => (typeof window.toast === "function" ? window.toast(m) : null);
  const A = () => window.NimbusAccount || {};
  const P = () => window.NimbusPin;
  const api = (m, p, b) => P()._api(m, p, b);
  const auth = () => (A().state && A().state()) || {};
  const rankOf = (role) => ({ owner: 3, coowner: 2, admin: 2, member: 0 }[role] || 0);
  const ROLE = { owner: "Owner", admin: "Admin", coowner: "Admin", member: "Member" };
  const ROLE_SUB = {
    admin: "Runs the server with you: people, settings, the library and deleting. Can't remove the owner.",
    member: "Watches, downloads for offline and asks for titles. Can't change this server unless you allow it below.",
  };
  /* What a member can be allowed to do (PATCH /api/users/<id> {grants}). A server that only knows the older single
     grant (perms.canAddToServer) gets one switch that covers all five. Deleting, settings and people stay with the
     owner and admins. */
  const PERMS = [
    ["download", "Send downloads to this server", "Start downloads from Prowlarr that are saved here."],
    ["upload", "Add files", "Upload their own films and episodes to the library."],
    ["editLibrary", "Edit library & subtitles", "Fix matches, artwork and names, and fetch or adjust subtitles."],
    ["approveRequests", "Approve requests", "Say yes or no when other people ask for a title."],
    ["convert", "Shrink files", "Re-encode films here to save space."],
  ];
  const permsOf = (p) => p.perms || {};
  const granular = (p) => !!p && (p.grants !== undefined || "download" in permsOf(p));
  const grantOf = (p, k) => { const g = (p.grants || {})[k]; return g === undefined ? (p.grants ? false : !!permsOf(p)[k]) : g; };   // true | false | [deviceIds]
  const has = (p, k) => { const g = grantOf(p, k); return g === true || (Array.isArray(g) && g.length > 0); };
  const grant = (p) => !!permsOf(p).canAddToServer;
  const anyGrant = (p) => (granular(p) ? PERMS.some(([k]) => has(p, k)) : grant(p));
  const onlyDevices = (p) => { for (const [k] of PERMS) { const g = grantOf(p, k); if (Array.isArray(g) && g.length) return g; } return null; };
  const adminRole = (list) => ((list || []).some((u) => u.role === "coowner") || !(list || []).some(granular) ? "coowner" : "admin");   // what this server calls an Admin
  const ICON = {
    lock: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2.2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>`,
    check: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>`,
    dev: (pf) => (/tv/i.test(pf || "") ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="12" rx="2"/><path d="M8 21h8"/></svg>`
      : /android|ios|phone/i.test(pf || "") ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="7" y="3" width="10" height="18" rx="2.2"/><path d="M11 18h2"/></svg>`
      : `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="5" width="16" height="11" rx="1.8"/><path d="M2 19h20"/></svg>`),
  };
  const ago = (t) => { if (!t) return "never"; const s = Date.now() / 1000 - t; return s < 90 ? "just now" : s < 3600 ? Math.round(s / 60) + " min ago" : s < 86400 ? Math.round(s / 3600) + " h ago" : Math.round(s / 86400) + " days ago"; };
  const limitWords = (d) => {
    const lim = d.limits || {}, out = [];
    if (lim.kidsDevice) out.push("Kids device");
    if (d.mode === "listed") out.push(d.profiles && d.profiles.length ? `${d.profiles.length} profile${d.profiles.length === 1 ? "" : "s"}` : "No profiles yet");
    if (lim.noUpdate) out.push("No downloads or changes");
    if (lim.noSettings) out.push("No settings");
    return out.join(" · ");
  };

  // ------------------------------------------------------------------ what a person may do
  function personSheet(p, me, onChange, users) {
    const boss = rankOf(me.role) >= 2, canRole = me.role === "owner" || rankOf(me.role) > rankOf(p.role);
    const adminIs = adminRole(users || [p, me]);
    const w = P().dialog(p.name, `<div class="ppl-sheet">
      <h4>Role</h4>
      <div class="ppl-roles" role="radiogroup" aria-label="Role">${["admin", "member"].map((r) => `<button type="button" role="radio" data-role="${r}" aria-checked="${ROLE[p.role] === ROLE[r]}"${canRole && (r !== "admin" || me.role === "owner") ? "" : " disabled"}>
        <b>${ROLE[r]}</b><span>${ROLE_SUB[r]}</span></button>`).join("")}</div>
      <div class="ppl-perms"></div>
      ${me.role === "owner" && typeof p.shareArtworkKeys === "boolean" ? `<label class="ppl-opt"><div><b>Share artwork API keys</b><span>Lets this account copy your TMDB and Fanart.tv keys for artwork on its own devices.</span></div><span class="acct-switch"><input type="checkbox" data-share-artwork${p.shareArtworkKeys ? " checked" : ""}><i></i></span></label>` : ""}
      <p class="acct-err" hidden></p></div>`, true);
    const box = w.querySelector(".ppl-perms"), err = w.querySelector(".acct-err");
    const patch = async (body, fb) => {
      err.hidden = true;
      const r = await api("PATCH", "/api/users/" + encodeURIComponent(p.id), body);
      if (!r.ok) { err.textContent = r.j.error || fb; err.hidden = false; return false; }
      const fresh = r.j.user || r.j;
      if (fresh && fresh.id === p.id) Object.assign(p, fresh);
      else {
        if (body.role) p.role = body.role;
        if (body.perms) p.perms = Object.assign({}, permsOf(p), body.perms);
        if (body.grants) p.grants = Object.assign({}, p.grants || {}, body.grants);
      }
      onChange && onChange(p);
      return true;
    };
    const artwork = w.querySelector("[data-share-artwork]");
    if (artwork) artwork.onchange = async () => {
      artwork.disabled = true;
      try {
        await patch({ shareArtworkKeys: artwork.checked }, "Couldn't change artwork sharing.");
      } finally {
        artwork.checked = p.shareArtworkKeys;
        artwork.disabled = false;
      }
    };
    let only = onlyDevices(p);                 // null = every device
    const valueFor = (on) => (on ? (only && only.length ? only.slice() : true) : false);
    const paintPerms = async () => {
      if (rankOf(p.role) >= 2) { box.innerHTML = `<p class="ppl-note">Admins can do everything on this server except remove the owner or hand the server to someone else.</p>`; return; }
      const many = granular(p), on = grant(p);
      box.innerHTML = `<h4>On this server, ${esc(p.name)} can</h4>
        <ul class="ppl-always"><li>${ICON.check}Watch everything their parental controls allow</li><li>${ICON.check}Download for offline on their own devices</li><li>${ICON.check}Search for releases and ask for titles</li></ul>
        <h4>Also allow</h4>
        ${many ? PERMS.map(([k, t, d]) => `<label class="ppl-opt"><div><b>${t}</b><span>${d}</span></div><span class="acct-switch"><input type="checkbox" data-perm="${k}"${has(p, k) ? " checked" : ""}><i></i></span></label>`).join("")
          : `<label class="ppl-opt"><div><b>Add to and edit this server</b><span>Everything in the list below.</span></div><span class="acct-switch"><input type="checkbox" data-perm="canAddToServer"${on ? " checked" : ""}><i></i></span></label>
             <ul class="ppl-covers${on ? " on" : ""}">${PERMS.map(([, t, d]) => `<li><b>${t}</b><span>${d}</span></li>`).join("")}</ul>`}
        <p class="ppl-note ppl-never">${ICON.lock}Deleting, server settings and managing people always stay with the owner and admins.</p>
        <div class="ppl-narrow" hidden></div>`;
      box.querySelectorAll("[data-perm]").forEach((i) => i.addEventListener("change", async () => {
        const k = i.dataset.perm;
        const ok = await patch(k === "canAddToServer" ? { perms: { canAddToServer: i.checked } } : { grants: { [k]: valueFor(i.checked) } }, "Couldn't change that.");
        if (!ok) { i.checked = !i.checked; return; }
        box.querySelector(".ppl-covers")?.classList.toggle("on", i.checked);
        say(i.checked ? `${p.name} can now do that` : `${p.name} can no longer do that`);
        narrow();
      }));
      narrow();
    };
    const devicesOf = async () => {
      let r = await api("GET", "/api/devices?user=" + encodeURIComponent(p.id));
      if (r.ok && (r.j.devices || []).every((d) => !d.user || d.user.id === p.id) && (r.j.devices || []).some((d) => d.user)) return r.j.devices;
      r = await api("GET", "/api/limits/devices");
      return r.ok ? (r.j.devices || []).filter((d) => d.userId === p.id) : [];
    };
    const narrow = async () => {
      const host = box.querySelector(".ppl-narrow");
      if (!host) return;
      const any = anyGrant(p);
      host.hidden = !any || !granular(p);        // per-device narrowing needs the separate grants
      if (host.hidden || !boss) return;
      const devs = await devicesOf();
      if (!devs.length) { host.innerHTML = `<p class="ppl-note">${esc(p.name)} hasn't signed in on a device yet. Once they have, you can limit this to particular devices.</p>`; return; }
      host.innerHTML = `<label class="ppl-opt"><div><b>Only on these devices…</b><span>Leave off to allow it on every device ${esc(p.name)} signs in on.</span></div><span class="acct-switch"><input type="checkbox" data-only${only ? " checked" : ""}><i></i></span></label>
        <div class="ppl-devpick"${only ? "" : " hidden"}>${devs.map((d) => `<label class="${only && only.includes(d.id) ? "on" : ""}"><input type="checkbox" value="${esc(d.id)}"${only && only.includes(d.id) ? " checked" : ""}><span class="ppl-ic">${ICON.dev(d.platform)}</span>${esc(d.name || "Device")}</label>`).join("")}</div>`;
      const sw = host.querySelector("[data-only]"), pick = host.querySelector(".ppl-devpick");
      const save = async () => {
        const ids = sw.checked ? [...pick.querySelectorAll("input:checked")].map((i) => i.value) : null;
        if (sw.checked && !ids.length) { err.textContent = "Pick at least one device, or turn “Only on these devices” off."; err.hidden = false; return; }
        const before = only; only = ids;
        const grants = {}; PERMS.forEach(([k]) => { if (has(p, k)) grants[k] = valueFor(true); });
        if (!(await patch({ grants }, "Couldn't change the devices."))) only = before;
      };
      sw.addEventListener("change", () => { pick.hidden = !sw.checked; if (!sw.checked) save(); else if (pick.querySelector("input:checked")) save(); });
      pick.querySelectorAll("input").forEach((i) => i.addEventListener("change", () => { i.parentElement.classList.toggle("on", i.checked); save(); }));
    };
    w.querySelectorAll("[data-role]").forEach((b) => b.addEventListener("click", async () => {
      if (b.disabled || b.getAttribute("aria-checked") === "true") return;
      if (!(await patch({ role: b.dataset.role === "admin" ? adminIs : "member" }, "Couldn't change the role."))) return;
      w.querySelectorAll("[data-role]").forEach((x) => x.setAttribute("aria-checked", String(x === b)));
      say(`${p.name} is now ${b.dataset.role === "admin" ? "an admin" : "a member"}`);
      paintPerms();
    }));
    paintPerms();
    return w;
  }

  // ------------------------------------------------------------------ every device (owner / admins)
  /* Limits for one device: which profiles it has (/api/handoff/devices/<id>) and what it may do (/api/limits/device).
     myProfiles = the profiles of the person looking, used for names and for choosing on their own devices. */
  function limitsSheet(d, myProfiles, me, onChange) {
    const lim = d.limits || {}, own = d.userId === me.id, whose = own ? "your" : `${d.userName || "their"}'s`;
    const listed = d.mode === "listed", has = new Set(d.profiles || []);
    const w = P().dialog(`Limits for ${d.name || "this device"}`, `<form class="ppl-sheet" novalidate>
      <p class="ppl-note">What this device may do, on top of what ${own ? "your" : esc(d.userName || "the person") + "'s"} account allows. Only the owner and admins can change this.</p>
      ${d.mode ? `<h4>Profiles on this device</h4>
        <div class="ppl-roles two" role="radiogroup" aria-label="Profiles on this device">
          <button type="button" role="radio" data-mode="listed" aria-checked="${listed}"><b>Only the ones added to it</b><span>Starts with none. Each profile is added with a code and an approval.</span></button>
          <button type="button" role="radio" data-mode="all" aria-checked="${!listed}"><b>All of ${esc(whose)} profiles</b><span>Every profile on the account opens here.</span></button></div>
        ${own && myProfiles.length ? `<div class="ppl-devpick" data-pick${listed ? "" : " hidden"}>${myProfiles.map((x) => `<label class="${has.has(x.id) ? "on" : ""}"><input type="checkbox" name="profile" value="${esc(x.id)}"${has.has(x.id) ? " checked" : ""}>${esc(x.name)}${x.kids ? " <small>Kids</small>" : ""}</label>`).join("")}</div>`
          : `<p class="ppl-note" data-pick${listed ? "" : " hidden"}>${has.size ? `${has.size} profile${has.size === 1 ? " has" : "s have"} been added to it so far.` : "No profiles have been added to it yet."} More are added from the device itself: Account → “Add a profile to this device”.</p>`}` : ""}
      <h4>What it may do</h4>
      <label class="ppl-opt"><div><b>No downloads or changes</b><span>Can't send downloads to the server, add files, edit or delete from this device.</span></div><span class="acct-switch"><input type="checkbox" name="noUpdate"${lim.noUpdate ? " checked" : ""}><i></i></span></label>
      <label class="ppl-opt"><div><b>No settings</b><span>Server settings, people, profiles and parental controls can't be changed here.</span></div><span class="acct-switch"><input type="checkbox" name="noSettings"${lim.noSettings ? " checked" : ""}><i></i></span></label>
      <label class="ppl-opt"><div><b>Kids device</b><span>Only Kids profiles open here.</span></div><span class="acct-switch"><input type="checkbox" name="kidsDevice"${lim.kidsDevice ? " checked" : ""}><i></i></span></label>
      <p class="acct-err" hidden></p>
      <div class="ppl-foot"><button type="button" class="acct-ghost" data-a="cancel">Cancel</button><button type="submit" class="acct-primary">Save</button></div></form>`, true);
    const f = w.querySelector("form"), err = w.querySelector(".acct-err");
    let mode = d.mode || null;
    f.querySelectorAll("[data-mode]").forEach((b) => b.addEventListener("click", () => {
      mode = b.dataset.mode;
      f.querySelectorAll("[data-mode]").forEach((x) => x.setAttribute("aria-checked", String(x === b)));
      f.querySelectorAll("[data-pick]").forEach((x) => (x.hidden = mode !== "listed"));
    }));
    f.querySelectorAll(".ppl-devpick input").forEach((i) => i.addEventListener("change", () => i.parentElement.classList.toggle("on", i.checked)));
    w.querySelector('[data-a="cancel"]').onclick = w.close;
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      err.hidden = true;
      const body = { device: d.id, noUpdate: f.noUpdate.checked, noSettings: f.noSettings.checked, kidsDevice: f.kidsDevice.checked };
      const r = await api("POST", "/api/limits/device", body);
      if (!r.ok) { err.textContent = r.j.error || "Couldn't save the limits."; err.hidden = false; return; }
      d.limits = Object.assign({}, lim, { noUpdate: body.noUpdate, noSettings: body.noSettings, kidsDevice: body.kidsDevice });
      d.limited = !!(body.noUpdate || body.noSettings || body.kidsDevice || (d.limits.allowedProfiles || []).length);
      if (mode) {
        const picked = own && myProfiles.length ? [...f.querySelectorAll('[name="profile"]:checked')].map((i) => i.value) : d.profiles || [];
        const keep = mode === "listed" ? picked : d.extra || [];
        if (mode !== d.mode || (mode === "listed" && keep.join() !== (d.profiles || []).join())) {
          const h = await api("POST", "/api/handoff/devices/" + encodeURIComponent(d.id), { mode, profiles: keep });
          if (!h.ok) { err.textContent = h.j.error || "The limits were saved, but the profiles couldn't be changed."; err.hidden = false; onChange && onChange(d); return; }
          d.mode = mode; d.profiles = mode === "listed" ? keep : []; d.extra = mode === "all" ? keep : [];
        }
      }
      w.close(); say(d.limited || d.mode === "listed" ? `${d.name || "Device"} is limited` : `${d.name || "Device"} has no limits`); onChange && onChange(d);
    });
    return w;
  }

  function deviceRow(d, myProfiles, me, redraw) {
    const row = el(`<div class="acct-row ppl-dev" data-device-id="${esc(d.id)}"><span class="acct-row-ic">${ICON.dev(d.platform)}</span>
      <div><b>${esc(d.name || "Device")}</b><span></span></div><span class="ppl-tags"></span>
      <button type="button" class="acct-ghost sm" data-a="limits">Limits</button>
      ${d.current ? `<span class="acct-chip on">this device</span>` : `<button type="button" class="acct-ghost sm" data-a="remove">Remove</button>`}</div>`);
    const paint = () => {
      const words = limitWords(d), tight = d.limited || d.mode === "listed";
      row.querySelector(":scope > div > span").textContent = [d.current ? "In use now" : "Last used " + ago(d.lastSeen), words].filter(Boolean).join(" · ");
      row.querySelector(".ppl-tags").innerHTML = (tight ? `<span class="ppl-lock" title="${esc(words)}">${ICON.lock}Limited</span>` : "") + (d.trusted ? `<span class="acct-chip" title="Profiles open here without a PIN">personal</span>` : "");
    };
    paint();
    row.querySelector('[data-a="limits"]').addEventListener("click", () => limitsSheet(d, myProfiles, me, paint));
    row.querySelector('[data-a="remove"]')?.addEventListener("click", async () => {
      if (!(await P().sure(`Sign out ${d.name || "this device"}?`, "It stops working until someone signs it in again with a password or a pairing code.", "Sign it out"))) return;
      const r = await api("DELETE", "/api/devices/" + encodeURIComponent(d.id));
      if (r.ok) { row.remove(); say(`${d.name || "Device"} signed out`); redraw && redraw(); } else say(r.status === 404 ? "You can only remove devices of people ranked below you." : r.j.error || "Couldn't remove it.");
    });
    return row;
  }

  async function allDevices(me, users) {
    const w = P().dialog("All devices", `<p class="ppl-note">Every device signed in to this server. People only ever see their own.</p>
      <label class="ppl-opt ppl-newdev" hidden><div><b>New devices start with no profiles</b><span>Each profile is added with a code and an approval, so signing in never hands over all of someone's profiles.</span></div><span class="acct-switch"><input type="checkbox"><i></i></span></label>
      <div class="ppl-all"><p class="acct-empty">Loading…</p></div>`, true);
    const box = w.querySelector(".ppl-all"), nd = w.querySelector(".ppl-newdev");
    const [r, h, pr] = await Promise.all([api("GET", "/api/limits/devices"), api("GET", "/api/handoff/devices"), api("GET", "/api/handoff/me")]);
    if (!r.ok) { box.innerHTML = `<p class="acct-empty">${esc(r.status === 403 ? "Only the owner and admins can see every device." : r.status === 404 ? "This server is too old to show every device. Update it first." : r.j.error || "Couldn't load the devices. Try again.")}</p>`; return w; }
    const myProfiles = pr.ok ? (pr.j.profiles || []).filter((x) => !x.given) : [];
    const hand = new Map(h.ok ? (h.j.devices || []).map((x) => [x.id, x]) : []);
    const devs = (r.j.devices || []).map((d) => Object.assign(d, hand.has(d.id) ? { mode: hand.get(d.id).mode, profiles: hand.get(d.id).profiles || [], extra: hand.get(d.id).extra || [] } : {}));
    if (h.ok) {
      const sw = nd.querySelector("input"); nd.hidden = false; sw.checked = h.j.newDevices === "ask";
      sw.addEventListener("change", async () => {
        const x = await api("POST", "/api/handoff/settings", { newDevices: sw.checked ? "ask" : "all" });
        if (!x.ok) { sw.checked = !sw.checked; return say(x.j.error || "Couldn't change that."); }
        say(sw.checked ? "New devices will start with no profiles" : "New devices will get all of the person's profiles");
      });
    }
    if (!devs.length) { box.innerHTML = `<p class="acct-empty">No devices are signed in yet. Add one of yours with a pairing code, or invite someone.</p>`; return w; }
    const roleOf = (id) => ((users || []).find((u) => u.id === id) || (id === me.id ? me : {})).role;
    const groups = new Map();
    devs.forEach((d) => { const k = d.userId || me.id; if (!groups.has(k)) groups.set(k, { id: k, name: d.userName || (k === me.id ? me.name : "Someone"), role: roleOf(k), list: [] }); groups.get(k).list.push(d); });
    box.innerHTML = "";
    [...groups.values()].sort((a, b) => (b.id === me.id) - (a.id === me.id) || rankOf(b.role) - rankOf(a.role) || a.name.localeCompare(b.name)).forEach((g) => {
      const sec = el(`<section class="ppl-group"><h4>${esc(g.name)}${g.id === me.id ? " <em>(you)</em>" : ""}<span>${[ROLE[g.role], `${g.list.length} device${g.list.length === 1 ? "" : "s"}`].filter(Boolean).join(" · ")}</span></h4><div class="acct-list"></div></section>`);
      g.list.sort((a, b) => (b.current ? 1 : 0) - (a.current ? 1 : 0) || (b.lastSeen || 0) - (a.lastSeen || 0)).forEach((d) => sec.querySelector(".acct-list").append(deviceRow(d, myProfiles, me)));
      box.append(sec);
    });
    return w;
  }

  // ------------------------------------------------------------------ a profile onto another device
  /* On the device that wants the profile: show the code, wait for a yes. profile = {id, name} or null ("bring mine").
     POST /api/handoff/request -> {id, code, expires}; GET /api/handoff/request?id= -> {status, profile?}. */
  function askHere(profile, onDone) {
    const w = P().dialog(profile ? `Add ${profile.name} to this device` : "Add a profile to this device", `<div class="ppl-hand">
      <ol class="ppl-steps"><li>Open Nimbus on a device that already has ${profile ? `<b>${esc(profile.name)}</b>` : "the profile"}, or ask the server's owner or an admin.</li>
        <li>It asks whether to add the profile here. Check it shows this code:</li></ol>
      <div class="ppl-code" aria-live="polite"><span class="acct-spin lg"></span></div>
      <ol class="ppl-steps" start="3"><li>Choose <b>Approve</b> there. This screen finishes on its own.</li></ol>
      <p class="ppl-wait"><span class="acct-spin"></span>Waiting for approval…</p>
      <p class="acct-err" hidden></p>
      <div class="ppl-foot"><button type="button" class="acct-ghost" data-a="cancel">Cancel</button><button type="button" class="acct-primary" data-a="again" hidden>Get a new code</button></div></div>`);
    const code = w.querySelector(".ppl-code"), wait = w.querySelector(".ppl-wait"), err = w.querySelector(".acct-err"), again = w.querySelector('[data-a="again"]');
    let timer = null, live = true, rid = null;
    const stop = () => { live = false; clearTimeout(timer); };
    w._onclose = () => { if (live && rid) api("POST", "/api/handoff/deny", { id: rid }); stop(); };
    w.querySelector('[data-a="cancel"]').onclick = w.close;
    const ended = (msg) => { clearTimeout(timer); rid = null; wait.hidden = true; code.classList.add("off"); err.textContent = msg; err.hidden = false; again.hidden = false; };
    const poll = async () => {
      if (!live || !rid) return;
      const r = await api("GET", "/api/handoff/request?id=" + encodeURIComponent(rid));
      if (!live) return;
      const st = r.ok ? r.j.status : r.status === 404 ? "expired" : "pending";
      if (st === "approved") {
        stop();
        const got = r.j.profile || profile;
        w.querySelector(".ppl-hand").innerHTML = `<div class="ppl-done"><div class="ppl-tick">${ICON.check}</div><h4>${esc((got && got.name) || "The profile")} is on this device</h4><p class="ppl-note">Open it from “Who's watching?”. What you've watched elsewhere stays with that device's server.</p>
          <div class="ppl-foot"><button type="button" class="acct-primary" data-a="ok" autofocus>Done</button></div></div>`;
        w.querySelector('[data-a="ok"]').onclick = () => { w.close(); onDone && onDone(got); };
        return;
      }
      if (st === "denied") return ended("That was turned down on the other device. You can ask again.");
      if (st === "expired") return ended("The code ran out before anyone approved it. Get a new one and try again.");
      timer = setTimeout(poll, 2500);
    };
    const start = async () => {
      err.hidden = true; again.hidden = true; wait.hidden = false; code.classList.remove("off"); code.innerHTML = `<span class="acct-spin lg"></span>`; live = true;
      const r = await api("POST", "/api/handoff/request", profile ? { profile: profile.id } : {});
      if (!r.ok) { wait.hidden = true; code.innerHTML = ""; err.textContent = r.status === 404 ? "This server is too old to add profiles this way. Update it first." : r.j.error || "Couldn't start. Try again in a moment."; err.hidden = false; again.hidden = r.status !== 429 && r.status !== 0; return; }
      rid = r.j.id;
      code.innerHTML = String(r.j.code || "").replace(/\s+/g, "").split("").map((c, i) => `${i === 3 ? '<em aria-hidden="true"></em>' : ""}<i>${esc(c)}</i>`).join("");
      code.setAttribute("aria-label", "Code " + String(r.j.code || "").split("").join(" "));
      timer = setTimeout(poll, 2500);
    };
    again.onclick = start;
    start();
    return w;
  }

  /* On a device that may say yes: a small card in the corner (GET /api/handoff/pending), then which profile. */
  const asked = new Set();
  function approveCard(req, me) {
    if (asked.has(req.id) || document.querySelector(`.ppl-ask[data-id="${CSS.escape(req.id)}"]`)) return;
    asked.add(req.id);
    const dev = req.deviceName || "A new device", theirs = req.userName && req.userName !== me.name;
    const name = req.profile && req.profile.name;
    const card = el(`<div class="ppl-ask" data-id="${esc(req.id)}" role="alertdialog" aria-label="Add a profile to another device">
      <b>${name ? `Add ${esc(name)} to “${esc(dev)}”?` : `“${esc(dev)}” wants ${theirs ? "a" : "your"} profile`}</b>
      <span>${theirs ? `${esc(req.userName)} signed in on it. ` : ""}Only approve if the code on that device ends in <b class="ppl-hint">${esc(String(req.hint || "").replace("…", ""))}</b></span>
      <div><button type="button" class="acct-ghost sm" data-a="no">Not now</button><button type="button" class="acct-primary sm" data-a="yes">Approve</button></div></div>`);
    const gone = () => { card.classList.add("out"); setTimeout(() => card.remove(), 180); };
    card.querySelector('[data-a="no"]').onclick = async () => { await api("POST", "/api/handoff/deny", { id: req.id }); gone(); };
    card.querySelector('[data-a="yes"]').onclick = async () => {
      let profile = req.profile && req.profile.id;
      if (!profile) {
        const m = await api("GET", "/api/handoff/me");
        const list = (m.ok ? m.j.profiles || [] : []).filter((x) => x && x.id);
        if (!list.length) { say("There's no profile here to give. Make one first."); return; }
        profile = list.length === 1 ? list[0].id : await pickProfile(list, dev);
        if (!profile) return;
      }
      const r = await api("POST", "/api/handoff/approve", { id: req.id, profile });
      if (r.ok) { say(`${(r.j.profile && r.j.profile.name) || "Profile"} added to ${dev}`); return gone(); }
      say(r.j.error || "Couldn't approve that. Ask again on the other device.");
      if (r.status === 404) gone();
    };
    document.body.append(card);
  }
  function pickProfile(list, devName) {
    return new Promise((resolve) => {
      const w = P().dialog("Which profile?", `<p class="ppl-note">Choose the profile to put on “${esc(devName)}”.</p><div class="ppl-devpick single">${list.map((x) => `<button type="button" data-id="${esc(x.id)}">${esc(x.name)}${x.kids ? " <small>Kids</small>" : ""}</button>`).join("")}</div>`);
      let v = null;
      w._onclose = () => resolve(v);
      w.querySelectorAll("[data-id]").forEach((b) => (b.onclick = () => { v = b.dataset.id; w.close(); }));
    });
  }
  let watching = null;
  function watchApprovals() {
    clearInterval(watching);
    const tick = async () => {
      const st = auth();
      if (!st.user || document.hidden) return;
      const r = await api("GET", "/api/handoff/pending");
      if (!r.ok) { if (r.status === 404) clearInterval(watching); return; }       // a server without hand-off
      const live = new Set((r.j.requests || []).map((q) => q.id));
      document.querySelectorAll(".ppl-ask").forEach((c) => { if (!live.has(c.dataset.id)) c.remove(); });
      (r.j.requests || []).forEach((q) => approveCard(q, st.user));
    };
    watching = setInterval(tick, 6000);
    setTimeout(tick, 1500);
  }

  // ------------------------------------------------------------------ new here: is your profile already somewhere?
  function bringFromFile(onDone) {
    const w = P().dialog("Bring a profile from another server", `<div class="ppl-hand">
      <ol class="ppl-steps"><li>On the other server, open the profile → <b>Edit</b> → <b>Take this profile with me</b>. It saves a small file.</li>
        <li>Choose that file here.</li><li>Your name, picture, look, ratings and lists come across. What you've watched stays with each server.</li></ol>
      <label class="ppl-file"><input type="file" accept=".nimbusprofile,application/json,.json"><span>Choose the profile file…</span></label>
      <p class="acct-err" hidden></p><div class="ppl-foot"><button type="button" class="acct-ghost" data-a="cancel">Cancel</button></div></div>`);
    const err = w.querySelector(".acct-err"), inp = w.querySelector("input");
    w.querySelector('[data-a="cancel"]').onclick = w.close;
    inp.addEventListener("change", async () => {
      const f = inp.files && inp.files[0];
      if (!f) return;
      err.hidden = true;
      if (f.size > 4 * 1024 * 1024) { err.textContent = "That file is too big to be a Nimbus profile."; err.hidden = false; return; }
      let bundle; try { bundle = JSON.parse(await f.text()); } catch { bundle = null; }
      if (bundle && typeof bundle === "object" && bundle.bundle && typeof bundle.bundle === "object") bundle = bundle.bundle;
      if (!bundle || typeof bundle !== "object") { err.textContent = "That isn't a Nimbus profile file. Export it again from the other server."; err.hidden = false; return; }
      w.querySelector(".ppl-file span").textContent = "Bringing your profile…";
      const r = await api("POST", "/api/profiles/import", { bundle });
      if (!r.ok) { w.querySelector(".ppl-file span").textContent = "Choose the profile file…"; inp.value = ""; err.textContent = r.j.error || "Couldn't bring that profile. Try exporting it again."; err.hidden = false; return; }
      w.close(); say("Your profile is here"); onDone && onDone(r.j);
    });
  }
  function onboard(gate) {
    const st = auth();
    if (!st.user || st.local || gate.querySelector(".ppl-start")) return;
    const h1 = gate.querySelector("h1"), grid = gate.querySelector(".profiles");
    if (!h1 || !grid || grid.querySelector(".profile:not(.add)")) return;     // there are profiles already
    const box = el(`<div class="ppl-start"><p>Is your profile already somewhere?</p><div class="ppl-start-opts">
      <button type="button" data-a="device"><b>On another of my devices</b><span>Approve it there. Three steps, one code.</span></button>
      <button type="button" data-a="file"><b>On another Nimbus server</b><span>Bring your name, picture, ratings and lists.</span></button>
      <button type="button" data-a="fresh"><b>Start fresh</b><span>Make a new profile here.</span></button></div></div>`);
    const reload = () => { if (typeof window.loadProfiles === "function" && typeof window.showProfileGate === "function") window.loadProfiles().then(() => window.showProfileGate()); else location.reload(); };
    box.querySelector('[data-a="device"]').onclick = () => askHere(null, reload);
    box.querySelector('[data-a="file"]').onclick = () => bringFromFile(reload);
    box.querySelector('[data-a="fresh"]').onclick = () => { box.classList.add("out"); setTimeout(() => box.remove(), 180); grid.querySelector(".profile.add")?.click(); };
    h1.textContent = "Welcome";
    h1.after(box);
    // Someone signing in for the first time has no other device to approve from: lead with "Start fresh" and drop that option.
    api("GET", "/api/devices").then((r) => {
      const list = r.ok ? (Array.isArray(r.j) ? r.j : (r.j && r.j.devices) || []) : null;
      if (!list || list.length > 1 || !box.isConnected) return;
      const opts = box.querySelector(".ppl-start-opts"), fresh = box.querySelector('[data-a="fresh"]');
      box.querySelector("p").textContent = "Make your profile to start watching.";
      box.querySelector('[data-a="device"]').remove();
      fresh.querySelector("span").textContent = "Pick a name and a picture. It takes a few seconds.";
      opts.prepend(fresh);
      box.querySelector('[data-a="file"] b').textContent = "I have a profile on another Nimbus server";
    }).catch(() => {});
  }
  new MutationObserver((muts) => {
    for (const m of muts) for (const n of m.addedNodes) if (n.nodeType === 1 && n.id === "gate") setTimeout(() => onboard(n), 0);
  }).observe(document.documentElement, { childList: true, subtree: true });

  // "Take this profile with me" in the profile editor.
  document.addEventListener("nimbus:profile-editor", (e) => {
    const { root, profile: p } = e.detail || {};
    if (!root || !p || !auth().user || root.querySelector(".ppl-export")) return;
    const host = root.querySelector(".ed-btns");
    if (!host) return;
    const b = el(`<button type="button" class="ppl-export">Take this profile with me<span>Save it as a file to bring to another Nimbus server</span></button>`);
    b.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      const r = await api("GET", "/api/profiles/export?p=" + encodeURIComponent(p.id));
      if (!r.ok) return say(r.j.error || "Couldn't save the profile. Try again.");
      const url = URL.createObjectURL(new Blob([JSON.stringify({ bundle: r.j.bundle || r.j })], { type: "application/json" }));
      const a = Object.assign(document.createElement("a"), { href: url, download: `${(p.name || "profile").replace(/[^\w -]+/g, "").trim() || "profile"}.nimbusprofile` });
      document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 2000);
      say("Profile saved to your downloads");
    });
    host.after(b);
  });

  // ------------------------------------------------------------------ mount into the Account page
  document.addEventListener("nimbus:account-rendered", async (e) => {
    const { root, me, users } = e.detail || {};
    if (!root || !me) return;
    const boss = rankOf(me.role) >= 2, st = auth();
    root.classList.add("ppl-on");
    // People: role + permissions button per person; role names in the three-role wording
    (users || []).forEach((p) => {
      const row = root.querySelector(`.acct-person[data-user-id="${CSS.escape(p.id)}"]`);
      if (!row) return;
      const chip = row.querySelector(".acct-row > .acct-chip"); if (chip && ROLE[p.role]) chip.textContent = ROLE[p.role];
      const sub = row.querySelector(".acct-row > div > span");
      const words = () => {
        if (chip && ROLE[p.role]) chip.textContent = ROLE[p.role];
        if (!sub || p.pending || p.invited) return;
        const n = granular(p) ? PERMS.filter(([k]) => has(p, k)).length : grant(p) ? PERMS.length : 0;
        sub.textContent = ROLE[p.role] + (rankOf(p.role) < 2 && n ? ` · ${n === PERMS.length ? "all" : n} extra permission${n === 1 ? "" : "s"}${onlyDevices(p) ? " on chosen devices" : ""}` : "");
      };
      words();
      const slot = row.querySelector('[data-acct-mount="user"]');
      if (!slot || row.querySelector(".ppl-btn") || !boss || p.id === me.id || p.role === "owner" || (me.role !== "owner" && rankOf(p.role) >= rankOf(me.role))) return;
      row.classList.add("ppl-managed");
      const b = el(`<button type="button" class="acct-ghost sm ppl-btn">Role and permissions</button>`);
      b.addEventListener("click", () => personSheet(p, me, words, users));
      // own holder beside the parental slot (that module rewrites the slot's contents)
      const holder = el(`<div class="acct-row-extra ppl-holder"></div>`); holder.append(b); slot.before(holder);
    });
    // PIN requirement for the owner and admins
    const mine = root.querySelector('[data-acct-mount="my-parental"]');
    if (boss && mine && !mine.querySelector(".pin-req")) mine.append(P().requirementRow(me));
    // Devices card: "All devices" for the owner and admins; on a signed-in device, "Add a profile to this device"
    // and "This is my personal device"
    const devCard = root.querySelector(".acct-devs")?.closest("section");
    if (devCard && !devCard.querySelector(".ppl-devbar")) {
      const bar = el(`<div class="ppl-devbar"></div>`);
      devCard.append(bar);
      if (boss) { const b = el(`<button type="button" class="acct-ghost sm">All devices</button>`); b.onclick = () => allDevices(me, users); bar.append(b); }
      const [hm, ls] = st.local ? [null, null] : await Promise.all([api("GET", "/api/handoff/me"), P().state(true)]);
      if (hm && hm.ok && hm.j.device) { const b = el(`<button type="button" class="acct-ghost sm">Add a profile to this device</button>`); b.onclick = () => askHere(null, () => location.reload()); bar.append(b); }
      if (ls && ls.pins !== false && ls.device && ls.device.id && !devCard.querySelector(".ppl-trust")) {   // pointless while PINs are off
        const t = el(`<label class="ppl-opt ppl-trust"><div><b>This is my personal device</b><span>Don't ask for profile PINs here. Leave off on anything other people use.</span></div><span class="acct-switch"><input type="checkbox"${ls.device.trusted ? " checked" : ""}><i></i></span></label>`);
        const sw = t.querySelector("input");
        sw.addEventListener("change", async () => { if (!(await P().trust(ls.device.id, sw.checked))) sw.checked = !sw.checked; else say(sw.checked ? "Profiles open here without a PIN" : "This device asks for profile PINs again"); });
        bar.before(t);
      }
      if (!bar.children.length) bar.remove();
    }
    watchApprovals();
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && watching) watchApprovals(); });
  window.addEventListener("load", () => setTimeout(() => { if (auth().user) watchApprovals(); }, 2500));

  return { personSheet, allDevices, askHere, bringFromFile, limitsSheet, _approveCard: approveCard, _onboard: onboard };
})();
