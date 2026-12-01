import AppKit

/// Dock icon follows the page's "Logo style" (Appearance). The asset-catalog AppIcon is the Window design, so
/// "window" just restores it; "standard" swaps in the bundled DockIconStandard.png. Persisted so it's right at launch.
enum DockIcon {
    private static let key = "logoStyle"

    @MainActor static func apply(_ style: String? = nil) {
        if let style, style == "standard" || style == "window" { UserDefaults.standard.set(style, forKey: key) }
        let s = UserDefaults.standard.string(forKey: key) ?? "window"
        if s == "standard", let url = Bundle.main.url(forResource: "DockIconStandard", withExtension: "png"),
           let img = NSImage(contentsOf: url) {
            NSApp.applicationIconImage = img
        } else {
            NSApp.applicationIconImage = nil   // back to the bundle's AppIcon (Window)
        }
    }
}
