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
            DockIcon.apply()
            EscapeGuard.install()
            AppModel.shared.start()
            Updater.shared.checkOnLaunch()
        }

        // No windows left → hide from the Dock and keep running in the menu bar.
        NotificationCenter.default.addObserver(forName: NSWindow.willCloseNotification, object: nil, queue: .main) { note in
            let closing = note.object as? NSWindow
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) {
                let visible = NSApp.windows.contains { w in
                    w !== closing && w.isVisible && w.styleMask.contains(.titled)
                }
                if !visible { NSApp.setActivationPolicy(.accessory) }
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
                    NSApp.reply(toApplicationShouldTerminate: false)
                    return
                }
            }
            AppModel.shared.shutdown { NSApp.reply(toApplicationShouldTerminate: true) }
        }
        return .terminateLater
    }
}
