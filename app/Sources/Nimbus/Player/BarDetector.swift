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

    /// v3: v2 cached "none" for every 10-bit (HDR / 4K) file (absolute cropdetect limit) and vetoed crops on dark
    /// scenes — those answers are wrong, so they are discarded.
    private static let cacheKey = "encodedCrops3"    // path|size → "WxH+X+Y" or "none"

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
    /// 4 samples spread over the film first; only if they leave room for bars do 12 more (4 %–96 %) confirm it.
    /// See `decide` for the rules (near-black frames are ignored, dark scenes don't veto, IMAX scenes do).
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

    /// Every sample's picture together: the crop can never cut anything a sample showed.
    static func union(_ samples: [Crop]) -> Crop {
        let x1 = samples.map(\.x).min() ?? 0, y1 = samples.map(\.y).min() ?? 0
        let x2 = samples.map { $0.x + $0.w }.max() ?? 0, y2 = samples.map { $0.y + $0.h }.max() ?? 0
        return Crop(w: x2 - x1, h: y2 - y1, x: x1, y: y1)
    }

    static func isFullFrame(_ c: Crop, width: Int, height: Int) -> Bool { c.w >= width - 8 && c.h >= height - 8 }

    static func removesEnough(_ c: Crop, width: Int, height: Int) -> Bool {
        Double(height - c.h) / Double(height) >= 0.06 || Double(width - c.w) / Double(width) >= 0.06
    }

    /// After the first few samples: clearly nothing to crop (a full-frame sample, or the union keeps ~everything)
    /// → stop without the confirmation pass. A dark scene (smaller than the bars) is no reason to stop.
    static func quickReject(_ samples: [Crop], width: Int, height: Int) -> Bool {
        guard !samples.isEmpty else { return true }
        if samples.contains(where: { isFullFrame($0, width: width, height: height) }) { return true }
        return !removesEnough(union(samples), width: width, height: height)
    }

    /// Pure decision step (unit-testable; same rules as server/bars.py `decide`).
    /// The crop is the union of all samples; at least half the samples must reach each of its edges (else the
    /// edge is dark content, or a rarer wider shape such as IMAX sections → no crop); any full-frame sample
    /// cancels it; it must remove ≥ 6 % of the height or width; the result is mod-2.
    /// Example: 1920×1080, 13 samples 1920×800+0+140 and 3 dark ones 1920×620+0+230 → 1920×800+0+140.
    /// Example: one 1920×1080 sample (IMAX scene) → nil. 12 × 1920×800 + 4 × 1920×1010 → nil.
    static func decide(_ samples: [Crop], width: Int, height: Int) -> Crop? {
        guard samples.count >= 12 else { return nil }
        if samples.contains(where: { isFullFrame($0, width: width, height: height) }) { return nil }
        let u = union(samples)
        let need = (samples.count + 1) / 2
        let edges: [(Crop) -> Bool] = [
            { abs($0.x - u.x) <= 8 }, { abs(($0.x + $0.w) - (u.x + u.w)) <= 8 },
            { abs($0.y - u.y) <= 8 }, { abs(($0.y + $0.h) - (u.y + u.h)) <= 8 },
        ]
        guard edges.allSatisfy({ edge in samples.filter(edge).count >= need }) else { return nil }
        guard removesEnough(u, width: width, height: height) else { return nil }
        let x = u.x + u.x % 2, y = u.y + u.y % 2
        var w = min(u.w - u.w % 2, width - x), h = min(u.h - u.h % 2, height - y)
        w -= w % 2; h -= h % 2
        return w > 0 && h > 0 ? Crop(w: w, h: h, x: x, y: y) : nil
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
                      "-frames:v", "8", "-an", "-sn", "-dn", "-vf", "cropdetect=limit=\(limit):round=2:reset=0", "-f", "null", "-"]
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

    /// Fractional black threshold (≈ 24/255): ffmpeg scales it to the bit depth. An absolute 24 is compared with raw
    /// sample values, so on 10-bit video limited-range black (64) counts as picture and no bars are ever found.
    static let limit = "0.094"

    /// Remembers an answer from elsewhere (the Nimbus server's background scan of a Drive file).
    static func store(path: String, crop: Crop?) async {
        await Task.detached(priority: .utility) {
            guard let key = cacheKeyFor(path) else { return }
            var cache = UserDefaults.standard.dictionary(forKey: cacheKey) as? [String: String] ?? [:]
            cache[key] = crop?.mpvValue ?? "none"
            if cache.count > 500 { cache = [key: cache[key]!] }
            UserDefaults.standard.set(cache, forKey: cacheKey)
        }.value
    }

    static func parseMPV(_ s: String) -> Crop? {
        let parts = s.split(whereSeparator: { $0 == "x" || $0 == "+" }).compactMap { Int($0) }
        return parts.count == 4 ? Crop(w: parts[0], h: parts[1], x: parts[2], y: parts[3]) : nil
    }
}
