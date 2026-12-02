import Foundation

/// Which server core runs this Mac's library: the Rust core (the default) or the Python server (the fallback, kept
/// for one more release).
///
/// Chosen by, in order: the NIMBUS_CORE environment variable ("rust" / "python"), Settings → Advanced
/// (UserDefaults "serverCore"), then the build's default (Resources/server-core-default if a build ships one; Rust otherwise).
/// Rust is only used when this build carries the binary (Resources/server-rs/nimbus-server); anything that goes wrong
/// with it falls back to Python for the rest of the session.
enum ServerCore: String {
    case python, rust

    static let defaultsKey = "serverCore"

    static var rustBinary: URL? {
        guard let url = Bundle.main.resourceURL?.appendingPathComponent("server-rs/nimbus-server") else { return nil }
        return FileManager.default.isExecutableFile(atPath: url.path) ? url : nil
    }

    static var rustAvailable: Bool { rustBinary != nil }

    /// NIMBUS_CORE=rust|python (for testing from Terminal: `NIMBUS_CORE=rust open Nimbus.app` won't pass it, so run
    /// the binary directly: `NIMBUS_CORE=rust Nimbus.app/Contents/MacOS/Nimbus`).
    static var override: ServerCore? {
        ProcessInfo.processInfo.environment["NIMBUS_CORE"].flatMap { ServerCore(rawValue: $0.lowercased()) }
    }

    static var bundleDefault: ServerCore {
        guard let url = Bundle.main.resourceURL?.appendingPathComponent("server-core-default"),
              let s = try? String(contentsOf: url, encoding: .utf8) else { return .rust }
        return ServerCore(rawValue: s.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()) ?? .rust
    }

    /// The saved choice from Settings → Advanced (nil = the build's default).
    static var saved: ServerCore? {
        get { UserDefaults.standard.string(forKey: defaultsKey).flatMap { ServerCore(rawValue: $0) } }
        set { UserDefaults.standard.set(newValue?.rawValue, forKey: defaultsKey) }
    }

    static var chosen: ServerCore { override ?? saved ?? bundleDefault }

    /// What to start: the choice, unless it is Rust and this build doesn't have it.
    static var preferred: ServerCore { chosen == .rust && rustAvailable ? .rust : .python }
}
