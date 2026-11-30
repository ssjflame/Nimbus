import Foundation

/// Picture-size modes for letterboxed films.
enum ViewMode: String, CaseIterable {
    case fit, zoom, fill

    var next: ViewMode { self == .fit ? .zoom : self == .zoom ? .fill : .fit }
    /// mpv `panscan`: 0 = whole picture, 1 = crop to fill the window, in between = partial.
    var panscan: Double { self == .fit ? 0 : self == .zoom ? 0.5 : 1 }
    var label: String { self == .fit ? "Fit" : self == .zoom ? "Zoom" : "Fill" }
    var announcement: String {
        switch self {
        case .fit: return "Fit — whole picture"
        case .zoom: return "Zoom — edges slightly cropped"
        case .fill: return "Fill — edges cropped"
        }
    }

    /// Aspect ratio of the part of the screen the picture covers (for subtitle placement). mpv's panscan moves
    /// linearly between the fitted size and the filled size, so the visible aspect moves the same way.
    /// Example: 2.39:1 film in a 1.6:1 window — Fit 2.39, Zoom ≈ 2.0, Fill 1.6.
    static func effectiveAspect(_ video: Double?, mode: ViewMode, windowAspect: Double) -> Double? {
        guard let video, video > 0, windowAspect > 0 else { return video }
        return video + (windowAspect - video) * mode.panscan
    }
}

/// Finds black bars burned into the picture with ffmpeg's cropdetect (Homebrew ffmpeg on this Mac).
enum BarDetector {
    struct Crop: Equatable {
        let w: Int, h: Int, x: Int, y: Int
        var mpvValue: String { "\(w)x\(h)+\(x)+\(y)" }
    }

    private static let cacheKey = "encodedCrops"     // path|size → "WxH+X+Y" or "none"

    static func ffmpegPath() -> String? {
        ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"]
            .first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    static func cachedOrDetect(path: String, width: Int, height: Int, duration: Double) async -> Crop? {
        let size = ((try? FileManager.default.attributesOfItem(atPath: path))?[.size] as? NSNumber)?.int64Value ?? 0
        let key = "\(path)|\(size)"
        var cache = UserDefaults.standard.dictionary(forKey: cacheKey) as? [String: String] ?? [:]
        if let hit = cache[key] { return parseMPV(hit) }
        guard let ffmpeg = ffmpegPath() else { return nil }
        let crop = await Task.detached(priority: .utility) {
            detect(ffmpeg: ffmpeg, path: path, width: width, height: height, duration: duration)
        }.value
        cache[key] = crop?.mpvValue ?? "none"
        if cache.count > 500 { cache = [key: cache[key]!] }
        UserDefaults.standard.set(cache, forKey: cacheKey)
        return crop
    }

    /// Samples 5 points (10–90 % through). A crop is only returned when ≥ 3 usable samples agree within 8 px with
    /// the LARGEST detected picture (so a dark scene can't over-crop, and one full-height IMAX scene cancels it),
    /// and it removes at least 6 % of the height or width.
    static func detect(ffmpeg: String, path: String, width: Int, height: Int, duration: Double) -> Crop? {
        var samples: [Crop] = []
        for f in [0.1, 0.3, 0.5, 0.7, 0.9] {
            if let c = sample(ffmpeg: ffmpeg, path: path, at: duration * f), c.w > width / 3, c.h > height / 3 {
                samples.append(c)
            }
        }
        return decide(samples, width: width, height: height)
    }

    /// Pure decision step (unit-testable).
    /// Example: 1920×1080 file, samples 1920×800 ×4 and 1920×796 → crop 1920×800+0+140.
    /// Example: one sample 1920×1080 (IMAX scene) → nil.
    static func decide(_ samples: [Crop], width: Int, height: Int) -> Crop? {
        guard samples.count >= 3, let largest = samples.max(by: { $0.w * $0.h < $1.w * $1.h }) else { return nil }
        if largest.h >= height - 8 && largest.w >= width - 8 { return nil }          // full frame somewhere
        let agreeing = samples.filter { abs($0.w - largest.w) <= 8 && abs($0.h - largest.h) <= 8 }
        guard agreeing.count >= 3 else { return nil }
        let removedH = Double(height - largest.h) / Double(height)
        let removedW = Double(width - largest.w) / Double(width)
        guard removedH >= 0.06 || removedW >= 0.06 else { return nil }
        return largest
    }

    private static func sample(ffmpeg: String, path: String, at seconds: Double) -> Crop? {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: ffmpeg)
        p.arguments = ["-hide_banner", "-nostdin", "-ss", String(format: "%.1f", seconds), "-i", path,
                       "-frames:v", "12", "-an", "-sn", "-vf", "cropdetect=limit=24:round=2:reset=0", "-f", "null", "-"]
        let err = Pipe()
        p.standardError = err
        p.standardOutput = FileHandle.nullDevice
        p.qualityOfService = .utility
        do { try p.run() } catch { return nil }
        let deadline = Date().addingTimeInterval(20)                // Drive files can be slow to seek
        while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.1) }
        if p.isRunning { p.terminate(); return nil }
        let text = String(data: err.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        guard let range = text.range(of: "crop=", options: .backwards) else { return nil }
        let nums = text[range.upperBound...].prefix(while: { $0.isNumber || $0 == ":" }).split(separator: ":").compactMap { Int($0) }
        guard nums.count == 4 else { return nil }
        return Crop(w: nums[0], h: nums[1], x: nums[2], y: nums[3])
    }

    static func parseMPV(_ s: String) -> Crop? {
        let parts = s.split(whereSeparator: { $0 == "x" || $0 == "+" }).compactMap { Int($0) }
        return parts.count == 4 ? Crop(w: parts[0], h: parts[1], x: parts[2], y: parts[3]) : nil
    }
}
