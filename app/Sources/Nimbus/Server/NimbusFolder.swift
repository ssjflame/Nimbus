import AppKit

/// Where an external Nimbus folder (static/, data/, config.json; older ones also server.py) lives. Your profiles, progress and keys stay in its data/ folder.
enum NimbusFolder {
    private static let key = "nimbusFolderPath"

    /// A Nimbus folder has the web app (static/) plus either the old Python server (server.py) or Nimbus data
    /// (data/ or config.json). The Rust core runs on any of them.
    static func isValid(_ url: URL) -> Bool {
        let fm = FileManager.default
        guard fm.fileExists(atPath: url.appendingPathComponent("static").path) else { return false }
        return fm.fileExists(atPath: url.appendingPathComponent("server.py").path)
            || fm.fileExists(atPath: url.appendingPathComponent("data").path)
            || fm.fileExists(atPath: url.appendingPathComponent("config.json").path)
    }

    static var saved: URL? {
        get {
            guard let path = UserDefaults.standard.string(forKey: key) else { return nil }
            let url = URL(fileURLWithPath: path)
            return isValid(url) ? url : nil
        }
        set { UserDefaults.standard.set(newValue?.path, forKey: key) }
    }

    /// Common places people unzip Nimbus, plus next to the app itself.
    static func autodetect() -> URL? {
        let home = FileManager.default.homeDirectoryForCurrentUser
        var candidates: [URL] = [
            home.appendingPathComponent("Downloads/Nimbus"),
            home.appendingPathComponent("Nimbus"),
            home.appendingPathComponent("Desktop/Nimbus"),
            home.appendingPathComponent("Documents/Nimbus"),
            home.appendingPathComponent("Applications/Nimbus"),
            home.appendingPathComponent("Cinema/Nimbus"),
        ]
        let appDir = Bundle.main.bundleURL.deletingLastPathComponent()
        candidates.insert(appDir, at: 0)
        candidates.insert(appDir.appendingPathComponent("Nimbus"), at: 1)
        return candidates.first(where: isValid)
    }

    /// Asks the user to pick a Nimbus folder.
    @MainActor
    static func choose() -> URL? {
        let panel = NSOpenPanel()
        panel.title = "Choose your Nimbus folder"
        panel.message = "Pick the Nimbus folder — the one that contains the static and data folders."
        panel.prompt = "Use This Folder"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.directoryURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Downloads")
        NSApp.activate()
        guard panel.runModal() == .OK, let url = panel.url else { return nil }
        if isValid(url) { return url }
        if isValid(url.appendingPathComponent("Nimbus")) { return url.appendingPathComponent("Nimbus") }
        let alert = NSAlert()
        alert.messageText = "That isn't a Nimbus folder"
        alert.informativeText = "Choose the folder that contains the static and data folders (where you unzipped Nimbus)."
        alert.runModal()
        return nil
    }
}

// >>> python-fallback
/// Finds a working Python 3.8+ (Homebrew first, then Apple's).
enum PythonLocator {
    static func find() -> String? {
        let candidates = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
        for path in candidates where FileManager.default.isExecutableFile(atPath: path) {
            let r = Shell.run(path, ["-c", "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)"], timeout: 15)
            if r.ok { return path }
        }
        return nil
    }
}
// <<< python-fallback
