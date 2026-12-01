import AppKit
import ServiceManagement

/// UserDefaults keys read from places that aren't on the main actor.
enum AlwaysOnKeys {
    static let keepSharing = "keepSharingInBackground"
}

/// "Keep Nimbus available": open at login, keep sharing with the window closed, and hold the Mac awake only
/// when the person's "Keep this device awake" rule says so. Asks this Mac's own server who is connected
/// (GET /api/presence) and whether to stay awake (GET /api/awake) every 20 seconds while that server runs.
@MainActor
final class AlwaysOn: ObservableObject {
    static let shared = AlwaysOn()

    /// Closing the window keeps the server and the menu bar item running (default). Off: closing the window quits.
    @Published var keepSharing: Bool = UserDefaults.standard.object(forKey: AlwaysOnKeys.keepSharing) as? Bool ?? true {
        didSet {
            guard oldValue != keepSharing else { return }
            UserDefaults.standard.set(keepSharing, forKey: AlwaysOnKeys.keepSharing)
            WebBridge.broadcastAlwaysOn()
        }
    }
    /// Older builds had a single on/off switch here. The rule now lives on the server ("Keep this device awake":
    /// never / only big transfers / while someone is watching or downloading / always) so every platform shares it;
    /// this app only asks GET /api/awake and holds the lock. A saved "off" is carried over once as "never".
    @Published var stayAwake: Bool = UserDefaults.standard.object(forKey: "stayAwakeWhileSharing") as? Bool ?? true {
        didSet {
            guard oldValue != stayAwake else { return }
            UserDefaults.standard.set(stayAwake, forKey: "stayAwakeWhileSharing")
            WebBridge.broadcastAlwaysOn()
        }
    }
    /// The server's answer: hold a system sleep lock right now?
    private(set) var awakeHold = false
    /// e.g. "Staying awake: sending 42 GB to Pixel Fold" (empty when not holding).
    @Published private(set) var awakeLine = ""
    /// One line for the menu bar, e.g. "Sharing · 2 devices connected".
    @Published private(set) var summary = ""
    @Published private(set) var connected = 0
    @Published private(set) var watching = 0
    private(set) var busy = false
    private(set) var deviceNames: [String] = []

    private var timer: Timer?
    private var activity: NSObjectProtocol?
    private var polling = false

    func start() {
        guard timer == nil else { return }
        let t = Timer(timeInterval: 20, repeats: true) { _ in
            Task { @MainActor in AlwaysOn.shared.poll() }
        }
        RunLoop.main.add(t, forMode: .common)
        timer = t
        poll()
    }

    func stop() {
        timer?.invalidate()
        timer = nil
        clear()
    }

    /// "enabled" | "needsApproval" | "off"
    var loginItemStatus: String {
        switch SMAppService.mainApp.status {
        case .enabled: return "enabled"
        case .requiresApproval: return "needsApproval"
        default: return "off"
        }
    }

    /// What the page sees as `window.NimbusApp.alwaysOn`.
    var pageInfo: [String: Any] {
        ["alwaysOn": [
            "available": true,
            "loginItem": SMAppService.mainApp.status == .enabled,
            "loginItemStatus": loginItemStatus,
            "keepSharing": keepSharing,
            "stayAwake": stayAwake,
            "asked": UserDefaults.standard.bool(forKey: "alwaysOnAsked"),
        ] as [String: Any]]
    }

    func setLoginItem(_ on: Bool) {
        UserDefaults.standard.set(true, forKey: "alwaysOnAsked")
        let model = AppModel.shared
        if model.launchAtLogin != on { model.launchAtLogin = on }
        WebBridge.broadcastAlwaysOn()
    }

    func markAsked() {
        UserDefaults.standard.set(true, forKey: "alwaysOnAsked")
        WebBridge.broadcastAlwaysOn()
    }

    /// Text for "Quit Nimbus?" when other devices would be cut off; nil when nobody is connected.
    var quitWarning: String? {
        guard connected > 0 || busy else { return nil }
        var parts: [String] = []
        if watching > 0 {
            parts.append(watching == 1 ? "1 device is watching right now" : "\(watching) devices are watching right now")
        }
        if connected > 0 {
            let names = deviceNames.prefix(3).joined(separator: ", ")
            let more = deviceNames.count > 3 ? " and \(deviceNames.count - 3) more" : ""
            parts.append((connected == 1 ? "1 device is connected" : "\(connected) devices are connected")
                         + (names.isEmpty ? "" : " (\(names)\(more))"))
        }
        if parts.isEmpty { parts.append("A video is being converted for another device") }
        return parts.joined(separator: ". ") + ". They can't use your library until Nimbus is open again."
    }

    // MARK: polling

    private func poll() {
        guard !polling else { return }
        guard let base = AppModel.shared.localBaseURL else { clear(); return }
        polling = true
        let url = base.appendingPathComponent("api/presence")
        let awakeURL = base.appendingPathComponent("api/awake")
        Task { @MainActor in
            self.migrateOldSwitch(base)
            let json = await AlwaysOn.fetch(url)
            let awake = await AlwaysOn.fetch(awakeURL)
            self.polling = false
            self.applyAwake(awake)
            guard let json else { self.clear(); return }
            self.apply(json)
        }
    }

    /// "Let it sleep" in the menu bar: drop the lock until the transfers it was held for are over.
    func letItSleep() {
        guard let base = AppModel.shared.localBaseURL else { return }
        awakeHold = false
        if !awakeLine.isEmpty { awakeLine = "" }
        updateSleep()
        Task { @MainActor in
            _ = await AlwaysOn.post(base.appendingPathComponent("api/awake/release"), body: [:])
            self.poll()
        }
    }

    private func applyAwake(_ json: [String: Any]?) {
        let hold = (json?["hold"] as? Bool) ?? false
        let line = hold ? ((json?["line"] as? String) ?? "Staying awake") : ""
        awakeHold = hold
        if awakeLine != line { awakeLine = line }
    }

    /// One time: someone who had switched the old "stay awake" toggle off keeps that choice as "never".
    private func migrateOldSwitch(_ base: URL) {
        let d = UserDefaults.standard
        guard !d.bool(forKey: "awakeRuleMigrated") else { return }
        d.set(true, forKey: "awakeRuleMigrated")
        guard (d.object(forKey: "stayAwakeWhileSharing") as? Bool) == false else { return }
        Task { _ = await AlwaysOn.post(base.appendingPathComponent("api/awake/settings"), body: ["mode": "never"]) }
    }

    private static func post(_ url: URL, body: [String: Any]) async -> Bool {
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = 4
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try? JSONSerialization.data(withJSONObject: body)
        do {
            let (_, response) = try await URLSession.shared.data(for: request)
            return (response as? HTTPURLResponse)?.statusCode == 200
        } catch {
            return false
        }
    }

    /// Always this Mac's own server on loopback, so no device token and no certificate pinning are involved.
    private static func fetch(_ url: URL) async -> [String: Any]? {
        var request = URLRequest(url: url)
        request.timeoutInterval = 4
        request.cachePolicy = .reloadIgnoringLocalCacheData
        do {
            let (data, response) = try await URLSession.shared.data(for: request)
            guard let http = response as? HTTPURLResponse, http.statusCode == 200 else { return nil }
            return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        } catch {
            return nil
        }
    }

    private func apply(_ json: [String: Any]) {
        let devices = (json["devices"] as? [[String: Any]]) ?? []
        let names = devices.compactMap { $0["name"] as? String }
        let nowConnected = (json["connected"] as? Int) ?? devices.count
        let nowWatching = (json["streaming"] as? Int) ?? 0
        let nowBusy = (json["busy"] as? Bool) ?? false
        let line = (json["summary"] as? String) ?? ""
        if deviceNames != names { deviceNames = names }
        if connected != nowConnected { connected = nowConnected }
        if watching != nowWatching { watching = nowWatching }
        if summary != line { summary = line }
        busy = nowBusy
        updateSleep()
    }

    private func clear() {
        if !deviceNames.isEmpty { deviceNames = [] }
        if connected != 0 { connected = 0 }
        if watching != 0 { watching = 0 }
        if !summary.isEmpty { summary = "" }
        busy = false
        awakeHold = false
        if !awakeLine.isEmpty { awakeLine = "" }
        updateSleep()
    }

    /// System (not display) sleep is held off only while the server's rule says so (GET /api/awake).
    private func updateSleep() {
        let want = awakeHold
        if want, activity == nil {
            activity = ProcessInfo.processInfo.beginActivity(
                options: [.idleSystemSleepDisabled],
                reason: "Sharing video with another device")
        } else if !want, let a = activity {
            ProcessInfo.processInfo.endActivity(a)
            activity = nil
        }
    }
}
