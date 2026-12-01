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

  function matches(row, filter) {
    const title = row.title.replace(/_/g, ".");
    const lower = title.toLowerCase();
    const includes = filter.include.toLowerCase().trim().split(/\s+/).filter(Boolean);
    const excludes = filter.exclude.toLowerCase().trim().split(/\s+/).filter(Boolean);
    return Object.keys(tags).every((key) => !filter[key] || tags[key][filter[key]]?.test(title))
      && (!filter.remux || remux.test(title) === (filter.remux === "only"))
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

  function number(name, label, step = 1) {
    return `<label class="field"><span>${label}</span><input type="number" name="${name}" min="0" step="${step}" inputmode="decimal"></label>`;
  }

  async function request(path, params, signal) {
    const response = await fetch(`/api/prowlarr/${path}${params ? "?" + new URLSearchParams(params) : ""}`, { cache: "no-store", signal });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || "Prowlarr request failed.");
    return body;
  }

  function open(title, sourceButton) {
    const isShow = title.type === "show";
    const wrap = h(`<div class="review-wrap"><section class="review prow-sheet" role="dialog" aria-modal="true" aria-labelledby="prow-title">
      <button class="md-close" type="button" data-x aria-label="Close">${I.x}</button>
      <h2 id="prow-title">Search Prowlarr</h2>
      <p class="rv-sub">${esc(title.title)}${title.year ? ` · ${esc(title.year)}` : ""}</p>
      <button class="small-btn ghost prow-connect" type="button">Connection settings</button>
      <form class="prow-connection" autocomplete="off" hidden>
        <label class="field"><span>Prowlarr URL</span><input name="url" type="url" placeholder="http://localhost:9696" required></label>
        <label class="field"><span>API key from Prowlarr → Settings → General</span><input name="key" type="password" autocomplete="new-password"></label>
        <div class="prow-buttons"><button class="btn btn-accent" type="submit">Test &amp; save</button><button class="small-btn ghost" type="button" data-clear hidden>Disconnect</button></div>
        <p class="set-sub" data-connection-status role="status"></p>
      </form>
      <form class="prow-query" hidden>
        <label class="field prow-query-title"><span>Search title</span><input name="query" maxlength="210" required></label>
        ${isShow ? `${number("season", "Season")}${number("episode", "Episode")}` : ""}
        <button class="btn btn-accent" type="submit">Search</button>
      </form>
      <form class="prow-filters" hidden>
        <div class="prow-grid">
          ${select("resolution", "Resolution", Object.keys(tags.resolution))}
          ${select("source", "Source", Object.keys(tags.source))}
          ${select("codec", "Video codec", Object.keys(tags.codec))}
          ${select("range", "Dynamic range", Object.keys(tags.range))}
          ${select("audio", "Audio format", Object.keys(tags.audio))}
          ${select("channels", "Audio channels", Object.keys(tags.channels))}
          ${select("language", "Language tag", Object.keys(tags.language))}
          <label class="field"><span>Remux</span><select name="remux"><option value="">Include</option><option value="only">Only remux</option><option value="no">Exclude remux</option></select></label>
          ${select("indexer", "Indexer", [])}
          ${select("protocol", "Protocol", ["torrent", "usenet"])}
          ${number("minSize", "Minimum GB", 0.1)}
          ${number("maxSize", "Maximum GB", 0.1)}
          ${number("minSeeders", "Minimum seeders")}
          <label class="field"><span>Contains</span><input name="include" placeholder="e.g. IMAX"></label>
          <label class="field"><span>Excludes</span><input name="exclude" placeholder="e.g. CAM"></label>
          <label class="field"><span>Sort</span><select name="sort"><option value="seeds">Most seeders</option><option value="newest">Newest</option><option value="smallest">Smallest</option><option value="largest">Largest</option><option value="indexer">Indexer order</option></select></label>
        </div>
        <div class="prow-buttons"><button class="small-btn ghost" type="reset">Reset filters</button><span class="set-sub">Media and language tags come from release names.</span></div>
      </form>
      <p class="set-sub prow-status" role="status"></p>
      <div class="prow-results"></div>
      <button type="button" class="small-btn ghost prow-more" hidden>Show more results</button>
    </section></div>`);
    const close = wrap.querySelector("[data-x]");
    const connection = wrap.querySelector(".prow-connection");
    const connect = wrap.querySelector(".prow-connect");
    const clear = connection.querySelector("[data-clear]");
    const connectionStatus = connection.querySelector("[data-connection-status]");
    const query = wrap.querySelector(".prow-query");
    const filters = wrap.querySelector(".prow-filters");
    const status = wrap.querySelector(".prow-status");
    const list = wrap.querySelector(".prow-results");
    const more = wrap.querySelector(".prow-more");
    const searchField = query.elements.query;
    const attempted = new AbortController();
    let pending, items = [], limit = 50, searched = false, activeQuery = "";
    let edited = false;

    searchField.value = title.title || "";
    searchField.addEventListener("input", () => { edited = true; });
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
    document.body.append(wrap);
    requestAnimationFrame(() => wrap.classList.add("show"));
    close.focus();

    function render() {
      list.replaceChildren();
      more.hidden = true;
      if (!searched) return;
      const filter = Object.fromEntries(new FormData(filters));
      const order = {
        seeds: (a, b) => (b.seeders ?? -1) - (a.seeders ?? -1),
        newest: (a, b) => (Date.parse(b.date) || 0) - (Date.parse(a.date) || 0),
        smallest: (a, b) => (a.size ?? Infinity) - (b.size ?? Infinity),
        largest: (a, b) => (b.size ?? -1) - (a.size ?? -1),
      };
      const found = items.filter((row) => matches(row, filter));
      if (order[filter.sort]) found.sort(order[filter.sort]);
      more.hidden = found.length <= limit;
      status.textContent = items.length ? `${found.length} of ${items.length} results for “${activeQuery}”` : `No results for “${activeQuery}”. Try a shorter title or check your Prowlarr indexers.`;
      if (!found.length && items.length) status.textContent += ". Clear a filter to see more.";
      list.append(...found.slice(0, limit).map((row) => {
        const badges = ["resolution", "source", "codec"].flatMap((key) =>
          Object.entries(tags[key]).filter(([, rule]) => rule.test(row.title.replace(/_/g, "."))).map(([label]) => label));
        if (remux.test(row.title.replace(/_/g, "."))) badges.push("Remux");
        const details = [row.indexer, row.size != null ? fmtBytes(row.size) : null,
          row.seeders != null ? `${row.seeders} seeds` : null, row.leechers != null ? `${row.leechers} peers` : null,
          row.date && !Number.isNaN(Date.parse(row.date)) ? new Date(row.date).toLocaleDateString() : null].filter(Boolean);
        return h(`<article class="prow-result">
          <div><b>${esc(row.title)}</b><div class="prow-meta">${esc([...details, ...badges].join(" · "))}</div></div>
          <div class="prow-links">
            ${row.details ? `<a class="small-btn ghost" href="${esc(row.details)}" target="_blank" rel="noopener noreferrer">Details</a>` : ""}
            ${row.magnet ? `<a class="small-btn ghost" href="${esc(row.magnet)}" title="Open in your default torrent client">Open magnet</a>` : ""}
          </div>
        </article>`);
      }));
    }

    async function search() {
      const text = searchField.value.trim();
      const season = query.elements.season?.value;
      const episode = query.elements.episode?.value;
      if (!text || (episode && !season)) {
        status.textContent = text ? "Enter a season to search for a specific episode." : "Enter a title to search.";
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
      status.textContent = "Searching Prowlarr…";
      try {
        const answer = await request("search", { kind: isShow ? "show" : "movie", q: term }, run.signal);
        if (run.signal.aborted) return;
        activeQuery = term;
        items = answer.results;
        const indexer = filters.elements.indexer;
        const previous = indexer.value;
        indexer.replaceChildren(new Option("Any", ""), ...[...new Set(items.map((row) => row.indexer).filter(Boolean))].sort()
          .map((name) => new Option(name, name)));
        if ([...indexer.options].some((option) => option.value === previous)) indexer.value = previous;
        searched = true;
        limit = 50;
        render();
      } catch (error) {
        if (!run.signal.aborted) status.textContent = error.message;
      }
    }

    function setConnection(config) {
      connection.elements.url.value = config.url || "http://localhost:9696";
      connection.elements.key.value = "";
      connection.elements.key.placeholder = config.configured ? "Saved · leave blank to keep it" : "";
      clear.hidden = !config.configured;
      connect.hidden = !config.configured;
      connection.hidden = config.configured;
      query.hidden = filters.hidden = !config.configured;
      if (!config.configured) {
        pending?.abort();
        list.replaceChildren();
        status.textContent = "";
        more.hidden = true;
        searched = false;
      }
    }

    async function changeConnection(payload) {
      const submit = connection.querySelector("[type=submit]");
      submit.disabled = clear.disabled = true;
      connectionStatus.textContent = payload.clear ? "Disconnecting…" : "Testing connection…";
      try {
        const config = await api("/api/prowlarr/config", payload);
        if (attempted.signal.aborted) return;
        setConnection(config);
        connectionStatus.textContent = "";
        if (config.configured) { searchField.focus(); search(); }
        else connection.elements.url.focus();
      } catch (error) {
        connectionStatus.textContent = error.message;
      } finally {
        submit.disabled = clear.disabled = false;
      }
    }

    connect.onclick = () => { connection.hidden = !connection.hidden; if (!connection.hidden) connection.elements.url.focus(); };
    clear.onclick = () => changeConnection({ clear: true });
    connection.onsubmit = (event) => { event.preventDefault(); changeConnection(Object.fromEntries(new FormData(connection))); };
    query.onsubmit = (event) => { event.preventDefault(); search(); };
    filters.oninput = () => { limit = 50; render(); };
    filters.onreset = () => requestAnimationFrame(() => { limit = 50; render(); });
    more.onclick = () => { limit += 50; render(); };

    // Prefer the canonical TMDB name even when a local library entry has an edited display title.
    const canonical = title.tmdbId ? DETAILS_READY.get(`${title.type}:${title.tmdbId}`) : null;
    if (canonical?.title) searchField.value = canonical.title;
    const tmdb = title.tmdbId && !canonical ? catalogDetails(title.type, title.tmdbId) : Promise.resolve(canonical);
    request("config", null, attempted.signal).then(async (config) => {
      if (attempted.signal.aborted) return;
      setConnection(config);
      const details = await Promise.race([tmdb, new Promise((resolve) => setTimeout(resolve, 1200))]);
      if (attempted.signal.aborted || !wrap.isConnected) return;
      if (!edited && details?.title) searchField.value = details.title;
      if (config.configured && !pending) { searchField.focus(); search(); }
      if (!config.configured) connection.elements.url.focus();
    }).catch((error) => { if (!attempted.signal.aborted) status.textContent = error.message; });
  }

  return { open };
})();
