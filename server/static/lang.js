/* Nimbus — audio language preferences (web player + native app bridge).
 *
 * Profile prefs (STATE.prefs, synced to the server like the rest of the profile):
 *   audioLangOrder: ["orig", "jpn", "eng"]   preferred audio languages, first match wins ("orig" = the title's
 *                                            original language)
 *   animeOriginal:  true                      Japanese and Korean titles prefer their original audio
 *   perShowAudio:   { "<showKey>": "jpn" }    the language you last picked for that show (series memory)
 *   autoSubsForForeignAudio: true             turn on subtitles in your language when the audio isn't in it
 *   subLang:        "eng"                     your subtitle language (English by default)
 * Language codes are ISO 639-2 ("jpn", "eng") — what ffprobe/mpv report for MKV tracks; 2-letter codes are mapped.
 */
(function () {
  "use strict";
  const TWO_TO_THREE = {
    en: "eng", ja: "jpn", ko: "kor", zh: "zho", fr: "fra", de: "deu", es: "spa", it: "ita", pt: "por", ru: "rus",
    hi: "hin", ar: "ara", nl: "nld", sv: "swe", no: "nor", nb: "nor", da: "dan", fi: "fin", pl: "pol", tr: "tur",
    th: "tha", id: "ind", vi: "vie", he: "heb", el: "ell", cs: "ces", hu: "hun", ro: "ron", uk: "ukr", ta: "tam",
    te: "tel", ms: "msa", tl: "tgl", fa: "fas", bn: "ben",
  };
  // bibliographic ISO 639-2/B variants used in some files → terminology codes
  const B_TO_T = { chi: "zho", fre: "fra", ger: "deu", dut: "nld", gre: "ell", cze: "ces", rum: "ron", per: "fas", may: "msa" };
  const NAMES = {
    eng: "English", jpn: "Japanese", kor: "Korean", zho: "Chinese", fra: "French", deu: "German", spa: "Spanish",
    ita: "Italian", por: "Portuguese", rus: "Russian", hin: "Hindi", ara: "Arabic", nld: "Dutch", swe: "Swedish",
    nor: "Norwegian", dan: "Danish", fin: "Finnish", pol: "Polish", tur: "Turkish", tha: "Thai", ind: "Indonesian",
    vie: "Vietnamese", heb: "Hebrew", ell: "Greek", ces: "Czech", hun: "Hungarian", ron: "Romanian", ukr: "Ukrainian",
    tam: "Tamil", tel: "Telugu", msa: "Malay", tgl: "Tagalog", fas: "Persian", ben: "Bengali",
  };
  const NAME_TO_CODE = Object.fromEntries(Object.entries(NAMES).map(([c, n]) => [n.toLowerCase(), c]));

  function norm(code) {
    const k = String(code || "").trim().toLowerCase().replace(/^([a-z]{2,3})[-_].*$/, "$1");
    if (!k || k === "und" || k === "unk" || k === "mul" || k === "zxx") return "";
    if (k.length === 2) return TWO_TO_THREE[k] || k;
    if (B_TO_T[k]) return B_TO_T[k];
    if (NAME_TO_CODE[k]) return NAME_TO_CODE[k];      // "Japanese" (details' originalLanguage is a display name)
    return k.length === 3 ? k : (NAME_TO_CODE[k.split(/[ (]/)[0]] || k);
  }
  const name = (code) => NAMES[norm(code)] || (code ? String(code).toUpperCase() : "");

  function prefs() {
    const p = (typeof STATE !== "undefined" && STATE && STATE.prefs) || {};
    const subLang = norm(p.subLang);
    return {
      order: Array.isArray(p.audioLangOrder) && p.audioLangOrder.length ? p.audioLangOrder.map((x) => (x === "orig" ? "orig" : norm(x))).filter(Boolean) : ["orig"],
      animeOriginal: p.animeOriginal !== false,
      perShow: (p.perShowAudio && typeof p.perShowAudio === "object") ? p.perShowAudio : {},
      autoSubs: p.autoSubsForForeignAudio !== false,
      subLang: subLang || "eng",
    };
  }
  function savePrefs(patch) {
    try {
      STATE.prefs = { ...(STATE.prefs || {}), ...patch };
      if (typeof queueState === "function") queueState({ prefs: patch });
    } catch (e) { console.warn("[Nimbus] couldn't save audio prefs", e); }
  }

  function showKey(t) {
    if (!t) return "";
    if (t.type !== "show") return "";
    return t.tmdbId ? "tv:" + t.tmdbId : "lib:" + t.id;
  }

  /** Original language + anime flag from what's cached (details are loaded when the modal opens before Play). */
  function originInfo(t) {
    let lang = norm(t && (t.originalLanguage || t.original_language));
    let genres = (t && t.genres) || [];
    try {
      if (t && t.tmdbId && typeof DETAILS_READY !== "undefined") {
        const d = DETAILS_READY.get(`${t.type === "show" ? "tv" : "movie"}:${t.tmdbId}`);
        if (d) { lang = lang || norm(d.originalLanguage || d.original_language); if (!genres.length) genres = d.genres || []; }
      }
    } catch (e) {}
    const gs = genres.map((g) => String(typeof g === "string" ? g : g && g.name || "").toLowerCase());
    if (!lang && gs.includes("anime")) lang = "jpn";
    return { lang };
  }

  /** Home and continue-watching can open the player before the title details are cached. */
  async function loadOrigin(t) {
    if (!t?.tmdbId || originInfo(t).lang || typeof catalogDetails !== "function") return;
    let timer;
    try {
      await Promise.race([
        catalogDetails(t.type === "show" ? "tv" : "movie", t.tmdbId),
        new Promise((resolve) => { timer = setTimeout(resolve, 1500); }),
      ]);
    } finally { clearTimeout(timer); }
  }

  /** Ordered list of audio language codes to try for this title. */
  function wanted(t) {
    const p = prefs(), info = originInfo(t), out = [];
    const push = (c) => { c = c === "orig" ? info.lang : norm(c); if (c && !out.includes(c)) out.push(c); };
    const sk = showKey(t);
    if (sk && p.perShow[sk]) push(p.perShow[sk]);
    if (p.animeOriginal && ["jpn", "kor"].includes(info.lang)) push("orig");
    p.order.forEach(push);
    return out;
  }

  /** Picks the best track: tracks = [{index|id, lang, title, codec}] → that track's key, or null to keep the default. */
  function pick(tracks, langs, keyOf) {
    if (!tracks || tracks.length < 2) return null;
    const isComm = (a) => /commentary|director/i.test(a.title || a.label || "");
    for (const l of langs) {
      const hits = tracks.filter((a) => norm(a.lang) === l);
      const best = hits.find((a) => !isComm(a)) || hits[0];
      if (best) return keyOf(best);
    }
    return null;
  }

  function rememberShow(t, lang) {
    const sk = showKey(t), l = norm(lang);
    if (!sk || !l) return;
    const map = { ...prefs().perShow, [sk]: l };
    const keys = Object.keys(map);
    if (keys.length > 400) keys.slice(0, keys.length - 400).forEach((k) => delete map[k]);   // keep it small
    savePrefs({ perShowAudio: map });
  }

  /** Track label: "Japanese · Dolby TrueHD 7.1" (+ "· Commentary"). */
  function trackLabel(a) {
    const lang = name(a.lang);
    // server labels look like "Japanese · 5.1 · English Dub" — rebuild as "Japanese · Dolby Digital 5.1 · English Dub"
    const parts = String(a.label || "").split(" · ").map((x) => x.trim()).filter(Boolean);
    const isCh = (x) => /^(mono|stereo|\d\.\d|\d+ ?ch)$/i.test(x);
    const ch = parts.find(isCh) || "";
    const extra = parts.filter((x) => !isCh(x) && x.toLowerCase() !== lang.toLowerCase() && x.toLowerCase() !== String(a.lang || "").toLowerCase());
    let codec = "";
    try { codec = typeof codecName === "function" ? codecName(a.codec, a.profile) : ""; } catch (e) {}
    codec = codec || (a.codec ? String(a.codec).toUpperCase() : "");
    const fmt = [codec, ch].filter(Boolean).join(" ");
    const out = [lang, fmt, ...extra].filter(Boolean);
    if (/commentary/i.test(a.title || "") && !out.some((x) => /commentary/i.test(x))) out.push("Commentary");
    return out.join(" · ") || a.label || "Audio";
  }

  /** What the native app needs (sent in the bridge "play" request). */
  function bridgePrefs(t) {
    const p = prefs();
    return { langs: wanted(t), showKey: showKey(t), subLang: p.subLang, autoSubs: p.autoSubs };
  }

  // ---- Settings → Playback (profile prefs) --------------------------------------------------------------
  const CHOICES = [["orig", "Original language"], ["jpn", "Japanese"], ["eng", "English"], ["kor", "Korean"], ["spa", "Spanish"],
    ["fra", "French"], ["deu", "German"], ["ita", "Italian"], ["por", "Portuguese"], ["zho", "Chinese"], ["hin", "Hindi"]];
  function mountPlayback(body) {
    if (!body || body.querySelector(".nl-audio")) return;
    const sec = document.createElement("section");
    sec.className = "nl-audio set-card";
    body.prepend(sec);
    const draw = () => {
      const p = prefs();
      sec.innerHTML = `
        <h3>Playback · audio language</h3>
        <p class="nl-help">Preferred audio, in order — the first language a file has plays. Switch any time from the player.</p>
        <div class="nl-chips">${CHOICES.map(([c, n]) => { const i = p.order.indexOf(c); return `<button type="button" class="${i >= 0 ? "on" : ""}" data-l="${c}">${i >= 0 ? `<b>${i + 1}</b>` : ""}${n}</button>`; }).join("")}</div>
        <label class="nl-row"><input type="checkbox" data-k="animeOriginal" ${p.animeOriginal ? "checked" : ""}> <span><b>Original audio for Japanese and Korean titles</b><small>Includes anime and K-dramas, even if English is higher in your list</small></span></label>
        <label class="nl-row"><input type="checkbox" data-k="autoSubsForForeignAudio" ${p.autoSubs ? "checked" : ""}> <span><b>Subtitles for other languages</b><small>Turn on ${name(p.subLang)} subtitles automatically when the audio isn't ${name(p.subLang)}</small></span></label>
        ${Object.keys(p.perShow).length ? `<button type="button" class="btn btn-grey nl-reset">Forget per-show choices (${Object.keys(p.perShow).length})</button>` : ""}`;
    };
    draw();
    sec.onclick = (e) => {
      const b = e.target.closest("[data-l]");
      if (b) {
        const order = prefs().order.slice(), c = b.dataset.l, i = order.indexOf(c);
        if (i >= 0) { if (order.length > 1) order.splice(i, 1); } else order.push(c);
        savePrefs({ audioLangOrder: order }); draw(); return;
      }
      if (e.target.closest(".nl-reset")) { savePrefs({ perShowAudio: {} }); draw(); }
    };
    sec.onchange = (e) => {
      const k = e.target.dataset.k; if (!k) return;
      savePrefs({ [k]: !!e.target.checked });
    };
  }

  window.NimbusLang = { norm, name, prefs, savePrefs, showKey, originInfo, loadOrigin, wanted, pick, rememberShow, trackLabel, bridgePrefs, mountPlayback };
})();
