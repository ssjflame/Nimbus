import Foundation

/// Human names and menu ordering for audio/subtitle tracks (pure functions — no mpv, no UI).
///
/// Worked examples (what the menus show):
///   lang "es-419", title "Latin American"        → "Spanish (Latin America)"
///   lang "spa",    title "European"              → "Spanish (Spain)"
///   lang "pt-BR",  title "Brazilian"             → "Portuguese (Brazil)"
///   lang "nb"                                    → "Norwegian Bokmål"
///   lang "zh-Hans" / title "Simplified"          → "Chinese (Simplified)"
///   lang "eng", forced                           → "English (Forced)"
///   lang "eng", title "English [SDH]"            → "English (SDH)"
///   lang nil,   title "Signs & Songs"            → "Signs & Songs"
enum TrackNaming {
    private static let en = Locale(identifier: "en")

    private static let threeToTwo: [String: String] = [
        "eng": "en", "jpn": "ja", "kor": "ko", "zho": "zh", "chi": "zh", "fra": "fr", "fre": "fr", "deu": "de",
        "ger": "de", "spa": "es", "ita": "it", "por": "pt", "rus": "ru", "hin": "hi", "ara": "ar", "nld": "nl",
        "dut": "nl", "swe": "sv", "nor": "no", "nob": "nb", "nno": "nn", "dan": "da", "fin": "fi", "pol": "pl",
        "tur": "tr", "tha": "th", "ind": "id", "vie": "vi", "heb": "he", "ell": "el", "gre": "el", "ces": "cs",
        "cze": "cs", "hun": "hu", "ron": "ro", "rum": "ro", "ukr": "uk", "tam": "ta", "tel": "te", "msa": "ms",
        "may": "ms", "tgl": "tl", "fil": "fil", "fas": "fa", "per": "fa", "ben": "bn", "hrv": "hr", "srp": "sr",
        "slk": "sk", "slo": "sk", "slv": "sl", "bul": "bg", "cat": "ca", "eus": "eu", "baq": "eu", "glg": "gl",
        "isl": "is", "ice": "is", "lit": "lt", "lav": "lv", "est": "et", "urd": "ur", "yue": "yue",
    ]

    /// Base language as ISO 639-2 ("es-419" → "spa", "pt-BR" → "por", "nb" → "nor"); "" when unknown.
    static func baseCode(_ lang: String?) -> String {
        guard var raw = lang?.trimmingCharacters(in: .whitespaces), !raw.isEmpty else { return "" }
        raw = raw.replacingOccurrences(of: "_", with: "-")
        let first = String(raw.split(separator: "-").first ?? Substring(raw))
        return LangCode.norm(first)
    }

    /// "Spanish (Latin America)", "English (Forced)", … (nil only when there's nothing to go on).
    static func displayName(lang: String?, title: String?, forced: Bool = false, sdh: Bool = false) -> String? {
        let t = (title ?? "").lowercased()
        var name: String?
        var region: String?
        if let raw = lang?.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: "_", with: "-"),
           !raw.isEmpty, !["und", "unk", "mul", "zxx"].contains(raw.lowercased()) {
            let parts = raw.split(separator: "-").map(String.init)
            let base = parts[0].lowercased()
            let two = base.count == 3 ? (threeToTwo[base] ?? base) : base
            name = en.localizedString(forLanguageCode: two) ?? en.localizedString(forLanguageCode: base)
            if parts.count > 1 {
                let sub = parts[1]
                if sub.count == 4 {                      // script: zh-Hans / zh-Hant / sr-Latn
                    region = sub.lowercased() == "hans" ? "Simplified" : sub.lowercased() == "hant" ? "Traditional"
                        : en.localizedString(forScriptCode: sub)
                } else {                                 // region: es-419 / pt-BR / es-ES / fr-CA
                    region = sub == "419" ? "Latin America" : en.localizedString(forRegionCode: sub.uppercased())
                }
            }
        }
        // Variant hints from the track title when the language code has no region.
        if region == nil {
            let base = baseCode(lang)
            if t.contains("latin") || t.contains("latam") || t.contains("lat.am") { region = "Latin America" }
            else if t.contains("brazil") || t.contains("brasil") { region = "Brazil" }
            else if t.contains("castil") || t.contains("spain") || t.contains("españa") { region = "Spain" }
            else if t.contains("portugal") { region = "Portugal" }
            else if t.contains("european") { region = base == "por" ? "Portugal" : base == "spa" ? "Spain" : nil }
            else if t.contains("simplified") || t.contains("chs") || t.contains("简") { region = "Simplified" }
            else if t.contains("traditional") || t.contains("cht") || t.contains("繁") { region = "Traditional" }
            else if t.contains("cantonese") { region = "Cantonese" }
            else if t.contains("canad") { region = "Canada" }
            else if t.contains("mexic") { region = "Mexico" }
        }
        if name == nil, let title, !title.trimmingCharacters(in: .whitespaces).isEmpty {
            name = title.trimmingCharacters(in: .whitespaces)
            region = nil
        }
        guard var out = name else { return nil }
        var tags: [String] = []
        if let region, !region.isEmpty { tags.append(region) }
        if forced { tags.append("Forced") }
        if sdh { tags.append("SDH") }
        if !tags.isEmpty { out += " (" + tags.joined(separator: ", ") + ")" }
        return out
    }

    /// True for hearing-impaired subtitles ("SDH", "CC", "Hearing Impaired").
    static func isSDH(title: String?, flag: String? = nil) -> Bool {
        if flag == "yes" { return true }
        let t = " " + (title ?? "").lowercased().replacingOccurrences(of: "[", with: " ")
            .replacingOccurrences(of: "]", with: " ").replacingOccurrences(of: "(", with: " ")
            .replacingOccurrences(of: ")", with: " ") + " "
        return t.contains(" sdh ") || t.contains(" cc ") || t.contains("hearing")
    }

    /// The part of a track title worth showing under the name, i.e. not just the language/variant again.
    static func leftoverTitle(_ title: String?, displayName: String) -> String? {
        guard let title = title?.trimmingCharacters(in: .whitespaces), !title.isEmpty else { return nil }
        let words = ["latin american", "latin america", "latam", "brazilian", "european", "castilian", "forced",
                     "sdh", "cc", "full", "simplified", "traditional", "subtitles", "subs"]
        var rest = title.lowercased()
        for w in words { rest = rest.replacingOccurrences(of: w, with: "") }
        for w in displayName.lowercased().split(whereSeparator: { !$0.isLetter }) { rest = rest.replacingOccurrences(of: String(w), with: "") }
        let meaningful = rest.unicodeScalars.contains { CharacterSet.letters.contains($0) }
        return meaningful && title.lowercased() != displayName.lowercased() ? title : nil
    }
}

/// How a track menu is laid out: your languages first, the rest tucked away.
struct TrackGroups: Equatable {
    var top: [MediaTrack]
    var other: [MediaTrack]
}

enum TrackOrdering {
    /// Subtitles: preferred language(s) first (full → SDH → forced → commentary), then Nimbus downloads,
    /// then everything else alphabetically.
    static func subtitles(_ tracks: [MediaTrack], preferred: [String]) -> TrackGroups {
        let prefs = preferred.map(LangCode.norm).filter { !$0.isEmpty }
        func rank(_ t: MediaTrack) -> Int { t.isCommentary ? 3 : t.forced ? 2 : t.sdh ? 1 : 0 }
        var top: [MediaTrack] = []
        for p in prefs {
            top += tracks.filter { TrackNaming.baseCode($0.lang) == p && !top.contains($0) }
                .enumerated().sorted { (rank($0.element), $0.offset) < (rank($1.element), $1.offset) }.map(\.element)
        }
        top += tracks.filter { $0.external && !top.contains($0) }
        let other = tracks.filter { !top.contains($0) }.sorted(by: byName)
        return TrackGroups(top: top, other: other)
    }

    /// Audio: preferred language(s) in order (non-commentary first), then the rest alphabetically.
    static func audio(_ tracks: [MediaTrack], preferred: [String]) -> TrackGroups {
        let prefs = preferred.map(LangCode.norm).filter { !$0.isEmpty }
        var top: [MediaTrack] = []
        for p in prefs {
            let hits = tracks.filter { TrackNaming.baseCode($0.lang) == p && !top.contains($0) }
            top += hits.filter { !$0.isCommentary } + hits.filter(\.isCommentary)
        }
        let other = tracks.filter { !top.contains($0) }.sorted(by: byName)
        return TrackGroups(top: top, other: other)
    }

    /// Keeps the "Other languages" fold only when it's worth it (a handful of extra tracks are shown inline).
    static func shouldFold(_ groups: TrackGroups) -> Bool { groups.other.count > 3 && !groups.top.isEmpty }

    private static func byName(_ a: MediaTrack, _ b: MediaTrack) -> Bool {
        let r = a.label.localizedCaseInsensitiveCompare(b.label)
        return r == .orderedSame ? a.id < b.id : r == .orderedAscending
    }

    /// Search filter for long menus.
    static func filter(_ tracks: [MediaTrack], query: String) -> [MediaTrack] {
        let q = query.trimmingCharacters(in: .whitespaces).lowercased()
        guard !q.isEmpty else { return tracks }
        return tracks.filter { $0.label.lowercased().contains(q) || $0.detail.lowercased().contains(q) || ($0.lang ?? "").lowercased().hasPrefix(q) }
    }
}
