import AppKit
import SwiftUI

/// Opens the native player in its own window (one at a time) and handles keyboard shortcuts.
@MainActor
final class PlayerWindowManager: NSObject, NSWindowDelegate {
    static let shared = PlayerWindowManager()

    private var window: NSWindow?
    private var model: PlayerModel?
    private var keyMonitor: Any?

    func open(_ request: PlayRequest, bridge: WebBridge) {
        closeAll()
        let model = PlayerModel(request: request, bridge: bridge)
        let host = NSHostingView(rootView: PlayerView(model: model))

        let mainWindow = bridge.webView?.window
        let frame = mainWindow?.frame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let window = NSWindow(contentRect: frame,
                              styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                              backing: .buffered, defer: false)
        window.title = request.title
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.isMovableByWindowBackground = false
        window.backgroundColor = .black
        window.collectionBehavior = [.fullScreenPrimary, .managed]
        window.contentMinSize = NSSize(width: 640, height: 360)
        window.isReleasedWhenClosed = false
        window.contentView = host
        window.setFrame(frame, display: false)
        window.delegate = self
        model.window = window
        model.onClose = { [weak self, weak window] in
            guard let self, let window else { return }
            if self.window === window {
                self.removeKeyMonitor()
                self.window = nil
                self.model = nil
                if window.styleMask.contains(.fullScreen) {
                    window.toggleFullScreen(nil)
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.7) { window.close() }
                } else {
                    window.close()
                }
                mainWindow?.makeKeyAndOrderFront(nil)
            }
        }
        self.window = window
        self.model = model
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
        // Was Nimbus full screen? Then play full screen too.
        if mainWindow?.styleMask.contains(.fullScreen) == true {
            window.toggleFullScreen(nil)
        }
        installKeyMonitor()
    }

    func closeAll() {
        model?.close()
    }

    func applyAudioSettings() {
        model?.applyAudioSettings()
    }

    // MARK: NSWindowDelegate

    /// Red close button / ⌘W: tidy up without closing the window a second time.
    func windowWillClose(_ notification: Notification) {
        guard let w = notification.object as? NSWindow, w === window else { return }
        removeKeyMonitor()
        let m = model
        window = nil
        model = nil
        m?.close()
        m?.bridge?.webView?.window?.makeKeyAndOrderFront(nil)
    }

    func windowDidEnterFullScreen(_ notification: Notification) { model?.isFullScreen = true }
    func windowDidExitFullScreen(_ notification: Notification) { model?.isFullScreen = false }

    // MARK: keyboard

    private func installKeyMonitor() {
        removeKeyMonitor()
        keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event -> NSEvent? in
            guard let self else { return event }
            return self.consumes(event) ? nil : event
        }
    }

    /// Local event monitors run on the main thread.
    nonisolated private func consumes(_ event: NSEvent) -> Bool {
        MainActor.assumeIsolated { handleKey(event) == nil }
    }

    /// Returns nil when the key was used by the player.
    private func handleKey(_ event: NSEvent) -> NSEvent? {
            guard let model = self.model, let window = self.window, event.window === window else { return event }
            if event.modifierFlags.intersection([.command, .control, .option]).isEmpty == false { return event }
            model.poke()
            switch event.keyCode {
            case 49: model.togglePause(); return nil                 // space
            case 123: model.seek(by: -10); return nil               // ←
            case 124: model.seek(by: 10); return nil                // →
            case 126: model.setVolume(model.volume + 5); return nil // ↑
            case 125: model.setVolume(model.volume - 5); return nil // ↓
            case 53:                                                // esc
                if window.styleMask.contains(.fullScreen) { window.toggleFullScreen(nil) } else { model.close() }
                return nil
            default: break
            }
            switch event.charactersIgnoringModifiers?.lowercased() {
            case "f": model.toggleFullScreen(); return nil
            case "m": model.toggleMute(); return nil
            case "k": model.togglePause(); return nil
            case "j": model.seek(by: -10); return nil
            case "l": model.seek(by: 10); return nil
            case "n": if model.hasNext { model.playNext() }; return nil
            case "s":
                if model.skipLabel != nil {
                    model.skip()
                } else if model.subtitleTracks.contains(where: \.selected) {
                    model.selectSubtitle(nil)
                } else if let first = model.subtitleTracks.first {
                    model.selectSubtitle(first.id)
                }
                return nil
            default: return event
            }
    }

    private func removeKeyMonitor() {
        if let keyMonitor { NSEvent.removeMonitor(keyMonitor) }
        keyMonitor = nil
    }
}
