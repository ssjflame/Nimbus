import Foundation

/// Quality choices for converting a film on the fly while it streams (server: transcode.py, /api/stream/*).
enum StreamQuality: String, CaseIterable, Hashable {
    case original
    case p1080 = "1080p"
    case p720 = "720p"
    case p480 = "480p"
    case saver

    var label: String {
        switch self {
        case .original: return "Original"
        case .p1080: return "1080p"
        case .p720: return "720p"
        case .p480: return "480p"
        case .saver: return "Data saver"
        }
    }

    var detail: String {
        switch self {
        case .original: return "The file itself, full quality"
        case .p1080: return "About 6 Mbit/s"
        case .p720: return "About 3 Mbit/s"
        case .p480: return "About 1.3 Mbit/s"
        case .saver: return "720p at about 1.4 Mbit/s"
        }
    }
}

/// One converted stream handed out by the server.
struct StreamStart {
    let session: String
    let url: URL
    let subtitles: [SubtitleFile]
}

enum StreamAPI {
    private static let session: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 20
        return URLSession(configuration: cfg, delegate: PinningDelegate.shared, delegateQueue: nil)
    }()

    private static func post(_ url: URL, _ body: [String: Any]) async -> ([String: Any]?, Int) {
        var req = URLRequest(url: url.absoluteURL)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        RemoteAuth.authorize(&req)
        do {
            let (data, response) = try await session.data(for: req)
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            return ((try? JSONSerialization.jsonObject(with: data)) as? [String: Any], status)
        } catch {
            return (nil, 0)
        }
    }

    /// Returns the stream, or the server's reason it was refused (e.g. too many conversions at once).
    static func start(baseURL: URL, video: String, quality: StreamQuality, start: Double, client: String) async -> (StreamStart?, String?) {
        guard let url = URL(string: "api/stream/start", relativeTo: baseURL) else { return (nil, nil) }
        let body: [String: Any] = ["video": video, "quality": quality.rawValue, "start": start, "client": client, "channels": 6]
        let (json, status) = await post(url, body)
        guard status == 200, let json, let id = json["session"] as? String, let path = json["url"] as? String,
              let streamURL = URL(string: path, relativeTo: baseURL)?.absoluteURL else {
            return (nil, json?["error"] as? String)
        }
        var subs: [SubtitleFile] = []
        for s in (json["subtitles"] as? [[String: Any]]) ?? [] {
            guard let u = s["url"] as? String, let subURL = URL(string: u, relativeTo: baseURL)?.absoluteURL else { continue }
            subs.append(SubtitleFile(url: subURL, label: (s["label"] as? String) ?? "Subtitles",
                                     lang: (s["lang"] as? String) ?? "", offset: 0))
        }
        return (StreamStart(session: id, url: streamURL, subtitles: subs), nil)
    }

    static func stop(baseURL: URL, session id: String) {
        guard let url = URL(string: "api/stream/stop", relativeTo: baseURL) else { return }
        Task { _ = await post(url, ["session": id]) }
    }
}
