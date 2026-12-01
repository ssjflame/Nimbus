import Foundation

/// Picture-size modes for letterboxed films.
enum ViewMode: String, CaseIterable {
    case fit, zoom, fill
    /// Exactly as encoded, burned-in black bars included (turns the automatic bar crop off).
    case original

    /// Z key order. "Original framing" is only offered when black bars were found and hidden.
    func next(hasAutoCrop: Bool) -> ViewMode {
        switch self {
        case .fit: return .zoom
        case .zoom: return .fill
        case .fill: return hasAutoCrop ? .original : .fit
        case .original: return .fit
        }
    }
    /// mpv `panscan`: 0 = whole picture, 1 = crop to fill the window, in between = partial.
    var panscan: Double { self == .zoom ? 0.5 : self == .fill ? 1 : 0 }
    var label: String {
        switch self {
        case .fit: return "Fit"
        case .zoom: return "Zoom"
        case .fill: return "Fill"
        case .original: return "Original framing (with bars)"
        }
    }
    /// Second line in the Picture tab.
    var detail: String {
        switch self {
        case .fit: return "Whole picture, black bars where the shape differs"
        case .zoom: return "Halfway — a little of the edges cropped"
        case .fill: return "Fills the screen — edges cropped"
        case .original: return "Exactly as encoded, burned-in bars shown"
        }
    }
    var announcement: String {
        switch self {
        case .fit: return "Fit — whole picture"
        case .zoom: return "Zoom — edges slightly cropped"
        case .fill: return "Fill — edges cropped"
        case .original: return "Original framing — black bars shown"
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

    private static let cacheKey = "encodedCrops2"    // path|size → "WxH+X+Y" or "none"

    static func ffmpegPath() -> String? {
        ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"]
            .first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    /// One detection at a time, app-wide. Starting a new one (or `cancelAll`) cancels the previous job and kills its
    /// ffmpeg child, so closing / switching episodes never leaves ffmpeg hammering the Drive mount behind mpv's back.
    final class Job: @unchecked Sendable {
        private let lock = NSLock()
        private var cancelled = false
        private var process: Process?
        var isCancelled: Bool { lock.lock(); defer { lock.unlock() }; return cancelled }
        func cancel() {
            lock.lock(); cancelled = true; let p = process; process = nil; lock.unlock()
            if let p, p.isRunning { p.terminate() }
        }
        /// Registers the running child; false (and the child is killed) if the job was already cancelled.
        func attach(_ p: Process?) -> Bool {
            lock.lock()
            if cancelled { lock.unlock(); if let p, p.isRunning { p.terminate() }; return false }
            process = p
            lock.unlock()
            return true
        }
    }

    private static let jobLock = NSLock()
    private static var currentJob: Job?            // guarded by jobLock

    /// Kills the running detection (player closed / next episode).
    static func cancelAll() {
        jobLock.lock(); let j = currentJob; currentJob = nil; jobLock.unlock()
        j?.cancel()
    }

    /// Cache only — never touches ffmpeg. Runs entirely off the main thread (a `stat` on a stalled Drive mount can
    /// hang, and this used to run on the main actor and freeze the app).
    static func cached(path: String) async -> Crop?? {
        await Task.detached(priority: .utility) { () -> Crop?? in
            guard let key = cacheKeyFor(path) else { return nil }
            let cache = UserDefaults.standard.dictionary(forKey: cacheKey) as? [String: String] ?? [:]
            guard let hit = cache[key] else { return nil }
            return .some(parseMPV(hit))
        }.value
    }

    /// Cached result, else (local files only) a background ffmpeg scan. `isRemote` = the file is on the Drive
    /// mount: those are never scanned (every seek is a network round-trip that competes with playback), only a
    /// cached answer is used. A hard global deadline (60 s) bounds the whole job.
    static func cachedOrDetect(path: String, width: Int, height: Int, duration: Double, isRemote: Bool) async -> Crop? {
        let job = Job()
        jobLock.lock(); let old = currentJob; currentJob = job; jobLock.unlock()
        old?.cancel()
        defer { jobLock.lock(); if currentJob === job { currentJob = nil }; jobLock.unlock() }

        return await withTaskCancellationHandler {
            await Task.detached(priority: .background) { () -> Crop? in
                guard let key = cacheKeyFor(path) else { return nil }           // stat with no main-thread risk
                var cache = UserDefaults.standard.dictionary(forKey: cacheKey) as? [String: String] ?? [:]
                if let hit = cache[key] { return parseMPV(hit) }
                guard !isRemote, !job.isCancelled, let ffmpeg = ffmpegPath() else { return nil }
                guard let crop = detect(ffmpeg: ffmpeg, path: path, width: width, height: height,
                                        duration: duration, job: job) else { return nil }
                // `detect` returns .none for "decided: no bars" and nil for "gave up" (cancel / timeout / errors);
                // only real decisions are cached.
                cache = UserDefaults.standard.dictionary(forKey: cacheKey) as? [String: String] ?? [:]
                cache[key] = crop?.mpvValue ?? "none"
                if cache.count > 500 { cache = [key: cache[key]!] }
                UserDefaults.standard.set(cache, forKey: cacheKey)
                return crop
            }.value
        } onCancel: {
            job.cancel()
        }
    }

    private static func cacheKeyFor(_ path: String) -> String? {
        guard let size = ((try? FileManager.default.attributesOfItem(atPath: path))?[.size] as? NSNumber)?.int64Value
        else { return nil }
        return "\(path)|\(size)"
    }

    /// Display-only: nothing is ever written to the file. Staged so a film with no bars costs 4 cheap seeks:
    /// 4 samples spread over the film first; only if all 4 show the same bars do 12 more (4 %–96 %) confirm it.
    /// A crop is only returned when the bars are the same everywhere: every usable sample (≥ 12, near-black
    /// frames ignored) agrees within 8 px, none is full-frame (IMAX-expanded or deliberately letterboxed scenes
    /// cancel it), and it removes at least 6 % of the height or width.
    /// Returns nil = gave up (cancelled / deadline / too few readable samples), .some(nil) = no bars, .some(crop).
    static func detect(ffmpeg: String, path: String, width: Int, height: Int, duration: Double,
                       job: Job, deadline: TimeInterval = 60) -> Crop?? {
        let until = Date().addingTimeInterval(deadline)
        var samples: [Crop] = []
        func take(_ fractions: [Double]) -> Bool {
            for f in fractions {
                if job.isCancelled || Date() >= until { return false }
                let left = until.timeIntervalSinceNow
                if let c = sample(ffmpeg: ffmpeg, path: path, at: duration * f, timeout: min(8, left), job: job),
                   c.w > width / 3, c.h > height / 3 {
                    samples.append(c)
                }
            }
            return !job.isCancelled
        }
        guard take([0.15, 0.38, 0.62, 0.85]) else { return nil }
        if samples.count < 3 { return nil }                                            // couldn't read the file
        if quickReject(samples, width: width, height: height) { return .some(nil) }
        let rest = (0..<12).map { 0.04 + Double($0) * (0.92 / 11) }
        guard take(rest) else { return nil }
        if Date() >= until { return nil }
        return .some(decide(samples, width: width, height: height))
    }

    /// After the first few samples: obviously no consistent bars (full frame somewhere, samples disagree, or too
    /// little removed) → stop without the expensive confirmation pass.
    static func quickReject(_ samples: [Crop], width: Int, height: Int) -> Bool {
        guard let largest = samples.max(by: { $0.w * $0.h < $1.w * $1.h }) else { return true }
        if largest.h >= height - 8 && largest.w >= width - 8 { return true }
        if samples.contains(where: { abs($0.w - largest.w) > 8 || abs($0.h - largest.h) > 8 }) { return true }
        let removedH = Double(height - largest.h) / Double(height)
        let removedW = Double(width - largest.w) / Double(width)
        return removedH < 0.06 && removedW < 0.06
    }

    /// Pure decision step (unit-testable).
    /// Example: 1920×1080 file, 14 samples 1920×800 and 2 × 1920×796 → crop 1920×800+0+140.
    /// Example: one sample 1920×1080 (IMAX scene) → nil.  One sample 1920×1040 (different bars) → nil.
    static func decide(_ samples: [Crop], width: Int, height: Int) -> Crop? {
        guard samples.count >= 12, let largest = samples.max(by: { $0.w * $0.h < $1.w * $1.h }) else { return nil }
        if largest.h >= height - 8 && largest.w >= width - 8 { return nil }          // full frame somewhere
        let agreeing = samples.filter { abs($0.w - largest.w) <= 8 && abs($0.h - largest.h) <= 8 }
        guard agreeing.count == samples.count else { return nil }                    // bars must never change
        let removedH = Double(height - largest.h) / Double(height)
        let removedW = Double(width - largest.w) / Double(width)
        guard removedH >= 0.06 || removedW >= 0.06 else { return nil }
        return largest
    }

    /// One ffmpeg run at BACKGROUND priority (`taskpolicy -b`: low CPU + throttled disk/network I/O, so mpv always
    /// wins). stderr goes to a temp file (a pipe read only after exit can fill up and stall ffmpeg).
    private static func sample(ffmpeg: String, path: String, at seconds: Double, timeout: TimeInterval, job: Job) -> Crop? {
        guard timeout > 0.5 else { return nil }
        let errURL = FileManager.default.temporaryDirectory.appendingPathComponent("nimbus-crop-\(UUID().uuidString).txt")
        guard FileManager.default.createFile(atPath: errURL.path, contents: nil),
              let errHandle = try? FileHandle(forWritingTo: errURL) else { return nil }
        defer { try? errHandle.close(); try? FileManager.default.removeItem(at: errURL) }
        let ffArgs = ["-hide_banner", "-nostdin", "-loglevel", "info", "-ss", String(format: "%.1f", seconds), "-i", path,
                      "-frames:v", "8", "-an", "-sn", "-dn", "-vf", "cropdetect=limit=24:round=2:reset=0", "-f", "null", "-"]
        let p = Process()
        let taskpolicy = "/usr/bin/taskpolicy"
        if FileManager.default.isExecutableFile(atPath: taskpolicy) {
            p.executableURL = URL(fileURLWithPath: taskpolicy)
            p.arguments = ["-b", ffmpeg] + ffArgs
        } else {
            p.executableURL = URL(fileURLWithPath: ffmpeg)
            p.arguments = ffArgs
        }
        p.standardError = errHandle
        p.standardOutput = FileHandle.nullDevice
        p.standardInput = FileHandle.nullDevice
        p.qualityOfService = .background
        do { try p.run() } catch { return nil }
        guard job.attach(p) else { p.waitUntilExit(); return nil }
        let deadline = Date().addingTimeInterval(timeout)
        while p.isRunning && Date() < deadline && !job.isCancelled { Thread.sleep(forTimeInterval: 0.1) }
        if p.isRunning {
            p.terminate()
            let killBy = Date().addingTimeInterval(1)
            while p.isRunning && Date() < killBy { Thread.sleep(forTimeInterval: 0.05) }
            if p.isRunning { kill(p.processIdentifier, SIGKILL) }
            _ = job.attach(nil)
            return nil
        }
        _ = job.attach(nil)
        if job.isCancelled { return nil }
        let text = (try? String(contentsOf: errURL, encoding: .utf8)) ?? ""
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
