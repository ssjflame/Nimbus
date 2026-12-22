import SwiftUI
import AppKit
import ServiceManagement

/// App-wide state: the Nimbus server, Google Drive, settings and the menu bar.
@MainActor
final class AppModel: ObservableObject {
    static let shared = AppModel()

    @Published private(set) var serverState: ServerController.State = .idle
    @Published private(set) var driveStatus: String = "Google Drive: not connected"
    @Published private(set) var folder: URL?
    @Published var launchAtLogin: Bool = SMAppService.mainApp.status == .enabled {
        didSet { applyLaunchAtLogin() }
    }
    @Published var nativePlayer: Bool = UserDefaults.standard.object(forKey: "nativePlayer") as? Bool ?? true {
        didSet { UserDefaults.standard.set(nativePlayer, forKey: "nativePlayer"); WebBridge.broadcastSettings() }
    }
    @Published var spatialAudio: Bool = UserDefaults.standard.object(forKey: "spatialAudio") as? Bool ?? true {
        didSet { UserDefaults.standard.set(spatialAudio, forKey: "spatialAudio"); PlayerWindowManager.shared.applyAudioSettings() }
    }
    @Published var connectDrive: Bool = UserDefaults.standard.object(forKey: "connectDrive") as? Bool ?? true {
        didSet { UserDefaults.standard.set(connectDrive, forKey: "connectDrive") }
    }
    /// Developer option: run server.py from an external Nimbus folder (its own data/ + config.json) instead of
    /// the copy bundled inside Nimbus.app with data in ~/Library/Application Support/Nimbus.
    @Published var useExternalFolder: Bool = UserDefaults.standard.bool(forKey: "useExternalFolder") {
        didSet {
            guard oldValue != useExternalFolder else { return }
            UserDefaults.standard.set(useExternalFolder, forKey: "useExternalFolder")
            switchSource()
        }
    }
    /// Connected to another server ("client mode"): also keep this Mac's own server running in the background.
    @Published var alsoServeLocally: Bool = UserDefaults.standard.bool(forKey: "alsoServeLocally") {
        didSet {
            guard oldValue != alsoServeLocally else { return }
            UserDefaults.standard.set(alsoServeLocally, forKey: "alsoServeLocally")
            applyAlsoServe()
        }
    }
    /// True while running the server bundled inside the app (the normal, update-friendly setup).
    @Published private(set) var usingBundledServer = false
    /// The core actually running (python / rust) and, when Rust gave up this session, why.
    @Published private(set) var activeCore: ServerCore = .python
    @Published private(set) var coreFallbackReason: String?
    /// The native player currently shown over the web UI (nil = browsing).
    @Published var player: PlayerModel?
    /// Whether the main window is in macOS full screen.
    @Published var isFullScreen = false

    /// Set by the main window so the menu bar / Dock can reopen it.
    var openMainWindowAction: (() -> Void)?
    var launchedHidden = false

    private var server: ServerController?
    private let drive = DriveMount()
    private var healthTimer: Timer?
    private var started = false

    var port: Int? {
        if case .running(let port, _) = serverState { return port }
        return nil
    }

    /// True when this Mac shows another Nimbus server's library instead of its own.
    var isClient: Bool { ClientMode.shared.isClient }

    /// This Mac's own server (nil when it isn't running), whatever the window is showing.
    var localBaseURL: URL? {
        guard let port else { return nil }
        return URL(string: "http://127.0.0.1:\(port)")
    }

    /// The server the window and the player talk to: the connected one in client mode, else this Mac's own.
    var baseURL: URL? {
        if isClient { return ClientMode.shared.activeURL }
        guard let port else { return nil }
        return URL(string: "http://127.0.0.1:\(port)")
    }

    var statusLine: String {
        if isClient {
            let name = ClientMode.shared.serverName
            switch ClientMode.shared.status {
            case .connected: return ClientMode.shared.viaAnywhere ? "Connected to \(name) · Anywhere" : "Connected to \(name)"
            case .unreachable: return "Can't reach \(name)"
            default: return "Connecting to \(name)…"
            }
        }
        switch serverState {
        case .idle: return "Nimbus is stopped"
        case .starting: return "Starting Nimbus…"
        case .running(let port, let owned): return owned ? "Running on port \(port)" : "Using the Nimbus already running (port \(port))"
        case .failed: return "Nimbus couldn't start"
        }
    }

    /// Client mode with "Also use this Mac as a server": how this Mac's own server is doing.
    var ownServerLine: String {
        if let port { return "This Mac's server: port \(port)" }
        return "This Mac's server: starting…"
    }

    // MARK: where things live

    /// The server copied into Nimbus.app/Contents/Resources/server at build time — only used when it understands
    /// NIMBUS_DATA_DIR (otherwise it would write your data inside the app, where an update would wipe it).
    static var bundledServer: URL? {
        guard let url = Bundle.main.resourceURL?.appendingPathComponent("server", isDirectory: true) else { return nil }
        let script = url.appendingPathComponent("server.py")
        if let source = try? String(contentsOf: script, encoding: .utf8), source.contains("NIMBUS_DATA_DIR") { return url }
        // A build without the Python server: the Rust core only needs the web app that sits beside it.
        let webApp = url.appendingPathComponent("static/index.html")
        return ServerCore.rustAvailable && FileManager.default.fileExists(atPath: webApp.path) ? url : nil
    }

    /// ~/Library/Application Support/Nimbus — profiles, progress, keys, caches. Updates never touch it.
    static let dataDirectory: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support")
        return base.appendingPathComponent("Nimbus", isDirectory: true)
    }()

    static var configFile: URL { dataDirectory.appendingPathComponent("config.json") }

    // MARK: lifecycle

    func start() {
        guard !started else { return }
        started = true
        if isClient {
            // Connected to another server: don't run a library server here (unless asked to keep one going).
            ClientMode.shared.begin()
            if alsoServeLocally { startFromPreferredSource() }
        } else {
            startFromPreferredSource()
            EncodeMonitor.shared.start()
        }
        healthTimer = Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.server?.healthCheck() }
        }
    }

    private func startFromPreferredSource() {
        if !useExternalFolder, let bundled = Self.bundledServer {
            useBundledServer(bundled)
        } else if let saved = NimbusFolder.saved ?? NimbusFolder.autodetect() {
            useFolder(saved)
        } else if let chosen = NimbusFolder.choose() {
            useFolder(chosen)
        } else {
            serverState = .failed("Choose your Nimbus folder (the one with the static and data folders) to get started.")
        }
    }

    // MARK: client mode ("Connect to a server")

    /// The page asked to join another server (address + where its page should open, e.g. "#/pair?c=123456").
    @discardableResult
    func connectToServer(_ address: String, hash: String, fingerprint: String = "", more: [String] = []) -> Bool {
        guard ClientMode.shared.connect(to: address, hash: hash, fingerprint: fingerprint, more: more) else { return false }
        enterClientMode()
        return true
    }

    /// The page's "Connect to a server" with only a pairing code. Nil when it worked, else a message for the page.
    func connectToServer(code: String) async -> String? {
        if let failed = await ClientMode.shared.connect(code: code) { return failed }
        enterClientMode()
        return nil
    }

    @discardableResult
    func connectToServer(pairLink: String) -> Bool {
        guard ClientMode.shared.connect(pairLink: pairLink) else { return false }
        enterClientMode()
        return true
    }

    private func enterClientMode() {
        PlayerWindowManager.shared.closeAll()
        EncodeMonitor.shared.stop()
        if !alsoServeLocally, let server {
            self.server = nil
            serverState = .idle
            server.stop {}
        }
        objectWillChange.send()
    }

    /// Back to this Mac's own server. `signOut` also removes this Mac from the other server's device list.
    func leaveServer(signOut: Bool) {
        guard isClient else { return }
        PlayerWindowManager.shared.closeAll()
        ClientMode.shared.leave(signOut: signOut) { [weak self] in
            guard let self else { return }
            self.objectWillChange.send()
            if self.server == nil { self.startFromPreferredSource() }
            EncodeMonitor.shared.start()
        }
    }

    private func applyAlsoServe() {
        guard started, isClient else { return }
        if alsoServeLocally {
            if server == nil { startFromPreferredSource() }
        } else if let server {
            self.server = nil
            serverState = .idle
            server.stop {}
        }
        WebBridge.broadcastClient()
    }

    /// Menu bar → "Connect to a Server…": ask for the address, then open that server's sign-in page.
    func promptConnectToServer() {
        let alert = NSAlert()
        alert.messageText = "Connect to a Nimbus server"
        alert.informativeText = "Enter the server's address (shown on the server under Settings → Devices → Add one of my devices), for example 192.168.1.20:8000."
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 300, height: 24))
        field.placeholderString = "192.168.1.20:8000"
        alert.accessoryView = field
        alert.addButton(withTitle: "Connect")
        alert.addButton(withTitle: "Cancel")
        NSApp.activate()
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        var text = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        if text.lowercased().hasPrefix("nimbus://") {
            if connectToServer(pairLink: text) { showMainWindow() }
            return
        }
        if !text.lowercased().hasPrefix("http://") && !text.lowercased().hasPrefix("https://") { text = "http://" + text }
        if connectToServer(text, hash: "#/signin") {
            showMainWindow()
        } else {
            let bad = NSAlert()
            bad.messageText = "That doesn't look like a server address"
            bad.informativeText = "Use something like 192.168.1.20:8000 or https://nimbus.example.com."
            bad.runModal()
        }
    }

    /// Stop whatever is running and start again from the bundled server / external folder setting.
    private func switchSource() {
        guard started else { return }
        if let server {
            serverState = .starting
            server.stop { [weak self] in self?.startFromPreferredSource() }
        } else {
            startFromPreferredSource()
        }
    }

    /// Developer option: point the app at an external Nimbus folder.
    func chooseFolder() {
        guard let url = NimbusFolder.choose() else { return }
        NimbusFolder.saved = url
        if useExternalFolder {
            if let server { server.stop { [weak self] in self?.useFolder(url) } } else { useFolder(url) }
        } else {
            useExternalFolder = true          // didSet restarts from the folder we just saved
        }
    }

    /// Normal setup: the server inside the app, data in Application Support. The first time, the server copies
    /// profiles/progress/keys over from the old Nimbus folder (NIMBUS_MIGRATE_FROM) — it never deletes them there.
    private func useBundledServer(_ serverDir: URL) {
        let dataDir = Self.dataDirectory
        try? FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true)
        var env = [
            "NIMBUS_DATA_DIR": dataDir.path,
            "NIMBUS_CONFIG": Self.configFile.path,
            "PYTHONDONTWRITEBYTECODE": "1",          // never write __pycache__ inside the signed app bundle
        ]
        let fm = FileManager.default
        let fresh = !fm.fileExists(atPath: Self.configFile.path)
            && !fm.fileExists(atPath: dataDir.appendingPathComponent("profiles.json").path)
        // A copy that started but never finished (quit/crash before the server wrote .migrated.json) carries on:
        // the server only copies what's missing or older, so running it again is safe.
        let unfinished = UserDefaults.standard.string(forKey: "migratedFromFolder") != nil
            && !fm.fileExists(atPath: dataDir.appendingPathComponent(".migrated.json").path)
        if fresh || unfinished, let legacy = NimbusFolder.saved ?? NimbusFolder.autodetect(), legacy.standardizedFileURL != serverDir.standardizedFileURL {
            env["NIMBUS_MIGRATE_FROM"] = legacy.path
            UserDefaults.standard.set(legacy.path, forKey: "migratedFromFolder")
        }
        usingBundledServer = true
        folder = dataDir
        // Both cores copy data over from an old Nimbus folder on this first start (server-rs/src/migrate.rs).
        let core: ServerCore = ServerCore.preferred
        startServer(ServerController(folder: serverDir, dataDir: dataDir, extraEnvironment: env, core: core))
    }

    /// Developer option: run on an external Nimbus folder's data (its data/, config.json and web app). The bundled
    /// Rust core serves it like any other data folder; Python only as the usual fallback.
    private func useFolder(_ url: URL) {
        NimbusFolder.saved = url
        usingBundledServer = false
        folder = url
        startServer(ServerController(folder: url, core: ServerCore.preferred))
    }

    private func startServer(_ controller: ServerController) {
        activeCore = controller.core
        coreFallbackReason = nil
        controller.onCoreFallback = { [weak self] reason in
            guard let self else { return }
            self.activeCore = .python
            self.coreFallbackReason = reason
            WebBridge.broadcastServerCore()
        }
        controller.onStateChange = { [weak self] state in
            guard let self else { return }
            self.serverState = state
            if case .running = state { WebBridge.broadcastServerCore() }
            if case .running(_, let owned) = state, !owned { self.registerDriveWithRunningServer() }
        }
        server = controller
        serverState = .starting
        let drive = self.drive
        let wantDrive = connectDrive
        Task.detached(priority: .userInitiated) {
            var drivePath: String?
            var status = "Google Drive: off"
            if wantDrive {
                switch drive.mount() {
                case .mounted(let path):
                    drivePath = path.path
                    status = "Google Drive: connected"
                case .notConfigured(let why):
                    status = "Google Drive: not set up (\(why))"
                case .failed(let why):
                    status = "Google Drive: \(why)"
                }
            }
            let finalStatus = status
            let finalPath = drivePath
            await MainActor.run {
                self.driveStatus = finalStatus
                controller.driveLibraryPath = finalPath
                controller.start()
            }
        }
    }

    /// Settings → Advanced: what the page shows about the server core.
    var serverCoreInfo: [String: Any] {
        var info: [String: Any] = [
            "chosen": ServerCore.chosen.rawValue,
            "active": activeCore.rawValue,
            "rustAvailable": ServerCore.rustAvailable,
            "bundled": usingBundledServer,
        ]
        if let o = ServerCore.override { info["override"] = o.rawValue }
        if let r = coreFallbackReason { info["fallback"] = r }
        return info
    }

    /// Settings → Advanced "Server core": save the choice and restart this Mac's server with it.
    func setServerCore(_ core: ServerCore) {
        ServerCore.saved = core
        guard usingBundledServer, core != activeCore || coreFallbackReason != nil else { WebBridge.broadcastServerCore(); return }
        switchSource()
    }

    func restartServer() {
        if isClient, server == nil { ClientMode.shared.probe(keepCurrent: false); return }
        guard let server else { start(); return }
        serverState = .starting
        server.restart()
    }

    /// Stops what we started (server, Drive) — then quits.
    func shutdown(completion: @escaping () -> Void) {
        EncodeMonitor.shared.stop()
        PlaybackSleepGuard.shared.releaseAll()
        // Quitting mid-film: closing the player hands the final position to the page, which saves it with the
        // server — give that request a moment before the server is stopped, or the last few seconds are lost.
        let wasPlaying = player != nil
        PlayerWindowManager.shared.closeAll()
        healthTimer?.invalidate()
        let drive = self.drive
        let finish = {
            DispatchQueue.global(qos: .userInitiated).async {
                drive.unmountIfOurs()
                DispatchQueue.main.async(execute: completion)
            }
        }
        guard let server else { finish(); return }
        DispatchQueue.main.asyncAfter(deadline: .now() + (wasPlaying ? 0.6 : 0)) {
            server.stop { finish() }
        }
    }

    // MARK: menu actions

    func showMainWindow() {
        NSApp.setActivationPolicy(.regular)
        if let open = openMainWindowAction {
            open()        // SwiftUI brings the existing window forward or recreates it
        } else if let window = NSApp.windows.first(where: { $0.identifier?.rawValue.hasPrefix("main") == true }) {
            window.makeKeyAndOrderFront(nil)
        }
        NSApp.activate()
    }

    /// Bring the main window forward on the web UI's Encoding page.
    func openEncodingPage() {
        showMainWindow()
        // The window (and its web view) may be recreated by showMainWindow — give it a moment.
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { WebBridge.navigate(hash: "#/encoding") }
    }

    func openLog() {
        NSWorkspace.shared.open(ServerController.logURL)
    }

    func openInBrowser() {
        if let localBaseURL { NSWorkspace.shared.open(localBaseURL) }
    }

    func revealFolder() {
        guard let folder else { return }
        if usingBundledServer {
            NSWorkspace.shared.open(folder)                       // open the data folder itself
        } else {
            NSWorkspace.shared.activateFileViewerSelecting([folder])
        }
    }

    private func applyLaunchAtLogin() {
        do {
            if launchAtLogin {
                if SMAppService.mainApp.status != .enabled { try SMAppService.mainApp.register() }
            } else {
                if SMAppService.mainApp.status == .enabled { try SMAppService.mainApp.unregister() }
            }
        } catch {
            let alert = NSAlert()
            alert.messageText = "Couldn't change “Open at Login”"
            alert.informativeText = error.localizedDescription + "\n\nYou can also add Nimbus in System Settings → General → Login Items."
            alert.runModal()
        }
        WebBridge.broadcastAlwaysOn()   // the Account page's "Open at login" switch follows the menu bar
    }

    /// When we're using a Nimbus that was already running, make sure it knows about the Drive folder too.
    private func registerDriveWithRunningServer() {
        guard drive.mountedByUs || connectDrive, let baseURL = localBaseURL else { return }
        let path = drive.libraryPath.path
        guard FileManager.default.fileExists(atPath: path) else { return }
        Task {
            _ = await HTTP.postJSON(baseURL.appendingPathComponent("api/folders"), body: ["action": "drive", "path": path])
        }
    }
}
