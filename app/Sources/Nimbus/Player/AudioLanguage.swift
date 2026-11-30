import Foundation

/// Audio-language preferences sent by the web page in the bridge "play" request (`audioPrefs`, see lang.js).
struct AudioPrefs: Equatable {
    /// Languages to try, in order (ISO 639-2, e.g. ["jpn", "eng"]); already includes the per-show memory and the
    /// "original language for anime" rule, worked out by the page.
    var langs: [String] = []
    /// Series key ("tv:<tmdbId>" / "lib:<id>"), empty for films — where a manual pick is remembered.
    var showKey: String = ""
    /// Your subtitle language ("eng").
    var subLang: String = "eng"
    /// Turn on subtitles in `subLang` when the audio is in another language.
    var autoSubs: Bool = true

    init() {}

    init(_ raw: [String: Any]?) {
        guard let raw else { return }
        langs = ((raw["langs"] as? [Any]) ?? []).compactMap { ($0 as? String).map(LangCode.norm) }.filter { !$0.isEmpty }
        showKey = (raw["showKey"] as? String) ?? ""
        let s = LangCode.norm((raw["subLang"] as? String) ?? "eng")
        subLang = s.isEmpty ? "eng" : s
        autoSubs = (raw["autoSubs"] as? Bool) ?? true
    }
}

/// Language-code helpers: MKV/mpv report ISO 639-2 ("jpn"), some files use 639-1 ("ja") or 639-2/B ("chi").
enum LangCode {
    private static let twoToThree: [String: String] = [
        "en": "eng", "ja": "jpn", "ko": "kor", "zh": "zho", "fr": "fra", "de": "deu", "es": "spa", "it": "ita",
        "pt": "por", "ru": "rus", "hi": "hin", "ar": "ara", "nl": "nld", "sv": "swe", "no": "nor", "nb": "nor",
        "da": "dan", "fi": "fin", "pl": "pol", "tr": "tur", "th": "tha", "id": "ind", "vi": "vie", "he": "heb",
        "el": "ell", "cs": "ces", "hu": "hun", "ro": "ron", "uk": "ukr", "ta": "tam", "te": "tel", "ms": "msa",
        "tl": "tgl", "fa": "fas", "bn": "ben",
    ]
    private static let bibliographic: [String: String] = [
        "chi": "zho", "fre": "fra", "ger": "deu", "dut": "nld", "gre": "ell", "cze": "ces", "rum": "ron",
        "per": "fas", "may": "msa",
    ]

    /// "ja" / "JPN" / "jpn" → "jpn"; "und"/empty → "".
    static func norm(_ code: String) -> String {
        var k = code.trimmingCharacters(in: .whitespaces).lowercased()
        // "es-419" / "pt_BR" / "zh-Hans" → base language only
        if let base = k.split(whereSeparator: { $0 == "-" || $0 == "_" }).first, base.count < k.count { k = String(base) }
        if k.isEmpty || ["und", "unk", "mul", "zxx"].contains(k) { return "" }
        if k.count == 2 { return twoToThree[k] ?? k }
        if let t = bibliographic[k] { return t }
        return k
    }

    /// Picks the audio track to play: the first preferred language the file has (skipping commentary tracks).
    /// Returns nil when nothing matches (keep the file's default) or there's only one track.
    static func pickAudio(_ tracks: [MediaTrack], langs: [String]) -> MediaTrack? {
        guard tracks.count > 1 else { return nil }
        for l in langs {
            let hits = tracks.filter { norm($0.lang ?? "") == l }
            if let best = hits.first(where: { !$0.isCommentary }) ?? hits.first { return best }
        }
        return nil
    }
}
