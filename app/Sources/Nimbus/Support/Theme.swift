import SwiftUI
import AppKit
import Combine

/// The active Nimbus colour scheme, mirrored from the web UI (theme.js posts `{action:"theme", …}` over the bridge
/// on launch and whenever you change scheme). Persisted so the next launch starts in your colours before the page
/// has loaded. Views that should restyle live observe `ThemeStore.shared`.
final class ThemeStore: ObservableObject {
    static let shared = ThemeStore()

    struct Palette: Codable, Equatable {
        var accent = "#5ab8ff", accent2 = "#9d9ef8", bg = "#141414", bgElev = "#1b1f27", surface = "#1b232a"
        var surface2 = "#232c34", text = "#ffffff", textDim = "#b3b3b3", onAccent = "#000000"
    }

    @Published private(set) var palette: Palette
    private static let key = "nimbus.theme.palette.v1"

    private init() {
        if let data = UserDefaults.standard.data(forKey: Self.key),
           let p = try? JSONDecoder().decode(Palette.self, from: data) {
            palette = p
        } else {
            palette = Palette()
        }
    }

    /// Message from the page. Unknown or malformed colours keep their previous value.
    func update(from msg: [String: Any]) {
        var p = palette
        func take(_ k: String, _ kp: WritableKeyPath<Palette, String>) {
            if let s = msg[k] as? String, Color.parseHex(s) != nil { p[keyPath: kp] = s }
        }
        take("accent", \.accent); take("accent2", \.accent2); take("bg", \.bg); take("bgElev", \.bgElev)
        take("surface", \.surface); take("surface2", \.surface2); take("text", \.text); take("textDim", \.textDim)
        take("onAccent", \.onAccent)
        guard p != palette else { return }
        palette = p
        if let data = try? JSONEncoder().encode(p) { UserDefaults.standard.set(data, forKey: Self.key) }
        NotificationCenter.default.post(name: .nimbusThemeChanged, object: nil)
    }

    func color(_ hex: String, _ fallback: UInt32) -> Color { Color(hex: Color.parseHex(hex) ?? fallback) }
    func nsColor(_ hex: String, _ fallback: UInt32) -> NSColor {
        let v = Color.parseHex(hex) ?? fallback
        return NSColor(srgbRed: CGFloat((v >> 16) & 0xFF) / 255, green: CGFloat((v >> 8) & 0xFF) / 255,
                       blue: CGFloat(v & 0xFF) / 255, alpha: 1)
    }
}

extension Notification.Name {
    static let nimbusThemeChanged = Notification.Name("NimbusThemeChanged")
}

/// Colours for the native screens. They follow the active web theme (see ThemeStore); defaults match style.css.
enum Theme {
    private static var p: ThemeStore.Palette { ThemeStore.shared.palette }
    static var background: Color { ThemeStore.shared.color(p.bg, 0x141414) }      // --bg
    static var panel: Color { ThemeStore.shared.color(p.surface, 0x1B1F27) }      // --surface
    static var panel2: Color { ThemeStore.shared.color(p.surface2, 0x232C34) }    // --surface-2
    static var elevated: Color { ThemeStore.shared.color(p.bgElev, 0x1B1F27) }    // --bg-elev
    static var accent: Color { ThemeStore.shared.color(p.accent, 0x5AB8FF) }      // --accent
    static var accent2: Color { ThemeStore.shared.color(p.accent2, 0x8F8CFF) }    // --accent-2
    static var onAccent: Color { ThemeStore.shared.color(p.onAccent, 0x000000) }  // --on-accent
    static var text: Color { ThemeStore.shared.color(p.text, 0xFFFFFF) }
    static var muted: Color { ThemeStore.shared.color(p.textDim, 0xB3B3B3) }      // --text-dim
    static var skyGradient: LinearGradient { LinearGradient(colors: [accent, accent2], startPoint: .leading, endPoint: .trailing) }

    static var nsBackground: NSColor { ThemeStore.shared.nsColor(p.bg, 0x141414) }
}

extension Color {
    init(hex: UInt32, opacity: Double = 1) {
        self.init(.sRGB,
                  red: Double((hex >> 16) & 0xFF) / 255,
                  green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255,
                  opacity: opacity)
    }

    /// "#rrggbb" / "rrggbb" → 0xRRGGBB
    static func parseHex(_ s: String) -> UInt32? {
        let h = s.trimmingCharacters(in: CharacterSet(charactersIn: "# \n"))
        guard h.count == 6, let v = UInt32(h, radix: 16) else { return nil }
        return v
    }
}

/// "1:02:03" / "4:05"
func formatTime(_ seconds: Double) -> String {
    guard seconds.isFinite, seconds >= 0 else { return "0:00" }
    let s = Int(seconds.rounded(.down))
    let h = s / 3600, m = (s % 3600) / 60, sec = s % 60
    return h > 0 ? String(format: "%d:%02d:%02d", h, m, sec) : String(format: "%d:%02d", m, sec)
}

// MARK: type scale

/// One type scale for every native screen, so sizes don't drift (a 12.5 next to a 13 next to a 13.5 reads as
/// "random"). `Font.nimbus(_:)` snaps any requested size to the nearest step; pass weights/designs as with
/// `Font.system(size:weight:design:)`.
enum NimbusType {
    static let steps: [CGFloat] = [9, 10, 11, 12, 13, 14, 15, 16, 18, 20, 22, 24, 26, 30]
    static func snap(_ size: CGFloat) -> CGFloat {
        steps.min(by: { abs($0 - size) < abs($1 - size) }) ?? size
    }
}

extension Font {
    static func nimbus(_ size: CGFloat, weight: Font.Weight = .regular, design: Font.Design = .default) -> Font {
        .system(size: NimbusType.snap(size), weight: weight, design: design)
    }
}
