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
    ///
    /// Placement is NOT done here and never with `sub-pos` (see `SubtitlePlacement`): `sub-pos` stays at 100 and the
    /// distance from the bottom of the picture is `sub-margin-y`, recomputed whenever the window, video or control
    /// bar changes. `sub-ass-override` is chosen per track by `SubtitlePlacement.assOverride`.
    func mpvProperties(mode: SubtitleMode) -> [(String, String)] {
        var p: [(String, String)] = [
            ("sub-scale-by-window", "yes"),
            ("sub-use-margins", "no"),           // lay subtitles out in the VIDEO rect, never in letterbox bars
            ("sub-ass-force-margins", "no"),
            ("sub-pos", "100"),
            ("sub-align-y", "bottom"),
            ("sub-ass-override", mode == .nimbus ? "force" : "scale"),   // refined per track once it's known
            ("sub-ass-use-video-data", mode == .nimbus ? "none" : "all"),  // ditto (see SubtitlePlacement.trackOptions)
            ("sub-margin-y", String(SubtitlePlacement.defaultMarginUnits)),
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

/// Pure maths for where subtitles sit — no mpv, no AppKit, so it can be checked by hand (or with `swift` on Linux).
///
/// mpv units: `sub-margin-y` is in "scaled pixels": with `sub-scale-by-window=yes` one unit = window height / 720.
/// (That is why the old code went wrong: it moved subtitles with `sub-pos`, a percentage of the whole window, by
/// 100 − raise − (control bar / window height × 100) — on top of a fixed 34-unit margin and with `sub-use-margins=yes`,
/// so a "raise" saved by the web player (a percentage meant for its own overlay) plus the control-bar shift stacked
/// up and pushed dialogue to ~65–80 % of the height.)
///
/// Worked example — MacBook Pro window 1512 × 945 pt (Retina 2×, but everything here is in points), 1920 × 1080 film:
///   video aspect 16:9 → video height = 1512 / 1.7778 = 850.5 pt, letterbox bars 47.25 pt top and bottom.
///   pt per unit = 945 / 720 = 1.3125.
///   base: 6.5 % of the video height = 55.3 pt above the picture's bottom edge → 55.3 / 1.3125 = 42 units.
///     → bottom of the text at 945 − 47.25 − 55.3 = 842 pt from the top = 89 % of the window / 93.5 % of the picture.
///   controls showing (bar 100 pt tall from the window bottom): it overlaps the picture by 100 − 47.25 = 52.75 pt
///     → +40 units → total 82 units = 108 pt above the picture's bottom = text bottom at 84 % of the window.
///   With a 16:10 film filling the window there are no bars: base = 0.065 × 945 = 61 pt = 47 units; controls +76 units.
enum SubtitlePlacement {
    /// Netflix-ish: bottom of the dialogue ≈ 6.5 % of the picture height above the bottom of the picture.
    static let baseFraction = 0.065
    /// Fallback before the window/video size is known (≈ 6.5 % of a 720-line canvas).
    static let defaultMarginUnits = 47
    /// Height of the player's bottom control bar (scrubber + buttons + padding), in points.
    static let controlBarPoints = 100.0

    /// Height of the visible picture and of the letterbox bar under it, in points.
    static func videoRect(windowWidth w: Double, windowHeight h: Double, videoAspect: Double?) -> (height: Double, bottomBar: Double) {
        guard w > 0, h > 0 else { return (h, 0) }
        guard let a = videoAspect, a > 0.1 else { return (h, 0) }
        if w / h > a { return (h, 0) }            // pillarboxed (bars left/right) or exact fit
        let vh = w / a
        return (vh, max(0, (h - vh) / 2))
    }

    /// The native player's own "Position" slider (Subtitles tab): 0 = default height, 20 = 20 % of the picture
    /// height higher. Global, not per title.
    static let maxUserRaisePercent = 20.0
    /// …and down to 10 % lower (for tracks that sit too high; text never goes below ~1.4 % of the window).
    static let minUserRaisePercent = -10.0

    /// `sub-margin-y` in mpv scaled units.
    /// - raisePercent: the web player's "Position" slider. Only small nudges (≤ 5 % of the picture) are honoured —
    ///   bigger values were made for the browser overlay and put dialogue mid-screen in the native player.
    /// - userRaisePercent: the native player's Position slider, 0–20 % of the picture height above the default.
    ///
    /// Example: 1440 × 900 pt window, 16:9 episode, controls hidden, slider at 10 %:
    ///   picture 1440 × 810 (bars 45 pt), unit = 900 / 720 = 1.25 pt;
    ///   6.5 % × 810 = 52.7 pt + 10 % × 810 = 81 pt → 133.7 pt = 107 units above the picture's bottom edge.
    static func marginY(windowWidth w: Double, windowHeight h: Double, videoAspect: Double?,
                        controlsVisible: Bool, controlBar: Double = controlBarPoints, raisePercent: Double = 0,
                        userRaisePercent: Double = 0) -> Int {
        guard w > 0, h > 0 else { return defaultMarginUnits }
        let unit = h / 720                                   // points per scaled unit
        let video = videoRect(windowWidth: w, windowHeight: h, videoAspect: videoAspect)
        var points = baseFraction * video.height
        points += min(max(raisePercent, 0), 5) / 100 * video.height
        points += min(max(userRaisePercent, minUserRaisePercent), maxUserRaisePercent) / 100 * video.height
        if controlsVisible { points += max(0, controlBar - video.bottomBar) }
        let units = points / unit
        return Int(min(max(units, 10), 0.45 * 720).rounded())
    }

    /// How mpv treats styling inside a subtitle track.
    /// - Nimbus style: plain text tracks (SRT/WebVTT/mov_text) and ASS dialogue tracks get `force` — our font,
    ///   colour and margin win, so the Position slider moves them (with `scale`, an ASS track keeps its own MarginV
    ///   and `sub-margin-y` is ignored: that's why a yellow South Park track sat high and the slider did nothing).
    ///   Only tracks titled as typesetting (signs/songs/karaoke) keep `scale`. "Full" is NOT typesetting: it is how
    ///   most releases name the complete English dialogue track (vs "Forced").
    /// - Original: always `scale` (track's own look, positions scaled to the window).
    static func assOverride(mode: SubtitleMode, codec: String, title: String?) -> String {
        guard mode == .nimbus else { return "scale" }
        let c = codec.lowercased()
        let isASS = c == "ass" || c == "ssa"
        if !isASS { return "force" }
        let t = (title ?? "").lowercased()
        let typeset = ["sign", "song", "karaoke", "typeset"].contains { t.contains($0) }
        return typeset ? "scale" : "force"
    }

    /// Picture-based subtitles (Blu-ray PGS, DVD VobSub, DVB): mpv can't restyle them or use `sub-margin-y`;
    /// they're moved with `sub-pos` instead (see `bitmapSubPos`).
    static func isBitmap(codec: String) -> Bool {
        ["hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "dvdsub", "dvb_subtitle", "dvbsub", "xsub"].contains(codec.lowercased())
    }

    /// Per-track mpv options, applied whenever a track is picked (by us or by mpv).
    /// - `sub-ass-override`: see `assOverride`.
    /// - `sub-ass-use-video-data`: `none` for tracks drawn in our style. With `all` libass is told the video's
    ///   storage size and pixel aspect; with the display-only bar crop (`video-crop`) those describe the UNcropped
    ///   frame, so libass "corrects" for an aspect that isn't on screen — text is stretched sideways and its centre
    ///   drifts right (Street Fighter: lines centred ~6 % right of the screen centre). Our own style doesn't need
    ///   video data (square screen pixels, sizes from `sub-scale-by-window`), so turning it off keeps dialogue centred.
    ///   Tracks keeping their own look (`scale`) keep `all` so typeset signs still line up with the picture.
    /// - `sub-pos`: 100 (placement is `sub-margin-y`), except picture subtitles — see `bitmapSubPos`.
    static func trackOptions(mode: SubtitleMode, codec: String, title: String?, bitmapSubPos: Double) -> [(String, String)] {
        let override = assOverride(mode: mode, codec: codec, title: title)
        return [
            ("sub-ass-override", override),
            ("sub-ass-use-video-data", override == "force" ? "none" : "all"),
            ("sub-pos", isBitmap(codec: codec) ? String(format: "%.1f", bitmapSubPos) : "100"),
        ]
    }

    /// `sub-pos` for picture subtitles: 100 = where the disc put them; every point is 1 % of the picture height
    /// (mpv shifts image subtitles by (100 − sub-pos) % of the video height, keeping them on screen).
    /// The Position slider moves them like text (positive = higher, negative = lower), and they hop above the
    /// control bar while it's showing.
    static func bitmapSubPos(windowWidth w: Double, windowHeight h: Double, videoAspect: Double?,
                             controlsVisible: Bool, controlBar: Double = controlBarPoints, userRaisePercent: Double) -> Double {
        var pos = 100 - min(max(userRaisePercent, minUserRaisePercent), maxUserRaisePercent)
        if controlsVisible, w > 0, h > 0 {
            let video = videoRect(windowWidth: w, windowHeight: h, videoAspect: videoAspect)
            if video.height > 0 { pos -= max(0, controlBar - video.bottomBar) / video.height * 100 }
        }
        return min(max(pos, 0), 150)
    }
}
