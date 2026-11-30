import Foundation

/// How subtitles look in the native player.
///
/// - `nimbus`: the user's Nimbus subtitle style (Settings → Subtitles on the web side, `STATE.prefs.subStyle`),
///   or — if they never changed it — clean white text with a soft shadow near the bottom, like Netflix. Applied to
///   embedded ASS tracks too (`sub-ass-override=force`), so a track's own yellow text / odd placement is replaced;
///   explicit sign positions inside the track are still honoured.
/// - `original`: embedded tracks keep their own fonts, colours and placement (best for heavily styled anime ASS).
enum SubtitleMode: String, CaseIterable {
    case nimbus, original

    static var current: SubtitleMode {
        get { SubtitleMode(rawValue: UserDefaults.standard.string(forKey: "subtitleMode") ?? "") ?? .nimbus }
        set { UserDefaults.standard.set(newValue.rawValue, forKey: "subtitleMode") }
    }

    var label: String { self == .nimbus ? "Nimbus" : "Original" }
}

/// The web player's subtitle style (same fields as `SUB_STYLE_DEFAULT` in static/app.js).
struct SubtitleStyle {
    var size = 100.0          // percent
    var color = "#ffffff"
    var font = "classic"
    var bold = false
    var bg = "none"           // none | box | full
    var bgOpacity = 55.0      // percent
    var edge = "shadow"       // none | shadow | outline | raised
    var raise = 0.0           // percent of the height to lift subtitles by

    /// Netflix-like default when the user never customised anything.
    static let netflix = SubtitleStyle()

    init() {}

    init(prefs: [String: Any]?) {
        guard let p = prefs else { return }
        func num(_ k: String) -> Double? { (p[k] as? NSNumber)?.doubleValue }
        size = num("size") ?? size
        color = (p["color"] as? String) ?? color
        font = (p["font"] as? String) ?? font
        bold = (p["bold"] as? Bool) ?? bold
        bg = (p["bg"] as? String) ?? bg
        bgOpacity = num("bgOpacity") ?? bgOpacity
        edge = (p["edge"] as? String) ?? edge
        raise = num("raise") ?? raise
    }

    var fontName: String {
        switch font {
        case "rounded": return "SF Pro Rounded"
        case "serif": return "Georgia"
        case "mono": return "Menlo"
        case "condensed": return "Arial Narrow"
        default: return "Helvetica Neue"
        }
    }

    /// "#rrggbb" → mpv's "#RRGGBB".
    private var mpvColor: String {
        let hex = color.trimmingCharacters(in: CharacterSet(charactersIn: "#"))
        return hex.count == 6 ? "#" + hex.uppercased() : "#FFFFFF"
    }

    /// mpv colours with alpha are "#AARRGGBB".
    private static func black(alpha: Double) -> String {
        String(format: "#%02X000000", Int((min(max(alpha, 0), 1) * 255).rounded()))
    }

    /// mpv properties for this style. Sizes are in mpv's "scaled pixels" (relative to a 720-line window), so they
    /// grow and shrink with the window like Netflix's.
    func mpvProperties(mode: SubtitleMode) -> [(String, String)] {
        var p: [(String, String)] = [
            ("sub-scale-by-window", "yes"),
            ("sub-use-margins", "yes"),          // may use black bars of letterboxed films, never reserved space
            ("sub-ass-override", mode == .nimbus ? "force" : "scale"),
            ("sub-ass-force-margins", "no"),
            ("sub-align-y", "bottom"),
            ("sub-margin-y", "34"),              // ≈ 5% of the height from the bottom edge, like Netflix
            ("sub-font", fontName),
            ("sub-font-size", String(format: "%.1f", 44 * size / 100)),
            ("sub-bold", bold ? "yes" : "no"),
            ("sub-color", mpvColor),
            ("sub-blur", "0"),
        ]
        if bg == "none" {
            p.append(("sub-border-style", "outline-and-shadow"))
            switch edge {
            case "none":
                p += [("sub-border-size", "0"), ("sub-shadow-offset", "0")]
            case "outline":
                p += [("sub-border-size", "2.6"), ("sub-border-color", "#FF000000"), ("sub-shadow-offset", "0")]
            case "raised":
                p += [("sub-border-size", "1"), ("sub-border-color", "#FF000000"),
                      ("sub-shadow-offset", "2.5"), ("sub-shadow-color", "#99000000")]
            default:     // soft shadow (Netflix)
                p += [("sub-border-size", "1.1"), ("sub-border-color", "#B3000000"),
                      ("sub-shadow-offset", "1.6"), ("sub-shadow-color", "#80000000")]
            }
        } else {
            p += [("sub-border-style", "background-box"),
                  ("sub-back-color", Self.black(alpha: bgOpacity / 100)),
                  ("sub-border-size", bg == "full" ? "6" : "3.5"),
                  ("sub-shadow-offset", "0")]
        }
        return p
    }
}
