import SwiftUI
import AppKit

/// One-click updates from GitHub Releases (github.com/ssjflame/Nimbus/releases).
///
/// The app checks at most once a day on launch (and whenever you pick “Check for Updates…”). If a newer
/// `vX.Y.Z` release has a Nimbus.app zip, it shows the notes and an Update button: the zip is downloaded,
/// unpacked with ditto, its signature checked, and a tiny helper script swaps the apps once Nimbus has quit,
/// moving the old one to the Trash and reopening the new one. Your data in
/// ~/Library/Application Support/Nimbus is never touched.
@MainActor
final class Updater: ObservableObject {
    static let shared = Updater()

    static let repo = "ssjflame/Nimbus"

    struct Release: Equatable {
        let version: String          // "0.2.0"
        let tag: String              // "v0.2.0"
        let notes: String
        let pageURL: URL?
        let assetURL: URL
        let assetSize: Int
    }

    enum Phase: Equatable {
        case idle
        case checking
        case upToDate
        case available(Release)
        case downloading(Double)     // 0…1
        case installing
        case failed(String)
    }

    @Published private(set) var phase: Phase = .idle
    /// What "Installing…" is doing right now, in plain words.
    @Published private(set) var step = ""
    /// Set when Nimbus didn't close by itself, so the window can offer "Quit and Install".
    @Published private(set) var stuck = false
    private var cancelFlag: URL?
    static let releasesPage = URL(string: "https://github.com/\(repo)/releases/latest")!
    var downloadPage: URL { release?.pageURL ?? Self.releasesPage }
    private var release: Release?
    private var window: NSWindow?
    private var downloadTask: URLSessionDownloadTask?
    private var progressObservation: NSKeyValueObservation?

    static var currentVersion: String {
        (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "0.0.0"
    }

    // MARK: checking

    /// Quietly, at most once a day — only shows anything if an update exists.
    func checkOnLaunch() {
        let key = "lastUpdateCheck"
        let last = UserDefaults.standard.double(forKey: key)
        let now = Date().timeIntervalSince1970
        guard now - last > 24 * 3600 else { return }
        UserDefaults.standard.set(now, forKey: key)
        Task { await check(userInitiated: false) }
    }

    /// From the menu: always shows a result.
    func checkNow() {
        UserDefaults.standard.set(Date().timeIntervalSince1970, forKey: "lastUpdateCheck")
        phase = .checking
        showWindow()
        Task { await check(userInitiated: true) }
    }

    private func check(userInitiated: Bool) async {
        guard let url = URL(string: "https://api.github.com/repos/\(Self.repo)/releases/latest") else { return }
        var request = URLRequest(url: url)
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        request.setValue("Nimbus/\(Self.currentVersion)", forHTTPHeaderField: "User-Agent")
        request.timeoutInterval = 15
        do {
            let (data, response) = try await URLSession.shared.data(for: request)
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            if status == 404 {                        // no releases published yet
                if userInitiated { phase = .upToDate }
                return
            }
            guard status == 200,
                  let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
                  let rel = Self.parse(obj) else {
                if userInitiated { phase = .failed("GitHub didn't send a usable release (status \(status)).") }
                return
            }
            if Self.isNewer(rel.version, than: Self.currentVersion) {
                release = rel
                phase = .available(rel)
                showWindow()
            } else if userInitiated {
                phase = .upToDate
            }
        } catch {
            if userInitiated { phase = .failed("Couldn't reach GitHub: \(error.localizedDescription)") }
        }
    }

    static func parse(_ obj: [String: Any]) -> Release? {
        guard let tag = obj["tag_name"] as? String,
              (obj["draft"] as? Bool) != true, (obj["prerelease"] as? Bool) != true else { return nil }
        let assets = obj["assets"] as? [[String: Any]] ?? []
        guard let index = Self.pickAsset(assets.map { ($0["name"] as? String) ?? "" }, rust: ServerCore.bundleDefault == .rust) else { return nil }
        let zip: [String: Any]? = assets[index]
        guard let zip, let s = zip["browser_download_url"] as? String, let assetURL = URL(string: s),
              Self.isOfficialAsset(assetURL) else { return nil }
        let version = tag.hasPrefix("v") || tag.hasPrefix("V") ? String(tag.dropFirst()) : tag
        return Release(version: version, tag: tag,
                       notes: (obj["body"] as? String) ?? "",
                       pageURL: (obj["html_url"] as? String).flatMap(URL.init(string:)),
                       assetURL: assetURL,
                       assetSize: (zip["size"] as? NSNumber)?.intValue ?? 0)
    }

    /// Updates only ever come from this repository's GitHub releases, over HTTPS.
    nonisolated static func isOfficialAsset(_ url: URL) -> Bool {
        url.scheme?.lowercased() == "https" && url.host?.lowercased() == "github.com"
            && url.path.hasPrefix("/ssjflame/Nimbus/releases/download/")
    }

    /// The unpacked app must be Nimbus (same bundle id) at exactly the version the release names, and newer than
    /// this one, so a mislabelled or older build can never be installed over this one.
    nonisolated static func checkUnpacked(_ app: URL, expect version: String, current: String) -> String? {
        guard let info = NSDictionary(contentsOf: app.appendingPathComponent("Contents/Info.plist")) else {
            return "The update doesn't look like a Mac app."
        }
        let mine = Bundle.main.bundleIdentifier ?? "app.nimbus.Nimbus"
        guard (info["CFBundleIdentifier"] as? String) == mine else { return "The update isn't Nimbus, so it wasn't installed." }
        let v = (info["CFBundleShortVersionString"] as? String) ?? ""
        if !v.isEmpty, v != version { return "The update says it's \(v), not \(version), so it wasn't installed." }
        if !isNewer(version, than: current) { return "That version isn't newer than this one, so it wasn't installed." }
        return nil
    }

    /// Which release file is the Mac app. Releases also carry other things (the Android .apk, maybe Windows or
    /// Linux builds later), so go by name: exactly "Nimbus.app.zip", else a zip that says it's the Mac app.
    /// Never "the first zip". The Rust flavour (Nimbus-rust.app.zip, Rust core by default) updates to its own flavour.
    nonisolated static func pickAsset(_ names: [String], rust: Bool = false) -> Int? {
        if rust, let i = names.firstIndex(of: "Nimbus-rust.app.zip") { return i }
        if !rust, let i = names.firstIndex(of: "Nimbus-python.app.zip") { return i }   // names if releases ever split by core
        if let i = names.firstIndex(of: "Nimbus.app.zip") { return i }
        let lower = names.map { $0.lowercased() }
        // never hop flavours by accident: a Python install must not pick the Rust zip (or the reverse)
        let sameFlavour: (String) -> Bool = { rust ? true : !$0.contains("rust") }
        if let i = lower.firstIndex(where: { $0.hasSuffix(".app.zip") && $0.contains("nimbus") && sameFlavour($0) }) { return i }
        return lower.firstIndex { $0.hasSuffix(".zip") && $0.contains("nimbus") && ($0.contains("mac") || $0.contains("darwin")) && sameFlavour($0) }
    }

    /// Compares dotted version numbers: "0.10.0" > "0.9.3".
    nonisolated static func isNewer(_ a: String, than b: String) -> Bool {
        func parts(_ v: String) -> [Int] {
            v.split(whereSeparator: { $0 == "." || $0 == "-" || $0 == "+" }).prefix(3).map { Int($0) ?? 0 }
        }
        let x = parts(a), y = parts(b)
        for i in 0..<max(x.count, y.count) {
            let l = i < x.count ? x[i] : 0, r = i < y.count ? y[i] : 0
            if l != r { return l > r }
        }
        return false
    }

    // MARK: installing

    func installUpdate() {
        guard let release else { return }
        let appURL = Bundle.main.bundleURL
        if appURL.path.contains("/AppTranslocation/") {
            phase = .failed("Move Nimbus.app into your Applications folder first (macOS is running it from a temporary copy), then try again.")
            return
        }
        guard FileManager.default.isWritableFile(atPath: appURL.deletingLastPathComponent().path) else {
            phase = .failed("Nimbus can't replace itself in \(appURL.deletingLastPathComponent().path). Move it to your Applications folder and try again.")
            return
        }
        stuck = false
        step = ""
        UpdaterLog.write("update: \(Self.currentVersion) -> \(release.version), downloading \(release.assetURL.lastPathComponent) into \(appURL.path)")
        phase = .downloading(0)
        let task = URLSession.shared.downloadTask(with: release.assetURL) { [weak self] tempURL, response, error in
            // Move the file before this callback returns — URLSession deletes it afterwards.
            var kept: URL?
            if let tempURL {
                let dest = FileManager.default.temporaryDirectory.appendingPathComponent("Nimbus-update-\(UUID().uuidString).zip")
                if (try? FileManager.default.moveItem(at: tempURL, to: dest)) != nil { kept = dest }
            }
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            let message = error?.localizedDescription
            let cancelled = (error as? URLError)?.code == .cancelled
            Task { @MainActor in
                guard let self else { return }
                self.progressObservation?.invalidate()
                self.progressObservation = nil
                self.downloadTask = nil
                if cancelled { if let kept { try? FileManager.default.removeItem(at: kept) }; return }   // Cancel button
                guard let kept, status == 200 else {
                    if let kept { try? FileManager.default.removeItem(at: kept) }
                    self.fail("Download failed\(message.map { ": \($0)" } ?? " (status \(status))").")
                    return
                }
                self.phase = .installing
                await self.prepareAndSwap(zip: kept, appURL: appURL)
            }
        }
        progressObservation = task.progress.observe(\.fractionCompleted) { [weak self] progress, _ in
            let fraction = progress.fractionCompleted
            Task { @MainActor in
                guard let self, case .downloading = self.phase else { return }
                self.phase = .downloading(fraction)
            }
        }
        downloadTask = task
        task.resume()
    }

    func cancelDownload() {
        downloadTask?.cancel()
        downloadTask = nil
        if let release { phase = .available(release) } else { phase = .idle }
    }

    private func fail(_ message: String) {
        UpdaterLog.write("update failed: \(message)")
        step = ""
        phase = .failed(message)
    }

    private func prepareAndSwap(zip: URL, appURL: URL) async {
        let workDir = FileManager.default.temporaryDirectory.appendingPathComponent("Nimbus-update-\(UUID().uuidString)", isDirectory: true)

        step = "Unpacking the update…"
        UpdaterLog.write("update: unpacking")
        let unpacked: Result<URL, UpdateError> = await Task.detached(priority: .userInitiated) {
            do {
                try FileManager.default.createDirectory(at: workDir, withIntermediateDirectories: true)
                let unzip = Shell.run("/usr/bin/ditto", ["-x", "-k", zip.path, workDir.path], timeout: 120)
                guard unzip.ok else { throw UpdateError("Couldn't unpack the update: \(unzip.output)") }
                guard let newApp = Self.findApp(in: workDir) else { throw UpdateError("The download didn't contain Nimbus.app.") }
                try? FileManager.default.removeItem(at: zip)
                return .success(newApp)
            } catch let e as UpdateError {
                return .failure(e)
            } catch {
                return .failure(UpdateError(error.localizedDescription))
            }
        }.value
        guard case .success(let newApp) = unpacked else {
            if case .failure(let e) = unpacked { fail(e.message) }
            return
        }

        step = "Checking the update…"
        UpdaterLog.write("update: checking signature")
        let verify = await Task.detached(priority: .userInitiated) {
            Shell.run("/usr/bin/codesign", ["--verify", "--deep", "--strict", newApp.path], timeout: 90)
        }.value
        guard verify.ok else {
            fail("The update's signature didn't check out, so it wasn't installed.\n\(verify.output)")
            return
        }
        guard let expected = release?.version else {
            fail("Lost track of which update was being installed. Check for updates again.")
            return
        }
        if let problem = Self.checkUnpacked(newApp, expect: expected, current: Self.currentVersion) {
            UpdaterLog.write("update: refused: \(problem)")
            fail(problem)
            return
        }

        step = "Closing Nimbus…"
        do {
            let flag = workDir.appendingPathComponent("cancel")
            cancelFlag = flag
            try launchSwapHelper(newApp: newApp, appURL: appURL, cancelFlag: flag)
        } catch {
            fail("Couldn't start the installer: \(error.localizedDescription)")
            return
        }
        UpdaterLog.write("update: installer waiting; asking Nimbus to quit")
        watchForStuckQuit()
        window?.orderOut(nil)           // nothing of ours left on screen that could hold the quit up
        NSApp.terminate(nil)            // stops the server (and Drive if we mounted it), then the helper swaps
        // terminate only comes back when quitting was called off ("Keep Encoding"). Tell the installer to stand
        // down straight away and offer the update again.
        UpdaterLog.write("update: quit was cancelled; standing the installer down")
        try? Data().write(to: workDir.appendingPathComponent("cancel"))
        cancelFlag = nil
        step = ""
        stuck = false
        if let release { phase = .available(release) } else { phase = .idle }
        showWindow()
    }

    /// Quitting is normally over in a second or two, and AppDelegate forces it after 12 s. If Nimbus is somehow
    /// still open well after the quit was confirmed, say so and offer a way out instead of spinning forever.
    private func watchForStuckQuit() {
        Task { @MainActor in
            for _ in 0..<600 {
                try? await Task.sleep(nanoseconds: 1_000_000_000)
                guard case .installing = self.phase, self.cancelFlag != nil else { return }
                if let at = QuitGate.shared.confirmedAt, Date().timeIntervalSince(at) > 20 {
                    UpdaterLog.write("update: Nimbus still open 20 s after quitting was confirmed")
                    self.stuck = true
                    self.step = "Nimbus didn't close by itself."
                    self.showWindow()
                    return
                }
            }
        }
    }

    /// "Quit and Install": leave right now. The installer is still waiting and swaps the app as soon as we're gone;
    /// the bundled server stops by itself when the app disappears.
    func quitAndInstall() {
        UpdaterLog.write("update: Quit and Install pressed; exiting")
        exit(0)
    }

    nonisolated private static func findApp(in dir: URL) -> URL? {
        let direct = dir.appendingPathComponent("Nimbus.app")
        if FileManager.default.fileExists(atPath: direct.appendingPathComponent("Contents/Info.plist").path) { return direct }
        let items = (try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? []
        return items.first { $0.pathExtension == "app" }
    }

    /// Waits for Nimbus to quit, moves the old app to the Trash, copies the new one in and reopens it.
    private func launchSwapHelper(newApp: URL, appURL: URL, cancelFlag: URL) throws {
        let script = """
        #!/bin/bash
        PID="$1"; NEW="$2"; DEST="$3"; CANCEL="$4"; LOG="$5"
        say() { echo "$(date '+%Y-%m-%d %H:%M:%S') installer: $*" >> "$LOG" 2>/dev/null; }
        say "waiting for Nimbus ($PID) to quit"
        # Up to 10 minutes: the "Quit while encoding?" question may be sitting on screen.
        for _ in $(seq 1 3000); do
          kill -0 "$PID" 2>/dev/null || break
          [ -e "$CANCEL" ] && break
          sleep 0.2
        done
        # Nimbus didn't quit (quitting was cancelled): never swap the app out from under a running copy.
        if kill -0 "$PID" 2>/dev/null; then say "Nimbus is still running; nothing changed"; rm -rf "$(dirname "$NEW")"; rm -f "$0"; exit 0; fi
        STAMP="$(date +%Y%m%d-%H%M%S)"
        TRASH="$HOME/.Trash/Nimbus $STAMP.app"
        if [ -d "$DEST" ]; then mv "$DEST" "$TRASH" || { say "could not move the old app aside"; open "$DEST"; exit 1; }; fi
        if /usr/bin/ditto "$NEW" "$DEST"; then
          /usr/bin/xattr -dr com.apple.quarantine "$DEST" 2>/dev/null
          rm -rf "$(dirname "$NEW")"
          say "installed; reopening"
          open "$DEST"
        else
          say "copy failed; putting the old app back"
          rm -rf "$DEST"; mv "$TRASH" "$DEST"; open "$DEST"
        fi
        rm -f "$0"
        """
        let helper = FileManager.default.temporaryDirectory.appendingPathComponent("nimbus-swap-\(UUID().uuidString).sh")
        try script.write(to: helper, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: helper.path)
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/bash")
        p.arguments = [helper.path, String(ProcessInfo.processInfo.processIdentifier), newApp.path, appURL.path,
                       cancelFlag.path, UpdaterLog.url.path]
        p.standardInput = FileHandle.nullDevice
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        try p.run()          // keeps running after Nimbus quits
    }

    // MARK: window

    func showWindow() {
        if window == nil {
            let hosting = NSHostingController(rootView: UpdateView().environmentObject(self))
            let w = NSWindow(contentViewController: hosting)
            w.title = "Nimbus Update"
            w.styleMask = [.titled, .closable, .fullSizeContentView]
            w.titlebarAppearsTransparent = true
            w.titleVisibility = .hidden
            w.isReleasedWhenClosed = false
            w.backgroundColor = Theme.nsBackground
            w.appearance = NSAppearance(named: .darkAqua)
            w.setContentSize(NSSize(width: 520, height: 440))
            w.center()
            window = w
        }
        NSApp.setActivationPolicy(.regular)
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate()
    }

    func closeWindow() {
        window?.close()
        if case .available = phase { return }
        if case .downloading = phase { return }
        phase = .idle
    }
}

/// Plain-text trail of what the updater and the quit path did: ~/Library/Application Support/Nimbus/updater.log
enum UpdaterLog {
    static let url: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support")
        let dir = base.appendingPathComponent("Nimbus", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("updater.log")
    }()

    static func write(_ line: String) {
        let stamp = ISO8601DateFormatter().string(from: Date())
        guard let data = "\(stamp) \(line)\n".data(using: .utf8) else { return }
        if let handle = try? FileHandle(forWritingTo: url) {
            defer { try? handle.close() }
            _ = try? handle.seekToEnd()
            try? handle.write(contentsOf: data)
        } else {
            try? data.write(to: url)
        }
    }
}

struct UpdateError: Error {
    let message: String
    init(_ message: String) { self.message = message }
}

/// The update sheet, styled like the rest of Nimbus.
struct UpdateView: View {
    @EnvironmentObject private var updater: Updater
    @ObservedObject private var theme = ThemeStore.shared

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 14) {
                Image(nsImage: NSApp.applicationIconImage)
                    .resizable()
                    .frame(width: 56, height: 56)
                VStack(alignment: .leading, spacing: 4) {
                    Text(title)
                        .font(.nimbus(20, weight: .bold))
                        .foregroundStyle(Theme.text)
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                    Text("You have \(Updater.currentVersion)")
                        .font(.nimbus(13))
                        .foregroundStyle(Theme.muted)
                }
                Spacer()
            }

            content
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)

            HStack(spacing: 10) {
                Spacer()
                buttons
            }
        }
        .padding(24)
        .padding(.top, 8)
        .frame(width: 520, height: 440)
        .background(Theme.background)
        .preferredColorScheme(.dark)
    }

    private var title: String {
        switch updater.phase {
        case .idle, .checking: return "Checking for updates…"
        case .upToDate: return "Nimbus is up to date"
        case .available(let r): return "Nimbus \(r.version) is available"
        case .downloading: return "Downloading update…"
        case .installing: return "Installing…"
        case .failed: return "Update problem"
        }
    }

    @ViewBuilder
    private var content: some View {
        switch updater.phase {
        case .idle, .checking:
            ProgressView().controlSize(.small).tint(Theme.accent)
        case .upToDate:
            Text("You're on the newest version. Your profiles, progress and keys are kept in ~/Library/Application Support/Nimbus and are never touched by updates.")
                .font(.nimbus(14))
                .foregroundStyle(Theme.muted)
        case .available(let r):
            ScrollView {
                Text(Self.notes(r.notes))
                    .font(.nimbus(13))
                    .foregroundStyle(Theme.text.opacity(0.9))
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .textSelection(.enabled)
                    .padding(14)
            }
            .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(Theme.panel))
        case .downloading(let f):
            VStack(alignment: .leading, spacing: 10) {
                ProgressView(value: f).tint(Theme.accent)
                Text("\(Int((f * 100).rounded()))%")
                    .font(.nimbus(12, weight: .medium).monospacedDigit())
                    .foregroundStyle(Theme.muted)
            }
        case .installing:
            VStack(alignment: .leading, spacing: 10) {
                if !updater.stuck { ProgressView().controlSize(.small).tint(Theme.accent) }
                if !updater.step.isEmpty {
                    Text(updater.step)
                        .font(.nimbus(14, weight: .medium))
                        .foregroundStyle(Theme.text)
                }
                Text(updater.stuck
                     ? "The update is downloaded and ready. Press Quit and Install to close Nimbus now; it reopens on the new version. Or get the app from the download page."
                     : "Nimbus will close and reopen on the new version in a moment.")
                    .font(.nimbus(14))
                    .foregroundStyle(Theme.muted)
            }
        case .failed(let message):
            // a long error (paths, logs) scrolls instead of being cut off by the fixed-size sheet
            ScrollView {
                Text(message)
                    .font(.nimbus(14))
                    .foregroundStyle(Theme.muted)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    @ViewBuilder
    private var buttons: some View {
        switch updater.phase {
        case .available(let r):
            if let page = r.pageURL {
                Button("Release Page") { NSWorkspace.shared.open(page) }
                    .buttonStyle(NimbusButtonStyle(primary: false))
            }
            Button("Later") { updater.closeWindow() }
                .buttonStyle(NimbusButtonStyle(primary: false))
                .keyboardShortcut(.cancelAction)
            Button("Update") { updater.installUpdate() }
                .buttonStyle(NimbusButtonStyle(primary: true))
                .keyboardShortcut(.defaultAction)
        case .downloading:
            Button("Cancel") { updater.cancelDownload() }
                .buttonStyle(NimbusButtonStyle(primary: false))
        case .installing:
            if updater.stuck {
                Button("Open Download Page") { NSWorkspace.shared.open(updater.downloadPage) }
                    .buttonStyle(NimbusButtonStyle(primary: false))
                Button("Quit and Install") { updater.quitAndInstall() }
                    .buttonStyle(NimbusButtonStyle(primary: true))
                    .keyboardShortcut(.defaultAction)
            } else {
                EmptyView()
            }
        case .failed:
            Button("Open Download Page") { NSWorkspace.shared.open(updater.downloadPage) }
                .buttonStyle(NimbusButtonStyle(primary: false))
            Button("Close") { updater.closeWindow() }
                .buttonStyle(NimbusButtonStyle(primary: true))
                .keyboardShortcut(.defaultAction)
        default:
            Button("Close") { updater.closeWindow() }
                .buttonStyle(NimbusButtonStyle(primary: true))
                .keyboardShortcut(.defaultAction)
        }
    }

    /// Release notes are Markdown; show them with inline formatting and line breaks kept.
    static func notes(_ markdown: String) -> AttributedString {
        let text = markdown.isEmpty ? "No release notes." : markdown
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        return (try? AttributedString(markdown: text, options: options)) ?? AttributedString(text)
    }
}
