import AppKit
import Carbon

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationWillFinishLaunching(_ notification: Notification) {
        // Launched by "Open at Login"? Then start quietly in the menu bar.
        if let event = NSAppleEventManager.shared().currentAppleEvent,
           event.eventID == AEEventID(kAEOpenApplication),
           event.paramDescriptor(forKeyword: AEKeyword(keyAEPropData))?.enumCodeValue == OSType(keyAELaunchedAsLogInItem) {
            Task { @MainActor in AppModel.shared.launchedHidden = true }
        }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        Task { @MainActor in
            EscapeGuard.install()
            AppModel.shared.start()
            AlwaysOn.shared.start()
            Updater.shared.checkOnLaunch()
        }

        // No windows left → hide from the Dock and keep running in the menu bar.
        NotificationCenter.default.addObserver(forName: NSWindow.willCloseNotification, object: nil, queue: .main) { note in
            let closing = note.object as? NSWindow
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) {
                let visible = NSApp.windows.contains { w in
                    w !== closing && w.isVisible && w.styleMask.contains(.titled)
                }
                guard !visible else { return }
                // "Keep sharing when the window is closed" turned off: closing the main window quits Nimbus.
                let keep = UserDefaults.standard.object(forKey: AlwaysOnKeys.keepSharing) as? Bool ?? true
                if !keep, closing?.identifier?.rawValue.hasPrefix("main") == true {
                    NSApp.terminate(nil)
                    return
                }
                NSApp.setActivationPolicy(.accessory)
            }
        }
        NotificationCenter.default.addObserver(forName: NSWindow.didBecomeKeyNotification, object: nil, queue: .main) { note in
            guard let w = note.object as? NSWindow, w.styleMask.contains(.titled) else { return }
            if NSApp.activationPolicy() != .regular { NSApp.setActivationPolicy(.regular) }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { Task { @MainActor in AppModel.shared.showMainWindow() } }
        return true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        Task { @MainActor in
            // Other devices are using this Mac's library: say so before cutting them off (never during an update).
            if Updater.shared.phase != .installing, let warning = AlwaysOn.shared.quitWarning {
                let alert = NSAlert()
                alert.messageText = "Quit Nimbus?"
                alert.informativeText = warning
                alert.addButton(withTitle: "Quit")
                alert.addButton(withTitle: "Keep Running")
                NSApp.activate()
                if alert.runModal() != .alertFirstButtonReturn {
                    QuitGate.shared.cancelled()
                    return
                }
            }
            let encode = EncodeMonitor.shared
            if encode.isEncoding {
                // Quitting stops the server (and ffmpeg). Finished chunks are on disk, so the job carries on from the
                // last one automatically next launch — we deliberately don't "pause" it, which would keep it paused.
                let alert = NSAlert()
                alert.messageText = "Quit while encoding?"
                alert.informativeText = "Encoding will pause and resume next time you open Nimbus."
                alert.addButton(withTitle: "Quit")
                alert.addButton(withTitle: "Keep Encoding")
                NSApp.activate()
                if alert.runModal() != .alertFirstButtonReturn {
                    QuitGate.shared.cancelled()
                    return
                }
            }
            // From here the quit is certain. Tidy up, but never let a stuck step (a network mount that won't
            // unmount, a server that won't stop) keep the app open: answer after 12 s regardless, and if even the
            // main thread is stuck, leave after 25 s. The server stops by itself when the app disappears.
            QuitGate.shared.confirmed()
            AlwaysOn.shared.stop()
            AppModel.shared.shutdown { QuitGate.shared.finish("clean shutdown") }
            Task { @MainActor in
                try? await Task.sleep(nanoseconds: 12_000_000_000)
                QuitGate.shared.finish("shutdown took over 12 s; quitting anyway")
            }
            DispatchQueue.global(qos: .userInitiated).asyncAfter(deadline: .now() + 25) {
                UpdaterLog.write("quit: main thread still busy after 25 s; exiting")
                exit(0)
            }
        }
        return .terminateLater
    }
}

/// Answers macOS's "may I quit?" exactly once, whichever of the clean path or the time limit gets there first.
@MainActor
final class QuitGate {
    static let shared = QuitGate()
    private(set) var confirmedAt: Date?
    private var answered = false

    func confirmed() { confirmedAt = Date(); answered = false }

    func cancelled() {
        confirmedAt = nil
        NSApp.reply(toApplicationShouldTerminate: false)
    }

    func finish(_ why: String) {
        guard confirmedAt != nil, !answered else { return }
        answered = true
        UpdaterLog.write("quit: \(why)")
        NSApp.reply(toApplicationShouldTerminate: true)
    }
}
