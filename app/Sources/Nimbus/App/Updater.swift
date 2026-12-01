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
        let zip = assets.first { ($0["name"] as? String) == "Nimbus.app.zip" }
            ?? assets.first { (($0["name"] as? String) ?? "").lowercased().hasSuffix(".zip") }
        guard let zip, let s = zip["browser_download_url"] as? String, let assetURL = URL(string: s) else { return nil }
        let version = tag.hasPrefix("v") || tag.hasPrefix("V") ? String(tag.dropFirst()) : tag
        return Release(version: version, tag: tag,
                       notes: (obj["body"] as? String) ?? "",
                       pageURL: (obj["html_url"] as? String).flatMap(URL.init(string:)),
                       assetURL: assetURL,
                       assetSize: (zip["size"] as? NSNumber)?.intValue ?? 0)
    }

    /// Compares dotted version numbers: "0.10.0" > "0.9.3".
    static func isNewer(_ a: String, than b: String) -> Bool {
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
                    self.phase = .failed("Download failed\(message.map { ": \($0)" } ?? " (status \(status))").")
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

    private func prepareAndSwap(zip: URL, appURL: URL) async {
        let workDir = FileManager.default.temporaryDirectory.appendingPathComponent("Nimbus-update-\(UUID().uuidString)", isDirectory: true)
        let result: Result<URL, UpdateError> = await Task.detached(priority: .userInitiated) {
            do {
                try FileManager.default.createDirectory(at: workDir, withIntermediateDirectories: true)
                let unzip = Shell.run("/usr/bin/ditto", ["-x", "-k", zip.path, workDir.path], timeout: 300)
                guard unzip.ok else { throw UpdateError("Couldn't unpack the update: \(unzip.output)") }
                guard let newApp = Self.findApp(in: workDir) else { throw UpdateError("The download didn't contain Nimbus.app.") }
                let verify = Shell.run("/usr/bin/codesign", ["--verify", "--deep", "--strict", newApp.path], timeout: 120)
                guard verify.ok else { throw UpdateError("The update's signature didn't check out, so it wasn't installed.\n\(verify.output)") }
                try? FileManager.default.removeItem(at: zip)
                return .success(newApp)
            } catch let e as UpdateError {
                return .failure(e)
            } catch {
                return .failure(UpdateError(error.localizedDescription))
            }
        }.value

        switch result {
        case .failure(let e):
            phase = .failed(e.message)
        case .success(let newApp):
            do {
                try launchSwapHelper(newApp: newApp, appURL: appURL)
                NSApp.terminate(nil)            // stops the server (and Drive if we mounted it), then the helper swaps
                // Still here a while later = quitting was cancelled ("Keep Encoding"). The helper gives up without
                // touching anything once its wait runs out, so let the update be tried again.
                try? await Task.sleep(nanoseconds: 75_000_000_000)
                if case .installing = phase, let release {
                    phase = .available(release)
                }
            } catch {
                phase = .failed("Couldn't start the installer: \(error.localizedDescription)")
            }
        }
    }

    nonisolated private static func findApp(in dir: URL) -> URL? {
        let direct = dir.appendingPathComponent("Nimbus.app")
        if FileManager.default.fileExists(atPath: direct.appendingPathComponent("Contents/Info.plist").path) { return direct }
        let items = (try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? []
        return items.first { $0.pathExtension == "app" }
    }

    /// Waits for Nimbus to quit, moves the old app to the Trash, copies the new one in and reopens it.
    private func launchSwapHelper(newApp: URL, appURL: URL) throws {
        let script = """
        #!/bin/bash
        PID="$1"; NEW="$2"; DEST="$3"
        for _ in $(seq 1 300); do kill -0 "$PID" 2>/dev/null || break; sleep 0.2; done
        # Nimbus didn't quit (quitting was cancelled): never swap the app out from under a running copy.
        if kill -0 "$PID" 2>/dev/null; then rm -rf "$(dirname "$NEW")"; rm -f "$0"; exit 0; fi
        STAMP="$(date +%Y%m%d-%H%M%S)"
        TRASH="$HOME/.Trash/Nimbus $STAMP.app"
        if [ -d "$DEST" ]; then mv "$DEST" "$TRASH" || { open "$DEST"; exit 1; }; fi
        if /usr/bin/ditto "$NEW" "$DEST"; then
          /usr/bin/xattr -dr com.apple.quarantine "$DEST" 2>/dev/null
          rm -rf "$(dirname "$NEW")"
          open "$DEST"
        else
          rm -rf "$DEST"; mv "$TRASH" "$DEST"; open "$DEST"
        fi
        rm -f "$0"
        """
        let helper = FileManager.default.temporaryDirectory.appendingPathComponent("nimbus-swap-\(UUID().uuidString).sh")
        try script.write(to: helper, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: helper.path)
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/bash")
        p.arguments = [helper.path, String(ProcessInfo.processInfo.processIdentifier), newApp.path, appURL.path]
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
                        .font(.system(size: 20, weight: .bold))
                        .foregroundStyle(Theme.text)
                    Text("You have \(Updater.currentVersion)")
                        .font(.system(size: 13))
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
                .font(.system(size: 14))
                .foregroundStyle(Theme.muted)
        case .available(let r):
            ScrollView {
                Text(Self.notes(r.notes))
                    .font(.system(size: 13))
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
                    .font(.system(size: 12, weight: .medium).monospacedDigit())
                    .foregroundStyle(Theme.muted)
            }
        case .installing:
            VStack(alignment: .leading, spacing: 10) {
                ProgressView().controlSize(.small).tint(Theme.accent)
                Text("Nimbus will close and reopen on the new version in a moment.")
                    .font(.system(size: 14))
                    .foregroundStyle(Theme.muted)
            }
        case .failed(let message):
            Text(message)
                .font(.system(size: 14))
                .foregroundStyle(Theme.muted)
                .textSelection(.enabled)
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
            EmptyView()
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
