import SwiftUI
import AppKit
import WebKit
import Combine

/// "Transparent" appearance (Settings → Appearance): the main window turns see-through so the desktop shows behind
/// Nimbus, with the system blur behind it when "Blur what's behind" is on. The web page (glass.js) owns the setting
/// (stored on this Mac) and posts `{action:"glass", on, opacity, blur}`; the page paints its own translucent colours,
/// so the native side only has to stop painting solid colours behind it. Video and the player window stay opaque.
final class GlassStore: ObservableObject {
    static let shared = GlassStore()

    @Published private(set) var on = false
    @Published private(set) var opacity = 0.65
    @Published private(set) var blur = true
    private static let key = "nimbus.glass.v1"

    private init() {
        if let d = UserDefaults.standard.dictionary(forKey: Self.key) {
            on = (d["on"] as? Bool) ?? false
            opacity = Self.clamp((d["opacity"] as? Double) ?? 0.65)
            blur = (d["blur"] as? Bool) ?? true
        }
    }

    private static func clamp(_ v: Double) -> Double { min(0.85, max(0.4, v)) }

    /// Message from the page. Returns true when something changed.
    @discardableResult
    func update(from msg: [String: Any]) -> Bool {
        let newOn = (msg["on"] as? Bool) ?? on
        let newOpacity = Self.clamp((msg["opacity"] as? Double) ?? (msg["opacity"] as? NSNumber)?.doubleValue ?? opacity)
        let newBlur = (msg["blur"] as? Bool) ?? blur
        guard newOn != on || abs(newOpacity - opacity) > 0.001 || newBlur != blur else { return false }
        on = newOn; opacity = newOpacity; blur = newBlur
        UserDefaults.standard.set(["on": on, "opacity": opacity, "blur": blur], forKey: Self.key)
        NotificationCenter.default.post(name: .nimbusThemeChanged, object: nil)   // windows and strips repaint
        return true
    }

    /// The web view must not paint its own white/solid background, or nothing shows through.
    func apply(to webView: WKWebView?) {
        guard let webView else { return }
        webView.setValue(!on, forKey: "drawsBackground")
        webView.underPageBackgroundColor = on ? .clear : Theme.nsBackground
    }

    /// What the page is told back (dispatched as the "nimbus:glass" event).
    var hostInfoJSON: String { "{\"real\":true,\"blur\":true}" }
}

extension Theme {
    /// The colour behind the page: solid normally; with Transparent on, the scheme's background at the chosen opacity
    /// (the title-bar strip uses it so it matches the page under it).
    static var windowBackground: Color {
        GlassStore.shared.on ? background.opacity(GlassStore.shared.opacity) : background
    }
    static var nsWindowFill: NSColor {
        GlassStore.shared.on ? nsBackground.withAlphaComponent(CGFloat(GlassStore.shared.opacity)) : nsBackground
    }
}

/// The system blur behind the window (only while Transparent and "Blur what's behind" are on).
struct GlassBackdrop: NSViewRepresentable {
    @ObservedObject private var glass = GlassStore.shared

    func makeNSView(context: Context) -> NSVisualEffectView {
        let v = NSVisualEffectView()
        v.blendingMode = .behindWindow
        v.material = .underWindowBackground
        v.state = .active
        v.isEmphasized = false
        v.isHidden = !(glass.on && glass.blur)
        return v
    }

    func updateNSView(_ v: NSVisualEffectView, context: Context) {
        v.isHidden = !(glass.on && glass.blur)
    }
}
