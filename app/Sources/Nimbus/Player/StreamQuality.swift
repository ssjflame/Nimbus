import Foundation

/// Quality choices for converting a film on the fly while it streams (server: transcode.py, /api/stream/*).
enum StreamQuality: String, CaseIterable, Hashable {
    case original
    case auto
    case p1080 = "1080p"
    case p720 = "720p"
    case p480 = "480p"
    case saver

    var label: String {
        switch self {
        case .original: return "Original"
        case .auto: return "Auto"
        case .p1080: return "1080p"
        case .p720: return "720p"
        case .p480: return "480p"
        case .saver: return "Data saver"
        }
    }

    var detail: String {
        switch self {
        case .original: return "The file itself, full quality"
        case .auto: return "Changes with your connection as you watch"
        case .p1080: return "About 6 Mbit/s"
        case .p720: return "About 3 Mbit/s"
        case .p480: return "About 1.3 Mbit/s"
        case .saver: return "360p at about 0.7 Mbit/s"
        }
    }

    /// Video + sound, kbit/s (the server's ladder). Used by Auto to judge whether the connection can carry a step.
    var kbps: Double {
        switch self {
        case .p1080: return 6160
        case .p720: return 3128
        case .p480: return 1296
        case .saver: return 700
        case .original, .auto: return 0
        }
    }

    /// The steps Auto moves between, smallest first.
    static let autoLadder: [StreamQuality] = [.saver, .p480, .p720, .p1080]
}

/// A sound track or picture subtitle the server can put into a converted stream.
struct StreamTrack: Hashable {
    let index: Int
    let label: String
    let selected: Bool
}

/// One step of an adaptive (Auto) session: a variant of the server's master playlist.
struct StreamRendition: Hashable {
    let id: String          // "original", "1080p", "720p", "480p", "2160p"
    let kbps: Double
    let height: Int
    let bandwidth: Int?     // the exact BANDWIDTH= in the master (mpv reports it as the track's hls-bitrate)
    let index: Int?         // position in the master playlist
}

/// One converted stream handed out by the server.
struct StreamStart {
    let session: String
    let url: URL
    let subtitles: [SubtitleFile]
    var quality: String = ""                 // what the server actually chose (it never upscales)
    var audioTracks: [StreamTrack] = []
    var pictureSubtitles: [StreamTrack] = []
    /// Auto sessions: the master's variants. Quality changes are then mpv `vid` switches, not new loads.
    var adaptive = false
    var renditions: [StreamRendition] = []
    /// Auto at home (`direct:true`): the server says play the file itself; ask again with its fallback if it stalls.
    var directAuto = false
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
    /// adaptive: ask for an Auto ladder (master playlist) that starts on `quality`'s step.
    static func start(baseURL: URL, video: String, quality: StreamQuality, start: Double, client: String,
                      audio: Int? = nil, burn: Int? = nil, adaptive: Bool = false, direct: Bool? = nil) async -> (StreamStart?, String?) {
        guard let url = URL(string: "api/stream/start", relativeTo: baseURL) else { return (nil, nil) }
        var body: [String: Any] = ["video": video, "quality": adaptive ? "auto" : quality.rawValue, "start": start, "client": client, "channels": 6]
        if adaptive, quality.kbps > 0 { body["kbps"] = quality.kbps * 1.3 }      // the server starts the ladder on this step
        if let audio { body["audio"] = audio }
        if let burn { body["subs"] = ["burn": burn] }
        if let direct { body["direct"] = direct }
        let (json, status) = await post(url, body)
        if status == 200, let json, (json["direct"] as? Bool) == true, (json["auto"] as? Bool) == true {
            var out = StreamStart(session: (json["session"] as? String) ?? "", url: baseURL, subtitles: [])
            out.directAuto = true
            out.quality = "original"
            return (out, nil)
        }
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
        func tracks(_ key: String) -> [StreamTrack] {
            ((json[key] as? [[String: Any]]) ?? []).compactMap { (t: [String: Any]) -> StreamTrack? in
                guard let i = t["index"] as? Int else { return nil }
                return StreamTrack(index: i, label: (t["label"] as? String) ?? "Track \(i + 1)", selected: (t["selected"] as? Bool) ?? false)
            }
        }
        var out = StreamStart(session: id, url: streamURL, subtitles: subs)
        out.quality = (json["quality"] as? String) ?? ""
        out.audioTracks = tracks("audioTracks")
        out.pictureSubtitles = tracks("pictureSubtitles")
        out.adaptive = (json["adaptive"] as? Bool) ?? false
        out.renditions = ((json["renditions"] as? [[String: Any]]) ?? []).compactMap { (r: [String: Any]) -> StreamRendition? in
            guard let id = r["id"] as? String else { return nil }
            return StreamRendition(id: id, kbps: (r["kbps"] as? NSNumber)?.doubleValue ?? 0,
                                   height: (r["height"] as? NSNumber)?.intValue ?? 0,
                                   bandwidth: (r["bandwidth"] as? NSNumber)?.intValue,
                                   index: (r["index"] as? NSNumber)?.intValue)
        }
        return (out, nil)
    }

    /// true once the stream's playlist lists its first piece (for a master playlist: its first variant's), so mpv can
    /// start it without waiting. Polls every half second; false after `timeout` seconds.
    static func waitReady(_ url: URL, timeout: Double, preferBandwidth: Int? = nil) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        var playlist = url
        while Date() < deadline {
            if Task.isCancelled { return false }
            var req = URLRequest(url: playlist)
            req.cachePolicy = .reloadIgnoringLocalCacheData
            req.timeoutInterval = 10
            RemoteAuth.authorize(&req)
            if let got = try? await session.data(for: req),
               (got.1 as? HTTPURLResponse)?.statusCode == 200,
               let text = String(data: got.0, encoding: .utf8) {
                if text.contains("#EXTINF") { return true }
                if text.contains("#EXT-X-STREAM-INF"),
                   let variant = pickVariant(text, preferBandwidth: preferBandwidth),
                   let next = URL(string: variant, relativeTo: playlist)?.absoluteURL {
                    // master playlist: wait for the variant mpv will open first
                    playlist = next
                    continue
                }
                // not a playlist at all (e.g. a progressive file): nothing to wait for
                if !text.hasPrefix("#EXTM3U") { return true }
            }
            try? await Task.sleep(nanoseconds: 500_000_000)
        }
        return false
    }

    /// The variant URI in a master playlist whose BANDWIDTH is nearest `preferBandwidth` (else the first).
    static func pickVariant(_ master: String, preferBandwidth: Int?) -> String? {
        let lines = master.split(whereSeparator: \.isNewline).map { String($0).trimmingCharacters(in: .whitespaces) }
        var best: (uri: String, diff: Int)? = nil
        var pendingBW: Int? = nil
        var sawInf = false
        for line in lines {
            if line.hasPrefix("#EXT-X-STREAM-INF") {
                sawInf = true
                pendingBW = nil
                if let r = line.range(of: "BANDWIDTH=") {
                    let digits = line[r.upperBound...].prefix { $0.isNumber }
                    pendingBW = Int(digits)
                }
            } else if sawInf, !line.isEmpty, !line.hasPrefix("#") {
                let diff = (preferBandwidth != nil && pendingBW != nil) ? abs(pendingBW! - preferBandwidth!) : Int.max
                if best == nil || diff < best!.diff { best = (line, diff) }
                sawInf = false
            }
        }
        return best?.uri
    }

    static func stop(baseURL: URL, session id: String) {
        guard let url = URL(string: "api/stream/stop", relativeTo: baseURL) else { return }
        Task { _ = await post(url, ["session": id]) }
    }
}
