import Foundation

/// One external subtitle offered by Nimbus.
struct SubtitleFile: Hashable {
    let url: URL
    let label: String
    let lang: String
    let offset: Double      // seconds, same meaning as the web player (cue time + offset)
}

/// One playable video (a film, or one episode).
struct PlayItem: Hashable {
    let id: String          // Nimbus video id = library-relative path (also used for /api/markers and progress)
    let path: String
    let url: URL            // http://127.0.0.1:PORT/media/… — the raw file, streamed with byte ranges
    /// Absolute path of the file on this Mac, when known (bridge `localPath`, or `localPath` from /api/mediainfo).
    /// The player opens it directly — much faster seeking than streaming it back through the server.
    var localPath: String? = nil
    /// Skip-intro times set by hand in the Nimbus editor (`skipIntro` on the title/episode) — fallback markers.
    var editorIntro: ClosedRange<Double>? = nil
    /// Extras for the player's Episodes panel (all optional; older pages don't send them).
    var overview: String? = nil         // episode synopsis
    var runtimeMinutes: Int? = nil
    var resumeAt: Double? = nil         // saved position in seconds when playback was requested
    var watchedFraction: Double = 0     // 0…1 of the episode already watched
    var watched: Bool = false           // finished
    var remote: Bool = false            // lives on a cloud folder (Google Drive)
    let title: String
    let subtitle: String    // "S10:E11 “Hell on Earth 2006”" or the year
    let season: Int?
    let episode: Int?
    let episodeTitle: String?
    let thumb: URL?
    let subtitles: [SubtitleFile]
}

/// One copy of a film when linked devices hold it more than once ("4K · Mac", "720p · NAS").
struct VersionOption: Hashable {
    let path: String        // that copy's video path (what the page switches to)
    let label: String
    let selected: Bool      // the copy this request plays
}

/// The bridge "play" message (see BRIDGE.md).
struct PlayRequest {
    let titleId: String
    let title: String
    let type: String
    let items: [PlayItem]
    var current: Int
    var start: Double
    let backdrop: URL?
    /// The web player's subtitle style (`STATE.prefs.subStyle`), nil if the user never customised it.
    let subStyle: [String: Any]?
    /// Audio-language preferences from the page (lang.js): languages to try, show key, subtitle pairing.
    var audioPrefs: AudioPrefs
    /// Nimbus theme accent from the page ("#5ab8ff"), if the page sends one; nil = default cloud blue.
    let themeAccentHex: String?
    /// Other copies of this film on linked devices (empty unless there are at least two).
    var versions: [VersionOption] = []
    /// Settings → Playback → "Quality on this device" (the page's localStorage): auto | max | 1080p | 720p | 480p | saver.
    var deviceQuality: String?
    /// Settings → Playback · upscaling on this device ({mode, preset, when}; upscale.js) and whether the title is animated.
    var upscale: [String: Any]?
    var animated = false

    init?(message m: [String: Any], baseURL: URL) {
        func url(_ any: Any?) -> URL? {
            guard let s = any as? String, !s.isEmpty,
                  let u = URL(string: s, relativeTo: baseURL)?.absoluteURL else { return nil }
            // Web addresses only: mpv also understands file://, lavfi://, edl://, ytdl:// … and the page that sends
            // this may be another person's server (client mode). Local files are reached only through `localPath`
            // checks in LocalMedia, never through a URL from the page.
            return ["http", "https"].contains(u.scheme?.lowercased() ?? "") ? u : nil
        }
        func double(_ any: Any?) -> Double? { (any as? NSNumber)?.doubleValue }
        func int(_ any: Any?) -> Int? { (any as? NSNumber)?.intValue }

        var items: [PlayItem] = []
        let rawItems: [[String: Any]]
        if let list = m["items"] as? [[String: Any]] {
            rawItems = list
        } else {
            rawItems = [m]    // simple form: {action:"play", id, path, url, title, …}
        }
        for raw in rawItems {
            let path = (raw["path"] as? String) ?? (raw["id"] as? String) ?? ""
            guard !path.isEmpty else { continue }
            let mediaURL = url(raw["url"]) ?? URL(string: "media/" + path.split(separator: "/").map {
                String($0).addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? String($0)
            }.joined(separator: "/"), relativeTo: baseURL)?.absoluteURL
            guard let mediaURL else { continue }
            let subs: [SubtitleFile] = ((raw["subtitles"] as? [[String: Any]]) ?? []).compactMap { s in
                guard let u = url(s["url"]) else { return nil }
                return SubtitleFile(url: u,
                                    label: (s["label"] as? String) ?? (s["lang"] as? String) ?? "Subtitles",
                                    lang: (s["lang"] as? String) ?? "",
                                    offset: double(s["offset"]) ?? 0)
            }
            var it = PlayItem(
                id: (raw["id"] as? String) ?? path,
                path: path,
                url: mediaURL,
                title: (raw["title"] as? String) ?? (m["title"] as? String) ?? "",
                subtitle: (raw["subtitle"] as? String) ?? "",
                season: int(raw["season"]),
                episode: int(raw["episode"]),
                episodeTitle: raw["episodeTitle"] as? String,
                thumb: url(raw["thumb"]),
                subtitles: subs)
            if let lp = raw["localPath"] as? String, lp.hasPrefix("/") { it.localPath = lp }
            if let o = raw["overview"] as? String, !o.isEmpty { it.overview = o }
            if let rt = int(raw["runtime"]), rt > 0 { it.runtimeMinutes = rt }
            it.remote = (raw["remote"] as? Bool) ?? false
            if let pr = raw["progress"] as? [String: Any], let d = double(pr["d"]), d > 0 {
                let t = max(0, double(pr["t"]) ?? 0)
                it.watched = (pr["done"] as? Bool) ?? false
                it.watchedFraction = it.watched ? 1 : min(1, t / d)
                if !it.watched, t / d < 0.95 { it.resumeAt = t }
                if it.runtimeMinutes == nil { it.runtimeMinutes = max(1, Int((d / 60).rounded())) }
            }
            if let si = raw["skipIntro"] as? [String: Any], let e = double(si["end"]) {
                let s = double(si["start"]) ?? 0
                if e > s + 5 { it.editorIntro = s...e }
            }
            items.append(it)
        }
        guard !items.isEmpty else { return nil }
        self.items = items
        self.current = min(max(int(m["current"]) ?? 0, 0), items.count - 1)
        self.start = max(0, double(m["start"]) ?? double(m["startAt"]) ?? 0)
        self.titleId = (m["titleId"] as? String) ?? items[0].id
        self.title = (m["title"] as? String) ?? items[0].title
        self.type = (m["type"] as? String) ?? (items.count > 1 ? "show" : "movie")
        self.backdrop = url(m["backdrop"])
        self.subStyle = m["subStyle"] as? [String: Any]
        self.audioPrefs = AudioPrefs(m["audioPrefs"] as? [String: Any])
        self.themeAccentHex = (m["themeAccent"] as? String) ?? ((m["theme"] as? [String: Any])?["accent"] as? String)
        let rawVersions = (m["versions"] as? [[String: Any]]) ?? []
        let parsed: [VersionOption] = rawVersions.compactMap { v in
            guard let p = v["path"] as? String, !p.isEmpty else { return nil }
            return VersionOption(path: p, label: (v["label"] as? String) ?? "Version", selected: (v["selected"] as? Bool) ?? false)
        }
        self.versions = parsed.count > 1 ? parsed : []
        self.deviceQuality = m["quality"] as? String
        self.upscale = m["upscale"] as? [String: Any]
        self.animated = (m["animated"] as? Bool) ?? false
    }
}
