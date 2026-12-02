import Foundation

/// Small helpers for running command-line tools (python3, rclone, mount…) from the app.
enum Shell {
    /// Extra places Homebrew / rclone / ffmpeg live — apps launched from Finder don't get the Terminal PATH.
    static let extraPaths: [String] = {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        // an ffmpeg/ffprobe shipped inside the app (Contents/Resources/ffmpeg) wins, so a fresh Mac converts with no Homebrew
        let bundled = Bundle.main.resourcePath.map { ($0 as NSString).appendingPathComponent("ffmpeg") }
        let shipped = bundled.flatMap { FileManager.default.isExecutableFile(atPath: ($0 as NSString).appendingPathComponent("ffmpeg")) ? [$0] : nil } ?? []
        return shipped + ["/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "\(home)/bin", "\(home)/.local/bin"]
    }()

    static var environment: [String: String] {
        var env = ProcessInfo.processInfo.environment
        let current = env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin"
        env["PATH"] = (extraPaths + [current]).joined(separator: ":")
        env["PYTHONUNBUFFERED"] = "1"
        return env
    }

    /// First executable called `name` in our PATH.
    static func which(_ name: String) -> String? {
        let fm = FileManager.default
        let dirs = environment["PATH"]?.split(separator: ":").map(String.init) ?? []
        for dir in dirs {
            let path = (dir as NSString).appendingPathComponent(name)
            if fm.isExecutableFile(atPath: path) { return path }
        }
        return nil
    }

    private final class Collector: @unchecked Sendable {
        private let lock = NSLock()
        private var data = Data()
        func append(_ d: Data) { lock.lock(); data.append(d); lock.unlock() }
        var string: String { lock.lock(); defer { lock.unlock() }; return String(decoding: data, as: UTF8.self) }
    }

    struct Result {
        let code: Int32
        let output: String
        var ok: Bool { code == 0 }
    }

    /// Runs a tool and waits (with a timeout). Call off the main thread.
    @discardableResult
    static func run(_ executable: String, _ arguments: [String], cwd: URL? = nil, timeout: TimeInterval = 30) -> Result {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = arguments
        process.environment = environment
        if let cwd { process.currentDirectoryURL = cwd }
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        process.standardInput = FileHandle.nullDevice
        let collector = Collector()
        pipe.fileHandleForReading.readabilityHandler = { handle in
            let chunk = handle.availableData
            if !chunk.isEmpty { collector.append(chunk) }
        }
        do {
            try process.run()
        } catch {
            pipe.fileHandleForReading.readabilityHandler = nil
            return Result(code: -1, output: error.localizedDescription)
        }
        let deadline = Date().addingTimeInterval(timeout)
        while process.isRunning && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.05)
        }
        if process.isRunning {
            // Timed out. Ask nicely, then insist — and never wait forever: a tool stuck inside the kernel
            // (umount on a dead network mount) ignores both, and used to hang whoever called us (quitting, updating).
            process.terminate()
            let soft = Date().addingTimeInterval(2)
            while process.isRunning && Date() < soft { Thread.sleep(forTimeInterval: 0.05) }
            if process.isRunning { kill(process.processIdentifier, SIGKILL) }
            let hard = Date().addingTimeInterval(3)
            while process.isRunning && Date() < hard { Thread.sleep(forTimeInterval: 0.05) }
            if process.isRunning {
                pipe.fileHandleForReading.readabilityHandler = nil
                return Result(code: -1, output: collector.string + "\n(timed out and would not stop)")
            }
        }
        process.waitUntilExit()
        pipe.fileHandleForReading.readabilityHandler = nil
        collector.append(pipe.fileHandleForReading.readDataToEndOfFile())
        return Result(code: process.terminationStatus, output: collector.string)
    }
}
