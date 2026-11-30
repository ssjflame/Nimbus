import SwiftUI
import AppKit
import QuartzCore

struct MediaTrack: Identifiable, Hashable {
    let id: Int            // mpv track id
    let kind: String       // "audio" | "sub" | "video"
    let label: String
    let detail: String
    let selected: Bool
}

struct Markers: Equatable {
    var introStart: Double?
    var introEnd: Double?
    var recapStart: Double?
    var recapEnd: Double?
    var creditsStart: Double?
    var pending = false
}

/// State + logic for one native player window.
@MainActor
final class PlayerModel: ObservableObject {
    // playback
    @Published var position: Double = 0
    @Published var duration: Double = 0
    @Published var paused = false
    @Published var buffering = true
    @Published var cachedUntil: Double = 0
    @Published var volume: Double = UserDefaults.standard.object(forKey: "playerVolume") as? Double ?? 100
    @Published var muted = false
    @Published var subDelay: Double = 0
    @Published var errorText: String?
    @Published var hdrLabel: String?

    // tracks
    @Published var audioTracks: [MediaTrack] = []
    @Published var subtitleTracks: [MediaTrack] = []

    // UI
    @Published var controlsVisible = true { didSet { if controlsVisible != oldValue { updateSubtitlePosition() } } }
    @Published var subtitleMode: SubtitleMode = .current
    @Published var showTrackMenu = false
    @Published var isFullScreen = false
    @Published var markers = Markers()
    @Published var nextCountdown: Double?        // seconds left before auto-playing the next episode
    @Published var creditsDismissed = false

    private(set) var request: PlayRequest
    weak var bridge: WebBridge?
    weak var window: NSWindow?
    var onClose: (() -> Void)?

    private var mpv: MPVController?
    private var hideTimer: Timer?
    private var progressTimer: Timer?
    private var markerTask: Task<Void, Never>?
    private var countdownTimer: Timer?
    private var mediaInfoAudio: [Int: String] = [:]      // ffprobe stream index → "Dolby TrueHD 7.1 + Atmos"
    private var externalSubOffsets: [String: Double] = [:]
    private var closed = false

    var item: PlayItem { request.items[request.current] }
    var hasNext: Bool { request.current + 1 < request.items.count }
    var nextItem: PlayItem? { hasNext ? request.items[request.current + 1] : nil }
    var baseURL: URL? { AppModel.shared.baseURL }

    init(request: PlayRequest, bridge: WebBridge?) {
        self.request = request
        self.bridge = bridge
    }

    // MARK: setup

    func attach(layer: CAMetalLayer) {
        guard mpv == nil else { return }
        do {
            let player = try MPVController(layer: layer, spatialAudio: AppModel.shared.spatialAudio,
                                           subtitleOptions: subtitleStyle.mpvProperties(mode: subtitleMode))
            player.onProperty = { [weak self] name, value in self?.propertyChanged(name, value) }
            player.onEvent = { [weak self] event in self?.handle(event) }
            mpv = player
            player.set("volume", double: volume)
            subPos = targetSubPos()
            player.set("sub-pos", double: subPos)
            loadCurrent(start: request.start)
            progressTimer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
                Task { @MainActor in self?.reportProgress("tick") }
            }
        } catch {
            errorText = error.localizedDescription
        }
        poke()
    }

    private func loadCurrent(start: Double) {
        position = 0
        duration = 0
        buffering = true
        errorText = nil
        markers = Markers()
        nextCountdown = nil
        creditsDismissed = false
        countdownTimer?.invalidate()
        audioTracks = []
        subtitleTracks = []
        mediaInfoAudio = [:]
        hdrLabel = nil
        externalSubOffsets = [:]
        mpv?.load(item.url, start: start)
        fetchMarkers()
        fetchMediaInfo()
    }

    // MARK: mpv callbacks

    private func propertyChanged(_ name: String, _ value: Any?) {
        switch name {
        case "time-pos":
            if let v = value as? Double { position = v; checkMarkers() }
        case "duration":
            if let v = value as? Double { duration = v }
        case "pause":
            let p = (value as? Bool) ?? false
            if p != paused {
                paused = p
                if p { reportProgress("pause"); showControls() }
            }
        case "paused-for-cache", "seeking":
            buffering = (value as? Bool) ?? false
        case "demuxer-cache-time":
            if let v = value as? Double { cachedUntil = v }
        case "volume":
            if let v = value as? Double { volume = v }
        case "mute":
            muted = (value as? Bool) ?? false
        case "eof-reached":
            // keep-open=yes: mpv pauses on the last frame instead of ending the file
            if (value as? Bool) == true { finishedItem() }
        case "sub-delay":
            if let v = value as? Double { subDelay = v }
        case "video-params/primaries":
            updateHDRLabel()
        default:
            break
        }
    }

    private func handle(_ event: MPVController.Event) {
        switch event {
        case .fileLoaded:
            buffering = false
            mpv?.set("start", "none")
            addExternalSubtitles()
            refreshTracks()
            updateHDRLabel()
        case .tracksChanged:
            refreshTracks()
        case .endFile(let eof, let error):
            if let error {
                errorText = "This file couldn't be played (\(error)). Check that Google Drive is still connected."
                return
            }
            if eof { finishedItem() }
        case .shutdown:
            break
        }
    }

    // MARK: controls

    func togglePause() {
        mpv?.set("pause", flag: !paused)
        poke()
    }

    func seek(by seconds: Double) {
        mpv?.command(["seek", String(format: "%.2f", seconds), "relative"])
        poke()
    }

    func seek(to seconds: Double) {
        mpv?.command(["seek", String(format: "%.2f", max(0, seconds)), "absolute"])
        poke()
    }

    func setVolume(_ v: Double) {
        let clamped = min(max(v, 0), 100)
        mpv?.set("volume", double: clamped)
        if muted && clamped > 0 { mpv?.set("mute", flag: false) }
        UserDefaults.standard.set(clamped, forKey: "playerVolume")
    }

    func toggleMute() { mpv?.set("mute", flag: !muted); poke() }

    func selectAudio(_ id: Int) { mpv?.set("aid", String(id)) }

    func selectSubtitle(_ id: Int?) {
        guard let id else {
            mpv?.set("sid", "no")
            UserDefaults.standard.set(false, forKey: "subtitlesOn")
            return
        }
        mpv?.set("sid", String(id))
        UserDefaults.standard.set(true, forKey: "subtitlesOn")
        // External Nimbus subtitles keep the timing offset you set in the web player.
        if let t = subtitleTracks.first(where: { $0.id == id }), let off = externalSubOffsets[t.label] {
            mpv?.set("sub-delay", double: off)
        }
    }

    func nudgeSubtitles(_ delta: Double) {
        mpv?.set("sub-delay", double: ((subDelay + delta) * 10).rounded() / 10)
    }

    func resetSubtitleDelay() { mpv?.set("sub-delay", double: 0) }

    func applyAudioSettings() {
        mpv?.applyAudio(spatial: AppModel.shared.spatialAudio)
    }

    func toggleFullScreen() {
        window?.toggleFullScreen(nil)
    }

    // MARK: subtitle look & placement

    private var subtitleStyle: SubtitleStyle { SubtitleStyle(prefs: request.subStyle) }
    private var subPos: Double = 100
    private var subPosTimer: Timer?

    func setSubtitleMode(_ mode: SubtitleMode) {
        guard mode != subtitleMode else { return }
        subtitleMode = mode
        SubtitleMode.current = mode
        for (k, v) in subtitleStyle.mpvProperties(mode: mode) { mpv?.set(k, v) }
    }

    /// Where subtitles sit (mpv's sub-pos, 100 = bottom). Near the bottom like Netflix; while the control bar is
    /// showing they move up just enough to clear it, then glide back down when it hides.
    private func targetSubPos() -> Double {
        var pos = 100 - subtitleStyle.raise
        if controlsVisible {
            let height = window?.contentLayoutRect.height ?? 800
            let controlBar: Double = 120                         // scrubber + buttons, in points
            pos -= min(28, controlBar / max(Double(height), 300) * 100)
        }
        return min(100, max(50, pos))
    }

    private var subPosFrom: Double = 100
    private var subPosTo: Double = 100
    private var subPosStep = 0
    private static let subPosSteps = 8

    private func updateSubtitlePosition() {
        let target = targetSubPos()
        guard abs(target - subPos) > 0.1 else { return }
        subPosTimer?.invalidate()
        subPosFrom = subPos
        subPosTo = target
        subPosStep = 0
        subPosTimer = Timer.scheduledTimer(withTimeInterval: 0.025, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.subPosTick() }
        }
    }

    private func subPosTick() {
        subPosStep += 1
        let t = min(1, Double(subPosStep) / Double(Self.subPosSteps))
        let eased = 1 - pow(1 - t, 3)
        subPos = subPosFrom + (subPosTo - subPosFrom) * eased
        mpv?.set("sub-pos", double: (subPos * 10).rounded() / 10)
        if t >= 1 { subPosTimer?.invalidate(); subPosTimer = nil }
    }

    /// The video area changed size. While playing, mpv/libplacebo rebuild the swapchain on the next frame; while
    /// paused nothing is drawn, so ask for the current frame again (a zero-length exact seek) to repaint it at the
    /// new size instead of leaving a stretched/small picture.
    func videoResized() {
        updateSubtitlePosition()
        guard paused, duration > 0 else { return }
        mpv?.command(["seek", "0", "relative+exact"])
    }

    /// Mouse moved / key pressed → show controls, hide again after 3 s of stillness while playing.
    func poke() {
        showControls()
        hideTimer?.invalidate()
        hideTimer = Timer.scheduledTimer(withTimeInterval: 3, repeats: false) { [weak self] _ in
            Task { @MainActor in
                guard let self, !self.paused, !self.showTrackMenu else { return }
                withAnimation(.easeOut(duration: 0.3)) { self.controlsVisible = false }
                NSCursor.setHiddenUntilMouseMoves(true)
            }
        }
    }

    private func showControls() {
        if !controlsVisible { withAnimation(.easeOut(duration: 0.15)) { controlsVisible = true } }
    }

    // MARK: skip intro / next episode

    var skipLabel: String? {
        if let s = markers.recapStart, let e = markers.recapEnd, position >= s, position < e - 1 { return "Skip Recap" }
        if let s = markers.introStart, let e = markers.introEnd, position >= s, position < e - 1 { return "Skip Intro" }
        return nil
    }

    func skip() {
        if let s = markers.recapStart, let e = markers.recapEnd, position >= s, position < e { seek(to: e); return }
        if let e = markers.introEnd { seek(to: e) }
    }

    /// Credits reached (or the last 30 s when Nimbus doesn't know where they start).
    var inCredits: Bool {
        guard duration > 60 else { return false }
        let start = markers.creditsStart ?? (duration - 30)
        return position >= start && position < duration - 0.5
    }

    private func checkMarkers() {
        guard hasNext, !creditsDismissed else { return }
        if inCredits && nextCountdown == nil && !paused {
            startCountdown()
        } else if !inCredits && nextCountdown != nil {
            cancelCountdown()
        }
    }

    private func startCountdown() {
        nextCountdown = 10
        countdownTimer?.invalidate()
        countdownTimer = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { [weak self] _ in
            Task { @MainActor in
                guard let self, let left = self.nextCountdown else { return }
                if self.paused { return }
                let next = left - 0.1
                if next <= 0 { self.playNext() } else { self.nextCountdown = next }
            }
        }
    }

    private func cancelCountdown() {
        countdownTimer?.invalidate()
        countdownTimer = nil
        nextCountdown = nil
    }

    func watchCredits() {
        creditsDismissed = true
        cancelCountdown()
    }

    func playNext() {
        cancelCountdown()
        guard hasNext else { return }
        reportProgress("ended", forcePosition: duration)
        request.current += 1
        request.start = 0
        loadCurrent(start: 0)
    }

    private func finishedItem() {
        reportProgress("ended", forcePosition: duration)
        if hasNext && !creditsDismissed {
            playNext()
        } else if !hasNext {
            close()
        }
    }

    private func fetchMarkers() {
        markerTask?.cancel()
        guard let baseURL else { return }
        let id = item.id
        markerTask = Task { [weak self] in
            for _ in 0..<30 {                               // poll while Nimbus is still working them out
                guard let url = URL(string: "api/markers?id=\(HTTP.queryEscape(id))", relativeTo: baseURL),
                      let json = await HTTP.getJSON(url) else { return }
                guard let self, !Task.isCancelled, self.item.id == id else { return }
                var m = Markers()
                if let intro = json["intro"] as? [String: Any] {
                    m.introStart = (intro["start"] as? NSNumber)?.doubleValue
                    m.introEnd = (intro["end"] as? NSNumber)?.doubleValue
                }
                if let recap = json["recap"] as? [String: Any] {
                    m.recapStart = (recap["start"] as? NSNumber)?.doubleValue
                    m.recapEnd = (recap["end"] as? NSNumber)?.doubleValue
                }
                if let credits = json["credits"] as? [String: Any] {
                    m.creditsStart = (credits["start"] as? NSNumber)?.doubleValue
                }
                m.pending = (json["pending"] as? Bool) ?? false
                self.markers = m
                if !m.pending { return }
                try? await Task.sleep(nanoseconds: 10_000_000_000)
            }
        }
    }

    // MARK: tracks

    private func fetchMediaInfo() {
        guard let baseURL else { return }
        let id = item.id
        Task { [weak self] in
            guard let url = URL(string: "api/mediainfo?id=\(HTTP.queryEscape(id))", relativeTo: baseURL),
                  let json = await HTTP.getJSON(url) else { return }
            guard let self, self.item.id == id else { return }
            var labels: [Int: String] = [:]
            for a in (json["audio"] as? [[String: Any]]) ?? [] {
                if let idx = (a["index"] as? NSNumber)?.intValue, let label = a["label"] as? String { labels[idx] = label }
            }
            self.mediaInfoAudio = labels
            if let video = json["video"] as? [String: Any] {
                let res = video["label"] as? String
                let hdr = video["hdr"] as? String
                self.hdrLabel = [res, hdr].compactMap { $0 }.joined(separator: " · ")
            }
            self.refreshTracks()
        }
    }

    private func addExternalSubtitles() {
        for sub in item.subtitles {
            externalSubOffsets[sub.label] = sub.offset
            // "auto" = add without switching it on; we pick below
            mpv?.command(["sub-add", sub.url.absoluteString, "auto", sub.label, sub.lang])
        }
        if UserDefaults.standard.bool(forKey: "subtitlesOn") {
            Task { @MainActor [weak self] in
                try? await Task.sleep(nanoseconds: 600_000_000)
                guard let self else { return }
                if let english = self.subtitleTracks.first(where: { $0.detail.lowercased().contains("en") }) ?? self.subtitleTracks.first {
                    self.selectSubtitle(english.id)
                }
            }
        }
    }

    private func refreshTracks() {
        guard let mpv else { return }
        let count = Int(mpv.getString("track-list/count") ?? "0") ?? 0
        var audio: [MediaTrack] = []
        var subs: [MediaTrack] = []
        for i in 0..<count {
            let p = "track-list/\(i)/"
            guard let type = mpv.getString(p + "type"), let id = Int(mpv.getString(p + "id") ?? "") else { continue }
            let title = mpv.getString(p + "title")
            let lang = mpv.getString(p + "lang")
            let codec = mpv.getString(p + "codec") ?? ""
            let selected = mpv.getString(p + "selected") == "yes"
            switch type {
            case "audio":
                let ch = Int(mpv.getString(p + "demux-channel-count") ?? "") ?? 0
                let ff = Int(mpv.getString(p + "ff-index") ?? "")
                let label = ff.flatMap { mediaInfoAudio[$0] } ?? Self.audioLabel(codec: codec, channels: ch, title: title)
                let detail = [Self.languageName(lang), title].compactMap { $0 }.filter { !$0.isEmpty && $0 != label }.joined(separator: " · ")
                audio.append(MediaTrack(id: id, kind: type, label: label, detail: detail, selected: selected))
            case "sub":
                let external = mpv.getString(p + "external") == "yes"
                let label = title ?? Self.languageName(lang) ?? "Subtitles"
                let detail = [lang, external ? "Nimbus" : "built-in"].compactMap { $0 }.joined(separator: " · ")
                subs.append(MediaTrack(id: id, kind: type, label: label, detail: detail, selected: selected))
            default:
                break
            }
        }
        audioTracks = audio
        subtitleTracks = subs
    }

    private func updateHDRLabel() {
        guard hdrLabel == nil || hdrLabel?.isEmpty == true, let mpv else { return }
        let primaries = mpv.getString("video-params/primaries") ?? ""
        let gamma = mpv.getString("video-params/gamma") ?? ""
        let h = Int(mpv.getString("video-params/h") ?? "") ?? 0
        let res = h >= 1600 ? "4K" : h >= 1000 ? "1080p" : h >= 700 ? "720p" : (h > 0 ? "\(h)p" : nil)
        let hdr: String? = gamma == "pq" ? "HDR10" : gamma == "hlg" ? "HLG" : (primaries == "bt.2020" ? "Wide colour" : nil)
        let label = [res, hdr].compactMap { $0 }.joined(separator: " · ")
        if !label.isEmpty { hdrLabel = label }
    }

    static func audioLabel(codec: String, channels: Int, title: String?) -> String {
        let name: String
        switch codec.lowercased() {
        case "truehd", "mlp": name = "Dolby TrueHD"
        case "eac3": name = "Dolby Digital Plus"
        case "ac3": name = "Dolby Digital"
        case "dts": name = (title?.uppercased().contains("MA") == true) ? "DTS-HD MA" : "DTS"
        case "aac": name = "AAC"
        case "flac": name = "FLAC"
        case "opus": name = "Opus"
        case "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_bluray": name = "PCM"
        default: name = codec.uppercased()
        }
        let layout: String
        switch channels {
        case 8: layout = "7.1"
        case 7: layout = "6.1"
        case 6: layout = "5.1"
        case 2: layout = "Stereo"
        case 1: layout = "Mono"
        case 0: layout = ""
        default: layout = "\(channels) ch"
        }
        let atmos = (title?.lowercased().contains("atmos") == true) ? " + Atmos" : ""
        return [name, layout].filter { !$0.isEmpty }.joined(separator: " ") + atmos
    }

    static func languageName(_ code: String?) -> String? {
        guard let code, !code.isEmpty, code != "und" else { return nil }
        return Locale(identifier: "en").localizedString(forLanguageCode: code) ?? code
    }

    // MARK: progress (→ Nimbus web page → server, exactly like the web player)

    func reportProgress(_ event: String, forcePosition: Double? = nil) {
        guard duration > 0 else { return }
        let pos = forcePosition ?? position
        guard pos > 1 || event == "ended" else { return }
        bridge?.sendProgress(item: item, titleId: request.titleId, position: pos, duration: duration, event: event)
    }

    // MARK: closing

    func close() {
        guard !closed else { return }
        closed = true
        reportProgress("closed")
        progressTimer?.invalidate()
        hideTimer?.invalidate()
        subPosTimer?.invalidate()
        countdownTimer?.invalidate()
        markerTask?.cancel()
        mpv?.shutdown()
        mpv = nil
        bridge?.sendClosed(titleId: request.titleId, lastItem: item)
        let cb = onClose
        onClose = nil
        cb?()
    }
}
