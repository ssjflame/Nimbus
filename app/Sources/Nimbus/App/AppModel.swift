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
    /// The native player currently shown over the web UI (nil = browsing).
    @Published var player: PlayerModel?
    /// Whether the main window is in macOS full screen.
    @Published var isFullScreen = false
    /// Placeholder for the encoding queue (comes later).
    @Published var encodeJobs: [String] = []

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

    var baseURL: URL? {
        guard let port else { return nil }
        return URL(string: "http://127.0.0.1:\(port)")
    }

    var statusLine: String {
        switch serverState {
        case .idle: return "Nimbus is stopped"
        case .starting: return "Starting Nimbus…"
        case .running(let port, let owned): return owned ? "Running on port \(port)" : "Using the Nimbus already running (port \(port))"
        case .failed: return "Nimbus couldn't start"
        }
    }

    // MARK: lifecycle

    func start() {
        guard !started else { return }
        started = true
        if let saved = NimbusFolder.saved ?? NimbusFolder.autodetect() {
            useFolder(saved)
        } else if let chosen = NimbusFolder.choose() {
            useFolder(chosen)
        } else {
            serverState = .failed("Choose your Nimbus folder (the one with server.py) to get started.")
        }
        healthTimer = Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.server?.healthCheck() }
        }
    }

    func chooseFolder() {
        guard let url = NimbusFolder.choose() else { return }
        server?.stop { [weak self] in self?.useFolder(url) }
        if server == nil { useFolder(url) }
    }

    private func useFolder(_ url: URL) {
        NimbusFolder.saved = url
        folder = url
        let controller = ServerController(folder: url)
        controller.onStateChange = { [weak self] state in
            guard let self else { return }
            self.serverState = state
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

    func restartServer() {
        guard let server else { start(); return }
        serverState = .starting
        server.restart()
    }

    /// Stops what we started (server, Drive) — then quits.
    func shutdown(completion: @escaping () -> Void) {
        PlayerWindowManager.shared.closeAll()
        healthTimer?.invalidate()
        let drive = self.drive
        let finish = {
            DispatchQueue.global(qos: .userInitiated).async {
                drive.unmountIfOurs()
                DispatchQueue.main.async(execute: completion)
            }
        }
        if let server {
            server.stop { finish() }
        } else {
            finish()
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

    func openLog() {
        NSWorkspace.shared.open(ServerController.logURL)
    }

    func openInBrowser() {
        if let baseURL { NSWorkspace.shared.open(baseURL) }
    }

    func revealFolder() {
        if let folder { NSWorkspace.shared.activateFileViewerSelecting([folder]) }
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
    }

    /// When we're using a Nimbus that was already running, make sure it knows about the Drive folder too.
    private func registerDriveWithRunningServer() {
        guard drive.mountedByUs || connectDrive, let baseURL else { return }
        let path = drive.libraryPath.path
        guard FileManager.default.fileExists(atPath: path) else { return }
        Task {
            _ = await HTTP.postJSON(baseURL.appendingPathComponent("api/folders"), body: ["action": "drive", "path": path])
        }
    }
}
