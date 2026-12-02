import Foundation
import CryptoKit
import Security

/// The Nimbus server this Mac is connected to when it runs as a client ("Connect to a server").
/// Saved between launches: addresses to try, the HTTPS certificate fingerprint to pin, and (in the Keychain) this
/// device's token.
struct RemoteLink: Codable, Equatable {
    var id: String = ""
    var name: String = ""
    /// Candidate base URLs ("http://192.168.1.20:8000"), best first: home Wi-Fi → direct → Tailscale.
    var urls: [String] = []
    /// SHA-256 of the server's self-signed certificate (lower-case hex), "" until known.
    var fingerprint: String = ""
    var token: String = ""
    /// The server's zero-setup remote-access id (iroh; "n=" in the pairing link, server.p2p.id in /api/auth/state).
    /// When no address answers, the app reaches the server through a local tunnel to this id. "" = not known.
    var p2p: String = ""
    /// Relays the server uses for that tunnel (optional hints).
    var relays: [String] = []
    /// The server has answered over https with the pinned certificate: plain http across a network is never used
    /// for it again (Tailscale and this Mac itself excepted, see `privateHTTP`).
    var secure: Bool = false

    init() {}

    // Links saved by older versions lack the newer keys: every field is optional when reading.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decodeIfPresent(String.self, forKey: .id) ?? ""
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        urls = try c.decodeIfPresent([String].self, forKey: .urls) ?? []
        fingerprint = try c.decodeIfPresent(String.self, forKey: .fingerprint) ?? ""
        token = try c.decodeIfPresent(String.self, forKey: .token) ?? ""
        p2p = try c.decodeIfPresent(String.self, forKey: .p2p) ?? ""
        relays = try c.decodeIfPresent([String].self, forKey: .relays) ?? []
        secure = try c.decodeIfPresent(Bool.self, forKey: .secure) ?? false
    }

    /// Plain http that never crosses a network unencrypted: this Mac itself, or Tailscale (WireGuard encrypts it).
    static func privateHTTP(_ url: String) -> Bool {
        guard let u = URL(string: url), u.scheme?.lowercased() == "http", let host = u.host?.lowercased() else { return false }
        if host == "localhost" || host == "::1" || host.hasPrefix("127.") || host.hasSuffix(".ts.net") || host.hasPrefix("fd7a:115c:a1e0:") { return true }
        let parts = host.split(separator: ".").compactMap { Int($0) }
        return parts.count == 4 && host.filter({ $0 == "." }).count == 3 && parts[0] == 100 && (64...127).contains(parts[1])   // 100.64.0.0/10
    }

    /// Addresses in the order to try them: the server's own order of places (home Wi-Fi, internet, Tailscale) stays,
    /// and at each place the encrypted address goes first. With `secure`, plain http across a network is left out.
    static func ordered(_ urls: [String], secure: Bool) -> [String] {
        func host(_ s: String) -> String { URL(string: s)?.host?.lowercased() ?? s }
        func isHTTPS(_ s: String) -> Bool { s.lowercased().hasPrefix("https://") }
        var hosts: [String] = []
        for u in urls where !hosts.contains(host(u)) { hosts.append(host(u)) }
        let kept = urls.filter { !secure || isHTTPS($0) || privateHTTP($0) }
        return kept.enumerated().sorted { a, b in
            let ha = hosts.firstIndex(of: host(a.element)) ?? 0, hb = hosts.firstIndex(of: host(b.element)) ?? 0
            if ha != hb { return ha < hb }
            let ta = isHTTPS(a.element) ? 0 : 1, tb = isHTTPS(b.element) ? 0 : 1
            if ta != tb { return ta < tb }
            return a.offset < b.offset
        }.map { $0.element }
    }

    /// A usable tunnel id (lower-case letters/digits, 16–128 long), or "".
    static func cleanP2P(_ s: String?) -> String {
        let v = (s ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard (16...128).contains(v.count), v.allSatisfy({ ($0 >= "a" && $0 <= "z") || ($0 >= "0" && $0 <= "9") }) else { return "" }
        return v
    }
}

/// Thread-safe view of the current link for code that runs off the main thread (URLSession delegates, mpv set-up).
/// Only requests to the connected server's own hosts ever get the token or the pinned-certificate treatment.
enum RemoteAuth {
    private static let lock = NSLock()
    private static var hosts: Set<String> = []
    private static var token = ""
    private static var fingerprint = ""
    private static var p2pId = ""
    /// "127.0.0.1:<port>" while the connected server is reached through the zero-setup tunnel, else "".
    private static var tunnel = ""
    /// Called (on any thread) when an unknown certificate was accepted on first use, so it can be saved.
    static var onFirstUseFingerprint: ((String) -> Void)?

    static func update(_ link: RemoteLink?) {
        lock.lock(); defer { lock.unlock() }
        guard let link else { hosts = []; token = ""; fingerprint = ""; p2pId = ""; tunnel = ""; return }
        hosts = Set(link.urls.compactMap { URL(string: $0)?.host?.lowercased() })
        token = link.token
        fingerprint = normalise(link.fingerprint)
        p2pId = link.p2p
    }

    /// The tunnel's local address ("127.0.0.1:54321"), or nil when not tunnelled.
    static func setTunnel(_ authority: String?) {
        lock.lock(); defer { lock.unlock() }
        tunnel = authority ?? ""
    }

    static var isClient: Bool {
        lock.lock(); defer { lock.unlock() }
        return !hosts.isEmpty || !p2pId.isEmpty
    }

    /// Whether `url` is the tunnel to the connected server (host AND port: this Mac's own server is also on 127.0.0.1).
    static func isTunnel(_ url: URL?) -> Bool {
        guard let url else { return false }
        return isTunnel(host: url.host, port: url.port)
    }

    static func isTunnel(host: String?, port: Int?) -> Bool {
        guard let host = host?.lowercased(), let port, port > 0 else { return false }
        lock.lock(); defer { lock.unlock() }
        return !tunnel.isEmpty && tunnel == "\(host):\(port)"
    }

    /// A page origin (host + port) that belongs to the connected server.
    static func isRemoteOrigin(host: String?, port: Int?) -> Bool {
        isRemoteHost(host) || isTunnel(host: host, port: port)
    }

    /// The connected server, by any of its addresses or through the tunnel.
    static func isRemote(_ url: URL?) -> Bool {
        isRemoteHost(url?.host) || isTunnel(url)
    }

    static func isRemoteHost(_ host: String?) -> Bool {
        guard let host = host?.lowercased(), !host.isEmpty else { return false }
        lock.lock(); defer { lock.unlock() }
        return hosts.contains(host) || hosts.contains(host.trimmingCharacters(in: CharacterSet(charactersIn: "[]")))
    }

    /// The token for a request to `url`, or nil when the URL isn't the connected server.
    static func token(for url: URL?) -> String? {
        guard let url, isRemote(url) else { return nil }
        lock.lock(); defer { lock.unlock() }
        return token.isEmpty ? nil : token
    }

    static func authorize(_ request: inout URLRequest) {
        if let t = token(for: request.url) { request.setValue("Bearer " + t, forHTTPHeaderField: "Authorization") }
    }

    static func normalise(_ fp: String) -> String {
        fp.lowercased().filter { $0.isHexDigit }
    }

    static func sha256Hex(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    /// Decide a TLS server-trust challenge. The connected server's self-signed certificate is accepted only when it
    /// matches the pinned fingerprint; with no fingerprint yet, the first certificate seen is pinned (trust on first use).
    /// Everything else gets the system's normal checks.
    static func evaluate(_ challenge: URLAuthenticationChallenge) -> (URLSession.AuthChallengeDisposition, URLCredential?) {
        let space = challenge.protectionSpace
        guard space.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              let trust = space.serverTrust, isRemoteHost(space.host) else {
            return (.performDefaultHandling, nil)
        }
        guard let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate], let leaf = chain.first else {
            return (.cancelAuthenticationChallenge, nil)
        }
        let seen = sha256Hex(SecCertificateCopyData(leaf) as Data)
        lock.lock()
        let pinned = fingerprint
        lock.unlock()
        if !pinned.isEmpty {
            return seen == pinned ? (.useCredential, URLCredential(trust: trust)) : (.cancelAuthenticationChallenge, nil)
        }
        // A certificate the system already trusts (a real domain with a real certificate) needs no pin.
        if SecTrustEvaluateWithError(trust, nil) { return (.performDefaultHandling, nil) }
        lock.lock()
        fingerprint = seen
        lock.unlock()
        onFirstUseFingerprint?(seen)
        return (.useCredential, URLCredential(trust: trust))
    }

    // MARK: Keychain

    private static let service = "io.github.ssjflame.nimbus.server-link"
    private static let account = "current"

    private static let defaultsKey = "serverLink"

    /// Addresses, name and fingerprint live in the app's preferences; only the token is a Keychain secret. (If the
    /// Keychain can't be read — e.g. right after an update of this unsigned app — the link survives and the token is
    /// picked up again from the page's sign-in cookie.)
    static func loadLink() -> RemoteLink? {
        guard let data = UserDefaults.standard.data(forKey: defaultsKey),
              var link = try? JSONDecoder().decode(RemoteLink.self, from: data),
              !link.urls.isEmpty || !link.p2p.isEmpty else { return nil }
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
            kSecAttrAccount as String: account, kSecReturnData as String: true, kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var out: CFTypeRef?
        if SecItemCopyMatching(query as CFDictionary, &out) == errSecSuccess, let secret = out as? Data {
            link.token = String(data: secret, encoding: .utf8) ?? ""
        } else {
            link.token = ""
        }
        return link
    }

    static func saveLink(_ link: RemoteLink?) {
        let base: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: account,
        ]
        SecItemDelete(base as CFDictionary)
        guard let link else { UserDefaults.standard.removeObject(forKey: defaultsKey); return }
        var plain = link
        plain.token = ""
        if let data = try? JSONEncoder().encode(plain) { UserDefaults.standard.set(data, forKey: defaultsKey) }
        guard !link.token.isEmpty, let secret = link.token.data(using: .utf8) else { return }
        var add = base
        add[kSecValueData as String] = secret
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock
        SecItemAdd(add as CFDictionary, nil)
    }
}

/// URLSession delegate for every native request to a Nimbus server: pins the connected server's certificate.
final class PinningDelegate: NSObject, URLSessionDelegate {
    static let shared = PinningDelegate()

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let (disposition, credential) = RemoteAuth.evaluate(challenge)
        completionHandler(disposition, credential)
    }
}
