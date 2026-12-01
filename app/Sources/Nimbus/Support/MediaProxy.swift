import Foundation
import Network

/// Pure helpers for the loopback media proxy (no I/O, so they are easy to check by reading).
enum MediaProxyLogic {
    struct Request {
        var method: String
        var target: String
        var headers: [String: String]   // names lower-cased
    }

    /// Request headers passed on to the server unchanged (Range is what makes seeking work).
    static let forwardedRequestHeaders = ["range", "if-range", "accept", "if-none-match", "if-modified-since"]
    /// Response headers passed back to mpv.
    static let returnedResponseHeaders = ["Content-Type", "Content-Range", "Accept-Ranges", "Last-Modified", "ETag", "Cache-Control"]

    /// Parses "GET /path HTTP/1.1\r\nName: value\r\n…" (everything before the blank line).
    static func parseRequest(_ head: String) -> Request? {
        let lines = head.components(separatedBy: "\r\n")
        guard let first = lines.first else { return nil }
        let parts = first.split(separator: " ", omittingEmptySubsequences: true)
        guard parts.count >= 2 else { return nil }
        var headers: [String: String] = [:]
        for line in lines.dropFirst() {
            guard let colon = line.firstIndex(of: ":") else { continue }
            let name = line[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
            let value = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
            if !name.isEmpty { headers[name] = value }
        }
        return Request(method: String(parts[0]).uppercased(), target: String(parts[1]), headers: headers)
    }

    /// "/<secret>/o<index>/<rest>" → (index, "/<rest>"). nil when the secret or the shape is wrong.
    static func split(target: String, secret: String) -> (index: Int, rest: String)? {
        let prefix = "/" + secret + "/o"
        guard target.hasPrefix(prefix) else { return nil }
        let tail = target.dropFirst(prefix.count)
        guard let slash = tail.firstIndex(of: "/"), let index = Int(tail[..<slash]), index >= 0 else { return nil }
        return (index, String(tail[slash...]))
    }

    /// "https://host:8443" for a URL (scheme and host lower-cased; default port left out).
    static func origin(of url: URL) -> String? {
        guard let scheme = url.scheme?.lowercased(), let host = url.host?.lowercased(), !host.isEmpty else { return nil }
        let shownHost = host.contains(":") ? "[" + host + "]" : host
        if let port = url.port { return scheme + "://" + shownHost + ":" + String(port) }
        return scheme + "://" + shownHost
    }

    /// Path + query of a URL exactly as it goes on the wire (still percent-encoded).
    static func pathAndQuery(of url: URL) -> String {
        guard let comps = URLComponents(url: url, resolvingAgainstBaseURL: true) else { return url.path }
        var s = comps.percentEncodedPath.isEmpty ? "/" : comps.percentEncodedPath
        if let q = comps.percentEncodedQuery, !q.isEmpty { s += "?" + q }
        return s
    }

    /// Rewrites one reference inside an HLS playlist. Relative references are left alone (they already resolve
    /// against the proxied playlist address); server-absolute paths and absolute URLs are pointed back at the proxy.
    /// `mapAbsolute` returns the proxy address for an absolute URL of the connected server, or nil for anything else.
    static func rewriteReference(_ ref: String, ownPrefix: String, mapAbsolute: (URL) -> String?) -> String {
        if ref.hasPrefix("/") && !ref.hasPrefix("//") { return ownPrefix + ref }
        let lower = ref.lowercased()
        if lower.hasPrefix("https://") || lower.hasPrefix("http://"), let url = URL(string: ref), let mapped = mapAbsolute(url) {
            return mapped
        }
        return ref
    }

    /// Rewrites every reference in an HLS playlist: plain lines and URI="…" attributes on tag lines.
    static func rewritePlaylist(_ text: String, ownPrefix: String, mapAbsolute: (URL) -> String?) -> String {
        var out: [String] = []
        for rawLine in text.components(separatedBy: "\n") {
            let hadCR = rawLine.hasSuffix("\r")
            var line = hadCR ? String(rawLine.dropLast()) : rawLine
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty {
                // keep as is
            } else if trimmed.hasPrefix("#") {
                var result = ""
                var rest = Substring(line)
                while let open = rest.range(of: "URI=\"") {
                    result += rest[..<open.upperBound]
                    let after = rest[open.upperBound...]
                    guard let close = after.firstIndex(of: "\"") else { rest = after; break }
                    result += rewriteReference(String(after[..<close]), ownPrefix: ownPrefix, mapAbsolute: mapAbsolute)
                    rest = after[close...]
                }
                result += rest
                line = result
            } else {
                line = rewriteReference(trimmed, ownPrefix: ownPrefix, mapAbsolute: mapAbsolute)
            }
            out.append(hadCR ? line + "\r" : line)
        }
        return out.joined(separator: "\n")
    }
}

/// Loopback proxy between mpv and the server this Mac is connected to, used for HTTPS servers.
///
/// mpv can't check a self-signed certificate against the fingerprint pinned at pairing, and giving it the device
/// token means the token sits in mpv's options and logs. So for `https://` servers mpv never sees the real address:
/// it gets `http://127.0.0.1:<port>/<secret>/o<n>/<path>` and this proxy fetches the real thing through a URLSession
/// that pins the certificate (`RemoteAuth.evaluate`) and adds the `Authorization` header itself.
///
/// - Listens on 127.0.0.1 only, on a random port; every path must start with a random per-launch secret.
/// - Only ever connects to hosts of the connected server (`RemoteAuth.isRemoteHost`), only over https.
/// - Bodies are streamed, never held whole: when mpv stops reading, the download is paused until it catches up.
/// - HLS playlists are small and are rewritten so absolute references also come back through the proxy.
///
/// Plain-http servers (home Wi-Fi, Tailscale) are not proxied: there is no certificate to pin there, and they keep
/// working exactly as before.
final class MediaProxy: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    static let shared = MediaProxy()

    private static let highWater = 4 * 1024 * 1024      // pause the download above this many unsent bytes
    private static let lowWater = 1 * 1024 * 1024       // resume below this
    private static let maxPlaylist = 4 * 1024 * 1024
    private static let maxHead = 32 * 1024

    private let queue = DispatchQueue(label: "io.github.ssjflame.nimbus.mediaproxy")
    private let lock = NSLock()            // guards port + origins (read from any thread)
    private let startLock = NSLock()       // one start at a time
    private var port: UInt16 = 0
    private var origins: [String] = []
    private var listener: NWListener?
    private let secret: String

    // Only touched on `queue`.
    private var streams: [Int: ProxyStream] = [:]
    private lazy var session: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.requestCachePolicy = .reloadIgnoringLocalCacheData
        cfg.urlCache = nil
        cfg.httpCookieStorage = nil
        cfg.httpShouldSetCookies = false
        cfg.timeoutIntervalForRequest = 30
        cfg.timeoutIntervalForResource = 60 * 60 * 24
        let opq = OperationQueue()
        opq.maxConcurrentOperationCount = 1
        opq.underlyingQueue = queue
        return URLSession(configuration: cfg, delegate: self, delegateQueue: opq)
    }()

    private final class ProxyStream {
        let connection: NWConnection
        var task: URLSessionDataTask?
        var head = Data()
        var isHeadRequest = false
        var originIndex = 0
        var responseStarted = false
        var isPlaylist = false
        var playlist = Data()
        var playlistHead: [(String, String)] = []
        var playlistStatus = 200
        var pending = 0
        var suspended = false
        var closed = false
        init(_ connection: NWConnection) { self.connection = connection }
    }

    private override init() {
        var bytes = [UInt8](repeating: 0, count: 24)
        for i in bytes.indices { bytes[i] = UInt8.random(in: 0...255) }
        secret = bytes.map { String(format: "%02x", $0) }.joined()
        super.init()
    }

    // MARK: Addresses

    /// The address to hand to mpv for `url`: a loopback proxy address for the connected server over https,
    /// otherwise `url` itself (local files, this Mac's own server, plain-http servers, other hosts).
    func playable(_ url: URL) -> URL {
        guard !url.isFileURL, url.scheme?.lowercased() == "https", RemoteAuth.isRemoteHost(url.host),
              let origin = MediaProxyLogic.origin(of: url), let prefix = localPrefix(forOrigin: origin),
              let mapped = URL(string: prefix + MediaProxyLogic.pathAndQuery(of: url)) else { return url }
        return mapped
    }

    /// True when `url` points at this proxy (so callers know not to attach a token).
    func isProxied(_ url: URL) -> Bool {
        lock.lock(); defer { lock.unlock() }
        return port != 0 && url.host == "127.0.0.1" && url.port == Int(port) && url.path.hasPrefix("/" + secret + "/")
    }

    private func localPrefix(forOrigin origin: String, startIfNeeded: Bool = true) -> String? {
        let running = currentPort()
        guard let port = running != 0 ? running : (startIfNeeded ? ensureStarted() : nil) else { return nil }
        lock.lock()
        let index: Int
        if let found = origins.firstIndex(of: origin) {
            index = found
        } else {
            origins.append(origin)
            index = origins.count - 1
        }
        lock.unlock()
        return "http://127.0.0.1:" + String(port) + "/" + secret + "/o" + String(index)
    }

    private func originString(at index: Int) -> String? {
        lock.lock(); defer { lock.unlock() }
        return origins.indices.contains(index) ? origins[index] : nil
    }

    private func currentPort() -> UInt16 {
        lock.lock(); defer { lock.unlock() }
        return port
    }

    private func setPort(_ value: UInt16) {
        lock.lock()
        port = value
        lock.unlock()
    }

    // MARK: Listener

    /// Starts the listener on first use and returns its port (nil if it could not start).
    /// Never called on `queue`, so waiting for the listener here cannot deadlock.
    private func ensureStarted() -> UInt16? {
        let existing = currentPort()
        if existing != 0 { return existing }
        startLock.lock(); defer { startLock.unlock() }
        let again = currentPort()
        if again != 0 { return again }

        let params = NWParameters.tcp
        params.requiredLocalEndpoint = NWEndpoint.hostPort(host: NWEndpoint.Host.ipv4(IPv4Address.loopback), port: NWEndpoint.Port.any)
        params.allowLocalEndpointReuse = true
        guard let created = try? NWListener(using: params) else { return nil }
        let ready = DispatchSemaphore(value: 0)
        created.stateUpdateHandler = { [weak self, weak created] state in
            switch state {
            case .ready:
                if let raw = created?.port?.rawValue { self?.setPort(raw) }
                ready.signal()
            case .failed, .cancelled:
                self?.setPort(0)          // the next playable() starts a fresh listener
                ready.signal()
            default:
                break
            }
        }
        created.newConnectionHandler = { [weak self] connection in
            self?.accept(connection)
        }
        listener = created
        created.start(queue: queue)
        _ = ready.wait(timeout: .now() + 2)
        let started = currentPort()
        return started != 0 ? started : nil
    }

    // MARK: Connections (everything below runs on `queue`)

    private func accept(_ connection: NWConnection) {
        let stream = ProxyStream(connection)
        connection.stateUpdateHandler = { [weak self, weak stream] state in
            guard let self, let stream else { return }
            switch state {
            case .failed, .cancelled:
                self.close(stream)
            default:
                break
            }
        }
        connection.start(queue: queue)
        readHead(stream)
    }

    private func readHead(_ stream: ProxyStream) {
        stream.connection.receive(minimumIncompleteLength: 1, maximumLength: 16 * 1024) { [weak self] data, _, isComplete, error in
            guard let self, !stream.closed else { return }
            if let data, !data.isEmpty { stream.head.append(data) }
            if let end = stream.head.range(of: Data([13, 10, 13, 10])) {
                let headData = stream.head.subdata(in: stream.head.startIndex..<end.lowerBound)
                self.handle(stream, head: String(decoding: headData, as: UTF8.self))
            } else if error != nil || isComplete || stream.head.count > MediaProxy.maxHead {
                self.close(stream)
            } else {
                self.readHead(stream)
            }
        }
    }

    private func handle(_ stream: ProxyStream, head: String) {
        guard let request = MediaProxyLogic.parseRequest(head) else { return fail(stream, 400) }
        guard request.method == "GET" || request.method == "HEAD" else { return fail(stream, 405) }
        guard let (index, rest) = MediaProxyLogic.split(target: request.target, secret: secret) else { return fail(stream, 403) }
        guard let origin = originString(at: index), let url = URL(string: origin + rest),
              url.scheme?.lowercased() == "https", RemoteAuth.isRemoteHost(url.host) else { return fail(stream, 403) }

        var upstream = URLRequest(url: url)
        upstream.httpMethod = request.method
        upstream.cachePolicy = .reloadIgnoringLocalCacheData
        for name in MediaProxyLogic.forwardedRequestHeaders {
            if let value = request.headers[name] { upstream.setValue(value, forHTTPHeaderField: name) }
        }
        // No transparent gzip: the bytes and Content-Length mpv sees must be the ones the server sent.
        upstream.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
        RemoteAuth.authorize(&upstream)

        stream.isHeadRequest = request.method == "HEAD"
        stream.originIndex = index
        let task = session.dataTask(with: upstream)
        stream.task = task
        streams[task.taskIdentifier] = stream
        task.resume()
    }

    private func ownPrefix(_ index: Int) -> String {
        "http://127.0.0.1:" + String(currentPort()) + "/" + secret + "/o" + String(index)
    }

    private func statusLine(_ code: Int) -> String {
        let phrase: String
        switch code {
        case 200: phrase = "OK"
        case 206: phrase = "Partial Content"
        case 304: phrase = "Not Modified"
        case 400: phrase = "Bad Request"
        case 401: phrase = "Unauthorized"
        case 403: phrase = "Forbidden"
        case 404: phrase = "Not Found"
        case 405: phrase = "Method Not Allowed"
        case 416: phrase = "Range Not Satisfiable"
        case 502: phrase = "Bad Gateway"
        default: phrase = "Status"
        }
        return "HTTP/1.1 " + String(code) + " " + phrase + "\r\n"
    }

    private func sendHead(_ stream: ProxyStream, status: Int, headers: [(String, String)]) {
        var text = statusLine(status)
        for (name, value) in headers where !value.contains("\r") && !value.contains("\n") {
            text += name + ": " + value + "\r\n"
        }
        text += "Connection: close\r\n\r\n"
        stream.responseStarted = true
        send(stream, Data(text.utf8))
    }

    /// Sends bytes to mpv and pauses the download while mpv is behind (it stops reading when its cache is full).
    private func send(_ stream: ProxyStream, _ data: Data) {
        guard !stream.closed, !data.isEmpty else { return }
        let count = data.count
        stream.pending += count
        stream.connection.send(content: data, completion: .contentProcessed { [weak self] error in
            guard let self else { return }
            stream.pending -= count
            if error != nil { return self.close(stream) }
            if stream.suspended && stream.pending < MediaProxy.lowWater {
                stream.suspended = false
                stream.task?.resume()
            }
        })
        if !stream.suspended && stream.pending > MediaProxy.highWater {
            stream.suspended = true
            stream.task?.suspend()
        }
    }

    private func finish(_ stream: ProxyStream) {
        guard !stream.closed else { return }
        let connection = stream.connection
        connection.send(content: nil, contentContext: .finalMessage, isComplete: true, completion: .contentProcessed { [weak self] _ in
            self?.close(stream)
        })
    }

    private func fail(_ stream: ProxyStream, _ status: Int) {
        guard !stream.closed else { return }
        if !stream.responseStarted {
            sendHead(stream, status: status, headers: [("Content-Length", "0")])
        }
        finish(stream)
    }

    private func close(_ stream: ProxyStream) {
        guard !stream.closed else { return }
        stream.closed = true
        if let task = stream.task {
            streams[task.taskIdentifier] = nil
            if stream.suspended { task.resume() }   // a suspended task must be resumed for cancel to complete
            task.cancel()
        }
        stream.task = nil
        stream.connection.stateUpdateHandler = nil
        stream.connection.cancel()
    }

    // MARK: URLSession (delegate queue = `queue`)

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let (disposition, credential) = RemoteAuth.evaluate(challenge)
        completionHandler(disposition, credential)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let (disposition, credential) = RemoteAuth.evaluate(challenge)
        completionHandler(disposition, credential)
    }

    /// Redirects are followed only to the connected server itself, over https, and get the token again.
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        guard let url = request.url, url.scheme?.lowercased() == "https", RemoteAuth.isRemoteHost(url.host) else {
            return completionHandler(nil)
        }
        var next = request
        RemoteAuth.authorize(&next)
        completionHandler(next)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        guard let stream = streams[dataTask.taskIdentifier], !stream.closed, let http = response as? HTTPURLResponse else {
            return completionHandler(.cancel)
        }
        var headers: [(String, String)] = []
        for name in MediaProxyLogic.returnedResponseHeaders {
            if let value = http.value(forHTTPHeaderField: name) { headers.append((name, value)) }
        }
        let type = (http.value(forHTTPHeaderField: "Content-Type") ?? "").lowercased()
        let path = (http.url ?? dataTask.originalRequest?.url)?.path.lowercased() ?? ""
        let playlist = (type.contains("mpegurl") || path.hasSuffix(".m3u8")) && http.statusCode == 200 && !stream.isHeadRequest
        if playlist {
            // Small text file: collected whole, rewritten, then sent with its new length.
            stream.isPlaylist = true
            stream.playlistStatus = http.statusCode
            stream.playlistHead = headers.filter { $0.0 != "Content-Range" && $0.0 != "Accept-Ranges" }
        } else {
            let encoding = (http.value(forHTTPHeaderField: "Content-Encoding") ?? "identity").lowercased()
            if encoding == "identity" || encoding.isEmpty, let length = http.value(forHTTPHeaderField: "Content-Length") {
                headers.append(("Content-Length", length))
            }
            sendHead(stream, status: http.statusCode, headers: headers)
            if stream.isHeadRequest {
                completionHandler(.cancel)
                streams[dataTask.taskIdentifier] = nil
                stream.task = nil
                finish(stream)
                return
            }
        }
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard let stream = streams[dataTask.taskIdentifier], !stream.closed else { return }
        if stream.isPlaylist {
            stream.playlist.append(data)
            if stream.playlist.count > MediaProxy.maxPlaylist { fail(stream, 502) }
        } else {
            send(stream, data)
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let stream = streams[task.taskIdentifier] else { return }
        streams[task.taskIdentifier] = nil
        stream.task = nil
        guard !stream.closed else { return }
        if error != nil {
            // Before any byte went out mpv gets a clean 502; mid-stream the connection just ends and mpv reconnects
            // with a Range request, exactly as it does against the server directly.
            return fail(stream, 502)
        }
        if stream.isPlaylist {
            let prefix = ownPrefix(stream.originIndex)
            let text = String(decoding: stream.playlist, as: UTF8.self)
            let rewritten = MediaProxyLogic.rewritePlaylist(text, ownPrefix: prefix) { [weak self] url in
                guard let self, url.scheme?.lowercased() == "https", RemoteAuth.isRemoteHost(url.host),
                      let origin = MediaProxyLogic.origin(of: url),
                      let mapped = self.localPrefix(forOrigin: origin, startIfNeeded: false) else { return nil }
                return mapped + MediaProxyLogic.pathAndQuery(of: url)
            }
            let body = Data(rewritten.utf8)
            var headers = stream.playlistHead
            headers.append(("Content-Length", String(body.count)))
            sendHead(stream, status: stream.playlistStatus, headers: headers)
            send(stream, body)
        }
        finish(stream)
    }
}
