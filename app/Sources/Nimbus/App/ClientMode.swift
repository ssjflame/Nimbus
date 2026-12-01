import Foundation
import Network
import WebKit
import AppKit

/// A Nimbus server found on the local network (Bonjour `_nimbus._tcp`).
struct LanServer: Hashable {
    let name: String
    let url: String
}

/// "Connect to a server": this Mac shows another Nimbus server's library instead of running its own.
/// Keeps the saved link (Keychain), finds an address that answers (home Wi-Fi → direct → Tailscale), follows
/// network changes, and keeps this device's token in step with the page's sign-in cookie.
@MainActor
final class ClientMode: NSObject, ObservableObject, WKHTTPCookieStoreObserver {
    static let shared = ClientMode()

    enum Status: Equatable { case off, connecting, connected, unreachable }

    @Published private(set) var link: RemoteLink?
    @Published private(set) var status: Status = .off
    /// The address in use right now (one of `link.urls`).
    @Published private(set) var activeURL: URL?
    /// What the window loads for `activeURL` (carries "#/pair?c=…" the first time).
    @Published private(set) var startURL: URL?
    @Published private(set) var lanServers: [LanServer] = []

    static let cookieName = "nimbus_token"

    private var pendingHash = ""
    private var kinds: [String: String] = [:]          // url → "lan" | "direct" | "tailscale"
    private var lanDefault: StreamQuality?
    private var remoteDefault: StreamQuality?
    private var probeTask: Task<Void, Never>?
    private var retryTimer: Timer?
    private var monitor: NWPathMonitor?
    private var observingCookies = false
    private var browser: LanBrowser?

    var isClient: Bool { link != nil }
    var serverName: String {
        if let n = link?.name, !n.isEmpty { return n }
        return activeURL?.host ?? URL(string: link?.urls.first ?? "")?.host ?? "server"
    }

    private override init() {
        super.init()
        link = RemoteAuth.loadLink()
        RemoteAuth.update(link)
        RemoteAuth.onFirstUseFingerprint = { fp in
            Task { @MainActor in ClientMode.shared.adoptFingerprint(fp) }
        }
    }

    // MARK: connect / leave

    /// Called at launch when a link is saved, and after `connect`.
    func begin() {
        guard isClient else { return }
        if !observingCookies {
            observingCookies = true
            WKWebsiteDataStore.default().httpCookieStore.add(self)
        }
        if monitor == nil {
            let m = NWPathMonitor()
            m.pathUpdateHandler = { _ in
                Task { @MainActor in ClientMode.shared.networkChanged() }
            }
            m.start(queue: DispatchQueue.global(qos: .utility))
            monitor = m
        }
        if retryTimer == nil {
            retryTimer = Timer.scheduledTimer(withTimeInterval: 20, repeats: true) { _ in
                Task { @MainActor in
                    let c = ClientMode.shared
                    if c.isClient, c.status == .unreachable { c.probe(keepCurrent: false) }
                }
            }
        }
        probe(keepCurrent: false)
    }

    /// Base URL ("http://192.168.1.20:8000") from what the page or a pairing link gave us; nil when it isn't one.
    static func cleanBase(_ s: String) -> String? {
        let trimmed = s.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count < 400, let comps = URLComponents(string: trimmed),
              let scheme = comps.scheme?.lowercased(), scheme == "http" || scheme == "https",
              let host = comps.host, !host.isEmpty, comps.user == nil, comps.password == nil else { return nil }
        var out = scheme + "://" + (host.contains(":") && !host.hasPrefix("[") ? "[\(host)]" : host)
        if let port = comps.port { out += ":\(port)" }
        return out
    }

    /// Point this Mac at another server. `hash` is where its page should open ("#/pair?c=123456", "#/signin").
    @discardableResult
    func connect(to address: String, hash: String, fingerprint: String = "", more: [String] = []) -> Bool {
        var urls: [String] = []
        for candidate in [address] + more {
            if let clean = Self.cleanBase(candidate), !urls.contains(clean) { urls.append(clean) }
        }
        guard let first = urls.first, let firstURL = URL(string: first) else { return false }
        if ScriptMessageProxy.isLocal(firstURL.host ?? ""), firstURL.port == AppModel.shared.port { return false }   // that's this Mac
        var next = RemoteLink()
        next.urls = urls
        next.fingerprint = RemoteAuth.normalise(fingerprint)
        // Same server as before? Keep its token.
        if let old = link, !old.token.isEmpty, old.urls.contains(where: { urls.contains($0) }) { next.token = old.token; next.id = old.id; next.name = old.name }
        link = next
        kinds = [:]
        persist()
        let h = hash.hasPrefix("#") && hash.count < 200 ? hash : ""
        pendingHash = h
        activeURL = nil
        startURL = nil
        status = .connecting
        begin()
        return true
    }

    /// `nimbus://pair?u=<urls csv>&c=<code>&s=<server id>&f=<fingerprint>` (the pairing QR's content).
    @discardableResult
    func connect(pairLink: String) -> Bool {
        guard pairLink.count < 2000, let comps = URLComponents(string: pairLink), comps.scheme?.lowercased() == "nimbus",
              (comps.host ?? "") == "pair" else { return false }
        var q: [String: String] = [:]
        for item in comps.queryItems ?? [] { q[item.name] = item.value ?? "" }
        let urls = (q["u"] ?? "").split(separator: ",").map(String.init)
        let code = (q["c"] ?? "").filter { $0.isNumber }
        guard let first = urls.first else { return false }
        return connect(to: first, hash: code.count == 6 ? "#/pair?c=\(code)" : "#/signin",
                       fingerprint: q["f"] ?? "", more: Array(urls.dropFirst()))
    }

    /// Forget the server. `signOut` also revokes this device's token on the server first.
    func leave(signOut: Bool, completion: @escaping () -> Void) {
        guard let old = link else { completion(); return }
        let base = activeURL
        probeTask?.cancel()
        retryTimer?.invalidate(); retryTimer = nil
        monitor?.cancel(); monitor = nil
        stopBrowsing()
        let finish = { [weak self] in
            guard let self else { return }
            let hosts = Set(old.urls.compactMap { URL(string: $0)?.host?.lowercased() })
            self.link = nil
            self.activeURL = nil
            self.startURL = nil
            self.status = .off
            self.kinds = [:]
            self.lanDefault = nil
            self.remoteDefault = nil
            RemoteAuth.saveLink(nil)
            RemoteAuth.update(nil)
            let store = WKWebsiteDataStore.default().httpCookieStore
            store.getAllCookies { cookies in
                for c in cookies where c.name == ClientMode.cookieName && hosts.contains(c.domain.lowercased()) { store.delete(c) }
                completion()
            }
        }
        if signOut, !old.token.isEmpty, let base, let url = URL(string: "api/auth/logout", relativeTo: base) {
            Task {
                _ = await HTTP.postJSON(url, body: [:])
                await MainActor.run { finish() }
            }
        } else {
            finish()
        }
    }

    // MARK: finding an address that answers

    func probe(keepCurrent: Bool) {
        guard let link else { return }
        probeTask?.cancel()
        let candidates = link.urls
        let wantId = link.id
        let current = activeURL
        if current == nil { status = .connecting }
        probeTask = Task { [weak self] in
            // Still fine where we are? Then don't move (a reload would interrupt whatever is on screen).
            if keepCurrent, let current, await ClientMode.ping(current, expecting: wantId) != nil { return }
            for s in candidates {
                guard !Task.isCancelled, let url = URL(string: s) else { continue }
                if let id = await ClientMode.ping(url, expecting: wantId) {
                    guard !Task.isCancelled else { return }
                    self?.reached(url, id: id)
                    return
                }
            }
            guard !Task.isCancelled else { return }
            self?.unreachable()
        }
    }

    private func reached(_ url: URL, id: String) {
        guard var l = link else { return }
        if l.id.isEmpty, !id.isEmpty { l.id = id; link = l; persist() }
        if activeURL != url || startURL == nil {
            var s = url.absoluteString
            if !pendingHash.isEmpty { s += "/" + pendingHash; pendingHash = "" }
            startURL = URL(string: s) ?? url
            activeURL = url
        }
        status = .connected
        WebBridge.broadcastClient()
        refreshInfo()
    }

    private func unreachable() {
        // Keep showing the page while a film is playing — mpv has its own retries; switch once it's closed.
        if activeURL != nil, AppModel.shared.player != nil { return }
        activeURL = nil
        startURL = nil
        status = .unreachable
    }

    private func networkChanged() {
        guard isClient else { return }
        // Debounce: interfaces flap for a moment when Wi-Fi changes.
        NSObject.cancelPreviousPerformRequests(withTarget: self, selector: #selector(reprobe), object: nil)
        perform(#selector(reprobe), with: nil, afterDelay: 1.5)
    }

    @objc private func reprobe() {
        probe(keepCurrent: true)
    }

    /// GET /api/ping → the server's id; nil when it doesn't answer or it's a different server than the one we paired with.
    private nonisolated static func ping(_ base: URL, expecting id: String) async -> String? {
        guard let url = URL(string: "api/ping", relativeTo: base) else { return nil }
        var req = URLRequest(url: url.absoluteURL)
        req.timeoutInterval = 3
        do {
            let (data, response) = try await HTTP.session.data(for: req)
            guard (response as? HTTPURLResponse)?.statusCode == 200,
                  let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return nil }
            let got = (json["id"] as? String) ?? ""
            if !id.isEmpty, !got.isEmpty, got != id { return nil }
            return got
        } catch {
            return nil
        }
    }

    // MARK: server details (name, other addresses, fingerprint, streaming defaults)

    func refreshInfo() {
        guard let base = activeURL, let stateURL = URL(string: "api/auth/state", relativeTo: base),
              let settingsURL = URL(string: "api/stream/settings", relativeTo: base) else { return }
        let sentToken = !(link?.token.isEmpty ?? true)
        Task { [weak self] in
            let state = await HTTP.getJSON(stateURL)
            let stream = await HTTP.getJSON(settingsURL)
            guard let self, var l = self.link, self.activeURL == base else { return }
            if let stream {
                self.lanDefault = (stream["lanDefault"] as? String).flatMap { StreamQuality(rawValue: $0) }
                self.remoteDefault = (stream["remoteDefault"] as? String).flatMap { StreamQuality(rawValue: $0) }
            }
            guard let state else { return }
            if sentToken, (state["signedIn"] as? Bool) == false { l.token = "" }       // revoked or signed out
            if let server = state["server"] as? [String: Any] {
                if let name = server["name"] as? String, !name.isEmpty { l.name = name }
                if let id = server["id"] as? String, !id.isEmpty, l.id.isEmpty { l.id = id }
                if let fp = server["fingerprint"] as? String, l.fingerprint.isEmpty { l.fingerprint = RemoteAuth.normalise(fp) }
                var urls: [String] = []
                for entry in (server["urls"] as? [Any]) ?? [] {
                    var raw: String?
                    var kind = ""
                    if let d = entry as? [String: Any] { raw = d["url"] as? String; kind = (d["kind"] as? String) ?? "" }
                    else { raw = entry as? String }
                    if let raw, let clean = ClientMode.cleanBase(raw), !urls.contains(clean) {
                        urls.append(clean)
                        if !kind.isEmpty { self.kinds[clean] = kind }
                    }
                }
                // Signed-in answers list every address; keep the ones we already know after them.
                if sentToken, !l.token.isEmpty, !urls.isEmpty {
                    for old in l.urls where !urls.contains(old) { urls.append(old) }
                    l.urls = Array(urls.prefix(8))
                }
            }
            if l != self.link { self.link = l; self.persist(); WebBridge.broadcastClient() }
        }
    }

    private func adoptFingerprint(_ fp: String) {
        guard var l = link, l.fingerprint.isEmpty else { return }
        l.fingerprint = fp
        link = l
        persist()
    }

    private func persist() {
        RemoteAuth.saveLink(link)
        RemoteAuth.update(link)
    }

    /// Quality to start a film at: the server's default for home Wi-Fi or for away. nil = leave the player's own default.
    var defaultQuality: StreamQuality? {
        guard isClient, let url = activeURL else { return nil }
        let key = Self.cleanBase(url.absoluteString) ?? ""
        let lan = kinds[key].map { $0 == "lan" } ?? Self.looksLocal(url.host ?? "")
        return lan ? lanDefault : remoteDefault
    }

    /// Connected to another server over its home network (not the internet / Tailscale). Auto then asks the server to
    /// play the file untouched (`direct:true`) and only falls back to the converted ladder if it stalls.
    var onHomeNetwork: Bool {
        guard isClient, let url = activeURL else { return true }
        let key = Self.cleanBase(url.absoluteString) ?? ""
        return kinds[key].map { $0 == "lan" } ?? Self.looksLocal(url.host ?? "")
    }

    static func looksLocal(_ host: String) -> Bool {
        let h = host.lowercased()
        if h.hasSuffix(".local") || !h.contains(".") { return true }
        let parts = h.split(separator: ".").compactMap { Int($0) }
        guard parts.count == 4 else { return false }
        if parts[0] == 10 || parts[0] == 127 { return true }
        if parts[0] == 192, parts[1] == 168 { return true }
        if parts[0] == 172, (16...31).contains(parts[1]) { return true }
        if parts[0] == 169, parts[1] == 254 { return true }
        return false
    }

    // MARK: the sign-in token (lives in the page's cookie; mirrored to the Keychain for mpv and native requests)

    /// Before the page loads from a (new) address: hand it the saved token, so moving between Wi-Fi and Tailscale
    /// doesn't ask you to sign in again.
    func prepare(_ url: URL, then load: @escaping () -> Void) {
        guard let host = url.host, RemoteAuth.isRemoteHost(host), let token = link?.token, !token.isEmpty else { load(); return }
        var props: [HTTPCookiePropertyKey: Any] = [
            .domain: host, .path: "/", .name: ClientMode.cookieName, .value: token,
            .expires: Date().addingTimeInterval(400 * 86400),
        ]
        if url.scheme?.lowercased() == "https" { props[.secure] = "TRUE" }
        guard let cookie = HTTPCookie(properties: props) else { load(); return }
        WKWebsiteDataStore.default().httpCookieStore.setCookie(cookie) { load() }
    }

    nonisolated func cookiesDidChange(in cookieStore: WKHTTPCookieStore) {
        Task { @MainActor in ClientMode.shared.syncToken() }
    }

    /// The page signed in, paired or signed out: pick the token up from its cookie.
    func syncToken() {
        guard isClient, let host = activeURL?.host?.lowercased() else { return }
        WKWebsiteDataStore.default().httpCookieStore.getAllCookies { [weak self] cookies in
            Task { @MainActor in
                guard let self, var l = self.link, self.activeURL?.host?.lowercased() == host else { return }
                let value = cookies.first { $0.name == ClientMode.cookieName && $0.domain.lowercased() == host && !$0.value.isEmpty }?.value
                if let value, let token = value.removingPercentEncoding, token != l.token, token.count < 400 {
                    l.token = token
                    self.link = l
                    self.persist()
                    self.refreshInfo()
                } else if value == nil, !l.token.isEmpty {
                    self.refreshInfo()          // signed out in the page? the server tells us (and we drop the token)
                }
            }
        }
    }

    // MARK: servers on this Wi-Fi

    func startBrowsing() {
        guard browser == nil else { WebBridge.broadcastClient(); return }
        let b = LanBrowser()
        b.onChange = { found in
            Task { @MainActor in
                ClientMode.shared.lanServers = found
                WebBridge.broadcastClient()
            }
        }
        browser = b
        b.start()
    }

    func stopBrowsing() {
        browser?.stop()
        browser = nil
        lanServers = []
    }

    /// What the page sees as `window.NimbusApp.client` / `.lanServers`.
    var pageInfo: [String: Any] {
        var info: [String: Any] = [
            "canSwitchServer": true,
            "deviceName": Host.current().localizedName ?? "Mac",
            "lanServers": lanServers.map { ["name": $0.name, "url": $0.url] },
            "alsoServe": AppModel.shared.alsoServeLocally,
        ]
        if isClient {
            info["client"] = ["mode": "client", "server": serverName, "url": activeURL?.absoluteString ?? "",
                              "pinned": !(link?.fingerprint.isEmpty ?? true)]
        } else {
            info["client"] = ["mode": "server"]
        }
        return info
    }
}

/// Bonjour browser for `_nimbus._tcp`. Runs on the main run loop; not actor-isolated so it can be the delegate.
final class LanBrowser: NSObject, NetServiceBrowserDelegate, NetServiceDelegate {
    var onChange: (([LanServer]) -> Void)?
    private let browser = NetServiceBrowser()
    private var services: [NetService] = []
    private var resolved: [String: LanServer] = [:]

    func start() {
        browser.delegate = self
        browser.searchForServices(ofType: "_nimbus._tcp.", inDomain: "local.")
    }

    func stop() {
        browser.stop()
        services.forEach { $0.stop() }
        services = []
        resolved = [:]
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didFind service: NetService, moreComing: Bool) {
        services.append(service)
        service.delegate = self
        service.resolve(withTimeout: 5)
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didRemove service: NetService, moreComing: Bool) {
        services.removeAll { $0 == service }
        resolved[service.name] = nil
        publish()
    }

    func netServiceDidResolveAddress(_ sender: NetService) {
        guard var host = sender.hostName, sender.port > 0 else { return }
        if host.hasSuffix(".") { host.removeLast() }
        var name = sender.name
        if let data = sender.txtRecordData() {
            let txt = NetService.dictionary(fromTXTRecord: data)
            if let n = txt["name"].flatMap({ String(data: $0, encoding: .utf8) }), !n.isEmpty { name = n }
        }
        resolved[sender.name] = LanServer(name: name, url: "http://\(host):\(sender.port)")
        publish()
    }

    private func publish() {
        onChange?(resolved.values.sorted { $0.name < $1.name })
    }
}
