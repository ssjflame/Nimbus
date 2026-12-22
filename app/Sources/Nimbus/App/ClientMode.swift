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
    /// Reaching the server through the zero-setup tunnel ("from anywhere") rather than one of its addresses.
    @Published private(set) var viaAnywhere = false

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
    /// The server has zero-setup remote access and this build carries the tunnel helper.
    var canUseAnywhere: Bool { !(link?.p2p.isEmpty ?? true) && AnywhereTunnel.available }
    var serverName: String {
        if let n = link?.name, !n.isEmpty { return n }
        if viaAnywhere { return "server" }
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
                    // Unreachable: keep looking. On the tunnel: look for a real address again (home Wi-Fi beats the tunnel).
                    if c.isClient, c.status == .unreachable { c.probe(keepCurrent: false) }
                    else if c.isClient, c.viaAnywhere { c.probe(keepCurrent: true) }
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
    func connect(to address: String, hash: String, fingerprint: String = "", more: [String] = [], p2p: String = "", relays: [String] = []) -> Bool {
        var urls: [String] = []
        for candidate in [address] + more {
            if let clean = Self.cleanBase(candidate), !urls.contains(clean) { urls.append(clean) }
        }
        let tunnelId = RemoteLink.cleanP2P(p2p)
        guard !urls.isEmpty || !tunnelId.isEmpty else { return false }
        if let first = urls.first, let firstURL = URL(string: first),
           ScriptMessageProxy.isLocal(firstURL.host ?? ""), firstURL.port == AppModel.shared.port { return false }   // that's this Mac
        var next = RemoteLink()
        next.urls = urls
        next.p2p = tunnelId
        next.relays = relays.filter { AnywhereTunnel.usableRelay($0) }
        next.fingerprint = RemoteAuth.normalise(fingerprint)
        // Same server as before? Keep its token.
        if let old = link, !old.token.isEmpty,
           old.urls.contains(where: { urls.contains($0) }) || (!tunnelId.isEmpty && old.p2p == tunnelId) {
            next.token = old.token; next.id = old.id; next.name = old.name; next.secure = old.secure
            if next.p2p.isEmpty { next.p2p = old.p2p; next.relays = old.relays }
        }
        AnywhereTunnel.shared.stop()
        viaAnywhere = false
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

    /// `nimbus://pair?u=<urls csv>&c=<code>&s=<server id>&f=<fingerprint>&n=<tunnel id>` (the pairing QR's content).
    @discardableResult
    func connect(pairLink: String) -> Bool {
        guard pairLink.count < 2000, let comps = URLComponents(string: pairLink), comps.scheme?.lowercased() == "nimbus",
              (comps.host ?? "") == "pair" else { return false }
        var q: [String: String] = [:]
        for item in comps.queryItems ?? [] { q[item.name] = item.value ?? "" }
        let urls = (q["u"] ?? "").split(separator: ",").map(String.init)
        let code = (q["c"] ?? "").filter { $0.isASCII && $0.isNumber }
        let tunnelId = RemoteLink.cleanP2P(q["n"])
        guard !urls.isEmpty || !tunnelId.isEmpty else { return false }
        return connect(to: urls.first ?? "", hash: code.count == 6 || code.count == 9 ? "#/pair?c=\(code)" : "#/signin",
                       fingerprint: q["f"] ?? "", more: Array(urls.dropFirst()), p2p: tunnelId)
    }

    /// Just the 9-digit pairing code: find the server through its published record, then reach it through the
    /// tunnel from whatever network this Mac is on. Nil when it worked, else a message for the page.
    func connect(code: String) async -> String? {
        let found = await Task.detached { AnywhereTunnel.lookup(code: code) }.value
        switch found {
        case .failure(let failure):
            return failure.message
        case .success(let server):
            let digits = code.filter { $0.isASCII && $0.isNumber }
            return connect(to: "", hash: "#/pair?c=\(digits)", p2p: server.id, relays: server.relay.isEmpty ? [] : [server.relay])
                ? nil : "Couldn't open that server."
        }
    }

    /// Forget the server. `signOut` also revokes this device's token on the server first.
    func leave(signOut: Bool, completion: @escaping () -> Void) {
        guard let old = link else { completion(); return }
        let base = activeURL
        let wasTunnel = viaAnywhere
        probeTask?.cancel()
        retryTimer?.invalidate(); retryTimer = nil
        monitor?.cancel(); monitor = nil
        stopBrowsing()
        let finish = { [weak self] in
            AnywhereTunnel.shared.stop()
            self?.viaAnywhere = false
            guard let self else { return }
            var hosts = Set(old.urls.compactMap { URL(string: $0)?.host?.lowercased() })
            if wasTunnel, let h = base?.host { hosts.insert(h.lowercased()) }   // the tunnel's cookie (127.0.0.1)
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
        // https first at each place; once the server has answered over https, plain http on a network is never used again
        let candidates = RemoteLink.ordered(link.urls, secure: link.secure)
        let wantId = link.id
        let tunnelId = link.p2p
        let relays = link.relays
        let current = activeURL
        let onTunnel = viaAnywhere
        if current == nil { status = .connecting }
        probeTask = Task { [weak self] in
            // Still fine where we are on a real address? Then don't move (a reload would interrupt what's on screen).
            // (Unless we're on a plain address and the server now has an encrypted one: move to that, once.)
            let canUpgrade = current?.scheme?.lowercased() == "http" && !RemoteLink.privateHTTP(current?.absoluteString ?? "")
                && candidates.contains { $0.lowercased().hasPrefix("https://") }
            if keepCurrent, !onTunnel, !canUpgrade, let current, await ClientMode.ping(current, expecting: wantId) != nil { return }
            // Every known address at once; the best (earliest in the list) that answers wins.
            if let (url, id) = await ClientMode.firstAnswering(candidates, expecting: wantId) {
                guard !Task.isCancelled else { return }
                self?.reached(url, id: id, tunnel: false)
                return
            }
            guard !Task.isCancelled else { return }
            // On the tunnel already and it still answers: stay.
            if onTunnel, let current, await ClientMode.ping(current, expecting: wantId, timeout: 8) != nil { return }
            guard !Task.isCancelled else { return }
            // None answered: from anywhere, through the zero-setup tunnel (no setup on either side).
            if !tunnelId.isEmpty, AnywhereTunnel.available {
                let fresh = onTunnel                       // the old tunnel stopped answering: start a new one
                let base = await Task.detached { AnywhereTunnel.shared.open(id: tunnelId, relays: relays, fresh: fresh) }.value
                if let base, !Task.isCancelled {
                    // The first request through a new tunnel finds the server (direct or via relay): allow time.
                    for wait in [10.0, 15.0] {
                        if let id = await ClientMode.ping(base, expecting: wantId, timeout: wait) {
                            guard !Task.isCancelled else { return }
                            self?.reached(base, id: id, tunnel: true)
                            return
                        }
                        if Task.isCancelled { return }
                    }
                }
            }
            guard !Task.isCancelled else { return }
            self?.unreachable()
        }
    }

    /// Ping every candidate at once; the earliest in `candidates` that answers (after all have answered or timed out).
    private nonisolated static func firstAnswering(_ candidates: [String], expecting id: String) async -> (URL, String)? {
        let urls = candidates.compactMap { URL(string: $0) }.filter { !RemoteAuth.isTunnel($0) }
        guard !urls.isEmpty else { return nil }
        var results = [Int: String]()
        await withTaskGroup(of: (Int, String?).self) { group in
            for (i, u) in urls.enumerated() {
                group.addTask { (i, await ClientMode.ping(u, expecting: id)) }
            }
            for await (i, got) in group {
                if let got { results[i] = got }
                if results[0] != nil { group.cancelAll(); break }     // the best one answered: no need to wait
            }
        }
        guard let best = results.keys.min(), let got = results[best] else { return nil }
        return (urls[best], got)
    }

    private func reached(_ url: URL, id: String, tunnel: Bool) {
        guard var l = link else { return }
        if !tunnel, viaAnywhere { AnywhereTunnel.shared.stop() }      // a real address answers again: drop the tunnel
        viaAnywhere = tunnel
        if l.id.isEmpty, !id.isEmpty { l.id = id; link = l; persist() }
        if !tunnel, !l.secure, url.scheme?.lowercased() == "https" { l.secure = true; link = l; persist() }   // never back to plain http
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
        AnywhereTunnel.shared.stop()
        viaAnywhere = false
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
    private nonisolated static func ping(_ base: URL, expecting id: String, timeout: TimeInterval = 3) async -> String? {
        guard let url = URL(string: "api/ping", relativeTo: base) else { return nil }
        var req = URLRequest(url: url.absoluteURL)
        req.timeoutInterval = timeout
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
                // a pinned certificate is only replaced through the tunnel, where iroh has already proved it's our server
                if let fp = server["fingerprint"] as? String, !fp.isEmpty, l.fingerprint.isEmpty || self.viaAnywhere { l.fingerprint = RemoteAuth.normalise(fp) }
                // Zero-setup remote access: learned on any visit, so devices paired before it existed get it too.
                if let p2p = server["p2p"] as? [String: Any] {
                    let tid = RemoteLink.cleanP2P(p2p["id"] as? String)
                    if !tid.isEmpty { l.p2p = tid }
                    let relays = ((p2p["relays"] as? [Any]) ?? []).compactMap { $0 as? String }.filter { $0.hasPrefix("http") }
                    if !relays.isEmpty { l.relays = Array(relays.prefix(4)) }
                }
                var urls: [String] = []
                for entry in (server["urls"] as? [Any]) ?? [] {
                    var raw: String?
                    var kind = ""
                    if let d = entry as? [String: Any] { raw = d["url"] as? String; kind = (d["kind"] as? String) ?? "" }
                    else { raw = entry as? String }
                    if let raw, let clean = ClientMode.cleanBase(raw), !urls.contains(clean),
                       !RemoteAuth.isTunnel(URL(string: clean)) {
                        urls.append(clean)
                        if !kind.isEmpty { self.kinds[clean] = kind }
                    }
                }
                // Signed-in answers list every address; keep the ones we already know after them.
                if sentToken, !l.token.isEmpty, !urls.isEmpty {
                    for old in l.urls where !urls.contains(old) && !RemoteAuth.isTunnel(URL(string: old)) { urls.append(old) }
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
        if viaAnywhere { return remoteDefault }
        let key = Self.cleanBase(url.absoluteString) ?? ""
        let lan = kinds[key].map { $0 == "lan" } ?? Self.looksLocal(url.host ?? "")
        return lan ? lanDefault : remoteDefault
    }

    /// Connected to another server over its home network (not the internet / Tailscale). Auto then asks the server to
    /// play the file untouched (`direct:true`) and only falls back to the converted ladder if it stalls.
    var onHomeNetwork: Bool {
        guard isClient, let url = activeURL else { return true }
        if viaAnywhere { return false }                 // the tunnel is the internet, even though it's 127.0.0.1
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
        guard let host = url.host, RemoteAuth.isRemote(url), let token = link?.token, !token.isEmpty else { load(); return }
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
            "canConnectCode": AnywhereTunnel.available,
            "deviceName": Host.current().localizedName ?? "Mac",
            "lanServers": lanServers.map { ["name": $0.name, "url": $0.url] },
            "alsoServe": AppModel.shared.alsoServeLocally,
        ]
        if isClient {
            info["client"] = ["mode": "client", "server": serverName, "url": activeURL?.absoluteString ?? "",
                              "pinned": !(link?.fingerprint.isEmpty ?? true),
                              "anywhere": viaAnywhere, "anywherePath": viaAnywhere ? AnywhereTunnel.shared.path : ""]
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
