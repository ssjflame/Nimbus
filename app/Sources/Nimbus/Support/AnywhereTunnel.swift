import Foundation

/// Zero-setup remote access for client mode: when none of the connected server's addresses answers, the app reaches
/// it through `nimbus-p2p-proxy` (bundled at Resources/p2p/), which opens http://127.0.0.1:<port> on this Mac and
/// carries it to the server over iroh (direct when it can, else through a relay). No port forwarding, no accounts.
///
/// One tunnel at a time. The proxy is started with `--exit-on-stdin-eof` and holds a pipe from this app, so it quits
/// when Nimbus quits or crashes. Thread-safe; `open` blocks, call it off the main thread.
final class AnywhereTunnel: @unchecked Sendable {
    static let shared = AnywhereTunnel()

    private let lock = NSLock()
    private var process: Process?
    private var stdinPipe: Pipe?
    private var serverId = ""
    private var base: URL?
    private var lastPath = ""
    private var lastError = ""

    /// The bundled proxy, or nil in builds without it.
    static var binary: URL? {
        let candidates = [
            Bundle.main.resourceURL?.appendingPathComponent("p2p/nimbus-p2p-proxy"),
            ProcessInfo.processInfo.environment["NIMBUS_P2P_PROXY"].map { URL(fileURLWithPath: $0) },
        ]
        return candidates.compactMap { $0 }.first { FileManager.default.isExecutableFile(atPath: $0.path) }
    }

    static var available: Bool { binary != nil }

    /// A remote-access id as the helper may be given it: 16–128 letters and digits (iroh ids are base32 or hex).
    static func usableId(_ id: String) -> Bool {
        (16...128).contains(id.utf8.count) && id.utf8.allSatisfy { ($0 >= 48 && $0 <= 57) || ($0 >= 65 && $0 <= 90) || ($0 >= 97 && $0 <= 122) }
    }

    /// A relay address as the helper may be given it: a plain https URL with a host (http only on this computer).
    static func usableRelay(_ relay: String) -> Bool {
        guard let u = URL(string: relay), let host = u.host, !host.isEmpty, u.user == nil else { return false }
        if u.scheme == "https" { return true }
        return u.scheme == "http" && (host == "127.0.0.1" || host == "localhost")
    }

    /// The server behind a 9-digit pairing code (published by the server, see server-rs/src/paircode.rs): its tunnel
    /// id and relay, or a message for the person typing it. Blocks for up to ~20 s; call it off the main thread.
    struct LookupFailure: Error { let message: String }

    static func lookup(code: String) -> Result<(id: String, relay: String), LookupFailure> {
        let digits = code.filter { $0.isASCII && $0.isNumber }
        guard digits.count == 9 else { return .failure(LookupFailure(message: "A pairing code has 9 digits.")) }
        guard let bin = binary else { return .failure(LookupFailure(message: "This copy of Nimbus can't connect by code. Enter the server's address instead.")) }
        let p = Process()
        p.executableURL = bin
        p.arguments = ["--lookup", digits]
        let out = Pipe()
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch { return .failure(LookupFailure(message: error.localizedDescription)) }
        let killer = DispatchWorkItem { if p.isRunning { p.terminate() } }
        DispatchQueue.global().asyncAfter(deadline: .now() + 25, execute: killer)
        let data = out.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        killer.cancel()
        let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        if let id = json["id"] as? String, usableId(id) {
            let relay = (json["relay"] as? String).flatMap { usableRelay($0) ? $0 : nil } ?? ""
            return .success((id, relay))
        }
        return .failure(LookupFailure(message: (json["error"] as? String) ?? "Couldn't find a server with that code. Check it, or make a new one."))
    }

    /// The tunnel's base URL for this server, starting it when needed (or again with `fresh`). Nil when it can't.
    func open(id: String, relays: [String], fresh: Bool = false) -> URL? {
        // The id and relay come from a pairing link or the server's own answer: only an id made of letters and
        // digits (never something the helper could read as an option) and only an https relay are passed on.
        guard let bin = Self.binary, Self.usableId(id) else { return nil }
        lock.lock()
        if !fresh, serverId == id, let b = base, process?.isRunning == true { lock.unlock(); return b }
        lock.unlock()
        stop()

        let p = Process()
        p.executableURL = bin
        var args = [id, "--exit-on-stdin-eof"]
        if let relay = relays.first(where: { Self.usableRelay($0) }) { args += ["--relay", relay] }
        p.arguments = args
        let input = Pipe(), output = Pipe()
        p.standardInput = input
        p.standardOutput = output
        p.standardError = output

        let ready = DispatchSemaphore(value: 0)
        let state = PortBox()
        output.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            guard !data.isEmpty, let text = String(data: data, encoding: .utf8) else {
                h.readabilityHandler = nil
                ready.signal()
                return
            }
            for line in text.split(separator: "\n") {
                let l = String(line)
                if l.hasPrefix("listening on "), let u = URL(string: String(l.dropFirst("listening on ".count))), u.port != nil {
                    if state.set(u) { ready.signal() }
                } else if l.hasPrefix("{") {
                    self?.noteStatus(l)
                } else if !l.isEmpty, state.get() == nil {
                    self?.lock.lock(); self?.lastError = l; self?.lock.unlock()
                }
            }
        }
        p.terminationHandler = { [weak self] proc in
            ready.signal()
            self?.lock.lock()
            let current = self?.process === proc
            if current { self?.base = nil; self?.process = nil; self?.stdinPipe = nil }
            self?.lock.unlock()
            if current { RemoteAuth.setTunnel(nil) }     // not when an older proxy exits after a new one started
        }
        do { try p.run() } catch {
            lock.lock(); lastError = error.localizedDescription; lock.unlock()
            return nil
        }
        lock.lock()
        process = p
        stdinPipe = input
        serverId = id
        lock.unlock()

        _ = ready.wait(timeout: .now() + 20)
        guard let url = state.get(), p.isRunning, let host = url.host, let port = url.port else {
            stop()
            return nil
        }
        lock.lock()
        base = url
        lock.unlock()
        RemoteAuth.setTunnel("\(host):\(port)")
        return url
    }

    func stop() {
        lock.lock()
        let p = process, input = stdinPipe
        process = nil; stdinPipe = nil; base = nil; serverId = ""; lastPath = ""
        lock.unlock()
        RemoteAuth.setTunnel(nil)
        try? input?.fileHandleForWriting.close()     // the proxy exits on EOF…
        if let p, p.isRunning { p.terminate() }      // …and on SIGTERM
    }

    var currentBase: URL? {
        lock.lock(); defer { lock.unlock() }
        return process?.isRunning == true ? base : nil
    }

    /// "direct", "relay" or "connecting" while up, else "".
    var path: String {
        lock.lock(); defer { lock.unlock() }
        return process?.isRunning == true ? lastPath : ""
    }

    var error: String {
        lock.lock(); defer { lock.unlock() }
        return lastError
    }

    private func noteStatus(_ line: String) {
        guard let data = line.data(using: .utf8),
              let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return }
        lock.lock()
        if (json["running"] as? Bool) == true { lastPath = (json["path"] as? String) ?? "connecting" }
        else { lastPath = ""; lastError = (json["error"] as? String) ?? lastError }
        lock.unlock()
    }

    private final class PortBox: @unchecked Sendable {
        private let l = NSLock()
        private var url: URL?
        func set(_ u: URL) -> Bool { l.lock(); defer { l.unlock() }; if url != nil { return false }; url = u; return true }
        func get() -> URL? { l.lock(); defer { l.unlock() }; return url }
    }
}
