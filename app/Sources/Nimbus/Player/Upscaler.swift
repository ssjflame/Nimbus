import Foundation
import IOKit.ps

/// Live AI upscaling for the Mac player: mpv runs GLSL upscaling shaders on the GPU while the film plays, so a 720p
/// file looks closer to a 4K screen. Nothing on the server changes and the switch is live (no reload).
///
/// Settings are this device's own (`upscale.mode` / `.preset` / `.when`, saved by the web Settings page in the app's
/// localStorage and sent with every play request — see API_NOTES "Upscaling settings schema"). The player's Quality
/// menu changes them for the film that's playing.
///
/// Apple's VideoToolbox super-resolution (`VTFrameProcessor` + `VTSuperResolutionScalerConfiguration`, macOS 26)
/// works on `CVPixelBuffer`s; mpv decodes and renders inside libplacebo/Vulkan (MoltenVK), so its frames never pass
/// through a pixel buffer we could hand to VideoToolbox without a GPU→CPU→GPU round trip per frame. It's not offered
/// as a preset until the player has an AVFoundation path; the shader presets cover every supported macOS.
@MainActor
final class Upscaler: ObservableObject {
    enum Mode: String, CaseIterable { case off, auto, always }
    enum When: String, CaseIterable { case always, charging }
    /// User-facing presets; `animationLite` is only the step-down when a Mac drops frames.
    enum Preset: String, CaseIterable {
        case auto, natural, sharp, animation
        case animationLite = "animation-lite"
        var label: String {
            switch self {
            case .auto: return "Auto"
            case .natural: return "Natural"
            case .sharp: return "Sharp"
            case .animation: return "Animation"
            case .animationLite: return "Animation (light)"
            }
        }
        static var choices: [Preset] { [.auto, .natural, .sharp, .animation] }
    }

    @Published var mode: Mode = .auto
    @Published var preset: Preset = .auto
    @Published var when: When = .always
    /// The preset running right now (nil = off).
    @Published private(set) var active: Preset?
    /// Why it's off when Auto/Always would want it ("Paused to keep playback smooth", "Only when charging").
    @Published private(set) var reason: String?

    var onNotice: ((String) -> Void)?

    private weak var mpv: MPVController?
    private let animated: Bool
    private var srcHeight = 0.0
    private var displayHeight = 0.0
    private var backedOff: Preset??        // a step-down chosen after dropped frames: .some(nil) = off
    private var lastDrops: Int?
    private var dropWindow: [(Date, Int)] = []
    private var timer: Timer?
    private var applied: String?

    init(settings: [String: Any]?, animated: Bool) {
        self.animated = animated
        if let s = settings {
            if let m = (s["mode"] as? String).flatMap(Mode.init(rawValue:)) { mode = m }
            if let p = (s["preset"] as? String).flatMap(Preset.init(rawValue:)), p != .animationLite { preset = p }
            if let w = (s["when"] as? String).flatMap(When.init(rawValue:)) { when = w }
        }
    }

    // MARK: lifecycle

    func attach(_ mpv: MPVController) {
        self.mpv = mpv
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.tick() }
        }
    }

    func detach() {
        timer?.invalidate(); timer = nil
        mpv = nil
    }

    /// A new file: forget the previous file's step-down and sizes.
    func newFile() {
        backedOff = nil; lastDrops = nil; dropWindow = []; srcHeight = 0; reason = nil
        applied = nil
    }

    /// The Quality menu or the Settings page changed something.
    func update(mode: Mode? = nil, preset: Preset? = nil, when: When? = nil) {
        if let mode { self.mode = mode }
        if let preset { self.preset = preset }
        if let when { self.when = when }
        backedOff = nil; dropWindow = []
        evaluate()
    }

    func update(settings s: [String: Any]) {
        update(mode: (s["mode"] as? String).flatMap(Mode.init(rawValue:)),
               preset: (s["preset"] as? String).flatMap(Preset.init(rawValue:)),
               when: (s["when"] as? String).flatMap(When.init(rawValue:)))
    }

    // MARK: decision

    /// The preset Auto picks for this title.
    var resolvedPreset: Preset { preset == .auto ? (animated ? .animation : .natural) : preset }

    /// Badge suffix while upscaling.
    var badgeSuffix: String { active == nil ? "" : " · ✦ Upscaled" }

    private func wanted() -> (Preset?, String?) {
        guard mode != .off else { return (nil, nil) }
        if when == .charging && !Self.onPower() { return (nil, "Only when charging") }
        if mode == .auto {
            guard srcHeight > 0, displayHeight > 0 else { return (nil, nil) }   // sizes not known yet
            if srcHeight >= displayHeight * 0.75 { return (nil, "Not needed: the file is already sharp on this screen") }
        }
        if let b = backedOff { return (b, b == nil ? "Paused to keep playback smooth" : nil) }
        return (resolvedPreset, nil)
    }

    private func evaluate() {
        let (p, why) = wanted()
        reason = why
        apply(p)
    }

    private func apply(_ p: Preset?) {
        guard let mpv else { return }
        let paths = p.map(Self.shaderPaths(for:)) ?? []
        let value = paths.joined(separator: ":")
        if value == applied { active = p; return }
        applied = value
        if p != nil && paths.isEmpty { active = nil; reason = "Upscalers missing from this copy of the app"; return }
        mpv.set("glsl-shaders", value)          // live: mpv rebuilds its render passes on the next frame
        active = p
    }

    // MARK: monitoring

    private func tick() {
        guard let mpv else { return }
        mpv.readStrings(["video-params/h", "osd-dimensions/h", "frame-drop-count", "pause", "paused-for-cache"]) { [weak self] v in
            guard let self else { return }
            if let h = Double(v["video-params/h"] ?? ""), h > 0 { self.srcHeight = h }
            if let d = Double(v["osd-dimensions/h"] ?? ""), d > 0 { self.displayHeight = d }
            let playing = v["pause"] == "no" && v["paused-for-cache"] != "yes"
            if let drops = Int(v["frame-drop-count"] ?? "") { self.noteDrops(drops, playing: playing) }
            self.evaluate()
        }
    }

    /// More than 5 frames dropped within ~4 s while upscaling → one step lighter (and tell the viewer once).
    private func noteDrops(_ total: Int, playing: Bool) {
        defer { lastDrops = total }
        guard let last = lastDrops, playing, let current = active else { return }
        let now = Date()
        dropWindow.append((now, max(0, total - last)))
        dropWindow.removeAll { now.timeIntervalSince($0.0) > 4.5 }
        guard dropWindow.reduce(0, { $0 + $1.1 }) > 5 else { return }
        dropWindow = []
        let next = Self.lighter(than: current)
        backedOff = .some(next)
        onNotice?(next == nil ? "Upscaling paused to keep playback smooth" : "Upscaling: lighter style to keep playback smooth")
    }

    // MARK: shaders

    private struct PresetFile { let shaders: [String]; let lite: String? }

    private static let presetTable: [String: PresetFile] = {
        guard let dir = shaderDir, let data = try? Data(contentsOf: dir.appendingPathComponent("presets.json")),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return [:] }
        var out: [String: PresetFile] = [:]
        for (k, v) in obj {
            guard let d = v as? [String: Any], let s = d["shaders"] as? [String] else { continue }
            out[k] = PresetFile(shaders: s, lite: d["lite"] as? String)
        }
        return out
    }()

    static var shaderDir: URL? {
        guard let r = Bundle.main.resourceURL?.appendingPathComponent("shaders/upscale") else { return nil }
        return FileManager.default.fileExists(atPath: r.path) ? r : nil
    }

    static func shaderPaths(for p: Preset) -> [String] {
        guard let dir = shaderDir, let entry = presetTable[p.rawValue] else { return [] }
        let paths = entry.shaders.map { dir.appendingPathComponent($0).path }
        // mpv's path lists are ":"-separated; an app path with a ":" in it would break the list.
        guard paths.allSatisfy({ FileManager.default.fileExists(atPath: $0) && !$0.contains(":") }) else { return [] }
        return paths
    }

    static func lighter(than p: Preset) -> Preset? {
        guard let lite = presetTable[p.rawValue]?.lite, lite != "off" else { return nil }
        return Preset(rawValue: lite)
    }

    /// True on mains power (or a desktop Mac with no battery).
    static func onPower() -> Bool {
        guard let info = IOPSCopyPowerSourcesInfo()?.takeRetainedValue() else { return true }
        guard let type = IOPSGetProvidingPowerSourceType(info)?.takeUnretainedValue() else { return true }
        return (type as String) == kIOPMACPowerKey
    }
}
