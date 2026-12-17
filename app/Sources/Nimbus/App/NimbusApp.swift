// Mac app entry point: the main window, the menu commands and the menu bar item.
// The window content is MainWindowView; server start/stop lives in AppModel.

import SwiftUI
import AppKit

@main
struct NimbusMacApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var model = AppModel.shared

    var body: some Scene {
        Window("Nimbus", id: "main") {
            MainWindowView()
                .environmentObject(model)
                .frame(minWidth: 720, minHeight: 480)   // small enough for Split View / tiling on a 14" screen
        }
        .windowStyle(.hiddenTitleBar)
        .windowResizability(.contentMinSize)        // freely resizable above the minimum (never locked to content size)
        .defaultSize(width: 1440, height: 900)
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandGroup(replacing: .appSettings) {
                Button("Settings…") { Task { @MainActor in WebBridge.navigate(hash: "#/settings") } }
                    .keyboardShortcut(",", modifiers: .command)
            }
            CommandGroup(after: .appInfo) {
                Button("Check for Updates…") { Updater.shared.checkNow() }
                Divider()
                Button("Restart Server") { model.restartServer() }
                Button("Show Server Log") { model.openLog() }
            }
        }

        MenuBarExtra {
            MenuBarView()
                .environmentObject(model)
        } label: {
            MenuBarLabel()
        }
        .menuBarExtraStyle(.menu)
    }
}
