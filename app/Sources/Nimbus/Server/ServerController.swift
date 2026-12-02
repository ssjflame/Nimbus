import Foundation
import Darwin
import CryptoKit

/// Starts / watches / stops this Mac's Nimbus server: the Rust core (nimbus-server), or `python3 server.py` as the fallback.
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

    /// Port of this Mac's own running Nimbus server, 0 while none runs. The web bridge only lets the page served on
    /// exactly this port drive the app — not another app's page on localhost (a torrent client's web UI on 8080…).
    private static let portLock = NSLock()
    private static var runningPort = 0
    static var localPort: Int {
        portLock.lock(); defer { portLock.unlock() }
        return runningPort
    }

    /// Folder containing server.py (the copy bundled inside Nimbus.app, or an external Nimbus folder).
    let folder: URL
    /// Where profiles, progress, keys and caches live. nil = the old layout (folder/data + folder/config.json).
    let dataDir: URL?
    /// Extra environment for server.py (NIMBUS_DATA_DIR, NIMBUS_CONFIG, NIMBUS_MIGRATE_FROM…).
    let extraEnvironment: [String: String]
    var driveLibraryPath: String?                // passed as NIMBUS_DRIVE_PATH so Drive shows up as a library folder
    /// The core this controller runs: Python (server.py) or the Rust port. Falls back to Python on its own when the
    /// Rust core won't start or keeps crashing (`onCoreFallback` says why).
    private(set) var core: ServerCore
    /// Called on the main thread when the Rust core gave up and Python took over.
    var onCoreFallback: ((String) -> Void)?
    private var rustAnswered = false
    /// Why Python is running although Rust was wanted (nil = no fallback). Passed to server.py as NIMBUS_CORE_FALLBACK,
    /// so /api/status and Settings → About say so on every device.
    private var fallbackReason: String?
    private var rustCrashes = 0
    private var abandoned = Set<ObjectIdentifier>()        // processes we gave up on: their exit changes nothing

    private let queue = DispatchQueue(label: "nimbus.server", qos: .userInitiated)
    private var process: Process?
    private var wantRunning = false
    private var recentRestarts: [Date] = []
    private var logHandle: FileHandle?
    private(set) var state: State = .idle
    /// Set at once by `stop()` (not on `queue`), so a launch that's still waiting for the server to answer gives up
    /// right away instead of making Quit / Restart wait up to 30 s behind it.
    private let flagLock = NSLock()
    private var _stopRequested = false
    private var stopRequested: Bool {
        get { flagLock.lock(); defer { flagLock.unlock() }; return _stopRequested }
        set { flagLock.lock(); _stopRequested = newValue; flagLock.unlock() }
    }

    static let logURL: URL = {
        let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/Nimbus")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("server.log")
    }()

    init(folder: URL, dataDir: URL? = nil, extraEnvironment: [String: String] = [:], core: ServerCore = .python) {
        self.folder = folder
        self.dataDir = dataDir
        self.extraEnvironment = extraEnvironment
        self.core = core
    }

    /// data/run.json — the server writes the port it picked there.
    var runFile: URL {
        (dataDir ?? folder.appendingPathComponent("data")).appendingPathComponent("run.json")
    }

    // MARK: public

    func start() {
        stopRequested = false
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
        stopRequested = true
        queue.async {
            self.wantRunning = false
            if let p = self.process, p.isRunning {
                p.terminate()                                      // SIGTERM → server cleans up data/run.json
                let deadline = Date().addingTimeInterval(4)
                while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
                if p.isRunning { kill(p.processIdentifier, SIGKILL) }
                // the Rust core doesn't write run.json itself — we did, so take it away again
                if self.core == .rust, Self.runFilePid(self.runFile) == p.processIdentifier { try? FileManager.default.removeItem(at: self.runFile) }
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
            let bundled = Self.serverVersion(in: folder)
            let status = Self.runningStatus(port: port)
            let running = status.version
            let ours = Self.runFilePort(runFile) == port
            // Ours, but started before this copy of the server was installed (an app update while it kept running):
            // server.py for the Python core, the nimbus-server binary for the Rust core.
            let codeFile = core == .rust ? (ServerCore.rustBinary ?? folder.appendingPathComponent("server.py")) : folder.appendingPathComponent("server.py")
            let stale = ours && (Self.runFileStarted(runFile).map { started in
                Self.modified(codeFile).map { $0.timeIntervalSince1970 > started + 1 } ?? false
            } ?? false)
            // The exact code check: the running server reports a hash of the files it loaded; ours is the hash of the
            // files in this app. Any difference (or a server too old to report one) means it is not this version.
            // Python: a hash of the bundled *.py files; Rust: what the bundled binary says (`nimbus-server --build-id`).
            let bundledBuild = core == .rust ? Self.rustBuildID() : Self.buildID(in: folder)   // python-fallback
            //rust-only: let bundledBuild = Self.rustBuildID()
            let runningCore: ServerCore = status.server == "rust" ? .rust : .python
            // The other core is running (you just switched in Settings → Advanced): stop it and start this one.
            let otherCore = status.answered && runningCore != core
            // Same core but other code (an update installed while the old one kept running): replace it.
            let differentCode = runningCore == core && bundledBuild != nil && status.answered && status.build != bundledBuild
            let older = (bundled != nil && running != nil && running! < bundled!)
            if older || stale || differentCode || otherCore {
                // Another version is still answering — typically left behind by an update, a crash or a force quit.
                // Using it would run old code against your data (pages then fail with "Unknown endpoint"), so stop it.
                var pids: [Int32] = []
                if ours, let pid = Self.runFilePid(runFile) { pids.append(pid) }
                for pid in Self.listeners(port: port) where !pids.contains(pid) { pids.append(pid) }
                var stopped = false
                for pid in pids where Self.isNimbusServer(pid: pid) {
                    log("Stopping another Nimbus server (pid \(pid), \(runningCore.rawValue) core, build \(status.build ?? "none"), v\(running.map(String.init) ?? "?")) — this app wants the \(core.rawValue) core, build \(bundledBuild ?? "?").")
                    Self.terminate(pid: pid)
                    stopped = true
                }
                if !stopped || Self.isNimbus(port: port) {
                    set(.failed("Another version of Nimbus is still running on port \(port) (probably in a Terminal window). Close it, then choose “Restart Server”."))
                    return
                }
            } else {
                log("Using the Nimbus that's already running on port \(port).")
                set(.running(port: port, owned: false))
                return
            }
        }
        if core == .rust {
            launchRust()
            return
        }
        // >>> python-fallback (tools/python-free.sh deletes these blocks)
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
        if let why = fallbackReason { env["NIMBUS_CORE_FALLBACK"] = why }
        // The server quits by itself if this app disappears without stopping it (crash, force quit), so it can
        // never be left running an old version after an update.
        env["NIMBUS_PARENT_PID"] = String(ProcessInfo.processInfo.processIdentifier)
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
            if stopRequested { return }                       // Quit / Restart: stop() takes it from here
            let port = Self.runFilePort(runFile) ?? 8080
            if Self.isNimbus(port: port) {
                set(.running(port: port, owned: true))
                return
            }
            Thread.sleep(forTimeInterval: 0.25)
        }
        set(.failed("Nimbus took too long to start. Choose “Show Server Log” in the menu bar to see why."))
        // <<< python-fallback
        //rust-only: launchRust()
    }

    // MARK: the Rust core

    /// Starts Resources/server-rs/nimbus-server on a free port 8080–8090. It reads the same data folder and config
    /// as server.py (NIMBUS_DATA_DIR / NIMBUS_CONFIG) and serves the same web app (NIMBUS_STATIC).
    private func launchRust() {
        guard let bin = ServerCore.rustBinary else {
            fallBack("this build doesn't include the Rust core")
            return
        }
        guard let port = Self.freePort() else {
            set(.failed("Ports 8080–8090 are all in use. Close some apps (or restart your Mac) and choose “Restart Server”."))
            return
        }
        rustAnswered = false
        let p = Process()
        p.executableURL = bin
        p.arguments = []
        p.currentDirectoryURL = dataDir ?? folder
        var env = Shell.environment
        for (k, v) in extraEnvironment { env[k] = v }
        if dataDir == nil {
            env["NIMBUS_DATA_DIR"] = folder.appendingPathComponent("data").path
            env["NIMBUS_CONFIG"] = folder.appendingPathComponent("config.json").path
        }
        env["PORT"] = String(port)
        env["NIMBUS_STATIC"] = folder.appendingPathComponent("static").path
        if let drive = driveLibraryPath { env["NIMBUS_DRIVE_PATH"] = drive }   // Google Drive as a library folder, as for server.py
        env["NIMBUS_PARENT_PID"] = String(ProcessInfo.processInfo.processIdentifier)
        if let dataDir { try? FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true) }
        p.environment = env
        guard spawn(p) else {
            fallBack("the Rust core couldn't be started")
            return
        }
        log("Started the Rust core (\(bin.path), pid \(p.processIdentifier)) on port \(port).")
        let run: [String: Any] = ["port": port, "pid": Int(p.processIdentifier), "started": Date().timeIntervalSince1970, "core": "rust"]
        if let data = try? JSONSerialization.data(withJSONObject: run) { try? data.write(to: runFile, options: .atomic) }

        let deadline = Date().addingTimeInterval(20)
        while Date() < deadline {
            guard p.isRunning else { return }                 // handleExit falls back
            if stopRequested { return }
            if Self.isNimbus(port: port) {
                rustAnswered = true
                set(.running(port: port, owned: true))
                return
            }
            Thread.sleep(forTimeInterval: 0.2)
        }
        abandoned.insert(ObjectIdentifier(p))                 // handleExit ignores this one now
        process = nil
        p.terminate()
        fallBack("the Rust core didn't answer within 20 seconds")
    }

    /// Give up on the Rust core for this session and start the Python server instead.
    private func fallBack(_ reason: String) {
        Self.recordFallback(reason, dataDir: dataDir ?? folder.appendingPathComponent("data"))
        // >>> python-fallback
        log("Falling back to the Python core: \(reason).")
        core = .python
        fallbackReason = reason
        let cb = onCoreFallback
        DispatchQueue.main.async { cb?(reason) }
        launch()
        // <<< python-fallback
        //rust-only: log("The server couldn't start: \(reason).")
        //rust-only: set(.failed("Nimbus couldn't start its server (\(reason)). Choose “Show Server Log” in the menu bar to see why."))
    }

    /// Every fallback is kept (newest last, capped) in data/core-fallback.log, so a report can say what happened.
    static func recordFallback(_ reason: String, dataDir: URL) {
        let url = dataDir.appendingPathComponent("core-fallback.log")
        let stamp = ISO8601DateFormatter().string(from: Date())
        var lines = ((try? String(contentsOf: url, encoding: .utf8)) ?? "").split(separator: "\n").map(String.init)
        lines.append("\(stamp) \(reason)")
        try? FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true)
        try? (lines.suffix(50).joined(separator: "\n") + "\n").write(to: url, atomically: true, encoding: .utf8)
    }

    /// Runs `p` with its output going to the server log. false if it couldn't be started.
    private func spawn(_ p: Process) -> Bool {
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
            log("Couldn't start \(p.executableURL?.lastPathComponent ?? "server"): \(error.localizedDescription)")
            return false
        }
        process = p
        return true
    }

    /// First port in 8080–8090 that nothing listens on.
    static func freePort() -> Int? {
        for port in 8080...8090 where listeners(port: port).isEmpty && !isNimbus(port: port) { return port }
        return nil
    }

    private func handleExit(_ p: Process) {
        if abandoned.remove(ObjectIdentifier(p)) != nil {
            if Self.runFilePid(runFile) == p.processIdentifier { try? FileManager.default.removeItem(at: runFile) }
            return
        }
        guard process === p || process == nil else { return }
        process = nil
        let code = p.terminationStatus
        if core == .rust {
            log("nimbus-server (Rust core) exited with code \(code).")
            if Self.runFilePid(runFile) == p.processIdentifier { try? FileManager.default.removeItem(at: runFile) }
            guard wantRunning else { set(.idle); return }
            if !rustAnswered {
                fallBack("the Rust core stopped while starting (exit code \(code))")
                return
            }
            rustCrashes += 1
            if rustCrashes >= 2 {
                fallBack("the Rust core stopped unexpectedly twice")
                return
            }
            retryLater()
            return
        }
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
        Self.portLock.lock()
        if case .running(let port, _) = s { Self.runningPort = port }
        Self.portLock.unlock()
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

    static func runFilePid(_ url: URL) -> Int32? {
        guard let data = try? Data(contentsOf: url),
              let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let pid = (obj["pid"] as? NSNumber)?.int32Value, pid > 1 else { return nil }
        return pid
    }

    static func runFileStarted(_ url: URL) -> Double? {
        guard let data = try? Data(contentsOf: url),
              let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return nil }
        return (obj["started"] as? NSNumber)?.doubleValue
    }

    static func modified(_ url: URL) -> Date? {
        (try? FileManager.default.attributesOfItem(atPath: url.path))?[.modificationDate] as? Date
    }

    /// `APP_VERSION = N` in a server.py (the API version the page and server agree on).
    static func serverVersion(in folder: URL) -> Int? {
        guard let source = try? String(contentsOf: folder.appendingPathComponent("server.py"), encoding: .utf8) else { return nil }
        for line in source.split(separator: "\n", omittingEmptySubsequences: false).prefix(400) where line.hasPrefix("APP_VERSION") {
            let digits = line.drop(while: { !$0.isNumber }).prefix(while: { $0.isNumber })
            return Int(digits)
        }
        return nil
    }

    static func runningVersion(port: Int) -> Int? {
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/status"),
              let obj = HTTP.getJSONBlocking(url, timeout: 1.5) else { return nil }
        return (obj["version"] as? NSNumber)?.intValue
    }

    /// What a running server says about itself: API version and the hash of the code it loaded (nil on old servers).
    static func runningStatus(port: Int) -> (answered: Bool, version: Int?, build: String?, server: String?) {
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/status"),
              let obj = HTTP.getJSONBlocking(url, timeout: 2.5) else { return (false, nil, nil, nil) }
        return (true, (obj["version"] as? NSNumber)?.intValue, obj["build"] as? String, obj["server"] as? String)
    }

    /// The bundled Rust core's build id (a hash of its sources, baked in at compile time); nil when there is no
    /// binary or it is too old to know the flag (it would then start a server, so it is killed after the timeout).
    static func rustBuildID() -> String? {
        guard let bin = ServerCore.rustBinary else { return nil }
        let r = Shell.run(bin.path, ["--build-id"], timeout: 3)
        let out = r.output.trimmingCharacters(in: .whitespacesAndNewlines)
        return r.ok && out.hasPrefix("rust-") && !out.contains(" ") && out.count <= 40 ? out : nil
    }

    // >>> python-fallback
    /// Same recipe as server/diag.py build_id(): SHA-256 over every *.py in the server folder, sorted by name,
    /// as name + NUL + bytes + NUL; first 16 hex characters.
    static func buildID(in folder: URL) -> String? {
        guard let names = try? FileManager.default.contentsOfDirectory(atPath: folder.path) else { return nil }
        let py = names.filter { $0.hasSuffix(".py") }.sorted { Array($0.utf8).lexicographicallyPrecedes(Array($1.utf8)) }
        guard py.contains("server.py"), py.contains("diag.py") else { return nil }   // older bundles: no build check
        var hasher = SHA256()
        for name in py {
            var isDir: ObjCBool = false
            let path = folder.appendingPathComponent(name).path
            guard FileManager.default.fileExists(atPath: path, isDirectory: &isDir), !isDir.boolValue,
                  let data = FileManager.default.contents(atPath: path) else { continue }
            hasher.update(data: Data(name.utf8))
            hasher.update(data: Data([0]))
            hasher.update(data: data)
            hasher.update(data: Data([0]))
        }
        let hex = hasher.finalize().map { String(format: "%02x", $0) }.joined()
        return String(hex.prefix(16))
    }
    // <<< python-fallback

    /// Processes listening on a local TCP port.
    static func listeners(port: Int) -> [Int32] {
        let r = Shell.run("/usr/sbin/lsof", ["-nP", "-tiTCP:\(port)", "-sTCP:LISTEN"], timeout: 5)
        guard r.ok else { return [] }
        return r.output.split(whereSeparator: { $0 == "\n" || $0 == " " }).compactMap { Int32($0) }.filter { $0 > 1 }
    }

    /// A Python running a Nimbus server.py, or the Rust core's nimbus-server (never signal anything else).
    static func isNimbusServer(pid: Int32) -> Bool {
        if isRustCore(pid: pid) { return true }
        // >>> python-fallback
        guard isPython(pid: pid) else { return false }
        let r = Shell.run("/bin/ps", ["-p", String(pid), "-o", "command="], timeout: 5)
        return r.ok && r.output.contains("server.py")
        // <<< python-fallback
        //rust-only: return false
    }

    static func isRustCore(pid: Int32) -> Bool {
        guard kill(pid, 0) == 0 else { return false }
        let r = Shell.run("/bin/ps", ["-p", String(pid), "-o", "comm="], timeout: 5)
        let comm = r.output.trimmingCharacters(in: .whitespacesAndNewlines)
        return r.ok && (comm == "nimbus-server" || comm.hasSuffix("/nimbus-server"))
    }

    // >>> python-fallback
    /// Only ever signal a process that really is a Python (a stale run.json pid may belong to something else now).
    static func isPython(pid: Int32) -> Bool {
        guard kill(pid, 0) == 0 else { return false }
        let r = Shell.run("/bin/ps", ["-p", String(pid), "-o", "comm="], timeout: 5)
        return r.ok && r.output.lowercased().contains("python")
    }
    // <<< python-fallback

    static func terminate(pid: Int32) {
        kill(pid, SIGTERM)
        let deadline = Date().addingTimeInterval(4)
        while kill(pid, 0) == 0 && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
        if kill(pid, 0) == 0 { kill(pid, SIGKILL); Thread.sleep(forTimeInterval: 0.3) }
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
