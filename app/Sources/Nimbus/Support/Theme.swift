import SwiftUI
import AppKit

/// Colours from Nimbus's static/style.css so the native screens match the web UI.
enum Theme {
    static let background = Color(hex: 0x141414)      // --bg
    static let panel = Color(hex: 0x1B1F27)           // --tint-ish
    static let accent = Color(hex: 0x5AB8FF)          // --accent
    static let accent2 = Color(hex: 0x8F8CFF)         // --accent-2
    static let text = Color.white
    static let muted = Color(hex: 0xB3B3B3)           // --muted
    static let skyGradient = LinearGradient(colors: [accent, accent2], startPoint: .leading, endPoint: .trailing)

    static let nsBackground = NSColor(srgbRed: 0x14 / 255.0, green: 0x14 / 255.0, blue: 0x14 / 255.0, alpha: 1)
}

extension Color {
    init(hex: UInt32, opacity: Double = 1) {
        self.init(.sRGB,
                  red: Double((hex >> 16) & 0xFF) / 255,
                  green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255,
                  opacity: opacity)
    }
}

/// "1:02:03" / "4:05"
func formatTime(_ seconds: Double) -> String {
    guard seconds.isFinite, seconds >= 0 else { return "0:00" }
    let s = Int(seconds.rounded(.down))
    let h = s / 3600, m = (s % 3600) / 60, sec = s % 60
    return h > 0 ? String(format: "%d:%02d:%02d", h, m, sec) : String(format: "%d:%02d", m, sec)
}
