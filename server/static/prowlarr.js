/* Prowlarr returns release names and swarm stats. Media tags are inferred from those names. */
window.NimbusProwlarr = (() => {
  const tags = {
    resolution: { "2160p / 4K": /\b(?:2160p|4k)\b/i, "1080p": /\b1080[pi]\b/i, "720p": /\b720p\b/i, "SD": /\b(?:480[pi]|576[pi])\b/i },
    source: { "Blu-ray": /\b(?:blu[ ._-]?ray|uhd[ ._-]?bd|bd[ ._-]?(?:rip|remux)|brrip|bdrmx)\b|^(?!.*\b(?:web|hdtv|dvd)).*\bremux\b/i, "WEB-DL": /\bweb[ ._-]?dl\b/i, "WEBRip": /\bweb[ ._-]?rip\b/i, "WEB (unspecified)": /\bweb\b(?![ ._-]*(?:dl|rip)\b)/i, "HDTV": /\bhdtv\b/i, "DVD": /\b(?:dvd|dvdrip|dvdr)\b/i },
    codec: { "HEVC / H.265": /\b(?:hevc|[hx][ ._-]?265)\b/i, "AV1": /\bav1\b/i, "AVC / H.264": /\b(?:avc|[hx][ ._-]?264)\b/i, "VP9": /\bvp9\b/i },
    range: { "Any HDR": /\b(?:hdr(?:10)?\+?|hdr10plus|dv(?:he)?\d*|dovi|dolby[ ._-]?vision|hlg)\b/i, "HDR10": /\bhdr10\b(?!\+|plus)/i, "HDR10+": /\bhdr10(?:\+|plus)/i, "Dolby Vision": /\b(?:dv(?:he)?\d*|dovi|dolby[ ._-]?vision)\b/i, "SDR": /\bsdr\b/i },
    audio: { "Atmos": /\batmos\b/i, "TrueHD": /\btrue[ ._-]?hd\b/i, "DD+ / E-AC-3": /\b(?:ddp|dd\+|e[ ._-]?ac[ ._-]?3|dolby[ ._-]?digital[ ._-]?plus)(?=\b|\d)/i, "AC-3": /\b(?:(?<!\be[ ._-])ac[ ._-]?3|dd(?![+p])|dolby[ ._-]?digital(?![ ._-]?plus))(?=\b|\d)/i, "DTS": /\bdts(?=\b|\d)/i, "AAC": /\baac(?=\b|\d)/i, "FLAC": /\bflac\b/i },
    channels: { "7.1": /(?:^|[^0-9])7[ ._-]1\b/i, "5.1": /(?:^|[^0-9])5[ ._-]1\b/i, "Stereo": /\bstereo\b|(?:^|[^0-9])2[ ._-]0\b/i },
    language: { "English": /\b(?:eng|english)\b/i, "French": /\b(?:fre|fra|french|vf[2fq]?)\b/i, "Spanish": /\b(?:spa|spanish|latino|castellano)\b/i, "Italian": /\b(?:ita|italian)\b/i, "German": /\b(?:ger|deu|german)\b/i, "Japanese": /\b(?:jpn|jap|japanese)\b/i, "Multilingual": /\b(?:dual|multi|multilingual)\b/i },
  };
  const remux = /\b(?:(?:bd[ ._-]?)?remux|bdrmx)\b/i;
  // Series releases: what one download covers. Read from the name like the other tags.
  const PACKS = ["Season pack", "Single episodes", "Complete series"];
  const EP_RX = /\bS\d{1,3}[ ._-]?E\d{1,4}\b|\b\d{1,2}x\d{2,3}\b/i;
  const SEASON_RX = /\bS\d{1,3}\b|\bseason[ ._-]?\d{1,3}\b/i;
  const COMPLETE_RX = /\b(?:complete[ ._-]?series|the[ ._-]?complete|all[ ._-]?seasons|S\d{1,3}[ ._-]*(?:-|to)[ ._-]*S\d{1,3}|seasons?[ ._-]*\d{1,3}[ ._-]*(?:-|to)[ ._-]*\d{1,3})\b/i;
  function packOf(name) {
    const t = String(name || "").replace(/_/g, ".");
    if (COMPLETE_RX.test(t)) return "Complete series";
    if (EP_RX.test(t)) return "Single episodes";
    if (SEASON_RX.test(t)) return "Season pack";
    return /\bcomplete\b/i.test(t) ? "Complete series" : "";
  }
  const ORDER = {
    seeds: (a, b) => (b.seeders ?? -1) - (a.seeders ?? -1),
    newest: (a, b) => (Date.parse(b.date) || 0) - (Date.parse(a.date) || 0),
    smallest: (a, b) => (a.size ?? Infinity) - (b.size ?? Infinity),
    largest: (a, b) => (b.size ?? -1) - (a.size ?? -1),
  };

  // What a release name says: the Rust core sends it parsed (row.tags); otherwise read it here with the same rules.
  function tagsOf(row) {
    if (row.tags && typeof row.tags === "object") return row.tags;
    if (row._tags) return row._tags;
    const title = String(row.title || "").replace(/_/g, ".");
    const t = {};
    for (const key of Object.keys(tags)) t[key] = Object.entries(tags[key]).filter(([, rule]) => rule.test(title)).map(([label]) => label);
    t.remux = remux.test(title);
    t.pack = packOf(title);
    Object.defineProperty(row, "_tags", { value: t, enumerable: false });
    return t;
  }


  // Quality ranking, same rules as the Rust planner (server-rs/src/sercomp_plan.rs): a set label is a preference —
  // releases matching it first, then the next best below it, then unknown, then anything above it — unless that
  // filter is in `strict` (then only exact matches pass). A label left on "Best available" ranks best first.
  const ORD = {
    resolution: ["2160p / 4K", "1080p", "720p", "SD"],
    source: ["Blu-ray", "WEB-DL", "WEBRip", "WEB (unspecified)", "HDTV", "DVD"],
    range: ["Dolby Vision", "HDR10+", "HDR10", "Any HDR", "SDR"],
    audio: ["Atmos", "TrueHD", "FLAC", "DTS", "DD+ / E-AC-3", "AC-3", "AAC"],
    channels: ["7.1", "5.1", "Stereo"],
  };
  const RANK_KEYS = ["resolution", "source", "range", "audio", "channels", "codec", "language"];
  const HDRS = ["Dolby Vision", "HDR10+", "HDR10", "Any HDR"];
  const strictOf = (f) => (Array.isArray(f.strict) ? f.strict : String(f.strict || "").split(",")).map((x) => x.trim()).filter(Boolean);
  function rankOf(t, f, key, strict) {
    const want = f[key] || "", have = t[key] || [], order = ORD[key] || [];
    if (!want) return order.length ? Math.min(order.length, ...have.map((x) => order.indexOf(x)).filter((i) => i >= 0)) : 0;
    if (have.includes(want) || (key === "range" && want === "Any HDR" && have.some((x) => HDRS.includes(x)))) return 0;
    if (strict.includes(key)) return null;
    if (key === "range" && HDRS.includes(want) && have.some((x) => HDRS.includes(x))) return 0; // another HDR flavour counts as HDR
    if (!order.length) return key === "language" && have.length ? null : 1;
    const n = order.length, p = Math.max(0, order.indexOf(want));
    const q = Math.min(n, ...have.map((x) => order.indexOf(x)).filter((i) => i >= 0));
    return q > p ? q - p : n + 1 + (p - q);
  }
  // [ranks…] (smaller = better), or null when the release can't be used
  function quality(row, f) {
    const t = tagsOf(row), strict = strictOf(f), out = [];
    for (const k of RANK_KEYS) { const r = rankOf(t, f, k, strict); if (r == null) return null; out.push(r); }
    out.push(f.range && HDRS.includes(f.range) && !(t.range || []).includes(f.range) ? 1 : 0); // the exact HDR flavour first
    return out;
  }
  // How close a release is to what was picked: one rank per key the person set (0 = matches), nothing else.
  const PREF_KEYS = ["resolution", "source", "range", "audio", "channels", "codec", "language"];
  function matchOf(row, f) {
    const t = tagsOf(row), strict = strictOf(f);
    return PREF_KEYS.filter((k) => f[k]).map((k) => rankOf(t, f, k, strict) || 0);
  }
  const SHORT = { "2160p / 4K": "4K", "WEB (unspecified)": "WEB", "Any HDR": "HDR", "DD+ / E-AC-3": "DD+", "HEVC / H.265": "HEVC", "AVC / H.264": "H.264" };
  const short = (x) => SHORT[x] || x;
  const NAMES = { resolution: "resolution", source: "source", range: "HDR", audio: "audio", channels: "channels", codec: "codec", language: "language" };
  // Why a release isn't an exact match, e.g. ["1080p instead of 4K", "WEB-DL instead of Blu-ray"]
  function missOf(row, f) {
    const t = tagsOf(row), strict = strictOf(f);
    return PREF_KEYS.filter((k) => f[k] && (rankOf(t, f, k, strict) || 0) > 0).map((k) => {
      const have = (t[k] || []).filter((x) => x !== "Any HDR" || (t[k] || []).length === 1);
      const order = ORD[k] || [];
      const best = have.slice().sort((a, b) => (order.indexOf(a) + 99) % 99 - (order.indexOf(b) + 99) % 99)[0];
      const got = best ? short(best) : k === "range" ? "SDR" : `unknown ${NAMES[k]}`;
      return `${got} instead of ${short(f[k])}`;
    });
  }
  const cmpQ = (a, b) => { for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] - b[i]; return 0; };
  // which of the picture filters you asked for this release falls short of (for a "Next best" badge)
  function shortOf(row, f) {
    const t = tagsOf(row), strict = strictOf(f);
    return ["resolution", "source", "range"].filter((k) => { const r = f[k] ? rankOf(t, f, k, strict) : 0; return r > 0 && r <= ORD[k].length; }); // below the target, not above
  }
  // Quick choices for series (Complete this series, the season finder, Get season), remembered with the filters.
  const PRESETS = [
    { id: "best", label: "Best quality", hint: "The highest quality there is", filter: {} },
    { id: "balanced", label: "Balanced", hint: "1080p, up to 4 GB an episode", filter: { resolution: "1080p", maxSize: 4 } },
    { id: "save", label: "Save space", hint: "720p, small HEVC files", filter: { resolution: "720p", codec: "HEVC / H.265", maxSize: 1.5, smaller: true } },
  ];
  const PRESET_KEYS = ["resolution", "source", "range", "audio", "codec", "channels", "language", "maxSize", "maxTotal", "minSize"];
  const samePreset = (f, p) => PRESET_KEYS.every((k) => String(f[k] ?? "") === String(p[k] ?? "")) && !strictOf(f).length;

  function matches(row, filter) {
    const lower = String(row.title || "").replace(/_/g, ".").toLowerCase();
    const t = tagsOf(row);
    const includes = (filter.include || "").toLowerCase().trim().split(/\s+/).filter(Boolean);
    const excludes = (filter.exclude || "").toLowerCase().trim().split(/\s+/).filter(Boolean);
    return quality(row, filter) !== null
      && (!filter.remux || !!t.remux === (filter.remux === "only"))
      && (!filter.pack || t.pack === filter.pack)
      && (!filter.indexer || filter.indexer === row.indexer)
      && (!filter.protocol || filter.protocol === row.protocol)
      && (!filter.minSize || (row.size != null && row.size >= Number(filter.minSize) * 1e9))
      && (!filter.maxSize || (row.size != null && row.size <= Number(filter.maxSize) * 1e9))
      && (!filter.minSeeders || (row.seeders != null && row.seeders >= Number(filter.minSeeders)))
      && includes.every((term) => lower.includes(term))
      && !excludes.some((term) => lower.includes(term));
  }

  function select(name, label, values) {
    return `<label class="field"><span>${label}</span><select name="${name}">
      <option value="">Any</option>${values.map((v) => `<option>${esc(v)}</option>`).join("")}</select></label>`;
  }

  // Quick filter: a Nimbus filter pill. The native select is stretched invisibly over the whole pill,
  // so a click anywhere on it opens the system menu (Safari/WKWebView won't open a select from a
  // <label> click), the menu is never clipped, and keyboard + VoiceOver keep working.
  function pill(name, label, values) {
    const any = ORD[name] ? "Best available" : "Any";
    return `<label class="prow-pill"><span class="prow-pill-k">${label}</span><span class="prow-pill-v">${any}</span><select name="${name}" aria-label="${label}">
      <option value="">${any}</option>${values.map((v) => `<option>${esc(v)}</option>`).join("")}</select>${I.down}</label>`;
  }
  function syncPills(root) {
    root.querySelectorAll(".prow-pill select").forEach((sel) => {
      const v = sel.closest(".prow-pill").querySelector(".prow-pill-v");
      const opt = sel.options[sel.selectedIndex];
      const text = opt ? opt.textContent : "";
      if (v && v.textContent !== text) v.textContent = text;
      sel.closest(".prow-pill").classList.toggle("is-set", sel.name !== "sort" && !!sel.value && sel.closest(".prow-filters") !== null);
    });
  }

  function number(name, label, step = 1) {
    return `<label class="field"><span>${label}</span><input type="number" name="${name}" min="0" step="${step}" inputmode="decimal"></label>`;
  }

  let serverMin = null;   // Settings → Downloads → Minimum seeders (the server drops anything below it)
  async function request(path, params, signal) {
    const response = await fetch(`/api/prowlarr/${path}${params ? "?" + new URLSearchParams(params) : ""}`, { cache: "no-store", signal });
    const body = await response.json();
    if (response.ok && path === "config" && typeof body.minSeeders === "number") serverMin = body.minSeeders;
    if (!response.ok) throw new Error(body.error === "Unknown title" ? "Nimbus couldn't find this title. Refresh the page and try again." : (body.error || "Prowlarr request failed."));
    return body;
  }

  // One filter bar for every Prowlarr result list (title search, missing episodes, season packs, complete series).
  // Choices are remembered per profile on this device; the indexer list follows whatever results are on screen.
  const saveKey = () => "nimbus.prowlarr.filters." + (typeof PROFILE !== "undefined" && PROFILE ? PROFILE.id : "_");
  function savedFilters() { try { return JSON.parse(localStorage.getItem(saveKey()) || "{}") || {}; } catch { return {}; } }
  function filterBar(opts = {}) {
    const series = !!opts.series;
    const form = h(`<form class="prow-filters">
        ${series ? `<div class="sc-presets prow-presets" role="group" aria-label="Quick choices">${PRESETS.map((p) => `<button type="button" class="sc-preset" data-preset="${p.id}" aria-pressed="false"><b>${esc(p.label)}</b><small>${esc(p.hint)}</small></button>`).join("")}</div>` : ""}
        <div class="prow-pills">
          ${pill("resolution", "Resolution", Object.keys(tags.resolution))}
          ${pill("source", "Source", Object.keys(tags.source))}
          ${pill("range", "HDR", Object.keys(tags.range))}
          ${pill("audio", "Audio", Object.keys(tags.audio))}
          ${series ? pill("pack", "Pack", PACKS) : ""}
          <label class="prow-pill"><span class="prow-pill-k">Sort</span><span class="prow-pill-v">Best match</span><select name="sort" aria-label="Sort"><option value="best">Best match</option><option value="seeds">Most seeders</option><option value="newest">Newest</option><option value="smallest">Smallest</option><option value="largest">Largest</option><option value="indexer">Indexer order</option></select>${I.down}</label>
          <button class="prow-pill prow-more-f" type="button" aria-expanded="false">More filters ${I.down}</button>
          <button class="prow-reset" type="reset" hidden>Reset</button>
        </div>
        <div class="prow-grid" hidden>
          ${select("codec", "Video codec", Object.keys(tags.codec))}
          ${select("channels", "Audio channels", Object.keys(tags.channels))}
          ${select("language", "Language tag", Object.keys(tags.language))}
          <label class="field"><span>Remux</span><select name="remux"><option value="">Include</option><option value="only">Only remux</option><option value="no">Exclude remux</option></select></label>
          ${select("indexer", "Result indexer", [])}
          ${select("protocol", "Protocol", ["torrent", "usenet"])}
          ${number("minSize", "Min GB", 0.1)}
          ${number("maxSize", "Max GB", 0.1)}
          ${number("minSeeders", "Min seeders")}
          <label class="field"><span>Contains</span><input name="include" placeholder="e.g. IMAX"></label>
          <label class="field"><span>Excludes</span><input name="exclude" placeholder="e.g. CAM"></label>
          <input type="hidden" name="strict">
          <fieldset class="prow-strict field"><span>Must match exactly</span>
            <div>${[["resolution", "Resolution"], ["source", "Source"], ["range", "HDR"], ["audio", "Audio"], ["codec", "Codec"], ["language", "Language"]].map(([k, l]) => `<label class="sc-check"><input type="checkbox" data-strict="${k}"> ${l}</label>`).join("")}</div>
          </fieldset>
          <p class="prow-hint">Filters are preferences: when something doesn't exist in your pick, the next best shows first, marked "Next best". Tick "Must match exactly" to hide everything else. Media and language tags come from release names.</p>
        </div>
      </form>`);
    const moreF = form.querySelector(".prow-more-f"), grid = form.querySelector(".prow-grid"), reset = form.querySelector(".prow-reset");
    moreF.onclick = () => { grid.hidden = !grid.hidden; moreF.setAttribute("aria-expanded", String(!grid.hidden)); moreF.classList.toggle("on", !grid.hidden); };
    for (const [k, v] of Object.entries(savedFilters())) {
      const el = form.elements[k];
      if (!el || v == null || k === "indexer") continue;
      if (el.tagName === "SELECT" && ![...el.options].some((o) => o.value === v)) continue;
      el.value = v;
    }
    if (serverMin != null && form.elements.minSeeders) form.elements.minSeeders.placeholder = `Server minimum ${serverMin}`;
    const listeners = [];
    const strictBox = form.elements.strict;
    const syncStrict = () => { const set = strictOf({ strict: strictBox.value }); form.querySelectorAll("[data-strict]").forEach((c) => { c.checked = set.includes(c.dataset.strict); }); };
    form.querySelectorAll("[data-strict]").forEach((c) => c.addEventListener("change", () => {
      strictBox.value = [...form.querySelectorAll("[data-strict]:checked")].map((x) => x.dataset.strict).join(",");
      form.dispatchEvent(new Event("input", { bubbles: true }));
    }));
    syncStrict();
    const markPreset = () => {
      const f = Object.fromEntries(new FormData(form)), act = PRESETS.find((p) => samePreset(f, p.filter));
      form.querySelectorAll(".prow-presets .sc-preset").forEach((b) => { const on = !!act && act.id === b.dataset.preset; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
    };
    form.querySelectorAll(".prow-presets .sc-preset").forEach((b) => b.addEventListener("click", () => {
      const p = PRESETS.find((x) => x.id === b.dataset.preset);
      for (const el of form.elements) if (el.name && el.name !== "sort" && el.name !== "pack" && el.name !== "indexer") el.value = "";
      for (const [k, v] of Object.entries(p.filter)) if (form.elements[k]) form.elements[k].value = v;
      syncStrict();
      form.dispatchEvent(new Event("input", { bubbles: true }));
    }));
    const value = () => Object.fromEntries(new FormData(form));
    const count = () => {
      const n = Object.entries(value()).filter(([k, v]) => k !== "sort" && v).length;
      reset.hidden = !n;
      moreF.dataset.n = [...grid.querySelectorAll("select, input")].filter((el) => el.value).length || "";
    };
    const save = () => { const f = value(); delete f.indexer; try { localStorage.setItem(saveKey(), JSON.stringify(f)); } catch {} };
    const changed = () => { count(); save(); syncPills(form); markPreset(); listeners.forEach((fn) => fn()); };
    form.addEventListener("input", changed);
    form.addEventListener("reset", () => requestAnimationFrame(changed));
    form.addEventListener("submit", (e) => e.preventDefault());
    requestAnimationFrame(() => { syncPills(form); count(); markPreset(); });
    const seen = new Set();
    return {
      form, value, count,
      onChange: (fn) => listeners.push(fn),
      apply(rows) {
        const f = value();
        return rankRows(rows, f);
      },
      // Offer every indexer seen so far (adding as more groups load); keep the current pick.
      addIndexers(rows, replace) {
        if (replace) seen.clear();
        rows.forEach((r) => r.indexer && seen.add(r.indexer));
        const sel = form.elements.indexer, prev = sel.value;
        sel.replaceChildren(new Option("Any", ""), ...[...seen].sort().map((n) => new Option(n, n)));
        if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
      },
    };
  }

  // Filter + order releases: closeness to what was picked first, the chosen sort only among equally close ones.
  function rankRows(rows, f) {
    const found = rows.filter((row) => matches(row, f));
    // closeness to what you picked always comes first; the chosen sort only orders releases that are equally close
    const m = new Map(found.map((r) => [r, matchOf(r, f)]));
    const q = new Map(found.map((r) => [r, quality(r, f)]));
    const within = ORDER[f.sort] || (f.sort === "indexer" ? () => 0 : (a, b) => cmpQ(q.get(a), q.get(b)) || (b.seeders ?? -1) - (a.seeders ?? -1));
    found.sort((a, b) => cmpQ(m.get(a), m.get(b)) || within(a, b));
    const picked = PREF_KEYS.some((k) => f[k]);
    for (const r of found) {
      Object.defineProperty(r, "_miss", { value: picked ? missOf(r, f) : [], configurable: true, enumerable: false });
      Object.defineProperty(r, "_picked", { value: picked, configurable: true, enumerable: false });
      Object.defineProperty(r, "_short", { value: shortOf(r, f), configurable: true, enumerable: false });
    }
    return found;
  }

  // Results under "Matches your filters" / "Closest alternatives" headings (only when something was picked and both kinds exist)
  function grouped(rows, mk) {
    const out = [];
    const exact = rows.filter((r) => r._picked && !(r._miss || []).length).length;
    rows.forEach((r, i) => {
      if (r._picked && exact && exact < rows.length) {
        if (i === 0) out.push(h(`<div class="prow-group-h">Matches your filters</div>`));
        if (i === exact) out.push(h(`<div class="prow-group-h">Closest alternatives</div>`));
      } else if (r._picked && !exact && i === 0) out.push(h(`<div class="prow-group-h">Nothing matches everything you picked — closest first</div>`));
      out.push(mk(r));
    });
    return out;
  }

  function resultRow(row, chip) {
        const t = tagsOf(row);
        const badges = ["resolution", "source", "codec"].flatMap((key) => t[key] || []);
        if (t.remux) badges.push("Remux");
        const miss = row._miss || [];
        const nextBest = !row._picked ? "" : miss.length
          ? `<span class="q-badge prow-nextbest" title="Closest alternative: ${esc(miss.join(", "))}">${esc(miss.join(" · "))}</span>`
          : `<span class="q-badge prow-bestmatch" title="Matches everything you picked">Best match</span>`;
        const date = row.date && !Number.isNaN(Date.parse(row.date)) ? new Date(row.date).toLocaleDateString() : "";
        const peers = row.leechers != null ? `${row.leechers} peers` : "";
        return h(`<article class="prow-result">
          <div class="prow-main"><div class="prow-name">${esc(row.title)}</div>
            <div class="prow-tags">${chip ? `<span class="prow-cov${row.full === false ? " warn" : ""}">${esc(chip)}</span>` : ""}${badges.map((b) => `<span class="q-badge">${esc(b.replace(/ \/.*$/, ""))}</span>`).join("")}${nextBest}${date ? `<span class="prow-date">${esc(date)}</span>` : ""}</div></div>
          <div class="prow-size">${row.size != null ? esc(fmtBytes(row.size)) : "—"}</div>
          <div class="prow-seeds${row.seeders > 0 ? " live" : ""}" title="${esc(peers)}">${row.seeders != null ? esc(String(row.seeders)) : "—"}</div>
          <div class="prow-idx">${esc(row.indexer || "—")}</div>
          <div class="prow-links">
            ${row.details ? `<a class="round-btn prow-act" href="${esc(row.details)}" target="_blank" rel="noopener noreferrer" title="Release details" aria-label="Release details">${I.info}</a>` : ""}
            ${(() => {
              const can = row.magnet || row.grab;
              const tip = can ? "Download with your torrent app" : "No magnet or .torrent available for this release";
              return `<button type="button" class="btn btn-accent prow-dl" ${row.magnet ? `data-magnet="${esc(row.magnet)}"` : ""} ${row.grab ? `data-grab="${esc(row.grab)}"` : ""} ${can ? "" : "disabled"} title="${tip}" aria-label="${tip}">${window.NimbusIcons ? NimbusIcons.icon("download", { size: 16 }) : I.down}<span>Download</span></button>`;
            })()}
          </div>
        </article>`);

  }

  function open(title, sourceButton) {
    const isShow = title.type === "show";
    const wrap = h(`<div class="review-wrap"><section class="review prow-sheet" role="dialog" aria-modal="true" aria-labelledby="prow-title">
      <button class="md-close" type="button" data-x aria-label="Close">${I.x}</button>
      <div class="prow-head">
      <h2 id="prow-title">Search Prowlarr</h2>
      <p class="rv-sub">${esc(title.title)}${title.year ? ` · ${esc(title.year)}` : ""}</p>
      <div class="prow-setup" hidden>
        <p class="set-sub">Connect Prowlarr in Settings to search your indexers.</p>
        <a class="btn btn-accent" href="#/settings?section=prowlarr">Open Settings</a>
      </div>
      <form class="prow-query" hidden>
        <label class="field prow-query-title"><span>Search title</span><input name="query" maxlength="210" required></label>
        ${isShow ? `${number("season", "Season")}${number("episode", "Episode")}` : ""}
        <button class="btn btn-accent prow-go" type="submit">${I.search}<span>Search</span></button>
      </form>
      <div class="prow-search-source" hidden>
        <label class="prow-pill"><span class="prow-pill-k">Search indexer</span><span class="prow-pill-v">Settings default</span><select aria-label="Search indexer">
          <option value="">Settings default</option></select>${I.down}</label>
      </div>
      <div class="prow-filters-slot"></div>
    </div>
    <div class="prow-body">
      <p class="prow-status" role="status"></p>
      <div class="prow-results"></div>
      <button type="button" class="small-btn ghost prow-more" hidden>Show more results</button>
    </div>
    </section></div>`);
    const close = wrap.querySelector("[data-x]");
    const setup = wrap.querySelector(".prow-setup");
    const query = wrap.querySelector(".prow-query");
    const fb = filterBar({ series: isShow });
    const filters = fb.form;
    filters.hidden = true;
    wrap.querySelector(".prow-filters-slot").replaceWith(filters);
    const status = wrap.querySelector(".prow-status");
    const list = wrap.querySelector(".prow-results");
    const more = wrap.querySelector(".prow-more");
    const searchField = query.elements.query;
    const searchSource = wrap.querySelector(".prow-search-source");
    const searchIndexer = searchSource.querySelector("select");
    const attempted = new AbortController();
    let pending, items = [], limit = 50, searched = false, activeQuery = "";
    let selectedTitle = title.title || "", selectedYear = title.year || "";

    searchField.value = selectedTitle;
    close.onclick = () => { attempted.abort(); pending?.abort(); wrap.remove(); sourceButton?.focus(); };
    wrap.onclick = (event) => { if (event.target === wrap) close.click(); };
    wrap.addEventListener("keydown", (event) => {
      if (event.key !== "Tab") return;
      const controls = [...wrap.querySelectorAll("button, input, select, a[href]")]
        .filter((el) => !el.disabled && el.getClientRects().length);
      const edge = event.shiftKey ? controls[0] : controls[controls.length - 1];
      if (document.activeElement !== edge) return;
      event.preventDefault();
      (event.shiftKey ? controls[controls.length - 1] : controls[0])?.focus();
    });
    wrap.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close.click(); }
    });
    document.body.append(wrap);
    requestAnimationFrame(() => wrap.classList.add("show"));
    close.focus();

    const setState = (kind, text) => {
      status.className = "prow-status" + (kind ? " is-" + kind : "");
      status.innerHTML = kind === "error" ? `${I.info}<span>${esc(text)}</span>` : esc(text);
    };
    const skeleton = () => list.replaceChildren(...Array.from({ length: 6 }, () => h(`<div class="prow-result prow-sk" aria-hidden="true">
      <div class="prow-main"><i class="sk-l"></i><i class="sk-s"></i></div><i class="sk-c"></i><i class="sk-c"></i><i class="sk-c"></i></div>`)));

    function render() {
      fb.count();
      list.replaceChildren();
      more.hidden = true;
      if (!searched) return;
      const found = fb.apply(items);
      more.hidden = found.length <= limit;
      if (!items.length) setState("empty", `No results for “${activeQuery}”. Try a shorter title or check your Prowlarr indexers.`);
      else if (!found.length) setState("empty", `None of the ${items.length} results match these filters. Clear a filter to see more.`);
      else setState("", `${found.length === items.length ? found.length : `${found.length} of ${items.length}`} results for “${activeQuery}”`);
      if (found.length) list.append(h(`<div class="prow-cols" aria-hidden="true"><span>Release</span><span>Size</span><span>Seeds</span><span>Indexer</span><span></span></div>`));
      list.append(...grouped(found.slice(0, limit), (row) => resultRow(row)));
    }

    async function search() {
      const text = searchField.value.trim();
      const season = query.elements.season?.value;
      const episode = query.elements.episode?.value;
      if (!text || (episode && !season)) {
        setState("error", text ? "Enter a season to search for a specific episode." : "Enter a title to search.");
        return;
      }
      const part = season ? ` S${season.padStart(2, "0")}${episode ? "E" + episode.padStart(2, "0") : ""}` : "";
      const term = text + part;
      pending?.abort();
      const run = new AbortController();
      pending = run;
      searched = false;
      list.replaceChildren();
      more.hidden = true;
      setState("loading", "Searching Prowlarr…");
      skeleton();
      try {
        const params = { kind: isShow ? "show" : "movie", q: term };
        if (!isShow && selectedYear && text.toLowerCase() === selectedTitle.trim().toLowerCase()) params.year = selectedYear;
        if (searchIndexer.value) params.indexer = searchIndexer.value;
        const answer = await request("search", params, run.signal);
        if (run.signal.aborted) return;
        activeQuery = answer.query || term;
        if (activeQuery !== term) searchField.title = `Prowlarr fallback: ${activeQuery}`;
        else searchField.removeAttribute("title");
        items = answer.results;
        fb.addIndexers(items, true);
        searched = true;
        limit = 50;
        render();
      } catch (error) {
        if (!run.signal.aborted) { list.replaceChildren(); setState("error", error.message); }
      }
    }

    query.onsubmit = (event) => { event.preventDefault(); search(); };
    searchIndexer.onchange = search;
    fb.onChange(() => { limit = 50; render(); });
    wrap.addEventListener("change", (e) => { if (e.target && e.target.closest && e.target.closest(".prow-pill")) syncPills(wrap); });
    new MutationObserver(() => syncPills(wrap)).observe(searchSource.querySelector("select"), { childList: true });   // options load later
    more.onclick = () => { limit += 50; render(); };

    // Prefer the canonical TMDB name even when a local library entry has an edited display title.
    const canonical = title.tmdbId ? DETAILS_READY.get(`${title.type}:${title.tmdbId}`) : null;
    if (canonical?.title) searchField.value = selectedTitle = canonical.title;
    const tmdb = title.tmdbId && !canonical ? catalogDetails(title.type, title.tmdbId) : Promise.resolve(canonical);
    request("config", null, attempted.signal).then(async (config) => {
      if (attempted.signal.aborted) return;
      if (!config.configured) {
        setup.hidden = false;
        setup.querySelector("a").focus();
        return;
      }
      request("indexers", null, attempted.signal).then(({ indexers, selected }) => {
        if (attempted.signal.aborted || !indexers.length) return;
        const count = selected.length || indexers.length;
        searchIndexer.options[0].textContent = `Settings default (${count})`;
        searchIndexer.append(...indexers.map((row) => new Option(row.name, row.id)));
        searchSource.hidden = false;
      }).catch(() => {}); // Searching still works if the optional picker cannot load.
      const details = await Promise.race([tmdb, new Promise((resolve) => setTimeout(resolve, 1200))]);
      if (attempted.signal.aborted || !wrap.isConnected) return;
      if (details?.title) searchField.value = selectedTitle = details.title;
      selectedYear = details?.year || selectedYear;
      query.hidden = filters.hidden = false;
      searchField.focus();
      search();
    }).catch((error) => { if (!attempted.signal.aborted) setState("error", error.message); });
  }

  // Hand a magnet link to the default torrent app. In the Mac app the bridge opens it natively;
  // in a browser a normal link click does the same through the OS.
  function openMagnet(magnet) {
    const bridge = window.webkit?.messageHandlers?.nimbus;
    if (bridge) { bridge.postMessage({ action: "openMagnet", url: magnet }); return; }
    const a = document.createElement("a");
    a.href = magnet; a.rel = "noopener"; a.style.display = "none";
    document.body.append(a); a.click(); a.remove();
  }
  async function download(btn) {
    if (btn.disabled || btn.classList.contains("busy")) return;
    const sent = () => {
      window.NimbusParental?.note("add", null, btn.closest(".prow-links")?.parentElement?.querySelector(".prow-name")?.textContent || "Prowlarr download");
      return typeof toast === "function" ? toast("Download started") : null;
    };
    if (window.NimbusLinked?.chooseTarget) {   // linked devices: pick where it's saved (linked.js); "local" = here, as before
      const where = await NimbusLinked.chooseTarget(btn, { magnet: btn.dataset.magnet || "", grab: btn.dataset.grab || "", title: btn.closest(".prow-links")?.parentElement?.querySelector(".prow-name")?.textContent || "" });
      if (where !== "local") return;
    }
    // VPN guard (vpnguard.js): check / switch the VPN on first; nothing is sent when the person backs out.
    btn.classList.add("busy"); btn.setAttribute("aria-busy", "true");
    let gate = { go: true };
    try { if (window.NimbusVPN) gate = await NimbusVPN.before(btn.dataset.magnet ? "magnet" : "grab"); }
    finally { btn.classList.remove("busy"); btn.removeAttribute("aria-busy"); }
    if (!gate.go) return;
    if (btn.dataset.magnet) { openMagnet(btn.dataset.magnet); sent(); return; }
    btn.classList.add("busy"); btn.setAttribute("aria-busy", "true");
    try {
      const res = await api("/api/prowlarr/grab", gate.anyway ? { id: btn.dataset.grab, anyway: true } : { id: btn.dataset.grab });
      if (res && res.magnet) openMagnet(res.magnet);
      sent();
    } catch (e) {
      if (typeof toast === "function") toast(e.message || "Couldn't send that release to your torrent app.");
    } finally { btn.classList.remove("busy"); btn.removeAttribute("aria-busy"); }
  }
  document.addEventListener("click", (e) => {
    const t = e.target;
    const btn = t && t.nodeType === 1 ? t.closest(".prow-dl") : null;
    if (btn) { e.preventDefault(); download(btn); }
  });


  // ---------------------------------------------------------------- missing episodes + finder
  const MISSING = new Map();   // title id -> Promise of /api/shows/missing
  window.addEventListener("nimbus:seasons-changed", () => MISSING.clear());   // a new season layout renumbers what's missing
  function missingInfo(t, fresh) {
    if (fresh || !MISSING.has(t.id)) {
      MISSING.set(t.id, fetch(`/api/shows/missing?id=${encodeURIComponent(t.id)}${t.tmdbId ? `&tmdb=${encodeURIComponent(t.tmdbId)}` : ""}`, { cache: "no-store" })
        .then((r) => (r.ok ? r.json() : null)).catch(() => null));
    }
    return MISSING.get(t.id);
  }
  const epCode = (m) => `S${String(m.season).padStart(2, "0")}E${String(m.episode).padStart(2, "0")}`;
  const niceDate = (d) => { const x = d && new Date(d + "T12:00:00"); return x && !Number.isNaN(+x) ? x.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : ""; };

  // Banner inside the show's details modal only (never on cards or rows).
  async function missingBanner(t, body) {
    if (!t || t.type !== "show" || !t.available || !body) return;
    const info = await missingInfo(t);
    if (!info || !info.matched || info.inLibrary === false || !info.missingCount || !body.isConnected) return;
    body.querySelector(".md-newep")?.remove();
    const n = info.newCount, total = info.missingCount;
    const head = n ? `${n} new episode${n === 1 ? "" : "s"} available` : `${total} missing episode${total === 1 ? "" : "s"}`;
    const extra = n && total > n ? ` · ${total - n} more missing` : "";
    const ban = h(`<div class="md-newep${n ? " is-new" : ""}" role="status">
      <span class="md-newep-ic">${window.NimbusIcons ? NimbusIcons.icon("download", { size: 18 }) : I.down}</span>
      <div class="md-newep-txt"><b>${esc(head)}</b><span>${esc(info.label || "")}${esc(extra)}${info.next?.airDate ? ` · next ${esc(epCode(info.next))} on ${esc(niceDate(info.next.airDate))}` : ""}</span></div>
      ${onHost() ? `<button type="button" class="btn btn-accent md-newep-go">${window.NimbusIcons ? NimbusIcons.icon("download", { size: 18 }) : I.down}<span>${total > 1 ? "Complete the series" : "Get it"}</span></button>` : ""}
    </div>`);
    // One button: the best-available planner fills every gap. Specific episodes use their own Get button below;
    // the manual release finder lives in the title's ⋯ menu ("Search releases manually…").
    ban.querySelector(".md-newep-go")?.addEventListener("click", (e) => {
      if (window.NimbusSeries) window.NimbusSeries.open(t, e.currentTarget);
      else openFinder(t, "episodes", e.currentTarget);
    });
    body.prepend(ban);
  }

  function openFinder(title, mode, sourceButton) {
    const inLib = !String(title.id || "").startsWith("tmdb:");   // catalogue shows you don't have use "tmdb:show:<id>"
    const ref = (extra) => Object.assign({ id: title.id }, title.tmdbId ? { tmdb: title.tmdbId } : {}, extra || {});
    const wrap = h(`<div class="review-wrap"><section class="review prow-sheet prow-finder" role="dialog" aria-modal="true" aria-labelledby="prowf-title">
      <button class="md-close" type="button" data-x aria-label="Close">${I.x}</button>
      <div class="prow-head">
        <h2 id="prowf-title">Find with Prowlarr</h2>
        <p class="rv-sub">${esc(title.title)}${title.year ? ` · ${esc(title.year)}` : ""}</p>
        <div class="prow-setup" hidden>
          <p class="set-sub">Connect Prowlarr in Settings to search your indexers.</p>
          <a class="btn btn-accent" href="#/settings?section=prowlarr">Open Settings</a>
        </div>
        <div class="prow-pills prow-modes" role="tablist">
          <button type="button" class="prow-pill" role="tab" data-mode="episodes">${inLib ? "Missing episodes" : "Episodes"}</button>
          <button type="button" class="prow-pill" role="tab" data-mode="complete">Complete seasons</button>
        </div>
        <div class="prow-filters-slot"></div>
      </div>
      <div class="prow-body"><p class="prow-status" role="status"></p><div class="prow-groups"></div></div>
    </section></div>`);
    const close = wrap.querySelector("[data-x]"), status = wrap.querySelector(".prow-status"), groups = wrap.querySelector(".prow-groups");
    // Same filters as the title search; every group below is filtered and sorted by them.
    const fb = filterBar({ series: true });
    wrap.querySelector(".prow-filters-slot").replaceWith(fb.form);
    const painted = new Set();
    fb.onChange(() => painted.forEach((g) => g.isConnected && g.repaint()));
    wrap.addEventListener("change", (e) => { if (e.target?.closest?.(".prow-pill")) syncPills(wrap); });
    const ctl = new AbortController();
    let run = 0;
    close.onclick = () => { ctl.abort(); wrap.remove(); sourceButton?.focus(); };
    wrap.onclick = (e) => { if (e.target === wrap) close.click(); };
    wrap.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close.click(); return; }
      if (e.key !== "Tab") return;
      const c = [...wrap.querySelectorAll("button, input, select, a[href]")].filter((el) => !el.disabled && el.getClientRects().length);
      const edge = e.shiftKey ? c[0] : c[c.length - 1];
      if (document.activeElement !== edge) return;
      e.preventDefault(); (e.shiftKey ? c[c.length - 1] : c[0])?.focus();
    });
    document.body.append(wrap);
    requestAnimationFrame(() => wrap.classList.add("show"));
    close.focus();
    const setState = (kind, text) => {
      status.className = "prow-status" + (kind ? " is-" + kind : "");
      status.innerHTML = kind === "error" ? `${I.info}<span>${esc(text)}</span>` : esc(text);
    };
    const sk = (n) => Array.from({ length: n }, () => `<div class="prow-result prow-sk" aria-hidden="true"><div class="prow-main"><i class="sk-l"></i><i class="sk-s"></i></div><i class="sk-c"></i><i class="sk-c"></i><i class="sk-c"></i></div>`).join("");

    // A group of results with "show more"; load() fills it.
    function group(titleHtml, sub, chipClass) {
      const g = h(`<section class="prow-group"><header class="prow-ghead"><div><h3>${titleHtml}</h3>${sub ? `<p>${sub}</p>` : ""}</div>${chipClass ? `<span class="prow-gchip ${chipClass}"></span>` : ""}</header>
        <div class="prow-glist"></div><button type="button" class="small-btn ghost prow-gmore" hidden></button></section>`);
      const list = g.querySelector(".prow-glist"), more = g.querySelector(".prow-gmore");
      let rows = [], shown = 3, chipOf = null, emptyText = "";
      const paint = () => {
        const kept = fb.apply(rows);
        if (!rows.length) { list.innerHTML = `<p class="prow-gempty">${esc(emptyText || "No matching releases found.")}</p>`; more.hidden = true; return; }
        if (!kept.length) {
          list.innerHTML = `<p class="prow-gempty">${esc(`${rows.length} release${rows.length === 1 ? "" : "s"} hidden by your filters.`)} <button type="button" class="prow-reset prow-greset">Reset filters</button></p>`;
          list.querySelector(".prow-greset").onclick = () => fb.form.reset();
          more.hidden = true; return;
        }
        list.replaceChildren(...grouped(kept.slice(0, shown), (r) => resultRow(r, chipOf ? chipOf(r) : "")));
        more.hidden = kept.length <= shown;
        more.textContent = `Show ${Math.min(kept.length - shown, 10)} more of ${kept.length - shown}`;
      };
      more.onclick = () => { shown += 10; paint(); };
      g.repaint = paint;
      g.fill = (r, opts = {}) => { rows = r || []; shown = opts.shown || 3; chipOf = opts.chip || null; emptyText = opts.empty || ""; fb.addIndexers(rows); painted.add(g); paint(); };
      g.loading = () => { list.innerHTML = sk(2); more.hidden = true; };
      g.fail = (msg) => { list.innerHTML = `<p class="prow-gempty is-error">${I.info}<span>${esc(msg)}</span></p>`; };
      g.idle = (label, fn) => {
        list.innerHTML = `<p class="prow-gempty"><button type="button" class="small-btn ghost">${I.search}<span>${esc(label)}</span></button></p>`;
        list.querySelector("button").onclick = fn;
      };
      return g;
    }

    async function episodes(my) {
      setState("loading", "Checking which episodes you're missing…");
      const info = await missingInfo(title, true);
      if (my !== run) return;
      if (!info) { setState("error", "Couldn't load this show's episodes. Try again in a moment."); return; }
      if (!info.matched) {
        setState("empty", "Match this show on TMDB first, so Nimbus knows which episodes exist.");
        if (inLib && typeof openEditor === "function") {
          const fix = h(`<p class="prow-gempty"><button type="button" class="btn btn-accent">${I.edit || ""}<span>Fix match</span></button></p>`);
          fix.querySelector("button").onclick = () => { close.click(); openEditor(title); };
          groups.append(fix);
        }
        return;
      }
      if (info.inLibrary === false) return allEpisodes(my, info);
      if (!info.missing.length) {
        setState("empty", `You're up to date.${info.next?.airDate ? ` Next: ${epCode(info.next)} on ${niceDate(info.next.airDate)}.` : ""}${info.earlierSeasons?.length ? ` Earlier seasons not in your library: ${info.earlierSeasons.join(", ")} — try Complete seasons.` : ""}`);
        return;
      }
      setState("", `${info.missingCount} missing · ${info.newCount} new${info.earlierSeasons?.length ? ` · seasons ${info.earlierSeasons.join(", ")} not in your library (see Complete seasons)` : ""}`);
      const jobs = [];
      info.missing.slice(0, 40).forEach((m, i) => {
        const g = group(`${esc(epCode(m))}${m.title ? ` · ${esc(m.title)}` : ""}${m.new ? ` <span class="prow-new">New</span>` : ""}`, m.airDate ? `Aired ${esc(niceDate(m.airDate))}` : "");
        groups.append(g);
        const go = async () => {
          g.loading();
          try {
            const r = await request("episode", ref({ season: m.season, episode: m.episode }), ctl.signal);
            if (my === run) g.fill(r.results, { empty: "No release of this exact episode yet. Indexers can lag a few hours after airing." });
          } catch (e) { if (my === run && !ctl.signal.aborted) g.fail(e.message); }
        };
        if (i < 6) jobs.push(go); else g.idle("Search", go);
      });
      const packSeasons = [...new Set(info.missing.map((m) => m.season))].slice(0, 3);
      packSeasons.forEach((s) => {
        const eps = info.missing.filter((m) => m.season === s);
        const g = group(`Season ${s} packs`, `Covers ${eps.length} missing episode${eps.length === 1 ? "" : "s"} in one download`);
        groups.append(g);
        jobs.push(async () => {
          g.loading();
          try {
            const r = await request("episode", ref({ season: s, episode: eps[0].episode, packs: 1 }), ctl.signal);
            if (my === run) g.fill(r.results, { empty: "No season pack found yet." });
          } catch (e) { if (my === run && !ctl.signal.aborted) g.fail(e.message); }
        });
      });
      for (const job of jobs) { if (my !== run || ctl.signal.aborted) return; await job(); }   // one at a time: easy on indexers
    }

    // A show you don't have: every aired episode, by season (newest open), searched only when asked.
    function allEpisodes(my, info) {
      const bySeason = new Map();
      info.missing.forEach((m) => { if (!bySeason.has(m.season)) bySeason.set(m.season, []); bySeason.get(m.season).push(m); });
      const seasons = [...bySeason.keys()].sort((a, b) => b - a);
      if (!seasons.length) { setState("empty", "No episodes have aired yet."); return; }
      setState("", `${info.missingCount} episode${info.missingCount === 1 ? "" : "s"} across ${seasons.length} season${seasons.length === 1 ? "" : "s"} · search the ones you want`);
      seasons.forEach((sn, idx) => {
        const eps = bySeason.get(sn).slice().sort((a, b) => b.episode - a.episode);
        const sec = h(`<details class="prow-season"${idx === 0 ? " open" : ""}><summary><b>${sn === 0 ? "Specials" : `Season ${sn}`}</b><span>${eps.length} episode${eps.length === 1 ? "" : "s"}</span></summary><div class="prow-season-body"></div></details>`);
        const body = sec.querySelector(".prow-season-body");
        if (sn > 0) {
          const pk = group(`Season ${sn} pack`, "Every episode of the season in one download");
          pk.idle("Search season pack", async () => {
            pk.loading();
            try { const r = await request("episode", ref({ season: sn, episode: eps[eps.length - 1].episode, packs: 1 }), ctl.signal); if (my === run) pk.fill(r.results, { empty: "No season pack found. Try Complete seasons." }); }
            catch (e) { if (my === run && !ctl.signal.aborted) pk.fail(e.message); }
          });
          body.append(pk);
        }
        eps.forEach((m) => {
          const g = group(`${esc(epCode(m))}${m.title ? ` · ${esc(m.title)}` : ""}${m.new ? ` <span class="prow-new">New</span>` : ""}`, m.airDate ? `Aired ${esc(niceDate(m.airDate))}` : "");
          g.idle("Search", async () => {
            g.loading();
            try { const r = await request("episode", ref({ season: m.season, episode: m.episode }), ctl.signal); if (my === run) g.fill(r.results, { empty: "No release of this exact episode found." }); }
            catch (e) { if (my === run && !ctl.signal.aborted) g.fail(e.message); }
          });
          body.append(g);
        });
        groups.append(sec);
      });
    }

    async function complete(my) {
      setState("loading", "Searching for complete series and season packs…");
      groups.innerHTML = `<section class="prow-group">${sk(4)}</section>`;
      const paint = (r, append) => {
        if (!append) groups.replaceChildren();
        for (const gr of r.groups) {
          const best = gr.results[0];
          const g = group(esc(gr.label), gr.key === "all" ? "Everything in one download" : gr.full ? "" : "Partial pack: doesn't cover every season", "");
          g.querySelector(".prow-gchip")?.remove();
          if (best?.chip) g.querySelector(".prow-ghead").append(h(`<span class="prow-cov${gr.full ? "" : " warn"}">${esc(best.chip)}</span>`));
          groups.append(g);
          g.fill(gr.results, { chip: (row) => row.chip });
        }
      };
      try {
        const r = await request("complete", ref(), ctl.signal);
        if (my !== run) return;
        paint(r);
        const n = r.groups.reduce((a, g) => a + g.results.length, 0);
        setState(n ? "" : "empty", n ? `${n} packs across ${r.groups.length} group${r.groups.length === 1 ? "" : "s"} · ${r.seasons} season${r.seasons === 1 ? "" : "s"} on TMDB` : "No complete or season packs found. Try again later, or search by hand from the ⋯ menu.");
        if (r.moreSeasons) {
          const extra = h(`<div class="prow-moreseasons"><span>Search a later season:</span></div>`);
          for (let s = 9; s <= r.seasons; s++) {
            const b = h(`<button type="button" class="prow-pill">S${String(s).padStart(2, "0")}</button>`);
            b.onclick = async () => {
              b.disabled = true; b.classList.add("on");
              try { const x = await request("complete", ref({ season: s }), ctl.signal); if (my === run) paint({ groups: x.groups.filter((g) => g.key === `s${s}`) }, true); }
              catch (e) { setState("error", e.message); }
            };
            extra.append(b);
          }
          groups.after(extra);
        }
      } catch (e) { if (my === run && !ctl.signal.aborted) { groups.replaceChildren(); setState("error", e.message); } }
    }

    function show(m) {
      run++;
      wrap.querySelectorAll(".prow-modes .prow-pill").forEach((b) => { const on = b.dataset.mode === m; b.classList.toggle("on", on); b.setAttribute("aria-selected", String(on)); });
      wrap.querySelector(".prow-moreseasons")?.remove();
      groups.replaceChildren();
      (m === "complete" ? complete : episodes)(run);
    }
    wrap.querySelectorAll(".prow-modes .prow-pill").forEach((b) => { b.onclick = () => show(b.dataset.mode); });
    request("config", null, ctl.signal).then((config) => {
      if (ctl.signal.aborted) return;
      if (!config.configured) {
        wrap.querySelector(".prow-setup").hidden = false;
        wrap.querySelector(".prow-modes").hidden = true;
        wrap.querySelector(".prow-setup a").focus();
        return;
      }
      show(mode === "complete" || (!inLib && mode !== "episodes") ? "complete" : "episodes");
    }).catch((e) => { if (!ctl.signal.aborted) setState("error", e.message); });
  }

  // Who gets the Prowlarr buttons: this computer, or (with accounts) anyone signed in who may add to the server.
  function onHost() {
    if (["localhost", "127.0.0.1", "[::1]"].includes(location.hostname)) return true;
    return document.body.classList.contains("can-manage") && !!window.NimbusAccount?.state?.()?.setup;
  }

  function mountSettings(after, jump) {
    if (!document.body.classList.contains("can-admin")) return;   // the connection itself: owner / co-owner
    const card = h(`<section class="set-card prow-settings" id="prowlarrSettings">
      <h3>Prowlarr <span class="set-opt">optional</span> <span class="prow-chip"></span></h3>
      <p class="set-sub">Search your indexers from a movie or show’s ⋯ menu. Find your API key in Prowlarr → Settings → General.</p>
      <form class="fa-form" autocomplete="off">
        <div class="field"><label for="prowlarrUrl">Server URL</label>
          <input id="prowlarrUrl" name="url" type="url" placeholder="http://localhost:9696" required>
        </div>
        <div class="field"><label for="prowlarrKey">API key <span class="chip-ok" data-saved hidden>saved</span></label>
          <input id="prowlarrKey" name="key" type="password" autocomplete="new-password">
        </div>
        <div class="fa-btns">
          <button class="btn btn-accent" type="submit" disabled>Test &amp; save</button>
          <button class="small-btn ghost" type="button" data-clear hidden>Disconnect</button>
        </div>
      </form>
      <p class="set-sub prow-connection-status" role="status"></p>
      <form class="prow-indexer-settings" hidden>
        <fieldset>
          <legend>Default search indexers</legend>
          <p class="set-sub">Choose the indexers Nimbus searches by default. You can pick a different one for an individual search.</p>
          <div class="prow-indexer-choices"></div>
        </fieldset>
        <div class="fa-btns"><button class="btn btn-accent" type="submit" disabled>Save indexers</button>
          <button class="small-btn ghost" type="button" data-all disabled>Use all enabled</button></div>
        <p class="set-sub prow-connection-status" role="status"></p>
      </form>
    </section>`);
    after.after(card);
    const form = card.querySelector("form");
    const url = form.elements.url;
    const key = form.elements.key;
    const submit = form.querySelector("[type=submit]");
    const clear = form.querySelector("[data-clear]");
    const saved = form.querySelector("[data-saved]");
    const status = card.querySelector("[role=status]");
    const indexerForm = card.querySelector(".prow-indexer-settings");
    const choices = indexerForm.querySelector(".prow-indexer-choices");
    const saveIndexers = indexerForm.querySelector("[type=submit]");
    const allIndexers = indexerForm.querySelector("[data-all]");
    const indexerStatus = indexerForm.querySelector("[role=status]");
    let indexerLoad;

    async function loadIndexers() {
      indexerLoad?.abort();
      const run = new AbortController();
      indexerLoad = run;
      saveIndexers.disabled = allIndexers.disabled = true;
      choices.replaceChildren();
      indexerStatus.textContent = "Loading indexers…";
      try {
        const { indexers, selected } = await request("indexers", null, run.signal);
        if (run.signal.aborted) return;
        choices.append(...indexers.map(({ id, name }) => {
          const label = h(`<label class="check"><input name="indexer" type="checkbox" value="${id}"> ${esc(name)}</label>`);
          label.querySelector("input").checked = !selected.length || selected.includes(id);
          return label;
        }));
        saveIndexers.disabled = allIndexers.disabled = !indexers.length;
        indexerStatus.textContent = indexers.length ? "" : "Enable an indexer in Prowlarr to search from Nimbus.";
      } catch (error) {
        if (!run.signal.aborted) indexerStatus.textContent = error.message;
      }
    }

    async function saveSelection(ids) {
      saveIndexers.disabled = allIndexers.disabled = true;
      try {
        const { selected } = await api("/api/prowlarr/indexers", { ids });
        choices.querySelectorAll("input").forEach((box) => { box.checked = !selected.length || selected.includes(Number(box.value)); });
        indexerStatus.textContent = selected.length ? "Default indexers saved." : "Using all enabled indexers.";
      } catch (error) {
        indexerStatus.textContent = error.message;
      } finally {
        saveIndexers.disabled = allIndexers.disabled = false;
      }
    }

    indexerForm.onsubmit = (event) => {
      event.preventDefault();
      const ids = new FormData(indexerForm).getAll("indexer").map(Number);
      if (!ids.length) { indexerStatus.textContent = "Select at least one indexer."; return; }
      saveSelection(ids);
    };
    allIndexers.onclick = () => saveSelection([]);

    function apply(config) {
      url.value = config.url || "http://localhost:9696";
      key.value = "";
      key.placeholder = config.configured ? "Saved · paste a new key to change" : "Prowlarr API key";
      clear.hidden = saved.hidden = !config.configured;
      indexerForm.hidden = !config.configured;
      if (config.configured) loadIndexers();
      else indexerLoad?.abort();
      card.querySelector(".prow-chip").innerHTML = config.configured ? `<span class="chip-ok">● connected</span>` : `<span class="chip-na">off</span>`;
    }

    function message(text, isError = false) {
      status.textContent = text;
      status.classList.toggle("err-text", isError);
    }

    async function save(payload) {
      submit.disabled = clear.disabled = true;
      message(payload.clear ? "Disconnecting…" : "Testing connection…");
      try {
        const config = await api("/api/prowlarr/config", payload);
        apply(config);
        message(config.configured ? "Connected. Search is available from any movie or show." : "Prowlarr disconnected.");
        if (!config.configured) url.focus();
      } catch (error) {
        message(error.message, true);
      } finally {
        submit.disabled = clear.disabled = false;
      }
    }

    form.onsubmit = (event) => { event.preventDefault(); save(Object.fromEntries(new FormData(form))); };
    clear.onclick = () => save({ clear: true });
    request("config").then(apply).catch((error) => {
      apply({});
      message(error.message, true);
    }).finally(() => { submit.disabled = false; });
    if (jump) requestAnimationFrame(() => {
      if (!card.isConnected) return;
      card.scrollIntoView({ block: "start" });
      url.focus({ preventScroll: true });
    });
  }

  // Settings → Downloads · minimum seeders: one number per server, applied by the server to every Prowlarr search.
  async function mountSeeders(body) {
    let cfg;
    try { cfg = await request("config"); } catch { return; }
    if (!cfg?.canAdmin || !body?.isConnected || body.querySelector(".prow-minseed")) return;
    const card = h(`<section class="set-card prow-minseed"><h3>Downloads · minimum seeders</h3>
      <p class="set-desc set-desc-p">Every Prowlarr search (title search, Get, the season finder and Complete the series) leaves out torrents with fewer seeders than this. 0 shows everything. Usenet results aren't affected.</p>
      <label class="field"><span>Minimum seeders</span><input type="number" name="minSeeders" min="0" step="1" inputmode="numeric" value="${Number(cfg.minSeeders ?? 1)}"></label></section>`);
    const input = card.querySelector("input");
    input.onchange = async () => {
      const v = input.value.trim() === "" ? NaN : Number(input.value);
      if (!Number.isInteger(v) || v < 0) { input.value = String(serverMin ?? 1); return; }
      try {
        const r = await fetch("/api/prowlarr/minseeders", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ value: v }) });
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(r.status === 404 ? "This needs the Rust core" : (j.error || "Couldn't save"));
        serverMin = j.minSeeders;
        if (typeof toast === "function") toast(`Searches now need at least ${j.minSeeders} seeder${j.minSeeders === 1 ? "" : "s"}`);
      } catch (e) { input.value = String(serverMin ?? 1); if (typeof toast === "function") toast(e.message); }
    };
    body.append(card);
  }

  return { open, onHost, mountSettings, mountSeeders, missingBanner, openFinder, missingInfo, matches, quality, cmpQ, shortOf, matchOf, missOf, rankRows, PRESETS, samePreset };
})();
