import Foundation

/// One result from `GET /api/subs/search` (OpenSubtitles / SubDL, see server.py `subs_search`).
struct SubSearchResult: Identifiable, Hashable {
    let id: String          // "os:<file id>" / "subdl:<url>" — passed back to /api/subs/download
    let lang: String        // "en"
    let language: String    // "English"
    let provider: String    // "OpenSubtitles" | "SubDL"
    let release: String     // release name the subtitle was made for
    let hashMatch: Bool     // timed against this exact file
    let synced: Bool        // hash match or the same release (no syncing needed)
    let hi: Bool            // hearing impaired (SDH)
    let trusted: Bool
    let ai: Bool            // machine translated
    let downloads: Int

    /// "Synced to your file · CC · OpenSubtitles · 12,345 downloads"
    var detail: String {
        var parts: [String] = []
        if hashMatch { parts.append("Synced to your file") } else if synced { parts.append("Same release") }
        if hi { parts.append("CC") }
        if ai { parts.append("AI") }
        parts.append(provider)
        if provider == "OpenSubtitles" { parts.append("\(downloads.formatted()) download\(downloads == 1 ? "" : "s")") }
        return parts.joined(separator: " · ")
    }
}

/// The Subtitles tab's "Download subtitles…" view.
enum SubFinderState: Equatable {
    case closed
    case searching
    case results([SubSearchResult], note: String?)
    case downloading(SubSearchResult)
    case failed(String)

    var isOpen: Bool { self != .closed }
}

/// HTTP + JSON parsing for the subtitle finder (kept out of PlayerModel so it can be read on its own).
enum SubFinderAPI {
    /// A search asks two providers and hashes the file (over the Drive mount): far slower than the 4 s app default.
    private static let session: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 60
        cfg.requestCachePolicy = .reloadIgnoringLocalCacheData
        return URLSession(configuration: cfg, delegate: PinningDelegate.shared, delegateQueue: nil)
    }()

    /// GET (body nil) or POST JSON; returns the JSON object (also for error statuses) and the HTTP status (0 = no answer).
    static func request(_ url: URL, body: [String: Any]? = nil) async -> ([String: Any]?, Int) {
        var req = URLRequest(url: url.absoluteURL)
        RemoteAuth.authorize(&req)
        if let body {
            req.httpMethod = "POST"
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        }
        do {
            let (data, response) = try await session.data(for: req)
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            return ((try? JSONSerialization.jsonObject(with: data)) as? [String: Any], status)
        } catch {
            return (nil, 0)
        }
    }

    /// Turns the search answer into the finder's state, with the same wording as the web player.
    static func searchState(_ json: [String: Any]?, status: Int) -> SubFinderState {
        guard let json else { return .failed("Couldn't reach the Nimbus server.") }
        if json["offline"] as? Bool == true { return .failed("You're offline — try again once you're back online.") }
        if let err = json["error"] as? String, !err.isEmpty {
            if err.contains("key") || err.contains("Settings") {
                return .failed("Add a free OpenSubtitles or SubDL key in Settings → Subtitles and subtitles are one click away.")
            }
            return .failed(err)
        }
        let list = results(json["results"])
        let errors = ((json["errors"] as? [String]) ?? []).joined(separator: "\n")
        if list.isEmpty { return .failed(errors.isEmpty ? "No subtitles found for this one." : errors) }
        return .results(list, note: errors.isEmpty ? nil : errors)
    }

    static func results(_ any: Any?) -> [SubSearchResult] {
        let raw = (any as? [[String: Any]]) ?? []
        let parsed: [SubSearchResult] = raw.compactMap { r in
            guard let id = r["id"] as? String, !id.isEmpty else { return nil }
            let lang = (r["lang"] as? String) ?? "en"
            return SubSearchResult(
                id: id, lang: lang, language: (r["language"] as? String) ?? lang.uppercased(),
                provider: (r["provider"] as? String) ?? "", release: (r["release"] as? String) ?? "",
                hashMatch: (r["hashMatch"] as? Bool) ?? false, synced: (r["synced"] as? Bool) ?? false,
                hi: (r["hi"] as? Bool) ?? false, trusted: (r["trusted"] as? Bool) ?? false,
                ai: (r["ai"] as? Bool) ?? false, downloads: (r["downloads"] as? NSNumber)?.intValue ?? 0)
        }
        // Same order as the web player: synced to your file → same release → the rest (server order otherwise).
        func rank(_ r: SubSearchResult) -> Int { r.hashMatch ? 0 : r.synced ? 1 : 2 }
        return parsed.enumerated().sorted { (rank($0.element), $0.offset) < (rank($1.element), $1.offset) }.map(\.element)
    }

    /// `subtitles` list from the server (same shape as the bridge play request) → files mpv can add.
    static func files(_ any: Any?, baseURL: URL) -> [SubtitleFile] {
        ((any as? [[String: Any]]) ?? []).compactMap { s in
            guard let u = s["url"] as? String, !u.isEmpty, let url = URL(string: u, relativeTo: baseURL)?.absoluteURL else { return nil }
            return SubtitleFile(url: url,
                                label: (s["label"] as? String) ?? (s["lang"] as? String) ?? "Subtitles",
                                lang: (s["lang"] as? String) ?? "",
                                offset: (s["offset"] as? NSNumber)?.doubleValue ?? 0)
        }
    }
}
