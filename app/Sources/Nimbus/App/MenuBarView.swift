import SwiftUI
import AppKit

/// The menu under the Nimbus icon in the menu bar.
struct MenuBarView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        Button("Open Nimbus") { model.showMainWindow() }
            .keyboardShortcut("o")
        Divider()

        Text(model.statusLine)
        Text(model.driveStatus)
        if let folder = model.folder {
            Text("Folder: \(folder.path.replacingOccurrences(of: FileManager.default.homeDirectoryForCurrentUser.path, with: "~"))")
        }
        Divider()

        Text("Encoding queue")
        if model.encodeJobs.isEmpty {
            Text("   Nothing queued")
        } else {
            ForEach(model.encodeJobs, id: \.self) { job in Text("   \(job)") }
        }
        Divider()

        Toggle("Play in Nimbus Player (TrueHD, DTS, MKV, HDR)", isOn: $model.nativePlayer)
        Toggle("Spatial Audio", isOn: $model.spatialAudio)
        Toggle("Connect Google Drive at Launch", isOn: $model.connectDrive)
        Toggle("Open at Login", isOn: $model.launchAtLogin)
        Divider()

        Button("Restart Server") { model.restartServer() }
        Button("Open in Browser") { model.openInBrowser() }
            .disabled(model.port == nil)
        Button("Show Nimbus Folder") { model.revealFolder() }
        Button("Choose Nimbus Folder…") { model.chooseFolder() }
        Button("Show Server Log") { model.openLog() }
        Divider()

        Button("Quit Nimbus") { NSApp.terminate(nil) }
            .keyboardShortcut("q")
    }
}
