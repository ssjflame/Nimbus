/* Storage: copy or move titles to cloud storage, drives and other folders (Rust core: /api/storage*).
   Settings → Library → Storage lists the places, connects cloud storage and shows the copy queue.
   A title's ⋯ menu and the Library page's selection bar open "Copy or move to…".
   On the Python fallback the endpoints don't exist: the card says it needs the Rust core. */
window.NimbusStorage = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  const size = (b) => (b == null ? "" : b >= 1e12 ? (b / 1e12).toFixed(1) + " TB" : b >= 1e9 ? (b / 1e9).toFixed(b >= 1e10 ? 0 : 1) + " GB" : b >= 1e6 ? Math.round(b / 1e6) + " MB" : Math.max(1, Math.round(b / 1e3)) + " KB");
  const speed = (b) => (b ? size(b) + "/s" : "");
  const eta = (s) => (s == null ? "" : s < 60 ? "under a minute left" : s < 3600 ? Math.round(s / 60) + " min left" : (s / 3600).toFixed(1) + " h left");
  const NEEDS_RUST = "Copying to other places needs the Rust core. Turn it on in Settings → This server → Server core.";
  const ICON = {
    drive: "☁️", onedrive: "☁️", dropbox: "☁️", box: "☁️", pcloud: "☁️", mega: "☁️", s3: "🪣", webdav: "🌐", sftp: "🖧", smb: "🖧",
    external: "💽", local: "📁", network: "🖧", other: "☁️",
  };
  const icon = (d) => (d.kind === "library" ? "🎞️" : ICON[d.provider] || "📁");
  const KIND_NOTE = { library: "Library folder", cloud: "Cloud storage", folder: "Drive or folder" };

  async function api(method, path, body) {
    const r = await fetch(path, { method, cache: "no-store", headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined });
    let j = null; try { j = await r.json(); } catch { /* empty */ }
    if (r.status === 404) { const e = new Error(NEEDS_RUST); e.rust = true; throw e; }
    if (!r.ok) throw new Error((j && (j.error || j.message)) || "Something went wrong (" + r.status + ")");
    return j;
  }
  const toast = (m) => (window.toast ? window.toast(m) : console.log(m));

  /* ------------------------------------------------------------ settings card */
  let card = null, pollT = null, last = null;
  async function mountSettings(body) {
    if (!body || body.querySelector(".st-settings")) return;
    card = el(`<section class="set-card st-settings"><h3>Storage · copy &amp; move</h3>
      <p class="set-sub">Copy or move films and shows to Google Drive and other cloud storage, an external drive or another folder — for example to free up space. Your server does the work, so you can close the app.</p>
      <div class="st-body"><p class="st-muted">Loading…</p></div></section>`);
    body.appendChild(card);
    await refresh();
  }
  async function refresh() {
    if (!card || !card.isConnected) { clearTimeout(pollT); return; }
    try { last = await api("GET", "/api/storage"); }
    catch (e) { card.querySelector(".st-body").innerHTML = `<p class="st-muted">${esc(e.message)}</p>`; return; }
    paint();
    clearTimeout(pollT);
    const busy = last.jobs.running || last.jobs.queue.some((j) => j.state === "queued");
    pollT = setTimeout(refresh, busy ? 1500 : 15000);
  }
  function jobRow(j) {
    const pct = j.bytes ? Math.round((j.bytesDone || 0) * 100 / j.bytes) : 0;
    const verb = j.op === "move" ? "Moving" : "Copying";
    const stateText = {
      running: `${verb} · ${pct}%${j.speed ? " · " + speed(j.speed) : ""}${j.eta != null ? " · " + eta(j.eta) : ""}`,
      verifying: "Checking the copy…", waiting: "Waiting for it to show up in your library…", queued: "Waiting its turn",
      paused: "Paused", done: (j.op === "move" ? "Moved" : "Copied") + " · " + size(j.bytes), failed: "Didn't finish", cancelled: "Stopped",
    }[j.state] || j.state;
    const btns = [];
    if (["running", "verifying", "queued"].includes(j.state)) btns.push(`<button type="button" class="small-btn ghost" data-j="pause">Pause</button>`);
    if (j.state === "paused") btns.push(`<button type="button" class="small-btn" data-j="resume">Resume</button>`);
    if (["running", "verifying", "waiting", "queued", "paused"].includes(j.state)) btns.push(`<button type="button" class="small-btn ghost" data-j="cancel">Stop</button>`);
    if (["failed", "cancelled"].includes(j.state)) btns.push(`<button type="button" class="small-btn" data-j="retry">Try again</button>`);
    if (["done", "failed", "cancelled"].includes(j.state)) btns.push(`<button type="button" class="small-btn ghost" data-j="remove" aria-label="Remove from the list">✕</button>`);
    return `<div class="st-job st-${esc(j.state)}" data-id="${esc(j.id)}">
      <div class="st-job-top"><b class="st-job-t">${esc(j.title)}</b><span class="st-job-where">→ ${esc(j.where || j.dest.name)}</span></div>
      ${["running", "verifying", "waiting"].includes(j.state) ? `<div class="st-bar"><i style="width:${pct}%"></i></div>` : ""}
      <div class="st-job-foot"><span class="st-job-s">${esc(stateText)}</span>${btns.join("")}</div>
      ${j.error ? `<p class="st-err">${esc(j.error)}</p>` : ""}${j.note ? `<p class="st-muted st-note">${esc(j.note)}</p>` : ""}</div>`;
  }
  function paint() {
    const b = card.querySelector(".st-body");
    const d = last;
    const places = d.destinations.filter((x) => x.kind !== "library");
    const jobs = [...(d.jobs.running ? [d.jobs.running] : []), ...d.jobs.queue];
    const engine = d.engine && d.engine.rclone ? "" : `<p class="st-muted">Cloud storage needs rclone, which isn't on this computer. Drives and folders still work.</p>`;
    b.innerHTML = `
      ${jobs.length ? `<h4 class="st-h">Now</h4><div class="st-jobs">${jobs.map(jobRow).join("")}</div>
        <div class="st-row"><button type="button" class="small-btn ghost" data-a="${d.jobs.paused ? "resumeAll" : "pauseAll"}">${d.jobs.paused ? "Resume all" : "Pause all"}</button></div>` : ""}
      <h4 class="st-h">Places</h4>
      ${places.length ? `<div class="st-places">${places.map((p) => `<div class="st-place" data-id="${esc(p.id)}">
          <span class="st-ico" aria-hidden="true">${icon(p)}</span>
          <span class="st-pl-t"><b>${esc(p.name)}</b><small>${esc(KIND_NOTE[p.kind] || "")} · ${esc(p.target)}${p.canKeepInLibrary ? " · shows up in your library" : ""}</small></span>
          <span class="st-free" data-free="${esc(p.id)}"></span>
          ${p.saved ? `<button type="button" class="small-btn ghost" data-p="remove" title="Forget this place (files there stay)">Forget</button>` : `<span class="st-tag">Found</span>`}</div>`).join("")}</div>`
        : `<p class="st-muted">No places yet. Connect cloud storage or add a drive or folder below.</p>`}
      ${engine}
      <div class="st-row">
        <button type="button" class="btn btn-white" data-a="connect">Connect cloud storage…</button>
        <button type="button" class="btn" data-a="addfolder">Add a drive or folder…</button></div>
      ${d.jobs.history.length ? `<details class="st-hist"><summary>Recent (${d.jobs.history.length})</summary><div class="st-jobs">${d.jobs.history.map(jobRow).join("")}</div>
        <button type="button" class="small-btn ghost" data-a="clearHistory">Clear the list</button></details>` : ""}
      <label class="st-speed">Upload speed limit
        <select data-a="bw">${["0", "1M", "5M", "10M", "25M", "50M"].map((v) => `<option value="${v}" ${d.settings.bwlimit === v ? "selected" : ""}>${v === "0" ? "No limit" : v.replace("M", " MB/s")}</option>`).join("")}${["0", "1M", "5M", "10M", "25M", "50M"].includes(d.settings.bwlimit) ? "" : `<option selected value="${esc(d.settings.bwlimit)}">${esc(d.settings.bwlimit)}</option>`}</select></label>`;
    places.forEach(async (p) => {
      try { const s = await api("GET", "/api/storage/space?id=" + encodeURIComponent(p.id)); const x = b.querySelector(`[data-free="${CSS.escape(p.id)}"]`); if (x && s.free != null) x.textContent = size(s.free) + " free"; } catch { /* no number */ }
    });
    b.onclick = async (e) => {
      const jb = e.target.closest("[data-j]"); const pb = e.target.closest("[data-p]"); const ab = e.target.closest("[data-a]");
      try {
        if (jb) {
          const id = jb.closest(".st-job").dataset.id;
          if (jb.dataset.j === "cancel" && !confirm("Stop this? Anything already copied stays there; the originals are untouched.")) return;
          await api("POST", "/api/storage/jobs", { action: jb.dataset.j, id });
        } else if (pb) {
          const id = pb.closest(".st-place").dataset.id;
          if (!confirm("Forget this place? Files already there stay where they are.")) return;
          await api("POST", "/api/storage/destination", { action: "remove", id });
        } else if (ab && ab.tagName === "BUTTON") {
          const a = ab.dataset.a;
          if (a === "connect") return openConnect(refresh);
          if (a === "addfolder") return openAddFolder(refresh);
          await api("POST", "/api/storage/jobs", { action: a });
        } else return;
        refresh();
      } catch (err) { toast(err.message); }
    };
    b.querySelector('select[data-a="bw"]').onchange = async (e) => {
      try { await api("POST", "/api/storage/settings", { bwlimit: e.target.value }); toast("Speed limit saved"); } catch (err) { toast(err.message); }
    };
  }

  /* ------------------------------------------------------------ sheets */
  function sheet(html) {
    const ov = el(`<div class="st-ov" role="dialog" aria-modal="true"><div class="st-sheet">${html}</div></div>`);
    const close = () => { ov.classList.remove("show"); setTimeout(() => ov.remove(), 180); document.removeEventListener("keydown", onKey); };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    ov.addEventListener("click", (e) => { if (e.target === ov || e.target.closest("[data-close]")) close(); });
    document.addEventListener("keydown", onKey);
    document.body.append(ov);
    requestAnimationFrame(() => ov.classList.add("show"));
    return { ov, box: ov.firstElementChild, close };
  }

  function openAddFolder(after) {
    const s = sheet(`<h3>Add a drive or folder</h3>
      <p class="st-muted">Plug in the drive first. Type the folder's full path, for example <code>/Volumes/Films</code> on a Mac or <code>E:\\Films</code> on Windows. Drives Nimbus can see are already listed as “Found”.</p>
      <label class="st-field"><span>Folder</span><input type="text" class="st-path" placeholder="/Volumes/Films" autocomplete="off" spellcheck="false"></label>
      <label class="st-field"><span>Name (optional)</span><input type="text" class="st-name" placeholder="Films drive" maxlength="40"></label>
      <label class="st-check"><input type="checkbox" class="st-sub" checked><span>Put films in a <b>movies</b> folder and shows in a <b>shows</b> folder</span></label>
      <p class="st-err" hidden></p>
      <div class="st-actions"><button type="button" class="btn" data-close>Cancel</button><button type="button" class="btn btn-white st-go">Add</button></div>`);
    const err = s.box.querySelector(".st-err");
    s.box.querySelector(".st-go").onclick = async () => {
      try {
        await api("POST", "/api/storage/destination", { action: "add", target: s.box.querySelector(".st-path").value, name: s.box.querySelector(".st-name").value, subfolders: s.box.querySelector(".st-sub").checked });
        s.close(); toast("Added"); after && after();
      } catch (e) { err.hidden = false; err.textContent = e.message; }
    };
    s.box.querySelector(".st-path").focus();
  }

  async function openConnect(after) {
    let pv;
    try { pv = await api("GET", "/api/storage/providers"); } catch (e) { return toast(e.message); }
    if (!pv.rclone) return toast("Cloud storage needs rclone, which isn't on this computer.");
    const s = sheet(`<h3>Connect cloud storage</h3><p class="st-muted">Pick where your account is. You'll sign in once; Nimbus never sees your password for sign-in services.</p>
      <div class="st-provs">${pv.providers.map((p) => `<button type="button" class="st-prov" data-p="${esc(p.id)}"><span class="st-ico">${ICON[p.id] || "☁️"}</span><span>${esc(p.name)}</span></button>`).join("")}</div>
      <div class="st-step" hidden></div>
      <div class="st-actions"><button type="button" class="btn" data-close>Close</button></div>`);
    const step = s.box.querySelector(".st-step");
    s.box.querySelector(".st-provs").onclick = (e) => {
      const b = e.target.closest("[data-p]"); if (!b) return;
      const p = pv.providers.find((x) => x.id === b.dataset.p);
      s.box.querySelector(".st-provs").hidden = true; step.hidden = false;
      if (p.oauth) return stepOauth(p);
      step.innerHTML = `<h4>${esc(p.name)}</h4>
        ${(p.fields || []).map((f) => f.choices ? `<label class="st-field"><span>${esc(f.label)}</span><select data-k="${esc(f.key)}">${f.choices.map((c) => `<option>${esc(c)}</option>`).join("")}</select></label>`
          : `<label class="st-field"><span>${esc(f.label)}</span><input data-k="${esc(f.key)}" type="${f.secret ? "password" : "text"}" autocomplete="off" spellcheck="false"></label>`).join("")}
        <label class="st-field"><span>Name in Nimbus (optional)</span><input class="st-name" maxlength="40" placeholder="${esc(p.id)}"></label>
        <p class="st-err" hidden></p><button type="button" class="btn btn-white st-go">Connect</button>`;
      step.querySelector(".st-go").onclick = async () => {
        const fields = {}; step.querySelectorAll("[data-k]").forEach((x) => { if (x.value) fields[x.dataset.k] = x.value; });
        try {
          await api("POST", "/api/storage/connect", { action: "start", provider: p.id, name: step.querySelector(".st-name").value, fields });
          s.close(); toast(p.name + " connected"); after && after();
        } catch (e) { const er = step.querySelector(".st-err"); er.hidden = false; er.textContent = e.message; }
      };
    };
    async function stepOauth(p) {
      step.innerHTML = `<h4>${esc(p.name)}</h4><p class="st-muted">Starting the sign-in…</p>`;
      let r;
      try { r = await api("POST", "/api/storage/connect", { action: "start", provider: p.id }); }
      catch (e) { step.innerHTML = `<p class="st-err">${esc(e.message)}</p>`; return; }
      step.innerHTML = `<h4>${esc(p.name)}</h4>
        <ol class="st-steps"><li><a class="btn btn-white" href="${esc(r.url)}" target="_blank" rel="noopener">Sign in to ${esc(p.name)}</a></li>
        ${r.here ? `<li>Allow access. This page notices when you're done.</li>`
          : `<li>Allow access. Your browser then shows a page that <b>can't load</b> — that's expected.</li>
             <li>Copy that page's address (it starts with <code>http://127.0.0.1</code>) and paste it here:
               <input type="text" class="st-addr" placeholder="http://127.0.0.1:53682/?state=…&amp;code=…" autocomplete="off" spellcheck="false">
               <button type="button" class="btn btn-white st-fin">Finish</button></li>`}</ol>
        <p class="st-wait st-muted">Waiting for you to sign in…</p><p class="st-err" hidden></p>`;
      const err = step.querySelector(".st-err");
      let done = false;
      const finish = (remote) => { if (done) return; done = true; s.close(); toast(p.name + " connected"); after && after(); };
      const fin = step.querySelector(".st-fin");
      if (fin) fin.onclick = async () => {
        try { const x = await api("POST", "/api/storage/connect", { action: "finish", session: r.session, address: step.querySelector(".st-addr").value }); finish(x.remote); }
        catch (e) { err.hidden = false; err.textContent = e.message; }
      };
      const poll = async () => {
        if (done || !s.ov.isConnected) { if (!done && r.session) api("POST", "/api/storage/connect", { action: "cancel", session: r.session }).catch(() => {}); return; }
        try {
          const st = await api("GET", "/api/storage/connect?session=" + encodeURIComponent(r.session));
          if (st.state === "done") return finish(st.remote);
          if (st.state === "failed") { err.hidden = false; err.textContent = st.error || "The sign-in didn't finish"; step.querySelector(".st-wait").hidden = true; return; }
        } catch { /* keep waiting */ }
        setTimeout(poll, 1500);
      };
      setTimeout(poll, 1500);
    }
  }

  /* ------------------------------------------------------------ copy or move */
  async function openCopy(opts) {
    const items = opts.items || (opts.title ? [{ id: opts.title.id }] : []);
    if (!items.length) return;
    let d;
    try { d = await api("GET", "/api/storage"); } catch (e) { return toast(e.message); }
    const dests = d.destinations;
    const label = opts.title ? esc(opts.title.title) : `${items.length} selected`;
    const s = sheet(`<h3>Copy or move</h3><p class="st-muted st-what">${label}</p>
      <div class="st-seg" role="radiogroup"><button type="button" class="on" data-op="copy">Copy</button><button type="button" data-op="move">Move</button></div>
      <p class="st-muted st-opnote">Copy keeps it here too.</p>
      <h4 class="st-h">Where to</h4>
      <div class="st-dests">${dests.map((x, i) => `<label class="st-dest"><input type="radio" name="stdest" value="${esc(x.id)}" ${i === dests.findIndex((y) => y.kind !== "library") || (dests.every((y) => y.kind === "library") && i === 0) ? "checked" : ""}>
          <span class="st-ico">${icon(x)}</span><span class="st-pl-t"><b>${esc(x.name)}</b><small>${esc(KIND_NOTE[x.kind] || "")}${x.detected ? " · found on this computer" : ""}</small></span></label>`).join("")}</div>
      <button type="button" class="small-btn ghost st-more">Connect cloud storage or add a drive…</button>
      <label class="st-check st-keep" hidden><input type="checkbox" checked><span>Keep it in my library from there</span></label>
      <div class="st-plan st-muted">Working out the size…</div><p class="st-err" hidden></p>
      <div class="st-actions"><button type="button" class="btn" data-close>Cancel</button><button type="button" class="btn btn-white st-go" disabled>Copy</button></div>`);
    const box = s.box; let op = "copy"; let plan = null; let seq = 0;
    const err = box.querySelector(".st-err"), go = box.querySelector(".st-go"), keep = box.querySelector(".st-keep");
    const destId = () => box.querySelector('input[name="stdest"]:checked')?.value;
    const destOf = () => dests.find((x) => x.id === destId());
    const update = async () => {
      const dd = destOf(); if (!dd) return;
      const n = ++seq; err.hidden = true; go.disabled = true;
      keep.hidden = !dd.canKeepInLibrary;
      box.querySelector(".st-opnote").textContent = op === "move"
        ? "Move copies everything, checks each copy, and only then removes it from here. It frees up space." : "Copy keeps it here too.";
      go.textContent = (op === "move" ? "Move to " : "Copy to ") + dd.name;
      box.querySelector(".st-plan").textContent = "Working out the size…";
      try {
        plan = await api("POST", "/api/storage/plan", { items, dest: dd.id, op });
        if (n !== seq) return;
        const fit = plan.fits === false ? ` · <b class="st-warn">Not enough space there (${size(plan.free)} free)</b>` : plan.free != null ? ` · ${size(plan.free)} free there` : "";
        box.querySelector(".st-plan").innerHTML = `${plan.files} file${plan.files === 1 ? "" : "s"} · ${size(plan.bytes)}${fit}<br><span class="st-where">→ ${esc(plan.where)}</span>`;
        go.disabled = plan.fits === false;
      } catch (e) { if (n !== seq) return; box.querySelector(".st-plan").textContent = ""; err.hidden = false; err.textContent = e.message; }
    };
    box.querySelector(".st-seg").onclick = (e) => {
      const b = e.target.closest("[data-op]"); if (!b) return;
      op = b.dataset.op; box.querySelectorAll(".st-seg button").forEach((x) => x.classList.toggle("on", x === b)); update();
    };
    box.querySelector(".st-dests").onchange = update;
    box.querySelector(".st-more").onclick = () => { s.close(); location.hash = "#/settings/library/storage"; };
    go.onclick = async () => {
      go.disabled = true;
      try {
        await api("POST", "/api/storage/jobs", { action: "add", items, dest: destId(), op, keepInLibrary: !keep.hidden && keep.querySelector("input").checked });
        s.close();
        toast((op === "move" ? "Moving" : "Copying") + " — you can follow it in Settings → Library → Storage");
        opts.onDone && opts.onDone();
      } catch (e) { err.hidden = false; err.textContent = e.message; go.disabled = false; }
    };
    update();
  }

  const menuItem = (t) => (t && t.available && !t.linked && !String(t.id || "").startsWith("linked:")
    ? `<button type="button" data-a="storage"><span aria-hidden="true">⇪</span><span>Copy or move to…</span></button>` : "");

  return { mountSettings, openCopy, menuItem, refresh };
})();
