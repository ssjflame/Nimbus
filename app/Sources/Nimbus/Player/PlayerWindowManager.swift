import AppKit
import SwiftUI

/// Shows the native player *inside* the main Nimbus window (as a full-size overlay) and handles keyboard
/// shortcuts. Using the same window means resizing and full screen behave exactly like the rest of the app —
/// no second window jumping between Spaces when Nimbus is already full screen.
@MainActor
final class PlayerWindowManager: NSObject {
    static let shared = PlayerWindowManager()

    private var model: PlayerModel?
    private var keyMonitor: Any?
    private var closeObserver: NSObjectProtocol?

    func open(_ request: PlayRequest, bridge: WebBridge) {
        closeAll()
        let model = PlayerModel(request: request, bridge: bridge)
        let window = bridge.webView?.window
        model.window = window
        model.isFullScreen = window?.styleMask.contains(.fullScreen) ?? false
        model.onClose = { [weak self, weak model, weak window] in
            guard let self, let model, self.model === model else { return }
            self.removeKeyMonitor()
            self.removeCloseObserver()
            self.model = nil
            withAnimation(.easeOut(duration: 0.2)) { AppModel.shared.player = nil }
            window?.makeFirstResponder(bridge.webView)
        }
        self.model = model
        withAnimation(.easeOut(duration: 0.2)) { AppModel.shared.player = model }
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate()
        installKeyMonitor()
        // Closing the Nimbus window while something plays stops the player (and saves progress).
        removeCloseObserver()
        closeObserver = NotificationCenter.default.addObserver(forName: NSWindow.willCloseNotification,
                                                               object: window, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.closeAll() }
        }
    }

    func closeAll() {
        model?.close()
    }

    func partyCommand(_ cmd: String, value: Any?) {
        model?.partyCommand(cmd, value: value)
    }

    func partyPush() {
        model?.partyPush(force: true)
    }

    func applyAudioSettings() {
        model?.applyAudioSettings()
    }

    func applyUpscale(_ settings: [String: Any]) {
        model?.upscaler.update(settings: settings)
    }

    /// Called by the main window when it enters/leaves full screen.
    func fullScreenChanged(_ on: Bool) {
        model?.isFullScreen = on
    }

    private func removeCloseObserver() {
        if let closeObserver { NotificationCenter.default.removeObserver(closeObserver) }
        closeObserver = nil
    }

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
        guard let model = self.model, let window = model.window, event.window === window else { return event }
        let mods = event.modifierFlags.intersection([.command, .control, .option, .shift])
        if mods == [.command, .option], event.charactersIgnoringModifiers?.lowercased() == "d" || event.keyCode == 2 {
            model.toggleDebugHUD(); return nil                  // ⌥⌘D: subtitle debug HUD
        }
        if event.modifierFlags.intersection([.command, .control, .option]).isEmpty == false { return event }
        // Holding a key: only seeking and volume repeat. A held Space/K/M/F/Z/S/N would flicker pause, mute or full
        // screen on and off, and a held Esc closed the player and then whatever was open behind it.
        if event.isARepeat, ![123, 124, 125, 126].contains(event.keyCode), !model.showTrackMenu { return nil }
        model.poke()
        if model.showEpisodes {                                  // the Episodes panel is open: it gets these keys
            switch event.keyCode {
            case 53:                                             // Esc closes the panel, not the player
                withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.showEpisodes = false }
                return nil
            case 125: model.moveEpisodeSelection(by: 1); return nil    // ↓
            case 126: model.moveEpisodeSelection(by: -1); return nil   // ↑
            case 36, 76:                                         // Return / Enter plays the highlighted episode
                if model.episodeSelection != nil { model.activateEpisodeSelection(); return nil }
            default: break
            }
        }
        if model.showQualityMenu, event.keyCode == 53 {          // Esc closes the Quality menu, not the player
            withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.showQualityMenu = false }
            return nil
        }
        if model.showTrackMenu {                                 // the settings panel is open: it gets the keys
            if event.keyCode == 53 {                             // Esc closes the panel, not the player
                withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.showTrackMenu = false }
                return nil
            }
            return event                                         // arrows/Return/typing in search go to the panel
        }
        switch event.keyCode {
        case 49: model.togglePause(); return nil                 // space
        case 123: model.seek(by: -10); return nil               // ←
        case 124: model.seek(by: 10); return nil                // →
        case 126: model.setVolume(model.volume + 5); return nil // ↑
        case 125: model.setVolume(model.volume - 5); return nil // ↓
        case 53:                                                // esc closes the player — never leaves full screen
            model.close()                                       // (⌃Esc / ⌃⌘F / F / green button do that)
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
        case "e":                                                // Episodes panel (shows)
            if model.hasEpisodes { withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.toggleEpisodes() } }
            return nil
        case "z": model.cycleViewMode(); return nil              // Fit → Zoom → Fill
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
