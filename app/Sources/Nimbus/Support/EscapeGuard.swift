import AppKit
import WebKit
import ObjectiveC

/// Escape never takes Nimbus out of macOS full screen — it's for closing things (modals, menus, the player).
/// Leaving full screen is ⌃Esc, ⌃⌘F, the green button, or F in the player.
///
/// Two layers, because AppKit exits full screen when an unhandled Esc reaches `NSWindow.cancelOperation(_:)`:
///  1. While a window is in full screen we take the Esc key ourselves and hand it to the page (or let the
///     native player's own key monitor close the player) so it never bubbles up the responder chain.
///  2. A swizzled `NSWindow.cancelOperation(_:)` refuses to leave full screen for a plain Esc, as a safety net
///     for any path we didn't anticipate (e.g. a focused native control passing Esc on).
@MainActor
enum EscapeGuard {
    /// The main Nimbus web view (set by `NimbusWebView`).
    static weak var webView: WKWebView?
    private static var monitor: Any?

    static func install() {
        guard monitor == nil else { return }
        swizzleCancelOperation()
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event -> NSEvent? in
            handle(event) ? nil : event
        }
    }

    /// Returns true when the event was consumed.
    nonisolated private static func handle(_ event: NSEvent) -> Bool {
        guard event.keyCode == 53 else { return false }                       // Esc
        return MainActor.assumeIsolated { decide(event) }
    }

    private static func decide(_ event: NSEvent) -> Bool {
        // A held Esc auto-repeats: the first press does its job (close the player / a modal), the repeats must not
        // carry on closing whatever is behind it.
        if event.isARepeat { return true }
        guard let window = event.window ?? NSApp.keyWindow else { return false }
        let mods = event.modifierFlags.intersection(.deviceIndependentFlagsMask)

        // ⌃Esc toggles full screen (the only Esc combo that leaves it).
        if mods.contains(.control) && mods.isDisjoint(with: [.command, .option]) {
            if window.styleMask.contains(.titled) || window.styleMask.contains(.fullScreen) {
                window.toggleFullScreen(nil)
                return true
            }
            return false
        }
        guard mods.isDisjoint(with: [.command, .control, .option]) else { return false }
        guard window.styleMask.contains(.fullScreen) else { return false }    // not full screen: normal behaviour

        // The native player is showing: its own key monitor closes it — let the event through to it.
        if AppModel.shared.player != nil { return false }

        // Browsing in full screen: give Escape to the page ourselves and swallow the key so AppKit never sees it.
        if let webView, webView.window === window {
            webView.evaluateJavaScript(dispatchEscapeJS, completionHandler: nil)
            return true
        }
        return false
    }

    /// Synthesises the same keydown/keyup the page would have received.
    private static let dispatchEscapeJS = """
    (function(){
      var t = document.activeElement || document.body || document.documentElement;
      var o = {key:'Escape', code:'Escape', keyCode:27, which:27, bubbles:true, cancelable:true, composed:true};
      try { t.dispatchEvent(new KeyboardEvent('keydown', o)); t.dispatchEvent(new KeyboardEvent('keyup', o)); } catch (e) {}
    })();
    """

    // MARK: safety net

    private static var swizzled = false

    private static func swizzleCancelOperation() {
        guard !swizzled else { return }
        swizzled = true
        let cls: AnyClass = NSWindow.self
        let original = #selector(NSResponder.cancelOperation(_:))
        let replacement = #selector(NSWindow.nimbus_cancelOperation(_:))
        guard let replacementMethod = class_getInstanceMethod(cls, replacement),
              let originalMethod = class_getInstanceMethod(cls, original) else { return }
        // If NSWindow only inherits cancelOperation(_:) from NSResponder, add it to NSWindow first so we
        // don't change behaviour for every responder.
        if class_addMethod(cls, original, method_getImplementation(replacementMethod), method_getTypeEncoding(replacementMethod)) {
            class_replaceMethod(cls, replacement, method_getImplementation(originalMethod), method_getTypeEncoding(originalMethod))
        } else {
            method_exchangeImplementations(originalMethod, replacementMethod)
        }
    }
}

extension NSWindow {
    /// After swizzling this *is* `cancelOperation(_:)`, and calling `nimbus_cancelOperation` runs the original.
    @objc func nimbus_cancelOperation(_ sender: Any?) {
        if styleMask.contains(.fullScreen), let event = NSApp.currentEvent, event.type == .keyDown, event.keyCode == 53,
           !event.modifierFlags.contains(.control) {
            return      // plain Esc never leaves full screen in Nimbus
        }
        nimbus_cancelOperation(sender)
    }
}
