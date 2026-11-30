import Foundation
import Darwin

/// Starts / watches / stops `python3 server.py` from the Nimbus folder.
/// If a Nimbus is already running (e.g. from Terminal) it simply uses that one instead.
final class ServerController: @unchecked Sendable {
    enum State: Equatable {
        case idle
        case starting
        case running(port: Int, owned: Bool)   // owned = we started it (and will stop it on quit)
        case failed(String)
    }

    /// Called on the main thread whenever the state changes.
    var onStateChange: ((State) -> Void)?

    /// Folder containing server.py (the copy bundled inside Nimbus.app, or an external Nimbus folder).
    let folder: URL
    /// Where profiles, progress, keys and caches live. nil = the old layout (folder/data + folder/config.json).
    let dataDir: URL?
    /// Extra environment for server.py (NIMBUS_DATA_DIR, NIMBUS_CONFIG, NIMBUS_MIGRATE_FROM…).
    let extraEnvironment: [String: String]
    var driveLibraryPath: String?                // passed as NIMBUS_DRIVE_PATH so Drive shows up as a library folder

    private let queue = DispatchQueue(label: "nimbus.server", qos: .userInitiated)
    private var process: Process?
    private var wantRunning = false
    private var recentRestarts: [Date] = []
    private var logHandle: FileHandle?
    private(set) var state: State = .idle

    static let logURL: URL = {
        let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/Nimbus")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("server.log")
    }()

    init(folder: URL, dataDir: URL? = nil, extraEnvironment: [String: String] = [:]) {
        self.folder = folder
        self.dataDir = dataDir
        self.extraEnvironment = extraEnvironment
    }

    /// data/run.json — the server writes the port it picked there.
    var runFile: URL {
        (dataDir ?? folder.appendingPathComponent("data")).appendingPathComponent("run.json")
    }

    // MARK: public

    func start() {
        queue.async {
            self.wantRunning = true
            self.launch()
        }
    }

    func restart() {
        stop { [weak self] in self?.start() }
    }

    /// Stops the server if we started it. `completion` runs on the main thread.
    func stop(completion: @escaping () -> Void) {
        queue.async {
            self.wantRunning = false
            if let p = self.process, p.isRunning {
                p.terminate()                                      // SIGTERM → server cleans up data/run.json
                let deadline = Date().addingTimeInterval(4)
                while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
                if p.isRunning { kill(p.processIdentifier, SIGKILL) }
            }
            self.process = nil
            self.set(.idle)
            DispatchQueue.main.async(execute: completion)
        }
    }

    /// Periodic check: if the Nimbus we were using disappears, start our own again.
    func healthCheck() {
        queue.async {
            guard self.wantRunning else { return }
            if case .running(let port, let owned) = self.state, !Self.isNimbus(port: port) {
                if owned, let p = self.process, p.isRunning { return }   // busy, not dead
                self.log("Nimbus on port \(port) stopped answering — starting it again.")
                self.launch()
            }
        }
    }

    // MARK: launching

    private func launch() {
        guard wantRunning else { return }
        if let p = process, p.isRunning { return }
        set(.starting)

        if let port = Self.findRunningNimbus(runFile: runFile) {
            log("Using the Nimbus that's already running on port \(port).")
            set(.running(port: port, owned: false))
            return
        }
        guard Self.serverScript(in: folder) != nil else {
            set(.failed("Couldn't find server.py in \(folder.path)."))
            return
        }
        guard let python = PythonLocator.find() else {
            set(.failed("Python 3 isn't installed. Open Terminal and run:  xcode-select --install"))
            return
        }

        let p = Process()
        p.executableURL = URL(fileURLWithPath: python)
        p.arguments = ["server.py", "--no-browser"]
        p.currentDirectoryURL = folder
        var env = Shell.environment
        if let drive = driveLibraryPath { env["NIMBUS_DRIVE_PATH"] = drive }
        for (k, v) in extraEnvironment { env[k] = v }
        if let dataDir { try? FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true) }
        p.environment = env
        p.standardInput = FileHandle.nullDevice
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        openLog()
        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty else { return }
            self?.writeLog(data)
        }
        p.terminationHandler = { [weak self] proc in
            pipe.fileHandleForReading.readabilityHandler = nil
            self?.queue.async { self?.handleExit(proc) }
        }
        do {
            try p.run()
        } catch {
            set(.failed("Couldn't start Python: \(error.localizedDescription)"))
            return
        }
        process = p
        log("Started server.py with \(python) (pid \(p.processIdentifier)).")

        // Wait until it's answering (data/run.json tells us the port it picked).
        let deadline = Date().addingTimeInterval(30)
        while Date() < deadline {
            guard p.isRunning else { return }                 // exit is handled by handleExit
            let port = Self.runFilePort(runFile) ?? 8080
            if Self.isNimbus(port: port) {
                set(.running(port: port, owned: true))
                return
            }
            Thread.sleep(forTimeInterval: 0.25)
        }
        set(.failed("Nimbus took too long to start. Choose “Show Server Log” in the menu bar to see why."))
    }

    private func handleExit(_ p: Process) {
        guard process === p || process == nil else { return }
        process = nil
        let code = p.terminationStatus
        log("server.py exited with code \(code).")
        guard wantRunning else { set(.idle); return }
        switch code {
        case 10:   // handed off: another Nimbus already runs on that port
            if let port = Self.findRunningNimbus(runFile: runFile) {
                set(.running(port: port, owned: false))
            } else {
                retryLater()
            }
        case 11:
            set(.failed("An older Nimbus is still running (probably in a Terminal window). Close that window, then choose “Restart Server”."))
        case 12:
            set(.failed("Ports 8080–8090 are all in use. Close some apps (or restart your Mac) and choose “Restart Server”."))
        default:
            retryLater()
        }
    }

    private func retryLater() {
        let now = Date()
        recentRestarts = recentRestarts.filter { now.timeIntervalSince($0) < 120 } + [now]
        guard recentRestarts.count <= 5 else {
            set(.failed("Nimbus keeps stopping. Choose “Show Server Log” in the menu bar to see what went wrong."))
            return
        }
        let delay = pow(2.0, Double(recentRestarts.count - 1))
        log("Restarting Nimbus in \(Int(delay)) s…")
        set(.starting)
        queue.asyncAfter(deadline: .now() + delay) { [weak self] in self?.launch() }
    }

    private func set(_ s: State) {
        state = s
        let cb = onStateChange
        DispatchQueue.main.async { cb?(s) }
    }

    // MARK: discovery

    static func serverScript(in folder: URL) -> URL? {
        let url = folder.appendingPathComponent("server.py")
        return FileManager.default.fileExists(atPath: url.path) ? url : nil
    }

    static func runFilePort(_ url: URL) -> Int? {
        guard let data = try? Data(contentsOf: url),
              let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return nil }
        return (obj["port"] as? NSNumber)?.intValue
    }

    static func isNimbus(port: Int) -> Bool {
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/status"),
              let obj = HTTP.getJSONBlocking(url, timeout: 1.5) else { return false }
        return obj["version"] != nil && obj["ffmpeg"] != nil
    }

    static func findRunningNimbus(runFile: URL) -> Int? {
        if let port = runFilePort(runFile), isNimbus(port: port) { return port }
        for port in 8080...8090 where isNimbus(port: port) { return port }
        return nil
    }

    // MARK: log file (~/Library/Logs/Nimbus/server.log)

    private func openLog() {
        if logHandle != nil { return }
        let url = Self.logURL
        if !FileManager.default.fileExists(atPath: url.path) {
            FileManager.default.createFile(atPath: url.path, contents: nil)
        }
        // keep the log small: start fresh when it passes ~5 MB
        if let size = (try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? NSNumber)?.intValue, size > 5_000_000 {
            try? Data().write(to: url)
        }
        logHandle = try? FileHandle(forWritingTo: url)
        _ = try? logHandle?.seekToEnd()
    }

    private let logLock = NSLock()
    private func writeLog(_ data: Data) {
        logLock.lock(); defer { logLock.unlock() }
        logHandle?.write(data)
    }

    func log(_ line: String) {
        openLog()
        let stamp = ISO8601DateFormatter().string(from: Date())
        writeLog(Data("[app \(stamp)] \(line)\n".utf8))
    }
}
