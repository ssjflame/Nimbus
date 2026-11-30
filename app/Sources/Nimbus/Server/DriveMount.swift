import Foundation

/// Mounts Google Drive with rclone (same settings as Nimbus's nimbus.sh) so Drive shows up as a library folder.
final class DriveMount: @unchecked Sendable {
    let remote: String
    let driveFolder: String
    let mountPoint: URL
    private(set) var mountedByUs = false

    init(remote: String = "gdrive", driveFolder: String = "Nimbus") {
        self.remote = remote
        self.driveFolder = driveFolder
        self.mountPoint = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("NimbusDrive")
    }

    /// The folder inside the mount that holds movies/ and shows/.
    var libraryPath: URL { mountPoint.appendingPathComponent(driveFolder) }

    enum Outcome {
        case mounted(URL)          // ready, path = library folder
        case notConfigured(String) // rclone or the remote isn't set up — not an error, just skip Drive
        case failed(String)
    }

    var rclone: String? { Shell.which("rclone") }

    func isMounted() -> Bool {
        let r = Shell.run("/sbin/mount", [], timeout: 5)
        return r.output.contains(" on \(mountPoint.path) ")
    }

    /// Blocking — call off the main thread.
    func mount() -> Outcome {
        guard let rclone else {
            return .notConfigured("rclone isn't installed")
        }
        let remotes = Shell.run(rclone, ["listremotes"], timeout: 15)
        guard remotes.output.split(separator: "\n").contains(where: { $0.trimmingCharacters(in: .whitespaces) == "\(remote):" }) else {
            return .notConfigured("no rclone remote called “\(remote)”")
        }
        let fm = FileManager.default
        let cache = fm.homeDirectoryForCurrentUser.appendingPathComponent(".cache/nimbus-rclone")
        try? fm.createDirectory(at: mountPoint, withIntermediateDirectories: true)
        try? fm.createDirectory(at: cache, withIntermediateDirectories: true)

        if !isMounted() {
            // Streaming-friendly VFS settings for big 4K files: start with small chunks (fast first frame), grow
            // them up to 2G for sequential reading, read 2G ahead into the on-disk cache, and keep what was
            // watched for two weeks so re-watching / seeking back is served from disk. The disk cache is capped
            // (default 100 GB, `defaults write <bundle id> driveCacheMaxGB 50` to change).
            let maxGB = max(10, UserDefaults.standard.integer(forKey: "driveCacheMaxGB").nonZero ?? 100)
            let args = [
                "mount", "\(remote):", mountPoint.path,
                "--vfs-cache-mode", "full", "--vfs-cache-max-size", "\(maxGB)G", "--vfs-cache-max-age", "336h",
                "--vfs-read-chunk-size", "32M", "--vfs-read-chunk-size-limit", "2G", "--vfs-read-ahead", "2G",
                "--buffer-size", "256M", "--dir-cache-time", "1000h", "--poll-interval", "1m", "--attr-timeout", "30s",
                "--cache-dir", cache.path, "--volname", "Google Drive", "--allow-non-empty", "--daemon",
            ]
            let r = Shell.run(rclone, args, timeout: 40)
            if !r.ok {
                return .failed("rclone mount failed: \(r.output.suffix(300))")
            }
            for _ in 0..<40 where !isMounted() { Thread.sleep(forTimeInterval: 0.5) }
            guard isMounted() else {
                return .failed("Google Drive didn't mount. Is FUSE-T installed?")
            }
            mountedByUs = true
        }
        try? fm.createDirectory(at: libraryPath.appendingPathComponent("movies"), withIntermediateDirectories: true)
        try? fm.createDirectory(at: libraryPath.appendingPathComponent("shows"), withIntermediateDirectories: true)
        return .mounted(libraryPath)
    }

    /// Only disconnects Drive if this app connected it.
    func unmountIfOurs() {
        guard mountedByUs else { return }
        if !Shell.run("/sbin/umount", [mountPoint.path], timeout: 10).ok {
            Shell.run("/usr/sbin/diskutil", ["unmount", mountPoint.path], timeout: 15)
        }
        mountedByUs = false
    }
}

private extension Int {
    var nonZero: Int? { self == 0 ? nil : self }
}
