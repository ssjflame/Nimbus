import AppKit
import Foundation
import UserNotifications

/// One job in the server's encoding queue (GET /api/encode/queue). Every field is optional on the wire —
/// the engine is still evolving, so anything missing just falls back to a sensible default.
struct EncodeJob: Identifiable, Equatable {
    var id: String
    var title: String
    /// queued | running | paused | verifying | uploading | replacing | done | failed | cancelled
    var state: String
    /// Why a job is paused, e.g. "Drive disconnected — retrying in 2 min".
    var reason: String?
    /// video | audio | mux | verify | upload | replace
    var phase: String?
    /// 0...1
    var progress: Double
    var etaSeconds: Double?
    var fps: Double?
    var mode: String?
    var inputBytes: Double?
    var outputBytes: Double?
    var error: String?

    /// Working right now (encoding, verifying, uploading to Drive or swapping the file in).
    var isRunning: Bool { ["running", "verifying", "uploading", "replacing"].contains(state) }
    var isActive: Bool { isRunning || state == "queued" || state == "paused" }
    var isFinished: Bool { state == "done" || state == "finished" || state == "complete" || state == "completed" }
    var isFailed: Bool { state == "failed" || state == "error" }

    init?(json: [String: Any]) {
        func str(_ keys: String...) -> String? {
            for k in keys { if let v = json[k] as? String, !v.isEmpty { return v } else if let v = json[k] as? NSNumber { return v.stringValue } }
            return nil
        }
        func num(_ keys: String...) -> Double? {
            for k in keys {
                if let v = json[k] as? NSNumber { return v.doubleValue }
                if let v = json[k] as? String, let d = Double(v) { return d }
            }
            return nil
        }
        guard let id = str("id", "jobId", "job_id") else { return nil }
        self.id = id
        title = str("title", "name", "label", "file") ?? "Encoding"
        state = (str("state", "status") ?? "queued").lowercased()
        var p = num("progress", "percent", "pct") ?? 0
        if p > 1.0001 { p /= 100 }                       // accept 0–100 as well as 0–1
        progress = min(max(p, 0), 1)
        etaSeconds = num("eta", "etaSeconds", "eta_seconds", "remaining")
        fps = num("fps", "speedFps")
        mode = str("mode", "speedMode")
        inputBytes = num("inputBytes", "input_bytes", "sizeBefore", "originalSize", "srcBytes")
        outputBytes = num("outputBytes", "output_bytes", "sizeAfter", "newSize", "dstBytes")
        error = str("error", "message")
        reason = str("reason")
        phase = str("phase")
        if let sizes = json["sizes"] as? [String: Any] {
            func n(_ k: String) -> Double? { (sizes[k] as? NSNumber)?.doubleValue }
            inputBytes = inputBytes ?? n("original")
            outputBytes = outputBytes ?? n("final")
        }
    }
}

/// Watches the encoding queue for the menu bar, keeps the Mac awake while a job runs, and posts
/// "finished"/"failed" notifications.
@MainActor
final class EncodeMonitor: ObservableObject {
    static let shared = EncodeMonitor()

    enum Mode: String, CaseIterable {
        case background, balanced, full
        var label: String {
            switch self {
            case .background: return "Background (quiet, efficiency cores)"
            case .balanced: return "Balanced"
            case .full: return "Full speed"
            }
        }
    }

    @Published private(set) var jobs: [EncodeJob] = []
    @Published private(set) var mode: Mode = .background
    @Published private(set) var queuePaused = false
    /// False until the server answers /api/encode/queue at least once (older servers have no encoder).
    @Published private(set) var available = false

    var current: EncodeJob? { jobs.first(where: { $0.isRunning }) ?? jobs.first(where: { $0.state == "paused" }) }
    var activeJobs: [EncodeJob] { jobs.filter { $0.isActive } }
    var queuedCount: Int { jobs.filter { $0.state == "queued" }.count }
    var isEncoding: Bool { jobs.contains { $0.isRunning } && !queuePaused }
    var hasActiveJobs: Bool { jobs.contains { $0.isActive } }

    private var pollTask: Task<Void, Never>?
    private var menuOpenUntil = Date.distantPast
    private var lastStates: [String: String] = [:]
    private var seededStates = false
    private var activity: NSObjectProtocol?
    private var askedForNotifications = UserDefaults.standard.bool(forKey: "askedEncodeNotifications")

    // MARK: polling

    func start() {
        guard pollTask == nil else { return }
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                await self.refresh()
                // 3 s while something is happening or the menu is open; otherwise back off to 30 s.
                let fast = self.hasActiveJobs || Date() < self.menuOpenUntil
                try? await Task.sleep(nanoseconds: (fast ? 3 : 30) * 1_000_000_000)
            }
        }
    }

    func stop() {
        pollTask?.cancel()
        pollTask = nil
        endActivity()
    }

    /// Called when the menu bar menu opens — poll quickly for a while so the numbers are live.
    func menuOpened() {
        menuOpenUntil = Date().addingTimeInterval(20)
        Task { await refresh() }
    }

    func refresh() async {
        guard let base = AppModel.shared.localBaseURL,
              let url = URL(string: "/api/encode/queue", relativeTo: base) else {
            apply(jobs: [], mode: nil, paused: false, reachable: false)
            return
        }
        guard let json = await HTTP.getJSONAny(url) else {
            apply(jobs: jobs, mode: nil, paused: queuePaused, reachable: available)   // keep last known state
            return
        }
        var list: [[String: Any]] = []
        var modeString: String?
        var paused = false
        if let dict = json as? [String: Any] {
            // {mode, paused, running, jobs: [queued/running/paused], history: [finished]}
            list = (dict["jobs"] as? [[String: Any]]) ?? (dict["queue"] as? [[String: Any]]) ?? []
            for key in ["running", "current"] {
                if let cur = dict[key] as? [String: Any], !list.contains(where: { ($0["id"] as? String) == (cur["id"] as? String) }) {
                    list.insert(cur, at: 0)
                }
            }
            // Finished jobs leave `jobs` for `history`; keep them so we notice the moment one completes.
            let history = (dict["history"] as? [[String: Any]]) ?? []
            list += history.filter { h in !list.contains(where: { ($0["id"] as? String) == (h["id"] as? String) }) }
            modeString = (dict["mode"] as? String) ?? (dict["speedMode"] as? String)
            paused = (dict["paused"] as? Bool) ?? ((dict["state"] as? String) == "paused")
        } else if let arr = json as? [[String: Any]] {
            list = arr
        }
        apply(jobs: list.compactMap(EncodeJob.init(json:)), mode: modeString, paused: paused, reachable: true)
    }

    private func apply(jobs newJobs: [EncodeJob], mode modeString: String?, paused: Bool, reachable: Bool) {
        available = reachable
        if let modeString, let m = Mode(rawValue: Self.normaliseMode(modeString)) { mode = m }
        else if let m = newJobs.first(where: { $0.isRunning })?.mode.flatMap({ Mode(rawValue: Self.normaliseMode($0)) }) { mode = m }
        queuePaused = paused
        detectTransitions(newJobs)
        if newJobs != jobs { jobs = newJobs }
        updateActivity()
        if hasActiveJobs { requestNotificationPermissionOnce() }
    }

    private static func normaliseMode(_ s: String) -> String {
        let l = s.lowercased()
        if l.hasPrefix("full") || l == "max" || l == "fast" { return "full" }
        if l.hasPrefix("bal") { return "balanced" }
        return "background"
    }

    // MARK: controls

    func pause(jobId: String? = nil) { control(["action": jobId == nil ? "pauseAll" : "pause"], jobId: jobId) }
    func resume(jobId: String? = nil) { control(["action": jobId == nil ? "resumeAll" : "resume"], jobId: jobId) }
    func cancel(jobId: String) { control(["action": "cancel"], jobId: jobId) }

    func setMode(_ m: Mode) {
        mode = m
        control(["action": "mode", "mode": m.rawValue], jobId: nil)
    }

    private func control(_ body: [String: Any], jobId: String?) {
        guard let base = AppModel.shared.localBaseURL,
              let url = URL(string: "/api/encode/control", relativeTo: base) else { return }
        var b = body
        if let jobId { b["jobId"] = jobId }
        Task {
            _ = await HTTP.postJSON(url, body: b)
            await refresh()
        }
    }

    // MARK: keep awake (system sleep only — the display may still sleep)

    private func updateActivity() {
        if isEncoding { beginActivity() } else { endActivity() }
    }

    private func beginActivity() {
        guard activity == nil else { return }
        // .userInitiated = no idle system sleep + no App Nap for this app (the display may still sleep).
        // The server is a separate child process; App Nap doesn't throttle it, and the encoder sets its own
        // QoS (taskpolicy) for Background mode, so we don't touch the child's priority here.
        activity = ProcessInfo.processInfo.beginActivity(
            options: [.userInitiated, .suddenTerminationDisabled, .automaticTerminationDisabled],
            reason: "Nimbus is encoding")
    }

    private func endActivity() {
        if let activity { ProcessInfo.processInfo.endActivity(activity) }
        activity = nil
    }

    // MARK: notifications

    private func detectTransitions(_ newJobs: [EncodeJob]) {
        defer {
            lastStates = Dictionary(newJobs.map { ($0.id, $0.state) }, uniquingKeysWith: { a, _ in a })
            seededStates = true
        }
        guard seededStates else { return }     // don't notify about jobs that finished before we started watching
        for job in newJobs {
            guard let before = lastStates[job.id], before != job.state else { continue }
            let wasActive = ["running", "verifying", "uploading", "replacing", "queued", "paused"].contains(before)
            guard wasActive else { continue }
            if job.isFinished { notify(title: Self.finishedTitle(job), body: Self.finishedBody(job)) }
            else if job.isFailed { notify(title: "Couldn't encode \(job.title)", body: job.error ?? "Open Nimbus to see what went wrong.") }
        }
    }

    static func finishedTitle(_ job: EncodeJob) -> String {
        if let a = job.inputBytes, let b = job.outputBytes, a > 0, b > 0 {
            return "\(job.title) shrunk: \(formatBytes(a)) → \(formatBytes(b))"
        }
        return "\(job.title) is done"
    }

    static func finishedBody(_ job: EncodeJob) -> String {
        if let a = job.inputBytes, let b = job.outputBytes, a > b, b > 0 {
            return "Saved \(formatBytes(a - b)). The original is in the Trash until you empty it."
        }
        return "Encoding finished."
    }

    private func requestNotificationPermissionOnce() {
        guard !askedForNotifications else { return }
        askedForNotifications = true
        UserDefaults.standard.set(true, forKey: "askedEncodeNotifications")
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
    }

    private func notify(title: String, body: String) {
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.sound = .default
        let request = UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)
        UNUserNotificationCenter.current().add(request) { error in
            if let error { NSLog("Nimbus: notification failed: %@", error.localizedDescription) }
        }
    }

    // MARK: formatting

    static func formatBytes(_ bytes: Double) -> String {
        let f = ByteCountFormatter()
        f.countStyle = .file
        f.allowedUnits = [.useGB, .useMB]
        return f.string(fromByteCount: Int64(bytes))
    }

    static func formatETA(_ seconds: Double?) -> String? {
        guard let s = seconds, s.isFinite, s > 0 else { return nil }
        let total = Int(s.rounded())
        let h = total / 3600, m = (total % 3600) / 60
        if h > 0 { return "\(h) h \(m) min left" }
        if m > 0 { return "\(m) min left" }
        return "Less than a minute left"
    }
}
