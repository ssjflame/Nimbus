/* Nimbus avatars: the built-in library (see /avatars/gen.py), custom photos, and the picker.
   NimbusAvatars.html(profile)            -> markup for a profile's avatar ("" = draw the classic tile)
   NimbusAvatars.pick(profile)            -> Promise<{avatar}|{color,face,avatar:""}|{upload:dataURL}|null>
   NimbusAvatars.upload(profileId, data)  -> Promise<{profiles}>   (data = data: URL of a square JPEG/PNG/WebP)
   NimbusAvatars.remove(profileId)        -> Promise<{profiles}> */
(function () {
  "use strict";
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let MANIFEST = null;
  const load = () => MANIFEST ? Promise.resolve(MANIFEST)
    : fetch("/api/avatars").then((r) => r.json()).then((m) => (MANIFEST = m)).catch(() => ({ categories: [], avatars: [] }));

  function src(p) {
    if (!p) return "";
    if (p._upload) return p._upload;
    const a = String(p.avatar || "");
    if (/^lib:[a-z0-9-]+$/.test(a)) return "/avatars/" + a.slice(4) + ".svg";
    if (/^up:[0-9a-f]{32}\.(png|jpg|webp)$/.test(a)) return "/api/avatars/u/" + a.slice(3);
    return "";
  }
  function html(p) {
    const s = src(p);
    return s ? `<img class="av-svg av-img" src="${esc(s)}" alt="" draggable="false">` : "";
  }

  async function post(url, body, method) {
    const r = await fetch(url, { method: method || "POST", headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Couldn't save the picture");
    return j;
  }
  const upload = (id, dataUrl) => post(`/api/profiles/${encodeURIComponent(id)}/avatar`, { data: dataUrl });
  const remove = (id) => post(`/api/profiles/${encodeURIComponent(id)}/avatar`, null, "DELETE");

  /* ---------- square crop: drag to move, slider / wheel / pinch to zoom; exports 512px ---------- */
  function cropper(file) {
    return new Promise((resolve) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onerror = () => { URL.revokeObjectURL(url); resolve({ error: "That file isn't a picture Nimbus can read" }); };
      img.onload = () => {
        const V = 320;
        const el = document.createElement("div");
        el.className = "avp-crop";
        el.innerHTML = `<div class="avp-crop-stage"><canvas width="${V * 2}" height="${V * 2}"></canvas><div class="avp-crop-ring"></div></div>
          <label class="avp-zoom"><span>Zoom</span><input type="range" min="1" max="4" step="0.01" value="1"></label>
          <p class="avp-hint">Drag to move it around.</p>
          <div class="avp-crop-btns"><button type="button" class="pill-btn solid" data-c="ok">Use this photo</button><button type="button" class="pill-btn" data-c="back">Back</button></div>`;
        const cv = el.querySelector("canvas"), cx = cv.getContext("2d"), zoom = el.querySelector("input");
        const base = V * 2 / Math.min(img.width, img.height);
        let z = 1, ox = 0, oy = 0;
        const clamp = () => {
          const w = img.width * base * z, h = img.height * base * z, m = V * 2;
          ox = Math.min(0, Math.max(m - w, ox)); oy = Math.min(0, Math.max(m - h, oy));
        };
        const draw = () => { clamp(); cx.fillStyle = "#000"; cx.fillRect(0, 0, V * 2, V * 2); cx.imageSmoothingQuality = "high"; cx.drawImage(img, ox, oy, img.width * base * z, img.height * base * z); };
        ox = (V * 2 - img.width * base) / 2; oy = (V * 2 - img.height * base) / 2; draw();
        const setZoom = (nz) => {
          nz = Math.min(4, Math.max(1, nz));
          const c = V; ox = c - (c - ox) * (nz / z); oy = c - (c - oy) * (nz / z); z = nz; zoom.value = z; draw();
        };
        zoom.oninput = () => setZoom(+zoom.value);
        cv.addEventListener("wheel", (e) => { e.preventDefault(); setZoom(z * (e.deltaY < 0 ? 1.08 : 0.93)); }, { passive: false });
        const pts = new Map(); let pinch = 0;
        cv.onpointerdown = (e) => { cv.setPointerCapture(e.pointerId); pts.set(e.pointerId, [e.clientX, e.clientY]); };
        cv.onpointermove = (e) => {
          if (!pts.has(e.pointerId)) return;
          const [px, py] = pts.get(e.pointerId); pts.set(e.pointerId, [e.clientX, e.clientY]);
          const k = V * 2 / cv.getBoundingClientRect().width;
          if (pts.size === 1) { ox += (e.clientX - px) * k; oy += (e.clientY - py) * k; draw(); }
          else if (pts.size === 2) {
            const [a, b] = [...pts.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
            if (pinch) setZoom(z * d / pinch); pinch = d;
          }
        };
        cv.onpointerup = cv.onpointercancel = (e) => { pts.delete(e.pointerId); pinch = 0; };
        el.onclick = (e) => {
          const c = e.target.closest("[data-c]")?.dataset.c;
          if (!c) return;
          URL.revokeObjectURL(url);
          if (c === "back") return resolve({ back: true });
          const out = document.createElement("canvas"); out.width = out.height = 512;
          const o = out.getContext("2d"); o.imageSmoothingQuality = "high"; o.drawImage(cv, 0, 0, 512, 512);
          resolve({ data: out.toDataURL("image/jpeg", 0.9) });
        };
        resolve({ el, wait: new Promise((r2) => (resolve = r2)) });
      };
      img.src = url;
    });
  }

  /* ---------- the picker ---------- */
  function pick(profile) {
    profile = profile || {};
    return new Promise((done) => {
      const prev = document.activeElement;
      const ov = document.createElement("div");
      ov.className = "avp-ov";
      ov.innerHTML = `<div class="avp" role="dialog" aria-modal="true" aria-label="Choose an avatar">
        <div class="avp-head"><h2>Choose an avatar</h2>
          <input class="avp-search" type="search" placeholder="Search — cat, robot, pizza…" aria-label="Search avatars">
          <button type="button" class="pill-btn avp-up">Upload photo</button>
          <button type="button" class="avp-x" aria-label="Close">✕</button></div>
        <div class="avp-tabs" role="tablist"></div>
        <div class="avp-body"><div class="avp-grid"></div></div>
        <input type="file" accept="image/png,image/jpeg,image/webp" hidden></div>`;
      const box = ov.querySelector(".avp"), grid = ov.querySelector(".avp-grid"), tabs = ov.querySelector(".avp-tabs"), body = ov.querySelector(".avp-body");
      const search = ov.querySelector(".avp-search"), file = ov.querySelector("input[type=file]");
      let cat = "all", m = { categories: [], avatars: [] };
      const close = (v) => { document.removeEventListener("keydown", onKey, true); ov.remove(); try { prev && prev.focus(); } catch (e) {} done(v || null); };
      const onKey = (e) => {
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(null); }
        if (e.key === "Tab") {
          const f = [...box.querySelectorAll("button, input:not([hidden])")].filter((x) => x.offsetParent);
          if (!f.length) return;
          const i = f.indexOf(document.activeElement);
          if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); }
          else if (!e.shiftKey && i === f.length - 1) { e.preventDefault(); f[0].focus(); }
        }
      };
      document.addEventListener("keydown", onKey, true);
      const cur = String(profile.avatar || "");
      const classic = () => {
        const out = [];
        if (typeof avatarSVG !== "function") return out;
        for (let f = 0; f < 6; f++) for (let c = 0; c < 8; c++) out.push({ classic: true, color: c, face: f, label: "Classic face " + (f + 1) });
        return out;
      };
      const render = () => {
        const q = search.value.trim().toLowerCase();
        tabs.innerHTML = [{ id: "all", name: "All" }, ...m.categories, { id: "classic", name: "Classic" }]
          .map((c) => `<button type="button" role="tab" class="avp-tab ${c.id === cat ? "on" : ""}" aria-selected="${c.id === cat}" data-cat="${esc(c.id)}">${esc(c.name)}</button>`).join("");
        let items = [];
        if (cat === "classic") items = classic();
        else items = m.avatars.filter((a) => cat === "all" || a.cat === cat);
        if (q) items = m.avatars.filter((a) => a.label.toLowerCase().includes(q) || a.id.includes(q) || a.cat.includes(q));   // search looks through everything
        grid.innerHTML = items.length ? items.map((a) => a.classic
          ? `<button type="button" class="avp-item ${!cur && !profile._upload && profile.color === a.color && profile.face === a.face ? "on" : ""}" data-color="${a.color}" data-face="${a.face}" title="${esc(a.label)}">${avatarSVG(a)}</button>`
          : `<button type="button" class="avp-item ${cur === "lib:" + a.id ? "on" : ""}" data-id="${esc(a.id)}" title="${esc(a.label)}"><img loading="lazy" src="/avatars/${esc(a.id)}.svg" alt="${esc(a.label)}"></button>`).join("")
          : `<p class="avp-empty">Nothing matches “${esc(q)}”. Try another word, or upload your own photo.</p>`;
      };
      const showGrid = () => { body.innerHTML = ""; body.append(grid); tabs.hidden = false; search.disabled = false; };
      ov.addEventListener("click", async (e) => {
        if (e.target === ov || e.target.closest(".avp-x")) return close(null);
        const t = e.target.closest(".avp-tab");
        if (t) { cat = t.dataset.cat; search.value = ""; render(); body.scrollTop = 0; return; }
        const it = e.target.closest(".avp-item");
        if (it) return close(it.dataset.id ? { avatar: "lib:" + it.dataset.id } : { avatar: "", color: +it.dataset.color, face: +it.dataset.face });
        if (e.target.closest(".avp-up")) file.click();
      });
      search.oninput = render;
      file.onchange = async () => {
        const f = file.files && file.files[0]; file.value = "";
        if (!f) return;
        if (!/^image\/(png|jpeg|webp)$/.test(f.type)) return note("Use a PNG, JPEG or WebP picture");
        if (f.size > 25 * 1024 * 1024) return note("That picture is too big");
        const c = await cropper(f);
        if (c.error) return note(c.error);
        body.innerHTML = ""; body.append(c.el); tabs.hidden = true; search.disabled = true;
        const res = await c.wait;
        if (res.back) return showGrid();
        close({ upload: res.data });
      };
      const note = (msg) => { if (typeof toast === "function") toast(msg); else alert(msg); };
      document.body.append(ov);
      load().then((mm) => { m = mm; render(); });
      render();
      setTimeout(() => search.focus(), 30);
    });
  }

  window.NimbusAvatars = { html, src, pick, upload, remove, load };
})();
