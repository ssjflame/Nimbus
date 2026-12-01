import Foundation

/// How subtitles look in the native player ("Subtitle style" in the Subtitles tab).
///
/// - `original` ("File's own", default): styled ASS tracks keep their own font, colour and outline (South Park's
///   yellow), but the dialogue's height follows Nimbus placement and the Position slider (see `ASSHeader`).
///   Plain text tracks (SRT/WebVTT) have no look of their own and use the Nimbus style either way.
/// - `nimbus`: the user's Nimbus subtitle style everywhere (`sub-ass-override=force`); signs placed with
///   explicit positions inside the track are still honoured.
enum SubtitleMode: String, CaseIterable {
    case original, nimbus

    /// New key: "File's own" is the new default even for people who had the old "Nimbus" default stored.
    private static let key = "subtitleStyleMode"

    static var current: SubtitleMode {
        get { SubtitleMode(rawValue: UserDefaults.standard.string(forKey: key) ?? "") ?? .original }
        set { UserDefaults.standard.set(newValue.rawValue, forKey: key) }
    }

    var label: String { self == .nimbus ? "Nimbus" : "File's own" }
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
            ("sub-ass-use-video-data", "none"),  // ditto (see SubtitlePlacement.trackOptions)
            ("sub-ass-style-overrides", ""),     // set per ASS track in File's own mode (see ASSHeader)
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
    /// Lowest `sub-pos` we ever send (0 would be the top of the screen).
    static let minSubPos = 65.0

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

    static func isASS(codec: String) -> Bool { ["ass", "ssa"].contains(codec.lowercased()) }

    /// Tracks titled as typesetting (signs & songs) are never re-placed: their lines belong where the file puts them.
    static func isTypesetTitle(_ title: String?) -> Bool {
        let t = (title ?? "").lowercased()
        return ["sign", "song", "karaoke", "typeset"].contains { t.contains($0) }
    }

    /// Per-track mpv options, applied whenever a track is picked (by us or by mpv).
    /// - `sub-ass-override`: see `assOverride` (`scale` keeps a styled track's look in File's own mode).
    /// - `sub-ass-use-video-data`: `none` unless the track keeps its own look on an uncropped picture. With `all`
    ///   libass is told the video's storage size and pixel aspect; with the display-only bar crop (`video-crop`)
    ///   those describe the UNcropped frame, so libass "corrects" for an aspect that isn't on screen — text is
    ///   stretched sideways and its centre drifts right (Street Fighter: ~6 % right of centre). Text in our style
    ///   never needs video data, and with a crop active a styled track doesn't either (square pixels on screen).
    static func trackOptions(mode: SubtitleMode, codec: String, title: String?, cropActive: Bool) -> [(String, String)] {
        let override = assOverride(mode: mode, codec: codec, title: title)
        let ownLook = override != "force" && isASS(codec: codec)
        return [
            ("sub-ass-override", override),
            ("sub-ass-use-video-data", ownLook && !cropActive ? "all" : "none"),
        ]
    }

    /// `sub-pos` for a styled ASS track in File's own mode: mpv passes (100 − sub-pos) to libass as the "line
    /// position", which lifts only ordinary bottom-aligned dialogue (no \pos/\move, not \an7-9) by that % of the
    /// picture — signs stay put. Used for the live part of placement: the slider's "higher" half and the hop over
    /// the control bar. "Lower" can't be done this way; it lowers the dialogue styles' MarginV (`ASSHeader`).
    static func assSubPos(windowWidth w: Double, windowHeight h: Double, videoAspect: Double?,
                          controlsVisible: Bool, controlBar: Double = controlBarPoints, userRaisePercent: Double) -> Double {
        bitmapSubPos(windowWidth: w, windowHeight: h, videoAspect: videoAspect, controlsVisible: controlsVisible,
                     controlBar: controlBar, userRaisePercent: max(0, userRaisePercent))
    }

    /// `sub-pos` for picture subtitles: 100 = where the disc put them; every point is 1 % of the picture height
    /// (mpv shifts image subtitles by (100 − sub-pos) % of the video height, keeping them on screen).
    /// The Position slider moves them like text (positive = higher, negative = lower), and they hop above the
    /// control bar while it's showing.
    static func bitmapSubPos(windowWidth w: Double, windowHeight h: Double, videoAspect: Double?,
                             controlsVisible: Bool, controlBar: Double = controlBarPoints, userRaisePercent: Double) -> Double {
        var pos = 100 - min(max(userRaisePercent, minUserRaisePercent), maxUserRaisePercent)
        // Only hop over the control bar once the window and picture are a believable size: before the first
        // video-params / mid fullscreen transition the picture can read as a few points tall, which turned the
        // hop into "100 % of the picture" and threw subtitles to the TOP of the screen.
        if controlsVisible, w >= 200, h >= 150 {
            let video = videoRect(windowWidth: w, windowHeight: h, videoAspect: videoAspect)
            if video.height >= 120 { pos -= min(max(0, controlBar - video.bottomBar) / video.height * 100, 15) }
        }
        // Never further up than ~35 % of the picture (slider max 20 + bar hop max 15), never below 110.
        return min(max(pos, minSubPos), 110)
    }
}

/// The header of an ASS track (mpv `sub-ass-extradata`): the script's PlayResY and its dialogue styles, so File's
/// own mode can put dialogue at Nimbus height without touching colours/fonts (`sub-ass-style-overrides`).
struct ASSHeader: Equatable {
    var playResY: Double
    /// Bottom-aligned styles that look like dialogue (not signs/songs/titles/karaoke).
    var dialogueStyles: [String]

    /// libass defaults: no PlayResY → 288 (or derived from PlayResX 4:3), as in ass_process_header.
    static func parse(_ text: String) -> ASSHeader? {
        guard text.contains("[") else { return nil }
        var resX: Double?, resY: Double?
        var format: [String] = []
        var styles: [String] = []
        for raw in text.split(whereSeparator: \.isNewline) {
            let line = raw.trimmingCharacters(in: .whitespaces)
            let lower = line.lowercased()
            if lower.hasPrefix("playresx:") { resX = Double(line.dropFirst(9).trimmingCharacters(in: .whitespaces)) }
            else if lower.hasPrefix("playresy:") { resY = Double(line.dropFirst(9).trimmingCharacters(in: .whitespaces)) }
            else if lower.hasPrefix("format:"), format.isEmpty || styles.isEmpty, lower.contains("alignment") {
                format = line.dropFirst(7).split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces).lowercased() }
            } else if lower.hasPrefix("style:"), !format.isEmpty {
                let fields = line.dropFirst(6).split(separator: ",", omittingEmptySubsequences: false)
                    .map { $0.trimmingCharacters(in: .whitespaces) }
                guard fields.count >= format.count,
                      let ni = format.firstIndex(of: "name"), let ai = format.firstIndex(of: "alignment") else { continue }
                let name = fields[ni]
                let align = Int(fields[ai]) ?? 2
                if [1, 2, 3].contains(align), isDialogue(name), !name.contains("="), !name.isEmpty { styles.append(name) }
            }
        }
        var y = resY ?? 0
        if y <= 0 { y = (resX ?? 0) > 0 ? (resX! == 1280 ? 1024 : resX! * 3 / 4) : 288 }
        if !y.isFinite || y < 100 || y > 10_000 { y = 288 }   // garbage header → libass default, never a huge margin
        return ASSHeader(playResY: y, dialogueStyles: styles)
    }

    static func isDialogue(_ name: String) -> Bool {
        let n = name.lowercased()
        if ["sign", "song", "karaoke", "typeset", "lyric", "romaji", "kanji", "title", "logo", "eyecatch"].contains(where: { n.contains($0) }) { return false }
        let words = Set(n.split(whereSeparator: { !$0.isLetter }).map(String.init))
        return words.isDisjoint(with: ["op", "ed", "kfx", "kara", "ts", "note", "notes", "insert", "card", "sfx", "tl"])
    }

    /// `sub-ass-style-overrides` value: each dialogue style's MarginV set to `fraction` of the picture height
    /// (6.5 % = Nimbus default; the slider's "lower" half reduces it). Alignment, colours, fonts untouched.
    func styleOverrides(fraction: Double) -> String {
        let mv = Int((playResY * min(max(fraction, 0.005), 0.15)).rounded())   // ≤ 15 % of the picture
        return dialogueStyles.map { "\($0).MarginV=\(mv)" }.joined(separator: ",")
    }
}
