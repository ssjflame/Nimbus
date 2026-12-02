import Foundation

/// Turns a Nimbus video id ("shows/X/Season 1/X - S01E03.mkv", "@gdrive/movies/Y.mkv") into a path on this Mac,
/// so mpv can open the file directly instead of streaming it back through the Nimbus server over HTTP.
/// Reading the file itself is what makes 4K seeking fast: no Python in the middle, mpv's own read-ahead, and the
/// rclone VFS cache serves repeat seeks from disk.
///
/// Library roots come from the host-only `GET /api/folders` (`id`, `path`, `main`, `remote`); ids starting with
/// `@<folder id>/` live in that folder, everything else is relative to the main library folder.
@MainActor
final class LocalMedia {
    static let shared = LocalMedia()

    struct Folder {
        let id: String
        let path: String
        let main: Bool
        let remote: Bool
    }

    struct Resolved {
        let url: URL
        let kind: MPVController.SourceKind
    }

    private var folders: [Folder] = []
    private var fetchedAt: Date?

    /// Where the media lives. Falls back to the HTTP stream when the file can't be reached as a path
    /// (remote server, folder not connected, Drive mount asleep…). Never blocks the main thread for long.
    func resolve(_ item: PlayItem, baseURL: URL?) async -> Resolved {
        let http = Resolved(url: item.url, kind: .http)
        // Only the Nimbus server on this Mac can hand us usable paths.
        // In client mode 127.0.0.1 is the zero-setup tunnel to someone else's server, whose paths mean nothing here.
        guard !RemoteAuth.isClient,
              let host = item.url.host, host == "127.0.0.1" || host == "localhost" || host == "::1" else { return http }

        var candidates: [String] = []
        if let lp = item.localPath { candidates.append(lp) }
        if fetchedAt == nil || Date().timeIntervalSince(fetchedAt!) > 60 { await refreshFolders(baseURL: baseURL) }
        if let p = path(for: item.id) { candidates.append(p) }

        for p in candidates where await Self.exists(p, timeout: 1.5) {
            return Resolved(url: URL(fileURLWithPath: p), kind: isOnDrive(p) ? .driveFile : .localFile)
        }
        return http
    }

    func path(for id: String) -> String? {
        let clean = id.hasPrefix("/") ? String(id.dropFirst()) : id
        guard !clean.isEmpty, !clean.split(separator: "/").contains("..") else { return nil }
        if clean.hasPrefix("@") {
            let parts = clean.dropFirst().split(separator: "/", maxSplits: 1).map(String.init)
            guard parts.count == 2, let f = folders.first(where: { $0.id == parts[0] }) else { return nil }
            return (f.path as NSString).appendingPathComponent(parts[1])
        }
        guard let main = folders.first(where: \.main) else { return nil }
        return (main.path as NSString).appendingPathComponent(clean)
    }

    func isOnDrive(_ path: String) -> Bool {
        let drive = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("NimbusDrive").path
        if path.hasPrefix(drive + "/") { return true }
        return folders.contains { $0.remote && path.hasPrefix($0.path + "/") }
    }

    private func refreshFolders(baseURL: URL?) async {
        guard let baseURL, let url = URL(string: "api/folders", relativeTo: baseURL),
              let json = await HTTP.getJSON(url),
              let list = json["folders"] as? [[String: Any]] else { return }
        let parsed: [Folder] = list.compactMap { f in
            guard let id = f["id"] as? String, let path = f["path"] as? String, path.hasPrefix("/") else { return nil }
            return Folder(id: id, path: path, main: (f["main"] as? Bool) ?? false, remote: (f["remote"] as? Bool) ?? false)
        }
        if !parsed.isEmpty {
            folders = parsed
            fetchedAt = Date()
        }
    }

    /// `fileExists` on a stalled FUSE mount can hang, so check off the main thread with a deadline.
    private nonisolated static func exists(_ path: String, timeout: TimeInterval) async -> Bool {
        await withCheckedContinuation { (cont: CheckedContinuation<Bool, Never>) in
            let once = Once()
            DispatchQueue.global(qos: .userInitiated).async {
                var isDir: ObjCBool = false
                let ok = FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && !isDir.boolValue
                if once.claim() { cont.resume(returning: ok) }
            }
            DispatchQueue.global().asyncAfter(deadline: .now() + timeout) {
                if once.claim() { cont.resume(returning: false) }
            }
        }
    }

    private final class Once: @unchecked Sendable {
        private let lock = NSLock()
        private var done = false
        func claim() -> Bool {
            lock.lock(); defer { lock.unlock() }
            if done { return false }
            done = true
            return true
        }
    }
}
