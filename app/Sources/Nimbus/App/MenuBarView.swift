import SwiftUI
import AppKit

/// The menu under the Nimbus icon in the menu bar.
struct MenuBarView: View {
    @EnvironmentObject private var model: AppModel
    @ObservedObject private var client = ClientMode.shared
    @ObservedObject private var always = AlwaysOn.shared

    var body: some View {
        Button("Open Nimbus") { model.showMainWindow() }
            .keyboardShortcut("o")
        Divider()

        if client.isClient {
            Text(model.statusLine)
            if let url = client.activeURL { Text(url.absoluteString) }
            Button("Switch Server…") { model.leaveServer(signOut: false) }
            Button("Sign Out of \(client.serverName)") { model.leaveServer(signOut: true) }
            Toggle("Also Use This Mac as a Server", isOn: $model.alsoServeLocally)
            Divider()
        } else {
            Text("This Mac is the server")
            Button("Connect to a Server…") { model.promptConnectToServer() }
            Divider()
        }

        if !client.isClient || model.alsoServeLocally {
            Text(client.isClient ? model.ownServerLine : model.statusLine)
            if !always.summary.isEmpty { Text(always.summary) }
        }
        Text(model.driveStatus)
        if let folder = model.folder {
            Text("\(model.usingBundledServer ? "Data" : "Folder"): \(folder.path.replacingOccurrences(of: FileManager.default.homeDirectoryForCurrentUser.path, with: "~"))")
        }
        Divider()

        EncodeMenuSection()
            .onAppear { EncodeMonitor.shared.menuOpened() }
        Divider()

        Toggle("Play in Nimbus Player (TrueHD, DTS, MKV, HDR)", isOn: $model.nativePlayer)
        Toggle("Spatial Audio", isOn: $model.spatialAudio)
        Toggle("Connect Google Drive at Launch", isOn: $model.connectDrive)
        Toggle("Open at Login", isOn: $model.launchAtLogin)
        Toggle("Keep Sharing When the Window Is Closed", isOn: $always.keepSharing)
        if !always.awakeLine.isEmpty {
            Text(always.awakeLine)
            Button("Let It Sleep") { always.letItSleep() }
        }
        Divider()

        Button("Restart Server") { model.restartServer() }
        Button("Open in Browser") { model.openInBrowser() }
            .disabled(model.port == nil)
        Button(model.usingBundledServer ? "Show Data Folder" : "Show Nimbus Folder") { model.revealFolder() }
        Button("Show Server Log") { model.openLog() }
        Button("Check for Updates…") { Updater.shared.checkNow() }
        Divider()

        Menu("Developer") {
            Toggle("Use External Nimbus Folder", isOn: $model.useExternalFolder)
            Button("Choose Nimbus Folder…") { model.chooseFolder() }
        }
        Divider()

        Button("Quit Nimbus") { NSApp.terminate(nil) }
            .keyboardShortcut("q")
    }
}

/// "Encoding queue" part of the menu bar menu. Menu-style MenuBarExtras only render text, buttons, toggles and
/// submenus (no ProgressView), so progress is drawn as a text bar.
struct EncodeMenuSection: View {
    @ObservedObject private var encode = EncodeMonitor.shared

    var body: some View {
        Text("Encoding queue")
        if let job = encode.current {
            Text("   \(job.title)")
            Text("   \(Self.bar(job.progress)) \(Int((job.progress * 100).rounded()))%")
            Text("   \(Self.detail(job, paused: encode.queuePaused))")
            if encode.queuedCount > 0 {
                Text("   \(encode.queuedCount) more queued")
            }
            if encode.queuePaused {
                Button("Resume Queue") { encode.resume() }
            } else if job.state == "paused" {
                Button("Resume") { encode.resume(jobId: job.id) }
            } else {
                Button("Pause") { encode.pause(jobId: job.id) }
            }
            Menu("Speed: \(Self.shortLabel(encode.mode))") {
                ForEach(EncodeMonitor.Mode.allCases, id: \.self) { m in
                    Toggle(m.label, isOn: Binding(get: { encode.mode == m }, set: { if $0 { encode.setMode(m) } }))
                }
            }
        } else if encode.queuedCount > 0 {
            Text("   \(encode.queuedCount) queued, waiting to start")
        } else {
            Text("   No encodes queued")
        }
        Button("Open Encoding Page") { AppModel.shared.openEncodingPage() }
    }

    static func bar(_ progress: Double, width: Int = 16) -> String {
        let filled = max(0, min(width, Int((progress * Double(width)).rounded())))
        return String(repeating: "▰", count: filled) + String(repeating: "▱", count: width - filled)
    }

    static func detail(_ job: EncodeJob, paused: Bool) -> String {
        if paused { return "Queue paused" }
        if job.state == "paused" { return job.reason ?? "Paused" }
        var parts: [String] = []
        switch job.state {
        case "verifying": parts.append("Checking the new file")
        case "uploading": parts.append("Uploading to Google Drive")
        case "replacing": parts.append("Swapping in the new file")
        default: break
        }
        if let eta = EncodeMonitor.formatETA(job.etaSeconds) { parts.append(eta) }
        if let fps = job.fps, fps > 0 { parts.append(String(format: "%.1f fps", fps)) }
        return parts.isEmpty ? "Working…" : parts.joined(separator: " · ")
    }

    static func shortLabel(_ m: EncodeMonitor.Mode) -> String {
        switch m {
        case .background: return "Background"
        case .balanced: return "Balanced"
        case .full: return "Full speed"
        }
    }
}

/// Menu bar icon: the Nimbus glyph, plus a small percentage while an encode is running.
struct MenuBarLabel: View {
    @ObservedObject private var encode = EncodeMonitor.shared

    var body: some View {
        if let job = encode.current, encode.isEncoding {
            HStack(spacing: 3) {
                Image("MenuBarIcon")
                Text("\(Int((job.progress * 100).rounded()))%")
                    .font(.system(size: 11, weight: .medium).monospacedDigit())
            }
        } else {
            Image("MenuBarIcon")
        }
    }
}
